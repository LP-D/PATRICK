-- Les 4 probabilités de classes d'une prédiction (I3 des 200 idées, 2026-12-08), dans l'ordre 0..3 (forte baisse, baisse, hausse,
-- forte hausse), colonnes absentes du modèle à 0 (`validation/metrics.py::align_proba`). Jusqu'ici seules la confiance de la classe
-- prédite (`y_proba`) et P(hausse) (`p_up`) étaient gardées : ni RPS, ni log-loss, ni ensembles conformes par classe (Mondrian,
-- `validation/conformal.py::class_sets`) ne pouvaient se recalculer après coup. Écrites pour le holdout, les plis de test de l'essai
-- réglé et les prédictions réelles ; PAS pour les prédictions de scan (des millions de lignes, archivées en parquet). NULL ailleurs et
-- pour les lignes antérieures. Probabilités brutes du modèle évalué (calibrées quand le run calibre), comme `p_up`.
ALTER TABLE prediction ADD COLUMN p_cls0 REAL;
ALTER TABLE prediction ADD COLUMN p_cls1 REAL;
ALTER TABLE prediction ADD COLUMN p_cls2 REAL;
ALTER TABLE prediction ADD COLUMN p_cls3 REAL;
