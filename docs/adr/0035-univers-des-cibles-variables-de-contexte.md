# ADR 0035 — Univers des cibles : portes de qualité sur 10 ans, non-cibles cohérentes, cryptos étendues, variables de contexte

Date : 2026-12-04. Statut : acceptée ; liste des 9 rétrogradations (`D.DEMOTED_TARGETS`) validée par Léon le même jour.
Analyse : [`docs/audits/univers-des-cibles-2026-12-04.md`](../audits/univers-des-cibles-2026-12-04.md).

Code :

| Partie | Fichiers |
|---|---|
| Portes de qualité | `data/quality.py` (`check_frozen_prices_adaptive`), `config/schema.py` (`DataQualityConfig.window_years`, `FeaturesConfig.enable_crypto_context_features`, `enable_cross_market_features`, `enable_calendar_features`), `data/ingest.py` (`quality_window_start`, `quality_window_tag`, `trades_weekends`), `data/sources/yfinance_source.py` (`_business_day_coverage`) |
| Non-cibles et univers | `config/targets.py` (`non_target_reason`, `is_withdrawn_target`, `withdrawn_symbols`, `min_history_years_for`), `config/defaults.py` (`DEMOTED_TARGETS`, `DEAD_TARGETS`, `MIN_HISTORY_YEARS_BY_CLASS`), `config/universe_extension.py` (`_ADDED_2026_12_04`), `config/crypto_context.py` |
| Nouvelles variables | `features/crypto_context.py`, `features/cross_market.py`, `features/calendar.py`, `selection/universe_reduction.py` (résolveurs de dépendances), `pipeline/identity.py` (`_inert_feature_flags`) |
| Fonds | `fund/selection.py` (motif `withdrawn`), `fund/autopilot.py` (`purge_dead_target_rules`), `fund/insight.py` (journal) |
| Pages | `webapp/app.py` (fiche d'un actif, tableau des prédictions, page /crypto), `tracking/history.py` (Synthèse) |

Tests : `tests/data/test_quality_window.py`, `tests/data/test_frozen_adaptive.py`, `tests/data/test_target_frozen.py`, `tests/webapp/test_non_targets.py`, `tests/features/test_market_context_families.py`.

## Contexte

Léon demande quelles cibles ont le plus de sens à modéliser, d'étoffer les catégories minces (crypto d'abord) sans jamais retirer de
données d'entraînement, d'ajouter des variables, et de vérifier que les pages restent cohérentes pour ce qui n'est plus une cible.
L'audit (cours en cache, base en lecture seule, Yahoo) relève cinq problèmes :

1. Les portes de couverture et de trous de cotation étaient mesurées depuis 2000. 26 des 70 variables Yahoo étaient écartées de presque
   tous les instantanés où ces portes tournaient (83 à 94 sur 94 depuis le 01/11), dont Bitcoin, Ether, l'or, EUR/USD et USD/JPY.
   Pour 5 d'entre elles, la porte « cours figés » (4 clôtures identiques) se trompait ou punissait un seul accroc de Yahoo.
2. MTF=F n'est plus publié depuis le 26/12/2025, mais un run l'a entraîné le 29/10/2026. La porte « fin figée » se mesure par rapport à
   la dernière date de la cible elle-même.
3. La classe crypto comptait 14 cibles, et un seuil de 10 ans d'historique bloquait 12 des 13 cryptos majeures.
4. Les séries macro (plus des cibles depuis le 31/10) gardaient des boutons de lancement, des signaux et des verdicts. Le tableau des
   prédictions mêlait les modèles de valeur exacte aux paris directionnels.
5. Aucune variable ne situait une crypto face à son marché, et le pipeline ne mesurait ni la structure du VIX, ni la prime de variance,
   ni le calendrier.

## Décision

**Portes de qualité sur une fenêtre récente.**
- `window_years` (10 pour tout run neuf, `None` sinon) restreint la couverture, les cours figés et les trous de cotation aux 10
  dernières années.
- Les rendements aberrants et la fin figée restent mesurés sur toute la série.
- La porte « cours figés » devient adaptative (`quality.check_frozen_prices_adaptive`). Une suite de clôtures identiques se juge sur la
  part de séances inchangées autour d'elle ; elle n'écarte la série que si elle est improbable et termine la série, ou si de tels gels
  dépassent 1 % de la fenêtre. 10 clôtures identiques ou plus l'écartent toujours. L'ancienne règle (4 clôtures identiques) écartait
  SHY et ^IRX, qui cotaient normalement, et HYG, ^SKEW, ^VXN pour un seul accroc de 4 à 7 jours en 10 ans.
- L'étiquette `:qw10f` entre dans la version point-in-time de l'instantané de données : un instantané construit autrement n'est jamais
  resservi.
- Une cible cotée en semaine ne garde que ses jours ouvrés : une crypto admise comme variable n'ajoute plus de lignes de week-end.

**Un seul vocabulaire pour les non-cibles** (`config/targets.py`).

| Catégorie | Ce que c'est | Liste |
|---|---|---|
| `macro` | séries FRED | — |
| `dead` | série inexploitable (plus publiée, ou historique largement figé) : ni cible ni variable | `D.DEAD_TARGETS` (MTF=F, STLAP.PA, ALI=F, HRC=F) |
| `demoted` | actif retiré des cibles, ajouté à l'univers de variables de chaque autre run | `D.DEMOTED_TARGETS` (BND, ^BSESN, ^IXIC, XLRE, ^SOX, ^VIX9D, ^VVIX, ^VXD, ^SKEW) |
| `retired` | hors du catalogue, avec d'anciens runs | — |

