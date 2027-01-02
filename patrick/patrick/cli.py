"""`patrick` CLI -- `ingest` (populates/refreshes the local data lake) and
`run` (full end-to-end pipeline: features -> walk-forward -> selection ->
grid -> Optuna -> exported best model).

Command `help=` strings and `typer.echo()` output stay in French, matching
the rest of the French-language product surface. Reference: `docs/COMMANDES.md`."""
from __future__ import annotations

import json
import os

import typer

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.core import noise, paths
from patrick.data.ingest import ingest
from patrick.data.store import DataStore
from patrick.fund import spread_cli
from patrick.live import predict as predict_module
from patrick.pipeline.engine import run_pipeline
from patrick.storage.cli import storage_app
from patrick.system import worker as worker_module
from patrick.system.keep_awake import keep_awake
from patrick.tracking import db as trackdb
from patrick.tracking import report as report_module

noise.install()                 # serveur, worker, nuit : plus de 600 000 avertissements de bibliothèques par jour dans les journaux

app = typer.Typer(help="PATRICK — pipeline ML/DL multi-actifs autonome.")
audit_app = typer.Typer(help="Diagnostics d'audit -- lecture/mesure, n'entraînent jamais un modèle de production.")
app.add_typer(audit_app, name="audit")
research_app = typer.Typer(help="Études de recherche -- lecture/mesure, n'entraînent aucun modèle.")
app.add_typer(research_app, name="research")
champions_app = typer.Typer(help="Modèles en titre (champion/challenger) : un seul modèle par cible et horizon.")
app.add_typer(champions_app, name="champions")
fund_app = typer.Typer(help="Fonds : règles du mode systématique (ordres générés par un modèle à seuils).")
app.add_typer(fund_app, name="fund")
spread_cli.register(fund_app)
sync_app = typer.Typer(help="Partage de la base, des modèles et des données entre PC (GitHub ou dossier).")
app.add_typer(sync_app, name="sync")
retrain_app = typer.Typer(help="Ré-entraînement automatique des runs conseillés, dans un budget hebdomadaire (FO9).")
app.add_typer(retrain_app, name="retrain")
alerts_app = typer.Typer(help="Alertes de prix et de changement de signal, notifiées par Windows (FO16).")
app.add_typer(alerts_app, name="alerts")
wealth_app = typer.Typer(help="Patrimoine : import automatique des relevés (FO20).")
app.add_typer(wealth_app, name="wealth")
data_app = typer.Typer(help="Racine de données de ce PC (magasin, modèles, caches, sauvegardes) : état, création, déplacement.")
app.add_typer(data_app, name="data")
news_app = typer.Typer(help="Nouvelles : collecte point-in-time, notes et rattachement aux actifs (jamais d'entraînement).")
app.add_typer(news_app, name="news")
from patrick.earnings.cli import (
    app as earnings_app,
)

app.add_typer(earnings_app, name="earnings")
app.add_typer(storage_app, name="storage")

MIN_HISTORY_YEARS_OPTION = typer.Option(
    None, "--min-history-years",
    help=(f"Anciennete minimale d'historique exigee a l'ingestion (annees), "
          f"remplace la valeur du YAML si fournie -- entier entre "
          f"{D.MIN_HISTORY_YEARS_BOUNDS['min_allowed']} et {D.MIN_HISTORY_YEARS_BOUNDS['max_allowed']}."),
)


def _apply_min_history_years_override(cfg: RunConfig, min_history_years: int | None) -> None:
    """CHANTIER (feature/equity-asset-class, suite) -- meme regle de bornes
    que `webapp/forms.py::build_config_dict` (validation sur la valeur
    SOUMISE uniquement, jamais sur le defaut YAML/`RunConfig`)."""
    if min_history_years is None:
        return
    lo = D.MIN_HISTORY_YEARS_BOUNDS["min_allowed"]
    hi = D.MIN_HISTORY_YEARS_BOUNDS["max_allowed"]
    if not (lo <= min_history_years <= hi):
        typer.echo(f"--min-history-years doit être un entier entre {lo} et {hi} (reçu {min_history_years}).")
        raise typer.Exit(code=1)
    cfg.data_quality.min_history_years = min_history_years


def _reject_unsupported_fundamentals_features(cfg: RunConfig) -> None:
    """CHANTIER (feature/equity-asset-class, suite) -- validation a la
    SOUMISSION (avant ingestion) : yfinance n'offre aucune source
    point-in-time pour les fondamentaux (voir `features/
    equity_fundamentals.py`) -- `enable_fundamentals_features: true` n'a
    aucun champ formulaire ni option CLI positive (seule voie de soumission
    reelle : YAML/`--config`), rejete ici plutot que de laisser le run
    echouer en profondeur, en plein milieu du pipeline, une fois deja
    lance (garde complementaire, pas redondant : celui du wrapper reste le
    filet de securite pour toute construction directe de `RunConfig`)."""
    if cfg.features.enable_fundamentals_features:
        typer.echo(
            "features.enable_fundamentals_features=true refuse : yfinance ne fournit aucune "
            "source point-in-time pour les fondamentaux (etat actuel seulement, potentiellement "
            "retraite) -- les injecter comme feature introduirait un biais look-ahead deja "
            "demontre empiriquement. Voir features/equity_fundamentals.py."
        )
        raise typer.Exit(code=1)


@app.command(name="ingest")
def ingest_cmd(
    config: str = typer.Option(..., "--config", help="Chemin du YAML de run"),
    force: bool = typer.Option(False, "--force", help="Retélécharge même si en cache"),
    min_history_years: int | None = MIN_HISTORY_YEARS_OPTION,
) -> None:
    """Downloads and prepares the raw data (Phase 0): Yahoo Finance tickers
    and FRED series per the config. Data is cached locally (`~/.patrick/data`)
    and reused by default -- `--force` re-triggers the download, useful after
    a universe change or to fetch the latest prices/macro data.

    Example:

    \b
        patrick ingest --config configs/examples/vix_direction.yaml
        patrick ingest --config configs/examples/vix_direction.yaml --force
    """
    cfg = RunConfig.from_yaml(config)
    _reject_unsupported_fundamentals_features(cfg)
    _apply_min_history_years_override(cfg, min_history_years)
    store = DataStore()
    df = ingest(cfg.objective, cfg.universe, store, force=force, data_quality=cfg.data_quality)
    typer.echo(f"Ingestion terminée : {df.shape[0]} lignes x {df.shape[1]} colonnes.")


def _echo_exported_models(result: dict) -> None:
    """Fix report [per-horizon export]: `run_pipeline` now exports one model
    per horizon with a valid result (`result["model_paths"]`), not just
    `result["model_path"]` (the single global winner, kept for backward
    compatibility -- e.g. a run with only one horizon still gets exactly one
    line here, unchanged from before this fix)."""
    model_paths = result.get("model_paths") or {}
    if len(model_paths) > 1:
        for horizon in sorted(model_paths):
            typer.echo(f"Modèle exporté (h={horizon}j) : {model_paths[horizon]}")
    elif result.get("model_path"):
        typer.echo(f"Modèle exporté : {result['model_path']}")


@app.command(name="run")
def run_cmd(
    config: str = typer.Option(..., "--config", help="Chemin du YAML de run"),
    force_ingest: bool = typer.Option(False, "--force-ingest",
                                       help="Retélécharge les données même si en cache"),
    name: str | None = typer.Option(None, "--name", help="Nom du run ; par défaut, déduit de la cible"),
    min_history_years: int | None = MIN_HISTORY_YEARS_OPTION,
) -> None:
    """Full end-to-end pipeline (Phase 1-4): data ingestion -> feature
    selection (SHAP) -> walk-forward cross-validation -> model grid -> Optuna
    tuning -> terminal holdout -> export of the best model. Configuration
    read from a YAML file (see `configs/examples/`). The result (leaderboard,
    best model, reproducibility context) is stored in the SQLite database and
    the Parquet cache.

    Example:

    \b
        patrick run --config configs/examples/vix_direction.yaml
        patrick run --config configs/examples/vix_direction.yaml --force-ingest
    """
    cfg = RunConfig.from_yaml(config)
    if name:
        cfg.name = name
    _apply_min_history_years_override(cfg, min_history_years)
    _reject_unsupported_fundamentals_features(cfg)
    with keep_awake():
        result = run_pipeline(cfg, force_ingest=force_ingest)
    typer.echo(f"\n[TERMINÉ] {len(result['leaderboard'])} lignes de leaderboard "
               f"en {result['elapsed_s']/60:.1f}min")
    if result["final_best"]:
        typer.echo(f"Meilleur modèle final : {result['final_best']}")
    _echo_exported_models(result)



