"""Page /exploration et API /api/exploration/* : études statistiques entre actifs (voir `patrick/exploration/`).

Les séries viennent des mêmes sources que le reste de l'application (yfinance via le cache local de 7 jours de
`data/sources/yfinance_source.download_one`, FRED via `webapp/market_data`) ; `loader` est une fonction de module pour que les tests
la remplacent sans réseau. Les panneaux alignés sont gardés en mémoire quelques minutes : changer d'étude sur la même sélection ne
retélécharge ni ne réaligne rien."""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from datetime import date

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from patrick.core.lazy import lazy_module
from patrick.data.freshness import fred_periodicity
from patrick.webapp import forms, market_data

# A48 (200 idées, 2026-12-09) : statsmodels et les études ne sont chargés qu'à la première étude demandée.
CO = lazy_module("patrick.econometrics.copulas")
DCC = lazy_module("patrick.econometrics.dcc")
MV = lazy_module("patrick.econometrics.multivariate")
DEP = lazy_module("patrick.exploration.dependence")
OD = lazy_module("patrick.exploration.on_demand")
OV = lazy_module("patrick.exploration.overview")
P = lazy_module("patrick.exploration.panel")
S = lazy_module("patrick.exploration.studies")
TL = lazy_module("patrick.exploration.tails")

log = logging.getLogger(__name__)

STUDIES = ("overview", "scatter", "correlation", "partial", "rolling", "describe", "stationarity", "memory", "variance_ratio", "leadlag",
           "granger", "granger_matrix", "dependence", "dependence_pair", "cointegration", "pca", "beta", "tail", "copulas", "tail_index",
           "seasonality", "var", "johansen", "dcc", "ask")
PANEL_TTL_S = 900
CLIENT_GONE = 499               # personne ne lit cette réponse : la page a coupé la requête
PANEL_CACHE_MAX = 12
_cache: OrderedDict[tuple, tuple[float, P.Panel]] = OrderedDict()
_lock = threading.Lock()
_build_locks: dict[tuple, threading.Lock] = {}
_symbol_locks: dict[str, threading.Lock] = {}


def loader(symbol: str, source: str) -> pd.Series | None:
    """Niveaux d'un symbole : FRED par l'API publique de l'application, sinon yfinance (cache local de 7 jours)."""
    if source == "fred":
        data = market_data.price_history(symbol, "fred", "max")
        if not data.get("dates"):
            return None
        return pd.Series(data["closes"], index=pd.to_datetime(data["dates"]))
    from patrick.data.sources import page_copy
    with _lock:
        guard = _symbol_locks.setdefault(symbol, threading.Lock())
    with guard:                                   # un seul téléchargement / écriture de cache à la fois pour un même symbole
        return page_copy.yahoo_series(symbol, P.LONG_START)


# Sélections de départ (symboles absents de l'application ignorés) : clé de libellé i18n -> symboles.
PRESETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("exp_preset_indices", ("^GSPC", "^NDX", "^STOXX50E", "^GDAXI", "^FTSE", "^N225")),
    ("exp_preset_risk", ("^GSPC", "^VIX", "DX-Y.NYB", "GC=F", "CL=F", "TLT", "HYG", "BTC-USD")),
    ("exp_preset_sectors", ("XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB")),
    ("exp_preset_commodities", ("GC=F", "SI=F", "HG=F", "CL=F", "NG=F", "ZC=F", "ZS=F")),
    ("exp_preset_rates", ("^IRX", "^FVX", "^TNX", "^TYX")),
)


def presets() -> list[dict]:
    out = []
    for key, syms in PRESETS:
        known = [s for s in syms if s in forms.TARGET_SOURCE_BY_SYMBOL]
        if len(known) >= 2:
            out.append({"label_key": key, "symbols": known})
    return out


def periodicity(symbol: str, source: str) -> str:
    return fred_periodicity(symbol) if source == "fred" else "daily"


