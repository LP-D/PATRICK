# Options des fonds : exposition en stress, zone sans ordre, parité signée

Mesure du 26/12/2026 (idées QT7, QT8, QT9 ; [ADR 0054](../adr/0054-options-des-fonds-et-regime-europeen.md)). Script :
`patrick/scripts/fund_options_bench.py`, base ouverte en lecture seule. Les trois options sont éteintes par défaut.

## Ce qu'il faut retenir

| Option | Résultat | Conseil |
|---|---|---|
| QT7 : exposition réduite en tension ou extrême | Fonds PEA : Sharpe plus bas (-0,96 à ×0,5, intervalle sous zéro) et repli plus profond. Fonds quant : 1 écart concluant sur 16 (indices, ×0,25) | laisser éteinte |
| QT8 : zone sans ordre | Fonds quant, à un aller-retour : 26 à 69 % d'ordres en moins, repli réduit partout, Sharpe meilleur dans les 8 fonds, écart concluant dans 5. PEA : 71 % d'ordres en moins, repli un peu réduit, pas de gain de Sharpe démontré | la seule à essayer, sur un fonds de test |
| QT9 : parité de risque avec le sens des positions | Moins bonne que la parité ordinaire dans 6 fonds sur 8, écart concluant dans 5, jamais meilleure de façon concluante | laisser éteinte |

**QT8 ne rend aucun fonds gagnant.** Tous restent négatifs après frais : la zone fait surtout perdre moins, en négociant moins. Avec deux
allers-retours, l'exposition moyenne tombe entre 6 et 40 % : le fonds ne fait presque plus rien.

## Protocole

- Signaux du holdout des champions (1 270 modèles, 454 cibles), rejoués avec le code des fonds : `systematic.decide_directional`,
  `autopilot._weights`, `regime.daily`, `combo.round_trip_cost`.
- Un signal du jour t s'exécute à la clôture de la première séance suivante. Volatilité, covariance et régime ne lisent que le passé.
- Fonds quant : 10 M€, un jour, achat et vente, tous les champions de la classe, du 01/09/2025 au 08/10/2026. Frais au tarif médian.
- Fonds PEA : 5 000 €, 1 € par ordre, titres entiers, 25 modèles classés sur le holdout d'avant le 02/02/2026 et rejoués à partir de là.
- Séances en tension ou extrême : 36 % en Europe, 21 % avec le VIX et le S&P 500.
- Intervalle à 95 % de l'écart de Sharpe : 1 000 tirages par blocs de 10 séances, mêmes dates pour les deux bras.

## Limites

- Les champions ont été promus en partie sur ce holdout : les niveaux sont flattés, seuls les écarts entre bras se lisent.
- Environ 60 comparaisons, sans correction : un écart concluant isolé ne prouve rien. Ceux de QT8 et de QT9 vont dans le même sens d'un fonds
  à l'autre, mais ces fonds partagent la même période.
- Treize mois seulement (huit pour le PEA), sans krach long. Ni change ni dividendes. Rendement local de chaque titre.
- Le seuil de QT8 lit P(hausse), ou la confiance de la classe prédite quand P(hausse) n'est pas enregistrée.

## Défaut trouvé en mesurant : le solveur de la parité de risque

`risk_parity.erc_weights` (A30) ne convergeait pas quand des actifs sont corrélés négativement. Sur les 28 indices, 100 % du poids allait à
`^VIX` ; sur les 70 actions françaises, 26 % à un seul titre. Le rejeu donnait un repli de 40 % sur les indices. Le solveur est remplacé
(Newton amorti) et chaque cible porte maintenant la même part de risque. Aucun fonds de la base n'utilise la parité de risque : aucun résultat de
fonds ne change. `patrick simulate-portfolio --allocation erc` utilise le même solveur : ses poids changent quand des cibles sont corrélées négativement. Avec le solveur corrigé, la parité ordinaire fait mieux que la volatilité inverse, de façon concluante, sur 4 fonds sur 9 (PEA, indices,
devises, futures).

## OP8 : écartée par la mesure

