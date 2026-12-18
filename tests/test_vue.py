"""Tests TDD pour noyau/vue.py : stations, flux, arbitre, rail et vue globale."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from tests.conftest import creer_experience, git
from trone import noyau
from trone.noyau._outils import FUSEAU_PARIS
from trone.noyau.signature import SignataireCleFichier

MAINTENANT_REF = datetime(2026, 12, 18, 17, 30, 0, tzinfo=FUSEAU_PARIS)


def _ecrire_journal_vigie(labo: Path, evenements: list[dict[str, Any]], date_str: str = "2026-12-18") -> None:
    dossier = labo / "journal"
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = dossier / f"{date_str}.jsonl"
    lignes = [json.dumps(ev, ensure_ascii=False) for ev in evenements]
    fichier.write_text("\n".join(lignes) + "\n", encoding="utf-8")


def _creer_ordre(
    cfg: Any,
    ident: str,
    *,
    type_ordre: str,
    statut: str,
    debut: str,
    fin: str | None = None,
    params: dict[str, Any] | None = None,
    verdict: str | None = None,
    code_retour: int | None = None,
    erreur: str | None = None,
) -> Path:
    dossier = cfg.ordres_dossier / ident
    dossier.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {
        "id": ident,
        "type": type_ordre,
        "params": params or {},
        "statut": statut,
        "debut": debut,
        "fin": fin,
        "pid": 12345,
        "code_retour": code_retour,
        "verdict": verdict,
    }
    if erreur is not None:
        meta["erreur"] = erreur
    (dossier / "ordre.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return dossier


def _installer_faux_hub_mcp(
    hub_mcp: Path,
    *,
    trouvailles: list[dict[str, str]] | None = None,
    projets: list[dict[str, Any]] | None = None,
    attentes: list[dict[str, str]] | None = None,
    livre: dict[str, Any] | None = None,
) -> None:
    pkg = hub_mcp / "src" / "hub_mcp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    payload = {
        "mis_a_jour": "2026-12-18T17:28:00+01:00",
        "attentes": attentes or [],
        "livre": livre
        if livre is not None
        else {
            "jour_eur": "0,00 €",
            "mois_eur": "0,00 €",
            "plafond_eur": "10,00 €",
            "pourcentage": 0,
            "refus_mois": 0,
            "coupe": False,
        },
        "projets": projets
        or [
            {
                "nom": "Forge",
                "phase": "Construction",
                "etapes_faites": 6,
                "etapes_total": 15,
                "statut": "en_cours",
                "prochaine_etape": "Trône v0.2",
                "blocages": 0,
            }
        ],
        "veille": {
            "trouvailles_jour": len(trouvailles or []),
            "items": trouvailles or [],
        },
        "delegations": [],
    }
    (pkg / "tableau.py").write_text(
        f"def donnees_tableau(cfg, maintenant=None):\n    return {payload!r}\n",
        encoding="utf-8",
    )


def test_stations_les_7_stations_etats_composites_et_compteurs(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    _installer_faux_hub_mcp(
        cfg.hub_mcp,
        trouvailles=[
            {"titre": "Claude Code v2.1", "source": "changelog"},
            {"titre": "Python 3.13.2", "source": "release"},
            {"titre": "Starlette 0.46", "source": "github"},
        ],
    )

    # 1) Délégation ouverte dans la Vigie (actif sans inactif ensuite) + 1 terminée
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T15:00:00+01:00",
                "agent": "codex",
                "session": "sess-terminee",
                "projet": "trone",
                "type": "delegation",
                "resume": "Relecture Trône v0.1",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T15:20:00+01:00",
                "agent": "codex",
                "session": "sess-terminee",
                "projet": "trone",
                "type": "delegation",
                "resume": "Relecture Trône v0.1",
                "statut": "inactif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T17:20:00+01:00",
                "agent": "antigravity",
                "session": "sess-atelier",
                "projet": "atelier",
                "type": "delegation",
                "resume": "Noyau de l'Atelier",
                "statut": "actif",
            },
        ],
    )

    # 2) Ordre Banc en échec + ordre Banc en cours (état composite erreur + travaille sur enclume)
    _creer_ordre(
        cfg,
        "banc-20261218-170000-err111",
        type_ordre="banc",
        statut="erreur",
        debut="2026-12-18T17:00:00+01:00",
        fin="2026-12-18T17:02:00+01:00",
        params={"cartouche": "hand-aura", "challenger": "hand-aura"},
        code_retour=1,
        erreur="ModuleNotFoundError: mediapipe",
    )
    _creer_ordre(
        cfg,
        "banc-20261218-172500-run222",
        type_ordre="banc",
        statut="en_cours",
        debut="2026-12-18T17:25:00+01:00",
        params={"cartouche": "tests-python", "challenger": "veille-ia"},
    )

    # 3) Deux approbations en attente dans le Banc
    creer_experience(
        env_trone["labo"],
        "exp-st-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T16:30:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-st-2",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T16:45:00+01:00",
    )

    # 4) Une décision non commitée dans les Archives (via refus d'une 3e exp)
    creer_experience(
        env_trone["labo"],
        "exp-st-ref",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T16:00:00+01:00",
    )
    noyau.refuser(cfg, "exp-st-ref", motif="remplacée")

    sts = noyau.stations(cfg, maintenant=MAINTENANT_REF)
    assert list(sts.keys()) == [
        "longue-vue",
        "atelier",
        "marteau",
        "enclume",
        "banc",
        "archives",
        "arsenal",
    ]

    # Longue-vue : 3 trouvailles
    assert sts["longue-vue"]["etat"] == "pret"
    assert "3 trouvailles" in sts["longue-vue"]["ligne"]
    assert len(sts["longue-vue"]["items"]) == 3

    # Atelier et Arsenal : a-venir
    assert sts["atelier"]["etat"] == "a-venir"
    assert sts["arsenal"]["etat"] == "a-venir"

    # Marteau : 1 délégation ouverte (Antigravity), pas la terminée (Codex)
    assert sts["marteau"]["etat"] == "travaille"
    assert sts["marteau"]["travaille"] == 1
    assert sts["marteau"]["attend"] == 0
    assert sts["marteau"]["erreur"] == 0
    assert any("Atelier" in it["quoi"] for it in sts["marteau"]["items"])

    # Enclume : 1 erreur + 1 travail -> état composite erreur, compteurs précis
    assert sts["enclume"]["etat"] == "erreur"
    assert sts["enclume"]["erreur"] == 1
    assert sts["enclume"]["travaille"] == 1

    # Banc : 2 décisions en attente + 1 comparaison en cours -> état composite attend
    assert sts["banc"]["etat"] == "attend"
    assert sts["banc"]["attend"] == 2
    assert sts["banc"]["travaille"] == 1
    assert sts["banc"]["erreur"] == 0
    # Chaque item de promotion propose le geste fort Promouvoir
    gestes_banc = [it.get("geste") for it in sts["banc"]["items"] if it.get("geste")]
    assert any(g["action"] == "promouvoir" and g["fort"] is True for g in gestes_banc)

    # Archives : 1 entrée non commitée -> attend + geste fort Enregistrer
    assert sts["archives"]["etat"] == "attend"
    assert sts["archives"]["attend"] >= 1
    assert sts["archives"]["geste"] is not None
    assert sts["archives"]["geste"]["fort"] is True
    assert sts["archives"]["geste"]["action"] == "enregistrer"


def test_flux_derives_de_activite_sans_invention(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]

    # Au calme : aucun flux inventé
    assert noyau.flux(cfg, maintenant=MAINTENANT_REF) == []

    # Délégation ouverte sur chantier "atelier" -> ["marteau", "atelier"]
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T17:10:00+01:00",
                "agent": "antigravity",
                "session": "s1",
                "projet": "atelier",
                "type": "delegation",
                "resume": "Construction noyau Atelier",
                "statut": "actif",
            },
            # Délégation terminée (inactif ensuite) -> NE DOIT PAS produire de flux
            {
                "v": 1,
                "ts": "2026-12-18T16:00:00+01:00",
                "agent": "codex",
                "session": "s2",
                "projet": "archives",
                "type": "delegation",
                "resume": "Relecture archives",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T16:15:00+01:00",
                "agent": "codex",
                "session": "s2",
                "projet": "archives",
                "type": "delegation",
                "resume": "Relecture archives",
                "statut": "inactif",
            },
        ],
    )

    # Ordre Banc en cours -> ["banc", "enclume"]
    _creer_ordre(
        cfg,
        "banc-20261218-172000-abc123",
        type_ordre="banc",
        statut="en_cours",
        debut="2026-12-18T17:20:00+01:00",
        params={"cartouche": "tests-python", "challenger": "veille-ia"},
    )

    fl = noyau.flux(cfg, maintenant=MAINTENANT_REF)
    assert ["marteau", "atelier"] in fl
    assert ["banc", "enclume"] in fl
    assert ["marteau", "archives"] not in fl


def test_arbitre_jour_calme(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    _installer_faux_hub_mcp(cfg.hub_mcp, trouvailles=[])

    arb = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    assert 1 <= len(arb["segments"]) <= 3
    premier = arb["segments"][0]
    phrase_complete = premier["texte"] + premier["suite"]
    assert phrase_complete.startswith("Rien ne t'attend.")
    assert premier["type"] == "information"
    assert premier["station"] in noyau.vue(cfg, maintenant=MAINTENANT_REF)["stations"]


def test_arbitre_accords_francais_une_vs_trois_decisions(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]

    # 1 décision dans les Archives -> singulier (« Une décision »)
    creer_experience(
        env_trone["labo"],
        "exp-acc-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    noyau.refuser(cfg, "exp-acc-1", motif="test 1")
    arb1 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    seg1 = next(s for s in arb1["segments"] if s["station"] == "archives")
    assert "Une décision" in seg1["texte"]
    assert "attend" in seg1["suite"]
    assert "attendent" not in seg1["suite"]

    # 3 décisions dans les Archives -> pluriel (« Trois décisions »)
    for idx in (2, 3):
        creer_experience(
            env_trone["labo"],
            f"exp-acc-{idx}",
            champion_depot=depot,
            champion_sha=v1,
            challenger_depot=depot,
            challenger_sha=v2,
        )
        noyau.refuser(cfg, f"exp-acc-{idx}", motif=f"test {idx}")

    arb3 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    seg3 = next(s for s in arb3["segments"] if s["station"] == "archives")
    assert "Trois décisions" in seg3["texte"]
    assert "attendent" in seg3["suite"]


def test_arbitre_jour_charge_priorites_blocage_premier_max_3_segments_et_clarte(
    env_trone: dict[str, Any],
) -> None:
    """Éprouve l'arbitre sur un jour chargé : blocage > décision > livraison > travail > info, ≤ 3 segments."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    _installer_faux_hub_mcp(
        cfg.hub_mcp,
        trouvailles=[
            {"titre": "SwiftUI 7 widgets", "source": "apple"},
            {"titre": "API Codex", "source": "openai"},
        ],
    )
    noyau.noter_idee(cfg, "Ajouter le mode vocal")
    noyau.noter_idee(cfg, "Intégrer Hand Aura")

    # 1. Blocage : ordre Banc échoué dans l'Enclume (nommant l'objet hand-aura)
    _creer_ordre(
        cfg,
        "banc-20261218-171000-fail01",
        type_ordre="banc",
        statut="erreur",
        debut="2026-12-18T17:10:00+01:00",
        fin="2026-12-18T17:12:00+01:00",
        params={"cartouche": "hand-aura", "challenger": "hand-aura"},
        code_retour=1,
        erreur="ModuleNotFoundError: mediapipe",
    )

    # 2. Décision : 2 promotions en attente dans le Banc
    creer_experience(
        env_trone["labo"],
        "exp-ch-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T16:40:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-ch-2",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T16:50:00+01:00",
    )

    # 3. Décision : 1 entrée non enregistrée aux Archives
    creer_experience(
        env_trone["labo"],
        "exp-ch-ref",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    noyau.refuser(cfg, "exp-ch-ref", motif="remplacée")

    # 4. Livraison récente + 5. Travail en cours dans le Marteau
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T16:30:00+01:00",
                "agent": "codex",
                "session": "s-livr",
                "projet": "trone",
                "type": "delegation",
                "resume": "Trône v0.2",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T17:00:00+01:00",
                "agent": "codex",
                "session": "s-livr",
                "projet": "trone",
                "type": "delegation",
                "resume": "Trône v0.2",
                "statut": "inactif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T17:20:00+01:00",
                "agent": "antigravity",
                "session": "s-trav",
                "projet": "atelier",
                "type": "delegation",
                "resume": "Noyau de l'Atelier",
                "statut": "actif",
            },
        ],
    )

    arb = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    segs = arb["segments"]
    assert 1 <= len(segs) <= 3

    # Priorité stricte : blocage en premier, suivi de décision(s)
    ordre_prio = {"blocage": 0, "decision": 1, "livraison": 2, "travail": 3, "information": 4}
    rangs = [ordre_prio[s["type"]] for s in segs]
    assert rangs == sorted(rangs)
    assert segs[0]["type"] == "blocage"
    assert segs[0]["station"] == "enclume"
    assert "enclume" in segs[0]["lies"]
    assert "banc" in segs[0]["lies"]

    # Clarté : nomme l'objet, la station et l'action attendue
    txt0 = segs[0]["texte"] + segs[0]["suite"]
    assert "hand-aura" in txt0
    assert "Enclume" in txt0

    # Deuxième segment : décision (Banc d'essai)
    assert segs[1]["type"] == "decision"
    assert segs[1]["station"] == "banc"
    txt1 = segs[1]["texte"] + segs[1]["suite"]
    assert "Deux promotions" in txt1
    assert "Banc d'essai" in txt1

    # "Ensuite : …" résume ce qui reste (idées, veille, travail en cours)
    assert arb["ensuite"].startswith("Ensuite :")
    assert "2 idées" in arb["ensuite"]


