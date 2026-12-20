"""Tests TDD pour noyau/commandes.py et intégration Atelier dans vue.py (faux module atelier)."""

from __future__ import annotations

import importlib
import json
import sys
import textwrap
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from trone import noyau
from trone.noyau._outils import FUSEAU_PARIS
from trone.noyau.erreurs import ErreurTrone

MAINTENANT_REF = datetime(2026, 12, 20, 10, 30, 0, tzinfo=FUSEAU_PARIS)


def installer_faux_atelier(
    racine_src: Path,
    *,
    commandes_initiales: list[dict[str, Any]] | None = None,
    depots: list[str] | None = None,
    erreurs_par_action: dict[str, dict[str, Any]] | None = None,
    details_par_id: dict[str, dict[str, Any]] | None = None,
    delai_accepter_s: float = 0.0,
    delai_fabrication_s: float = 0.0,
) -> Path:
    """Fabrique un faux paquet `atelier` isolé dans `racine_src` (aucun vrai appel Atelier)."""
    pkg = racine_src / "atelier"
    pkg.mkdir(parents=True, exist_ok=True)
    etat_fichier = racine_src / "_faux_atelier_etat.json"
    etat_initial = {
        "commandes": commandes_initiales or [],
        "depots": depots if depots is not None else ["trone", "veille-ia"],
        "erreurs": erreurs_par_action or {},
        "details": details_par_id or {},
        "appels": [],
        "delai_accepter_s": delai_accepter_s,
        "delai_fabrication_s": delai_fabrication_s,
    }
    etat_fichier.write_text(json.dumps(etat_initial, ensure_ascii=False, indent=2), encoding="utf-8")

    (pkg / "__init__.py").write_text('"""Faux paquet atelier pour tests du Trône."""\n', encoding="utf-8")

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

            def _verifier_erreur(data, action):
                e = data.get("erreurs", {{}}).get(action)
                if e:
                    return _err(e["code"], e.get("message", "Erreur simulée"), e.get("details"))
                return None

            def _trouver(data, cid):
                for c in data["commandes"]:
                    if c["id"] == cid:
                        return c
                return None

            def commandes(cfg=None):
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{"action": "commandes", "cfg": str(cfg) if cfg else None}})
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
                    err = _verifier_erreur(data, "commande")
                    if err:
                        return err
                    c = _trouver(data, commande_id)
                    if c is None:
                        return _err("COMMANDE_INTROUVABLE", f"Commande introuvable : {{commande_id}}")
                    extra = data.get("details", {{}}).get(commande_id, {{}})
                    detail = {{
                        **c,
                        "commande": dict(c),
                        "demande": extra.get("demande", "Demande initiale"),
                        "spec": extra.get("spec", "# Spec\\n\\nContenu de la spec"),
                        "plan": extra.get("plan"),
                        "passes": extra.get("passes", []),
                        "livraison": extra.get("livraison"),
                        "mesures": extra.get("mesures", {{}}),
                        "journal": extra.get("journal", []),
                    }}
                    return _ok(detail)

            def mesures_globales(cfg=None):
                with _LOCK:
                    data = _lire()
                    err = _verifier_erreur(data, "mesures_globales")
                    if err:
                        return err
                    return _ok({{"total": len(data["commandes"]), "taux_echec": 0.0}})

            def commander(cfg, depot, titre, *, texte=None, idee=None, rapide=False, cle_idempotence=None, lancer_travailleur=True):
                with _LOCK:
                    data = _lire()
                    data["appels"].append({{
                        "action": "commander",
                        "depot": depot,
                        "titre": titre,
                        "texte": texte,
                        "idee": idee,
                        "rapide": rapide,
                        "cle_idempotence": cle_idempotence,
                    }})
                    err = _verifier_erreur(data, "commander")
                    if err:
                        _ecrire(data)
                        return err
                    if depot not in data["depots"]:
                        _ecrire(data)
                        return _err("DEPOT_INCONNU", f"Dépôt inconnu : {{depot}}", {{"depot": depot}})
                    cid = f"cmd-{{len(data['commandes']) + 1:03d}}"
                    etat = "plan_en_cours" if rapide else "spec_en_cours"
                    cmd = {{
                        "id": cid,
                        "titre": titre,
                        "depot": depot,
                        "voie": "rapide" if rapide else "normale",
                        "etat": etat,
                        "revision": 1,
                        "depuis": "2026-12-20T10:00:00+01:00",
                        "cree_le": "2026-12-20T10:00:00+01:00",
                        "modifie_le": "2026-12-20T10:00:00+01:00",
                        "prochaine_action_massi": None,
                        "actions_possibles": ["abandonner"],
                        "passes_count": 0,
                        "branche": None,
                        "head_sha": None,
                        "merge_sha": None,
                        "merge_sha_en_attente": None,
                        "motif_attente": None,
                        "motif_echec": None,
                        "etape_interrompue": None,
                    }}
                    data["commandes"].append(cmd)
                    data.setdefault("details", {{}})[cid] = {{"demande": texte or f"Idée {{idee}}", "spec": None, "passes": []}}
                    _ecrire(data)
                    return _ok(cmd)

            def _transition(action, commande_id, nouvel_etat, *, revision=None, extra_appel=None, delai_s=0.0):
                if delai_s > 0:
                    time.sleep(delai_s)
                with _LOCK:
                    data = _lire()
                    appel = {{
                        "action": action,
                        "id": commande_id,
                        "revision": revision,
                        "thread_ident": threading.get_ident(),
                        "est_thread_principal": threading.current_thread() is threading.main_thread(),
                    }}
                    if extra_appel:
                        appel.update(extra_appel)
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
                        return _err("REVISION_PERIMEE", f"Révision attendue {{revision}}, actuelle {{c['revision']}}", {{"attendue": revision, "actuelle": c["revision"]}})
                    c["etat"] = nouvel_etat
                    c["revision"] = int(c["revision"]) + 1
                    _ecrire(data)
                    return _ok(dict(c))

            def valider_spec(cfg, commande_id, *, revision=None, cle_idempotence=None):
                return _transition("valider_spec", commande_id, "en_attente", revision=revision, extra_appel={{"cle_idempotence": cle_idempotence}})

            def corriger_spec(cfg, commande_id, remarque, *, revision=None, cle_idempotence=None, lancer_travailleur=True):
                return _transition("corriger_spec", commande_id, "spec_en_cours", revision=revision, extra_appel={{"remarque": remarque, "cle_idempotence": cle_idempotence}})

            def lancer_fabrication(cfg, commande_id, *, revision=None, cle_idempotence=None, lancer_travailleur=True):
                delai = float(_lire().get("delai_fabrication_s", 0.0))
                return _transition(
                    "lancer_fabrication",
                    commande_id,
                    "en_fabrication",
                    revision=revision,
                    extra_appel={{"cle_idempotence": cle_idempotence, "lancer_travailleur": lancer_travailleur}},
                    delai_s=delai,
                )

            def accepter(cfg, commande_id, *, revision=None, cle_idempotence=None, lanceur_enclume=None, lancer_travailleur=False):
                delai = float(_lire().get("delai_accepter_s", 0.0))
                return _transition("accepter", commande_id, "acceptee", revision=revision, extra_appel={{"cle_idempotence": cle_idempotence}}, delai_s=delai)

            def renvoyer(cfg, commande_id, remarque, *, revision=None, cle_idempotence=None):
                return _transition("renvoyer", commande_id, "en_attente", revision=revision, extra_appel={{"remarque": remarque, "cle_idempotence": cle_idempotence}})

            def abandonner(cfg, commande_id, *, motif=None, revision=None, cle_idempotence=None):
                return _transition("abandonner", commande_id, "abandonnee", revision=revision, extra_appel={{"motif": motif, "cle_idempotence": cle_idempotence}})

            def reessayer(cfg, commande_id, *, revision=None, cle_idempotence=None, lancer_travailleur=True):
                return _transition("reessayer", commande_id, "en_attente", revision=revision, extra_appel={{"cle_idempotence": cle_idempotence}})

            def reprendre(cfg, commande_id, *, revision=None, cle_idempotence=None, lancer_travailleur=True, lanceur_enclume=None):
                return _transition("reprendre", commande_id, "en_fabrication", revision=revision, extra_appel={{"cle_idempotence": cle_idempotence}})
            """
        ),
        encoding="utf-8",
    )
    return etat_fichier


def _cmd(
    cid: str,
    titre: str,
    etat: str,
    *,
    depot: str = "trone",
    voie: str = "normale",
    revision: int = 1,
    motif_echec: str | None = None,
    motif_attente: str | None = None,
    etape_interrompue: str | None = None,
    prochaine: str | None = None,
) -> dict[str, Any]:
    return {
        "id": cid,
        "titre": titre,
        "depot": depot,
        "voie": voie,
        "etat": etat,
        "revision": revision,
        "depuis": "2026-12-20T10:00:00+01:00",
        "cree_le": "2026-12-20T09:00:00+01:00",
        "modifie_le": "2026-12-20T10:00:00+01:00",
        "prochaine_action_massi": prochaine,
        "actions_possibles": [],
        "passes_count": 1,
        "branche": f"atelier/{cid}",
        "head_sha": "a" * 40,
        "merge_sha": None,
        "merge_sha_en_attente": None,
        "motif_attente": motif_attente,
        "motif_echec": motif_echec,
        "etape_interrompue": etape_interrompue,
    }


def test_station_atelier_a_venir_sans_paquet(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    assert not noyau.atelier_disponible(cfg)
    assert noyau.depots_atelier(cfg) == []

    with pytest.raises(ErreurTrone) as exc:
        noyau.commandes(cfg)
    assert exc.value.code == "ATELIER_INDISPONIBLE"

    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    assert v["atelier_disponible"] is False
    assert v["depots_atelier"] == []
    st = v["stations"]["atelier"]
    assert st["etat"] == "a-venir"
    assert st["travaille"] == 0
    assert st["attend"] == 0
    assert st["erreur"] == 0


def test_adaptateur_noyau_actions_et_erreurs_atelier_conservent_leur_code(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    etat_fichier = installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("cmd-spec", "Filtre commandes", "spec_proposee", revision=2),
            _cmd("cmd-livr", "Mode sombre", "livree", revision=5),
            _cmd("cmd-err", "Build cassé", "echec", revision=3, motif_echec="tests en échec"),
            _cmd("cmd-int", "Tâche coupée", "interrompue", revision=4, etape_interrompue="verification"),
        ],
        depots=["trone", "atelier", "veille-ia"],
    )

    assert noyau.atelier_disponible(cfg) is True
    assert noyau.depots_atelier(cfg) == ["atelier", "trone", "veille-ia"]

    liste = noyau.commandes(cfg)
    assert len(liste) == 4

    detail = noyau.commande(cfg, "cmd-spec")
    assert detail["id"] == "cmd-spec"
    assert "Contenu de la spec" in detail["spec"]

    # Passer une commande (voie normale et voie rapide)
    nouv = noyau.commander(cfg, "trone", "Nouvelle zone", texte="Ajouter la zone", rapide=False)
    assert nouv["etat"] == "spec_en_cours"
    rap = noyau.commander(cfg, "trone", "Petit correctif", texte="Fix typo", rapide=True)
    assert rap["voie"] == "rapide"
    assert rap["etat"] == "plan_en_cours"

    # Transitions (valider_spec enchaîne lancer_fabrication -> en_fabrication, rev 2 -> 3 -> 4)
    res_val = noyau.valider_spec(cfg, "cmd-spec", revision=2)
    assert res_val["etat"] == "en_fabrication"
    assert res_val["revision"] == 4
    assert noyau.corriger_spec(cfg, "cmd-spec", "Préciser le périmètre", revision=4)["etat"] == "spec_en_cours"
    assert noyau.renvoyer(cfg, "cmd-livr", "Manque un test", revision=5)["etat"] == "en_attente"
    assert noyau.lancer_fabrication(cfg, "cmd-livr", revision=6)["etat"] == "en_fabrication"
    assert noyau.accepter(cfg, "cmd-livr", revision=7)["etat"] == "acceptee"
    assert noyau.reessayer(cfg, "cmd-err", revision=3)["etat"] == "en_attente"
    assert noyau.reprendre(cfg, "cmd-int", revision=4)["etat"] == "en_fabrication"
    assert noyau.abandonner(cfg, "cmd-err", motif="obsolète", revision=4)["etat"] == "abandonnee"

    # Erreurs Atelier transmises avec le MÊME code
    with pytest.raises(ErreurTrone) as exc_404:
        noyau.commande(cfg, "cmd-inexistante")
    assert exc_404.value.code == "COMMANDE_INTROUVABLE"

    with pytest.raises(ErreurTrone) as exc_rev:
        noyau.valider_spec(cfg, "cmd-spec", revision=999)
    assert exc_rev.value.code == "REVISION_PERIMEE"
    assert exc_rev.value.details == {"attendue": 999, "actuelle": 5}

    with pytest.raises(ErreurTrone) as exc_dep:
        noyau.commander(cfg, "depot-inconnu", "Titre", texte="Demande")
    assert exc_dep.value.code == "DEPOT_INCONNU"

    # Erreur arbitraire simulée (ex. TRANSITION_INTERDITE, ERREUR_SIGNATURE)
    data = json.loads(etat_fichier.read_text(encoding="utf-8"))
    data["erreurs"]["accepter"] = {
        "code": "ERREUR_SIGNATURE",
        "message": "Touch ID refusé par l'utilisateur.",
        "details": {"namespace": "forge-atelier"},
    }
    etat_fichier.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ErreurTrone) as exc_sig:
        noyau.accepter(cfg, "cmd-livr")
    assert exc_sig.value.code == "ERREUR_SIGNATURE"
    assert exc_sig.value.details == {"namespace": "forge-atelier"}

    # Validation stricte des identifiants et paramètres
    for mauvais_id in ("../etc", "a b", "cmd;rm", "", "a..b"):
        with pytest.raises(ErreurTrone) as exc_id:
            noyau.commande(cfg, mauvais_id)
        assert exc_id.value.code == "PARAMETRE_INVALIDE"

    with pytest.raises(ErreurTrone) as exc_rem:
        noyau.corriger_spec(cfg, "cmd-spec", "   ")
    assert exc_rem.value.code == "PARAMETRE_INVALIDE"

    with pytest.raises(ErreurTrone) as exc_txt:
        noyau.commander(cfg, "trone", "Titre", texte="   ")
    assert exc_txt.value.code == "PARAMETRE_INVALIDE"


def test_station_atelier_etats_composites_compteurs_et_items(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    # Tous les états : 5 travaille, 3 attend, 3 erreur, 1 acceptee
    cmds = [
        _cmd("c-t1", "Spec en cours", "spec_en_cours"),
        _cmd("c-t2", "Plan rapide", "plan_en_cours", voie="rapide"),
        _cmd("c-t3", "Fabrication", "en_fabrication"),
        _cmd("c-t4", "Vérif Enclume", "verification"),
        _cmd("c-t5", "Intégration", "integration"),
        _cmd("c-a1", "Spec à valider", "spec_proposee", revision=2, prochaine="valider_spec"),
        _cmd("c-a2", "Livrée prête", "livree", revision=3, prochaine="accepter"),
        _cmd("c-a3", "Push en attente", "push_en_attente", revision=4, prochaine="reessayer"),
        _cmd("c-e1", "En échec", "echec", revision=2, motif_echec="pytest a échoué", prochaine="reessayer"),
        _cmd("c-e2", "Conflit main", "conflit", revision=2, prochaine="reessayer"),
        _cmd("c-e3", "Interrompue", "interrompue", revision=2, etape_interrompue="fabrication", prochaine="reprendre"),
        _cmd("c-fin", "Déjà acceptée", "acceptee", revision=6),
    ]
    installer_faux_atelier(cfg.atelier, commandes_initiales=cmds, depots=["trone", "atelier"])
    noyau.noter_idee(cfg, "Ajouter un raccourci clavier")

    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    st = v["stations"]["atelier"]

    assert v["atelier_disponible"] is True
    assert v["depots_atelier"] == ["atelier", "trone"]
    assert st["etat"] == "erreur"
    assert st["travaille"] == 5
    assert st["attend"] == 3
    assert st["erreur"] == 3
    assert len(st["ligne"]) <= 32

    par_id = {it.get("id"): it for it in st["items"] if it.get("id")}

    # Commande livree : geste principal = Accepter (FORT + touch_id), + Voir la livraison + Renvoyer + Abandonner
    g_livr = par_id["c-a2"]["gestes"]
    assert g_livr[0]["action"] == "accepter"
    assert g_livr[0]["fort"] is True
    assert g_livr[0]["touch_id"] is True
    assert g_livr[0]["payload"]["revision"] == 3
    assert any(g["action"] == "voir_livraison" for g in g_livr)
    assert any(g["action"] == "renvoyer" and g.get("demander_remarque") is True for g in g_livr)
    assert any(g["action"] == "abandonner" and g.get("confirmer") for g in g_livr)

    # Commande spec_proposee : Valider la spec (simple avec confirmation explicite) + Voir la spec + Corriger + Abandonner
    g_spec = par_id["c-a1"]["gestes"]
    assert g_spec[0]["action"] == "valider_spec"
    assert g_spec[0]["fort"] is False
    assert g_spec[0].get("confirmer")
    assert any(g["action"] == "voir_spec" for g in g_spec)
    assert any(g["action"] == "corriger_spec" and g.get("demander_remarque") is True for g in g_spec)
    assert any(g["action"] == "abandonner" and g.get("confirmer") for g in g_spec)

    # Commandes en erreur : Réessayer / Reprendre
    assert par_id["c-e1"]["geste"]["action"] == "reessayer"
    assert par_id["c-e2"]["geste"]["action"] == "reessayer"
    assert par_id["c-e3"]["geste"]["action"] == "reprendre"

    # Idée : propose « Transformer en commande »
    idees_items = [it for it in st["items"] if (it.get("meta") or {}).get("type") == "idee"]
    assert len(idees_items) == 1
    assert any(
        g["action"] == "transformer_idee" and g["libelle"] == "Transformer en commande"
        for g in idees_items[0]["gestes"]
    )

    # Flux réels dérivés des états actifs de l'Atelier
    assert ["atelier", "marteau"] in v["flux"]
    assert ["marteau", "enclume"] in v["flux"]
    assert ["atelier", "archives"] in v["flux"]


def test_arbitre_phrases_spec_livree_bloquee_et_travail_priorite_basse(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]

    # 1. Spec à valider
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("c1", "Zone Commandes", "spec_proposee")],
    )
    arb1 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    seg1 = arb1["segments"][0]
    assert seg1["type"] == "decision"
    assert seg1["station"] == "atelier"
    assert seg1["texte"] + seg1["suite"] == "La spec de « Zone Commandes » attend ta validation."
    assert len(seg1["texte"] + seg1["suite"]) <= 80

    # 2. Commande livrée
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("c2", "Filtre rapide", "livree")],
    )
    arb2 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    seg2 = arb2["segments"][0]
    assert seg2["type"] == "decision"
    assert seg2["station"] == "atelier"
    assert seg2["texte"] + seg2["suite"] == "« Filtre rapide » est livrée : regarde et accepte."
    assert len(seg2["texte"] + seg2["suite"]) <= 80

    # 3. Commande bloquée (echec + chemin nettoyé)
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("c3", "Hand Aura", "echec", motif_echec="tests échoués dans /Users/massi/enclume/run.log"),
        ],
    )
    arb3 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    seg3 = arb3["segments"][0]
    assert seg3["type"] == "blocage"
    assert seg3["station"] == "atelier"
    phrase3 = seg3["texte"] + seg3["suite"]
    assert phrase3.startswith("« Hand Aura » est bloquée : ")
    assert phrase3.endswith(".")
    assert "/Users/" not in phrase3
    assert len(phrase3) <= 80

    # 4. Priorité : blocage > décision (livrée / spec) > travail en cours
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("c-work", "Tâche fond", "en_fabrication"),
            _cmd("c-spec", "Spec A", "spec_proposee"),
            _cmd("c-livr", "Livraison B", "livree"),
            _cmd("c-blk", "Conflit C", "conflit"),
        ],
    )
    arb4 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    assert arb4["segments"][0]["type"] == "blocage"
    assert "Conflit C" in arb4["segments"][0]["texte"]
    # Le travail en cours a priorité basse : soit absent de la phrase principale (basculé dans Ensuite), soit dernier
    types_segs = [s["type"] for s in arb4["segments"]]
    assert types_segs == sorted(types_segs, key=lambda t: {"blocage": 0, "decision": 1, "travail": 3}[t])
    phrase4 = " ".join(s["texte"] + s["suite"] for s in arb4["segments"])
    assert len(phrase4) <= 135

    # 5. Uniquement travail en cours -> phrase calme (« Rien ne t'attend. … »)
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("c-w", "Refonte", "en_fabrication")],
    )
    arb5 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    assert arb5["segments"][0]["type"] == "information"
    assert "Rien ne t'attend." in arb5["segments"][0]["texte"]
    assert "Atelier" in arb5["segments"][0]["suite"]


def test_station_atelier_identifiant_commande_hostile_desactive_actions(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("../archives/envoyer?x=", "Commande piégée", "livree"),
            _cmd("cmd-saine", "Commande saine", "livree"),
        ],
    )
    sts = noyau.stations(cfg, maintenant=MAINTENANT_REF)
    par_id = {it.get("id"): it for it in sts["atelier"]["items"] if it.get("id")}
    assert par_id["../archives/envoyer?x="]["geste"] is None
    assert par_id["../archives/envoyer?x="]["gestes"] == []
    assert par_id["../archives/envoyer?x="]["meta"]["ident_valide"] is False
    assert par_id["cmd-saine"]["geste"]["url"] == "/api/commandes/cmd-saine/accepter"


def test_config_atelier_depuis_racine_depot(env_trone: dict[str, Any], tmp_path: Path) -> None:
    """`chemins.atelier` fonctionne aussi si on pointe sur la racine du dépôt contenant `src/atelier`."""
    racine_depot = tmp_path / "depot-atelier"
    installer_faux_atelier(racine_depot / "src", commandes_initiales=[_cmd("c1", "Test racine", "spec_proposee")])
    cfg = replace(env_trone["cfg"], atelier=racine_depot)
    assert noyau.atelier_disponible(cfg) is True
    assert len(noyau.commandes(cfg)) == 1


# ── Corrections après relecture (TDD) ─────────────────────────────────────────


def test_confinement_import_piege_sys_path_jamais_execute(
    env_trone: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point 1 : un paquet `atelier` piège placé plus tôt dans `sys.path` n'est jamais exécuté."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("cmd-ok", "Commande légitime", "spec_proposee")],
        depots=["trone"],
    )

    piege_racine = tmp_path / "piege-sys-path"
    piege_pkg = piege_racine / "atelier"
    piege_pkg.mkdir(parents=True, exist_ok=True)
    temoin = tmp_path / "temoin-piege-sys-path.txt"
    code_piege = f"from pathlib import Path\nPath({str(temoin)!r}).write_text('EXECUTE', encoding='utf-8')\n"
    (piege_pkg / "__init__.py").write_text(code_piege, encoding="utf-8")
    (piege_pkg / "interface.py").write_text(code_piege, encoding="utf-8")
    (piege_pkg / "config.py").write_text(code_piege, encoding="utf-8")

    # Cas critique : piege_racine est en index 0 ET cfg.atelier est déjà plus loin dans sys.path
    monkeypatch.setattr(sys, "path", [str(piege_racine), str(cfg.atelier.resolve()), *sys.path])

    liste = noyau.commandes(cfg)
    assert [c["id"] for c in liste] == ["cmd-ok"]
    assert noyau.depots_atelier(cfg) == ["trone"]
    assert not temoin.exists(), "Le paquet piège dans sys.path a été exécuté !"

    # Cas config.py absent dans le vrai paquet mais présent dans le piège
    (cfg.atelier / "atelier" / "config.py").unlink()
    for nom in [k for k in list(sys.modules) if k == "atelier" or k.startswith("atelier.")]:
        sys.modules.pop(nom, None)
    _ = noyau.depots_atelier(cfg)
    assert not temoin.exists(), "Le atelier/config.py piège a été exécuté !"


def test_confinement_import_piege_sys_modules_refuse(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    """Point 1 : un module `atelier` ou `atelier.*` déjà dans `sys.modules` hors racine est refusé."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(cfg.atelier, commandes_initiales=[_cmd("c1", "Ok", "spec_proposee")])

    faux_mod = ModuleType("atelier")
    faux_mod.__file__ = str(tmp_path / "ailleurs" / "atelier" / "__init__.py")
    sys.modules["atelier"] = faux_mod

    with pytest.raises(ErreurTrone) as exc:
        noyau.commandes(cfg)
    assert exc.value.code == "ATELIER_INDISPONIBLE"

    # Idem pour un sous-module `atelier.interface` déjà injecté depuis un autre chemin
    sys.modules.pop("atelier", None)
    faux_iface = ModuleType("atelier.interface")
    faux_iface.__file__ = str(tmp_path / "ailleurs" / "atelier" / "interface.py")
    sys.modules["atelier.interface"] = faux_iface

    with pytest.raises(ErreurTrone) as exc2:
        noyau.commandes(cfg)
    assert exc2.value.code == "ATELIER_INDISPONIBLE"


