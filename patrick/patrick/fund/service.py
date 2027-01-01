"""Cas d'usage du fonds : aperçu et passage d'ordres, correction, instantané
d'une stratégie, vue d'ensemble. Une fonction par écran/route ; la couche web
reste mince."""
from __future__ import annotations

import datetime as dt
import math
import re
import sqlite3
import threading
from dataclasses import dataclass

import pandas as pd

from patrick.core.clock import utc_today
from patrick.fund import engine, idempotency, instruments, kpis, prices, rules, store
from patrick.fund import fees as fees_mod

TICK_HALF = 0.5
POSITION_ID_RE = re.compile(r"^pos_[0-9a-f]{10}$")      # format des identifiants que le serveur attribue
TEXT_FIELDS = ("strategy_id", "position_id", "symbol", "instrument_kind", "side", "action", "note", "date")
CONTINUOUS_SERIES_WARNING = "série continue, sauts de roll non corrigés"
MAX_STALE_DAYS = 4        # écart toléré entre aujourd'hui et la dernière séance (week-end prolongé, matin)
_WRITE_LOCK = threading.RLock()   # validation + écriture d'un ordre : jamais deux à la fois dans ce processus


class FundRuleError(ValueError):
    """Ordre refusé : `blocking` liste les motifs (422 à l'API)."""

    def __init__(self, blocking: list[str]):
        super().__init__("; ".join(blocking))
        self.blocking = blocking


def current_date() -> dt.date:
    """Date du jour, isolée pour que les tests de routes puissent la figer."""
    return utc_today()


def _today(today: dt.date | None) -> dt.date:
    return today or current_date()


def _opening(orders: list[dict], position_id: str) -> dict | None:
    return next((o for o in orders if o["position_id"] == position_id and o["action"] == "open"), None)


def order_symbol(req: dict, orders: list[dict]) -> str | None:
    """Symbole coté d'un ordre : celui qu'il ouvre (contrat Yahoo pour un future) ou celui de la position qu'il touche. `None` quand la
    requête ne permet pas de le dire : `place_order` donnera le motif du refus."""
    if (req.get("action") or "open") != "open":
        opening = _opening(orders, req.get("position_id") or "")
        return opening["symbol"] if opening else None
    if req.get("instrument_kind") == "future":
        spec = req.get("spec") or {}
        fut = instruments.FUTURES_CATALOG.get(str(spec.get("root") or ""))
        try:
            year, month = _contract(spec)
        except store.FundError:
            return None
        return fut.yahoo_symbol(year, month) if fut is not None else None
    return str(req.get("symbol") or "").strip().upper() or None


def _number(value, name: str, *, positive: bool = False) -> float | None:
    if value is None or value == "":
        return None
    try:
        out = float(str(value).replace(",", ".").replace(" ", ""))
    except ValueError as exc:
        raise store.FundError(f"{name} invalide : {value!r}") from exc
    if not math.isfinite(out) or (positive and out <= 0):
        raise store.FundError(f"{name} invalide : {value!r}")
    return out


def _day(value, name: str = "date") -> pd.Timestamp:
    """Jour (sans heure ni fuseau) ; une valeur illisible est un refus lisible, jamais une exception."""
    try:
        day = pd.Timestamp(value)
    except (TypeError, ValueError) as exc:
        raise store.FundError(f"{name} invalide : {value!r}") from exc
    if pd.isna(day):
        raise store.FundError(f"{name} invalide : {value!r}")
    if day.tzinfo is not None:
        day = day.tz_localize(None)
    return day.normalize()


def _contract(spec: dict) -> tuple[int, int]:
    try:
        year, month = int(spec["year"]), int(spec["month"])
    except (KeyError, TypeError, ValueError) as exc:
        raise store.FundError("année et mois du contrat requis") from exc
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise store.FundError(f"contrat hors limites : {month}/{year}")
    return year, month


def _clean(req: dict) -> dict:
    """Types d'un corps de requête : texte, objet, entiers. Un champ mal typé est refusé avec son nom."""
    out = dict(req)
    for key in TEXT_FIELDS:
        if out.get(key) is not None and not isinstance(out[key], str):
            raise store.FundError(f"{key} invalide : texte attendu")
    if out.get("spec") is not None and not isinstance(out["spec"], dict):
        raise store.FundError("spec invalide : objet attendu")
    if out.get("note"):
        out["note"] = out["note"][:500]
    seed = out.get("fee_seed")
    if seed in (None, ""):
        out["fee_seed"] = None
    else:
        try:
            out["fee_seed"] = int(seed)
        except (TypeError, ValueError, OverflowError) as exc:
            raise store.FundError(f"graine des frais invalide : {seed!r}") from exc
        if not 0 <= out["fee_seed"] < 2**63:
            raise store.FundError(f"graine des frais invalide : {seed!r}")
    order_id = out.get("order_id")
    if order_id is not None and (isinstance(order_id, bool) or not isinstance(order_id, int)):
        raise store.FundError("order_id invalide : entier attendu")
    return out


