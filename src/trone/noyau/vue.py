"""Vue opératoire du Trône v0.2 : stations, flux, arbitre (phrase-instrument) et rail."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from archives.registre import Registre

from ._outils import FUSEAU_PARIS, libelle_variante
from . import approbations as _approbations
from .approbations import Carte
from .archives import etat_archives
from .assistant import idees as lister_idees
from .avancement import avancement, blocages_projet, nettoyer_markdown, prochaine_etape_projet
from .config import Config
from .experiences import lister_experiences
from .ordres import options_ordres, ordres as lister_ordres

VERSION_API = 1

ORDRE_STATIONS: tuple[str, ...] = (
    "longue-vue",
    "atelier",
    "marteau",
    "enclume",
    "banc",
    "archives",
    "arsenal",
)

METADONNEES_STATIONS: dict[str, tuple[str, str]] = {
    "longue-vue": ("Longue-vue", "La veille : ce qui bouge et ce qui te concerne."),
    "atelier": ("Atelier", "Tes commandes deviennent des branches livrées."),
    "marteau": ("Marteau", "Les délégations aux stagiaires."),
    "enclume": ("Enclume", "Le bac à sable où tourne tout code étranger."),
    "banc": ("Banc d'essai", "Chaque version mesurée contre le champion."),
    "archives": ("Archives", "La mémoire inviolable : registre, sceau, catalogue."),
    "arsenal": ("Arsenal", "Les champions mis à disposition."),
}

ETAPES_FORGE_DEFAUT: tuple[tuple[str, str], ...] = (
    ("Étape 0", "Adoption"),
    ("Étape 1", "Livre"),
    ("Étape 2", "Longue-vue"),
    ("Étape 3", "Enclume"),
    ("Étape 4", "Banc d'essai"),
    ("Étape 5", "Archives"),
    ("Étape 5 bis", "Trône"),
    ("Étape 6", "Atelier"),
    ("Étape 7", "Trône en ligne"),
    ("Étape 8", "Assistant personnel"),
    ("Étape 9", "Marteau automatisé"),
    ("Étape 10", "Boucle complète"),
    ("Étape 11", "Trône natif et voix"),
    ("Étape 12", "Arsenal"),
    ("Étape 13", "Automatisation"),
    ("Étape 14", "Indépendance"),
)

_PRIORITE_ARBITRE: dict[str, int] = {
    "blocage": 0,
    "decision": 1,
    "livraison": 2,
    "travail": 3,
    "information": 4,
}

_JOURS_FR: tuple[str, ...] = (
    "lundi",
    "mardi",
    "mercredi",
    "jeudi",
    "vendredi",
    "samedi",
    "dimanche",
)

_MOIS_LONGS_FR: tuple[str, ...] = (
    "",
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)

_MOIS_COURTS_FR: tuple[str, ...] = (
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

_NOMBRES_FR_MASC: dict[int, str] = {
    1: "Un",
    2: "Deux",
    3: "Trois",
    4: "Quatre",
    5: "Cinq",
    6: "Six",
    7: "Sept",
    8: "Huit",
    9: "Neuf",
    10: "Dix",
}

_NOMBRES_FR_FEM: dict[int, str] = {
    1: "Une",
    2: "Deux",
    3: "Trois",
    4: "Quatre",
    5: "Cinq",
    6: "Six",
    7: "Sept",
    8: "Huit",
    9: "Neuf",
    10: "Dix",
}

_RE_IDENT_STRICT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_RAIL_MAX = 10
_SEGMENTS_MAX = 3


def _est_ident_strict(valeur: Any) -> bool:
    return (
        isinstance(valeur, str)
        and bool(_RE_IDENT_STRICT.fullmatch(valeur))
        and ".." not in valeur
    )


def _url_sure(valeur: Any) -> str:
    if not isinstance(valeur, str):
        return ""
    propre = valeur.strip()
    if propre.startswith("https://") or propre.startswith("http://"):
        return propre
    return ""


def _nombre_fr(n: int, *, feminin: bool = False) -> str:
    table = _NOMBRES_FR_FEM if feminin else _NOMBRES_FR_MASC
    return table.get(n, str(n))


def _accord(n: int, singulier: str, pluriel: str | None = None) -> str:
    if n <= 1:
        return singulier
    return pluriel if pluriel is not None else singulier + "s"


def _atelier_disponible() -> bool:
    try:
        return importlib.util.find_spec("atelier") is not None
    except (ImportError, ValueError):
        return False


def _normaliser_maintenant(maintenant: datetime | None) -> datetime:
    if maintenant is None:
        return datetime.now(FUSEAU_PARIS)
    if maintenant.tzinfo is None:
        return maintenant.replace(tzinfo=FUSEAU_PARIS)
    return maintenant.astimezone(FUSEAU_PARIS)


def _parser_ts(valeur: Any) -> datetime | None:
    if not isinstance(valeur, str) or not valeur.strip():
        return None
    texte = valeur.strip()
    if texte.endswith("Z"):
        texte = texte[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(texte)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=FUSEAU_PARIS)
    return dt.astimezone(FUSEAU_PARIS)


def _formater_horloge(dt: datetime) -> str:
    return f"{_JOURS_FR[dt.weekday()]} {dt.day} {_MOIS_LONGS_FR[dt.month]}, {dt.strftime('%H:%M')}"


def _formater_quand_rail(dt: datetime, maintenant: datetime) -> str:
    if dt.date() == maintenant.date():
        return dt.strftime("%H:%M")
    if dt.date() == (maintenant.date() - timedelta(days=1)):
        return f"hier {dt.strftime('%H:%M')}"
    return f"{dt.day} {_MOIS_COURTS_FR[dt.month]} {dt.strftime('%H:%M')}"


def _formater_date_courte(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return f"{dt.day} {_MOIS_COURTS_FR[dt.month]}, {dt.strftime('%H:%M')}"


def _formater_duree(secondes: Any) -> str:
    if secondes is None:
        return ""
    try:
        total = int(round(float(secondes)))
    except (TypeError, ValueError):
        return ""
    if total < 60:
        return f"{total} s"
    minutes, reste = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {reste:02d}"
    heures, minutes = divmod(minutes, 60)
    return f"{heures} h {minutes:02d}"


def _nom_agent(agent: str) -> str:
    propre = agent.strip()
    if not propre:
        return "Stagiaire"
    correspondances = {
        "antigravity": "Antigravity",
        "codex": "Codex",
        "claude": "Claude",
    }
    return correspondances.get(propre.casefold(), propre[0].upper() + propre[1:])


def _station_pour_delegation(deleg: dict[str, Any]) -> str | None:
    """Déduit la station cible d'une délégation si son chantier en nomme une explicitement."""
    texte = " ".join(
        str(deleg.get(cle) or "")
        for cle in ("projet", "resume", "detail")
    ).casefold()
    if not texte.strip():
        return None
    correspondances = (
        ("atelier", "atelier"),
        ("enclume", "enclume"),
        ("banc", "banc"),
        ("archives", "archives"),
        ("longue-vue", "longue-vue"),
        ("veille", "longue-vue"),
        ("arsenal", "arsenal"),
    )
    for mot, station_id in correspondances:
        if mot in texte:
            return station_id
    return None


