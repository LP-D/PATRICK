# AUC de 0,90 à 1,00 à 1 jour sur DGS2, DGS10, DGS30 et EURUSD=X : causes et état des champions (2026-12-27)

Suite de `fuite-f1-parfait-2026-10-09.md`. Base et tables brutes lues sans rien modifier, aucun réentraînement.

## Réponse

| Runs | Cause |
|---|---|
| DGS* du 13 au 24/10 (42566, 92550, 95696, 42607, 42679, 95873, 92603, 92640) | `T10Y3M` d'abord, puis `T10Y2Y`, `T10YIE`, `T5YIE` : séries FRED placées un jour plus tôt que la cible |
| DGS10 295655 et DGS2 295661 | la même, plus `^TNX`, `^FVX`, IEF, TLT, LQD du jour, présents dans la table mais absents de l'univers, donc jamais retardés |
| EURUSD=X 11072 | `DX-Y.NYB` du jour, run sans garde d'alignement (version 0) |
| EURUSD=X 295612 | S&P 500, or, argent et cuivre du jour : règle des séances 1 |

| Champion à 1 jour | AUC holdout / moyenne des plis | État |
|---|---|---|
| DGS2, 92603 (21/10) | 0,804 / 0,552 | **touché** |
| DGS30, 92640 (21/10) | 0,892 / 0,648 | **touché** |
| DGS10, 40510 (13/10) | 0,546 / 0,522 | entrées exposées à la fuite, score non gonflé ; à ne pas utiliser |
| EURUSD=X, 1255121 (21/11) | 0,550 / 0,508 | **sain** pour cette fuite (règle 2, alignement 2) |

## Preuve 1 : `T10Y3M` est publié le soir même, `DGS10` le lendemain

En mode `alfred`, chaque valeur entre dans la table à sa première date de publication. Part des observations publiées le jour même (cache
ALFRED) :

| Série | 2014 à 2018 | juin 2019 | depuis juillet 2019 |
|---|---|---|---|
| T10Y3M, T10Y2Y, T10YIE | 0 % | bascule (30 % pour T10Y3M) | 98 à 100 % par an |
| DGS2, DGS10, DGS30 | 0 à 1 % | 0 % | 0 % |

À la ligne J, la table contient donc l'écart 10 ans - 3 mois de J et le taux à 10 ans de J-1. Le label de la ligne J est le mouvement du taux
en J, que l'écart contient déjà. La variation de `T10Y3M` du jour, sans aucun modèle, donne sur le holdout une AUC de 0,94 (DGS10), 0,95 (DGS30)
et 0,85 (DGS2).

`data/alignment.py::decide` ne pouvait pas le voir : pour une cible FRED, il ne retarde et n'audite que les séries cotées
(`audited = market + (fred_columns(...) if target_source == "yfinance" else [])`).

## Preuve 2 : pourquoi le holdout dépasse autant les plis

Corrélation de rang entre la variation de `T10Y3M` et le label de DGS10, par année :

| 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|
| -0,09 | -0,14 | -0,15 | 0,47 | 0,86 | 0,95 | 0,76 | 0,82 | 0,92 | 0,88 | 0,88 |

Les premiers plis n'ont pas la fuite, le holdout l'a en entier. AUC du champion DGS30 : 0,45 à 0,55 de 2016 à 2018, 0,86 en 2020, 0,94 en 2021,
0,91 en 2026.

Le creux de 2022 à 2024 (AUC de 0,13 à 0,16 en 2024 pour 92550 et 42566) coïncide avec un écart négatif (100 % des jours de 2023, 95 % de 2024) :
`T10Y3M_Spread_ret_1d` est une variation en pourcentage, dont le signe s'inverse quand l'écart est négatif. Explication cohérente avec les
chiffres, non testée séparément.

## Preuve 3 : les autres runs

