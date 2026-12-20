"""Adaptateur du Trône vers l'interface de l'Atelier (import isolé depuis cfg.atelier)."""

from __future__ import annotations

import importlib
import re
import sys
import threading
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

from .config import Config
from .erreurs import ErreurTrone

VERSION_API_ATELIER = 1

_RE_IDENT_STRICT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_LOCK_IMPORT_ATELIER = threading.Lock()

TITRE_MAX = 200
TEXTE_MAX = 10000
REMARQUE_MAX = 5000
MOTIF_MAX = 1000
CLE_IDEMPOTENCE_MAX = 256


def _chemin_confine(chemin: Path, racine: Path, *, est_dossier: bool = False) -> bool:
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


def _module_est_confine(mod: Any, racine_src: Path) -> bool:
    """Vérifie que `__file__` d'un module chargé existe et reste sous `racine_src`."""
    fichier = getattr(mod, "__file__", None)
    if not isinstance(fichier, str) or not fichier:
        return False
    try:
        chemin_resolu = Path(fichier).resolve()
    except OSError:
        return False
    return chemin_resolu.is_relative_to(racine_src)


# Modules `atelier*` chargés par l'adaptateur lui-même : seule une entrée de `sys.modules` qui est
# exactement l'un de ces objets peut être réutilisée (un `__file__` se forge, une identité non).
_MODULES_CHARGES: dict[str, ModuleType] = {}


def _est_atelier(nom: str) -> bool:
    return nom == "atelier" or nom.startswith("atelier.")


def _purger_modules_atelier() -> None:
    """Supprime toutes les entrées `atelier` et `atelier.*` de `sys.modules` et du registre."""
    for nom in [k for k in list(sys.modules) if _est_atelier(k)]:
        sys.modules.pop(nom, None)
    _MODULES_CHARGES.clear()


def _trouver_racine_import(atelier_dir: Path) -> Path | None:
    """Repère la racine Python contenant un vrai paquet `atelier` confiné sous `atelier_dir`."""
    try:
        if not atelier_dir.is_dir():
            return None
        racine_config = atelier_dir.resolve()
    except OSError:
        return None

    for candidat in (atelier_dir, atelier_dir / "src"):
        if not _chemin_confine(candidat, racine_config, est_dossier=True):
            continue
        try:
            racine_src = candidat.resolve()
        except OSError:
            continue
        pkg_dir = candidat / "atelier"
        if not _chemin_confine(pkg_dir, racine_src, est_dossier=True):
            continue
        if (
            _chemin_confine(pkg_dir / "__init__.py", racine_src)
            and _chemin_confine(pkg_dir / "interface.py", racine_src)
        ):
            return racine_src
    return None


def atelier_disponible(cfg: Config) -> bool:
    """Retourne True si le paquet `atelier.interface` confiné est présent dans `cfg.atelier`."""
    return _trouver_racine_import(cfg.atelier) is not None


