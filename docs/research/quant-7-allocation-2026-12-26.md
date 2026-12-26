# Lot quant 7 : allocation, règles d'épargne et taux (AL1 à AL25)

Mesuré le 26/12/2026 sur des données publiques. Aucune donnée du patrimoine n'est lue ; tous les montants cités sont fictifs. Rien ici n'est un
conseil d'achat ou de vente. Décision proposée et branchements possibles : en fin de rapport.

## Résultat

**Aucune des douze méthodes d'optimisation ne bat l'équipondération hors échantillon de façon significative, sur aucun des trois univers.** Sur les
25 idées : 11 gardées, 10 sans avantage, 3 écartées, 1 déjà en place.

| Code | Idée | Verdict | Chiffre qui décide |
|---|---|---|---|
| AL1 | Grappes imbriquées (NCO) | sans avantage | Sharpe face à HRP : +0,02 ; +0,03 ; +0,28 (p corrigée 1,00 ; 1,00 ; 0,30). Face à la simple variance minimale : +0,01 ; +0,01 ; −0,09 |
| AL2 | HERC | sans avantage | Face à 1/N : +0,04 ; +0,01 ; 0,00. Face à la parité de risque : +0,02 ; −0,01 ; −0,03 |
| AL3 | Budget de risque par facteur | écarté | Face à 1/N : −0,11 ; −0,13 ; −0,34, et rotation de 16 à 31 % par an |
| AL4 | CVaR minimale | sans avantage | Face à 1/N : +0,02 ; +0,02 ; −0,50 ; rotation de 23 à 25 % sur les actions |
| AL5 | Boule de Wasserstein | sans avantage | Face à la CVaR simple : −0,02 ; +0,01 ; 0,00 |
| AL6 | Bandes de composition | **gardé** | Sharpe maximal : part stable de 1 % et 5 % sur les actions, contre 92 et 94 % en parité de risque |
| AL7 | Trois fonds de Kan et Zhou | sans avantage | Face à 1/N : −0,02 ; +0,03 ; −0,06 |
| AL8 | Juge commun | **gardé** | Sert à toutes les lignes ci-dessus |
| AL9 | Volatilité gérée | sans avantage | Face à une part constante de même moyenne : +0,02 et −0,06 ; rotation d'environ 200 % par an |
| AL10 | Pénalité de rotation | **gardé** | Rotation 10 → 3 %, 16 → 7 %, 7 → 4 % à Sharpe égal ; rendement net en compte-titres +0,7, +0,6 et 0,0 point par an |
| AL11 | Bande contre calendrier | **gardé** (mesure) | Aucun écart de Sharpe net significatif ; la bande contrôlée une fois par an échange le moins |
| AL12 | Versements seuls | **gardé** | Rendement interne moyen à 0,3 point près du rééquilibrage annuel, écart à la cible 1 à 4 %, aucune vente |
| AL13 | Placement entre enveloppes | **gardé** | +0,16 à +0,28 point net par an face à une répartition à parts égales (hypothèses ci-dessous) |
| AL14 | Kelly à paramètres incertains | sans avantage | Prudent à 75 % contre plein : +0,06 [−0,03 ; +0,17] ; à 90 % : −0,03 |
| AL15 | Cover et gradient exponentiel | sans avantage | Poids à moins de 1,6 point de 1/N après 63 ans : c'est du 1/N mensuel |
| AL16 | Coussin (CPPI, TIPP) | sans avantage | À part risquée moyenne égale, 5e centile à dix ans plus bas (0,86 contre 1,21 ; 1,06 contre 1,15) |
| AL17 | Trajectoire selon l'horizon | sans avantage | La règle d'âge finit sous la part fixe de même moyenne dans 79 % des tirages |
| AL18 | Retraits à garde-fous | **gardé** | À 5 % : épuisement 17,5 % → 0,0 %, mais un retrait sous 70 % du départ dans 24 % des cas |
| AL19 | Objectif et versement à 80 % | déjà en place | `projection.monthly_needed` (p50 et p80) et `prob_goal` |
| AL20 | Courbe de Svensson | **gardé** | Taux caché retrouvé à 8,5 pb, contre 9,4 (spline) et 11,5 (droite) |
| AL21 | Prévision de Diebold et Li | écarté | À 12 mois : 149 pb d'erreur contre 121 pour « la courbe ne bouge pas » |
| AL22 | Prime de terme, Cochrane et Piazzesi | écarté | R² hors échantillon −0,14 |
| AL23 | Portage et roulement | **gardé** (mesure) | Pente positive, mais erreur moyenne de 7,6 points à dix ans |
| AL24 | Sensibilités par point de courbe | **gardé** | Erreur mensuelle sur un 30 ans : 24 pb, contre 201 avec une seule sensibilité |
| AL25 | Défaut implicite | **gardé** | Contrôlé sur `écart / (1 − R)` ; varie du simple au double selon le recouvrement supposé |

