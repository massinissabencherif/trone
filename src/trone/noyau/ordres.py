"""Exécution d'ordres détachés (liste fermée, paramètres validés, jamais de shell)."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from banc.cartouches import Cartouche, charger_cartouche
from banc.erreurs import ErreurBanc
from banc.variantes import valider_ref

from ._outils import (
    FUSEAU_PARIS,
    ecrire_json_atomique,
    journaliser_vigie,
    maintenant_iso,
    valider_ident,
    verrou_est_tenu,
    verrou_exclusif,
)
from .config import Config
from .erreurs import ErreurTrone
from .experiences import champion_actuel

TYPES_ORDRES: tuple[str, ...] = ("banc", "veille", "ancrer")
AUTORITES_ANCRAGE: tuple[str, ...] = ("freetsa", "digicert")
PASSAGES_MIN = 1
PASSAGES_MAX = 20
SORTIE_LIGNES_MAX = 1000
SORTIE_OCTETS_MAX = 65536


def _valider_ref_stricte(ref: Any, *, nom: str = "ref") -> str:
    if not isinstance(ref, str) or not ref.strip():
        raise ErreurTrone("PARAMETRE_INVALIDE", f"{nom} doit être une chaîne non vide.")
    ref_propre = ref.strip()
    if ref_propre.startswith("-"):
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"{nom} ne peut pas commencer par '-' : {ref_propre!r}",
        )
    try:
        return valider_ref(ref_propre)
    except ErreurBanc as exc:
        raise ErreurTrone("PARAMETRE_INVALIDE", f"{nom} invalide : {exc}") from exc


def _lister_cartouches(cfg: Config) -> list[Cartouche]:
    racine = cfg.depot_banc / "cartouches"
    if not racine.is_dir():
        return []
    resultat: list[Cartouche] = []
    for dossier in sorted(racine.iterdir(), key=lambda p: p.name):
        if dossier.name.startswith(".") or not dossier.is_dir():
            continue
        try:
            resultat.append(charger_cartouche(cfg.depot_banc, dossier.name))
        except ErreurBanc:
            continue
    return resultat


def _depot_connu_pour_champion(cfg: Config, champ: dict[str, Any] | None) -> str | None:
    """Retourne le nom du dépôt connu correspondant au champion actuel, ou None."""
    if champ is None:
        return None
    variante = str(champ.get("variante") or "").strip()
    if not variante:
        return None
    chemin_str, sep, _ref = variante.rpartition("@")
    cible_str = chemin_str.strip() if sep else variante
    if not cible_str:
        return None
    if cible_str in cfg.depots_connus:
        return cible_str
    cible_path = Path(cible_str).expanduser()
    try:
        cible_res = cible_path.resolve()
    except OSError:
        cible_res = cible_path
    for nom, chemin in sorted(cfg.depots_connus.items()):
        chemin_exp = chemin.expanduser()
        if cible_path == chemin_exp:
            return nom
        try:
            if cible_res == chemin_exp.resolve():
                return nom
        except OSError:
            continue
    return None


def options_ordres(
    cfg: Config,
    *,
    champions_cache: dict[str, dict[str, Any] | None] | None = None,
    champions_erreurs: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Expose les choix autorisés pour le formulaire des ordres."""
    cartouches_info: list[dict[str, Any]] = []
    for c in _lister_cartouches(cfg):
        if champions_erreurs is not None and c.nom in champions_erreurs:
            champ = None
        elif champions_cache is not None and c.nom in champions_cache:
            champ = champions_cache[c.nom]
        else:
            try:
                champ = champion_actuel(cfg, c.nom)
                if champions_cache is not None:
                    champions_cache[c.nom] = champ
            except ErreurTrone as exc:
                champ = None
                if champions_erreurs is not None:
                    champions_erreurs[c.nom] = exc.message
        cartouches_info.append(
            {
                "nom": c.nom,
                "description": c.description,
                "mode_verdict": c.mode_verdict,
                "passages_defaut": c.passages,
                "passages_min": 2 if c.mode_verdict == "non-regression" else PASSAGES_MIN,
                "passages_max": PASSAGES_MAX,
                "champion_actuel": champ,
                "challenger_defaut": _depot_connu_pour_champion(cfg, champ),
            }
        )
    depots = [
        {"nom": nom, "chemin": str(chemin), "existe": chemin.is_dir()}
        for nom, chemin in sorted(cfg.depots_connus.items())
    ]
    return {
        "types": list(TYPES_ORDRES),
        "cartouches": cartouches_info,
        "depots_connus": depots,
        "autorites": list(AUTORITES_ANCRAGE),
    }


