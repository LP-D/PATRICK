# Réception des runs au fil de l'eau (étape 2) : plan

**But :** chaque passage de `patrick sync auto` range dans la base locale les lots `runs/<autre pc>/NNNNNN` pas encore reçus, même PATRICK ouvert et pendant un entraînement.

**Conception :** [2026-12-12-envoi-par-run-design.md](../specs/2026-12-12-envoi-par-run-design.md), §5 « Réception ». Étape 1 : PR 153. Exécution dans la session, sans sous-agent. Branche `feat/reception-par-run`.

## Précisions trouvées en lisant le code

1. **« Pas encore vu » s'écrit dans la base locale**, table `sync_received` (migration 0072), dans la même transaction que la fin du lot. Un fichier d'état mentirait après une restauration de la base : des runs manqueraient sans que rien ne le dise. Un run supprimé ici après réception ne revient pas.
2. **Petites transactions, au lieu d'une par lot.** La conception disait « tout passe ou rien ». Le lot le plus lourd (58 Mo compressé) n'a jamais été mesuré, et la base a déjà perdu 47 runs sur « database is locked ». Un run arrive entier ou pas du tout ; un lot coupé reprend aux runs qui manquent ; `sync_received` n'est écrit qu'à la fin.
3. **Les modèles sont copiés avant le run**, dans `models/<pc>-<lot>-<essai>/` : un run visible a donc toujours son modèle, et une reprise retrouve les fichiers déjà copiés. Un modèle annoncé absent garde ce chemin, qui ne mène à rien : son ancien chemin relatif pourrait tomber ici sur le modèle d'un autre run.
4. **Les cours sont rangés à la réception, pas au lancement.** La conception l'interdisait faute de verrou sur `_index.json` ; il existe depuis la PR 154. Une version reçue n'est jamais placée en dernier si la clé existe ici (`store_index._place`). Même règle pour la fusion classique, qui ajoutait en fin de liste.
5. **Référence de dérive** : elle décrit le champion précédent et ne voyage pas dans les lots. Quand un champion reçu en remplace un autre, elle est retirée, comme `champions.promote_ahead_shadows` le fait déjà.
6. **Les lots d'un PC se reçoivent dans l'ordre** : `journal.verify` contrôle la chaîne des lignes importées dans l'ordre où elles sont entrées. Pour distinguer un lot en retard sur le Drive d'un envoi coupé (dont le numéro est sauté), chaque nouveau `.json` porte `previous`, le numéro du lot précédent. Absent des 56 premiers, qui se suivent : y valoir `number - 1`.
7. **Un seul réglage** `sync_packets` pour l'envoi et la réception. La tâche horaire lance `--only push` : la réception y a lieu aussi, comme celle des fonds et du patrimoine. Pas au lancement (`--only pull`), qui retiendrait l'ouverture de PATRICK.
8. **Écho des registres** : `trial_registry` et `holdout_access` n'ont pas de marque d'origine. L'autre PC renverra une fois les lignes reçues, la réception les reconnaît et ne les ajoute pas. Accepté.
9. **Un champion dont le run n'est pas encore ici est mis de côté**, table `sync_champion_pending`. Il n'est annoncé qu'une fois, et l'envoi tient pour connus les runs de la publication complète, que ce PC n'a peut-être pas encore fusionnée (cas réel le 13/12). Réessayé à chaque passage, donc après chaque fusion classique ; appliqué avec sa date d'origine, sinon il repartirait dans l'autre sens ; retiré quand le champion d'ici est au moins aussi récent.
10. **Un seul verrou** pour l'envoi, la réception et la fusion classique : `merge_databases` lit les runs d'ici avant sa transaction, un run reçu entre-temps ferait échouer toute la fusion.
11. **Place pour la sauvegarde** : modèles et cours vont sur le disque des sauvegardes. Un lot est reporté s'il ne laissait plus la taille de la base + 2 Gio. Sans cela : sauvegarde refusée, donc mise à jour refusée, donc fonds de l'autre PC refusés (déjà arrivé).

## Contraintes

- Jamais la vraie base, le vrai magasin ni le vrai Drive dans un test.
- Aucune écriture sur le partage pendant la réception.
- `receive` ne lève jamais : un échec est noté dans `out["skipped"]` et repris au passage suivant.
- Un lot de schéma plus récent est laissé, et dit.
- Les chemins d'un `.json` viennent d'un autre PC : `sync_tree.safe_rel` et `core._local_target` les contrôlent.

## Ce qui risque de casser

- Le lot est visible mais pas ses modèles (Drive recopie dans le désordre) : attendre, ne rien écrire.
- L'ordinateur s'éteint au milieu d'un lot : le passage suivant finit, sans doublon.
- Les deux PC ont promu un champion sur la même cellule : le plus récent gagne, sur les deux.
- Un run déjà arrivé par la publication complète : ni doublon, ni modèle recopié, mais le champion annoncé s'applique.
- Un entraînement écrit pendant la réception : ses numéros d'essai ne se mélangent pas à ceux du lot.

