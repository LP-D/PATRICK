# L'AUC de direction dépasse-t-elle 0,5 sans aucun signal ?

Mesuré le 27/12/2026 sur le vrai pipeline. Script : `patrick/scripts/mesure_auc_sans_signal.py`.

**État : provisoire, 12 mondes placebo sur les 25 prévus.** Le biais en validation croisée est visible ; celui du holdout ne l'est pas encore.

## Résultat

1. **En validation croisée, oui, au-delà d'un jour.** Biais estimé : nul à 1 séance, +0,006 à 5, +0,017 à 20, +0,014 à 30.
2. **Sur le holdout, on ne sait pas encore.** L'erreur-type (0,008 à 0,015 au-delà d'un jour) est du même ordre que le biais cherché.
3. **Le bruit d'un seul holdout est bien plus grand que le biais.** D'un monde à l'autre, l'AUC moyenne des modèles varie de 0,04 à 0,06
   (écart-type) au-delà d'un jour. Le gagnant de la validation croisée, sans aucun signal, dépasse 0,5 sur le holdout dans 50 à 75 % des mondes.
4. **Le biais ne s'annule pas toujours entre champion et challenger** : en simulation, une règle de retour à la moyenne bat une règle de
   tendance dans 69 à 74 % des cas, sans signal. Sur le pipeline, 12 mondes ne suffisent pas pour le voir.
5. **Proposition : ne pas relever les seuils**, mais juger le niveau d'un modèle sur une mesure sans biais. Voir « À décider par Léon ».

## Méthode

- **Placebo.** Le signe de tous les rendements d'une date est tiré à pile ou face, le même pour tous les cours. Volatilité et corrélations
  restent ; la direction n'est plus prévisible. Taux et volatilités implicites restent réels.
- **Pipeline.** Vraies variables, vrais plis, vrai holdout, tirés de runs existants (base lue en `mode=ro`). Modèles : XGBoost, LightGBM et
  logistique, à 5 et 9 variables. Holdout de 15, 15, 18 et 24 mois pour 1, 5, 20 et 30 séances (ADR 0046).
- **Mondes.** Un monde = une cible et une graine. S&P 500 (4 graines), EURUSD (4), Bitcoin (3), or (1).
- **Biais estimé.** AUC moyenne corrigée par deux variables de contrôle d'espérance nulle, ce qui réduit le bruit sans déplacer la moyenne.
- **AUC ancrée.** Chaque prédiction est classée seulement parmi les 120 qui la précèdent. Son espérance est de 0,5 sans signal.

## Biais mesuré

Moyenne de tous les modèles, 12 mondes. Entre parenthèses : erreur-type.

| Bloc | Horizon | AUC brute | Écart-type entre mondes | AUC corrigée | AUC ancrée |
|---|---|---|---|---|---|
| Validation croisée | 1 | 0,500 (0,002) | 0,005 | 0,500 (0,001) | 0,499 (0,002) |
| Validation croisée | 5 | 0,510 (0,004) | 0,015 | 0,506 (0,002) | 0,502 (0,004) |
| Validation croisée | 20 | 0,520 (0,010) | 0,035 | 0,517 (0,004) | 0,503 (0,009) |
| Validation croisée | 30 | 0,535 (0,015) | 0,051 | 0,514 (0,005) | 0,525 (0,013) |
| Holdout | 1 | 0,499 (0,005) | 0,018 | 0,499 (0,002) | 0,499 (0,005) |
| Holdout | 5 | 0,524 (0,012) | 0,040 | 0,500 (0,008) | 0,523 (0,010) |
| Holdout | 20 | 0,506 (0,017) | 0,058 | 0,515 (0,014) | 0,482 (0,015) |
| Holdout | 30 | 0,547 (0,018) | 0,062 | 0,528 (0,015) | 0,535 (0,021) |

Arbres et logistique donnent des biais proches. L'AUC ancrée, attendue à 0,5, s'en écarte de près de deux erreurs-types à 30 séances et de plus
de deux sur le holdout à 5 séances : ces 12 tirages sont en partie chanceux, d'où l'intérêt de la colonne corrigée.

Gagnant de la validation croisée, puis sa note sur le holdout :

| Horizon | AUC en validation croisée | AUC sur le holdout | Écart-type | Quantile 95 % | Part au-dessus de 0,5 |
|---|---|---|---|---|---|
| 1 | 0,509 | 0,494 | 0,041 | 0,560 | 50 % |
| 5 | 0,523 | 0,528 | 0,050 | 0,601 | 75 % |
| 20 | 0,547 | 0,501 | 0,101 | 0,646 | 50 % |
| 30 | 0,558 | 0,557 | 0,065 | 0,633 | 75 % |

## D'où vient le biais

Dans un bloc fini, un cours sans direction paraît revenir vers sa moyenne : après un point haut du bloc, la suite est plus souvent plus basse.
L'AUC classe les jours à l'intérieur du bloc, donc elle récompense une règle de retour à la moyenne et pénalise une règle de tendance.

Simulation sur 1 500 marches aléatoires, règle fixe « contre le mouvement des 60 derniers jours », erreur-type d'au plus 0,003 :

| Taille du bloc | h = 1 | h = 5 | h = 20 | h = 30 |
|---|---|---|---|---|
| 315 séances (15 mois) | 0,520 | 0,539 | 0,570 | 0,579 |
| 480 séances (23 mois) | 0,512 | 0,527 | 0,547 | 0,554 |
| 750 séances (3 ans) | 0,508 | 0,517 | 0,530 | 0,536 |

La règle de tendance donne l'exact opposé (0,480 au lieu de 0,520). L'AUC ancrée reste entre 0,499 et 0,502 partout. Le biais croît donc avec
l'horizon, décroît avec la longueur du bloc, et son signe dépend du modèle. Le pipeline en montre une petite partie, car ses modèles mélangent
les deux comportements.

