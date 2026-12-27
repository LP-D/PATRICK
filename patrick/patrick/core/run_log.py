"""Journal des calculs (`pipeline/`, `data/ingest.py`) : les lignes que `print` écrivait, avec un niveau.

Le texte sort tel quel sur la sortie standard, là où le journal du worker et celui de la nuit le lisent déjà : ni date ni préfixe ajoutés. Chaque
ligne est écrite tout de suite ; `print` les gardait en mémoire quand la sortie est un fichier. `PATRICK_RUN_LOG_LEVEL=WARNING` ne garde que les
avertissements. Pas de remontée vers le journal général : la passe de nuit, qui le règle sur la sortie standard, écrirait chaque ligne deux fois.
"""
from __future__ import annotations

import logging
import os

ENV_LEVEL = "PATRICK_RUN_LOG_LEVEL"
_NAME = "patrick.run"


class _Stdout(logging.Handler):
    """Écrit sur la sortie standard du moment (un test ou un appelant peut l'avoir remplacée depuis)."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            print(self.format(record), flush=True)
        except Exception:  # noqa: BLE001 -- contrat de logging.Handler : une ligne perdue n'arrête jamais un calcul
            self.handleError(record)


def run_logger() -> logging.Logger:
    log = logging.getLogger(_NAME)
    if not any(isinstance(h, _Stdout) for h in log.handlers):
        log.addHandler(_Stdout())
        log.propagate = False
        level = logging.getLevelName(os.environ.get(ENV_LEVEL, "INFO").upper())
        log.setLevel(level if isinstance(level, int) else logging.INFO)
    return log

