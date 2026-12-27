# Lot 8 des 200 idées quant : stratégies et exécution (SX1 à SX25)

Mesures du 26/12/2026 ; SX15 recalculé le 27/12/2026 avec le filtre d'alignement. Études historiques avant impôt, aucun conseil d'achat ou de vente.

## Résultat

- **Aucune des 49 variantes simulées n'apporte d'avantage démontré** face au simple panier équipondéré de son univers : le t de l'alpha ne dépasse jamais 2 (maximum : 1,79, SX9 PEA).
- **Une seule règle est gardée, SX22** : aller vers la cible par petits pas. Elle améliore un suivi de tendance quotidien (Sharpe +0,29, q = 0,006) en divisant la rotation par 4,7. Elle ne crée pas d'avantage : la stratégie elle-même n'en a pas.
- **Sept outils de contrôle sont gardés** (SX15, SX16, SX17, SX18, SX19, SX23, SX24), ainsi que la correction d'essais multiples de SX25.
- **SX15 : les champions ajoutent un petit quelque chose au momentum et à la volatilité dans les plis de test, qui disparaît sur le holdout.**
- **Défaut trouvé dans du code existant** : `fund/risk_parity.erc_weights`, utilisé par le pilote des fonds, ne donne pas des risques égaux quand des corrélations sont négatives.

## Décision

Proposée ; Léon décide. Code : `strategylab/weight_path.py`, `combine.py`, `control.py`, `execution.py`. Tests : `tests/analysis/test_strategylab_quant8.py`.

1. **Aucune stratégie n'entre dans le laboratoire ni dans les fonds.** Leur code est retiré ; il reste au commit a1e7a71c.
2. **Gardé** :
   - SX22, rotation partielle vers la cible (`execution.partial_trading`) : Sharpe +0,29 et rotation divisée par 4,7 sur une tendance quotidienne ;
   - SX15, le modèle face aux facteurs connus (`combine.fama_macbeth`, `double_sort`) ;
   - SX16, réglages jugés sur des trajectoires hors échantillon (`control.purged_combinatorial`) ;
   - SX17, marchés synthétiques (`control.synthetic_distribution`) ; SX18, avant et après publication (`combine.decay_after`) ;
   - SX19, règle d'arrêt (`control.calibrate_cusum`) ; SX23, demi-vie (`control.information_by_age`) ; SX24, écart d'exécution (`execution.shortfall`) ;
   - SX25, correction des essais multiples (`control.best_of_many`) ;
   - `weight_path.simulate` (poids continus) et `combine.equal_risk_weights` (parité de risque qui converge toujours).
3. **Rien n'est branché** : aucun fichier de code existant ne change.

### À brancher, si Léon le décide

- **Remplacer `fund/risk_parity.erc_weights` par `combine.equal_risk_weights`.** L'actuel ne converge pas avec des corrélations négatives (49 mois sur 239
  dans SX13) et le pilote des fonds l'appelle. À faire avec le lot B, qui possède ce fichier ; l'effet sur les fonds réels n'a pas été mesuré.
- Épreuves SX16, SX17 et SX25 dans `strategylab/service.py`, à côté des dix existantes.
- SX19 et SX24 dans le suivi des fonds réels.
- SX15 dans le rapport des champions, à refaire quand le holdout sera plus long.
- Aucune inscription dans `templates.py` (les modèles) ni dans `library.py` (les stratégies enregistrées) : aucune stratégie n'est gardée.

## Protocole, figé avant les mesures (commit 427b907c)

