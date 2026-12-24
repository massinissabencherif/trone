"""Tests TDD du panneau de l'assistant (tâche 7), lecture des sources, plans, rapports, CSP et SW."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from tests.test_assistant_moteur import (
    _cmd_orch,
    _conv_avec_propositions,
    installer_faux_assistant,
    installer_faux_atelier_orchestrations,
)
from trone.web.securite import CSP_POLITIQUE

RACINE_DEPOT = Path(__file__).resolve().parents[1]
APP_JS_PATH = RACINE_DEPOT / "src" / "trone" / "web" / "static" / "app.js"

CSP_ATTENDUE = (
    "default-src 'self'; "
    "script-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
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


def test_panneau_sans_innerhtml_et_hx_disable(env_trone: dict[str, Any]) -> None:
    """Le panneau assistant est en hx-disable, sans style en ligne ni innerHTML/insertAdjacentHTML/outerHTML/document.write."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        html = client.get("/", headers={"Host": host}).text
        js = client.get("/static/app.js", headers={"Host": host}).text
        css = client.get("/static/style.css", headers={"Host": host}).text

    # Panneau présent dans index.html avec role, aria-label, hx-disable
    m_panneau = re.search(r"<aside\b[^>]*id=\"panneau-assistant\"[^>]*>", html, flags=re.S)
    assert m_panneau is not None
    balise = m_panneau.group(0)
    assert "hx-disable" in balise
    assert 'role="complementary"' in balise
    assert 'aria-label="Assistant de la Forge"' in balise

    # Lien d'ouverture depuis le centre + 3 exemples cliquables en conversation vide
    assert 'id="ouvrir-assistant-centre"' in html
    assert html.count('class="assistant-exemple"') == 3
    assert 'id="assistant-saisie"' in html

    # Zéro style en ligne, zéro script en ligne, zéro on*= dans index.html
    assert "<style" not in html.lower()
    assert not re.search(r"\sstyle\s*=", html, flags=re.I)
    assert not re.search(r"\son[a-z]+\s*=", html, flags=re.I)

    # Zéro API HTML dangereuse et zéro .style dans app.js
    for interdit in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "style:"):
        assert interdit not in js, f"{interdit} interdit dans app.js"
    assert not re.search(r"\.style\b", js), ".style interdit dans app.js"

    # Accessibilité : aria-live="polite" sur la réponse par blocs, aria-live="off" sur le bloc en cours
    assert '"aria-live": "polite"' in js
    assert '"aria-live": "off"' in js
    assert "extraireBlocsComplets" in js

    # Clavier : ⌘K « Demander à l'assistant », touche A hors saisie, Échap sans arrêter, Entrée / Maj+Entrée
    assert "Demander à l'assistant" in js
    assert 'e.key.toLowerCase() === "a"' in js
    assert "e.key === \"Enter\" && !e.shiftKey" in js
    assert "fermerPanneauAssistant" in js
    assert "sessionStorage" in js

    # Responsive < 800 px et zéro ressource externe dans style.css
    assert "max-width: 800px" in css
    assert "prefers-reduced-motion" in css
    assert "http://" not in css and "https://" not in css


def test_panneau_hors_des_fragments_rafraichis(env_trone: dict[str, Any]) -> None:
    """Le panneau assistant est hors de tout fragment htmx rafraîchi toutes les 10 s et n'est pas écrasé par appliquerVue."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        html = client.get("/", headers={"Host": host}).text
        js = client.get("/static/app.js", headers={"Host": host}).text

    # Le panneau est placé après la fermeture du <div class="cadre"> (hors scène, centre, stations, rail)
    pos_fin_cadre = html.index("</footer>\n</div>")
    pos_panneau = html.index('id="panneau-assistant"')
    assert pos_panneau > pos_fin_cadre

    # Aucun attribut hx-get / hx-trigger="every 10s" dans index.html autour du panneau
    bloc_panneau = html[pos_panneau : html.index("</aside>", pos_panneau) + len("</aside>")]
    assert "hx-get" not in bloc_panneau
    assert "hx-trigger" not in bloc_panneau
    assert "hx-swap" not in bloc_panneau
    assert "hx-disable" in bloc_panneau

    # Aucun des fragments htmx rafraîchis ne contient le panneau
    templates_dir = RACINE_DEPOT / "src" / "trone" / "web" / "templates"
    for tpl in templates_dir.glob("_*.html"):
        contenu = tpl.read_text(encoding="utf-8")
        assert "panneau-assistant" not in contenu
        assert "assistant-saisie" not in contenu

    # appliquerVue() ne touche jamais à #assistant-saisie.value ni ne remplace #panneau-assistant
    bloc_appliquer = js.split("function appliquerVue(", 1)[1].split("\n  }", 1)[0]
    assert "saisieAssistantEl" not in bloc_appliquer
    assert "messagesAssistantEl" not in bloc_appliquer
    assert "panneauAssistantEl" not in bloc_appliquer


def test_aucun_lien_externe_cliquable(env_trone: dict[str, Any]) -> None:
    """Le rendu Markdown et le panneau assistant ne créent jamais de lien <a> externe cliquable."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        html = client.get("/", headers={"Host": host}).text
        js = client.get("/static/app.js", headers={"Host": host}).text

    assert "http://" not in html and "https://" not in html

    # Dans rendreInlinesMarkdown et rendreMarkdown, aucun élément <a> ni attribut href n'est créé
    bloc_md = js.split("function rendreInlinesMarkdown(", 1)[1].split("function extraireBlocsComplets(", 1)[0]
    assert 'createElement("a")' not in bloc_md
    assert "createElement('a')" not in bloc_md
    assert "href" not in bloc_md


