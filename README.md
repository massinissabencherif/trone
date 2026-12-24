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
atelier = "~/Desktop/atelier/src"
assistant = "~/Desktop/assistant/src"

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

### Interface web installable (v0.2 — Chrome / Dock)

1. Lancer `trone start` dans le terminal : Chrome s'ouvre sur `http://127.0.0.1:8766` (toujours `127.0.0.1`, jamais `localhost`).
2. **Design v0.2** : en-tête sobre (`Trône`, horloge, Livre, notifications, `⌘K`), **anneau des 7 stations** (Longue-vue, Atelier, Marteau, Enclume, Banc d'essai, Archives, Arsenal) avec glyphes par forme et flux réels, **phrase-instrument** au centre (arbitre ≤ 3 portes ouvrant l'aperçu sur place), **lentilles** sur place pour chaque station, **rail opérationnel** en bas (24 h + maintenant) et **palette `⌘K`** (verbes, objets, feuille de route).
3. **Gestes** : un clic pour les gestes réversibles (Refuser, Classer, noter une idée, chercher au catalogue, voir la spec/livraison ; confirmation explicite pour les ordres, Valider la spec et Abandonner) ; **maintenir 350 ms puis Touch ID** pour les gestes forts (Promouvoir, Enregistrer, Accepter une commande via `forge-atelier`).
4. **Station Atelier (commandes)** : chargée depuis `chemins.atelier` (défaut `~/Desktop/atelier/src` ; reste « à venir » si le paquet est absent). Permet de passer une commande depuis la palette `⌘K`, la lentille Atelier ou une idée (« Transformer en commande »), de consulter la spec et la livraison en texte brut, de valider/corriger la spec, accepter (maintien 350 ms + Touch ID jusqu'à 75 s), renvoyer, réessayer, reprendre ou abandonner.
5. **Raccourcis clavier** : `1`–`7` pour ouvrir une station (hors saisie), `⌘K` / `Ctrl+K` pour la palette, `Entrée` pour ouvrir la première porte, `Échap` pour fermer et rendre le focus.
6. Pour installer l'application dans le Dock : dans Chrome, cliquer sur l'icône d'installation dans la barre d'adresse (ou menu *Enregistrer et partager → Installer la page en tant qu'application…*).
7. Pour recevoir une alerte lorsqu'une nouvelle carte d'approbation apparaît (fenêtre ouverte) : cliquer sur **[Activer les notifications]** en haut à droite et autoriser les notifications dans Chrome.
8. Si l'application du Dock est ouverte alors que le serveur est arrêté, le service worker affiche la page de secours rappelant de lancer `trone start`.

### API JSON locale (`/api/…`, `version_api: 1`)

- `GET /api/sante` répond sans authentification (avec en-tête `Host: 127.0.0.1:8766` exact) avec `{"version_api": 1, "ok": true, "service": "trone", "instance": "<jeton>"}`.
- `GET /api/vue` expose la vue opératoire complète (7 stations, états composites, flux réels, arbitre, rail, idées, options d'ordres et feuille de route), rafraîchie toutes les 10 s par l'écran web sans perdre la porte, la lentille ni le focus.
- Commandes et orchestrations de l'Atelier : `GET /api/commandes`, `GET /api/commandes/{id}`, `POST /api/commandes`, `GET /api/commandes/{id}/rapport` (texte brut dans du JSON), et `POST /api/commandes/{id}/{valider-spec,corriger-spec,lancer-fabrication,accepter,renvoyer,abandonner,reessayer,reprendre,valider-plan-etude,corriger-plan-etude,classer}` (identifiants validés, erreurs de l'Atelier relayées avec leur code).
- Assistant de la Forge (import confiné depuis `chemins.assistant`, défaut `~/Desktop/assistant/src` ; absent ou cassé, le reste du Trône fonctionne et ces routes répondent `503 ASSISTANT_INDISPONIBLE`) : `POST /api/assistant/tours`, `GET /api/assistant/conversations`, `GET /api/assistant/conversations/{id}` (inclut les commandes liées), `GET /api/assistant/conversations/{id}/tours/{tour}/evenements?apres=N`, `POST /api/assistant/conversations/{id}/tours/{tour}/arreter`, et `POST /api/assistant/propositions/executer` (corps strictement réduit à `conversation_id`, `tour_id`, `index`, exécution idempotente avec réservation durable).
- Les autres routes `/api/…` acceptent soit le navigateur (même origine + `Sec-Fetch-Site: same-origin` + `X-Trone-CSRF`), soit un client natif local via `Authorization: Bearer <jeton>` lu dans `~/.labo-ia/trone/jeton` (créé en mode `0600` au premier démarrage, refusé si un en-tête `Origin` est présent).