L'idée disait que les modèles sans holdout sont relus à chaque passe. Sur la base du 26/12/2026, les 3 717 champions qui arrivent au classement
ont tous un holdout : la deuxième passe prend 0,01 s. Un modèle sans holdout n'a pas d'AUC de holdout : au niveau `auc`, il est écarté avant cette lecture.
Les 2 minutes sont la première lecture du processus : 122 s un essai à la fois ; le balayage complet, que le code choisit au-delà de 2 000 essais
(`signal_score.FULL_SCAN_FROM`), n'était pas fini après 150 s. Les deux chiffres viennent d'une machine chargée, disque froid pour le premier
passage. La piste utile est de garder les profils sur disque ou de relever ce seuil, pas de mémoriser les absents.

## Tableaux

« Frais » : total rapporté au capital. « Exposition moyenne » : montant tenu rapporté au capital.

### PEA (achat seul, 5 000 €, 1 € par ordre) : 25 modèles, depuis le 02/02/2026

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -6,0% | -1,35 | référence | -7,7% | 8,08% | 404 | 37% |
| QT7 exposition x0,5 | -7,1% | -2,31 | -0,96 [-1,69 ; -0,08] | -8,8% | 7,00% | 350 | 25% |
| QT7 exposition x0,25 | -7,6% | -2,74 | -1,38 [-2,44 ; -0,16] | -9,4% | 6,36% | 318 | 22% |
| QT8 zone 0,5 aller-retour | -5,3% | -1,37 | -0,02 [-0,65 ; +0,63] | -7,0% | 4,12% | 206 | 32% |
| QT8 zone 1 aller-retour | -5,7% | -1,73 | -0,38 [-1,47 ; +0,68] | -6,2% | 2,32% | 116 | 26% |
| QT8 zone 2 allers-retours | -4,0% | -1,47 | -0,11 [-1,06 ; +0,94] | -5,5% | 1,08% | 54 | 21% |
| parité de risque (A30) | -2,8% | -0,65 | +0,71 [+0,11 ; +1,37] | -5,0% | 8,04% | 402 | 36% |

### Actions France (achat et vente, 1 j) : 70 modèles, depuis le 01/09/2025

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -16,5% | -4,26 | référence | -17,8% | 18,19% | 18856 | 74% |
| QT7 exposition x0,5 | -15,1% | -4,28 | -0,01 [-0,55 ; +0,55] | -16,3% | 16,30% | 18856 | 66% |
| QT7 exposition x0,25 | -14,3% | -4,17 | +0,09 [-0,70 ; +0,95] | -15,6% | 15,36% | 18856 | 62% |
| QT8 zone 0,5 aller-retour | -13,1% | -3,84 | +0,42 [-0,28 ; +1,09] | -14,7% | 14,09% | 14872 | 58% |
| QT8 zone 1 aller-retour | -10,6% | -3,64 | +0,63 [-0,47 ; +1,66] | -11,4% | 10,13% | 11026 | 42% |
| QT8 zone 2 allers-retours | -5,0% | -2,31 | +1,95 [+0,23 ; +3,50] | -5,6% | 4,75% | 5578 | 20% |
| parité de risque (A30) | -16,7% | -4,12 | +0,14 [-0,70 ; +0,95] | -18,5% | 18,26% | 18856 | 75% |
| QT9 parité signée | -16,0% | -4,50 | -0,38 [-1,66 ; +0,72] contre A30 | -17,9% | 18,26% | 18856 | 75% |

### Actions Asie (achat et vente, 1 j) : 21 modèles, depuis le 01/09/2025

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -17,3% | -2,27 | référence | -17,7% | 19,09% | 5892 | 83% |
| QT7 exposition x0,5 | -16,6% | -2,41 | -0,14 [-0,75 ; +0,35] | -16,8% | 17,08% | 5892 | 75% |
| QT7 exposition x0,25 | -16,2% | -2,42 | -0,15 [-1,13 ; +0,59] | -16,4% | 16,08% | 5892 | 70% |
| QT8 zone 0,5 aller-retour | -13,7% | -1,97 | +0,30 [-0,40 ; +1,04] | -15,1% | 14,70% | 4768 | 65% |
| QT8 zone 1 aller-retour | -11,9% | -1,95 | +0,32 [-0,52 ; +1,19] | -12,9% | 10,56% | 3714 | 47% |
| QT8 zone 2 allers-retours | -7,7% | -1,76 | +0,50 [-0,89 ; +1,91] | -7,7% | 5,58% | 2216 | 25% |
| parité de risque (A30) | -18,4% | -2,30 | -0,03 [-0,45 ; +0,30] | -18,8% | 18,94% | 5892 | 83% |
| QT9 parité signée | -14,7% | -1,87 | +0,44 [-0,28 ; +1,24] contre A30 | -15,1% | 19,04% | 5892 | 83% |

