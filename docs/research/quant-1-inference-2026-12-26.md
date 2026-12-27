# Lot quant 1 : inférence et sélection sans illusion (VS1 à VS25)

Mesuré le 26/12/2026, chiffres réels recalculés le 27/12/2026 avec le [filtre d'alignement](#recalcul-du-27122026). Décision : [en fin de rapport](#décision). Code gardé : `validation/small_sample.py` et
`validation/multiplicity.py`. Rien n'est branché : aucune règle (duel, BH, champion) ne change.

## L'essentiel

1. **Le test « fixed-b » (VS6) tient ses 5 % à tous les horizons et juge ceux où la règle actuelle se tait.** 3 449 champions testables sur
   3 451, contre 3 102. Mais il ne révèle rien : **aucune cible ne passe BH, ni avec la règle actuelle ni avec lui**.
2. **Au duel, il détecte mieux mais ne trouve presque rien à détecter.** Les victoires à l'AUC passeraient de 10 à 42 sur 679. Le hasard seul
   en donnerait environ 34 à 5 %. Les runs d'un même couple ne se distinguent donc guère, et changer la règle ajouterait surtout du bruit.
3. **Le bootstrap par blocs de `max(h, 5)` lignes est trop optimiste dès h = 5.** Le SPA en place rejette 12 % du temps au lieu de 5, et ses
   intervalles à 90 % n'en couvrent que 74 à 82 %. Aucune longueur de bloc essayée ne corrige cela.
4. **Relire le réel sans correction donne 14 à 17 % de fausses alertes sur 12 lectures.** Les seuils d'O'Brien et Fleming ramènent à 4 %.
5. **Des modèles informés échouent au test du Brier.** 38 couples passent BH sur l'information apportée (VS5), aucun sur le Brier. C'est compatible
   avec des probabilités trop tranchées ; la cause n'a pas été isolée.

## Recalcul du 27/12/2026

Les premières mesures incluaient des runs dont les dates étaient mal alignées (`fuite-taux-eurusd-2026-12-27.md`). Elles sont refaites sur les
seuls runs `kept` de `tracking/study_filter.py` (PR 257) : 6 389 runs terminés sur 6 972 (441 suspects, 142 sans garde connue). Mêmes extractions
du 26/12, mêmes scripts ; rejoués sans filtre, ils redonnent les chiffres d'origine. **Sauf mention contraire, les chiffres réels de ce rapport
sont ceux d'après le filtre.** Les simulations et le registre d'accès (VS19) n'en dépendent pas.

| Mesure | Avant le filtre | Après |
|---|---|---|
| Champions de direction | 3 636 | 3 451 |
| Champions significatifs à 5 %, DM → fixed-b | 52 → 68 | 25 → 40 |
| Couples qui passent BH (Brier), DM → fixed-b | 10 → 11 | 0 → 0 |
| Cibles retenues par la règle de l'application, DM → fixed-b | 7 → 7 sur 511 et 505 | 0 → 0 sur 464 |
| Couples qui passent BH sur l'information (VS5) | 78 | 38 |
| Duels gagnés à l'AUC, règle actuelle → fixed-b | 14 → 48 sur 770 | 10 → 42 sur 679 |
| Duels bilatéraux différents | 45 (5,8 %) | 26 (3,8 %) |
| BH pondéré (VS11), couples retenus | 15 | 3 |
| AUC des plis et du holdout par groupe (VS11), corrélation | 0,51 | 0,34 |

Les 9 cibles retenues avant, par l'un ou l'autre test, n'ont pas toutes une fuite : `^MOVE` et `^VIX` restent dans l'échantillon avec les mêmes p.
Elles sortent parce que le seuil de BH se durcit quand les autres découvertes, des séries FRED pour l'essentiel, disparaissent.

Les AUC citées ne prouvent pas un signal à elles seules : le biais de l'AUC de direction sans signal est mesuré à part.
## Méthode

- **Simulations** : 260 lignes, étiquettes qui se recouvrent sur h jours, prédictions persistantes (AR(1) à 0,95), comme `tests/judge_support.py`.
  Erreur Monte-Carlo autour de 5 % : ±0,3 point pour 6 000 tirages, ±0,6 pour 1 500, ±0,7 pour 1 000, ±1,4 pour 250.
- **Données réelles** : base lue en `mode=ro`. 3 451 champions de direction (h ≤ 30, au moins 100 lignes de holdout), hors valeur exacte. Référence :
  taux de hausse des plis du run, pris comme approximation du taux d'entraînement.
- **Duels** : les deux derniers runs de chaque couple, sur leurs dates communes (679 duels rejoués). Ce sont les prédictions stockées, pas les
  modèles réentraînés du vrai duel.
- **Biais du gagnant** : 680 champions viennent d'un couple à plusieurs runs, donc choisi sur le holdout. Les chiffres « un seul run » (2 771)
  l'évitent.
- **Scripts de mesure et code des idées écartées** : commit `8e4f3a73` de la branche (`docs/research/quant-1-mesures/`, `stability.py`,
  `discrimination.py`), retirés ensuite.

## Verdicts

| Code | Verdict | Mesure décisive |
|---|---|---|
| VS1 SPA de Hansen | existe déjà | `model_set.evaluate` ; taille 7,6 % (h1), 12,4 % (h5), 11,2 % (h10) au lieu de 5 |
| VS2 Romano-Wolf | **gardé** | au moins une fausse découverte : 4,6 à 6,7 % ; BH 9 à 13 % sur ce critère |
| VS3 Fluctuation | sans avantage | puissance 27 % contre 40 % au test global (h5) ; 6 % ou moins sur un avantage temporaire |
| VS4 Rupture plis / holdout | sans avantage | taille 9,4 % à h1 ; réel : 4 alertes sur 228 (11 attendues par hasard), 0 après BH |
| VS5 Clark-West | existe déjà | c'est `encompassing_test` avec la référence comme champion |
| VS6 DM fixed-b | **gardé** | taille 4,6 à 5,4 % de h1 à h30 ; juge h20 et h30 |
| VS7 Bootstrap sauvage | sans avantage | taille 4,1 à 6,4 %, même puissance que VS6, muet à h30 |
| VS8 Décote de Harvey et Liu | **gardé** | détection 55 % contre 30 % pour le DSR (10 essais), taille 5,2 % |
| VS9 Probabilité de talent | écarté | 31 à 48 % de fausses découvertes quand les actifs sont corrélés à 0,3 |
| VS10 FDR local | sans avantage | 0 couple, comme BH ; le nul empirique change la question posée |
| VS11 BH pondéré | **gardé** | puissance 72 → 86 % si l'a priori est juste, 72 → 56 % s'il est faux |
| VS12 FDR hiérarchique | sans avantage | 3 couples contre 0 à plat ; puissance 37 contre 39 % |
| VS13 AUC des signaux forts | sans avantage | erreur-type doublée ; puissance 74 contre 81 % (h1) |
| VS14 Mesure H | sans avantage | puissance égale à l'AUC ; intervalle à 90 % qui couvre 55 % |
| VS15 Kappa ordinal | sans avantage | couverture correcte (91 %) mais aucun gain montré sur le MCC |
| VS16 Équivalence (TOST) | **gardé** | dit surtout « indécis » : 8 duels sur 679 équivalents à ±0,05 d'AUC |
| VS17 O'Brien et Fleming | **gardé** | 12 lectures : 3,6 à 4,2 % de fausses alertes, puissance 67 % contre 32 % pour l'e-valeur (h1) |
| VS18 Effet moyen par classe | **gardé** (`panel_auc`) | rejets sous H0 : 3 à 9 %, contre 32 à 40 % pour les effets aléatoires (corrélation 0,4) |
| VS19 Thresholdout | écarté | biais affiché réduit d'environ un tiers seulement, pour un gain vrai égal ou moindre |
| VS20 Rademacher | écarté | marge de 0,22 à 0,49 d'AUC : jamais conclusif, 0 run sur 179 |
| VS21 Dégradation CSCV | sans avantage | pente ≈ -0,85 avec ou sans signal ; aucun lien avec le holdout |
| VS22 Bloc automatique | sans avantage | couverture 84, 83 et 79 % contre 84, 81 et 81 % (h5, h10, h20) |
| VS23 Taille effective | **gardé** (mesure) | 1,4 à 2,0 fois n / h dès h2 |
| VS24 Martingales conformes | écarté | fausse alarme 73 à 100 % à h1 sans aucune rupture |
| VS25 Contrôles négatifs | **gardé** (mesure) | 14 passages de la chaîne : 0 rejet BH |

Bilan : 9 gardés (dont 2 outils de mesure), 2 déjà présents, 10 sans avantage, 4 écartés.

## Tests de duel et de champion (VS1, VS2, VS5, VS6, VS7, VS16, VS22, VS23)

### DM fixed-b contre la règle actuelle (6 000 tirages)

| h | Blocs | Taille DM | Taille fixed-b | Taille sauvage | Puissance DM | Puissance fixed-b |
|---|---|---|---|---|---|---|
| 1 | 260 | 5,0 % | 4,6 % | 4,7 % | 80 % | 73 % |
| 5 | 52 | 4,0 % | 4,6 % | 6,4 % | 40 % | 40 % |
| 10 | 26 | 2,4 % | 5,1 % | 6,1 % | 26 % | 30 % |
| 17 | 15 | 1,2 % | 4,8 % | 5,6 % | 18 % | 25 % |
| 20 | 13 | muet | 4,9 % | 4,1 % | muet | 23 % |
| 30 | 9 | muet | 5,4 % | muet | muet | 20 % |

Taille bilatérale, puissance unilatérale à 5 %. Au seuil 0,1 %, là où BH décide, fixed-b rejette 0,02 à 0,12 % du temps (p unilatérale).
**À h1, il perd 7 points de puissance : le DM actuel y reste préférable.**

La variante de Kiefer et Vogelsang à noyau de Bartlett donne 4,2 à 7,2 % : moins bonne aux longs horizons, non gardée.

### Champions réels contre le taux de hausse (Brier, p unilatérale < 5 %)

| h | Champions | Testables DM → fixed-b | Significatifs DM → fixed-b |
|---|---|---|---|
| 1 à 3 | 1 359 | 1 359 → 1 359 | 11 → 17 |
| 5 à 10 | 1 356 | 1 356 → 1 356 | 14 → 14 |
| 15 | 81 | 81 → 81 | 0 → 0 |
| 20 | 378 | 306 → 378 | 0 → 3 |
| 30 | 277 | 0 → 275 | 0 → 6 |

- Au total : 25 → 40 significatifs, soit 16 gagnés et 1 perdu. Le hasard en donnerait bien plus si les modèles valaient le taux de hausse :
  le champion type fait un peu moins bien que lui.
- BH à 10 % par couple : 0 → 0.
- Règle de l'application, approchée (Sidak sur les horizons d'une cible, puis BH) : 0 cible → 0, sur 464.