Les triplets sont dans l'ordre industries, taille et valeur, ETF.

Le code complet, avec les idées non gardées et les scripts de mesure (`patrick/scripts/quant7/`), est au commit `b20ebbd3` de la branche. Il a
ensuite été retiré, selon la règle commune n° 4.

## Protocole

Univers fixés avant de regarder les résultats :

| Univers | Contenu | Mois jugés | Apprentissage |
|---|---|---:|---:|
| industries | 10 industries américaines (Ken French), depuis 07/1963 | 640 | 120 mois |
| taille et valeur | 25 portefeuilles taille × valeur (Ken French), depuis 07/1963 | 640 | 120 mois |
| ETF | SPY, EFA, EEM, IEF, TLT, LQD, TIP, GLD, VNQ, DBC, SHY (Yahoo, ajustés), depuis 03/2006 | 188 | 60 mois |

- Poids recalculés tous les 12 mois sur le passé glissant ; les lignes dérivent entre deux révisions.
- Frais : 0,20 % de chaque euro échangé, une seule valeur, fixée d'avance.
- Impôts : compte-titres à 31,4 % sur les plus-values nettes de l'année au prix moyen pondéré, moins-values reportées dix ans, vente finale taxée ;
  PEA de plus de cinq ans à 18,6 % du gain à la sortie. Les dividendes sont supposés capitalisés sans impôt : le compte-titres est donc flatté.
- Sharpe et repli : nets de frais, avant impôts. Écarts de Sharpe : bootstrap circulaire apparié, blocs de 12 mois, 2 000 tirages. Probabilités
  corrigées par Holm sur les 12 lignes de chaque univers.
- Réglages choisis parmi plusieurs : λ d'AL10 (6 valeurs) et rayon d'AL5 (5 valeurs), sur le passé seulement. Tout le reste a une seule valeur.

## AL1 à AL8, AL10 : tableaux du juge

### Industries

