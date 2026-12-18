# Trône de la Forge

Application de pilotage de la Forge, l'atelier IA de Massi : file d'approbation, avancement, ordres,
catalogue, Archives, et l'assistant. Conception : `hub/conception/2026-12-18-trone-v0.md`.

## Architecture

- `src/trone/noyau/` : logique métier autonome (sans dépendance web), exposée via la façade `trone.noyau` (tous les retours sont sérialisables en JSON, `VERSION_API = 1`, erreurs typées `ErreurTrone(code, message, details)`).
- `src/trone/__main__.py` : commande CLI `trone`.
- `src/trone/web/` : interface web et API HTTP (partie 2).

## Configuration

Fichier par défaut : `~/.labo-ia/trone/config.toml` (surcharge possible via la variable d'environnement `TRONE_CONFIG`).

```toml
[chemins]
labo = "~/.labo-ia"
hub = "~/Desktop/hub"
archives = "~/Desktop/archives"
depot_banc = "~/Desktop/banc"
hub_mcp = "~/Desktop/hub-mcp"

[serveur]
adresse = "127.0.0.1"
port = 8766

[signature]
cle_publique = "ecdsa-sha2-nistp384 ..."
principal = "massi@..."
signataire = "~/.local/bin/forge-signer"
delai_signature = 60

[depots_connus]
veille-ia = "~/Desktop/veille-ia"

[binaires]
banc = "banc"
veille-vps = "veille-vps"
archives = "archives"
```

## Commande `trone`

```sh
trone start                         # Démarre le serveur sur 127.0.0.1:8766 et ouvre Chrome
trone status                        # Indique si le serveur est en marche
trone stop                          # Arrête le serveur enregistré dans serveur.pid
trone verifier-promotion <id>       # Vérifie la signature SSH forge-trone au registre
```