### Écart d'AUC au duel (1 500 tirages)

| h | Taille DeLong × h | Taille fixed-b | Puissance DeLong × h | Puissance fixed-b |
|---|---|---|---|---|
| 1 | 5,8 % | 4,5 % | 48 % | 39 % |
| 5 | 2,2 % | 5,1 % | 13 % | 20 % |
| 10 | 2,0 % | 5,1 % | 8 % | 17 % |
| 17 | 1,3 % | 6,4 % | 5 % | 14 % |
| 20 | muet | 6,7 % | muet | 14 % |
| 30 | muet | 5,5 % | muet | 13 % |

Sur les 679 duels rejoués, critère d'AUC seul (sans la condition sur le Brier) :

| Verdict actuel → fixed-b | Duels |
|---|---|
| gagné → gagné | 9 |
| gagné → perdu | 1 |
| perdu → gagné | 21 |
| muet → gagné | 12 |
| muet → perdu | 134 |

Les autres ne changent pas. En bilatéral, 26 duels sur 679 (3,8 %) montrent une différence, pour 5 % attendus par hasard.

**Équivalence (VS16).** À la marge de ±0,05 d'AUC : 8 équivalents, 26 différents, 645 indécis. À ±0,02 ou ±0,03 : aucun équivalent.
En simulation, une fausse équivalence à la marge sort dans 5,3 % des cas (h1) et presque jamais ensuite. Un holdout de 260 lignes ne peut donc
prouver ni la différence ni l'équivalence : « indécis » est la lecture honnête de la plupart des duels.

