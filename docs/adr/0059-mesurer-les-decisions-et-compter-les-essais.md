# ADR 0059 — Mesurer les décisions, compter les essais et dater les données avant d'ajouter des signaux

Date : 2026-12-27. Statut : proposée (PR à fusionner par Léon).

## Constat

- Aucun avantage directionnel n'est prouvé (ADR 0055, 0056, 0058). Un indicateur de plus n'y changerait rien ; ce qui manquait, c'est de quoi juger.
- Le laboratoire de stratégies comptait les essais d'une étude, pas ceux des études précédentes sur les mêmes actifs.
- Les comptes d'entreprises venaient de Yahoo, à leur valeur d'aujourd'hui : impossible de les rejouer dans le passé sans fuite.
- L'ADR 0057 écarte le sourire de volatilité faute de source de chaînes d'options. Le CBOE publie la sienne, avec 15 minutes de retard et sans clé.

## Décision

1. **Décisions humaines** (`tracking/decisions.py`, migration 0077, `/decisions`) : figées à leur date dans une chaîne d'empreintes, comme les
   prédictions, avec le signal du modèle au même instant. Les fonds se comparent aussi à des titres tirés au hasard dans leur univers.
2. **Essais** (`strategylab/trials.py`) : le Sharpe corrigé compte les études antérieures qui partagent au moins la moitié des instruments. Un verdict
   « robuste » peut devenir « fragile ». Le compte est propre à chaque PC.
3. **Options** (`data/option_chains.py`, `/volatilite`) : une archive par séance pour 15 titres, prise la nuit, parce que cet historique ne se rachète pas.
   Futures VIX, sourire et sensibilités décrivent un prix ; aucun n'entre dans l'entraînement ni dans un ordre.
4. **Comptes datés** (`data/sources/sec_source.py`, `/fondamentaux`) : chaque chiffre porte sa date de dépôt, et une correction ne remplace pas la valeur
   connue avant elle. Le filtre rejoué ne contient que les sociétés qui existent encore : ses résultats passés sont trop beaux.
5. **Serveur MCP** (`mcp_server.py`, `patrick mcp`) : lecture seule, liste fermée d'outils. Patrimoine, fonds, risque et décisions n'en sortent pas, sans
   réglage pour les ajouter.
6. **Études à la demande** (`exploration/on_demand.py`) : p-value multipliée par le nombre de tests que la sélection permet. Un lien le jour même
   n'est pas présenté comme une avance.
7. **Notification téléphone** : éteinte par défaut, par ntfy.sh. Le message invite à ouvrir l'application et ne dit rien d'autre.

## Rejeté

- Opérations des dirigeants (formulaire 4) : `www.sec.gov` refuse les programmes qui ne déclarent pas de contact. À décider par Léon.
- Une option pour ouvrir le patrimoine à l'assistant : ce qu'il lit part chez son fournisseur.
- Diffuser des signaux à des tiers : rien de prouvé à diffuser, et une activité réglementée.
- Présenter les habitudes d'investissement comme des erreurs avant dix ventes closes : l'effectif ne le permet pas.

## Conséquences

- Aucun modèle, aucune variable, aucun signal et aucun ordre de fonds ne change ; l'empreinte du cache de variables est la même.
- L'archive d'options ne vaut qu'après plusieurs mois de nuits. Rien ne s'appuie encore sur elle.
