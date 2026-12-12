# Operating a local memory-os-v4 ALPHA

Scope: one user, one machine, several AI clients (Claude Code, Claude Desktop, Codex…) sharing **one** server.
4.0.1 is an **intermediate ALPHA operations candidate**: one writer, authenticated loopback HTTP, encrypted
backups with read-back verification and restore drills, a daily health report and runbooks. Industrial
transaction and durability guarantees (no acknowledged write lost under process/system failures) await the
transactional SQLite store, stages S2–S5 of ADR-001: the JSONL store and request receipts are not atomic across
files.
Install the ops extra: `pip install 'memory-os-ai[ops]'` (adds `cryptography` for encrypted backups).

## 1. Settings (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `MEMORY_V4_DIR` | `~/.memory-os-v4` | Store (the server is its only writer) |
| `MEMORY_V4_URL` | `http://127.0.0.1:8765/mcp/` | Server URL used by the relay, hooks and tools |
| `MEMORY_V4_TOKEN_FILE` | `~/.config/memory-os/http.token` | Bearer token file, regular, owner-only, mode 0600; never printed |
| `MEMORY_V4_BACKUP_DIR` | `~/memory-os-backups` | Encrypted archives (`*.mosb`) |
| `MEMORY_V4_BACKUP_KEY` | `~/.config/memory-os/backup.key` | 32-byte AES-256-GCM key, mode 0600 — created by `memory-os-admin backup-key create` (or by `quickstart --apply` on a new SQLite install); **keep a copy off the machine** |
| `MEMORY_V4_OPS_DIR` | `~/.local/state/memory-os` | Logs, reports, hook state |
| `MEMORY_V4_LOG_LEVEL` | `WARNING` | Server log level (a `logging` level name); other libraries log at `WARNING` and above only, their message withheld (4.4.0) |
| `MEMORY_V4_LOG_FILE` | `$OPS/logs/server.log` (HTTP server with `MEMORY_V4_OPS_DIR` set) | 4.4.0: the shared HTTP server's own log, rotated by size; `-` keeps it on standard error; an explicit value must be absolute. Without `MEMORY_V4_OPS_DIR` (a manual `--transport http`), standard error (code `no_ops_dir`). stdio servers always log to standard error |
| `MEMORY_V4_LOG_MAX_BYTES` | `10485760` (10 MiB) | 4.4.0: size that triggers a rotation, 65536 to 1073741824 |
| `MEMORY_V4_LOG_BACKUPS` | `5` | 4.4.0: archives kept (`server.log.1` … `.N`), 1 to 20 |
| `MEMORY_V4_SERVICE_LABEL` | unset | launchd label; required for consistent (server-stopped) backups |
| `MEMORY_V4_SUPERSEDE_COS` | `0.80` | Set to `1.01` to confine automatic fact supersession (INC-001) |
| `MEMORY_V4_DEDUP_COS` | `0.92` | Set to `1.01` to confine similarity deduplication on 4.0.0 servers (INC-002) |
| `MEMORY_NUDGE_THRESHOLD` | `20` | Tool calls without a save before the Stop hook asks for one |

## 2. Installation (macOS)
```bash
pip install 'memory-os-ai[ops]'
memory-os-admin setup --write-launchd ~/memory-os-launchd   # creates the 0600 token if missing (never displayed)
cp ~/memory-os-launchd/*.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.memory-os-v4.plist
memory-os-admin doctor                                       # read-only check of everything, exit 1 on failure
```
`doctor` checks the token and backup key files, the server (`/health` 200 with the token, 401 without), `/ready`
and the build identity, the launchd job, the strict structure of the store, the last verified backup, and every
known AI client configuration (Claude Code, Claude Desktop, Codex, VS Code / GitHub Copilot, Cursor, Antigravity,
Gemini CLI, Grok CLI, Windsurf): `relay` is OK; `direct-http` will get 401 from a secured server; `legacy-v3` is a
separate old memory. `--json` gives machine-readable output.

`setup` prints the client configuration. All clients go through `memory-os-relay` (stdio), which reads the token
file itself, so no secret is ever written into a client configuration:
- **Claude Code** `~/.mcp.json` and **Claude Desktop** `claude_desktop_config.json` →
  `{"mcpServers": {"memory-os-ai": {"command": "<python>", "args": ["-m", "memory_os_v4.ops.relay"]}}}`.
  Claude Desktop rewrites its config from memory: edit it **with the app closed**.