### Romano-Wolf et SPA (VS1, VS2)

La version par bootstrap de l'article rejetait 20 % du temps à h5 (150 tirages). Elle est remplacée par des rotations aléatoires des projections
fixed-b : 4,6 à 6,7 % de h1 à h20 (1 000 tirages). Puissance : 63 à 84 %, contre 74 à 89 % pour BH, qui garantit moins.

Sur 678 couples à plusieurs runs : 19 ont au moins un run qui bat le taux de hausse, contre 18 avec le SPA (15 communs). Le SPA en place compare à
0,5 et en trouve 22, dont 9 que le taux de hausse suffit à expliquer. Sans le filtre, sur 769 couples : 37, 35 (31 communs) et 43, dont 13. La
première version du rapport donnait 36, 33 et 39 parce que sa mesure s'était arrêtée à 674 couples.

### Clark-West (VS5)

Le test est identique à `encompassing_test` quand la référence joue le champion : `(y - r)(p - r)`, à un facteur 2 près.

| Champions | Brier, passent BH | Information (VS5), passent BH |
|---|---|---|
| un seul run (2 771) | 0 | 5 |
| plusieurs runs (680) | 1 | 23 |

BH est appliqué dans chaque groupe : la somme diffère donc du total tous champions ensemble (0 et 38).

