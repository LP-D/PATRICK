# Lot quant 2 : prévision probabiliste (PC1 à PC25), 26/12/2026

**En bref.** Les P(hausse) stockées sont trop sûres d'elles : leur Brier est **pire que celui de la fréquence de base** aux trois horizons
mesurés. Une carte de Platt à deux paramètres, ajustée après coup sur les plis de test, enlève 3 % du Brier à 1 jour, 7 % à 5 jours et
16 % à 20 jours. Aucune méthode plus élaborée ne fait nettement mieux, et le résultat rejoint la fréquence de base sans la battre de façon
utile : on corrige un excès de confiance, on ne crée pas de talent. Neuf codes gardés comme outils non branchés (dont PC19, déjà présent) ; seize sans
avantage ou écartés. Ce qui est gardé et ce qui reste à
brancher : section « Décision », en fin de rapport.

## Méthode

- **Données** : prédictions déjà stockées, base ouverte en lecture seule, aucun réentraînement. `panel` : 120 actifs tirés au hasard,
  un run au hasard par actif aux horizons 1, 5 et 20 (350 modèles, 104 329 lignes de holdout). `multi` : 143 paires actif × horizon ayant
  au moins trois modèles aux dates communes. `classes` : 190 holdouts dont les quatre probabilités sont stockées.
- **Pas les champions** : un champion est choisi au holdout ; le comparer à lui-même recalibré avantagerait la version stockée.
- **Ajustement** sur les plis de test, purgés des h dernières lignes ; **jugement** sur le holdout. Réglages fixés avant la lecture.
- **Écart** = méthode - référence, négatif = mieux. Intervalle à 95 % par blocs de dates de max(10, 2h) jours, toutes les séries d'une
  date tirées ensemble. Log-loss calculée avec P bornée à [0,001 ; 0,999].
- **Essais** : environ 150 écarts sont lus au même holdout. Un intervalle qui frôle zéro ne prouve rien.
- **Reproduire** : le code des idées écartées et les deux scripts sont au commit `592d1bb1` (`patrick/scripts/quant2_extraction.py`,
  puis `quant2_mesures.py`), retirés ensuite selon la règle 4 des lots.

### Un retrait fait après une première lecture

Le premier passage donnait Hedge et les poids ajustés gagnants à 1 jour. Quatre paires en étaient la cause : **DGS2, DGS10, DGS30 et
EURUSD=X à 1 jour**, dont certains modèles ont une AUC de 0,80 à 0,998, le signe d'une fuite. Elles sont écartées en entier dès qu'un modèle
dépasse 0,75 à 1 jour, holdout compris. C'est un contrôle de données décidé après coup ; il ôte l'avantage, il ne le crée pas.

## Le constat principal

| Horizon | Brier stocké | Fréquence de base | Platt après coup | Platt - stocké | Platt - base |
|---|---|---|---|---|---|
| 1 | 0,2564 | 0,2497 | 0,2494 | -0,0070 [-0,0082 ; -0,0058] | -0,0003 [-0,0004 ; -0,0001] |
| 5 | 0,2678 | 0,2500 | 0,2499 | -0,0179 [-0,0209 ; -0,0151] | -0,0002 [-0,0004 ; +0,0001] |
| 20 | 0,2974 | 0,2506 | 0,2505 | -0,0469 [-0,0541 ; -0,0393] | -0,0001 [-0,0009 ; +0,0007] |

L'ECE passe de 0,082 à 0,038 (1 jour), de 0,137 à 0,059 (5 jours), de 0,231 à 0,098 (20 jours).

Les runs **déjà calibrés par isotone** dans leurs plis restent trop sûrs d'eux : Platt après coup y gagne encore 0,0066, 0,0121 et 0,0297.
**Limite importante** : un seul des 350 modèles tirés utilise la température, choix par défaut du formulaire aujourd'hui. Ces chiffres
décrivent le stock, pas ce que donnera un run lancé maintenant.

## Résultats par code

Colonnes de chiffres : écart de Brier à 1, 5 et 20 jours, sauf mention contraire.

