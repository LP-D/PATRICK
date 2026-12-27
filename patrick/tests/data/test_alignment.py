"""Garde anti-fuite temporelle (`data/alignment.py`).

Les trois cas réels qui ont produit des F1 de 0,95 à 1,00 : une cible FRED quotidienne publiée à J+1 (SP500 contre ^GSPC,
corrélation 1,000), un taux (DGS10 contre ^TNX, 0,97), et un horodatage fournisseur décalé (EURUSD=X contre DX-Y.NYB,
-0,40). Les données sont synthétiques : un marché qui fait une marche aléatoire, une cible qui en est l'écho.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import AlignmentSpec, ObjectiveConfig, UniverseConfig
from patrick.data import alignment, publication_lag
from patrick.validation import suspicion


def _walk(n, seed, vol=0.01):
    rng = np.random.default_rng(seed)
    return np.exp(np.cumsum(rng.normal(0, vol, n)))


def _market(n=1500, seed=0):
    idx = pd.bdate_range("2015-01-01", periods=n)
    return idx, pd.Series(100 * _walk(n, seed), index=idx)


def _frame_fred_target():
    """Le marché `IDX_GSPC` ; la cible FRED `SP500` = le même prix mais publiée à J+1 (F01)."""
    idx, price = _market()
    return pd.DataFrame({"SP500": price.shift(1), "IDX_GSPC": price, "OTHER": 50 * _walk(len(idx), 3)}, index=idx)


def _objective(symbol, source, **kw):
    return ObjectiveConfig(target_symbol=symbol, target_source=source, **kw)


def _label_corr(df, target_col, feature_col):
    """Corrélation entre le label (variation future de la cible) et la variation du jour de la feature."""
    label = df[target_col].shift(-1) - df[target_col]
    return label.corr(df[feature_col].diff())


def test_the_published_fred_target_is_an_echo_of_the_market_before_the_guard():
    df = _frame_fred_target()
    assert _label_corr(df, "SP500", "IDX_GSPC") > 0.99


def test_a_fred_target_delays_every_market_series_by_its_publication_delay():
    df = _frame_fred_target()
    spec = alignment.decide(df, _objective("SP500", "fred"), UniverseConfig(yf_tickers=["^GSPC", "OTHER"]), 15)
    assert spec.version == alignment.ALIGNMENT_VERSION
    assert spec.column_lags == {"IDX_GSPC": 1, "OTHER": 1}
    out = alignment.apply_spec(df, spec)
    assert abs(_label_corr(out, "SP500", "IDX_GSPC")) < 0.1
    assert out["SP500"].equals(df["SP500"])     # la cible n'est jamais touchée


def test_the_delay_follows_the_series_publication_calendar():
    daily = pd.bdate_range("2020-01-01", periods=300)
    assert publication_lag.publication_delay_bars("DGS10", daily) == 1
    assert publication_lag.publication_delay_bars("DCOILWTICO", daily) == 7          # EIA, hebdomadaire
    assert publication_lag.publication_delay_bars("NFCI", daily) == 5                # hebdo, +7 jours
    assert publication_lag.publication_delay_bars("CPIAUCSL", daily) == 14           # +20 jours calendaires
    assert publication_lag.publication_delay_bars("GDP", daily) == 21                # +30 jours


def test_the_reference_date_audit_mode_gets_no_publication_delay():
    idx, price = _market()
    df = pd.DataFrame({"SP500": price, "IDX_GSPC": price * 1.01 + _walk(len(idx), 4)}, index=idx)
    uni = UniverseConfig(yf_tickers=["^GSPC"], fred_point_in_time="reference_date")
    spec = alignment.decide(df, _objective("SP500", "fred"), uni, 15)
    assert not spec.column_lags


def test_a_provider_timestamp_shift_is_found_and_lagged_by_the_audit():
    """DX-Y.NYB daté J contient le mouvement d'EURUSD=X daté J+1 (cas réel, corrélation -0,40)."""
    idx, price = _market(seed=5)
    dxy = 10000 / price.shift(-1)          # DXY(J) = information de J+1 de la cible, en sens inverse
    noise = pd.Series(_walk(len(idx), 9), index=idx)
    df = pd.DataFrame({"EURUSD=X": price, "DX_Y.NYB": dxy, "NOISE": noise}, index=idx).dropna()
    obj = _objective("EURUSD=X", "yfinance")
    uni = UniverseConfig(yf_tickers=["DX-Y.NYB", "NOISE"])

    spec = alignment.decide(df, obj, uni, 15)

    assert spec.column_lags == {"DX_Y.NYB": 1}
    assert "NOISE" not in spec.column_lags
    assert "corrélation de rang" in spec.reasons["DX_Y.NYB"]
    assert abs(_label_corr(alignment.apply_spec(df, spec), "EURUSD=X", "DX_Y.NYB")) < 0.2


