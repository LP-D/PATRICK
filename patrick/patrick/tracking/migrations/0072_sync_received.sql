-- Réception des runs au fil de l'eau (étape 2, conception du 2026-12-12) : lots `runs/<pc>/NNNNNN` du partage déjà rangés dans CETTE base.
-- Écrit dans la même transaction que la fin du lot, et dans la base plutôt que dans un fichier d'état : une base restaurée d'une sauvegarde
-- reçoit de nouveau ce qui lui manque, et un run supprimé ici après réception ne revient pas.
CREATE TABLE sync_received (
    pc TEXT NOT NULL,
    number INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    received_at TEXT NOT NULL DEFAULT (datetime('now')),
    runs INTEGER NOT NULL DEFAULT 0,
    champions INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (pc, number)
);

-- Champions annoncés par un autre PC dont le run n'est pas encore ici : chacun n'est annoncé qu'une fois, et son run peut n'arriver que par
-- la publication complète. Appliqués quand le run arrive, retirés quand le champion d'ici est au moins aussi récent.
CREATE TABLE sync_champion_pending (
    target TEXT NOT NULL,
    horizon INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    promoted_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    holdout_f1_dir REAL,
    PRIMARY KEY (target, horizon, run_id)
);
