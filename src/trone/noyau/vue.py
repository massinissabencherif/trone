"""Vue opératoire du Trône v0.2 : stations, flux, arbitre (phrase-instrument) et rail."""

from __future__ import annotations

import ipaddress
import json
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ._outils import FUSEAU_PARIS
from . import approbations as _approbations
from . import assistant_moteur as _assistant_moteur
from . import commandes as _commandes
from .approbations import Carte
from .archives import etat_archives, lire_registre_cache
from .assistant import idees as lister_idees
from .avancement import avancement, blocages_projet, nettoyer_markdown
from .config import Config
from .erreurs import ErreurTrone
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
_RE_DOSSIER_DELEGATION = re.compile(
    r"^(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})-([A-Za-z0-9_]+)-(.+)$"
)
_RE_RAPPORT_TITRE = re.compile(
    r"^#*\s*Rapport\s+de\s+d[ée]l[ée]gation\s*[—–-]\s*(.+)$",
    re.IGNORECASE,
)
_RE_CHEMIN_TEXTE = re.compile(
    r"(?:(?:~|\.\.)/[A-Za-z0-9._/@-]+|/(?:Users|home|tmp|var|etc|opt|private)/[A-Za-z0-9._/@-]+|\b[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+/?)"
)

_RAIL_MAX = 10
_RAIL_DELEGATIONS_MAX = 4
_RAIL_QUOI_MAX = 34
_SEGMENTS_MAX = 3
_SEGMENT_MAX = 80
_PHRASE_MAX = 135
_ENSUITE_MAX = 2
_LIGNE_STATION_MAX = 32
_SEUIL_FIGEE = timedelta(minutes=15)

_LIBELLES_BRUTS_JOURNAL: frozenset[str] = frozenset(
    {
        "délégation terminée",
        "delegation terminee",
        "délégation démarrée",
        "delegation demarree",
        "délégation en cours",
        "delegation en cours",
        "délégation",
        "delegation",
        "session terminée",
        "session terminee",
        "session démarrée",
        "session demarree",
        "terminée",
        "terminee",
        "en cours",
        "actif",
        "inactif",
    }
)

_STATION_PROJET_HUB: dict[str, str | None] = {
    "veille-ia": "longue-vue",
    "veille": "longue-vue",
    "longue-vue": "longue-vue",
    "moniteur": "marteau",
    "labo-moniteur": "marteau",
    "marteau": "marteau",
    "hub-mcp": "arsenal",
    "arsenal": "arsenal",
    "atelier": "atelier",
    "enclume": "enclume",
    "banc": "banc",
    "archives": "archives",
    "trone": None,
    "trône": None,
    "forge": None,
    "la forge": None,
}

_ATTENTES_VIDES: frozenset[str] = frozenset(
    {"aucune", "aucun", "rien", "néant", "neant", "ras", "—", "-", "(aucune)", "(rien)"}
)

_ETATS_COMMANDE_TRAVAILLE: frozenset[str] = frozenset(
    {
        "spec_en_cours",
        "plan_en_cours",
        "en_fabrication",
        "verification",
        "integration",
        "analyse_en_cours",
        "etude_plan_en_cours",
        "etude_fabrication",
        "etude_execution",
        "rapport_en_cours",
    }
)
_ETATS_COMMANDE_ATTEND: frozenset[str] = frozenset(
    {"spec_proposee", "en_attente", "livree", "push_en_attente", "etude_plan_propose"}
)
_ETATS_COMMANDE_ERREUR: frozenset[str] = frozenset(
    {"echec", "conflit", "interrompue"}
)
_ETATS_COMMANDE_FINAUX: frozenset[str] = frozenset({"acceptee", "abandonnee"})

_LIBELLES_ETAT_COMMANDE: dict[str, str] = {
    "spec_en_cours": "spec en cours",
    "plan_en_cours": "plan en cours",
    "spec_proposee": "spec à valider",
    "en_attente": "en attente",
    "en_fabrication": "en fabrication",
    "annulation_demandee": "annulation demandée",
    "verification": "en vérification",
    "livree": "livrée",
    "integration": "en intégration",
    "push_en_attente": "envoi en attente",
    "conflit": "conflit",
    "analyse_en_cours": "analyse en cours",
    "etude_plan_en_cours": "plan d'étude en cours",
    "etude_plan_propose": "plan d'étude à valider",
    "etude_fabrication": "variantes en fabrication",
    "etude_execution": "étude en exécution",
    "rapport_en_cours": "rapport en cours",
    "rapport_pret": "rapport prêt",
    "interrompue": "interrompue",
    "echec": "en échec",
    "acceptee": "acceptée",
    "abandonnee": "abandonnée",
}

_PHASE_TRAVAIL_COMMANDE: dict[str, str] = {
    "spec_en_cours": "est en spec",
    "plan_en_cours": "est en plan",
    "en_fabrication": "est en fabrication",
    "verification": "est en vérification",
    "integration": "est en intégration",
    "analyse_en_cours": "est en analyse",
    "etude_plan_en_cours": "prépare son plan",
    "etude_fabrication": "fabrique ses variantes",
    "etude_execution": "tourne dans l'Enclume",
    "rapport_en_cours": "rédige son rapport",
}


def _est_commande_attend(cmd: dict[str, Any]) -> bool:
    etat = str(cmd.get("etat") or "").strip()
    if etat in _ETATS_COMMANDE_ATTEND:
        return True
    return etat == "rapport_pret" and not bool(cmd.get("classee", False))


def _est_commande_finale_vue(cmd: dict[str, Any]) -> bool:
    etat = str(cmd.get("etat") or "").strip()
    if etat in _ETATS_COMMANDE_FINAUX:
        return True
    return etat == "rapport_pret" and bool(cmd.get("classee", False))


def _est_ident_strict(valeur: Any) -> bool:
    return (
        isinstance(valeur, str)
        and bool(_RE_IDENT_STRICT.fullmatch(valeur))
        and ".." not in valeur
    )


_RE_DOMAINE_VALIDE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
_CACHE_JOURNAL_MAX = 64
_LOCK_CACHE_JOURNAL = threading.Lock()
# chemin_resolu -> ((mtime_ns, size, ino), liste_evenements_parses)
_CACHE_JOURNAL: dict[Path, tuple[tuple[int, int, int], list[dict[str, Any]]]] = {}

_CACHE_DOSSIER_DELEG_MAX = 256
_LOCK_CACHE_DOSSIER_DELEG = threading.Lock()
_CACHE_DOSSIER_DELEG: dict[
    tuple[Path, str],
    tuple[tuple[int, int, int] | None, tuple[int, int, int] | None, dict[str, Any]],
] = {}


def valider_url_veille_https(valeur: Any) -> tuple[str, str] | None:
    """Valide strictement une URL externe de veille en HTTPS et retourne (url_https, domaine)."""
    if not isinstance(valeur, str):
        return None
    propre = valeur.strip()
    if not propre or len(propre) > 2048:
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7F or c.isspace() for c in propre):
        return None
    try:
        decoupe = urlsplit(propre)
    except ValueError:
        return None
    if decoupe.scheme.lower() != "https":
        return None
    if not decoupe.netloc or decoupe.username is not None or decoupe.password is not None:
        return None
    hote = (decoupe.hostname or "").strip().lower().rstrip(".")
    if not hote:
        return None
    try:
        ip = ipaddress.ip_address(hote)
    except ValueError:
        if not _RE_DOMAINE_VALIDE.fullmatch(hote):
            return None
        if hote == "localhost" or hote.endswith(".local") or hote.endswith(".localhost"):
            return None
    else:
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return None
    domaine = hote[4:] if hote.startswith("www.") and hote.count(".") >= 2 else hote
    return propre, domaine


def _stat_clef_fichier(chemin: Path) -> tuple[int, int, int] | None:
    try:
        st = chemin.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _lire_fichier_journal_cache(fichier: Path) -> list[dict[str, Any]]:
    """Lit et parse un fichier journal Vigie (.jsonl) avec cache invalidé par mtime/taille/inode."""
    cle_stat = _stat_clef_fichier(fichier)
    if cle_stat is None:
        return []
    try:
        cle_chemin = fichier.resolve()
    except OSError:
        cle_chemin = fichier

    with _LOCK_CACHE_JOURNAL:
        en_cache = _CACHE_JOURNAL.get(cle_chemin)
        if en_cache is not None and en_cache[0] == cle_stat:
            return en_cache[1]

    try:
        contenu = fichier.read_text(encoding="utf-8")
    except OSError:
        return []

    parses: list[dict[str, Any]] = []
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
        if dt is None:
            continue
        titre_ev = _nettoyer_sans_chemin(ev.get("titre") or "")
        if _est_libelle_brut_journal(titre_ev):
            titre_ev = ""
        parses.append(
            {
                "dt": dt,
                "agent": _nom_agent(agent),
                "agent_cf": agent.casefold(),
                "session": str(ev.get("session") or "").strip(),
                "projet": _nettoyer_sans_chemin(ev.get("projet") or ""),
                "detail": str(ev.get("detail") or "").strip(),
                "dossier": str(ev.get("dossier") or "").strip(),
                "titre": titre_ev,
                "statut": str(ev.get("statut") or "").strip().casefold(),
            }
        )

    with _LOCK_CACHE_JOURNAL:
        if len(_CACHE_JOURNAL) >= _CACHE_JOURNAL_MAX and cle_chemin not in _CACHE_JOURNAL:
            _CACHE_JOURNAL.pop(next(iter(_CACHE_JOURNAL)))
        _CACHE_JOURNAL[cle_chemin] = (cle_stat, parses)
    return parses


def _nombre_fr(n: int, *, feminin: bool = False) -> str:
    table = _NOMBRES_FR_FEM if feminin else _NOMBRES_FR_MASC
    return table.get(n, str(n))


def _accord(n: int, singulier: str, pluriel: str | None = None) -> str:
    if n <= 1:
        return singulier
    return pluriel if pluriel is not None else singulier + "s"


def _est_libelle_brut_journal(texte: str) -> bool:
    norm = " ".join(texte.strip().casefold().split())
    return not norm or norm in _LIBELLES_BRUTS_JOURNAL


def _nettoyer_sans_chemin(valeur: Any) -> str:
    """Nettoie Markdown, retours à la ligne et chemins de fichiers."""
    propre = nettoyer_markdown(valeur)
    if not propre:
        return ""
    # Ne garde jamais un paragraphe multi-lignes : prend le texte aplati
    propre = " ".join(propre.split())
    propre = _RE_CHEMIN_TEXTE.sub("", propre)
    propre = re.sub(r"\s{2,}", " ", propre).strip(" ·:,-")
    return propre


