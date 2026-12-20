"""Tests TDD pour trone.noyau.config."""

from __future__ import annotations

from pathlib import Path

import pytest

from trone.noyau.config import Config, charger_config
from trone.noyau.erreurs import ErreurTrone


def test_valeurs_par_defaut_sans_fichier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRONE_CONFIG", str(tmp_path / "inexistant.toml"))
    monkeypatch.delenv("LABO_IA_DIR", raising=False)
    cfg = charger_config()
    assert isinstance(cfg, Config)
    assert cfg.labo == Path.home() / ".labo-ia"
    assert cfg.hub == Path.home() / "Desktop" / "hub"
    assert cfg.archives == Path.home() / "Desktop" / "archives"
    assert cfg.depot_banc == Path.home() / "Desktop" / "banc"
    assert cfg.hub_mcp == Path.home() / "Desktop" / "hub-mcp"
    assert cfg.atelier == Path.home() / "Desktop" / "atelier" / "src"
    assert cfg.adresse == "127.0.0.1"
    assert cfg.port == 8766
    assert cfg.signataire == Path.home() / ".local" / "bin" / "forge-signer"
    assert cfg.delai_signature == 60
    assert set(cfg.binaires.keys()) == {"banc", "veille-vps", "archives"}


def test_lecture_config_toml_complete_et_tilde(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        """
[chemins]
labo = "~/mon-labo"
hub = "~/mon-hub"
archives = "~/mes-archives"
depot_banc = "~/mon-banc"
hub_mcp = "~/mon-hub-mcp"
atelier = "~/mon-atelier/src"

[serveur]
adresse = "127.0.0.1"
port = 9001

[signature]
cle_publique = "ecdsa-sha2-nistp384 AAAAE2VjZHNhLXNoYTItbmlzdHAzODQ="
principal = "massi@forge"
signataire = "~/bin/mon-signataire"
delai_signature = 45

[depots_connus]
veille-ia = "~/Desktop/veille-ia"
trone = "~/Desktop/trone"

[binaires]
banc = "/opt/bin/banc"
veille-vps = "/opt/bin/veille-vps"
archives = "/opt/bin/archives"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("TRONE_CONFIG", str(cfg_file))
    cfg = charger_config()
    assert cfg.labo == Path.home() / "mon-labo"
    assert cfg.hub == Path.home() / "mon-hub"
    assert cfg.archives == Path.home() / "mes-archives"
    assert cfg.depot_banc == Path.home() / "mon-banc"
    assert cfg.hub_mcp == Path.home() / "mon-hub-mcp"
    assert cfg.atelier == Path.home() / "mon-atelier" / "src"
    assert cfg.port == 9001
    assert cfg.cle_publique.startswith("ecdsa-sha2-nistp384 ")
    assert cfg.principal == "massi@forge"
    assert cfg.signataire == Path.home() / "bin" / "mon-signataire"
    assert cfg.delai_signature == 45
    assert cfg.depots_connus["veille-ia"] == Path.home() / "Desktop" / "veille-ia"
    assert cfg.binaires["banc"] == "/opt/bin/banc"
    assert cfg.binaires["veille-vps"] == "/opt/bin/veille-vps"
    assert cfg.binaires["archives"] == "/opt/bin/archives"


def test_chemins_manquants_signale_absents(tmp_path: Path) -> None:
    existant = tmp_path / "ok"
    existant.mkdir()
    cfg = Config(
        labo=existant,
        hub=tmp_path / "hub-absent",
        archives=existant,
        depot_banc=tmp_path / "banc-absent",
        hub_mcp=tmp_path / "hub-mcp-absent",
        depots_connus={"foo": tmp_path / "foo-absent"},
    )
    manquants = cfg.chemins_manquants()
    assert any("hub" in m for m in manquants)
    assert any("depot_banc" in m or "banc" in m.lower() for m in manquants)
    assert any("hub_mcp" in m for m in manquants)
    assert any("foo" in m for m in manquants)
    assert not any("archives" in m for m in manquants)


def test_toml_invalide_leve_erreur_trone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "casse.toml"
    cfg_file.write_text("[chemins\ninvalide", encoding="utf-8")
    monkeypatch.setenv("TRONE_CONFIG", str(cfg_file))
    with pytest.raises(ErreurTrone) as exc:
        charger_config()
    assert exc.value.code == "CONFIG_INVALIDE"


@pytest.mark.parametrize("mauvaise_adresse", ["0.0.0.0", "localhost", "::1", "192.168.1.10", ""])
def test_adresse_autre_que_127_0_0_1_refusee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mauvaise_adresse: str
) -> None:
    cfg_file = tmp_path / "bad-host.toml"
    cfg_file.write_text(f'[serveur]\nadresse = "{mauvaise_adresse}"\n', encoding="utf-8")
    monkeypatch.setenv("TRONE_CONFIG", str(cfg_file))
    with pytest.raises(ErreurTrone) as exc_toml:
        charger_config()
    assert exc_toml.value.code == "CONFIG_INVALIDE"

    with pytest.raises(ErreurTrone) as exc_direct:
        Config(adresse=mauvaise_adresse)
    assert exc_direct.value.code == "CONFIG_INVALIDE"


def test_depots_connus_defaut_depots_git_forge_a_cote_du_hub_sans_hub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.conftest import init_depot_git
    from trone.noyau.config import DEPOTS_FORGE_DEFAUT

    assert set(DEPOTS_FORGE_DEFAUT) == {
        "banc",
        "calculateur",
        "enclume",
        "archives",
        "livre",
        "trone",
        "veille-ia",
        "labo-moniteur",
        "hub-mcp",
    }
    assert "hub" not in DEPOTS_FORGE_DEFAUT

    bureau = tmp_path / "Bureau"
    # hub est un dépôt git, mais ne doit PAS être proposé comme dépôt connu par défaut
    hub, _ = init_depot_git(bureau / "hub")
    # Quelques dépôts de code de la Forge (dépôts git valides)
    attendus = ("banc", "calculateur", "enclume", "archives", "trone", "veille-ia", "hub-mcp")
    for nom in attendus:
        init_depot_git(bureau / nom)
    # Dossier de la liste SANS .git -> ignoré
    (bureau / "livre").mkdir(parents=True)
    # Dépôt git hors liste Forge -> ignoré par défaut
    init_depot_git(bureau / "autre-depot")

    cfg_file = tmp_path / "trone.toml"
    cfg_file.write_text(f'[chemins]\nhub = "{hub}"\n', encoding="utf-8")
    monkeypatch.setenv("TRONE_CONFIG", str(cfg_file))

    cfg = charger_config()
    assert set(cfg.depots_connus.keys()) == set(attendus)
    assert "hub" not in cfg.depots_connus
    assert "livre" not in cfg.depots_connus
    assert "autre-depot" not in cfg.depots_connus
    for nom in attendus:
        assert cfg.depots_connus[nom] == bureau / nom


def test_depots_connus_config_trone_remplace_defaut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.conftest import init_depot_git

    bureau = tmp_path / "Bureau"
    hub, _ = init_depot_git(bureau / "hub")
    init_depot_git(bureau / "banc")
    perso, _ = init_depot_git(bureau / "mon-depot")

    cfg_file = tmp_path / "trone-override.toml"
    cfg_file.write_text(
        f'[chemins]\nhub = "{hub}"\n\n[depots_connus]\nmon-depot = "{perso}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("TRONE_CONFIG", str(cfg_file))

    cfg = charger_config()
    assert cfg.depots_connus == {"mon-depot": perso}