| Méthode | Sharpe net | Repli max. | Rotation/an | Rdt net | Rdt CTO | Rdt PEA | Écart à 1/N [95 %] | p Holm | Écart à HRP [95 %] | p Holm |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1/N | 0,55 | −47% | 4% | 12,1% | 10,3% | 11,6% |  |  |  |  |
| HRP | 0,58 | −43% | 9% | 11,9% | 9,7% | 11,5% |  |  |  |  |
| variance minimale | 0,59 | −34% | 10% | 11,4% | 9,3% | 11,0% | +0,03 [−0,08 ; +0,15] | 1,00 | +0,00 [−0,08 ; +0,09] | 1,00 |
| Sharpe maximal | 0,41 | −48% | 28% | 10,3% | 7,8% | 9,8% | −0,14 [−0,28 ; +0,01] | 0,76 | −0,17 [−0,32 ; −0,02] | 0,26 |
| parité de risque | 0,57 | −44% | 4% | 12,0% | 10,3% | 11,6% | +0,02 [+0,00 ; +0,04] | 0,76 | −0,01 [−0,04 ; +0,02] | 1,00 |
| NCO (AL1) | 0,60 | −36% | 10% | 11,6% | 9,4% | 11,2% | +0,05 [−0,07 ; +0,17] | 1,00 | +0,02 [−0,07 ; +0,11] | 1,00 |
| NCO, Sharpe (AL1) | 0,42 | −48% | 28% | 10,4% | 8,0% | 10,0% | −0,13 [−0,28 ; +0,02] | 0,76 | −0,16 [−0,31 ; −0,01] | 0,31 |
| HERC (AL2) | 0,60 | −43% | 11% | 12,2% | 9,8% | 11,7% | +0,04 [−0,01 ; +0,10] | 0,94 | +0,01 [−0,03 ; +0,06] | 1,00 |
| budget de facteurs (AL3) | 0,44 | −45% | 16% | 10,5% | 8,2% | 10,1% | −0,11 [−0,31 ; +0,08] | 1,00 | −0,14 [−0,35 ; +0,05] | 1,00 |
| CVaR minimale (AL4) | 0,57 | −35% | 23% | 11,3% | 8,7% | 10,9% | +0,02 [−0,11 ; +0,14] | 1,00 | −0,01 [−0,12 ; +0,09] | 1,00 |
| Wasserstein (AL5) | 0,55 | −38% | 26% | 11,0% | 8,4% | 10,6% | −0,01 [−0,12 ; +0,11] | 1,00 | −0,03 [−0,12 ; +0,06] | 1,00 |
| trois fonds (AL7) | 0,54 | −43% | 18% | 11,1% | 8,7% | 10,7% | −0,02 [−0,10 ; +0,06] | 1,00 | −0,05 [−0,10 ; +0,01] | 1,00 |
| Sharpe maximal moyenné (AL6) | 0,45 | −46% | 24% | 10,5% | 8,1% | 10,1% | −0,10 [−0,20 ; +0,01] | 0,76 | −0,13 [−0,23 ; −0,02] | 0,26 |
| variance minimale pénalisée (AL10) | 0,59 | −39% | 3% | 11,6% | 10,0% | 11,1% | +0,04 [−0,07 ; +0,15] | 1,00 | +0,01 [−0,09 ; +0,10] | 1,00 |

### Taille et valeur

| Méthode | Sharpe net | Repli max. | Rotation/an | Rdt net | Rdt CTO | Rdt PEA | Écart à 1/N [95 %] | p Holm | Écart à HRP [95 %] | p Holm |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1/N | 0,55 | −54% | 3% | 13,4% | 11,7% | 13,0% |  |  |  |  |
| HRP | 0,57 | −53% | 13% | 13,4% | 10,8% | 13,0% |  |  |  |  |
| variance minimale | 0,60 | −54% | 16% | 12,9% | 10,1% | 12,4% | +0,05 [−0,06 ; +0,16] | 1,00 | +0,03 [−0,07 ; +0,12] | 1,00 |
| Sharpe maximal | 0,63 | −58% | 33% | 14,9% | 11,4% | 14,5% | +0,08 [−0,04 ; +0,20] | 1,00 | +0,06 [−0,06 ; +0,17] | 1,00 |
| parité de risque | 0,56 | −54% | 4% | 13,4% | 11,7% | 13,0% | +0,01 [−0,00 ; +0,02] | 0,75 | −0,01 [−0,03 ; +0,00] | 1,00 |
| NCO (AL1) | 0,61 | −50% | 16% | 12,9% | 10,2% | 12,5% | +0,05 [−0,06 ; +0,17] | 1,00 | +0,03 [−0,06 ; +0,13] | 1,00 |
| NCO, Sharpe (AL1) | 0,63 | −58% | 33% | 15,0% | 11,4% | 14,6% | +0,08 [−0,04 ; +0,20] | 1,00 | +0,06 [−0,06 ; +0,17] | 1,00 |
| HERC (AL2) | 0,56 | −54% | 16% | 13,1% | 10,4% | 12,7% | +0,01 [−0,03 ; +0,04] | 1,00 | −0,02 [−0,04 ; +0,01] | 1,00 |
| budget de facteurs (AL3) | 0,42 | −65% | 31% | 11,1% | 8,2% | 10,6% | −0,13 [−0,27 ; −0,00] | 0,73 | −0,15 [−0,28 ; −0,03] | 0,26 |
| CVaR minimale (AL4) | 0,58 | −54% | 25% | 12,7% | 9,6% | 12,2% | +0,02 [−0,09 ; +0,14] | 1,00 | +0,00 [−0,10 ; +0,11] | 1,00 |
| Wasserstein (AL5) | 0,58 | −54% | 37% | 12,9% | 9,5% | 12,5% | +0,03 [−0,07 ; +0,14] | 1,00 | +0,01 [−0,08 ; +0,10] | 1,00 |
| trois fonds (AL7) | 0,58 | −53% | 24% | 13,9% | 10,6% | 13,5% | +0,03 [−0,00 ; +0,06] | 0,73 | +0,01 [−0,04 ; +0,05] | 1,00 |
| Sharpe maximal moyenné (AL6) | 0,62 | −57% | 30% | 14,3% | 10,9% | 13,9% | +0,07 [−0,02 ; +0,17] | 1,00 | +0,05 [−0,04 ; +0,13] | 1,00 |
| variance minimale pénalisée (AL10) | 0,61 | −55% | 7% | 13,0% | 10,7% | 12,5% | +0,05 [−0,06 ; +0,18] | 1,00 | +0,03 [−0,07 ; +0,14] | 1,00 |