def test_a_leak_that_delays_cannot_fix_is_dropped_after_two_extra_bars(monkeypatch):
    idx, price = _market(seed=1)
    df = pd.DataFrame({"T": price, "STUBBORN": price * 2}, index=idx)
    monkeypatch.setattr(alignment, "leaking_columns",
                        lambda frame, target, cols, cutoff=None, threshold=0.3: {"STUBBORN": 0.9} if "STUBBORN" in cols else {})
    spec = alignment.decide(df, _objective("T", "yfinance"), UniverseConfig(yf_tickers=["STUBBORN"]), 15)
    assert spec.dropped == ["STUBBORN"] and "STUBBORN" not in spec.column_lags
    assert "retirée" in spec.reasons["STUBBORN"]
    assert "STUBBORN" not in alignment.apply_spec(df, spec).columns


def test_an_honest_market_is_left_alone():
    idx, price = _market(seed=2)
    other = pd.Series(_walk(len(idx), 8), index=idx)
    df = pd.DataFrame({"T": price, "A": other, "B": other * 2 + 1}, index=idx)
    spec = alignment.decide(df, _objective("T", "yfinance"), UniverseConfig(yf_tickers=["A", "B"]), 15)
    assert not spec.column_lags and not spec.dropped


def test_the_holdout_never_influences_the_audit():
    idx, price = _market(seed=4)
    other = pd.Series(_walk(len(idx), 6), index=idx)
    leak_in_holdout = other.copy()
    cut = idx[-300]
    # la fuite n'existe que dans les 300 dernières barres (≈ le holdout de 15 mois) : l'audit ne doit pas la voir
    leak_in_holdout.loc[cut:] = price.shift(-1).loc[cut:].values
    df = pd.DataFrame({"T": price, "H": leak_in_holdout}, index=idx).dropna()
    spec = alignment.decide(df, _objective("T", "yfinance"), UniverseConfig(yf_tickers=["H"]), 15)
    assert not spec.column_lags


def test_the_alpha_benchmark_and_the_target_keep_their_calendar():
    df = _frame_fred_target().rename(columns={"OTHER": "BENCH"})
    obj = ObjectiveConfig(target_symbol="^GSPC", target_source="yfinance", target_kind="alpha", benchmark="BENCH")
    spec = alignment.decide(df, obj, UniverseConfig(yf_tickers=["BENCH", "^GSPC"]), 15)
    assert "BENCH" not in spec.column_lags and "IDX_GSPC" not in spec.column_lags


def test_a_run_without_alignment_keeps_its_original_inputs():
    df = _frame_fred_target()
    assert alignment.apply_spec(df, AlignmentSpec()) is df
    assert alignment.apply_spec(df, None) is df


def test_the_spec_roundtrips_through_the_run_config():
    spec = AlignmentSpec(version=1, column_lags={"IDX_GSPC": 1}, dropped=["X"], reasons={"IDX_GSPC": "r"})
    obj = ObjectiveConfig(target_symbol="SP500", target_source="fred", alignment=spec)
    again = ObjectiveConfig.model_validate_json(obj.model_dump_json())
    assert again.alignment == spec
    legacy = ObjectiveConfig.model_validate({"target_symbol": "SP500", "target_source": "fred"})
    assert legacy.alignment.version == 0 and legacy.leak_guard is True


def test_describe_lists_one_data_quality_row_per_touched_column():
    spec = AlignmentSpec(version=1, column_lags={"A": 2}, dropped=["B"], reasons={"A": "x", "B": "y"})
    rows = alignment.describe(spec)
    assert [(r["series"], r["reason"]) for r in rows] == [("A", "alignement_temporel"), ("B", "alignement_temporel")]
    assert "retardée de 2" in rows[0]["detail"] and "retirée" in rows[1]["detail"]


