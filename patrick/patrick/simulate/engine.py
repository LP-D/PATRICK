"""Investment simulator (Phase 4) -- v1 single-asset.

Non-negotiable constraints from the plan, applied here:
- NEVER re-runs a model: reads only `prediction` (test/holdout/live split) +
  the immutable raw data of the snapshot associated with the run (to compute
  the underlying asset's realized return -- a data load, not an inference).
- explicit execution timing (correction report, C6 -- replaces the
  `open_next` convention from the phase-4 plan, never implementable here: the
  simulator only models a close-to-close series, no per-asset open/high/low):
  only `execution_lag_bars` drives timing, and that is all it does. Actual
  convention (`_build_exposure`): the signal is known at the close of day
  `t`; the exposure starts at row `t + execution_lag_bars` of the daily
  grid; since `underlying_ret[i] = close[i]/close[i-1] - 1` (the return that
  ENDS on day i), the FIRST return captured is that of `t+lag-1` to `t+lag`.
  With the enforced minimum `execution_lag_bars=1`, this first captured
  return is therefore exactly the one from `t` to `t+1` -- the move that
  immediately follows the signal's close, with no additional real latency.
  `execution_lag_bars=0` is structurally forbidden (`SimParams.
  __post_init__`, anti-pattern #5 of the plan): it would capture the return
  from `t-1` to `t`, already known at the moment the signal is computed,
  i.e. pure look-ahead. Revisits F.2 (audit report, "lag=0 gives a lower
  Sharpe than lag=1", unresolved): an oracle signal (perfect prediction of
  the `t`->`t+1` move) confirms this is NOT an alignment bug -- lag=1
  captures exactly what the oracle predicts (Sharpe ~6, near-perfect on
  synthetic series), lag=0/2/3 capture a return unrelated to the prediction
  (Sharpe close to 0, never negative or abnormal). `_build_exposure` works
  as expected; the diagnostic script was not kept in the repo (one-off
  measurement, like D2).
- overlapping horizons explicitly resolved: `overlap_mode` "tranches"
  (average of active signals, default) or "renewed" (single position
  renewed), never an implicit choice.

`y_proba` in the database is the model's confidence in ITS predicted class
(top-1, 4 classes DOWN_FORT/DOWN_FAIBLE/UP_FAIBLE/UP_FORT -- see
features/target.py), not directly P(up). Documented choice (minor detail
left to my judgment, see phase report): `_directional_score` converts it to
a [0,1] "P(up)"-style score by returning the confidence when the predicted
class is bullish, and its complement otherwise.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
import warnings
from dataclasses import dataclass

import numpy as np
import pandas as pd

from patrick.config.target_label import is_alpha_label
from patrick.core.direction_classes import UP_CLASSES
from patrick.core.lazy import lazy_module
from patrick.data.sources.yfinance_source import clean_symbol
from patrick.data.store import DataStore
from patrick.simulate import metrics as simmetrics
from patrick.simulate import moves
from patrick.tracking import db as trackdb
from patrick.tracking import stats as trackstats
from patrick.validation.dsr import deflated_sharpe_ratio, probabilistic_sharpe_ratio

_scipy_optimize = lazy_module("scipy.optimize")      # A48 (200 idées) : chargé au premier calcul, pas au démarrage

_UP_CLASSES = UP_CLASSES          # nom historique, lu par `fund/`

# Coûts de friction par défaut (spread + commission combinés, en bps,
# "round-turn" = aller-retour complet) par classe d'actif, prélevés
# proportionnellement au turnover (`|Δexposure|`, voir `simulate()`) à chaque
# fois que la position change -- y compris, mais pas seulement, un
# retournement complet de sens (long<->short), qui déplace 2 unités
# d'exposition et donc coûte 2x ce taux.
#
# JUSTIFICATION (Phase 10) -- ordre de grandeur indicatif, PAS une mesure
# empirique précise mesurée sur un broker réel : ces chiffres dépendent en
# pratique du broker, de l'heure/liquidité du moment et de la taille de
# l'ordre, qu'on ne modélise pas ici. Ils servent de point de départ
# raisonnable et editable (`SimParams.spread_bps`/`commission_bps`, champ
# libre sur /simulate), pas une vérité mesurée :
# - futures_liquid (ex. futures indiciels E-mini S&P 500/ES, Euro Stoxx
#   50/FESX, spot FX majeurs EUR/USD) : instruments les plus liquides du
#   marché, spread bid-ask usuellement bien sous 1 bp sur les contrats les
#   plus traités + une commission de courtage de l'ordre de 0.5 bp ->
#   1 bp round-turn retenu au total (0.5 bp spread + 0.5 bp commission ici).
# - us_large_cap (actions US grande capitalisation, ex. composantes du
#   S&P 500) : marché profond mais moins liquide qu'un future indiciel,
#   spread NBBO + commission courtage discount -> 3 bp retenus.
# - eu_mid_cap (actions européennes moyenne capitalisation) : carnet d'ordres
#   plus mince, spreads sensiblement plus larges -> 15 bp retenus, ordre de
#   grandeur prudent plutôt qu'optimiste.
# - crypto_non_major (cryptoactifs hors BTC/ETH, sur les plus grandes places
#   d'échange) : frais d'exchange + spread nettement plus élevés et très
#   variables selon la plateforme -> 30 bp retenus comme borne indicative
#   basse-à-moyenne, pas un plafond.
ASSET_CLASS_FRICTION_BPS = {
    "futures_liquid": 1.0,
    "us_large_cap": 3.0,
    "eu_mid_cap": 15.0,
    "crypto_non_major": 30.0,
}


# Modes de position (paquet 3 des 200 idées) :
# - threshold : ±1 au-delà du seuil de P(hausse) ; sans P(hausse) enregistrée, le sens de la prédiction (C28 : le repli n'est pas une
#   probabilité, un seuil n'y trie rien) ;
# - direction : ±1 selon le sens de la prédiction, sans seuil ;
# - proportional : (2p − 1) ;
# - leverage_scale (ex-`heuristic_leverage`, C29) : `leverage_scale` × (2p − 1), un multiplicateur de levier, PAS la formule de Kelly ;
# - vol_target (I9) : sens du signal × σ_cible / σ̂ (volatilité réalisée de l'actif sur `vol_window` séances, connue au signal) ;
# - kelly (I10) : `leverage_scale` × μ/σ² (Kelly continu), μ = p·hausse − (1 − p)·baisse, tailles mesurées avant le segment ;
# - cost_threshold (I47) : ±1 quand l'espérance nette du coût aller-retour est positive (seuils déduits des coûts et des tailles de
#   hausse et de baisse mesurées avant le segment, pas cherchés sur les signaux simulés).
POSITION_MODES = ("threshold", "direction", "proportional", "leverage_scale", "vol_target", "kelly", "cost_threshold")
POSITION_MODE_ALIASES = {"heuristic_leverage": "leverage_scale"}          # C29 : ancien nom, gardé pour les configurations enregistrées
PROBABILITY_MODES = ("leverage_scale", "kelly", "cost_threshold")          # n'ont de sens qu'avec une vraie P(hausse)


@dataclass
class SimParams:
    position_mode: str = "threshold"  # voir POSITION_MODES
    threshold: float = 0.55
    leverage_scale: float = 0.5  # multiplicateur de levier (leverage_scale, kelly) -- pas la formule de Kelly pour leverage_scale
    max_leverage: float = 1.0
    max_position: float = 1.0
    short_allowed: bool = True
    execution_lag_bars: int = 1
    overlap_mode: str = "tranches"  # tranches | renewed
    spread_bps: float = 0.0
    commission_bps: float = 0.0
    carry_bps_per_year: float = 0.0
    # C25 : portage des positions COURTES (coût d'emprunt du titre, dividendes reversés), distinct de celui des longues (financement).
    # None = le même taux que `carry_bps_per_year` (comportement d'avant le champ).
    short_carry_bps_per_year: float | None = None
    vol_target_annual: float = 0.10  # I9 : volatilité annuelle visée par le mode vol_target
    vol_window: int = 20             # I9 : séances de la volatilité réalisée
    asset_class: str | None = None  # if provided, prefills spread+commission (see ASSET_CLASS_FRICTION_BPS)
    # I11 : demi-spread estimé chaque jour par Corwin-Schultz (plus hauts / plus bas), jamais sous `spread_bps` (`simulate/liquidity.py`)
    liquidity_spread: bool = False
    # I41 : taille multipliée par celle que donne le méta-modèle (`validation/meta_labeling.py`, P(le signal a raison), réajusté sur les
    # seuls signaux dont l'issue était connue) ; 0 tant que le méta-modèle n'a pas assez d'issues connues pour exister.
    meta_sizing: bool = False
    kelly_fraction: float | None = None  # C29 : ancien nom de `leverage_scale`, accepté à la construction puis effacé

    def __post_init__(self) -> None:
        if self.execution_lag_bars < 1:
            raise ValueError("execution_lag_bars must be >= 1: executing on the signal's own "
                              "bar (anti-pattern #5 of the plan) is structurally forbidden.")
        if self.kelly_fraction is not None:
            self.leverage_scale, self.kelly_fraction = float(self.kelly_fraction), None
        self.position_mode = POSITION_MODE_ALIASES.get(self.position_mode, self.position_mode)
        if self.position_mode not in POSITION_MODES:
            raise ValueError(f"unknown position_mode: {self.position_mode} ({POSITION_MODES})")
        if self.vol_window < 2 or self.vol_target_annual <= 0:
            raise ValueError("vol_target: vol_window >= 2 and vol_target_annual > 0 required")
        if self.asset_class and self.asset_class in ASSET_CLASS_FRICTION_BPS:
            total = ASSET_CLASS_FRICTION_BPS[self.asset_class]
            if self.spread_bps == 0.0 and self.commission_bps == 0.0:
                self.spread_bps, self.commission_bps = total / 2, total / 2

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__ if k != "kelly_fraction"}


def meta_bet_size(meta_p: np.ndarray) -> np.ndarray:
    """Taille de pari tirée d'une probabilité de succès (López de Prado, AFML 10.1) : 2 Φ(z) − 1, z = (p − ½) / √(p (1 − p)), nulle
    sous ½ ; NaN (pas encore de méta-modèle) -> 0."""
    from scipy.stats import norm

    p = np.clip(np.asarray(meta_p, dtype=float), 1e-6, 1 - 1e-6)
    size = 2.0 * norm.cdf((p - 0.5) / np.sqrt(p * (1.0 - p))) - 1.0
    return np.where(np.isfinite(meta_p), np.clip(size, 0.0, 1.0), 0.0)


def _meta_sized(target_pos: np.ndarray, pred_df: pd.DataFrame, horizon: int) -> tuple[np.ndarray, dict]:
    """I41 (200 idées, 2026-12-11) : positions du modèle principal multipliées par la taille du méta-modèle."""
    from patrick.validation.meta_labeling import meta_label_sequence

    y_true = pd.to_numeric(pred_df["y_true"], errors="coerce").to_numpy(dtype=float)
    known = np.isfinite(y_true)
    meta = meta_label_sequence(pred_df["y_pred"].to_numpy(), np.where(known, y_true, -1), pred_df["p_up"].to_numpy(dtype=float),
                               pd.to_numeric(pred_df["y_proba"], errors="coerce").to_numpy(dtype=float), horizon)
    size = meta_bet_size(meta["meta_p"])
    out = np.asarray(target_pos, dtype=float) * size
    return out, {"n_sized": int(np.isfinite(meta["meta_p"]).sum()), "n_rows": len(size), "mean_size": float(size.mean()) if len(size) else 0.0,
                 "accuracy_all": meta["accuracy_all"], "accuracy_kept": meta["accuracy_kept"]}


def _liquidity_spread(run: dict, params: SimParams, index: pd.DatetimeIndex) -> pd.Series | None:
    """I11 : demi-spread du jour (Corwin-Schultz) de l'actif simulé ; None (spread fixe) pour une cible alpha ou sans plus hauts / bas."""
    if is_alpha_label(run["target"]):
        return None
    from patrick.data.sources.yfinance_source import download_ohlc
    from patrick.simulate import liquidity

    try:
        config = json.loads(run.get("config_json") or "{}")
        ohlc = download_ohlc(run["target"], (config.get("universe") or {}).get("start_date") or "2000-01-01")
    except Exception:  # noqa: BLE001 -- fournisseur : sans plus hauts / bas, le spread fixe s'applique
        return None
    return liquidity.daily_spread_bps(ohlc, index, params.spread_bps)


