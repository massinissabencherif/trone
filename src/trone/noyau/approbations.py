"""File d'approbation, promotion signée (Touch ID), refus et vérification."""

from __future__ import annotations

import contextvars
import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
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
from .archives import lire_registre_cache, verifier_depot_git_registre
from .config import Config
from .erreurs import ErreurTrone
from .experiences import champion_actuel, est_sha40, lire_experience, lister_experiences
from .signature import (
    NAMESPACE_TRONE,
    Signataire,
    SignataireForge,
    empreinte_cle_publique,
    formater_verify_time,
    verifier_signature,
)

MOTIF_MAX = 500
_RE_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COLLECTE_PARTAGEE: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "trone_approbations_collecte_partagee", default=None
)


@contextmanager
def avec_collecte_partagee(
    *,
    experiences: list[dict[str, Any]],
    avertissements_exp: list[str],
    entrees_registre: list[dict[str, Any]],
    err_registre: list[str],
    champions_cache: dict[str, dict[str, Any] | None],
    champions_erreurs: dict[str, str],
) -> Iterator[None]:
    """Partage les lectures déjà effectuées durant une même requête `/api/vue`."""
    jeton = _COLLECTE_PARTAGEE.set(
        {
            "experiences": experiences,
            "avertissements_exp": avertissements_exp,
            "entrees_registre": entrees_registre,
            "err_registre": err_registre,
            "champions_cache": champions_cache,
            "champions_erreurs": champions_erreurs,
        }
    )
    try:
        yield
    finally:
        _COLLECTE_PARTAGEE.reset(jeton)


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
    entrees, _err_verif, err_lect, _octets = lire_registre_cache(cfg.registre_chemin, verifier=False)
    if err_lect is not None:
        return [], [f"Registre des Archives illisible : {err_lect}"]
    return entrees, []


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


def _valider_experience_pour_promotion(
    exp: dict[str, Any], ident_attendu: str
) -> tuple[str, dict[str, str]]:
    """Valide identifiant, statut, verdict, cartouche et les 4 empreintes SHA-40."""
    dossier = Path(str(exp.get("dossier") or ""))
    if exp.get("id") != ident_attendu or dossier.name != ident_attendu:
        raise ErreurTrone(
            "EXPERIENCE_INVALIDE",
            f"Identifiant d'expérience incohérent avec le dossier ({exp.get('id')!r} != {ident_attendu!r}).",
        )
    if exp.get("statut") != "terminee":
        raise ErreurTrone(
            "EXPERIENCE_INVALIDE",
            f"L'expérience {ident_attendu} n'est pas terminée (statut={exp.get('statut')!r}).",
        )
    verdict = exp.get("verdict")
    if not isinstance(verdict, dict) or verdict.get("decision") != "promouvoir":
        raise ErreurTrone(
            "EXPERIENCE_INVALIDE",
            f"Le verdict de l'expérience {ident_attendu} n'est pas 'promouvoir'.",
        )
    verdict_fichier = dossier / "verdict.json"
    if not verdict_fichier.is_file():
        raise ErreurTrone("EXPERIENCE_INVALIDE", f"verdict.json absent pour {ident_attendu}.")

    cartouche_brute = exp.get("cartouche")
    if not isinstance(cartouche_brute, str) or not cartouche_brute.strip():
        raise ErreurTrone(
            "EXPERIENCE_INVALIDE",
            f"Cartouche manquante pour l'expérience {ident_attendu}.",
        )
    try:
        cartouche = valider_ident(cartouche_brute.strip(), nom_objet="nom de cartouche")
    except ErreurTrone as exc:
        raise ErreurTrone(
            "EXPERIENCE_INVALIDE",
            f"Nom de cartouche invalide pour {ident_attendu} : {cartouche_brute!r}",
        ) from exc

    empreintes = exp.get("empreintes")
    if not isinstance(empreintes, dict):
        raise ErreurTrone(
            "EXPERIENCE_INVALIDE",
            f"Empreintes manquantes pour l'expérience {ident_attendu}.",
        )
    valides: dict[str, str] = {}
    for cle in ("champion", "challenger", "epreuve", "tests"):
        valeur = empreintes.get(cle)
        if not est_sha40(valeur):
            raise ErreurTrone(
                "EXPERIENCE_INVALIDE",
                f"Empreinte {cle!r} absente ou invalide (SHA-40 attendu) pour {ident_attendu}.",
            )
        valides[cle] = str(valeur)
    return cartouche, valides


