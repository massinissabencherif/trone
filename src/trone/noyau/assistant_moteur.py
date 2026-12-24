"""Adaptateur du Trône vers le moteur de l'assistant (import confiné depuis cfg.assistant)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import stat
import threading
from pathlib import Path
from typing import Any

from . import assistant as assistant_idees
from . import commandes as commandes_atelier
from ._outils import maintenant_iso, verrou_exclusif
from .config import Config
from .confinement import importer_module_confine, paquet_disponible
from .erreurs import ErreurTrone

VERSION_API_ASSISTANT = 1
MESSAGE_MIN = 1
MESSAGE_MAX = 20_000
CHEMIN_SOURCE_MAX = 512
TAILLE_SOURCE_MAX = 500 * 1024
EXTENSIONS_SOURCE_AUTORISEES: frozenset[str] = frozenset(
    {".md", ".txt", ".json", ".jsonl", ".toml", ".py"}
)

_RE_IDENT_STRICT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_RE_SUFFIXE_LIGNES = re.compile(r"^(.*):([0-9]+)(?:-([0-9]+))?$")
_MODULES_REQUIS_ASSISTANT: tuple[str, ...] = ("__init__.py", "interface.py", "config.py")
_TYPES_PROPOSITION_AUTORISES: frozenset[str] = frozenset({"idee", "commande", "analyse", "etude"})

_LOCK_VERROUS_PROPOSITIONS = threading.Lock()
_VERROUS_PROPOSITIONS: dict[str, threading.Lock] = {}

_LOCK_CACHE_CONFIG = threading.Lock()
# (assistant_src, assistant_dossier, id(mod_cfg)) -> ((mtime_ns, size) | None, config_obj)
_CACHE_CONFIG_ASSISTANT: dict[
    tuple[str, str, int],
    tuple[tuple[int, int] | None, Any],
] = {}


def _verrou_thread_proposition(cle: str) -> threading.Lock:
    with _LOCK_VERROUS_PROPOSITIONS:
        verrou = _VERROUS_PROPOSITIONS.get(cle)
        if verrou is None:
            verrou = threading.Lock()
            _VERROUS_PROPOSITIONS[cle] = verrou
        return verrou


def assistant_disponible(cfg: Config) -> bool:
    """Retourne True si le paquet `assistant` confiné est présent sous `cfg.assistant`."""
    return paquet_disponible(
        cfg.assistant,
        "assistant",
        modules_requis=_MODULES_REQUIS_ASSISTANT,
    )


def _valider_ident_assistant(valeur: Any, libelle: str) -> str:
    if not isinstance(valeur, str) or not _RE_IDENT_STRICT.fullmatch(valeur):
        raise ErreurTrone("PARAMETRE_INVALIDE", f"{libelle} invalide : {valeur!r}")
    return valeur


def _valider_message(message: Any) -> str:
    if not isinstance(message, str):
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le message doit être une chaîne.")
    if len(message) < MESSAGE_MIN or not message.strip():
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le message ne peut pas être vide.")
    if len(message) > MESSAGE_MAX:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"Le message dépasse {MESSAGE_MAX} caractères ({len(message)}).",
        )
    return message


def _valider_entier_positif_ou_nul(valeur: Any, libelle: str) -> int:
    if isinstance(valeur, bool) or not isinstance(valeur, int) or valeur < 0:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"{libelle} doit être un entier positif ou nul.",
        )
    return valeur


def _empreinte_config_toml(chemin: Path) -> tuple[int, int] | None:
    try:
        st = chemin.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _charger_config_assistant(cfg: Config) -> Any:
    """Charge la configuration via `assistant.config.charger_config`, mise en cache sur mtime/taille de `config.toml`."""
    mod_cfg = importer_module_confine(
        cfg.assistant,
        "assistant",
        "assistant.config",
        code_erreur="ASSISTANT_INDISPONIBLE",
        modules_requis=_MODULES_REQUIS_ASSISTANT,
    )
    charger_fn = getattr(mod_cfg, "charger_config", None)
    if not callable(charger_fn):
        raise ErreurTrone(
            "API_INCOMPATIBLE",
            "Fonction 'charger_config' absente de assistant.config.",
        )

    cle = (str(cfg.assistant), str(cfg.assistant_dossier), id(mod_cfg))
    empreinte = _empreinte_config_toml(cfg.assistant_config_chemin)
    with _LOCK_CACHE_CONFIG:
        en_cache = _CACHE_CONFIG_ASSISTANT.get(cle)
        if en_cache is not None and en_cache[0] == empreinte:
            return en_cache[1]

    try:
        as_cfg = charger_fn(dossier=cfg.assistant_dossier)
    except ErreurTrone:
        raise
    except Exception as exc:
        raise ErreurTrone(
            "ASSISTANT_INDISPONIBLE",
            f"Impossible de charger la configuration de l'assistant : {exc}",
        ) from exc

    with _LOCK_CACHE_CONFIG:
        if len(_CACHE_CONFIG_ASSISTANT) >= 16 and cle not in _CACHE_CONFIG_ASSISTANT:
            _CACHE_CONFIG_ASSISTANT.clear()
        _CACHE_CONFIG_ASSISTANT[cle] = (empreinte, as_cfg)
    return as_cfg


def _depiler_reponse(reponse: Any, *, action: str) -> Any:
    """Extrait `donnees` d'une réponse `assistant.interface` ou lève `ErreurTrone`."""
    if not isinstance(reponse, dict):
        raise ErreurTrone(
            "ERREUR_ASSISTANT",
            f"Réponse invalide de l'assistant pour {action} (dictionnaire attendu).",
        )
    version = reponse.get("version_api")
    if version is not None and version != VERSION_API_ASSISTANT:
        raise ErreurTrone(
            "API_INCOMPATIBLE",
            f"Version d'API de l'assistant non supportée : {version!r} "
            f"(attendu : {VERSION_API_ASSISTANT}).",
            details={"version_api": version},
        )
    if reponse.get("ok") is True:
        return reponse.get("donnees")
    if reponse.get("ok") is False:
        err = reponse.get("erreur")
        if isinstance(err, dict):
            code = str(err.get("code") or "ERREUR_ASSISTANT")
            message = str(err.get("message") or f"Erreur de l'assistant ({action}).")
            details = err.get("details")
            raise ErreurTrone(code, message, details=details)
        raise ErreurTrone("ERREUR_ASSISTANT", f"Erreur de l'assistant ({action}).", details=err)
    raise ErreurTrone(
        "ERREUR_ASSISTANT",
        f"Enveloppe de réponse de l'assistant invalide pour {action}.",
    )