@pytest.mark.parametrize("metrics, expected", [
    ({"F1_dir": 0.99}, True), ({"F1_dir": 0.80}, True), ({"F1_dir": 0.62, "AUC_ovr_4cls": 0.9}, True),
    ({"F1_dir": 0.62, "AUC_ovr_4cls": 0.60}, False), ({}, False), (None, False), ({"F1_dir": float("nan")}, False),
])
def test_suspicion_thresholds(metrics, expected):
    assert bool(suspicion.suspect_reason(metrics)) is expected


# --------------------------------------------------------------------------- lignes datées dans le futur

def test_a_fred_target_on_its_publication_dates_creates_future_rows_that_the_guard_removes():
    """DCOILWTICO : dernier relevé daté +7 jours ouvrés, donc après aujourd'hui. Aucune information n'existe à ces dates."""
    idx = pd.bdate_range("2026-09-01", "2026-10-16")
    df = pd.DataFrame({"T": np.arange(len(idx), dtype=float), "M": np.arange(len(idx), dtype=float)}, index=idx)
    today = pd.Timestamp("2026-10-09")
    out = alignment.drop_future_rows(df, today)
    assert out.index.max() == today and len(out) == len(df.loc[:today])
    assert alignment.drop_future_rows(df.loc[:today], today) is not None
    assert alignment.drop_future_rows(df.loc[:today], today).index.max() == today


def test_the_spec_removes_future_rows_only_for_new_runs():
    idx = pd.bdate_range("2026-09-01", "2036-01-01")                    # toujours au-delà d'aujourd'hui
    df = pd.DataFrame({"T": 1.0}, index=idx)
    legacy = alignment.apply_spec(df, AlignmentSpec())
    assert legacy is df                                                   # un ancien run garde exactement ses entrées
    current = alignment.apply_spec(df, AlignmentSpec(version=1, drop_future=True))
    assert current.index.max() <= pd.Timestamp.today().normalize() < df.index.max()


def test_decide_marks_new_runs_to_drop_future_rows():
    df = _frame_fred_target()
    spec = alignment.decide(df, _objective("SP500", "fred"), UniverseConfig(yf_tickers=["^GSPC"]), 15)
    assert spec.drop_future is True


# --------------------------------------------------------------------------- audit statistique et séries FRED (ADR 0007)

def test_the_audit_threshold_is_five_standard_errors_with_a_floor():
    assert alignment.audit_threshold(250) == pytest.approx(5 / np.sqrt(250))
    assert alignment.audit_threshold(4000) == alignment.AUDIT_CORR_FLOOR == 0.10
    assert alignment.audit_threshold(0) > 0.10


def _leaky_column(price: pd.Series, strength: float, seed: int) -> pd.Series:
    """Série dont la variation du jour contient `strength` fois la variation future de la cible, noyée dans du bruit."""
    rng = np.random.default_rng(seed)
    fwd = (price.shift(-1) - price).fillna(0.0)
    noise = pd.Series(rng.normal(0, fwd.std(), len(price)), index=price.index)
    return (strength * fwd + noise).cumsum() + 100


def test_a_moderate_leak_below_the_old_fixed_threshold_is_now_found():
    idx, price = _market(n=3000, seed=11)
    df = pd.DataFrame({"T": price, "LEAKY": _leaky_column(price, 0.2, 1), "NOISE": 50 * _walk(len(idx), 5)}, index=idx)
    corrs = alignment.leaking_columns(df, "T", ["LEAKY", "NOISE"], threshold=alignment.AUDIT_CORR_THRESHOLD)
    assert corrs == {}                                                       # l'ancien seuil fixe de 0,30 laissait passer
    found = alignment.leaking_columns(df, "T", ["LEAKY", "NOISE"])
    assert "LEAKY" in found and "NOISE" not in found and 0.10 <= abs(found["LEAKY"]) < 0.30


def _fred_frame(target: str, n=600):
    idx, price = _market(n=n, seed=21)
    col = {"^N225": "IDX_N225", "^GSPC": "IDX_GSPC", "EURUSD=X": "EURUSD=X"}[target]
    return pd.DataFrame({col: price, "VIX": 20 * _walk(n, 7), "CPI": 250 * _walk(n, 8, 0.001)}, index=idx)


