# PATRICK : 100 idées (01/01/2027)

Rédigé à partir de `origin/main` (cd1f1d6a, PR 275). Suite des listes du 23/12 (300), du 25/12 (70) et du 26/12 (200 quant). Quatre lots de 25, une
conversation et une PR par lot. Les lots sont découpés par **fichiers**, pour que deux conversations ne modifient pas les mêmes.

**Preuve**

- **[V]** : lu dans le code le 01/01/2027. À reproduire par un test avant de corriger.
- **[A]** : vient d'un audit, d'un rapport ou d'une PR du dépôt, non revérifié ce jour. Peut avoir été fait depuis.
- **[S]** : gain non démontré. Mesurer d'abord.
- **–** : proposition raisonnable, sans mesure.

**Effort** : P (petit), M (moyen), G (grand). Chemins relatifs à `patrick/patrick/`, sauf mention contraire.

## Règles communes

1. **Vérifier d'abord** que l'idée n'existe pas déjà. Si elle existe, l'écrire et passer à la suivante. Ne pas coder pour atteindre 25.
2. Un défaut commence par un **test rouge**. Un défaut non reproduit se note « non reproduit ».
3. Un outil quant se branche en **affichage seul** ou sur **option éteinte**. Champions, duels, famille BH, P(hausse), frais et ordres des fonds ne changent
   pas sans décision de Léon.
4. Aucun fichier de `features/pool_cache._FEATURE_SOURCES`, même un commentaire.
5. Base et cache **isolés** (`PATRICK_DB_PATH`, `PATRICK_CACHE_ROOT`) ou base de démonstration. Jamais d'écriture dans la vraie base.
6. Tests du domaine touché en local ; la suite complète est laissée à la CI.
7. Statut de chaque idée dans la PR : fait, déjà fait, non reproduit, écarté (avec la mesure), à décider.

**Réservé à une autre branche** (`feat/signal-corrige-moyenne-horizons`, migration 0078, ADR 0060), à ne pas modifier avant sa fusion :
`tracking/live_board.py`, `tracking/pooled_signal.py`, `tracking/ranking.py`, `validation/pooled_signal.py`, `validation/cross_section.py`,
`analysis/sec_tests.py`, `static/run_analysis.js`, `reel.html`, `_asset_signals.html`, `_home_signals.html`.

| Lot | Migration réservée | ADR réservé |
|---|---|---|
| 1 | 0079 | 0061 |
| 2 | 0080 | 0062 |
| 3 | 0081 | 0063 |
| 4 | 0082 | 0064 |

## Lot 1 — Données, nuit, partage, pages du 27/12

