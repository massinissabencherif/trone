"""Tests TDD de sécurité (section 7) pour l'application web du Trône."""

from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.testclient import TestClient

from tests.conftest import creer_experience
from trone.noyau.erreurs import ErreurTrone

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

        # Le titre de veille avec <script> et hx-post est affiché ÉCHAPPÉ dans le fragment avancement
        csrf = _extraire_csrf(html)
        hdrs_frag = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}
        av_frag = client.get("/fragments/avancement", headers=hdrs_frag)
        assert av_frag.status_code == 200
        assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in av_frag.text
        assert "<script>alert(" not in av_frag.text
        assert 'hx-post="/api/ordres"' not in av_frag.text
        assert "&lt;div hx-post=" in av_frag.text

        # Aucun script ni style en ligne dans la page d'accueil
        assert "<script>alert(" not in html
        assert 'hx-post="/api/ordres"' not in html
        scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        for contenu in scripts:
            assert contenu.strip() == "", f"Script en ligne interdit détecté : {contenu!r}"
        assert "<style" not in html.lower()
        assert not re.search(r'\sstyle\s*=', html, flags=re.I)

        # Le JS client n'injecte jamais de HTML brut (ni innerHTML ni insertAdjacentHTML)
        r_js = client.get("/static/app.js", headers={"Host": host})
        assert r_js.status_code == 200
        for interdit in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert interdit not in r_js.text, f"{interdit} interdit dans app.js"

        # Configuration htmx sécurisée présente
        assert '"allowEval":false' in html or '"allowEval": false' in html
        assert '"selfRequestsOnly":true' in html or '"selfRequestsOnly": true' in html

        # Rapport affiché en texte brut échappé dans un <pre>
        rep = client.get("/fragments/experiences/exp-xss-1/rapport", headers=hdrs_frag)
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


