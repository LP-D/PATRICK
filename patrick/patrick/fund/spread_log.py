"""Relevé quotidien, EN SÉANCE, de l'écart achat-vente (QT10, ADR 0054) : `fund/spread_check.py` avec un historique.

Une mesure isolée ne permet pas de juger les médianes posées à la main de `fund/fees.py`. Un passage par jour ouvré ajoute une ligne par
titre à `~/.patrick/spread_history.csv` ; le bilan prend la médiane du jour par classe, puis la médiane des jours, et ne conclut qu'à
partir de `MIN_DAYS` jours. Rien ici ne change un frais : la décision reste à Léon.

Un titre dont la place est fermée à l'heure du passage n'est pas lu (hors séance, Yahoo rend des écarts nuls ou figés), un jour férié non
plus (`marketState` de Yahoo). Un seul passage peut couvrir l'Europe et les États-Unis : entre 15 h 30 et 17 h 30, heure de Paris.
"""
from __future__ import annotations

import csv
import datetime as dt
import statistics
from collections.abc import Callable
from pathlib import Path

from patrick.core import paths
from patrick.data import session_calendar
from patrick.fund import spread_check
from patrick.fund.fees import SPREAD_MEDIAN_BPS

FIELDS = ("at_utc", "fee_class", "symbol", "bid", "ask", "bps")
MIN_DAYS = 20                      # un mois de séances
TOLERANCE = 1.5                    # la médiane du modèle « tient » si l'observé reste entre 1/1,5 et 1,5 fois sa valeur


def history_path() -> Path:
    return paths.home_dir() / "spread_history.csv"


def _yahoo_quote(symbol: str) -> tuple[float | None, float | None, str | None]:
    import yfinance as yf
    info = yf.Ticker(symbol).info or {}
    return info.get("bid"), info.get("ask"), info.get("marketState")


def record(now: dt.datetime | None = None, quote: Callable[[str], tuple] | None = None, path: Path | None = None) -> dict:
    """Relève les titres dont la place est en séance principale et ajoute leurs écarts à l'historique. Rend `{recorded, closed, missing}`
    (symboles) ; rien n'est écrit pour une place fermée ni pour une cotation inexploitable."""
    now, quote, path = now or dt.datetime.now(dt.UTC), quote or _yahoo_quote, path or history_path()
    out: dict[str, list[str]] = {"recorded": [], "closed": [], "missing": []}
    rows = []
    for fee_class, symbols in spread_check.SAMPLES.items():
        for symbol in symbols:
            if not session_calendar.market_is_open(session_calendar.classify_asset_class(symbol), now, symbol):
                out["closed"].append(symbol)
                continue
            try:
                bid, ask, state = quote(symbol)
            except Exception:  # noqa: BLE001 -- frontière fournisseur : un titre en échec manque au relevé, il ne l'arrête pas
                bid = ask = state = None
            if state not in (None, "REGULAR"):                   # jour férié : l'horaire dit ouvert, Yahoo dit fermé
                out["closed"].append(symbol)
                continue
            bps = spread_check.relative_spread_bps(bid, ask)
            if bps is None:
                out["missing"].append(symbol)
                continue
            rows.append((now.astimezone(dt.UTC).isoformat(timespec="seconds"), fee_class, symbol, bid, ask, round(bps, 3)))
            out["recorded"].append(symbol)
    if rows:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            if new:
                writer.writerow(FIELDS)
            writer.writerows(rows)
    return out


def report(path: Path | None = None) -> list[dict]:
    """Une ligne par classe de frais : `{fee_class, model_bps, measured_bps, days, low, high, ratio, verdict}`. `measured_bps` : médiane des
    médianes quotidiennes, `low` / `high` leurs extrêmes ; `verdict` : `short` (moins de `MIN_DAYS` jours), `holds`, `under` (le modèle
    sous-estime l'écart) ou `over`."""
    path = path or history_path()
    by_day: dict[str, dict[str, list[float]]] = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                by_day.setdefault(row["fee_class"], {}).setdefault(row["at_utc"][:10], []).append(float(row["bps"]))
    out = []
    for fee_class in spread_check.SAMPLES:
        days = [statistics.median(v) for v in by_day.get(fee_class, {}).values()]
        model = SPREAD_MEDIAN_BPS[fee_class]
        measured = statistics.median(days) if days else None
        ratio = measured / model if measured is not None else None
        verdict = ("short" if ratio is None or len(days) < MIN_DAYS else "under" if ratio > TOLERANCE
                   else "over" if ratio < 1 / TOLERANCE else "holds")
        out.append({"fee_class": fee_class, "model_bps": model, "measured_bps": measured, "days": len(days),
                    "low": min(days, default=None), "high": max(days, default=None), "ratio": ratio, "verdict": verdict})
    return out
