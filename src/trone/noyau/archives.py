"""État, enregistrement (commit signé + push séparé) et envoi du dépôt Archives."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from archives.catalogue import verifier as verifier_catalogue
from archives.registre import Registre, verifier_contre_git

from ._outils import (
    TimeoutGroupeExpire,
    ecrire_json_atomique,
    executer_avec_groupe,
    journaliser_vigie,
    maintenant_utc_iso,
    verrou_exclusif,
)
from .config import Config
from .erreurs import ErreurTrone

_CHEMIN_REGISTRE = "registre/registre.jsonl"
_CHEMIN_ANCRAGES = "registre/ancrages"
_FICHIER_MARQUEUR_ENVOI = "archives-envoi-attente.json"


def _git(
    racine: Path,
    *args: str,
    timeout: int = 30,
    env: dict[str, str] | None = None,
    input_data: str | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        return executer_avec_groupe(
            ["git", "-C", str(racine), *args],
            input_data=input_data,
            timeout=timeout,
            text=True,
            env=env,
        )
    except TimeoutGroupeExpire as exc:
        raise ErreurTrone("ECHEC_GIT", f"Commande git expirée ({args[0]}).") from exc
    except OSError as exc:
        raise ErreurTrone("ECHEC_GIT", f"Impossible d'exécuter git : {exc}") from exc


def _git_dir(racine: Path) -> Path:
    dot_git = racine / ".git"
    if dot_git.is_dir():
        return dot_git
    res = _git(racine, "rev-parse", "--absolute-git-dir")
    if res.returncode == 0 and res.stdout.strip():
        return Path(res.stdout.strip())
    return dot_git


def _est_chemin_registre(chemin: str) -> bool:
    propre = chemin.strip().strip('"')
    return propre == _CHEMIN_REGISTRE or propre.startswith(_CHEMIN_ANCRAGES + "/") or propre == _CHEMIN_ANCRAGES


def _compter_lignes_non_vides(texte: str) -> int:
    return sum(1 for ligne in texte.splitlines() if ligne.strip())


def _compter_entrees_non_commitees(cfg: Config, nb_entrees: int) -> int:
    res = _git(cfg.archives, "show", f"HEAD:{_CHEMIN_REGISTRE}")
    if res.returncode != 0:
        return nb_entrees
    nb_commitees = _compter_lignes_non_vides(res.stdout)
    return max(0, nb_entrees - nb_commitees)


def _chemin_marqueur_envoi(cfg: Config) -> Path:
    return cfg.dossier_trone / _FICHIER_MARQUEUR_ENVOI


def _ecrire_marqueur_envoi_attente(cfg: Config, *, commit: str, erreur: str) -> None:
    try:
        racine_res = str(cfg.archives.resolve())
    except OSError:
        racine_res = str(cfg.archives)
    ecrire_json_atomique(
        _chemin_marqueur_envoi(cfg),
        {
            "archives": racine_res,
            "commit": commit,
            "ts_utc": maintenant_utc_iso(),
            "erreur": erreur,
        },
    )


def _lire_marqueur_envoi_attente(cfg: Config) -> dict[str, Any] | None:
    chemin = _chemin_marqueur_envoi(cfg)
    if not chemin.is_file():
        return None
    try:
        donnees = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(donnees, dict):
        return None
    try:
        racine_res = str(cfg.archives.resolve())
    except OSError:
        racine_res = str(cfg.archives)
    if donnees.get("archives") and donnees.get("archives") != racine_res:
        return None
    return donnees


def _supprimer_marqueur_envoi_attente(cfg: Config) -> None:
    try:
        _chemin_marqueur_envoi(cfg).unlink()
    except FileNotFoundError:
        pass


def verifier_depot_git_registre(racine: Path) -> list[str]:
    """Vérifie strictement que `racine` est un dépôt Git avec HEAD et un registre suivi."""
    if not racine.is_dir():
        return [f"Dépôt Archives introuvable : {racine}"]
    if not (racine / ".git").exists():
        return [f"Le dossier Archives n'est pas un dépôt Git (.git absent) : {racine}"]

    dans_arbre = _git(racine, "rev-parse", "--is-inside-work-tree")
    if dans_arbre.returncode != 0 or dans_arbre.stdout.strip() != "true":
        return [f"Le dossier Archives n'est pas un dépôt Git valide : {racine}"]

    toplevel = _git(racine, "rev-parse", "--show-toplevel")
    if toplevel.returncode != 0:
        return [f"Impossible de déterminer la racine Git d'Archives : {racine}"]
    try:
        if Path(toplevel.stdout.strip()).resolve() != racine.resolve():
            return [f"Le dossier Archives n'est pas la racine de son dépôt Git : {racine}"]
    except OSError:
        return [f"Impossible de résoudre la racine Git d'Archives : {racine}"]

    head = _git(racine, "rev-parse", "--verify", "--quiet", "HEAD")
    if head.returncode != 0:
        return ["Le dépôt Archives n'a pas de commit HEAD."]

    suivi = _git(racine, "ls-files", "--error-unmatch", "--", _CHEMIN_REGISTRE)
    if suivi.returncode != 0:
        return [f"Le fichier {_CHEMIN_REGISTRE} n'est pas suivi par Git dans Archives."]

    dans_head = _git(racine, "cat-file", "-e", f"HEAD:{_CHEMIN_REGISTRE}")
    if dans_head.returncode != 0:
        return [f"Le fichier {_CHEMIN_REGISTRE} est absent de HEAD dans Archives."]

    return []


def _commits_en_avance(racine: Path) -> tuple[int, bool]:
    """Retourne (commits_en_avance, upstream_configure)."""
    verif_u = _git(racine, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if verif_u.returncode == 0:
        res = _git(racine, "rev-list", "--count", "@{u}..HEAD")
        if res.returncode != 0:
            return 0, True
        try:
            return int(res.stdout.strip() or "0"), True
        except ValueError:
            return 0, True

    # Sans @{u} : tente de comparer à la branche distante configurée (ex. origin/<branche>)
    branche_res = _git(racine, "symbolic-ref", "--short", "-q", "HEAD")
    if branche_res.returncode == 0:
        branche = branche_res.stdout.strip()
        if branche:
            remote_res = _git(racine, "config", "--get", f"branch.{branche}.remote")
            remote = remote_res.stdout.strip() if remote_res.returncode == 0 else ""
            if not remote:
                remotes = _git(racine, "remote")
                if remotes.returncode == 0 and "origin" in remotes.stdout.splitlines():
                    remote = "origin"
            if remote:
                ref_distante = f"refs/remotes/{remote}/{branche}"
                if _git(racine, "rev-parse", "--verify", "--quiet", ref_distante).returncode == 0:
                    res = _git(racine, "rev-list", "--count", f"{ref_distante}..HEAD")
                    if res.returncode == 0:
                        try:
                            return int(res.stdout.strip() or "0"), False
                        except ValueError:
                            return 0, False
    return 0, False


def _verifier_git_pret(racine: Path) -> None:
    problemes = verifier_depot_git_registre(racine)
    if problemes:
        raise ErreurTrone("ARCHIVES_INVALIDE", problemes[0], {"problemes": problemes})
    if _git(racine, "symbolic-ref", "-q", "HEAD").returncode != 0:
        raise ErreurTrone(
            "ARCHIVES_INVALIDE",
            "Le dépôt Archives est sur un HEAD détaché ; enregistrement refusé.",
        )
    git_dir = racine / ".git"
    for marqueur in ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD"):
        if (git_dir / marqueur).exists():
            raise ErreurTrone(
                "ARCHIVES_INVALIDE",
                f"Une opération Git ({marqueur}) est en cours dans Archives.",
            )


def _verifier_archives_complet(cfg: Config) -> list[str]:
    registre = Registre(cfg.registre_chemin)
    return (
        verifier_catalogue(cfg.archives)
        + registre.verifier()
        + verifier_contre_git(cfg.archives)
    )


def _chemins_autorises_modifies(racine: Path) -> list[str]:
    """Liste les chemins autorisés (registre.jsonl et registre/ancrages) présents et modifiés."""
    cibles: list[str] = []
    if (racine / _CHEMIN_REGISTRE).exists():
        cibles.append(_CHEMIN_REGISTRE)
    if (racine / _CHEMIN_ANCRAGES).exists():
        cibles.append(_CHEMIN_ANCRAGES)
    if not cibles:
        return []
    statut = _git(racine, "--no-optional-locks", "status", "--porcelain", "-uall", "--", *cibles)
    if statut.returncode != 0 or not statut.stdout.strip():
        return []
    chemins: list[str] = []
    for ligne in statut.stdout.splitlines():
        if len(ligne) >= 4:
            chemin = ligne[3:].strip().strip('"')
            if " -> " in chemin:
                chemin = chemin.split(" -> ", 1)[1].strip().strip('"')
            if _est_chemin_registre(chemin):
                chemins.append(chemin)
    return list(dict.fromkeys(chemins))


def _commit_attendu_present(
    racine: Path,
    *,
    head_avant: str,
    arbre_attendu: str,
) -> bool:
    """Vérifie après arrêt/récolte que HEAD a avancé d'un commit contenant exactement l'arbre attendu."""
    res_head = _git(racine, "rev-parse", "--verify", "--quiet", "HEAD")
    if res_head.returncode != 0:
        return False
    head_apres = res_head.stdout.strip()
    if not head_apres or head_apres == head_avant:
        return False

    res_parent = _git(racine, "rev-parse", "--verify", "--quiet", f"{head_apres}^")
    if res_parent.returncode != 0 or res_parent.stdout.strip() != head_avant:
        return False

    res_arbre = _git(racine, "rev-parse", "--verify", "--quiet", f"{head_apres}^{{tree}}")
    if res_arbre.returncode != 0 or res_arbre.stdout.strip() != arbre_attendu:
        return False

    return True


def _synchroniser_index_reel(
    racine: Path,
    *,
    commit: str,
    chemins: list[str],
    index_lock: Path,
) -> None:
    """Met à jour dans l'index réel uniquement les chemins qui viennent d'être commités."""
    if not chemins or index_lock.exists():
        return
    try:
        res_ls = _git(racine, "ls-tree", "-r", "-z", commit, "--", *chemins)
        if res_ls.returncode != 0:
            return
        presents: set[str] = set()
        entrees_index: list[str] = []
        for bloc in res_ls.stdout.split("\0"):
            if not bloc:
                continue
            entrees_index.append(bloc)
            if "\t" in bloc:
                presents.add(bloc.split("\t", 1)[1])
        if entrees_index:
            _git(
                racine,
                "update-index",
                "-z",
                "--index-info",
                input_data="\0".join(entrees_index) + "\0",
            )
        absents = [c for c in chemins if c not in presents]
        if absents:
            _git(racine, "update-index", "--force-remove", "--", *absents)
        _git(racine, "update-index", "-q", "--refresh")
    except ErreurTrone:
        pass


def etat_archives(cfg: Config) -> dict[str, Any]:
    """Retourne l'état courant du dépôt Archives (entrées non commitées, envoi en attente)."""
    if not cfg.archives.is_dir():
        return {
            "disponible": False,
            "nb_entrees": 0,
            "entrees_non_commitees": 0,
            "ancrages_non_commites": 0,
            "a_enregistrer": False,
            "envoi_en_attente": False,
            "commits_en_avance": 0,
            "upstream_configure": False,
            "autres_modifications": [],
            "problemes": [f"Dépôt Archives introuvable : {cfg.archives}"],
        }

    registre = Registre(cfg.registre_chemin)
    problemes: list[str] = verifier_depot_git_registre(cfg.archives)
    try:
        nb_entrees = len(registre.entrees())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        nb_entrees = 0
        problemes.append(f"Registre illisible : {exc}")

    try:
        problemes.extend(registre.verifier())
        problemes.extend(verifier_contre_git(cfg.archives))
    except (OSError, ValueError) as exc:
        problemes.append(str(exc))

    entrees_non_commitees = _compter_entrees_non_commitees(cfg, nb_entrees)

    statut = _git(cfg.archives, "--no-optional-locks", "status", "--porcelain", "-uall")
    ancrages_non_commites = 0
    registre_modifie = False
    autres: list[str] = []
    if statut.returncode == 0:
        for ligne in statut.stdout.splitlines():
            if len(ligne) < 4:
                continue
            chemin = ligne[3:].strip().strip('"')
            if chemin == _CHEMIN_REGISTRE:
                registre_modifie = True
            elif chemin.startswith(_CHEMIN_ANCRAGES + "/") or chemin == _CHEMIN_ANCRAGES:
                ancrages_non_commites += 1
            else:
                autres.append(chemin)

    commits_avance, upstream = _commits_en_avance(cfg.archives)
    marqueur_envoi = _lire_marqueur_envoi_attente(cfg)
    if upstream and commits_avance == 0 and marqueur_envoi is not None:
        _supprimer_marqueur_envoi_attente(cfg)
        marqueur_envoi = None
    envoi_en_attente = commits_avance > 0 or marqueur_envoi is not None
    a_enregistrer = registre_modifie or entrees_non_commitees > 0 or ancrages_non_commites > 0

    return {
        "disponible": True,
        "nb_entrees": nb_entrees,
        "entrees_non_commitees": entrees_non_commitees,
        "ancrages_non_commites": ancrages_non_commites,
        "a_enregistrer": a_enregistrer,
        "envoi_en_attente": envoi_en_attente,
        "commits_en_avance": commits_avance,
        "upstream_configure": upstream,
        "autres_modifications": autres,
        "problemes": list(dict.fromkeys(problemes)),
    }