def _valider_champion_param(
    cfg: Config, cartouche_nom: str, valeur: Any
) -> str | None:
    if valeur is None or valeur == "":
        return None
    if isinstance(valeur, dict):
        nom_depot = valeur.get("depot")
        ref = valeur.get("ref", "HEAD")
        if not isinstance(nom_depot, str) or nom_depot not in cfg.depots_connus:
            raise ErreurTrone("PARAMETRE_INVALIDE", f"Dépôt champion inconnu : {nom_depot!r}")
        ref_valide = _valider_ref_stricte(ref, nom="ref champion")
        return f"{cfg.depots_connus[nom_depot]}@{ref_valide}"
    if not isinstance(valeur, str):
        raise ErreurTrone("PARAMETRE_INVALIDE", "champion invalide.")
    texte = valeur.strip()
    if texte.startswith("-"):
        raise ErreurTrone("PARAMETRE_INVALIDE", "champion ne peut pas commencer par '-'.")
    # Accepte la variante exacte du champion actuel enregistré (pré-remplie par l'écran)
    try:
        champ = champion_actuel(cfg, cartouche_nom)
    except ErreurTrone:
        champ = None
    if champ is not None and texte == champ["variante"]:
        return texte
    # Sinon exige '<nom_depot_connu>@<ref>' (ou '<nom_depot_connu>')
    nom_depot, sep, ref = texte.rpartition("@")
    if not sep:
        nom_depot, ref = texte, "HEAD"
    if nom_depot not in cfg.depots_connus:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"Dépôt champion inconnu : {nom_depot!r}",
        )
    ref_valide = _valider_ref_stricte(ref, nom="ref champion")
    return f"{cfg.depots_connus[nom_depot]}@{ref_valide}"


