-- p-value UNILATÉRALE « le modèle fait mieux que sa baseline » stockée à côté de la bilatérale (2026-12-06).
-- La p de `dm_result` est bilatérale et convertie à la lecture (`validation.diebold_mariano.one_sided_better_p`) : un lecteur qui oublie
-- la conversion fait passer un modèle significativement MOINS BON pour une découverte (bug corrigé le 2026-10-07). Même règle ici :
-- statistique négative (le modèle perd moins) -> p / 2, sinon 1 - p / 2 ; NULL quand la p bilatérale manque.
ALTER TABLE dm_result ADD COLUMN p_value_better REAL;
UPDATE dm_result SET p_value_better = CASE WHEN dm_stat IS NOT NULL AND dm_stat < 0 THEN p_value / 2.0 ELSE 1.0 - p_value / 2.0 END
    WHERE p_value IS NOT NULL;