def _directional_score(y_pred: np.ndarray, y_proba: np.ndarray, p_up: np.ndarray | None = None) -> np.ndarray:
    """Score haussier dans [0, 1] (0,5 = neutre) : P(hausse) du modèle (`prediction.p_up`) quand elle est enregistrée, sinon un score de
    direction déduit de la confiance de la classe prédite, TOUJOURS du côté de la prédiction (0,5 + conf/2 si elle est haussière,
    0,5 − conf/2 sinon).

    L'ancien repli (« confiance si haussière, 1 − confiance sinon ») n'était juste qu'à 2 classes. À 4 classes la confiance médiane vaut
    ~0,35 : une prédiction baissière à 0,35 devenait un score de 0,65, donc un LONG. Mesuré sur 17 174 prédictions holdout/live : 92 %
    des signaux baissiers recevaient un score > 0,5, corrélation de −0,27 avec la vraie P(hausse). Le repli n'est pas une probabilité :
    il garde le signe du signal, et les seuils n'y trient plus les signaux par conviction (voir `score_source` du résultat)."""
    y_pred = np.asarray(y_pred)
    conf = np.nan_to_num(np.asarray(y_proba, dtype=float), nan=0.0)
    fallback = np.where(np.isin(y_pred, _UP_CLASSES), 0.5 + conf / 2.0, 0.5 - conf / 2.0)
    if p_up is None:
        return fallback
    known = np.asarray(p_up, dtype=float)
    return np.where(np.isfinite(known), known, fallback)


