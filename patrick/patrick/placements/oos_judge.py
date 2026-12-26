"""Juge commun hors échantillon des méthodes d'allocation (AL8 ; DeMiguel, Garlappi et Uppal, 2009).

Question posée : une méthode bat-elle l'équipondération et HRP hors échantillon, frais et impôts compris ? Toutes les méthodes passent par le
même chemin : poids calculés sur les `window` mois PASSÉS seulement, appliqués aux `step` mois suivants, lignes qui dérivent entre deux
révisions, frais sur chaque euro échangé. `simulate` tient aussi le prix de revient de chaque ligne (prix moyen pondéré) : les plus-values
nettes de l'année sont taxées en décembre, les moins-values se reportent dix ans, la vente finale est taxée.

L'écart de Sharpe entre deux méthodes est mesuré sur les MÊMES mois ; son intervalle vient d'un bootstrap circulaire par blocs tirés ensemble
pour les deux séries. Plusieurs méthodes jugées ensemble : les probabilités sont corrigées par Holm. Rien n'est lu dans l'application.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from patrick.placements.envelopes import ENVELOPES
from patrick.placements.optimize import cagr, clean_weights, mdd_series
from patrick.placements.stats import FREQ
from patrick.tracking.hrp import hrp_weights

LOSS_YEARS = 10                                                          # report des moins-values (service-public F21618, relu le 26/12/2026)
CTO_TAX = (ENVELOPES["cto"]["ps_exit"] + ENVELOPES["cto"]["ir_after"]) / 100
PEA_TAX = (ENVELOPES["pea"]["ps_exit"] + ENVELOPES["pea"]["ir_after"]) / 100
COST = 0.002                                                             # 0,20 % de chaque euro échangé (courtage et écart de cotation), fixé d'avance
WINDOW, STEP, BLOCK, DRAWS = 120, 12, 12, 2000

# (apprentissage, colonne monétaire, poids détenus juste avant la révision ou None) -> poids
WeightFn = Callable[[pd.DataFrame, str, "pd.Series | None"], pd.Series]


@dataclass(frozen=True)
class Path:
    """Chemin net d'un portefeuille : `net` rendements mensuels après frais (et impôts payés en route si `tax` > 0)."""

    net: pd.Series
    turnover: float              # part du portefeuille échangée par an (achats plus ventes, divisés par deux), mise en place exclue
    costs: float                 # frais cumulés, en part du capital de départ
    taxes: float                 # impôts cumulés, vente finale comprise, en part du capital de départ
    final: float                 # valeur finale après vente et impôts pour 1 placé
    weights: pd.DataFrame        # poids visés à chaque révision
    trades: int                  # nombre de révisions qui ont donné lieu à un échange


def _rebalance(h: np.ndarray, basis: np.ndarray, target: np.ndarray, rate: np.ndarray) -> tuple[np.ndarray, np.ndarray, float, float, float]:
    """Amène les lignes aux poids visés, frais pris sur le portefeuille : `(lignes, prix de revient, plus-value réalisée, frais, échangé)`."""
    total = h.sum()
    cost = 0.0
    for _ in range(50):                                                  # la valeur après frais dépend des échanges, qui dépendent d'elle
        new = float(np.abs(target * (total - cost) - h) @ rate)
        if abs(new - cost) < 1e-15 * max(total, 1.0):
            break
        cost = new
    goal = target * (total - cost)
    sold = np.maximum(h - goal, 0.0)
    share = np.divide(sold, h, out=np.zeros_like(h), where=h > 0)
    gain = float((sold - share * basis).sum())
    basis = basis * (1 - share) + np.maximum(goal - h, 0.0)
    return goal, basis, gain, cost, float(np.abs(goal - h).sum())


def _tax(gain: float, losses: list[list[float]], year: int, rate: float) -> float:
    """Impôt de l'année sur les plus-values nettes ; `losses` (année, montant restant) est mis à jour, les plus anciennes d'abord."""
    losses[:] = [x for x in losses if year - x[0] <= LOSS_YEARS and x[1] > 0]
    if gain <= 0:
        if gain < 0:
            losses.append([year, -gain])
        return 0.0
    for x in losses:
        used = min(gain, x[1])
        x[1] -= used
        gain -= used
    return gain * rate


