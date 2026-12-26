"""Écran des mesures de l'Atelier : route, honnêteté des chiffres, chargement à la demande."""

from __future__ import annotations

import json
from typing import Any

import pytest
from starlette.testclient import TestClient

from tests.test_commandes import installer_faux_atelier
from tests.test_web_assistant import HARNAIS_JS_PATH, RACINE_DEPOT, _executer_node, _node_binaire
from tests.test_web_commandes import _extraire_csrf, _headers_bearer, _headers_nav

APP_JS = RACINE_DEPOT / "src" / "trone" / "web" / "static" / "app.js"
sans_node = pytest.mark.skipif(_node_binaire() is None, reason="node indisponible")


def _bloc(**kw: Any) -> dict[str, Any]:
    base = dict.fromkeys(("total", "terminees", "en_cours", "echecs", "abandonnees", "renvois"), 0)
    base |= dict.fromkeys(
        ("taux_echec", "taux_premier_passage", "duree_mediane_s", "duree_p90_s", "massi_mediane_s", "forge_mediane_s")
    )
    return {**base, "jetons_par_agent": {}, **kw}


MESURES: dict[str, Any] = {
    "schema_version": 2,
    "total": 1,
    "illisibles": 0,
    "par_nature": {
        "modification": _bloc(
            total=1, terminees=1, taux_echec=0.0, taux_premier_passage=1.0,
            duree_mediane_s=693.0, massi_mediane_s=273.0, forge_mediane_s=420.0,
            jetons_par_agent={"codex": 446455, "antigravity": 72970},
        ),
        "analyse": _bloc(),
        "etude": _bloc(),
    },
    "semaines": [{"semaine": f"2026-W{s}", "terminees": int(s == 51), "echecs": 0, "massi_s": 0.0} for s in range(45, 53)],
    "recentes": [
        {"id": "c1", "titre": "banc liste --limite", "depot": "banc", "nature": "modification", "voie": "rapide",
         "etat": "acceptee", "cree_le": "2026-12-20T20:21:43+01:00", "duree_totale_s": 693.0, "massi_s": 273.0,
         "forge_s": 420.0, "passes": 1, "renvois": 0, "jetons": None}
    ],
}  # fmt: skip


def _installer(cfg: Any, donnees: dict[str, Any]) -> None:
    installer_faux_atelier(cfg.atelier)
    module = cfg.atelier / "atelier" / "interface.py"
    module.write_text(
        module.read_text(encoding="utf-8")
        + f"\n\ndef mesures_globales(cfg=None):\n    import json\n    return {{'version_api': 1, 'ok': True, 'donnees': json.loads({json.dumps(donnees)!r})}}\n",
        encoding="utf-8",
    )


