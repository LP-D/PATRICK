# Partage de la base, des modèles et des données entre deux PC

> **Au quotidien, tout passe par l'application de bureau** : le dossier partagé se choisit au premier démarrage
> (ou dans Réglages), la fusion se fait au démarrage, la publication à la fermeture et toutes les heures, sans
> commande à taper (une publication complète est faite **au plus toutes les 24 h** par PC, **tous les 30 jours** avec l'allègement :
> réglage `sync_min_push_hours`, `0` = sans délai, ou `patrick sync auto --min-push-hours 0` pour publier tout de suite). Ce qui part,
> ce qui attend et pourquoi : **Réglages > Partage**, bloc « Échange avec les autres PC ». Installer
> PATRICK sur un PC de plus : [application-bureau.md](application-bureau.md). Une erreur : « Dépannage », en fin de page.
> Les commandes ci-dessous restent disponibles pour dépanner ou scripter.

## Synchronisation automatique (dossier OneDrive / Drive)

Deux PC qui lancent des runs chacun de leur côté ont des bases **disjointes**. `patrick sync auto` les met à
niveau par **union** : aucun run n'est jamais perdu ni écrasé, quel que soit le PC qui l'a produit.

| Commande | Effet |
|---|---|
| `patrick sync setup --folder <dossier> [--schedule] [--packets]` | à faire **une fois par PC** : mémorise le dossier partagé (`--schedule` : crée aussi la tâche Windows `PATRICK-Sync`, publication toutes les heures s'il y a du neuf; `--packets` : active l'échange au fil de l'eau, voir plus bas; `--light` / `--no-light` : publication complète une fois par mois, voir « Allègement »; `--wealth-reference` ne sert plus qu'au passage à la fusion du patrimoine, voir plus bas) |
| `patrick sync status` | dit ce que `auto` ferait, sans rien modifier |
| `patrick sync auto [--only pull\|push] [--min-push-hours N]` | fusionne ce que l'autre PC a publié, puis publie ce que ce PC a de neuf (au plus toutes les N heures ; défaut : réglage `sync_min_push_hours`, sinon 24 ; `0` = sans délai) |
| `patrick sync merge --from <dossier> [--dry-run-to f.db]` | fusion explicite (à blanc : écrit dans `f.db`, la base locale n'est pas touchée) |

Avec le lanceur `PATRICK.lnk` : la fusion se fait au démarrage (avant le
serveur, écran « Synchronisation... »), la publication en arrière-plan à la fermeture de la fenêtre.
Journal : `~/.patrick/logs/sync.log`.
Les données lourdes (magasin, modèles, caches, sauvegardes) peuvent vivre sur un autre disque : voir
[racine-de-donnees-sur-un-autre-disque.md](racine-de-donnees-sur-un-autre-disque.md) (c'est aussi là que se trouve le correctif des modèles
absents du partage et le dépannage du message « Fichier corrompu (sha256 différent) »).

**Mise en place sur un nouveau PC** : `app\Installer.bat` (installe tout), puis au premier démarrage choisir le
**même** dossier OneDrive que sur le premier PC (le patrimoine des autres PC arrive à la première synchronisation).
La première fusion peut durer plusieurs minutes. (À la main, depuis la version
stable, PATRICK fermé : `patrick sync setup --folder "<dossier OneDrive>" --schedule`.)

### Échange au fil de l'eau (`--packets`)

La publication complète réécrit toute la base (8 Go) et attend la fin de l'entraînement en cours. Avec
`patrick sync setup --folder <dossier> --packets`, chaque passage de `sync auto` (donc la tâche horaire) envoie en plus les runs
terminés qui manquent au partage, **même pendant un entraînement** : il ne fait que lire la base.

```
runs/<nom du PC>/000001.db.gz     50 runs au plus, avec leurs prédictions, métriques et travaux (environ 0,3 Mo par run)
runs/<nom du PC>/000001.json      écrit en dernier : liste des runs, champions, empreinte, fichiers joints
```

- Un run part une fois son travail (`job`) fini, donc après le duel des champions. Les runs en échec partent aussi : leurs essais
  comptent dans le Sharpe déflaté. Un entraînement par renforcement (sans ligne `run`) part avec son `job`.
- Partent avec lui : son modèle et le fichier de cours qu'il cite, s'ils ne sont pas déjà dans le dossier. Partent aussi les
  nouvelles lignes des registres (essais, accès au holdout, journal des prédictions de ce PC) et les champions promus depuis.
- Ce qui est déjà parti se lit dans le dossier partagé. Un envoi coupé reprend au passage suivant, sous un nouveau numéro. Rien n'y
  est jamais réécrit ni supprimé.
- Chaque passage range aussi dans la base d'ici les lots des **autres** PC, même PATRICK ouvert ou pendant un entraînement : 5 runs par
  écriture, pour ne faire attendre personne. Pas au lancement de PATRICK, qui n'attend que la fusion complète. Un run arrive entier, son
  modèle et son cours déjà copiés, ou n'arrive pas.
- Un run supprimé ici après avoir été reçu ne revient pas. Une base restaurée d'une sauvegarde reçoit de nouveau ce qui lui manque.
- Champions : le plus récent gagne. Ceux d'ici qui ont été remplacés sont copiés dans `sync_undo/champion-*.json`, à côté de la base.
- `patrick sync status` dit combien de runs attendent de partir et combien de lots attendent d'être rangés. `--no-packets` coupe les deux
  sens : le partage complet continue comme avant.
- **À activer sur chaque PC, une fois à jour** : mettre PATRICK à jour, relancer l'application, puis `patrick sync setup --folder
  <dossier> --packets`.

| Message « Reporté : réception des runs… » | Ce qu'il faut faire |
|---|---|
| `pas encore (entièrement) recopié par le dossier partagé`, `attend le n° …` | rien : le Drive n'a pas fini, nouvel essai à l'heure suivante |
| `vient d'une version plus récente de PATRICK` | mettre ce PC à jour |
| `Go à copier pour … Go libres` | libérer de la place sur le disque de données : la réception garde celle de la prochaine sauvegarde |
| `dossier partagé introuvable (…) : Google Drive est-il lancé ?` | relancer Google Drive : rien n'est perdu, les runs en attente partent au passage suivant |
| `sha256 différent`, `ne contient pas les runs qu'il annonce`, `lignes sans leur run` | si cela dure plus d'un jour, le lot est abîmé sur le Drive et retient les suivants de ce PC ; ouvrir PATRICK pour faire la fusion complète : une fois le contenu du lot arrivé par ce chemin, il est passé et la réception reprend |

Conception : [2026-12-12-envoi-par-run-design.md](../superpowers/specs/2026-12-12-envoi-par-run-design.md).

### Allègement (`--light`) : publication complète une fois par mois (ADR 0047)

Une fois les lots allumés, la publication complète ne sert plus qu'à donner un point de départ à un nouveau PC, à transporter quatre
tables (liste de suivi, notes de recherche, symboles exclus, référence de dérive des champions) et à rattraper un lot abîmé.
`patrick sync setup --folder <dossier> --light` la fait partir **une fois tous les 30 jours** au lieu d'une fois par jour. Avant le
jour dû, le passage horaire ne relit plus la base et n'écrit aucune ligne « reporté » : les lots, la réception, les fonds et le
patrimoine continuent comme avant.

- **Coupé par défaut.** À allumer PC par PC, une fois les deux PC à jour, les lots allumés des deux côtés et Google Drive lancé.
- **Sans effet tant que** les lots sont coupés sur ce PC, ou que le patrimoine n'est pas passé à la fusion. `patrick sync status` et
  Réglages le disent (« demandé, sans effet : … »).
- **Ce qui attend un mois** : les quatre tables ci-dessus, et le rattrapage d'un lot abîmé (il retient les lots suivants de son PC).
- **Publier tout de suite** : `patrick sync auto --min-push-hours 0`. Si la commande répond qu'il n'y a rien de neuf :
  `patrick sync push --to "<dossier partagé>"`. À faire avant `storage prune-share`, qui ne retire rien que le partage annonce encore.
- `patrick sync setup --folder <dossier> --no-light` revient au rythme quotidien.

### Suivre l'échange dans Réglages > Partage

Le bloc « Échange avec les autres PC » se charge juste après la page. Il ne lit que les fichiers d'état de ce PC et deux petites tables,
jamais le dossier partagé : il s'affiche même quand Google Drive est arrêté.

- **Bandeau** : ce qui retient l'échange en ce moment (dossier introuvable, entraînement en cours, lot pas encore recopié…), et depuis
  quand.
- **Tuiles** : dernier envoi, runs en attente (avec le plus ancien), lots reçus (avec les champions qui attendent leur run),
  publication complète (dernière, prochaine, allègement).
- **Tableau** : les cinq derniers lots reçus.
- **Dernier passage** de la tâche horaire ou de la fermeture, lu dans `~/.patrick/sync_last_pass.json`, que chaque `sync auto` réécrit.

### Résumé pour le téléphone (`--phone`)

`patrick sync setup --folder <dossier> --phone`, à lancer sur chaque PC, ajoute au passage horaire un petit fichier
`patrick-telephone-<nom du PC>.txt` : P&L de chaque catégorie de fonds, run en cours ou dernier run fini, gros mouvements (dernière séance
d'au moins deux écarts-types de l'actif). Il est destiné au widget iPhone, qui le lit dans Google Drive. Il part même pendant un
entraînement, a au plus une heure de retard sur un PC allumé, et s'arrête avec `--no-phone`. Une partie qui échoue vaut `null` ; la raison
est dans `sync.log`.

### Règles de la fusion

- Un run est identifié par son `run_id` : présent des deux côtés, il n'est jamais modifié; absent, il est
  importé avec ses essais, prédictions, métriques, diagnostics et modèles. Les `trial_id` (clés propres à
  chaque base) sont décalés à l'import et les modèles rangés sous le nouvel identifiant.
- Champions : le plus récent (`promoted_at`) gagne pour une même (cible, horizon). Registre des essais (DSR) :
  union dédoublonnée. Caches SHAP/volatilité, snapshots, symboles exclus : union par clé.
- Magasin de données (parquet) : on n'ajoute que les fichiers absents **que cite un run du partage** (ADR 0041). Chaque PC garde pour lui ses
  autres téléchargements.
- **Patrimoine (`wealth_*`) : fusionné ligne par ligne, sans PC de référence** (depuis le 27/11/2026, ADR 0031 ;
  avant, un PC de référence le publiait et les autres le remplaçaient par le sien). On le modifie sur n'importe quel
  PC. Chacun publie le sien dans `wealth-<nom du PC>.db.gz` + `wealth-<nom du PC>.json` et fusionne ceux des autres
  à chaque `sync auto` (ouverture de PATRICK, tâche horaire), même PATRICK ouvert ou pendant un entraînement, comme
  un `git merge` qui se résout tout seul :
  - un compte est identifié par son `account_id`, un mouvement par son `uid` (le même sur tous les PC) ;
  - une ligne ajoutée d'un côté arrive de l'autre ; une ligne modifiée des deux côtés garde **la modification la
    plus récente** (horloge des PC ; à date égale, le même choix partout), l'autre version est sauvegardée dans
    `~/.patrick/backups/patrimoine_fusion_*.json` ;
  - une suppression se propage (trace datée `wealth_deleted`), sauf si la ligne a été modifiée ailleurs après la
    suppression ; un compte supprimé revient avec ses mouvements si l'autre PC y a ajouté un mouvement après ;
  - le même relevé importé sur les deux PC avant leur échange n'est pas compté deux fois : les mouvements
    identiques (compte, date, type, titre, quantité, prix, montant, frais, taux, échéance) sont reconnus et
    rangés sous un seul identifiant.

  **Passage depuis l'ancien partage, automatique** : l'ancien PC de référence (`sync_wealth_reference: true`,
  `DESKTOP-AV3KKV0`) passe à la fusion dès sa mise à jour et publie son patrimoine marqué « référence ». Un PC qui
  l'adoptait en reprend alors une **dernière** fois la copie (la sienne n'a pas trace des suppressions faites depuis sa
  dernière adoption ; une fusion les ressusciterait), puis fusionne. Tant que la référence n'est pas à jour, il attend
  (message « passage à la fusion entre PC en attente ») et continue d'adopter son patrimoine avec la base de
  recherche ; il publie son fichier marqué `merged: false`, qu'aucun PC ne fusionne. Sans ancien PC de référence,
  deux PC qui avaient chacun le leur les fusionnent (attention aux doublons de comptes créés des deux côtés). **Une
  saisie faite sur un PC avant son passage est perdue** : importer après le message « passage à la fusion entre PC ».
  `simulation` (ancien simulateur) reste locale dans tous les cas.
