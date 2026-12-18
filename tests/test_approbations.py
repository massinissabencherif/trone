"""Tests TDD pour trone.noyau.approbations."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from archives.registre import Registre

from tests.conftest import creer_experience
from trone.noyau.approbations import (
    Carte,
    compteur_par_cartouche,
    file_approbation,
    promouvoir,
    refuser,
    verifier_promotion,
)
from trone.noyau.erreurs import ErreurTrone
from trone.noyau.signature import SignataireCleFichier


class _SignataireEspion:
    """Enregistre les appels et lève si on ne s'attend pas à être appelé."""

    def __init__(self, *, lever: ErreurTrone | None = None, delai: float = 0.0, delegue: Any = None) -> None:
        self.appels = 0
        self.lever = lever
        self.delai = delai
        self.delegue = delegue

    def signer(self, donnees: bytes) -> str:
        self.appels += 1
        if self.delai:
            time.sleep(self.delai)
        if self.lever is not None:
            raise self.lever
        assert self.delegue is not None
        return self.delegue.signer(donnees)


def _ecrire_champion(cfg: Any, cartouche: str, depot: Path, sha: str, experience: str = "") -> Path:
    cfg.champions_dossier.mkdir(parents=True, exist_ok=True)
    fichier = cfg.champions_dossier / f"{cartouche}.toml"
    fichier.write_text(
        f'variante = "{depot}@{sha}"\ndefini_le = "2026-12-18T00:00:00+01:00"\nexperience = "{experience}"\n',
        encoding="utf-8",
    )
    return fichier


def test_file_approbation_tous_les_etats_tri_et_compteur(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    labo = env_trone["labo"]
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    # Champion actuel = v2
    _ecrire_champion(cfg, "tests-python", depot, v2, experience="exp-deja")

    # 1. à décider (v2 -> v3), la plus récente
    creer_experience(
        labo, "exp-a-decider",
        champion_depot=depot, champion_sha=v2,
        challenger_depot=depot, challenger_sha=v3,
        termine_le="2026-12-18T03:00:00+01:00",
        tests_du_challenger=True,
    )
    # 2. obsolète (v1 -> v3 alors que champion actuel = v2)
    creer_experience(
        labo, "exp-obsolete",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v3,
        termine_le="2026-12-18T02:00:00+01:00",
    )
    # 3. déjà champion (v1 -> v2 alors que champion actuel = v2)
    creer_experience(
        labo, "exp-deja",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v2,
        termine_le="2026-12-18T01:30:00+01:00",
    )
    # 4. en erreur (v2 -> v3 avec entrée non terminale echec-promotion au registre)
    creer_experience(
        labo, "exp-en-erreur",
        champion_depot=depot, champion_sha=v2,
        challenger_depot=depot, challenger_sha=v3,
        termine_le="2026-12-18T02:30:00+01:00",
    )
    reg = Registre(cfg.registre_chemin)
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:echec-promotion-exp-en-erreur-20261218023500",
        objet="Échec technique",
        empreintes={},
        origine="trone",
        donnees={"erreur": "disque plein"},
    )
    # 5. verdict != promouvoir -> exclue
    creer_experience(
        labo, "exp-rejetee",
        champion_depot=depot, champion_sha=v2,
        challenger_depot=depot, challenger_sha=v3,
        decision="rejeter",
        termine_le="2026-12-18T03:30:00+01:00",
    )
    # 6. déjà refusée (terminale) -> exclue
    creer_experience(
        labo, "exp-refusee",
        champion_depot=depot, champion_sha=v2,
        challenger_depot=depot, challenger_sha=v3,
        termine_le="2026-12-18T03:20:00+01:00",
    )
    reg.ajouter_si_absent(
        type="decision",
        id="forge:decision:refus-exp-refusee",
        objet="Refus",
        empreintes={},
        origine="trone",
        donnees={"decision": "refuser"},
    )

    cartes = file_approbation(cfg)
    assert all(isinstance(c, Carte) for c in cartes)
    assert [c.id for c in cartes] == ["exp-a-decider", "exp-en-erreur", "exp-obsolete", "exp-deja"]
    par_id = {c.id: c for c in cartes}
    assert par_id["exp-a-decider"].etat == "a_decider"
    assert par_id["exp-a-decider"].tests_du_challenger is True
    assert par_id["exp-a-decider"].peut_promouvoir is True
    assert par_id["exp-a-decider"].rang_cartouche == 0
    assert par_id["exp-a-decider"].autres_sur_cartouche == 3
    assert par_id["exp-en-erreur"].etat == "en_erreur"
    assert par_id["exp-en-erreur"].peut_promouvoir is True
    assert par_id["exp-en-erreur"].erreur_precedente == "disque plein"
    assert par_id["exp-obsolete"].etat == "obsolete"
    assert par_id["exp-obsolete"].peut_promouvoir is False
    assert par_id["exp-deja"].etat == "deja_champion"
    assert par_id["exp-deja"].peut_promouvoir is False
    assert compteur_par_cartouche(cartes) == {"tests-python": 4}


