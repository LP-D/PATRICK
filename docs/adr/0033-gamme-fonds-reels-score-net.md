# ADR 0033 — Fonds réels : une gamme preuve x horizon, classée par l'avantage net attendu après frais

Date : 2026-11-29. Statut : acceptée. Code : `fund/signal_score.py` (nouveau : le facteur), `fund/selection.py` (`Policy.proof`, `Policy.rank`,
`Policy.one_per_target`, `select_models(admit=, trade_cost=)`, motif `duplicate`), `fund/autopilot.py` (`Settings.cash_only`, `RETAIL_CLASSES`,
`_fit_minimums`, motifs `share_price` et `cash_only`, filtre d'enveloppe avant le plafond), `fund/real_funds.py` (`PROOFS`, `BANDS`, `variants`,
`all_names`, `setup(full_range=)`), `cli.py` (`patrick fund real-setup --gamme`), `webapp/routes/fund.py`, `templates/fonds.html` (case « toute
la gamme »), `templates/_fund_autopilot_preview.html` (colonne Score), `webapp/i18n/fund.py`.
Tests : `tests/fund/test_fund_real_range.py`, `tests/fund/test_fund_min_position.py`.

## Contexte

Le 28/11, les deux fonds réels (`PEA Tous signaux`, `CTO Tous signaux`, ADR 0026, 5 000 €, 1 € par ordre) ont été créés sur PC_de_LPD. Leur plan
montrait quatre défauts :

1. **Hermès jamais acheté** : l'action vaut environ 1 280 €, chacune de ses trois règles recevait 224 € ; les ordres sont en actions entières
   (`service.py`, « montant insuffisant pour une action entière ») : 13 % du PEA restait en liquidités.
2. **Le CTO tombé à 4 positions** au lieu d'une vingtaine : tant qu'une position restait sous 200 €, la boucle retirait le DERNIER du
   classement, pas le modèle sous le minimum ; un modèle très volatil (donc petit en volatilité inverse) vers la 5e place faisait sortir, un à
   un, une vingtaine de modèles classés derrière lui.
3. **Le même titre plusieurs fois** : Hermès à 2, 7 et 20 jours, trois positions qui se chevauchent sur un même sous-jacent.
4. **Un CTO non reproductible** : `^SKEW` et `^FVX` (indices, en CFD : ADR 0028) et Reliance (Bombay, en roupies) ne s'achètent pas chez un
   courtier grand public comme Trade Republic.

S'y ajoutait un défaut voisin : le plafond de 60 modèles s'appliquait AVANT le filtre de l'enveloppe ; il se remplissait de cellules que le
PEA (ou désormais le CTO au comptant) refuse ensuite.

Demande de Léon (29/11) : corriger les quatre, créer d'autres fonds PEA et CTO « avec différentes règles, horizons 1, 2, 3 jours et plus, ceux
qui respectent une p-value ou aucune, du plus restrictif au moins », et choisir les signaux traités « avec un facteur bien choisi ».

## Décision

### Le facteur : avantage net attendu après frais (`fund/signal_score.py`)

Un fonds de 5 000 € ne finance qu'une quinzaine de positions : le classement décide de ce qui est tradé. L'ancien classement (testés d'abord,
puis p de Diebold-Mariano croissante) ignorait la taille de l'avantage, la précision de sa mesure, la fréquence des paris et les frais. Le
facteur estime ce que rapporte la règle d'un modèle par an, frais déduits, rapporté au risque du capital qu'on lui confie :

`score = racine(252) x [2 x avantage x racine(f (1 - f)) / racine(h) - entrées par séance x 2 x frais / (taille x σ)]`

- **avantage** : AUC de direction du holdout moins 0,5, rétrécie vers le hasard par bayésien empirique. Sous le hasard, l'AUC de `n`
  prédictions a une variance `1 / (3 n)` (Hanley-McNeil) ; les labels d'horizon `h` se chevauchent, ce qui la gonfle d'un facteur de
  Bartlett `I = 1 + 2 somme_{k<h} (1 - k/h) rho^k`, `rho = 1 - 2 x changements de sens par séance` (persistance des prédictions du
  holdout) : `I = h` pour des prédictions figées, 1 pour des prédictions qui changent au hasard. La dispersion réelle des compétences
  `tau2` se lit sur toutes les cellules du périmètre arrivées au critère d'AUC, par la méthode des moments pondérée par la précision et
  centrée sur le hasard (`(somme w (AUC - 0,5)² - k) / somme w`, `w = 1 / bruit`, au moins `0,01²`) ; l'avantage retenu est
  `(AUC - 0,5) x tau2 / (tau2 + bruit)`. La loi a priori est centrée sur le hasard et non sur l'AUC moyenne des champions (0,52 à 0,55) :
  les champions sont promus en partie sur le holdout, leur AUC y est flattée.