def _importer_atelier_module(cfg: Config, nom_module: str) -> ModuleType:
    """Importe un module `atelier.*` strictement confiné à la racine configurée `cfg.atelier`."""
    if nom_module != "atelier" and not nom_module.startswith("atelier."):
        raise ErreurTrone(
            "ATELIER_INDISPONIBLE",
            f"Nom de module Atelier non autorisé : {nom_module!r}.",
        )

    racine_src = _trouver_racine_import(cfg.atelier)
    if racine_src is None:
        raise ErreurTrone(
            "ATELIER_INDISPONIBLE",
            f"Le paquet Atelier est introuvable dans {cfg.atelier}.",
        )

    if nom_module == "atelier.config" and not _chemin_confine(
        racine_src / "atelier" / "config.py", racine_src
    ):
        raise ErreurTrone(
            "ATELIER_INDISPONIBLE",
            f"Le module atelier.config est introuvable ou hors de {racine_src}.",
        )

    racine_str = str(racine_src)
    with _LOCK_IMPORT_ATELIER:
        # Refuser tout module atelier / atelier.* déjà présent dans sys.modules depuis un autre chemin
        for nom in list(sys.modules):
            if _est_atelier(nom):
                mod_existant = sys.modules.get(nom)
                if mod_existant is not _MODULES_CHARGES.get(nom) or not _module_est_confine(
                    mod_existant, racine_src
                ):
                    raise ErreurTrone(
                        "ATELIER_INDISPONIBLE",
                        f"Module {nom!r} présent dans sys.modules sans avoir été chargé par le Trône.",
                    )

        # Placer toujours racine_str en position 0 de sys.path (en la retirant d'ailleurs)
        sauvegarde_path = list(sys.path)
        try:
            sys.path[:] = [racine_str, *(p for p in sauvegarde_path if p != racine_str)]
            importlib.invalidate_caches()
            mod = importlib.import_module(nom_module)
        except Exception as exc:
            # Purge d'éventuelles entrées atelier.* partiellement chargées hors racine
            for nom in list(sys.modules):
                if (nom == "atelier" or nom.startswith("atelier.")) and not _module_est_confine(
                    sys.modules.get(nom), racine_src
                ):
                    sys.modules.pop(nom, None)
            raise ErreurTrone(
                "ATELIER_INDISPONIBLE",
                f"Impossible de charger {nom_module} depuis {racine_src} : {exc}",
            ) from exc
        finally:
            sys.path[:] = sauvegarde_path

        # Contrôle post-import : atelier, atelier.interface, atelier.config et tout atelier.* doivent être sous racine_src
        a_verifier = {
            nom
            for nom in list(sys.modules)
            if nom == "atelier" or nom.startswith("atelier.")
        }
        for cle_critique in ("atelier", "atelier.interface", "atelier.config"):
            if cle_critique in sys.modules:
                a_verifier.add(cle_critique)

        if not _module_est_confine(mod, racine_src) or any(
            not _module_est_confine(sys.modules.get(nom), racine_src)
            for nom in a_verifier
        ):
            _purger_modules_atelier()
            raise ErreurTrone(
                "ATELIER_INDISPONIBLE",
                f"Le module {nom_module} chargé ne reste pas confiné sous {racine_src}.",
            )
        for nom in a_verifier:
            module_charge = sys.modules.get(nom)
            if module_charge is not None:
                _MODULES_CHARGES[nom] = module_charge
        return mod


def _cfg_atelier(cfg: Config) -> Path | None:
    """Chemin de configuration Atelier à transmettre à `atelier.interface`."""
    if cfg.atelier_config_chemin.is_file():
        return cfg.atelier_config_chemin
    return None


def _valider_ident_strict(valeur: Any, libelle: str) -> str:
    if not isinstance(valeur, str) or not _RE_IDENT_STRICT.fullmatch(valeur) or ".." in valeur:
        raise ErreurTrone("PARAMETRE_INVALIDE", f"{libelle} invalide : {valeur!r}")
    return valeur


def _valider_revision(revision: Any) -> int | None:
    if revision is None:
        return None
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ErreurTrone("PARAMETRE_INVALIDE", f"Révision invalide : {revision!r}")
    return revision


def _valider_cle_idempotence(cle: Any) -> str | None:
    if cle is None:
        return None
    if not isinstance(cle, str):
        raise ErreurTrone("PARAMETRE_INVALIDE", "La clé d'idempotence doit être une chaîne.")
    propre = cle.strip()
    if not propre:
        return None
    if len(propre) > CLE_IDEMPOTENCE_MAX:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"Clé d'idempotence trop longue (max {CLE_IDEMPOTENCE_MAX} caractères).",
        )
    return propre


def _valider_texte_obligatoire(valeur: Any, libelle: str, *, max_len: int) -> str:
    if not isinstance(valeur, str):
        raise ErreurTrone("PARAMETRE_INVALIDE", f"{libelle} doit être une chaîne.")
    propre = valeur.strip()
    if not propre:
        raise ErreurTrone("PARAMETRE_INVALIDE", f"{libelle} ne peut pas être vide.")
    if len(propre) > max_len:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"{libelle} dépasse {max_len} caractères ({len(propre)}).",
        )
    return propre


