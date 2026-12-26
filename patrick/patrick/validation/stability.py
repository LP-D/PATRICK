"""Un avantage tient-il dans le temps ? (lot 1 des idées quant du 26/12/2026 : VS3, VS4, VS24, VS25 ; ADR 0061)

Le Diebold-Mariano rend une moyenne sur tout le holdout. Ici : quand l'avantage existait (`fluctuation_test`), s'il s'est perdu entre les plis et
le holdout (`forecast_breakdown`), si les données récentes ressemblent encore à l'entraînement (`conformal_martingale`), et si la chaîne de tests
trouve quelque chose là où il n'y a rien (`control_labels`). Aucune de ces mesures ne change une règle de décision."""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from patrick.core.lazy import lazy_module
from patrick.validation.small_sample import MIN_COSINES, cosine_count, cosine_long_run_variance

stats = lazy_module("scipy.stats")
_NAN = float("nan")


@lru_cache(maxsize=64)
def _fluctuation_null(share: float, n_cos: int, steps: int = 400, reps: int = 4000) -> np.ndarray:
    """Loi sous H0 du plus petit `t` glissant (fenêtre = `share` de l'échantillon), la variance étant estimée par `n_cos` cosinus : simulée,
    car les seuils publiés de Giacomini et Rossi supposent une variance connue."""
    rng = np.random.default_rng(0)
    m = round(share * steps)
    grid = (np.arange(steps) + 0.5) / steps
    basis = np.sqrt(2.0 / steps) * np.cos(np.pi * np.outer(np.arange(1, n_cos + 1), grid))
    e = rng.normal(size=(reps, steps))
    c = np.concatenate([np.zeros((reps, 1)), np.cumsum(e, axis=1)], axis=1)
    sd = np.sqrt(((e @ basis.T) ** 2).mean(axis=1))
    return np.sort(((c[:, m:] - c[:, :-m]) / math.sqrt(m) / sd[:, None]).min(axis=1))


def fluctuation_test(loss_model, loss_base, h: int = 1, share: float = 0.3) -> dict:
    """Giacomini et Rossi (2010) : `t` de l'écart de perte sur une fenêtre glissante (`share` de l'échantillon). H0 : le modèle ne bat sa référence à
    AUCUNE date. `path` : `t` par fin de fenêtre (négatif = le modèle gagne), `critical` : seuil à 5 %, `better_at` : fins de fenêtre où
    il est franchi, `p_value`."""
    d = np.asarray(loss_model, dtype=float) - np.asarray(loss_base, dtype=float)
    n, b = len(d), cosine_count(len(d), h)
    if b < MIN_COSINES or np.ptp(d) == 0:
        return {"p_value": _NAN, "path": None, "critical": _NAN, "better_at": []}
    m = round(share * n)
    c = np.concatenate([[0.0], np.cumsum(d)])
    path = (c[m:] - c[:-m]) / math.sqrt(m * cosine_long_run_variance(d, b))
    null = _fluctuation_null(share, b)
    critical = float(np.quantile(null, 0.05))
    return {"p_value": float((1 + (null <= path.min()).sum()) / (1 + len(null))), "path": path, "critical": critical,
            "better_at": (np.flatnonzero(path <= critical) + m - 1).tolist()}


def forecast_breakdown(loss_folds, loss_holdout, h: int = 1) -> dict:
    """Giacomini et Rossi (2009) : la perte du holdout dépasse-t-elle celle des plis plus que le bruit ? `surprise` : écart moyen, `p_value`
    unilatérale (rupture). L'erreur-type compte l'incertitude des deux échantillons."""
    a, b = np.asarray(loss_folds, dtype=float), np.asarray(loss_holdout, dtype=float)
    a, b = a[np.isfinite(a)], b[np.isfinite(b)]
    ka, kb = cosine_count(len(a), h), cosine_count(len(b), h)
    if min(ka, kb) < MIN_COSINES:
        return {"surprise": _NAN, "stat": _NAN, "p_value": _NAN}
    va, vb = cosine_long_run_variance(a, ka) / len(a), cosine_long_run_variance(b, kb) / len(b)
    surprise = float(b.mean() - a.mean())
    if not va + vb > 0:
        return {"surprise": surprise, "stat": _NAN, "p_value": _NAN}
    df = (va + vb) ** 2 / (va ** 2 / ka + vb ** 2 / kb)             # Welch
    t = surprise / math.sqrt(va + vb)
    return {"surprise": surprise, "stat": t, "p_value": float(stats.t.sf(t, df))}


def conformal_martingale(reference, recent, h: int = 1, alarm: float = 20.0, seed: int = 0) -> dict:
    """Martingale conforme (Vovk et al. 2003 ; pari « simple jumper ») : les scores `recent` sont-ils échangeables avec `reference` ? Une ligne
    sur `h` (les fenêtres qui se recouvrent ne sont jamais échangeables). Sous H0, P(dépasser `alarm` un jour) <= 1 / `alarm`, quel que soit le
    nombre de relectures. `alarm_at` : rang (dans `recent`) de la première alarme."""
    h = max(int(h), 1)
    past = list(np.asarray(reference, dtype=float)[::h])
    new = np.asarray(recent, dtype=float)[::h]
    rng = np.random.default_rng(seed)
    bets = np.array([-1.0, 0.0, 1.0])
    capital, jump = np.full(3, 1 / 3), 0.01
    path, alarm_at = [], None
    for i, s in enumerate(new):
        bag = np.array([*past, s])
        u = ((bag > s).sum() + rng.random() * (bag == s).sum()) / len(bag)
        total = capital.sum()
        capital = ((1 - jump) * capital + jump * total / 3) * (1 + bets * (u - 0.5))
        path.append(float(capital.sum()))
        if alarm_at is None and path[-1] >= alarm:
            alarm_at = i * h
        past.append(s)
    return {"max": max(path, default=1.0), "alarm_at": alarm_at, "path": path}


def control_labels(rng: np.random.Generator, n: int, h: int, up_rate: float) -> np.ndarray:
    """Contrôle négatif : direction (0/1) d'une marche aléatoire tirée après coup, sans lien possible avec les variables, avec le même
    recouvrement de `h` lignes et le même taux de hausse attendu que la vraie cible."""
    c = np.concatenate([[0.0], np.cumsum(rng.normal(size=n + h))])
    move = (c[h:h + n] - c[:n]) / math.sqrt(h)
    return (move < stats.norm.ppf(np.clip(up_rate, 0.01, 0.99))).astype(float)
