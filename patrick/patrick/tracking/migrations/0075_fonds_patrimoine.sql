-- Lot « Fonds et patrimoine » de la vague 4 (2026-12-23), ajouts seulement :
--
-- 1. CO4 : `fund_request` retient la réponse donnée à chaque envoi d'ordre. Le navigateur joint une clé ; la même clé renvoyée (double clic,
--    nouvel essai après une coupure) redonne la réponse d'origine au lieu d'écrire un second ordre. État de ce PC, jamais partagé.
-- 2. QT1 : `fund_strategy.impact_coef`, coefficient de l'impact de marché (NULL : désactivé, frais inchangés).
-- 3. IM15 : `fund_strategy.study_json`, étude du laboratoire que le fonds suit chaque jour (NULL : fonds ordinaire).
-- 4. IM30 : `wealth_corporate_action`, opérations sur titres. Table à part : `wealth_movement.kind` porte une contrainte CHECK. Une suppression
--    laisse sa trace dans `wealth_deleted` sous le type 'movement', l'identifiant commençant par « ca_ ».
CREATE TABLE IF NOT EXISTS fund_request (
    strategy_id TEXT NOT NULL REFERENCES fund_strategy(strategy_id) ON DELETE CASCADE,
    request_key TEXT NOT NULL,
    digest TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (strategy_id, request_key)
);
ALTER TABLE fund_strategy ADD COLUMN impact_coef REAL;
ALTER TABLE fund_strategy ADD COLUMN study_json TEXT;
CREATE TABLE IF NOT EXISTS wealth_corporate_action (
    uid TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES wealth_account(account_id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('rename', 'merger', 'spinoff', 'split')),
    symbol TEXT NOT NULL,
    new_symbol TEXT,
    ratio REAL NOT NULL DEFAULT 1 CHECK (ratio > 0),
    cost_share REAL NOT NULL DEFAULT 0 CHECK (cost_share >= 0 AND cost_share <= 1),
    cash_per_share REAL NOT NULL DEFAULT 0 CHECK (cash_per_share >= 0),
    note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wealth_corporate_action_account ON wealth_corporate_action(account_id, ts);
