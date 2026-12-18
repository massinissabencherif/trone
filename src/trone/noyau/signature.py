"""Signature cryptographique SSH (namespace forge-trone) et vérification."""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, runtime_checkable

from .config import Config
from .erreurs import ErreurTrone

NAMESPACE_TRONE = "forge-trone"


@runtime_checkable
class Signataire(Protocol):
    """Protocole de signature d'octets retournant une signature SSH armurée."""

    def signer(self, donnees: bytes) -> str: ...


def empreinte_cle_publique(cle_publique: str) -> str:
    """Calcule l'empreinte OpenSSH 'SHA256:...' d'une clé publique au format OpenSSH."""
    parties = cle_publique.strip().split()
    if len(parties) < 2:
        raise ErreurTrone("CONFIG_INVALIDE", "Clé publique OpenSSH mal formée.")
    try:
        blob = base64.b64decode(parties[1], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ErreurTrone("CONFIG_INVALIDE", f"Clé publique OpenSSH invalide : {exc}") from exc
    condense = hashlib.sha256(blob).digest()
    return "SHA256:" + base64.b64encode(condense).decode("ascii").rstrip("=")


def formater_verify_time(ts_utc: str) -> str:
    """Convertit un horodatage ISO-8601 (UTC) en format OpenSSH YYYYMMDDHHMMSSZ."""
    texte = ts_utc.strip()
    if texte.endswith("Z"):
        texte = texte[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(texte)
    except ValueError as exc:
        raise ErreurTrone("SIGNATURE_INVALIDE", f"Horodatage ts_utc invalide : {ts_utc!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y%m%d%H%M%SZ")


class SignataireForge:
    """Signataire réel passant par forge-signer (ssh-keygen -Y sign -U via agent Secretive)."""

    def __init__(
        self,
        programme: Path,
        cle_publique: str,
        *,
        delai: int = 60,
        namespace: str = NAMESPACE_TRONE,
    ) -> None:
        self.programme = Path(programme).expanduser()
        self.cle_publique = cle_publique.strip()
        self.delai = delai
        self.namespace = namespace

    @classmethod
    def depuis_config(cls, cfg: Config) -> SignataireForge:
        return cls(
            programme=cfg.signataire,
            cle_publique=cfg.cle_publique,
            delai=cfg.delai_signature,
            namespace=NAMESPACE_TRONE,
        )

    def signer(self, donnees: bytes) -> str:
        if not self.cle_publique:
            raise ErreurTrone(
                "CONFIG_INVALIDE",
                "Clé publique absente de la configuration : signature impossible.",
            )
        fd, chemin_tmp = tempfile.mkstemp(prefix="trone-pub-", suffix=".pub")
        chemin_pub = Path(chemin_tmp)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as flux:
                flux.write(self.cle_publique + "\n")
            cmd = [
                str(self.programme),
                "-Y",
                "sign",
                "-U",
                "-n",
                self.namespace,
                "-f",
                str(chemin_pub),
            ]
            try:
                res = subprocess.run(
                    cmd,
                    input=donnees,
                    capture_output=True,
                    timeout=self.delai,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ErreurTrone(
                    "SIGNATURE_REFUSEE",
                    f"Délai de signature dépassé ({self.delai} s).",
                ) from exc
            except OSError as exc:
                raise ErreurTrone(
                    "SIGNATURE_REFUSEE",
                    f"Impossible d'exécuter le signataire {self.programme} : {exc}",
                ) from exc

            if res.returncode != 0:
                stderr = res.stderr.decode("utf-8", errors="replace").strip()
                raise ErreurTrone(
                    "SIGNATURE_REFUSEE",
                    "La signature a été refusée ou a échoué.",
                    {"code_retour": res.returncode, "stderr": stderr},
                )
            signature = res.stdout.decode("utf-8", errors="replace").strip()
            if "BEGIN SSH SIGNATURE" not in signature:
                raise ErreurTrone(
                    "SIGNATURE_REFUSEE",
                    "Le signataire n'a pas produit une signature SSH armurée valide.",
                )
            return signature + "\n"
        finally:
            try:
                chemin_pub.unlink()
            except FileNotFoundError:
                pass


class SignataireCleFichier:
    """Signataire basé sur un fichier de clé privée locale (utile pour les tests avec clé ed25519)."""

    def __init__(
        self,
        cle_privee: Path,
        *,
        delai: int = 30,
        namespace: str = NAMESPACE_TRONE,
        programme: str = "ssh-keygen",
    ) -> None:
        self.cle_privee = Path(cle_privee)
        self.delai = delai
        self.namespace = namespace
        self.programme = programme

    def signer(self, donnees: bytes) -> str:
        cmd = [
            self.programme,
            "-Y",
            "sign",
            "-n",
            self.namespace,
            "-f",
            str(self.cle_privee),
        ]
        try:
            res = subprocess.run(
                cmd,
                input=donnees,
                capture_output=True,
                timeout=self.delai,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise ErreurTrone("SIGNATURE_REFUSEE", f"Échec de signature locale : {exc}") from exc
        if res.returncode != 0:
            stderr = res.stderr.decode("utf-8", errors="replace").strip()
            raise ErreurTrone(
                "SIGNATURE_REFUSEE",
                f"Échec de signature locale : {stderr}",
                {"code_retour": res.returncode},
            )
        return res.stdout.decode("utf-8", errors="replace").strip() + "\n"


def verifier_signature(
    donnees: bytes,
    signature: str,
    *,
    principal: str,
    cle_publique: str,
    namespace: str = NAMESPACE_TRONE,
    verify_time: str | None = None,
) -> tuple[bool, str]:
    """Vérifie une signature SSH armurée via ssh-keygen -Y verify."""
    if not principal or not cle_publique.strip():
        raise ErreurTrone(
            "CONFIG_INVALIDE",
            "Principal ou clé publique absent : vérification impossible.",
        )
    with tempfile.TemporaryDirectory(prefix="trone-verify-") as tmpdir:
        base = Path(tmpdir)
        allowed = base / "allowed_signers"
        sig_file = base / "signature.sig"
        ligne_allowed = f'{principal} namespaces="git,{namespace}" {cle_publique.strip()}\n'
        allowed.write_text(ligne_allowed, encoding="utf-8")
        allowed.chmod(0o600)
        sig_file.write_text(signature, encoding="utf-8")

        cmd = [
            "ssh-keygen",
            "-Y",
            "verify",
            "-f",
            str(allowed),
            "-I",
            principal,
            "-n",
            namespace,
            "-s",
            str(sig_file),
        ]
        if verify_time:
            cmd.extend(["-O", f"verify-time={verify_time}"])

        res = subprocess.run(cmd, input=donnees, capture_output=True, check=False)
        sortie = (
            res.stdout.decode("utf-8", errors="replace").strip()
            or res.stderr.decode("utf-8", errors="replace").strip()
        )
        return res.returncode == 0, sortie
