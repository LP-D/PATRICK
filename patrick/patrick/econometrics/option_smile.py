"""Sourire d'options : ajustement SVI sans arbitrage (VO16) et densité neutre au risque de Breeden et Litzenberger (VO15).

Les chaînes viennent de l'archive quotidienne (`data/option_chains.quoted`) ou, avec `read_chain`, d'un fichier CSV fourni : colonnes `maturity` (en années), `strike`, `type`
(C ou P) et `price` (milieu de fourchette). Le prix à terme et l'actualisation se déduisent de la parité call-put, sans taux à saisir.

SVI brut (Gatheral 2004), k = ln(K/F), w = variance totale = sigma² T :
    w(k) = a + b (rho (k - m) + racine((k - m)² + s²))
À (m, s) donnés, w est linéaire en trois coefficients bornés (Zeliade 2009) : deux paramètres seulement passent par l'optimiseur.
Papillon : g(k) >= 0 partout, sinon la densité est négative (Gatheral et Jacquier 2014). Calendrier : w ne décroît pas avec la maturité.
La densité est NEUTRE AU RISQUE : elle contient la prime de risque et ne se lit pas comme une probabilité réelle.
"""
from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import TypedDict

import numpy as np
import pandas as pd
from scipy.optimize import lsq_linear, minimize
from scipy.special import ndtr

COLUMNS = ("maturity", "strike", "type", "price")
MIN_STRIKES = 6


class SviParams(TypedDict):
    a: float
    b: float
    rho: float
    m: float
    s: float


