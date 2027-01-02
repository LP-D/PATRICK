"""Page /rl et API /api/rl/* : cadrage, lancement et lecture des runs de reinforcement learning.

Un run RL est un job de la file commune (`job.config_json` avec `"kind": "rl"`, résultat dans `job.result_json`) : l'avancement, la pause,
l'arrêt et le téléchargement des fichiers passent par les routes génériques `/runs/{id}/status`, `/runs/{id}/results`,
`/runs/{id}/download/{artefact}` et `/api/jobs/{id}/...`. Ce module ajoute la page, le lancement (un job par cible) et la liste des runs RL.
"""
from __future__ import annotations

import contextlib
import json
import sqlite3

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import ValidationError

from patrick.config import defaults as D
from patrick.config import rl_profiles
from patrick.core.sequences import chunked
from patrick.rl import agents
from patrick.rl import partial as rl_partial
from patrick.rl import reading as rl_reading
from patrick.rl.config import RLRunConfig
from patrick.rl.history import (
    DELETED_PHASE,
    RL_JOB_FILTER,
    RL_JOB_SQL,
    is_deleted_rl_job,
)
from patrick.tracking import db as trackdb
from patrick.webapp import forms, forms_rl, run_manager
from patrick.webapp.rl_compare import dig
from patrick.webapp.sparks import thin

LIST_LIMIT = 30


def _deps_error() -> str | None:
    if agents.rl_available():
        return None
    try:
        agents.require_rl()
    except agents.RLUnavailableError as exc:
        return str(exc)
    return None


def field_groups() -> list[dict]:
    """Champs `rl_<réglage>` du formulaire, par bloc, avec leur type et leurs bornes (le gabarit n'en code aucun en dur)."""
    def spec(key: str) -> dict:
        default = D.DEFAULT_RL[key]
        if isinstance(default, bool):
            return {"key": key, "kind": "bool"}
        choices = {"action_space": D.RL_ACTION_SPACES, "reward": D.RL_REWARDS, "feature_selection": D.RL_FEATURE_SELECTION,
                   "algo": D.RL_ALGOS, "activation": D.RL_ACTIVATIONS, "device": ("auto", "cpu", "cuda"), "retrain": D.RL_RETRAIN}
        if key in choices:
            return {"key": key, "kind": "choice", "options": list(choices[key])}
        lo, hi = D.RL_BOUNDS[key]
        is_int = isinstance(default, int)
        return {"key": key, "kind": "int" if is_int else "float", "min": lo, "max": hi, "step": "1" if is_int else "any"}

    groups = (
        ("env", ("rebalance_every", "train_cost_mult", "n_levels", "max_leverage", "slippage_bps", "risk_aversion", "dsr_eta", "obs_lookback",
                 "include_position", "episode_length", "random_start")),
        ("features", ("max_features", "feature_selection")),
        ("policy", ("policy_layers", "policy_units", "activation")),
        ("learning", ("learning_rate", "gamma", "n_steps", "batch_size", "n_epochs", "ent_coef", "clip_range", "gae_lambda", "buffer_size",
                      "learning_starts", "train_freq", "target_update_interval", "exploration_fraction", "tau")),
        ("validation", ("val_frac", "gate", "min_train_frac", "retrain", "rolling_bars", "n_seeds", "bootstrap_samples")),
        ("compute", ("device", "threads")),
    )
    return [{"key": name, "fields": [spec(k) for k in keys]} for name, keys in groups]


# Terme du glossaire associé à chaque réglage (bouton « ? » à côté du champ) ; absent = pas de définition dédiée.
FIELD_TERMS: dict[str, str] = {
    "n_levels": "rl_action_space", "max_leverage": "rl_leverage", "slippage_bps": "rl_cost", "risk_aversion": "rl_risk_aversion",
    "dsr_eta": "rl_dsr_eta", "obs_lookback": "rl_obs_lookback", "episode_length": "rl_episode", "random_start": "rl_episode",
    "max_features": "rl_features", "feature_selection": "rl_features", "policy_layers": "rl_policy", "policy_units": "rl_policy",
    "learning_rate": "rl_learning_rate", "gamma": "rl_gamma", "n_steps": "rl_n_steps", "ent_coef": "rl_ent_coef",
    "clip_range": "rl_clip_range", "gae_lambda": "rl_gae_lambda", "buffer_size": "rl_buffer", "learning_starts": "rl_buffer",
    "train_freq": "rl_buffer", "target_update_interval": "rl_exploration", "exploration_fraction": "rl_exploration", "tau": "rl_exploration",
    "min_train_frac": "rl_walkforward", "retrain": "rl_retrain", "rolling_bars": "rl_retrain", "n_seeds": "rl_seeds",
    "bootstrap_samples": "rl_bootstrap", "turnover": "rl_turnover", "rebalance_every": "rl_rebalance", "train_cost_mult": "rl_rebalance",
    "val_frac": "rl_gate", "gate": "rl_gate",
}

