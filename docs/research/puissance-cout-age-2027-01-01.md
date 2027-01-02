# Ce que l'AUC ancrée sait voir, ce que coûte un champion, ce que l'âge change

Trois mesures du 01/01/2027 (idées VF16, VF21 et VF22). Aucune ne change un seuil, un duel ou un champion.

## Résultat

1. **L'AUC ancrée voit moins bien un vrai signal que l'AUC brute**, surtout à 1 séance. En échange, elle ne se laisse pas tromper par une
   règle de retour à la moyenne.
2. **Au-delà d'un jour, un seul contrôle final ne suffit à aucune des deux.** Un modèle dont l'AUC vraie est de 0,55 passe le seuil à 5 %
   dans 7 à 21 % des cas à 5, 20 et 30 séances.
3. **Un champion remplacé coûte 36 minutes de calcul** (intervalle à 95 % : 33 à 40).
4. **Aucune usure démontrée avec l'âge** : −1,8 point pour les modèles de plus de 10 séances, intervalle de −5,5 à +1,8 points.

## 1. Puissance de l'AUC ancrée (VF16)

L'AUC mesure si un modèle classe les jours de hausse au-dessus des jours de baisse : 0,5 = hasard. La version ancrée classe chaque
prédiction parmi les 120 précédentes seulement ; voir [AUC sans signal](auc-sans-signal-2026-12-27.md).

Script : `patrick/scripts/mesure_puissance_auc_ancree.py` (une demi-minute, données simulées). Un signal persistant pousse les rendements et le
modèle imaginé le connaît parfaitement. 1 500 mondes par case, donc une précision d'environ 2,5 points. Chaque mesure a son propre seuil à
5 %, tiré de mondes où le signal n'a aucun effet.

Part des vrais signaux reconnus, brute / ancrée, pour un signal dont la demi-vie est de 60 séances :

| Horizon | AUC vraie 0,52 | 0,55 | 0,60 |
|---|---|---|---|
| 1 | 13 % / 9 % | 37 % / 20 % | 73 % / 46 % |
| 5 | 6 % / 5 % | 12 % / 7 % | 32 % / 19 % |
| 20 | 8 % / 6 % | 10 % / 8 % | 20 % / 14 % |
| 30 | 5 % / 7 % | 10 % / 9 % | 19 % / 16 % |

- **Signal bref** (demi-vie de 5 séances) : l'écart se réduit. À 1 séance et 0,60 : 92 % / 84 %. À 5 séances : 52 % / 50 %.
- **Signal lent** (250 séances) : les deux voient peu. À 1 séance et 0,60 : 43 % / 29 %.
- **Fausses alertes d'une règle de retour à la moyenne, sans signal** : 11 à 15 % pour l'AUC brute, 2 à 5 % pour l'ancrée, au lieu de 5 %.
- **Plus de données aide les deux.** À 5 séances, AUC vraie de 0,60 : 36 % / 22 % sur 15 mois, 70 % / 37 % sur 3 ans, 91 % / 59 % sur 6 ans.

Lecture : une AUC ancrée proche de 0,5 ne prouve pas l'absence de signal. Le signal simulé est plus simple qu'un marché réel, et le modèle y
est parfait : en vrai, la puissance est sans doute plus faible.

## 2. Minutes de calcul par champion remplacé (VF21)

Commande : `python -m patrick.cli audit promotion-cost`. Lancements du 15/11 au 31/12/2026 sur ce PC : 450 lancements, 2 159 duels,
723 champions remplacés. La durée d'un lancement, veille et pauses déduites, est partagée entre ses horizons ; les premières promotions ne
comptent pas.

| Modèles essayés ensemble | Lancements | Duels gagnés | Minutes par champion remplacé (95 %) |
|---|---|---|---|
| GRU + MLP | 43 | 105 sur 254 | 24 (21 à 29) |
| LightGBM + XGBoost | 272 | 478 sur 1 418 | 27 (24 à 29) |
| CatBoost + RandomForest + XGBoost | 17 | 26 sur 59 | 38 (28 à 59) |
| CatBoost + LightGBM + RandomForest + XGBoost | 82 | 53 sur 181 | 77 (60 à 101) |
| GRU + LSTM | 19 | 30 sur 181 | 147 (108 à 216) |

Par famille : 32 minutes (30 à 36) pour les arbres, 49 (39 à 63) pour les réseaux.

- **Un modèle battu est effacé** : on ne sait pas lequel des modèles d'un lancement a perdu, d'où le regroupement par lancement.
- **Les groupes n'ont pas visé les mêmes actifs ni les mêmes champions.** L'écart entre deux lignes n'est pas l'effet du seul modèle.
- **Remplacer n'est pas améliorer** : gagner un duel sur un contrôle final ne prouve pas une meilleure réussite en réel.

## 3. Réussite réelle selon l'âge du modèle (VF22)

Commande : `python -m patrick.cli audit live-age`. 55 584 signaux réels jugés des champions en place, barres de rattrapage exclues. L'âge se
compte en séances depuis le dernier jour appris, une fois l'horizon déduit.

| Âge (séances) | Signaux | Réussite (95 %) | Part de hausses |
|---|---|---|---|
| 0 à 5 | 9 349 | 49,9 % (44 à 56) | 50 % |
| 6 à 10 | 9 353 | 50,5 % (44 à 57) | 58 % |
| 11 à 20 | 15 400 | 51,1 % (48 à 54) | 47 % |
| 21 à 40 | 18 136 | 52,3 % (48 à 56) | 53 % |
| 41 et plus | 3 346 | 49,7 % (36 à 63) | 63 % |

Ces lignes ne se comparent pas entre elles : chaque tranche a été jugée dans d'autres semaines, comme le montre la part de hausses. À semaine
égale, sur 9 semaines, les modèles de plus de 10 séances font 1,8 point de moins, intervalle de −5,5 à +1,8 points. Rien ne justifie donc
aujourd'hui de ré-entraîner selon l'âge seul, et rien ne l'exclut non plus.

- Les intervalles se lisent entre semaines ([ADR 0053](../adr/0053-une-seule-source-et-des-incertitudes-honnetes.md)), car les actifs montent et baissent ensemble.
- Seuls les champions encore en place sont lus : un modèle remplacé a disparu avec ses signaux.
