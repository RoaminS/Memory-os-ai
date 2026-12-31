# L3/L4 — contrat v2, incrément 2 de la candidate 4.0.4

2026-10-11. A1–A5 acceptés, avec la précision opérationnelle A4 ci-dessous, contresignée par Claude le 2026-10-11.
Remplace le contrat proposé v1 pour cette implémentation ; v1 reste une archive.
Pas de nouvelle release, activation, campagne ou changement de production.

## 1. Identité, prévalidation et reçus

Le relais attribue un UUID par appel logique ou conserve le `request_id` explicite
(1–200 caractères). Un nouveau message n'est pas identifié à une ancienne
intention par similarité. Le même texte avec un nouvel ID reste un nouvel appel.

A3 : `raw_args_sha256` = SHA-256 du JSON des arguments effectivement reçus,
`request_id` exclu, clés triées, `ensure_ascii=False`, séparateurs `(',', ':')`,
`allow_nan=False`. Aucune valeur par défaut ni résolution de scope côté relais.
L'opération figure séparément. Le serveur conserve aussi `fingerprint`, SHA-256
canonique historique, autorité pour l'idempotence/conflit. L'alias compact est
normalisé par le serveur uniquement.

Une prévalidation **en lecture seule** appelle directement en amont
`memory_request_status({operation, arguments})`, sans ID au niveau supérieur.
Le serveur valide le modèle, résout le scope, puis retourne `contract=l3-v2`,
`store_instance_id`, `scope` (chaîne JSON canonique opaque pour le relais),
`operation` canonique, `raw_args_sha256`, `replay_permitted=false`.
Aucun reçu ni mutation métier. Les arguments ne sont jamais journalisés.
Les capacités legacy ou ambiguës bloquent la mutation avant envoi.

Le UUID `meta.store_instance_id` est créé sous le verrou du writer à l'ouverture
initiale de cette version et persiste dans les sauvegardes/migrations de méta.
Cette inscription **n'atteste pas rétroactivement** les reçus legacy ; elle
identifie une lignée, pas la fraîcheur d'un snapshot. Une restauration ancienne
conserve éventuellement ce UUID : son absence de reçu ne permet jamais le rejeu.
Les valeurs brutes et l'identité sont inscrites dans le reçu pending/final JSONL
ou dans le reçu final de la transaction SQLite. Les appels Python historiques
sans attestation brute restent consultables comme `unknown/legacy_unattested`.

## 2. Journal local, adoption et rétention

A1 : un journal 0600 par processus, parent 0700,
`$MEMORY_V4_OPS_DIR/relay/<MEMORY_V4_CLIENT_ID>-<uuid>.jsonl`.
Défaut OPS_DIR : `~/.local/state/memory-os`. Le nouveau setup fournit le client ID ;
les configurations existantes restent compatibles avec le libellé `unknown`.
Surcharge facultative `MEMORY_V4_RELAY_JOURNAL_DIR`.

Un `.lock` compagnon est détenu pour toute la vie du writer. L'adoption acquiert
ce verrou exclusivement sans attendre ; un writer actif n'est pas adopté.
Le PID est informatif : `flock`, libéré par le noyau à la mort du processus,
protège aussi contre la réutilisation d'un PID. Symlinks, mauvais propriétaires,
permissions, liens multiples, lignes tronquées/checksums invalides sont refusés.
Les enregistrements sont chaînés et vérifiés. Une chaîne n'est pas une signature
contre un attaquant ayant les droits du même utilisateur.

`prepared` fsync → `sending` fsync **avant** l'appel métier → `completed` fsync
avec hash de réponse, sinon `blocked` ou dernier `sending` conservé. Un échec
fsync après réponse serveur reste incertain ; le journal est empoisonné et bloque
les nouvelles mutations. Un crash en prepared n'autorise pas de rejeu non plus.
Les arguments, résultats, conversations, jetons et secrets ne sont pas conservés.
Un journal valide ne prouve pas que son fichier n'a jamais été supprimé.

L'adopteur ne modifie pas les journaux orphelins. Une résolution obtenue par
statut serveur est enregistrée dans **son propre** journal ; elle masque
l'incertitude correspondante lors du prochain inventaire, sans effacer l'original.
Aucun statut absent, inconnu ou conflit ne résout une incertitude.