# Réglages qui n'ont de sens que pour certains algorithmes : le formulaire masque les autres (`data-algos`).
ALGO_FIELDS: dict[str, tuple[str, ...]] = {
    "n_steps": ("PPO", "A2C"), "n_epochs": ("PPO",), "ent_coef": ("PPO", "A2C"), "clip_range": ("PPO",), "gae_lambda": ("PPO", "A2C"),
    "buffer_size": ("DQN", "SAC"), "learning_starts": ("DQN", "SAC"), "train_freq": ("DQN", "SAC"), "target_update_interval": ("DQN",),
    "exploration_fraction": ("DQN",), "tau": ("SAC",), "batch_size": ("PPO", "DQN", "SAC"),
}


def _with_reading(row: dict, fields: dict) -> dict:
    """Ligne de liste complétée par les chiffres de lecture (`rl.reading`) : moteur, verdict, croissance au-delà d'acheter-garder, part de
    l'agent, frais par an..., et les mesures de tête du résultat."""
    done = row["status"] == "done"
    shown = {k: (fields.get(k) if done else None) for k in ("sharpe", "sharpe_buy_hold", "total_return", "max_drawdown", "dsr")}
    return {**row, **shown, "oos_csv": fields.get("oos_csv") if done else None, **rl_reading.derive(fields if done else dict.fromkeys(rl_reading.FIELD_KEYS), row.get("target"), done=done)}


def _summary(job: dict) -> dict:
    """Une ligne de la liste des runs RL : nom, cible, algorithme, état et, si terminé, les chiffres de lecture."""
    try:
        config = json.loads(job["config_json"])
    except (TypeError, ValueError):
        config = {}
    row = {"run_id": job["job_id"], "name": config.get("name"), "target": (config.get("objective") or {}).get("target_symbol"),
           "algo": (config.get("rl") or {}).get("algo"), "status": job["status"], "created_at": job.get("created_at"),
           "started_at": job.get("started_at"), "finished_at": job.get("finished_at"), "error": job.get("error")}
    result = None
    if job["status"] == "done" and job.get("result_json"):
        try:
            result = json.loads(job["result_json"])
        except ValueError:
            result = None
    return _with_reading(row, rl_reading.from_result(result if isinstance(result, dict) else None))