def enregistrer(cfg: Config) -> dict[str, Any]:
    """Vérifie Archives, commite registre + ancrages via un index temporaire isolé puis pousse."""
    with verrou_exclusif(
        cfg.verrou_archives,
        bloquant=False,
        message_occupe="Une opération sur les Archives est déjà en cours.",
    ):
        _verifier_git_pret(cfg.archives)
        git_dir = _git_dir(cfg.archives)
        index_lock = git_dir / "index.lock"
        if index_lock.exists():
            raise ErreurTrone(
                "DEJA_EN_COURS",
                "Enregistrement refusé : un autre git travaille sur les Archives.",
                {"verrou_git": str(index_lock)},
            )

        problemes = _verifier_archives_complet(cfg)
        if problemes:
            raise ErreurTrone(
                "ARCHIVES_INVALIDE",
                "La vérification des Archives a échoué avant enregistrement.",
                {"problemes": problemes},
            )

        chemins = _chemins_autorises_modifies(cfg.archives)
        if not chemins:
            avance, _ = _commits_en_avance(cfg.archives)
            en_attente = avance > 0 or _lire_marqueur_envoi_attente(cfg) is not None
            raise ErreurTrone(
                "RIEN_A_ENREGISTRER",
                "Aucune entrée ou ancrage non commité à enregistrer.",
                {"envoi_en_attente": en_attente},
            )

        res_head_avant = _git(cfg.archives, "rev-parse", "--verify", "HEAD")
        if res_head_avant.returncode != 0 or not res_head_avant.stdout.strip():
            raise ErreurTrone("ARCHIVES_INVALIDE", "Le dépôt Archives n'a pas de commit HEAD.")
        head_avant = res_head_avant.stdout.strip()
        arbre_avant = _git(cfg.archives, "rev-parse", "--verify", f"{head_avant}^{{tree}}").stdout.strip()

        dossier_index_tmp = Path(tempfile.mkdtemp(prefix="trone-index-"))
        index_tmp = dossier_index_tmp / "index"
        env_index = {**os.environ, "GIT_INDEX_FILE": str(index_tmp)}
        groupe_mort = True
        try:
            # Prépare un index temporaire isolé (HEAD + uniquement les chemins autorisés)
            # afin de ne jamais altérer l'index réel de l'utilisateur en cas d'échec ou de refus.
            res_read = _git(cfg.archives, "read-tree", head_avant, env=env_index)
            if res_read.returncode != 0:
                raise ErreurTrone(
                    "ECHEC_COMMIT",
                    "Impossible de préparer l'index temporaire dans Git.",
                    {"stderr": res_read.stderr.strip()},
                )
            res_add = _git(cfg.archives, "add", "--", *chemins, env=env_index)
            if res_add.returncode != 0:
                raise ErreurTrone(
                    "ECHEC_COMMIT",
                    "Impossible d'indexer le registre dans Git.",
                    {"stderr": res_add.stderr.strip()},
                )
            res_tree = _git(cfg.archives, "write-tree", env=env_index)
            if res_tree.returncode != 0 or not res_tree.stdout.strip():
                raise ErreurTrone(
                    "ECHEC_COMMIT",
                    "Impossible de préparer l'arbre du commit dans Git.",
                    {"stderr": res_tree.stderr.strip()},
                )
            arbre_attendu = res_tree.stdout.strip()
            if arbre_attendu == arbre_avant:
                avance, _ = _commits_en_avance(cfg.archives)
                en_attente = avance > 0 or _lire_marqueur_envoi_attente(cfg) is not None
                raise ErreurTrone(
                    "RIEN_A_ENREGISTRER",
                    "Aucune entrée ou ancrage non commité à enregistrer.",
                    {"envoi_en_attente": en_attente},
                )

            etat_avant = etat_archives(cfg)
            nb_entrees = etat_avant["entrees_non_commitees"]
            nb_ancrages = etat_avant["ancrages_non_commites"]
            details_msg: list[str] = []
            if nb_entrees:
                details_msg.append(f"{nb_entrees} entrée(s)")
            if nb_ancrages:
                details_msg.append(f"{nb_ancrages} ancrage(s)")
            resume_msg = ", ".join(details_msg) if details_msg else "mise à jour"
            message_commit = f"Enregistrement registre ({resume_msg})"

            # Vérifie une seconde fois juste avant le commit qu'aucun index.lock n'est apparu
            if index_lock.exists():
                raise ErreurTrone(
                    "DEJA_EN_COURS",
                    "Enregistrement refusé : un autre git travaille sur les Archives.",
                    {"verrou_git": str(index_lock)},
                )
            if _git(cfg.archives, "rev-parse", "--verify", "HEAD").stdout.strip() != head_avant:
                raise ErreurTrone(
                    "DEJA_EN_COURS",
                    "Enregistrement refusé : un autre git a avancé HEAD pendant la préparation.",
                )

            # Commit sur l'index temporaire isolé (la signature suit la config git du dépôt)
            cmd_commit = [
                "git",
                "-C",
                str(cfg.archives),
                "commit",
                "-m",
                message_commit,
            ]
            try:
                res_commit = executer_avec_groupe(
                    cmd_commit,
                    timeout=cfg.delai_signature,
                    text=True,
                    env=env_index,
                )
            except TimeoutGroupeExpire as exc:
                groupe_mort = exc.groupe_mort
                if not _commit_attendu_present(
                    cfg.archives,
                    head_avant=head_avant,
                    arbre_attendu=arbre_attendu,
                ):
                    raise ErreurTrone(
                        "TOUCH_ID_EXPIRE",
                        "Touch ID non confirmé à temps : rien n'a été enregistré.",
                        {"delai": cfg.delai_signature},
                    ) from exc
            except OSError as exc:
                raise ErreurTrone(
                    "ECHEC_COMMIT",
                    f"Impossible d'exécuter git commit : {exc}",
                ) from exc
            else:
                if res_commit.returncode != 0:
                    raise ErreurTrone(
                        "ECHEC_COMMIT",
                        "Le commit du registre a échoué ou a été refusé.",
                        {"stderr": res_commit.stderr.strip(), "stdout": res_commit.stdout.strip()},
                    )
        finally:
            if groupe_mort:
                shutil.rmtree(dossier_index_tmp, ignore_errors=True)

        sha = _git(cfg.archives, "rev-parse", "HEAD").stdout.strip()
        _synchroniser_index_reel(
            cfg.archives,
            commit=sha,
            chemins=chemins,
            index_lock=index_lock,
        )

        # Push séparé : un échec n'annule pas le commit et ne recommite pas
        res_push = _git(cfg.archives, "push", timeout=60)
        if res_push.returncode != 0:
            _ecrire_marqueur_envoi_attente(cfg, commit=sha, erreur=res_push.stderr.strip())
            journaliser_vigie(
                cfg.labo,
                type_evenement="archives",
                resume="Archives commitées localement (envoi en attente)",
                detail=f"commit {sha[:7]} : {res_push.stderr.strip()}",
                statut="envoi_en_attente",
            )
            return {
                "commite": True,
                "envoye": False,
                "envoi_en_attente": True,
                "commit": sha,
                "erreur_envoi": res_push.stderr.strip(),
                "message": "Commité localement, envoi en attente.",
            }

        _supprimer_marqueur_envoi_attente(cfg)
        journaliser_vigie(
            cfg.labo,
            type_evenement="archives",
            resume=f"Archives enregistrées et envoyées ({resume_msg})",
            detail=f"commit {sha[:7]}",
            statut="ok",
        )
        return {
            "commite": True,
            "envoye": True,
            "envoi_en_attente": False,
            "commit": sha,
            "erreur_envoi": None,
            "message": "Enregistré et envoyé.",
        }


def envoyer(cfg: Config) -> dict[str, Any]:
    """Tente uniquement git push sur Archives, sans jamais créer de nouveau commit."""
    with verrou_exclusif(
        cfg.verrou_archives,
        bloquant=False,
        message_occupe="Une opération sur les Archives est déjà en cours.",
    ):
        _verifier_git_pret(cfg.archives)
        res_push = _git(cfg.archives, "push", timeout=60)
        if res_push.returncode != 0:
            sha = _git(cfg.archives, "rev-parse", "HEAD").stdout.strip()
            _ecrire_marqueur_envoi_attente(cfg, commit=sha, erreur=res_push.stderr.strip())
            raise ErreurTrone(
                "ECHEC_PUSH",
                "L'envoi vers le dépôt distant des Archives a échoué.",
                {"stderr": res_push.stderr.strip(), "envoi_en_attente": True},
            )
        _supprimer_marqueur_envoi_attente(cfg)
        journaliser_vigie(
            cfg.labo,
            type_evenement="archives",
            resume="Envoi des Archives réussi",
            detail="git push",
            statut="ok",
        )
        return {
            "envoye": True,
            "envoi_en_attente": False,
            "message": "Envoi réussi.",
        }
