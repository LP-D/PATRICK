# L'AUC de direction dépasse-t-elle 0,5 sans aucun signal ?

Mesuré les 27 et 28/12/2026 sur le vrai pipeline : 25 mondes placebo, 5 cibles, 5 graines chacune.
Script : `patrick/scripts/mesure_auc_sans_signal.py`.

## Résultat

1. **En validation croisée, oui, au-delà d'un jour.** Biais estimé : nul à 1 séance, +0,007 à 5, +0,018 à 20, +0,021 à 30.
2. **Sur le holdout, probable mais non démontré.** Les estimations vont dans le même sens (+0,007, +0,010, +0,017), chacune à moins de deux
   erreurs-types de zéro.
3. **Le bruit d'un seul holdout est bien plus grand que le biais.** D'un monde à l'autre, l'AUC moyenne des modèles varie de 0,04 à 0,07
   (écart-type) au-delà d'un jour. Le gagnant de la validation croisée, sans aucun signal, dépasse 0,5 sur le holdout dans 40 à 68 % des mondes.
4. **Le biais ne s'annule pas toujours entre champion et challenger** : en simulation, une règle de retour à la moyenne bat une règle de
   tendance dans 69 à 74 % des cas, sans signal. Sur le pipeline, la porte de DeLong ne se trompe pas plus que prévu.
5. **Proposition : ne pas relever les seuils**, mais juger le niveau d'un modèle sur une mesure sans biais. Voir « À décider par Léon ».

## Méthode

- **Placebo.** Le signe de tous les rendements d'une date est tiré à pile ou face, le même pour tous les cours. Volatilité et corrélations
  restent ; la direction n'est plus prévisible. Taux et volatilités implicites restent réels.
- **Pipeline.** Vraies variables, vrais plis, vrai holdout, tirés de runs existants (base lue en `mode=ro`). Modèles : XGBoost, LightGBM et
  logistique, à 5 et 9 variables. Holdout de 15, 15, 18 et 24 mois pour 1, 5, 20 et 30 séances (ADR 0046).
- **Mondes.** Un monde = une cible et une graine. S&P 500, MC.PA, EURUSD, or et Bitcoin, 5 graines chacun.
- **Biais estimé.** AUC moyenne corrigée par deux variables de contrôle d'espérance nulle, ce qui réduit le bruit sans déplacer la moyenne.
- **AUC ancrée.** Chaque prédiction est classée seulement parmi les 120 qui la précèdent. Son espérance est de 0,5 sans signal.

## Biais mesuré

Moyenne de tous les modèles, 25 mondes. Entre parenthèses : erreur-type.

| Bloc | Horizon | AUC brute | Écart-type entre mondes | AUC corrigée | AUC ancrée |
|---|---|---|---|---|---|
| Validation croisée | 1 | 0,499 (0,001) | 0,006 | 0,500 (0,000) | 0,499 (0,001) |
| Validation croisée | 5 | 0,504 (0,004) | 0,018 | 0,507 (0,001) | 0,496 (0,004) |
| Validation croisée | 20 | 0,515 (0,007) | 0,036 | 0,518 (0,004) | 0,492 (0,006) |
| Validation croisée | 30 | 0,530 (0,009) | 0,043 | 0,521 (0,005) | 0,507 (0,009) |
| Holdout | 1 | 0,498 (0,004) | 0,018 | 0,499 (0,001) | 0,499 (0,004) |
| Holdout | 5 | 0,522 (0,008) | 0,041 | 0,507 (0,004) | 0,516 (0,009) |
| Holdout | 20 | 0,496 (0,012) | 0,059 | 0,510 (0,009) | 0,478 (0,013) |
| Holdout | 30 | 0,516 (0,015) | 0,074 | 0,517 (0,010) | 0,502 (0,016) |

- Arbres et logistique donnent des biais proches.
- L'AUC ancrée vaut 0,5 en espérance. Ses écarts montrent la chance de ces tirages (sur le holdout, favorable à 5 séances, défavorable à 20) :
  c'est ce que retire la colonne corrigée. La correction est une régression sur 25 points, donc elle-même approchée.
- Sans correction, le biais en validation croisée reste net à 30 séances, limite à 20 et invisible à 5.

Gagnant de la validation croisée, puis sa note sur le holdout :