### ETF

| Méthode | Sharpe net | Repli max. | Rotation/an | Rdt net | Rdt CTO | Rdt PEA | Écart à 1/N [95 %] | p Holm | Écart à HRP [95 %] | p Holm |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1/N | 0,50 | −18% | 4% | 5,2% | 3,9% | 4,5% |  |  |  |  |
| HRP | 0,10 | −7% | 3% | 1,7% | 1,2% | 1,4% |  |  |  |  |
| variance minimale | 0,48 | −9% | 7% | 3,0% | 2,1% | 2,5% | −0,02 [−0,38 ; +0,47] | 1,00 | +0,38 [+0,07 ; +0,79] | 0,30 |
| Sharpe maximal | 0,78 | −19% | 21% | 8,4% | 6,2% | 7,4% | +0,27 [−0,03 ; +0,62] | 0,77 | +0,67 [+0,17 ; +1,15] | 0,12 |
| parité de risque | 0,53 | −14% | 5% | 4,3% | 3,1% | 3,7% | +0,02 [−0,13 ; +0,24] | 1,00 | +0,43 [+0,01 ; +0,78] | 0,30 |
| NCO (AL1) | 0,39 | −11% | 9% | 2,8% | 1,9% | 2,3% | −0,12 [−0,44 ; +0,36] | 1,00 | +0,28 [+0,02 ; +0,63] | 0,30 |
| NCO, Sharpe (AL1) | 0,71 | −19% | 25% | 8,0% | 6,0% | 7,1% | +0,20 [−0,07 ; +0,52] | 1,00 | +0,60 [+0,00 ; +1,09] | 0,30 |
| HERC (AL2) | 0,50 | −16% | 7% | 4,4% | 3,2% | 3,7% | −0,00 [−0,15 ; +0,21] | 1,00 | +0,40 [−0,02 ; +0,75] | 0,30 |
| budget de facteurs (AL3) | 0,17 | −33% | 21% | 2,8% | 2,0% | 2,4% | −0,34 [−0,66 ; −0,08] | 0,29 | +0,07 [−0,56 ; +0,54] | 1,00 |
| CVaR minimale (AL4) | 0,01 | −5% | 1% | 1,5% | 1,1% | 1,3% | −0,50 [−0,96 ; +0,12] | 0,71 | −0,10 [−0,29 ; +0,10] | 1,00 |
| Wasserstein (AL5) | 0,01 | −5% | 1% | 1,5% | 1,1% | 1,3% | −0,50 [−0,96 ; +0,12] | 0,71 | −0,10 [−0,29 ; +0,10] | 1,00 |
| trois fonds (AL7) | 0,45 | −10% | 26% | 3,3% | 2,3% | 2,8% | −0,06 [−0,43 ; +0,37] | 1,00 | +0,34 [+0,03 ; +0,63] | 0,30 |
| Sharpe maximal moyenné (AL6) | 0,78 | −17% | 21% | 8,1% | 6,0% | 7,1% | +0,28 [+0,00 ; +0,59] | 0,71 | +0,68 [+0,17 ; +1,13] | 0,12 |
| variance minimale pénalisée (AL10) | 0,47 | −9% | 4% | 3,0% | 2,1% | 2,5% | −0,04 [−0,37 ; +0,44] | 1,00 | +0,36 [+0,07 ; +0,75] | 0,30 |