Fichiers du lot : `data/`, `sync/`, `storage/`, `live/`, `patrick/scripts/`, `tracking/decisions.py`, `tracking/health.py`, `analysis/volatility.py`,
`analysis/fundamentals_asof.py`, `mcp_server.py`, routes, scripts et gabarits de `/decisions`, `/volatilite`, `/fondamentaux`, `/sante`.

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| DN1 | Une société inconnue de la SEC est gardée « inconnue » dix ans : une entrée en Bourse n'est plus jamais cherchée. Garder l'absence quelques jours seulement | `data/sources/sec_source.py` (`cik_of`) | [V] | P |
| DN2 | Archive d'options : rien ne vérifie que la séance est close. Un lancement à la main en séance écrit un fichier que la nuit ne remplace plus | `data/option_chains.py` (`snapshot`) | [V] | P |
| DN3 | Archive d'options : une seule échéance en erreur fait perdre tout le titre pour la journée. Garder les autres et noter celle qui manque | `data/option_chains.py` (`fetch`) | [V] | P |
| DN4 | Le bloc « Comptes publiés » télécharge chez la SEC pendant l'affichage, alors que le module promet de ne lire que le disque | `webapp/routes/fundamentals.py` | [V] | P |
| DN5 | `/decisions` télécharge les cours un par un à l'ouverture. Servir la dernière copie, actualiser derrière | `webapp/routes/decisions.py` | [V] | M |
| DN6 | Une décision sur une série FRED est jugée avec l'horaire et les cours de Yahoo. Lire la vraie source, ou refuser clairement | `tracking/decisions.py` (`_judge`, `_known_closes`) | [V] | M |
| DN7 | Décisions : l'intervalle et le seuil de 30 comptent comme indépendantes deux décisions sur le même titre aux fenêtres qui se recouvrent | `tracking/decisions.py` (`_record_of`, `summary`) | [V] | M |
| DN8 | Décision échue : la relire avec sa raison d'origine et noter ce qui a été appris, sans modifier la ligne figée | `tracking/decisions.py`, `/decisions` | [A] | M |
| DN9 | Cinq commandes externes (`gh`, `schtasks`, PowerShell) sans délai maximal : l'une bloquée, le partage attend sans fin | `sync/core.py` | [V] | P |
| DN10 | Fondamentaux : le tableau et le rejeu relisent tous les fichiers à chaque appel. Garder le résultat tant que les fichiers n'ont pas changé | `webapp/routes/fundamentals.py` (`_on_disk`) | [V] | M |
| DN11 | Courbe VIX : le contrôle compte tous les contrats, puis le code lit le deuxième à plus de 5 jours, qui peut manquer | `analysis/volatility.py` (`futures_view`) | [V] | P |
| DN12 | Courbe VIX : le total est composé, le meilleur mois est une simple somme. Même calcul pour les deux | `analysis/volatility.py` (`long_best_month`) | [V] | P |
| DN13 | Rejeu des filtres comptables dividendes compris, quand la source les donne | `analysis/fundamentals_asof.py` (`_next_year`) | [A] | M |
| DN14 | Rejeu des filtres : un seul jour de départ, le 30 juin. Montrer l'écart selon quatre dates de départ | `analysis/fundamentals_asof.py` (`replay`) | [V] | M |
| DN15 | Santé : nuits et titres manquants de l'archive d'options, qui ne se rattrapent pas | `tracking/health.py` | – | P |
| DN16 | Comptes publiés dans une autre monnaie que le dollar : ignorés sans rien dire. L'afficher | `data/sources/sec_source.py` (`parse`) | [V] | P |
| DN17 | Chemin personnel écrit en dur dans un script de tâche planifiée, dépôt public. Le calculer, et étendre le test qui l'interdit | `patrick/scripts/schtasks_daily_dbbackup.ps1` | [V] | P |
| DN18 | Une ligne par séance et par titre : volatilité à 30 jours et asymétrie tirées de l'archive, pour voir leur évolution sans tout relire | `data/option_chains.py`, `/volatilite` | [S] | M |
| DN19 | Une seule aide d'écriture atomique : le couple « fichier temporaire puis remplacement » est réécrit dans une quinzaine de modules | `core/`, puis appelants du lot | [V] | M |
| DN20 | Registre des essais de stratégies propre à chaque PC : le partager, pour que le Sharpe corrigé compte tous les essais | `sync/`, `strategylab/trials.py` en lecture | [A] | M |
| DN21 | Vérifier que la sauvegarde contient ce qui ne se rachète pas : archive d'options, décisions, essais, écarts achat-vente | `storage/`, `tracking/backup.py` | – | M |
| DN22 | Avertir avant la fin des calendriers officiels de jours fériés, place par place | `data/session_calendar.py`, `tracking/health.py` | – | P |
| DN23 | Lister les champions sans fichier de modèle nulle part (14 le 26/12) avec le lancement qui les remplacerait, sans le lancer | `core/model_files.py`, `cli.py` | [A] | P |
| DN24 | Essai quotidien de cinq titres témoins : si Yahoo change de format, le dire avant la passe de nuit | `data/sources/`, `tracking/health.py` | – | P |
| DN25 | Assistant (MCP) : lire l'archive d'options et sa structure par échéance, en lecture seule | `mcp_server.py` | – | P |

## Lot 2 — Risque, placements, patrimoine

Fichiers du lot : `analysis/risk_*.py`, `placements/`, `wealth/`, `econometrics/`, routes, scripts et gabarits de `/risque`, `/placements`, `/patrimoine`,
`/mouvements`, `/split`, `/econometrie`.

