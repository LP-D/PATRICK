# Mesure du risque : 25 idées jugées contre la VaR filtrée (lot 6, 2026-12-26)

**Résultat : le plus gros gain ne demande aucun modèle nouveau.** La VaR historique filtrée actuelle s'améliore nettement avec deux réglages
déjà codés : volatilité GARCH au lieu d'EWMA, et 1 000 jours au lieu de 250. Aucun des modèles plus savants ne fait mieux de façon établie que
ce réglage-là, en place depuis le 27/12. Six idées sont gardées, et une septième avec réserve, sans être branchées. Rien ici n'est un conseil d'achat ou de vente.

La VaR à 95 % est la perte dépassée un jour sur vingt ; l'ES est la perte moyenne ces jours-là.

## 1. Comment c'est mesuré

- **Portefeuilles d'exemple**, fixés avant toute mesure, faits d'actifs publics. Ce ne sont les positions de personne.
  - Indices : `^GSPC` 50 %, `^GDAXI` 20 %, `^FTSE` 15 %, `^N225` 15 %.
  - Équilibré : `^GSPC` 40 %, `IEF` 40 %, `GC=F` 10 %, `EEM` 10 %.
  - Actions US : AAPL, MSFT, JPM, XOM, JNJ, KO, CAT, BA à parts égales.
  - Actions Europe : MC, SAN, TTE, BNP, AIR (Paris), SIE, SAP (Francfort), ASML (Amsterdam) à parts égales.
  - Diversifié : `^GSPC` 40 %, `GC=F` 20 %, `HG=F` 20 %, `BTC-USD` 20 %.
- **Données** : clôtures Yahoo déjà stockées, jusqu'au 24/12/2026, en lecture seule. Rendements en monnaie locale, poids constants.
- **Hors échantillon** : chaque VaR ne connaît que la veille. Jours jugés, les mêmes pour tous les modèles : 4 927, 4 684, 5 285, 4 959 et 1 702.
- **Référence** : `filtered_var` avec volatilité EWMA et fenêtre de 250 jours.
- **Score** : Fissler et Ziegel (RM5), qui juge VaR et ES ensemble. Un écart négatif veut dire mieux que la référence. L'écart est moyenné
  sur les portefeuilles de chaque jour, puis testé par Diebold et Mariano. `p Holm` corrige des modèles essayés à un même niveau.
- **Seuil de décision** : p < 5 % après correction, et un gain qui survit au contrôle de même volatilité et de même fenêtre.

Deux ajouts ont été faits après une première lecture, et comptent donc comme tels : la VaR GARCH à 1 000 jours, pour séparer l'effet des queues
de celui de la fenêtre, et la comparaison de RM19 aux replis de même ampleur. Pour RM22, la première version avait des fenêtres qui se
recouvraient et n'était pas testable ; elle a été refaite sans recouvrement.

## 2. VaR et ES : tous les modèles

Dépassements en % : indices / équilibré / actions US / actions Europe / diversifié. « Rejets » : portefeuilles sur 5 où p < 5 % pour Kupiec
(fréquence) et pour le quantile dynamique (RM6).

### À 95 %

