"""Comptes d'une société tels qu'on les connaissait un jour donné, filtre d'entreprises à une date, et ce que ce filtre a donné ensuite.

- Un chiffre n'est connu que le lendemain de son dépôt à la SEC. Avant une correction, c'est la première valeur publiée qui sert.
- Douze derniers mois : dernier exercice + cumul de l'exercice en cours - même cumul un an plus tôt.
- Le filtre rejoué chaque année porte sur les sociétés d'AUJOURD'HUI : celles qui ont disparu manquent (biais du survivant). L'écart entre les sociétés
  retenues et toutes les autres y est moins sensible que les niveaux, sans en être exempt."""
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
STARTS = ((3, 31), (6, 30), (9, 30), (12, 31))    # jours de départ d'un rejeu : un seul pourrait tenir au hasard du calendrier
MAIN_START = "06-30"


def _days(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


class Known:
    """Les valeurs connues un jour donné, par grandeur et rubrique : `{(début, fin): (valeur, dépôt)}`. Un même objet avance de jour en jour
    (`advance`) : reconstruire la table à chaque date prenait presque tout le temps d'un rejeu."""

    def __init__(self, facts: pd.DataFrame):
        self.table: dict[str, dict[str, dict]] = {}
        rows = facts.sort_values("filed", kind="stable")
        self._left = iter(zip(*(rows[c].tolist() for c in ("metric", "tag", "start", "end", "value", "filed")), strict=True))
        self._next = next(self._left, None)

    def advance(self, day: str) -> Known:
        """Ajoute les dépôts antérieurs à `day`, du plus ancien au plus récent : le dernier gagne. Les jours se suivent dans l'ordre."""
        while self._next is not None and self._next[5] < day:
            metric, tag, start, end, value, filed = self._next
            self.table.setdefault(metric, {}).setdefault(tag, {})[(start if isinstance(start, str) else None, end)] = (value, filed)
            self._next = next(self._left, None)
        return self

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
            flows = {p: table[p][0] for p in sorted((p for p in table if p[0] is not None), key=lambda p: (p[1], p[0]))}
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
    return _ratios(Known(facts).advance(day), day)


def snapshots(facts: pd.DataFrame, days: list[str]) -> dict[str, dict | None]:
    """`snapshot` pour plusieurs jours, en une seule lecture des dépôts."""
    known = Known(facts)
    return {day: _ratios(known.advance(day), day) for day in sorted(days)}


def _ratios(k: Known, day: str) -> dict | None:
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


def observations(facts: Mapping[str, pd.DataFrame], prices: Mapping[str, pd.Series | None], totals: Mapping[str, pd.Series | None], today: dt.date,
                 first_year: int = 2011) -> dict[str, list[dict]]:
    """Ce qu'un rejeu lit, quel que soit le filtre : pour chaque jour de départ (`STARTS`) et chaque année, `{day, rows}` où une ligne est
    `(comptes connus, variation du cours un an après, rendement dividendes compris un an après ou None)`. Tout le temps de calcul est ici."""
    days = {start: [d for y in range(first_year, today.year + 1) if (d := dt.date(y, *start)) + dt.timedelta(days=YEAR) <= today] for start in STARTS}
    every = sorted({d.isoformat() for group in days.values() for d in group})
    found: dict[str, list[tuple]] = {d: [] for d in every}
    for symbol, table in facts.items():
        series = prices.get(symbol)
        if series is None or not len(series):
            continue
        for day, row in snapshots(table, every).items():
            when = dt.date.fromisoformat(day)
            if row is not None and (move := _next_year(series, when)) is not None:
                found[day].append((row, move, _next_year(totals.get(symbol), when)))
    return {f"{month:02d}-{day:02d}": [{"day": d.isoformat(), "rows": found[d.isoformat()]} for d in days[(month, day)]] for month, day in STARTS}


def _compare(groups: list[dict], rules: list[tuple[str, str, float]], column: int) -> dict:
    """Sociétés retenues contre toutes les autres, année par année. `column` : 1 variation du cours, 2 dividendes compris."""
    years = []
    for group in groups:
        kept, rest = [], []
        for row in group["rows"]:
            if row[column] is not None:
                (kept if passes(row[0], rules) else rest).append(row[column])
        if len(kept) >= MIN_GROUP and len(rest) >= MIN_GROUP:
            years.append({"day": group["day"], "n_kept": len(kept), "n_rest": len(rest), "kept": float(np.mean(kept)), "rest": float(np.mean(rest))})
    gaps = np.array([y["kept"] - y["rest"] for y in years])
    out = {"years": years, "mean_gap": float(gaps.mean()) if len(gaps) else None, "ci95": None}
    if len(gaps) >= 5:
        from scipy.stats import t
        half = float(t.ppf(0.975, len(gaps) - 1) * gaps.std(ddof=1) / np.sqrt(len(gaps)))
        out["ci95"] = [out["mean_gap"] - half, out["mean_gap"] + half]
    return out


def replay(seen: dict[str, list[dict]], rules: list[tuple[str, str, float]]) -> dict:
    """Le filtre rejoué chaque année à partir de `observations` : le tableau du 30 juin, et l'écart moyen pour chacune des quatre dates de départ
    (`starts`). `mean_gap` et son intervalle de Student portent sur les années, seules observations à peu près indépendantes ; les quatre dates
    partagent les mêmes années, leurs résultats ne s'additionnent donc pas.

    Dividendes compris dès que la moitié des observations les ont : les sociétés sans cette série sont alors écartées des DEUX groupes, sinon on
    comparerait des rendements avec et sans dividende. `basis` : `total` ou `price` ; `n_without_dividends` : observations écartées."""
    rows = [r for groups in seen.values() for g in groups for r in g["rows"]]
    with_dividends = sum(r[2] is not None for r in rows)
    total = bool(rows) and 2 * with_dividends >= len(rows)
    by_start = {start: _compare(groups, rules, 2 if total else 1) for start, groups in seen.items()}
    return {**by_start[MAIN_START], "basis": "total" if total else "price", "n_without_dividends": len(rows) - with_dividends if total else 0,
            "starts": [{"start": start, "n": len(r["years"]), "mean_gap": r["mean_gap"], "ci95": r["ci95"]} for start, r in by_start.items()]}


def _next_year(series: pd.Series | None, day: dt.date) -> float | None:
    if series is None:
        return None
    start, end = pd.Timestamp(day), pd.Timestamp(day) + pd.Timedelta(days=YEAR)
    s = series.dropna()
    a, b = s[s.index <= start], s[s.index <= end]
    if not len(a) or (start - a.index[-1]).days > 7 or (end - b.index[-1]).days > 7:
        return None
    return float(b.iloc[-1] / a.iloc[-1] - 1)