def score_source(p_up: np.ndarray | pd.Series | None) -> str:
    """D'où vient le score : `p_up` (probabilité de hausse enregistrée), `confidence` (repli sur la confiance de la classe prédite) ou
    `mixed`."""
    if p_up is None:
        return "confidence"
    finite = np.isfinite(np.asarray(p_up, dtype=float))
    return "p_up" if finite.all() else ("confidence" if not finite.any() else "mixed")


def _position_from_score(score: np.ndarray, params: SimParams, *, has_p_up: np.ndarray | None = None,
                         realized_vol: np.ndarray | None = None, sizes: dict | None = None,
                         thresholds: tuple[float, float] | None = None) -> np.ndarray:
    """Position voulue par signal (avant levier maximal et plafonds). `has_p_up` : lignes dont le score est une vraie P(hausse)
    (défaut : toutes) ; `realized_vol` : volatilité annuelle de l'actif au signal (vol_target) ; `sizes` : tailles de hausse et de
    baisse (`simulate/moves.py`, kelly) ; `thresholds` : (seuil long, seuil court) en P(hausse) (cost_threshold)."""
    score = np.asarray(score, dtype=float)
    side = np.sign(score - 0.5)
    mode = params.position_mode
    if mode == "threshold":
        pos = np.zeros_like(score)
        pos[score >= params.threshold] = 1.0
        pos[score <= 1 - params.threshold] = -1.0
        if has_p_up is not None:
            pos = np.where(has_p_up, pos, side)        # C28 : sans P(hausse), le seuil ne trie rien -> sens de la prédiction
    elif mode == "direction":
        pos = side
    elif mode == "proportional":
        pos = np.clip((score - 0.5) * 2, -1.0, 1.0)
    elif mode == "leverage_scale":
        # Multiplicateur de levier (pas la formule de Kelly, f* = μ/σ² : voir le mode kelly) ; ignore la volatilité.
        pos = params.leverage_scale * (2 * score - 1)
    elif mode == "vol_target":
        if realized_vol is None:
            raise ValueError("vol_target: realized volatility at each signal is required")
        vol = np.asarray(realized_vol, dtype=float)
        scale = np.where(np.isfinite(vol) & (vol > 0), params.vol_target_annual / np.where(vol > 0, vol, 1.0), 0.0)
        pos = side * scale
    elif mode == "kelly":
        if sizes is None or not sizes.get("var"):
            raise ValueError("kelly: up/down move sizes measured before the segment are required")
        from patrick.simulate import moves

        pos = params.leverage_scale * moves.expected_return(score, sizes) / sizes["var"]
    elif mode == "cost_threshold":
        if thresholds is None:
            raise ValueError("cost_threshold: thresholds derived from the costs are required")
        pos = np.where(score >= thresholds[0], 1.0, np.where(score <= thresholds[1], -1.0, 0.0))
    else:
        raise ValueError(f"unknown position_mode: {mode}")

    if mode in ("vol_target", "kelly"):
        pos = np.clip(pos, -params.max_leverage, params.max_leverage)     # la taille est déjà un levier : plafond, pas multiplicateur
    else:
        pos = pos * params.max_leverage
    if not params.short_allowed:
        pos = np.clip(pos, 0.0, params.max_position)
    else:
        pos = np.clip(pos, -params.max_position, params.max_position)
    return pos