- **Fonds (`fund_*`) : fusionnés, jamais remplacés** (depuis le 14/10/2026; avant, un PC non-référence perdait
  ses portefeuilles à la fusion). Chaque PC publie les siens dans `funds-<nom du PC>.db.gz` + `funds-<nom du PC>.json`
  (le nom est celui de l'ordinateur, réglable par `sync_pc_name`) et fusionne ceux des autres, **stratégie par
  stratégie** : une stratégie absente d'ici est importée avec ses ordres, ses règles et les cotations; présente des deux
  côtés, la version modifiée en dernier l'emporte (l'autre est sauvegardée en JSON dans `~/.patrick/backups`);
  supprimée quelque part, elle est supprimée partout, sauf si elle a été modifiée après la suppression. Cet
  échange est **indépendant de la recherche** : il a lieu à chaque `sync auto` (ouverture de PATRICK, tâche horaire),
  même pendant un entraînement. Une version de PATRICK trop ancienne sur l'un des PC l'empêche (message « mets
  PATRICK à jour »).
- Limite connue : un run reste « figé » à l'import; les prédictions *live* qu'un PC ajoute ensuite à un run
  déjà synchronisé restent sur ce PC.
- Garde-fous : rien n'est fusionné ni publié tant qu'un entraînement tourne; la fusion demande que PATRICK
  soit fermé (la base est remplacée par une copie vérifiée, l'ancienne est sauvegardée dans
  `~/.patrick/backups`); la publication est refusée si le partage contient des données pas encore fusionnées;
  `patrick sync push --to <dossier>` manuel est refusé dans ce cas (`--force` pour écraser).

