"""Usage des séries, des features et des modèles : « qu'est-ce que mes modèles utilisent réellement ? ».

Deux sources, lues sans calcul de modèle :
- le **modèle final** de chaque run terminé (`*_meta.json` écrit à côté du modèle exporté : algorithme, nombre de features,
  noms des features retenues, pool d'origine) -- ce que le modèle utilise vraiment ;
- la **stabilité de sélection** (`feature_stability`) -- la fréquence à laquelle chaque feature a été retenue d'un fold à l'autre
  pendant le scan, y compris pour les runs dont le modèle a été élagué.

Une feature s'appelle `<série>_<transformation>` (`IDX_GSPC_ret_1d`, `XLV_arima_resid`) ou croise deux séries
(`IDX_GSPC_ret_1d__ratio__XLI`). On remonte à la série d'origine pour répondre aux deux questions utiles : quelles séries
reviennent le plus, lesquelles ne servent jamais.

Un modèle au score impossible (`validation/suspicion.py`) est écarté des comptes : ses features sont celles qui ont fuité,
les compter ferait passer une fuite pour un signal.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import stat
from collections import Counter, defaultdict
from pathlib import Path

from patrick.config.target_label import split_run_label
from patrick.core import paths
from patrick.data.sources.yfinance_source import clean_symbol
from patrick.tracking import db as trackdb
from patrick.validation import metric_panel, suspicion

logger = logging.getLogger("patrick.usage")

_OPERATORS = re.compile(r"__(?:prod|ratio|sum|minus|zrel)__")
ARTIFACT_BASE_ENV = "PATRICK_ARTIFACT_BASE"

# (famille, motif sur ce qui suit le nom de la série). Ordre = priorité.
_FAMILIES: list[tuple[str, re.Pattern]] = [
    ("volatility_model", re.compile(r"^(egarch_vol|gjr_vol|aparch_vol|har_vol|kalman\w*|hmm\w*|heston\w*|vrp\w*|particle_vol|ar_resid|ma_resid|arma_resid|arima_resid)$")),
    ("long_cycle", re.compile(r"^lc_\w+$")),
    ("spike", re.compile(r"^(hurst\w*|semivar\w*|skew\w*|kurt\w*|jump\w*|spike\w*)$")),
    ("technical", re.compile(r"^(ret_\w+|zscore_\w+|rsi_\w+|macd\w*|bb_\w+|vs_ma\w*|ma_\w+|vol_\w+|pk_\w+|gk_\w+|rs_\w+|yz_\w+|roc_\w+|atr_\w+)$")),
    ("optional", re.compile(r"^mx_\w+$")),              # familles sur option (QT26 à QT33)
    ("macro", re.compile(r"^(lag\d+|level|chg\w*|yoy\w*|mom\w*|diff\w*)$")),
]
FAMILY_ORDER = ("technical", "volatility_model", "long_cycle", "spike", "optional", "macro", "interaction", "other")


def artifact_roots() -> list[Path]:
    """Dossiers où chercher les fichiers d'un run : `artifact_path` est relatif au dossier de travail du worker (`patrick/`)."""
    roots = []
    env = os.environ.get(ARTIFACT_BASE_ENV)
    if env:
        roots.append(Path(env))
    here = Path(__file__).resolve()
    roots += [Path.cwd(), here.parents[2], here.parents[3] / "patrick", paths.home_dir()]
    try:
        roots.append(paths.models_dir())
    except paths.DataRootUnavailable:               # disque de données absent : le modèle « n'est pas sur ce PC »
        pass
    return list(dict.fromkeys(roots))


def find_model(artifact_path: str | None, roots: list[Path] | None = None) -> Path | None:
    """Le fichier de modèle d'un essai sur ce PC, ou None. `roots` : `artifact_roots()`, à calculer une fois pour toute une liste."""
    if not artifact_path:
        return None
    rel = Path(artifact_path.replace("\\", "/"))
    if rel.is_absolute():
        return rel if rel.is_file() else None
    return next((root / rel for root in (artifact_roots() if roots is None else roots) if (root / rel).is_file()), None)


