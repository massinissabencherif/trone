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
    assert any("atelier" in it["quoi"].casefold() for it in sts["marteau"]["items"])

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

    # Délégation ouverte (< 15 min) sur chantier "atelier" -> ["marteau", "atelier"]
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T17:22:00+01:00",
                "agent": "antigravity",
                "session": "s1",
                "projet": "atelier",
                "type": "delegation",
                "resume": "Délégation démarrée",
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
    assert "attendent ta signature" in txt1

    # "Ensuite : …" résume ce qui reste en au plus 2 éléments (Règle 1)
    assert arb["ensuite"].startswith("Ensuite :")
    corps_ensuite = arb["ensuite"][len("Ensuite : "):].rstrip(".")
    assert 1 <= len(corps_ensuite.split(", ")) <= 2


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
    creer_experience(
        env_trone["labo"],
        "exp-rail-prom",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    noyau.promouvoir(cfg, "exp-rail-prom", champion_attendu=v1, signataire=signataire)
    maintenant_reel = datetime.now(FUSEAU_PARIS)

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


# ─────────────────────────────────────────────────────────────────────────────
# Tests dédiés aux règles de clarté du contenu (v0.2-contenu, règles 1 à 7)
# ─────────────────────────────────────────────────────────────────────────────


def _creer_dossier_delegation(
    racine_equipe: Path,
    nom_dossier: str,
    *,
    resultat: dict[str, Any] | None = None,
    rapport_md: str | None = None,
    consigne_md: str | None = None,
) -> Path:
    dossier = racine_equipe / nom_dossier
    dossier.mkdir(parents=True, exist_ok=True)
    if consigne_md is not None:
        (dossier / "consigne.md").write_text(consigne_md, encoding="utf-8")
    if rapport_md is not None:
        (dossier / "rapport.md").write_text(rapport_md, encoding="utf-8")
    if resultat is not None:
        (dossier / "resultat.json").write_text(
            json.dumps(resultat, ensure_ascii=False), encoding="utf-8"
        )
    return dossier


def test_regle1_longueurs_et_absence_recopie_brute(env_trone: dict[str, Any]) -> None:
    """Règle 1 : segments <= 80, phrase <= 3 lignes, Ensuite <= 2, station <= 32, rail <= 34, zéro recopie."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]

    _installer_faux_hub_mcp(
        cfg.hub_mcp,
        projets=[
            {
                "nom": "veille-ia",
                "prochaine_etape": (
                    "Prochaine veille, quand Massi la décidera, au format de synthèse longue "
                    "sur /Users/massinissabencherif/Desktop/veille-ia/notes/synthese.md avec plusieurs paragraphes."
                ),
                "blocages": 2,
            }
        ],
        attentes=[
            {
                "quoi": "Arbitrer le format de déploiement complet sur /Users/massinissabencherif/Desktop/trone/config.toml pour toutes les stations de la Forge",
                "pourquoi": "Décision structurante",
            }
        ],
        trouvailles=[{"titre": "Actu 1", "source": "rss"}, {"titre": "Actu 2", "source": "rss"}],
    )

    noyau.noter_idee(cfg, "Idée 1")
    noyau.noter_idee(cfg, "Idée 2")

    # Ordre en erreur + promotion + 3 décisions Archives + délégation terminée avec titre long + délégation figée
    _creer_ordre(
        cfg,
        "veille-20261218-171500-err01",
        type_ordre="veille",
        statut="erreur",
        debut="2026-12-18T17:15:00+01:00",
        fin="2026-12-18T17:16:00+01:00",
        code_retour=1,
        erreur="timeout sur /Users/massinissabencherif/veille.log",
    )
    creer_experience(
        env_trone["labo"],
        "exp-r1-prom",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1610-antigravity-trone-v02-refonte-tres-longue-des-phrases",
        resultat={
            "ok": True,
            "agent": "antigravity",
            "mode": "developpement",
            "chantier": "trone",
            "titre": "trone v02 refonte tres longue des phrases de l arbitre",
            "duree_s": 600,
        },
    )
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T15:00:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1500-antigravity-chantier-tres-long-sans-fin-apparente",
                "projet": "trone",
                "resume": "Délégation terminée",
                "statut": "actif",
            }
        ],
    )

    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    arb = v["arbitre"]
    phrase_entiere = " ".join(seg["texte"] + seg["suite"] for seg in arb["segments"])

    # Règle 1 : bornes strictes de longueur
    assert 1 <= len(arb["segments"]) <= 3
    for seg in arb["segments"]:
        assert len(seg["texte"] + seg["suite"]) <= 80, f"Segment > 80 car. : {seg}"
    assert len(phrase_entiere) <= 135, f"Phrase > 3 lignes à 1440 px : {len(phrase_entiere)} car."

    assert arb["ensuite"].startswith("Ensuite : ")
    elements_ensuite = arb["ensuite"][len("Ensuite : "):].rstrip(".").split(", ")
    assert len(elements_ensuite) <= 2, f"Ensuite > 2 éléments : {arb['ensuite']}"

    for sid, st in v["stations"].items():
        assert len(st["ligne"]) <= 32, f"Station {sid} ligne > 32 car. : {st['ligne']!r}"

    for cran in v["rail"]:
        assert len(cran["quoi"]) <= 34, f"Cran rail > 34 car. : {cran['quoi']!r}"

    # Zéro recopie de paragraphe de fiche, chemin de fichier ou libellé brut du journal
    surfaces = [
        phrase_entiere,
        arb["ensuite"],
        *(st["ligne"] for st in v["stations"].values()),
        *(cran["quoi"] for cran in v["rail"]),
    ]
    for texte in surfaces:
        assert "Prochaine veille" not in texte
        assert "/Users/" not in texte
        assert "Délégation terminée" not in texte
        assert "Délégation démarrée" not in texte


def test_regle2_blocages_uniquement_reels_et_fiches_hub_en_lentille(env_trone: dict[str, Any]) -> None:
    """Règle 2 : fiches hub en lentille par station (jamais dans la phrase) ; 4 sources réelles de blocage."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]

    # 1) Uniquement des blocages dans les fiches projets du hub -> AUCUN blocage dans la phrase !
    _installer_faux_hub_mcp(
        cfg.hub_mcp,
        projets=[
            {"nom": "veille-ia", "prochaine_etape": "Prochaine veille quand Massi décidera", "blocages": 2},
            {"nom": "moniteur", "prochaine_etape": "Corriger Vigie", "blocages": 1},
            {"nom": "hub-mcp", "prochaine_etape": "Ajouter outil", "blocages": 3},
            {"nom": "trone", "prochaine_etape": "Suite Trône", "blocages": 2},
            {"nom": "Forge", "prochaine_etape": "Suite Forge", "blocages": 4},
        ],
    )

    v_fiches = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    arb = v_fiches["arbitre"]
    phrase = " ".join(s["texte"] + s["suite"] for s in arb["segments"])
    assert all(s["type"] != "blocage" for s in arb["segments"])
    assert phrase.startswith("Rien ne t'attend.")
    assert "veille-ia" not in phrase
    assert "Prochaine veille" not in phrase

    # Mapping stations : veille-ia -> longue-vue, moniteur -> marteau, hub-mcp -> arsenal, trone/forge -> aucune
    sts = v_fiches["stations"]
    assert any(it["quoi"] == "2 points ouverts dans la fiche" for it in sts["longue-vue"]["items"])
    assert sts["longue-vue"]["etat"] != "erreur"
    assert any(it["quoi"] == "1 point ouvert dans la fiche" for it in sts["marteau"]["items"])
    assert sts["marteau"]["etat"] != "erreur"
    assert any(it["quoi"] == "3 points ouverts dans la fiche" for it in sts["arsenal"]["items"])
    # trone et Forge -> aucune station
    for sid, st in sts.items():
        for it in st["items"]:
            assert it.get("meta", {}).get("projet") not in {"trone", "Forge"}

    # 2) Délégation échouée (resultat.json ok: false) dans les dernières 24 h -> blocage !
    # + une délégation échouée vieille de 48 h -> ignorée
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-16-1000-antigravity-vieux-echec",
        resultat={
            "ok": False,
            "raison": "ancien timeout",
            "agent": "antigravity",
            "chantier": "trone",
            "titre": "vieux echec",
            "duree_s": 60,
        },
    )
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1650-antigravity-tests-enclume",
        resultat={
            "ok": False,
            "raison": "échec pytest",
            "agent": "antigravity",
            "chantier": "enclume",
            "titre": "tests enclume",
            "duree_s": 180,
        },
    )

    arb_echec = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    assert arb_echec["segments"][0]["type"] == "blocage"
    assert "tests enclume" in arb_echec["segments"][0]["texte"]
    assert "vieux echec" not in " ".join(s["texte"] + s["suite"] for s in arb_echec["segments"])