- Cours du cache (Yahoo, dividendes compris), du 03/01/2005 au 23/12/2026, chauffe depuis 2000. SX11 : Fed depuis 2018, BCE depuis 2011 (dates disponibles).
- Décision à la clôture, exécution à la clôture suivante. Frais par ordre : 0,10 % sur ETF, 0,15 % sur actions. Emprunt 1 % par an, liquidités 2 % par an.
- Univers : 23 ETF multi-actifs, 9 secteurs américains, 40 actions américaines (les premières de la configuration cotées avant 2000), 17 actions du CAC 40, 8 paires écrites d'avance.
- Un seul réglage par stratégie, celui de l'article d'origine quand il existe ; toute variante simulée compte (49).
- **Gardé** : Sharpe déflaté ≥ 0,95, t de l'alpha ≥ 2 et Sharpe net positif depuis 2016. **Écarté** : Sharpe net ≤ 0. **Sans avantage** sinon. Une amélioration se juge en duel contre sa version simple (Ledoit et Wolf, puis Benjamini-Hochberg sur les 12 duels).

Écarts au protocole, faits après une première lecture :
1. SX4 « peu liquides » ne prenait aucune position : le cache n'a pas de volumes. L'illiquidité d'Amihud est remplacée par l'écart acheteur-vendeur de Corwin et Schultz (2012). SX20 est exprimé en part du volume.
2. SX13 « risque » utilisait `erc_weights`, qui ne convergeait pas 49 mois sur 239 (repli affiché de −28 %). Avec un solveur convergent : −4 %.
3. Le Sharpe déflaté prévu vaut 0 pour toutes les variantes : celles que les frais ruinent (SX4, SX7, SX10) gonflent la dispersion des essais. La colonne « DSR sans talent » utilise la dispersion attendue sans aucun talent. Le meilleur cas y atteint 0,91 : le verdict ne change pas.

**Biais du survivant.** Aucun univers n'est daté : ce sont les titres cotés aujourd'hui. Les Sharpe des actions en achat seul (0,68 à 0,77) sont surestimés, celui du panier aussi (0,73). Seul l'écart entre les deux se lit, et il peut garder une part du biais.

## Toutes les variantes

« Écart à exposition égale » : rendement annuel de la stratégie moins celui du panier ramené à la même exposition nette moyenne, sans frais. « Rotation » : montant négocié par an, en parts du capital.

