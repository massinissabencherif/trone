"""Tests TDD pour le confinement multi-paquets, les orchestrations Atelier, le moteur assistant et la vue."""

from __future__ import annotations

import json
import sys
import textwrap
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from trone import noyau
from trone.noyau._outils import FUSEAU_PARIS
from trone.noyau.config import Config, charger_config
from trone.noyau.erreurs import ErreurTrone

MAINTENANT_REF = datetime(2026, 12, 24, 15, 0, 0, tzinfo=FUSEAU_PARIS)


def installer_faux_atelier_orchestrations(
    racine_src: Path,
    *,
    commandes_initiales: list[dict[str, Any]] | None = None,
    depots: list[str] | None = None,
    rapports_par_id: dict[str, dict[str, Any]] | None = None,
    erreurs_par_action: dict[str, dict[str, Any]] | None = None,
    delai_creation_s: float = 0.0,
) -> Path:
    """Fabrique un faux paquet `atelier` complet (modifications, analyses, études, idempotence)."""
    pkg = racine_src / "atelier"
    pkg.mkdir(parents=True, exist_ok=True)
    etat_fichier = racine_src / "_faux_atelier_orch_etat.json"
    etat_initial = {
        "commandes": commandes_initiales or [],
        "depots": depots if depots is not None else ["trone", "veille-ia"],
        "rapports": rapports_par_id or {},
        "erreurs": erreurs_par_action or {},
        "cles_idempotence": {},
        "appels": [],
        "delai_creation_s": delai_creation_s,
    }
    etat_fichier.write_text(json.dumps(etat_initial, ensure_ascii=False, indent=2), encoding="utf-8")

    (pkg / "__init__.py").write_text('"""Faux paquet atelier (orchestrations)."""\n', encoding="utf-8")
    (pkg / "config.py").write_text(
        textwrap.dedent(
            f"""
            from __future__ import annotations
            import json
            from pathlib import Path
            from types import SimpleNamespace

            _ETAT = Path({str(etat_fichier)!r})

            def charger_config(cfg=None):
                data = json.loads(_ETAT.read_text(encoding="utf-8"))
                return SimpleNamespace(depots={{nom: SimpleNamespace(nom=nom) for nom in data["depots"]}})
            """
        ),
        encoding="utf-8",
    )
    (pkg / "interface.py").write_text(
        textwrap.dedent(
            f"""
            from __future__ import annotations
            import json
            import threading
            import time
            from pathlib import Path

            VERSION_API = 1
            _ETAT = Path({str(etat_fichier)!r})
            _LOCK = threading.Lock()

            def _lire():
                return json.loads(_ETAT.read_text(encoding="utf-8"))

            def _ecrire(data):
                _ETAT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

            def _ok(donnees):
                return {{"version_api": VERSION_API, "ok": True, "donnees": donnees}}

            def _err(code, message, details=None):
                return {{"version_api": VERSION_API, "ok": False, "erreur": {{"code": code, "message": message, "details": details or {{}}}}}}

            def _trouver(data, cid):
                for c in data["commandes"]:
                    if c["id"] == cid:
                        return c
                return None

            def _verifier_erreur(data, action):
                e = data.get("erreurs", {{}}).get(action)
                if e:
                    return _err(e["code"], e.get("message", "Erreur simulée"), e.get("details"))
                return None

            def commandes(cfg=None):
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "commandes"}})
                    _ecrire(data)
                    err = _verifier_erreur(data, "commandes")
                    if err:
                        return err
                    return _ok(data["commandes"])

            def commande(cfg, commande_id):
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "commande", "id": commande_id}})
                    _ecrire(data)
                    c = _trouver(data, commande_id)
                    if c is None:
                        return _err("COMMANDE_INTROUVABLE", f"Commande introuvable : {{commande_id}}")
                    rap = data.get("rapports", {{}}).get(commande_id)
                    return _ok({{
                        **c,
                        "commande": dict(c),
                        "demande": "Demande",
                        "spec": None,
                        "plan": None,
                        "plan_etude": {{"variantes": [], "executions": [], "critere": "latence", "duree_max_min": 10}} if c.get("nature") == "etude" else None,
                        "plan_etude_markdown": "# Plan d'étude\\n\\nCritère : latence\\n" if c.get("nature") == "etude" else None,
                        "passes": [],
                        "livraison": None,
                        "rapport_json": rap.get("json") if rap else None,
                        "rapport_markdown": rap.get("markdown") if rap else None,
                        "mesures": {{}},
                        "journal": [],
                    }})

            def rapport(cfg, commande_id):
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "rapport", "id": commande_id}})
                    _ecrire(data)
                    err = _verifier_erreur(data, "rapport")
                    if err:
                        return err
                    c = _trouver(data, commande_id)
                    if c is None:
                        return _err("COMMANDE_INTROUVABLE", f"Commande introuvable : {{commande_id}}")
                    rap = data.get("rapports", {{}}).get(commande_id)
                    if rap is None:
                        return _err("RAPPORT_INDISPONIBLE", f"Rapport indisponible pour {{commande_id}}")
                    return _ok({{"markdown": rap["markdown"], "json": rap["json"]}})

            def commander(cfg, depot, titre, *, texte=None, idee=None, rapide=False, conversation_id=None, cle_idempotence=None, lancer_travailleur=True):
                delai = float(_lire().get("delai_creation_s", 0.0))
                if delai > 0:
                    time.sleep(delai)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{
                        "action": "commander",
                        "depot": depot,
                        "titre": titre,
                        "texte": texte,
                        "idee": idee,
                        "rapide": rapide,
                        "conversation_id": conversation_id,
                        "cle_idempotence": cle_idempotence,
                    }})
                    err = _verifier_erreur(data, "commander")
                    if err:
                        _ecrire(data)
                        return err
                    if cle_idempotence and cle_idempotence in data["cles_idempotence"]:
                        cid_ex = data["cles_idempotence"][cle_idempotence]
                        _ecrire(data)
                        return _ok(_trouver(data, cid_ex))
                    if depot not in data["depots"]:
                        _ecrire(data)
                        return _err("DEPOT_INCONNU", f"Dépôt inconnu : {{depot}}")
                    cid = f"cmd-{{len(data['commandes']) + 1:03d}}"
                    cmd = {{
                        "id": cid,
                        "titre": titre,
                        "depot": depot,
                        "nature": "modification",
                        "conversation_id": conversation_id,
                        "classee": False,
                        "voie": "rapide" if rapide else "normale",
                        "etat": "plan_en_cours" if rapide else "spec_en_cours",
                        "revision": 1,
                        "depuis": "2026-12-24T14:00:00+01:00",
                        "cree_le": "2026-12-24T14:00:00+01:00",
                        "modifie_le": "2026-12-24T14:00:00+01:00",
                        "prochaine_action_massi": None,
                        "actions_possibles": ["abandonner"],
                        "passes_count": 0,
                    }}
                    data["commandes"].append(cmd)
                    if cle_idempotence:
                        data["cles_idempotence"][cle_idempotence] = cid
                    _ecrire(data)
                    return _ok(cmd)

            def commander_analyse(cfg, question, cible, *, agents=None, conversation_id=None, cle_idempotence=None, lancer_travailleur=True):
                delai = float(_lire().get("delai_creation_s", 0.0))
                if delai > 0:
                    time.sleep(delai)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{
                        "action": "commander_analyse",
                        "question": question,
                        "cible": cible,
                        "agents": agents,
                        "conversation_id": conversation_id,
                        "cle_idempotence": cle_idempotence,
                    }})
                    err = _verifier_erreur(data, "commander_analyse")
                    if err:
                        _ecrire(data)
                        return err
                    if cle_idempotence and cle_idempotence in data["cles_idempotence"]:
                        cid_ex = data["cles_idempotence"][cle_idempotence]
                        _ecrire(data)
                        return _ok(_trouver(data, cid_ex))
                    cid = f"ana-{{len(data['commandes']) + 1:03d}}"
                    cmd = {{
                        "id": cid,
                        "titre": question[:60],
                        "depot": cible.get("depot", "hub"),
                        "nature": "analyse",
                        "conversation_id": conversation_id,
                        "classee": False,
                        "voie": "normale",
                        "etat": "analyse_en_cours",
                        "revision": 1,
                        "depuis": "2026-12-24T14:00:00+01:00",
                        "cree_le": "2026-12-24T14:00:00+01:00",
                        "modifie_le": "2026-12-24T14:00:00+01:00",
                        "prochaine_action_massi": None,
                        "actions_possibles": ["abandonner"],
                        "passes_count": 0,
                    }}
                    data["commandes"].append(cmd)
                    if cle_idempotence:
                        data["cles_idempotence"][cle_idempotence] = cid
                    _ecrire(data)
                    return _ok(cmd)

            def commander_etude(cfg, question, depot, *, conversation_id=None, cle_idempotence=None, lancer_travailleur=True):
                delai = float(_lire().get("delai_creation_s", 0.0))
                if delai > 0:
                    time.sleep(delai)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{
                        "action": "commander_etude",
                        "question": question,
                        "depot": depot,
                        "conversation_id": conversation_id,
                        "cle_idempotence": cle_idempotence,
                    }})
                    err = _verifier_erreur(data, "commander_etude")
                    if err:
                        _ecrire(data)
                        return err
                    if cle_idempotence and cle_idempotence in data["cles_idempotence"]:
                        cid_ex = data["cles_idempotence"][cle_idempotence]
                        _ecrire(data)
                        return _ok(_trouver(data, cid_ex))
                    if depot not in data["depots"]:
                        _ecrire(data)
                        return _err("DEPOT_INCONNU", f"Dépôt inconnu : {{depot}}")
                    cid = f"etu-{{len(data['commandes']) + 1:03d}}"
                    cmd = {{
                        "id": cid,
                        "titre": question[:60],
                        "depot": depot,
                        "nature": "etude",
                        "conversation_id": conversation_id,
                        "classee": False,
                        "voie": "normale",
                        "etat": "etude_plan_en_cours",
                        "revision": 1,
                        "depuis": "2026-12-24T14:00:00+01:00",
                        "cree_le": "2026-12-24T14:00:00+01:00",
                        "modifie_le": "2026-12-24T14:00:00+01:00",
                        "prochaine_action_massi": None,
                        "actions_possibles": ["abandonner"],
                        "passes_count": 0,
                    }}
                    data["commandes"].append(cmd)
                    if cle_idempotence:
                        data["cles_idempotence"][cle_idempotence] = cid
                    _ecrire(data)
                    return _ok(cmd)

            def _transition(action, commande_id, nouvel_etat, *, revision=None, extra=None):
                with _LOCK:
                    data = _lire()
                    appel = {{"action": action, "id": commande_id, "revision": revision}}
                    if extra:
                        appel.update(extra)
                    data["appels"].append(appel)
                    err = _verifier_erreur(data, action)
                    if err:
                        _ecrire(data)
                        return err
                    c = _trouver(data, commande_id)
                    if c is None:
                        _ecrire(data)
                        return _err("COMMANDE_INTROUVABLE", f"Commande introuvable : {{commande_id}}")
                    if revision is not None and c["revision"] != revision:
                        _ecrire(data)
                        return _err("REVISION_PERIMEE", f"Révision attendue {{revision}}, actuelle {{c['revision']}}")
                    if nouvel_etat is not None:
                        c["etat"] = nouvel_etat
                    c["revision"] = int(c["revision"]) + 1
                    if action == "classer":
                        c["classee"] = True
                        c["prochaine_action_massi"] = None
                        c["actions_possibles"] = ["lire_rapport"]
                    _ecrire(data)
                    return _ok(dict(c))

            def valider_plan_etude(cfg, commande_id, *, revision=None, cle_idempotence=None, lancer_travailleur=True):
                return _transition("valider_plan_etude", commande_id, "etude_fabrication", revision=revision, extra={{"cle_idempotence": cle_idempotence}})

            def corriger_plan_etude(cfg, commande_id, remarque, *, revision=None, cle_idempotence=None, lancer_travailleur=True):
                return _transition("corriger_plan_etude", commande_id, "etude_plan_en_cours", revision=revision, extra={{"remarque": remarque, "cle_idempotence": cle_idempotence}})

            def classer(cfg, commande_id, *, revision=None, cle_idempotence=None):
                return _transition("classer", commande_id, None, revision=revision, extra={{"cle_idempotence": cle_idempotence}})
            """
        ),
        encoding="utf-8",
    )
    return etat_fichier


