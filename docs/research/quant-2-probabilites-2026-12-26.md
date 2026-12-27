# Lot quant 2 : prévision probabiliste (PC1 à PC25), 26/12/2026

Chiffres recalculés le 27/12/2026 avec le filtre d'alignement (section « Recalcul du 27/12/2026 »).

**En bref.** Les P(hausse) stockées sont trop sûres d'elles : leur Brier est **pire que celui de la fréquence de base** aux trois horizons
mesurés. Une carte de Platt à deux paramètres, ajustée après coup sur les plis de test, enlève 3 % du Brier à 1 jour, 7 % à 5 jours et
16 % à 20 jours. Aucune méthode plus élaborée ne fait nettement mieux, et le résultat rejoint la fréquence de base sans la battre : on corrige un excès de confiance, on ne crée pas de talent. Neuf codes gardés comme outils non branchés (dont PC19, déjà présent) ; seize sans
avantage ou écartés. Ce qui est gardé et ce qui reste à
brancher : section « Décision », en fin de rapport.

## Méthode

- **Données** : prédictions déjà stockées, base ouverte en lecture seule, aucun réentraînement. `panel` : 120 actifs tirés au hasard,
  un run au hasard par actif aux horizons 1, 5 et 20 (350 modèles tirés, 342 après le filtre, soit 114 par horizon et 102 424 lignes de holdout). `multi` : 136 paires actif × horizon ayant
  au moins trois modèles aux dates communes. `classes` : 190 holdouts dont les quatre probabilités sont stockées.
- **Pas les champions** : un champion est choisi au holdout ; le comparer à lui-même recalibré avantagerait la version stockée.
- **Ajustement** sur les plis de test, purgés des h dernières lignes ; **jugement** sur le holdout. Réglages fixés avant la lecture.
- **Écart** = méthode - référence, négatif = mieux. Intervalle à 95 % par blocs de dates de max(10, 2h) jours, toutes les séries d'une
  date tirées ensemble. Log-loss calculée avec P bornée à [0,001 ; 0,999].
- **Essais** : environ 150 écarts sont lus au même holdout. Un intervalle qui frôle zéro ne prouve rien.
- **Reproduire** : le code des idées écartées et les deux scripts sont au commit `592d1bb1` (`patrick/scripts/quant2_extraction.py`,
  puis `quant2_mesures.py`), retirés ensuite selon la règle 4 des lots.

### Recalcul du 27/12/2026

