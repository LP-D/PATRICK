# 25 familles de variables (FE1 à FE25) : ajoutent-elles quelque chose ?

**Réponse : non, aucune des 25 n'est prouvée utile.** Les 25 codes sont « sans avantage ». La plus petite p corrigée vaut 0,66.

- Les deux meilleures, `FE14` (échéances et rebalancement, +0,0041) et `FE24` (temps depuis événement, +0,0057), ont une p de 0,026 avant correction.
  Sur 25 essais sans aucun effet, on en attend 0,6 sous ce seuil : en voir deux ne prouve rien.
- `FE17` (−0,0096), `FE25` (−0,0089) et `FE23` (−0,0053) ont un intervalle à 95 % entièrement négatif. Leur borne à 99,8 % reste juste au-dessus de zéro :
  selon la règle fixée d'avance, elles sont « sans avantage » et non « écartées ».
- Le témoin, quatre colonnes de bruit, donne −0,0043, avec un intervalle qui contient zéro : l'ordre de grandeur de la plupart des écarts mesurés.

**Ce que la mesure ne dit pas.** Sur ces 12 cibles la référence elle-même ne prévoit presque rien (AUC de 0,44 à 0,54). Avec l'erreur type médiane, un
gain n'est détecté quatre fois sur cinq qu'à partir d'environ 0,009 d'AUC : un effet plus petit a pu passer inaperçu. Le résultat vaut pour des modèles simples, la direction à 5 et
20 séances et des actifs surtout très liquides. Il ne dit rien de la volatilité, que `FE8`, `FE18` à `FE21` et `FE23` décrivent plus naturellement que la direction.

## Décision (proposée, Léon décide)

1. **Gardé : rien.** Aucun gain d'AUC ne résiste à la correction pour 25 essais (plus petite p de Holm : 0,66).
2. **Sans avantage : les 25 codes.** Leur code n'entre pas dans `features/` ; il reste dans l'historique au commit `a4daa84f81`.
3. **À brancher : rien.** Le registre des familles, le cache et la purge du CPCV ne changent pas.

### Conséquences

- Aucun run, champion, signal ou fonds ne change.
- Ne pas reproposer ces familles pour la direction à 5 ou 20 séances sans élément nouveau. `FE14` et `FE24`, les deux meilleures, ne pourraient être rejugées que
  sur d'autres cibles que ces 12, en les comptant comme deux essais : les reprendre ici reviendrait à choisir sur le résultat.
- La mesure ne détecte bien que des gains d'environ 0,009 d'AUC. « Sans avantage » veut dire « pas de preuve d'un gain », pas « preuve de l'absence d'un gain ».

## Résultats

Écart d'AUC = « référence + famille » moins « référence », logistique. « Cas positifs » : couples cible × horizon où l'écart est positif. `FE10` à `FE12` couvrent dix
cibles, les deux devises n'ayant pas de volume. La colonne LightGBM est descriptive.

