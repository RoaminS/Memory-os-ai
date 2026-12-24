# Changelog

## 4.5.0 — redémarrage sans déconnexion, lectures pures et annotations, garde des secrets v2, garde HTTP, purge physique, encodeur ONNX expérimental, tâche Windows expérimentale, modèles Lean

- Entrée figée au gel de la version, avant la qualification de l'artefact exact 4.5.0 : elle décrit un périmètre et
  n'annonce aucun résultat. Aucun gain mesuré ; P-A et P-B non lancés (dérogation D17, motif dans
  `docs/releases/v4.5.0.md`).
- Redémarrage sans déconnexion (D4) : le serveur installé ouvre son port, puis son magasin, puis son modèle (états
  `starting`, `store_ready`, `retrieval_loading`, `ready`, `failed` dans `/health` et `/ready`) ; un appel refusé
  pendant le démarrage dit `engine_initializing`, rien n'est exécuté. Le relais garde sa session stdio sans serveur,
  réessaie seul, annonce `tools/list_changed` au retour et reprend une nouvelle version du serveur sur le même magasin ;
  P5 abrogé pour les seules pannes transitoires. Une mutation que le serveur dit non commencée est close au lieu de
  rester incertaine ; en-tête `Memory-OS-Expected-Store` (412 sur un autre magasin). Le jeton ne part qu'après un
  `GET /health` sans jeton auquel la garde répond, à chaque connexion ; une redirection n'est jamais suivie. `backup`
  attend `/ready` et n'admet un service pas prêt en avertissement que si son magasin vient d'être vérifié
  (`store_checked`).
- Lectures pures : aucune lecture n'écrit plus (ni reçu, ni version) ; les accès sont comptés à part des versions, pour
  `consolidate`. Annotations MCP sur les 25 outils (`destructiveHint: true` pour `memory_chat_save` et
  `memory_add_facts`, D5). `memory_request_status` ne rend plus le résultat d'un reçu d'un autre projet.
- Ordre des ex æquo (décisions de Romain du 2026-12-18 et du 2026-12-21) : départage fixe, déterministe et documenté,
  stable au redémarrage, aux lectures, à `VACUUM` et à la purge. Classement inchangé dès que les scores bruts de chaque
  canal diffèrent (exceptions dans les notes). Voisins d'un document (option `MEMORY_V4_NEIGHBOR_EXPANSION`, éteinte par
  défaut) : à date égale, ordre de première écriture, celui de la 4.4.1 tant qu'aucune lecture n'avait réécrit un fragment. À score brut égal dans un canal, ordre par identifiant avant la
  fusion (déjà en 4.4.1 pour BM25 et les entités, étendu au canal dense), qui peut donner des scores finaux différents en
  RRF, ou en minmax et z-score quand tout un canal est à égalité ; aucun gain de rappel revendiqué. Les listes prises dans
  l'ordre du magasin, sans score, suivent un autre ordre fixe : création, événement, identifiant (en 4.4.1, l'historique,
  que chaque lecture changeait en SQLite) : procédures et éléments en attente du brief détaillé, ex æquo de date des occurrences, entre autres ; le brief
  détaillé peut donc montrer d'autres procédures que la 4.4.1. À égalité, `consolidate` peut garder l'autre de deux doublons écrits
  par la 4.4.1 en un seul appel.
- Garde des secrets `secret-guard-v2` : secret dans la valeur d'une autre étiquette ou encodé en URL ou en JSON refusé,
  masque de la vue sans NUL ; défaut de la 4.4.1 publiée corrigé sans 4.4.2. Règles v1 appliquées comme plancher. Un
  fait dont la fin précède ou égale le début est refusé (`empty_validity_window`) ; une correction vérifiée garde
  `invalid_correction_time` pour une date illisible.
- Cache privé du modèle (`~/.local/share/memory-os/models/hf-cache`, `MEMORY_V4_MODEL_CACHE`) ; logo sur le
  serveur, pas sur ses outils.
- Garde HTTP : corps à 8 Mio, débit et places bornés avec attente puis 429, connexions sans jeton bornées et fermées
  dès le refus ; défaut de la 4.4.1 publiée corrigé sans 4.4.2 (un programme local sans jeton pouvait ralentir une
  recherche jusqu'à environ 4,6 s). Windows, depuis la 4.3.0 : une connexion coupée avant d'être acceptée faisait fermer
  le port d'écoute jusqu'au redémarrage du service ; corrigé, et le test qui l'avait révélé réussit sous Windows. Couture
  d'autorisation interne : outil, opération MCP ou route HTTP sans classe, et appel sans appelant, refusés par défaut.
  Journal JSON, `/metrics` et export OpenTelemetry local, éteints par défaut.
- CI : `pip-audit` (exceptions datées jusqu'au 2027-03-31), ruff `S` sur `v4/src`, SBOM CycloneDX, tests Node des pages,
  navigateurs avec axe-core, modèles Lean ; tous joués en entier à chaque passage. Interface : corrections WCAG 2.1 et
  case pour couper les raccourcis à une touche ; marque « Memory OS ai » et Cube 3D dans l'en-tête.
- `memory-os-admin purge --item | --project` : purge physique hors MCP, serveur arrêté, aperçu puis confirmation,
  sauvegarde vérifiée d'abord, schéma 8 conservé, registre de purge hors du magasin appliqué à toute restauration. Le
  rapport dit ce qui a été fait, même si une dernière étape échoue. Un magasin interdit par une purge le reste pour le
  processus : redémarrer le service, ou le client en stdio.
- Encodeur ONNX expérimental (`memory-os-ai[onnx]`, `onnxruntime==1.32.0`), jamais par défaut ; sa télémétrie est
  coupée avant l'import. Chaque démarrage réencode tout le magasin (durées extrapolées : environ 50 s pour 1 000
  mémoires). Mesuré sur un seul Mac.
- Windows : `memory-os-admin logon-task`, tâche à l'ouverture de session sur demande, « experimental, not qualified » ;
  `backup` ne retombe plus sur launchd. Préparés, non exécutés : image de conteneur signée, formule Homebrew,
  spécifications d'installateurs.
- `formal/` (dépôt Git seulement) : modèles Lean 4 de la garde, de l'idempotence et de la comparaison-échange, et du
  temps ; modèle prouvé en Lean, code Python comparé au modèle.
- `docs/LOCAL_STACKS.md` : hôtes locaux, cadriciels d'agents, n8n, Dify, Open WebUI ; « testé » seulement pour ce qui a
  été lancé ; ce que chacun envoie par défaut.
- Tests et CI : tests de durée rendus déterministes ; fichier de tests neuf non classé refusé ; branches
  `feature/4.5.0`, `qualify/4.5.0` et essais `essai/4.5.0-r*` sans artefact ; P8-B-W sur le wheel 4.4.1 publié ;
  artefacts gardés 7 jours.
- Interblocage de la 4.4.1 publiée corrigé, sans 4.4.2 : un moteur abandonné sans `close()`, ramassé par Python pendant
  que le même fil ouvrait ou fermait un autre magasin, pouvait bloquer le programme pour toujours.
- Inchangés : schéma SQLite (v8), `mcp` 1.30.x, fermeture lexicale (36 paquets), sept verrous, `embed.py`, Granite du
  profil PyTorch ; classement inchangé dès que les scores bruts de chaque canal diffèrent (exceptions dans les notes).

## 4.4.1 — code d'erreur JSON du tableau de bord identique sous chaque Python, plugin Antigravity sous Python 3.11, icône Cube 3D

- Entrée figée au gel de la version, avant la qualification de l'artefact exact 4.4.1 : elle décrit un périmètre et
  n'annonce aucun résultat. Aucun gain mesuré ; P-A et P-B non lancés (dérogation D17 reconduite, motif dans
  `docs/releases/v4.4.1.md`).
- `memory-os-admin ui` (D2a) : l'imbrication d'un corps JSON est bornée à 800 niveaux, comptés avant `json.loads`. Un
  corps trop imbriqué reçoit `json_invalid` sous Python 3.11, 3.12 et 3.13 ; en 4.4.0, 5 000 niveaux donnaient un autre
  code de refus sous 3.12 et 3.13.
- Plugin Antigravity (dépôt Git seulement) : `uvx --python 3.11`, champs de `plugin.json` conformes au schéma publié
  (`repository` en URL, `license`, `keywords`, description courte), logo Cube 3D.
