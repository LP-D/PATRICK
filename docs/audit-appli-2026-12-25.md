# Audit de l'application : manques, simplifications, granularité

Date : 25/12/2026. Complète les [300 idées du 23/12](../idees/patrick-300-idees-2026-12-23.md) sans les répéter. **[M]** = mesuré aujourd'hui.

## Ce qu'il faut simplifier

1. **Trop de fonds qui font la même chose [M].** La base compte 56 fonds, dont 43 « réels ». Pour 16 d'entre eux, tous les titres achetés ou vendus le
   sont aussi, dans le même sens, par un autre fonds (exemple : CTO et PEA Actions France, 28 sur 28). Une partie est voulue : le PEA et le CTO
   n'ont pas la même fiscalité, et la plupart de ces fonds ont encore moins de 15 ordres : à remesurer dans deux mois. Proposition : garder un fonds par question posée (preuve, horizon, enveloppe) et afficher les autres comme
   des **filtres** d'un même fonds, sans rien supprimer.
2. **Pages de lancement trop chargées [M].** 165 champs sur Machine learning, 187 sur Deep learning, 59 sur RL. Proposition : trois niveaux.
   *Rapide* (cible, horizon, lancer), *Réglé* (profil, univers, durée), *Expert* (tout). Le niveau choisi est retenu.
3. **Quatre endroits pour dire si un modèle est fiable** : fiche de la cible, page du run, garde-fous, santé statistique. Proposition : un même
   bandeau de verdict partout (fiable, à surveiller, non prouvé), avec le détail à un clic.
4. **Vocabulaire** : fait. Sa page et son script peuvent être supprimés.

## Quelle granularité

| Sujet | Aujourd'hui | Proposition |
|---|---|---|
| Signaux | Un par cible et par horizon | **Plus gros** : une ligne par cible avec l'accord entre horizons, dépliable |
| Fonds | 56 fonds au même rang | **Plus gros** : quatre familles, puis le détail |
| Fiabilité | Verdict par modèle | **Plus gros** : par classe d'actifs et horizon, où l'échantillon suffit pour conclure |
| Bonne direction en réel | Moyenne globale | **Plus fin** : par ancienneté du modèle, pour voir quand il faut réentraîner |
| Frais des fonds | Total par fonds | **Plus fin** : par ordre et par titre, pour voir ce qui mange le gain |
| Coût de calcul | Durée par run | **Plus fin** : minutes par champion remplacé, pour arrêter les familles stériles |

## Ce qui manque

1. **« Qu'est-ce qui a changé depuis ma dernière visite ? »** : signaux inversés, champions remplacés, ordres passés, sur un seul écran.
2. **Témoin au hasard pour chaque fonds** : mêmes titres, même rotation, sens tiré au sort. Sans lui, un gain ne se distingue pas du marché.
3. **Arrêt automatique d'une famille sans résultat** : après N runs sans champion fiable, le conseiller cesse de la proposer et le dit.
4. **Budget de tests visible au lancement** : combien d'essais cette cible a déjà consommés, et l'écart qu'il faudrait pour conclure.
5. **Journal de décisions** : ce que l'utilisateur pensait en suivant ou en ignorant un signal, relu trois mois après.
6. **Usage réel des pages** : un compteur local de visites, pour décider quoi retirer sur des faits.

## Ordre conseillé

1. Témoin au hasard, puis familles de fonds : ils changent la lecture de tous les fonds.
2. Trois niveaux de réglage au lancement.
3. Écran « depuis ma dernière visite ».

RL : voir le [rapport dédié](modelisation/rapport-rl-2026-12-25.md). Vitesse, onglets et graphiques : voir
l'[ADR 0052](adr/0052-ouverture-immediate-onglets-et-zoom.md).
