# ADR 0062 — Recalibrer P(hausse) après coup : ce que le lot quant 2 garde

Date : 2026-12-26. Statut : proposée (Léon décide des branchements). Mesures :
[rapport du lot 2](../research/quant-2-probabilites-2026-12-26.md). Code gardé : `patrick/models/calib_binary.py`, `calib_grouped.py`,
`patrick/validation/score_corp.py`, `score_pit.py`, `score_weighted.py`, `conformal_online.py`, `conformal_cqr.py`.

## Contexte

Vingt-cinq idées de calibration, de combinaison, de score et de conforme ont été comparées aux P(hausse) déjà stockées : ajustées sur les
plis de test, jugées au holdout, sur 350 modèles tirés au hasard. Les P(hausse) stockées ont un Brier pire que la fréquence de base à 1, 5 et
20 jours, y compris celles des runs calibrés par isotone.

## Décision

1. **Rien n'est branché** : calibrateur par défaut, champions, signaux et fonds inchangés.
2. **Gardés comme outils**, sans appelant :
   - Platt après coup (`PlattMap`) et sa version groupée par classe d'actifs (`GroupedPlatt`, PC7) ;
   - décomposition CORP (PC1, PC2), tests de densité (PC22), CRPS des queues (PC23), courbe risque-couverture (PC25) ;
   - conforme en ligne avec délai, adaptatif (PC19) et PID (PC21), et CQR (PC20).
3. **Code retiré** : PC3 à PC6, PC8 à PC18 et PC24, sans avantage ou nuisibles. Il reste lisible au commit `592d1bb1`.
4. **À ne pas reproposer sans fait nouveau** : poids de combinaison ajustés ou en ligne, mélange logarithmique, correction de Saerens,
   calibration glissante ou par régime.

## Reste à brancher, si Léon le décide

| Quoi | Où | Condition |
|---|---|---|
| Platt après coup sur la P(hausse) affichée et lue par les fonds | `live/predict.py`, sur option éteinte | Refaire d'abord la mesure sur des runs calibrés par température, le défaut actuel : un seul figurait dans l'échantillon |
| Décomposition CORP à côté de l'ECE | page d'un run | Aucune |
| PID à la place de l'adaptatif | `tracking/history.py` | Aucune ; la justesse ne change pas, seule la couverture annoncée devient exacte |
| CQR | `models/value.py`, mode « quantile » | Seulement si ce mode est utilisé : la bande constante reste meilleure à 5 et 20 jours |

## Conséquences

- Recalibrer rapproche P(hausse) de la fréquence de base : les seuils des fonds, réglés sur des probabilités trop sûres, laisseraient passer
  bien moins de signaux. Un branchement impose de les revoir.
- À vérifier à part : les champions à 1 jour de DGS2, DGS10, DGS30 et EURUSD=X, paires dont certains modèles ont une AUC de 0,80 à 0,998.