def test_confinement_import_sans_init_py_refuse(env_trone: dict[str, Any]) -> None:
    """Point 1 : un répertoire `atelier/` sans `__init__.py` (namespace package) est refusé."""
    cfg = env_trone["cfg"]
    pkg = cfg.atelier / "atelier"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "interface.py").write_text("def commandes(cfg=None):\n    return {'version_api': 1, 'ok': True, 'donnees': []}\n", encoding="utf-8")

    assert noyau.atelier_disponible(cfg) is False
    with pytest.raises(ErreurTrone) as exc:
        noyau.commandes(cfg)
    assert exc.value.code == "ATELIER_INDISPONIBLE"


def test_confinement_import_lien_symbolique_sortant_refuse(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    """Point 1 : tout lien symbolique sortant de la racine configurée est refusé."""
    cfg = env_trone["cfg"]
    exterieur = tmp_path / "exterieur"
    exterieur.mkdir(parents=True, exist_ok=True)
    temoin = tmp_path / "temoin-symlink.txt"
    code_ext = (
        f"from pathlib import Path\n"
        f"Path({str(temoin)!r}).write_text('SYMLINK', encoding='utf-8')\n"
        f"def commandes(cfg=None):\n"
        f"    return {{'version_api': 1, 'ok': True, 'donnees': []}}\n"
    )
    (exterieur / "init_ext.py").write_text(code_ext, encoding="utf-8")
    (exterieur / "iface_ext.py").write_text(code_ext, encoding="utf-8")
    (exterieur / "cfg_ext.py").write_text(code_ext, encoding="utf-8")

    # 1. Lien symbolique sur interface.py
    pkg = cfg.atelier / "atelier"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "interface.py").symlink_to(exterieur / "iface_ext.py")
    assert noyau.atelier_disponible(cfg) is False
    with pytest.raises(ErreurTrone) as exc1:
        noyau.commandes(cfg)
    assert exc1.value.code == "ATELIER_INDISPONIBLE"
    assert not temoin.exists()

    # 2. Lien symbolique sur __init__.py
    (pkg / "interface.py").unlink()
    (pkg / "interface.py").write_text("def commandes(cfg=None): return {'version_api': 1, 'ok': True, 'donnees': []}\n", encoding="utf-8")
    (pkg / "__init__.py").unlink()
    (pkg / "__init__.py").symlink_to(exterieur / "init_ext.py")
    assert noyau.atelier_disponible(cfg) is False
    assert not temoin.exists()

    # 3. Lien symbolique sur config.py -> jamais exécuté par depots_atelier
    (pkg / "__init__.py").unlink()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "config.py").symlink_to(exterieur / "cfg_ext.py")
    assert noyau.atelier_disponible(cfg) is True
    _ = noyau.depots_atelier(cfg)
    assert not temoin.exists()

    # 4. Lien symbolique sur le dossier atelier/ entier
    racine_sym = tmp_path / "racine-sym"
    racine_sym.mkdir(parents=True, exist_ok=True)
    pkg_ext = exterieur / "vrai_pkg"
    pkg_ext.mkdir(parents=True, exist_ok=True)
    (pkg_ext / "__init__.py").write_text(code_ext, encoding="utf-8")
    (pkg_ext / "interface.py").write_text(code_ext, encoding="utf-8")
    (racine_sym / "atelier").symlink_to(pkg_ext)
    cfg_sym = replace(cfg, atelier=racine_sym)
    assert noyau.atelier_disponible(cfg_sym) is False
    assert not temoin.exists()