def _appeler_interface(cfg: Config, nom_fonction: str, *args: Any, **kwargs: Any) -> Any:
    """Appelle une fonction de `assistant.interface` et traduit toute erreur en `ErreurTrone`."""
    mod = importer_module_confine(
        cfg.assistant,
        "assistant",
        "assistant.interface",
        code_erreur="ASSISTANT_INDISPONIBLE",
        modules_requis=_MODULES_REQUIS_ASSISTANT,
    )
    fn = getattr(mod, nom_fonction, None)
    if not callable(fn):
        raise ErreurTrone(
            "API_INCOMPATIBLE",
            f"Fonction {nom_fonction!r} absente de assistant.interface.",
        )
    as_cfg = _charger_config_assistant(cfg)
    try:
        reponse = fn(as_cfg, *args, **kwargs)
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
            "ERREUR_ASSISTANT",
            f"Erreur lors de l'appel à assistant.interface.{nom_fonction} : {exc}",
        ) from exc
    return _depiler_reponse(reponse, action=nom_fonction)


def demarrer_tour(
    cfg: Config,
    conversation_id: str | None,
    message: str,
) -> dict[str, Any]:
    """Démarre un tour de conversation auprès du moteur de l'assistant."""
    cid = (
        _valider_ident_assistant(conversation_id, "Identifiant de conversation")
        if conversation_id is not None
        else None
    )
    msg = _valider_message(message)
    donnees = _appeler_interface(cfg, "demarrer_tour", cid, msg)
    if not isinstance(donnees, dict):
        raise ErreurTrone(
            "ERREUR_ASSISTANT",
            "assistant.interface.demarrer_tour n'a pas renvoyé un dictionnaire.",
        )
    return dict(donnees)


def lire_evenements(
    cfg: Config,
    conversation_id: str,
    tour_id: str,
    apres: int = 0,
) -> dict[str, Any]:
    """Lit les événements d'un tour après le curseur `apres` (aucune écriture dans le Trône)."""
    cid = _valider_ident_assistant(conversation_id, "Identifiant de conversation")
    tid = _valider_ident_assistant(tour_id, "Identifiant de tour")
    curseur = _valider_entier_positif_ou_nul(apres, "Le curseur 'apres'")
    donnees = _appeler_interface(cfg, "lire_evenements", cid, tid, apres=curseur)
    if not isinstance(donnees, dict):
        raise ErreurTrone(
            "ERREUR_ASSISTANT",
            "assistant.interface.lire_evenements n'a pas renvoyé un dictionnaire.",
        )
    return dict(donnees)


