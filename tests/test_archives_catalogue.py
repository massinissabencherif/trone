"""Tests TDD pour trone.noyau.archives et trone.noyau.catalogue."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from archives.registre import Registre

from tests.conftest import git
from trone.noyau.archives import enregistrer, envoyer, etat_archives
from trone.noyau.catalogue import chercher
from trone.noyau.erreurs import ErreurTrone


def test_etat_archives_et_enregistrer_ne_stage_que_registre_et_ancrages(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    archives_dir: Path = env_trone["archives"]

    # Ajoute une entrée au registre + un ancrage + un fichier tiers non lié
    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:test-1",
        objet="Décision test",
        empreintes={},
        origine="trone",
    )
    ancrage_dir = archives_dir / "registre" / "ancrages"
    ancrage_dir.mkdir(parents=True, exist_ok=True)
    (ancrage_dir / "1-freetsa.tsr").write_bytes(b"jeton-test")
    # Fichier parasite modifié + déjà indexé + nouveau fichier hors registre
    (archives_dir / "README.md").write_text("# Modifié hors registre\n", encoding="utf-8")
    git(archives_dir, "add", "README.md")
    (archives_dir / "brouillon.txt").write_text("ne pas commiter\n", encoding="utf-8")

    etat = etat_archives(cfg)
    assert etat["nb_entrees"] == 1
    assert etat["entrees_non_commitees"] == 1
    assert etat["ancrages_non_commites"] == 1
    assert etat["a_enregistrer"] is True
    assert etat["envoi_en_attente"] is False
    assert any("README.md" in f for f in etat["autres_modifications"])

    res = enregistrer(cfg)
    assert res["commite"] is True
    assert res["envoye"] is True
    assert res["envoi_en_attente"] is False

    # Vérifie les fichiers du dernier commit : UNIQUEMENT registre.jsonl et ancrages
    fichiers_commites = git(
        archives_dir, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
    ).stdout.splitlines()
    assert sorted(fichiers_commites) == ["registre/ancrages/1-freetsa.tsr", "registre/registre.jsonl"]

    # Les fichiers tiers sont toujours non commités dans la copie de travail
    statut = git(archives_dir, "status", "--porcelain").stdout
    assert "README.md" in statut
    assert "brouillon.txt" in statut

    etat_apres = etat_archives(cfg)
    assert etat_apres["entrees_non_commitees"] == 0
    assert etat_apres["a_enregistrer"] is False
    assert etat_apres["envoi_en_attente"] is False


def test_enregistrer_push_en_echec_signale_envoi_en_attente_puis_envoyer_reussit(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    archives_dir: Path = env_trone["archives"]
    remote: Path = env_trone["remote"]

    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:test-push-fail",
        objet="Test push fail",
        empreintes={},
        origine="trone",
    )
    # Casse temporairement le remote (déplace le dépôt nu)
    remote_backup = remote.with_name("archives-remote-backup.git")
    shutil.move(str(remote), str(remote_backup))

    nb_commits_avant = int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip())
    res = enregistrer(cfg)
    nb_commits_apres = int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip())

    assert res["commite"] is True
    assert res["envoye"] is False
    assert res["envoi_en_attente"] is True
    assert nb_commits_apres == nb_commits_avant + 1

    etat = etat_archives(cfg)
    assert etat["entrees_non_commitees"] == 0
    assert etat["envoi_en_attente"] is True
    assert etat["commits_en_avance"] == 1

    # Deuxième envoyer pendant que le remote est absent échoue proprement sans recommiter
    with pytest.raises(ErreurTrone) as exc:
        envoyer(cfg)
    assert exc.value.code == "ECHEC_PUSH"
    assert int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip()) == nb_commits_apres

    # Restaure le remote : envoyer() pousse sans recommiter
    shutil.move(str(remote_backup), str(remote))
    res_envoi = envoyer(cfg)
    assert res_envoi["envoye"] is True
    assert res_envoi["envoi_en_attente"] is False
    assert int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip()) == nb_commits_apres
    assert etat_archives(cfg)["envoi_en_attente"] is False


def test_enregistrer_refuse_si_archives_verifier_echoue(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    cfg.registre_chemin.write_text("{corrompu\n", encoding="utf-8")
    with pytest.raises(ErreurTrone) as exc:
        enregistrer(cfg)
    assert exc.value.code == "ARCHIVES_INVALIDE"


def test_catalogue_chercher_retourne_champs_attendus(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    resultats = chercher(cfg, "vps")
    assert len(resultats) == 1
    fiche = resultats[0]
    assert fiche["id"] == "forge:outil:mon-outil"
    assert fiche["type"] == "outil"
    assert fiche["nom"] == "mon-outil"
    assert "VPS" in fiche["resume"]
    assert fiche["chemin"] == "catalogue/outil/mon-outil.json"

    assert chercher(cfg, "inexistant-xyz") == []
    assert chercher(cfg, "   ") == []


def test_etat_archives_conserve_envoi_en_attente_sans_upstream(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    from dataclasses import replace
    from tests.conftest import init_depot_git

    # Dépôt archives sans upstream (et même sans remote)
    arch_local = tmp_path / "archives-sans-upstream"
    init_depot_git(
        arch_local,
        fichiers={
            "README.md": "# Archives local\n",
            "registre/registre.jsonl": "",
        },
    )
    cfg_local = replace(env_trone["cfg"], archives=arch_local)

    reg = Registre(cfg_local.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:sans-upstream-1",
        objet="Décision sans upstream",
        empreintes={},
        origine="trone",
    )

    res = enregistrer(cfg_local)
    assert res["commite"] is True
    assert res["envoye"] is False
    assert res["envoi_en_attente"] is True

    # L'appel suivant à etat_archives() doit toujours signaler envoi_en_attente=True
    etat = etat_archives(cfg_local)
    assert etat["entrees_non_commitees"] == 0
    assert etat["upstream_configure"] is False
    assert etat["envoi_en_attente"] is True

    # Configurer un remote + upstream puis pousser via envoyer() doit effacer l'attente
    remote = tmp_path / "remote-nouveau.git"
    remote.mkdir()
    git(remote, "init", "--bare", "-b", "main")
    git(arch_local, "remote", "add", "origin", str(remote))
    git(arch_local, "config", "branch.main.remote", "origin")
    git(arch_local, "config", "branch.main.merge", "refs/heads/main")
    git(arch_local, "config", "push.autoSetupRemote", "true")

    res_envoi = envoyer(cfg_local)
    assert res_envoi["envoye"] is True
    assert res_envoi["envoi_en_attente"] is False
    assert etat_archives(cfg_local)["envoi_en_attente"] is False


def test_etat_archives_detecte_avance_par_rapport_a_branche_distante_sans_upstream(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    archives_dir: Path = env_trone["archives"]

    # Retire explicitement l'upstream de main tout en gardant origin/main présent
    git(archives_dir, "branch", "--unset-upstream")

    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:unset-upstream-1",
        objet="Décision après unset-upstream",
        empreintes={},
        origine="trone",
    )

    res = enregistrer(cfg)
    assert res["commite"] is True
    assert res["envoye"] is False
    assert res["envoi_en_attente"] is True

    etat = etat_archives(cfg)
    assert etat["upstream_configure"] is False
    assert etat["envoi_en_attente"] is True
    assert etat["commits_en_avance"] == 1


def test_enregistrer_timeout_signature_tue_groupe_retire_index_lock_et_laisse_depot_propre(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    import os
    import sys
    from dataclasses import replace

    cfg = replace(env_trone["cfg"], delai_signature=1)
    archives_dir: Path = env_trone["archives"]

    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:timeout-1",
        objet="Décision avant timeout Touch ID",
        empreintes={},
        origine="trone",
    )

    pids_file = tmp_path / "signer-pids.txt"
    index_lock = archives_dir / ".git" / "index.lock"
    faux_signataire = tmp_path / "faux-ssh-signer.py"
    faux_signataire.write_text(
        f"""#!{sys.executable}
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