def _check_new_position_id(conn: sqlite3.Connection, position_id: str, replace_order_id: int | None) -> None:
    """Un identifiant proposé par le client à l'ouverture : bien formé, et pas déjà celui d'une autre position
    (de n'importe quelle stratégie : la suppression d'une position se fait par cet identifiant)."""
    if not POSITION_ID_RE.fullmatch(position_id):
        raise store.FundError(f"identifiant de position invalide : {position_id[:40]!r}")
    own = store.get_order(conn, replace_order_id) if replace_order_id is not None else None
    if own is not None and own["position_id"] == position_id:           # correction de sa propre ouverture
        return
    if conn.execute("SELECT 1 FROM fund_order WHERE position_id = ? LIMIT 1", (position_id,)).fetchone():
        raise store.FundError("identifiant de position déjà utilisé")


def _execution_day(df: pd.DataFrame, requested, today: dt.date) -> tuple[pd.Timestamp, bool]:
    day = _day(requested)
    if day.date() > today:
        raise FundRuleError(["date d'exécution dans le futur"])
    known = df[df.index <= pd.Timestamp(today)]                  # jamais de cotation postérieure à aujourd'hui
    if known.empty or day < known.index[0]:
        first = (known.index[0] if not known.empty else df.index[0]).date()
        raise FundRuleError([f"pas de cotation avant le {first} pour ce symbole"])
    i = known.index.searchsorted(day)
    if i < len(known):
        exec_day = known.index[i]
    else:
        last = known.index[-1]
        if (pd.Timestamp(today) - last).days > MAX_STALE_DAYS:
            raise FundRuleError([(f"pas de cotation après le {last.date()} pour ce symbole "
                                  "(contrat échu ou données hors ligne)")])
        exec_day = last
    return exec_day, exec_day.date() == today


def _size_from_loss(max_loss: float, unit_loss: float, fees_for, whole: bool) -> float:
    """IM3 : la plus grande quantité dont la perte au seuil de sortie, frais d'entrée et de sortie compris (la sortie est supposée coûter
    autant que l'entrée), tient dans `max_loss`. Entière si `whole`, sinon à quatre chiffres. 0 : même la plus petite taille perd davantage."""
    rough = max_loss / unit_loss
    step = 1.0 if whole else 10.0 ** (math.floor(math.log10(rough)) - 3)
    top = n = math.floor(rough / step + 1e-9)
    for _ in range(200):
        if n < 1:
            n = 0
            break
        fee = fees_for(n * step)
        if n * step * unit_loss + 2 * fee <= max_loss + 1e-9:
            break
        top = n - 1
        n = min(top, math.floor((max_loss - 2 * fee) / unit_loss / step))
    else:
        return 0.0
    # le saut retire les frais de la taille refusée, plus élevés que ceux de la bonne : il peut descendre trop bas
    while n < top and (n + 1) * step * unit_loss + 2 * fees_for((n + 1) * step) <= max_loss + 1e-9:
        n += 1
    return n * step if whole else round(n * step, 10)


@dataclass
class _Instrument:
    """Ce que l'ordre vise : l'instrument, et la position à laquelle il s'applique (`opening` : son ordre d'ouverture, None à l'ouverture)."""
    kind: str
    side: str
    symbol: str
    position_id: str
    opening: dict | None = None
    future: instruments.FutureSpec | None = None
    year: int | None = None
    month: int | None = None

    @property
    def multiplier(self) -> float:
        return self.future.multiplier if self.future else 1.0


@dataclass
class _Quote:
    """Le cours et le change retenus pour l'ordre, à la séance d'exécution."""
    bars: pd.DataFrame
    currency: str
    requested: pd.Timestamp
    day: pd.Timestamp
    provisional: bool
    price: float
    source: str
    fx: float = 1.0


@dataclass
class _Size:
    """La taille demandée. `quantity` None : elle se déduit du montant ou de la perte acceptée, une fois les frais connus."""
    quantity: float | None
    amount: float | None
    max_loss: float | None
    by_amount: bool
    by_loss: bool
    exit_gap: float | None          # écart entre le cours et le seuil de sortie, positif du bon côté


def _instrument(conn: sqlite3.Connection, req: dict, req_spec: dict, orders: list[dict], action: str, replace_order_id: int | None) -> _Instrument:
    position_id = req.get("position_id")
    if action != "open":
        opening = _opening(orders, position_id or "")
        if opening is None:
            raise store.FundError("position introuvable")
        fut = instruments.FUTURES_CATALOG.get(opening["spec"].get("root")) if opening["instrument_kind"] == "future" else None
        return _Instrument(opening["instrument_kind"], opening["side"], opening["symbol"], position_id, opening, fut)
    kind, side = req.get("instrument_kind"), req.get("side")
    fut = year = month = None
    if kind not in store.INSTRUMENT_KINDS:
        raise store.FundError(f"type d'instrument inconnu : {kind!r}")
    if side not in ("long", "short"):
        raise store.FundError("sens requis : long ou short")
    if kind == "future":
        fut = instruments.FUTURES_CATALOG.get(str(req_spec.get("root") or ""))
        if fut is None:
            raise store.FundError("racine de future inconnue (voir le catalogue)")
        year, month = _contract(req_spec)
        if month not in fut.months:
            raise store.FundError(f"{fut.root} : pas de contrat en mois {month}")
        symbol = fut.yahoo_symbol(year, month)
    else:
        symbol = str(req.get("symbol") or "").strip().upper()
        if not symbol:
            raise store.FundError("symbole manquant")
    if position_id:
        _check_new_position_id(conn, position_id, replace_order_id)
    return _Instrument(kind, side, symbol, position_id or store.new_id("pos"), None, fut, year, month)


