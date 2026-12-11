# NEXT_STEPS — suite de l'optimisation des runs

Sprint 1 (mesure + non-régression) : fait, voir `benchmarks/benchmark_reference.md`.
Commande de comparaison avant/après : `python -m patrick.benchmark run` puis
`python -m patrick.benchmark compare benchmarks/baseline/walkforward <nouveau_dossier>`
(digests identiques attendus pour toute optimisation **exacte**).

## Sprint 2 — optimisations exactes

**Étape 1 faite** : pools paramétriques parallèles (`features/parametric_parallel.py`, activé par `PATRICK_PARAMETRIC_JOBS=N`, défaut 1 = code d'origine).
Mesuré (walk-forward, même machine, threads BLAS=4, jobs=2) : 559 s -> 479 s (-14 %), paramétriques 155 s -> 81 s (-48 %), CPU 853 s -> 632 s ;
digests des artefacts et compteurs **identiques** à la baseline (`benchmarks/sprint2_parametric_jobs2/`). Coût : pic RSS 525 Mo -> 1002 Mo.
Réglable depuis l'interface (page « Lancer » > Performance, `settings.json` du dossier maison — voir `patrick/core/paths.py` —, relu à chaque run ; la variable d'environnement prime).
Non fait : défaut jobs>1, CPCV (un seul pool paramétrique : gain attendu faible), jobs=3/4 (nécessite de fixer les threads BLAS : comparer à part).

**Étape 2 faite (non chronométrée)** : sélection SHAP + fits du scan (walk-forward et CPCV) en parallèle (`pipeline/parallel.py`, `PATRICK_SCAN_JOBS` ou page Lancer).
Exactitude vérifiée : artefacts identiques à la baseline sur le benchmark de référence walk-forward (jobs=4) et sur le profil tiny (walk-forward + CPCV).
Gain de durée NON mesuré proprement : le run GSPC de l'utilisateur tournait en parallèle et saturait la machine (mesure à 1538 s, toutes phases ralenties, donc inutilisable). À refaire sur machine au repos.
Optuna parallélisé le 2026-12-09 (A1 des 200 idées, `PATRICK_TUNING_JOBS`, défaut 1) : artefacts identiques sur le profil tiny à deux études.
Reste à paralléliser : holdout_diagnostic, export_models.
À chronométrer machine au repos (A2, A5) : `python -m patrick.benchmark run` avec `PATRICK_SCAN_JOBS=1/2/4`, puis `PATRICK_PARAMETRIC_JOBS=2/3/4`
avec `OMP_NUM_THREADS` fixé, chaque fois suivi de `compare benchmarks/baseline/walkforward` (digests identiques exigés).

Proposition initiale des étapes (la 1 est faite) :

Critère commun : digests de `benchmarks/baseline/{walkforward,cpcv}` identiques, compteurs en baisse.
Ordre proposé (par gain attendu, hypothèses à confirmer) :

1. **Pools paramétriques par fold** (≈ 32 % WF, ≈ 7 % CPCV) : construction parallélisée de façon déterministe par (ticker, modèle, fold), avec `fit_end_idx`/`test_end_idx` inchangés, nombre de threads BLAS/OpenMP contrôlé, configuration résolue passée complète aux workers ; clé de cache = celle de `pool_cache` (aucun `id()`).
2. **Sélection SHAP** (≈ 28 % WF, ≈ 48 % CPCV) : le cache SQLite existant ne couvre que les répétitions exactes (40/70 en WF). Piste exacte : calculer le classement une fois par (données d'entraînement, graine) et en déduire les N de la grille (seulement si `select_features` est un préfixe du même classement : à vérifier par test, sinon méthodologique).
   **Fait le 2026-11-24 (exact)** : le pilote et les valeurs SHAP ne dépendent pas de N ; `selection.shap_select.shap_order` calcule le classement complet une fois par jeu d'entraînement et chaque N en prend le début (`engine._SHAP_ORDERS`, aussi en parallèle). Sélections identiques à l'ancien calcul (test `tests/pipeline/test_shap_order_once.py`).
3. **`holdout_diagnostic` / `final_holdout` / tuning** : réutiliser les `FoldData` déjà préparés (PreparedFoldCache en mémoire, clé = (horizon, fold, régime, config)). Gain direct faible (≈ 2 s de temps propre pour `prepare`) mais évite de reconstruire/re-normaliser ; à faire APRÈS le point 1.
4. **Batching SQLite** : 1150 commits ≈ 3 s → gain négligeable à cette échelle, à reconsidérer sur un run réel.
5. **Cache de téléchargement** : non mesuré au Sprint 1 (données synthétiques hors ligne) ; à mesurer sur un vrai run avant toute décision.
   **Mesuré le 2026-11-24** sur les journaux de 20 workers réels (588 ingestions) : 93 % des snapshots viennent du cache, 1 % du cache local (lignes manquantes seulement), 6 % sont téléchargés (médiane 43 s, 90e centile 354 s, 0,82 h en tout). Le cache fonctionne : le téléchargement n'est pas un goulot, rien à optimiser ici.

## Idées hors Sprint 2 (méthodologiques, ne pas mélanger)

- Cheap screening / Top-K / budget Optuna réduit / profils FAST-STANDARD-FULL : changent le champion, à comparer à l'ancienne méthode.
- Élagage Optuna plus agressif : 39/80 essais déjà élagués.
- Réduction du nombre de sélections CPCV (60 distinctes) : méthodologique.

## Anomalies notées (à traiter séparément)

- (réglé le 2026-12-08 pour les runs neufs, C18 des 200 idées) `config_hash` ne dépend plus de `output.dir` (`output.dir_in_hash` faux pour un run neuf) ; un run enregistré garde son hachage. La base Optuna (`<output.dir>/optuna.db`) reste dans le dossier du run : reprendre ailleurs demande de la déplacer avec lui.
- `SelectionCache` (SQLite) et `pool_cache` (disque) existent déjà : les « futurs caches » du brief doivent en tenir compte plutôt que les recréer.