À lire avec prudence :
- Sur les ETF, HRP est une référence faible. SHY (obligations à moins de trois ans) a une volatilité si basse que HRP et la CVaR minimale y mettent
  presque tout. Les écarts « contre HRP » de cet univers mesurent surtout cela.
- Sur les ETF, le Sharpe maximal (+0,27) et sa version moyennée (+0,28) sont les plus hauts, sur 188 mois et une seule période. Leur p corrigée
  est de 0,77 et 0,71, et l'effet s'inverse sur les industries (−0,14).
- Les intervalles font environ ±0,12 sur 53 ans et ±0,4 sur 16 ans. « Sans avantage » veut dire non démontré, pas démontré nul.
- 63 ans de données américaines : survie du marché américain, pas de change.

AL10 : le gain vient des frais et des impôts évités, pas du Sharpe (+0,01 ; +0,01 ; −0,01 face à la variance minimale, p de 0,53 à 0,89).

AL6 : les bandes à 90 % ne contiennent que 44 à 92 % des poids recalculés sur la fenêtre suivante. Elles décrivent le hasard du tirage, pas les
changements de régime. Moyenner les poids sur les tirages n'améliore pas le Sharpe de façon nette (+0,04 ; −0,01 ; 0,00).

## AL9, AL14, AL15, AL16 : la part de risque dans le temps

**AL9, marché américain 1931-2026**, part plafonnée à 100 % : Sharpe net 0,49 contre 0,47 pour la part constante de même moyenne (0,65), écart +0,02
[−0,13 ; +0,18]. En compte-titres, 5,4 % par an contre 6,7 %. Sans frais, l'écart est de +0,06 [−0,09 ; +0,23]. ETF : −0,06 [−0,29 ; +0,16].

**AL14**, même marché, fenêtre de 120 mois : Kelly plein 0,52, prudent à 75 % 0,58, à 90 % 0,50, demi 0,55, 60 % fixe 0,54, 100 % fixe 0,53. Aucun
écart au Kelly plein ne sort du bruit.

**AL15** : l'écart au 1/N mensuel sans frais est de +0,004 à +0,008 de Sharpe. Conserver sans rien faire coûte moins d'impôts : 10,3 % contre
9,0 % par an en compte-titres sur les industries.

**AL16**, plancher 80 %, multiplicateur 4, 91 périodes de dix ans (très chevauchantes) : le plancher a été franchi 6 fois, quand un mois perd plus
de 25 %. Le mélange constant de même part moyenne donne un rendement médian de 10,5 % contre 9,8 % (CPPI) et de 8,7 % contre 8,2 % (TIPP). Il est un
peu favorisé : sa part est connue après coup et il ne paie pas de frais. Le TIPP réduit bien le repli moyen (−16 % contre −19 %).

## AL11 et AL12 : rééquilibrer

Sharpe net / rotation par an / rendement net en compte-titres :

| Règle | 60 % SPY, 40 % IEF | 5 ETF à 1/5 | 10 industries |
|---|---|---|---|
| jamais | 0,75 / 0 % / 7,40 % | 0,55 / 0 % / 6,11 % | 0,50 / 0 % / 10,33 % |
| chaque mois | 0,71 / 11 % / 6,18 % | 0,54 / 16 % / 5,47 % | 0,51 / 14 % / 9,00 % |
| chaque trimestre | 0,72 / 6 % / 6,35 % | 0,55 / 10 % / 5,71 % | 0,52 / 9 % / 9,42 % |
| chaque année | 0,75 / 4 % / 6,65 % | 0,57 / 5 % / 6,03 % | 0,52 / 4 % / 9,80 % |
| bande, contrôle mensuel | 0,73 / 3 % / 6,50 % | 0,57 / 5 % / 6,00 % | 0,52 / 4 % / 9,91 % |
| bande, contrôle annuel | 0,76 / 3 % / 6,84 % | 0,58 / 4 % / 6,19 % | 0,52 / 3 % / 10,00 % |

