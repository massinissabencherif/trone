"""Façade du noyau du Trône de la Forge (tous les retours sont sérialisables en JSON)."""

from __future__ import annotations

import importlib
from typing import Any

from .config import Config, charger_config
from .erreurs import ErreurTrone

VERSION_API = 1

_EXPORTS_PARESSEUX: dict[str, tuple[str, str]] = {
    "Carte": ("trone.noyau.approbations", "Carte"),
    "Signataire": ("trone.noyau.signature", "Signataire"),
    "SignataireCleFichier": ("trone.noyau.signature", "SignataireCleFichier"),
    "SignataireForge": ("trone.noyau.signature", "SignataireForge"),
    "abandonner": ("trone.noyau.commandes", "abandonner"),
    "accepter": ("trone.noyau.commandes", "accepter"),
    "arbitre": ("trone.noyau.vue", "arbitre"),
    "arreter_tour_assistant": ("trone.noyau.assistant_moteur", "arreter_tour"),
    "assistant_disponible": ("trone.noyau.assistant_moteur", "assistant_disponible"),
    "atelier_disponible": ("trone.noyau.commandes", "atelier_disponible"),
    "avancement": ("trone.noyau.avancement", "avancement"),
    "brief": ("trone.noyau.assistant", "brief"),
    "changer_idee": ("trone.noyau.assistant", "changer_idee"),
    "chercher": ("trone.noyau.catalogue", "chercher"),
    "classer_commande": ("trone.noyau.commandes", "classer"),
    "classer_deja_champions": ("trone.noyau.approbations", "classer_deja_champions"),
    "commande": ("trone.noyau.commandes", "commande"),
    "commander": ("trone.noyau.commandes", "commander"),
    "commander_analyse": ("trone.noyau.commandes", "commander_analyse"),
    "commander_etude": ("trone.noyau.commandes", "commander_etude"),
    "commandes": ("trone.noyau.commandes", "commandes"),
    "conversation_assistant": ("trone.noyau.assistant_moteur", "conversation"),
    "conversations_assistant": ("trone.noyau.assistant_moteur", "conversations"),
    "corriger_plan_etude": ("trone.noyau.commandes", "corriger_plan_etude"),
    "corriger_spec": ("trone.noyau.commandes", "corriger_spec"),
    "demarrer_tour": ("trone.noyau.assistant_moteur", "demarrer_tour"),
    "depots_atelier": ("trone.noyau.commandes", "depots_atelier"),
    "enregistrer": ("trone.noyau.archives", "enregistrer"),
    "envoyer": ("trone.noyau.archives", "envoyer"),
    "etat_archives": ("trone.noyau.archives", "etat_archives"),
    "executer_proposition": ("trone.noyau.assistant_moteur", "executer_proposition"),
    "flux": ("trone.noyau.vue", "flux"),
    "idees": ("trone.noyau.assistant", "idees"),
    "importer_module_confine": ("trone.noyau.confinement", "importer_module_confine"),
    "lancer_fabrication": ("trone.noyau.commandes", "lancer_fabrication"),
    "lancer_ordre": ("trone.noyau.ordres", "lancer_ordre"),
    "lire_evenements_assistant": ("trone.noyau.assistant_moteur", "lire_evenements"),
    "lire_source_assistant": ("trone.noyau.assistant_moteur", "lire_source"),
    "marquer_visite": ("trone.noyau.assistant", "marquer_visite"),
    "mesures_atelier": ("trone.noyau.commandes", "mesures_atelier"),
    "noter_idee": ("trone.noyau.assistant", "noter_idee"),
    "options_ordres": ("trone.noyau.ordres", "options_ordres"),
    "ordre": ("trone.noyau.ordres", "ordre"),
    "ordres": ("trone.noyau.ordres", "ordres"),
    "promouvoir": ("trone.noyau.approbations", "promouvoir"),
    "rail": ("trone.noyau.vue", "rail"),
    "rapport": ("trone.noyau.experiences", "rapport"),
    "rapport_commande": ("trone.noyau.commandes", "rapport"),
    "recuperer_ordres_interrompus": ("trone.noyau.ordres", "recuperer_ordres_interrompus"),
    "reessayer": ("trone.noyau.commandes", "reessayer"),
    "refuser": ("trone.noyau.approbations", "refuser"),
    "renvoyer": ("trone.noyau.commandes", "renvoyer"),
    "reprendre": ("trone.noyau.commandes", "reprendre"),
    "sortie": ("trone.noyau.ordres", "sortie"),
    "stations": ("trone.noyau.vue", "stations"),
    "valider_plan_etude": ("trone.noyau.commandes", "valider_plan_etude"),
    "valider_spec": ("trone.noyau.commandes", "valider_spec"),
    "verifier_promotion": ("trone.noyau.approbations", "verifier_promotion"),
    "vue": ("trone.noyau.vue", "vue"),
}