# Simule un sous-processus enfant (ex. ssh-keygen -Y sign) qui ignore SIGTERM
enfant = subprocess.Popen(
    [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"]
)
# Simule un verrou index.lock posé pendant ce commit si git ne l'a pas déjà posé
lock = Path({str(index_lock)!r})
if not lock.exists():
    lock.write_text("lock-cree-par-ce-commit\\n", encoding="utf-8")
Path({str(pids_file)!r}).write_text(f"{{os.getpid()}}\\n{{enfant.pid}}\\n", encoding="utf-8")
time.sleep(60)
""",
        encoding="utf-8",
    )
    faux_signataire.chmod(0o755)

    git(archives_dir, "config", "commit.gpgsign", "true")
    git(archives_dir, "config", "gpg.format", "ssh")
    git(archives_dir, "config", "user.signingkey", str(env_trone["cle_privee"].with_suffix(".pub")))
    git(archives_dir, "config", "gpg.ssh.program", str(faux_signataire))

    nb_commits_avant = int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip())

    try:
        with pytest.raises(ErreurTrone) as exc:
            enregistrer(cfg)

        assert exc.value.code == "TOUCH_ID_EXPIRE"
        assert exc.value.message == "Touch ID non confirmé à temps : rien n'a été enregistré."

        # Plus aucun processus du groupe (signataire ni enfant) ne doit être vivant
        assert pids_file.is_file()
        pids = [int(ligne) for ligne in pids_file.read_text(encoding="utf-8").splitlines() if ligne.strip()]
        assert len(pids) == 2
        for pid in pids:
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)

        # Aucun index.lock laissé sur le dépôt
        assert not index_lock.exists()
        assert not list((archives_dir / ".git").glob("next-index-*.lock"))

        # État du dépôt inchangé : pas de nouveau commit, entrée toujours en attente, index propre
        assert int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip()) == nb_commits_avant
        assert git(archives_dir, "diff", "--cached", "--name-only").stdout.strip() == ""
        etat = etat_archives(cfg)
        assert etat["entrees_non_commitees"] == 1
        assert etat["a_enregistrer"] is True
    finally:
        if pids_file.is_file():
            import signal

            for ligne in pids_file.read_text(encoding="utf-8").splitlines():
                if ligne.strip().isdigit():
                    try:
                        os.kill(int(ligne.strip()), signal.SIGKILL)
                    except ProcessLookupError:
                        pass


def test_enregistrer_refuse_si_index_lock_preexistant_sans_le_supprimer(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    archives_dir: Path = env_trone["archives"]

    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:lock-preexistant",
        objet="Décision avec verrou préexistant",
        empreintes={},
        origine="trone",
    )

    index_lock = archives_dir / ".git" / "index.lock"
    index_lock.write_text("autre-git-en-cours\n", encoding="utf-8")

    nb_commits_avant = int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip())

    with pytest.raises(ErreurTrone) as exc:
        enregistrer(cfg)

    assert "un autre git travaille sur les archives" in exc.value.message.lower()
    # Le verrou préexistant n'a PAS été touché ni supprimé
    assert index_lock.is_file()
    assert index_lock.read_text(encoding="utf-8") == "autre-git-en-cours\n"
    assert int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip()) == nb_commits_avant
    assert etat_archives(cfg)["entrees_non_commitees"] == 1

