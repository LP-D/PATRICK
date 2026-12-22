# ADR 0048 — Un seul PC pilote les fonds

Date : 2026-12-22. Statut : acceptée. Code : `core/settings.py` (`KEY_FUND_PILOT`, `fund_pilot`), `fund/share.py` (`merge_funds(keep_piloted=)`),
`sync/core.py` (`_funds_merge_others`), `fund/autopilot.py` (`run_all`), `cli.py` (`patrick fund pilot --on/--off`).
Tests : `tests/fund/test_fund_share.py`, `tests/fund/test_fund_autopilot.py`, `tests/fund/test_fund_autopilot_cli.py`, `tests/sync/test_sync_auto.py`.

## Constat (22/12/2026)

Sur 56 fonds, 37 n'avaient aucune position ouverte. Le cycle du jour n'avait placé aucun ordre. Ce n'était ni un manque de signaux (environ
140 signaux par jour sur Actions US) ni un refus d'ouverture. Les « refus » du compte rendu sont des fermetures de positions déjà closes,
retentées à chaque cycle.

- Les deux PC (`DESKTOP-AV3KKV0` et `PC_de_LPD`) font chacun le cycle du pilote automatique sur les mêmes 56 fonds.
- La fusion des fonds remplace la stratégie entière par la version modifiée en dernier. Le journal de synchronisation montre
  « 56 stratégie(s) remplacée(s) » presque chaque jour.
- Les règles importées visent des numéros d'essai (`trial_id`) de l'AUTRE base : 5 252 des 5 389 remplacements de modèle journalisés
  (`fund_replacement`) partent d'un essai qui n'existe pas ici. 27 règles retirées visent ici l'essai d'un autre actif.
- Le cycle suivant voit donc un « autre modèle » sur chaque cellule. Il supprime la règle et ses ordres (`_purge_previous_models`), puis
  en crée une neuve qui démarre le jour même. Exemple : PUB.PA passe de l'essai 47008 à 128644 huit fois en décembre, alors que 128644
  est le champion depuis le 19/10. Les positions ne survivent pas à la fusion suivante.

## Décision

1. **Un réglage par PC, `fund_pilot`** (absent = vrai) : ce PC fait-il le cycle des fonds ? `patrick fund pilot --on/--off` le règle.
2. **Un PC qui pilote garde sa version** d'un fonds dont le pilote automatique est activé chez lui, même si celle de l'autre PC est plus
   récente. La version écartée est sauvegardée en JSON (`fonds_ecarte_<id>_<date>.json`), et le journal de synchronisation le dit
   (« gardée(s) : ce PC les pilote »). Les fonds sans pilote automatique suivent la règle d'avant (le plus récent l'emporte).
3. **Un PC qui ne pilote pas ne fait aucun cycle** (`run_all` ne fait rien). Il reçoit les fonds de l'autre par la synchronisation.
   Un cycle demandé à la main sur une stratégie reste possible.

Par défaut les deux PC pilotent : chacun garde ses fonds et ils ne se défont plus. Pour un seul jeu de fonds commun, passer l'un des deux en
`--off`. Le PC qui a cette version protège ses fonds même si l'autre a encore l'ancien code.

## Conséquences

- Ce qui a été effacé n'est pas reconstitué. Les versions remplacées ont été sauvegardées en JSON par chaque fusion
  (`fonds_remplace_*.json`), mais rejouer ces sauvegardes n'est pas fait ici. Les compteurs (6 626 ordres effacés, P&L retiré −4,7 M€)
  comptent plusieurs fois les mêmes ordres réimportés : ce n'est pas une perte réelle.
- Une stratégie créée sur le PC qui ne pilote pas arrive chez le pilote avec des règles visant des essais étrangers : le premier cycle les
  remplace une fois par les champions locaux.
- Non fait : comparer les modèles par `run_id` (portable) plutôt que par `trial_id` ; ne plus retenter les fermetures de positions déjà
  closes (elles gonflent le compteur « refusés »).