Les outils RM, AL et VO ont été mesurés le 26/12 et gardés sans appelant (ADR 0055 à 0058). Ici, ils s'affichent ; ils ne décident rien.

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| RP1 | Cours étranger avant le premier taux de change connu : il est converti avec un taux postérieur. L'écarter ou le signaler | `wealth/prices.py` (`bfill`) | [V] | P |
| RP2 | Import par dossier : une erreur imprévue sur un fichier arrête tous les suivants. L'isoler, avec sa raison | `wealth/folder_import.py` | [V] | P |
| RP3 | Modèles de VaR : ajouter le score commun VaR et perte extrême, et le test dynamique des dépassements | `analysis/risk_backtests.py` (`compare_fz`, `dynamic_quantile`) | [V] sans appelant | M |
| RP4 | Modèles de VaR : afficher la fourchette des modèles non rejetés plutôt qu'un seul chiffre | `analysis/risk_backtests.py` (`model_range`) | [V] sans appelant | P |
| RP5 | Part des devises dans le risque d'un portefeuille | `analysis/risk_covariance.py` (`currency_risk`) | [V] sans appelant | M |
| RP6 | Lignes qui font un seul et même pari, regroupées et nommées | `analysis/risk_covariance.py` (`exposure_groups`) | [V] sans appelant | M |
| RP7 | Choc le plus vraisemblable pour une perte donnée : vérifier l'affichage avec de vraies lignes, et présenter la probabilité comme un ordre de grandeur | `analysis/risk_scenarios.py` | [A] | P |
| RP8 | Probabilité de rester sous le plus haut : afficher sa marge d'erreur, 5 à 6 points à six mois et à un an | `analysis/risk_drawdowns.py` | [A] | P |
| RP9 | Risque calculé dividendes compris, au choix : les cours actuels ne le sont pas | `/risque` | [A] | M |
| RP10 | Part du risque : tenir compte du change, ignoré aujourd'hui | `analysis/portfolio_risk.py` | [A] | M |
| RP11 | Part du risque : compter un dérivé pour son exposition réelle (delta), pas pour sa valeur de marché | `analysis/portfolio_risk.py` | [A] | M |
| RP12 | Corrélations affichées avec leur incertitude, selon le nombre de séances communes | `/risque` | – | P |
| RP13 | Bandes de composition à côté des poids, avec la mention « au moins cette incertitude » | `placements/composition_bands.py` | [V] sans appelant | M |
| RP14 | Pénalité de rotation, option éteinte de la volatilité minimale, quand les poids détenus sont connus | `placements/turnover_penalty.py` | [V] sans appelant | M |
| RP15 | Répartir un versement pour se rapprocher de sa cible sans rien vendre : un calcul, pas une consigne | `placements/rebalance_rules.py` (`contribution_split`) | [V] sans appelant | M |
| RP16 | Placement entre enveloppes selon leur fiscalité, rendements saisis par l'utilisateur | `placements/asset_location.py` | [V] sans appelant | M |
| RP17 | Retraits à garde-fous à côté du retrait fixe : montrer les baisses de retrait autant que l'épuisement | `placements/withdrawal_rules.py` | [A] | M |
| RP18 | Règles fiscales : nous sommes en 2027. Dire quelles règles datent de 2026 et lesquelles sont revérifiées, source à l'appui | `placements/tax_rules.py` | – | M |
| RP19 | Courbe des taux de la BCE (zone euro AAA) pour situer une obligation, en rappelant que l'OAT a un écart propre | `wealth/rates_bond.py` (`rates_curve`) | [V] sans appelant | M |
| RP20 | Fiche d'une obligation : sensibilité par point de la courbe | `wealth/rates_bond.py` (`key_rate_durations`) | [V] sans appelant | P |
| RP21 | Fiche d'une obligation : portage et roulement | `wealth/rates_bond.py` (`carry_roll`) | [V] sans appelant | P |
| RP22 | Obligation d'entreprise : défaut implicite, toujours avec plusieurs taux de recouvrement | `wealth/rates_bond.py` (`default_table`) | [V] sans appelant | P |
| RP23 | Bilan de l'année du patrimoine : versements, gains, revenus, frais et impôts par enveloppe, à imprimer | `wealth/`, `/patrimoine` | – | M |
| RP24 | Prévision de volatilité : afficher la combinaison à côté du modèle HAR, sans la brancher sur les fonds | `econometrics/vol_combination.py` | [V] sans appelant | M |
| RP25 | Tests des fonctions pures de `wealth_trade.js`, `risque.js` et `placements.js` | `patrick/tests/js/` | [V] pour le premier | M |

## Lot 3 — Interface et vitesse

