"""Application web Starlette et API JSON du Trône de la Forge.

Toute la logique métier reste dans `trone.noyau` : ce module délègue chaque
opération à la façade via `anyio.to_thread.run_sync` et assure le rendu HTML/JSON.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import anyio
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from trone import noyau
from trone.noyau.avancement import blocages_projet, prochaine_etape_projet
from trone.noyau.config import ADRESSE_DEFAUT, Config, charger_config
from trone.noyau.erreurs import ErreurTrone
from trone.noyau.vue import valider_url_veille_https

from .icones import generer_icone_png
from .securite import (
    SecuriteMiddleware,
    charger_ou_creer_jeton_bearer,
    generer_jeton_csrf,
)

DOSSIER_WEB = Path(__file__).resolve().parent
DOSSIER_TEMPLATES = DOSSIER_WEB / "templates"
DOSSIER_STATIC = DOSSIER_WEB / "static"

_MOIS_FR: tuple[str, ...] = (
    "",
    "janv.",
    "févr.",
    "mars",
    "avr.",
    "mai",
    "juin",
    "juil.",
    "août",
    "sept.",
    "oct.",
    "nov.",
    "déc.",
)

_STATUT_PAR_CODE: dict[str, int] = {
    "PARAMETRE_INVALIDE": 400,
    "ORDRE_INCONNU": 400,
    "VERDICT_NON_PROMOUVABLE": 400,
    "EXPERIENCE_INVALIDE": 400,
    "ORDRE_INVALIDE": 400,
    "CONFIG_INVALIDE": 400,
    "SIGNATURE_REFUSEE": 403,
    "SIGNATURE_INVALIDE": 403,
    "TOUCH_ID_EXPIRE": 408,
    "EXPERIENCE_INTROUVABLE": 404,
    "ORDRE_INTROUVABLE": 404,
    "IDEE_INTROUVABLE": 404,
    "PROMOTION_INTROUVABLE": 404,
    "DEJA_EN_COURS": 409,
    "CHAMPION_OBSOLETE": 409,
    "DEJA_CHAMPION": 409,
    "DEJA_DECIDEE": 409,
    "RIEN_A_ENREGISTRER": 409,
    "ECHEC_PUSH": 502,
    "COMMANDE_INTROUVABLE": 404,
    "TRANSITION_INTERDITE": 409,
    "REVISION_PERIMEE": 409,
    "BAIL_PERDU": 409,
    "BAIL_ACTIF": 409,
    "CONFLIT": 409,
    "ERREUR_BRANCHE": 409,
    "PLAN_INVALIDE": 400,
    "CONFIGURATION_INVALIDE": 400,
    "DEPOT_INCONNU": 400,
    "IDEE_INVALIDE": 400,
    "ERREUR_SIGNATURE": 403,
    "SIGNATURE_EXPIREE": 408,
    "ERREUR_QUOTAS": 503,
    "ATELIER_INDISPONIBLE": 503,
    "ASSISTANT_INDISPONIBLE": 503,
    "RAPPORT_INDISPONIBLE": 404,
    "COMMANDE_CORROMPUE": 500,
    "DEMANDE_INVALIDE": 400,
    "DEPOT_ABSENT": 409,
    "DEPOT_GIT_INVALIDE": 409,
    "NETTOYAGE_INCOMPLET": 500,
    "SORTIE_ARCHITECTE_INVALIDE": 502,
    "NON_IMPLEMENTE": 501,
    "IDENTIFIANT_INVALIDE": 400,
    "LIEN_SYMBOLIQUE_INTERDIT": 403,
    "SOURCE_REFUSEE": 403,
    "SOURCE_INTROUVABLE": 404,
    "SOURCE_TROP_VOLUMINEUSE": 413,
    "TOUR_ACTIF_EXISTANT": 409,
    "CONVERSATION_INTROUVABLE": 404,
    "TOUR_INTROUVABLE": 404,
    "PROPOSITION_INTROUVABLE": 404,
    "PROPOSITION_INVALIDE": 400,
    "EXECUTION_INCERTAINE": 409,
    "ERREUR_STOCKAGE": 500,
    "ERREUR_INTERNE": 500,
    "ERREUR_ASSISTANT": 502,
    "ERREUR_INTEGRATION": 502,
    "ERREUR_DELEGATION": 502,
    "ERREUR_VERIFICATION": 502,
    "API_INCOMPATIBLE": 502,
    "ERREUR_ATELIER": 502,
}


def _statut_http_erreur(exc: ErreurTrone) -> int:
    return _STATUT_PAR_CODE.get(exc.code, 500)


def _date_courte(valeur: Any) -> str:
    if not valeur:
        return ""
    texte = str(valeur).strip()
    if texte.endswith("Z"):
        texte = texte[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(texte)
        return f"{dt.day} {_MOIS_FR[dt.month]} {dt.strftime('%H:%M')}"
    except ValueError:
        return str(valeur)


def _duree_lisible(secondes: Any) -> str:
    if secondes is None:
        return "—"
    try:
        total = int(round(float(secondes)))
    except (TypeError, ValueError):
        return "—"
    if total < 60:
        return f"{total} s"
    minutes, reste = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {reste:02d}"
    heures, minutes = divmod(minutes, 60)
    return f"{heures} h {minutes:02d}"


def _libelle_etat_carte(etat: Any) -> str:
    return {
        "a_decider": "À décider",
        "obsolete": "Obsolète",
        "deja_champion": "Déjà champion",
        "en_erreur": "En erreur",
    }.get(str(etat), str(etat))


def _libelle_statut_ordre(statut: Any) -> str:
    return {
        "en_cours": "En cours",
        "termine": "Terminé",
        "erreur": "Erreur",
        "interrompu": "Interrompu",
    }.get(str(statut), str(statut))


def _libelle_type_ordre(type_ordre: Any) -> str:
    return {
        "banc": "Expérience du Banc",
        "veille": "Veille",
        "ancrer": "Ancrage du registre",
    }.get(str(type_ordre), str(type_ordre))


def _libelle_etat_idee(etat: Any) -> str:
    return {
        "nouvelle": "Nouvelle",
        "retenue": "Retenue",
        "classee": "Classée",
    }.get(str(etat), str(etat))


def _construire_env_jinja() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(DOSSIER_TEMPLATES)),
        autoescape=select_autoescape(
            enabled_extensions=("html", "htm", "xml"),
            default_for_string=True,
            default=True,
        ),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["date_courte"] = _date_courte
    env.filters["duree_lisible"] = _duree_lisible
    env.filters["libelle_etat_carte"] = _libelle_etat_carte
    env.filters["libelle_statut_ordre"] = _libelle_statut_ordre
    env.filters["libelle_type_ordre"] = _libelle_type_ordre
    env.filters["libelle_etat_idee"] = _libelle_etat_idee
    env.filters["blocages_projet"] = blocages_projet
    env.filters["prochaine_etape_projet"] = prochaine_etape_projet
    return env


def _grouper_cartes(cartes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Regroupe les cartes par cartouche : la plus récente dépliée, les plus anciennes repliées."""
    groupes: list[dict[str, Any]] = []
    par_cartouche: dict[str, dict[str, Any]] = {}
    for carte in cartes:
        c = str(carte.get("cartouche") or "")
        if c not in par_cartouche:
            groupe = {"cartouche": c, "principale": carte, "anciennes": []}
            par_cartouche[c] = groupe
            groupes.append(groupe)
        else:
            par_cartouche[c]["anciennes"].append(carte)
    return groupes


