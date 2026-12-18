"""Tests TDD pour trone.noyau.ordres."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from trone.noyau._outils import verrou_exclusif
from trone.noyau.erreurs import ErreurTrone
from trone.noyau.ordres import (
    lancer_ordre,
    options_ordres,
    ordre,
    ordres,
    recuperer_ordres_interrompus,
    sortie,
)


def _creer_faux_binaire(dossier: Path, nom: str, code_python: str) -> str:
    script = dossier / f"faux-{nom}.py"
    script.write_text(f"#!{sys.executable}\n{code_python}\n", encoding="utf-8")
    script.chmod(0o755)
    return str(script)


def _attendre_fin(cfg: Any, ordre_id: str, timeout: float = 10.0) -> dict[str, Any]:
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        courant = ordre(cfg, ordre_id)
        if courant["statut"] != "en_cours":
            return courant
        time.sleep(0.05)
    raise AssertionError(f"L'ordre {ordre_id} n'a pas terminé dans le délai imparti.")


def test_options_ordres_liste_cartouches_depots_et_autorites(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    opts = options_ordres(cfg)
    assert any(c["nom"] == "tests-python" for c in opts["cartouches"])
    assert any(d["nom"] == "veille-ia" for d in opts["depots_connus"])
    assert opts["autorites"] == ["freetsa", "digicert"]


def test_options_ordres_challenger_defaut_selon_champion_actuel(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    from tests.conftest import init_depot_git

    autre_depot, _ = init_depot_git(tmp_path / "aaa-autre")
    inconnu_depot, sha_inconnu = init_depot_git(tmp_path / "depot-inconnu")
    cfg = replace(
        env_trone["cfg"],
        depots_connus={"aaa-autre": autre_depot, "veille-ia": env_trone["depot_cible"]},
    )

    # 1. Aucun champion défini -> challenger_defaut est None (jamais le 1er dépôt de la liste)
    opts0 = options_ordres(cfg)
    c0 = next(c for c in opts0["cartouches"] if c["nom"] == "tests-python")
    assert c0["challenger_defaut"] is None

    # 2. Champion sur un dépôt connu (veille-ia) -> challenger_defaut == "veille-ia"
    cfg.champions_dossier.mkdir(parents=True, exist_ok=True)
    (cfg.champions_dossier / "tests-python.toml").write_text(
        f'variante = "{env_trone["depot_cible"]}@{env_trone["sha_v2"]}"\ndefini_le = "2026-12-18T00:00:00+01:00"\n',
        encoding="utf-8",
    )
    opts1 = options_ordres(cfg)
    c1 = next(c for c in opts1["cartouches"] if c["nom"] == "tests-python")
    assert c1["challenger_defaut"] == "veille-ia"

    # 3. Champion sur un dépôt hors depots_connus -> challenger_defaut est None
    (cfg.champions_dossier / "tests-python.toml").write_text(
        f'variante = "{inconnu_depot}@{sha_inconnu}"\ndefini_le = "2026-12-18T00:00:00+01:00"\n',
        encoding="utf-8",
    )
    opts2 = options_ordres(cfg)
    c2 = next(c for c in opts2["cartouches"] if c["nom"] == "tests-python")
    assert c2["challenger_defaut"] is None


def test_validation_stricte_parametres_ref_tiret_et_passages(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]

    # ref commençant par '-' -> refusé
    with pytest.raises(ErreurTrone) as exc_ref:
        lancer_ordre(
            cfg,
            "banc",
            {"cartouche": "tests-python", "challenger": "veille-ia", "ref": "--upload-pack=evil", "passages": 2},
        )
    assert exc_ref.value.code == "PARAMETRE_INVALIDE"

    # passages hors 1..20 -> refusé (0, 21, bool, str)
    for mauvais in (0, -1, 21, True, "3"):
        with pytest.raises(ErreurTrone) as exc_p:
            lancer_ordre(
                cfg,
                "banc",
                {"cartouche": "tests-python", "challenger": "veille-ia", "ref": "HEAD", "passages": mauvais},
            )
        assert exc_p.value.code == "PARAMETRE_INVALIDE"

    # non-regression exige passages >= 2
    with pytest.raises(ErreurTrone) as exc_nr:
        lancer_ordre(
            cfg,
            "banc",
            {"cartouche": "tests-python", "challenger": "veille-ia", "ref": "HEAD", "passages": 1},
        )
    assert exc_nr.value.code == "PARAMETRE_INVALIDE"

    # dépôt inconnu -> refusé
    with pytest.raises(ErreurTrone) as exc_dep:
        lancer_ordre(
            cfg,
            "banc",
            {"cartouche": "tests-python", "challenger": "inconnu", "ref": "HEAD", "passages": 2},
        )
    assert exc_dep.value.code == "PARAMETRE_INVALIDE"

    # autorité invalide pour ancrer -> refusé
    with pytest.raises(ErreurTrone) as exc_aut:
        lancer_ordre(cfg, "ancrer", {"autorite": "malveillant"})
    assert exc_aut.value.code == "PARAMETRE_INVALIDE"

    # type d'ordre inconnu -> refusé
    with pytest.raises(ErreurTrone) as exc_type:
        lancer_ordre(cfg, "supprimer-tout", {})
    assert exc_type.value.code == "ORDRE_INCONNU"


def test_lancer_ordre_detache_sortie_et_unicite_par_type(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    bin_dir = tmp_path / "faux-bin"
    bin_dir.mkdir()
    faux_veille = _creer_faux_binaire(
        bin_dir,
        "veille",
        """