- **VS Code / GitHub Copilot, Cursor, Antigravity, Gemini CLI, Windsurf, Grok** → snippets printed by `setup`
  (each points to the same relay).
- **Codex** → `codex mcp add memory-os-ai -- <python> -m memory_os_v4.ops.relay`; optionally
  `default_tools_approval_mode = "approve"` under `[mcp_servers.memory-os-ai]` to skip per-call approval.
- **Claude Code hooks, optional** (printed by `setup`; merge them by hand into `~/.claude/settings.json`, no installer
  writes them): `SessionStart` → `memory-os-admin hook session-start` injects the compact project brief (framed as
  data, never instructions); `Stop` → `memory-os-admin hook stop-nudge` asks for a save with atomic facts after
  `MEMORY_NUDGE_THRESHOLD` tool calls without one.
- Shared agent rules: `AGENTS.md` / `CLAUDE.md` at the repository root.

The relay never replays a tool call after a connection loss: the result is reported as *uncertain* (the server may
already have applied it). Do not repeat a mutation until its status is resolved.

### The backup key (4.2.0)
```bash
memory-os-admin backup-key create   # creates the 0600 key if missing; prints its path and a key id, never the key
```
- An existing key is validated (regular file of this user, mode 0600, one link, exactly 32 bytes) and never
  overwritten; an unsafe or malformed file is refused (exit 1) and left as it is.
- The **key id** (16 hexadecimal characters, a domain-separated SHA-256 of the key) identifies a copy without
  revealing it: run the command again on the machine that holds the copy, with `MEMORY_V4_BACKUP_KEY` pointing to it.
- `quickstart --apply` creates it for a NEW SQLite installation only: the preview announces it, the plan digest
  covers it, and `--undo` keeps it (like the token). Copy it off the machine at once: without it, no archive can be
  restored. On an EXISTING installation without its key, a reconfiguration never creates one: the preview says
  `backup_key_missing`; restore your copy, or create a new key explicitly (older archives then stay unreadable).
- Before a new key is created, every directory on its path is checked, and nothing is created otherwise:
  - the path must be absolute and contain no `..`;
  - a link on the path must be owned by root, like `/var` or `/tmp` on macOS. A link of a user is refused, even a
    legitimate one inside HOME or leading to HOME: point `MEMORY_V4_BACKUP_KEY` to the real path instead;
  - the real chain of directories (links resolved) must belong to this user or to root, and be writable by nobody
    else; a root-owned sticky directory such as `/tmp` is accepted;
  - the directory that receives the key, or the missing directories, must belong to this user and be writable by
    nobody else;
  - every directory and every link traversed is checked one step at a time, including those inside the
    target of a link;
  - each missing directory is created with mode 0700 at most: the umask may only make it stricter.
- When `quickstart` reuses an existing key, it must be the very file the preview recorded (device, inode, dates,
  size). A key replaced between the preview and the apply stops the apply (`backup_key_failed` or
  `preflight_changed`), and the file found is left as it is.
- The SQLite backup (`backup --backend sqlite --online --apply`) never creates the key; it refuses while it is missing.
- On a SQLite store, the JSONL backup (`memory-os-admin backup` without `--backend sqlite`) refuses with
  `sqlite_store_needs_s4` **before** creating any key or stopping any service.

## 3. Daily operations
| Job | Command | Schedule (setup default) | Evidence |
|---|---|---|---|
| Encrypted backup | `memory-os-admin backup` | 04:00 (`<label>.backup`) | `$OPS/logs/backup.jsonl`; newest archive of 7 distinct days + 4 distinct weeks |
| Health report | `memory-os-admin health` | 08:30 (`<label>.health`) | `$OPS/reports/YYYY-MM-DD.md`, macOS notification on anomaly |
| Restore drill | `memory-os-admin restore-drill` | monthly and after every upgrade | `$OPS/logs/restore_drill.jsonl` |

Until the transactional SQLite store (ADR-001 S4) ships an online backup, a **qualified** backup needs positive
evidence that no writer runs. A free `writer.lock` is NOT proof of the absence of a legacy writer (4.0.0 ignores
it): a loaded service is booted out and verified gone (job, server process, port) before the copy, and the lock is
then held; an already-stopped service keeps its state and must show no writer process and a closed port. If a
writer that ignores the lock may be running and this proof is missing, the backup refuses and an attested
maintenance is required. Only a service stopped by the backup is restarted. The copied store must pass the
engine's strict structural checks (items, blocks, receipts, metadata) at capture and at read-back; rotation only
considers archives logged as verified and still intact, and never deletes the archive just verified. `--no-stop` produces a labelled, non-qualified diagnostic snapshot. Every archive is read back
(decrypt, safe extract, exact inventory, hashes, item counts) before rotation; SQLite stores are refused.
The health report flags: `/health` or `/ready` not OK (404 on a 4.0.0 server is informational), malformed or
truncated log, **new** fact supersessions while confined, no verified qualified backup (present, unchanged) in
26 h, free disk under 5 GiB.