def _construire_commande(
    cfg: Config, type_ordre: str, params: dict[str, Any]
) -> tuple[list[str], dict[str, Any], bool]:
    """Valide les paramètres et retourne (argv, params_normalises, requiert_verrou_archives)."""
    if type_ordre not in TYPES_ORDRES:
        raise ErreurTrone("ORDRE_INCONNU", f"Type d'ordre inconnu : {type_ordre!r}")

    if type_ordre == "veille":
        if params:
            raise ErreurTrone(
                "PARAMETRE_INVALIDE",
                "L'ordre 'veille' n'accepte aucun paramètre.",
            )
        return [cfg.binaires["veille-vps"], "collecter"], {}, False

    if type_ordre == "ancrer":
        cles_inconnues = set(params) - {"autorite"}
        if cles_inconnues:
            raise ErreurTrone(
                "PARAMETRE_INVALIDE",
                f"Paramètres non autorisés pour 'ancrer' : {sorted(cles_inconnues)}",
            )
        autorite = params.get("autorite")
        if not isinstance(autorite, str) or autorite not in AUTORITES_ANCRAGE:
            raise ErreurTrone(
                "PARAMETRE_INVALIDE",
                f"Autorité invalide : {autorite!r} (attendu : {', '.join(AUTORITES_ANCRAGE)})",
            )
        cmd = [
            cfg.binaires["archives"],
            "--racine",
            str(cfg.archives),
            "ancrer",
            "--autorite",
            autorite,
        ]
        return cmd, {"autorite": autorite}, True

    # type_ordre == "banc"
    cles_autorisees = {"cartouche", "challenger", "ref", "champion", "passages"}
    cles_inconnues = set(params) - cles_autorisees
    if cles_inconnues:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"Paramètres non autorisés pour 'banc' : {sorted(cles_inconnues)}",
        )
    nom_cartouche = params.get("cartouche")
    if not isinstance(nom_cartouche, str) or not nom_cartouche.strip():
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le paramètre 'cartouche' est obligatoire.")
    try:
        cartouche = charger_cartouche(cfg.depot_banc, nom_cartouche.strip())
    except ErreurBanc as exc:
        raise ErreurTrone("PARAMETRE_INVALIDE", f"Cartouche invalide : {exc}") from exc

    nom_challenger = params.get("challenger")
    if not isinstance(nom_challenger, str) or nom_challenger not in cfg.depots_connus:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"Dépôt challenger inconnu : {nom_challenger!r}",
        )
    ref = _valider_ref_stricte(params.get("ref", "HEAD"), nom="ref")

    passages = params.get("passages", cartouche.passages)
    if type(passages) is not int or not (PASSAGES_MIN <= passages <= PASSAGES_MAX):
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"passages doit être un entier compris entre {PASSAGES_MIN} et {PASSAGES_MAX}.",
        )
    if cartouche.mode_verdict == "non-regression" and passages < 2:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            "Une cartouche en mode non-regression exige au moins 2 passages.",
        )

    champion_var = _valider_champion_param(cfg, cartouche.nom, params.get("champion"))
    challenger_var = f"{cfg.depots_connus[nom_challenger]}@{ref}"

    cmd = [
        cfg.binaires["banc"],
        "--depot-banc",
        str(cfg.depot_banc),
        "comparer",
        cartouche.nom,
        "--challenger",
        challenger_var,
        "--passages",
        str(passages),
    ]
    if champion_var is not None:
        cmd.extend(["--champion", champion_var])

    norm = {
        "cartouche": cartouche.nom,
        "challenger": nom_challenger,
        "ref": ref,
        "champion": champion_var,
        "passages": passages,
    }
    return cmd, norm, False


def _duree_secondes(debut: str | None, fin: str | None) -> float | None:
    if not debut:
        return None
    try:
        t0 = datetime.fromisoformat(debut)
        t1 = datetime.fromisoformat(fin) if fin else datetime.now(FUSEAU_PARIS)
        return round(max(0.0, (t1 - t0).total_seconds()), 1)
    except ValueError:
        return None


def _lire_ordre_dossier(dossier: Path) -> dict[str, Any]:
    donnees = json.loads((dossier / "ordre.json").read_text(encoding="utf-8"))
    if not isinstance(donnees, dict):
        raise ValueError("ordre.json n'est pas un objet JSON")
    resultat = dict(donnees)
    resultat.setdefault("id", dossier.name)
    resultat["duree_s"] = _duree_secondes(resultat.get("debut"), resultat.get("fin"))
    return resultat


