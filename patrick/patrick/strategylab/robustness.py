"""Est-ce que la stratégie tient, ou est-ce un beau hasard ? Dix épreuves, calculées sur les rendements quotidiens du backtest
(8 et 10 relancent le backtest : voir `service`).

1. Hors échantillon : les indicateurs avant et après une date de coupure choisie AVANT de regarder les résultats.
2. Hasard : la même exposition, instrument par instrument, décalée dans le temps (permutation circulaire des poids détenus) ; si des
   centaines de calendriers d'exposition au hasard font aussi bien, le choix des dates n'apporte rien. Valeur p = part des calendriers au
   hasard au moins aussi bons (Sharpe brut de frais, pour comparer à armes égales).
3. Frais : la courbe recalculée avec les frais multipliés par 0, ½, 1, 2, 3, 5, 10 ; le multiplicateur où le Sharpe tombe à zéro mesure la
   marge de sécurité (frais réels souvent plus élevés que prévu).
4. Rééchantillonnage : bootstrap par blocs stationnaires des rendements quotidiens (blocs de 20 séances en moyenne) : intervalle à 90 % du
   rendement annualisé, du Sharpe et du pire drawdown sur une période de même longueur.
5. Sharpe probabiliste et Sharpe déflaté (Bailey et López de Prado, 2014) : probabilité que le vrai Sharpe dépasse zéro, puis la même chose
   en tenant compte du nombre de variantes essayées (une grille de 100 réglages en trouve toujours une qui brille).
6. Walk-forward de la grille : chaque année, le réglage au meilleur Sharpe sur les années PRÉCÉDENTES seulement est appliqué l'année
   suivante. C'est la performance qu'aurait obtenue quelqu'un qui optimise honnêtement, sans connaître l'avenir.
7. Écart de Sharpe avec la référence (Ledoit et Wolf, 2008) : bootstrap par blocs studentisé, valeur p et intervalle à 95 %.
8. Exécution retardée d'une et deux séances de plus, frais compris.
9. Risque de grosse perte : probabilité de baisser de 20, 30 ou 50 % depuis un sommet au cours d'une année (bootstrap par blocs).
10. Plateau : part des réglages voisins du réglage choisi qui gardent un Sharpe positif. C'est un DIAGNOSTIC : ces essais ne servent pas à
    choisir et n'entrent donc pas dans le Sharpe déflaté (très proches les uns des autres, ils en abaisseraient même le seuil). Pour choisir un
    réglage, la grille de l'épreuve 5 compte tous ses essais.
"""
from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd

from patrick.core import compiled
from patrick.core.perf import TRADING_DAYS as TD
from patrick.strategylab import limits, metrics

COST_MULTIPLIERS = (0.0, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0)


def _sharpe(r: np.ndarray, rf_daily: float = 0.0) -> float:
    sd = r.std(ddof=1) if len(r) > 1 else 0.0
    return float((r.mean() - rf_daily) / sd * math.sqrt(TD)) if sd > 0 else float("nan")


def split(ret: pd.Series, oos_start: pd.Timestamp | None, cash_rate: float) -> dict | None:
    if oos_start is None:
        return None
    oos_start = pd.Timestamp(oos_start)
    ins, oos = ret[ret.index < oos_start], ret[ret.index >= oos_start]
    if len(ins) < 60 or len(oos) < 60:
        return {"error": "Au moins 60 séances de chaque côté de la date de coupure sont nécessaires."}
    out = {}
    for name, part in (("in_sample", ins), ("out_of_sample", oos)):
        eq = (1 + part).cumprod()
        eq = pd.concat([pd.Series([1.0], index=[part.index[0] - pd.Timedelta(days=1)]), eq])
        out[name] = metrics.core(part, eq, cash_rate)
    si, so = out["in_sample"]["sharpe"], out["out_of_sample"]["sharpe"]
    out["ratio"] = float(so / si) if si and si > 0 and not math.isnan(so) else None
    out["oos_start"] = oos_start.date().isoformat()
    return out


