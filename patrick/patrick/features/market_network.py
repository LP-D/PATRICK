"""La cible dans le réseau des autres actifs : lot 3 des 200 idées quant (26/12/2026). NON BRANCHÉ.

- `select_leaders` et `lead_lag` (FE15) : rendement passé des actifs qui mènent la cible, choisis sur l'entraînement seul.
- `transfer_entropy` (FE16) : ce que le signe d'hier d'une autre classe apprend sur le signe d'aujourd'hui de la cible, au-delà du sien.
- `centrality` (FE17) : place de la cible dans le réseau des corrélations.
- `absorption` (FE18) : part de la variance portée par les premières composantes (Kritzman, Li, Page et Rigobon, 2011).
- `turbulence` (FE19) : distance de Mahalanobis des rendements du jour à leur année passée (Kritzman et Li, 2010).

`returns` : rendements logarithmiques des actifs, une colonne chacun, déjà alignés sur les dates de la cible (retard de fuseau compris)."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import NamedTuple

import numpy as np
import pandas as pd

LEAD_WINDOW, N_LEADERS = 5, 3
TE_WINDOW = 252
CENTRALITY_WINDOW = 126
ABSORPTION_WINDOW, ABSORPTION_SHARE, ABSORPTION_FAST = 252, 0.2, 15
TURBULENCE_WINDOW, TURBULENCE_SHRINK = 252, 0.1
Z_WINDOW = 252
MIN_MEMBERS = 5

WINDOWS = {"lead_lag": LEAD_WINDOW, "transfer_entropy": TE_WINDOW + 1, "centrality": CENTRALITY_WINDOW + Z_WINDOW,
           "absorption": ABSORPTION_WINDOW + Z_WINDOW, "turbulence": TURBULENCE_WINDOW + Z_WINDOW + 5}


class Leader(NamedTuple):
    name: str
    sign: float
    corr: float


def select_leaders(returns: pd.DataFrame, target: str, train_end: pd.Timestamp, horizon: int, k: int = N_LEADERS) -> list[Leader]:
    """Les `k` actifs dont le rendement sur cinq séances est le plus corrélé au rendement SUIVANT de la cible, sur l'entraînement seul :
    les `horizon` dernières lignes, dont l'étiquette dépasse `train_end`, sont laissées de côté. À refaire à chaque pli."""
    past = returns.loc[:train_end].rolling(LEAD_WINDOW).sum()
    ahead = returns.loc[:train_end, target].rolling(horizon).sum().shift(-horizon)
    found = []
    for name in returns.columns.drop(target):
        both = pd.concat([past[name], ahead], axis=1).dropna()
        if len(both) >= 252 and both.iloc[:, 0].std() > 1e-12 and both.iloc[:, 1].std() > 1e-12:
            c = float(np.corrcoef(both.to_numpy().T)[0, 1])
            found.append(Leader(str(name), float(np.sign(c)), c))
    return sorted(found, key=lambda x: -abs(x.corr))[:k]


def lead_lag(returns: pd.DataFrame, leaders: list[Leader]) -> dict[str, pd.Series]:
    """Colonnes numérotées par rang : leur sens reste le même d'un pli à l'autre (positif = le meneur annonce une hausse)."""
    return {f"leader{i + 1}_5d": lead.sign * returns[lead.name].rolling(LEAD_WINDOW).sum() for i, lead in enumerate(leaders)}


