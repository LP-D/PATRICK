# Documentation

Tous les documents du projet partent d'ici.

## Référence, à jour

| Document | Contenu |
|---|---|
| [README](../README.md) | présentation, installation |
| [PRODUCT.md](PRODUCT.md) | à quoi sert l'outil, ses pages, ses règles |
| [ARCHITECTURE.md](ARCHITECTURE.md) | organisation du code, flux, base, conventions |
| [METHODOLOGY.md](METHODOLOGY.md) | validation, garde-fous contre les fuites et le surapprentissage |
| [COMMANDES.md](COMMANDES.md) | la commande `patrick` |
| [KNOWN_ISSUES.md](KNOWN_ISSUES.md) | limites connues et points ouverts |
| [CONTRIBUTING.md](CONTRIBUTING.md) | méthode de travail, tests, garde-fous git |
| [adr/](adr/README.md) | décisions : pourquoi, pas seulement quoi |
| [design/MASTER.md](design/MASTER.md) | système visuel (v5 « Tuiles »), et l'[audit](design/audit-v5-2026-12-12.md) qui l'a précédé |
| [design/suivi-et-vitesse-ressentie.md](design/suivi-et-vitesse-ressentie.md) | suivi des calculs, code chargé à la demande, vitesse ressentie (décision du 2026-12-26) |
| [design/pages-epurees.md](design/pages-epurees.md) | pages épurées : filtres repliés, P(hausse), détail et actions à la demande (décision du 2026-12-26) |

## Exploitation

| Document | Contenu |
|---|---|
| [app/LISEZMOI.txt](../app/LISEZMOI.txt) | mode d'emploi de l'application |
| [application-bureau.md](ops/application-bureau.md) | lanceur, mise à jour, réglages, installation d'un PC |
| [partage-entre-pc.md](ops/partage-entre-pc.md) | échange entre PC, règles de fusion, dépannage |
| [passage-de-nuit.md](ops/passage-de-nuit.md) | la tâche de nuit, étape par étape |
| [`ops/serveur-mcp.md`](ops/serveur-mcp.md) | interroger PATRICK depuis un assistant, en lecture seule |
| [racine-de-donnees-sur-un-autre-disque.md](ops/racine-de-donnees-sur-un-autre-disque.md) | mettre les données sur un autre disque |
| [veille-windows-runs-de-reference.md](ops/veille-windows-runs-de-reference.md) | empêcher la veille pendant un run |
| [integration-continue.md](ops/integration-continue.md) | la CI : quand elle part, tranches de la suite lente, ce qui fait avancer `stable` |
| [politique-derive.md](ops/politique-derive.md) | quand un modèle est dit en dérive |
| [collecte-news.md](ops/collecte-news.md) | collecte des nouvelles |
| [evenements-resultats.md](ops/evenements-resultats.md) | page `/resultats` et commande `patrick earnings` |

## Travaux en cours

- [Suivi de la vitesse](suivi-vitesse-2026-12-22.md) : ce qui est fait, mesuré, écarté, à faire.
- [audit-appli-2026-12-25](audit-appli-2026-12-25.md) : Audit de l'application : manques, simplifications, granularité
- [100 idées du 01/01/2027](../idees/patrick-100-idees-2027-01-01.md) : quatre lots en cours, une PR par lot.
- [300 idées du 23/12](../idees/patrick-300-idees-2026-12-23.md) : la liste et ses lots. Reste dans `idees/` tant que des sessions la lisent.

## Cours

