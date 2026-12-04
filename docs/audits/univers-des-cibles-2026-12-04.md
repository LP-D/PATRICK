# Univers des cibles : analyse du 2026-12-04

Question posée par Léon : quelles cibles ont le plus de sens à modéliser (pas celles qui ont les meilleurs signaux), quelles catégories
étoffer (crypto d'abord), quelles variables d'entraînement ajouter, et les pages restent-elles cohérentes pour ce qui n'est plus une cible
(séries macro surtout) ? Décision et code : [ADR 0035](../adr/0035-univers-des-cibles-variables-de-contexte.md).

Ce document classe des séries pour la modélisation. Ce n'est pas un conseil d'investissement.

## Sources et méthode

- **Cours** : cache local `D:\PATRICK DATA\cache` (fichiers `series_<symbole>_*.parquet`), tous les fichiers d'un symbole fusionnés (le
  plus récent l'emporte). Une première passe ne lisait que le fichier le plus ancien : ^GSPC y paraissait arrêté en 1999. Corrigé avant
  toute conclusion.
- **Usage** : base `~/.patrick/patrick.db` ouverte en lecture seule le 2026-12-03 (runs terminés, champions, problèmes de qualité depuis
  le 01/11, positions des 56 stratégies de fonds simulés actives).
- **Vérification fournisseur** : Yahoo interrogé le 2026-12-04 pour MTF=F et MSTR.
- **Critères**, dans cet ordre :
  1. *négociable* : un instrument qu'un particulier peut acheter (action, ETF, future) plutôt qu'un indice calculé ;
  2. *exposition distincte* : corrélation des rendements journaliers sur 5 ans (jours ouvrés). Deux séries au-dessus de 0,98 décrivent
     le même risque : en modéliser deux double le travail et le nombre de tests sans rien apprendre de plus ;
  3. *qualité* : part des jours ouvrés cotés sur 5 ans, plus longue suite de cours identiques, dernière cotation ;
  4. *historique* : 10 ans exigés par défaut, 5 ans pour la classe crypto ;
  5. *usage* : runs, champions et positions des fonds. Ça ne compte pas dans le jugement, mais ça mesure ce que coûterait un changement.

509 cibles au catalogue, 486 avec des cours en cache. Les 23 sans cache sont les 14 cryptos et 2 futures CME ajoutés ce jour, plus 7
symboles jamais lancés.

## Constats

### 1. L'univers est sain dans l'ensemble

- Historique médian : 26,9 ans (actions, indices, ETF).
- Sur 5 ans, un seul symbole coté en semaine a moins de 90 % des jours ouvrés renseignés : MTF=F.
- Seuls 4 symboles ont une suite d'au moins 5 cours identiques :

| Symbole | Plus longue suite de cours identiques (5 ans) |
|---|---|
| HRC=F | 8 |
| CNY=X | 9 |
| ^VXD | 5 |
| ATO.PA | 5 |

- Les actions asiatiques n'ont aucun doublon local/ADR (certificat américain d'une action étrangère). La plus forte corrélation est
  Samsung–KOSPI, 0,88.

### 2. Une cible morte, entraînée quand même

**MTF=F** (charbon, Rotterdam) n'a plus aucune cotation chez Yahoo depuis le **26/12/2025** (vérifié le 2026-12-04). Un run l'a pourtant
entraîné le 29/10/2026, et elle compte 6 champions.

Cause : la porte « fin de série figée » (`data/quality.check_stale_tail`) mesure chaque série par rapport à `requested_end`. Or
`data/ingest.py` fixe `requested_end` à la dernière date *de la cible elle-même*. Une cible morte ne paraît donc jamais figée, et les
variables sont coupées à sa date.

Traitement : MTF=F passe dans `D.DEAD_TARGETS`, ni cible ni variable. Aucun fonds ne la détient. **Reste à faire** : un contrôle de
fraîcheur de la cible au lancement, en comparant sa dernière cotation à la date du jour.

### 3. Les portes de qualité écartaient les variables récentes

Mesurées sur tout l'historique depuis 2000, la couverture et les trous de cotation écartaient du pool de variables toute série commencée
après ~2004, ou ayant connu un trou ancien. Depuis le 01/11, les portes Yahoo ont tourné dans 94 instantanés de données : 26 des 70
variables Yahoo de l'univers y ont été écartées 83 à 94 fois, dont BTC-USD, ETH-USD, GLD, EUR/USD, USD/JPY, Brent et l'Euro Stoxx 50.

