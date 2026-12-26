"""Mesures du lot quant 2 (PC1 à PC25) sur les tableaux de `quant2_extraction.py`. Aucun accès à la base.

    python scripts/quant2_mesures.py <dossier> calibration|classes|combinaison|horizons|indice|conforme|densite

Règle : tout s'ajuste sur les plis de test (purgés des h dernières lignes), le holdout juge. Les réglages sont ceux des modules, fixés
avant la première lecture du holdout ; aucun n'a été repris ensuite. Écart de score = méthode - référence (négatif = mieux), intervalle à 95 %
par bootstrap de blocs de DATES (toutes les séries d'une date tirées ensemble : elles bougent ensemble), blocs de max(10, 2h) dates."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from patrick.data.session_calendar import classify_asset_class
from patrick.models.calib_binary import (
    BetaMap,
    MonotoneSplineMap,
    PlattMap,
    TemperatureMap,
)
from patrick.models.calib_context import (
    GroupedPlatt,
    RegimePlatt,
    prior_shift,
    rolling_recalibration,
)
from patrick.models.calib_dirichlet import DirichletMap
from patrick.models.calibration import expected_calibration_error
from patrick.models.combine_online import (
    adahedge_weights,
    choose_forget,
    discounted_weights,
    hedge_weights,
)
from patrick.models.combine_reconcile import (
    drift_from_probability,
    mint,
    probability_from_drift,
)
from patrick.models.combine_static import (
    BetaLinearPool,
    ExtremizedPool,
    HorizonCombiner,
    brier_weights,
    log_pool,
    shrunk_weights,
)
from patrick.models.multiclass_calibration import TemperatureCalibrated, _ivap
from patrick.validation.conformal_cqr import cqr_intervals, interval_score
from patrick.validation.conformal_online import (
    adaptive_thresholds,
    pid_thresholds,
    split_thresholds,
    summary,
)
from patrick.validation.duel_noise import _auc
from patrick.validation.metrics import (
    crps_sample,
    multiclass_log_loss,
    ranked_probability_score,
)
from patrick.validation.score_corp import decomposition
from patrick.validation.score_pit import berkowitz_test, knuppel_test, pit_from_sample
from patrick.validation.score_weighted import magnitude_brier, risk_coverage, tail_crps

pd.set_option("display.width", 200, "display.max_columns", 30, "display.max_rows", 200)
REPS = 1000
MAX_AUC = 0.75


def brier(p, y):
    return (np.asarray(p) - y) ** 2


def logloss(p, y):
    q = np.clip(np.asarray(p, dtype=float), 0.001, 0.999)            # bornes : une P(hausse) de 0 ou 1 stockée rendrait la moyenne infinie
    return -(y * np.log(q) + (1 - y) * np.log(1 - q))


def block_ci(values, dates, horizon: int, seed: int = 0) -> tuple[float, float, float]:
    g = pd.DataFrame({"v": np.asarray(values, dtype=float), "d": np.asarray(dates)}).groupby("d")["v"].agg(["sum", "count"])
    s, c = g["sum"].to_numpy(), g["count"].to_numpy()
    n, b = len(s), min(max(10, 2 * horizon), len(s))
    if n < 5 * b:                                                     # moins de 5 blocs de dates : aucun intervalle honnête
        return float(s.sum() / c.sum()), float("nan"), float("nan")
    starts = np.random.default_rng(seed).integers(0, n, (REPS, int(np.ceil(n / b))))
    idx = ((starts[:, :, None] + np.arange(b)) % n).reshape(REPS, -1)[:, :n]
    draws = s[idx].sum(axis=1) / c[idx].sum(axis=1)
    return float(s.sum() / c.sum()), *(float(x) for x in np.quantile(draws, [0.025, 0.975]))


def compare(f: pd.DataFrame, pairs: list[tuple[str, str]], losses=(("brier", brier), ("log", logloss)), key: str = "trial") -> None:
    """Un écart par (méthode, référence), horizon et perte, avec la part des séries où la méthode gagne."""
    rows = []
    for h, g in f.groupby("horizon"):
        for a, b in pairs:
            row: dict = {"h": h, "methode": a, "ref": b, "n": len(g)}
            for name, loss in losses:
                d = loss(g[a].to_numpy(), g["up"].to_numpy()) - loss(g[b].to_numpy(), g["up"].to_numpy())
                m, lo, hi = block_ci(d, g["ts"], int(h))
                row[name] = f"{m:+.4f} [{lo:+.4f} ; {hi:+.4f}]"
                if name == "brier":
                    row["part_gagnee"] = round(float((pd.Series(d).groupby(g[key].to_numpy()).mean() < 0).mean()), 2)
            rows.append(row)
    print(pd.DataFrame(rows).to_string(index=False), flush=True)


def levels(f: pd.DataFrame, cols: list[str]) -> None:
    rows = []
    for h, g in f.groupby("horizon"):
        for c in cols:
            ece = [expected_calibration_error(x[c].to_numpy(), x["up"].to_numpy()) for _, x in g.groupby("trial")]
            rows.append({"h": h, "methode": c, "brier": brier(g[c], g["up"]).mean(), "log": logloss(g[c], g["up"]).mean(), "ECE": np.mean(ece)})
    print(pd.DataFrame(rows).round(4).to_string(index=False), flush=True)


def past_vol(close: pd.Series, window: int = 20) -> pd.Series:
    """Volatilité connue AVANT la barre : rendements jusqu'à la veille."""
    return np.log(close.where(close > 0)).diff().rolling(window).std().shift(1)


