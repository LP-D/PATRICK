# Cours : l'économétrie d'une série financière

Ce document explique **ce que calcule la page Économétrie** (`/econometrie`) et l'onglet Multivarié de `/exploration`, avec les mathématiques qui les fondent. Il suit l'ordre des onglets. Il suppose que vous connaissez la moyenne, la variance et la corrélation ; tout le reste est défini quand il apparaît.

**Comment lire les formules.** Elles sont écrites en texte simple : `x_t` se lit « x à la date t », `x_{t-1}` « x à la date précédente », `Σ` est une somme, `σ²` une variance, `E[·]` une espérance (une moyenne théorique), `Var(·)` une variance théorique, `ln` le logarithme népérien. Un encadré « À retenir » résume chaque section.

**Sources des chiffres.** Les exemples « simulés » viennent de processus dont on connaît les paramètres (fonctions de `patrick/econometrics/simulate.py`, graine fixe : on peut les rejouer, les tests du dépôt le font). Les exemples « réels » viennent de la page elle-même, mesurés le 2026-11-03 sur `^GSPC` (S&P 500, Yahoo Finance) du 2016-11-04 au 2026-11-03, 2 512 rendements journaliers.

---

## Table des matières

0. Vue d'ensemble et règles de la maison
1. Les données : de la cotation à la série étudiée
2. Stationnarité et racine unitaire
3. Dépendance dans le temps
4. Moyenne conditionnelle : AR, MA, ARMA, ARIMA
5. Variance conditionnelle : ARCH, GARCH et famille
6. Régimes : Markov-switching et HMM
7. Prévision hors échantillon et comparaison de modèles
8. Multivarié : VAR, Johansen, VECM, DCC
9. Pièges : la check-list
10. Ce qui n'est pas fait, et pourquoi
11. Carte du code
12. Exercices avec la page
13. Références

---

## 0. Vue d'ensemble et règles de la maison

### La question posée à une série de rendements

Un rendement journalier `r_t` se décompose en deux parties :

```
r_t = μ_t + σ_t · z_t
```

- `μ_t` est la **moyenne conditionnelle** : ce qu'on peut prévoir du rendement de demain à partir du passé. Sur des rendements journaliers, elle est presque toujours indiscernable d'une constante.
- `σ_t²` est la **variance conditionnelle** : l'amplitude attendue du mouvement de demain, sachant le passé. Elle est, elle, très prévisible : les périodes agitées se regroupent.
- `z_t` est un choc imprévisible, de moyenne 0 et de variance 1.

« Conditionnel » veut dire « sachant l'information disponible à la date précédente ». Les onglets de la page répondent chacun à une question sur cette décomposition :

| Onglet | Question |
|---|---|
| Stationnarité | La série garde-t-elle les mêmes propriétés dans le temps ? Y a-t-il une rupture ? |
| Dépendance | Le passé de la série informe-t-il sur son futur, pour la moyenne, pour la variance, ou d'une façon non linéaire ? |
| Moyenne | Un modèle ARMA bat-il la simple constante ? |
| Variance | Quel modèle de variance décrit le mieux la série, et avec quelle asymétrie, quelle persistance ? |
| Régimes | La série change-t-elle d'état (calme / stress) ? |
| Prévision | Quel modèle de variance **prévoit** le mieux, hors échantillon, et la différence est-elle réelle ? |
| Multivarié (`/exploration`) | Plusieurs séries se répondent-elles (VAR) ou restent-elles liées à long terme (cointégration) ? |

### Les quatre règles de la page

1. **Descriptif contre prévision.** Un modèle ajusté sur *tout* l'échantillon décrit le passé ; il ne le prévoit pas, car ses paramètres ont « vu » les jours qu'il prétend expliquer. Les ajustements pleine période portent le bandeau « lecture descriptive, pas une prévision ». Seul l'onglet Prévision réestime sur le passé uniquement.
2. **Le verdict d'abord, dit tel quel.** La première ligne d'un résultat est la conclusion : « aucun modèle ne bat la constante », « 3 modèles sur 9 n'ont pas convergé ». La page ne cherche pas un gagnant quand il n'y en a pas.
3. **Compter les essais.** Si l'on essaie 20 modèles sur 66 séries, quelques-uns « gagnent » par hasard. La page affiche le nombre de spécifications essayées et corrige les p-values (§4 et §7).
4. **Montrer les échecs.** Un modèle qui n'a pas convergé reste dans le tableau avec son message ; on ne le retire pas.

> **À retenir.** Une série de rendements = une moyenne presque constante + une variance très structurée. La page vérifie chaque affirmation par un test, compte ses essais, et sépare ce qui décrit le passé de ce qui prévoit l'avenir.

---

## 1. Les données : de la cotation à la série étudiée

### 1.1 Le log-rendement

À partir d'un prix `P_t`, la page utilise par défaut le **log-rendement** :

```
r_t = ln(P_t) − ln(P_{t-1}) = ln(P_t / P_{t-1})
```

Raisons : pour de petites variations, `ln(1 + x) ≈ x`, donc le log-rendement est proche du rendement simple `(P_t − P_{t-1}) / P_{t-1}`. Surtout, les log-rendements **s'additionnent** : le rendement sur trois jours est `r_{t} + r_{t-1} + r_{t-2}`, ce qui rend la mathématique des horizons simple. Si le niveau n'est pas toujours strictement positif (un taux, un écart de crédit), le logarithme n'existe pas : la page passe en **différence** `x_t − x_{t-1}` et le signale.

### 1.2 Rendement au carré et proxy de variance

On n'observe jamais la variance d'un jour : on n'a qu'un rendement. Comme `E[r_t²] = σ_t²` (si la moyenne est nulle), `r_t²` est un **estimateur sans biais** de la variance du jour. Mais il est très bruité : si `z` suit une loi normale, `Var(r_t²) = 2σ_t⁴`, donc l'écart-type de `r_t²` vaut `√2 ≈ 1,41` fois sa valeur attendue. Un seul jour ne dit presque rien.

### 1.3 Variances fondées sur l'amplitude haut-bas (Parkinson, Garman-Klass)

Avec les prix OHLC (ouverture `O`, plus haut `H`, plus bas `L`, clôture `C`), on tire beaucoup plus d'information d'une journée.

**Parkinson (1980)** :

```
σ²_Parkinson = (ln(H / L))² / (4 ln 2)
```

L'idée : pour un mouvement brownien sans dérive, l'espérance de `(ln(H/L))²` sur une période vaut `4 ln 2 · σ²`. L'amplitude de la journée contient donc la même information que `r²` mais avec un bruit environ cinq fois plus faible (efficacité théorique de 5,2 pour des prix continus).

**Garman-Klass (1980)** ajoute l'ouverture et la clôture :

```
σ²_GK = 0,5 · (ln(H / L))² − (2 ln 2 − 1) · (ln(C / O))²
```

*Limites.* Ces formules supposent des prix continus, sans saut. Les écarts de la nuit (clôture de la veille → ouverture) ne sont pas dans `H − L` : l'estimateur sous-estime la variance close-to-close. C'est pourquoi la page l'appelle un **proxy** et compare les modèles *sur le même proxy*. Les séries FRED n'ont pas d'OHLC : seuls `r²`, la différence et le log-rendement leur sont offerts.

### 1.4 Différenciation fractionnaire

Un prix n'est pas stationnaire (§2) ; son rendement l'est, mais il a oublié toute mémoire du niveau. La **différenciation fractionnaire** d'ordre `d` (0 < d < 1) est un entre-deux. Avec l'opérateur retard `L` (`L x_t = x_{t-1}`) :

```
(1 − L)^d = Σ_{k≥0} w_k L^k        avec  w_0 = 1,   w_k = − w_{k-1} · (d − k + 1) / k
```

Pour `d = 1` on retrouve la différence ordinaire (`w_0 = 1, w_1 = −1`, les autres sont nuls). Pour `0 < d < 1` les poids décroissent lentement : la série garde une mémoire longue. La version « fenêtre fixe » du projet (`features/fracdiff.py`, López de Prado) coupe les poids dès que `|w_k| < seuil` : chaque valeur ne dépend que des `width` observations précédentes, donc **seulement du passé**.

### 1.5 Fréquences

Les prix Yahoo sont **quotidiens**, les séries FRED souvent **mensuelles**. La page ne les mélange jamais : une série mensuelle garde sa fréquence (12 périodes par an), et seule elle offre la composante saisonnière du SARIMA. Rééchantillonner du mensuel en quotidien fabriquerait de fausses observations.

> **À retenir.** Log-rendement par défaut (additif). `r²` est sans biais mais très bruité (écart-type = 1,41 × sa moyenne) ; Parkinson et Garman-Klass sont bien moins bruités mais ignorent la nuit.

---

## 2. Stationnarité et racine unitaire

### 2.1 Stationnarité

Une série est **faiblement stationnaire** si sa moyenne et sa variance ne dépendent pas de la date, et si la covariance entre `x_t` et `x_{t-k}` ne dépend que de `k`. Pourquoi y tenir : la plupart des outils statistiques (moyennes, corrélations, régressions) supposent que « la moyenne d'hier » estime « la moyenne de demain ». Régresser deux séries non stationnaires l'une sur l'autre donne des relations « fabuleuses » qui n'existent pas (régression fallacieuse, Granger et Newbold 1974).

### 2.2 La racine unitaire

Prenons l'autorégression d'ordre 1 :

```
x_t = φ · x_{t-1} + ε_t        (ε_t : choc de variance σ²)
```

- `|φ| < 1` : la série revient vers sa moyenne, elle est stationnaire ; les chocs s'estompent.
- `φ = 1` : c'est une **marche aléatoire**, `x_t = x_0 + ε_1 + … + ε_t`. Sa variance vaut `t · σ²` : elle croît sans limite, un choc est permanent. On dit que la série a une **racine unitaire**.

Un prix est typiquement une marche aléatoire (avec dérive) ; son log-rendement est stationnaire.

### 2.3 Test de Dickey-Fuller augmenté (ADF)

On réécrit le modèle en différences en soustrayant `x_{t-1}` :

```
Δx_t = α + γ · x_{t-1} + Σ_{i=1..p} δ_i Δx_{t-i} + ε_t        avec  γ = φ − 1
```

- `H0 : γ = 0` (racine unitaire). `H1 : γ < 0` (stationnaire).
- La statistique est le t de Student de `γ̂`. Sous H0, elle **ne suit pas** une loi de Student, mais la loi de Dickey-Fuller (non standard : à cause de la non-stationnarité, elle est décalée vers les valeurs négatives). Les valeurs critiques (constante dans le modèle, 1 000 observations, bibliothèque `arch`) sont **−3,44 à 1 %, −2,86 à 5 %, −2,57 à 10 %**.
- On rejette H0 si la statistique est **plus négative** que la valeur critique. Les termes `Δx_{t-i}` (« augmentés ») absorbent l'autocorrélation des chocs ; leur nombre `p` est choisi par le critère AIC (§4).
- On peut ajouter une tendance linéaire (`ct` dans la page) si la série dérive de façon déterministe.

### 2.4 Phillips-Perron et DF-GLS

- **Phillips-Perron (1988)** garde la régression de Dickey-Fuller simple, mais corrige la statistique par une estimation non paramétrique de la variance de long terme (noyau de Newey-West) au lieu d'ajouter des retards. Mêmes valeurs critiques, même H0.
- **DF-GLS (Elliott, Rothenberg, Stock 1996)** commence par retirer la constante (ou la tendance) par moindres carrés généralisés, puis applique l'ADF aux résidus. Il est plus **puissant** quand `φ` est proche de 1.

### 2.5 Le test KPSS : l'hypothèse nulle inversée

KPSS (Kwiatkowski, Phillips, Schmidt, Shin 1992) pose le modèle :

```
x_t = ξ · t + r_t + ε_t        avec  r_t = r_{t-1} + u_t   (marche aléatoire de variance σ_u²)
```

- `H0 : σ_u² = 0` (pas de composante marche aléatoire : la série est stationnaire autour d'une constante ou d'une tendance). `H1 : σ_u² > 0`.
- Avec `e_t` les résidus de la régression de `x` sur une constante, `S_t = e_1 + … + e_t` les sommes partielles, la statistique est :

```
η = ( Σ_{t=1..T} S_t² ) / ( T² · σ̂²_LR )
```

où `σ̂²_LR` est la variance de long terme (Newey-West). Si la série est stationnaire, les sommes partielles restent petites ; sinon elles dérivent et `η` explose. Valeurs critiques (niveau, `arch`) : **0,743 (1 %), 0,461 (5 %), 0,348 (10 %)**. On rejette si `η` est **grand**.

### 2.6 Lecture croisée ADF × KPSS