def test_vue_source_refuse_traversee_et_secrets(env_trone: dict[str, Any]) -> None:
    """GET /api/assistant/source refuse traversées, chemins absolus, racines hors carte, .env*, .git, *.pem, *.key, jeton et fichiers cachés."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"

    # Fichiers légitimes et fichiers sensibles sur disque
    (cfg.hub / "ROADMAP.md").write_text("# Feuille de route\n<script>alert(1)</script>\n", encoding="utf-8")
    (cfg.hub / ".env").write_text("SECRET=123\n", encoding="utf-8")
    (cfg.hub / ".env.local").write_text("SECRET=456\n", encoding="utf-8")
    (cfg.hub / ".git").mkdir(exist_ok=True)
    (cfg.hub / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (cfg.hub / ".cache").mkdir(exist_ok=True)
    (cfg.hub / ".cache" / "note.md").write_text("caché\n", encoding="utf-8")
    (cfg.hub / ".secret.md").write_text("caché\n", encoding="utf-8")
    (cfg.hub / "cle.pem").write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
    (cfg.hub / "privee.key").write_text("clé\n", encoding="utf-8")
    (cfg.hub / "jeton").write_text("token\n", encoding="utf-8")
    (cfg.hub / "jeton.txt").write_text("token\n", encoding="utf-8")
    (cfg.hub.parent / "hors_racine.md").write_text("interdit\n", encoding="utf-8")

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        csrf = _extraire_csrf(page.text)
        hdrs_nav = _headers_get_nav(cfg, csrf)
        hdrs_b = _headers_bearer(cfg)

        # Protections HTTP identiques aux autres /api/*
        assert client.get("/api/assistant/source?chemin=hub/ROADMAP.md", headers={"Host": host}).status_code == 401
        assert (
            client.get(
                "/api/assistant/source?chemin=hub/ROADMAP.md",
                headers={**hdrs_b, "Origin": f"http://{host}"},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/assistant/source?chemin=hub/ROADMAP.md",
                headers={"Host": "evil.example:8766"},
            ).status_code
            == 403
        )

        # Lecture légitime -> JSON contenant le texte brut (jamais rendu en HTML)
        r_ok = client.get("/api/assistant/source?chemin=hub/ROADMAP.md", headers=hdrs_nav)
        assert r_ok.status_code == 200
        assert r_ok.headers["content-type"].startswith("application/json")
        assert r_ok.headers.get("cache-control") == "no-store"
        body = r_ok.json()
        assert body["version_api"] == 1
        assert body["chemin"] == "hub/ROADMAP.md"
        assert body["racine"] == "hub"
        assert "<script>alert(1)</script>" in body["contenu"]

        # Paramètre absent ou vide -> 400
        assert client.get("/api/assistant/source", headers=hdrs_b).status_code == 400
        assert client.get("/api/assistant/source?chemin=", headers=hdrs_b).status_code == 400

        # Traversées, absolus, racines hors carte, secrets, fichiers cachés -> 403 SOURCE_REFUSEE
        chemins_interdits = [
            "hub/../hors_racine.md",
            "hub/a/../../hors_racine.md",
            "../hub/ROADMAP.md",
            "/etc/passwd",
            "~/Desktop/hub/ROADMAP.md",
            "hub\\ROADMAP.md",
            "hub//ROADMAP.md",
            "inconnu/ROADMAP.md",
            "trone/jeton",
            "hub/.env",
            "hub/.env.local",
            "hub/.git/config",
            "hub/.cache/note.md",
            "hub/.secret.md",
            "hub/cle.pem",
            "hub/privee.key",
            "hub/jeton",
            "hub/jeton.txt",
            "archives/.git/HEAD",
        ]
        for mauvais in chemins_interdits:
            r = client.get("/api/assistant/source", params={"chemin": mauvais}, headers=hdrs_b)
            assert r.status_code == 403, f"{mauvais!r} aurait dû être refusé (reçu {r.status_code})"
            assert r.json()["code"] == "SOURCE_REFUSEE"


def test_source_extensions_taille_et_liens(env_trone: dict[str, Any]) -> None:
    """Vérifie les 4 racines, les 6 extensions autorisées, le plafond 500 Ko et le refus des liens symboliques."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]

    # 1. Fichiers autorisés sur les 4 racines et les 6 extensions (.md, .txt, .json, .jsonl, .toml, .py)
    (cfg.hub / "note.md").write_text("# Note\n", encoding="utf-8")
    (cfg.hub / "info.txt").write_text("texte\n", encoding="utf-8")
    (cfg.hub / "script.py").write_text("x = 1\n", encoding="utf-8")
    (cfg.archives / "registre" / "registre.jsonl").write_text('{"id":"1"}\n', encoding="utf-8")
    cmd_dir = cfg.labo / "atelier" / "commandes" / "cmd-1"
    cmd_dir.mkdir(parents=True, exist_ok=True)
    (cmd_dir / "meta.json").write_text('{"ok": true}\n', encoding="utf-8")
    banc_dir = cfg.labo / "banc" / "champions"
    banc_dir.mkdir(parents=True, exist_ok=True)
    (banc_dir / "tests-python.toml").write_text('variante = "v1"\n', encoding="utf-8")

    # 2. Extensions refusées
    for nom in ("page.html", "code.js", "run.sh", "base.sqlite3", "image.png", "sans_extension"):
        (cfg.hub / nom).write_text("contenu\n", encoding="utf-8")

    # 3. Taille : exactement 500 Ko accepté, 500 Ko + 1 octet refusé
    (cfg.hub / "pile500k.txt").write_bytes(b"a" * (500 * 1024))
    (cfg.hub / "trop_grand.txt").write_bytes(b"a" * (500 * 1024 + 1))

    # 4. Liens symboliques : fichier direct, lien interne, dossier intermédiaire
    cible_ext = cfg.hub.parent / "externe.md"
    cible_ext.write_text("externe\n", encoding="utf-8")
    (cfg.hub / "lien_ext.md").symlink_to(cible_ext)
    (cfg.hub / "lien_interne.md").symlink_to(cfg.hub / "note.md")
    dossier_ext = cfg.hub.parent / "dossier_ext"
    dossier_ext.mkdir(exist_ok=True)
    (dossier_ext / "fuite.md").write_text("fuite\n", encoding="utf-8")
    (cfg.hub / "sous_lien").symlink_to(dossier_ext)

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)

        for ok_path in (
            "hub/note.md",
            "hub/info.txt",
            "hub/script.py",
            "archives/registre/registre.jsonl",
            "atelier/cmd-1/meta.json",
            "banc/champions/tests-python.toml",
            "hub/pile500k.txt",
        ):
            r = client.get("/api/assistant/source", params={"chemin": ok_path}, headers=hdrs)
            assert r.status_code == 200, f"{ok_path} devrait réussir (reçu {r.status_code}: {r.text})"

        for bad_ext in (
            "hub/page.html",
            "hub/code.js",
            "hub/run.sh",
            "hub/base.sqlite3",
            "hub/image.png",
            "hub/sans_extension",
        ):
            r = client.get("/api/assistant/source", params={"chemin": bad_ext}, headers=hdrs)
            assert r.status_code == 403, f"{bad_ext} aurait dû être refusé"
            assert r.json()["code"] == "SOURCE_REFUSEE"

        r_big = client.get("/api/assistant/source", params={"chemin": "hub/trop_grand.txt"}, headers=hdrs)
        assert r_big.status_code == 413
        assert r_big.json()["code"] == "SOURCE_TROP_VOLUMINEUSE"

        for lien in ("hub/lien_ext.md", "hub/lien_interne.md", "hub/sous_lien/fuite.md"):
            r_lnk = client.get("/api/assistant/source", params={"chemin": lien}, headers=hdrs)
            assert r_lnk.status_code == 403, f"{lien} aurait dû être refusé"
            assert r_lnk.json()["code"] == "LIEN_SYMBOLIQUE_INTERDIT"

        # Fichier inexistant -> 404 SOURCE_INTROUVABLE
        r_404 = client.get("/api/assistant/source", params={"chemin": "hub/inexistant.md"}, headers=hdrs)
        assert r_404.status_code == 404
        assert r_404.json()["code"] == "SOURCE_INTROUVABLE"