def _brier_score(y_true_binary: np.ndarray, score: np.ndarray) -> float:
    return float(np.mean((score - y_true_binary) ** 2))


def check_leverage_available(conn: sqlite3.Connection, trial_id: int, min_obs: int = 30) -> tuple[bool, str]:
    """Heuristic allocation is only enabled if a calibration curve (proxy here:
    a Brier score better than a coin flip on the binarized problem, 0.25)
    holds on the test fold -- otherwise disabled with an explanatory message
    (Phase 4.1), never silently approximated.

    DISCLAIMER: this allocation is a heuristic (`leverage = kelly_frac * (2*score - 1)`),
    not a true Kelly formula (which is f*=edge/odds in discrete or f*=μ/σ² in continuous).
    It ignores the signal's volatility and can over/under-size relative to the real variance."""
    rows = conn.execute(
        "SELECT y_pred, y_proba, y_true, p_up FROM prediction "
        "WHERE trial_id = ? AND split = 'test' AND y_proba IS NOT NULL AND y_true IS NOT NULL",
        (trial_id,),
    ).fetchall()
    if len(rows) < min_obs:
        return False, f"Heuristic allocation disabled: only {len(rows)} test observations with proba (min {min_obs})."
    y_pred = np.array([r[0] for r in rows])
    y_proba = np.array([r[1] for r in rows])
    y_true = np.array([r[2] for r in rows])
    score = _directional_score(y_pred, y_proba, np.array([np.nan if r[3] is None else r[3] for r in rows], dtype=float))
    y_true_binary = np.isin(y_true, _UP_CLASSES).astype(float)
    brier = _brier_score(y_true_binary, score)
    if brier >= 0.25:
        return False, f"Heuristic allocation disabled: Brier score {brier:.3f} >= 0.25 (no better than a coin flip)."
    return True, f"Heuristic allocation enabled (Brier score {brier:.3f} on {len(rows)} test obs.)."


# F06 -- one track record per statistical status, never pooled:
# `test` = walk-forward test folds (what the configuration was SELECTED on),
# `holdout` = terminal holdout (evaluated once, after selection: the honest
# out-of-sample segment), `live` = paper trading after the run.
SEGMENTS = ("holdout", "test", "live")
_DEFAULT_SEGMENT_ORDER = ("holdout", "test", "live")
SEGMENT_WARNINGS = {
    "test": ("Segment test walk-forward : c'est sur ces scores que la configuration a été "
             "sélectionnée -- performance biaisée à la hausse (voir DSR), pas une mesure "
             "hors échantillon."),
    "live": ("Segment live (paper trading) : peu d'observations et issues binaires simplifiées "
             "-- lecture indicative."),
}


# C35 : une cible non investissable (indice de volatilité, indice de taux) donne un P&L illustratif, jamais réalisable : son Sharpe
# n'entre ni dans le DSR ni dans les tableaux de performance (`untradable` dans le résultat).
UNTRADABLE_WARNINGS = {
    "volatility": ("Indice de volatilité : il ne se négocie pas directement (contrats à terme ou produits cotés à report négatif, "
                   "qui ne suivent pas l'indice). P&L illustratif : pas de Sharpe déflaté, à ne pas comparer aux autres cibles."),
    "yield": ("Indice de taux : la série est un rendement en %, pas un prix. P&L illustratif : pas de Sharpe déflaté, à ne pas "
              "comparer aux autres cibles."),
}


def untradable_target(target_label: str) -> str | None:
    """Raison pour laquelle la cible d'un run (étiquette `run.target`, éventuellement `actif__alpha_...`) n'est pas investissable."""
    from patrick.data.session_calendar import untradable_kind

    return untradable_kind(str(target_label).split("__", 1)[0])


SCORE_WARNING = ("Ce modèle n'a pas de P(hausse) enregistrée (essai antérieur à la colonne `p_up`) : le score est déduit de la confiance "
                 "de la classe prédite, du côté de la prédiction. Ce n'est pas une probabilité : le seuil ne trie plus les signaux par "
                 "conviction. Réentraîner le modèle pour obtenir une vraie P(hausse).")


def available_segments(conn: sqlite3.Connection, trial_id: int) -> dict[str, int]:
    """Number of simulable predictions (with a confidence) per segment.

    `INDEXED BY` the primary key (trial_id, ts, path_id): left to itself, SQLite picks `idx_pred_split` for this
    `split IN (...) GROUP BY split` query and walks every test/holdout/live row of every trial (58 million rows,
    50 GB read and more than 10 minutes on the real database on 2026-11-30) instead of the few thousand rows of one trial.
    `fund.systematic.create_rule` calls it for each rule the fund autopilot creates: the nightly cycle took over 2 hours."""
    rows = conn.execute(
        "SELECT split, COUNT(*) FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? "
        "AND y_proba IS NOT NULL AND split IN ('test', 'holdout', 'live') GROUP BY split", (trial_id,)).fetchall()
    counts = dict(rows)
    return {seg: int(counts[seg]) for seg in ("test", "holdout", "live") if counts.get(seg)}


