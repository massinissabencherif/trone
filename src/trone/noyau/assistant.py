"""Assistant du Trône v0 (sans IA) : boîte à idées append-only et brief calculé."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
from datetime import datetime
from typing import Any

from ._outils import FUSEAU_PARIS, ecrire_json_atomique, maintenant_iso
from .approbations import file_approbation
from .avancement import avancement
from .config import Config
from .erreurs import ErreurTrone
from .ordres import ordres

ETATS_IDEE: tuple[str, ...] = ("nouvelle", "retenue", "classee")
TEXTE_IDEE_MAX = 2000


def _append_ligne_idee(cfg: Config, ligne: dict[str, Any]) -> None:
    cfg.idees_chemin.parent.mkdir(parents=True, exist_ok=True)
    with cfg.idees_chemin.open("a", encoding="utf-8") as flux:
        fcntl.flock(flux.fileno(), fcntl.LOCK_EX)
        try:
            flux.write(json.dumps(ligne, ensure_ascii=False) + "\n")
            flux.flush()
            os.fsync(flux.fileno())
        finally:
            fcntl.flock(flux.fileno(), fcntl.LOCK_UN)


def _charger_idees_courantes(cfg: Config) -> dict[str, dict[str, Any]]:
    """Reconstruit l'état courant de chaque idée depuis le journal JSONL append-only."""
    if not cfg.idees_chemin.is_file():
        return {}
    par_id: dict[str, dict[str, Any]] = {}
    with cfg.idees_chemin.open("r", encoding="utf-8") as flux:
        for brute in flux:
            texte = brute.strip()
            if not texte:
                continue
            try:
                item = json.loads(texte)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict) or not item.get("id"):
                continue
            iid = str(item["id"])
            if iid not in par_id:
                par_id[iid] = {
                    "id": iid,
                    "ts": str(item.get("ts") or ""),
                    "cree_le": str(item.get("ts") or ""),
                    "modifie_le": str(item.get("ts") or ""),
                    "texte": str(item.get("texte") or ""),
                    "etat": str(item.get("etat") or "nouvelle"),
                }
            else:
                # Garde le texte original et met à jour l'état courant + modifie_le
                if item.get("texte"):
                    par_id[iid]["texte"] = str(item["texte"])
                if item.get("etat"):
                    par_id[iid]["etat"] = str(item["etat"])
                if item.get("ts"):
                    par_id[iid]["modifie_le"] = str(item["ts"])
    return par_id


def noter_idee(cfg: Config, texte: str) -> dict[str, Any]:
    """Ajoute une nouvelle idée à ~/.labo-ia/trone/idees.jsonl (append-only)."""
    if not isinstance(texte, str):
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le texte de l'idée doit être une chaîne.")
    propre = texte.strip()
    if not propre:
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le texte de l'idée ne peut pas être vide.")
    if len(propre) > TEXTE_IDEE_MAX:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"Le texte de l'idée dépasse {TEXTE_IDEE_MAX} caractères ({len(propre)}).",
        )
    ts = maintenant_iso()
    iid = f"idee-{datetime.now(FUSEAU_PARIS).strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    entree = {"id": iid, "ts": ts, "texte": propre, "etat": "nouvelle"}
    _append_ligne_idee(cfg, entree)
    return {**entree, "cree_le": ts, "modifie_le": ts}


def idees(cfg: Config, *, etat: str | None = None) -> list[dict[str, Any]]:
    """Retourne les idées avec leur état courant (jamais supprimées), plus récentes d'abord."""
    if etat is not None and etat not in ETATS_IDEE:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"État d'idée invalide : {etat!r} (attendu parmi {', '.join(ETATS_IDEE)})",
        )
    toutes = list(_charger_idees_courantes(cfg).values())
    if etat is not None:
        toutes = [item for item in toutes if item["etat"] == etat]
    toutes.sort(key=lambda i: (i["cree_le"], i["id"]), reverse=True)
    return toutes


def changer_idee(cfg: Config, ident: str, etat: str) -> dict[str, Any]:
    """Ajoute une nouvelle ligne dans idees.jsonl pour changer l'état d'une idée."""
    if not isinstance(etat, str) or etat not in ETATS_IDEE:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"État d'idée invalide : {etat!r} (attendu parmi {', '.join(ETATS_IDEE)})",
        )
    existantes = _charger_idees_courantes(cfg)
    if ident not in existantes:
        raise ErreurTrone("IDEE_INTROUVABLE", f"Idée introuvable : {ident}")
    actuelle = existantes[ident]
    ts = maintenant_iso()
    ligne = {
        "id": ident,
        "ts": ts,
        "texte": actuelle["texte"],
        "etat": etat,
    }
    _append_ligne_idee(cfg, ligne)
    return {
        **actuelle,
        "etat": etat,
        "modifie_le": ts,
    }


def _lire_derniere_visite(cfg: Config) -> str | None:
    if not cfg.etat_chemin.is_file():
        return None
    try:
        donnees = json.loads(cfg.etat_chemin.read_text(encoding="utf-8"))
        val = donnees.get("derniere_visite") if isinstance(donnees, dict) else None
        return str(val) if isinstance(val, str) and val else None
    except (OSError, json.JSONDecodeError):
        return None


def _ecrire_derniere_visite(cfg: Config, horodatage: str) -> None:
    donnees: dict[str, Any] = {}
    if cfg.etat_chemin.is_file():
        try:
            existant = json.loads(cfg.etat_chemin.read_text(encoding="utf-8"))
            if isinstance(existant, dict):
                donnees = existant
        except (OSError, json.JSONDecodeError):
            pass
    donnees["derniere_visite"] = horodatage
    ecrire_json_atomique(cfg.etat_chemin, donnees)


