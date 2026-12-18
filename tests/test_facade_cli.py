"""Tests TDD pour la façade trone.noyau et la CLI trone.__main__."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import creer_experience
from trone import __main__ as cli
from trone import noyau
from trone.noyau.signature import SignataireCleFichier


def _port_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_facade_etat_complet_et_serialisable_en_json(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    creer_experience(
        env_trone["labo"],
        "exp-facade-1",
        champion_depot=env_trone["depot_cible"],
        champion_sha=env_trone["sha_v1"],
        challenger_depot=env_trone["depot_cible"],
        challenger_sha=env_trone["sha_v2"],
    )

    etat = noyau.etat(cfg)
    assert etat["version_api"] == 1
    assert set(etat.keys()) >= {
        "version_api",
        "brief",
        "approbations",
        "avancement",
        "ordres",
        "archives",
        "avertissements",
    }
    assert etat["approbations"]["total"] == 1
    assert etat["approbations"]["par_cartouche"] == {"tests-python": 1}

    # Vérifie que TOUS les retours de la façade sont sérialisables en JSON brut
    json.dumps(etat, ensure_ascii=False)
    json.dumps(noyau.file_approbation(cfg), ensure_ascii=False)
    json.dumps(noyau.rapport(cfg, "exp-facade-1"), ensure_ascii=False)
    json.dumps(noyau.etat_archives(cfg), ensure_ascii=False)
    json.dumps(noyau.options_ordres(cfg), ensure_ascii=False)
    json.dumps(noyau.ordres(cfg), ensure_ascii=False)
    json.dumps(noyau.brief(cfg), ensure_ascii=False)
    json.dumps(noyau.idees(cfg), ensure_ascii=False)
    json.dumps(noyau.avancement(cfg), ensure_ascii=False)
    json.dumps(noyau.chercher(cfg, "vps"), ensure_ascii=False)


def test_cli_start_status_stop_avec_faux_serveur(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    port = _port_libre()
    cfg = replace(env_trone["cfg"], port=port)

    # Faux serveur HTTP répondant 200 sur /api/sante
    faux_srv = tmp_path / "faux_serveur.py"
    faux_srv.write_text(
        f"""import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/sante":
            corps = json.dumps({{"ok": True, "service": "trone"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)
        else:
            self.send_response(404)
            self.end_headers()
    def log_message(self, *args):
        pass

HTTPServer(("127.0.0.1", {port}), H).serve_forever()
""",
        encoding="utf-8",
    )

    urls_ouvertes: list[str] = []

    try:
        # Avant démarrage : status signale arrêté
        st0 = cli.statut_serveur(cfg)
        assert st0["en_marche"] is False

        # start avec faux serveur
        code = cli.demarrer_serveur(
            cfg,
            commande_serveur=[sys.executable, str(faux_srv)],
            ouvrir_url=urls_ouvertes.append,
            delai_demarrage=5.0,
        )
        assert code == 0
        assert cfg.serveur_pid_chemin.is_file()
        assert urls_ouvertes == [f"http://127.0.0.1:{port}"]

        st1 = cli.statut_serveur(cfg)
        assert st1["en_marche"] is True
        assert st1["pid"] == int(cfg.serveur_pid_chemin.read_text(encoding="utf-8").strip())

        # stop arrête le pid enregistré et nettoie serveur.pid
        code_stop = cli.arreter_serveur(cfg)
        assert code_stop == 0
        assert not cfg.serveur_pid_chemin.exists()
        assert cli.statut_serveur(cfg)["en_marche"] is False
    finally:
        # Nettoyage garanti même en cas d'échec d'assertion
        if cfg.serveur_pid_chemin.is_file():
            cli.arreter_serveur(cfg)


def test_cli_start_refuse_si_port_pris_par_autre_chose(env_trone: dict[str, Any]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port_pris = int(s.getsockname()[1])
        cfg = replace(env_trone["cfg"], port=port_pris)
        urls: list[str] = []
        code = cli.demarrer_serveur(
            cfg,
            commande_serveur=[sys.executable, "-c", "import time; time.sleep(5)"],
            ouvrir_url=urls.append,
            delai_demarrage=1.0,
        )
        assert code == 1
        assert urls == []
        assert not cfg.serveur_pid_chemin.exists()


def test_cli_verifier_promotion_et_python_m_trone_status(
    env_trone: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    creer_experience(
        env_trone["labo"],
        "exp-cli-verif",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    noyau.promouvoir(
        cfg,
        "exp-cli-verif",
        champion_attendu=v1,
        signataire=SignataireCleFichier(env_trone["cle_privee"]),
    )

    # Écrit un config.toml temporaire pour la CLI
    cfg_toml = tmp_path / "trone.toml"
    cfg_toml.write_text(
        f"""
[chemins]
labo = {str(cfg.labo)!r}
hub = {str(cfg.hub)!r}
archives = {str(cfg.archives)!r}
depot_banc = {str(cfg.depot_banc)!r}
hub_mcp = {str(cfg.hub_mcp)!r}

[signature]
cle_publique = {cfg.cle_publique!r}
principal = {cfg.principal!r}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("TRONE_CONFIG", str(cfg_toml))

    rc = cli.main(["verifier-promotion", "exp-cli-verif"])
    assert rc == 0
    sortie_txt = capsys.readouterr().out
    assert "valide" in sortie_txt.lower()

    # Vérifie aussi l'exécution en sous-processus : python -m trone status
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env = {**os.environ, "TRONE_CONFIG": str(cfg_toml), "PYTHONPATH": src_dir}
    proc = subprocess.run(
        [sys.executable, "-m", "trone", "status"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0
    assert "arrêté" in proc.stdout.lower()
