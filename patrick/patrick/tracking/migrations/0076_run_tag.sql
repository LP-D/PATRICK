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