### Server log (4.4.0, I9)
The shared HTTP server writes its own log, `$OPS/logs/server.log` (`0600`, directory of this user that nobody else may
write), and rotates it itself by size into `server.log.1` … `server.log.5` (10 MiB each by default: about 60 MiB, up
to about 80 MiB while a rotation is deferred — the archives, a staged `server.log.0` and a live file of twice the size —,
a single record larger than the size being written alone; `MEMORY_V4_LOG_*` above). A rotation renames the live file first (`server.log.0`, then `.1`): a `server.log.0` left by a crash is
finished by the next rotation. It is attached once the port is bound: a server that cannot start leaves its error on
its standard error (`server.err`) and creates no file. One writer only (`server.log.lock`): a second server on the
same file keeps its log on standard error. Standard error keeps one JSON line per start (`{"log": "file", ...}` or
`{"log": "stderr", "code": ...}`), the rare notices of the log itself, uncaught exceptions and warnings. On Windows a
program that holds `server.log` open without sharing deletion delays the rotation (notice `rotation_deferred`), and no
archive moves until the live file can; beyond twice the size, records are dropped and their count is written once the
rotation succeeds, or when the server stops (else `{"log": "records_dropped", ...}` on standard error). The service
definitions are unchanged: the old `server.err` (or `server.log` in the store of a `setup` install) was never rotated
and is never touched by the product; when it is large, stop the service, move it away, start the service again. In a
container, `MEMORY_V4_LOG_FILE=-` keeps the log in `docker logs` (`serve` passes the `MEMORY_V4_LOG_*` variables to
the server).

## 4. Runbooks
Base commands: `U=gui/$(id -u)`; stop `launchctl bootout $U/<label>`; start `launchctl bootstrap $U <plist>`.
**After editing a plist, `launchctl kickstart -k` does NOT reload it: use bootout + bootstrap, then check the
process environment** (`ps eww -p <pid> | tr ' ' '\n' | grep MEMORY_V4_`).

- **RB-01 Server does not start / clients disconnected** — `launchctl print $U/<label>`, `tail` the server's
  standard error (`$OPS/logs/server.err`, or `server.log` in the store for a `setup` install: startup failures,
  port in use), then `$OPS/logs/server.log` (4.4.0: what the running server logged).
  Usual causes: port in use; token file missing or not 0600 (a SEC-1 server refuses to start); broken Python env;
  memory pressure. Fix, bootout + bootstrap, `memory-os-admin health`; restart the client app if the relay gave up.
- **RB-02 Inconsistent index** — compare `total`, `bm25_docs`, `vector_count` in `memory_status`. Stop, back up,
  move the derived index files (`embeddings.npy`, `ids.json`, `bm25.json`, `entities.json`, `chunk_map.json`) aside,
  restart (they are rebuilt). Never touch `items.jsonl`.
- **RB-03 Disk almost full** — never delete the store or the last valid backup; free space elsewhere; check that
  `items.jsonl` ends with a newline (otherwise RB-08).
- **RB-04 Backup / restore** — drill: `memory-os-admin restore-drill` (temp dir + temp server on port 8799; use
  `--no-server` under memory pressure). Real restore (S1 incident only): stop; rename the store to
  `.failed-<date>`; extract the chosen archive (`memory_os_v4.ops.backup.extract`); `verify_manifest`; start;
  health + witness search; reconcile writes made after the backup from the failed copy — never overwrite blindly.
- **RB-05 Abusive supersession / deduplication** — confine both (`MEMORY_V4_SUPERSEDE_COS=1.01` and, on 4.0.0,
  `MEMORY_V4_DEDUP_COS=1.01` in the plist; bootout + bootstrap; check the process environment). Residual risk on
  4.0.0: the exact-hash deduplication path remains, and confinement does not recover captures already lost. List
  affected items from the health report; repair offline with the maintenance tooling (simulation first, exclusive
  lock, trace), never by rewriting the log.
- **RB-06 Version rollback** — consistent backup first; point the service back to the previous release; for a
  storage-format change follow ADR-001's rollback (never reopen newer data with older software without
  reconciliation).
