# ADR 0007 — Alignement des cibles de change et audit statistique des fuites de date

Date : 2026-10-28 · Statut : acceptée · Code : `data/session_calendar.py` (`CURRENT_SESSION_RULE`, `session_lag_days(rule=)`, `target_close_hour`), `data/ingest.py` (`_apply_session_lag`, version de cache), `data/alignment.py` (`audit_threshold`, `fred_columns`, règle FRED, `ALIGNMENT_VERSION = 2`), `config/schema.py` (`ObjectiveConfig.session_rule`), `pipeline/engine.py` (`run_pipeline`, `_config_hash`), `validation/suspicion.py` (`alignment_reason`), `tracking/db.py` (`alignment_reasons`), `fund/selection.py` · Tests : `tests/data/test_fx_alignment.py`, `tests/data/test_alignment.py`

## Contexte

Un placebo (variables retardées d'un jour de plus) sur le run EURUSD à 1 jour a montré que son exactitude directionnelle sur le holdout
(70,8 %, AUC 0,69) disparaît dès qu'on retarde les variables (45,8 %, AUC 0,51) ; USDJPY donne 81,6 % puis 45,4 %. Les variables retenues
sont les rendements **du jour** de l'or, de l'argent, du cuivre et du S&P 500.

Cause : une barre journalière Yahoo `=X` datée d porte le cours du **début** de la journée d. Brexit (chute de la livre le vendredi
24/06/2016) : -1,56 % à la date 24/06 et -7,60 % à la date du lundi 27/06 ; choc du franc suisse (jeudi 15/01/2015) : EURCHF -17,2 %
à la date du vendredi 16/01 ; yen du Brexit : -2,64 % à la date 27/06. Le S&P 500 (témoin) est à la bonne date. Le label d'une ligne
(prix d+1 / prix d) est donc le mouvement réel du jour d, que les clôtures du jour d expliquent par simple corrélation : un « nowcast »
sans gain négociable. La règle des séances supposait que le change clôture à 22 h UTC le même jour ; la garde empirique (`alignment.py`)
n'agissait qu'au-delà d'une corrélation de rang de 0,30, sur les seules séries Yahoo.

Un audit de tous les snapshots du data lake (506, corrélation de rang entre le rendement du jour de chaque variable telle que le modèle la
reçoit et le rendement futur de la cible) a montré que le défaut dépasse les devises :

| Classe | Corrélation maximale médiane, avant | Après |
|---|---|---|
| Devises (20) | 0,41 | 0,05 |
| Actions Asie-Pacifique (25) | 0,18 | 0,05 |
| Actions Europe (149) | 0,08 | 0,04 |
| États-Unis, futures, crypto, indices de volatilité | 0,05 à 0,07 | inchangé (bruit) |

Pour l'Asie et l'Europe la fuite vient de séries FRED quotidiennes (VIX, VXN, RVX, écarts de crédit, anticipations d'inflation) : en mode
ALFRED leur première publication tombe le soir même, donc la valeur du jour d est « connue » à la ligne d alors que la cible a déjà clôturé.

## Décision

1. **Règle des séances 2** (`ObjectiveConfig.session_rule`, défaut 1 = règle d'origine). Sous la règle 2, une cible `=X` retarde d'une barre
   toute série Yahoo qui n'est pas une paire `=X` (DXY compris). Un run neuf reçoit la règle courante dans `run_pipeline` ; un run
   enregistré avant le champ garde la règle 1 (le live, l'explication et la reprise lui rejouent donc ses entrées d'origine). Le champ n'entre
   dans le hachage de configuration que pour une cible de change (aucune autre cible n'est construite autrement).
2. **Version de cache** : le snapshot brut d'une cible de change sous la règle 2 porte le suffixe `:fx-start-of-day` ; les anciens snapshots de
   change ne sont plus servis.
3. **Audit statistique** (`ALIGNMENT_VERSION = 2`) : le seuil fixe de 0,30 devient `max(0,10 ; 5 / racine(n))` (cinq écarts-types du bruit de
   corrélation de rang), et l'audit couvre aussi les séries FRED d'une cible cotée.
4. **Règle FRED** : pour une cible cotée qui clôture avant 20 h UTC (Asie, Europe, changes), toute série FRED quotidienne (mode ALFRED) est
   retardée d'une barre. Les écarts de crédit n'ont que trois ans d'historique : l'audit n'a pas la puissance pour les voir seul.
5. **Anciens runs de change** : lisibles, jamais supprimés, mais marqués suspects (`alignement des devises`) dans les listes de runs, exclus des
   modèles négociables du fonds (motif `alignment`) et refusés comme règle. Un nouveau run de change défie le champion en titre sur ses données
   corrigées (le duel rejoue la configuration du champion sur l'objectif du challenger).

## Conséquences

- Les 46 champions de change (sur 1 886) ne sont plus crédibles tant qu'un run sous la règle 2 ne les remplace pas. Les 13 runs de change au DM
  de holdout significatif à 5 % sont à relire comme des artefacts.
- Les actions Asie-Pacifique et, plus légèrement, Europe auront des métriques plus basses sous la garde v2 : c'est attendu. Les runs déjà faits ne
  sont pas réécrits (leur spécification d'alignement reste la leur).
- L'audit de non-régression sur les 506 snapshots est dans `docs/historique/triage-critique-2026-10-28.md`.
- Limite : la règle 2 vaut pour les paires Yahoo `=X`. Les contrats à terme de change (`6E=F`) et le DXY ont un cours de clôture réel et ne sont
  pas concernés. Les classes États-Unis, futures, crypto et volatilité sont au niveau du bruit : aucune règle n'y a été ajoutée.

## Complément du 2026-11-21 : les runs d'Asie d'avant la garde v2

« Les runs déjà faits ne sont pas réécrits » laissait un trou : les runs d'Asie-Pacifique entraînés avant le 28/10 (alignement version 1)
restaient crédibles, champions et candidats du fonds, alors qu'ils voyaient les séries FRED du jour.

- **Mesure** (tables brutes du 16/11, corrélation de rang de la variation du jour d avec le rendement de d à d+1, puis retardée d'un jour) :
  VIX FRED −0,195 → −0,016 (^N225), −0,146 → −0,053 (^KS11), −0,162 → −0,025 (^NSEI) ; ^GSPC et ^VIX de Yahoo, déjà alignés à l'ingestion,
  autour de 0. Europe : −0,04 à −0,08 (sous le seuil d'audit) ; États-Unis, futures, change sous la règle 2 : autour de 0.
- **Effet** : AUC de direction médiane des runs ML d'Asie à 1 jour 0,650 (27 runs, version 1) contre 0,529 (5 runs, version 2) ; les agents
  RL d'Asie perdent 70 à 95 % de leur Sharpe brut quand leurs positions sont décalées d'un jour. C'était l'« Asie » non expliquée de
  l'analyse F1 du 31/10.
- **Décision** : `validation/suspicion.py::fred_day_reason` marque non crédible (motif « séries FRED du jour ») un run dont la cible est
  d'Asie-Pacifique, l'alignement < 2, le mode FRED `alfred` ou `reference_date`, avec au moins une série FRED quotidienne. Même traitement
  que les runs de change sous la règle 1 : lisible, jamais champion crédible ni modèle du fonds, hors des moyennes ; `trackdb.alignment_reasons`
  le voit, la page « À faire » propose de refaire ces champions (groupe « Champions d'Asie à remplacer »). L'Europe n'est pas marquée.
- **Portée au 21/11** : 168 runs ML (151 champions sur 23 cibles d'Asie), 9 runs RL. Le fonds « Systematic Actions Asie » a 34 règles sur ces
  modèles : le pilote automatique les retire au cycle suivant (retrait daté, historique gardé), jusqu'à ce que des runs réalignés deviennent
  champions.

## Complément du 2026-12-27 : le plus haut et le plus bas d'une cible de change (règle 3)

La règle 2 retardait les autres séries, pas les barres de la cible. Or la clôture de la barre `=X` datée d est le cours du début de la journée d,
alors que son plus haut et son plus bas couvrent toute cette journée : les volatilités `_pk_`, `_gk_`, `_rs_`, `_yz_` de la ligne d
contenaient l'amplitude du mouvement que le label doit prévoir.

- **Mesure de la convention** (corrélation de rang, 2010 à 09/2025, barre du jour puis barre de la veille) :

| Paire | milieu haut/bas moins clôture, contre rendement d+1 | amplitude haut/bas, contre \|rendement d+1\| | ouverture moins clôture, contre rendement d+1 |
|---|---|---|---|
| EURUSD | 0,74 → 0,03 | 0,58 → 0,19 | 0,02 |
| USDJPY | 0,77 → 0,03 | 0,61 → 0,21 | 0,02 |
| GBPUSD | 0,76 → 0,01 | 0,60 → 0,15 | 0,01 |

- **Effet hors échantillon** (AUC sans retard → avec retard ; variables techniques de la cible et ses 8 volatilités haut/bas, LightGBM, 5 plis
  glissants, 06/2006 à 12/2026 ; « grand mouvement » = |rendement| au-dessus de la médiane du train ; 4 classes de la méthode 2, moyenne des
  plis ; IC 95 % de l'écart par blocs de 20 séances) :

| Paire | Horizon | Direction | Grand mouvement | IC 95 % de l'écart (grand mouvement) | 4 classes |
|---|---|---|---|---|---|
| EURUSD | 1 | 0,500 → 0,507 | 0,648 → 0,604 | 0,035 à 0,056 | 0,545 → 0,510 |
| USDJPY | 1 | 0,521 → 0,519 | 0,671 → 0,639 | 0,025 à 0,041 | 0,567 → 0,542 |
| GBPUSD | 1 | 0,503 → 0,501 | 0,614 → 0,561 | 0,043 à 0,064 | 0,550 → 0,509 |
| EURUSD | 5 | 0,505 → 0,497 | 0,575 → 0,570 | −0,005 à 0,013 | 0,514 → 0,505 |
| USDJPY | 5 | 0,501 → 0,515 | 0,629 → 0,621 | 0,001 à 0,017 | 0,521 → 0,518 |
| GBPUSD | 5 | 0,498 → 0,496 | 0,543 → 0,539 | −0,005 à 0,013 | 0,524 → 0,518 |

  La fuite donne l'ampleur du mouvement à 1 jour, pas son sens : aucun écart de direction ne sort du bruit. À 5 jours elle est faible.
- **Décision** : règle des séances 3 (`session_calendar.ohlc_lag_bars`), posée sur tout run neuf : ces volatilités sont retardées d'une barre pour
  une cible `=X`. Un run enregistré sous la règle 1 ou 2 garde ses variables, son empreinte et sa clé de cache ; les données brutes et leurs
  instantanés sont ceux de la règle 2. Aucune autre cible ne change.
- **Non concernés** : la famille `overnight` (ouverture et clôture, deux cours du début de la journée), `amihud` (pas de volume de change), et les
  paires `=X` hors cible, dont seule la clôture entre dans les variables. La prédiction quotidienne reconstruit ses variables par la
  même fonction du moteur, avec la règle du run ; `live/ohlc_holes.py` ne réclame plus la barre du jour à un modèle sous la règle 3.
- **Portée au 27/12** : 34 des 208 champions de change lisent au moins une de ces volatilités, dont 17 des 19 à 1 jour.
- **Marquage (décision de Léon, 27/12)** : ces modèles portent le motif `suspicion.FX_RANGE_REASON` et suivent le sort des runs de la règle 1
  (ADR 0043) : lisibles, jamais champions crédibles ni modèles du fonds, dans la ligne « À faire », remplacés sans duel par le prochain
  challenger sain. Le motif se lit sur les variables du modèle exporté (`run_queries.fx_model_features`), pas sur la configuration : les 174 autres
  champions de change de la règle 2 ne sont pas touchés. Même motif pour les 17 autres runs terminés dont le modèle lit ces colonnes ; un run dont
  le modèle n'est plus sur ce PC n'est pas marqué. 26 règles de 5 fonds reposent sur ces champions. Aucun réentraînement n'est lancé.
