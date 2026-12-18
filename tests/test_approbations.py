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


def test_champion_corrompu_carte_en_erreur_et_promotion_refusee_avant_signature(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]

    cfg.champions_dossier.mkdir(parents=True, exist_ok=True)
    (cfg.champions_dossier / "tests-python.toml").write_text("variante = [cassé\n", encoding="utf-8")
    creer_experience(
        env_trone["labo"],
        "exp-champ-corrompu",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )

    from trone import noyau

    cartes = file_approbation(cfg)
    assert len(cartes) == 1
    assert cartes[0].id == "exp-champ-corrompu"
    assert cartes[0].etat == "en_erreur"
    assert cartes[0].peut_promouvoir is False
    assert cartes[0].erreur_precedente is not None

    etat = noyau.etat(cfg)
    assert any("tests-python" in a for a in etat["avertissements"])

    espion = _SignataireEspion()
    with pytest.raises(ErreurTrone) as exc:
        promouvoir(cfg, "exp-champ-corrompu", champion_attendu=v1, signataire=espion)
    assert exc.value.code == "CHAMPION_INVALIDE"
    assert espion.appels == 0


def test_promouvoir_valide_statut_et_quatre_empreintes_sha40_avant_signature(
    env_trone: dict[str, Any],
) -> None:
    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    _ecrire_champion(cfg, "tests-python", depot, v1)

    # 1. statut != "terminee"
    creer_experience(
        env_trone["labo"],
        "exp-non-terminee",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        statut="en_cours",
    )
    # 2. empreinte epreuve absente / tests trop courte
    d_bad = creer_experience(
        env_trone["labo"],
        "exp-empreintes-ko",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        epreuve_sha="abc1234",
        tests_sha="def5678",
    )
    # 3. empreinte champion courte
    creer_experience(
        env_trone["labo"],
        "exp-champ-court",
        champion_depot=depot,
        champion_sha=v1[:10],
        challenger_depot=depot,
        challenger_sha=v2,
    )
    # 4. empreinte epreuve totalement absente du dict
    meta_ep = json.loads((d_bad / "experience.json").read_text(encoding="utf-8"))
    meta_ep["empreintes"].pop("epreuve", None)
    (d_bad / "experience.json").write_text(json.dumps(meta_ep), encoding="utf-8")

    espion = _SignataireEspion()
    for ident in ("exp-non-terminee", "exp-empreintes-ko", "exp-champ-court"):
        with pytest.raises(ErreurTrone) as exc:
            promouvoir(cfg, ident, champion_attendu=v1, signataire=espion)
        assert exc.value.code == "EXPERIENCE_INVALIDE", ident
    assert espion.appels == 0

    # Expériences invalides -> pas de disparition silencieuse : avertissements visibles dans etat()
    from trone import noyau

    etat = noyau.etat(cfg)
    assert etat["approbations"]["cartes"] == []
    averts = "\n".join(etat["avertissements"])
    assert "exp-non-terminee" in averts
    assert "exp-empreintes-ko" in averts
    assert "exp-champ-court" in averts


