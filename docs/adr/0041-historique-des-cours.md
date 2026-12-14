# ADR 0041 — Historique des cours : écrire moins, garder l'utile, ne partager que le cité

Date : 2026-12-14. Statut : acceptée pour le code ; **aucune suppression n'est faite sans l'accord de Léon**. Demande : réduire la place du
magasin `store/`, qui menace la sauvegarde quotidienne (22 Go libres sur D:, la sauvegarde en demande 16,6).

## Mesures (14/12/2026, lecture seule)

| | Fichiers | Taille |
|---|---|---|
| Magasin de ce PC | 117 121 | 232,6 Go |
| dont téléchargés ici | | 129,7 Go |
| dont recopiés de l'autre PC par les fusions complètes | | 102,9 Go |
| Cités par un run (3 077) ou un modèle archivé (149 de plus) | 3 226 | 6,2 Go |
| Dossier partagé (Google Drive) | 116 414 | 231,1 Go |

Ce PC écrit environ 1,9 Go par jour, l'autre autant : chaque téléchargement donne une version complète (2 Mo, tout l'historique depuis
2000). Le bruit de Yahoo (environ un millionième) n'en explique qu'une partie. Sur 1 420 versions récentes de 50 séries, 5 % ne diffèrent
de la précédente que par lui ; les autres portent un cours du jour encore en mouvement, une séance de plus, un historique vraiment révisé
ou une autre liste de variables. Comparer aussi aux versions plus anciennes de mêmes dates porte la part évitable à 16 % (1 963 versions).
L'essentiel se joue donc dans la durée de conservation et dans ce qui est partagé.

## Décisions

1. **Le bruit n'écrit plus de version** (`DataStore.save_or_reuse`). Mêmes colonnes, mêmes dates, mêmes valeurs manquantes et aucun écart
   relatif au-dessus de 5 millionièmes : la version gardée est confirmée, et le run continue **avec ses valeurs à elle**, pour que
   `resume` et `reproduce` relisent au bit près ce qui a servi. Seuil : le bruit va de 1e-7 à 3e-6, la plus petite révision réelle vue
   est à 1,8e-5. La comparaison se fait avec la version gardée, pas avec le dernier téléchargement : une dérive lente finit par en écrire une.
2. **Fichiers en zstd** au lieu de snappy : 24 % plus petits, même vitesse de lecture, mêmes valeurs. Les anciens ne sont pas réécrits.
3. **Une règle de conservation** (`patrick storage prune-prices`, à blanc par défaut). Sont gardées :

| Versions gardées | Pourquoi |
|---|---|
| Citées par un run ou un modèle archivé | `resume`, `reproduce`, explication d'un pari |
| La dernière de chaque série, et celle aux données les plus récentes | prochain run, fraîcheur, courbes macro |
| Toutes celles des 11 derniers jours | une série que Yahoo ne sert plus se recolle jusqu'à 10 jours après (`history_repair`) ; un run n'est inscrit qu'après son téléchargement |
| La dernière de chaque configuration vue depuis 30 jours | reprise d'une colonne absente des autres configurations |
| Celle qui explique le dernier signal réel de chaque modèle exporté | `live/explain.py` |
| La dernière de chaque mois | comparer les révisions dans `/donnees` |
| Les séries importées à la main, et tout fichier sans ligne d'index | introuvables ailleurs ; décision du 13/12 |

   Les autres lecteurs du magasin ne demandent que la version du run (`simulate`, `resume`, niveaux d'une page de run) ou la dernière de la
   série (profondeur d'historique, fraîcheur, courbes) : la règle les garde toutes.

4. **Le partage ne porte que les versions citées**, à la publication comme à la fusion. Un PC à jour qui lit un ancien partage n'y reprend
   donc plus les autres. `patrick storage prune-share` (à blanc par défaut) retire du dossier partagé ce qui s'y est accumulé.
5. **La tâche de nuit peut appliquer la règle** juste avant la sauvegarde. Éteint par défaut :
   `patrick storage prune-prices --nightly` l'allume sur ce PC. Sans lui le magasin recommence à grossir d'environ 1,2 Go par jour ;
   avec lui il devrait se tenir autour de 30 Go.

## Garde-fous

- Suppression refusée si un worker vit, si un job tourne, pendant la tâche de nuit et pendant un échange avec l'autre PC
  (`exchange_lock`, tenu jusqu'à la fin).
- Les lignes d'index partent d'abord, sous le verrou de l'index et après copie (`_index.avant-purge-*.json`, trois gardées) ; les fichiers
  ensuite. La liste est écrite avant (`_purge_en_cours.json`) : une purge coupée se termine au passage suivant, et un fichier qui a encore
  sa ligne n'est jamais supprimé. Une série garde toujours sa dernière ligne.
- `prune-share --apply` refuse tant que le manifeste annonce un fichier à retirer : l'autre PC vérifie chaque fichier annoncé, sa fusion
  s'arrêterait. Il s'arrête aussi si un lot ou la base du partage est illisible.

## Conséquences

- Résultat à blanc le 14/12 : 91 660 versions et 177,7 Go à retirer de ce PC ; 94 819 fichiers et 184,2 Go du Drive.
- Une version retirée ne se retrouve pas : comparer deux téléchargements d'un même mois passé n'est plus possible dans `/donnees`.
- **Les deux PC doivent être à jour avant de toucher au Drive.** Un PC resté sur l'ancien code y republierait tout son magasin.
- Cette règle s'appuie sur la réception par run (étape 2, PR 157) : un cours venu de l'autre PC n'y devient jamais la dernière version
  d'une série connue ici. Sans elle, la version citée d'un vieux run passerait pour la plus récente.