| Variante | Sharpe net | brut | frais x2 | depuis 2016 | Rendement | Pire repli | Rotation/an | Frais/an | Exposition | t de l'alpha | Sharpe du panier | Écart à exposition égale | DSR sans talent | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| SX1 achat seul | 0,34 | 0,46 | 0,22 | 0,28 | 4,4 % | −14 % | 9,2 | 0,92 % | 0,85 | 0,78 | 0,40 | −2,1 % | 0,25 | sans avantage |
| SX1 long/court | 0,11 | 0,25 | −0,04 | −0,07 | 2,6 % | −30 % | 19,3 | 1,93 % | 0,73 | 0,59 | 0,40 | −2,6 % | 0,04 | sans avantage |
| SX1 signe seul | 0,04 | 0,16 | −0,09 | −0,17 | 1,5 % | −37 % | 18,1 | 1,81 % | 0,68 | 0,41 | 0,40 | −3,2 % | 0,02 | sans avantage |
| SX2 momentum brut | −0,05 | 0,04 | −0,14 | 0,02 | −0,7 % | −61 % | 11,5 | 1,72 % | −0,00 | 0,33 | 0,73 | −0,9 % | 0,01 | écarté |
| SX2 volatilité constante | 0,10 | 0,22 | −0,01 | 0,05 | 2,5 % | −27 % | 9,7 | 1,45 % | 0,00 | 0,67 | 0,73 | 1,3 % | 0,04 | sans avantage |
| SX3 brut achat seul | 0,71 | 0,74 | 0,67 | 0,85 | 15,6 % | −47 % | 5,2 | 0,78 % | 1,00 | 0,58 | 0,73 | 0,9 % | 0,85 | sans avantage |
| SX3 résiduel | 0,10 | 0,21 | −0,01 | 0,11 | 2,3 % | −44 % | 11,7 | 1,76 % | −0,00 | 0,94 | 0,73 | 1,5 % | 0,04 | sans avantage |
| SX3 résiduel achat seul | 0,77 | 0,81 | 0,73 | 0,96 | 16,7 % | −50 % | 5,3 | 0,80 % | 1,00 | 1,29 | 0,73 | 1,6 % | 0,91 | sans avantage |
| SX4 peu liquides | −0,73 | 0,21 | −1,67 | −0,89 | −16,5 % | −99 % | 149,1 | 22,35 % | 0,00 | −3,74 | 0,73 | −17,3 % | 0,00 | écarté |
| SX4 toutes | −1,06 | 0,20 | −2,32 | −1,31 | −16,2 % | −98 % | 144,2 | 21,63 % | 0,00 | −5,79 | 0,73 | −18,2 % | 0,00 | écarté |
| SX5 Kalman | 0,03 | 0,20 | −0,15 | −0,38 | 2,0 % | −3 % | 1,3 | 0,20 % | −0,01 | 0,14 | 0,55 | 0,1 % | 0,02 | sans avantage |
| SX5 moindres carrés | −0,08 | 0,24 | −0,40 | −0,84 | 1,9 % | −2 % | 2,0 | 0,30 % | −0,00 | −0,53 | 0,55 | −0,1 % | 0,00 | écarté |
| SX6 seuils OU | 0,09 | 0,13 | 0,05 | 0,11 | 2,2 % | −3 % | 0,4 | 0,07 % | −0,01 | 0,72 | 0,55 | 0,3 % | 0,03 | sans avantage |
| SX7 ACP | −1,85 | 0,44 | −4,15 | −1,94 | −2,3 % | −41 % | 35,6 | 5,34 % | 0,00 | −9,65 | 0,73 | −4,3 % | 0,00 | écarté |
| SX8 rotation sectorielle | 0,53 | 0,56 | 0,50 | 0,60 | 10,2 % | −30 % | 5,3 | 0,53 % | 0,95 | 0,89 | 0,53 | 0,2 % | 0,59 | sans avantage |
| SX9 PEA | 0,71 | 0,73 | 0,69 | 0,75 | 13,0 % | −41 % | 2,0 | 0,30 % | 1,00 | 1,79 | 0,61 | −0,9 % | 0,86 | sans avantage |
| SX9 États-Unis | 0,68 | 0,69 | 0,66 | 0,77 | 11,2 % | −41 % | 1,7 | 0,25 % | 1,00 | 0,45 | 0,73 | −4,2 % | 0,82 | sans avantage |
| SX10 nuit | −3,66 | 0,82 | −8,13 | −3,88 | −32,8 % | −100 % | 504,0 | 50,40 % | 0,50 | −24,29 | 0,53 | −46,0 % | 0,00 | écarté |
| SX10 séance | −3,51 | 0,04 | −7,06 | −3,79 | −38,7 % | −100 % | 504,0 | 50,40 % | 0,50 | −30,44 | 0,53 | −54,7 % | 0,00 | écarté |
| SX11 BCE | −0,25 | 0,12 | −0,61 | −0,37 | 0,6 % | −20 % | 18,0 | 1,80 % | 0,04 | −1,23 | 0,25 | −1,4 % | 0,00 | écarté |
| SX11 Fed | −0,41 | 0,07 | −0,89 | −0,41 | 0,6 % | −8 % | 15,9 | 1,59 % | 0,03 | −1,51 | 0,58 | −1,7 % | 0,00 | écarté |
| SX12 ETF | −0,36 | −0,16 | −0,57 | −0,49 | −5,9 % | −77 % | 36,7 | 3,66 % | −0,00 | −2,45 | 0,40 | −6,4 % | 0,00 | écarté |
| SX12 actions | −0,34 | 0,09 | −0,76 | −0,57 | −3,3 % | −66 % | 37,3 | 5,60 % | −0,00 | −1,99 | 0,73 | −4,5 % | 0,00 | écarté |
| SX13 parts égales | 0,15 | 0,15 | 0,15 | 0,09 | 2,8 % | −12 % | 0,1 | 0,01 % | 0,27 | 0,27 | 0,34 | −0,3 % | 0,05 | sans avantage |
| SX13 risque | 0,14 | 0,16 | 0,12 | 0,03 | 2,3 % | −4 % | 0,3 | 0,03 % | 0,08 | 0,23 | 0,34 | −0,1 % | 0,05 | sans avantage |
| SX13 risque et pertes | 0,09 | 0,10 | 0,07 | −0,04 | 2,2 % | −4 % | 0,3 | 0,03 % | 0,07 | 0,07 | 0,34 | −0,1 % | 0,03 | sans avantage |
| SX14 chronologie | −0,05 | −0,03 | −0,07 | −0,19 | 1,6 % | −12 % | 1,1 | 0,11 % | 0,20 | −0,48 | 0,34 | −1,2 % | 0,01 | écarté |
| SX16 tendance 126 | 0,04 | 0,20 | −0,12 | −0,07 | 1,6 % | −35 % | 22,1 | 2,21 % | 0,68 | 0,29 | 0,40 | −3,2 % | 0,02 | sans avantage |
| SX16 tendance 189 | 0,21 | 0,34 | 0,09 | 0,12 | 4,1 % | −32 % | 17,6 | 1,76 % | 0,77 | 0,99 | 0,40 | −1,3 % | 0,10 | sans avantage |
| SX16 tendance 21 | −0,39 | −0,02 | −0,75 | −0,54 | −4,7 % | −71 % | 53,8 | 5,38 % | 0,31 | −1,51 | 0,40 | −7,4 % | 0,00 | écarté |
| SX16 tendance 252 | 0,11 | 0,22 | −0,00 | −0,17 | 2,6 % | −35 % | 15,5 | 1,55 % | 0,84 | 0,31 | 0,40 | −3,1 % | 0,04 | sans avantage |
| SX16 tendance 378 | 0,15 | 0,25 | 0,06 | −0,01 | 3,2 % | −35 % | 12,7 | 1,27 % | 0,97 | 0,31 | 0,40 | −3,3 % | 0,06 | sans avantage |
| SX16 tendance 42 | −0,05 | 0,20 | −0,31 | −0,11 | 0,1 % | −41 % | 37,5 | 3,75 % | 0,43 | 0,18 | 0,40 | −3,1 % | 0,01 | écarté |
| SX16 tendance 504 | 0,16 | 0,25 | 0,08 | −0,08 | 3,3 % | −36 % | 10,6 | 1,06 % | 1,04 | 0,26 | 0,40 | −3,6 % | 0,07 | sans avantage |
| SX16 tendance 63 | −0,03 | 0,18 | −0,24 | −0,17 | 0,5 % | −37 % | 30,7 | 3,08 % | 0,51 | 0,21 | 0,40 | −3,2 % | 0,01 | écarté |
| SX21 mensuel | 0,40 | 0,40 | 0,40 | 0,58 | 6,7 % | −42 % | 0,5 | 0,05 % | 1,00 | — | 0,40 | −0,0 % | 0,35 | sans avantage |
| SX21 zone | 0,41 | 0,41 | 0,41 | 0,58 | 6,9 % | −40 % | 0,1 | 0,01 % | 0,97 | 0,79 | 0,40 | 0,2 % | 0,37 | sans avantage |
| SX22 complète | −0,03 | 0,29 | −0,35 | −0,25 | 0,8 % | −37 % | 40,0 | 4,00 % | 0,68 | 0,00 | 0,40 | −4,1 % | 0,01 | écarté |
| SX22 partielle | 0,26 | 0,33 | 0,18 | 0,01 | 4,3 % | −23 % | 8,6 | 0,86 % | 0,62 | 1,17 | 0,40 | −0,6 % | 0,14 | sans avantage |
| SX25 durée 126 | 0,30 | 0,34 | 0,27 | 0,14 | 3,1 % | −16 % | 1,4 | 0,14 % | 0,23 | 0,48 | 0,40 | −0,1 % | 0,20 | sans avantage |
| SX25 durée 21 | 0,36 | 0,46 | 0,26 | 0,24 | 2,5 % | −2 % | 1,3 | 0,13 % | 0,05 | 1,35 | 0,40 | 0,2 % | 0,28 | sans avantage |
| SX25 durée 63 | 0,44 | 0,50 | 0,38 | 0,30 | 3,0 % | −4 % | 1,3 | 0,13 % | 0,13 | 1,54 | 0,40 | 0,3 % | 0,41 | sans avantage |
| SX25 sans stop | 0,37 | 0,38 | 0,35 | 0,28 | 5,0 % | −23 % | 1,6 | 0,16 % | 0,65 | 0,43 | 0,40 | −0,4 % | 0,29 | sans avantage |
| SX25 stop 10 % | 0,41 | 0,43 | 0,39 | 0,28 | 4,9 % | −14 % | 1,5 | 0,15 % | 0,61 | 0,87 | 0,40 | −0,3 % | 0,37 | sans avantage |
| SX25 stop 20 % | 0,38 | 0,40 | 0,36 | 0,28 | 5,0 % | −18 % | 1,6 | 0,16 % | 0,64 | 0,62 | 0,40 | −0,3 % | 0,32 | sans avantage |
| SX25 stop 5 % | 0,38 | 0,41 | 0,36 | 0,22 | 4,2 % | −10 % | 1,5 | 0,15 % | 0,50 | 0,68 | 0,40 | −0,5 % | 0,32 | sans avantage |
| SX25 suiveur 10 % | 0,29 | 0,33 | 0,25 | 0,11 | 3,0 % | −7 % | 1,4 | 0,14 % | 0,33 | 0,58 | 0,40 | −0,9 % | 0,19 | sans avantage |
| SX25 suiveur 20 % | 0,42 | 0,44 | 0,39 | 0,32 | 4,7 % | −13 % | 1,5 | 0,15 % | 0,58 | 0,98 | 0,40 | −0,4 % | 0,38 | sans avantage |
| SX25 suiveur 5 % | 0,27 | 0,35 | 0,19 | 0,23 | 2,5 % | −3 % | 1,3 | 0,13 % | 0,16 | 0,71 | 0,40 | −0,4 % | 0,16 | sans avantage |

