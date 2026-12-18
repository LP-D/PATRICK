# ADR 0043 — Champion d'avant une correction d'alignement remplacé sans duel, relances jugées comptées comme faites, tuiles du jour sur la Synthèse

Date : 2026-12-18. Statut : acceptée. Code : `pipeline/champion_duel.py` (`legacy_reason`, `_replace_legacy_champion`), `tracking/champions.py`
(`alignment_reason_of`, `replace_legacy_champions`, `_crown_shadow`), `live/refresh.py` et `scripts/daily_predict.py` (passe de la nuit),
`tracking/home.py` (`judged_duels`, `relaunch_outcome`, `unresolved_failures`, `actionable_suspects`), `webapp/todo_actions.py` (état « redone »),
`webapp/home_tiles.py`, `webapp/cached_views.py` (`LAUNCH_ADVICE`), `templates/synthesis.html` et `_home_{journal,funds,advice}.html`.
Tests : `tests/pipeline/test_champion_duel.py`, `tests/tracking/test_shadow_challenger.py`, `tests/tracking/test_a_faire_relances_2026_12_18.py`,
`tests/webapp/test_home_tiles_2026_12_18.py`.

## Contexte

Demande de Léon du 18/12/2026 : les lignes « À faire aujourd'hui » de la Synthèse ne disparaissaient pas après les relances demandées.

Mesures sur la base réelle (lecture seule) :

- 27 champions entraînés avant une correction d'alignement (Asie avec des séries FRED du jour, devises avant la règle des séances). Leurs
  relances ont perdu 120 duels sur 124 : le duel rejoue la recette du champion **avec l'alignement corrigé**, donc sans la fuite qui faisait son
  score ; le champion rejoué gagne quand même, et le challenger sain est élagué ou gardé en ombre.
- Les compteurs ne lisaient que la table `run` : une relance perdue (élaguée, ou ombre en échec) n'y laissait aucune trace, la ligne restait.
- 40 runs suspects « F1_dir 1,00 », surtout à h252, ont un holdout d'une seule classe : la règle de suspicion se déclenche sur un cas dégénéré.

## Décision

**Champion d'avant correction.** Dans le duel, juste après la règle du champion muet (ADR 0034) : si le champion porte une raison d'alignement
(`suspicion.alignment_reason`, hors cibles macro retirées) et que le challenger n'en porte pas, le challenger prend le titre sans duel
(`replaced_legacy_champion`), s'il a passé les portes du duel ordinaire (score non suspect, évaluable sur le holdout, pas significativement pire que la référence naïve).
La passe de la nuit couronne de la même façon l'ombre saine d'une cellule dont le champion est d'avant correction, indépendamment du réglage de
promotion automatique des ombres.

**Relances jugées.** Un échec ou un run suspect dont la relance a été jugée après lui (table `duel_outcome`, toute décision sauf `error`, le duel du
run lui-même exclu) ne compte plus dans la Synthèse. La page `/a-faire/...` garde la ligne avec l'état « refait » et l'issue du duel.

**Tuiles du jour.** La Synthèse gagne trois fragments : « Dernières 24 heures » (lancements terminés, nouveaux champions, erreurs hors arrêts
manuels, derniers lancements, passe des prédictions), « Fonds, dernière séance » (une ligne par catégorie, jamais de total mélangé, meilleure et
moins bonne stratégie) et « Conseils de lancement » (le prochain lot de `/ml`, résumé, rien n'est lancé d'ici). Les cartes-questions « données » et
« signaux » sont retirées : elles répétaient « Chiffres clés » et la navigation ; le tableau par type de modèle reste.

## Conséquences

- Serveur et worker chargent le code au démarrage : rien ne change avant leur relance.
- 12 cellules ont une ombre saine : leur champion d'avant correction est remplacé à la prochaine passe de nuit. Les 15 autres le seront à leur
  prochaine relance, sans duel.
- Projection sur la base réelle : échecs à traiter 2 → 1, runs suspects à traiter 59 → 26.
- Non traité ici : la fusion des champions entre PC peut réimporter un champion élagué (`_merge_champions`, le plus récent `promoted_at` l'emporte),
  et la règle de suspicion sur un holdout d'une seule classe.
