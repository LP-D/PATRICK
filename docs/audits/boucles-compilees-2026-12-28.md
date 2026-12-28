# Boucles de calcul compilées avec numba (28/12/2026)

Suite du [HMM compilé](hmm-compile-2026-12-28.md), qui explique pourquoi numba plutôt que C++ ou Rust : à vitesse égale, il est déjà
installé et ne demande aucune DLL. Ici, toutes les boucles de calcul en Python ont été relues, et celles qui y gagnent ont été compilées ou
vectorisées. L'utilitaire est `core/compiled.py` ; sans numba, le même calcul tourne en Python ou en numpy.

## Mesures

PC de Léon, une seule machine, prédiction quotidienne ou autres programmes en cours : les rapports de vitesse sont fiables à un facteur
d'environ 1,5. Temps « après » hors premier appel. Écart : le plus grand écart relatif avec l'ancien code sur les mêmes entrées.

| Calcul | Entrée | Avant | Après | Écart |
|---|---|---|---|---|
| Tirage séquentiel (forêt « sequential ») | 1 000 observations | 11,4 s | 0,11 s | aucun |
| DCC, estimation | 750 séances, 8 séries | 1,19 s | 0,01 s | aucun ici, 1,4e-14 sur un autre essai |
| DCC, covariance du portefeuille | 750 séances, 8 séries | 2,4 s | 0,15 s | aucun ici |
| Granger glissant avec bootstrap | 1 000 séances | 3,8 s | 0,56 s | 2,0e-14 |
| Bandes de réponse du VAR | 1 000 séances, 4 séries, 200 tirages | 3,0 s | 1,05 s | 3e-18 (absolu) |
| Ruptures en ligne | 5 000 séances | 1,6 s | 0,22 s | 7,4e-15 |
| Ruptures de Bai-Perron | 5 000 séances | 219 ms | 32 ms | aucun |
| Sorties de risque du backtest | 5 000 séances, 20 instruments | 222 ms | 0,2 ms | aucun |
| Estimation GARCH (placements) | 300 points | 69 ms | 6,7 ms | aucun |
| Filtre à particules (variable) | 5 000 séances | 148 ms | 85 ms | aucun |
| Triple barrière | 5 000 séances | 53 ms | 2 ms | aucun |
| Bootstrap stationnaire | 1 000 tirages de 5 000 dates | 112 ms | 65 ms | aucun |
| Cointégration à seuils | 800 séances | 0,63 s | 0,34 s | aucun |
| GARCH en moyenne, une trajectoire | 5 000 séances | 2,5 ms | 0,2 ms | aucun |

Le tirage séquentiel et la triple barrière gagnent surtout par numpy : seules les lignes changées sont recalculées, et le tableau est bâti
d'un coup.

Le premier appel d'un processus coûte jusqu'à 3 s (chargement de numba et compilation). Le code compilé est ensuite gardé sur le disque.

## Laissé en Python

| Quoi | Pourquoi |
|---|---|
| Pages web, base, téléchargements, dates, textes | le temps est dans les attentes, SQLite ou pandas, pas dans une boucle de calcul |
| Entraînement des modèles | xgboost, lightgbm, scikit-learn et torch sont déjà du C++ |
| `analysis/`, `validation/` | 31 ms au plus par boucle ; y toucher invalide les résultats enregistrés |
| `market_state._mean_correlation` | environ 0,1 s une fois par entraînement, variable en option ; change les arrondis et les caches |
| ARFIMA (`_innovations`), dates tirées au hasard (`random_timing`) | essayés, gain nul, code d'origine remis |
| Kalman, RiskMetrics, volatilité EWMA, `average_uniqueness`, `select` | quelques millisecondes |
| Boucle principale du backtest (`run`), taille par bandit | dictionnaires, textes et petites résolutions de matrices : numba ne les accélère pas |
| `exploration/`, `text/`, `wealth/performance`, `fund/`, `hrp`, `phase9` | relus sans être chronométrés : appels à numpy ou scipy, une passe sur peu de points, ou objets Python |
| `econometrics/simulate.py` | ne sert qu'aux tests et aux cours |

## Contrôles

- Chaque boucle est comparée au calcul d'origine, recopié dans `tests/test_compiled_loops.py` et `tests/models/test_uniqueness.py`.
- Le filtre à particules remplace `spike.particle_filter_vol` à l'import, sans toucher au fichier d'origine (son empreinte invaliderait le
  cache des variables). Si l'original change, la version rapide s'efface et un test le signale.
- 24 processus de 40 tests, quatre à la fois, cache de numba vide au départ et partagé : aucun plantage.
- Entraînement de référence complet en walk-forward : même empreinte de résultats que `main` (`afcc230cf027`). Durée 412 s, non comparable
  aux 631 s et 581 s mesurés plus tôt : la charge du PC n'était pas la même.

## Limites

- Les constantes de module sont figées à la compilation : une valeur qui peut changer se passe en argument (`RECENT` des ruptures en ligne).
- Le gain d'un entraînement ordinaire est faible : seuls le HMM, le filtre à particules et, selon les options, le tirage séquentiel et la
  triple barrière y passent. Le reste accélère des pages d'analyse.
