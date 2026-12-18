"""File d'approbation, promotion signée (Touch ID), refus et vérification."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from archives.registre import Registre, json_canonique, verifier_contre_git
from banc.erreurs import ErreurBanc
from banc.experiences import promouvoir as banc_promouvoir

from ._outils import (
    ecrire_json_atomique,
    ecrire_octets_atomique,
    journaliser_vigie,
    libelle_variante,
    maintenant_utc_iso,
    valider_ident,
    verrou_exclusif,
)
from .config import Config
from .erreurs import ErreurTrone
from .experiences import champion_actuel, lire_experience, lister_experiences
from .signature import (
    NAMESPACE_TRONE,
    Signataire,
    SignataireForge,
    empreinte_cle_publique,
    formater_verify_time,
    verifier_signature,
)

MOTIF_MAX = 500


@dataclass(frozen=True)
class Carte:
    """Carte de la file d'approbation."""

    id: str
    cartouche: str
    etat: str  # "a_decider" | "obsolete" | "deja_champion" | "en_erreur"
    champion_teste: str
    champion_teste_empreinte: str
    champion_actuel: str
    champion_actuel_empreinte: str
    challenger: str
    challenger_empreinte: str
    cas_gagnes: int
    cas_perdus: int
    cas_instables: int
    explications: list[str]
    termine_le: str
    tests_du_challenger: bool
    peut_promouvoir: bool
    erreur_precedente: str | None = None
    rang_cartouche: int = 0
    autres_sur_cartouche: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _id_promotion(ident: str) -> str:
    return f"forge:promotion:{ident}"


def _id_refus(ident: str) -> str:
    return f"forge:decision:refus-{ident}"


def _prefixe_echec(ident: str) -> str:
    return f"forge:decision:echec-promotion-{ident}-"


def _lire_entrees_registre_sur(cfg: Config) -> tuple[list[dict[str, Any]], list[str]]:
    if not cfg.archives.is_dir():
        return [], [f"Dépôt Archives introuvable : {cfg.archives}"]
    registre = Registre(cfg.registre_chemin)
    try:
        return registre.entrees(), []
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return [], [f"Registre des Archives illisible : {exc}"]


def _decisions_du_registre(
    entrees: list[dict[str, Any]],
) -> tuple[set[str], dict[str, str]]:
    """Retourne (ids_terminaux_exp, dernier_echec_par_exp)."""
    terminaux: set[str] = set()
    echecs: dict[str, str] = {}
    for entree in entrees:
        eid = str(entree.get("id") or "")
        if eid.startswith("forge:promotion:"):
            terminaux.add(eid[len("forge:promotion:") :])
        elif eid.startswith("forge:decision:refus-"):
            terminaux.add(eid[len("forge:decision:refus-") :])
        elif eid.startswith("forge:decision:echec-promotion-"):
            # Format : forge:decision:echec-promotion-<exp_id>-<ts14>
            reste = eid[len("forge:decision:echec-promotion-") :]
            exp_id, sep, _ts = reste.rpartition("-")
            if sep and exp_id:
                donnees = entree.get("donnees") if isinstance(entree.get("donnees"), dict) else {}
                echecs[exp_id] = str(
                    donnees.get("erreur") or entree.get("objet") or "échec précédent"
                )
    return terminaux, echecs