# ---------------------------------------------------------------- chaîne
def read_chain(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.columns = [str(c).strip().lower() for c in df.columns]
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Colonnes absentes du fichier d'options : {', '.join(missing)}.")
    df = df[list(COLUMNS)].copy()
    df["type"] = df["type"].astype(str).str.strip().str.upper().str[0]
    for c in ("maturity", "strike", "price"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna()
    df = df[df["type"].isin(["C", "P"]) & (df[["maturity", "strike", "price"]] > 0).all(axis=1)]
    if df.empty:
        raise ValueError("Aucune option lisible dans le fichier.")
    return df.sort_values(["maturity", "strike", "type"]).reset_index(drop=True)


def forward_and_discount(slice_: pd.DataFrame) -> tuple[float, float]:
    """Parité call-put d'une maturité : C - P = D (F - K). Médiane des pentes deux à deux (Theil-Sen), insensible à une cotation périmée."""
    both = slice_.pivot_table(index="strike", columns="type", values="price", aggfunc="mean")
    both = both.dropna() if {"C", "P"} <= set(both.columns) else both.iloc[:0]
    if len(both) < 3:
        raise ValueError("Il faut au moins 3 strikes cotés à la fois en call et en put pour déduire le prix à terme.")
    k, gap = both.index.to_numpy(dtype=float), (both["C"] - both["P"]).to_numpy()
    i, j = np.triu_indices(len(k), 1)
    discount = -float(np.median((gap[j] - gap[i]) / (k[j] - k[i])))
    if not 0.2 < discount < 1.5:
        raise ValueError(f"Parité call-put incohérente (actualisation déduite {discount:.2f}) : cotations à vérifier.")
    return float(np.median(gap / discount + k)), discount


def black_call(k: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Call de Black non actualisé, rapporté au prix à terme ; k = ln(K/F), w = variance totale."""
    root = np.sqrt(np.maximum(w, 1e-14))
    d1 = -k / root + root / 2
    return ndtr(d1) - np.exp(k) * ndtr(d1 - root)


def total_variance(k: np.ndarray, call: np.ndarray) -> np.ndarray:
    """Variance totale implicite, par dichotomie. NaN quand le prix sort des bornes d'arbitrage."""
    k, call = np.asarray(k, dtype=float), np.asarray(call, dtype=float)
    low, high = np.zeros_like(k), np.full_like(k, 5.0)                               # en écart-type total
    for _ in range(60):
        mid = (low + high) / 2
        below = black_call(k, mid ** 2) < call
        low, high = np.where(below, mid, low), np.where(below, high, mid)
    valid = (call > np.maximum(1 - np.exp(k), 0) + 1e-10) & (call < 1)
    return np.where(valid, ((low + high) / 2) ** 2, np.nan)


def smile(slice_: pd.DataFrame) -> dict:
    """k et w d'une maturité, avec les options hors de la monnaie (les plus liquides) : puts sous le prix à terme, calls au-dessus."""
    forward, discount = forward_and_discount(slice_)
    s = slice_[np.where(slice_["strike"] < forward, slice_["type"] == "P", slice_["type"] == "C")]
    k = np.log(s["strike"].to_numpy(dtype=float) / forward)
    price = s["price"].to_numpy(dtype=float) / (discount * forward)
    call = np.where(s["type"] == "P", price + 1 - np.exp(k), price)
    w = total_variance(k, call)
    keep = np.isfinite(w)
    if keep.sum() < MIN_STRIKES:
        raise ValueError(f"Trop peu de strikes exploitables ({int(keep.sum())}, minimum {MIN_STRIKES}).")
    return {"k": k[keep], "w": w[keep], "forward": forward, "discount": discount, "maturity": float(slice_["maturity"].iloc[0]),
            "n_dropped": int((~keep).sum())}


# ---------------------------------------------------------------- SVI
def svi(k, p: SviParams) -> np.ndarray:
    x = np.asarray(k, dtype=float) - p["m"]
    return p["a"] + p["b"] * (p["rho"] * x + np.sqrt(x * x + p["s"] ** 2))


def butterfly_g(k, p: SviParams) -> np.ndarray:
    x = np.asarray(k, dtype=float)
    u = x - p["m"]
    root = np.sqrt(u * u + p["s"] ** 2)
    w = np.maximum(svi(x, p), 1e-12)
    d1, d2 = p["b"] * (p["rho"] + u / root), p["b"] * p["s"] ** 2 / root ** 3
    return (1 - x * d1 / (2 * w)) ** 2 - d1 ** 2 / 4 * (1 / w + 0.25) + d2 / 2


def _inner(k, w, m, s) -> tuple[SviParams, float]:
    y = (k - m) / s
    z = np.sqrt(y * y + 1)
    A = np.column_stack([np.ones(len(k)), z + y, z - y])
    upper = np.array([max(float(w.max()), 1e-6), s, s])                                          # pente des ailes <= 2 (Lee 2004)
    x = np.linalg.lstsq(A, w, rcond=None)[0]
    if (x < 0).any() or (x > upper).any():                                                       # solution libre hors bornes : cas rare, cent fois plus lent
        x = lsq_linear(A, w, bounds=(np.zeros(3), upper)).x
    c, d = x[1] + x[2], x[1] - x[2]
    return {"a": float(x[0]), "b": float(c / s), "rho": float(d / c) if c > 0 else 0.0, "m": float(m), "s": float(s)}, float(np.sum((A @ x - w) ** 2))


def fit_svi(k, w) -> dict:
    """Paramètres SVI, erreur (en variance totale) et contrôle du papillon sur une grille large. Si l'ajustement libre crée un arbitrage, il est refait avec
    une pénalité ; `arbitrage_free` dit si le résultat final est propre."""
    k, w = np.asarray(k, dtype=float), np.asarray(w, dtype=float)
    if len(k) < MIN_STRIKES or len(np.unique(k)) < MIN_STRIKES:
        raise ValueError(f"Il faut au moins {MIN_STRIKES} strikes différents pour un SVI (reçu {len(np.unique(k))}).")
    if not (np.isfinite(w).all() and (w > 0).all()):
        raise ValueError("Des variances totales finies et positives sont attendues.")
    span = max(float(np.ptp(k)), 0.05)
    grid = np.linspace(k.min() - span, k.max() + span, 401)

    def solve(penalty):
        def cost(x):
            p, sse = _inner(k, w, x[0], np.exp(np.clip(x[1], -7, 2)))
            return 1e4 * sse / float(np.mean(w)) ** 2 + penalty * float(np.sum(np.minimum(butterfly_g(grid, p), 0.0) ** 2))

        starts = [(float(k[np.argmin(w)]), np.log(span / 4)), (0.0, np.log(span / 10)), (0.0, np.log(span))]
        best = min((minimize(cost, x0, method="Nelder-Mead", options={"maxiter": 300, "xatol": 1e-5, "fatol": 1e-9}) for x0 in starts), key=lambda r: r.fun)
        return _inner(k, w, best.x[0], np.exp(np.clip(best.x[1], -7, 2)))

    p, sse = solve(0.0)
    refitted = float(butterfly_g(grid, p).min()) < -1e-6
    if refitted:
        p, sse = solve(1e6)
    lowest = float(butterfly_g(grid, p).min())
    return {"params": p, "rmse": float(np.sqrt(sse / len(k))), "min_g": lowest, "arbitrage_free": lowest >= -1e-6, "refitted": refitted}


def calendar_violations(fits: dict[float, SviParams], grid: np.ndarray | None = None) -> list[dict]:
    """Couples de maturités voisines où la variance totale décroît : un calendrier gratuit y serait possible."""
    x = np.linspace(-0.5, 0.5, 201) if grid is None else grid
    order, out = sorted(fits), []
    for short, long in pairwise(order):
        gap = svi(x, fits[long]) - svi(x, fits[short])
        if gap.min() < -1e-8:
            out.append({"short": short, "long": long, "k": float(x[np.argmin(gap)]), "gap": float(gap.min())})
    return out


# ---------------------------------------------------------------- densité
def risk_neutral_density(k, w, forward: float, *, points: int = 2001, width: float = 8.0) -> dict:
    """Densité de S_T : dérivée seconde du prix du call par rapport au strike, sur le sourire SVI. Hors des strikes cotés, la densité vient de
    l'extrapolation des ailes : `quoted_mass` dit quelle part de la probabilité repose sur des prix observés."""
    fit = fit_svi(k, w)
    p = fit["params"]
    atm = float(np.sqrt(max(svi(0.0, p), 1e-10)))
    x = np.exp(np.linspace(-width * atm, width * atm, points))                             # K / F
    call = black_call(np.log(x), svi(np.log(x), p))
    slope = np.diff(call) / np.diff(x)
    mid = (x[1:] + x[:-1]) / 2
    density = np.diff(slope) / np.diff(mid)
    strikes = x[1:-1]
    cell = np.diff(mid)
    mass = density * cell
    cdf = np.cumsum(mass) + 1 + slope[0]
    mean = float(np.sum(mass * strikes))
    sd = float(np.sqrt(max(np.sum(mass * (strikes - mean) ** 2), 0.0)))
    quoted = (strikes >= np.exp(np.min(k))) & (strikes <= np.exp(np.max(k)))
    return {"strikes": strikes * forward, "density": density / forward, "cdf": cdf, "mass": float(mass.sum()), "mean": mean * forward, "sd": sd * forward,
            "skew": float(np.sum(mass * (strikes - mean) ** 3) / sd ** 3) if sd > 0 else None, "quoted_mass": float(mass[quoted].sum()),
            "min_density": float(density.min()) / forward, "svi": fit,
            "quantiles": {q: float(np.interp(q, np.maximum.accumulate(cdf), strikes) * forward) for q in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)}}


def analyse_chain(chain: pd.DataFrame) -> dict:
    """Par maturité : prix à terme, SVI, contrôle d'arbitrage, densité. Une maturité inexploitable est rendue avec son erreur, jamais omise."""
    out: dict = {"maturities": {}, "calendar": []}
    fits: dict[float, SviParams] = {}
    for maturity, part in chain.groupby("maturity"):
        t = float(str(maturity))
        try:
            sm = smile(part)
            dens = risk_neutral_density(sm["k"], sm["w"], sm["forward"])
        except ValueError as exc:
            out["maturities"][t] = {"error": str(exc)}
            continue
        fits[t] = dens["svi"]["params"]
        out["maturities"][t] = {"error": None, "smile": sm, "density": dens}
    out["calendar"] = calendar_violations(fits)
    return out