Avec une fenêtre de 10 ans (`DataQualityConfig.window_years`, runs neufs seulement) :

- **21 de ces 26 séries reviennent** (mesuré sur le cache, mêmes fonctions de contrôle) ;
- les 5 autres (HYG, SHY, ^IRX, ^SKEW et ^VXN) tombaient sur la porte « cours figés » : 4 clôtures identiques à la suite suffisaient.

| Série | Clôtures identiques | Quand | Séances inchangées sur 10 ans | Lecture |
|---|---|---|---|---|
| HYG | 4 | janvier 2026 | 1,2 % | accroc Yahoo |
| SHY | 5 | août 2021 | 7,7 % | normal (ETF obligataire court, peu volatil) |
| ^IRX | 7 | octobre 2021, à 0,05 | 12 % | normal (taux à zéro) |
| ^SKEW | 5 | décembre 2023 | 2,7 % | accroc Yahoo |
| ^VXN | 7 | février 2017 | 0,7 % | accroc Yahoo |

La porte se trompait pour SHY et ^IRX, et un seul accroc de quelques jours en 10 ans écartait HYG, ^SKEW et ^VXN alors qu'il ne pèse
presque rien sur les variables. Les runs neufs utilisent une porte adaptative (`quality.check_frozen_prices_adaptive`) :

- une suite de k clôtures identiques se juge sur la part p0 de séances inchangées autour d'elle (± 126 séances) : c'est un gel si
  252·p0^(k−1) < 0,01, c'est-à-dire si le hasard ne la produirait pas une fois par siècle ;
- un gel écarte la série s'il la termine, ou si les gels cumulés dépassent 1 % de la fenêtre ;
- 10 clôtures identiques ou plus (le seuil des trous de cotation) écartent toujours la série, même peu liquide.

Sur les 509 séries Yahoo du cache (cibles et variables), l'ancienne règle en signalait 32 sur 10 ans, la nouvelle 4 : HRC=F, ALI=F,
CNY=X et STLAP.PA. Elle ne fait que relâcher l'ancienne règle. **Les 26 variables écartées reviennent toutes.**

Ces 4 séries sont des **cibles**, et la porte ne contrôle que les variables : la cible d'un run n'est jamais vérifiée. Trois d'entre
elles entraînent donc leurs modèles sur des cours largement figés (cache Yahoo, base en lecture seule, 2026-12-04) :