@pytest.mark.parametrize("target, delayed", [("^N225", True), ("^FCHI", True), ("EURUSD=X", True), ("^GSPC", False)])
def test_daily_fred_market_series_are_delayed_for_a_target_that_closes_before_the_us(target, delayed):
    from patrick.data.sources.yfinance_source import clean_symbol

    idx, price = _market(n=600, seed=21)
    df = pd.DataFrame({clean_symbol(target): price, "VIX": 20 * _walk(600, 7), "CPI": 250 * _walk(600, 8, 0.001)}, index=idx)
    uni = UniverseConfig(fred_series={"VIX": "VIXCLS", "CPI": "CPIAUCSL"}, fred_point_in_time="alfred")
    spec = alignment.decide(df, _objective(target, "yfinance", session_rule=2), uni, 15)
    assert (spec.column_lags.get("VIX") == 1) is delayed
    assert "CPI" not in spec.column_lags                                      # mensuelle : déjà décalée par sa publication
    if delayed:
        assert "connue après la clôture de la cible" in spec.reasons["VIX"]


def test_the_fred_rule_only_applies_to_alfred_first_releases():
    idx, price = _market(n=600, seed=21)
    df = pd.DataFrame({"IDX_N225": price, "VIX": 20 * _walk(600, 7)}, index=idx)
    for mode in ("publication_lag", "reference_date"):
        uni = UniverseConfig(fred_series={"VIX": "VIXCLS"}, fred_point_in_time=mode)
        assert "VIX" not in alignment.decide(df, _objective("^N225", "yfinance"), uni, 15).column_lags


# --- Fichiers importés (IM18) : le délai saisi par l'utilisateur n'est plus la seule protection ------------------------------------------

def _imported(lead: int, n: int = 1500, seed: int = 21):
    """La cible `T` et un fichier importé dont la valeur du jour J contient le mouvement de la cible daté J+`lead`."""
    idx, price = _market(n, seed)
    shifted = price.shift(-lead) if lead else pd.Series(_walk(n, 77), index=idx)
    return pd.DataFrame({"T": price, "user_pmi__v": shifted}, index=idx).ffill()


def _user_universe(**kw):
    return UniverseConfig(yf_tickers=[], fred_series={}, user_series={"user_pmi": 1}, **kw)


@pytest.mark.parametrize("source", ["yfinance", "fred"])
def test_an_imported_column_that_knows_the_next_day_is_delayed(source):
    df = _imported(1).rename(columns={"T": "DGS10"} if source == "fred" else {})
    spec = alignment.decide(df, _objective("DGS10" if source == "fred" else "T", source), _user_universe(), 15)
    assert spec.column_lags == {"user_pmi__v": 1} and not spec.dropped
    assert "corrélation de rang" in spec.reasons["user_pmi__v"]


def test_an_imported_column_dated_several_days_too_early_is_removed():
    """Trois ou quatre jours d'avance : l'audit des séries cotées, qui ne regarde que le lendemain, ne la verrait pas."""
    df = _imported(4)
    assert not alignment.leaking_columns(df, "T", ["user_pmi__v"])
    spec = alignment.decide(df, _objective("T", "yfinance"), _user_universe(), 15)
    assert spec.dropped == ["user_pmi__v"] and "user_pmi__v" not in alignment.apply_spec(df, spec).columns


def test_an_honest_imported_column_is_kept_as_it_is():
    spec = alignment.decide(_imported(0), _objective("T", "yfinance"), _user_universe(), 15)
    assert not spec.column_lags and not spec.dropped and not alignment.describe(spec)


def test_a_file_with_too_few_values_is_said_unchecked_not_clean():
    """Un fichier mensuel : moins de 250 variations, l'audit statistique ne peut rien en dire."""
    df = _imported(1)
    df["user_pmi__v"] = df["user_pmi__v"].where(np.arange(len(df)) % 21 == 0).ffill()
    spec = alignment.decide(df.dropna(), _objective("T", "yfinance"), _user_universe(), 15)
    assert not spec.column_lags and not spec.dropped
    [row] = alignment.describe(spec)
    assert row["series"] == "user_pmi__v" and "non vérifiée" in row["detail"]


def test_the_holdout_never_decides_for_an_imported_column():
    df = _imported(0)
    tail = df.index > df.index.max() - pd.DateOffset(months=15)
    df.loc[tail, "user_pmi__v"] = df["T"].shift(-1)[tail]
    spec = alignment.decide(df.ffill(), _objective("T", "yfinance"), _user_universe(), 15)
    assert not spec.column_lags and not spec.dropped