def file_approbation(cfg: Config) -> list[Carte]:
    """Construit la file d'approbation triée par termine_le décroissant."""
    experiences, _avertissements = lister_experiences(cfg)
    entrees, _err_reg = _lire_entrees_registre_sur(cfg)
    terminaux, echecs = _decisions_du_registre(entrees)

    champions_cache: dict[str, dict[str, Any] | None] = {}
    brutes: list[dict[str, Any]] = []

    for exp in experiences:
        if exp.get("decision") != "promouvoir":
            continue
        exp_id = str(exp.get("id") or "")
        if not exp_id or exp_id in terminaux:
            continue
        cartouche = str(exp.get("cartouche") or "")
        empreintes = exp.get("empreintes")
        if not cartouche or not isinstance(empreintes, dict):
            continue
        champ_teste_sha = str(empreintes.get("champion") or "")
        chall_sha = str(empreintes.get("challenger") or "")
        if not champ_teste_sha or not chall_sha:
            continue

        if cartouche not in champions_cache:
            champions_cache[cartouche] = champion_actuel(cfg, cartouche)
        champ_actuel_info = champions_cache[cartouche]

        champ_teste_var = str(exp.get("champion") or "")
        chall_var = str(exp.get("challenger") or "")
        if champ_actuel_info is not None:
            champ_actuel_sha = champ_actuel_info["empreinte"]
            champ_actuel_lib = champ_actuel_info["libelle"]
            champ_actuel_exp = champ_actuel_info.get("experience", "")
        else:
            champ_actuel_sha = champ_teste_sha
            champ_actuel_lib = libelle_variante(champ_teste_var, champ_teste_sha)
            champ_actuel_exp = ""

        if champ_actuel_info is not None and (
            champ_actuel_sha == chall_sha or champ_actuel_exp == exp_id
        ):
            etat = "deja_champion"
        elif champ_actuel_sha != champ_teste_sha:
            etat = "obsolete"
        elif exp_id in echecs:
            etat = "en_erreur"
        else:
            etat = "a_decider"

        verdict = exp.get("verdict") if isinstance(exp.get("verdict"), dict) else {}
        details = verdict.get("details") if isinstance(verdict.get("details"), dict) else {}
        gagnes = details.get("cas_gagnes") if isinstance(details.get("cas_gagnes"), list) else []
        perdus = details.get("cas_perdus") if isinstance(details.get("cas_perdus"), list) else []
        instables = (
            details.get("cas_instables") if isinstance(details.get("cas_instables"), list) else []
        )
        explications_raw = verdict.get("explications")
        explications = (
            [str(x) for x in explications_raw] if isinstance(explications_raw, list) else []
        )

        termine_le = str(exp.get("termine_le") or exp.get("cree_le") or "")
        brutes.append(
            {
                "id": exp_id,
                "cartouche": cartouche,
                "etat": etat,
                "champion_teste": libelle_variante(champ_teste_var, champ_teste_sha),
                "champion_teste_empreinte": champ_teste_sha,
                "champion_actuel": champ_actuel_lib,
                "champion_actuel_empreinte": champ_actuel_sha,
                "challenger": libelle_variante(chall_var, chall_sha),
                "challenger_empreinte": chall_sha,
                "cas_gagnes": len(gagnes),
                "cas_perdus": len(perdus),
                "cas_instables": len(instables),
                "explications": explications,
                "termine_le": termine_le,
                "tests_du_challenger": bool(exp.get("tests_du_challenger")),
                "peut_promouvoir": etat in {"a_decider", "en_erreur"},
                "erreur_precedente": echecs.get(exp_id) if etat == "en_erreur" else None,
            }
        )

    brutes.sort(key=lambda item: (item["termine_le"], item["id"]), reverse=True)

    totaux: dict[str, int] = {}
    for item in brutes:
        totaux[item["cartouche"]] = totaux.get(item["cartouche"], 0) + 1

    rangs: dict[str, int] = {}
    cartes: list[Carte] = []
    for item in brutes:
        c = item["cartouche"]
        rang = rangs.get(c, 0)
        rangs[c] = rang + 1
        cartes.append(
            Carte(
                **item,
                rang_cartouche=rang,
                autres_sur_cartouche=totaux[c] - 1,
            )
        )
    return cartes


def compteur_par_cartouche(cartes: list[Carte]) -> dict[str, int]:
    """Compte le nombre de cartes en attente par cartouche."""
    compteur: dict[str, int] = {}
    for carte in cartes:
        compteur[carte.cartouche] = compteur.get(carte.cartouche, 0) + 1
    return compteur


def _verifier_registre_sain(cfg: Config) -> Registre:
    if not cfg.archives.is_dir():
        raise ErreurTrone(
            "REGISTRE_INVALIDE",
            f"Dépôt Archives introuvable : {cfg.archives}",
        )
    registre = Registre(cfg.registre_chemin)
    try:
        problemes = registre.verifier() + verifier_contre_git(cfg.archives)
    except (OSError, ValueError) as exc:
        raise ErreurTrone(
            "REGISTRE_INVALIDE",
            f"Impossible de vérifier le registre : {exc}",
        ) from exc
    if problemes:
        raise ErreurTrone(
            "REGISTRE_INVALIDE",
            "Le registre des Archives présente des anomalies.",
            {"problemes": problemes},
        )
    return registre


def _restaurer_champion(fichier_champion: Path, ancien_contenu: bytes | None) -> bool:
    try:
        if ancien_contenu is None:
            try:
                fichier_champion.unlink()
            except FileNotFoundError:
                pass
        else:
            ecrire_octets_atomique(fichier_champion, ancien_contenu)
        return True
    except OSError:
        return False