- Registre MCP : les deux icônes de `server.json` montrent le Cube 3D (adresses inchangées).
- Métadonnées et README : liens vers le site du projet, <https://memory-os-ai.dev/>.
- Tests : contrôle de temps linéaire de `secret_guard` stable sur une machine chargée ; épingle trufflehog qui suit
  Dependabot, toujours par SHA de commit complet.
- CI : workflows sur `feature/4.4.1` et `qualify/4.4.1`, P8-B-W sur le wheel 4.4.0 publié, artefacts gardés 7 jours.
- Inchangés : schéma SQLite (v8), intégrité, classement, brief, Granite, `secret-guard-v1`, dépendances et verrous.

## 4.4.0 — garde d'écriture des secrets, tableau de bord local (MCP App), clients à fragment, ancres de code, export Markdown, pont SSH

- Entrée figée au gel de la version, avant la qualification de l'artefact exact 4.4.0 : elle décrit un périmètre et
  n'annonce aucun résultat. Aucun gain mesuré ; P-A et P-B non lancés (dérogation D17, motif dans
  `docs/releases/v4.4.0.md`).
- Garde d'écriture `secret_guard` (D10) : refus déterministe, avant toute écriture, d'un contenu ressemblant à un
  identifiant secret. Catalogue versionné `secret-guard-v1` (12 règles : clés privées PEM ; jetons Anthropic, OpenAI,
  GitHub, PyPI, AWS, Google ; `Bearer` ; URL avec mot de passe ; affectations du type `password=…`), liste fermée de
  gabarits, motifs en temps linéaire, aucun interrupteur. Il s'applique aux arguments des outils d'écriture qui
  stockent du texte de l'appelant (tous sauf `memory_forget`, `memory_consolidate` et `memory_compact`), aux fichiers
  lus par `memory_ingest` (deux passes : ce qui est stocké est exactement ce qui a été balayé) et au journal v3 lu par
  `memory_migrate_v3`. Refus `secret_detected` : chemin du champ (ou fichier et ligne) et règle, jamais la valeur ;
  rien n'est écrit, aucun reçu. Le relais le rend comme un refus définitif (`not_sent`, aucune mutation envoyée). Ligne
  `secret_guard` du `--selfcheck` ; capacité additive `write_guards`. Les données déjà stockées ne sont pas réécrites ;
  un appel antérieur à 4.4.0 contenant un secret, rejoué avec le même `request_id`, est refusé (son reçu reste lisible).
- Journal du serveur (I9, D16) : `<ops_dir>/logs/server.log` privé, écrit et tourné par taille dans le processus
  (10 Mio × 5 archives par défaut ; `MEMORY_V4_LOG_FILE`, `MEMORY_V4_LOG_MAX_BYTES`, `MEMORY_V4_LOG_BACKUPS`), attaché
  après la liaison du port, un seul écrivain. Messages des autres bibliothèques retenus partout, stdio compris ;
  horodatage UTC. Unités launchd et systemd inchangées ; l'ancien `server.err` n'est jamais tourné par le produit.
