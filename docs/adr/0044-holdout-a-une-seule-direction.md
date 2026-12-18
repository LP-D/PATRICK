# ADR 0044 — Holdout à une seule direction : ni suspect, ni comparé au duel

Date : 2026-12-18. Statut : acceptée, sauf la cellule vide (proposée, à confirmer par Léon). Code : `validation/suspicion.py` (`one_direction`, `suspect_reason`), `pipeline/champion_duel.py`
(`_one_direction`, `_suspect`, `_kept_f1`, décision `holdout_not_evaluable`), `tracking/data_health.py` (`suspect_runs`),
`tracking/retrain_advisor.py` (`ONE_DIRECTION_BLIND`, `Diagnosis.holdout_one_direction`), `webapp/launch_batches.py` (`LOST_DUELS`), `tracking/history.py` et `templates/run_detail.html`
(bandeau), `webapp/i18n/todo.py` et `webapp/progress_steps.py` (libellés). Tests : `tests/validation/test_holdout_one_direction.py`,
`tests/pipeline/test_champion_duel.py`.

## Contexte

L'ADR 0043 a cessé de compter dans « À faire » les suspects dont la relance a été jugée. Ces relances revenaient pourtant toutes
« suspect_not_promoted » : la règle « score trop beau pour être vrai » (F1_dir ≥ 0,80) se déclenchait sur un cas dégénéré.

Mesures du 18/12/2026 sur la base réelle (lecture seule, meilleur essai de chaque run) :

- **Signature.** `Acc_dir_p` présente et `AUC_dir` absente. `validation/direction.direction_metrics` calcule les deux ensemble et ne laisse
  l'AUC vide que si une seule direction est présente. 125 holdouts ont cette signature, et les 125 n'ont qu'une direction dans la table
  `prediction` : 119 à l'horizon 252, soit 60 % des 199 runs h252 terminés avec un holdout, et 2 à chacun des horizons 5, 7 et 10. Ces
  holdouts comptent 25 à 78 lignes, qui se recouvrent presque entièrement à h252.
- **F1 trivial.** Sur un holdout à une seule direction, le F1 macro de direction vaut exactement 1,00 pour un modèle qui annonce toujours le
  sens présent, et au plus 0,50 sinon. 82 runs y avaient 1,00 et étaient donc « suspects » (56 de direction, 26 de valeur exacte `__val`).
  Les 7 autres runs à « F1_dir 1,00 » ont une AUC calculée : ce sont de vraies fuites, et elles le restent.
- **« À faire ».** Avant l'ADR 0043, 66 de ces runs y étaient comptés (36 cellules) ; 30 avaient été relancés, et tous étaient revenus
  `suspect_not_promoted`. Après l'ADR 0043, 37 y étaient encore comptés. Les 12 relances du conseiller issues de ces runs étaient toutes
  « cible dérivée » (règle « fuite »).
- **Asymétrie.** 42 champions sont déjà en titre sur un holdout à une seule direction, promus comme premier modèle avec un F1 de 0,00 à 0,49.
  Le modèle qui annonçait le mauvais sens prenait le titre ; celui qui annonçait le bon était déclaré suspect.

Le brief parlait de « 40 runs, dont 29 relancés » : même phénomène, compté à un autre moment et avec un autre filtre.

## Décision

**Pas suspect.** `suspicion.one_direction(metrics)` reconnaît la signature. `suspect_reason` n'y lit plus le F1 de direction ; les deux AUC
restent lues. `Brier_up` ne sert pas de signature : il existait avant `AUC_dir`, et un ancien run sans AUC serait pris à tort pour un holdout à
une seule direction, donc blanchi. Toutes les pages qui passent par `suspect_reason` suivent : liste des runs, page d'un run, « À faire »,
fonds, signal agrégé. La page « Qualité des données » (`data_health.suspect_runs`), qui lisait les seuils en SQL, écarte aussi ces essais.

