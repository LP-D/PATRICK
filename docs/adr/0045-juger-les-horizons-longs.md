# ADR 0045 — Juger les modèles de direction aux horizons longs (h252)

Date : 2026-12-18. Statut : acceptée (Léon, 18/12/2026 : oui aux quatre décisions). Code des décisions 1 à 3 :
`config/defaults.py` (`DESCRIPTIVE_HORIZONS`), `pipeline/champion_duel.py` (décision `descriptive_not_compared`),
`tracking/retrain_advisor.py` (`advise`, `_without_descriptive`), `webapp/launch_batches.py` (`recommended`, `LOST_DUELS`),
`webapp/progress_steps.py` et `webapp/i18n/todo.py` (libellés). Tests : `tests/tracking/test_descriptive_horizons.py`,
`tests/pipeline/test_champion_duel.py`, `tests/webapp/test_retrain_advisor.py`, `tests/webapp/test_launch_batches.py`. Code de la
décision 4 : `config/schema.py` (`validation.holdout_boundary_purge`), `pipeline/engine.py` (`_evaluate_holdout`, `_FoldContext`),
`pipeline/identity.py`, `tracking/method_tags.py` ; test `tests/pipeline/test_holdout_boundary_purge.py` ; golden master
régénéré. Mesures : `patrick/scripts/mesure_holdout_horizons.py` (lecture seule). Suite de l'ADR 0044 (PR LP-D/PATRICK#168) et
de la note `docs/modelisation/horizons-longs.md` (26/09/2026).

Vocabulaire :

- **Holdout** : les 15 derniers mois de l'historique, mis de côté pendant le choix du modèle et lus une seule fois à la fin.
- **Plis walk-forward** : l'historique d'avant le holdout est découpé en périodes successives (3 par défaut). Le modèle
  s'entraîne sur le passé et se teste sur la période qui suit.
- **Bloc indépendant** : à l'horizon h, deux étiquettes voisines partagent h - 1 jours de rendement. n lignes valent donc à
  peu près n / h observations indépendantes.
- **Seuil de 15 blocs** : sous 15 blocs indépendants, le projet ne calcule ni le test de DeLong (deux AUC diffèrent-elles plus
  que le hasard ?, `forecast_tests.MIN_BLOCKS`), ni le Diebold-Mariano (`MIN_BLOCKS_PER_HORIZON`).

## Contexte

Le duel (ADR 0023) donne le titre au challenger si son AUC de direction est plus haute sur le même holdout, Brier compris.
Depuis l'ADR 0038 (C27), la victoire doit aussi être significative au test de DeLong. Mais quand DeLong n'est pas
calculable, la règle d'avant s'applique : une AUC strictement plus haute suffit. À talent égal, le challenger gagne
alors 48 à 51 % des duels (mesure A24) : c'est du pile ou face.

### Mesures du 18/12/2026

Base réelle, lecture seule, meilleur essai de chaque run terminé.

| Horizon | Runs avec holdout | Lignes du holdout (médiane) | Blocs du holdout | Holdout à une seule direction | Holdouts sous 15 blocs | Blocs des plis walk-forward |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 125 | 286 | 286 | 0 % | 0 % | 3 113 |
| 10 | 1 006 | 315 | 31,5 | 0 % | 2 % | 375 |
| 20 | 672 | 306 | 15,3 | 0 % | 22 % | 193 |
| 30 | 470 | 296 | 9,9 | 0 % | **100 %** | 127 |
| 252 | 202 | 74 (60 à 78) | **0,29** | **60 %** | **100 %** | 12,2 |
| 504 | 0 (historique trop court) | — | — | — | — | 1,4 |

- **À h252, aucun échantillon n'atteint 15 blocs.** Le holdout en a 0,29, les plis walk-forward 12,7 avec 3 plis et 9,0
  avec 5 plis (chaque pli perd h lignes à l'embargo), et tout l'historique depuis 2000 environ 26.
  - Diebold-Mariano : aucune ligne dans `dm_result` à h252 ; 63 lignes dans `dm_brier_result`, toutes sans p-value.
  - DeLong : jamais calculable. Le duel se joue donc à pile ou face dès que le holdout a les deux directions.
- **Pourquoi une seule direction.** Le holdout de 15 mois compte environ 315 séances. Les 252 dernières n'ont pas
  encore d'étiquette (leur avenir à un an n'est pas connu), et il reste environ 63 lignes, qui se recouvrent presque
  entièrement. Sur les étiquettes h252 des plis de test (2011 à 2025, 80 cibles), la part des fenêtres de L lignes
  consécutives qui n'ont qu'une direction est la suivante :

  | Lignes étiquetées (L) | 63 | 126 | 252 | 378 | 504 | 756 |
  |---|---:|---:|---:|---:|---:|---:|
  | Blocs | 0,25 | 0,5 | 1 | 1,5 | 2 | 3 |
  | Une seule direction | 58 % | 42 % | 22 % | 11 % | 7 % | 3 % |

  Les 58 % retrouvent les 60 % mesurés sur les vrais holdouts.