def test_route_mesures_protegee(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    _installer(cfg, MESURES)
    client = TestClient(creer_app(cfg), base_url=f"http://{cfg.adresse}:{cfg.port}")
    csrf = _extraire_csrf(client.get("/").text)

    assert client.get("/api/atelier/mesures").status_code == 401
    assert client.get("/api/atelier/mesures", headers={**_headers_nav(cfg, csrf), "Origin": "http://mal.example"}).status_code in (401, 403)
    for entetes in (_headers_nav(cfg, csrf), _headers_bearer(cfg)):
        rep = client.get("/api/atelier/mesures", headers=entetes)
        assert rep.status_code == 200, rep.text
        assert rep.json()["mesures"]["par_nature"]["modification"]["terminees"] == 1
        assert rep.headers["cache-control"] == "no-store"
    assert client.get("/api/atelier/mesures", headers={**_headers_bearer(cfg), "Origin": "http://mal.example"}).status_code in (401, 403)


def test_fichiers_du_trone_revalides_a_chaque_chargement(env_trone: dict[str, Any]) -> None:
    """Sans cela, le navigateur peut garder l'ancien écran après une mise à jour."""
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    client = TestClient(creer_app(cfg), base_url=f"http://{cfg.adresse}:{cfg.port}")
    for nom in ("app.js", "style.css"):
        rep = client.get(f"/static/{nom}")
        assert rep.headers["cache-control"] == "no-cache"
        encore = client.get(f"/static/{nom}", headers={"If-None-Match": rep.headers["etag"]})
        assert (encore.status_code, encore.headers["cache-control"]) == (304, "no-cache")


def test_mesures_ancien_contrat_ou_atelier_absent_message_clair(env_trone: dict[str, Any]) -> None:
    from trone.web.app import creer_app

    cfg = env_trone["cfg"]
    client = TestClient(creer_app(cfg), base_url=f"http://{cfg.adresse}:{cfg.port}")
    assert client.get("/").status_code == 200
    assert client.get("/api/atelier/mesures", headers=_headers_bearer(cfg)).status_code == 503

    _installer(cfg, {"total": 1, "taux_echec": 0.0})
    rep = client.get("/api/atelier/mesures", headers=_headers_bearer(cfg))
    assert (rep.status_code, rep.json()["code"]) == (502, "API_INCOMPATIBLE")
    assert "mets-le à jour" in rep.json()["message"]


@pytest.mark.parametrize(
    ("donnees", "attendu"),
    [
        ({**MESURES, "schema_version": 3}, "mets le Trône à jour"),
        ({**MESURES, "semaines": None}, "incomplètes"),
        ({k: v for k, v in MESURES.items() if k != "par_nature"}, "incomplètes"),
    ],
)
def test_mesures_inexploitables_refusees(env_trone: dict[str, Any], donnees: dict[str, Any], attendu: str) -> None:
    from trone.noyau.commandes import mesures_atelier
    from trone.noyau.erreurs import ErreurTrone

    _installer(env_trone["cfg"], donnees)
    with pytest.raises(ErreurTrone, match=attendu):
        mesures_atelier(env_trone["cfg"])


@sans_node
def test_js_textes_honnetes() -> None:
    """Peu de commandes : pas de pourcentage. Valeur inconnue : jamais un zéro. Durées et jetons lisibles."""
    _executer_node(
        f"""
const assert = require("assert");
const m = require({str(APP_JS)!r});
const eq = assert.strictEqual;
eq(m.tauxLisible(1, 1), "1 sur 1");
eq(m.tauxLisible(0.25, 4), "1 sur 4");
eq(m.tauxLisible(0.2, 5), "20 %");
eq(m.tauxLisible(null, 0), "inconnu");
for (const v of [null, undefined, NaN, -1, "12"]) {{ eq(m.dureeLisible(v), "inconnu"); eq(m.jetonsLisibles(v), "inconnu"); }}
eq(m.dureeLisible(0), "0 s"); eq(m.dureeLisible(42), "42 s"); eq(m.dureeLisible(59.7), "1 min 00 s");
eq(m.dureeLisible(693), "11 min 33 s"); eq(m.dureeLisible(7500), "2 h 05"); eq(m.dureeLisible(3 * 86400), "3 jours");
eq(m.jetonsLisibles(519425), "519 k"); eq(m.jetonsLisibles(999600), "1,0 M"); eq(m.jetonsLisibles(2242988), "2,2 M");
const d = {json.dumps(MESURES)};
eq(m.phraseMesures(d), "1 commande livrée en 11 min 33 s, dont 4 min 33 s à attendre ton geste.");
const sans = {{ par_nature: {{ analyse: {{ ...d.par_nature.modification, massi_mediane_s: 0 }} }} }};
eq(m.phraseMesures(sans), "1 analyse rendue en 11 min 33 s.");
eq(m.phraseMesures({{ par_nature: {{}} }}), "Aucune commande pour l'instant : rien à mesurer.");
eq(m.phraseMesures({{ par_nature: {{ etude: {{ total: 2, terminees: 0 }} }} }}), "Aucune commande terminée pour l'instant : pas encore de durée à montrer.");
"""
    )


@sans_node
def test_js_ecran_charge_a_la_demande_et_lisible() -> None:
    _executer_node(
        f"""
const assert = require("assert");
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});
(async () => {{
  const lus = [];
  const h = creerHarnais({{ fetchHandler(req) {{
    if (req.url === "/api/atelier/mesures") {{ lus.push(req.url); return {{ status: 200, json: {{ mesures: {json.dumps(MESURES)} }} }}; }}
  }} }});
  await h.viderMicrotaches();
  await h.avancerTemps(25000);
  assert.strictEqual(lus.length, 0, "jamais lu par le rafraichissement");

  h.document.dispatchEvent({{ type: "keydown", key: "k", metaKey: true, preventDefault() {{}} }});
  await h.viderMicrotaches();
  const entree = h.document.querySelectorAll("#resultats li").find((x) => x.textContent.includes("Mesures de l'Atelier"));
  assert.ok(entree, "absente de la palette");
  (entree.querySelector("button") || entree).click();
  await h.viderMicrotaches();
  assert.strictEqual(lus.length, 1);

  const texte = h.document.getElementById("palette-panneau").textContent;
  assert.ok(texte.includes("dont 4 min 33 s à attendre ton geste"), texte);
  assert.ok(texte.includes("Trop peu de commandes pour conclure."));
  assert.ok(texte.includes("toi 4 min 33 s Forge 7 min 00 s"));
  assert.ok(texte.includes("inconnu"), "les jetons inconnus de la commande");
  assert.ok(!/\\d %/.test(texte), "pas de pourcentage sur une seule commande");
  assert.ok(!texte.includes("Études"), "une nature sans commande n'a pas de carte");
  assert.ok(!/[a-z]+_[a-z]+/.test(texte), "aucun etat brut");
  const svg = h.document.querySelector(".mesures-semaines");
  assert.ok(svg.getAttribute("aria-label").includes("S51 : 1 terminée(s), 0 en échec"));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    )


@sans_node
def test_js_cas_degrades_de_l_ecran() -> None:
    """Échecs dessinés, abandons et illisibles dits, texte jamais lu comme du HTML, réponse abîmée en français."""
    charges = json.loads(json.dumps(MESURES))
    charges["illisibles"] = 2
    charges["par_nature"]["modification"].update(total=4, echecs=1, abandonnees=2, taux_echec=0.5)
    charges["semaines"][6].update(terminees=1, echecs=1)
    charges["recentes"][0]["titre"] = "<img src=x onerror=alert(1)>"
    _executer_node(
        f"""
const assert = require("assert");
const {{ creerHarnais }} = require({str(HARNAIS_JS_PATH)!r});
async function ouvrir(reponse) {{
  const h = creerHarnais({{ fetchHandler(req) {{ if (req.url === "/api/atelier/mesures") return reponse; }} }});
  await h.viderMicrotaches();
  h.document.dispatchEvent({{ type: "keydown", key: "k", metaKey: true, preventDefault() {{}} }});
  await h.viderMicrotaches();
  const entree = h.document.querySelectorAll("#resultats li").find((x) => x.textContent.includes("Mesures de l'Atelier"));
  (entree.querySelector("button") || entree).click();
  await h.viderMicrotaches();
  return h.document;
}}
(async () => {{
  let doc = await ouvrir({{ status: 200, json: {{ mesures: {json.dumps(charges)} }} }});
  let texte = doc.getElementById("palette-panneau").textContent;
  assert.ok(texte.includes("Abandonnées2"), texte);
  assert.ok(texte.includes("En échec1 sur 2"), texte);
  assert.ok(texte.includes("2 commande(s) illisible(s)"));
  assert.ok(texte.includes("<img src=x onerror=alert(1)>"), "le titre reste du texte");
  assert.strictEqual(doc.querySelectorAll("#palette-panneau img").length, 0);
  const ok = doc.querySelectorAll(".mesures-semaines .ok");
  const ko = doc.querySelectorAll(".mesures-semaines .ko");
  assert.strictEqual(ko.length, 1);
  assert.strictEqual(Number(ko[0].getAttribute("height")), 32);
  assert.strictEqual(Number(ok[0].getAttribute("height")), 32);
  assert.strictEqual(doc.querySelector(".mesures-tableau").getAttribute("tabindex"), "0");

  for (const reponse of [{{ status: 200, json: {{}} }}, {{ status: 200, json: {{ mesures: {{ par_nature: {{}} }} }} }}]) {{
    texte = (await ouvrir(reponse)).getElementById("palette-panneau").textContent;
    assert.ok(texte.includes("Réponse illisible du Trône"), texte);
    assert.ok(!texte.includes("undefined"), texte);
  }}
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    )
