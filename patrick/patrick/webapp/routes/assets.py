"""Fragments et téléchargements de la fiche d'un actif (B6 : sortis de `webapp/app.py`, sans changement de comportement).

Export Excel (A25), volatilité prévue (A1, D8), valorisation (A8), carte de chaleur de l'AUC regroupée (D10), frise des champions (D26).
Les signaux d'un actif et des classes restent dans `app.py` : ils partagent ses vues de prédictions.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from patrick.core.clock import utc_today
from patrick.tracking import db as trackdb
from patrick.webapp import forms, market_data

_VALUATION_CACHE: dict[str, tuple[float, dict]] = {}
_VALUATION_TTL_S = 6 * 3600


def register(app: FastAPI, templates, i18n_context) -> None:
    @app.get("/api/export/patrick.xlsx")
    def export_xlsx():
        """Classeur Excel (A25) : dernières prédictions des champions, champions, fonds. Lecture seule."""
        from patrick.fund import service
        from patrick.webapp import excel_export
        conn = trackdb.connect()
        try:
            data = excel_export.workbook_bytes(conn, service.current_date())
        finally:
            conn.close()
        name = f"patrick-{utc_today().isoformat()}.xlsx"
        return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})


    @app.get("/fragments/vol-forecast/{symbol}")
    def vol_forecast_fragment(request: Request, symbol: str):
        """Volatilité prévue d'un actif (A1, D8) : HAR-RV du lendemain contre la volatilité glissante, jugés en QLIKE. Une TAILLE de position,
        jamais une direction : affichée à part des signaux."""
        import pandas as pd

        from patrick.fund import vol_forecast
        source = forms.TARGET_SOURCE_BY_SYMBOL.get(symbol)
        if source is None:
            raise HTTPException(status_code=404, detail="Cible inconnue")
        hist = market_data.price_history(symbol, source, "5y")
        out = None
        if hist.get("closes"):
            df = pd.DataFrame({"close": hist["closes"]}, index=pd.to_datetime(hist["dates"]))
            for key, col in (("opens", "open"), ("highs", "high"), ("lows", "low")):
                if hist.get(key) and len(hist[key]) == len(df):
                    df[col] = pd.to_numeric(pd.Series(hist[key], index=df.index), errors="coerce")
            forecast = vol_forecast.har_sigma(df)
            if forecast:
                out = {**forecast, "eval": vol_forecast.evaluate(df), "ohlc": {"open", "high", "low"}.issubset(df.columns)}
                index = vol_forecast.IMPLIED_INDEX.get(symbol)
                if index:                                   # FO24 : la volatilité implicite du marché d'options à côté de la prévision
                    implied_hist = market_data.price_history(index, "yfinance", "1mo")
                    closes = implied_hist.get("closes") or []
                    out["implied"] = vol_forecast.implied_vs_forecast(symbol, forecast.get("sigma"), closes[-1] if closes else None)
        return templates.TemplateResponse(request, "_vol_forecast.html", {**i18n_context(request), "vf": out})




    @app.get("/fragments/instrument-profile/{symbol}")
    def instrument_profile_fragment(request: Request, symbol: str):
        """De quoi il s'agit (fiche d'un actif) : type, secteur, pays, place, activité. Faits Yahoo gardés 30 jours. Seuls les symboles
        connus de l'application sont acceptés (`instrument_profile.profile_symbol`)."""
        from patrick.webapp import instrument_profile

        known = instrument_profile.profile_symbol(symbol)
        if known is None:
            raise HTTPException(status_code=404, detail="Cible inconnue")
        context = i18n_context(request)
        return templates.TemplateResponse(request, "_instrument_profile.html", {
            **context, "p": instrument_profile.describe(known, context["lang"]), "slug": instrument_profile.slug})


    @app.get("/fragments/my-position/{symbol}")
    def my_position_fragment(request: Request, symbol: str):
        """Position détenue dans les comptes réels et prochaine annonce de résultats (fiche d'un actif)."""
        from patrick.wealth import prices as wealth_prices
        from patrick.webapp import asset_view

        conn = trackdb.connect()
        try:
            mine = asset_view.my_position(conn, symbol, wealth_prices.make_provider(), utc_today())
        finally:
            conn.close()
        return templates.TemplateResponse(request, "_my_position.html", {**i18n_context(request), "mine": mine, "symbol": symbol})


    @app.get("/fragments/valuation/{symbol}")
    def valuation_fragment(request: Request, symbol: str, g: float = 0.05):
        """Valorisation d'une action (A8) : multiples, DCF inversé (croissance que le prix suppose) et DCF à hypothèse explicite `g`
        (croissance annuelle du FCF sur 10 ans, bornée à [-20 % ; 30 %]) avec sa table de sensibilité. Données yfinance gardées 6 h."""
        import time as _time

        from patrick.analysis import valuation
        if forms.TARGET_SOURCE_BY_SYMBOL.get(symbol) != "yfinance":
            raise HTTPException(status_code=404, detail="Cible inconnue")
        g = min(max(g, -0.20), 0.30)
        now = _time.monotonic()
        cached = _VALUATION_CACHE.get(symbol)
        if cached is None or now - cached[0] > _VALUATION_TTL_S:
            info = valuation.load_info(symbol)
            try:
                rf = valuation.risk_free(info.get("currency"))
            except Exception:  # noqa: BLE001 -- frontière fournisseur : le taux sans risque par défaut prend le relais
                rf = None
            cached = (now, {"info": info, "rf": rf})
            _VALUATION_CACHE[symbol] = cached
        data = cached[1]
        out = valuation.analyse(data["info"], rf=data["rf"], growth=g) if data["info"] else None
        return templates.TemplateResponse(request, "_valuation.html", {**i18n_context(request), "val": out, "symbol": symbol, "g": g})


    @app.get("/fragments/pooled-heatmap")
    def pooled_heatmap_fragment(request: Request):
        """Carte de chaleur cible x horizon de l'AUC regroupée (D10), sur la Synthèse : où est le signal, en un coup d'oeil."""
        from patrick.tracking import pooled_signal
        conn = trackdb.connect()
        try:
            grid = pooled_signal.heatmap(pooled_signal.load(conn))
        finally:
            conn.close()
        return templates.TemplateResponse(request, "_pooled_heatmap.html", {**i18n_context(request), "grid": grid})


    @app.get("/api/chart-notes/{symbol}")
    def chart_notes_list(symbol: str):
        """VI24 (26/11) : notes libres datées posées sur la courbe d'un actif."""
        from patrick.tracking import chart_notes
        conn = trackdb.connect()
        try:
            return {"notes": chart_notes.list_notes(conn, symbol)}
        finally:
            conn.close()

    @app.post("/api/chart-notes/{symbol}")
    async def chart_notes_add(request: Request, symbol: str):
        from patrick.tracking import chart_notes
        if symbol not in forms.TARGET_SOURCE_BY_SYMBOL:
            raise HTTPException(status_code=404, detail="Cible inconnue")
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Corps JSON attendu.")
        conn = trackdb.connect()
        try:
            return chart_notes.add_note(conn, symbol, body.get("day"), body.get("text"))
        except chart_notes.NoteError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            conn.close()

    @app.delete("/api/chart-notes/{symbol}/{note_id}")
    def chart_notes_delete(symbol: str, note_id: int):
        from patrick.tracking import chart_notes
        conn = trackdb.connect()
        try:
            return {"deleted": chart_notes.delete_note(conn, note_id)}
        finally:
            conn.close()

    @app.get("/fragments/run-funnel/{run_id}")
    def run_funnel_fragment(request: Request, run_id: str):
        """VI8 (26/11) : entonnoir de sélection des variables du modèle retenu d'un run (métadonnées du modèle exporté)."""
        from patrick.analysis import feature_funnel
        from patrick.tracking import champions
        conn = trackdb.connect()
        try:
            trial = champions.best_trial(conn, run_id) or {}
            trials = feature_funnel.trial_funnel(conn, run_id)             # D7 : essais du run, compteur cumulé brut et effectif
        finally:
            conn.close()
        out = feature_funnel.funnel(champions.model_meta(trial.get("artifact_path")))
        return templates.TemplateResponse(request, "_run_funnel.html", {**i18n_context(request), "funnel": out, "trials": trials})

    @app.get("/fragments/run-evidence/{run_id}")
    def run_evidence_fragment(request: Request, run_id: str):
        """D1 (200 idées, 2026-12-08) : les deux pièces lentes du bandeau « niveau de preuve » d'un run, chargées après la page :
        le Sharpe déflaté de la stratégie long/short des prédictions (section « equity » de l'analyse, coûts compris, compteur cumulé
        d'essais) et la place du run dans l'ensemble de confiance de modèles (MCS) de sa cible et de son horizon."""
        from patrick.analysis import registry as analysis_registry
        from patrick.tracking import champions, history
        from patrick.validation import feasibility, model_set
        conn = trackdb.connect()
        try:
            run = trackdb.get_run(conn, run_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Run inconnu")
            dsr = None
            try:
                equity = analysis_registry.build(conn, run_id, "equity") or {}
                dsr = (equity.get("dsr") or {}).get("dsr") if equity.get("available") else None
            except (ValueError, KeyError, TypeError, IndexError, ZeroDivisionError):   # run sans niveaux de prix ni prédiction : pas de DSR
                dsr = None
            mcs = model_set.evaluate(conn, run["target"], int(run["horizon"]), reps=500)
            best = champions.best_trial(conn, run_id)
            holdout = history.evaluation_sizes(conn, best["trial_id"], int(run["horizon"])).get("holdout") if best else None
        finally:
            conn.close()
        blocks = feasibility.independent_blocks(holdout["n"], int(run["horizon"])) if holdout else None
        in_set = None if not mcs.get("mcs") else run_id in mcs["mcs"]["included"]
        return templates.TemplateResponse(request, "_run_evidence.html", {**i18n_context(request), "dsr": dsr, "mcs": mcs, "in_set": in_set, "blocks": blocks,
                                                                          "min_blocks": feasibility.MIN_BLOCKS_PER_HORIZON})

    @app.get("/fragments/price-signals/{symbol}")
    def price_signals_fragment(request: Request, symbol: str, horizon: int | None = None):
        """D31 (200 idées, 2026-12-08) : cours de l'actif et signaux réels du champion d'un horizon (le plus court par défaut), flèches
        colorées selon la réussite (`webapp/price_signals.py`). Cours et signaux viennent de la frame d'analyse du champion : aucun réseau."""
        from patrick.analysis import registry as analysis_registry
        from patrick.tracking import champions as trackchampions
        from patrick.webapp import price_signals
        if symbol not in forms.TARGET_SOURCE_BY_SYMBOL:
            raise HTTPException(status_code=404, detail="Cible inconnue")
        conn = trackdb.connect()
        try:
            mine = sorted((c for c in trackchampions.list_champions(conn) if c["target"] == symbol), key=lambda c: c["horizon"])
            chosen = next((c for c in mine if horizon is not None and c["horizon"] == horizon), mine[0] if mine else None)
            chart = None
            if chosen is not None:
                try:
                    fr = analysis_registry.get_frame(conn, chosen["run_id"], chosen["trial_id"])
                except (ValueError, KeyError, TypeError, IndexError):
                    fr = None
                chart = price_signals.build(fr.levels, fr.df, int(chosen["horizon"])) if fr is not None else None
        finally:
            conn.close()
        return templates.TemplateResponse(request, "_price_signals.html", {
            **i18n_context(request), "symbol": symbol, "chart": chart, "chosen": chosen, "horizons": [c["horizon"] for c in mine]})

    @app.get("/fragments/champion-regimes/{symbol}")
    def champion_regimes_fragment(request: Request, symbol: str):
        """D19 (200 idées, 2026-12-08) : la carte de régimes de chaque champion de l'actif -- bonne direction par régime calme, normal
        et stress (HMM filtré sur les niveaux de la cible, section « régimes » de l'analyse), avec effectifs, intervalle de Wilson et
        écart au taux de base."""
        from patrick.analysis import registry as analysis_registry
        from patrick.tracking import champions as trackchampions
        if symbol not in forms.TARGET_SOURCE_BY_SYMBOL:
            raise HTTPException(status_code=404, detail="Cible inconnue")
        conn = trackdb.connect()
        try:
            maps = []
            for c in trackchampions.list_champions(conn):
                if c["target"] != symbol:
                    continue
                try:
                    reg = analysis_registry.build(conn, c["run_id"], "regimes") or {}
                except (ValueError, KeyError, TypeError, IndexError, ZeroDivisionError):
                    reg = {}
                maps.append({"horizon": c["horizon"], "run_id": c["run_id"], "algo": c["algo"],
                             "table": reg.get("table") if reg.get("available") else None, "share": reg.get("share"),
                             "reason": None if reg.get("available") else reg.get("reason", "regime_failed")})
        finally:
            conn.close()
        return templates.TemplateResponse(request, "_champion_regimes.html", {**i18n_context(request), "maps": maps})

    @app.get("/fragments/model-set/{symbol}")
    def model_set_fragment(request: Request, symbol: str):
        """FO1/FO2 (25/11) : ensemble de confiance de modèles (MCS) et test SPA de chaque horizon à champion de l'actif."""
        from patrick.validation import model_set
        if symbol not in forms.TARGET_SOURCE_BY_SYMBOL:
            raise HTTPException(status_code=404, detail="Cible inconnue")
        conn = trackdb.connect()
        try:
            horizons = [h for (h,) in conn.execute("SELECT horizon FROM champion WHERE target = ? ORDER BY horizon", (symbol,))]
            results = [model_set.evaluate(conn, symbol, h, reps=500) for h in horizons]
        finally:
            conn.close()
        return templates.TemplateResponse(request, "_model_set.html", {**i18n_context(request), "results": results})

    @app.get("/fragments/champion-history/{symbol}")
    def champion_history_fragment(request: Request, symbol: str):
        """Frise des champions d'un actif (D26) : qui a tenu le titre à chaque horizon, de quand à quand. Chargé après l'affichage."""
        from patrick.tracking import champion_history
        if symbol not in forms.TARGET_SOURCE_BY_SYMBOL:
            raise HTTPException(status_code=404, detail="Cible inconnue")
        conn = trackdb.connect()
        try:
            by_horizon = champion_history.history(conn, symbol)
            from patrick.tracking import champions, retrain_diff
            diffs = {h: retrain_diff.diff(conn, symbol, int(h)) for h in by_horizon}
            shadows = {h: champions.shadow_record(conn, symbol, int(h)) for h in by_horizon}
        finally:
            conn.close()
        longest = max((r["days"] or 0 for reigns in by_horizon.values() for r in reigns), default=0)
        return templates.TemplateResponse(request, "_champion_history.html",
                                          {**i18n_context(request), "by_horizon": by_horizon, "longest": max(longest, 1), "diffs": diffs,
                                           "noise": {h: champion_history.noise_summary(r) for h, r in by_horizon.items()},
                                           "shadows": shadows})