- **Le holdout n'est pas étanche à h252.**
  - `validation.purge` vaut False par défaut. Les plis walk-forward sont protégés par l'embargo : les h premières lignes de
    test de chaque pli sont retirées.
  - `engine._evaluate_holdout` n'a ni purge ni embargo. Le modèle du holdout s'entraîne jusqu'à la veille du holdout, sur des
    étiquettes calculées avec les prix du holdout.
  - Le dernier pli de test s'arrête lui aussi la veille du holdout : ses 252 dernières étiquettes sont faites de prix du
    holdout. Exemple HE=F : le dernier pli va jusqu'au 19/08/2025, ses étiquettes jusqu'à août 2026. La sélection a donc vu
    environ 11 des 15 mois de prix du holdout.
  - Mesure : la dernière étiquette du dernier pli a la même direction que 86 % des lignes du holdout.
  - Les seuils de classe sont protégés : `build_target` retire les h derniers points de leur ajustement.
  - Aux horizons courts, le recouvrement touche h - 1 lignes (9 à h10) : négligeable, mais présent.
- **Usage actuel de h252.**
  - Duels : 101 au total. 47 « suspect non promu » (avant l'ADR 0044), 28 premiers modèles promus, 15 victoires du
    challenger et 11 du champion. Seuls 18 duels ont enregistré le critère « AUC + Brier ».
  - Champions : 109, dont 71 de direction et 38 de valeur exacte. 86 sont des premiers modèles, 15 ont gagné un duel et
    8 ont remplacé un champion suspect.
  - Fonds : aucune des 3 521 règles de fonds n'a jamais suivi un modèle h252. Aucun signal regroupé (`pooled_signal`) à
    h252. `/portfolio` ne lit que les horizons 1 à 10 par défaut.
  - Calcul : 207 runs h252 lancés depuis novembre (93 en novembre, 114 du 1er au 18 décembre). Les 9 lots qui ne contiennent
    que h252 ont duré 55 min en médiane. Les autres lots mêlent h252 aux horizons courts, par exemple (15, 20, 30, 252).

## Options chiffrées

La question qui tranche : l'option peut-elle donner un jour un duel testable (15 blocs) ? Sinon, le duel reste à pile ou face.

| Option | Ce qu'elle donne à h252 | 15 blocs ? | Coût |
|---|---|---|---|
| A. Holdout plus long pour h ≥ 252 | k blocs étiquetés coûtent (k + 2) × 252 séances : k × 252 lignes étiquetées, 252 de fin sans étiquette et 252 d'écart pour fermer le recouvrement. k = 1 : 3 ans (24 mois de holdout + 12 d'écart), 22 % à une direction. k = 2 : 4 ans, 7 %. k = 15 : 17 ans sur environ 27, impossible avec `min_train_frac = 0,4`. | Non | Le schéma plafonne à 24 mois (`le=24`). `n_wf` et `fold_cuts` sont calculés une fois par lot, alors que les lots mêlent les horizons : il faut un `n_wf` par horizon dans le moteur, sinon les horizons courts du lot perdent aussi 2 à 3 ans de walk-forward. Les plis h252 passent d'environ 12,7 à environ 10,7 blocs (estimation pour k = 2). Tous les holdouts couvrent les mêmes 3 à 4 dernières années. |
| B. Juger sur les plis walk-forward | 12,7 blocs avec 3 plis, 3 % de plis à une direction, 14 ans couverts (2011 à 2025). | Non (12,7) | Biais de sélection : la configuration du challenger est la meilleure de toutes celles essayées sur ces plis (malédiction du gagnant), alors que celle du champion est seulement rejouée. Le challenger est donc favorisé. Il faut aussi rejouer le champion sur 3 plis au lieu d'un holdout (3 entraînements, `ctx.prepare` existe). Avec plus de plis, c'est pire : 9,0 blocs avec 5 plis. |
| C. h252 descriptif, comme 504 et 756 | Ne juge rien par lui-même : le titre n'a plus de conséquence. | — | Une ligne (`D.DESCRIPTIVE_HORIZONS`), le test `tests/tracking/test_descriptive_horizons.py` et la doc. Mesuré : famille BH inchangée (aucune p-value à h252), fonds inchangés (aucune règle), signal regroupé et `/portfolio` inchangés. Visible : h252 sort de la liste de Black-Litterman (`webapp/app.py::_bl_horizons`), du rejeu des signaux du patrimoine et des fonds systématiques, et porte l'étiquette « descriptif ». |
| D. Pas de verdict sous 15 blocs | À un horizon où le holdout n'atteint jamais 15 blocs, le duel ne départage plus sur l'AUC : le titulaire garde le titre. | — | Une règle dans `champion_duel.py`, à placer avec `holdout_not_evaluable` (ADR 0044). |
| E. Panel multi-actifs, ou cible continue | Déjà proposé le 26/09 (`horizons-longs.md`) : additionner les blocs de plusieurs actifs peu corrélés. | Peut-être | Non chiffré : un autre chantier. |

