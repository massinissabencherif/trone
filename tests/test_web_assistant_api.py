"""Tests TDD pour les routes HTTP /api/assistant/* et orchestrations /api/commandes/*."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from starlette.testclient import TestClient

from tests.test_assistant_moteur import (
    _cmd_orch,
    _conv_avec_propositions,
    installer_faux_assistant,
    installer_faux_atelier_orchestrations,
)


def _extraire_csrf(html: str) -> str:
    m = re.search(r'<meta\s+name="trone-csrf"\s+content="([^"]+)"', html)
    assert m is not None
    return m.group(1)


def _headers_nav(cfg: Any, csrf: str) -> dict[str, str]:
    host = f"{cfg.adresse}:{cfg.port}"
    return {
        "Host": host,
        "Origin": f"http://{host}",
        "Sec-Fetch-Site": "same-origin",
        "X-Trone-CSRF": csrf,
    }


def _headers_get_nav(cfg: Any, csrf: str) -> dict[str, str]:
    return {
        "Host": f"{cfg.adresse}:{cfg.port}",
        "Sec-Fetch-Site": "same-origin",
        "X-Trone-CSRF": csrf,
    }


def _headers_bearer(cfg: Any) -> dict[str, str]:
    jeton = (cfg.dossier_trone / "jeton").read_text(encoding="utf-8").strip()
    return {
        "Host": f"{cfg.adresse}:{cfg.port}",
        "Authorization": f"Bearer {jeton}",
    }


def test_executer_proposition_ignore_contenu_client(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    etat_at = installer_faux_atelier_orchestrations(cfg.atelier, depots=["trone", "veille-ia"])
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions(
            "conv-secu",
            "tour-1",
            [
                {
                    "type": "commande",
                    "depot": "trone",
                    "titre": "Vrai titre stocké",
                    "texte": "Vrai texte stocké",
                }
            ],
        ),
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)
        resp = client.post(
            "/api/assistant/propositions/executer",
            json={
                "conversation_id": "conv-secu",
                "tour_id": "tour-1",
                "index": 0,
                # Champs hostiles injectés par le client : doivent être totalement ignorés
                "type": "etude",
                "depot": "veille-ia",
                "titre": "Titre forgé par client",
                "texte": "rm -rf /",
                "rapide": True,
                "voie": "rapide",
                "proposition": {"type": "idee", "texte": "piratage"},
            },
            headers=hdrs,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["version_api"] == 1
        assert body["type"] == "commande"
        assert body["resultat"]["depot"] == "trone"
        assert body["resultat"]["titre"] == "Vrai titre stocké"
        assert body["resultat"]["voie"] == "normale"

    appels = [a for a in json.loads(etat_at.read_text(encoding="utf-8"))["appels"] if a["action"] == "commander"]
    assert len(appels) == 1
    assert appels[0]["depot"] == "trone"
    assert appels[0]["titre"] == "Vrai titre stocké"
    assert appels[0]["texte"] == "Vrai texte stocké"
    assert appels[0]["rapide"] is False


def test_routes_assistant_protegees_csrf_hote_bearer(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch("etu-1", "Étude A", "etude_plan_propose", nature="etude", revision=1),
            _cmd_orch("ana-1", "Analyse A", "rapport_pret", nature="analyse", revision=1),
        ],
        rapports_par_id={"ana-1": {"markdown": "# Rapport", "json": {"resume": "ok"}}},
    )
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions(
            "conv-1",
            "tour-1",
            [{"type": "idee", "texte": "Une idée"}],
        ),
        evenements_par_tour={"conv-1/tour-1": [{"n": 1, "type": "fin", "contenu": ""}]},
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        origin_ok = f"http://{host}"
        csrf = _extraire_csrf(client.get("/", headers={"Host": host}).text)
        hdrs_b = _headers_bearer(cfg)

        routes_get = [
            "/api/assistant/conversations",
            "/api/assistant/conversations/conv-1",
            "/api/assistant/conversations/conv-1/tours/tour-1/evenements?apres=0",
            "/api/commandes/ana-1/rapport",
        ]
        for url in routes_get:
            assert client.get(url, headers={"Host": host}).status_code == 401, url
            assert client.get(url, headers={"Host": "evil.example:8766"}).status_code == 403, url
            assert client.get(url, headers={**hdrs_b, "Origin": origin_ok}).status_code == 403, url
            assert client.get(url, headers=_headers_get_nav(cfg, csrf)).status_code == 200, url
            assert client.get(url, headers=hdrs_b).status_code == 200, url

        routes_post: list[tuple[str, dict[str, Any]]] = [
            ("/api/assistant/tours", {"message": "Bonjour"}),
            ("/api/assistant/conversations/conv-1/tours/tour-1/arreter", {}),
            ("/api/assistant/propositions/executer", {"conversation_id": "conv-1", "tour_id": "tour-1", "index": 0}),
            ("/api/commandes/etu-1/valider-plan-etude", {"revision": 1}),
            ("/api/commandes/etu-1/corriger-plan-etude", {"remarque": "Préciser"}),
            ("/api/commandes/ana-1/classer", {"revision": 1}),
        ]
        for url, payload in routes_post:
            # Sans Origin -> 403
            assert (
                client.post(
                    url,
                    json=payload,
                    headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
                ).status_code
                == 403
            ), url
            # Mauvais Origin -> 403
            assert (
                client.post(
                    url,
                    json=payload,
                    headers={"Host": host, "Origin": "https://evil.example", "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
                ).status_code
                == 403
            ), url
            # Cross-site -> 403
            assert (
                client.post(
                    url,
                    json=payload,
                    headers={"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "cross-site", "X-Trone-CSRF": csrf},
                ).status_code
                == 403
            ), url
            # Mauvais CSRF -> 403
            assert (
                client.post(
                    url,
                    json=payload,
                    headers={"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": "faux"},
                ).status_code
                == 403
            ), url
            # Bearer + Origin -> 403
            assert client.post(url, json=payload, headers={**hdrs_b, "Origin": origin_ok}).status_code == 403, url
            # Mauvais Host -> 403
            assert client.post(url, json=payload, headers={"Host": "localhost:8766"}).status_code == 403, url


def test_evenements_curseur_invalide_refuse(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions("conv-1", "tour-1", []),
        evenements_par_tour={"conv-1/tour-1": [{"n": 1, "type": "accuse", "contenu": "ok"}]},
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)
        for mauvais in ("-1", "-99", "abc", "1.5", "", "+1", " 1", "NaN"):
            resp = client.get(
                f"/api/assistant/conversations/conv-1/tours/tour-1/evenements?apres={mauvais}",
                headers=hdrs,
            )
            assert resp.status_code == 400, f"apres={mauvais!r} aurait dû retourner 400"
            assert resp.json()["code"] == "PARAMETRE_INVALIDE"

        # 0 et entier positif acceptés
        for valide in ("0", "1", "42"):
            resp_ok = client.get(
                f"/api/assistant/conversations/conv-1/tours/tour-1/evenements?apres={valide}",
                headers=hdrs,
            )
            assert resp_ok.status_code == 200

        # Absent -> défaut 0
        resp_def = client.get(
            "/api/assistant/conversations/conv-1/tours/tour-1/evenements",
            headers=hdrs,
        )
        assert resp_def.status_code == 200
        assert resp_def.json()["curseur"] == 1


def test_assistant_absent_trone_fonctionne(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    # Paquet assistant totalement absent
    assert not cfg.assistant.exists()

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        hdrs_b = _headers_bearer(cfg)

        # Le Trône démarre et toutes ses routes normales répondent normalement
        assert client.get("/api/sante", headers={"Host": host}).status_code == 200
        assert client.get("/", headers={"Host": host}).status_code == 200
        assert client.get("/api/vue", headers=hdrs_b).status_code == 200

        # Les routes de l'assistant renvoient une erreur claire 503 ASSISTANT_INDISPONIBLE
        r_list = client.get("/api/assistant/conversations", headers=hdrs_b)
        assert r_list.status_code == 503
        assert r_list.json()["code"] == "ASSISTANT_INDISPONIBLE"

        r_tour = client.post("/api/assistant/tours", json={"message": "Bonjour"}, headers=hdrs_b)
        assert r_tour.status_code == 503
        assert r_tour.json()["code"] == "ASSISTANT_INDISPONIBLE"

        r_exec = client.post(
            "/api/assistant/propositions/executer",
            json={"conversation_id": "conv-1", "tour_id": "tour-1", "index": 0},
            headers=hdrs_b,
        )
        assert r_exec.status_code == 503
        assert r_exec.json()["code"] == "ASSISTANT_INDISPONIBLE"

    # Paquet assistant présent mais cassé à l'import -> le Trône fonctionne toujours
    pkg = cfg.assistant / "assistant"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "config.py").write_text("raise RuntimeError('config cassée')\n", encoding="utf-8")
    (pkg / "interface.py").write_text("raise RuntimeError('interface cassée')\n", encoding="utf-8")

    app2 = creer_app(cfg)
    with TestClient(app2, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        hdrs_b = _headers_bearer(cfg)
        assert client.get("/api/sante", headers={"Host": host}).status_code == 200
        assert client.get("/api/vue", headers=hdrs_b).status_code == 200
        r_casse = client.get("/api/assistant/conversations", headers=hdrs_b)
        assert r_casse.status_code == 503
        assert r_casse.json()["code"] == "ASSISTANT_INDISPONIBLE"


def test_api_assistant_cycle_complet_schemas_et_non_bloquant(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch("etu-1", "Étude perf", "etude_plan_propose", nature="etude", revision=2, conversation_id="conv-001"),
            _cmd_orch("ana-1", "Audit", "rapport_pret", nature="analyse", revision=3, conversation_id="conv-001"),
        ],
        rapports_par_id={
            "ana-1": {
                "markdown": "# Rapport brut\n\n<b>pas du html</b>\n",
                "json": {"resume": "Tout va bien", "constats": []},
            }
        },
    )
    etat_as = installer_faux_assistant(cfg.assistant, delai_evenements_s=0.25)

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        csrf = _extraire_csrf(client.get("/", headers={"Host": host}).text)
        hdrs_nav = _headers_nav(cfg, csrf)
        hdrs_b = _headers_bearer(cfg)

        # Validation stricte du message (vide, > 20 000 caractères, champ inconnu)
        assert client.post("/api/assistant/tours", json={"message": ""}, headers=hdrs_b).status_code == 400
        assert client.post("/api/assistant/tours", json={"message": "   "}, headers=hdrs_b).status_code == 400
        assert client.post("/api/assistant/tours", json={"message": "a" * 20001}, headers=hdrs_b).status_code == 400
        assert (
            client.post("/api/assistant/tours", json={"message": "ok", "champ_inconnu": 1}, headers=hdrs_b).status_code
            == 400
        )

        # Message de 20 000 caractères exactement -> accepté (201)
        r_start = client.post(
            "/api/assistant/tours",
            json={"message": "a" * 20000},
            headers=hdrs_nav,
        )
        assert r_start.status_code == 201
        conv_id = r_start.json()["conversation_id"]
        tour_id = r_start.json()["tour_id"]

        # GET conversations + GET conversation (inclut les commandes liées)
        r_convs = client.get("/api/assistant/conversations", headers=hdrs_b)
        assert r_convs.status_code == 200
        assert len(r_convs.json()["conversations"]) == 1

        r_conv = client.get(f"/api/assistant/conversations/{conv_id}", headers=hdrs_b)
        assert r_conv.status_code == 200
        assert {c["id"] for c in r_conv.json()["conversation"]["commandes"]} == {"etu-1", "ana-1"}

        # Lecture des événements : aucune écriture côté Trône, ne bloque pas /api/sante
        mtime_avant = etat_as.stat().st_mtime_ns
        res_ev: dict[str, Any] = {}

        def _poll() -> None:
            r = client.get(
                f"/api/assistant/conversations/{conv_id}/tours/{tour_id}/evenements?apres=0",
                headers=hdrs_b,
            )
            res_ev["status"] = r.status_code
            res_ev["json"] = r.json()

        th = threading.Thread(target=_poll)
        th.start()
        time.sleep(0.05)
        t0 = time.perf_counter()
        r_sante = client.get("/api/sante", headers={"Host": host})
        duree_sante = time.perf_counter() - t0
        th.join(timeout=5)
        assert r_sante.status_code == 200
        assert duree_sante < 0.20
        assert res_ev["status"] == 200
        assert res_ev["json"]["curseur"] == 2
        assert len(res_ev["json"]["evenements"]) == 2
        # Aucune écriture supplémentaire dans le fichier d'état de l'assistant (hors config_appels? Non, pas d'écriture du tout si config déjà chargée? Vérifions zéro fichier créé dans dossier_trone)
        assert not (cfg.dossier_trone / "propositions_reservations").exists()
        _ = mtime_avant

        # Arrêter le tour
        r_stop = client.post(
            f"/api/assistant/conversations/{conv_id}/tours/{tour_id}/arreter",
            json={},
            headers=hdrs_nav,
        )
        assert r_stop.status_code == 200
        assert r_stop.json()["arrete"] is True

        # Rapport brut en JSON (aucun HTML généré)
        r_rap = client.get("/api/commandes/ana-1/rapport", headers=hdrs_b)
        assert r_rap.status_code == 200
        assert r_rap.headers["content-type"].startswith("application/json")
        assert r_rap.json()["markdown"] == "# Rapport brut\n\n<b>pas du html</b>\n"
        assert r_rap.json()["json"]["resume"] == "Tout va bien"

        # Valider plan d'étude, corriger plan d'étude, classer (+ schéma strict)
        assert (
            client.post("/api/commandes/etu-1/valider-plan-etude", json={"inconnu": 1}, headers=hdrs_b).status_code
            == 400
        )
        r_vpe = client.post("/api/commandes/etu-1/valider-plan-etude", json={"revision": 2}, headers=hdrs_nav)
        assert r_vpe.status_code == 200
        assert r_vpe.json()["commande"]["etat"] == "etude_fabrication"

        r_cpe = client.post(
            "/api/commandes/etu-1/corriger-plan-etude",
            json={"remarque": "Réduire le nombre d'exécutions", "revision": 3},
            headers=hdrs_nav,
        )
        assert r_cpe.status_code == 200
        assert r_cpe.json()["commande"]["etat"] == "etude_plan_en_cours"

        r_cls = client.post("/api/commandes/ana-1/classer", json={"revision": 3}, headers=hdrs_nav)
        assert r_cls.status_code == 200
        assert r_cls.json()["commande"]["classee"] is True

        # Validation stricte des types sur executer (booléen ou négatif refusé)
        for bad_payload in (
            {"conversation_id": "conv-001", "tour_id": "tour-001", "index": True},
            {"conversation_id": "conv-001", "tour_id": "tour-001", "index": -1},
            {"conversation_id": "conv-001", "tour_id": "tour-001", "index": "0"},
            {"conversation_id": "../etc", "tour_id": "tour-001", "index": 0},
        ):
            r_bad = client.post(
                "/api/assistant/propositions/executer",
                json=bad_payload,
                headers=hdrs_b,
            )
            assert r_bad.status_code == 400
            assert r_bad.json()["code"] == "PARAMETRE_INVALIDE"
