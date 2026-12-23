"""Vue « classe d'actifs » : pour chaque cible d'une classe, ce que l'application sait déjà d'elle -- profondeur d'historique,
modèles directionnels et alpha entraînés (panneau du meilleur modèle -- AUC de direction, puis Brier, ADR 0023 -- jamais un score
suspect), champions, dernier run.

Une seule lecture de `run` pour toute la page (`tracking/db.py::list_all_runs`, requêtes groupées) : le coût ne dépend pas du
nombre de cibles affichées, une classe de 320 actions se rend aussi vite qu'une classe de 6 cryptos.
"""
from __future__ import annotations

import html
import sqlite3
from datetime import date

from patrick.config import asset_classes
from patrick.config.target_label import split_run_label
from patrick.data.store import DataStore
from patrick.tracking import data_health
from patrick.tracking import db as trackdb
from patrick.validation import metric_panel


def model_stats_by_asset(conn: sqlite3.Connection, runs: list[dict] | None = None) -> dict[str, dict]:
    """`{actif: {directional: {...}, alpha: {...}, champions: [horizons], suspects: n}}` sur tous les runs non archivés.
    `runs` : `list_all_runs` déjà lu par l'appelant (chaque lecture parse le `config_json` de tous les runs)."""
    champions: dict[str, set[int]] = {}
    for target, horizon in conn.execute("SELECT target, horizon FROM champion"):
        champions.setdefault(split_run_label(target)[0], set()).add(int(horizon))
    stats: dict[str, dict] = {}
    for run in (trackdb.list_all_runs(conn, with_balance=False) if runs is None else runs):
        asset, kind, _bench = split_run_label(html.unescape(run["target"] or ""))
        entry = stats.setdefault(asset, {
            "directional": {"n": 0, "n_done": 0, "best": None, "best_run": None, "last": None},
            "alpha": {"n": 0, "n_done": 0, "best": None, "best_run": None, "last": None},
            "value": {"n": 0, "n_done": 0, "best": None, "best_run": None, "last": None},
            "champions": sorted(champions.get(asset, ())), "suspects": 0})
        # valeur exacte (`__val`) : sa propre colonne, classée sur son panneau (IC puis R²) ; elle ne se mêle plus à la direction
        is_value = run.get("kind") == "value" or html.unescape(run["target"] or "").endswith("__val")
        side = entry["value" if is_value else "alpha" if kind == "alpha" else "directional"]
        side["n"] += 1
        if run["started_at"] and (side["last"] is None or run["started_at"] > side["last"]):
            side["last"] = run["started_at"]
        if run["status"] != "done":
            continue
        side["n_done"] += 1
        if run.get("suspect"):
            entry["suspects"] += 1
            continue                      # un score impossible n'est jamais « le meilleur »
        panel = run.get("value_panel") if is_value else run.get("panel")
        rank = metric_panel.value_rank_key if is_value else metric_panel.rank_key
        if metric_panel.has_any(panel) and (side["best"] is None or rank(panel) < rank(side["best"])):
            side["best"], side["best_run"] = panel, run["run_id"]
        if metric_panel.has_any(panel) and run.get("horizon") is not None:         # AM26 : le meilleur de CHAQUE horizon, seul comparable d'un actif à l'autre
            per_h, h = side.setdefault("by_horizon", {}), int(run["horizon"])
            if h not in per_h or rank(panel) < rank(per_h[h]["panel"]):
                per_h[h] = {"panel": panel, "run_id": run["run_id"]}
    return stats


def common_horizon(sides: list[dict]) -> int | None:
    """AM26 (lot J, 2026-12-23) : l'horizon auquel comparer des actifs entre eux, celui que le plus d'entre eux ont entraîné (à égalité, le plus
    court). Le meilleur score « tous horizons confondus » comparait une prévision à un jour avec une prévision à un an."""
    counts: dict[int, int] = {}
    for side in sides:
        for h in side.get("by_horizon") or {}:
            counts[h] = counts.get(h, 0) + 1
    return min(counts, key=lambda h: (-counts[h], h)) if counts else None


def _at_horizon(side: dict, horizon: int | None) -> tuple[dict | None, str | None]:
    """`(panneau, run)` du côté à cet horizon ; un résumé d'avant le lot J (sans `by_horizon`) garde l'ancien meilleur."""
    if horizon is None or "by_horizon" not in side:
        return side.get("best"), side.get("best_run")
    found = side["by_horizon"].get(horizon) or {}
    return found.get("panel"), found.get("run_id")


