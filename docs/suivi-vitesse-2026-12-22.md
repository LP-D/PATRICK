# Suivi des optimisations de vitesse, état au 24/12/2026

Suite du document `audit-performance-stockage-suivi-2026-12-21.pdf`. Ce fichier-ci est la source de vérité de l'avancement : une ligne par
chantier, avec la mesure qui le justifie. Statuts : **fait** · **en cours** · **à faire** · **décision** (à trancher par Léon) ·
**écarté** (mesuré, sans gain).

Règles : résultats identiques au bit près, ou écart expliqué ; mesures en lecture seule ; aucun fichier de `features/pool_cache._FEATURE_SOURCES`
modifié (empreinte du cache de variables) ; aucun index, `VACUUM` ou purge pendant qu'un worker tourne.

## Ce lot : lire une seule fois ce qui ne change pas

La table `prediction` compte 58 millions de lignes, dont 157 000 signaux réels. Le reste (test et holdout) est figé dès qu'un run est terminé.
Trois causes de lenteur, trois remèdes :

1. **Signaux réels.** Ils étaient cherchés modèle par modèle, en relisant tout l'historique de chacun. `tracking/live_rows.py` part de l'index
   des seuls signaux réels dès que la liste dépasse 150 modèles.
2. **Historique figé.** Trois vues recomptaient les mêmes 20 millions de lignes à chaque actualisation. `tracking/trial_history.py` fait tous
   les comptages en un passage et garde le relevé des runs terminés tant que le serveur tourne.
3. **Fichiers relus pour rien.** Les fiches des modèles (`*_meta.json`) et la liste des bibliothèques installées ne sont relues que si elles
   changent.

Avant toute lecture, le relevé de l'historique est fait une fois après chaque démarrage du serveur : 112 s (222 s sous forte charge) pour les
5 601 champions, puis 1 s. Les lignes marquées * en profitent.

| Lecture | Avant | Après, premier calcul | Ensuite | Résultat |
|---|---|---|---|---|
| Sélecteur des fonds * | 408 s | 26 s | 34 s | identique, 5 000 cellules |
| Mesures de direction (page Signaux) | 366 s | 222 s, relevé compris | 5,5 s | identique, 5 637 cellules |
| Derniers signaux (accueil) * | 362 s | 1,3 s | 0,3 s | identique, 771 cibles |
| Derniers signaux (page Signaux) * | 319 s | 18 s | | lignes choisies identiques, 5 669 cellules |
| Suivi par mouvement | 205 s | 4,4 s | 1,3 s | identique, 5 447 cellules |
| Fiabilité des probabilités * | 135 s | 10 s | 0,3 s | identique, 5 463 modèles |
| Résultat réel (page) | 131 s | 16 s | 7 s | identique |
| Résultat réel par modèle | 120 s | 6 s | 1,5 s | identique, 3 948 modèles |
| Avantage par horizon | 117 s | 4,5 s | 0,6 s | identique |
| Fiabilité live | 111 s | 4 s | 0,6 s | identique, 5 637 cellules |
| Mesures de direction (accueil) * | 57 s | 1,1 s | 0,1 s | identique, 769 cibles |
| Dernier signal par champion | 6,6 s | 0,5 s | 0,2 s | identique, 5 332 modèles |
| Utilisation des variables | 154 s (audit), 47 s (même banc, disque déjà en mémoire) | 196 s | 12 s | identique ; **aucun gain au premier calcul** |

« Ensuite » : deuxième calcul dans le même processus, le cas normal du serveur. Mesures prises pendant que le worker, la passe de prédictions et
d'autres sessions tournaient (processeur à 100 %). Les durées dépendent beaucoup de ce que Windows garde déjà en mémoire : l'ancienne lecture de
la fiabilité, 135 s ce matin, n'en prenait plus que 15 juste après que le nouveau code avait tout relu. L'égalité des résultats, elle, n'en dépend pas.
Après la dernière correction du relevé, seule la fiabilité a été recomparée : elle change le moment où il est relu, pas les comptages.

Le relevé gardé en mémoire est revérifié à chaque appel par la date de la dernière ligne du modèle : un run archivé, restauré, ou dont le duel
des champions écrit le holdout après la fin du run est relu.

## Suivi des points du 21/12