def test_cartes_propositions_contenu_complet(env_trone: dict[str, Any]) -> None:
    """Les propositions affichent tout leur contenu sans troncature, « voie normale », l'état au rechargement et EXECUTION_INCERTAINE."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    long_texte = "Détail complet de la commande " + ("très précis " * 30)
    installer_faux_atelier_orchestrations(cfg.atelier, depots=["trone"])
    installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions(
            "conv-props",
            "tour-1",
            [
                {"type": "idee", "texte": "Garder cette idée entière sans rien couper"},
                {"type": "commande", "depot": "trone", "titre": "Titre complet", "texte": long_texte},
                {
                    "type": "analyse",
                    "question": "Quelles faiblesses ?",
                    "cible": {"depot": "trone", "chemins": ["src/trone/web/app.py"]},
                    "agents": ["codex", "antigravity"],
                },
                {"type": "etude", "depot": "trone", "question": "Comparer A et B sur la latence"},
            ],
        ),
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)
        js = client.get("/static/app.js", headers={"Host": host}).text

        # Vérifie que la conversation renvoie tout le contenu sans troncature et que l'exécution persiste l'état au rechargement
        r_conv1 = client.get("/api/assistant/conversations/conv-props", headers=hdrs)
        assert r_conv1.status_code == 200
        props = r_conv1.json()["conversation"]["tours"][0]["propositions"]
        assert props[1]["texte"] == long_texte

        # Exécute la proposition de commande (index 1) -> voie normale
        r_exec = client.post(
            "/api/assistant/propositions/executer",
            json={"conversation_id": "conv-props", "tour_id": "tour-1", "index": 1},
            headers=hdrs,
        )
        assert r_exec.status_code == 200
        assert r_exec.json()["resultat"]["voie"] == "normale"
        cmd_id = r_exec.json()["resultat"]["commande_id"]

        # Au rechargement de la conversation, l'action déjà exécutée revient dans tour.actions["1"]
        r_conv2 = client.get("/api/assistant/conversations/conv-props", headers=hdrs)
        assert r_conv2.status_code == 200
        actions = r_conv2.json()["conversation"]["tours"][0]["actions"]
        assert actions["1"]["resultat"]["commande_id"] == cmd_id

        # Vérifie la gestion UI dans app.js : 4 libellés, voie normale, sans troncature, désactivation au clic, lien Atelier, EXECUTION_INCERTAINE
        for attendu in (
            "Garder l'idée",
            "Passer la commande",
            "Lancer l'analyse",
            "Préparer l'étude",
            "voie normale",
            "Voir dans l'Atelier",
            "EXECUTION_INCERTAINE",
            "actionExistante",
            "btn.disabled = true;",
        ):
            assert attendu in js, f"Élément manquant dans app.js : {attendu!r}"


def test_plan_valide_avec_la_revision_affichee(env_trone: dict[str, Any]) -> None:
    """La vue du plan d'étude affiche le plan entier, active le bouton après chargement, envoie la révision affichée et recharge si périmée."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch("etu-rev", "Étude révision", "etude_plan_propose", nature="etude", revision=2),
        ],
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)
        js = client.get("/static/app.js", headers={"Host": host}).text

        # 1. GET /api/commandes/etu-rev retourne le plan complet et la révision 2
        r_det = client.get("/api/commandes/etu-rev", headers=hdrs)
        assert r_det.status_code == 200
        cmd = r_det.json()["commande"]
        assert cmd["revision"] == 2
        assert "Critère : latence" in cmd["plan_etude_markdown"]

        # 2. Validation avec mauvaise révision (1 != 2) -> 409 REVISION_PERIMEE, état inchangé
        r_stale = client.post(
            "/api/commandes/etu-rev/valider-plan-etude",
            json={"revision": 1},
            headers=hdrs,
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == "REVISION_PERIMEE"
        assert client.get("/api/commandes/etu-rev", headers=hdrs).json()["commande"]["etat"] == "etude_plan_propose"

        # 3. Validation avec la révision affichée (2) -> 200 et passage en etude_fabrication
        r_ok = client.post(
            "/api/commandes/etu-rev/valider-plan-etude",
            json={"revision": 2},
            headers=hdrs,
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["commande"]["etat"] == "etude_fabrication"

        # 4. Vérifie dans app.js : bouton désactivé avant chargement, activé avec revisionAffichee, rechargement sur REVISION_PERIMEE
        bloc_plan = js.split("async function ouvrirVuePlanEtude(", 1)[1].split("async function ouvrirVueRapportCommande(", 1)[0]
        assert "disabled: true" in bloc_plan
        assert "Valider le plan d'étude" in bloc_plan
        assert "rendreMarkdown(" in bloc_plan
        assert "revisionAffichee" in bloc_plan
        assert "revision: revEnvoyee" in bloc_plan
        assert "REVISION_PERIMEE" in bloc_plan
        assert "await chargerPlan(" in bloc_plan


def test_rapport_pret_carte_et_resume_seulement_au_clic(env_trone: dict[str, Any]) -> None:
    """Une commande liée à l'état rapport_pret s'affiche en carte avec « Résumer le rapport », aucun tour ne démarre automatiquement."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    installer_faux_atelier_orchestrations(
        cfg.atelier,
        commandes_initiales=[
            _cmd_orch(
                "ana-pret",
                "Analyse sécurité",
                "rapport_pret",
                nature="analyse",
                revision=2,
                conversation_id="conv-rap",
            ),
        ],
        rapports_par_id={
            "ana-pret": {
                "markdown": "# Rapport analyse\n\n- Constat confirmé sur `hub/ROADMAP.md`\n",
                "json": {"resume": "OK"},
            }
        },
    )
    etat_as = installer_faux_assistant(
        cfg.assistant,
        conversations_initiales=_conv_avec_propositions("conv-rap", "tour-1", []),
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)
        js = client.get("/static/app.js", headers={"Host": host}).text

        # Charger la conversation retourne la commande rapport_pret et ne démarre AUCUN tour
        r_conv = client.get("/api/assistant/conversations/conv-rap", headers=hdrs)
        assert r_conv.status_code == 200
        cmds = r_conv.json()["conversation"]["commandes"]
        assert len(cmds) == 1
        assert cmds[0]["id"] == "ana-pret"
        assert cmds[0]["etat"] == "rapport_pret"

        appels = json.loads(etat_as.read_text(encoding="utf-8"))["appels"]
        assert not any(a["action"] == "demarrer_tour" for a in appels)

        # Vérifie dans app.js : carte rapport_pret + bouton « Résumer le rapport » qui ne se déclenche qu'au clic et cite l'identifiant
        bloc_liees = js.split("function demarrerResumeRapport(", 1)[1].split("function rendreTourStocke(", 1)[0]
        assert "Résumer le rapport" in bloc_liees
        assert "Lire le rapport" in bloc_liees
        assert "Classer" in bloc_liees
        assert "Résume le rapport ${commandeId}" in bloc_liees
        assert "onclick: () => demarrerResumeRapport(" in bloc_liees
        assert "envoyerMessageAssistant(msg)" in bloc_liees

        # Lire le rapport renvoie le Markdown brut pour rendu via rendreMarkdown
        r_rap = client.get("/api/commandes/ana-pret/rapport", headers=hdrs)
        assert r_rap.status_code == 200
        assert "`hub/ROADMAP.md`" in r_rap.json()["markdown"]


def test_csp_inchangee(env_trone: dict[str, Any]) -> None:
    """La CSP reste strictement identique et appliquée sur toutes les routes, y compris /api/assistant/source."""
    from trone.web.app import creer_app

    assert CSP_POLITIQUE == CSP_ATTENDUE
    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    (cfg.hub / "ok.md").write_text("# ok\n", encoding="utf-8")

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        hdrs = _headers_bearer(cfg)
        for path, h_req in (
            ("/", {"Host": host}),
            ("/static/app.js", {"Host": host}),
            ("/static/style.css", {"Host": host}),
            ("/api/sante", {"Host": host}),
            ("/api/vue", hdrs),
            ("/api/assistant/source?chemin=hub/ok.md", hdrs),
        ):
            r = client.get(path, headers=h_req)
            assert r.status_code == 200, path
            assert r.headers.get("content-security-policy") == CSP_ATTENDUE, path
            assert r.headers.get("x-content-type-options") == "nosniff"
            assert r.headers.get("referrer-policy") == "no-referrer"


def test_service_worker_sans_cache_api(env_trone: dict[str, Any]) -> None:
    """Le service worker a une version incrémentée, ne met jamais /api/ en cache et n'utilise pas la Cache API."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        r_sw = client.get("/sw.js", headers={"Host": host})
        assert r_sw.status_code == 200
        assert r_sw.headers.get("cache-control") == "no-cache"
        code = r_sw.text

    assert "SW_VERSION" in code
    assert "trone-v0.5.1-assistant" in code
    assert 'startsWith("/api/")' in code
    assert 'self.skipWaiting()' in code
    assert 'self.clients.claim()' in code
    for interdit in (r"\bcaches\b", r"\bCacheStorage\b", r"\.open\s*\(", r"\.put\s*\(", r"\.match\s*\("):
        assert not re.search(interdit, code)


def test_assistant_absent_message_clair(env_trone: dict[str, Any]) -> None:
    """Si le paquet assistant est absent, la page affiche un message clair, désactive la saisie et le reste du Trône fonctionne."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    assert not cfg.assistant.exists()

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        r_home = client.get("/", headers={"Host": host})
        assert r_home.status_code == 200
        html = r_home.text
        assert 'data-assistant-disponible="false"' in html
        assert "L'assistant n'est pas disponible sur ce poste." in html
        assert "Le reste du Trône fonctionne normalement." in html

        # Le bandeau indisponible n'est PAS caché et la zone de saisie est désactivée
        bloc_indispo = re.search(r'<div[^>]*id="assistant-indisponible"[^>]*>', html)
        assert bloc_indispo is not None
        assert "hidden" not in bloc_indispo.group(0)

        bloc_saisie = re.search(r'<textarea[^>]*id="assistant-saisie"[^>]*>', html)
        assert bloc_saisie is not None
        assert "disabled" in bloc_saisie.group(0)

        # Le reste du Trône fonctionne normalement
        hdrs = _headers_bearer(cfg)
        r_vue = client.get("/api/vue", headers=hdrs)
        assert r_vue.status_code == 200
        assert r_vue.json()["assistant_disponible"] is False
        assert client.post("/api/idees", json={"texte": "Le Trône marche"}, headers=hdrs).status_code == 201


def _node_binaire() -> str | None:
    return shutil.which("node")


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_rendu_markdown_et_securite_via_node() -> None:
    """Teste en vrai moteur JavaScript (node) le rendu Markdown, les sources et l'absence de liens externes/HTML brut."""
    script = f"""
const assert = require("assert");
const mod = require({str(APP_JS_PATH)!r});

// DOM minimal pur JS pour exécuter rendreMarkdown dans Node
class FakeNode {{
  constructor(nodeType, tagName = null, text = "") {{
    this.nodeType = nodeType;
    this.tagName = tagName;
    this.children = [];
    this.attrs = {{}};
    this.className = "";
    this.listeners = {{}};
    this._text = text;
  }}
  get textContent() {{
    if (this.nodeType === 3) return this._text;
    return this.children.map((c) => c.textContent).join("");
  }}
  set textContent(v) {{
    this._text = String(v);
    this.children = [];
  }}
  appendChild(c) {{
    if (c.nodeType === 11) {{
      this.children.push(...c.children);
      c.children = [];
    }} else {{
      this.children.push(c);
    }}
    return c;
  }}
  setAttribute(k, v) {{ this.attrs[k] = String(v); }}
  addEventListener(ev, fn) {{ this.listeners[ev] = fn; }}
}}
const fakeDoc = {{
  createDocumentFragment: () => new FakeNode(11),
  createElement: (tag) => new FakeNode(1, tag.toUpperCase()),
  createTextNode: (t) => new FakeNode(3, null, String(t)),
}};

function collect(node, pred, out = []) {{
  if (pred(node)) out.push(node);
  for (const c of node.children || []) collect(c, pred, out);
  return out;
}}

const md = [
  "# Titre principal",
  "",
  "Paragraphe avec **gras** et code `hub/ROADMAP.md:12` et `x = 1`.",
  "",
  "- point un `archives/registre/registre.jsonl`",
  "- point deux https://evil.example et [lien](https://evil.example)",
  "",
  "1. premier",
  "2. deuxieme",
  "",
  "```python",
  "def f(): return '<script>alert(1)</script>'",
  "```",
  "",
  "| Col A | Col B |",
  "| --- | --- |",
  "| **val1** | `banc/experiences/exp-1/rapport.md` |",
  "",
  "<script>alert('xss')</script> <div hx-post=\\"/api/ordres\\">piege</div>",
  "Chemins interdits : `hub/../.env` `hub/.git/config` `hub/cle.pem` `hub/jeton` `hub/run.sh` `/etc/passwd`",
].join("\\n");

const sourcesCliquees = [];
const frag = mod.rendreMarkdown(md, {{
  doc: fakeDoc,
  onSource: (chemin, lignes) => sourcesCliquees.push([chemin, lignes]),
}});

assert.strictEqual(collect(frag, (n) => n.tagName === "H1").length, 1);
assert.strictEqual(collect(frag, (n) => n.tagName === "P").length, 2);
assert.strictEqual(collect(frag, (n) => n.tagName === "UL").length, 1);
assert.strictEqual(collect(frag, (n) => n.tagName === "OL").length, 1);
assert.strictEqual(collect(frag, (n) => n.tagName === "PRE").length, 1);
assert.strictEqual(collect(frag, (n) => n.tagName === "TABLE").length, 1);
assert.strictEqual(collect(frag, (n) => n.tagName === "STRONG").length, 2);

// Zéro balise <a>, <script>, <div> créée à partir du texte/liens
assert.strictEqual(collect(frag, (n) => n.tagName === "A").length, 0);
assert.strictEqual(collect(frag, (n) => n.tagName === "SCRIPT").length, 0);

// Les textes hostiles et URLs restent du texte brut
const toutTexte = frag.textContent;
assert(toutTexte.includes("https://evil.example"));
assert(toutTexte.includes("[lien](https://evil.example)"));
assert(toutTexte.includes("<script>alert('xss')</script>"));
assert(toutTexte.includes('hx-post="/api/ordres"'));

// Seules les 3 sources sûres de la carte deviennent des boutons
const btns = collect(frag, (n) => n.tagName === "BUTTON" && n.className === "source-bouton");
assert.deepStrictEqual(
  btns.map((b) => b.attrs["data-source-chemin"]),
  ["hub/ROADMAP.md", "archives/registre/registre.jsonl", "banc/experiences/exp-1/rapport.md"]
);
btns[0].listeners.click();
assert.deepStrictEqual(sourcesCliquees, [["hub/ROADMAP.md", "12"]]);
"""
    node = _node_binaire()
    assert node is not None
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Échec Node Markdown :\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_fusion_flux_et_reprise_via_node() -> None:
    """Teste en vrai moteur JavaScript (node) la fusion du flux, la déduplication au curseur, le découpage par blocs et le backoff."""
    script = f"""
const assert = require("assert");
const mod = require({str(APP_JS_PATH)!r});

let st = mod.creerEtatFlux(0);
assert(st.accuse.length > 0);

// Lot 1 : accuse + 2 lectures + texte partiel
st = mod.fusionnerEvenementsFlux(st, [
  {{ n: 1, type: "accuse", contenu: "Reçu" }},
  {{ n: 2, type: "lecture", contenu: "hub/ROADMAP.md" }},
  {{ n: 3, type: "lecture", contenu: "hub/decisions.md" }},
  {{ n: 4, type: "texte", contenu: "Premier bloc.\\n\\nSecond " }},
], 4, false);

assert.strictEqual(st.curseur, 4);
assert.strictEqual(st.lecturesCount, 2);
assert.strictEqual(st.derniereLecture, "hub/decisions.md");
assert.strictEqual(st.texteFlux, "Premier bloc.\\n\\nSecond ");
assert.strictEqual(st.fini, false);

// Rejeu d'événements déjà vus (n <= 4) -> strictement ignorés (zéro doublon)
st = mod.fusionnerEvenementsFlux(st, [
  {{ n: 3, type: "lecture", contenu: "hub/decisions.md" }},
  {{ n: 4, type: "texte", contenu: "Premier bloc.\\n\\nSecond " }},
  {{ n: 5, type: "texte", contenu: "bloc complet.\\n\\nSuite" }},
  {{ n: 6, type: "propositions", contenu: [{{ type: "idee", texte: "Idée test" }}] }},
  {{ n: 7, type: "fin", contenu: "" }},
], 7, true);

assert.strictEqual(st.curseur, 7);
assert.strictEqual(st.lecturesCount, 2);
assert.strictEqual(st.texteFlux, "Premier bloc.\\n\\nSecond bloc complet.\\n\\nSuite");
assert.strictEqual(st.propositions.length, 1);
assert.strictEqual(st.fini, true);
assert.strictEqual(st.etat, "fini");

// Découpage par blocs complets pour aria-live="polite" (pas par mot)
const dec = mod.extraireBlocsComplets(st.texteFlux);
assert.deepStrictEqual(dec.blocs, ["Premier bloc.", "Second bloc complet."]);
assert.strictEqual(dec.reste, "Suite");

// Cadence visible, page cachée et attente croissante jusqu'à 5 s
assert.strictEqual(mod.calculerDelaiReprise(0, false), 300);
assert.strictEqual(mod.calculerDelaiReprise(0, true), 2000);
assert.strictEqual(mod.calculerDelaiReprise(1, false), 600);
assert.strictEqual(mod.calculerDelaiReprise(2, false), 1200);
assert.strictEqual(mod.calculerDelaiReprise(3, false), 2400);
assert.strictEqual(mod.calculerDelaiReprise(4, false), 4800);
assert.strictEqual(mod.calculerDelaiReprise(5, false), 5000);
assert.strictEqual(mod.calculerDelaiReprise(10, false), 5000);
"""
    node = _node_binaire()
    assert node is not None
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Échec Node Flux :\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"


HARNAIS_JS_PATH = RACINE_DEPOT / "tests" / "harnais_dom_assistant.js"


def _executer_node(script: str) -> None:
    node = _node_binaire()
    assert node is not None
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Échec Node :\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_double_entree_un_seul_tour() -> None:
    """Double Entrée, Entrée+clic, exemples et Résumer le rapport partagent un verrou ; texte rendu en cas d'échec."""
    script = f"""
const assert = require("assert");
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});

(async () => {{
  let resoudrePost = null;
  let posts = 0;
  let echouerProchainPost = false;

  const h = creerHarnais({{
    fetchHandler(req) {{
      if (req.url === "/api/assistant/tours" && req.method === "POST") {{
        posts += 1;
        if (echouerProchainPost) {{
          echouerProchainPost = false;
          return {{ status: 502, json: {{ code: "ERREUR_ASSISTANT", message: "Serveur occupé" }} }};
        }}
        return new Promise((resolve) => {{
          resoudrePost = () => resolve({{ status: 201, json: {{ conversation_id: "conv-1", tour_id: "tour-1" }} }});
        }});
      }}
      if (req.url.includes("/evenements")) {{
        return {{ status: 200, json: {{ evenements: [{{ n: 1, type: "accuse", contenu: "Reçu" }}], curseur: 1, fini: false }} }};
      }}
    }},
  }});

  await h.viderMicrotaches();
  const saisie = h.document.getElementById("assistant-saisie");
  const btnEnvoyer = h.document.getElementById("assistant-envoyer");
  const form = h.document.getElementById("assistant-formulaire");
  const exemple = h.document.querySelector(".assistant-exemple");

  // 1. Double Entrée rapide + submit avant le retour du serveur -> 1 seul POST
  saisie.value = "Première question importante";
  saisie.dispatchEvent({{ type: "keydown", key: "Enter", shiftKey: false, isComposing: false }});
  saisie.value = "Deuxième frappe avant retour";
  saisie.dispatchEvent({{ type: "keydown", key: "Enter", shiftKey: false, isComposing: false }});
  form.dispatchEvent({{ type: "submit" }});

  assert.strictEqual(posts, 1, "Deux pressions rapides sur Entrée ne doivent créer qu'un seul tour");
  assert.strictEqual(btnEnvoyer.disabled, true, "Le bouton Envoyer doit être verrouillé pendant la requête");
  assert.strictEqual(exemple.disabled, true, "Les exemples doivent être verrouillés pendant la requête");

  resoudrePost();
  await h.viderMicrotaches();

  // 2. Nouveau + échec réseau : le texte saisi doit être rendu à Massi et le verrou libéré
  h.document.getElementById("assistant-btn-nouveau").click();
  await h.viderMicrotaches();
  echouerProchainPost = true;
  saisie.value = "Question à ne pas perdre";
  saisie.dispatchEvent({{ type: "keydown", key: "Enter", shiftKey: false, isComposing: false }});
  await h.viderMicrotaches();

  assert.strictEqual(saisie.value, "Question à ne pas perdre", "Le texte saisi doit être rendu en cas d'échec");
  assert.strictEqual(btnEnvoyer.disabled, false, "Le verrou doit être libéré après échec");
  assert.strictEqual(exemple.disabled, false, "Les exemples doivent être réactivés après échec");
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_reprise_relit_depuis_zero() -> None:
    """`sessionStorage` ne conserve que conversation_id et tour_id (jamais curseur) et la reprise relit depuis `apres=0`."""
    script = f"""
const assert = require("assert");
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});

