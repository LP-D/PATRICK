-- D9 des 200 idées (2026-12-08) : la matrice des Jaccard pli × pli de la sélection de variables (`selection/stability.py`), en
-- plus de leur moyenne : `{"folds": [1, 2, ...], "matrix": [[1.0, 0.4, ...], ...]}`. NULL pour les runs antérieurs.
ALTER TABLE run_feature_stability ADD COLUMN pairwise_json TEXT;