def _verifier_adresse_locale(cfg: Config) -> None:
    adresse = getattr(cfg, "adresse", None)
    if not isinstance(adresse, str) or adresse != ADRESSE_DEFAUT:
        raise ErreurTrone(
            "CONFIG_INVALIDE",
            f"Adresse d'écoute non autorisée en v0 : {adresse!r} "
            f"(seule {ADRESSE_DEFAUT!r} est autorisée).",
        )


def _charger_config_effective() -> Config:
    cfg = charger_config()
    adresse_env = os.environ.get("TRONE_ADRESSE", "").strip()
    if adresse_env and adresse_env != ADRESSE_DEFAUT:
        raise ErreurTrone(
            "CONFIG_INVALIDE",
            f"TRONE_ADRESSE non autorisée en v0 : {adresse_env!r} "
            f"(seule {ADRESSE_DEFAUT!r} est autorisée).",
        )
    port_env = os.environ.get("TRONE_PORT", "").strip()
    if port_env:
        try:
            port_val = int(port_env)
        except ValueError as exc:
            raise ErreurTrone("CONFIG_INVALIDE", f"TRONE_PORT invalide : {port_env!r}") from exc
        cfg = replace(cfg, adresse=ADRESSE_DEFAUT, port=port_val)
    _verifier_adresse_locale(cfg)
    return cfg


_RE_IDENT_STRICT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_RE_IDENT_ASSISTANT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_RE_CURSEUR_POSITIF = re.compile(r"^[0-9]{1,12}$")
_RE_LIEN_VEILLE_ID = re.compile(r"^[0-9a-f]{16}$")


def est_ident_strict(valeur: Any) -> bool:
    """Valide qu'un identifiant externe peut figurer sans danger dans une URL d'action."""
    return (
        isinstance(valeur, str)
        and bool(_RE_IDENT_STRICT.fullmatch(valeur))
        and ".." not in valeur
    )


def _est_ident_assistant(valeur: Any) -> bool:
    return isinstance(valeur, str) and bool(_RE_IDENT_ASSISTANT.fullmatch(valeur))


def _verifier_cles_autorisees(corps: dict[str, Any], autorisees: frozenset[str]) -> None:
    inconnues = sorted(str(k) for k in corps if k not in autorisees)
    if inconnues:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"Champ(s) non autorisé(s) dans le corps JSON : {', '.join(inconnues)}.",
        )