Bande : 5 points ou 25 % du poids visé, le plus petit des deux. « Jamais » rapporte plus en compte-titres parce que l'impôt attend et que la part
d'actions monte ; son écart moyen à la cible est de 10 à 17 %, contre 2 à 5 % pour les bandes. Les écarts de Sharpe vont de −0,04 à +0,01, tous dans
le bruit ou à sa limite (mensuel contre annuel sur les industries : −0,008, p = 0,05, non corrigé). Le mois de départ n'a pas été varié.

**AL12**, 100 par mois. Écart de rendement interne en compte-titres, versements seuls moins rééquilibrage annuel :

| Panier | 10 ans | 20 ans |
|---|---:|---:|
| 60/40 | −0,05 point (11 périodes) | +0,28 (1 période) |
| 5 ETF | 0,00 (11) | +0,30 (1) |
| industries | −0,09 (54) | −0,03 (44) |

Dans un PEA, où vendre n'est pas taxé, l'écart va de −0,24 à +0,19. Les versements seuls tiennent la cible tant qu'ils pèsent face au capital : avec
un capital de départ égal à dix ans de versements, l'écart à la cible passe de 1-5 % à 4-10 %.

## AL13 : quel actif dans quelle enveloppe

Exemple fictif : 300 000 €, 35 % d'actions Europe (4 % de hausse, 3 % de dividende), 25 % d'actions Monde hors PEA (5 %, 1,5 %), 20 %
d'obligations (3,2 % de coupon), 20 % de fonds en euros (2,5 %), assurance-vie à 0,6 % de frais.

| Durée | Contre parts égales entre enveloppes admises | Contre le pire placement |
|---|---:|---:|
| 10 ans | +0,26 point/an | +0,41 |
| 20 ans | +0,28 | +0,47 |

Avec 600 000 €, le plafond du PEA joue : +0,16 et +0,18. L'essentiel du gain vient des actions éligibles mises en PEA. Entre compte-titres et
assurance-vie, le classement dépend des frais du contrat. Ces chiffres sont le résultat des hypothèses, pas une mesure historique.

### Règles fiscales relues le 26/12/2026

