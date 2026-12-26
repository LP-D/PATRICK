# Volatilité, options et séries temporelles : 25 idées mesurées (VO1 à VO25, 2026-12-26)

## Résultat

- **Prévision de volatilité** : sur dix modèles nouveaux, aucun ne bat nettement le HAR à lui seul. Une **combinaison apprise** de quatre prévisions
  simples (HAR, LHAR, GARCH, nuit) le bat : QLIKE -4,4 % sur le panel (13 actifs sur 14), **-2,0 % sur 30 autres actifs tirés au sort** (28 sur 30).
- Les modèles les plus lourds (GARCH réalisé, GAS-t, GARCH-MIDAS, MS-GARCH, volatilité stochastique) sont **pires que le HAR** de 4 à 21 %.
- **Tests et études** : les outils retrouvent ce qu'on leur donne en simulation, mais presque aucun effet réel ne survit à la correction.
- Une série fausse (TTE.PA) donnait à la variance de nuit un avantage illusoire de 3,4 % ; corrigée, il tombe à 0,5 % et n'est plus significatif.

## Verdicts

« Gardé » pour une prévision suit la règle du protocole. Un test est gardé comme outil si sa taille simulée est correcte et s'il trouve l'effet planté ;
cela ne dit pas qu'il a trouvé quelque chose sur les vrais cours.