def test_echec_registre_message_fidele_si_restauration_echoue(
    env_trone: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from trone.noyau import approbations as mod_approb

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    _ecrire_champion(cfg, "tests-python", depot, v1)
    creer_experience(
        env_trone["labo"],
        "exp-rest-ko",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    signataire = SignataireCleFichier(env_trone["cle_privee"])

    def _echec_ajout(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise OSError("Disque plein")

    monkeypatch.setattr(Registre, "ajouter_si_absent", _echec_ajout)
    monkeypatch.setattr(mod_approb, "_restaurer_champion", lambda _p, _c: False)

    with pytest.raises(ErreurTrone) as exc:
        promouvoir(cfg, "exp-rest-ko", champion_attendu=v1, signataire=signataire)
    assert exc.value.code == "ECHEC_REGISTRE"
    assert exc.value.details["restauration_reussie"] is False
    assert "champion restauré" not in exc.value.message.lower()
    assert "restauration" in exc.value.message.lower()


def test_file_approbation_registre_illisible_avertit_et_aucune_carte_promouvable(
    env_trone: dict[str, Any],
) -> None:
    from trone import noyau

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    creer_experience(
        env_trone["labo"],
        "exp-reg-err",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    # Corrompt le registre
    cfg.registre_chemin.write_text("{json cassé\n", encoding="utf-8")

    cartes = file_approbation(cfg)
    assert not any(c.peut_promouvoir for c in cartes)
    assert cartes == []

    etat = noyau.etat(cfg)
    assert etat["approbations"]["cartes"] == []
    assert any("registre" in a.lower() for a in etat["avertissements"])


def test_verifier_promotion_refuse_transplantation_et_alterations(
    env_trone: dict[str, Any],
) -> None:
    from archives.registre import json_canonique
    from trone.noyau.signature import empreinte_cle_publique

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    _ecrire_champion(cfg, "tests-python", depot, v1)
    creer_experience(
        env_trone["labo"],
        "exp-src-a",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        epreuve_sha=env_trone["epreuve_sha"],
    )
    signataire = SignataireCleFichier(env_trone["cle_privee"])
    res_a = promouvoir(cfg, "exp-src-a", champion_attendu=v1, signataire=signataire)
    entree_a = res_a["entree"]
    reg = Registre(cfg.registre_chemin)

    # 1. Transplantation : même decision_signee + signature valides de A dans une entrée B
    reg.ajouter_si_absent(
        type="promotion",
        id="forge:promotion:exp-cible-b",
        objet="Transplantation",
        empreintes=dict(entree_a["empreintes"]),
        origine="trone",
        donnees=dict(entree_a["donnees"]),
    )
    with pytest.raises(ErreurTrone) as exc_transp:
        verifier_promotion(cfg, "exp-cible-b")
    assert exc_transp.value.code == "SIGNATURE_INVALIDE"

    # 2. Empreintes de l'entrée altérées (ne correspondent plus à decision_signee)
    signataire_git = SignataireCleFichier(env_trone["cle_privee"], namespace="git")
    cle_fp = empreinte_cle_publique(cfg.cle_publique)

    def _ajouter_cas(
        ident: str,
        *,
        type_entree: str = "promotion",
        namespace_entree: str = "forge-trone",
        principal_entree: str | None = None,
        cle_fp_entree: str | None = None,
        schema_version: Any = 1,
        decision: str = "promouvoir",
        empreintes_override: dict[str, Any] | None = None,
        signer_impl: Any = None,
    ) -> None:
        ds = {
            "schema_version": schema_version,
            "experience": ident,
            "cartouche": "tests-python",
            "decision": decision,
            "champion_empreinte": v1,
            "challenger_empreinte": v2,
            "epreuve_empreinte": env_trone["epreuve_sha"],
            "tests_empreinte": v2,
            "verdict_sha256": "a" * 64,
            "ts_utc": "2026-12-18T03:00:00Z",
        }
        sig = (signer_impl or signataire).signer(json_canonique(ds))
        emp = (
            empreintes_override
            if empreintes_override is not None
            else {
                "champion": v1,
                "challenger": v2,
                "epreuve": env_trone["epreuve_sha"],
                "tests": v2,
                "verdict_sha256": "a" * 64,
            }
        )
        reg.ajouter_si_absent(
            type=type_entree,
            id=f"forge:promotion:{ident}",
            objet=f"Cas {ident}",
            empreintes=emp,
            origine="trone",
            donnees={
                "decision_signee": ds,
                "signature": sig,
                "principal": principal_entree if principal_entree is not None else cfg.principal,
                "cle_empreinte": cle_fp_entree if cle_fp_entree is not None else cle_fp,
                "namespace": namespace_entree,
            },
        )

    # 2a. type != "promotion"
    _ajouter_cas("exp-bad-type", type_entree="decision")
    # 2b. namespace != "forge-trone" (même signé validement sous namespace "git")
    _ajouter_cas("exp-bad-ns", namespace_entree="git", signer_impl=signataire_git)
    # 2c. principal != cfg.principal
    _ajouter_cas("exp-bad-princ", principal_entree="autre@forge.local")
    # 2d. cle_empreinte != empreinte(cfg.cle_publique)
    _ajouter_cas("exp-bad-fp", cle_fp_entree="SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    # 2e. schema_version != 1
    _ajouter_cas("exp-bad-schema", schema_version=2)
    # 2f. decision != "promouvoir"
    _ajouter_cas("exp-bad-decision", decision="rejeter")
    # 2g. empreintes de l'entrée différentes de decision_signee
    _ajouter_cas(
        "exp-bad-emp",
        empreintes_override={
            "champion": v1,
            "challenger": env_trone["sha_v3"],
            "epreuve": env_trone["epreuve_sha"],
            "tests": v2,
            "verdict_sha256": "a" * 64,
        },
    )

    for mauvais_id in (
        "exp-bad-type",
        "exp-bad-ns",
        "exp-bad-princ",
        "exp-bad-fp",
        "exp-bad-schema",
        "exp-bad-decision",
        "exp-bad-emp",
    ):
        with pytest.raises(ErreurTrone) as exc:
            verifier_promotion(cfg, mauvais_id)
        assert exc.value.code == "SIGNATURE_INVALIDE", mauvais_id


def test_promouvoir_refuse_archives_sans_git_sans_head_ou_registre_non_suivi(
    env_trone: dict[str, Any], tmp_path: Path
) -> None:
    from dataclasses import replace
    from tests.conftest import git

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2 = env_trone["sha_v1"], env_trone["sha_v2"]
    _ecrire_champion(cfg, "tests-python", depot, v1)
    creer_experience(
        env_trone["labo"],
        "exp-git-preflight",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
    )
    espion = _SignataireEspion()

    # 1. Simple dossier sans .git
    arch_sans_git = tmp_path / "arch-sans-git"
    (arch_sans_git / "registre").mkdir(parents=True)
    (arch_sans_git / "registre" / "registre.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ErreurTrone) as exc1:
        promouvoir(replace(cfg, archives=arch_sans_git), "exp-git-preflight", champion_attendu=v1, signataire=espion)
    assert exc1.value.code == "REGISTRE_INVALIDE"

    # 2. Dépôt git initialisé mais sans HEAD (aucun commit)
    arch_sans_head = tmp_path / "arch-sans-head"
    (arch_sans_head / "registre").mkdir(parents=True)
    (arch_sans_head / "registre" / "registre.jsonl").write_text("", encoding="utf-8")
    git(arch_sans_head, "init", "-b", "main")
    with pytest.raises(ErreurTrone) as exc2:
        promouvoir(replace(cfg, archives=arch_sans_head), "exp-git-preflight", champion_attendu=v1, signataire=espion)
    assert exc2.value.code == "REGISTRE_INVALIDE"

    # 3. Dépôt git avec HEAD mais registre/registre.jsonl non suivi
    arch_non_suivi = tmp_path / "arch-non-suivi"
    (arch_non_suivi / "registre").mkdir(parents=True)
    (arch_non_suivi / "README.md").write_text("# test\n", encoding="utf-8")
    git(arch_non_suivi, "init", "-b", "main")
    git(arch_non_suivi, "config", "user.name", "Test")
    git(arch_non_suivi, "config", "user.email", "test@trone.local")
    git(arch_non_suivi, "config", "commit.gpgsign", "false")
    git(arch_non_suivi, "add", "README.md")
    git(arch_non_suivi, "commit", "-m", "Init sans registre")
    (arch_non_suivi / "registre" / "registre.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ErreurTrone) as exc3:
        promouvoir(replace(cfg, archives=arch_non_suivi), "exp-git-preflight", champion_attendu=v1, signataire=espion)
    assert exc3.value.code == "REGISTRE_INVALIDE"

    assert espion.appels == 0


def test_classer_deja_champions_classe_toutes_les_cartes_deja_champion(
    env_trone: dict[str, Any],
) -> None:
    from trone import noyau

    cfg = env_trone["cfg"]
    depot = env_trone["depot_cible"]
    v1, v2, v3 = env_trone["sha_v1"], env_trone["sha_v2"], env_trone["sha_v3"]

    _ecrire_champion(cfg, "tests-python", depot, v2, experience="exp-deja-1")

    creer_experience(
        env_trone["labo"],
        "exp-deja-1",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T01:00:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-deja-2",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v2,
        termine_le="2026-12-18T01:15:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-a-decider",
        champion_depot=depot,
        champion_sha=v2,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T02:00:00+01:00",
    )
    creer_experience(
        env_trone["labo"],
        "exp-obsolete",
        champion_depot=depot,
        champion_sha=v1,
        challenger_depot=depot,
        challenger_sha=v3,
        termine_le="2026-12-18T01:30:00+01:00",
    )

    nb = noyau.classer_deja_champions(cfg)
    assert nb == 2

    # Une entrée refus (motif "déjà champion") par carte classée
    reg = Registre(cfg.registre_chemin)
    par_id = {e["id"]: e for e in reg.entrees()}
    for ident in ("exp-deja-1", "exp-deja-2"):
        entree = par_id[f"forge:decision:refus-{ident}"]
        assert entree["type"] == "decision"
        assert entree["donnees"]["decision"] == "refuser"
        assert entree["donnees"]["motif"] == "déjà champion"

    # Les cartes à décider et obsolètes restent dans la file
    restantes = {c.id for c in file_approbation(cfg)}
    assert restantes == {"exp-a-decider", "exp-obsolete"}

    # Second appel : plus rien à classer -> 0
    assert noyau.classer_deja_champions(cfg) == 0