def arreter_tour(
    cfg: Config,
    conversation_id: str,
    tour_id: str,
) -> dict[str, Any]:
    """Arrête un tour actif auprès du moteur de l'assistant."""
    cid = _valider_ident_assistant(conversation_id, "Identifiant de conversation")
    tid = _valider_ident_assistant(tour_id, "Identifiant de tour")
    donnees = _appeler_interface(cfg, "arreter_tour", cid, tid)
    if not isinstance(donnees, dict):
        raise ErreurTrone(
            "ERREUR_ASSISTANT",
            "assistant.interface.arreter_tour n'a pas renvoyé un dictionnaire.",
        )
    return dict(donnees)


def conversations(cfg: Config) -> dict[str, Any]:
    """Liste les conversations enregistrées par l'assistant."""
    donnees = _appeler_interface(cfg, "conversations")
    if isinstance(donnees, dict) and isinstance(donnees.get("conversations"), list):
        return {"conversations": [dict(c) for c in donnees["conversations"] if isinstance(c, dict)]}
    if isinstance(donnees, list):
        return {"conversations": [dict(c) for c in donnees if isinstance(c, dict)]}
    raise ErreurTrone(
        "ERREUR_ASSISTANT",
        "assistant.interface.conversations n'a pas renvoyé une liste de conversations.",
    )


def _commandes_liees_conversation(cfg: Config, conversation_id: str) -> list[dict[str, Any]]:
    """Retourne les commandes de l'Atelier liées à `conversation_id` (liste vide si Atelier indisponible)."""
    if not commandes_atelier.atelier_disponible(cfg):
        return []
    try:
        toutes = commandes_atelier.commandes(cfg)
    except ErreurTrone:
        return []
    return [dict(cmd) for cmd in toutes if cmd.get("conversation_id") == conversation_id]


def conversation(cfg: Config, conversation_id: str) -> dict[str, Any]:
    """Retourne une conversation enrichie des commandes Atelier liées (`conversation_id`)."""
    cid = _valider_ident_assistant(conversation_id, "Identifiant de conversation")
    donnees = _appeler_interface(cfg, "conversation", cid)
    if not isinstance(donnees, dict):
        raise ErreurTrone(
            "ERREUR_ASSISTANT",
            "assistant.interface.conversation n'a pas renvoyé un dictionnaire.",
        )
    resultat = dict(donnees)
    resultat["commandes"] = _commandes_liees_conversation(cfg, cid)
    return resultat


# ── Exécution idempotente et durable des propositions ────────────────────────


def cle_idempotence_proposition(
    conversation_id: str,
    tour_id: str,
    index: int,
) -> str:
    """Calcule une clé d'idempotence stable tirée de `(conversation_id, tour_id, index)`."""
    cid = _valider_ident_assistant(conversation_id, "Identifiant de conversation")
    tid = _valider_ident_assistant(tour_id, "Identifiant de tour")
    idx = _valider_entier_positif_ou_nul(index, "L'index de proposition")
    empreinte = hashlib.sha256(f"{cid}\0{tid}\0{idx}".encode("utf-8")).hexdigest()
    return f"assistant-prop-{empreinte[:32]}"


def _assurer_dossier_reservations(cfg: Config) -> Path:
    dossier = cfg.reservations_propositions_dossier
    if dossier.is_symlink():
        raise ErreurTrone(
            "LIEN_SYMBOLIQUE_INTERDIT",
            "Le dossier de réservations des propositions ne peut pas être un lien symbolique.",
        )
    dossier.mkdir(parents=True, exist_ok=True)
    os.chmod(dossier, 0o700)
    return dossier