def _valider_texte_optionnel(valeur: Any, libelle: str, *, max_len: int) -> str | None:
    if valeur is None:
        return None
    if not isinstance(valeur, str):
        raise ErreurTrone("PARAMETRE_INVALIDE", f"{libelle} doit être une chaîne.")
    propre = valeur.strip()
    if not propre:
        return None
    if len(propre) > max_len:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"{libelle} dépasse {max_len} caractères ({len(propre)}).",
        )
    return propre


def _depiler_reponse(reponse: Any, *, action: str) -> Any:
    """Extrait `donnees` d'une réponse `atelier.interface` ou lève `ErreurTrone`."""
    if not isinstance(reponse, dict):
        raise ErreurTrone(
            "ERREUR_ATELIER",
            f"Réponse invalide de l'Atelier pour {action} (dictionnaire attendu).",
        )
    version = reponse.get("version_api")
    if version is not None and version != VERSION_API_ATELIER:
        raise ErreurTrone(
            "API_INCOMPATIBLE",
            f"Version d'API de l'Atelier non supportée : {version!r} (attendu : {VERSION_API_ATELIER}).",
            details={"version_api": version},
        )
    if reponse.get("ok") is True:
        return reponse.get("donnees")
    if reponse.get("ok") is False:
        err = reponse.get("erreur")
        if isinstance(err, dict):
            code = str(err.get("code") or "ERREUR_ATELIER")
            message = str(err.get("message") or f"Erreur de l'Atelier ({action}).")
            details = err.get("details")
            raise ErreurTrone(code, message, details=details)
        raise ErreurTrone("ERREUR_ATELIER", f"Erreur de l'Atelier ({action}).", details=err)
    raise ErreurTrone(
        "ERREUR_ATELIER",
        f"Enveloppe de réponse de l'Atelier invalide pour {action}.",
    )


def _appeler_interface(cfg: Config, nom_fonction: str, *args: Any, **kwargs: Any) -> Any:
    """Appelle une fonction de `atelier.interface` et convertit toute erreur en `ErreurTrone`."""
    mod = _importer_atelier_module(cfg, "atelier.interface")
    fn = getattr(mod, nom_fonction, None)
    if not callable(fn):
        raise ErreurTrone(
            "API_INCOMPATIBLE",
            f"Fonction {nom_fonction!r} absente de atelier.interface.",
        )
    try:
        reponse = fn(_cfg_atelier(cfg), *args, **kwargs)
    except ErreurTrone:
        raise
    except Exception as exc:
        code = getattr(exc, "code", None)
        message = getattr(exc, "message", None)
        if isinstance(code, str) and code:
            raise ErreurTrone(
                code,
                str(message or exc),
                details=getattr(exc, "details", None),
            ) from exc
        raise ErreurTrone(
            "ERREUR_ATELIER",
            f"Erreur lors de l'appel à atelier.interface.{nom_fonction} : {exc}",
        ) from exc
    return _depiler_reponse(reponse, action=nom_fonction)


def _lire_depots_depuis_toml(chemin: Path) -> list[str]:
    if not chemin.is_file():
        return []
    try:
        with chemin.open("rb") as flux:
            donnees = tomllib.load(flux)
    except (OSError, tomllib.TOMLDecodeError):
        return []
    depots = donnees.get("depots")
    if isinstance(depots, dict):
        return sorted(str(k).strip() for k in depots if isinstance(k, str) and k.strip())
    return []