def test_rail_ordre_chronologique_cap_10_et_maintenant_seul_si_calme(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]

    # Sans événement récent ni futur : uniquement « maintenant »
    r_vide = noyau.rail(cfg, maintenant=MAINTENANT_REF)
    assert len(r_vide) == 1
    assert r_vide[0]["classe"] == "maintenant"

    # Crée 12 événements dans les dernières 24 h (ordres + promotions/décisions + délégations terminées)
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    signataire = SignataireCleFichier(env_trone["cle_privee"])

    # 1 promotion signée (dans les 24h via ts actuel -> testons avec maintenant = datetime.now)
    maintenant_reel = datetime.now(FUSEAU_PARIS)
    creer_experience(
        env_trone["labo"],
        "exp-rail-prom",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    noyau.promouvoir(cfg, "exp-rail-prom", champion_attendu=v1, signataire=signataire)

    # 10 ordres répartis dans les dernières 12 heures + 1 ordre vieux de 48 h (doit être ignoré)
    for i in range(10):
        t_debut = maintenant_reel - timedelta(hours=11 - i)
        t_fin = t_debut + timedelta(minutes=2)
        _creer_ordre(
            cfg,
            f"veille-rail-{i:02d}",
            type_ordre="veille",
            statut="erreur" if i == 8 else "termine",
            debut=t_debut.isoformat(timespec="seconds"),
            fin=t_fin.isoformat(timespec="seconds"),
            code_retour=1 if i == 8 else 0,
        )
    t_vieux = maintenant_reel - timedelta(hours=48)
    _creer_ordre(
        cfg,
        "veille-rail-trop-vieux",
        type_ordre="veille",
        statut="termine",
        debut=t_vieux.isoformat(timespec="seconds"),
        fin=(t_vieux + timedelta(minutes=1)).isoformat(timespec="seconds"),
        code_retour=0,
    )

    # 2 délégations terminées aujourd'hui
    t_del = maintenant_reel - timedelta(minutes=40)
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": (t_del - timedelta(minutes=15)).isoformat(timespec="seconds"),
                "agent": "codex",
                "session": "s-rail-1",
                "projet": "trone",
                "type": "delegation",
                "resume": "Relecture rail",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": t_del.isoformat(timespec="seconds"),
                "agent": "codex",
                "session": "s-rail-1",
                "projet": "trone",
                "type": "delegation",
                "resume": "Relecture rail",
                "statut": "inactif",
            },
        ],
        date_str=maintenant_reel.date().isoformat(),
    )

    r_plein = noyau.rail(cfg, maintenant=maintenant_reel)
    assert 1 <= len(r_plein) <= 10
    assert r_plein[-1]["classe"] == "maintenant"
    # Tri chronologique croissant
    ts_list = [ev["ts"] for ev in r_plein]
    assert ts_list == sorted(ts_list)
    # L'événement vieux de 48h n'y est pas
    assert not any("trop-vieux" in ev["quoi"] for ev in r_plein)
    # Un événement d'erreur conserve la classe "erreur"
    assert any(ev["classe"] == "erreur" for ev in r_plein)


def test_vue_complete_serialisable_json(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    _installer_faux_hub_mcp(cfg.hub_mcp, trouvailles=[{"titre": "Actu 1", "source": "rss"}])
    # Simule un remote push OK puis une vue complète
    git(env_trone["archives"], "status")

    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    assert v["version_api"] == 1
    assert set(v.keys()) >= {
        "version_api",
        "maintenant",
        "horloge",
        "livre",
        "stations",
        "ordre_stations",
        "flux",
        "arbitre",
        "rail",
        "idees",
        "approbations_ids",
        "options_ordres",
        "feuille_de_route",
        "avertissements",
    }
    assert len(v["ordre_stations"]) == 7
    assert "jeudi 18 décembre" in v["horloge"] or "vendredi 18 décembre" in v["horloge"]
    assert "Livre" in v["livre"]
    # Sérialisable en JSON brut
    json.dumps(v, ensure_ascii=False)