def _lire_delegations_vigie(
    cfg: Config, maintenant: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Lit ~/.labo-ia/journal/ sur les dernières 24 h.

    Délégation ouverte = statut 'actif' sans 'inactif' ensuite pour la même session/agent.
    Retourne (ouvertes, terminees).
    """
    dossier = cfg.labo / "journal"
    if not dossier.is_dir():
        return [], []

    fenetre_debut = maintenant - timedelta(hours=24)
    fenetre_fin = maintenant + timedelta(minutes=5)
    date_min = fenetre_debut.date()
    date_max = fenetre_fin.date()

    evenements: list[tuple[datetime, int, dict[str, Any]]] = []
    index_ordre = 0

    for fichier in sorted(dossier.glob("*.jsonl")):
        try:
            date_fichier = datetime.strptime(fichier.stem, "%Y-%m-%d").date()
        except ValueError:
            continue
        if date_fichier < date_min or date_fichier > date_max:
            continue
        try:
            contenu = fichier.read_text(encoding="utf-8")
        except OSError:
            continue
        for brute in contenu.splitlines():
            ligne = brute.strip()
            if not ligne:
                continue
            try:
                ev = json.loads(ligne)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            agent = str(ev.get("agent") or "").strip()
            if not agent or agent.casefold() == "trone":
                continue
            dt = _parser_ts(ev.get("ts"))
            if dt is None or dt < fenetre_debut or dt > fenetre_fin:
                continue
            evenements.append((dt, index_ordre, ev))
            index_ordre += 1

    evenements.sort(key=lambda item: (item[0], item[1]))

    ouvertes_par_cle: dict[tuple[str, str], dict[str, Any]] = {}
    terminees: list[dict[str, Any]] = []

    for dt, _idx, ev in evenements:
        agent = str(ev.get("agent") or "").strip()
        agent_cf = agent.casefold()
        session = str(ev.get("session") or "").strip()
        projet = nettoyer_markdown(ev.get("projet") or "")
        resume = nettoyer_markdown(ev.get("resume") or "")
        detail = nettoyer_markdown(ev.get("detail") or "")
        statut = str(ev.get("statut") or "").strip().casefold()
        cle = (agent_cf, session) if session else (agent_cf, (projet or resume).casefold())

        if statut == "actif":
            ouvertes_par_cle[cle] = {
                "agent": _nom_agent(agent),
                "agent_brut": agent,
                "session": session,
                "projet": projet,
                "resume": resume or projet or _nom_agent(agent),
                "detail": detail,
                "ts": dt.isoformat(timespec="seconds"),
                "dt": dt,
            }
        elif statut == "inactif":
            ouverte = ouvertes_par_cle.pop(cle, None)
            if ouverte is None and not session:
                # Si la fermeture ne précise pas la session, ferme la plus ancienne de l'agent
                cles_agent = [k for k in ouvertes_par_cle if k[0] == agent_cf]
                if cles_agent:
                    ouverte = ouvertes_par_cle.pop(cles_agent[0])
            terminees.append(
                {
                    "agent": _nom_agent(agent),
                    "agent_brut": agent,
                    "session": session or (ouverte["session"] if ouverte else ""),
                    "projet": projet or (ouverte["projet"] if ouverte else ""),
                    "resume": resume or (ouverte["resume"] if ouverte else "") or projet or _nom_agent(agent),
                    "detail": detail or (ouverte["detail"] if ouverte else ""),
                    "ts": dt.isoformat(timespec="seconds"),
                    "dt": dt,
                    "debut_dt": ouverte["dt"] if ouverte else dt,
                }
            )

    ouvertes = sorted(ouvertes_par_cle.values(), key=lambda d: d["dt"], reverse=True)
    terminees.sort(key=lambda d: d["dt"])
    return ouvertes, terminees


def _lire_entrees_registre(cfg: Config) -> list[dict[str, Any]]:
    if not cfg.archives.is_dir() or not cfg.registre_chemin.is_file():
        return []
    try:
        return Registre(cfg.registre_chemin).entrees()
    except (OSError, ValueError, json.JSONDecodeError):
        return []


def _nom_objet_carte(carte: Carte) -> str:
    chall = carte.challenger.split("@", 1)[0].strip() if carte.challenger else ""
    if chall and chall != carte.cartouche:
        return chall
    return carte.cartouche


def _nom_objet_ordre(ordre: dict[str, Any]) -> str:
    params = ordre.get("params") if isinstance(ordre.get("params"), dict) else {}
    t = str(ordre.get("type") or "")
    if t == "banc":
        cartouche = str(params.get("cartouche") or "").strip()
        challenger = str(params.get("challenger") or "").strip()
        if cartouche and challenger and challenger != cartouche:
            return f"{challenger} ({cartouche})"
        return cartouche or challenger or "du Banc"
    if t == "veille":
        return "la veille"
    if t == "ancrer":
        autorite = str(params.get("autorite") or "").strip()
        return f"l'ancrage ({autorite})" if autorite else "l'ancrage"
    return t or "l'ordre"


def _cle_ordre_superposition(ordre: dict[str, Any]) -> tuple[str, str]:
    t = str(ordre.get("type") or "")
    params = ordre.get("params") if isinstance(ordre.get("params"), dict) else {}
    cible = str(params.get("cartouche") or "") if t == "banc" else ""
    return (t, cible)


def _normaliser_veille(veille: Any) -> tuple[int | None, list[dict[str, str]]]:
    if not isinstance(veille, dict):
        return None, []
    brut = veille.get("items")
    if not isinstance(brut, list):
        brut = veille.get("trouvailles")
    articles: list[dict[str, str]] = []
    if isinstance(brut, list):
        for item in brut:
            if isinstance(item, dict):
                titre = nettoyer_markdown(item.get("titre") or item.get("title") or item.get("nom") or "")
                source = nettoyer_markdown(item.get("source") or "")
                url = _url_sure(item.get("url") or item.get("lien"))
                if titre:
                    articles.append({"titre": titre, "source": source, "url": url})
            elif isinstance(item, str) and item.strip():
                articles.append({"titre": nettoyer_markdown(item), "source": "", "url": ""})
    total: int | None = None
    for cle in ("trouvailles_jour", "jour", "nouvelles", "total_jour"):
        val = veille.get(cle)
        if isinstance(val, int) and not isinstance(val, bool):
            total = val
            break
    if total is None:
        total = len(articles)
    return total, articles


@dataclass(frozen=True)
class _DonneesVue:
    maintenant: datetime
    cartes: list[Carte]
    avertissements_approb: list[str]
    avancement: dict[str, Any]
    archives: dict[str, Any]
    entrees_registre: list[dict[str, Any]]
    ordres: list[dict[str, Any]]
    options_ordres: dict[str, Any]
    idees: list[dict[str, Any]]
    experiences: list[dict[str, Any]]
    avertissements_exp: list[str]
    delegations_ouvertes: list[dict[str, Any]]
    delegations_terminees: list[dict[str, Any]]
    atelier_disponible: bool
    avertissements: list[str]


def _collecter_donnees(cfg: Config, maintenant: datetime | None = None) -> _DonneesVue:
    dt_now = _normaliser_maintenant(maintenant)
    cartes, avert_approb = _approbations.file_approbation_avec_avertissements(cfg)
    av = avancement(cfg)
    arch = etat_archives(cfg)
    entrees = _lire_entrees_registre(cfg)
    liste_ordres = lister_ordres(cfg)
    opts = options_ordres(cfg)
    liste_idees = lister_idees(cfg)
    experiences, avert_exp = lister_experiences(cfg)
    ouvertes, terminees = _lire_delegations_vigie(cfg, dt_now)

    avertissements: list[str] = []
    for source in (
        cfg.chemins_manquants(),
        avert_approb,
        av.get("avertissements") or [],
        arch.get("problemes") or [],
    ):
        for msg in source:
            if msg not in avertissements:
                avertissements.append(msg)

    return _DonneesVue(
        maintenant=dt_now,
        cartes=cartes,
        avertissements_approb=avert_approb,
        avancement=av,
        archives=arch,
        entrees_registre=entrees,
        ordres=liste_ordres,
        options_ordres=opts,
        idees=liste_idees,
        experiences=experiences,
        avertissements_exp=avert_exp,
        delegations_ouvertes=ouvertes,
        delegations_terminees=terminees,
        atelier_disponible=_atelier_disponible(),
        avertissements=avertissements,
    )


def _classer_ordres_recents(
    ordres: list[dict[str, Any]], maintenant: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Sépare les ordres en (en_cours, erreurs_actives_24h, termines_24h)."""
    fenetre_debut = maintenant - timedelta(hours=24)
    en_cours: list[dict[str, Any]] = []
    erreurs: list[dict[str, Any]] = []
    termines: list[dict[str, Any]] = []
    cles_reussies: set[tuple[str, str]] = set()

    # Les ordres sont déjà triés du plus récent au plus ancien
    for o in ordres:
        statut = str(o.get("statut") or "")
        cle = _cle_ordre_superposition(o)
        if statut == "en_cours":
            en_cours.append(o)
            continue
        dt_ref = _parser_ts(o.get("fin")) or _parser_ts(o.get("debut"))
        if dt_ref is not None and dt_ref < fenetre_debut:
            continue
        if statut == "termine":
            cles_reussies.add(cle)
            termines.append(o)
        elif statut in {"erreur", "interrompu"}:
            if cle not in cles_reussies:
                erreurs.append(o)

    return en_cours, erreurs, termines


def _etat_composite(*, disponible: bool = True, erreur: int = 0, attend: int = 0, travaille: int = 0) -> str:
    if not disponible:
        return "a-venir"
    if erreur > 0:
        return "erreur"
    if attend > 0:
        return "attend"
    if travaille > 0:
        return "travaille"
    return "pret"


def _item_ordre(o: dict[str, Any]) -> dict[str, Any]:
    oid = str(o.get("id") or "")
    valide = _est_ident_strict(oid)
    statut = str(o.get("statut") or "")
    t = str(o.get("type") or "")
    params = o.get("params") if isinstance(o.get("params"), dict) else {}
    if t == "banc":
        cartouche = str(params.get("cartouche") or "Banc")
        challenger = str(params.get("challenger") or "")
        quoi = f"Expérience {cartouche}" + (f" · {challenger}" if challenger and challenger != cartouche else "")
    elif t == "veille":
        quoi = "Collecte de la veille"
    elif t == "ancrer":
        aut = str(params.get("autorite") or "")
        quoi = f"Ancrage ({aut})" if aut else "Ancrage du registre"
    else:
        quoi = f"Ordre {t}"

    morceaux: list[str] = []
    lib_statut = {
        "en_cours": "en cours",
        "termine": "réussie" if t == "banc" else "terminé",
        "erreur": "en échec",
        "interrompu": "interrompu",
    }.get(statut, statut)
    morceaux.append(lib_statut)
    duree = _formater_duree(o.get("duree_s"))
    if duree:
        morceaux.append(duree)
    if o.get("verdict"):
        morceaux.append(str(o["verdict"]))
    if o.get("erreur"):
        morceaux.append(nettoyer_markdown(o["erreur"]))

    gestes: list[dict[str, Any]] = []
    if valide:
        gestes.append(
            {
                "libelle": "Voir la sortie",
                "fort": False,
                "action": "sortie",
                "url": f"/api/ordres/{oid}/sortie",
            }
        )
    else:
        morceaux.append("identifiant invalide : actions désactivées")

    return {
        "id": oid,
        "quoi": quoi,
        "detail": ", ".join(m for m in morceaux if m),
        "geste": gestes[0] if gestes else None,
        "gestes": gestes,
        "meta": {
            "type": t,
            "statut": statut,
            "ident_valide": valide,
        },
    }


def _construire_stations(d: _DonneesVue) -> dict[str, dict[str, Any]]:
    en_cours, erreurs, termines = _classer_ordres_recents(d.ordres, d.maintenant)

    def _filtrer(liste: list[dict[str, Any]], type_cible: str) -> list[dict[str, Any]]:
        return [o for o in liste if o.get("type") == type_cible]

    # 1. Longue-vue
    nb_trouvailles, articles_veille = _normaliser_veille(d.avancement.get("veille"))
    veille_en_cours = _filtrer(en_cours, "veille")
    veille_erreurs = _filtrer(erreurs, "veille")
    lv_trav = len(veille_en_cours)
    lv_err = len(veille_erreurs)
    lv_etat = _etat_composite(erreur=lv_err, travaille=lv_trav)
    if lv_err:
        lv_ligne = "dernière collecte en échec"
    elif lv_trav:
        lv_ligne = "collecte en cours"
    elif nb_trouvailles is not None and nb_trouvailles > 0:
        lv_ligne = f"{nb_trouvailles} {_accord(nb_trouvailles, 'trouvaille')} aujourd'hui"
    elif nb_trouvailles == 0:
        lv_ligne = "rien de neuf aujourd'hui"
    else:
        lv_ligne = "veille indisponible"

    lv_items: list[dict[str, Any]] = []
    for o in veille_erreurs + veille_en_cours:
        lv_items.append(_item_ordre(o))
    for art in articles_veille[:8]:
        lv_items.append(
            {
                "quoi": art["titre"],
                "detail": art["source"] or "veille du jour",
                "geste": None,
                "gestes": [],
                "meta": {"url_externe": art["url"]} if art["url"] else {},
            }
        )

    # 2. Atelier (a-venir tant que le paquet atelier n'est pas disponible)
    nb_idees_nouv = sum(1 for i in d.idees if i.get("etat") == "nouvelle")
    at_etat = "pret" if d.atelier_disponible else "a-venir"
    if d.atelier_disponible:
        at_ligne = "prêt"
    elif nb_idees_nouv > 0:
        at_ligne = f"étape 6 · {nb_idees_nouv} {_accord(nb_idees_nouv, 'idée')}"
    else:
        at_ligne = "étape 6"
    at_items: list[dict[str, Any]] = []
    for idee in d.idees[:8]:
        iid = str(idee.get("id") or "")
        valide = _est_ident_strict(iid)
        etat_idee = str(idee.get("etat") or "nouvelle")
        gestes_idee: list[dict[str, Any]] = []
        if valide:
            if etat_idee != "retenue":
                gestes_idee.append(
                    {
                        "libelle": "Retenir",
                        "fort": False,
                        "action": "changer_idee",
                        "url": f"/api/idees/{iid}",
                        "payload": {"etat": "retenue"},
                    }
                )
            if etat_idee != "classee":
                gestes_idee.append(
                    {
                        "libelle": "Classer",
                        "fort": False,
                        "action": "changer_idee",
                        "url": f"/api/idees/{iid}",
                        "payload": {"etat": "classee"},
                    }
                )
        at_items.append(
            {
                "id": iid,
                "quoi": str(idee.get("texte") or ""),
                "detail": etat_idee if valide else f"{etat_idee} · identifiant invalide",
                "geste": gestes_idee[0] if gestes_idee else None,
                "gestes": gestes_idee,
                "meta": {"etat": etat_idee, "ident_valide": valide},
            }
        )

    # 3. Marteau (délégations de la Vigie, dernières 24 h)
    ma_trav = len(d.delegations_ouvertes)
    ma_etat = _etat_composite(travaille=ma_trav)
    if ma_trav == 1:
        ma_ligne = f"{d.delegations_ouvertes[0]['agent']} au travail"
    elif ma_trav > 1:
        ma_ligne = f"{ma_trav} délégations en cours"
    elif d.delegations_terminees:
        n_term = len(d.delegations_terminees)
        ma_ligne = f"{n_term} {_accord(n_term, 'délégation')} {_accord(n_term, 'terminée')}"
    else:
        ma_ligne = "aucune délégation en cours"

    ma_items: list[dict[str, Any]] = []
    for deleg in d.delegations_ouvertes:
        heure = deleg["dt"].strftime("%H:%M")
        detail = f"{deleg['agent']}, depuis {heure}"
        if deleg["projet"]:
            detail = f"{deleg['agent']} · {deleg['projet']}, depuis {heure}"
        ma_items.append(
            {
                "quoi": deleg["resume"],
                "detail": detail,
                "geste": None,
                "gestes": [],
                "meta": {"statut": "actif", "station_cible": _station_pour_delegation(deleg)},
            }
        )
    if not ma_items:
        for deleg in reversed(d.delegations_terminees[-4:]):
            heure = deleg["dt"].strftime("%H:%M")
            ma_items.append(
                {
                    "quoi": deleg["resume"],
                    "detail": f"{deleg['agent']}, terminée à {heure}",
                    "geste": None,
                    "gestes": [],
                    "meta": {"statut": "inactif"},
                }
            )

    # 4. Enclume (ordres Banc / missions dans le bac à sable)
    banc_en_cours = _filtrer(en_cours, "banc")
    banc_erreurs = _filtrer(erreurs, "banc")
    banc_termines = _filtrer(termines, "banc")
    en_trav = len(banc_en_cours)
    en_err = len(banc_erreurs)
    en_etat = _etat_composite(erreur=en_err, travaille=en_trav)
    if en_err:
        en_ligne = f"{en_err} {_accord(en_err, 'mission')} en échec"
    elif en_trav:
        en_ligne = f"{en_trav} {_accord(en_trav, 'mission')} en cours"
    elif banc_termines or d.experiences:
        en_ligne = "dernière mission réussie"
    else:
        en_ligne = "au repos"

    en_items: list[dict[str, Any]] = []
    for o in banc_erreurs + banc_en_cours + banc_termines[:4]:
        en_items.append(_item_ordre(o))
    if not en_items and d.experiences:
        derniere = d.experiences[0]
        dt_exp = _parser_ts(derniere.get("termine_le") or derniere.get("cree_le"))
        heure_exp = dt_exp.strftime("%H:%M") if dt_exp else ""
        verdict = str(derniere.get("decision") or derniere.get("statut") or "")
        en_items.append(
            {
                "quoi": f"Expérience {derniere.get('cartouche') or derniere.get('id')}",
                "detail": ", ".join(m for m in (heure_exp, verdict) if m),
                "geste": None,
                "gestes": [],
                "meta": {"experience": derniere.get("id")},
            }
        )

    # 5. Banc d'essai (file d'approbation + champions)
    cartes_err = [c for c in d.cartes if c.etat == "en_erreur"]
    cartes_att = [c for c in d.cartes if c.etat != "en_erreur"]
    cartes_a_decider = [c for c in d.cartes if c.etat == "a_decider"]
    cartes_deja = [c for c in d.cartes if c.etat == "deja_champion"]
    ba_err = len(cartes_err)
    ba_att = len(cartes_att)
    ba_trav = len(banc_en_cours)
    ba_etat = _etat_composite(erreur=ba_err, attend=ba_att, travaille=ba_trav)

    champions_connus = [
        c for c in (d.options_ordres.get("cartouches") or []) if c.get("champion_actuel")
    ]
    if ba_err:
        ba_ligne = f"{ba_err} {_accord(ba_err, 'promotion')} en erreur"
    elif cartes_a_decider:
        n_dec = len(cartes_a_decider)
        ba_ligne = f"{n_dec} {_accord(n_dec, 'promotion')} {_accord(n_dec, 'proposée')}"
    elif ba_att:
        ba_ligne = f"{ba_att} {_accord(ba_att, 'carte')} à classer"
    elif ba_trav:
        ba_ligne = "comparaison en cours"
    elif champions_connus:
        ba_ligne = "champion à jour"
    else:
        ba_ligne = "prêt"

    ba_items: list[dict[str, Any]] = []
    for carte in d.cartes:
        valide = _est_ident_strict(carte.id)
        morceaux_det = [
            f"+{carte.cas_gagnes} {_accord(carte.cas_gagnes, 'cas gagné', 'cas gagnés')}",
            f"{carte.cas_perdus} {_accord(carte.cas_perdus, 'perdu')}",
        ]
        if carte.cas_instables:
            morceaux_det.append(f"{carte.cas_instables} {_accord(carte.cas_instables, 'instable')}")
        if carte.tests_du_challenger:
            morceaux_det.append("tests du challenger")
        if carte.etat == "obsolete":
            morceaux_det.append("obsolète : le champion a changé")
        elif carte.etat == "deja_champion":
            morceaux_det.append("déjà champion : rien à décider")
        elif carte.etat == "en_erreur" and carte.erreur_precedente:
            morceaux_det.append(nettoyer_markdown(carte.erreur_precedente))
        if not valide:
            morceaux_det.append("identifiant invalide : actions désactivées")

        gestes_carte: list[dict[str, Any]] = []
        if valide:
            if carte.peut_promouvoir:
                gestes_carte.append(
                    {
                        "libelle": "Promouvoir",
                        "fort": True,
                        "action": "promouvoir",
                        "url": f"/api/approbations/{carte.id}/promouvoir",
                        "payload": {"champion_attendu": carte.champion_actuel_empreinte},
                    }
                )
            if carte.etat == "deja_champion":
                gestes_carte.append(
                    {
                        "libelle": "Classer",
                        "fort": False,
                        "action": "refuser",
                        "url": f"/api/approbations/{carte.id}/refuser",
                        "payload": {"motif": "déjà champion"},
                    }
                )
            else:
                gestes_carte.append(
                    {
                        "libelle": "Refuser",
                        "fort": False,
                        "action": "refuser",
                        "url": f"/api/approbations/{carte.id}/refuser",
                        "payload": {"motif": "remplacée" if carte.etat == "obsolete" else ""},
                    }
                )
            gestes_carte.append(
                {
                    "libelle": "Rapport",
                    "fort": False,
                    "action": "rapport",
                    "url": f"/api/experiences/{carte.id}/rapport",
                }
            )

        ba_items.append(
            {
                "id": carte.id,
                "quoi": f"{carte.cartouche} · {carte.challenger}",
                "detail": ", ".join(morceaux_det),
                "geste": gestes_carte[0] if gestes_carte else None,
                "gestes": gestes_carte,
                "meta": {
                    "cartouche": carte.cartouche,
                    "etat": carte.etat,
                    "champion_teste": carte.champion_teste,
                    "champion_actuel": carte.champion_actuel,
                    "champion_actuel_empreinte": carte.champion_actuel_empreinte,
                    "challenger": carte.challenger,
                    "tests_du_challenger": carte.tests_du_challenger,
                    "peut_promouvoir": carte.peut_promouvoir and valide,
                    "ident_valide": valide,
                    "explications": carte.explications,
                },
            }
        )

    if not ba_items:
        for c_info in champions_connus:
            ch = c_info["champion_actuel"]
            dt_def = _parser_ts(ch.get("defini_le"))
            date_txt = _formater_date_courte(dt_def)
            ba_items.append(
                {
                    "quoi": f"Champion {c_info['nom']}",
                    "detail": ", ".join(m for m in (ch.get("libelle") or "", date_txt) if m),
                    "geste": None,
                    "gestes": [],
                    "meta": {"cartouche": c_info["nom"]},
                }
            )

    ba_geste_station: dict[str, Any] | None = None
    if len(cartes_deja) >= 1 and not cartes_a_decider:
        ba_geste_station = {
            "libelle": "Tout classer" if len(cartes_deja) > 1 else "Classer la carte",
            "fort": False,
            "action": "classer_deja_champions",
            "url": "/api/approbations/classer-deja-champions",
            "payload": {},
        }
    elif len(cartes_deja) >= 2:
        ba_geste_station = {
            "libelle": f"Tout classer ({len(cartes_deja)} déjà champions)",
            "fort": False,
            "action": "classer_deja_champions",
            "url": "/api/approbations/classer-deja-champions",
            "payload": {},
        }

    # 6. Archives (registre, décisions à enregistrer, dernier ancrage, envoi en attente)
    arch = d.archives
    ancrer_en_cours = _filtrer(en_cours, "ancrer")
    ancrer_erreurs = _filtrer(erreurs, "ancrer")
    ar_problemes = arch.get("problemes") or []
    ar_err = len(ar_problemes) + len(ancrer_erreurs)
    ar_trav = len(ancrer_en_cours)
    nb_non_com = int(arch.get("entrees_non_commitees") or 0)
    nb_ancr_nc = int(arch.get("ancrages_non_commites") or 0)
    nb_a_enregistrer = nb_non_com + nb_ancr_nc
    if arch.get("a_enregistrer") and nb_a_enregistrer == 0:
        nb_a_enregistrer = 1
    ar_att = nb_a_enregistrer
    if ar_att == 0 and arch.get("envoi_en_attente"):
        ar_att = max(1, int(arch.get("commits_en_avance") or 1))
    ar_etat = _etat_composite(erreur=ar_err, attend=ar_att, travaille=ar_trav)

    if ar_err:
        ar_ligne = "ancrage en échec" if ancrer_erreurs and not ar_problemes else "vérification en erreur"
    elif ar_trav:
        ar_ligne = "ancrage en cours"
    elif arch.get("a_enregistrer"):
        if nb_non_com > 0:
            ar_ligne = f"{nb_non_com} {_accord(nb_non_com, 'décision')} à enregistrer"
        else:
            ar_ligne = f"{nb_ancr_nc} {_accord(nb_ancr_nc, 'ancrage')} à enregistrer"
    elif arch.get("envoi_en_attente"):
        ar_ligne = "envoi en attente"
    elif not arch.get("disponible"):
        ar_ligne = "indisponibles"
    else:
        ar_ligne = "à jour"

    ar_items: list[dict[str, Any]] = []
    for prob in ar_problemes[:3]:
        ar_items.append(
            {
                "quoi": "Anomalie Archives",
                "detail": str(prob),
                "geste": None,
                "gestes": [],
                "meta": {"type": "erreur"},
            }
        )
    for o in ancrer_erreurs + ancrer_en_cours:
        ar_items.append(_item_ordre(o))

    if nb_non_com > 0 and d.entrees_registre:
        non_com = d.entrees_registre[-nb_non_com:]
        for ent in reversed(non_com):
            dt_ent = _parser_ts(ent.get("ts"))
            heure_ent = _formater_date_courte(dt_ent)
            ar_items.append(
                {
                    "quoi": str(ent.get("objet") or ent.get("id") or "Entrée du registre"),
                    "detail": ", ".join(m for m in (str(ent.get("type") or ""), heure_ent) if m),
                    "geste": None,
                    "gestes": [],
                    "meta": {"registre_id": ent.get("id")},
                }
            )
    if nb_ancr_nc > 0:
        ar_items.append(
            {
                "quoi": f"{nb_ancr_nc} {_accord(nb_ancr_nc, 'preuve')} d'ancrage non enregistrée",
                "detail": "registre/ancrages/",
                "geste": None,
                "gestes": [],
                "meta": {"type": "ancrage"},
            }
        )
    if arch.get("envoi_en_attente"):
        ar_items.append(
            {
                "quoi": "Commit local en attente d'envoi",
                "detail": "non encore poussé vers le dépôt distant",
                "geste": {
                    "libelle": "Réessayer l'envoi",
                    "fort": False,
                    "action": "envoyer",
                    "url": "/api/archives/envoyer",
                    "payload": {},
                },
                "gestes": [
                    {
                        "libelle": "Réessayer l'envoi",
                        "fort": False,
                        "action": "envoyer",
                        "url": "/api/archives/envoyer",
                        "payload": {},
                    }
                ],
                "meta": {"type": "envoi_en_attente"},
            }
        )

    # Dernier ancrage connu dans le registre
    dernier_ancrage = next(
        (e for e in reversed(d.entrees_registre) if e.get("type") == "ancrage"),
        None,
    )
    if dernier_ancrage is not None:
        dt_an = _parser_ts(dernier_ancrage.get("ts"))
        ar_items.append(
            {
                "quoi": "Dernier ancrage",
                "detail": _formater_date_courte(dt_an) or str(dernier_ancrage.get("objet") or ""),
                "geste": None,
                "gestes": [],
                "meta": {"type": "ancrage"},
            }
        )
    if not ar_items:
        nb_ent = int(arch.get("nb_entrees") or 0)
        ar_items.append(
            {
                "quoi": f"{nb_ent} {_accord(nb_ent, 'entrée')} au registre",
                "detail": "chaîne intègre et à jour" if arch.get("disponible") else "dépôt introuvable",
                "geste": None,
                "gestes": [],
                "meta": {},
            }
        )

    ar_geste_station: dict[str, Any] | None = None
    if arch.get("a_enregistrer") and not ar_problemes:
        lib_enr = (
            f"Enregistrer les {nb_a_enregistrer}"
            if nb_a_enregistrer > 1
            else "Enregistrer"
        )
        ar_geste_station = {
            "libelle": lib_enr,
            "fort": True,
            "action": "enregistrer",
            "url": "/api/archives/enregistrer",
            "payload": {},
        }
    elif arch.get("envoi_en_attente") and not ar_problemes:
        ar_geste_station = {
            "libelle": "Réessayer l'envoi",
            "fort": False,
            "action": "envoyer",
            "url": "/api/archives/envoyer",
            "payload": {},
        }

    # 7. Arsenal (toujours a-venir en v0.2)
    def _pack(
        sid: str,
        *,
        etat: str,
        ligne: str,
        items: list[dict[str, Any]],
        travaille: int = 0,
        attend: int = 0,
        erreur: int = 0,
        geste: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        nom, role = METADONNEES_STATIONS[sid]
        return {
            "id": sid,
            "nom": nom,
            "role": role,
            "etat": etat,
            "travaille": travaille,
            "attend": attend,
            "erreur": erreur,
            "ligne": ligne,
            "items": items,
            "geste": geste,
        }

    return {
        "longue-vue": _pack(
            "longue-vue",
            etat=lv_etat,
            ligne=lv_ligne,
            items=lv_items,
            travaille=lv_trav,
            erreur=lv_err,
        ),
        "atelier": _pack(
            "atelier",
            etat=at_etat,
            ligne=at_ligne,
            items=at_items,
        ),
        "marteau": _pack(
            "marteau",
            etat=ma_etat,
            ligne=ma_ligne,
            items=ma_items,
            travaille=ma_trav,
        ),
        "enclume": _pack(
            "enclume",
            etat=en_etat,
            ligne=en_ligne,
            items=en_items,
            travaille=en_trav,
            erreur=en_err,
        ),
        "banc": _pack(
            "banc",
            etat=ba_etat,
            ligne=ba_ligne,
            items=ba_items,
            travaille=ba_trav,
            attend=ba_att,
            erreur=ba_err,
            geste=ba_geste_station,
        ),
        "archives": _pack(
            "archives",
            etat=ar_etat,
            ligne=ar_ligne,
            items=ar_items,
            travaille=ar_trav,
            attend=ar_att,
            erreur=ar_err,
            geste=ar_geste_station,
        ),
        "arsenal": _pack(
            "arsenal",
            etat="a-venir",
            ligne="étape 12",
            items=[],
        ),
    }


def _construire_flux(d: _DonneesVue) -> list[list[str]]:
    """Couples réels [source, cible] dérivés uniquement de l'activité en cours."""
    couples: list[list[str]] = []
    vus: set[tuple[str, str]] = set()

    def _ajouter(src: str, dst: str) -> None:
        if src == dst or (src, dst) in vus:
            return
        vus.add((src, dst))
        couples.append([src, dst])

    # Délégations en cours ciblant une station connue (ex. chantier atelier -> marteau -> atelier)
    for deleg in d.delegations_ouvertes:
        cible = _station_pour_delegation(deleg)
        if cible is not None:
            _ajouter("marteau", cible)

    # Ordres Banc en cours -> banc -> enclume
    en_cours, _err, _term = _classer_ordres_recents(d.ordres, d.maintenant)
    for o in en_cours:
        if o.get("type") == "banc":
            _ajouter("banc", "enclume")

    return couples


def _construire_arbitre(d: _DonneesVue) -> dict[str, Any]:
    """Phrase-instrument : au plus 3 segments triés par priorité + « Ensuite : … »."""
    en_cours, erreurs, termines = _classer_ordres_recents(d.ordres, d.maintenant)
    candidats: list[tuple[int, int, dict[str, Any]]] = []
    rang_insertion = 0

    def _ajouter_seg(
        type_seg: str,
        *,
        texte: str,
        suite: str,
        station: str,
        lies: list[str] | None = None,
        resume_ensuite: str | None = None,
    ) -> None:
        nonlocal rang_insertion
        chaine = list(dict.fromkeys(lies if lies else [station]))
        if station not in chaine:
            chaine.append(station)
        candidats.append(
            (
                _PRIORITE_ARBITRE[type_seg],
                rang_insertion,
                {
                    "texte": texte,
                    "suite": suite,
                    "station": station,
                    "type": type_seg,
                    "lies": chaine,
                    "_ensuite": resume_ensuite or texte,
                },
            )
        )
        rang_insertion += 1

    # ── 1. BLOCAGES ──────────────────────────────────────────────────────────
    banc_err = [o for o in erreurs if o.get("type") == "banc"]
    if banc_err:
        if len(banc_err) == 1:
            objet = _nom_objet_ordre(banc_err[0])
            _ajouter_seg(
                "blocage",
                texte=f"L'expérience {objet} est bloquée",
                suite=" : son exécution a échoué dans l'Enclume, vérifie la sortie ou relance-la.",
                station="enclume",
                lies=["banc", "enclume"],
                resume_ensuite=f"l'expérience {objet} est en échec dans l'Enclume",
            )
        else:
            n = len(banc_err)
            noms = ", ".join(dict.fromkeys(_nom_objet_ordre(o) for o in banc_err[:2]))
            _ajouter_seg(
                "blocage",
                texte=f"{_nombre_fr(n, feminin=True)} expériences ({noms}) sont bloquées",
                suite=" : leurs tests échouent dans l'Enclume, vérifie les sorties.",
                station="enclume",
                lies=["banc", "enclume"],
                resume_ensuite=f"{n} expériences en échec dans l'Enclume",
            )

    veille_err = [o for o in erreurs if o.get("type") == "veille"]
    if veille_err:
        _ajouter_seg(
            "blocage",
            texte="La veille est bloquée",
            suite=" : la dernière collecte a échoué dans la Longue-vue, relance-la.",
            station="longue-vue",
            lies=["longue-vue"],
            resume_ensuite="la veille a échoué dans la Longue-vue",
        )

    arch = d.archives
    ancrer_err = [o for o in erreurs if o.get("type") == "ancrer"]
    if arch.get("problemes") or ancrer_err:
        detail_ar = (
            "l'ancrage a échoué"
            if ancrer_err and not arch.get("problemes")
            else "une anomalie empêche l'enregistrement"
        )
        _ajouter_seg(
            "blocage",
            texte="Les Archives sont bloquées",
            suite=f" : {detail_ar}, vérifie le dépôt dans les Archives.",
            station="archives",
            lies=["archives"],
            resume_ensuite="les Archives demandent une vérification",
        )

    cartes_err = [c for c in d.cartes if c.etat == "en_erreur"]
    if cartes_err:
        if len(cartes_err) == 1:
            nom_obj = _nom_objet_carte(cartes_err[0])
            _ajouter_seg(
                "blocage",
                texte=f"La promotion de {nom_obj} est bloquée",
                suite=" : vérifie le champion ou réessaie dans le Banc d'essai.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"la promotion de {nom_obj} est bloquée dans le Banc d'essai",
            )
        else:
            n = len(cartes_err)
            _ajouter_seg(
                "blocage",
                texte=f"{_nombre_fr(n, feminin=True)} promotions sont bloquées",
                suite=" : vérifie les erreurs dans le Banc d'essai.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"{n} promotions bloquées dans le Banc d'essai",
            )

    # Blocages signalés par hub_mcp.avancement sur les projets
    for proj in d.avancement.get("projets") or []:
        nb_bl = blocages_projet(proj)
        if nb_bl > 0:
            nom_p = str(proj.get("nom") or "Un projet")
            prochaine = prochaine_etape_projet(proj)
            suite_p = (
                f" : débloque « {prochaine} »."
                if prochaine
                else f" : {nb_bl} {_accord(nb_bl, 'blocage')} à lever."
            )
            _ajouter_seg(
                "blocage",
                texte=f"{nom_p} est bloqué",
                suite=suite_p,
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{nom_p} a {nb_bl} {_accord(nb_bl, 'blocage')}",
            )
            break

    # ── 2. DÉCISIONS ─────────────────────────────────────────────────────────
    cartes_a_decider = [c for c in d.cartes if c.etat == "a_decider"]
    cartes_a_classer = [c for c in d.cartes if c.etat in {"obsolete", "deja_champion"}]

    if cartes_a_decider:
        if len(cartes_a_decider) == 1:
            c0 = cartes_a_decider[0]
            nom_obj = _nom_objet_carte(c0)
            _ajouter_seg(
                "decision",
                texte=f"La promotion de {nom_obj}",
                suite=f" ({c0.cartouche}) attend ta signature dans le Banc d'essai.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"la promotion de {nom_obj} attend ta signature",
            )
        else:
            n = len(cartes_a_decider)
            noms = ", ".join(dict.fromkeys(_nom_objet_carte(c) for c in cartes_a_decider[:2]))
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n, feminin=True)} promotions",
                suite=f" ({noms}) attendent ta signature dans le Banc d'essai.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"{n} promotions attendent ta signature dans le Banc d'essai",
            )

    if arch.get("a_enregistrer") and not arch.get("problemes"):
        nb_non_com = int(arch.get("entrees_non_commitees") or 0)
        nb_ancr_nc = int(arch.get("ancrages_non_commites") or 0)
        total_enr = nb_non_com + nb_ancr_nc
        if total_enr == 0:
            total_enr = 1
        if nb_non_com == 0 and nb_ancr_nc > 0:
            if nb_ancr_nc == 1:
                _ajouter_seg(
                    "decision",
                    texte="Un ancrage",
                    suite=" attend d'être enregistré dans les Archives.",
                    station="archives",
                    lies=["archives"],
                    resume_ensuite="1 ancrage à enregistrer dans les Archives",
                )
            else:
                _ajouter_seg(
                    "decision",
                    texte=f"{_nombre_fr(nb_ancr_nc, feminin=False)} ancrages",
                    suite=" attendent d'être enregistrés dans les Archives.",
                    station="archives",
                    lies=["archives"],
                    resume_ensuite=f"{nb_ancr_nc} ancrages à enregistrer dans les Archives",
                )
        elif total_enr == 1:
            _ajouter_seg(
                "decision",
                texte="Une décision",
                suite=" attend d'être enregistrée dans les Archives.",
                station="archives",
                lies=["archives"],
                resume_ensuite="1 décision à enregistrer dans les Archives",
            )
        else:
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(total_enr, feminin=True)} décisions",
                suite=" attendent d'être enregistrées dans les Archives.",
                station="archives",
                lies=["archives"],
                resume_ensuite=f"{total_enr} décisions à enregistrer dans les Archives",
            )
    elif arch.get("envoi_en_attente") and not arch.get("problemes"):
        _ajouter_seg(
            "decision",
            texte="Les Archives",
            suite=" attendent d'être envoyées vers le dépôt distant.",
            station="archives",
            lies=["archives"],
            resume_ensuite="l'envoi des Archives est en attente",
        )

    if cartes_a_classer and not cartes_a_decider:
        n_cl = len(cartes_a_classer)
        if n_cl == 1:
            c0 = cartes_a_classer[0]
            _ajouter_seg(
                "decision",
                texte=f"Une carte {c0.cartouche}",
                suite=" attend d'être classée dans le Banc d'essai.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"1 carte {c0.cartouche} à classer dans le Banc d'essai",
            )
        else:
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n_cl, feminin=True)} cartes",
                suite=" attendent d'être classées dans le Banc d'essai.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"{n_cl} cartes à classer dans le Banc d'essai",
            )

    # ── 3. LIVRAISONS (récentes, dernières 2 h) ──────────────────────────────
    seuil_livraison = d.maintenant - timedelta(hours=2)
    deleg_livrees = [dl for dl in d.delegations_terminees if dl["dt"] >= seuil_livraison]
    if deleg_livrees:
        derniere_dl = deleg_livrees[-1]
        cible_dl = _station_pour_delegation(derniere_dl)
        lies_dl = ["marteau", cible_dl] if cible_dl else ["marteau"]
        _ajouter_seg(
            "livraison",
            texte=f"{derniere_dl['agent']} a terminé {derniere_dl['resume']}",
            suite=" dans le Marteau : prêt à relire.",
            station="marteau",
            lies=lies_dl,
            resume_ensuite=f"{derniere_dl['resume']} livré par {derniere_dl['agent']}",
        )

    # ── 4. TRAVAIL EN COURS ──────────────────────────────────────────────────
    if d.delegations_ouvertes:
        if len(d.delegations_ouvertes) == 1:
            dl = d.delegations_ouvertes[0]
            cible = _station_pour_delegation(dl)
            lies_tr = ["marteau", cible] if cible else ["marteau"]
            _ajouter_seg(
                "travail",
                texte=f"{dl['agent']} travaille",
                suite=f" sur {dl['resume']} dans le Marteau.",
                station="marteau",
                lies=lies_tr,
                resume_ensuite=f"{dl['agent']} travaille sur {dl['resume']}",
            )
        else:
            n_dl = len(d.delegations_ouvertes)
            lies_tous = ["marteau"] + [
                c for dl in d.delegations_ouvertes if (c := _station_pour_delegation(dl))
            ]
            _ajouter_seg(
                "travail",
                texte=f"{_nombre_fr(n_dl, feminin=True)} délégations",
                suite=" avancent dans le Marteau.",
                station="marteau",
                lies=lies_tous,
                resume_ensuite=f"{n_dl} délégations avancent dans le Marteau",
            )

    banc_run = [o for o in en_cours if o.get("type") == "banc"]
    if banc_run:
        objet = _nom_objet_ordre(banc_run[0])
        _ajouter_seg(
            "travail",
            texte=f"L'expérience {objet}",
            suite=" tourne dans l'Enclume pour le Banc d'essai.",
            station="enclume",
            lies=["banc", "enclume"],
            resume_ensuite=f"l'expérience {objet} tourne dans l'Enclume",
        )

    veille_run = [o for o in en_cours if o.get("type") == "veille"]
    if veille_run:
        _ajouter_seg(
            "travail",
            texte="La veille",
            suite=" collecte les nouveautés dans la Longue-vue.",
            station="longue-vue",
            lies=["longue-vue"],
            resume_ensuite="la veille tourne dans la Longue-vue",
        )

    ancrer_run = [o for o in en_cours if o.get("type") == "ancrer"]
    if ancrer_run:
        _ajouter_seg(
            "travail",
            texte="L'ancrage du registre",
            suite=" tourne dans les Archives.",
            station="archives",
            lies=["archives"],
            resume_ensuite="un ancrage est en cours dans les Archives",
        )

    # Tri par priorité stricte puis ordre d'ajout
    candidats.sort(key=lambda item: (item[0], item[1]))

    nb_trouvailles, _articles = _normaliser_veille(d.avancement.get("veille"))
    veille_deja_citee = False

    if not candidats:
        # Jour calme : une phrase sobre (« Rien ne t'attend. … »)
        if nb_trouvailles and nb_trouvailles > 0:
            veille_deja_citee = True
            trouv_txt = (
                "Une trouvaille du jour est prête"
                if nb_trouvailles == 1
                else f"{_nombre_fr(nb_trouvailles, feminin=True)} trouvailles du jour sont prêtes"
            )
            segments = [
                {
                    "texte": "Rien ne t'attend.",
                    "suite": f" {trouv_txt} dans la Longue-vue.",
                    "station": "longue-vue",
                    "type": "information",
                    "lies": ["longue-vue"],
                }
            ]
        else:
            segments = [
                {
                    "texte": "Rien ne t'attend.",
                    "suite": " Les stations sont au calme, les Archives sont à jour.",
                    "station": "archives",
                    "type": "information",
                    "lies": ["archives"],
                }
            ]
        debordement: list[dict[str, Any]] = []
    else:
        retenus = candidats[:_SEGMENTS_MAX]
        debordement = [item[2] for item in candidats[_SEGMENTS_MAX:]]
        segments = [
            {k: v for k, v in item[2].items() if not k.startswith("_")}
            for item in retenus
        ]

    # Construction de la phrase « Ensuite : … »
    morceaux_ensuite: list[str] = []
    for item in debordement[:2]:
        morceaux_ensuite.append(str(item["_ensuite"]))

    nb_idees_nouv = sum(1 for i in d.idees if i.get("etat") == "nouvelle")
    if nb_idees_nouv == 1:
        morceaux_ensuite.append("1 idée à transformer en commande")
    elif nb_idees_nouv > 1:
        morceaux_ensuite.append(f"{nb_idees_nouv} idées à transformer en commandes")

    if nb_trouvailles and nb_trouvailles > 0 and not veille_deja_citee:
        morceaux_ensuite.append(
            f"{nb_trouvailles} {_accord(nb_trouvailles, 'trouvaille')} dans la Longue-vue"
        )

    if morceaux_ensuite:
        ensuite = "Ensuite : " + ", ".join(morceaux_ensuite) + "."
    else:
        ensuite = "Ensuite : ⌘K pour lancer un ordre ou noter une idée."

    return {
        "segments": segments,
        "ensuite": ensuite,
    }