def random_timing(weights: pd.DataFrame, returns: pd.DataFrame, n: int = 300, seed: int = 7, min_shift: int = 21) -> dict:
    W = weights.to_numpy(dtype=float)
    R = returns.reindex(weights.index).fillna(0.0).to_numpy(dtype=float)
    T, K = W.shape
    if T < 3 * min_shift or not np.abs(W).sum():
        return {"available": False}
    lagged = np.vstack([np.zeros((1, K)), W[:-1]])
    actual = _sharpe((lagged * R).sum(axis=1))
    rng = np.random.default_rng(seed)
    sims = np.empty(n)
    for i in range(n):
        limits.checkpoint()
        shifted = np.empty_like(W)
        for k in range(K):
            shifted[:, k] = np.roll(W[:, k], int(rng.integers(min_shift, T - min_shift)))
        lag_s = np.vstack([np.zeros((1, K)), shifted[:-1]])
        sims[i] = _sharpe((lag_s * R).sum(axis=1))
    sims = sims[np.isfinite(sims)]
    if not len(sims) or not math.isfinite(actual):
        return {"available": False}
    counts, edges = np.histogram(sims, bins=24)
    return {"available": True, "actual": actual, "p_value": float((1 + (sims >= actual).sum()) / (len(sims) + 1)),
            "percentiles": {str(q): float(np.percentile(sims, q)) for q in (5, 25, 50, 75, 95)},
            "hist": {"counts": counts.tolist(), "edges": edges.tolist()}, "n": len(sims)}


def _cagr_of(ret: pd.Series) -> float:
    return metrics.cagr(pd.concat([pd.Series([1.0], index=[ret.index[0] - pd.Timedelta(days=1)]), (1 + ret).cumprod()]))


def cost_sensitivity(ret_gross: pd.Series, cost_frac: pd.Series, cash_rate: float, bench_cagr: float | None = None,
                     since: pd.Timestamp | None = None, until: pd.Timestamp | None = None) -> dict:
    """Rendements recalculés avec des frais multipliés : `net_k = brut - k x frais` (les ordres restent les mêmes, approximation au premier ordre).
    `since`, `until` : premier et dernier cours d'une référence plus courte que l'étude ; le seuil face à elle se lit alors entre ces dates."""
    common = (ret_gross.index > (since or pd.Timestamp.min)) & (ret_gross.index <= (until or pd.Timestamp.max))
    rows, against = [], []
    for k in COST_MULTIPLIERS:
        r = ret_gross - k * cost_frac
        rows.append({"mult": k, "cagr": _cagr_of(r), "sharpe": _sharpe(r.to_numpy(), cash_rate / TD)})
        against.append(_cagr_of(r[common]))
    breakeven = None
    for a, b in itertools.pairwise(rows):
        if a["sharpe"] > 0 >= b["sharpe"]:
            breakeven = a["mult"] + (b["mult"] - a["mult"]) * a["sharpe"] / (a["sharpe"] - b["sharpe"])
            break
    if breakeven is None and rows[0]["sharpe"] <= 0:
        breakeven = 0.0
    beat = None
    if bench_cagr is not None:
        for (ka, a), (kb, b) in itertools.pairwise(zip(COST_MULTIPLIERS, against, strict=True)):
            if a > bench_cagr >= b:
                beat = ka + (kb - ka) * (a - bench_cagr) / (a - b)
                break
        if beat is None and against[0] <= bench_cagr:
            beat = 0.0
    return {"rows": rows, "breakeven_sharpe": breakeven, "breakeven_benchmark": beat, "annual_cost": float(cost_frac.sum() / max(len(cost_frac) / TD, 1e-9))}


def stationary_bootstrap(r: np.ndarray, n: int, mean_block: int, seed: int, length: int | None = None) -> np.ndarray:
    """`n` séries rééchantillonnées (indices), de même longueur ou de `length` séances, blocs de longueur géométrique (Politis et Romano)."""
    T = len(r)
    L = T if length is None else int(length)
    rng = np.random.default_rng(seed)
    p = 1.0 / mean_block
    starts = rng.integers(0, T, size=(n, L))
    new_block = rng.random((n, L)) < p
    new_block[:, 0] = True
    return _follow_blocks(starts, new_block, T)


