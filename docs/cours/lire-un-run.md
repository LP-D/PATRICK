# Cours : lire la page d'un run

> Version du 23 décembre 2026. L'exemple suivi est le run `demo_AAPL_5` de la base de démonstration. **Ses chiffres sont synthétiques** : un générateur les a tirés au hasard, aucun modèle n'a été entraîné et le cours d'Apple n'y est pour rien. Il sert à apprendre à lire la page, pas à juger un actif.
>
> Rien ici n'est un conseil d'achat, de vente ou de conservation.

## 1. Ouvrir le run de démonstration

Un **run** est un entraînement complet : une cible (Apple), un horizon (5 séances), des modèles essayés, un modèle retenu, et la mesure de ses erreurs. Pour suivre le cours avec la page sous les yeux, lancer cette commande dans le dossier `patrick` :

```
python -m patrick.cli demo --port 8765
```

Elle crée une petite base à part, dans un dossier temporaire, sans toucher aux vraies données. Ouvrir ensuite `http://127.0.0.1:8765/runs/demo_AAPL_5/detail` (onglet **Détail**), puis l'onglet **Analyse**. `Ctrl+C` dans la fenêtre de commande arrête la démonstration.

Des sections y sont vides (« Pas assez de prédictions », « Snapshot introuvable ») : la base de démonstration ne contient ni cours ni modèle. Sur un vrai run, une section vide est une information : le contrôle n'a pas été fait.

## 2. Commencer par l'échantillon, pas par le score

Le même modèle a trois notes, selon les jours sur lesquels on le juge.

| Échantillon | Ce que c'est | Confiance à lui accorder |
|---|---|---|
| **Test** | Des périodes successives, toutes postérieures à l'entraînement (validation *walk-forward*) | Moyenne : on a choisi le meilleur essai sur ces jours-là |
| **Holdout** | La fin de l'historique, mise de côté et lue une seule fois | Meilleure : elle n'a pas servi à choisir |
| **Live** | Les prédictions faites depuis, jugées quand l'échéance est passée | La seule faite dans les conditions réelles, mais souvent courte |

Choisir le meilleur de 20 essais flatte sa note, comme retenir le meilleur de 20 lancers de dés. C'est pourquoi le test, qui a servi à choisir, est presque toujours plus beau que la suite.

## 3. Les chiffres de tête

| Mesure | Valeur du hasard | Test | Holdout | Live |
|---|---|---|---|---|
| AUC de direction | 0,500 | 0,555 | 0,542 | 0,461 |
| Brier | 0,250 | 0,245 | 0,243 | 0,271 |

- **AUC de direction** : on prend au hasard un jour de hausse et un jour de baisse ; c'est la probabilité que le modèle ait donné la plus forte probabilité de hausse au premier. 0,5 : il classe au hasard. En direction de marché, 0,55 est déjà beaucoup ; 0,70 doit d'abord faire chercher une fuite d'information.
- **Brier** : l'erreur moyenne, au carré, entre la probabilité annoncée et ce qui est arrivé. Plus bas est mieux. Répondre « 50 % » tous les jours donne 0,250 : au-dessus, le modèle fait pire que de ne rien savoir.

Lecture de ce run : un petit avantage en test, confirmé au holdout, puis plus rien en live. La question du reste du cours est de savoir ce que ce « plus rien » prouve.

## 4. Pli par pli : un score moyen peut cacher un seul bon moment

Le test est découpé en cinq **plis** (*folds*), cinq périodes qui se suivent. AUC de direction de chacun :

| Pli | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| AUC | 0,534 | 0,544 | 0,546 | 0,573 | 0,580 |

Les cinq dépassent 0,5 : c'est mieux qu'une moyenne tirée par un seul pli. Pour un modèle sans aucun talent, cinq plis sur cinq du bon côté arrivent une fois sur 32 (`0,5⁵` = 3,1 %).

Mais la base de démonstration contient 30 runs de ce type. Parmi 30 modèles sans talent, on attend environ un run de ce genre (`30 / 32` = 0,94). Regarder **combien de runs ont été essayés** avant de s'étonner du meilleur est la règle la plus utile de la page. C'est le rôle des lignes « Essais cumulés », « Correction FDR » et « Sharpe déflaté ».

## 5. Comparer à la bonne référence

En live, 40 prédictions sont jugées et 19 sont justes : 47,5 %. Est-ce mauvais ? La référence n'est pas 50 %. Sur ces 40 échéances, le cours a monté 25 fois, soit 62,5 %. Dire « hausse » tous les jours, sans modèle, aurait donné 62,5 %.

- Un modèle à 60 % de bonnes directions, un mois où tout monte, n'a rien montré.
- La page affiche la « part de hausses réelles » à côté de l'exactitude : lire les deux ensemble.
- L'**exactitude équilibrée** fait la moyenne des réussites sur les hausses et sur les baisses. Sa valeur au hasard est toujours 50 %. Ici, elle vaut 44,7 %.

## 6. Combien de prédictions, vraiment ?

Avec 40 prédictions indépendantes, le hasard seul fait varier l'exactitude de ±7,9 points (un écart-type : `√(0,5 × 0,5 / 40)`). Deux écarts-types de part et d'autre de 50 % : de 34 % à 66 %. Nos 47,5 % sont en plein milieu.