def installer_faux_assistant(
    racine_src: Path,
    *,
    conversations_initiales: dict[str, dict[str, Any]] | None = None,
    evenements_par_tour: dict[str, list[dict[str, Any]]] | None = None,
    erreurs_par_action: dict[str, dict[str, Any]] | None = None,
    delai_evenements_s: float = 0.0,
) -> Path:
    """Fabrique un faux paquet `assistant` isolé dans `racine_src` conforme aux références."""
    pkg = racine_src / "assistant"
    pkg.mkdir(parents=True, exist_ok=True)
    etat_fichier = racine_src / "_faux_assistant_etat.json"
    etat_initial = {
        "conversations": conversations_initiales or {},
        "evenements": evenements_par_tour or {},
        "erreurs": erreurs_par_action or {},
        "appels": [],
        "config_appels": [],
        "delai_evenements_s": delai_evenements_s,
    }
    etat_fichier.write_text(json.dumps(etat_initial, ensure_ascii=False, indent=2), encoding="utf-8")

    (pkg / "__init__.py").write_text('"""Faux paquet assistant pour tests du Trône."""\n', encoding="utf-8")
    (pkg / "config.py").write_text(
        textwrap.dedent(
            f"""
            from __future__ import annotations
            import json
            from dataclasses import dataclass
            from pathlib import Path

            _ETAT = Path({str(etat_fichier)!r})

            @dataclass
            class Config:
                dossier: Path
                marqueur_charger_config: str = "CHARGE_PAR_ASSISTANT"

            def charger_config(dossier: Path | None = None, fichier: Path | None = None) -> Config:
                data = json.loads(_ETAT.read_text(encoding="utf-8"))
                data["config_appels"].append({{
                    "dossier": str(dossier) if dossier is not None else None,
                    "fichier": str(fichier) if fichier is not None else None,
                }})
                _ETAT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                return Config(dossier=Path(dossier) if dossier is not None else Path("/tmp/assistant-defaut"))
            """
        ),
        encoding="utf-8",
    )
    (pkg / "interface.py").write_text(
        textwrap.dedent(
            f"""
            from __future__ import annotations
            import json
            import threading
            import time
            from pathlib import Path
            from assistant.config import Config

            VERSION_API = 1
            _ETAT = Path({str(etat_fichier)!r})
            _LOCK = threading.Lock()

            def _lire():
                return json.loads(_ETAT.read_text(encoding="utf-8"))

            def _ecrire(data):
                _ETAT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

            def _ok(donnees):
                return {{"version_api": VERSION_API, "ok": True, "donnees": donnees}}

            def _err(code, message):
                return {{"version_api": VERSION_API, "ok": False, "erreur": {{"code": code, "message": message}}}}

            def _verifier_config(config):
                if not isinstance(config, Config) or getattr(config, "marqueur_charger_config", None) != "CHARGE_PAR_ASSISTANT":
                    raise TypeError("La config doit provenir de assistant.config.charger_config")

            def _verifier_erreur(data, action):
                e = data.get("erreurs", {{}}).get(action)
                if e:
                    if e.get("exception"):
                        raise RuntimeError(e.get("message", "Plantage simulé"))
                    return _err(e["code"], e.get("message", "Erreur simulée"))
                return None

            def demarrer_tour(config, conversation_id, message):
                _verifier_config(config)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "demarrer_tour", "conversation_id": conversation_id, "message": message}})
                    err = _verifier_erreur(data, "demarrer_tour")
                    if err:
                        _ecrire(data)
                        return err
                    cid = conversation_id or f"conv-{{len(data['conversations']) + 1:03d}}"
                    conv = data["conversations"].setdefault(cid, {{
                        "conversation_id": cid,
                        "titre": message[:60],
                        "cree_le": "2026-12-24T14:00:00+01:00",
                        "modifie_le": "2026-12-24T14:00:00+01:00",
                        "tours": [],
                        "tour_actif": None,
                    }})
                    if conv.get("tour_actif"):
                        _ecrire(data)
                        return _err("TOUR_ACTIF_EXISTANT", "Un tour est déjà actif.")
                    tid = f"tour-{{len(conv['tours']) + 1:03d}}"
                    conv["tours"].append({{
                        "tour_id": tid,
                        "question": message,
                        "reponse": "",
                        "sources": [],
                        "propositions": [],
                        "actions": {{}},
                        "etat": "en_cours",
                    }})
                    conv["tour_actif"] = tid
                    data["evenements"][f"{{cid}}/{{tid}}"] = [
                        {{"n": 1, "type": "accuse", "contenu": "Demande reçue."}},
                        {{"n": 2, "type": "texte", "contenu": "Réponse en cours."}},
                    ]
                    _ecrire(data)
                    return _ok({{"conversation_id": cid, "tour_id": tid}})

            def lire_evenements(config, conversation_id, tour_id, apres=0):
                _verifier_config(config)
                data = _lire()
                delai = float(data.get("delai_evenements_s", 0.0))
                if delai > 0:
                    time.sleep(delai)
                err = _verifier_erreur(data, "lire_evenements")
                if err:
                    return err
                if conversation_id not in data["conversations"]:
                    return _err("CONVERSATION_INTROUVABLE", f"Conversation introuvable : {{conversation_id}}")
                cle = f"{{conversation_id}}/{{tour_id}}"
                if cle not in data["evenements"]:
                    return _err("TOUR_INTROUVABLE", f"Tour introuvable : {{tour_id}}")
                tous = data["evenements"][cle]
                filtres = [ev for ev in tous if int(ev.get("n", 0)) > apres]
                curseur = int(tous[-1]["n"]) if tous else apres
                fini = any(ev.get("type") in {{"fin", "erreur", "arret"}} for ev in tous)
                return _ok({{"evenements": filtres, "curseur": curseur, "fini": fini}})

            def arreter_tour(config, conversation_id, tour_id):
                _verifier_config(config)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "arreter_tour", "conversation_id": conversation_id, "tour_id": tour_id}})
                    err = _verifier_erreur(data, "arreter_tour")
                    if err:
                        _ecrire(data)
                        return err
                    conv = data["conversations"].get(conversation_id)
                    if conv is None:
                        _ecrire(data)
                        return _err("CONVERSATION_INTROUVABLE", f"Conversation introuvable : {{conversation_id}}")
                    conv["tour_actif"] = None
                    _ecrire(data)
                    return _ok({{"conversation_id": conversation_id, "tour_id": tour_id, "etat": "arrete", "arrete": True}})

            def conversations(config):
                _verifier_config(config)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "conversations"}})
                    _ecrire(data)
                    err = _verifier_erreur(data, "conversations")
                    if err:
                        return err
                    liste = [
                        {{
                            "conversation_id": cid,
                            "titre": c.get("titre", cid),
                            "cree_le": c.get("cree_le"),
                            "modifie_le": c.get("modifie_le"),
                        }}
                        for cid, c in data["conversations"].items()
                    ]
                    return _ok({{"conversations": liste}})

            def conversation(config, conversation_id):
                _verifier_config(config)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "conversation", "conversation_id": conversation_id}})
                    _ecrire(data)
                    err = _verifier_erreur(data, "conversation")
                    if err:
                        return err
                    conv = data["conversations"].get(conversation_id)
                    if conv is None:
                        return _err("CONVERSATION_INTROUVABLE", f"Conversation introuvable : {{conversation_id}}")
                    return _ok(dict(conv))

            def proposition(config, conversation_id, tour_id, index):
                _verifier_config(config)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "proposition", "conversation_id": conversation_id, "tour_id": tour_id, "index": index}})
                    _ecrire(data)
                    err = _verifier_erreur(data, "proposition")
                    if err:
                        return err
                    conv = data["conversations"].get(conversation_id)
                    if conv is None:
                        return _err("CONVERSATION_INTROUVABLE", f"Conversation introuvable : {{conversation_id}}")
                    tour_obj = next((t for t in conv.get("tours", []) if t.get("tour_id") == tour_id), None)
                    if tour_obj is None:
                        return _err("TOUR_INTROUVABLE", f"Tour introuvable : {{tour_id}}")
                    props = tour_obj.get("propositions", [])
                    if index < 0 or index >= len(props):
                        return _err("PROPOSITION_INTROUVABLE", f"Proposition {{index}} introuvable.")
                    action = (tour_obj.get("actions") or {{}}).get(str(index))
                    return _ok({{
                        "conversation_id": conversation_id,
                        "tour_id": tour_id,
                        "index": index,
                        "proposition": dict(props[index]),
                        "action": action,
                    }})

            def noter_action(config, conversation_id, tour_id, index, resultat):
                _verifier_config(config)
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "noter_action", "conversation_id": conversation_id, "tour_id": tour_id, "index": index, "resultat": resultat}})
                    err = _verifier_erreur(data, "noter_action")
                    if err:
                        _ecrire(data)
                        return err
                    conv = data["conversations"].get(conversation_id)
                    if conv is None:
                        _ecrire(data)
                        return _err("CONVERSATION_INTROUVABLE", f"Conversation introuvable : {{conversation_id}}")
                    tour_obj = next((t for t in conv.get("tours", []) if t.get("tour_id") == tour_id), None)
                    if tour_obj is None:
                        _ecrire(data)
                        return _err("TOUR_INTROUVABLE", f"Tour introuvable : {{tour_id}}")
                    action = {{"index": index, "note_le": "2026-12-24T14:05:00+01:00", "resultat": resultat}}
                    tour_obj.setdefault("actions", {{}})[str(index)] = action
                    _ecrire(data)
                    return _ok({{
                        "conversation_id": conversation_id,
                        "tour_id": tour_id,
                        "index": index,
                        "action": action,
                    }})
            """
        ),
        encoding="utf-8",
    )
    return etat_fichier


