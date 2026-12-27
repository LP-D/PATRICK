# PATRICK : 200 idées quant à implémenter (26/12/2026)

Rédigé à partir de `origin/main` (e538d78f, PR 236). Suite des listes du 04/12 (200), du 23/12 (300) et du 25/12 (70) : ce qui y figure n'est pas reproposé.
Une recherche par mots-clés dans le code a écarté les méthodes déjà présentes ; elle ne prouve pas l'absence, donc **la session qui prend une idée vérifie d'abord**.

**Statut des gains** : aucun n'est démontré. Chaque idée se juge sur une mesure, et un résultat nul s'écrit tel quel.

**Effort** : P (petit), M (moyen), G (grand). Chemins relatifs à `patrick/patrick/`.

**Exclus** : carry de change, bandit de taille, cible de volatilité dans le pipeline, moyenne MCS dans les fonds (ADR 0015 et 0038), RL en masse
(rapport du 25/12), API payante, conseils d'achat ou de vente.

## Règles communes

1. **Vérifier** : si l'idée existe déjà, le noter et passer à la suivante.
2. **Coder dans un module neuf**, avec un test sur données simulées dont la réponse est connue (taille du test, couverture, paramètre retrouvé).
3. **Mesurer** contre la référence en place, hors échantillon et frais compris quand il y a un rendement.
4. **Verdict** : gardé, sans avantage ou écarté. Le code d'une idée sans avantage n'est pas gardé, sauf s'il sert d'outil de mesure.
5. **Brancher seulement ce qui est gardé**, sur option éteinte. Le champion, les signaux et les fonds ne changent pas sans décision de Léon.
6. **Compter les essais** : une mesure qui choisit parmi plusieurs réglages le dit, et ne choisit jamais sur le holdout.

## Lot 1 — Inférence et sélection sans illusion (`validation/`)

| # | Idée | Effort |
|---|---|---|
| VS1 | Test SPA de Hansen (2005) : le meilleur de N essais bat-il la baseline, une fois la recherche prise en compte ? | M |
| VS2 | Romano-Wolf pas à pas : quels essais battent la baseline, sous dépendance quelconque, comparé à BH | M |
| VS3 | Test de fluctuation de Giacomini et Rossi (2010) : à quelles dates le champion a-t-il battu sa baseline ? | M |
| VS4 | Test de rupture de performance entre pli et holdout (forecast breakdown, Giacomini et Rossi 2009) | M |
| VS5 | Clark et West (2007) pour modèles emboîtés : logistique à 5 variables contre la même à 50 | P |
| VS6 | DM à asymptotique « fixed-b » (Kiefer et Vogelsang) : taille du test aux longs horizons, contre HLN | M |
| VS7 | DM par bootstrap sauvage par blocs quand il y a moins de 30 blocs indépendants | M |
| VS8 | Décote du Sharpe de Harvey et Liu (2015) selon le nombre d'essais, à côté du DSR | P |
| VS9 | Probabilité a posteriori qu'un champion ait un vrai talent, avec un a priori tiré de tous les champions | M |
| VS10 | Taux local de fausses découvertes d'Efron : une probabilité par cible, pas seulement un seuil de liste | M |
| VS11 | BH pondéré par un a priori (classe, horizon) fixé sans regarder les p-values testées | P |
| VS12 | FDR hiérarchique : d'abord la cible, puis ses horizons | M |
| VS13 | AUC partielle sur les seuls signaux forts (10 % haut et bas) avec intervalle | P |
| VS14 | Mesure H de Hand, là où l'AUC compare des modèles avec des coûts implicites différents | P |
| VS15 | Kappa pondéré ordinal sur les 4 classes, avec intervalle par blocs | P |
| VS16 | Test d'équivalence (TOST) du duel : dire « équivalents » au lieu de « pas de différence prouvée » | P |
| VS17 | Dépense d'alpha (O'Brien et Fleming) pour les relectures successives du résultat réel | M |
| VS18 | Méta-analyse à effets aléatoires des écarts d'AUC par classe d'actifs : effet moyen et hétérogénéité | M |
| VS19 | Holdout réutilisable (Thresholdout, Dwork et al. 2015) simulé sur l'historique des lectures du registre | G |
| VS20 | Borne de Rademacher sur la famille d'essais, comparée au PBO et au DSR | M |
| VS21 | Pente de dégradation et probabilité de perte tirées des partitions CSCV déjà calculées | P |
| VS22 | Longueur de bloc automatique (Politis et White 2004, corrigée 2009), comparée au `max(h, 5)` actuel | P |
| VS23 | Taille effective d'échantillon mesurée sur les pertes, comparée à n / h | P |
| VS24 | Martingales conformes : alarme quand les données récentes ne sont plus échangeables avec l'entraînement | M |
| VS25 | Contrôles négatifs : cibles sans lien possible avec les variables, passées dans la même chaîne de tests | M |