def class_page(conn: sqlite3.Connection, class_key: str, all_groups: dict[str, list[tuple[str, str]]],
               min_years: int, store: DataStore | None = None, today: date | None = None,
               stats: dict[str, dict] | None = None) -> dict:
    """Données de la page d'une classe : un bloc par groupe, une ligne par cible, et les compteurs d'en-tête.
    `stats` : `model_stats_by_asset` déjà calculé (la synthèse l'agrège une seule fois pour toutes les classes)."""
    cls = asset_classes.BY_KEY[class_key]
    wanted = {g: all_groups[g] for g in cls.groups if g in all_groups}
    history = {r["symbol"]: r for r in data_health.history_table(wanted, min_years, store, today)}
    stats = model_stats_by_asset(conn) if stats is None else stats
    symbols = [symbol for items in wanted.values() for symbol, _label in items]
    ref = {kind: common_horizon([(stats.get(s) or {}).get(kind, {}) for s in symbols]) for kind in ("directional", "alpha")}
    groups = []
    kpi = {"ref_horizon": ref["directional"], "ref_horizon_alpha": ref["alpha"],
           "n_targets": 0, "n_trained": 0, "n_alpha": 0, "n_champions": 0, "n_short": 0, "n_suspect": 0}
    for group, items in wanted.items():
        rows = []
        for symbol, label in items:
            h = history[symbol]
            s = stats.get(symbol)
            directional = (s or {}).get("directional", {})
            alpha = (s or {}).get("alpha", {})
            panel, best_run = _at_horizon(directional, ref["directional"])
            row = {"symbol": symbol, "label": label, "group": group, "first": h["first"], "years": h["years"],
                   "history": h["status"], "history_source": h["source"],
                   "n_dir": directional.get("n_done", 0), "n_dir_running": directional.get("n", 0) - directional.get("n_done", 0),
                   "panel": panel, "best_run": best_run,
                   "n_alpha": alpha.get("n_done", 0), "alpha_panel": _at_horizon(alpha, ref["alpha"])[0],
                   "champions": (s or {}).get("champions", []), "suspects": (s or {}).get("suspects", 0),
                   "last": max(filter(None, [directional.get("last"), alpha.get("last")]), default=None)}
            rows.append(row)
            kpi["n_targets"] += 1
            kpi["n_trained"] += int(row["n_dir"] > 0)
            kpi["n_alpha"] += int(row["n_alpha"] > 0)
            kpi["n_champions"] += int(bool(row["champions"]))
            kpi["n_short"] += int(row["history"] == "short")
            kpi["n_suspect"] += int(row["suspects"] > 0)
        groups.append({"group": group, "rows": rows})
    return {"class": cls, "groups": groups, "kpi": kpi}


def all_classes_summary(conn: sqlite3.Connection, all_groups: dict[str, list[tuple[str, str]]], min_years: int,
                        store: DataStore | None = None, runs: list[dict] | None = None) -> list[dict]:
    """Une ligne par classe d'actifs (compteurs de `class_page`) : le tableau « par classe » de la synthèse."""
    stats = model_stats_by_asset(conn, runs)
    out = []
    for cls in asset_classes.ASSET_CLASSES:
        page = class_page(conn, cls.key, all_groups, min_years, store, stats=stats)
        out.append({"key": cls.key, "url": cls.url, **page["kpi"]})
    return out


def shrink_auc(items: list[dict]) -> dict:
    """QT20 (lot J, 2026-12-23) : AUC rétrécies vers la moyenne de leur groupe (même classe, même horizon).

    L'AUC d'un actif sur un contrôle final court mélange son talent et sa chance ; la meilleure d'une liste de 300 est surtout chanceuse. Bayes
    empirique (loi normale) : `retrecie = w · AUC + (1 - w) · moyenne`, `w = tau² / (tau² + erreur-type²)`, `tau` étant la dispersion qui reste
    entre actifs une fois l'erreur d'échantillonnage retirée (DerSimonian et Laird). `items` : `[{key, auc, se}]`. Rend `{mean, tau, items}`,
    chaque élément avec `shrunk` et `weight`. Les actifs partagent les mêmes dates : la moyenne du groupe garde la chance COMMUNE de la période."""
    ok = [i for i in items if i.get("auc") is not None and i.get("se")]
    if len(ok) < 3:
        return {"mean": None, "tau": None, "items": [{**i, "shrunk": None, "weight": None} for i in items]}
    w = [1 / i["se"] ** 2 for i in ok]
    fixed = sum(a * i["auc"] for a, i in zip(w, ok, strict=True)) / sum(w)
    q = sum(a * (i["auc"] - fixed) ** 2 for a, i in zip(w, ok, strict=True))
    tau2 = max(0.0, (q - (len(ok) - 1)) / (sum(w) - sum(a * a for a in w) / sum(w)))
    w2 = [1 / (i["se"] ** 2 + tau2) for i in ok]
    mean = sum(a * i["auc"] for a, i in zip(w2, ok, strict=True)) / sum(w2)
    out = []
    for i in items:
        if i.get("auc") is None or not i.get("se"):
            out.append({**i, "shrunk": None, "weight": None})
            continue
        weight = tau2 / (tau2 + i["se"] ** 2)
        out.append({**i, "shrunk": mean + weight * (i["auc"] - mean), "weight": weight})
    return {"mean": mean, "tau": tau2 ** 0.5, "items": out}