| Code | Famille | Écart d'AUC | IC 95 % | h5 | h20 | Cas positifs | p | p de Holm | LightGBM | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| FE1 | Plus haut de 52 semaines, ancienneté | +0,0010 | [−0,0021 ; +0,0040] | +0,0006 | +0,0013 | 10/24 | 0,266 | 1,00 | −0,0022 | sans avantage |
| FE2 | Momentum résiduel | −0,0023 | [−0,0054 ; +0,0009] | −0,0016 | −0,0029 | 9/24 | 0,919 | 1,00 | −0,0042 | sans avantage |
| FE3 | Continuité de l'information | −0,0003 | [−0,0048 ; +0,0041] | −0,0021 | +0,0015 | 8/24 | 0,557 | 1,00 | −0,0026 | sans avantage |
| FE4 | Accélération du momentum | −0,0009 | [−0,0046 ; +0,0028] | +0,0001 | −0,0019 | 10/24 | 0,680 | 1,00 | +0,0007 | sans avantage |
| FE5 | Effet MAX | +0,0002 | [−0,0015 ; +0,0020] | −0,0005 | +0,0009 | 11/24 | 0,399 | 1,00 | +0,0003 | sans avantage |
| FE6 | Bêta de baisse et de hausse | +0,0007 | [−0,0051 ; +0,0065] | −0,0015 | +0,0029 | 13/24 | 0,404 | 1,00 | +0,0010 | sans avantage |
| FE7 | Co-asymétrie | +0,0000 | [−0,0041 ; +0,0041] | −0,0002 | +0,0002 | 9/24 | 0,497 | 1,00 | +0,0012 | sans avantage |
| FE8 | Dépendance de queue | −0,0054 | [−0,0120 ; +0,0013] | −0,0018 | −0,0089 | 10/24 | 0,943 | 1,00 | +0,0049 | sans avantage |
| FE9 | Écarts de Roll, d'Abdi et Ranaldo | +0,0002 | [−0,0043 ; +0,0047] | +0,0018 | −0,0015 | 9/24 | 0,470 | 1,00 | −0,0005 | sans avantage |
| FE10 | Lambda de Kyle | +0,0019 | [−0,0038 ; +0,0077] | +0,0021 | +0,0018 | 10/20 | 0,255 | 1,00 | +0,0024 | sans avantage |
| FE11 | Volume anormal | +0,0013 | [−0,0017 ; +0,0043] | +0,0004 | +0,0022 | 12/20 | 0,198 | 1,00 | −0,0022 | sans avantage |
| FE12 | Accord prix-volume | +0,0004 | [−0,0062 ; +0,0069] | −0,0001 | +0,0009 | 10/20 | 0,453 | 1,00 | −0,0027 | sans avantage |
| FE13 | Même mois | +0,0005 | [−0,0022 ; +0,0032] | +0,0003 | +0,0007 | 12/24 | 0,352 | 1,00 | −0,0001 | sans avantage |
| FE14 | Cycle d'échéance, rebalancement | +0,0041 | [−0,0000 ; +0,0083] | +0,0048 | +0,0034 | 14/24 | 0,026 | 0,66 | +0,0017 | sans avantage |
| FE15 | Avance-retard | +0,0018 | [−0,0016 ; +0,0053] | +0,0051 | −0,0014 | 13/24 | 0,145 | 1,00 | −0,0000 | sans avantage |
| FE16 | Entropie de transfert | −0,0005 | [−0,0084 ; +0,0075] | −0,0029 | +0,0020 | 12/24 | 0,545 | 1,00 | +0,0014 | sans avantage |
| FE17 | Centralité | −0,0096 | [−0,0161 ; −0,0032] | −0,0060 | −0,0133 | 4/24 | 0,998 | 1,00 | +0,0007 | sans avantage |
| FE18 | Ratio d'absorption | −0,0033 | [−0,0156 ; +0,0089] | −0,0036 | −0,0031 | 6/24 | 0,704 | 1,00 | −0,0067 | sans avantage |
| FE19 | Turbulence | −0,0005 | [−0,0048 ; +0,0039] | −0,0004 | −0,0006 | 13/24 | 0,587 | 1,00 | −0,0004 | sans avantage |
| FE20 | Rugosité de la volatilité | −0,0015 | [−0,0066 ; +0,0035] | −0,0024 | −0,0007 | 8/24 | 0,723 | 1,00 | −0,0039 | sans avantage |
| FE21 | Volatilité de la volatilité, levier | −0,0016 | [−0,0091 ; +0,0058] | −0,0024 | −0,0009 | 8/24 | 0,667 | 1,00 | −0,0011 | sans avantage |
| FE22 | Signature de chemin | +0,0029 | [−0,0022 ; +0,0079] | +0,0057 | +0,0001 | 15/24 | 0,131 | 1,00 | +0,0003 | sans avantage |
| FE23 | Homologie persistante | −0,0053 | [−0,0093 ; −0,0013] | −0,0034 | −0,0072 | 3/24 | 0,995 | 1,00 | −0,0036 | sans avantage |
| FE24 | Temps depuis événement | +0,0057 | [−0,0001 ; +0,0115] | +0,0034 | +0,0080 | 12/24 | 0,026 | 0,66 | +0,0042 | sans avantage |
| FE25 | Neutralisation | −0,0088 | [−0,0165 ; −0,0012] | −0,0080 | −0,0097 | 3/24 | 0,988 | 1,00 | −0,0061 | sans avantage |
| bruit | Témoin : quatre colonnes de bruit | −0,0043 | [−0,0098 ; +0,0013] | −0,0003 | −0,0082 | 10/24 | 0,933 | — | −0,0006 | — |

