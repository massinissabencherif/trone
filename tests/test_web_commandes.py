"""Tests TDD web, API et sécurité pour les commandes de l'Atelier."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from starlette.testclient import TestClient

from tests.test_commandes import _cmd, installer_faux_atelier
from trone import noyau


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


def _headers_bearer(cfg: Any) -> dict[str, str]:
    jeton = (cfg.dossier_trone / "jeton").read_text(encoding="utf-8").strip()
    return {
        "Host": f"{cfg.adresse}:{cfg.port}",
        "Authorization": f"Bearer {jeton}",
    }


def test_api_commandes_cycle_complet_formulaire_et_depuis_idee(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    etat_fichier = installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("cmd-spec", "Spec initiale", "spec_proposee", revision=1),
            _cmd("cmd-livr", "Livraison prête", "livree", revision=3),
            _cmd("cmd-err", "Échec Enclume", "echec", revision=2, motif_echec="échec tests"),
            _cmd("cmd-int", "Tâche interrompue", "interrompue", revision=2),
        ],
        depots=["trone", "veille-ia"],
        details_par_id={
            "cmd-spec": {
                "demande": "Ajouter <script>alert(1)</script>",
                "spec": "# Spec\n\n<script>alert('spec')</script>\n",
            },
            "cmd-livr": {
                "passes": [
                    {
                        "numero": 1,
                        "livraison_markdown": "# Livraison\n\n<div hx-post=\"/api/ordres\">ok</div>\n",
                    }
                ]
            },
        },
    )
    idee = noyau.noter_idee(cfg, "Transformer cette idée en commande")

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        csrf = _extraire_csrf(client.get("/", headers={"Host": host}).text)
        hdrs_nav = _headers_nav(cfg, csrf)
        hdrs_get = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}
        hdrs_b = _headers_bearer(cfg)

        # GET /api/commandes (navigateur + Bearer)
        r_list = client.get("/api/commandes", headers=hdrs_get)
        assert r_list.status_code == 200
        assert r_list.json()["version_api"] == 1
        assert r_list.json()["depots"] == ["trone", "veille-ia"]
        assert len(r_list.json()["commandes"]) == 4

        r_list_b = client.get("/api/commandes", headers=hdrs_b)
        assert r_list_b.status_code == 200

        # GET /api/commandes/{id}
        r_det = client.get("/api/commandes/cmd-spec", headers=hdrs_get)
        assert r_det.status_code == 200
        assert "<script>alert('spec')</script>" in r_det.json()["commande"]["spec"]

        # POST /api/commandes (formulaire normal + voie rapide)
        r_creer = client.post(
            "/api/commandes",
            json={"depot": "trone", "titre": "Nouvelle feature", "texte": "Implémenter X", "rapide": False},
            headers=hdrs_nav,
        )
        assert r_creer.status_code == 201
        assert r_creer.json()["commande"]["etat"] == "spec_en_cours"

        r_rap = client.post(
            "/api/commandes",
            json={"depot": "veille-ia", "titre": "Petite tâche", "texte": "Fix rapide", "rapide": True},
            headers=hdrs_b,
        )
        assert r_rap.status_code == 201
        assert r_rap.json()["commande"]["voie"] == "rapide"

        # POST /api/commandes depuis une idée (via texte pré-rempli ou identifiant d'idée)
        r_idee = client.post(
            "/api/commandes",
            json={"depot": "trone", "titre": "Depuis idée", "idee": idee["id"], "rapide": False},
            headers=hdrs_nav,
        )
        assert r_idee.status_code == 201

        # Toutes les actions POST (valider-spec enchaîne lancer-fabrication : rev 1 -> 2 -> 3)
        r_val = client.post("/api/commandes/cmd-spec/valider-spec", json={"revision": 1}, headers=hdrs_nav)
        assert r_val.status_code == 200
        assert r_val.json()["commande"]["etat"] == "en_fabrication"
        assert r_val.json()["commande"]["fabrication_lancee"] is True
        assert (
            client.post(
                "/api/commandes/cmd-spec/corriger-spec",
                json={"revision": 3, "remarque": "Préciser les critères"},
                headers=hdrs_nav,
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/commandes/cmd-livr/renvoyer",
                json={"revision": 3, "remarque": "Corriger le cas limite"},
                headers=hdrs_nav,
            ).status_code
            == 200
        )
        assert client.post("/api/commandes/cmd-livr/lancer-fabrication", json={"revision": 4}, headers=hdrs_nav).status_code == 200
        assert client.post("/api/commandes/cmd-livr/accepter", json={"revision": 5}, headers=hdrs_nav).status_code == 200
        assert client.post("/api/commandes/cmd-err/reessayer", json={"revision": 2}, headers=hdrs_nav).status_code == 200
        assert client.post("/api/commandes/cmd-int/reprendre", json={"revision": 2}, headers=hdrs_nav).status_code == 200
        assert (
            client.post(
                "/api/commandes/cmd-err/abandonner",
                json={"revision": 3, "motif": "plus nécessaire"},
                headers=hdrs_nav,
            ).status_code
            == 200
        )

        # Vérifie qu'accepter a bien tourné hors du thread principal (hors boucle serveur)
        etat_final = json.loads(etat_fichier.read_text(encoding="utf-8"))
        appels_accepter = [a for a in etat_final["appels"] if a["action"] == "accepter"]
        assert len(appels_accepter) == 1
        assert appels_accepter[0]["est_thread_principal"] is False


def test_chaque_action_commande_protegee_csrf_origin_bearer_et_ident_invalide(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("cmd-1", "Sécurité", "spec_proposee", revision=1)],
        depots=["trone"],
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        origin_ok = f"http://{host}"
        csrf = _extraire_csrf(client.get("/", headers={"Host": host}).text)
        hdrs_nav = _headers_nav(cfg, csrf)
        hdrs_b = _headers_bearer(cfg)

        # GET /api/commandes et GET /api/commandes/{id} refusés sans auth (401) et avec Host étranger (403)
        for path_get in ("/api/commandes", "/api/commandes/cmd-1"):
            assert client.get(path_get, headers={"Host": host}).status_code == 401
            assert client.get(path_get, headers={"Host": "evil.example:8766"}).status_code == 403
            assert (
                client.get(path_get, headers={**hdrs_b, "Origin": origin_ok}).status_code
                == 403
            )

        # Toutes les mutations POST protégées (Origin, Sec-Fetch-Site, CSRF, Bearer+Origin, Host)
        mutations: list[tuple[str, dict[str, Any]]] = [
            ("/api/commandes", {"depot": "trone", "titre": "T", "texte": "D"}),
            ("/api/commandes/cmd-1/valider-spec", {}),
            ("/api/commandes/cmd-1/corriger-spec", {"remarque": "Fix"}),
            ("/api/commandes/cmd-1/lancer-fabrication", {}),
            ("/api/commandes/cmd-1/accepter", {}),
            ("/api/commandes/cmd-1/renvoyer", {"remarque": "Fix"}),
            ("/api/commandes/cmd-1/abandonner", {}),
            ("/api/commandes/cmd-1/reessayer", {}),
            ("/api/commandes/cmd-1/reprendre", {}),
        ]

        for url, payload in mutations:
            # 1. Sans Origin -> 403
            r1 = client.post(
                url,
                json=payload,
                headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
            )
            assert r1.status_code == 403, f"{url} devrait refuser sans Origin"

            # 2. Origin null / étranger -> 403
            for bad_origin in ("null", "https://evil.example", "http://localhost:8766"):
                r2 = client.post(
                    url,
                    json=payload,
                    headers={"Host": host, "Origin": bad_origin, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
                )
                assert r2.status_code == 403, f"{url} devrait refuser Origin={bad_origin}"

            # 3. Sans Sec-Fetch-Site ou cross-site -> 403
            r3 = client.post(
                url,
                json=payload,
                headers={"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "cross-site", "X-Trone-CSRF": csrf},
            )
            assert r3.status_code == 403, f"{url} devrait refuser cross-site"

            r3b = client.post(
                url,
                json=payload,
                headers={"Host": host, "Origin": origin_ok, "X-Trone-CSRF": csrf},
            )
            assert r3b.status_code == 403, f"{url} devrait refuser sans Sec-Fetch-Site"

            # 4. Sans CSRF ou mauvais CSRF -> 403
            r4 = client.post(
                url,
                json=payload,
                headers={"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "same-origin"},
            )
            assert r4.status_code == 403, f"{url} devrait refuser sans CSRF"

            r5 = client.post(
                url,
                json=payload,
                headers={"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": "faux"},
            )
            assert r5.status_code == 403, f"{url} devrait refuser faux CSRF"

            # 5. Bearer AVEC Origin -> 403
            r6 = client.post(url, json=payload, headers={**hdrs_b, "Origin": origin_ok})
            assert r6.status_code == 403, f"{url} devrait refuser Bearer+Origin"

            # 6. Host étranger -> 403
            r7 = client.post(url, json=payload, headers={"Host": "localhost:8766"})
            assert r7.status_code == 403, f"{url} devrait refuser Host étranger"

        # Identifiants de commande invalides -> 400 PARAMETRE_INVALIDE
        for bad_id in ("a;b", "a..b", "bad%20id"):
            r_bad_get = client.get(f"/api/commandes/{bad_id}", headers=hdrs_b)
            assert r_bad_get.status_code == 400
            assert r_bad_get.json()["code"] == "PARAMETRE_INVALIDE"

            r_bad_post = client.post(f"/api/commandes/{bad_id}/accepter", json={}, headers=hdrs_nav)
            assert r_bad_post.status_code == 400
            assert r_bad_post.json()["code"] == "PARAMETRE_INVALIDE"


def test_erreurs_atelier_transmises_en_http_avec_leur_code(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]

    # 1. Sans paquet atelier -> 503 ATELIER_INDISPONIBLE
    app_abs = creer_app(cfg)
    with TestClient(app_abs, base_url=cfg.url_base) as client:
        r_abs = client.get("/api/commandes", headers=_headers_bearer(cfg))
        assert r_abs.status_code == 503
        assert r_abs.json()["code"] == "ATELIER_INDISPONIBLE"

    # 2. Avec faux atelier renvoyant des codes d'erreur métier
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("cmd-1", "Test", "livree", revision=2)],
        depots=["trone"],
        erreurs_par_action={
            "valider_spec": {
                "code": "TRANSITION_INTERDITE",
                "message": "Impossible depuis livree",
                "details": {"etat": "livree"},
            },
            "accepter": {
                "code": "ERREUR_SIGNATURE",
                "message": "Signature Touch ID annulée",
                "details": {"namespace": "forge-atelier"},
            },
        },
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs_b = _headers_bearer(cfg)

        r_404 = client.get("/api/commandes/inconnue", headers=hdrs_b)
        assert r_404.status_code == 404
        assert r_404.json()["code"] == "COMMANDE_INTROUVABLE"

        r_trans = client.post("/api/commandes/cmd-1/valider-spec", json={}, headers=hdrs_b)
        assert r_trans.status_code == 409
        assert r_trans.json()["code"] == "TRANSITION_INTERDITE"
        assert r_trans.json()["details"] == {"etat": "livree"}

        r_sig = client.post("/api/commandes/cmd-1/accepter", json={}, headers=hdrs_b)
        assert r_sig.status_code == 403
        assert r_sig.json()["code"] == "ERREUR_SIGNATURE"

        r_dep = client.post(
            "/api/commandes",
            json={"depot": "inexistant", "titre": "T", "texte": "D"},
            headers=hdrs_b,
        )
        assert r_dep.status_code == 400
        assert r_dep.json()["code"] == "DEPOT_INCONNU"


def test_accepter_ne_bloque_pas_la_boucle_serveur(env_trone: dict[str, Any]) -> None:
    """Pendant qu'accepter attend Touch ID, le serveur continue de répondre à /api/sante."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[_cmd("cmd-lent", "Lent", "livree", revision=1)],
        delai_accepter_s=0.35,
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        hdrs_b = _headers_bearer(cfg)
        resultats: dict[str, Any] = {}

        def _appeler_accepter() -> None:
            t0 = time.perf_counter()
            resp = client.post("/api/commandes/cmd-lent/accepter", json={"revision": 1}, headers=hdrs_b)
            resultats["accepter_status"] = resp.status_code
            resultats["accepter_duree"] = time.perf_counter() - t0

        th = threading.Thread(target=_appeler_accepter)
        th.start()
        time.sleep(0.05)

        t_sante = time.perf_counter()
        r_sante = client.get("/api/sante", headers={"Host": host})
        duree_sante = time.perf_counter() - t_sante

        th.join(timeout=5.0)
        assert r_sante.status_code == 200
        assert resultats.get("accepter_status") == 200
        assert resultats.get("accepter_duree", 0.0) >= 0.30
        assert duree_sante < 0.25


