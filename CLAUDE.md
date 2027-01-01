# PATRICK

Recherche ML sur séries financières (direction d'un actif en 4 classes) et application web locale FastAPI + Jinja2. Le but est de dire
honnêtement si un signal survit à la validation : un « non » bien établi est un résultat réussi. Dépôt public, en français.

## Où chercher (lire la section utile, pas tout le document)

- Rôle de chaque paquet, base, web : `docs/ARCHITECTURE.md` (table des matières en tête, paquets au §3).
- Règles de travail et protocole statistique : `docs/CONTRIBUTING.md`. Preuves : `docs/METHODOLOGY.md`.
- Limites connues, à consulter avant de déclarer un défaut : `docs/KNOWN_ISSUES.md`. Décisions : `docs/adr/`.
- Interface : `docs/design/MASTER.md`. Commandes : `docs/COMMANDES.md`.

## Deux racines

La racine git contient `docs/`, `app/` et `patrick/`. Le paquet Python est dans `patrick/` (`pyproject.toml`, `tests/`, `scripts/`), son code
dans `patrick/patrick/`. Toutes les commandes Python se lancent depuis `patrick/`.

Un `python` global peut importer une autre copie du dépôt sans erreur. Utiliser le venv de la copie courante s'il existe, sinon
`python -m pytest` depuis `patrick/`. En début de session : `sh patrick/scripts/check_env_sync.sh`.

## Commandes

    python -m pytest tests/<domaine> -q     # pendant le travail : seulement le domaine touché
    python -m pytest -n 5 -q                # suite rapide (longue), avant une pull request
    python -m pytest -m slow                # pipelines complets, environ 40 min
    ruff check .                            # bloquant en CI

Un hook lance déjà Ruff sur chaque fichier Python modifié.

## Méthode

- Test rouge d'abord, puis correctif. Ne jamais deviner une cause : mesurer.
- Une optimisation rend le même résultat au bit près, ou l'écart est expliqué et mesuré.
- Une logique, un endroit : regarder `core/` avant d'écrire une aide. Pas de code gardé « au cas où ».
- Un chantier = une branche = une pull request vers `main`. Jamais de fusion locale poussée sur `main`.
- Tout nouveau document de `docs/` est listé dans `docs/index.md` (un test le vérifie).

## À ne pas casser

- **Fuites de données** : embargo à chaque frontière, données à leur date de publication, holdout jamais utilisé pour choisir.
- **Cache de variables** : modifier un fichier de `features/pool_cache._FEATURE_SOURCES`, même un commentaire, invalide plus de 100 Go.
- **Chemins figés** : `patrick/pyproject.toml`, `patrick/scripts/`, `app/`, `patrick.cli`, `patrick.desktop`, et les classes de `models`,
  `features`, `validation`, `pipeline` et `rl` (enregistrées dans les modèles sauvegardés).
- **Base `~/.patrick/patrick.db`** : réelle et partagée entre tous les worktrees. Les tests ne la touchent jamais (`PATRICK_DB_PATH`). Pendant un
  run : ni suppression en masse, ni `VACUUM`, ni nouvel index.
- **Table `prediction`** (environ 12 millions de lignes) : pas de `ROW_NUMBER()` ni de `PARTITION BY` ; résoudre d'abord les `trial_id`.
- **`MODEL_N_JOBS = 1`** : jamais `-1`.