AUC de la référence (logistique, h5 / h20) : AAPL 0,506 / 0,528 ; BTC-USD 0,483 / 0,442 ; CL=F 0,498 / 0,512 ; EURUSD 0,473 / 0,457 ; GC=F 0,521 / 0,511 ;
HYG 0,526 / 0,511 ; JPM 0,504 / 0,536 ; MC.PA 0,481 / 0,477 ; TLT 0,527 / 0,523 ; USDJPY 0,486 / 0,470 ; ^FCHI 0,487 / 0,493 ; ^GSPC 0,492 / 0,489.

## Code et preuves d'absence de fuite

La règle 4 des 200 idées ne garde pas le code d'une idée sans avantage. Modules, tests et script de mesure sont donc retirés de l'arbre, mais restent dans
l'historique au commit `a4daa84f81`. Pour les relire ou refaire la mesure :

    git worktree add --detach ../PATRICK-variables a4daa84f81

À ce commit, les 46 tests passent. Chaque famille a été recalculée après suppression de tout ce qui suit t (même valeur en t), et presque toutes en ne gardant que la
profondeur déclarée ci-dessous ; `FE13` n'a que le premier contrôle, et `FE15` est contrôlée en abîmant toutes les données d'après l'entraînement (mêmes meneurs choisis).
Chacune a aussi au moins un test à réponse connue (valeur calculée à la main ou paramètre simulé retrouvé).

| Code | Module (au commit) | Profondeur, en barres | Déjà dans PATRICK ? |
|---|---|---|---|
| FE1 | `momentum_shape.py` | 252 | voisins : `lc_rangepos_252d`, `lc_dd_ath` |
| FE2 | `market_link.py` | 756 | non |
| FE3 | `momentum_shape.py` | 253 | non |
| FE4 | `momentum_shape.py` | 253 | non |
| FE5 | `momentum_shape.py` | 22 | non |
| FE6 | `market_link.py` | 252 | bêta total dans `equity_context` |
| FE7 | `market_link.py` | 252 | non |
| FE8 | `market_link.py` | 504 | étude dans `exploration/`, pas de variable |
| FE9 | `daily_liquidity.py` | 65 | non |
| FE10 | `daily_liquidity.py` | 315 | non (Amihud existe) |
| FE11 | `daily_liquidity.py` | 827 | non |
| FE12 | `daily_liquidity.py` | 126 | non |
| FE13 | `cycle_timing.py` | 3660 | non |
| FE14 | `cycle_timing.py` | 24 | en partie dans `calendar` ; seul le complément est mesuré |
| FE15 | `market_network.py` | 5 | non |
| FE16 | `market_network.py` | 253 | non |
| FE17 | `market_network.py` | 378 | non |
| FE18 | `market_network.py` | 504 | non |
| FE19 | `market_network.py` | 509 | non |
| FE20 | `vol_texture.py` | 262 | `rolling_hurst` porte sur le cours |
| FE21 | `vol_texture.py` | 259 | non |
| FE22 | `path_signature.py` | 43 | non |
| FE23 | `path_topology.py` | 312 | non |
| FE24 | `cycle_timing.py` | 1008 | non |
| FE25 | `neutralize.py` | 252 | non |

La profondeur de `FE25` s'ajoute à celle de la variable neutralisée. Celle de `FE13` (dix ans) élargirait d'autant la purge du CPCV (`lookback.py`).