def _construire_rail(d: _DonneesVue) -> list[dict[str, Any]]:
    """Événements des dernières 24 h + « maintenant » + engagements futurs (≤ 10 éléments)."""
    fenetre_debut = d.maintenant - timedelta(hours=24)
    fenetre_fin = d.maintenant + timedelta(minutes=5)
    evenements_passes: list[dict[str, Any]] = []

    # 1. Entrées du registre des Archives des dernières 24 h
    timestamps_ancrages: list[datetime] = []
    for ent in d.entrees_registre:
        dt = _parser_ts(ent.get("ts"))
        if dt is None or dt < fenetre_debut or dt > fenetre_fin:
            continue
        type_e = str(ent.get("type") or "")
        objet = nettoyer_markdown(ent.get("objet") or "")
        eid = str(ent.get("id") or "")
        if type_e == "ancrage":
            timestamps_ancrages.append(dt)
            evenements_passes.append(
                {
                    "quand": _formater_quand_rail(dt, d.maintenant),
                    "quoi": "Registre ancré",
                    "classe": "passe",
                    "station": "archives",
                    "ts": dt.isoformat(timespec="seconds"),
                }
            )
        elif type_e == "promotion":
            donnees = ent.get("donnees") if isinstance(ent.get("donnees"), dict) else {}
            ds = donnees.get("decision_signee") if isinstance(donnees.get("decision_signee"), dict) else {}
            cartouche = str(ds.get("cartouche") or "").strip()
            quoi = f"Champion {cartouche} promu" if cartouche else (objet or "Champion promu")
            evenements_passes.append(
                {
                    "quand": _formater_quand_rail(dt, d.maintenant),
                    "quoi": quoi,
                    "classe": "passe",
                    "station": "banc",
                    "ts": dt.isoformat(timespec="seconds"),
                }
            )
        elif type_e == "decision":
            est_echec = eid.startswith("forge:decision:echec-promotion-")
            donnees = ent.get("donnees") if isinstance(ent.get("donnees"), dict) else {}
            cartouche = str(donnees.get("cartouche") or "").strip()
            if est_echec:
                quoi = f"Échec promotion {cartouche}" if cartouche else "Échec de promotion"
            else:
                quoi = f"Carte {cartouche} classée" if cartouche else (objet or "Décision au registre")
            evenements_passes.append(
                {
                    "quand": _formater_quand_rail(dt, d.maintenant),
                    "quoi": quoi,
                    "classe": "erreur" if est_echec else "passe",
                    "station": "banc" if est_echec else "archives",
                    "ts": dt.isoformat(timespec="seconds"),
                }
            )
        else:
            evenements_passes.append(
                {
                    "quand": _formater_quand_rail(dt, d.maintenant),
                    "quoi": objet[:48] or f"Registre : {type_e}",
                    "classe": "passe",
                    "station": "archives",
                    "ts": dt.isoformat(timespec="seconds"),
                }
            )

    # 2. Ordres terminés ou en échec des dernières 24 h
    for o in d.ordres:
        statut = str(o.get("statut") or "")
        if statut == "en_cours":
            continue
        dt = _parser_ts(o.get("fin")) or _parser_ts(o.get("debut"))
        if dt is None or dt < fenetre_debut or dt > fenetre_fin:
            continue
        type_o = str(o.get("type") or "")
        est_err = statut in {"erreur", "interrompu"}
        if type_o == "ancrer" and not est_err:
            # Évite le doublon si l'entrée d'ancrage est déjà au registre dans les 2 minutes
            if any(abs((dt - ta).total_seconds()) <= 120 for ta in timestamps_ancrages):
                continue
        if type_o == "banc":
            params = o.get("params") if isinstance(o.get("params"), dict) else {}
            cart = str(params.get("cartouche") or "Banc")
            if est_err:
                quoi = f"Enclume : échec {cart}"
            elif o.get("verdict"):
                quoi = f"Expérience {cart} : {o['verdict']}"
            else:
                quoi = f"Expérience {cart}"
            station = "enclume"
        elif type_o == "veille":
            quoi = "Veille en échec" if est_err else "Veille collectée"
            station = "longue-vue"
        elif type_o == "ancrer":
            quoi = "Ancrage en échec" if est_err else "Registre ancré"
            station = "archives"
        else:
            quoi = f"Ordre {type_o}"
            station = "enclume"

        evenements_passes.append(
            {
                "quand": _formater_quand_rail(dt, d.maintenant),
                "quoi": quoi,
                "classe": "erreur" if est_err else "passe",
                "station": station,
                "ts": dt.isoformat(timespec="seconds"),
            }
        )

    # 3. Délégations terminées des dernières 24 h
    for dl in d.delegations_terminees:
        dt = dl["dt"]
        resume_court = dl["resume"]
        if len(resume_court) > 40:
            resume_court = resume_court[:39].rstrip() + "…"
        evenements_passes.append(
            {
                "quand": _formater_quand_rail(dt, d.maintenant),
                "quoi": f"{dl['agent']} : {resume_court}",
                "classe": "passe",
                "station": "marteau",
                "ts": dt.isoformat(timespec="seconds"),
            }
        )

    # Tri chronologique croissant + dédoublonnage doux (quand, quoi)
    evenements_passes.sort(key=lambda ev: ev["ts"])
    dedoublonnes: list[dict[str, Any]] = []
    vus: set[tuple[str, str]] = set()
    for ev in evenements_passes:
        cle = (ev["quand"], ev["quoi"])
        if cle in vus:
            continue
        vus.add(cle)
        dedoublonnes.append(ev)

    # 4. Marqueur « maintenant » (toujours présent)
    en_cours, _err, _term = _classer_ordres_recents(d.ordres, d.maintenant)
    if d.delegations_ouvertes:
        dl0 = d.delegations_ouvertes[0]
        quoi_now = dl0["resume"][:42]
        station_now: str | None = "marteau"
    elif en_cours:
        o0 = en_cours[0]
        quoi_now = f"En cours : {_nom_objet_ordre(o0)}"[:42]
        station_now = (
            "enclume"
            if o0.get("type") == "banc"
            else ("longue-vue" if o0.get("type") == "veille" else "archives")
        )
    else:
        quoi_now = "Maintenant"
        station_now = None

    point_maintenant = {
        "quand": d.maintenant.strftime("%H:%M"),
        "quoi": quoi_now,
        "classe": "maintenant",
        "station": station_now,
        "ts": d.maintenant.isoformat(timespec="seconds"),
    }

    # 5. Engagements futurs (ordres planifiés : aucun pour l'instant)
    futurs: list[dict[str, Any]] = []

    quota_passes = max(0, _RAIL_MAX - 1 - len(futurs))
    selection_passes = dedoublonnes[-quota_passes:] if quota_passes > 0 else []
    return [*selection_passes, point_maintenant, *futurs][:_RAIL_MAX]