def _tronquer(texte: str, limite: int) -> str:
    """Borne strictement un libellé à `limite` caractères avec coupe propre."""
    propre = " ".join(texte.split()).strip()
    if len(propre) <= limite:
        return propre
    if limite <= 1:
        return propre[:limite]
    coupe = propre[: limite - 1]
    if " " in coupe and len(coupe.rsplit(" ", 1)[0]) >= max(6, limite // 2):
        coupe = coupe.rsplit(" ", 1)[0]
    coupe = coupe.rstrip(" ,;:-·(")
    if not coupe:
        coupe = propre[: limite - 1].rstrip()
    return coupe + "…"


def _avec_point(texte: str) -> str:
    """Ajoute un point final seulement si le texte ne se termine pas déjà par une ponctuation terminale."""
    propre = texte.rstrip()
    if not propre:
        return ""
    if propre[-1] in ".…!?":
        return propre
    return propre + "."


def _tronquer_titre_en_priorite(texte: str, limite: int) -> str:
    """Borne `texte` à `limite` en raccourcissant d'abord le titre entre « … » plutôt que la fin de la phrase."""
    propre = " ".join(texte.split()).strip()
    if len(propre) <= limite:
        return propre
    if "«" in propre and "»" in propre:
        avant, _, reste = propre.partition("«")
        corps, sep_f, apres = reste.partition("»")
        if sep_f:
            corps = corps.strip()
            budget_corps = limite - len(avant) - len(apres) - 4  # « + espaces + »
            if budget_corps >= 4:
                return f"{avant}« {_tronquer(corps, budget_corps)} »{apres}"
    return _tronquer(propre, limite)


def _segment_borne(texte: str, suite: str, *, limite: int = _SEGMENT_MAX) -> tuple[str, str]:
    """Garantit len(texte) + len(suite) <= limite sans couper la fin de phrase ni créer de double ponctuation."""
    t = " ".join(texte.split()).strip()
    s_prefix = " " if suite.startswith(" ") else ""
    s_core = " ".join(suite.split()).strip()
    s = (s_prefix + s_core) if s_core else ""
    # Évite toute double ponctuation « …. » ou « .. » dans la suite dès l'entrée
    if s.endswith("…."):
        s = s[:-1]
    if len(t) + len(s) <= limite:
        return t, s

    # 1. Raccourcit en priorité le titre entre guillemets « … » pour préserver la fin de phrase
    dispo_t = limite - len(s)
    if "«" in t and "»" in t:
        avant, _, reste = t.partition("«")
        corps, sep_f, apres = reste.partition("»")
        if sep_f:
            corps = corps.strip()
            budget_corps = dispo_t - len(avant) - len(apres) - 4  # « + espaces + »
            if budget_corps >= 4:
                t = f"{avant}« {_tronquer(corps, budget_corps)} »{apres}"
                if len(t) + len(s) <= limite:
                    return t, s

    # 2. Sinon réduit le texte si la suite laisse assez de place
    if dispo_t >= 14:
        t = _tronquer(t, dispo_t)
        if t.endswith("…") and s == ".":
            s = ""
        if len(t) + len(s) <= limite:
            return t, s

    # 3. Dernier recours : réduit la suite sans jamais produire « …. »
    dispo_s = max(0, limite - len(t))
    if dispo_s == 0:
        return _tronquer(t, limite), ""
    s_sans_point = s_core.rstrip(".")
    budget_core = max(1, dispo_s - len(s_prefix))
    s_reduit = _tronquer(s_sans_point, budget_core)
    s = s_prefix + s_reduit
    if len(t) + len(s) > limite:
        s = _tronquer(s.strip(), dispo_s)
    return t, s


def _atelier_disponible(cfg: Config) -> bool:
    return _commandes.atelier_disponible(cfg)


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


def _formater_depuis(delta: timedelta) -> str:
    """Formate une durée écoulée en français simple (« 14 min », « 2 h »)."""
    total_s = max(0, int(delta.total_seconds()))
    if total_s < 60:
        return "moins d'1 min"
    minutes = total_s // 60
    if minutes < 60:
        return f"{minutes} min"
    heures, reste_min = divmod(minutes, 60)
    if heures >= 2:
        if reste_min >= 45:
            heures += 1
        return f"{heures} h"
    if reste_min < 15:
        return "1 h"
    return f"1 h {reste_min:02d}"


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


def _station_pour_projet_hub(nom_projet: str) -> str | None:
    """Associe un projet de fiche hub à sa station (trone/forge -> aucune)."""
    cle = nom_projet.strip().casefold()
    return _STATION_PROJET_HUB.get(cle)


def _station_pour_delegation(deleg: dict[str, Any]) -> str | None:
    """Déduit la station cible d'une délégation à partir de son chantier ou de son titre."""
    texte = " ".join(
        str(deleg.get(cle) or "")
        for cle in ("chantier", "projet", "titre")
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


def _verbe_delegation(deleg: dict[str, Any]) -> str:
    mode = str(deleg.get("mode") or "").strip().casefold()
    titre_cf = str(deleg.get("titre") or "").strip().casefold()
    if mode == "relecture" or titre_cf.startswith("relecture"):
        return "relit"
    if mode == "recherche" or titre_cf.startswith("recherche"):
        return "explore"
    return "construit"


def _parser_nom_dossier_delegation(nom: str) -> tuple[datetime | None, str, str]:
    """Extrait (debut_dt, agent, slug_lisible) depuis YYYY-MM-DD-HHMM-agent-slug."""
    m = _RE_DOSSIER_DELEGATION.match(nom)
    if not m:
        return None, "", ""
    date_s, hh, mm, agent_raw, slug_raw = m.groups()
    try:
        debut_dt = datetime.strptime(f"{date_s} {hh}:{mm}", "%Y-%m-%d %H:%M").replace(
            tzinfo=FUSEAU_PARIS
        )
    except ValueError:
        debut_dt = None
    slug_lisible = " ".join(slug_raw.replace("-", " ").replace("_", " ").split()).strip()
    return debut_dt, agent_raw, slug_lisible


def _titre_depuis_rapport_md(fichier: Path) -> str:
    """Lit la première ligne utile de rapport.md (« Rapport de délégation — <titre> »)."""
    if not fichier.is_file():
        return ""
    try:
        with fichier.open("r", encoding="utf-8", errors="replace") as flux:
            for _ in range(5):
                ligne = flux.readline(512)
                if not ligne:
                    break
                propre = ligne.strip()
                if not propre:
                    continue
                m = _RE_RAPPORT_TITRE.match(propre)
                if m:
                    titre = _nettoyer_sans_chemin(m.group(1))
                    return "" if _est_libelle_brut_journal(titre) else titre
                if propre.startswith("#"):
                    titre = _nettoyer_sans_chemin(propre.lstrip("#").strip())
                    return "" if _est_libelle_brut_journal(titre) else titre
                break
    except OSError:
        return ""
    return ""


def _dossiers_delegations_racines(cfg: Config) -> list[tuple[Path, str]]:
    """Recense les répertoires pouvant contenir des dossiers de délégations (.equipe, delegations)."""
    candidats: list[tuple[Path, str]] = []
    for nom_depot, chemin_depot in sorted(cfg.depots_connus.items()):
        candidats.append((chemin_depot / ".equipe", nom_depot))
    candidats.extend(
        [
            (cfg.archives / ".equipe", "archives"),
            (cfg.depot_banc / ".equipe", "banc"),
            (cfg.hub_mcp / ".equipe", "hub-mcp"),
            (cfg.hub / ".equipe", ""),
            (cfg.hub / "delegations", ""),
            (cfg.labo / "delegations", ""),
            (cfg.labo / "equipe", ""),
        ]
    )
    vus: set[Path] = set()
    racines: list[tuple[Path, str]] = []
    for dossier, chantier in candidats:
        if not dossier.is_dir():
            continue
        try:
            resolu = dossier.resolve()
        except OSError:
            continue
        if resolu in vus:
            continue
        vus.add(resolu)
        racines.append((dossier, chantier))
    return racines


def _est_dossier_delegation(dossier: Path) -> bool:
    if (
        (dossier / "resultat.json").is_file()
        or (dossier / "rapport.md").is_file()
        or (dossier / "consigne.md").is_file()
    ):
        return True
    return bool(_RE_DOSSIER_DELEGATION.match(dossier.name))


def _lire_dossier_delegation(
    dossier: Path, chantier_defaut: str, maintenant: datetime
) -> dict[str, Any] | None:
    debut_nom, agent_nom, slug_nom = _parser_nom_dossier_delegation(dossier.name)
    # Filtre rapide : ignore les dossiers nommés vieux de plus de 48 h
    if debut_nom is not None and debut_nom < (maintenant - timedelta(hours=48)):
        return None

    f_res = dossier / "resultat.json"
    f_rap = dossier / "rapport.md"
    cle_res = _stat_clef_fichier(f_res) if f_res.is_file() else None
    cle_rap = _stat_clef_fichier(f_rap) if f_rap.is_file() else None
    a_resultat = cle_res is not None
    a_rapport = cle_rap is not None

    try:
        cle_dossier = (dossier.resolve(), chantier_defaut)
    except OSError:
        cle_dossier = (dossier, chantier_defaut)

    with _LOCK_CACHE_DOSSIER_DELEG:
        en_cache = _CACHE_DOSSIER_DELEG.get(cle_dossier)
        if en_cache is not None and en_cache[0] == cle_res and en_cache[1] == cle_rap:
            return dict(en_cache[2])

    ok = True
    raison = ""
    titre = ""
    agent_raw = agent_nom
    mode = ""
    chantier = chantier_defaut
    duree_s: float | None = None
    debut_dt = debut_nom
    fin_dt: datetime | None = None

    if a_resultat:
        try:
            brut = json.loads(f_res.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            brut = {}
        if isinstance(brut, dict):
            if "ok" in brut and isinstance(brut["ok"], bool):
                ok = brut["ok"]
            raison = _nettoyer_sans_chemin(brut.get("raison") or "")
            titre_brut = _nettoyer_sans_chemin(brut.get("titre") or "")
            if titre_brut and not _est_libelle_brut_journal(titre_brut):
                titre = titre_brut
            if isinstance(brut.get("agent"), str) and brut["agent"].strip():
                agent_raw = brut["agent"].strip()
            if isinstance(brut.get("mode"), str) and brut["mode"].strip():
                mode = brut["mode"].strip().casefold()
            if isinstance(brut.get("chantier"), str) and brut["chantier"].strip():
                chantier = brut["chantier"].strip()
            val_duree = brut.get("duree_s")
            if isinstance(val_duree, (int, float)) and not isinstance(val_duree, bool) and val_duree >= 0:
                duree_s = float(val_duree)
            debut_json = _parser_ts(brut.get("debut"))
            if debut_json is not None:
                debut_dt = debut_json
            fin_dt = _parser_ts(brut.get("fin") or brut.get("ts"))

        if fin_dt is None:
            if debut_dt is not None and duree_s is not None:
                fin_dt = debut_dt + timedelta(seconds=duree_s)
            elif debut_dt is not None:
                fin_dt = debut_dt
            else:
                try:
                    fin_dt = datetime.fromtimestamp(f_res.stat().st_mtime, tz=FUSEAU_PARIS)
                except OSError:
                    fin_dt = maintenant

    if not titre and a_rapport:
        titre = _titre_depuis_rapport_md(f_rap)

    if not titre and slug_nom and not _est_libelle_brut_journal(slug_nom):
        titre = slug_nom

    if not mode and titre.casefold().startswith("relecture"):
        mode = "relecture"
    elif not mode and titre.casefold().startswith("recherche"):
        mode = "recherche"

    if fin_dt is None and a_rapport:
        if debut_dt is not None:
            fin_dt = debut_dt
        else:
            try:
                fin_dt = datetime.fromtimestamp(f_rap.stat().st_mtime, tz=FUSEAU_PARIS)
            except OSError:
                fin_dt = maintenant

    info_dossier = {
        "nom": dossier.name,
        "chemin": str(dossier),
        "a_resultat": a_resultat,
        "a_rapport": a_rapport,
        "ok": ok,
        "raison": raison,
        "titre": titre,
        "agent": _nom_agent(agent_raw),
        "agent_cf": agent_raw.strip().casefold(),
        "mode": mode,
        "chantier": chantier,
        "debut_dt": debut_dt,
        "fin_dt": fin_dt,
        "duree_s": duree_s,
    }
    with _LOCK_CACHE_DOSSIER_DELEG:
        if len(_CACHE_DOSSIER_DELEG) >= _CACHE_DOSSIER_DELEG_MAX and cle_dossier not in _CACHE_DOSSIER_DELEG:
            _CACHE_DOSSIER_DELEG.pop(next(iter(_CACHE_DOSSIER_DELEG)))
        _CACHE_DOSSIER_DELEG[cle_dossier] = (cle_res, cle_rap, dict(info_dossier))
    return info_dossier


def _scanner_dossiers_delegations(cfg: Config, maintenant: datetime) -> dict[str, dict[str, Any]]:
    """Indexe les dossiers de délégations récents par nom de dossier."""
    par_nom: dict[str, dict[str, Any]] = {}

    def _enregistrer(entree: Path, chantier: str) -> None:
        info = _lire_dossier_delegation(entree, chantier, maintenant)
        if info is None:
            return
        nom = info["nom"]
        precedent = par_nom.get(nom)
        if precedent is None or (info["a_resultat"] and not precedent["a_resultat"]):
            par_nom[nom] = info

    for racine, chantier in _dossiers_delegations_racines(cfg):
        try:
            enfants = sorted(racine.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for enfant in enfants:
            if enfant.name.startswith(".") or not enfant.is_dir():
                continue
            if _est_dossier_delegation(enfant):
                _enregistrer(enfant, chantier)
            elif racine.name == "delegations":
                # Permet aussi delegations/<chantier>/<date-agent-slug>/
                try:
                    petits_enfants = sorted(enfant.iterdir(), key=lambda p: p.name)
                except OSError:
                    continue
                for pe in petits_enfants:
                    if pe.name.startswith(".") or not pe.is_dir():
                        continue
                    if _est_dossier_delegation(pe):
                        _enregistrer(pe, chantier or enfant.name)
    return par_nom


def _associer_dossier_session(
    sess: dict[str, Any],
    dossiers: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Associe une session du journal Vigie à son dossier de délégation sur disque."""
    # 1. Correspondance directe par nom de session, champ dossier ou detail
    for candidat in (sess.get("session") or "", sess.get("dossier") or ""):
        nom = Path(candidat).name if candidat else ""
        if nom and nom in dossiers:
            return dossiers[nom]
    detail = str(sess.get("detail") or "")
    if detail:
        for nom, info in dossiers.items():
            if nom in detail:
                return info

    # 2. Correspondance par agent + chantier/projet + proximité temporelle (±5 min)
    agent_cf = str(sess.get("agent_cf") or "")
    projet_cf = str(sess.get("projet") or "").strip().casefold()
    debut_sess: datetime = sess["debut_dt"]
    meilleur: tuple[float, dict[str, Any]] | None = None
    for info in dossiers.values():
        if agent_cf and info["agent_cf"] and info["agent_cf"] != agent_cf:
            continue
        chantier_cf = str(info.get("chantier") or "").strip().casefold()
        if projet_cf and chantier_cf and projet_cf != chantier_cf:
            continue
        ref_dt = info["debut_dt"] or info["fin_dt"]
        if ref_dt is None:
            continue
        ecart = abs((debut_sess - ref_dt).total_seconds())
        if ecart <= 300:
            if meilleur is None or ecart < meilleur[0]:
                meilleur = (ecart, info)
    return meilleur[1] if meilleur is not None else None


_AGENTS_DELEGUES = ("codex", "antigravity")


def _normaliser_titre(titre: str) -> str:
    return " ".join(str(titre).casefold().split())


def _sans_echecs_rattrapes(echouees: list[dict[str, Any]], reussies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Un échec est effacé si le même travail (même chantier, titre identique ou prolongé) a réussi ensuite."""
    def rattrape(e: dict[str, Any]) -> bool:
        titre = _normaliser_titre(e.get("titre") or "")
        return bool(titre) and any(
            r.get("chantier") == e.get("chantier") and r["dt"] > e["dt"]
            and _normaliser_titre(r.get("titre") or "").startswith(titre)
            for r in reussies
        )
    return [e for e in echouees if not rattrape(e)]


def _charger_delegations(
    cfg: Config, maintenant: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Charge et réconcilie le journal Vigie + dossiers de délégations (.equipe / delegations).

    Règle 4 :
    - titre lu dans resultat.json (`titre`) ou 1re ligne de rapport.md ; jamais `resume` du journal ;
    - en cours = `actif` sans `inactif` (et sans `resultat.json`) ET dernier événement < 15 min ;
    - figée = `actif` sans `inactif` (et sans `resultat.json`) ET dernier événement >= 15 min ;
    - terminée = `resultat.json` présent (ok: true -> réussie, ok: false -> échouée).

    Retourne (en_cours, figees, terminees_reussies, echouees_24h).
    """
    fenetre_debut = maintenant - timedelta(hours=24)
    fenetre_fin = maintenant + timedelta(minutes=5)
    dossiers = _scanner_dossiers_delegations(cfg, maintenant)

    # 1. Lecture du journal Vigie sur les dernières 24 h (avec cache mtime par fichier)
    evenements: list[tuple[datetime, int, dict[str, Any]]] = []
    dossier_journal = cfg.labo / "journal"
    if dossier_journal.is_dir():
        date_min = fenetre_debut.date()
        date_max = fenetre_fin.date()
        index_ordre = 0
        for fichier in sorted(dossier_journal.glob("*.jsonl")):
            try:
                date_fichier = datetime.strptime(fichier.stem, "%Y-%m-%d").date()
            except ValueError:
                continue
            if date_fichier < date_min or date_fichier > date_max:
                continue
            for ev in _lire_fichier_journal_cache(fichier):
                dt = ev["dt"]
                if dt < fenetre_debut or dt > fenetre_fin:
                    continue
                evenements.append((dt, index_ordre, ev))
                index_ordre += 1

    evenements.sort(key=lambda item: (item[0], item[1]))

    sessions_ouvertes: dict[tuple[str, str], dict[str, Any]] = {}
    sessions_fermees: list[dict[str, Any]] = []

    for dt, _idx, ev in evenements:
        agent_nom = ev["agent"]
        agent_cf = ev["agent_cf"]
        if agent_cf not in _AGENTS_DELEGUES:
            continue  # ex. sessions interactives de Claude journalisées par les crochets de la Vigie
        session = ev["session"]
        projet = ev["projet"]
        detail = ev["detail"]
        dossier_ev = ev["dossier"]
        titre_ev = ev["titre"]
        statut = ev["statut"]
        cle = (agent_cf, session) if session else (agent_cf, projet.casefold())

        if statut == "actif":
            existante = sessions_ouvertes.get(cle)
            if existante is not None:
                existante["dernier_dt"] = dt
                if projet and not existante["projet"]:
                    existante["projet"] = projet
                if dossier_ev and not existante["dossier"]:
                    existante["dossier"] = dossier_ev
                if detail and not existante["detail"]:
                    existante["detail"] = detail
                if titre_ev and not existante["titre"]:
                    existante["titre"] = titre_ev
            else:
                sessions_ouvertes[cle] = {
                    "agent": agent_nom,
                    "agent_cf": agent_cf,
                    "session": session,
                    "projet": projet,
                    "dossier": dossier_ev,
                    "detail": detail,
                    "titre": titre_ev,
                    "debut_dt": dt,
                    "dernier_dt": dt,
                }
        elif statut == "inactif":
            ouverte = sessions_ouvertes.pop(cle, None)
            if ouverte is None and not session:
                cles_agent = [k for k in sessions_ouvertes if k[0] == agent_cf]
                if cles_agent:
                    ouverte = sessions_ouvertes.pop(cles_agent[0])
            sessions_fermees.append(
                {
                    "agent": agent_nom,
                    "agent_cf": agent_cf,
                    "session": session or (ouverte["session"] if ouverte else ""),
                    "projet": projet or (ouverte["projet"] if ouverte else ""),
                    "dossier": dossier_ev or (ouverte["dossier"] if ouverte else ""),
                    "detail": detail or (ouverte["detail"] if ouverte else ""),
                    "titre": titre_ev or (ouverte["titre"] if ouverte else ""),
                    "debut_dt": ouverte["debut_dt"] if ouverte else dt,
                    "fin_dt": dt,
                }
            )
        elif cle in sessions_ouvertes:
            # Événement intermédiaire de la session (heartbeat / progression)
            sessions_ouvertes[cle]["dernier_dt"] = dt

    # 2. Classement des sessions encore ouvertes dans le journal (en cours vs figée vs déjà terminée)
    en_cours: list[dict[str, Any]] = []
    figees: list[dict[str, Any]] = []

    for sess in sessions_ouvertes.values():
        dos = _associer_dossier_session(sess, dossiers)
        if dos is not None and dos["a_resultat"]:
            # resultat.json présent -> délégation terminée (même si `inactif` n'a jamais été écrit)
            continue

        _d_nom, _a_nom, slug_sess = _parser_nom_dossier_delegation(sess["session"])
        titre = (
            (dos["titre"] if dos and dos["titre"] else "")
            or sess["titre"]
            or (slug_sess if slug_sess and not _est_libelle_brut_journal(slug_sess) else "")
            or (sess["projet"] if sess["projet"] and not _est_libelle_brut_journal(sess["projet"]) else "")
            or "une délégation"
        )
        mode = (dos["mode"] if dos else "") or (
            "relecture"
            if titre.casefold().startswith("relecture")
            else ("recherche" if titre.casefold().startswith("recherche") else "developpement")
        )
        chantier = (dos["chantier"] if dos and dos["chantier"] else "") or sess["projet"]
        fiche_dl = {
            "agent": sess["agent"],
            "session": sess["session"],
            "projet": sess["projet"],
            "chantier": chantier,
            "titre": titre,
            "mode": mode,
            "debut_dt": sess["debut_dt"],
            "dernier_dt": sess["dernier_dt"],
            "ts": sess["debut_dt"].isoformat(timespec="seconds"),
        }
        silence = maintenant - sess["dernier_dt"]
        if silence < _SEUIL_FIGEE:
            en_cours.append(fiche_dl)
        else:
            figees.append(fiche_dl)

    # 3. Délégations terminées (`resultat.json` présent sur les dernières 24 h)
    terminees_reussies: list[dict[str, Any]] = []
    echouees_24h: list[dict[str, Any]] = []
    dossiers_vus: set[str] = set()

    for nom, info in dossiers.items():
        if not info["a_resultat"]:
            continue
        if str(info.get("agent") or "").casefold() not in _AGENTS_DELEGUES:
            continue
        fin_dt = info["fin_dt"]
        if fin_dt is None or fin_dt < fenetre_debut or fin_dt > fenetre_fin:
            continue
        dossiers_vus.add(nom)
        titre = info["titre"] or info["chantier"] or "délégation"
        entree_dl = {
            "nom": nom,
            "agent": info["agent"],
            "chantier": info["chantier"],
            "projet": info["chantier"],
            "titre": titre,
            "mode": info["mode"],
            "ok": info["ok"],
            "raison": info["raison"],
            "debut_dt": info["debut_dt"] or fin_dt,
            "dt": fin_dt,
            "ts": fin_dt.isoformat(timespec="seconds"),
        }
        if info["ok"] is False:
            echouees_24h.append(entree_dl)
        else:
            terminees_reussies.append(entree_dl)

    # Anciennes délégations fermées (`inactif`) ayant un rapport.md (sans resultat.json)
    for sess in sessions_fermees:
        if str(sess.get("agent_cf") or "") not in _AGENTS_DELEGUES:
            continue
        dos = _associer_dossier_session(sess, dossiers)
        if dos is None or dos["nom"] in dossiers_vus or not dos["a_rapport"] or not dos["titre"]:
            continue
        fin_dt = sess["fin_dt"]
        if fin_dt < fenetre_debut or fin_dt > fenetre_fin:
            continue
        dossiers_vus.add(dos["nom"])
        terminees_reussies.append(
            {
                "nom": dos["nom"],
                "agent": dos["agent"] or sess["agent"],
                "chantier": dos["chantier"] or sess["projet"],
                "projet": dos["chantier"] or sess["projet"],
                "titre": dos["titre"],
                "mode": dos["mode"],
                "ok": True,
                "raison": "",
                "debut_dt": sess["debut_dt"],
                "dt": fin_dt,
                "ts": fin_dt.isoformat(timespec="seconds"),
            }
        )

    en_cours.sort(key=lambda d: d["debut_dt"], reverse=True)
    figees.sort(key=lambda d: d["dernier_dt"])
    echouees_24h = _sans_echecs_rattrapes(echouees_24h, terminees_reussies)
    echouees_24h.sort(key=lambda d: d["dt"], reverse=True)
    terminees_reussies.sort(key=lambda d: d["dt"])
    return en_cours, figees, terminees_reussies, echouees_24h


_RE_ATTENTE_ATELIER = re.compile(
    r"\b(?:atelier|commandes?|specs?|sp[ée]cifications?|fabrications?)\b",
    re.IGNORECASE,
)


def _attente_concerne_atelier(att: dict[str, str]) -> bool:
    """Retourne True si une attente de Massi concerne l'Atelier ou les commandes."""
    texte = f"{att.get('quoi') or ''} {att.get('pourquoi') or ''}"
    return bool(_RE_ATTENTE_ATELIER.search(texte))


def _attente_courte(quoi: str, limite: int = 40) -> str:
    """« Finir les tests du Trône (v0.1…) : « Enregistrer… » — … » → « finir les tests du Trône »."""
    texte = " ".join(str(quoi).split())
    for sep in (" (", " : ", " — ", " « ", " - "):
        if sep in texte:
            texte = texte.split(sep, 1)[0]
    texte = texte.strip(" .;:,")
    if texte[:1].isupper() and not texte[1:2].isupper():
        texte = texte[:1].lower() + texte[1:]
    return _tronquer(texte, limite)


def _charger_attentes_massi(cfg: Config, av: dict[str, Any]) -> list[dict[str, str]]:
    """Normalise les attentes de Massi (hub_mcp.avancement ou lecture directe de hub/attentes.md)."""
    resultat: list[dict[str, str]] = []
    brutes = av.get("attentes")
    if isinstance(brutes, list):
        for item in brutes:
            if isinstance(item, dict):
                quoi = _nettoyer_sans_chemin(item.get("quoi") or item.get("titre") or "")
                pourquoi = _nettoyer_sans_chemin(item.get("pourquoi") or "")
                quand = _nettoyer_sans_chemin(item.get("quand") or "")
                if quoi and quoi.casefold() not in _ATTENTES_VIDES:
                    resultat.append({"quoi": quoi, "pourquoi": pourquoi, "quand": quand})
            elif isinstance(item, str):
                quoi = _nettoyer_sans_chemin(item)
                if quoi and quoi.casefold() not in _ATTENTES_VIDES:
                    resultat.append({"quoi": quoi, "pourquoi": "", "quand": ""})
    if resultat:
        return resultat

    fichier = cfg.hub / "attentes.md"
    if not fichier.is_file():
        return []
    try:
        contenu = fichier.read_text(encoding="utf-8")
    except OSError:
        return []
    for brute in contenu.splitlines():
        ligne = brute.strip()
        if not ligne or ligne.startswith("#") or ligne.startswith("<!--") or ligne.startswith(">"):
            continue
        if re.match(r"^[-*]\s+\[[xX]\]", ligne):
            continue
        m = re.match(r"^(?:[-*]\s+(?:\[\s\]\s+)?|\d+\.\s+)(.+)$", ligne)
        if not m:
            continue
        quoi = _nettoyer_sans_chemin(m.group(1))
        if quoi and quoi.casefold() not in _ATTENTES_VIDES:
            resultat.append({"quoi": quoi, "pourquoi": "", "quand": ""})
    return resultat


def _points_ouverts_par_station(av: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Convertit les blocages des fiches projets du hub en lignes courtes par station (Règle 2)."""
    par_station: dict[str, list[dict[str, Any]]] = {}
    for proj in av.get("projets") or []:
        if not isinstance(proj, dict):
            continue
        nb = blocages_projet(proj)
        if nb <= 0:
            continue
        nom = str(proj.get("nom") or "").strip()
        sid = _station_pour_projet_hub(nom)
        if sid is None:
            continue
        par_station.setdefault(sid, []).append(
            {
                "quoi": f"{nb} {_accord(nb, 'point ouvert', 'points ouverts')} dans la fiche",
                "detail": f"fiche {nom}",
                "geste": None,
                "gestes": [],
                "meta": {"type": "fiche_projet", "projet": nom, "points_ouverts": nb},
            }
        )
    return par_station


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
        return "Lancer la veille"
    if t == "ancrer":
        return "Ancrer le registre"
    return t or "l'ordre"


def _libelle_ordre_humain(ordre: dict[str, Any]) -> str:
    params = ordre.get("params") if isinstance(ordre.get("params"), dict) else {}
    t = str(ordre.get("type") or "")
    if t == "veille":
        return "Lancer la veille"
    if t == "ancrer":
        return "Ancrer le registre"
    if t == "banc":
        cart = str(params.get("cartouche") or "").strip()
        return f"Banc {cart}" if cart else "Expérience Banc"
    return f"Ordre {t}" if t else "Ordre"


def _cle_ordre_superposition(ordre: dict[str, Any]) -> tuple[str, str]:
    t = str(ordre.get("type") or "")
    params = ordre.get("params") if isinstance(ordre.get("params"), dict) else {}
    cible = str(params.get("cartouche") or "") if t == "banc" else ""
    return (t, cible)


def _normaliser_veille(
    veille: Any,
    *,
    enregistrer_lien: Callable[[str], str | None] | None = None,
) -> tuple[int | None, list[dict[str, str]]]:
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
                validee = valider_url_veille_https(item.get("url") or item.get("lien"))
                domaine = validee[1] if validee is not None else ""
                url_ouverture = (
                    (enregistrer_lien(validee[0]) or "")
                    if (validee is not None and enregistrer_lien is not None)
                    else ""
                )
                if titre:
                    articles.append(
                        {
                            "titre": titre,
                            "source": source,
                            "domaine": domaine,
                            "url_ouverture": url_ouverture,
                        }
                    )
            elif isinstance(item, str) and item.strip():
                articles.append(
                    {
                        "titre": nettoyer_markdown(item),
                        "source": "",
                        "domaine": "",
                        "url_ouverture": "",
                    }
                )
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
    attentes_massi: list[dict[str, str]]
    points_ouverts_stations: dict[str, list[dict[str, Any]]]
    archives: dict[str, Any]
    entrees_registre: list[dict[str, Any]]
    ordres: list[dict[str, Any]]
    options_ordres: dict[str, Any]
    idees: list[dict[str, Any]]
    experiences: list[dict[str, Any]]
    avertissements_exp: list[str]
    delegations_en_cours: list[dict[str, Any]]
    delegations_figees: list[dict[str, Any]]
    delegations_terminees: list[dict[str, Any]]
    delegations_echouees: list[dict[str, Any]]
    atelier_disponible: bool
    commandes_atelier: list[dict[str, Any]]
    depots_atelier: list[str]
    avertissements: list[str]
    atelier_erreur: str | None = None
    enregistrer_lien: Callable[[str], str | None] | None = None


def _collecter_donnees(
    cfg: Config,
    maintenant: datetime | None = None,
    *,
    enregistrer_lien: Callable[[str], str | None] | None = None,
) -> _DonneesVue:
    dt_now = _normaliser_maintenant(maintenant)

    # Lectures mutualisées une seule fois pour toute la requête /api/vue
    experiences, avert_exp = lister_experiences(cfg)
    if cfg.archives.is_dir():
        registre_precharge = lire_registre_cache(cfg.registre_chemin, verifier=True)
        entrees, _err_verif, err_lect, _octets = registre_precharge
        err_reg_approb = [f"Registre des Archives illisible : {err_lect}"] if err_lect else []
    else:
        registre_precharge = None
        entrees = []
        err_reg_approb = [f"Dépôt Archives introuvable : {cfg.archives}"]

    champions_cache: dict[str, dict[str, Any] | None] = {}
    champions_erreurs: dict[str, str] = {}

    with _approbations.avec_collecte_partagee(
        experiences=experiences,
        avertissements_exp=avert_exp,
        entrees_registre=entrees,
        err_registre=err_reg_approb,
        champions_cache=champions_cache,
        champions_erreurs=champions_erreurs,
    ):
        cartes, avert_approb = _approbations.file_approbation_avec_avertissements(cfg)

    av = avancement(cfg)
    attentes_massi = _charger_attentes_massi(cfg, av)
    points_ouverts = _points_ouverts_par_station(av)
    arch = etat_archives(cfg, registre_precharge=registre_precharge)
    liste_ordres = lister_ordres(cfg)
    opts = options_ordres(
        cfg,
        champions_cache=champions_cache,
        champions_erreurs=champions_erreurs,
    )
    liste_idees = lister_idees(cfg)
    en_cours_dl, figees_dl, terminees_dl, echouees_dl = _charger_delegations(cfg, dt_now)

    at_dispo = _atelier_disponible(cfg)
    at_erreur: str | None = None
    commandes_at: list[dict[str, Any]] = []
    depots_at: list[str] = []
    avert_atelier: list[str] = []
    if at_dispo:
        try:
            commandes_at = _commandes.commandes(cfg)
        except ErreurTrone as exc:
            at_erreur = f"Atelier indisponible ({exc.code}) : {exc.message}"
            avert_atelier.append(at_erreur)
        if at_erreur is None:
            try:
                depots_at = _commandes.depots_atelier(cfg)
            except ErreurTrone:
                depots_at = []

    avertissements: list[str] = []
    for source in (
        cfg.chemins_manquants(),
        avert_approb,
        av.get("avertissements") or [],
        arch.get("problemes") or [],
        avert_atelier,
    ):
        for msg in source:
            if msg not in avertissements:
                avertissements.append(msg)

    return _DonneesVue(
        maintenant=dt_now,
        cartes=cartes,
        avertissements_approb=avert_approb,
        avancement=av,
        attentes_massi=attentes_massi,
        points_ouverts_stations=points_ouverts,
        archives=arch,
        entrees_registre=entrees,
        ordres=liste_ordres,
        options_ordres=opts,
        idees=liste_idees,
        experiences=experiences,
        avertissements_exp=avert_exp,
        delegations_en_cours=en_cours_dl,
        delegations_figees=figees_dl,
        delegations_terminees=terminees_dl,
        delegations_echouees=echouees_dl,
        atelier_disponible=at_dispo,
        commandes_atelier=commandes_at,
        depots_atelier=depots_at,
        avertissements=avertissements,
        atelier_erreur=at_erreur,
        enregistrer_lien=enregistrer_lien,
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


def _experiences_en_echec_24h(
    d: _DonneesVue, banc_erreurs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Retourne les expériences en échec (dernières 24 h) non déjà couvertes par un ordre Banc en erreur."""
    fenetre_debut = d.maintenant - timedelta(hours=24)
    cartouches_deja = {
        str((o.get("params") or {}).get("cartouche") or "").strip()
        for o in banc_erreurs
        if isinstance(o.get("params"), dict)
    }
    resultat: list[dict[str, Any]] = []
    for exp in d.experiences:
        statut = str(exp.get("statut") or "").strip().casefold()
        if statut not in {"erreur", "echouee", "interrompue"}:
            continue
        dt = _parser_ts(exp.get("termine_le") or exp.get("cree_le"))
        if dt is not None and dt < fenetre_debut:
            continue
        cart = str(exp.get("cartouche") or "").strip()
        if cart and cart in cartouches_deja:
            continue
        resultat.append(exp)
    return resultat


def _sans_suites_de_points(texte: str) -> str:
    """Remplace toute suite de deux points ou plus par « … » et retire les points finaux."""
    return re.sub(r"\.{2,}", "…", texte).rstrip(". ")


def _titre_commande(cmd: dict[str, Any]) -> str:
    """Retourne un titre propre sans chemin, avec repli après nettoyage sur l'id puis 'Commande'."""
    titre = _sans_suites_de_points(_nettoyer_sans_chemin(cmd.get("titre") or ""))
    if titre:
        return titre
    cid = _sans_suites_de_points(_nettoyer_sans_chemin(cmd.get("id") or ""))
    if cid:
        return cid
    return "Commande"


def _raison_courte_commande(cmd: dict[str, Any]) -> str:
    """Résume la raison d'un blocage de commande en quelques mots propres (sans point final)."""
    etat = str(cmd.get("etat") or "").strip()
    if etat == "conflit":
        return "conflit avec main"
    if etat == "interrompue":
        etape = _nettoyer_sans_chemin(cmd.get("etape_interrompue") or "").rstrip(". ")
        if etape:
            return f"interrompue ({_tronquer(etape, 18).rstrip('.')})"
        return "processus interrompu"
    motif = _sans_suites_de_points(_nettoyer_sans_chemin(cmd.get("motif_echec") or ""))
    if motif:
        return _tronquer(motif, 28).rstrip(".")
    return "erreur d'exécution"


def _rang_tri_commande(cmd: dict[str, Any]) -> tuple[int, str]:
    etat = str(cmd.get("etat") or "").strip()
    if etat in _ETATS_COMMANDE_ERREUR:
        prio = 0
    elif _est_commande_attend(cmd):
        prio = 1
    elif etat in _ETATS_COMMANDE_TRAVAILLE:
        prio = 2
    elif not _est_commande_finale_vue(cmd):
        prio = 3
    else:
        prio = 4
    ts = str(cmd.get("modifie_le") or cmd.get("depuis") or cmd.get("cree_le") or "")
    return (prio, ts)


def _item_commande(cmd: dict[str, Any]) -> dict[str, Any]:
    """Construit un item d'affichage pour une commande de l'Atelier avec ses gestes."""
    cid = str(cmd.get("id") or "")
    valide = _est_ident_strict(cid)
    titre = _titre_commande(cmd)
    depot = str(cmd.get("depot") or "").strip()
    etat = str(cmd.get("etat") or "").strip()
    nature = str(cmd.get("nature") or "modification").strip()
    classee = bool(cmd.get("classee", False))
    conversation_id = cmd.get("conversation_id")
    voie = str(cmd.get("voie") or "normale").strip()
    rev = cmd.get("revision")
    rev_int = rev if isinstance(rev, int) and not isinstance(rev, bool) else None
    actions_possibles = (
        [str(a) for a in cmd["actions_possibles"]]
        if isinstance(cmd.get("actions_possibles"), list)
        else []
    )
    prochaine = cmd.get("prochaine_action_massi")

    morceaux: list[str] = []
    if nature == "analyse":
        morceaux.append("analyse")
    elif nature == "etude":
        morceaux.append("étude")
    if depot:
        morceaux.append(depot)
    if etat == "rapport_pret" and classee:
        morceaux.append("rapport classé")
    else:
        morceaux.append(_LIBELLES_ETAT_COMMANDE.get(etat, etat))
    if voie == "rapide" and nature == "modification":
        morceaux.append("voie rapide")
    if etat in _ETATS_COMMANDE_ERREUR:
        morceaux.append(_raison_courte_commande(cmd))
    elif cmd.get("motif_attente"):
        motif_att = _nettoyer_sans_chemin(cmd.get("motif_attente"))
        if motif_att:
            morceaux.append(_tronquer(motif_att, 36))
    if not valide:
        morceaux.append("identifiant invalide : actions désactivées")

    def _payload(action_nom: str) -> dict[str, Any]:
        p: dict[str, Any] = {}
        if rev_int is not None:
            p["revision"] = rev_int
            p["cle_idempotence"] = f"{cid}:{rev_int}:{action_nom}"
        return p

    gestes: list[dict[str, Any]] = []
    if valide:
        geste_voir_spec = {
            "libelle": "Voir la spec",
            "fort": False,
            "action": "voir_spec",
            "url": f"/api/commandes/{cid}",
            "titre_commande": titre,
        }
        geste_voir_livraison = {
            "libelle": "Voir la livraison",
            "fort": False,
            "action": "voir_livraison",
            "url": f"/api/commandes/{cid}",
            "titre_commande": titre,
        }
        geste_voir_plan_etude = {
            "libelle": "Voir le plan d'étude",
            "fort": False,
            "action": "voir_plan_etude",
            "url": f"/api/commandes/{cid}",
            "titre_commande": titre,
        }
        geste_lire_rapport = {
            "libelle": "Lire le rapport",
            "fort": False,
            "action": "lire_rapport",
            "url": f"/api/commandes/{cid}/rapport",
            "titre_commande": titre,
        }
        geste_abandonner = {
            "libelle": "Abandonner",
            "fort": False,
            "action": "abandonner",
            "url": f"/api/commandes/{cid}/abandonner",
            "payload": _payload("abandonner"),
            "confirmer": f"Abandonner la commande « {titre} » ?",
        }

        if etat == "spec_proposee":
            gestes.extend(
                [
                    {
                        "libelle": "Valider la spec",
                        "fort": False,
                        "action": "valider_spec",
                        "url": f"/api/commandes/{cid}/valider-spec",
                        "payload": _payload("valider_spec"),
                        "confirmer": f"Valider la spec de « {titre} » ? Valider la spec lance la fabrication.",
                    },
                    geste_voir_spec,
                    {
                        "libelle": "Corriger la spec",
                        "fort": False,
                        "action": "corriger_spec",
                        "url": f"/api/commandes/{cid}/corriger-spec",
                        "payload": _payload("corriger_spec"),
                        "demander_remarque": True,
                        "titre_commande": titre,
                    },
                    geste_abandonner,
                ]
            )
        elif etat == "etude_plan_propose":
            gestes.extend(
                [
                    {
                        "libelle": "Valider le plan d'étude",
                        "fort": False,
                        "action": "valider_plan_etude",
                        "url": f"/api/commandes/{cid}/valider-plan-etude",
                        "payload": _payload("valider_plan_etude"),
                        "confirmer": f"Valider le plan de l'étude « {titre} » ?",
                    },
                    geste_voir_plan_etude,
                    {
                        "libelle": "Corriger le plan",
                        "fort": False,
                        "action": "corriger_plan_etude",
                        "url": f"/api/commandes/{cid}/corriger-plan-etude",
                        "payload": _payload("corriger_plan_etude"),
                        "demander_remarque": True,
                        "titre_commande": titre,
                    },
                    geste_abandonner,
                ]
            )
        elif etat == "rapport_pret":
            gestes.append(geste_lire_rapport)
            if not classee:
                gestes.append(
                    {
                        "libelle": "Classer",
                        "fort": False,
                        "action": "classer",
                        "url": f"/api/commandes/{cid}/classer",
                        "payload": _payload("classer"),
                    }
                )
        elif etat == "livree":
            gestes.extend(
                [
                    {
                        "libelle": "Accepter",
                        "fort": True,
                        "action": "accepter",
                        "url": f"/api/commandes/{cid}/accepter",
                        "payload": _payload("accepter"),
                        "touch_id": True,
                    },
                    geste_voir_livraison,
                    {
                        "libelle": "Renvoyer",
                        "fort": False,
                        "action": "renvoyer",
                        "url": f"/api/commandes/{cid}/renvoyer",
                        "payload": _payload("renvoyer"),
                        "demander_remarque": True,
                        "titre_commande": titre,
                    },
                    geste_abandonner,
                ]
            )
        elif etat == "en_attente":
            gestes.extend(
                [
                    {
                        "libelle": "Lancer la fabrication",
                        "fort": False,
                        "action": "lancer_fabrication",
                        "url": f"/api/commandes/{cid}/lancer-fabrication",
                        "payload": _payload("lancer_fabrication"),
                        "confirmer": f"Lancer la fabrication de « {titre} » ?",
                    },
                    geste_voir_spec,
                    geste_abandonner,
                ]
            )
        elif etat in {"echec", "conflit", "push_en_attente"}:
            geste_doc = (
                geste_voir_plan_etude
                if nature == "etude"
                else (geste_voir_livraison if etat in {"conflit", "push_en_attente"} else geste_voir_spec)
            )
            gestes.extend(
                [
                    {
                        "libelle": "Réessayer",
                        "fort": False,
                        "action": "reessayer",
                        "url": f"/api/commandes/{cid}/reessayer",
                        "payload": _payload("reessayer"),
                    },
                    geste_doc,
                    geste_abandonner,
                ]
            )
        elif etat == "interrompue":
            gestes.extend(
                [
                    {
                        "libelle": "Reprendre",
                        "fort": False,
                        "action": "reprendre",
                        "url": f"/api/commandes/{cid}/reprendre",
                        "payload": _payload("reprendre"),
                    },
                    geste_voir_plan_etude if nature == "etude" else geste_voir_spec,
                    geste_abandonner,
                ]
            )
        elif etat in _ETATS_COMMANDE_TRAVAILLE:
            if nature == "etude":
                if etat != "etude_plan_en_cours":
                    gestes.append(geste_voir_plan_etude)
            elif nature == "modification":
                gestes.append(geste_voir_spec)
            if etat not in {"integration", "rapport_en_cours"} and (
                not actions_possibles or "abandonner" in actions_possibles
            ):
                gestes.append(geste_abandonner)
        elif etat == "acceptee":
            gestes.append(geste_voir_livraison)
        elif etat == "abandonnee":
            gestes.append(geste_voir_plan_etude if nature == "etude" else geste_voir_spec)

    return {
        "id": cid,
        "quoi": titre,
        "detail": " · ".join(m for m in morceaux if m),
        "geste": gestes[0] if gestes else None,
        "gestes": gestes,
        "meta": {
            "type": "commande",
            "nature": nature,
            "depot": depot,
            "etat": etat,
            "classee": classee,
            "conversation_id": conversation_id,
            "voie": voie,
            "revision": rev_int,
            "prochaine_action_massi": prochaine,
            "ident_valide": valide,
        },
    }


def _construire_stations(d: _DonneesVue) -> dict[str, dict[str, Any]]:
    en_cours, erreurs, termines = _classer_ordres_recents(d.ordres, d.maintenant)

    def _filtrer(liste: list[dict[str, Any]], type_cible: str) -> list[dict[str, Any]]:
        return [o for o in liste if o.get("type") == type_cible]

    # 1. Longue-vue
    nb_trouvailles, articles_veille = _normaliser_veille(
        d.avancement.get("veille"),
        enregistrer_lien=d.enregistrer_lien,
    )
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
        detail_parts = [p for p in (art["source"], art["domaine"]) if p]
        meta_art: dict[str, Any] = {}
        if art["domaine"]:
            meta_art["domaine"] = art["domaine"]
        if art["url_ouverture"]:
            meta_art["url_ouverture"] = art["url_ouverture"]
        lv_items.append(
            {
                "quoi": art["titre"],
                "detail": " · ".join(detail_parts) if detail_parts else "veille du jour",
                "geste": None,
                "gestes": [],
                "meta": meta_art,
            }
        )
    lv_items.extend(d.points_ouverts_stations.get("longue-vue", []))

    # 2. Atelier (a-venir sans paquet atelier ; erreur si commandes() échoue ; réel sinon)
    nb_idees_nouv = sum(1 for i in d.idees if i.get("etat") == "nouvelle")
    at_operationnel = d.atelier_disponible and d.atelier_erreur is None
    at_trav = 0
    at_att = 0
    at_err = 0
    at_items: list[dict[str, Any]] = []

    if d.atelier_disponible and d.atelier_erreur is not None:
        at_err = 1
        at_etat = "erreur"
        at_ligne = "Atelier indisponible"
        at_items.append(
            {
                "quoi": "Atelier indisponible",
                "detail": _nettoyer_sans_chemin(d.atelier_erreur) or "impossible de lire les commandes",
                "geste": None,
                "gestes": [],
                "meta": {"type": "erreur"},
            }
        )
    elif d.atelier_disponible:
        cmds = d.commandes_atelier
        at_trav = sum(1 for c in cmds if str(c.get("etat") or "") in _ETATS_COMMANDE_TRAVAILLE)
        at_att = sum(1 for c in cmds if _est_commande_attend(c))
        at_err = sum(1 for c in cmds if str(c.get("etat") or "") in _ETATS_COMMANDE_ERREUR)
        at_etat = _etat_composite(disponible=True, erreur=at_err, attend=at_att, travaille=at_trav)

        if at_err > 0:
            at_ligne = f"{at_err} {_accord(at_err, 'commande')} {_accord(at_err, 'bloquée')}"
        elif at_att > 0:
            n_spec = sum(1 for c in cmds if str(c.get("etat") or "") == "spec_proposee")
            n_plan_et = sum(1 for c in cmds if str(c.get("etat") or "") == "etude_plan_propose")
            n_rap = sum(
                1
                for c in cmds
                if str(c.get("etat") or "") == "rapport_pret" and not bool(c.get("classee", False))
            )
            n_livr = sum(1 for c in cmds if str(c.get("etat") or "") == "livree")
            n_push = sum(1 for c in cmds if str(c.get("etat") or "") == "push_en_attente")
            n_en_att = sum(1 for c in cmds if str(c.get("etat") or "") == "en_attente")
            if n_spec == at_att:
                at_ligne = f"{n_spec} {_accord(n_spec, 'spec')} à valider"
            elif n_plan_et == at_att:
                at_ligne = f"{n_plan_et} {_accord(n_plan_et, 'plan')} d'étude à valider"
            elif n_rap == at_att:
                at_ligne = f"{n_rap} {_accord(n_rap, 'rapport')} {_accord(n_rap, 'prêt')}"
            elif n_livr == at_att:
                at_ligne = f"{n_livr} {_accord(n_livr, 'livraison')} à accepter"
            elif n_push == at_att:
                at_ligne = f"{n_push} {_accord(n_push, 'envoi')} en attente"
            elif n_en_att == at_att:
                at_ligne = f"{n_en_att} {_accord(n_en_att, 'commande')} en attente"
            else:
                at_ligne = f"{at_att} {_accord(at_att, 'commande')} à décider"
        elif at_trav > 0:
            at_ligne = f"{at_trav} {_accord(at_trav, 'commande')} en cours"
        else:
            at_ligne = "Prêt : aucune commande."

        cmds_actives = [c for c in cmds if not _est_commande_finale_vue(c)]
        cmds_actives.sort(key=_rang_tri_commande)
        cmds_acceptees = [
            c
            for c in cmds
            if str(c.get("etat") or "") == "acceptee"
            or (str(c.get("etat") or "") == "rapport_pret" and bool(c.get("classee", False)))
        ]
        cmds_acceptees.sort(key=_rang_tri_commande, reverse=True)
        for cmd in cmds_actives:
            at_items.append(_item_commande(cmd))
        for cmd in cmds_acceptees[:2]:
            at_items.append(_item_commande(cmd))
    else:
        at_etat = "a-venir"
        if nb_idees_nouv > 0:
            at_ligne = f"étape 6 · {nb_idees_nouv} {_accord(nb_idees_nouv, 'idée')}"
        else:
            at_ligne = "étape 6"

    attentes_atelier = [att for att in d.attentes_massi if _attente_concerne_atelier(att)]
    for att in attentes_atelier[:6]:
        court = _attente_courte(att["quoi"])
        if not court:
            continue
        lib_att = court[0].upper() + court[1:] if court[0].islower() else court
        at_items.append(
            {
                "quoi": lib_att,
                "detail": _tronquer(att["pourquoi"], 48) if att.get("pourquoi") else "attente de Massi",
                "geste": None,
                "gestes": [],
                "meta": {"type": "attente"},
            }
        )
    for idee in d.idees[:8]:
        iid = str(idee.get("id") or "")
        valide = _est_ident_strict(iid)
        etat_idee = str(idee.get("etat") or "nouvelle")
        gestes_idee: list[dict[str, Any]] = []
        if valide:
            if at_operationnel and etat_idee != "classee":
                gestes_idee.append(
                    {
                        "libelle": "Transformer en commande",
                        "fort": False,
                        "action": "transformer_idee",
                        "payload": {
                            "idee_id": iid,
                            "texte": str(idee.get("texte") or ""),
                        },
                    }
                )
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
                "meta": {"type": "idee", "etat": etat_idee, "ident_valide": valide},
            }
        )
    at_items.extend(d.points_ouverts_stations.get("atelier", []))

    # 3. Marteau (délégations réconciliées : en cours, figées, échouées, terminées)
    ma_trav = len(d.delegations_en_cours)
    ma_fig = len(d.delegations_figees)
    ma_ech = len(d.delegations_echouees)
    ma_err = ma_fig + ma_ech
    ma_etat = _etat_composite(erreur=ma_err, travaille=ma_trav)
    if ma_fig > 0:
        ma_ligne = f"{ma_fig} {_accord(ma_fig, 'délégation')} {_accord(ma_fig, 'figée')}"
    elif ma_ech > 0:
        ma_ligne = f"{ma_ech} {_accord(ma_ech, 'délégation')} en échec"
    elif ma_trav == 1:
        ma_ligne = f"{d.delegations_en_cours[0]['agent']} au travail"
    elif ma_trav > 1:
        ma_ligne = f"{ma_trav} délégations en cours"
    elif d.delegations_terminees:
        n_term = len(d.delegations_terminees)
        ma_ligne = f"{n_term} {_accord(n_term, 'délégation')} {_accord(n_term, 'terminée')}"
    else:
        ma_ligne = "aucune délégation en cours"

    ma_items: list[dict[str, Any]] = []
    for deleg in d.delegations_figees:
        depuis = _formater_depuis(d.maintenant - deleg["dernier_dt"])
        ma_items.append(
            {
                "quoi": deleg["titre"],
                "detail": f"{deleg['agent']} · sans nouvelles depuis {depuis}",
                "geste": None,
                "gestes": [],
                "meta": {"statut": "figee", "station_cible": _station_pour_delegation(deleg)},
            }
        )
    for deleg in d.delegations_echouees[:4]:
        detail_echec = f"{deleg['agent']} · échec"
        if deleg.get("raison"):
            detail_echec += f" ({_tronquer(deleg['raison'], 40)})"
        ma_items.append(
            {
                "quoi": deleg["titre"],
                "detail": detail_echec,
                "geste": None,
                "gestes": [],
                "meta": {"statut": "echec", "station_cible": _station_pour_delegation(deleg)},
            }
        )
    for deleg in d.delegations_en_cours:
        depuis = _formater_depuis(d.maintenant - deleg["debut_dt"])
        detail = f"{deleg['agent']}, depuis {depuis}"
        if deleg.get("chantier"):
            detail = f"{deleg['agent']} · {deleg['chantier']}, depuis {depuis}"
        ma_items.append(
            {
                "quoi": deleg["titre"],
                "detail": detail,
                "geste": None,
                "gestes": [],
                "meta": {"statut": "actif", "station_cible": _station_pour_delegation(deleg)},
            }
        )
    # Les délégations terminées vont toujours dans la lentille du Marteau (et jamais dans la phrase)
    for deleg in reversed(d.delegations_terminees[-4:]):
        heure = deleg["dt"].strftime("%H:%M")
        ma_items.append(
            {
                "quoi": deleg["titre"],
                "detail": f"{deleg['agent']}, terminée à {heure}",
                "geste": None,
                "gestes": [],
                "meta": {"statut": "terminee"},
            }
        )
    ma_items.extend(d.points_ouverts_stations.get("marteau", []))

    # 4. Enclume (ordres Banc / missions dans le bac à sable)
    banc_en_cours = _filtrer(en_cours, "banc")
    banc_erreurs = _filtrer(erreurs, "banc")
    banc_termines = _filtrer(termines, "banc")
    exp_erreurs = _experiences_en_echec_24h(d, banc_erreurs)
    en_trav = len(banc_en_cours)
    en_err = len(banc_erreurs) + len(exp_erreurs)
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
    for exp in exp_erreurs[:3]:
        dt_exp = _parser_ts(exp.get("termine_le") or exp.get("cree_le"))
        heure_exp = dt_exp.strftime("%H:%M") if dt_exp else ""
        en_items.append(
            {
                "quoi": f"Mission {exp.get('cartouche') or exp.get('id')}",
                "detail": ", ".join(m for m in ("en échec", heure_exp) if m),
                "geste": None,
                "gestes": [],
                "meta": {"experience": exp.get("id"), "statut": "erreur"},
            }
        )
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
    en_items.extend(d.points_ouverts_stations.get("enclume", []))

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
    ba_items.extend(d.points_ouverts_stations.get("banc", []))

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
                    "quoi": _nettoyer_sans_chemin(ent.get("objet") or "") or "Entrée du registre",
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
                "detail": "ancrages en attente de validation",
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
                "detail": _formater_date_courte(dt_an) or _nettoyer_sans_chemin(dernier_ancrage.get("objet") or ""),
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
    ar_items.extend(d.points_ouverts_stations.get("archives", []))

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

    # 7. Arsenal (toujours a-venir en v0.2 ; reçoit les points ouverts de hub-mcp dans sa lentille)
    ars_items = list(d.points_ouverts_stations.get("arsenal", []))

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
            "ligne": _tronquer(ligne, _LIGNE_STATION_MAX),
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
            travaille=at_trav,
            attend=at_att,
            erreur=at_err,
        ),
        "marteau": _pack(
            "marteau",
            etat=ma_etat,
            ligne=ma_ligne,
            items=ma_items,
            travaille=ma_trav,
            erreur=ma_err,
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
            items=ars_items,
        ),
    }


def _construire_flux(d: _DonneesVue) -> list[list[str]]:
    """Couples réels [source, cible] dérivés uniquement de l'activité réellement en cours."""
    couples: list[list[str]] = []
    vus: set[tuple[str, str]] = set()

    def _ajouter(src: str, dst: str) -> None:
        if src == dst or (src, dst) in vus:
            return
        vus.add((src, dst))
        couples.append([src, dst])

    # Délégations réellement en cours ciblant une station connue
    for deleg in d.delegations_en_cours:
        cible = _station_pour_delegation(deleg)
        if cible is not None:
            _ajouter("marteau", cible)

    # Ordres Banc en cours -> banc -> enclume
    en_cours, _err, _term = _classer_ordres_recents(d.ordres, d.maintenant)
    for o in en_cours:
        if o.get("type") == "banc":
            _ajouter("banc", "enclume")

    # Commandes Atelier activement en cours
    for cmd in d.commandes_atelier:
        etat_c = str(cmd.get("etat") or "")
        if etat_c in {"en_fabrication", "analyse_en_cours", "etude_fabrication"}:
            _ajouter("atelier", "marteau")
        elif etat_c == "verification":
            _ajouter("marteau", "enclume")
        elif etat_c == "etude_execution":
            _ajouter("atelier", "enclume")
        elif etat_c == "integration":
            _ajouter("atelier", "archives")

    return couples


def _construire_arbitre(d: _DonneesVue) -> dict[str, Any]:
    """Phrase-instrument : segments <= 80 car., phrase <= 3 lignes (1440 px), Ensuite <= 2 éléments."""
    en_cours, erreurs, _termines = _classer_ordres_recents(d.ordres, d.maintenant)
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
        cle: str | None = None,
    ) -> None:
        nonlocal rang_insertion
        t_borne, s_borne = _segment_borne(texte, suite, limite=_SEGMENT_MAX)
        chaine = list(dict.fromkeys(lies if lies else [station]))
        if station not in chaine:
            chaine.append(station)
        ensuite_propre = _tronquer_titre_en_priorite(resume_ensuite or t_borne, 58)
        candidats.append(
            (
                _PRIORITE_ARBITRE[type_seg],
                rang_insertion,
                {
                    "cle": cle or f"{station}:{type_seg}",
                    "texte": t_borne,
                    "suite": s_borne,
                    "station": station,
                    "type": type_seg,
                    "lies": chaine,
                    "_ensuite": ensuite_propre,
                },
            )
        )
        rang_insertion += 1

    # ── 1. BLOCAGES (Règle 2 : Atelier indisponible, commandes bloquées, ordres en erreur, Enclume, délégations échouées ou figées)
    if d.atelier_disponible and d.atelier_erreur is not None:
        _ajouter_seg(
            "blocage",
            texte="L'Atelier est indisponible",
            suite=" : vérifie le paquet ou la config.",
            station="atelier",
            lies=["atelier"],
            resume_ensuite="Atelier indisponible",
            cle="atelier:blocage:indisponible",
        )

    cmds_bloquees = [
        c for c in d.commandes_atelier if str(c.get("etat") or "") in _ETATS_COMMANDE_ERREUR
    ]
    if cmds_bloquees:
        if len(cmds_bloquees) == 1:
            c0 = cmds_bloquees[0]
            nature_b = str(c0.get("nature") or "modification").strip()
            raison_b = _raison_courte_commande(c0)
            if nature_b == "analyse":
                titre_b = _tronquer(_titre_commande(c0), 22)
                texte_b = f"L'analyse « {titre_b} » est bloquée"
            elif nature_b == "etude":
                titre_b = _tronquer(_titre_commande(c0), 24)
                texte_b = f"L'étude « {titre_b} » est bloquée"
            else:
                titre_b = _tronquer(_titre_commande(c0), 26)
                texte_b = f"« {titre_b} » est bloquée"
            _ajouter_seg(
                "blocage",
                texte=texte_b,
                suite=_avec_point(f" : {raison_b}"),
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"« {titre_b} » bloquée : {raison_b}",
                cle="atelier:blocage",
            )
        else:
            n_b = len(cmds_bloquees)
            _ajouter_seg(
                "blocage",
                texte=f"{_nombre_fr(n_b, feminin=True)} commandes sont bloquées",
                suite=" dans l'Atelier : vérifie ou réessaie.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{n_b} commandes bloquées dans l'Atelier",
                cle="atelier:blocage",
            )

    banc_err = [o for o in erreurs if o.get("type") == "banc"]
    exp_err = _experiences_en_echec_24h(d, banc_err)
    nb_enclume_err = len(banc_err) + len(exp_err)
    if nb_enclume_err == 1:
        if banc_err:
            objet = _tronquer(_nom_objet_ordre(banc_err[0]), 24)
        else:
            objet = _tronquer(str(exp_err[0].get("cartouche") or "Enclume"), 24)
        _ajouter_seg(
            "blocage",
            texte=f"La mission {objet} a échoué",
            suite=" dans l'Enclume : regarde la sortie.",
            station="enclume",
            lies=["banc", "enclume"],
            resume_ensuite=f"mission {objet} en échec dans l'Enclume",
        )
    elif nb_enclume_err > 1:
        _ajouter_seg(
            "blocage",
            texte=f"{_nombre_fr(nb_enclume_err, feminin=True)} missions ont échoué",
            suite=" dans l'Enclume : regarde les sorties.",
            station="enclume",
            lies=["banc", "enclume"],
            resume_ensuite=f"{nb_enclume_err} missions en échec dans l'Enclume",
        )

    veille_err = [o for o in erreurs if o.get("type") == "veille"]
    if veille_err:
        _ajouter_seg(
            "blocage",
            texte="L'ordre « Lancer la veille » a échoué",
            suite=" : relance ou regarde l'erreur.",
            station="longue-vue",
            lies=["longue-vue"],
            resume_ensuite="l'ordre « Lancer la veille » a échoué",
        )

    ancrer_err = [o for o in erreurs if o.get("type") == "ancrer"]
    if ancrer_err:
        _ajouter_seg(
            "blocage",
            texte="L'ordre « Ancrer le registre » a échoué",
            suite=" : relance ou regarde l'erreur.",
            station="archives",
            lies=["archives"],
            resume_ensuite="l'ordre « Ancrer le registre » a échoué",
        )

    autres_err = [o for o in erreurs if o.get("type") not in {"banc", "veille", "ancrer"}]
    if autres_err:
        lib = _tronquer(_libelle_ordre_humain(autres_err[0]), 24)
        _ajouter_seg(
            "blocage",
            texte=f"L'ordre « {lib} » a échoué",
            suite=" : relance ou regarde l'erreur.",
            station="enclume",
            lies=["enclume"],
            resume_ensuite=f"l'ordre « {lib} » a échoué",
            cle="enclume:blocage:ordre",
        )

    if d.delegations_echouees:
        if len(d.delegations_echouees) == 1:
            dl_ec = d.delegations_echouees[0]
            titre_ec = _tronquer(dl_ec["titre"], 24)
            cible_ec = _station_pour_delegation(dl_ec)
            lies_ec = ["marteau", cible_ec] if cible_ec else ["marteau"]
            _ajouter_seg(
                "blocage",
                texte=f"« {titre_ec} » a échoué",
                suite=" dans le Marteau : regarde le rapport.",
                station="marteau",
                lies=lies_ec,
                resume_ensuite=f"délégation « {titre_ec} » en échec",
                cle="marteau:blocage:echouees",
            )
        else:
            n_ec = len(d.delegations_echouees)
            _ajouter_seg(
                "blocage",
                texte=f"{_nombre_fr(n_ec, feminin=True)} délégations ont échoué",
                suite=" dans le Marteau : regarde les rapports.",
                station="marteau",
                lies=["marteau"],
                resume_ensuite=f"{n_ec} délégations en échec dans le Marteau",
                cle="marteau:blocage:echouees",
            )

    if d.delegations_figees:
        if len(d.delegations_figees) == 1:
            dl_f = d.delegations_figees[0]
            depuis = _formater_depuis(d.maintenant - dl_f["dernier_dt"])
            titre_f = _tronquer(dl_f["titre"], 22)
            cible_f = _station_pour_delegation(dl_f)
            lies_f = ["marteau", cible_f] if cible_f else ["marteau"]
            _ajouter_seg(
                "blocage",
                texte=f"« {titre_f} » est figée",
                suite=f" : sans nouvelles depuis {depuis}.",
                station="marteau",
                lies=lies_f,
                resume_ensuite=f"« {titre_f} » figée depuis {depuis}",
                cle="marteau:blocage:figees",
            )
        else:
            n_f = len(d.delegations_figees)
            _ajouter_seg(
                "blocage",
                texte=f"{_nombre_fr(n_f, feminin=True)} délégations sont figées",
                suite=" dans le Marteau : vérifie ou relance.",
                station="marteau",
                lies=["marteau"],
                resume_ensuite=f"{n_f} délégations figées dans le Marteau",
                cle="marteau:blocage:figees",
            )

    # ── 2. DÉCISIONS POUR MASSI (Règle 3 : Atelier, Banc, Archives, attentes.md ; jamais délégations terminées)
    cmds_livrees = [c for c in d.commandes_atelier if str(c.get("etat") or "") == "livree"]
    cmds_spec = [c for c in d.commandes_atelier if str(c.get("etat") or "") == "spec_proposee"]
    cmds_plan_etude = [
        c for c in d.commandes_atelier if str(c.get("etat") or "") == "etude_plan_propose"
    ]
    cmds_rapports = [
        c
        for c in d.commandes_atelier
        if str(c.get("etat") or "") == "rapport_pret" and not bool(c.get("classee", False))
    ]
    cmds_en_attente = [c for c in d.commandes_atelier if str(c.get("etat") or "") == "en_attente"]
    cmds_push = [c for c in d.commandes_atelier if str(c.get("etat") or "") == "push_en_attente"]

    if cmds_livrees:
        if len(cmds_livrees) == 1:
            titre_l = _tronquer(_titre_commande(cmds_livrees[0]), 30)
            _ajouter_seg(
                "decision",
                texte=f"« {titre_l} » est livrée",
                suite=" : regarde et accepte.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"« {titre_l} » livrée à accepter",
                cle="atelier:decision:livree",
            )
        else:
            n_l = len(cmds_livrees)
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n_l, feminin=True)} commandes sont livrées",
                suite=" : regarde et accepte.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{n_l} commandes livrées à accepter",
                cle="atelier:decision:livree",
            )

    if cmds_spec:
        if len(cmds_spec) == 1:
            titre_s = _tronquer(_titre_commande(cmds_spec[0]), 32)
            _ajouter_seg(
                "decision",
                texte=f"La spec de « {titre_s} »",
                suite=" attend ta validation.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"spec de « {titre_s} » à valider",
                cle="atelier:decision:spec",
            )
        else:
            n_s = len(cmds_spec)
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n_s, feminin=True)} specs",
                suite=" attendent ta validation.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{n_s} specs à valider dans l'Atelier",
                cle="atelier:decision:spec",
            )

    if cmds_plan_etude:
        if len(cmds_plan_etude) == 1:
            titre_pe = _tronquer(_titre_commande(cmds_plan_etude[0]), 28)
            _ajouter_seg(
                "decision",
                texte=f"Le plan de l'étude « {titre_pe} »",
                suite=" attend ta validation.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"plan de l'étude « {titre_pe} » à valider",
                cle="atelier:decision:plan_etude",
            )
        else:
            n_pe = len(cmds_plan_etude)
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n_pe, feminin=False)} plans d'étude",
                suite=" attendent ta validation dans l'Atelier.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{n_pe} plans d'étude à valider dans l'Atelier",
                cle="atelier:decision:plan_etude",
            )

    if cmds_rapports:
        if len(cmds_rapports) == 1:
            c_rap = cmds_rapports[0]
            nat_rap = str(c_rap.get("nature") or "modification").strip()
            titre_r = _tronquer(_titre_commande(c_rap), 32)
            if nat_rap == "analyse":
                prefixe_r = "Le rapport de l'analyse "
            elif nat_rap == "etude":
                prefixe_r = "Le rapport de l'étude "
            else:
                prefixe_r = "Le rapport de "
            _ajouter_seg(
                "decision",
                texte=f"{prefixe_r}« {titre_r} »",
                suite=" est prêt.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"rapport « {titre_r} » prêt dans l'Atelier",
                cle="atelier:decision:rapport",
            )
        else:
            n_r = len(cmds_rapports)
            natures_r = {str(c.get("nature") or "modification").strip() for c in cmds_rapports}
            if natures_r == {"analyse"}:
                lib_r = "rapports d'analyse"
            elif natures_r == {"etude"}:
                lib_r = "rapports d'étude"
            else:
                lib_r = "rapports"
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n_r, feminin=False)} {lib_r}",
                suite=" sont prêts dans l'Atelier.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{n_r} {lib_r} prêts dans l'Atelier",
                cle="atelier:decision:rapport",
            )

    if cmds_en_attente:
        if len(cmds_en_attente) == 1:
            titre_ea = _tronquer(_titre_commande(cmds_en_attente[0]), 26)
            _ajouter_seg(
                "decision",
                texte=f"« {titre_ea} » attend dans l'Atelier",
                suite=" : relance la fabrication.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"« {titre_ea} » attend dans l'Atelier",
                cle="atelier:decision:en_attente",
            )
        else:
            n_ea = len(cmds_en_attente)
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n_ea, feminin=True)} commandes attendent dans l'Atelier",
                suite=" : relance la fabrication.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{n_ea} commandes attendent dans l'Atelier",
                cle="atelier:decision:en_attente",
            )

    if cmds_push:
        if len(cmds_push) == 1:
            titre_p = _tronquer(_titre_commande(cmds_push[0]), 28)
            _ajouter_seg(
                "decision",
                texte=f"L'envoi de « {titre_p} »",
                suite=" attend un nouvel essai.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"envoi de « {titre_p} » en attente",
                cle="atelier:decision:push",
            )
        else:
            n_p = len(cmds_push)
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n_p, feminin=False)} envois",
                suite=" attendent un nouvel essai dans l'Atelier.",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{n_p} envois en attente dans l'Atelier",
                cle="atelier:decision:push",
            )

    cartes_a_decider = [c for c in d.cartes if c.etat == "a_decider"]
    cartes_a_classer = [c for c in d.cartes if c.etat in {"obsolete", "deja_champion"}]
    arch = d.archives

    if cartes_a_decider:
        if len(cartes_a_decider) == 1:
            c0 = cartes_a_decider[0]
            nom_obj = _tronquer(_nom_objet_carte(c0), 30)
            _ajouter_seg(
                "decision",
                texte=f"La promotion de {nom_obj}",
                suite=" attend ta signature.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"promotion de {nom_obj} à signer",
            )
        else:
            n = len(cartes_a_decider)
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n, feminin=True)} promotions",
                suite=" attendent ta signature.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"{n} promotions attendent ta signature",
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
                    suite=" attend d'être enregistré.",
                    station="archives",
                    lies=["archives"],
                    resume_ensuite="1 ancrage à enregistrer",
                )
            else:
                _ajouter_seg(
                    "decision",
                    texte=f"{_nombre_fr(nb_ancr_nc, feminin=False)} ancrages",
                    suite=" attendent d'être enregistrés.",
                    station="archives",
                    lies=["archives"],
                    resume_ensuite=f"{nb_ancr_nc} ancrages à enregistrer",
                )
        elif total_enr == 1:
            _ajouter_seg(
                "decision",
                texte="Une décision",
                suite=" attend d'être enregistrée.",
                station="archives",
                lies=["archives"],
                resume_ensuite="1 décision à enregistrer",
            )
        else:
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(total_enr, feminin=True)} décisions",
                suite=" attendent d'être enregistrées.",
                station="archives",
                lies=["archives"],
                resume_ensuite=f"{total_enr} décisions à enregistrer",
            )
    elif arch.get("envoi_en_attente") and not arch.get("problemes"):
        _ajouter_seg(
            "decision",
            texte="Les Archives",
            suite=" attendent d'être envoyées.",
            station="archives",
            lies=["archives"],
            resume_ensuite="envoi des Archives en attente",
        )

    if d.attentes_massi:
        if len(d.attentes_massi) == 1:
            court = _attente_courte(d.attentes_massi[0]["quoi"])
            _ajouter_seg(
                "decision",
                texte=f"Une attente : {court}",
                suite=".",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"1 attente : {court}",
            )
        else:
            n_att = len(d.attentes_massi)
            court = _attente_courte(d.attentes_massi[0]["quoi"])
            n_autres = n_att - 1
            _ajouter_seg(
                "decision",
                texte=f"À faire : {court}",
                suite=f" (et {n_autres} {_accord(n_autres, 'autre')}).",
                station="atelier",
                lies=["atelier"],
                resume_ensuite=f"{n_att} attentes pour toi",
            )

    if cartes_a_classer and not cartes_a_decider:
        n_cl = len(cartes_a_classer)
        if n_cl == 1:
            c0 = cartes_a_classer[0]
            _ajouter_seg(
                "decision",
                texte=f"Une carte {_tronquer(c0.cartouche, 26)}",
                suite=" attend d'être classée.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"1 carte {c0.cartouche} à classer",
            )
        else:
            _ajouter_seg(
                "decision",
                texte=f"{_nombre_fr(n_cl, feminin=True)} cartes",
                suite=" attendent d'être classées.",
                station="banc",
                lies=["banc"],
                resume_ensuite=f"{n_cl} cartes à classer dans le Banc",
            )

    a_blocage_ou_decision = bool(candidats)

    # ── 3. TRAVAIL EN COURS (priorité basse) ─────────────────────────────────
    travail_candidats_resume: list[str] = []
    cmds_travail = [
        c for c in d.commandes_atelier if str(c.get("etat") or "") in _ETATS_COMMANDE_TRAVAILLE
    ]
    if cmds_travail:
        if len(cmds_travail) == 1:
            ct = cmds_travail[0]
            titre_ct = _tronquer(_titre_commande(ct), 26)
            etat_ct = str(ct.get("etat") or "")
            nature_ct = str(ct.get("nature") or "modification").strip()
            phase_ct = _PHASE_TRAVAIL_COMMANDE.get(etat_ct, "est en cours")
            lies_ct = ["atelier"]
            if etat_ct in {"en_fabrication", "analyse_en_cours", "etude_fabrication"}:
                lies_ct.append("marteau")
            elif etat_ct in {"verification", "etude_execution"}:
                lies_ct.append("enclume")
            if nature_ct == "analyse":
                texte_ct = (
                    f"Le rapport de l'analyse « {titre_ct} »"
                    if etat_ct == "rapport_en_cours"
                    else f"L'analyse « {titre_ct} »"
                )
                suite_ct = " est en cours." if etat_ct == "rapport_en_cours" else " tourne dans l'Atelier."
            elif nature_ct == "etude":
                if etat_ct == "etude_plan_en_cours":
                    texte_ct = f"Le plan de l'étude « {titre_ct} »"
                    suite_ct = " est en préparation."
                elif etat_ct == "rapport_en_cours":
                    texte_ct = f"Le rapport de l'étude « {titre_ct} »"
                    suite_ct = " est en cours."
                else:
                    texte_ct = f"L'étude « {titre_ct} »"
                    suite_ct = f" {phase_ct}."
            else:
                texte_ct = f"« {titre_ct} » {phase_ct}"
                suite_ct = " dans l'Atelier."
            resume_ct = f"« {titre_ct} » {phase_ct}"
            travail_candidats_resume.append(resume_ct)
            if a_blocage_ou_decision:
                _ajouter_seg(
                    "travail",
                    texte=texte_ct,
                    suite=suite_ct,
                    station="atelier",
                    lies=lies_ct,
                    resume_ensuite=resume_ct,
                    cle="atelier:travail",
                )
        else:
            n_ct = len(cmds_travail)
            resume_ct = f"{n_ct} commandes en cours dans l'Atelier"
            travail_candidats_resume.append(resume_ct)
            if a_blocage_ou_decision:
                _ajouter_seg(
                    "travail",
                    texte=f"{_nombre_fr(n_ct, feminin=True)} commandes",
                    suite=" tournent dans l'Atelier.",
                    station="atelier",
                    lies=["atelier"],
                    resume_ensuite=resume_ct,
                    cle="atelier:travail",
                )

    if d.delegations_en_cours:
        if len(d.delegations_en_cours) == 1:
            dl = d.delegations_en_cours[0]
            depuis = _formater_depuis(d.maintenant - dl["debut_dt"])
            verbe = _verbe_delegation(dl)
            titre_tr = _tronquer(dl["titre"], 30)
            cible = _station_pour_delegation(dl)
            lies_tr = ["marteau", cible] if cible else ["marteau"]
            resume_dl = f"{dl['agent']} {verbe} « {titre_tr} » depuis {depuis}"
            travail_candidats_resume.append(resume_dl)
            if a_blocage_ou_decision:
                _ajouter_seg(
                    "travail",
                    texte=f"{dl['agent']} {verbe} « {titre_tr} »",
                    suite=f" depuis {depuis}.",
                    station="marteau",
                    lies=lies_tr,
                    resume_ensuite=resume_dl,
                )
        else:
            n_dl = len(d.delegations_en_cours)
            lies_tous = ["marteau"] + [
                c for dl in d.delegations_en_cours if (c := _station_pour_delegation(dl))
            ]
            resume_dl = f"{n_dl} délégations en cours dans le Marteau"
            travail_candidats_resume.append(resume_dl)
            if a_blocage_ou_decision:
                _ajouter_seg(
                    "travail",
                    texte=f"{_nombre_fr(n_dl, feminin=True)} délégations",
                    suite=" tournent dans le Marteau.",
                    station="marteau",
                    lies=lies_tous,
                    resume_ensuite=resume_dl,
                )

    banc_run = [o for o in en_cours if o.get("type") == "banc"]
    if banc_run:
        objet = _tronquer(_nom_objet_ordre(banc_run[0]), 26)
        travail_candidats_resume.append(f"expérience {objet} dans l'Enclume")
        if a_blocage_ou_decision:
            _ajouter_seg(
                "travail",
                texte=f"L'expérience {objet}",
                suite=" tourne dans l'Enclume.",
                station="enclume",
                lies=["banc", "enclume"],
                resume_ensuite=f"expérience {objet} dans l'Enclume",
            )

    veille_run = [o for o in en_cours if o.get("type") == "veille"]
    if veille_run:
        travail_candidats_resume.append("collecte de la veille en cours")
        if a_blocage_ou_decision:
            _ajouter_seg(
                "travail",
                texte="La veille",
                suite=" collecte dans la Longue-vue.",
                station="longue-vue",
                lies=["longue-vue"],
                resume_ensuite="collecte de la veille en cours",
            )

    ancrer_run = [o for o in en_cours if o.get("type") == "ancrer"]
    if ancrer_run:
        travail_candidats_resume.append("ancrage du registre en cours")
        if a_blocage_ou_decision:
            _ajouter_seg(
                "travail",
                texte="L'ancrage du registre",
                suite=" tourne dans les Archives.",
                station="archives",
                lies=["archives"],
                resume_ensuite="ancrage du registre en cours",
            )

    # Tri par priorité stricte puis ordre d'ajout
    candidats.sort(key=lambda item: (item[0], item[1]))

    nb_trouvailles, _articles = _normaliser_veille(d.avancement.get("veille"))
    veille_deja_citee = False
    debordement_ensuite: list[str] = []

    if not a_blocage_ou_decision:
        # Jour calme : « Rien ne t'attend. … » (Règle 5)
        if cmds_travail:
            n_ct = len(cmds_travail)
            if n_ct == 1 and str(cmds_travail[0].get("nature") or "") == "analyse":
                suite_calme_at = " L'Atelier mène une analyse en cours."
            elif n_ct == 1 and str(cmds_travail[0].get("nature") or "") == "etude":
                suite_calme_at = " L'Atelier mène une étude en cours."
            else:
                suite_calme_at = f" L'Atelier travaille : {n_ct} {_accord(n_ct, 'commande')} en cours."
            t_calme, s_calme = _segment_borne(
                "Rien ne t'attend.",
                suite_calme_at,
            )
            segments = [
                {
                    "cle": "atelier:information",
                    "texte": t_calme,
                    "suite": s_calme,
                    "station": "atelier",
                    "type": "information",
                    "lies": ["atelier"],
                }
            ]
            debordement_ensuite.extend(travail_candidats_resume[:1])
        elif d.delegations_en_cours:
            n_dl = len(d.delegations_en_cours)
            t_calme, s_calme = _segment_borne(
                "Rien ne t'attend.",
                f" La Forge tourne : {n_dl} {_accord(n_dl, 'délégation')} en cours.",
            )
            lies_calme = ["marteau"] + [
                c for dl in d.delegations_en_cours if (c := _station_pour_delegation(dl))
            ]
            segments = [
                {
                    "cle": "marteau:information",
                    "texte": t_calme,
                    "suite": s_calme,
                    "station": "marteau",
                    "type": "information",
                    "lies": list(dict.fromkeys(lies_calme)),
                }
            ]
            debordement_ensuite.extend(travail_candidats_resume[:1])
        elif en_cours:
            n_o = len(en_cours)
            o0 = en_cours[0]
            st0 = (
                "enclume"
                if o0.get("type") == "banc"
                else ("longue-vue" if o0.get("type") == "veille" else "archives")
            )
            t_calme, s_calme = _segment_borne(
                "Rien ne t'attend.",
                f" La Forge tourne : {n_o} {_accord(n_o, 'ordre')} en cours.",
            )
            segments = [
                {
                    "cle": f"{st0}:information",
                    "texte": t_calme,
                    "suite": s_calme,
                    "station": st0,
                    "type": "information",
                    "lies": [st0],
                }
            ]
            debordement_ensuite.extend(travail_candidats_resume[:1])
        elif nb_trouvailles and nb_trouvailles > 0:
            veille_deja_citee = True
            trouv_txt = (
                "Une trouvaille prête"
                if nb_trouvailles == 1
                else f"{_nombre_fr(nb_trouvailles, feminin=True)} trouvailles prêtes"
            )
            t_calme, s_calme = _segment_borne(
                "Rien ne t'attend.",
                f" {trouv_txt} dans la Longue-vue.",
            )
            segments = [
                {
                    "cle": "longue-vue:information",
                    "texte": t_calme,
                    "suite": s_calme,
                    "station": "longue-vue",
                    "type": "information",
                    "lies": ["longue-vue"],
                }
            ]
        else:
            t_calme, s_calme = _segment_borne(
                "Rien ne t'attend.",
                " La Forge est au calme, les Archives sont à jour.",
            )
            segments = [
                {
                    "cle": "archives:information",
                    "texte": t_calme,
                    "suite": s_calme,
                    "station": "archives",
                    "type": "information",
                    "lies": ["archives"],
                }
            ]
    else:
        # Sélection des segments en garantissant <= 3 segments ET phrase entière <= 3 lignes à 1440 px
        segments = []
        longueur_totale = 0
        for _prio, _rang, seg_brut in candidats:
            seg_len = len(seg_brut["texte"]) + len(seg_brut["suite"])
            espace = 1 if segments else 0
            if len(segments) < _SEGMENTS_MAX and (
                not segments or (longueur_totale + espace + seg_len) <= _PHRASE_MAX
            ):
                segments.append({k: v for k, v in seg_brut.items() if not k.startswith("_")})
                longueur_totale += espace + seg_len
            else:
                debordement_ensuite.append(str(seg_brut["_ensuite"]))

    # Construction de la phrase « Ensuite : … » (Règle 1 : strictement <= 2 éléments)
    morceaux_ensuite: list[str] = []
    for item_e in debordement_ensuite:
        if len(morceaux_ensuite) >= _ENSUITE_MAX:
            break
        propre_e = _tronquer_titre_en_priorite(item_e, 58)
        if propre_e and propre_e not in morceaux_ensuite:
            morceaux_ensuite.append(propre_e)

    if len(morceaux_ensuite) < _ENSUITE_MAX:
        nb_idees_nouv = sum(1 for i in d.idees if i.get("etat") == "nouvelle")
        if nb_idees_nouv == 1:
            morceaux_ensuite.append("1 idée à transformer en commande")
        elif nb_idees_nouv > 1:
            morceaux_ensuite.append(f"{nb_idees_nouv} idées à transformer en commandes")

    if len(morceaux_ensuite) < _ENSUITE_MAX and nb_trouvailles and nb_trouvailles > 0 and not veille_deja_citee:
        morceaux_ensuite.append(
            f"{nb_trouvailles} {_accord(nb_trouvailles, 'trouvaille')} dans la Longue-vue"
        )

    morceaux_ensuite = morceaux_ensuite[:_ENSUITE_MAX]
    if morceaux_ensuite:
        ensuite = "Ensuite : " + _avec_point(", ".join(morceaux_ensuite))
    else:
        ensuite = "Ensuite : ⌘K pour lancer un ordre ou noter une idée."

    return {
        "segments": segments,
        "ensuite": ensuite,
    }


