# ADR 0005 — Registre d'accès au holdout terminal

Date : 2026-10-19 (complétée le 2026-12-04) · Statut : acceptée · Code : `tracking/migrations/0038_holdout_access.sql`, `0063_holdout_access_simulation.sql`, `pipeline/engine.py::_evaluate_holdout`, `simulate/engine.py::simulate`, `pipeline/champion_duel.py::_note_reuse`

## Contexte

Le holdout n'était protégé que par discipline : « une seule lecture, jamais pour choisir ». En fait il est lu à plusieurs endroits —
l'évaluation finale d'un run, le diagnostic qui note tous les essais de la grille, et le duel champion / challenger, qui **choisit**
un modèle dessus — et rien ne disait combien de fois, ni pour quel run.

## Décision

Toute lecture passe par `_evaluate_holdout`, qui l'inscrit dans `holdout_access` (cible, horizon, run, fenêtre lue, lignes, finalité :
`final_eval`, `diagnostic`, `champion_duel_challenger`, `champion_duel_champion`). Table en ajout seul, sans clé étrangère (un run
supprimé garde ses lectures), fusionnée entre PC par union.

## Conséquences

- On peut dire « ce holdout a été lu N fois, dont K pour choisir un modèle » (page d'un run, `trackstats.holdout_reads`).
- Le registre démarre à sa création ; les lectures antérieures sont inconnues et le disent.
- Le duel reste une sélection sur le holdout : la performance holdout d'un champion est celle d'un gagnant. Le registre le rend
  visible ; il ne le supprime pas.

## Complément du 2026-12-04 (migration 0063)

Deux finalités de plus, la table étant reconstruite (SQLite ne modifie pas une contrainte CHECK ; lignes et identifiants conservés) :

- `simulation` : `simulate/engine.py::simulate` inscrit une ligne à chaque simulation du segment holdout (fenêtre et nombre de
  signaux réellement relus, essai et mode de position dans `detail`). Le simulateur ne réentraîne rien, mais des règles essayées
  l'une après l'autre sur ce segment font une sélection à la main. Non comptée dans « pour choisir » : aucun modèle n'est promu.
- `champion_duel_reuse` : le challenger de l'horizon principal est jugé sur la lecture `final_eval` déjà faite. Pas de nouvelle
  lecture des données, mais la même lecture sert alors à choisir : comptée dans « pour choisir »
  (`trackdb.SELECTING_HOLDOUT_PURPOSES`, seule liste, reprise par `trackstats` et `analysis.guardrails`). Avant, « dont K pour choisir »
  oubliait le duel de chaque premier horizon.

Hors registre : les règles du fonds sur le segment holdout (`fund/systematic.py`, `fund/combo.py`) lisent les prédictions sans passer
par `simulate`. Une fusion entre PC exige que les deux bases soient migrées : une base restée en 0062 refuse les deux finalités.