## Lot 2 — Prévision probabiliste, calibration et combinaison (`models/`, `validation/`)

| # | Idée | Effort |
|---|---|---|
| PC1 | Diagramme de fiabilité CORP (Dimitriadis, Gneiting et Jordan 2021), sans choix de tranches | M |
| PC2 | Décomposition CORP du Brier et de la log-loss : mauvaise calibration, discrimination, incertitude | P |
| PC3 | Calibration bêta (Kull et al. 2017) contre température et Venn-Abers | P |
| PC4 | Calibration de Dirichlet pour les 4 classes | M |
| PC5 | Calibration par spline monotone régularisée | M |
| PC6 | Recalibration glissante en réel, à partir des seuls signaux déjà dénoués | M |
| PC7 | Calibration groupée par classe d'actifs, rétrécie vers le groupe quand l'actif a peu de données | M |
| PC8 | Calibration conditionnelle au régime de volatilité, avec repli si le régime est trop court | M |
| PC9 | Correction du décalage de fréquence des classes (Saerens et al. 2002) entre entraînement et présent | M |
| PC10 | Mélange linéaire étalé par une loi bêta (Ranjan et Gneiting 2010) | M |
| PC11 | Mélange logarithmique des probabilités, comparé à la moyenne simple | P |
| PC12 | Poids de combinaison par agrégation d'experts (Hedge, AdaHedge) mis à jour en ligne | M |
| PC13 | Experts « dormants » : agrégation quand tous les modèles ne prédisent pas chaque jour | M |
| PC14 | Combinaison rétrécie vers l'équipondération (énigme de la combinaison de prévisions) | P |
| PC15 | Poids par score passé avec oubli exponentiel, facteur d'oubli choisi sur le passé seulement | P |
| PC16 | Extrémisation des probabilités moyennes (Satopää et al. 2014) | P |
| PC17 | Combinaison entre horizons : le modèle à 5 jours aide-t-il celui à 20 jours ? | M |
| PC18 | Cohérence entre horizons et entre indice et composants par réconciliation (MinT) | G |
| PC19 | Conforme adaptatif (Gibbs et Candès 2021) : couverture tenue malgré la dérive | M |
| PC20 | Régression quantile conforme (CQR) pour l'objectif « valeur exacte » | M |
| PC21 | Contrôleur conforme de type PID (Angelopoulos et al. 2023), contre le conforme adaptatif | M |
| PC22 | Test PIT de Berkowitz et Knüppel pour les prévisions de densité | M |
| PC23 | CRPS pondéré sur les queues (Gneiting et Ranjan 2011) | P |
| PC24 | Score de Brier pondéré par l'ampleur du mouvement : se tromper un jour calme coûte peu | P |
| PC25 | Courbe risque-couverture de l'abstention : précision gardée selon la part de signaux refusés | P |

## Lot 3 — Nouvelles variables, sans regard vers l'avant (`features/`)

