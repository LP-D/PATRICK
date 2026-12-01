# ADR 0034 — Runs conseillés en liste roulante de 50, lignes « À faire » actionnables, champion muet remplacé, jauge tirée du temps

Date : 2026-12-01. Statut : acceptée. Code : `webapp/launch_batches.py` (`BATCH_SIZE`, `relaunch_history`, `mark_worst`, `rolling_order`,
`NOT_IN_BATCH`), `tracking/relaunch_stats.py` (`MIN_DUELS_PER_KEY` 30 → 15, `recent_failure_count`, `LIVE_MODEL_EXISTS`), `tracking/home.py`
(`pending_work`, `unresolved_failures`, `actionable_suspects`), `pipeline/champion_duel.py` (`_replace_mute_champion`), `webapp/run_manager.py`
(`progress_percent`, `_seconds_at_last_evaluation`), `live/drift_measure.py`, `live/refresh.py` (modèle disparu pendant la passe), `tracking/health.py`,
`core/noise.py`, `config/training_profiles.py` et `config/dl_profiles.py` (`GALLERY`).
Tests : `tests/webapp/test_lancement_sante_2026_12_01.py`, `tests/pipeline/test_champion_duel.py`.

## Contexte

Demandes de Léon du 01/12/2026, après une capture de la Synthèse (« 29 échecs », « 583 runs suspects », « 69 champions d'avant une correction
d'alignement », « 13 modèles ne savent plus prédire ») :

1. Le lot « runs conseillés » mettait en file toutes les cibles d'un coup (150 à 500 runs, plus de 300 h de calcul).
2. Les lignes « À faire » comptaient tout l'historique : 22 des 29 échecs avaient déjà été refaits, 362 des 583 runs suspects portaient sur des
   cibles macro retirées (rien à relancer) et 65 étaient déjà remplacés par un run sain.
3. La jauge « Avancement » suivait les évaluations du balayage : immobile pendant les variables, puis par sauts, puis à 100 % pendant le réglage.
4. Le journal technique du serveur (633 Mo en un jour et demi) était noyé sous des avertissements de bibliothèques.

Mesures sur la base réelle : 259 duels tranchés de relances conseillées (24/11), 42,5 % de victoires (39,4 % hors conseil) ; `confirm_cpcv` :
12 relances, toutes « not_compared » (le duel ne compare pas une validation combinatoire à un champion walk-forward) ; `class_balance` 11 sur 16,
`overconfident` 13 sur 27, `seed_check` 9 sur 23, `overfit` 11 sur 42.

## Décision

**Liste roulante.** Le lot conseillé met en file `BATCH_SIZE` = 50 cibles par clic. Ordre : nombre de relances déjà faites depuis le conseiller
(table `relaunch_log`, lot ou page du run), les jamais relancées d'abord, puis la valeur attendue. Les cibles aux pires résultats (quintile le plus
bas de l'AUC holdout, sinon de test, et seulement sous 0,53) comptent leurs relances pour moitié : elles repassent deux fois par tour. Une
proposition qui vient de perdre tous ses duels sur la cible n'est pas reprise telle quelle (la suivante du conseiller la remplace). Le
ré-entraînement automatique de la nuit (`tracking/auto_retrain.py`) suit le même ordre.

**Critères du conseiller.** `confirm_cpcv` n'est plus lancée par un lot (proposée seulement sur la page du run). Le bilan de victoires d'une
proposition pèse sur son score dès 15 duels (30 avant), le rappel vers le taux global (`PRIOR_WEIGHT`) protégeant des petits échantillons.

**Lignes « À faire ».** Une ligne ne compte que ce qui attend une action : un échec ni refait depuis (run plus récent sur la même cible et les mêmes
horizons, ou run RL de la cible terminé depuis) ni déjà relancé (job en file) ; un run suspect ni sur une cible macro retirée, ni remplacé par un run
sain, ni relancé ; un champion d'avant une correction d'alignement dont la relance n'est pas en file ; une série perdue seulement pour un modèle qui
existe encore. Les pages `/a-faire/...` gardent la liste complète avec l'état de chaque ligne. Nouvelles causes d'échec classées : `orphaned`
(« interrupted: the worker died »), `memory`, `negative_price` (RL : historique coupé après le dernier cours ajusté non positif).

**Champion muet.** Le duel rejoue la recette du champion sur les données du jour, qui sait se passer d'une série écartée par les portes de qualité ;
son modèle enregistré ne le sait pas. Un champion qui échoue à prédire depuis `MIN_FAILURES` jours faute de colonnes cède son titre, sans duel, à
un challenger sain et évaluable.

**Jauge.** `progress_pct` = écoulé / (écoulé + reste estimé), plafonné à 99 % tant que le run tourne ; quand l'historique des runs comparables est
faible (moyenne de famille, ou dépassée), le reste vient du rythme des évaluations, mesuré à l'heure de la dernière (secondes des lignes
« cumulative rows [745s] ») : il fond seconde après seconde entre deux évaluations. La page fait avancer la jauge à l'horloge locale entre deux
interrogations et ne la fait jamais reculer.

## Conséquences

- Le serveur ET le worker chargent le code au démarrage : la liste roulante, les nouveaux compteurs et la règle du champion muet ne s'appliquent
  qu'après leur relance. Les relances mises en file le 01/12 (champions d'Asie, suspects, échecs, modèles muets) tourneront avec le code chargé
  par le worker à ce moment-là.
- La dérive est désormais mesurée pendant la prédiction du jour (une fois par semaine et par cellule) : la couverture du contrôle « Mesure de la
  dérive » de `/sante` monte en une semaine au lieu d'un an.
- Les profils absents de la galerie (`robust`, `ensemble`, `seed_check`…) restent définis : ils reconnaissent les runs passés et les anciens liens
  `?profile=` fonctionnent.