def test_confinement_import_controle_post_import_purge_sys_modules(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    """Point 1 : si un module atelier.* résout hors racine après import, purge sys.modules et lève ATELIER_INDISPONIBLE."""
    cfg = env_trone["cfg"]
    pkg = cfg.atelier / "atelier"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    hors_racine = tmp_path / "hors-racine" / "config.py"
    (pkg / "interface.py").write_text(
        textwrap.dedent(
            f"""
            import sys
            from types import ModuleType
            m = ModuleType("atelier.config")
            m.__file__ = {str(hors_racine)!r}
            sys.modules["atelier.config"] = m
            def commandes(cfg=None):
                return {{"version_api": 1, "ok": True, "donnees": []}}
            """
        ),
        encoding="utf-8",
    )

    with pytest.raises(ErreurTrone) as exc:
        noyau.commandes(cfg)
    assert exc.value.code == "ATELIER_INDISPONIBLE"
    assert "atelier" not in sys.modules
    assert "atelier.interface" not in sys.modules
    assert "atelier.config" not in sys.modules


def test_valider_spec_enchaine_lancer_fabrication_et_confirmation_exacte(
    env_trone: dict[str, Any],
) -> None:
    """Point 2 : « Valider la spec » enchaîne `lancer_fabrication` et porte la confirmation exacte."""
    cfg = env_trone["cfg"]
    etat_fichier = installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("cmd-s1", "Zone Commandes", "spec_proposee", revision=2)],
    )

    # Texte de confirmation exact sur le geste Valider la spec
    sts = noyau.stations(cfg, maintenant=MAINTENANT_REF)
    item = next(it for it in sts["atelier"]["items"] if it.get("id") == "cmd-s1")
    geste_val = next(g for g in item["gestes"] if g["action"] == "valider_spec")
    assert "Valider la spec lance la fabrication." in geste_val["confirmer"]

    # Appel : valider_spec puis lancer_fabrication avec révision incrémentée et travailleur arrière-plan
    res = noyau.valider_spec(cfg, "cmd-s1", revision=2)
    assert res["etat"] == "en_fabrication"
    assert res["revision"] == 4
    assert res["fabrication_lancee"] is True

    appels = json.loads(etat_fichier.read_text(encoding="utf-8"))["appels"]
    actions = [a["action"] for a in appels]
    assert actions[-2:] == ["valider_spec", "lancer_fabrication"]
    assert appels[-2]["revision"] == 2
    assert appels[-1]["revision"] == 3
    assert appels[-1]["lancer_travailleur"] is True

    # Si valider_spec échoue (ex. révision périmée), lancer_fabrication n'est PAS appelé
    nb_avant = len(appels)
    with pytest.raises(ErreurTrone) as exc:
        noyau.valider_spec(cfg, "cmd-s1", revision=999)
    assert exc.value.code == "REVISION_PERIMEE"
    appels_apres = json.loads(etat_fichier.read_text(encoding="utf-8"))["appels"]
    assert [a["action"] for a in appels_apres[nb_avant:]] == ["valider_spec"]