def _quote(conn: sqlite3.Connection, req: dict, ins: _Instrument, base: str, action: str, today: dt.date) -> _Quote:
    bars = prices.ensure_bars(conn, ins.symbol)
    if bars.df is None or bars.df.empty:
        raise FundRuleError([f"{ins.symbol} : aucune cotation disponible"])
    currency = ins.opening["currency"] if ins.opening else bars.currency
    if not currency:
        raise FundRuleError([f"{ins.symbol} : devise inconnue"])
    requested = _day(req.get("date") or today.isoformat())
    exec_day, provisional = _execution_day(bars.df, requested, today)
    expiry_iso = None
    if ins.kind == "future":
        expiry_iso = ins.opening["spec"].get("expiry") if ins.opening else ins.future.expiry(ins.year, ins.month).isoformat()
    if expiry_iso and action in ("open", "increase") and exec_day.date().isoformat() >= expiry_iso:
        raise FundRuleError([f"contrat échu le {expiry_iso} : ordre impossible à partir de cette date"])
    manual_price = _number(req.get("price"), "prix", positive=True)
    price = manual_price if manual_price is not None else float(bars.df["close"].loc[exec_day])
    out = _Quote(bars.df, currency, requested, exec_day, provisional, price, "manual" if manual_price is not None else "market")
    if currency != base:
        series = prices.fx_series(conn, base, currency)
        if series is None or series[series.index <= exec_day].empty:
            raise FundRuleError([f"change {base}/{currency} indisponible"])
        out.fx = float(series[series.index <= exec_day].iloc[-1])
    return out


def _asked_size(req: dict, req_spec: dict, ins: _Instrument, action: str, price: float) -> _Size:
    kind, side = ins.kind, ins.side
    quantity = _number(req.get("quantity"), "quantité", positive=True)
    amount = _number(req.get("amount"), "montant", positive=True)
    sized_by_amount = sized_by_loss = False
    max_loss = _number(req.get("max_loss"), "perte acceptée", positive=True) if action == "open" else None
    exit_level = None
    if action == "open":            # IM3 : le stop d'un future ou d'un CFD, un seuil de sortie indicatif pour une action ou un ETF
        exit_level = _number(req_spec.get("stop") if kind in engine.DERIV_KINDS else req.get("loss_stop"), "seuil de sortie", positive=True)
    exit_gap = (price - exit_level) * (1 if side == "long" else -1) if exit_level is not None else None
    if action in ("open", "increase"):
        if kind in engine.EQUITY_KINDS and quantity is None and amount is not None:
            sized_by_amount = True          # la quantité se calcule plus tard, une fois les frais connus
        elif quantity is None and max_loss is not None:
            if exit_level is None:
                raise store.FundError("perte acceptée : indique aussi le cours de sortie (stop)")
            if exit_gap <= 0:
                raise FundRuleError(["long : stop sous le prix" if side == "long" else "short : stop au-dessus du prix"])
            sized_by_loss = True
        elif quantity is None:
            raise store.FundError("quantité ou montant requis")
    elif action == "reduce" and quantity is None:
        raise store.FundError("quantité requise")
    elif action == "close" or action == "modify":
        quantity = 0.0
    if (action in ("open", "increase", "reduce") and kind in ("equity", "etf", "future")
            and quantity is not None):
        if abs(quantity - round(quantity)) > 1e-9 or round(quantity) < 1:
            raise store.FundError("quantité entière >= 1 requise")
        quantity = float(round(quantity))
    return _Size(quantity, amount, max_loss, sized_by_amount, sized_by_loss, exit_gap)


