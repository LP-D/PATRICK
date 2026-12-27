# Produit

## Pour qui

Léon, seul utilisateur aujourd'hui : recherche personnelle en machine learning sur séries financières. L'outil est local, sans compte ni
authentification. Un écran doit pourtant rester compréhensible par quelqu'un qui ne l'a pas construit.

## Ce que l'outil cherche à faire

Un run entraîne et juge des modèles pour **une** cible, à un ou plusieurs horizons. Il ne cherche pas « un modèle qui marche » mais un verdict :
ce signal survit-il à la correction des tests multiples, et rapporte-t-il encore après les frais ? L'univers compte 549 cibles réparties en 25
groupes (`config/universe_extension.py::all_target_groups`).

Le meilleur modèle d'une cible et d'un horizon est son **champion**. Un nouveau modèle ne prend sa place qu'en gagnant un duel. Les champions
prédisent chaque jour, après la clôture de leur marché ; ces prédictions sont écrites avant l'issue, puis jugées. Les fonds simulés combinent ces
signaux en positions, avec leurs frais et leurs limites de risque.

## Les pages

Le menu vient de `webapp/nav_registry.py`.

| Espace | Pages |
|---|---|
| Pilotage | Synthèse `/`, Côte à côte `/split` |
| Pilotage, suivi des modèles | Historique `/runs`, Registre de modèles `/modeles`, Garde-fous `/garde-fous`, Santé statistique `/sante-statistique` |
| Pilotage, signaux | Prédictions `/predictions`, Dérive `/derive`, Journal `/journal` et Mes décisions `/decisions`, Résultat réel `/reel` |
| Pilotage, recherche | Séries et modèles `/analysis`, Variables `/variables`, Exploration `/exploration`, Économétrie `/econometrie`, News `/news`, Carnet `/carnet`, Résultats d'entreprises `/resultats` |
| Pilotage, données | Données `/donnees` (et `/data-quality`), Audit de fuite `/audit-fuite` |
| Modèles | Machine learning `/ml`, Deep learning `/dl`, Reinforcement learning `/rl`, Hypothèses `/hypotheses` |
| Classes d'actifs | Univers `/universe`, fiche d'un actif `/targets/{ticker}`, Portefeuille `/portfolio`, et une page par marché : `/equity`, `/fondamentaux`, `/indices`, `/crypto`, `/fx`, `/rates`, `/commodities`, `/etfs`, `/volatilite`, `/macro` |
| Simulation | Ticket d'ordres `/simulate`, Fonds `/fonds`, Placements `/placements`, Stratégies `/strategies` |
| Patrimoine | Comptes `/patrimoine`, Mouvements `/mouvements`, Risque `/risque` |
| Connaissances | Parcours `/connaissances`, Cours `/connaissances/cours`, Dictionnaire `/connaissances/dictionnaire` |
| Utilitaires | Vocabulaire `/vocabulary`, Réglages `/reglages`, Santé `/sante`, Diagnostics `/diagnostics` |

## Règles de conception

- **Aucun conseil.** Une page expose des éléments ; elle ne dit jamais d'acheter, de vendre ou de garder.
- **Aucun chiffre sans sa fiabilité** : effectif, intervalle, référence ou date.
- **Rien n'empêche de lancer.** Une cible déconseillée est signalée ; aucune ne doit devenir inaccessible.
- **Les contrôles ne se contournent pas en silence.** Un contrôle désactivé, ou impossible à calculer (le CPCV n'a ni holdout, ni Optuna, ni
  Diebold-Mariano), est affiché comme tel. Le nombre de configurations essayées n'est jamais caché.
- **Une simulation relit des prédictions enregistrées**, elle ne ré-exécute pas un modèle.
- **Deux rythmes** : un petit run suivi en direct, un gros lot laissé la nuit. Retrouver l'état au retour compte autant que le suivi à la minute.
  Un run lancé pendant un autre attend dans la file.
- **Le vocabulaire du domaine reste tel quel** (walk-forward, embargo, SHAP, PBO), expliqué dans le Vocabulaire et le Dictionnaire.
- **Français par défaut, anglais complet.** Aucun libellé sans ses deux langues.
- **Les réglages par défaut sont des mesures** : SHAP plutôt que RFE ou LASSO, embargo activé, empilement désactivé. La calibration est
  désactivée dans le schéma, mais le formulaire la coche, en température.

Le nom « PATRICK » ne change pas. L'identité visuelle est décrite dans [design/MASTER.md](design/MASTER.md).

## Sources

Yahoo Finance, sans clé, et FRED. Avec `FRED_API_KEY`, les séries macro sont prises à leur première publication (ALFRED) ; sans clé, un avis
l'indique.
