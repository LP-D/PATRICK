-- Lot 4 de la vague 4 (IM27, 2026-12-23) : étiquettes libres posées par l'utilisateur sur un run ML ou DL. Supprimées avec le run, elles voyagent avec lui entre les PC (`sync.merge.RUN_KEYED`).
CREATE TABLE IF NOT EXISTS run_tag (
    run_id TEXT NOT NULL REFERENCES run(run_id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (run_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_run_tag_tag ON run_tag(tag);

-- OP22 : `/runs` relisait la configuration des 5 470 jobs (33 Mo) pour trouver les runs RL. Mesuré sur une copie de la base : 400 ms -> 5 ms, ~50 Ko,
-- créé en 0,5 s. La condition doit rester mot pour mot celle de `rl.history.RL_JOB_SQL`, sinon SQLite ignore l'index.
CREATE INDEX IF NOT EXISTS idx_job_rl ON job(created_at) WHERE config_json LIKE '%"kind":"rl"%' AND phase != 'deleted';

-- OP22 : l'index léger de `/runs` (`run_queries.list_run_index`) relisait la configuration de chaque run (77 Mo) pour trois champs. Mesuré sur la
-- même copie : ~450 ms -> ~55 ms, 1,3 Mo, créé en 0,3 s. Les expressions doivent rester celles de la requête ; `json_valid` d'abord : une
-- configuration illisible donne NULL au lieu de faire échouer l'écriture du run.
CREATE INDEX IF NOT EXISTS idx_run_light ON run(started_at, run_id, target, horizon, status, finished_at, n_trials, error,
    CASE WHEN json_valid(config_json) THEN json_extract(config_json, '$.name') END,
    CASE WHEN json_valid(config_json) THEN json_extract(config_json, '$.validation.scheme') END,
    CASE WHEN json_valid(config_json) THEN json_extract(config_json, '$.models.algos') END) WHERE is_archived = 0;
