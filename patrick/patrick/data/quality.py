"""Phase 6.5 -- data quality gates at ingestion: every candidate series
(yfinance or FRED) goes through a battery of checks BEFORE entering the
feature universe. Every exclusion is explicitly justified and persisted
(never a `[WARN]` lost in the logs, as the FRED fallback used to be before
its fix -- same class of defect, see session report).

Default thresholds -- MEASURED, not chosen by convention (see the P6.5
correction report for simulation details):

- `DEFAULT_MAX_FROZEN_RUN = 4` (consecutive identical closes): simulation of
  500 series x 4000 days (price ~100, 1.5% daily vol, rounded to 2 decimals
  -- typical quoting) -- NO clean series reaches a run of 4 identical
  closes (max observed: 3). A run of 4+ almost never happens by chance on an
  actively quoted series.
- `DEFAULT_MAX_GAP_BDAYS = 10` (quoting gap): the longest known clusters of
  market-holiday days (Christmas/New Year with overlapping holidays
  depending on jurisdiction) reach ~5 consecutive business days -- 10
  business days (2 weeks) gives a 2x safety margin over this plausible
  maximum, while still catching a real trading suspension. Reused as-is for
  `check_stale_tail` (early series end = a quoting gap that was never
  filled).
- `DEFAULT_MAX_ROBUST_Z = 40.0` (aberrant return): simulation of 500 series
  x 4000 days of Student-t returns (df=5, fat tails realistic for a liquid
  asset) -- max robust z-score (global MAD x 1.4826, resistant to outliers
  that would bias a classical standard deviation) observed across all CLEAN
  series: 35.5 (0/500 exceed 40). An unadjusted split (2:1, mildest case
  tested) produces z ≈ 40; more blatant cases (10:1, decimal-point error)
  give 60-700+ -- a clean separation between clean market noise and data
  corruption.
- `DEFAULT_MIN_COVERAGE = 0.85`: reuses `UniverseConfig.yf_coverage`
  (already in place, Phase 0), not a newly invented threshold.
- `DEFAULT_MAX_UNIVERSE_EXCLUSION_FRAC = 0.30`: beyond this, the loss is on
  ENTIRE series (not the partial coverage already tolerated by
  `yf_coverage`) -- a third of the requested universe gone signals a
  systemic problem (bad tickers/start_date/provider outage), not a few
  individually failing series; below it, feature selection (`pool_prefilter`,
  already aggressive) remains workable on what's left.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

DEFAULT_MAX_FROZEN_RUN = 4
DEFAULT_MAX_GAP_BDAYS = 10
DEFAULT_MAX_ROBUST_Z = 40.0
DEFAULT_MIN_COVERAGE = 0.85
DEFAULT_MAX_UNIVERSE_EXCLUSION_FRAC = 0.30
# Floor of the tolerated gap for a series published less often than daily (weekly/monthly/quarterly), in business days
# (~6 months). MEASURED on the real first-release calendars (2026-10-10): the US federal shutdown of autumn 2025 left
# PERMIT/HOUST without a release for ~81 business days, CFNAI/TOTALSA ~65, ICSA/CCSA ~40 (8 weekly releases) -- the
# "2 periods + max_gap" rule (56 monthly, 20 weekly) excluded all six. A publication delay is not a broken series: the
# forward fill that follows carries the last published value, exactly what was known at the time. 130 keeps a ~1.6x
# margin over the worst measured delay and still catches an 8-month hole (~196 business days).
LOW_FREQUENCY_MIN_GAP_BDAYS = 130
# Cours figés, règle adaptative (ADR 0035, runs neufs, fenêtre de 10 ans). MESURÉ sur le cache réel (2026-12-04) : la règle
# fixe « 4 clôtures identiques » écartait SHY (5 clôtures en août 2021, 7,7 % de séances inchangées sur 10 ans) et
# ^IRX (7 à 0,05 en octobre 2021, taux nuls, 12 %) alors que ces séries cotaient normalement, et elle écartait HYG, ^SKEW
# et ^VXN pour un seul accroc Yahoo de 4 à 7 jours en 10 ans (1,2 %, 2,7 % et 0,7 % de séances inchangées), qui ne pèse
# presque rien sur les variables. Une suite de k clôtures identiques se juge donc sur la part p0 de séances inchangées
# AUTOUR d'elle (± FROZEN_LOCAL_HALF_WINDOW séances, la suite exclue) : 252·p0^(k−1) est le nombre attendu de telles
# suites par an si chaque séance inchangée était due au hasard ; sous FROZEN_IMPROBABLE (une par siècle), la suite est un
# gel. Un gel écarte la série s'il finit la série (cotation arrêtée mais encore publiée) ou si les gels cumulés dépassent
# FROZEN_MAX_SHARE de la fenêtre. Une suite d'au moins `max_long_run` clôtures identiques (le seuil des trous de cotation)
# écarte toujours la série, même peu liquide : trois semaines sans prix nouveau valent un trou de même durée (HRC=F, acier,
# 29 % de séances inchangées, 14 clôtures identiques en août 2017 ; ALI=F, 90 en 2019 ; CNY=X, 10 en mai 2025).
# p0 a un plancher d'une demi-séance, sur au moins FROZEN_LOCAL_HALF_WINDOW séances : une suite sans voisinage (série
# très courte ou entièrement figée) reste un gel, comme avec la règle fixe.
FROZEN_LOCAL_HALF_WINDOW = 126
FROZEN_IMPROBABLE = 0.01
FROZEN_MAX_SHARE = 0.01


CONTINUOUS_FUTURE_REASON = "contrat_continu_non_ajuste"


def continuous_future_notices(columns) -> list[dict]:
    """Avis (jamais une exclusion) pour les contrats à terme continus de Yahoo (`GC=F`, `CL=F`...) : raccordés sans
    ajustement documenté, ils sautent à chaque échéance de l'écart entre deux contrats -- un faux rendement que ni la
    qualité des cours (le saut est une vraie cotation) ni le garde d'alignement ne voient. Voir
    `docs/modelisation/chantiers-lointains.md` §3 (règle de roll explicite, à venir)."""
    detail = ("Contrat continu Yahoo (…=F) raccordé sans ajustement documenté : à chaque échéance, le prix saute de l'écart "
              "entre deux contrats, ce qui crée un faux rendement. Série conservée.")
    return [{"series": str(c), "reason": CONTINUOUS_FUTURE_REASON, "detail": detail}
            for c in columns if str(c).endswith("=F")]


@dataclass
class QualityIssue:
    series: str
    reason: str
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


def robust_z_scores(returns: pd.Series) -> pd.Series:
    """MAD (median absolute deviation from the median) rescaled by 1.4826 to be
    a consistent estimator of the standard deviation under normality --
    resistant to fat tails (a single outlier doesn't inflate the denominator,
    unlike a classical standard deviation)."""
    med = returns.median()
    mad = (returns - med).abs().median()
    robust_sigma = mad * 1.4826
    if robust_sigma < 1e-12:
        return pd.Series(0.0, index=returns.index)
    return (returns - med) / robust_sigma


def check_frozen_prices(s: pd.Series, max_run: int = DEFAULT_MAX_FROZEN_RUN) -> QualityIssue | None:
    """`max_run`: number of consecutive identical closes above which the
    series is considered frozen (see module justification)."""
    vals = s.dropna().values
    if len(vals) < max_run:
        return None
    same = np.diff(vals) == 0
    run = 1
    best = 1
    for is_same in same:
        run = run + 1 if is_same else 1
        best = max(best, run)
    if best >= max_run:
        return QualityIssue(s.name, "prix_figes", f"{best} consecutive identical closes (threshold {max_run})")
    return None


def _identical_runs(same: np.ndarray) -> list[tuple[int, int]]:
    """(début, longueur) de chaque plage de `True` dans `same` (= np.diff(valeurs) == 0) : m `True` à la suite font une
    suite de m + 1 clôtures identiques."""
    edges = np.diff(np.concatenate([[0], same.astype(np.int8), [0]]))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    return [(int(a), int(b - a)) for a, b in zip(starts, ends)]


def _frozen_runs(vals: np.ndarray, max_run: int, max_long_run: int) -> list[tuple[int, int, bool]]:
    """Les gels de `vals` (valeurs sans NaN), dans l'ordre : `(début, nombre de clôtures identiques, longue)`. Un gel est une suite
    d'au moins `max_long_run` clôtures identiques (`longue`), ou une suite d'au moins `max_run` clôtures improbable pour la série à
    ce moment-là (cf. FROZEN_* en tête de module). `début` indexe `np.diff(vals)` : le gel finit la série quand
    `début + k - 1 == len(vals) - 1`."""
    same = np.diff(vals) == 0
    zeros = np.concatenate([[0], np.cumsum(same)])
    out = []
    for start, m in _identical_runs(same):
        k = m + 1
        if k < max_run:
            continue
        if k >= max_long_run:
            out.append((start, k, True))
            continue
        lo = max(0, start - FROZEN_LOCAL_HALF_WINDOW)
        hi = min(len(same), start + m + FROZEN_LOCAL_HALF_WINDOW)
        p0 = max(int(zeros[hi] - zeros[lo]) - m, 0.5) / max(hi - lo - m, FROZEN_LOCAL_HALF_WINDOW)
        if 252 * p0 ** (k - 1) < FROZEN_IMPROBABLE:
            out.append((start, k, False))
    return out


def check_frozen_prices_adaptive(s: pd.Series, max_run: int = DEFAULT_MAX_FROZEN_RUN,
                                 max_long_run: int = DEFAULT_MAX_GAP_BDAYS) -> QualityIssue | None:
    """Porte « cours figés » des runs neufs (ADR 0035) : écarte toute suite d'au moins `max_long_run` clôtures identiques ;
    plus courte, une suite n'écarte la série que si elle est improbable pour la série à ce moment-là et qu'elle finit la série
    ou s'ajoute à d'autres (cf. FROZEN_* en tête de module). Ne fait
    que relâcher `check_frozen_prices` : toute suite qu'elle écarte compte au moins `max_run` clôtures identiques."""
    vals = s.dropna().values
    if len(vals) < max_run:
        return None
    frozen_days = 0
    for start, k, long in _frozen_runs(vals, max_run, max_long_run):
        if long:
            return QualityIssue(s.name, "prix_figes", f"{k} consecutive identical closes (threshold {max_long_run})")
        frozen_days += k
        if start + k == len(vals):
            return QualityIssue(s.name, "prix_figes", f"series ends on {k} identical closes (threshold {max_run})")
    if frozen_days > FROZEN_MAX_SHARE * len(vals):
        return QualityIssue(s.name, "prix_figes", f"{frozen_days} frozen closes in total "
                                                  f"({frozen_days / len(vals):.1%}, threshold {FROZEN_MAX_SHARE:.0%})")
    return None


