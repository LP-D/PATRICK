# Suivi des optimisations de vitesse, état au 22/12/2026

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

| Lecture | Avant | Après, premier calcul | Ensuite | Résultat |
|---|---|---|---|---|
| Mesures de direction (page Signaux) | 366 s | 222 s | 5,5 s | identique, 5 637 cellules |
| Derniers signaux (page Signaux) | 319 s | 18 s, après le relevé ci-dessus | | lignes choisies identiques, 5 669 cellules |
| Derniers signaux (accueil) | 362 s | 1,3 s | 0,3 s | identique, 771 cibles |
| Fiabilité des probabilités | 135 s | 10 s, après le relevé | 0,3 s | **à confirmer** : écart vu avant correction de l'ordre, valeurs pas encore recomparées |
| Suivi par mouvement | 213 s | 9 s | 4 s | **à confirmer** avec la liste entière : 19 cellules dans un autre ordre, expliqué par le banc d'essai |
| Résultat réel (page) | 131 s | 16 s | 7 s | identique |
| Résultat réel par modèle | 120 s | 6 s | 1,5 s | identique, 3 948 modèles |
| Avantage par horizon | 117 s | 4,5 s | 0,6 s | identique |
| Fiabilité live | 111 s | 4 s | 0,6 s | identique, 5 637 cellules |

Pas encore comparés sur la vraie base : sélecteur des fonds (182 s avant), utilisation des variables (154 s avant), dernier signal par champion.

« Ensuite » : deuxième calcul dans le même processus, le cas normal du serveur ; le premier calcul après chaque redémarrage reste long. Mesures prises pendant que le worker, la passe de prédictions et
d'autres sessions tournaient (processeur à 100 %) ; le nouveau code passe en premier, l'ancien profite donc du cache disque.

## Suivi des points du 21/12

| Point | Statut | Détail |
|---|---|---|
| `/sante` : 3 à 6 s | fait | presque tout venait de `schtasks`, qui détaillait les 304 tâches de Windows (6 à 14 s sous charge) ; celles de PATRICK sont demandées par leur nom (0,1 s chacune), le reste est listé en arrière-plan ; temps complet à remesurer |
| Recalcul des vues historiques | fait en partie | voir le tableau ci-dessus ; restent `launch-advice` (135 s) et `fund-overview` (197 s, dont 54 s pour un seul fonds) |
| `/data-quality` : 645 à 878 ms | à faire | compter dans SQLite plutôt qu'en Python ne gagne rien (mesuré, liste identique) : il faut mettre la vue en cache comme les autres |
| Cache FRED / Yahoo périmé | à faire | servir la copie de moins de 7 jours tout de suite, télécharger en arrière-plan |
| Mesure des 9 routes à données, P50 / P95 | à faire | sur une copie de la base, sans tâche concurrente |
| Résultats d'un titre sans historique (erreur 500) | en cours | PR 187 |
| `health.overall()` tout inconnu, contrôle du worker, tests Git | fait | dans `main` |

## Passe de nuit et duels

| Point | Statut | Détail |
|---|---|---|
| Passe des fonds (848 modèles) | fait en partie | 7,3 h le 14/12, 6,9 h le 19/12, 5,7 h le 21/12 (31,0, 29,4 puis 24,3 s par modèle) : Hurst (PR 178) |
| Duels | fait | variables du champion partagées (PR 177), filtre particulaire repris (PR 181) |
| Ancien filtre de Kalman | en cours | session dédiée |
| Pools des barres rattrapées, jamais relus | en cours | PR 189 |
| Choix des modèles des fonds avant la passe (`split_for_funds`) | fait en partie | 264 s à l'audit ; 42 sélections au lieu de 56, environ 2 min (estimé sur 12) ; les modèles sans holdout sont encore relus à chaque fois |
| Aperçu d'un ordre (`/api/fund/quote`) | à faire | la simulation est faite deux fois |

## Relevé par l'audit, hors vitesse

Non revérifié ce jour.

| Point | Statut |
|---|---|
| 11 cellules retenues par des fonds dont le champion n'a pas de fichier de modèle (priorité 0 de l'audit) | à faire |
| Changer la liste des séries d'une cible n'invalide pas toujours les cours déjà enregistrés (`raw_cache_key`) | à faire |
| Aperçu périmé du ticket sur `/simulate` si deux réponses se croisent | à faire |
| Santé ne surveille que le disque de la base, pas D: ; la fraîcheur affichée est celle du signal le plus récent, qui peut masquer des modèles en retard | à faire |
| scikit-learn 1.9.0 installé, modèles enregistrés avec 1.9.1 | à faire |
| Compactage de la base (43 % de pages libres) | décision : fenêtre calme, sauvegarde d'abord |