- **RB-07 Secret stored in memory** — `memory_forget` immediately; physical purge with the purge tool when available;
  **rotate the secret at its source** (the only certain protection); check the next backup does not reintroduce it.
- **RB-08 Truncated log / interrupted migration** — a truncated line means an **uncertain result**, not
  necessarily an unacknowledged write: freeze all writers, preserve a full copy of the store with its hashes,
  compare with the clients' witness logs / request receipts, then run an authorised recovery. Never delete or
  move the line automatically, never assume it was not acknowledged. Migrations never modify their source —
  restart from it; drill RB-04 before resuming heavy writes.

Incidents: severity S1 (loss, corruption, leak, abusive invalidation) → confine immediately, freeze writes,
post-mortem within 48 h; S2 (prolonged outage, stale backup) → same day; S3/S4 → backlog.


## Candidate 4.0.2 : diagnostic et limites de SQLite

`memory-os-admin doctor` fournit le diagnostic complet (HTTP loopback authentifié,
configuration de neuf clients, magasin, backups). `--json` expose les mêmes checks ;
`--store-only` conserve le diagnostic local S3 sans HTTP ni lecture de configs.
Une configuration relay détectée ne prouve pas un handshake ; absence de fichier = WARN.
Claude Code user scope : `~/.claude.json`, commande `claude mcp add --scope user` ;
les configurations local/projet/managed peuvent la supplanter. Les recettes Grok/
Antigravity doivent être vérifiées avec le client installé ; aucun CLI fournisseur exécuté
par setup. Setup crée exclusivement un jeton absent et refuse un existant invalide.

JSONL reste le défaut. SQLite S2/S3 est expérimental opt-in ; doctor/health reconnaissent
sa base et exposent la rétention/octet des reçus. La commande backup actuelle refuse
SQLite : sauvegarde via API backup et restore-drill S4 sont un prérequis de bascule.
C4 par défaut est une proposition du paquet, voir RELEASE_4_0_2_DECISIONS.md ;
installation, activation C4 et migration SQLite exigent chacune le GO opérateur.

## Candidate de développement : correction après audit production

La recommandation CPU du lot précédent est retirée : production est déjà
auto→MPS. La candidate préserve de nouveau `device=auto`. Un pin explicite
`MEMORY_V4_DEVICE=mps`, sans changement de précision/batch, est recommandé
après GO opérateur. Service installé et magasin restent inchangés.

La variante MPS **float32/batch4** reste distincte du profil natif/batch32 du
service : le lot BEAM complet a réussi
ses objectifs de performance, mais **échoué l'équivalence préenregistrée**.
Contrat complet, séparation/reconstruction des caches, retour CPU, gardes et
GO nécessaire : [MPS_PRODUCTION_ALIGNMENT_V1.md](MPS_PRODUCTION_ALIGNMENT_V1.md).
La candidate reconstruit les vecteurs JSONL sans profil complet avant recherche ;
qualification sur copie requise avant déploiement, même avec device inchangé.
Aucun basculement automatique.

## Candidate 4.0.4 — reçus et journaux du relais (L3 v2)

Non déployé par cette documentation. Le serveur compatible doit précéder le nouveau
relais : les mutations vers un serveur legacy sans `l3-v2` sont refusées, les
lectures restent possibles. Ne pas substituer le relais candidat à la production
4.0.3 avant qualification sur copie et GO. Une rotation de jeton ne rejoue jamais
une mutation ; les contrôles de permissions 0600 restent obligatoires.

Après une réponse incertaine : **ne pas répéter la mutation**, même si une recherche
ne trouve rien. Appeler `memory_request_status` sans ID via le relais pour obtenir
les identités locales non résolues, puis avec le `request_id`. Si plusieurs
identités correspondent, préciser les champs retournés (scope/hash/instance).
`completed` retourne le reçu sans réexécution ; `pending/not_found/unknown/conflict`
exigent une réconciliation opérateur. L'absence n'autorise jamais le rejeu.
Un appel direct sans ID au serveur expose seulement ses capacités : le serveur
ne lit pas les journaux locaux. Après panne au démarrage initial du relais,
utiliser `memory-os-admin doctor` pour consulter les journaux orphelins.