| # | Idée | Effort |
|---|---|---|
| FE1 | Distance au plus haut de 52 semaines et ancienneté de ce plus haut (George et Hwang 2004) | P |
| FE2 | Momentum résiduel, après retrait du marché et du secteur (Blitz et al. 2011) | M |
| FE3 | Continuité de l'information : même gain en petits pas ou en quelques sauts (« frog in the pan ») | P |
| FE4 | Accélération du momentum : courbure de la tendance | P |
| FE5 | Effet MAX : plus forte hausse quotidienne du mois | P |
| FE6 | Bêta à la baisse et bêta à la hausse, séparés | P |
| FE7 | Co-asymétrie avec le marché (Harvey et Siddique 2000) | P |
| FE8 | Dépendance de queue avec l'indice, estimée sur fenêtre passée | M |
| FE9 | Spread de Roll et spread d'Abdi et Ranaldo (2017), à partir des cours quotidiens | P |
| FE10 | Lambda de Kyle approché par volume signé en barres quotidiennes | M |
| FE11 | Volume anormal expliqué : volume du jour contre son modèle saisonnier | M |
| FE12 | Accord prix-volume : part de la hausse portée par des jours de fort volume | P |
| FE13 | Saisonnalité de même mois (Heston et Sadka 2008) | P |
| FE14 | Position dans le cycle des échéances d'options et du rebalancement mensuel | P |
| FE15 | Avance-retard : rendement passé des actifs qui mènent la cible, choisis sur l'entraînement seul | G |
| FE16 | Entropie de transfert entrante depuis les autres classes | M |
| FE17 | Centralité de la cible dans le réseau de corrélations | M |
| FE18 | Ratio d'absorption (Kritzman et al. 2011) : part de variance des premières composantes | P |
| FE19 | Indice de turbulence (distance de Mahalanobis des rendements entre actifs) | P |
| FE20 | Rugosité de la volatilité : exposant de Hurst du log de la volatilité (Gatheral et al. 2018) | M |
| FE21 | Volatilité de la volatilité et corrélation rendement-volatilité (effet de levier) glissantes | P |
| FE22 | Signature de chemin tronquée (rough paths) sur prix et volume | M |
| FE23 | Homologie persistante : norme du paysage sur fenêtre glissante, comme alerte de crise | G |
| FE24 | Variables de temps depuis événement : dernier choc, dernier croisement, dernier record | P |
| FE25 | Neutralisation des variables : résidu de chaque variable après retrait des facteurs communs | M |

## Lot 4 — Modèles et apprentissage (`models/`)

| # | Idée | Effort |
|---|---|---|
| ML1 | ExtraTrees comme référence rapide face à RandomForest | P |
| ML2 | Forêt à fractions honnêtes (échantillons séparés pour couper et estimer) | M |
| ML3 | Boosting DART dans LightGBM, contre le boosting actuel | P |
| ML4 | Feuilles linéaires dans LightGBM (`linear_tree`) pour les relations proches du linéaire | P |
| ML5 | Boosting probabiliste de type NGBoost pour la valeur exacte | M |
| ML6 | SVM à noyau approché (Nyström) avec probabilités calibrées | M |
| ML7 | Caractéristiques aléatoires et régression ridge (Kelly, Malamud et Zhou 2024) : la complexité aide-t-elle ici ? | M |
| ML8 | Plus proches voisins sur trajectoires normalisées : « quand le marché ressemblait à aujourd'hui » | M |
| ML9 | Régression logistique à coefficients variables dans le temps (filtre à oubli) | M |
| ML10 | Moyenne dynamique de modèles (Raftery et al. 2010) sur de petites logistiques | M |
| ML11 | Régression logistique bayésienne avec a priori horseshoe, approximation rapide | G |
| ML12 | Perte focale pour les classes rares, avec contrôle de la calibration | P |
| ML13 | Lissage des étiquettes proches du seuil de classe | P |
| ML14 | Poids d'exemple selon l'ampleur du rendement, borné, contre les poids d'unicité | P |
| ML15 | Apprentissage positif-incertain : écarter du train les mouvements ambigus | M |
| ML16 | Apprentissage direct de l'ordre (LambdaRank) entre actifs d'une même date | M |
| ML17 | Perte de Sharpe différentiable sur un modèle linéaire, avec coûts | M |
| ML18 | Multi-tâche entre horizons : un tronc commun, une sortie par horizon | M |
| ML19 | Apprentissage par transfert : pré-entraîner sur la classe, ajuster sur l'actif | G |
| ML20 | Group DRO : minimiser la perte du pire régime plutôt que la perte moyenne | M |
| ML21 | Invariance entre époques : garder les variables dont l'effet a le même signe partout | M |
| ML22 | Débruitage d'étiquettes par apprentissage confiant (confident learning) | M |
| ML23 | Mixup temporel : exemples interpolés entre dates proches | P |
| ML24 | Distillation du champion en petit arbre lisible, avec la perte de performance mesurée | M |
| ML25 | Oubli choisi par les données : longueur d'historique optimale par rupture (Pesaran et Timmermann 2007) | M |

