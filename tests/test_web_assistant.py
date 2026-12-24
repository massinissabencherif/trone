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
    assert "trone-v0.4-assistant" in code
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
