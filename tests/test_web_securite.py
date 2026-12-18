"""Tests TDD de sécurité (section 7) pour l'application web du Trône."""

from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from tests.conftest import creer_experience

HTMX_SHA256_ATTENDU = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"


def _installer_faux_hub_mcp_xss(dossier_hub_mcp: Path) -> None:
    pkg = dossier_hub_mcp / "src" / "hub_mcp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "tableau.py").write_text(
        '''
def donnees_tableau(cfg, maintenant=None):
    return {
        "mis_a_jour": "2026-12-18T03:00:00+01:00",
        "attentes": [{"quoi": "Vérifier <script>alert('att')</script>"}],
        "livre": {"jour_eur": "0,00 €", "mois_eur": "0,00 €", "plafond_eur": "10,00 €", "pourcentage": 0, "refus_mois": 0, "coupe": False},
        "projets": [{"nom": "Forge", "etapes_faites": 6, "etapes_total": 13, "prochaine": "Trône v0", "bloque": 0}],
        "veille": {
            "trouvailles_jour": 2,
            "items": [
                {"titre": "<script>alert('xss')</script> Article dangereux", "source": "flux"},
                {"titre": "<div hx-post=\\"/api/ordres\\" hx-trigger=\\"load\\">Piège</div>", "source": "flux"},
            ],
        },
        "delegations": [],
    }
''',
        encoding="utf-8",
    )


def _extraire_csrf(html: str) -> str:
    m = re.search(r'<meta\s+name="trone-csrf"\s+content="([^"]+)"', html)
    assert m is not None, "Jeton CSRF introuvable dans le HTML de /"
    return m.group(1)


def _headers_nav(cfg: Any, csrf: str) -> dict[str, str]:
    host = f"{cfg.adresse}:{cfg.port}"
    return {
        "Host": host,
        "Origin": f"http://{host}",
        "Sec-Fetch-Site": "same-origin",
        "X-Trone-CSRF": csrf,
    }