def simulate(R: pd.DataFrame, targets: Mapping[int, pd.Series] | Callable[[int, pd.Series], pd.Series | None], cash: str, start: int = 0,
             cost: float = COST, tax: float = 0.0, exit_tax: float | None = None) -> Path:
    """Déroule `R` à partir de la ligne `start`. `targets` : poids visés au DÉBUT du mois de rang donné, ou une fonction (rang, poids détenus)
    qui rend les nouveaux poids ou `None` pour ne rien faire. Le monétaire s'échange sans frais ; ses intérêts sont taxés chaque année.

    `tax` : taux annuel sur les plus-values réalisées (compte-titres) ; `exit_tax` : taux sur le gain à la sortie (défaut : `tax`)."""
    cols, X, days = list(R.columns), R.to_numpy(dtype=float), R.index.to_series()
    month, year = days.dt.month.to_numpy(), days.dt.year.to_numpy()
    get = targets if callable(targets) else (lambda t, _held: targets.get(t))
    is_cash = np.array([c == cash for c in cols])
    rate = np.where(is_cash, 0.0, cost)
    h, basis = np.where(is_cash, 1.0, 0.0), np.where(is_cash, 1.0, 0.0)
    losses: list[list[float]] = []
    year_gain = costs = taxes = traded = 0.0
    values, seen, trades = [1.0], {}, 0
    for t in range(start, len(R)):
        held = pd.Series(h / h.sum(), index=cols)
        want = get(t, held)
        if want is not None:
            w = want.reindex(cols).fillna(0.0).to_numpy(dtype=float)
            if (w < -1e-9).any() or abs(w.sum() - 1) > 1e-6:
                raise ValueError("Les poids visés doivent être positifs et sommer à 1.")
            before = h.sum()
            h, basis, gain, paid, moved = _rebalance(h, basis, np.maximum(w, 0.0) / np.maximum(w, 0.0).sum(), rate)
            year_gain += gain
            costs += paid
            if seen and moved > 1e-12:
                traded += moved / 2 / before
                trades += 1
            seen[R.index[t]] = want
        h = h * (1 + X[t])
        last = t == len(R) - 1
        if tax > 0 and (month[t] == 12 or last):
            year_gain += float((h - basis)[is_cash].sum())
            basis = np.where(is_cash, h, basis)
            due = min(_tax(year_gain, losses, int(year[t]), tax), 0.99 * h.sum())
            if due > 0:                                                  # payé en vendant une part égale de chaque ligne
                keep = 1 - due / h.sum()
                year_carry = float((h - basis).sum()) * (1 - keep)
                h, basis = h * keep, basis * keep
                taxes += due
                year_gain = year_carry
            else:
                year_gain = 0.0
        values.append(float(h.sum()))
    leave = tax if exit_tax is None else exit_tax
    gain = h.sum() - (basis.sum() if tax > 0 else 1.0) + (year_gain if tax > 0 else 0.0)
    due = _tax(float(gain), losses, int(year[-1]), leave) if gain > 0 else 0.0
    v = np.array(values)
    years = (len(R) - start) / FREQ
    return Path(pd.Series(v[1:] / v[:-1] - 1, index=R.index[start:]), traded / years, costs, taxes + due, float(v[-1] - due),
                pd.DataFrame(seen).T, trades)


def schedule(R: pd.DataFrame, fn: WeightFn, cash: str, window: int = WINDOW, step: int = STEP) -> dict[int, pd.Series]:
    """Poids d'une méthode à chaque révision, calculés sur les `window` mois qui précèdent. La méthode reçoit les poids détenus (dérive comprise)."""
    out: dict[int, pd.Series] = {}
    held: pd.Series | None = None
    for t in range(window, len(R), step):
        w = clean_weights(fn(R.iloc[t - window:t], cash, held).reindex(R.columns).fillna(0.0).clip(lower=0.0))
        out[t] = w
        grown = w * (1 + R.iloc[t:t + step]).prod()
        held = grown / grown.sum()
    return out


def sharpe(excess: np.ndarray, axis: int = -1) -> np.ndarray:
    sd = excess.std(axis=axis, ddof=1)
    return excess.mean(axis=axis) / np.maximum(sd, 1e-12) * np.sqrt(FREQ)