def _order_spec(req_spec: dict, ins: _Instrument, quote: _Quote, action: str) -> tuple[dict, dict]:
    """`(caractéristiques enregistrées avec l'ordre, réglages des frais)`, seuils de sortie vérifiés."""
    kind, side, fut, price = ins.kind, ins.side, ins.future, quote.price
    spec: dict = {}
    fee_ctx: dict = dict(ins.opening["spec"].get("fee_ctx", {})) if ins.opening else {}
    if action == "open":
        if kind == "future":
            spec.update({"root": fut.root, "year": ins.year, "month": ins.month,
                         "multiplier": fut.multiplier, "margin_per_unit": fut.margin,
                         "expiry": fut.expiry(ins.year, ins.month).isoformat()})
            fee_ctx = {"commission_per_contract_base": fut.commission * quote.fx,
                       "tick_bps": TICK_HALF * fut.tick_size / price * 1e4}
        elif kind == "cfd":
            cls = instruments.classify_cfd_underlying(ins.symbol)
            cap = instruments.CFD_LEVERAGE_CAPS[cls]
            leverage = _number(req_spec.get("leverage"), "levier", positive=True) or min(cap, 5.0)
            spec.update({"leverage": leverage, "underlying_class": cls})
            fee_ctx = {"fee_class": instruments.CFD_FEE_CLASS[cls]}
            if ins.symbol.endswith("=F"):
                spec["price_quality"] = "continuous_roll_unadjusted"
        if kind in engine.DERIV_KINDS:
            spec["fee_ctx"] = fee_ctx
    if kind in engine.DERIV_KINDS and action in ("open", "modify"):
        for key in ("stop", "target"):
            if key in req_spec:
                spec[key] = _number(req_spec[key], key, positive=True)
        if action == "modify" and req_spec.get("leverage") not in (None, ""):
            spec["leverage"] = _number(req_spec["leverage"], "levier", positive=True)
        stop, target = spec.get("stop"), spec.get("target")
        if action == "open":
            if side == "long" and ((stop and stop >= price) or (target and target <= price)):
                raise FundRuleError(["long : stop sous le prix et objectif au-dessus"])
            if side == "short" and ((stop and stop <= price) or (target and target >= price)):
                raise FundRuleError(["short : stop au-dessus du prix et objectif en dessous"])
    return spec, fee_ctx


def _fee_rule(req: dict, strategy: dict, ins: _Instrument, quote: _Quote, action: str, fee_ctx: dict, fee_seed):
    """La fonction quantité -> `(frais, origine, détail)` : le dimensionnement par montant ou par perte en a besoin."""
    kind, mult, price, fx = ins.kind, ins.multiplier, quote.price, quote.fx
    adv = None
    vol = quote.bars["volume"].tail(20).mean()
    if kind in engine.EQUITY_KINDS and vol and not math.isnan(vol):
        adv = float(vol) * price * fx

    # QT1 : impact de marché, seulement pour un fonds du laboratoire qui l'a demandé, et sur ce que l'on savait à la date de l'ordre
    impact_coef = strategy.get("impact_coef") if strategy.get("category") == "lab" and kind in engine.EQUITY_KINDS else None
    past = quote.bars[quote.bars.index <= quote.day].tail(fees_mod.IMPACT_WINDOW + 1) if impact_coef else None
    day_volume = float(past["volume"].tail(fees_mod.IMPACT_WINDOW).mean()) if impact_coef else 0.0
    day_vol = float(past["close"].pct_change().std()) if impact_coef and len(past) > 2 else 0.0

    def impact_of(qty: float) -> float:
        if not impact_coef or not day_volume > 0:
            return 0.0
        return fees_mod.market_impact(qty * mult * price * fx, qty / day_volume, day_vol, float(impact_coef))

    def fees_for(qty: float):
        """(frais, origine, détail) d'un ordre de `qty` ; frais saisis, nuls (modification) ou estimés."""
        if action == "modify":
            return 0.0, "manual", None
        if req.get("fees_mode") == "manual":
            typed = _number(req.get("fees"), "frais")
            if typed is None or typed < 0:
                raise store.FundError("frais manuels : montant >= 0 requis")
            return typed, "manual", None
        ctx = fees_mod.FeeContext(kind=kind, notional_base=qty * mult * price * fx, quantity=qty,
                                  currency=quote.currency, base_currency=strategy["base_currency"], adv_notional_base=adv,
                                  flat_fee=strategy.get("fee_flat"), impact=impact_of(qty), **fee_ctx)
        breakdown = fees_mod.estimate_fees(ctx, fee_seed)
        return breakdown.total, "estimated", breakdown
    return fees_for


def _size_from_amount(amount: float, unit: float, fees_for) -> float:
    """« Investir ce montant » : titres ET frais tiennent dans le montant (sinon « tout mon cash » serait refusé)."""
    qty = math.floor(amount / unit)
    for _ in range(100):
        if qty < 1:
            break
        if qty * unit + fees_for(float(qty))[0] <= amount + 1e-9:
            break
        qty = min(qty - 1, math.floor((amount - fees_for(float(qty))[0]) / unit))
    else:
        qty = 0
    if qty < 1:
        raise FundRuleError(["montant insuffisant pour une action entière"])
    return float(qty)