def check_frozen_target(s: pd.Series, max_run: int = DEFAULT_MAX_FROZEN_RUN,
                        max_long_run: int = DEFAULT_MAX_GAP_BDAYS) -> QualityIssue | None:
    """Porte « cours figés » de la CIBLE d'un run neuf (suite de l'ADR 0035) : les mêmes gels que `check_frozen_prices_adaptive`,
    jugés sur ce qu'ils font aux labels. La série est refusée si un gel la termine (cotation arrêtée mais encore publiée : chaque
    label récent serait « plat ») ou si les gels cumulés dépassent FROZEN_MAX_SHARE de la fenêtre (une part des labels serait
    fausse : STLAP.PA, 1 600 clôtures identiques de 2014 à 2021 ; ALI=F, 96 % de séances inchangées en 2018).

    Différence avec la porte des variables : une suite longue isolée ne refuse pas la cible. Une variable écartée sort seulement du
    pool ; une cible refusée ne s'entraîne plus du tout, et un accroc unique de 10 clôtures en 10 ans touche 0,4 % des labels
    (CNY=X, mai-juin 2025, cible conservée par Léon le 2026-12-04). Toute série refusée ici l'est aussi par la porte des
    variables."""
    vals = s.dropna().values
    if len(vals) < max_run:
        return None
    runs = _frozen_runs(vals, max_run, max_long_run)
    if runs and runs[-1][0] + runs[-1][1] == len(vals):
        return QualityIssue(s.name, "prix_figes", f"series ends on {runs[-1][1]} identical closes (threshold {max_run})")
    frozen_days = sum(k for _start, k, _long in runs)
    if frozen_days > FROZEN_MAX_SHARE * len(vals):
        return QualityIssue(s.name, "prix_figes", f"{frozen_days} frozen closes in total "
                                                  f"({frozen_days / len(vals):.1%}, threshold {FROZEN_MAX_SHARE:.0%})")
    return None