| Horizon | AUC en validation croisée | AUC sur le holdout | Écart-type | Quantile 95 % | Part au-dessus de 0,5 |
|---|---|---|---|---|---|
| 1 | 0,509 | 0,502 | 0,037 | 0,560 | 60 % |
| 5 | 0,519 | 0,529 | 0,052 | 0,605 | 68 % |
| 20 | 0,544 | 0,490 | 0,089 | 0,619 | 40 % |
| 30 | 0,559 | 0,514 | 0,084 | 0,633 | 56 % |

## D'où vient le biais

Dans un bloc fini, un cours sans direction paraît revenir vers sa moyenne : après un point haut du bloc, la suite est plus souvent plus basse.
L'AUC classe les jours à l'intérieur du bloc, donc elle récompense une règle de retour à la moyenne et pénalise une règle de tendance.

Simulation sur 1 500 marches aléatoires, règle fixe « contre le mouvement des 60 derniers jours », erreur-type d'au plus 0,003
(la commande `theorie` du script versionné redonne ces valeurs à 0,002 près pour les blocs de 15 mois et de 3 ans) :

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
- Sur le pipeline (25 mondes, quatre duels entre XGBoost, LightGBM et logistique), DeLong tranche dans 10 % des cas à 1 séance et 0 à 3 % au-delà,
  dans un sens ou dans l'autre, pour 10 % attendus. Trois écarts moyens sur 16 dépassent deux erreurs-types, dont LightGBM devant la logistique
  de 0,045 à 30 séances : un avantage sans signal entre types de modèles est possible, pas établi.

Le test par décalage (`pooled_signal.shift_test`) et la permutation par blocs (`placebo.block_permutation`) ne corrigent pas le biais : pour la
règle de retour à la moyenne, ils crient au signal dans 11 à 18 % et 14 à 18 % des cas, au lieu de 5 %.
Sur le pipeline, le test par décalage se trompe dans 0 à 16 % des cas : 25 mondes ne permettent pas de trancher.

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
| `analysis/sec_robust.py:161` | repères 0,55 et 0,52 | 0,52 est au niveau du biais de validation croisée à 20 et 30 séances |
| `metric_panel.py:52`, `run_detail.html:187`, `runs.html`, `_pooled_heatmap.html:14`, textes « 0,5 = hasard » | affichage | repère un peu trop bas |

**Peu touchés** : le classement des essais par `AUC_dir` et la règle du duel, qui comparent des modèles entre eux (voir plus haut).
`validation/duel_noise.py` simule des lignes indépendantes, donc ne voit pas le biais.

**Autre mesure** : `retrain_advisor.py` (0,53 et 0,58), `launch_batches.py:361` (0,53) et `PLACEBO_MIN_AUC` (0,58) lisent `AUC_ovr_4cls`. Elle
contient l'amplitude, qui se prévoit : 0,51 à 0,52 en validation croisée sur ces placebos. La dépasser ne dit rien de la direction.

**Non touchés** : le contrôle de score suspect (0,85) et le taux de réussite en réel, qui est causal.

## À décider par Léon

Rien n'est changé dans le code de décision.

| Option | Ce qui change | Pour | Contre |
|---|---|---|---|
| A. Relever les seuils par horizon | 0,5 devient environ 0,507 à 5 séances et 0,52 à 20 et 30 | simple | biais du holdout non démontré ; faux pour un modèle de tendance, pénalisé deux fois |
| **B. Juger le niveau sur l'AUC ancrée** (conseillée) | `auc_floor`, `beats_chance` et le score des fonds lisent l'AUC ancrée ; `AUC_dir` reste pour les duels | sans biais quel que soit le modèle | nouvelle mesure à calculer pour les champions ; puissance face à un vrai signal à mesurer d'abord |
| C. Ne rien changer | rien | le bruit domine de toute façon | l'erreur va toujours dans le même sens pour un modèle de retour à la moyenne |

Dans les trois cas, un seuil de 0,5 sur un seul holdout filtre très peu : environ un modèle sans signal sur deux le passe.

## Limites

- 25 mondes : assez pour la validation croisée, pas pour le holdout. S&P 500 et EURUSD partagent les mêmes tirages de signes, à des dates
  différentes : les erreurs-types sont donc un peu trop petites.
- Placebo sans dérive : un actif qui monte en moyenne n'est pas représenté.
- Pas d'optimisation des réglages, deux nombres de variables, trois modèles : un vrai run cherche davantage.
- Mesures faites avec le code du commit `e3a89507` et un premier jet du script. Le script versionné tire d'autres graines : il refait la mesure,
  pas les mêmes chiffres.
- Les duels et le test par décalage ont été simulés avec des règles fixes, par un script non versionné.