def test_promouvoir_obsolete_refuse_sans_demander_signature(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]
    _ecrire_champion(cfg, "tests-python", depot, v2)
    creer_experience(
        env_trone["labo"], "exp-obs",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v3,
    )
    espion = _SignataireEspion()
    with pytest.raises(ErreurTrone) as exc:
        promouvoir(cfg, "exp-obs", champion_attendu=v1, signataire=espion)
    assert exc.value.code == "CHAMPION_OBSOLETE"
    assert espion.appels == 0


def test_promouvoir_registre_illisible_refuse_avant_signature(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    _ecrire_champion(cfg, "tests-python", depot, v1)
    creer_experience(
        env_trone["labo"], "exp-reg-ko",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v2,
    )
    # Corrompt le registre
    cfg.registre_chemin.write_text("{ligne tronquee\n", encoding="utf-8")

    espion = _SignataireEspion()
    with pytest.raises(ErreurTrone) as exc:
        promouvoir(cfg, "exp-reg-ko", champion_attendu=v1, signataire=espion)
    assert exc.value.code == "REGISTRE_INVALIDE"
    assert espion.appels == 0


def test_promouvoir_signature_refusee_ne_change_rien(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    champ_path = _ecrire_champion(cfg, "tests-python", depot, v1)
    avant_toml = champ_path.read_text(encoding="utf-8")
    creer_experience(
        env_trone["labo"], "exp-sig-refus",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v2,
    )
    espion = _SignataireEspion(lever=ErreurTrone("SIGNATURE_REFUSEE", "Touch ID annulé"))
    with pytest.raises(ErreurTrone) as exc:
        promouvoir(cfg, "exp-sig-refus", champion_attendu=v1, signataire=espion)
    assert exc.value.code == "SIGNATURE_REFUSEE"
    assert champ_path.read_text(encoding="utf-8") == avant_toml
    assert Registre(cfg.registre_chemin).entrees() == []


def test_promouvoir_echec_registre_apres_banc_restaure_toml_et_ecrit_incident(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    champ_path = _ecrire_champion(cfg, "tests-python", depot, v1, experience="exp-initiale")
    avant_toml = champ_path.read_text(encoding="utf-8")
    creer_experience(
        env_trone["labo"], "exp-rollback",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v2,
    )
    signataire = SignataireCleFichier(env_trone["cle_privee"])

    def _echec_ajout(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise OSError("Disque plein simulé")

    monkeypatch.setattr(Registre, "ajouter_si_absent", _echec_ajout)

    with pytest.raises(ErreurTrone) as exc:
        promouvoir(cfg, "exp-rollback", champion_attendu=v1, signataire=signataire)
    assert exc.value.code == "ECHEC_REGISTRE"
    # Le .toml est restauré à l'identique
    assert champ_path.read_text(encoding="utf-8") == avant_toml
    # Un incident est écrit dans ~/.labo-ia/trone/incidents/
    incidents = list(cfg.incidents_dossier.glob("*.json"))
    assert len(incidents) == 1
    contenu_inc = json.loads(incidents[0].read_text(encoding="utf-8"))
    assert contenu_inc["experience"] == "exp-rollback"
    assert contenu_inc["restauration_reussie"] is True


def test_promouvoir_echec_registre_supprime_toml_si_absent_avant(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    champ_path = cfg.champions_dossier / "tests-python.toml"
    assert not champ_path.exists()
    creer_experience(
        env_trone["labo"], "exp-rollback-absent",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v2,
    )
    signataire = SignataireCleFichier(env_trone["cle_privee"])

    def _echec_ajout(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise ValueError("Registre cassé")

    monkeypatch.setattr(Registre, "ajouter_si_absent", _echec_ajout)
    with pytest.raises(ErreurTrone) as exc:
        promouvoir(cfg, "exp-rollback-absent", champion_attendu=v1, signataire=signataire)
    assert exc.value.code == "ECHEC_REGISTRE"
    assert not champ_path.exists()


def test_double_promotion_simultanee_une_seule_reussit(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    _ecrire_champion(cfg, "tests-python", depot, v1)
    creer_experience(
        env_trone["labo"], "exp-concurrence",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v2,
    )
    reel = SignataireCleFichier(env_trone["cle_privee"])
    barriere = threading.Event()

    class _SignataireLent:
        def signer(self, donnees: bytes) -> str:
            barriere.set()
            time.sleep(0.4)
            return reel.signer(donnees)

    resultats: list[Any] = []
    erreurs: list[ErreurTrone] = []

    def _t1() -> None:
        try:
            resultats.append(
                promouvoir(cfg, "exp-concurrence", champion_attendu=v1, signataire=_SignataireLent())
            )
        except ErreurTrone as exc:
            erreurs.append(exc)

    def _t2() -> None:
        barriere.wait(timeout=3)
        try:
            resultats.append(
                promouvoir(cfg, "exp-concurrence", champion_attendu=v1, signataire=reel)
            )
        except ErreurTrone as exc:
            erreurs.append(exc)

    t1 = threading.Thread(target=_t1)
    t2 = threading.Thread(target=_t2)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert len(resultats) == 1
    assert len(erreurs) == 1
    assert erreurs[0].code == "DEJA_EN_COURS"


def test_promouvoir_nominale_et_verifier_promotion_ed25519(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    _ecrire_champion(cfg, "tests-python", depot, v1)
    creer_experience(
        env_trone["labo"], "exp-ok-1",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v2,
        epreuve_sha=env_trone["epreuve_sha"],
    )
    signataire = SignataireCleFichier(env_trone["cle_privee"])
    res = promouvoir(cfg, "exp-ok-1", champion_attendu=v1, signataire=signataire)
    assert res["id"] == "exp-ok-1"
    assert res["entree"]["id"] == "forge:promotion:exp-ok-1"
    assert res["entree"]["donnees"]["namespace"] == "forge-trone"
    assert res["entree"]["donnees"]["principal"] == env_trone["principal"]

    # La carte quitte la file
    assert file_approbation(cfg) == []

    # Vérification cryptographique réelle avec ssh-keygen -Y verify -O verify-time=...
    verif = verifier_promotion(cfg, "exp-ok-1")
    assert verif["valide"] is True
    assert verif["principal"] == env_trone["principal"]
    assert verif["namespace"] == "forge-trone"

    # Journal Vigie écrit avec agent = trone
    journaux = list((cfg.labo / "journal").glob("*.jsonl"))
    assert len(journaux) == 1
    lignes = [json.loads(l) for l in journaux[0].read_text(encoding="utf-8").splitlines() if l.strip()]
    assert any(l["agent"] == "trone" and "exp-ok-1" in l["detail"] for l in lignes)


def test_refuser_enregistre_decision_terminale_sans_signature(env_trone: dict[str, Any]) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    creer_experience(
        env_trone["labo"], "exp-refus-1",
        champion_depot=depot, champion_sha=v1,
        challenger_depot=depot, challenger_sha=v2,
    )
    res = refuser(cfg, "exp-refus-1", motif="remplacée")
    assert res["entree"]["id"] == "forge:decision:refus-exp-refus-1"
    assert res["entree"]["donnees"]["motif"] == "remplacée"
    assert file_approbation(cfg) == []

    # Double refus interdit
    with pytest.raises(ErreurTrone) as exc:
        refuser(cfg, "exp-refus-1", motif="encore")
    assert exc.value.code == "DEJA_DECIDEE"