def _load_predictions(conn: sqlite3.Connection, trial_id: int, segment: str) -> pd.DataFrame:
    # Clé primaire imposée, comme `available_segments` : depuis les 4 colonnes de probabilités (migration 0066), la ligne de `prediction`
    # est plus large et, avec les statistiques de la vraie base, SQLite préférait `idx_pred_split` (tout un échantillon parcouru).
    rows = conn.execute(
        "SELECT ts, y_pred, y_proba, p_up FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
        "WHERE trial_id = ? AND split = ? AND y_proba IS NOT NULL "
        "ORDER BY ts",
        (trial_id, segment),
    ).fetchall()
    df = pd.DataFrame(rows, columns=["ts", "y_pred", "y_proba", "p_up"])
    df["p_up"] = pd.to_numeric(df["p_up"], errors="coerce")
    df["ts"] = pd.to_datetime(df["ts"])
    return df


def _build_exposure(signal_dates: pd.DatetimeIndex, target_pos: np.ndarray,
                     daily_index: pd.DatetimeIndex, horizon: int, params: SimParams) -> pd.Series:
    """Places each signal on the daily grid at `entry_idx = signal position +
    execution_lag_bars` (never earlier, see `SimParams.__post_init__`); the
    first return captured at this entry is `underlying_ret[entry_idx]`, i.e.
    the close-to-close return from `entry_idx-1` to `entry_idx` (see detailed
    convention, module docstring, correction report C6) -- then resolves
    overlapping horizons (Phase 4, non-negotiable constraint): "tranches"
    averages the active signals over [entry, entry+H), "renewed" holds the
    last signal until the next one."""
    n = len(daily_index)
    entry_idxs = []
    for d in signal_dates:
        pos_in_index = daily_index.searchsorted(d)
        entry_idx = pos_in_index + params.execution_lag_bars
        entry_idxs.append(entry_idx if entry_idx < n else None)

    if params.overlap_mode == "tranches":
        accum = np.zeros(n)
        count = np.zeros(n)
        for entry_idx, pos in zip(entry_idxs, target_pos, strict=True):
            if entry_idx is None:
                continue
            end_idx = min(entry_idx + horizon, n)
            accum[entry_idx:end_idx] += pos
            count[entry_idx:end_idx] += 1
        exposure = np.divide(accum, count, out=np.zeros(n), where=count > 0)
    elif params.overlap_mode == "renewed":
        sparse = pd.Series(np.nan, index=daily_index)
        for entry_idx, pos in zip(entry_idxs, target_pos, strict=True):
            if entry_idx is not None:
                sparse.iloc[entry_idx] = pos
        exposure = sparse.ffill().fillna(0.0).values
    else:
        raise ValueError(f"unknown overlap_mode: {params.overlap_mode}")

    return pd.Series(exposure, index=daily_index)


def solve_break_even_cost_bps(gross_returns: pd.Series, turnover: pd.Series,
                               hard_ceiling_bps: float = 1000.0) -> float:
    """Cost (spread+commission) per unit of turnover, in bps, that brings the
    total COMPOUNDED return to zero. `gross_returns`: return per period net
    of carry but before transaction cost (`exposure * underlying_ret -
    carry_cost`). `turnover`: |Δexposure| per period, aligned with
    `gross_returns`.

    Numerical solve (`brentq`), not a linear division: transaction costs
    apply period by period on an equity that COMPOUNDS (`cumprod`), so
    `total_gross_return / total_turnover` strongly underestimates the real
    cost as soon as the position is held over multiple periods (see audit
    report, section F.3 -- exact reconciliation verified by
    `tests/fund/test_simulate.py::test_break_even_cost_reconciles_...`).
    """
    total_turnover = float(turnover.sum())
    if total_turnover <= 1e-9:
        return float("nan")

    gross_arr = gross_returns.values
    turn_arr = turnover.values

    def net_total_return(c: float) -> float:
        # Clip to 1e-9 (not 0/negative): once equity has "gone bust" on a
        # period, a higher cost cannot dig an already-zero factor any deeper --
        # without this clip, `cumprod` could flip sign and break the decreasing
        # monotonicity that `brentq` assumes.
        factors = np.clip(1.0 + gross_arr - turn_arr * c, 1e-9, None)
        return float(np.prod(factors) - 1.0)

    gross_total_return = net_total_return(0.0)
    if gross_total_return <= 0.0:
        return 0.0

    hard_ceiling = hard_ceiling_bps / 10000.0
    c_hi = 1e-4  # 1 bp in decimal
    while net_total_return(c_hi) > 0.0 and c_hi < hard_ceiling:
        c_hi *= 2
    c_hi = min(c_hi, hard_ceiling)

    if net_total_return(c_hi) > 0.0:
        warnings.warn(
            f"break_even_cost_bps: return still positive at the hard ceiling of "
            f"{hard_ceiling_bps:.0f} bps -- no sign change found, "
            "break-even cost is undetermined.", stacklevel=2)
        return float("nan")

    c_star = _scipy_optimize.brentq(net_total_return, 0.0, c_hi, xtol=1e-14, rtol=1e-12)
    return c_star * 10000.0