Les deux familles ont des hypothèses nulles **opposées**. Ne conclure que lorsqu'elles s'accordent :

| | KPSS ne rejette pas | KPSS rejette |
|---|---|---|
| **ADF rejette** | **Stationnaire** | Contradictoire (rupture, tendance, variance changeante) |
| **ADF ne rejette pas** | Non concluant (puissance faible) | **Racine unitaire** |

*Exemple simulé* (n = 1 000) :

| Série | ADF (stat. ; p) | KPSS (stat. ; p) | Verdict |
|---|---|---|---|
| Marche aléatoire | −2,22 ; 0,198 | 1,665 ; < 0,001 | racine unitaire |
| AR(1), φ = 0,5 | −16,51 ; < 0,001 | 0,103 ; 0,57 | stationnaire |

Un test à 5 % se trompe une fois sur vingt par construction. Le test du dépôt le vérifie sur 20 tirages plutôt que sur un seul.

*Exemple réel.* Sur le log-rendement du S&P 500, la page affiche « stationnaire » : c'est attendu. Un rendement est une différence de logarithmes de prix ; tester la racine unitaire sur un rendement est surtout une vérification.

### 2.7 Rupture endogène : Zivot-Andrews

Un changement de niveau peut faire passer une série stationnaire pour une marche aléatoire. **Zivot et Andrews (1992)** testent la racine unitaire en laissant une rupture, dont la date `λ` est choisie par les données :

```
Δx_t = α + θ · DU_t(λ) + γ · x_{t-1} + Σ δ_i Δx_{t-i} + ε_t        DU_t(λ) = 1 si t > λ·T, sinon 0
```

