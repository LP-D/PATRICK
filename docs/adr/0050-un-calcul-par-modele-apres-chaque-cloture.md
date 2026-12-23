# ADR 0050 — Chaque modèle calculé une fois, après chaque clôture de son marché

Date : 2026-12-22. Statut : acceptée (choix de Léon du 22/12 : « Oui, après clôture »). Code : `data/session_calendar.py`
(`signal_ready_utc`, `last_closed_session`), `data/ingest.py` (`TARGET_DAYS_ATTR`), `live/predict.py` (`_closed_data`),
`live/refresh.py` (`run_daily_predictions(once_per_close=)`, `predict_for_funds`, `useless_pass`), `tracking/live_computed.py`
(migration 0073), `tracking/no_signal.py`, `data/store.py` (`earliest_covering(created_from=)`), `scripts/daily_predict.py`.
Tests : `tests/data/test_last_closed_session.py`, `tests/live/test_predict_after_close.py`, `tests/live/test_once_per_close.py`.

## Constat (nuit du 21 au 22/12/2026)

L'application et la tâche de nuit font chacune leur passe de prédictions, sans savoir ce que l'autre a déjà calculé.

- L'application était en avance sur les 848 modèles des fonds ; la nuit les a tous refaits (5,7 h), et la relance de l'application en a refait
  275 (1,8 h). Avec les autres modèles, le travail en double de cette nuit-là vaut 8,1 h.
- Sur ces 848 calculs, 326 n'ont rien écrit, 35 n'ont écrit qu'un jugement, et 487 ont écrit un signal daté du 22/12 entre 1 h et 5 h du matin,
  donc avant l'ouverture : le même cours de départ que le signal du 21/12, sous une autre date.
- Le but de la seconde passe n'était pas atteint non plus : au cycle de 5 h 16, 193 des 848 modèles des fonds avaient un signal calculé
  avant la clôture du 21/12.
- « Calculé après la clôture » ne suffit pas : dans les heures qui suivent minuit UTC, Yahoo omet parfois la dernière barre, et le tableau
  joint la remplace par la précédente. 501 signaux de la première moitié de la nuit partent ainsi de la clôture d'avant-veille entre le 9 et
  le 22/12 (surtout les 9 et 15/12).

## Décision

1. **Un signal ne porte que sur une séance close, où l'actif a réellement coté.** `predict_live` coupe ses données à la dernière séance close
   au moment du téléchargement (clôture datée de la place + 15 min). Signal, seuils, dérive et jugement des signaux passés ne lisent que des
   clôtures. Plus aucun signal « en séance », ni sur un samedi, un dimanche ou un jour férié prolongé par report. Un modèle entraîné pendant
   la séance attend sa clôture : son ajustement a pu lire un cours du jour, donc une partie de la réponse au signal de la veille.
2. **Chaque modèle est calculé une fois après chaque clôture de son marché**, par la première passe qui arrive (application, nuit, commande).
   `live_computed` note pour chaque modèle la dernière séance dont il a écrit le signal ; tant qu'aucune séance plus récente n'est
   close, les autres passes le sautent. Un échec, un signal impossible à écrire, une clôture que la source n'a pas encore publiée ou un jour
   férié (inconnu du calendrier) ne notent pas la séance attendue : le modèle est recalculé, comme avant.
3. **Un actif n'est calculé que par un processus à la fois** (verrou du système, libéré si le processus meurt). Une passe qui trouve un actif
   réservé continue avec le suivant et y revient à la fin, où il n'y a le plus souvent plus rien à faire.
4. **Le cycle des fonds garde ses signaux frais** : il part quand chaque modèle des fonds a été calculé après sa dernière clôture, ou
   tenté. Juste avant, sont repris une fois les modèles dont le marché a clôturé pendant la phase, et ceux dont la clôture manquait à la source
   alors que d'autres actifs de la même place l'avaient (si aucun ne l'a, c'est un jour férié).
5. **Une passe terminée depuis moins de 12 h ne dispense plus d'une nouvelle passe** si un modèle est en retard d'une clôture. Sans cela, une
   passe de l'application finie à 17 h aurait fait manquer le signal du soir.
