"""CHANTIER (feature/equity-asset-class, suite) -- controle, a la SOUMISSION
du formulaire `/launch` et du CLI, de la regle d'anciennete minimale
d'historique (`data/ingest.py::ingest`, `config.schema.DataQualityConfig.
min_history_years`) -- AVANT de lancer l'ingestion, uniquement quand
l'historique de la cible est deja connu localement (`data/store.py`).

Meme philosophie que `validation/feasibility.py` : lecture EXCLUSIVE du data
lake local (jamais de reseau), et `feasible=True, source="unknown"` pour une
cible jamais mise en cache -- une cible jamais verifiee n'est pas presumee en
echec (voir ce module pour la justification complete de ce principe)."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from patrick.data.store import DataStore


@dataclass(frozen=True)
class HistoryLengthResult:
    symbol: str
    feasible: bool
    min_history_years: int
    earliest: str | None  # None si jamais mis en cache
    source: str  # "store" | "unknown"
    reason: str


def check_min_history(symbol: str, min_history_years: int,
                       store: DataStore | None = None) -> HistoryLengthResult:
    store = store or DataStore()
    cache_key = f"raw_{symbol}"

    if not store.exists(cache_key):
        return HistoryLengthResult(
            symbol=symbol, feasible=True, min_history_years=min_history_years,
            earliest=None, source="unknown",
            reason=(f"Historique non encore mis en cache pour {symbol} "
                    "-- anciennete non verifiee avant lancement."),
        )

    span = store.history_span(cache_key)           # index du magasin : pas de lecture du parquet
    earliest = span[1] if span and span[1] is not None else pd.Timestamp.today()
    threshold = pd.Timestamp.today() - pd.Timedelta(days=min_history_years * 365.25)
    feasible = earliest <= threshold

    if feasible:
        reason = f"Historique suffisant pour {symbol} : disponible depuis {earliest.date()}."
    else:
        reason = (f"Historique insuffisant pour {symbol} : disponible depuis {earliest.date()}, "
                   f"{min_history_years} ans requis (seuil {threshold.date()}).")
    return HistoryLengthResult(
        symbol=symbol, feasible=feasible, min_history_years=min_history_years,
        earliest=str(earliest.date()), source="store", reason=reason,
    )


# ------------------------------------------------------------------------------------- I39 : longueur minimale de backtest
EULER_GAMMA = 0.5772156649015329
MINBTL_TARGET_SHARPE = 1.0


def expected_max_normal(n_trials: int) -> float:
    """Espérance approchée du maximum de `n_trials` lois normales centrées réduites indépendantes (Bailey et López de Prado) :
    `(1 - γ) Φ⁻¹(1 - 1/N) + γ Φ⁻¹(1 - 1/(N e))`. 0 pour un seul essai."""
    import math

    from scipy.stats import norm

    n = max(int(n_trials), 1)
    if n == 1:
        return 0.0
    return float((1 - EULER_GAMMA) * norm.ppf(1 - 1 / n) + EULER_GAMMA * norm.ppf(1 - 1 / (n * math.e)))


def minimum_backtest_length(n_trials: int, target_sharpe: float = MINBTL_TARGET_SHARPE) -> float:
    """I39 (200 idées, 2026-12-08) : Minimum Backtest Length de Bailey, Borwein, López de Prado et Zhu (2014), en années. Avec `N`
    configurations essayées SANS aucun talent, le meilleur Sharpe annualisé mesuré sur `y` années vaut en moyenne `E[max_N] / √y` ;
    pour qu'il reste sous `target_sharpe`, il faut au moins `(E[max_N] / target_sharpe)²` années de backtest. En deçà, un Sharpe de
    `target_sharpe` est ce que le hasard seul donne au meilleur des N essais."""
    if target_sharpe <= 0:
        raise ValueError("target_sharpe must be > 0")
    return round((expected_max_normal(n_trials) / float(target_sharpe)) ** 2, 2)