On répète la régression pour chaque date de rupture candidate (en excluant les 15 % extrêmes de l'échantillon) et on retient celle qui minimise le t de `γ̂`, c'est-à-dire celle qui rend la racine unitaire la moins plausible. `H0` : racine unitaire **sans** rupture. Rejeter signifie « stationnaire avec une rupture à la date donnée ». La page affiche la date et sa position dans l'échantillon. *Test du dépôt :* sur du bruit avec un saut de +4 écarts-types au milieu, la rupture est localisée à ±5 % du milieu.

### 2.7 bis Ruptures vues au fil de l'eau : Adams et MacKay

Zivot-Andrews et Bai-Perron lisent toute la série **après coup**. **Adams et MacKay (2007)** répondent à une autre question : *ce jour-là, sans connaître la suite, avait-on des raisons de penser qu'un nouveau régime commençait ?* On suit la probabilité de chaque durée `r_t` écoulée depuis la dernière rupture :

```
P(r_t = r+1, x_1..t) = P(r_{t-1} = r, x_1..t-1) · p(x_t | les r dernières valeurs) · (1 − 1/L)        le régime continue
P(r_t = 0,   x_1..t) = Σ_r P(r_{t-1} = r, x_1..t-1) · p(x_t | les r dernières valeurs) · 1/L          une rupture suit x_t
```

`L` est la durée moyenne d'un régime (250 périodes par défaut). `P(r_t = 0)` vaut toujours `1/L`, quelles que soient les données : la page lit donc la probabilité d'une durée d'**au plus 20 périodes** et annonce une rupture quand elle passe 50 %. Les 60 premières valeurs règlent la loi de départ ; aucune annonce n'y est faite.

*Mesures sur séries simulées (1 500 dates) :* un saut de moyenne de 1,5 écart-type est annoncé 8 fois sur 8, en 3 à 9 périodes ; une volatilité multipliée par 2,5, 8 fois sur 8, en 1 à 14 périodes. **Fausses annonces** en moyenne : 2 sur du bruit gaussien, 4 sur une Student 4 (10,5 sans borner les valeurs extrêmes), 5 sur un GARCH gaussien, 9 sur un GARCH à chocs de Student. Une annonce sur des rendements signale donc le plus souvent un simple changement de volatilité.

### 2.8 Ratio de variance et exposant de Hurst

- **Ratio de variance (Lo et MacKinlay 1988).** Si les rendements sont imprévisibles, la variance du rendement sur `q` périodes vaut `q` fois celle d'une période :

```
VR(q) = Var( r_t + … + r_{t-q+1} ) / ( q · Var(r_t) )        vaut 1 pour une marche aléatoire
```

`VR > 1` : les mouvements se prolongent (momentum) ; `VR < 1` : ils se corrigent (retour à la moyenne). Le z « robuste » tient compte d'une variance qui change dans le temps ; le test d'ensemble de Chow-Denning (1993) évite de compter plusieurs fois la même chance sur plusieurs horizons.
- **Exposant de Hurst (Hurst 1951).** Mesure comment l'écart-type des variations d'une série grandit avec l'horizon `τ` : `std(x_{t+τ} − x_t) ∝ τ^H`. La page l'estime par la pente d'une régression de `ln std` sur `ln τ` (horizons de 2 à 100 jours), appliquée au **log-niveau** (la somme cumulée de la série étudiée). `H = 0,5` : marche aléatoire ; `H > 0,5` : tendance persistante ; `H < 0,5` : retour à la moyenne (la page parle de « marche aléatoire » entre 0,45 et 0,55). Estimation bruitée sur un échantillon court.

> **À retenir.** ADF/PP/DF-GLS testent « racine unitaire » ; KPSS teste « stationnaire ». Conclure seulement quand ils s'accordent. Un test à 5 % se trompe 1 fois sur 20.

---

## 3. Dépendance dans le temps

### 3.1 Autocorrélation (ACF) et autocorrélation partielle (PACF)

L'autocorrélation à l'ordre `k` mesure à quel point `x_t` ressemble à `x_{t-k}` :

```
ρ_k = Cov(x_t, x_{t-k}) / Var(x_t)           estimée par   ρ̂_k = Σ_t (x_t − x̄)(x_{t-k} − x̄) / Σ_t (x_t − x̄)²
```

L'**autocorrélation partielle** `φ_kk` est la corrélation entre `x_t` et `x_{t-k}` une fois retirée l'influence des retards intermédiaires. Elle sert à reconnaître un AR(p) : `φ_kk` s'annule après `p`.

**La bande ±1,96/√n.** Pour une série indépendante et identiquement distribuée (i.i.d.), `ρ̂_k` est approximativement normale de moyenne 0 et de variance `1/n`. Un coefficient hors de `±1,96/√n` est donc « significatif à 5 % ». Sur 20 retards, on s'attend à environ un dépassement par hasard : un seul barre hors bande ne prouve rien.

### 3.2 Test de Ljung-Box

Plutôt que juger chaque retard, on teste ensemble les `m` premiers (Ljung et Box 1978) :

```
Q(m) = n (n + 2) · Σ_{k=1..m} ρ̂_k² / (n − k)        sous H0 (aucune autocorrélation) : Q ~ χ²(m)
```

`H0` : les `m` premières autocorrélations sont nulles. Si les données sont les résidus d'un ARMA(p, q), les degrés de liberté deviennent `m − p − q`.

**McLeod-Li (1983).** C'est le test de Ljung-Box appliqué à `x_t²`. Il détecte la dépendance de la **variance** : si les carrés sont autocorrélés, les grosses variations appellent les grosses variations.

### 3.3 ARCH-LM d'Engle

Engle (1982) régresse le carré de la série sur ses `q` retards :

```
x_t² = a_0 + a_1 x_{t-1}² + … + a_q x_{t-q}² + e_t        LM = n · R²  ~  χ²(q)   sous H0 : a_1 = … = a_q = 0
```

`R²` est la part de variance expliquée par la régression. Un rejet signifie « effets ARCH » : la variance dépend de ses valeurs passées (§5).

### 3.4 Test BDS

Les tests précédents ne voient que la dépendance linéaire (ou de variance). Le test **BDS** (Brock, Dechert, Scheinkman, LeBaron 1996) détecte *toute* dépendance, y compris non linéaire. Il repose sur l'**intégrale de corrélation** :

```
C_m(ε) = proportion de paires de « mots » de m observations consécutives dont tous les termes diffèrent de moins de ε
```

Si la série est i.i.d., `C_m(ε) = C_1(ε)^m`. La statistique est :

```
W_m = √n · ( C_m(ε) − C_1(ε)^m ) / σ_m(ε)       sous H0 (i.i.d.) : approximativement N(0, 1)
```

La page prend `ε = 1,5` écart-type, teste les dimensions `m = 2 … 5` et corrige le rejet global par Bonferroni (multiplier la plus petite p-value par le nombre de dimensions). Le calcul compare toutes les paires de points (coût en `n²`) : la page garde les 2 000 observations les plus récentes. **Lecture :** appliqué aux rendements bruts, le BDS rejette presque toujours (à cause de la variance qui change) ; il devient informatif sur les **résidus standardisés** d'un GARCH : un rejet là dit que le modèle a laissé de la structure.

### 3.5 Les trois faits stylisés (Cont 2001)

Sur des rendements journaliers d'actions ou d'indices, on observe presque toujours :

1. **autocorrélation des rendements quasi nulle** (`ρ̂_1 ≈ 0`) ;
2. **forte autocorrélation de `r²` et `|r|`** : regroupement de la volatilité ;
3. **queues épaisses** : plus de grands mouvements que ne le prévoit une loi normale (kurtosis > 3).

*Exemple simulé* (GARCH(1,1), n = 3 000, paramètres ω = 0,05, α = 0,10, β = 0,85) : autocorrélation de `r` à l'ordre 1 : 0,001 ; de `r²` : 0,176. Ljung-Box sur `r` : p = 0,45 (5 retards), 0,68 (10), 0,63 (20) ; sur `r²` : p < 10⁻⁸⁰. ARCH-LM : statistique 266,9, p ≈ 10⁻⁵⁵. Le rendement est imprévisible, sa variance l'est.

> **À retenir.** ACF/PACF et Ljung-Box regardent la dépendance linéaire de `x` ; Ljung-Box sur `x²` et ARCH-LM regardent celle de la variance ; BDS regarde tout, et se lit surtout sur des résidus.

---

## 4. Moyenne conditionnelle : AR, MA, ARMA, ARIMA

### 4.1 Les modèles

Avec l'opérateur retard `L` :

```
AR(p)      : x_t = c + φ_1 x_{t-1} + … + φ_p x_{t-p} + ε_t
MA(q)      : x_t = c + ε_t + θ_1 ε_{t-1} + … + θ_q ε_{t-q}
ARMA(p,q)  : φ(L) x_t = c + θ(L) ε_t        φ(L) = 1 − φ_1 L − … − φ_p L^p,   θ(L) = 1 + θ_1 L + … + θ_q L^q
ARIMA(p,d,q) : on applique ARMA(p,q) à la série différenciée d fois : (1 − L)^d x_t
```

`ε_t` est un choc de moyenne nulle et de variance constante. Deux conditions : **stationnarité** (les racines de `φ(z) = 0` sont hors du cercle unité, c'est-à-dire de module > 1) et **inversibilité** (celles de `θ(z) = 0` aussi). `d = 0` : modèle sur le niveau de la série (adapté à un rendement) ; `d = 1` : sur sa différence (adapté à un prix ou un niveau macro).

**SARIMA.** On ajoute des termes aux retards saisonniers (12 pour du mensuel). La page propose la composante `(1,0,0)12` : `x_t` dépend aussi de `x_{t-12}`.

**ARIMAX.** On ajoute un régresseur externe. La page le **retarde d'une période** : la valeur de la veille d'un autre actif peut expliquer celle d'aujourd'hui ; sa valeur du jour n'aurait pas de sens prédictif.

### 4.2 Estimation et critères de choix

Le modèle s'écrit sous forme d'état-espace et l'on maximise la **vraisemblance** gaussienne via le filtre de Kalman (statsmodels). La vraisemblance `L` mesure à quel point les données sont plausibles sous le modèle ; `ℓ = ln L`. Plus on ajoute de paramètres, plus `ℓ` monte, donc on pénalise :

```
AIC = −2ℓ + 2k            BIC = −2ℓ + k · ln(n)           (k : nombre de paramètres, n : observations)
```

Le **BIC pénalise plus que l'AIC** dès que `n > 7` (car `ln n > 2`) ; il choisit des modèles plus petits. On compare les modèles par leur **écart de BIC** `ΔBIC = BIC_modèle − BIC_constante`. Échelle usuelle (Raftery 1995) : un écart de 0 à 2 est de l'évidence faible, 2 à 6 positive, 6 à 10 forte, > 10 très forte. La page ne déclare qu'un modèle « bat la constante » si `ΔBIC ≤ −2`.

**Pourquoi la constante est la référence.** Un rendement journalier a une moyenne presque constante : le meilleur modèle de moyenne est souvent « la moyenne ». La grille affiche toujours cette ligne.

### 4.3 Rapport de vraisemblance et correction des essais multiples

Le modèle constant est **emboîté** dans un ARMA (il en est le cas particulier où les coefficients sont nuls). Le test du rapport de vraisemblance :

```
LR = 2 · (ℓ_ARMA − ℓ_constante)        sous H0 (coefficients supplémentaires nuls) : LR ~ χ²(k_ARMA − k_constante)
```

C'est une approximation (les ARMA sur-paramétrés ont des paramètres mal identifiés). Surtout, la grille teste plusieurs modèles : sur 8 p-values à 5 %, la probabilité qu'au moins une soit « significative » par hasard est d'environ `1 − 0,95⁸ ≈ 34 %`. La page corrige donc par **Benjamini-Hochberg** (1995) : on classe les `m` p-values `p_(1) ≤ … ≤ p_(m)` et la p-value corrigée du rang `i` est :

```
q_(i) = min_{j ≥ i} ( m / j · p_(j) )         (plafonnée à 1)
```

Cette procédure contrôle le **taux de fausses découvertes** (la part attendue de « découvertes » qui sont fausses). Ce taux est le même critère que celui de `validation/fdr.py` du projet.

### 4.4 Diagnostics des résidus

Un bon modèle laisse des résidus imprévisibles. La page affiche :
- **Ljung-Box des résidus**, avec `m − p − q` degrés de liberté ;
- **ARCH-LM des résidus** : un ARMA ne modélise pas la variance, on s'attend à un rejet sur des rendements ;
- **Jarque-Bera** : teste que les résidus ont l'asymétrie et le kurtosis d'une loi normale :

```
JB = (n / 6) · ( S² + (K − 3)² / 4 )        S : asymétrie, K : kurtosis ; sous H0 (normalité) JB ~ χ²(2)
```

- le **diagramme quantile-quantile** : on trace les quantiles des résidus standardisés contre ceux de la loi normale ; les points sur la diagonale = normalité, une courbe en S = queues épaisses.

### 4.5 Mémoire longue : GPH

Un modèle ARFIMA généralise l'ARIMA avec un ordre de différenciation `d` **fractionnaire** : `(1 − L)^d x_t = ε_t`. Pour `0 < d < 0,5`, la série est stationnaire mais ses autocorrélations décroissent lentement (mémoire longue) ; `d = 0` mémoire courte ; `d → 1` racine unitaire. Sous cette forme, `x_t` est une moyenne mobile infinie : `x_t = Σ ψ_k ε_{t-k}` avec `ψ_0 = 1`, `ψ_k = ψ_{k-1} · (k − 1 + d) / k`.

La page estime `d` par la méthode de **Geweke et Porter-Hudak (1983)** : on régresse le logarithme du périodogramme `I(λ_j)` sur `ln(4 sin²(λ_j / 2))` aux `m = n^0,5` premières fréquences `λ_j = 2πj/n` :

```
ln I(λ_j) = c − d · ln( 4 sin²(λ_j / 2) ) + erreur        d̂ = − pente,     écart-type de d̂ = π / √( 6 Σ (g_j − ḡ)² )
```

(avec `g_j = ln(4 sin²(λ_j/2))`). C'est une **approximation** : elle n'utilise que les basses fréquences et estime `d` seul. L'estimation exacte et conjointe d'un ARFIMA(p,d,q) est au §4.7.

### 4.6 Exemples

*Simulé.* Sur un AR(1) de paramètre 0,6 (n = 1 500), la grille retient un modèle avec `p ≥ 1` et un `ΔBIC` très négatif ; le coefficient estimé est 0,6 ± 0,08. Sur du **bruit blanc**, 9 tirages sur 10 donnent « aucun modèle ne bat la constante » ; le dixième est le taux d'erreur attendu.

*Réel.* Sur `^GSPC`, 2016-2026, grille p, q ≤ 2 : « un modèle bat la constante : ARIMA(2,0,0), ΔBIC = −50,5 ». Il faut interpréter : ce n'est pas la preuve qu'on peut gagner de l'argent avec un AR(2). Les rendements du S&P 500 ont une autocorrélation négative marquée pendant les épisodes agités (mars 2020 en tête) ; sur 2 512 jours, quelques semaines extrêmes suffisent à faire gagner le modèle au BIC. La page le dit (ΔBIC) ; elle ne dit pas que la prévision est exploitable. Seul l'onglet Prévision répond à cette question.

> **À retenir.** Comparer par ΔBIC à la constante, corriger les essais multiples (Benjamini-Hochberg), vérifier les résidus. Un ΔBIC favorable en échantillon n'est pas une prévision.

### 4.7 ARFIMA exact : la vraisemblance complète

Onglet Moyenne, bloc « ARFIMA exact ». Le modèle complet est :

```
φ(L) · (1 − L)^d · (x_t − μ) = θ(L) · ε_t          ε_t ~ N(0, σ²),   −0,5 < d < 0,5
```

`φ(L)` (partie AR, ordre `p ≤ 2`) et `θ(L)` (partie MA, ordre `q ≤ 2`) sont les polynômes de retard du §4.1. Contrairement au GPH, on estime **tout ensemble** (`d`, les termes ARMA, la moyenne et la variance) en maximisant la **vraisemblance exacte**, c'est-à-dire la densité de la série entière sous l'hypothèse gaussienne, sans approximation (Sowell 1992).

**Étape 1 : les autocovariances.** Une série gaussienne stationnaire est entièrement décrite par sa moyenne et ses autocovariances `γ(k) = Cov(x_t, x_{t-k})`. Pour le bruit fractionnaire pur (`p = q = 0`, `σ² = 1`), elles ont une forme fermée :

```
γ(0) = Γ(1 − 2d) / Γ(1 − d)²          γ(k) = γ(k−1) · (k − 1 + d) / (k − d)
```

(`Γ` est la fonction gamma, qui prolonge la factorielle). Elles décroissent comme `k^(2d−1)` : lentement, c'est la mémoire longue. Avec des termes ARMA, on **convole** (« méthode de découpage », Doornik et Ooms 2003) les autocovariances `c_j` de la partie ARMA avec celles du bruit fractionnaire : `γ_x(k) = Σ_j c_j · γ(k − j)`. La somme est coupée quand ses termes passent sous 10⁻¹⁵.

**Étape 2 : la vraisemblance sans inverser de matrice.** Le vecteur `x = (x_1, …, x_n)` suit une loi normale de matrice de covariance `Γ_n` (matrice de Toeplitz : la case `(s, t)` vaut `γ(|s − t|)`). La log-vraisemblance est :

```
ℓ = −½ · [ n ln 2π + ln det Γ_n + (x − μ)' Γ_n⁻¹ (x − μ) ]
```

Inverser `Γ_n` coûte `n³` opérations. L'algorithme de **Durbin-Levinson** obtient le même nombre en `n²` : il calcule, date par date, la meilleure prévision linéaire `x̂_t` de `x_t` à partir de tout son passé, l'erreur `e_t = x_t − x̂_t` et sa variance `v_t`. Alors `ln det Γ_n = Σ ln v_t` et la forme quadratique vaut `Σ e_t² / v_t`. La récurrence (`v_0 = γ(0)`) :

```
φ_tt = [ γ(t) − Σ_{j=1..t−1} φ_{t−1,j} γ(t − j) ] / v_{t−1}
φ_tj = φ_{t−1,j} − φ_tt · φ_{t−1,t−j}                       v_t = v_{t−1} · (1 − φ_tt²)
```

**Étape 3 : ce qu'on n'a pas besoin de chercher.** `σ²` se met en facteur (`Γ_n = σ² R_n`) et a une solution explicite, `σ̂² = (1/n) Σ e_t² / r_t` ; la moyenne `μ` aussi, par moindres carrés généralisés (une moyenne pondérée qui tient compte de la mémoire, calculée avec le même filtre). L'optimiseur ne cherche donc que `d` et les termes ARMA (vraisemblance « profilée »).

**Contraintes.** `d` reste dans `±0,49`. Les termes AR doivent rester stationnaires et les MA inversibles : l'optimiseur travaille sur des **autocorrélations partielles** bornées à `±0,98`, transformées ensuite en coefficients (Monahan 1984). Tout point essayé est donc un modèle valide.

**Points de départ.** L'ARMA emboîté part de l'estimation de `statsmodels`, puis le code d'ici reprend l'optimisation et calcule lui-même la vraisemblance. Sans ce départ, le point « tout à zéro » peut bloquer l'optimiseur au bruit blanc : la vraisemblance de l'ARMA serait alors sous-estimée et le test de `d = 0` rejetterait à tort. L'ARFIMA part de deux points et garde le meilleur : `d` de GPH avec un ARMA nul, puis `d = 0` avec l'ARMA estimé. Le second garantit `ℓ_ARFIMA ≥ ℓ_ARMA`. Coût : chaque évaluation est en `n²` (environ 40 ms à 2 500 points) ; sur le S&P 500 (2 512 points), 0,7 s pour `(0,d,0)`, 3 s pour `(1,d,0)`, 8 s pour `(1,d,1)` et 17 s pour `(2,d,2)`. Au plafond de 4 000 points, compter 15 s pour `(1,d,1)` et jusqu'à une minute pour `(2,d,2)`. Le calcul tourne à part et ne bloque pas les autres pages.

**Erreurs-types et test.** Les erreurs-types viennent de la courbure de la vraisemblance au maximum (inverse de la hessienne numérique). On teste `d = 0` par le **rapport de vraisemblance** contre l'ARMA(p,0,q) du même ordre, estimé par le même code : `LR = 2 (ℓ_ARFIMA − ℓ_ARMA)`, comparé à un χ² à 1 degré de liberté ; le ΔBIC est affiché à côté. Verdict : `d = 0` rejeté à 5 % avec `d > 0`, « mémoire longue » ; avec `d < 0`, « anti-persistance » ; sinon « pas de mémoire longue démontrée ». À `d = 0`, la vraisemblance du code est exactement celle de l'ARIMA exact de `statsmodels` (vérifié dans les tests).

**Limites.** Le calcul coûte `n²` : la page garde au plus les **4 000 dernières** observations et le dit. La vraisemblance suppose la normalité : sur des rendements à queues épaisses, c'est une quasi-vraisemblance, et les erreurs-types sont optimistes. Surtout, **`d` et un AR se ressemblent** : un AR proche de 1 décroît lentement sur les premiers retards, comme une mémoire longue. Avec `p ≥ 1`, les deux paramètres se partagent le travail et l'erreur-type de `d` grossit.

*Exemples simulés* (fonction `arfima_exact` de `simulate.py`, tirage exact par la décomposition de Cholesky de `Γ_n`) :

| Processus simulé | Estimation | Lecture |
|---|---|---|
| bruit fractionnaire `d = 0,3`, n = 2 000, graine 7 | `d̂ = 0,325 ± 0,017` ; GPH : `0,362 ± 0,111` | LR = 590, ΔBIC = −583 : mémoire longue. L'erreur-type exacte est 6,5 fois plus petite que celle du GPH. |
| ARFIMA(1; 0,25; 0), AR = 0,5, n = 1 200, graine 3 | `d̂ = 0,147 ± 0,075`, AR = `0,603 ± 0,076` | Les vraies valeurs sont dans les barres, mais `d = 0` n'est pas rejeté (p = 0,059) : l'AR a pris une partie de la mémoire. |
| AR(1) = 0,4 (sans mémoire longue), n = 1 200, graine 5 | `d̂ = 0,014 ± 0,055` | p = 0,80 : pas de mémoire longue démontrée. |
| le même processus, graine 11 | `d̂ = −0,35 ± 0,17`, AR = 0,74 | p = 0,022 : « anti-persistance » à tort. C'est l'erreur de 5 % attendue d'un test à 5 % (§9, point 7), aggravée par la confusion entre `d` et l'AR. |

Sur 100 tirages de cet AR(1) (n = 1 200, `p = 1`), le test rejette `d = 0` à tort 7 fois ; sur 100 tirages de bruit blanc (`p = 0`), 4 fois. C'est proche des 5 % annoncés. Avec un AR, `d̂` est un peu biaisé vers le bas et beaucoup plus dispersé : moyenne −0,02 et écart-type 0,09, contre 0,00 et 0,02 sans AR.

> **À retenir.** L'ARFIMA exact estime `d` avec les termes ARMA et une erreur-type bien plus petite que le GPH. Le comparer à l'ARMA du même ordre ; essayer `p = 0` et `p = 1` : si `d` change beaucoup, c'est la confusion `d`/AR. Sur des log-rendements, `d ≈ 0` est la norme ; sur des rendements au carré (transformation « rendement² »), c'est la mémoire de la volatilité qu'on mesure.

---

## 5. Variance conditionnelle : ARCH, GARCH et famille

C'est le cœur de la page. On pose `ε_t = r_t − μ` (le choc, ou « surprise ») et `ε_t = σ_t z_t`, `z_t` de moyenne 0 et variance 1.

### 5.1 ARCH et GARCH

**ARCH(q) (Engle 1982)** : la variance du jour dépend des carrés des `q` derniers chocs :

```
σ_t² = ω + α_1 ε²_{t-1} + … + α_q ε²_{t-q}              (ω > 0, α_i ≥ 0)
```

**GARCH(1,1) (Bollerslev 1986)** ajoute la variance de la veille :

```
σ_t² = ω + α · ε²_{t-1} + β · σ²_{t-1}
```

Lecture : `ω` fixe un plancher ; `α` mesure la **réaction** au dernier choc ; `β` la **mémoire** de la variance passée.

**Propriétés.**
- *Stationnarité* : `α + β < 1`. La **persistance** est `α + β`.
- *Variance inconditionnelle* (moyenne à long terme) : `σ̄² = ω / (1 − α − β)`.
- *Retour à la moyenne.* Le GARCH(1,1) est un ARMA(1,1) sur `ε²`. La variance prévue à l'horizon `h` est :

```
E[σ²_{t+h} | information en t] = σ̄² + (α + β)^{h−1} · ( σ²_{t+1} − σ̄² )
```

L'écart à la moyenne de long terme décroît géométriquement à la vitesse `α + β`. La **demi-vie** est le nombre de périodes pour que cet écart soit divisé par deux :

```
demi-vie = ln(0,5) / ln(α + β)
```

Avec `α + β = 0,95`, la demi-vie est de 13,5 jours ; avec 0,98, de 34 jours.

### 5.2 Asymétrie : GJR, EGARCH, APARCH

Sur les actions, les mauvaises nouvelles augmentent plus la volatilité que les bonnes (**effet de levier**). Trois façons de le modéliser :

**GJR-GARCH (Glosten, Jagannathan, Runkle 1993)** :

```
σ_t² = ω + ( α + γ · 1[ε_{t-1} < 0] ) · ε²_{t-1} + β · σ²_{t-1}
```

`1[·]` vaut 1 si la condition est vraie. Un choc négatif pèse `α + γ`, un positif `α`. Persistance (en supposant des chocs symétriques) : `α + γ/2 + β`.

**EGARCH (Nelson 1991)** modélise le logarithme de la variance (donc aucune contrainte de positivité sur les paramètres). Avec `e_t = ε_t / σ_t` (le choc standardisé) :

```
ln σ_t² = ω + α · ( |e_{t-1}| − √(2/π) ) + γ · e_{t-1} + β · ln σ²_{t-1}
```

(`√(2/π)` est `E|e|` pour une loi normale.) `γ < 0` signale un effet de levier. Persistance : `β`.

**APARCH (Ding, Granger, Engle 1993)** généralise en estimant l'exposant `δ` :

```
σ_t^δ = ω + α · ( |ε_{t-1}| − γ · ε_{t-1} )^δ + β · σ_{t-1}^δ
```

`δ = 2` redonne un GJR particulier ; `δ = 1` modélise l'écart-type plutôt que la variance.

### 5.3 IGARCH, RiskMetrics et FIGARCH

- **IGARCH** impose `α + β = 1` : un choc de variance est **permanent**, il n'y a pas de retour à la moyenne ni de demi-vie. Avec `ω = 0`, c'est la moyenne mobile pondérée exponentiellement (EWMA) de **RiskMetrics** :

```
σ_t² = λ · σ²_{t-1} + (1 − λ) · r²_{t-1}        λ = 0,94 en données journalières (J.P. Morgan 1996)
```

La page ajuste `λ` par maximum de vraisemblance (modèle « IGARCH ») et propose aussi `λ = 0,94` fixé comme référence dans l'onglet Prévision.
- **FIGARCH (Baillie, Bollerslev, Mikkelsen 1996)** introduit une différenciation fractionnaire de `ε²` : la variance retourne à sa moyenne **hyperboliquement** (très lentement), entre le GARCH (décroissance géométrique) et l'IGARCH (aucun retour). Son paramètre `d` mesure cette mémoire longue.
- **GARCH-M** (la variance entre dans la moyenne : `μ_t = μ + λ σ_t`, prime de risque) n'existe pas dans la bibliothèque `arch` ; la page l'estime à la main (§5.9).

### 5.4 Lois des innovations et vraisemblance

On suppose `z_t ~ F`. La log-vraisemblance gaussienne est :

```
ℓ = −½ · Σ_t ( ln 2π + ln σ_t² + ε_t² / σ_t² )
```

Les rendements ont des queues plus épaisses qu'une normale : la page offre
- **Student** à `ν` degrés de liberté, ramenée à variance 1 : plus `ν` est petit, plus les queues sont épaisses (`ν → ∞` redonne la normale) ;
- **skew-t** de Hansen (1994) : Student asymétrique (deux paramètres, `η` et `λ`) ;
- **GED** (loi des erreurs généralisée), paramètre de forme `ν`.

*Erreurs-types.* Même si la loi est mal spécifiée, l'estimateur du maximum de vraisemblance gaussien reste convergent pour les paramètres de variance (**quasi-maximum de vraisemblance**, Bollerslev et Wooldridge 1992). La bibliothèque `arch` calcule par défaut des erreurs-types **robustes** (« sandwich ») ; la page les affiche. On ne compare pas des log-vraisemblances entre lois sans le dire : le BIC de la grille les compare, car les données sont les mêmes.

### 5.5 Diagnostics sur les résidus standardisés

On forme `z_t = ε_t / σ_t`. Si le modèle est bon, `z_t` est i.i.d. de variance 1. La page affiche :

- **Ljung-Box sur `z`** et **sur `z²`** (p > 0,05 attendu : plus de dépendance restante) ;
- **ARCH-LM sur `z`** ;
- **Jarque-Bera** et **kurtosis en excès** (un rejet de normalité est attendu si l'on a choisi la loi normale) ;
- éventuellement **BDS sur `z`**.

**Tests de signe d'Engle et Ng (1993).** Ils vérifient si le modèle a capturé l'asymétrie. Avec `S⁻_{t-1} = 1` si `z_{t-1} < 0` :

```
z_t² = a + b · S⁻_{t-1} + erreur                    test du biais de signe        (H0 : b = 0)
z_t² = a + b · S⁻_{t-1} · z_{t-1} + erreur          biais de taille négatif       (H0 : b = 0)
z_t² = a + b · (1 − S⁻_{t-1}) · z_{t-1} + erreur    biais de taille positif       (H0 : b = 0)
z_t² = a + b_1 S⁻_{t-1} + b_2 S⁻_{t-1} z_{t-1} + b_3 (1 − S⁻_{t-1}) z_{t-1} + erreur       test d'ensemble : LM = n R² ~ χ²(3)
```

Un rejet signifie que le signe ou la taille du choc d'hier **prédit encore** le carré du résidu d'aujourd'hui : le modèle ignore une asymétrie.

*Exemple simulé.* Données GJR (α = 0,03, γ = 0,12, β = 0,88, n = 4 000) : le GARCH symétrique donne BIC = 12 767,6 et un test d'ensemble de p = 1,5·10⁻⁵ (il rate le levier) ; le GJR donne BIC = 12 703,6 (64 points de mieux) et p = 0,14 (rien à redire) ; γ̂ = 0,123, proche de 0,12.

**Courbe d'impact des nouvelles (NIC).** Elle trace la variance de demain en fonction du choc d'aujourd'hui, la variance d'aujourd'hui étant fixée à sa valeur de long terme. Pour le GARCH : `σ²(ε) = ω + α ε² + β σ̄²` (parabole symétrique) ; pour le GJR : la branche gauche (ε < 0) est plus raide.

### 5.6 HAR-RV (Corsi 2009)

Le HAR-RV décrit la variance **réalisée** `RV_t` (ici le proxy de Parkinson ou de Garman-Klass, ou `r²`) comme une combinaison de moyennes sur trois horizons :

```
RV_t = c + β_d · RV_{t-1} + β_w · mean(RV_{t-5..t-1}) + β_m · mean(RV_{t-22..t-1}) + e_t
```

Les trois horizons (jour, semaine, mois) représentent des opérateurs qui réagissent à des fréquences différentes (hypothèse de marché hétérogène, Müller et al. 1997). On estime par **moindres carrés ordinaires** avec des erreurs-types de Newey-West (robustes à l'autocorrélation et à l'hétéroscédasticité des résidus). **Tous les régresseurs sont retardés** : la valeur du jour n'est jamais dans ses propres régresseurs. La somme `β_d + β_w + β_m` est la persistance.

*Réel.* Sur `^GSPC` avec Parkinson : R² = 0,542, persistance = 0,827.

### 5.7 Convergence et échelle

L'optimiseur d'un GARCH est sensible à l'échelle : avec des rendements décimaux (écart-type ≈ 0,01) les paramètres de variance sont minuscules (`ω ≈ 10⁻⁶`) et l'optimiseur peut échouer. La page **multiplie les rendements par 100** (pourcent) avant d'estimer ; `ω` est donc en %² (`scale = "percent"` dans la sortie).

Un modèle est « **non convergé** » quand l'optimiseur s'arrête sans avoir atteint un optimum (limite d'itérations, gradient non nul). Ses paramètres ne sont pas fiables. La page affiche le message de l'optimiseur et laisse le modèle dans la grille. Autres signaux : **erreurs-types manquantes** (paramètres mal identifiés ou sur une borne) ; **persistance ≈ 1** (variance quasi intégrée : la demi-vie n'est pas définie).

### 5.8 Exemples

*Simulé* (GARCH(1,1), ω = 0,05, α = 0,10, β = 0,85, n = 3 000, loi normale) : estimé ω̂ = 0,063 (± 0,017), α̂ = 0,110 (± 0,017), β̂ = 0,832 (± 0,029) ; persistance 0,942 (vraie : 0,95) ; demi-vie 11,6 jours ; volatilité annualisée inconditionnelle 16,5 % (vraie : `√(0,05/0,05) × √252 = 15,9 %`).

*Réel* (`^GSPC`, GJR-t) : μ̂ = 0,078, ω̂ = 0,022, α̂ = 0,003, γ̂ = 0,234, β̂ = 0,859, ν̂ = 5,67. Lecture : l'effet est presque entièrement **asymétrique** (α ≈ 0 : un choc positif n'ajoute presque rien ; un choc négatif pèse α + γ ≈ 0,24) ; persistance `α + γ/2 + β ≈ 0,979` donc demi-vie d'environ 33 jours ; les queues sont épaisses (`ν ≈ 5,7`, loin de la normale). Sur la grille de 9 modèles (GARCH, GJR, EGARCH × normale, Student, skew-t), le meilleur BIC bat le GARCH(1,1) normal de 298 points.

> **À retenir.** La variance est très prévisible ; GARCH décrit le regroupement, GJR/EGARCH/APARCH l'asymétrie, Student les queues épaisses. Vérifier : résidus sans dépendance, Engle-Ng non rejeté, convergence. Les paramètres décrivent le passé.

### 5.9 GARCH-M : la volatilité dans la moyenne

Onglet Variance, bloc « GARCH-M ». La théorie financière dit qu'un actif plus risqué doit rapporter davantage : une **prime de risque**. Le GARCH-M (Engle, Lilien, Robins 1987) laisse la variance conditionnelle entrer dans la moyenne :

```
r_t = μ + λ · g(σ_t²) + ε_t          ε_t = σ_t z_t
σ_t² = ω + (α + γ · 1[ε_{t-1} < 0]) · ε²_{t-1} + β · σ²_{t-1}        (γ = 0 sans l'option « asymétrique »)
g(σ²) = σ  (volatilité),  σ²  (variance)  ou  ln σ²
```

`λ` est le prix du risque : `λ > 0` signifie que le rendement attendu monte quand la volatilité monte. Le terme `λ g(σ_t²)`, annualisé, est la **prime implicite** tracée par la page.

**Pourquoi à la main.** La bibliothèque `arch` estime la moyenne et la variance, mais ne laisse pas la variance entrer dans la moyenne. La récurrence est séquentielle : `ε_t` dépend de `σ_t`, qui dépend de `ε_{t-1}`. La page la calcule pas à pas et maximise la log-vraisemblance du §5.4 (normale, ou Student ramenée à variance 1) avec `ε_t = r_t − μ − λ g(σ_t²)`.

**Détails qui comptent.**
- *Départ de la récurrence.* `σ_1²` est la moyenne pondérée des 75 premiers écarts au carré (poids `0,94^i`), comme dans `arch`.
- *Contraintes.* `ω > 0`, `α ≥ 0`, `α + γ ≥ 0`, `β ≥ 0`, persistance `α + γ/2 + β < 1` (optimiseur SLSQP, qui accepte ces contraintes).
- *Point de départ.* Les paramètres du GARCH ordinaire estimé par `arch`, avec `λ = 0`.
- *Échelle.* Rendements en pourcent, comme au §5.7. L'unité de `λ` dépend de `g` : rendement (%) par point de volatilité (%) pour `σ`, par %² pour `σ²`.
- *Erreurs-types.* Robustes de Bollerslev-Wooldridge (« sandwich ») : `H⁻¹ S H⁻¹`, avec `H` la hessienne numérique et `S` la somme des produits des scores par observation. Elles restent valables si la loi est mal choisie.

**Test de la prime.** `λ = 0` contre `λ ≠ 0`, par rapport de vraisemblance avec le **même code** où `λ` est fixé à 0 (ce modèle restreint redonne exactement la log-vraisemblance de `arch` pour la normale, la Student et le GJR, et ses paramètres et erreurs-types pour le GARCH normal : vérifié dans les tests). Verdict au seuil de 5 % ; le ΔBIC est affiché à côté.

**Pourquoi c'est difficile en pratique.** Sur des données réelles, `λ` est souvent non significatif, et son signe change selon la période et le marché (positif chez French, Schwert, Stambaugh 1987 ; négatif chez Glosten, Jagannathan, Runkle 1993). C'est une question de **puissance** : une prime réaliste de 6 % par an sur une action de volatilité journalière 1 % donne `λ ≈ 6 / 252 ≈ 0,024` (avec `g = σ`). Or l'erreur-type de `λ` vaut environ 0,08 sur 4 000 jours simulés (tableau ci-dessous) : la prime réelle est un tiers d'erreur-type, indétectable. De plus, `μ` et `λ` se confondent quand la volatilité varie peu.

*Exemples simulés* (fonction `garch_m` de `simulate.py`, ω = 0,05, α = 0,08, β = 0,90, n = 4 000, graine 3, μ = −0,1). La prime simulée est volontairement énorme (de l'ordre de 100 % par an) pour être détectable :

| Terme de risque | Vrai λ | λ̂ (± erreur-type robuste) | LR (p) | ΔBIC |
|---|---|---|---|---|
| σ | 0,30 | 0,285 ± 0,077 | 13,6 (0,0002) | −5,3 |
| σ² | 0,15 | 0,151 ± 0,025 | 39,1 (4·10⁻¹⁰) | −30,8 |
| ln σ² | 0,20 | 0,185 ± 0,058 | 10,1 (0,0015) | −1,8 |

La dernière ligne montre un désaccord normal : le test du rapport de vraisemblance rejette `λ = 0`, mais le BIC, qui pénalise plus fort (`ln n ≈ 8,3` par paramètre contre un seuil χ² de 3,84), ne passe pas sous −2. Sans prime (λ = 0, n = 3 000, graine 21, loi de Student) : `λ̂ = 0,105 ± 0,087`, p = 0,22, ΔBIC = +6,5 : « pas de prime démontrée ».

> **À retenir.** Le GARCH-M teste si le risque est payé. Lire `λ` avec son unité, le test LR et le ΔBIC. Un `λ` non significatif est le résultat habituel en journalier : c'est un manque de puissance, pas la preuve qu'il n'y a pas de prime.

---

## 6. Régimes : Markov-switching et HMM

### 6.1 Le modèle

Au lieu d'une variance qui varie en continu (GARCH), on suppose que la série saute entre `k` **états** cachés (calme, stress), chacun avec sa moyenne et sa variance :

```
x_t = μ_{S_t} + σ_{S_t} · ε_t              S_t ∈ {1, …, k}  : état caché,   ε_t ~ N(0, 1)
P( S_t = j | S_{t-1} = i ) = p_ij          matrice de transition
```

La **durée espérée** d'un état est `1 / (1 − p_ii)` : avec `p_ii = 0,98` on reste en moyenne 50 jours dans l'état.

### 6.2 Filtre de Hamilton, filtrée contre lissée

On ne voit pas l'état. Le **filtre de Hamilton (1989)** calcule, jour après jour, la probabilité de chaque état sachant ce qu'on a observé *jusqu'à ce jour* :

```
prédiction :   ξ_{t|t-1} = P' · ξ_{t-1|t-1}                                (ξ : vecteur des probabilités d'état)
mise à jour :  ξ_{t|t}   = ( ξ_{t|t-1} ⊙ η_t ) / ( 1' (ξ_{t|t-1} ⊙ η_t) )         η_t[j] = densité gaussienne de x_t dans l'état j,  ⊙ : produit terme à terme
vraisemblance :  ℓ = Σ_t ln( 1' (ξ_{t|t-1} ⊙ η_t) )
```

On obtient la **probabilité filtrée** `P(S_t | x_1..x_t)`. Le **lissage de Kim (1994)** repasse en arrière et calcule `P(S_t | x_1..x_T)`, la **probabilité lissée**, qui utilise aussi les observations *après* `t`.

La distinction compte :
- la **filtrée** est ce qu'on aurait su ce jour-là : la seule utilisable pour décider ou comme variable d'un modèle ;
- la **lissée** est plus nette mais **regarde l'avenir** : à réserver à la description du passé.

Dans les deux cas, les paramètres (`μ_j`, `σ_j`, `p_ij`) sont estimés sur tout l'échantillon : la lecture est descriptive. La page trace les deux courbes.

### 6.3 Combien de régimes ? Les états imaginaires

Sur un bruit sans aucun régime, un modèle à deux états trouve souvent des états qui n'existent pas (il ajuste le bruit). La page compare au modèle à **un seul régime** par le BIC :

```
ΔBIC = BIC(k régimes) − BIC(1 régime)           « régimes soutenus » si ΔBIC ≤ −2, sinon « un seul régime suffit »
```

Le test du dépôt vérifie qu'à partir de bruit blanc, deux tirages sur trois concluent « un seul régime suffit ».

### 6.4 Le HMM du projet

Le projet possède un HMM gaussien (`features/regime_detection.py`, bibliothèque `hmmlearn`), estimé par l'algorithme **EM** (espérance-maximisation), avec un choix du nombre d'états par BIC (`select_n_states_bic`). La page le **réutilise** (pas de second HMM) et ajoute deux précautions :

1. **Échelle.** `hmmlearn` ajoute un plancher de `10⁻³` à la variance de chaque état (`min_covar`). Pour des rendements décimaux (variance ≈ `10⁻⁴`), ce plancher *écrase* la variance réelle et les états ne se distinguent plus. La page travaille donc en pourcent.
2. **Optima locaux.** L'EM peut s'arrêter sur un optimum local (deux états quasi identiques). La page garde le meilleur de 3 départs aléatoires, comme le fait déjà `select_n_states_bic` pour le BIC.

L'état de **stress** est celui de plus forte variance ; la probabilité affichée est la probabilité **filtrée** de cet état (algorithme avant écrit à la main, jamais `predict_proba`, qui lisse).

*Réel* (`^GSPC`, 2016-2026) : le Markov-switching à 2 régimes bat le régime unique de 1 121 points de BIC ; le HMM retient 3 états.

> **À retenir.** Filtrée = ce qu'on savait ; lissée = ce qu'on sait maintenant. Comparer à un seul régime par le BIC ; un régime « trouvé » n'existe pas forcément.

---

## 7. Prévision hors échantillon et comparaison de modèles

Un modèle peut très bien décrire le passé et mal prévoir : il a vu les données. Prévoir, c'est n'utiliser que le passé.

### 7.1 La procédure

Pour chaque date `j` après un apprentissage minimal (750 jours par défaut) :

- les **paramètres** sont estimés sur les données **antérieures au bloc** qui contient `j` : fenêtre **expansive** (tout le passé) ou **glissante** (les `W` derniers jours) ;
- on les **réestime tous les `k` jours** (60 par défaut) ; entre deux réestimations, ils sont **figés** (`arch.fix`) et seul le filtre de variance avance : `σ_j²` ne dépend que des rendements jusqu'à `j − 1` ;
- on obtient `σ̂_j²` et des quantiles de rendement pour la VaR.

Le test du dépôt vérifie l'absence de fuite : les prévisions calculées sur la série tronquée à une date sont identiques à celles calculées sur la série entière aux mêmes dates.

### 7.2 Évaluer une prévision de variance avec un proxy bruité

On compare `σ̂_j²` à un proxy `P_j` de la vraie variance (`r_j²` ou Parkinson). Comme le proxy est bruité (§1.2), toutes les fonctions de perte ne sont pas admissibles. Patton (2011) montre que seules certaines familles classent correctement les modèles malgré le bruit. Deux sont retenues :

```
QLIKE(P, h) = P/h − ln(P/h) − 1          (≥ 0 ; nul seulement si h = P)
Erreur quadratique (MSE)(P, h) = (P − h)²
```

Le **QLIKE** pénalise davantage la sous-prévision que la sur-prévision : sous-estimer la variance coûte plus cher (en risque) que la surestimer. Il est moins dominé par les journées extrêmes que la MSE.

*Exemple simulé* (GARCH(1,1), vraie variance connue, proxy `r²`, n = 3 000) : perte moyenne avec la vraie variance : QLIKE = 1,286, MSE = 3,61 ; avec la variance doublée : 1,476 et 5,04 ; avec la variance divisée par deux : 1,600 et 4,11. La vérité a la perte minimale, **malgré** un proxy très bruité ; la sous-prévision (×0,5) est pénalisée plus que la sur-prévision (×2) par le QLIKE (1,600 contre 1,476).

### 7.3 Régression de Mincer-Zarnowitz

On régresse le proxy sur la prévision : `P_j = a + b · σ̂_j² + e_j` (erreurs de Newey-West). Une prévision sans biais a `a = 0` et `b = 1` ; la page teste les deux ensemble (test de Wald). `b < 1` : les prévisions sont trop dispersées ; `b > 1` : trop timides. Si la prévision est constante, la pente n'est pas identifiable (résultat « dégénéré » affiché comme tel).

### 7.4 Diebold-Mariano

Pour comparer deux modèles `A` et `B`, on forme la différence de pertes `d_t = L(A)_t − L(B)_t`. Sous H0 (même précision), `E[d_t] = 0`. La statistique :

```
DM = d̄ / √( LRV(d) / T )          LRV : variance de long terme de d (autocorrélation prise en compte)
```

On applique la correction de petit échantillon de Harvey, Leybourne et Newbold (1997) et la loi de Student. C'est la fonction du projet (`validation/diebold_mariano.py`, ADR 0003) : à un pas (`h = 1`, le cas de cette page) il faut au moins 10 observations ; à un horizon `h > 1`, où les pertes voisines se recouvrent, elle **refuse de conclure** sous 15 blocs indépendants (`n / h`). `DM < 0` : le modèle `A` perd moins que la référence. La page compare chaque modèle à une **référence** (RiskMetrics par défaut) et corrige les p-values du nombre de comparaisons par Benjamini-Hochberg.

### 7.5 Model Confidence Set

Quand on compare beaucoup de modèles, le « meilleur » peut l'être par chance. Le **Model Confidence Set** (Hansen, Lunde, Nason 2011) renvoie l'ensemble des modèles qu'on **ne peut pas exclure** au niveau choisi (90 % ici). Procédure : tester « tous les modèles de l'ensemble ont la même perte espérée » ; si rejeté, éliminer le pire, recommencer ; s'arrêter au premier non-rejet. Les p-values sont obtenues par **bootstrap par blocs** (qui respecte l'autocorrélation des pertes). **Lecture :** les modèles « dans le MCS » ne sont pas distinguables ; ceux qui en sont sortis sont significativement pires. Un MCS qui contient tout le monde est une information : les données ne permettent pas de départager.

### 7.6 Backtest de la VaR

La **Value-at-Risk** à 1 % est le seuil sous lequel le rendement du jour doit tomber 1 fois sur 100. Ici le seuil est `μ + σ̂_j · q`, où `q` est le quantile à 1 % (ou 5 %) des résidus standardisés du bloc d'estimation (simulation historique filtrée : elle capte les queues épaisses sans supposer de loi). Un **dépassement** est un rendement inférieur au seuil.

**Test de Kupiec (1995)** : le taux de dépassements vaut-il le niveau `p` ? Avec `x` dépassements sur `n` jours et `π̂ = x/n` :

```
LR_pof = −2 · ln[ (1 − p)^{n−x} · p^x ] + 2 · ln[ (1 − π̂)^{n−x} · π̂^x ]        ~ χ²(1) sous H0 (taux = p)
```

**Test d'indépendance de Christoffersen (1998)** : les dépassements arrivent-ils en grappes ? On modélise « dépassement ou non » par une chaîne de Markov d'ordre 1 ; avec `n_ij` le nombre de passages de l'état `i` à l'état `j` :

```
LR_ind = −2 · ln( L(π) / L(π_01, π_11) )       ~ χ²(1)     π_01 = n_01/(n_00+n_01),  π_11 = n_11/(n_10+n_11)
LR_cc  = LR_pof + LR_ind                       ~ χ²(2)     (test conjoint : bon taux ET indépendance)
```

*Exemple.* 10 dépassements en 250 jours au niveau 1 % (4 %, au lieu de 2,5 attendus) : LR_pof = 12,96, p = 0,0003 (modèle rejeté) ; avec 2 dépassements, LR = 0,11, p = 0,74 (compatible). Une VaR à variance **constante** sur une série à volatilité groupée dépasse en grappes : l'indépendance est rejetée ; la vraie VaR conditionnelle n'est pas rejetée (testé sur 5 tirages).

### 7.7 Exemple réel

`^GSPC`, 1 762 dates hors échantillon, proxy `r²`, 3 modèles réestimés tous les 60 jours (30 réestimations chacun, aucun échec ni non-convergence) :

| Modèle | QLIKE moyen | Pente de Mincer-Zarnowitz | DM vs RiskMetrics (p corrigé) | Dans le MCS 90 % | Dépassements à 1 % |
|---|---|---|---|---|---|
| GJR-GARCH Student | 1,5225 | 0,83 | 0,170 | oui | 19 (1,08 %) |
| GARCH(1,1) normal | 1,5285 | 0,95 | 0,036 | oui | 17 (0,96 %) |
| RiskMetrics (λ = 0,94) | 1,5742 | 0,88 | (référence) | **non** | 41 (2,33 %, Kupiec p < 0,001) |

Lecture : les deux GARCH ne sont pas distinguables entre eux (tous deux dans le MCS) ; RiskMetrics est exclu du MCS et sous-estime le risque extrême (41 dépassements au lieu d'environ 18 attendus à 1 % sur 1 762 jours). Un détail à ne pas sur-interpréter : le GARCH(1,1) normal est déclaré meilleur que RiskMetrics par Diebold-Mariano corrigé (p = 0,036) alors que le GJR-Student, dont le QLIKE moyen est pourtant plus bas, ne l'est pas (p = 0,17). Le DM compare la différence de pertes **jour par jour** et tient compte de sa variabilité : un écart moyen plus grand peut être plus bruité. C'est une raison de plus de lire l'ensemble (MCS, DM, MZ, VaR) plutôt que le seul QLIKE moyen.

> **À retenir.** Prévoir = paramètres estimés sur le passé seulement, réestimés régulièrement. Juger par QLIKE (robuste au bruit du proxy), puis MZ, DM corrigé et MCS ; ne jamais lire le seul rang. Valider la VaR par Kupiec ET Christoffersen.

---

## 8. Multivarié : VAR, Johansen, VECM, DCC

Onglet « Multivarié » de `/exploration`. Il s'applique à la sélection d'actifs de la page.

### 8.1 Le VAR

Un **vecteur autorégressif** relie chaque série à son passé et à celui des autres. Pour `y_t` un vecteur de `k` rendements :

```
y_t = c + A_1 y_{t-1} + … + A_p y_{t-p} + u_t        u_t : chocs, de matrice de covariance Σ
```

`A_i[a][b]` est l'effet de la variable `b` au retard `i` sur l'équation de `a`. L'ordre `p` est choisi par le BIC (entre 1 et un maximum).

**Stabilité.** On écrit le VAR(p) sous forme d'un VAR(1) plus grand (la **matrice compagnon**). Le système est stable si toutes ses valeurs propres sont de module < 1 : alors un choc finit par s'éteindre. La page affiche « stable » ou « instable ».

### 8.2 Réponses impulsionnelles

Un VAR stable est une moyenne mobile infinie : `y_t = μ + Σ_h Ψ_h u_{t-h}`. `Ψ_h` mesure l'effet, `h` périodes plus tard, d'un choc `u`. Les chocs `u` sont **corrélés** entre séries, donc « un choc sur la série 1 seule » n'a pas de sens direct. On **orthogonalise** par la décomposition de Cholesky de la covariance :

```
Σ = P · P'          (P triangulaire inférieure)          Θ_h = Ψ_h · P         (réponse à un choc ORTHOGONAL d'un écart-type)
```

**Conséquence importante.** Le résultat dépend de l'**ordre** des séries : la première ne réagit pas *à l'instant 0* aux chocs des suivantes, la deuxième réagit à la première, etc. L'ordre de la page est celui de la sélection ; la lecture doit en tenir compte.

Les **bandes à 90 %** sont obtenues par Monte-Carlo : on simule 200 séries du VAR estimé (chocs gaussiens de covariance `Σ`, graine fixe), on réestime le VAR sur chacune, on prend les quantiles 5 % et 95 % des réponses. *Remarque d'ingénierie :* la fonction `irf_resim` de statsmodels repasse la **même graine** à chaque réplication ; avec une graine fixée, les 200 séries sont identiques et la bande s'effondre en un point. La page écrit donc sa propre boucle (test de non-régression dans le dépôt).

### 8.3 Décomposition de la variance de l'erreur de prévision (FEVD)

Quelle part de l'incertitude sur la série `i` à l'horizon `H` vient des chocs de la série `j` ?

```
ω_{ij}(H) = Σ_{h=0..H-1} (Θ_h[i][j])²  /  Σ_{j'} Σ_{h=0..H-1} (Θ_h[i][j'])²           Σ_j ω_{ij}(H) = 1
```

Elle dépend elle aussi de l'ordre de Cholesky.

### 8.4 Cointégration

Deux prix peuvent chacun dériver (racine unitaire) et pourtant rester **liés** : leur écart `y_t − β x_t` est stationnaire. On dit qu'ils sont **cointégrés** (Engle et Granger 1987). Exemple : `x_t` marche aléatoire, `y_t = 2 x_t + bruit stationnaire`. C'est une relation de **niveaux** : on travaille donc sur le **log des prix**, pas sur les rendements (qui effacent la relation de long terme).

**Le VECM.** Le modèle à correction d'erreur s'écrit :

```
Δy_t = Π · y_{t-1} + Γ_1 Δy_{t-1} + … + Γ_{p-1} Δy_{t-p+1} + c + u_t          Π = α · β'
```

- `β` : les **relations de long terme** (les vecteurs de cointégration) ;
- `α` : les **vitesses d'ajustement**, c'est-à-dire de combien chaque série corrige l'écart à la relation de long terme `β' y_{t-1}` à chaque période.

Le **rang** `r` de `Π` est le nombre de relations de long terme : `r = 0` aucune (les séries dérivent indépendamment), `r = k` toutes stationnaires, `0 < r < k` cointégration.

### 8.5 Test de Johansen

Johansen (1988, 1991) estime `Π` sans imposer son rang, calcule les valeurs propres `λ̂_1 > … > λ̂_k` d'un problème de corrélations canoniques, et teste le rang par la **statistique de la trace** :

```
λ_trace(r) = − T · Σ_{i = r+1..k} ln(1 − λ̂_i)           H0 : rang ≤ r
```

(la statistique de la **valeur propre maximale** `−T ln(1 − λ̂_{r+1})` teste « rang = r » contre « rang = r+1 »). Les valeurs critiques ne sont pas celles d'un χ² ; elles sont tabulées (statsmodels). La page teste de `r = 0` vers le haut et retient le **premier rang non rejeté** à 5 %. Les vecteurs de cointégration sont **normalisés** sur la première série.

*Exemple simulé* (`x` marche aléatoire, `y = 2x + AR(1)`, n = 1 500, constante, 1 retard) :

| Hypothèse (H0 : rang ≤ r) | Statistique de la trace | Valeur critique à 5 % | Décision |
|---|---|---|---|
| r = 0 | 340,5 | 15,49 | rejeté |
| r = 1 | 0,3 | 3,84 | non rejeté |

Rang retenu : 1. Vecteur de cointégration normalisé : `(1 ; −0,501)`, soit `x − 0,5 y ≈ stationnaire`, équivalent à `y ≈ 2x`.

**Lecture du VECM sur ce rang.** L'**écart** `ECT_t = β' y_t` (centré) est stationnaire. Pour un rang 1, son coefficient de retour vers sa moyenne est `vitesse = β' α` ; l'écart suit en gros `ECT_t ≈ (1 + vitesse) · ECT_{t-1} + bruit`. La **demi-vie** de l'écart est :

```
demi-vie = ln(0,5) / ln(1 + vitesse)          (si −1 < vitesse < 0)
```

*Exemple simulé* : `vitesse = −0,511`, demi-vie = 0,97 période : un écart est comblé de moitié en une période. Les vitesses α estimées sont (−0,001 ; 1,017) : c'est la série `y` qui corrige l'écart, `x` ne bouge pas (elle guide le long terme).

*Réel* (`^GSPC`, `^NDX`, `XLK`, log des cours, 2021-2026, constante, 1 retard) : le test ne détecte aucune relation de long terme (rang 0) ; le VAR(1) sur les rendements est stable.

> **À retenir.** VAR sur les rendements : lire les réponses avec leur ordre de Cholesky. Cointégration sur les log-niveaux : le rang compte les relations de long terme ; vitesse et demi-vie disent à quelle vitesse un écart se résorbe.

### 8.6 DCC-GARCH : des corrélations qui bougent

Bloc « DCC-GARCH » de l'onglet Multivarié, calculé au clic (quelques secondes). Les corrélations entre actifs ne sont pas fixes : elles montent souvent dans les crises, au moment où la diversification serait la plus utile. Une corrélation sur fenêtre glissante le montre, mais elle dépend du choix de la fenêtre et réagit avec retard. Le **DCC** (*dynamic conditional correlation*, Engle 2002) modélise la corrélation comme la variance d'un GARCH : elle réagit aux chocs communs récents et revient vers sa moyenne de long terme.

**Deux étapes.**

1. *Un GARCH par série* (GARCH(1,1) ou GJR, loi normale ou Student, estimé par `arch`). On en tire les **résidus standardisés** `z_{i,t} = ε_{i,t} / σ_{i,t}` : chaque série ramenée à une variance 1, sans son regroupement de volatilité.
2. *La dynamique des corrélations*, commune à toutes les paires, avec deux paramètres `a` et `b` :

```
Q̄ = (1/T) Σ_t z_t z_t'                                   (corrélation moyenne des z : la cible de long terme)
Q_t = (1 − a − b) · Q̄ + a · z_{t-1} z_{t-1}' + b · Q_{t-1}        Q_1 = Q̄
R_t = diag(Q_t)^{-1/2} · Q_t · diag(Q_t)^{-1/2}           (on renormalise : diagonale de 1, c'est une matrice de corrélation)
```

`a` mesure la réaction à un choc commun d'hier, `b` la mémoire ; il faut `a ≥ 0`, `b ≥ 0`, `a + b < 1`. La covariance complète vaut `H_t = D_t R_t D_t`, avec `D_t` la matrice diagonale des volatilités GARCH.

**Estimation.** La log-vraisemblance se sépare en une partie « volatilités » (étape 1) et une partie « corrélations », la seule qui dépende de `a` et `b` :

```
ℓ_C(a, b) = −½ · Σ_t [ ln det R_t + z_t' R_t⁻¹ z_t − z_t' z_t ]
```

La récurrence de `Q_t` est un filtre linéaire : la page la calcule d'un bloc pour toutes les dates (`scipy.signal.lfilter`), puis maximise `ℓ_C` sous contraintes (SLSQP) à partir du meilleur point d'une petite grille. Le prix de la simplicité : **un seul couple (a, b) pour toutes les paires**. Toutes les corrélations ont la même vitesse ; seules leurs moyennes de long terme diffèrent. La page accepte au plus 6 séries.

**Erreurs-types.** Erreurs-types robustes (« sandwich »), **conditionnelles à l'étape 1** : elles ignorent l'incertitude des GARCH univariés et sont donc un peu optimistes (la correction complète d'Engle et Sheppard 2001 n'est pas faite). Quand `a ≈ 0`, la corrélation ne bouge pas et `b` ne joue plus aucun rôle : il n'est pas identifié, la page n'affiche pas son erreur-type.

**Dynamique ou constante ?** Avec `a = b = 0`, `R_t = Q̄` normalisée : c'est la **corrélation conditionnelle constante** (CCC, Bollerslev 1990). Les deux modèles partagent la même étape 1 et la même cible `Q̄` ; seuls `a` et `b` diffèrent. La page compare `BIC = −2 ℓ_C + 2 ln T` à celui du CCC : `ΔBIC ≤ −2` donne le verdict « corrélations dynamiques ».

*Pourquoi pas la p-valeur de `a` ?* Sans dynamique, `a = 0` est sur la borne de l'espace des paramètres et `b` n'est plus identifié : le test de Student habituel ne s'applique pas. Une p-valeur de `a` faible avec un ΔBIC positif se lit donc « peut-être un peu de dynamique, pas assez pour justifier deux paramètres de plus ». Exemple réel (S&P 500, or, EUR/USD, 5 ans) : `â = 0,009`, p = 0,014, mais ΔBIC = +2,4.

**Le même modèle ailleurs dans PATRICK.** `tracking/dcc.py` estime déjà un DCC(1,1), plus simple (GARCH normal, pas d'erreurs-types, ni comparaison au CCC), pour deux usages : la covariance prévue des fonds (estimateur `dcc` de `tracking/covariance.py`) et la carte des corrélations dynamiques de la page Portefeuille. Les deux codes ont la même vraisemblance (vérifié dans les tests) et trouvent les mêmes `a` et `b` à 10⁻⁴ près sur un DCC simulé ; celui de l'étude est vectorisé, environ quatre fois plus rapide.

**Ce qu'affiche la page.** Pour chaque paire : la corrélation DCC jour par jour, la corrélation glissante sur la fenêtre choisie (pour comparer), la moyenne, le minimum, le maximum, la dernière valeur, la **prévision pour la période suivante** (`Q_{T+1}` se calcule avec les données du dernier jour) et la valeur de long terme (`Q̄` normalisée) ; puis les matrices du dernier jour et de la période suivante. La **demi-vie** d'un choc de corrélation vaut `ln 0,5 / ln(a + b)`.

*Exemples simulés* (fonction `dcc` de `simulate.py`, GARCH(1,1) α = 0,08, β = 0,90 pour chaque série) :
- *Vraie dynamique* (`a = 0,05`, `b = 0,92`, corrélation de long terme 0,5, n = 3 000, graine 5) : `â = 0,056 ± 0,010`, `b̂ = 0,888 ± 0,022`, demi-vie 12 jours, ΔBIC = −76, verdict « dynamique ». La corrélation estimée suit la vraie (corrélation entre les deux trajectoires : 0,986) alors qu'elle varie de 0,11 à 0,78 ; la corrélation glissante sur 60 jours ne fait que 0,73.
- *Corrélations constantes* (`a = b = 0`, trois séries de corrélations 0,5, 0,2 et 0,3, graine 6) : `â = 0` (sur la borne), `b` non identifié, ΔBIC = +16, verdict « constante » ; la matrice de long terme estimée vaut 0,52, 0,26 et 0,30.

> **À retenir.** Le DCC donne une corrélation jour par jour, qui réagit aux chocs communs et revient vers sa moyenne. Lire d'abord le ΔBIC contre la corrélation constante, puis `a` (réaction), `a + b` (persistance) et la demi-vie. Tout est estimé sur l'échantillon entier : c'est une description, pas une prévision testée hors échantillon.

### 8.7 Copules : les krachs sont-ils communs ?

La corrélation dit si deux actifs bougent ensemble *en moyenne*. Une **copule** décrit le lien une fois retirée la forme de chaque série (on travaille sur les rangs). La **dépendance de queue** `λ` est la part des jours extrêmes de A qui sont aussi extrêmes pour B, à la limite :

| Copule | `λ` en baisse | `λ` en hausse |
|---|---|---|
| Gaussienne (`ρ`) | 0 | 0 |
| Student (`ρ`, `ν`) | `2·t_{ν+1}( −√((ν+1)(1−ρ)/(1+ρ)) )` | la même |
| Clayton (`θ > 0`) | `2^(−1/θ)` | 0 |

La page ajuste les trois par maximum de vraisemblance et les classe au BIC (moins de 2 points d'écart : la gaussienne est gardée). À côté, la fréquence observée au seuil de 5 %. *Tests du dépôt :* vraisemblances identiques à `statsmodels`, paramètres retrouvés sur des tirages de Student(0,5 ; 4) et de Clayton(2). La formule de `λ` de Student de `statsmodels` est fausse (parenthèses manquantes autour de `1 + ρ`) ; celle de la page est vérifiée par simulation. Limite : les dates sont supposées indépendantes, alors que la volatilité est groupée.

### 8.8 Indice de queue : à quel point les extrêmes sont-ils fréquents ?

`P(perte > x)` décroît comme `x^(−α)` : plus `α` est petit, plus les extrêmes sont fréquents, et les moments d'ordre supérieur à `α` sont infinis. **Hill (1975)** l'estime sur les `k` plus grandes valeurs ; `k` est choisi pour que la queue ajustée soit la plus proche de la queue observée (Clauset, Shalizi et Newman 2009). Cette estimation est biaisée vers le bas ; celle de la page est corrigée (**Huisman et al. 2001** : régression de `1/α(k)` sur `k`, lue en `k = 0`). L'intervalle vient d'un bootstrap par blocs.

*Couverture mesurée* (100 tirages par cas, 1 000 et 2 500 dates, Student 3, 4, 6 et GARCH) : l'intervalle annoncé à 95 % contient la vraie valeur dans **79 à 93 %** des cas, contre 10 à 56 % pour la formule classique. Il est donc un peu trop étroit, et « non tranché » est la lecture la plus fréquente. Détail dans `tests/econometrics/test_tails.py`.

---

## 9. Pièges : la check-list

1. **Un modèle ajusté sur tout l'échantillon n'est pas une prévision.** Utiliser l'onglet Prévision (réestimation sur le passé).
2. **Ne jamais exporter un GARCH estimé sur tout l'échantillon comme variable d'apprentissage d'un modèle ML** : c'est une fuite d'information. Il faut réestimer pli par pli et utiliser la variance filtrée, jamais lissée (le projet le fait déjà pour EGARCH, HMM, Kalman et résidu ARIMA via `fit_end_idx`).
3. **Chasse au meilleur modèle.** 20 spécifications sur 66 séries donnent des « gagnants » par pur hasard. Compter les essais, corriger (Benjamini-Hochberg), lire le MCS plutôt que le rang.
4. **`r²` est un proxy très bruité** (écart-type 1,41 fois sa moyenne) : utiliser QLIKE/MSE, et Parkinson ou Garman-Klass quand les prix OHLC existent.
5. **Convergence.** Lire la colonne « Convergence », les erreurs-types manquantes, la persistance ≈ 1. Un résultat non convergé est un résultat de moindre valeur, pas une absence de résultat.
6. **Fréquences mixtes.** Quotidien et mensuel séparément ; saisonnalité seulement sur le mensuel.
7. **Un test à 5 % se trompe 1 fois sur 20**, même quand tout va bien ; regarder plusieurs tests et plusieurs tirages.
8. **Ordre de Cholesky** pour les réponses impulsionnelles et la FEVD.
9. **Échelle.** Les paramètres de variance sont en %² : `ω` n'est pas comparable à un `ω` en décimal.
10. **Une moyenne qui « bat la constante » en échantillon n'est pas exploitable** : épisodes extrêmes, ΔBIC dominé par quelques semaines. Vérifier hors échantillon.
11. **Mémoire longue ou AR ?** Dans un ARFIMA, `d` et un AR proche de 1 se confondent : comparer `p = 0` et `p = 1` avant de conclure (§4.7).
12. **Une prime de risque non significative n'est pas une absence de prime** : en journalier, le GARCH-M manque de puissance (§5.9).

---

## 10. Ce qui n'est pas fait, et pourquoi

| Élément | Raison |
|---|---|
| **Un seul code pour le DCC** | Deux implémentations coexistent (§8.6) : `tracking/dcc.py` pour la covariance des fonds et la carte de la page Portefeuille, `econometrics/dcc.py` pour l'étude. Faire passer la première par la seconde (plus rapide, choix du GJR et de la Student, erreurs-types) changerait les covariances des fonds, même de peu : décision à prendre, avec ses effets sur les fonds et le golden master. Non fait. |
| **Erreurs-types complètes du DCC** | Correction d'Engle et Sheppard (2001) pour l'incertitude de l'étape 1. Les erreurs-types affichées sont conditionnelles à l'étape 1. Non fait. |
| **Pont vers l'apprentissage automatique** (variables GJR, APARCH, HAR, `d` de l'ARFIMA, prime du GARCH-M, corrélations DCC en walk-forward) | Ajouter des variables au pipeline change l'empreinte de configuration de tous les runs et invalide le golden master (régénération via une branche dédiée). À faire en option, hors de l'empreinte par défaut, comme l'interrupteur de l'ADR 0012. Non fait. |
| **EVT (queues GPD), ondelettes, entropie** | Backlog du cadrage. L'indice de queue (§8.8) est fait, pas l'ajustement d'une loi GPD. |

---

## 11. Carte du code

Chemins relatifs à `patrick/`.

| Sujet | Module (fonctions) | Tests |
|---|---|---|
| Processus simulés | `patrick/econometrics/simulate.py` (`garch11`, `arma`, `arfima`, `arfima_exact`, `garch_m`, `dcc`, `random_walk`) | `test_econometrics_basics.py` et les tests de chaque modèle |
| Transformations | `econometrics/transforms.py` (`apply_transform`, `parkinson_variance`, `garman_klass_variance`) | `test_econometrics_basics.py` |
| Stationnarité | `econometrics/unitroot.py` (`unit_root_tests`, `cross_verdict`, `zivot_andrews`) ; ratio de variance et Hurst : `exploration/studies.py` | `test_econometrics_basics.py` |
| Ruptures | `econometrics/breaks.py` (`bai_perron`, `local_whittle_d`), `econometrics/online_breaks.py` (`online_breaks`) | `test_breaks.py`, `test_online_breaks.py` |
| Copules et indice de queue | `econometrics/copulas.py` (`tail_copulas`), `exploration/tails.py` (`tail_index`) | `test_copulas.py`, `test_tails.py` |
| Dépendance | `econometrics/serial.py` (`dependence_summary`, `bds_test`) ; ACF/Ljung-Box/ARCH-LM : `exploration/studies.py::memory` | `test_econometrics_basics.py` |
| Moyenne | `econometrics/mean_models.py` (`fit_arma_grid`, `gph_d`) | `test_econometrics_mean.py` |
| ARFIMA exact | `econometrics/arfima.py` (`fit_arfima`, `arfima_acvf`, `durbin_levinson`, `profile_loglik`) | `test_econometrics_arfima.py` |
| Variance | `econometrics/variance_models.py` (`fit_variance_model`, `fit_variance_grid`, `fit_har`, `engle_ng`) | `test_econometrics_variance.py` |
| GARCH-M | `econometrics/garch_m.py` (`fit_garch_m`, `filter_garch_m`) | `test_econometrics_garch_m.py` |
| Régimes | `econometrics/regimes.py` (`markov_switching`, `hmm_reading`) ; HMM : `features/regime_detection.py` | `test_econometrics_regimes.py` |
| Prévision | `econometrics/forecast_eval.py` (`variance_forecasts`, `compare_forecasts`, `kupiec_pof`, `christoffersen`, `evaluate_forecasts`) | `test_econometrics_forecast.py` |
| Multivarié | `econometrics/multivariate.py` (`var_analysis`, `johansen`, `vecm`) | `test_econometrics_multivariate.py`, `test_exploration_multivariate.py` |
| DCC-GARCH | `econometrics/dcc.py` (`fit_dcc`, `estimate_dcc`, `correlation_path`) ; route : `webapp/routes/exploration.py::_dcc` (cache disque). Covariance des fonds et carte : `tracking/dcc.py` (existant) | `test_econometrics_dcc.py`, `test_exploration_multivariate.py` |
| Cache des résultats | `webapp/econometrics_cache.py` | `test_econometrics_routes.py` |
| Routes et page | `webapp/routes/econometrics.py`, `templates/econometrics.html`, `static/econometrics.js`, `webapp/i18n/econometrics.py` ; multivarié : `webapp/routes/exploration.py`, `static/exploration.js` | `test_econometrics_routes.py`, `test_exploration_multivariate.py` |
| Comparaison et correction | `validation/diebold_mariano.py`, `validation/fdr.py` (existants, réutilisés) | tests existants |

Cadrage de la conception : `docs/superpowers/specs/2026-11-03-econometrie-serie-design.md`.

---

## 12. Exercices avec la page

**Exercices chiffrés.** Une calculatrice suffit. Chercher d'abord, ouvrir le corrigé ensuite.

**Exercice A. Log-rendement (§1.1).** Un cours passe de 100 à 105, puis revient à 100. Quels sont les deux log-rendements, et leur somme ? Même question avec les rendements simples.

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* `ln(105/100)` = 4,88 %, puis `ln(100/105)` = −4,88 % : la somme est nulle, comme le chemin parcouru. En rendements simples : +5,00 % puis −4,76 %, dont la somme (+0,24 %) ne dit rien de juste. C'est l'intérêt de l'additivité.

</details>

**Exercice B. Parkinson (§1.3).** Dans la journée, le plus haut est 102 et le plus bas 99. Quelle volatilité du jour l'estimateur de Parkinson donne-t-il ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* `ln(102/99)` = 0,02985 ; au carré, 0,000891 ; divisé par `4 ln 2` = 2,773, il reste 0,000321. La racine carrée donne 1,79 % pour la journée (hors nuit).

</details>

**Exercice C. Ljung-Box (§3.2).** Sur 500 rendements, la première autocorrélation vaut 0,10. Le test à un seul retard rejette-t-il l'absence d'autocorrélation à 5 % (seuil du χ²(1) : 3,84) ? L'effet est-il gros ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* `Q = n(n + 2) · ρ̂² / (n − 1)` = 500 × 502 × 0,01 / 499 = 5,03 : le test rejette. Pourtant la veille n'explique que `0,10²` = 1 % de la variance du lendemain. Significatif ne veut pas dire important, et rien ne dit que les frais seraient couverts.

</details>

**Exercice D. GARCH (§5.1).** Un GARCH(1,1) sur des rendements en % a `ω = 0,02`, `α = 0,08`, `β = 0,90`. (a) Quelle est la volatilité quotidienne de long terme ? (b) La demi-vie d'un choc ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* (a) `σ̄² = 0,02 / (1 − 0,98)` = 1, donc 1 % par jour. (b) `ln(0,5) / ln(0,98)` = 34,3 séances : un choc met environ un mois et demi de bourse à perdre la moitié de son effet.

</details>

**Exercice E. Après un choc (§5.1).** Même modèle. Hier la variance était à son niveau de long terme (1) et le rendement a été de −3 %. Quelle variance le modèle prévoit-il pour aujourd'hui, puis à cinq jours ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* Aujourd'hui (`h = 1`) : `0,02 + 0,08 × 9 + 0,90 × 1` = 1,64, soit une volatilité de 1,28 %. À `h = 5` : `1 + 0,98⁴ × (1,64 − 1)` = 1,59. La variance redescend lentement : c'est le regroupement de volatilité. Le signe du rendement n'a pas compté ; il compterait dans un GJR ou un EGARCH (§5.2).

</details>

**Exercice F. Kupiec (§7.6).** Une VaR à 1 % est dépassée 6 fois en 250 jours. Le modèle est-il rejeté à 5 % ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* On attendait 2,5 dépassements. La formule donne `LR_pof` = 3,56, sous le seuil 3,84 (p = 0,059) : pas rejeté, de justesse. Avec un an de données, le test distingue mal une VaR correcte d'une VaR dépassée deux fois trop souvent : « non rejeté » ne veut pas dire « validé ».

</details>

**Exercices sur la page.** Ils se font dans l'application, sans corrigé : le résultat dépend des données du jour.

1. **Marche aléatoire contre rendement.** Chargez `^GSPC`, transformation « log-rendement », onglet Stationnarité : lisez le tableau (quatre tests) et le verdict. Passez ensuite la transformation à « différence fractionnaire » avec `d = 0,4` : comparez.
2. **Les trois faits stylisés.** Onglet Dépendance sur un indice : relevez `ρ̂_1` (proche de 0), l'ACF de `x²` (positive sur de nombreux retards), le rejet ARCH-LM. Refaites sur une série FRED mensuelle : que devient le regroupement de volatilité ?
3. **La constante est dure à battre.** Onglet Moyenne sur 5 actifs différents : combien « battent » la constante ? Regardez la colonne « p corrigé » : combien survivent à la correction ?
4. **L'effet de levier.** Onglet Variance : ajustez GARCH (normale) puis GJR (normale) sur une action. Comparez BIC, γ, et le test d'ensemble d'Engle-Ng. Tracez la courbe d'impact des nouvelles : est-elle symétrique ?
5. **Les queues.** Même modèle, loi normale puis Student : comparez le BIC et `ν̂`. Que dit le QQ-plot ?
6. **Convergence.** Dans la grille, cochez FIGARCH et GED : y a-t-il des échecs ou des non-convergences ? Où sont-ils affichés ?
7. **Prévoir pour de vrai.** Onglet Prévision : comparez GARCH, GJR-t et RiskMetrics. Lisez dans l'ordre : QLIKE, MCS, DM corrigé, puis les dépassements de VaR. Un modèle gagne-t-il *et* passe-t-il Kupiec ?
8. **Cointégration.** Dans `/exploration`, sélectionnez deux ETF d'un même secteur, onglet Multivarié : le rang de Johansen est-il 1 ? Si oui, lisez la demi-vie de l'écart.
9. **La mémoire de la volatilité.** Onglet Moyenne, bloc ARFIMA exact, `p = q = 0` : estimez `d` sur les log-rendements d'un indice, puis passez la transformation à « rendement² ». Comparez les deux `d` et l'estimation GPH. Refaites avec `p = 1` : `d` tient-il ?
10. **Le risque est-il payé ?** Onglet Variance, bloc GARCH-M : ajustez-le sur un indice avec `σ`, puis `σ²`. `λ` est-il significatif ? Calculez son erreur-type relative à la prime que vous attendriez (§5.9).
11. **Les corrélations de crise.** Dans `/exploration`, sélectionnez un indice américain et un indice européen sur 10 ans, onglet Multivarié, bloc DCC : le verdict est-il « dynamique » ? Où se trouvent le minimum et le maximum de la corrélation ? Comparez la courbe DCC à la corrélation glissante sur 60 puis 250 jours.

---

## 13. Références

Les références sont données par auteur et année, sans lien.

- Adams, MacKay (2007). Bayesian online changepoint detection. *arXiv:0710.3742*.
- Baillie, Bollerslev, Mikkelsen (1996). Fractionally integrated generalized autoregressive conditional heteroskedasticity. *Journal of Econometrics*.
- Benjamini, Hochberg (1995). Controlling the false discovery rate. *Journal of the Royal Statistical Society B*.
- Bollerslev (1986). Generalized autoregressive conditional heteroskedasticity. *Journal of Econometrics*.
- Bollerslev (1990). Modelling the coherence in short-run nominal exchange rates: a multivariate generalized ARCH model. *Review of Economics and Statistics*.
- Bollerslev, Wooldridge (1992). Quasi-maximum likelihood estimation and inference in dynamic models with time-varying covariances. *Econometric Reviews*.
- Brock, Dechert, Scheinkman, LeBaron (1996). A test for independence based on the correlation dimension. *Econometric Reviews*.
- Chow, Denning (1993). A simple multiple variance ratio test. *Journal of Econometrics*.
- Christoffersen (1998). Evaluating interval forecasts. *International Economic Review*.
- Clauset, Shalizi, Newman (2009). Power-law distributions in empirical data. *SIAM Review*.
- Cont (2001). Empirical properties of asset returns: stylized facts and statistical issues. *Quantitative Finance*.
- Corsi (2009). A simple approximate long-memory model of realized volatility. *Journal of Financial Econometrics*.
- Dickey, Fuller (1979). Distribution of the estimators for autoregressive time series with a unit root. *Journal of the American Statistical Association*.
- Diebold, Mariano (1995). Comparing predictive accuracy. *Journal of Business and Economic Statistics*.
- Ding, Granger, Engle (1993). A long memory property of stock market returns and a new model. *Journal of Empirical Finance*.
- Doornik, Ooms (2003). Computational aspects of maximum likelihood estimation of autoregressive fractionally integrated moving average models. *Computational Statistics and Data Analysis*.
- Durbin (1960). The fitting of time-series models. *Revue de l'Institut international de statistique*.
- Elliott, Rothenberg, Stock (1996). Efficient tests for an autoregressive unit root. *Econometrica*.
- Engle (1982). Autoregressive conditional heteroscedasticity with estimates of the variance of United Kingdom inflation. *Econometrica*.
- Engle (2002). Dynamic conditional correlation. *Journal of Business and Economic Statistics*.
- Engle, Granger (1987). Co-integration and error correction. *Econometrica*.
- Engle, Lilien, Robins (1987). Estimating time varying risk premia in the term structure: the ARCH-M model. *Econometrica*.
- Engle, Ng (1993). Measuring and testing the impact of news on volatility. *Journal of Finance*.
- Engle, Sheppard (2001). Theoretical and empirical properties of dynamic conditional correlation multivariate GARCH. *NBER Working Paper* 8554.
- French, Schwert, Stambaugh (1987). Expected stock returns and volatility. *Journal of Financial Economics*.
- Garman, Klass (1980). On the estimation of security price volatilities from historical data. *Journal of Business*.
- Geweke, Porter-Hudak (1983). The estimation and application of long memory time series models. *Journal of Time Series Analysis*.
- Glosten, Jagannathan, Runkle (1993). On the relation between the expected value and the volatility of the nominal excess return on stocks. *Journal of Finance*.
- Granger, Newbold (1974). Spurious regressions in econometrics. *Journal of Econometrics*.
- Genest, Ghoudi, Rivest (1995). A semiparametric estimation procedure of dependence parameters in multivariate families of distributions. *Biometrika*.
- Hill (1975). A simple general approach to inference about the tail of a distribution. *Annals of Statistics*.
- Huisman, Koedijk, Kool, Palm (2001). Tail-index estimates in small samples. *Journal of Business and Economic Statistics*.
- Hamilton (1989). A new approach to the economic analysis of nonstationary time series and the business cycle. *Econometrica*. Hamilton (1994), *Time Series Analysis*, Princeton University Press.
- Hansen (1994). Autoregressive conditional density estimation. *International Economic Review*.
- Hansen, Lunde, Nason (2011). The model confidence set. *Econometrica*.
- Harvey, Leybourne, Newbold (1997). Testing the equality of prediction mean squared errors. *International Journal of Forecasting*.
- Hurst (1951). Long-term storage capacity of reservoirs. *Transactions of the American Society of Civil Engineers*.
- Johansen (1988). Statistical analysis of cointegration vectors. *Journal of Economic Dynamics and Control*. Johansen (1991). *Econometrica*.
- Kim (1994). Dynamic linear models with Markov-switching. *Journal of Econometrics*.
- Kupiec (1995). Techniques for verifying the accuracy of risk measurement models. *Journal of Derivatives*.
- Kwiatkowski, Phillips, Schmidt, Shin (1992). Testing the null hypothesis of stationarity against the alternative of a unit root. *Journal of Econometrics*.
- Ljung, Box (1978). On a measure of lack of fit in time series models. *Biometrika*.
- Lo, MacKinlay (1988). Stock market prices do not follow random walks. *Review of Financial Studies*.
- López de Prado (2018). *Advances in Financial Machine Learning*, chapitre 5 (différenciation fractionnaire). Wiley.
- Lütkepohl (2005). *New Introduction to Multiple Time Series Analysis*. Springer.
- Levinson (1947). The Wiener RMS (root mean square) error criterion in filter design and prediction. *Journal of Mathematics and Physics*.
- McLeod, Li (1983). Diagnostic checking of ARMA time series models using squared-residual autocorrelations. *Journal of Time Series Analysis*.
- Monahan (1984). A note on enforcing stationarity in autoregressive-moving average models. *Biometrika*.
- Müller, Dacorogna, Davé, Olsen, Pictet, von Weizsäcker (1997). Volatilities of different time resolutions. *Journal of Empirical Finance*.
- Nelson (1991). Conditional heteroskedasticity in asset returns: a new approach. *Econometrica*.
- Newey, West (1987). A simple, positive semi-definite, heteroskedasticity and autocorrelation consistent covariance matrix. *Econometrica*.
- Parkinson (1980). The extreme value method for estimating the variance of the rate of return. *Journal of Business*.
- Patton (2011). Volatility forecast comparison using imperfect volatility proxies. *Journal of Econometrics*.
- Phillips, Perron (1988). Testing for a unit root in time series regression. *Biometrika*.
- Raftery (1995). Bayesian model selection in social research. *Sociological Methodology*.
- Sims (1980). Macroeconomics and reality. *Econometrica*.
- Sowell (1992). Maximum likelihood estimation of stationary univariate fractionally integrated time series models. *Journal of Econometrics*.
- Tsay (2010). *Analysis of Financial Time Series*, 3ᵉ éd. Wiley.
- Zivot, Andrews (1992). Further evidence on the Great Crash, the oil-price shock, and the unit-root hypothesis. *Journal of Business and Economic Statistics*.