def depots_atelier(cfg: Config) -> list[str]:
    """Retourne la liste triée des dépôts déclarés dans l'Atelier."""
    if not atelier_disponible(cfg):
        return []

    # 1. Fonction optionnelle `depots(cfg)` sur `atelier.interface`
    try:
        mod_iface = _importer_atelier_module(cfg, "atelier.interface")
        fn_depots = getattr(mod_iface, "depots", None)
        if callable(fn_depots):
            brut = fn_depots(_cfg_atelier(cfg))
            if isinstance(brut, dict) and "ok" in brut:
                donnees = _depiler_reponse(brut, action="depots")
            else:
                donnees = brut
            if isinstance(donnees, (list, tuple)):
                noms = sorted(str(x).strip() for x in donnees if isinstance(x, str) and x.strip())
                if noms:
                    return noms
            if isinstance(donnees, dict):
                noms = sorted(str(k).strip() for k in donnees if isinstance(k, str) and k.strip())
                if noms:
                    return noms
    except ErreurTrone:
        pass
    except Exception:
        pass

    # 2. `atelier.config.charger_config(...)` uniquement si `atelier/config.py` existe sous la racine
    racine_src = _trouver_racine_import(cfg.atelier)
    if racine_src is not None and _chemin_confine(racine_src / "atelier" / "config.py", racine_src):
        try:
            mod_cfg = _importer_atelier_module(cfg, "atelier.config")
            charger_fn = getattr(mod_cfg, "charger_config", None)
            if callable(charger_fn):
                at_cfg = charger_fn(_cfg_atelier(cfg))
                depots_obj = getattr(at_cfg, "depots", None)
                if isinstance(depots_obj, dict) and depots_obj:
                    return sorted(str(k).strip() for k in depots_obj if isinstance(k, str) and k.strip())
        except Exception:
            pass

    # 3. Lecture directe de `depots.toml` (depuis `fichier_depots` de config.toml ou chemin par défaut)
    chemin_depots = cfg.atelier_depots_chemin
    if cfg.atelier_config_chemin.is_file():
        try:
            with cfg.atelier_config_chemin.open("rb") as flux:
                at_toml = tomllib.load(flux)
            f_dep = at_toml.get("fichier_depots")
            if isinstance(f_dep, str) and f_dep.strip():
                chemin_depots = Path(f_dep).expanduser()
        except (OSError, tomllib.TOMLDecodeError):
            pass
    depots_toml = _lire_depots_depuis_toml(chemin_depots)
    if depots_toml:
        return depots_toml

    # 4. Secours : dépôts connus du Trône
    return sorted(cfg.depots_connus.keys())


def commandes(cfg: Config) -> list[dict[str, Any]]:
    """Retourne la liste résumée des commandes de l'Atelier."""
    donnees = _appeler_interface(cfg, "commandes")
    if not isinstance(donnees, list):
        raise ErreurTrone(
            "ERREUR_ATELIER",
            "atelier.interface.commandes n'a pas renvoyé une liste.",
        )
    return [dict(item) for item in donnees if isinstance(item, dict)]