def catalog(group_labels: dict[str, str]) -> list[dict]:
    """Catalogue des séries (cibles du formulaire de lancement ET séries macro, qui ne sont plus des cibles mais restent à explorer) :
    {group, label, items: [{symbol, label, source, periodicity}]}."""
    out = []
    for group, items in forms.CATALOGUE_GROUPS.items():
        out.append({"group": group, "label": group_labels.get(group, group), "items": [
            {"symbol": sym, "label": lab, "source": forms.TARGET_SOURCE_BY_SYMBOL.get(sym, "yfinance"),
             "periodicity": periodicity(sym, forms.TARGET_SOURCE_BY_SYMBOL.get(sym, "yfinance"))}
            for sym, lab in items]})
    return out


def _parse_date(raw: str | None, name: str) -> str | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"« {name} » : date AAAA-MM-JJ attendue.") from exc


def get_panel(symbols: list[str], start: str | None, end: str | None, freq: str, transform: str) -> P.Panel:
    """Panneau aligné d'une sélection. Les onglets de la page lancent plusieurs études à la fois sur la MÊME sélection : la première
    construit, les autres attendent son résultat au lieu de retélécharger les mêmes séries en parallèle."""
    key = (tuple(symbols), start, end, freq, transform)
    with _lock:
        build_lock = _build_locks.setdefault(key, threading.Lock())
    with build_lock:
        return _build_panel(key, symbols, start, end, freq, transform)


def _build_panel(key: tuple, symbols: list[str], start: str | None, end: str | None, freq: str, transform: str) -> P.Panel:
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < PANEL_TTL_S:
            _cache.move_to_end(key)
            return hit[1]
    sources = {s: forms.TARGET_SOURCE_BY_SYMBOL.get(s, "yfinance") for s in symbols}
    unknown = [s for s in symbols if s not in forms.TARGET_SOURCE_BY_SYMBOL]
    if unknown:
        raise P.PanelError("Symbole inconnu : " + ", ".join(unknown))
    pan = P.build_panel(symbols, sources, loader, start=start, end=end, freq=freq, transform=transform, periodicity=periodicity)
    with _lock:
        _cache[key] = (now, pan)
        while len(_cache) > PANEL_CACHE_MAX:
            _cache.popitem(last=False)
        if len(_build_locks) > 200:
            _build_locks.clear()
    return pan


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _build_locks.clear()


def _pick(name: str, value: str | None, valid: list[str], dropped: dict[str, str] | None = None) -> str:
    if value and dropped and value in dropped:
        raise ValueError(f"« {name} » : {value} n'a pas pu être chargé ({dropped[value]}).")
    if not value or value not in valid:
        raise ValueError(f"« {name} » : choisis un actif de la sélection.")
    return value


def _flag(params: dict, name: str, default: bool) -> bool:
    raw = params.get(name)
    return default if raw is None else str(raw).lower() in ("1", "true", "yes", "on")


def _bounded(params: dict, name: str, default: int, lo: int, hi: int) -> int:
    raw = params.get(name)
    try:
        v = int(raw) if raw not in (None, "") else default
    except ValueError as exc:
        raise ValueError(f"« {name} » : entier attendu.") from exc
    if not lo <= v <= hi:
        raise ValueError(f"« {name} » : entre {lo} et {hi} attendu (reçu {v}).")
    return v


def _johansen(levels: pd.DataFrame, params: dict) -> dict:
    """Johansen sur le LOG des niveaux (prix : la relation de long terme est entre logarithmes) ; si le rang retenu est entre 1 et n-1, le VECM correspondant."""
    data = np.log(levels) if bool((levels > 0).all().all()) else levels
    k_ar_diff, det_order = _bounded(params, "k_ar_diff", 1, 1, 10), _bounded(params, "det_order", 0, -1, 1)
    res = MV.johansen(data, det_order=det_order, k_ar_diff=k_ar_diff)
    res["log_levels"] = data is not levels
    if 1 <= res["rank"] < data.shape[1]:
        res["vecm"] = MV.vecm(data, rank=res["rank"], k_ar_diff=k_ar_diff)
    return res


