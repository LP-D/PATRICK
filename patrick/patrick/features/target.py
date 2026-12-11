"""4-class direction/amplitude target (DOWN_FORT/DOWN_FAIBLE/UP_FAIBLE/UP_FORT)
with causal, regime-conditional thresholds -- logic established throughout
the VIX project (`build_target`), generalized: the series is no longer
hardcoded to the VIX.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

TARGET_COL = "target_class"

VOL_WINDOW = 60
VOL_MIN_PERIODS = 20


@dataclass(frozen=True)
class TargetSpec:
    """Définition de la cible. La valeur par défaut est la méthode 1 (historique) ; `METHOD_2` est la méthode 2 (ADR 0008).

    - `flat_vol_mult` : `None` = jour « plat » si |rendement| < `flat_thr` (seuil absolu, tel quel pour tous les actifs et
      horizons) ; sinon si |rendement| < `flat_vol_mult` x volatilité réalisée causale x racine(horizon).
    - `regime_basis` : `"level"` = terciles du NIVEAU du prix (héritage du VIX : pour une action en tendance presque tout le test
      tombe en « STRESS ») ; `"volatility"` = terciles de la volatilité réalisée sur 60 jours (connue à la date, ajustée sur le train).
    - `keep_flat` : les jours plats restent dans les lignes étiquetées (le jeu d'évaluation est celui du live, qui juge tous les
      jours) ; ils sont écartés de l'ENTRAÎNEMENT et de l'ajustement des seuils par `target.attrs["flat"]`.
    - `drop_stale` : avec `keep_flat`, un rendement EXACTEMENT nul (cours figé) sort aussi des lignes évaluées : le réel ne le juge pas
      (`live/predict._realised_outcome`), l'évaluation ne doit pas le compter « hausse faible ».
    - `sign_first` : le signe du rendement donne la direction, les bornes seulement la force (`classify_return`) ; vrai pour un run
      neuf (`validation.sign_first_classes`), faux pour tout run enregistré avant, qui se rejoue à l'identique."""
    flat_vol_mult: float | None = None
    regime_basis: str = "level"
    keep_flat: bool = False
    drop_stale: bool = False
    sign_first: bool = False
    barrier: bool = False          # I8 : étiquette à triple barrière (`apply_triple_barrier`), cible brute seulement
    class_quantiles: tuple[float, float] = (0.25, 0.75)    # A34 : bornes faible / fort (ADR 0008) ; autre valeur pour la mesure de sensibilité seulement


METHOD_1 = TargetSpec()
METHOD_2 = TargetSpec(flat_vol_mult=0.25, regime_basis="volatility", keep_flat=True)


def spec_for(config) -> TargetSpec:
    """Définition de cible d'un run : la méthode 1 pour tout run enregistré avant `validation.method_version`, la méthode 2 pour un
    run neuf. Une cible dont le NIVEAU est le risque (indices de volatilité) garde des régimes par niveau."""
    validation = getattr(config, "validation", None)
    sign_first = bool(getattr(validation, "sign_first_classes", False))
    if getattr(validation, "method_version", 1) < 2:
        return replace(METHOD_1, sign_first=True) if sign_first else METHOD_1
    from patrick.data.session_calendar import untradable_kind

    obj = config.objective
    drop_stale = bool(getattr(config.validation, "drop_stale_returns", False))
    if untradable_kind(obj.target_symbol, obj.target_source) == "volatility":
        return TargetSpec(METHOD_2.flat_vol_mult, "level", True, drop_stale, sign_first)
    basis = "hmm" if getattr(validation, "regime_method", "terciles") == "hmm" else METHOD_2.regime_basis    # I21
    barrier = getattr(validation, "label_method", "horizon") == "triple_barrier" and obj.target_kind == "raw"    # I8
    return replace(METHOD_2, regime_basis=basis, drop_stale=drop_stale, sign_first=sign_first, barrier=barrier)


def trailing_volatility(s: pd.Series) -> pd.Series:
    """Écart-type des rendements quotidiens sur `VOL_WINDOW` jours, causal ; les premières lignes (moins de `VOL_MIN_PERIODS`
    rendements) prennent l'écart-type cumulé, jamais une valeur future."""
    r1 = s.pct_change()
    vol = r1.rolling(VOL_WINDOW, min_periods=VOL_MIN_PERIODS).std()
    return vol.fillna(r1.expanding(min_periods=5).std())