def _ecrire_incident(
    cfg: Config,
    *,
    experience: str,
    etape: str,
    erreur: str,
    restauration_reussie: bool,
    decision_signee: dict[str, Any] | None = None,
) -> Path:
    ts_compact = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    chemin = cfg.incidents_dossier / f"incident-{experience}-{ts_compact}.json"
    ecrire_json_atomique(
        chemin,
        {
            "ts_utc": maintenant_utc_iso(),
            "experience": experience,
            "etape": etape,
            "erreur": erreur,
            "restauration_reussie": restauration_reussie,
            "decision_signee": decision_signee,
        },
    )
    return chemin


def promouvoir(
    cfg: Config,
    ident: str,
    champion_attendu: str,
    signataire: Signataire | None = None,
) -> dict[str, Any]:
    """Promeut le challenger d'une expérience selon les 4 étapes verrouillées (section 3)."""
    ident = valider_ident(ident, nom_objet="identifiant d'expérience")
    if not isinstance(champion_attendu, str) or not champion_attendu.strip():
        raise ErreurTrone("PARAMETRE_INVALIDE", "champion_attendu est obligatoire.")

    with (
        verrou_exclusif(
            cfg.verrou_mutations,
            bloquant=False,
            message_occupe="Une promotion est déjà en cours.",
        ),
        verrou_exclusif(
            cfg.verrou_archives,
            bloquant=False,
            message_occupe="Une opération sur les Archives est déjà en cours.",
        ),
    ):
        # ── Étape 1 : Pré-vol complet AVANT toute signature ──────────────────
        exp = lire_experience(cfg, ident)
        dossier = Path(exp["dossier"])
        verdict = exp.get("verdict")
        if not isinstance(verdict, dict) or verdict.get("decision") != "promouvoir":
            raise ErreurTrone(
                "EXPERIENCE_INVALIDE",
                f"Le verdict de l'expérience {ident} n'est pas 'promouvoir'.",
            )
        verdict_fichier = dossier / "verdict.json"
        if not verdict_fichier.is_file():
            raise ErreurTrone("EXPERIENCE_INVALIDE", f"verdict.json absent pour {ident}.")

        cartouche = exp.get("cartouche")
        empreintes = exp.get("empreintes")
        if (
            not isinstance(cartouche, str)
            or not cartouche
            or not isinstance(empreintes, dict)
            or not isinstance(empreintes.get("champion"), str)
            or not isinstance(empreintes.get("challenger"), str)
            or not empreintes["champion"]
            or not empreintes["challenger"]
        ):
            raise ErreurTrone(
                "EXPERIENCE_INVALIDE",
                f"Empreintes ou cartouche manquantes pour l'expérience {ident}.",
            )

        champ_teste_sha = empreintes["champion"]
        chall_sha = empreintes["challenger"]

        registre = _verifier_registre_sain(cfg)
        if registre.contient(_id_promotion(ident)) or registre.contient(_id_refus(ident)):
            raise ErreurTrone(
                "DEJA_DECIDEE",
                f"Une décision terminale existe déjà au registre pour {ident}.",
            )

        champ_actuel_info = champion_actuel(cfg, cartouche)
        champ_actuel_sha = (
            champ_actuel_info["empreinte"] if champ_actuel_info is not None else champ_teste_sha
        )
        if champ_actuel_info is not None and (
            champ_actuel_sha == chall_sha or champ_actuel_info.get("experience") == ident
        ):
            raise ErreurTrone(
                "DEJA_CHAMPION",
                f"Le challenger de {ident} est déjà le champion actuel de {cartouche}.",
            )
        if champ_actuel_sha != champ_teste_sha or champ_actuel_sha != champion_attendu:
            raise ErreurTrone(
                "CHAMPION_OBSOLETE",
                "Le champion actuel ne correspond plus au champion testé ou attendu.",
                {
                    "champion_actuel": champ_actuel_sha,
                    "champion_teste": champ_teste_sha,
                    "champion_attendu": champion_attendu,
                },
            )

        if not cfg.principal or not cfg.cle_publique:
            raise ErreurTrone(
                "CONFIG_INVALIDE",
                "principal et cle_publique doivent être configurés pour signer une promotion.",
            )
        cle_fp = empreinte_cle_publique(cfg.cle_publique)

        # ── Étape 2 : Signature (Touch ID) ───────────────────────────────────
        verdict_sha256 = hashlib.sha256(verdict_fichier.read_bytes()).hexdigest()
        ts_utc = maintenant_utc_iso()
        decision_signee: dict[str, Any] = {
            "schema_version": 1,
            "experience": ident,
            "cartouche": cartouche,
            "decision": "promouvoir",
            "champion_empreinte": champ_teste_sha,
            "challenger_empreinte": chall_sha,
            "epreuve_empreinte": empreintes.get("epreuve"),
            "tests_empreinte": empreintes.get("tests"),
            "verdict_sha256": verdict_sha256,
            "ts_utc": ts_utc,
        }
        payload = json_canonique(decision_signee)
        signer_impl = signataire if signataire is not None else SignataireForge.depuis_config(cfg)
        try:
            signature = signer_impl.signer(payload)
        except ErreurTrone:
            raise
        except Exception as exc:
            raise ErreurTrone(
                "SIGNATURE_REFUSEE",
                f"Échec de signature : {exc}",
            ) from exc

        # ── Étape 3 : Sauvegarde du .toml + banc.promouvoir() ────────────────
        fichier_champion = cfg.champions_dossier / f"{cartouche}.toml"
        ancien_contenu = fichier_champion.read_bytes() if fichier_champion.exists() else None
        try:
            banc_promouvoir(ident, depot_banc=cfg.depot_banc, labo=cfg.labo)
        except (ErreurBanc, OSError, Exception) as exc:
            restaure = _restaurer_champion(fichier_champion, ancien_contenu)
            incident = _ecrire_incident(
                cfg,
                experience=ident,
                etape="banc_promouvoir",
                erreur=str(exc),
                restauration_reussie=restaure,
                decision_signee=decision_signee,
            )
            ts_compact = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            try:
                registre.ajouter_si_absent(
                    type="decision",
                    id=f"{_prefixe_echec(ident)}{ts_compact}",
                    objet=f"Échec de promotion {cartouche} ({ident})",
                    empreintes={"champion": champ_teste_sha, "challenger": chall_sha},
                    origine="trone",
                    donnees={"experience": ident, "erreur": str(exc), "incident": str(incident)},
                )
            except Exception:
                pass
            raise ErreurTrone(
                "ECHEC_BANC",
                f"Échec de banc.promouvoir pour {ident} : {exc}",
                {"incident": str(incident), "restauration_reussie": restaure},
            ) from exc

        # ── Étape 4 : Registre ajouter_si_absent + rollback si échec ─────────
        champ_lib = libelle_variante(str(exp.get("champion") or ""), champ_teste_sha)
        chall_lib = libelle_variante(str(exp.get("challenger") or ""), chall_sha)
        try:
            entree = registre.ajouter_si_absent(
                type="promotion",
                id=_id_promotion(ident),
                objet=f"Promotion {cartouche} : {champ_lib} → {chall_lib}",
                empreintes={
                    "champion": champ_teste_sha,
                    "challenger": chall_sha,
                    "epreuve": empreintes.get("epreuve"),
                    "tests": empreintes.get("tests"),
                    "verdict_sha256": verdict_sha256,
                },
                origine="trone",
                donnees={
                    "decision_signee": decision_signee,
                    "signature": signature,
                    "principal": cfg.principal,
                    "cle_empreinte": cle_fp,
                    "namespace": NAMESPACE_TRONE,
                },
            )
        except Exception as exc:
            restaure = _restaurer_champion(fichier_champion, ancien_contenu)
            incident = _ecrire_incident(
                cfg,
                experience=ident,
                etape="registre_ajouter",
                erreur=str(exc),
                restauration_reussie=restaure,
                decision_signee=decision_signee,
            )
            raise ErreurTrone(
                "ECHEC_REGISTRE",
                f"Échec d'écriture au registre après promotion ; champion restauré : {exc}",
                {"incident": str(incident), "restauration_reussie": restaure},
            ) from exc

        if entree is None:
            restaure = _restaurer_champion(fichier_champion, ancien_contenu)
            incident = _ecrire_incident(
                cfg,
                experience=ident,
                etape="registre_doublon",
                erreur="Une entrée de promotion existait déjà",
                restauration_reussie=restaure,
                decision_signee=decision_signee,
            )
            raise ErreurTrone(
                "DEJA_DECIDEE",
                f"Une promotion existe déjà au registre pour {ident}.",
                {"incident": str(incident), "restauration_reussie": restaure},
            )

        journaliser_vigie(
            cfg.labo,
            type_evenement="promotion",
            resume=f"Promotion {cartouche} : {champ_lib} → {chall_lib}",
            detail=f"expérience {ident} (sceau {str(entree['empreinte'])[:12]})",
            statut="ok",
        )
        return {
            "id": ident,
            "cartouche": cartouche,
            "champion": champion_actuel(cfg, cartouche),
            "entree": entree,
        }