Fichiers du lot : `webapp/app.py`, `webapp/forms.py`, `webapp/launch_batches.py`, `webapp/cached_views.py`, feuilles de style, `static/` et gabarits **hors** pages
des autres lots, `tracking/report.py`, `tracking/history.py`, `tracking/usage.py`.

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| IV1 | `/sante?lang=en` sans cookie de langue affiche ses contrôles en français. Chercher les autres fragments dans ce cas | `static/health_checks.js` | [A] | P |
| IV2 | `/runs` sous 200 ms (384 ms au dernier relevé) | `webapp/app.py` (`runs_explorer`) | [A] | M |
| IV3 | Lots prêts à lancer : 2 s de lecture en base après la page | `webapp/launch_batches.py` | [A] | M |
| IV4 | Avis de lancement : relever sa durée actuelle (135 s le 22/12) et ne recalculer que les couples touchés | `tracking/launch_advice.py` | [A] | M |
| IV5 | Vérifier dans un navigateur ce que la PR 238 n'a pas pu voir : préchargement au survol, choix de période, graphiques sur vraies données | `static/` | [A] | M |
| IV6 | « Depuis ma dernière visite » : signaux inversés, champions remplacés, ordres passés, sur un seul écran | accueil | [A] | M |
| IV7 | Lancement à trois niveaux, Rapide, Réglé, Expert, choix retenu. 165 champs sur `/ml`, 187 sur `/dl` au dernier compte | `webapp/forms.py`, `launch_base.html` | [A] | G |
| IV8 | Un même bandeau de verdict aux quatre endroits qui disent si un modèle est fiable | `_evidence_verdict.html` et appelants | [A] | M |
| IV9 | Pages jamais ouvertes, d'après le compteur local : une liste pour décider quoi retirer | `tracking/usage.py`, `/reglages` | [A] | P |
| IV10 | Ancienne page Vocabulaire : la retirer avec son script, en gardant une redirection | `/vocabulary` | [A] | P |
| IV11 | Pages à cadre : un message utile quand JavaScript est coupé ou en erreur | `_instant_page.html` | [A] | P |
| IV12 | Une aide commune pour annuler une demande devenue inutile : presque aucun script ne le fait | `static/page_kit.js` | [V] | M |
| IV13 | Relevés périodiques encore faits à la main (`setInterval` dans cinq scripts) : passer à l'outil commun `watch.js` ceux qui interrogent le serveur | `static/shell.js`, `app.js`, `machine.js`, `diagnostics.js`, `analysis_loader.js` | [V] comptage | M |
| IV14 | Styles orphelins : 122 classes introuvables telles quelles. Écarter celles que le code fabrique (`alloc-`, `dcc-b-`…), retirer le reste | `static/patrick-pages.css` | [V] à trier | M |
| IV15 | Impression propre des pages d'un run, d'un fonds et du patrimoine : sans menus, graphiques entiers | feuilles de style | – | M |
| IV16 | Liste des raccourcis clavier, ouverte par une touche | `static/shell.js` | – | P |
| IV17 | Tableaux larges sur téléphone : première colonne fixe, pour savoir de quelle ligne on parle | feuilles de style | – | M |
| IV18 | Message d'erreur avec un identifiant à copier, retrouvé tel quel dans le journal | `webapp/app.py`, `static/app.js` | – | P |
| IV19 | Nombres : ramener au format commun les `'%.Nf'` des gabarits (169 au dernier compte), sauf exceptions écrites | gabarits | [A] | M |
| IV20 | `app.py` fait 3 321 lignes : sortir les pages Historique et Prédictions dans `webapp/routes/` | `webapp/app.py` | [V] | G |
| IV21 | Découper `build_config_dict` (369 lignes), configuration produite identique | `webapp/forms.py` | [V] | M |
| IV22 | Rapport HTML d'un run : 333 lignes de Python, à remplacer par un gabarit, page produite identique | `tracking/report.py` | [V] | M |
| IV23 | Tests des fonctions pures de `shell.js` (51 Ko, aucun test trouvé) | `patrick/tests/js/` | [V] | M |
| IV24 | Tests de `run_notify.js`, `predictions_pop.js`, `journal.js` et `carnet.js` | `patrick/tests/js/` | [V] | M |
| IV25 | Tests de `donnees.js` et `model_registry.js` | `patrick/tests/js/` | [V] | M |

## Lot 4 — Validation, fonds, stratégies, qualité du code