def load(folder: Path, name: str) -> pd.DataFrame:
    f = pd.read_parquet(folder / f"{name}.parquet")
    weekend = (f["split"] == "live") & (f["ts"].dt.dayofweek >= 5) & ~f["asset"].str.contains("-USD") if "split" in f else None
    if weekend is None:
        return f
    f = f[~weekend].sort_values(["trial", "ts"])
    if "test" not in set(f["split"]):
        return f
    # Paires à fuite (taux FRED DGS2, DGS10, DGS30 et EURUSD=X à 1 jour : AUC de 0,80 à 0,998) : écartées entières dès qu'UN modèle dépasse
    # `MAX_AUC` à 1 jour, aux plis de test ou au holdout. Contrôle de données, pas choix de méthode : gardées, elles suffisaient à faire
    # gagner Hedge et les poids ajustés à 1 jour (premier passage du 26/12/2026).
    one = f[(f["horizon"] == 1) & (f["split"] != "live")]
    score = one.groupby(["asset", "trial", "split"])[["up", "p_up"]].apply(lambda g: _auc(g["up"].to_numpy(), g["p_up"].to_numpy()))
    leak = sorted(score[score > MAX_AUC].index.get_level_values("asset").unique())
    print(f"{name} : paires écartées à 1 jour (AUC > {MAX_AUC}) :", leak)
    return f[~((f["horizon"] == 1) & f["asset"].isin(leak))]


def closes(folder: Path) -> dict[str, pd.Series]:
    f = pd.read_parquet(folder / "prices.parquet")
    f["ts"] = pd.to_datetime(f["ts"]).dt.tz_localize(None).dt.normalize()
    return {str(a): g.drop_duplicates("ts", keep="last").set_index("ts")["close"].sort_index() for a, g in f.groupby("asset")}


def venn(p_fit, y_fit, p) -> np.ndarray:
    p0, p1 = _ivap(p_fit[-400:], y_fit[-400:], p)
    return p1 / (1 - p0 + p1)


