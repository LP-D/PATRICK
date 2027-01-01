# Application de bureau PATRICK

PATRICK s'utilise comme une application : une icône, un double-clic, une fenêtre. Le lanceur
(`python -m patrick.desktop`, code dans `patrick/patrick/desktop/`) se charge de tout le reste.
Mode d'emploi pour l'utilisateur : [`app/LISEZMOI.txt`](../../app/LISEZMOI.txt).

## Ce que fait un double-clic

| Étape | Réglage qui la désactive | Détail |
|---|---|---|
| 1. Mise à jour | `auto_update` | `git fetch` + avance rapide sur `origin/stable` (le dernier commit de `main` dont toute la CI est verte, avancé par le job `promote` de `tests.yml` ; tant que `stable` n'existe pas, rien n'est installé), sauvegarde de la base avant (sautée si une copie complète date de moins de 24 h), réinstallation des composants seulement si `patrick/pyproject.toml` ou, sous Windows avec Python 3.12, le verrou `patrick/constraints-windows-py312.txt` a changé, retour en arrière si pip échoue. Ignorée si le dossier n'est pas sur `main` ou a des modifications locales. Si un run se calcule, elle est programmée à la fin de ce run ; un worker en pause ou sans travail est arrêté puis relancé (ADR 0040). Si le code a changé, le lanceur se relance avec le nouveau code. |
| 2. Assistant | — (une seule fois) | Si aucun choix n'a été fait (`setup_done`) et qu'aucun dossier n'est réglé : fenêtre « Où sont tes données partagées ? » (dossier OneDrive détecté / Parcourir / ce PC seul / plus tard). Une installation déjà réglée n'est pas interrogée. |
| 3. Fusion | `sync_on_start`, ou aucun dossier | `patrick sync auto --only pull` (serveur fermé, voir [partage entre PC](partage-entre-pc.md)). Une erreur n'empêche jamais l'ouverture. |
| 4. Serveur | — | `python -m patrick.cli serve --port <port>` sans console; attend qu'il réponde (120 s max). |
| 5. Fenêtre | `app_window` | Chrome ou Edge en « mode application » (`--app`, profil dédié `~/.patrick/app-profile-stable`); sinon navigateur par défaut (le serveur reste alors actif jusqu'à « Arrêter PATRICK »). |
| 6. Fermeture | `auto_update`, `sync_on_close` | Fenêtre fermée (3 contrôles vides de 3 s) : le serveur s'arrête, un worker en pause ou sans travail aussi (le run garde sa pause), puis la mise à jour et `patrick sync auto --only push` passent en arrière-plan (`after-close`). Un run qui se calcule continue ; une notification Windows le dit. |

Un deuxième double-clic ouvre seulement une fenêtre de plus (verrou `~/.patrick/launcher.lock`).

## Arrêter PATRICK

Raccourci du menu Démarrer, ou `python -m patrick.desktop stop` (`--keep-run` laisse finir un run qui se calcule). Arrête le lanceur, la
fenêtre, les serveurs puis les workers de cette installation. Si un run se calcule, le raccourci demande d'abord : tout arrêter (il reprendra
où il en était), le laisser finir, ou annuler. Une synchronisation ou la tâche de nuit finissent seules : le message le dit.

## Mise à jour automatique