def _alpha_pair(run: dict, raw: pd.DataFrame) -> tuple[pd.Series, dict, float]:
    """(niveau de la paire couverte, description de la couverture, multiplicateur de coûts) d'un run alpha.
    Les coûts (écart, commission) s'appliquent aux deux jambes : `1 + |β|` par unité d'exposition, avec le
    |β| médian de la fenêtre -- une approximation, signalée dans le résultat."""
    from patrick.config.schema import RunConfig
    from patrick.config.target_label import split_run_label
    from patrick.features import alpha_target

    config = RunConfig.model_validate_json(run["config_json"])
    symbol, _, benchmark = split_run_label(run["target"])
    asset, bench_asof = raw[clean_symbol(symbol)], raw[clean_symbol(benchmark)]
    level, beta = alpha_target.alpha_pair_level(asset, bench_asof, bench_lag=alpha_target.bench_lag(config.objective))
    median_abs_beta = float(beta.abs().median()) if beta.notna().any() else 0.0
    description = {"asset": symbol, "benchmark": benchmark, "cost_multiplier": 1.0 + median_abs_beta,
                   "note": "portefeuille long actif / short β × benchmark, couverture réajustée chaque jour; "
                           "coûts appliqués aux deux jambes (1 + |β| médian), financement non modélisé"}
    return level.ffill().dropna(), description, 1.0 + median_abs_beta


