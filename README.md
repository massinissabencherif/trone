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
4. **Station Atelier (commandes, analyses et études)** : chargée depuis `chemins.atelier` (défaut `~/Desktop/atelier/src` ; reste « à venir » si le paquet est absent). Une mise à jour sur disque des paquets `atelier` ou `assistant` nécessite un redémarrage du Trône (`trone stop` puis `trone start`). Permet de passer une commande depuis la palette `⌘K`, la lentille Atelier ou une idée (« Transformer en commande »), de consulter la spec, la livraison, les **plans d'étude** (blocs de code revenus à la ligne, validation activée uniquement après défilement jusqu'au bout du plan ou tout de suite s'il tient entièrement à l'écran, avec la révision affichée et rechargement automatique en cas de révision périmée) et les **rapports** (rendus en Markdown DOM sûr, avec « Classer » et « Résumer le rapport » au clic), de valider/corriger la spec, accepter (maintien 350 ms + Touch ID jusqu'à 75 s), renvoyer, réessayer, reprendre ou abandonner.
5. **Panneau de l'assistant** : ouvert à droite de l'anneau sur ordinateur (plein écran modal avec fond `inert` et focus contenu sous 800 px) via `⌘K` → « Demander à l'assistant », la touche `A` (hors saisie) ou le lien sous la phrase centrale. Zone `hx-disable` indépendante du rafraîchissement toutes les 10 s. Accusé immédiat avant réponse du serveur, verrou partagé contre les doubles envois, lecture du flux sur une ligne discrète (nombre de fichiers lus), rendu Markdown fait main sans `innerHTML` (aucune adresse externe cliquable ; les chemins de la carte `hub/…`, `archives/…`, `atelier/…`, `banc/…`, `code/<dépôt>/…` avec suffixe `:ligne` ou `:debut-fin` cités en code ouvrent une vue en lecture qui met en évidence les lignes citées), reprise après rechargement via `sessionStorage` (identifiants `conversation_id` et `tour_id` uniquement, flux relu depuis `0`), cartes de propositions complètes (toujours en voie normale pour les commandes, état courant de la commande affiché, gestion claire de `EXECUTION_INCERTAINE`), cartes de rapports prêts avec « Résumer le rapport » sur clic uniquement, et historique des conversations. Si le paquet `assistant` est absent, un message clair s'affiche et le reste du Trône fonctionne normalement.
6. **Raccourcis clavier** : `1`–`7` pour ouvrir une station (hors saisie), `A` pour ouvrir/fermer le panneau de l'assistant (hors saisie), `⌘K` / `Ctrl+K` pour la palette, `Entrée` pour ouvrir la première porte (et dans l'assistant : `Entrée` envoie, `Maj+Entrée` va à la ligne), `Échap` pour fermer (sans arrêter un tour actif) et rendre le focus.
7. Pour installer l'application dans le Dock : dans Chrome, cliquer sur l'icône d'installation dans la barre d'adresse (ou menu *Enregistrer et partager → Installer la page en tant qu'application…*).
8. Pour recevoir une alerte lorsqu'une nouvelle carte d'approbation apparaît (fenêtre ouverte) : cliquer sur **[Activer les notifications]** en haut à droite et autoriser les notifications dans Chrome.
9. Si l'application du Dock est ouverte alors que le serveur est arrêté, le service worker (`trone-v0.5-assistant`, sans Cache API et sans jamais intercepter `/api/`) affiche la page de secours rappelant de lancer `trone start`.

### API JSON locale (`/api/…`, `version_api: 1`)

- `GET /api/sante` répond sans authentification (avec en-tête `Host: 127.0.0.1:8766` exact) avec `{"version_api": 1, "ok": true, "service": "trone", "instance": "<jeton>"}`.
- `GET /api/vue` expose la vue opératoire complète (7 stations, états composites, flux réels, arbitre, rail, idées, options d'ordres et feuille de route), rafraîchie toutes les 10 s par l'écran web sans perdre la porte, la lentille, le panneau assistant ni le focus.
- Mesures d'utilité : `GET /api/atelier/mesures` (contrat version 2 de l'Atelier), affichées par « Mesures » dans la lentille de l'Atelier ou ⌘K, chargées à l'ouverture seulement. Sous 5 commandes finies, l'écran donne « 1 sur 4 » et non un pourcentage.
- Commandes et orchestrations de l'Atelier : `GET /api/commandes`, `GET /api/commandes/{id}`, `POST /api/commandes`, `GET /api/commandes/{id}/rapport` (texte brut dans du JSON), et `POST /api/commandes/{id}/{valider-spec,corriger-spec,lancer-fabrication,accepter,renvoyer,abandonner,reessayer,reprendre,valider-plan-etude,corriger-plan-etude,classer}` (identifiants validés, erreurs de l'Atelier relayées avec leur code).
- Assistant de la Forge (import confiné sans modifier `sys.path` depuis `chemins.assistant`, défaut `~/Desktop/assistant/src` ; absent ou cassé, le reste du Trône fonctionne et ces routes répondent `503 ASSISTANT_INDISPONIBLE` ; toute mise à jour sur disque demande un redémarrage du Trône) : `POST /api/assistant/tours`, `GET /api/assistant/conversations`, `GET /api/assistant/conversations/{id}` (inclut les commandes liées), `GET /api/assistant/conversations/{id}/tours/{tour}/evenements?apres=N`, `POST /api/assistant/conversations/{id}/tours/{tour}/arreter`, `POST /api/assistant/propositions/executer` (corps strictement réduit à `conversation_id`, `tour_id`, `index`, exécution idempotente avec réservation durable), et `GET /api/assistant/source?chemin=…` (lecture en texte JSON des sources de la carte depuis la configuration de l'assistant sous `hub/`, `archives/` (`archives_donnees`), `atelier/` (`dossier_atelier_commandes`), `banc/` (`dossier_banc`), `code/<dépôt>/` (`chemins_code`) avec suffixe optionnel `:ligne` ou `:debut-fin`, descente par descripteurs `dir_fd` + `O_DIRECTORY|O_NOFOLLOW`, refus insensibles à la casse des fichiers cachés et secrets `.env*`, `.git`, `*.pem`, `*.key`, `jeton`, extensions `.md/.txt/.json/.jsonl/.toml/.py`, 500 Ko maximum).
- Les autres routes `/api/…` acceptent soit le navigateur (même origine + `Sec-Fetch-Site: same-origin` + `X-Trone-CSRF`), soit un client natif local via `Authorization: Bearer <jeton>` lu dans `~/.labo-ia/trone/jeton` (créé en mode `0600` au premier démarrage, refusé si un en-tête `Origin` est présent).