def _lire_reservation(fichier: Path) -> dict[str, Any] | None:
    if fichier.is_symlink():
        raise ErreurTrone(
            "LIEN_SYMBOLIQUE_INTERDIT",
            "Fichier de réservation en lien symbolique interdit.",
        )
    if not fichier.is_file():
        return None
    try:
        donnees = json.loads(fichier.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ErreurTrone(
            "EXECUTION_INCERTAINE",
            f"Réservation illisible : exécution non rejouée par sécurité ({exc}).",
        ) from exc
    if not isinstance(donnees, dict):
        raise ErreurTrone(
            "EXECUTION_INCERTAINE",
            "Réservation corrompue : exécution non rejouée par sécurité.",
        )
    return donnees


def _ecrire_reservation_atomique(fichier: Path, donnees: dict[str, Any]) -> None:
    if fichier.is_symlink():
        raise ErreurTrone(
            "LIEN_SYMBOLIQUE_INTERDIT",
            "Fichier de réservation en lien symbolique interdit.",
        )
    contenu = (json.dumps(donnees, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )
    temporaire = fichier.with_name(f".{fichier.name}.{secrets.token_hex(6)}.tmp")
    fd = os.open(str(temporaire), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as flux:
            flux.write(contenu)
            flux.flush()
            os.fsync(flux.fileno())
        os.replace(temporaire, fichier)
        os.chmod(fichier, 0o600)
    except Exception:
        try:
            temporaire.unlink()
        except OSError:
            pass
        raise


def _valider_proposition_locale(prop: Any) -> tuple[str, dict[str, Any]]:
    """Revalide la structure d'une proposition relue depuis le moteur avant tout effet."""
    if not isinstance(prop, dict):
        raise ErreurTrone("PROPOSITION_INVALIDE", "La proposition stockée n'est pas un objet.")
    prop_type = prop.get("type")
    if not isinstance(prop_type, str) or prop_type not in _TYPES_PROPOSITION_AUTORISES:
        raise ErreurTrone(
            "PROPOSITION_INVALIDE",
            f"Type de proposition non supporté : {prop_type!r}.",
        )

    if prop_type == "idee":
        texte = prop.get("texte")
        if (
            not isinstance(texte, str)
            or not texte.strip()
            or len(texte.strip()) > assistant_idees.TEXTE_IDEE_MAX
        ):
            raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition d'idée invalide (texte).")
        return prop_type, {"type": "idee", "texte": texte.strip()}

    if prop_type == "commande":
        depot = prop.get("depot")
        titre = prop.get("titre")
        texte = prop.get("texte")
        if not isinstance(depot, str) or not depot.strip():
            raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition de commande invalide (dépôt).")
        if not isinstance(titre, str) or not titre.strip():
            raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition de commande invalide (titre).")
        if not isinstance(texte, str) or not texte.strip():
            raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition de commande invalide (texte).")
        # Une commande proposée par l'assistant est TOUJOURS en voie normale.
        return prop_type, {
            "type": "commande",
            "depot": depot.strip(),
            "titre": titre.strip(),
            "texte": texte.strip(),
        }

    if prop_type == "analyse":
        question = prop.get("question")
        cible = prop.get("cible")
        agents = prop.get("agents")
        if not isinstance(question, str) or not question.strip():
            raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition d'analyse invalide (question).")
        if not isinstance(cible, dict) or not cible:
            raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition d'analyse invalide (cible).")
        if agents is not None and (
            not isinstance(agents, list) or not agents or any(not isinstance(a, str) for a in agents)
        ):
            raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition d'analyse invalide (agents).")
        return prop_type, {
            "type": "analyse",
            "question": question.strip(),
            "cible": dict(cible),
            "agents": list(agents) if agents is not None else None,
        }

    # etude
    depot = prop.get("depot")
    question = prop.get("question")
    if not isinstance(depot, str) or not depot.strip():
        raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition d'étude invalide (dépôt).")
    if not isinstance(question, str) or not question.strip():
        raise ErreurTrone("PROPOSITION_INVALIDE", "Proposition d'étude invalide (question).")
    return prop_type, {
        "type": "etude",
        "depot": depot.strip(),
        "question": question.strip(),
    }


def _declencher_effet_proposition(
    cfg: Config,
    prop_type: str,
    prop_valide: dict[str, Any],
    *,
    conversation_id: str,
    cle_idempotence: str,
) -> dict[str, Any]:
    if prop_type == "idee":
        idee = assistant_idees.noter_idee(cfg, prop_valide["texte"])
        return {
            "type": "idee",
            "id": idee["id"],
            "idee_id": idee["id"],
            "texte": idee["texte"],
            "etat": idee["etat"],
        }

    if prop_type == "commande":
        cmd = commandes_atelier.commander(
            cfg,
            prop_valide["depot"],
            prop_valide["titre"],
            texte=prop_valide["texte"],
            rapide=False,
            conversation_id=conversation_id,
            cle_idempotence=cle_idempotence,
        )
        return {
            "type": "commande",
            "id": cmd["id"],
            "commande_id": cmd["id"],
            "depot": cmd.get("depot"),
            "titre": cmd.get("titre"),
            "voie": cmd.get("voie", "normale"),
            "etat": cmd.get("etat"),
            "nature": cmd.get("nature", "modification"),
        }

    if prop_type == "analyse":
        cmd = commandes_atelier.commander_analyse(
            cfg,
            prop_valide["question"],
            prop_valide["cible"],
            agents=prop_valide["agents"],
            conversation_id=conversation_id,
            cle_idempotence=cle_idempotence,
        )
        return {
            "type": "analyse",
            "id": cmd["id"],
            "commande_id": cmd["id"],
            "depot": cmd.get("depot"),
            "titre": cmd.get("titre"),
            "etat": cmd.get("etat"),
            "nature": cmd.get("nature", "analyse"),
        }

    # etude
    cmd = commandes_atelier.commander_etude(
        cfg,
        prop_valide["question"],
        prop_valide["depot"],
        conversation_id=conversation_id,
        cle_idempotence=cle_idempotence,
    )
    return {
        "type": "etude",
        "id": cmd["id"],
        "commande_id": cmd["id"],
        "depot": cmd.get("depot"),
        "titre": cmd.get("titre"),
        "etat": cmd.get("etat"),
        "nature": cmd.get("nature", "etude"),
    }


def executer_proposition(
    cfg: Config,
    conversation_id: str,
    tour_id: str,
    index: int,
) -> dict[str, Any]:
    """Relit la proposition stockée, réserve durablement sous verrou, exécute l'effet puis note l'action."""
    cid = _valider_ident_assistant(conversation_id, "Identifiant de conversation")
    tid = _valider_ident_assistant(tour_id, "Identifiant de tour")
    idx = _valider_entier_positif_ou_nul(index, "L'index de proposition")
    if not assistant_disponible(cfg):
        raise ErreurTrone(
            "ASSISTANT_INDISPONIBLE",
            f"Le paquet assistant est introuvable dans {cfg.assistant}.",
        )
    cle = cle_idempotence_proposition(cid, tid, idx)

    dossier_res = _assurer_dossier_reservations(cfg)
    fichier_verrou = dossier_res / f"{cle}.lock"
    fichier_res = dossier_res / f"{cle}.json"

    with _verrou_thread_proposition(cle):
        with verrou_exclusif(
            fichier_verrou,
            bloquant=True,
            message_occupe="Exécution de cette proposition déjà en cours.",
        ):
            reservation = _lire_reservation(fichier_res)

            # 1. Déjà terminée et notée : retour idempotent immédiat sans aucun effet
            if (
                reservation is not None
                and reservation.get("etat") == "terminee"
                and reservation.get("action_notee") is True
                and isinstance(reservation.get("resultat"), dict)
            ):
                resultat_sauve = dict(reservation["resultat"])
                return {
                    "conversation_id": cid,
                    "tour_id": tid,
                    "index": idx,
                    "cle_idempotence": cle,
                    "type": str(reservation.get("type") or resultat_sauve.get("type") or ""),
                    "deja_executee": True,
                    "resultat": resultat_sauve,
                    "action": reservation.get("action"),
                }

            # 2. Effet déjà effectué mais plantage avant/pendant noter_action : on complète uniquement noter_action
            if (
                reservation is not None
                and reservation.get("etat") == "effet_effectue"
                and isinstance(reservation.get("resultat"), dict)
            ):
                resultat_sauve = dict(reservation["resultat"])
                rep_action = _appeler_interface(cfg, "noter_action", cid, tid, idx, resultat_sauve)
                action_obj = rep_action.get("action") if isinstance(rep_action, dict) else None
                reservation_terminee = {
                    **reservation,
                    "etat": "terminee",
                    "action_notee": True,
                    "action": action_obj,
                    "modifie_le": maintenant_iso(),
                }
                _ecrire_reservation_atomique(fichier_res, reservation_terminee)
                return {
                    "conversation_id": cid,
                    "tour_id": tid,
                    "index": idx,
                    "cle_idempotence": cle,
                    "type": str(reservation.get("type") or resultat_sauve.get("type") or ""),
                    "deja_executee": True,
                    "resultat": resultat_sauve,
                    "action": action_obj,
                }

            # 3. Relecture et revalidation de la proposition depuis le stockage du moteur
            info_prop = _appeler_interface(cfg, "proposition", cid, tid, idx)
            if not isinstance(info_prop, dict):
                raise ErreurTrone(
                    "ERREUR_ASSISTANT",
                    "assistant.interface.proposition n'a pas renvoyé un dictionnaire.",
                )

            # Déjà notée côté moteur (même si la réservation locale était absente ou en_cours)
            action_existante = info_prop.get("action")
            if isinstance(action_existante, dict) and isinstance(
                action_existante.get("resultat"), dict
            ):
                resultat_existant = dict(action_existante["resultat"])
                prop_type_ex = str(
                    resultat_existant.get("type")
                    or (
                        info_prop.get("proposition", {}).get("type")
                        if isinstance(info_prop.get("proposition"), dict)
                        else ""
                    )
                )
                now = maintenant_iso()
                _ecrire_reservation_atomique(
                    fichier_res,
                    {
                        "version": 1,
                        "cle_idempotence": cle,
                        "conversation_id": cid,
                        "tour_id": tid,
                        "index": idx,
                        "type": prop_type_ex,
                        "etat": "terminee",
                        "cree_le": (reservation or {}).get("cree_le") or now,
                        "modifie_le": now,
                        "resultat": resultat_existant,
                        "action_notee": True,
                        "action": action_existante,
                    },
                )
                return {
                    "conversation_id": cid,
                    "tour_id": tid,
                    "index": idx,
                    "cle_idempotence": cle,
                    "type": prop_type_ex,
                    "deja_executee": True,
                    "resultat": resultat_existant,
                    "action": action_existante,
                }

            prop_type, prop_valide = _valider_proposition_locale(info_prop.get("proposition"))

            # 4. Réservation précédente restée `en_cours` (plantage pendant l'effet)
            if reservation is not None and reservation.get("etat") == "en_cours":
                if prop_type == "idee":
                    raise ErreurTrone(
                        "EXECUTION_INCERTAINE",
                        "L'exécution précédente de cette proposition d'idée s'est interrompue dans "
                        "un état incertain ; elle n'est pas rejouée pour éviter un doublon.",
                        details={
                            "conversation_id": cid,
                            "tour_id": tid,
                            "index": idx,
                            "cle_idempotence": cle,
                        },
                    )
                # Pour commande / analyse / etude, l'Atelier est idempotent sur `cle_idempotence`.

            # 5. Écriture durable de la réservation AVANT tout effet en aval
            now = maintenant_iso()
            etat_res = {
                "version": 1,
                "cle_idempotence": cle,
                "conversation_id": cid,
                "tour_id": tid,
                "index": idx,
                "type": prop_type,
                "etat": "en_cours",
                "cree_le": (reservation or {}).get("cree_le") or now,
                "modifie_le": now,
                "resultat": None,
                "action_notee": False,
                "action": None,
            }
            _ecrire_reservation_atomique(fichier_res, etat_res)

            # 6. Effet en aval (avec clé d'idempotence transmise à l'Atelier)
            resultat = _declencher_effet_proposition(
                cfg,
                prop_type,
                prop_valide,
                conversation_id=cid,
                cle_idempotence=cle,
            )

            # 7. Enregistrement durable du résultat AVANT noter_action
            etat_res = {
                **etat_res,
                "etat": "effet_effectue",
                "resultat": resultat,
                "modifie_le": maintenant_iso(),
            }
            _ecrire_reservation_atomique(fichier_res, etat_res)

            # 8. Notification au moteur de l'assistant
            rep_action = _appeler_interface(cfg, "noter_action", cid, tid, idx, resultat)
            action_obj = rep_action.get("action") if isinstance(rep_action, dict) else None

            # 9. Clôture durable de la réservation
            etat_res = {
                **etat_res,
                "etat": "terminee",
                "action_notee": True,
                "action": action_obj,
                "modifie_le": maintenant_iso(),
            }
            _ecrire_reservation_atomique(fichier_res, etat_res)

            return {
                "conversation_id": cid,
                "tour_id": tid,
                "index": idx,
                "cle_idempotence": cle,
                "type": prop_type,
                "deja_executee": False,
                "resultat": resultat,
                "action": action_obj,
            }


# ── Lecture sécurisée des sources de la carte de mémoire ─────────────────────


def _racines_sources(cfg: Config) -> tuple[dict[str, Path], dict[str, Path]]:
    """Retourne les racines autorisées depuis la configuration réelle de l'assistant (`charger_config`)."""
    if assistant_disponible(cfg):
        as_cfg = _charger_config_assistant(cfg)
        hub_val = getattr(as_cfg, "hub", None)
        archives_val = getattr(as_cfg, "archives_donnees", None)
        atelier_val = getattr(as_cfg, "dossier_atelier_commandes", None)
        banc_val = getattr(as_cfg, "dossier_banc", None)
        principales = {
            "hub": Path(hub_val).expanduser() if hub_val is not None else cfg.hub,
            "archives": Path(archives_val).expanduser() if archives_val is not None else cfg.archives,
            "atelier": (
                Path(atelier_val).expanduser()
                if atelier_val is not None
                else cfg.labo / "atelier" / "commandes"
            ),
            "banc": Path(banc_val).expanduser() if banc_val is not None else cfg.labo / "banc",
        }
        racines_code: dict[str, Path] = {}
        chemins_code = getattr(as_cfg, "chemins_code", None)
        if isinstance(chemins_code, (list, tuple)):
            for entree in chemins_code:
                p = Path(entree).expanduser()
                nom = p.name
                if nom and not _segment_source_interdit(nom) and nom not in racines_code:
                    racines_code[nom] = p
        return principales, racines_code

    # Repli hors installation du paquet assistant (tests unitaires isolés du Trône)
    principales = {
        "hub": cfg.hub,
        "archives": cfg.archives,
        "atelier": cfg.labo / "atelier" / "commandes",
        "banc": cfg.labo / "banc",
    }
    racines_code = {
        nom: Path(chemin).expanduser()
        for nom, chemin in cfg.depots_connus.items()
        if nom and not _segment_source_interdit(nom)
    }
    return principales, racines_code


def _segment_source_interdit(segment: str) -> bool:
    if segment in ("", ".", ".."):
        return True
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in segment):
        return True
    if segment.startswith("."):
        return True
    bas = segment.casefold()
    if bas == "jeton" or bas.startswith("jeton."):
        return True
    if bas.endswith(".pem") or bas.endswith(".key"):
        return True
    if bas.startswith(".env") or bas == ".git":
        return True
    return False


def _extraire_suffixe_lignes(chemin: str) -> tuple[str, int | None, int | None]:
    """Retire un éventuel suffixe `:12` ou `:12-20` et valide la plage de lignes."""
    m = _RE_SUFFIXE_LIGNES.match(chemin)
    if not m:
        return chemin, None, None
    base, debut_s, fin_s = m.group(1), m.group(2), m.group(3)
    debut = int(debut_s)
    fin = int(fin_s) if fin_s is not None else debut
    if debut < 1 or fin < debut or fin > 10_000_000:
        raise ErreurTrone("SOURCE_REFUSEE", "Plage de lignes invalide.")
    return base, debut, fin


def _ouvrir_dossier_sans_lien(
    nom: str,
    *,
    dir_fd: int | None = None,
    message_lien: str = "Les liens symboliques sont interdits dans le chemin d'une source.",
) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    try:
        if dir_fd is None:
            return os.open(nom, flags)
        return os.open(nom, flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ErreurTrone("LIEN_SYMBOLIQUE_INTERDIT", message_lien) from exc
        if exc.errno == errno.ENOTDIR:
            try:
                st_seg = os.lstat(nom, dir_fd=dir_fd) if dir_fd is not None else os.lstat(nom)
            except OSError:
                st_seg = None
            if st_seg is not None and stat.S_ISLNK(st_seg.st_mode):
                raise ErreurTrone("LIEN_SYMBOLIQUE_INTERDIT", message_lien) from exc
            raise ErreurTrone("SOURCE_INTROUVABLE", "Source introuvable.") from exc
        if exc.errno == errno.ENOENT:
            raise ErreurTrone("SOURCE_INTROUVABLE", "Source introuvable.") from exc
        raise ErreurTrone("SOURCE_INTROUVABLE", "Source inaccessible.") from exc


def lire_source(cfg: Config, chemin: str) -> dict[str, Any]:
    """Lit un fichier texte de la carte (`hub/…`, `archives/…`, `atelier/…`, `banc/…`, `code/<dépôt>/…`) via `dir_fd`."""
    if not isinstance(chemin, str) or not chemin:
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le paramètre 'chemin' est obligatoire.")
    if len(chemin) > CHEMIN_SOURCE_MAX or chemin != chemin.strip():
        raise ErreurTrone("SOURCE_REFUSEE", "Chemin de source invalide.")
    if "\x00" in chemin or "\\" in chemin or "//" in chemin:
        raise ErreurTrone("SOURCE_REFUSEE", "Chemin de source invalide.")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in chemin):
        raise ErreurTrone("SOURCE_REFUSEE", "Chemin de source invalide.")

    chemin_propre, ligne_debut, ligne_fin = _extraire_suffixe_lignes(chemin)
    if not chemin_propre or ":" in chemin_propre:
        raise ErreurTrone("SOURCE_REFUSEE", "Chemin de source invalide.")
    if chemin_propre.startswith("/") or chemin_propre.endswith("/") or chemin_propre.startswith("~"):
        raise ErreurTrone("SOURCE_REFUSEE", "Le chemin de source doit être relatif à la carte.")

    parties = chemin_propre.split("/")
    if len(parties) < 2:
        raise ErreurTrone("SOURCE_REFUSEE", "Chemin de source incomplet.")

    racine_nom = parties[0]
    principales, racines_code = _racines_sources(cfg)
    if racine_nom == "code":
        if len(parties) < 3:
            raise ErreurTrone("SOURCE_REFUSEE", "Chemin de source code incomplet.")
        depot_nom = parties[1]
        if _segment_source_interdit(depot_nom):
            raise ErreurTrone("SOURCE_REFUSEE", "Accès refusé à ce chemin.")
        racine = racines_code.get(depot_nom)
        if racine is None:
            raise ErreurTrone(
                "SOURCE_REFUSEE",
                f"Dépôt de code non autorisé : {depot_nom!r}.",
            )
        segments = parties[2:]
    else:
        racine = principales.get(racine_nom)
        if racine is None:
            raise ErreurTrone(
                "SOURCE_REFUSEE",
                f"Racine de source non autorisée : {racine_nom!r}.",
            )
        segments = parties[1:]

    for seg in segments:
        if _segment_source_interdit(seg):
            raise ErreurTrone("SOURCE_REFUSEE", "Accès refusé à ce chemin.")

    ext = Path(segments[-1]).suffix.casefold()
    if ext not in EXTENSIONS_SOURCE_AUTORISEES:
        raise ErreurTrone(
            "SOURCE_REFUSEE",
            f"Extension non autorisée : {ext or '(aucune)'}.",
        )

    courant_fd = _ouvrir_dossier_sans_lien(
        str(racine),
        message_lien="La racine de source ne peut pas être un lien symbolique.",
    )
    fd: int | None = None
    try:
        for seg in segments[:-1]:
            suivant_fd = _ouvrir_dossier_sans_lien(seg, dir_fd=courant_fd)
            os.close(courant_fd)
            courant_fd = suivant_fd

        drapeaux_fic = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            fd = os.open(segments[-1], drapeaux_fic, dir_fd=courant_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ErreurTrone(
                    "LIEN_SYMBOLIQUE_INTERDIT",
                    "Les liens symboliques sont interdits dans le chemin d'une source.",
                ) from exc
            if exc.errno == errno.ENOENT:
                raise ErreurTrone("SOURCE_INTROUVABLE", "Source introuvable.") from exc
            raise ErreurTrone("SOURCE_INTROUVABLE", "Source inaccessible.") from exc
    finally:
        os.close(courant_fd)

    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ErreurTrone("SOURCE_REFUSEE", "La source demandée n'est pas un fichier ordinaire.")
        if fst.st_size > TAILLE_SOURCE_MAX:
            raise ErreurTrone(
                "SOURCE_TROP_VOLUMINEUSE",
                "La source dépasse la taille maximale autorisée de 500 Ko.",
            )
        morceaux: list[bytes] = []
        total = 0
        limite = TAILLE_SOURCE_MAX + 1
        while total < limite:
            bloc = os.read(fd, min(65_536, limite - total))
            if not bloc:
                break
            morceaux.append(bloc)
            total += len(bloc)
    finally:
        os.close(fd)

    if total > TAILLE_SOURCE_MAX:
        raise ErreurTrone(
            "SOURCE_TROP_VOLUMINEUSE",
            "La source dépasse la taille maximale autorisée de 500 Ko.",
        )

    brut = b"".join(morceaux)
    if b"\x00" in brut:
        raise ErreurTrone("SOURCE_REFUSEE", "Fichier binaire non autorisé.")

    contenu = brut.decode("utf-8", errors="replace")
    resultat: dict[str, Any] = {
        "chemin": chemin_propre,
        "racine": racine_nom,
        "extension": ext,
        "taille": len(brut),
        "contenu": contenu,
    }
    if ligne_debut is not None and ligne_fin is not None:
        resultat["ligne_debut"] = ligne_debut
        resultat["ligne_fin"] = ligne_fin
        resultat["lignes"] = (
            f"{ligne_debut}-{ligne_fin}" if ligne_fin != ligne_debut else str(ligne_debut)
        )
    return resultat
