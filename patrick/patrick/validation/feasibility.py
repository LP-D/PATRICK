"""Walk-forward feasibility of a (ticker, horizon) combination -- Phase 1
(feature/expanded-horizons). This is the ONE hard technical gate of that
phase: PATRICK is otherwise an exploratory research platform that exposes
options with a warning rather than blocking them by default (see
`config/defaults.py`/`webapp/forms.py` docstrings for that general stance),
but a run launched on an infeasible combination here either crashes or
produces statistically empty walk-forward folds -- not something a warning
can make safe to ignore, so it stays a hard block (`check_feasibility`/
`is_feasible` below), never just a warning.

Derivation (see `validation/walkforward.py::build_fold_cuts` and
`validation/embargo.py::embargo_mask`, both already parametrized by horizon
and audited separately from this module): the available history (`n_obs`
observations) is split into `n_wf_folds` walk-forward TEST segments, the
first (and smallest -- the last absorbs the remainder of the integer
division) sized

    test_span = (n_obs - int(n_obs * min_train_frac)) // n_wf_folds

Embargo (enabled by default, `embargo_bars` defaulting to the horizon itself
-- `config/defaults.py::DEFAULT_EMBARGO_BARS`/`DEFAULT_EMBARGO_ENABLED`) then
drops the first `embargo_bars` rows of EVERY test fold: if
`embargo_bars >= test_span`, the fold is emptied entirely, and a run over
every fold empty (or nearly) produces no statistically meaningful test set.
The binding constraint is therefore exactly `test_span > horizon`.

With the CURRENT defaults (`n_wf_folds=5`, `min_train_frac=0.40`),
`test_span ~= 0.12 * n_obs`, giving the corrected feasibility threshold
`n_obs > horizon / 0.12 ~= 8.33 x horizon` bars -- NOT the naive 6x used in
an earlier one-off audit (too optimistic: it did not account for the
interaction between `n_wf_folds`/`min_train_frac` and the embargo). This
module computes the EXACT integer threshold from the real `build_fold_cuts`
formula rather than hardcoding the rounded 8.33x constant, so it tracks any
future change to `config/defaults.py` automatically -- and, symmetrically,
never hardcodes a static table of "known" per-ticker history depths: how
much history is actually available for a given symbol is read from the
local data lake (`data/store.py`) AT CALL TIME, since it grows every day a
run ingests fresh data.
"""
from __future__ import annotations

from dataclasses import dataclass

from patrick.config.defaults import DEFAULT_MIN_TRAIN_FRAC, DEFAULT_N_WF_FOLDS
from patrick.data.store import DataStore
from patrick.validation.diebold_mariano import MIN_BLOCKS_PER_HORIZON