## Lot 5 — Volatilité, options et séries temporelles (`econometrics/`)

| # | Idée | Effort |
|---|---|---|
| VO1 | Realized GARCH (Hansen et al. 2012) avec variance de Garman-Klass ou Parkinson comme mesure | M |
| VO2 | GAS à loi de Student (Creal et al. 2013) : volatilité moins sensible aux sauts isolés | M |
| VO3 | GARCH-MIDAS : composante longue de la volatilité portée par la macro mensuelle | G |
| VO4 | GARCH à changement de régime (Haas et al. 2004) | G |
| VO5 | Volatilité stochastique estimée par filtre particulaire, contre GARCH en QLIKE | M |
| VO6 | HAR à semi-variances et à asymétrie (Patton et Sheppard 2015) | P |
| VO7 | HARQ : HAR corrigé de l'erreur de mesure (Bollerslev et al. 2016), adapté aux barres quotidiennes | M |
| VO8 | Prévision de volatilité rugueuse à un seul paramètre (Gatheral et al. 2018) | M |
| VO9 | Combinaison de prévisions de volatilité, poids appris en QLIKE sur le passé | P |
| VO10 | Ensemble de confiance (MCS) sur les modèles de volatilité, par classe d'actifs | P |
| VO11 | Volatilité overnight et de séance modélisées ensemble | M |
| VO12 | Saisonnalité de volatilité autour des annonces macro et de résultats | M |
| VO13 | Prime de risque de variance : rendement d'un swap de variance synthétique sur l'indice, là où l'implicite existe | M |
| VO14 | Pente du VIX comme signal de régime : événements de backwardation et rendements suivants | P |
| VO15 | Densité neutre au risque de Breeden et Litzenberger quand une chaîne d'options est fournie en fichier | M |
| VO16 | Ajustement SVI d'un sourire d'options, avec contrôle d'absence d'arbitrage | M |
| VO17 | Projections locales de Jordà : réponse d'un actif à un choc de taux, de pétrole ou de dollar | M |
| VO18 | VAR bayésien à a priori de Minnesota, prévision contre marche aléatoire | M |
| VO19 | Indice de contagion de Diebold et Yilmaz (2012) entre classes, en fenêtre glissante | M |
| VO20 | Causalité de Granger variable dans le temps (Shi, Phillips et Hurn 2018) | M |
| VO21 | Test de bulle GSADF (Phillips, Shi et Yu 2015) et datation des épisodes | M |
| VO22 | Intensité de Hawkes sur les jours de choc : regroupement des sauts | M |
| VO23 | Cointégration à seuil : retour à l'équilibre seulement au-delà d'un écart | M |
| VO24 | Facteur dynamique (filtre de Kalman) pour une activité économique du jour à partir des séries FRED datées | G |
| VO25 | Régression MIDAS : variables quotidiennes pour une cible mensuelle, contre l'agrégation simple | M |

## Lot 6 — Mesure du risque (`analysis/`)