def test_regle3_decisions_massi_et_delegation_terminee_hors_phrase(env_trone: dict[str, Any]) -> None:
    """Règle 3 : Banc, Archives, attentes.md dans la phrase ; délégation terminée au rail + lentille uniquement."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]

    # Délégation terminée il y a 5 min (ok: true) -> NE DOIT PAS apparaître dans la phrase !
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1715-antigravity-trone-v02",
        resultat={
            "ok": True,
            "agent": "antigravity",
            "mode": "developpement",
            "chantier": "trone",
            "titre": "trone v02",
            "duree_s": 600,
        },
    )
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T17:15:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1715-antigravity-trone-v02",
                "projet": "trone",
                "resume": "Délégation démarrée",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T17:25:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1715-antigravity-trone-v02",
                "projet": "trone",
                "resume": "Délégation terminée",
                "statut": "inactif",
            },
        ],
    )

    v_sans_attente = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    phrase_calme = " ".join(s["texte"] + s["suite"] for s in v_sans_attente["arbitre"]["segments"])
    assert phrase_calme.startswith("Rien ne t'attend.")
    assert "trone v02" not in phrase_calme
    assert "Délégation terminée" not in phrase_calme
    # Mais présente au rail ET dans la lentille du Marteau !
    assert any("trone v02" in c["quoi"] for c in v_sans_attente["rail"])
    assert any(it["quoi"] == "trone v02" for it in v_sans_attente["stations"]["marteau"]["items"])

    # Ajout d'une attente de Massi dans hub/attentes.md -> décision dans la phrase !
    (cfg.hub / "attentes.md").write_text(
        "# Attentes de Massi\n\n- Valider le budget mensuel du Livre\n- [x] Déjà fait\n",
        encoding="utf-8",
    )
    v_avec_attente = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    segs = v_avec_attente["arbitre"]["segments"]
    assert segs[0]["type"] == "decision"
    assert segs[0]["texte"] == "Une attente : valider le budget mensuel du Livre"
    assert "Déjà fait" not in segs[0]["texte"]

    # Plusieurs attentes : la phrase nomme la première et compte les autres (jamais « demandent ta décision »).
    (cfg.hub / "attentes.md").write_text(
        "# Attentes de Massi\n\n- Valider le budget mensuel du Livre\n- Autoriser la clé de la Forge\n"
        "- Choisir la première commande\n",
        encoding="utf-8",
    )
    v_plusieurs = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    seg = v_plusieurs["arbitre"]["segments"][0]
    phrase = seg["texte"] + seg["suite"]
    assert phrase == "À faire : valider le budget mensuel du Livre (et 2 autres)."
    assert len(phrase) <= 80


def test_regle4_delegations_titres_reconcilies_en_cours_figees_arretees_terminees(
    env_trone: dict[str, Any],
) -> None:
    """Règle 4 : titre depuis resultat.json ou rapport.md (jamais resume), en cours < 15 min, figée >= 15 min."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]

    # 1) En cours : actif il y a 14 min, dernier événement il y a 2 min, sans inactif ni resultat.json
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1716-antigravity-atelier-fabrication",
        consigne_md="# Atelier fabrication\n",
    )
    # 2) Arrêtée sans `inactif` MAIS resultat.json présent -> terminée (ni en cours, ni figée)
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1650-antigravity-trone-v02",
        resultat={
            "ok": True,
            "agent": "antigravity",
            "mode": "developpement",
            "chantier": "trone",
            "titre": "trone v02",
            "duree_s": 600,
        },
    )
    # 3) Terminée avec resultat.json sans `titre` -> titre lu sur la 1re ligne de rapport.md
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1620-codex-relecture-trone-v01",
        resultat={
            "ok": True,
            "agent": "codex",
            "mode": "relecture",
            "chantier": "trone",
            "duree_s": 120,
        },
        rapport_md="# Rapport de délégation — relecture trone v01\n\nVerdict : OK.\n",
    )
    # 4) Figée : actif il y a 2 h, jamais écrit inactif, pas de resultat.json (juste consigne.md)
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1530-antigravity-chantier-coupe",
        consigne_md="# Chantier coupé\n",
    )

    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T15:30:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1530-antigravity-chantier-coupe",
                "projet": "atelier",
                "resume": "Délégation démarrée",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T16:50:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1650-antigravity-trone-v02",
                "projet": "trone",
                "resume": "Délégation démarrée",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T17:16:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1716-antigravity-atelier-fabrication",
                "projet": "atelier",
                "resume": "Délégation démarrée",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T17:28:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1716-antigravity-atelier-fabrication",
                "projet": "atelier",
                "resume": "Délégation en cours",
                "statut": "actif",
            },
        ],
    )

    v = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    marteau = v["stations"]["marteau"]

    # 1 seule délégation réellement en cours (atelier fabrication), 1 figée (chantier coupe), 2 terminées
    assert marteau["travaille"] == 1
    assert marteau["erreur"] == 1
    assert marteau["etat"] == "erreur"
    assert marteau["ligne"] == "1 délégation figée"

    # Détail de la figée : « sans nouvelles depuis 2 h »
    items_fig = [it for it in marteau["items"] if it["meta"].get("statut") == "figee"]
    assert len(items_fig) == 1
    assert items_fig[0]["quoi"] == "chantier coupe"
    assert "sans nouvelles depuis 2 h" in items_fig[0]["detail"]

    # Titre de la délégation en cours (jamais "Délégation démarrée")
    items_act = [it for it in marteau["items"] if it["meta"].get("statut") == "actif"]
    assert len(items_act) == 1
    assert items_act[0]["quoi"] == "atelier fabrication"
    assert "depuis 14 min" in items_act[0]["detail"]

    # Titres réels des terminées (resultat.json et 1re ligne rapport.md)
    items_term = [it for it in marteau["items"] if it["meta"].get("statut") == "terminee"]
    titres_term = {it["quoi"] for it in items_term}
    assert "trone v02" in titres_term
    assert "relecture trone v01" in titres_term

    # Flux uniquement pour la délégation réellement en cours (pas pour la figée ni la terminée)
    assert v["flux"] == [["marteau", "atelier"]]