def _conv_avec_propositions(
    cid: str,
    tid: str,
    propositions: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    return {
        cid: {
            "conversation_id": cid,
            "titre": "Conversation test",
            "cree_le": "2026-12-24T14:00:00+01:00",
            "modifie_le": "2026-12-24T14:00:00+01:00",
            "tour_actif": None,
            "tours": [
                {
                    "tour_id": tid,
                    "question": "Que proposes-tu ?",
                    "reponse": "Voici mes propositions.",
                    "sources": [],
                    "propositions": propositions,
                    "actions": {},
                    "etat": "fini",
                }
            ],
        }
    }


def _cmd_orch(
    cid: str,
    titre: str,
    etat: str,
    *,
    nature: str = "modification",
    depot: str = "trone",
    conversation_id: str | None = None,
    classee: bool = False,
    revision: int = 1,
    motif_echec: str | None = None,
) -> dict[str, Any]:
    return {
        "id": cid,
        "titre": titre,
        "depot": depot,
        "nature": nature,
        "conversation_id": conversation_id,
        "classee": classee,
        "voie": "normale",
        "etat": etat,
        "revision": revision,
        "depuis": "2026-12-24T14:00:00+01:00",
        "cree_le": "2026-12-24T13:00:00+01:00",
        "modifie_le": "2026-12-24T14:00:00+01:00",
        "prochaine_action_massi": None,
        "actions_possibles": [],
        "passes_count": 0,
        "motif_echec": motif_echec,
    }


def test_config_assistant_defaut_et_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRONE_CONFIG", str(tmp_path / "absent.toml"))
    monkeypatch.delenv("LABO_IA_DIR", raising=False)
    cfg = charger_config()
    assert cfg.assistant == Path.home() / "Desktop" / "assistant" / "src"
    assert cfg.to_dict()["assistant"] == str(cfg.assistant)

    cfg_file = tmp_path / "trone.toml"
    cfg_file.write_text('[chemins]\nassistant = "~/mon-assistant/src"\n', encoding="utf-8")
    monkeypatch.setenv("TRONE_CONFIG", str(cfg_file))
    cfg2 = charger_config()
    assert cfg2.assistant == Path.home() / "mon-assistant" / "src"


def test_import_confine_generalise_atelier_inchange(env_trone: dict[str, Any], tmp_path: Path) -> None:
    from trone.noyau import confinement

    cfg = env_trone["cfg"]
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[_cmd_orch("c1", "Commande ok", "spec_proposee")],
    )
    mod_iface = confinement.importer_module_confine(cfg.atelier, "atelier", "atelier.interface")
    assert mod_iface.__name__ == "atelier.interface"
    assert len(noyau.commandes(cfg)) == 1

    # Un module forgé hors registre est toujours refusé
    confinement.purger_paquet("atelier")
    faux = ModuleType("atelier.interface")
    faux.__file__ = str(cfg.atelier.resolve() / "atelier" / "interface.py")
    sys.modules["atelier.interface"] = faux
    with pytest.raises(ErreurTrone) as exc:
        noyau.commandes(cfg)
    assert exc.value.code == "ATELIER_INDISPONIBLE"