def test_host_etranger_refuse_sur_toutes_les_routes(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        for bad_host in (
            "localhost:8766",
            "evil.example:8766",
            "127.0.0.1:9999",
            "127.0.0.1",
            "attacker.local",
        ):
            for path in ("/", "/api/sante", "/api/etat", "/static/style.css", "/manifest.webmanifest"):
                resp = client.get(path, headers={"Host": bad_host})
                assert resp.status_code == 403, f"{path} avec Host={bad_host} devrait être 403"
                assert resp.json()["code"] == "HOST_REFUSE"

            resp_post = client.post(
                "/api/idees",
                json={"texte": "test"},
                headers={"Host": bad_host, "Origin": f"http://{bad_host}", "Sec-Fetch-Site": "same-origin"},
            )
            assert resp_post.status_code == 403


def test_en_tetes_securite_et_absence_cors(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        for path in ("/", "/api/sante", "/static/style.css"):
            resp = client.get(path, headers={"Host": host})
            assert resp.status_code == 200
            csp = resp.headers.get("content-security-policy", "")
            for directive in (
                "default-src 'self'",
                "script-src 'self'",
                "object-src 'none'",
                "base-uri 'none'",
                "frame-ancestors 'none'",
                "form-action 'self'",
            ):
                assert directive in csp, f"Directive manquante {directive!r} sur {path}"
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("referrer-policy") == "no-referrer"
            for h in resp.headers:
                assert not h.lower().startswith("access-control-"), f"CORS interdit : {h}"

        # Requête pré-vol OPTIONS : aucun CORS non plus
        opt = client.options(
            "/api/idees",
            headers={"Host": host, "Origin": "https://evil.example"},
        )
        for h in opt.headers:
            assert not h.lower().startswith("access-control-")


def test_mutations_navigateur_exigent_origin_sec_fetch_site_et_csrf(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    origin_ok = f"http://{host}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        csrf = _extraire_csrf(page.text)

        # 1. Sans Origin -> refusé
        r = client.post(
            "/api/idees",
            json={"texte": "sans origin"},
            headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
        )
        assert r.status_code == 403

        # 2. Origin: null -> refusé
        r = client.post(
            "/api/idees",
            json={"texte": "origin null"},
            headers={"Host": host, "Origin": "null", "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
        )
        assert r.status_code == 403

        # 3. Autre Origin -> refusé
        for bad_origin in ("https://evil.example", "http://localhost:8766", "http://127.0.0.1:9999"):
            r = client.post(
                "/api/idees",
                json={"texte": "autre origin"},
                headers={"Host": host, "Origin": bad_origin, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
            )
            assert r.status_code == 403

        # 4. Sans Sec-Fetch-Site ou cross-site -> refusé
        for bad_sfs in (None, "cross-site", "same-site", "none"):
            hdrs = {"Host": host, "Origin": origin_ok, "X-Trone-CSRF": csrf}
            if bad_sfs is not None:
                hdrs["Sec-Fetch-Site"] = bad_sfs
            r = client.post("/api/idees", json={"texte": "bad sfs"}, headers=hdrs)
            assert r.status_code == 403

        # 5. Sans jeton CSRF -> refusé
        r = client.post(
            "/api/idees",
            json={"texte": "sans csrf"},
            headers={"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "same-origin"},
        )
        assert r.status_code == 403

        # 6. Mauvais jeton CSRF -> refusé
        r = client.post(
            "/api/idees",
            json={"texte": "mauvais csrf"},
            headers={"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": "faux-jeton"},
        )
        assert r.status_code == 403

        # 7. Tous les en-têtes corrects -> accepté !
        r_ok = client.post(
            "/api/idees",
            json={"texte": "Idée légitime du navigateur"},
            headers=_headers_nav(cfg, csrf),
        )
        assert r_ok.status_code == 201
        assert r_ok.json()["idee"]["texte"] == "Idée légitime du navigateur"

        # 8. Même exigence sur une mutation HTML htmx (/actions/idees)
        r_html_ko = client.post(
            "/actions/idees",
            data={"texte": "sans csrf"},
            headers={"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "same-origin"},
        )
        assert r_html_ko.status_code == 403

        r_html_ok = client.post(
            "/actions/idees",
            data={"texte": "Idée via htmx"},
            headers=_headers_nav(cfg, csrf),
        )
        assert r_html_ok.status_code == 200
        assert "Idée via htmx" in r_html_ok.text

        # 9. GET /api/etat depuis le navigateur (same-origin + CSRF) accepté, sans cookie
        r_api_nav = client.get(
            "/api/etat",
            headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
        )
        assert r_api_nav.status_code == 200
        assert r_api_nav.json()["version_api"] == 1
        assert "set-cookie" not in {k.lower() for k in r_api_nav.headers}


def test_jeton_bearer_fichier_0600_accepte_sans_origin_et_refuse_avec_origin(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    jeton_path = cfg.dossier_trone / "jeton"
    assert not jeton_path.exists()

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        # Créé au démarrage en mode 0600
        assert jeton_path.is_file()
        mode = stat.S_IMODE(jeton_path.stat().st_mode)
        assert mode == 0o600
        jeton = jeton_path.read_text(encoding="utf-8").strip()
        assert len(jeton) >= 32

        # /api/sante accessible sans authentification
        sante = client.get("/api/sante", headers={"Host": host})
        assert sante.status_code == 200
        assert sante.json()["ok"] is True

        # /api/etat sans authentification -> 401
        etat_no_auth = client.get("/api/etat", headers={"Host": host})
        assert etat_no_auth.status_code == 401

        # Bearer invalide -> 401
        etat_bad = client.get(
            "/api/etat",
            headers={"Host": host, "Authorization": "Bearer mauvais-jeton"},
        )
        assert etat_bad.status_code == 401

        # Bearer valide SANS Origin -> accepté (GET et POST)
        etat_ok = client.get(
            "/api/etat",
            headers={"Host": host, "Authorization": f"Bearer {jeton}"},
        )
        assert etat_ok.status_code == 200
        assert etat_ok.json()["version_api"] == 1

        post_ok = client.post(
            "/api/idees",
            json={"texte": "Idée depuis client natif"},
            headers={"Host": host, "Authorization": f"Bearer {jeton}"},
        )
        assert post_ok.status_code == 201

        # Bearer valide AVEC Origin (même exact ou null) -> REFUSÉ (403)
        for origin in (f"http://{host}", "null", "https://evil.example"):
            r_get = client.get(
                "/api/etat",
                headers={"Host": host, "Authorization": f"Bearer {jeton}", "Origin": origin},
            )
            assert r_get.status_code == 403
            r_post = client.post(
                "/api/idees",
                json={"texte": "bloqué"},
                headers={"Host": host, "Authorization": f"Bearer {jeton}", "Origin": origin},
            )
            assert r_post.status_code == 403


def test_echappement_xss_et_hx_post_sur_veille_et_rapport(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    _installer_faux_hub_mcp_xss(cfg.hub_mcp)
    creer_experience(
        env_trone["labo"],
        "exp-xss-1",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
        rapport_texte='# Rapport\n\n<script>alert("rapport")</script>\n<button hx-post="/api/ordres">boom</button>\n',
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        html = page.text

        # Le titre de veille avec <script> et hx-post est affiché ÉCHAPPÉ
        assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in html
        assert "<script>alert(" not in html
        assert 'hx-post="/api/ordres"' not in html
        assert "&lt;div hx-post=" in html

        # Aucun script en ligne dans la page
        scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        for contenu in scripts:
            assert contenu.strip() == "", f"Script en ligne interdit détecté : {contenu!r}"

        # Configuration htmx sécurisée présente
        assert '"allowEval":false' in html or '"allowEval": false' in html
        assert '"selfRequestsOnly":true' in html or '"selfRequestsOnly": true' in html

        # Rapport affiché en texte brut échappé dans un <pre>
        csrf = _extraire_csrf(html)
        rep = client.get(
            "/fragments/experiences/exp-xss-1/rapport",
            headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
        )
        assert rep.status_code == 200
        assert "<pre" in rep.text
        assert "&lt;script&gt;alert(" in rep.text
        assert "<script>alert(" not in rep.text
        assert 'hx-post="/api/ordres"' not in rep.text
        assert "&lt;button hx-post=" in rep.text


def test_aucun_filtre_safe_dans_les_gabarits_et_empreinte_htmx() -> None:
    racine_web = Path(__file__).resolve().parents[1] / "src" / "trone" / "web"

    # Vérification empreinte SHA-256 exacte de htmx.min.js
    htmx_path = racine_web / "static" / "htmx.min.js"
    assert htmx_path.is_file(), "static/htmx.min.js manquant"
    digest = hashlib.sha256(htmx_path.read_bytes()).hexdigest()
    assert digest == HTMX_SHA256_ATTENDU

    # Aucun |safe dans les gabarits Jinja2
    templates_dir = racine_web / "templates"
    fichiers = list(templates_dir.rglob("*.html"))
    assert fichiers, "Aucun gabarit Jinja2 trouvé"
    for fichier in fichiers:
        contenu = fichier.read_text(encoding="utf-8")
        assert not re.search(r"\|\s*safe\b", contenu), f"Filtre |safe interdit dans {fichier.name}"
