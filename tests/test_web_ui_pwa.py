"""Tests TDD de la page unique, des fragments htmx, de la PWA et de `trone start`."""

from __future__ import annotations

import hashlib
import re
import socket
import struct
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from tests.conftest import creer_experience, git
from trone import __main__ as cli
from trone import noyau
from trone.noyau.signature import SignataireCleFichier

HTMX_SHA256_ATTENDU = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"


def _port_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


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


def test_page_unique_ordre_sections_cartes_etats_et_actions_htmx(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    # Deux cartes sur la même cartouche :
    # 1) exp-ok-recente (a_decider, tests_du_challenger=True)
    # 2) exp-obsolete (v1 -> v2 alors que le champion actuel sera v2 ? Faisons 2 cas clairs :)
    # Crée d'abord une expérience v1 -> v2 et une expérience v2 -> v3, puis promeut v1 -> v2
    # non : faisons d'abord 2 cartes a_decider sur tests-python + une carte déjà champion / obsolète :
    creer_experience(
        env_trone["labo"],
        "exp-ancienne",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T01:00:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-recente",
        champion_depot=depot,
        champion_sha=v2,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T02:00:00+01:00",
        tests_du_challenger=True,
    )
    # Définit le champion actuel de tests-python à v2 :
    # -> exp-recente est 'a_decider' (champion_teste == v2 == champion_actuel)
    # -> exp-ancienne est 'deja_champion' (challenger == v2 == champion_actuel)
    # Et ajoutons une 3e carte avec champion_teste=v1, challenger=v3 -> 'obsolete' !
    creer_experience(
        env_trone["labo"],
        "exp-obsolete",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T01:30:00+01:00",
    )
    cfg.champions_dossier.mkdir(parents=True, exist_ok=True)
    (cfg.champions_dossier / "tests-python.toml").write_text(
        f'variante = "{depot}@{v2}"\ndefini_le = "2026-12-18T01:15:00+01:00"\nexperience = "exp-init"\n',
        encoding="utf-8",
    )

    signataire = SignataireCleFichier(env_trone["cle_privee"])
    app = creer_app(cfg, signataire=signataire)

    with TestClient(app, base_url=cfg.url_base) as client:
        resp = client.get("/", headers={"Host": host})
        assert resp.status_code == 200
        html = resp.text

        # Ordre exact des sections (section 2)
        marqueurs = [
            'id="zone-brief"',
            'id="zone-idees"',
            'id="zone-approbations"',
            'id="zone-avancement"',
            'id="zone-ordres"',
            'id="zone-catalogue"',
            'id="zone-archives"',
        ]
        positions = [html.index(m) for m in marqueurs]
        assert positions == sorted(positions), f"Ordre des sections incorrect : {positions}"

        # Éléments clés présents
        assert "Trône de la Forge" in html
        assert "every 10s" in html
        assert "Pose ton doigt sur Touch ID" in html
        assert "Activer les notifications" in html
        assert "3 cartes (1 cartouche)" in html
        assert "exp-recente" in html
        assert "exp-obsolete" in html
        assert "exp-ancienne" in html
        # Bandeau tests_du_challenger sur exp-recente
        assert "tests du challenger" in html.lower() or "proviennent du challenger" in html.lower()
        # Plus anciennes sur la même cartouche repliées dans <details>
        assert "plus ancienne" in html.lower()
        # Motif pré-rempli "remplacée" sur la carte obsolète
        assert 'value="remplacée"' in html
        # Bouton Promouvoir désactivé sur la carte obsolète
        bloc_obsolete = html.split('data-carte-id="exp-obsolete"', 1)[1].split("</article>", 1)[0]
        assert "disabled" in bloc_obsolete
        # Bouton Promouvoir activé sur la carte à décider
        bloc_recente = html.split('data-carte-id="exp-recente"', 1)[1].split("</article>", 1)[0]
        assert "Promouvoir · Touch ID" in bloc_recente
        assert "disabled" not in bloc_recente
        # Carte déjà champion : seul Classer est proposé
        bloc_deja = html.split('data-carte-id="exp-ancienne"', 1)[1].split("</article>", 1)[0]
        assert "Classer" in bloc_deja
        assert "Promouvoir · Touch ID" not in bloc_deja
        # Formulaire de promotion envoie champion_attendu
        assert f'name="champion_attendu" value="{v2}"' in html

        csrf = _extraire_csrf(html)
        hdrs_nav = _headers_nav(cfg, csrf)

        # Action htmx : noter une idée puis la retenir
        r_idee = client.post("/actions/idees", data={"texte": "Nouvelle idée web"}, headers=hdrs_nav)
        assert r_idee.status_code == 200
        assert "Nouvelle idée web" in r_idee.text
        liste_idees = noyau.idees(cfg)
        assert len(liste_idees) == 1
        iid = liste_idees[0]["id"]

        r_ret = client.post(f"/actions/idees/{iid}", data={"etat": "retenue"}, headers=hdrs_nav)
        assert r_ret.status_code == 200
        assert "retenue" in r_ret.text.lower()

        # Action htmx : refuser la carte obsolète
        r_ref = client.post(
            "/actions/approbations/exp-obsolete/refuser",
            data={"motif": "remplacée"},
            headers=hdrs_nav,
        )
        assert r_ref.status_code == 200
        assert 'data-carte-id="exp-obsolete"' not in r_ref.text

        # Action htmx : promouvoir la carte récente
        r_prom = client.post(
            "/actions/approbations/exp-recente/promouvoir",
            data={"champion_attendu": v2},
            headers=hdrs_nav,
        )
        assert r_prom.status_code == 200
        assert 'data-carte-id="exp-recente"' not in r_prom.text

        # Fragment catalogue
        r_cat = client.get(
            "/fragments/catalogue",
            params={"q": "vps"},
            headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
        )
        assert r_cat.status_code == 200
        assert "mon-outil" in r_cat.text

        # Fragment archives montre les entrées non commitées + bouton Enregistrer · Touch ID
        r_arch = client.get(
            "/fragments/archives",
            headers={"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf},
        )
        assert r_arch.status_code == 200
        assert "Enregistrer" in r_arch.text

        # Si le remote échoue -> envoi en attente + [Réessayer l'envoi]
        git(env_trone["archives"], "remote", "set-url", "origin", str(env_trone["tmp_path"] / "inexistant.git"))
        r_enr = client.post("/actions/archives/enregistrer", headers=hdrs_nav)
        assert r_enr.status_code == 200
        assert "envoi en attente" in r_enr.text.lower()
        assert "Réessayer" in r_enr.text

        # Rétablit le remote puis [Réessayer l'envoi] réussit sans recommiter
        git(env_trone["archives"], "remote", "set-url", "origin", str(env_trone["remote"]))
        r_env = client.post("/actions/archives/envoyer", headers=hdrs_nav)
        assert r_env.status_code == 200
        assert "Envoi réussi" in r_env.text

        # Action htmx : lancer un ordre invalide renvoie un message d'erreur clair dans le fragment
        r_ord_err = client.post("/actions/ordres", data={"type": "inconnu"}, headers=hdrs_nav)
        assert r_ord_err.status_code == 200
        assert "ORDRE_INCONNU" in r_ord_err.text


def test_pwa_manifeste_icones_png_sw_et_statiques(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        # Manifeste
        r_man = client.get("/manifest.webmanifest", headers={"Host": host})
        assert r_man.status_code == 200
        assert "application/manifest+json" in r_man.headers["content-type"]
        manifest = r_man.json()
        assert manifest["name"] == "Trône de la Forge"
        assert manifest["display"] == "standalone"
        assert manifest["start_url"] == "/"
        assert any(ic.get("sizes") == "192x192" for ic in manifest["icons"])
        assert any(ic.get("sizes") == "512x512" for ic in manifest["icons"])

        # Icônes PNG 192 et 512 (générées en stdlib, vérifiées par en-tête PNG IHDR)
        for taille in (192, 512):
            for url in (f"/static/icon-{taille}.png", f"/icon-{taille}.png"):
                r_ic = client.get(url, headers={"Host": host})
                assert r_ic.status_code == 200
                assert r_ic.headers["content-type"] == "image/png"
                data = r_ic.content
                assert data[:8] == b"\x89PNG\r\n\x1a\n"
                largeur, hauteur = struct.unpack(">II", data[16:24])
                assert (largeur, hauteur) == (taille, taille)

        # Service worker
        r_sw = client.get("/sw.js", headers={"Host": host})
        assert r_sw.status_code == 200
        assert "javascript" in r_sw.headers["content-type"]
        assert "Trône arrêté" in r_sw.text
        assert "trone start" in r_sw.text
        assert "/api" in r_sw.text

        # htmx.min.js servi localement avec empreinte exacte
        r_htmx = client.get("/static/htmx.min.js", headers={"Host": host})
        assert r_htmx.status_code == 200
        assert hashlib.sha256(r_htmx.content).hexdigest() == HTMX_SHA256_ATTENDU

        # app.js et style.css
        r_js = client.get("/static/app.js", headers={"Host": host})
        assert r_js.status_code == 200
        assert "allowEval" in r_js.text
        assert "selfRequestsOnly" in r_js.text
        assert "Notification" in r_js.text

        r_css = client.get("/static/style.css", headers={"Host": host})
        assert r_css.status_code == 200


def test_trone_start_demarre_vraie_application_et_get_racine_repond(
    env_trone: dict[str, Any], tmp_path: Path, monkeypatch: Any
) -> None:
    port = _port_libre()
    cfg = replace(env_trone["cfg"], port=port)

    # Écrit un config.toml temporaire pour le sous-processus uvicorn
    cfg_toml = tmp_path / "trone-start.toml"
    cfg_toml.write_text(
        f"""
[chemins]
labo = {str(cfg.labo)!r}
hub = {str(cfg.hub)!r}
archives = {str(cfg.archives)!r}
depot_banc = {str(cfg.depot_banc)!r}
hub_mcp = {str(cfg.hub_mcp)!r}

[serveur]
adresse = "127.0.0.1"
port = {port}

[signature]
cle_publique = {cfg.cle_publique!r}
principal = {cfg.principal!r}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("TRONE_CONFIG", str(cfg_toml))

    try:
        rc = cli.demarrer_serveur(cfg, ouvrir_url=None, delai_demarrage=10.0)
        assert rc == 0

        # GET /api/sante répond
        req_sante = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/sante",
            headers={"Host": f"127.0.0.1:{port}"},
        )
        with urllib.request.urlopen(req_sante, timeout=3.0) as resp:
            assert resp.status == 200

        # GET / répond avec la vraie page du Trône
        req_root = urllib.request.Request(
            f"http://127.0.0.1:{port}/",
            headers={"Host": f"127.0.0.1:{port}"},
        )
        with urllib.request.urlopen(req_root, timeout=3.0) as resp:
            assert resp.status == 200
            corps = resp.read().decode("utf-8")
            assert "Trône de la Forge" in corps
            assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    finally:
        if cfg.serveur_pid_chemin.is_file():
            cli.arreter_serveur(cfg)


def test_avancement_prochaine_etape_et_blocages_realistes_coherents(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"

    # Installe un hub_mcp.tableau réaliste avec les clés exactes de production
    pkg = cfg.hub_mcp / "src" / "hub_mcp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "tableau.py").write_text(
        '''
def donnees_tableau(cfg, maintenant=None):
    return {
        "mis_a_jour": "2026-12-18T03:50:00+01:00",
        "attentes": [{"quoi": "Relire le Trône", "pourquoi": "Étape 5 bis"}],
        "livre": {"jour_eur": "0,10 €", "mois_eur": "1,40 €", "plafond_eur": "10,00 €", "pourcentage": 14, "refus_mois": 0, "coupe": False},
        "projets": [
            {
                "nom": "veille-ia",
                "phase": "Exploitation",
                "etapes_faites": 5,
                "etapes_total": 6,
                "statut": "en_cours",
                "prochaine_etape": "Filtrer les doublons RSS",
                "blocages": 0,
            },
            {
                "nom": "Forge",
                "phase": "Construction",
                "etapes_faites": 6,
                "etapes_total": 13,
                "statut": "en_cours",
                "prochaine_etape": "Brancher Touch ID sur le Trône v0",
                "blocages": 2,
            },
            {
                "nom": "archives",
                "phase": "Production",
                "etapes_faites": 8,
                "etapes_total": 8,
                "statut": "bloque",
                "prochaine_etape": "Vérifier l'ancrage mensuel",
                "blocages": 1,
            },
        ],
        "veille": {"trouvailles_jour": 1, "items": [{"titre": "Note technique", "source": "blog"}]},
        "delegations": [],
    }
''',
        encoding="utf-8",
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        html = page.text

        # En-tête : somme exacte des entiers `blocages` (2 + 0 + 1 = 3)
        assert "Blocages (3)" in html

        # Colonne « Prochaine étape » renseignée depuis `prochaine_etape` (et non « — »)
        assert "Brancher Touch ID sur le Trône v0" in html
        assert "Filtrer les doublons RSS" in html
        assert "Vérifier l&#39;ancrage mensuel" in html

        # Tableau cohérent ligne par ligne avec les entiers `blocages` (Forge=2, veille-ia=0, archives=1)
        tableau_html = html.split('<table class="table-projets"', 1)[1].split("</table>", 1)[0]
        lignes = re.findall(r"<tr>(.*?)</tr>", tableau_html, flags=re.S)[1:]
        assert len(lignes) == 3

        blocages_par_projet: dict[str, int] = {}
        for ligne in lignes:
            colonnes = re.findall(r"<td[^>]*>(.*?)</td>", ligne, flags=re.S)
            assert len(colonnes) == 4
            nom = re.sub(r"<[^>]+>", "", colonnes[0]).strip()
            prochaine = re.sub(r"<[^>]+>", "", colonnes[2]).strip()
            blocage_txt = re.sub(r"<[^>]+>", "", colonnes[3]).strip()
            assert prochaine != "—", f"Prochaine étape vide pour {nom}"
            blocages_par_projet[nom] = int(blocage_txt)

        assert blocages_par_projet == {"Forge": 2, "veille-ia": 0, "archives": 1}
        assert sum(blocages_par_projet.values()) == 3


def test_enregistrer_touch_id_bandeau_et_erreur_expire(
    env_trone: dict[str, Any], monkeypatch: Any
) -> None:
    from trone.noyau.erreurs import ErreurTrone
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        html = page.text
        csrf = _extraire_csrf(html)
        hdrs_nav = _headers_nav(cfg, csrf)

        # Le formulaire [Enregistrer · Touch ID] porte bien data-touch-id="true"
        bloc_archives = html.split('id="archives-contenu"', 1)[1].split("</section>", 1)[0]
        assert 'data-touch-id="true"' in bloc_archives
        assert 'hx-post="/actions/archives/enregistrer"' in bloc_archives
        assert "Enregistrer · Touch ID" in bloc_archives
        assert 'id="bandeau-touch-id"' in html
        assert "Pose ton doigt sur Touch ID" in html

        # CSS bandeau fixe (toujours visible même en bas de page) et pause polling pendant Touch ID
        css = client.get("/static/style.css", headers={"Host": host}).text
        bloc_overlay = css.split(".touch-id-overlay", 1)[1].split("}", 1)[0]
        assert "position: fixed" in bloc_overlay

        js = client.get("/static/app.js", headers={"Host": host}).text
        assert "htmx:sendAbort" in js or "requetesTouchIdEnCours" in js

        # Simulation d'expiration Touch ID sur enregistrer
        def _faux_enregistrer(_cfg: Any) -> Any:
            raise ErreurTrone(
                "TOUCH_ID_EXPIRE",
                "Touch ID non confirmé à temps : rien n'a été enregistré.",
            )

        monkeypatch.setattr(noyau, "enregistrer", _faux_enregistrer)

        r_html = client.post("/actions/archives/enregistrer", headers=hdrs_nav)
        assert r_html.status_code == 200
        assert "TOUCH_ID_EXPIRE" in r_html.text
        assert "Touch ID non confirmé à temps : rien n&#39;a été enregistré." in r_html.text

        r_api = client.post("/api/archives/enregistrer", headers=hdrs_nav)
        assert r_api.status_code == 408
        assert r_api.json()["code"] == "TOUCH_ID_EXPIRE"


def test_zone_ordres_rafraichie_apres_decision_promouvoir_refuser_classer(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    creer_experience(
        env_trone["labo"],
        "exp-dec-prom",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T02:00:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-dec-ref",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T01:00:00+01:00",
    )

    signataire = SignataireCleFichier(env_trone["cle_privee"])
    app = creer_app(cfg, signataire=signataire)
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        html = page.text
        csrf = _extraire_csrf(html)
        hdrs_nav = _headers_nav(cfg, csrf)
        hdrs_frag = {"Host": host, "Sec-Fetch-Site": "same-origin", "X-Trone-CSRF": csrf}

        # La zone ③ écoute trone-decision from:body pour recharger son contenu
        assert 'hx-trigger="trone-decision from:body"' in html
        assert 'hx-get="/fragments/zone-ordres"' in html

        # Avant promotion : aucun champion pré-rempli
        champ_match = re.search(r'id="ordre-banc-champion"[^>]*value="([^"]*)"', html)
        assert champ_match is not None and champ_match.group(1) == ""

        # Promouvoir déclenche trone-decision (et trone-maj-archives)
        r_prom = client.post(
            "/actions/approbations/exp-dec-prom/promouvoir",
            data={"champion_attendu": v1},
            headers=hdrs_nav,
        )
        assert r_prom.status_code == 200
        hx_trig = r_prom.headers.get("hx-trigger", "")
        assert "trone-decision" in hx_trig
        assert "trone-maj-archives" in hx_trig

        # Le fragment zone-ordres rechargé reflète le nouveau champion pré-rempli
        r_zone = client.get("/fragments/zone-ordres", headers=hdrs_frag)
        assert r_zone.status_code == 200
        assert f'value="{depot}@{v2}"' in r_zone.text
        assert f'data-champion="{depot}@{v2}"' in r_zone.text

        # Refuser déclenche également trone-decision
        r_ref = client.post(
            "/actions/approbations/exp-dec-ref/refuser",
            data={"motif": "remplacée"},
            headers=hdrs_nav,
        )
        assert r_ref.status_code == 200
        assert "trone-decision" in r_ref.headers.get("hx-trigger", "")


def test_formulaire_banc_challenger_par_defaut_ou_choisir_obligatoire(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    from tests.conftest import init_depot_git
    from trone.web.app import creer_app

    autre_depot, _ = init_depot_git(tmp_path / "aaa-premier")
    inconnu_depot, sha_inconnu = init_depot_git(tmp_path / "zzz-inconnu")
    cfg = replace(
        env_trone["cfg"],
        depots_connus={"aaa-premier": autre_depot, "veille-ia": env_trone["depot_cible"]},
    )
    host = f"{cfg.adresse}:{cfg.port}"
    app = creer_app(cfg)

    with TestClient(app, base_url=cfg.url_base) as client:
        # 1. Sans champion : option vide "— choisir —" sélectionnée (jamais aaa-premier)
        html0 = client.get("/", headers={"Host": host}).text
        select0 = html0.split('id="ordre-banc-challenger"', 1)[1].split("</select>", 1)[0]
        assert "— choisir —" in select0
        assert re.search(r'<option\s+value=""\s+selected>', select0) is not None
        assert 'value="aaa-premier" selected' not in select0

        # 2. Avec champion sur veille-ia : veille-ia sélectionné par défaut
        cfg.champions_dossier.mkdir(parents=True, exist_ok=True)
        (cfg.champions_dossier / "tests-python.toml").write_text(
            f'variante = "{env_trone["depot_cible"]}@{env_trone["sha_v2"]}"\ndefini_le = "2026-12-18T00:00:00+01:00"\n',
            encoding="utf-8",
        )
        html1 = client.get("/", headers={"Host": host}).text
        select1 = html1.split('id="ordre-banc-challenger"', 1)[1].split("</select>", 1)[0]
        assert re.search(r'<option\s+value="veille-ia"\s+selected>', select1) is not None
        assert 'value="aaa-premier" selected' not in select1
        assert 'data-challenger-defaut="veille-ia"' in html1

        # 3. Avec champion hors dépôts connus : "— choisir —" sélectionné
        (cfg.champions_dossier / "tests-python.toml").write_text(
            f'variante = "{inconnu_depot}@{sha_inconnu}"\ndefini_le = "2026-12-18T00:00:00+01:00"\n',
            encoding="utf-8",
        )
        html2 = client.get("/", headers={"Host": host}).text
        select2 = html2.split('id="ordre-banc-challenger"', 1)[1].split("</select>", 1)[0]
        assert re.search(r'<option\s+value=""\s+selected>', select2) is not None


def test_cartes_deja_champion_message_explicatif_et_tout_classer(
    env_trone: dict[str, Any],
) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    cfg.champions_dossier.mkdir(parents=True, exist_ok=True)
    (cfg.champions_dossier / "tests-python.toml").write_text(
        f'variante = "{depot}@{v2}"\ndefini_le = "2026-12-18T00:00:00+01:00"\n',
        encoding="utf-8",
    )
    creer_experience(
        env_trone["labo"],
        "exp-ui-deja-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T01:00:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-ui-deja-2",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T01:10:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-ui-a-decider",
        champion_depot=depot,
        champion_sha=v2,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T02:00:00+01:00",
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        page = client.get("/", headers={"Host": host})
        assert page.status_code == 200
        html = page.text
        csrf = _extraire_csrf(html)
        hdrs_nav = _headers_nav(cfg, csrf)

        assert "Rien à décider : ce challenger est déjà le champion." in html
        assert "Tout classer" in html
        assert 'hx-post="/actions/approbations/classer-deja-champions"' in html

        r_tout = client.post("/actions/approbations/classer-deja-champions", headers=hdrs_nav)
        assert r_tout.status_code == 200
        assert "trone-decision" in r_tout.headers.get("hx-trigger", "")
        assert "trone-maj-archives" in r_tout.headers.get("hx-trigger", "")
        assert 'data-carte-id="exp-ui-deja-1"' not in r_tout.text
        assert 'data-carte-id="exp-ui-deja-2"' not in r_tout.text
        assert 'data-carte-id="exp-ui-a-decider"' in r_tout.text
        assert "Tout classer" not in r_tout.text


def test_avancement_web_retire_markdown_et_echappe_html(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    host = f"{cfg.adresse}:{cfg.port}"

    pkg = cfg.hub_mcp / "src" / "hub_mcp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "tableau.py").write_text(
        '''
def donnees_tableau(cfg, maintenant=None):
    return {
        "mis_a_jour": "2026-12-18T16:10:00+01:00",
        "attentes": [{"quoi": "**Action** `<script>alert(1)</script>`", "pourquoi": "__Test__"}],
        "livre": {"jour_eur": "0,00 €", "mois_eur": "0,00 €", "plafond_eur": "10,00 €", "pourcentage": 0, "refus_mois": 0, "coupe": False},
        "projets": [
            {
                "nom": "Forge",
                "etapes_faites": 7,
                "etapes_total": 13,
                "prochaine_etape": "**Étape 6** — `Atelier` __v1__ <script>alert(2)</script>",
                "blocages": 0,
            }
        ],
        "veille": {"trouvailles_jour": 1, "items": [{"titre": "**Titre** `code`", "source": "__src__"}]},
        "delegations": [],
    }
''',
        encoding="utf-8",
    )

    app = creer_app(cfg)
    with TestClient(app, base_url=cfg.url_base) as client:
        html = client.get("/", headers={"Host": host}).text
        zone_av = html.split('id="avancement-contenu"', 1)[1].split("</section>", 1)[0]
        assert "**" not in zone_av
        assert "__" not in zone_av
        assert "`" not in zone_av
        assert "Étape 6 — Atelier v1" in zone_av
        assert "<script>alert(" not in zone_av
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in zone_av
        assert "&lt;script&gt;alert(2)&lt;/script&gt;" in zone_av