def list_rl_jobs(limit: int | None = LIST_LIMIT) -> list[dict]:
    """Repli de `list_rl_history` : lit chaque résultat en entier (~130 Ko par run, 4 s sur la vraie base), donc tolère un résultat illisible."""
    conn = trackdb.connect(trackdb.default_db_path())
    try:
        rows = conn.execute("SELECT * FROM job WHERE config_json LIKE ? AND phase != ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                            (RL_JOB_FILTER, DELETED_PHASE, -1 if limit is None else limit)).fetchall()
        cols = [d[0] for d in conn.execute("SELECT * FROM job LIMIT 0").description]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [_summary(dict(zip(cols, r, strict=True))) for r in rows]


# Chiffres clés des runs RL terminés, déjà lus : `{(base, job_id, fin): valeurs}`. Le résultat d'un run terminé ne change plus ; un run relancé
# prend une autre date de fin, donc une autre clé. Vidé des runs disparus à chaque lecture.
_DONE_FIELDS: dict[tuple, tuple] = {}


def _done_fields(conn: sqlite3.Connection, db: str, done: list[tuple], *, prune: bool = True) -> dict[str, tuple]:
    """Les chiffres clés (`rl_reading.FIELD_KEYS`) des jobs terminés `(job_id, fin)` : seuls les nouveaux sont lus dans leur résultat.
    `prune` : oublie les runs absents de `done` ; faux pour une lecture partielle, qui viderait la mémoire de l'Historique."""
    keys = {job_id: (db, job_id, finished_at) for job_id, finished_at in done}
    missing = [job_id for job_id, key in keys.items() if key not in _DONE_FIELDS]
    for chunk in chunked(missing):
        for job_id, *values in conn.execute(f"SELECT job_id, {rl_reading.sql_columns()} FROM job WHERE job_id IN ({','.join('?' for _ in chunk)})", chunk):
            _DONE_FIELDS[keys[job_id]] = tuple(values)
    wanted = set(keys.values())
    for key in [k for k in list(_DONE_FIELDS) if prune and k not in wanted]:
        _DONE_FIELDS.pop(key, None)
    return {job_id: _DONE_FIELDS[key] for job_id, key in keys.items() if key in _DONE_FIELDS}


def list_rl_history(limit: int | None = None) -> list[dict]:
    """Les runs RL (`limit` : les plus récents ; tous par défaut, pour l'Historique), au format de `list_rl_jobs(None)` : la liste par l'index partiel `idx_job_rl`, puis les chiffres clés
    par `json_extract`, une seule fois par run terminé (`_done_fields`). Un résultat illisible fait échouer la requête : on retombe alors
    sur la lecture ligne à ligne, qui le tolère."""
    db = str(trackdb.default_db_path())
    conn = trackdb.connect(trackdb.default_db_path())
    try:
        rows = conn.execute(
            "SELECT job_id, status, created_at, started_at, finished_at, error, "
            "json_extract(config_json, '$.name'), json_extract(config_json, '$.objective.target_symbol'), json_extract(config_json, '$.rl.algo') "
            f"FROM job WHERE {RL_JOB_SQL} ORDER BY created_at DESC, rowid DESC LIMIT ?", (-1 if limit is None else limit,)).fetchall()
        fields = _done_fields(conn, db, [(r[0], r[4]) for r in rows if r[1] == "done"], prune=limit is None)
    except sqlite3.Error:
        rows = None
    finally:
        conn.close()
    if rows is None:
        return list_rl_jobs(limit)
    keys = ("run_id", "status", "created_at", "started_at", "finished_at", "error", "name", "target", "algo")
    out = []
    for row in rows:
        values = fields.get(row[0], (None,) * len(rl_reading.FIELD_KEYS))
        out.append(_with_reading(dict(zip(keys, row, strict=True)), dict(zip(rl_reading.FIELD_KEYS, values, strict=True))))
    return out


def recent_rl_runs() -> list[dict]:
    """Les derniers runs de la page /rl, avec ceux dont les fichiers ne sont pas sur ce PC (`files_missing`) : un accès disque par run, donc
    pas pour tout l'Historique."""
    return [{**{k: v for k, v in row.items() if k != "oos_csv"}, "files_missing": rl_reading.files_missing(row["oos_csv"])}
            for row in list_rl_history(LIST_LIMIT)]


EQUITY_TRAIL_POINTS = 48


def equity_trails(conn: sqlite3.Connection, job_ids: list[str], points: int = EQUITY_TRAIL_POINTS) -> dict[str, dict[str, list[float]]]:
    """VI15 : courbe de capital hors échantillon (stratégie, acheter-garder) des runs RL donnés, amincie pour la mini-courbe de
    l'Historique : `{job_id: {"strategy": [...], "buy_hold": [...]}}`. `json_extract` sur ces seuls jobs (jamais dans
    `list_rl_history`, qui lit tous les runs) ; un résultat illisible fait échouer la requête groupée : on relit alors job par job et
    celui-là est absent, comme un run sans courbes."""
    if not job_ids:
        return {}
    sql = ("SELECT job_id, json_extract(result_json, '$.curves.strategy'), json_extract(result_json, '$.curves.buy_hold') FROM job "
           "WHERE status = 'done' AND job_id IN ({})")
    try:
        rows = conn.execute(sql.format(",".join("?" for _ in job_ids)), job_ids).fetchall()
    except sqlite3.Error:
        rows = []
        for job_id in job_ids:
            with contextlib.suppress(sqlite3.Error):
                rows.extend(conn.execute(sql.format("?"), (job_id,)).fetchall())
    out = {}
    for job_id, strategy, buy_hold in rows:
        s, b = _thinned_numbers(strategy, points), _thinned_numbers(buy_hold, points)
        if s is not None:
            out[job_id] = {"strategy": s, "buy_hold": b if b is not None and _array_len(buy_hold) == _array_len(strategy) else None}
    return out


def _array_len(text: str | None) -> int:
    return text.count(",") + 1 if text and text.strip() not in ("", "[]") else 0


def _thinned_numbers(text: str | None, points: int) -> list[float] | None:
    """Les `points` valeurs régulièrement espacées d'un tableau JSON de nombres (`[1.0, 1.02, ...]`), sans décoder les 1 500 autres :
    `json.loads` des courbes complètes coûtait 50 ms pour 50 runs, plus que la requête. Un tableau qui n'est pas une simple liste de
    nombres (texte, imbrication, valeur manquante) donne None : pas de mini-courbe plutôt qu'une fausse."""
    if not text:
        return None
    body = text.strip()
    if not (body.startswith("[") and body.endswith("]")) or "[" in body[1:-1] or "{" in body:
        return None
    items = body[1:-1].split(",")
    if len(items) < 2:
        return None
    try:
        return [float(items[i]) for i in thin(range(len(items)), points)]
    except ValueError:
        return None


def _is_deleted(job_id: str) -> bool:
    conn = trackdb.connect(trackdb.default_db_path())
    try:
        return is_deleted_rl_job(conn, job_id)
    finally:
        conn.close()


def get_rl_run(run_id: str) -> dict | None:
    """Un run RL pour le panneau et la comparaison de l'Historique : la ligne de liste (`_summary`), les chiffres du panneau (`view`), le
    résultat complet une fois terminé (`{}` sinon), la configuration et l'erreur du job ; `None` si ce n'est pas un run RL (ou s'il a été
    supprimé)."""
    conn = trackdb.connect(trackdb.default_db_path())
    try:
        cur = conn.execute("SELECT * FROM job WHERE job_id = ? AND config_json LIKE ? AND phase != ?", (run_id, RL_JOB_FILTER, DELETED_PHASE))
        row = cur.fetchone()
        cols = [d[0] for d in cur.description]
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    job = dict(zip(cols, row, strict=True))
    try:
        result = json.loads(job["result_json"]) if job["status"] == "done" and job.get("result_json") else {}
    except ValueError:
        result = {}
    result = result if isinstance(result, dict) else {}
    try:
        config = json.loads(job["config_json"])
    except (TypeError, ValueError):
        config = {}
    view = _panel_view(result)
    if job["status"] == "error":                 # run arrêté : ses plis terminés, annoncés comme partiels (CO36)
        partial = rl_partial.load(config, run_id)
        if partial:
            view = {**_panel_view(partial), "partial": {"done": partial.get("folds_done"), "total": partial.get("n_folds")}}
    return {"row": _summary(job), "view": view, "error": job.get("error"), "result": result, "config": config}


def _panel_view(result: dict) -> dict:
    """Les chiffres du panneau de l'Historique, tous présents (`None` quand le run n'est pas terminé ou que la mesure manque) pour que le
    gabarit n'ait aucune clé absente à gérer. Lignes : la stratégie, l'agent sans repli (moteur 2, s'il a été replié), acheter-garder, la
    tendance 200 j (le momentum pour un run du moteur 1, qui n'avait pas cette référence), rester à plat."""
    stats, dates = result.get("stats") or {}, dig(result, "curves", "dates") or []
    baselines, strategy = result.get("baselines") or {}, result.get("strategy") or {}
    lines = [("rlh_p_strategy", strategy)]
    raw = result.get("agent_ungated")
    if isinstance(raw, dict) and raw and dig(strategy, "agent_share") not in (None, 1, 1.0):
        lines.append(("rlp_leg_agent_raw", raw))
    lines.append(("rlh_p_buyhold", baselines.get("buy_hold") or {}))
    lines.append(("rlp_leg_trend", baselines["trend"]) if baselines.get("trend") else ("rlh_p_momentum", baselines.get("momentum") or {}))
    if baselines.get("vol_target"):
        lines.append(("rlp_leg_vol", baselines["vol_target"]))
    lines.append(("rlh_p_flat", baselines.get("flat") or {}))
    folds = [f for f in result.get("folds") or [] if isinstance(f, dict)]
    return {
        "done": bool(strategy), "partial": None,
        "lines": lines,
        "reading": rl_reading.of_result(result),
        "dsr": dig(stats, "dsr", "dsr"), "psr": stats.get("psr"), "n_trials": stats.get("n_trials"),
        "gap": dig(stats, "vs_buy_hold", "diff"), "gap_low": dig(stats, "vs_buy_hold", "ci_low"), "gap_high": dig(stats, "vs_buy_hold", "ci_high"),
        "gap_trend": dig(stats, "vs_trend", "diff"),
        "gross_ann": strategy.get("gross_return_ann"), "long_ann": strategy.get("long_contrib_ann"), "short_ann": strategy.get("short_contrib_ann"),
        "n_gated": sum(1 for f in folds if f.get("gated")) if any("gated" in f for f in folds) else None,
        "n_folds": result.get("n_folds"), "n_seeds": len(result.get("seeds") or []) or None, "elapsed_s": result.get("elapsed_s"),
        "start": dates[0] if dates else None, "end": dates[-1] if dates else None,
    }


def register(app: FastAPI, templates, context) -> None:
    """`context(request)` = constructeur de contexte i18n de l'application."""

    def render(request: Request, view: dict, errors: list[str] | None = None, applied: dict | None = None, run_id: str | None = None):
        ctx = context(request)
        return templates.TemplateResponse(request, "rl.html", {
            **ctx, "view": view, "errors": errors or [], "applied": applied, "initial_run_id": run_id,
            "target_groups": forms.picker_groups(forms_rl.rl_target_groups()), "untradable": forms_rl.untradable_targets(), "rl_ready": agents.rl_available(), "deps_error": _deps_error(),
            "field_groups": field_groups(), "algo_fields": ALGO_FIELDS, "rl_terms": FIELD_TERMS, "rl_algos": D.RL_ALGOS, "rl_rewards": D.RL_REWARDS, "rl_families": D.RL_FEATURE_FAMILIES,
            "rl_profiles": rl_profiles.gallery(forms_rl.to_view_rl(forms_rl.default_rl_config_dict())),
            "recent_runs": recent_rl_runs(), "bounds": D.RL_BOUNDS,
        })

    @app.get("/rl")
    def rl_page(request: Request, run_id: str | None = None, open: str | None = None, target: str | None = None, profile: str | None = None):
        """`run_id` : reprendre les réglages d'un run (formulaire pré-rempli, rien n'est suivi) ; `open` : idem ET suivre ce run (avancement,
        puis résultats) -- c'est la cible de `/runs/<id>` pour un job RL."""
        cfg = forms_rl.default_rl_config_dict()
        if target and forms.TARGET_SOURCE_BY_SYMBOL.get(target) == "yfinance":
            cfg["objective"]["target_symbol"] = target
        source = open or run_id
        if source:
            raw = run_manager.get_job_config_dict(source)
            if raw is None or _is_deleted(source):
                raise HTTPException(status_code=404, detail="Run introuvable.")
            if raw.get("kind") != "rl":
                algos = (raw.get("models") or {}).get("algos") or []
                family = "dl" if algos and all(a in D.ALL_DL_ALGOS for a in algos) else "ml"
                return RedirectResponse(f"/{family}?run_id={source}", status_code=303)
            cfg = {**raw, "output": {**(raw.get("output") or {}), "dir": ""}}
        view, applied = forms_rl.to_view_rl(cfg), None
        if profile:
            chosen = rl_profiles.get(profile)
            if chosen is None:
                raise HTTPException(status_code=404, detail="Profil d'entraînement inconnu.")
            view = rl_profiles.apply_patch(view, chosen.patch)
            applied = {"kind": "profile", "key": chosen.key}
        return render(request, view, applied=applied, run_id=open)

    @app.post("/api/rl/runs")
    async def rl_create_runs(request: Request):
        form = await request.form()
        targets = list(dict.fromkeys(form.getlist("target_symbols")))
        if not targets:
            return JSONResponse({"errors": ["Sélectionne au moins une cible."]}, status_code=400)
        missing = _deps_error()
        if missing:
            return JSONResponse({"errors": [missing]}, status_code=400)
        errors: list[str] = []
        configs: list[RLRunConfig] = []
        raw_output_dir = (form.get("output_dir") or "").strip()
        if raw_output_dir and not forms.validate_output_dir(raw_output_dir, errors):
            raw_output_dir = ""
        for sym in targets:
            name = run_manager.next_rl_run_name(sym)
            cfg, errs = forms_rl.build_rl_config_dict(form, target_symbol=sym, name=name)
            if errs:
                errors.extend(f"{sym} : {e}" for e in errs)
                continue
            if len(targets) > 1 and raw_output_dir:
                cfg["output"]["dir"] = f"{raw_output_dir}/{name}"
            try:
                configs.append(RLRunConfig.model_validate(cfg))
            except ValidationError as exc:
                errors.extend(f"{sym} : {'.'.join(str(p) for p in e['loc'])} : {e['msg']}" for e in exc.errors())
        if errors:
            return JSONResponse({"errors": errors}, status_code=400)
        runs = []
        for config in configs:
            job = run_manager.start_run(config)
            runs.append({"run_id": job["id"], "status": job["status"], "queue_position": job["queue_position"],
                         "target": config.objective.target_symbol, "name": config.name})
        return JSONResponse({"runs": runs})

    @app.get("/api/rl/runs")
    def rl_runs():
        return {"runs": recent_rl_runs()}

    @app.get("/api/rl/profile-patch/{key}")
    def rl_profile_patch(key: str):
        chosen = rl_profiles.get(key)
        if chosen is None:
            raise HTTPException(status_code=404, detail="Profil d'entraînement inconnu.")
        return {"patch": chosen.patch}
