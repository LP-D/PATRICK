# ADR 0067 — Allocation et taux : juge commun, onze outils gardés, rien de branché

Date : 2026-12-26. Statut : proposée. Code : `placements/` (`oos_judge.py`, `composition_bands.py`, `turnover_penalty.py`, `rebalance_rules.py`,
`asset_location.py`, `withdrawal_rules.py`) et `wealth/` (`rates_curve.py`, `rates_bond.py`). Tests : `tests/placements/test_oos_judge.py`,
`test_composition_and_turnover.py`, `test_savings_rules.py`, `test_wealth_rates.py`.
Mesures : [rapport du lot 7](../research/quant-7-allocation-2026-12-26.md).

## Constat

Le lot 7 des 200 idées quant propose 25 méthodes d'allocation, d'épargne et de taux. Jugées sur trois univers publics fixés d'avance, frais et impôts
compris, aucune méthode d'optimisation ne bat l'équipondération de façon significative (DeMiguel et al., 2009, se confirme jusqu'en 2026).

## Décision

1. **Toute nouvelle méthode d'allocation passe par `oos_judge.judge`** avant d'être proposée : mêmes mois, frais, impôts, intervalle par blocs,
   correction de Holm, contre 1/N et HRP.
2. **Gardés, non branchés** : bandes de composition (AL6), juge (AL8), pénalité de rotation (AL10), règles de rééquilibrage (AL11), répartition d'un
   versement sans vente (AL12), placement entre enveloppes (AL13), retraits à garde-fous (AL18), courbe de Svensson (AL20), portage et roulement
   (AL23), sensibilités par point de courbe (AL24), défaut implicite (AL25).
3. **Retirés** : AL1, AL2, AL4, AL5, AL7, AL9, AL14, AL15, AL16, AL17 (sans avantage), AL3, AL21, AL22 (écartés). Leur code et les scripts de mesure
   restent au commit `b20ebbd3`.
4. **AL19 existait** (`projection.monthly_needed`).

## Reste à brancher, sur décision de Léon

| Outil | Où | Condition |
|---|---|---|
| `composition_bands` | résultat d'une allocation, à côté des poids | libellé « au moins cette incertitude » : les bandes sont trop étroites |
| `turnover_penalty` | option éteinte de l'objectif « volatilité minimale » | exige les poids détenus |
| `contribution_split` | versement mensuel du patrimoine | arithmétique, pas une consigne |
| `asset_location` | onglet enveloppes | hypothèses de rendement saisies par l'utilisateur |
| `withdraw(guard=True)` | phase de retrait, à côté du retrait fixe | montrer les baisses de retrait autant que l'épuisement |
| `rates_curve`, `key_rate_durations`, `carry_roll` | fiche d'une obligation | une source de courbe : BCE, zone euro AAA (l'OAT a un écart propre) |
| `default_table` | obligation d'entreprise | toujours plusieurs taux de recouvrement |

## Conséquences

- Aucun champion, signal, fonds ni page ne change. Aucune migration, aucune dépendance.
- Les taux d'imposition viennent d'`envelopes.py` : une loi de finances se met à jour à un seul endroit.
