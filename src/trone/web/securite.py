"""Couche de sécurité HTTP du Trône de la Forge (section 7)."""

from __future__ import annotations

import hmac
import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from trone.noyau.config import ADRESSE_DEFAUT, Config
from trone.noyau.erreurs import ErreurTrone

CSP_POLITIQUE = (
    "default-src 'self'; "
    "script-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)

METHODES_MUTANTES: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})

EN_TETES_SECURITE_BASE: list[tuple[bytes, bytes]] = [
    (b"content-security-policy", CSP_POLITIQUE.encode("ascii")),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
]


def en_tetes_securite_dict(*, no_store: bool = False) -> dict[str, str]:
    """Retourne les en-têtes de sécurité obligatoires sous forme de dictionnaire."""
    hdrs = {
        "Content-Security-Policy": CSP_POLITIQUE,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }
    if no_store:
        hdrs["Cache-Control"] = "no-store"
    return hdrs


def generer_jeton_csrf() -> str:
    """Génère un jeton synchroniseur CSRF aléatoire conservé uniquement en mémoire."""
    return secrets.token_urlsafe(32)


def charger_ou_creer_jeton_bearer(cfg: Config) -> str:
    """Lit ~/.labo-ia/trone/jeton ou le crée en mode 0600 au premier démarrage."""
    chemin: Path = cfg.dossier_trone / "jeton"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    if chemin.is_file():
        existant = chemin.read_text(encoding="utf-8").strip()
        if existant:
            os.chmod(chemin, 0o600)
            return existant

    jeton = secrets.token_urlsafe(32)
    tmp = chemin.parent / f".jeton.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as flux:
            flux.write(jeton + "\n")
            flux.flush()
            os.fsync(flux.fileno())
        os.replace(tmp, chemin)
        os.chmod(chemin, 0o600)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return jeton


def _doit_no_store(path: str) -> bool:
    return (
        path == "/"
        or path.startswith("/api/")
        or path.startswith("/actions/")
        or path.startswith("/fragments/")
        or path.startswith("/sortie/")
    )


def _erreur_json(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"code": code, "message": message, "details": None},
        status_code=status,
        headers=en_tetes_securite_dict(no_store=True),
    )