| Code | Idée | Mesure | Verdict |
|---|---|---|---|
| VO1 | GARCH réalisé | QLIKE +4,4 % contre HAR, 4 actifs sur 14 (-7,0 % contre GARCH) | écarté |
| VO2 | GAS-t | +15,8 %, 0/14 | écarté |
| VO3 | GARCH-MIDAS (production industrielle) | +20,8 %, 0/14 ; pire que le GARCH simple, 0/14 | écarté |
| VO4 | GARCH à changement de régime | +10,4 %, 1/14 ; égal au GARCH (p 0,52) | écarté |
| VO5 | Volatilité stochastique | +19,8 %, 0/14 | écarté |
| VO6 | HAR à semi-variances (SHAR) et à levier (LHAR) | SHAR -0,04 %, 8/14, p 0,07. LHAR : panel -3,1 %, 13/14, p 0,028 ; confirmation -1,4 %, 24/30, p 0,085 | sans avantage seul ; LHAR reste dans la combinaison |
| VO7 | HARQ | -0,1 %, 10/14, p 0,50 | sans avantage |
| VO8 | Volatilité rugueuse | +0,7 %, 7/14 | sans avantage |
| VO9 | Combinaison à poids QLIKE | panel -4,4 %, 13/14, p 0,018 ; confirmation -2,0 %, 28/30, p < 0,001 | **gardé** |
| VO10 | Ensemble de confiance par classe | bon modèle gardé, mauvais écarté en simulation ; tableau plus bas | **gardé** (outil) |
| VO11 | Nuit et séance séparées | panel (10 marchés à séance) -3,0 %, 9/10 ; confirmation +0,3 %, 17/28. En une équation : -0,5 %, 20/28, p 0,30 | sans avantage seul ; la forme à une équation reste dans la combinaison |
| VO12 | HAR et jours d'annonce | prévision -0,003 de QLIKE moyen mais 7/14 ; effet réel : emploi x1,67 sur TLT, x1,54 sur EURUSD | sans avantage en prévision ; mesure d'effet **gardée** (outil) |
| VO13 | Prime de variance | S&P 500 : +0,24 du strike par contrat [0,12 ; 0,33] | **gardé** (outil), pas une stratégie |
| VO14 | Pente du VIX | 2 tests sur 24 sous 5 %, aucun après correction | sans avantage |
| VO15 | Densité neutre au risque | quantiles d'un mélange retrouvés à 2,2 points près au plus | **gardé** (outil, prix simulés seulement) |
| VO16 | Sourire SVI sans arbitrage | erreur 0,06 point de volatilité, 40/40 sans arbitrage | **gardé** (outil, prix simulés seulement) |
| VO17 | Projections locales | couverture 85 à 92 % pour 90 % visés ; aucune réponse après la semaine du choc | **gardé** (outil) |
| VO18 | VAR bayésien | bat le VAR ordinaire (8/8), pas la marche aléatoire (0/8 à une semaine) | sans avantage |
| VO19 | Contagion de Diebold et Yilmaz | indice 36 (rendements) et 53 (variances), plancher de bruit 21 et 30 | **gardé** (outil descriptif) |
| VO20 | Causalité de Granger variable | taille 2,5 %, puissance 90 % ; 0 lien sur 12 après correction | **gardé** (outil) |
| VO21 | Bulles GSADF | taille 3,3 % sous GARCH (18 % avec les seuils d'origine), puissance 100 % ; 0 sur 8 après correction | **gardé** (outil) |
| VO22 | Chocs de Hawkes | bat une fréquence constante, plus rien une fois le HAR retiré (0/6) | sans avantage |
| VO23 | Cointégration à seuil | taille 3 %, puissance 96 % ; 0 paire sur 6 après correction | **gardé** (outil) |
| VO24 | Facteur d'activité | contre AR(1) : meilleur sur la consommation, pire sur l'emploi, indécis sur deux séries | sans avantage |
| VO25 | MIDAS | 1 cas sur 4 bat la moyenne simple (VIX), et le dernier jour du VIX seul fait aussi bien (p 0,16) | sans avantage |

## Décision

**Gardé dans le dépôt, branché nulle part** : aucun champion, signal, fonds ni page ne change.

- `econometrics/vol_combination.py` (VO9, VO10), avec ses ingrédients `realized_measures.py` et `har_extended.py` (LHAR, nuit, effet d'annonce VO12) ;
- `econometrics/variance_premium.py` (VO13), `option_smile.py` (VO15, VO16), `local_projections.py` (VO17), `spillovers.py` (VO19, VO20),
  `bubbles.py` (VO21), `threshold_coint.py` (VO23).

**Retiré** : VO1 à VO5, SHAR, VO7, VO8, l'équation double de VO11, la prévision de VO12, VO14, VO18, VO22, VO24, VO25. Code, tests et études complets au
commit `61d5b63c`, d'où ils se reprennent fichier par fichier.

**Reste à brancher, sur décision de Léon** :

1. Page Économétrie : bulles, cointégration à seuil, causalité variable, projections locales, chacune avec sa p-value corrigée du nombre d'essais.
   Coût : la causalité variable demande plusieurs secondes par paire, donc un calcul à la demande.
2. Prévision de volatilité affichée ou servant à dimensionner une position : remplacer le HAR par la combinaison, option éteinte par défaut.
   Le gain se compte en QLIKE ; son effet sur un fonds n'a pas été mesuré.
3. Contagion : une ligne de contexte, toujours affichée avec son plancher de bruit.
4. Sourire et densité : rien à brancher sans fichier de chaînes d'options.

## Protocole, fixé avant la première mesure

- **Panel** : AAPL, JPM, XOM, MC.PA (actions), XLF, EEM (ETF), CL=F, HG=F (matières), EURUSD=X, USDJPY=X (devises), TLT, LQD (obligations),
  BTC_USD, ETH_USD (crypto). Barres quotidiennes depuis 2005, ou depuis le début de la cotation.
- **Ce qui est prévu** : la variance du lendemain. La vérité approchée est la variance de séance de Garman-Klass plus le carré de l'écart de nuit.
  Une barre sans amplitude (haut = bas) est écartée.
- **Hors échantillon** : 1 000 jours d'apprentissage, fenêtre expansive, réestimation tous les 250 jours (500 pour VO4 et VO5, plus lents).
- **Références** : HAR sur le log de la variance (gagnant des mesures passées) et GARCH(1,1). Un modèle ajusté sur les rendements est ramené à
  l'échelle de la mesure par un rapport de moyennes calculé sur le passé.
- **Jugement** : QLIKE moyen, test de Diebold-Mariano à 10 retards sur l'écart moyen du panel par date, correction de Benjamini-Hochberg sur tous les
  modèles comparés au HAR.
- **Gardé** si l'écart moyen est favorable, si la p-value corrigée est sous 5 % et si au moins deux tiers des actifs s'améliorent. Sinon **sans avantage**.
- Un seul réglage par modèle, aucun choisi sur le résultat.

### Confirmation, fixée après le panel et avant sa propre mesure

Deux choix ont été faits après avoir vu les résultats du panel : ne pas demander VO11 aux marchés cotés en continu, et réduire la combinaison VO9 aux
prévisions qui restent (HAR, LHAR, GARCH, nuit). Ils sont donc jugés sur 30 autres actifs, tirés au sort (graine 0) parmi les marchés à séance du cache
local ayant au moins 5 000 barres depuis 2005 : ni devises, ni crypto, ni indices. Même règle de jugement, une seule exécution. En cas de désaccord avec
le panel, c'est la confirmation qui tranche pour VO6 (LHAR), VO9 et VO11.

## Détail des prévisions

QLIKE moyen du panel, écart au HAR. DM : perte moyenne par date, 10 retards. p corrigée sur les 14 modèles et les 2 combinaisons du premier passage.

| Modèle | Écart | Actifs meilleurs | DM | p corrigée |
|---|---|---|---|---|
| LHAR | -3,1 % | 13/14 | -2,3 | 0,028 |
| nuit et séance, deux équations | -3,0 % | 9/10 | -3,5 | < 0,001 |
| nuit et séance, une équation | -2,8 % | 9/10 | -3,8 | < 0,001 |
| HARQ | -0,1 % | 10/14 | -0,7 | 0,50 |
| SHAR | -0,0 % | 8/14 | -1,8 | 0,07 |
| rugueuse | +0,7 % | 7/14 | 4,1 | < 0,001 |
| GARCH réalisé | +4,4 % | 4/14 | 8,2 | < 0,001 |
| MS-GARCH | +10,4 % | 1/14 | 7,2 | < 0,001 |
| GARCH (référence) | +12,8 % | 0/14 | 9,4 | < 0,001 |
| GARCH-t | +12,7 % | 0/14 | 9,1 | < 0,001 |
| GAS-t | +15,8 % | 0/14 | 10,9 | < 0,001 |
| volatilité stochastique | +19,8 % | 0/14 | 7,9 | < 0,001 |
| GARCH-MIDAS | +20,8 % | 0/14 | 9,1 | < 0,001 |

Le HAR en niveau n'est pas dans le tableau : il a prévu des variances presque nulles sur USDJPY, où son QLIKE explose (95 000).

**Combinaison.** Avec les dix prévisions du départ : -4,2 %, 14/14, p 0,028. Avec les quatre qui restent : -4,4 %, 13/14, p 0,018. La moyenne simple des
quatre fait -3,2 % mais p 0,10 : ici les poids appris servent. Contre le LHAR seul, le gain n'est pas établi (panel -1,3 %, p 0,74 ; confirmation -0,6 %,
p 0,085).

**Confirmation sur 30 autres actifs** (données corrigées) :

| Comparaison | Écart | Actifs meilleurs | DM | p corrigée |
|---|---|---|---|---|
| LHAR contre HAR | -1,4 % | 24/30 | -1,9 | 0,085 |
| nuit, une équation, contre HAR | -0,5 % | 20/28 | -1,0 | 0,30 |
| nuit, deux équations, contre HAR | +0,3 % | 17/28 | 2,3 | 0,049 |
| combinaison contre HAR | -2,0 % | 28/30 | -4,1 | < 0,001 |
| combinaison contre LHAR | -0,6 % | 20/30 | -1,9 | 0,085 |

**Modèles gardés dans l'ensemble de confiance à 90 %**, premier passage : actions, LHAR et sept autres ; ETF, LHAR et nuit ; matières, huit modèles ;
devises, LHAR et HARQ ; obligations, nuit, rugueuse et GARCH réalisé ; crypto, LHAR, HAR en niveau et HARQ. Aucun modèle n'est le meilleur partout.

## Ce qui a changé après avoir vu des résultats

- **Une barre EURUSD** (27/01/2012, plus bas à 0,76) décidait du classement des devises. Une amplitude plus de 30 fois supérieure à la médiane est écartée.
- **VO11** : demandé d'abord à 13 actifs, il perdait de 14,8 % à cause des devises et de la crypto, cotées en continu. La restriction aux marchés à séance
  est venue après ; c'est pourquoi la confirmation tranche, et elle ne le retient pas.
- **TTE.PA**, au premier passage de la confirmation : trois faux sauts d'ouverture de 75 % en 2005 (division mal ajustée) gonflaient l'erreur du HAR. La nuit
  semblait gagner 3,4 % (DM -11,5) et la combinaison 4,3 %. Les écarts d'ouverture suivent désormais la même règle des 30 médianes. La confirmation a
  donc tourné deux fois ; la correction joue contre les candidats. Sans TTE.PA du tout, la combinaison gagne encore 1,7 % (26/29, p 0,007).
- Cette règle écarte aussi, sur les 30 actifs, huit autres séances, dont peut-être de vrais mouvements extrêmes (TIP le 12/03/2020). Le panel n'en perd aucune
  autre que celle d'EURUSD.
- Le tirage de confirmation contient `000001.SS`, un indice sous un code d'action. Laissé tel quel.

## Détail des tests et études

- **Annonces (VO12)** : variance du jour multipliée par 1,67 (TLT), 1,59 (LQD), 1,54 (EURUSD et USDJPY) et 1,33 (JPM) les jours d'emploi ; par 1,21 et 1,33
  (TLT, LQD) les jours d'inflation. La prévision ne gagne que sur les obligations (TLT -2,1 %, LQD -1,2 %) et perd sur la crypto.
- **Prime (VO13)**, en part du strike, contrats de 21 séances sans recouvrement : S&P 500 +0,24 [0,12 ; 0,33], Nasdaq 100 +0,15 [0,02 ; 0,24], or +0,13
  [0,04 ; 0,21], Dow Jones +0,10 [-0,24 ; 0,31], pétrole +0,04 [-0,13 ; 0,17]. Avec un point de volatilité de coût, seul le S&P 500 reste au-dessus de zéro
  (+0,13 [0,01 ; 0,22]), et de +0,03 à +0,15 selon le jour de départ. Pire contrat : -10,7 fois le strike (février 2020), -34,6 fois sur le Dow Jones.
- **Pente du VIX (VO14)** : 560 jours d'inversion, 152 épisodes depuis 2006. Écarts sous 5 % : TLT à 21 jours (p 0,037) et EEM à 63 jours (p 0,049).
- **Options (VO15, VO16)** : quantiles vrais et retrouvés, 1 % : 59,3 et 57,4 ; 5 % : 71,9 et 74,1 ; 50 % : 101,8 et 102,5 ; 95 % : 117,9 et 117,7.
  Aucune chaîne réelle n'a été lue, faute de source gratuite.
- **Projections (VO17)** : 21 couples. Les réponses fortes sont toutes dans la semaine du choc (dollar et EEM : -1,3 %, pétrole et XOM : +1,6 %) ; de la 1re à la 8e
  semaine, plus petite p corrigée 0,23. Le test joint est prudent (taille 2 %).
- **VAR bayésien (VO18)** : erreur de 1,002 à 1,032 fois celle de la marche aléatoire à une semaine, contre 1,04 à 1,13 pour le VAR ordinaire.
- **Contagion (VO19)** : sommet des deux indices le 20/03/2020. Corrélation avec le rendement du S&P 500 des 13 semaines suivantes : 0,20 et 0,27, sur une
  quatre-vingtaine de blocs indépendants ; décrit, non testé comme signal.
- **Causalité (VO20)** : plus petite p, pétrole vers TLT, 0,030, soit 0,36 corrigée.
- **Bulles (VO21)** : or p 0,008, bitcoin et NVDA p 0,020, soit 0,053 corrigées pour les trois : juste au-dessus du seuil.
- **Hawkes (VO22)** : log-score amélioré sur les chocs bruts (5 actifs sur 6 sous 5 %), aucun sur les chocs relatifs au HAR. Les chocs groupés sont la
  volatilité déjà prévue.
- **Seuil (VO23)** : raffinage essence et brut p 0,025, soit 0,15 corrigée.
- **Facteur (VO24)** : consommation, erreur 0,40 contre 0,50 (p corrigée 0,002) ; emploi, 0,198 contre 0,142, donc pire (p corrigée 0,002). Valeurs actuelles
  révisées, avec les vraies dates de publication : pseudo temps réel.
- **MIDAS (VO25)** : variance mensuelle du S&P 500 par le VIX, erreur 0,705 contre 0,781 pour la moyenne simple (p corrigée 0,014) et 0,700 pour le dernier jour.

## Déjà présent dans PATRICK avant ce lot

- `features/spike.particle_filter_vol` : filtre particulaire à paramètres fixes (VO5 estimait les siens).
- `fund/vol_forecast.implied_vs_forecast` : niveau de la prime de variance (VO13 mesure son rendement).
- `earnings/studies/vol_liq.b_har_event` : HAR et annonces de résultats (VO12 ne couvre que la macro).
- `exploration/studies.granger*` et `econometrics/multivariate.py` : causalité fixe et cointégration linéaire.
- `forecast_eval.compare_forecasts` : ensemble de confiance série par série (VO10 le fait par classe).

## Limites

- Pas de barres intrajournalières : la variance réalisée est remplacée par une mesure d'amplitude. VO1, VO6, VO7 et VO8 ont été conçus pour de l'intrajournalier et
  pourraient mieux faire avec ces données.
- Volatilité rugueuse : la formule intégrale d'origine, appliquée à des points quotidiens, poussait H à 0,01 pour un vrai H de 0,15. Le prédicteur exact à
  temps discret a été utilisé.
- La DM par date suppose un écart moyen stable ; quelques jours de krach pèsent lourd dans le QLIKE.
- Reproduire : `scripts/quant5_mesures.py` (`forecasts`, `compare`, `confirm`) et `scripts/quant5_etudes.py ETUDE`. Les modèles retirés demandent le commit cité.