- **racine(h)** : la corrélation du signal avec le mouvement à `h` séances (`2 x avantage`, le D de Somers) ne vaut que `/ racine(h)` par
  séance ; un horizon court fait plus de paris.
- **racine(f (1 - f))**, `f` la part du holdout en signal de hausse : un fonds sans vente à découvert ne gagne que quand il est acheté, et un
  modèle qui dit toujours « hausse » n'apporte aucun timing.
- **frais** : une entrée par série de signaux de hausse du holdout (un signal de même sens renouvelle sans ordre, un signal opposé ferme :
  `systematic.decide_directional`), 2 € l'aller-retour, rapportés au risque quotidien d'une position de la taille minimale (200 €, prudent :
  couvre aussi l'écart achat-vente) et de volatilité `REF_DAILY_VOL` = 1,75 % (médiane des actions de la base). En volatilité inverse, `taille x σ`
  est le même pour toutes les positions : le coût ne dépend pas de l'actif.

Un score négatif dit que les frais mangeraient l'avantage estimé ; le classement reste celui du moins mauvais, et l'aperçu du pilote affiche le
score et ses composantes (colonne Score, info-bulle). Un signal « plat » (moins de 5 % ou plus de 95 % des séances du holdout à la hausse,
motif `flat`) est écarté au lieu d'être classé : sans gain ni frais, son score nul le mettrait devant tous les signaux dont les frais
dépassent le gain estimé, alors qu'il n'achèterait jamais rien (AIG h20 passait ainsi en tête du CTO dans un premier essai).

**Calibrage sur la base de PC_de_LPD (29/11).** Premier essai avec `n / h` observations indépendantes et une moyenne non pondérée : le bruit
prédit dépassait la dispersion observée des AUC dès 5 jours (h30 : bruit 0,034 pour une dispersion totale de 0,019), `tau2` tombait au
plancher, toutes les AUC étaient ramenées à 0,5 et le classement ne voyait plus que les frais. Avec le facteur de Bartlett, le bruit reste
sous la dispersion observée à chaque horizon et la dispersion réelle qui en ressort est stable : `tau2` entre 0,0014 et 0,0025 de 1 à 20
jours (0,005 à 30), un écart-type de compétence de 4 à 5 points d'AUC, rétrécissement moyen de 0,59 à 1 jour, 0,32 à 5, 0,23 à 20
(estimation non pondérée sur tous les champions). Comme `tau2` diffère selon l'horizon, il est estimé horizon par horizon dans le
périmètre du fonds (sur tous les horizons à la fois sous 30 cellules) : un même modèle garde le même score dans un fonds de tous horizons et
dans celui de sa bande. Avec la pondération par la précision, dans le PEA : une AUC de 0,83 à 20 jours (Eramet) est ramenée à un avantage de
0,11, une AUC de 0,79 à 30 jours (Covivio) à 0,19, une AUC de 0,55 à 2 jours (AXA) à 0,004.

**Ce que dit le score aujourd'hui.** Avec la taille de référence de 200 €, AUCUN signal retenu n'a un score positif (PEA Tous signaux : de
-0,00 à -0,36 ; CTO Tous signaux : de -0,03 à -0,16 ; les fonds `Significatifs`, aux signaux plus agités, descendent jusqu'à -1,9) : à 1 €
l'ordre sur des positions de quelques centaines d'euros, les frais dépassent l'avantage estimé, même pour les signaux les plus calmes (3 à 13
entrées par an). C'est la lecture « mangé par les frais » de l'ADR 0030. Le score n'en reste pas moins le bon classement (le moins mauvais
d'abord) ; les fonds réels jugeront en vrai. Ce sont les signaux longs à forte AUC (Covivio, Enel, Eramet, Tesco à 20-30 jours) qui
s'approchent de l'équilibre.

Les profils du holdout (n, part de hausse, entrées) sont lus une fois par essai et gardés en mémoire du processus (un essai ne change jamais) ;
au-delà de 2 000 essais, une lecture unique du holdout entier (13 s sur la base de 77 Go) remplace les lectures par essai (4,5 ms chacune).

### Les quatre défauts

1. **Prix d'une action** : la taille minimale d'un titre au comptant est le prix d'une action entière plus les frais (`share_floor`) ; sous ce
   prix, motif `share_price`, la place revient au suivant. Une position seule sous `min_position` reste financée (budget plus petit que le
   minimum, comportement d'avant) ; une action plus chère que tout le budget, non.
2. **Boucle de taille minimale** (`_fit_minimums`) : tant qu'un modèle n'atteint pas son minimum, le moins bien classé de CEUX-LÀ est retiré
   (jamais un modèle bien dimensionné à sa place) et le suivant de la file entre.
3. **Une position par actif** (`Policy.one_per_target`) : l'horizon le mieux classé, les autres sortent avec le motif `duplicate`.
4. **CTO au comptant** (`Settings.cash_only`) : actions et ETF au comptant des places américaines et européennes (`RETAIL_CLASSES` :
   `equities_us`, `equities_europe`), ni CFD, ni indice, ni devise, ni matière première, ni crypto, ni place asiatique. Revient sur l'ADR 0028
   pour le seul fonds réel CTO (« le reste en CFD à l'achat ») : un fonds « reproductible » doit pouvoir être refait chez un courtier
   grand public. Les gammes quant gardent les CFD.

Le filtre d'enveloppe (`admit`) passe désormais AVANT le plafond `max_models`, pour tous les fonds : un fonds PEA de la gamme par classe
(ADR 0028) peut donc retenir plus de modèles qu'avant.

### La gamme

Pour chaque enveloppe, trois niveaux de preuve x quatre bandes d'horizons = 12 fonds, 24 en tout (dont les deux d'origine) :

| Preuve (`proof`) | Exige | Nom |
|---|---|---|
| `none` | AUC de direction du holdout > 0,5 | `Tous signaux` |
| `dm` | + Diebold-Mariano unilatéral p < 0,05 sur le holdout | `Significatifs` |
| `tested` | + la cible survit à Benjamini-Hochberg (alpha 0,10) | `Robustes` |

Bandes : tous horizons (sans suffixe), `1-3 j` (1, 2, 3), `5-10 j` (5, 7, 10), `15-30 j` (15, 20, 30). Exemple : `CTO Significatifs 5-10 j`.
Tous : 5 000 €, 1 € par ordre, position minimale 200 €, 60 modèles examinés, achat seulement, classement par le score, une position par actif.
`patrick fund real-setup --gamme --create` (ou la case « toute la gamme » de /fonds) crée ou reprend les 24 ; sans `--gamme`, les deux d'origine.
Un fonds repris prend les réglages de la gamme (les deux fonds d'origine passent au score, au comptant pour le CTO, une position par actif).

## Conséquences

- Les deux fonds d'origine changent de modèles : les règles des modèles qui sortent sont retirées (positions ouvertes fermées à leur échéance),
  celles des nouveaux démarrent le jour même (règles à sens unique). Ils n'avaient encore aucun ordre au 28/11.
- Créer la gamme sur UN seul PC (les fonds se fusionnent par stratégie entre PC : la créer sur les deux ferait des doublons).
- 24 fonds de plus au cycle quotidien du pilote : la sélection est lue pour chacun ; les profils du holdout sont partagés en mémoire.
- Le score est une estimation : il repose sur l'AUC du holdout (une seule période), une volatilité de référence et une correspondance
  approchée entre AUC et rendement. Il sert à classer, pas à promettre un rendement ; le P&L réel des fonds le jugera.
- Les niveaux `Significatifs` et `Robustes` peuvent n'avoir aucun candidat certains jours : le fonds reste alors en liquidités. Plan du
  28/11 (positions financées) :

  | Fonds | Tous horizons | 1-3 j | 5-10 j | 15-30 j |
  |---|---|---|---|---|
  | PEA Tous signaux / Significatifs / Robustes | 16 / 10 / 2 | 16 / 5 / 1 | 15 / 4 / 2 | 16 / 2 / 0 |
  | CTO Tous signaux / Significatifs / Robustes | 11 / 12 / 4 | 13 / 12 / 1 | 14 / 12 / 4 | 11 / 2 / 0 |

  Les signaux qui passent Diebold-Mariano sont surtout courts et agités : `CTO Significatifs` retient des modèles de 13 à 53 entrées par an
  (scores de -0,39 à -1,91), contre 3 à 8 pour `CTO Tous signaux` (-0,11 à -0,24).
- Avant : PEA 9 positions dont 3 sur Hermès (jamais achetées), CTO 4 positions dont 2 indices en CFD et une action indienne.