def commande(cfg: Config, commande_id: str) -> dict[str, Any]:
    """Retourne le détail complet d'une commande de l'Atelier."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    donnees = _appeler_interface(cfg, "commande", cid)
    if not isinstance(donnees, dict):
        raise ErreurTrone(
            "ERREUR_ATELIER",
            "atelier.interface.commande n'a pas renvoyé un dictionnaire.",
        )
    return dict(donnees)


def mesures_atelier(cfg: Config) -> dict[str, Any]:
    """Retourne l'agrégation globale des mesures de l'Atelier."""
    donnees = _appeler_interface(cfg, "mesures_globales")
    if not isinstance(donnees, dict):
        raise ErreurTrone(
            "ERREUR_ATELIER",
            "atelier.interface.mesures_globales n'a pas renvoyé un dictionnaire.",
        )
    return dict(donnees)


def commander(
    cfg: Config,
    depot: str,
    titre: str,
    *,
    texte: str | None = None,
    idee: str | None = None,
    rapide: bool = False,
    cle_idempotence: str | None = None,
    lancer_travailleur: bool = True,
) -> dict[str, Any]:
    """Passe une nouvelle commande auprès de l'Atelier."""
    depot_ok = _valider_ident_strict(depot, "Dépôt")
    titre_ok = _valider_texte_obligatoire(titre, "Le titre", max_len=TITRE_MAX)
    texte_ok = _valider_texte_optionnel(texte, "La demande", max_len=TEXTE_MAX)
    idee_ok = _valider_ident_strict(idee, "Identifiant d'idée") if idee is not None and str(idee).strip() else None
    if texte_ok is None and idee_ok is None:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            "La demande (texte) ou l'identifiant d'idée est obligatoire.",
        )
    if not isinstance(rapide, bool):
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le paramètre 'rapide' doit être un booléen.")
    cle_ok = _valider_cle_idempotence(cle_idempotence)

    donnees = _appeler_interface(
        cfg,
        "commander",
        depot_ok,
        titre_ok,
        texte=texte_ok,
        idee=idee_ok,
        rapide=rapide,
        cle_idempotence=cle_ok,
        lancer_travailleur=lancer_travailleur,
    )
    if not isinstance(donnees, dict):
        raise ErreurTrone("ERREUR_ATELIER", "Réponse invalide lors de la création de commande.")
    return dict(donnees)


def valider_spec(
    cfg: Config,
    commande_id: str,
    *,
    revision: int | None = None,
    cle_idempotence: str | None = None,
    lancer_travailleur: bool = True,
) -> dict[str, Any]:
    """Valide la spécification proposée puis lance la fabrication (un seul geste de Massi)."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    rev = _valider_revision(revision)
    cle = _valider_cle_idempotence(cle_idempotence)
    donnees_val = _appeler_interface(cfg, "valider_spec", cid, revision=rev, cle_idempotence=cle)
    validee = dict(donnees_val) if isinstance(donnees_val, dict) else {"id": cid}

    rev_suiv = validee.get("revision")
    rev_fab = rev_suiv if isinstance(rev_suiv, int) and not isinstance(rev_suiv, bool) else None
    cle_fab = f"{cid}:{rev_fab}:lancer_fabrication" if rev_fab is not None else None
    try:
        donnees_fab = _appeler_interface(
            cfg,
            "lancer_fabrication",
            cid,
            revision=rev_fab,
            cle_idempotence=cle_fab,
            lancer_travailleur=lancer_travailleur,
        )
    except ErreurTrone as exc:
        validee["fabrication_lancee"] = False
        validee["erreur_lancement"] = exc.to_dict()
        return validee

    resultat = dict(donnees_fab) if isinstance(donnees_fab, dict) else dict(validee)
    resultat["fabrication_lancee"] = True
    return resultat


def corriger_spec(
    cfg: Config,
    commande_id: str,
    remarque: str,
    *,
    revision: int | None = None,
    cle_idempotence: str | None = None,
    lancer_travailleur: bool = True,
) -> dict[str, Any]:
    """Demande une correction de la spécification avec une remarque."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    rem = _valider_texte_obligatoire(remarque, "La remarque", max_len=REMARQUE_MAX)
    rev = _valider_revision(revision)
    cle = _valider_cle_idempotence(cle_idempotence)
    donnees = _appeler_interface(
        cfg,
        "corriger_spec",
        cid,
        rem,
        revision=rev,
        cle_idempotence=cle,
        lancer_travailleur=lancer_travailleur,
    )
    return dict(donnees) if isinstance(donnees, dict) else {"id": cid}


