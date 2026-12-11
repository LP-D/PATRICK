-- Référence linéaire du duel (A35 des 200 idées, 2026-12-08) : à chaque duel, la configuration du challenger (mêmes variables, même N,
-- même échantillonneur) est rejouée sur le même holdout avec une régression logistique à filet élastique (`models/linear.py`, réglages
-- par défaut). Un champion à arbres qui ne bat pas cette logistique n'apporte rien. INFORMATIF : la règle de décision (ADR 0023) ne
-- change pas. `linear_score` : le score de la logistique sur le critère du duel ; `beats_linear` : 1 si le challenger la bat selon la
-- même règle que le duel, 0 sinon, NULL quand la mesure n'a pas pu être faite (challenger lui-même linéaire, holdout absent, panne).
ALTER TABLE duel_outcome ADD COLUMN linear_score REAL;
ALTER TABLE duel_outcome ADD COLUMN beats_linear INTEGER;