def test_registres_import_independants(env_trone: dict[str, Any]) -> None:
    from trone.noyau import assistant_moteur, confinement

    cfg = env_trone["cfg"]
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[_cmd_orch("c1", "Test", "spec_proposee")],
    )
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions("conv-1", "tour-1", []),
    )

    # Cohabitation simultanée
    assert len(noyau.commandes(cfg)) == 1
    assert len(assistant_moteur.conversations(cfg)["conversations"]) == 1
    mod_atelier_avant = sys.modules["atelier.interface"]
    mod_assistant_avant = sys.modules["assistant.interface"]

    # Purger atelier ne touche pas assistant
    confinement.purger_paquet("atelier")
    assert "atelier.interface" not in sys.modules
    assert sys.modules["assistant.interface"] is mod_assistant_avant
    assert len(assistant_moteur.conversations(cfg)["conversations"]) == 1

    # Recharger atelier, puis purger assistant ne touche pas atelier
    assert len(noyau.commandes(cfg)) == 1
    mod_atelier_apres = sys.modules["atelier.interface"]
    assert mod_atelier_apres is not mod_atelier_avant
    confinement.purger_paquet("assistant")
    assert "assistant.interface" not in sys.modules
    assert sys.modules["atelier.interface"] is mod_atelier_apres
    assert len(noyau.commandes(cfg)) == 1

    # Un module étranger injecté dans atelier n'empêche pas assistant de fonctionner
    faux_at = ModuleType("atelier.interface")
    faux_at.__file__ = str(cfg.atelier.resolve() / "atelier" / "interface.py")
    sys.modules["atelier.interface"] = faux_at
    with pytest.raises(ErreurTrone) as exc_at:
        noyau.commandes(cfg)
    assert exc_at.value.code == "ATELIER_INDISPONIBLE"
    assert len(assistant_moteur.conversations(cfg)["conversations"]) == 1


