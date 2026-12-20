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
    # Ajoute une attente de Massi avec charge XSS + un journal Vigie avec libellé brut à ne jamais recopier
    (cfg.hub / "attentes.md").write_text(
        '- Vérifier <script>alert("deleg")</script> sur la branche\n',
        encoding="utf-8",
    )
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
                "resume": "Délégation démarrée",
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


def test_bout_en_bout_api_vue_regle1_longueurs_et_cas_reels(env_trone: dict[str, Any]) -> None:
    """Test de bout en bout sur /api/vue : vérifie toutes les bornes (règle 1) sur cas réels du 18 déc."""
    from datetime import timedelta

    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    maintenant = datetime.now(FUSEAU_PARIS)

    # 1. Faux hub_mcp avec fiches projets à blocages et longue prochaine étape (jamais recopiée en phrase)
    pkg = cfg.hub_mcp / "src" / "hub_mcp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    payload_hub = {
        "mis_a_jour": maintenant.isoformat(timespec="seconds"),
        "attentes": [{"quoi": "Valider l'interface de la station Longue-vue sur le Trône", "pourquoi": "v0.2"}],
        "livre": {"jour_eur": "0,50 €", "mois_eur": "2,10 €", "plafond_eur": "10,00 €", "pourcentage": 21},
        "projets": [
            {
                "nom": "veille-ia",
                "prochaine_etape": "Prochaine veille, quand Massi la décidera, au format de synthèse longue sur /Users/massi/veille.md",
                "blocages": 2,
            },
            {"nom": "moniteur", "prochaine_etape": "Suivre Vigie", "blocages": 1},
            {"nom": "hub-mcp", "prochaine_etape": "Vérifier outils", "blocages": 1},
            {"nom": "trone", "prochaine_etape": "Clarté contenu", "blocages": 3},
        ],
        "veille": {"trouvailles_jour": 2, "items": [{"titre": "Actu IA 1", "source": "rss"}]},
        "delegations": [],
    }
    (pkg / "tableau.py").write_text(
        f"def donnees_tableau(cfg, maintenant=None):\n    return {payload_hub!r}\n",
        encoding="utf-8",
    )

    # 2. Ordre en erreur
    dossier_ordre = cfg.ordres_dossier / "veille-e2e-err"
    dossier_ordre.mkdir(parents=True, exist_ok=True)
    (dossier_ordre / "ordre.json").write_text(
        json.dumps(
            {
                "id": "veille-e2e-err",
                "type": "veille",
                "params": {},
                "statut": "erreur",
                "debut": (maintenant - timedelta(minutes=12)).isoformat(timespec="seconds"),
                "fin": (maintenant - timedelta(minutes=11)).isoformat(timespec="seconds"),
                "code_retour": 1,
                "erreur": "Erreur réseau /Users/massi/logs/veille.log",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 3. Promotion en attente + 1 décision non commitée + 2 idées
    creer_experience(
        env_trone["labo"],
        "exp-e2e-prom",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    creer_experience(
        env_trone["labo"],
        "exp-e2e-ref",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    noyau.refuser(cfg, "exp-e2e-ref", motif="remplacée")
    noyau.noter_idee(cfg, "Brancher la voix")
    noyau.noter_idee(cfg, "Ajouter le mode clair")

    # 4. Dossiers de délégations + journal Vigie (1 en cours, 1 arrêtée sans inactif + resultat.json, 1 figée, 5 terminées)
    equipe = depot / ".equipe"
    for idx in range(5):
        d_fin = equipe / f"deleg-e2e-fin-{idx}"
        d_fin.mkdir(parents=True, exist_ok=True)
        (d_fin / "resultat.json").write_text(
            json.dumps(
                {
                    "ok": True,
                    "agent": "codex" if idx % 2 else "antigravity",
                    "mode": "relecture" if idx % 2 else "developpement",
                    "chantier": "trone",
                    "titre": f"trone chantier {idx}",
                    "fin": (maintenant - timedelta(minutes=30 + idx * 15)).isoformat(timespec="seconds"),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    d_live = equipe / "deleg-e2e-live"
    d_live.mkdir(parents=True, exist_ok=True)
    (d_live / "consigne.md").write_text("# Live\n", encoding="utf-8")

    d_figee = equipe / "deleg-e2e-figee"
    d_figee.mkdir(parents=True, exist_ok=True)
    (d_figee / "consigne.md").write_text("# Figée\n", encoding="utf-8")

    journal_dir = env_trone["labo"] / "journal"
    journal_dir.mkdir(parents=True, exist_ok=True)
    lignes_j = [
        {
            "v": 1,
            "ts": (maintenant - timedelta(hours=2)).isoformat(timespec="seconds"),
            "agent": "antigravity",
            "session": "deleg-e2e-figee",
            "projet": "trone",
            "resume": "Délégation démarrée",
            "statut": "actif",
        },
        {
            "v": 1,
            "ts": (maintenant - timedelta(minutes=45)).isoformat(timespec="seconds"),
            "agent": "antigravity",
            "session": "deleg-e2e-fin-0",
            "projet": "trone",
            "resume": "Délégation terminée",
            "statut": "actif",
        },
        {
            "v": 1,
            "ts": (maintenant - timedelta(minutes=6)).isoformat(timespec="seconds"),
            "agent": "antigravity",
            "session": "deleg-e2e-live",
            "projet": "atelier",
            "resume": "Délégation démarrée",
            "statut": "actif",
        },
    ]
    (journal_dir / f"{maintenant.date().isoformat()}.jsonl").write_text(
        "\n".join(json.dumps(ev, ensure_ascii=False) for ev in lignes_j) + "\n",
        encoding="utf-8",
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        resp = client.get("/api/vue", headers=_headers_bearer(cfg))
        assert resp.status_code == 200
        data = resp.json()

    # Vérification stricte de la règle 1 sur /api/vue
    segs = data["arbitre"]["segments"]
    assert 1 <= len(segs) <= 3
    for seg in segs:
        assert len(seg["texte"] + seg["suite"]) <= 80, f"Segment > 80 : {seg}"
    phrase = " ".join(seg["texte"] + seg["suite"] for seg in segs)
    assert len(phrase) <= 135, f"Phrase trop longue pour 3 lignes à 1440 px : {len(phrase)} car."

    ensuite = data["arbitre"]["ensuite"]
    assert ensuite.startswith("Ensuite : ")
    assert len(ensuite[len("Ensuite : "):].rstrip(".").split(", ")) <= 2

    for sid, st in data["stations"].items():
        assert len(st["ligne"]) <= 32, f"Station {sid} ligne > 32 : {st['ligne']!r}"

    rail = data["rail"]
    assert 1 <= len(rail) <= 10
    assert any(c["classe"] == "maintenant" for c in rail)
    crans_del = [c for c in rail if c["station"] == "marteau" and c["classe"] != "maintenant"]
    assert len(crans_del) <= 4
    for cran in rail:
        assert len(cran["quoi"]) <= 34, f"Cran rail > 34 : {cran['quoi']!r}"

    # Cas réels vérifiés sur /api/vue :
    assert data["stations"]["marteau"]["travaille"] == 1
    assert data["stations"]["marteau"]["etat"] == "erreur"
    assert data["stations"]["marteau"]["ligne"] == "1 délégation figée"
    assert "Prochaine veille" not in phrase
    assert "Délégation terminée" not in phrase
    assert "/Users/" not in phrase
    assert not any("Délégation terminée" in c["quoi"] for c in rail)
    assert any(
        it["quoi"] == "2 points ouverts dans la fiche"
        for it in data["stations"]["longue-vue"]["items"]
    )


def test_api_vue_lecture_pure_laisse_dossier_trone_et_marqueur_inchanges(
    env_trone: dict[str, Any],
) -> None:
    """Correction 1 : GET /api/vue et GET / ne suppriment ni ne modifient aucun fichier (dont le marqueur d'envoi)."""
    from tests.conftest import git
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"

    # Pose un marqueur d'envoi obsolète (upstream configuré, 0 commit en avance)
    marqueur = cfg.dossier_trone / "archives-envoi-attente.json"
    marqueur.parent.mkdir(parents=True, exist_ok=True)
    marqueur.write_text(
        json.dumps(
            {
                "archives": str(cfg.archives.resolve()),
                "commit": git(cfg.archives, "rev-parse", "HEAD").stdout.strip(),
                "ts_utc": "2026-12-18T10:00:00Z",
                "erreur": "ancien échec",
            }
        ),
        encoding="utf-8",
    )

    def _instantaner(dossier: Path) -> dict[str, tuple[int, bytes]]:
        etat: dict[str, tuple[int, bytes]] = {}
        if not dossier.exists():
            return etat
        for p in sorted(dossier.rglob("*")):
            if p.is_file():
                rel = str(p.relative_to(dossier))
                etat[rel] = (p.stat().st_mtime_ns, p.read_bytes())
        return etat

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        # Prend l'instantané APRÈS démarrage (jeton Bearer déjà créé dans lifespan)
        avant_trone = _instantaner(cfg.dossier_trone)
        avant_registre = _instantaner(cfg.archives / "registre")
        assert "archives-envoi-attente.json" in avant_trone

        hdrs_b = _headers_bearer(cfg)
        for _ in range(3):
            r_vue = client.get("/api/vue", headers=hdrs_b)
            assert r_vue.status_code == 200
            r_home = client.get("/", headers={"Host": host})
            assert r_home.status_code == 200

        assert _instantaner(cfg.dossier_trone) == avant_trone
        assert _instantaner(cfg.archives / "registre") == avant_registre
        assert marqueur.is_file()


def test_js_gestes_forts_surs_zero_style_en_ligne_cles_stables_et_rafraichissements(
    env_trone: dict[str, Any],
) -> None:
    """Corrections 2, 3, 4 et 5 : vérifications serveur sur index.html, style.css et app.js."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        html = client.get("/", headers={"Host": host}).text
        css = client.get("/static/style.css", headers={"Host": host}).text
        js = client.get("/static/app.js", headers={"Host": host}).text

    # Correction 2 : geste fort centralisé, annulé avant tout remplacement DOM, contrôle isTrusted & connexion DOM
    assert "let gesteFortActif = null" in js
    assert "function annulerGesteFort()" in js
    assert "function estGesteFortEnCours()" in js
    assert "e.isTrusted" in js
    assert "b.isConnected" in js
    assert "document.contains(b)" in js
    assert "gesteFortActif.bouton !== b" in js
    for fn_nom in ("rendrePhrase", "remplirApercu", "fermerPorte", "majLentilleOuverte", "fermerLentille", "appliquerVue"):
        bloc = js.split(f"function {fn_nom}(", 1)[1].split("\n  }", 1)[0]
        assert "annulerGesteFort()" in bloc, f"annulerGesteFort() manquant dans {fn_nom}"

    # Correction 3 : zéro style en ligne (.style, style=, <style>), CSSStyleSheet + adoptedStyleSheets + animateMotion
    assert not re.search(r"\.style\b", js), "Affectation .style interdite dans app.js"
    assert "offsetPath" not in js, "offsetPath en ligne interdit dans app.js"
    assert "new CSSStyleSheet()" in js
    assert "adoptedStyleSheets" in js
    assert "animateMotion" in js
    assert "--station-x" in js and "--station-x" in css
    assert "--station-y" in js and "--station-y" in css
    assert "--lentille-x" in js and "--lentille-x" in css
    assert "--lentille-y" in js and "--lentille-y" in css
    assert not re.search(r"\sstyle\s*=", html, flags=re.I)

    # Correction 4 : clés métier stables sur portes et rail + restauration du focus par clé
    assert "data-segment-cle=" in html
    assert "data-segment-index=" not in html
    assert "data-rail-cle=" in html
    assert "segmentIndex" not in js
    assert "data-segment-cle" in js
    assert "data-rail-cle" in js
    assert "data-focus-cle" in js
    assert "cleFocusPorte" in js
    assert "cleFocusApercu" in js
    assert "cleFocusLentille" in js
    assert "cleFocusRail" in js

    # Correction 5 : un seul rafraîchissement en vol (AbortController), génération vérifiée, bloqué pendant Touch ID / geste fort
    assert "new AbortController()" in js
    assert "generationRafraichissement" in js
    assert "generationAppliquee" in js
    assert "annulerRafraichissementEnCours()" in js
    assert "requetesTouchIdEnCours > 0 || estGesteFortEnCours()" in js


def test_liens_externes_veille_jamais_en_href_domaine_texte_et_redirection_https_validee(
    env_trone: dict[str, Any],
) -> None:
    """Correction 7 : aucune URL de veille dans href ; domaine en texte ; route serveur qui ne redirige que vers https://."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"

    pkg = cfg.hub_mcp / "src" / "hub_mcp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    payload_hub = {
        "mis_a_jour": "2026-12-18T17:00:00+01:00",
        "attentes": [],
        "livre": {"jour_eur": "0,00 €", "mois_eur": "0,00 €", "plafond_eur": "10,00 €", "pourcentage": 0},
        "projets": [],
        "veille": {
            "trouvailles_jour": 4,
            "items": [
                {
                    "titre": "Python 3.12 notes",
                    "source": "rss",
                    "url": "https://docs.python.org/3/whatsnew/3.12.html",
                },
                {
                    "titre": "Lien HTTP non chiffré",
                    "source": "rss",
                    "url": "http://insecure.example/article",
                },
                {
                    "titre": "Lien JS hostile",
                    "source": "rss",
                    "url": "javascript:alert(1)",
                },
                {
                    "titre": "Lien loopback interne",
                    "source": "rss",
                    "url": "https://127.0.0.1:8766/api/etat",
                },
            ],
        },
        "delegations": [],
    }
    (pkg / "tableau.py").write_text(
        f"def donnees_tableau(cfg, maintenant=None):\n    return {payload_hub!r}\n",
        encoding="utf-8",
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        csrf = _extraire_csrf(page.text)
        hdrs_nav = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}

        # 1. /api/vue : aucune URL externe brute exposée, domaine en texte + chemin serveur /sortie/veille/<hex16>
        r_vue = client.get("/api/vue", headers=hdrs_nav)
        assert r_vue.status_code == 200
        corps_brut = r_vue.text
        assert "https://docs.python.org" not in corps_brut
        assert "http://insecure.example" not in corps_brut
        assert "javascript:alert" not in corps_brut
        assert "url_externe" not in corps_brut

        items_lv = r_vue.json()["stations"]["longue-vue"]["items"]
        par_titre = {it["quoi"]: it for it in items_lv}

        # Article HTTPS valide : domaine en texte + route serveur interne
        item_ok = par_titre["Python 3.12 notes"]
        assert item_ok["meta"]["domaine"] == "docs.python.org"
        assert "docs.python.org" in item_ok["detail"]
        url_sortie = item_ok["meta"]["url_ouverture"]
        assert re.fullmatch(r"/sortie/veille/[0-9a-f]{16}", url_sortie)

        # Articles HTTP, javascript: et loopback : aucune route d'ouverture ni domaine cliquable
        for titre_rejete in ("Lien HTTP non chiffré", "Lien JS hostile", "Lien loopback interne"):
            assert "url_ouverture" not in par_titre[titre_rejete]["meta"]
            assert "domaine" not in par_titre[titre_rejete]["meta"]

        # 2. Fragment /fragments/avancement : aucun href externe, uniquement la route interne /sortie/veille/...
        r_av = client.get("/fragments/avancement", headers=hdrs_nav)
        assert r_av.status_code == 200
        hrefs = re.findall(r'href="([^"]*)"', r_av.text)
        assert hrefs == [url_sortie]
        assert "docs.python.org" in r_av.text
        assert "https://" not in r_av.text
        assert "http://" not in r_av.text
        assert "javascript:" not in r_av.text

        # 3. Route serveur /sortie/veille/<id> : redirige (303) uniquement vers l'URL https:// validée
        r_redir = client.get(
            url_sortie,
            headers={"Host": host, "Sec-Fetch-Site": "same-origin"},
            follow_redirects=False,
        )
        assert r_redir.status_code == 303
        assert r_redir.headers["location"] == "https://docs.python.org/3/whatsnew/3.12.html"
        assert r_redir.headers.get("referrer-policy") == "no-referrer"
        assert r_redir.headers.get("cache-control") == "no-store"

        # 4. Identifiant inconnu, mal formé ou cross-site -> refusé (404 / 403)
        assert client.get("/sortie/veille/0000000000000000", headers={"Host": host}, follow_redirects=False).status_code == 404
        assert client.get("/sortie/veille/pas-hex", headers={"Host": host}, follow_redirects=False).status_code == 404
        assert (
            client.get(
                url_sortie,
                headers={"Host": host, "Sec-Fetch-Site": "cross-site"},
                follow_redirects=False,
            ).status_code
            == 403
        )

        # 5. app.js n'injecte jamais url_externe dans href
        js = client.get("/static/app.js", headers={"Host": host}).text
        assert "url_externe" not in js
        assert "RE_URL_SORTIE_VEILLE" in js


def test_performance_api_vue_jeu_realiste_50_experiences_et_2000_lignes_journal_sous_200ms(
    env_trone: dict[str, Any],
) -> None:
    """Correction 6 : jeu réaliste (>= 50 expériences, journal de 2 000 lignes) -> /api/vue < 200 ms."""
    from datetime import timedelta

    from archives.registre import Registre

    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]
    maintenant = datetime.now(FUSEAU_PARIS)

    # 1. 55 expériences réalistes dans ~/.labo-ia/banc/experiences/
    for idx in range(55):
        creer_experience(
            env_trone["labo"],
            f"exp-perf-real-{idx:03d}",
            champion_depot=depot,
            champion_sha=v1,
            challenger_depot=depot,
            challenger_sha=v2 if idx % 2 == 0 else v3,
            decision="promouvoir" if idx < 5 else "garder",
            termine_le=(maintenant - timedelta(minutes=idx + 1)).isoformat(timespec="seconds"),
        )

    # 2. Registre avec 25 entrées réalistes
    reg = Registre(cfg.registre_chemin)
    for idx in range(25):
        reg.ajouter_si_absent(
            type="decision",
            id=f"forge:decision:perf-real-{idx:03d}",
            objet=f"Décision perf {idx}",
            empreintes={},
            origine="trone",
            ts=(maintenant - timedelta(minutes=30 + idx)).isoformat(timespec="seconds"),
        )

    # 3. Journal Vigie de 2 000 lignes sur la journée
    journal_dir = env_trone["labo"] / "journal"
    journal_dir.mkdir(parents=True, exist_ok=True)
    lignes: list[str] = []
    debut_j = maintenant - timedelta(hours=3)
    for idx in range(2000):
        t_ev = debut_j + timedelta(seconds=idx * 5)
        lignes.append(
            json.dumps(
                {
                    "v": 1,
                    "ts": t_ev.isoformat(timespec="seconds"),
                    "agent": "antigravity" if idx % 2 == 0 else "codex",
                    "session": f"sess-perf-{idx % 40}",
                    "projet": "trone",
                    "titre": f"tache perf {idx % 40}",
                    "statut": "actif" if idx % 10 != 9 else "inactif",
                },
                ensure_ascii=False,
            )
        )
    (journal_dir / f"{maintenant.date().isoformat()}.jsonl").write_text(
        "\n".join(lignes) + "\n", encoding="utf-8"
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        r0 = client.get("/", headers={"Host": host})
        assert r0.status_code == 200
        csrf = _extraire_csrf(r0.text)
        hdrs_nav = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}

        # 1er appel /api/vue (chauffe les caches mtime) + mesure du polling réaliste
        r_warm = client.get("/api/vue", headers=hdrs_nav)
        assert r_warm.status_code == 200
        assert len(r_warm.json()["approbations_ids"]) == 5

        t0 = time.perf_counter()
        r_vue = client.get("/api/vue", headers=hdrs_nav)
        duree_vue_ms = (time.perf_counter() - t0) * 1000.0
        assert r_vue.status_code == 200
        assert duree_vue_ms < 200.0, (
            f"GET /api/vue trop lent sur jeu réaliste (55 exp, 2000 lignes) : {duree_vue_ms:.1f} ms"
        )

        t1 = time.perf_counter()
        r_home = client.get("/", headers={"Host": host})
        duree_home_ms = (time.perf_counter() - t1) * 1000.0
        assert r_home.status_code == 200
        assert duree_home_ms < 200.0, (
            f"GET / trop lent sur jeu réaliste (55 exp, 2000 lignes) : {duree_home_ms:.1f} ms"
        )