Les champions enregistrés vont dans le même sens, sans le prouver : AUC de holdout de 0,519, 0,526, 0,537 et 0,554 (1, 5, 20, 30 séances), mais
0,512, 0,514, 0,514 et 0,517 de bonnes directions avec un seuil causal (`Acc_dir_p`), là où ces AUC en laissent attendre 0,514 à 0,541.

## Champion contre challenger

Simulation de 400 mondes, holdout commun, sans signal. Le test de DeLong unilatéral à 5 % devrait se tromper dans 5 % des cas.

| Duel | Mesure | h = 1 | h = 5 | h = 20 | h = 30 |
|---|---|---|---|---|---|
| Retour à la moyenne contre tendance | victoires | 71 % | 72 % | 74 % | 69 % |
| | victoires nettes (DeLong) | 11 % | 8 % | 7 % | 6 % |
| Retour à la moyenne contre neutre | victoires | 70 % | 69 % | 68 % | 63 % |
| | victoires nettes (DeLong) | 10 % | 6 % | 5 % | 6 % |
| Neutre contre neutre | victoires | 47 % | 53 % | 49 % | 48 % |
| | victoires nettes (DeLong) | 4 % | 4 % | 2 % | 2 % |

- Entre deux modèles de même comportement, le biais s'annule. Entre deux comportements opposés, il reste.
- La porte de DeLong du duel (`champion_duel.delong_gate`) absorbe l'essentiel de l'effet, sauf à 1 séance.
- Sur le pipeline, les écarts entre XGBoost, LightGBM et logistique restent dans le bruit.

Le test par décalage (`pooled_signal.shift_test`) et la permutation par blocs (`placebo.block_permutation`) ne corrigent pas le biais : pour la
règle de retour à la moyenne, ils crient au signal dans 11 à 18 % et 14 à 18 % des cas, au lieu de 5 %.

## Où le code compare une AUC à un seuil

**Touchés** (`AUC_dir` comparée au hasard) :

| Endroit | Usage | Effet du biais |
|---|---|---|
| `fund/selection.py:86`, `:267` | `auc_floor` = 0,5, niveau `auc`, défaut des fonds réels (`fund/real_funds.py:33`) | laisse entrer des modèles sans signal |
| `fund/signal_score.py:127`, `:156` | avantage = AUC − 0,5 | gonfle le score, surtout aux horizons longs |
| `validation/winner_bias.py:51` | `beats_chance` | verdict trop favorable (page d'un run, fiche d'un actif) |
| `validation/pooled_signal.py` | test par décalage et `significant` | fausses paires « significatives » (lots de lancement, accueil) |
| `validation/placebo.py` | `block_permutation` | p trop petites pour un modèle de retour à la moyenne |
| `validation/multiplicity.py:127` | AUC moyenne d'un groupe contre 0,5 | le biais ne se moyenne pas entre actifs |
| `validation/feasibility.py:159` | plus petite AUC détectable | trop optimiste |
| `analysis/sec_robust.py:161` | repères 0,55 et 0,52 | 0,52 est au niveau du biais à 20 séances |
| `metric_panel.py:52`, `run_detail.html:187`, `runs.html`, `_pooled_heatmap.html:14`, textes « 0,5 = hasard » | affichage | repère un peu trop bas |

**Peu touchés** : le classement des essais par `AUC_dir` et la règle du duel, qui comparent des modèles entre eux (voir plus haut).
`validation/duel_noise.py` simule des lignes indépendantes, donc ne voit pas le biais.

**Autre mesure** : `retrain_advisor.py` (0,53 et 0,58), `launch_batches.py:361` (0,53) et `PLACEBO_MIN_AUC` (0,58) lisent `AUC_ovr_4cls`. Elle
contient l'amplitude, qui se prévoit : 0,51 à 0,53 en validation croisée sur ces placebos. La dépasser ne dit rien de la direction.

**Non touchés** : le contrôle de score suspect (0,85) et le taux de réussite en réel, qui est causal.

## À décider par Léon

Rien n'est changé dans le code de décision.

| Option | Ce qui change | Pour | Contre |
|---|---|---|---|
| A. Relever les seuils par horizon | 0,5 devient environ 0,505 à 5 séances et 0,515 à 20 et 30 | simple | biais du holdout non mesuré ; faux pour un modèle de tendance, pénalisé deux fois |
| **B. Juger le niveau sur l'AUC ancrée** (conseillée) | `auc_floor`, `beats_chance` et le score des fonds lisent l'AUC ancrée ; `AUC_dir` reste pour les duels | sans biais quel que soit le modèle | nouvelle mesure à calculer pour les champions ; puissance face à un vrai signal à mesurer d'abord |
| C. Ne rien changer | rien | le bruit domine de toute façon | l'erreur va toujours dans le même sens pour un modèle de retour à la moyenne |

Dans les trois cas, un seuil de 0,5 sur un seul holdout filtre très peu : environ un modèle sans signal sur deux le passe.

## Limites

- 12 mondes, déséquilibrés : un seul pour l'or, aucune action. S&P 500 et EURUSD partagent les mêmes tirages de signes, à des dates différentes :
  les erreurs-types sont donc un peu trop petites.
- Placebo sans dérive : un actif qui monte en moyenne n'est pas représenté.
- Pas d'optimisation des réglages, deux nombres de variables, trois modèles : un vrai run cherche davantage.
- Mesures faites avec le code du commit `e3a89507` et un premier jet du script. Le script versionné tire d'autres graines : il refait la mesure,
  pas les mêmes chiffres.
- Les duels et le test par décalage ont été simulés avec des règles fixes, par un script non versionné.