| # | Idée | Effort |
|---|---|---|
| RM1 | VaR et perte extrême par valeurs extrêmes conditionnelles (McNeil et Frey 2000) | M |
| RM2 | Choix du seuil de la loi de Pareto par test automatique (Bader et al. 2018) | M |
| RM3 | CAViaR (Engle et Manganelli 2004) : le quantile modélisé directement | M |
| RM4 | VaR et perte extrême conjointes par score de Fissler et Ziegel (Patton, Ziegel et Chen 2019) | G |
| RM5 | Comparaison des modèles de risque par score de Fissler et Ziegel et test DM | P |
| RM6 | Test de quantile dynamique d'Engle et Manganelli, en plus de Christoffersen | P |
| RM7 | Backtest multi-quantiles (Kratz, Lok et McNeil 2018) | P |
| RM8 | Expectiles comme mesure de risque cohérente et jugeable | P |
| RM9 | CoVaR : risque du portefeuille quand une ligne est en détresse | M |
| RM10 | Perte marginale attendue de chaque ligne quand le marché chute de plus de 2 % | P |
| RM11 | VaR à facteurs : risque commun et risque propre séparés | M |
| RM12 | Simulation par copule en vigne avec marges GARCH, contre la simulation historique | G |
| RM13 | Scénarios conditionnels gaussiens : « si le taux à 10 ans prend 1 point », le reste suit | M |
| RM14 | Test de résistance inverse : plus petit choc plausible qui fait perdre 20 % | M |
| RM15 | Scénarios de crise transposés aux titres sans historique, par leurs facteurs | M |
| RM16 | Vues sur les scénarios par pooling d'entropie (Meucci 2008) | M |
| RM17 | Risque de repli : distribution du repli maximal à un an, conditionnelle à la volatilité du jour | M |
| RM18 | Repli maximal attendu théorique (Magdon-Ismail) contre l'observé : la stratégie est-elle anormale ? | P |
| RM19 | Durée sous l'eau : probabilité de n'avoir pas récupéré après N mois | P |
| RM20 | Matrice de corrélation débruitée (Marchenko-Pastur) et stabilité des contributions au risque | M |
| RM21 | Rétrécissement non linéaire de Ledoit et Wolf (2020) contre le rétrécissement linéaire actuel | M |
| RM22 | Corrélations corrigées des clôtures non simultanées entre places | M |
| RM23 | Risque de change isolé : part du risque due aux devises et effet d'une couverture | M |
| RM24 | Risque de concentration cachée : regroupement des lignes par exposition commune | P |
| RM25 | Incertitude du modèle : fourchette des VaR de tous les modèles non rejetés | P |

## Lot 7 — Allocation, taux et obligations (`placements/`, `wealth/bonds.py` en lecture)

| # | Idée | Effort |
|---|---|---|
| AL1 | Optimisation par grappes imbriquées (NCO, López de Prado 2019) contre HRP | M |
| AL2 | HERC : parité de risque hiérarchique à contributions égales | M |
| AL3 | Budget de risque par facteur plutôt que par titre | M |
| AL4 | Portefeuille à queue minimale (CVaR de Rockafellar et Uryasev) par programmation linéaire | M |
| AL5 | Optimisation robuste en distribution (boule de Wasserstein) | G |
| AL6 | Bootstrap de la composition : bandes de poids et part stable de chaque ligne | P |
| AL7 | Combinaison de portefeuilles de Kan et Zhou (2007) : tangent, variance minimale et sans risque | P |
| AL8 | Test de l'équipondération : une méthode la bat-elle hors échantillon, frais compris ? (DeMiguel et al. 2009) | M |
| AL9 | Portefeuille à volatilité gérée (Moreira et Muir 2017) appliqué aux enveloppes, avec coûts réels | M |
| AL10 | Pénalité de rotation (norme L1) dans l'optimisation, réglée sur le passé seulement | M |
| AL11 | Rééquilibrage par bande contre calendrier : fréquence, coûts et écart à la cible | P |
| AL12 | Rééquilibrage par les seuls versements, sans vente ni impôt | P |
| AL13 | Placement des actifs entre PEA, CTO et assurance-vie selon la fiscalité de chacun | M |
| AL14 | Kelly fractionnaire à paramètres incertains : fraction qui maximise la croissance prudente | M |
| AL15 | Portefeuille universel de Cover et gradient exponentiel, contre conserver sans rien faire | M |
| AL16 | Assurance de portefeuille à coussin (CPPI) et version à plancher de repli | M |
| AL17 | Trajectoire d'allocation selon l'horizon : règle d'âge, règle fixe et règle à garde-fous | M |
| AL18 | Règles de retrait à garde-fous (Guyton et Klinger) contre taux fixe | M |
| AL19 | Probabilité d'atteindre un objectif et versement qui la porte à 80 % | P |
| AL20 | Courbe des taux de Nelson, Siegel et Svensson ajustée sur les taux publics | M |
| AL21 | Prévision de la courbe par Diebold et Li (2006), contre « la courbe ne bouge pas » | M |
| AL22 | Prime de terme approchée et rendement excédentaire obligataire (Cochrane et Piazzesi 2005) | M |
| AL23 | Portage et roulement d'une obligation sur la courbe, à courbe inchangée | P |
| AL24 | Sensibilités par point de courbe (key rate durations) des obligations détenues | M |
| AL25 | Probabilité de défaut implicite d'un écart de crédit, avec sa sensibilité au taux de recouvrement | P |

