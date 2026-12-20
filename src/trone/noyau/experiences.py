"""Lecture résiliente des expériences et champions du Banc."""

from __future__ import annotations

import json
import re
import threading
import tomllib
from pathlib import Path
from typing import Any

from banc.erreurs import ErreurBanc
from banc.experiences import rapport as banc_rapport
from banc.variantes import Variante, empreinte as banc_empreinte

from ._outils import libelle_variante, valider_ident
from .config import Config
from .erreurs import ErreurTrone

_RE_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_CACHE_EXP_MAX = 512
_LOCK_CACHE_EXP = threading.Lock()
_CACHE_EXP: dict[
    Path,
    tuple[tuple[int, int, int], tuple[int, int, int] | None, dict[str, Any]],
] = {}


def _stat_clef(chemin: Path) -> tuple[int, int, int] | None:
    try:
        st = chemin.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def est_sha40(valeur: Any) -> bool:
    """Vérifie qu'une valeur est une empreinte Git hexadécimale exacte de 40 caractères."""
    return isinstance(valeur, str) and bool(_RE_SHA40.fullmatch(valeur))


def _charger_dossier_experience(dossier: Path) -> dict[str, Any]:
    fichier_exp = dossier / "experience.json"
    cle_exp = _stat_clef(fichier_exp)
    if cle_exp is None or not fichier_exp.is_file():
        raise ValueError("experience.json absent")

    fichier_verdict = dossier / "verdict.json"
    cle_verdict = _stat_clef(fichier_verdict) if fichier_verdict.is_file() else None

    try:
        cle_dossier = dossier.resolve()
    except OSError:
        cle_dossier = dossier

    with _LOCK_CACHE_EXP:
        en_cache = _CACHE_EXP.get(cle_dossier)
        if en_cache is not None and en_cache[0] == cle_exp and en_cache[1] == cle_verdict:
            return dict(en_cache[2])

    meta = json.loads(fichier_exp.read_text(encoding="utf-8"))
    if not isinstance(meta, dict):
        raise ValueError("experience.json n'est pas un objet JSON")

    ident_meta = meta.get("id")
    if not isinstance(ident_meta, str) or ident_meta != dossier.name:
        raise ValueError(
            f"identifiant d'expérience incohérent avec le dossier ({ident_meta!r} != {dossier.name!r})"
        )

    verdict: dict[str, Any] = {}
    if cle_verdict is not None:
        brut_verdict = json.loads(fichier_verdict.read_text(encoding="utf-8"))
        if not isinstance(brut_verdict, dict):
            raise ValueError("verdict.json n'est pas un objet JSON")
        verdict = brut_verdict

    resultat = dict(meta)
    resultat["id"] = dossier.name
    resultat["verdict"] = verdict
    resultat["decision"] = verdict.get("decision")
    resultat["dossier"] = str(dossier)

    with _LOCK_CACHE_EXP:
        if len(_CACHE_EXP) >= _CACHE_EXP_MAX and cle_dossier not in _CACHE_EXP:
            _CACHE_EXP.pop(next(iter(_CACHE_EXP)))
        _CACHE_EXP[cle_dossier] = (cle_exp, cle_verdict, dict(resultat))

    return resultat


def lister_experiences(cfg: Config) -> tuple[list[dict[str, Any]], list[str]]:
    """Lit les expériences du Banc de façon résiliente (fichiers et dossiers cachés ignorés)."""
    racine = cfg.experiences_dossier
    if not racine.is_dir():
        return [], []

    experiences: list[dict[str, Any]] = []
    avertissements: list[str] = []

    for entree in sorted(racine.iterdir(), key=lambda p: p.name, reverse=True):
        if entree.name.startswith(".") or not entree.is_dir():
            continue
        try:
            experiences.append(_charger_dossier_experience(entree))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            avertissements.append(f"Expérience corrompue ignorée ({entree.name}) : {exc}")

    experiences.sort(
        key=lambda e: (str(e.get("termine_le") or e.get("cree_le") or ""), str(e.get("id") or "")),
        reverse=True,
    )
    return experiences, avertissements


def lire_experience(cfg: Config, ident: str) -> dict[str, Any]:
    """Lit une expérience précise par identifiant, avec contrôle strict du nom."""
    ident = valider_ident(ident, nom_objet="identifiant d'expérience")
    dossier = cfg.experiences_dossier / ident
    if not dossier.is_dir():
        raise ErreurTrone("EXPERIENCE_INTROUVABLE", f"Expérience introuvable : {ident}")
    try:
        return _charger_dossier_experience(dossier)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ErreurTrone(
            "EXPERIENCE_INVALIDE",
            f"Traces invalides pour l'expérience {ident} : {exc}",
        ) from exc


def rapport(cfg: Config, ident: str) -> str:
    """Retourne le rapport Markdown brut d'une expérience."""
    ident = valider_ident(ident, nom_objet="identifiant d'expérience")
    try:
        return banc_rapport(ident, labo=cfg.labo)
    except ErreurBanc as exc:
        raise ErreurTrone("EXPERIENCE_INTROUVABLE", str(exc)) from exc


def _resoudre_empreinte_variante(variante: str) -> str:
    chemin_str, sep, ref = variante.rpartition("@")
    if not sep or not chemin_str.strip() or not ref.strip():
        raise ValueError(f"variante mal formée : {variante!r}")
    if est_sha40(ref):
        return ref
    sha = banc_empreinte(Variante(Path(chemin_str), ref))
    if not est_sha40(sha):
        raise ValueError(f"empreinte résolue invalide (SHA-40 attendu) : {sha!r}")
    return sha


def champion_actuel(cfg: Config, cartouche: str) -> dict[str, Any] | None:
    """Lit ~/.labo-ia/banc/champions/<cartouche>.toml et résout son empreinte SHA-40.

    Retourne None uniquement si le fichier est absent ; lève ErreurTrone('CHAMPION_INVALIDE')
    si le fichier existe mais est illisible, corrompu ou non résoluble vers un SHA-40.
    """
    cartouche = valider_ident(cartouche, nom_objet="nom de cartouche")
    fichier = cfg.champions_dossier / f"{cartouche}.toml"
    if not fichier.exists() and not fichier.is_symlink():
        return None
    if not fichier.is_file():
        raise ErreurTrone(
            "CHAMPION_INVALIDE",
            f"Le champion de {cartouche} n'est pas un fichier lisible : {fichier}",
        )
    try:
        with fichier.open("rb") as flux:
            data = tomllib.load(flux)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ErreurTrone(
            "CHAMPION_INVALIDE",
            f"Champion corrompu pour {cartouche} : {exc}",
        ) from exc
    variante = data.get("variante")
    if not isinstance(variante, str) or not variante.strip():
        raise ErreurTrone(
            "CHAMPION_INVALIDE",
            f"Champ 'variante' absent ou invalide dans le champion de {cartouche}.",
        )
    try:
        sha = _resoudre_empreinte_variante(variante.strip())
    except Exception as exc:
        raise ErreurTrone(
            "CHAMPION_INVALIDE",
            f"Empreinte du champion impossible à résoudre pour {cartouche} : {exc}",
        ) from exc
    return {
        "cartouche": cartouche,
        "variante": variante.strip(),
        "empreinte": sha,
        "libelle": libelle_variante(variante.strip(), sha),
        "defini_le": str(data.get("defini_le") or ""),
        "experience": str(data.get("experience") or ""),
    }
