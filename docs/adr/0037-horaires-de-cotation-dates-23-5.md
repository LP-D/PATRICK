# ADR 0037 — Horaires de cotation datés, heure d'été, séance de nuit américaine (23/5)

Date : 2026-12-07. Statut : acceptée (demandée par Léon le même jour : « prendre en compte les variations des horaires d'ouverture
de bourse », exemple du Nasdaq ouvert presque 24 h/24).

Code :

| Partie | Fichiers |
|---|---|
| Registre des horaires | `data/trading_hours.py` (`Schedule`, `schedule_key`, `schedule_on`, `session_state`, `regular_close_utc`, `CHANGES`) |
| État du marché, barre finale | `data/session_calendar.py` (`market_state`, `market_state_now`, `market_is_open`, `market_open_now`, `session_close_utc`, `bar_is_final`, `CLOSE_PUBLICATION_DELAY`) |
| Utilisateurs | `live/predict.py` (barre finale par place du symbole), `webapp/app.py::_market_view` et `templates/_pred_cell.html` (badge orange « Séance étendue »), `earnings/exchanges.py` (`venue_open`, `venue_close`), `earnings/schedule.py` |
| Tests | `tests/data/test_trading_hours.py`, `tests/webapp/test_market_hours.py`, `tests/webapp/test_signal_reference.py` |

## Contexte

Le 06/12/2026 (dimanche 21 h, heure de New York), Nasdaq et NYSE Arca sont passés au « 23/5 » : les actions américaines se
négocient du dimanche 21 h au vendredi 20 h, avec une pause de 20 h à 21 h. La séance principale (9 h 30 - 16 h) et l'enchère de
clôture ne changent pas. D'autres places ont déjà changé d'horaires (Tokyo : clôture de 15 h à 15 h 30 le 05/11/2024) et d'autres
suivront.

Le projet codait des heures fixes : une heure UTC de clôture par classe (`CLOSE_UTC_HOUR`), une fenêtre d'ouverture par classe
(`_EXCHANGE_HOURS`), et à part, dans `earnings/exchanges.py`, les horaires des places avec le seul changement de Tokyo. Trois
défauts :

1. `bar_is_final` comparait à 20 h UTC pour les actions américaines : juste en heure d'été, une heure trop tôt en hiver (16 h EST =
   21 h UTC). Un signal calculé entre 20 h et 21 h UTC de novembre à mars était marqué « clôture » alors que la barre était un cours
   en séance. Même défaut pour les places dont la clôture tombe après la fenêtre de leur classe (Bombay : 10 h UTC, classe Asie à
   8 h UTC).
2. Le badge « Ouvert / Fermé » de /predictions ignorait les séances étendues : pré-ouverture, après-clôture, et désormais la nuit.
3. Aucun endroit unique pour dater un changement d'horaire.

## Vérification des données (07/12/2026, premier jour ouvré du 23/5)

Yahoo, AAPL, QQQ et ^GSPC : la barre quotidienne du 07/12 s'ouvre au cours de 9 h 30 (348,82 pour AAPL, identique à la bougie
horaire de 9 h 30) ; les séries horaires avec `prepost=True` commencent à 4 h, rien entre 21 h et 4 h. **Les données d'entraînement
ne changent donc pas** : Open et Close restent ceux de la séance principale.

## Décision

1. **Registre unique et daté** (`data/trading_hours.py`) : pour chaque place (clé = suffixe Yahoo ; `us`, `us_index`, `vix`) et pour
   chaque classe d'actifs (fenêtre approximative quand le symbole ne désigne pas sa place), une suite de périodes
   `Schedule(since, tz, open, close, extended, overnight)` en heure locale. L'heure d'été suit le fuseau (`zoneinfo`). La période en
   vigueur est la dernière dont `since` <= le jour. `CHANGES` liste les changements connus.
2. **Trois états** : `regular` (séance principale), `extended` (négociable hors séance principale : pré-ouverture, après-clôture,
   nuit), `closed`. La séance de nuit qui commence le soir appartient au jour ouvré suivant : elle existe le dimanche soir, pas le
   vendredi ni le samedi soir. Les indices américains (`^GSPC`...) ne sont calculés que pendant la séance principale.
3. **Barre finale** : fin réelle de la séance principale de la place du symbole, datée et à l'heure d'été près, plus 15 minutes de
   délai de publication du cours officiel (`CLOSE_PUBLICATION_DELAY`). Les classes sans place (crypto, change, contrats à terme,
   FRED) gardent `CLOSE_UTC_HOUR`.
4. **Alignement des variables inchangé** : `CLOSE_UTC_HOUR` reste l'ordre des clôtures utilisé par `session_lag_days`, qui fait
   partie de la définition d'un run (hachage, golden master). Le 23/5 n'y change rien, puisque la barre quotidienne reste celle de
   la séance principale. Aucun run enregistré n'est modifié.
5. **Jours fériés** : toujours détectés par l'absence de barre du jour une heure après l'ouverture. La détection ferme la séance
   principale et l'après-clôture du jour, pas la pré-ouverture (rien ne permet encore de conclure) ni la partie du soir de la séance
   de nuit (elle appartient au lendemain).
6. **Affichage** : /predictions montre un badge orange « Séance étendue » avec une phrase : ces cours n'entrent pas dans la clôture
   du jour. Les anciens instantanés sans état gardent vert / rouge. La définition « Sessions de marché » du dictionnaire cite le
   23/5 et le changement de Tokyo.

## Conséquences

- Les signaux live calculés en hiver entre 20 h et 21 h 15 UTC sont désormais marqués « cours en séance », et le premier quart
  d'heure après chaque clôture aussi.
- Ajouter un changement d'horaire = une période `Schedule(since=...)` de plus et une ligne dans `CHANGES`.

## Limites et suivi

- Pauses de midi asiatiques, demi-séances et jours fériés à l'avance ne sont pas modélisés.
- Horaires approximatifs pour quelques places (B3 : fin conservatrice à 18 h, l'horaire réel suit l'heure d'été américaine).
- Si Yahoo se met à intégrer la séance de nuit dans la barre quotidienne (Open du soir précédent), les études d'écart nocturne
  (`earnings/studies/core_a.py`, part overnight / intraday) changeraient de sens : à revérifier de temps en temps avec la sonde du
  07/12 (barre du jour contre bougie horaire de 9 h 30).
- Quand l'historique sous 23/5 sera assez long, une rupture de régime des écarts nocturnes (liquidité de nuit) pourra mériter une
  variable de contexte ; pas avant, faute de données.