def non_flat_mask(target: pd.Series) -> np.ndarray:
    """Lignes de `target` utilisables pour l'ENTRAÎNEMENT : toutes, sauf (méthode 2) les jours plats que l'évaluation garde."""
    flat = target.attrs.get("flat")
    if flat is None:
        return np.ones(len(target), dtype=bool)
    return ~flat.reindex(target.index).fillna(False).to_numpy(dtype=bool)


def apply_triple_barrier(target: pd.Series, s: pd.Series, horizon: int) -> pd.Series:
    """I8 (200 idées, 2026-12-11) : classes à triple barrière (`features/triple_barrier.py`), ramenées aux 4 classes habituelles pour que
    tout l'aval les lise sans changement : barrière haute touchée la première = hausse forte (3), basse = baisse forte (0), échéance
    atteinte sans toucher = hausse faible (2) ou baisse faible (1) selon le signe du rendement à l'horizon. Barrières à ± une volatilité
    de l'horizon (volatilité journalière connue en t × racine de h). Les dates sans volatilité connue gardent leur classe d'horizon.
    Ce que l'aval lit différemment : une ligne « baisse forte » dont le cours remonte avant l'échéance (et l'inverse) ; le suivi live,
    qui juge au signe du rendement à l'horizon, la compte comme une erreur de direction (KNOWN_ISSUES, paquet 15)."""
    from patrick.features.triple_barrier import daily_volatility, triple_barrier_labels

    vol = daily_volatility(s) * np.sqrt(horizon)
    labels = triple_barrier_labels(s.where(s > 0).dropna(), horizon, vol=vol)
    barrier = labels["barrier"].reindex(target.index)
    path_ret = labels["ret"].reindex(target.index)
    out = target.copy()
    out[barrier == "upper"] = 3
    out[barrier == "lower"] = 0
    vertical = barrier == "vertical"
    out[vertical] = np.where(path_ret[vertical] >= 0, 2, 1)
    out.attrs = dict(target.attrs)
    out.attrs["barrier"] = barrier
    return out


HMM_REGIMES = ("CALM", "NORMAL", "STRESS")


def hmm_regimes(s: pd.Series, split_idx: int) -> pd.Series | None:
    """I21 (200 idées, 2026-12-11) : régime de chaque date = l'état le plus probable d'un modèle de Markov caché gaussien à 3 états
    (variance croissante : CALM, NORMAL, STRESS), probabilités FILTRÉES (rien après la date), modèle ajusté sur `s[:split_idx]`.
    Les dates d'avant la première estimation prennent les terciles de volatilité ; None si l'ajustement échoue (terciles partout)."""
    from patrick.features.vol_models import hmm_filtered_states

    states = hmm_filtered_states(s, n_states=3, fit_end_idx=split_idx)
    if states is None:
        return None
    labels = pd.Series(np.array(HMM_REGIMES, dtype=object)[states.to_numpy().argmax(axis=1)], index=states.index)
    fallback = regime_series(s, split_idx, replace(METHOD_2, regime_basis="volatility"))
    return labels.reindex(s.index).fillna(fallback)


def regime_series(s: pd.Series, split_idx: int, spec: TargetSpec = METHOD_1, fit_dates: pd.Index | None = None) -> pd.Series:
    """CALM / NORMAL / STRESS de chaque date ; seuils (terciles) ajustés sur `s[:split_idx]` seulement, ou sur les seules dates
    `fit_dates` quand l'entraînement n'est pas un préfixe (CPCV : complément de groupes de test dispersés)."""
    if spec.regime_basis == "hmm" and fit_dates is None:
        hmm = hmm_regimes(s, split_idx)
        if hmm is not None:
            return hmm
    basis = trailing_volatility(s) if spec.regime_basis in ("volatility", "hmm") else s
    basis_tr = basis.loc[basis.index.isin(fit_dates)] if fit_dates is not None else basis.iloc[:split_idx]
    calm_thr = basis_tr.quantile(0.33)
    stress_thr = basis_tr.quantile(0.67)
    regime = pd.Series("NORMAL", index=s.index)
    regime[basis < calm_thr] = "CALM"
    regime[basis >= stress_thr] = "STRESS"
    return regime


