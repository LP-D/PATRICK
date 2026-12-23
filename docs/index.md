# Documentation — index

Ce dossier centralise la documentation du projet PATRICK. Les documents à jour d'abord, l'historique en dernier.

## Pour démarrer

- [README.md](../README.md) — vue d'ensemble, application de bureau, installation sur un PC.
- [patrick/README.md](../patrick/README.md) — installation du package et référence de la ligne de commande.
- [app/LISEZMOI.txt](../app/LISEZMOI.txt) — mode d'emploi de l'application de bureau (icône, réglages, mises à jour).

## Référence (état à jour)

- [ARCHITECTURE.md](ARCHITECTURE.md) — état structurel du pipeline et du produit (à lire en priorité).
- [METHODOLOGY.md](METHODOLOGY.md) — méthodologie de recherche (anti-fuite, anti-surapprentissage).
- [patrick/PRODUCT.md](../patrick/PRODUCT.md) — notes produit.
- [design-system/patrick/MASTER.md](../design-system/patrick/MASTER.md) — système de design de l'interface (« Cockpit Pro »).
- [docs/adr/](adr/README.md) — décisions d'architecture et de méthode (pourquoi, pas seulement quoi).
- [KNOWN_ISSUES.md](../KNOWN_ISSUES.md) — limitations, code mort traité, plomberie volontaire.
- [CONTRIBUTING.md](../CONTRIBUTING.md) et [ways-of-working.md](ways-of-working.md) — contribuer, méthode de travail.
- [NEXT_STEPS.md](NEXT_STEPS.md) — suite de l'optimisation des runs (sprints de performance).
- [suivi-vitesse-2026-12-22.md](suivi-vitesse-2026-12-22.md) — suivi des optimisations de vitesse : ce qui est fait, mesuré, écarté, à faire.
- [suivi-propositions-2026-11-24.md](suivi-propositions-2026-11-24.md) — suivi des 120 propositions du 24/11 (fonctionnalités, améliorations, corrections, affichage), lot par lot.

## Exploitation (`docs/ops/`)

- [application-bureau.md](ops/application-bureau.md) — lanceur, assistant du dossier partagé, page Réglages, installateur.
- [partage-entre-pc.md](ops/partage-entre-pc.md) — partage de la base entre deux PC (fusion par union, PC de référence du patrimoine).
- [racine-de-donnees-sur-un-autre-disque.md](ops/racine-de-donnees-sur-un-autre-disque.md) — données sur un autre disque (`patrick data`), correctif du partage des modèles : mémo pour les autres PC.
- [politique-derive.md](ops/politique-derive.md) — alerte de dérive.
- [veille-windows-runs-de-reference.md](ops/veille-windows-runs-de-reference.md) — empêcher la veille pendant un run.
- [taches-planifiees-agents.md](ops/taches-planifiees-agents.md) — tâche planifiée créée par un agent.
- [feuille-de-route-etat.md](ops/feuille-de-route-etat.md) — feuille de route du 2026-10-20 : pages livrées, déjà présent, reporté, limites.
- [collecte-news.md](ops/collecte-news.md) — collecte des nouvelles (commandes, réglages, flux par défaut, tâche planifiée).
- [evenements-resultats.md](ops/evenements-resultats.md) — page `/resultats` : newsletter collée, confirmation, vue semaine, bibliothèque d'études, instantanés quotidiens, commande `patrick earnings`.

## Modélisation et recherche

- [cours/evenements-de-resultats.md](cours/evenements-de-resultats.md) — **cours** sur les événements de résultats : la méthode et les maths derrière chaque carte de `/resultats` (event study, tests, FDR, modèles, stratégies), avec exemples chiffrés et exercices corrigés.
- `docs/modelisation/` — cadrage du deep learning, horizons longs, chantiers lointains, [tri de la feuille de route du 2026-10-18](modelisation/triage-feuille-de-route-2026-10-18.md) (ce qui est fait, obsolète, livré, bloqué).
- `docs/research/` — études d'événements, campagnes alpha, fuite de données trouvée et corrigée.
- `docs/audits/` — audit de vitesse, vérifications de tickers.
- `docs/superpowers/specs/` — spécifications des chantiers (pages ML / DL / RL / Exploration, fonds, lots prêts à lancer…).

## Historique (conservé, plus à jour)

- [historique/audits-2026-09.md](historique/audits-2026-09.md) — trois audits de septembre 2026 (dépôt, environnement, réconciliation).
- [historique/design-desk-amber.md](historique/design-desk-amber.md) — ancien système visuel « Desk Amber », remplacé par « Cockpit Pro ».
- [historique/rapports-de-chantier.md](historique/rapports-de-chantier.md) — rapports intermédiaires de chantiers terminés.
- `notebooks/` — recherche d'origine sur le VIX, réunie dans un notebook maître (voir [notebooks/README.md](../notebooks/README.md)).
