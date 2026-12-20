# Envoi des runs au fil de l'eau

Date : 2026-12-12. Statut : **validée par Léon le 13/12** ; les trois étapes sont codées : envoi (§11), réception (§12), allègement et état dans Réglages (§13, ADR 0047). L'allègement reste coupé tant que Léon ne l'allume pas. Suite de l'étude du même jour sur les sauvegardes. Complète l'ADR 0020 (partage en clair) et `docs/ops/partage-entre-pc.md`.

## 1. Intention

Demande de Léon : ne plus tout réenregistrer chaque jour, noter ce qui a changé et l'enregistrer au fur et à mesure, pour laisser la nuit aux prédictions.

Ce que ce chantier doit donner :

- un run terminé est en sécurité sur le Drive **dans l'heure**, même pendant un entraînement ou une longue passe de prédictions ;
- l'autre PC le reçoit sans qu'il faille fermer PATRICK ;
- le travail de nuit lié au partage devient négligeable.

Hors du chantier : la sauvegarde complète de la nuit sur D: (elle reste, voir §7) ; la réduction de l'historique des cours déjà enregistré (chantier suivant, voir §8) ; le partage des fonds et du patrimoine (déjà au fil de l'eau).

À ne surtout pas produire : un run présent deux fois, un champion attribué au mauvais modèle, un compteur d'essais faussé (il sert au Sharpe déflaté), ou un entraînement ralenti ou bloqué par le partage.

## 2. État mesuré le 12/12/2026 (PC `DESKTOP-AV3KKV0`)