@app.command(name="simulate")
def simulate_cmd(
    trial_id: int = typer.Argument(..., help="Essai à simuler."),
    mode: str = typer.Option("direction", help="Règle de position (direction, threshold, proportional, vol_target, kelly...)."),
    segment: str | None = typer.Option(None, help="holdout, test ou live (défaut : le holdout s'il existe)."),
    meta_sizing: bool = typer.Option(False, "--meta-sizing", help="I41 : taille multipliée par celle du méta-modèle."),
    liquidity_spread: bool = typer.Option(False, "--liquidity-spread", help="I11 : demi-spread estimé chaque jour (Corwin-Schultz)."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Simulation mono-actif d'un essai (`simulate/engine.py`), avec les options qui n'ont pas encore de page : I41, I11."""
    from patrick.simulate import engine as sim_engine

    params = sim_engine.SimParams(position_mode=mode, meta_sizing=meta_sizing, liquidity_spread=liquidity_spread)
    res = sim_engine.simulate(trial_id, params, segment=segment)
    if as_json or not res.get("ok"):
        typer.echo(json.dumps(res, indent=1, default=str))
        return
    for label in ("strategy", "buy_and_hold"):
        p = res[label]
        typer.echo(f"{label:13s} CAGR {p['cagr']:.2%}  Sharpe {p['sharpe']:.2f}  vol {p['annualized_vol']:.2%}  "
                   f"perte max {p['max_drawdown']:.2%}  exposition {p['avg_exposure']:.2f}")
    if res["strategy"].get("meta_sizing") is not None:
        typer.echo(f"méta-modèle : {json.dumps(res['strategy']['meta_sizing'], default=str)}")


@app.command(name="simulate-portfolio")
def simulate_portfolio_cmd(
    trial_ids: list[int] = typer.Argument(..., help="Essais à réunir (au moins deux)."),  # noqa: B008 -- déclaration typer d'une liste
    allocation: str = typer.Option("hrp", help="hrp, erc ou equal."),
    mode: str = typer.Option("direction", help="Règle de position de chaque poche (comme le simulateur)."),
    segment: str | None = typer.Option(None, help="holdout, test ou live (défaut : celui du simulateur)."),
    rebalance_every: int = typer.Option(21, help="Révision des poids, en jours ouvrés."),
    meta_sizing: bool = typer.Option(False, "--meta-sizing", help="I41 : taille de chaque poche par le méta-modèle."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """I33 : portefeuille de plusieurs cibles, chaque poche étant la stratégie mono-actif d'un essai."""
    from patrick.simulate import portfolio
    from patrick.simulate.engine import SimParams

    res = portfolio.simulate_portfolio(list(trial_ids), SimParams(position_mode=mode, meta_sizing=meta_sizing), allocation,
                                       segment=segment, rebalance_every=rebalance_every)
    if as_json or not res.get("ok"):
        typer.echo(json.dumps({k: v for k, v in res.items() if k != "equity_curve"}, indent=1, default=str))
        return
    for label in ("portfolio", "equal_weight"):
        p = res[label]
        typer.echo(f"{label:13s} CAGR {p['cagr']:.2%}  Sharpe {p['sharpe']:.2f}  vol {p['annualized_vol']:.2%}  poids {p['mean_weights']}")
    typer.echo(f"DSR {res['portfolio']['deflated_sharpe']} ({res['portfolio']['dsr_n_trials']} essais) ; "
               f"diversification {res['diversification_ratio']}")


@app.command(name="diff-runs")
def diff_runs_cmd(
    run_a: str = typer.Argument(..., help="Premier run"),
    run_b: str = typer.Argument(..., help="Second run"),
    as_json: bool = typer.Option(False, "--json", help="Sortie JSON"),
) -> None:
    """Différences entre deux runs : configuration, variables retenues, mesures, prédictions divergentes (I49)."""
    from patrick.analysis import run_diff

    conn = trackdb.connect()
    try:
        out = run_diff.diff_runs(conn, run_a, run_b)
    except KeyError as exc:
        typer.echo(f"Run introuvable : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    if as_json:
        typer.echo(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        return
    typer.echo(f"{len(out['config_diff'])} clé(s) de configuration différentes")
    for row in out["config_diff"][:30]:
        typer.echo(f"    {row['key']} : {row['values'][0]}  ->  {row['values'][1]}")
    f = out["features"]
    typer.echo(f"Variables : {len(f['common'])} communes, {len(f['only_a'])} propres à A, {len(f['only_b'])} propres à B")
    for row in out["metrics"]:
        if row["metric"] in ("AUC_dir", "Brier_up", "F1_dir", "accuracy") and row.get("delta") is not None:
            typer.echo(f"    {row['split']:8s} {row['metric']:10s} {row['value_a']:.4f} -> {row['value_b']:.4f} ({row['delta']:+.4f})")
    p = out["predictions"]
    if p.get("n_common"):
        typer.echo(f"Prédictions : {p['n_common']} dates communes, classe différente {p['share_class_differs'] * 100:.1f} %, "
                   f"sens opposé {(p['share_direction_differs'] or 0) * 100:.1f} %")


@app.command(name="dossier")
def dossier_cmd(
    target: str = typer.Argument(..., help="Cible du champion"),
    horizon: int = typer.Option(..., "--horizon", help="Horizon en séances"),
    out: str = typer.Option("", "--out", help="Fichier de sortie (défaut : dossier_<cible>_h<horizon>.json)"),
) -> None:
    """Dossier de validation d'un champion en un fichier JSON signé par son empreinte (I50)."""
    from patrick.tracking import validation_dossier

    conn = trackdb.connect()
    try:
        doc = validation_dossier.build(conn, target, horizon)
    except KeyError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    path = out or f"dossier_{target.replace('^', 'IDX_').replace('=', '_')}_h{horizon}.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    typer.echo(f"{path} (sha256 {doc['sha256']})")


@app.command(name="dossier-verify")
def dossier_verify_cmd(path: str = typer.Argument(..., help="Dossier JSON à vérifier")) -> None:
    """Vérifie l'empreinte d'un dossier de validation (I50)."""
    from patrick.tracking import validation_dossier

    with open(path, encoding="utf-8") as fh:
        ok = validation_dossier.verify(json.load(fh))
    typer.echo("Empreinte valide." if ok else "Empreinte INVALIDE : le fichier a changé depuis son export.")
    if not ok:
        raise typer.Exit(code=1)


@app.command(name="reproduce")
def reproduce_cmd(
    run_id: str = typer.Argument(..., help="Run à rejouer"),
    work_dir: str = typer.Option("", "--work-dir", help="Dossier de travail neuf (défaut : un dossier temporaire)"),
    as_json: bool = typer.Option(False, "--json", help="Sortie JSON"),
) -> None:
    """Rejoue un run (même configuration, même snapshot, même graine) dans une base neuve et compare ses résultats (I32)."""
    import tempfile

    from patrick.tracking import reproduce as repro

    conn = trackdb.connect()
    try:
        with keep_awake():
            out = repro.reproduce(conn, run_id, work_dir or tempfile.mkdtemp(prefix="patrick-reproduce-"))
    finally:
        conn.close()
    if as_json:
        typer.echo(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        return
    typer.echo(f"Rejeu de {run_id} -> {out['replay_run_id']} ({out['work_dir']})")
    typer.echo("Résultats identiques." if out["identical"] else "Résultats DIFFÉRENTS :")
    for d in out["differences"]:
        extra = f", écart max {d['max_abs_diff']:.3g}" if "max_abs_diff" in d else ""
        typer.echo(f"    {d['artifact']} : lignes {d['rows'][0]} / {d['rows'][1]}{extra}")
    if not out["same_code"]:
        typer.echo(f"Code différent : {out['original_git_sha']} à l'origine, {out['current_git_sha']} aujourd'hui.")


@app.command(name="stability")
def stability_cmd(
    run_id: str = typer.Argument(..., help="Run à rejouer"),
    seeds: int = typer.Option(5, "--seeds", min=2, max=20, help="Nombre de graines (chacune = un entraînement complet)"),
    work_dir: str = typer.Option("", "--work-dir", help="Dossier de travail neuf (défaut : un dossier temporaire)"),
    as_json: bool = typer.Option(False, "--json", help="Sortie JSON"),
) -> None:
    """Rejoue un run avec plusieurs graines et mesure de combien ses résultats bougent (AM27)."""
    import tempfile

    from patrick.tracking import reproduce as repro

    conn = trackdb.connect()
    try:
        with keep_awake():
            out = repro.stability(conn, run_id, work_dir or tempfile.mkdtemp(prefix="patrick-stability-"), seeds)
    finally:
        conn.close()
    if as_json:
        typer.echo(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        return
    typer.echo(f"Stabilité de {run_id} ({out['target']}, {out['horizon']} j) sur les plis de test, {len(out['seeds'])} graines ({out['work_dir']})")
    for r in out["seeds"]:
        typer.echo(f"    graine {r['seed']} : {r['algo']}, " + ", ".join(f"{k} {v:.4f}" for k, v in sorted(r["metrics"].items())))
    for metric, s in out["spread"].items():
        typer.echo(f"{metric} : moyenne {s['mean']:.4f}, écart-type {s['sd']:.4f}, de {s['min']:.4f} à {s['max']:.4f}")
    if out["same_direction"] is not None:
        typer.echo(f"Deux graines annoncent la même direction {out['same_direction'] * 100:.0f} % du temps.")
    if out["spread"] and all(s["sd"] == 0 for s in out["spread"].values()):
        typer.echo("La graine ne change rien à ce modèle : son entraînement ne tire rien au hasard. Ce n'est pas une preuve de stabilité.")


@app.command(name="resume")
def resume_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Identifiant du run à reprendre (table `run`)"),
) -> None:
    """Relaunches a run from its config persisted in the database (Phase 3.2):
    useful after an interruption (worker killed, machine restarted mid-tuning).
    The grid scan (before Optuna) is always replayed in full -- no
    checkpointing at that level, out of Phase 3 scope -- but Optuna trials
    already completed for each config are resumed via the persistent sqlite
    study (`<output_dir>/optuna.db`, `load_if_exists=True`) rather than redone
    from scratch.

    Data: replays exactly the run's original snapshot (`run.snapshot_id`),
    never the latest one available -- a newer FRED vintage/Yahoo revision
    ingested since the interruption must not leak into the resumed run."""
    conn = trackdb.connect()
    row = trackdb.get_run(conn, run_id)
    conn.close()
    if row is None:
        typer.echo(f"Run introuvable : {run_id}")
        raise typer.Exit(code=1)
    config = RunConfig.from_stored_json(row["config_json"])
    typer.echo(f"Reprise de '{config.name}' (run {run_id}, statut précédent={row['status']})...")
    with keep_awake():
        result = run_pipeline(config, snapshot_id=row["snapshot_id"])
    typer.echo(f"\n[TERMINÉ] {len(result['leaderboard'])} lignes de leaderboard "
               f"en {result['elapsed_s']/60:.1f}min")
    if result["final_best"]:
        typer.echo(f"Meilleur modèle final : {result['final_best']}")
    _echo_exported_models(result)


@app.command(name="report")
def report_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Identifiant du run (table `run`)"),
    output: str = typer.Option(
        None, "--output", help="Chemin du fichier HTML (défaut : <run_id>.html dans le dossier reports de la racine de données)"),
    fdr_alpha: float = typer.Option(
        0.10, "--fdr-alpha",
        help="Seuil FDR (Phase 6.4) pour la correction Benjamini-Hochberg entre cibles"),
) -> None:
    """HTML export of a run (Phase 3.3): config, trials, metrics, baselines,
    statistical validity (holdout/DM/PBO if the run came from the web
    interface), reproducibility context -- read solely from `patrick.db`,
    with no dependency on the run's CSV/joblib artifacts."""
    try:
        path = report_module.save_report(run_id, output_path=output, fdr_alpha=fdr_alpha)
    except ValueError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from None
    typer.echo(f"Rapport généré : {path}")


@app.command(name="predict")
def predict_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Identifiant du run (table `run`)"),
    live: bool = typer.Option(False, "--live", help="Score le modèle sur les données du jour (paper trading)"),
) -> None:
    """Production prediction (Phase 4.6), without retraining or reselecting
    anything -- loads the run's already-exported model. `--live`: writes
    today's prediction to `prediction` (split='live') BEFORE knowing the
    outcome, and along the way backfills past live predictions whose horizon
    has now elapsed.

    Example cron (every weekday at 22:00, after US market close):

    \b
        0 22 * * 1-5 cd /chemin/vers/patrick && patrick predict --run-id <id> --live
    """
    if not live:
        typer.echo("Seul --live est supporté pour l'instant (patrick predict --run-id <id> --live).")
        raise typer.Exit(code=1)
    result = predict_module.predict_live(run_id)
    typer.echo(f"[LIVE] {result['ts']} -> classe prédite={result['y_pred']} "
               f"(confiance={result['y_proba']:.3f}) | {result['n_outcomes_updated']} résultat(s) live mis à jour")


@app.command(name="manifest")
def manifest_cmd(run_id: str = typer.Argument(..., help="Identifiant du run")) -> None:
    """Manifeste d'un run (JSON) : SHA git, empreinte des données et de la configuration, graine, bibliothèques,
    plateforme et empreinte de l'environnement -- de quoi refaire ou comparer un run."""
    from patrick.tracking import db as trackdb
    from patrick.tracking import manifest as run_manifest

    conn = trackdb.connect(trackdb.default_db_path())
    try:
        data = run_manifest.build_manifest(conn, run_id)
    except KeyError:
        typer.echo(f"Run introuvable : {run_id}", err=True)
        raise typer.Exit(code=1) from None
    finally:
        conn.close()
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False))


def _require_data_root() -> None:
    """Le serveur et le worker n'ont pas de sens sans disque de données : on s'arrête avec un message clair."""
    problem = paths.data_root_problem()
    if problem:
        typer.echo(problem, err=True)
        raise typer.Exit(code=1)


def _read_only_db():
    """Base active ouverte en lecture seule : ni migration, ni verrou d'écriture."""
    import sqlite3
    from pathlib import Path

    path = Path(paths.db_path())
    if not path.is_file():
        typer.echo(f"Base introuvable : {path}")
        raise typer.Exit(code=1)
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


@app.command(name="budget")
def budget_cmd(
    target: str = typer.Argument(..., help="Symbole de la cible, ex. EURUSD=X"),
    horizon: list[int] = typer.Option([1], "--horizon", help="Horizon en jours (répétable)"),  # noqa: B008
) -> None:
    """Budget d'essais d'un lancement avec la configuration par défaut : essais déjà comptés, essais ajoutés, seuil de Sharpe sous H0."""
    from patrick.tracking import trial_budget

    config = RunConfig.model_validate({"objective": {"target_symbol": target, "horizons": sorted(set(horizon))}})
    conn = trackdb.connect()
    try:
        for line in trial_budget.describe(trial_budget.trial_budget(conn, config)):
            typer.echo(line)
    finally:
        conn.close()


@app.command(name="worker")
def worker_cmd(
    idle_timeout: float = typer.Option(
        600.0, "--idle-timeout", help="Arrêt automatique après N secondes sans job en attente"),
    poll_interval: float = typer.Option(
        1.0, "--poll-interval", help="Intervalle de sondage de la file (secondes)"),
    if_no_worker: bool = typer.Option(
        False, "--if-no-worker", help="Ne fait rien si un worker vivant tient déjà la file (tâche planifiée Patrick-Worker)"),
) -> None:
    """Job queue worker (Phase 3.1): separate process that executes runs
    submitted from the web interface. Normally launched automatically by the
    web server (`ensure_worker_running`, see `webapp/run_manager.py`) -- this
    command is for manual launch/debugging, or as a dedicated service if you
    prefer not to rely on auto-spawn."""
    _require_data_root()
    if if_no_worker:
        # AM8 (25/11) : la tâche planifiée relance un worker mort sans en lancer un second à côté d'un vivant (deux entraînements à la fois
        # se disputeraient les processeurs) ; sans job en file, le worker s'arrête seul après `--idle-timeout`.
        from patrick.tracking import db as trackdb
        from patrick.tracking import jobs as jobs_db

        conn = trackdb.connect()
        try:
            if jobs_db.worker_is_alive(conn):
                typer.echo("Un worker vivant tient déjà la file : rien à faire.")
                return
            if not conn.execute("SELECT 1 FROM job WHERE status IN ('queued', 'running') LIMIT 1").fetchone():
                typer.echo("Aucun job en file : rien à faire.")
                return
        finally:
            conn.close()
    worker_module.run_worker_loop(poll_interval=poll_interval, idle_timeout=idle_timeout)


@app.command(name="mcp")
def mcp_cmd() -> None:
    """Serveur MCP en lecture seule pour un assistant (Claude Desktop, Claude Code) : interroge l'application ouverte, jamais le patrimoine."""
    try:
        from patrick import mcp_server
        mcp_server.main()
    except ModuleNotFoundError as exc:
        if not (exc.name or "").startswith("mcp"):
            raise
        typer.echo('Composant absent : pip install -e ".[mcp]"', err=True)
        raise typer.Exit(code=1) from None


@app.command(name="serve")
def serve_cmd(
    host: str = typer.Option("127.0.0.1", "--host", help="Adresse d'écoute"),
    port: int = typer.Option(8000, "--port", help="Port d'écoute"),
    reload: bool = typer.Option(False, "--reload", help="Recharge à chaud (dev)"),
) -> None:
    """Launches the web interface (synthesis dashboard on `/`, config form +
    run tracking + leaderboard on `/launch`), replacing manual YAML editing.
    Requires the `web` extra (`pip install -e ".[web]"`)."""
    _require_data_root()
    try:
        import uvicorn
    except ImportError:
        typer.echo("Dépendances web manquantes. Installe-les avec : pip install -e \".[web]\"")
        raise typer.Exit(code=1) from None
    typer.echo(f"patrick web sur http://{host}:{port}")
    uvicorn.run("patrick.webapp.app:app", host=host, port=port, reload=reload)


@app.command(name="amplitude-test")
def amplitude_test_cmd() -> None:
    """Envoie à Amplitude l'événement `app_started` (même code que le démarrage de l'interface web) et affiche
    la réponse. Nécessite la variable d'environnement AMPLITUDE_API_KEY (AMPLITUDE_REGION=eu pour l'Europe)."""
    from patrick.webapp import amplitude
    if not amplitude.enabled():
        typer.echo(f"{amplitude.ENV_API_KEY} est absente : rien n'est envoyé.")
        raise typer.Exit(code=1)
    ok, detail = amplitude.send("app_started", amplitude.app_started_properties("cli_test"))
    typer.echo(f"Amplitude ({amplitude.endpoint()}) : {'événement reçu' if ok else 'échec'} -- {detail}")
    if not ok:
        raise typer.Exit(code=1)


@audit_app.command(name="degradation")
def audit_degradation_cmd(
    targets: str = typer.Option(
        None, "--targets",
        help="Symboles cibles séparés par des virgules (défaut : 1 indice US, 1 action "
             "europe, 1 paire FX, 1 matière première, 1 crypto -- cf. patrick/audit/degradation.py::DEFAULT_TARGETS)"),
    seed: int = typer.Option(42, "--seed", help="Seed unique, identique aux 4 configurations"),
    output_dir: str = typer.Option(
        "runs/audit_degradation", "--output-dir", help="Dossier de sortie des runs + du CSV/markdown"),
) -> None:
    """Correction report, C7 -- measures the real impact of the Phase 0 leak
    fixes (purge/embargo, as-of alignment, FRED vintages) by comparing 4
    stacked configurations (baseline_before -> +purge -> +vintages -> full)
    on the same target/seed universe. Runs the real pipeline (yfinance/FRED
    network access required); fails explicitly if FRED_API_KEY is not set
    (the +vintages configuration is meaningless without it)."""
    from patrick.audit import degradation as audit_module

    target_list = None
    if targets:
        symbols = [s.strip() for s in targets.split(",") if s.strip()]
        by_symbol = {t["target_symbol"]: t for t in audit_module.DEFAULT_TARGETS}
        target_list = [
            by_symbol.get(sym, {"label": sym, "target_symbol": sym, "target_source": "yfinance",
                                 "yf_tickers": [], "fred_series": {}, "start_date": "2015-01-01"})
            for sym in symbols
        ]

    try:
        result = audit_module.run_degradation_audit(targets=target_list, seed=seed, output_dir=output_dir)
    except RuntimeError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from None

    typer.echo(f"\n[TERMINÉ] {len(result['rows'])} lignes -- "
               f"CSV : {result['csv_path']} -- markdown : {result['md_path']}")


@audit_app.command(name="speed")
def audit_speed_cmd(
    db: str = typer.Option(None, "--db", help="Base patrick.db (défaut : PATRICK_DB_PATH, sinon patrick.db du dossier maison)"),
    target: str = typer.Option(None, "--target",
                               help="Cible dont le snapshot brut le plus récent sert à mesurer le coût par famille"),
    n_folds: int = typer.Option(5, "--n-folds", help="Folds walk-forward (les familles paramétriques sont refittées par fold)"),
    output: str = typer.Option(None, "--output", help="Fichier markdown de sortie (défaut : stdout)"),
) -> None:
    """Les composants coûteux sont-ils réellement utilisés ? Part du pool,
    part des features retenues par les modèles exportés, fréquences de
    sélection walk-forward et coût mesuré, par famille de features. Lecture
    seule : n'entraîne ni n'exporte aucun modèle."""
    from patrick.audit import speed as audit_speed
    from patrick.config.schema import RunConfig
    from patrick.data.store import DataStore
    from patrick.pipeline.engine import build_base_feature_pool, build_parametric_pool
    from patrick.tracking import db as trackdb

    conn = trackdb.connect(db)
    try:
        usage = audit_speed.usage_from_db(conn)
        if target:
            raw = DataStore().load(f"raw_{target}")
            row = conn.execute("SELECT config_json FROM run WHERE target = ? ORDER BY started_at DESC LIMIT 1",
                               (target,)).fetchone()
            config = RunConfig.model_validate_json(row[0]) if row else RunConfig.model_validate(
                {"objective": {"target_symbol": target}})
            from patrick.data.sources.yfinance_source import clean_symbol
            pool = build_base_feature_pool(raw, config, clean_symbol(target)).columns.union(
                build_parametric_pool(raw, config, fit_end_idx=None).columns)
            audit_speed.add_pool(usage, pool)
            costs = audit_speed.measure_family_costs(raw, fit_end_idx=int(len(raw) * 0.6))
            for fam, seconds in costs.items():
                usage.setdefault(fam, audit_speed.FamilyUsage(fam)).cost_s = seconds
    finally:
        conn.close()
    report = audit_speed.render_markdown(usage, n_folds=n_folds)
    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write(report + "\n")
        typer.echo(f"Rapport écrit : {output}")
    else:
        typer.echo(report)


@audit_app.command(name="futures-rolls")
def audit_futures_rolls_cmd(
    symbol: list[str] = typer.Option(None, "--symbol", help="Contrat continu (répétable ; défaut : tous les =F de l'univers)"),  # noqa: B008
    k: float = typer.Option(5.0, "--k", help="Seuil en écarts robustes"),
    export: str = typer.Option(None, "--export", help="Dossier où écrire la série ajustée de chaque contrat (CSV, I12)"),
    method: str = typer.Option("ratio", "--method", help="Ajustement arrière : ratio ou difference"),
) -> None:
    """Jours de changement d'échéance probables des contrats à terme continus (CO26) : sauts au-delà de k écarts près d'une échéance.
    Avec `--export`, la série continue ajustée (sauts retirés de l'historique antérieur) est écrite à côté de la brute (I12)."""
    from patrick.analysis import futures_rolls
    from patrick.wealth import prices as wealth_prices
    from patrick.webapp import forms

    symbols = list(symbol or [s for s in forms.TARGET_SOURCE_BY_SYMBOL if s.endswith("=F")])
    provider = wealth_prices.make_provider(allow_network=False)
    for sym in symbols:
        close = provider(sym)
        if close is None:
            typer.echo(f"{sym} : pas de cours en cache")
            continue
        out = futures_rolls.summary(sym, close, k=k)
        share = f"{out['share'] * 100:.2f} %" if out["share"] is not None else "—"
        typer.echo(f"{sym} : {out['n_suspect']} jour(s) suspect(s) sur {out['n_days']} ({share})")
        for row in out["largest"][:3]:
            typer.echo(f"    {str(row['date'])[:10]} : {row['return'] * 100:+.2f} % ({row['z']:+.1f} écarts), échéance {str(row['nearest_expiry'])[:10]}")
        if export:
            import os

            import pandas as pd

            os.makedirs(export, exist_ok=True)
            adjusted = futures_rolls.back_adjusted(sym, close, method=method, k=k)
            path = os.path.join(export, f"{sym.replace('=', '_')}_ajuste.csv")
            pd.DataFrame({"brut": close.dropna().astype(float), "ajuste": adjusted}).to_csv(path, index_label="date")
            typer.echo(f"    série ajustée ({method}) : {path} (écart cumulé {out['cumulative_roll_log'] * 100:+.1f} % en log)")


@audit_app.command(name="vol-forecast")
def audit_vol_forecast_cmd(
    symbol: list[str] = typer.Option(["^GSPC"], "--symbol", help="Actif (répétable)"),  # noqa: B008
    horizon: int = typer.Option(20, "--horizon", help="Séances de la volatilité future"),
) -> None:
    """Prévision du niveau de volatilité (I26) : QLIKE hors échantillon de la persistance, de HAR-RV et de LightGBM (cache local)."""
    from patrick.analysis import vol_forecast
    from patrick.wealth import prices as wealth_prices

    provider = wealth_prices.make_provider(allow_network=False)
    for sym in symbol:
        close = provider(sym)
        if close is None:
            typer.echo(f"{sym} : pas de cours en cache")
            continue
        out = vol_forecast.evaluate(close, horizon=horizon)
        if not out["ok"]:
            typer.echo(f"{sym} : {out['message']}")
            continue
        typer.echo(f"{sym}, h = {horizon} ({out['start']} -> {out['end']}, {out['n']} dates)")
        for name, m in out["models"].items():
            skill = f", {m['skill_vs_har'] * 100:+.1f} % contre HAR" if m.get("skill_vs_har") is not None else ""
            typer.echo(f"    {name:12s} QLIKE {m['qlike']:.4f}  RMSE {m['rmse_annualized'] * 100:.2f} pts/an{skill}")


@audit_app.command(name="global-model")
def audit_global_model_cmd(
    group: str = typer.Option("Actions France (CAC 40)", "--group", help="Groupe de cibles (`config/universe_extension.py`)"),
    horizon: int = typer.Option(20, "--horizon", help="Horizon de la direction, en séances"),
    first_year: int = typer.Option(2012, "--first-year", help="Première année testée"),
) -> None:
    """Modèle global d'un groupe d'actifs contre un modèle par actif (I28) : AUC de direction hors échantillon (cache local)."""
    from patrick.config import universe_extension as UX
    from patrick.research import global_model
    from patrick.wealth import prices as wealth_prices

    rows = UX.EXTENDED_TARGET_GROUPS.get(group)
    if not rows:
        typer.echo(f"groupe inconnu : {group} ({', '.join(UX.EXTENDED_TARGET_GROUPS)})")
        raise typer.Exit(1)
    provider = wealth_prices.make_provider(allow_network=False)
    closes = {sym: c for sym, _label, _first in rows if (c := provider(sym)) is not None}
    out = global_model.evaluate(closes, horizon=horizon, first_year=first_year)
    if not out["ok"]:
        typer.echo(out["message"])
        return
    typer.echo(f"{group}, h = {horizon} : {out['n_assets']} actifs")
    for name, auc in out["mean_auc"].items():
        typer.echo(f"    {name:15s} AUC moyenne {auc:.4f}")
    typer.echo(f"    le modèle global bat le modèle par actif sur {out['share_global_beats_local'] * 100:.0f} % des actifs")


@audit_app.command(name="one-se")
def audit_one_se_cmd(runs_dir: str = typer.Option("runs", help="Dossier des runs (tableaux `*_leaderboard.csv`).")) -> None:
    """A40 : coût de la règle 1-SE, choix fait sur les premiers plis du balayage et jugé sur le dernier, jamais vu."""
    import glob

    import pandas as pd

    from patrick.validation.one_se_cost import held_out_picks, summarize

    picks = []
    for path in glob.glob(os.path.join(runs_dir, "*", "*_leaderboard.csv")):
        picks.extend(held_out_picks(pd.read_csv(path)))
    typer.echo(json.dumps(summarize(picks), indent=1, default=str))


@audit_app.command(name="target-sensitivity")
def audit_target_sensitivity_cmd(symbol: str, horizon: int = typer.Option(5)) -> None:
    """A34 : sensibilité d'un modèle fixe à la bande plate (0,20 / 0,25 / 0,30) et aux bornes faible / fort (25/75 contre 20/80)."""
    from patrick.data.sources.yfinance_source import clean_symbol
    from patrick.research.target_sensitivity import sensitivity

    raw = DataStore().load(f"raw_{symbol}")
    res = sensitivity(raw[clean_symbol(symbol)].dropna(), horizon)
    typer.echo(json.dumps(res, indent=1, default=str))


@audit_app.command(name="alerts")
def audit_alerts_cmd() -> None:
    """Réussite des alertes actionnables depuis leur création (I34) : part des relances proposées qui ont gagné leur duel."""
    from patrick.tracking import relaunch_stats

    conn = trackdb.connect()
    out = relaunch_stats.alerts_backtest(conn)
    for part, label in (("advised", "relances sur alerte"), ("unadvised", "duels sans alerte")):
        p = out[part]
        if p["n"]:
            typer.echo(f"{label} : {p['wins']}/{p['n']} victoires ({p['hit_rate'] * 100:.1f} %, IC 95 % {p['lo'] * 100:.0f}-{p['hi'] * 100:.0f} %)")
    for row in out["by_key"]:
        typer.echo(f"    {row['key']:22s} {row['wins']:4d}/{row['n']:<4d} {row['hit_rate'] * 100:5.1f} % "
                   f"[{row['lo'] * 100:.0f}-{row['hi'] * 100:.0f}] depuis {str(row['since'])[:10]}")


@audit_app.command(name="forward")
def audit_forward_cmd(
    target: str = typer.Argument(..., help="Cible du champion"),
    horizon: int = typer.Option(5, "--horizon", help="Horizon en séances"),
) -> None:
    """Holdout gelé glissant (I36) : prédictions réelles du champion jugées depuis sa promotion."""
    from patrick.tracking import live_record

    conn = trackdb.connect()
    out = live_record.forward_test(conn, target, horizon)
    if out.get("reason"):
        typer.echo(out["reason"])
        return
    typer.echo(f"{target} h = {horizon}, champion depuis {out['promoted_at']} : {out['n']} jugements, "
               f"réussite {out['hit_rate']:.3f} (hausses réalisées {out['base_rate_up']:.3f}, écart au hasard z = {out['z']:.2f})")
    if out["holdout_acc_dir"] is not None:
        typer.echo(f"    holdout : {out['holdout_acc_dir']:.3f}" + ("" if out["enough"] else " (moins de 20 jugements : rien à conclure)"))


@audit_app.command(name="mcs-ensemble")
def audit_mcs_ensemble_cmd(
    target: str = typer.Argument(..., help="Symbole de la cible"),
    horizon: int = typer.Option(5, "--horizon", help="Horizon en séances"),
) -> None:
    """Moyenne des P(hausse) des modèles du MCS contre le champion seul, au holdout (I25, lecture diagnostique)."""
    from patrick.validation import model_set

    conn = trackdb.connect()
    out = model_set.ensemble_comparison(conn, target, horizon)
    if out.get("reason"):
        typer.echo(out["reason"])
        return
    typer.echo(f"{target} h = {horizon} : {out['n_members']} modèle(s) dans le MCS, {out['n_obs']} dates communes")
    typer.echo(f"    Brier  champion {out['brier_champion']:.4f}  moyenne du MCS {out['brier_ensemble']:.4f}")
    typer.echo(f"    AUC    champion {out['auc_champion']:.4f}  moyenne du MCS {out['auc_ensemble']:.4f}")


@audit_app.command(name="cb-decisions")
def audit_cb_decisions_cmd() -> None:
    """Décisions de banques centrales probablement manquées (CO25) : trous plus longs que la cadence des réunions."""
    from patrick.data import econ_calendar
    from patrick.tracking import db as trackdb

    conn = trackdb.connect()
    try:
        gaps = econ_calendar.decision_gaps(conn)
        seen = econ_calendar.decisions(conn)
    finally:
        conn.close()
    typer.echo(f"{len(seen)} décision(s) reconnue(s).")
    for g in gaps:
        typer.echo(f"  {g['label']} : rien entre le {g['after']} et le {g['before']} ({g['days']} jours)")
    if not gaps:
        typer.echo("Aucun trou suspect.")


@research_app.command(name="pairs")
def research_pairs_cmd(
    symbol: list[str] = typer.Option(None, "--symbol", help="Actif (répétable ; au moins 3)"),  # noqa: B008
    q_max: float = typer.Option(0.10, "--q-max", help="Seuil de Benjamini-Hochberg"),
) -> None:
    """Paires cointégrées parmi les actifs donnés (FO25) : Engle-Granger, couverture, demi-vie, correction du nombre de paires."""
    from patrick.analysis import pairs_scan
    from patrick.wealth import prices as wealth_prices

    symbols = list(symbol or [])
    if len(symbols) < 3:
        typer.echo("Donner au moins trois actifs (--symbol A --symbol B --symbol C).")
        raise typer.Exit(code=1)
    provider = wealth_prices.make_provider(allow_network=True)
    pairs = pairs_scan.scan({s: provider(s) for s in symbols}, q_max=q_max)
    n_pairs = len(symbols) * (len(symbols) - 1) // 2
    typer.echo(f"{len(pairs)} paire(s) retenue(s) sur {n_pairs} testée(s) (q ≤ {q_max}).")
    for r in pairs:
        typer.echo(f"  {r['a']} / {r['b']} : couverture {r['hedge']:.2f}, demi-vie {r['half_life']:.0f} séances, q = {r['q']:.3f} ({r['n']} séances)")


@audit_app.command(name="signal")
def audit_signal_cmd(
    alpha: float = typer.Option(0.10, "--alpha", help="Niveau Benjamini-Hochberg sur l'ensemble des paires"),
) -> None:
    """Signal de chaque paire cible-horizon en regroupant ses runs (prédictions du holdout) : AUC et test qui ne comparent chaque score qu'aux
    scores passés (sans biais de fenêtre courte, chevauchement des horizons compris, ADR 0060) et correction Benjamini-Hochberg sur toutes les paires. Écrit la table
    `pooled_signal` lue par la Synthèse et les cartes de lots ; ne modifie ni run ni prédiction."""
    from patrick.tracking import db as trackdb
    from patrick.tracking import pooled_signal

    conn = trackdb.connect()
    try:
        rows = pooled_signal.compute_all(conn, alpha=alpha)
        pooled_signal.save(conn, rows)
    finally:
        conn.close()
    significant = [r for r in rows if r["significant"]]
    typer.echo(f"[SIGNAL] {len(rows)} paires cible-horizon testées, {len(significant)} significatives (BH {alpha:.2f}).")
    for item in pooled_signal.class_summary(rows):
        auc = "—" if item["auc"] is None else f"{item['auc']:.3f}"
        typer.echo(f"  {item['class']:<26} AUC regroupée moyenne {auc}  paires {item['n_pairs']:>4}  significatives {item['n_significant']:>3}")
    for row in significant[:15]:
        typer.echo(f"  q={row['q_value']:.3f}  AUC {row['auc']:.3f}  {row['target']} h={row['horizon']}  ({row['n_runs']} run(s))")


@app.command(name="notify-night")
def notify_night_cmd(dry_run: bool = typer.Option(False, "--dry-run", help="Affiche le résumé sans notification")) -> None:
    """Fin de nuit (A15) : notification Windows si la nuit a échoué ou été partielle, si des champions ont été remplacés ou si des fonds sont
    à l'arrêt sur leur seuil de perte. Rien sans histoire ; désactivable (préférence notify_night). Ne fait jamais échouer la nuit."""
    from patrick.desktop import prefs
    from patrick.system import night_status, notify
    from patrick.tracking import db as trackdb

    conn = trackdb.connect()
    try:
        lines = notify.night_summary(conn, night_status.night_status())
    finally:
        conn.close()
    if not lines:
        typer.echo("[NOTIFY] rien à signaler.")
        return
    typer.echo("[NOTIFY] " + " ".join(lines))
    if not dry_run and prefs.get_bool(prefs.KEY_NOTIFY_NIGHT):
        notify.toast("PATRICK : nuit à regarder", " ".join(lines))
    if not dry_run:
        notify.phone("Nuit à regarder", f"Points à voir : {len(lines)}. Le détail est dans l'application.")


@app.command(name="explain-night")
def explain_night_cmd(runs_dir: str = typer.Option(None, "--runs-dir", help="Dossier des journaux (défaut : runs/ de l'application)")) -> None:
    """Dernière nuit : ce qui a été fait, sauté et reporté, pourquoi, et quand ce sera repris. Lit les journaux, ne lance rien."""
    from pathlib import Path

    from patrick.system import night_history, night_report

    folder = Path(runs_dir) if runs_dir else None
    report = night_report.build(folder)
    for line in night_report.lines(report):
        typer.echo(line)
    left = night_report.countdown(report)
    if left:
        typer.echo(f"Heure limite dans {left['seconds_left'] / 3600:.1f} h" + (f", {left['left']} modèle(s) restant(s) sur {left['total']}" if left["total"] else "") + ".")
    for row in night_history.phase_medians(night_history.history(folder)):
        usual = f"habituellement {row['median'] / 60:.0f} min ({row['n']} nuits)" if row["median"] is not None else f"pas de médiane ({row['n']} nuit(s))"
        typer.echo(f"  {row['name']} : {(row['seconds'] or 0) / 60:.0f} min{' (coupée)' if row['cut'] else ''}, {usual}{' : plus longue' if row['slow'] else ''}")


@app.command(name="simulate-night")
def simulate_night_cmd(
    start: str = typer.Option(None, "--start", help="Début simulé, heure locale (AAAA-MM-JJTHH:MM) ; défaut : maintenant"),
    seconds: float = typer.Option(None, "--seconds", help="Durée d'un modèle, en secondes ; défaut : celle des dernières nuits"),
    show: bool = typer.Option(False, "--list", help="Affiche chaque modèle, dans l'ordre de passage"),
) -> None:
    """Simulation à blanc d'une nuit : quels modèles seraient calculés, sautés ou reportés, et en combien de temps. Ne calcule rien."""
    from patrick.core.clock import local_now
    from patrick.live import plan
    from patrick.system import night_status

    now = night_status._local(start.replace("T", " ") + ":00") if start else local_now()
    pace = seconds or plan.seconds_per_model()
    if not pace:
        typer.echo("Durée d'un modèle inconnue sur ce PC (aucune nuit dans les journaux) : précisez --seconds.")
        raise typer.Exit(1)
    limit = night_status.deadline(now)
    out = plan.simulate(now=now, stop_at=limit, seconds_per_model=pace)
    typer.echo(f"Nuit simulée à partir du {now:%d/%m à %H:%M}, {f'{pace:.1f}'.replace('.', ',')} s par modèle, heure limite {limit:%d/%m à %H:%M}. Rien n'est calculé.")
    for label, part in (("Modèles des fonds", out["funds"]), ("Autres modèles", out["rest"])):
        typer.echo(f"{label} : {len(part['models'])} à calculer sur {part['total']}, {part['up_to_date']} déjà à jour, {part['paused']} en pause, "
                   f"{part['deferred']} reporté(s) à l'heure limite.")
        for m in part["models"] if show else ():
            typer.echo(f"  {m['target']} h{m['horizon']}{' (suivi)' if m.get('followed') else ' (en retard)' if m['late'] else ''}")
    typer.echo(f"Challengers en ombre : {out['shadows']['n']} à calculer, dont {out['shadows']['deferred']} reporté(s).")
    hours = f"{out['seconds'] / 3600:.1f}".replace(".", ",")
    typer.echo(f"Durée prévue : {hours} h, fin le {out['ends_at'].astimezone(night_status.TZ):%d/%m à %H:%M}.")


@audit_app.command(name="fx-gap")
def audit_fx_gap_cmd(
    horizon: int = typer.Option(1, "--horizon", help="Horizon des runs de change comparés"),
    min_live: int = typer.Option(20, "--min-live", help="Jugements réels minimum pour qu'un run compte"),
) -> None:
    """Écart entre l'exactitude directionnelle du holdout et celle du réel des cibles de change, par règle d'alignement (ADR 0007). Lecture
    seule. La règle 1 montrait 15 points d'écart ; la règle 2 doit le ramener à l'ordre de grandeur des autres classes."""
    from patrick.audit.fx_gap import fx_gap
    from patrick.tracking import db as trackdb

    conn = trackdb.connect()
    try:
        report = fx_gap(conn, horizon=horizon, min_live=min_live)
    finally:
        conn.close()
    if not report["rules"]:
        typer.echo("[FX] aucun run de change terminé à cet horizon.")
    for rule, r in report["rules"].items():
        if not r["runs"]:
            typer.echo(f"[FX] règle {rule} : aucun run avec au moins {min_live} jugements réels ({r['too_young']} trop jeune(s)).")
            continue
        typer.echo(f"[FX] règle {rule} : {r['runs']} run(s), holdout {r['holdout_acc']:.1%} (n={r['holdout_n']}), "
                   f"réel {r['live_acc']:.1%} (n={r['live_n']}), écart {r['gap_points']:+.1f} points ; {r['too_young']} trop jeune(s).")


@audit_app.command(name="panel-backfill")
def audit_panel_backfill_cmd(
    limit: int = typer.Option(0, "--limit", help="Nombre maximal d'essais traités (0 = tous)"),
) -> None:
    """Rattrape le panneau de métriques (ADR 0023 : AUC_dir, Brier_up, MCC_4cls, Acc_dir_p) des meilleurs essais et des champions évalués
    avant qu'il existe, recalculé pli par pli depuis leurs prédictions en base. Ajoute des lignes à `fold_metric`, n'en modifie aucune ;
    une deuxième passe ne fait rien. Lancé aussi chaque nuit après les prédictions du jour."""
    from patrick.tracking import db as trackdb
    from patrick.tracking import metric_backfill

    conn = trackdb.connect()
    try:
        report = metric_backfill.backfill(conn, limit=limit or None,
                                          progress=lambda done, total: typer.echo(f"  {done}/{total} essais..."))
    finally:
        conn.close()
    typer.echo(f"[PANNEAU] {report['n_trials']} essai(s) à compléter, {report['n_touched']} complété(s), "
               f"{report['n_rows']} mesure(s) ajoutée(s) en {report['seconds']:.0f} s.")


@audit_app.command(name="placebo-panel")
def audit_placebo_panel_cmd(
    group: str = typer.Option("asia", "--group", help="asia | controls | all (Asie + témoins) | fx | futures | us | europe | americas | crypto | volatility | every_class (toutes les classes)"),
    horizons: str = typer.Option("1,3", "--horizons", help="Horizons des runs, séparés par des virgules"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Affiche les runs sans rien mettre en file"),
    start_worker: bool = typer.Option(False, "--start-worker", help="Lance aussi un worker détaché (sinon les runs attendent le prochain worker)"),
) -> None:
    """Met en file un petit panel de runs légers pour obtenir leur placebo de décalage (ADR 0008, 0013) : les mêmes réglages sur le
    holdout avec toutes les variables retardées d'un jour de plus. Un signal qui s'effondre repose sur l'information du jour même.
    Les runs passent par la file ordinaire (un worker est lancé si besoin) ; lis le résultat avec `audit placebo-report`."""
    from patrick.audit import placebo as audit_placebo

    try:
        hs = tuple(sorted({int(h) for h in horizons.split(",") if h.strip()}))
        names = audit_placebo.enqueue(group, hs or audit_placebo.PANEL_HORIZONS, dry_run=dry_run, start_worker=start_worker)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if not names:
        typer.echo("Rien à mettre en file : toutes les cibles du panel sont déjà en file ou en cours.")
        return
    typer.echo(("[dry-run] " if dry_run else "[EN FILE] ") + f"{len(names)} run(s) : " + ", ".join(names))
    if not dry_run and not start_worker:
        typer.echo("Aucun worker lancé : démarre-le avec `patrick worker` (ou soumets un run depuis la page web) pour que la file avance.")


@audit_app.command(name="placebo-report")
def audit_placebo_report_cmd(
    group: str = typer.Option(None, "--group", help="asia | controls | all | fx | futures | us | europe | americas | crypto | volatility | every_class (défaut : tous les runs qui ont un placebo)"),
    show_coverage: bool = typer.Option(False, "--coverage", help="Affiche aussi, par classe d'actifs, les runs terminés et ceux qui ont un placebo (court : horizon <= 3 jours)"),
) -> None:
    """Résultat du placebo de décalage : par run puis par classe d'actifs et horizon, AUC réelle contre AUC avec les variables retardées d'un jour
    de plus, et part des runs au verdict « jour même » (signal qui repose sur l'information du jour)."""
    from patrick.audit import placebo as audit_placebo
    from patrick.tracking import db as trackdb

    conn = trackdb.connect()
    try:
        rows = audit_placebo.report(conn, group)
        covered = audit_placebo.coverage(conn) if show_coverage else []
    finally:
        conn.close()
    if covered:
        typer.echo("Couverture du placebo par classe d'actifs :")
        for item in covered:
            flag = "" if item["with_short_placebo"] else "   <- aucun placebo à horizon court : classe non auditée"
            typer.echo(f"  {item['class']:<24} {item['runs']:>5} run(s)  placebo {item['with_placebo']:>3}  dont court {item['with_short_placebo']:>3}{flag}")
        typer.echo("")
    if not rows:
        typer.echo("Aucun run n'a encore de placebo (lance `patrick audit placebo-panel`, puis attends la fin des runs).")
        return
    for row in rows:
        real = "—" if row["auc_real"] is None else f"{row['auc_real']:.3f}"
        lag = "—" if row["auc_lag1"] is None else f"{row['auc_lag1']:.3f}"
        typer.echo(f"  {row['target']:<12} h={row['horizon']:<3} AUC réelle {real}  retardée {lag}  verdict {row['verdict'] or '—'}")
    typer.echo("")
    typer.echo("Par classe et horizon :")
    for item in audit_placebo.summarize(rows):
        typer.echo(f"  {item['class']:<24} h={item['horizon']:<3} {item['n']} run(s)  AUC réelle {item['auc_real']:.3f}  retardée {item['auc_lag1']:.3f}"
                   f"  « jour même » : {item['share_same_day']:.0%}")


@audit_app.command(name="tickers")
def audit_tickers_cmd(
    scope: str = typer.Option("all", "--scope", help="default | equities | extended | all"),
    output: str = typer.Option(None, "--output", help="Fichier markdown de sortie (défaut : stdout)"),
    workers: int = typer.Option(8, "--workers", help="Requêtes Yahoo en parallèle"),
) -> None:
    """Vérifie en direct que Yahoo sert chaque ticker yfinance de l'univers :
    historique non vide, frais (<= 7 séances), profond (>= 750 séances).
    Lecture seule ; ne modifie aucune configuration."""
    from patrick.config import defaults as D
    from patrick.config import equity_universe as EQ
    from patrick.config import universe_extension as UX
    from patrick.data import ticker_check

    pools = {
        "default": [s for s, _, src in D.DEFAULT_TARGET_CHOICES if src == "yfinance"],
        "equities": sorted(EQ.equity_symbols()),
        "extended": [s for s, _, _ in UX.extended_target_choices() if s not in EQ.equity_symbols()],
    }
    if scope not in (*pools, "all"):
        raise typer.BadParameter(f"scope inconnu : {scope}")
    symbols = [s for k, v in pools.items() if scope in (k, "all") for s in v]
    report = ticker_check.render_markdown(ticker_check.check_many(symbols, workers=workers))
    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write(report + "\n")
        typer.echo(f"Rapport écrit : {output}")
    else:
        typer.echo(report)


@research_app.command(name="event-study")
def research_event_study_cmd(
    ticker: str = typer.Option(..., "--ticker", help="Actif étudié (ticker yfinance)"),
    events: str = typer.Option(None, "--events", help="CSV : published_at[,label][,group]"),
    earnings: bool = typer.Option(False, "--earnings", help="Publications de résultats Yahoo (groupes beat/miss)"),
    benchmark: str = typer.Option("^GSPC", "--benchmark", help="Indice du modèle de marché"),
    model: str = typer.Option("market", "--model", help="market | market_adjusted | constant_mean"),
    pre: int = typer.Option(-5, "--pre", help="Début de la fenêtre d'événement (séances)"),
    post: int = typer.Option(20, "--post", help="Fin de la fenêtre d'événement (séances)"),
    start: str = typer.Option("2005-01-01", "--start", help="Début de l'historique de prix"),
    title: str = typer.Option(None, "--title", help="Titre du rapport"),
    output: str = typer.Option(None, "--output", help="Fichier markdown de sortie (défaut : stdout)"),
) -> None:
    """Étude d'événements (MacKinlay) : rendements anormaux autour de
    publications horodatées, J0 = première séance dont la clôture suit
    strictement la publication."""
    from patrick.data.sources.yfinance_source import download_one
    from patrick.research import event_sources
    from patrick.research import event_study as es

    if bool(events) == earnings:
        raise typer.BadParameter("indiquer exactement une source : --events FICHIER ou --earnings")
    ev = event_sources.yahoo_earnings(ticker) if earnings else event_sources.read_events_csv(events)
    prices = download_one(ticker, start)
    bench = download_one(benchmark, start) if model != "constant_mean" else None
    if prices is None or (model != "constant_mean" and bench is None):
        typer.echo("Historique de prix indisponible.")
        raise typer.Exit(code=1)
    kwargs = {"benchmark": bench, "model": model, "event_window": (pre, post)}
    groups = {"tous": es.run_event_study(prices, list(ev["published_at"]), labels=list(ev["label"]), **kwargs)}
    for name, sub in ev.groupby("group", sort=True):
        if ev["group"].nunique() > 1:
            groups[str(name)] = es.run_event_study(prices, list(sub["published_at"]), labels=list(sub["label"]),
                                                   **kwargs)
    report = es.render_markdown(groups, title or f"Étude d'événements -- {ticker} vs {benchmark}")
    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write(report + "\n")
        typer.echo(f"Rapport écrit : {output}")
    else:
        typer.echo(report)


@research_app.command(name="alpha-campaign-run")
def research_alpha_campaign_run_cmd(
    symbols: str = typer.Option(..., "--symbols", help="Valeurs séparées par des virgules (ex. NEX.PA,RXL.PA)"),
    template: str = typer.Option("configs/examples/mc_pa_alpha.yaml", "--template", help="Configuration alpha servant de modèle"),
    config_dir: str = typer.Option("runs/alpha_campaign/configs", "--config-dir", help="Dossier des configurations générées"),
    log_dir: str = typer.Option("runs/alpha_campaign/logs", "--log-dir", help="Dossier des journaux (un par valeur)"),
    rerun: bool = typer.Option(False, "--rerun", help="Relancer aussi les valeurs déjà terminées (défaut : les sauter)"),
) -> None:
    """Campagne alpha : un run par valeur, l'un après l'autre (protocole : docs/research/alpha-campagne-*.md).
    Un run qui échoue n'arrête pas la campagne ; relancer la commande saute ce qui est déjà terminé."""
    from pathlib import Path

    import yaml

    from patrick.research import alpha_campaign as ac

    names = [s.strip() for s in symbols.split(",") if s.strip()]
    with open(template, encoding="utf-8") as f:
        base = yaml.safe_load(f)
    paths = ac.write_configs(base, names, Path(config_dir))
    typer.echo(f"{len(paths)} configuration(s) écrite(s) dans {config_dir}")
    for out in ac.run_campaign(paths, Path(log_dir), skip_done=not rerun):
        state = "déjà terminé" if out["skipped"] else ("ok" if out["returncode"] == 0 else f"ÉCHEC (code {out['returncode']})")
        typer.echo(f"  {Path(out['config']).stem:<20} {state}")


@research_app.command(name="alpha-campaign-report")
def research_alpha_campaign_report_cmd(
    symbols: str = typer.Option(..., "--symbols", help="Toute la famille, y compris les valeurs déjà exécutées avant la campagne"),
    q: float = typer.Option(0.10, "--q", help="Seuil Benjamini-Hochberg"),
    cost_bps: float = typer.Option(10.0, "--cost-bps", help="Coût par jambe en points de base"),
    title: str = typer.Option("Campagne alpha", "--title"),
    output: str = typer.Option(None, "--output", help="Fichier markdown (défaut : stdout)"),
) -> None:
    """Rapport de campagne : applique à la lettre le critère de découverte du protocole."""
    from patrick.research import alpha_campaign as ac

    names = [s.strip() for s in symbols.split(",") if s.strip()]
    conn = trackdb.connect()
    try:
        report = ac.evaluate_campaign(conn, names, q=q, cost_bps=cost_bps)
    finally:
        conn.close()
    text = ac.render_markdown(report, title=title)
    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        typer.echo(f"Rapport écrit : {output} ({report['n_discoveries']} découverte(s) sur m = {report['m']})")
    else:
        typer.echo(text)


@champions_app.command(name="list")
def champions_list_cmd() -> None:
    """Le modèle en titre de chaque (cible, horizon) déjà départagé."""
    from patrick.tracking import champions
    from patrick.validation import metric_panel

    conn = trackdb.connect()
    try:
        rows = champions.list_champions(conn, with_panel=True)
        if not rows:
            typer.echo("Aucun modèle en titre enregistré (lance `patrick champions init`).")
            return
        for r in rows:
            panel = r.get("holdout_panel") or {}
            score = ("holdout " + " · ".join(f"{k} {metric_panel.fmt(k, panel.get(k))}" for k in metric_panel.PANEL_KEYS)
                     if metric_panel.has_any(panel) else "sans duel")
            typer.echo(f"{r['target']:<12} h={r['horizon']:<4} {r['run_id']:<32} {r['algo'] or '?':<13} "
                       f"N={r['n_features'] or '?':<3} {r['reason']:<15} {score}")
    finally:
        conn.close()


@champions_app.command(name="history")
def champions_history_cmd(
    target: str = typer.Option(..., "--target", help="Cible (ex. ^GSPC)"),
    horizon: int = typer.Option(None, "--horizon", help="Horizon en jours (défaut : tous)"),
) -> None:
    """Les modèles remplacés ou rejetés d'une cible, avec le score de leur duel."""
    import json

    from patrick.tracking import champions

    conn = trackdb.connect()
    try:
        rows = champions.list_archive(conn, target, horizon)
        if not rows:
            typer.echo("Aucun modèle archivé.")
        for r in rows:
            duel = json.loads(r["duel_json"]) if r["duel_json"] else None
            detail = (f"duel : titre {duel['champion']['f1_dir']:.4f} vs challenger {duel['challenger']['f1_dir']:.4f}"
                      if duel else "sans duel")
            typer.echo(f"{r['decided_at']}  h={r['horizon']:<4} {r['role']:<20} {r['run_id']:<32} "
                       f"{r['algo'] or '?':<13} N={r['n_features'] or '?':<3} {detail}")
    finally:
        conn.close()


@app.command(name="why")
def why_cmd(
    target: str = typer.Argument(..., help="Cible (ex. ^GSPC)"),
    horizon: int = typer.Argument(..., help="Horizon en jours"),
) -> None:
    """Pourquoi ce modèle tient le titre : depuis quand, contre qui, selon quelle règle. Lecture seule."""
    from patrick.tracking import champion_why

    conn = _read_only_db()
    try:
        for line in champion_why.lines(champion_why.explain(conn, target, horizon)):
            typer.echo(line)
    except champion_why.UnknownTarget as exc:
        if exc.horizons:
            typer.echo(f"{exc} n'a pas de modèle en titre à l'horizon {horizon}. Horizons connus : {', '.join(map(str, exc.horizons))}.")
        else:
            typer.echo(f"Aucun modèle en titre pour {exc}." + (f" Noms proches : {', '.join(exc.close)}." if exc.close else ""))
        raise typer.Exit(code=1) from None
    finally:
        conn.close()


@app.command(name="doctor")
def doctor_cmd() -> None:
    """État de l'installation : Python, dépendances, clés (présentes ou non), disques, tâches Windows, base. Ne modifie rien."""
    from patrick.system import doctor

    report = doctor.report()
    for line in doctor.lines(report):
        typer.echo(line)
    if doctor.worst(report) == "error":
        raise typer.Exit(code=1)


@champions_app.command(name="init")
def champions_init_cmd(
    apply: bool = typer.Option(False, "--apply", help="Appliquer (défaut : simulation, rien n'est modifié)"),
) -> None:
    """Désigne un modèle en titre par (cible, horizon) parmi les runs existants :
    le champion explicite s'il existe, sinon le plus récent (celui que l'app
    utilise déjà). Les autres modèles de la paire sont archivés (fiche
    descriptive) puis leurs données lourdes supprimées. Pas de duel rétroactif.
    Refusé tant qu'un worker tourne : les suppressions ne doivent jamais
    concurrencer un run."""
    from patrick.tracking import champions
    from patrick.tracking import jobs as jobs_db

    conn = trackdb.connect()
    try:
        plan = champions.plan_initialization(conn)
        for item in plan:
            origin = "champion explicite" if item["explicit"] else "le plus récent"
            typer.echo(f"{item['target']:<12} h={item['horizon']:<4} garde {item['keep']} ({origin}), "
                       f"remplace {len(item['supersede'])} ancien(s) modèle(s)")
        n_superseded = sum(len(i["supersede"]) for i in plan)
        if not apply:
            typer.echo(f"Simulation : {len(plan)} paire(s), {n_superseded} modèle(s) à archiver puis supprimer. "
                       "Rien n'a été modifié -- relance avec --apply pour appliquer.")
            return
        running = conn.execute("SELECT COUNT(*) FROM job WHERE status = 'running'").fetchone()[0]
        if running or jobs_db.worker_is_alive(conn):
            typer.echo("Un run est en cours : initialisation refusée, relance-la quand plus aucun run ne tourne.")
            raise typer.Exit(code=1)
        summary = champions.apply_initialization(conn, plan)
        typer.echo(f"Fait : {summary['promoted']} modèle(s) mis en titre, {summary['superseded']} archivé(s) "
                   "puis supprimé(s).")
    finally:
        conn.close()


@champions_app.command(name="repair-sync")
def champions_repair_sync_cmd(
    apply: bool = typer.Option(False, "--apply", help="Appliquer (défaut : simulation en lecture seule, rien n'est modifié)"),
) -> None:
    """Rend leur titre aux champions écrasés par un run revenu de l'autre PC (avant la PR 167, un champion détrôné et élagué ici
    revenait par la synchronisation), puis élague à nouveau les runs élagués revenus. Voir `tracking/champion_repair.py`.
    La simulation ouvre la base en lecture seule. L'application est refusée tant qu'un worker tourne ou qu'un échange avec
    l'autre PC est en cours : les suppressions ne doivent jamais concurrencer un run."""
    import sqlite3
    from pathlib import Path

    from patrick.sync import core as sync_core
    from patrick.tracking import champion_repair
    from patrick.tracking import jobs as jobs_db

    db_path = paths.db_path()
    if not apply:
        conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            plan = champion_repair.plan(conn)
            n_predictions = champion_repair.count_predictions(conn, plan["returned"] + [c["zombie"] for c in plan["cells"]])
        finally:
            conn.close()
        _echo_repair_plan(plan)
        typer.echo(f"Simulation : {len(plan['cells'])} titre(s) rendu(s), {len(plan['kept'])} cellule(s) laissée(s) telle(s) quelle(s), "
                   f"{len(plan['cells']) + len(plan['returned'])} run(s) à élaguer ({n_predictions} prédiction(s)). Rien n'a été modifié -- "
                   "relance avec --apply pour appliquer, worker arrêté.")
        return
    conn = trackdb.connect()
    try:
        running = conn.execute("SELECT COUNT(*) FROM job WHERE status = 'running'").fetchone()[0]
        if running or jobs_db.worker_is_alive(conn):
            typer.echo("Un run est en cours : réparation refusée, relance-la quand plus aucun run ne tourne.")
            raise typer.Exit(code=1)
        try:
            with sync_core.exchange_lock():
                plan = champion_repair.plan(conn)
                _echo_repair_plan(plan)
                undo = champion_repair.save_champions(conn, db_path)
                summary = champion_repair.apply(conn)
        except sync_core.SyncError as exc:
            typer.echo(f"Réparation refusée : {exc}. Relance-la quand l'échange est fini.")
            raise typer.Exit(code=1) from exc
        for failure in summary["failed"]:
            typer.echo(f"Échec sur {failure['run_id']} : {failure['error']}")
        typer.echo(f"Fait : {len(summary['restored'])} titre(s) rendu(s), {len(summary['restored']) + len(summary['pruned'])} run(s) "
                   f"élagué(s), {len(summary['failed'])} échec(s). Champions d'avant : {undo}")
        if summary["failed"]:
            raise typer.Exit(code=1)
    finally:
        conn.close()


@champions_app.command(name="retire-macro")
def champions_retire_macro_cmd(
    expect: int = typer.Option(None, "--expect", help="Appliquer, si le nombre de titres est bien celui-ci (défaut : simulation)"),
    undo: str = typer.Option(None, "--undo", help="Rendre les titres depuis le fichier écrit par le retrait"),
) -> None:
    """Retire leur titre aux champions à cible macro (FRED), sans supprimer ni run, ni modèle, ni prédiction. Voir
    `tracking/champion_retire.py`. La simulation ouvre la base en lecture seule. L'écriture est refusée tant qu'un worker tourne ou qu'un
    échange avec l'autre PC est en cours."""
    import sqlite3
    from pathlib import Path

    from patrick.sync import core as sync_core
    from patrick.tracking import champion_retire
    from patrick.tracking import jobs as jobs_db

    db_path = paths.db_path()
    if expect is None and undo is None:
        conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            rows = champion_retire.plan(conn)
        finally:
            conn.close()
        for row in rows:
            typer.echo(f"{row['target']:<14} h={row['horizon']:<4} {row['run_id']} (essai {row['trial_id']})")
        typer.echo(f"Simulation : {len(rows)} titre(s) à retirer. Rien n'a été modifié -- relance avec --expect {len(rows)} pour appliquer.")
        return
    conn = trackdb.connect()
    try:
        running = conn.execute("SELECT COUNT(*) FROM job WHERE status = 'running'").fetchone()[0]
        if running or jobs_db.worker_is_alive(conn):
            typer.echo("Un run est en cours : refusé, relance la commande quand plus aucun run ne tourne.")
            raise typer.Exit(code=1)
        try:
            with sync_core.exchange_lock():
                if undo is not None:
                    typer.echo(f"Fait : {champion_retire.restore(conn, undo)} titre(s) rendu(s).")
                    return
                done = champion_retire.apply(conn, db_path, expect)
        except (sync_core.SyncError, ValueError) as exc:
            typer.echo(f"Refusé, rien n'a été modifié : {exc}.")
            raise typer.Exit(code=1) from exc
        typer.echo(f"Fait : {done['retired']} titre(s) retiré(s), {done['left']} champion(s) restant(s). Retour arrière : {done['undo']}")
    finally:
        conn.close()


@champions_app.command(name="restore-models")
def champions_restore_models_cmd(
    apply: bool = typer.Option(False, "--apply", help="Copier les fichiers (défaut : simulation, rien n'est écrit)"),
    every_run: bool = typer.Option(False, "--all", help="Tous les runs sans fichier de modèle, pas seulement les champions"),
    folder: str = typer.Option(None, "--from", help="Dossier partagé (défaut : celui de Réglages > Partage)"),
) -> None:
    """Rapporte du partage les fichiers de modèle qui manquent ici : un champion sans son fichier ne prédit plus. Chaque modèle est contrôlé
    (empreinte du contenu, fiche identique à l'essai d'ici) avant d'être rangé. Rien n'est remplacé ni supprimé. Voir `sync/model_restore.py`."""
    import contextlib
    import sqlite3
    from pathlib import Path

    from patrick.sync import core as sync_core
    from patrick.sync import model_restore
    from patrick.sync import tree as sync_tree

    folder = folder or sync_core.configured_folder()
    if not folder:
        typer.echo("Aucun dossier partagé : le régler dans Réglages > Partage, ou l'indiquer avec --from.")
        raise typer.Exit(code=1)

    def progress(done: int, total: int) -> None:
        if done % 50 == 0 or done == total:
            typer.echo(f"  {done}/{total} modèle(s) {'copié(s)' if apply else 'contrôlé(s)'}")

    # la simulation ouvre la base en lecture seule ; l'application n'y écrit que pour un essai dont le chemin change
    conn = trackdb.connect() if apply else sqlite3.connect(Path(paths.db_path()).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        with sync_core.exchange_lock() if apply else contextlib.nullcontext():
            result = model_restore.run(conn, folder, write=apply, every_run=every_run, progress=progress)
    except (sync_core.SyncError, sync_tree.TreeError, sqlite3.Error, OSError) as exc:
        typer.echo(f"Arrêté : {exc}. Les modèles déjà rangés sont complets ; relancer la commande reprend la suite.")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    _echo_restored(result, apply=apply, every_run=every_run)


@champions_app.command(name="without-model")
def champions_without_model_cmd(
    folder: str = typer.Option(None, "--from", help="Dossier partagé où chercher aussi (défaut : celui de Réglages > Partage)"),
) -> None:
    """Liste les champions dont le fichier de modèle n'est nulle part (ni ici, ni sur le partage) et le lancement qui les remplacerait. Lecture seule :
    ne copie rien et ne lance aucun entraînement."""
    import sqlite3
    from pathlib import Path

    from patrick.sync import core as sync_core
    from patrick.sync import model_restore
    from patrick.sync import tree as sync_tree

    if problem := paths.data_root_problem():
        typer.echo(problem)
        raise typer.Exit(code=1)
    folder = folder or sync_core.configured_folder()
    conn = sqlite3.connect(Path(paths.db_path()).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        where = "ni ici, ni sur le partage" if folder else "ici (aucun dossier partagé réglé : il n'a pas été regardé)"
        try:
            lost = model_restore.lost_for_good(conn, folder)
        except (sync_core.SyncError, sync_tree.TreeError, OSError) as exc:
            where = f"ici (partage illisible : {exc})"
            lost = model_restore.lost_for_good(conn)
    finally:
        conn.close()
    typer.echo(f"{len(lost)} champion(s) sans fichier de modèle {where}.")
    launches = {"relaunch": "bouton « Relancer » de la page /runs/{run_id}", "new": "sa configuration n'est plus dans la base : nouveau run depuis /ml",
                "none": "cible retirée, rien à relancer"}
    for t in lost:
        typer.echo(f"  {t['symbol']} h={t['horizon']} {t['algo'] or '?'} : {launches[t['launch']].format(run_id=t['run_id'])}")
    if lost:
        typer.echo("Rien n'a été lancé.")


def _echo_restored(result: dict, *, apply: bool, every_run: bool) -> None:
    lost = sum(len(result[key]) for key in ("found", "absent", "refused"))
    typer.echo(f"{lost} {'run(s)' if every_run else 'champion(s)'} sans fichier de modèle ici, sur {result['examined']} regardé(s).")
    for label, items in (("absent du partage", result["absent"]), ("refusé", result["refused"])):
        for item in items:
            typer.echo(f"  {label} : {item['symbol']} h={item['horizon']} {item['run_id']}"
                       + (f" ({item['problem']})" if "problem" in item else ""))
    size = f"{sum(i['size'] for i in result['found']) / 1e6:.1f}".replace(".", ",")
    typer.echo(f"{len(result['found'])} modèle(s) {'rapporté(s)' if apply else 'récupérable(s), contrôlés un par un'} ({size} Mo), "
               f"{len(result['absent'])} absent(s) du partage, {len(result['refused'])} refusé(s).")
    if moved := sum(i["move"] for i in result["found"]):
        typer.echo(f"{moved} chemin(s) {'corrigé(s)' if apply else 'à corriger'} dans la base : ces modèles étaient attendus hors du dossier des modèles.")
    if not apply:
        typer.echo("Simulation : rien n'a été écrit. Relancer avec --apply pour copier les fichiers.")


def _echo_repair_plan(plan: dict) -> None:
    for c in plan["cells"]:
        depth = f", en remontant {c['depth']} remplacement(s) de plus" if c["depth"] else ""
        drift = "" if c["drift_reference"] else ", sans référence de dérive"
        typer.echo(f"{c['target']:<12} h={c['horizon']:<4} {c['zombie']} -> {c['heir']}{depth}{drift}")
    for c in plan["kept"]:
        typer.echo(f"{c['target']:<12} h={c['horizon']:<4} {c['zombie']} reste en titre : {c['problem']}")


@sync_app.command(name="push")
def sync_push_cmd(
    to: str = typer.Option("github", "--to", help="'github' (release data-latest du dépôt) ou un dossier "
                                                  "(ex. Google Drive synchronisé)"),
    include_personal: bool = typer.Option(False, "--include-personal", help="Dossier privé uniquement : "
                                          "inclut aussi le patrimoine et les fonds (jamais vers GitHub)"),
    repo: str = typer.Option(None, "--repo", help="Dépôt GitHub (défaut : celui du dossier courant)"),
    force: bool = typer.Option(False, "--force", help="Écraser un partage dont ce PC n'a pas fusionné le contenu"),
) -> None:
    """Publie la base (sans patrimoine ni fonds perso), les modèles et le magasin de données."""
    from patrick.sync import core as sync

    if to != "github" and not force:
        stamp = sync.remote_stamp(to)
        if stamp is not None and stamp["sha"] != sync.load_state().get("remote_sha"):
            typer.echo(f"Refusé : le partage ({stamp['runs']} run(s), publié le {stamp['created_at']}) contient des "
                       "données que ce PC n'a pas fusionnées, elles seraient écrasées. Lance `patrick sync auto` "
                       "(fusion puis publication), ou --force pour écraser quand même.")
            raise typer.Exit(code=1)
    try:
        manifest = sync.push(to, include_personal=include_personal, repo=repo)
    except sync.SyncError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    uploaded = manifest.get("uploaded")               # format 2 : seulement ce qui manquait dans le dossier
    size_mb = (uploaded["bytes"] if uploaded else sum(f["size"] for f in manifest["files"].values())) / 1e6
    typer.echo(f"Publié vers {to} : {manifest['runs']} run(s), {manifest['models']['included']} modèle(s), "
               f"{manifest['store']['files']} fichier(s) de données, {size_mb:.1f} Mo "
               f"{'écrits' if uploaded else 'envoyés'}.")
    if manifest.get("legacy_assets_left"):
        typer.echo("Anciens fichiers du format précédent encore dans le dossier (à supprimer à la main) : "
                   + ", ".join(manifest["legacy_assets_left"]))
    if manifest["excluded_tables"]:
        typer.echo("Tables perso vidées dans l'export : " + ", ".join(manifest["excluded_tables"]))
    if manifest["models"]["missing"]:
        typer.echo(f"{len(manifest['models']['missing'])} modèle(s) introuvable(s) sur ce PC, non publiés.")


@sync_app.command(name="pull")
def sync_pull_cmd(
    source: str = typer.Option("github", "--from", help="'github' (release data-latest) ou un dossier"),
    force: bool = typer.Option(False, "--force", help="Accepter de perdre des runs locaux absents du partage"),
    repo: str = typer.Option(None, "--repo", help="Dépôt GitHub (défaut : celui du dossier courant)"),
) -> None:
    """Restaure le partage sur ce PC : la recherche vient du partage, le patrimoine local est conservé
    (la base locale est sauvegardée avant remplacement)."""
    from patrick.sync import core as sync
    from patrick.tracking import jobs as jobs_db

    db_path = trackdb.default_db_path()
    if os.path.exists(db_path):
        conn = trackdb.connect()
        try:
            busy = (conn.execute("SELECT COUNT(*) FROM job WHERE status = 'running'").fetchone()[0]
                    or jobs_db.worker_is_alive(conn))
        finally:
            conn.close()
        if busy:
            typer.echo("Un run est en cours : restauration refusée, relance-la quand plus aucun run ne tourne.")
            raise typer.Exit(code=1)
    try:
        result = sync.pull(source, db_path=db_path, force=force, repo=repo)
    except sync.SyncError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    typer.echo(f"Restauré (partage du {result['created_at']}) : {result['runs']} run(s), {result['models']} modèle(s), "
               f"{result['store_files']} fichier(s) de données ajouté(s).")
    if result["backup"]:
        typer.echo(f"Ancienne base sauvegardée : {result['backup']}")
    if result["personal_tables_kept"]:
        typer.echo("Patrimoine/fonds locaux conservés (" + ", ".join(result["personal_tables_kept"]) + ").")


def _sync_folder(folder: str | None) -> str:
    from patrick.sync import core as sync

    folder = folder or sync.configured_folder()
    if not folder:
        typer.echo("Aucun dossier de partage : lance d'abord `patrick sync setup --folder <dossier>`.")
        raise typer.Exit(code=1)
    return folder


_LIGHT_BLOCKERS = {"packets_off": "l'échange au fil de l'eau est coupé (`patrick sync setup --folder ... --packets`)",
                   "wealth_not_merged": "ce PC n'est pas encore passé à la fusion du patrimoine (un premier `patrick sync auto` le fait)"}


@sync_app.command(name="setup")
def sync_setup_cmd(
    folder: str = typer.Option(..., "--folder", help="Dossier partagé entre tes PC (ex. un dossier OneDrive)"),
    schedule: bool = typer.Option(False, "--schedule", help="Windows : crée aussi la tâche planifiée « PATRICK-Sync » "
                                                            "(publie ce PC toutes les heures s'il y a du neuf)"),
    wealth_reference: bool = typer.Option(None, "--wealth-reference/--no-wealth-reference",
                                          help="Ancien partage : ce PC était la RÉFÉRENCE du patrimoine. Ne sert plus "
                                               "qu'au passage à la fusion entre PC (sa copie fait foi une dernière fois). "
                                               "Défaut : inchangé"),
    packets: bool = typer.Option(None, "--packets/--no-packets",
                                 help="Échange chaque heure les runs terminés avec les autres PC, par petits fichiers, même pendant un "
                                      "entraînement (dossier `runs/` du partage). Défaut : inchangé (coupé au départ)"),
    light: bool = typer.Option(None, "--light/--no-light",
                               help="Allègement (ADR 0047) : avec l'échange par lots, une publication complète tous les 30 jours au lieu "
                                    "de chaque jour. Sans effet tant que --packets est coupé. Défaut : inchangé (coupé au départ)"),
    phone: bool = typer.Option(None, "--phone/--no-phone",
                               help="Pose chaque heure dans le dossier partagé le résumé de ce PC pour le widget iPhone : P&L des fonds, run en "
                                    "cours ou dernier run fini, gros mouvements. Défaut : inchangé (coupé au départ)"),
) -> None:
    """Enregistre le dossier de partage de CE PC (à faire une fois par PC) : `sync auto` s'en sert."""
    from patrick.core import settings
    from patrick.sync import core as sync
    from patrick.sync import packets as sync_packets

    if not os.path.isdir(folder):
        typer.echo(f"Dossier introuvable : {folder}")
        raise typer.Exit(code=1)
    updates: dict = {sync.KEY_SYNC_FOLDER: folder}
    if wealth_reference is not None:
        updates[sync.KEY_WEALTH_REFERENCE] = wealth_reference
    if packets is not None:
        updates[sync_packets.KEY_SYNC_PACKETS] = packets
    if light is not None:
        updates[sync.KEY_SYNC_LIGHT] = light
    if phone is not None:
        from patrick.webapp import phone_summary

        updates[phone_summary.KEY_SYNC_PHONE] = phone
    settings.save(updates)
    typer.echo(f"Dossier de partage enregistré : {folder}")
    if packets is not None:
        typer.echo("Échange au fil de l'eau activé : les runs terminés partent et arrivent à chaque passage de `sync auto`." if packets
                   else "Échange au fil de l'eau coupé.")
    if phone is not None:
        typer.echo("Résumé pour le téléphone activé : écrit à chaque passage horaire de `sync auto`." if phone
                   else "Résumé pour le téléphone coupé (le dernier fichier reste dans le dossier partagé).")
    if light is not None:
        mode = sync.light_mode()
        typer.echo(f"Allègement activé : une publication complète tous les {sync.LIGHT_FULL_PUSH_DAYS} jours." if mode["active"]
                   else "Allègement coupé : une publication complète par jour au plus." if not light
                   else f"Allègement demandé mais sans effet pour l'instant : {_LIGHT_BLOCKERS[mode['blocker']]}.")
    if wealth_reference is not None:
        typer.echo("Ce PC est l'ancienne référence du patrimoine : sa copie fait foi au passage à la fusion entre PC."
                   if wealth_reference else "Ce PC n'est pas l'ancienne référence du patrimoine.")
    if schedule:
        try:
            typer.echo(f"Tâche planifiée {sync.SYNC_TASK} créée : {sync.register_task()}")
        except sync.SyncError as exc:
            typer.echo(f"Tâche planifiée non créée : {exc}")
            raise typer.Exit(code=1) from exc
    typer.echo("Étape suivante : ferme PATRICK puis lance `patrick sync auto`.")


@sync_app.command(name="status")
def sync_status_cmd(folder: str = typer.Option(None, "--folder", help="Défaut : le dossier de `sync setup`")) -> None:
    """Dit ce que `sync auto` ferait, sans rien modifier."""
    from patrick.sync import core as sync
    from patrick.sync import packets as sync_packets
    from patrick.sync import reception as sync_reception

    folder = _sync_folder(folder)
    try:
        st = sync.status(folder)
        on = sync_packets.enabled() and st["folder_found"]          # partage hors d'atteinte : ce qui est en attente ne se sait pas
        pk = sync_packets.status(folder, trackdb.default_db_path()) if on else None
        rc = sync_reception.status(folder, trackdb.default_db_path()) if on else None
    except sync.SyncError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    remote = st["remote"]
    typer.echo(f"Partage : {folder}")
    typer.echo("  " + (f"{remote['runs']} run(s), publié le {remote['created_at']}" if remote
                       else "vide" if st["folder_found"] else "introuvable : Google Drive est-il lancé ?"))
    light = st["light"]
    typer.echo(f"Publication complète : au plus toutes les {st['full_push_hours']:g} h"
               + (f", prochaine possible le {st['next_full_push']}" if st["next_full_push"] else "")
               + (" (allègement actif)" if light["active"] else
                  f" (allègement demandé, sans effet : {_LIGHT_BLOCKERS[light['blocker']]})" if light["requested"] else ""))
    typer.echo(f"Ce PC : {st['local_runs']} run(s); dernier échange : {st['last_exchange'] or 'jamais'}")
    if st["wealth_merged"]:
        typer.echo("Patrimoine : fusionné avec les autres PC à chaque échange.")
    else:
        typer.echo("Patrimoine : passage à la fusion entre PC au prochain échange"
                   + (" (ce PC était la référence : sa copie fait foi)." if st["wealth_reference"] else "."))
    if sync_packets.enabled() and not st["folder_found"]:
        typer.echo("Envoi et réception au fil de l'eau : en attente du dossier partagé.")
    elif pk is None or rc is None:
        typer.echo("Envoi et réception au fil de l'eau : coupés (`patrick sync setup --packets` pour l'activer).")
    else:
        typer.echo(f"Envoi au fil de l'eau : {pk['waiting_runs']} run(s) en attente; dernier lot : "
                   + (f"n° {pk['last_number']}, le {pk['last_at']}" if pk["last_at"] else "aucun"))
        typer.echo(f"Réception au fil de l'eau : {rc['waiting']} lot(s) en attente, {rc['received']} reçu(s)"
                   + (f"; dernier le {rc['last_at']}" if rc["last_at"] else "")
                   + (f"; {rc['waiting_champions']} champion(s) dont le run n'est pas encore ici" if rc["waiting_champions"] else ""))
    todo = [label for flag, label in ((st["need_pull"], "fusionner le partage"),
                                       (st["need_push"], "publier ce PC")) if flag]
    typer.echo("À faire : " + (" puis ".join(todo) if todo else "rien, tout est à jour"))


@sync_app.command(name="auto")
def sync_auto_cmd(
    folder: str = typer.Option(None, "--folder", help="Défaut : le dossier de `sync setup`"),
    only: str = typer.Option(None, "--only", help="'pull' (fusionner seulement) ou 'push' (publier seulement)"),
    log_file: str = typer.Option(None, "--log-file", help="Ajoute le compte rendu à ce fichier (tâche planifiée)"),
    min_push_hours: float = typer.Option(None, "--min-push-hours", help="Heures minimales entre deux publications "
                                         "(défaut : réglage sync_min_push_hours, sinon 24 ; 0 = sans délai)"),
) -> None:
    """Met ce PC et le partage à niveau : fusionne ce que l'autre PC a publié, publie ce que ce PC a de neuf.
    Sûr : n'écrase jamais un run, attend la fin     Sûr : n'écrase jamais un run, attend la fin d'un entraînement, demande que PATRICK soit fermé."""
    from patrick.core import settings
    from patrick.sync import core as sync

    folder = _sync_folder(folder)
    lines: list[str] = []
    code = 0
    out: dict = {"actions": [], "skipped": []}
    refused = None
    if folder and not os.path.isdir(folder):
        # CO23 (25/11) : lecteur du partage absent (Google Drive arrêté, F:\ non monté) : la nuit du 23/11 et les passages horaires
        # finissaient en échec ou en « WinError 3 » ; c'est un report, pas une panne de PATRICK : rien n'est perdu, tout part au retour du lecteur.
        out["skipped"].append(f"dossier de partage introuvable ({folder}) : le client Google Drive est-il lancé ?")
        lines.append(f"Reporté : {out['skipped'][0]}")
    else:
        # Avant l'échange, qui peut durer des heures ; pas au lancement de PATRICK (`--only pull`), que les cours retiendraient.
        if only != "pull" and settings.load().get("sync_phone"):
            from patrick.webapp import phone_summary

            lines += phone_summary.publish(folder)
        try:
            out = sync.auto(folder, only=only, min_push_hours=min_push_hours)
        except (sync.SyncError, OSError) as exc:        # un OSError (dossier partagé illisible...) est écrit dans le journal, pas perdu
            refused = str(exc)
            lines.append(f"Refusé : {exc}")
            code = 1
        else:
            lines += out["actions"] + [f"Reporté : {line}" for line in out["skipped"]]
            if not lines:
                lines.append("Rien à faire : tout est à jour.")
    try:                                                # Réglages > Partage dit le dernier passage et le motif d'un report (ADR 0047)
        sync.record_pass(only, actions=out["actions"], skipped=out["skipped"], refused=refused, folder=folder,
                         next_full=out.get("next_full_push"))
    except OSError as exc:                              # jamais une raison de faire échouer le passage
        lines.append(f"Passage non noté pour Réglages : {exc}")
    # Le journal d'abord : si « Arrêter PATRICK » a arrêté le lanceur qui lisait cette sortie, l'écriture ci-dessous échoue.
    if log_file:
        from datetime import datetime

        os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)
        stamp = f"{datetime.now():%Y-%m-%d %H:%M:%S}"  # noqa: DTZ005 -- heure locale voulue : c'est celle que l'utilisateur lira
        with open(log_file, "a", encoding="utf-8") as f:
            f.writelines(f"{stamp} sync auto {only or ''}: {line}\n" for line in lines)
    for line in lines:
        typer.echo(line)
    if code:
        raise typer.Exit(code=code)


@sync_app.command(name="merge")
def sync_merge_cmd(
    source: str = typer.Option(..., "--from", help="Dossier de partage"),
    dry_run_to: str = typer.Option(None, "--dry-run-to", help="Écrit la base fusionnée dans ce fichier "
                                                              "sans toucher à la base locale"),
) -> None:
    """Importe la recherche du partage dans la base locale (union : aucun run local n'est perdu)."""
    from patrick.sync import core as sync

    try:
        res = sync.merge(source, dry_run_to=dry_run_to)
    except sync.SyncError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    typer.echo(f"Fusion{' à blanc' if dry_run_to else ''} (partage du {res['created_at']}) : {res['new_runs']} run(s) "
               f"importé(s), {res['runs_before']} -> {res['runs_after']}, {res['models']} modèle(s), "
               f"{res['store_files']} fichier(s) de données.")
    if res["backup"]:
        typer.echo(f"Ancienne base sauvegardée : {res['backup']}")


@fund_app.command(name="spreads")
def fund_spreads_cmd() -> None:
    """Écart achat-vente affiché par Yahoo, par classe de frais, contre la médiane du modèle de frais (AM11 : mesure seulement)."""
    from datetime import datetime

    from patrick.fund import spread_check

    typer.echo(f"Mesure du {datetime.now():%Y-%m-%d %H:%M} (heure locale ; hors séance, les écarts de Yahoo ne veulent rien dire)")  # noqa: DTZ005
    for row in spread_check.measure():
        measured = f"{row['measured_bps']:.2f}" if row["measured_bps"] is not None else "—"
        ratio = f"x{row['ratio']:.1f}" if row["ratio"] is not None else ""
        typer.echo(f"  {row['fee_class']:<14} modèle {row['model_bps']:>5} pb · observé {measured:>6} pb ({row['n']} titres) {ratio}")


@fund_app.command(name="rule-create")
def fund_rule_create_cmd(
    strategy: str = typer.Option(..., "--strategy", help="Identifiant de la stratégie (str_...)"),
    name: str = typer.Option(..., "--name", help="Nom de la règle"),
    config: str = typer.Option(..., "--config", help="Fichier JSON : trial_id, segment, enter, exit, allow_short, "
                                                     "instrument, sizing"),
) -> None:
    """Crée une règle « modèle ML avec seuils ». Les seuils comptent comme une configuration essayée (DSR)."""
    import json

    from patrick.fund import store as fund_store
    from patrick.fund import systematic

    with open(config, encoding="utf-8") as f:
        cfg = json.load(f)
    conn = trackdb.connect()
    try:
        rule_id = systematic.create_rule(conn, strategy, name, cfg)
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    typer.echo(f"Règle créée : {rule_id}")


@fund_app.command(name="rule-list")
def fund_rule_list_cmd(strategy: str = typer.Option(..., "--strategy", help="Identifiant de la stratégie")) -> None:
    """Les règles d'une stratégie."""
    from patrick.fund import systematic

    conn = trackdb.connect()
    try:
        rules = systematic.list_rules(conn, strategy)
        if not rules:
            typer.echo("Aucune règle.")
        for r in rules:
            c = r["config"]
            rule_mode = (f"direction · horizon {c['hold']['sessions']}" if c["signal"]["mode"] == "direction"
                         and c["hold"]["mode"] == "horizon" else f"entrée {c['enter']:g} / sortie {c['exit']:g}")
            typer.echo(f"{r['rule_id']}  {r['name']:<24} essai {c['trial_id']} ({c['segment']})  "
                       f"{rule_mode}  {c['instrument']['kind']} "
                       f"{c['instrument']['symbol'] or c['instrument']['spec'].get('root', '')}")
    finally:
        conn.close()


@fund_app.command(name="rule-apply")
def fund_rule_apply_cmd(
    rule_id: str = typer.Argument(..., help="Identifiant de la règle (rule_...)"),
    today: str = typer.Option(None, "--today", help="Date d'exécution AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Place les ordres de la règle qui n'existent pas encore (relancer ne duplique jamais)."""
    import datetime as dt

    from patrick.fund import store as fund_store
    from patrick.fund import systematic

    day = dt.date.fromisoformat(today) if today else None
    conn = trackdb.connect()
    try:
        res = systematic.apply(conn, rule_id, day)
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    typer.echo(f"{len(res['placed'])} ordre(s) placé(s), {res['already']} déjà présent(s), "
               f"{len(res['pending'])} en attente, {len(res['refused'])} refusé(s), {len(res['skipped'])} sauté(s).")
    if res["segment_warning"]:
        typer.echo(f"Attention : {res['segment_warning']}")
    for r in res["refused"]:
        typer.echo(f"  refusé {r['signal']} {r['action']} {r['side']} : {' ; '.join(r['reasons'])}")
    if res["drift"]:
        typer.echo(f"  {len(res['drift'])} ordre(s) automatique(s) existant(s) hors du plan actuel (conservés).")


@news_app.command(name="refresh")
def news_refresh_cmd(
    gdelt: bool = typer.Option(False, "--gdelt", help="Ajoute GDELT (une requête toutes les ~5 s, environ 35 s au total)"),
    yahoo: str = typer.Option("", "--yahoo", help="Symboles dont on lit les titres Yahoo, séparés par des virgules"),
    no_score: bool = typer.Option(False, "--no-score", help="Collecte seulement, sans noter ni rattacher"),
) -> None:
    """Collecte les flux (RSS/Atom par défaut et ceux du réglage `news_extra_feeds`), puis note et rattache les nouvelles."""
    from patrick.text import service

    symbols = [s.strip() for s in yahoo.split(",") if s.strip()]
    conn = trackdb.connect()
    try:
        report = service.refresh(conn, with_gdelt=gdelt, yahoo_symbols=symbols or None, score=not no_score)
    finally:
        conn.close()
    typer.echo(f"{report['added']} nouvelle(s) ajoutée(s), {report['scored']} notée(s)"
               f" ; {report['skipped_without_date']} écartée(s) faute de date.")
    pages = report["bodies"]
    if pages["fetched"] or pages["failed"]:
        typer.echo(f"Pages de banque centrale lues : {pages['fetched']} ({pages['failed']} échec(s), {pages['skipped']} ignorée(s)).")
    cal = report.get("calendar") or {}
    if not cal.get("skipped", True):
        typer.echo(f"Calendrier économique : {cal['stored']} date(s) de publication FRED à jour.")
    for name, error in report["errors"]:
        typer.echo(f"Source en échec : {name} -- {error}")


@news_app.command(name="readiness")
def news_readiness_cmd(symbol: str = typer.Option("", "--symbol", help="Actif dont on mesure l'historique (sinon tout le magasin)")) -> None:
    """Historique de nouvelles disponible et date à laquelle il suffira pour en faire des variables d'entraînement."""
    from patrick.text import readiness

    conn = trackdb.connect()
    try:
        status = readiness.measure(conn, symbol or None)
    finally:
        conn.close()
    where = f" pour {status.symbol}" if status.symbol else ""
    typer.echo(f"Nouvelles utilisables{where} : {status.n_items} sur {status.news_days} jour(s) ; "
               f"{status.span_sessions} séance(s) d'historique sur {readiness.MIN_SPAN_SESSIONS} requises "
               f"(et {readiness.MIN_NEWS_DAYS} jours avec nouvelles).")
    if status.ready:
        typer.echo("Historique suffisant : les variables textuelles peuvent être construites (aggregate.training_features_for_symbol).")
    elif status.first_day is not None:
        typer.echo(f"Il manque {status.missing()}. Au mieux, la durée sera atteinte le {status.ready_on.date()} si la collecte tourne chaque jour.")
    else:
        typer.echo("Aucune nouvelle utilisable : lancer `patrick news refresh`.")


@news_app.command(name="lexicon")
def news_lexicon_cmd(
    path: str = typer.Argument("", help="Fichier CSV du dictionnaire Loughran-McDonald (Master Dictionary) à brancher"),
    clear: bool = typer.Option(False, "--clear", help="Revenir au lexique réduit intégré"),
) -> None:
    """Affiche le lexique de sentiment actif et ce qu'il couvre ; avec un fichier, le valide, le branche et renote les nouvelles."""
    from patrick.core import settings as machine_settings
    from patrick.text import lexicon, service

    if clear:
        machine_settings.save({"news_lm_dictionary": None})
        typer.echo("Lexique intégré rétabli (réglage news_lm_dictionary supprimé).")
    elif path:
        file = os.path.abspath(os.path.expanduser(path))
        try:
            candidate = lexicon.load_loughran_mcdonald(file)
        except (OSError, ValueError) as exc:
            typer.echo(f"Dictionnaire refusé : {exc}")
            raise typer.Exit(code=1) from exc
        machine_settings.save({"news_lm_dictionary": file})
        typer.echo(f"Dictionnaire branché : {candidate.name} ({len(candidate.positive)} mots positifs, {len(candidate.negative)} négatifs).")
    conn = trackdb.connect()
    try:
        active = service.lexicon_from_settings()
        if path and not clear:
            service.score_pending(conn)
        scored, total = service.lexicon_coverage(conn, active)
        builtin_scored, _ = service.lexicon_coverage(conn, lexicon.default_lexicon())
    finally:
        conn.close()
    typer.echo(f"Lexique actif : {active.name} ; nouvelles avec au moins un mot de sentiment : {scored} / {total}"
               f" (lexique intégré : {builtin_scored} / {total}).")


@news_app.command(name="summary")
def news_summary_cmd() -> None:
    """Chiffres du magasin de nouvelles."""
    from patrick.text import service

    conn = trackdb.connect()
    try:
        s = service.summary(conn)
    finally:
        conn.close()
    typer.echo(f"Nouvelles en base : {s['n_items']} ({s['n_24h']} depuis 24 h, {s['n_stale']} anciennes écartées)")
    typer.echo(f"Rattachées à un actif : {s['n_linked']} ({s['n_symbols']} actif(s)) ; sources : {s['n_sources']}")
    typer.echo(f"Dernière nouvelle connue : {s['last_known_at'] or 'aucune'}")


@data_app.command(name="status")
def data_status_cmd() -> None:
    """Où sont les données de ce PC (dossier maison, racine de données), l'espace libre et les chemins qui ne se résolvent plus."""
    from patrick.storage import data_move

    s = data_move.status()
    if s["data_root"] is None:
        typer.echo("Racine de données : aucune réglée (tout est dans le dossier maison).")
    else:
        typer.echo(f"Racine de données : {s['data_root']} ({'disponible' if s['available'] else 'INTROUVABLE'})")
    typer.echo(f"Dossier maison : {s['home']} ; base : {s['db']}")
    for var, value in s["env_overrides"].items():
        typer.echo(f"Variable d'environnement posée : {var} = {value} (prime sur le réglage)")
    for volume in s["volumes"]:
        typer.echo(f"Volume de {volume['path']} : {volume['free_gb']} Go libres")
    for c in s["components"]:
        typer.echo(f"  {c['name']:<14} {c['path']}{'' if c['exists'] else '  (absent)'}")
    u = s["unresolved"]
    typer.echo(f"Chemins qui ne se résolvent pas : modèles {u['artifact_paths']}, index du magasin {u['store_index']}")
    progress = s["progress"]
    if progress and progress.get("phase") == "copy":          # « copied » = copie terminée : rien n'est en cours
        typer.echo(f"Copie en cours ou interrompue vers {progress.get('target')} : dossier {progress.get('component') or '...'}, "
                   f"{progress.get('files_done')} fichier(s), {progress.get('bytes_done', 0) / 1e9:.1f} Go sur "
                   f"{progress.get('total_bytes', 0) / 1e9:.1f} Go. Relance `patrick data move` pour la reprendre.")


@data_app.command(name="options-snapshot")
def data_options_snapshot_cmd(symbols: str = typer.Option("", "--symbols", help="Symboles séparés par des virgules ; défaut : 15 titres très échangés")) -> None:
    """Archive la chaîne d'options du jour (Yahoo) : aucun fournisseur gratuit n'en donne le passé. Une séance déjà archivée n'est pas refaite."""
    from patrick.data import option_chains

    names = [s.strip().upper() for s in symbols.split(",") if s.strip()] or option_chains.DEFAULT_SYMBOLS
    done = {"open": [], "partial": {}, **option_chains.snapshot(names)}
    typer.echo(f"Options : {len(done['saved'])} titre(s) archivé(s), {len(done['kept'])} déjà fait(s), {len(done['missing'])} sans chaîne"
               f"{' : ' + ', '.join(done['missing']) if done['missing'] else ''}. Dossier : {option_chains.folder()}")
    if done["open"]:
        typer.echo(f"  séance encore ouverte, rien d'écrit : {', '.join(done['open'])}. Relancer après la clôture de New York.")
    for name, expiries in done["partial"].items():
        typer.echo(f"  {name} : échéance(s) manquante(s) {', '.join(expiries)}")


@data_app.command(name="canary")
def data_canary_cmd() -> None:
    """Demande cinq titres témoins à Yahoo et contrôle le format de la réponse. Code de sortie 1 si l'un d'eux cloche ; aucun cours n'est gardé."""
    from patrick.data.sources import canary

    words = {"empty": "aucune réponse", "columns": "colonnes manquantes ou renommées", "dates": "dates illisibles ou en désordre",
             "values": "cours absents ou incohérents", "late_title": "dernier cours trop ancien"}
    titles = canary.run()["titles"]
    for t in titles:
        typer.echo(f"  {t['symbol']} : {words[t['problem']] if t['problem'] else 'normal'}")
    if any(t["problem"] for t in titles):
        raise typer.Exit(code=1)


@data_app.command(name="init")
def data_init_cmd(folder: str = typer.Argument(..., help="Racine de données à créer, par exemple \"D:\\PATRICK DATA\"")) -> None:
    """Crée la racine de données et ses sous-dossiers (ne déplace rien et ne change aucun réglage)."""
    from patrick.storage import data_move

    try:
        root = data_move.init_root(folder)
    except data_move.MoveError as exc:
        typer.echo(f"Refusé : {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"Racine de données prête : {root}")


@data_app.command(name="move")
def data_move_cmd(
    folder: str = typer.Argument(None, help="Nouvelle racine de données, par exemple \"D:\\PATRICK DATA\""),
    finalize: bool = typer.Option(False, "--finalize", help="Supprime l'ancien emplacement, après contrôle et accord (sans dossier)"),
) -> None:
    """Déplace les données de ce PC (magasin, modèles, caches, sauvegardes…) vers une nouvelle racine : copie vérifiée, puis
    bascule. La base reste où elle est. À lancer PATRICK fermé, aucun entraînement en cours, dans ton propre terminal (la
    copie peut durer une heure). L'ancien emplacement n'est supprimé que par `--finalize`."""
    from patrick.storage import data_move

    if finalize:
        if folder:
            typer.echo("Refusé : --finalize n'accepte aucun dossier.", err=True)
            raise typer.Exit(code=1)
        try:
            plan = data_move.finalize_preview()
        except data_move.MoveError as exc:
            typer.echo(f"Refusé : {exc}", err=True)
            raise typer.Exit(code=1) from None
        answer = typer.prompt(f"Supprimer définitivement de {plan['source_root']} : {', '.join(plan['components']) or 'rien'} ? "
                              f"Les données sont dans {plan['target']} ; la copie est revérifiée fichier par fichier avant la "
                              "suppression, qui est irréversible. (o/n)", default="n")
        if answer.strip().lower() not in ("o", "oui", "y", "yes"):
            typer.echo("Rien n'a été supprimé.")
            raise typer.Exit(code=1)
        try:
            out = data_move.finalize()
        except data_move.MoveError as exc:
            typer.echo(f"Refusé : {exc}", err=True)
            raise typer.Exit(code=1) from None
        typer.echo(f"Ancien emplacement supprimé : {', '.join(out['removed']) or 'rien à supprimer'}.")
        if out["kept"]:
            typer.echo(f"Conservés (leur emplacement actif est encore dans l'ancien dossier) : {', '.join(out['kept'])}.")
        return
    if not folder:
        typer.echo("Refusé : indique le dossier de destination (par exemple \"D:\\PATRICK DATA\").", err=True)
        raise typer.Exit(code=1)
    problems = data_move.check_preconditions(folder)
    if problems:
        for problem in problems:
            typer.echo(f"Refusé : {problem}", err=True)
        raise typer.Exit(code=1)
    typer.echo("Rappel : la tâche planifiée PATRICK-Sync doit être désactivée pendant le déplacement.")

    def show(component: str, files: int, copied: int, total: int) -> None:
        typer.echo(f"  {component or '...':<14} {files} fichier(s), {copied / 1e9:.1f} Go copiés sur {total / 1e9:.1f} Go")

    try:
        out = data_move.copy_components(folder, progress=show)
        typer.echo(f"Copie terminée : {out['files']} fichier(s) copié(s), {out['skipped']} déjà présent(s).")
        data_move.switch(folder)
        check = data_move.verify()
    except data_move.MoveError as exc:
        typer.echo(f"Échec : {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"Bascule faite : la racine de données est maintenant {folder}.")
    if not check["ok"]:
        typer.echo(f"ATTENTION, contrôle en échec ({check}) : ne finalise pas ; `patrick data rollback` remet l'état d'origine.", err=True)
        raise typer.Exit(code=1)
    typer.echo("Contrôle réussi. Après ta mesure de vitesse, lance `patrick data move --finalize` pour supprimer l'ancien emplacement.")


@data_app.command(name="rollback")
def data_rollback_cmd(force: bool = typer.Option(False, "--force", help="Même si l'application a créé des fichiers sur la nouvelle racine")) -> None:
    """Annule la bascule d'un déplacement (réglage et chemins d'origine rétablis). Impossible après `--finalize`."""
    from patrick.storage import data_move

    try:
        data_move.rollback(force=force)
    except data_move.MoveError as exc:
        typer.echo(f"Refusé : {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo("Retour arrière fait : l'état d'origine est rétabli (l'ancien emplacement n'avait pas été touché).")


@data_app.command(name="use")
def data_use_cmd(
    folder: str = typer.Argument(None, help="Racine de données existante à utiliser, par exemple \"D:\\PATRICK DATA\""),
    none: bool = typer.Option(False, "--none", help="Retire le réglage : les données reviennent dans le dossier maison"),
) -> None:
    """Change la racine de données SANS rien déplacer (disque mort, dossier déplacé à la main). Refusé si un déplacement est en
    attente (finalise-le ou annule-le d'abord)."""
    from patrick.storage import data_move

    if bool(folder) == bool(none):
        typer.echo("Refusé : indique un dossier, ou --none (pas les deux, pas aucun).", err=True)
        raise typer.Exit(code=1)
    try:
        out = data_move.use_root(None if none else folder)
    except data_move.MoveError as exc:
        typer.echo(f"Refusé : {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"Racine de données : {out['data_root'] or 'aucune (dossier maison)'}.")
    if out["env_override"]:
        typer.echo("Attention : la variable d'environnement PATRICK_DATA_ROOT est posée et prime sur ce réglage.", err=True)


def _fund_day(today: str | None):
    import datetime as dt

    return dt.date.fromisoformat(today) if today else None


def _echo_selection(plan: dict) -> None:
    """Modèles retenus (avec instrument et taille si la stratégie est connue) puis cellules écartées."""
    typer.echo(f"{len(plan['selected'])} modèle(s) retenu(s) sur {plan['n_cells']} cellules.")
    for m in plan["selected"]:
        line = (f"  {m['target']} h{m['horizon']}  {m['algo']}  DM p={_fr(m['dm_p'])}  "
                f"signal {m['last_signal']['ts']} {'hausse' if m['last_signal']['direction'] == 'UP' else 'baisse'}")
        if "instrument" in m:
            weight, amount = f"{m['weight'] * 100:.1f}".replace(".", ","), f"{m['notional']:,.0f}".replace(",", " ")
            line += f"  {m['instrument']['kind'].upper()} {m['instrument']['symbol']}  poids {weight} %  montant {amount} €"
        typer.echo(line)
    excluded = plan["excluded"]
    if excluded:
        summary = " · ".join(f"{e['label']} {e['n']}" for e in plan["excluded_summary"])
        typer.echo(f"Écartés ({len(excluded)}) : {summary}")
        for e in excluded[:30]:
            typer.echo(f"  {e['target']} h{e['horizon']} [{e['code']}] {e['detail']}")
        if len(excluded) > 30:
            typer.echo(f"  … et {len(excluded) - 30} autre(s).")


def _fr(value) -> str:
    return "n.d." if value is None else f"{value:.3f}".replace(".", ",")


def _echo_report(report: dict) -> None:
    typer.echo(f"Cycle du {report['day']} : {report['selected']} modèle(s) retenu(s), {len(report['created'])} règle(s) créée(s), "
               f"{len(report['retired'])} retirée(s), {report['placed']} ordre(s) placé(s), {report['pending']} en attente, "
               f"{len(report['refused'])} refusé(s).")
    for r in report["refused"]:
        typer.echo(f"  refusé {r['target']} h{r['horizon']} {r['signal']} {r['action']} {r['side']} : {' ; '.join(r['reasons'])}")
    for f in report["failed"]:
        typer.echo(f"  échec {f['target']} h{f['horizon']} : {f['reason']}")
    if report.get("deduplicated"):
        typer.echo(f"  {len(report['deduplicated'])} règle(s) en double supprimée(s) avec leurs ordres.")
    if report.get("purged_dead"):
        typer.echo(f"  {len(report['purged_dead'])} règle(s) sur une série inexploitable supprimée(s) avec leurs ordres (P&L et frais retirés).")
    if report.get("orphans_closed"):
        typer.echo(f"  {report['orphans_closed']} position(s) orpheline(s) fermée(s) (règles retirées dont le modèle n'a plus de signal).")


@fund_app.command(name="repair")
def fund_repair_cmd(
    strategy: str = typer.Option(None, "--strategy", help="Identifiant de la stratégie (str_...)"),
    all_strategies: bool = typer.Option(False, "--all", help="Toutes les stratégies dont le pilote est activé"),
    apply: bool = typer.Option(False, "--apply", help="Écrit les corrections (sans : aperçu seul, rien n'est modifié)"),
    today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Répare les fonds pilotés : supprime les règles du pilote en double (avec leurs ordres, comptés deux fois) et ferme les positions
    orphelines des règles retirées dont le modèle n'a plus de signal. Aperçu par défaut ; `--apply` pour écrire."""
    from patrick.fund import autopilot
    from patrick.fund import store as fund_store

    if not strategy and not all_strategies:
        raise typer.BadParameter("--strategy ou --all requis")
    day = _fund_day(today)
    conn = trackdb.connect()
    try:
        ids = [strategy] if strategy else [s["strategy_id"] for s in fund_store.list_strategies(conn)
                                           if (fund_store.get_autopilot(conn, s["strategy_id"]) or {}).get("enabled")]
        totals = {"duplicates": 0, "orders": 0, "orphans": 0, "closed": 0, "pending": 0, "refused": 0}
        for sid in ids:
            try:
                out = autopilot.repair(conn, sid, day, apply=apply)
            except fund_store.FundError as exc:
                typer.echo(f"{sid} : refusé ({exc})")
                continue
            orders = sum(d["orders"] for d in out["duplicates"])
            pnl = [d["pnl"] for d in out["duplicates"] if d["pnl"] is not None]
            doubled = f"{sum(pnl):+,.0f}".replace(",", " ") if pnl else None
            line = (f"{out['name']} : {len(out['duplicates'])} règle(s) en double ({orders} ordre(s)"
                    + (f", P&L compté deux fois {doubled} €" if doubled else "") + f"), {len(out['orphans'])} position(s) orpheline(s)")
            if apply:
                line += f" : {out['closed']} fermée(s), {out['pending']} en attente, {len(out['refused'])} refusée(s)"
            typer.echo(line)
            for r in out["refused"][:5]:
                typer.echo(f"  refusé {r['target']} h{r['horizon']} {r['requested']} : {' ; '.join(r['reasons'])}")
            totals["duplicates"] += len(out["duplicates"])
            totals["orders"] += orders
            totals["orphans"] += len(out["orphans"])
            totals["closed"] += out["closed"]
            totals["pending"] += out["pending"]
            totals["refused"] += len(out["refused"])
        verb = "corrigé" if apply else "à corriger (aperçu : relancer avec --apply)"
        typer.echo(f"Total {verb} : {totals['duplicates']} règle(s) en double ({totals['orders']} ordre(s)), {totals['orphans']} position(s) orpheline(s)"
                   + (f", {totals['closed']} fermée(s), {totals['pending']} en attente, {totals['refused']} refusée(s)." if apply else "."))
    finally:
        conn.close()


@fund_app.command(name="resettle")
def fund_resettle_cmd(
    strategy: str = typer.Option(None, "--strategy", help="Identifiant de la stratégie (str_...)"),
    category: str = typer.Option(None, "--category", help="real (reproductibles), quant, ou rien : toutes"),
    apply: bool = typer.Option(False, "--apply", help="Écrit le recalage (sans : aperçu seul, rien n'est modifié)"),
    today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Recale les ordres automatiques passés trop tôt (ADR 0051) sur la séance où le cycle corrigé les exécute, puis rejoue chaque
    fonds. Aperçu par défaut ; `--apply` : sauvegarde JSON de chaque fonds modifié puis écriture, sous le verrou du cycle, et seulement
    sur le PC qui pilote les fonds. À lancer après la mise à jour de PATRICK : l'ancien cycle repasserait au mauvais cours les ordres
    retirés (séance pas encore close)."""
    from patrick.fund import resettle
    from patrick.fund import service as fund_service
    from patrick.fund import store as fund_store

    if category not in (None, "real", "quant"):
        raise typer.BadParameter("--category : real ou quant")
    day = fund_service._today(_fund_day(today))
    conn = trackdb.connect()
    try:
        ids = [strategy] if strategy else [s["strategy_id"] for s in fund_store.list_strategies(conn)
                                           if category is None or s.get("category") == category]
        totals = {"updates": 0, "deletions": 0, "before": 0.0, "after": 0.0, "same_before": 0, "same_after": 0, "funds": 0}
        stats: dict[str, int] = {}
        for sid in ids:
            try:
                out = resettle.resettle(conn, sid, day, apply=apply)
            except fund_store.FundError as exc:
                typer.echo(f"{sid} : refusé ({exc})")
                if "ne pilote pas" in str(exc):
                    raise typer.Exit(1) from exc
                continue
            b, a = out["before"], out["after"]
            typer.echo(f"{out['name'][:40]:40s} {len(out['updates']):4d} recalé(s) {len(out['deletions']):3d} retiré(s)  "
                       f"P&L {b['pnl']:+12.2f} -> {a['pnl']:+12.2f}  même séance {b['same_session']} -> {a['same_session']}  "
                       f"violations {b['violations']} -> {a['violations']}" + (f"  sauvegarde {out['backup']}" if out.get("backup") else ""))
            totals["updates"] += len(out["updates"])
            totals["deletions"] += len(out["deletions"])
            totals["before"] += b["pnl"]
            totals["after"] += a["pnl"]
            totals["same_before"] += b["same_session"]
            totals["same_after"] += a["same_session"]
            totals["funds"] += 1 if out["updates"] or out["deletions"] else 0
            for key, n in out["stats"].items():
                stats[key] = stats.get(key, 0) + n
        for key in sorted(stats):
            typer.echo(f"  {key} : {stats[key]}")
        verb = "recalé" if apply else "à recaler (aperçu : relancer avec --apply)"
        typer.echo(f"Total {verb} : {totals['funds']} fonds, {totals['updates']} ordre(s) recalé(s), {totals['deletions']} retiré(s) ; "
                   f"P&L {totals['before']:+.2f} -> {totals['after']:+.2f} ; même séance {totals['same_before']} -> {totals['same_after']}.")
    finally:
        conn.close()


@fund_app.command(name="autopilot-select")
def fund_autopilot_select_cmd(
    strategy: str = typer.Option(None, "--strategy", help="Stratégie (str_...) : ajoute instruments et tailles"),
    tier: str = typer.Option("strict", "--tier", help="strict (tests multiples + Diebold-Mariano), large (sans preuve), dm (Diebold-Mariano seul) ou bh (tests multiples seuls)"),
    gross: float = typer.Option(1.0, "--gross", help="Exposition brute en fraction du capital"),
    max_models: int = typer.Option(40, "--max-models", help="Nombre maximal de modèles (0 : aucun plafond)"),
    short: bool = typer.Option(True, "--short/--no-short", help="Vente à découvert (CFD) permise"),
    today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Aperçu : les modèles que le pilote automatique retiendrait (rien n'est écrit)."""
    from patrick.fund import autopilot, selection
    from patrick.fund import store as fund_store

    day = _fund_day(today)
    conn = trackdb.connect()
    try:
        raw = {"tier": tier, "gross": gross, "max_models": max_models or None, "allow_short": short}
        if strategy:
            plan = autopilot.preview(conn, strategy, day, autopilot.Settings.from_dict(raw))
        else:
            plan = selection.select_models(conn, selection.Policy.from_dict(raw), day)
            plan["excluded"], plan["excluded_summary"] = plan.pop("excluded_cells"), plan.pop("excluded")
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    _echo_selection(plan)


@fund_app.command(name="autopilot-enable")
def fund_autopilot_enable_cmd(
    strategy: str = typer.Option(..., "--strategy", help="Identifiant de la stratégie (str_...)"),
    tier: str = typer.Option("strict", "--tier", help="strict, large, dm (Diebold-Mariano seul) ou bh (tests multiples seuls)"),
    gross: float = typer.Option(1.0, "--gross", help="Exposition brute en fraction du capital"),
    max_models: int = typer.Option(40, "--max-models", help="Nombre maximal de modèles (0 : aucun plafond)"),
    short: bool = typer.Option(True, "--short/--no-short", help="Vente à découvert (CFD) permise"),
) -> None:
    """Active le pilote automatique d'une stratégie (le premier cycle se lance avec `autopilot-run`)."""
    from patrick.fund import autopilot
    from patrick.fund import store as fund_store

    conn = trackdb.connect()
    try:
        stored = autopilot.configure(conn, strategy, autopilot.overlay(conn, strategy, {
            "tier": tier, "gross": gross, "max_models": max_models or None, "allow_short": short}))
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    st = stored["settings"]
    typer.echo(f"Pilote automatique activé sur {strategy} (niveau {st['tier']}, exposition brute {st['gross'] * 100:g} %, "
               + (f"{st['max_models']} modèles au plus)." if st["max_models"] else "sans plafond de modèles)."))


@fund_app.command(name="autopilot-run")
def fund_autopilot_run_cmd(
    strategy: str = typer.Option(None, "--strategy", help="Identifiant de la stratégie (str_...)"),
    all_strategies: bool = typer.Option(False, "--all", help="Toutes les stratégies dont le pilote est activé"),
    today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Un cycle du pilote : sélectionne, ajuste les règles, place les ordres échus (relancer ne duplique jamais)."""
    from patrick.fund import autopilot
    from patrick.fund import store as fund_store

    if not strategy and not all_strategies:
        raise typer.BadParameter("--strategy ou --all requis")
    day = _fund_day(today)
    conn = trackdb.connect()
    try:
        if all_strategies:
            failed = False
            for report in autopilot.run_all(conn, day):
                if "error" in report:
                    failed = True
                    typer.echo(f"{report['strategy_id']} : ERREUR {report['error']}")
                else:
                    typer.echo(f"{report['strategy_id']} :")
                    _echo_report(report)
            if failed:
                raise typer.Exit(code=1)
        else:
            try:
                report = autopilot.run(conn, strategy, day)
            except fund_store.FundError as exc:
                typer.echo(f"Refusé : {exc}")
                raise typer.Exit(code=1) from exc
            _echo_report(report)
    finally:
        conn.close()


@fund_app.command(name="autopilot-classes")
def fund_autopilot_classes_cmd(
    create: bool = typer.Option(False, "--create", help="Crée (ou reprend) les stratégies et active leur pilote ; sans cette option : aperçu"),
    only: list[str] = typer.Option(None, "--class", help="Seulement cette classe (répétable)"),  # noqa: B008 -- liste : valeur par défaut de typer
    horizon: list[int] = typer.Option([1], "--horizon", help="Horizon en jours (répétable ; défaut : 1)"),  # noqa: B008
    tier: str = typer.Option("strict", "--tier", help="strict (tests multiples + Diebold-Mariano, défaut), large (sans preuve statistique), dm (Diebold-Mariano seul) ou bh (tests multiples seuls)"),
    gross: float = typer.Option(1.0, "--gross", help="Exposition brute en fraction du capital de chaque stratégie"),
    capital: float = typer.Option(None, "--capital", help="Capital d'une stratégie créée (défaut : celui de la gamme, 10 M€ ; PEA : son plafond de versements)"),
    max_models: int = typer.Option(0, "--max-models", help="Nombre maximal de modèles par stratégie (0 : aucun plafond)"),
    family: str = typer.Option("systematic", "--family", help="Gamme : systematic (CTO, vente à découvert en CFD), cto (achat seulement) ou pea (achat seulement, actions de l'UE/EEE en euro)"),
    today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Une stratégie `<gamme> <classe>` par classe d'actifs de la gamme (`Systematic Future`, `CTO Actions US`, `PEA Actions France`...), en pilote
    automatique à l'horizon voulu (1 jour par défaut)."""
    from patrick.fund import asset_classes
    from patrick.fund import store as fund_store

    conn = trackdb.connect()
    try:
        rows = asset_classes.setup(conn, today=_fund_day(today), only=only or None, horizons=tuple(horizon), tier=tier,
                                   gross=gross, capital=capital, family=family, max_models=max_models or None, dry_run=not create)
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    typer.echo(("Stratégies" if create else "Aperçu (rien n'est écrit)") + f" — niveau {tier}, horizon(s) {', '.join(map(str, horizon))} :")
    for r in rows:
        state = "créée" if r["created"] else ("reprise" + (", capital mis à jour" if r["capital_changed"] else "")
                                               if r["strategy_id"] else "à créer")
        typer.echo(f"  {r['name']:<28} {r['candidates']:>3} modèle(s) candidat(s)  {state}  {r['strategy_id'] or ''}")


@fund_app.command(name="autopilot-tiers")
def fund_autopilot_tiers_cmd(
    create: bool = typer.Option(False, "--create", help="Crée (ou reprend) les stratégies et active leur pilote ; sans cette option : aperçu"),
    tiers: list[str] = typer.Option(None, "--tier", help="Seulement ce niveau : dm ou bh (répétable ; défaut : les deux)"),  # noqa: B008 -- liste : valeur par défaut de typer
    horizon: list[int] = typer.Option([1], "--horizon", help="Horizon en jours (répétable ; défaut : 1)"),  # noqa: B008
    gross: float = typer.Option(1.0, "--gross", help="Exposition brute en fraction du capital de chaque stratégie"),
    capital: float = typer.Option(None, "--capital", help="Capital d'une stratégie créée (défaut : celui de la gamme, 10 M€ ; PEA : son plafond de versements)"),
    max_models: int = typer.Option(0, "--max-models", help="Nombre maximal de modèles par stratégie (0 : aucun plafond)"),
    family: str = typer.Option("systematic", "--family", help="Gamme : systematic (CTO, vente à découvert en CFD), cto (achat seulement) ou pea (achat seulement, actions de l'UE/EEE en euro)"),
    today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Une stratégie globale (toutes les classes de la gamme) par preuve statistique : `<gamme> Diebold-Mariano` (test de
    Diebold-Mariano seul) et `<gamme> Benjamini-Hochberg` (correction pour tests multiples seule)."""
    from patrick.fund import asset_classes
    from patrick.fund import store as fund_store

    conn = trackdb.connect()
    try:
        kwargs = {"tiers": tuple(tiers)} if tiers else {}
        rows = asset_classes.setup_tiers(conn, today=_fund_day(today), horizons=tuple(horizon), gross=gross, capital=capital,
                                         family=family, max_models=max_models or None, dry_run=not create, **kwargs)
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    typer.echo(("Stratégies" if create else "Aperçu (rien n'est écrit)") + f" par preuve statistique — horizon(s) {', '.join(map(str, horizon))} :")
    for r in rows:
        state = "créée" if r["created"] else ("reprise" + (", capital mis à jour" if r["capital_changed"] else "")
                                               if r["strategy_id"] else "à créer")
        typer.echo(f"  {r['name']:<32} {r['candidates']:>3} modèle(s) candidat(s)  {state}  {r['strategy_id'] or ''}")


@fund_app.command(name="real-setup")
def fund_real_setup_cmd(
    create: bool = typer.Option(False, "--create", help="Crée (ou reprend) les fonds réels et active leur pilote ; sans cette option : aperçu"),
    only: list[str] = typer.Option(None, "--only", help="Seulement ce fonds : PEA ou CTO (répétable ; défaut : les deux)"),  # noqa: B008 -- liste : valeur par défaut de typer
    capital: float = typer.Option(5_000.0, "--capital", help="Capital de chaque fonds, en euros"),
    fee: float = typer.Option(1.0, "--fee", help="Frais forfaitaires par ordre, en euros, tout compris"),
    min_position: float = typer.Option(200.0, "--min-position", help="Taille minimale d'une position en euros (0 : aucune)"),
    max_models: int = typer.Option(60, "--max-models", help="Nombre maximal de modèles examinés par fonds (0 : aucun plafond)"),
    tier: str = typer.Option("auc", "--tier", help="Niveau de sélection (défaut auc : AUC de direction au-dessus du hasard, testés en premier)"),
    gross: float = typer.Option(1.0, "--gross", help="Exposition brute en fraction du capital"),
    full_range: bool = typer.Option(False, "--gamme", help="Toute la gamme : 3 niveaux de preuve x 4 bandes d'horizons par enveloppe (ADR 0033)"),
    today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Les fonds reproductibles (ADR 0026, 0030, 0033) : `PEA Tous signaux` et `CTO Tous signaux` (anciennement `Systematic PEA` et
    `Systematic CTO`, renommés au passage), 5 000 € et 1 € par ordre ; avec `--gamme`, toute la gamme (Tous signaux, Significatifs, Robustes ;
    tous horizons, 1-3 j, 5-10 j, 15-30 j). Le PEA ne prend que des actions de l'UE/EEE en euro, le CTO que des actions et ETF au comptant des
    places américaines et européennes, à l'achat seulement ; les signaux sont classés par l'avantage net attendu après frais."""
    from patrick.fund import real_funds
    from patrick.fund import store as fund_store

    conn = trackdb.connect()
    try:
        rows = real_funds.setup(conn, today=_fund_day(today), only=only or None, capital=capital, fee_flat=fee, tier=tier, gross=gross,
                                max_models=max_models or None, min_position=min_position or None, full_range=full_range,
                                dry_run=not create)
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    typer.echo(("Fonds réels" if create else "Aperçu (rien n'est écrit)") + f" — niveau {tier}, {capital:,.0f} €, {fee:g} € par ordre :".replace(",", " "))
    for r in rows:
        state = "créé" if r["created"] else ("repris" + (", capital mis à jour" if r["capital_changed"] else "") if r["strategy_id"] else "à créer")
        typer.echo(f"  {r['name']:<28} {r['candidates']:>3} modèle(s) candidat(s)  {state}  {r['strategy_id'] or ''}")


@fund_app.command(name="combo-setup")
def fund_combo_setup_cmd(
    create: bool = typer.Option(False, "--create", help="Crée (ou reprend) les fonds combinés et active leur pilote ; sans cette option : aperçu"),
    only: list[str] = typer.Option(None, "--only", help="Seulement ce fonds : reference, rl, vol ou full (répétable ; défaut : les quatre)"),  # noqa: B008 -- liste : valeur par défaut de typer
    capital: float = typer.Option(10_000_000.0, "--capital", help="Capital virtuel de chaque fonds, en euros"),
    tier: str = typer.Option("auc", "--tier", help="Niveau de sélection des modèles (défaut auc)"),
    horizon: list[int] = typer.Option([1], "--horizon", help="Horizon en jours (répétable ; défaut : 1)"),  # noqa: B008
    max_models: int = typer.Option(100, "--max-models", help="Nombre maximal de modèles par fonds (0 : aucun plafond)"),
    gross: float = typer.Option(1.0, "--gross", help="Exposition brute en fraction du capital"),
    cost_multiple: float = typer.Option(1.0, "--cost-multiple", help="Le gain attendu doit valoir ce multiple de l'aller-retour (fonds « volatilité »)"),
    today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)"),
) -> None:
    """Les quatre fonds de test combinés (ADR 0030) : `Combiné Référence` (signaux bruts), `Combiné ML + RL` (l'agent RL doit être d'accord),
    `Combiné ML + volatilité` (taille selon la volatilité prévue, régime de l'indice de volatilité, filtre de coût) et `Combiné ML + RL +
    volatilité`. Mêmes modèles, mêmes conditions : seul l'ingrédient change."""
    from patrick.fund import combo
    from patrick.fund import store as fund_store

    conn = trackdb.connect()
    try:
        rows = combo.setup(conn, today=_fund_day(today), only=only or None, capital=capital, tier=tier, horizons=tuple(horizon),
                           max_models=max_models or None, gross=gross, cost_multiple=cost_multiple, dry_run=not create)
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    typer.echo(("Fonds combinés" if create else "Aperçu (rien n'est écrit)") + f" — niveau {tier}, horizon(s) {', '.join(map(str, horizon))} :")
    for r in rows:
        state = "créé" if r["created"] else ("repris" + (", capital mis à jour" if r["capital_changed"] else "") if r["strategy_id"] else "à créer")
        typer.echo(f"  {r['name']:<30} {r['candidates']:>3} modèle(s) candidat(s)  {state}  {r['strategy_id'] or ''}")


@fund_app.command(name="rl-live")
def fund_rl_live_cmd(
    job: list[str] = typer.Option(None, "--job", help="Seulement ce run RL (répétable ; défaut : les agents dont un fonds combiné a besoin)"),  # noqa: B008
) -> None:
    """Rejoue les agents RL des fonds combinés sur les données du jour et enregistre leurs nouvelles positions (`rl/live.py`). Une position
    déjà enregistrée n'est jamais réécrite. La nuit le fait d'elle-même avant le cycle des fonds combinés."""
    from patrick.fund import combo
    from patrick.rl import live as rl_live

    conn = trackdb.connect()
    try:
        jobs = list(job) if job else combo.rl_jobs_needed(conn)
        if not jobs:
            typer.echo("Aucun agent RL à rejouer : aucun fonds combiné « RL » actif, ou aucun agent crédible sur leurs cibles.")
            return
        done = rl_live.refresh(conn, jobs)
    finally:
        conn.close()
    labels = {"ok": "à jour", "gated": "replié sur acheter-garder (pas d'avis)", "drift": "écart avec le run d'origine : ignoré",
              "error": "erreur", "no_models": "modèles introuvables", "missing": "run introuvable ou supprimé",
              "stale_target": "cible sans cotation récente : sautée"}
    for d in done:
        detail = f" ({d['detail']})" if d.get("detail") else ""
        typer.echo(f"  {d['job_id']} : {labels.get(d['status'], d['status'])}, {d.get('written', 0)} position(s) écrite(s){detail}")


@fund_app.command(name="rule-roll")
def fund_rule_roll_cmd(today: str = typer.Option(None, "--today", help="Date AAAA-MM-JJ (défaut : aujourd'hui)")) -> None:
    """Remplace par le champion en titre le modèle des règles qui le suivent, quand un meilleur modèle a été entraîné."""
    from patrick.fund import systematic

    conn = trackdb.connect()
    try:
        report = systematic.roll_to_champions(conn, _fund_day(today))
    finally:
        conn.close()
    if not report:
        typer.echo("Aucune règle à remplacer : chacune suit déjà son champion.")
    for r in report:
        if "error" in r:
            typer.echo(f"  {r['rule_id']} : conservée, le champion est refusé ({r['error']})")
        else:
            typer.echo(f"  {r['retired']} supprimée avec {r['purged_orders']} ordre(s) de l'ancien modèle, {r['created']} créée avec le champion (essai {r['trial_id']}).")


@fund_app.command(name="pilot")
def fund_pilot_cmd(
    on: bool = typer.Option(None, "--on/--off", help="Ce PC fait (--on) ou ne fait pas (--off) le cycle des fonds ; sans option : l'état"),
) -> None:
    """Ce PC pilote-t-il les fonds (ADR 0048) ? Un seul PC doit faire le cycle du pilote automatique : celui qui pilote garde sa version
    des fonds à la synchro, l'autre (`--off`) les reçoit sans les rejouer."""
    from patrick.core import settings as settings_mod

    if on is not None:
        settings_mod.save({settings_mod.KEY_FUND_PILOT: None if on else False})
    typer.echo("Ce PC pilote les fonds : il fait leur cycle et garde sa version à la synchronisation." if settings_mod.fund_pilot() else
               "Ce PC ne pilote pas les fonds : il reçoit ceux de l'autre PC par la synchronisation sans faire leur cycle.")


@fund_app.command(name="autopilot-off")
def fund_autopilot_off_cmd(strategy: str = typer.Option(..., "--strategy", help="Identifiant de la stratégie (str_...)")) -> None:
    """Désactive le pilote : ses règles sont supprimées ; les ordres passés et les positions ouvertes restent."""
    from patrick.fund import autopilot
    from patrick.fund import store as fund_store

    conn = trackdb.connect()
    try:
        out = autopilot.disable(conn, strategy)
    except fund_store.FundError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        conn.close()
    typer.echo(f"Pilote désactivé : {out['removed_rules']} règle(s) supprimée(s). Les positions ouvertes restent à fermer à la main.")


@retrain_app.command(name="auto")
def retrain_auto_cmd(
    budget: int = typer.Option(None, "--budget", help="Runs au plus sur 7 jours (défaut : réglage auto_retrain_per_week, 0 = désactivé)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Affiche ce qui partirait sans rien mettre en file"),
) -> None:
    """Met en file les premiers runs conseillés (même liste que le lot « conseillés » de /ml) dans le budget de la semaine (FO9)."""
    from patrick.tracking import auto_retrain

    out = auto_retrain.run(budget=budget, dry_run=dry_run)
    if out["budget"] == 0:
        typer.echo("Ré-entraînement automatique désactivé (réglage auto_retrain_per_week = 0).")
        return
    typer.echo(f"Budget : {out['budget']} par semaine, {out['used']} déjà utilisé(s).")
    for q in out["queued"]:
        typer.echo(f"{'Partirait' if dry_run else 'En file'} : {q['target']} ({q['key']})")
    for sk in out["skipped"]:
        typer.echo(f"Sauté : {sk['target']} : {sk['reason']}")
    if not out["queued"]:
        typer.echo("Rien à mettre en file.")

def _last_close(symbol: str):
    from patrick.wealth import prices as wealth_prices

    series = wealth_prices.make_provider(allow_network=True)(symbol)
    if series is None or not len(series):
        return None
    return str(series.index[-1])[:10], float(series.iloc[-1])


@alerts_app.command(name="add")
def alerts_add_cmd(
    symbol: str = typer.Argument(..., help="Symbole Yahoo (ex. ^GSPC)"),
    above: float = typer.Option(None, "--above", help="Sonne quand la clôture passe au-dessus"),
    below: float = typer.Option(None, "--below", help="Sonne quand la clôture passe en dessous"),
    flip: int = typer.Option(None, "--flip", help="Sonne quand le champion de cet horizon change de direction"),
) -> None:
    """Ajoute une alerte (une seule option parmi --above, --below, --flip)."""
    from patrick.tracking import alert_rules

    given = [(k, v) for k, v in (("above", above), ("below", below), ("flip", flip)) if v is not None]
    if len(given) != 1:
        typer.echo("Une seule option parmi --above, --below, --flip.")
        raise typer.Exit(code=1)
    kind, value = given[0]
    rule = {"symbol": symbol, "kind": kind, **({"horizon": int(value)} if kind == "flip" else {"level": float(value)})}
    alert_rules.save_rules([*alert_rules.load_rules(), rule])
    typer.echo(f"Alerte ajoutée : {rule}")


@alerts_app.command(name="list")
def alerts_list_cmd() -> None:
    """Liste les alertes (numérotées pour `patrick alerts remove`)."""
    from patrick.tracking import alert_rules

    rules = alert_rules.load_rules()
    if not rules:
        typer.echo("Aucune alerte.")
    for i, r in enumerate(rules, start=1):
        typer.echo(f"{i}. {r}")


@alerts_app.command(name="remove")
def alerts_remove_cmd(number: int = typer.Argument(..., help="Numéro donné par `patrick alerts list`")) -> None:
    from patrick.tracking import alert_rules

    rules = alert_rules.load_rules()
    if not 1 <= number <= len(rules):
        typer.echo("Numéro inconnu.")
        raise typer.Exit(code=1)
    removed = rules.pop(number - 1)
    alert_rules.save_rules(rules)
    typer.echo(f"Alerte retirée : {removed}")


@alerts_app.command(name="check")
def alerts_check_cmd(dry_run: bool = typer.Option(False, "--dry-run", help="Affiche sans notifier ni retenir")) -> None:
    """Évalue les alertes et notifie celles qui sonnent (étape de la nuit, après les prédictions)."""
    from patrick.tracking import alert_rules
    from patrick.tracking import db as trackdb

    if not alert_rules.load_rules():
        typer.echo("Aucune alerte.")
        return
    conn = trackdb.connect()
    try:
        fired = alert_rules.check(conn, _last_close, dry_run=dry_run)
    finally:
        conn.close()
    for f in fired:
        typer.echo(f"Alerte : {f['message']}")
    if not fired:
        typer.echo("Aucune alerte déclenchée.")


@wealth_app.command(name="import-folder")
def wealth_import_folder_cmd(
    folder: str = typer.Option(None, "--folder", help="Dossier surveillé (défaut : réglage import_folder)"),
    account: str = typer.Option(None, "--account", help="Compte de destination (défaut : réglage import_account)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Compte ce qui serait écrit sans rien écrire ni déplacer"),
) -> None:
    """Importe les relevés CSV déposés dans le dossier (doublons sautés), puis les range dans importés/ ou refusés/ (FO20)."""
    from patrick.tracking import db as trackdb
    from patrick.wealth import folder_import, ledger, symbols

    conf_folder, conf_account = folder_import.configured()
    folder, account = folder or conf_folder, account or conf_account
    if not folder or not account:
        typer.echo("Import automatique non réglé (import_folder et import_account) : rien à faire.")
        return
    conn = trackdb.connect()
    try:
        acc = ledger.get_account(conn, account)
        out = folder_import.run(conn, folder, account, resolve=symbols.make_resolver(acc["currency"]) if acc else None, dry_run=dry_run)
    except ledger.LedgerError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from None
    finally:
        conn.close()
    for f in out["files"]:
        typer.echo(f"{f['name']} : {f['written']} écrit(s), {f['skipped']} doublon(s) sauté(s)" + (f" — refusé : {f['reason']}" if f["reason"] else ""))
    if not out["files"]:
        typer.echo("Aucun relevé à importer.")


@app.command(name="launch-advice")
def launch_advice_cmd(
    minutes: float = typer.Option(..., "--minutes", help="Temps disponible pour l'entraînement"),
    target: str = typer.Option(None, "--target", help="Cible (ses runs passés comptent d'abord)"),
) -> None:
    """Profil d'entraînement le plus approfondi qui tient dans le temps donné, d'après les durées réelles des runs de ce PC (FO27)."""
    from patrick.tracking import db as trackdb
    from patrick.tracking import launch_advice

    conn = trackdb.connect()
    try:
        out = launch_advice.advise(conn, minutes, target)
    finally:
        conn.close()
    typer.echo(f"Durées médianes ({out['scope'] or 'tous les runs'}) :")
    for p in out["profiles"]:
        typer.echo(f"  {p['key']:<14} {p['median_min']:>7.1f} min ({p['n']} runs)")
    typer.echo(f"Conseil pour {minutes:.0f} min : {out['recommended'] or 'aucun profil ne tient (essayer « quick » sur moins de variables)'}")


@app.command(name="morning")
def morning_cmd(to: str = typer.Option(None, "--to", help="Dossier synchronisé (défaut : réglage morning_folder)")) -> None:
    """Résumé du matin lisible sur téléphone (FO28) : patrick-matin.html, sans montant ni compte, dans un dossier synchronisé."""
    from patrick.core import settings
    from patrick.live import morning
    from patrick.tracking import db as trackdb
    from patrick.webapp import instruments

    folder = to or settings.load().get("morning_folder")
    if not folder:
        typer.echo("Résumé du matin non réglé (réglage morning_folder ou --to) : rien à faire.")
        return
    conn = trackdb.connect()
    try:
        path = morning.write(conn, folder, name_of=instruments.display)
    except FileNotFoundError as exc:
        typer.echo(f"Reporté : {exc}")
        return
    finally:
        conn.close()
    typer.echo(f"Résumé écrit : {path}")


@app.command(name="demo")
def demo_cmd(
    folder: str = typer.Option(None, "--folder", help="Dossier de la base de démonstration (défaut : un dossier temporaire)"),
    port: int = typer.Option(None, "--port", help="Port de l'interface (défaut : 8765, sinon un port libre)"),
) -> None:
    """Interface sur une base SYNTHÉTIQUE en une commande (FO29), sans toucher aux vraies données : pour montrer PATRICK."""
    import tempfile
    from pathlib import Path

    from patrick.system import demo

    root = Path(folder) if folder else Path(tempfile.mkdtemp(prefix="patrick-demo-"))
    try:
        chosen = demo.free_port(port)
        db = demo.prepare(root)
    except demo.DemoRefused as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from None
    os.environ.update(demo.environment(root))
    typer.echo(f"Base de démonstration (chiffres tirés au hasard) : {db}")
    typer.echo(f"Interface : http://127.0.0.1:{chosen}/  (Ctrl+C pour arrêter)")
    import uvicorn
    uvicorn.run("patrick.webapp.app:app", host="127.0.0.1", port=chosen)


if __name__ == "__main__":
    app()
