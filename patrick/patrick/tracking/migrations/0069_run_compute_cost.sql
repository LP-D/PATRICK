-- D48 des 200 idées (2026-12-08) : coût de calcul d'un run (`core/compute_cost.py`), écrit à la fin du run.
-- `cpu_s` : temps CPU de l'invocation du pipeline (processus et enfants terminés), partagé par les horizons d'une même invocation.
-- `peak_rss_mb` : mémoire résidente de pointe du processus, en Mo. NULL pour les runs antérieurs.
ALTER TABLE run ADD COLUMN cpu_s REAL;
ALTER TABLE run ADD COLUMN peak_rss_mb REAL;