def _preparer_cartes_affichage(cartes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    preparees: list[dict[str, Any]] = []
    for idx, carte in enumerate(cartes, start=1):
        item = dict(carte)
        ident = item.get("id")
        valide = est_ident_strict(ident)
        item["ident_valide"] = valide
        item["dom_id"] = f"carte-{idx}"
        item["rapport_dom_id"] = f"carte-rapport-{idx}"
        if valide:
            ident_s = str(ident)
            item["url_promouvoir"] = f"/actions/approbations/{ident_s}/promouvoir"
            item["url_refuser"] = f"/actions/approbations/{ident_s}/refuser"
            item["url_rapport"] = f"/fragments/experiences/{ident_s}/rapport"
            item["avertissement_ident"] = None
        else:
            item["url_promouvoir"] = None
            item["url_refuser"] = None
            item["url_rapport"] = None
            item["avertissement_ident"] = (
                f"Identifiant d'expérience invalide ({ident!r}) : actions désactivées."
            )
        preparees.append(item)
    return preparees


def _preparer_ordres_affichage(ordres_liste: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prepares: list[dict[str, Any]] = []
    for idx, ordre_item in enumerate(ordres_liste, start=1):
        item = dict(ordre_item)
        ident = item.get("id")
        valide = est_ident_strict(ident)
        item["ident_valide"] = valide
        item["dom_id"] = f"ordre-{idx}"
        item["sortie_dom_id"] = f"ordre-sortie-{idx}"
        if valide:
            item["url_sortie"] = f"/fragments/ordres/{ident}/sortie"
            item["avertissement_ident"] = None
        else:
            item["url_sortie"] = None
            item["avertissement_ident"] = (
                f"Identifiant d'ordre invalide ({ident!r}) : consultation de la sortie désactivée."
            )
        prepares.append(item)
    return prepares


def _preparer_idees_affichage(idees_liste: list[dict[str, Any]]) -> list[dict[str, Any]]:
    preparees: list[dict[str, Any]] = []
    for idx, idee_item in enumerate(idees_liste, start=1):
        item = dict(idee_item)
        ident = item.get("id")
        valide = est_ident_strict(ident)
        item["ident_valide"] = valide
        item["dom_id"] = f"idee-{idx}"
        if valide:
            item["url_changer"] = f"/actions/idees/{ident}"
            item["avertissement_ident"] = None
        else:
            item["url_changer"] = None
            item["avertissement_ident"] = (
                f"Identifiant d'idée invalide ({ident!r}) : actions désactivées."
            )
        preparees.append(item)
    return preparees


def _construire_compteur_approbations(cartes: list[dict[str, Any]]) -> dict[str, Any]:
    cartes_preparees = _preparer_cartes_affichage(cartes)
    par_cartouche: dict[str, int] = {}
    for carte in cartes_preparees:
        c = str(carte.get("cartouche") or "")
        par_cartouche[c] = par_cartouche.get(c, 0) + 1
    return {
        "cartes": cartes_preparees,
        "groupes": _grouper_cartes(cartes_preparees),
        "total": len(cartes_preparees),
        "par_cartouche": par_cartouche,
        "nb_cartouches": len(par_cartouche),
        "nb_deja_champion": sum(1 for c in cartes_preparees if c.get("etat") == "deja_champion"),
    }


def _normaliser_veille_affichage(
    veille: Any,
    *,
    enregistrer_lien: Callable[[str], str | None] | None = None,
) -> dict[str, Any] | None:
    if not isinstance(veille, dict):
        return None
    brut_items = veille.get("items")
    if not isinstance(brut_items, list):
        brut_items = veille.get("trouvailles")
    items: list[dict[str, str]] = []
    if isinstance(brut_items, list):
        for item in brut_items:
            if isinstance(item, dict):
                titre = str(item.get("titre") or item.get("title") or item.get("nom") or "")
                source = str(item.get("source") or "")
                validee = valider_url_veille_https(item.get("url") or item.get("lien"))
                domaine = validee[1] if validee is not None else ""
                url_ouverture = (
                    (enregistrer_lien(validee[0]) or "")
                    if (validee is not None and enregistrer_lien is not None)
                    else ""
                )
                if titre:
                    items.append(
                        {
                            "titre": titre,
                            "source": source,
                            "domaine": domaine,
                            "url_ouverture": url_ouverture,
                        }
                    )
            elif isinstance(item, str) and item.strip():
                items.append({"titre": item.strip(), "source": "", "domaine": "", "url_ouverture": ""})
    trouvailles = None
    for cle in ("trouvailles_jour", "jour", "nouvelles", "total_jour"):
        val = veille.get(cle)
        if isinstance(val, int) and not isinstance(val, bool):
            trouvailles = val
            break
    if trouvailles is None:
        trouvailles = len(items)
    return {"trouvailles_jour": trouvailles, "articles": items}


async def _lire_corps_json(request: Request, *, autoriser_vide: bool = False) -> dict[str, Any]:
    brut = await request.body()
    if not brut or not brut.strip():
        if autoriser_vide:
            return {}
        raise ErreurTrone("PARAMETRE_INVALIDE", "Corps JSON attendu.")
    try:
        donnees = json.loads(brut.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ErreurTrone("PARAMETRE_INVALIDE", f"JSON invalide : {exc}") from exc
    if not isinstance(donnees, dict):
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le corps JSON doit être un objet.")
    return donnees


class _Statiques(StaticFiles):
    """Fichiers du Trône, revalidés à chaque chargement : une mise à jour s'affiche sans vider le cache."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        reponse = super().file_response(*args, **kwargs)
        reponse.headers["Cache-Control"] = "no-cache"
        return reponse


def creer_app(
    cfg: Config | None = None,
    *,
    signataire: Any = None,
    jeton_csrf: str | None = None,
    jeton_bearer: str | None = None,
    instance: str | None = None,
) -> Starlette:
    """Construit l'application Starlette du Trône de la Forge."""
    if cfg is not None:
        _verifier_adresse_locale(cfg)
    env_jinja = _construire_env_jinja()

    jeton_instance = (
        instance
        or os.environ.get("TRONE_INSTANCE", "").strip()
        or secrets.token_hex(16)
    )
    etat_interne: dict[str, Any] = {
        "cfg": cfg,
        "jeton_csrf": jeton_csrf or generer_jeton_csrf(),
        "jeton_bearer": jeton_bearer,
        "signataire": signataire,
        "instance": jeton_instance,
    }
    verrou_liens = threading.Lock()
    liens_veille: dict[str, str] = {}

    def enregistrer_lien_veille(url: str) -> str | None:
        validee = valider_url_veille_https(url)
        if validee is None:
            return None
        url_https, _domaine = validee
        ident = hashlib.sha256(url_https.encode("utf-8")).hexdigest()[:16]
        with verrou_liens:
            if len(liens_veille) >= 256 and ident not in liens_veille:
                liens_veille.pop(next(iter(liens_veille)))
            liens_veille[ident] = url_https
        return f"/sortie/veille/{ident}"

    def obtenir_cfg() -> Config:
        if etat_interne["cfg"] is None:
            etat_interne["cfg"] = _charger_config_effective()
        return etat_interne["cfg"]

    def obtenir_contexte_securite() -> tuple[Config, str, str]:
        c = obtenir_cfg()
        if etat_interne["jeton_bearer"] is None:
            etat_interne["jeton_bearer"] = charger_ou_creer_jeton_bearer(c)
        return c, etat_interne["jeton_csrf"], etat_interne["jeton_bearer"]

    def rendre(nom_gabarit: str, contexte: dict[str, Any], *, status_code: int = 200, headers: dict[str, str] | None = None) -> HTMLResponse:
        gabarit = env_jinja.get_template(nom_gabarit)
        html = gabarit.render(**contexte)
        return HTMLResponse(html, status_code=status_code, headers=headers)

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        c = obtenir_cfg()
        if etat_interne["jeton_bearer"] is None:
            etat_interne["jeton_bearer"] = await anyio.to_thread.run_sync(
                charger_ou_creer_jeton_bearer, c
            )
        await anyio.to_thread.run_sync(noyau.recuperer_ordres_interrompus, c)
        yield

    # ── Routes API JSON (/api/…) ──────────────────────────────────────────────

    async def api_sante(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "version_api": noyau.VERSION_API,
                "ok": True,
                "service": "trone",
                "instance": etat_interne["instance"],
            }
        )

    async def api_etat(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        donnees = await anyio.to_thread.run_sync(noyau.etat, c)
        return JSONResponse(donnees)

    async def api_vue(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        donnees = await anyio.to_thread.run_sync(
            lambda: noyau.vue(c, enregistrer_lien=enregistrer_lien_veille)
        )
        return JSONResponse(donnees)

    async def api_brief(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        donnees = await anyio.to_thread.run_sync(lambda: noyau.brief(c, marquer_visite=False))
        return JSONResponse({"version_api": noyau.VERSION_API, **donnees})

    async def api_visite(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        res = await anyio.to_thread.run_sync(noyau.marquer_visite, c)
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_approbations(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        from trone.noyau.approbations import file_approbation_avec_avertissements

        cartes_obj, avertissements = await anyio.to_thread.run_sync(
            file_approbation_avec_avertissements, c
        )
        cartes = [carte.to_dict() for carte in cartes_obj]
        par_cartouche: dict[str, int] = {}
        for carte in cartes:
            nom_c = str(carte.get("cartouche") or "")
            par_cartouche[nom_c] = par_cartouche.get(nom_c, 0) + 1
        return JSONResponse(
            {
                "version_api": noyau.VERSION_API,
                "cartes": cartes,
                "total": len(cartes),
                "par_cartouche": par_cartouche,
                "nb_cartouches": len(par_cartouche),
                "avertissements": avertissements,
            }
        )

    async def api_promouvoir(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        corps = await _lire_corps_json(request)
        champion_attendu = corps.get("champion_attendu")
        if not isinstance(champion_attendu, str) or not champion_attendu.strip():
            raise ErreurTrone("PARAMETRE_INVALIDE", "Le champ 'champion_attendu' est obligatoire.")
        res = await anyio.to_thread.run_sync(
            lambda: noyau.promouvoir(
                c,
                ident,
                champion_attendu=champion_attendu.strip(),
                signataire=etat_interne["signataire"],
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_refuser(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        corps = await _lire_corps_json(request, autoriser_vide=True)
        motif = corps.get("motif", "")
        if not isinstance(motif, str):
            raise ErreurTrone("PARAMETRE_INVALIDE", "Le motif doit être une chaîne.")
        res = await anyio.to_thread.run_sync(lambda: noyau.refuser(c, ident, motif=motif))
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_classer_deja_champions(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        nb = await anyio.to_thread.run_sync(noyau.classer_deja_champions, c)
        return JSONResponse({"version_api": noyau.VERSION_API, "classees": nb})

    async def api_rapport(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        texte = await anyio.to_thread.run_sync(noyau.rapport, c, ident)
        return JSONResponse({"version_api": noyau.VERSION_API, "id": ident, "rapport": texte})

    async def api_archives_enregistrer(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        res = await anyio.to_thread.run_sync(noyau.enregistrer, c)
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_archives_envoyer(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        res = await anyio.to_thread.run_sync(noyau.envoyer, c)
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_options_ordres(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        res = await anyio.to_thread.run_sync(noyau.options_ordres, c)
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_ordres_lister(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        liste = await anyio.to_thread.run_sync(noyau.ordres, c)
        return JSONResponse({"version_api": noyau.VERSION_API, "ordres": liste})

    async def api_ordres_lancer(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        corps = await _lire_corps_json(request)
        type_ordre = corps.get("type")
        if not isinstance(type_ordre, str) or not type_ordre.strip():
            raise ErreurTrone("PARAMETRE_INVALIDE", "Le champ 'type' est obligatoire.")
        params = corps.get("params", {})
        res = await anyio.to_thread.run_sync(noyau.lancer_ordre, c, type_ordre.strip(), params)
        return JSONResponse({"version_api": noyau.VERSION_API, "ordre": res}, status_code=201)

    async def api_ordre_detail(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        res = await anyio.to_thread.run_sync(noyau.ordre, c, ident)
        return JSONResponse({"version_api": noyau.VERSION_API, "ordre": res})

    async def api_ordre_sortie(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        lignes_brut = request.query_params.get("lignes", "200")
        try:
            lignes = int(lignes_brut)
        except ValueError as exc:
            raise ErreurTrone("PARAMETRE_INVALIDE", "Le paramètre 'lignes' doit être un entier.") from exc
        res = await anyio.to_thread.run_sync(lambda: noyau.sortie(c, ident, lignes=lignes))
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_catalogue(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        q = request.query_params.get("q", "")
        resultats = await anyio.to_thread.run_sync(noyau.chercher, c, q)
        return JSONResponse({"version_api": noyau.VERSION_API, "q": q, "resultats": resultats})

    async def api_idees_lister(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        etat_filtre = request.query_params.get("etat") or None
        liste = await anyio.to_thread.run_sync(lambda: noyau.idees(c, etat=etat_filtre))
        return JSONResponse({"version_api": noyau.VERSION_API, "idees": liste})

    async def api_idees_creer(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        corps = await _lire_corps_json(request)
        texte = corps.get("texte")
        res = await anyio.to_thread.run_sync(noyau.noter_idee, c, texte)
        return JSONResponse({"version_api": noyau.VERSION_API, "idee": res}, status_code=201)

    async def api_idees_changer(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        corps = await _lire_corps_json(request)
        nouvel_etat = corps.get("etat")
        res = await anyio.to_thread.run_sync(noyau.changer_idee, c, ident, nouvel_etat)
        return JSONResponse({"version_api": noyau.VERSION_API, "idee": res})

    def _verifier_ident_commande(ident: str) -> str:
        if not est_ident_strict(ident):
            raise ErreurTrone("PARAMETRE_INVALIDE", f"Identifiant de commande invalide : {ident!r}")
        return ident

    async def api_commandes_lister(_request: Request) -> JSONResponse:
        c = obtenir_cfg()

        def _charger() -> tuple[list[dict[str, Any]], list[str]]:
            return noyau.commandes(c), noyau.depots_atelier(c)

        liste, depots = await anyio.to_thread.run_sync(_charger)
        return JSONResponse(
            {"version_api": noyau.VERSION_API, "commandes": liste, "depots": depots}
        )

    async def api_commandes_creer(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        corps = await _lire_corps_json(request)
        depot = corps.get("depot")
        titre = corps.get("titre")
        texte = corps.get("texte")
        idee = corps.get("idee")
        rapide = corps.get("rapide", False)
        cle_idempotence = corps.get("cle_idempotence")
        res = await anyio.to_thread.run_sync(
            lambda: noyau.commander(
                c,
                depot,
                titre,
                texte=texte,
                idee=idee,
                rapide=rapide,
                cle_idempotence=cle_idempotence,
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res}, status_code=201)

    async def api_commande_detail(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        detail = await anyio.to_thread.run_sync(noyau.commande, c, ident)
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": detail})

    async def api_commande_valider_spec(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request, autoriser_vide=True)
        res = await anyio.to_thread.run_sync(
            lambda: noyau.valider_spec(
                c,
                ident,
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_corriger_spec(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request)
        res = await anyio.to_thread.run_sync(
            lambda: noyau.corriger_spec(
                c,
                ident,
                corps.get("remarque"),
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_lancer_fabrication(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request, autoriser_vide=True)
        res = await anyio.to_thread.run_sync(
            lambda: noyau.lancer_fabrication(
                c,
                ident,
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_accepter(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request, autoriser_vide=True)
        # Signature Touch ID (forge-atelier) jusqu'à 75 s : toujours hors de la boucle du serveur
        res = await anyio.to_thread.run_sync(
            lambda: noyau.accepter(
                c,
                ident,
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_renvoyer(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request)
        res = await anyio.to_thread.run_sync(
            lambda: noyau.renvoyer(
                c,
                ident,
                corps.get("remarque"),
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_abandonner(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request, autoriser_vide=True)
        res = await anyio.to_thread.run_sync(
            lambda: noyau.abandonner(
                c,
                ident,
                motif=corps.get("motif"),
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_reessayer(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request, autoriser_vide=True)
        res = await anyio.to_thread.run_sync(
            lambda: noyau.reessayer(
                c,
                ident,
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_reprendre(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request, autoriser_vide=True)
        res = await anyio.to_thread.run_sync(
            lambda: noyau.reprendre(
                c,
                ident,
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_atelier_mesures(_request: Request) -> JSONResponse:
        res = await anyio.to_thread.run_sync(noyau.mesures_atelier, obtenir_cfg())
        return JSONResponse({"version_api": noyau.VERSION_API, "mesures": res})

    async def api_commande_rapport(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        res = await anyio.to_thread.run_sync(noyau.rapport_commande, c, ident)
        return JSONResponse(
            {
                "version_api": noyau.VERSION_API,
                "id": ident,
                "markdown": res["markdown"],
                "json": res["json"],
            }
        )

    async def api_commande_valider_plan_etude(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request, autoriser_vide=True)
        _verifier_cles_autorisees(corps, frozenset({"revision", "cle_idempotence"}))
        res = await anyio.to_thread.run_sync(
            lambda: noyau.valider_plan_etude(
                c,
                ident,
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_corriger_plan_etude(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request)
        _verifier_cles_autorisees(corps, frozenset({"remarque", "revision", "cle_idempotence"}))
        res = await anyio.to_thread.run_sync(
            lambda: noyau.corriger_plan_etude(
                c,
                ident,
                corps.get("remarque"),
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    async def api_commande_classer(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_commande(request.path_params["ident"])
        corps = await _lire_corps_json(request, autoriser_vide=True)
        _verifier_cles_autorisees(corps, frozenset({"revision", "cle_idempotence"}))
        res = await anyio.to_thread.run_sync(
            lambda: noyau.classer_commande(
                c,
                ident,
                revision=corps.get("revision"),
                cle_idempotence=corps.get("cle_idempotence"),
            )
        )
        return JSONResponse({"version_api": noyau.VERSION_API, "commande": res})

    # ── Routes API Assistant (/api/assistant/…) ──────────────────────────────

    def _verifier_ident_assistant_route(valeur: str, libelle: str) -> str:
        if not _est_ident_assistant(valeur):
            raise ErreurTrone("PARAMETRE_INVALIDE", f"{libelle} invalide : {valeur!r}")
        return valeur

    async def api_assistant_demarrer_tour(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        corps = await _lire_corps_json(request)
        _verifier_cles_autorisees(corps, frozenset({"message", "conversation_id"}))
        message = corps.get("message")
        conversation_id = corps.get("conversation_id")
        res = await anyio.to_thread.run_sync(
            lambda: noyau.demarrer_tour(c, conversation_id, message)
        )
        return JSONResponse({"version_api": noyau.VERSION_API, **res}, status_code=201)

    async def api_assistant_conversations(_request: Request) -> JSONResponse:
        c = obtenir_cfg()
        res = await anyio.to_thread.run_sync(noyau.conversations_assistant, c)
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_assistant_conversation(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_assistant_route(
            request.path_params["ident"], "Identifiant de conversation"
        )
        res = await anyio.to_thread.run_sync(noyau.conversation_assistant, c, ident)
        return JSONResponse({"version_api": noyau.VERSION_API, "conversation": res})

    async def api_assistant_evenements(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_assistant_route(
            request.path_params["ident"], "Identifiant de conversation"
        )
        tour_id = _verifier_ident_assistant_route(
            request.path_params["tour"], "Identifiant de tour"
        )
        if "apres" not in request.query_params:
            apres = 0
        else:
            apres_brut = request.query_params["apres"]
            if not _RE_CURSEUR_POSITIF.fullmatch(apres_brut):
                raise ErreurTrone(
                    "PARAMETRE_INVALIDE",
                    "Le paramètre 'apres' doit être un entier positif ou nul.",
                )
            apres = int(apres_brut)
        res = await anyio.to_thread.run_sync(
            lambda: noyau.lire_evenements_assistant(c, ident, tour_id, apres=apres)
        )
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_assistant_arreter_tour(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        ident = _verifier_ident_assistant_route(
            request.path_params["ident"], "Identifiant de conversation"
        )
        tour_id = _verifier_ident_assistant_route(
            request.path_params["tour"], "Identifiant de tour"
        )
        corps = await _lire_corps_json(request, autoriser_vide=True)
        _verifier_cles_autorisees(corps, frozenset())
        res = await anyio.to_thread.run_sync(
            noyau.arreter_tour_assistant, c, ident, tour_id
        )
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_assistant_executer_proposition(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        corps = await _lire_corps_json(request)
        # Seuls conversation_id, tour_id et index sont lus : tout autre champ client est ignoré.
        conversation_id = corps.get("conversation_id")
        tour_id = corps.get("tour_id")
        index = corps.get("index")
        res = await anyio.to_thread.run_sync(
            lambda: noyau.executer_proposition(c, conversation_id, tour_id, index)
        )
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    async def api_assistant_source(request: Request) -> JSONResponse:
        c = obtenir_cfg()
        chemin = request.query_params.get("chemin")
        if chemin is None or not chemin:
            raise ErreurTrone("PARAMETRE_INVALIDE", "Le paramètre 'chemin' est obligatoire.")
        res = await anyio.to_thread.run_sync(noyau.lire_source_assistant, c, chemin)
        return JSONResponse({"version_api": noyau.VERSION_API, **res})

    # ── Routes HTML : Page unique, fragments htmx (10 s) et actions ──────────

    async def page_accueil(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        # GET / est strictement pur : la dernière visite est marquée via POST /api/visite
        donnees_vue = await anyio.to_thread.run_sync(
            lambda: noyau.vue(c, enregistrer_lien=enregistrer_lien_veille)
        )
        return rendre(
            "index.html",
            {
                "csrf_token": etat_interne["jeton_csrf"],
                "hx_headers_json": json.dumps({"X-Trone-CSRF": etat_interne["jeton_csrf"]}),
                "vue": donnees_vue,
                "libelles_etat": {
                    "pret": "prête",
                    "travaille": "au travail",
                    "attend": "attend ta décision",
                    "erreur": "en erreur",
                    "a-venir": "à venir",
                },
            },
        )

    async def fragment_brief(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()

        def _charger() -> tuple[dict[str, Any], dict[str, Any]]:
            # Polling : ne jamais écraser derniere_visite
            return noyau.brief(c, marquer_visite=False), noyau.avancement(c)

        br, av = await anyio.to_thread.run_sync(_charger)
        return rendre("_brief.html", {"brief": br, "avancement": av})

    async def fragment_idees(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        liste = await anyio.to_thread.run_sync(noyau.idees, c)
        return rendre("_idees.html", {"idees": _preparer_idees_affichage(liste)})

    async def fragment_approbations(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        from trone.noyau.approbations import file_approbation_avec_avertissements

        cartes_obj, avertissements = await anyio.to_thread.run_sync(
            file_approbation_avec_avertissements, c
        )
        cartes = [carte.to_dict() for carte in cartes_obj]
        return rendre(
            "_approbations.html",
            {
                "approbations": _construire_compteur_approbations(cartes),
                "avertissements_approbations": avertissements,
            },
        )

    async def fragment_rapport(request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        try:
            texte = await anyio.to_thread.run_sync(noyau.rapport, c, ident)
            return rendre("_rapport.html", {"ident": ident, "texte": texte, "erreur": None})
        except ErreurTrone as exc:
            return rendre("_rapport.html", {"ident": ident, "texte": "", "erreur": exc.message})

    async def fragment_avancement(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        av = await anyio.to_thread.run_sync(noyau.avancement, c)
        return rendre(
            "_avancement.html",
            {
                "avancement": av,
                "veille_affichage": _normaliser_veille_affichage(
                    av.get("veille"),
                    enregistrer_lien=enregistrer_lien_veille,
                ),
            },
        )

    async def fragment_ordres(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        liste = await anyio.to_thread.run_sync(noyau.ordres, c)
        return rendre("_ordres.html", {"ordres": _preparer_ordres_affichage(liste)})

    async def fragment_zone_ordres(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()

        def _charger_zone_ordres() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            return noyau.options_ordres(c), noyau.ordres(c)

        opts, liste = await anyio.to_thread.run_sync(_charger_zone_ordres)
        return rendre(
            "_zone_ordres.html",
            {
                "options_ordres": opts,
                "ordres": _preparer_ordres_affichage(liste),
            },
        )

    async def fragment_sortie_ordre(request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        try:
            res = await anyio.to_thread.run_sync(lambda: noyau.sortie(c, ident, lignes=200))
            return rendre("_sortie_ordre.html", {"sortie": res, "erreur": None})
        except ErreurTrone as exc:
            return rendre("_sortie_ordre.html", {"sortie": None, "erreur": exc.message})

    async def fragment_catalogue(request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        q = request.query_params.get("q", "")
        resultats = await anyio.to_thread.run_sync(noyau.chercher, c, q)
        return rendre("_catalogue.html", {"catalogue_q": q, "catalogue_resultats": resultats})

    async def fragment_archives(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        arch = await anyio.to_thread.run_sync(noyau.etat_archives, c)
        return rendre("_archives.html", {"archives": arch})

    # ── Actions HTML htmx (mutations protégées par SecuriteMiddleware) ───────

    async def action_noter_idee(request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        form = await request.form()
        texte = str(form.get("texte") or "")
        message_ok: str | None = None
        message_erreur: str | None = None
        try:
            await anyio.to_thread.run_sync(noyau.noter_idee, c, texte)
            message_ok = "Idée notée."
        except ErreurTrone as exc:
            message_erreur = exc.message
        liste = await anyio.to_thread.run_sync(noyau.idees, c)
        return rendre(
            "_idees.html",
            {
                "idees": _preparer_idees_affichage(liste),
                "message_ok": message_ok,
                "message_erreur": message_erreur,
                "deplier": True,
            },
        )

    async def action_changer_idee(request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        form = await request.form()
        nouvel_etat = str(form.get("etat") or "")
        message_erreur: str | None = None
        try:
            await anyio.to_thread.run_sync(noyau.changer_idee, c, ident, nouvel_etat)
        except ErreurTrone as exc:
            message_erreur = exc.message
        liste = await anyio.to_thread.run_sync(noyau.idees, c)
        return rendre(
            "_idees.html",
            {
                "idees": _preparer_idees_affichage(liste),
                "message_erreur": message_erreur,
                "deplier": True,
            },
        )

    async def action_promouvoir(request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        form = await request.form()
        champion_attendu = str(form.get("champion_attendu") or "").strip()
        message_ok: str | None = None
        message_erreur: str | None = None
        try:
            if not champion_attendu:
                raise ErreurTrone("PARAMETRE_INVALIDE", "Champion attendu manquant.")
            res = await anyio.to_thread.run_sync(
                lambda: noyau.promouvoir(
                    c,
                    ident,
                    champion_attendu=champion_attendu,
                    signataire=etat_interne["signataire"],
                )
            )
            message_ok = f"Promotion enregistrée au registre ({res['cartouche']})."
        except ErreurTrone as exc:
            message_erreur = f"[{exc.code}] {exc.message}"
        cartes = await anyio.to_thread.run_sync(noyau.file_approbation, c)
        return rendre(
            "_approbations.html",
            {
                "approbations": _construire_compteur_approbations(cartes),
                "message_ok": message_ok,
                "message_erreur": message_erreur,
            },
            headers={"HX-Trigger": "trone-maj-archives, trone-decision"},
        )

    async def action_refuser(request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        ident = request.path_params["ident"]
        form = await request.form()
        motif = str(form.get("motif") or "")
        message_ok: str | None = None
        message_erreur: str | None = None
        try:
            await anyio.to_thread.run_sync(lambda: noyau.refuser(c, ident, motif=motif))
            message_ok = f"Carte {ident} classée au registre."
        except ErreurTrone as exc:
            message_erreur = f"[{exc.code}] {exc.message}"
        cartes = await anyio.to_thread.run_sync(noyau.file_approbation, c)
        return rendre(
            "_approbations.html",
            {
                "approbations": _construire_compteur_approbations(cartes),
                "message_ok": message_ok,
                "message_erreur": message_erreur,
            },
            headers={"HX-Trigger": "trone-maj-archives, trone-decision"},
        )

    async def action_classer_deja_champions(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        message_ok: str | None = None
        message_erreur: str | None = None
        try:
            nb = await anyio.to_thread.run_sync(noyau.classer_deja_champions, c)
            if nb > 0:
                message_ok = f"{nb} carte(s) déjà champion classée(s) au registre."
            else:
                message_ok = "Aucune carte déjà champion à classer."
        except ErreurTrone as exc:
            message_erreur = f"[{exc.code}] {exc.message}"
        cartes = await anyio.to_thread.run_sync(noyau.file_approbation, c)
        return rendre(
            "_approbations.html",
            {
                "approbations": _construire_compteur_approbations(cartes),
                "message_ok": message_ok,
                "message_erreur": message_erreur,
            },
            headers={"HX-Trigger": "trone-maj-archives, trone-decision"},
        )

    async def action_lancer_ordre(request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        form = await request.form()
        type_ordre = str(form.get("type") or "").strip()
        message_ok: str | None = None
        message_erreur: str | None = None
        try:
            params: dict[str, Any] = {}
            if type_ordre == "banc":
                params["cartouche"] = str(form.get("cartouche") or "").strip()
                params["challenger"] = str(form.get("challenger") or "").strip()
                params["ref"] = str(form.get("ref") or "HEAD").strip()
                champ = str(form.get("champion") or "").strip()
                if champ:
                    params["champion"] = champ
                passages_brut = str(form.get("passages") or "").strip()
                if passages_brut:
                    try:
                        params["passages"] = int(passages_brut)
                    except ValueError as exc:
                        raise ErreurTrone("PARAMETRE_INVALIDE", "Le nombre de passages doit être un entier.") from exc
            elif type_ordre == "ancrer":
                params["autorite"] = str(form.get("autorite") or "").strip()
            elif type_ordre == "veille":
                params = {}
            res = await anyio.to_thread.run_sync(noyau.lancer_ordre, c, type_ordre, params)
            message_ok = f"Ordre lancé ({res['id']})."
        except ErreurTrone as exc:
            message_erreur = f"[{exc.code}] {exc.message}"
        liste = await anyio.to_thread.run_sync(noyau.ordres, c)
        return rendre(
            "_ordres.html",
            {
                "ordres": _preparer_ordres_affichage(liste),
                "message_ok": message_ok,
                "message_erreur": message_erreur,
            },
        )

    async def action_archives_enregistrer(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        message_ok: str | None = None
        message_erreur: str | None = None
        try:
            res = await anyio.to_thread.run_sync(noyau.enregistrer, c)
            if res.get("envoi_en_attente"):
                message_erreur = res.get("message") or "Commité localement, envoi en attente."
            else:
                message_ok = res.get("message") or "Enregistré et envoyé."
        except ErreurTrone as exc:
            message_erreur = f"[{exc.code}] {exc.message}"
        arch = await anyio.to_thread.run_sync(noyau.etat_archives, c)
        return rendre(
            "_archives.html",
            {"archives": arch, "message_ok": message_ok, "message_erreur": message_erreur},
        )

    async def action_archives_envoyer(_request: Request) -> HTMLResponse:
        c = obtenir_cfg()
        message_ok: str | None = None
        message_erreur: str | None = None
        try:
            res = await anyio.to_thread.run_sync(noyau.envoyer, c)
            message_ok = res.get("message") or "Envoi réussi."
        except ErreurTrone as exc:
            message_erreur = f"[{exc.code}] {exc.message}"
        arch = await anyio.to_thread.run_sync(noyau.etat_archives, c)
        return rendre(
            "_archives.html",
            {"archives": arch, "message_ok": message_ok, "message_erreur": message_erreur},
        )

    async def route_sortie_veille(request: Request) -> Response:
        ident = request.path_params["ident"]
        if not _RE_LIEN_VEILLE_ID.fullmatch(ident):
            return JSONResponse(
                {"code": "LIEN_INTROUVABLE", "message": "Lien de veille introuvable.", "details": None},
                status_code=404,
            )
        with verrou_liens:
            cible = liens_veille.get(ident)
        validee = valider_url_veille_https(cible) if cible else None
        if validee is None:
            return JSONResponse(
                {"code": "LIEN_INTROUVABLE", "message": "Lien de veille introuvable ou non autorisé.", "details": None},
                status_code=404,
            )
        return RedirectResponse(url=validee[0], status_code=303)

    # ── Routes PWA & icônes ───────────────────────────────────────────────────

    async def route_manifest(_request: Request) -> Response:
        contenu = (DOSSIER_STATIC / "manifest.webmanifest").read_bytes()
        return Response(contenu, media_type="application/manifest+json")

    async def route_sw(_request: Request) -> Response:
        contenu = (DOSSIER_STATIC / "sw.js").read_bytes()
        return Response(
            contenu,
            media_type="application/javascript; charset=utf-8",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )

    async def route_icone_192(_request: Request) -> Response:
        return Response(generer_icone_png(192), media_type="image/png")

    async def route_icone_512(_request: Request) -> Response:
        return Response(generer_icone_png(512), media_type="image/png")

    # ── Gestionnaire d'erreurs métier ─────────────────────────────────────────

    async def gerer_erreur_trone(_request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ErreurTrone)
        return JSONResponse(exc.to_dict(), status_code=_statut_http_erreur(exc))

    routes = [
        # Page unique et fragments/actions htmx
        Route("/", page_accueil, methods=["GET"]),
        Route("/fragments/brief", fragment_brief, methods=["GET"]),
        Route("/fragments/idees", fragment_idees, methods=["GET"]),
        Route("/fragments/approbations", fragment_approbations, methods=["GET"]),
        Route("/fragments/experiences/{ident:str}/rapport", fragment_rapport, methods=["GET"]),
        Route("/fragments/avancement", fragment_avancement, methods=["GET"]),
        Route("/fragments/zone-ordres", fragment_zone_ordres, methods=["GET"]),
        Route("/fragments/ordres", fragment_ordres, methods=["GET"]),
        Route("/fragments/ordres/{ident:str}/sortie", fragment_sortie_ordre, methods=["GET"]),
        Route("/fragments/catalogue", fragment_catalogue, methods=["GET"]),
        Route("/fragments/archives", fragment_archives, methods=["GET"]),
        Route("/actions/idees", action_noter_idee, methods=["POST"]),
        Route("/actions/idees/{ident:str}", action_changer_idee, methods=["POST"]),
        Route("/actions/approbations/classer-deja-champions", action_classer_deja_champions, methods=["POST"]),
        Route("/actions/approbations/{ident:str}/promouvoir", action_promouvoir, methods=["POST"]),
        Route("/actions/approbations/{ident:str}/refuser", action_refuser, methods=["POST"]),
        Route("/actions/ordres", action_lancer_ordre, methods=["POST"]),
        Route("/actions/archives/enregistrer", action_archives_enregistrer, methods=["POST"]),
        Route("/actions/archives/envoyer", action_archives_envoyer, methods=["POST"]),
        # API JSON v1
        Route("/api/sante", api_sante, methods=["GET"]),
        Route("/api/etat", api_etat, methods=["GET"]),
        Route("/api/vue", api_vue, methods=["GET"]),
        Route("/api/brief", api_brief, methods=["GET"]),
        Route("/api/visite", api_visite, methods=["POST"]),
        Route("/api/approbations", api_approbations, methods=["GET"]),
        Route("/api/approbations/classer-deja-champions", api_classer_deja_champions, methods=["POST"]),
        Route("/api/approbations/{ident:str}/promouvoir", api_promouvoir, methods=["POST"]),
        Route("/api/approbations/{ident:str}/refuser", api_refuser, methods=["POST"]),
        Route("/api/experiences/{ident:str}/rapport", api_rapport, methods=["GET"]),
        Route("/api/archives/enregistrer", api_archives_enregistrer, methods=["POST"]),
        Route("/api/archives/envoyer", api_archives_envoyer, methods=["POST"]),
        Route("/api/options-ordres", api_options_ordres, methods=["GET"]),
        Route("/api/ordres", api_ordres_lister, methods=["GET"]),
        Route("/api/ordres", api_ordres_lancer, methods=["POST"]),
        Route("/api/ordres/{ident:str}", api_ordre_detail, methods=["GET"]),
        Route("/api/ordres/{ident:str}/sortie", api_ordre_sortie, methods=["GET"]),
        Route("/api/catalogue", api_catalogue, methods=["GET"]),
        Route("/api/idees", api_idees_lister, methods=["GET"]),
        Route("/api/idees", api_idees_creer, methods=["POST"]),
        Route("/api/idees/{ident:str}", api_idees_changer, methods=["PATCH", "POST"]),
        # Commandes de l'Atelier
        Route("/api/commandes", api_commandes_lister, methods=["GET"]),
        Route("/api/commandes", api_commandes_creer, methods=["POST"]),
        Route("/api/commandes/{ident:str}", api_commande_detail, methods=["GET"]),
        Route("/api/commandes/{ident:str}/valider-spec", api_commande_valider_spec, methods=["POST"]),
        Route("/api/commandes/{ident:str}/corriger-spec", api_commande_corriger_spec, methods=["POST"]),
        Route("/api/commandes/{ident:str}/lancer-fabrication", api_commande_lancer_fabrication, methods=["POST"]),
        Route("/api/commandes/{ident:str}/accepter", api_commande_accepter, methods=["POST"]),
        Route("/api/commandes/{ident:str}/renvoyer", api_commande_renvoyer, methods=["POST"]),
        Route("/api/commandes/{ident:str}/abandonner", api_commande_abandonner, methods=["POST"]),
        Route("/api/commandes/{ident:str}/reessayer", api_commande_reessayer, methods=["POST"]),
        Route("/api/commandes/{ident:str}/reprendre", api_commande_reprendre, methods=["POST"]),
        Route("/api/atelier/mesures", api_atelier_mesures, methods=["GET"]),
        Route("/api/commandes/{ident:str}/rapport", api_commande_rapport, methods=["GET"]),
        Route("/api/commandes/{ident:str}/valider-plan-etude", api_commande_valider_plan_etude, methods=["POST"]),
        Route("/api/commandes/{ident:str}/corriger-plan-etude", api_commande_corriger_plan_etude, methods=["POST"]),
        Route("/api/commandes/{ident:str}/classer", api_commande_classer, methods=["POST"]),
        # Assistant de la Forge
        Route("/api/assistant/tours", api_assistant_demarrer_tour, methods=["POST"]),
        Route("/api/assistant/conversations", api_assistant_conversations, methods=["GET"]),
        Route("/api/assistant/conversations/{ident:str}", api_assistant_conversation, methods=["GET"]),
        Route(
            "/api/assistant/conversations/{ident:str}/tours/{tour:str}/evenements",
            api_assistant_evenements,
            methods=["GET"],
        ),
        Route(
            "/api/assistant/conversations/{ident:str}/tours/{tour:str}/arreter",
            api_assistant_arreter_tour,
            methods=["POST"],
        ),
        Route(
            "/api/assistant/propositions/executer",
            api_assistant_executer_proposition,
            methods=["POST"],
        ),
        Route(
            "/api/assistant/source",
            api_assistant_source,
            methods=["GET"],
        ),
        # PWA, redirection externe validée et statiques
        Route("/sortie/veille/{ident:str}", route_sortie_veille, methods=["GET"]),
        Route("/manifest.webmanifest", route_manifest, methods=["GET"]),
        Route("/sw.js", route_sw, methods=["GET"]),
        Route("/icon-192.png", route_icone_192, methods=["GET"]),
        Route("/icon-512.png", route_icone_512, methods=["GET"]),
        Route("/static/icon-192.png", route_icone_192, methods=["GET"]),
        Route("/static/icon-512.png", route_icone_512, methods=["GET"]),
        Mount("/static", app=_Statiques(directory=str(DOSSIER_STATIC), check_dir=False), name="static"),
    ]

    application = Starlette(
        debug=False,
        routes=routes,
        lifespan=lifespan,
        exception_handlers={ErreurTrone: gerer_erreur_trone},
    )
    application.add_middleware(SecuriteMiddleware, obtenir_contexte=obtenir_contexte_securite)
    return application


app = creer_app()
