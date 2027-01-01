# ADR 0056 — Variables, modèles et stratégies : aucun signal gardé, seulement les bancs de mesure

Date : 2026-12-27. Statut : proposée (PR à fusionner par Léon). Mesures : `docs/research/quant-3-variables-2026-12-26.md`,
`docs/research/quant-4-modeles-2026-12-26.md` et `docs/research/quant-8-strategies-2026-12-26.md`.

Seule mesure du lot 8 qui lit des champions, SX15 a été recalculée avec le filtre d'alignement de la PR 257 : un champion retiré, même conclusion.
Les AUC de direction des lots 3 et 4 se lisent avec prudence : le biais du vrai pipeline en l'absence de signal est en cours de mesure.

## Constat

- **Variables (FE).** 25 familles essayées, 25 sans avantage. La plus petite p corrigée (Holm) vaut 0,66. L'essai ne voit un gain qu'à partir
  d'environ 0,009 d'AUC : un effet plus petit reste possible, mais non démontré.
- **Modèles (ML).** 16 sans avantage, 9 écartés. Aucun ne bat la simple fréquence des hausses au Brier : 0,2456 pour elle, 0,2457 pour le meilleur modèle.
- **Biais.** Sur des données sans signal, le banc du lot 4 donne déjà une AUC de 0,506 à 5 jours et 0,512 à 20 jours, pour 0,516 et 0,520 en
  réel. Une AUC un peu au-dessus de 0,50 n'est donc pas une preuve.
- **Stratégies (SX).** 49 variantes, aucune avec un avantage démontré (plus grand t : 1,79).

## Décision

1. Aucune de ces variables n'entre dans les familles de variables, aucun de ces modèles dans `models/registry.py`, aucune de ces stratégies
   dans le laboratoire ni dans les fonds.
2. Gardés, sans aucun appel depuis l'application :
   - le banc de comparaison des modèles, `models/ml_bench.py` et `models/ml_entries.py` ;
   - dans `strategylab/`, les outils d'exécution et de contrôle : rotation partielle (SX22) et écart d'exécution (SX24) dans `execution.py` ;
     Fama-MacBeth et double tri (SX15), avant et après publication (SX18) et poids à risque égal dans `combine.py` ; validation croisée
     purgée (SX16), marchés synthétiques (SX17), CUSUM calibré (SX19), âge du signal (SX23) et meilleur de plusieurs essais (SX25) dans
     `control.py` ; `weight_path.py`.
3. Une AUC de direction se compare à celle du même banc sans signal, pas à 0,50.
4. Pour la direction à 5 et 20 jours, une variable du lot 3 ne se repropose qu'avec un élément nouveau. FE14 et FE24 peuvent être essayées sur
   d'autres cibles, en comptant deux essais.

## Rejeté

- Garder le code des idées sans avantage « au cas où » : il se relit aux commits `a4daa84f81` (lot 3), `dafea8c3` (lot 4) et `a1e7a71c` (lot 8).
- Brancher le double tri dans le rapport des champions sur la foi des plis : son léger ajout disparaît sur la période finale (holdout).

## Conséquences

- Rien ne change dans les entraînements, le laboratoire ni les fonds.
- La rotation partielle est le résultat le plus net du lot 8 (Sharpe +0,29, q = 0,006, rotation divisée par 4,7). Elle réduit les frais d'une
  stratégie, elle ne crée pas de signal.
- Le défaut de `fund/risk_parity.erc_weights` relevé par le lot 8 (pas de convergence avec des corrélations négatives) est corrigé par
  l'ADR 0054 : `strategylab.combine.equal_risk_weights` n'a plus à le remplacer.