def test_ui_accepter_geste_fort_touch_id_75s_formulaires_et_securite_html(
    env_trone: dict[str, Any],
) -> None:
    """Vérifie côté client : Accepter impossible sans maintien 350 ms, Touch ID 75 s, formulaires et zéro XSS/inline."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("cmd-livr", 'Livraison <script>alert("x")</script>', "livree", revision=2),
            _cmd("cmd-spec", "Spec à valider", "spec_proposee", revision=1),
        ],
        depots=["trone", "veille-ia"],
    )
    noyau.noter_idee(cfg, "Idée à transformer")

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        html = page.text

        # Échappement XSS serveur sur le titre de la commande dans la phrase
        assert '<script>alert("x")</script>' not in html
        assert "&lt;script&gt;alert(" in html
        assert not re.search(r"\sstyle\s*=", html, flags=re.I)
        assert "http://" not in html and "https://" not in html

        csrf = _extraire_csrf(html)
        r_vue = client.get(
            "/api/vue",
            headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
        )
        assert r_vue.status_code == 200
        vue_data = r_vue.json()

        # Accepter marqué fort=True dans la vue
        items_at = {it.get("id"): it for it in vue_data["stations"]["atelier"]["items"] if it.get("id")}
        geste_accepter = items_at["cmd-livr"]["geste"]
        assert geste_accepter["action"] == "accepter"
        assert geste_accepter["fort"] is True

        # Vérifications sur app.js et style.css
        js = client.get("/static/app.js", headers={"Host": host}).text
        css = client.get("/static/style.css", headers={"Host": host}).text

        # Accepter impossible sans maintien 350 ms : passe par gesteBouton(fort=true), clic simple bloqué, Touch ID 75 s
        assert "e.preventDefault();" in js
        assert "350" in js
        assert "forge-atelier" in js
        assert "75 s" in js
        assert 'geste.action === "accepter"' in js
        assert "touchId: true" in js
        assert "TOUCH_ID_MSG_ATELIER" in js

        # Formulaires : Passer une commande (palette + lentille), Transformer en commande, Corriger la spec, Renvoyer
        assert "construireFormulaireCommande" in js
        assert "Passer une commande" in js
        assert "Petite tâche (voie rapide)" in js
        assert 'geste.action === "transformer_idee"' in js
        assert "construireFormulaireRemarque" in js
        assert "formaterSpecCommande" in js
        assert "formaterLivraisonCommande" in js

        # Zéro HTML brut injecté, zéro style en ligne, zéro ressource externe
        assert "innerHTML" not in js
        assert "outerHTML" not in js
        assert "insertAdjacentHTML" not in js
        assert not re.search(r"\.style\b", js)
        assert "style:" not in js
        assert "http://" not in css and "https://" not in css


def test_web_valider_spec_enchaine_lancer_fabrication_sans_bloquer_et_echec_en_attente(
    env_trone: dict[str, Any],
) -> None:
    """Point 2 (web) : POST valider-spec enchaîne lancer_fabrication hors boucle et gère l'échec -> en_attente visible."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    etat_fichier = installer_faux_atelier(
        cfg.atelier,
        commandes_initiales=[
            _cmd("cmd-v1", "Livraison rapide", "spec_proposee", revision=1),
            _cmd("cmd-v2", "Quota bloqué", "spec_proposee", revision=1),
        ],
        delai_fabrication_s=0.25,
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        host = f"{cfg.adresse}:{cfg.port}"
        hdrs_b = _headers_bearer(cfg)
        resultats: dict[str, Any] = {}

        def _valider() -> None:
            resp = client.post("/api/commandes/cmd-v1/valider-spec", json={"revision": 1}, headers=hdrs_b)
            resultats["status"] = resp.status_code
            resultats["json"] = resp.json()

        th = threading.Thread(target=_valider)
        th.start()
        time.sleep(0.05)

        t0 = time.perf_counter()
        r_sante = client.get("/api/sante", headers={"Host": host})
        duree_sante = time.perf_counter() - t0
        th.join(timeout=5.0)

        assert r_sante.status_code == 200
        assert duree_sante < 0.20
        assert resultats["status"] == 200
        assert resultats["json"]["commande"]["etat"] == "en_fabrication"
        assert resultats["json"]["commande"]["fabrication_lancee"] is True

        # Simule un échec de lancer_fabrication sur cmd-v2 -> reste en_attente visible sur /api/vue
        data = json.loads(etat_fichier.read_text(encoding="utf-8"))
        data["delai_fabrication_s"] = 0.0
        data["erreurs"]["lancer_fabrication"] = {
            "code": "ERREUR_QUOTAS",
            "message": "Quotas dépassés",
        }
        etat_fichier.write_text(json.dumps(data), encoding="utf-8")

        r_val2 = client.post("/api/commandes/cmd-v2/valider-spec", json={"revision": 1}, headers=hdrs_b)
        assert r_val2.status_code == 200
        assert r_val2.json()["commande"]["etat"] == "en_attente"
        assert r_val2.json()["commande"]["fabrication_lancee"] is False

        r_vue = client.get("/api/vue", headers=hdrs_b)
        assert r_vue.status_code == 200
        vue_data = r_vue.json()
        assert vue_data["stations"]["atelier"]["etat"] == "attend"
        phrase = vue_data["arbitre"]["segments"][0]["texte"] + vue_data["arbitre"]["segments"][0]["suite"]
        assert "Quota bloqué" in phrase
        assert "relance la fabrication" in phrase
        assert "Rien ne t'attend." not in phrase
