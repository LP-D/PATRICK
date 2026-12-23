-- ADR 0050 (2026-12-22) : chaque modèle est calculé une fois après chaque clôture de son marché. `through` est la dernière séance close dont
-- il a écrit le signal, à sa dernière prédiction réussie ; tant qu'aucune séance plus récente n'est close, une autre passe (application, tâche
-- de nuit) le saute. Pas de ligne = à calculer. État d'exécution de ce PC, jamais partagé : sans clé étrangère vers `run`, comme `live_failure`.
CREATE TABLE live_computed (
    run_id TEXT PRIMARY KEY,
    through TEXT NOT NULL,
    computed_at TEXT NOT NULL DEFAULT (datetime('now'))
);