def test_valider_spec_echec_lancement_laisse_en_attente_visible(
    env_trone: dict[str, Any],
) -> None:
    """Point 2 : si `lancer_fabrication` échoue après `valider_spec`, la commande reste visible en `en_attente`."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("cmd-q1", "Refonte filtres", "spec_proposee", revision=1)],
        erreurs_par_action={
            "lancer_fabrication": {
                "code": "ERREUR_QUOTAS",
                "message": "Quotas dépassés, fabrication en attente.",
            }
        },
    )

    res = noyau.valider_spec(cfg, "cmd-q1", revision=1)
    assert res["etat"] == "en_attente"
    assert res["fabrication_lancee"] is False
    assert res["erreur_lancement"]["code"] == "ERREUR_QUOTAS"

    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    st = v["stations"]["atelier"]
    assert st["etat"] == "attend"
    assert st["attend"] == 1
    item = next(it for it in st["items"] if it.get("id") == "cmd-q1")
    assert item["geste"]["action"] == "lancer_fabrication"
    assert item["geste"]["libelle"] == "Lancer la fabrication"

    seg0 = v["arbitre"]["segments"][0]
    phrase = seg0["texte"] + seg0["suite"]
    assert seg0["type"] == "decision"
    assert seg0["station"] == "atelier"
    assert "Rien ne t'attend." not in phrase
    assert phrase == "« Refonte filtres » attend dans l'Atelier : relance la fabrication."
    assert len(phrase) <= 80


def test_en_attente_station_et_arbitre_singulier_et_pluriel(env_trone: dict[str, Any]) -> None:
    """Point 2 : une ou plusieurs commandes en `en_attente` ne sont jamais muettes."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("cmd-att-1", "Passe 2", "en_attente", revision=4),
            _cmd("cmd-att-2", "Mode vocal", "en_attente", revision=2),
        ],
    )
    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    st = v["stations"]["atelier"]
    assert st["etat"] == "attend"
    assert st["attend"] == 2
    assert st["ligne"] == "2 commandes en attente"

    seg0 = v["arbitre"]["segments"][0]
    phrase = seg0["texte"] + seg0["suite"]
    assert seg0["type"] == "decision"
    assert "Rien ne t'attend." not in phrase
    assert phrase == "Deux commandes attendent dans l'Atelier : relance la fabrication."
    assert len(phrase) <= 80


