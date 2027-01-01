# Contribuer à PATRICK

Règles de travail du dépôt, pour un humain comme pour un agent. L'organisation du code est dans [ARCHITECTURE.md](ARCHITECTURE.md),
la méthode statistique et ses preuves dans [METHODOLOGY.md](METHODOLOGY.md).

## Mettre en place

```bash
cd patrick
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[web,dev]"     # Linux : .venv/bin/python
git config core.hooksPath .githooks                      # garde-fous git, une fois par copie du dépôt
```

Toujours lancer le Python du venv de la copie où l'on travaille, depuis son dossier `patrick/`. Un `python` global peut pointer vers une autre
copie : `import patrick` chargerait alors le mauvais code, sans erreur. Un agent commence sa session par `patrick/scripts/check_env_sync.sh`, qui
vérifie la version du code et le chemin importé.

## Méthode

1. **Un défaut supposé reste une hypothèse tant qu'un test rouge ne l'a pas montré.** Le test est écrit et vu rouge avant le correctif, puis il
   doit échouer si l'on remet l'ancien code.
2. **Ne jamais deviner une cause** : mesurer, sur de vraies données quand c'est possible (en lecture seule).
3. **Un contournement dans un test ne corrige rien.** S'il cache un comportement, la cause reste un défaut ouvert.
4. **Une optimisation rend le même résultat au bit près**, ou l'écart est expliqué et mesuré.
5. **Pas de code gardé « au cas où ».** Ce qui n'a pas d'appelant est retiré ; git le garde. Les rares exceptions sont listées dans
   [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## Branches et pull requests

- Un chantier = une branche = une pull request vers `main`. Jamais de fusion locale poussée sur `main`.
- La CI part à l'ouverture d'une PR et à chaque envoi dessus ; une branche sans PR n'en a pas, une PR en conflit avec sa cible non plus. Un nouvel
  envoi annule le passage dépassé. Une PR de documents seuls (`docs/`, `idees/`, `README.md`) a une CI courte
  ([détail](ops/integration-continue.md)).
- Une fusion attend que toute la CI soit verte. La branche `stable`, que suit l'application installée, n'avance qu'à ce moment-là.
- Pendant une longue session, committer au plus tard toutes les 45 minutes ou tous les 5 fichiers modifiés. Un message `wip:` convient ; ces
  commits sont regroupés avant la pull request, jamais sur une branche déjà partagée.
- Un conflit se résout en comprenant les deux côtés, ou la fusion est abandonnée.
- Sorties lourdes d'une expérience (CSV, XLSX, modèles) : branche `results/<nom>`, jamais fusionnée.

## Tests

```bash
cd patrick
pytest -n 5            # suite rapide, en parallèle
pytest -m slow         # pipelines complets, vrais workers (environ 40 min)
pytest -m validity     # le protocole sur des marches aléatoires : protège-t-il vraiment ?
ruff check .
```

- Chaque test a sa base, ses caches et sa racine de données (`tests/conftest.py`). Aucun ne doit toucher `~/.patrick`.
- La suite lente ne tourne en entier que sur `main`, en trois tranches parallèles (`.github/scripts/slow_slices.py`). Un nouveau test `slow` rejoint
  la tranche `reste` sans rien déclarer ; `stable` n'avance que si les tranches réunies ont lancé exactement l'inventaire.
- `tests/webapp/test_page_budget.py` refuse une page plus lourde de 20 % que sa référence (HTML, éléments, scripts). Si c'est voulu :
  `PATRICK_UPDATE_BUDGET=1 pytest tests/webapp/test_page_budget.py`, puis le dire dans la PR.
- Le golden master du pipeline n'est comparé que dans l'environnement qui l'a produit : voir [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
- `validity` tourne chaque lundi sur GitHub (`validity.yml`). `PATRICK_WORLD_CACHE_DIR=<dossier>` garde les mondes déjà calculés.
- Les tests de mutation (`mutation.yml`, le 1er du mois) demandent Linux. Pour les lancer sans `gh`, pousser une branche `mutation-check/<nom>`.
  Une mutation qui survit est un comportement que les tests ne protègent pas, ou un mutant équivalent.

## Protocole statistique, pour tout modèle

- Walk-forward avec embargo à chaque frontière, y compris dans la validation interne d'Optuna et les découpes de l'empilement. La purge est une
  option, désactivée par défaut (effet mesuré négligeable).
- Données à leur date de publication : séries FRED par leurs premières versions (ALFRED).
- Sélection sur la moyenne des plis, jamais sur le meilleur ; holdout terminal jamais utilisé pour choisir les réglages.
- Diebold-Mariano unilatéral avec correction HLN : seul « le modèle fait mieux que sa référence » compte. La famille de Benjamini-Hochberg prend le
  test sur le Brier de P(hausse), le 0/1 en repli ([ADR 0036](adr/0036-dm-brier-dans-la-famille-bh.md)) ; cibles brutes et alpha forment deux familles.
- Chaque configuration entraînée compte dans le Sharpe déflaté.
- Une simulation porte sur un seul segment (test, holdout ou réel), jamais sur un mélange.
- **Aucune famille de modèles n'est exclue d'avance** ([ADR 0001](adr/0001-lever-linterdiction-du-deep-learning.md)) : réseaux, empilement et
  apprentissage par renforcement passent par les mêmes contrôles. Une option reste désactivée par défaut quand la mesure l'a donnée perdante
  (`config/defaults.py`) ; la permettre n'est pas l'activer.

## Ce qu'il ne faut pas casser

- **Empreinte du cache de variables** : les fichiers de `features/pool_cache._FEATURE_SOURCES` entrent dans la clé du cache. Y changer un seul
  commentaire invalide plus de 100 Go. Une variable sur option a sa propre empreinte (`features/option_code.py`), dont `REFERENCE` ne se met jamais à jour.
- **Chemins figés** : `patrick/pyproject.toml`, `patrick/scripts/`, `app/`, `patrick.cli`, `patrick.desktop`, et les classes de `models`, `features`,
  `validation`, `pipeline` et `rl`, enregistrées dans les fichiers de modèles.
- **La base pendant un run** : ni suppression en masse, ni `VACUUM`, ni nouvel index tant qu'un worker tourne.
- **`MODEL_N_JOBS = 1`** : `-1` multiplie les processus et fait varier la durée du réglage d'un facteur 20.

## Garde-fous git (dépôt public)

- `.gitignore` exclut `.env`, les bases SQLite, `runs/` et l'état des outils d'agent (`.claude/`, sauf `settings.json`). `test_repo_hygiene.py` le vérifie.
- `.claude/settings.json` soumet à approbation les outils avec lesquels un agent planifie une tâche, lui interdit les suppressions récursives, les
  pushs forcés et la lecture des `.env`, et lance Ruff après chaque modification (`patrick/scripts/agent_ruff_hook.py`).
- Le hook `pre-push` refuse de supprimer une branche ou de réécrire un historique publié, sauf sur `wip/`, `tmp/`, `golden-regen/` et
  `mutation-check/`. Passage exprès : `PATRICK_ALLOW_UNSAFE_PUSH=1 git push …`.
- `sh patrick/scripts/git_facts.sh` imprime branche, commit, avance et retard : de quoi vérifier le compte rendu d'un agent.
- Une donnée personnelle poussée reste dans l'historique public même après suppression du fichier.

## Documentation

Tout est dans `docs/`, et [index.md](index.md) liste chaque fichier. Une décision qui change la méthode, les données ou l'architecture a son ADR
([adr/README.md](adr/README.md)). Un document de suivi terminé passe dans `historique/` ; un document dont plus rien ne sert est supprimé.
`tests/repo/test_docs_links.py` refuse un lien mort ou un document absent de l'index.