def simulate(trial_id: int, params: SimParams, db_path: str | None = None,
             store_root: str | None = None, segment: str | None = None, keep_series: bool = False) -> dict:
    """`segment` (F06): `"holdout"`, `"test"` or `"live"` -- simulated alone,
    never pooled. `None` -> the holdout if the trial has one (the only
    honest out-of-sample segment), else test (flagged with
    `segment_warning`), else live.

    `keep_series` (I33) : ajoute au résultat les séries quotidiennes brutes (`series` : rendements nets de la stratégie, exposition,
    rendements de l'actif sur tout l'historique), qui ne sont pas du JSON ; pour le portefeuille multi-cibles
    (`simulate/portfolio.py`), jamais pour une page."""
    if segment is not None and segment not in SEGMENTS:
        raise ValueError(f"unknown segment: {segment!r} (expected one of {SEGMENTS})")
    conn = trackdb.connect(db_path)
    try:
        trial_row = conn.execute(
            "SELECT run_id FROM trial WHERE trial_id = ?", (trial_id,)).fetchone()
        if trial_row is None:
            raise ValueError(f"Trial not found: {trial_id}")
        run = trackdb.get_run(conn, trial_row[0])
        if run is None:
            raise ValueError(f"Run not found for trial {trial_id}")

        kelly_ok, kelly_message = (True, None)
        if params.position_mode in ("leverage_scale", "kelly"):
            kelly_ok, kelly_message = check_leverage_available(conn, trial_id)
            if not kelly_ok:
                return {"ok": False, "message": kelly_message, "params": params.to_dict()}

        segments = available_segments(conn, trial_id)
        if segment is None:
            segment = next((seg for seg in _DEFAULT_SEGMENT_ORDER if segments.get(seg, 0) >= 10),
                           next(iter(segments), "holdout"))
        pred_df = _load_predictions(conn, trial_id, segment)
        if len(pred_df) < 10:
            return {"ok": False, "message": f"Not enough predictions in segment '{segment}' to simulate "
                                             f"(found {len(pred_df)}, minimum 10).",
                    "params": params.to_dict(), "segment": segment, "available_segments": segments}
        if segment == "holdout":
            # Relire les prédictions holdout est une lecture du holdout (registre `holdout_access`, migration 0064) : des règles
            # de position essayées l'une après l'autre sur ce segment font une sélection à la main. Comptée avant le calcul, comme
            # dans `engine._evaluate_holdout` : une simulation qui échoue ensuite a déjà vu les signaux.
            trackdb.record_holdout_access(
                conn, run["target"], int(run["horizon"]), "simulation", run_id=run["run_id"],
                holdout_start=str(pred_df["ts"].min().date()), holdout_end=str(pred_df["ts"].max().date()),
                n_rows=len(pred_df), detail=f"trial {trial_id} · {params.position_mode}")

        store = DataStore(root=store_root) if store_root else DataStore()
        raw = store.load(f"raw_{run['target']}", snapshot_id=run["snapshot_id"])
        hedge = None
        cost_multiplier = 1.0
        if is_alpha_label(run["target"]):
            # Modèle d'alpha : il prédit une surperformance face au benchmark. On le simule sur le portefeuille
            # long actif / short β × benchmark, jamais sur le seul prix de l'actif (ce serait faux).
            underlying, hedge, cost_multiplier = _alpha_pair(run, raw)
        else:
            target_col = clean_symbol(run["target"])
            underlying = raw[target_col].ffill().dropna()
        underlying_full = underlying             # tout l'historique : volatilité réalisée et tailles de mouvement (avant le segment)

        # The simulated window ends when the last signal's position expires
        # (entry = last signal + lag, held `horizon` bars) -- not at the end
        # of the snapshot: beyond it the strategy has no exposure and the
        # buy-and-hold comparison would run over a longer period (F06).
        last_pos = underlying.index.searchsorted(pred_df["ts"].max())
        end_pos = min(last_pos + params.execution_lag_bars + run["horizon"] - 1, len(underlying.index) - 1)
        daily_index = underlying.index[
            (underlying.index >= pred_df["ts"].min()) & (underlying.index <= underlying.index[end_pos])]
        underlying = underlying.reindex(daily_index)
        underlying_ret = underlying.pct_change().fillna(0.0)

        source = score_source(pred_df["p_up"].values)
        if params.position_mode in PROBABILITY_MODES and source == "confidence":
            return {"ok": False, "params": params.to_dict(), "segment": segment, "available_segments": segments,
                    "message": f"Mode {params.position_mode} : il faut une vraie P(hausse) (colonne p_up), ce modèle n'en a pas "
                               "enregistré. Réentraîner le modèle, ou choisir le mode direction."}
        score = _directional_score(pred_df["y_pred"].values, pred_df["y_proba"].values, pred_df["p_up"].values)
        has_p_up = np.isfinite(pred_df["p_up"].to_numpy(dtype=float))
        horizon = int(run["horizon"])
        # Tailles de hausse et de baisse à l'horizon, mesurées AVANT le premier signal simulé (rien du segment).
        sizes = moves.move_sizes(underlying_full, horizon, before=pred_df["ts"].min())
        round_trip = (2.0 * (params.spread_bps + params.commission_bps) * cost_multiplier
                      + params.carry_bps_per_year * horizon / simmetrics.TRADING_DAYS_PER_YEAR) / 10000.0
        cost_thr = moves.cost_thresholds(sizes, round_trip) if sizes else None
        realized_vol = None
        if params.position_mode == "vol_target":
            vol = (underlying_full.pct_change().rolling(params.vol_window).std()
                   * np.sqrt(simmetrics.TRADING_DAYS_PER_YEAR))
            realized_vol = vol.reindex(pred_df["ts"], method="ffill").to_numpy()     # connue à la clôture du signal
        if params.position_mode in ("kelly", "cost_threshold") and sizes is None:
            return {"ok": False, "params": params.to_dict(), "segment": segment, "available_segments": segments,
                    "message": f"Mode {params.position_mode} : pas assez d'historique avant le segment pour mesurer les tailles de "
                               f"hausse et de baisse à {horizon} jours (minimum {moves.MIN_MOVES} fenêtres)."}
        target_pos = _position_from_score(score, params, has_p_up=has_p_up, realized_vol=realized_vol, sizes=sizes,
                                          thresholds=cost_thr)
        meta_info = None
        if params.meta_sizing:
            target_pos, meta_info = _meta_sized(target_pos, pred_df, horizon)
        exposure = _build_exposure(pred_df["ts"], target_pos, daily_index, run["horizon"], params)

        turnover = exposure.diff().abs().fillna(exposure.abs())
        spread = _liquidity_spread(run, params, daily_index) if params.liquidity_spread else None
        spread_bps = spread if spread is not None else params.spread_bps
        trading_cost = turnover * (spread_bps + params.commission_bps) * cost_multiplier / 10000.0
        short_carry = params.carry_bps_per_year if params.short_carry_bps_per_year is None else params.short_carry_bps_per_year
        carry_cost = (exposure.clip(lower=0.0) * params.carry_bps_per_year
                      + (-exposure).clip(lower=0.0) * short_carry) / 10000.0 / simmetrics.TRADING_DAYS_PER_YEAR
        strategy_returns = exposure * underlying_ret - trading_cost - carry_cost
        gross_returns = exposure * underlying_ret - carry_cost

        equity = (1 + strategy_returns).cumprod()
        bh_equity = (1 + underlying_ret).cumprod()

        strat_summary = simmetrics.performance_summary(equity, strategy_returns, exposure)
        bh_exposure = pd.Series(1.0, index=daily_index)
        bh_summary = simmetrics.performance_summary(bh_equity, underlying_ret, bh_exposure)

        annual_turnover = float(turnover.sum() / max(len(daily_index) / simmetrics.TRADING_DAYS_PER_YEAR, 1e-9))

        # Per-trade returns: a trade = a contiguous non-zero exposure segment
        # (entry -> exit), compounded return over that segment.
        trade_returns = _trade_returns(exposure, strategy_returns)
        strat_summary["turnover_annualized"] = annual_turnover
        strat_summary["hit_rate"] = simmetrics.hit_rate(trade_returns)
        strat_summary["profit_factor"] = simmetrics.profit_factor(trade_returns)

        break_even_bps = solve_break_even_cost_bps(gross_returns, turnover)
        strat_summary["break_even_cost_bps"] = break_even_bps
        if meta_info is not None:
            strat_summary["meta_sizing"] = meta_info
        if params.liquidity_spread:
            strat_summary["liquidity_spread_bps"] = (
                {"median": float(spread.median()), "p95": float(spread.quantile(0.95)), "max": float(spread.max())}
                if spread is not None else None)

        n_configs = count_simulations_for_target(conn, run["target"])   # simulations seules, affichées à part
        # F03 : la stratégie a été choisie parmi TOUTES les configurations évaluées (scan, chaque essai Optuna, simulations
        # précédentes -- `trial_registry`), pas seulement parmi les simulations ; +1 pour celle-ci. C50 : même famille que le
        # compteur d'essais du run et des pages d'analyse (cible x horizon du run, METHODOLOGY.md section 4) ; les horizons
        # descriptifs (252/504/756 j) n'y entrent plus pour un run à un horizon de décision.
        dsr_n_trials = trackstats.count_cumulative_trials(conn, run["target"], run["horizon"]) + 1
        lags = max(horizon, simmetrics.newey_west_lags(len(strategy_returns)))        # positions en tranches sur h jours
        dsr = deflated_sharpe_ratio(strategy_returns.values, n_trials=dsr_n_trials, lags=lags)
        untradable = untradable_target(run["target"])
        strat_summary["deflated_sharpe"] = None if untradable else dsr["dsr"]
        strat_summary["sharpe_p_value"] = None if untradable else dsr["p_value"]
        strat_summary["dsr_n_trials"] = dsr_n_trials
        # I40 : le même DSR avec le nombre EFFECTIF d'essais (corrélation des prédictions des essais du scan, Li et Ji), informatif.
        eff = trackstats.effective_cumulative_trials(conn, run["target"], run["horizon"], run["run_id"])
        strat_summary["dsr_n_trials_effective"] = eff["effective"] + 1 if eff["ratio"] is not None else None
        strat_summary["deflated_sharpe_effective"] = (
            None if untradable or eff["ratio"] is None
            else deflated_sharpe_ratio(strategy_returns.values, n_trials=eff["effective"] + 1, lags=lags)["dsr"])
        # I15 : Sharpe probabiliste (P(vrai Sharpe > 0), sans déflation) ; I14 : intervalle du Sharpe corrigé de l'autocorrélation
        # (positions en tranches sur h jours : au moins h retards).
        strat_summary["psr"] = None if untradable else probabilistic_sharpe_ratio(strategy_returns.values, lags=lags)
        ci = simmetrics.sharpe_confidence_interval(strategy_returns, lags=lags)
        strat_summary["sharpe_ci_low"], strat_summary["sharpe_ci_high"] = ci["low"], ci["high"]
        strat_summary["sharpe_se_hac"], strat_summary["sharpe_se_iid"] = ci["se"], ci["se_iid"]

        result = {
            "ok": True,
            "message": kelly_message,
            "segment": segment,
            "segment_warning": SEGMENT_WARNINGS.get(segment),
            "score_source": source,
            "score_warning": None if source == "p_up" else SCORE_WARNING,
            "untradable": untradable,
            "untradable_warning": UNTRADABLE_WARNINGS.get(untradable) if untradable else None,
            # C28 : lignes sans P(hausse) en mode seuil, tradées dans le sens de la prédiction (le seuil n'y trie rien).
            "threshold_rows_without_p_up": (int((~has_p_up).sum()) if params.position_mode == "threshold" else 0),
            # I47 : seuils de P(hausse) au-delà desquels l'espérance nette des coûts est positive, et les tailles utilisées.
            "move_sizes": sizes,
            "cost_threshold_long": None if cost_thr is None else cost_thr[0],
            "cost_threshold_short": None if cost_thr is None else cost_thr[1],
            "available_segments": segments,
            "params": params.to_dict(),
            "n_days": len(daily_index),
            "n_signals": len(pred_df),
            "strategy": strat_summary,
            "buy_and_hold": bh_summary,
            "n_simulation_configs_on_target": n_configs + 1,  # +1: this one counts too
            "equity_curve": _series_to_points(equity),
            "buy_and_hold_curve": _series_to_points(bh_equity),
            "drawdown_curve": _series_to_points(equity / equity.cummax() - 1),
            "trade_returns": [round(float(r), 6) for r in trade_returns],
        }
        if hedge is not None:
            hedge["median_abs_beta"] = float(cost_multiplier - 1.0)
            result["hedge"] = hedge
        out = _to_json_safe(result)
        if keep_series:
            out["series"] = {"strategy": strategy_returns, "exposure": exposure,
                             "asset_returns": underlying_full.pct_change().dropna()}
        return out
    finally:
        conn.close()


