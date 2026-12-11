-- Paquet 8 des 200 idées (2026-12-08) : dérive et réel.
-- A29 : seuil de PSI propre à chaque variable (quantile 95 % des PSI de fenêtres de même longueur de son passé, `validation/drift.py::
-- psi_null_threshold`) ; NULL pour les mesures d'avant, relues avec le seuil commun 0,25.
ALTER TABLE drift_psi_history ADD COLUMN threshold REAL;
-- I22 : dernière recherche de rupture de la volatilité de la cible (Bai et Perron sur la moyenne hebdomadaire des |rendements|), une
-- ligne par cellule. `after_training` : la dernière rupture tombe après la date d'entraînement du modèle de la cellule.
CREATE TABLE drift_break (
    symbol TEXT NOT NULL,
    horizon INTEGER NOT NULL,
    computed_at TEXT NOT NULL DEFAULT (datetime('now')),
    trained_until TEXT,
    break_date TEXT,
    after_training INTEGER NOT NULL DEFAULT 0,
    level_before REAL,
    level_after REAL,
    n_breaks INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (symbol, horizon)
);
-- I24 : score d'extrapolation du signal (part des lignes d'entraînement plus proches du centre que lui, distance de Mahalanobis sur
-- les variables du modèle) ; I48 : ensemble conforme de direction du signal ('up', 'down', 'both' = pas d'avis, 'none').
ALTER TABLE prediction ADD COLUMN live_extrapolation REAL;
ALTER TABLE prediction ADD COLUMN live_conformal TEXT;
-- I35 : challenger en ombre. Un challenger battu de peu reste en base (run au statut 'shadow', invisible des listes de runs 'done'),
-- prédit chaque jour (`split = 'shadow'`) sans jamais décider, et se compare au champion sur des données postérieures au duel.
CREATE TABLE shadow_challenger (
    target TEXT NOT NULL,
    horizon INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    trial_id INTEGER NOT NULL,
    champion_run_id TEXT,
    since TEXT NOT NULL DEFAULT (datetime('now')),
    criterion TEXT,
    score_gap REAL,
    PRIMARY KEY (target, horizon)
);