### Indices (achat et vente, 1 j) : 28 modèles, depuis le 01/09/2025

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -10,6% | -3,41 | référence | -10,7% | 6,62% | 7772 | 79% |
| QT7 exposition x0,5 | -8,1% | -2,96 | +0,44 [-0,02 ; +0,90] | -8,2% | 5,92% | 7772 | 71% |
| QT7 exposition x0,25 | -6,9% | -2,60 | +0,81 [+0,09 ; +1,60] | -7,0% | 5,57% | 7772 | 67% |
| QT8 zone 0,5 aller-retour | -8,6% | -2,85 | +0,56 [-0,13 ; +1,25] | -8,7% | 5,68% | 6756 | 69% |
| QT8 zone 1 aller-retour | -5,0% | -1,71 | +1,70 [+0,71 ; +2,81] | -5,1% | 4,73% | 5734 | 59% |
| QT8 zone 2 allers-retours | -0,5% | -0,17 | +3,23 [+1,65 ; +4,80] | -1,6% | 3,11% | 4014 | 40% |
| parité de risque (A30) | +0,7% | 0,13 | +3,54 [+2,07 ; +4,92] | -5,1% | 6,57% | 7772 | 79% |
| QT9 parité signée | -11,7% | -4,29 | -4,42 [-6,41 ; -2,58] contre A30 | -12,0% | 6,60% | 7772 | 79% |

### Devises (achat et vente, 1 j) : 20 modèles, depuis le 01/09/2025

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -6,3% | -3,66 | référence | -6,5% | 6,71% | 3902 | 81% |
| QT7 exposition x0,5 | -5,9% | -3,70 | -0,05 [-0,46 ; +0,24] | -6,1% | 6,00% | 3902 | 73% |
| QT7 exposition x0,25 | -5,7% | -3,66 | -0,00 [-0,58 ; +0,47] | -5,9% | 5,64% | 3902 | 69% |
| QT8 zone 0,5 aller-retour | -1,8% | -1,58 | +2,08 [+1,02 ; +3,31] | -2,4% | 2,51% | 1964 | 37% |
| QT8 zone 1 aller-retour | -0,7% | -0,71 | +2,95 [+1,73 ; +4,36] | -1,3% | 1,41% | 1210 | 23% |
| QT8 zone 2 allers-retours | -0,6% | -0,98 | +2,67 [+1,43 ; +4,15] | -0,9% | 0,49% | 482 | 9% |
| parité de risque (A30) | -4,7% | -2,58 | +1,07 [+0,32 ; +1,95] | -5,0% | 6,74% | 3902 | 82% |
| QT9 parité signée | -6,0% | -4,29 | -1,70 [-2,97 ; -0,44] contre A30 | -6,2% | 6,75% | 3902 | 82% |

### Actions US (achat et vente, 1 j) : 147 modèles, depuis le 01/09/2025

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -17,5% | -5,93 | référence | -17,7% | 17,76% | 38350 | 75% |
| QT7 exposition x0,5 | -15,5% | -5,70 | +0,23 [-0,13 ; +0,59] | -15,6% | 15,93% | 38350 | 67% |
| QT7 exposition x0,25 | -14,5% | -5,44 | +0,49 [-0,05 ; +1,13] | -14,6% | 15,02% | 38350 | 63% |
| QT8 zone 0,5 aller-retour | -12,5% | -4,85 | +1,08 [+0,17 ; +1,90] | -12,6% | 12,01% | 26686 | 52% |
| QT8 zone 1 aller-retour | -8,1% | -3,83 | +2,10 [+0,81 ; +3,38] | -8,2% | 7,69% | 17716 | 33% |
| QT8 zone 2 allers-retours | -2,2% | -1,72 | +4,21 [+2,27 ; +6,11] | -3,0% | 3,47% | 8598 | 15% |
| parité de risque (A30) | -17,2% | -5,32 | +0,61 [-0,19 ; +1,45] | -17,2% | 17,81% | 38350 | 75% |
| QT9 parité signée | -19,4% | -7,95 | -2,62 [-4,42 ; -1,20] contre A30 | -19,4% | 17,88% | 38350 | 75% |

