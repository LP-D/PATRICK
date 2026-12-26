# ADR 0068 — Lot 8 des idées quant : une règle d'exécution et des outils de contrôle, aucune stratégie

Date : 2026-12-26. Statut : proposée (Léon décide). Code : `strategylab/weight_path.py`, `combine.py`, `control.py`, `execution.py`.
Tests : `tests/analysis/test_strategylab_quant8.py`. Chiffres : [rapport](../research/quant-8-strategies-2026-12-26.md).

## Constat

25 idées (SX1 à SX25), 49 variantes simulées de 2005 à 2026, frais compris, exécution à la séance suivante, protocole commité avant les mesures.
Aucune stratégie ne bat son panier équipondéré de façon démontrée (t de l'alpha au plus 1,79). SX8 existait déjà.

## Décision

1. **Aucune stratégie n'entre dans le laboratoire ni dans les fonds.** Leur code est retiré ; il reste au commit a1e7a71c.
2. **Gardé** :
   - SX22, rotation partielle vers la cible (`execution.partial_trading`) : Sharpe +0,29 et rotation divisée par 4,7 sur une tendance quotidienne ;
   - SX15, le modèle face aux facteurs connus (`combine.fama_macbeth`, `double_sort`) ;
   - SX16, réglages jugés sur des trajectoires hors échantillon (`control.purged_combinatorial`) ;
   - SX17, marchés synthétiques (`control.synthetic_distribution`) ; SX18, avant et après publication (`combine.decay_after`) ;
   - SX19, règle d'arrêt (`control.calibrate_cusum`) ; SX23, demi-vie (`control.information_by_age`) ; SX24, écart d'exécution (`execution.shortfall`) ;
   - SX25, correction des essais multiples (`control.best_of_many`) ;
   - `weight_path.simulate` (poids continus) et `combine.equal_risk_weights` (parité de risque qui converge toujours).
3. **Rien n'est branché** : aucun fichier de code existant ne change.

## À brancher, si Léon le décide

- **Remplacer `fund/risk_parity.erc_weights` par `combine.equal_risk_weights`.** L'actuel ne converge pas avec des corrélations négatives (49 mois sur 239
  dans SX13) et le pilote des fonds l'appelle. À faire avec le lot B, qui possède ce fichier ; l'effet sur les fonds réels n'a pas été mesuré.
- Épreuves SX16, SX17 et SX25 dans `strategylab/service.py`, à côté des dix existantes.
- SX19 et SX24 dans le suivi des fonds réels.
- SX15 dans le rapport des champions, à refaire quand le holdout sera plus long.
- Aucune inscription dans `templates.py` (les modèles) ni dans `library.py` (les stratégies enregistrées) : aucune stratégie n'est gardée.