def _prepare(conn: sqlite3.Connection, req: dict, today: dt.date, replace_order_id: int | None = None,
             orders: list[dict] | None = None) -> dict:
    """`orders` : ordres du fonds à prendre en compte à la place de ceux de la base (import CSV : ceux des lignes précédentes en plus)."""
    req = _clean(req)
    strategy = store.get_strategy(conn, req.get("strategy_id") or "")
    if strategy is None:
        raise store.FundError("stratégie introuvable")
    base = strategy["base_currency"]
    orders = store.list_orders(conn, strategy["strategy_id"]) if orders is None else orders
    action = req.get("action") or "open"
    if action not in store.ACTIONS:
        raise store.FundError(f"action inconnue : {action!r}")
    req_spec = dict(req.get("spec") or {})
    ins = _instrument(conn, req, req_spec, orders, action, replace_order_id)
    quote = _quote(conn, req, ins, base, action, today)
    size = _asked_size(req, req_spec, ins, action, quote.price)
    spec, fee_ctx = _order_spec(req_spec, ins, quote, action)

    n_orders = sum(1 for o in orders if o["position_id"] == ins.position_id) + 1
    fee_seed = req.get("fee_seed")
    if action != "modify" and req.get("fees_mode") != "manual":
        fee_seed = fee_seed or fees_mod.make_seed(strategy["strategy_id"], ins.position_id,
                                                  quote.day.date().isoformat(), n_orders)
    fees_for = _fee_rule(req, strategy, ins, quote, action, fee_ctx, fee_seed)
    quantity = size.quantity
    if size.by_amount:
        quantity = _size_from_amount(size.amount, quote.price * quote.fx, fees_for)
    if size.by_loss:
        unit_loss = size.exit_gap * ins.multiplier * quote.fx
        quantity = _size_from_loss(size.max_loss, unit_loss, lambda q: fees_for(q)[0], ins.kind != "cfd")
        if not quantity:
            raise FundRuleError([f"perte acceptée trop petite : une seule unité perdrait déjà {unit_loss + 2 * fees_for(1.0)[0]:,.2f} {base} au stop"])
    if action == "close":
        quantity = _remaining(conn, strategy, orders, ins.position_id, today)
    fees, fees_source, breakdown = fees_for(quantity)
    planned_loss = quantity * size.exit_gap * ins.multiplier * quote.fx + 2 * fees if size.exit_gap is not None and size.exit_gap > 0 else None
    # AM2 : de quand date le cours utilisé. L'heure du relevé ne se donne que pour le cours du jour, qui bouge encore.
    quoted = quote.source == "market" and action != "modify"
    read_at = (prices.get_meta(conn, ins.symbol) or {}).get("refreshed_at") if quoted and quote.provisional else None
    quote_info = {"quote_day": quote.day.date().isoformat() if quoted else None,
                  "quote_age_days": (today - quote.day.date()).days if quoted else None,
                  "quote_read_at": f"{read_at.replace(' ', 'T')}+00:00" if read_at else None}      # stocké en UTC sans fuseau
    candidate = {
        "order_id": replace_order_id, "strategy_id": strategy["strategy_id"], "position_id": ins.position_id,
        "ts": quote.day.date().isoformat(), "action": action, "instrument_kind": ins.kind, "symbol": ins.symbol,
        "side": ins.side, "quantity": quantity, "price": None if action == "modify" else quote.price,
        "price_source": None if action == "modify" else quote.source, "currency": quote.currency, "fx_rate": quote.fx,
        "fees": fees, "fees_source": fees_source, "fee_seed": fee_seed, "spec": spec, "note": req.get("note"),
        "requested": quote.requested.date().isoformat(),   # date demandée (≠ ts quand il n'y a pas de séance)
    }
    return {"strategy": strategy, "orders": orders, "candidate": candidate, "provisional": quote.provisional,
            "breakdown": breakdown, "multiplier": ins.multiplier, "opening": ins.opening, "future": ins.future, "quote_info": quote_info,
            "fees_for": lambda q: fees_for(q)[0], "planned_loss": planned_loss}


def _remaining(conn, strategy, orders, position_id, today) -> float:
    market, _ = prices.build_market(conn, [o for o in orders if o["position_id"] == position_id],
                                    strategy["base_currency"], with_rates=False)
    res = engine.simulate(strategy, orders, market, end=today)
    pos = next((p for p in res.positions if p["position_id"] == position_id), None)
    return float(pos["quantity"]) if pos else 0.0


def _evaluate(conn: sqlite3.Connection, prep: dict, today: dt.date, suggest: bool = False) -> tuple[rules.Check, engine.SimResult, list[str]]:
    """`suggest` : si seule la taille bloque l'ordre, `prep["max_quantity"]` reçoit la plus grande quantité acceptée (AM1)."""
    strategy, orders, cand = prep["strategy"], prep["orders"], prep["candidate"]
    market, notes = prices.build_market(conn, orders + [cand], strategy["base_currency"], opened_on=strategy.get("opened_on"))
    check, result = rules.validate(strategy, orders, cand, market, today)
    if suggest and check.details and cand["action"] in ("open", "increase", "reduce") and all(d["rule"] in rules.SIZE_RULES for d in check.details):
        prep["max_quantity"] = rules.largest_passing(strategy, orders, cand, market, today, result, prep["fees_for"], cand["instrument_kind"] != "cfd")
    return check, result, notes


def _leverage_on(orders: list[dict], position_id: str, day: str) -> float | None:
    """Levier de la position à `day` : celui de l'ouverture, ou de la dernière modification datée au plus de ce jour."""
    leverage = None
    for o in sorted((o for o in orders if o["position_id"] == position_id), key=lambda o: (o["ts"], o["order_id"])):
        if o["ts"] > day:
            break
        if o["action"] in ("open", "modify") and o["spec"].get("leverage") is not None:
            leverage = o["spec"]["leverage"]
    return leverage