import sys, time
print("args:", sys.argv[1:], flush=True)
time.sleep(0.5)
for i in range(1, 6):
    print(f"ligne-{i}", flush=True)
""",
    )
    cfg = replace(
        env_trone["cfg"],
        binaires={**env_trone["cfg"].binaires, "veille-vps": faux_veille},
    )

    premier = lancer_ordre(cfg, "veille", {})
    assert premier["statut"] == "en_cours"
    assert premier["type"] == "veille"

    # Un second ordre du même type pendant qu'il tourne -> DEJA_EN_COURS
    with pytest.raises(ErreurTrone) as exc:
        lancer_ordre(cfg, "veille", {})
    assert exc.value.code == "DEJA_EN_COURS"

    final = _attendre_fin(cfg, premier["id"])
    assert final["statut"] == "termine"
    assert final["code_retour"] == 0
    assert final["fin"] is not None

    out = sortie(cfg, premier["id"], lignes=3)
    assert out["lignes"] == ["ligne-3", "ligne-4", "ligne-5"]
    assert out["tronque"] is True

    liste = ordres(cfg)
    assert len(liste) == 1
    assert liste[0]["id"] == premier["id"]


def test_ancrer_prend_le_verrou_archives(env_trone: dict[str, Any], tmp_path: Path) -> None:
    bin_dir = tmp_path / "faux-bin-ancrer"
    bin_dir.mkdir()
    faux_archives = _creer_faux_binaire(
        bin_dir,
        "archives",
        """
import sys, time
print("ancrage", sys.argv[1:], flush=True)
time.sleep(0.6)
print("ok", flush=True)
""",
    )
    cfg = replace(
        env_trone["cfg"],
        binaires={**env_trone["cfg"].binaires, "archives": faux_archives},
    )

    # Si le verrou archives est déjà tenu, lancer ancrer échoue avec DEJA_EN_COURS
    with verrou_exclusif(cfg.verrou_archives, bloquant=False):
        with pytest.raises(ErreurTrone) as exc:
            lancer_ordre(cfg, "ancrer", {"autorite": "freetsa"})
        assert exc.value.code == "DEJA_EN_COURS"

    # Une fois libre, ancrer démarre et tient le verrou archives pendant son exécution
    o = lancer_ordre(cfg, "ancrer", {"autorite": "freetsa"})
    with pytest.raises(ErreurTrone) as exc2:
        with verrou_exclusif(cfg.verrou_archives, bloquant=False):
            pass
    assert exc2.value.code == "DEJA_EN_COURS"

    final = _attendre_fin(cfg, o["id"])
    assert final["statut"] == "termine"

    # Après la fin, le verrou archives est libéré
    with verrou_exclusif(cfg.verrou_archives, bloquant=False):
        pass


def test_recuperer_ordres_interrompus_passe_verrou_libre_a_interrompu(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    dossier = cfg.ordres_dossier / "ordre-orphelin-1"
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "run.lock").write_text("", encoding="utf-8")
    (dossier / "ordre.json").write_text(
        json.dumps(
            {
                "id": "ordre-orphelin-1",
                "type": "banc",
                "statut": "en_cours",
                "debut": "2026-12-18T01:00:00+01:00",
                "fin": None,
                "pid": 999999,
                "code_retour": None,
                "params": {},
            }
        ),
        encoding="utf-8",
    )

    recuperes = recuperer_ordres_interrompus(cfg)
    assert recuperes == ["ordre-orphelin-1"]
    info = ordre(cfg, "ordre-orphelin-1")
    assert info["statut"] == "interrompu"
    assert info["fin"] is not None


def test_lancer_ordre_banc_passe_arguments_exacts_et_extrait_verdict(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    bin_dir = tmp_path / "faux-bin-banc"
    bin_dir.mkdir()
    trace = tmp_path / "banc-args.json"
    faux_banc = _creer_faux_binaire(
        bin_dir,
        "banc",
        f"""