def marquer_visite(cfg: Config, *, maintenant: str | None = None) -> dict[str, Any]:
    """Enregistre l'horodatage de la visite courante dans etat.json."""
    horodatage = maintenant or maintenant_iso()
    precedente = _lire_derniere_visite(cfg)
    _ecrire_derniere_visite(cfg, horodatage)
    return {
        "derniere_visite": horodatage,
        "derniere_visite_precedente": precedente,
    }


def _extraire_trouvailles_veille(veille: dict[str, Any] | None) -> int | None:
    if not isinstance(veille, dict):
        return None
    for cle in ("trouvailles_jour", "jour", "nouvelles", "total_jour"):
        val = veille.get(cle)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
    items = veille.get("items") or veille.get("trouvailles")
    if isinstance(items, list):
        return len(items)
    return None


def _est_apres(ts: str | None, reference: str | None) -> bool:
    if not ts:
        return False
    if not reference:
        return True
    try:
        return datetime.fromisoformat(ts) > datetime.fromisoformat(reference)
    except ValueError:
        return ts > reference


def brief(
    cfg: Config,
    *,
    maintenant: str | None = None,
    marquer_visite: bool = True,
) -> dict[str, Any]:
    """Calcule le brief d'ouverture (3 à 6 phrases, sans IA, aucune donnée bancaire)."""
    horodatage = maintenant or maintenant_iso()
    derniere_visite = _lire_derniere_visite(cfg)

    cartes = file_approbation(cfg)
    av = avancement(cfg)
    liste_ordres = ordres(cfg)
    nouvelles_idees = idees(cfg, etat="nouvelle")

    nb_approbations = len(cartes)
    nb_attentes = len(av.get("attentes") or [])
    nb_blocages = int(av.get("nb_blocages") or 0)

    ordres_termines = 0
    ordres_echecs = 0
    for o in liste_ordres:
        fin = o.get("fin")
        statut = o.get("statut")
        if statut in {"termine", "erreur", "interrompu"} and _est_apres(fin, derniere_visite):
            if statut == "termine":
                ordres_termines += 1
            else:
                ordres_echecs += 1

    nb_idees_nouvelles = len(nouvelles_idees)
    trouvailles = _extraire_trouvailles_veille(av.get("veille"))
    livre = av.get("livre") if isinstance(av.get("livre"), dict) else None

    phrases: list[str] = []

    # 1. Approbations
    if nb_approbations == 0:
        phrases.append("Aucune approbation en attente.")
    elif nb_approbations == 1:
        phrases.append("1 approbation en attente.")
    else:
        phrases.append(f"{nb_approbations} approbations en attente.")

    # 2. Blocages et attentes de Massi
    if nb_blocages == 0 and nb_attentes == 0:
        phrases.append("Aucun blocage ni attente signalé.")
    else:
        morceaux: list[str] = []
        if nb_blocages:
            morceaux.append(f"{nb_blocages} blocage(s)")
        if nb_attentes:
            morceaux.append(f"{nb_attentes} attente(s) de Massi")
        phrases.append("À suivre : " + " et ".join(morceaux) + ".")

    # 3. Ordres depuis la dernière visite (affiché si activité ou pour garantir >= 3 phrases)
    if ordres_termines or ordres_echecs:
        lib_visite = "depuis la dernière visite" if derniere_visite else "récemment"
        morceaux_o: list[str] = []
        if ordres_termines:
            morceaux_o.append(f"{ordres_termines} ordre(s) terminé(s)")
        if ordres_echecs:
            morceaux_o.append(f"{ordres_echecs} en échec/interrompu(s)")
        phrases.append(f"Ordres {lib_visite} : " + ", ".join(morceaux_o) + ".")

    # 4. Nouvelles idées
    if nb_idees_nouvelles:
        phrases.append(
            f"{nb_idees_nouvelles} nouvelle(s) idée(s) dans la boîte à idées."
        )

    # 5. Veille du jour
    if trouvailles is not None:
        phrases.append(f"Veille du jour : {trouvailles} trouvaille(s).")

    # 6. Coût du Livre du mois (jamais de données bancaires)
    if livre and not livre.get("indisponible") and livre.get("mois_eur") is not None:
        mois_eur = livre["mois_eur"]
        plafond = livre.get("plafond_eur")
        if plafond is not None:
            phrases.append(f"Coût du Livre ce mois : {mois_eur} / {plafond}.")
        else:
            phrases.append(f"Coût du Livre ce mois : {mois_eur}.")
    else:
        phrases.append("Coût du Livre ce mois indisponible.")

    if marquer_visite:
        _ecrire_derniere_visite(cfg, horodatage)

    return {
        "phrases": phrases[:6],
        "texte": " ".join(phrases[:6]),
        "derniere_visite_precedente": derniere_visite,
        "maintenant": horodatage,
        "compteurs": {
            "approbations": nb_approbations,
            "attentes": nb_attentes,
            "blocages": nb_blocages,
            "ordres_termines": ordres_termines,
            "ordres_echecs": ordres_echecs,
            "idees_nouvelles": nb_idees_nouvelles,
            "veille_trouvailles": trouvailles,
            "livre_mois_eur": livre.get("mois_eur") if livre else None,
            "livre_plafond_eur": livre.get("plafond_eur") if livre else None,
        },
    }
