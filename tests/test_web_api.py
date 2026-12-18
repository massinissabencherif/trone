"""Tests TDD de l'API JSON /api/... et du cycle de vie de l'application web."""

from __future__ import annotations

import json
import stat
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from tests.conftest import creer_experience
from trone.noyau.signature import SignataireCleFichier


def _headers_bearer(cfg: Any) -> dict[str, str]:
    jeton = (cfg.dossier_trone / "jeton").read_text(encoding="utf-8").strip()
    return {
        "Host": f"{cfg.adresse}:{cfg.port}",
        "Authorization": f"Bearer {jeton}",
    }


def test_api_sante_etat_brief_et_approbations_promouvoir_refuser_rapport(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    creer_experience(
        env_trone["labo"],
        "exp-api-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T01:10:00+01:00",
        rapport_texte="# Rapport exp-api-1\n\nTout passe.\n",
    )
    creer_experience(
        env_trone["labo"],
        "exp-api-2",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T02:10:00+01:00",
    )

    signataire = SignataireCleFichier(env_trone["cle_privee"])
    app = creer_app(cfg, signataire=signataire)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)

        # GET /api/sante (sans auth)
        r_sante = client.get("/api/sante", headers={"Host": f"{cfg.adresse}:{cfg.port}"})
        assert r_sante.status_code == 200
        sante_json = r_sante.json()
        assert sante_json["ok"] is True
        assert sante_json["service"] == "trone"
        assert isinstance(sante_json.get("instance"), str) and sante_json["instance"]
        assert sante_json["version_api"] == 1

        # GET /api/etat ne marque pas derniere_visite
        r_etat = client.get("/api/etat", headers=hdrs)
        assert r_etat.status_code == 200
        data_etat = r_etat.json()
        assert data_etat["version_api"] == 1
        assert data_etat["approbations"]["total"] == 2
        assert not cfg.etat_chemin.exists()

        # GET /api/brief reste pur (ne marque jamais derniere_visite)
        r_brief = client.get("/api/brief", headers=hdrs)
        assert r_brief.status_code == 200
        assert r_brief.json()["version_api"] == 1
        assert 3 <= len(r_brief.json()["phrases"]) <= 6
        assert not cfg.etat_chemin.exists()

        # POST /api/visite marque derniere_visite
        r_visite = client.post("/api/visite", headers=hdrs)
        assert r_visite.status_code == 200
        assert r_visite.json()["version_api"] == 1
        assert r_visite.json()["derniere_visite"]
        assert cfg.etat_chemin.is_file()

        # GET /api/approbations
        r_app = client.get("/api/approbations", headers=hdrs)
        assert r_app.status_code == 200
        assert r_app.json()["version_api"] == 1
        assert r_app.json()["total"] == 2

        # GET /api/experiences/{id}/rapport
        r_rep = client.get("/api/experiences/exp-api-1/rapport", headers=hdrs)
        assert r_rep.status_code == 200
        assert r_rep.json()["version_api"] == 1
        assert "Tout passe." in r_rep.json()["rapport"]

        # Rapport inexistant -> 404
        r_rep_404 = client.get("/api/experiences/exp-inconnue/rapport", headers=hdrs)
        assert r_rep_404.status_code == 404
        assert r_rep_404.json()["code"] == "EXPERIENCE_INTROUVABLE"

        # Promouvoir sans champion_attendu -> 400
        r_prom_400 = client.post("/api/approbations/exp-api-2/promouvoir", json={}, headers=hdrs)
        assert r_prom_400.status_code == 400
        assert r_prom_400.json()["code"] == "PARAMETRE_INVALIDE"

        # Promouvoir exp-api-2 (v1 -> v3) -> 200
        r_prom = client.post(
            "/api/approbations/exp-api-2/promouvoir",
            json={"champion_attendu": v1},
            headers=hdrs,
        )
        assert r_prom.status_code == 200
        assert r_prom.json()["version_api"] == 1
        assert r_prom.json()["champion"]["empreinte"] == v3

        # exp-api-1 est maintenant OBSOLÈTE (champion actuel = v3 != v1) -> 409 CHAMPION_OBSOLETE
        r_obs = client.post(
            "/api/approbations/exp-api-1/promouvoir",
            json={"champion_attendu": v1},
            headers=hdrs,
        )
        assert r_obs.status_code == 409
        err = r_obs.json()
        assert err["code"] == "CHAMPION_OBSOLETE"
        assert "message" in err and "details" in err

        # Refuser exp-api-1 -> 200
        r_ref = client.post(
            "/api/approbations/exp-api-1/refuser",
            json={"motif": "remplacée"},
            headers=hdrs,
        )
        assert r_ref.status_code == 200
        assert r_ref.json()["motif"] == "remplacée"

        # La file est maintenant vide
        r_app2 = client.get("/api/approbations", headers=hdrs)
        assert r_app2.json()["total"] == 0


