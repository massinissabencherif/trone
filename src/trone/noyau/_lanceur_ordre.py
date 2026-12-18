"""Processus détaché exécutant un ordre du Trône sous verrou run.lock (+ archives.lock si ancrage)."""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from ._outils import ecrire_json_atomique, journaliser_vigie, maintenant_iso

_RE_VERDICT_BANC = re.compile(
    r"^([A-Za-z0-9._-]+)\s*:\s*(promouvoir|rejeter|equivalents|indecis|instable)\s*$"
)


def _maj_ordre(fichier: Path, **champs: Any) -> dict[str, Any]:
    donnees = json.loads(fichier.read_text(encoding="utf-8"))
    donnees.update(champs)
    ecrire_json_atomique(fichier, donnees)
    return donnees


def _acquerir_verrou(chemin: Path, *, retries: int = 1, pause: float = 0.02) -> int | None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(chemin), os.O_CREAT | os.O_RDWR, 0o600)
    for tentative in range(retries):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if tentative + 1 < retries:
                time.sleep(pause)
    os.close(fd)
    return None


def _extraire_verdict_banc(log_path: Path) -> dict[str, str] | None:
    if not log_path.is_file():
        return None
    try:
        lignes = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for ligne in reversed(lignes[-50:]):
        m = _RE_VERDICT_BANC.match(ligne.strip())
        if m:
            return {"experience": m.group(1), "decision": m.group(2)}
    return None


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        return 2
    dossier = Path(args[0])
    fichier_ordre = dossier / "ordre.json"
    fichier_lanceur = dossier / "lanceur.json"
    fichier_pret = dossier / ".pret"
    fichier_log = dossier / "sortie.log"

    spec = json.loads(fichier_lanceur.read_text(encoding="utf-8"))
    cmd: list[str] = spec["cmd"]
    labo = Path(spec["labo"])
    archives = Path(spec["archives"])
    ordre_id: str = spec["id"]
    type_ordre: str = spec["type"]
    verrou_archives_str: str | None = spec.get("verrou_archives")

    fd_run = _acquerir_verrou(dossier / "run.lock", retries=1)
    if fd_run is None:
        return 1

    fd_archives: int | None = None
    try:
        if verrou_archives_str:
            fd_archives = _acquerir_verrou(Path(verrou_archives_str), retries=25, pause=0.02)
            if fd_archives is None:
                _maj_ordre(
                    fichier_ordre,
                    statut="erreur",
                    fin=maintenant_iso(),
                    code_retour=-1,
                    erreur="Verrou Archives occupé",
                )
                fichier_pret.write_text("echec_verrou\n", encoding="utf-8")
                return 1

        _maj_ordre(fichier_ordre, pid=os.getpid(), statut="en_cours")
        fichier_pret.write_text("ok\n", encoding="utf-8")

        env = os.environ.copy()
        env["LABO_IA_DIR"] = str(labo)
        env["ARCHIVES_RACINE"] = str(archives)

        with fichier_log.open("wb") as log_flux:
            try:
                proc = subprocess.Popen(
                    cmd,
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    stdout=log_flux,
                    stderr=subprocess.STDOUT,
                    env=env,
                )
                code = proc.wait()
            except OSError as exc:
                log_flux.write(f"Impossible de lancer {cmd[0]} : {exc}\n".encode("utf-8"))
                log_flux.flush()
                code = 127

        statut_final = "termine" if code == 0 else "erreur"
        verdict_banc = _extraire_verdict_banc(fichier_log) if type_ordre == "banc" else None
        _maj_ordre(
            fichier_ordre,
            fin=maintenant_iso(),
            code_retour=code,
            statut=statut_final,
            verdict=verdict_banc,
        )
        journaliser_vigie(
            labo,
            type_evenement="ordre",
            resume=f"Fin ordre {type_ordre} ({statut_final})",
            detail=f"ordre {ordre_id}, code {code}",
            session=f"trone-{ordre_id}",
            statut=statut_final,
        )
        return 0
    finally:
        if fd_archives is not None:
            try:
                fcntl.flock(fd_archives, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(fd_archives)
        try:
            fcntl.flock(fd_run, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd_run)


if __name__ == "__main__":
    raise SystemExit(main())