Réglage `auto_update`. Une version validée (`origin/stable`) s'installe à l'ouverture, à la fermeture, entre deux runs (le worker s'arrête,
l'assistant de relance met à jour, la file repart avec le nouveau code), et quand PATRICK reste ouvert dix minutes sans page ni action et sans
run à finir. GitHub est interrogé au plus tous les quarts d'heure. Retenue tant que la tâche de nuit, une sauvegarde ou une synchronisation
tourne. La page ouverte prévient puis se recharge, sauf si une saisie est en cours. Détails et raisons : ADR 0040.

| Variable d'environnement | Effet |
|---|---|
| `PATRICK_AUTO_UPDATE=0` | aucun redémarrage automatique (posée par les tests) |
| `PATRICK_AUTO_UPDATE=1` | redémarrage automatique même sur une installation isolée (essais) |

## Réglages (`/reglages`, engrenage en haut à droite)

Tout est enregistré dans `~/.patrick/settings.json` (même fichier que les réglages de performance) :

| Clé | Défaut | Effet |
|---|---|---|
| `sync_folder` | absente | dossier partagé; absente = ce PC travaille seul |
| `sync_wealth_reference` | `false` | ne sert plus qu'une fois, au passage à la fusion du patrimoine (ADR 0031) |
| `sync_phone` | `false` | résumé horaire de ce PC pour le widget iPhone ([partage](partage-entre-pc.md)) |
| `setup_done` | `false` | l'assistant a été traité |
| `auto_update` | `true` | installe les nouvelles versions sans rien demander (démarrage, fermeture, entre deux runs, PATRICK inutilisé) |
| `sync_on_start` / `sync_on_close` | `true` | fusion au démarrage / publication à la fermeture |
| `app_window` | `true` | fenêtre dédiée plutôt que le navigateur par défaut |
| `port` | `8000` | port local du serveur (effet au prochain démarrage) |

Changer ou retirer le dossier partagé ne touche jamais au dossier lui-même; l'état d'échange
(`sync_state.json`) est oublié, et la tâche planifiée `PATRICK-Sync` supprimée quand on choisit « ne plus partager ».
Les boutons « Synchroniser maintenant » et « Mettre à jour maintenant » lancent un assistant détaché
(`python -m patrick.desktop relaunch`) : il arrête le serveur, met à jour / fusionne, relance le serveur, et la page
(qui reste ouverte) se recharge toute seule. Si un run se calcule, la mise à jour propose « à la fin du run » ou « maintenant » ; la
synchronisation, elle, est refusée tant qu'un worker vit.

Sécurité : TOUTES les routes de l'application passent par `webapp/security.LocalGuardMiddleware` : l'en-tête `Host`
doit être local (contre le « DNS rebinding » : un site hostile ne peut pas lire les réponses, patrimoine inclus), et
toute écriture (ou lecture d'API `/api/`) dont l'`Origin` / `Sec-Fetch-Site` désigne un autre site est refusée en 403
(contre le CSRF : une page web ouverte dans le navigateur ne peut ni lancer un run, ni passer un ordre, ni changer un
réglage). `curl` et les scripts, qui n'envoient pas ces en-têtes, passent. `PATRICK_EXTRA_HOSTS` déclare d'autres noms
d'hôte (reverse proxy). Tests : `tests/webapp/test_webapp_csrf.py` (chaque route d'écriture de l'application y est essayée
depuis un autre site : une route ajoutée demain est couverte sans y penser).

## Installer sur un autre PC

`app\Installer.bat` (ou `irm …/app/Installer.ps1 | iex`, voir le README) : installe Git et Python via winget si
besoin, clone le dépôt dans `%USERPROFILE%\PATRICK-stable`, crée `patrick\.venv`, installe les composants,
crée les raccourcis et la sauvegarde quotidienne (`PATRICK-SauvegardeBase`, 23h30), puis ouvre PATRICK.
Chaque sauvegarde est une copie complète de la base (des dizaines de Go) : on ne garde que les **2 plus récentes copies complètes**
(`--keep`, `0` désactive le plafond) en plus de la rétention de 30 jours ; une copie interrompue (`.part`, ou fichier plus court que son
en-tête ne l'annonce) ne compte pas et est supprimée au bout d'une heure.
Relançable sans risque. Les données (`~/.patrick`) ne sont jamais touchées.

Sur le 2e PC, choisir le **même** dossier partagé que sur le premier. Le patrimoine des deux PC est fusionné, sans PC de référence
([ADR 0031](../adr/0031-patrimoine-fusionne-sans-pc-de-reference.md)). Un seul PC pilote les fonds
([ADR 0048](../adr/0048-un-seul-pc-pilote-les-fonds.md)).

## Fichiers et journaux

| Fichier (`~/.patrick/`) | Contenu |
|---|---|
| `logs/launcher.log` | mises à jour, assistant, fermeture |
| `logs/serve-stable.log(.err)` | sortie du serveur |
| `logs/sync.log` | synchronisations (démarrage, fermeture, tâche horaire) |
| `logs/relaunch.log`, `relaunch.json` | relance demandée depuis Réglages ou entre deux runs (journal, avancement) |
| `last_launch.json` | résultat de la dernière mise à jour / fusion au démarrage (affiché dans Réglages) |
| `update_state.json` | dernière vérification, dernière mise à jour, dernière version qui n'a pas pu s'installer |
| `patrick.db.worker.lock` | tenu par le worker en place (à côté de la base) : un second s'arrête aussitôt |

## Développement

- Le lanceur n'importe que la bibliothèque standard, `psutil` et `patrick.core.settings/sync` : `import patrick` ne charge
  que la version (`patrick/__init__.py` n'importe ni pandas ni aucun module), ce qui garde le démarrage rapide.
- Tests : `tests/desktop/`, `tests/webapp/test_settings_routes.py`, `tests/repo/test_package_lazy_import.py`.
  La fixture `fake_task` (conftest) remplace la tâche planifiée Windows : un test ne doit jamais toucher la vraie.
- Essai à blanc d'un lanceur complet sans toucher à ses vraies données : définir `PATRICK_SETTINGS_PATH`,
  `PATRICK_DB_PATH`, `PATRICK_STORE_ROOT` et `PATRICK_CACHE_ROOT` vers un dossier temporaire, puis
  `python -m patrick.desktop launch --no-update`.