def test_a_run_without_imported_file_gets_the_same_decision():
    df = _imported(1).drop(columns="user_pmi__v")
    spec = alignment.decide(df, _objective("T", "yfinance"), UniverseConfig(yf_tickers=[]), 15)
    assert not spec.column_lags and not spec.dropped and not spec.reasons


# --- Toute la table est auditée (27/12/2026) : séries FRED d'une cible FRED, colonnes hors univers ---------------------------------------

def _rate_and_spread(same_day: bool):
    """`DGS10` publié à J+1 ; `SPREAD` (T10Y3M) = le même taux moins un taux court, publié le jour même ou lui aussi à J+1."""
    idx, rate = _market(seed=31)
    spread = rate - 20 * _walk(len(idx), 32, 0.002)
    return pd.DataFrame({"DGS10": rate.shift(1), "SPREAD": spread if same_day else spread.shift(1)}, index=idx).dropna()


def _rate_universe(mode="alfred"):
    return UniverseConfig(yf_tickers=[], fred_series={"SPREAD": "T10Y3M"}, fred_point_in_time=mode)


def test_a_fred_spread_published_before_a_fred_target_is_delayed():
    df = _rate_and_spread(same_day=True)
    assert _label_corr(df, "DGS10", "SPREAD") > 0.9
    spec = alignment.decide(df, _objective("DGS10", "fred"), _rate_universe(), 15)
    assert spec.column_lags == {"SPREAD": 1} and not spec.dropped
    assert abs(_label_corr(alignment.apply_spec(df, spec), "DGS10", "SPREAD")) < 0.1


def test_a_fred_spread_published_with_its_fred_target_is_left_alone():
    spec = alignment.decide(_rate_and_spread(same_day=False), _objective("DGS10", "fred"), _rate_universe("publication_lag"), 15)
    assert not spec.column_lags and not spec.dropped


def test_a_fred_spread_that_only_leaks_lately_is_delayed_too():
    """T10Y3M et T10Y2Y ne sont publiés le soir même que depuis juillet 2019 : la fuite ne se voit que dans la fin de l'historique."""
    late, honest = _rate_and_spread(same_day=True), _rate_and_spread(same_day=False)
    df = honest.copy()
    df.loc[df.index[-340]:, "SPREAD"] = late["SPREAD"]
    cutoff = df.index.max() - pd.DateOffset(months=15)
    assert not alignment.leaking_columns(df, "DGS10", ["SPREAD"], cutoff)
    assert alignment.decide(df, _objective("DGS10", "fred"), _rate_universe(), 15).column_lags == {"SPREAD": 1}


def test_a_daily_fred_series_is_delayed_by_its_lead_over_a_slower_fred_target():
    idx, price = _market(seed=35)
    df = pd.DataFrame({"DCOILWTICO": price, "VIX": 20 * _walk(len(idx), 36), "CPI": 250 * _walk(len(idx), 37, 0.001)}, index=idx)
    for mode, lag in (("alfred", 7), ("publication_lag", 6)):
        uni = UniverseConfig(yf_tickers=[], fred_series={"VIX": "VIXCLS", "CPI": "CPIAUCSL"}, fred_point_in_time=mode)
        assert alignment.decide(df, _objective("DCOILWTICO", "fred"), uni, 15).column_lags == {"VIX": lag}


def test_an_undeclared_column_is_delayed_like_a_market_series_for_a_fred_target():
    df = _frame_fred_target()
    spec = alignment.decide(df, _objective("SP500", "fred"), UniverseConfig(yf_tickers=["OTHER"], fred_series={}), 15)
    assert spec.column_lags == {"IDX_GSPC": 1, "OTHER": 1}


def test_an_undeclared_column_is_audited_for_a_quoted_target():
    idx, price = _market(seed=33)
    df = pd.DataFrame({"T": price, "STRAY": price.shift(-1), "HONEST": _walk(len(idx), 34), "TEXT": "x"}, index=idx).dropna()
    spec = alignment.decide(df, _objective("T", "yfinance"), UniverseConfig(yf_tickers=[], fred_series={}), 15)
    assert spec.column_lags == {"STRAY": 1} and not spec.dropped
