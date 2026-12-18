"""Avancement des projets via hub_mcp.tableau.donnees_tableau (import isolé)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

from .config import Config


def _trouver_racine_import(hub_mcp_dir: Path) -> Path | None:
    for candidat in (hub_mcp_dir / "src", hub_mcp_dir):
        if (candidat / "hub_mcp" / "tableau.py").is_file():
            return candidat.resolve()
    return None


def _importer_hub_mcp_tableau(racine_src: Path) -> ModuleType:
    """Importe hub_mcp.tableau depuis racine_src en évitant les collisions de cache sys.modules."""
    racine_str = str(racine_src)
    # Nettoie les modules hub_mcp éventuellement chargés depuis un autre chemin (ex. tests)
    for nom in list(sys.modules):
        if nom == "hub_mcp" or nom.startswith("hub_mcp."):
            mod = sys.modules.get(nom)
            fichier = getattr(mod, "__file__", None)
            if fichier is None or not str(Path(fichier).resolve()).startswith(racine_str):
                sys.modules.pop(nom, None)

    deja_present = racine_str in sys.path
    if not deja_present:
        sys.path.insert(0, racine_str)
    try:
        return importlib.import_module("hub_mcp.tableau")
    finally:
        if not deja_present:
            try:
                sys.path.remove(racine_str)
            except ValueError:
                pass


def _construire_config_hub_mcp(cfg: Config) -> Any:
    racines = tuple(dict.fromkeys([cfg.hub, *cfg.depots_connus.values()]))
    veille_path = cfg.depots_connus.get("veille-ia", Path.home() / "Desktop" / "veille-ia")
    skills_path = Path.home() / "Desktop" / "labo-moniteur" / "skills" / "equipe-ia"
    return SimpleNamespace(
        dossier=cfg.labo,
        hub=cfg.hub,
        racines=racines,
        projet_courant="forge",
        port=8765,
        veille=veille_path,
        skills=(skills_path,),
    )


def _est_forge(projet: Any) -> bool:
    if not isinstance(projet, dict):
        return False
    nom = str(projet.get("nom") or projet.get("id") or "").strip().casefold()
    return nom in {"forge", "la forge"}


def _trier_forge_en_tete(projets: list[Any]) -> list[Any]:
    return sorted(projets, key=lambda p: 0 if _est_forge(p) else 1)


def blocages_projet(projet: Any) -> int:
    """Extrait le nombre entier de blocages d'un projet (clé prioritaire : 'blocages')."""
    if not isinstance(projet, dict):
        return 0
    for cle in ("blocages", "bloque", "bloques"):
        if cle not in projet:
            continue
        val = projet.get(cle)
        if isinstance(val, int) and not isinstance(val, bool):
            return max(0, val)
        if isinstance(val, list):
            return len(val)
    return 0


def prochaine_etape_projet(projet: Any) -> str:
    """Extrait la prochaine étape lisible d'un projet (clé prioritaire : 'prochaine_etape')."""
    if not isinstance(projet, dict):
        return ""
    for cle in ("prochaine_etape", "prochaine"):
        val = projet.get(cle)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _compter_blocages(projets: list[Any]) -> int:
    return sum(blocages_projet(p) for p in projets)


def _filtrer_livre(livre: Any) -> dict[str, Any] | None:
    """Ne conserve que les champs stricts du Livre (aucune donnée bancaire)."""
    if not isinstance(livre, dict):
        return None
    cles_autorisees = (
        "jour_eur",
        "mois_eur",
        "plafond_eur",
        "pourcentage",
        "refus_mois",
        "coupe",
        "indisponible",
    )
    return {cle: livre[cle] for cle in cles_autorisees if cle in livre}


def avancement(cfg: Config) -> dict[str, Any]:
    """Agrège l'avancement depuis hub_mcp avec vérification préalable des chemins et avertissements."""
    avertissements: list[str] = []
    if not cfg.hub.is_dir():
        avertissements.append(f"hub introuvable : {cfg.hub}")
    if not cfg.hub_mcp.is_dir():
        avertissements.append(f"hub_mcp introuvable : {cfg.hub_mcp}")

    fallback = {
        "disponible": False,
        "mis_a_jour": None,
        "projets": [],
        "attentes": [],
        "nb_blocages": 0,
        "livre": None,
        "veille": None,
        "delegations": [],
        "avertissements": avertissements,
    }

    if not cfg.hub.is_dir() or not cfg.hub_mcp.is_dir():
        return fallback

    racine_src = _trouver_racine_import(cfg.hub_mcp)
    if racine_src is None:
        avertissements.append(f"Module hub_mcp.tableau introuvable dans {cfg.hub_mcp}")
        return fallback

    try:
        mod_tableau = _importer_hub_mcp_tableau(racine_src)
        donnees_fn = getattr(mod_tableau, "donnees_tableau")
        brut = donnees_fn(_construire_config_hub_mcp(cfg))
    except Exception as exc:
        avertissements.append(f"Impossible de charger hub_mcp.tableau : {exc}")
        return fallback

    if not isinstance(brut, dict):
        avertissements.append("hub_mcp.tableau.donnees_tableau n'a pas renvoyé un dictionnaire.")
        return fallback

    projets_bruts = brut.get("projets") if isinstance(brut.get("projets"), list) else []
    projets = _trier_forge_en_tete(projets_bruts)
    attentes = brut.get("attentes") if isinstance(brut.get("attentes"), list) else []
    delegations = brut.get("delegations") if isinstance(brut.get("delegations"), list) else []
    veille = brut.get("veille") if isinstance(brut.get("veille"), dict) else None
    livre = _filtrer_livre(brut.get("livre"))

    return {
        "disponible": True,
        "mis_a_jour": brut.get("mis_a_jour"),
        "projets": projets,
        "attentes": attentes,
        "nb_blocages": _compter_blocages(projets),
        "livre": livre,
        "veille": veille,
        "delegations": delegations,
        "avertissements": avertissements,
    }


class _ModuleAvancement(type(sys)):
    """Permet d'appeler `trone.noyau.avancement(cfg)` même si le sous-module porte le même nom."""

    def __call__(self, cfg: Config) -> dict[str, Any]:
        return avancement(cfg)


sys.modules[__name__].__class__ = _ModuleAvancement