def block_draws(n: int, block: int = BLOCK, draws: int = DRAWS, seed: int = 0) -> np.ndarray:
    """Indices `(draws, n)` d'un bootstrap circulaire par blocs."""
    starts = np.random.default_rng(seed).integers(0, n, (draws, -(-n // block)))
    return ((starts[:, :, None] + np.arange(block)) % n).reshape(draws, -1)[:, :n]


def paired_gap(a: np.ndarray, b: np.ndarray, stat: Callable[..., np.ndarray] = sharpe, block: int = BLOCK, draws: int = DRAWS, seed: int = 0,
               level: float = 0.95) -> dict:
    """Écart `stat(a) - stat(b)` sur les mêmes mois, intervalle par blocs et probabilité bilatérale (écart recentré sur zéro)."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    gap = float(stat(a) - stat(b))
    idx = block_draws(len(a), block, draws, seed)
    boot = stat(a[idx]) - stat(b[idx])
    lo, hi = np.quantile(boot, [(1 - level) / 2, (1 + level) / 2])
    p = float((1 + (np.abs(boot - gap) >= abs(gap)).sum()) / (draws + 1))
    return {"gap": gap, "low": float(lo), "high": float(hi), "p": p if abs(gap) > 1e-12 else 1.0}


def holm(p: Mapping[str, float]) -> dict[str, float]:
    """Probabilités corrigées du nombre de comparaisons (Holm, 1979)."""
    out, worst = {}, 0.0
    for i, k in enumerate(sorted(p, key=lambda k: p[k])):
        worst = max(worst, min(1.0, (len(p) - i) * p[k]))
        out[k] = worst
    return out


def equal_weight(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    risky = [c for c in train.columns if c != cash]
    return pd.Series(1 / len(risky), index=risky)


def hrp(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    return hrp_weights(train.drop(columns=cash).cov())


REFERENCES: dict[str, WeightFn] = {"equal": equal_weight, "hrp": hrp}


def summary(R: pd.DataFrame, cash: str, targets, start: int, cost: float = COST) -> tuple[dict, pd.Series]:
    """Mesures d'un chemin : Sharpe et repli nets de frais, rendement net d'impôts en compte-titres et en PEA de plus de cinq ans."""
    gross = simulate(R, targets, cash, start, cost)
    cto = simulate(R, targets, cash, start, cost, CTO_TAX)
    years = len(gross.net) / FREQ
    excess = gross.net - R[cash].iloc[start:]
    pea = 1 + (gross.final - 1) * (1 - PEA_TAX) if gross.final > 1 else gross.final
    return {"sharpe": float(sharpe(excess.to_numpy())), "max_dd": mdd_series(gross.net), "cagr": cagr(gross.net),
            "vol": float(gross.net.std() * np.sqrt(FREQ)), "turnover": gross.turnover, "costs": gross.costs, "trades": gross.trades,
            "cagr_cto": cto.final ** (1 / years) - 1, "cagr_pea": pea ** (1 / years) - 1, "months": len(gross.net)}, excess


def judge(R: pd.DataFrame, cash: str, methods: Mapping[str, WeightFn], window: int = WINDOW, step: int = STEP, cost: float = COST,
          seed: int = 0, extra: Mapping[str, object] | None = None) -> dict:
    """Tableau d'un univers. `extra` : méthodes déjà déroulées (poids visés par rang ou fonction), jugées sur les mêmes mois."""
    plans = {k: schedule(R, fn, cash, window, step) for k, fn in {**REFERENCES, **methods}.items()}
    rows, series = {}, {}
    for k, plan in {**plans, **(extra or {})}.items():
        rows[k], series[k] = summary(R, cash, plan, window, cost)
    gaps = {ref: {k: paired_gap(series[k].to_numpy(), series[ref].to_numpy(), seed=seed) for k in rows if k not in REFERENCES} for ref in REFERENCES}
    for by in gaps.values():
        fixed = holm({k: g["p"] for k, g in by.items()})
        for k, g in by.items():
            g["p_holm"] = fixed[k]
    return {"rows": rows, "gaps": gaps, "excess": pd.DataFrame(series), "weights": plans}


def table(result: dict) -> str:
    """Le résultat de `judge` en tableau Markdown."""
    head = ("| Méthode | Sharpe net | Repli max. | Rotation/an | Rdt net | Rdt CTO | Rdt PEA | Écart à 1/N [95 %] | p Holm | Écart à HRP [95 %] | p Holm |\n"
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    out = [head]
    for k, r in result["rows"].items():
        cells = []
        for ref in REFERENCES:
            g = result["gaps"][ref].get(k)
            cells += [f"{g['gap']:+.2f} [{g['low']:+.2f} ; {g['high']:+.2f}]", f"{g['p_holm']:.2f}"] if g else ["", ""]
        out.append(f"| {k} | {r['sharpe']:.2f} | {r['max_dd']:.0%} | {r['turnover']:.0%} | {r['cagr']:.1%} | {r['cagr_cto']:.1%} | {r['cagr_pea']:.1%} | "
                   + " | ".join(cells) + " |")
    return "\n".join(out)