def _choice(params: dict, name: str, default: str, valid) -> str:
    raw = params.get(name) or default
    if raw not in valid:
        raise ValueError(f"« {name} » : {raw} inconnu (attendu : {', '.join(valid)}).")
    return raw


def _on_disk(study: str, frame: pd.DataFrame, params: dict, compute) -> dict:
    """Études de plusieurs secondes : mises en cache sur disque comme celles de /econometrie, sous une clé qui contient l'empreinte de chaque série ;
    la même demande ne se recalcule pas, une nouvelle cotation change la clé."""
    from patrick.webapp import econometrics_cache as EC

    key = EC.cache_key(study=study, **params, series={str(c): EC.fingerprint(frame[c]) for c in frame.columns})
    hit = EC.load(key)
    if hit is not None:
        return {**hit["result"], "cached": True}
    result = S.clean(compute())
    EC.save(key, {"study": study, "result": result})
    return {**result, "cached": False}


def _dcc(pan: P.Panel, params: dict) -> dict:
    """DCC-GARCH sur les rendements de la sélection (calcul de quelques secondes)."""
    model, dist = _choice(params, "model", "garch", DCC.MODELS), _choice(params, "dist", "normal", DCC.DISTS)
    rolling = _bounded(params, "window", DCC.ROLLING_DEFAULT, 20, 500)
    ret = pan.returns
    return _on_disk("exploration_dcc", ret, {"freq": pan.freq, "transforms": sorted(pan.transforms.items()), "model": model, "dist": dist, "rolling": rolling},
                    lambda: DCC.fit_dcc(ret, model, dist, rolling=rolling))


def _ask(pan: P.Panel, params: dict) -> dict:
    """Une étude à la demande (`exploration/on_demand.py`)."""
    kind, cols = _choice(params, "kind", "bubble", OD.STUDIES), list(pan.returns.columns)
    a = None if kind in OD.GROUP else _pick("a", params.get("a"), cols, pan.dropped)
    b = None if kind in OD.GROUP or kind in OD.ALONE else _pick("b", params.get("b"), cols, pan.dropped)
    if a is not None and a == b:
        raise ValueError("Choisis deux actifs différents.")
    if kind in OD.GROUP and len(cols) < 2:
        raise ValueError("Il faut au moins deux actifs.")
    return {"kind": kind, **_on_disk("exploration_ask", pan.levels, {"freq": pan.freq, "transforms": sorted(pan.transforms.items()), "kind": kind, "a": a, "b": b},
                                     lambda: OD.run(kind, pan.levels, pan.returns, pan.freq, a, b))}


