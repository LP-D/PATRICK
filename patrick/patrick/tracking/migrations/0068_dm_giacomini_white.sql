-- I6 des 200 idées (2026-12-08) : test d'aptitude prédictive conditionnelle de Giacomini et White à côté du Diebold-Mariano
-- (`validation/giacomini_white.py`), sur les mêmes pertes. NULL pour les résultats antérieurs ou non testables.
-- `gw_slope` : coefficient de la moyenne des écarts de perte passés (> 0 : un avantage récent tend à durer).
ALTER TABLE dm_result ADD COLUMN gw_stat REAL;
ALTER TABLE dm_result ADD COLUMN gw_p_value REAL;
ALTER TABLE dm_result ADD COLUMN gw_slope REAL;