def file_approbation_avec_avertissements(cfg: Config) -> tuple[list[Carte], list[str]]:
    """Construit la file d'approbation triée et retourne aussi les avertissements visibles."""
    partage = _COLLECTE_PARTAGEE.get()
    if partage is not None:
        experiences = partage["experiences"]
        avertissements_exp = partage["avertissements_exp"]
        entrees = partage["entrees_registre"]
        err_reg = partage["err_registre"]
        champions_cache: dict[str, dict[str, Any] | None] = partage["champions_cache"]
        champions_erreurs: dict[str, str] = partage["champions_erreurs"]
    else:
        experiences, avertissements_exp = lister_experiences(cfg)
        entrees, err_reg = _lire_entrees_registre_sur(cfg)
        champions_cache = {}
        champions_erreurs = {}
    avertissements: list[str] = list(avertissements_exp) + list(err_reg)
    if err_reg:
        # Impossible de savoir quelles décisions ont déjà été prises : aucune carte promouvable
        return [], list(dict.fromkeys(avertissements))

    terminaux, echecs = _decisions_du_registre(entrees)

    brutes: list[dict[str, Any]] = []

    for exp in experiences:
        if exp.get("decision") != "promouvoir":
            continue
        exp_id = str(exp.get("id") or "")
        if not exp_id:
            avertissements.append("Expérience sans identifiant ignorée.")
            continue
        if exp_id in terminaux:
            continue

        try:
            cartouche, empreintes = _valider_experience_pour_promotion(exp, exp_id)
        except ErreurTrone as exc:
            avertissements.append(f"Expérience invalide ignorée ({exp_id}) : {exc.message}")
            continue

        champ_teste_sha = empreintes["champion"]
        chall_sha = empreintes["challenger"]

        if cartouche not in champions_cache and cartouche not in champions_erreurs:
            try:
                champions_cache[cartouche] = champion_actuel(cfg, cartouche)
            except ErreurTrone as exc:
                champions_erreurs[cartouche] = exc.message
                avertissements.append(exc.message)

        champ_teste_var = str(exp.get("champion") or "")
        chall_var = str(exp.get("challenger") or "")
        erreur_champion = champions_erreurs.get(cartouche)

        if erreur_champion is not None:
            champ_actuel_sha = ""
            champ_actuel_lib = "(champion invalide)"
            etat = "en_erreur"
            peut_promouvoir = False
            erreur_precedente: str | None = erreur_champion
        else:
            champ_actuel_info = champions_cache[cartouche]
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
            peut_promouvoir = etat in {"a_decider", "en_erreur"}
            erreur_precedente = echecs.get(exp_id) if etat == "en_erreur" else None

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
                "peut_promouvoir": peut_promouvoir,
                "erreur_precedente": erreur_precedente,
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
    return cartes, list(dict.fromkeys(avertissements))


def file_approbation(cfg: Config) -> list[Carte]:
    """Construit la file d'approbation triée par termine_le décroissant."""
    cartes, _avertissements = file_approbation_avec_avertissements(cfg)
    return cartes


def compteur_par_cartouche(cartes: list[Carte]) -> dict[str, int]:
    """Compte le nombre de cartes en attente par cartouche."""
    compteur: dict[str, int] = {}
    for carte in cartes:
        compteur[carte.cartouche] = compteur.get(carte.cartouche, 0) + 1
    return compteur


