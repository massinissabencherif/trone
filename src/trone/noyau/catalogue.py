"""Recherche dans le catalogue des Archives de la Forge."""

from __future__ import annotations

from typing import Any

from archives.catalogue import charger as charger_catalogue
from archives.catalogue import chercher as chercher_catalogue

from .config import Config


def chercher(cfg: Config, texte: str) -> list[dict[str, Any]]:
    """Recherche des fiches dans le catalogue (id, type, nom, résumé, chemin)."""
    if not isinstance(texte, str) or not texte.strip():
        return []
    if not (cfg.archives / "catalogue").is_dir():
        return []
    fiches = charger_catalogue(cfg.archives)
    trouvees = chercher_catalogue(fiches, texte)
    return [
        {
            "id": str(fiche.get("id") or ""),
            "type": str(fiche.get("type") or ""),
            "nom": str(fiche.get("nom") or ""),
            "resume": str(fiche.get("resume") or ""),
            "statut": str(fiche.get("statut") or ""),
            "chemin": str(fiche.get("_chemin") or ""),
        }
        for fiche in trouvees
    ]