def refuser(cfg: Config, ident: str, motif: str = "") -> dict[str, Any]:
    """Refuse ou classe une expérience sans Touch ID (entrée terminale au registre)."""
    ident = valider_ident(ident, nom_objet="identifiant d'expérience")
    if not isinstance(motif, str):
        raise ErreurTrone("PARAMETRE_INVALIDE", "Le motif doit être une chaîne.")
    motif_propre = motif.strip()
    if len(motif_propre) > MOTIF_MAX:
        raise ErreurTrone(
            "PARAMETRE_INVALIDE",
            f"Le motif dépasse {MOTIF_MAX} caractères.",
        )

    with verrou_exclusif(
        cfg.verrou_archives,
        bloquant=False,
        message_occupe="Une opération sur les Archives est déjà en cours.",
    ):
        exp = lire_experience(cfg, ident)
        registre = _verifier_registre_sain(cfg)
        if registre.contient(_id_promotion(ident)) or registre.contient(_id_refus(ident)):
            raise ErreurTrone(
                "DEJA_DECIDEE",
                f"Une décision terminale existe déjà au registre pour {ident}.",
            )
        cartouche = str(exp.get("cartouche") or "")
        empreintes = exp.get("empreintes") if isinstance(exp.get("empreintes"), dict) else {}
        entree = registre.ajouter_si_absent(
            type="decision",
            id=_id_refus(ident),
            objet=f"Refus {cartouche} ({ident})" + (f" : {motif_propre}" if motif_propre else ""),
            empreintes={
                "champion": empreintes.get("champion"),
                "challenger": empreintes.get("challenger"),
            },
            origine="trone",
            donnees={
                "experience": ident,
                "cartouche": cartouche,
                "decision": "refuser",
                "motif": motif_propre,
            },
        )
        if entree is None:
            raise ErreurTrone("DEJA_DECIDEE", f"Décision déjà enregistrée pour {ident}.")

        journaliser_vigie(
            cfg.labo,
            type_evenement="decision",
            resume=f"Refus {cartouche} ({ident})",
            detail=motif_propre or "sans motif",
            statut="refuse",
        )
        return {"id": ident, "motif": motif_propre, "entree": entree}