def _verifier_registre_sain(cfg: Config) -> Registre:
    problemes_git = verifier_depot_git_registre(cfg.archives)
    if problemes_git:
        raise ErreurTrone(
            "REGISTRE_INVALIDE",
            problemes_git[0],
            {"problemes": problemes_git},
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
        verdict_fichier = dossier / "verdict.json"
        cartouche, empreintes = _valider_experience_pour_promotion(exp, ident)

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
            etat_rest = "champion restauré" if restaure else "échec de restauration du champion"
            raise ErreurTrone(
                "ECHEC_REGISTRE",
                f"Échec d'écriture au registre après promotion ; {etat_rest} : {exc}",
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


def classer_deja_champions(cfg: Config) -> int:
    """Classe en une fois toutes les cartes `deja_champion` (une entrée refus par carte)."""
    with verrou_exclusif(
        cfg.verrou_archives,
        bloquant=False,
        message_occupe="Une opération sur les Archives est déjà en cours.",
    ):
        registre = _verifier_registre_sain(cfg)
        cartes, _avertissements = file_approbation_avec_avertissements(cfg)
        cibles = [c for c in cartes if c.etat == "deja_champion"]
        classees = 0
        for carte in cibles:
            ident = valider_ident(carte.id, nom_objet="identifiant d'expérience")
            if registre.contient(_id_promotion(ident)) or registre.contient(_id_refus(ident)):
                continue
            entree = registre.ajouter_si_absent(
                type="decision",
                id=_id_refus(ident),
                objet=f"Refus {carte.cartouche} ({ident}) : déjà champion",
                empreintes={
                    "champion": carte.champion_teste_empreinte,
                    "challenger": carte.challenger_empreinte,
                },
                origine="trone",
                donnees={
                    "experience": ident,
                    "cartouche": carte.cartouche,
                    "decision": "refuser",
                    "motif": "déjà champion",
                },
            )
            if entree is not None:
                classees += 1
                journaliser_vigie(
                    cfg.labo,
                    type_evenement="decision",
                    resume=f"Refus {carte.cartouche} ({ident})",
                    detail="déjà champion",
                    statut="refuse",
                )
        return classees


def verifier_promotion(cfg: Config, ident: str) -> dict[str, Any]:
    """Vérifie la cohérence anti-transplantation puis la signature SSH forge-trone d'une promotion."""
    ident = valider_ident(ident, nom_objet="identifiant d'expérience")
    if not cfg.principal or not cfg.cle_publique:
        raise ErreurTrone(
            "CONFIG_INVALIDE",
            "principal et cle_publique doivent être configurés pour vérifier une promotion.",
        )
    cle_fp_cfg = empreinte_cle_publique(cfg.cle_publique)

    registre = _verifier_registre_sain(cfg)
    cible = _id_promotion(ident)
    correspondances = [e for e in registre.entrees() if e.get("id") == cible]
    if not correspondances:
        raise ErreurTrone(
            "PROMOTION_INTROUVABLE",
            f"Aucune entrée de promotion trouvée au registre pour {ident}.",
        )
    if len(correspondances) > 1:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            f"Plusieurs entrées de promotion portent l'identifiant {cible}.",
        )
    entree = correspondances[0]

    if entree.get("type") != "promotion":
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            f"Type d'entrée invalide pour {cible} : {entree.get('type')!r} (attendu 'promotion').",
        )
    if entree.get("id") != cible:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            f"Identifiant d'entrée incohérent : {entree.get('id')!r} != {cible!r}.",
        )

    donnees = entree.get("donnees")
    if not isinstance(donnees, dict):
        raise ErreurTrone("SIGNATURE_INVALIDE", "Entrée de promotion sans champ donnees.")

    if donnees.get("namespace") != NAMESPACE_TRONE:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            f"Namespace invalide : {donnees.get('namespace')!r} (attendu {NAMESPACE_TRONE!r}).",
        )
    if donnees.get("principal") != cfg.principal:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            f"Principal incohérent avec la configuration : {donnees.get('principal')!r}.",
        )
    if donnees.get("cle_empreinte") != cle_fp_cfg:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            "Empreinte de clé publique incohérente avec la configuration.",
        )

    decision_signee = donnees.get("decision_signee")
    signature = donnees.get("signature")
    if not isinstance(decision_signee, dict) or not isinstance(signature, str) or not signature:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            "Entrée de promotion incomplète (decision_signee ou signature manquante).",
        )

    schema_version = decision_signee.get("schema_version")
    if type(schema_version) is not int or schema_version != 1:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            f"schema_version invalide dans decision_signee : {schema_version!r}.",
        )
    if decision_signee.get("experience") != ident:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            f"Expérience signée incohérente ({decision_signee.get('experience')!r} != {ident!r}).",
        )
    if decision_signee.get("decision") != "promouvoir":
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            f"Décision signée invalide : {decision_signee.get('decision')!r}.",
        )
    cartouche_signee = decision_signee.get("cartouche")
    if not isinstance(cartouche_signee, str) or not cartouche_signee.strip():
        raise ErreurTrone("SIGNATURE_INVALIDE", "Cartouche absente dans decision_signee.")
    try:
        valider_ident(cartouche_signee, nom_objet="cartouche signée")
    except ErreurTrone as exc:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE", f"Cartouche invalide dans decision_signee : {cartouche_signee!r}"
        ) from exc

    for cle_ds in (
        "champion_empreinte",
        "challenger_empreinte",
        "epreuve_empreinte",
        "tests_empreinte",
    ):
        if not est_sha40(decision_signee.get(cle_ds)):
            raise ErreurTrone(
                "SIGNATURE_INVALIDE",
                f"Champ {cle_ds!r} invalide (SHA-40 attendu) dans decision_signee.",
            )
    verdict_sha256 = decision_signee.get("verdict_sha256")
    if not isinstance(verdict_sha256, str) or not _RE_SHA256.fullmatch(verdict_sha256):
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            "Champ 'verdict_sha256' invalide (SHA-256 attendu) dans decision_signee.",
        )

    entree_empreintes = entree.get("empreintes")
    empreintes_attendues = {
        "champion": decision_signee["champion_empreinte"],
        "challenger": decision_signee["challenger_empreinte"],
        "epreuve": decision_signee["epreuve_empreinte"],
        "tests": decision_signee["tests_empreinte"],
        "verdict_sha256": verdict_sha256,
    }
    if not isinstance(entree_empreintes, dict) or entree_empreintes != empreintes_attendues:
        raise ErreurTrone(
            "SIGNATURE_INVALIDE",
            "Les empreintes de l'entrée ne correspondent pas exactement à decision_signee.",
        )

    ts_utc = decision_signee.get("ts_utc")
    if not isinstance(ts_utc, str) or not ts_utc.strip():
        raise ErreurTrone("SIGNATURE_INVALIDE", "Horodatage ts_utc absent dans decision_signee.")
    verify_time = formater_verify_time(ts_utc)
    payload = json_canonique(decision_signee)

    valide, message = verifier_signature(
        payload,
        signature,
        principal=cfg.principal,
        cle_publique=cfg.cle_publique,
        namespace=NAMESPACE_TRONE,
        verify_time=verify_time,
    )
    return {
        "id": ident,
        "valide": valide,
        "principal": cfg.principal,
        "namespace": NAMESPACE_TRONE,
        "ts_utc": ts_utc,
        "cle_empreinte": cle_fp_cfg,
        "message": message,
        "decision_signee": decision_signee,
    }
