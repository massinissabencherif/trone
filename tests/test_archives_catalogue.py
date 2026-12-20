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
    index_tmp_file = tmp_path / "index-tmp-path.txt"
    index_reel = archives_dir / ".git" / "index"
    index_octets_avant = index_reel.read_bytes()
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
# Vérifie que git commit utilise un index temporaire isolé et simule un verrou dessus
git_index = os.environ.get("GIT_INDEX_FILE", "")
Path({str(index_tmp_file)!r}).write_text(git_index, encoding="utf-8")
if git_index:
    lock_tmp = Path(git_index + ".lock")
    if not lock_tmp.exists():
        lock_tmp.write_text("lock-cree-par-ce-commit\\n", encoding="utf-8")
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

        # L'index temporaire isolé et son verrou ont été nettoyés ; aucun verrou sur le dépôt réel
        index_tmp_str = index_tmp_file.read_text(encoding="utf-8").strip()
        assert index_tmp_str
        index_tmp = Path(index_tmp_str)
        assert index_tmp.resolve() != index_reel.resolve()
        assert not index_tmp.exists()
        assert not Path(index_tmp_str + ".lock").exists()
        assert not index_tmp.parent.exists()
        assert not index_lock.exists()
        assert not list((archives_dir / ".git").glob("next-index-*.lock"))

        # État du dépôt et index réel inchangés : pas de nouveau commit, entrée toujours en attente
        assert index_reel.read_bytes() == index_octets_avant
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


def test_enregistrer_commit_reussi_a_la_frontiere_du_delai_conclut_succes(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    import os
    import signal
    import sys
    from dataclasses import replace

    cfg = replace(env_trone["cfg"], delai_signature=1)
    archives_dir: Path = env_trone["archives"]

    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:frontiere-delai-1",
        objet="Décision signée juste avant expiration du délai",
        empreintes={},
        origine="trone",
    )
    ancrage_dir = archives_dir / "registre" / "ancrages"
    ancrage_dir.mkdir(parents=True, exist_ok=True)
    (ancrage_dir / "frontiere.tsr").write_bytes(b"jeton-frontiere")

    pid_hook_file = tmp_path / "hook-post-commit.pid"
    hook_post_commit = archives_dir / ".git" / "hooks" / "post-commit"
    hook_post_commit.parent.mkdir(parents=True, exist_ok=True)
    hook_post_commit.write_text(
        f"""#!{sys.executable}
import os
import time
from pathlib import Path

# Le commit est déjà signé et HEAD a déjà avancé ; ce hook maintient le groupe
# de processus actif jusqu'à l'expiration de communicate(timeout=1).
Path({str(pid_hook_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
time.sleep(60)
""",
        encoding="utf-8",
    )
    hook_post_commit.chmod(0o755)

    git(archives_dir, "config", "commit.gpgsign", "true")
    git(archives_dir, "config", "gpg.format", "ssh")
    git(archives_dir, "config", "user.signingkey", str(env_trone["cle_privee"]))
    git(archives_dir, "config", "gpg.ssh.program", "/usr/bin/ssh-keygen")

    head_avant = git(archives_dir, "rev-parse", "HEAD").stdout.strip()
    nb_commits_avant = int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip())

    try:
        res = enregistrer(cfg)

        assert res["commite"] is True
        assert res["envoye"] is True
        assert res["envoi_en_attente"] is False

        head_apres = git(archives_dir, "rev-parse", "HEAD").stdout.strip()
        assert head_apres != head_avant
        assert res["commit"] == head_apres
        assert int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip()) == nb_commits_avant + 1
        assert git(archives_dir, "rev-parse", "origin/main").stdout.strip() == head_apres

        # Vérifie que le commit est signé et contient bien l'entrée et l'ancrage attendus
        assert "-----BEGIN SSH SIGNATURE-----" in git(archives_dir, "cat-file", "-p", "HEAD").stdout
        fichiers_commites = git(
            archives_dir, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
        ).stdout.splitlines()
        assert sorted(fichiers_commites) == ["registre/ancrages/frontiere.tsr", "registre/registre.jsonl"]
        contenu_head = git(archives_dir, "show", "HEAD:registre/registre.jsonl").stdout
        assert "forge:decision:frontiere-delai-1" in contenu_head

        # Le processus post-commit du groupe a bien été arrêté et récolté
        assert pid_hook_file.is_file()
        pid_hook = int(pid_hook_file.read_text(encoding="utf-8").strip())
        with pytest.raises(ProcessLookupError):
            os.kill(pid_hook, 0)

        # L'état des archives et l'index réel sont propres après succès
        etat = etat_archives(cfg)
        assert etat["entrees_non_commitees"] == 0
        assert etat["ancrages_non_commites"] == 0
        assert etat["a_enregistrer"] is False
        assert etat["envoi_en_attente"] is False
    finally:
        if pid_hook_file.is_file():
            texte = pid_hook_file.read_text(encoding="utf-8").strip()
            if texte.isdigit():
                try:
                    os.kill(int(texte), signal.SIGKILL)
                except ProcessLookupError:
                    pass