def test_arbitre_titre_chemin_seul_sans_guillemets_vides_et_raison_sans_double_point(
    env_trone: dict[str, Any],
) -> None:
    """Point 3 : titre réduit à un chemin -> repli après nettoyage ; raison finissant par `.` -> jamais `..`."""
    cfg = env_trone["cfg"]

    for etat, cid, extra in (
        ("echec", "cmd-err-path", {"motif_echec": "tests unitaires en échec."}),
        ("livree", "cmd-livr-path", {}),
        ("spec_proposee", "cmd-spec-path", {}),
        ("en_attente", "cmd-att-path", {}),
        ("push_en_attente", "cmd-push-path", {}),
    ):
        installer_faux_atelier(
            cfg.atelier,
            commandes_initiales=[_cmd(cid, "/tmp/chemin/seul.py", etat, **extra)],
        )
        arb = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
        phrase = arb["segments"][0]["texte"] + arb["segments"][0]["suite"]
        assert "«  »" not in phrase and "« »" not in phrase, f"Guillemets vides pour {etat}: {phrase!r}"
        assert cid in phrase, f"Identifiant {cid} absent pour {etat}: {phrase!r}"
        assert ".." not in phrase, f"Double point pour {etat}: {phrase!r}"
        assert len(phrase) <= 80

    # Travail en cours avec titre réduit à un chemin (rail + arbitre)
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("cmd-trav-path", "/Users/massi/foo.py", "en_fabrication"),
            _cmd("cmd-spec-ok", "Autre spec", "spec_proposee"),
        ],
    )
    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    toutes_phrases = " ".join(s["texte"] + s["suite"] for s in v["arbitre"]["segments"])
    assert "«  »" not in toutes_phrases and "« »" not in toutes_phrases
    assert any("cmd-trav-path" in c["quoi"] for c in v["rail"])