La première version écartait après coup DGS2, DGS10, DGS30 et EURUSD=X à 1 jour, dont certains modèles ont une AUC de 0,80 à 0,998 : une fuite
de dates, expliquée depuis (`fuite-taux-eurusd-2026-12-27.md`). Ce retrait au vu des scores est remplacé par le filtre de
`tracking/study_filter.py` (PR 257), qui juge chaque run sur ses entrées. Il retire 8 modèles du `panel` (4 séries FRED, 4 cibles d'Asie) et 7 paires
sur 143 de `multi`, aucun de `classes` ni des indices (PC4 et PC18 inchangés). Plus aucun modèle restant ne dépasse 0,75 à 1 jour.

Mêmes extractions et mêmes scripts. **Aucun verdict ne change.** Deux conclusions s'affaiblissent :

- à 1 jour, Platt après coup ne bat plus la fréquence de base : -0,0001 [-0,0002 ; +0,0001], contre -0,0003 [-0,0004 ; -0,0001] avant ;
- la bande constante n'est pas toujours meilleure que CQR à 5 et 20 jours : cela dépend des actifs tirés (PC20).

## Le constat principal

| Horizon | Brier stocké | Fréquence de base | Platt après coup | Platt - stocké | Platt - base |
|---|---|---|---|---|---|
| 1 | 0,2564 | 0,2497 | 0,2496 | -0,0068 [-0,0081 ; -0,0056] | -0,0001 [-0,0002 ; +0,0001] |
| 5 | 0,2679 | 0,2501 | 0,2499 | -0,0180 [-0,0210 ; -0,0152] | -0,0002 [-0,0004 ; +0,0001] |
| 20 | 0,2971 | 0,2506 | 0,2505 | -0,0466 [-0,0538 ; -0,0396] | -0,0001 [-0,0010 ; +0,0008] |

L'ECE passe de 0,080 à 0,038 (1 jour), de 0,138 à 0,058 (5 jours), de 0,230 à 0,099 (20 jours).

Les runs **déjà calibrés par isotone** dans leurs plis restent trop sûrs d'eux : Platt après coup y gagne encore 0,0063, 0,0121 et 0,0294.
**Limite importante** : un seul des 350 modèles tirés utilise la température, choix par défaut du formulaire aujourd'hui. Ces chiffres
décrivent le stock, pas ce que donnera un run lancé maintenant.

## Résultats par code

Colonnes de chiffres : écart de Brier à 1, 5 et 20 jours, sauf mention contraire.

| Code | Résultat | Verdict |
|---|---|---|
| PC1 fiabilité CORP | Taille du test tenue en simulation. MCB et ECE à 10 tranches classent les modèles pareil (corrélation de rang 0,97) | Gardé (mesure) |
| PC2 décomposition | Mauvaise calibration 0,015 / 0,032 / 0,077 contre discrimination 0,006 / 0,009 / 0,017 : 11 à 13 % des modèles seulement discriminent plus qu'ils ne se trompent de niveau | Gardé (mesure) |
| PC3 bêta | Contre Platt : 0,0000 / -0,0001 / +0,0003, non distinguable ; contre température : non distinguable ; bat Venn-Abers (-0,0043 / -0,0074 / -0,0239) | Sans avantage |
| PC4 Dirichlet, 4 classes | Log-loss contre brut -0,186 [-0,342 ; -0,072], contre température **+0,101** [+0,056 ; +0,154] ; ajusté sur une moitié de holdout | Écarté |
| PC5 spline monotone | Contre Platt : 0,0000 / -0,0001 / +0,0003 ; à 20 jours [-0,0004 ; +0,0011] | Sans avantage |
| PC6 glissante | Contre Platt figée : +0,0004 / +0,0013 / **+0,0091** ; en réel à 5 jours **+0,0081** [+0,0028 ; +0,0131] | Écarté |
| PC7 groupée, rétrécie | Contre Platt : 0,0000 / -0,0005 [-0,0009 ; -0,0000] / -0,0021 [-0,0044 ; +0,0006] | Gardé, gain à confirmer |
| PC8 par régime | Contre Platt : +0,0002 / +0,0007 / +0,0018, zéro exclu partout | Écarté |
| PC9 Saerens | Contre Platt : **+0,0110 / +0,0313 / +0,0604** ; suppose des classes bien séparées, ce qu'elles ne sont pas | Écarté |
| PC10 linéaire bêta | Contre la moyenne recalibrée par Platt : 0,0000 partout | Sans avantage |
| PC11 mélange logarithmique | Contre la moyenne simple : +0,0002 / **+0,0017 / +0,0201** ; égal une fois les entrées recalibrées | Écarté |
| PC12 Hedge, AdaHedge | Hedge 0,0000 / -0,0003 / **+0,0134** ; AdaHedge **+0,0016 / +0,0034 / +0,0163** | Écarté |
| PC13 experts dormants | +0,0009 / +0,0029 / +0,0154 ; sur les seules dates à trou (25 %) : aucun écart | Écarté |
| PC14 rétrécie vers l'équipondération | 0,0000 / -0,0008 / -0,0025 [-0,0047 ; -0,0005] ; à 20 jours, recalibrer la moyenne gagne six fois plus (-0,0159) | Sans avantage |
| PC15 oubli exponentiel | 0,0000 / -0,0002 / +0,0015 | Sans avantage |
| PC16 extrémisation | Coefficient médian 0,21 / 0,12 / 0,06, très en dessous de 1 : il faut **resserrer**, pas étaler. Égale à Platt | Sans avantage |
| PC17 autres horizons | Contre Platt : +0,0001 à 5 jours, **+0,0008** [+0,0001 ; +0,0016] à 20 jours | Écarté |
| PC18 MinT | Indices : +0,0018 [-0,0001 ; +0,0038] ; composants : 0,0000. Voir la limite plus bas | Écarté, peu testé |
| PC19 conforme adaptatif | Existait (`conformal.direction_sets`). Écart moyen à 80 % : 0,055 → 0,023 / 0,069 → 0,026 / 0,099 → 0,050 | Déjà présent ; version avec délai gardée |
| PC20 CQR | Voir ci-dessous | Gardé pour le mode « quantile » |
| PC21 PID | Écart à 80 % : 0,006 / 0,008 / 0,022, mieux que l'adaptatif (-0,017 / -0,018 / -0,028, zéro exclu) | Gardé |
| PC22 PIT | Densité constante rejetée par Knüppel sur 75 / 62 / 40 % des actifs, densité à l'échelle de la volatilité sur 20 / 15 / 35 % ; second tirage : 75 / 68 / 62 contre 25 / 30 / 42 % | Gardé (mesure), Knüppel seul au-delà de 1 jour |
| PC23 CRPS des queues | Désigne un autre gagnant que le CRPS entier dans 12 à 30 % des cas (22 à 30 % au second tirage) | Gardé (mesure) |
| PC24 Brier pondéré | Ne change le gagnant que dans 4 % des séries ; pondéré par le mouvement **réalisé**, il devient impropre | Sans avantage |
| PC25 risque-couverture | Voir ci-dessous | Gardé (mesure) |

### PC20, bandes de l'objectif « valeur exacte »

Aucune valeur prévue n'est stockée au holdout. Les deux bandes de `ValueModel.interval` ont donc été **rejouées sur les cours** de 40 actifs
(prévision ponctuelle nulle, LightGBM quantile sur cinq variables de volatilité et de tendance) : ordre de grandeur, pas mesure des modèles en place.

| Bande à 80 % | Couverture 1 / 5 / 20 j | Score de Winkler 1 / 5 / 20 j |
|---|---|---|
| Constante (actuelle) | 0,82 / 0,81 / 0,81 | 3,28 / **3,21** / **3,16** |
| Quantile (actuelle, en option) | 0,76 / 0,72 / **0,65** | 3,23 / 3,34 / 3,58 |
| CQR | 0,78 / 0,78 / 0,77 | **3,21** / 3,27 / 3,34 |

Le mode « quantile » actuel couvre 65 % au lieu de 80 % à 20 jours ; CQR le corrige (Winkler -0,5 %, -1,7 %, -4,7 %, zéro exclu). Contre la bande
constante, plus simple, CQR fait moins bien à 5 et 20 jours sur ce tirage (+2,0 % et +5,8 %).

**Le filtre ne retire aucun de ces 40 actifs : ces chiffres sont inchangés.** Mais la liste filtrée décale le tirage (un actif sur trois, par ordre
alphabétique), et ce second échantillon de 40 actifs, dont 9 communs, ne dit pas la même chose :

| Écart de Winkler, 1 / 5 / 20 j | Premier tirage | Second tirage |
|---|---|---|
| CQR contre quantile | -0,5 / -1,7 / -4,7 %, zéro exclu | -0,6 / -2,3 / -5,1 %, zéro exclu |
| CQR contre constante | -1,9 / **+2,0 / +5,8 %**, zéro exclu | -4,8 % [-9,9 ; -1,6] / -2,5 % [-7,7 ; +0,8] / -0,6 % [-6,3 ; +3,3] |

CQR corrige donc bien le mode « quantile ». Entre CQR et la bande constante, rien n'est tranché à 5 et 20 jours.

### PC19 et PC21, ce que la bonne couverture n'apporte pas

Les ensembles PID couvrent bien 80 %, mais quand ils désignent un seul sens, ils ont raison 52, 51 et 50 % du temps, contre 52, 52 et 54 %
de hausses sur les mêmes jours. La garantie est tenue, l'information n'est pas là.

`direction_sets` lit les h - 1 derniers scores avant qu'ils soient dénoués. Effet mesuré sur la couverture : au plus 0,002, sans conséquence.

### PC25, l'abstention

Sur les 20 % de signaux les plus sûrs, la justesse dépasse « toujours hausse » (sur les mêmes jours) de 0,0, -0,1 et +0,5 point avec les
probabilités stockées, intervalles de ±2 à ±4 points. Après Platt : **+0,7** [+0,1 ; +1,3], **+0,9** [+0,3 ; +1,4] et -0,4 point. Deux intervalles
excluent zéro, sur neuf lus et pour moins d'un point : cela ne suffit pas, refuser les signaux peu sûrs ne donne pas d'avantage démontré.

### PC18, une limite de principe et une limite de données

Entre horizons d'un même actif à une même date, il n'y a rien à réconcilier : 1, 5 et 20 jours sont trois sommes de trois morceaux inconnus, donc
toujours cohérentes. Entre indice et composants, seuls trois composants du CAC 40 et trois du DAX avaient des dates communes suffisantes, à 1 jour
(R² de leur somme 0,61 et 0,69). L'idée n'est pas réfutée ; les données stockées ne permettent pas de la juger mieux.

## Limites

- Trois horizons (1, 5, 20). Le réel à 20 jours tient sur 513 lignes et trop peu de dates pour un intervalle : non conclu.
- À 20 jours, le holdout ne contient qu'une quinzaine de périodes indépendantes.
- Une seule période de marché au holdout (avril 2025 à décembre 2026).

## Décision (proposée, Léon tranche les branchements)

Code gardé : `patrick/models/calib_binary.py`, `calib_grouped.py`, `patrick/validation/score_corp.py`, `score_pit.py`,
`score_weighted.py`, `conformal_online.py`, `conformal_cqr.py`.

1. **Rien n'est branché** : calibrateur par défaut, champions, signaux et fonds inchangés.
2. **Gardés comme outils**, sans appelant :
   - Platt après coup (`PlattMap`) et sa version groupée par classe d'actifs (`GroupedPlatt`, PC7) ;
   - décomposition CORP (PC1, PC2), tests de densité (PC22), CRPS des queues (PC23), courbe risque-couverture (PC25) ;
   - conforme en ligne avec délai, adaptatif (PC19) et PID (PC21), et CQR (PC20).
3. **Code retiré** : PC3 à PC6, PC8 à PC18 et PC24, sans avantage ou nuisibles. Il reste lisible au commit `592d1bb1`.
4. **À ne pas reproposer sans fait nouveau** : poids de combinaison ajustés ou en ligne, mélange logarithmique, correction de Saerens,
   calibration glissante ou par régime.

### Reste à brancher, si Léon le décide

| Quoi | Où | Condition |
|---|---|---|
| Platt après coup sur la P(hausse) affichée et lue par les fonds | `live/predict.py`, sur option éteinte | Refaire d'abord la mesure sur des runs calibrés par température, le défaut actuel : un seul figurait dans l'échantillon |
| Décomposition CORP à côté de l'ECE | page d'un run | Aucune |
| PID à la place de l'adaptatif | `tracking/history.py` | Aucune ; la justesse ne change pas, seule la couverture annoncée devient exacte |
| CQR | `models/value.py`, mode « quantile » | Seulement si ce mode est utilisé ; contre la bande constante, le résultat dépend des actifs tirés |

### Conséquences

- Recalibrer rapproche P(hausse) de la fréquence de base : les seuils des fonds, réglés sur des probabilités trop sûres, laisseraient passer
  bien moins de signaux. Un branchement impose de les revoir.
- Les champions à 1 jour de DGS2, DGS10, DGS30 et EURUSD=X viennent d'une fuite de dates (`fuite-taux-eurusd-2026-12-27.md`) ; leur retrait se fait à part.