def _formater_livre(livre: Any) -> str:
    if isinstance(livre, dict) and not livre.get("indisponible") and livre.get("mois_eur") is not None:
        mois = str(livre["mois_eur"])
        plafond = livre.get("plafond_eur")
        if plafond:
            return f"Livre {mois} sur {plafond}"
        return f"Livre {mois}"
    return "Livre indisponible"


def _construire_feuille_de_route(av: dict[str, Any]) -> list[dict[str, Any]]:
    """Feuille de route de la Forge (enrichie avec l'avancement réel si disponible)."""
    index_courant = 6  # Étape 5 bis — Trône par défaut
    projets = av.get("projets") if isinstance(av.get("projets"), list) else []
    for proj in projets:
        if isinstance(proj, dict) and str(proj.get("nom") or "").strip().casefold() in {"forge", "la forge"}:
            faites = proj.get("etapes_faites")
            if isinstance(faites, int) and not isinstance(faites, bool) and 0 <= faites < len(ETAPES_FORGE_DEFAUT):
                index_courant = faites
            break

    resultat: list[dict[str, Any]] = []
    for idx, (numero, nom) in enumerate(ETAPES_FORGE_DEFAUT):
        statut = "faite" if idx < index_courant else ("maintenant" if idx == index_courant else "à venir")
        resultat.append({"numero": numero, "nom": nom, "statut": statut})
    return resultat


