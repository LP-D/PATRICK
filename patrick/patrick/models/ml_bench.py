"""Banc de comparaison des modèles du lot 4 (ML1 à ML25, 26/12/2026) : un panel, des plis et des variables FIXÉS avant tout résultat.

    python -m patrick.models.ml_bench export --work DOSSIER              # une fois : cours du magasin local (lecture seule) -> DOSSIER/panel.parquet
    python -m patrick.models.ml_bench run --work DOSSIER --shard 0/2     # calcule ce qui manque ; relancer reprend où il s'était arrêté
    python -m patrick.models.ml_bench report --work DOSSIER              # tableau des écarts, intervalles et p corrigées

- **Panel** : 10 cibles de classes différentes, horizons 5 et 20 séances. Les cours s'arrêtent au `PANEL_END`, avant les 15 mois de holdout
  des runs : ce banc ne lit jamais le holdout.
- **Plis** : cinq blocs de test de mêmes DATES pour toutes les cibles (`FOLD_CUTS`), entraînement sur tout le passé, purge de l'horizon
  (`validation/purge.py`). Des dates communes : aucun modèle entraîné sur plusieurs actifs ne voit la période testée d'un autre.
- **Variables** : 24, sans unité, tirées du cours de la cible, du VIX et du taux à 10 ans de la veille. Ce n'est PAS le vivier complet du
  pipeline (150 colonnes brutes, sélection) : le banc compare des méthodes, il ne prédit pas le score d'un run.
- **Étiquettes** : les 4 classes de la méthode 2, sans régime : le signe donne la direction, les quartiles du train la force ; les jours plats
  (moins de 0,25 volatilité de l'horizon) sortent de l'entraînement et restent dans l'évaluation.
- **Références** : réglages du registre, SANS rééquilibrage des classes. Le rééquilibrage tire P(hausse) vers 0,5 et fausserait le Brier de tout
  modèle comparé ; les versions rééquilibrées (celles de la grille) sont mesurées à part (`logit_prod`, `lgbm_prod`).
- **Incertitude** : bootstrap par trimestres entiers, tirés dans chaque pli et communs à toutes les cibles (les actifs d'un même jour ne sont
  pas indépendants), même tirage pour les deux modèles comparés. p bilatérale de Student, puis correction de Holm sur tous les tests.
- **Durée** : temps processeur, pas temps écoulé, pour ne pas dépendre des autres programmes du poste.

**Règle de verdict, écrite avant les mesures** (`verdict`) :
- `gardé` : gain corrigé (p de Holm < 0,05) sur la mesure principale ou le Brier contre la base directe du code, aucune perte corrigée sur l'autre, et
  ni l'AUC ni le Brier moyens ne sont au-dessous de la meilleure des deux références ;
- `écarté` : perte corrigée contre la base directe, ou coût de plus de 10 fois la base sans gain corrigé ;
- `sans avantage` : tout le reste."""
from __future__ import annotations

import argparse
import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise
from pathlib import Path

import numpy as np
import pandas as pd

from patrick.validation.purge import purge_mask

TARGETS = {"^GSPC": "indice US", "^FCHI": "indice Europe", "AAPL": "action US", "MC.PA": "action France", "EURUSD=X": "change",
           "USDJPY=X": "change", "GC=F": "métal", "CL=F": "énergie", "TLT": "obligations", "BTC-USD": "crypto"}
# Actifs lus seulement pour pré-entraîner (ML19), jamais évalués.
DONORS = {"^GSPC": ("^DJI", "^IXIC", "^RUT", "^GDAXI", "^FTSE"), "^FCHI": ("^GDAXI", "^FTSE", "^STOXX50E", "^N225", "^DJI"),
          "AAPL": ("MSFT", "JPM", "XOM", "JNJ", "KO"), "MC.PA": ("OR.PA", "AIR.PA", "SAN.PA", "BNP.PA", "AI.PA"),
          "EURUSD=X": ("GBPUSD=X", "AUDUSD=X", "USDCHF=X", "USDCAD=X"), "USDJPY=X": ("GBPUSD=X", "AUDUSD=X", "USDCHF=X", "USDCAD=X"),
          "GC=F": ("SI=F", "HG=F", "PL=F"), "CL=F": ("BZ=F", "NG=F", "HO=F"), "TLT": ("IEF", "SHY", "LQD", "AGG"), "BTC-USD": ("ETH-USD",)}
