# Mesures du lot A : Sharpe, incertitude, médiane récente, Black-Litterman, calibration (2026-12-26)

Cinq mesures (QT1 à QT5 des 70 idées du 25/12), base de PATRICK en lecture seule. QT1 et QT2 corrigent un calcul (ADR 0053). QT3, QT4 et QT5
ne changent ni signal, ni champion, ni calibrateur par défaut. Rien ici n'est un conseil d'achat ou de vente.

| Code | Question | Réponse |
|---|---|---|
| QT1 | Le Sharpe déflaté conclut-il trop souvent quand les rendements se recouvrent ? | Oui pour des rendements autocorrélés (jusqu'à 37 % au lieu de 5 %). Non pour les tranches du simulateur |
| QT2 | L'intervalle de « Résultat réel » contient-il la vraie valeur 95 fois sur 100 ? | Non : 41 à 82 % dès l'horizon 5. Par blocs de semaines : 92 à 99 %, sauf toutes lignes à 200 jours (84 %) |
| QT3 | Comparer P(hausse) à sa médiane récente fait-il mieux que la classe ? | Non, aucun effet mesurable |
| QT4 | Black-Litterman bat-il sa référence HRP, frais compris ? | Non : Sharpe plus bas sur les plis de test, rien de prouvé sur le holdout |
| QT5 | Quelle calibration des vraies prédictions ? | La température bat l'isotone, mais ne bat pas la fréquence de base sur les plis de test |

## QT1. Taille du test du Sharpe déflaté

`scripts/dsr_size_study.py` : 4 000 tirages, vrai Sharpe nul, test à 5 %. Part des tirages déclarés positifs :

| Rendements quotidiens | 250 j : indépendante | Newey-West | maximum des deux | 750 j : indépendante | Newey-West | maximum |
|---|---|---|---|---|---|---|
| Tranches du simulateur, h = 5 | 5,2 % | 5,5 % | 4,9 % | | | |
| Tranches du simulateur, h = 21 | 5,3 % | 8,0 % | 4,7 % | | | |
| Autocorrélation −0,1 | 3,4 % | 4,9 % | 3,3 % | | | |
| Autocorrélation +0,2 | 9,1 % | 6,6 % | 6,6 % | 8,8 % | 5,6 % | 5,6 % |
| Rendements à 5 j notés chaque jour | 24,2 % | 8,7 % | 8,7 % | 23,6 % | 8,1 % | 8,1 % |
| Rendements à 21 j notés chaque jour | 37,2 % | 10,9 % | 10,9 % | 35,4 % | 9,6 % | 9,6 % |

Sur 750 jours, les tranches restent entre 4,5 et 6,5 % (indépendante) et 4,0 et 6,2 % (maximum).

**Lecture.** L'idée supposait que les tranches de h jours autocorrèlent les rendements du simulateur. C'est faux : une position tenue
plusieurs jours garde des rendements quotidiens presque indépendants. Newey-West seul y serait même moins bon (8 % à h = 21). Le défaut
n'apparaît que si les rendements eux-mêmes sont autocorrélés. D'où la règle : la plus grande des deux erreurs-types. Elle reste un peu
trop optimiste sur des rendements à 5 ou 21 jours notés chaque jour (8 à 11 % au lieu de 5).

## QT2. Intervalle de « Résultat réel »

`scripts/live_interval_study.py` : vraies dates, vrais actifs et vrais horizons des signaux, issues tirées au hasard avec des mouvements
communs. 100 tirages, soit ± 4 points environ. Part des intervalles à 95 % qui contiennent la vraie valeur, avant (lignes indépendantes) puis
après (blocs de semaines) :

| Groupe | 60 jours | 200 jours |
|---|---|---|
| Classe d'actifs, h = 1 | 78 → 93 % | 73 → 94 % |
| Classe d'actifs, h = 5 | 47 → 96 % | 44 → 92 % |
| Classe d'actifs, h = 10 | 41 → 97 % | 43 → 95 % |
| Un modèle, h = 5 | 82 → 99 % | 79 → 92 % |
| Un modèle, h = 10 | 71 → 98 % | 73 → 95 % |
| Toutes lignes, h = 1 à 10 | 64 → 94 % | 57 → 84 % |

Les intervalles s'élargissent : ± 2,1 → ± 6,3 points pour une classe à h = 5 sur 60 jours, ± 0,7 → ± 1,5 toutes lignes. Celui d'une semaine
passe de 57–79 % à 95–98 %. Reste un défaut : toutes lignes sur 200 jours, 84 %.

## QT3. P(hausse) comparée à sa médiane récente

`scripts/median_direction_study.py` : signaux réels des champions, lignes reconstituées exclues : 59 518 signaux, 3 470 modèles, 02/10 au 24/12/2026, soit 13 semaines. Médiane
des P(hausse) passées du même modèle, connues ce jour-là. Bonnes directions, incertitude à 95 % par semaines :

| Règle | Bonnes directions | Écart avec la classe |
|---|---|---|
| Classe annoncée (règle actuelle) | 50,3 % | |
| P(hausse) au-dessus de sa médiane récente | 50,3 % | −0,1 pt [−1,0 ; +0,9] |
| P(hausse) ≥ 50 % | 49,9 % | −0,4 pt [−1,1 ; +0,3] |

Avec au moins 20 signaux d'historique (23 597) : +0,6 pt [−2,6 ; +3,9]. Par horizon, l'incertitude contient zéro partout, de −1,7 (h = 3)
à +1,3 (h = 5). **Résultat nul**, règle écartée. Limite : 13 semaines seulement ; un effet de moins d'un point resterait invisible.

## QT4. Black-Litterman contre sa référence HRP

`scripts/black_litterman_oos.py` : univers par défaut, P(hausse) calibrées des champions actuels, révision toutes les h séances, poids
appliqués à partir de la séance suivante, 10 points de base (pb) sur la part déplacée.

| Période | h | BL : rendement, Sharpe, repli | HRP : rendement, Sharpe, repli | Écart de Sharpe (90 %) |
|---|---|---|---|---|
| Plis de test, 2014–2025, sans pétrole | 5 | +15,8 %, 0,70, −39,5 % | +5,9 %, 1,05, −11,5 % | −0,35 [−0,91 ; +0,23] |
| | 10 | +6,3 %, 0,45, −29,0 % | +6,0 %, 1,05, −11,3 % | −0,60 [−1,12 ; −0,07] |
| | 20 | +16,3 %, 0,85, −24,7 % | +6,3 %, 1,10, −11,5 % | −0,24 [−0,73 ; +0,29] |
| Holdout, 08/2025–12/2026 | 5 | +56,2 %, 1,98, −11,7 % | +6,2 %, 0,99, −5,6 % | +0,99 [−0,36 ; +2,36] |
| | 10 | +29,5 %, 1,15, −16,8 % | +7,7 %, 1,22, −5,3 % | −0,07 [−1,64 ; +1,40] |
| | 20 | +2,0 %, 0,21, −30,9 % | +7,9 %, 1,22, −5,5 % | −1,00 [−2,50 ; +0,38] |

Le pétrole WTI est retiré des plis de test : son cours négatif du 20/04/2020 donne un rendement de −306 % qui fausse la courbe (volatilité de
168 % à h = 5). Avec lui, les écarts sont de −0,79, −0,74 et −0,48, donc plus défavorables encore.

- Rotation : 24 à 47 fois le portefeuille par an à h = 5 et 10, contre 4 à 7 pour HRP. Sans frais, la conclusion est la même.
- Sans le VIX, qui ne s'achète pas : mêmes conclusions (holdout h = 5 : +0,56 [−0,76 ; +1,89]).
- Black-Litterman concentre : 16 à 30 % de volatilité contre 6 %.

**Lecture.** Les champions ont été choisis en partie sur ces mêmes scores, ce qui avantage Black-Litterman. Son Sharpe est pourtant plus bas
sur les trois horizons des plis de test, mais l'écart n'est net qu'à h = 10. Le bon chiffre du holdout à h = 5 tient sur 16 mois, un horizon sur trois, et son incertitude contient zéro. La section de
`/portfolio` reste une lecture des avis des modèles, pas une allocation à suivre.

## QT5. Température, isotone ou rien

`scripts/calibration_real_study.py`, sans réentraînement : champions non calibrés, carte ajustée sur les premières lignes d'un segment
jamais vu, jugée sur la suite avec un écart de h jours. Score de Brier de P(hausse), plus bas = meilleur ; incertitude à 95 % par actif.

| | 4 classes, holdout | Hausse ou baisse, plis de test |
|---|---|---|
| Modèles, actifs | 352, 102 | 197, 163 |
| Lignes de calibration par segment | 150 | 200 |
| Aucune | 0,2766 | 0,2915 |
| Température | **0,2544** | **0,2544** |
| Isotone | 0,2878 | 0,2783 |
| Platt | 0,2779 | 0,2629 |
| Fréquence de base, sans modèle | 0,2693 | 0,2544 |
| Température − isotone | −0,0335 [−0,0434 ; −0,0250] | −0,0239 [−0,0274 ; −0,0204] |
| Température − fréquence de base | −0,0149 [−0,0245 ; −0,0071] | −0,0001 [−0,0020 ; +0,0022] |

**Lecture.**

- La température bat l'isotone pour 75 % des modèles sur le holdout et 98 % sur les plis de test. L'isotone fait pire que « rien » sur le
  holdout.
- Le gain vient surtout d'un rapprochement vers 50 % : 0,2544 reste au-dessus de 0,25, le score d'un 50 % constant. La température ne crée
  pas d'information, elle retire de l'excès de confiance.
- Limites : 150 à 200 lignes de calibration, peu pour l'isotone, qui en demande davantage. À l'entraînement, la part de calibration est
  d'environ 7,5 % de l'historique, souvent plus grande. Les modèles sont des champions **non** calibrés, la carte est ajustée après coup.
- Le défaut (`isotonic`) n'est pas changé. La suite serait un essai à l'entraînement sur quelques cibles, à décider par Léon.
