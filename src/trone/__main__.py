"""Commande CLI `trone [start|stop|status|verifier-promotion <id>]`."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from trone.noyau._outils import ecrire_json_atomique
from trone.noyau.config import ADRESSE_DEFAUT, Config, charger_config
from trone.noyau.erreurs import ErreurTrone


def _exiger_adresse_locale(cfg: Config) -> str:
    adresse = getattr(cfg, "adresse", None)
    if not isinstance(adresse, str) or adresse != ADRESSE_DEFAUT:
        raise ErreurTrone(
            "CONFIG_INVALIDE",
            f"Adresse d'écoute non autorisée en v0 : {adresse!r} "
            f"(seule {ADRESSE_DEFAUT!r} est autorisée).",
        )
    return ADRESSE_DEFAUT


def _pid_vivant(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _lire_identite_serveur(cfg: Config) -> dict[str, Any] | None:
    """Lit l'identité JSON {pid, instance} depuis serveur.pid ; None si absent ou invalide."""
    if not cfg.serveur_pid_chemin.is_file():
        return None
    try:
        donnees = json.loads(cfg.serveur_pid_chemin.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(donnees, dict):
        return None
    pid = donnees.get("pid")
    instance = donnees.get("instance")
    if type(pid) is not int or pid <= 0:
        return None
    if not isinstance(instance, str) or not instance.strip():
        return None
    return {"pid": pid, "instance": instance.strip()}


def _supprimer_pid(cfg: Config) -> None:
    try:
        cfg.serveur_pid_chemin.unlink()
    except FileNotFoundError:
        pass


def _port_occupe(adresse: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((adresse, port)) == 0


def _verifier_sante(
    cfg: Config,
    *,
    instance_attendue: str | None = None,
    timeout: float = 0.5,
) -> bool:
    """Exige une réponse JSON /api/sante identifiant explicitement cette instance du Trône."""
    adresse = _exiger_adresse_locale(cfg)
    url = f"http://{adresse}:{cfg.port}/api/sante"
    req = urllib.request.Request(
        url,
        headers={"Host": f"{adresse}:{cfg.port}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, TimeoutError, json.JSONDecodeError):
        return False

    if not isinstance(data, dict):
        return False
    if data.get("ok") is not True or data.get("service") != "trone":
        return False
    instance_recue = data.get("instance")
    if not isinstance(instance_recue, str) or not instance_recue.strip():
        return False
    if instance_attendue is not None:
        return hmac.compare_digest(instance_recue.strip(), instance_attendue)
    return True


def _ouvrir_dans_chrome(url: str) -> None:
    subprocess.Popen(
        ["open", "-a", "Google Chrome", url],
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def statut_serveur(cfg: Config) -> dict[str, Any]:
    """Détermine si le serveur Trône enregistré est bien vivant et authentifié par /api/sante."""
    identite = _lire_identite_serveur(cfg)
    vivant = identite is not None and _pid_vivant(identite["pid"])
    sante = (
        _verifier_sante(cfg, instance_attendue=identite["instance"])
        if (vivant and identite is not None)
        else False
    )
    en_marche = bool(vivant and sante)
    return {
        "en_marche": en_marche,
        "pid": identite["pid"] if (en_marche and identite is not None) else None,
        "sante": bool(sante),
        "url": cfg.url_base,
    }


def _env_serveur(
    cfg: Config,
    config_chemin: Path | None = None,
    *,
    instance: str | None = None,
) -> dict[str, str]:
    """Prépare l'environnement du sous-processus uvicorn (config, port, instance, PYTHONPATH)."""
    adresse = _exiger_adresse_locale(cfg)
    env = os.environ.copy()
    env["TRONE_ADRESSE"] = adresse
    env["TRONE_PORT"] = str(cfg.port)
    if instance is not None:
        env["TRONE_INSTANCE"] = instance
    if config_chemin is not None:
        env["TRONE_CONFIG"] = str(config_chemin)

    src_root = str(Path(__file__).resolve().parents[1])
    chemins = [src_root]
    existant = env.get("PYTHONPATH", "")
    if existant:
        chemins.extend(p for p in existant.split(os.pathsep) if p)
    # Transmet les chemins éditables déjà chargés (contournement UF_HIDDEN sur macOS)
    for entree in sys.path:
        if entree and (entree.endswith("/calculateur/src") or entree.endswith("/enclume/src")):
            if entree not in chemins:
                chemins.append(entree)
    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(chemins))
    return env


def demarrer_serveur(
    cfg: Config,
    *,
    commande_serveur: Sequence[str] | None = None,
    ouvrir_url: Callable[[str], Any] | None = _ouvrir_dans_chrome,
    delai_demarrage: float = 10.0,
    config_chemin: Path | None = None,
) -> int:
    """Démarre uvicorn en arrière-plan, attend /api/sante, puis ouvre Chrome."""
    adresse = _exiger_adresse_locale(cfg)
    # Récupère les ordres interrompus si le module ordres est disponible
    try:
        from trone.noyau.ordres import recuperer_ordres_interrompus

        recuperer_ordres_interrompus(cfg)
    except Exception:
        pass

    st = statut_serveur(cfg)
    if st["en_marche"] and st["sante"]:
        print(f"Trône déjà en marche (pid {st['pid']}) sur {cfg.url_base}.")
        if ouvrir_url is not None:
            ouvrir_url(cfg.url_base)
        return 0

    # Nettoie un éventuel serveur.pid périmé, invalide ou discordant sans envoyer de signal
    if cfg.serveur_pid_chemin.exists():
        _supprimer_pid(cfg)

    # Refuse si le port est déjà occupé par un autre service
    if _port_occupe(adresse, cfg.port):
        print(
            f"Erreur : le port {cfg.port} sur {adresse} est déjà utilisé par un autre processus.",
            file=sys.stderr,
        )
        return 1

    cfg.dossier_trone.mkdir(parents=True, exist_ok=True)
    instance = secrets.token_hex(16)
    cmd = (
        list(commande_serveur)
        if commande_serveur is not None
        else [
            sys.executable,
            "-m",
            "uvicorn",
            "trone.web.app:app",
            "--host",
            adresse,
            "--port",
            str(cfg.port),
        ]
    )

    log_path = cfg.dossier_trone / "serveur.log"
    with log_path.open("ab") as log_flux:
        proc = subprocess.Popen(
            cmd,
            shell=False,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log_flux,
            stderr=subprocess.STDOUT,
            close_fds=True,
            env=_env_serveur(cfg, config_chemin, instance=instance),
        )

    ecrire_json_atomique(
        cfg.serveur_pid_chemin,
        {
            "pid": proc.pid,
            "instance": instance,
            "url": cfg.url_base,
        },
    )

    echeance = time.monotonic() + delai_demarrage
    pret = False
    while time.monotonic() < echeance:
        if proc.poll() is not None:
            break
        if _verifier_sante(cfg, instance_attendue=instance, timeout=0.4):
            pret = True
            break
        time.sleep(0.1)

    if not pret:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        _supprimer_pid(cfg)
        print(
            f"Erreur : le serveur Trône n'a pas répondu sur {cfg.url_base}/api/sante "
            f"dans les {delai_demarrage:.0f} s (voir {log_path}).",
            file=sys.stderr,
        )
        return 1

    print(f"Trône démarré (pid {proc.pid}) sur {cfg.url_base}.")
    if ouvrir_url is not None:
        ouvrir_url(cfg.url_base)
    return 0


def arreter_serveur(cfg: Config, *, delai_arret: float = 5.0) -> int:
    """Arrête le serveur Trône après vérification stricte de son identité via /api/sante."""
    if not cfg.serveur_pid_chemin.exists():
        print("Trône n'est pas en marche.")
        return 0

    identite = _lire_identite_serveur(cfg)
    if identite is None:
        _supprimer_pid(cfg)
        print("Fichier serveur.pid invalide ou incomplet (nettoyé sans envoyer de signal).")
        return 0

    pid = identite["pid"]
    instance = identite["instance"]

    if not _pid_vivant(pid):
        _supprimer_pid(cfg)
        print("Trône n'était plus en marche (serveur.pid nettoyé).")
        return 0

    if not _verifier_sante(cfg, instance_attendue=instance, timeout=1.5):
        _supprimer_pid(cfg)
        print(
            "Identité du serveur non concordante sur /api/sante (PID réutilisé ou service tiers) ; "
            "serveur.pid nettoyé sans envoyer de signal."
        )
        return 0

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        _supprimer_pid(cfg)
        print("Trône arrêté.")
        return 0

    echeance = time.monotonic() + delai_arret
    while time.monotonic() < echeance:
        if not _pid_vivant(pid):
            break
        time.sleep(0.05)

    if _pid_vivant(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    _supprimer_pid(cfg)
    print(f"Trône arrêté (pid {pid}).")
    return 0


def _construire_parseur() -> argparse.ArgumentParser:
    parseur = argparse.ArgumentParser(
        prog="trone",
        description="Le Trône de la Forge : pilotage local de l'atelier IA.",
    )
    parseur.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Chemin vers config.toml (par défaut : TRONE_CONFIG ou ~/.labo-ia/trone/config.toml).",
    )
    sous = parseur.add_subparsers(dest="commande")

    p_start = sous.add_parser("start", help="Démarre le serveur Trône et ouvre Chrome.")
    p_start.add_argument(
        "--no-open",
        action="store_true",
        help="Ne pas ouvrir Chrome après le démarrage.",
    )
    sous.add_parser("stop", help="Arrête le serveur Trône.")
    sous.add_parser("status", help="Affiche l'état du serveur Trône.")

    p_verif = sous.add_parser(
        "verifier-promotion",
        help="Vérifie la signature SSH forge-trone d'une promotion au registre.",
    )
    p_verif.add_argument("experience", help="Identifiant de l'expérience promue.")
    return parseur


def main(argv: Sequence[str] | None = None) -> int:
    parseur = _construire_parseur()
    args = parseur.parse_args(argv)

    try:
        cfg = charger_config(args.config)
    except ErreurTrone as exc:
        print(f"trone : erreur [{exc.code}] : {exc.message}", file=sys.stderr)
        return 1

    commande = args.commande or "start"

    if commande == "status":
        st = statut_serveur(cfg)
        if st["en_marche"]:
            etat_sante = "sain" if st["sante"] else "sans réponse /api/sante"
            print(f"Trône en marche (pid {st['pid']}, {st['url']}, {etat_sante}).")
        else:
            print(f"Trône arrêté ({st['url']}).")
        return 0

    if commande == "start":
        no_open = bool(getattr(args, "no_open", False))
        return demarrer_serveur(
            cfg,
            ouvrir_url=None if no_open else _ouvrir_dans_chrome,
            config_chemin=args.config,
        )

    if commande == "stop":
        return arreter_serveur(cfg)

    if commande == "verifier-promotion":
        try:
            from trone.noyau.approbations import verifier_promotion

            res = verifier_promotion(cfg, args.experience)
        except ErreurTrone as exc:
            print(f"trone : erreur [{exc.code}] : {exc.message}", file=sys.stderr)
            return 1
        if res["valide"]:
            print(
                f"Promotion valide : {res['id']} (principal={res['principal']}, "
                f"namespace={res['namespace']}, ts_utc={res['ts_utc']})"
            )
            return 0
        print(
            f"Promotion INVALIDE : {res['id']} — {res['message']}",
            file=sys.stderr,
        )
        return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