**Duel.** Un holdout sans les deux directions ne classe pas deux modèles de direction : l'AUC n'existe pas et le F1 est trivial.

- **Cellule déjà tenue :** décision `holdout_not_evaluable`. Le titulaire garde le titre ; le challenger n'est ni promu, ni archivé, ni
  élagué. Le holdout n'est pas relu pour le champion. La règle se place après celles qui ne comparent pas : champion suspect, muet ou d'avant
  une correction d'alignement, remplacé sans duel.
- **Cellule vide : décision à confirmer par Léon.** Choix retenu en attendant : le premier modèle est promu (`promoted_first`, sans F1
  enregistré). C'est déjà la règle sans holdout (`first_no_holdout`), et 42 champions sont déjà dans ce cas. La prédiction à cet horizon
  continue d'exister ; un modèle jamais jugé sur le holdout prend le titre.
  Autre option, « ni promu » : la cellule reste vide tant que le holdout n'a qu'une direction. Aucun modèle non jugé n'entre dans les
  prédictions ni dans les fonds, mais la cible n'a pas de prédiction à cet horizon (60 % des runs h252 aujourd'hui). Pour la choisir, dans
  `pipeline/champion_duel.py::_judge`, placer le test `if _one_direction(chal_eval) and not _ranks_by_ic(chal_eval):` (qui renvoie
  `holdout_not_evaluable`) avant le bloc `if champion is None:`, et lire `champion` avec prudence dans son message (il vaut alors None).
- **Valeur exacte (`__val`) :** l'IC classe encore les rendements quand ils ont tous le même signe. Le duel se joue normalement sur l'IC.
- **Aucun F1 enregistré** (`champion.holdout_f1_dir = None`) pour un champion promu ou gardé sur un tel holdout. Sinon le duel suivant le
  prendrait pour une fuite (`f1_suspect`) et l'éjecterait sans duel : une nouvelle boucle.
- **Compatibilité :** les aides du duel sont des copies locales. Un worker démarré avant la mise à jour garde l'ancien `suspicion` en mémoire,
  mais charge `champion_duel` en fin de run.

**Conseiller.** La boucle disparaît à la source : sans le drapeau suspect, la règle « fuite » (score 100) ne propose plus de relance. Sur un tel
holdout, le diagnostic ignore aussi le F1, les AUC, le Brier et l'ECE du holdout (`ONE_DIRECTION_BLIND`) : lus tels quels, ils inventaient un
sur-ajustement (écart de F1) ou des probabilités sur-confiantes. Une relance dont aucun duel n'a donné le titre, que le champion soit resté ou
que le holdout n'ait eu qu'une direction, compte comme perdue (`launch_batches.LOST_DUELS`) : le lot conseillé ne reprend pas la même
proposition, qui retomberait sur le même holdout.

**Affichage.** La page d'un run montre un bandeau neutre « Holdout non évaluable ». L'issue du duel s'affiche « holdout à une seule direction »
dans « À faire » et dans le journal du run.

## Conséquences

Mesuré avec le nouveau code sur la base réelle (lecture seule) :

- runs terminés suspects : de 696 à 617 ; « F1_dir 1,00 » : de 89 à 7 ;
- suspects comptés dans « À faire » : de 56 à 20, plus aucun pour « F1_dir 1,00 » ;
- page « Qualité des données » : de 118 runs suspects à 36.

Les 42 champions déjà en place ne changent pas. Leur prochain challenger dans la même cellule ne leur sera comparé que si le holdout contient
les deux directions.

**Reste ouvert.** À h252, le holdout (une quinzaine de mois, soit 25 à 78 lignes d'étiquettes qui se recouvrent presque toutes) est trop court
pour contenir les deux directions. Tant qu'il n'est pas redéfini pour les horizons longs (plus long, ou jugé sur des blocs indépendants), le
duel n'y départage presque jamais deux modèles de direction.