def test_config_assistant_chargee_par_charger_config(env_trone: dict[str, Any]) -> None:
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    etat_as = installer_faux_assistant(cfg.assistant)
    res = assistant_moteur.conversations(cfg)
    assert res == {"conversations": []}
    data = json.loads(etat_as.read_text(encoding="utf-8"))
    assert len(data["config_appels"]) == 1
    assert data["config_appels"][0]["dossier"] == str(cfg.labo / "assistant")


def test_orchestrations_commandes_noyau_analyse_etude_rapport_classer(env_trone: dict[str, Any]) -> None:
    from trone.noyau import commandes as mod_cmd

    cfg = env_trone["cfg"]
    etat_at = installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch("etu-1", "Benchmark cache", "etude_plan_propose", nature="etude", revision=2),
            _cmd_orch("ana-1", "Audit sécurité", "rapport_pret", nature="analyse", revision=4),
        ],
        rapports_par_id={
            "ana-1": {
                "markdown": "# Rapport d'analyse\n\n<script>alert(1)</script>\n",
                "json": {"nature": "analyse", "resume": "RAS", "constats": []},
            }
        },
    )

    ana = mod_cmd.commander_analyse(
        cfg,
        "Auditer le module",
        {"depot": "trone", "chemins": ["src/trone/web/securite.py"]},
        agents=["codex", "antigravity"],
        conversation_id="conv-1",
        cle_idempotence="cle-ana-1",
    )
    assert ana["nature"] == "analyse"
    assert ana["conversation_id"] == "conv-1"

    etu = mod_cmd.commander_etude(
        cfg,
        "Comparer deux stratégies",
        "trone",
        conversation_id="conv-1",
        cle_idempotence="cle-etu-1",
    )
    assert etu["nature"] == "etude"
    assert etu["conversation_id"] == "conv-1"

    val = mod_cmd.valider_plan_etude(cfg, "etu-1", revision=2, cle_idempotence="cle-val")
    assert val["etat"] == "etude_fabrication"

    cor = mod_cmd.corriger_plan_etude(cfg, "etu-1", "Ajouter un cas limite", revision=3, cle_idempotence="cle-cor")
    assert cor["etat"] == "etude_plan_en_cours"

    rap = mod_cmd.rapport(cfg, "ana-1")
    assert rap["markdown"].startswith("# Rapport d'analyse")
    assert "<script>alert(1)</script>" in rap["markdown"]
    assert rap["json"]["resume"] == "RAS"

    cl = mod_cmd.classer(cfg, "ana-1", revision=4, cle_idempotence="cle-cls")
    assert cl["classee"] is True

    # Rapport inexistant -> erreur relayée
    with pytest.raises(ErreurTrone) as exc_rap:
        mod_cmd.rapport(cfg, "etu-1")
    assert exc_rap.value.code == "RAPPORT_INDISPONIBLE"

    # Vérifie que les clés d'idempotence ont bien été transmises
    appels = json.loads(etat_at.read_text(encoding="utf-8"))["appels"]
    assert any(a["action"] == "commander_analyse" and a["cle_idempotence"] == "cle-ana-1" for a in appels)
    assert any(a["action"] == "commander_etude" and a["cle_idempotence"] == "cle-etu-1" for a in appels)


