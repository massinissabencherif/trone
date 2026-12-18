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
adresse = "127.0.0.1" # seule adresse autorisée en v0
port = 8766

[signature]
cle_publique = "ecdsa-sha2-nistp384 ..."
principal = "massi@..."
signataire = "~/.local/bin/forge-signer"
delai_signature = 60

[depots_connus]
# Facultatif : par défaut, le Trône détecte les dépôts Git de code de la Forge
# présents à côté du hub (banc, calculateur, enclume, archives, livre, trone,
# veille-ia, labo-moniteur, hub-mcp ; jamais hub). Cette section les remplace.
veille-ia = "~/Desktop/veille-ia"

[binaires]
banc = "banc"
veille-vps = "veille-vps"
archives = "archives"
```

## Utilisation

```sh
trone start                         # Démarre le serveur sur http://127.0.0.1:8766 et ouvre Chrome
trone start --no-open               # Démarre sans ouvrir Chrome
trone status                        # Indique si le serveur est en marche
trone stop                          # Arrête le serveur enregistré dans serveur.pid
trone verifier-promotion <id>       # Vérifie la signature SSH forge-trone au registre
```

### Interface web installable (Chrome / Dock)

1. Lancer `trone start` dans le terminal : Chrome s'ouvre sur `http://127.0.0.1:8766` (toujours `127.0.0.1`, jamais `localhost`).
2. Pour installer l'application dans le Dock : dans Chrome, cliquer sur l'icône d'installation dans la barre d'adresse (ou menu *Enregistrer et partager → Installer la page en tant qu'application…*).
3. Pour recevoir une alerte lorsqu'une nouvelle carte d'approbation apparaît (fenêtre ouverte) : cliquer sur **[Activer les notifications]** en haut à droite et autoriser les notifications dans Chrome.
4. Si l'application du Dock est ouverte alors que le serveur est arrêté, le service worker affiche la page de secours rappelant de lancer `trone start`.

### API JSON locale (`/api/…`, `version_api: 1`)

- `GET /api/sante` répond sans authentification (avec en-tête `Host: 127.0.0.1:8766` exact) avec `{"version_api": 1, "ok": true, "service": "trone", "instance": "<jeton>"}`.
- Les autres routes `/api/…` acceptent soit le navigateur (même origine + `Sec-Fetch-Site: same-origin` + `X-Trone-CSRF`), soit un client natif local via `Authorization: Bearer <jeton>` lu dans `~/.labo-ia/trone/jeton` (créé en mode `0600` au premier démarrage, refusé si un en-tête `Origin` est présent).