## Tâche 1 : la base (`sync/merge.py`, migration 0072)

- `0072_sync_received.sql` : `sync_champion_pending(target, horizon, run_id, promoted_at, reason, holdout_f1_dir, pc, PRIMARY KEY (target, horizon, run_id))` et `sync_received(pc TEXT, number INTEGER, sha256 TEXT, created_at TEXT, received_at TEXT DEFAULT datetime('now'), runs INTEGER, champions INTEGER, PRIMARY KEY (pc, number))`, classées `LOCAL`.
- Extraire de `merge_databases`, sans changer son résultat : `_insert_context` (instantanés, défauts de données, travaux), `_insert_runs`, `_insert_registers`.
- `merge_packet(dst_path, src_path, *, receipt: dict, champions: list[dict], artifacts: dict[int, str], before_champions=None) -> dict` : contexte, puis `RUNS_PER_TRANSACTION = 5` runs à la fois, puis les registres par `REGISTER_ROWS_PER_TRANSACTION = 5_000` (doublons cherchés hors verrou), puis champions (mis de côté puis appliqués) et reçu ensemble. Le décalage des essais se relit dans CHAQUE transaction. Retour : `new_runs`, `champions`, `added`.
- `apply_pending_champions(conn) -> int`, appelée aussi à chaque passage sans lot.
- Tests (`tests/sync/test_sync_merge_packet.py`) : numéros d'essai qui se chevauchent, mêmes prédictions et métriques run par run ; rejouer le lot ne change aucune table ; coupure après chaque transaction puis reprise = même résultat qu'en une fois ; champion plus récent, plus ancien, à égalité ; champion d'un run déjà présent ; champion dont le run arrive plus tard par la fusion classique ; champion de l'ombre (`failed` + `SHADOW_ERROR`) redevenu `done` ; référence de dérive retirée seulement si le run change ; essais d'un entraînement ajoutés entre deux transactions.

## Tâche 2 : les cours (`storage/store_index.py`, `sync/core.py`)

- `store_index.adopt(store: DataStore, entries: dict[str, dict]) -> int` : ajoute sous `update_json` les lignes absentes dont le fichier est là ; clé connue ici, jamais en dernier ; clé inconnue, ordre du partage gardé. Ne prend pas le verrou s'il n'y a rien à ajouter.
- `_merge_store_indexes` s'en sert.
- Tests : dernière version locale inchangée ; clé nouvelle dans l'ordre ; rien à ajouter = fichier d'index non réécrit.

## Tâche 3 : la réception (`sync/reception.py`)

- `waiting(folder, db_path) -> list[tuple[str, int, Path]]` : lots des autres PC absents de `sync_received`, par PC puis par numéro.
- `receive(folder, db_path, out, *, store_root=None, models_dir=None, backup_dir=None) -> None`, sous le même verrou que l'envoi.
- `status(folder, db_path) -> dict` : `{"received", "last_at", "waiting"}`.
- Pour un lot : lire le `.json` ; schéma ; taille ; copie contrôlée par empreinte ; décompression ; migration ; liens internes du lot ; runs du fichier = runs annoncés ; cours ; modèles des runs absents d'ici ; `merge_packet`.
- Un lot qui bloque arrête ce PC-là, pas les autres.
- Tests (`tests/sync/test_sync_reception.py`) : aller-retour entre deux PC ; lot tronqué, abîmé, de schéma plus récent ; modèle pas encore recopié ; lot en retard et lot coupé ; disque qui ne garderait plus la place de la sauvegarde ; run supprimé ici qui ne revient pas ; base restaurée qui reçoit de nouveau ; runs reçus jamais renvoyés ; réception pendant un entraînement ; fusion classique et réception jamais ensemble.

## Tâche 4 : branchement

- `core.auto` : après l'envoi, si `packets.enabled()`, sauf pour `only="pull"`. `core.merge` prend le verrou (attente 5 min).
- `sync status` : une ligne « Réception ».
- `docs/ops/partage-entre-pc.md`, conception §12.

## Tâche 5 : essai sur les vraies données

Destinataire : une copie sur `C:` de `db/patrick.db` du partage (6 229 runs, l'état de l'autre PC). Lots : les 56 du Drive. Modèles et magasin : dossiers temporaires. Contrôler run par run contre la base d'ici, l'état des champions, le chargement d'un échantillon de modèles ; mesurer l'attente la plus longue d'un programme qui écrit 20 fois par seconde pendant la réception.

En plus : `sync merge --dry-run-to` avec l'ancien et le nouveau code, mêmes lignes ajoutées par table ; un serveur isolé ouvert sur la copie montre le run et le champion reçus sans redémarrage ; place prise par le cache du Drive.
