"""Combined data/concept drift monitor per (ticker, horizon) -- Phase X
(feature/model-drift-badge). Two independent signals, not one:

- Data drift: Population Stability Index (PSI) between a reference (e.g.
  training-time) feature distribution and a recent one. Computable
  continuously, the moment a new feature observation exists -- no
  dependency on the target's outcome ever being known.
- Concept drift: a Page-Hinkley test on the REALIZED hit-rate stream
  (caller passes only RESOLVED hits -- same "resolved outcome" concept
  `tracking.history.live_hit_rate_by_target_and_horizon` already
  establishes, see that function's docstring for the backfill mechanism).
  Never computable before `horizon` days have elapsed on enough
  predictions -- there is no realized outcome to compare against before
  that.

A badge therefore has three possible states, not two: `insufficient_data`
(not even data drift is computable yet -- too few recent feature
observations), `provisional` (data drift available, concept drift not yet
-- target not realized in enough volume), `confirmed` (both signals
available). Deliberately NOT built on `patrick.audit.degradation.run_degradation_audit`:
that is a one-time comparative validator over 4 fixed leakage-fix
configurations and 5 hardcoded targets (see its module docstring), a
different tool for a different question -- not a per-ticker/horizon
continuous monitor.
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

# Usual PSI thresholds (industry convention, e.g. credit-risk model
# monitoring): <0.1 stable, 0.1-0.25 attention, >0.25 significant drift.
# Kept as plain function-parameter defaults, same pattern as this project's
# other tunable statistical thresholds (`tracking.history.DM_SIGNIFICANCE_ALPHA`,
# the `fdr_alpha` family) -- overridable per call, not a DB config row.
PSI_WARN_THRESHOLD = 0.1
PSI_ALERT_THRESHOLD = 0.25

# Page-Hinkley: `delta` (tolerated rise of the error rate, the CUSUM
# allowance) and `lambda_threshold` (cumulative deviation that triggers).
# Calibrated by simulation on 2026-09-26 (drift policy,
# docs/ops/politique-derive.md) for a 0/1 hit series at ~55 % accuracy:
# - literature defaults (river / scikit-multiflow: 0.005, 5): 41 % false
#   alarms over 250 independent calls, 63 % over 750 -- with delta ~ 0 the
#   statistic is a random walk whose range grows like sqrt(n), so it fires
#   eventually whatever the model;
# - 0.05 / 12, alarm at the FIRST crossing (stopping rule): 1.3 % false
#   alarms over 250 independent calls, 5.7 % over 750; a 15-point hit-rate
#   drop (55 % -> 40 %) is caught in ~60 % of cases within 250 calls,
#   median delay ~107 calls. Deliberately conservative: a false alarm leads
#   to a retrain, and every retrain adds trials to the DSR registry (F03).
PAGE_HINKLEY_DELTA = 0.05
PAGE_HINKLEY_LAMBDA = 12.0

# A29 (200 idées, 2026-12-08) : le PSI se mesure sur les 30 dernières lignes, CONSÉCUTIVES, des variables du modèle. Mesuré sur la base
# réelle le 08/12 : 98 % des 25 320 PSI enregistrés dépassaient 0,25 et les 3 129 cellules mesurées étaient toutes au niveau « dérive ».
# Deux causes : 30 lignes dans 10 bacs (sous l'hypothèse nulle, PSI > 0,25 dans 69 % des cas pour des tirages indépendants : l'espérance
# du PSI y vaut environ (bacs - 1) / n = 0,3) et surtout la persistance des variables (une moyenne mobile ou un niveau de Kalman passe
# 30 jours dans un ou deux bacs : 97 à 100 % d'alertes sans aucun changement). Mesures neuves : lissage additif des bacs (`PSI_SMOOTHING`,
# au lieu de remplacer un bac vide par 1e-4, qui ajoute ~0,7 par bac vide) et seuil PROPRE à chaque variable : le quantile
# `PSI_NULL_QUANTILE` des PSI des fenêtres de même longueur de son propre historique (`psi_null_threshold`), jamais sous 0,25. Simulation
# (variable AR(1), 300 tirages) : 6 à 8 % d'alertes sans changement au lieu de 73 à 100 %, un décalage de 1,5 écart-type reste vu à 100 %
# (phi = 0), 64 % (phi = 0,9), 28 % (phi = 0,99) : sur 30 lignes d'une variable très persistante, un décalage ne se distingue pas de sa
# promenade naturelle.
PSI_SMOOTHING = 0.5
PSI_NULL_QUANTILE = 0.95
PSI_MIN_NULL_WINDOWS = 20

# I23 (200 idées, 2026-12-08) : ADWIN (Bifet et Gavaldà 2007), fenêtre adaptative, sans paramètre de magnitude : une rupture est
# déclarée quand la réussite des appels récents passe sous celle des anciens de plus que la borne de Hoeffding. Une seule direction (la
# réussite qui baisse) et règle d'arrêt, comme Page-Hinkley. `ADWIN_DELTA` calibré par simulation (2026-12-08, réussite 55 %) pour un
# budget de fausses alertes voisin de Page-Hinkley : 4,2 % sur 250 appels indépendants, 3,3 % sur 750 (Page-Hinkley : 1,3 et 5,7 %). La
# borne de Hoeffding est lâche pour des 0/1 : delta n'y est plus une probabilité (0,05 donnait 0,3 % de fausses alertes et 8 % de
# détection). Une baisse de 55 à 40 % à mi-parcours de 250 appels est vue dans 28 % des cas (délai médian 63 appels), contre 42 % pour
# Page-Hinkley (76 appels) : ADWIN reste INFORMATIF, Page-Hinkley décide.
ADWIN_DELTA = 0.5
ADWIN_MIN_SIDE = 10


def population_stability_index(expected: Sequence[float], actual: Sequence[float],
                                bins: int = 10) -> float:
    """PSI of `actual` against a `bins`-quantile binning derived from
    `expected` (the reference distribution). One-shot convenience wrapper
    around `decile_reference` + `psi_from_reference` for callers that have
    both raw samples in hand and no reason to persist the reference (e.g.
    a single ad hoc comparison, or this module's own tests) -- production
    on-demand monitoring persists the reference once (`decile_reference`,
    written at fit time by `tracking.export.export_best_model`) and reuses
    it via `psi_from_reference` without ever re-touching the raw training
    sample again."""
    reference = decile_reference(expected, bins=bins)
    return psi_from_reference(reference, actual)


def decile_reference(expected: Sequence[float], bins: int = 10) -> dict:
    """The PERSISTABLE form of a PSI reference: `bins`-quantile bin edges
    derived from `expected`, plus `expected`'s own proportion in each bin
    -- small and fixed-size regardless of the training sample's length, so
    it can be stored (`tracking.db.save_drift_reference`, migration 0018)
    without ever needing to keep the raw training sample around. Edges are
    widened to +/-inf at the extremes so a genuinely shifted future sample
    (outside the reference's observed range) still lands in the extreme
    bin instead of being silently dropped by `np.histogram`. NaNs (rolling-
    window warm-up rows in the training window) are ignored: a single one
    would otherwise turn every percentile into NaN and collapse the
    reference into the degenerate single bin below."""
    expected = np.asarray(expected, dtype=float)
    quantiles = np.linspace(0, 100, bins + 1)
    breakpoints = np.unique(np.nanpercentile(expected, quantiles))
    if len(breakpoints) < 3:
        # Degenerate (near-constant) reference distribution -- a single
        # catch-all bin makes psi_from_reference return 0.0 rather than
        # dividing by a zero-count bin.
        breakpoints = np.array([-np.inf, np.inf])
    else:
        breakpoints = breakpoints.copy()
        breakpoints[0] = -np.inf
        breakpoints[-1] = np.inf
    expected_counts, _ = np.histogram(expected, bins=breakpoints)
    expected_pct = expected_counts / expected_counts.sum()
    return {"edges": breakpoints.tolist(), "expected_pct": expected_pct.tolist()}


def psi_from_reference(reference: dict, actual: Sequence[float], smoothing: float | None = None) -> float:
    """PSI of `actual` against a persisted `decile_reference(...)` result --
    the standard formula, `sum((actual_pct - expected_pct) * ln(actual_pct
    / expected_pct))` over the reference's own bins. Never touches the
    original training sample: everything needed lives in `reference`.

    `smoothing` (A29) : pseudo-effectif ajouté à chaque bac de `actual` (lissage additif) ; None = ancienne convention (bac vide
    remplacé par 1e-4), gardée pour relire les mesures enregistrées."""
    actual = np.asarray(actual, dtype=float)
    actual = actual[np.isfinite(actual)] if smoothing is not None else actual
    edges = np.asarray(reference["edges"], dtype=float)
    expected_pct = np.asarray(reference["expected_pct"], dtype=float)

    actual_counts, _ = np.histogram(actual, bins=edges)
    eps = 1e-4  # avoids log(0)/division-by-zero on an empty bin, standard PSI convention
    expected_pct = np.where(expected_pct == 0, eps, expected_pct)
    if smoothing is not None:
        actual_pct = (actual_counts + smoothing) / (actual_counts.sum() + smoothing * len(actual_counts))
    else:
        actual_pct = actual_counts / actual_counts.sum()
        actual_pct = np.where(actual_pct == 0, eps, actual_pct)
    return float(np.sum((actual_pct - expected_pct) * np.log(actual_pct / expected_pct)))


def psi_null_threshold(reference: dict, history: Sequence[float], window: int, smoothing: float = PSI_SMOOTHING,
                       q: float = PSI_NULL_QUANTILE, min_windows: int = PSI_MIN_NULL_WINDOWS) -> float | None:
    """A29 : seuil de PSI propre à une variable, le quantile `q` des PSI de ses fenêtres de `window` lignes consécutives SANS
    recouvrement prises dans `history` (son passé), jamais sous `PSI_ALERT_THRESHOLD`. Tient compte à la fois du petit nombre de
    lignes et de la persistance de la variable. None avec moins de `min_windows` fenêtres (historique trop court)."""
    x = np.asarray(history, dtype=float)
    x = x[np.isfinite(x)]
    n_windows = len(x) // max(int(window), 1)
    if n_windows < min_windows:
        return None
    start = len(x) - n_windows * window                 # fenêtres alignées sur la fin : les plus récentes d'abord gardées
    psis = [psi_from_reference(reference, x[start + k * window:start + (k + 1) * window], smoothing=smoothing) for k in range(n_windows)]
    return max(PSI_ALERT_THRESHOLD, float(np.quantile(psis, q)))


def data_drift_status(psi: float, warn: float = PSI_WARN_THRESHOLD,
                       alert: float = PSI_ALERT_THRESHOLD) -> str:
    if psi < warn:
        return "stable"
    if psi < alert:
        return "attention"
    return "significant"


def page_hinkley_test(hits: Sequence[int], delta: float = PAGE_HINKLEY_DELTA,
                       lambda_threshold: float = PAGE_HINKLEY_LAMBDA, return_path: bool = False) -> dict:
    """Standard incremental Page-Hinkley test for an increase in the mean
    of the ERROR series `1 - hit` (PH detects a rise in mean; a concept
    drift here means hit rate falling, i.e. errors rising). `hits` is the
    realized 1/0 outcome of each directional call, oldest first.

    A stopping rule: the alarm is the FIRST time the statistic crosses
    `lambda_threshold` (`detected_at`, 0-based index in `hits`) and stays
    raised -- it was read at the last point only, so an alarm could appear
    then vanish from one day to the next as the running mean caught up.

    `return_path` (D29) : ajoute `path`, la statistique après chaque appel, et `threshold`, pour la tracer avec son seuil."""
    path: list[float] = []
    mean_error = 0.0
    cumulative = 0.0
    min_cumulative = 0.0
    ph_value = 0.0
    detected_at = None
    n = 0
    for h in hits:
        error = 1 - h
        n += 1
        mean_error += (error - mean_error) / n
        cumulative += error - mean_error - delta
        min_cumulative = min(min_cumulative, cumulative)
        ph_value = cumulative - min_cumulative
        if return_path:
            path.append(float(ph_value))
        if detected_at is None and ph_value > lambda_threshold:
            detected_at = n - 1
    out = {
        "ph_value": float(ph_value),
        "drift_detected": detected_at is not None,
        "detected_at": detected_at,
        "n": n,
        "mean_error_rate": float(mean_error),
    }
    if return_path:
        out.update(path=path, threshold=float(lambda_threshold))
    return out


def adwin_test(hits: Sequence[int], delta: float = ADWIN_DELTA, min_side: int = ADWIN_MIN_SIDE) -> dict:
    """I23 : ADWIN sur la série des réussites (1/0, la plus ancienne d'abord), en règle d'arrêt : à chaque appel, la fenêtre depuis le
    début est coupée en deux à toutes les places laissant `min_side` appels de chaque côté ; une rupture est déclarée dès que la
    réussite de la partie récente passe sous celle de l'ancienne de plus que eps = racine(ln(4 n / delta) / (2 m)), m = moyenne
    harmonique des deux effectifs. `{"drift_detected", "detected_at", "cut", "rate_before", "rate_after", "n"}`."""
    x = np.asarray(hits, dtype=float)
    out: dict = {"drift_detected": False, "detected_at": None, "cut": None, "rate_before": None, "rate_after": None, "n": len(x)}
    for t in range(2 * min_side - 1, len(x)):
        n = t + 1
        cs = np.cumsum(x[:n])
        n0 = np.arange(min_side, n - min_side + 1)
        m0 = cs[n0 - 1] / n0
        m1 = (cs[-1] - cs[n0 - 1]) / (n - n0)
        eps = np.sqrt(np.log(4 * n / delta) / (2 / (1 / n0 + 1 / (n - n0))))
        gap = (m0 - m1) - eps
        if (gap > 0).any():
            k = int(np.argmax(gap))
            out.update(drift_detected=True, detected_at=t, cut=int(n0[k]), rate_before=round(float(m0[k]), 4),
                       rate_after=round(float(m1[k]), 4))
            break
    return out


# ------------------------------------------------------------------------------------------------------- validation adverse (QT38)
ADVERSARIAL_BLOCKS = 4                 # chaque côté est coupé en blocs de dates consécutives : des lignes voisines ne sont pas des témoins
ADVERSARIAL_REFERENCE = 3              # la référence couvre trois fois la fenêtre récente
ADVERSARIAL_MIN_NULL = 10
ADVERSARIAL_MAX_NULL = 40


def _separation(X: np.ndarray, is_recent: np.ndarray, blocks: np.ndarray, seed: int) -> tuple[float, np.ndarray]:
    """AUC hors échantillon d'un petit modèle qui devine si une ligne est récente, et l'importance qu'il donne à chaque variable."""
    from lightgbm import LGBMClassifier
    from sklearn.metrics import roc_auc_score

    score, importance = np.zeros(len(X)), np.zeros(X.shape[1])
    for b in range(ADVERSARIAL_BLOCKS):
        out = blocks == b
        model = LGBMClassifier(n_estimators=30, max_depth=3, num_leaves=7, learning_rate=0.1, min_child_samples=5, class_weight="balanced",
                               importance_type="gain", random_state=seed, n_jobs=1, verbose=-1)
        model.fit(X[~out], is_recent[~out])
        score[out] = model.predict_proba(X[out])[:, 1]
        importance += model.feature_importances_
    aucs = [roc_auc_score(is_recent[blocks == b], score[blocks == b]) for b in range(ADVERSARIAL_BLOCKS)]
    return float(np.mean(aucs)), importance / max(importance.sum(), 1e-12)


def adversarial_validation(X: np.ndarray, window: int, names: Sequence[str] | None = None, alpha: float = 0.05, seed: int = 0,
                           top: int = 5) -> dict | None:
    """Un modèle sait-il distinguer les `window` dernières lignes des précédentes ? Le PSI lit une variable à la fois ; celui-ci voit aussi un
    changement qui ne se lit que dans leur combinaison. `X` : variables du modèle, dans l'ordre des dates.

    Des variables persistantes rendent TOUTE période reconnaissable : une AUC de 0,9 ne prouve rien. Elle est donc comparée à celles de fenêtres
    passées de même longueur, chacune contre ce qui la précède. `p_value` = part (corrigée) de ces fenêtres au moins aussi reconnaissables ;
    `shifted` quand elle ne dépasse pas `alpha`. Avec moins de 19 fenêtres passées, 5 % est hors d'atteinte : `shifted` reste faux.

    None quand l'historique est trop court. INFORMATIF : un décalage des variables n'est pas une perte de précision."""
    X = np.asarray(X, dtype=float)
    span = window * (1 + ADVERSARIAL_REFERENCE)
    # fenêtres passées sans recouvrement avec la fenêtre récente ni entre elles
    ends = [len(X) - window * k for k in range(1, ADVERSARIAL_MAX_NULL + 1) if len(X) - window * k >= span]
    if window < 5 * ADVERSARIAL_BLOCKS or len(X) < span or len(ends) < ADVERSARIAL_MIN_NULL:
        return None
    reference = window * ADVERSARIAL_REFERENCE
    is_recent = np.r_[np.zeros(reference), np.ones(window)].astype(int)
    blocks = np.r_[np.arange(reference) * ADVERSARIAL_BLOCKS // reference, np.arange(window) * ADVERSARIAL_BLOCKS // window]

    def at(end: int) -> tuple[float, np.ndarray]:
        return _separation(X[end - span:end], is_recent, blocks, seed)

    auc, importance = at(len(X))
    null = np.array([at(end)[0] for end in ends])
    p_value = float((1 + (null >= auc).sum()) / (1 + len(null)))
    order = np.argsort(-importance, kind="stable")[:top]
    return {"auc": auc, "usual_auc": float(np.median(null)), "p_value": p_value, "shifted": p_value <= alpha, "n_past_windows": len(null),
            "top": [{"feature": names[i] if names is not None else int(i), "share": float(importance[i])} for i in order if importance[i] > 0]}