| Modèle | Dépassements | Rejets Kupiec | Rejets RM6 | Écart de score | p Holm |
|---|---|---|---|---|---|
| Filtrée EWMA, 250 j (référence) | 5,20 / 5,23 / 5,01 / 5,08 / 5,35 | 0 | 4 | 0 | |
| Historique simple | 5,68 / 4,89 / 5,22 / 5,44 / 4,88 | 1 | 4 | +0,113 | < 0,001 |
| Filtrée EWMA, 1 000 j | 5,20 / 4,93 / 4,98 / 5,04 / 5,23 | 0 | 5 | −0,015 | 0,004 |
| Filtrée GARCH, 250 j | 5,13 / 5,02 / 5,07 / 5,00 / 5,35 | 0 | 4 | −0,026 | < 0,001 |
| **Filtrée GARCH, 1 000 j** | 5,30 / 4,80 / 5,00 / 4,96 / 5,23 | 0 | 4 | **−0,031** | < 0,001 |
| RM1 valeurs extrêmes, EWMA | 5,50 / 5,02 / 5,09 / 5,26 / 5,35 | 0 | 4 | −0,016 | 0,002 |
| RM1 valeurs extrêmes, GARCH | 5,46 / 4,82 / 5,26 / 5,18 / 5,29 | 0 | 4 | −0,033 | < 0,001 |
| RM2 seuil automatique, EWMA | 5,46 / 4,85 / 4,98 / 5,08 / 5,52 | 0 | 4 | −0,016 | 0,002 |
| RM3 CAViaR symétrique | 5,30 / 4,97 / 5,03 / 5,26 / 5,64 | 0 | 4 | −0,027 | 0,008 |
| RM3 CAViaR asymétrique | 5,64 / 4,78 / 5,24 / 5,14 / 5,70 | 1 | 2 | −0,044 | < 0,001 |
| RM4 GARCH estimé par le score | 5,20 / 4,82 / 4,69 / 5,08 / 5,58 | 0 | 4 | −0,030 | 0,002 |
| RM4 GAS à un facteur | 4,24 / 4,74 / 4,20 / 4,32 / 5,29 | 3 | 3 | −0,026 | 0,055 |
| RM11 VaR à facteurs | 5,26 / 5,27 / 5,05 / 5,14 / 5,35 | 0 | 4 | −0,008 | 0,118 |
| RM12 vigne | 5,76 / 5,23 / 4,47 / 4,52 / 6,23 | 2 | 5 | −0,012 | 0,250 |
| RM12 contrôle : lignes filtrées sans copule | 4,95 / 5,27 / 4,47 / 4,52 / 5,93 | 0 | 5 | −0,012 | 0,250 |
| RM16 pooling d'entropie | 6,58 / 6,11 / 6,19 / 6,13 / 6,29 | 5 | 5 | +0,019 | 0,151 |

### À 99 %

| Modèle | Dépassements | Rejets Kupiec | Rejets RM6 | Écart de score | p Holm |
|---|---|---|---|---|---|
| Filtrée EWMA, 250 j (référence) | 1,04 / 0,96 / 1,04 / 1,01 / 0,94 | 0 | 2 | 0 | |
| Historique simple | 1,14 / 0,92 / 1,19 / 1,19 / 0,94 | 0 | 5 | +0,143 | 0,010 |
| Filtrée EWMA, 1 000 j | 1,12 / 1,00 / 1,19 / 1,05 / 1,06 | 0 | 3 | −0,058 | < 0,001 |
| Filtrée GARCH, 250 j | 0,97 / 0,92 / 1,02 / 0,99 / 0,88 | 0 | 2 | −0,051 | < 0,001 |
| **Filtrée GARCH, 1 000 j** | 1,14 / 0,96 / 1,15 / 1,03 / 1,00 | 0 | 2 | **−0,094** | < 0,001 |
| RM1 valeurs extrêmes, EWMA | 1,10 / 1,15 / 1,08 / 1,13 / 1,12 | 0 | 4 | −0,059 | < 0,001 |
| RM1 valeurs extrêmes, GARCH | 1,14 / 1,00 / 1,17 / 1,03 / 0,94 | 0 | 2 | −0,097 | < 0,001 |
| RM2 seuil automatique, EWMA | 1,14 / 1,02 / 1,06 / 1,13 / 1,06 | 0 | 4 | −0,059 | < 0,001 |
| RM3 CAViaR symétrique | 1,32 / 1,35 / 1,21 / 1,33 / 1,12 | 3 | 4 | −0,095 | 0,002 |
| RM3 CAViaR asymétrique | 1,46 / 1,13 / 1,59 / 1,59 / 1,06 | 3 | 4 | −0,085 | 0,053 |
| RM4 GARCH estimé par le score | 1,16 / 1,28 / 1,14 / 1,29 / 1,18 | 1 | 3 | −0,111 | < 0,001 |
| RM4 GAS à un facteur | 0,99 / 1,17 / 0,79 / 0,91 / 1,23 | 0 | 2 | −0,052 | 0,232 |
| RM11 VaR à facteurs | 1,04 / 0,96 / 1,02 / 1,01 / 1,00 | 0 | 3 | −0,009 | 0,335 |
| RM12 vigne | 1,14 / 0,90 / 1,08 / 0,97 / 1,29 | 0 | 4 | −0,073 | 0,003 |
| RM12 contrôle : lignes filtrées sans copule | 1,01 / 0,98 / 1,02 / 0,93 / 1,23 | 0 | 4 | −0,065 | 0,005 |
| RM16 pooling d'entropie | 1,73 / 1,49 / 1,51 / 1,43 / 1,65 | 5 | 5 | +0,035 | 0,321 |

