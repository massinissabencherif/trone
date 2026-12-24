"""Fixtures communes pour les tests du noyau du Trône."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

import pytest


def _charger_dependances_editables_masquees() -> None:
    """Contourne l'ignorance par Python 3.12+ des .pth ayant UF_HIDDEN sur macOS."""
    purelib = Path(sysconfig.get_path("purelib") or "")
    for module_nom in ("calculateur", "enclume"):
        if importlib.util.find_spec(module_nom) is not None:
            continue
        pth = purelib / f"{module_nom}.pth"
        if not pth.is_file():
            continue
        for ligne in pth.read_text(encoding="utf-8").splitlines():
            chemin = ligne.strip()
            if chemin and not chemin.startswith("#") and chemin not in sys.path:
                sys.path.append(chemin)


_charger_dependances_editables_masquees()

CARTOUCHE_TESTS_PYTHON = """\
nom = "tests-python"
description = "Détection de régressions dans une suite de tests Python figée"
version = 1
image = "python"
reseau = "paquets"
duree = 900
memoire = 3072
cpus = 2
commande_noter = "sh epreuve/noter.sh"
mode_verdict = "non-regression"
passages = 2
figer = ["tests"]
cas_attendus = "champion"

[metrique]
nom = "tests réussis"
type = "binaire"
sens = "max"
"""


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def init_depot_git(dossier: Path, *, fichiers: dict[str, str] | None = None) -> tuple[Path, str]:
    """Crée un dépôt Git temporaire sans signature GPG et retourne (chemin, sha_head)."""
    dossier.mkdir(parents=True, exist_ok=True)
    git(dossier, "init", "-b", "main")
    git(dossier, "config", "user.name", "Test Trone")
    git(dossier, "config", "user.email", "test@trone.local")
    git(dossier, "config", "commit.gpgsign", "false")
    git(dossier, "config", "tag.gpgsign", "false")
    fichiers = fichiers or {"README.md": "init\n"}
    for rel, contenu in fichiers.items():
        cible = dossier / rel
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(contenu, encoding="utf-8")
    git(dossier, "add", ".")
    git(dossier, "commit", "-m", "Initial commit")
    sha = git(dossier, "rev-parse", "HEAD").stdout.strip()
    return dossier, sha


def ajouter_commit(dossier: Path, fichiers: dict[str, str], message: str = "Commit") -> str:
    for rel, contenu in fichiers.items():
        cible = dossier / rel
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(contenu, encoding="utf-8")
    git(dossier, "add", ".")
    git(dossier, "commit", "-m", message)
    return git(dossier, "rev-parse", "HEAD").stdout.strip()


