-- Registre d'accès au holdout : deux finalités de plus (ADR 0005, KNOWN_ISSUES « Duel champion / challenger »).
--
-- 'simulation' : le simulateur (`simulate/engine.py::simulate`) relit les prédictions holdout déjà stockées. Il ne réentraîne
-- rien, mais chaque simulation sur le segment holdout est une lecture de plus : des règles de position essayées l'une après
-- l'autre sur le holdout font une sélection à la main. Une ligne par simulation du segment holdout.
-- 'champion_duel_reuse' : le duel juge le challenger de l'horizon principal sur l'évaluation `final_eval` déjà faite par le run
-- (`champion_duel._duel_one`, `known_eval`). Aucune nouvelle lecture des données, mais la même lecture sert alors à CHOISIR :
-- elle compte dans `selecting`. Ligne distincte pour que le total des lectures reste lisible (`final_eval` + réemploi).
--
-- SQLite ne modifie pas une contrainte CHECK : la table est reconstruite, lignes et identifiants conservés.
CREATE TABLE holdout_access_new (
    access_id INTEGER PRIMARY KEY AUTOINCREMENT,
    accessed_at TEXT NOT NULL DEFAULT (datetime('now')),
    target TEXT NOT NULL,
    horizon INTEGER NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('final_eval', 'diagnostic',
                                             'champion_duel_challenger', 'champion_duel_champion',
                                             'champion_duel_reuse', 'simulation')),
    run_id TEXT,
    holdout_start TEXT,
    holdout_end TEXT,
    n_rows INTEGER,
    detail TEXT
);
INSERT INTO holdout_access_new (access_id, accessed_at, target, horizon, purpose, run_id, holdout_start, holdout_end, n_rows, detail)
    SELECT access_id, accessed_at, target, horizon, purpose, run_id, holdout_start, holdout_end, n_rows, detail FROM holdout_access;
DROP TABLE holdout_access;
ALTER TABLE holdout_access_new RENAME TO holdout_access;
CREATE INDEX IF NOT EXISTS idx_holdout_access_target_horizon ON holdout_access(target, horizon);
