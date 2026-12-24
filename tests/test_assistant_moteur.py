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
    hub: Path | None = None,
    archives_donnees: Path | None = None,
    dossier_atelier_commandes: Path | None = None,
    dossier_banc: Path | None = None,
    chemins_code: list[Path] | None = None,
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
        "hub": str(hub) if hub is not None else None,
        "archives_donnees": str(archives_donnees) if archives_donnees is not None else None,
        "dossier_atelier_commandes": (
            str(dossier_atelier_commandes) if dossier_atelier_commandes is not None else None
        ),
        "dossier_banc": str(dossier_banc) if dossier_banc is not None else None,
        "chemins_code": [str(c) for c in (chemins_code or [])],
    }
    etat_fichier.write_text(json.dumps(etat_initial, ensure_ascii=False, indent=2), encoding="utf-8")

    (pkg / "__init__.py").write_text('"""Faux paquet assistant pour tests du Trône."""\n', encoding="utf-8")
    (pkg / "config.py").write_text(
        textwrap.dedent(
            f"""
            from __future__ import annotations
            import json
            import tomllib
            from dataclasses import dataclass, field
            from pathlib import Path

            _ETAT = Path({str(etat_fichier)!r})

            @dataclass
            class Config:
                dossier: Path
                hub: Path | None = None
                archives_donnees: Path | None = None
                dossier_atelier_commandes: Path | None = None
                dossier_banc: Path | None = None
                chemins_code: list[Path] = field(default_factory=list)
                marqueur_charger_config: str = "CHARGE_PAR_ASSISTANT"

            def charger_config(dossier: Path | None = None, fichier: Path | None = None) -> Config:
                data = json.loads(_ETAT.read_text(encoding="utf-8"))
                data["config_appels"].append({{
                    "dossier": str(dossier) if dossier is not None else None,
                    "fichier": str(fichier) if fichier is not None else None,
                }})
                _ETAT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                racine = Path(dossier) if dossier is not None else Path("/tmp/assistant-defaut")
                chemin_toml = Path(fichier) if fichier is not None else racine / "config.toml"
                brut_toml = {{}}
                if chemin_toml.is_file():
                    brut_toml = tomllib.loads(chemin_toml.read_text(encoding="utf-8"))
                chemins = brut_toml.get("chemins", {{}}) if isinstance(brut_toml.get("chemins"), dict) else {{}}
                def _val(cle):
                    v = chemins.get(cle, brut_toml.get(cle, data.get(cle)))
                    return Path(v).expanduser() if v else None
                code_brut = chemins.get("chemins_code", brut_toml.get("chemins_code", data.get("chemins_code", [])))
                code_liste = [Path(str(c)).expanduser() for c in code_brut] if isinstance(code_brut, list) else []
                return Config(
                    dossier=racine,
                    hub=_val("hub"),
                    archives_donnees=_val("archives_donnees"),
                    dossier_atelier_commandes=_val("dossier_atelier_commandes"),
                    dossier_banc=_val("dossier_banc"),
                    chemins_code=code_liste,
                )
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


# ── Tests TDD des corrections (relecture Codex + Chrome) ─────────────────────


def test_import_ne_touche_pas_sys_path(env_trone: dict[str, Any]) -> None:
    """L'import confiné charge par spécification explicite sans jamais modifier `sys.path`."""
    from trone.noyau import confinement

    cfg = env_trone["cfg"]
    racine = cfg.assistant
    pkg = racine / "assistant"
    pkg.mkdir(parents=True, exist_ok=True)
    trace_fichier = racine / "_trace_sys_path.json"
    racine_resolue = str(racine.resolve())

    (pkg / "__init__.py").write_text(
        textwrap.dedent(
            f"""
            import json, sys
            from pathlib import Path
            Path({str(trace_fichier)!r}).write_text(
                json.dumps({{"init_path": list(sys.path)}}), encoding="utf-8"
            )
            """
        ),
        encoding="utf-8",
    )
    (pkg / "config.py").write_text(
        "def charger_config(dossier=None, fichier=None): return object()\n",
        encoding="utf-8",
    )
    (pkg / "interface.py").write_text(
        textwrap.dedent(
            f"""
            import json, sys
            from pathlib import Path
            from assistant import config as _cfg
            p = Path({str(trace_fichier)!r})
            d = json.loads(p.read_text(encoding="utf-8"))
            d["interface_path"] = list(sys.path)
            p.write_text(json.dumps(d), encoding="utf-8")
            """
        ),
        encoding="utf-8",
    )

    avant = list(sys.path)
    mod = confinement.importer_module_confine(
        racine,
        "assistant",
        "assistant.interface",
        modules_requis=("__init__.py", "interface.py", "config.py"),
    )
    apres = list(sys.path)

    assert mod.__name__ == "assistant.interface"
    assert avant == apres
    traces = json.loads(trace_fichier.read_text(encoding="utf-8"))
    assert racine_resolue not in traces["init_path"]
    assert racine_resolue not in traces["interface_path"]
    assert str(racine) not in traces["init_path"]
    assert str(racine) not in traces["interface_path"]


def test_cache_config_assistant_invalide_sur_modification_toml(env_trone: dict[str, Any]) -> None:
    """La configuration de l'assistant est mise en cache et relue dès que mtime ou taille de config.toml change."""
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    cfg.assistant_dossier.mkdir(parents=True, exist_ok=True)
    hub_a = cfg.labo.parent / "hub-a"
    hub_b = cfg.labo.parent / "hub-b"
    hub_a.mkdir(exist_ok=True)
    hub_b.mkdir(exist_ok=True)
    toml = cfg.assistant_config_chemin
    toml.write_text(f'[chemins]\nhub = "{hub_a}"\n', encoding="utf-8")

    etat_as = installer_faux_assistant(cfg.assistant)
    assistant_moteur.conversations(cfg)
    assistant_moteur.conversations(cfg)
    assistant_moteur.conversations(cfg)

    data1 = json.loads(etat_as.read_text(encoding="utf-8"))
    assert len(data1["config_appels"]) == 1

    # Modification de taille + contenu de config.toml -> invalidation immédiate du cache
    toml.write_text(f'[chemins]\nhub = "{hub_b}"\n# commentaire taille\n', encoding="utf-8")
    assistant_moteur.conversations(cfg)
    assistant_moteur.conversations(cfg)

    data2 = json.loads(etat_as.read_text(encoding="utf-8"))
    assert len(data2["config_appels"]) == 2


def test_source_racines_de_l_assistant(env_trone: dict[str, Any], tmp_path: Path) -> None:
    """Les racines des sources proviennent de `charger_config` de l'assistant (dont `archives_donnees`), pas de la config Trône."""
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    # Dossiers distincts configurés dans l'assistant (archives_donnees != cfg.archives)
    hub_as = tmp_path / "as-hub"
    archives_donnees = tmp_path / "archives-donnees"
    atelier_as = tmp_path / "as-atelier-commandes"
    banc_as = tmp_path / "as-banc"
    for d in (hub_as, archives_donnees, atelier_as, banc_as):
        d.mkdir(parents=True, exist_ok=True)

    (cfg.archives / "note.md").write_text("MAUVAIS_FICHIER_TRONE\n", encoding="utf-8")
    (archives_donnees / "note.md").write_text("BON_FICHIER_ARCHIVES_DONNEES\n", encoding="utf-8")
    (hub_as / "doc.md").write_text("HUB_ASSISTANT\n", encoding="utf-8")
    (atelier_as / "cmd-1").mkdir(exist_ok=True)
    (atelier_as / "cmd-1" / "meta.json").write_text('{"source":"atelier_as"}\n', encoding="utf-8")
    (banc_as / "exp.toml").write_text('ok = true\n', encoding="utf-8")

    installer_faux_assistant(
        cfg.assistant,
        hub=hub_as,
        archives_donnees=archives_donnees,
        dossier_atelier_commandes=atelier_as,
        dossier_banc=banc_as,
    )

    r_arch = assistant_moteur.lire_source(cfg, "archives/note.md")
    assert r_arch["contenu"] == "BON_FICHIER_ARCHIVES_DONNEES\n"
    assert assistant_moteur.lire_source(cfg, "hub/doc.md")["contenu"] == "HUB_ASSISTANT\n"
    assert "atelier_as" in assistant_moteur.lire_source(cfg, "atelier/cmd-1/meta.json")["contenu"]
    assert "ok = true" in assistant_moteur.lire_source(cfg, "banc/exp.toml")["contenu"]


def test_source_code_et_numero_de_ligne(env_trone: dict[str, Any], tmp_path: Path) -> None:
    """`code/<depot>/...` résout les dossiers de `chemins_code` et accepte un suffixe `:12` ou `:12-20`."""
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    depot_trone = tmp_path / "depots-code" / "trone"
    (depot_trone / "src").mkdir(parents=True, exist_ok=True)
    (depot_trone / "src" / "app.py").write_text(
        "\n".join(f"ligne_{i} = {i}" for i in range(1, 26)) + "\n",
        encoding="utf-8",
    )

    installer_faux_assistant(
        cfg.assistant,
        hub=cfg.hub,
        archives_donnees=cfg.archives,
        dossier_atelier_commandes=cfg.labo / "atelier" / "commandes",
        dossier_banc=cfg.labo / "banc",
        chemins_code=[depot_trone],
    )

    r_simple = assistant_moteur.lire_source(cfg, "code/trone/src/app.py:12")
    assert r_simple["chemin"] == "code/trone/src/app.py"
    assert r_simple["racine"] == "code"
    assert r_simple["ligne_debut"] == 12
    assert r_simple["ligne_fin"] == 12
    assert "ligne_12 = 12" in r_simple["contenu"]

    r_plage = assistant_moteur.lire_source(cfg, "code/trone/src/app.py:12-20")
    assert r_plage["chemin"] == "code/trone/src/app.py"
    assert r_plage["ligne_debut"] == 12
    assert r_plage["ligne_fin"] == 20

    # Dépôt hors chemins_code -> refusé
    with pytest.raises(ErreurTrone) as exc_inconnu:
        assistant_moteur.lire_source(cfg, "code/autre/src/app.py")
    assert exc_inconnu.value.code == "SOURCE_REFUSEE"

    # Plage invalide (:0 ou :20-12) -> refusée
    for invalide in ("code/trone/src/app.py:0", "code/trone/src/app.py:20-12"):
        with pytest.raises(ErreurTrone) as exc_bad:
            assistant_moteur.lire_source(cfg, invalide)
        assert exc_bad.value.code == "SOURCE_REFUSEE"


def test_source_dossier_remplace_par_un_lien(
    env_trone: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Descente par descripteurs (dir_fd + O_DIRECTORY|O_NOFOLLOW) : un dossier remplacé par un lien est refusé sans TOCTOU."""
    import os as _os
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    (cfg.hub / "a" / "b").mkdir(parents=True, exist_ok=True)
    (cfg.hub / "a" / "b" / "note.md").write_text("ok\n", encoding="utf-8")

    # 1. Vérifie que la descente utilise réellement `dir_fd` avec `O_DIRECTORY | O_NOFOLLOW`
    appels_open: list[tuple[str, int, int | None]] = []
    vrai_open = _os.open

    def espion_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        appels_open.append((str(path), flags, kwargs.get("dir_fd")))
        return vrai_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(_os, "open", espion_open)
    res = assistant_moteur.lire_source(cfg, "hub/a/b/note.md")
    assert res["contenu"] == "ok\n"

    # Au moins 2 ouvertures de dossiers intermédiaires ('a', 'b') + 1 ouverture du fichier ('note.md') via dir_fd
    appels_dir_fd = [a for a in appels_open if a[2] is not None]
    assert [a[0] for a in appels_dir_fd] == ["a", "b", "note.md"]
    drapeau_dir = _os.O_DIRECTORY | getattr(_os, "O_NOFOLLOW", 0)
    assert (appels_dir_fd[0][1] & drapeau_dir) == drapeau_dir
    assert (appels_dir_fd[1][1] & drapeau_dir) == drapeau_dir
    assert (appels_dir_fd[2][1] & getattr(_os, "O_NOFOLLOW", 0)) == getattr(_os, "O_NOFOLLOW", 0)

    # 2. Simule le remplacement concurrent d'un dossier intermédiaire par un lien juste avant son ouverture
    hors = tmp_path / "hors_hub"
    hors.mkdir(exist_ok=True)
    (hors / "note.md").write_text("SECRET\n", encoding="utf-8")
    bascule_faite = {"ok": False}

    def open_avec_echange(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if str(path) == "b" and kwargs.get("dir_fd") is not None and not bascule_faite["ok"]:
            bascule_faite["ok"] = True
            cible_b = cfg.hub / "a" / "b"
            (cible_b / "note.md").unlink()
            cible_b.rmdir()
            cible_b.symlink_to(hors)
        return vrai_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(_os, "open", open_avec_echange)
    with pytest.raises(ErreurTrone) as exc_lien:
        assistant_moteur.lire_source(cfg, "hub/a/b/note.md")
    assert exc_lien.value.code == "LIEN_SYMBOLIQUE_INTERDIT"


def test_source_casse_differente_refusee(env_trone: dict[str, Any]) -> None:
    """Les noms et extensions refusés sont comparés sans tenir compte de la casse."""
    from trone.noyau import assistant_moteur

    cfg = env_trone["cfg"]
    (cfg.hub / "jeton").write_text("secret\n", encoding="utf-8")
    (cfg.hub / "jeton.md").write_text("secret\n", encoding="utf-8")
    (cfg.hub / "cle.pem").write_text("secret\n", encoding="utf-8")
    (cfg.hub / "privee.key").write_text("secret\n", encoding="utf-8")
    (cfg.hub / ".env").write_text("secret\n", encoding="utf-8")
    (cfg.hub / "page.html").write_text("<html>\n", encoding="utf-8")
    (cfg.hub / "JETON").mkdir(exist_ok=True) if not (cfg.hub / "JETON").exists() else None

    for mauvais in (
        "hub/JETON",
        "hub/Jeton.MD",
        "hub/JETON.txt",
        "hub/Cle.PEM",
        "hub/PRIVEE.KEY",
        "hub/.ENV",
        "hub/.Env.Local",
        "hub/.GIT/config",
        "hub/page.HTML",
        "HUB/jeton.md",
    ):
        with pytest.raises(ErreurTrone) as exc:
            assistant_moteur.lire_source(cfg, mauvais)
        assert exc.value.code == "SOURCE_REFUSEE", f"{mauvais!r} aurait dû être refusé"


def test_phrases_sans_double_ponctuation(env_trone: dict[str, Any]) -> None:
    """Aucune double ponctuation (`….`, `..`) et les titres sont raccourcis avant la fin de phrase."""
    cfg = env_trone["cfg"]

    # Cas 1 : motif_echec long provoquant « L'architecte a échoué…. »
    # Cas 2 : rapport prêt en débordement « Ensuite : » provoquant « prêt dans…. »
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch(
                "c-echec",
                "Correction du moteur de l'assistant",
                "echec",
                nature="modification",
                motif_echec="L'architecte a échoué lors de la génération de la spécification complète",
            ),
            _cmd_orch(
                "e-plan",
                "Comparer deux stratégies de cache sur la Forge entière",
                "etude_plan_propose",
                nature="etude",
            ),
            _cmd_orch(
                "c-spec",
                "Refonte complète de l'affichage des cartes de commandes",
                "spec_proposee",
                nature="modification",
            ),
            _cmd_orch(
                "a-rap",
                "Audit complet de sécurité des routes de l'assistant et de l'Atelier",
                "rapport_pret",
                nature="analyse",
            ),
        ],
    )

    arb = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    toutes_phrases = [seg["texte"] + seg["suite"] for seg in arb["segments"]] + [arb["ensuite"]]
    for phrase in toutes_phrases:
        assert "…." not in phrase, f"Double ponctuation trouvée : {phrase!r}"
        assert ".." not in phrase, f"Double point trouvé : {phrase!r}"
        assert ".…" not in phrase, f"Double ponctuation trouvée : {phrase!r}"

    # Le motif tronqué ne doit pas se terminer par « …. »
    phrase_echec = arb["segments"][0]["texte"] + arb["segments"][0]["suite"]
    assert "L'architecte a échoué" in phrase_echec
    assert "…." not in phrase_echec

    # La mention « prêt dans l'Atelier » dans Ensuite n'est pas coupée au milieu du sens
    assert "prêt dans l'Atelier" in arb["ensuite"], f"Fin de phrase coupée : {arb['ensuite']!r}"
    assert "prêt dans…" not in arb["ensuite"]


def test_import_echoue_ne_laisse_aucun_module_a_demi_charge(tmp_path: Path) -> None:
    import sys

    from trone.noyau import confinement
    from trone.noyau.erreurs import ErreurTrone

    paquet = tmp_path / "src" / "paquet_essai"
    paquet.mkdir(parents=True)
    (paquet / "__init__.py").write_text("", encoding="utf-8")
    (paquet / "interface.py").write_text("from paquet_essai import frere\nraise RuntimeError('panne')\n", encoding="utf-8")
    (paquet / "frere.py").write_text("x = 1\n", encoding="utf-8")
    racine = tmp_path / "src"
    try:
        parent = confinement.importer_module_confine(racine, "paquet_essai", "paquet_essai")
        with pytest.raises(ErreurTrone):
            confinement.importer_module_confine(racine, "paquet_essai", "interface")
        assert not hasattr(parent, "interface")
        assert not hasattr(parent, "frere")

        (paquet / "interface.py").write_text("from paquet_essai import frere\nok = frere.x\n", encoding="utf-8")
        assert confinement.importer_module_confine(racine, "paquet_essai", "interface").ok == 1
    finally:
        confinement.purger_paquet("paquet_essai")
    assert "paquet_essai" not in sys.modules