_META_FIELDS = ("algo", "sampler", "regime", "N", "feature_names")
_META: dict[str, tuple[tuple[int, int], dict]] = {}


def meta_store(conn: sqlite3.Connection) -> Path | None:
    """Où les fiches déjà lues sont gardées d'un démarrage à l'autre : à côté de la base (rien pour une base en mémoire)."""
    db_file = next((row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main"), "")
    return Path(db_file).parent / "views" / "usage-meta.json" if db_file else None


def _load_known(store: Path | None) -> dict[str, tuple[tuple[int, int], dict]]:
    """Les fiches gardées par `_save_known` ; un fichier absent ou abîmé se refait en relisant les fiches."""
    if store is None:
        return {}
    try:
        files = json.loads(store.read_text(encoding="utf-8"))["files"]
        return {path: ((int(mtime), int(size)), meta) for path, (mtime, size, meta) in files.items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("mémoire des fiches de modèles illisible, elle sera refaite : %s: %s", type(exc).__name__, exc)
        return {}


def _save_known(store: Path, known: dict[str, tuple[tuple[int, int], dict]]) -> None:
    """Remplacement atomique : deux calculs simultanés gardent chacun un fichier entier. Un échec ne coûte qu'une relecture."""
    tmp = store.with_name(f"{store.name}.{os.getpid()}.tmp")
    try:
        store.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"files": {path: [*stamp, meta] for path, (stamp, meta) in known.items()}}), encoding="utf-8")
        os.replace(tmp, store)
    except OSError as exc:
        logger.warning("mémoire des fiches de modèles non écrite : %s: %s", type(exc).__name__, exc)
        tmp.unlink(missing_ok=True)


def read_meta(artifact_path: str | None, roots: list[Path] | None = None, seen: set[str] | None = None) -> dict | None:
    """Les champs `_META_FIELDS` du `*_meta.json` du modèle exporté, ou None s'il a été élagué (modèle remplacé) ou n'est pas sur ce PC.

    Un fichier déjà lu par ce processus n'est relu que si sa date ou sa taille a changé : relire les 7 689 fichiers (57 Ko chacun, pour cinq champs)
    prenait l'essentiel des 154 s de la vue (22/12/2026). `roots` : `artifact_roots()`, à calculer une fois pour toute une liste (2,6 ms).
    `seen` reçoit le chemin de la fiche trouvée."""
    if not artifact_path or not artifact_path.endswith(".joblib"):
        return None
    rel = Path(artifact_path.replace("\\", "/")[: -len(".joblib")] + "_meta.json")
    for root in ([Path("")] if rel.is_absolute() else artifact_roots() if roots is None else roots):
        path = rel if rel.is_absolute() else root / rel
        try:
            info = path.stat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        stamp, known = (info.st_mtime_ns, info.st_size), _META.get(str(path))
        if known is None or known[0] != stamp:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            known = _META[str(path)] = (stamp, {k: raw[k] for k in _META_FIELDS if k in raw})
        if seen is not None:
            seen.add(str(path))
        return known[1]
    return None


def base_series(name: str, known: list[str]) -> str | None:
    """Série d'origine d'une feature simple : le plus long nom connu qui la préfixe (`IDX_GSPC_ret_1d` -> `IDX_GSPC`)."""
    for series in known:                                   # `known` est trié du plus long au plus court
        if name == series or name.startswith(series + "_"):
            return series
    return None


def feature_family(name: str, series: str | None) -> str:
    if _OPERATORS.search(name):
        return "interaction"
    if series is None:
        return "other"
    suffix = name[len(series) + 1:] if name != series else "level"
    for family, pattern in _FAMILIES:
        if pattern.match(suffix):
            return family
    return "other"


def feature_series(name: str, known: list[str]) -> list[str]:
    """Séries qui composent une feature (une, ou deux pour une interaction)."""
    out = []
    for part in _OPERATORS.split(name):
        s = base_series(part, known)
        if s and s not in out:
            out.append(s)
    return out