def stations(cfg: Config, *, maintenant: datetime | None = None) -> dict[str, dict[str, Any]]:
    """Retourne l'état composite, les compteurs, la ligne et les items des 7 stations."""
    return _construire_stations(_collecter_donnees(cfg, maintenant))


def flux(cfg: Config, *, maintenant: datetime | None = None) -> list[list[str]]:
    """Retourne les couples réels [source, cible] dérivés de l'activité en cours."""
    return _construire_flux(_collecter_donnees(cfg, maintenant))


def arbitre(cfg: Config, *, maintenant: datetime | None = None) -> dict[str, Any]:
    """Calcule la phrase-instrument (≤ 3 segments par priorité + « Ensuite : … »)."""
    return _construire_arbitre(_collecter_donnees(cfg, maintenant))


def rail(cfg: Config, *, maintenant: datetime | None = None) -> list[dict[str, Any]]:
    """Retourne le rail opérationnel (≤ 10 éléments : dernières 24 h + maintenant + futurs)."""
    return _construire_rail(_collecter_donnees(cfg, maintenant))


def vue(cfg: Config, *, maintenant: datetime | None = None) -> dict[str, Any]:
    """Agrège en une passe la vue complète du Trône v0.2 (stations, flux, arbitre, rail)."""
    d = _collecter_donnees(cfg, maintenant)
    sts = _construire_stations(d)
    fl = _construire_flux(d)
    arb = _construire_arbitre(d)
    rl = _construire_rail(d)

    return {
        "version_api": VERSION_API,
        "maintenant": d.maintenant.isoformat(timespec="seconds"),
        "horloge": _formater_horloge(d.maintenant),
        "livre": _formater_livre(d.avancement.get("livre")),
        "stations": sts,
        "ordre_stations": list(ORDRE_STATIONS),
        "flux": fl,
        "arbitre": arb,
        "rail": rl,
        "idees": d.idees,
        "approbations_ids": [c.id for c in d.cartes],
        "options_ordres": d.options_ordres,
        "feuille_de_route": _construire_feuille_de_route(d.avancement),
        "avertissements": d.avertissements,
    }


class _ModuleVue(type(sys)):
    """Permet d'appeler `trone.noyau.vue(cfg)` même si le sous-module porte le même nom."""

    def __call__(self, cfg: Config, *, maintenant: datetime | None = None) -> dict[str, Any]:
        return vue(cfg, maintenant=maintenant)


sys.modules[__name__].__class__ = _ModuleVue