@compiled.loop
def _follow_blocks(starts: np.ndarray, new_block: np.ndarray, T: int) -> np.ndarray:
    """Dates tirées : début de bloc là où `new_block` est vrai (toujours à la première colonne), sinon le lendemain de la précédente."""
    idx = np.empty(starts.shape, dtype=np.int64)
    for i in range(idx.shape[0]):
        day = 0
        for t in range(idx.shape[1]):
            day = starts[i, t] if new_block[i, t] else (day + 1) % T
            idx[i, t] = day
    return idx


def bootstrap(ret: pd.Series, n: int = 1000, mean_block: int = 20, seed: int = 3, cash_rate: float = 0.0) -> dict:
    r = ret.to_numpy(dtype=float)
    if len(r) < 60:
        return {"available": False}
    idx = stationary_bootstrap(r, n, mean_block, seed)
    paths = r[idx]
    growth = np.cumprod(1 + paths, axis=1)
    years = len(r) / TD
    cagr = growth[:, -1] ** (1 / years) - 1
    sd = paths.std(axis=1, ddof=1)
    sharpe = np.where(sd > 0, (paths.mean(axis=1) - cash_rate / TD) / sd * math.sqrt(TD), np.nan)
    peak = np.maximum.accumulate(growth, axis=1)
    mdd = (growth / peak - 1).min(axis=1)
    q = lambda x: {"p05": float(np.nanpercentile(x, 5)), "p50": float(np.nanpercentile(x, 50)), "p95": float(np.nanpercentile(x, 95))}
    return {"available": True, "n": n, "cagr": q(cagr), "sharpe": q(sharpe), "max_dd": q(mdd), "prob_loss": float((cagr < 0).mean())}


RUIN_LOSSES = (0.20, 0.30, 0.50)


def ruin(ret: pd.Series, n: int = 2000, mean_block: int = 20, seed: int = 5, horizon: int = TD) -> dict:
    """QT10 : probabilité de perdre au moins 20, 30 ou 50 % depuis un sommet au cours d'une année. `n` années de `horizon` séances tirées par blocs
    dans tout l'historique ; le capital de départ est un sommet possible. Le tirage ne peut pas inventer une séance pire que celles déjà vues."""
    r = ret.to_numpy(dtype=float)
    if len(r) < horizon:
        return {"available": False}
    growth = np.cumprod(1 + r[stationary_bootstrap(r, n, mean_block, seed, length=horizon)], axis=1)
    growth = np.hstack([np.ones((n, 1)), growth])
    worst = (growth / np.maximum.accumulate(growth, axis=1) - 1).min(axis=1)
    return {"available": True, "n": n, "days": horizon, "rows": [{"loss": x, "p": float((worst <= -x + 1e-12).mean())} for x in RUIN_LOSSES]}


GAP_BLOCK = 10
MIN_GAP_DAYS = 250
MIN_GAP_TRACKING = 0.001          # écart de suivi annuel sous lequel les deux séries sont la même


def _long_run_variance(u: np.ndarray) -> float:
    """Variance de long terme d'une série centrée : préblanchiment AR(1), noyau de Parzen, fenêtre automatique d'Andrews (1991)."""
    def ar1(x):
        den = float(x[:-1] @ x[:-1])
        return float(np.clip(x[1:] @ x[:-1] / den, -0.97, 0.97)) if den > 0 else 0.0

    phi = ar1(u)
    e = u[1:] - phi * u[:-1]
    T = len(e)
    rho = ar1(e)
    width = 2.6614 * (4 * rho ** 2 / (1 - rho) ** 4 * T) ** 0.2
    out = float(e @ e) / T
    for j in range(1, min(math.ceil(width), T - 1)):
        x = j / width
        if x >= 1:
            break
        w = 1 - 6 * x ** 2 + 6 * x ** 3 if x <= 0.5 else 2 * (1 - x) ** 3
        out += 2 * w * float(e[j:] @ e[:-j]) / T
    return out / (1 - phi) ** 2


