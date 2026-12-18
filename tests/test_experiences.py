"""Tests TDD pour trone.noyau.experiences (lecture résiliente)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.conftest import creer_experience
from trone.noyau.erreurs import ErreurTrone
from trone.noyau.experiences import champion_actuel, lire_experience, lister_experiences, rapport


def test_lister_experiences_ignore_fichiers_et_caches_et_signale_corrompus(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    labo: Path = env_trone["labo"]
    racine = labo / "banc" / "experiences"
    racine.mkdir(parents=True, exist_ok=True)

    # Fichiers non-dossiers (.DS_Store, note) et dossier caché (.tmp) -> ignorés sans erreur
    (racine / ".DS_Store").write_bytes(b"\x00\x01\x02")
    (racine / "lisez-moi.txt").write_text("bruit", encoding="utf-8")
    (racine / ".cache").mkdir()
    (racine / ".cache" / "experience.json").write_text("{corrompu", encoding="utf-8")

    # Dossier corrompu -> signalé en avertissement sans bloquer les autres
    corrompu = racine / "20261218-000001-bad"
    corrompu.mkdir()
    (corrompu / "experience.json").write_text("{json cassé", encoding="utf-8")

    # Dossier avec verdict.json corrompu -> signalé en avertissement
    verdict_casse = racine / "20261218-000002-vbad"
    verdict_casse.mkdir()
    (verdict_casse / "experience.json").write_text('{"id": "20261218-000002-vbad"}', encoding="utf-8")
    (verdict_casse / "verdict.json").write_text("not json", encoding="utf-8")

    # Expérience saine -> lue avec verdict complet
    creer_experience(
        labo,
        "20261218-010000-ok",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
        cas_gagnes=["test_a", "test_b"],
        explications=["Gain net sur 2 cas."],
    )

    exps, avertissements = lister_experiences(cfg)
    assert len(exps) == 1
    assert exps[0]["id"] == "20261218-010000-ok"
    assert exps[0]["verdict"]["decision"] == "promouvoir"
    assert exps[0]["verdict"]["details"]["cas_gagnes"] == ["test_a", "test_b"]
    assert exps[0]["verdict"]["explications"] == ["Gain net sur 2 cas."]
    assert len(avertissements) == 2
    assert any("20261218-000001-bad" in a for a in avertissements)
    assert any("20261218-000002-vbad" in a for a in avertissements)


def test_rapport_et_protection_traversee_chemin(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    creer_experience(
        env_trone["labo"],
        "exp-rapport-1",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
        rapport_texte="# Mon rapport brut\n\n<script>alert(1)</script>\n",
    )
    texte = rapport(cfg, "exp-rapport-1")
    assert "# Mon rapport brut" in texte

    with pytest.raises(ErreurTrone) as exc:
        rapport(cfg, "../secret")
    assert exc.value.code == "PARAMETRE_INVALIDE"

    with pytest.raises(ErreurTrone) as exc2:
        lire_experience(cfg, "inexistante")
    assert exc2.value.code == "EXPERIENCE_INTROUVABLE"


def test_champion_actuel_lit_toml_et_empreinte_complete(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    assert champion_actuel(cfg, "tests-python") is None

    dossier = cfg.champions_dossier
    dossier.mkdir(parents=True, exist_ok=True)
    variante = f"{env_trone['depot_cible']}@{env_trone['sha_v2']}"
    (dossier / "tests-python.toml").write_text(
        f'variante = "{variante}"\ndefini_le = "2026-12-18T02:00:00+01:00"\nexperience = "exp-x"\n',
        encoding="utf-8",
    )
    info = champion_actuel(cfg, "tests-python")
    assert info is not None
    assert info["empreinte"] == env_trone["sha_v2"]
    assert info["experience"] == "exp-x"
    assert info["libelle"].endswith(f"@{env_trone['sha_v2'][:7]}")


def test_champion_actuel_distingue_absent_et_corrompu_ou_non_sha40(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    dossier = cfg.champions_dossier
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = dossier / "tests-python.toml"

    # 1. Absent -> None
    assert champion_actuel(cfg, "tests-python") is None

    # 2. TOML corrompu -> CHAMPION_INVALIDE (pas None)
    fichier.write_text("variante = [non ferme\n", encoding="utf-8")
    with pytest.raises(ErreurTrone) as exc_toml:
        champion_actuel(cfg, "tests-python")
    assert exc_toml.value.code == "CHAMPION_INVALIDE"

    # 3. Champ variante manquant -> CHAMPION_INVALIDE
    fichier.write_text('defini_le = "2026-12-18T02:00:00+01:00"\n', encoding="utf-8")
    with pytest.raises(ErreurTrone) as exc_vide:
        champion_actuel(cfg, "tests-python")
    assert exc_vide.value.code == "CHAMPION_INVALIDE"

    # 4. Variante non résoluble vers un SHA-40 (dépôt inexistant + SHA court) -> CHAMPION_INVALIDE
    fichier.write_text(
        'variante = "/chemin/inexistant@abc1234"\n',
        encoding="utf-8",
    )
    with pytest.raises(ErreurTrone) as exc_sha:
        champion_actuel(cfg, "tests-python")
    assert exc_sha.value.code == "CHAMPION_INVALIDE"

    # 5. Ref réelle sur un vrai dépôt (HEAD) résolue en SHA-40 -> OK
    fichier.write_text(
        f'variante = "{env_trone["depot_cible"]}@HEAD"\n',
        encoding="utf-8",
    )
    info = champion_actuel(cfg, "tests-python")
    assert info is not None
    assert len(info["empreinte"]) == 40
    assert info["empreinte"] == env_trone["sha_v3"]


def test_lister_et_lire_experience_refusent_id_incoherent_avec_dossier(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    dossier = creer_experience(
        env_trone["labo"],
        "exp-dossier-reel",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
    )
    # Altère l'id dans experience.json pour créer une incohérence avec le nom du dossier
    import json

    meta = json.loads((dossier / "experience.json").read_text(encoding="utf-8"))
    meta["id"] = "exp-autre-id"
    (dossier / "experience.json").write_text(json.dumps(meta), encoding="utf-8")

    exps, avertissements = lister_experiences(cfg)
    assert exps == []
    assert any("exp-dossier-reel" in a for a in avertissements)

    with pytest.raises(ErreurTrone) as exc:
        lire_experience(cfg, "exp-dossier-reel")
    assert exc.value.code == "EXPERIENCE_INVALIDE"