| Règle | Valeur | Page (dernière vérification par le site) |
|---|---|---|
| Plus-values en compte-titres | 12,8 % + 18,6 % = 31,4 % ; moins-values reportées 10 ans | [F21618](https://www.service-public.gouv.fr/particuliers/vosdroits/F21618) (15/04/2026) |
| PEA | 150 000 € de versements ; pas d'impôt sur le revenu après 5 ans, prélèvements sociaux dus | [F2385](https://www.service-public.gouv.fr/particuliers/vosdroits/F2385) (22/05/2026) |
| Prélèvements sociaux 2026 | 18,6 % ; 17,2 % pour l'assurance-vie | [F2329](https://www.service-public.gouv.fr/particuliers/vosdroits/F2329) (date non relevée) |
| Assurance-vie après 8 ans | 7,5 %, 12,8 % au-delà de 150 000 € de primes ; abattement 4 600 ou 9 200 € | [F22414](https://www.service-public.gouv.fr/particuliers/vosdroits/F22414) (15/04/2026) |

Elles confirment `placements/envelopes.py`, d'où le code lit les taux. Une loi de finances peut les changer pour 2027.

## AL17 et AL18 : horizon et retraits

Rendements annuels réels américains 1954-2025 (actions : Ken French ; obligations à dix ans : calculées depuis le taux GS10 ; inflation : CPI),
20 000 tirages par blocs de cinq ans.

**AL17**, un euro réel par an pendant 40 ans, richesse finale réelle :

| Règle | Part moyenne en actions | 5e centile | Médiane |
|---|---:|---:|---:|
| âge, 75 → 35 % | 55 % | 65,5 | 131,0 |
| fixe 55 % | 55 % | 67,5 | 141,2 |
| garde-fous | 45 % | 66,7 | 105,3 |
| fixe 45 % | 45 % | 62,1 | 119,6 |
| inverse, 35 → 75 % | 55 % | 66,7 | 151,3 |

La règle d'âge ne protège pas mieux le bas de la distribution que la part fixe de même moyenne. Les garde-fous relèvent un peu le 5e centile
(+4,6) et coûtent 14,3 de médiane : un échange, pas un avantage.

**AL18**, 60 % d'actions, 30 ans :

| Retrait de départ | Règle | Épuisement | Total réel retiré, médiane | 5e centile | Un retrait sous 70 % du départ |
|---|---|---:|---:|---:|---:|
| 4 % | fixe | 4,6 % | 1,20 | 1,20 | 4 % |
| 4 % | garde-fous | 0,0 % | 1,44 | 0,87 | 15 % |
| 5 % | fixe | 17,5 % | 1,50 | 1,07 | 17 % |
| 5 % | garde-fous | 0,0 % | 1,58 | 0,97 | 24 % |
| 5,5 % | fixe | 27,0 % | 1,65 | 1,03 | 26 % |
| 5,5 % | garde-fous | 0,2 % | 1,63 | 1,01 | 30 % |

Les garde-fous ne créent pas de rendement : ils remplacent l'épuisement par des retraits plus bas. Le 5e centile du total retiré est plus faible.
Avant frais et impôts, sur un pays dont les actions ont rapporté 12,9 % par an en moyenne : optimiste pour un autre pays.

## AL20 à AL25 : taux et obligations

**AL20.** Contrôle : le code redonne les taux à 2, 10 et 30 ans publiés par la BCE le 23/12/2026 (au millionième de point) et ceux de la Réserve
fédérale du 18/12/2026 (à 0,005 pb). Maturité cachée puis devinée, 84 fins de trimestre 2006-2026, taux du Trésor américain :

| Méthode | Erreur (racine de la moyenne des carrés) | Médiane de l'erreur absolue |
|---|---:|---:|
| Nelson-Siegel | 7,7 pb | 4,0 pb |
| Svensson | 8,5 | 3,5 |
| spline cubique | 9,4 | 3,3 |
| droite | 11,5 | 4,7 |

L'écart entre Svensson et la spline n'est pas significatif (p = 0,22). Le point faible commun est le 20 ans (14 à 22 pb).

**AL21.** Taux zéro-coupon de la Réserve fédérale 1972-2026, maturités de 1 à 10 ans, historique croissant :

| Horizon | Diebold-Li | Courbe inchangée | Écart [95 %] | 1994-2000, période de l'article |
|---|---:|---:|---:|---:|
| 1 mois | 32,5 pb | 30,4 | +2,1 [+0,7 ; +3,7] | 25,5 contre 26,4 |
| 6 mois | 97,0 | 83,6 | +13,4 [+5,4 ; +22,5] | 71,8 contre 81,4 |
| 12 mois | 149,3 | 120,7 | +28,7 [+12,1 ; +45,2] | 104,6 contre 114,0 |

L'avantage publié se retrouve sur la période de l'article et disparaît en dehors. Un historique glissant de dix ans donne la même conclusion.

**AL22.** R² hors échantillon −0,14 face à la moyenne passée, sur 527 mois. Point de méthode : dans 200 histoires simulées SANS prévisibilité, ce R² a
une médiane de +0,05 et un 95e centile de +0,45. Un R² positif sur des rendements annuels chevauchants ne prouve donc rien seul. La prime de terme
approchée est corrélée à 0,78 avec celle de Kim et Wright, déjà disponible (`THREEFYTP10` dans `data/fred_catalog.py`) : inutile de la dupliquer.

**AL23.** Rendement excédentaire à courbe inchangée contre rendement réalisé sur un an, 1972-2025 :

| Maturité | Calculé, moyenne | Réalisé, moyenne | Pente [95 %] | Erreur absolue moyenne |
|---|---:|---:|---:|---:|
| 2 ans | 0,38 % | 0,40 % | 0,71 [0,17 ; 1,18] | 1,2 point |
| 5 ans | 1,18 % | 1,31 % | 1,19 [0,33 ; 1,92] | 4,0 |
| 10 ans | 1,79 % | 2,07 % | 1,91 [0,66 ; 3,00] | 7,6 |

Le calcul informe en moyenne et ne prévoit pas une année donnée. À afficher comme « si rien ne bouge ». La pente est mesurée dans l'échantillon, sur
une période de baisse des taux.

**AL24.** Variations mensuelles de la courbe de la Réserve fédérale 2003-2026 :

| Obligation | Écart-type du mois | Erreur, une sensibilité (taux à 10 ans) | Erreur, six points de courbe |
|---|---:|---:|---:|
| 2 %, 5 ans | 124 pb | 51 pb | 1 pb |
| 3 %, 10 ans | 231 | 10 | 6 |
| 3 %, 30 ans | 439 | 201 | 24 |
| moitié 2 ans, moitié 30 ans | 234 | 105 | 12 |

**AL25.** Obligation à 4 % sur cinq ans, courbe plate à 3 %, probabilité de défaut implicite jusqu'à l'échéance :

| Écart de crédit | Recouvrement 20 % | 40 % | 60 % |
|---|---:|---:|---:|
| 0,5 point | 3,1 % | 4,0 % | 5,8 % |
| 1 point | 6,0 % | 7,9 % | 11,5 % |
| 3 points | 17,2 % | 22,5 % | 32,6 % |
| 8 points | 40,7 % | 53,1 % | 75,9 % |

La règle `écart / (1 − R)` suffit jusqu'à 3 points. La probabilité implicite contient la prime de risque et de liquidité : elle dépasse la
fréquence réelle des défauts. Elle n'a pas été comparée à des défauts observés.

## Sources des données

[Ken French](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html) (base CRSP 10/2026), Yahoo Finance,
[FRED](https://fred.stlouisfed.org/) (DGS*, GS10, CPIAUCSL, THREEFYTP10),
[courbe de la Réserve fédérale](https://www.federalreserve.gov/data/nominal-yield-curve.htm) (Gürkaynak, Sack et Wright),
[courbe AAA de la BCE](https://www.ecb.europa.eu/stats/financial_markets_and_interest_rates/euro_area_yield_curves/html/index.en.html).

## Décision proposée (texte réservé à l'ADR 0067)

L'ADR 0067 sera écrit après la fusion des autres lots : `test_adr_index.py` refuse un numéro qui saute 0053 à 0066.

1. **Toute nouvelle méthode d'allocation passe par `oos_judge.judge`** avant d'être proposée : mêmes mois, frais, impôts, intervalle par blocs,
   correction de Holm, contre 1/N et HRP.
2. **Gardés, non branchés** : bandes de composition (AL6), juge (AL8), pénalité de rotation (AL10), règles de rééquilibrage (AL11), répartition d'un
   versement sans vente (AL12), placement entre enveloppes (AL13), retraits à garde-fous (AL18), courbe de Svensson (AL20), portage et roulement
   (AL23), sensibilités par point de courbe (AL24), défaut implicite (AL25).
3. **Retirés** : AL1, AL2, AL4, AL5, AL7, AL9, AL14, AL15, AL16, AL17 (sans avantage), AL3, AL21, AL22 (écartés). Leur code et les scripts de mesure
   restent au commit `b20ebbd3`.
4. **AL19 existait** (`projection.monthly_needed`).

### Reste à brancher, sur décision de Léon

| Outil | Où | Condition |
|---|---|---|
| `composition_bands` | résultat d'une allocation, à côté des poids | libellé « au moins cette incertitude » : les bandes sont trop étroites |
| `turnover_penalty` | option éteinte de l'objectif « volatilité minimale » | exige les poids détenus |
| `contribution_split` | versement mensuel du patrimoine | arithmétique, pas une consigne |
| `asset_location` | onglet enveloppes | hypothèses de rendement saisies par l'utilisateur |
| `withdraw(guard=True)` | phase de retrait, à côté du retrait fixe | montrer les baisses de retrait autant que l'épuisement |
| `rates_curve`, `key_rate_durations`, `carry_roll` | fiche d'une obligation | une source de courbe : BCE, zone euro AAA (l'OAT a un écart propre) |
| `default_table` | obligation d'entreprise | toujours plusieurs taux de recouvrement |

### Conséquences

- Aucun champion, signal, fonds ni page ne change. Aucune migration, aucune dépendance.
- Les taux d'imposition viennent d'`envelopes.py` : une loi de finances se met à jour à un seul endroit.