class FrozenTargetError(RuntimeError):
    """La cible Yahoo d'un nouveau run a des cours figés sur la fenêtre des portes de qualité (`check_frozen_target`)."""

    def __init__(self, symbol: str, detail: str, window_start: str | None):
        self.symbol, self.detail, self.window_start = symbol, detail, window_start
        since = f"depuis le {window_start}" if window_start else "sur tout l'historique"
        super().__init__(
            f"[QUALITÉ] Cible {symbol} aux cours figés {since} ({detail}) : une part de ses labels serait plate ou fausse. "
            f"Rien n'est entraîné sur une série figée.")


def check_quote_gaps(s: pd.Series, max_gap_bdays: int = DEFAULT_MAX_GAP_BDAYS,
                     expected_spacing_bdays: int = 1) -> QualityIssue | None:
    """Longest gap (in business days) between two consecutive non-NaN
    observations of `s`, on the full business-day index provided by the
    caller (`s.index` must already be the expected business-day calendar).

    `expected_spacing_bdays` (> 1 for weekly/monthly/quarterly FRED series):
    the tolerated gap becomes two publication periods + `max_gap_bdays`, never
    less than `LOW_FREQUENCY_MIN_GAP_BDAYS` -- missing releases (the October
    2025 CPI never published, PERMIT/HOUST delayed ~4 months, both during the
    US government shutdown) are not a broken series."""
    if expected_spacing_bdays > 1:
        max_gap_bdays = max(2 * expected_spacing_bdays + max_gap_bdays, LOW_FREQUENCY_MIN_GAP_BDAYS)
    valid_dates = s.dropna().index
    if len(valid_dates) < 2:
        return None
    gaps = valid_dates.to_series().diff().dt.days.dropna()
    # Business-day grid (no Saturday/Sunday): a "normal" one-business-day gap
    # is worth ~1-3 calendar days depending on position in the week -- we
    # convert to approximate business days via the 7/5 ratio (5 business days
    # per 7-day calendar week), consistent with `pd.bdate_range`.
    gaps_bdays = gaps * 5 / 7
    max_gap = gaps_bdays.max() if len(gaps_bdays) else 0.0
    if max_gap > max_gap_bdays:
        worst_idx = gaps_bdays.idxmax()
        return QualityIssue(s.name, "trou_de_cotation",
                             f"gap of ~{max_gap:.0f} business days ending {worst_idx.date()} "
                             f"(threshold {max_gap_bdays})")
    return None