- Diagnostics (#234) : les diagnostics bruts recensés par #234 sur le chemin d'installation Windows au premier plan
  passent par la liste fermée (classe listée ou `other`, numéro d'erreur Windows), jamais un message étranger, un
  texte localisé ni un chemin ; un refus des nôtres (code d'une liste fermée) garde son propre message ASCII court ;
  les fichiers bruts de l'auxiliaire sont réduits à des faits, puis retirés. Limite déclarée : un refus de `serve`
  peut citer un fichier (par exemple un fichier de jeton non sûr, avec le texte propre de l'erreur).
- Tableau de bord local (MCP App, SEP-1865) : ressource `ui://memory-os/dashboard.html` (`text/html;profile=mcp-app`),
  page HTML autonome livrée dans le paquet et servie seulement si elle est exactement ses octets épinglés par SHA-256
  (ligne `dashboard_resource` du `--selfcheck`), CSP stricte, aucun accès réseau. Vues Faits (filtre Décisions, date
  « As of »), Tâches (changements de statut par comparaison-échange) et Chronologie. Nouveaux outils
  `memory_open_dashboard` (visible du modèle et de l'app) et `memory_list_items` (réservé à l'app, textes ressemblant à
  des secrets masqués). Les métadonnées UI ne vont qu'à un client qui annonce `io.modelcontextprotocol/ui` (D24) ; le
  serveur HTTP partagé liste tout et délègue le filtrage au relais et à `memory-os-admin ui`. `memory_forget` accepte
  `expected_revision` (suppression douce par comparaison-échange). Page construite hors du build Python, sans
  dépendance ni réseau (D6) ; le workflow de construction `ui/ci/ui-build.yml` est fourni, non activé.
- `memory-os-admin ui` : le même tableau de bord dans un navigateur, sur `127.0.0.1` seulement. Lien à usage unique
  (120 s), cookie de session `HttpOnly`/`SameSite=Strict` et clé par onglet, contrôle exact de `Host` et `Origin` ; le
  jeton du service reste dans le processus (D7). Sous Windows, le lien passe sur la ligne de commande du navigateur
  ouvert automatiquement (`--no-open` pour l'éviter).
- Relais : ressources du tableau de bord relayées en lecture, jamais journalisées ni rejouées comme une mutation.
  Délais configurables (six variables `MEMORY_V4_RELAY_*`, jamais écrites dans la configuration d'un client), chaque
  requête bornée, reconnexion bornée avec attentes progressives. Identité du serveur (`serverInfo` et
  `store_instance_id`) vérifiée à chaque connexion et avant chaque requête : un autre magasin verrouille le relais
  (`identity_changed`). **Changement incompatible** : le relais refuse de démarrer devant un amont qui ne peut pas
  attester son magasin (serveur antérieur à 4.0.5 ou autre service sur le port). Non-rejeu des mutations incertaines
  inchangé ; nouveaux codes `host_rejected`, `connect_timeout`, `call_timeout`, `identity_unverified`.
- Clients à fragment (D15, D21-D23) : `memory-os-admin snippet hermes|goose|opencode|cline|stdio` imprime le fragment
  à coller (Hermes Agent et Goose en YAML sans dépendance, OpenCode au schéma V2, Cline en CLI, fragment `stdio`
  universel), sans rien lire ni écrire, jamais le jeton ; section `1b` de `setup`. Ni vérifiés par `doctor`, ni
  retirés par `uninstall` (qui les nomme). Roo Code non couvert. Antigravity sous Windows : refus maintenu, fragment.
- `memory-os-admin snippet agents-md` : bloc de règles `agents-md v1` prêt à coller dans `AGENTS.md`, sur la sortie
  standard seulement ; aucun fichier écrit, aucun hook installé. Le `AGENTS.md` du dépôt, la section « Use it » du
  README et les règles du bundle Antigravity portent ce bloc à l'octet.
- `code_anchors` : jusqu'à 8 ancres `{path, symbol, line, commit}` par fait (`memory_add_facts`,
  `memory_chat_save`), chemin relatif POSIX, balayées par la garde. Rendues par `memory_search` (seulement si non
  vides), le tableau de bord et `export-md`. Schéma SQLite 8 inchangé (D11) ; jamais indexées ni classées, hors du
  brief (D17). Retour vers 4.3.1 déconseillé sur JSONL (ancres perdues à la première réécriture).
  Idée et nom crédités à dosaygo.
- `memory-os-admin export-md` : export unidirectionnel `SQLite → MEMORY.md` d'un projet ou de tous. Aperçu par
  défaut ; `--apply` crée le fichier de façon exclusive (0600) ; `--replace` seulement sur un export précédent. Ordre
  déterministe, magasin ouvert en lecture seule, textes ressemblant à des secrets masqués, Markdown échappé. SQLite
  reste la seule source de vérité. Refusé sous Windows en 4.4.0.
- Pont SSH `memory-os-admin bridge prepare|verify` (D13, D14 ; macOS et Linux) : `prepare` imprime la commande `ssh`
  exacte (un `-L` ou un `-R` entre adresses de bouclage, même port aux deux bouts, `--port 8766` si 8765 est pris ;
  `-R` sur 8765 refusé sous macOS) ; `verify` contrôle le fichier de jeton, le port transféré, l'écouteur (Linux),
  `/health`, puis l'identité du serveur, avec épinglage `--expect-store-instance-id`. Aucun processus lancé, aucun
  port public ; le jeton lu n'est jamais imprimé (limite déclarée : `v4/docs/SSH_BRIDGE_v1.md`, section 2).
  Contrôle `Host` du serveur inchangé ; refusé sous Windows.
- Intégration Antigravity (D20) : bundle `integrations/antigravity-plugin/` (Git seulement : ni dans le wheel, ni dans
  le sdist, ni actif de Release), règles portant le bloc `agents-md v1`, version et épingle contrôlées par un test ;
  soumission à la marketplace Antigravity après la publication, sur décision séparée, avec la référence
  `tree/v4.4.0/integrations/antigravity-plugin` (figée par le tag).
- Windows : étude d'un démarrage géré (`v4/docs/WINDOWS_SERVICE_STUDY_v1.md` : tâche à l'ouverture de session
  recommandée pour 4.5.0, en option) ; aucun changement de comportement, `serve` reste au premier plan (D11 de 4.3.0).
- Métadonnées : classifieur `Operating System :: Microsoft :: Windows` déclaré ; il couvre la seule cellule
  `windows-x86_64-py311`.
- CI : `retention-days: 7` sur les 17 étapes `actions/upload-artifact`, épingles SHA inchangées. Workflows basculés
  sur `feature/4.4.0` et `qualify/4.4.0` ; P8-B-W sur le wheel 4.3.1 publié.
- Documentation : README (bloc « Use it » issu de `snippet agents-md`, tableau de bord, ancres, export, clients à
  fragment, pont SSH, limites 4.4.0, modèle de sécurité), `SECURITY.md` (périmètre 4.4.0), `docs/DISTRIBUTION.md`
  (rétention, base P8-B-W, plugin), `docs/CLIENTS.md`, `v4/docs/SECRET_GUARD_v1.md`, `MCP_APP_v1.md`,
  `EXPORT_MD_v1.md`, `SSH_BRIDGE_v1.md`, `OPERATIONS.md`.
- Dépôt : textes clients v3 périmés retirés (`bridges/chatgpt`, `bridges/claude-code`, `bridges/claude-desktop`,
  `bridges/codex`, `bridges/vscode` et `.github/copilot-instructions.md`) ; le gabarit v4 `bridges/shared-v4` est
  gardé ; les 10 fichiers retirés de `bridges/` ne sont plus dans le sdist.
- Inchangés : schéma SQLite (v8), modèle d'intégrité, classement, composition du brief, poids et embeddings Granite,
  fermeture lexicale (36 paquets), sept verrous, `mcp` 1.30.0 (D19).
- Version 4.4.0 : deux `pyproject.toml`, `memory_os_v4.__version__`, `server.json`, `install.sh`
  (`RELEASE_TAG="v4.4.0"`), `install.ps1` (`$ReleaseTag = 'v4.4.0'`), README, liens Cursor / VS Code, messages de
  refus qui nomment la version, versions du relais de `installed_relay_case`, épingles du bundle Antigravity.
- Limites déclarées : `docs/releases/v4.4.0.md` et README (« Limits and evaluations »).

## 4.3.1 — dépendances de transport HTTP/MCP et de chiffrement relevées, chargeur sémantique par chemin absolu vérifié

- Entrée figée au gel de la version, avant la qualification de l'artefact exact 4.3.1 : elle décrit un périmètre et
  n'annonce aucun résultat. Aucun gain mesuré ; P-A et P-B non lancés (dérogation D8, motif dans
  `docs/releases/v4.3.1.md`).
- Dépendances (plan A) : toute la fermeture lexicale (36 paquets, commune aux sept couples) relevée aux dernières
  versions des séries autorisées à la date figée du 2026-12-07, dont le transport HTTP/MCP (mcp 1.30.0, starlette
  1.10.0, sse-starlette 3.7.1, uvicorn 0.55.0, python-multipart 0.0.34) et le chiffrement des sauvegardes
  (cryptography 50.0.2) ; bornes hautes inchangées ; tiktoken 0.12.0 et numpy 2.4.2 gardés. Sept verrous régénérés ;
  cellule Windows à 37 paquets (colorama retiré). Tests de non-exposition de l'application HTTP locale réelle et du
  format AES-GCM des sauvegardes (D5).
- Profil sémantique (D4, option A) : modèles chargés seulement depuis un chemin absolu vérifié, jamais par un nom
  relatif (GHSA-jhr6-gm9c-rqjv) ; les 29 paquets propres ML du profil, les poids et les embeddings Granite sont
  inchangés.
- Portabilité Python 3.12/3.13 : borne explicite de profondeur JSON (64 niveaux) des réponses auxiliaires ; faux
  `lstat` des tests accepté par CPython 3.13. CI : épingle trufflehog mise à jour.
- README : en-tête de `main` repris (logo cube 3D, vidéo de démonstration) et bloc « Status » à 4.3.1.
- Version 4.3.1 : deux `pyproject.toml`, `memory_os_v4.__version__`, `server.json`, `install.sh`
  (`RELEASE_TAG="v4.3.1"`), `install.ps1` (`$ReleaseTag = 'v4.3.1'`), README, liens Cursor / VS Code, messages de
  refus qui nomment la version, versions du relais de `installed_relay_case`.
- Limites déclarées : `docs/releases/v4.3.1.md` (dont la réserve MiniLM et macOS Intel : cryptography ≥ 49 sans
  roue x86_64) et README (« Limits and evaluations »).

## 4.3.0 — Windows natif (cellule `windows-x86_64-py311`, profil lexical)

- Entrée figée au gel de la version, avant la qualification de l'artefact exact 4.3.0 : elle décrit un périmètre et
  n'annonce aucun résultat. Aucun gain mesuré ; P-A et P-B non lancés (dérogation D21, motif dans
  `docs/releases/v4.3.0.md`).
- Windows natif, sixième cellule `windows-x86_64-py311` (profil lexical), qualifiée sur GitHub Actions
  (`windows-2025`) : couche de fichiers `_winfs`, magasin (`LockFileEx`), cellule et verrou `win_amd64`, `serve` au
  premier plan (pas de gestionnaire de service sous Windows), clients, amorce et `install.ps1` (actif de Release listé
  dans `SHA256SUMS`). Schéma SQLite, modèle d'intégrité, classement et composition du brief inchangés.
- Clients sous Windows : `claude-code`, `claude-desktop` (installation classique), `vscode` et `gemini-cli`
  configurés automatiquement ; `codex`, `cursor`, `zed`, `antigravity`, `devin`, `windsurf` et `grok` refusés par
  leur nom, rien écrit, fragment à coller rendu par l'outil (README).
- Suivis de 4.2.0 (Lot 0) : épingles des Actions GitHub mises à jour ; `BENCHMARKS.md` publie le rejeu R1 de H2 sur
  4.2.0 (rien n'est mesuré sur 4.3.0).
- Publication : sept actifs de Release (six fichiers couverts par `SHA256SUMS`, `install.ps1` compris, et
  `SHA256SUMS` lui-même, écrit par `scripts/release_assets_430.py` après contrôle des six fichiers) ; P9 sur sept
  couples (six lexicaux, un sémantique).
- Version 4.3.0 : deux `pyproject.toml`, `memory_os_v4.__version__`, `server.json`, `install.sh`
  (`RELEASE_TAG="v4.3.0"`), `install.ps1` (`$ReleaseTag = 'v4.3.0'`), README, liens Cursor / VS Code, messages de
  refus qui nomment la version.
- Limites déclarées, dont celles de Windows : README (« Limits and evaluations ») et `docs/releases/v4.3.0.md`.

## 4.2.0 — clé de sauvegarde explicite, journaux expurgés, build reproductible, benchmarks publics (sans Windows)

- Entrée figée au gel de la version, avant la qualification de l'artefact exact 4.2.0 : elle décrit un périmètre et
  n'annonce aucun résultat sur cet artefact. Aucun gain mesuré ; P-A et P-B non lancés (dérogation D27, motif dans
  `docs/releases/v4.2.0.md`).
- Clé de sauvegarde SQLite (D4, option A) : `memory-os-admin backup-key create` (0600, contenu jamais affiché,
  identifiant de clé affiché ; chemin résolu pas à pas, parents en 0700 au plus) ; `quickstart --apply` la crée pour
  une nouvelle installation SQLite seulement, annoncée dans l'aperçu et dans l'empreinte du plan (version 4), et
  `--undo` la conserve ; `backup` en `jsonl` sur un magasin SQLite refuse avant toute clé et tout arrêt du service.
- Journaux (D7) : aucune donnée de l'appelant dans les journaux du serveur et du moteur (ni valeur, ni clé libre, ni
  nom de bloc, ni chemin fourni, ni message d'exception) ; l'entrée n'y est décrite que par des noms de champs
  déclarés, des types d'erreur et des longueurs, une exception par ses types et ses cadres de pile (`logsafe.py`) ;
  diagnostics techniques conservés (cadres de pile, modèle et périphérique du reranker) ; sans changement fonctionnel.
- Build reproductible (D1, D2) : date du commit scellé, tar et gzip déterministes, permissions fixes, recette hachée.
- CI (D3, D8) : matrice des fuseaux sous Linux (5 zones, agrégateur strict), conteneur essayé sur arm64 et x86_64,
  actions épinglées par SHA ; `.github/dependabot.yml` (épingles des Actions, aucune PR de version pip).
- `BENCHMARKS.md` public (Lot 3, D22) : mesure H2 figée de 4.1.0 et historiques avec leurs limites ; tableau 4.2.0
  vide jusqu'au rejeu R1 sur le candidat gelé. Outillage R1 : runtime dédié construit hors ligne depuis le verrou
  sémantique qualifié et admis seulement par un enregistrement relu (`v4/bench/e2e/r1_runtimes/`), acquisitions
  BEAM et Granite épinglées et vérifiées.
- Licences (D28) : dérivés LoCoMo (CC BY-NC 4.0) et tableau LoCoMo / LongMemEval-oracle non attesté retirés ;
  attributions dans `THIRD_PARTY_NOTICES.md` ; sources héritées v3 (`legacy/`) retirées du dépôt (le tag `v4.1.3` les
  garde) ; `SECURITY.md` (signalement privé).
- Windows retiré de 4.2.0 (D10, option B) : exploration W0 conservée hors de la branche, cellule Windows reportée.
- Version 4.2.0 : deux `pyproject.toml`, `memory_os_v4.__version__`, `server.json`, `install.sh`
  (`RELEASE_TAG="v4.2.0"`), README, liens Cursor / VS Code, messages de refus qui nomment la version.
- Limites déclarées : cellule `ubuntu2404-x86_64-py311` sans P1/P3–P7 sur le candidat (déclenchement manuel
  seulement) ; volet macOS de la matrice des fuseaux en local seulement ; rejeu R1 non encore exécuté.
  Détail : `docs/releases/v4.2.0.md`.

## 4.1.3 — moteur, installation en une commande, cinquième cellule (Ubuntu 24.04 x86_64)

- Entrée figée au gel de la version, avant la qualification de l'artefact exact 4.1.3 : elle décrit un périmètre et
  n'annonce aucun résultat sur cet artefact. Aucun gain mesuré ; P-A et P-B non lancés (dérogation reconduite, D11).
- Dates sans décalage : une date seule vaut minuit UTC, une date-heure naïve est lue en UTC avec l'avis
  `naive_time_assumed_utc` ; instants déjà enregistrés non réécrits ; `memory-os-admin audit-naive-times` en
  lecture seule (D1-a, D1-b, D1-c).
- `doctor` et `health` lisent le magasin par un ouvreur unique qui ne supprime jamais rien (WAL `-wal`/`-shm`) ;
  curseur de `memory_timeline` canonique ; l'amorce transmet `XDG_CONFIG_HOME` à l'aperçu `quickstart`.
- Paquet hérité v3 (`memory_os_ai`, `memory-os-ai-v3`) et extras v3 retirés du wheel (D2) ; sources sous
  `legacy/v3/` jusqu'en 4.2.0 ; `memory_migrate_v3` conservé.
- Table `cl100k_base` embarquée (notice MIT, licence `LGPL-3.0-or-later AND MIT`), `tiktoken>=0.12.0,<1` avec
  auto-test au chargement (D3, D4) : le profil lexical ne télécharge plus rien.
- Installation en une commande (D5, D13) : `install.sh`, actif de Release épinglé à `v4.1.3` et listé dans
  `SHA256SUMS`, lance l'amorce `--interactive` (aperçu complet, une seule question `[y/N]`) ;
  `quickstart --expect-plan` et empreinte du plan en version 3 (métadonnées du jeton, jamais son contenu).
- `memory-os-admin serve` au premier plan, arrêt propre par signal, `Dockerfile` minimal en construction locale
  (aucune image publiée, D8), `--allow-unqualified-platform` (D7), VS Code sous Linux (`~/.copilot/mcp-config.json`,
  D9) ; Windsurf et Claude Desktop toujours refusés sous Linux.
- Cinquième cellule `ubuntu2404-x86_64-py311` (verrou embarqué). Les deux cellules Ubuntu sont qualifiées sur
  GitHub Actions (D6 : P1 et P3–P7 verts sur le candidat `e858ed7`, avant le gel de la version) ; qualification de
  l'artefact exact 4.1.3 (cellules Linux et macOS, P2, P8, P10-a, P9) : avant la publication.
- Outillage de Release (Q1) : `scripts/release_assets_413.py` écrit `SHA256SUMS` sur les cinq fichiers couverts
  (wheel, sdist, amorce épinglée, manifeste P9, `install.sh`), six actifs avec `SHA256SUMS` ; il refuse un
  `RELEASE_TAG` différent de `v{version}`, et juge l'épingle et le manifeste P9 par les lecteurs du gabarit de
  l'amorce (`load_pin`, `proof_state` PASS pour chacun des six couples retenus, exigés tous) ; test de gel
  `v4/tests/test_release_assets_413.py`.
- Version 4.1.3 : deux `pyproject.toml`, `memory_os_v4.__version__`, `server.json` (validé contre son schéma
  `2025-12-11`, icônes comprises), README, liens Cursor / VS Code, messages de refus qui nomment la version.
- Limites déclarées : P1 Linux ne couvre ni l'ouverture en lecture seule ni la politique horaire (suite sémantique
  macOS seulement) ; refus croisé P6 sous macOS seulement ; conteneur essayé sur arm64 seulement ; clé de
  sauvegarde SQLite sans commande de création (suivi 4.1.4). Détail : `docs/releases/v4.1.3.md`.

## 4.1.2 — identité du dépôt et du registre, sans changement du moteur

- Dépôt actif `RoaminS/Memory-os-ai` (URL `Source`/`Issues`, `repository.url` de `server.json`, bandeau du README) ;
  identité au registre MCP `io.github.RoaminS/memory-os-ai`, casse comprise (`mcp-name`, `server.json`).
- `server.json` : `publication_ready: true`, condition de publication : la version n'est publiée que si la porte
  P10-a passe (SDK MCP officiel lançant la commande du registre
  `uvx --from memory-os-ai[ops,brief]==4.1.2 memory-os-relay memory-os-ai`, hors ligne et confiné, contre un
  service jetable, macOS arm64 / CPython 3.11 ; résultat dans le manifeste P9 de la Release) ; `public_source_status`
  `github-RoaminS-active`.
- Classifieur `Operating System :: POSIX :: Linux` déclaré (Linux limité à la cellule Ubuntu 24.04 arm64).
- Dépôt GitHub : `requirements_cpu.txt`, `requirements_gpu.txt`, `smithery.yaml`, `Dockerfile` et le workflow de
  publication retirés ; CI réduite au lint `ruff` et à la recherche de secrets vérifiés. `docs/DISTRIBUTION.md`,
  `CONTRIBUTING.md` et `docs/CLIENTS.md` mis à jour.
- Code : seuls changent les littéraux de version et les messages de refus qui nomment la version courante.
  Récupération, schéma SQLite 8, encodeur, cellules, verrous, manifestes et amorce inchangés.
- Limites : clients réels non qualifiés par la commande du registre ; paquet hérité `memory_os_ai` /
  `memory-os-ai-v3` embarqué, non qualifié ; P-A et P-B non lancés ; P8 déclarée non applicable sur le principe seulement : la preuve de diff
  ligne à ligne et son acceptation par le mainteneur restent à établir après le gel de cette entrée ; elles
  conditionnent la publication et seront consignées dans le manifeste P9.
  Détail : `docs/releases/v4.1.2.md`.

## 4.1.1 — publiée le 2026-11-24 (PyPI, Release GitHub `v4.1.1`) ; état de cette entrée figé avant la publication

- Documents figés avant la construction du paquet : ils décrivent un périmètre et n'annoncent aucun résultat.
  L'état de preuve d'une cellule n'est écrit ni dans ces documents ni dans le paquet : l'aperçu de l'amorce ne le
  lit que dans un manifeste P9 local (non signé), lié au SHA-256 du wheel, et affiche `non testé` sans lui.
  Aucun gain mesuré ; P-A et P-B non revendiqués pour la 4.1.1.
- Cellules de plateforme retenues : macOS arm64 / CPython 3.11, 3.12, 3.13 et Ubuntu 24.04 arm64 / CPython 3.11
  (`ops/cell.py`). Toute autre cellule est refusée (`runtime_unqualified`, motif `cell_not_retained`). Profil
  sémantique limité à macOS arm64 / CPython 3.11 (`profile_not_qualified_on_cell` ailleurs).
- Verrous lexicaux par cellule : catalogue, contraintes et manifeste d'artefacts figé (36 paquets, roues admises
  avec URL `files.pythonhosted.org`, SHA-256 et taille ; aucune sdist), empreintes ancrées dans le code ; un verrou
  absent ou altéré donne `cell_lock_missing`. Verrou sémantique inchangé (65 paquets). `memory-os-constraints
  {lexical|semantic} [--cell CELL_ID]` rend le fichier de la cellule détectée.
