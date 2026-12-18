"""Utilitaires internes : écritures atomiques, verrous non bloquants et journal Vigie."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import signal
import subprocess
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .erreurs import ErreurTrone

FUSEAU_PARIS = ZoneInfo("Europe/Paris")


def maintenant_iso() -> str:
    """Horodatage local (Europe/Paris) au format ISO 8601 à la seconde."""
    return datetime.now(FUSEAU_PARIS).isoformat(timespec="seconds")


def maintenant_utc_iso() -> str:
    """Horodatage UTC au format YYYY-MM-DDTHH:MM:SSZ."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ecrire_octets_atomique(fichier: Path, contenu: bytes) -> None:
    """Écrit un fichier de manière atomique via un fichier temporaire dans le même dossier."""
    fichier.parent.mkdir(parents=True, exist_ok=True)
    temporaire = fichier.with_name(f".{fichier.name}.{secrets.token_hex(6)}.tmp")
    try:
        with temporaire.open("wb") as flux:
            flux.write(contenu)
            flux.flush()
            os.fsync(flux.fileno())
        temporaire.replace(fichier)
    finally:
        try:
            temporaire.unlink()
        except FileNotFoundError:
            pass


def ecrire_texte_atomique(fichier: Path, contenu: str) -> None:
    ecrire_octets_atomique(fichier, contenu.encode("utf-8"))


def ecrire_json_atomique(fichier: Path, valeur: Any) -> None:
    texte = json.dumps(valeur, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ecrire_texte_atomique(fichier, texte)


@contextmanager
def verrou_exclusif(
    chemin: Path,
    *,
    bloquant: bool = False,
    message_occupe: str = "Une opération est déjà en cours.",
) -> Iterator[int]:
    """Acquiert un verrou fcntl.flock exclusif ; lève ErreurTrone('DEJA_EN_COURS') si occupé."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(chemin), os.O_CREAT | os.O_RDWR, 0o600)
    drapeaux = fcntl.LOCK_EX if bloquant else (fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        try:
            fcntl.flock(fd, drapeaux)
        except BlockingIOError as exc:
            raise ErreurTrone("DEJA_EN_COURS", message_occupe, {"verrou": str(chemin)}) from exc
        yield fd
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def verrou_est_tenu(chemin: Path) -> bool:
    """Indique si un verrou fcntl.flock est actuellement détenu par un autre descripteur/processus."""
    if not chemin.exists():
        return False
    fd = os.open(str(chemin), os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
    finally:
        os.close(fd)


def valider_ident(ident: str, *, nom_objet: str = "identifiant") -> str:
    """Refuse tout identifiant vide ou susceptible de traverser un chemin."""
    if (
        not isinstance(ident, str)
        or not ident
        or ident in {".", ".."}
        or "/" in ident
        or "\\" in ident
        or Path(ident).name != ident
        or any(ord(c) < 32 for c in ident)
    ):
        raise ErreurTrone("PARAMETRE_INVALIDE", f"{nom_objet} invalide : {ident!r}")
    return ident


def libelle_variante(variante: str, empreinte: str | None = None) -> str:
    """Formate '<nom-depot>@<sha7>' à partir d'une variante '<chemin>@<ref>'."""
    chemin_str, sep, ref = variante.rpartition("@")
    if not sep:
        chemin_str, ref = variante, ""
    nom_depot = Path(chemin_str).name if chemin_str else variante
    sha = empreinte or ref
    court = sha[:7] if sha else ""
    return f"{nom_depot}@{court}" if court else nom_depot


def journaliser_vigie(
    labo: Path,
    *,
    type_evenement: str,
    resume: str,
    detail: str = "",
    session: str = "trone",
    statut: str | None = None,
    projet: str | None = None,
) -> None:
    """Écrit un événement au journal de la Vigie (agent: 'trone') sans jamais lever."""
    try:
        dossier = labo / "journal"
        dossier.mkdir(parents=True, exist_ok=True)
        maintenant = datetime.now(FUSEAU_PARIS)
        ligne = {
            "v": 1,
            "ts": maintenant.isoformat(timespec="seconds"),
            "agent": "trone",
            "session": session,
            "projet": projet,
            "type": type_evenement,
            "resume": resume,
            "detail": detail,
            "statut": statut,
        }
        fichier = dossier / f"{maintenant.date().isoformat()}.jsonl"
        with fichier.open("a", encoding="utf-8") as flux:
            fcntl.flock(flux, fcntl.LOCK_EX)
            try:
                flux.write(json.dumps(ligne, ensure_ascii=False) + "\n")
                flux.flush()
            finally:
                fcntl.flock(flux, fcntl.LOCK_UN)
    except OSError:
        pass


class TimeoutGroupeExpire(subprocess.TimeoutExpired):
    """Timeout d'un sous-processus lancé dans son propre groupe, avec état d'arrêt du groupe."""

    def __init__(self, cmd: Any, timeout: float, *, groupe_mort: bool) -> None:
        super().__init__(cmd, timeout)
        self.groupe_mort = groupe_mort


def _groupe_vivant(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _tuer_groupe(
    proc: subprocess.Popen[Any],
    *,
    delai_sigterm: float = 0.5,
    delai_sigkill: float = 1.0,
) -> bool:
    """Envoie SIGTERM puis SIGKILL à tout le groupe de processus de `proc`.

    Retourne True lorsque le processus principal et tout son groupe sont confirmés morts.
    """
    pgid = proc.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass

    limite = time.monotonic() + delai_sigterm
    while time.monotonic() < limite:
        if proc.poll() is not None and not _groupe_vivant(pgid):
            return True
        time.sleep(0.02)

    if proc.poll() is None or _groupe_vivant(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass

        limite_kill = time.monotonic() + delai_sigkill
        while time.monotonic() < limite_kill:
            if proc.poll() is not None and not _groupe_vivant(pgid):
                return True
            time.sleep(0.02)

    try:
        proc.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        pass
    return proc.poll() is not None and not _groupe_vivant(pgid)


def executer_avec_groupe(
    cmd: Sequence[str],
    *,
    input_data: bytes | str | None = None,
    timeout: float = 60,
    text: bool = False,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[Any]:
    """Lance une commande dans une nouvelle session et tue tout le groupe au délai dépassé."""
    proc = subprocess.Popen(
        list(cmd),
        stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=text,
        start_new_session=True,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
    )
    try:
        stdout, stderr = proc.communicate(input=input_data, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        groupe_mort = _tuer_groupe(proc)
        for flux in (proc.stdin, proc.stdout, proc.stderr):
            if flux is not None:
                try:
                    flux.close()
                except OSError:
                    pass
        raise TimeoutGroupeExpire(cmd, timeout, groupe_mort=groupe_mort) from exc
    return subprocess.CompletedProcess(list(cmd), proc.returncode, stdout, stderr)

