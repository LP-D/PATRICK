-- I35, décision du 2026-12-11 : une ombre nettement meilleure en réel est promue (`champions.promote_ahead_shadows`). Sa référence de
-- dérive (écrite par son export, puis rendue au champion quand elle est passée en ombre) est gardée ici pour lui être rendue à la
-- promotion : `[[feature, reference_json, computed_at], ...]`. NULL pour les ombres d'avant : la cellule promue n'a alors plus de
-- référence jusqu'à son prochain run (jamais celle de l'ancien champion).
ALTER TABLE shadow_challenger ADD COLUMN drift_reference_json TEXT;