**Fuite relevée dans le pipeline actuel, à corriger à part.** Une barre Yahoo `=X` datée d porte le cours du début de la journée d (ADR 0007) : son plus haut et son
plus bas ne sont pas encore connus à cette ligne. Ici ils sont retardés d'un jour. Mais `pipeline/engine.py` aligne l'OHLC de la cible sans ce retard et le donne à
`technical.ohlc_vol_features`. Mesuré de 2010 à septembre 2025 :

| Série | Corrélation étendue(d), \|rendement d+1\| | Corrélation (milieu − clôture)(d), rendement d+1 |
|---|---|---|
| EURUSD=X | 0,28 | 0,37 |
| USDJPY=X | 0,66 | 0,77 |
| GBPUSD=X | 0,18 | 0,28 |
| ^GSPC | 0,47 | 0,14 |
| GC=F | 0,19 | 0,07 |

La barre d contient donc le mouvement de d à d+1 pour le change. Les volatilités haut/bas ne donnent pas directement le sens de ce mouvement : l'effet sur les runs de
change enregistrés n'a pas été mesuré.

## Écarts au protocole

- L'entraînement commence à la 253e barre, pour que les fenêtres d'un an soient remplies.
- Le calcul de l'AUC par tirage a été réécrit pour aller plus vite, avant d'avoir vu un seul résultat ; il redonne `roc_auc_score` pondéré à la précision machine.
- Les modèles ne sont pas réajustés à chaque tirage : les intervalles ignorent l'incertitude de l'entraînement et sont donc un peu trop étroits.

## Protocole, fixé et commité avant la première mesure

- **Cibles (12)** : `^GSPC`, `^FCHI`, `AAPL`, `JPM`, `MC.PA`, `EURUSD=X`, `USDJPY=X`, `GC=F`, `CL=F`, `TLT`, `HYG`, `BTC-USD`.
- **Contexte** (marché, réseau, absorption, turbulence) : ces 12 séries et `^GDAXI`, `^FTSE`, `^N225`, `EEM`, `IEF`, `LQD`, `SI=F`, `HG=F`, `GBPUSD=X`
  et les neuf ETF sectoriels `XLK` à `XLB`. Chacune est retardée d'une barre quand sa clôture suit celle de la cible
  (`session_calendar.session_lag_days`, règle 2). Les barres haut/bas/volume d'une cible de change sont retardées d'un jour de plus : la
  barre `=X` datée d porte le cours du début de la journée d, son plus haut n'est donc pas connu à cette ligne.
- **Période** : cours depuis 2000, arrêtés au 30/09/2025. Les 15 derniers mois (la longueur du holdout de PATRICK) ne sont pas lus.
- **Étiquette** : signe du rendement à 5 et 20 séances.
- **Validation** : un pli par année de 2010 à 2025, entraînement sur tout le passé, purge de h séances, au moins 1 000 lignes d'entraînement.
- **Modèle** : régression logistique L2 (`C = 0,01`), variables standardisées sur l'entraînement et bornées à 5 écarts-types, manquants à la médiane
  d'entraînement. Aucun réglage n'est cherché.
- **Référence** : variables techniques, cycles longs et calendrier de PATRICK, calculés sur la cible seule. On mesure « référence + famille » moins « référence ».
- **Statistique principale** : écart d'AUC directionnelle, moyenné sur les cibles couvertes et les deux horizons. Une seule par code, donc 25 essais.
- **Intervalle** : bootstrap par blocs de 60 jours calendaires, mêmes tirages pour toutes les cibles (elles bougent ensemble), 2 000 tirages, modèles non réajustés.
  Intervalle à 95 % et p unilatérale tirée de l'erreur type ; correction de Holm sur 25.
- **Verdict** : *gardé* si p corrigée < 5 % ; *écarté* si la borne haute à 99,8 % (Bonferroni) est sous zéro ou si la famille existe déjà ; *sans avantage* sinon.
- **Descriptif seulement, ne décide de rien** : la même mesure avec un petit LightGBM, et une famille témoin de quatre colonnes de bruit persistant.
