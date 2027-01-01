# ADR 0060 — Mesurer un signal sans le biais des fenêtres courtes

Date : 2027-01-01 (mesures du 2026-12-25). Statut : acceptée. Remplace le test du point 4 de l'ADR 0013. Code : `validation/pooled_signal.py`,
`validation/cross_section.py`, `tracking/pooled_signal.py`, `tracking/ranking.py`, `tracking/live_board.py`, `analysis/sec_tests.py`,
migration 0078. Tests : `tests/validation/test_pooled_signal.py`, `test_cross_section_auc.py`, `tests/webapp/test_live_board.py`.

## Constat

- Une AUC calculée sur 15 mois compare chaque score aux scores **futurs** de la fenêtre. Un score lié au niveau du cours paraît alors
  prédictif sans l'être. Marches aléatoires de 310 séances, écart à la moyenne : AUC de 0,51 (h = 1, moyenne 20) à 0,66 (h = 30, moyenne 250).
- Le test par décalage circulaire ne reproduit pas ce lien : 10 à 37 % de fausses alertes au seuil de 5 %.
- Le regroupement de plusieurs runs classait en plus chaque score sur toute la période, avenir compris.
- `docs/research/auc-sans-signal-2026-12-27.md` trouve le même biais par une autre voie (vrai pipeline sur des mondes sans signal) et désigne ce test.

## Décision

1. **Signal regroupé.** `S = somme (y_t - p0) x g_t` : `g_t` = rang du score parmi les scores déjà vus, moins sa moyenne passée ; `p0` = taux de
   hausse du split `test`, étiquettes échues avant le holdout. Variance analytique : recouvrement des étiquettes (corrélation des signes
   `2/pi x arcsin(1 - k/h)`) et incertitude sur `p0` (`DRIFT_SD` = 0,03, mesuré sur 5 351 paires, bruit d'échantillonnage retiré : 0,02 à
   0,03). Loi de Student à `n/h` degrés. Rien n'est mesuré sous 8 périodes d'un horizon.
   - Simulé (1 500 tirages par cas : retour à la moyenne, volatilité groupée, score lent ou tendanciel avec dérive changée, 1 ou 4 runs ;
     h = 1, 5, 20, 30) : 4 à 9 % de rejets à 5 %, 0,3 à 2,2 % à 1 %, 0 à 0,13 % à 0,1 %.
   - Puissance voisine de l'ancien test à 1 et 5 jours, plus faible dans les queues à 20 et 30 jours : 15 mois n'y font que 10 à 15 périodes.
2. **Page d'un run** (« Tests complémentaires ») : le même test remplace le placebo par décalage, qui avait le même défaut.
3. **Note entre actifs** sur `/reel` : une AUC par jour entre tous les actifs jugés (au moins 100), par horizon. Trois scores sur les mêmes lignes :
   part de hausses passées, modèle de l'horizon, moyenne des horizons. Intervalle par blocs d'au moins une semaine et un horizon.
4. **Moyenne des horizons** : la formule de l'avis d'ensemble existant est gardée. Une variante (log-cotes, horizons de 1 à 10 jours) n'est pas meilleure :
   plis de test depuis 2016, h = 5, +0,0062 ± 0,0013 pour l'existante, +0,0053 ± 0,0012 pour la variante. L'avis moyen s'affiche aussi sur la fiche d'un actif.
   Il est calculé à la lecture, jamais écrit dans `prediction.p_up`.
5. La migration 0078 vide la table dérivée : la nuit suivante la recalcule.

## Effet mesuré (base locale, 25/12/2026)

- Paires significatives (Benjamini-Hochberg à 10 % sur l'ensemble) : 325 avant, **0** après. L'accueil ne colore donc plus de signal ; l'ordre des lots
  conseillés ne distingue plus de cible « avec signal ».
- Indices de volatilité : 58 % des paires sous p = 0,05, AUC moyenne 0,591. Corrigées classe par classe, 45 paires sur 71 passeraient, et 2 parmi
  toutes les autres classes. La correction reste globale (ADR 0013) : la changer après avoir vu le résultat est un choix à part.
- En réel (39 à 50 jours, h = 1 à 10) : la moyenne des horizons fait mieux que le modèle seul à 5 horizons sur 6, sans qu'aucun intervalle exclue zéro, et la part de
  hausses passées fait jeu égal ou mieux.

## Non modifié

Duels, choix des champions, `fund/signal_score.py` et ordres des fonds. Le filtre « AUC de direction au-dessus de 0,5 » des fonds réels lit encore l'AUC
ordinaire du holdout, donc flattée : c'est l'option B du rapport « AUC sans signal », à décider par Léon.
