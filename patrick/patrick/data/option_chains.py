"""Archive quotidienne des chaînes d'options (Yahoo) : `<racine de données>/option_chains/<symbole>/<séance>.parquet`.

Aucune source gratuite ne donne le PASSÉ des options : l'historique ne commence que le jour où l'on archive. Un fichier par titre et par séance,
écrit une fois, après la clôture (une nuit relancée ne le refait pas). La séance est celle du dernier cours du sous-jacent, heure de New York. Les fourchettes sont
celles de la clôture ; une option sans acheteur (`bid` à zéro) est gardée telle quelle, la lecture l'écarte."""
from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from patrick.core import atomic, paths
from patrick.data import exchange_holidays
from patrick.data.session_calendar import bar_is_final, last_closed_session
from patrick.data.sources import net

logger = logging.getLogger(__name__)

# Fonds indiciels et grandes valeurs dont les options sont les plus échangées. Les options sur indice (^SPX) n'ont pas de fourchette chez Yahoo.
DEFAULT_SYMBOLS = ("SPY", "QQQ", "IWM", "EEM", "GLD", "TLT", "HYG", "USO", "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA")
TARGET_DAYS = (7, 14, 21, 30, 45, 60, 90, 120, 180, 270, 365)        # une échéance par durée visée : au plus 11 demandes par titre
KEPT = {"strike": "strike", "bid": "bid", "ask": "ask", "lastPrice": "last", "impliedVolatility": "yahoo_iv", "volume": "volume",
        "openInterest": "open_interest", "lastTradeDate": "last_trade"}
_NEW_YORK = ZoneInfo("America/New_York")


def folder() -> Path:
    return paths.data_root() / "option_chains"


def file_name(symbol: str) -> str:
    return "".join(c if c.isalnum() or c in ".-" else "_" for c in symbol)


def _dir(symbol: str) -> Path:
    return folder() / file_name(symbol)


def pick_expiries(expiries: Iterable[str], day: dt.date) -> list[str]:
    """L'échéance la plus proche de chaque durée de `TARGET_DAYS` (sans doublon), au moins un jour après `day`."""
    left = {e: (dt.date.fromisoformat(e) - day).days for e in expiries}
    left = {e: d for e, d in left.items() if d >= 1}
    return sorted({min(left, key=lambda e: abs(left[e] - target)) for target in TARGET_DAYS}) if left else []


def fetch(symbol: str, now: dt.datetime) -> tuple[dt.date, pd.DataFrame] | None:
    """(séance, chaîne) d'un titre, ou None s'il n'a pas d'options. Une échéance en erreur n'emporte pas les autres : elle est notée dans
    `chain.attrs["missing_expiries"]`, que le fichier garde."""
    import yfinance as yf

    ticker = yf.Ticker(symbol)
    session, parts, missing = None, [], []
    for expiry in pick_expiries(ticker.options or (), now.astimezone(_NEW_YORK).date()):
        try:
            chain = ticker.option_chain(expiry)
        except Exception as exc:  # noqa: BLE001 -- frontière fournisseur : cette échéance manque, les autres restent
            logger.warning("options %s, échéance %s : %s", symbol, expiry, net.safe_error(exc))
            missing.append(expiry)
            continue
        spot, stamp = chain.underlying.get("regularMarketPrice"), chain.underlying.get("regularMarketTime")
        if not spot or not stamp:
            missing.append(expiry)
            continue
        session = session or dt.datetime.fromtimestamp(stamp, _NEW_YORK).date()
        parts += [side.reindex(columns=list(KEPT)).rename(columns=KEPT).assign(type=kind, expiry=expiry, spot=float(spot))
                  for kind, side in (("C", chain.calls), ("P", chain.puts))]
    if session is None or not parts:
        return None
    out = pd.concat(parts, ignore_index=True)
    out.attrs["missing_expiries"] = missing
    return session, out