def test_executer_proposition_tous_types_et_idempotence(env_trone: dict[str, Any]) -> None:
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    etat_at = installer_faux_atelier_orchestrations(cfg.atelier, depots=["trone", "veille-ia"])
    etat_as = installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions(
            "conv-1",
            "tour-1",
            [
                {"type": "idee", "texte": "Ajouter un raccourci pour l'assistant"},
                {"type": "commande", "depot": "trone", "titre": "Fixer le tri", "texte": "Trier par date"},
                {
                    "type": "analyse",
                    "question": "Vérifier la sécurité CSRF",
                    "cible": {"depot": "trone", "chemins": ["src/trone/web/securite.py"]},
                    "agents": ["codex"],
                },
                {"type": "etude", "depot": "trone", "question": "Mesurer la latence de vue()"},
            ],
        ),
    )

    r_idee = assistant_moteur.executer_proposition(cfg, "conv-1", "tour-1", 0)
    assert r_idee["type"] == "idee"
    assert r_idee["deja_executee"] is False
    assert len(noyau.idees(cfg)) == 1

    r_cmd = assistant_moteur.executer_proposition(cfg, "conv-1", "tour-1", 1)
    assert r_cmd["type"] == "commande"
    assert r_cmd["resultat"]["voie"] == "normale"
    assert r_cmd["deja_executee"] is False

    r_ana = assistant_moteur.executer_proposition(cfg, "conv-1", "tour-1", 2)
    assert r_ana["type"] == "analyse"
    assert r_ana["deja_executee"] is False

    r_etu = assistant_moteur.executer_proposition(cfg, "conv-1", "tour-1", 3)
    assert r_etu["type"] == "etude"
    assert r_etu["deja_executee"] is False

    # Vérifier que noter_action a été appelé pour chaque proposition
    appels_as = [a for a in json.loads(etat_as.read_text(encoding="utf-8"))["appels"] if a["action"] == "noter_action"]
    assert len(appels_as) == 4
    # Vérifier que toutes les commandes Atelier portent bien conversation_id et cle_idempotence
    appels_at = json.loads(etat_at.read_text(encoding="utf-8"))["appels"]
    for action_nom in ("commander", "commander_analyse", "commander_etude"):
        appel = next(a for a in appels_at if a["action"] == action_nom)
        assert appel["conversation_id"] == "conv-1"
        assert appel["cle_idempotence"]


def test_executer_proposition_idempotente(env_trone: dict[str, Any]) -> None:
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    etat_at = installer_faux_atelier_orchestrations(cfg.atelier)
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions(
            "conv-idem",
            "tour-1",
            [
                {"type": "commande", "depot": "trone", "titre": "Tâche unique", "texte": "Ne créer qu'une fois"},
                {"type": "idee", "texte": "Idée unique"},
            ],
        ),
    )

    r1 = assistant_moteur.executer_proposition(cfg, "conv-idem", "tour-1", 0)
    r2 = assistant_moteur.executer_proposition(cfg, "conv-idem", "tour-1", 0)
    assert r1["deja_executee"] is False
    assert r2["deja_executee"] is True
    assert r1["resultat"]["id"] == r2["resultat"]["id"]
    assert len(json.loads(etat_at.read_text(encoding="utf-8"))["commandes"]) == 1

    i1 = assistant_moteur.executer_proposition(cfg, "conv-idem", "tour-1", 1)
    i2 = assistant_moteur.executer_proposition(cfg, "conv-idem", "tour-1", 1)
    assert i1["deja_executee"] is False
    assert i2["deja_executee"] is True
    assert i1["resultat"]["id"] == i2["resultat"]["id"]
    assert len(noyau.idees(cfg)) == 1


