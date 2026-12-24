"""Import Python strictement confiné à une racine disque, avec registre indépendant par paquet."""

from __future__ import annotations

import importlib
import re
import sys
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

from .erreurs import ErreurTrone

_RE_IDENT_PY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOCK_IMPORT = threading.Lock()

# Registre indépendant par paquet : seule une entrée de `sys.modules` qui est exactement
# l'un des objets chargés par le Trône pour ce paquet peut être réutilisée.
_REGISTRES_MODULES: dict[str, dict[str, ModuleType]] = {}


def _est_dans_paquet(nom: str, paquet: str) -> bool:
    return nom == paquet or nom.startswith(f"{paquet}.")


def chemin_confine(chemin: Path, racine: Path, *, est_dossier: bool = False) -> bool:
    """Vérifie que `chemin` existe et reste sous `racine` après résolution des liens symboliques."""
    try:
        if est_dossier:
            if not chemin.is_dir():
                return False
        else:
            if not chemin.is_file():
                return False
        resolu = chemin.resolve()
    except OSError:
        return False
    return resolu.is_relative_to(racine)


def module_est_confine(mod: Any, racine_src: Path) -> bool:
    """Vérifie que `__file__` d'un module chargé existe et reste sous `racine_src`."""
    fichier = getattr(mod, "__file__", None)
    if not isinstance(fichier, str) or not fichier:
        return False
    try:
        chemin_resolu = Path(fichier).resolve()
    except OSError:
        return False
    return chemin_resolu.is_relative_to(racine_src)


def _purger_paquet_verrouille(paquet: str) -> None:
    """Supprime uniquement les entrées `paquet` et `paquet.*` de `sys.modules` et de son registre."""
    for nom in [k for k in list(sys.modules) if _est_dans_paquet(k, paquet)]:
        sys.modules.pop(nom, None)
    registre = _REGISTRES_MODULES.get(paquet)
    if registre is not None:
        registre.clear()


def purger_paquet(paquet: str) -> None:
    """Purge un paquet de `sys.modules` et de son registre sans toucher aux autres paquets."""
    if not isinstance(paquet, str) or not _RE_IDENT_PY.fullmatch(paquet):
        return
    with _LOCK_IMPORT:
        _purger_paquet_verrouille(paquet)


def trouver_racine_import(
    racine: Path,
    paquet: str,
    *,
    modules_requis: tuple[str, ...] = ("__init__.py", "interface.py"),
) -> Path | None:
    """Repère la racine Python contenant un vrai paquet `paquet` confiné sous `racine`."""
    if not isinstance(paquet, str) or not _RE_IDENT_PY.fullmatch(paquet):
        return None
    try:
        if not racine.is_dir():
            return None
        racine_config = racine.resolve()
    except OSError:
        return None

    for candidat in (racine, racine / "src"):
        if not chemin_confine(candidat, racine_config, est_dossier=True):
            continue
        try:
            racine_src = candidat.resolve()
        except OSError:
            continue
        pkg_dir = candidat / paquet
        if not chemin_confine(pkg_dir, racine_src, est_dossier=True):
            continue
        if all(chemin_confine(pkg_dir / fic, racine_src) for fic in modules_requis):
            return racine_src
    return None


def paquet_disponible(
    racine: Path,
    paquet: str,
    *,
    modules_requis: tuple[str, ...] = ("__init__.py", "interface.py"),
) -> bool:
    """Retourne True si le paquet `paquet` confiné est présent sous `racine`."""
    return trouver_racine_import(racine, paquet, modules_requis=modules_requis) is not None


def _normaliser_nom_module(
    paquet: str, module: str, code_erreur: str
) -> tuple[str, tuple[str, ...]]:
    if not isinstance(paquet, str) or not _RE_IDENT_PY.fullmatch(paquet):
        raise ErreurTrone(code_erreur, f"Nom de paquet non autorisé : {paquet!r}.")
    if not isinstance(module, str) or not module:
        raise ErreurTrone(code_erreur, f"Nom de module {paquet} non autorisé : {module!r}.")

    if module == paquet:
        return paquet, ()
    if module.startswith(f"{paquet}."):
        segments = tuple(module.split(".")[1:])
        if not segments or any(not _RE_IDENT_PY.fullmatch(seg) for seg in segments):
            raise ErreurTrone(code_erreur, f"Nom de module {paquet} non autorisé : {module!r}.")
        return module, segments
    if "." not in module and _RE_IDENT_PY.fullmatch(module):
        return f"{paquet}.{module}", (module,)
    raise ErreurTrone(code_erreur, f"Nom de module {paquet} non autorisé : {module!r}.")