- SQLite ≥ 3.51.3 : voie (a), un Python existant dont la SQLite chargée est conforme ; voie (i), le CPython autonome
  nommé pour la cellule (python-build-standalone 20261110, par `uv`). Valeur relue par l'interpréteur de
  l'environnement, refus explicite sinon.
- Installation : `pip` en deux commandes sous contraintes pour toutes les cellules retenues, avec un Python dont la
  SQLite chargée est ≥ 3.51.3 (installable par l'utilisateur, par exemple `uv python install 3.11`).
- Amorce `scripts/memory_os_bootstrap.py` (bibliothèque standard seule ; la copie du sdist est un gabarit qui fait
  l'aperçu et refuse d'appliquer, `release_pin_unfilled`) :
  aperçu sans écriture par défaut ; `--apply` crée un environnement durable par `uv` ≥ 0.13.9 donné par `--uv`
  (jamais `uvx`), roues binaires sous contraintes hachées ; `--acquire-cpython` consent au téléchargement du CPython
  autonome ; `--p9-manifest` lit l'état de preuve dans un fichier local, `non testé` sinon. L'amorce ne lance jamais
  `quickstart --apply` et ne démarre aucun service.
- Service : une interface (`ops/service.py`), deux implémentations, `launchd` (inchangé) et `systemd --user`
  (`daemon-reload`, `enable --now` / `disable --now`, attestation par `systemctl --user show`). Sans gestionnaire
  utilisable : `service_manager_unavailable`. `loginctl enable-linger` jamais lancé, seulement affiché.
  `quickstart --undo --with-service`, `uninstall`, `backup` et `doctor` passent par cette interface ;
  `setup --write-launchd` est refusé hors macOS.
- Retour arrière : un fichier de configuration cliente créé par l'installation et resté tel quel est déplacé dans
  le journal au lieu de rester vide.
- Clients sous Linux : chemins établis pour `claude-code`, `codex`, `cursor`, `antigravity`, `gemini-cli`, `grok`,
  `zed` (`XDG_CONFIG_HOME` absolu et sous le HOME seulement) et `devin`. `vscode`, `windsurf` et `claude-desktop`
  refusés sous Linux (`client_unsupported_on_os`). Présence de `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GEMINI_CLI_HOME`
  ou `GROK_HOME` : `client_env_override`. Avertissements : `/etc/gemini-cli/settings.json`, lecture de
  `~/.claude.json` par Grok. Règle unique pour `--clients` (découpage exact, sans retrait d'espaces).
- Métadonnées : version 4.1.1 ; classifieurs Python 3.12 et 3.13. Pas de classifieur
  `Operating System :: POSIX :: Linux` en 4.1.1 (décision du 2026-11-24), prévu en 4.1.2.
- Limites déclarées (détail dans `docs/releases/v4.1.1.md`) : fenêtres de concurrence résiduelles entre une
  vérification et l'action ; limites du confinement de qualification sous macOS ; effet réel de `fullfsync` établi
  sur macOS seulement ; l'amorce ne transmet pas `XDG_CONFIG_HOME` à son aperçu ; curseur base64 non canonique de
  `changes.py` reporté en 4.1.2.
- Serveur : `/health` et `/ready` rendent le `pid` du processus qui répond ; « installation réussie » et « service
  rétabli » exigent que ce processus soit celui que le gestionnaire de service atteste, pas seulement un HTTP 200.
- Inchangés : récupération (deux profils), schéma SQLite 8, encodeur, cache d'embeddings.

## 4.1.0 — en développement (branche feature/4.1.0-lexical, 2026-11-21) ; non publiée / non déployée / non qualifiée

- Profil de récupération explicite : `semantic` (défaut de `Config`, moteur inchangé ; aucun défaut pour une nouvelle installation via `quickstart`) ou `lexical` (politique `lex-4.1.0-v1`,
  SQLite, aucun encodeur ni vecteur, aucun import ML). Sélection par `Config.lexical()` ou
  `MEMORY_V4_RETRIEVAL_PROFILE=lexical`, jamais déduite des dépendances installées.
- Marqueur `retrieval_profile` dans les métadonnées d'un store lexical ; sonde en lecture seule avant toute
  ouverture mutante, refaite sous bail d'écriture. Refus : `store_profile_unverifiable`, `store_profile_mismatch`,
  `store_profile_contaminated`. Aucune conversion implicite. Un store lexical n'a pas de retour arrière 4.0.x.
- Finalisation automatique du moteur (ramasse-miettes, sortie de l'interpréteur sans `close()`) : la connexion
  SQLite est désormais fermée AVANT le relâchement du bail d'écriture, comme dans `close()`. Correction d'ordre
  pure, pour les deux profils (sémantique compris) ; aucune donnée stockée, schéma ni migration modifiés.
- Un store existant dont le profil ne peut pas être lu (fichier illisible, métadonnées invalides, paire
  `-wal`/`-shm` incomplète, fichier annexe orphelin) est désormais refusé aussi par le profil sémantique.
- Empaquetage : fermeture ML dans l'extra `[semantic]` ; métadonnées à bornes compatibles ; verrous exacts dans
  les contraintes par profil (`qualified_runtime_constraints_v1.txt`, `qualified_runtime_constraints_lexical_v1.txt`).
  Ouvrir le profil sémantique sans la fermeture ML lève `semantic_dependency_missing`.
- Runtime qualifié par profil ; états `qualified` / `missing_dependency` / `drift` ; capacités : encodeur
  `absent_by_profile` en lexical.
- `bench/evaluation_manifest.py` : mode `retrospective_no_selection` pour une mesure sur corpus déjà observé.
- Inchangés : schéma SQLite 8, `embed.py`, cache d'embeddings et algorithme de récupération
  sémantique ; les changements d'ouverture et de fermeture sont décrits ci-dessus.
- Installation multi-clients (phase 1a-setup, `v4/docs/SETUP_4_1_0.md`) : `quickstart --profile {lexical,semantic}`
  (obligatoire pour une installation neuve, relu d'un service existant, jamais converti), SQLite chargé vérifié
  avant toute écriture et attesté par le serveur (`capabilities.store.sqlite_version`), codes de refus stables,
  entrée cliente existante jamais écrasée en silence (`--replace-existing`), diagnostics structurés sans queue de
  log, `quickstart --undo --with-service`, `memory-os-admin uninstall` (données jamais supprimées), localisateur
  `memory-os-constraints` et portes de résolution par profil. `doctor` accepte un déploiement lexical.
- Mesure H2 (`h2-lexical-parity-v1`, rétrospective, BEAM 100K gelé, 400 questions par bras dont 355 scorées,
  20 conversations) : Recall@10 lexical 44,089 % / sémantique 45,764 %, écart −1,675 point, IC95 bootstrap par
  conversation [−3,747 ; +0,404] ; seuil conjoint non atteint → le sémantique reste recommandé, lexical = profil
  « léger ». Ni test indépendant, ni supériorité, ni conclusion sur les réponses générées ou les tâches d'agent.
- Non fait : preuve du wheel lexical installé, copie de store qualifiée, preuve d'installation réelle et
  mesure de la clause D1 pour le profil lexical. Contrat moteur : `v4/docs/LEXICAL_PROFILE_4_1_0.md`.

## 4.0.9 — candidate à chaîne finale (2026-11-21) ; état à la préparation : non publiée / non déployée

- Contenu fonctionnel = 4.0.9.dev1 (a745b40, rapport de santé) ; aucun changement moteur, brief, schéma ni encodeur.
  Le correctif brief 4.0.9.dev2 (branche fix/4.0.9-brief-focus) est EXCLU : il amende l'ordre scellé P-A et
  reste expérimental.
- Statut de publication vérifié sur PyPI le 2026-11-22 : 4.0.8, publiée le 2026-10-31,
  reste la dernière version publiée ; 4.0.9 reste une candidate non publiée.
- Documentation mise à jour pour la candidate 4.0.9 : README.md (statut, commandes
  d'installation, boutons Cursor/VS Code, notes de version), docs/CLIENTS.md,
  server.json (registre MCP) et docs/releases/v4.0.9.md (note embarquée).
- Le numéro 4.0.9 avait été préparé le 31/10 sur une autre arborescence (commit 06199a2, sources absentes de
  ce dépôt, suite complète en échec, ops/qualify_409_c1_chain.sh orphelin) : cette candidate-ci le remplace.
- Précision sur l'entrée 4.0.9.dev1 ci-dessous : l'instantané unique et l'isolation d'une fiche corrompue concernent
  la lecture des chaînes de corrections, pas le scan SQLite général du rapport ; le seuil de 10 compte des cibles
  remplacées non acquittées (relecture Codex du 21/11).
- Qualification installée, publication PyPI et bascule : à faire, sur décision de Romain.

## 4.0.9.dev1 — autonomie du rapport de santé, 2026-11-20, locale, non publiée

- `ops/health.py` : sonde `/health` et `/ready` à 15 s (l'audit d'intégrité de `/ready` prend ~4,4 s ; l'ancien
  délai implicite de 3 s donnait « status -1 » sur un serveur sain). Jeton toujours obligatoire.
- Les corrections client explicites (`replaces`, même projet, cible fermée et non supprimée, successeur non
  expiré, au plus 3 cibles, audit `explicit_replaces` quand présent, chaînes suivies jusqu'au maillon vivant) sont
  signalées en info, jamais écrites dans la base d'acquittement. Plus de 10 en 24 h → anomalie (motif de masse).
- Lecture SQLite en un seul instantané `mode=ro` + `query_only` ; une fiche corrompue n'affecte qu'elle-même.
- Revue adversariale (Claude, contexte neuf) : 1 bloquant + 3 à corriger, tous traités et couverts par des tests.

## 4.0.8 RC v3 — correctifs de qualification du2026-10-26, non publiée

- Packaging : référence supprimée vers une note RC inexistante, note finale4.0.7
  incluse. Contrôles statiques des data-files, points d'entrée et sources sdist,
  exécutés aussi avant le build de qualification.
- Tests du budget legacy et des plafonds isolés des variables du shell ; options
  adaptive_v1/plafond explicite limitées à la copie privée dans le runbook.
- Runtime sous v4/src inchangé depuis le gel9ecb4d0. Nouveaux artefacts/manifeste
  et chaîne installée complète requis ; aucun report de release_ready.

## 4.0.8 RC v2 — amendement du2026-10-26, version inchangée / non publiée

- S4 : plafond64MiB remplacé par4GiB par défaut, override explicite validé64MiB–16GiB,
  bornes snapshot/archive/décrypté/décompressé/drill dérivées ; marges exposées doctor/health.
- Archive MOSB1 AES-GCM inchangée, lecture/écriture par flux et authentification
  avant extraction ; BLOB legacy hachés par flux. Test réel au-delà64MiB,
  bornes inclusives et interop deux sens ; qualification installée encore requise.
- Réserve5Go conservée par défaut ; proposition adaptive_v1 explicite, plancher3Go
  et travail proportionnel6F+32MiB, pas d’activation automatique des jobs.
- Diagnostic privé :20452/28281 versions sont des stats d’accès seules ;
  7016clés actuelles+3504legacy expliquent10520entrées cache. Pas de purge,
  pas de modification de persistance d’accès ni de schéma. Projection~82Mo/mois,
  conditionnelle à deux observations et non garantie.
- Coupe de qualification réalisée par S4 candidat (nouveau cap), baseline4.0.7
  intacte sur snapshot privé immutable. Nouveaux artefacts et preuves v2 exigés ;
  aucun report automatique du release_ready de v1, aucune publication/bascule.


## 4.0.8 — publiée sur PyPI le 2026-10-31 ; historique de préparation de la candidate du 2026-10-16

- Provenance déclarative relayée selon le schéma pour toutes les mutations connues ;
  champ accepté par les modèles, jamais authentification. Reçus anciens sans
  provenance compatibles ; événements historiques unknown non réécrits.
- Doctor accepte les versions PEP 440 rc/dev/post ; les contrôles d’identité restent requis.
- /ready : audits positifs SQLite/descripteur réutilisés au maximum une seconde,
  invalidation par génération/écriture/empreinte ; états critiques vérifiés à chaque GET.
  Un défaut mémoire non suivi est détecté au plus tard au prochain audit (≤1 s).
- Qualification source Claude sur 6182aa5 : 796 v3, 2174 v4 dont 32 TCP physiques,
  zéro échec ; deux lints verts, configurations clientes inchangées.
  Fixture synthétique 3500 : p50/p95 chaud 126,1/158,5 → 16,1/16,8 ms ;
  après TTL max sur cinq 181,6 → 172,4 ms, aucun gain isolé revendiqué ; zéro appel neuronal.
- SQLite reste schéma8, encodeur/profil/C4 et dépendances inchangés. Pas de migration
  prévue 4.0.7→4.0.8 ; preuve exhaustive et cache/recherches à confirmer sur copie installée.
- Le report depuis le code fonctionnel qualifié 6182aa5 ne change sous v4/src que
  __version__. Les artefacts 4.0.8 doivent être construits/requalifiés ; release_ready
  reste false avant source, P-B RC, copie/S4 et relais installés. Les résultats
  synthétiques antérieurs ne prouvent ni gain d’usage, ni classement concurrentiel.
- Identité projet : libellés sensibles à la casse conservés ; liaison explicite
  racine→projet proposée côté hook, sans fusion automatique ni modification du hook.


## 4.0.7 — candidate à chaîne de version finale (2026-10-14), non publiée / non déployée

- La chaîne finale 4.0.7 remplace 4.0.7rc1 uniquement pour la requalification :
  doctor refuse les versions préliminaires PEP 440 (rc/dev), sans effet sur les
  versions finales. Défaut connu, correction avec tests prévue pour 4.0.8 ;
  doctor.py reste inchangé afin de préserver le report des gates A/B.
- Depuis f9d3668, sous v4/src, seule __version__ change. Les fonctionnalités et
  limites P-A/P-B décrites ci-dessous restent identiques : gate A 40/40 sur
  ceedb5c, gate B 40/40 sur f9d3668, schéma8 et journal prospectif, compensation
  explicite, CAS des révisions et correctif cache ; aucun gain d'usage revendiqué.
- Limites du gate B conservées : MAC exact non vérifié ; rejeu-oracle candidat
  pour les défauts non sécuritaires ; classement de l'oubli/requête non indépendant ;
  scope synthétique/hash/relais simulé non exhaustif ; authenticité locale
  conditionnelle, non signée. Le report sur ce commit exige une nouvelle collecte.
- RC1 : suites/source/artefacts et cinq workers sur copie étaient verts (migration
  0,57 s, 0 miss/encodage, dix requêtes × dix hits et classements identiques), mais
  le FAIL du doctor a refusé la campagne et laissé release_ready=false. Les
  preuves RC1 restent conservées et ne qualifient pas ces nouveaux artefacts.
- Requalification COMPLÈTE 4.0.7 en dossiers v2 : nouveaux wheel/sdist/descriptor,
  31 TCP, source/sémantique, copie7→8, doctor, cache/reopen, S4 backup/drill,
  recollecte P-B et relais. Aucun artefact RC renommé, aucune publication/bascule ;
  production4.0.5 maintenue jusqu'au GO distinct de Romain.

## 4.0.7rc1 — candidate ALPHA (2026-10-14), non publiée / non déployée

- Brief compact négocié à corps unique, unités entières ou première phrase/référence,
  parts du budget, priorité tâches/décisions/contraintes et saturation quantifiée.
  Gate P-A acquis sur ceedb5c : 40/40 cas scellés, performance de source p95 193,9 ms
  au rerun préenregistré ; pas de gain d'usage réel démontré.
- Intégrité B2/B3/B4/B5/B9 qualifiée sur f9d3668 : corrections avec CAS de révisions,
  impacts retournés, aperçu lié à l'application, compensation explicite sans
  résurrection d'une donnée oubliée, journal prospectif paginé et tests de panne.
- Gate P-B : 40/40 synthétiques, 160 lignes, 0 invalidation inattendue/lot partiel.
  Limites : MAC exact exclu ; rejeu-oracle candidat pour les défauts non sécuritaires ;
  classement de l'oubli par requête non évalué indépendamment ; hash/relais simulé,
  périmètre non exhaustif ; authenticité locale conditionnelle, non signée.
- SQLite 7→8 : autorité/histoire/reçus/tâches conservés, journal initial vide et
  coverage_start prospective. Pas de downgrade automatique en 4.0.5 après écritures8.
- Correctif du cache d'embeddings : réutilisation conditionnelle au profil attesté
  identique, sans ré-encodage prouvé sur la répétition source d'une copie. La bascule
  4.0.6 avait été annulée ; la production reste 4.0.5. Preuve installée RC à produire.
- Non-vacuité : les dix recherches figées exigent ≥1 hit chacune dans chaque worker.
  Les anciennes égalités sur listes vides ne démontraient pas l'identité des résultats.
- Réglages cosine historiques inertes supprimés des nouveaux plists ; confinement
  visible selon les règles réellement appliquées, pas selon ces anciennes variables.
- README PyPI macOS/Python3.11 explicite, extras [ops,brief], libellé projet commun,
  liens HTTPS Cursor/VS Code ciblant uniquement la future stable 4.0.7.
- Cette RC ne modifie sous v4/src que __version__. Le report des gates sur le commit
  RC exige la recollecte et la qualification installée ; aucune publication/bascule.

## 4.0.6 — publiée sur PyPI (2026-10-12), non déployée sur la production locale

- D0 : métadonnées et liens publics corrigés, manifeste MCP stdio relayé en
  4.0.6 (brouillon non publié), Docker explicitement historique v3, README et
  matrice de 11 clients distinguant configuration, connexion et usage réel.
- D1 : dépendances documents/historique déplacées vers `[documents]` et
  `[legacy-v3]` ; le core neuronal conserve PyTorch/Granite. Les commandes v3
  signalent l'extra manquant ; aucun gain de taille annoncé sans mesure neuve.
- Identité de build embarquée et vérifiée depuis wheel/sdist, source/payload
  contrôlés ; `build_unqualified` si descriptor absent ou modifié. Identité
  exposée dans ready/doctor ; ce contrôle n'est pas une signature de confiance.
- Profil qualifié épinglé exactement : torch 2.10.0, sentence-transformers
  5.2.3, transformers 5.2.0, numpy 2.4.2 et dépendances numériques/tokenizer.
  Quickstart refuse un profil installé différent avant activation. La liste
  de versions ne prouve pas l'équivalence entre toutes les machines.
- Provision explicite Granite/cl100k avec révisions/empreintes, aperçu sans
  écriture, téléchargement uniquement après consentement ; offline par défaut.
- Quickstart macOS : choix des clients, aperçu sans écriture, `--apply`, consentements
  téléchargement/demo séparés, configurations sauvegardées/journalisées,
  restauration sémantique de notre entrée ; refus des fichiers invalides,
  services étrangers et magasins non vides. Aucun job backup planifié implicitement.
- Décision Romain du 2026-10-11 : **installation neuve via quickstart = SQLite
  + tâches**, alternative `--backend jsonl`. Aucune migration implicite des
  installations existantes ; défaut Config JSONL et registre canonique inactif conservés.
- Correctifs de packaging/refus : helper PEP 517 disponible dans le build direct
  et depuis sdist ; extra `legacy-v3` évite le marqueur de version ambigu `v3` ;
  contrôle de tous les marqueurs produits ; identité invalide refusée avant token.
  `--warm` charge réellement la recherche SQLite ; mode froid sans modèle préservé,
  test séparé hash/warm. Qualification TCP par les **28 identités attendues**.
- Préparation initiale `4d0e746` : versions alignées, notes et docs de release
  embarquées, sans nouveau comportement moteur.
- Tests de l'adaptateur d'activation historique : contrat de version 4.0.5
  simulé explicitement dans les fixtures de migration/panne. La garde réelle
  reste 4.0.5 uniquement ; 4.0.6 refusée avant accès au magasin, sans élargir
  la qualification de cet outil. Les installations neuves n'en ont pas besoin.
- Décision Romain du 2026-10-12 : garde disque provision/quickstart centralisée
  dans `min_free_bytes()`, défaut conservateur **5 GB**. Dérogation opérateur
  `MEMORY_V4_MIN_FREE_BYTES` en octets décimaux entiers, minimum **3 GB** ;
  valeur inférieure/invalide refusée explicitement, jamais ignorée. Aperçu :
  max(seuil effectif, pic de provisioning + 1 GB), seuils exposés dans le rapport.
  Plafond de swap 8,5 GB inchangé. Dérogation non recommandée aux utilisateurs,
  non persistée dans les configurations du service ou des clients.
- Harnais de qualification source, artefacts et résolution alignés sur cette
  même garde ; seuil effectif `min_free_bytes` dans chaque rapport. La
  dérogation validée est conservée dans les sous-processus du harnais D1.
- Correction du défaut réel d'installation neuve des 4.0.4/4.0.5 et de la
  candidate pré-fix : `mcp>=1.26` pouvait résoudre MCP 2.3.0, API `list_tools`
  absente. MCP **1.26.0** et fermeture exacte du runtime qualifié désormais
  imposés dans METADATA : 61 core + 4 pour brief, dont transport/pydantic,
  cryptography/filelock et autres transitives. Contraintes/catalogue embarqués,
  contrôle préflight et doctor local/déployé ; périmètre macOS arm64 CPython 3.11.
  Aucun support MCP 2.x ni garantie de sécurité par le seul pinning.
- Quickstart : échec de lancement détecté via runs/dernier code de sortie,
  diagnostic borné de server.err avec token masqué ; arrêt du seul nouveau
  job réattesté, avant modification des configs clients. Évite l'attente de 180 s
  sur l'import SDK en échec ; conserve journal/token/plist/fixtures.
- Gate avant trial : vérification hors ligne du plan pip, puis résolution réseau
  gardée par Claude sur le wheel exact. Le rapport réel du trial du 2026-10-12
  est rejeté avec 39 écarts et 6 paquets inattendus, sans aucune requête réseau
  par le contrôleur. Le nouvel essai reste requis, pas encore déclaré réussi.
- Correction du deuxième défaut de clean install : HF 1.5.0 lit refs/main
  sans strip ; provision écrit désormais exactement la révision sans LF.
  Ref existante comparée en bytes, format différent refusé sans réparation
  silencieuse. Test réel HF cache reader hors ligne sur fichiers synthétiques,
  sans modèle. `embed.py`/encoder_source_sha256 et profil qualifié inchangés ;
  passage d'une revision explicite au chargeur différé à une qualification dédiée.
- Qualification de ce commit/ces artefacts et essai d'installation neuve encore
  requis. Aucun gain de productivité mesuré : L11 non exécuté ; LME-S/BEAM
  descriptifs, profils/limites explicités, aucun classement officiel revendiqué.
  Publication, bascule et GitHub restent soumis aux décisions distinctes de Romain.

## 4.0.5 — ALPHA publiée / déployée (2026-10-11)

- Isolation HOME/XDG/AppData des tests v3/v4 et garde d'écriture dans le HOME réel ;
  correction des callbacks setup historiques pouvant modifier les configs utilisateur.
- Templates MCP relayés ; erreurs préflight retryables avant envoi distinctes des
  résultats incertains après envoi. Aucun rejeu automatique des mutations.
- Qualification : comparaison sémantique de notre entrée dans les fichiers clients,
  SHA strict des fichiers du dépôt. Suites, TCP, copie et relais installés qualifiés.
- SQLite S4 et L7b livrés opt-in : sauvegarde/drill, rollback après nouvelles écritures,
  tâches/CAS, historique et reçus atomiques ; liste filtrée/paginée en SQL au schéma7.
  Mesure 10k par Claude : CAS p95 5,5 ms, list50 p95 0,52 ms ; preuve synthétique.
- Démarrage SQLite/tâches à froid sans modèle ; recherche initialisée explicitement ;
  ready expose retrieval_ready et capabilities.policies.write_mode.
- Romain a approuvé publication/bascule puis activation séparée SQLite+tâches le
  2026-10-11. Cette activation concerne son installation, pas le défaut Config
  du package. Registre inactif et profil auto/MPS/native/batch32/C4 conservés.
- Incident tests 4.0.4 documenté : ne pas exécuter cette ancienne suite avec le HOME réel.

## 4.0.4 — ALPHA (2026-10-11), qualifiée / déployée localement

- Incident de qualification : la suite v3 livrée dans cette sdist peut remplacer
  la configuration Claude Desktop par le serveur v3 et écrire d'autres configs
  locales. Ne pas exécuter les tests de la sdist 4.0.4 sur un profil utilisateur
  réel ; utiliser un utilisateur/conteneur jetable. Correctif prévu en 4.0.5.
  La configuration locale a été restaurée par Claude ; le service 4.0.4 n'est
  pas la cause. Voir `v4/docs/INCIDENT_TEST_HOME_2026_10_11.md`.
- Qualification complète et bascule locale réalisées par Claude avec le GO de
  Romain ; publication PyPI réalisée par Romain, empreintes vérifiées par Claude.

- Verrou serveur de maintenance ; instructions clients alignées, opérations
  destructrices interdites sans activation explicite par l'opérateur.
- Journal durable du relais, statut local des requêtes incertaines même pendant
  panne du catalogue, adoption read-only, rotation bornée sans purge d'incertains.
  Aucun rejeu automatique ; limites de transactions JSONL explicites.
- Rotation du jeton et reconnexion bornées, erreurs explicites, détection d'un
  changement d'identité serveur ; `serverInfo.version` amont conservée.
- Capacités déployées dans `/ready` et doctor ; observations client datées,
  identité/profil/version contrôlés ; diagnostic distinct des preuves de connexion.
- Brief compact par défaut : enveloppe entière ≤6000 octets / ≤1500 tokens
  cl100k_base, validité/portée filtrées, références expansibles, detailed explicite.
  Extra `[brief]` et table locale SHA-256 vérifiée requis, aucun téléchargement
  implicite ; correction du runtime jetable incluant `tiktoken_ext`.
- Registre canonique IDs/alias livré mais INACTIF selon Romain ; aucune fusion
  automatique, aucune réécriture historique. Création de nouveaux projets à
  fluidifier avant activation séparée.
- C4, JSONL et profil auto→MPS/native/batch32/512 inchangés ; SQLite opt-in.
- Compteurs/latences/budgets de qualification locaux ; aucune nouvelle campagne
  ni prétention leaderboard. Qualification source, exact tokens, copie4.0.3→4.0.4,
  et relais installés requise avant GO distincts de publication et bascule.
- Diagnostic BEAM : annotations manquantes distinguées des IDs inexistants ;
  refus pour groupes indépendants insuffisants avant lecture des annotations.

## 4.0.3 — ALPHA (2026-10-10), non publiée / déployée localement

- Bascule exécutée par Claude à 22:36 avec le GO de Romain : sauvegarde qualifiée
  de 1050 éléments, `/ready` 4.0.3, doctor 15 PASS / 0 FAIL. Publication PyPI non autorisée.

- Défauts conservés : C4 scoped_literal + garde 3 ; device auto (MPS sur le Mac
  déployé), précision native, batch 32 ; JSONL par défaut, SQLite S2/S3 opt-in.
- Profil d'encodage attesté : dtypes/devices des paramètres, révision modèle
  connue, versions runtime, empreinte du code encodeur ; visible dans status/ready.
  Un profil inconnu/incomplet/différent reconstruit tous les vecteurs avant lecture.
  Une révision non attestable interdit la réutilisation entre instances.
- Encodage et ajout groupés disponibles explicitement ; aucun résultat CPU/MPS
  historique ne démontre l'équivalence stricte. Pas d'accélération nouvelle activée.
- Pilote de réponses descriptif BEAM observé, C4/BM25 : Luna low lecteur, Astra high
  juge, ChatGPT via codex exec uniquement ; 10 questions, 40 appels maximum, aucun
  score publié avant exécution. Ce juge n'est pas le GPT-4o des publications.
- Qualification des distributions et reconstruction sur copies privées exigées,
  garde fermée jusqu'aux preuves TCP, relais installé et copie/profil/doctor.
  Publication et bascule restent deux GO distincts de Romain.

## 4.0.2 — ALPHA (2026-10-10), publiée sur PyPI

- Doctor installation + registre neuf clients + setup auto-jeton ; erreurs de configuration
  contrôlées, diagnostic SQLite conservé via `doctor --store-only`.
- C4 scoped_literal/garde 3 proposés par défaut ; rollback explicite legacy/0.
  LongMemEval-S : 500 exécutées, 479 avec preuve, 466 clusters ; ΔRecall +0,042
  IC95 [+0,022;+0,061], ΔMRR +0,012 [+0,008;+0,0164]. MiniLM, questions recoupant
  l’oracle : résultat non indépendant, pas une exactitude de réponse ni un classement.
- SQLite S2 transactions/cache/reçus et S3 migration hors ligne réversible livrés opt-in ;
  JSONL reste par défaut. Backup/restore SQLite S4 restent à qualifier.
- Qualification de deux nouveaux artefacts ; garde fermée tant que manquent les preuves
  du relais installé. Activation de production réservée à Romain.
- Voir `docs/releases/v4.0.2.md`, `v4/docs/RELEASE_4_0_2_DECISIONS.md`
  et `releases/4.0.2/QUALIFICATION.md`.
- Évaluation post-publication BEAM 100K du moteur 4.0.x, sur corpus déjà observé :
  Recall@10 C4 0,462 / BM25 0,445 ; écart C4 − BM25 +0,017,
  IC95 [-0,004 ; +0,040] ; critère préenregistré non atteint.
  ΔMRR +0,008, IC95 [+0,003 ; +0,015]. Mesure CPU/bfloat16 ;
  profil de production documenté à l'époque : auto/MPS native.
  Cette mesure est distincte de H2 4.1.0 et ne constitue pas une confirmation
  sur données inédites. Aucun score d'exactitude ni rang leaderboard revendiqué.

## 4.0.1 — ALPHA intermédiaire, publication soumise à qualification finale

- Identité de distribution et des deux moteurs : 4.0.1, sans suffixe rc.
- HTTP local : Host/Origin validés par le SDK MCP ; bearer obligatoire côté serveur,
  chargé depuis un fichier privé ; `/health` et `/ready` authentifiés, identité de build.
- Faits : remplacement sur identité explicite ; déduplication conservatrice par
  texte normalisé identique et portée compatible, jamais par seule similarité.
- Un écrivain moteur par magasin et reçus de requêtes JSONL. Résultat incertain
  après panne intermédiaire : aucune promesse de transaction commune aux fichiers.
- A2 : réparation ciblée sur plan versionné de douze invalidations INC-001/001b,
  simulation par défaut, historique/provenance préservés et trace vérifiable.
- SQLite S1 expérimental derrière Store et drapeau explicite : magasins neufs,
  historique, transactions et tests de panne de processus ; aucune migration.
- Import exact des clients/ops Claude : relais, admin token/health/backup/drill/
  hook/setup et extra `[ops]`. Revues A6 R1–R7 et
  B1–B5 levées ; qualification du relais installé exigée avant publication. Les
  garanties industrielles complètes restent à réaliser en SQLite S2–S5.
- Notices d'exploitation, règles agents et changelog inclus dans les distributions.

La revue A6 ne constitue pas seule un GO de publication. Lire
`v4/docs/A6_REVIEW_6d3f749.md` et `docs/releases/v4.0.1.md` avant toute utilisation
des outils ops. Aucun déploiement/réparation de production effectué par ce lot.

## 4.0.0

Version v4 déjà publiée sur PyPI selon l'opérateur ; moteur v4 et compatibilité v3.
Les corrections ci-dessus répondent aux incidents et à la qualification ultérieure.