def test_commande_de_l_assistant_toujours_voie_normale(env_trone: dict[str, Any]) -> None:
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    etat_at = installer_faux_atelier_orchestrations(cfg.atelier)
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions(
            "conv-voie",
            "tour-1",
            [
                {
                    "type": "commande",
                    "depot": "trone",
                    "titre": "Tentative rapide",
                    "texte": "Ne jamais passer en voie rapide",
                    "voie": "rapide",
                    "rapide": True,
                }
            ],
        ),
    )

    res = assistant_moteur.executer_proposition(cfg, "conv-voie", "tour-1", 0)
    assert res["resultat"]["voie"] == "normale"
    appels_cmd = [
        a for a in json.loads(etat_at.read_text(encoding="utf-8"))["appels"] if a["action"] == "commander"
    ]
    assert len(appels_cmd) == 1
    assert appels_cmd[0]["rapide"] is False


def test_double_clic_simultane_une_seule_commande(env_trone: dict[str, Any]) -> None:
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    etat_at = installer_faux_atelier_orchestrations(cfg.atelier, delai_creation_s=0.15)
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions(
            "conv-race",
            "tour-1",
            [
                {"type": "commande", "depot": "trone", "titre": "Double clic", "texte": "Une seule commande"},
                {"type": "idee", "texte": "Double clic idée"},
            ],
        ),
    )

    barriere = threading.Barrier(2)

    def _cliquer_cmd() -> dict[str, Any]:
        barriere.wait(timeout=5)
        return assistant_moteur.executer_proposition(cfg, "conv-race", "tour-1", 0)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_cliquer_cmd)
        f2 = pool.submit(_cliquer_cmd)
        res1, res2 = f1.result(timeout=10), f2.result(timeout=10)

    assert res1["resultat"]["id"] == res2["resultat"]["id"]
    assert {res1["deja_executee"], res2["deja_executee"]} == {False, True}
    data_at = json.loads(etat_at.read_text(encoding="utf-8"))
    assert len(data_at["commandes"]) == 1
    appels_cmd = [a for a in data_at["appels"] if a["action"] == "commander"]
    assert len(appels_cmd) == 1

    # Même garantie sur une proposition d'idée (sans idempotence en aval)
    barriere2 = threading.Barrier(2)

    def _cliquer_idee() -> dict[str, Any]:
        barriere2.wait(timeout=5)
        return assistant_moteur.executer_proposition(cfg, "conv-race", "tour-1", 1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        fi1 = pool.submit(_cliquer_idee)
        fi2 = pool.submit(_cliquer_idee)
        ri1, ri2 = fi1.result(timeout=10), fi2.result(timeout=10)

    assert ri1["resultat"]["id"] == ri2["resultat"]["id"]
    assert len(noyau.idees(cfg)) == 1


def test_plantage_apres_effet_ne_cree_pas_de_doublon(env_trone: dict[str, Any]) -> None:
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    etat_at = installer_faux_atelier_orchestrations(cfg.atelier)
    etat_as = installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions(
            "conv-crash",
            "tour-1",
            [
                {"type": "commande", "depot": "trone", "titre": "Crash noter_action", "texte": "Effet puis plantage"},
                {"type": "commande", "depot": "trone", "titre": "Crash en_cours", "texte": "Effet avec clé stable"},
                {"type": "idee", "texte": "Idée état incertain"},
            ],
        ),
        erreurs_par_action={"noter_action": {"exception": True, "message": "Disque plein simulé"}},
    )

    # 1. Crash entre effet Atelier et noter_action -> 1 seule commande créée, reprise complète noter_action sans recréer
    with pytest.raises(ErreurTrone):
        assistant_moteur.executer_proposition(cfg, "conv-crash", "tour-1", 0)
    assert len(json.loads(etat_at.read_text(encoding="utf-8"))["commandes"]) == 1

    # On lève la panne sur noter_action et on relance
    data_as = json.loads(etat_as.read_text(encoding="utf-8"))
    data_as["erreurs"] = {}
    etat_as.write_text(json.dumps(data_as), encoding="utf-8")

    reprise = assistant_moteur.executer_proposition(cfg, "conv-crash", "tour-1", 0)
    assert reprise["resultat"]["id"] == "cmd-001"
    data_at = json.loads(etat_at.read_text(encoding="utf-8"))
    assert len(data_at["commandes"]) == 1
    assert len([a for a in data_at["appels"] if a["action"] == "commander"]) == 1

    # 2. Crash brutal simulé (réservation restée en `en_cours` après création côté Atelier) -> la clé d'idempotence empêche le doublon
    cle_prop1 = assistant_moteur.cle_idempotence_proposition("conv-crash", "tour-1", 1)
    # Simule que l'effet Atelier a eu lieu avec cette clé, mais que la réservation locale est restée `en_cours`
    cmd_creee = noyau.commander(
        cfg,
        "trone",
        "Crash en_cours",
        texte="Effet avec clé stable",
        rapide=False,
        conversation_id="conv-crash",
        cle_idempotence=cle_prop1,
    )
    dossier_res = cfg.dossier_trone / "propositions_reservations"
    dossier_res.mkdir(parents=True, exist_ok=True)
    (dossier_res / f"{cle_prop1}.json").write_text(
        json.dumps(
            {
                "version": 1,
                "cle_idempotence": cle_prop1,
                "conversation_id": "conv-crash",
                "tour_id": "tour-1",
                "index": 1,
                "type": "commande",
                "etat": "en_cours",
                "resultat": None,
                "action_notee": False,
            }
        ),
        encoding="utf-8",
    )
    reprise2 = assistant_moteur.executer_proposition(cfg, "conv-crash", "tour-1", 1)
    assert reprise2["resultat"]["id"] == cmd_creee["id"]
    assert len(json.loads(etat_at.read_text(encoding="utf-8"))["commandes"]) == 2

    # 3. Pour `idee`, une réservation restée en `en_cours` signale un état incertain et NE REJOUE PAS `noter_idee`
    cle_prop2 = assistant_moteur.cle_idempotence_proposition("conv-crash", "tour-1", 2)
    (dossier_res / f"{cle_prop2}.json").write_text(
        json.dumps(
            {
                "version": 1,
                "cle_idempotence": cle_prop2,
                "conversation_id": "conv-crash",
                "tour_id": "tour-1",
                "index": 2,
                "type": "idee",
                "etat": "en_cours",
                "resultat": None,
                "action_notee": False,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ErreurTrone) as exc_inc:
        assistant_moteur.executer_proposition(cfg, "conv-crash", "tour-1", 2)
    assert exc_inc.value.code == "EXECUTION_INCERTAINE"
    assert len(noyau.idees(cfg)) == 0


def test_conversation_inclut_commandes_liees(env_trone: dict[str, Any]) -> None:
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions("conv-42", "tour-1", []),
    )

    # Sans Atelier : conversation répond quand même avec commandes=[]
    c_sans_at = assistant_moteur.conversation(cfg, "conv-42")
    assert c_sans_at["conversation_id"] == "conv-42"
    assert c_sans_at["commandes"] == []

    # Avec Atelier : renvoie uniquement les commandes liées à conv-42
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch("ana-42", "Audit perf", "rapport_pret", nature="analyse", conversation_id="conv-42"),
            _cmd_orch("etu-99", "Autre conv", "etude_plan_propose", nature="etude", conversation_id="conv-99"),
        ],
    )
    c_avec_at = assistant_moteur.conversation(cfg, "conv-42")
    assert [c["id"] for c in c_avec_at["commandes"]] == ["ana-42"]
    assert c_avec_at["commandes"][0]["etat"] == "rapport_pret"