def test_api_archives_enregistrer_envoyer_et_catalogue(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    creer_experience(
        env_trone["labo"],
        "exp-arch-1",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)

        # Rien à enregistrer -> 409
        r_rien = client.post("/api/archives/enregistrer", headers=hdrs)
        assert r_rien.status_code == 409
        assert r_rien.json()["code"] == "RIEN_A_ENREGISTRER"

        # Ajoute une entrée via refus puis enregistre
        r_ref = client.post(
            "/api/approbations/exp-arch-1/refuser",
            json={"motif": "test archives"},
            headers=hdrs,
        )
        assert r_ref.status_code == 200

        r_enr = client.post("/api/archives/enregistrer", headers=hdrs)
        assert r_enr.status_code == 200
        assert r_enr.json()["version_api"] == 1
        assert r_enr.json()["commite"] is True
        assert r_enr.json()["envoye"] is True

        # Envoyer seul -> 200
        r_env = client.post("/api/archives/envoyer", headers=hdrs)
        assert r_env.status_code == 200
        assert r_env.json()["envoye"] is True

        # Catalogue
        r_cat = client.get("/api/catalogue", params={"q": "vps"}, headers=hdrs)
        assert r_cat.status_code == 200
        assert r_cat.json()["version_api"] == 1
        assert len(r_cat.json()["resultats"]) == 1
        assert r_cat.json()["resultats"][0]["nom"] == "mon-outil"


def test_api_ordres_options_lancement_sortie_et_recuperation_interrompus(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    from trone.web.app import creer_app

    # Faux binaire veille-vps qui écrit quelques lignes et se termine vite
    faux_veille = tmp_path / "faux-veille-vps"
    faux_veille.write_text(
        f"#!{sys.executable}\nprint('ligne 1 veille')\nprint('ligne 2 veille')\n",
        encoding="utf-8",
    )
    faux_veille.chmod(stat.S_IRWXU)

    cfg = replace(
        env_trone["cfg"],
        binaires={**env_trone["cfg"].binaires, "veille-vps": str(faux_veille)},
    )

    # Simule un ordre 'en_cours' orphelin (verrou libre) qui doit être récupéré au démarrage
    orphelin = cfg.ordres_dossier / "veille-20261218-000001-deadbe"
    orphelin.mkdir(parents=True, exist_ok=True)
    (orphelin / "ordre.json").write_text(
        json.dumps(
            {
                "id": "veille-20261218-000001-deadbe",
                "type": "veille",
                "params": {},
                "statut": "en_cours",
                "debut": "2026-12-18T00:00:01+01:00",
                "fin": None,
                "pid": 999999,
                "code_retour": None,
                "verdict": None,
            }
        ),
        encoding="utf-8",
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)

        # L'ordre orphelin a bien été passé à 'interrompu' par le lifespan de l'app
        r_orph = client.get("/api/ordres/veille-20261218-000001-deadbe", headers=hdrs)
        assert r_orph.status_code == 200
        assert r_orph.json()["ordre"]["statut"] == "interrompu"

        # GET /api/options-ordres
        r_opt = client.get("/api/options-ordres", headers=hdrs)
        assert r_opt.status_code == 200
        opts = r_opt.json()
        assert opts["version_api"] == 1
        assert opts["types"] == ["banc", "veille", "ancrer"]
        assert opts["autorites"] == ["freetsa", "digicert"]
        assert opts["cartouches"][0]["nom"] == "tests-python"

        # Type d'ordre inconnu -> 400
        r_bad = client.post("/api/ordres", json={"type": "rm-rf", "params": {}}, headers=hdrs)
        assert r_bad.status_code == 400
        assert r_bad.json()["code"] == "ORDRE_INCONNU"

        # Lancement veille -> 201
        r_run = client.post("/api/ordres", json={"type": "veille", "params": {}}, headers=hdrs)
        assert r_run.status_code == 201
        ordre_id = r_run.json()["ordre"]["id"]

        # Attend la fin du processus détaché
        statut = "en_cours"
        for _ in range(50):
            r_o = client.get(f"/api/ordres/{ordre_id}", headers=hdrs)
            assert r_o.status_code == 200
            statut = r_o.json()["ordre"]["statut"]
            if statut != "en_cours":
                break
            time.sleep(0.05)
        assert statut == "termine"

        # GET /api/ordres
        r_liste = client.get("/api/ordres", headers=hdrs)
        assert r_liste.status_code == 200
        assert any(o["id"] == ordre_id for o in r_liste.json()["ordres"])

        # GET /api/ordres/{id}/sortie
        r_sortie = client.get(f"/api/ordres/{ordre_id}/sortie", headers=hdrs)
        assert r_sortie.status_code == 200
        assert "ligne 1 veille" in r_sortie.json()["texte"]
        assert "ligne 2 veille" in r_sortie.json()["texte"]

        # Ordre inexistant -> 404
        r_404 = client.get("/api/ordres/ordre-inconnu", headers=hdrs)
        assert r_404.status_code == 404
        assert r_404.json()["code"] == "ORDRE_INTROUVABLE"


def test_api_idees_lister_creer_et_changer_etat(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)

        r_creer = client.post("/api/idees", json={"texte": "Tester le mode hors ligne"}, headers=hdrs)
        assert r_creer.status_code == 201
        iid = r_creer.json()["idee"]["id"]
        assert r_creer.json()["idee"]["etat"] == "nouvelle"

        r_patch = client.patch(f"/api/idees/{iid}", json={"etat": "retenue"}, headers=hdrs)
        assert r_patch.status_code == 200
        assert r_patch.json()["idee"]["etat"] == "retenue"

        r_liste = client.get("/api/idees", headers=hdrs)
        assert r_liste.status_code == 200
        assert len(r_liste.json()["idees"]) == 1
        assert r_liste.json()["idees"][0]["etat"] == "retenue"

        r_404 = client.patch("/api/idees/idee-inexistante", json={"etat": "classee"}, headers=hdrs)
        assert r_404.status_code == 404
        assert r_404.json()["code"] == "IDEE_INTROUVABLE"


def test_api_classer_deja_champions(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    cfg.champions_dossier.mkdir(parents=True, exist_ok=True)
    (cfg.champions_dossier / "tests-python.toml").write_text(
        f'variante = "{depot}@{v2}"\ndefini_le = "2026-12-18T00:00:00+01:00"\n',
        encoding="utf-8",
    )
    creer_experience(
        env_trone["labo"],
        "exp-api-deja-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    creer_experience(
        env_trone["labo"],
        "exp-api-deja-2",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    creer_experience(
        env_trone["labo"],
        "exp-api-a-decider",
        champion_depot=depot,
        champion_sha=v2,
        challenger_depot=depot,
        challenger_sha=v3,
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)
        r = client.post("/api/approbations/classer-deja-champions", headers=hdrs)
        assert r.status_code == 200
        assert r.json() == {"version_api": 1, "classees": 2}

        r_app = client.get("/api/approbations", headers=hdrs)
        assert [c["id"] for c in r_app.json()["cartes"]] == ["exp-api-a-decider"]

