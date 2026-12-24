"""Configuration du Trône de la Forge (~/.labo-ia/trone/config.toml)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .erreurs import ErreurTrone

ADRESSE_DEFAUT = "127.0.0.1"
PORT_DEFAUT = 8766
DELAI_SIGNATURE_DEFAUT = 60

DEPOTS_FORGE_DEFAUT: tuple[str, ...] = (
    "banc",
    "calculateur",
    "enclume",
    "archives",
    "livre",
    "trone",
    "veille-ia",
    "labo-moniteur",
    "hub-mcp",
)


def _chemin(valeur: str | Path) -> Path:
    return Path(valeur).expanduser()


def _dossier_labo_defaut() -> Path:
    env = os.environ.get("LABO_IA_DIR", "").strip()
    return _chemin(env) if env else Path.home() / ".labo-ia"


def _binaires_defaut() -> dict[str, str]:
    return {
        "banc": "banc",
        "veille-vps": "veille-vps",
        "archives": "archives",
    }


def _detecter_signature_depuis_allowed_signers(archives: Path) -> tuple[str, str]:
    """Tente de détecter (principal, cle_publique) depuis archives/allowed_signers."""
    fichier = archives / "allowed_signers"
    if not fichier.is_file():
        return "", ""
    try:
        lignes = fichier.read_text(encoding="utf-8").splitlines()
    except OSError:
        return "", ""
    candidat_secours: tuple[str, str] | None = None
    for brute in lignes:
        ligne = brute.strip()
        if not ligne or ligne.startswith("#"):
            continue
        parties = ligne.split()
        if len(parties) < 3:
            continue
        principal = parties[0]
        # Si le 2e champ contient des options (ex. namespaces="..."), la clé commence en index 2
        idx_cle = 2 if ("=" in parties[1] or "," in parties[1]) else 1
        if len(parties) <= idx_cle + 1:
            continue
        cle_pub = " ".join(parties[idx_cle : idx_cle + 2])
        if "forge-trone" in parties[1]:
            return principal, cle_pub
        if candidat_secours is None:
            candidat_secours = (principal, cle_pub)
    return candidat_secours or ("", "")


def _est_depot_git(chemin: Path) -> bool:
    return chemin.is_dir() and (chemin / ".git").exists()


def _detecter_depots_forge_defaut(hub: Path) -> dict[str, Path]:
    """Détecte les dépôts de code Git de la Forge présents à côté du hub (jamais `hub`)."""
    parent = hub.parent
    resultat: dict[str, Path] = {}
    for nom in DEPOTS_FORGE_DEFAUT:
        candidat = parent / nom
        if _est_depot_git(candidat):
            resultat[nom] = candidat
    return resultat


@dataclass(frozen=True)
class Config:
    """Configuration complète du noyau du Trône."""

    labo: Path = field(default_factory=_dossier_labo_defaut)
    hub: Path = field(default_factory=lambda: Path.home() / "Desktop" / "hub")
    archives: Path = field(default_factory=lambda: Path.home() / "Desktop" / "archives")
    depot_banc: Path = field(default_factory=lambda: Path.home() / "Desktop" / "banc")
    hub_mcp: Path = field(default_factory=lambda: Path.home() / "Desktop" / "hub-mcp")
    atelier: Path = field(default_factory=lambda: Path.home() / "Desktop" / "atelier" / "src")
    assistant: Path = field(default_factory=lambda: Path.home() / "Desktop" / "assistant" / "src")
    adresse: str = ADRESSE_DEFAUT
    port: int = PORT_DEFAUT
    cle_publique: str = ""
    principal: str = ""
    signataire: Path = field(
        default_factory=lambda: Path.home() / ".local" / "bin" / "forge-signer"
    )
    depots_connus: dict[str, Path] = field(default_factory=dict)
    binaires: dict[str, str] = field(default_factory=_binaires_defaut)
    delai_signature: int = DELAI_SIGNATURE_DEFAUT

    def __post_init__(self) -> None:
        if not isinstance(self.adresse, str) or self.adresse != ADRESSE_DEFAUT:
            raise ErreurTrone(
                "CONFIG_INVALIDE",
                f"Adresse d'écoute non autorisée en v0 : {self.adresse!r} "
                f"(seule {ADRESSE_DEFAUT!r} est autorisée).",
            )

    @property
    def dossier_trone(self) -> Path:
        return self.labo / "trone"

    @property
    def registre_chemin(self) -> Path:
        return self.archives / "registre" / "registre.jsonl"

    @property
    def champions_dossier(self) -> Path:
        return self.labo / "banc" / "champions"

    @property
    def experiences_dossier(self) -> Path:
        return self.labo / "banc" / "experiences"

    @property
    def ordres_dossier(self) -> Path:
        return self.dossier_trone / "ordres"

    @property
    def incidents_dossier(self) -> Path:
        return self.dossier_trone / "incidents"

    @property
    def idees_chemin(self) -> Path:
        return self.dossier_trone / "idees.jsonl"

    @property
    def etat_chemin(self) -> Path:
        return self.dossier_trone / "etat.json"

    @property
    def serveur_pid_chemin(self) -> Path:
        return self.dossier_trone / "serveur.pid"

    @property
    def verrou_mutations(self) -> Path:
        return self.dossier_trone / "mutations.lock"

    @property
    def verrou_archives(self) -> Path:
        return self.dossier_trone / "archives.lock"

    @property
    def atelier_config_chemin(self) -> Path:
        return self.labo / "atelier" / "config.toml"

    @property
    def atelier_depots_chemin(self) -> Path:
        return self.labo / "atelier" / "depots.toml"

    @property
    def assistant_dossier(self) -> Path:
        return self.labo / "assistant"

    @property
    def assistant_config_chemin(self) -> Path:
        return self.assistant_dossier / "config.toml"

    @property
    def reservations_propositions_dossier(self) -> Path:
        return self.dossier_trone / "propositions_reservations"

    @property
    def url_base(self) -> str:
        return f"http://{self.adresse}:{self.port}"

    def chemins_manquants(self) -> list[str]:
        """Retourne des avertissements lisibles pour chaque chemin indispensable introuvable."""
        avertissements: list[str] = []
        controles = (
            ("hub", self.hub),
            ("archives", self.archives),
            ("depot_banc", self.depot_banc),
            ("hub_mcp", self.hub_mcp),
        )
        for nom, chemin in controles:
            if not chemin.is_dir():
                avertissements.append(f"{nom} introuvable : {chemin}")
        for nom, chemin in sorted(self.depots_connus.items()):
            if not chemin.is_dir():
                avertissements.append(f"dépôt connu {nom!r} introuvable : {chemin}")
        return avertissements

    def to_dict(self) -> dict[str, Any]:
        return {
            "labo": str(self.labo),
            "hub": str(self.hub),
            "archives": str(self.archives),
            "depot_banc": str(self.depot_banc),
            "hub_mcp": str(self.hub_mcp),
            "atelier": str(self.atelier),
            "assistant": str(self.assistant),
            "adresse": self.adresse,
            "port": self.port,
            "cle_publique": self.cle_publique,
            "principal": self.principal,
            "signataire": str(self.signataire),
            "depots_connus": {k: str(v) for k, v in sorted(self.depots_connus.items())},
            "binaires": dict(self.binaires),
            "delai_signature": self.delai_signature,
        }


def _lire_cle(donnees: dict[str, Any], section: str, cle: str, defaut: Any = None) -> Any:
    bloc = donnees.get(section)
    if isinstance(bloc, dict) and cle in bloc:
        return bloc[cle]
    if cle in donnees:
        return donnees[cle]
    return defaut


def charger_config(chemin: Path | None = None) -> Config:
    """Charge la configuration depuis TRONE_CONFIG ou ~/.labo-ia/trone/config.toml."""
    labo_defaut = _dossier_labo_defaut()
    if chemin is None:
        env_cfg = os.environ.get("TRONE_CONFIG", "").strip()
        fichier = _chemin(env_cfg) if env_cfg else labo_defaut / "trone" / "config.toml"
    else:
        fichier = _chemin(chemin)

    donnees: dict[str, Any] = {}
    if fichier.is_file():
        try:
            with fichier.open("rb") as flux:
                donnees = tomllib.load(flux)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ErreurTrone(
                "CONFIG_INVALIDE",
                f"Impossible de lire la configuration {fichier} : {exc}",
            ) from exc

    bureau = Path.home() / "Desktop"
    labo = _chemin(_lire_cle(donnees, "chemins", "labo", labo_defaut))
    hub = _chemin(_lire_cle(donnees, "chemins", "hub", bureau / "hub"))
    archives = _chemin(_lire_cle(donnees, "chemins", "archives", bureau / "archives"))
    depot_banc = _chemin(_lire_cle(donnees, "chemins", "depot_banc", bureau / "banc"))
    hub_mcp = _chemin(_lire_cle(donnees, "chemins", "hub_mcp", bureau / "hub-mcp"))
    atelier = _chemin(_lire_cle(donnees, "chemins", "atelier", bureau / "atelier" / "src"))
    assistant = _chemin(_lire_cle(donnees, "chemins", "assistant", bureau / "assistant" / "src"))

    adresse_brute = _lire_cle(donnees, "serveur", "adresse", ADRESSE_DEFAUT)
    if not isinstance(adresse_brute, str) or adresse_brute.strip() != ADRESSE_DEFAUT:
        raise ErreurTrone(
            "CONFIG_INVALIDE",
            f"Adresse d'écoute non autorisée en v0 : {adresse_brute!r} "
            f"(seule {ADRESSE_DEFAUT!r} est autorisée).",
        )
    adresse = ADRESSE_DEFAUT
    port_brut = _lire_cle(donnees, "serveur", "port", PORT_DEFAUT)
    if isinstance(port_brut, bool) or not isinstance(port_brut, int) or not (1 <= port_brut <= 65535):
        raise ErreurTrone("CONFIG_INVALIDE", f"Port invalide : {port_brut!r}")

    delai_brut = _lire_cle(donnees, "signature", "delai_signature", DELAI_SIGNATURE_DEFAUT)
    if isinstance(delai_brut, bool) or not isinstance(delai_brut, int) or delai_brut < 1:
        raise ErreurTrone("CONFIG_INVALIDE", f"Délai de signature invalide : {delai_brut!r}")

    principal_det, cle_det = _detecter_signature_depuis_allowed_signers(archives)
    cle_publique = str(_lire_cle(donnees, "signature", "cle_publique", cle_det)).strip()
    principal = str(_lire_cle(donnees, "signature", "principal", principal_det)).strip()
    signataire = _chemin(
        _lire_cle(donnees, "signature", "signataire", Path.home() / ".local" / "bin" / "forge-signer")
    )

    depots_raw = donnees.get("depots_connus")
    if isinstance(depots_raw, dict):
        depots_connus = {
            str(nom): _chemin(str(val))
            for nom, val in depots_raw.items()
            if isinstance(val, str) and val.strip()
        }
    else:
        depots_connus = _detecter_depots_forge_defaut(hub)

    binaires = _binaires_defaut()
    binaires_raw = donnees.get("binaires")
    if isinstance(binaires_raw, dict):
        for cle_norm, alias in (
            ("banc", ("banc",)),
            ("veille-vps", ("veille-vps", "veille_vps")),
            ("archives", ("archives",)),
        ):
            for nom_cle in alias:
                if nom_cle in binaires_raw and isinstance(binaires_raw[nom_cle], str):
                    val = binaires_raw[nom_cle].strip()
                    if val:
                        binaires[cle_norm] = str(_chemin(val)) if val.startswith("~") else val

    return Config(
        labo=labo,
        hub=hub,
        archives=archives,
        depot_banc=depot_banc,
        hub_mcp=hub_mcp,
        atelier=atelier,
        assistant=assistant,
        adresse=adresse,
        port=port_brut,
        cle_publique=cle_publique,
        principal=principal,
        signataire=signataire,
        depots_connus=depots_connus,
        binaires=binaires,
        delai_signature=delai_brut,
    )