def test_phrases_orchestrations_80_caracteres_et_claires(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]

    # 1. Plan d'étude à valider (exemple exact du plan)
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[_cmd_orch("e1", "Cache mémoire", "etude_plan_propose", nature="etude")],
    )
    arb1 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    seg1 = arb1["segments"][0]
    p1 = seg1["texte"] + seg1["suite"]
    assert seg1["type"] == "decision"
    assert seg1["station"] == "atelier"
    assert p1 == "Le plan de l'étude « Cache mémoire » attend ta validation."
    assert len(p1) <= 80

    # 2. Rapport d'analyse prêt (exemple exact du plan)
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[_cmd_orch("a1", "Sécurité HTTP", "rapport_pret", nature="analyse")],
    )
    arb2 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    seg2 = arb2["segments"][0]
    p2 = seg2["texte"] + seg2["suite"]
    assert seg2["type"] == "decision"
    assert seg2["station"] == "atelier"
    assert p2 == "Le rapport de l'analyse « Sécurité HTTP » est prêt."
    assert len(p2) <= 80

    # 3. Rapport d'étude prêt + titre très long raccourci proprement (<= 80 car., guillemets fermés)
    titre_tres_long = "Comparaison exhaustive de vingt configurations de cache sur toute la Forge avec mesures détaillées"
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch("e2", titre_tres_long, "rapport_pret", nature="etude"),
            _cmd_orch("e3", titre_tres_long, "etude_plan_propose", nature="etude"),
            _cmd_orch("a2", titre_tres_long, "echec", nature="analyse", motif_echec="aucun agent disponible"),
        ],
    )
    arb3 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    for seg in arb3["segments"]:
        phrase = seg["texte"] + seg["suite"]
        assert len(phrase) <= 80, f"Phrase trop longue ({len(phrase)}): {phrase!r}"
        assert ".." not in phrase
        if "«" in phrase:
            assert "»" in phrase, f"Guillemets coupés : {phrase!r}"

    # 4. Rapport prêt MAIS classé -> ne demande plus l'attention de Massi
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[_cmd_orch("a-cls", "Déjà lu", "rapport_pret", nature="analyse", classee=True)],
    )
    v_cls = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    assert v_cls["stations"]["atelier"]["etat"] == "pret"
    assert v_cls["stations"]["atelier"]["attend"] == 0
    assert "Rien ne t'attend." in v_cls["arbitre"]["segments"][0]["texte"]

    # 5. Nouveaux états actifs (analyse_en_cours, etude_execution, etude_fabrication, rapport_en_cours)
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch("a-run", "Revue API", "analyse_en_cours", nature="analyse"),
            _cmd_orch("e-run", "Bench Enclume", "etude_execution", nature="etude"),
        ],
    )
    v_run = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    st_at = v_run["stations"]["atelier"]
    assert st_at["etat"] == "travaille"
    assert st_at["travaille"] == 2
    assert ["atelier", "marteau"] in v_run["flux"]
    assert ["atelier", "enclume"] in v_run["flux"]
    for seg in v_run["arbitre"]["segments"]:
        assert len(seg["texte"] + seg["suite"]) <= 80

    # 6. Gestes de la station Atelier pour etude_plan_propose et rapport_pret
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch("e-plan", "Plan à revoir", "etude_plan_propose", nature="etude", revision=2),
            _cmd_orch("a-rap", "Rapport dispo", "rapport_pret", nature="analyse", revision=3),
        ],
    )
    sts = noyau.stations(cfg, maintenant=MAINTENANT_REF)
    par_id = {it.get("id"): it for it in sts["atelier"]["items"] if it.get("id")}
    actions_plan = [g["action"] for g in par_id["e-plan"]["gestes"]]
    assert actions_plan[0] == "valider_plan_etude"
    assert "corriger_plan_etude" in actions_plan
    assert "abandonner" in actions_plan
    actions_rap = [g["action"] for g in par_id["a-rap"]["gestes"]]
    assert actions_rap == ["lire_rapport", "classer"]