6. `--force-predictions` recalcule tout, y compris avec `--funds-only` et `--skip-funds`.

### Devises (`=X`)

La barre Yahoo `=X` datée J porte le cours du DÉBUT de J (ADR 0007). Vérifié sur 629 instantanés de 12 paires : téléchargé entre 0 h et 4 h UTC
le jour J, le cours est à 4 points de base de la barre finale de J ; entre 20 h et 24 h, il est à 25 points de base de celle de J et à 4 de
celle de J+1. Attendre 22 h UTC donnerait un signal sur un mouvement déjà passé. Une paire se lit donc dès minuit UTC le jour J : c'est
l'heure de la passe de l'application (0 h à 0 h 30 UTC). La barre de J est alors le plus souvent déjà publiée : 48 instantanés sur 54 entre
0 h et 0 h 30 UTC, 77 sur 107 entre 0 h et 2 h (petits effectifs après 0 h 30). Un seuil à 1 h l'aurait laissée à la nuit suivante, à 22 h. `DX-Y.NYB` cote une vraie clôture et suit la règle générale.

## Conséquences

- Rejoué sur la nuit du 21 au 22/12 : 1,7 h de calcul pour la nuit au lieu de 5,7 h, et des fonds prêts à 0 h 49 au lieu de 4 h 52
  (simulation, PC partagé avec l'application). Sur les phases des fonds de dix nuits : 25,2 h évitées sur 94,1 h.
- En journée, `/predictions` montre le signal de la dernière clôture. « Prédiction en retard » ne se déclenche plus parce qu'un cours du jour
  existe déjà.
- Les cryptos et les indices sans place connue clôturent à minuit UTC : leur signal au cycle de la nuit est celui de la veille à minuit,
  sauf si le cycle part après 1 h du matin.
- Les signaux déjà écrits avant la clôture le jour de la mise en service restent tels quels (journal scellé).

## Limites connues

- Jours fériés : chaque passe refait les modèles de la place fermée, sans rien écrire. Et comme ils restent « à faire », une passe récente ne
  dispense plus la suivante ce jour-là (décision 5).
- Une série explicative peut elle aussi manquer sa dernière barre ; la protection ne porte que sur la cible.
- Si la barre d'une paire `=X` des fonds manque encore à la reprise faite avant le cycle, la paire n'est revue qu'à la nuit suivante, à 22 h
  UTC, quand sa barre porte déjà presque le cours du lendemain.
- Une devise calculée tard dans la journée lit un cours éloigné du début de journée, et le jugement de ce signal est flatté d'autant. Déjà le cas
  avant : du 8 au 22/12, 833 des 2 264 signaux de devises écrits le jour même l'ont été après midi UTC.
- Les ordres simulés des fonds sont datés du lendemain du signal, à l'ouverture, quelle que soit l'heure du calcul. Si la nuit n'a pas tourné et que
  l'application calcule en journée, l'ordre porte une ouverture déjà passée. C'était déjà le cas des barres rattrapées ; c'est maintenant le cas
  normal d'un calcul de jour, qui portait avant sur le cours en séance.

## Complément du 23/12/2026 : les modèles en retard d'abord

La passe bornée par une heure limite classait chaque actif selon le pire de ses modèles : un seul modèle jamais prédit faisait passer devant tous
les modèles de l'actif, même à jour. Désormais, tous les modèles jamais prédits ou en retard de plus de deux séances passent d'abord, puis les
autres (`refresh.order_stalest_first`, champ `PredictCandidate.late`) ; la boucle traite les deux groupes l'un après l'autre et garde les modèles
d'un actif ensemble dans chacun. Un actif présent dans les deux groupes est visité deux fois et perd une partie de la réutilisation de ses variables.

Chaque essai est noté avant la prédiction dans `patrick.db.live-attempts.json`, à côté de la base (état de ce PC, jamais partagé). Un modèle qui
échoue, est sauté ou réussit sans signal compte comme vu à la séance de son dernier essai : il ne reste plus en tête chaque nuit, et redevient en
retard, donc prioritaire, après plus de deux séances.