def run_study(study: str, pan: P.Panel, params: dict) -> dict:
    cols = list(pan.returns.columns)
    ret, lev = pan.returns, pan.levels
    if study == "overview":
        return OV.curves(pan, params.get("view", "rebased"), _bounded(params, "window", 60, 10, 500))
    if study == "correlation":
        return S.correlation(ret, params.get("method", "pearson"))
    if study == "partial":
        return S.partial_correlation(ret)
    if study == "describe":
        return S.describe(ret, lev, pan.periods_per_year, pan.transforms)
    if study == "tail_index":
        return TL.tail_table(ret)
    if study == "stationarity":
        return S.stationarity(lev, ret)
    if study == "pca":
        return S.pca(ret, int(params.get("n_components", 5)))
    if study == "granger_matrix":
        return S.granger_matrix(ret, int(params.get("maxlag", 5)), params.get("on", "returns"), params.get("scope", "conditional"))
    if study == "dependence":
        return DEP.dependence_matrix(ret, params.get("measure", "dcor"))
    if study == "var":
        return MV.var_analysis(ret, maxlag=_bounded(params, "maxlag", 5, 1, 10), irf_periods=_bounded(params, "periods", 10, 2, 30))
    if study == "johansen":
        return _johansen(lev, params)
    if study == "dcc":
        return _dcc(pan, params)
    if study == "ask":
        return _ask(pan, params)
    a = _pick("a", params.get("a"), cols, pan.dropped)
    if study == "memory":
        return S.memory(ret[a], int(params.get("nlags", 20)))
    if study == "variance_ratio":
        return S.variance_ratio(ret[a])
    if study == "seasonality":
        return S.seasonality(ret[a], pan.freq)
    if study == "beta":
        bench = _pick("bench", params.get("b"), cols, pan.dropped)
        return S.beta_alpha(ret, a, bench, int(params.get("window", 60)), pan.periods_per_year)
    b = _pick("b", params.get("b"), cols, pan.dropped)
    if study == "scatter":
        return OV.scatter(pan, a, b, _bounded(params, "lag", 0, 0, 20))
    if study == "rolling":
        return S.rolling_correlation(ret, a, b, int(params.get("window", 60)))
    if study == "leadlag":
        return S.cross_correlation(ret, a, b, int(params.get("maxlag", 10)), basis=params.get("basis", "returns"),
                                   prewhiten=_flag(params, "prewhiten", True), method=params.get("method", "pearson"), levels=lev)
    if study == "granger":
        return S.granger(ret, a, b, int(params.get("maxlag", 5)), params.get("on", "returns"))
    if study == "dependence_pair":
        return DEP.dependence_pair(ret, a, b, params.get("measure", "dcor"), int(params.get("maxlag", 10)))
    if study == "cointegration":
        return S.cointegration(lev, a, b, int(params.get("zwindow", 60)))
    if study == "tail":
        return S.tail_dependence(ret, a, b, float(params.get("q", 0.05)))
    if study == "copulas":
        return CO.tail_copulas(ret, a, b)
    raise ValueError("étude inconnue")


def register(app: FastAPI, templates, context) -> None:
    """`context(request)` = constructeur de contexte i18n de l'application."""

    @app.get("/exploration")
    def exploration_page(request: Request):
        ctx = context(request)
        return templates.TemplateResponse(request, "exploration.html", {
            **ctx, "catalog": catalog(ctx["group_labels"]), "presets": presets(), "max_assets": P.MAX_ASSETS})

    @app.get("/api/exploration/catalog")
    def exploration_catalog(request: Request):
        return {"groups": catalog(context(request)["group_labels"])}

    @app.get("/api/exploration/{study}")
    async def exploration_study(study: str, request: Request):
        if study not in STUDIES:
            raise HTTPException(status_code=404, detail="Étude inconnue")
        q = request.query_params
        symbols = [s for s in (q.get("symbols") or "").split(",") if s]
        freq = q.get("freq", "D")
        transform = q.get("transform", "auto")
        start, end = _parse_date(q.get("start"), "start"), _parse_date(q.get("end"), "end")

        try:
            # RA35 : la page coupe les requêtes d'un réglage abandonné. Un calcul lancé va à son terme (un fil d'exécution ne s'interrompt pas),
            # mais l'étude n'est pas commencée si la page est partie pendant l'attente ou le chargement des cours.
            if await request.is_disconnected():
                return Response(status_code=CLIENT_GONE)
            pan = await run_in_threadpool(get_panel, symbols, start, end, freq, transform)
            if await request.is_disconnected():
                return Response(status_code=CLIENT_GONE)
            result = await run_in_threadpool(run_study, study, pan, dict(q))
            return {"study": study, "meta": pan.meta(), "result": result}
        except (P.PanelError, ValueError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception as exc:
            log.exception("exploration %s", study)
            return JSONResponse({"error": f"Calcul impossible ({exc.__class__.__name__} : {str(exc)[:140]})"}, status_code=500)