def test_adresse_non_locale_0_0_0_0_refusee_cli_uvicorn_et_app(
    env_trone: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trone import __main__ as cli
    from trone.web.app import _charger_config_effective, creer_app

    cfg = env_trone["cfg"]

    # 1. Fichier config.toml avec 0.0.0.0 -> `trone start` échoue sans lancer uvicorn
    bad_toml = tmp_path / "bad-0000.toml"
    bad_toml.write_text('[serveur]\nadresse = "0.0.0.0"\nport = 8766\n', encoding="utf-8")
    lance = False

    def _faux_demarrer(*_args: Any, **_kwargs: Any) -> int:
        nonlocal lance
        lance = True
        return 0

    with monkeypatch.context() as mp:
        mp.setattr(cli, "demarrer_serveur", _faux_demarrer)
        rc = cli.main(["--config", str(bad_toml), "start"])
        assert rc == 1
        assert lance is False

    # 2. Variable d'environnement TRONE_ADRESSE=0.0.0.0 -> refusée par l'app web
    ok_toml = tmp_path / "ok.toml"
    ok_toml.write_text('[serveur]\nadresse = "127.0.0.1"\nport = 8766\n', encoding="utf-8")
    monkeypatch.setenv("TRONE_CONFIG", str(ok_toml))
    monkeypatch.setenv("TRONE_ADRESSE", "0.0.0.0")
    with pytest.raises(ErreurTrone) as exc_env:
        _charger_config_effective()
    assert exc_env.value.code == "CONFIG_INVALIDE"
    monkeypatch.delenv("TRONE_ADRESSE", raising=False)

    # 3. Même avec un objet config forgé (adresse=0.0.0.0), _env_serveur, demarrer_serveur et creer_app refusent
    faux_cfg = SimpleNamespace(
        adresse="0.0.0.0",
        port=cfg.port,
        dossier_trone=cfg.dossier_trone,
        serveur_pid_chemin=cfg.serveur_pid_chemin,
        url_base=f"http://0.0.0.0:{cfg.port}",
    )
    with pytest.raises(ErreurTrone) as exc_env_srv:
        cli._env_serveur(faux_cfg)  # type: ignore[arg-type]
    assert exc_env_srv.value.code == "CONFIG_INVALIDE"

    with pytest.raises(ErreurTrone) as exc_start:
        cli.demarrer_serveur(faux_cfg, ouvrir_url=None)  # type: ignore[arg-type]
    assert exc_start.value.code == "CONFIG_INVALIDE"

    with pytest.raises(ErreurTrone) as exc_app:
        creer_app(faux_cfg)  # type: ignore[arg-type]
    assert exc_app.value.code == "CONFIG_INVALIDE"

    # 4. Vérifie que le chemin `demarrer_serveur` passe bien 127.0.0.1 à uvicorn et TRONE_ADRESSE
    capture: dict[str, Any] = {}

    class _FauxProc:
        pid = 424242

        def poll(self) -> int | None:
            return None

        def terminate(self) -> None:
            pass

        def wait(self, timeout: float = 0) -> int:
            return 0

    def _faux_popen(cmd: list[str], **kwargs: Any) -> _FauxProc:
        capture["cmd"] = list(cmd)
        capture["env"] = dict(kwargs.get("env") or {})
        return _FauxProc()

    monkeypatch.setattr(cli, "statut_serveur", lambda _c: {"en_marche": False, "pid": None, "sante": False, "url": cfg.url_base})
    monkeypatch.setattr(cli, "_port_occupe", lambda _a, _p: False)
    monkeypatch.setattr(cli.subprocess, "Popen", _faux_popen)
    monkeypatch.setattr(cli, "_verifier_sante", lambda _c, **_kw: True)
    rc_ok = cli.demarrer_serveur(cfg, ouvrir_url=None, delai_demarrage=1.0)
    assert rc_ok == 0
    idx_host = capture["cmd"].index("--host")
    assert capture["cmd"][idx_host + 1] == "127.0.0.1"
    assert capture["env"]["TRONE_ADRESSE"] == "127.0.0.1"

    # 5. Une requête HTTP avec Host: 0.0.0.0:<port> est refusée par l'app
    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        r = client.get("/", headers={"Host": f"0.0.0.0:{cfg.port}"})
        assert r.status_code == 403
        assert r.json()["code"] == "HOST_REFUSE"


def test_get_et_head_purs_et_marquage_visite_par_post_protege(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    origin_ok = f"http://{host}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        assert not cfg.etat_chemin.exists()

        # 1. GET / et HEAD / ne créent pas etat.json
        r_get = client.get("/", headers={"Host": host})
        assert r_get.status_code == 200
        assert not cfg.etat_chemin.exists()

        r_head = client.head("/", headers={"Host": host})
        assert r_head.status_code == 200
        assert not cfg.etat_chemin.exists()

        csrf = _extraire_csrf(r_get.text)
        hdrs_get_api = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}

        # 2. GET /api/brief (même avec ?marquer_visite=1) ne crée jamais etat.json
        r_brief = client.get("/api/brief", headers=hdrs_get_api)
        assert r_brief.status_code == 200
        assert not cfg.etat_chemin.exists()

        r_brief_param = client.get("/api/brief", params={"marquer_visite": "1"}, headers=hdrs_get_api)
        assert r_brief_param.status_code == 200
        assert not cfg.etat_chemin.exists()

        # 3. Avec un etat.json existant, GET /, HEAD / et GET /api/brief le laissent strictement inchangé
        contenu_initial = '{"derniere_visite": "2026-12-01T10:00:00+01:00"}\n'
        cfg.etat_chemin.parent.mkdir(parents=True, exist_ok=True)
        cfg.etat_chemin.write_text(contenu_initial, encoding="utf-8")

        assert client.get("/", headers={"Host": host}).status_code == 200
        assert client.head("/", headers={"Host": host}).status_code == 200
        assert client.get("/api/brief", headers=hdrs_get_api).status_code == 200
        assert client.get("/api/brief", params={"marquer_visite": "1"}, headers=hdrs_get_api).status_code == 200
        assert cfg.etat_chemin.read_text(encoding="utf-8") == contenu_initial

        # 4. POST /api/visite refusé sans Origin, sans Sec-Fetch-Site ou sans CSRF
        for mauvais_hdrs in (
            {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
            {"Host": host, "Origin": origin_ok, "X-Trone-CSRF": csrf},
            {"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "cross-site", "X-Trone-CSRF": csrf},
            {"Host": host, "Origin": origin_ok, "Sec-Fetch-Site": "same-origin"},
        ):
            r_ko = client.post("/api/visite", headers=mauvais_hdrs)
            assert r_ko.status_code == 403
        assert cfg.etat_chemin.read_text(encoding="utf-8") == contenu_initial

        # 5. POST /api/visite avec Origin + Sec-Fetch-Site: same-origin + CSRF met à jour etat.json
        r_ok = client.post("/api/visite", headers=_headers_nav(cfg, csrf))
        assert r_ok.status_code == 200
        corps = r_ok.json()
        assert corps["version_api"] == 1
        assert corps["derniere_visite_precedente"] == "2026-12-01T10:00:00+01:00"
        assert corps["derniere_visite"] != "2026-12-01T10:00:00+01:00"
        assert cfg.etat_chemin.read_text(encoding="utf-8") != contenu_initial

        # 6. app.js déclenche POST /api/visite avec X-Trone-CSRF à l'ouverture
        r_js = client.get("/static/app.js", headers={"Host": host})
        assert r_js.status_code == 200
        assert "/api/visite" in r_js.text
        assert "X-Trone-CSRF" in r_js.text


def test_identifiants_hostiles_bloques_dans_url_et_selecteurs_htmx(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from trone.noyau.approbations import Carte
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]

    # 1. Cartes d'approbation : 1 valide + 2 hostiles ("../archives/envoyer?x=" et "a,#autre")
    creer_experience(
        env_trone["labo"],
        "exp-valide-1",
        champion_depot=env_trone["depot_cible"],
        champion_sha=v1,
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=v2,
    )
    # Expérience avec identifiant contenant virgule/dièse directement sur disque
    creer_experience(
        env_trone["labo"],
        "a,#autre",
        champion_depot=env_trone["depot_cible"],
        champion_sha=v1,
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=v2,
    )

    from trone.noyau import approbations as mod_approb

    vrai_file = mod_approb.file_approbation_avec_avertissements

    def _file_avec_hostile(c: Any) -> tuple[list[Carte], list[str]]:
        cartes, avs = vrai_file(c)
        carte_traversee = Carte(
            id="../archives/envoyer?x=",
            cartouche="tests-python",
            etat="a_decider",
            champion_teste="cible@" + v1[:7],
            champion_teste_empreinte=v1,
            champion_actuel="cible@" + v1[:7],
            champion_actuel_empreinte=v1,
            challenger="cible@" + v2[:7],
            challenger_empreinte=v2,
            cas_gagnes=3,
            cas_perdus=0,
            cas_instables=0,
            explications=["ok"],
            termine_le="2026-12-18T02:30:00+01:00",
            tests_du_challenger=False,
            peut_promouvoir=True,
        )
        return [carte_traversee, *cartes], avs

    monkeypatch.setattr(mod_approb, "file_approbation_avec_avertissements", _file_avec_hostile)

    # 2. Ordres sur disque : 1 valide + 2 hostiles dans ordre.json
    for dossier_nom, ordre_id in (
        ("ordre-ok-1", "ordre-ok-1"),
        ("ordre-hostile-1", "../archives/envoyer?x="),
        ("ordre-hostile-2", "a,#autre"),
    ):
        d = cfg.ordres_dossier / dossier_nom
        d.mkdir(parents=True, exist_ok=True)
        (d / "ordre.json").write_text(
            json.dumps(
                {
                    "id": ordre_id,
                    "type": "veille",
                    "statut": "termine",
                    "debut": "2026-12-18T02:00:00+01:00",
                    "fin": "2026-12-18T02:01:00+01:00",
                    "code_retour": 0,
                }
            ),
            encoding="utf-8",
        )

    # 3. Idées dans idees.jsonl : 1 valide + 2 hostiles
    cfg.idees_chemin.parent.mkdir(parents=True, exist_ok=True)
    cfg.idees_chemin.write_text(
        "\n".join(
            [
                json.dumps({"id": "idee-ok-1", "ts": "2026-12-18T02:00:00+01:00", "texte": "Idée saine", "etat": "nouvelle"}),
                json.dumps({"id": "../archives/envoyer?x=", "ts": "2026-12-18T02:01:00+01:00", "texte": "Idée traversée", "etat": "nouvelle"}),
                json.dumps({"id": "a,#autre", "ts": "2026-12-18T02:02:00+01:00", "texte": "Idée sélecteur", "etat": "nouvelle"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        csrf = _extraire_csrf(page.text)
        hdrs_frag = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}

        # 1. API /api/vue : aucun identifiant hostile ne reçoit d'URL d'action ni de geste
        r_vue = client.get("/api/vue", headers=hdrs_frag)
        assert r_vue.status_code == 200
        vue_data = r_vue.json()

        items_banc = {it.get("id"): it for it in vue_data["stations"]["banc"]["items"]}
        for ident_hostile in ("../archives/envoyer?x=", "a,#autre"):
            assert items_banc[ident_hostile]["geste"] is None
            assert items_banc[ident_hostile]["gestes"] == []
            assert items_banc[ident_hostile]["meta"]["ident_valide"] is False
        assert items_banc["exp-valide-1"]["geste"]["url"] == "/api/approbations/exp-valide-1/promouvoir"

        items_atelier = {it.get("id"): it for it in vue_data["stations"]["atelier"]["items"]}
        for ident_hostile in ("../archives/envoyer?x=", "a,#autre"):
            assert items_atelier[ident_hostile]["geste"] is None
            assert items_atelier[ident_hostile]["gestes"] == []
        assert items_atelier["idee-ok-1"]["geste"]["url"] == "/api/idees/idee-ok-1"

        # 2. Fragments HTML htmx : mêmes garanties strictes
        html_approb = client.get("/fragments/approbations", headers=hdrs_frag).text
        html_ordres = client.get("/fragments/ordres", headers=hdrs_frag).text
        html_idees = client.get("/fragments/idees", headers=hdrs_frag).text
        html_total = html_approb + "\n" + html_ordres + "\n" + html_idees

        for attr, val in re.findall(r'(hx-[a-z-]+)="([^"]*)"', html_total):
            assert "../" not in val, f"Traversée dans {attr}={val!r}"
            assert "a,#autre" not in val, f"Identifiant hostile dans {attr}={val!r}"
            assert "?x=" not in val, f"Query hostile dans {attr}={val!r}"
            if attr == "hx-target":
                assert "exp-valide-1" not in val, f"ID externe dans hx-target : {val!r}"
                assert "ordre-ok-1" not in val, f"ID externe dans hx-target : {val!r}"
                assert "," not in val, f"Sélecteur multiple interdit dans hx-target : {val!r}"

        for ident_hostile in ("../archives/envoyer?x=", "a,#autre"):
            bloc = html_approb.split(f'data-carte-id="{ident_hostile}"', 1)[1].split("</article>", 1)[0]
            assert "invalide" in bloc.lower()
            assert "hx-post=" not in bloc
            assert "hx-get=" not in bloc
            assert "<button" not in bloc

        bloc_ok = html_approb.split('data-carte-id="exp-valide-1"', 1)[1].split("</article>", 1)[0]
        assert 'hx-post="/actions/approbations/exp-valide-1/promouvoir"' in bloc_ok
        assert 'hx-post="/actions/approbations/exp-valide-1/refuser"' in bloc_ok
        assert 'hx-get="/fragments/experiences/exp-valide-1/rapport"' in bloc_ok
        assert re.search(r'hx-target="#carte-rapport-\d+"', bloc_ok) is not None

        blocs_ordres = html_ordres.split('class="ordre-item" ')[1:]
        par_ordre_id = {
            re.search(r'data-ordre-id="([^"]*)"', b).group(1): b  # type: ignore[union-attr]
            for b in blocs_ordres
        }
        assert 'hx-get="/fragments/ordres/ordre-ok-1/sortie"' in par_ordre_id["ordre-ok-1"]
        assert re.search(r'hx-target="#ordre-sortie-\d+"', par_ordre_id["ordre-ok-1"]) is not None
        for ident_hostile in ("../archives/envoyer?x=", "a,#autre"):
            assert "hx-get=" not in par_ordre_id[ident_hostile]
            assert "<button" not in par_ordre_id[ident_hostile]
            assert "invalide" in par_ordre_id[ident_hostile].lower()

        assert 'hx-post="/actions/idees/idee-ok-1"' in html_idees
        assert 'hx-post="/actions/idees/../' not in html_idees
        assert 'hx-post="/actions/idees/a,#autre"' not in html_idees


def test_service_worker_sans_cache_et_page_hors_ligne_durcie(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app
    from trone.web.securite import CSP_POLITIQUE

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        r_sw = client.get("/sw.js", headers={"Host": host})
        assert r_sw.status_code == 200
        code_sw = r_sw.text

        # Aucun appel à la Cache API (ni caches.open/match/put/add/addAll ni CacheStorage)
        for interdit in (
            r"\bcaches\b",
            r"\bCacheStorage\b",
            r"\.open\s*\(",
            r"\.match\s*\(",
            r"\.put\s*\(",
            r"\.add\s*\(",
            r"\.addAll\s*\(",
        ):
            assert not re.search(interdit, code_sw), f"Cache API interdite dans sw.js ({interdit})"

        # Page hors ligne sans style en ligne ni script en ligne
        assert "<style" not in code_sw.lower()
        assert "style=" not in code_sw.lower()
        assert "<script" not in code_sw.lower()

        # En-têtes de sécurité obligatoires dans la réponse synthétique hors ligne
        assert '"Content-Security-Policy"' in code_sw
        assert CSP_POLITIQUE in code_sw
        assert '"X-Content-Type-Options"' in code_sw and '"nosniff"' in code_sw
        assert '"Referrer-Policy"' in code_sw and '"no-referrer"' in code_sw
        assert '"Cache-Control"' in code_sw and '"no-store"' in code_sw


def test_texte_hostile_echappe_dans_chaque_famille_externe(env_trone: dict[str, Any]) -> None:
    """Vérifie l'échappement de <script> et hx-post= dans les 6 familles de texte externe."""
    import json
    from trone import noyau
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"

    # 1. Veille hostile
    _installer_faux_hub_mcp_xss(cfg.hub_mcp)

    # 2. Rapport + 6. Explication de verdict hostiles
    creer_experience(
        env_trone["labo"],
        "exp-hostile-txt",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
        rapport_texte='# Rapport\n<script>alert("rep")</script>\n<button hx-post="/api/ordres">rep</button>\n',
        explications=[
            '<script>alert("verdict")</script> gain',
            '<div hx-post="/actions/archives/enregistrer" hx-trigger="load">verdict</div>',
        ],
    )

    # 3. Catalogue hostile (fiche JSON dans archives/catalogue)
    fiche_hostile = cfg.archives / "catalogue" / "outil" / "outil-hostile.json"
    fiche_hostile.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "id": "forge:outil:outil-hostile",
                "nom": 'outil-hostile <script>alert("cat")</script>',
                "type": "outil",
                "resume": 'Résumé hostile <div hx-post="/api/ordres">cat</div>',
                "description": "Test XSS catalogue",
                "usage": "test",
                "statut": "en-service",
                "etiquettes": ["hostile-cat"],
                "ou": {"depot": "mon-outil", "chemin": ".", "commit": "a" * 40},
                "origine": {"projet": "forge", "date": "2026-12-18", "decision": "test", "sceau": "0" * 12},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 4. Sortie d'ordre hostile
    ordre_dir = cfg.ordres_dossier / "veille-20261218-030000-hostil"
    ordre_dir.mkdir(parents=True, exist_ok=True)
    (ordre_dir / "ordre.json").write_text(
        json.dumps(
            {
                "id": "veille-20261218-030000-hostil",
                "type": "veille",
                "statut": "termine",
                "debut": "2026-12-18T03:00:00+01:00",
                "fin": "2026-12-18T03:01:00+01:00",
                "code_retour": 0,
            }
        ),
        encoding="utf-8",
    )
    (ordre_dir / "sortie.log").write_text(
        '<script>alert("sortie")</script>\n<form hx-post="/actions/archives/envoyer">sortie</form>\n',
        encoding="utf-8",
    )

    # 5. Idée hostile
    noyau.noter_idee(
        cfg,
        '<script>alert("idee")</script> <button hx-post="/api/ordres">idee</button>',
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        html = page.text
        csrf = _extraire_csrf(html)
        hdrs_frag = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}

        # Accueil : aucun script ni attribut hx-post injecté
        assert "<script>alert(" not in html
        assert 'hx-post="/api/ordres"' not in html

        # Familles veille, idée, explication de verdict (fragments échappés)
        r_av = client.get("/fragments/avancement", headers=hdrs_frag)
        assert r_av.status_code == 200
        assert "<script>alert(" not in r_av.text
        assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in r_av.text
        assert "&lt;div hx-post=" in r_av.text

        r_id = client.get("/fragments/idees", headers=hdrs_frag)
        assert r_id.status_code == 200
        assert "<script>alert(" not in r_id.text
        assert "&lt;script&gt;alert(&#34;idee&#34;)&lt;/script&gt;" in r_id.text or "&lt;script&gt;alert(&quot;idee&quot;)&lt;/script&gt;" in r_id.text
        assert "&lt;button hx-post=" in r_id.text

        r_ap = client.get("/fragments/approbations", headers=hdrs_frag)
        assert r_ap.status_code == 200
        assert "<script>alert(" not in r_ap.text
        assert "&lt;script&gt;alert(&#34;verdict&#34;)&lt;/script&gt;" in r_ap.text or "&lt;script&gt;alert(&quot;verdict&quot;)&lt;/script&gt;" in r_ap.text
        assert "&lt;div hx-post=" in r_ap.text

        # Famille rapport
        r_rep = client.get("/fragments/experiences/exp-hostile-txt/rapport", headers=hdrs_frag)
        assert r_rep.status_code == 200
        assert "<script>alert(" not in r_rep.text
        assert 'hx-post="/api/ordres"' not in r_rep.text
        assert "&lt;script&gt;alert(" in r_rep.text
        assert "&lt;button hx-post=" in r_rep.text

        # Famille catalogue
        r_cat = client.get("/fragments/catalogue", params={"q": "hostile-cat"}, headers=hdrs_frag)
        assert r_cat.status_code == 200
        assert "outil-hostile" in r_cat.text
        assert "<script>alert(" not in r_cat.text
        assert 'hx-post="/api/ordres"' not in r_cat.text
        assert "&lt;script&gt;alert(" in r_cat.text
        assert "&lt;div hx-post=" in r_cat.text

        # Famille sortie d'ordre
        r_sor = client.get("/fragments/ordres/veille-20261218-030000-hostil/sortie", headers=hdrs_frag)
        assert r_sor.status_code == 200
        assert "<script>alert(" not in r_sor.text
        assert 'hx-post="/actions/archives/envoyer"' not in r_sor.text
        assert "&lt;script&gt;alert(" in r_sor.text
        assert "&lt;form hx-post=" in r_sor.text


def test_double_clic_promouvoir_second_recoit_deja_en_cours(env_trone: dict[str, Any]) -> None:
    """Deux requêtes Promouvoir concurrentes : la première signe, la seconde reçoit DEJA_EN_COURS."""
    import threading
    from trone.noyau.signature import SignataireCleFichier
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]

    creer_experience(
        env_trone["labo"],
        "exp-double-clic",
        champion_depot=env_trone["depot_cible"],
        champion_sha=v1,
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=v2,
    )

    signataire_reel = SignataireCleFichier(env_trone["cle_privee"])
    signataire_entre = threading.Event()
    liberer_signataire = threading.Event()

    class _SignataireBloquant:
        def signer(self, donnees: bytes) -> str:
            signataire_entre.set()
            assert liberer_signataire.wait(timeout=10.0)
            return signataire_reel.signer(donnees)

    app = creer_app(cfg, signataire=_SignataireBloquant())
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        csrf = _extraire_csrf(page.text)
        hdrs_nav = _headers_nav(cfg, csrf)

        resultat_premier: dict[str, Any] = {}

        def _lancer_premier() -> None:
            resp = client.post(
                "/api/approbations/exp-double-clic/promouvoir",
                json={"champion_attendu": v1},
                headers=hdrs_nav,
            )
            resultat_premier["status"] = resp.status_code
            resultat_premier["json"] = resp.json()

        t1 = threading.Thread(target=_lancer_premier, daemon=True)
        t1.start()
        assert signataire_entre.wait(timeout=5.0), "La première promotion n'a pas atteint le signataire."

        try:
            # Second clic concurrent sur l'API JSON -> 409 DEJA_EN_COURS
            r_second_api = client.post(
                "/api/approbations/exp-double-clic/promouvoir",
                json={"champion_attendu": v1},
                headers=hdrs_nav,
            )
            assert r_second_api.status_code == 409
            assert r_second_api.json()["code"] == "DEJA_EN_COURS"

            # Second clic concurrent sur le bouton htmx -> message [DEJA_EN_COURS]
            r_second_html = client.post(
                "/actions/approbations/exp-double-clic/promouvoir",
                data={"champion_attendu": v1},
                headers=hdrs_nav,
            )
            assert r_second_html.status_code == 200
            assert "DEJA_EN_COURS" in r_second_html.text
        finally:
            liberer_signataire.set()
            t1.join(timeout=10.0)

        assert resultat_premier.get("status") == 200
        assert resultat_premier["json"]["champion"]["empreinte"] == v2