def check_aberrant_returns(s: pd.Series, max_robust_z: float = DEFAULT_MAX_ROBUST_Z) -> QualityIssue | None:
    """Robust z-score of period-to-period changes: percentage returns for a
    series that stays away from zero, first DIFFERENCES as soon as it takes a
    non-positive value or comes close to zero relative to its own scale
    (spreads, stress indices, rates near the zero bound, a futures price
    that went negative) -- a percentage change around zero is meaningless
    (STLFSI4 crossing zero read as a "-46950%" return, a 6-month bill yield
    moving from 0.01 to 0.06 as "+500%")."""
    clean = s.dropna()
    magnitude = clean.abs()
    use_levels = (clean <= 0).any() or (len(clean) and magnitude.min() < 0.05 * magnitude.median())
    ret = clean.diff() if use_levels else clean.pct_change()
    ret = ret.dropna()
    ret = ret.replace([np.inf, -np.inf], np.nan).dropna()
    if len(ret) < 30:
        return None
    z = robust_z_scores(ret)
    max_abs_z = z.abs().max()
    if max_abs_z > max_robust_z:
        worst_idx = z.abs().idxmax()
        change = (f"change of {ret.loc[worst_idx]:+.4g}" if use_levels
                  else f"return of {ret.loc[worst_idx]:.1%}")
        return QualityIssue(s.name, "rendement_aberrant",
                             f"{change} on {worst_idx.date()} "
                             f"(robust z={max_abs_z:.1f}, threshold {max_robust_z})")
    return None


def check_stale_tail(s: pd.Series, requested_end: pd.Timestamp,
                      max_gap_bdays: int = DEFAULT_MAX_GAP_BDAYS,
                      allowed_extra_bdays: int = 0) -> QualityIssue | None:
    """`allowed_extra_bdays`: normal distance between a low-frequency
    series' last reference date and today (one period + its publication
    delay + one missing release), added to `max_gap_bdays`."""
    max_gap_bdays = max_gap_bdays + allowed_extra_bdays
    valid_dates = s.dropna().index
    if len(valid_dates) == 0:
        return None
    last_date = valid_dates.max()
    gap_days = (requested_end - last_date).days
    gap_bdays = gap_days * 5 / 7
    if gap_bdays > max_gap_bdays:
        return QualityIssue(s.name, "fin_de_serie_precoce",
                             f"last observation {last_date.date()}, "
                             f"~{gap_bdays:.0f} business days before the requested end "
                             f"({requested_end.date()}, threshold {max_gap_bdays}) -- likely delisted")
    return None


# Normal spacing between two observations, in business days, per FRED
# publication frequency (`data/publication_lag.py::frequency_of`).
EXPECTED_SPACING_BDAYS = {"daily": 1, "weekly": 5, "monthly": 23, "quarterly": 66}


