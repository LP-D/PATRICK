-- Lot I des 300 idées (2026-12-23), deux ajouts sans rapport regroupés en une migration :
--
-- 1. OP19 : `run` se lit par `config_hash` (les runs frères d'un même lancement) une fois par cible dans l'avis de lancement. Sans index, la
--    table entière était relue à chaque fois (0,15 s, 82 % du calcul), sa colonne `config_json` pesant plusieurs Ko par ligne.
-- 2. IM26 : un job peut en attendre un autre. Une ligne = « `job_id` ne part qu'une fois `parent_id` terminé avec succès ». État d'exécution
--    de ce PC, jamais partagé ; sans clé étrangère, car un job retiré de la file voit sa ligne supprimée (`tracking/jobs.py` s'en charge).
CREATE INDEX IF NOT EXISTS idx_run_config_hash ON run(config_hash, status);

CREATE TABLE IF NOT EXISTS job_dependency (
    job_id TEXT NOT NULL,
    parent_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (job_id, parent_id)
);
CREATE INDEX IF NOT EXISTS idx_job_dependency_parent ON job_dependency(parent_id);