def recuperer_ordres_interrompus(cfg: Config) -> list[str]:
    """Passe à 'interrompu' tout ordre 'en_cours' dont le verrou run.lock est libre."""
    racine = cfg.ordres_dossier
    if not racine.is_dir():
        return []
    recuperes: list[str] = []
    for dossier in sorted(racine.iterdir(), key=lambda p: p.name):
        if dossier.name.startswith(".") or not dossier.is_dir():
            continue
        fichier_ordre = dossier / "ordre.json"
        if not fichier_ordre.is_file():
            continue
        try:
            donnees = json.loads(fichier_ordre.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(donnees, dict) or donnees.get("statut") != "en_cours":
            continue
        verrou = dossier / "run.lock"
        if not verrou_est_tenu(verrou):
            donnees["statut"] = "interrompu"
            donnees["fin"] = donnees.get("fin") or maintenant_iso()
            ecrire_json_atomique(fichier_ordre, donnees)
            recuperes.append(str(donnees.get("id") or dossier.name))
    return recuperes


def _env_lanceur() -> dict[str, str]:
    env = os.environ.copy()
    src_root = str(Path(__file__).resolve().parents[2])
    existant = env.get("PYTHONPATH", "")
    chemins = [src_root] + ([existant] if existant else [])
    env["PYTHONPATH"] = os.pathsep.join(chemins)
    return env


def _finaliser_ordre_erreur(dossier: Path, *, erreur: str, code_retour: int = -1) -> None:
    """Passe atomiquement un ordre encore 'en_cours' à 'erreur' lors d'un échec de lancement."""
    fichier = dossier / "ordre.json"
    try:
        donnees = json.loads(fichier.read_text(encoding="utf-8"))
        if not isinstance(donnees, dict):
            donnees = {}
    except (OSError, json.JSONDecodeError):
        donnees = {}
    if donnees.get("statut") == "en_cours":
        donnees["statut"] = "erreur"
        donnees["fin"] = donnees.get("fin") or maintenant_iso()
        if donnees.get("code_retour") is None:
            donnees["code_retour"] = code_retour
        donnees["erreur"] = erreur
        ecrire_json_atomique(fichier, donnees)


def lancer_ordre(
    cfg: Config, type_ordre: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Valide les paramètres et lance un ordre en processus détaché (un seul par type)."""
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ErreurTrone("PARAMETRE_INVALIDE", "Les paramètres doivent être un objet JSON.")

    cmd, params_norm, requiert_archives = _construire_commande(cfg, type_ordre, params)
    cfg.ordres_dossier.mkdir(parents=True, exist_ok=True)

    verrou_type = cfg.ordres_dossier / f".lancement-{type_ordre}.lock"
    with verrou_exclusif(
        verrou_type,
        bloquant=False,
        message_occupe=f"Un lancement d'ordre {type_ordre!r} est déjà en cours.",
    ):
        recuperer_ordres_interrompus(cfg)

        # Un seul ordre du même type en cours à la fois
        for existant in ordres(cfg):
            if existant.get("type") == type_ordre and existant.get("statut") == "en_cours":
                raise ErreurTrone(
                    "DEJA_EN_COURS",
                    f"Un ordre de type {type_ordre!r} est déjà en cours ({existant['id']}).",
                    {"ordre_id": existant["id"]},
                )

        # Contrôle rapide du verrou Archives avant de lancer un ancrage
        if requiert_archives and verrou_est_tenu(cfg.verrou_archives):
            raise ErreurTrone(
                "DEJA_EN_COURS",
                "Une opération sur les Archives est déjà en cours.",
            )

        ordre_id = (
            f"{type_ordre}-{datetime.now(FUSEAU_PARIS).strftime('%Y%m%d-%H%M%S')}"
            f"-{secrets.token_hex(3)}"
        )
        dossier = cfg.ordres_dossier / ordre_id
        dossier.mkdir(parents=True, exist_ok=False)

        meta = {
            "id": ordre_id,
            "type": type_ordre,
            "params": params_norm,
            "statut": "en_cours",
            "debut": maintenant_iso(),
            "fin": None,
            "pid": None,
            "code_retour": None,
            "verdict": None,
        }
        ecrire_json_atomique(dossier / "ordre.json", meta)
        ecrire_json_atomique(
            dossier / "lanceur.json",
            {
                "id": ordre_id,
                "type": type_ordre,
                "cmd": cmd,
                "labo": str(cfg.labo),
                "archives": str(cfg.archives),
                "verrou_archives": str(cfg.verrou_archives) if requiert_archives else None,
            },
        )

        proc: subprocess.Popen[bytes] | None = None
        try:
            proc = subprocess.Popen(
                [sys.executable, "-m", "trone.noyau._lanceur_ordre", str(dossier)],
                shell=False,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                env=_env_lanceur(),
            )

            # Attend brièvement que le wrapper ait acquis run.lock (+ archives.lock si ancrage)
            marqueur = dossier / ".pret"
            limite = time.monotonic() + 5.0
            while time.monotonic() < limite:
                if marqueur.is_file():
                    break
                if proc.poll() is not None:
                    break
                time.sleep(0.02)

            if marqueur.is_file() and marqueur.read_text(encoding="utf-8").strip() == "echec_verrou":
                raise ErreurTrone(
                    "DEJA_EN_COURS",
                    "Le verrou des Archives est devenu occupé pendant le démarrage.",
                )
            if not marqueur.is_file() and proc.poll() is not None:
                raise ErreurTrone(
                    "ECHEC_LANCEMENT",
                    f"Le processus détaché de l'ordre s'est arrêté prématurément (code {proc.returncode}).",
                )
        except Exception as exc:
            code_ret = proc.returncode if proc is not None and proc.poll() is not None else -1
            _finaliser_ordre_erreur(dossier, erreur=str(exc), code_retour=code_ret)
            raise

        journaliser_vigie(
            cfg.labo,
            type_evenement="ordre",
            resume=f"Lancement ordre {type_ordre}",
            detail=f"ordre {ordre_id}",
            session=f"trone-{ordre_id}",
            statut="en_cours",
        )
        return _lire_ordre_dossier(dossier)


def ordres(cfg: Config) -> list[dict[str, Any]]:
    """Liste tous les ordres enregistrés, du plus récent au plus ancien."""
    racine = cfg.ordres_dossier
    if not racine.is_dir():
        return []
    liste: list[dict[str, Any]] = []
    for dossier in sorted(racine.iterdir(), key=lambda p: p.name, reverse=True):
        if dossier.name.startswith(".") or not dossier.is_dir():
            continue
        if not (dossier / "ordre.json").is_file():
            continue
        try:
            liste.append(_lire_ordre_dossier(dossier))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    liste.sort(key=lambda o: (str(o.get("debut") or ""), str(o.get("id") or "")), reverse=True)
    return liste


def ordre(cfg: Config, ident: str) -> dict[str, Any]:
    """Retourne les métadonnées d'un ordre précis."""
    ident = valider_ident(ident, nom_objet="identifiant d'ordre")
    dossier = cfg.ordres_dossier / ident
    if not dossier.is_dir() or not (dossier / "ordre.json").is_file():
        raise ErreurTrone("ORDRE_INTROUVABLE", f"Ordre introuvable : {ident}")
    try:
        return _lire_ordre_dossier(dossier)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ErreurTrone("ORDRE_INVALIDE", f"Ordre illisible ({ident}) : {exc}") from exc


def sortie(cfg: Config, ident: str, lignes: int = 200) -> dict[str, Any]:
    """Retourne les dernières lignes bornées (et <= 64 Ko) du journal sortie.log d'un ordre."""
    ident = valider_ident(ident, nom_objet="identifiant d'ordre")
    if type(lignes) is not int or lignes < 1:
        raise ErreurTrone("PARAMETRE_INVALIDE", "lignes doit être un entier positif.")
    limite_lignes = min(lignes, SORTIE_LIGNES_MAX)

    dossier = cfg.ordres_dossier / ident
    if not dossier.is_dir():
        raise ErreurTrone("ORDRE_INTROUVABLE", f"Ordre introuvable : {ident}")
    fichier = dossier / "sortie.log"
    if not fichier.is_file():
        return {
            "id": ident,
            "lignes": [],
            "texte": "",
            "tronque": False,
            "chemin": str(fichier),
        }

    taille = fichier.stat().st_size
    tronque_octets = taille > SORTIE_OCTETS_MAX
    with fichier.open("rb") as flux:
        if tronque_octets:
            flux.seek(taille - SORTIE_OCTETS_MAX)
        brut = flux.read()
    texte_brut = brut.decode("utf-8", errors="replace")
    toutes = texte_brut.splitlines()
    if tronque_octets and toutes:
        toutes = toutes[1:]  # évite une première ligne coupée au milieu
    tronque_lignes = len(toutes) > limite_lignes
    selection = toutes[-limite_lignes:]
    return {
        "id": ident,
        "lignes": selection,
        "texte": "\n".join(selection),
        "tronque": tronque_octets or tronque_lignes,
        "chemin": str(fichier),
    }


class _ModuleOrdres(type(sys)):
    """Permet d'appeler `trone.noyau.ordres(cfg)` même si le sous-module porte le même nom."""

    def __call__(self, cfg: Config) -> list[dict[str, Any]]:
        return ordres(cfg)


sys.modules[__name__].__class__ = _ModuleOrdres
