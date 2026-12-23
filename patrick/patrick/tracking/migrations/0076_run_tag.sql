-- Lot 4 de la vague 4 (IM27, 2026-12-23) : étiquettes libres posées par l'utilisateur sur un run ML ou DL. Supprimées avec le run, elles voyagent avec lui entre les PC (`sync.merge.RUN_KEYED`).
CREATE TABLE IF NOT EXISTS run_tag (
    run_id TEXT NOT NULL REFERENCES run(run_id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (run_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_run_tag_tag ON run_tag(tag);