def _module_cible_confine(
    racine_src: Path, paquet: str, sous_segments: tuple[str, ...]
) -> bool:
    courant = racine_src / paquet
    if not chemin_confine(courant, racine_src, est_dossier=True):
        return False
    if not sous_segments:
        return chemin_confine(courant / "__init__.py", racine_src)
    for seg in sous_segments[:-1]:
        courant = courant / seg
        if not chemin_confine(courant, racine_src, est_dossier=True):
            return False
    dernier = sous_segments[-1]
    if chemin_confine(courant / f"{dernier}.py", racine_src):
        return True
    sous_pkg = courant / dernier
    return chemin_confine(sous_pkg, racine_src, est_dossier=True) and chemin_confine(
        sous_pkg / "__init__.py", racine_src
    )


def importer_module_confine(
    racine: Path,
    paquet: str,
    module: str,
    *,
    code_erreur: str | None = None,
    modules_requis: tuple[str, ...] = ("__init__.py", "interface.py"),
) -> ModuleType:
    """Importe un module de `paquet` strictement confiné à `racine`."""
    code = code_erreur or (
        f"{paquet.upper()}_INDISPONIBLE"
        if isinstance(paquet, str) and _RE_IDENT_PY.fullmatch(paquet)
        else "MODULE_INDISPONIBLE"
    )
    nom_complet, sous_segments = _normaliser_nom_module(paquet, module, code)

    racine_src = trouver_racine_import(racine, paquet, modules_requis=modules_requis)
    if racine_src is None:
        raise ErreurTrone(
            code,
            f"Le paquet {paquet} est introuvable dans {racine}.",
        )

    if not _module_cible_confine(racine_src, paquet, sous_segments):
        raise ErreurTrone(
            code,
            f"Le module {nom_complet} est introuvable ou hors de {racine_src}.",
        )

    racine_str = str(racine_src)
    with _LOCK_IMPORT:
        registre = _REGISTRES_MODULES.setdefault(paquet, {})

        # Refuser tout module du paquet déjà présent dans sys.modules hors contrôle du Trône
        for nom in list(sys.modules):
            if _est_dans_paquet(nom, paquet):
                mod_existant = sys.modules.get(nom)
                if mod_existant is not registre.get(nom) or not module_est_confine(
                    mod_existant, racine_src
                ):
                    raise ErreurTrone(
                        code,
                        f"Module {nom!r} présent dans sys.modules sans avoir été chargé par le Trône.",
                    )

        # Voie rapide : déjà chargé, identité et confinement vérifiés ci-dessus
        mod_deja = sys.modules.get(nom_complet)
        if mod_deja is not None:
            return mod_deja

        deja_presents = {nom for nom in sys.modules if _est_dans_paquet(nom, paquet)}
        sauvegarde_path = list(sys.path)
        try:
            sys.path[:] = [racine_str, *(p for p in sauvegarde_path if p != racine_str)]
            importlib.invalidate_caches()
            mod = importlib.import_module(nom_complet)
        except Exception as exc:
            for nom in list(sys.modules):
                if _est_dans_paquet(nom, paquet) and (
                    nom not in deja_presents
                    or not module_est_confine(sys.modules.get(nom), racine_src)
                ):
                    sys.modules.pop(nom, None)
            raise ErreurTrone(
                code,
                f"Impossible de charger {nom_complet} depuis {racine_src} : {exc}",
            ) from exc
        finally:
            sys.path[:] = sauvegarde_path

        # Contrôle post-import : tout module `paquet` / `paquet.*` doit rester sous racine_src
        a_verifier = {nom for nom in list(sys.modules) if _est_dans_paquet(nom, paquet)}
        if not module_est_confine(mod, racine_src) or any(
            not module_est_confine(sys.modules.get(nom), racine_src)
            for nom in a_verifier
        ):
            _purger_paquet_verrouille(paquet)
            raise ErreurTrone(
                code,
                f"Le module {nom_complet} chargé ne reste pas confiné sous {racine_src}.",
            )
        for nom in a_verifier:
            module_charge = sys.modules.get(nom)
            if module_charge is not None:
                registre[nom] = module_charge
        return mod