def file_approbation(cfg: Config) -> list[dict[str, Any]]:
    """Retourne la file d'approbation sérialisée en dictionnaires JSON."""
    from .approbations import file_approbation as _file_approbation_cartes

    return [carte.to_dict() for carte in _file_approbation_cartes(cfg)]


def etat(cfg: Config) -> dict[str, Any]:
    """Agrège l'état complet du Trône pour l'écran web ou un client natif."""
    from .approbations import compteur_par_cartouche, file_approbation_avec_avertissements
    from .archives import etat_archives
    from .assistant import brief, idees
    from .avancement import avancement
    from .ordres import ordres

    cartes, avert_approb = file_approbation_avec_avertissements(cfg)
    compteur = compteur_par_cartouche(cartes)
    av = avancement(cfg)
    arch = etat_archives(cfg)
    liste_ordres = ordres(cfg)
    liste_idees = idees(cfg)
    br = brief(cfg, marquer_visite=False)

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

    return {
        "version_api": VERSION_API,
        "brief": br,
        "approbations": {
            "cartes": [c.to_dict() for c in cartes],
            "total": len(cartes),
            "par_cartouche": compteur,
            "nb_cartouches": len(compteur),
        },
        "avancement": av,
        "ordres": liste_ordres,
        "archives": arch,
        "idees": liste_idees,
        "avertissements": avertissements,
    }


def __getattr__(nom: str) -> Any:
    cible = _EXPORTS_PARESSEUX.get(nom)
    if cible is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nom!r}")
    mod_nom, attr = cible
    mod = importlib.import_module(mod_nom)
    if mod_nom == f"{__name__}.{nom}" and callable(mod):
        globals()[nom] = mod
        return mod
    valeur = getattr(mod, attr)
    globals()[nom] = valeur
    return valeur


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "VERSION_API",
    "Carte",
    "Config",
    "ErreurTrone",
    "Signataire",
    "SignataireCleFichier",
    "SignataireForge",
    "abandonner",
    "accepter",
    "arbitre",
    "arreter_tour_assistant",
    "assistant_disponible",
    "atelier_disponible",
    "avancement",
    "brief",
    "changer_idee",
    "charger_config",
    "chercher",
    "classer_commande",
    "classer_deja_champions",
    "commande",
    "commander",
    "commander_analyse",
    "commander_etude",
    "commandes",
    "conversation_assistant",
    "conversations_assistant",
    "corriger_plan_etude",
    "corriger_spec",
    "demarrer_tour",
    "depots_atelier",
    "enregistrer",
    "envoyer",
    "etat",
    "etat_archives",
    "executer_proposition",
    "file_approbation",
    "flux",
    "idees",
    "importer_module_confine",
    "lancer_fabrication",
    "lancer_ordre",
    "lire_evenements_assistant",
    "lire_source_assistant",
    "marquer_visite",
    "mesures_atelier",
    "noter_idee",
    "options_ordres",
    "ordre",
    "ordres",
    "promouvoir",
    "rail",
    "rapport",
    "rapport_commande",
    "recuperer_ordres_interrompus",
    "reessayer",
    "refuser",
    "renvoyer",
    "reprendre",
    "sortie",
    "stations",
    "valider_plan_etude",
    "valider_spec",
    "verifier_promotion",
    "vue",
]