AUC sur le holdout de la seule variation du jour, sans modèle (0,5 = rien ; près de 0 = le label à l'envers) :

- table de 295655 (DGS10) : `^TNX` 0,98, IEF 0,01, `^FVX` 0,97. 38 colonnes de cette table manquent à l'univers du run, et
  `decide` ne lit que l'univers ;
- table de 11072 (EURUSD=X) : `DX-Y.NYB` 0,09 ;
- table de 295612 (EURUSD=X), `DX-Y.NYB` déjà retardé : S&P 500 0,67, or 0,66, argent 0,64, cuivre 0,63. Une barre Yahoo de change datée J
  porte le cours du début de J : le label de J est la journée J, que ces clôtures contiennent (ADR 0007).

## Preuve 4 : les champions

- DGS30 (92640) : corrélation de rang de 0,75 entre sa probabilité de hausse et la variation de `T10Y3M` sur le holdout.
- DGS2 (92603) : corrélation de 0,55. Les 25 jours où `T10Y3M` ne bouge pas, son AUC tombe à 0,44 (échantillon petit).
- DGS10 (40510) : corrélation de 0,09. Il n'a retenu que la volatilité de `T10Y3M` (`T10Y3M_Spread_particle_vol`), pas sa variation ; son AUC
  par an reste entre 0,49 et 0,57.
- EURUSD=X (1255121) : l'audit actuel, étendu à toutes les colonnes de sa table, n'en signale aucune ; AUC par an entre 0,43 et 0,56.
  Limite : cet audit ne lit que les clôtures. Le décalage des plus hauts et plus bas des changes (`EURUSD=X_pk_*`, `gk_*`, retenus par ce
  champion) est un autre sujet, étudié à part.

Aucun seuil n'a arrêté les deux champions touchés : F1 de 0,69 et 0,79 (seuil 0,80), AUC à 4 classes sous 0,85. DGS30 dépasse le seuil de 0,85
sur l'AUC de direction, ajoutée au contrôle plus tard (ADR 0013).

## Ce qui est déjà en place

- Les cibles FRED sont retirées depuis le 31/10 (`f2358e7b`) pour cette raison. `suspicion.alignment_reason` marque tous leurs runs, ces trois
  champions compris, ainsi que les changes sous la règle 1. Aucune règle de fonds ne cite ces trois champions.
- Les 208 champions de change sont tous sous la règle 2 et l'alignement 2.
- Colonnes hors univers : 10 tables sur 2 986 lues, la dernière du 02/11. Depuis le 23/12, `data/requested_series.py`
  empêche de resservir la table d'un autre univers ; pourquoi ces dix tables en avaient n'a pas été établi.

Il reste 219 titres de champion sur des cibles FRED, dont 34 à 1 jour.

## Correction

1. **Audit** (`alignment.decide`), **appliqué** : auditer aussi les colonnes FRED d'une cible FRED, et toute colonne de la table absente de l'univers.
   Vérifié sur quatre tables : l'audit actuel appliqué à toutes les colonnes signale `T10Y3M` (0,40 à 0,57), `T10Y2Y`, `T10YIE`, `T5YIE`. Un
   jour de retard de plus ne laisse aucune colonne au-dessus du seuil pour les trois champions. Pour 295655, six séries de taux restent à
   0,14-0,21 et demandent le second retard que `decide` sait déjà donner. `ALIGNMENT_VERSION` reste à 2 : ce numéro entre dans
   l'empreinte de config, et la décision ne change pas pour une cible cotée dont la table ne contient que son univers.
   L'audit seul ne suffisait pas : `T10Y2Y` contre DGS2 passe sous le seuil, parce que la fuite ne commence qu'en 2019. `decide` retarde
   donc aussi toute série FRED quotidienne de son avance de publication sur la cible FRED, sans regarder les corrélations.
2. **Titres**, à décider : retirer les 219 titres de champion à cible FRED, sans supprimer les runs. Décision de Léon.
3. **Mesures**, à faire : dans les études, écarter les runs par `suspicion.alignment_reason` plutôt que par un seuil d'AUC. Un seuil de 0,75 sur les plis
   laisse passer 92640 (0,65) et 92603 (0,55). EURUSD=X redevient utilisable avec ses seuls runs sous la règle 2.