Pour toutes ces catégories :
- la fiche garde l'historique, sans lancement ni signal ;
- la Synthèse garde les p-values dans la famille de Benjamini-Hochberg, sans verdict ;
- le tableau des prédictions et les fonds ne les lisent plus (`is_withdrawn_target`).

Une cible hors catalogue avec des runs a sa page au lieu d'une erreur 404.

**Cryptos.**
- 14 majeures de plus, et un groupe « produits cotés & actions » : futures CME, GBTC, Coinbase, Strategy, MARA, Riot.
- Seuil d'historique de 5 ans pour la classe crypto (`MIN_HISTORY_YEARS_BY_CLASS`), quand le seuil demandé est le défaut.

**Trois familles de variables**, chacune derrière son drapeau :
- **contexte crypto** `<cible>_cctx_*` : Bitcoin, Ether, Nasdaq calculé sur les jours ouvrés, rapport Ether/Bitcoin ;
- **tension croisée** `<cible>_xmkt_*` : log(VIX 9 jours / VIX), prime de variance, écart HY − IG ;
- **calendrier** `<cible>_cal_*`.

Règles communes :
- Les drapeaux sont faux dans le schéma, vrais dans le formulaire.
- Un drapeau inactif sort de l'empreinte de configuration et de la clé du cache de variables (`_inert_feature_flags`). C'est aussi le
  cas du contexte crypto pour une cible hors classe crypto.
- Chaque colonne porte la cible en préfixe et a son résolveur de dépendances : la prédiction du jour reconstruit le pool avec les bonnes
  séries (incident « Training pool columns missing » du 07/11/2026).

## Conséquences

- **Runs existants.** Ils gardent leur empreinte, leurs instantanés et leur cache de variables. Tout run neuf change d'empreinte et
  recalcule ses variables une fois.
- **Golden master.** Inchangé, car il construit sa configuration depuis le schéma.
- **Pool plus riche.** Les runs neufs retrouvent les 26 variables jusque-là écartées. C'est vrai aussi des relances du
  conseiller et des lots, qui passent par le chemin du formulaire (`launch_batches.refit`). Les cryptos et les produits cotés peuvent
  être lancés dès 5 ans d'historique.
- **MTF=F.** Ses 6 champions ne produisent plus de signal suivi. Aucun fonds ne la détenait.
- **Rétrogradations.** Elles changent le comportement des fonds simulés. La sélection du pilote automatique écarte désormais toute
  non-cible (motif `withdrawn`) ; avant, seules les séries FRED l'étaient, et un actif rétrogradé n'aurait quitté les fonds qu'une fois
  ses signaux périmés. Le pilote retire au cycle suivant les règles qui tradaient les 9 actifs ; leurs positions se ferment à
  l'échéance et leur P&L reste (des cours réels). 4 actifs étaient détenus (XLRE, ^VVIX, ^VXD, ^SKEW, 9 détentions).
- **Séries inexploitables.** STLAP.PA, ALI=F et HRC=F rejoignent MTF=F (décision de Léon, 2026-12-04) : leurs modèles ont appris sur
  des cours largement figés. À chaque cycle, le pilote supprime leurs règles avec leurs ordres (`autopilot.purge_dead_target_rules`) :
  leur P&L et leurs frais sortent du fonds, comme pour un modèle remplacé, et le journal du fonds le note sans successeur. Sur la
  vraie base : 7 règles et 4 ordres d'ouverture du 03/12, environ 671 € de frais. Les autres règles et les ordres manuels ne bougent
  pas. Rejouée à chaque cycle, la purge retire aussi ce qu'un autre PC encore à l'ancienne version rapporterait par le partage.
- **Suites.**
  - Contrôle de fraîcheur de la cible au lancement. **Fait** (branche `feat/fraicheur-cibles`) : `ingest()` note la vraie dernière
    cotation de la cible (`attrs["target_last_obs"]`). Un nouveau run, ML ou RL, refuse une cible Yahoo dont la dernière cotation date
    de plus de `max_gap_bdays` jours ouvrés, après un retéléchargement si sa dernière cotation enregistrée était ancienne. La passe live saute ces
    cibles. Les lots de lancement les écartent : leur dernière cotation précède de plus de deux semaines leur dernier téléchargement
    (`checked_at`).
  - Contrôle de qualité de la cible elle-même au lancement. **Fait** (branche `claude/project-thread-hlskvy`) :
    `quality.check_frozen_target` juge les gels de `check_frozen_prices_adaptive` sur les cours rapportés de la cible, dans la même
    fenêtre. Un nouveau run, ML ou RL, refuse la cible (`FrozenTargetError`, cause « Cible aux cours figés » sur /a-faire, sans
    relance) si un gel termine la série ou si les gels cumulés dépassent 1 % de la fenêtre. Une suite longue isolée ne la refuse
    pas, contrairement à une variable : une cible refusée ne s'entraîne plus du tout, et CNY=X (10 clôtures identiques en 2025,
    0,4 % de la fenêtre) reste une cible. Toute cible refusée l'est aussi par la porte des variables. Le verdict est calculé par une
    ingestion qui télécharge et noté sur l'instantané (`target_frozen`) ; un instantané d'avant le contrôle est retéléchargé une fois.
    Reprises, passe live et lots de lancement non concernés. Non mesuré sur le cache réel : HRC=F (seuls ses gels de 10 clôtures ou
    plus comptent, vu ses 20 à 38 % de séances inchangées) pourrait passer la porte ; elle reste dans `D.DEAD_TARGETS`.
  - Table historique des réunions du FOMC.
- **Après fusion.** `patrick serve` et le worker doivent être relancés (code des pages et du pipeline).