| Cible | Ce que montrent les cours | Runs / champions | Stratégies qui la détiennent |
|---|---|---|---|
| STLAP.PA | 1 600 clôtures identiques (3,31 €) d'octobre 2014 à janvier 2021 : l'historique d'avant la cotation de Stellantis n'est pas le sien ; propre depuis | 8 / 8 | 0 |
| ALI=F | aluminium COMEX : 96 % de séances inchangées en 2018, 53 % en 2019 (jusqu'à 90 clôtures identiques) ; propre depuis 2020 | 15 / 8 | 3 |
| HRC=F | acier, contrat peu liquide : 20 à 38 % de séances inchangées chaque année, 2026 compris ; un pari directionnel y est souvent nul | 17 / 10 | 1 |
| CNY=X | un seul accroc de 10 clôtures identiques (mai-juin 2025), 5,7 % de séances inchangées : rien d'anormal pour une cible | 15 / 6 | 2 |

**Décision de Léon (2026-12-04) : STLAP.PA, ALI=F et HRC=F sont retirées** comme séries inexploitables (`D.DEAD_TARGETS`), et ce
qu'elles ont fait dans les fonds en sort : le pilote automatique supprime leurs règles avec leurs ordres, P&L et frais compris (7 règles,
4 ordres d'ouverture du 03/12, environ 671 € de frais). CNY=X reste une cible.

Les rendements aberrants restent cherchés sur tout l'historique.

Effet de bord corrigé : une fois BTC gardé, une cible cotée en semaine recevait des lignes de samedi et de dimanche. Elles sont retirées
pour les runs neufs ; le mouvement du week-end de la crypto apparaît sur la ligne du lundi.

### 4. La crypto était la catégorie la plus mince

Avant ce changement : 14 cibles, dont 11 jamais lancées. Ajouts vérifiés chez Yahoo :

- **14 cryptos majeures**, toutes avec au moins 5 ans d'historique et une exposition distincte :

| Famille | Cryptos ajoutées |
|---|---|
| Grandes chaînes | Cosmos, Hedera, Near, Algorand, Internet Computer |
| Finance décentralisée | Aave, Uniswap, Lido, Injective |
| Confidentialité | Monero |
| Stockage et calcul | Filecoin, Render |
| Fork historique | Ethereum Classic |
| Mème | Shiba Inu |

- **un groupe « produits cotés & actions »**, qui relie la crypto aux heures de bourse américaines : futures CME Bitcoin et Ether, le fonds
  Grayscale GBTC, Coinbase, Strategy (ex-MicroStrategy) et deux mineurs, MARA et Riot.

Écartés :

| Motif | Symboles |
|---|---|
| Trop récents | Aptos, Sui, Kaspa, POL |
| Plus servi par Yahoo | MATIC |
| Projets en déclin ou migrés | EOS, Dash, Zcash, Maker |
| ETF au comptant de 2024, moins de 750 séances | IBIT, FBTC, ETHA |
| Future à coût de roulement | BITO |

Le seuil d'historique de la classe crypto passe à 5 ans. À 10 ans, 12 des 13 cryptos majeures déjà au catalogue ne pouvaient pas être
lancées, ni aucune des 14 ajoutées (la plus ancienne commence en novembre 2017).

### 5. Ce qui n'est plus une cible restait visible comme une cible

Les séries macro ne sont plus des cibles depuis le 31/10/2026, mais plusieurs pages les traitaient encore comme telles. Corrigé :

- **fiche d'un actif** : bouton de lancement et signaux affichés pour une série macro → bandeau, historique gardé, plus de lancement ni de
  signal ;
- **Synthèse** : verdicts calculés pour les séries macro → p-values gardées dans la famille de Benjamini-Hochberg, mais sans verdict.
  Benjamini-Hochberg est la correction pour tests multiples : retirer ces séries du compte rendrait la correction moins sévère ;
- **tableau des prédictions** : séries macro et modèles de valeur exacte (`__val`) mêlés aux paris directionnels → retirés. Les 2 408
  prédictions « du jour » de séries FRED, figées entre le 1er et le 20/11, n'apparaissent plus. Elles venaient de la passe du jour
  d'avant le correctif du 13/11 (e1bd250, fusionné le 14/11) : le journal des prédictions n'a plus rien enregistré pour une série macro
  depuis le 14/11 à 08:51 (les dates de signal vont jusqu'au 20/11 à cause de l'horizon). Elles restent en base comme historique ;
- **cible hors catalogue avec des runs** (^EVZ, ^AORD, TRI.PA, VIRP.PA) : la page renvoyait une erreur 404 → elle s'affiche, en lecture
  seule.

## Rétrogradations (validées par Léon le 2026-12-04)

Rétrograder un actif le retire des cibles sans le retirer des données. Il quitte le lancement et les signaux suivis, mais garde sa page
et entre dans l'univers de variables de **chaque** autre run (`webapp/forms.universe_excluding`). Les 9 actifs ci-dessous sont dans
`D.DEMOTED_TARGETS` depuis la validation de Léon. Pour les fonds : le pilote automatique retire chaque nuit les règles dont le modèle
n'est plus proposé, et une règle retirée ferme ses positions le lendemain, comme pour les séries macro le 31/10.

À redondance égale, on garde l'instrument négociable, puis le plus long historique. La dernière colonne mesure ce que coûterait le
changement : sur les 56 stratégies de fonds actives, combien détiennent l'actif aujourd'hui et combien l'ont déjà tradé.

| Rétrogradé | Gardé | Corrélation 5 ans | Raison | Stratégies : le détiennent / l'ont tradé |
|---|---|---|---|---|
| BND | AGG | 0,996 | même indice obligataire américain ; AGG a 4 ans d'historique de plus (2003 contre 2007) | 0 / 1 |
| ^BSESN | ^NSEI | 0,993 | le Nifty 50 est la référence des futures et des ETF indiens | 0 / 4 |
| ^IXIC | ^NDX | 0,992 | le Nasdaq-100 se traite (QQQ, futures NQ), le Composite non ; reste variable et référence du contexte crypto | 0 / 1 |
| XLRE | VNQ | 0,992 | même immobilier coté américain ; VNQ a 22 ans d'historique contre 11 | 3 / 3 |
| ^SOX | SMH | 0,991 | l'ETF se traite, l'indice non ; reste variable | 0 / 1 |
| ^VIX9D | ^VIX | 0,93 | même indice sur 9 jours au lieu de 30, non négociable ; reste variable et sert la structure du VIX | 0 / 1 |
| ^VVIX | — | 0,89 avec ^VIX3M | volatilité de la volatilité, aucun produit | 3 / 3 |
| ^VXD | ^VIX | 0,64 | volatilité du Dow Jones, aucun produit, cours figés jusqu'à 5 séances | 2 / 3 |
| ^SKEW | — | 0,12 | risque de queue, aucun produit, série bruitée ; reste variable | 1 / 3 |

Au total, 4 de ces actifs sont détenus aujourd'hui (XLRE, ^VVIX, ^VXD, ^SKEW), pour 9 détentions : une stratégie peut en détenir plusieurs.

Non proposés après vérification :

- **Futures agricoles peu liquides** (avoine, riz, jus d'orange, bétail) : leurs données des 5 dernières années sont propres (96 %
  des jours ouvrés renseignés, au plus 2 cours identiques d'affilée). Les signalements « prix figés » et « trou de cotation » de ces
  séries datent d'avant 2016 et tombent avec la fenêtre de 10 ans.
- **FXI et MCHI** (0,985) : deux constructions différentes du marché chinois (50 grandes valeurs contre l'indice large). Proches,
  mais sous le seuil.
- **^FVX et ^TNX** (0,954), **^VIX et ^VIX3M** (0,970) : des maturités différentes, une information distincte sur la courbe.
- **Indices actions mondiaux** : non négociables tels quels, mais chacun a un future ou un ETF qui le réplique de près. Le signal est le
  même.

## Variables ajoutées

Chaque famille est derrière son drapeau : faux pour les runs existants, vrai pour tout run neuf. Toutes sont causales (fenêtres qui se
terminent à la date du jour) et vérifiées par un test qui perturbe le futur.

- **Contexte crypto** (`<cible>_cctx_*`), pour une cible de la classe crypto :
  - rendement relatif, bêta, corrélation, volatilité propre et force relative face au Bitcoin, à l'Ether et au Nasdaq ;
  - le Nasdaq ne cote qu'en semaine, donc sa relation est calculée sur les jours ouvrés seulement. Sinon une crypto qui réagit le samedi
    à une nouvelle que le Nasdaq n'encaisse que le lundi aurait un bêta tiré vers 10/7 au lieu de 2 (cas du test) ;
  - pour les autres cryptos, le rapport Ether/Bitcoin, qui mesure l'appétit pour le risque à l'intérieur du marché crypto.
- **Tension de marché croisée** (`<cible>_xmkt_*`), pour toute cible :
  - log(VIX 9 jours / VIX 30 jours) : au-dessus de 0, la protection immédiate coûte plus cher que celle d'un mois ;
  - prime de variance (VIX moins volatilité réalisée du S&P 500 sur 22 séances), étudiée par Bollerslev, Tauchen et Zhou (2009) ;
  - écart de crédit haut rendement moins catégorie investissement. L'OAS (*option-adjusted spread*) est l'écart de rendement sur les
    emprunts d'État, corrigé des options de remboursement.

  Ce sont des mesures que la découverte automatique d'interactions ne construit pas.
- **Calendrier** (`<cible>_cal_*`) : jour de la semaine, mois, jours ouvrés depuis le début et jusqu'à la fin du mois, tournant de mois
  (Ariel, 1987), semaine d'échéance mensuelle des options.

Non retenus : les rapports cuivre/or, or/argent, Brent−WTI, Russell 2000/S&P 500 et consommation discrétionnaire/biens de base. La
découverte d'interactions (`features/interactions.py`) construit déjà rapports et différences entre les variables les plus importantes.

## Pistes non faites

- **Contrôle de qualité de la cible elle-même** au lancement (cours figés, constat 3) : les trois cas connus sont retirés à la main.
- **Contrôle de fraîcheur de la cible** au lancement (constat 2).
- **Calendrier des réunions du FOMC**, la réunion de politique monétaire de la Fed : FRED n'en publie pas l'historique, et la base ne
  connaît les décisions que depuis mai 2026 (`data/econ_calendar.py`). Une table écrite à la main depuis le site de la Fed rendrait la
  variable reproductible.
- **Données on-chain** (nombre d'adresses actives, puissance de calcul du réseau Bitcoin) et **indice Fear & Greed** des cryptos : de
  nouvelles sources gratuites. Il faudra un horodatage de publication fiable (`features/event_features.py` impose la règle).
- **Cibles sur la volatilité négociable** (ETP VIX à court terme) : souvent inaccessibles depuis un compte européen (règlement PRIIPs).
  À vérifier avant de les ajouter.
