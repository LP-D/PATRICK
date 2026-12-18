# ADR 0042 — Diebold-Mariano : variance sous H0, et garde BH du test de validité recalculée

Date : 2026-12-15 · Statut : proposée (fusion avec l'accord de Léon) · Code : `validation/diebold_mariano.py::_autocovariances`,
`tests/pipeline/test_null_world_validity.py`, `tests/null_world_support.py` · Tests : `tests/validation/test_dm_tail_size.py`,
`tests/validation/test_diebold_mariano.py`, `tests/validation/test_dsr_dm_reference.py` · Mesures : `KNOWN_ISSUES.md`

## Contexte

Le workflow hebdomadaire `validity` a échoué le 2026-12-14 (run 49364220247, `main` 40b9cbf1) : sur 50 marches aléatoires, BH à 10 % a
déclaré `NULL_32` significatif (DM 0/1 unilatéral p = 0,00015, statistique -3,63). Ce qui a été établi :

- les mondes sont tirés avec des graines fixes (`SEEDS["null"] + k`) : l'échec se répétait chaque lundi ; `NULL_32` n'avait jamais tourné
  (12 mondes jusqu'au 07/12, 50 depuis le paquet 9) ; recalculé avec le code du 07/12 (`63db28a0`), il donne la même statistique au
  chiffre près : les paquets 1 à 17 n'y sont pour rien ;
- pas de fuite : AUC du holdout 0,50 à 0,54 ; le modèle dit « hausse » 85 % du temps et se trompe de direction 37,4 % du temps, contre
  36,2 % pour « toujours hausse » ; le holdout (oct. 2020 - oct. 2021) monte 63,8 % des semaines, 2,3 écarts-types au-dessus de 50 % ;
  tout l'écart contre la persistance vient de 70 lignes « modèle hausse, persistance baisse ». Le DM sur le Brier (la famille BH de
  l'application, ADR 0036) dit le modèle MOINS BON que le taux de base (p bilatérale 0,48, statistique +0,71) ;
- la variance de long terme était estimée autour de la MOYENNE de l'échantillon : 0,046 pour l'écart-type de la moyenne contre 0,054
  avec la vraie variance d'une marche aléatoire (statistique -3,55 au lieu de -3,10 en local).

Le défaut est général, pas propre à ce monde. Avec des pertes 0/1 (ou de Brier) et des prédictions persistantes, un holdout qui dérive
d'un côté rend la moyenne du différentiel grande ET sa variance estimée autour de cette moyenne petite, comme l'intervalle de Wald d'une
proportion loin de 1/2. Monte Carlo sous H0 (marche aléatoire gaussienne, 604 lignes d'entraînement, holdout de 257 lignes, calcul
vectorisé vérifié contre `diebold_mariano` sur 200 tirages ; 100 000 tirages par cas à h = 1 et 5, 25 000 à h = 20 et 60) :

| Cas sous H0 | P(p1 <= 0,00015), avant -> après | BH rejette >= 1 monde sur 50, avant -> après |
|---|---|---|
| h=5, 0/1, « toujours hausse » contre persistance | 0,0023 -> 0,0001 | 39 % -> 16 % |
| h=5, 0/1, momentum 20 j contre persistance | 0,0010 -> 0,0000 | 26 % -> 8 % |
| h=5, 0/1, pièce contre persistance | 0,0007 -> 0,0000 | 21 % -> 6 % |
| h=5, Brier, deux prédicteurs persistants d'égale perte | 0,0009 -> 0,0000 | 25 % -> 7 % |
| h=5, Brier, P(hausse) proche de 1/2 contre le taux de base | 0,0008 -> 0,0000 | 25 % -> 7 % |
| h=20 (25 blocs), 0/1, pièce contre persistance | 0,0040 -> 0,0000 | 42 % -> 3 % |
| h=60 (16 blocs), 0/1, « toujours hausse » contre persistance | 0,0114 -> 0,0000 | 83 % -> 0 % |
| h=1 (aucun chevauchement), les quatre cas à pertes égales | 0,0001 à 0,0002 -> 0,0001 à 0,0002 | 10 à 11 % -> 8 à 10 % |
| attendu d'un test exact | 0,00015 | 10 % |

`test_dm_equal_loss_world.py` (ADR 0014) ne le voyait pas : il mesure la taille à 5 % seulement (6 à 8 % ici avant, 5 à 7 % après), avec
des prédicteurs indépendants du chemin ; la famille BH décide, elle, vers p = 0,002.

Le DM Brier dans la configuration de l'application (modèle contre taux de base constant) restait prudent : un modèle sûr de lui comme
celui de NULL_32 paie sa variance (BH 0 à 2 %). Il protégeait par l'asymétrie de la comparaison, pas parce que le test était juste.

## Décision

1. **Variance sous H0** (`_autocovariances`) : autocovariances du différentiel autour de 0, la moyenne qu'impose l'hypothèse nulle, au lieu
   de la moyenne de l'échantillon (principe du test du score). Le reste est inchangé : fenêtre rectangulaire jusqu'au retard h-1, repli de
   Bartlett, HLN, Student t(n-1), refus sous 15 blocs, cas des différentiels constants. Sous H1 la variance grandit d'environ
   (2h-1) x moyenne² : **la puissance baisse là où BH décide**, peu au seuil de 5 %. Signal faible simulé (facteur lent, h=5,
   Monte Carlo ci-dessus) :

   | Mesure de puissance | avant -> après |
   |---|---|
   | 0/1 contre persistance, P(p1 <= 0,05) | 15,1 % -> 13,4 % |
   | 0/1 contre persistance, P(p1 <= 0,001) | 1,54 % -> 0,37 % |
   | 0/1, BH le trouve dans une famille de 50 | 72 % -> 40 % |
   | Brier contre le taux de base, P(p1 <= 0,05) | 6,3 % -> 5,4 % |
   | Brier contre le taux de base, BH dans une famille de 50 | 21 % -> 5 % |
   | h = 20 et 60, BH dans une famille de 50 | 65-94 % -> 0-17 % |

   Une part de l'ancienne « puissance » était l'excès de taille lui-même : un cas NUL (P(hausse) proche de 1/2 contre le taux de base)
   atteignait 25 % sur la même mesure BH. Aux horizons de 20 jours et plus, un holdout de 12 à 15 mois est de toute façon presque toujours
   sous les 15 blocs. **Dans le vrai pipeline** (workflow `validity` sur la branche, mêmes modèles qu'avant au F1 près) : le DM 0/1
   reconnaît 1 monde à signal sur 6 à 5 % avant comme après (SIGNAL_03 : p 0,008 -> 0,014), le DM Brier 3 sur 6 (l'ADR 0036 en mesurait
   3), les mondes à signal faible 0 sur 8 avant comme après.
2. **Test de validité, famille de l'application** : `_bh_family` lit la p-value que retient `fdr_across_targets` depuis l'ADR 0036 (DM
   Brier, repli sur le 0/1) ; `WorldResult` enregistre le DM Brier (`dm_brier_result`), avec des valeurs par défaut pour relire les JSON
   d'avant. La famille du DM 0/1, encore lue par le duel des champions et la sélection des fonds, reste contrôlée à côté.
3. **Test de validité, borne calculée** : « BH ne rejette rien » devient « BH ne rejette pas plus de cibles que le hasard n'en produit à
   1 % avec des p-values exactes », calculé dans le test pour le m effectif (`_bh_chance_bound`). Sous l'hypothèse nulle globale, BH à
   10 % rejette au moins une cible dans 10 % des familles quel que soit m, deux ou plus dans 1,8 %, trois ou plus dans 0,35 % (m de 12 à
   80) : la borne est 2. Avec des graines fixes, « zéro rejet » faisait échouer le test pour une version du code sur dix sans défaut, et à
   chaque exécution jusqu'au changement suivant. Même règle de 1 % que les bornes binomiales du fichier.

Les trois sont nécessaires et ne se remplacent pas : avec la variance sous H0, NULL_32 garde une p 0/1 de 0,0018 (vraie statistique
autour de -3,1 : un monde sur mille, attendu dans 5 % des lots de 50), que BH rejette encore ; la borne seule aurait fait passer le test
sans corriger un DM qui rejetait 2 à 4 fois trop.

## Conséquences

- Les runs NEUFS ont des p-values DM un peu plus grandes (0/1, Brier, log-loss, et les appels hors pipeline : `analysis/compare.py`,
  `earnings`, `econometrics/forecast_eval`, `research/phase9`) : un peu moins de modèles passent `alpha_dm` dans la sélection des fonds
  et moins sont déclarés « pires que leur baseline » par le duel. Les runs déjà enregistrés gardent leur p-value (`dm_result`,
  `dm_brier_result` ne sont pas recalculés) : la famille BH mélange les deux calculs jusqu'à ce que les cibles soient relancées.
- Le golden master de `run_pipeline` est régénéré (branche `golden-regen/*`).
- Reste mesuré : le cas « toujours hausse contre persistance » à h=5 garde un excès dans les queues (P(p1 <= 0,001) = 0,0015, BH 16 %
  au lieu de 10 %). Une variance à lissage fixe (EWC, Lazarus, Lewis, Stock et Watson 2018) ou un bootstrap par blocs le réduirait ;
  non fait.
- La règle des 15 blocs (ADR 0003) reste : aux horizons longs la variance sous H0 rend le test prudent (BH 0 à 5 % à 16 et 25 blocs ;
  taille à 5 % sur un bruit chevauché : 1,1 % à 15 blocs, 0,2 % à 10, 0,1 % à 2,6, contre 8, 10 et 22 % avant).
- Le choix à faire en fusionnant : moins de fausses découvertes dans les queues contre moins de vraies découvertes faibles au niveau où BH
  décide, à puissance inchangée au seuil de 5 % dans le vrai pipeline.

## Écartés

- **Ne changer que la famille du test de validité (Brier)** : le test se serait mis à passer pour une mauvaise raison ; le DM Brier a le
  même défaut dès que modèle et baseline ont des pertes proches.
- **Ne changer que la borne** : masquait un test qui rejetait 2 à 4 fois trop.
- **Student à n/h - 1 degrés de liberté** : ajustement sans fondement propre, et plus prudent partout, y compris là où le test est juste.