| Point | Statut | Détail |
|---|---|---|
| `/sante` : 3 à 6 s | fait en partie | presque tout venait de `schtasks`, qui détaillait les 304 tâches de Windows (6 à 14 s sous charge) ; celles de PATRICK sont demandées par leur nom (0,1 s chacune), le reste est listé en arrière-plan ; la page n'attend plus cette liste, qui a pris de 12 à plus de 40 s ce jour ; page complète : 5,0 s puis 3,1 s, processeur à 100 %, donc pas de gain démontré sur la durée ordinaire |
| Recalcul des vues historiques | fait en partie | voir le tableau ci-dessus ; restent `launch-advice` (135 s) et `fund-overview` (197 s, dont 54 s pour un seul fonds) |
| `/data-quality` : 645 à 878 ms | fait | PR 210 : vue en cache, page complète d'environ 80 ms |
| Cache FRED / Yahoo périmé | fait | PR 214 : copie de moins de 7 jours servie tout de suite, actualisée derrière |
| Mesure des 9 routes à données, P50 / P95 | à faire | sur une copie de la base, sans tâche concurrente |
| Résultats d'un titre sans historique (erreur 500) | fait | PR 187 |
| `health.overall()` tout inconnu, contrôle du worker, tests Git | fait | dans `main` |

## Passe de nuit et duels

| Point | Statut | Détail |
|---|---|---|
| Passe des fonds (848 modèles) | fait en partie | 7,3 h le 14/12, 6,9 h le 19/12, 5,7 h le 21/12 (31,0, 29,4 puis 24,3 s par modèle) : Hurst (PR 178) |
| Duels | fait | variables du champion partagées (PR 177), filtre particulaire repris (PR 181) |
| Filtres de Kalman | fait | PR 192 (ancien, 1,50 s à 3,4 ms par série) et PR 200 (`kalman_mm` des runs neufs, 1,41 s à 2,6 ms), identiques au bit près |
| Pools des barres rattrapées, jamais relus | fait | PR 189 |
| Barres rattrapées incomplètes, reprises à chaque passe | fait | PR 202 ; 1 043 barres chez 168 modèles au 22/12 ; abandonnées avant l'ajustement des modèles de volatilité ; gain modeste depuis la PR 192 |
| Choix des modèles des fonds avant la passe (`split_for_funds`) | fait en partie | 264 s à l'audit ; 42 sélections au lieu de 56, environ 2 min (estimé sur 12) ; les modèles sans holdout sont encore relus à chaque fois |
| Aperçu d'un ordre (`/api/fund/quote`) | fait | PR 212 : une seule simulation, 654 à 385 ms sur 6 mois, 7,4 à 3,7 s sur 3 ans |

## CI et démarrage

| Point | Statut | Détail |
|---|---|---|
| Cache des dépendances de CI (OP39) | fait autrement | 14 exécutions : `uv` installe en 7 à 9 s, mais les mêmes travaux passaient 9 à 15 s (médianes) à restaurer un cache `pip` inutile ; il est retiré de ces travaux, gardé pour les deux à versions figées. Gain attendu : environ 10 s par travail sur 6 min ; le stockage des caches (10,3 Go) dépassait la limite de 10 Go de GitHub |
| Démarrage de l'application, étape par étape (RA34) | fait | mesuré à chaque ouverture, comparé à la version précédente dans `patrick doctor` et `launcher.log` ; premières valeurs à relever après la mise à jour |

## Relevé par l'audit, hors vitesse

Non revérifié ce jour, sauf la première ligne.

| Point | Statut |
|---|---|
| 11 cellules retenues par des fonds dont le champion n'a pas de fichier de modèle (priorité 0 de l'audit). Relevé du 22/12, tous champions : 432 sur 5 601 sans fichier sur ce PC, dont 394 reçus de l'autre PC le 18/12 (lots 1 à 14, dossiers absents de D:). Cause inconnue, lots d'origine encore sur le partage. PR 201 et ADR 0049 : 394 modèles restaurés le 23/12 | fait en partie : 38 restent à retrouver sur l'autre PC ou à ré-entraîner |
| Changer la liste des séries d'une cible n'invalide pas toujours les cours déjà enregistrés (`raw_cache_key`) | fait (PR 214) |
| Aperçu périmé du ticket sur `/simulate` si deux réponses se croisent | fait (PR 212) |
| Santé ne surveille que le disque de la base, pas D: ; la fraîcheur affichée est celle du signal le plus récent, qui peut masquer des modèles en retard | fait (PR 210) |
| scikit-learn 1.9.0 installé, modèles enregistrés avec 1.9.1 | fait (PR 208 : verrou en 1.9.1, 150 modèles sur 150 identiques) |
| Compactage de la base (43 % de pages libres) | décision : fenêtre calme, sauvegarde d'abord |