def test_regle5_formulations_attendues_calme_et_charge(env_trone: dict[str, Any]) -> None:
    """Règle 5 : vérifie les formulations attendues (promotion, 3 décisions, ordre échoué, travail, jour calme)."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]

    # 1) Jour calme avec 1 délégation en cours : « Rien ne t'attend. La Forge tourne : 1 délégation en cours. »
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1716-antigravity-atelier-fabrication",
        consigne_md="# Atelier fabrication\n",
    )
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T17:16:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1716-antigravity-atelier-fabrication",
                "projet": "atelier",
                "resume": "Délégation démarrée",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T17:28:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1716-antigravity-atelier-fabrication",
                "projet": "atelier",
                "resume": "Progression",
                "statut": "actif",
            },
        ],
    )
    arb_calme = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    phrase_calme = " ".join(s["texte"] + s["suite"] for s in arb_calme["segments"])
    assert phrase_calme == "Rien ne t'attend. La Forge tourne : 1 délégation en cours."

    # 2) Promotion veille-ia + travail en cours (priorité basse)
    depot_veille = env_trone["hub"].parent / "veille-ia"
    depot_veille.mkdir(parents=True, exist_ok=True)
    creer_experience(
        env_trone["labo"],
        "exp-veille-prom",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot_veille,
        challenger_sha=v2,
    )
    arb_prom = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    assert (arb_prom["segments"][0]["texte"] + arb_prom["segments"][0]["suite"]) == (
        "La promotion de veille-ia attend ta signature."
    )
    assert arb_prom["segments"][1]["type"] == "travail"
    assert (arb_prom["segments"][1]["texte"] + arb_prom["segments"][1]["suite"]) == (
        "Antigravity construit « atelier fabrication » depuis 14 min."
    )

    # 3) Trois décisions à enregistrer
    for idx in (1, 2, 3):
        creer_experience(
            env_trone["labo"],
            f"exp-r5-ref-{idx}",
            champion_depot=depot,
            champion_sha=v1,
            challenger_depot=depot,
            challenger_sha=v2,
        )
        noyau.refuser(cfg, f"exp-r5-ref-{idx}", motif=f"refus {idx}")

    arb_dec3 = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    seg_ar = next(s for s in arb_dec3["segments"] if s["station"] == "archives")
    assert (seg_ar["texte"] + seg_ar["suite"]) == "Trois décisions attendent d'être enregistrées."

    # 4) Ordre « Lancer la veille » en erreur (blocage prioritaire)
    _creer_ordre(
        cfg,
        "veille-20261218-172000-err99",
        type_ordre="veille",
        statut="erreur",
        debut="2026-12-18T17:20:00+01:00",
        fin="2026-12-18T17:21:00+01:00",
        code_retour=1,
        erreur="timeout",
    )
    arb_err = noyau.arbitre(cfg, maintenant=MAINTENANT_REF)
    assert arb_err["segments"][0]["type"] == "blocage"
    assert (arb_err["segments"][0]["texte"] + arb_err["segments"][0]["suite"]) == (
        "L'ordre « Lancer la veille » a échoué : relance ou regarde l'erreur."
    )


def test_regle6_rail_titres_reels_cap_4_delegations_et_maintenant(env_trone: dict[str, Any]) -> None:
    """Règle 6 : titres réels, <= 10 crans, au plus 4 délégations (les plus récentes), maintenant présent."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    signataire = SignataireCleFichier(env_trone["cle_privee"])

    # 1 promotion signée (tests-python) + 1 entrée d'ancrage au registre
    creer_experience(
        env_trone["labo"],
        "exp-r6-prom",
        cartouche="tests-python",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    noyau.promouvoir(cfg, "exp-r6-prom", champion_attendu=v1, signataire=signataire)
    maintenant_reel = datetime.now(FUSEAU_PARIS)

    from archives.registre import Registre

    Registre(cfg.registre_chemin).ajouter_si_absent(
        type="ancrage",
        id="forge:ancrage:r6-1",
        objet="Ancrage quotidien",
        empreintes={},
        ts=(maintenant_reel - timedelta(hours=3)).isoformat(timespec="seconds"),
    )

    # 1 ordre Banc terminé avec verdict « équivalents »
    _creer_ordre(
        cfg,
        "banc-20261218-r6-eq",
        type_ordre="banc",
        statut="termine",
        debut=(maintenant_reel - timedelta(hours=2)).isoformat(timespec="seconds"),
        fin=(maintenant_reel - timedelta(hours=2) + timedelta(minutes=3)).isoformat(timespec="seconds"),
        params={"cartouche": "tests-python", "challenger": "calculateur"},
        verdict="équivalents",
        code_retour=0,
    )

    # 7 délégations terminées aujourd'hui -> seules les 4 plus récentes doivent entrer au rail
    noms_del = [
        ("antigravity", "developpement", "ancienne 1", 6),
        ("antigravity", "developpement", "ancienne 2", 5),
        ("antigravity", "developpement", "ancienne 3", 4),
        ("codex", "relecture", "relecture noyau", 3),
        ("antigravity", "developpement", "trone v01", 2),
        ("codex", "relecture", "relecture", 1),
        ("antigravity", "developpement", "trone v02", 0),
    ]
    for idx, (agent, mode, titre, heures_avant) in enumerate(noms_del):
        t_fin = maintenant_reel - timedelta(hours=heures_avant, minutes=10 + idx)
        _creer_dossier_delegation(
            depot / ".equipe",
            f"deleg-r6-{idx}",
            resultat={
                "ok": True,
                "agent": agent,
                "mode": mode,
                "chantier": "trone",
                "titre": titre,
                "fin": t_fin.isoformat(timespec="seconds"),
            },
        )

    rl = noyau.rail(cfg, maintenant=maintenant_reel)
    assert 1 <= len(rl) <= 10
    assert rl[-1]["classe"] == "maintenant"
    assert [c["ts"] for c in rl] == sorted(c["ts"] for c in rl)

    crans_deleg = [c for c in rl if c["station"] == "marteau" and c["classe"] != "maintenant"]
    assert len(crans_deleg) <= 4
    quois = [c["quoi"] for c in rl]
    assert "trone v02 : livré" in quois
    assert any(q.endswith(": relu") for q in quois)
    assert "Promotion tests-python" in quois
    assert "Registre ancré" in quois
    assert "Ordre Banc : équivalents" in quois
    assert not any("ancienne 1" in q or "ancienne 2" in q or "ancienne 3" in q for q in quois)
    assert not any("Délégation terminée" in q for q in quois)
    assert all(len(q) <= 34 for q in quois)


def test_regle7_station_marteau_compteur_en_cours_et_figees_en_erreur(
    env_trone: dict[str, Any],
) -> None:
    """Règle 7 : compteur Marteau = réellement en cours ; figées en forme erreur + « 1 délégation figée »."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]

    # 1 délégation réellement en cours + 1 arrêtée sans inactif avec resultat.json + 1 figée (2 h)
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1720-antigravity-trone-live",
        consigne_md="# Live\n",
    )
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1600-antigravity-trone-fini-sans-inactif",
        resultat={
            "ok": True,
            "agent": "antigravity",
            "chantier": "trone",
            "titre": "trone fini",
            "duree_s": 300,
        },
    )
    _creer_dossier_delegation(
        depot / ".equipe",
        "2026-12-18-1520-codex-relecture-bloquee",
        consigne_md="# Figée\n",
    )

    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T15:20:00+01:00",
                "agent": "codex",
                "session": "2026-12-18-1520-codex-relecture-bloquee",
                "projet": "trone",
                "resume": "Délégation démarrée",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T16:00:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1600-antigravity-trone-fini-sans-inactif",
                "projet": "trone",
                "resume": "Délégation démarrée",
                "statut": "actif",
            },
            {
                "v": 1,
                "ts": "2026-12-18T17:20:00+01:00",
                "agent": "antigravity",
                "session": "2026-12-18-1720-antigravity-trone-live",
                "projet": "trone",
                "resume": "Délégation démarrée",
                "statut": "actif",
            },
        ],
    )

    sts = noyau.stations(cfg, maintenant=MAINTENANT_REF)
    marteau = sts["marteau"]
    assert marteau["travaille"] == 1
    assert marteau["erreur"] == 1
    assert marteau["etat"] == "erreur"
    assert marteau["ligne"] == "1 délégation figée"


def test_cles_metier_stables_segments_arbitre_et_rail(env_trone: dict[str, Any]) -> None:
    """Correction 4 : chaque segment d'arbitre et cran de rail a une clé métier stable (pas un indice)."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]

    # 1. D'abord seule une promotion attend -> segment banc:decision en position 0
    creer_experience(
        env_trone["labo"],
        "exp-cle-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    vue1 = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    segs1 = vue1["arbitre"]["segments"]
    assert segs1[0]["station"] == "banc"
    cle_banc_avant = segs1[0]["cle"]
    assert cle_banc_avant == "banc:decision"

    # 2. Un blocage prioritaire arrive en position 0 : le segment Banc garde la MÊME clé métier
    dossier_ordre = cfg.ordres_dossier / "veille-cle-err"
    dossier_ordre.mkdir(parents=True, exist_ok=True)
    (dossier_ordre / "ordre.json").write_text(
        json.dumps(
            {
                "id": "veille-cle-err",
                "type": "veille",
                "params": {},
                "statut": "erreur",
                "debut": "2026-12-18T17:10:00+01:00",
                "fin": "2026-12-18T17:11:00+01:00",
                "code_retour": 1,
                "erreur": "timeout",
            }
        ),
        encoding="utf-8",
    )
    vue2 = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    segs2 = vue2["arbitre"]["segments"]
    assert len(segs2) >= 2
    assert segs2[0]["station"] == "longue-vue"
    assert segs2[0]["cle"] == "longue-vue:blocage"
    assert segs2[1]["station"] == "banc"
    assert segs2[1]["cle"] == cle_banc_avant
    assert len({s["cle"] for s in segs2}) == len(segs2)

    # 3. Rail : chaque cran a une clé unique et "maintenant" porte "rail:maintenant"
    rail = vue2["rail"]
    assert all(isinstance(ev.get("cle"), str) and ev["cle"] for ev in rail)
    assert len({ev["cle"] for ev in rail}) == len(rail)
    crans_now = [ev for ev in rail if ev["classe"] == "maintenant"]
    assert len(crans_now) == 1
    assert crans_now[0]["cle"] == "rail:maintenant"


def test_vue_mutualise_lectures_experiences_registre_et_git(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Correction 6 : une requête vue(cfg) mutualise expériences (1x), registre (1x) et Git (1x en régime permanent)."""
    import trone.noyau.approbations as approb_mod
    import trone.noyau.archives as archives_mod
    import trone.noyau.vue as vue_mod

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    creer_experience(
        env_trone["labo"],
        "exp-mut-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )

    # Chauffe le cache HEAD immuable une première fois
    noyau.vue(cfg, maintenant=MAINTENANT_REF)

    compteurs = {"exp_vue": 0, "exp_approb": 0, "registre": 0, "git": 0}
    vrai_lister_vue = vue_mod.lister_experiences
    vrai_lister_approb = approb_mod.lister_experiences
    vrai_reg_vue = vue_mod.lire_registre_cache
    vrai_reg_arch = archives_mod.lire_registre_cache
    vrai_git = archives_mod._git

    def _compter_exp_vue(c: Any) -> Any:
        compteurs["exp_vue"] += 1
        return vrai_lister_vue(c)

    def _compter_exp_approb(c: Any) -> Any:
        compteurs["exp_approb"] += 1
        return vrai_lister_approb(c)

    def _compter_reg_vue(*args: Any, **kwargs: Any) -> Any:
        compteurs["registre"] += 1
        return vrai_reg_vue(*args, **kwargs)

    def _compter_reg_arch(*args: Any, **kwargs: Any) -> Any:
        compteurs["registre"] += 1
        return vrai_reg_arch(*args, **kwargs)

    def _compter_git(*args: Any, **kwargs: Any) -> Any:
        compteurs["git"] += 1
        return vrai_git(*args, **kwargs)

    monkeypatch.setattr(vue_mod, "lister_experiences", _compter_exp_vue)
    monkeypatch.setattr(approb_mod, "lister_experiences", _compter_exp_approb)
    monkeypatch.setattr(vue_mod, "lire_registre_cache", _compter_reg_vue)
    monkeypatch.setattr(archives_mod, "lire_registre_cache", _compter_reg_arch)
    monkeypatch.setattr(archives_mod, "_git", _compter_git)

    res = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    assert res["version_api"] == 1
    assert compteurs["exp_vue"] == 1
    assert compteurs["exp_approb"] == 0, "approbations ne doit pas relire les expériences"
    assert compteurs["registre"] == 1, f"registre lu {compteurs['registre']} fois au lieu d'1"
    assert compteurs["git"] == 1, f"git appelé {compteurs['git']} fois au lieu d'1"


def test_caches_mtime_registre_et_journal_invalidations(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Correction 6 : le cache du registre et du journal évite les relectures et s'invalide dès que mtime/taille change."""
    from archives.registre import Registre

    import trone.noyau.archives as archives_mod
    import trone.noyau.vue as vue_mod

    cfg = env_trone["cfg"]
    _ecrire_journal_vigie(
        env_trone["labo"],
        [
            {
                "v": 1,
                "ts": "2026-12-18T17:20:00+01:00",
                "agent": "antigravity",
                "session": "sess-cache-1",
                "projet": "atelier",
                "titre": "atelier cache 1",
                "statut": "actif",
            }
        ],
    )
    journal_fichier = env_trone["labo"] / "journal" / "2026-12-18.jsonl"

    # 1re lecture : alimente les caches
    v1 = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    assert v1["stations"]["marteau"]["travaille"] == 1

    # 2e lecture sans modification : ne doit relire ni registre.jsonl ni le journal sur disque
    lectures_disque: list[Path] = []
    vrai_read_bytes = Path.read_bytes
    vrai_read_text = Path.read_text

    def _espion_read_bytes(self: Path) -> bytes:
        lectures_disque.append(self.resolve())
        return vrai_read_bytes(self)

    def _espion_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        lectures_disque.append(self.resolve())
        return vrai_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", _espion_read_bytes)
    monkeypatch.setattr(Path, "read_text", _espion_read_text)

    v2 = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    assert v2["stations"]["marteau"]["travaille"] == 1
    assert cfg.registre_chemin.resolve() not in lectures_disque
    assert journal_fichier.resolve() not in lectures_disque

    monkeypatch.undo()

    # Modification du registre et du journal : invalidation immédiate
    Registre(cfg.registre_chemin).ajouter_si_absent(
        type="decision",
        id="forge:decision:cache-inval-1",
        objet="Nouvelle décision",
        empreintes={},
        origine="trone",
    )
    with journal_fichier.open("a", encoding="utf-8") as flux:
        flux.write(
            json.dumps(
                {
                    "v": 1,
                    "ts": "2026-12-18T17:25:00+01:00",
                    "agent": "antigravity",
                    "session": "sess-cache-1",
                    "projet": "atelier",
                    "statut": "inactif",
                },
                ensure_ascii=False,
            )
            + "\n"
        )

    v3 = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    assert v3["stations"]["marteau"]["travaille"] == 0
    assert v3["stations"]["archives"]["attend"] == 1
    assert archives_mod.etat_archives(cfg)["nb_entrees"] == 1
    assert len(vue_mod._lire_fichier_journal_cache(journal_fichier)) == 2



def test_retours_massi_sessions_claude_echecs_rattrapes_attentes_et_rail(env_trone: dict[str, Any]) -> None:
    """Retours sur vraies données (2026-12-20) : sessions de Claude hors délégations, échec rattrapé effacé,
    attente formulée court, rail sans préfixe d'agent."""
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    t = MAINTENANT_REF
    # Session interactive de Claude (crochets de la Vigie) : jamais une délégation
    _ecrire_journal_vigie(cfg.labo, [
        {"v": 1, "ts": (t - timedelta(minutes=10)).isoformat(), "agent": "claude", "session": "05e8-claude",
         "projet": "hub", "type": "statut", "resume": "Session", "detail": None, "statut": "actif"},
    ])
    # Échec (quota) puis la même tâche réussie par un autre agent
    _creer_dossier_delegation(depot / ".equipe", "2026-12-18-1640-antigravity-atelier-fabrication-corrections",
        resultat={"ok": False, "raison": "l'agent s'est terminé avec le code 3", "agent": "antigravity",
                  "mode": "developpement", "chantier": "atelier", "titre": "atelier fabrication corrections",
                  "duree_s": 450})
    _creer_dossier_delegation(depot / ".equipe", "2026-12-18-1650-codex-atelier-fabrication-corrections-codex",
        resultat={"ok": True, "raison": None, "agent": "codex", "mode": "developpement", "chantier": "atelier",
                  "titre": "atelier fabrication corrections codex", "duree_s": 600})
    (cfg.hub / "attentes.md").write_text(
        "# Ce qui t'attend\n\n- [ ] Finir les tests du Trône (v0.1 en place, enregistrement corrigé) : « Enregistrer · "
        "Touch ID » — étapes faites — quand tu peux être devant l'écran (2 min)\n", encoding="utf-8")

    vue = noyau.vue(cfg, maintenant=t)
    textes = " ".join(s["texte"] + s["suite"] for s in vue["arbitre"]["segments"])
    assert "échou" not in textes and "a échoué" not in textes
    assert vue["stations"]["marteau"]["erreur"] == 0
    assert vue["stations"]["marteau"]["travaille"] == 0
    assert all("claude" not in json.dumps(i, ensure_ascii=False).casefold()
               for i in vue["stations"]["marteau"]["items"])
    assert ("Une attente : finir les tests du Trône" in textes
            or "1 attente : finir les tests du Trône" in vue["arbitre"]["ensuite"])
    assert "(v0.1" not in textes + vue["arbitre"]["ensuite"]
    crans = [c["quoi"] for c in vue["rail"] if c.get("cle", "").startswith("rail:delegation:")]
    assert crans and all(not c.startswith(("Codex", "Antigravity")) for c in crans)
    assert any(c.endswith(": livré") for c in crans)


def test_dossier_termine_d_un_autre_agent_n_est_pas_une_delegation(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    for heure, ok in (("1700", True), ("1710", False)):
        _creer_dossier_delegation(depot / ".equipe", f"2026-12-18-{heure}-claude-essai-{heure}",
            resultat={"ok": ok, "raison": None if ok else "x", "agent": "claude", "mode": "developpement",
                      "chantier": "essai", "titre": f"essai {heure}", "duree_s": 60})
    vue = noyau.vue(cfg, maintenant=MAINTENANT_REF)
    tout = json.dumps([vue["stations"]["marteau"], vue["rail"], vue["arbitre"]], ensure_ascii=False)
    assert "essai 1700" not in tout and "essai 1710" not in tout
