# ADR 0036 — Le DM sur le Brier entre dans la famille Benjamini-Hochberg, le 0/1 en repli

Date : 2026-12-05 · Statut : acceptée (choix de Léon le 2026-12-05) · Code : `tracking/stats.py::fdr_across_targets` (`test`), `webapp/templates/run_detail.html`, `target.html`, `webapp/i18n/legacy.py` (`fdr_test_*`) · Tests : `tests/validation/test_fdr_family.py`

## Contexte

Depuis l'ADR 0010, le test de Diebold-Mariano sur le Brier de P(hausse) (contre le taux de hausse de l'entraînement, `dm_brier_result`)
est calculé sur le holdout de chaque run walk-forward, mais reste un diagnostic : la famille BH ne lit que le DM sur la perte 0/1, dont la
puissance est faible (KNOWN_ISSUES, « Faible puissance du DM »).

Mesure du 2026-12-04, p unilatérale « meilleur » à 5 % (protocole des mondes nuls, `tests/null_world_support.py`) :

| Test | Mondes nuls rejetés à tort | Mondes à signal reconnus |
|---|---|---|
| DM 0/1 | 0 / 20 | 1 / 6 |
| DM Brier | 0 / 20 | 3 / 6 |
| DM log-loss | 0 / 20 | 2 / 6 |

Monte Carlo isolé du pipeline (1 500 tirages par cas, 240 lignes, h = 5) : taille du Brier 4,6 % (0/1 : 2,7 %), puissance 81 % contre
62 % au signal du monde test, égale aux signaux faibles. Scripts : `/mnt/project-files/holdout-dm/` (hors dépôt).

## Décision

- Pour `kind="class_specific"` (le résultat principal), la p-value d'un run est celle du DM Brier, unilatérale, quand le run en a une ;
  sinon celle du DM 0/1 (`dm_result`, règles d'avant inchangées : direction d'abord, 4 classes faute de mieux). Un run n'a jamais
  qu'une p-value ; le minimum de Sidak porte sur tous les runs de la cible, chacun avec son test.
- Chaque cible renvoie `test_used` (le test du run au plus petit p) et `baseline` ; la famille renvoie `test` et `n_by_test`. Les pages
  d'un run et d'une cible l'affichent à côté du rang BH.
- `test="zero_one"` redonne l'ancienne famille. `kind="common"` (comparaison entre classes d'actifs) reste sur le 0/1.
- La log-loss reste un diagnostic : moins puissante que le Brier ici, et une p-value de plus par run serait un choix a posteriori.

## Conséquences

- La baseline du Brier est un taux de base constant, plus faible que la meilleure baseline 0/1 de la classe d'actif : « bat le taux de
  hausse » est une affirmation plus faible que « bat la persistance ». C'est pourquoi le test retenu est affiché.
- Les cibles déclarées significatives peuvent changer (sélection du fonds, `fund/selection.py`, page d'accueil, rapports). Les runs
  d'avant le 29/10/2026 n'ont pas de Brier : ils restent jugés au 0/1.
- 6 mondes à signal sont un petit échantillon pour la puissance ; la taille, elle, est confirmée sur 20 mondes et par le Monte Carlo.
