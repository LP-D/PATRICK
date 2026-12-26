# ADR 0057 — CI : un passage par envoi, suite lente en tranches prouvées

Date : 2026-12-26. Statut : proposée. Code : `.github/workflows/tests.yml`, `.github/scripts/slow_slices.py`, `.github/scripts/perimetre.py`.
Tests : `tests/repo/test_ci_scope_and_slices.py`.

## Constat (26/12/2026)

- Chaque envoi sur une branche avec PR lançait la CI deux fois (`push` et `pull_request`), et un envoi dépassé finissait son passage.
- La suite lente (117 résultats, 1 159 s de tests) tournait d'un bloc, 18 à 24 min, et `stable` l'attend.
- Une PR de documents lançait tout. Le cas est rare : aucune des 100 dernières fusions de `main` n'était faite de documents seuls.

## Décision

1. **`push` seulement sur `main`, `pull_request` pour le reste.** Une branche sans PR n'a plus de CI. Une PR en conflit avec sa cible non
   plus : GitHub ne peut pas construire la fusion à tester.
2. **Un nouvel envoi annule le passage dépassé de la même PR.** Sur `main`, le groupe porte le numéro du passage : rien ne l'annule ni ne le
   remplace dans une file d'attente.
3. **La suite lente en trois tranches parallèles**, dans le même environnement figé. Deux tranches nomment leurs fichiers ; la troisième,
   `reste`, prend le dossier entier sauf ces fichiers. Un nouveau test lent est donc lancé sans rien déclarer.
4. **La réunion est prouvée à chaque passage.** Une quatrième tâche dresse l'inventaire de la suite entière dans le même environnement.
   `slow-suite` compare : chaque test de l'inventaire lancé une fois, aucun en trop, aucun échec, aucune tranche absente.
5. **`promote` exige des réussites écrites en toutes lettres** (`fast-suite` et `slow-suite`). Une tâche sautée ou annulée ne compte pas.
6. **CI courte pour une PR de documents seuls** (`docs/`, `idees/`, `README.md`) : `ruff` et les tests qui lisent les documents, choisis par
   `tests_concernes.py`. Les tâches de la suite rapide gardent leurs noms, pour une protection de branche.
7. **Jamais de CI courte sur `main`.** Une fusion de documents lance la suite entière, et `stable` avance ensuite normalement.

Rejeté :
- `paths-ignore` : sur `main`, aucun passage, donc `stable` resterait en arrière ; sur une PR, une vérification exigée resterait en attente.
- CI courte sur `main` quand seuls des documents changent : si le commit précédent est rouge, `stable` avancerait sur du code non validé.
- `pytest-xdist` pour la suite lente : le golden et les entraînements parallèles se disputeraient les cœurs.

## Rééquilibrer

Chaque tranche affiche ses 15 tests les plus longs. Déplacer un fichier d'une liste à l'autre dans `slow_slices.py` suffit.