### Actions Europe (achat et vente, 1 j) : 72 modèles, depuis le 01/09/2025

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -18,8% | -5,34 | référence | -18,8% | 18,63% | 19688 | 77% |
| QT7 exposition x0,5 | -15,9% | -5,21 | +0,12 [-0,52 ; +0,69] | -15,9% | 16,67% | 19688 | 68% |
| QT7 exposition x0,25 | -14,4% | -4,93 | +0,41 [-0,54 ; +1,38] | -14,4% | 15,69% | 19688 | 64% |
| QT8 zone 0,5 aller-retour | -12,8% | -3,78 | +1,55 [+0,79 ; +2,40] | -12,8% | 14,03% | 15108 | 59% |
| QT8 zone 1 aller-retour | -9,3% | -3,22 | +2,12 [+1,09 ; +3,31] | -9,3% | 9,87% | 10880 | 42% |
| QT8 zone 2 allers-retours | -4,7% | -2,59 | +2,75 [+0,92 ; +4,98] | -4,9% | 4,40% | 5134 | 19% |
| parité de risque (A30) | -17,8% | -4,41 | +0,92 [-0,02 ; +1,96] | -17,8% | 18,53% | 19688 | 77% |
| QT9 parité signée | -19,7% | -7,24 | -2,82 [-4,27 ; -1,48] contre A30 | -19,7% | 18,72% | 19688 | 77% |

### ETF (achat et vente, 1 j) : 51 modèles, depuis le 01/09/2025

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -11,4% | -4,04 | référence | -11,4% | 15,58% | 12640 | 65% |
| QT7 exposition x0,5 | -9,8% | -4,19 | -0,16 [-0,69 ; +0,30] | -9,8% | 13,97% | 12640 | 58% |
| QT7 exposition x0,25 | -9,0% | -4,09 | -0,06 [-0,82 ; +0,56] | -9,1% | 13,17% | 12640 | 55% |
| QT8 zone 0,5 aller-retour | -7,7% | -3,80 | +0,24 [-0,67 ; +1,24] | -7,7% | 8,64% | 7994 | 35% |
| QT8 zone 1 aller-retour | -3,4% | -2,24 | +1,80 [+0,63 ; +2,96] | -3,4% | 4,67% | 4928 | 20% |
| QT8 zone 2 allers-retours | -2,1% | -2,39 | +1,64 [-0,26 ; +3,28] | -2,1% | 1,32% | 1876 | 6% |
| parité de risque (A30) | -10,8% | -3,48 | +0,56 [-0,46 ; +1,60] | -10,8% | 14,69% | 12640 | 58% |
| QT9 parité signée | -13,4% | -5,63 | -2,15 [-3,61 ; -0,51] contre A30 | -13,6% | 16,53% | 12640 | 69% |

### Future (achat et vente, 1 j) : 28 modèles, depuis le 01/09/2025

| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |
|---|---|---|---|---|---|---|---|
| référence | -17,9% | -3,68 | référence | -20,1% | 11,26% | 6210 | 67% |
| QT7 exposition x0,5 | -15,9% | -3,60 | +0,07 [-0,28 ; +0,39] | -18,0% | 10,12% | 6210 | 61% |
| QT7 exposition x0,25 | -14,9% | -3,48 | +0,20 [-0,31 ; +0,72] | -16,9% | 9,55% | 6210 | 58% |
| QT8 zone 0,5 aller-retour | -13,5% | -3,02 | +0,66 [-0,15 ; +1,40] | -15,6% | 8,34% | 5126 | 52% |
| QT8 zone 1 aller-retour | -9,6% | -2,42 | +1,26 [-0,02 ; +2,41] | -11,3% | 6,29% | 4196 | 41% |
| QT8 zone 2 allers-retours | -4,0% | -1,31 | +2,36 [+0,83 ; +3,81] | -5,8% | 3,76% | 2784 | 25% |
| parité de risque (A30) | -16,9% | -2,88 | +0,80 [+0,35 ; +1,30] | -20,0% | 11,62% | 6210 | 71% |
| QT9 parité signée | -13,9% | -2,39 | +0,49 [-0,55 ; +1,47] contre A30 | -16,2% | 12,51% | 6210 | 76% |
