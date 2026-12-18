"""État, enregistrement (commit signé + push séparé) et envoi du dépôt Archives."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from archives.catalogue import verifier as verifier_catalogue
from archives.registre import Registre, verifier_contre_git

from ._outils import journaliser_vigie, verrou_exclusif
from .config import Config
from .erreurs import ErreurTrone

_CHEMIN_REGISTRE = "registre/registre.jsonl"
_CHEMIN_ANCRAGES = "registre/ancrages"


def _git(racine: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(racine), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ErreurTrone("ECHEC_GIT", f"Commande git expirée ({args[0]}).") from exc
    except OSError as exc:
        raise ErreurTrone("ECHEC_GIT", f"Impossible d'exécuter git : {exc}") from exc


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


def _commits_en_avance(racine: Path) -> tuple[int, bool]:
    """Retourne (commits_en_avance, upstream_configure)."""
    verif_u = _git(racine, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if verif_u.returncode != 0:
        return 0, False
    res = _git(racine, "rev-list", "--count", "@{u}..HEAD")
    if res.returncode != 0:
        return 0, True
    try:
        return int(res.stdout.strip() or "0"), True
    except ValueError:
        return 0, True


def _verifier_git_pret(racine: Path) -> None:
    if not racine.is_dir() or not (racine / ".git").exists():
        raise ErreurTrone("ARCHIVES_INVALIDE", f"Dépôt Git Archives introuvable : {racine}")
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
    statut = _git(racine, "status", "--porcelain", "-uall", "--", *cibles)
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
    return chemins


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
    problemes: list[str] = []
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

    statut = _git(cfg.archives, "status", "--porcelain", "-uall")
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
    a_enregistrer = registre_modifie or entrees_non_commitees > 0 or ancrages_non_commites > 0

    return {
        "disponible": True,
        "nb_entrees": nb_entrees,
        "entrees_non_commitees": entrees_non_commitees,
        "ancrages_non_commites": ancrages_non_commites,
        "a_enregistrer": a_enregistrer,
        "envoi_en_attente": commits_avance > 0,
        "commits_en_avance": commits_avance,
        "upstream_configure": upstream,
        "autres_modifications": autres,
        "problemes": list(dict.fromkeys(problemes)),
    }


def enregistrer(cfg: Config) -> dict[str, Any]:
    """Vérifie Archives, stage uniquement registre + ancrages, commite puis pousse séparément."""
    with verrou_exclusif(
        cfg.verrou_archives,
        bloquant=False,
        message_occupe="Une opération sur les Archives est déjà en cours.",
    ):
        _verifier_git_pret(cfg.archives)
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
            raise ErreurTrone(
                "RIEN_A_ENREGISTRER",
                "Aucune entrée ou ancrage non commité à enregistrer.",
                {"envoi_en_attente": avance > 0},
            )

        # Stage uniquement les fichiers du registre et des ancrages
        res_add = _git(cfg.archives, "add", "--", *chemins)
        if res_add.returncode != 0:
            raise ErreurTrone(
                "ECHEC_COMMIT",
                "Impossible d'indexer le registre dans Git.",
                {"stderr": res_add.stderr.strip()},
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

        # Commit uniquement les chemins autorisés (la signature suit la config git du dépôt)
        res_commit = _git(
            cfg.archives,
            "commit",
            "--only",
            "-m",
            message_commit,
            "--",
            *chemins,
            timeout=cfg.delai_signature + 15,
        )
        if res_commit.returncode != 0:
            raise ErreurTrone(
                "ECHEC_COMMIT",
                "Le commit du registre a échoué ou a été refusé.",
                {"stderr": res_commit.stderr.strip(), "stdout": res_commit.stdout.strip()},
            )

        sha = _git(cfg.archives, "rev-parse", "HEAD").stdout.strip()

        # Push séparé : un échec n'annule pas le commit et ne recommite pas
        res_push = _git(cfg.archives, "push", timeout=60)
        if res_push.returncode != 0:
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
            raise ErreurTrone(
                "ECHEC_PUSH",
                "L'envoi vers le dépôt distant des Archives a échoué.",
                {"stderr": res_push.stderr.strip(), "envoi_en_attente": True},
            )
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