### Modèles manquants (ADR 0049)

Un run peut arriver sans son fichier de modèle, si l'autre PC ne l'a pas trouvé au moment de l'envoi. Son champion ne prend alors la place
d'aucun champion d'ici : il attend son modèle. **Santé** > « Fichiers des champions » compte ceux qui n'ont pas le leur.

```
patrick champions restore-models            # simulation : ce que le partage peut rendre, rien n'est écrit
patrick champions restore-models --apply    # copie les fichiers, contrôlés un par un
patrick champions restore-models --all      # tous les runs, pas seulement les champions
```

La commande lit la publication complète du partage. Elle ne remplace et ne supprime rien ; interrompue, elle reprend où elle en était.

## Partage manuel (GitHub ou dossier)

`patrick sync` copie un état **assaini** de `~/.patrick` vers un partage, et le restaure sur l'autre PC.

| Commande | Effet |
|---|---|
| `patrick sync push` | publie vers la release GitHub glissante `data-latest` (assets jusqu'à 2 Go, hors historique git) |
| `patrick sync pull` | restaure depuis GitHub; la base locale est sauvegardée avant remplacement |
| `patrick sync push --to <dossier>` / `pull --from <dossier>` | même chose via un dossier (Google Drive pour ordinateur, disque réseau, clé USB) |
| `patrick sync push --to <dossier> --include-personal` | dossier **privé** uniquement : inclut aussi le patrimoine et les fonds; refusé vers GitHub |

## Ce qui est partagé

Deux mises en page, choisies par `patrick sync push` selon la destination (ADR 0020) :

- **Format 2, en clair (dossier : Google Drive, OneDrive, disque réseau)** : `manifest.json` (écrit en dernier), `db/patrick.db`
  (la recherche, SQLite lisible telle quelle, sans caches ni données perso, environ 3 Go), `models/index.json` et
  `models/<empreinte>/<modèle>` (un modèle et son `_meta.json`, rangés par empreinte de contenu), `store/snapshot=<date>/*.parquet`
  (les seuls cours cités par un run, ADR 0041) avec `store/_index.json` et `store/_series_observations.json`. Les modèles et les parquet sont **immuables** : un fichier déjà
  présent avec la même taille n'est jamais recopié, donc une publication ne copie que le neuf, et une copie interrompue reprend
  où elle s'est arrêtée. Aucun fichier temporaire `.part`. La base, elle, est réécrite en entier à chaque publication (d'où le
  délai de 24 h, et de 30 jours avec l'allègement).
- **Format 1, archives (GitHub, anciens dossiers)** : `patrick.db.gz`, `models.zip`, `store.zip`. Toujours lu par `pull` et
  `merge`, publié avec `patrick sync push --to github` (assets limités à 2 Go). Un PC sans le code du format 2 ne sait pas lire
  un dossier en format 2 (erreur `KeyError` à la lecture du manifeste) : **mettre à jour les deux PC avant de publier en clair.**
- `manifest.json` : taille et sha256 de la base et des petits fichiers, taille de chaque modèle et de chaque parquet, version de
  schéma. `pull` refuse un fichier corrompu (« sha256 différent »), un fichier pas encore entièrement recopié (« pas entièrement
  recopié par le dossier partagé » : réessayer plus tard) ou un partage plus récent que le code (faire `git pull` d'abord).
- Après la première publication en format 2 sur un ancien partage, `patrick.db.gz`, `models.zip` et `store.zip` restent dans le
  dossier (une trentaine de Go) : le programme les **signale** mais ne les supprime jamais ; à supprimer à la main.
- Une publication s'arrête (sans rien changer au partage) quand le disque du dossier a moins de 5 Go libres, et reprend à la
  suivante. Attention : avec Google Drive en mode « diffusion en continu » (lecteur `F:`), cet espace libre est celui de `C:`.

## Place prise par l'historique des cours (ADR 0041)

Chaque téléchargement écrit une version complète d'une série. Deux commandes retirent celles dont plus rien n'a besoin. Sans `--apply`, elles
comptent et n'écrivent rien ; on peut donc les lancer à tout moment.

```text
cd <dossier du projet>\patrick
.venv\Scripts\patrick.exe storage prune-prices
.venv\Scripts\patrick.exe storage prune-share
```

Ordre à suivre la première fois, PATRICK fermé :

1. Mettre **les deux PC** à jour. Un PC resté sur l'ancien code republierait tout son magasin dans le Drive.
2. Sur chaque PC : `storage prune-prices --apply`.
3. Sur un des deux : `sync auto --min-push-hours 0`, ou attendre la publication quotidienne (avec l'allègement, ne pas attendre : elle est mensuelle). Le partage n'annonce alors plus que les cours
   cités ; `prune-share` refuse de supprimer avant. Si la commande répond qu'il n'y a rien de neuf à publier :
   `sync push --to "<dossier partagé>"`.
4. Sur ce même PC : `storage prune-share --apply`, puis vider la corbeille de Google Drive (sinon le quota ne baisse pas pendant 30 jours).
5. Sur chaque PC : `storage prune-prices --nightly`, pour que la tâche de nuit tienne la règle ensuite.

`prune-share` garde les fichiers des onze derniers jours, même non cités. Le relancer deux semaines plus tard retire le reste.

## Google Drive pour ordinateur

- **Mode « Miroir » recommandé** (Préférences de Drive, « Mes fichiers » : « Mettre en miroir les fichiers ») avec un dossier sur
  un disque qui a de la place : le dossier partagé devient un vrai dossier NTFS, sans cache caché sur `C:`. En mode « diffusion
  en continu », tout fichier écrit passe par le cache du Drive (`%LOCALAPPDATA%\Google\DriveFS`) qui peut occuper des dizaines de Go
  sur `C:` ; et un fichier lu sur l'autre PC est d'abord téléchargé dans ce cache.
- Le quota Google se lit sur <https://drive.google.com/drive/quota> ; le « libre » du lecteur `F:` ne le reflète pas.
- **Jamais la base vivante** (`~/.patrick/patrick.db`) ni `feature_cache` dans un dossier synchronisé : une base SQLite ouverte
  peut s'y corrompre, et le Drive garde les anciennes versions d'un fichier remplacé.
- Incident du 10-12/11/2026 : l'ancien format reconstruisait `store.zip` (30 Go) dans le dossier temporaire à chaque publication ;
  le cache du Drive a rempli `C:` (16 Go libres), le client Drive s'est figé (100 % d'un cœur, aucun réseau, lecture impossible sur
  `F:`) et des `.part` vides restaient dans le dossier. Réparation : fermer Drive, mettre de côté son dossier `DriveFS`, rouvrir
  Drive et se reconnecter. Les commandes qui modifient `%LOCALAPPDATA%` doivent être lancées dans **ton** PowerShell, pas depuis
  l'application Claude (qui voit un `AppData` virtualisé).

## Cache de variables partagé : la réserve (ADR 0021)

Les deux PC peuvent se partager le cache de variables (`feature_cache`, 250 Go sur le premier PC) : un fichier calculé par l'un évite à l'autre de
le recalculer. Les runs continuent de lire le cache **local** ; une **réserve** dans le Drive ne sert qu'aux défauts de cache, ne reçoit que du neuf
(jamais d'écrasement), est plafonnée à 150 Go et n'est **jamais purgée par le programme** (sauf un fichier cassé). Si le Drive est absent ou figé,
PATRICK continue avec le cache local. Le dossier `cache` (séries téléchargées, 1,4 Go) n'est pas partagé : ses fichiers sont réécrits en place.

Mise en place, sur **chaque PC**, une fois qu'il a le code à jour et que Drive est « Synchronisé » (dans **ta** fenêtre PowerShell, PATRICK fermé ; la
première copie dure des heures, la commande est reprenable) :

```text
cd <dossier du projet>\patrick
.venv\Scripts\patrick.exe storage share-feature-cache --to "<dossier du Drive>\Patrick Shared Folder\feature_cache" --max-gb 150
```

- Avant chaque copie, 20 Go doivent être libres sur le disque de la réserve (avec Drive en diffusion en continu, c'est l'espace libre de `C:`) ; sinon la
  commande attend que Drive ait envoyé, puis s'arrête proprement : relancer la même commande.
- **Mémoire de l'ordinateur** : la commande attend (puis s'arrête proprement) si la mémoire allouable tombe sous 2 Go, et un `MemoryError` en pleine copie la
  fait s'arrêter sans fichier coupé. Le 14/11/2026 l'**interface web de Google Drive** (processus `msedgewebview2` de `GoogleDriveFS.exe`) tenait 21 Go de
  mémoire privée en suivant l'activité de 30 000 fichiers envoyés : la copie a échoué faute de mémoire. **Pendant une grosse copie, n'ouvre pas la fenêtre
  d'activité de Drive** ; si la commande s'arrête sur la mémoire, cherche le processus le plus gourmand (Gestionnaire des tâches), quitte Drive puis rouvre-le.
- `--dry-run` compte sans rien régler ni copier ; `--no-seed` règle seulement le dossier ; `--off` désactive la réserve sur ce PC (le dossier partagé n'est
  pas touché).
- Le deuxième PC peut lancer la même commande : il ne copie que ce qui manque. Pour **réutiliser** les calculs de l'autre PC, les deux doivent avoir la même
  version de PATRICK (le code des variables fait partie de la clé) et les mêmes snapshots du magasin (donc la synchronisation à jour).
- Purge : quand la réserve est pleine elle cesse de grossir. Pour la vider, supprimer des sous-dossiers de `feature_cache` dans le Drive, puis **vider la
  corbeille de Google** (sinon le quota ne baisse pas pendant 30 jours).

## Listes de suivi, carnet et journal de prédictions (2026-11-02)

- **Listes de suivi** (`watchlist`) : fusionnées par nom (insensible à la casse ASCII, comme leur contrainte d'unicité). Une liste déjà présente n'est jamais modifiée :
  si deux PC ont modifié la même liste, chacun garde la sienne.
- **Carnet de recherche** (`research_note`) : union dédoublonnée sur le contenu (date de création, type, titre, texte, étiquettes, cible, horizon, run). Une note retouchée sur un
  PC après avoir été copiée apparaît en double (l'ancienne version et la nouvelle) : le contenu a changé, rien ne dit laquelle garder.
- **Journal de prédictions** (`prediction_journal`) : fusionné depuis la migration 0050 (ADR 0015). Chaque PC garde SA chaîne d'empreintes ; les lignes de l'autre sont recopiées telles quelles
  (empreintes et `trial_id` compris, ils sont dans la charge utile hachée) et marquées `imported_from`. `journal.verify` vérifie la chaîne locale, puis chaque ligne importée contre le
  `prev_hash` qu'elle annonce. Une ligne retirée côté importé est détectée (`imported_prev_missing`), une ligne modifiée aussi (`imported_hash_mismatch`) ; une ligne fausse bien chaînée ne l'est pas.
  Un PC sans la migration 0050 est refusé par la fusion : mettre le code à jour sur les deux PC.

## Ce qui ne l'est jamais vers GitHub

- Tables `wealth_*`, `fund_*` et `simulation` : vidées dans une **copie** de la base (la source n'est pas modifiée),
  puis `VACUUM` pour qu'aucune page libérée ne garde la donnée.
- Nom d'utilisateur du PC : si une table assainie le contient (chemin absolu), la publication est refusée.
- Jobs en attente/en cours (mis en erreur dans l'export) et battement de worker : propres à un PC.

## À la restauration

- Les tables patrimoine/fonds **locales sont conservées** (fusion : le local gagne sur une même clé).
- Refusé si des runs locaux n'existent pas dans le partage (`--force` pour les abandonner) ou si un run tourne.
- Les chemins des modèles et du magasin sont réécrits vers ce PC (`~/.patrick/models`, `~/.patrick/store`).

Le dépôt est public : une release `data-latest` l'est aussi. Pour un partage strictement privé, utiliser un dossier.

## Dépannage

Les commandes se tapent dans une fenêtre PowerShell ordinaire, pas depuis l'application Claude : elle voit un `AppData` à part et arrête ses
programmes enfants. Elles se lancent depuis le dossier `patrick` du projet, avec `.venv\Scripts\patrick.exe`.

| Symptôme | Que faire |
|---|---|
| « pas entièrement recopié par le dossier partagé » | Google Drive n'a pas fini de télécharger. Attendre « Synchronisé », puis relancer `patrick sync auto`. |
| « Disque presque plein » | Avec Drive en diffusion en continu, l'espace compté est celui de `C:`. Libérer de la place, relancer la même commande : elle reprend où elle s'est arrêtée. |
| `KeyError` en lisant le manifeste | Le code de ce PC est trop ancien : rouvrir PATRICK pour le mettre à jour. |
| « publication reportée : dernière publication il y a … h » | Normal. Pour publier tout de suite : `patrick sync auto --min-push-hours 0`. |
| « publication reportée : le partage contient des données pas encore fusionnées » | L'autre PC a publié : `patrick sync auto` fusionne, puis publie. |
| La mise à jour répond « ignorée » | Le dossier du projet a des modifications locales, ou n'est pas sur la bonne branche. Ne rien forcer. |
| Lecteur Drive illisible, Drive à 100 % d'un cœur sans réseau | Fermer Google Drive et le rouvrir. |

Rien de tout cela ne touche à la base locale : le dossier partagé est une copie d'échange, qu'une nouvelle publication reconstruit.