## Entraînement : reste de l'ancien « NEXT_STEPS »

Outil de contrôle : `python -m patrick.benchmark run`, puis `python -m patrick.benchmark compare benchmarks/baseline/walkforward <dossier>`. Une
optimisation exacte donne des empreintes identiques.

| Point | Statut | Détail |
|---|---|---|
| Pools paramétriques en parallèle (`PATRICK_PARAMETRIC_JOBS`) | fait | 559 à 479 s (−14 %) avec 2 processus, mémoire de pointe 525 à 1 002 Mo ; défaut 2 quand 4 Gio sont libres |
| Sélection SHAP et ajustements en parallèle (`PATRICK_SCAN_JOBS`) | fait, non chronométré | résultats identiques ; la seule mesure (1 538 s) a été prise sur une machine saturée |
| Ordre SHAP calculé une fois pour toutes les tailles | fait | la sélection pesait 28 % du temps en walk-forward, 48 % en CPCV |
| Études Optuna en parallèle (`PATRICK_TUNING_JOBS`) | fait | défaut 1 ; résultats identiques sur le petit profil |
| Chronométrer 1, 2 et 4 processus, puis 3 et 4 pour les pools paramétriques | à faire | machine au repos, `OMP_NUM_THREADS` fixé |
| Paralléliser `holdout_diagnostic` et l'export des modèles | à faire | 16 % du temps en walk-forward |
| Plis préparés gardés en mémoire, écritures SQLite groupées | écarté | environ 2 et 3 s sur 839 |
| Grilles ARMA et GARCH de `/econometrie` en parallèle (OP40) | écarté | 24/12, 2 500 dates, machine occupée : grille GARCH complète 11,8 s en série, 8,5 puis 19,0 s avec 3 fils, 21 à 23 s avec 3 processus ; grille ARMA 11,6 à 15,3 s, puis 7,3 à 12,2 s et 6,9 à 33,8 s ; résultats identiques, aucun gain stable |
| Cache de téléchargement | écarté | 93 % des instantanés viennent déjà du cache |
| Élagage Optuna plus agressif, moins de sélections CPCV | décision | change les champions |

## Ouverture des pages (25/12/2026, ADR 0052)

Vraie base en lecture seule, deuxième lecture, temps du serveur. « Cadre » : le menu et le titre s'affichent, le corps suit.

| Page | Avant | Après |
|---|---|---|
| `/rl` | 4 407 ms | 42 ms |
| `/ml` | 1 076 ms | 37 ms |
| `/runs` | 1 184 ms | 384 ms |
| `/targets/AAPL` | 1 079 ms | 233 ms |
| `/` | 296 ms | 121 ms |
| `/analysis` | 3 700 ms | cadre 17 ms |
| `/reel` | 1 900 ms | cadre 16 ms |
| `/audit-fuite` | 834 ms | cadre 15 ms |
| `/hypotheses` | 531 ms | cadre 13 ms |
| `/universe` | 310 ms | cadre 18 ms |

Une partie de l'écart sur `/`, `/runs` et `/targets/AAPL` vient d'une machine moins chargée à la seconde mesure. Suite pour `/runs` et
`/fragments/launch-batches` : section suivante.

## Historique et lots de lancement (01/01/2027, lot 3 des 100 idées)

Vraie base en lecture seule, temps du serveur, médiane, mêmes conditions avant et après, résultats identiques.

| Lecture | Avant | Après |
|---|---|---|
| `/runs` | 527 ms | 308 ms |
| `/runs?family=ml` | 555 à 728 ms | 304 à 341 ms |
| Lots prêts à lancer, ML | 950 à 1 505 ms | 213 à 284 ms |
| Lots prêts à lancer, RL | 3 221 à 4 131 ms | 264 à 293 ms |
| Runs conseillés, lectures suivantes | non gardés | 4,9 s (première lecture : 22,3 s) |

**À faire** : `/runs` reste au-dessus de 200 ms, et sa première ouverture après un redémarrage prend 1,5 à 1,8 s.