## Duels contre la version simple

| Variante | Version simple | Écart de Sharpe | Intervalle à 95 % | p | q (BH) |
|---|---|---|---|---|---|
| SX1 long/court | SX1 signe seul | 0,07 | [−0,07 ; 0,20] | 0,3155 | 0,540 |
| SX2 volatilité constante | SX2 momentum brut | 0,15 | [−0,03 ; 0,33] | 0,0930 | 0,372 |
| SX3 résiduel | SX2 momentum brut | 0,15 | [−0,08 ; 0,37] | 0,2125 | 0,425 |
| SX3 résiduel achat seul | SX3 brut achat seul | 0,07 | [−0,04 ; 0,18] | 0,2075 | 0,425 |
| SX4 peu liquides | SX4 toutes | 0,33 | [0,10 ; 0,57] | 0,0070 | 0,042 |
| SX5 Kalman | SX5 moindres carrés | 0,11 | [−0,38 ; 0,59] | 0,6590 | 0,722 |
| SX6 seuils OU | SX5 moindres carrés | 0,17 | [−0,32 ; 0,67] | 0,5045 | 0,673 |
| SX13 risque et pertes | SX13 parts égales | −0,06 | [−0,34 ; 0,21] | 0,6620 | 0,722 |
| SX13 risque | SX13 parts égales | −0,01 | [−0,29 ; 0,28] | 0,9480 | 0,948 |
| SX14 chronologie | SX13 parts égales | −0,20 | [−0,47 ; 0,06] | 0,1450 | 0,425 |
| SX21 zone | SX21 mensuel | 0,01 | [−0,01 ; 0,04] | 0,3600 | 0,540 |
| SX22 partielle | SX22 complète | 0,29 | [0,14 ; 0,43] | 0,0005 | 0,006 |

