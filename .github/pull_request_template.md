## Ce qui change

<!-- En français simple : ce que l'utilisateur voit ou gagne, en deux ou trois phrases. -->

## Mesure

<!-- Avant et après, avec les conditions (jeu de données, machine occupée ou non). Un gain nul ou négatif se dit aussi. « Sans objet » est une réponse. -->

| | Avant | Après |
|---|---|---|
| | | |

## Risque

<!-- Ce qui pourrait casser, pour qui, et comment on s'en apercevrait. À cocher si c'est le cas : -->

- [ ] Migration de la base
- [ ] Fichier de l'empreinte du cache des variables (`features/pool_cache._FEATURE_SOURCES`)
- [ ] Résultat, signal ou ordre d'un fonds modifié
- [ ] Nouveau réglage ou nouvelle valeur par défaut

## Retour en arrière

<!-- Comment annuler : `git revert` suffit-il ? Que faire des données déjà écrites ? -->

## Vérifié

- [ ] Un test qui échouait avant le changement
- [ ] Suite rapide et `ruff check .`
- [ ] Page relue en français, en anglais et à 320 px (si l'interface change)
- [ ] Aucune donnée personnelle, clé ni montant réel dans le code, les tests ou les captures

## Reste à faire

<!-- Ce qui n'est pas fait ou pas vérifié. « Rien » si c'est le cas. -->
