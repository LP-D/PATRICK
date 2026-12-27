"""Comptes d'une société tels qu'on les connaissait un jour donné, filtre d'entreprises à une date, et ce que ce filtre a donné ensuite.

- Un chiffre n'est connu que le lendemain de son dépôt à la SEC. Avant une correction, c'est la première valeur publiée qui sert.
- Douze derniers mois : dernier exercice + cumul de l'exercice en cours - même cumul un an plus tôt.
- Le filtre rejoué chaque année porte sur les sociétés d'AUJOURD'HUI : celles qui ont disparu manquent (biais du survivant). L'écart entre les sociétés
  retenues et toutes les autres y est moins sensible que les niveaux, sans en être exempt. Cours sans dividendes."""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

import numpy as np
import pandas as pd

from patrick.data.sources.sec_source import TAGS

YEAR, SLACK = 365, 20
STALE_DAYS = 550                                  # comptes plus vieux : la société ne publie plus (ou plus sous ce numéro)
RATIOS = ("growth", "operating_margin", "net_margin", "cash_margin", "roe", "accruals", "liabilities_share")
MIN_GROUP = 5


def _days(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


class Known:
    """Les valeurs connues un jour `day`, par grandeur et rubrique : `{(début, fin): (valeur, dépôt)}`."""

    def __init__(self, facts: pd.DataFrame, day: str):
        self.table: dict[str, dict[str, dict]] = {}
        seen = facts[facts["filed"] < day]
        for metric, tag, start, end, value, filed in zip(seen["metric"], seen["tag"], seen["start"], seen["end"], seen["value"], seen["filed"], strict=True):
            self.table.setdefault(metric, {}).setdefault(tag, {})[(start if isinstance(start, str) else None, end)] = (value, filed)      # triées par dépôt : la dernière gagne

    def _by_tag(self, metric: str) -> list[dict]:
        return [self.table[metric][t] for t in TAGS[metric] if t in self.table.get(metric, {})]

    def level(self, metric: str, near: str | None = None) -> tuple[float, str] | None:
        """(valeur, fin de période) la plus récente d'un poste de bilan, ou celle qui tombe près de `near`."""
        best = None
        for table in self._by_tag(metric):
            for (start, end), (value, _) in table.items():
                if start is None and (near is None or abs(_days(end, near)) <= SLACK) and (best is None or end > best[1]):
                    best = (value, end)
        return best

    def trailing(self, metric: str, near: str | None = None) -> tuple[float, str] | None:
        """(douze derniers mois, fin de période), au plus récent ou près de `near`."""
        best = None
        for table in self._by_tag(metric):
            flows = {p: v for p, (v, _) in table.items() if p[0] is not None}
            ends = sorted({end for _, end in flows if near is None or abs(_days(end, near)) <= SLACK}, reverse=True)
            for end in ends:
                if best is not None and end <= best[1]:
                    break
                total = _twelve_months(flows, end)
                if total is not None:
                    best = (total, end)
                    break
        return best


def _twelve_months(flows: Mapping[tuple[str, str], float], end: str) -> float | None:
    here = sorted(((_days(s, e), s) for s, e in flows if e == end), reverse=True)
    full = next((flows[(s, end)] for n, s in here if abs(n - YEAR) <= SLACK), None)
    if full is not None:
        return full
    for n, start in here:                                                   # le cumul le plus long de l'exercice en cours
        if n > YEAR:
            continue
        exercise = next((v for (s, e), v in flows.items() if abs(_days(s, e) - YEAR) <= SLACK and 0 <= _days(e, start) <= 5), None)
        earlier = next((v for (s, e), v in flows.items() if abs(_days(s, start) - YEAR) <= SLACK and abs(_days(e, end) - YEAR) <= SLACK), None)
        if exercise is not None and earlier is not None:
            return exercise + flows[(start, end)] - earlier
    return None


def snapshot(facts: pd.DataFrame, day: str) -> dict | None:
    """Ratios connus le jour `day` ; None si rien de récent n'était publié. Un ratio impossible (dénominateur nul ou négatif) vaut None."""
    k = Known(facts, day)
    income, assets = k.trailing("net_income"), k.level("assets")
    if income is None or assets is None or _days(income[1], day) > STALE_DAYS:
        return None
    end = income[1]
    before = (dt.date.fromisoformat(end) - dt.timedelta(days=YEAR)).isoformat()

    def flow(metric: str, near: str = end) -> float | None:
        found = k.trailing(metric, near)
        return None if found is None else found[0]

    def ratio(a: float | None, b: float | None) -> float | None:
        return a / b if a is not None and b is not None and b > 0 else None

    revenue, cash, capex = flow("revenue"), flow("operating_cash"), flow("capex")
    equity = k.level("equity", end)
    total = k.level("assets", end) or assets
    last_year = ratio(revenue, flow("revenue", before))
    return {"end": end, "revenue": revenue, "net_income": income[0], "growth": None if last_year is None else last_year - 1,
            "operating_margin": ratio(flow("operating_income"), revenue), "net_margin": ratio(income[0], revenue),
            "cash_margin": ratio(None if cash is None or capex is None else cash - capex, revenue), "roe": ratio(income[0], equity and equity[0]),
            "accruals": ratio(None if cash is None else income[0] - cash, total[0]), "liabilities_share": None if equity is None else ratio(total[0] - equity[0], total[0])}


def corrections(facts: pd.DataFrame, metric: str = "net_income", threshold: float = 0.01) -> list[dict]:
    """Exercices dont la valeur a changé de plus de `threshold` après sa première publication : `{end, first, filed, last, changed}`."""
    d = facts[(facts["metric"] == metric) & facts["start"].notna()]
    out = {}
    for (_, start, end), g in d.groupby(["tag", "start", "end"]):
        if abs(_days(start, end) - YEAR) <= SLACK and len(g) > 1:
            first, last = g.iloc[0], g.iloc[-1]
            if abs(last["value"] - first["value"]) > threshold * abs(first["value"]):
                out[end] = {"end": end, "first": first["value"], "filed": first["filed"], "last": last["value"], "changed": last["filed"]}
    return [out[e] for e in sorted(out, reverse=True)]


def passes(row: Mapping, rules: list[tuple[str, str, float]]) -> bool:
    """Toutes les règles `(ratio, "min" | "max", seuil)`. Un ratio inconnu ne passe pas."""
    return all(row.get(name) is not None and (row[name] >= bound if side == "min" else row[name] <= bound) for name, side, bound in rules)


def replay(facts: Mapping[str, pd.DataFrame], prices: Mapping[str, pd.Series], rules: list[tuple[str, str, float]], today: dt.date, first_year: int = 2011) -> dict:
    """Le filtre appliqué au 30 juin de chaque année et la variation du cours un an après : sociétés retenues contre toutes les autres.
    `mean_gap` et son intervalle de Student portent sur les années, seules observations à peu près indépendantes."""
    years = []
    for year in range(first_year, today.year + 1):
        day = dt.date(year, 6, 30)
        if day + dt.timedelta(days=YEAR) > today:
            break
        kept, rest = [], []
        for symbol, table in facts.items():
            row, move = snapshot(table, day.isoformat()), _next_year(prices.get(symbol), day)
            if row is not None and move is not None:
                (kept if passes(row, rules) else rest).append(move)
        if len(kept) >= MIN_GROUP and len(rest) >= MIN_GROUP:
            years.append({"day": day.isoformat(), "n_kept": len(kept), "n_rest": len(rest), "kept": float(np.mean(kept)), "rest": float(np.mean(rest))})
    gaps = np.array([y["kept"] - y["rest"] for y in years])
    out = {"years": years, "mean_gap": float(gaps.mean()) if len(gaps) else None, "ci95": None}
    if len(gaps) >= 5:
        from scipy.stats import t
        half = float(t.ppf(0.975, len(gaps) - 1) * gaps.std(ddof=1) / np.sqrt(len(gaps)))
        out["ci95"] = [out["mean_gap"] - half, out["mean_gap"] + half]
    return out


def _next_year(series: pd.Series | None, day: dt.date) -> float | None:
    if series is None:
        return None
    start, end = pd.Timestamp(day), pd.Timestamp(day) + pd.Timedelta(days=YEAR)
    s = series.dropna()
    a, b = s[s.index <= start], s[s.index <= end]
    if not len(a) or (start - a.index[-1]).days > 7 or (end - b.index[-1]).days > 7:
        return None
    return float(b.iloc[-1] / a.iloc[-1] - 1)