def creer_depot_archives(base: Path) -> tuple[Path, Path]:
    """Crée un dépôt archives temporaire + remote nu, signature désactivée."""
    remote = base / "archives-remote.git"
    remote.mkdir(parents=True, exist_ok=True)
    git(remote, "init", "--bare", "-b", "main")

    depot = base / "archives"
    init_depot_git(
        depot,
        fichiers={
            "README.md": "# Archives test\n",
            "registre/registre.jsonl": "",
            "catalogue/outil/mon-outil.json": json.dumps(
                {
                    "schema_version": 1,
                    "id": "forge:outil:mon-outil",
                    "nom": "mon-outil",
                    "type": "outil",
                    "resume": "Outil de supervision du VPS et des agents",
                    "description": "Surveille les services du VPS.",
                    "usage": "mon-outil status",
                    "statut": "en-service",
                    "etiquettes": ["vps", "surveillance"],
                    "ou": {"depot": "mon-outil", "chemin": ".", "commit": "a" * 40},
                    "origine": {
                        "projet": "forge",
                        "date": "2026-12-18",
                        "decision": "initiale",
                        "sceau": "0" * 12,
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        },
    )
    git(depot, "remote", "add", "origin", str(remote))
    git(depot, "push", "-u", "origin", "main")
    return depot, remote


def creer_depot_banc(base: Path) -> tuple[Path, str]:
    depot = base / "banc"
    return init_depot_git(
        depot,
        fichiers={
            "cartouches/tests-python/cartouche.toml": CARTOUCHE_TESTS_PYTHON,
            "cartouches/tests-python/epreuve/noter.sh": "#!/bin/sh\nexit 0\n",
        },
    )


def creer_experience(
    labo: Path,
    ident: str,
    *,
    cartouche: str = "tests-python",
    champion_depot: Path,
    champion_sha: str,
    challenger_depot: Path,
    challenger_sha: str,
    epreuve_sha: str = "e" * 40,
    tests_sha: str | None = None,
    decision: str = "promouvoir",
    statut: str = "terminee",
    cree_le: str = "2026-12-18T01:00:00+01:00",
    termine_le: str = "2026-12-18T01:10:00+01:00",
    tests_du_challenger: bool = False,
    cas_gagnes: list[str] | None = None,
    cas_perdus: list[str] | None = None,
    cas_instables: list[str] | None = None,
    explications: list[str] | None = None,
    rapport_texte: str | None = None,
) -> Path:
    dossier = labo / "banc" / "experiences" / ident
    dossier.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {
        "id": ident,
        "cree_le": cree_le,
        "termine_le": termine_le,
        "statut": statut,
        "cartouche": cartouche,
        "champion": f"{champion_depot}@{champion_sha}",
        "challenger": f"{challenger_depot}@{challenger_sha}",
        "tests_de": f"{challenger_depot}@{tests_sha or challenger_sha}",
        "passages": 2,
        "graine": None,
        "empreintes": {
            "champion": champion_sha,
            "challenger": challenger_sha,
            "tests": tests_sha or challenger_sha,
            "epreuve": epreuve_sha,
        },
        "tests_du_challenger": tests_du_challenger,
    }
    (dossier / "experience.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    verdict = {
        "decision": decision,
        "explications": explications
        if explications is not None
        else ["Le challenger ne régresse sur aucun cas et gagne 1 cas."],
        "details": {
            "cas_gagnes": cas_gagnes if cas_gagnes is not None else ["test_ok"],
            "cas_perdus": cas_perdus if cas_perdus is not None else [],
            "cas_instables": cas_instables if cas_instables is not None else [],
        },
    }
    (dossier / "verdict.json").write_text(
        json.dumps(verdict, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (dossier / "rapport.md").write_text(
        rapport_texte or f"# Rapport {ident}\n\nDécision : {decision}\n",
        encoding="utf-8",
    )
    return dossier


@pytest.fixture
def cle_ed25519(tmp_path: Path) -> tuple[Path, str, str]:
    """Génère une vraie clé ed25519 temporaire pour signer et vérifier."""
    dossier = tmp_path / "cles"
    dossier.mkdir(parents=True, exist_ok=True)
    cle_privee = dossier / "id_ed25519"
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(cle_privee), "-q"],
        check=True,
    )
    cle_publique = (dossier / "id_ed25519.pub").read_text(encoding="utf-8").strip()
    return cle_privee, cle_publique, "massi@forge.local"


@pytest.fixture(autouse=True)
def _isoler_sys_modules_atelier() -> Any:
    """Purge les modules `atelier.*` et `assistant.*` de `sys.modules` et des registres entre tests."""
    def _purger() -> None:
        mod_conf = sys.modules.get("trone.noyau.confinement")
        if mod_conf is not None and hasattr(mod_conf, "purger_paquet"):
            mod_conf.purger_paquet("atelier")
            mod_conf.purger_paquet("assistant")
        for nom in [
            k
            for k in list(sys.modules)
            if k == "atelier"
            or k.startswith("atelier.")
            or k == "assistant"
            or k.startswith("assistant.")
        ]:
            sys.modules.pop(nom, None)

    _purger()
    try:
        yield
    finally:
        _purger()


@pytest.fixture
def env_trone(tmp_path: Path, cle_ed25519: tuple[Path, str, str]) -> dict[str, Any]:
    """Prépare un environnement complet et isolé dans tmp_path."""
    from trone.noyau.config import Config

    cle_privee, cle_publique, principal = cle_ed25519
    labo = tmp_path / "labo-ia"
    labo.mkdir(parents=True, exist_ok=True)
    hub = tmp_path / "hub"
    hub.mkdir(parents=True, exist_ok=True)
    hub_mcp = tmp_path / "hub-mcp"
    hub_mcp.mkdir(parents=True, exist_ok=True)

    archives, remote = creer_depot_archives(tmp_path)
    depot_banc, epreuve_sha = creer_depot_banc(tmp_path)
    depot_cible, sha_v1 = init_depot_git(tmp_path / "veille-ia", fichiers={"app.py": "v = 1\n"})
    sha_v2 = ajouter_commit(depot_cible, {"app.py": "v = 2\n"}, "v2")
    sha_v3 = ajouter_commit(depot_cible, {"app.py": "v = 3\n"}, "v3")

    cfg = Config(
        labo=labo,
        hub=hub,
        archives=archives,
        depot_banc=depot_banc,
        hub_mcp=hub_mcp,
        atelier=tmp_path / "atelier" / "src",
        assistant=tmp_path / "assistant" / "src",
        adresse="127.0.0.1",
        port=8766,
        cle_publique=cle_publique,
        principal=principal,
        signataire=Path("/usr/bin/ssh-keygen"),
        depots_connus={"veille-ia": depot_cible},
        binaires={"banc": "banc", "veille-vps": "veille-vps", "archives": "archives"},
        delai_signature=30,
    )
    return {
        "cfg": cfg,
        "tmp_path": tmp_path,
        "labo": labo,
        "hub": hub,
        "archives": archives,
        "remote": remote,
        "depot_banc": depot_banc,
        "epreuve_sha": epreuve_sha,
        "depot_cible": depot_cible,
        "sha_v1": sha_v1,
        "sha_v2": sha_v2,
        "sha_v3": sha_v3,
        "cle_privee": cle_privee,
        "cle_publique": cle_publique,
        "principal": principal,
    }


@pytest.fixture(autouse=True)
def _git_local_autorise(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dans l'Enclume, `GIT_ALLOW_PROTOCOL=https` interdit les dépôts locaux (`file`).

    Les tests poussent vers des dépôts nus temporaires : on lève cette restriction pour eux seuls.
    """
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL", raising=False)
