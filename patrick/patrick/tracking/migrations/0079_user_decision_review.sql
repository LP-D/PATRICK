-- Relecture d'une décision échue (DN8, 2027-01-01) : ce que l'utilisateur en a appris, sans toucher à la ligne figée de `user_decision`.
-- Append-only et chaînée de la même façon. Les déclencheurs sont posés à l'usage (`tracking/decisions.py`).
CREATE TABLE IF NOT EXISTS user_decision_review (
    review_id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL,
    written_at TEXT NOT NULL,
    lesson TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL UNIQUE
);