def verifier_promotion(cfg: Config, ident: str) -> dict[str, Any]:
    """Vérifie cryptographiquement une promotion au registre avec ssh-keygen -Y verify."""
    ident = valider_ident(ident, nom_objet="identifiant d'expérience")
    registre = _verifier_registre_sain(cfg)
    cible = _id_promotion(ident)
    entree = next((e for e in registre.entrees() if e.get("id") == cible), None)
    if entree is None:
        raise ErreurTrone(
            "PROMOTION_INTROUVABLE",
            f"Aucune entrée de promotion trouvée au registre pour {ident}.",
        )

    donnees = entree.get("donnees")
    if not isinstance(donnees, dict):
        raise ErreurTrone("SIGNATURE_INVALIDE", "Entrée de promotion sans champ donnees.")
    decision_signee = donnees.get("decision_signee")
    signature = donnees.get("signature")
    principal = str(donnees.get("principal") or cfg.principal)
    namespace = str(donnees.get("namespace") or NAMESPACE_TRONE)
    if not isinstance(decision_signee, dict) or not isinstance(signature, str) or not signature:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            "Entrée de promotion incomplète (decision_signee ou signature manquante).",
        )
    ts_utc = str(decision_signee.get("ts_utc") or "")
    verify_time = formater_verify_time(ts_utc) if ts_utc else None
    payload = json_canonique(decision_signee)

    valide, message = verifier_signature(
        payload,
        signature,
        principal=principal,
        cle_publique=cfg.cle_publique,
        namespace=namespace,
        verify_time=verify_time,
    )
    return {
        "id": ident,
        "valide": valide,
        "principal": principal,
        "namespace": namespace,
        "ts_utc": ts_utc,
        "cle_empreinte": donnees.get("cle_empreinte"),
        "message": message,
        "decision_signee": decision_signee,
    }