def _allocation(result: engine.SimResult, position_id: str) -> dict | None:
    """AF1 : répartition d'aujourd'hui sans puis avec la position ouverte par l'ordre : `[{symbol, value}]` (`symbol` None : liquidités
    disponibles). Un future ou un CFD compte pour sa marge. Les positions ne se touchent pas dans le moteur : retirer celle-ci revient à
    retirer son P&L de la valeur nette, sans second rejeu."""
    if result.daily.empty:
        return None
    nav = float(result.daily["nav"].iloc[-1])
    mine = next((p for p in result.positions if p["position_id"] == position_id), None)
    if mine is None:
        return None

    def split(positions: list[dict], total: float) -> list[dict]:
        held: dict[str, float] = {}
        for p in positions:
            if p["status"] == "open":
                held[p["symbol"]] = held.get(p["symbol"], 0.0) + (p["value_base"] if p["kind"] in engine.EQUITY_KINDS else p["margin"])
        items = [{"symbol": s, "value": v} for s, v in sorted(held.items(), key=lambda kv: -kv[1])]
        return [*items, {"symbol": None, "value": total - sum(held.values())}]
    others = [p for p in result.positions if p is not mine]
    return {"before": split(others, nav - mine["pnl"]), "after": split(result.positions, nav)}


def _preview(prep: dict, check: rules.Check, result: engine.SimResult, notes: list[str]) -> dict:
    c, mult = prep["candidate"], prep["multiplier"]
    price = c["price"]
    notional_local = None if price is None else c["quantity"] * mult * price
    notional_base = None if notional_local is None else notional_local * c["fx_rate"]
    margin = None
    if c["instrument_kind"] == "future":
        margin = c["quantity"] * prep["future"].margin * c["fx_rate"]
    elif c["instrument_kind"] == "cfd" and notional_base is not None:
        leverage = c["spec"].get("leverage") or _leverage_on(prep["orders"], c["position_id"], c["ts"]) or 1.0
        margin = notional_base / float(leverage)
    underlying = None
    if c["instrument_kind"] == "cfd":
        underlying = c["spec"].get("underlying_class") or (prep["opening"] or {}).get("spec", {}).get("underlying_class")
    day = pd.Timestamp(c["ts"])
    row = result.daily.loc[day] if day in result.daily.index else None
    b = prep["breakdown"]
    warnings = check.warnings + notes
    if c["spec"].get("price_quality") or (prep["opening"] or {}).get("spec", {}).get("price_quality"):
        warnings = [*warnings, CONTINUOUS_SERIES_WARNING]
    return {
        "ok": not check.blocking, "blocking": check.blocking, "details": check.details, "max_quantity": prep.get("max_quantity"), "warnings": warnings,
        "order": {k: v for k, v in c.items() if k != "spec"} | {"spec": c["spec"]},
        "preview": {
            "symbol": c["symbol"], "exec_day": c["ts"], "price": price, "price_source": c["price_source"],
            **prep["quote_info"],
            "currency": c["currency"], "fx_rate": c["fx_rate"], "quantity": c["quantity"],
            "notional_local": notional_local, "notional_base": notional_base, "margin_required": margin,
            "fees": {"total": c["fees"], "source": c["fees_source"], "seed": c["fee_seed"],
                     "commission": b.commission if b else None, "spread": b.spread if b else None,
                     "fx": b.fx if b else None, "impact": b.impact if b else None},
            "planned_loss": prep["planned_loss"],
            "allocation": _allocation(result, c["position_id"]) if c["action"] == "open" else None,
            "buying_power_after": None if row is None else float(row["buying_power"]),
            "cash_after": None if row is None else float(row["cash"]),
            "provisional": prep["provisional"], "position_id": c["position_id"],
            "underlying_class": underlying,
            "leverage_cap": instruments.CFD_LEVERAGE_CAPS.get(underlying) if underlying else None,
        },
    }


def quote(conn: sqlite3.Connection, req: dict, today: dt.date | None = None) -> dict:
    """Aperçu d'un ordre : ne bloque pas, n'écrit rien, renvoie motifs de refus et avertissements."""
    today = _today(today)
    try:
        prep = _prepare(conn, req, today, replace_order_id=req.get("order_id"))
    except FundRuleError as exc:
        return {"ok": False, "blocking": exc.blocking, "warnings": [], "order": None, "preview": None}
    except store.FundError as exc:       # saisie en cours : motif affiché, pas une erreur HTTP
        return {"ok": False, "blocking": [str(exc)], "warnings": [], "order": None, "preview": None}
    check, result, notes = _evaluate(conn, prep, today, suggest=True)
    return _preview(prep, check, result, notes)


def order_template(conn: sqlite3.Connection, order_id: int) -> dict | None:
    """IM2 : les champs du ticket qui recopient un ordre passé (instrument, sens, taille, stop) ; ni sa date, ni son prix, ni ses frais."""
    order = store.get_order(conn, order_id)
    if order is None or order["action"] not in ("open", "increase"):
        return None
    opening = _opening(store.list_orders(conn, order["strategy_id"]), order["position_id"]) or order
    kind, spec = order["instrument_kind"], opening.get("spec") or {}
    out = {"strategy_id": order["strategy_id"], "instrument_kind": kind, "side": order["side"], "copied_from": order["ts"]}
    if kind == "future":
        return out | {"root": spec.get("root"), "contract": f"{spec.get('year')}-{spec.get('month')}", "contracts": order["quantity"],
                      "stop": spec.get("stop"), "target": spec.get("target")}
    out["symbol"] = order["symbol"]
    if kind == "cfd":
        return out | {"units": order["quantity"], "leverage": spec.get("leverage"), "stop": spec.get("stop"), "target": spec.get("target")}
    return out | {"quantity": order["quantity"]}