def split_past(g: pd.DataFrame, h: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    return g[g["split"] == "test"].iloc[:-h], g[g["split"] == "holdout"]


def calibration(folder: Path) -> None:
    from sklearn.isotonic import IsotonicRegression

    panel, prices = load(folder, "panel"), closes(folder)
    panel["classe"] = panel["asset"].map(classify_asset_class)
    out, live, corp = [], [], []
    for h, gh in panel.groupby("horizon"):
        h = int(h)
        past = {t: split_past(g, h)[0] for t, g in gh.groupby("trial")}
        groups = {}
        for c, gc in gh.groupby("classe"):
            groups[c] = GroupedPlatt(horizon=h).fit({str(t): (past[t]["p_up"].to_numpy(), past[t]["up"].to_numpy()) for t in gc["trial"].unique()})
        for t, g in gh.groupby("trial"):
            a, b = past[t], split_past(g, h)[1]
            pa, ya, pb = a["p_up"].to_numpy(), a["up"].to_numpy(), b["p_up"].to_numpy()
            r = b[["ts", "trial", "asset", "horizon", "up"]].copy()
            r["brut"], r["base"] = pb, ya.mean()
            r["temperature"], r["platt"] = TemperatureMap().fit(pa, ya).predict(pb), PlattMap().fit(pa, ya).predict(pb)
            r["isotone"] = IsotonicRegression(out_of_bounds="clip").fit(pa, ya).predict(pb)
            r["venn_abers"], r["beta"] = venn(pa, ya, pb), BetaMap().fit(pa, ya).predict(pb)
            r["spline"] = MonotoneSplineMap(gap=h).fit(pa, ya).predict(pb)
            r["groupe"] = groups[g["classe"].iloc[0]].predict(str(t), pb)
            vol = past_vol(prices[g["asset"].iloc[0]])
            regime = (vol > vol.expanding(250).median()).reindex(g["ts"], method="ffill").to_numpy()
            r["regime"] = RegimePlatt().fit(pa, ya, regime[:len(a)]).predict(pb, regime[(g["split"] == "holdout").to_numpy()])
            r["vol"] = vol.reindex(b["ts"], method="ffill").to_numpy()
            p_all, y_all, split = g["p_up"].to_numpy(), g["up"].to_numpy(), g["split"].to_numpy()
            roll = rolling_recalibration(p_all, y_all, h, start=int((split == "test").sum()))
            r["glissante"] = roll[split == "holdout"]
            platt_all, prior = PlattMap().fit(pa, ya).predict(p_all), np.array([1 - ya.mean(), ya.mean()])
            pos, shifted = np.flatnonzero(split == "holdout"), []
            for i in pos:                                              # EM sur les 250 dernières probabilités ÉMISES, sans étiquette
                w = platt_all[max(0, i - 249):i + 1]
                shifted.append(prior_shift(np.column_stack([1 - w, w]), prior, max_iter=50)[0][-1, 1])
            r["saerens"] = shifted
            out.append(r)
            v = g[g["split"] == "live"][["ts", "trial", "horizon", "up"]].copy()
            if len(v):
                m = split == "live"
                v["brut"], v["platt"], v["glissante"], v["base"] = p_all[m], platt_all[m], roll[m], ya.mean()
                live.append(v)
            row = {"horizon": h}
            for kind in ("brier", "log"):
                d = decomposition(np.clip(pb, 0.001, 0.999), b["up"], kind, horizon=h, n_null=39)
                row |= {f"{kind}_{k}": d[k] for k in ("mcb", "dsc", "unc", "mcb_null", "mcb_p_value")}
            row |= {f"ece{n}": expected_calibration_error(pb, b["up"].to_numpy(), n_bins=n) for n in (5, 10, 20)}
            corp.append(row)
    f = pd.concat(out, ignore_index=True)
    f.to_parquet(folder / "out_calibration.parquet")
    c = pd.DataFrame(corp)
    c["mcb_rejete"], c["dsc>mcb"] = c["brier_mcb_p_value"] <= 0.05, c["brier_dsc"] > c["brier_mcb"]
    print("== PC1 / PC2 : décomposition CORP des P(hausse) stockées (moyenne des séries)\n", c.groupby("horizon").mean().T.round(4))
    print("corrélation de rang, ECE à 5 et 20 tranches :", round(float(c["ece5"].corr(c["ece20"], "spearman")), 3),
          "; MCB et ECE à 10 :", round(float(c["brier_mcb"].corr(c["ece10"], "spearman")), 3))
    methods = ["temperature", "platt", "isotone", "venn_abers", "beta", "spline", "groupe", "regime", "glissante", "saerens"]
    print("== niveaux")
    levels(f, ["brut", "base", *methods])
    print("== PC3 à PC9 contre la version stockée, puis contre Platt, puis Platt contre la fréquence de base")
    compare(f, [(m, "brut") for m in methods])
    compare(f, [(m, "platt") for m in methods if m != "platt"] + [("beta", "temperature"), ("beta", "venn_abers"), ("platt", "base"), ("groupe", "base")])
    print("== PC6 sur les signaux réels")
    compare(pd.concat(live, ignore_index=True), [("platt", "brut"), ("glissante", "brut"), ("glissante", "platt"), ("glissante", "base")])
    print("== PC24 : Brier pondéré par la volatilité connue au signal")
    rows, flips = [], []
    for h, g in f.groupby("horizon"):
        rows.append({"h": h} | {m: magnitude_brier(g[m], g["up"], g["vol"]) for m in ("brut", "base", "platt", "groupe", "glissante")})
        for _, x in g.groupby("trial"):
            plain = brier(x["platt"], x["up"]).mean() < brier(x["brut"], x["up"]).mean()
            flips.append(plain != (magnitude_brier(x["platt"], x["up"], x["vol"]) < magnitude_brier(x["brut"], x["up"], x["vol"])))
    print(pd.DataFrame(rows).round(4).to_string(index=False), "\ngagnant Platt / brut inversé par la pondération :", round(float(np.mean(flips)), 3))
    print("== PC25 : risque-couverture au holdout")
    for h, g in f.groupby("horizon"):
        for col in ("brut", "platt", "groupe"):
            r = risk_coverage(g[col], g["up"])
            conf = np.abs(g[col] - 0.5)
            top = (conf >= conf.quantile(0.8)).to_numpy()
            hit = ((g[col] >= 0.5) == (g["up"] >= 0.5)).to_numpy().astype(float)
            m, lo, hi = block_ci(hit[top] - g["up"].to_numpy()[top], g["ts"].to_numpy()[top], int(h))
            print(h, col, "justesse", np.round(r["accuracy"], 3), "toujours hausse", np.round(r["always_up"], 3), "aurc", round(r["aurc"], 4), "hasard",
                  round(r["aurc_random"], 4), f"| 20 % les plus sûrs - toujours hausse {m:+.3f} [{lo:+.3f} ; {hi:+.3f}]", flush=True)


class _Fixed:
    """Classifieur factice : rend les probabilités déjà stockées, pour réutiliser `TemperatureCalibrated` tel quel."""

    classes_ = np.arange(4)

    def predict_proba(self, X):
        return np.asarray(X)


def classes(folder: Path) -> None:
    rows = []
    for (t, h), g in load(folder, "classes").groupby(["trial", "horizon"]):
        h = int(h)
        P, y = g[[f"p_cls{k}" for k in range(4)]].to_numpy(), g["y_true"].to_numpy().astype(int)
        cut = len(g) // 2
        fit, end = slice(0, cut - h), slice(cut, None)
        if cut - h < 60 or len(np.unique(y[fit])) < 4:
            continue
        freq = np.bincount(y[fit], minlength=4) / (cut - h)
        q = {"brut": P[end], "base": np.tile(freq, (len(g) - cut, 1)), "temperature": TemperatureCalibrated(_Fixed()).fit(P[fit], y[fit]).predict_proba(P[end]),
             "dirichlet": DirichletMap(gap=h).fit(P[fit], y[fit]).predict(P[end])}
        rows.append({"trial": t, "h": h} | {f"log_{k}": multiclass_log_loss(y[end], v) for k, v in q.items()}
                    | {f"rps_{k}": ranked_probability_score(y[end], v) for k, v in q.items()})
    f = pd.DataFrame(rows).astype({f"{s}_{k}": float for s in ("log", "rps") for k in ("brut", "base", "temperature", "dirichlet")})
    print("== PC4 : ajusté sur la première moitié du holdout, jugé sur la seconde\n", f.groupby("h").mean().drop(columns="trial").T.round(4), "\nn", f.groupby("h").size().to_dict())
    rng = np.random.default_rng(0)
    for s in ("log", "rps"):
        for ref in ("brut", "temperature", "base"):
            d = (f[f"{s}_dirichlet"] - f[f"{s}_{ref}"]).to_numpy()
            ci = np.quantile(d[rng.integers(0, len(d), (REPS, len(d)))].mean(axis=1), [0.025, 0.975])
            print(s, "dirichlet -", ref, f"{d.mean():+.4f} [{ci[0]:+.4f} ; {ci[1]:+.4f}] (séries tirées), gagne {np.mean(d < 0):.2f}")


def combinaison(folder: Path) -> None:
    out, dormant = [], []
    for (asset, h), g in load(folder, "multi").groupby(["asset", "horizon"]):
        h = int(h)
        P = g.pivot_table(index=["split", "ts"], columns="trial", values="p_up", aggfunc="last")
        y = g.groupby(["split", "ts"])["up"].last()
        frames = {}
        for s in ("test", "holdout"):
            block = P.xs(s, level="split").sort_index()
            frames[s] = (block, y.xs(s, level="split").reindex(block.index))
        # PC13 : toutes les dates, un modèle absent dort
        tail, ytail = frames["test"][0].iloc[-750:], frames["test"][1].iloc[-750:]
        full, yfull = pd.concat([tail.iloc[:-h], frames["holdout"][0]]), pd.concat([ytail.iloc[:-h], frames["holdout"][1]])
        w = hedge_weights((full.to_numpy() - yfull.to_numpy()[:, None]) ** 2, h, eta=0.5)
        start, V = len(tail) - h, full.to_numpy()
        dormant.append(pd.DataFrame({"ts": full.index[start:], "trial": asset, "horizon": h, "up": yfull.to_numpy()[start:],
                                     "dormants": (w * np.nan_to_num(V)).sum(axis=1)[start:], "presents": np.nanmean(V, axis=1)[start:],
                                     "absent": np.isnan(V).mean(axis=1)[start:]}))
        A, B = frames["test"][0].dropna(), frames["holdout"][0].dropna()
        if len(A) < 300 + h or len(B) < 60 or A.shape[1] < 3:
            continue
        A = A.iloc[:-h]
        ya, yb = frames["test"][1].reindex(A.index).to_numpy(), frames["holdout"][1].reindex(B.index).to_numpy()
        a, b = A.to_numpy(), B.to_numpy()
        r = pd.DataFrame({"ts": B.index, "trial": asset, "horizon": h, "up": yb, "moyenne": b.mean(axis=1), "log_pool": log_pool(b)})
        r["un_modele"] = b[:, int(np.random.default_rng(len(out)).integers(b.shape[1]))]
        r["meilleur_passe"] = b[:, int(brier(a, ya[:, None]).mean(axis=0).argmin())]
        r["poids_optimaux"], (ws, s) = b @ brier_weights(a, ya), shrunk_weights(a, ya, gap=h)
        r["retrecie"], r["s"] = b @ ws, s
        platt = PlattMap().fit(a.mean(axis=1), ya)
        r["moyenne_platt"], r["blp"] = platt.predict(b.mean(axis=1)), BetaLinearPool().fit(a, ya).predict(b)
        ext = ExtremizedPool().fit(a, ya)
        r["extremisee"], r["a"], r["base"] = ext.predict(b), ext.a_, ya.mean()
        cal = [PlattMap().fit(a[:, j], ya) for j in range(a.shape[1])]
        ca, cb = (np.column_stack([m.predict(x[:, j]) for j, m in enumerate(cal)]) for x in (a, b))
        r["platt_moyenne"], r["platt_log_pool"], r["platt_blp"] = cb.mean(axis=1), log_pool(cb), BetaLinearPool().fit(ca, ya).predict(cb)
        seq, yseq = np.vstack([a[-750:], b]), np.r_[ya[-750:], yb]
        L, k = brier(seq, yseq[:, None]), len(yb)
        forget = choose_forget(a[-750:], ya[-750:], h, start=50)
        r["oubli"] = forget
        for name, ww in (("hedge", hedge_weights(L, h)), ("adahedge", adahedge_weights(L, h)), ("oubli_exp", discounted_weights(L, h, forget))):
            r[name] = (ww * seq).sum(axis=1)[-k:]
        out.append(r)
    f = pd.concat(out, ignore_index=True)
    per = f.groupby(["trial", "horizon"]).first()
    print("paires", len(per), "| PC14 s moyen", per["s"].mean().round(2), "| PC16 a médian", per.groupby("horizon")["a"].median().round(2).to_dict(),
          "| PC15 oubli", per["oubli"].value_counts().to_dict())
    raw = ["un_modele", "meilleur_passe", "log_pool", "poids_optimaux", "retrecie", "hedge", "adahedge", "oubli_exp", "moyenne_platt", "blp", "extremisee"]
    levels(f, ["moyenne", *raw, "platt_moyenne", "platt_log_pool", "platt_blp", "base"])
    print("== PC10, PC11, PC12, PC14, PC15, PC16 contre la moyenne simple")
    compare(f, [(m, "moyenne") for m in raw])
    print("== contre la moyenne recalibrée, puis entrées recalibrées")
    compare(f, [("blp", "moyenne_platt"), ("extremisee", "moyenne_platt"), ("platt_log_pool", "platt_moyenne"), ("platt_blp", "platt_moyenne"),
                ("platt_moyenne", "moyenne_platt"), ("platt_moyenne", "base")])
    d = pd.concat(dormant, ignore_index=True)
    print("== PC13 : part de modèles absents par date", round(float(d["absent"].mean()), 3), "; dates avec au moins un absent", round(float((d["absent"] > 0).mean()), 3))
    compare(d, [("dormants", "presents")])
    if (d["absent"] > 0).any():
        compare(d[d["absent"] > 0], [("dormants", "presents")])


def horizons(folder: Path) -> None:
    panel, out = load(folder, "panel"), []
    for asset, g in panel.groupby("asset"):
        P = g.pivot_table(index=["split", "ts"], columns="horizon", values="p_up", aggfunc="last").reindex(columns=[1, 5, 20]).dropna()
        for h in (5, 20):
            y = g[g["horizon"] == h].groupby(["split", "ts"])["up"].last()
            order = [h, *[c for c in (1, 5, 20) if c != h]]
            q = P[order].join(y).dropna()
            if not {"test", "holdout"} <= set(q.index.get_level_values(0)):
                continue
            a, b = q.xs("test").iloc[:-h], q.xs("holdout")
            if len(a) < 300 or len(b) < 60:
                continue
            fit = HorizonCombiner().fit(a[order].to_numpy(), a["up"])
            out.append(pd.DataFrame({"ts": b.index, "trial": asset, "horizon": h, "up": b["up"].to_numpy(), "brut": b[h].to_numpy(),
                                     "platt": PlattMap().fit(a[h], a["up"]).predict(b[h]), "combine": fit.predict(b[order].to_numpy()), "base": a["up"].mean()}))
    f = pd.concat(out, ignore_index=True)
    print("== PC17 : les autres horizons aident-ils ?", f.groupby("horizon")["trial"].nunique().to_dict())
    compare(f, [("combine", "platt"), ("combine", "brut"), ("combine", "base")])


def indice(folder: Path) -> None:
    from scipy.optimize import nnls
    from sklearn.covariance import LedoitWolf

    panel, prices, out = load(folder, "index"), closes(folder), []
    for (symbol, h), g in panel.groupby(["index_symbol", "horizon"]):
        h = int(h)
        # chaque modèle a ses propres dates de holdout : tout ce qui précède le holdout de l'INDICE sert à ajuster, la suite juge
        P = g.sort_values("ts").pivot_table(index="ts", columns="asset", values="p_up", aggfunc="last")
        up = g.pivot_table(index="ts", columns="asset", values="up", aggfunc="last")
        own = g[g["asset"] == symbol]
        if own.empty:
            print(symbol, h, "indice absent")
            continue
        judged = own.loc[own["split"] == "holdout", "ts"]
        before = own.loc[own["ts"] < judged.min(), "ts"].iloc[-1000:]
        names = [c for c in P.columns if P[c].reindex(judged).notna().mean() > 0.9 and P[c].reindex(before).notna().mean() > 0.9]
        parts = [c for c in names if c != symbol]
        A, B = P[names].reindex(before).dropna().iloc[:-h], P[names].reindex(judged).dropna()
        logp = pd.DataFrame({c: np.log(prices[c]) for c in names}).ffill(limit=3)
        fwd = (logp.shift(-h) - logp)
        sigma = logp.diff().rolling(60).std() * np.sqrt(h)
        R, S0 = fwd.reindex(A.index), sigma.reindex(A.index)
        ok = (R.notna() & S0.notna()).all(axis=1)
        R, S0, A = R[ok], S0[ok], A[ok]
        w, _ = nnls(R[parts].to_numpy(), R[symbol].to_numpy())
        r2 = 1 - np.var(R[symbol] - R[parts] @ w) / np.var(R[symbol])
        ca = pd.DataFrame({c: PlattMap().fit(A[c], up[c].reindex(A.index)).predict(A[c]) for c in names}, index=A.index)
        cb = pd.DataFrame({c: PlattMap().fit(A[c], up[c].reindex(A.index)).predict(B[c]) for c in names}, index=B.index)
        W = LedoitWolf().fit((R - drift_from_probability(ca, S0)).to_numpy()).covariance_
        order = [names.index(symbol), *[names.index(c) for c in parts]]
        SB = sigma.reindex(B.index).ffill()
        base = drift_from_probability(cb, SB)[:, order]
        rec = mint(base, np.vstack([w, np.eye(len(parts))]), W[np.ix_(order, order)] + 1e-10 * np.eye(len(names)))
        q = probability_from_drift(rec, SB.to_numpy()[:, order])
        print(symbol, h, "composants", len(parts), "R² de la somme", round(float(r2), 3), "dates", len(B))
        for j, i in enumerate(order):
            out.append(pd.DataFrame({"ts": B.index, "trial": f"{symbol}{names[i]}", "indice": j == 0, "horizon": h, "up": up[names[i]].reindex(B.index).to_numpy(),
                                     "platt": cb[names[i]].to_numpy(), "mint": q[:, j]}))
    f = pd.concat(out, ignore_index=True).dropna()
    print("== PC18 : indices puis composants")
    for flag in (True, False):
        compare(f[f["indice"] == flag], [("mint", "platt")])


def conforme(folder: Path) -> None:
    rows, alpha = [], 0.2
    for (t, h), g in load(folder, "panel").groupby(["trial", "horizon"]):
        h = int(h)
        g = g[g["split"] != "live"]
        g = pd.concat([g[g["split"] == "test"].iloc[-600:], g[g["split"] == "holdout"]])
        p, y, m = g["p_up"].to_numpy(), g["up"].to_numpy(), (g["split"] == "holdout").to_numpy()
        s = np.where(y == 1, 1 - p, p)
        methods = {"split_sans_delai": split_thresholds(s, alpha), "split": split_thresholds(s, alpha, horizon=h), "aci": adaptive_thresholds(s, alpha, horizon=h),
                   "aci_0.05": adaptive_thresholds(s, alpha, gamma=0.05, horizon=h), "pid": pid_thresholds(s, alpha, horizon=h)}
        for name, q in methods.items():
            up, down = 1 - p[m] <= q[m], p[m] <= q[m]
            one = up ^ down
            z = summary(s[m], q[m])
            rows.append({"h": h, "methode": name, "couverture": z["coverage"], "ecart_abs": abs(z["coverage"] - 0.8), "pire_bloc": z["worst_block"],
                         "un_sens": one.mean(), "vide": (~up & ~down).mean(), "justesse": (up == (y[m] == 1))[one].mean() if one.any() else np.nan,
                         "toujours_hausse": y[m][one].mean() if one.any() else np.nan})
    print("== PC19 / PC21 : direction, 80 % visés, jugé au holdout (moyenne des séries)")
    f = pd.DataFrame(rows)
    print(f.groupby(["h", "methode"]).mean().round(3).to_string())
    rng, w = np.random.default_rng(0), f.assign(serie=f.groupby(["h", "methode"]).cumcount()).pivot(index=["h", "serie"], columns="methode", values="ecart_abs")
    for a, b in (("aci", "split"), ("pid", "split"), ("pid", "aci")):
        for h, x in (w[a] - w[b]).groupby("h"):
            v = x.to_numpy()
            ci = np.quantile(v[rng.integers(0, len(v), (REPS, len(v)))].mean(axis=1), [0.025, 0.975])
            print(f"h={h} |couverture - 80 %|, {a} - {b} : {v.mean():+.3f} [{ci[0]:+.3f} ; {ci[1]:+.3f}] (séries tirées)")


def densite(folder: Path) -> None:
    """Objectif « valeur exacte » : aucune valeur prévue n'est stockée au holdout. On rejoue donc ses deux bandes sur les cours, avec une
    prévision ponctuelle nulle (référence de `value_metrics`) : largeur constante, et quantiles conditionnels LightGBM."""
    from lightgbm import LGBMRegressor

    prices = closes(folder)
    names = sorted(pd.read_parquet(folder / "panel.parquet", columns=["asset"])["asset"].unique())[::3]
    rows, tests, tails, alpha = [], [], [], 0.2
    for asset in names:
        close = prices[asset]
        lp = np.log(close.where(close > 0)).dropna()
        d = lp.diff()
        X = pd.DataFrame({f"v{w}": d.rolling(w).std() for w in (5, 20, 60)} | {"abs": d.abs(), "r20": lp.diff(20)})
        for h in (1, 5, 20):
            f = X.assign(r=lp.shift(-h) - lp, sig=X["v20"] * np.sqrt(h)).replace([np.inf, -np.inf], np.nan).dropna()
            f = f[f["sig"] > 0].iloc[-3500:]
            if len(f) < 2000:
                continue
            n = len(f)
            tr, tail = f.iloc[:n - 1000 - h], f.iloc[n - 1000:]             # quantiles ajustés avant les 1 000 dernières lignes ; 500 calibrent, 500 jugent
            y, sig = tail["r"].to_numpy(), tail["sig"].to_numpy()
            past = tr["r"].to_numpy()[-1000:]
            q = [LGBMRegressor(objective="quantile", alpha=a, n_estimators=150, num_leaves=7, min_child_samples=50, learning_rate=0.05, verbose=-1,
                               n_jobs=2).fit(tr[X.columns], tr["r"]).predict(tail[X.columns]) for a in (alpha / 2, 1 - alpha / 2)]
            lo, hi = np.minimum(*q), np.maximum(*q)
            c = np.quantile(past, [alpha / 2, 1 - alpha / 2])
            flat = (np.full(1000, c[0]), np.full(1000, c[1]))
            z = np.quantile((tr["r"] / tr["sig"]).to_numpy()[-1000:], [alpha / 2, 1 - alpha / 2])
            bands = {"constante (actuelle)": flat, "constante + conforme": cqr_intervals(y, *flat, alpha, horizon=h), "quantile (actuelle)": (lo, hi),
                     "CQR": cqr_intervals(y, lo, hi, alpha, horizon=h), "CQR adaptatif": cqr_intervals(y, lo, hi, alpha, horizon=h, gamma=0.01),
                     "CQR à l'échelle": cqr_intervals(y, lo, hi, alpha, horizon=h, scale=sig),
                     "volatilité + conforme": cqr_intervals(y, z[0] * sig, z[1] * sig, alpha, horizon=h, scale=sig)}
            e, unit = slice(500, None), np.std(past)
            wild = sig[e] > np.quantile(sig[e], 0.8)
            for name, (a, b) in bands.items():
                inside = (y[e] >= a[e]) & (y[e] <= b[e])
                rows.append({"h": h, "bande": name, "couverture": inside.mean(), "ecart_abs": abs(inside.mean() - 0.8), "couv_agitee": inside[wild].mean(),
                             "largeur": np.mean(b[e] - a[e]) / unit, "winkler": interval_score(y[e], a[e], b[e], alpha).mean() / unit})
            zres = (tr["r"] / tr["sig"]).to_numpy()[-1000:]
            pit = {"constante": pit_from_sample(y[e], np.zeros(500), past), "volatilité": pit_from_sample(y[e] / sig[e], np.zeros(500), zres)}
            for name, u in pit.items():
                tests.append({"h": h, "densite": name, "berkowitz": berkowitz_test(u)["p_value"] < 0.05, "knuppel": knuppel_test(u, h)["p_value"] < 0.05})
            low, high = np.quantile(past, [0.05, 0.95])
            zero = np.zeros(500)
            full_c, tail_c = crps_sample(y[e], zero, past).mean(), tail_crps(y[e], zero, past, low, high).mean()
            full_v = np.mean([crps_sample([v], [0.0], zres * s)[0] for v, s in zip(y[e], sig[e], strict=True)])
            tail_v = np.mean([tail_crps([v], [0.0], zres * s, low, high)[0] for v, s in zip(y[e], sig[e], strict=True)])
            tails.append({"h": h, "gain_crps": 1 - full_v / full_c, "gain_queue": 1 - tail_v / tail_c, "gagnant_change": (full_v < full_c) != (tail_v < tail_c)})
    r = pd.DataFrame(rows)
    print("== PC20 : bandes à 80 %, 500 dernières lignes,", len(names), "actifs\n", r.groupby(["h", "bande"]).mean().round(3).to_string())
    rng = np.random.default_rng(0)
    w = r.assign(serie=r.groupby(["h", "bande"]).cumcount()).pivot(index=["h", "serie"], columns="bande", values="winkler")
    for a, b in (("CQR", "constante (actuelle)"), ("CQR", "quantile (actuelle)"), ("CQR à l'échelle", "CQR"), ("volatilité + conforme", "CQR"),
                 ("volatilité + conforme", "constante (actuelle)")):
        for h, x in (w[a] / w[b] - 1).groupby("h"):
            v = x.to_numpy()
            ci = np.quantile(v[rng.integers(0, len(v), (REPS, len(v)))].mean(axis=1), [0.025, 0.975])
            print(f"h={h} Winkler {a} / {b} : {v.mean():+.3f} [{ci[0]:+.3f} ; {ci[1]:+.3f}] (actifs tirés)")
    print("== PC22 : part des actifs où la densité est rejetée à 5 %\n", pd.DataFrame(tests).groupby(["h", "densite"]).mean().round(2).to_string())
    print("== PC23 : gain de la densité à volatilité variable, CRPS entier et queues à 5 %\n", pd.DataFrame(tails).groupby("h").mean().round(3).to_string())


if __name__ == "__main__":
    globals()[sys.argv[2]](Path(sys.argv[1]))
