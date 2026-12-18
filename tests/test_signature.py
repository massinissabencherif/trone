"""Tests TDD pour trone.noyau.signature."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from trone.noyau.erreurs import ErreurTrone
from trone.noyau.signature import (
    NAMESPACE_TRONE,
    SignataireCleFichier,
    SignataireForge,
    empreinte_cle_publique,
    formater_verify_time,
    verifier_signature,
)


def test_empreinte_cle_publique_correspond_a_ssh_keygen(cle_ed25519: tuple[Path, str, str]) -> None:
    cle_privee, cle_publique, _ = cle_ed25519
    attendu = (
        subprocess.run(
            ["ssh-keygen", "-lf", str(cle_privee.with_suffix(".pub"))],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.split()[1]
    )
    assert empreinte_cle_publique(cle_publique) == attendu


def test_signature_et_verification_ed25519_reelles(cle_ed25519: tuple[Path, str, str]) -> None:
    cle_privee, cle_publique, principal = cle_ed25519
    signataire = SignataireCleFichier(cle_privee)
    donnees = b'{"decision":"promouvoir","experience":"exp-1"}'
    sig = signataire.signer(donnees)
    assert "BEGIN SSH SIGNATURE" in sig
    ok, msg = verifier_signature(
        donnees,
        sig,
        principal=principal,
        cle_publique=cle_publique,
        namespace=NAMESPACE_TRONE,
        verify_time=formater_verify_time("2026-12-18T03:15:00Z"),
    )
    assert ok is True, msg

    # Données altérées -> échec de vérification
    ok_alt, _ = verifier_signature(
        donnees + b" ",
        sig,
        principal=principal,
        cle_publique=cle_publique,
        namespace=NAMESPACE_TRONE,
    )
    assert ok_alt is False


def test_signataire_forge_appelle_programme_avec_cle_temp_et_delai(
    tmp_path: Path, cle_ed25519: tuple[Path, str, str]
) -> None:
    _, cle_publique, _ = cle_ed25519
    trace = tmp_path / "args.txt"
    faux_signataire = tmp_path / "faux-signer.py"
    faux_signataire.write_text(
        f"""#!/usr/bin/env python3
import sys
from pathlib import Path
Path({str(trace)!r}).write_text("\\n".join(sys.argv[1:]), encoding="utf-8")
# Vérifie que le fichier de clé publique existe et contient la clé
idx = sys.argv.index("-f")
contenu = Path(sys.argv[idx + 1]).read_text(encoding="utf-8").strip()
assert contenu == {cle_publique!r}
print("-----BEGIN SSH SIGNATURE-----\\nFAUX\\n-----END SSH SIGNATURE-----")
""",
        encoding="utf-8",
    )
    faux_signataire.chmod(0o755)

    signataire = SignataireForge(
        programme=faux_signataire,
        cle_publique=cle_publique,
        delai=10,
    )
    sig = signataire.signer(b"payload")
    assert "BEGIN SSH SIGNATURE" in sig
    args = trace.read_text(encoding="utf-8").splitlines()
    assert "-Y" in args and "sign" in args
    assert "-U" in args
    assert "-n" in args and NAMESPACE_TRONE in args
    assert "-f" in args


def test_signataire_forge_refus_ou_timeout_leve_signature_refusee(
    tmp_path: Path, cle_ed25519: tuple[Path, str, str]
) -> None:
    _, cle_publique, _ = cle_ed25519
    faux_refus = tmp_path / "refus.py"
    faux_refus.write_text("#!/usr/bin/env python3\nimport sys; sys.exit(1)\n", encoding="utf-8")
    faux_refus.chmod(0o755)

    signataire = SignataireForge(programme=faux_refus, cle_publique=cle_publique, delai=5)
    with pytest.raises(ErreurTrone) as exc:
        signataire.signer(b"payload")
    assert exc.value.code == "SIGNATURE_REFUSEE"

    faux_lent = tmp_path / "lent.py"
    faux_lent.write_text("#!/usr/bin/env python3\nimport time; time.sleep(5)\n", encoding="utf-8")
    faux_lent.chmod(0o755)
    signataire_lent = SignataireForge(programme=faux_lent, cle_publique=cle_publique, delai=1)
    with pytest.raises(ErreurTrone) as exc2:
        signataire_lent.signer(b"payload")
    assert exc2.value.code == "SIGNATURE_REFUSEE"


def test_signataire_forge_timeout_tue_tout_le_groupe_sans_orphelin(
    tmp_path: Path, cle_ed25519: tuple[Path, str, str]
) -> None:
    import os
    import sys

    _, cle_publique, _ = cle_ed25519
    pids_file = tmp_path / "forge-signer-pids.txt"
    faux_signer = tmp_path / "faux-signer-groupe.py"
    faux_signer.write_text(
        f"""#!{sys.executable}
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

enfant = subprocess.Popen(
    [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"]
)
Path({str(pids_file)!r}).write_text(f"{{os.getpid()}}\\n{{enfant.pid}}\\n", encoding="utf-8")
time.sleep(60)
""",
        encoding="utf-8",
    )
    faux_signer.chmod(0o755)

    signataire = SignataireForge(programme=faux_signer, cle_publique=cle_publique, delai=1)
    try:
        with pytest.raises(ErreurTrone) as exc:
            signataire.signer(b"payload")
        assert exc.value.code == "SIGNATURE_REFUSEE"

        assert pids_file.is_file()
        pids = [int(ligne) for ligne in pids_file.read_text(encoding="utf-8").splitlines() if ligne.strip()]
        assert len(pids) == 2
        for pid in pids:
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
    finally:
        if pids_file.is_file():
            import signal

            for ligne in pids_file.read_text(encoding="utf-8").splitlines():
                if ligne.strip().isdigit():
                    try:
                        os.kill(int(ligne.strip()), signal.SIGKILL)
                    except ProcessLookupError:
                        pass