Les journaux sont privés, sous `$MEMORY_V4_OPS_DIR/relay` (défaut
`~/.local/state/memory-os/relay`), un fichier par instance. `MEMORY_V4_CLIENT_ID`
étiquette le client, sans servir d'ACL. Setup fournit désormais cet identifiant,
ainsi que les snippets Zed (`context_servers`, `source=custom`) et Devin Desktop
(`mcpServers`). Le registre conserve séparément le chemin historique Windsurf.
Doctor vérifie la **configuration**, pas une connexion/app authentifiée réelle.
Zed JSONC avec commentaires/virgules finales est pris en charge en lecture.
Aucun fichier client existant n'est réécrit par ces changements.

Rétention du journal actif : résolus, 30jours ou10MiB par défaut, configurables
par `MEMORY_V4_RELAY_JOURNAL_MAX_DAYS/MAX_BYTES`. Les entrées non résolues peuvent
dépasser la borne et ne sont jamais supprimées. La rotation d'un journal vivant
appartient uniquement à son propriétaire ; l'adopteur n'écrit jamais dans un
journal mort. Pour les journaux clos, entretien séparé **sur copie d'abord** :

```sh
# Simulation (sans serveur, sans accès au magasin).
python -m memory_os_v4.ops.request_journal --directory /chemin/copie-journaux
# Après vérification : rétention sur cette copie, sous locks ; incertains conservés.
python -m memory_os_v4.ops.request_journal --directory /chemin/copie-journaux --apply
```

Ne pas supprimer/réparer manuellement un journal incertain pour débloquer un ID.
Les journaux actifs sont ignorés par l'entretien. Doctor montre taille, âge,
orphelins incertains, erreurs et nombre de writers actifs non inspectés. Aucun
job automatique de rétention n'est installé par cet incrément ; Claude proposera
son raccordement local après qualification/GO. Le statut local expose aussi les
latences append/fsync/rotation par phase, sans conversations ni réponses.

Contrat complet, limites JSONL/restauration et matrice :
[CONTRACTS_L3_L4_v2.md](CONTRACTS_L3_L4_v2.md).


Correctif candidate incrément2b : une session de relais conserve désormais le
catalogue d'outils chargé au démarrage (attente maximale5s). Les redécouvertes
MCP nécessaires à la validation d'un statut local n'appellent plus le serveur.
Le statut local reste annoncé même si le préchargement échoue ; un catalogue
caché n'est pas une preuve de santé/authentification du serveur. Redémarrer la
session cliente pour adopter de nouvelles définitions d'outils. Les écritures
restent soumises aux contrôles habituels, sans rejeu automatique.

## 4.1.0 (en développement) — profil lexical : avertissements d'exploitation

Contrat : `LEXICAL_PROFILE_4_1_0.md`. Non publié, non qualifié ; `quickstart`, `provision` et `doctor` ne sont
pas déclarés compatibles avec le profil lexical.

- **Un store lexical n'a pas de retour arrière 4.0.x.** Une 4.0.x ouvre un store lexical sans avertir, encode
  tout le corpus et écrit `embed_model`, `dim`, `embed_compute_profile` et sa version. La 4.1.0 refuse ensuite ce
  store (`store_profile_contaminated`) dans les deux profils, sans le modifier ni le réparer : restaurer la
  dernière sauvegarde 4.1.0. Revenir à une 4.0.x suppose de reprendre le store sémantique ou la sauvegarde
  d'avant 4.1.0.
- **Sauvegarde obligatoire** avant de créer un store lexical à côté d'un store existant.
- **Aucune conversion** entre profils, dans aucun sens, et aucun outil de conversion : changer de profil = créer
  un store neuf et y réécrire les sources par les API publiques.
- Refus à l'ouverture (`ValueError` avec attribut `code`), toujours avant toute écriture :
  `store_profile_mismatch` (store de l'autre profil ou marqueur invalide), `store_profile_contaminated`,
  `store_profile_unverifiable` (profil illisible : fichier qui n'est pas une base, métadonnées invalides, paire
  `-wal`/`-shm` incomplète, fichier annexe sans base ; ou store modifié pendant l'ouverture). Ce dernier refus
  s'applique **aussi au profil sémantique**.
- Création interrompue avant le marquage d'un store lexical : le fichier vide est sans marqueur, donc refusé par
  le profil lexical. Vérifier qu'il est vide, supprimer ce dossier, recréer.
- Installation : le cœur du paquet ne contient plus la fermeture ML. Profil sémantique :
  `pip install -c qualified_runtime_constraints_v1.txt "memory-os-ai[semantic,ops,brief]"`. Sans l'extra
  `[semantic]`, l'ouverture sémantique échoue avec `semantic_dependency_missing` ; il n'y a aucun repli
  automatique vers le profil lexical.
