"""PATRICK. Ce module ne doit rien importer de lourd : le lanceur de bureau (`patrick.desktop`) l'importe à chaque démarrage, et pandas
prendrait à lui seul environ 1,7 s (`tests/repo/test_package_lazy_import.py` le vérifie)."""

__version__ = "0.1.0"