def test_enregistrer_verrou_apparu_apres_preparation_refuse_avec_index_reel_intact(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import trone.noyau.archives as archives_mod

    cfg = env_trone["cfg"]
    archives_dir: Path = env_trone["archives"]

    # Fichier tiers déjà indexé dans l'index réel
    (archives_dir / "README.md").write_text("# Pré-indexé hors registre\n", encoding="utf-8")
    git(archives_dir, "add", "README.md")

    # Entrée et ancrage non indexés
    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:lock-apres-prep",
        objet="Décision avec verrou apparu après préparation",
        empreintes={},
        origine="trone",
    )
    ancrage_dir = archives_dir / "registre" / "ancrages"
    ancrage_dir.mkdir(parents=True, exist_ok=True)
    (ancrage_dir / "lock-apres-prep.tsr").write_bytes(b"jeton-lock")

    index_reel = archives_dir / ".git" / "index"
    index_octets_avant = index_reel.read_bytes()
    diff_cached_avant = git(archives_dir, "diff", "--cached", "--name-status").stdout
    nb_commits_avant = int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip())

    index_lock = archives_dir / ".git" / "index.lock"
    vrai_etat = archives_mod.etat_archives

    def _etat_qui_pose_verrou(c: Any) -> dict[str, Any]:
        resultat = vrai_etat(c)
        index_lock.write_text("autre-git-apparu-apres-prep\n", encoding="utf-8")
        return resultat

    monkeypatch.setattr(archives_mod, "etat_archives", _etat_qui_pose_verrou)

    with pytest.raises(ErreurTrone) as exc:
        enregistrer(cfg)

    assert exc.value.code == "DEJA_EN_COURS"
    assert "un autre git travaille sur les archives" in exc.value.message.lower()

    # Le verrou apparu n'a pas été supprimé
    assert index_lock.is_file()
    assert index_lock.read_text(encoding="utf-8") == "autre-git-apparu-apres-prep\n"

    # L'index réel est strictement intact (aucune trace du registre ni de l'ancrage)
    assert index_reel.read_bytes() == index_octets_avant
    assert git(archives_dir, "diff", "--cached", "--name-status").stdout == diff_cached_avant
    assert int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip()) == nb_commits_avant