def _gap_and_gradient(m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Écart de Sharpe et son gradient d'après les moments `m` = (E a, E b, E a², E b²) sur le dernier axe."""
    ma, mb, qa, qb = (m[..., i] for i in range(4))
    va, vb = np.maximum(qa - ma ** 2, 1e-300), np.maximum(qb - mb ** 2, 1e-300)
    grad = np.stack([qa / va ** 1.5, -qb / vb ** 1.5, -0.5 * ma / va ** 1.5, 0.5 * mb / vb ** 1.5], axis=-1)
    return ma / np.sqrt(va) - mb / np.sqrt(vb), grad


def sharpe_gap(ret: pd.Series, bench: pd.Series | None, cash_rate: float = 0.0, n: int = 4999, block: int = GAP_BLOCK, seed: int = 11) -> dict:
    """QT8 : l'écart de Sharpe entre la stratégie et sa référence se distingue-t-il du hasard ? Ledoit et Wolf (2008), « Robust performance
    hypothesis testing with the Sharpe ratio » : écart divisé par son erreur type (robuste aux queues épaisses et à l'autocorrélation), comparé à
    `n` rééchantillonnages par blocs circulaires de `block` séances, les MÊMES dates pour les deux séries, chacun divisé par sa propre erreur type.

    Taille mesurée le 23/12/2026 à Sharpe vrais égaux, seuil de 5 %, 4 000 couples de séries par cas (erreur de tirage 0,34 point), chocs de
    Student corrélés à 0,5, volatilités du simple au double, Sharpe annuel 0,5 (1,0 pour le dernier cas) :
    autocorrélation 0 : 4,65 % ; 0,2 : 4,78 % ; 0,4 : 5,33 % (1 250 séances) ; 0,2 sur 2 500 séances : 5,20 %.
    Mesure faite avec 499 tirages par test (4 999 dans une étude), sans regroupement de la volatilité, même autocorrélation des deux côtés.
    La longueur de bloc (10) a été choisie sur d'autres graines. Simulation : `_pairs` et `_rejections` de `test_strategylab_robustness_plus`.
    """
    if bench is None:
        return {"available": False, "reason": "no_benchmark"}
    both = pd.concat([ret, bench], axis=1).dropna()
    if len(both) < MIN_GAP_DAYS:
        return {"available": False, "reason": "short"}
    x = both.to_numpy(dtype=float) - cash_rate / TD
    if (x.std(axis=0) < 1e-9).any():
        return {"available": False, "reason": "flat"}
    if (x[:, 0] - x[:, 1]).std() * math.sqrt(TD) < MIN_GAP_TRACKING:
        return {"available": False, "reason": "identical"}
    x = x / x.std(axis=0)                                       # le Sharpe ne dépend pas de l'échelle ; les moments restent bien conditionnés
    y = np.hstack([x, x ** 2])
    T = len(y)
    gap, grad = _gap_and_gradient(y.mean(axis=0))
    gap = float(gap)
    se = math.sqrt(_long_run_variance((y - y.mean(axis=0)) @ grad) / T)
    # somme des moments sur chaque bloc circulaire possible : un tirage ne fait plus que choisir des débuts de blocs
    cum = np.vstack([np.zeros((1, 4)), np.cumsum(np.vstack([y, y[:block - 1]]), axis=0)])
    sums = cum[block:] - cum[:-block]
    n_blocks = T // block
    rng = np.random.default_rng(seed)
    stats = []
    for lo in range(0, n, 500):
        limits.checkpoint()
        drawn = sums[rng.integers(0, T, size=(min(500, n - lo), n_blocks))]
        mean = drawn.sum(axis=1) / (n_blocks * block)
        g, gr = _gap_and_gradient(mean)
        zeta = np.einsum("nbk,nk->nb", drawn - block * mean[:, None, :], gr) / math.sqrt(block)
        se_star = np.sqrt((zeta ** 2).mean(axis=1) / (n_blocks * block))
        stats.append(np.abs(g - gap) / np.where(se_star > 0, se_star, np.nan))
    d = np.concatenate(stats)
    d = d[np.isfinite(d)]
    if not se > 0 or len(d) < n // 2:
        return {"available": False, "reason": "flat"}
    half = float(np.quantile(d, 0.95)) * se
    k = math.sqrt(TD)
    return {"available": True, "gap": gap * k, "se": se * k, "p_value": float((1 + (d >= abs(gap) / se).sum()) / (len(d) + 1)),
            "low": (gap - half) * k, "high": (gap + half) * k, "n": len(d), "block": block, "days": T, "start": both.index[0].date().isoformat()}


def psr(r: np.ndarray, sr0_daily: float = 0.0) -> float | None:
    """Sharpe probabiliste : P(vrai Sharpe > sr0) compte tenu de la longueur, de l'asymétrie et des queues épaisses. Même calcul que
    `validation.dsr` (un seul module pour le Sharpe déflaté du dépôt)."""
    from patrick.validation.dsr import probabilistic_sharpe_ratio

    return probabilistic_sharpe_ratio(r, benchmark_sr=sr0_daily)


def deflated(r: np.ndarray, trial_sharpes_daily: np.ndarray) -> dict | None:
    """Sharpe déflaté : le seuil SR0 est le Sharpe maximal attendu parmi N essais sans aucun talent, d'après la dispersion des Sharpe essayés
    (`validation.dsr`, `trial_sharpes`). `haircut` (VF14) : le même Sharpe raboté selon le même nombre d'essais (Harvey et Liu), affichage seul."""
    from patrick.validation.dsr import deflated_sharpe_ratio
    from patrick.validation.multiplicity import sharpe_haircut

    trials = np.asarray(trial_sharpes_daily, dtype=float)
    trials = trials[np.isfinite(trials)]
    r = np.asarray(r, dtype=float)
    if len(trials) < 2 or len(r) < 30 or r.std(ddof=1) == 0:
        return None
    out = deflated_sharpe_ratio(r, len(trials), trial_sharpes=trials)
    value = None if not np.isfinite(out["dsr"]) else float(out["dsr"])
    cut = sharpe_haircut(float(r.mean() / r.std(ddof=1)), len(r), len(trials))
    return {"dsr": value, "trials": len(trials), "sr0_annual": float(out["benchmark_sr"] * math.sqrt(TD)),
            "haircut": {"sharpe_annual": cut["sharpe"] * math.sqrt(TD), "adjusted_annual": cut["adjusted"] * math.sqrt(TD), "p_adjusted": cut["p_adjusted"]}}


PBO_BLOCKS = 8


def pbo_of(returns: pd.DataFrame, n_blocks: int = PBO_BLOCKS) -> dict | None:
    """A20 (24/11) : probabilité de sur-apprentissage (Bailey, Borwein, López de Prado et Zhu 2017) de la grille de réglages. Le Sharpe de chaque
    réglage sur `n_blocks` tranches de temps égales ; pour chaque moitié de tranches, le meilleur réglage « en échantillon » est-il au-dessus de
    la médiane « hors échantillon » ? PBO = part des cas où non. Proche de 0,5 ou plus : le meilleur réglage doit sa place au hasard."""
    from patrick.validation.pbo import compute_pbo

    if returns.shape[1] < 2 or len(returns) < n_blocks * 20:
        return None
    blocks = np.array_split(np.arange(len(returns)), n_blocks)
    matrix = np.full((returns.shape[1], n_blocks), np.nan)
    for j, idx in enumerate(blocks):
        part = returns.iloc[idx]
        sd = part.std().replace(0, np.nan)
        matrix[:, j] = (part.mean() / sd).to_numpy()
    matrix = np.nan_to_num(matrix, nan=0.0)                     # tranche sans variation : Sharpe nul
    out = compute_pbo(matrix)
    pbo = out.get("pbo")
    return {"pbo": None if pbo is None or not np.isfinite(pbo) else float(pbo), "n_trials": int(returns.shape[1]), "n_blocks": int(out.get("n_blocks", n_blocks)),
            "n_combinations": int(out.get("n_combinations", 0))}


def walk_forward(returns: pd.DataFrame, labels: list[str], min_train_years: int = 2) -> dict | None:
    """Sélection annuelle du meilleur réglage sur le passé seul (fenêtre croissante), appliqué l'année suivante."""
    if returns.shape[1] < 2:
        return None
    years = sorted(set(returns.index.year))
    if len(years) <= min_train_years:
        return None
    pieces, chosen = [], []
    for y in years[min_train_years:]:
        train = returns[returns.index.year < y]
        test = returns[returns.index.year == y]
        if len(train) < TD or test.empty:
            continue
        sd = train.std()
        score = (train.mean() / sd.replace(0, np.nan)).fillna(-np.inf)
        best = int(np.argmax(score.to_numpy()))
        pieces.append(test.iloc[:, best])
        chosen.append({"year": int(y), "label": labels[best]})
    if not pieces:
        return None
    oos = pd.concat(pieces)
    eq = (1 + oos).cumprod()
    eq = pd.concat([pd.Series([1.0], index=[oos.index[0] - pd.Timedelta(days=1)]), eq])
    return {"metrics": metrics.core(oos, eq), "chosen": chosen, "dates": [d.date().isoformat() for d in eq.index[::5]],
            "equity": [float(v) for v in eq.iloc[::5]], "start": oos.index[0].date().isoformat()}


def verdict(core: dict, bench: dict | None, rand: dict | None, oos: dict | None, cost: dict | None, dsr: dict | None, n_trades: int,
            common: dict | None = None) -> dict:
    """Une lecture en clair : chaque épreuve passée, échouée ou non jouée, puis un état d'ensemble (robuste, fragile, pas d'avantage).
    `common` : la stratégie mesurée sur les seules dates d'une référence plus courte que l'étude ; c'est elle qui est comparée."""
    checks = []

    def add(key: str, ok: bool | None, value=None):
        checks.append({"key": key, "ok": ok, "value": value})

    if bench:
        own = (common or core).get("sharpe")
        add("beats_benchmark", bool(own is not None and bench.get("sharpe") is not None and own > bench["sharpe"]), [own, bench.get("sharpe")])
    else:
        add("beats_benchmark", None)
    add("positive_sharpe", bool((core.get("sharpe") or 0) > 0), core.get("sharpe"))
    add("random_test", (rand["p_value"] < 0.05) if rand and rand.get("available") else None, rand.get("p_value") if rand else None)
    if oos and "out_of_sample" in oos:
        so, si = oos["out_of_sample"]["sharpe"], oos["in_sample"]["sharpe"]
        add("oos_holds", bool(not math.isnan(so) and so > 0 and (si is None or si <= 0 or so >= 0.5 * si)), [si, so])
    else:
        add("oos_holds", None)
    add("cost_margin", (cost["breakeven_sharpe"] is None or cost["breakeven_sharpe"] >= 2) if cost else None, cost.get("breakeven_sharpe") if cost else None)
    add("deflated_sharpe", (dsr["dsr"] is not None and dsr["dsr"] >= 0.95) if dsr else None, dsr.get("dsr") if dsr else None)
    add("enough_trades", n_trades >= 30 or core.get("years", 0) >= 5, n_trades)
    played = [c for c in checks if c["ok"] is not None]
    failed = [c["key"] for c in played if not c["ok"]]
    if not (core.get("sharpe") or 0) > 0 or ("beats_benchmark" in failed and "random_test" in failed):
        state = "none"
    elif not failed:
        state = "robust"
    else:
        state = "fragile"
    return {"state": state, "checks": checks, "failed": failed}
