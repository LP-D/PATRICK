# ADR 0040 — Un seul worker, un arrêt complet, et la mise à jour automatique entre deux runs

Date : 2026-12-13. Statut : acceptée. Demande de Léon (13/12) : des « runs fantômes » restent après la fermeture et empêchent les mises à
jour ; « Arrêter PATRICK » ne marche pas ; une mise à jour doit passer quand un run est en pause, et se faire toute seule entre deux runs.

## Ce qui n'allait pas

| Constat | Cause |
|---|---|
| Deux à quatre workers calculaient en même temps du 29/11 au 11/12 ; l'interface n'en montre qu'un, ni la pause ni l'arrêt n'atteignent les autres | Un pouls de plus de 30 s (veille, base verrouillée) faisait croire un worker mort ; et plusieurs pages ouvertes lançaient chacune le leur (trois workers le 02/12 à 09:51:57) |
| « Mettre à jour maintenant » s'arrêtait à « Arrêt de PATRICK… », depuis le 10/11 au moins | L'assistant de relance, descendant du serveur qu'il arrête, tuait son propre lanceur : sous Windows, le `python.exe` d'un environnement virtuel est un intermédiaire, et l'interpréteur meurt avec lui |
| « Arrêter PATRICK » laissait la fenêtre, le worker, et le lanceur, qui rouvrait PATRICK après sa synchronisation | Seul ce qui écoutait sur le port était arrêté |
| Mise à jour refusée pendant une pause, et dix minutes après le dernier run | La présence d'un processus worker valait « un entraînement est en cours » |
| Fusion reportée alors que rien ne tournait (12/12) | Un job resté « en cours » après la mort de son worker comptait |

Le journal montre aussi que la première cause de mise à jour sautée (24 lancements) n'est pas un entraînement : `main` avait été tiré avant
que la CI n'avance `stable`. Cette copie est désormais annoncée « à jour, en avance sur la version validée ».

## Décisions

1. **Un seul worker par base.** Il tient un verrou du système (`patrick.db.worker.lock`) toute sa vie ; un second s'arrête aussitôt. Un
   worker est vivant si son processus existe, quel que soit l'âge de son pouls. La place est réservée avant de lancer le processus.
2. **Un arrêt voulu n'est pas un plantage.** Le run retourne dans la file avec sa pause, sans entamer son quota de reprises automatiques.
   Repris en pause, il attend « Reprendre » avant tout calcul.
3. **« Arrêter PATRICK » arrête tout**, dans cet ordre : le lanceur, la fenêtre, les serveurs, les workers. Si un run se calcule, une question
   propose de le laisser finir. Une synchronisation ou la tâche de nuit finissent seules, et le message le dit.
4. **Fermer la fenêtre** arrête aussi un worker en pause ou sans travail. Un run qui se calcule continue, et une notification le signale.
5. **Une version validée s'installe sans rien demander** (réglage « Mettre à jour automatiquement ») :

| Moment | Qui s'en charge |
|---|---|
| À l'ouverture, et à la fermeture de la fenêtre | Le lanceur (`desktop/launcher.py`) |
| Entre deux runs | Le worker (`system/worker.py`) : le run en cours finit sur sa version, le suivant part avec la nouvelle |
| PATRICK ouvert, dix minutes sans page ni action, aucun run à finir (un run en pause ne compte pas) | Le serveur (`webapp/auto_update.py`) |

6. **Une seule installation à la fois** (`update.lock`), et aucun worker ne démarre pendant ce temps (`update_handover.json`).

## Garde-fous

- GitHub est interrogé au plus tous les quarts d'heure. Une version qui n'a pas pu s'installer n'est pas retentée en boucle.
- La tâche de nuit, une sauvegarde ou une synchronisation en cours retiennent le redémarrage automatique.
- Rien n'est arrêté pour une mise à jour qui serait reportée : version de Python et sauvegarde possible sont vérifiées avant.
- Une installation isolée (base ou réglages à part) ne se met jamais à jour seule : elle partage le code de la vraie.
- La page ouverte prévient, puis se recharge. Si quelque chose y a été saisi, elle garde la saisie et propose de recharger.

## Conséquences

- Un redémarrage entre deux runs coupe la passe de prédictions lancée par le serveur : elle recommence.
- `patrick worker` lancé à la main pendant qu'un autre tourne s'arrête en disant pourquoi.
- Le premier passage à cette version se fait avec l'ancien code : les nouvelles règles valent à partir du lancement suivant.