SX4 : l'écart net vient des frais rapportés à une volatilité plus forte ; avant frais, les deux Sharpe sont égaux (0,22 et 0,20) et les deux perdent. Rien n'est gardé.

## Verdict par code

| Code | Verdict | Ce que disent les chiffres |
|---|---|---|
| SX1 tendance multi-horizons | sans avantage | Sharpe 0,11 (0,34 en achat seul) contre 0,40 pour le panier ; signal continu ou signe seul : écart 0,07, non distinct de zéro |
| SX2 momentum à volatilité constante | sans avantage | repli de −62 % à −27 %, mais aussi moins de volatilité ; écart de Sharpe 0,15, q = 0,37 |
| SX3 momentum résiduel | sans avantage | 0,10 contre −0,05 pour le brut, q = 0,43 |
| SX4 retour à la moyenne et liquidité | écarté | environ 22 % de frais par an ; Sharpe −1,06 et −0,73 |
| SX5 paires, ratio de Kalman | sans avantage | 0,03 contre −0,08 en moindres carrés ; positions ouvertes 1 à 12 % du temps |
| SX6 seuils d'Ornstein-Uhlenbeck | sans avantage | 0,09 |
| SX7 composantes principales | écarté | 0,44 avant frais, −1,85 après |
| SX8 rotation sectorielle | existe déjà | modèle `xs_momentum` avec `absolute` ; mesuré : 0,53, comme le panier |
| SX9 pari contre le bêta | sans avantage | PEA 0,71 contre 0,61 (t = 1,79) ; États-Unis 0,68 contre 0,73 |
| SX10 nuit contre séance | écarté | secteurs : 4,1 points de base la nuit, 0,6 en séance ; la nuit s'annule à 2,0 points de base par ordre. PEA : 3,9 et 3,6 |
| SX11 Fed et BCE | écarté | aucune des 6 séances testées ne s'écarte des autres (p ≥ 0,22) |
| SX12 même mois calendaire | écarté | −0,36 sur ETF, −0,34 sur actions |
| SX13 budget de risque, corrélation des pertes | sans avantage | 0,09 contre 0,15 à parts égales ; le solveur est gardé |
| SX14 chronologie de stratégies | écarté | −0,05 contre 0,15 sans chronologie |
| SX15 double tri | **outil gardé** | voir ci-dessous |
| SX16 validation croisée combinatoire | **outil gardé** | meilleur horizon 0,21 sur tout l'historique, 0,08 en moyenne sur les 7 trajectoires hors échantillon (−0,04 à 0,16) |
| SX17 marchés synthétiques | **outil gardé** | 100 marchés : SX1 long/court de −0,16 à 0,56 (5 % à 95 %), bat le panier dans 15 % des cas ; achat seul 56 % |
| SX18 après publication | **outil gardé** | 6 anomalies, aucune rupture démontrée : chaque intervalle à 95 % contient zéro (largeur d'environ 1,5) |
| SX19 règle d'arrêt CUSUM | **outil gardé** | voir ci-dessous |
| SX20 Almgren et Chriss | sans avantage | un ordre de 1 % du volume du jour s'étale sur 0,17 séance au mieux : inutile à la taille des fonds |
| SX21 zone sans transaction | sans avantage | rotation divisée par 4, mais frais déjà à 0,05 % par an ; écart de Sharpe 0,01 |
| SX22 rotation partielle | **gardé** | 0,26 contre −0,03, q = 0,006 ; rotation 8,6 contre 40,0 |
| SX23 demi-vie du signal | **outil gardé** | voir ci-dessous |
| SX24 écart d'exécution | **outil gardé** | de −3,7 à +1,5 point de base entre la clôture du signal et la suivante, jamais distinct de zéro |
| SX25 stops | sans avantage, **test gardé** | 9 stops : meilleur écart +0,07 ; p corrigé ≥ 0,58 partout |

### SX15 : le modèle ajoute-t-il quelque chose ?

Probabilités de hausse des champions sur 147 actions américaines (146 à 10 séances). Régression en coupe avec momentum, volatilité et retour à 5 séances ; le chiffre est l'écart de rendement entre le rang le plus haut et le plus bas.

| Horizon | Partie | Dates | Modèle seul (t) | Modèle avec les autres (t) | Double tri, momentum tenu (t) | Double tri, volatilité tenue (t) |
|---|---|---|---|---|---|---|
| 5 séances | plis de test | 772 | +9,8 pb (2,2) | +7,9 pb (2,1) | +6,6 pb (2,4) | +5,3 pb (1,9) |
| 5 séances | holdout | 64 | −3,3 pb (−0,1) | −9,8 pb (−0,5) | −11,4 pb (−0,7) | −15,7 pb (−0,9) |
| 10 séances | plis de test | 386 | +17,3 pb (2,2) | +11,3 pb (1,7) | +13,6 pb (2,7) | +10,0 pb (1,9) |
| 10 séances | holdout | 31 | −59,2 pb (−2,3) | −43,3 pb (−2,2) | −3,8 pb (−0,2) | −12,7 pb (−0,5) |

- Les plis de test ont servi à choisir les champions : leurs t sont surestimés.
- **Filtre d'alignement** (`tracking/study_filter.py`, PR 257) : un seul champion retiré, à 10 séances ; rien ne change à 5 séances. Avant : +17,7 / +11,6 / +12,7 / +11,6 pb dans les plis, −61,2 / −44,0 / −7,6 / −16,9 pb sur le holdout. Les autres études du lot ne lisent aucun champion.
- Même pris tels quels, 5 à 14 points de base par période ne paient pas un aller-retour des deux côtés (environ 60).
- Le holdout est court ; il ne confirme rien et penche dans l'autre sens.

### SX19 : quand arrêter une stratégie réelle ?

Seuil réglé pour 10 % de fausses alarmes (mesuré : 9 à 10 %), sur la courbe de SX1 en achat seul.

| Sharpe annuel perdu | Détecté en 1 an | Détecté en 3 ans |
|---|---|---|
| 0,5 | 17 % | 30 % |
| 1,0 | 29 % | 60 % |
| 2,0 | 63 % | 95 % |

Une dégradation modérée reste donc le plus souvent invisible, même après trois ans.

### SX23 : combien de temps un signal vit-il ?

| Signal | Corrélation de rang à 1 séance | Demi-vie |
|---|---|---|
| retour à 5 séances (actions) | 0,008 | 1,9 séance |
| momentum 12-1 (actions) | 0,019 | 124 séances |
| momentum résiduel (actions) | 0,017 | plus de 126 séances |
| tendance 63 et 252 séances (ETF) | 0,011 et 0,021 | plus de 126 séances |

Une corrélation presque plate jusqu'à 126 séances ressemble davantage à des titres durablement meilleurs que les autres (biais du survivant sur les actions) qu'à un signal qui s'use.

## Limites

- Les frais sont fixes ; ni l'impact ni le minimum par ordre ne sont comptés.
- Les indices de SX11 sont sans dividendes. Les ouvertures de SX10 viennent de Yahoo et n'ont pas été recoupées.
- `weight_path` simule des poids continus, que `backtest.py` n'accepte pas ; sur un portefeuille équipondéré mensuel, les deux donnent la même courbe à 1e-12 près. SX8 et SX25 passent par `backtest.py`.
- La correction de SX25 rejette 4,5 à 8 % du temps au seuil de 5 % selon la longueur des blocs.
- SX17 casse les tendances plus longues que ses blocs (126 séances en moyenne) : prudent pour SX1.

## Refaire les mesures

Le code des stratégies sans avantage a été retiré (règle 4 du lot). Tout se rejoue depuis le commit a1e7a71c, dans `patrick/` :

`python -m patrick.strategylab.quant8 <dossier> trend other events factors turnover pairs pca double_sort stops grid synthetic combine publication monitor signals report`

Dates de la BCE : [page des conférences de presse](https://www.ecb.europa.eu/press/tvservices/webcast/html/index.en.html), lue le 26/12/2026. Dates de la Fed : `earnings/schedule.py`, sans les deux décisions d'urgence de mars 2020.