CONTEXT = ("^VIX", "^TNX")
HORIZONS = (5, 20)
AUX_HORIZONS = (5, 10, 20)               # sorties du modèle multi-tâche (ML18)
PANEL_END = "2025-09-30"
FOLD_CUTS = tuple(pd.Timestamp(d) for d in ("2017-01-01", "2018-10-01", "2020-07-01", "2022-04-01", "2024-01-01", "2025-10-01"))
FLAT_VOL_MULT = 0.25
PATH_LENGTH = 60
COST = 0.0005                             # par unité de position échangée
SEED = 42
MAIN = "auc"


# --------------------------------------------------------------------------- données

def export(work: Path) -> pd.DataFrame:
    """Cours du magasin local, une colonne par actif, coupés au `PANEL_END`. N'écrit que dans `work`."""
    from patrick.data.store import DataStore

    store, out = DataStore(), {}
    for symbol in dict.fromkeys([*TARGETS, *CONTEXT, *(d for group in DONORS.values() for d in group)]):
        try:
            series = store.load_price(symbol)
        except FileNotFoundError:
            if symbol in TARGETS or symbol in CONTEXT:
                raise
            print(f"donneur absent du magasin : {symbol}")
            continue
        series.index = pd.DatetimeIndex(series.index).tz_localize(None).normalize()
        out[symbol] = series[~series.index.duplicated(keep="last")].loc[:PANEL_END]
    frame = pd.DataFrame(out).sort_index()
    work.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(work / "panel.parquet")
    return frame