def deletion_effect(conn: sqlite3.Connection, position_id: str, today: dt.date | None = None) -> dict:
    """AM3 : ce que changerait la suppression d'une position, sans rien écrire : `nav_before`, `nav_after`, `n_orders`, et `new_problems`, les
    refus que les ordres restants rencontreraient (retirer une position gagnante peut priver de liquidités un achat postérieur)."""
    today = _today(today)
    row = conn.execute("SELECT strategy_id FROM fund_order WHERE position_id = ? LIMIT 1", (position_id,)).fetchone()
    if row is None:
        raise store.FundError("position introuvable")
    strategy = store.get_strategy(conn, row[0])
    orders = store.list_orders(conn, row[0])
    kept = [o for o in orders if o["position_id"] != position_id]
    market, _ = prices.build_market(conn, orders, strategy["base_currency"], opened_on=strategy.get("opened_on"))
    before, after = (engine.simulate(strategy, part, market, end=today) for part in (orders, kept))

    def nav(result: engine.SimResult) -> float:
        return float(result.daily["nav"].iloc[-1]) if len(result.daily) else float(strategy["initial_capital"])
    known = {(v["day"], v["message"].split(" (")[0]) for v in before.violations}       # le montant entre parenthèses change, pas le refus
    problems = [v["message"] for v in after.violations if (v["day"], v["message"].split(" (")[0]) not in known]
    return {"position_id": position_id, "n_orders": len(orders) - len(kept), "nav_before": nav(before), "nav_after": nav(after),
            "new_problems": problems}


def place_order(conn: sqlite3.Connection, req: dict, today: dt.date | None = None) -> dict:
    """Écrit l'ordre et renvoie son aperçu. Un envoi déjà traité (`request_id`, voir `idempotency`) redonne la première réponse."""
    today = _today(today)
    with _WRITE_LOCK:
        done = idempotency.seen(conn, req)
        if done is not None:
            return done
        prep = _prepare(conn, req, today)
        check, result, notes = _evaluate(conn, prep, today)
        if check.blocking:
            raise FundRuleError(check.blocking)
        preview = _preview(prep, check, result, notes)
        try:
            order_id = store.insert_order(conn, prep["candidate"], also=lambda i: idempotency.record(conn, req, {"order_id": i, **preview}))
        except sqlite3.IntegrityError:
            done = idempotency.seen(conn, req)          # un autre processus vient d'écrire le même envoi
            if done is None:
                raise
            return done
    return {"order_id": order_id, **preview}


def correct_order(conn: sqlite3.Connection, order_id: int, req: dict, today: dt.date | None = None) -> dict:
    """Corrige l'ordre d'ouverture d'une position (instrument et sens inchangés)."""
    today = _today(today)
    existing = store.get_order(conn, order_id)
    if existing is None or existing["action"] != "open":
        raise store.FundError("seul l'ordre d'ouverture d'une position peut être corrigé")
    merged = {**req, "strategy_id": existing["strategy_id"], "action": "open",
              "position_id": existing["position_id"], "instrument_kind": existing["instrument_kind"],
              "side": existing["side"], "symbol": existing["symbol"]}
    if req.get("spec") is not None and not isinstance(req["spec"], dict):
        raise store.FundError("spec invalide : objet attendu")
    if existing["instrument_kind"] == "future":
        merged["spec"] = {**{k: existing["spec"][k] for k in ("root", "year", "month")}, **(req.get("spec") or {})}
    # Ce que la correction ne mentionne pas reste tel quel : date, prix et frais saisis à la main, tirage des frais.
    merged.setdefault("date", existing["ts"])
    if "price" not in req and existing["price_source"] == "manual":
        merged["price"] = existing["price"]
    if "fees_mode" not in req:
        if existing["fees_source"] == "manual":
            merged["fees_mode"], merged["fees"] = "manual", existing["fees"]
        else:
            merged["fees_mode"] = "estimated"
    if merged["fees_mode"] != "manual":
        merged.setdefault("fee_seed", existing["fee_seed"])
    with _WRITE_LOCK:
        prep = _prepare(conn, merged, today, replace_order_id=order_id)
        check, result, notes = _evaluate(conn, prep, today)
        if check.blocking:
            raise FundRuleError(check.blocking)
        store.update_order(conn, order_id, prep["candidate"])
    return {"order_id": order_id, **_preview(prep, check, result, notes)}


# ------------------------------------------------------------- instantanés

def _classes_compared(conn: sqlite3.Connection) -> int:
    """Classes d'actifs que la Synthèse a classées par signal regroupé : autant de choix possibles de la « meilleure classe » (0 si rien n'est calculé)."""
    from patrick.tracking import pooled_signal

    try:
        return len(pooled_signal.class_summary(pooled_signal.load(conn)))
    except sqlite3.Error:
        return 0


