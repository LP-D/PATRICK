"""AF35 : fiche d'une variable -- formule, source, délai de publication, dernières valeurs.

La formule se lit dans le nom (`<série>_<transformation>_<fenêtre>d`, `A__prod__B`), par la même table pour toutes les variables. Les valeurs sont
recalculées par le code du pipeline sur l'instantané d'une cible qui utilise la variable ; quand cela demanderait d'ajuster un modèle (EGARCH,
Kalman...) ou des données absentes de l'instantané, la fiche le dit au lieu d'inventer."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from patrick.config import defaults as D

OPERATORS = ("prod", "ratio", "sum", "minus", "zrel")
_SPLIT = re.compile(r"__(" + "|".join(OPERATORS) + r")__")
HISTORY_ROWS = 1700             # assez pour les fenêtres de trois ans
EXAMPLES = 5

# (motif de la fin du nom, clé du texte de la formule). Le premier qui convient l'emporte ; le groupe `w` est la fenêtre.
_FORMULAS: tuple[tuple[re.Pattern, str], ...] = tuple((re.compile(p + "$"), k) for p, k in (
    (r"_lc_ret_(?P<w>\d+)d", "ret"), (r"_lc_mom_12_1", "mom121"), (r"_lc_zscore_(?P<w>\d+)d", "zscore"),
    (r"_lc_rangepos_(?P<w>\d+)d", "rangepos"), (r"_lc_dd_ath", "dd"), (r"_lc_volratio_21_252", "volratio"),
    (r"_mx_rskew_(?P<w>\d+)d", "rskew"), (r"_mx_rkurt_(?P<w>\d+)d", "rkurt"), (r"_mx_contvol_(?P<w>\d+)d", "contvol"),
    (r"_mx_jumpshare_(?P<w>\d+)d", "jumpshare"), (r"_mx_signedjump_(?P<w>\d+)d", "signedjump"),
    (r"_mx_permentropy_\d_(?P<w>\d+)d", "permentropy"), (r"_mx_night_ret_(?P<w>\d+)d", "night"), (r"_mx_session_ret_(?P<w>\d+)d", "session"),
    (r"_mx_night_share_(?P<w>\d+)d", "nightshare"), (r"_mx_tug_(?P<w>\d+)d", "tug"), (r"_mx_amihud_(?P<w>\d+)d", "amihud"),
    (r"_mx_dispersion_(?P<w>\d+)d(_z)?", "dispersion"), (r"_mx_meancorr_(?P<w>\d+)d(_z)?", "meancorr"), (r"_mx_varprem(_log|_z)?", "varprem"),
    (r"_mx_wav_\w+", "wavelet"),
    (r"_ret_1d", "ret1"), (r"_ret_(?P<w>\d+)d", "ret"), (r"_zscore_(?P<w>\d+)d", "zscore"), (r"_vs_ma(?P<w>\d+)", "vsma"), (r"_rsi_(?P<w>\d+)d", "rsi"),
    (r"_vol_(?P<w>\d+)d", "vol"), (r"_lag(?P<w>\d+)", "lag"), (r"_level", "level"), (r"_hurst_(?P<w>\d+)d", "hurst"),
    (r"_semivar_(?P<w>\d+)d", "semivar"), (r"_skew_(?P<w>\d+)d", "skew"), (r"_(pk|gk|rs|yz)_(?P<w>\d+)d", "ohlcvol"),
    (r"_particle_vol", "particle"), (r"_(egarch|gjr|aparch|har)_vol", "volmodel"), (r"_kalman\w*", "kalman"), (r"_hmm\w*", "hmm"),
    (r"_heston\w*", "heston"), (r"_vrp\w*", "vrp"), (r"_(ar|ma|arma|arima)_resid", "resid"),
))


_DERIVED = re.compile(r"_\d+d(_z)?$|_(cctx|xmkt|cal|xs|cot|surprise|text|lc|mx)_|_estimated$")      # calculée, mais sans formule dans la table


def parts_of(feature: str) -> list[dict]:
    """Une variable simple, ou les deux membres d'une interaction : `[{"name", "series", "formula", "window"}]`."""
    out = []
    for name in _SPLIT.split(feature)[::2]:
        found = next(((m, key) for rx, key in _FORMULAS if (m := rx.search(name)) and m.start() > 0), None)
        if found is None:
            out.append({"name": name, "series": name, "formula": "unknown" if _DERIVED.search(name) else "raw", "window": None})
        else:
            m, key = found
            window = m.groupdict().get("w")
            out.append({"name": name, "series": name[:m.start()], "formula": key, "window": int(window) if window else None})
    return out