## Proposition

1. **h252 devient descriptif** (option C) : `DESCRIPTIVE_HORIZONS = {252, 504, 756}`. Toujours lançable et affiché, mais
   hors famille BH, hors fonds et hors signaux de portefeuille, avec l'étiquette « descriptif ». Les chiffres disent que
   rien ne départage deux modèles à cet horizon. Les fonds et la famille BH n'utilisent déjà pas h252 : le changement est
   presque gratuit.
2. **Aux horizons descriptifs, le holdout ne décide pas du duel** (option D). Une cellule tenue garde son titulaire (décision
   à nommer, par exemple `descriptive_not_compared`). Les règles qui ne comparent pas restent : champion suspect, muet ou
   d'avant une correction d'alignement, remplacé sans duel. Une cellule vide prend le premier modèle, comme dans l'ADR 0044.
   Cela vaut aussi pour la valeur exacte (`__val`) : un IC sur 0,3 bloc n'a pas plus de sens qu'un F1.
3. **Le conseiller ne propose plus de relance à un horizon descriptif**, puisqu'une relance n'y peut plus prendre le titre.
   Aujourd'hui, `retrain_advisor` et `launch_batches` ne lisent pas `DESCRIPTIVE_HORIZONS`. Gain : la part
   h252 des lots, soit 114 runs du 1er au 18 décembre (55 min en médiane pour un lot h252 seul).
4. **Fermer le recouvrement à la frontière du holdout, pour tous les horizons** : un chantier à part, recommandé quel que
   soit le choix sur 1 à 3.
   - Retirer de l'entraînement du holdout les h lignes dont l'étiquette atteint le holdout (purge).
   - Arrêter le dernier pli de test h lignes avant le holdout.
   - Coût : à h252, 252 lignes d'entraînement (environ 4 %) et environ 252 lignes de test (environ 8 % des plis) ; à h10,
     10 lignes. Tous les scores holdout bougent un peu : le golden master est à régénérer, et les anciens runs ne sont plus
     directement comparables aux nouveaux. Le duel reste équitable, puisqu'il rejoue les deux modèles sur le même holdout.

**Écartées :**

- **A** n'atteint jamais 15 blocs. Elle coûte un `n_wf` par horizon dans le moteur et 2 à 4 ans de walk-forward, pour
  passer de 60 % à 7 % de holdouts à une direction, sans rendre le duel testable.
- **B** reste sous 15 blocs et favorise le challenger. Elle peut servir d'affichage (« score sur les plis, biaisé par la
  sélection »), pas de règle de duel.

## Décisions de Léon (18/12/2026)

1. h252 descriptif : oui.
2. Duel à un horizon descriptif : titulaire gardé.
3. Conseiller : plus de relance aux horizons descriptifs, oui.
4. Frontière du holdout : oui, le chantier est ouvert.

## Ce que fait le code

- **Décision 1.** `DESCRIPTIVE_HORIZONS = frozenset({252, 504, 756})`. Les textes de l'interface qui citaient « 504/756 j »
  disent « 252/504/756 j ». h252 ne relève plus la durée du holdout d'un lot (ADR 0046).
