# Le RL de PATRICK : fonctionnement, résultats, améliorations, usage dans les fonds

Date : 25/12/2026. Mesures en lecture seule sur la base de ce PC. Suite de [l'analyse du 16/11](analyse-rl-2026-11-16.md).

**Réponse courte.** Le moteur est honnête, mais il n'a pas trouvé d'avantage : 2 runs sur 597 battent acheter-garder, moins que ce que le hasard
donnerait. Il réduit les pertes maximales parce qu'il est moins investi, et une exposition réduite fixe le fait mieux. À ne pas utiliser pour
choisir un sens dans les fonds. Deux essais valent le coup : lui donner les signaux ML, et le limiter à la taille des positions.

## 1. Comment ça fonctionne

1. **Ce qu'il voit** : 12 variables au plus, techniques et macro, choisies par corrélation sur la partie apprise, plus sa position actuelle. Il ne
   voit **ni les probabilités des modèles ML, ni les autres actifs**.
2. **Ce qu'il décide** : tous les 5 jours, être à 0, 50 ou 100 % sur un seul actif. Pas de vente à découvert par défaut.
3. **Ce qui le récompense** : le rendement net de frais, moins celui d'acheter-garder. Les frais sont doublés pendant l'apprentissage.
4. **Comment il apprend** : PPO, un agent neuf par pli et par graine, sur des morceaux d'historique tirés au hasard.
5. **Comment il est jugé** : l'historique avance pli par pli. Les 20 derniers pour cent de chaque entraînement servent de validation. Si l'agent n'y
   bat pas acheter-garder, le pli **se replie** sur acheter-garder. L'agent n'a la main que 50 % du temps (médiane).
6. **Verdict** : « bat » exige un écart significatif à 5 %. « Au-dessus » veut dire mieux, mais sans preuve.

Code : `rl/core.py` (récompense, frais), `rl/walkforward.py` (plis, repli), `rl/agents.py` (apprentissage), `rl/reading.py` (verdict).

## 2. Ce que disent les runs

597 runs terminés avec le moteur actuel :

| Verdict | Runs |
|---|---|
| Sous acheter-garder | 411 |
| Au-dessus, sans preuve | 156 |
| Identique (tout replié) | 24 |
| Cible non négociable | 4 |
| Bat acheter-garder | 2 (WLN.PA, NOKIA.HE) |

| Médiane par run | RL | Acheter-garder | Tendance 200 j |
|---|---|---|---|
| Sharpe | 0,39 | 0,46 | 0,30 |
| Perte maximale | −49 % | −55 % | |

- Excès médian : **−1,7 % par an**. Frais : 0,45 % par an. Environ 10 minutes par run.
- Sur 593 runs exploitables, 4 passent le seuil de 5 %. Le hasard seul en donnerait une trentaine.
- Entraîner plus longtemps n'aide pas : Sharpe 0,33 à 80 000 pas, 0,41 à 30 000 (réglages non tirés au sort, simple indice).

**En portefeuille équipondéré** (269 cibles, 2016-2026) :

| | RL | Acheter-garder | Tendance | Acheter-garder à 60 % |
|---|---|---|---|---|
| Sharpe | 1,01 | 1,04 | 0,99 | 1,04 |
| Perte maximale | −27 % | −31 % | | **−19,5 %** |

- Alpha du RL : −0,3 % par an (t = −0,57). Rien.
- **Aucune persistance** : les cibles où il gagne sur la première moitié ne sont pas celles où il gagne ensuite (corrélation −0,05). Choisir « les
  meilleurs agents » revient à tirer au sort.
- Un seul indice favorable : le classement des actifs entre eux (corrélation 0,0046, t = 2,5). L'écart acheteur moins à plat vaut +3 % par an, mais
  t = 0,9. À confirmer avant tout usage.

Limites : 297 des 593 fichiers de résultats sont absents de ce PC, et les cibles actuelles sont des survivantes, ce qui gonfle les deux Sharpe.

## 3. Pourquoi il n'y arrive pas

- **Peu d'exemples.** Environ 2 500 séances, une décision tous les 5 jours : 500 décisions par actif, pour un réseau de neurones.
- **Le mauvais problème.** L'action ne change pas le marché. Sans cela, le RL n'a d'intérêt que pour les frais et la gestion d'une position. Prévoir
  le sens est un problème de ML classique, que PATRICK traite déjà mieux.
- **Chaque agent repart de zéro.** 597 agents, aucun partage entre actifs.
- **Validation bruitée.** Un an et demi à trois ans pour choisir un point d'arrêt parmi dix.

## 4. Comment l'améliorer

Dans l'ordre. Chaque essai a un critère d'arrêt fixé d'avance, jugé sur 40 cibles tirées au sort et comparé au moteur actuel sur les mêmes plis.

| # | Essai | Pourquoi | Gardé si | Effort |
|---|---|---|---|---|
| 1 | Donner à l'agent la probabilité ML **hors échantillon** et la volatilité prévue | Il apprend à exécuter un signal, pas à le trouver | Bat le même signal tradé par une règle fixe avec seuil de frais, t > 2 | Moyen |
| 2 | Un seul agent pour toute une classe d'actifs, avec variables normalisées | 100 fois plus d'exemples | Excès médian supérieur au moteur actuel, t > 2 | Grand |
| 3 | Récompense comparée à une **exposition constante égale** | Empêche de confondre « moins investi » et « meilleur » | Alpha positif à exposition égale | Petit |
| 4 | Décider la taille entre 25 et 100 % d'une position voulue par le ML | Problème plus facile que le sens | Perte maximale réduite à Sharpe égal, contre la volatilité cible | Moyen |
| 5 | Correction des tests multiples sur la page RL | 156 « au-dessus » se lisent comme des succès | Affichage, pas d'essai | Petit |

L'essai 1 a un piège : la probabilité doit venir de plis que le modèle n'a pas vus, à chaque date. Sinon l'agent apprend sur une fuite.

**À ne pas faire** : allonger l'entraînement, agrandir le réseau, relancer tout l'univers avec d'autres graines, ou essayer SAC et DQN partout.
Rien dans les mesures n'indique que le blocage vienne de là, et chaque relance ajoute des faux positifs.

## 5. L'utiliser dans les fonds simulés

**État.** Les fonds combinés sont codés ([ADR 0030](../adr/0030-fonds-quant-reproductibles-combines.md)), mais aucun n'a été créé : le RL n'a jamais
décidé d'une position. Il y servirait de veto : un achat ML ne passe que si l'agent est acheteur.

**Ce veto n'aide pas dans le passé récent.** Sur 136 782 signaux (243 cibles, avril 2025 à décembre 2026), les signaux avec accord de l'agent ne font
pas mieux que les autres : t = −0,48 à un jour, −0,18 à cinq jours. En ne gardant que les signaux retenus : 0,66 et 1,49. Aucun ne passe 2.

**Usage proposé**, du plus sûr au plus incertain :

1. **Créer les quatre fonds combinés comme expérience.** Ils ne coûtent rien, sont à part des autres (catégorie test) et le fonds
   « Combiné Référence » sert de témoin. À lire comme un écart au témoin, après 60 séances au moins, pas comme un rendement.
2. **Resserrer les candidats avant.** `combo.rl_candidates` accepte aujourd'hui les agents « au-dessus, sans preuve ». Vu l'absence de persistance,
   cela sélectionne surtout du bruit. Avec le seul verdict « bat », il resterait au plus deux agents : autant dire aucun fonds RL pour l'instant.
3. **Passer du veto à la taille** : l'agent réduit une position au lieu de l'annuler. À coder après l'essai 4, s'il réussit.
4. **Pas d'usage** dans les fonds réels PEA et CTO tant qu'aucun essai n'a passé son critère.

**Pour réduire les pertes maximales dès maintenant**, une exposition plafonnée ou une volatilité cible fait le travail sans RL.
