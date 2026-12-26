# ADR 0061 — Inférence : ce que le lot quant 1 garde

Date : 2026-12-26. Statut : proposée (branchements à décider par Léon). Code : `validation/small_sample.py`, `validation/multiplicity.py`.
Tests : `tests/validation/test_quant1_inference.py`. Chiffres : [rapport](../research/quant-1-inference-2026-12-26.md).

## Constat

- Sous 15 blocs indépendants (n / h), le Diebold-Mariano et le DeLong du duel ne rendent aucun verdict : tout h30 et une partie de h20.
- Le bootstrap par blocs de `max(h, 5)` lignes, utilisé par le SPA, rejette trop dès h = 5 (12 % au lieu de 5).
- Un résultat réel relu 12 fois sans correction donne 14 à 17 % de fausses alertes.

## Décision

1. **Garder neuf idées, branchées nulle part** : `fixed_b_dm` et `fixed_b_auc_gap` (VS6), `equivalence_test` (VS16), `effective_sample_size` (VS23),
   `romano_wolf` (VS2), `sharpe_haircut` (VS8), `weighted_bh` (VS11), `obrien_fleming_bounds` (VS17), `panel_auc` (VS18), `control_labels` (VS25).
2. **Ne pas recoder** VS1 (`model_set.evaluate`) ni VS5 (`encompassing_test`).
3. **Retirer le code** des quatorze autres : dix sans avantage, quatre écartées. Il reste lisible au commit `8e4f3a73`.
4. **Aucune règle ne change** : duel, BH et champion restent ceux des ADR 0023, 0036, 0042 et 0046.

## Reste à brancher, au choix de Léon

| Proposition | Effet mesuré | Avis |
|---|---|---|
| Famille BH : fixed-b à partir de h = 10, DM actuel en dessous | mesuré avec fixed-b partout : 364 champions de plus testables, 7 cibles avant et après | pour ; le mélange des deux reste à mesurer |
| SPA de la page « ensemble de confiance » : le remplacer par `romano_wolf`, contre le taux de hausse | 39 → 36 couples ; 11 des 39 s'expliquaient par le taux de hausse | pour |
| Suivi du réel : seuils d'O'Brien et Fleming à calendrier fixé d'avance, à côté de l'e-valeur | puissance 32 → 67 % à h1, fausses alertes 4 % | pour, en affichage |
| BH pondéré par l'AUC des plis | 11 → 15 couples ; perd 16 points de puissance si l'a priori est faux | à revoir après de nouveaux holdouts |
| Duel : fixed-b au lieu de DeLong × h | 14 → 48 victoires sur 770, dont 38 attendues par hasard | contre, en l'état |

## Conséquences

- « Pas de différence prouvée » et « équivalents » ne se confondent plus : 716 duels sur 770 sont indécis à ±0,05 d'AUC.
- Des modèles apportent de l'information sans battre le Brier de référence (78 couples contre 11). La recalibration, lot 2, est la piste à essayer.
- Deux lignes d'index ajoutées à des fichiers existants : `docs/adr/README.md` et `docs/index.md`. `pyrightconfig.json` n'est pas modifié :
  les deux modules passent pyright et peuvent y être ajoutés.