def placebo(frame: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    """Même panel, sans direction prévisible : le signe de tous les rendements d'une date est tiré à pile ou face (le même pour tous les
    actifs, donc volatilité et corrélations restent). Un modèle qui s'y écarte de 0,5 d'AUC révèle un biais de la MESURE."""
    sign = pd.Series(np.random.default_rng(seed).choice([-1.0, 1.0], len(frame)), index=frame.index)
    out = frame.copy()
    for symbol in frame.columns.difference(list(CONTEXT)):
        close = frame[symbol].where(frame[symbol] > 0).dropna()
        out[symbol] = np.exp((np.log(close).diff() * sign.reindex(close.index)).cumsum().fillna(0.0)).reindex(frame.index) * 100
    return out


def features(close: pd.Series, vix: pd.Series, rate: pd.Series) -> pd.DataFrame:
    """24 variables sans unité connues à la clôture de chaque date ; VIX et taux à 10 ans décalés d'un jour (l'Asie et l'Europe ferment avant)."""
    x = np.log(close)
    r = x.diff()
    vol21, vol63 = r.rolling(21).std(), r.rolling(63).std()
    out = {f"mom_{w}": x.diff(w) / (vol63 * np.sqrt(w)) for w in (1, 5, 10, 21, 63, 126, 252)}
    out |= {f"ecart_mm_{w}": (x - x.rolling(w).mean()) / (vol63 * np.sqrt(w)) for w in (10, 50, 200)}
    out["vol_5_63"] = np.log(r.rolling(5).std() / vol63)
    out["vol_21_252"] = np.log(vol21 / r.rolling(252).std())
    out["vol_rang"] = vol21.rolling(252).rank(pct=True)
    out["repli_252"] = (x - x.rolling(252).max()) / (vol63 * np.sqrt(252))
    for w in (21, 63):
        low, high = x.rolling(w).min(), x.rolling(w).max()
        out[f"position_{w}"] = (x - low) / (high - low)
    gain, loss = r.clip(lower=0).rolling(14).mean(), (-r.clip(upper=0)).rolling(14).mean()
    out["rsi_14"] = gain / (gain + loss)
    out["asym_63"] = r.rolling(63).skew()
    out["autocorr_21"] = r.rolling(21).corr(r.shift(1))
    out["part_hausse_21"] = (r > 0).astype(float).where(r.notna()).rolling(21).mean()
    lv, y10 = np.log(vix).shift(1), rate.shift(1)
    out["vix_ecart"] = (lv - lv.rolling(63).mean()) / lv.rolling(252).std()
    out["vix_5"] = lv.diff(5)
    out["taux_21"] = y10.diff(21)
    out["taux_ecart"] = (y10 - y10.rolling(252).mean()) / y10.rolling(252).std()
    return pd.DataFrame({k: v.reindex(close.index, method="ffill", limit=5) for k, v in out.items()}).replace([np.inf, -np.inf], np.nan)


@dataclass
class Asset:
    """Un actif du panel à un horizon : variables, rendement futur, étiquette de direction."""
    symbol: str
    dates: pd.DatetimeIndex                # séances évaluables (variables et rendement futur connus)
    X: np.ndarray
    ret: np.ndarray                        # rendement logarithmique à l'horizon
    z: np.ndarray                          # le même, divisé par la volatilité connue x racine(horizon)
    paths: np.ndarray                      # 60 derniers log-cours, pour les plus proches voisins (ML8)
    next_ret: np.ndarray                   # rendement de la séance suivante, en volatilités
    aux: np.ndarray                        # direction à chaque horizon de `AUX_HORIZONS`
    calendar: pd.DatetimeIndex             # toutes les séances


def build_asset(frame: pd.DataFrame, symbol: str, horizon: int) -> Asset:
    close = frame[symbol]
    close = close[close > 0].dropna()
    X = features(close, frame["^VIX"].dropna(), frame["^TNX"].dropna())
    x = np.log(close)
    r = x.diff()
    vol = r.rolling(60, min_periods=60).std()
    ahead = {h: x.shift(-h) - x for h in {horizon, *AUX_HORIZONS}}
    paths = np.full((len(x), PATH_LENGTH), np.nan)
    paths[PATH_LENGTH - 1:] = np.lib.stride_tricks.sliding_window_view(x.to_numpy(), PATH_LENGTH)
    longest = ahead[max(ahead)]                    # mêmes lignes pour tous les horizons
    keep = (X.notna().all(axis=1) & vol.gt(0) & longest.notna()).to_numpy() & np.isfinite(paths).all(axis=1)
    ret = ahead[horizon].to_numpy()
    return Asset(symbol, pd.DatetimeIndex(close.index[keep]), X.to_numpy()[keep], ret[keep], (ret / (vol.to_numpy() * np.sqrt(horizon)))[keep],
                 paths[keep], (r.shift(-1) / vol).to_numpy()[keep],
                 np.column_stack([(ahead[h] > 0).to_numpy().astype(int) for h in AUX_HORIZONS])[keep], pd.DatetimeIndex(close.index))


def classes_of(ret: np.ndarray, low: float, high: float) -> np.ndarray:
    """4 classes : le signe donne la direction, les bornes la force (0 et 3 : forts)."""
    return np.where(ret > 0, np.where(ret > max(high, 0.0), 3, 2), np.where(ret < min(low, 0.0), 0, 1))


@dataclass
class Cell:
    """Un entraînement : une cible, un horizon, un pli. `*_tr` : lignes d'entraînement purgées, sans jour plat ; `*_te` : bloc de test."""
    asset: Asset
    horizon: int
    fold: int
    train: np.ndarray
    test: np.ndarray
    panel: Panel
    seed: int = SEED
    extra: dict = field(default_factory=dict)      # sorties facultatives d'un modèle (moyenne, écart-type...)

    @cached_property
    def scaler(self) -> tuple[np.ndarray, np.ndarray]:
        X = self.asset.X[self.train]
        sd = X.std(axis=0)
        return X.mean(axis=0), np.where(sd > 1e-12, sd, np.inf)

    def scale(self, X: np.ndarray) -> np.ndarray:
        mean, sd = self.scaler
        return np.clip((X - mean) / sd, -5, 5)

    @cached_property
    def X_tr(self) -> np.ndarray:
        return self.scale(self.asset.X[self.train])

    @cached_property
    def X_te(self) -> np.ndarray:
        return self.scale(self.asset.X[self.test])

    @cached_property
    def bounds(self) -> tuple[float, float]:
        low, high = np.quantile(self.asset.ret[self.train], [0.25, 0.75])
        return float(low), float(high)

    @property
    def ret_tr(self) -> np.ndarray:
        return self.asset.ret[self.train]

    @property
    def z_tr(self) -> np.ndarray:
        return self.asset.z[self.train]

    @cached_property
    def y_tr(self) -> np.ndarray:
        return classes_of(self.ret_tr, *self.bounds)

    @cached_property
    def up_tr(self) -> np.ndarray:
        return (self.ret_tr > 0).astype(int)

    @cached_property
    def up_te(self) -> np.ndarray:
        return (self.asset.ret[self.test] > 0).astype(int)


class Panel:
    """Toutes les cellules du banc, construites à la demande à partir de `panel.parquet`."""

    def __init__(self, frame: pd.DataFrame, targets=tuple(TARGETS), horizons=HORIZONS, cuts=FOLD_CUTS):
        self.frame, self.targets, self.horizons, self.cuts = frame, tuple(targets), tuple(horizons), tuple(cuts)
        self._assets: dict[tuple[str, int], Asset] = {}
        self.memo: dict = {}                       # ce qu'un modèle de panel garde d'une cible à l'autre
        self.signature = hashlib.sha256(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes()
                                        + repr((self.targets, self.horizons, self.cuts)).encode()).hexdigest()[:10]

    @property
    def n_folds(self) -> int:
        return len(self.cuts) - 1

    def asset(self, symbol: str, horizon: int) -> Asset:
        if (symbol, horizon) not in self._assets:
            self._assets[symbol, horizon] = build_asset(self.frame, symbol, horizon)
        return self._assets[symbol, horizon]

    def train_mask(self, asset: Asset, horizon: int, fold: int, keep_flat: bool = False) -> np.ndarray:
        cut = self.cuts[fold]
        mask = purge_mask(asset.dates, np.asarray(asset.dates < cut), asset.calendar, horizon, cut)
        return mask if keep_flat else mask & (np.abs(asset.z) >= FLAT_VOL_MULT)

    def test_mask(self, asset: Asset, fold: int) -> np.ndarray:
        return np.asarray((asset.dates >= self.cuts[fold]) & (asset.dates < self.cuts[fold + 1]))

    def cell(self, symbol: str, horizon: int, fold: int) -> Cell:
        asset = self.asset(symbol, horizon)
        return Cell(asset, horizon, fold, np.flatnonzero(self.train_mask(asset, horizon, fold)), np.flatnonzero(self.test_mask(asset, fold)), self)


def p_up(model, X: np.ndarray) -> np.ndarray:
    """P(hausse) d'un classifieur à 4 classes (2 et 3) ou à 2 classes (1)."""
    proba, classes = model.predict_proba(X), np.asarray(model.classes_)
    return proba[:, classes >= (2 if classes.max() > 1 else 1)].sum(axis=1)


# --------------------------------------------------------------------------- calcul, avec reprise

@dataclass(frozen=True)
class Entry:
    """Un modèle du banc. `run(cell)` rend P(hausse) sur le bloc de test ; `base` : ce à quoi l'idée se compare directement."""
    name: str
    run: Callable[[Cell], np.ndarray]
    base: str | None = None
    code: str | None = None
    main: str = MAIN
    version: int = 1                       # à augmenter quand le calcul change : les fichiers déjà écrits ne servent plus


def _path(work: Path, panel: Panel, entry: Entry, symbol: str, horizon: int) -> Path:
    clean = "".join(c if c.isalnum() else "_" for c in symbol)
    return work / "cells" / panel.signature / f"{entry.name}-v{entry.version}" / f"{clean}-h{horizon}.parquet"


def compute(work: Path, panel: Panel, entry: Entry, symbol: str, horizon: int) -> Path:
    """Les plis d'une cible à un horizon, écrits d'un coup (fichier temporaire puis renommage) : un arrêt ne laisse jamais de fichier partiel."""
    path = _path(work, panel, entry, symbol, horizon)
    if path.exists():
        return path
    parts = []
    for fold in range(panel.n_folds):
        cell = panel.cell(symbol, horizon, fold)
        _ = cell.X_tr, cell.X_te, cell.y_tr, cell.up_tr
        start = time.process_time()
        p = np.asarray(entry.run(cell), dtype=float)
        seconds = time.process_time() - start
        if p.shape != (len(cell.test),) or not np.isfinite(p).all() or p.min() < 0 or p.max() > 1:
            raise ValueError(f"{entry.name} {symbol} h{horizon} pli {fold} : P(hausse) invalide")
        parts.append(pd.DataFrame({"date": cell.asset.dates[cell.test], "fold": fold, "p": p, "up": cell.up_te, "z": cell.asset.z[cell.test],
                                   "next_ret": cell.asset.next_ret[cell.test], "vol_rang": cell.asset.X[cell.test][:, 12],
                                   "seconds": seconds, **cell.extra}))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    pd.concat(parts, ignore_index=True).to_parquet(tmp)
    tmp.replace(path)
    return path


def run(work: Path, panel: Panel, entries: list[Entry], shard: tuple[int, int] = (0, 1)) -> int:
    """Calcule ce qui manque. `shard=(i, n)` : une cible sur n, pour deux programmes à un fil chacun."""
    done = 0
    for entry in entries:
        start = time.time()
        for i, symbol in enumerate(panel.targets):
            if i % shard[1] != shard[0]:
                continue
            for horizon in panel.horizons:
                if not _path(work, panel, entry, symbol, horizon).exists():
                    compute(work, panel, entry, symbol, horizon)
                    done += 1
        print(f"{entry.name:18s} {time.time() - start:7.1f} s", flush=True)
    return done


def load(work: Path, panel: Panel, entry: Entry) -> pd.DataFrame | None:
    """Toutes les prévisions d'un modèle, ou None s'il en manque."""
    frames = []
    for symbol in panel.targets:
        for horizon in panel.horizons:
            path = _path(work, panel, entry, symbol, horizon)
            if not path.exists():
                return None
            frames.append(pd.read_parquet(path).assign(symbol=symbol, horizon=horizon))
    return pd.concat(frames, ignore_index=True)


# --------------------------------------------------------------------------- mesures et incertitude

def weighted_auc(y: np.ndarray, p: np.ndarray, w: np.ndarray) -> np.ndarray:
    """AUC pour chaque colonne de poids `w (lignes, tirages)`, ex æquo comptés pour moitié ; NaN quand une direction manque."""
    order = np.argsort(p, kind="stable")
    y, p, w = y[order], p[order], w[order]
    starts = np.flatnonzero(np.r_[True, p[1:] != p[:-1]])
    pos = np.add.reduceat(w * y[:, None], starts, axis=0)
    neg = np.add.reduceat(w * (1 - y)[:, None], starts, axis=0)
    below = np.cumsum(neg, axis=0) - neg
    total = pos.sum(axis=0) * neg.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(total > 0, (pos * (below + 0.5 * neg)).sum(axis=0) / total, np.nan)


class Bootstrap:
    """Poids par date : colonne 0 = échantillon observé, colonnes suivantes = trimestres retirés avec remise à l'intérieur de chaque pli."""

    def __init__(self, dates: pd.DatetimeIndex, cuts, n_boot: int = 1000, seed: int = 0):
        self.dates = pd.DatetimeIndex(np.unique(dates))
        rng = np.random.default_rng(seed)
        quarter = self.dates.year * 4 + self.dates.quarter
        self.weights = np.zeros((len(self.dates), n_boot + 1))
        self.weights[:, 0] = 1.0
        self.n_blocks = 0
        for lo, hi in pairwise(cuts):
            rows = np.flatnonzero((self.dates >= lo) & (self.dates < hi))
            labels, block = np.unique(quarter[rows], return_inverse=True)
            draws = rng.multinomial(len(labels), np.full(len(labels), 1 / len(labels)), size=n_boot).T
            self.weights[rows, 1:] = draws[block]
            self.n_blocks += len(labels)

    def of(self, dates) -> np.ndarray:
        return self.weights[self.dates.get_indexer(pd.DatetimeIndex(dates))]


def _mean(values: np.ndarray, w: np.ndarray) -> np.ndarray:
    return (values[:, None] * w).sum(axis=0) / np.maximum(w.sum(axis=0), 1e-12)


def scores(pred: pd.DataFrame, boot: Bootstrap) -> dict[str, np.ndarray]:
    """Mesures d'un modèle, chacune un vecteur (observé, puis un par tirage) : moyenne sur cibles x horizons x plis.

    `auc` : AUC de direction dans le pli ; `brier` : erreur quadratique de P(hausse) ; `ic` : corrélation de rang, chaque jour, entre P(hausse) et
    rendement (en volatilités) des cibles cotées ce jour-là ; `sharpe` : portefeuille équipondéré de positions 2P - 1 tenues un jour, frais
    déduits (invariant à l'échelle des positions) ; `crps` : si le modèle rend une moyenne et un écart-type (`mu`, `sigma`)."""
    out: dict[str, list[np.ndarray]] = {"auc": [], "brier": []}
    if "mu" in pred:
        out["crps"] = []
    for _, g in pred.groupby(["symbol", "horizon", "fold"], sort=False):
        w = boot.of(g["date"])
        y, p = g["up"].to_numpy(dtype=float), g["p"].to_numpy()
        out["auc"].append(weighted_auc(y, p, w))
        out["brier"].append(_mean((p - y) ** 2, w))
        if "mu" in pred:
            out["crps"].append(_mean(crps_normal(g["z"].to_numpy(), g["mu"].to_numpy(), g["sigma"].to_numpy()), w))
    result = {k: np.nanmean(np.array(v), axis=0) for k, v in out.items()}
    ics, sharpes = [], []
    for _, g in pred.groupby("horizon", sort=False):
        score = g.pivot_table(index="date", columns="symbol", values="rank" if "rank" in g else "p")
        z = g.pivot_table(index="date", columns="symbol", values="z")
        full = score.notna().sum(axis=1) >= 5
        a, b = score[full].rank(axis=1), z[full].where(score[full].notna()).rank(axis=1)
        a, b = a.sub(a.mean(axis=1), axis=0), b.sub(b.mean(axis=1), axis=0)
        ic = ((a * b).sum(axis=1) / np.sqrt((a ** 2).sum(axis=1) * (b ** 2).sum(axis=1)).replace(0, np.nan)).fillna(0.0)
        ics.append(_mean(ic.to_numpy(), boot.of(ic.index)))
        pos = 2 * g.pivot_table(index="date", columns="symbol", values="p") - 1
        gain = pos * g.pivot_table(index="date", columns="symbol", values="next_ret") - _cost_in_vol(pos)
        daily = gain.mean(axis=1).fillna(0.0)
        w = boot.of(daily.index)
        m = _mean(daily.to_numpy(), w)
        sd = np.sqrt(np.maximum(_mean(daily.to_numpy() ** 2, w) - m ** 2, 1e-24))
        sharpes.append(m / sd * np.sqrt(252))
    result["ic"], result["sharpe"] = np.mean(ics, axis=0), np.mean(sharpes, axis=0)
    return result


def _cost_in_vol(pos: pd.DataFrame) -> pd.DataFrame:
    """Frais en unités de volatilité quotidienne : 5 points de base pour une volatilité ramenée à 1 % par jour."""
    return pos.ffill().diff().abs().fillna(0.0) * COST / 0.01


def crps_normal(y: np.ndarray, mu: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    """CRPS d'une loi normale (Gneiting et Raftery, 2007)."""
    from scipy.stats import norm
    u = (y - mu) / sigma
    return sigma * (u * (2 * norm.cdf(u) - 1) + 2 * norm.pdf(u) - 1 / np.sqrt(np.pi))


LOWER_IS_BETTER = ("brier", "crps")


def gap(model: np.ndarray, base: np.ndarray, metric: str, n_blocks: int) -> dict:
    """Écart orienté (positif = le modèle fait mieux), intervalle à 95 % et p bilatérale."""
    from scipy.stats import t as student
    d = (base - model) if metric in LOWER_IS_BETTER else (model - base)
    se, df = float(np.nanstd(d[1:], ddof=1)), max(n_blocks - 1, 1)
    if se < 1e-12:
        return {"gap": float(d[0]), "low": float(d[0]), "high": float(d[0]), "p": 1.0}
    q = student.ppf(0.975, df)
    return {"gap": float(d[0]), "low": float(d[0] - q * se), "high": float(d[0] + q * se), "p": float(2 * student.sf(abs(d[0]) / se, df))}


def holm(p: np.ndarray) -> np.ndarray:
    """p corrigées de Holm (contrôle du risque d'une seule fausse découverte dans toute la famille)."""
    p = np.asarray(p, dtype=float)
    order = np.argsort(p)
    adjusted = np.maximum.accumulate((len(p) - np.arange(len(p))) * p[order])
    out = np.empty(len(p))
    out[order] = np.minimum(adjusted, 1.0)
    return out


def verdict(main: dict, brier: dict, best_reference: tuple[bool, bool], cost_ratio: float) -> str:
    """Règle du module. `main` et `brier` : écarts avec `p_holm` ; `best_reference` : (AUC, Brier) au moins aussi bons que la meilleure référence."""
    wins = [g["gap"] > 0 and g["p_holm"] < 0.05 for g in (main, brier)]
    losses = [g["gap"] < 0 and g["p_holm"] < 0.05 for g in (main, brier)]
    if any(losses) or (cost_ratio > 10 and not any(wins)):
        return "écarté"
    return "gardé" if any(wins) and all(best_reference) else "sans avantage"


REFERENCES = ("logit", "lgbm")


def report(work: Path, panel: Panel, entries: list[Entry], n_boot: int = 1000) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(niveau de chaque modèle, écart de chaque code à sa base). Les modèles incomplets sont laissés de côté."""
    preds = {e.name: load(work, panel, e) for e in entries}
    preds = {k: v for k, v in preds.items() if v is not None}
    boot = Bootstrap(pd.DatetimeIndex(np.concatenate([v["date"].to_numpy() for v in preds.values()])), panel.cuts, n_boot)
    measured = {k: scores(v, boot) for k, v in preds.items()}
    cpu = {k: float(v.groupby(["symbol", "horizon", "fold"])["seconds"].first().mean()) for k, v in preds.items()}
    levels = pd.DataFrame([{"modele": k, **{m: float(v[0]) for m, v in s.items()}, "cpu_s": cpu[k]} for k, s in measured.items()]).set_index("modele")
    rows = []
    for e in entries:
        if e.name not in measured or e.base not in measured:
            continue
        for metric in dict.fromkeys((e.main, "brier")):
            rows.append({"code": e.code, "modele": e.name, "base": e.base, "mesure": metric,
                         **gap(measured[e.name][metric], measured[e.base][metric], metric, boot.n_blocks)})
    gaps = pd.DataFrame(rows)
    if len(gaps):
        gaps["p_holm"] = holm(gaps["p"].to_numpy())
        for ref in REFERENCES:
            if ref in measured:
                gaps[f"auc_vs_{ref}"] = [gap(measured[m]["auc"], measured[ref]["auc"], "auc", boot.n_blocks)["gap"] for m in gaps["modele"]]
                gaps[f"brier_vs_{ref}"] = [gap(measured[m]["brier"], measured[ref]["brier"], "brier", boot.n_blocks)["gap"] for m in gaps["modele"]]
    if len(gaps) and all(r in measured for r in REFERENCES):
        verdicts = {}
        for name, g in gaps.groupby("modele", sort=False):
            by = {r["mesure"]: r for r in g.to_dict("records")}
            main = next(iter(by.values()))
            best = tuple(bool(min(main[f"{m}_vs_{r}"] for r in REFERENCES) >= 0) for m in ("auc", "brier"))
            verdicts[name] = verdict(main, by["brier"], (best[0], best[1]), cpu[str(name)] / max(cpu[main["base"]], 1e-3))
        gaps["verdict"] = gaps["modele"].map(verdicts)
    return levels, gaps


def main(argv: list[str] | None = None) -> None:
    from patrick.models import ml_entries

    parser = argparse.ArgumentParser(description="Banc de comparaison des modèles ML1 à ML25")
    parser.add_argument("action", choices=("export", "run", "report"))
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--shard", default="0/1")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--placebo", action="store_true", help="signes des rendements tirés au hasard : tout écart à 0,5 est un biais de mesure")
    args = parser.parse_args(argv)
    if args.action == "export":
        frame = export(args.work)
        print(frame.notna().sum().to_string())
        return
    frame = pd.read_parquet(args.work / "panel.parquet")
    panel = Panel(placebo(frame) if args.placebo else frame)
    entries = [e for e in ml_entries.ENTRIES if not args.only or e.name in args.only]
    if args.action == "run":
        i, n = (int(v) for v in args.shard.split("/"))
        run(args.work, panel, entries, (i, n))
        return
    levels, gaps = report(args.work, panel, entries)
    suffix = "-placebo" if args.placebo else ""
    levels.to_csv(args.work / f"levels{suffix}.csv")
    gaps.to_csv(args.work / f"gaps{suffix}.csv", index=False)
    with pd.option_context("display.width", 250, "display.max_columns", 30, "display.max_rows", 200, "display.float_format", "{:.4f}".format):
        print(levels.to_string())
        print(gaps.to_string())


if __name__ == "__main__":
    main()
