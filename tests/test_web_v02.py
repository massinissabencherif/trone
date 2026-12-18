"""Tests TDD v0.2 : API /api/vue, rendu de /, qualité (CSP, zéro inline/safe/externe) et latence < 200 ms."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from tests.conftest import creer_experience
from trone import noyau
from trone.noyau._outils import FUSEAU_PARIS


def _extraire_csrf(html: str) -> str:
    m = re.search(r'<meta\s+name="trone-csrf"\s+content="([^"]+)"', html)
    assert m is not None
    return m.group(1)


def _headers_bearer(cfg: Any) -> dict[str, str]:
    jeton = (cfg.dossier_trone / "jeton").read_text(encoding="utf-8").strip()
    return {
        "Host": f"{cfg.adresse}:{cfg.port}",
        "Authorization": f"Bearer {jeton}",
    }


def test_api_vue_structure_auth_et_purete(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]

    creer_experience(
        env_trone["labo"],
        "exp-vue-api-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    noyau.noter_idee(cfg, "Connecter le mode oral")

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        # 1. Sans authentification -> 401
        r_no = client.get("/api/vue", headers={"Host": host})
        assert r_no.status_code == 401

        # 2. Avec Bearer sans Origin -> 200
        hdrs_b = _headers_bearer(cfg)
        r_b = client.get("/api/vue", headers=hdrs_b)
        assert r_b.status_code == 200
        data = r_b.json()
        assert data["version_api"] == 1
        assert len(data["ordre_stations"]) == 7
        assert set(data["stations"].keys()) == {
            "longue-vue",
            "atelier",
            "marteau",
            "enclume",
            "banc",
            "archives",
            "arsenal",
        }
        assert data["stations"]["banc"]["etat"] == "attend"
        assert data["stations"]["banc"]["attend"] == 1
        assert data["stations"]["atelier"]["etat"] == "a-venir"
        assert data["stations"]["arsenal"]["etat"] == "a-venir"
        assert isinstance(data["flux"], list)
        assert 1 <= len(data["arbitre"]["segments"]) <= 3
        assert data["arbitre"]["segments"][0]["station"] == "banc"
        assert 1 <= len(data["rail"]) <= 10
        assert any(ev["classe"] == "maintenant" for ev in data["rail"])
        assert data["approbations_ids"] == ["exp-vue-api-1"]
        assert len(data["idees"]) == 1
        assert len(data["feuille_de_route"]) >= 10

        # 3. Avec navigateur (same-origin + X-Trone-CSRF) -> 200
        page = client.get("/", headers={"Host": host})
        csrf = _extraire_csrf(page.text)
        r_nav = client.get(
            "/api/vue",
            headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
        )
        assert r_nav.status_code == 200
        assert r_nav.json()["version_api"] == 1

        # 4. GET /api/vue est strictement pur (ne crée jamais etat.json)
        assert not cfg.etat_chemin.exists()


def test_rendu_accueil_v02_portes_7_stations_qualite_et_zéro_inline(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    creer_experience(
        env_trone["labo"],
        "exp-rendu-1",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
    )
    # Ajoute une délégation Vigie avec charge XSS pour vérifier l'échappement serveur direct sur /
    maintenant = datetime.now(FUSEAU_PARIS)
    journal_dir = env_trone["labo"] / "journal"
    journal_dir.mkdir(parents=True, exist_ok=True)
    (journal_dir / f"{maintenant.date().isoformat()}.jsonl").write_text(
        json.dumps(
            {
                "v": 1,
                "ts": maintenant.isoformat(timespec="seconds"),
                "agent": "antigravity",
                "session": "sess-xss",
                "projet": "atelier",
                "type": "delegation",
                "resume": '<script>alert("deleg")</script> chantier',
                "statut": "actif",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        resp = client.get("/", headers={"Host": host})
        assert resp.status_code == 200
        html = resp.text

        # Matière ambre par défaut (acier/clair gardés en CSS pour plus tard)
        assert 'data-matiere="ambre"' in html

        # Phrase-instrument avec portes, anneau SVG, 7 stations, rail, palette modale accessible
        assert '<svg class="anneau" id="anneau"' in html
        assert 'class="porte' in html
        for sid, nom in (
            ("longue-vue", "Longue-vue"),
            ("atelier", "Atelier"),
            ("marteau", "Marteau"),
            ("enclume", "Enclume"),
            ("banc", "Banc d&#39;essai"),
            ("archives", "Archives"),
            ("arsenal", "Arsenal"),
        ):
            assert f'data-id="{sid}"' in html
            assert nom in html or nom.replace("&#39;", "'") in html
        assert '<ol id="rail">' in html
        assert '<dialog class="palette" id="palette"' in html
        assert 'role="combobox"' in html
        assert 'role="listbox"' in html

        # Échappement XSS serveur direct sur /
        assert "<script>alert(" not in html
        assert "&lt;script&gt;alert(" in html

        # Zéro script en ligne, zéro <style>, zéro attribut style= ou on*=
        scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        for contenu in scripts:
            assert contenu.strip() == ""
        assert "<style" not in html.lower()
        assert not re.search(r"\sstyle\s*=", html, flags=re.I)
        assert not re.search(r"\son[a-z]+\s*=", html, flags=re.I)

        # Aucune ressource externe dans index.html ni dans style.css
        assert "http://" not in html
        assert "https://" not in html

        css = client.get("/static/style.css", headers={"Host": host}).text
        assert "http://" not in css
        assert "https://" not in css
        assert "@import" not in css
        assert "-apple-system" in css
        assert "prefers-reduced-motion" in css
        assert "max-width: 820px" in css
        assert '[data-matiere="acier"]' in css
        assert '[data-matiere="clair"]' in css
        assert "350ms" in css

        # Vérifie que app.js n'utilise ni innerHTML ni style= et implémente clavier + 350 ms + polling 10 s
        js = client.get("/static/app.js", headers={"Host": host}).text
        assert "innerHTML" not in js
        assert "outerHTML" not in js
        assert "insertAdjacentHTML" not in js
        assert "style:" not in js
        assert "/api/vue" in js
        assert "10000" in js
        assert "350" in js
        assert "Escape" in js
        assert "[1-7]" in js
        assert "showModal" in js

        # Aucun |safe ni style=/script en ligne dans tous les gabarits Jinja2
        templates_dir = Path(__file__).resolve().parents[1] / "src" / "trone" / "web" / "templates"
        for tpl in templates_dir.rglob("*.html"):
            txt = tpl.read_text(encoding="utf-8")
            assert not re.search(r"\|\s*safe\b", txt), f"|safe interdit dans {tpl.name}"
            assert "<style" not in txt.lower(), f"<style> interdit dans {tpl.name}"
            assert not re.search(r"\sstyle\s*=", txt, flags=re.I), f"style= interdit dans {tpl.name}"


def test_temps_rendu_accueil_et_api_vue_sous_200ms(env_trone: dict[str, Any]) -> None:
    """Mesure le temps de rendu réel de / et /api/vue (< 200 ms, critère d'acceptation Massi)."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    # Peuple un environnement réaliste (expériences, idées, journal Vigie)
    creer_experience(
        env_trone["labo"],
        "exp-perf-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    creer_experience(
        env_trone["labo"],
        "exp-perf-2",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v3,
    )
    noyau.noter_idee(cfg, "Idée perf 1")
    noyau.noter_idee(cfg, "Idée perf 2")

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        # Chauffe les imports paresseux (1re requête) puis mesure les requêtes suivantes
        r0 = client.get("/", headers={"Host": host})
        assert r0.status_code == 200
        csrf = _extraire_csrf(r0.text)
        hdrs_nav = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}
        assert client.get("/api/vue", headers=hdrs_nav).status_code == 200

        t0 = time.perf_counter()
        r_home = client.get("/", headers={"Host": host})
        duree_home_ms = (time.perf_counter() - t0) * 1000.0
        assert r_home.status_code == 200
        assert duree_home_ms < 200.0, f"Rendu de / trop lent : {duree_home_ms:.1f} ms (seuil 200 ms)"

        t1 = time.perf_counter()
        r_vue = client.get("/api/vue", headers=hdrs_nav)
        duree_vue_ms = (time.perf_counter() - t1) * 1000.0
        assert r_vue.status_code == 200
        assert duree_vue_ms < 200.0, f"Rendu de /api/vue trop lent : {duree_vue_ms:.1f} ms (seuil 200 ms)"
