"""Tests TDD pour trone.noyau.avancement et trone.noyau.assistant."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import creer_experience
from trone.noyau.assistant import brief, changer_idee, idees, noter_idee
from trone.noyau.avancement import avancement
from trone.noyau.erreurs import ErreurTrone


def _installer_faux_hub_mcp(dossier_hub_mcp: Path, *, code_tableau: str) -> None:
    pkg = dossier_hub_mcp / "src" / "hub_mcp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "tableau.py").write_text(code_tableau, encoding="utf-8")


def test_avancement_importe_hub_mcp_place_forge_en_tete_et_gere_erreurs(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    cfg = env_trone["cfg"]
    _installer_faux_hub_mcp(
        cfg.hub_mcp,
        code_tableau="""
def donnees_tableau(cfg, maintenant=None):
    return {
        "mis_a_jour": "2026-12-18T03:00:00+01:00",
        "attentes": [{"quoi": "Valider Trône v0", "pourquoi": "Étape 5 bis"}],
        "livre": {"jour_eur": "0,00 €", "mois_eur": "1,25 €", "plafond_eur": "10,00 €", "pourcentage": 12, "refus_mois": 0, "coupe": False},
        "projets": [
            {"nom": "veille-ia", "etapes_faites": 4, "etapes_total": 6, "bloque": 0},
            {"nom": "Forge", "etapes_faites": 6, "etapes_total": 13, "prochaine": "Étape 5 bis — Trône v0", "bloque": 1},
            {"nom": "moniteur", "etapes_faites": 12, "etapes_total": 13, "bloque": 0},
        ],
        "veille": {"trouvailles_jour": 2, "items": [{"titre": "Actu IA"}]},
        "delegations": [],
        "banque": {"solde": 99999},  # champ interdit : ne doit jamais passer
    }
""",
    )
    res = avancement(cfg)
    assert res["disponible"] is True
    assert res["avertissements"] == []
    assert res["projets"][0]["nom"] == "Forge"
    assert [p["nom"] for p in res["projets"]] == ["Forge", "veille-ia", "moniteur"]
    assert res["livre"]["mois_eur"] == "1,25 €"
    assert "banque" not in res

    # Chemin hub absent -> avertissement explicite
    cfg_absent = replace(cfg, hub=tmp_path / "hub-inexistant", hub_mcp=tmp_path / "hub-mcp-inexistant")
    res_ko = avancement(cfg_absent)
    assert res_ko["disponible"] is False
    assert any("hub" in a.lower() for a in res_ko["avertissements"])


def test_idees_noter_puis_classer_sans_perte_append_only(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]

    # Validation texte vide et > 2000 caractères
    with pytest.raises(ErreurTrone) as exc_vide:
        noter_idee(cfg, "   ")
    assert exc_vide.value.code == "PARAMETRE_INVALIDE"

    with pytest.raises(ErreurTrone) as exc_long:
        noter_idee(cfg, "x" * 2001)
    assert exc_long.value.code == "PARAMETRE_INVALIDE"

    i1 = noter_idee(cfg, "Ajouter un filtre par cartouche dans le Trône")
    assert i1["etat"] == "nouvelle"

    i1_ret = changer_idee(cfg, i1["id"], "retenue")
    assert i1_ret["etat"] == "retenue"

    i1_clas = changer_idee(cfg, i1["id"], "classee")
    assert i1_clas["etat"] == "classee"

    # Le fichier JSONL contient bien 3 lignes (append-only, aucune suppression)
    lignes_brutes = [
        json.loads(l)
        for l in cfg.idees_chemin.read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    assert len(lignes_brutes) == 3
    assert [l["etat"] for l in lignes_brutes] == ["nouvelle", "retenue", "classee"]

    # La lecture agrégée retourne l'idée unique avec son dernier état sans perte de texte
    courantes = idees(cfg)
    assert len(courantes) == 1
    assert courantes[0]["id"] == i1["id"]
    assert courantes[0]["texte"] == "Ajouter un filtre par cartouche dans le Trône"
    assert courantes[0]["etat"] == "classee"

    # État invalide ou idée inexistante
    with pytest.raises(ErreurTrone) as exc_etat:
        changer_idee(cfg, i1["id"], "supprimee")
    assert exc_etat.value.code == "PARAMETRE_INVALIDE"

    with pytest.raises(ErreurTrone) as exc_inc:
        changer_idee(cfg, "idee-inexistante", "retenue")
    assert exc_inc.value.code == "IDEE_INTROUVABLE"


def test_brief_phrases_calculees_derniere_visite_et_aucun_champ_bancaire(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    _installer_faux_hub_mcp(
        cfg.hub_mcp,
        code_tableau="""
def donnees_tableau(cfg, maintenant=None):
    return {
        "mis_a_jour": "2026-12-18T03:00:00+01:00",
        "attentes": [{"quoi": "Relire"}],
        "livre": {"jour_eur": "0,00 €", "mois_eur": "0,00 €", "plafond_eur": "10,00 €", "pourcentage": 0, "refus_mois": 0, "coupe": False},
        "projets": [{"nom": "Forge", "etapes_faites": 6, "etapes_total": 13, "bloque": 0}],
        "veille": {"trouvailles_jour": 3},
        "delegations": [],
    }