Sur des étiquettes décalées dans le temps, VS5 rejette 6 à 7 % à 5 %, et BH ne retient jamais rien. L'écart n'est donc pas dû à la taille du test.

### Blocs et taille effective (VS22, VS23)

| h | n / h | n effectif vrai (simulé) | Estimé (médiane) | Réel : ratio à n / h |
|---|---|---|---|---|
| 1 | 260 | 258 | 260 | 1,00 |
| 5 | 52 | 73 | 81 | 1,56 |
| 10 | 26 | 42 | 45 | 1,75 |
| 20 | 13 | 24 | 28 | 1,96 |

La règle n / h est prudente d'un facteur 1,4 à 2,0. L'estimation d'un seul holdout reste très bruitée (h20 : 16 à 66 pour 80 % des tirages) :
elle s'utilise en médiane, pas pour un modèle isolé.

## Multiplicité (VS8 à VS12, VS17 à VS21)

- **VS8.** Meilleur Sharpe de N essais, 500 rendements, vrai Sharpe annuel de 1,9 (1 000 tirages). « DSR sans » : sans les Sharpe des autres essais.

  | Essais | Corrélation | Harvey-Liu | DSR sans | DSR avec les Sharpe des essais |
  |---|---|---|---|---|
  | 10 | 0 | 55 % | 30 % | 9 % |
  | 10 | 0,8 | 54 % | 28 % | 31 % |
  | 45 | 0 | 37 % | 11 % | 7 % |
  | 45 | 0,8 | 36 % | 11 % | 39 % |

  Fausses détections de Harvey-Liu : 1,7 à 5,2 %. Rien à appliquer au réel : la table `simulation` est vide.
- **VS9, VS10.** Le mélange à deux groupes prend la chance commune du marché pour du talent. Sur le réel il donnerait 296 « talents » probables.
  Le nul empirique se centre à -0,96 : le champion type fait un peu moins bien que le taux de hausse en Brier.
- **VS11.** Poids = AUC moyenne des plis par (classe, horizon), donc sans lire le holdout. Un seul réglage essayé. Réel : 0 → 3 couples
  (11 → 15 avant le filtre). Corrélation entre AUC des plis et AUC du holdout par groupe : 0,34, contre 0,51 avant : l'a priori perd de sa valeur.
- **VS17.** 12 lectures d'un même holdout de 260 lignes (500 tirages, ±0,9 point) :

  | Cas | O'Brien-Fleming | Sans correction | e-valeur en place | Une seule lecture |
  |---|---|---|---|---|
  | h1, aucun effet | 3,6 % | 14,4 % | 2,4 % | 3,6 % |
  | h1, effet | 67 % | 83 % | 32 % | 72 % |
  | h5, aucun effet | 4,2 % | 16,6 % | 0 % | 5,6 % |
  | h5, effet | 37 % | 56 % | 0 % | 38 % |

  Contrepartie : il faut fixer d'avance la date de fin et le calendrier, ce que l'e-valeur ne demande pas. Non appliqué au réel.
- **VS18.** 51 groupes (classe × horizon) d'au moins 10 champions : 35 significatifs avec les effets aléatoires, 32 avec `panel_auc`, 31 communs.
  La classe macro disparaît. Pour les actions, l'AUC moyenne dépasse 0,5 de 0,011 (h1), 0,016 (h5) et 0,029 (h20) ; taux : rien de significatif à h1, h5 et h20. Ces moyennes
  gardent le biais du gagnant.
- **VS19.** Le registre compte 1 défi par couple en médiane, 5 au 90e centile, 16 au plus. Simulation à 5 défis (3 000 tirages) : biais affiché de
  +0,032 d'AUC avec la règle stricte, +0,019 avec Thresholdout, +0,016 avec un test à 5 %. Les écarts-types de la simulation sont supposés.