A4 : rotation du journal actif à 30 jours ou 10 MiB par défaut ; bornes via
`MEMORY_V4_RELAY_JOURNAL_MAX_DAYS` et `MEMORY_V4_RELAY_JOURNAL_MAX_BYTES`.
Les états non résolus ne sont jamais purgés et peuvent dépasser le plafond.
**Précision contresignée par Claude le 2026-10-11 :** la rétention des journaux clos est un entretien
séparé, sous verrou exclusif, exécuté par l'opérateur ; l'adoption reste réellement
en lecture seule. Commande de simulation puis `--apply` dans OPERATIONS.md.
Son raccordement à un job local appartient à Claude, après qualification/GO ;
cet incrément n'installe aucun job et ne prétend donc pas à une purge automatique
à 30 jours des journaux orphelins. Une résolution expirée peut faire réapparaître
un ancien pending : consulter à nouveau le reçu, jamais rejouer.

A5 : nombre, échantillon borné aux 256 derniers timings par phase et p95 observé
exposés dans le statut local (`fsync_ms`). Ils couvrent append/fsync/rotation,
sans texte utilisateur. Coût total prepared+sending mesuré séparément par le
script de qualification. Le futur p95 ≤250 ms de L9 n'est **pas** qualifié par
ces mesures hash-only ni par les seules latences du journal.

## 3. Consultation et signaux

A2 : sans ID **via le relais**, l'outil liste les appels locaux non résolus,
y compris les orphelins du même endpoint. Les autres relais actifs ne sont pas
inspectés comme des orphelins. Le compteur ne prétend pas couvrir ces processus.
Doctor rapporte nombre d'orphelins incertains, fichiers illisibles, relais actifs,
taille totale et âge. Le relais ajoute au champ `text` du brief un avis concis
lorsqu'il existe une incertitude ou une erreur de journal. L1a devra préserver
cet avis lors de sa future réduction du brief.

Avec ID seul via relais, l'identité provient du journal. Une ambiguïté renvoie
unknown. Un appel direct au serveur doit fournir ID, scope, opération,
raw_args_sha256 et store_instance_id. Le serveur seul ne voit jamais les journaux
locaux : sans ID ni arguments de prévalidation, il expose seulement ses capacités.