def _formater_cran_delegation(dl: dict[str, Any]) -> str:
    """Formate le libellé d'un cran de délégation du rail (<= 34 car., titres réels)."""
    titre = dl["titre"]
    mode = str(dl.get("mode") or "").strip().casefold()
    if dl.get("ok") is False:
        suffixe = " : échec"
    elif mode == "relecture" or titre.casefold().startswith("relecture"):
        suffixe = " : relu"
    else:
        suffixe = " : livré"
    return _tronquer(titre, _RAIL_QUOI_MAX - len(suffixe)) + suffixe


def _construire_rail(d: _DonneesVue) -> list[dict[str, Any]]:
    """Événements des dernières 24 h + « maintenant » + engagements futurs (≤ 10 crans, ≤ 4 délégations)."""
    fenetre_debut = d.maintenant - timedelta(hours=24)
    fenetre_fin = d.maintenant + timedelta(minutes=5)
    evenements_hors_deleg: list[dict[str, Any]] = []

    # 1. Entrées du registre des Archives des dernières 24 h
    timestamps_ancrages: list[datetime] = []
    for ent in d.entrees_registre:
        dt = _parser_ts(ent.get("ts"))
        if dt is None or dt < fenetre_debut or dt > fenetre_fin:
            continue
        type_e = str(ent.get("type") or "")
        objet = _nettoyer_sans_chemin(ent.get("objet") or "")
        eid = str(ent.get("id") or "")
        if type_e == "ancrage":
            timestamps_ancrages.append(dt)
            evenements_hors_deleg.append(
                {
                    "cle": f"rail:registre:{eid or dt.isoformat(timespec='seconds')}",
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
            quoi = f"Promotion {cartouche}" if cartouche else (objet or "Promotion enregistrée")
            evenements_hors_deleg.append(
                {
                    "cle": f"rail:registre:{eid or dt.isoformat(timespec='seconds')}",
                    "quand": _formater_quand_rail(dt, d.maintenant),
                    "quoi": _tronquer(quoi, _RAIL_QUOI_MAX),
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
            evenements_hors_deleg.append(
                {
                    "cle": f"rail:registre:{eid or dt.isoformat(timespec='seconds')}",
                    "quand": _formater_quand_rail(dt, d.maintenant),
                    "quoi": _tronquer(quoi, _RAIL_QUOI_MAX),
                    "classe": "erreur" if est_echec else "passe",
                    "station": "banc" if est_echec else "archives",
                    "ts": dt.isoformat(timespec="seconds"),
                }
            )
        else:
            evenements_hors_deleg.append(
                {
                    "cle": f"rail:registre:{eid or dt.isoformat(timespec='seconds')}",
                    "quand": _formater_quand_rail(dt, d.maintenant),
                    "quoi": _tronquer(objet or f"Registre : {type_e}", _RAIL_QUOI_MAX),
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
        oid = str(o.get("id") or "")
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
                quoi = f"Ordre Banc : {nettoyer_markdown(o['verdict'])}"
            else:
                quoi = f"Ordre Banc : {cart}"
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

        evenements_hors_deleg.append(
            {
                "cle": f"rail:ordre:{oid or dt.isoformat(timespec='seconds')}",
                "quand": _formater_quand_rail(dt, d.maintenant),
                "quoi": _tronquer(quoi, _RAIL_QUOI_MAX),
                "classe": "erreur" if est_err else "passe",
                "station": station,
                "ts": dt.isoformat(timespec="seconds"),
            }
        )

    # 3. Délégations terminées ou échouées des dernières 24 h (au plus 4, les plus récentes)
    toutes_deleg_rail = sorted(
        [*d.delegations_terminees, *d.delegations_echouees],
        key=lambda dl: dl["dt"],
    )
    deleg_crans: list[dict[str, Any]] = []
    for dl in toutes_deleg_rail:
        dt = dl["dt"]
        nom_dl = str(dl.get("nom") or dt.isoformat(timespec="seconds"))
        deleg_crans.append(
            {
                "cle": f"rail:delegation:{nom_dl}",
                "quand": _formater_quand_rail(dt, d.maintenant),
                "quoi": _formater_cran_delegation(dl),
                "classe": "erreur" if dl.get("ok") is False else "passe",
                "station": "marteau",
                "ts": dt.isoformat(timespec="seconds"),
            }
        )
    deleg_crans = deleg_crans[-_RAIL_DELEGATIONS_MAX:]

    # Tri chronologique croissant + dédoublonnage doux (quand, quoi)
    evenements_passes = sorted(
        [*evenements_hors_deleg, *deleg_crans],
        key=lambda ev: ev["ts"],
    )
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
    cmds_travail_rail = [
        c for c in d.commandes_atelier if str(c.get("etat") or "") in _ETATS_COMMANDE_TRAVAILLE
    ]
    if d.delegations_en_cours:
        dl0 = d.delegations_en_cours[0]
        quoi_now = _tronquer(f"{dl0['agent']} : {dl0['titre']}", _RAIL_QUOI_MAX)
        station_now: str | None = "marteau"
    elif cmds_travail_rail:
        ct0 = cmds_travail_rail[0]
        titre_ct0 = _titre_commande(ct0)
        quoi_now = _tronquer(f"Atelier : {titre_ct0}", _RAIL_QUOI_MAX)
        station_now = "atelier"
    elif en_cours:
        o0 = en_cours[0]
        quoi_now = _tronquer(f"En cours : {_libelle_ordre_humain(o0)}", _RAIL_QUOI_MAX)
        station_now = (
            "enclume"
            if o0.get("type") == "banc"
            else ("longue-vue" if o0.get("type") == "veille" else "archives")
        )
    else:
        quoi_now = "Maintenant"
        station_now = None

    point_maintenant = {
        "cle": "rail:maintenant",
        "quand": d.maintenant.strftime("%H:%M"),
        "quoi": _tronquer(quoi_now, _RAIL_QUOI_MAX),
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


def vue(
    cfg: Config,
    *,
    maintenant: datetime | None = None,
    enregistrer_lien: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Agrège en une passe la vue complète du Trône v0.2 (stations, flux, arbitre, rail)."""
    d = _collecter_donnees(cfg, maintenant, enregistrer_lien=enregistrer_lien)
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
        "atelier_disponible": d.atelier_disponible and d.atelier_erreur is None,
        "assistant_disponible": _assistant_moteur.assistant_disponible(cfg),
        "depots_atelier": [] if d.atelier_erreur is not None else d.depots_atelier,
        "approbations_ids": [c.id for c in d.cartes],
        "options_ordres": d.options_ordres,
        "feuille_de_route": _construire_feuille_de_route(d.avancement),
        "avertissements": d.avertissements,
    }


class _ModuleVue(type(sys)):
    """Permet d'appeler `trone.noyau.vue(cfg)` même si le sous-module porte le même nom."""

    def __call__(
        self,
        cfg: Config,
        *,
        maintenant: datetime | None = None,
        enregistrer_lien: Callable[[str], str | None] | None = None,
    ) -> dict[str, Any]:
        return vue(cfg, maintenant=maintenant, enregistrer_lien=enregistrer_lien)


sys.modules[__name__].__class__ = _ModuleVue
