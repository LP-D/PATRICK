"""Roadmap bloc 4 -- PATRIMOINE pages and JSON API.

Pages (nav_registry, category `patrimoine`):
- `/patrimoine`: accounts (real and fictive), consolidated real holdings,
  ex-ante risk; child route `/patrimoine/comptes/{account_id}`;
- `/mouvements`: every movement, drag-and-drop between accounts, CSV drop
  zone. (Flat URL on purpose: `/patrimoine/mouvements` would also light the
  `/patrimoine` entry, whose active state is prefix-based.)

API (`/api/wealth/*`): create/update/delete accounts, clone as fictive,
add/delete/transfer movements, CSV import with a mandatory preview step
(`commit=false` returns the parsed rows and per-line errors, `commit=true`
writes only the valid rows; symbols resolved to Yahoo quotes, the file's
account column mapped onto accounts, internal transfers and duplicates
skipped). Every write goes through `wealth.ledger`,
whose validation errors become 400s.

Prices: `price_provider()` (`wealth.prices`: yfinance with a short cache,
the local data lake as offline fallback) -- module-level so tests can
replace it.

Add-movement form: the asset is picked from a dropdown (`symbol_groups`)
rather than typed, so every position carries a Yahoo symbol the price
provider can value -- a typo ("ALDAT" for "ALDAT.PA") used to leave the
position without a price, hence without P&L.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from jinja2 import pass_context

from patrick.config import defaults as D
from patrick.config import universe_extension as UX
from patrick.core.clock import utc_today
from patrick.tracking import db as trackdb
from patrick.wealth import (
    behaviour,
    corporate,
    entry,
    importer,
    ledger,
    reconcile,
    service,
    symbols,
)
from patrick.wealth import prices as wealth_prices
from patrick.wealth import trade as wealth_trade
from patrick.webapp import numfmt
from patrick.webapp.i18n import server as i18n_server
from patrick.webapp.i18n.wealth import WEALTH_JS_KEYS, WEALTH_STRINGS


def price_provider():
    return wealth_prices.make_provider()


def _page_prices(fresh: bool):
    """Closes for a page: those already on disk, without waiting for the
    network (RA30); `fresh=1`, asked by the page once shown, downloads."""
    prices = price_provider()
    known = getattr(prices, "last_known", None)
    return prices if fresh or known is None else known()


def _to_refresh(prices) -> dict | None:
    """State of the known prices when some deserve a refresh, else None."""
    state = getattr(prices, "state", None)
    return state if state and state["stale"] else None


def _failed(prices) -> bool:
    """At least one close could not be downloaded: the page says so."""
    return bool((getattr(prices, "state", None) or {}).get("failed"))


def symbol_resolver(currency: str):
    """Symbols of an imported CSV -> Yahoo quotes (module-level so tests can
    replace the network search)."""
    return symbols.make_resolver(currency)


HELD_GROUP = "Positions du compte"


def symbol_groups(held: list[str]) -> list[tuple[str, list[tuple[str, str]]]]:
    """Choices of the add-movement "Actif" dropdown, as (group, [(symbol,
    label)]): the account's own symbols first (kept even when absent from
    the ticker bank, e.g. imported from a CSV), then every Yahoo symbol of
    the bank, grouped as on the launch page. FRED series are left out: no
    Yahoo quote, nothing to hold."""
    fred = {sym for sym, _, src in D.DEFAULT_TARGET_CHOICES if src == "fred"}
    bank = [(g, [(sym, label.replace("_", " ")) for sym, label in items if sym not in fred])
            for g, items in UX.all_target_groups().items()]
    bank = [(g, items) for g, items in bank if items]
    label_of = {sym: label for _, items in bank for sym, label in items}
    own = [(sym, label_of.get(sym, "hors banque de tickers")) for sym in held]
    return ([(HELD_GROUP, own)] if own else []) + bank


def _held_symbols(movements: list[dict]) -> list[str]:
    return sorted({m["symbol"] for m in movements if m["symbol"] and not m["symbol"].startswith("DAT:")})


def _json_body(raw: bytes) -> dict:
    try:
        body = json.loads(raw or b"{}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="corps JSON invalide") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="objet JSON attendu")
    return body


def _ledger_call(fn, *args, **kwargs):
    conn = trackdb.connect()
    try:
        return fn(conn, *args, **kwargs)
    except ledger.LedgerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=400, detail=f"contrainte violée : {exc}") from exc
    finally:
        conn.close()


def fmt_eur(value, digits: int = 2) -> str:
    """French money format (narrow no-break space thousands, decimal comma) : `webapp/numfmt` (D23)."""
    return numfmt.eur(value, digits)


def fmt_pct(value, digits: int = 1, signed: bool = False) -> str:
    return numfmt.pct(value, digits, signed)


def fmt_qty(value) -> str:
    return numfmt.qty(value)


def register(app: FastAPI, templates, context) -> None:
    """`context(request)` = the app's i18n/glossary context builder."""
    # Filtres de gabarit : séparateurs et symbole selon la langue de la page (« 1 234,56 € » en français, « €1,234.56 » en anglais).
    def _english(context) -> bool:
        return context.get("lang") == "en"

    @pass_context
    def _eur(context, value, digits: int = 2) -> str:
        return numfmt.eur(value, digits, "en" if _english(context) else "fr")

    @pass_context
    def _pct(context, value, digits: int = 1, signed: bool = False) -> str:
        return numfmt.pct(value, digits, signed, "en" if _english(context) else "fr")

    @pass_context
    def _qty(context, value) -> str:
        return numfmt.qty(value, "en" if _english(context) else "fr")

    templates.env.filters["eur"] = _eur
    templates.env.filters["pct"] = _pct
    templates.env.filters["qty"] = _qty
    templates.env.globals["num1"] = pass_context(lambda context, v: numfmt.grouped(v, 1, "en" if _english(context) else "fr"))
    templates.env.filters["mvkind"] = pass_context(
        lambda context, kind: i18n_server.translate(ledger.MOVEMENT_LABELS_FR.get(kind, kind), context.get("lang") or "fr"))

    templates.env.globals["wealth_js_strings"] = pass_context(
        lambda context: {k: WEALTH_STRINGS[k]["en" if _english(context) else "fr"] for k in WEALTH_JS_KEYS})

    @app.get("/patrimoine")
    def patrimoine_page(request: Request, fresh: bool = False):
        prices = _page_prices(fresh)
        conn = trackdb.connect()
        try:
            data = service.overview(conn, prices)
        finally:
            conn.close()
        return templates.TemplateResponse(request, "patrimoine.html",
                                          {"data": data, "kinds": ledger.ACCOUNT_KINDS, "known_prices": _to_refresh(prices),
                                           "prices_failed": _failed(prices), **context(request)})

    @app.get("/patrimoine/comptes/{account_id}")
    def patrimoine_account_page(request: Request, account_id: str, vs: str | None = None, fresh: bool = False):
        conn = trackdb.connect()
        vs_fund = None
        try:
            prices = _page_prices(fresh)
            detail = service.account_detail(conn, account_id, prices)
            accounts = ledger.list_accounts(conn)
            from patrick.fund import service as fund_service
            from patrick.fund import store as fund_store
            strategies = [{"strategy_id": s["strategy_id"], "name": s["name"], "wrapper": s.get("wrapper")} for s in fund_store.list_strategies(conn)]
            if vs and detail is not None:                 # FO19 : le compte réel contre un fonds simulé, à période égale
                strategy = fund_store.get_strategy(conn, vs)
                if strategy is not None:
                    from patrick.wealth import vs_fund as vs_module
                    snap = fund_service.strategy_snapshot(conn, strategy)
                    vs_fund = vs_module.compare(detail["performance"].get("twr_index"), snap["series"])
                    if vs_fund is not None:
                        vs_fund["name"] = strategy["name"]
        finally:
            conn.close()
        if detail is None:
            raise HTTPException(status_code=404, detail="Compte introuvable")
        held = detail["holdings"]
        return templates.TemplateResponse(request, "patrimoine_account.html", {
            "insights": service.insights([(detail["account"], detail["history"])], held["rows"], held["total"], prices),
            "known_prices": _to_refresh(prices), "prices_failed": _failed(prices),
            "detail": detail, "accounts": accounts, "chart": service.chart_payload(detail),
            "movement_kinds": ledger.MOVEMENT_KINDS, "strategies": strategies, "vs": vs, "vs_fund": vs_fund,
            "last_trades": entry.last_trades(detail["movements"]), "duplicate_ids": entry.duplicate_ids(detail["movements"]),
            "symbol_groups": symbol_groups(_held_symbols([*detail["movements"], *({"symbol": a["new_symbol"]} for a in detail["actions"])])), **context(request)})

    @app.get("/patrimoine/bilan")
    def patrimoine_year_page(request: Request, year: int | None = None):
        """Bilan d'une année civile des comptes réels, à imprimer. Cours déjà sur le disque."""
        from patrick.wealth import year_report
        conn = trackdb.connect()
        try:
            real = [(a, ledger.list_movements(conn, a["account_id"])) for a in ledger.list_accounts(conn) if a["mode"] == "real"]
        finally:
            conn.close()
        return templates.TemplateResponse(request, "patrimoine_bilan.html", {"r": year_report.report(real, _page_prices(False), year), **context(request)})

    @app.get("/fragments/wealth-habits")
    def wealth_habits_fragment(request: Request, account: str | None = None):
        """Habitudes d'investissement d'un compte, ou de tous les comptes réels ensemble (`wealth/behaviour.py`). Cours déjà sur le disque."""
        conn = trackdb.connect()
        try:
            chosen = [ledger.get_account(conn, account)] if account else [a for a in ledger.list_accounts(conn) if a["mode"] == "real"]
            if chosen == [None]:
                raise HTTPException(status_code=404, detail="Compte introuvable")
            parts = [(a, ledger.list_movements(conn, a["account_id"])) for a in chosen]
        finally:
            conn.close()
        return templates.TemplateResponse(request, "_wealth_habits.html", {"habits": behaviour.habits(parts, _page_prices(False)), **context(request)})

    @app.get("/fragments/wealth-bonds")
    def wealth_bonds_fragment(request: Request, account: str | None = None, bond: str | None = None,
                              bond_price: Annotated[float | None, Query(ge=1, le=250)] = None):
        """Obligations d'un compte, ou de tous les comptes réels, face à la courbe de la BCE (`wealth/bond_sheet.py`)."""
        from patrick.wealth import bond_sheet, ecb_curve, performance
        conn = trackdb.connect()
        try:
            chosen = [ledger.get_account(conn, account)] if account else [a for a in ledger.list_accounts(conn) if a["mode"] == "real"]
            if chosen == [None]:
                raise HTTPException(status_code=404, detail="Compte introuvable")
            prices = _page_prices(False)
            rows = [r for a in chosen for r in performance.holdings_table(ledger.list_movements(conn, a["account_id"]), prices, account=a)["rows"]]
        finally:
            conn.close()
        known = ecb_curve.latest()
        typed = {bond: bond_price / 100} if bond and bond_price else None
        return templates.TemplateResponse(request, "_wealth_bonds.html", {
            "curve_day": known[0] if known else None, "curve_page": ecb_curve.PAGE, "chosen": bond, "typed_price": bond_price,
            "s": bond_sheet.sheet(rows, known[1], utc_today(), typed) if known else None,
            "page": f"/patrimoine/comptes/{account}" if account else "/patrimoine", **context(request)})

    @app.get("/mouvements")
    def movements_page(request: Request):
        conn = trackdb.connect()
        try:
            accounts = ledger.list_accounts(conn)
            by_id = {a["account_id"]: a for a in accounts}
            movements = [m for m in ledger.list_movements(conn, actions=False) if m["account_id"] in by_id]
        finally:
            conn.close()
        movements.sort(key=lambda m: (m["ts"], m["movement_id"]), reverse=True)
        return templates.TemplateResponse(request, "mouvements.html", {
            "accounts": accounts, "by_id": by_id, "movements": movements,
            "movement_kinds": ledger.MOVEMENT_KINDS, **context(request)})

    # ---------------------------------------------------------------- API

    @app.post("/api/wealth/accounts")
    async def api_create_account(request: Request):
        b = _json_body(await request.body())
        # Absent -> the wrapper's default benchmark; "" -> explicitly none.
        benchmark = (b.get("benchmark") or None) if "benchmark" in b else "__default__"
        account_id = _ledger_call(ledger.create_account, b.get("name"), b.get("kind"), b.get("mode", "real"),
                                  b.get("currency") or "EUR", benchmark, b.get("opened_on") or None)
        return {"account_id": account_id}

    @app.patch("/api/wealth/accounts/{account_id}")
    async def api_update_account(request: Request, account_id: str):
        b = _json_body(await request.body())
        _ledger_call(ledger.update_account, account_id, **b)
        return {"ok": True}

    @app.delete("/api/wealth/accounts/{account_id}")
    def api_delete_account(account_id: str):
        _ledger_call(ledger.delete_account, account_id)
        return {"ok": True}

    @app.post("/api/wealth/accounts/{account_id}/clone")
    async def api_clone_account(request: Request, account_id: str):
        b = _json_body(await request.body())
        return {"account_id": _ledger_call(ledger.clone_as_fictive, account_id, b.get("name") or None)}

    @app.post("/api/wealth/accounts/{account_id}/movements")
    async def api_add_movement(request: Request, account_id: str):
        b = _json_body(await request.body())
        return {"movement_id": _ledger_call(ledger.add_movement, account_id, b)}

    @app.post("/api/wealth/accounts/{account_id}/movements/check")
    async def api_check_movement(request: Request, account_id: str):
        """Mouvements déjà enregistrés identiques à celui qu'on saisit (AM33). Rien n'est écrit ; la page demande une confirmation."""
        b = _json_body(await request.body())
        return {"duplicates": _ledger_call(
            lambda conn: entry.find_duplicates(ledger.list_movements(conn, account_id, actions=False), ledger.normalize_movement(b)))}

    @app.post("/api/wealth/accounts/{account_id}/trade")
    async def api_trade(request: Request, account_id: str):
        """Buy or sell from a position (`wealth.trade`); `preview: true`
        returns the computed trade without writing anything."""
        b = _json_body(await request.body())
        return _ledger_call(wealth_trade.trade, account_id, b)

    @app.post("/api/wealth/accounts/{account_id}/corporate-actions")
    async def api_corporate_action(request: Request, account_id: str):
        """IM30 : fusion, scission, changement de symbole ou division ; `preview: true` calcule l'effet sans rien écrire."""
        return _ledger_call(corporate.record, account_id, _json_body(await request.body()))

    @app.delete("/api/wealth/corporate-actions/{uid}")
    def api_delete_corporate_action(uid: str):
        _ledger_call(corporate.delete, uid)
        return {"ok": True}

    @app.delete("/api/wealth/movements/{movement_id}")
    def api_delete_movement(movement_id: int):
        _ledger_call(ledger.delete_movement, movement_id)
        return {"ok": True}

    @app.post("/api/wealth/movements/{movement_id}/transfer")
    async def api_transfer_movement(request: Request, movement_id: int):
        b = _json_body(await request.body())
        return _ledger_call(ledger.transfer_movement, movement_id, str(b.get("account_id") or ""))

    @app.post("/api/wealth/accounts/{account_id}/import")
    async def api_import(request: Request, account_id: str):
        """`{"csv": "<text>", "commit": false, "accounts": {source:
        account_id | ""}}` -> preview; `commit: true` writes the rows whose
        status is empty (errors, skipped sources, internal transfers and
        duplicates are returned again, never silently dropped). `accounts`
        maps the values of the file's account column (Trade Republic:
        DEFAULT / PEA, bonds and crypto split out of DEFAULT) onto accounts,
        "" skipping one; absent -> `importer.suggest_mapping`, returned as
        `mapping`."""
        b = _json_body(await request.body())
        text = b.get("csv")
        if not isinstance(text, str):
            raise HTTPException(status_code=400, detail="champ csv (texte) manquant")
        mapping = b.get("accounts")
        mapping = {} if mapping is None else mapping
        if not isinstance(mapping, dict):
            raise HTTPException(status_code=400, detail="accounts : objet {source: compte} attendu")
        conn = trackdb.connect()
        try:
            target = ledger.get_account(conn, account_id)
            if target is None:
                raise HTTPException(status_code=404, detail="Compte introuvable")
            accounts = ledger.list_accounts(conn)
            known = {a["account_id"] for a in accounts}
            unknown = sorted(str(v) for v in mapping.values() if v and v not in known)
            if unknown:
                raise HTTPException(status_code=400, detail=f"compte(s) introuvable(s) : {unknown}")
            try:
                parsed = importer.parse_csv(text.encode("utf-8"), resolve=symbol_resolver(target["currency"]))
            except ledger.LedgerError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if b.get("accounts") is None:
                mapping = importer.suggest_mapping(parsed["rows"], accounts, account_id,
                                                   {a["account_id"]: ledger.list_movements(conn, a["account_id"], actions=False) for a in accounts})
            targets = {account_id, *(v for v in mapping.values() if v)}
            plan = importer.plan_import(parsed["rows"], mapping, account_id,
                                        {acc: ledger.list_movements(conn, acc, actions=False) for acc in targets})
            compared = [] if b.get("commit") else [
                {"account_id": acc, "name": next(a["name"] for a in accounts if a["account_id"] == acc),
                 **found} for acc in sorted(targets)
                if (found := reconcile.reconcile([r for r in plan if r["target"] == acc and not importer.is_pocket_transfer(r)
                                                  and r["status"] not in ("virement interne", "doublon autre compte")],
                                                 [m for m in ledger.list_movements(conn, acc, actions=False) if not importer.is_pocket_transfer(m)]))]
            written = 0
            if b.get("commit"):
                for row in plan:
                    if row["status"] == "":
                        ledger.add_movement(conn, row["target"], row)
                        written += 1
        finally:
            conn.close()
        return JSONResponse({
            "rows": plan,
            "errors": parsed["errors"], "warnings": parsed["warnings"], "columns": parsed["columns"],
            "sources": parsed["sources"], "mapping": mapping, "reconciliation": compared,
            "accounts": [{"account_id": a["account_id"], "name": a["name"], "kind": a["kind"], "mode": a["mode"]}
                         for a in accounts],
            "to_write": sum(1 for row in plan if row["status"] == ""), "written": written})