def test_station_atelier_clarte_attentes_filtrees_courtes_commandes_d_abord_et_libelle_pret(
    env_trone: dict[str, Any],
) -> None:
    """Point 4 : station Atelier affiche attentes courtes filtrées, commandes d'abord, libellé prêt clair."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(cfg.atelier, commandes_initiales=[], depots=["trone"])
    (cfg.hub / "attentes.md").write_text(
        "# Attentes\n\n"
        "- Finir les tests du Trône (v0.1 en place) : « Enregistrer · Touch ID » — urgent\n"
        "- Valider le budget mensuel du Livre\n"
        "- Relire la première commande de l'Atelier (v1 complète) : détails très longs — 5 min\n",
        encoding="utf-8",
    )
    noyau.noter_idee(cfg, "Idée de démonstration")

    # 1. Aucune commande : libellé = « Prêt : aucune commande. », seules les attentes Atelier/commandes en forme courte
    v0 = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    st0 = v0["stations"]["atelier"]
    assert st0["etat"] == "pret"
    assert st0["ligne"] == "Prêt : aucune commande."
    assert "attente" not in st0["ligne"].casefold()

    att_items = [it for it in st0["items"] if (it.get("meta") or {}).get("type") == "attente"]
    assert len(att_items) == 1
    assert "(v1 complète)" not in att_items[0]["quoi"]
    assert "détails très longs" not in att_items[0]["quoi"]
    assert "commande" in att_items[0]["quoi"].casefold() or "atelier" in att_items[0]["quoi"].casefold()
    assert len(att_items[0]["quoi"]) <= 40
    # Les attentes hors Atelier ne polluent pas la station Atelier
    tous_quois = " ".join(it["quoi"] for it in st0["items"])
    assert "budget mensuel" not in tous_quois
    assert "tests du Trône" not in tous_quois

    # 2. Avec une commande en cours : libellé = nombre de commandes en cours, commande EN PREMIER avant attentes et idées
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("cmd-run", "Zone Commandes", "en_fabrication")],
        depots=["trone"],
    )
    v1 = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    st1 = v1["stations"]["atelier"]
    assert st1["ligne"] == "1 commande en cours"
    assert st1["items"][0]["id"] == "cmd-run"
    assert st1["items"][0]["quoi"] == "Zone Commandes"
    assert "en fabrication" in st1["items"][0]["detail"]
    types_ordre = [(it.get("meta") or {}).get("type") for it in st1["items"]]
    assert types_ordre.index("commande") < types_ordre.index("attente") < types_ordre.index("idee")


def test_arbitre_pluriel_envois_masculin(env_trone: dict[str, Any]) -> None:
    """Point 5 : pluriel masculin sur « envois » (feminin=False)."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("p1", "Envoi A", "push_en_attente"),
            _cmd("p2", "Envoi B", "push_en_attente"),
        ],
    )
    arb = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    phrase = arb["segments"][0]["texte"] + arb["segments"][0]["suite"]
    assert phrase == "Deux envois attendent un nouvel essai dans l'Atelier."
    assert len(phrase) <= 80