Fichiers du lot : `validation/`, `models/`, `pipeline/`, `fund/`, `strategylab/`, `rl/`, `simulate/`, `earnings/`, `analysis/frames.py`, `analysis/sec_*.py`, `webapp/routes/fund.py`,
scripts et gabarits de `/fonds`, `/strategies`, `/rl`, analyse d'un run (`static/run_analysis_more.js`).

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| VF1 | Registre des essais : après une ligne coupée par un arrêt brutal, l'ajout suivant s'y colle et se perd aussi | `strategylab/trials.py` (`add`) | [V] | P |
| VF2 | Registre des essais : le verrou ne vaut que dans un processus. Deux processus peuvent écrire ensemble | `strategylab/trials.py` | [V] | P |
| VF3 | Analyse d'un run : avant sa première cotation, une série reçoit un cours futur, donc des rendements nuls inventés | `analysis/frames.py` (`forward_and_daily`) | [V] | P |
| VF4 | Fonds : un volume absent est enregistré comme un volume nul. Distinguer les deux, et voir qui lit cette colonne | `fund/prices.py` (`save_bars`) | [V] | M |
| VF5 | Tests directs de la performance et de la robustesse d'un run, sur des cas calculés à la main | `analysis/sec_perf.py`, `sec_robust.py` | [V] à confirmer | M |
| VF6 | Tests directs de l'assemblage des tests Diebold-Mariano | `pipeline/dm_tests.py` | [V] à confirmer | P |
| VF7 | Tests des études de résultats : quatre fichiers, environ 1 170 lignes | `earnings/studies/` | [V] à confirmer | M |
| VF8 | Décomposition CORP à côté de l'ECE : ce qui vient du mauvais calibrage, ce qui vient du manque d'information | `validation/score_corp.py` | [V] sans appelant | M |
| VF9 | Valeur exacte : test de la loi annoncée (PIT), affiché sur la page du run | `validation/score_pit.py` | [V] sans appelant | M |
| VF10 | Ensembles conformes : couverture PID affichée à côté de l'adaptative, sans la remplacer | `validation/conformal_online.py`, `tracking/history.py` en lecture | [V] sans appelant | M |
| VF11 | Duels et comparaisons : distinguer « équivalents » de « pas de différence prouvée » | `validation/small_sample.py` (`equivalence_test`) | [V] sans appelant | M |
| VF12 | Ensemble de confiance : ajouter la correction de Romano-Wolf contre le taux de hausse, à côté du test actuel | `validation/multiplicity.py` (`romano_wolf`) | [V] sans appelant | M |
| VF13 | À partir de 10 séances, afficher le test DM « fixed-b » à côté de l'actuel, hors de la famille BH | `validation/small_sample.py` (`fixed_b_dm`) | [V] sans appelant | P |
| VF14 | Stratégies : Sharpe raboté selon le nombre d'essais, à côté du Sharpe corrigé | `validation/multiplicity.py` (`sharpe_haircut`) | [V] sans appelant | P |
| VF15 | Suivi du réel : seuils d'O'Brien et Fleming à calendrier fixé d'avance, en affichage. Après la fusion de la branche réservée | `validation/multiplicity.py` | [V] sans appelant | M |
| VF16 | AUC ancrée : mesurer sa puissance face à un vrai signal simulé. Une mesure et un rapport, aucun seuil changé | `patrick/scripts/`, `docs/research/` | [A] | M |
| VF17 | Options des fonds réglables dans le formulaire, éteintes par défaut. Elles ne passent aujourd'hui que par l'API | `/fonds` | [A] | M |
| VF18 | Vue d'ensemble des fonds : relever sa durée actuelle (197 s le 22/12, dont 54 s pour un seul) et corriger la cause | `fund/service.py`, `fund/study.py` | [A] | M |
| VF19 | Comparaison d'un fonds à des titres tirés au hasard : la vérifier à l'écran et montrer l'étendue des tirages | `/fonds` | [A] | P |
| VF20 | Frais par ordre et par titre, pour voir ce qui mange le gain | `fund/fees.py` en lecture, `/fonds` | [A] | M |
| VF21 | Minutes de calcul par champion remplacé, par famille de modèles | nouveau module de `tracking/` | [A] | M |
| VF22 | Réussite en réel selon l'âge du modèle, intervalle par blocs compris | nouveau module de `tracking/` | [A] | M |
| VF23 | Résultats RL sans fichier sur ce PC (297 sur 593 le 25/12) : le dire dans la liste au lieu d'une page vide | `rl/`, `/rl` | [A] | P |
| VF24 | `engine.py` fait 2 892 lignes : sortir le balayage CPCV, résultat identique au bit près | `pipeline/engine.py` | [V] | G |
| VF25 | Découper `simulate` (240 lignes) et `_prepare` (211 lignes) des fonds, ordres et valeurs identiques | `fund/engine.py`, `fund/service.py` | [V] | M |

## Laissé hors de la liste, à décider par Léon

- Juger les fonds réels sur l'AUC ancrée (option B du [rapport](../docs/research/auc-sans-signal-2026-12-27.md)) : VF16 en mesure d'abord la puissance.
- Recalibrer la P(hausse) lue par les fonds : il faudrait revoir leurs seuils.
- Opérations des dirigeants (SEC, formulaire 4) : demande de déclarer une adresse de contact.
- Médianes des frais des fonds : le relevé des écarts ne donne pas encore de cotation exploitable pour l'Europe.