## Lot 8 — Stratégies et exécution (`strategylab/`)

| # | Idée | Effort |
|---|---|---|
| SX1 | Suivi de tendance multi-horizons à taille par volatilité (Moskowitz et al. 2012) avec signal continu | M |
| SX2 | Momentum à volatilité constante (Barroso et Santa-Clara 2015) contre les krachs de momentum | M |
| SX3 | Momentum résiduel en portefeuille, contre momentum brut | M |
| SX4 | Retour à la moyenne à court terme conditionnel à la liquidité | M |
| SX5 | Pairs trading par cointégration avec ratio filtré par Kalman | M |
| SX6 | Seuils optimaux d'entrée et de sortie d'un processus d'Ornstein-Uhlenbeck (Leung et Li 2015) | M |
| SX7 | Arbitrage statistique par composantes principales (Avellaneda et Lee 2010) | G |
| SX8 | Rotation sectorielle par momentum avec filtre de tendance absolu | P |
| SX9 | Pari contre le bêta, long seulement, compatible PEA | M |
| SX10 | Prime overnight contre séance : ce qu'il en reste après frais | P |
| SX11 | Dérive avant réunion de la Fed et autour des décisions de la BCE | M |
| SX12 | Saisonnalité de même mois en portefeuille entre actifs | P |
| SX13 | Combinaison de stratégies à budget de risque, avec corrélation des pertes | M |
| SX14 | Chronologie de stratégies : garder une stratégie selon sa propre tendance de résultat | P |
| SX15 | Double tri des signaux : le modèle ajoute-t-il quelque chose au momentum et à la volatilité ? | M |
| SX16 | Validation croisée combinatoire purgée des paramètres d'une stratégie | M |
| SX17 | Backtest sur marchés synthétiques (bootstrap par blocs multi-actifs) : distribution, pas une courbe | M |
| SX18 | Décroissance de l'avantage après la date de publication d'une anomalie | M |
| SX19 | Règles d'arrêt d'une stratégie réelle : CUSUM sur l'écart entre réel et backtest | M |
| SX20 | Exécution étalée d'Almgren et Chriss : durée optimale selon la taille et la volatilité | M |
| SX21 | Zone sans transaction optimale (Davis et Norman) pour un portefeuille à coûts proportionnels | M |
| SX22 | Rotation partielle vers la cible (Gârleanu et Pedersen 2013) selon la vitesse d'oubli du signal | M |
| SX23 | Demi-vie du signal : rendement selon l'âge du signal, pour fixer la durée de détention | P |
| SX24 | Écart d'exécution (implementation shortfall) entre cours du signal, ouverture et clôture | P |
| SX25 | Stops fixes, suiveurs et temporels comparés à l'absence de stop, avec correction des essais multiples | M |

## Lots

Un lot = une conversation = une branche = une PR. Les huit lots tournent en même temps que les lots A à G des 70 idées : ils ajoutent des modules neufs et ne
modifient pas les fichiers existants, qui appartiennent à ces lots. Le branchement des idées gardées vient dans une PR suivante, une fois les lots A à G fusionnés.

| Lot | Codes | ADR |
|---|---|---|
| 1 Inférence | VS1-VS25 | 0055 |
| 2 Prévision probabiliste | PC1-PC25 | 0055 |
| 3 Variables | FE1-FE25 | 0056 |
| 4 Modèles | ML1-ML25 | 0056 |
| 5 Volatilité et séries temporelles | VO1-VO25 | 0057 |
| 6 Risque | RM1-RM25 | 0057 |
| 7 Allocation et taux | AL1-AL25 | 0058 |
| 8 Stratégies et exécution | SX1-SX25 | 0056 |

Les numéros 0061 à 0068, réservés au départ, n'ont pas servi : quatre ADR regroupent les huit lots.

Aucune migration de base : les mesures s'écrivent dans `docs/research/`.