def _entropy_terms(joint: np.ndarray) -> np.ndarray:
    """Entropie de transfert (nats) de tables de comptes `[date, y_t, y_(t-1), x_(t-1)]`."""
    total = joint.sum(axis=(1, 2, 3), keepdims=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        given_both = joint / joint.sum(axis=1, keepdims=True)
        own = joint.sum(axis=3, keepdims=True)
        given_own = own / own.sum(axis=1, keepdims=True)
        terms = np.where(joint > 0, joint / total * np.log(given_both / given_own), 0.0)
    return np.maximum(terms.sum(axis=(1, 2, 3)), 0.0)


def transfer_entropy(y: pd.Series, sources: Mapping[str, pd.Series]) -> dict[str, pd.Series]:
    """Une colonne par source, leur somme, et la poussée du jour : signe du rendement de la source, dans le sens du lien, pondéré par son
    entropie. L'estimation sur des signes est biaisée vers le haut d'environ 1/252 nat, le même biais pour toutes les sources."""
    out: dict[str, pd.Series] = {}
    total, push = pd.Series(0.0, index=y.index), pd.Series(0.0, index=y.index)
    up = (y > 0).astype(float).where(y.notna())
    for name, x in sources.items():
        source = (x > 0).astype(float).where(x.notna())
        code = up * 4 + up.shift(1) * 2 + source.shift(1)
        counts = np.stack([(code == c).astype(float).where(code.notna()).rolling(TE_WINDOW).sum().to_numpy() for c in range(8)], axis=1)
        valid = np.isfinite(counts).all(axis=1)
        te, link = np.full(len(y), np.nan), np.full(len(y), np.nan)
        joint = np.rint(counts[valid]).reshape(-1, 2, 2, 2)
        te[valid] = _entropy_terms(joint)
        by_source = joint.sum(axis=2)                                       # [date, y_t, x_(t-1)]
        share = by_source[:, 1] / np.maximum(by_source.sum(axis=1), 1.0)
        link[valid] = np.sign(share[:, 1] - share[:, 0])
        entropy = pd.Series(te, index=y.index)
        out[f"te_{name}"] = entropy
        total = total + entropy
        push = push + entropy * link * np.sign(x)
    if out:
        out["te_total"], out["te_push"] = total, push
    return out


def _rolling(returns: pd.DataFrame, window: int, measure: Callable[[np.ndarray, int], float], keep: str | None = None) -> pd.Series:
    """`measure(bloc centré, position de `keep`)` sur chaque fenêtre passée, avec les seules séries complètes et mobiles de la fenêtre."""
    values = returns.to_numpy(dtype=float)
    place = list(returns.columns).index(keep) if keep is not None else -1
    out = np.full(len(values), np.nan)
    for t in range(window - 1, len(values)):
        block = values[t - window + 1:t + 1]
        full = np.isfinite(block).all(axis=0)
        full[full] = block[:, full].std(axis=0) > 1e-12
        if full.sum() < MIN_MEMBERS or (place >= 0 and not full[place]):
            continue
        block = block[:, full]
        out[t] = measure(block - block.mean(axis=0), int(full[:place].sum()) if place >= 0 else -1)
    return pd.Series(out, index=returns.index)


def _z(s: pd.Series) -> pd.Series:
    sd = s.rolling(Z_WINDOW).std()
    return (s - s.rolling(Z_WINDOW).mean()) / sd.where(sd > 1e-12)


def _eigen_weight(block: np.ndarray, place: int) -> float:
    unit = block / np.sqrt((block ** 2).sum(axis=0))
    link = np.abs(unit.T @ unit)
    np.fill_diagonal(link, 0.0)
    vector = np.abs(np.linalg.eigh(link)[1][:, -1])
    return float(vector[place] * np.sqrt(len(vector)))


def _strength(block: np.ndarray, place: int) -> float:
    unit = block / np.sqrt((block ** 2).sum(axis=0))
    link = np.abs(unit.T @ unit[:, place])
    return float((link.sum() - link[place]) / (len(link) - 1))


def centrality(returns: pd.DataFrame, target: str) -> dict[str, pd.Series]:
    """Poids de la cible dans le vecteur propre dominant de |corrélation| (1 = ordinaire) et |corrélation| moyenne avec les autres."""
    weight = _rolling(returns, CENTRALITY_WINDOW, _eigen_weight, target)
    strength = _rolling(returns, CENTRALITY_WINDOW, _strength, target)
    return {"central_eig": weight, "central_strength": strength, "central_strength_z": _z(strength)}


def _absorbed(block: np.ndarray, _place: int) -> float:
    unit = block / block.std(axis=0)
    values = np.linalg.eigvalsh(unit.T @ unit)
    n = max(1, round(len(values) * ABSORPTION_SHARE))
    return float(values[-n:].sum() / values.sum())


def absorption(returns: pd.DataFrame) -> dict[str, pd.Series]:
    """Niveau, écart à un an, et déplacement rapide (moyenne de 15 séances contre l'année, en écarts-types), la mesure de l'article."""
    ratio = _rolling(returns, ABSORPTION_WINDOW, _absorbed)
    sd = ratio.rolling(Z_WINDOW).std()
    shift = (ratio.rolling(ABSORPTION_FAST).mean() - ratio.rolling(Z_WINDOW).mean()) / sd.where(sd > 1e-12)
    return {"absorb": ratio, "absorb_z": _z(ratio), "absorb_shift": shift}


def turbulence(returns: pd.DataFrame) -> dict[str, pd.Series]:
    """Distance au carré divisée par le nombre de séries (1 en moyenne pour une loi normale). Moyenne et covariance s'arrêtent à la VEILLE :
    un choc ne se cache pas dans sa propre référence. Covariance rétrécie de 10 % vers sa diagonale."""
    values, w = returns.to_numpy(dtype=float), TURBULENCE_WINDOW
    out = np.full(len(values), np.nan)
    for t in range(w, len(values)):
        block = values[t - w:t]
        full = np.isfinite(block).all(axis=0) & np.isfinite(values[t])
        full[full] = block[:, full].std(axis=0) > 1e-12
        if full.sum() < MIN_MEMBERS:
            continue
        past = block[:, full]
        cov = np.cov(past.T)
        cov = (1 - TURBULENCE_SHRINK) * cov + TURBULENCE_SHRINK * np.diag(np.diag(cov))
        gap = values[t, full] - past.mean(axis=0)
        out[t] = gap @ np.linalg.solve(cov, gap) / len(gap)
    level = pd.Series(np.log(out), index=returns.index)
    return {"turb": level, "turb_21d": level.rolling(21).mean(), "turb_z": _z(level.rolling(5).mean())}