- **VS20.** La marge théorique dépasse l'écart entre un bon modèle et le hasard, même avec 40 blocs.
- **VS21.** Le « PBO élevé mais perte rare » existe (22 runs sur 179, AUC du holdout 0,547) sans se distinguer des autres (0,540). Corrélations avec
  l'AUC du holdout entre -0,05 et +0,03, PBO compris. Rien ne change au recalcul : aucun des 179 runs n'est écarté par le filtre.

## Stabilité et discrimination (VS3, VS4, VS13 à VS15, VS24, VS25)

- **VS4.** Puissance réelle quand l'avantage disparaît : 100 % (h1), 77 % (h5), 52 % (h10), 34 % (h20). Le test marche, mais le réel n'en tire rien.
- **VS24.** Les probabilités sont trop persistantes pour être échangeables. Sur 228 champions, 50 % déclenchent une alarme (91 % à h1).
- **VS13 à VS15.** Sur 679 couples, H désigne un autre gagnant que l'AUC dans 142 cas, l'AUC des signaux forts dans 183, et le kappa contredit le
  MCC dans 213. Rien n'indique que ces nouveaux choix soient meilleurs.
- **VS25.** 6 passages sur des marches aléatoires et 8 sur les vraies étiquettes décalées ensemble : 0 rejet BH pour le DM comme pour fixed-b.
  La p unilatérale passe sous 5 % dans 0,2 à 0,5 % des cas : contre le Brier d'une constante, un modèle sans information perd, il ne fait pas jeu égal.

## Limites

- Les puissances dépendent de l'effet simulé ; seules les comparaisons entre tests ont un sens.
- La taille de l'écart d'AUC fixed-b monte à 6,4 et 6,7 % à h17 et h20 : légèrement optimiste.
- VS8 n'a pas été appliqué au réel, ni VS17, ni VS2 aux essais d'un même run (seuls les runs d'un même couple sont comparés).
- VS4, VS3 et VS24 portent sur 228 champions tirés selon leur numéro, VS13 et VS14 (corrélations) sur 1 151, VS21 sur 179 runs.

## Décision

Statut : proposée, branchements à décider par Léon (ADR 0055).

1. **Garder neuf idées, branchées nulle part** : `fixed_b_dm` et `fixed_b_auc_gap` (VS6), `equivalence_test` (VS16), `effective_sample_size` (VS23),
   `romano_wolf` (VS2), `sharpe_haircut` (VS8), `weighted_bh` (VS11), `obrien_fleming_bounds` (VS17), `panel_auc` (VS18), `control_labels` (VS25).
2. **Ne pas recoder** VS1 (`model_set.evaluate`) ni VS5 (`encompassing_test`).
3. **Retirer le code** des quatorze autres : dix sans avantage, quatre écartées. Il reste lisible au commit `8e4f3a73`.
4. **Aucune règle ne change** : duel, BH et champion restent ceux des ADR 0023, 0036, 0042 et 0046.

### Reste à brancher, au choix de Léon

| Proposition | Effet mesuré | Avis |
|---|---|---|
| Famille BH : fixed-b à partir de h = 10, DM actuel en dessous | mesuré avec fixed-b partout : 347 champions de plus testables, 0 cible avant et après | pour la couverture de h20 et h30, sans effet sur la liste ; le mélange des deux reste à mesurer |
| SPA de la page « ensemble de confiance » : le remplacer par `romano_wolf`, contre le taux de hausse | 22 → 19 couples ; 9 des 22 s'expliquaient par le taux de hausse | pour |
| Suivi du réel : seuils d'O'Brien et Fleming à calendrier fixé d'avance, à côté de l'e-valeur | puissance 32 → 67 % à h1, fausses alertes 4 % | pour, en affichage |
| BH pondéré par l'AUC des plis | 0 → 3 couples ; perd 16 points de puissance si l'a priori est faux, et l'a priori s'affaiblit (0,51 → 0,34) | contre, en l'état |
| Duel : fixed-b au lieu de DeLong × h | 10 → 42 victoires sur 679, dont 34 attendues par hasard | contre, en l'état |

### Conséquences

- « Pas de différence prouvée » et « équivalents » ne se confondent plus : 645 duels sur 679 sont indécis à ±0,05 d'AUC.
- Des modèles apportent de l'information sans battre le Brier de référence (38 couples contre 0). La recalibration, lot 2, est la piste à essayer.
- Une ligne d'un fichier existant est modifiée : `docs/index.md`. `pyrightconfig.json` ne change pas :
  les deux modules passent pyright et peuvent y être ajoutés.