| Mesure | Valeur |
|---|---|
| Dernière publication de la recherche par ce PC | 15/11 |
| Runs terminés ici et absents du partage | 2 341 (2 255 réussis, 86 en échec) |
| Runs de l'autre PC absents d'ici | 568 |
| Écrit par la dernière publication de l'autre PC | 10,8 Go, dont 8 Go de base |
| Rythme récent | 6 à 240 runs par jour, une centaine en moyenne |
| Fichiers de cours cités par les 2 341 runs | 862, tous présents (27 sans ligne dans l'index, voir §11) : 2,0 Go |

Pourquoi rien ne part : la publication refuse de tourner pendant un entraînement, et refuse aussi tant que le partage contient des données non fusionnées. Or la fusion exige que PATRICK soit fermé. Avec des entraînements presque continus, ces conditions ne sont presque jamais réunies ensemble.

## 3. Approches

| | Principe | Pour | Contre |
|---|---|---|---|
| **A. Un petit fichier par lot de runs** (retenue) | Chaque heure, les runs finis depuis le dernier envoi partent dans un petit fichier propre à ce PC | Reprend la fusion existante et le principe de `funds-<pc>` ; quelques Mo ; jamais deux PC sur le même fichier | Beaucoup de petits fichiers avec le temps |
| B. Sauvegarde des pages modifiées de la base | Ne copier que les blocs du fichier SQLite qui ont changé | Aucun changement de logique | 63 % des pages changent en 4 jours, presque toutes du cache : gain presque nul tant que les caches sont dans la base |
| C. Alléger la publication actuelle | Garder l'envoi complet, sans les cours inutiles | Le plus court à écrire | Réécrit toujours 8 Go, et reste bloqué par les mêmes conditions |

Léon a retenu A le 12/12 (« Oui » à « je prépare le plan de l'envoi par run »).

## 4. Le paquet

Dans le dossier partagé, un sous-dossier par PC, où lui seul écrit :

```
runs/DESKTOP-AV3KKV0/000001.db.gz     une petite base SQLite, schéma complet, qui ne contient que ces runs
runs/DESKTOP-AV3KKV0/000001.json      écrit en dernier : empreinte, taille, version de schéma, liste des runs,
                                      modèles et fichiers de cours joints, repères des registres
models/<empreinte>/…                  inchangé : seuls les modèles manquants sont copiés
store/snapshot=…/raw_X__….parquet     inchangé : seulement les fichiers cités par ces runs
```

Contenu d'un paquet :

- **Runs** `done` ou `failed` jamais publiés, avec tout ce qui en dépend (essais, plis, prédictions, métriques, `job`, `snapshot`, `data_quality_issue`, `model_archive`…). Liste des tables : celle de `sync/merge.py`, seule source, pour qu'une table ajoutée ne soit pas oubliée d'un côté.
- **Registres** qui ne font que s'allonger (`trial_registry`, `holdout_access`, `prediction_journal`) : les lignes au-delà du repère noté dans le paquet précédent. Pour le journal, seulement celles de ce PC (`imported_from IS NULL`).
- **Travaux sans run** : un entraînement par renforcement n'a pas de ligne `run`, son résultat est dans `job`. Les travaux finis partent aussi.
- **Champions**, écrits dans le `.json` et non dans la table du paquet : promus ou changés depuis le paquet précédent, **même si leur run est parti plus tôt**. 551 champions sur 5 224 ont été promus plus de deux heures après la fin de leur run ; la règle actuelle (un champion ne voyage qu'avec son run) en perdrait beaucoup avec des envois rapprochés.
- **Jamais** : caches (`vol_model_cache`, `shap_selection_cache`), fonds, patrimoine, état d'exécution. Le contrôle « nom d'utilisateur du PC » s'applique comme aujourd'hui.

Un run part quand son travail (`job`) est fini, pas dès qu'il est marqué `done` : le duel des champions vient après et peut encore le supprimer. Sans travail, une heure après sa fin.

« Jamais publié » = run local, moins ceux de la photo complète du partage, moins ceux déjà listés dans un paquet de n'importe quel PC. Un run reçu de l'autre PC n'est donc pas renvoyé.

Taille d'un lot : 50 runs au plus ; le reste part dans les lots suivants du même passage.

## 5. Envoi et réception

**Envoi.** Par la tâche horaire `PATRICK-Sync`, qui existe déjà. Lecture seule sur la base : il tourne pendant un entraînement. Aucun ajout dans le worker.

**Réception**, à chaque passage de `sync auto`, pour chaque paquet d'un autre PC pas encore vu, dans l'ordre :

1. contrôler taille et empreinte ; un fichier pas encore recopié par le Drive est réessayé une heure plus tard ;
2. amener le paquet à la version de schéma locale. S'il est **plus récent** que le code d'ici : le laisser, le dire, le reprendre après la mise à jour ;
3. contrôler les liens internes **du paquet** (clés étrangères), pas de toute la base ;
4. fusionner par `merge_databases`, en une transaction : tout passe ou rien n'est écrit ;
5. appliquer les champions : le plus récent gagne, comme aujourd'hui. Le modèle est retrouvé par le run et son essai marqué `is_best` ;
6. copier les modèles manquants.

Le point 5 est sûr : sur la base réelle, aucun run n'a deux essais `is_best` et tous les champions en sont un. Le numéro d'ordre de l'essai ne conviendrait pas, car l'arrivée d'un champion de l'ombre supprime des essais. La promotion d'un run `failed` par `SHADOW_ERROR` doit aussi le repasser en `done`, comme `champions.promote`.

Les **fichiers de cours** reçus ne sont rangés dans le magasin local qu'au lancement de PATRICK. L'index du magasin (`_index.json`) est relu puis réécrit en entier sans verrou : y toucher pendant une passe de prédictions pourrait effacer une entrée. Ils sont insérés **avant** les versions locales, jamais en dernier : « dernière version » se lit en fin de liste, et la fusion actuelle peut y mettre une version plus ancienne de l'autre PC. Ce défaut est à corriger au passage.

Pas de sauvegarde complète avant chaque paquet : la transaction suffit, et la sauvegarde de la nuit reste.

### Mesures de faisabilité

Envoi, sur la base réelle pendant que la sauvegarde tournait :

| Lot | Fichier | Compressé | Préparation |
|---|---|---|---|
| 1 run | 1,7 Mo | 0,3 Mo | 1 s |
| 20 runs | 22,6 Mo | 5,7 Mo | 2 s |
| 200 runs | 222,5 Mo | 55,5 Mo | 38 s |

Réception, sur une copie de la base : avec `merge_databases` telle qu'elle est aujourd'hui, pendant qu'un autre programme y écrivait 20 fois par seconde :

| Lot | Attente la plus longue imposée à l'autre programme | Durée totale |
|---|---|---|
| 1 run | 0,3 s | 90 s |
| 19 runs | 2,8 s | 122 s |
| 180 runs | 13,3 s | 126 s |

- Presque toute la durée vient du dernier contrôle, qui relit les liens internes de **toute** la base (91 à 111 s mesuré seul), sans bloquer personne. Le point 3 ci-dessus le limite au paquet.
- PATRICK attend jusqu'à 30 s avant d'abandonner une écriture : à 50 runs au plus par lot, la marge est large, même PATRICK ouvert.
- Les prédictions des 200 runs fusionnés sont identiques à celles des runs d'origine (nombre de lignes et totaux).
- Non mesuré : les registres et le rattrapage complet, la copie depuis le Drive, et l'effet sur un vrai entraînement en cours.

## 6. Mise en route

1. Mettre les deux PC à jour **avant** d'activer : un ancien code ignore le dossier `runs/`, il ne recevrait donc rien.
2. Faire une dernière fusion classique (568 runs à recevoir ici), PATRICK fermé.
3. Premier envoi d'ici : 2 341 runs, soit 47 lots, environ 650 Mo, plus 2 Go de cours et les modèles manquants.
4. La réception de ce rattrapage sur l'autre PC se fait lot par lot, sans étape particulière.

Réglage `sync_packets` par PC, coupé par défaut, activé par `patrick sync setup --packets`. Retour en arrière : le couper, le partage complet reprend.

## 7. Ce qui change pour le reste

- La **publication complète** passe de toutes les 24 h à tous les 30 jours une fois les paquets actifs. Elle sert de point de départ à un nouveau PC. Elle ne copie plus que les cours cités par un run : 2 713 versions sur 102 624.
- La **sauvegarde de nuit** sur D: ne change pas. Elle prend 6 à 9 minutes et couvre ce que les paquets ne portent pas (caches, fonds, patrimoine, prédictions en direct).
- Les **prédictions en direct** d'un run déjà envoyé restent sur le PC qui les a faites, comme aujourd'hui. Le journal, lui, voyage.
- Un run **supprimé** sur un PC reste sur l'autre, comme aujourd'hui ; il ne revient plus sur le PC qui l'a supprimé.
- Réglages > Partage affiche : dernier envoi, runs en attente, derniers lots reçus, motif d'un report.

## 8. Ce que ce chantier ne règle pas

**La place sur D:.** L'historique des cours grossit d'environ 1,9 Go par jour en moyenne (0,6 à 3 Go selon le jour). Avec deux sauvegardes au lieu de trois, il reste environ 6 jours avant que la sauvegarde soit de nouveau refusée.

- **Déjà automatique** : le cache de variables (171 Go pour 150 autorisés) est ramené à son plafond à la fin de chaque entraînement (`system/worker.py`). Le prochain devrait rendre environ 21 Go, soit une dizaine de jours de plus, une seule fois.
- **Chantier suivant, à concevoir à part** : ne garder que les versions de cours citées par un run, plus quelques repères pour `explain`, `history_repair` et `data_explorer`. 97 % des 207 Go ne sont cités par aucun run. Cela supprime des données sur les deux PC et le Drive : il faudra ton accord sur la règle exacte.

## 9. Découpage

| Étape | Contenu | Utilisable seule ? |
|---|---|---|
| 1. Envoi | `sync/packets.py` (choix des runs, construction, publication), réglage, ligne dans `sync status` | Oui : les runs d'ici sont en sécurité sur le Drive |
| 2. Réception | Fusion des paquets, champions, modèles, cours au lancement | Oui : les deux PC s'échangent leurs runs |
| 3. Allègement | Publication complète mensuelle et limitée aux cours cités, affichage dans Réglages, ADR et documentation | Termine le chantier |

Chaque étape est une PR.

Contrôles à écrire, au-delà des cas simples :

- aller-retour entre deux bases dont les numéros d'essai se chevauchent : mêmes prédictions, mêmes métriques, run par run ;
- rejouer un paquet, ou recevoir un run déjà présent par la photo complète : rien ne change, compteur d'essais compris ;
- champion promu après l'envoi de son run, champion de l'ombre, promotions croisées sur les deux PC ;
- fichier tronqué, paquet d'un schéma plus récent, coupure au milieu d'une fusion ;
- envoi et réception pendant qu'un autre processus écrit dans la base ;
- une table ajoutée au schéma sans être classée (voyage ou ne voyage pas) fait échouer un test ;
- essai final sur une copie de la vraie base, avant d'activer.

## 10. Choix faits sans te demander

À corriger si l'un d'eux ne te convient pas :

- envoi toutes les heures, et non à la fin de chaque run : cela évite de toucher au programme d'entraînement ;
- les runs en échec partent aussi, car leurs essais comptent dans le Sharpe déflaté ;
- photo complète tous les 30 jours ;
- rien n'est supprimé sur le Drive.

## 11. Étape 1 : ce qui a été mesuré (13/12/2026)

Répétition générale sur la vraie base, en lecture seule, vers un faux partage sur `C:` (le Drive n'était pas lancé ce matin-là) :

| | |
|---|---|
| Runs envoyés | 2 341 sur 2 341, aucun en double |
| Lots | 47 de runs, puis 30 de travaux sans run (apprentissage par renforcement, duels perdus) |
| Durée du rattrapage | 10 min 29 |
| Poids | 722 Mo de lots (12 Mo par lot de runs en général, 58 Mo au plus), 3,6 Go de modèles et de cours |
| Registres | 600 337 lignes, réparties sur 19 lots (20 000 au plus par registre et par lot) |
| Absents de ce PC | 6 modèles, aucun fichier de cours |
| Passage horaire sans rien de neuf | 0,5 s |

Contrôle lot par lot contre la base d'origine : mêmes nombres et mêmes totaux de prédictions et de métriques pour chaque run, registres complets, aucun lien interne cassé, aucun nom d'utilisateur.

Non mesuré : l'écriture sur le vrai Drive, et le passage pendant un vrai entraînement (les tests couvrent le cas, pas sa vitesse).

Mesuré depuis, au premier envoi réel du 13/12 (§12) : 2 341 runs en 56 lots, 4,5 Go écrits sur le Drive en 11 min ; relire tous les `.json` du partage prend 6,7 s la première fois, 0,3 s ensuite, pour 0,1 Go de cache local. Le passage horaire sans rien de neuf (0,5 s) comprend encore le calcul de l'empreinte de la base pour la publication complète : l'allègement (§13) le supprime avant le jour dû.

Trouvé en route : 27 des 862 fichiers de cours cités n'ont plus de ligne dans `store/_index.json` (3 092 sur 105 928 dans tout le magasin), sans doute parce que deux programmes le réécrivent en même temps sans verrou (cause à confirmer par un test). L'envoi retrouve le fichier par son nom ; l'index lui-même se corrige à part.

**À retenir pour l'étape 2** : la marge sous 30 s (§5) a été mesurée sur des runs seuls. Les registres d'un lot s'écrivent dans leur propre transaction, courte, et la durée du verrou est à remesurer sur le lot de 58 Mo. Un `.json` peut joindre un fichier de cours sans entrée dans `store_index`. Sa clé se déduit alors de la cible du run (`raw_<cible>`).

## 12. Étape 2 : la réception

### Premier envoi réel (13/12/2026, 16 h 34)

2 341 runs en 56 lots, 4,5 Go, 11 min. Contrôle des lots relus sur le Drive contre la base : aucun run manquant ni différent, registres complets, 2 882 champions. Lire tous les `.json` prend 6,7 s la première fois, 0,3 s ensuite.

### Ce qui change par rapport au §5

- **Plusieurs petites transactions par lot**, et non une seule : 5 runs ou 50 000 prédictions à la fois, puis les registres par 5 000 lignes, puis les champions et le reçu ensemble. Un run arrive entier ou pas du tout. Un lot coupé reprend aux runs manquants.
- **Le reçu est dans la base** (`sync_received`, migration 0072), pas dans un fichier d'état : une base restaurée reçoit de nouveau ce qui lui manque, et un run supprimé ici ne revient pas.
- **Les modèles sont copiés avant le run**, dans `models/<pc>-<lot>-<essai>/`. Un run visible a donc toujours son modèle, et supprimer un run n'efface que ses fichiers. Un modèle que l'autre PC avait perdu garde un chemin qui ne mène à rien.
- **Les cours sont rangés dès la réception**, l'index ayant un verrou depuis la PR 154. Une version reçue n'est jamais la dernière d'une clé connue ici. La fusion complète suit maintenant la même règle : elle pouvait remettre en tête une version plus ancienne.
- **Un champion dont le run n'est pas encore ici est mis de côté** (`sync_champion_pending`) et réessayé à chaque passage. Il n'est annoncé qu'une fois, et l'envoi tient pour connus les runs de la publication complète, que l'autre PC n'a peut-être pas fusionnée.
- **La référence de dérive d'un champion remplacé est retirée** : elle décrit l'ancien modèle. Celle du nouveau arrive avec la publication complète, ou se recalcule à son prochain entraînement.
- **Les lots d'un PC se rangent dans l'ordre**, car la chaîne du journal des prédictions se contrôle dans l'ordre d'arrivée. Chaque lot dit le numéro du précédent : un numéro absent est en retard (attendu) ou a été coupé à l'envoi (sauté). Un lot refusé retient son PC, pas les autres.
- **Un seul échange à la fois sur un PC** : envoi, réception et fusion complète partagent un verrou. La fusion relève les runs d'ici avant d'écrire ; un run reçu entre-temps la ferait échouer.
- **Le disque de données garde la place de la prochaine sauvegarde.** Sinon la sauvegarde est refusée, puis la mise à jour, qui en exige une de moins de 24 h.
- **Pas de réception au lancement** de PATRICK : le rattrapage d'un PC longtemps éteint retiendrait l'ouverture.

Les registres `trial_registry` et `holdout_access` n'ont pas de marque d'origine : l'autre PC renvoie une fois les lignes reçues, et la réception, qui les reconnaît à leur contenu, ne les ajoute pas.

Corrigé en route dans l'envoi : un run dont le modèle a disparu du disque était refusé, parce que son ancien chemin portait le nom d'utilisateur du PC.

### Essai sur de vraies données (14/12/2026)

Destinataire : une copie de la base du partage du 12/12, c'est-à-dire l'état de l'autre PC (6 229 runs). Lots : les 58 du Drive, lus sur le Drive. Pendant ce temps, les prédictions de la nuit tournaient sur le PC et un autre programme écrivait sans arrêt dans la base de destination.

| | |
|---|---|
| Runs reçus | 2 341 sur 2 341, 19 millions de lignes |
| Durée du rattrapage | 15 min 36 |
| Attente de la base par un programme qui écrit | 99 % sous 0,7 s, 8,1 s au pire (PATRICK abandonne à 30 s) |
| Durée de son écriture elle-même | 99 % sous 2,1 s, 19,3 s au pire |
| Second passage | rien à recevoir |
| Modèles et cours | 2 249 modèles sur 2 255 (les 6 autres manquaient déjà à l'envoi), 862 fichiers de cours, échantillons relus |
| Comparé à une fusion complète | mêmes lignes pour chaque run dans les 18 tables comparées, dont essais, plis, registres et journal |
| Champions | la réception garde le plus récent des deux PC dans toutes les cases ; la fusion complète garde l'ancien dans 198 cases, parce qu'elle n'applique pas un champion dont le run était déjà là |
| PATRICK ouvert | le run et le champion reçus apparaissent sans redémarrage |

Le programme d'essai écrit par `sqlite3` avec ses réglages d'office (chaque écriture attend le disque, 2 Mo de mémoire de travail), plus sévères que ceux de PATRICK. La seconde ligne ne compte pas dans le délai de 30 s : la base est déjà à lui, il attend le disque.

Deux défauts trouvés par cet essai, corrigés avant ces mesures :

- Les fichiers étaient copiés un par un depuis le Drive, 0,45 s chacun : 2 min par lot. Ils le sont maintenant par huit.
- Cinq runs d'un coup ont gardé la base jusqu'à 37 s. Un run a en général 8 000 prédictions, mais un million quand sa validation croisée suit beaucoup de chemins. D'où la limite de 50 000 prédictions par transaction, et 64 Mo de mémoire de travail au lieu de 2. Un run d'un million passe seul, en une dizaine de secondes.

### Lot abîmé sur le Drive

Les lots se suivent : un lot illisible retient tous les suivants de son PC. La fusion complète apporte les mêmes runs, mais le lot resterait illisible. Donc, quand la base d'un lot est refusée (empreinte différente, contenu qui ne correspond pas, pas une base) et que tout ce que son `.json` annonce est déjà ici (runs, travaux, dernière ligne de chaque registre), son reçu est écrit et ses champions appliqués : ils sont dans le `.json`. S'il manque quoi que ce soit, rien n'est écrit et le refus est répété à chaque passage.

## 13. Étape 3 : l'allègement et l'état dans Réglages (20/12/2026)

Décision et conséquences : ADR 0047. Ce qui suit résume ce qui a été fait et ce qui diffère du §7.

### Publication complète une fois par mois, sur demande

- **Réglage `sync_light`, coupé par défaut** (`patrick sync setup --folder "<dossier partagé>" --light`). Le §7 prévoyait le passage à 30 jours « une fois les paquets actifs », sans geste. Il faut un geste : l'autre PC n'envoyait encore aucun lot au 14/12, et un PC passé seul à 30 jours aurait retardé d'un mois quatre tables (`FULL_ONLY`) et le repli des lots abîmés.
- **Actif seulement avec les lots allumés et le patrimoine passé à la fusion.** Sinon Réglages et `sync status` disent « demandé, sans effet » et pourquoi.
- **Avant le jour dû, le passage horaire ne relit plus la base** (pas d'empreinte) et **n'écrit aucun report** : l'attente est voulue. Les lots, la réception, les fonds et le patrimoine continuent à chaque passage. `sync status` et la ligne « À faire » de Réglages ne demandent pas non plus de publier avant ce jour.
- **« Limitée aux cours cités »** était déjà fait par l'ADR 0041 (PR 158) : rien à recoder.
- `patrick sync auto --min-push-hours 0` publie tout de suite, allègement ou non. À faire avant `prune-share`, qui ne retire rien que le manifeste annonce encore.

### Ce que montre Réglages > Partage

Un bloc « Échange avec les autres PC », chargé après la page (`lazy_block`), en français et en anglais :

| Tuile ou ligne | Lue dans |
|---|---|
| Motifs de report en cours, et depuis quand | `sync_last_pass.json` (nouveau), plus « dossier introuvable » si le dossier n'existe pas |
| Dernier envoi (numéro de lot, nombre de runs, date) | `sync_packets_cache.json` |
| Runs en attente et le plus ancien | `sync_packets_cache.json` et la table `run` |
| Lots reçus, cinq derniers, champions en attente | tables `sync_received` et `sync_champion_pending` |
| Publication complète : dernière, rythme, prochaine, état de l'allègement | `sync_state.json` et les réglages |
| Dernier passage | `sync_last_pass.json` |

La base est ouverte en lecture seule et le dossier partagé n'est jamais lu : sur un Drive arrêté, le lister peut bloquer. Sur la base de démonstration (140 runs, 19 lots reçus), le bloc répond en 0,22 s. Il n'a pas été mesuré sur la vraie base, qui ne devait pas être touchée. Il ne lit que deux tables de quelques centaines de lignes et la liste des runs terminés.

### Corrigé en route

- **`sync status` et Réglages affichaient « Partage : vide »** quand Google Drive était arrêté. Ils disent maintenant « introuvable (Google Drive est-il lancé ?) ». La ligne de commande note aussi ce cas dans `sync_last_pass.json`, alors qu'elle s'arrêtait avant `auto` sans laisser de trace hors du journal.
- **Un dossier partagé absent effaçait du cache la liste des runs déjà partis** (`packets._full_share`) : tous les runs d'ici passaient pour « en attente », et la base du partage (8 Go) devait être relue au retour du Drive. Le passage est maintenant reporté, et le cache reste intact.

### Non fait

- **Aucun essai de bout en bout** : Google Drive est arrêté sur ce PC depuis plusieurs jours. Les tests utilisent une base et un faux partage temporaires.
- **Aucune suppression**, ni sur le partage, ni sur `D:\PATRICK DATA`, ni dans `~/.patrick`.