**Amendement 4.5.0 (Lot 3).** Argument facultatif `project` : un reçu d'un autre
projet, ou de tout le magasin, reçoit la réponse d'un reçu absent (serveur :
`not_found` ; relais : `unknown`), quel que soit son état. Sans lui, rien ne change
pour un appel direct, dont le `scope` nomme le projet, donc pour un relais 4.4.x. Via un relais
4.5.0, l'ID seul d'un appel d'une autre session donne son statut sans son
résultat (`project_required_for_result`) ; `project` ou `scope` le donne. Le relais
compare `project` à la valeur inscrite au journal ; sinon (un alias) il la fait
résoudre par le serveur (prévalidation d'un `memory_forget` jamais envoyé) et ne
l'envoie jamais telle quelle en amont. Non résolue : `project_unresolved` et son code.
Les appels de la session restent les siens, quel que soit `project`. Un reçu implicite dont les arguments concordent : `unknown`,
`implicit_receipt_without_result` (une erreur interne jusqu'à la 4.4.1).

| Statut | Preuve / action |
| --- | --- |
| completed | Reçu final durable correspondant ; résultat original, sans nouvel effet. |
| pending | JSONL potentiellement partiel ; réconciliation opérateur. |
| not_found | Pas de reçu présent ; aucune conclusion sur l'histoire de l'appel. |
| unknown | Magasin différent, identité incomplète ou reçu legacy. |
| conflict | Même ID/scope avec empreinte/opération brute incompatible ; pas de résultat divulgué. |

Toujours `replay_permitted=false`. Une différence de représentation brute peut
produire conflict malgré une équivalence canonique : conservateur, aucun second
effet autorisé. Le statut ne crée ni reçu, ni transaction d'écriture. Initialiser
un moteur froid demeure une ouverture normale avec réconciliation de caches :
la lecture sans modification est mesurée **après initialisation** du moteur.
Le jeton commun n'est pas une ACL multi-utilisateur.

## 4. Partie L4 nécessaire et limites

Le propriétaire unique de session/transport est conservé. Fichier de jeton relu
et validé avant chaque opération ; remplacement détecté avant l'envoi suivant,
une seule reconnexion pour rotation répétée, jamais de coupure intentionnelle
pour rejouer une mutation. Fichier absent/invalide : refus explicite.
Liste d'outils et lectures reconnues peuvent être reprises au plus une fois.
Les mutations, même après 401/coupure, ne sont jamais reprises automatiquement.
**Amendement 4.5.0 (Lot 2, D4) : P5 abrogé pour les seules indisponibilités
transitoires, dans `memory-os-relay` seulement.** Port fermé, connexion perdue,
absence de réponse dans une borne, HTTP 429 et toute erreur 5xx, serveur dont le magasin
n'est pas encore ouvert (`engine_initializing`, vu comme `upstream_not_ready`) :
la session stdio s'ouvre et reste ouverte, un appel répond une erreur avec son
code et « nothing was sent », et le relais se reconnecte en tâche de fond par
tentatives uniques, aux pauses croissantes et plafonnées. Même magasin et autre
version du serveur : revérification complète (nom, sonde du magasin), puis
reprise. Tout le reste de l'amendement P5 ci-dessous est conservé : réponse qui
n'atteste pas `l3-v2`, jeton, authentification, `host_rejected`, autre service
qui répond, autre magasin. La fenêtre résiduelle entre la prévalidation et la
mutation est fermée par l'en-tête `Memory-OS-Expected-Store` quand le serveur
l'annonce (en-tête de réponse `Memory-OS-Expected-Store-Contract: sha256-v1` ; le
corps `l3-v2` ne change pas) ;
un serveur antérieur l'ignore et la fenêtre demeure. Une réponse `ok: false`,
`outcome: not_started` à une mutation envoyée, confirmée par l'absence de reçu
dans le même magasin, clôt l'entrée du journal (`blocked`, l'état de la 4.4.0, avec
une empreinte fixe que seul un lecteur 4.5.0 lit : pour un lecteur 4.4.x, elle reste
incertaine) ; un reçu présent l'emporte sur la réponse. Magasin pas encore ouvert : `outcome:
unknown`, rien n'est clos, réessayer avec le même `request_id`.

**Amendement 4.4.0 (Lot 5, P5) : fail-closed.** Un relais 4.4.0 ne sert rien à
un amont qui n'atteste pas `l3-v2` : il refuse de démarrer après sa séquence de
reconnexion bornée (`identity_unverified`, sortie 1), lectures comprises.
Un autre service sur le port est refusé lui aussi, avec le code de sa réponse :
`upstream_unavailable` (une erreur HTTP, une réponse codée), `connect_timeout`
(un `initialize` jamais répondu), `authentication_rejected` (un 401 qui n'est
pas celui du serveur mémoire).
La sortie de chaque connexion du relais (le `DELETE` qui termine la session
MCP, le client HTTP) est bornée par `OWNER_CLOSE_S` (5 s), au démarrage comme
en cours de session : un tel amont qui retient aussi ce `DELETE` reçoit le
même refus `identity_unverified` (sauf s'il fait traîner ses réponses au point
que les tentatives et leurs sorties dépassent l'attente du démarrage :
`connect_timeout`, sortie 1 dans la même borne de 39,75 s), et un amont qui le
retient en cours de session ne bloque jamais la requête suivante : il la
retarde d'au plus cette borne avant sa séquence de reconnexion bornée, plus au
plus cette borne pour chaque tentative de cette séquence qui échoue face à lui ;
une lecture de contrôle (`memory_status`, statut d'une requête journalisée,
ressources), bornée par `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S` (4 s par défaut,
moins que ces 5 s), peut alors finir `control_timeout` (c'est une lecture :
relire est sans risque).
Jusqu'à 4.3.1, un serveur legacy pouvait encore servir les lectures (ses
mutations protégées étaient refusées). Les serveurs 4.0.5 et suivants, 4.0.7
compris, ont `l3-v2` : ils ne sont pas concernés. Déployer un serveur compatible
avant les nouveaux relais.

Identité amont (amendement 4.4.0) = `serverInfo` (nom, version) +
`store_instance_id`. À chaque connexion, un `serverInfo` différent de la
référence verrouille sans autre requête ; sinon `memory_request_status {}`
(contrat `l3-v2`, lecture sans reçu) atteste le magasin avant tout service. La
même sonde précède chaque requête sur la même session, sauf une mutation
journalisée (sa prévalidation atteste le magasin et est comparée à l'identité
vérifiée, première mutation de la session comprise) et le préchargement du
catalogue de la session (`tools/list` ne lit pas le magasin). Changement →
`identity_changed`, maintenu (montée de version du serveur comprise) jusqu'à une
nouvelle initialisation cliente après revue opérateur. La version du serveur
n'est comparée qu'à chaque connexion du relais : un serveur relancé dans une
autre version sur le même magasin pendant que le relais reste connecté est
servi jusqu'à la reconnexion suivante. Fenêtres résiduelles non vues : entre la
sonde et la requête qu'elle précède, et entre la prévalidation d'une mutation
journalisée et la mutation (deux requêtes) ; une mutation qui atteint un autre
magasin dans cette fenêtre y est appliquée et journalisée `completed` sous
l'identité vérifiée, la requête suivante verrouille (en-tête serveur : 4.5.0).
Chaque requête amont est bornée deux fois par `MEMORY_V4_RELAY_CALL_TIMEOUT_S` :
sa remise au transport HTTP (un amont qui glisse un `ping` dans une réponse puis
retient la réponse du client bloque le transport : toute remise suivante
attendrait), puis sa réponse : 600 s au plus par requête avec les valeurs par
défaut, puis `OWNER_CLOSE_S` pour quitter la connexion (`call_timeout`,
connexion traitée comme perdue : une mutation n'est jamais reprise, non envoyée
si sa prévalidation a échoué (non remise, sans réponse, refusée, réponse codée),
incertaine dès que la mutation elle-même est en cours de remise ; une lecture
est reprise une fois ; une remise retenue sur la connexion, même absorbée par
la requête en cours (la lecture du reçu d'une mutation à comparaison refusée),
met fin à la connexion une fois cette requête répondue). Un appel d'outil enchaîne plusieurs requêtes amont (la
sonde, bornée en tout par `MEMORY_V4_RELAY_CALL_TIMEOUT_S` ; l'appel ; la lecture
du catalogue par laquelle le SDK MCP valide un résultat ; la prévalidation ; la
mutation ; la lecture d'un reçu) : sur une connexion établie, au plus 5 fois
cette borne pour un appel qui n'est ni une mutation journalisée ni une lecture
de contrôle (bornée en tout par `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`), 8 fois
pour une mutation journalisée, 12 fois pour une mutation à comparaison
(`memory_task_create`, `memory_task_update`, `memory_block_compare_and_set`,
`memory_forget`) dont la réponse n'est pas un succès ; une lecture reprise y
ajoute 4 fois cette borne, la sortie de la connexion et une séquence de
reconnexion (chaque tentative : sa connexion, `MEMORY_V4_RELAY_CONNECT_TIMEOUT_S`,
sa sonde, `MEMORY_V4_RELAY_CALL_TIMEOUT_S`, sa sortie, `OWNER_CLOSE_S`, plus les
pauses : 1233,75 s au plus avec les valeurs par défaut) ; une lecture reprise
une fois dure donc au plus 3938,75 s, et au plus 4877,5 s si elle a d'abord
attendu sa propre séquence de reconnexion (5 + 1233,75 + 1200, puis autant pour
sa reprise), ces chiffres à fichier de jeton inchangé (chaque rotation du jeton
vue avant l'envoi d'un appel relayé ajoute une sortie et une séquence,
1238,75 s, au plus une fois par appel relayé : une mutation journalisée,
prévalidation, mutation et lecture du reçu comprises, est un seul appel ; une
lecture reprise une fois en compte deux). Une réponse codée (tout
`Content-Encoding` autre qu'`identity`) est refusée à ses en-têtes, jamais lue
ni décodée
(`upstream_unavailable`) ; le volume d'une réponse en clair n'est pas plafonné
(point B).
Le handshake d'une session cliente existante n'est pas réécrit silencieusement.
Un statut local sans ID reste accessible sur un relais déjà démarré pendant une
panne. Au démarrage initial sans serveur vérifié, le relais échoue après la
séquence bornée : doctor reste le canal local de diagnostic. L4 complet doit encore traiter/qualifier toutes les
capacités, les diagnostics persistants de version et les hôtes clients réels.

## 5. Matrice et preuve physique restant à Claude

| ID | Preuve locale | TCP à exécuter / limite |
| --- | --- | --- |
| C01 | processus tué après prepared/sending ; fsync injecté aux 3 phases | fsync réel mesuré sur clone, pas SLA production |
| C02 | coupures avant, pendant, après effet, aucun rejeu | `test_C02_C04_C08_disconnect_and_new_relay_adopts_journal` |
| C03 | deux backends : même ID, conflit, scope distinct, alias | retries HTTP existants |
| C04 | pending JSONL après interruption et réouverture | cas partial du test ci-dessus |
| C05 | rollback SQLite, copie ancienne, legacy, corruption/perms | contrôles magasin copiés ; S4/L6 restent séparés |
| C06 | snapshot ancien avec même ID de lignée → not_found, replay=false | pas de qualification L6 de restauration industrielle revendiquée |
| C07 | rotation/invalidité avant send, tests sécurisés auth existants | 30 cycles restart+rotation, contrôle ≤5 s après /ready ; absent/0644 |
| C08 | annulation, crash, réponse perdue, sending retrouvé | cas committed/partial ci-dessus, nouveau processus relais |
| C09 | legacy et identité/version remplacée | handshake réel des tests relay existants |
| C10 | fsync échoue avant send/après effet, poison bloque | panne disque injectée, pas saturation du disque réel |
| C11 | statuts répétés sans write ; mauvais scope/hash/endpoint | middleware auth HTTP existant (401/Host/Origin) |
| C12 | deux vrais processus, locks, IDs distincts, changement horloge | sérialisation moteur HTTP existante ; timings monotones |

Les matrices unitaires ne remplacent pas la mesure physique TCP et ne qualifient
pas les clients GUI. Commande complète : QUALIFY_404_INCREMENT2.md.

Précision livraison stdio : `recent_completed` (20 identités au maximum) permet
également de retrouver un ID généré si le relais meurt après son fsync completed
mais avant la livraison au client. Ces entrées ne gonflent pas le compteur
incertain. Le statut serveur reste requis pour récupérer la réponse originale.
La mesure fsync ne simule pas une coupure secteur.


## Correctif incrément 2b — découverte locale pendant une panne

La qualification TCP de474b09b a échoué sur2/1248 cas : le SDK reliste les outils
pour valider un résultat. Le handler local de statut fonctionnait, mais cette
redécouverte dépendait du serveur arrêté. La première livraison n'est donc pas
qualifiée pour ce scénario ; son rapport `ok=false` reste conservé.

Le catalogue est désormais préchargé une fois après le handshake amont et reste
figé pour la session cliente. `tools/list` est ensuite entièrement local, y
compris si une opération bloque le propriétaire amont. Le descripteur de
`memory_request_status` appartient toujours au relais ; un outputSchema amont
ne doit pas invalider son inventaire local. Les descripteurs retournés sont des
copies indépendantes. En cas d'échec du premier préchargement : seul le statut
local est annoncé ; aucune capacité distante n'est inventée.

L'attente du préchargement est bornée à5s. Cette borne ne prétend pas annuler une
opération déjà prise par le propriétaire amont ni qualifier toutes les latences
L4. Un nouveau catalogue amont nécessite une nouvelle session cliente. Les
contrôles d'identité/version, d'authentification et de non-rejeu restent actifs
sur les appels ; consulter un catalogue caché n'atteste pas la disponibilité du
serveur. Le démarrage sans handshake initial reste une limite de L4.