def _universe_series(config_json: str | None, asset: str) -> list[str]:
    """Séries d'origine d'un run, sous le nom qu'elles ont dans les features : tickers Yahoo nettoyés, libellés FRED, cible."""
    try:
        cfg = json.loads(config_json or "{}")
    except ValueError:
        cfg = {}
    uni = cfg.get("universe") or {}
    names = {clean_symbol(t) for t in uni.get("yf_tickers") or []} | set((uni.get("fred_series") or {}).keys())
    names.add(clean_symbol(asset))
    return sorted(names)


def final_models(conn: sqlite3.Connection) -> list[dict]:
    """Un enregistrement par run terminé : modèle final (méta si présent), scores d'en-tête, famille, champion, suspect."""
    runs = conn.execute(
        "SELECT r.run_id, r.target, r.horizon, r.started_at, t.trial_id, t.algo, t.sampler, t.regime, t.n_features, "
        "t.artifact_path, t.category, r.config_json FROM run r JOIN trial t ON t.run_id = r.run_id AND t.is_best = 1 "
        "WHERE r.status = 'done' AND r.is_archived = 0").fetchall()
    scores = trackdb.batch_best_metrics(conn, [r[0] for r in runs])
    champions = {row[0] for row in conn.execute("SELECT run_id FROM champion")}
    roots = artifact_roots()
    store, seen = meta_store(conn), set()
    kept = _load_known(store)
    for path, entry in kept.items():
        _META.setdefault(path, entry)
    out = []
    for run_id, target, horizon, started, trial_id, algo, sampler, regime, n_features, artifact, category, cfg_json in runs:
        asset, kind, benchmark = split_run_label(target)
        sc = scores.get(run_id, {})
        hold, test = sc.get("holdout", {}), sc.get("test", {})
        meta = read_meta(artifact, roots, seen)
        out.append({
            "run_id": run_id, "target": target, "asset": asset, "kind": kind, "benchmark": benchmark, "horizon": int(horizon),
            "started_at": started, "trial_id": trial_id, "algo": (meta or {}).get("algo", algo),
            "sampler": (meta or {}).get("sampler", sampler), "regime": (meta or {}).get("regime", regime),
            "n_features": (meta or {}).get("N", n_features), "category": category or "global",
            "features": list((meta or {}).get("feature_names") or []), "universe": _universe_series(cfg_json, asset),
            "has_meta": meta is not None, "champion": run_id in champions,
            "panel": metric_panel.panel(test), "holdout_panel": metric_panel.panel(hold),
            "suspect": suspicion.suspect_reason(hold) or suspicion.suspect_reason(test),
        })
    found = {path: _META[path] for path in seen if path in _META}
    if store is not None and found and found != kept:       # rien trouvé : disque des modèles absent, on garde ce qu'on savait
        _save_known(store, found)
    return out


def _mean(values) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def _better_model(panel: dict | None, best: dict | None) -> bool:
    """`panel` passe devant `best` selon l'ordre du panneau (AUC_dir, puis Brier_up : `metric_panel.rank_key`)."""
    return metric_panel.has_any(panel) and (best is None or metric_panel.rank_key(panel) < metric_panel.rank_key(best))