def _n_choices(conn: sqlite3.Connection) -> int:
    """Choix parmi lesquels une stratégie a été retenue : toutes celles du fonds (archivées comprises) et les classes d'actifs de la Synthèse."""
    return kpis.deflation_trials(len(store.list_strategies(conn, include_archived=True)), _classes_compared(conn))


def strategy_snapshot(conn: sqlite3.Connection, strategy: dict, today: dt.date | None = None, n_choices: int | None = None) -> dict:
    """`n_choices` : `_n_choices(conn)` déjà calculé, le même pour toutes les stratégies d'une vue d'ensemble."""
    today = _today(today)
    orders = store.list_orders(conn, strategy["strategy_id"])
    market, notes = prices.build_market(conn, orders, strategy["base_currency"], opened_on=strategy.get("opened_on"))
    result = engine.simulate(strategy, orders, market, end=today)
    strategy_kpis = kpis.compute(strategy, result)
    strategy_kpis["deflated"] = kpis.deflated(result.daily, _n_choices(conn) if n_choices is None else n_choices)
    return {"strategy": strategy, "kpis": strategy_kpis, "positions": result.positions,
            "series": kpis.series_points(result.daily), "orders": orders, "notes": notes,
            "violations": [v["message"] for v in result.violations],
            "alert_days": result.alert_days}


def _totals(snaps: list[dict]) -> dict:
    """Somme d'un ensemble de stratégies de MÊME nature (une catégorie, ou une enveloppe dans une catégorie) : capital, valeur, P&L net et avant
    frais (frais de transaction + financement), et combien de stratégies tombent dans chaque lecture (`kpis.edge_verdict`)."""
    capital = sum(s["kpis"]["capital"] for s in snaps)
    nav = sum(s["kpis"]["nav"] for s in snaps)
    costs = sum(s["kpis"].get("costs", 0.0) for s in snaps)
    gross_pnl = nav - capital + costs
    verdicts = {v: sum(1 for s in snaps if s["kpis"].get("edge_verdict") == v) for v in kpis.EDGE_VERDICTS}
    return {"nav": nav, "capital": capital, "pnl": nav - capital, "pnl_pct": (nav - capital) / capital if capital else None,
            "gross_pnl": gross_pnl, "gross_pnl_pct": gross_pnl / capital if capital else None, "costs": costs,
            "fees": sum(s["kpis"]["fees"] for s in snaps), "financing": sum(s["kpis"]["financing"] for s in snaps),
            "edge_verdict": kpis.edge_verdict(gross_pnl, nav - capital, any(s["orders"] for s in snaps)),
            "verdicts": verdicts, "n_strategies": len(snaps)}


def _breakdown(snaps: list[dict], nav: float) -> list[dict]:
    return [{"strategy_id": s["strategy"]["strategy_id"], "name": s["strategy"]["name"], "wrapper": s["strategy"]["wrapper"],
             "nav": s["kpis"]["nav"], "share": s["kpis"]["nav"] / nav if nav > 0 else None} for s in snaps]


def overview(conn: sqlite3.Connection, today: dt.date | None = None, on_step=None) -> dict:
    """Toutes les stratégies non archivées. `fund` : total consolidé (API seulement : la page ne somme jamais deux catégories). `categories` :
    l'arborescence de la page (ADR 0026, 0029), une entrée par catégorie non vide, dans l'ordre de `store.CATEGORIES` : `category`, `fund` (total
    de la catégorie), `breakdown` (parts relatives à la catégorie : mélanger un capital virtuel de 10 M€ et un fonds de 5 000 € ne dirait rien),
    `groups` (les stratégies, par enveloppe pour les fonds reproductibles, chacune avec son sous-total `fund` ; un seul groupe `wrapper = None`
    pour les fonds quant et les fonds de test). `on_step(i)` (facultatif) est appelée avant chaque stratégie."""
    snaps = []
    n_choices = _n_choices(conn)
    with prices.bars_memo():        # B20 : un symbole commun à plusieurs stratégies n'est lu qu'une fois
        for index, strategy in enumerate(store.list_strategies(conn)):
            if on_step is not None:
                on_step(index)      # avancement du calcul (barre de chargement de /fonds et /simulate) : la stratégie `index` commence
            snaps.append(strategy_snapshot(conn, strategy, today, n_choices))
    total = _totals(snaps)
    categories = []
    for category in store.CATEGORIES:
        mine = [s for s in snaps if s["strategy"].get("category", "quant") == category]
        if not mine:
            continue
        totals = _totals(mine)
        wrappers = [w for w in store.WRAPPERS if any(s["strategy"]["wrapper"] == w for s in mine)] if category == "real" else [None]
        groups = []
        for w in wrappers:
            members = [s for s in mine if w is None or s["strategy"]["wrapper"] == w]
            groups.append({"wrapper": w, "strategies": members, "fund": _totals(members)})
        categories.append({"category": category, "fund": totals, "breakdown": _breakdown(mine, totals["nav"]), "groups": groups})
    return {"strategies": snaps, "categories": categories,
            "fund": {**total, "breakdown": _breakdown(snaps, total["nav"])}}