def snapshot(symbols: Iterable[str] = DEFAULT_SYMBOLS, now: dt.datetime | None = None, fetch_chain: Callable = fetch) -> dict:
    """Archive la chaîne du jour de chaque titre. Rend `{saved, kept, missing, open, partial}` : symboles, et pour `partial` les échéances en
    erreur de chaque titre archivé. `kept` : la séance était déjà archivée. `open` : elle court encore, rien n'est écrit (des prix de milieu de
    séance resteraient à la place de ceux de la clôture)."""
    now = now or dt.datetime.now(dt.UTC)
    out: dict = {"saved": [], "kept": [], "missing": [], "open": [], "partial": {}}
    for symbol in symbols:
        try:
            got = fetch_chain(symbol, now)
        except Exception as exc:  # noqa: BLE001 -- frontière fournisseur : un titre en échec manque à l'archive du jour, il ne l'arrête pas
            logger.warning("options %s : %s", symbol, net.safe_error(exc))
            got = None
        if got is None:
            out["missing"].append(symbol)
            continue
        session, chain = got
        path = _dir(symbol) / f"{session.isoformat()}.parquet"
        if path.exists():
            out["kept"].append(symbol)
            continue
        if not bar_is_final("equities_us", session, now, symbol):
            out["open"].append(symbol)
            continue
        atomic.write(path, lambda tmp, c=chain: c.assign(taken_at=now).to_parquet(tmp, index=False))    # un disque plein ne laisse pas de fichier coupé sous le vrai nom
        out["saved"].append(symbol)
        if chain.attrs.get("missing_expiries"):
            out["partial"][symbol] = chain.attrs["missing_expiries"]
    return out


def sessions(symbol: str) -> list[str]:
    """Séances archivées d'un titre, la plus ancienne d'abord."""
    return sorted(p.stem for p in _dir(symbol).glob("*.parquet"))


def available() -> dict[str, list[str]]:
    root = folder()
    return {d.name: days for d in sorted(root.iterdir()) if d.is_dir() and (days := sessions(d.name))} if root.is_dir() else {}


def coverage(now: dt.datetime, last: int = 20) -> list[dict]:
    """`{session, missing}` des `last` dernières séances que l'archive devrait avoir, la plus ancienne d'abord. Rien avant le premier fichier : le passé
    d'avant l'archive n'a jamais existé ici. La dernière séance close n'y est pas encore : Yahoo rend ses prix jusqu'à l'ouverture suivante."""
    have = {symbol: set(sessions(symbol)) for symbol in DEFAULT_SYMBOLS}
    if not (known := set().union(*have.values())):
        return []
    first, day, due = dt.date.fromisoformat(min(known)), last_closed_session("SPY", "yfinance", now), []
    while day >= first and len(due) <= last:
        if day.weekday() < 5 and exchange_holidays.special_day("us", day) != "closed":
            due.append(day.isoformat())
        day -= dt.timedelta(days=1)
    return [{"session": s, "missing": [name for name, got in have.items() if s not in got]} for s in reversed(due[1:])]


def load(symbol: str, session: str) -> pd.DataFrame:
    dt.date.fromisoformat(session)                                   # une date, jamais un chemin
    return pd.read_parquet(_dir(symbol) / f"{session}.parquet")


def quoted(chain: pd.DataFrame, session: str) -> pd.DataFrame:
    """Forme attendue par `option_smile.analyse_chain` : `maturity` (années), `strike`, `type`, `price` (milieu de fourchette), en gardant les seules
    options qui ont un acheteur ET un vendeur."""
    day = pd.Timestamp(session)
    d = chain[(chain["bid"] > 0) & (chain["ask"] >= chain["bid"])]
    return pd.DataFrame({"maturity": (pd.to_datetime(d["expiry"]) - day).dt.days / 365.0, "strike": d["strike"].astype(float), "type": d["type"],
                         "price": (d["bid"] + d["ask"]) / 2}).sort_values(["maturity", "strike", "type"]).reset_index(drop=True)