def group_models(models: list[dict], key) -> list[dict]:
    """Tableau par modalité (`key(model) -> str`) : effectif, moyenne de chaque mesure du panneau (ADR 0023), champions."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for m in models:
        groups[str(key(m))].append(m)
    rows = [{"key": k, "n": len(v), "panel": {pk: _mean(m["panel"].get(pk) for m in v) for pk in metric_panel.PANEL_KEYS},
             "champions": sum(1 for m in v if m["champion"])} for k, v in groups.items()]
    return sorted(rows, key=lambda r: (-r["n"], r["key"]))


def stability_by_feature(conn: sqlite3.Connection) -> dict[str, dict]:
    """`{feature: {n_runs, mean_freq, max_freq}}` : combien de runs ont retenu la feature pendant le scan, et à quelle fréquence."""
    return {name: {"n_runs": n, "mean_freq": mean, "max_freq": mx} for name, n, mean, mx in conn.execute(
        "SELECT feature, COUNT(*), AVG(selection_freq), MAX(selection_freq) FROM feature_stability GROUP BY feature")}


def analyse(conn: sqlite3.Connection) -> dict:
    """Vue d'ensemble de l'usage des modèles, séries et features (page `/analysis`)."""
    models = final_models(conn)
    sane = [m for m in models if not m["suspect"]]
    suspects = [m for m in models if m["suspect"]]
    with_features = [m for m in sane if m["features"]]

    feat: dict[str, dict] = {}
    series_use: dict[str, dict] = {}
    own_features: set[str] = set()
    for m in with_features:
        known = sorted(m["universe"], key=lambda x: (-len(x), x))
        for name in m["features"]:
            series = feature_series(name, known)
            rec = feat.setdefault(name, {"feature": name, "family": feature_family(name, series[0] if series else None),
                                         "series": series, "n_models": 0, "targets": set(), "best_panel": None, "best_run": None})
            rec["n_models"] += 1
            rec["targets"].add(m["asset"])
            if _better_model(m["panel"], rec["best_panel"]):
                rec["best_panel"], rec["best_run"] = m["panel"], m["run_id"]
            own = clean_symbol(m["asset"])
            for s in series:
                if s == own:                      # la cible elle-même n'est pas une série « explicative »
                    own_features.add(name)
                    continue
                u = series_use.setdefault(s, {"series": s, "n_models": 0, "features": set(), "targets": set(),
                                              "best_panel": None, "best_run": None})
                u["n_models"] += 1
                u["features"].add(name)
                u["targets"].add(m["asset"])
                if _better_model(m["panel"], u["best_panel"]):
                    u["best_panel"], u["best_run"] = m["panel"], m["run_id"]
    stability = stability_by_feature(conn)
    for name, rec in feat.items():
        rec["n_targets"] = len(rec.pop("targets"))
        st = stability.get(name) or {}
        rec["mean_freq"], rec["n_runs_stab"] = st.get("mean_freq"), st.get("n_runs")
    for u in series_use.values():
        u["n_features"] = len(u.pop("features"))
        u["n_targets"] = len(u.pop("targets"))
    pool_series = {s for m in with_features for s in m["universe"]}
    unused = sorted(pool_series - set(series_use))
    families = Counter(r["family"] for r in feat.values())
    features = sorted(feat.values(), key=lambda r: (-r["n_models"], -(r["mean_freq"] or 0), r["feature"]))
    series_rows = sorted(series_use.values(), key=lambda r: (-r["n_models"], -r["n_features"], r["series"]))
    single = [f for f in features if f["n_models"] == 1]
    least_used = sorted(single, key=lambda f: (f["mean_freq"] if f["mean_freq"] is not None else 0.0, f["feature"]))[:30]
    return {
        "n_models": len(models), "n_sane": len(sane), "n_suspect": len(suspects), "n_with_features": len(with_features),
        "n_champions": sum(1 for m in sane if m["champion"]),
        "panel_median": {pk: _median([m["panel"].get(pk) for m in sane]) for pk in metric_panel.PANEL_KEYS},
        "by_algo": group_models(sane, lambda m: m["algo"]),
        "by_sampler": group_models(sane, lambda m: m["sampler"]),
        "by_kind": group_models(sane, lambda m: m["kind"]),
        "by_horizon": sorted(group_models(sane, lambda m: m["horizon"]), key=lambda r: int(r["key"])),
        "by_n_features": sorted(group_models(sane, lambda m: m["n_features"]), key=lambda r: int(r["key"]) if str(r["key"]).isdigit() else 0),
        "by_regime": group_models(sane, lambda m: m["regime"]),
        "features": features, "least_used": least_used, "n_single": len(single), "series": series_rows, "unused_series": unused, "n_own_features": len(own_features),
        "families": [(f, families.get(f, 0)) for f in FAMILY_ORDER if families.get(f)],
        "n_features_distinct": len(features), "suspects": suspects,
        "models": sorted(sane, key=lambda m: (m["horizon"], metric_panel.rank_key(m["panel"]), m["run_id"])),
    }


def _median(values) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2
