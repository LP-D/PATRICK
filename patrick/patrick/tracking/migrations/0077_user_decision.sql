-- Journal des décisions humaines (2026-12-27) : ce que l'utilisateur a décidé face à un signal, écrit AVANT la séance qui le jugera.
-- Append-only et chaîné comme `prediction_journal` (0040) ; les déclencheurs sont posés à l'usage (`tracking/decisions.py`), car le découpeur de
-- migrations coupe sur le point-virgule. L'issue n'est pas stockée : elle se recalcule depuis les cours publics.
CREATE TABLE IF NOT EXISTS user_decision (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL,
    target TEXT NOT NULL,
    horizon INTEGER NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('up', 'down', 'none')),
    confidence REAL,
    reason TEXT NOT NULL,
    trial_id INTEGER,
    model_signal_date TEXT,
    model_side TEXT,
    model_p_up REAL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL UNIQUE
);