def min_test_fold_size(n_obs: int, n_wf_folds: int = DEFAULT_N_WF_FOLDS,
                        min_train_frac: float = DEFAULT_MIN_TRAIN_FRAC) -> int:
    """Size of the smallest walk-forward TEST fold `build_fold_cuts` would
    produce for `n_obs` observations. Always the size of the first
    `n_wf_folds - 1` folds (`build_fold_cuts` gives them all the same
    `test_span`); the last fold absorbs the leftover from the integer
    division and so is never smaller -- this is genuinely the minimum
    across every fold, not an approximation of it."""
    if n_obs <= 0 or n_wf_folds <= 0:
        return 0
    first_cut = int(n_obs * min_train_frac)
    return max(0, (n_obs - first_cut) // n_wf_folds)


def is_feasible(n_obs: int, horizon: int, n_wf_folds: int = DEFAULT_N_WF_FOLDS,
                 min_train_frac: float = DEFAULT_MIN_TRAIN_FRAC) -> bool:
    """True if a walk-forward run over `n_obs` observations at this
    `horizon` would leave at least one TEST row per fold after embargo
    (default `embargo_bars = horizon`, see `validation/embargo.py`)."""
    if horizon <= 0:
        return True
    return min_test_fold_size(n_obs, n_wf_folds, min_train_frac) > horizon


def min_obs_required(horizon: int, n_wf_folds: int = DEFAULT_N_WF_FOLDS,
                      min_train_frac: float = DEFAULT_MIN_TRAIN_FRAC) -> int:
    """Smallest `n_obs` for which `is_feasible(n_obs, horizon)` holds -- the
    inverse of the check above, used to phrase the "N bars required" part of
    the UI/error message. Found by direct search rather than an algebraic
    inverse of the integer-division formula (`test_span` is a floor
    division, not exactly invertible in closed form) -- horizons stay small
    enough (up to ~756) that a linear scan costs nothing measurable."""
    if horizon <= 0:
        return 0
    n = horizon + 1
    while not is_feasible(n, horizon, n_wf_folds, min_train_frac):
        n += 1
    return n


@dataclass(frozen=True)
class FeasibilityResult:
    symbol: str
    horizon: int
    feasible: bool
    n_obs: int | None  # None when nothing is cached yet for this symbol
    n_obs_required: int
    source: str  # "store" (real cached history) | "unknown" (nothing cached)
    reason: str


def check_feasibility(symbol: str, horizon: int, store: DataStore | None = None,
                       n_wf_folds: int = DEFAULT_N_WF_FOLDS,
                       min_train_frac: float = DEFAULT_MIN_TRAIN_FRAC) -> FeasibilityResult:
    """Feasibility of (symbol, horizon), based on the REAL history depth
    currently in the local data lake (`data/store.py`, key `raw_<symbol>` --
    the exact same cache `data/ingest.py::ingest` reads/writes when `symbol`
    is used as a run's target) -- never a static, hand-maintained table of
    "known" history depths, which would silently drift as the cache grows.

    When nothing is cached yet for `symbol` (never launched as a target
    before), there is no depth to check against: per this phase's guiding
    principle (expose with a warning rather than block by prudence, except
    for this module's own hard technical gate, which only applies once we
    KNOW the history is too short), the combination is reported
    `feasible=True` with `source="unknown"` and an explicit `reason` --
    an unverified ticker is not assumed broken."""
    store = store or DataStore()
    required = min_obs_required(horizon, n_wf_folds, min_train_frac)
    cache_key = f"raw_{symbol}"

    if not store.exists(cache_key):
        return FeasibilityResult(
            symbol=symbol, horizon=horizon, feasible=True, n_obs=None,
            n_obs_required=required, source="unknown",
            reason=(f"Historique non encore mis en cache pour {symbol} "
                    "(jamais lance comme cible) -- faisabilite non verifiee "
                    f"pour un horizon de {horizon}j."),
        )

    n_obs = store.history_span(cache_key)[0]       # index du magasin : pas de lecture du parquet
    feasible = is_feasible(n_obs, horizon, n_wf_folds, min_train_frac)
    if feasible:
        reason = (f"Historique suffisant pour {symbol} : {n_obs}j disponibles, "
                   f"{required}j requis pour un horizon de {horizon}j.")
    else:
        reason = (f"Historique insuffisant pour {symbol} : {n_obs}j disponibles, "
                   f"{required}j requis pour un horizon de {horizon}j.")
    return FeasibilityResult(
        symbol=symbol, horizon=horizon, feasible=feasible, n_obs=n_obs,
        n_obs_required=required, source="store", reason=reason,
    )


SESSIONS_PER_MONTH = 21
POWER = 0.80
ALPHA = 0.05


def independent_blocks(n_rows: int, horizon: int) -> float:
    """Nombre d'observations indépendantes d'un échantillon : à l'horizon h, deux lignes voisines partagent h - 1 séances (ADR 0003)."""
    return n_rows / max(int(horizon), 1)


def is_measurable(n_rows: int, horizon: int) -> bool:
    """CO29 (lot J, 2026-12-23) : assez de blocs indépendants pour qu'un chiffre de cet échantillon veuille dire quelque chose. Même minimum
    que le Diebold-Mariano (`MIN_BLOCKS_PER_HORIZON`) ; en dessous, l'affichage dit « non mesurable » au lieu d'un chiffre isolé."""
    return independent_blocks(n_rows, horizon) >= MIN_BLOCKS_PER_HORIZON


def detectable_auc(n_rows: int, horizon: int, share_up: float = 0.5, power: float = POWER, alpha: float = ALPHA) -> float | None:
    """QT22 (lot J) : la plus petite AUC de direction qu'un contrôle final de `n_rows` lignes distinguerait du hasard, dans `power` des cas, au
    seuil unilatéral `alpha`. None sous le minimum de blocs.

    C'est l'écart au HASARD (0,5), pas à un champion en titre. Erreur-type de Hanley et McNeil sur l'effectif `n_rows / horizon` : juste à
    un jour (simulé 0,036 contre 0,036), prudente au-delà (0,067 contre 0,081 à 5 jours, 0,112 contre 0,152 à 17 jours)."""
    if not is_measurable(n_rows, horizon) or not 0 < share_up < 1:
        return None
    from scipy.stats import norm

    from patrick.validation.winner_bias import auc_standard_error

    n = independent_blocks(n_rows, horizon)
    z_a, z_b = float(norm.ppf(1 - alpha)), float(norm.ppf(power))
    null_se = auc_standard_error(0.5, n * share_up, n * (1 - share_up)) or 0.0
    auc = 0.5
    for _ in range(50):                              # l'erreur-type dépend de l'AUC : point fixe, en quelques tours
        auc = min(1.0, 0.5 + z_a * null_se + z_b * (auc_standard_error(auc, n * share_up, n * (1 - share_up)) or 0.0))
    return auc


def expected_holdout_rows(holdout_months: int, horizon: int) -> int:
    """Lignes jugées attendues dans un contrôle final de `holdout_months` mois : les `horizon` dernières n'ont pas encore de réponse."""
    return max(0, int(holdout_months) * SESSIONS_PER_MONTH - int(horizon))