def check_fred_series(s: pd.Series, series_id: str, requested_end: pd.Timestamp, *,
                      max_gap_bdays: int = DEFAULT_MAX_GAP_BDAYS,
                      max_robust_z: float = DEFAULT_MAX_ROBUST_Z,
                      reference_dates: pd.DatetimeIndex | None = None) -> QualityIssue | None:
    """Quality gates for a FRED series ON ITS OWN publication calendar
    (reference dates, before point-in-time alignment): gap and stale-tail
    thresholds scale with the series' frequency; no frozen-price gate --
    FRED does not forward-fill (a stale feed shows up as a stale tail), and
    administered/quoted rates are legitimately flat for long stretches (DFF
    at 0.12 for years of zero-interest-rate policy, yields quoted to 0.01),
    far from the ~100-priced, 1.5%-vol quotes that gate was calibrated on.

    EVERY FRED series skips the aberrant-return gate (extended data since
    2026-10-07, the base series since 2026-10-09): official statistics jump
    for real (initial claims +967 % in March 2020, unemployment +236 % in
    April 2020, payrolls -13.6 %, Fed assets +24 % in October 2008, the repo
    spike of September 2019 on SOFR, a breakeven near zero in March 2020) and
    the robust-z threshold, calibrated on price returns to catch bad ticks,
    silently dropped ten series from the feature pool of EVERY run (measured
    on the snapshots of 2026-10-07/08). A bad tick does not exist in an
    official release. Gap and stale-tail gates still apply."""
    from patrick.data import publication_lag

    clean = s.dropna()
    freq = publication_lag.frequency_of(series_id, clean.index if reference_dates is None else reference_dates)
    spacing = EXPECTED_SPACING_BDAYS[freq]
    if len(clean):
        release = publication_lag.availability_dates(clean.index[-1:], series_id)[0]
        lag_bdays = int(max(np.busday_count(clean.index[-1].date(), release.date()), 0))
    else:
        lag_bdays = 0
    # `reference_dates` (séries ALFRED, déjà datées par leur PUBLICATION) : le trou se mesure entre les OBSERVATIONS. Les dates de sortie arrivent par
    # paquets (rendements à 10 ans OCDE : janvier à août 2014 tous « publiés » le 2014-10-01, soit 171 jours ouvrés sans nouveauté), ce qui excluait
    # Allemagne, Japon, Royaume-Uni, France et Italie de TOUS les runs, de même que Moody's Aaa/Baa et le taux préférentiel (mesuré le 07/11/2026 :
    # aucun trou de plus de 22 jours ouvrés dans les observations elles-mêmes). Une publication en retard n'est pas une série cassée (voir
    # `LOW_FREQUENCY_MIN_GAP_BDAYS`) : le report de la dernière valeur connue est exactement ce que le modèle savait. Un vrai trou d'observations,
    # lui, reste attrapé ; la fin de série périmée aussi (contrôle suivant, sur les dates de sortie).
    gap_series = s if reference_dates is None else pd.Series(1.0, index=pd.DatetimeIndex(reference_dates), name=s.name)
    checks = [
        (check_quote_gaps, gap_series, {"max_gap_bdays": max_gap_bdays, "expected_spacing_bdays": spacing}),
        (check_stale_tail, s, {"requested_end": requested_end, "max_gap_bdays": max_gap_bdays,
                               "allowed_extra_bdays": (2 * spacing + lag_bdays) if spacing > 1 else lag_bdays}),
    ]
    for check, series, kwargs in checks:
        issue = check(series, **kwargs)
        if issue is not None:
            return issue
    return None


def check_fred_missing(name: str, s: pd.Series | None, outage: bool = False) -> QualityIssue | None:
    """`outage` : le téléchargement a échoué (réseau, délai, clé refusée). La série existe sans doute : à réessayer, pas à retirer."""
    if s is None or s.dropna().empty:
        if outage:
            return QualityIssue(name, "fred_panne_reseau", "download failed (network, timeout or refused key): try again later")
        return QualityIssue(name, "fred_absent_ou_discontinue",
                             "no observation returned (discontinued series or invalid identifier)")
    return None


def check_coverage(s: pd.Series, full_index: pd.DatetimeIndex,
                    min_coverage: float = DEFAULT_MIN_COVERAGE) -> QualityIssue | None:
    if len(full_index) == 0:
        return None
    coverage = s.reindex(full_index).notna().mean()
    if coverage < min_coverage:
        return QualityIssue(s.name, "couverture_insuffisante",
                             f"{coverage:.1%} of business days populated (threshold {min_coverage:.0%})")
    return None