- **Décision 2.** Dans `_judge`, après les remplacements sans comparaison (champion suspect, muet, d'avant une correction
  d'alignement) et avant le contrôle « une seule direction » de l'ADR 0044 : décision `descriptive_not_compared`.
  - Le holdout du champion n'est pas relu. Rien n'est archivé ni élagué, comme pour `holdout_not_evaluable`.
  - Un titulaire implicite (dernier run terminé, sans ligne `champion`) est inscrit (`kept_descriptive`) : sinon le run qui
    vient de finir le deviendrait.
  - Une cellule vide prend toujours son premier modèle.
  - Seul un champion nettement sous le hasard en réel (`live_record.failing`) suit encore la règle d'avant : un challenger
    évaluable et sain lui prend le titre.
  - Le duel compte comme perdu pour l'historique des relances (`LOST_DUELS`).
- **Décision 3.** `retrain_advisor.advise` ne propose rien pour un run à un horizon descriptif, et retire les horizons
  descriptifs du lot de toute relance proposée (un lot (15, 20, 30, 252) est relancé en (15, 20, 30) ; s'il ne reste rien, pas de
  proposition). `_open_horizons` et la règle « meilleur horizon » les ignorent. Le lot « runs conseillés » part du dernier run à
  un horizon non descriptif de chaque cible. La relance automatique passe par le même chemin.
  - Les relances de la page « À faire » ne changent pas : elles remplacent un champion suspect ou d'avant une correction
    d'alignement, ce qui reste possible sans duel à un horizon descriptif.
- **Décision 4.** Interrupteur `validation.holdout_boundary_purge` : vrai pour un run neuf (`run_pipeline`), faux pour un run
  enregistré avant (relu tel quel, hors du hachage tant qu'il est faux).
  - Entraînement du holdout (`engine._evaluate_holdout`, seul lecteur du holdout : évaluation finale, duel, diagnostic,
    simulation) : les lignes dont l'étiquette, h séances plus loin, atteint le holdout sont purgées.
  - Plis walk-forward (`engine._FoldContext`, plis et fenêtre totale du criblage) : aucune ligne de test à moins de h séances
    du holdout. Le dernier pli en perd h lignes. Un pli trop court après ce retrait est exclu avec l'avertissement habituel
    (`fold N excluded`).
  - Duel : le champion est rejoué avec la validation du run en cours (`champion_duel._champion_setup`). Les deux côtés sont
    donc purgés de la même façon, même un champion entraîné avant le changement.
  - Un run d'avant porte la balise de méthode « frontière du holdout ouverte » sur sa page et dans les comparaisons
    (`tracking/method_tags.py`, affichage seul).
  - Golden master walk-forward régénéré : holdout, moyenne des plis, Diebold-Mariano (calculé sur le dernier pli), PBO et
    réglage bougent ; la configuration choisie ne change pas. Le golden CPCV ne change pas : il ne lit pas de holdout.

## Conséquences

- Les 109 champions h252 restent affichés, étiquetés « descriptif ». Ils ne changent plus par un duel sur le holdout.
- Les règles de fonds, la famille BH, `/portfolio` et `pooled_signal` ne changent pas (aucun usage de h252 mesuré).
- Les lots conseillés ne contiennent plus de h252. Un lancement manuel reste possible.
- **Décision 4 à h252.** L'embargo retire déjà les 252 premières lignes de chaque pli de test ; la frontière retire aussi les
  252 dernières du dernier pli. Celui-ci disparaît quand il compte moins de 524 lignes : c'est le cas de 24 des 199 runs h252
  terminés (12 %, estimé sur la base réelle le 19/12). Ces runs n'ont alors ni réglage Optuna (fait sur le dernier pli) ni test
  de Diebold-Mariano. À h20 et h30, aucun run terminé n'aurait perdu de pli.
- Les scores holdout des runs neufs ne se comparent plus directement à ceux d'avant : la balise de méthode le signale.
- **Avantage au titulaire.** Un champion choisi avant le changement l'a été sur des plis dont le dernier voyait des cours du
  holdout. Le duel le rejoue purgé, mais sa configuration garde cet avantage à ses premiers duels contre un challenger purgé.

## Reste ouvert

**h30, et h20 en partie, sont aussi sous le seuil.** 100 % des holdouts h30 et 22 % des holdouts h20 ont moins de 15 blocs.
DeLong n'y est donc jamais (h30) ou pas toujours (h20) décisif, et le duel y retombe sur « AUC strictement plus haute ». Ces
horizons ne sont pas descriptifs : le holdout y a les deux directions. Mesures et décisions : ADR 0046 (acceptée le
18/12/2026).