def test_enregistrer_echec_preserve_etat_pre_indexe_de_l_index_reel(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    import sys
    from dataclasses import replace

    cfg = replace(env_trone["cfg"], delai_signature=1)
    archives_dir: Path = env_trone["archives"]

    # Pré-indexe une première entrée du registre, un ancrage et README.md dans l'index réel
    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:pre-indexee-1",
        objet="Première entrée pré-indexée",
        empreintes={},
        origine="trone",
    )
    ancrage_dir = archives_dir / "registre" / "ancrages"
    ancrage_dir.mkdir(parents=True, exist_ok=True)
    (ancrage_dir / "pre.tsr").write_bytes(b"jeton-pre")
    (archives_dir / "README.md").write_text("# README pré-indexé\n", encoding="utf-8")
    git(archives_dir, "add", "registre/registre.jsonl", "registre/ancrages/pre.tsr", "README.md")

    # Ajoute ensuite une deuxième entrée NON indexée sur disque
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:non-indexee-2",
        objet="Deuxième entrée non indexée",
        empreintes={},
        origine="trone",
    )

    index_reel = archives_dir / ".git" / "index"
    index_octets_avant = index_reel.read_bytes()
    registre_index_avant = git(archives_dir, "show", ":registre/registre.jsonl").stdout
    ancrage_index_avant = git(archives_dir, "show", ":registre/ancrages/pre.tsr").stdout
    readme_index_avant = git(archives_dir, "show", ":README.md").stdout
    assert "forge:decision:pre-indexee-1" in registre_index_avant
    assert "forge:decision:non-indexee-2" not in registre_index_avant
    nb_commits_avant = int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip())

    # 1) Échec immédiat de git commit (signataire qui refuse)
    signataire_echec = tmp_path / "signataire-echec.py"
    signataire_echec.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n", encoding="utf-8")
    signataire_echec.chmod(0o755)

    git(archives_dir, "config", "commit.gpgsign", "true")
    git(archives_dir, "config", "gpg.format", "ssh")
    git(archives_dir, "config", "user.signingkey", str(env_trone["cle_privee"]))
    git(archives_dir, "config", "gpg.ssh.program", str(signataire_echec))

    with pytest.raises(ErreurTrone) as exc_echec:
        enregistrer(cfg)
    assert exc_echec.value.code == "ECHEC_COMMIT"

    assert index_reel.read_bytes() == index_octets_avant
    assert git(archives_dir, "show", ":registre/registre.jsonl").stdout == registre_index_avant
    assert git(archives_dir, "show", ":registre/ancrages/pre.tsr").stdout == ancrage_index_avant
    assert git(archives_dir, "show", ":README.md").stdout == readme_index_avant
    assert int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip()) == nb_commits_avant

    # 2) Expiration du délai Touch ID (signataire qui bloque)
    signataire_lent = tmp_path / "signataire-lent.py"
    signataire_lent.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n", encoding="utf-8")
    signataire_lent.chmod(0o755)
    git(archives_dir, "config", "gpg.ssh.program", str(signataire_lent))

    with pytest.raises(ErreurTrone) as exc_timeout:
        enregistrer(cfg)
    assert exc_timeout.value.code == "TOUCH_ID_EXPIRE"

    assert index_reel.read_bytes() == index_octets_avant
    assert git(archives_dir, "show", ":registre/registre.jsonl").stdout == registre_index_avant
    assert git(archives_dir, "show", ":registre/ancrages/pre.tsr").stdout == ancrage_index_avant
    assert git(archives_dir, "show", ":README.md").stdout == readme_index_avant
    assert int(git(archives_dir, "rev-list", "--count", "HEAD").stdout.strip()) == nb_commits_avant


def test_etat_archives_lecture_pure_ne_supprime_pas_marqueur_envoi(
    env_trone: dict[str, Any],
) -> None:
    """Correction 1 : etat_archives() ne supprime jamais le marqueur d'envoi ; seules les mutations le nettoient."""
    import json

    cfg = env_trone["cfg"]
    archives_dir: Path = env_trone["archives"]

    # Place un marqueur d'envoi obsolète alors que upstream est configuré et 0 commit en avance
    marqueur = cfg.dossier_trone / "archives-envoi-attente.json"
    marqueur.parent.mkdir(parents=True, exist_ok=True)
    contenu_marqueur = json.dumps(
        {
            "archives": str(archives_dir.resolve()),
            "commit": git(archives_dir, "rev-parse", "HEAD").stdout.strip(),
            "ts_utc": "2026-12-18T10:00:00Z",
            "erreur": "ancien échec réseau",
        }
    )
    marqueur.write_text(contenu_marqueur, encoding="utf-8")

    # 1. etat_archives() est strictement en lecture pure : ne supprime ni ne modifie le marqueur
    etat = etat_archives(cfg)
    assert marqueur.is_file()
    assert marqueur.read_text(encoding="utf-8") == contenu_marqueur
    assert etat["upstream_configure"] is True
    assert etat["commits_en_avance"] == 0
    assert etat["envoi_en_attente"] is False

    # 2. La mutation enregistrer() nettoie le marqueur obsolète même s'il n'y a rien à commiter
    with pytest.raises(ErreurTrone) as exc:
        enregistrer(cfg)
    assert exc.value.code == "RIEN_A_ENREGISTRER"
    assert not marqueur.exists()

    # 3. Même nettoyage via envoyer()
    marqueur.write_text(contenu_marqueur, encoding="utf-8")
    res_env = envoyer(cfg)
    assert res_env["envoye"] is True
    assert not marqueur.exists()