class SecuriteMiddleware:
    """Middleware ASGI appliquant la section 7 : Host strict, double voie, CSRF, CSP, sans CORS."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        obtenir_contexte: Callable[[], tuple[Config, str, str]],
    ) -> None:
        self.app = app
        self._obtenir_contexte = obtenir_contexte

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        cfg, jeton_csrf, jeton_bearer = self._obtenir_contexte()
        if getattr(cfg, "adresse", None) != ADRESSE_DEFAUT:
            raise ErreurTrone(
                "CONFIG_INVALIDE",
                f"Adresse d'écoute non autorisée en v0 : {getattr(cfg, 'adresse', None)!r} "
                f"(seule {ADRESSE_DEFAUT!r} est autorisée).",
            )
        host_attendu = f"{ADRESSE_DEFAUT}:{cfg.port}"
        origin_attendue = f"http://{host_attendu}"

        headers: dict[str, str] = {}
        for k, v in scope.get("headers", ()):
            cle = k.decode("latin-1").lower()
            headers[cle] = v.decode("latin-1")

        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/"))

        # 1. Host exact exigé sur TOUTES les routes (GET compris)
        if headers.get("host") != host_attendu:
            resp = _erreur_json(403, "HOST_REFUSE", f"En-tête Host refusé (attendu : {host_attendu}).")
            await resp(scope, receive, send)
            return

        # 2. Aucun CORS (OPTIONS refusé sans aucun en-tête Access-Control-*)
        if method == "OPTIONS":
            resp = _erreur_json(405, "METHODE_NON_AUTORISEE", "Méthode OPTIONS non autorisée.")
            await resp(scope, receive, send)
            return

        # 3. Contrôle des deux voies d'accès (client natif Bearer ou navigateur)
        auth = headers.get("authorization")
        origin = headers.get("origin")
        sec_fetch_site = headers.get("sec-fetch-site")
        csrf_recu = headers.get("x-trone-csrf")

        if auth is not None:
            # Client natif local : refusé si un en-tête Origin est présent
            if "origin" in headers:
                resp = _erreur_json(
                    403,
                    "ORIGINE_INTERDITE_BEARER",
                    "L'authentification Bearer est refusée lorsqu'un en-tête Origin est présent.",
                )
                await resp(scope, receive, send)
                return
            if not auth.startswith("Bearer "):
                resp = _erreur_json(401, "JETON_INVALIDE", "Schéma Authorization attendu : Bearer.")
                await resp(scope, receive, send)
                return
            fourni = auth[len("Bearer ") :].strip()
            if not fourni or not hmac.compare_digest(fourni, jeton_bearer):
                resp = _erreur_json(401, "JETON_INVALIDE", "Jeton Bearer invalide.")
                await resp(scope, receive, send)
                return
        elif path == "/api/sante" and method in {"GET", "HEAD"}:
            # GET /api/sante : sans authentification (Host déjà vérifié)
            pass
        elif method in METHODES_MUTANTES:
            # Toute mutation depuis le navigateur exige Origin exact, Sec-Fetch-Site et X-Trone-CSRF
            if not origin or origin == "null" or origin != origin_attendue:
                resp = _erreur_json(
                    403,
                    "ORIGINE_REFUSEE",
                    f"En-tête Origin absent, null ou non autorisé (attendu : {origin_attendue}).",
                )
                await resp(scope, receive, send)
                return
            if sec_fetch_site != "same-origin":
                resp = _erreur_json(
                    403,
                    "SEC_FETCH_SITE_REFUSE",
                    "En-tête Sec-Fetch-Site: same-origin obligatoire.",
                )
                await resp(scope, receive, send)
                return
            if not csrf_recu or not hmac.compare_digest(csrf_recu, jeton_csrf):
                resp = _erreur_json(
                    403,
                    "CSRF_INVALIDE",
                    "En-tête X-Trone-CSRF absent ou invalide.",
                )
                await resp(scope, receive, send)
                return
        elif path.startswith("/api/"):
            # Routes GET /api/* (hors /api/sante) : voie navigateur (same-origin + CSRF) ou Bearer
            if "origin" in headers and origin != origin_attendue:
                resp = _erreur_json(403, "ORIGINE_REFUSEE", "En-tête Origin non autorisé.")
                await resp(scope, receive, send)
                return
            if sec_fetch_site is not None and sec_fetch_site != "same-origin":
                resp = _erreur_json(403, "SEC_FETCH_SITE_REFUSE", "Requête cross-site refusée.")
                await resp(scope, receive, send)
                return
            if sec_fetch_site != "same-origin" or not csrf_recu or not hmac.compare_digest(csrf_recu, jeton_csrf):
                resp = _erreur_json(
                    401,
                    "AUTHENTIFICATION_REQUISE",
                    "Authentification requise (Bearer sans Origin, ou navigateur same-origin avec X-Trone-CSRF).",
                )
                await resp(scope, receive, send)
                return
        else:
            # Routes GET HTML / fragments / statiques
            if "origin" in headers and origin != origin_attendue:
                resp = _erreur_json(403, "ORIGINE_REFUSEE", "En-tête Origin non autorisé.")
                await resp(scope, receive, send)
                return
            if path.startswith("/fragments/") and sec_fetch_site is not None and sec_fetch_site != "same-origin":
                resp = _erreur_json(403, "SEC_FETCH_SITE_REFUSE", "Requête fragment cross-site refusée.")
                await resp(scope, receive, send)
                return
            if path.startswith("/sortie/") and sec_fetch_site is not None and sec_fetch_site not in {"same-origin", "none"}:
                resp = _erreur_json(403, "SEC_FETCH_SITE_REFUSE", "Redirection externe cross-site refusée.")
                await resp(scope, receive, send)
                return

        no_store = _doit_no_store(path)

        async def send_securise(message: Message) -> None:
            if message["type"] == "http.response.start":
                bruts = list(message.get("headers", []))
                # Supprime tout éventuel en-tête CORS ou doublon d'en-tête de sécurité
                cles_remplacees = {
                    b"content-security-policy",
                    b"x-content-type-options",
                    b"referrer-policy",
                }
                if no_store:
                    cles_remplacees.add(b"cache-control")
                filtres = [
                    (k, v)
                    for k, v in bruts
                    if not k.lower().startswith(b"access-control-")
                    and k.lower() not in cles_remplacees
                ]
                filtres.extend(EN_TETES_SECURITE_BASE)
                if no_store:
                    filtres.append((b"cache-control", b"no-store"))
                message = {**message, "headers": filtres}
            await send(message)

        await self.app(scope, receive, send_securise)