def build_target(series: pd.Series, horizon: int, split_idx: int,
                  flat_thr: float = 0.003, ret: pd.Series | None = None,
                  spec: TargetSpec = METHOD_1, fit_dates: pd.Index | None = None) -> tuple[pd.Series, pd.Series, dict]:
    """Returns (target, regime_by_date, thresholds_by_regime). Regime
    thresholds (CALM/NORMAL/STRESS, 33%/67% quantiles of `spec.regime_basis`)
    and classification thresholds (25%/75% quantiles of the return, per
    regime) are fitted solely on `series[:split_idx]` (the fold's train set)
    -- no future leak.

    C41 (200 idées) : the regime basis depends on the method. Method 1
    (`METHOD_1`, every run recorded before ADR 0008) cuts the terciles on the
    price LEVEL; method 2 (`METHOD_2`, every new run) cuts them on the
    trailing realised VOLATILITY (`trailing_volatility`, causal), keeps the
    flat moves as a class (`keep_flat`) and sets the flat band at
    `flat_vol_mult` x volatility instead of the fixed `flat_thr`. With
    `sign_first`, the sign of the return gives the direction and the bounds
    only the strength (`classify_return`).

    `ret` (optional): forward return over `horizon` already computed by the
    caller and indexed like `series` (e.g. the excess return over a benchmark,
    `features/alpha_target.py`); by default the raw return of `series`. The
    regime and the purge of the last `horizon` points are unchanged.

    Phase 0 (correctness): classification thresholds used to be fitted on
    `ret.loc[ret.index < cut_date]`, but `ret[d] = s[d+horizon]/s[d] - 1` --
    for dates `d` within the `horizon` last points before `cut_date`, this
    window overruns into the test set, so `ret[d]` (and by extension the
    quantiles fitted on it) is partly informed by post-cut values, even when
    excluding `d` itself. This is a leak distinct from the one
    `validation/purge.py` fixes (which only acts downstream, on already-
    built train ROWS, not on the threshold computation itself) -- detected
    by the future-corruption test (`tests/pipeline/test_leakage.py`). `ret_tr`
    therefore also excludes these last `horizon` points: only label windows
    entirely before `cut_date` contribute to the threshold fit.

    `fit_dates` (CPCV, audit 2026-10-19) : l'entraînement n'est pas un préfixe mais le complément, purgé et sous embargo, des groupes
    de test d'une combinaison (`validation/cpcv.build_split`). Les seuils de classe et les régimes sont alors ajustés sur ces seules
    dates (la purge de `build_split` écarte déjà les fenêtres de label qui touchent un groupe de test) ; `split_idx` est ignoré.

    C9 (200 idées) : les valeurs manquantes intérieures prennent la dernière valeur connue, jamais une valeur future (`bfill` retiré) ;
    avant la première valeur connue, pas de rendement donc pas d'étiquette. Sans effet sur une cible ingérée (`data/ingest.py` coupe
    l'historique à sa première cotation) ; une série qui commencerait plus tard ne reçoit plus de rendements nuls inventés."""
    s = series.ffill()
    regime = regime_series(s, split_idx, spec, fit_dates)
    custom_ret = ret is not None

    ret = (s.shift(-horizon) / s) - 1 if ret is None else ret.reindex(s.index)
    if spec.flat_vol_mult is None:
        flat = ret.abs() < flat_thr
    else:
        flat = ret.abs() < spec.flat_vol_mult * trailing_volatility(s) * (horizon ** 0.5)
    ret_all = ret.dropna()
    flat_all = flat.reindex(ret_all.index).fillna(False)
    ret_fit = ret_all.loc[~flat_all]          # les seuils et l'entraînement ne voient jamais les jours plats
    if spec.keep_flat:
        ret = ret_all.loc[ret_all != 0] if spec.drop_stale else ret_all
    else:
        ret = ret_fit
    reg_r = regime.reindex(ret.index)

    if fit_dates is not None:
        ret_tr = ret_fit.loc[ret_fit.index.isin(fit_dates)]
    else:
        safe_fit_idx = max(split_idx - horizon, 0)
        safe_fit_cut_date = s.index[safe_fit_idx]
        ret_tr = ret_fit.loc[ret_fit.index < safe_fit_cut_date]
    reg_tr = regime.reindex(ret_tr.index)

    q_lo, q_hi = spec.class_quantiles
    thr = {}
    for reg in ["CALM", "NORMAL", "STRESS"]:
        sub = ret_tr[reg_tr == reg]
        thr[reg] = (
            sub.quantile(q_lo) if len(sub) >= 20 else ret_tr.quantile(q_lo),
            sub.quantile(q_hi) if len(sub) >= 20 else ret_tr.quantile(q_hi),
        )
    thr["GLOBAL"] = (ret_tr.quantile(q_lo), ret_tr.quantile(q_hi))

    target = pd.Series(
        [classify_return(r, reg_r[i], thr, spec.sign_first) for i, r in ret.items()], index=ret.index, name=TARGET_COL
    )
    if spec.barrier and not custom_ret:
        target = apply_triple_barrier(target, s, horizon)
    if spec.keep_flat:
        target.attrs["flat"] = flat_all.reindex(target.index).fillna(False)
    # Objectif « valeur exacte » (`models/value.py`) : le rendement à l'horizon lui-même, et les bornes de classe (q25, q75) de chaque
    # ligne (celles de son régime), qui changent un rendement prédit en probabilités des 4 classes. Mêmes lignes que la cible.
    target.attrs["ret"] = ret.astype(float)
    bounds = [thr.get(reg, thr["GLOBAL"]) for reg in reg_r.reindex(ret.index).fillna("GLOBAL")]
    target.attrs["bounds"] = pd.DataFrame(bounds, index=ret.index, columns=["lo", "hi"], dtype=float)
    return target, reg_r, thr