- [Événements de résultats](cours/evenements-de-resultats.md)
- [Économétrie d'une série](cours/econometrie/cours-econometrie.md)
- [Lire la page d'un run](cours/lire-un-run.md)

Ils s'affichent aussi dans l'application (`/connaissances/cours`).

## Études et mesures datées

Chaque document vaut à sa date.

| Sujet | Documents |
|---|---|
| Modélisation | [deep learning](modelisation/cadrage-dl.md), [horizons longs](modelisation/horizons-longs.md), [RL](modelisation/analyse-rl-2026-11-16.md), [cible de volatilité](modelisation/cible-volatilite-faisabilite-2026-11-02.md), [bandit et carry](modelisation/mesures-bandit-carry-2026-11-02.md), [chantiers lointains](modelisation/chantiers-lointains.md) |
| [rapport-rl-2026-12-25](modelisation/rapport-rl-2026-12-25.md) | Le RL : fonctionnement, résultats sur 597 runs, améliorations, usage dans les fonds |
| Recherche | [études d'événements](research/README.md), [Apple](research/event-study-apple-keynotes.md), [Netflix](research/event-study-netflix-earnings.md), [campagne alpha : protocole](research/alpha-campagne-valeurs-moyennes-2026-10.md) et [résultats](research/alpha-campagne-valeurs-moyennes-resultats-2026-10-07.md), [fuite du F1 parfait](research/fuite-f1-parfait-2026-10-09.md), [dérive après annonce et absorption](research/derive-et-absorption-2026-12-23.md), [récompense et scénarios en RL](research/rl-recompense-scenarios-2026-12-23.md), [mesures du lot A : Sharpe, incertitude, Black-Litterman, calibration](research/mesures-lot-a-2026-12-26.md) |
| Recherche : fuite des taux | [fuite des taux et d'EURUSD](research/fuite-taux-eurusd-2026-12-27.md) |
| Recherche : lot quant 3 | [nouvelles variables](research/quant-3-variables-2026-12-26.md) |
| Recherche : lot quant 7 | [allocation, épargne et taux](research/quant-7-allocation-2026-12-26.md) |
| Recherche : lot quant 8 | [stratégies et exécution](research/quant-8-strategies-2026-12-26.md) |
| Recherche : lot quant 1 | [inférence et sélection](research/quant-1-inference-2026-12-26.md) |
| Recherche : lot quant 2 | [prévision probabiliste](research/quant-2-probabilites-2026-12-26.md) |
| Recherche : lot quant 6 | [mesure du risque](research/quant-6-risque-2026-12-26.md) |
| Recherche : lot quant 5 | [volatilité et séries temporelles](research/quant-5-volatilite-2026-12-26.md) |
| Recherche : lot quant 4 | [modèles et apprentissage](research/quant-4-modeles-2026-12-26.md) |
| Recherche : AUC sans signal | [biais de l'AUC de direction](research/auc-sans-signal-2026-12-27.md) |
| Recherche : puissance, coût, âge | [AUC ancrée, champions remplacés, usure des modèles](research/puissance-cout-age-2027-01-01.md) |
| Audits | [vitesse des variables](audits/audit-vitesse-2026-09-25.md), [base](audits/audit-base-2026-10-23.md), [fonds](audits/etat-des-fonds-2026-11-27.md), [univers des cibles](audits/univers-des-cibles-2026-12-04.md), [tickers](audits/verification-tickers.md), [cache des variables](audits/cache-variables-2026-12-26.md), [HMM compilé](audits/hmm-compile-2026-12-28.md), [boucles compilées](audits/boucles-compilees-2026-12-28.md) |
| Recherche : lot B des 70 idées | [options des fonds](research/options-des-fonds-2026-12-26.md) |
| Performance | [référence mesurée](../patrick/benchmarks/benchmark_reference.md) |
| Cache des variables | [empreintes, réussite, 32 bits](audits/cache-variables-2026-12-26.md) |
| Notebook VIX | [recherche d'origine](../notebooks/README.md) |

## Spécifications des chantiers livrés

Écrites avant le code, gardées parce que le code et les ADR en citent la plupart. L'état actuel est dans ARCHITECTURE et les ADR.

- 2026-08-02 : [Lancer plusieurs runs à la suite + relancer un run passé](superpowers/specs/2026-08-02-batch-run-launch-design.md)
- 2026-10-03 : [Refonte Simulation + page Fonds — chantier 1 : le socle](superpowers/specs/2026-10-03-fonds-simulation-socle-design.md)
- 2026-10-06 : [Cible alpha vs benchmark — β point-in-time (jalon 1)](superpowers/specs/2026-10-06-cible-alpha-beta-point-in-time-design.md)
- 2026-10-06 : [Fonds, chantier 3 — mode systématique « modèle ML avec seuils »](superpowers/specs/2026-10-06-fonds-mode-ml-seuils-design.md)
- 2026-10-10 : [Pages ML / DL / RL, page Exploration, interface à texte minimal](superpowers/specs/2026-10-10-pages-ml-dl-rl-exploration-design.md)
- 2026-10-11 : [Lots prêts à lancer (pages ML, DL, RL) et page d'un run instantanée](superpowers/specs/2026-10-11-lots-pretes-a-lancer-design.md)
- 2026-10-16 : [Fonds, chantier 3 — pilote automatique : sélection des modèles et simulation systématique](superpowers/specs/2026-10-16-fonds-pilote-automatique-design.md)
- 2026-10-20 : [Analyse détaillée de tous les entraînements (et suite de la feuille de route)](superpowers/specs/2026-10-20-analyse-des-entrainements-design.md)
- 2026-10-21 : [Données de PATRICK sur le disque D: (la base active reste sur le SSD)](superpowers/specs/2026-10-21-donnees-sur-disque-d-design.md)
- 2026-10-31 : [Fiche d'un actif et pages de classes d'actifs](superpowers/specs/2026-10-31-fiche-actif-design.md)
- 2026-11-03 : [Page « Économétrie » : une série à la fois](superpowers/specs/2026-11-03-econometrie-serie-design.md)
- 2026-12-12 : [Envoi des runs au fil de l'eau](superpowers/specs/2026-12-12-envoi-par-run-design.md)

## Historique

Listes et rapports clos.

- [120 propositions du 24/11](historique/suivi-propositions-2026-11-24.md) et [du 25/11](historique/suivi-propositions-2026-11-25.md)
- [200 idées du 04/12](historique/patrick-200-idees-2026-12-04.md) et [leur suivi](historique/suivi-200-idees.md)
- [Tri de la feuille de route du 18/10](historique/triage-feuille-de-route-2026-10-18.md) et [de la critique du 28/10](historique/triage-critique-2026-10-28.md)
- [Audits de septembre](historique/audits-2026-09.md) et [rapports de chantier](historique/rapports-de-chantier.md)