### D'où vient le gain

Écart de score du modèle moins son contrôle (p non corrigé).

| Comparaison | 95 % | 99 % |
|---|---|---|
| RM1 contre filtrée, EWMA 1 000 j | −0,001 (p 0,29) | −0,001 (p 0,70) |
| RM1 contre filtrée, GARCH 1 000 j | −0,001 (p 0,01) | −0,003 (p 0,38) |
| RM2 contre RM1 à seuil fixe de 10 % | −0,000 (p 0,86) | +0,001 (p 0,69) |
| RM3 asymétrique contre filtrée GARCH 1 000 j | −0,013 (p 0,08) | +0,009 (p 0,76) |
| RM4 GARCH contre filtrée GARCH 1 000 j | +0,001 (p 0,72) | −0,018 (p 0,22) |
| RM12 vigne contre mêmes lignes sans copule | +0,000 (p 0,84) | −0,008 (p 0,16) |
| Filtrée GARCH, 250 j contre 1 000 j | +0,005 (p 0,34) | +0,043 (p 0,001) |

- **Les valeurs extrêmes n'ajoutent presque rien** à fenêtre et volatilité égales. Le seul écart établi, à 95 %, vaut 0,001.
- **CAViaR asymétrique** a le meilleur score à 95 % mais dépasse trop souvent à 99 % (jusqu'à 1,59 %, rejeté 3 fois sur 5).
- **Aucun modèle ne passe tous les tests.** À 95 %, la référence comme le meilleur réglage sont rejetés 4 fois sur 5 par RM6 : leur
  fréquence est juste, mais leurs dépassements restent en partie prévisibles.

## 3. Les autres mesures

- **RM7, multi-quantiles** : taille juste en simulation (4,7 % pour 5 %), puissance de 55 % contre une Student à 3 degrés sur 1 000 jours. Sur
  les cinq portefeuilles il ne rejette rien, pas même l'historique simple (p de 0,11 à 0,60), que le score et RM6 distinguent.
- **RM8, expectile** : meilleur filtré que brut sur les cinq portefeuilles (+6 à +31 %), mais établi sur un seul. Il départage moins que RM5.
- **RM9, CoVaR** : les jours où une ligne passe sous sa VaR à 95 %, le portefeuille devrait passer sous la CoVaR 5 % du temps ; il le fait
  17,9 % du temps. C'est mieux que la VaR ordinaire (50,2 %), pas mieux qu'une simple droite de régression (19,1 % ; p 0,37).
- **RM10, perte marginale** : erreur moyenne de 0,84 point de perte, contre 0,79 pour le bêta. L'intervalle à 95 % contient la suite 38 % du temps.
- **RM11, part commune** : médiane de 77 % (indices), 92 % (équilibré), 82 % (US), 33 % (Europe), 36 % (diversifié). L'Europe est
  sous-estimée : ses clôtures précèdent celle de New York.
- **RM13, scénario conditionnel** : pour un choc de taux, il explique 5 % du mouvement hebdomadaire du portefeuille, contre 2 % avec les autres
  facteurs figés (p 0,46) et sans battre « rien ne bouge » (p 0,31). Pour un choc d'actions, 88 % dans les deux cas. La fourchette à 90 % ne
  contient la réalité que 74 à 81 % du temps.
- **RM14, résistance inverse** : comparé à la pire période de 21 jours de l'année suivante (97 cas), le choc calculé a une ressemblance
  (cosinus) de 0,88, contre 0,84 pour le choc uniforme de la page (p 0,003). Un choc proportionnel à la volatilité fait aussi bien (0,89 ;
  p 0,68). Pertes de 10 % en 21 jours : 22 observées, 37 attendues par la loi normale, 32 par une Student à 4 degrés.
- **RM15, crises transposées** : 119 couples titre-crise, erreur moyenne de 13,5 points, contre 16,8 pour la moyenne des autres titres. Mieux
  dans 5 crises sur 6, moins bien pour le covid ; p 0,12 avec six crises.
- **RM17, repli à un an** : 506 cas sur 21 années. Erreur (CRPS) 0,0655, contre 0,0721 sans la volatilité du jour (p 0,053) et 0,0681 par
  rééchantillonnage (p 0,46). La fourchette censée contenir 50 % des replis en contient 38 %.
- **RM18, repli anormal** : 13,8 % de fausses alarmes pour 5 % annoncés (16,5 % par blocs), presque toutes lors de baisses générales : 70 %
  des séries en 2007-2008, 48 % en 2019-2020. L'alarme signale le marché, pas la stratégie.
- **RM19, durée sous l'eau** : probabilité de n'avoir pas retrouvé le plus haut.

| Délai | Annoncé | Observé | Erreur (Brier) | Fréquence passée | p | Fréquence des replis de même ampleur | p |
|---|---|---|---|---|---|---|---|
| 6 mois | 66 % | 72 % | 0,135 | 0,204 | 0,001 | 0,143 | 0,27 |
| 1 an | 52 % | 57 % | 0,161 | 0,255 | 0,009 | 0,179 | 0,06 |
| 2 ans | 38 % | 37 % | 0,162 | 0,253 | non testable | 0,198 | non testable |

- **RM20 et RM21, covariances** (20 actions, 252 jours, 275 mois). Les deux font perdre par rapport au rétrécissement linéaire actuel.

| Estimateur | Score gaussien | p | Erreur des contributions | p | Changement mensuel des contributions | Volatilité du portefeuille de variance minimale | p |
|---|---|---|---|---|---|---|---|
| Ledoit-Wolf linéaire (actuel) | −7,607 | | 0,215 | | 0,041 | 13,38 % | |
| RM20 débruitée | −7,591 | 0,004 | 0,212 | 0,19 | 0,041 | 13,58 % | < 0,001 |
| RM21 non linéaire | −7,601 | 0,17 | 0,216 | 0,03 | 0,042 | 13,48 % | < 0,001 |
| Empirique | −7,569 | < 0,001 | 0,216 | 0,01 | 0,042 | 13,64 % | < 0,001 |

- **RM22, clôtures décalées** (6 indices, 21 années). Corrélation hebdomadaire moyenne de l'année suivante : 0,64. Annoncée : 0,50 au jour
  le jour, 0,73 corrigée, 0,66 en hebdomadaire. Erreur 0,182, 0,136 et 0,122 ; la correction n'est pas établie (p 0,11) et corrige trop.
- **RM23, change** (moitié US, moitié Europe, vu en euros, 22 années). Les devises portent −3 à 21 % de la variance, médiane 7 %. Une
  couverture totale change la volatilité de −14 à +6 %, et l'augmente 4 années sur 22. L'effet d'une année prévoit mal le suivant : erreur
  de 3,3 points, contre 3,7 en supposant un effet nul.
- **RM24, groupes de lignes** (25 lignes). Environ 13 groupes, 5,9 en nombre effectif. L'année suivante, la corrélation est de 0,54 dans les
  groupes et de 0,18 entre eux, dans le bon ordre 21 années sur 21. La composition bouge : indice de Rand ajusté de 0,37.
- **RM25, fourchette des modèles non rejetés**. À 95 %, l'écart médian entre la VaR la plus haute et la plus basse est de 22 à 41 % ; à 99 %, de
  27 à 59 %. La basse est dépassée 5,7 à 8,3 % du temps (pour 5), la haute 3,3 à 4,0 %. La médiane bat la référence, mais pas la filtrée GARCH
  à 1 000 jours (p 0,13 et 0,05, dans le mauvais sens).

## 4. Verdicts

| Code | Verdict | Raison |
|---|---|---|
| RM1 valeurs extrêmes | sans avantage | le gain vient de la fenêtre et du GARCH |
| RM2 seuil automatique | sans avantage | même score que le seuil fixe |
| RM3 CAViaR | sans avantage | pas établi contre le GARCH à 1 000 jours ; trop de dépassements à 99 % |
| RM4 VaR et ES conjointes | sans avantage | bat la référence, pas le GARCH à 1 000 jours |
| RM5 score et test | **gardé** | outil de mesure ; départage là où les fréquences se ressemblent |
| RM6 quantile dynamique | **gardé** | voit des dépassements prévisibles que Kupiec ne voit pas |
| RM7 multi-quantiles | sans avantage | ne distingue aucun modèle sur données réelles |
| RM8 expectiles | sans avantage | départage moins que RM5 |
| RM9 CoVaR | écarté | 17,9 % de dépassements pour 5 % annoncés |
| RM10 perte marginale | sans avantage | pas mieux que le bêta |
| RM11 VaR à facteurs | sans avantage | p 0,12 et 0,34 |
| RM12 vigne | sans avantage | même score sans copule |
| RM13 scénario conditionnel | sans avantage | pas mieux que les facteurs figés déjà affichés |
| RM14 résistance inverse | **gardé** | plus proche des vraies chutes que le choc uniforme |
| RM15 crises transposées | sans avantage | meilleur en moyenne, non établi avec six crises |
| RM16 pooling d'entropie | écarté | trop de dépassements partout |
| RM17 repli conditionnel | sans avantage | pas établi, fourchette trop étroite |
| RM18 repli théorique | écarté | trois fois trop de fausses alarmes |
| RM19 durée sous l'eau | **gardé avec réserve** | bat la fréquence passée, pas établi contre les replis de même ampleur |
| RM20 débruitage | écarté | moins bon que l'actuel |
| RM21 rétrécissement non linéaire | écarté | moins bon que l'actuel |
| RM22 clôtures décalées | sans avantage | non établi ; l'hebdomadaire suffit |
| RM23 change | **gardé** | décomposition descriptive, rien d'équivalent en place |
| RM24 groupes | **gardé** | regroupement qui tient l'année suivante |
| RM25 fourchette | **gardé** | montre l'incertitude du modèle, aujourd'hui invisible |

## 5. Décision (proposée)

1. **Gardés**, en fonctions pures, sans rien brancher :
   - `compare_fz`, `fz_loss` (RM5) et `dynamic_quantile` (RM6) : juger une VaR et une ES ;
   - `model_range` (RM25) : fourchette des modèles non rejetés ;
   - `reverse_stress` (RM14) : le choc le plus vraisemblable pour une perte donnée ;
   - `currency_risk` (RM23) et `exposure_groups` (RM24) : part des devises, lignes qui font un seul pari ;
   - `not_recovered` (RM19), avec réserve : probabilité de rester sous le plus haut.
2. **Retirés** : les 18 autres. Code complet au commit `7037730c`.
3. **La VaR filtrée de la page Risque passe au GARCH à 1 000 jours** (décision de Léon, 27/12/2026), dans le bloc « VaR selon la volatilité du
   moment ». La VaR principale de la page reste l'historique simple : elle n'a jamais été filtrée.

### Reste à brancher sur la page Risque

- **Fait** : VaR filtrée au GARCH sur 1 000 jours (`risk_models.var_models`). Il faut 1 750 jours d'historique commun : 500 pour le GARCH, 1 000
  pour la fenêtre, 250 à juger. En dessous, la fenêtre reste de 250 jours, et sous 850 jours seule la version EWMA est montrée.
- Bloc « modèles de VaR » : ajouter le score RM5, le test RM6 et la fourchette RM25.
- Bloc des chocs : ajouter la résistance inverse, avec sa probabilité présentée comme un ordre de grandeur.
- Nouveau bloc : part des devises et groupes de lignes, décrits sur la période et non prévus.
- RM19 : afficher l'incertitude (5 à 6 points d'écart à 6 mois et à un an).

### Conséquences

- Aucune migration, aucune dépendance, seul code existant modifié : la fenêtre du GARCH et son affichage.
- À revoir si l'univers dépasse une centaine de lignes (RM20, RM21) ou après une nouvelle crise (RM15).

## 6. Limites

- Les cinq portefeuilles se recoupent, et tous contiennent les mêmes crises. Vingt ans ne font que quelques crises indépendantes.
- Les actions choisies existent encore aujourd'hui : biais du survivant. Il touche tous les modèles, mais pas forcément autant.
- RM20 et RM21 sont jugés à 20 lignes pour 252 jours. Leur intérêt théorique est surtout au-delà ; ce cas n'a pas été mesuré.
- Holm corrige par niveau, pas sur l'ensemble du lot.

## 7. Refaire les mesures

Le code écarté et le script d'étude ne sont pas gardés dans la version finale, selon la règle du lot. Ils sont complets et testés au commit
`7037730c` de la branche. Depuis `patrick/`, à ce commit :

```
python scripts/risk_study.py prix.parquet . freeze
python scripts/risk_study.py prix.parquet sortie forecasts
python scripts/risk_study.py prix.parquet sortie tails        # puis scenarios, drawdowns, covariance
```