import json, sys
from pathlib import Path
Path({str(trace)!r}).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
print("20261218-031500-abc123 : promouvoir", flush=True)
print("Le challenger gagne 1 cas.", flush=True)
""",
    )
    cfg = replace(
        env_trone["cfg"],
        binaires={**env_trone["cfg"].binaires, "banc": faux_banc},
    )
    o = lancer_ordre(
        cfg,
        "banc",
        {
            "cartouche": "tests-python",
            "challenger": "veille-ia",
            "ref": env_trone["sha_v2"],
            "champion": f"veille-ia@{env_trone['sha_v1']}",
            "passages": 3,
        },
    )
    final = _attendre_fin(cfg, o["id"])
    assert final["statut"] == "termine"
    assert final["code_retour"] == 0
    assert final["verdict"] == {
        "experience": "20261218-031500-abc123",
        "decision": "promouvoir",
    }
    args = json.loads(trace.read_text(encoding="utf-8"))
    assert args == [
        "--depot-banc",
        str(cfg.depot_banc),
        "comparer",
        "tests-python",
        "--challenger",
        f"{env_trone['depot_cible']}@{env_trone['sha_v2']}",
        "--passages",
        "3",
        "--champion",
        f"{env_trone['depot_cible']}@{env_trone['sha_v1']}",
    ]
    # Journal Vigie écrit avec agent = trone
    journaux = list((cfg.labo / "journal").glob("*.jsonl"))
    assert len(journaux) == 1
    lignes = [json.loads(l) for l in journaux[0].read_text(encoding="utf-8").splitlines() if l.strip()]
    assert any(l["agent"] == "trone" and o["id"] in l["detail"] for l in lignes)


def test_lancer_ordre_echec_popen_passe_ordre_a_erreur_et_relance(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    cfg = env_trone["cfg"]

    def _popen_ko(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("Popen refusé simulé")

    monkeypatch.setattr(subprocess, "Popen", _popen_ko)
    with pytest.raises(OSError, match="Popen refusé simulé"):
        lancer_ordre(cfg, "veille", {})

    liste = ordres(cfg)
    assert len(liste) == 1
    assert liste[0]["statut"] == "erreur"
    assert liste[0]["fin"] is not None
    assert "Popen refusé simulé" in str(liste[0].get("erreur") or "")


def test_lancer_ordre_lanceur_mort_avant_pret_passe_ordre_a_erreur(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    cfg = env_trone["cfg"]
    vrai_popen = subprocess.Popen

    for code_sortie in (2, 0):
        def _popen_mort(_cmd: Any, **kwargs: Any) -> Any:
            return vrai_popen(
                [sys.executable, "-c", f"import sys; sys.exit({code_sortie})"],
                **kwargs,
            )

        monkeypatch.setattr(subprocess, "Popen", _popen_mort)
        with pytest.raises(ErreurTrone) as exc:
            lancer_ordre(cfg, "veille", {})
        assert exc.value.code == "ECHEC_LANCEMENT"

    liste = ordres(cfg)
    assert len(liste) == 2
    for o in liste:
        assert o["statut"] == "erreur"
        assert o["fin"] is not None