def _fred_ids() -> dict[str, str]:
    ids = {**D.DEFAULT_UNIVERSE_FRED_SERIES, **D.FEATURE_ONLY_FRED_SERIES, **D.MACRO_ONLY_FRED_SERIES}
    ids.update({label: symbol for symbol, label, source in D.DEFAULT_TARGET_CHOICES if source == "fred"})
    return ids


def source_of(series: str, index: pd.DatetimeIndex | None = None) -> dict:
    """`{"kind": "fred" | "market", "id", "delay"}`. Le délai d'une série FRED est celui que le pipeline applique (barres ouvrées après la fin de
    la période décrite) ; une série de marché est connue à sa clôture."""
    fred = _fred_ids().get(series)
    if fred is None:
        return {"kind": "market", "id": series, "delay": 0}
    from patrick.data import publication_lag
    months = pd.date_range("2024-01-01", periods=12, freq="MS")
    return {"kind": "fred", "id": fred, "delay": int(publication_lag.publication_delay_bars(fred, months))}


def _recompute(name: str, series: str, column: pd.Series) -> pd.Series | None:
    """La variable simple `name`, par le code du pipeline ; None quand il faudrait ajuster un modèle ou lire d'autres données."""
    from patrick.features import long_cycle, macro, realized_shape, spike, technical

    if name == series:
        return column
    window = re.search(r"(\d+)d?$", name)
    w = int(window.group(1)) if window else None
    tail = name[len(series) + 1:]
    if tail.startswith("lc_"):
        frame = long_cycle.build_long_cycle_features(column, prefix=series)
    elif tail.startswith("mx_"):
        frame = pd.DataFrame({f"{series}_mx_{k}": v for build in (realized_shape.realized_moments, realized_shape.jumps, realized_shape.permutation_entropy,
                                                                 realized_shape.wavelets) for k, v in build(realized_shape.level(column)).items()})
    elif tail.startswith(("hurst_", "semivar_", "skew_")):
        frame = spike.build_spike_features_base(column, prefix=series, guida_windows=[w] if w else None)
    elif tail == "level" or tail.startswith("lag"):
        frame = macro.build_macro_features(column.to_frame(series), [series])
    else:
        frame = technical.build_technical_features(column, prefix=series)
    return frame.get(name)


def example_values(feature: str, target: str | None) -> dict | None:
    """Dernières valeurs de la variable sur le dernier instantané de `target`, et leur étendue habituelle sur un an."""
    from patrick.data.store import DataStore
    from patrick.features.interactions import INTERACTION_TYPES, apply_interaction

    if not target:
        return None
    parts = parts_of(feature)
    try:
        columns = list(dict.fromkeys(p["series"] for p in parts))
        raw = DataStore().load(f"raw_{target}", columns=columns).tail(HISTORY_ROWS)
        values = [_recompute(p["name"], p["series"], raw[p["series"]]) for p in parts]
    except (FileNotFoundError, KeyError, OSError, ValueError):
        return None
    if any(v is None for v in values):
        return None
    operators = _SPLIT.findall(feature)
    out = values[0]
    for op, right in zip(operators, values[1:], strict=True):
        out = apply_interaction(INTERACTION_TYPES[op], out, right)
    out = out.replace([np.inf, -np.inf], np.nan).dropna()
    if out.empty:
        return None
    year = out.tail(252)
    low, mid, high = (float(v) for v in year.quantile([0.05, 0.5, 0.95]))
    return {"target": target, "last": [{"date": str(d.date()), "value": float(v)} for d, v in out.tail(EXAMPLES).iloc[::-1].items()],
            "low": low, "median": mid, "high": high}


def card(feature: str, targets: list[str]) -> dict:
    """La fiche : `parts` (formule et source de chaque membre), `operator` d'une interaction, `values` ou None."""
    operator = _SPLIT.search(feature)
    values = next((v for t in targets[:3] if (v := example_values(feature, t))), None)
    return {"parts": [{**p, "source": source_of(p["series"])} for p in parts_of(feature)], "operator": operator.group(1) if operator else None,
            "values": values}