| Code | Résultat | Verdict |
|---|---|---|
| PC1 fiabilité CORP | Taille du test tenue en simulation. MCB et ECE à 10 tranches classent les modèles pareil (corrélation de rang 0,97) | Gardé (mesure) |
| PC2 décomposition | Mauvaise calibration 0,015 / 0,031 / 0,077 contre discrimination 0,006 / 0,009 / 0,017 : 12 à 13 % des modèles seulement discriminent plus qu'ils ne se trompent de niveau | Gardé (mesure) |
| PC3 bêta | Contre Platt : 0,0000 / -0,0001 / +0,0003, non distinguable ; contre température : non distinguable ; bat Venn-Abers (-0,0043 / -0,0072 / -0,0235) | Sans avantage |
| PC4 Dirichlet, 4 classes | Log-loss contre brut -0,186 [-0,342 ; -0,072], contre température **+0,101** [+0,056 ; +0,154] ; ajusté sur une moitié de holdout | Écarté |
| PC5 spline monotone | Contre Platt : 0,0000 / -0,0001 / +0,0003 ; à 20 jours [-0,0003 ; +0,0011] | Sans avantage |
| PC6 glissante | Contre Platt figée : +0,0003 / +0,0013 / **+0,0093** ; en réel à 5 jours **+0,0081** [+0,0030 ; +0,0129] | Écarté |
| PC7 groupée, rétrécie | Contre Platt : 0,0000 / -0,0005 [-0,0009 ; -0,0000] / -0,0020 [-0,0041 ; +0,0002] | Gardé, gain à confirmer |
| PC8 par régime | Contre Platt : +0,0002 / +0,0007 / +0,0018, zéro exclu partout | Écarté |
| PC9 Saerens | Contre Platt : **+0,0119 / +0,0308 / +0,0599** ; suppose des classes bien séparées, ce qu'elles ne sont pas | Écarté |
| PC10 linéaire bêta | Contre la moyenne recalibrée par Platt : 0,0000 partout | Sans avantage |
| PC11 mélange logarithmique | Contre la moyenne simple : +0,0003 / **+0,0017 / +0,0201** ; égal une fois les entrées recalibrées | Écarté |
| PC12 Hedge, AdaHedge | Hedge -0,0002 / +0,0004 / **+0,0134** ; AdaHedge **+0,0016 / +0,0041 / +0,0163** | Écarté |
| PC13 experts dormants | +0,0009 / +0,0034 / +0,0154 ; sur les seules dates à trou (26 %) : aucun écart | Écarté |
| PC14 rétrécie vers l'équipondération | -0,0001 / -0,0004 / -0,0025 [-0,0047 ; -0,0005] ; à 20 jours, recalibrer la moyenne gagne six fois plus (-0,0159) | Sans avantage |
| PC15 oubli exponentiel | -0,0001 / -0,0002 / +0,0015 | Sans avantage |
| PC16 extrémisation | Coefficient médian 0,22 / 0,12 / 0,06, très en dessous de 1 : il faut **resserrer**, pas étaler. Égale à Platt | Sans avantage |
| PC17 autres horizons | Contre Platt : +0,0002 à 5 jours, **+0,0012** [+0,0006 ; +0,0018] à 20 jours | Écarté |
| PC18 MinT | Indices : +0,0018 [-0,0001 ; +0,0038] ; composants : 0,0000. Voir la limite plus bas | Écarté, peu testé |
| PC19 conforme adaptatif | Existait (`conformal.direction_sets`). Écart moyen à 80 % : 0,055 → 0,024 / 0,069 → 0,026 / 0,099 → 0,050 | Déjà présent ; version avec délai gardée |
| PC20 CQR | Voir ci-dessous | Gardé pour le mode « quantile » |
| PC21 PID | Écart à 80 % : 0,006 / 0,008 / 0,022, mieux que l'adaptatif (-0,017 / -0,018 / -0,027, zéro exclu) | Gardé |
| PC22 PIT | Densité constante rejetée par Knüppel sur 75 / 62 / 40 % des actifs, densité à l'échelle de la volatilité sur 20 / 15 / 35 % | Gardé (mesure), Knüppel seul au-delà de 1 jour |
| PC23 CRPS des queues | Désigne un autre gagnant que le CRPS entier dans 12 à 30 % des cas | Gardé (mesure) |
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

Le mode « quantile » actuel couvre 65 % au lieu de 80 % à 20 jours ; CQR le corrige (Winkler -0,5 %, -1,7 %, -4,7 %, zéro exclu). Mais la bande
constante, plus simple, reste meilleure à 5 et 20 jours (CQR +2,0 % et +5,8 %). CQR ne sert que si le mode « quantile » est utilisé.

### PC19 et PC21, ce que la bonne couverture n'apporte pas

Les ensembles PID couvrent bien 80 %, mais quand ils désignent un seul sens, ils ont raison 52, 51 et 49 % du temps, contre 52, 52 et 54 %
de hausses sur les mêmes jours. La garantie est tenue, l'information n'est pas là.

`direction_sets` lit les h - 1 derniers scores avant qu'ils soient dénoués. Effet mesuré sur la couverture : au plus 0,002, sans conséquence.

### PC25, l'abstention

Sur les 20 % de signaux les plus sûrs, la justesse dépasse « toujours hausse » (sur les mêmes jours) de +0,4, +0,2 et +0,6 point avec les
probabilités stockées, intervalles de ±2 à ±4 points. Après Platt : +0,7, **+0,9** [+0,3 ; +1,4] et -0,6 point. Un intervalle sur neuf exclut zéro, ce
qui ne suffit pas : refuser les signaux peu sûrs ne donne pas d'avantage démontré.

### PC18, une limite de principe et une limite de données

Entre horizons d'un même actif à une même date, il n'y a rien à réconcilier : 1, 5 et 20 jours sont trois sommes de trois morceaux inconnus, donc
toujours cohérentes. Entre indice et composants, seuls trois composants du CAC 40 et trois du DAX avaient des dates communes suffisantes, à 1 jour
(R² de leur somme 0,61 et 0,69). L'idée n'est pas réfutée ; les données stockées ne permettent pas de la juger mieux.

## Limites

- Trois horizons (1, 5, 20). Le réel à 20 jours tient sur 535 lignes et trop peu de dates pour un intervalle : non conclu.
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
| CQR | `models/value.py`, mode « quantile » | Seulement si ce mode est utilisé : la bande constante reste meilleure à 5 et 20 jours |

### Conséquences

- Recalibrer rapproche P(hausse) de la fréquence de base : les seuils des fonds, réglés sur des probabilités trop sûres, laisseraient passer
  bien moins de signaux. Un branchement impose de les revoir.
- À vérifier à part : les champions à 1 jour de DGS2, DGS10, DGS30 et EURUSD=X, paires dont certains modèles ont une AUC de 0,80 à 0,998.