def lancer_fabrication(
    cfg: Config,
    commande_id: str,
    *,
    revision: int | None = None,
    cle_idempotence: str | None = None,
    lancer_travailleur: bool = True,
) -> dict[str, Any]:
    """Lance la fabrication d'une commande en attente."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    rev = _valider_revision(revision)
    cle = _valider_cle_idempotence(cle_idempotence)
    donnees = _appeler_interface(
        cfg,
        "lancer_fabrication",
        cid,
        revision=rev,
        cle_idempotence=cle,
        lancer_travailleur=lancer_travailleur,
    )
    return dict(donnees) if isinstance(donnees, dict) else {"id": cid}


def accepter(
    cfg: Config,
    commande_id: str,
    *,
    revision: int | None = None,
    cle_idempotence: str | None = None,
    lancer_travailleur: bool = False,
) -> dict[str, Any]:
    """Accepte une commande livrée (Touch ID `forge-atelier` géré par l'Atelier)."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    rev = _valider_revision(revision)
    cle = _valider_cle_idempotence(cle_idempotence)
    donnees = _appeler_interface(
        cfg,
        "accepter",
        cid,
        revision=rev,
        cle_idempotence=cle,
        lancer_travailleur=lancer_travailleur,
    )
    return dict(donnees) if isinstance(donnees, dict) else {"id": cid}


def renvoyer(
    cfg: Config,
    commande_id: str,
    remarque: str,
    *,
    revision: int | None = None,
    cle_idempotence: str | None = None,
) -> dict[str, Any]:
    """Renvoie une commande livrée avec une remarque pour une passe supplémentaire."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    rem = _valider_texte_obligatoire(remarque, "La remarque", max_len=REMARQUE_MAX)
    rev = _valider_revision(revision)
    cle = _valider_cle_idempotence(cle_idempotence)
    donnees = _appeler_interface(
        cfg,
        "renvoyer",
        cid,
        rem,
        revision=rev,
        cle_idempotence=cle,
    )
    return dict(donnees) if isinstance(donnees, dict) else {"id": cid}


def abandonner(
    cfg: Config,
    commande_id: str,
    *,
    motif: str | None = None,
    revision: int | None = None,
    cle_idempotence: str | None = None,
) -> dict[str, Any]:
    """Abandonne une commande."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    motif_ok = _valider_texte_optionnel(motif, "Le motif", max_len=MOTIF_MAX)
    rev = _valider_revision(revision)
    cle = _valider_cle_idempotence(cle_idempotence)
    donnees = _appeler_interface(
        cfg,
        "abandonner",
        cid,
        motif=motif_ok,
        revision=rev,
        cle_idempotence=cle,
    )
    return dict(donnees) if isinstance(donnees, dict) else {"id": cid}


def reessayer(
    cfg: Config,
    commande_id: str,
    *,
    revision: int | None = None,
    cle_idempotence: str | None = None,
    lancer_travailleur: bool = True,
) -> dict[str, Any]:
    """Réessaie une commande en échec, en conflit ou en attente d'envoi."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    rev = _valider_revision(revision)
    cle = _valider_cle_idempotence(cle_idempotence)
    donnees = _appeler_interface(
        cfg,
        "reessayer",
        cid,
        revision=rev,
        cle_idempotence=cle,
        lancer_travailleur=lancer_travailleur,
    )
    return dict(donnees) if isinstance(donnees, dict) else {"id": cid}


def reprendre(
    cfg: Config,
    commande_id: str,
    *,
    revision: int | None = None,
    cle_idempotence: str | None = None,
    lancer_travailleur: bool = True,
) -> dict[str, Any]:
    """Reprend une commande interrompue."""
    cid = _valider_ident_strict(commande_id, "Identifiant de commande")
    rev = _valider_revision(revision)
    cle = _valider_cle_idempotence(cle_idempotence)
    donnees = _appeler_interface(
        cfg,
        "reprendre",
        cid,
        revision=rev,
        cle_idempotence=cle,
        lancer_travailleur=lancer_travailleur,
    )
    return dict(donnees) if isinstance(donnees, dict) else {"id": cid}


class _ModuleCommandes(type(sys)):
    """Permet d'appeler `trone.noyau.commandes(cfg)` même si le sous-module porte le même nom."""

    def __call__(self, cfg: Config) -> list[dict[str, Any]]:
        return commandes(cfg)


sys.modules[__name__].__class__ = _ModuleCommandes