(async () => {{
  const appelsEv = [];
  const h = creerHarnais({{
    sessionInitiale: {{ conversation_id: "conv-rep", tour_id: "tour-rep", curseur: 42 }},
    fetchHandler(req) {{
      if (req.url === "/api/assistant/conversations/conv-rep") {{
        return {{
          status: 200,
          json: {{
            conversation: {{
              conversation_id: "conv-rep",
              tour_actif: "tour-rep",
              tours: [{{ tour_id: "tour-rep", question: "Reprise ?", etat: "en_cours" }}],
              commandes: [],
            }},
          }},
        }};
      }}
      if (req.url.includes("/evenements")) {{
        appelsEv.push(req.url);
        return {{
          status: 200,
          json: {{
            evenements: [
              {{ n: 1, type: "lecture", contenu: "hub/ROADMAP.md" }},
              {{ n: 2, type: "texte", contenu: "Début conservé après rechargement." }},
            ],
            curseur: 2,
            fini: false,
          }},
        }};
      }}
    }},
  }});

  await h.viderMicrotaches();

  assert(appelsEv.length >= 1, "Le lecteur de reprise doit interroger les événements");
  assert(
    appelsEv[0].endsWith("?apres=0"),
    `La reprise doit relire depuis apres=0 (reçu ${{appelsEv[0]}})`
  );

  // Vérifie que sessionStorage ne contient QUE conversation_id et tour_id (pas de curseur)
  const stocke = JSON.parse(h.sessionStorage.getItem("trone.assistant.session"));
  assert.deepStrictEqual(Object.keys(stocke).sort(), ["conversation_id", "tour_id"]);
  assert.strictEqual(stocke.conversation_id, "conv-rep");
  assert.strictEqual(stocke.tour_id, "tour-rep");
  assert.strictEqual("curseur" in stocke, false);

  // Le texte et la lecture antérieurs sont bien présents dans le DOM
  const texteDom = h.document.getElementById("assistant-messages").textContent;
  assert(texteDom.includes("Début conservé après rechargement."));
  assert(texteDom.includes("1 fichier lu"));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_un_seul_lecteur() -> None:
    """Un seul lecteur actif par tour, même avec reprise/visibilité ; cadence ralentie à 2 s page cachée et reprise immédiate."""
    script = f"""
const assert = require("assert");
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});

(async () => {{
  const appelsEv = [];
  const h = creerHarnais({{
    sessionInitiale: {{ conversation_id: "conv-u", tour_id: "tour-u" }},
    fetchHandler(req) {{
      if (req.url === "/api/assistant/conversations/conv-u") {{
        return {{
          status: 200,
          json: {{
            conversation: {{
              conversation_id: "conv-u",
              tour_actif: "tour-u",
              tours: [{{ tour_id: "tour-u", question: "Test lecteur", etat: "en_cours" }}],
              commandes: [],
            }},
          }},
        }};
      }}
      if (req.url.includes("/evenements")) {{
        appelsEv.push(req.url);
        return {{
          status: 200,
          json: {{ evenements: [], curseur: 0, fini: false }},
        }};
      }}
    }},
  }});

  await h.viderMicrotaches(12);
  // Ouvrir le panneau ne doit pas lancer un second lecteur
  h.document.getElementById("ouvrir-assistant-centre").click();
  await h.viderMicrotaches(12);
  assert.strictEqual(appelsEv.length, 1, "Un seul appel initial attendu");

  // En mode visible : 300 ms -> exactement 1 appel supplémentaire (pas 2)
  await h.avancerTemps(300);
  assert.strictEqual(appelsEv.length, 2, "Exactement 1 lecteur doit sonder à 300 ms");

  // Page cachée : cadence passe à 2000 ms (rien à 300 ms ni 1000 ms, 1 appel à 2000 ms)
  h.document.hidden = true;
  await h.avancerTemps(300);
  const apresPassageCache = appelsEv.length;
  await h.avancerTemps(1000);
  assert.strictEqual(appelsEv.length, apresPassageCache, "Aucun sondage rapide quand la page est cachée");
  await h.avancerTemps(1000);
  assert.strictEqual(appelsEv.length, apresPassageCache + 1, "Un seul sondage au bout de 2000 ms");

  // Retour au premier plan (visibilitychange) -> reprise immédiate
  const avantRetour = appelsEv.length;
  h.document.hidden = false;
  h.document.dispatchEvent({{ type: "visibilitychange" }});
  await h.viderMicrotaches(8);
  assert.strictEqual(appelsEv.length, avantRetour + 1, "visibilitychange doit sonder immédiatement");
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_plein_ecran_inert_et_focus() -> None:
    """Sous 800 px : fond inert, role=dialog, aria-modal=true et piège Tab ; au-dessus : complementary non modal."""
    script = f"""
const assert = require("assert");
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});

(async () => {{
  // 1. Petit écran (700 px)
  const h = creerHarnais({{ largeur: 700 }});
  await h.viderMicrotaches();
  const cadre = h.document.querySelector(".cadre");
  const panneau = h.document.getElementById("panneau-assistant");
  const btnOuvrir = h.document.getElementById("ouvrir-assistant-centre");
  const btnHistorique = h.document.getElementById("assistant-btn-historique");
  const btnEnvoyer = h.document.getElementById("assistant-envoyer");

  btnOuvrir.focus();
  btnOuvrir.click();
  await h.viderMicrotaches();

  assert.strictEqual(panneau.hidden, false);
  assert.strictEqual(panneau.getAttribute("role"), "dialog");
  assert.strictEqual(panneau.getAttribute("aria-modal"), "true");
  assert.strictEqual(cadre.inert, true);

  // Piège Tab : depuis le dernier élément focusable -> boucle vers le premier ; Maj+Tab -> boucle vers le dernier
  btnEnvoyer.focus();
  panneau.dispatchEvent({{ type: "keydown", key: "Tab", shiftKey: false }});
  assert.strictEqual(h.document.activeElement, btnHistorique, "Tab depuis le dernier contrôle doit revenir au premier");

  btnHistorique.focus();
  panneau.dispatchEvent({{ type: "keydown", key: "Tab", shiftKey: true }});
  assert.strictEqual(h.document.activeElement, btnEnvoyer, "Maj+Tab depuis le premier contrôle doit aller au dernier");

  // Échap ferme, lève inert et rend le focus au déclencheur
  h.document.dispatchEvent({{ type: "keydown", key: "Escape" }});
  await h.viderMicrotaches();
  assert.strictEqual(panneau.hidden, true);
  assert.strictEqual(cadre.inert, false);
  assert.strictEqual(panneau.getAttribute("role"), "complementary");
  assert.strictEqual(panneau.getAttribute("aria-modal"), null);
  assert.strictEqual(h.document.activeElement, btnOuvrir);

  // 2. Grand écran (1280 px) -> reste complementary non modal et fond non inert
  const hDesktop = creerHarnais({{ largeur: 1280 }});
  await hDesktop.viderMicrotaches();
  hDesktop.document.getElementById("ouvrir-assistant-centre").click();
  await hDesktop.viderMicrotaches();
  const pDesk = hDesktop.document.getElementById("panneau-assistant");
  assert.strictEqual(pDesk.getAttribute("role"), "complementary");
  assert.strictEqual(pDesk.getAttribute("aria-modal"), null);
  assert.strictEqual(hDesktop.document.querySelector(".cadre").inert, false);
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_plan_etude_defilement_avant_validation() -> None:
    """« Valider le plan d'étude » reste désactivé tant que le plan n'a pas défilé jusqu'au bout, ou actif aussitôt s'il tient à l'écran."""
    script = f"""
const assert = require("assert");
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});

(async () => {{
  const h = creerHarnais({{
    sessionInitiale: {{ conversation_id: "conv-plan", tour_id: null }},
    fetchHandler(req) {{
      if (req.url === "/api/assistant/conversations/conv-plan") {{
        return {{
          status: 200,
          json: {{
            conversation: {{
              conversation_id: "conv-plan",
              tour_actif: null,
              tours: [],
              commandes: [{{
                id: "etu-1",
                titre: "Étude cache",
                depot: "trone",
                nature: "etude",
                etat: "etude_plan_propose",
                revision: 2,
                classee: false,
              }}],
            }},
          }},
        }};
      }}
      if (req.url === "/api/commandes/etu-1") {{
        return {{
          status: 200,
          json: {{
            commande: {{
              id: "etu-1",
              titre: "Étude cache",
              depot: "trone",
              nature: "etude",
              etat: "etude_plan_propose",
              revision: 2,
              plan_etude_markdown: "# Plan\\n\\n```bash\\necho une_ligne_tres_longue_sans_coupure\\n```\\n",
            }},
          }},
        }};
      }}
    }},
  }});

  await h.viderMicrotaches(12);
  // 1. Plan qui déborde : bouton désactivé avant défilement, actif une fois en bas
  const origCreate = h.document.createElement.bind(h.document);
  let simulerLong = true;
  h.document.createElement = (tag) => {{
    const el = origCreate(tag);
    const origSetAttr = el.setAttribute.bind(el);
    el.setAttribute = (k, v) => {{
      origSetAttr(k, v);
      if (k === "class" && String(v).includes("vue-plan-corps")) {{
        el.clientHeight = 300;
        el.scrollHeight = simulerLong ? 900 : 200;
        el.scrollTop = 0;
      }}
    }};
    return el;
  }};

  const btnPlan = h.document.querySelector(".carte-commande-liee button");
  assert(btnPlan, "Le bouton Voir le plan d'étude doit être rendu");
  btnPlan.click();
  await h.viderMicrotaches(12);

  const panneauPal = h.document.getElementById("palette-panneau");
  const corpsPlan = panneauPal.querySelector(".vue-plan-corps");
  assert(corpsPlan, "Le plan d'étude doit avoir un conteneur scrollable .vue-plan-corps");
  const btnValider = panneauPal.querySelectorAll("button").find((b) => b.textContent.includes("Valider le plan d'étude"));
  assert(btnValider, "Le bouton Valider le plan d'étude doit exister");
  assert.strictEqual(btnValider.disabled, true, "Désactivé avant défilement jusqu'en bas");

  // Défilement partiel -> toujours désactivé
  corpsPlan.scrollTop = 200;
  corpsPlan.dispatchEvent({{ type: "scroll" }});
  assert.strictEqual(btnValider.disabled, true, "Toujours désactivé au milieu du plan");

  // Défilement jusqu'au bout -> activé
  corpsPlan.scrollTop = 600;
  corpsPlan.dispatchEvent({{ type: "scroll" }});
  assert.strictEqual(btnValider.disabled, false, "Activé après défilement jusqu'à la fin");

  // 2. Plan court qui tient entièrement à l'écran -> actif immédiatement
  simulerLong = false;
  btnPlan.click();
  await h.viderMicrotaches(12);
  const btnValider2 = h.document
    .getElementById("palette-panneau")
    .querySelectorAll("button")
    .find((b) => b.textContent.includes("Valider le plan d'étude"));
  assert.strictEqual(btnValider2.disabled, false, "Activé tout de suite si le plan tient entièrement à l'écran");
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_aucun_etat_brut_affiche() -> None:
    """Aucun état brut (`spec_en_cours`, `echec`, `etude_plan_propose`, …) n'est affiché ; la carte de proposition montre l'état actuel de sa commande."""
    script = f"""
const assert = require("assert");
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});

(async () => {{
  const h = creerHarnais({{
    sessionInitiale: {{ conversation_id: "conv-etats", tour_id: null }},
    fetchHandler(req) {{
      if (req.url === "/api/assistant/conversations/conv-etats") {{
        return {{
          status: 200,
          json: {{
            conversation: {{
              conversation_id: "conv-etats",
              tour_actif: null,
              tours: [{{
                tour_id: "tour-1",
                question: "Lance la commande",
                reponse: "Proposition prête.",
                etat: "fini",
                propositions: [{{
                  type: "commande",
                  depot: "trone",
                  titre: "Corriger le tri",
                  texte: "Détails",
                }}],
                actions: {{
                  "0": {{
                    index: 0,
                    resultat: {{
                      type: "commande",
                      id: "cmd-001",
                      commande_id: "cmd-001",
                      etat: "spec_en_cours",
                    }},
                  }},
                }},
              }}],
              commandes: [
                {{ id: "cmd-001", titre: "Corriger le tri", depot: "trone", nature: "modification", etat: "livree", classee: false, revision: 3 }},
                {{ id: "cmd-002", titre: "Analyse ko", depot: "trone", nature: "analyse", etat: "echec", classee: false, revision: 1 }},
                {{ id: "etu-003", titre: "Étude cache", depot: "trone", nature: "etude", etat: "etude_plan_propose", classee: false, revision: 2 }},
                {{ id: "cmd-004", titre: "Spec en route", depot: "trone", nature: "modification", etat: "spec_en_cours", classee: false, revision: 1 }},
              ],
            }},
          }},
        }};
      }}
      if (req.url === "/api/commandes/etu-003") {{
        return {{
          status: 200,
          json: {{
            commande: {{
              id: "etu-003",
              titre: "Étude cache",
              depot: "trone",
              nature: "etude",
              etat: "etude_plan_propose",
              revision: 2,
              plan_etude_markdown: "# Plan\\n\\n- Étape 1\\n",
            }},
          }},
        }};
      }}
    }},
  }});

  await h.viderMicrotaches(12);

  const texteMessages = h.document.getElementById("assistant-messages").textContent;
  const texteCommandes = h.document.getElementById("assistant-commandes-liees").textContent;

  // La carte de proposition exécutée montre l'état ACTUEL de cmd-001 ("livrée"), pas celui du clic ("spec_en_cours")
  assert(texteMessages.includes("livrée"), `La carte proposition doit montrer l'état actuel 'livrée' (reçu: ${{texteMessages}})`);
  assert(!texteMessages.includes("spec_en_cours"), "Aucun état brut dans les cartes de propositions");

  // Aucun état brut dans les commandes liées
  for (const brut of ["spec_en_cours", "echec", "etude_plan_propose", "analyse_en_cours", "rapport_pret"]) {{
    assert(!texteCommandes.includes(brut), `État brut ${{brut}} affiché dans les commandes liées : ${{texteCommandes}}`);
  }}
  assert(texteCommandes.includes("en échec"));
  assert(texteCommandes.includes("spec en cours"));
  assert(texteCommandes.toLowerCase().includes("plan d'étude à valider"));

  // Ouvre aussi le plan d'étude et vérifie l'absence d'état brut dans les métadonnées
  const btnPlan = h.document.querySelector('[data-commande-id="etu-003"] button');
  btnPlan.click();
  await h.viderMicrotaches(12);
  const textePlan = h.document.getElementById("palette-panneau").textContent;
  assert(!textePlan.includes("etude_plan_propose"), `État brut dans la vue plan : ${{textePlan}}`);
  assert(textePlan.toLowerCase().includes("plan d'étude à valider"));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


def test_css_saisie_en_bas_listes_plan_et_tableaux(env_trone: dict[str, Any]) -> None:
    """Vérifie les corrections CSS vues dans Chrome : saisie collée en bas, listes normales, wrap plan, tableaux étroits."""
    css = (RACINE_DEPOT / "src" / "trone" / "web" / "static" / "style.css").read_text(encoding="utf-8")

    # 10. Panneau en flex colonne + fil qui prend l'espace restant -> saisie toujours en bas
    bloc_panneau = css.split(".panneau-assistant {", 1)[1].split("}", 1)[0]
    assert "display: flex;" in bloc_panneau
    assert "flex-direction: column;" in bloc_panneau
    bloc_fil = css.split(".assistant-fil {", 1)[1].split("}", 1)[0]
    assert "flex: 1" in bloc_fil
    assert "min-height: 0" in bloc_fil

    # 11. .palette li ne doit plus cibler les listes Markdown .md-liste dans plan/rapport
    assert ".palette li {" not in css
    assert "list-style-type: disc" in css
    assert "list-style-type: decimal" in css

    # 12. Blocs de code du plan d'étude reviennent à la ligne
    assert ".vue-plan-etude .md-code-bloc" in css
    bloc_plan_code = css.split(".vue-plan-etude .md-code-bloc", 1)[1].split("}", 1)[0]
    assert "white-space: pre-wrap" in bloc_plan_code

    # 13. Tableaux étroits : pas de coupure au milieu d'un mot ordinaire, défilement horizontal
    bloc_td = css.split(".md-table th,\n.md-table td {", 1)[1].split("}", 1)[0]
    assert "word-break: normal" in bloc_td
    assert "overflow-wrap: normal" in bloc_td


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_chemins_code_coupes_apres_slash_et_ligne_montree() -> None:
    """`code/<depot>/...:12-20` est reconnu comme source, les chemins insèrent `<wbr>` après `/`, et la ligne citée est marquée."""
    script = f"""
const assert = require("assert");
const mod = require({str(APP_JS_PATH)!r});
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});

// 1. Reconnaissance de code/<depot>/...:12-20 et rejet de code/seul.py
assert.deepStrictEqual(
  mod.estCheminSourceCarte("code/trone/src/trone/web/app.py:12-20"),
  {{ chemin: "code/trone/src/trone/web/app.py", lignes: "12-20" }}
);
assert.strictEqual(mod.estCheminSourceCarte("code/app.py"), null);
assert.strictEqual(mod.estCheminSourceCarte("code/trone/.env"), null);
assert.strictEqual(mod.estCheminSourceCarte("code/trone/JETON.txt"), null);

(async () => {{
  const h = creerHarnais({{
    fetchHandler(req) {{
      if (req.url.startsWith("/api/assistant/source?")) {{
        return {{
          status: 200,
          json: {{
            chemin: "code/trone/src/app.py",
            racine: "code",
            taille: 120,
            ligne_debut: 2,
            ligne_fin: 3,
            contenu: "ligne 1\\nligne 2 cible\\nligne 3 cible\\nligne 4\\n",
          }},
        }};
      }}
    }},
  }});
  await h.viderMicrotaches();

  // Rendu Markdown avec un chemin code/ et un tableau
  const frag = mod.rendreMarkdown(
    "| Fichier | Note |\\n| --- | --- |\\n| `code/trone/src/app.py:2-3` | motordinaire |\\n",
    {{ doc: h.document, onSource: () => {{}} }}
  );
  const wbrs = [];
  (function marcher(n) {{
    if (n.tagName === "WBR") wbrs.push(n);
    for (const c of n.children || []) marcher(c);
  }})(frag);
  assert(wbrs.length >= 3, "Les chemins en code doivent insérer des <wbr> après /");
  assert(frag.textContent.includes("code/trone/src/app.py:2-3"), "textContent du chemin reste intact");

  // Clique sur une source citée dans une conversation -> la vue source affiche et surligne les lignes 2-3
  const h2 = creerHarnais({{
    sessionInitiale: {{ conversation_id: "conv-src", tour_id: null }},
    fetchHandler(req) {{
      if (req.url === "/api/assistant/conversations/conv-src") {{
        return {{
          status: 200,
          json: {{
            conversation: {{
              conversation_id: "conv-src",
              tour_actif: null,
              tours: [{{
                tour_id: "tour-1",
                question: "Montre la ligne",
                reponse: "Voir `code/trone/src/app.py:2-3`.",
                etat: "fini",
                propositions: [],
                actions: {{}},
              }}],
              commandes: [],
            }},
          }},
        }};
      }}
      if (req.url.startsWith("/api/assistant/source?")) {{
        return {{
          status: 200,
          json: {{
            chemin: "code/trone/src/app.py",
            racine: "code",
            taille: 120,
            ligne_debut: 2,
            ligne_fin: 3,
            contenu: "ligne 1\\nligne 2 cible\\nligne 3 cible\\nligne 4\\n",
          }},
        }};
      }}
    }},
  }});
  await h2.viderMicrotaches();
  const btnSrc = h2.document.querySelector(".source-bouton");
  assert(btnSrc, "Le bouton source code/trone/src/app.py:2-3 doit être rendu");
  btnSrc.click();
  await h2.viderMicrotaches();
  const cibles = h2.document.getElementById("palette-panneau").querySelectorAll(".source-ligne-cible");
  assert.strictEqual(cibles.length, 2, "Les lignes 2 et 3 doivent être mises en évidence");
  assert.deepStrictEqual(cibles.map((c) => c.dataset.ligne), ["2", "3"]);
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


_ROUTES_CONVERSATIONS_JS = """
const assert = require("assert");
const conv = (id, tour) => ({ status: 200, json: { conversation: {
  conversation_id: id, tour_actif: tour, commandes: [],
  tours: [{ tour_id: "t-" + id, question: "Question " + id, reponse: "Reponse " + id, etat: "fini", propositions: [] }]
    .concat(tour ? [{ tour_id: tour, question: "En cours", etat: "en_cours" }] : []),
} } });
"""


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_nouveau_pendant_un_envoi_ignore_le_retour() -> None:
    """« Nouveau » pendant un envoi : le retour ne ramène pas l'ancienne conversation et le verrou suit la nouvelle."""
    script = _ROUTES_CONVERSATIONS_JS + f"""
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});
(async () => {{
  const retours = [];
  const lus = [];
  const h = creerHarnais({{ fetchHandler(req) {{
    if (req.url === "/api/assistant/tours") return new Promise((r) => retours.push(r));
    if (req.url.includes("/evenements")) {{
      lus.push(req.url);
      return {{ status: 200, json: {{ evenements: [], curseur: 0, fini: false }} }};
    }}
  }} }});
  await h.viderMicrotaches();
  const saisie = h.document.getElementById("assistant-saisie");
  const envoyer = h.document.getElementById("assistant-envoyer");
  const entree = () => saisie.dispatchEvent({{ type: "keydown", key: "Enter", shiftKey: false, isComposing: false }});

  saisie.value = "Ancienne"; entree();
  h.document.getElementById("assistant-btn-nouveau").click();
  saisie.value = "Nouvelle"; entree();
  assert.strictEqual(retours.length, 2);

  retours[0]({{ status: 201, json: {{ conversation_id: "conv-a", tour_id: "tour-a" }} }});
  await h.viderMicrotaches();
  assert.strictEqual(lus.length, 0, "le retour perime ne demarre aucun lecteur");
  assert.strictEqual(envoyer.disabled, true, "le retour perime ne libere pas le verrou du nouvel envoi");

  retours[1]({{ status: 201, json: {{ conversation_id: "conv-b", tour_id: "tour-b" }} }});
  await h.viderMicrotaches();
  assert.ok(lus.length >= 1 && lus.every((u) => u.includes("conv-b")), String(lus));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


@pytest.mark.skipif(_node_binaire() is None, reason="Moteur JavaScript node indisponible sans installation")
def test_js_changer_de_conversation_pendant_un_tour() -> None:
    """Rechargement de la même conversation : le tour en cours reste à l'écran. Reprise sans second lecteur."""
    script = _ROUTES_CONVERSATIONS_JS + f"""
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});
(async () => {{
  const lus = [];
  const h = creerHarnais({{
    sessionInitiale: {{ conversation_id: "conv-a", tour_id: "tour-a" }},
    fetchHandler(req) {{
      if (req.url === "/api/assistant/conversations") return {{ status: 200, json: {{ conversations: [
        {{ conversation_id: "conv-a", titre: "A" }}, {{ conversation_id: "conv-b", titre: "B" }} ] }} }};
      if (req.url === "/api/assistant/conversations/conv-a") return conv("conv-a", "tour-a");
      if (req.url === "/api/assistant/conversations/conv-b") return conv("conv-b", null);
      if (req.url.includes("/evenements")) {{
        lus.push(req.url);
        return {{ status: 200, json: {{ evenements: [], curseur: 0, fini: false }} }};
      }}
    }},
  }});
  await h.viderMicrotaches();
  const actifs = () => h.document.querySelectorAll(".assistant-tour-actif").length;
  const choisir = async (i) => {{
    h.document.getElementById("assistant-btn-historique").click();
    await h.viderMicrotaches();
    h.document.querySelectorAll(".assistant-hist-item")[i].click();
    await h.viderMicrotaches();
  }};
  assert.strictEqual(actifs(), 1);
  await choisir(0);
  assert.strictEqual(actifs(), 1, "recharger A garde son tour en cours a l'ecran");

  await choisir(1);
  assert.strictEqual(actifs(), 0, "B n'affiche pas le tour de A");
  assert.strictEqual(h.document.getElementById("assistant-envoyer").disabled, false, "on peut ecrire dans B");
  const avant = lus.length;
  await h.avancerTemps(3000);
  assert.strictEqual(lus.length, avant, "le tour de A n'est plus lu a l'ecran");
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    _executer_node(script)


def test_validation_du_plan_toujours_soumise_a_la_lecture() -> None:
    """Après un échec, le bouton repasse par la règle de lecture : jamais réactivé directement."""
    source = (RACINE_DEPOT / "src" / "trone" / "web" / "static" / "app.js").read_text(encoding="utf-8")
    assert "btnValider.disabled = false" not in source