""",
    )
    creer_experience(
        env_trone["labo"],
        "exp-brief-1",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
    )
    noter_idee(cfg, "Automatiser la veille hebdo")

    # Simule un ordre terminé
    ordre_dir = cfg.ordres_dossier / "veille-20261218-020000-abc123"
    ordre_dir.mkdir(parents=True, exist_ok=True)
    (ordre_dir / "ordre.json").write_text(
        json.dumps(
            {
                "id": "veille-20261218-020000-abc123",
                "type": "veille",
                "statut": "termine",
                "debut": "2026-12-18T02:00:00+01:00",
                "fin": "2026-12-18T02:01:00+01:00",
                "code_retour": 0,
            }
        ),
        encoding="utf-8",
    )

    res1 = brief(cfg)
    assert res1["derniere_visite_precedente"] is None
    assert 3 <= len(res1["phrases"]) <= 6
    assert cfg.etat_chemin.is_file()
    texte = res1["texte"].lower()
    assert "approbation" in texte
    assert "livre" in texte
    # Garde-fou strict : aucun terme/champ bancaire dans le brief sérialisé
    serialise = json.dumps(res1, ensure_ascii=False).lower()
    for interdit in ("banque", "bancaire", "iban", "solde", "carte_bancaire", "compte_courant"):
        assert interdit not in serialise

    # Seconde visite : derniere_visite_precedente est renseignée
    res2 = brief(cfg)
    assert res2["derniere_visite_precedente"] is not None


def test_avancement_cles_realistes_prochaine_etape_et_somme_blocages(
    env_trone: dict[str, Any],
) -> None:
    from trone.noyau.avancement import blocages_projet, prochaine_etape_projet

    cfg = env_trone["cfg"]
    _installer_faux_hub_mcp(
        cfg.hub_mcp,
        code_tableau="""
def donnees_tableau(cfg, maintenant=None):
    return {
        "mis_a_jour": "2026-12-18T03:55:00+01:00",
        "attentes": [],
        "livre": {"jour_eur": "0,00 €", "mois_eur": "0,50 €", "plafond_eur": "10,00 €", "pourcentage": 5, "refus_mois": 0, "coupe": False},
        "projets": [
            {
                "nom": "veille-ia",
                "phase": "Production",
                "etapes_faites": 6,
                "etapes_total": 6,
                "statut": "actif",
                "prochaine_etape": "Surveiller les sources",
                "blocages": 0,
            },
            {
                "nom": "Forge",
                "phase": "Construction",
                "etapes_faites": 6,
                "etapes_total": 13,
                "statut": "en_cours",
                "prochaine_etape": "Livrer Trône v0",
                "blocages": 2,
            },
            {
                "nom": "archives",
                "phase": "Production",
                "etapes_faites": 8,
                "etapes_total": 8,
                "statut": "en_cours",
                "prochaine_etape": "Tester la rotation de clé",
                "blocages": 1,
            },
        ],
        "veille": None,
        "delegations": [],
    }
""",
    )
    res = avancement(cfg)
    assert res["disponible"] is True
    assert res["nb_blocages"] == 3
    assert [blocages_projet(p) for p in res["projets"]] == [2, 0, 1]
    assert sum(blocages_projet(p) for p in res["projets"]) == res["nb_blocages"]
    assert [prochaine_etape_projet(p) for p in res["projets"]] == [
        "Livrer Trône v0",
        "Surveiller les sources",
        "Tester la rotation de clé",
    ]


def test_avancement_retire_marques_markdown_sans_casser_underscores_simples(
    env_trone: dict[str, Any],
) -> None:
    from trone.noyau.avancement import nettoyer_markdown, prochaine_etape_projet

    assert nettoyer_markdown("**Étape 5 bis** — `trone start` __ok__ hub_mcp") == (
        "Étape 5 bis — trone start ok hub_mcp"
    )
    assert prochaine_etape_projet({"prochaine_etape": "**Étape 6** — `Atelier` __v1__"}) == (
        "Étape 6 — Atelier v1"
    )

    cfg = env_trone["cfg"]
    _installer_faux_hub_mcp(
        cfg.hub_mcp,
        code_tableau="""
def donnees_tableau(cfg, maintenant=None):
    return {
        "mis_a_jour": "2026-12-18T16:00:00+01:00",
        "attentes": [{"quoi": "**Relire** `README.md`", "pourquoi": "__Urgent__ pour hub_mcp"}],
        "livre": {"jour_eur": "0,00 €", "mois_eur": "0,00 €", "plafond_eur": "10,00 €", "pourcentage": 0, "refus_mois": 0, "coupe": False},
        "projets": [
            {
                "nom": "Forge",
                "etapes_faites": 7,
                "etapes_total": 13,
                "prochaine_etape": "**Étape 6** — Lancer `atelier` (__prioritaire__)",
                "blocages": 0,
            },
        ],
        "veille": {
            "trouvailles_jour": 1,
            "items": [{"titre": "**Actu** `IA` __2026__", "source": "`flux_rss`"}],
        },
        "delegations": [],
    }
""",
    )
    res = avancement(cfg)
    assert res["projets"][0]["prochaine_etape"] == "Étape 6 — Lancer atelier (prioritaire)"
    assert res["attentes"][0]["quoi"] == "Relire README.md"
    assert res["attentes"][0]["pourquoi"] == "Urgent pour hub_mcp"
    assert res["veille"]["items"][0]["titre"] == "Actu IA 2026"
    assert res["veille"]["items"][0]["source"] == "flux_rss"