def _to_json_safe(obj):
    """NaN/Inf -> None: `json.dumps` accepts them by default (`allow_nan=True`,
    a non-standard extension) but the browser's `JSON.parse` rejects them --
    undefined metrics (e.g. Sharpe on too few observations) must never crash
    the page render, they should just display as "-"."""
    if isinstance(obj, dict):
        return {k: _to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_json_safe(v) for v in obj]
    if isinstance(obj, float) and (np.isnan(obj) or np.isinf(obj)):
        return None
    if isinstance(obj, np.generic):
        return _to_json_safe(obj.item())
    return obj


def _trade_returns(exposure: pd.Series, strategy_returns: pd.Series) -> pd.Series:
    is_open = exposure.abs() > 1e-9
    segment_id = (is_open != is_open.shift(1)).cumsum()
    out = []
    for _seg, group in strategy_returns.groupby(segment_id):
        if not is_open.loc[group.index[0]]:
            continue
        out.append(float((1 + group).prod() - 1))
    return pd.Series(out)


def _series_to_points(s: pd.Series) -> list[dict]:
    return [{"t": ts.strftime("%Y-%m-%d"), "v": None if pd.isna(v) else round(float(v), 6)}
            for ts, v in s.items()]


def save_simulation(conn: sqlite3.Connection, trial_id: int, params: SimParams, result: dict) -> str:
    """Persists the simulation and registers it in `trial_registry` (F03): a
    simulated position rule is one more configuration evaluated on the
    target, counted in every later DSR."""
    simulation_id = uuid.uuid4().hex[:12]
    with conn:
        conn.execute(
            "INSERT INTO simulation (simulation_id, trial_id, params_json, metrics_json, error) "
            "VALUES (?, ?, ?, ?, ?)",
            (simulation_id, trial_id, json.dumps(params.to_dict()),
             json.dumps(result) if result.get("ok") else None,
             None if result.get("ok") else result.get("message")),
        )
    row = conn.execute(
        "SELECT run.target, run.horizon, run.run_id FROM trial JOIN run ON trial.run_id = run.run_id "
        "WHERE trial.trial_id = ?", (trial_id,)).fetchone()
    if row is not None:
        trackdb.register_trials(conn, row[0], row[1], "simulation", 1, run_id=row[2], detail=simulation_id)
    return simulation_id


def count_simulations_for_target(conn: sqlite3.Connection, target: str) -> int:
    """Number of simulations already recorded for this target, across all
    runs/trials (Phase 4.5, anti-overfitting guard) -- symmetric to
    `tracking.stats.count_cumulative_trials`."""
    row = conn.execute(
        "SELECT COUNT(*) FROM simulation "
        "JOIN trial ON simulation.trial_id = trial.trial_id "
        "JOIN run ON trial.run_id = run.run_id "
        "WHERE run.target = ?",
        (target,),
    ).fetchone()
    return int(row[0]) if row else 0