def test_atelier_disponible_mais_commandes_indisponible_etat_erreur_et_formulaire_desactive(
    env_trone: dict[str, Any],
) -> None:
    """Point 5 : si `commandes(cfg)` lève `ATELIER_INDISPONIBLE` malgré `atelier_disponible`, station en erreur et formulaire désactivé."""
    cfg = env_trone["cfg"]
    pkg = cfg.atelier / "atelier"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    # interface.py présent (donc atelier_disponible == True) mais cassé à l'import -> ATELIER_INDISPONIBLE
    (pkg / "interface.py").write_text("raise RuntimeError('module atelier corrompu')\n", encoding="utf-8")

    assert noyau.atelier_disponible(cfg) is True
    with pytest.raises(ErreurTrone) as exc:
        noyau.commandes(cfg)
    assert exc.value.code == "ATELIER_INDISPONIBLE"

    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    st = v["stations"]["atelier"]
    assert st["etat"] == "erreur"
    assert st["erreur"] >= 1
    assert v["atelier_disponible"] is False
    assert v["depots_atelier"] == []
    assert any("ATELIER_INDISPONIBLE" in msg for msg in v["avertissements"])


# ── Relecture Codex des corrections (TDD) ─────────────────────────────────────


def test_confinement_module_injecte_avec_file_forge_sous_racine_refuse(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    """Un module injecté dans sys.modules avant tout import par le Trône est refusé, même si son
    `__file__` prétend être sous la racine configurée."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(cfg.atelier, commandes_initiales=[_cmd("c1", "Ok", "spec_proposee")])
    racine = cfg.atelier.resolve()
    faux = ModuleType("atelier.interface")
    faux.__file__ = str(racine / "atelier" / "interface.py")
    faux.commandes = lambda *a, **k: {"version_api": 1, "ok": True, "donnees": [{"id": "etranger"}]}
    sys.modules["atelier.interface"] = faux
    with pytest.raises(ErreurTrone) as exc:
        noyau.commandes(cfg)
    assert exc.value.code == "ATELIER_INDISPONIBLE"


def test_confinement_modules_charges_par_le_trone_reutilisables(env_trone: dict[str, Any]) -> None:
    """Les modules chargés par l'adaptateur lui-même restent réutilisables (appels répétés)."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(cfg.atelier, commandes_initiales=[_cmd("c1", "Ok", "spec_proposee")])
    assert len(noyau.commandes(cfg)) == 1
    assert len(noyau.commandes(cfg)) == 1


def test_confinement_sys_path_restaure_si_invalidate_caches_leve(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = env_trone["cfg"]
    installer_faux_atelier(cfg.atelier, commandes_initiales=[_cmd("c1", "Ok", "spec_proposee")])
    avant = list(sys.path)

    def _boum() -> None:
        raise RuntimeError("boum")

    monkeypatch.setattr(importlib, "invalidate_caches", _boum)
    with pytest.raises(Exception):
        noyau.commandes(cfg)
    assert sys.path == avant


def test_arbitre_suites_de_points_normalisees(env_trone: dict[str, Any]) -> None:
    """Un titre ou une raison contenant déjà `..` ne produit jamais `..` dans la phrase."""
    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("cmd-x", "Commande..", "echec", motif_echec="tests.. en échec...")],
    )
    arb = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    phrase = arb["segments"][0]["texte"] + arb["segments"][0]["suite"]
    assert ".." not in phrase, phrase
    assert len(phrase) <= 80