def live_class_thresholds(series: pd.Series, horizon: int,
                          flat_thr: float = 0.003, ret: pd.Series | None = None,
                          spec: TargetSpec = METHOD_1) -> tuple[float, float]:
    """Seuils (q25, q75) du rendement a `horizon` pour le regime du DERNIER
    point de `series`, ajustes uniquement sur ce qui est deja connu a cette
    date (meme logique causale que `build_target`, appelee avec `split_idx =
    len(series)` : les fenetres de label qui debordent apres le dernier point
    sont exclues). Sert au suivi live : la classe realisee d'un signal est
    jugee avec les seuils d'AUJOURD'HUI, jamais avec ceux du futur."""
    s = series.ffill()
    _, _, thr = build_target(s, horizon, len(s), flat_thr, ret=ret, spec=spec)
    regime = regime_series(s, len(s), spec).iloc[-1]
    lo, hi = thr.get(regime, thr["GLOBAL"])
    return float(lo), float(hi)


def classify_return(r: float, reg: str, thr: dict, sign_first: bool = True) -> int:
    """Classe d'un rendement : le SIGNE donne la direction, les bornes (q25, q75) du régime seulement la force.

    `sign_first=False` : règle d'avant le 2026-12-06, rejouée pour les runs enregistrés avant (`TargetSpec.sign_first`). `r < q25` y
    passait avant le signe : quand q25 > 0 (tendance forte, horizons longs : 81 % de hausses à 252 jours sur le S&P 500), un rendement
    POSITIF sous q25 devenait « baisse forte », compté comme une BAISSE par F1_dir et Acc_dir ; un régime inconnu prenait (0, 0) au lieu
    des bornes globales. Le suivi live juge toujours la classe réalisée par le signe (défaut)."""
    if not sign_first:
        q25, q75 = thr.get(reg, (0, 0))
        if r < q25:
            return 0
        if r < 0:
            return 1
        if r < q75:
            return 2
        return 3
    q25, q75 = thr.get(reg, thr.get("GLOBAL", (0.0, 0.0)))
    if r < 0:
        return 0 if r < q25 else 1
    return 3 if r >= q75 else 2