Et ces 40 prédictions ne sont pas indépendantes. À l'horizon de 5 séances, celle de lundi et celle de mardi partagent quatre séances sur cinq : elles gagnent ou perdent presque ensemble. Il n'y a qu'environ `40 / 5` = 8 fenêtres distinctes, et l'écart-type passe à près de 18 points.

Conclusion honnête : le live de ce run ne confirme pas le test, et ne le contredit pas non plus. Il est **trop court pour trancher**. C'est la réponse la plus fréquente, et la page l'écrit (« Pas assez de prédictions ») au lieu de remplir la case.

## 7. Le niveau de preuve

En haut du détail, quatre contrôles. Un contrôle absent n'est pas un contrôle réussi.

| Contrôle | Question posée | Sur ce run |
|---|---|---|
| **DM** (Diebold-Mariano) | Le modèle bat-il une référence simple au holdout, plus que par chance ? | absent |
| **PBO** | Quelle probabilité que le meilleur essai du test soit médiocre ailleurs ? | non calculable |
| **Sharpe déflaté** | Que reste-t-il de la performance une fois le nombre d'essais compté ? | non calculable |
| **MCS** | Quels modèles sont statistiquement indiscernables du meilleur ? | non calculable |

Aucun n'est disponible : ce run n'a **pas de preuve**, quel que soit son AUC.

## 8. Ce que la page ne dit pas

- **Un bon classement n'est pas un gain.** L'AUC ignore l'ampleur des mouvements, les frais et l'écart entre prix d'achat et de vente. Un avantage de 1 point de pourcentage sur la direction disparaît vite avec les coûts.
- **Un avertissement en tête de page passe avant les chiffres.** Ici, la page prévient que le run date d'avant le garde anti-fuite : son score est à lire avec prudence, même s'il est bon.
- **« Suspect » se lit au sens strict.** Un AUC très élevé vient plus souvent d'une donnée du futur glissée dans les variables que d'une découverte.

## 9. La lecture en six questions

1. Un avertissement est-il affiché en tête ?
2. Quel échantillon suis-je en train de lire : test, holdout ou live ?
3. Quelle est la valeur du hasard pour cette mesure, et celle de la réponse constante ?
4. Combien de prédictions **indépendantes** ?
5. Les plis disent-ils tous la même chose ?
6. Combien d'essais avant celui-ci, et quels contrôles manquent ?

## 10. Exercices corrigés

Les réponses se trouvent avec les chiffres de ce cours. Chercher d'abord, ouvrir le corrigé ensuite.

**Exercice 1. La bonne référence.** Un modèle affiche 58 % de bonnes directions sur une période où le cours a monté 60 % du temps. Que vaut-il ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* Il fait 2 points de moins que la réponse constante « hausse ». L'exactitude seule ne montre aucun talent ; regarder l'AUC et l'exactitude équilibrée, qui ne dépendent pas de la part de hausses.

</details>

**Exercice 2. Le Brier de la réponse prudente.** Un modèle annonce toujours 50 %. Quel est son Brier ? Et s'il annonce toujours 62,5 % sur les 40 échéances live de ce run ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* Dans le premier cas, l'erreur vaut 0,5 chaque jour : `0,5²` = 0,250. Dans le second, `0,625 × 0,375² + 0,375 × 0,625²` = 0,234. La constante bien choisie bat le modèle (0,271), mais elle a été choisie après coup : personne ne connaissait la part de hausses d'avance.

</details>

**Exercice 3. Le hasard et la taille.** Sur 400 prédictions indépendantes, 54 % sont justes, avec autant de hausses que de baisses. Est-ce au-delà du hasard ? Et sur 40 ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* Sur 400, un écart-type vaut `√(0,25 / 400)` = 2,5 points : l'écart de 4 points fait 1,6 écart-type, encore compatible avec le hasard. Sur 40, un écart-type vaut 7,9 points : 4 points ne disent rien du tout.

</details>

**Exercice 4. Les plis.** Un run affiche une AUC moyenne de 0,54, avec les plis 0,49 ; 0,50 ; 0,50 ; 0,51 ; 0,70. Qu'en penser ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* La moyenne est bien 0,54, mais quatre plis sur cinq sont au niveau du hasard et tout vient du dernier. Avant de croire à un progrès récent, chercher ce qui a changé dans ce pli : une série ajoutée, une donnée du futur, un régime de marché particulier.

</details>

**Exercice 5. Vingt essais.** On essaie 20 modèles sans aucun talent, chacun testé au seuil de 5 %. Quelle est la probabilité qu'au moins un paraisse significatif ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* `1 − 0,95²⁰` = 64 %. Annoncer « un modèle significatif » sans dire qu'il y en a eu 20 n'est pas une information. (Des essais qui se ressemblent font un peu baisser ce chiffre, sans changer la conclusion.)

</details>

**Exercice 6. Les fenêtres qui se chevauchent.** Un run à l'horizon de 20 séances a 60 prédictions live jugées. Combien de fenêtres distinctes, environ ? Que peut-on conclure d'une exactitude de 70 % ?

<details>
<summary>Voir le corrigé</summary>

*Corrigé.* `60 / 20` = 3 fenêtres distinctes. Avoir raison deux ou trois fois sur trois arrive une fois sur deux au hasard : on ne peut rien conclure.

</details>
