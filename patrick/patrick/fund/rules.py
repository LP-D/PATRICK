"""Règles d'enveloppe et de marge (spec §9).

Deux étages : `static_checks` (propres à l'ordre : sens, type, devise,
plafond de levier) et `validate`, qui rejoue TOUTE la chronologie de la
stratégie avec l'ordre candidat et ne retient que les violations nouvelles
par rapport à la chronologie existante -- un ordre antidaté est refusé s'il
invalide un événement postérieur, sans que d'anciennes anomalies de données
bloquent définitivement la stratégie."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass, field

from patrick.fund import engine, instruments
from patrick.wealth.ledger import PEA_LIKELY_ELIGIBLE_SUFFIXES

MAX_BASELINES = 16                # chronologies de référence gardées en mémoire (quelques couples jour/message chacune)
_BASELINES: OrderedDict[str, tuple[tuple[str, str], ...]] = OrderedDict()
_BASELINES_LOCK = threading.Lock()


@dataclass
class Check:
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def static_checks(strategy: dict, order: dict, today: dt.date) -> Check:
    chk = Check()
    action, kind, side = order["action"], order["instrument_kind"], order["side"]
    spec = order.get("spec") or {}
    if order["ts"] > today.isoformat():
        chk.blocking.append("date d'exécution dans le futur")
    if order.get("requested", order["ts"]) < strategy["opened_on"]:
        chk.blocking.append(f"date antérieure à l'ouverture de la stratégie ({strategy['opened_on']})")
    if action in ("open", "increase", "reduce") and not (order.get("quantity") and order["quantity"] > 0):
        chk.blocking.append("quantité strictement positive requise")
    if action != "modify" and not (order.get("price") and order["price"] > 0):
        chk.blocking.append("prix indisponible")
    if kind in engine.EQUITY_KINDS and side == "short":
        chk.blocking.append("vente à découvert impossible sur action/ETF (compte comptant) : passer par un CFD "
                            "ou un future")
    if strategy["wrapper"] == "PEA":
        if side == "short":
            chk.blocking.append("PEA : positions longues seulement")
        if kind in engine.DERIV_KINDS:
            chk.blocking.append("PEA : ni future ni CFD")
        if order["currency"] != "EUR":
            chk.blocking.append("PEA : titres cotés en euro seulement")
        if kind in engine.EQUITY_KINDS and not order["symbol"].endswith(PEA_LIKELY_ELIGIBLE_SUFFIXES):
            chk.warnings.append(f"PEA : {order['symbol']} probablement non éligible (place hors UE/EEE)")
    if kind == "cfd" and action in ("open", "modify") and spec.get("leverage") is not None:
        cap = instruments.cfd_leverage_cap(order["symbol"])
        if float(spec["leverage"]) > cap:
            chk.blocking.append(f"CFD : levier {float(spec['leverage']):g}:1 > plafond {cap:g}:1 pour cette classe "
                                "d'actifs (client non professionnel)")
        if float(spec["leverage"]) < 1:
            chk.blocking.append("CFD : levier minimal 1:1")
    return chk


def _series_digest(h, label: str, series) -> None:
    """Contenu d'une série ou d'un tableau de cotations : colonnes, types, dates et valeurs."""
    columns = list(series.columns) if series.ndim == 2 else [series.name]
    dtypes = list(series.dtypes) if series.ndim == 2 else [series.dtype]
    h.update(repr((label, series.shape, columns, dtypes, series.index.dtype)).encode())
    h.update(series.index.to_numpy().astype("datetime64[ns]").tobytes())
    h.update(series.to_numpy(dtype=float).tobytes())


def _baseline_key(strategy: dict, orders: list[dict], market: engine.MarketData, today: dt.date) -> str:
    """Empreinte de TOUT ce que `engine.simulate(strategy, orders, market, end=today)` peut lire : la stratégie, les ordres, le jour, et le
    contenu des cours, changes et taux de SES symboles et devises (pas ceux du seul ordre candidat). Le contenu, pas la date du relevé : une
    cotation corrigée ou un historique lu plus loin en arrière change l'empreinte."""
    h = hashlib.sha256(json.dumps([strategy, orders, today.isoformat(), market.base_currency], sort_keys=True, default=repr).encode())
    for symbol in sorted({o["symbol"] for o in orders} & market.bars.keys()):
        _series_digest(h, f"bars {symbol}", market.bars[symbol])
    for currency in sorted({o["currency"] for o in orders}):
        h.update(repr((currency, market.ref_rates.get(currency))).encode())
        for label, source in (("fx", market.fx), ("rate", market.ref_rate_history)):
            if source.get(currency) is not None:
                _series_digest(h, f"{label} {currency}", source[currency])
    return h.hexdigest()


def baseline_violations(strategy: dict, orders: list[dict], market: engine.MarketData, today: dt.date) -> tuple[tuple[str, str], ...]:
    """(jour, message) des violations de la chronologie SANS l'ordre candidat. Le moteur est une fonction pure : même empreinte, même
    résultat, donc une seule simulation tant que rien de ce qu'il lit n'a changé (l'aperçu est redemandé à chaque frappe)."""
    key = _baseline_key(strategy, orders, market, today)
    with _BASELINES_LOCK:
        if key in _BASELINES:
            _BASELINES.move_to_end(key)
            return _BASELINES[key]
    found = tuple((v["day"], v["message"]) for v in engine.simulate(strategy, orders, market, end=today).violations)
    with _BASELINES_LOCK:           # deux fils peuvent avoir calculé la même : résultats égaux, le dernier reste
        _BASELINES[key] = found
        _BASELINES.move_to_end(key)
        while len(_BASELINES) > MAX_BASELINES:
            _BASELINES.popitem(last=False)
    return found


def clear_baselines() -> None:
    with _BASELINES_LOCK:
        _BASELINES.clear()


def validate(strategy: dict, orders: list[dict], candidate: dict, market: engine.MarketData, today: dt.date,
             baseline: engine.SimResult | None = None) -> tuple[Check, engine.SimResult]:
    """`orders` = chronologie SANS le candidat ; si le candidat porte un `order_id`
    déjà présent dans `orders`, il le remplace (correction)."""
    chk = static_checks(strategy, candidate, today)
    cid = candidate.get("order_id")
    if cid is None and candidate["action"] != "open":
        previous = [o["ts"] for o in orders if o["position_id"] == candidate["position_id"]]
        if previous and candidate["ts"] < max(previous):
            chk.blocking.append(f"date antérieure à l'ordre précédent de la position ({max(previous)})")
    timeline = [o for o in orders if cid is None or o.get("order_id") != cid] + [candidate]
    result = engine.simulate(strategy, timeline, market, end=today)
    # La référence ne sert qu'à écarter des violations : sans violation, elle ne changerait rien et n'est pas calculée.
    if baseline is not None:
        known = Counter((v["day"], v["message"]) for v in baseline.violations)
    else:
        known = Counter(baseline_violations(strategy, orders, market, today) if result.violations else ())
    # Une violation est « ancienne » si la même (jour, message) existait déjà : deux anomalies de même texte
    # mais de jours différents sont deux événements, la seconde n'est pas masquée par la première.
    seen: Counter = Counter()
    for v in result.violations:
        key = (v["day"], v["message"])
        seen[key] += 1
        if seen[key] > known[key]:
            chk.blocking.append(v["message"])
    if result.alert_days:
        chk.warnings.append(f"marge : la valeur nette passe sous 50 % de la marge requise "
                            f"({len(result.alert_days)} jour(s), dès le {result.alert_days[0]})")
    return chk, result
