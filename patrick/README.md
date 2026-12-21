# PATRICK

Multi-asset ML/DL/RL walk-forward pipeline: ingest, engineer features, select
via SHAP, grid-search sampler×algo, tune with Optuna, validate against
leakage/overfitting, and track everything in SQLite — configurable per
target via YAML or from the web interface. Structure and current state:
[`ARCHITECTURE.md`](../docs/ARCHITECTURE.md); all documentation: [`../docs/index.md`](../docs/index.md).

On Windows, PATRICK is used as a desktop application (icon, automatic updates, folder shared between PCs,
Réglages page): see the [root README](../README.md) and `../docs/ops/application-bureau.md`. This file is the
package and command-line reference.

## Current status

The target universe spans several hundred symbols (`config/defaults.py::DEFAULT_TARGET_GROUPS`). Targets are
launched from the web pages `/ml`, `/dl`, `/rl` (queue, ready-to-launch batches) or from the command line,
`patrick run` training one target per invocation (one YAML file per target; examples in
`configs/examples/`).

## Installation

```bash
cd patrick
pip install -e .
```

Optional extras (imported only when used; the pages show a clear message when missing):

```bash
pip install -e ".[deep]"   # PyTorch : page Deep learning (/dl)
pip install -e ".[rl]"     # PyTorch + Gymnasium + Stable-Baselines3 : page Reinforcement learning (/rl)
```

## Commands

Verified against `patrick <command> --help` on the current codebase.

### `patrick ingest`
Downloads and caches raw data (Yahoo Finance tickers + FRED series) for a
config's universe. Cached locally (`~/.patrick/data`) and reused by default.

```bash
patrick ingest --config configs/examples/vix_direction.yaml
patrick ingest --config configs/examples/vix_direction.yaml --force   # re-download
```

### `patrick run`
Full pipeline: ingestion → feature engineering → walk-forward CV → grid
search (sampler × N features × algo) → Optuna tuning → terminal holdout →
best-model export. Config is a single YAML, one target per file.

```bash
patrick run --config configs/examples/vix_direction.yaml
patrick run --config configs/examples/vix_direction.yaml --force-ingest
patrick run --config configs/examples/vix_direction.yaml --name my_custom_run
```

#### Exploration speed controls

The scan remains exhaustive by default. In the web form, optional staged
screening evaluates every candidate on the first walk-forward fold, then sends
only the top configured finalists per horizon/regime to later folds; the run
detail page records each screening decision. This mode requires at least two
walk-forward folds and is not available for CPCV.

Optuna tunes only the best scan candidate per horizon by default
(`tuning.top_k: 1`); increase `top_k` to explore more candidates. Scan and
feature workers are capped by available CPU and estimated free memory, and
identical fit tasks within a scan are reused.

### `patrick resume --run-id <id>`
Resumes an interrupted run from its config persisted in `run` (SQLite). The
grid scan is always replayed in full; Optuna trials already completed for
each config are picked up from the persisted study (`<output_dir>/optuna.db`)
instead of restarting.

### `patrick report --run-id <id>`
Exports a self-contained HTML report for a run (config, trials, metrics,
baselines, holdout/DM/PBO, FDR correction across targets) read entirely from
`patrick.db` — no dependency on the run's CSV/joblib artifacts.

```bash
patrick report --run-id <run_id>
patrick report --run-id <run_id> --fdr-alpha 0.05
```

### `patrick predict --run-id <id> [--live]`
Scores the already-exported model on today's data without retraining or
re-selecting features. `--live` writes the day's prediction (`split='live'`)
before the outcome is known, and backfills `y_true` for past live
predictions whose horizon has since elapsed.

```bash
# Cron example (weekdays 22:00, after US close)
0 22 * * 1-5 cd /path/to/patrick && patrick predict --run-id <id> --live
```

### `patrick worker`
Job-queue worker (separate process) that executes runs submitted from the
web interface. Auto-spawned by `patrick serve`; run manually for debugging
or as a standalone service.

### `patrick serve`
Launches the web interface.

```bash
patrick serve                              # http://127.0.0.1:8000
patrick serve --host 0.0.0.0 --port 9000
patrick serve --reload                     # dev, hot reload
```

Pages (nav: Synthèse · Machine learning · Deep learning · Reinforcement learning · Exploration · Historique · Univers · Simulation · Fonds):

- `/` — synthesis dashboard: coverage, per-target DM/BH quality, latest
  prediction, winning-model metrics by direction, recent-run history. No page
  cache, recomputed on every load from the database.
- `/ml` — the machine-learning config form (essential settings by default, with every
  advanced control available in Expert mode), browser-local launch profiles,
  run tracking with phase/scan progress and a confidence-qualified indicative
  ETA, and the launch queue. `/ml?run_id=...` loads a previous run's
  configuration for editing without reusing its output directory. `/launch` redirects here.
- `/dl` — same station for neural networks (MLP, GRU, LSTM, CNN1D, Transformer): simple view
  (pick networks and a profile) and expert view (architecture, training, compute, Optuna bounds).
  Networks are extra algorithms of the same walk-forward pipeline.
- `/rl` — reinforcement-learning station: an agent (PPO, A2C, DQN, SAC) learns a position on a
  listed target in an environment that never shows the future, costs included; out-of-sample
  walk-forward results against buy-and-hold, a momentum rule and staying flat, with bootstrap
  interval, probabilistic and deflated Sharpe.
- `/exploration` — statistical studies between assets that exist nowhere else: correlations
  (Pearson/Spearman/Kendall/partial, clustered, BH-corrected), nonlinear dependence (distance
  correlation, mutual information, with circular-shift nulls that keep each series' own dynamics),
  distribution, stationarity (ADF, KPSS, Hurst), autocorrelation, variance ratio, prewhitened
  cross-correlation (returns, differences or volatility), Granger (BIC order, robust Wald, effect size,
  pairwise and conditional "who leads whom" matrix), cointegration, tail dependence, PCA, beta/alpha,
  seasonality.
- `/runs`, `/runs/{id}` — searchable/filterable run history and detail pages (actual vs predicted up/down shares, flagged beyond 70% on one side);
  the history can compare 2–4 completed runs at `/compare-runs?run_ids=...`.
- `/universe` — configured target universe crossed with run history.
- `/targets/{ticker}` — aggregated run history for one target.
- `/simulate` — order ticket: open long/short paper positions (stock/ETF, future, CFD) on a strategy
  (capital, PEA or CTO wrapper) at a chosen execution date, with market prices and typed or estimated
  fees; portfolios by strategy below the ticket.
- `/fonds` (EN: LP Fund) — every strategy with portfolio KPIs (P&L in € and %, currency and FX effect,
  value chart); click one to adjust, correct or close its positions.
- `/phase9` — decision journal + named snapshots only (manual review audit
  trail persisted in SQLite). Signal quality and regime classification, shown
  here in an earlier iteration, moved to `/` (regime classification is not
  wired to any production path — see `KNOWN_ISSUES.md`).

### Amplitude usage event (optional)
`patrick serve` can send one anonymous `app_started` event to [Amplitude](https://amplitude.com)
(HTTP API v2, `patrick/webapp/amplitude.py`): PATRICK version, OS, Python version, entry point and a random
device id kept in `~/.patrick/amplitude_device_id` — never a symbol, figure, path or run name.
It is off unless `AMPLITUDE_API_KEY` is set in the environment (the key never goes in the repository);
`AMPLITUDE_REGION=eu` selects the European server (default `us`; a project in the other region answers
`HTTP 400 : Invalid API key`). Check the setup without starting the server:

```powershell
$env:AMPLITUDE_API_KEY = "<project API key>"   # PowerShell, current window only
patrick amplitude-test                         # sends the same event, prints the HTTP result
```

### `patrick audit degradation`
Diagnostic tool — measures the real impact of the Phase 0 leakage fixes
(purge/embargo, as-of alignment, FRED vintages) by comparing 4 stacked
configurations on the same targets/seed. Requires network access and
`FRED_API_KEY`; never run in CI/sandbox.

```bash
export FRED_API_KEY=...
patrick audit degradation
patrick audit degradation --targets "^GSPC,BTC-USD" --seed 7 --output-dir runs/my_audit
```

**Windows**: the desktop application (icon on the desktop, see the root README) is the normal way to open PATRICK.
`PATRICK.bat` (this folder) remains a manual launcher for developers: it activates `.venv` and runs `patrick serve`.

## Configuration (YAML)

See `configs/examples/vix_direction.yaml` and `configs/examples/aapl_direction.yaml`.
Main sections: `objective` (target, horizons, regimes), `universe`
(feature-pool tickers/FRED series), `features` (enabled families),
`validation` (folds, purge, `holdout_months` [12-24]), `selection` (method,
N grid), `sampler`, `models` (algos, calibration, stacking + `stacking_n_models`), `tuning`
(Optuna).

## Architecture

See **`docs/METHODOLOGY.md`** for the full detail of the anti-leakage/anti-overfitting
guarantees (walk-forward, purge/embargo, point-in-time vintages, multi-testing
correction, holdout, baselines), the specific bugs found and fixed along the
way, and the SQLite/Parquet persistence architecture — not duplicated here.
In short: `patrick/data` ingests and caches; `patrick/features` builds a
causal feature pool per fold; `patrick/selection` picks features (SHAP by
default); `patrick/pipeline/engine.py` runs the walk-forward grid scan and
calls into `patrick/tuning` (Optuna) and `patrick/validation` (leakage
guards, statistical validity — DM, PBO, FDR); `patrick/tracking` persists
everything to SQLite (`~/.patrick/patrick.db`; every data location is resolved by
`patrick/core/paths.py`, and `patrick data status` prints them) and exports Parquet snapshots;
`patrick/simulate` turns predictions into a backtested position/P&L curve;
`patrick/webapp` and `patrick/cli.py` are the two front doors to the same
`run_pipeline()`.

## Performance

Measured on a 4-core sandbox machine, synthetic-data ingestion (real
yfinance/FRED network access unavailable in that environment), single
horizon, **at the exact grid density of `configs/examples/vix_direction.yaml`**
(11 `N_features` values × 4 algos × 5 walk-forward folds,
Optuna `top_k=5`/`n_trials=100`/`cv_splits=3` with `MedianPruner` — pruner is
hardcoded in `tuning/optuna_runner.py`, not a config toggle, and has been
present since the project's first commit): **~16 minutes per horizon**, i.e.
roughly 1h36 extrapolated linearly to all 6 horizons of the VIX config.

This is markedly faster than a **~10-20h figure previously reported for a
full VIX run**, which could not be reproduced or traced to any log, database
row, or grid configuration different from the one measured above — the grid,
tuning parameters, and pruner were confirmed identical back to the very
first commit. The discrepancy remains unexplained (possibly a different
execution environment, real network I/O not captured by the synthetic
benchmark, or a figure that was never itself a verified measurement) —
treat the ~1h36 figure as the best available real measurement, not as a
guarantee that reproduces under all conditions, particularly with real data
ingestion.

## Known limitations

The assumed limits of each part of the product (deep learning, reinforcement learning, exploration, optional
extras) and the plumbing kept on purpose are documented in [`../KNOWN_ISSUES.md`](../KNOWN_ISSUES.md). The
methodological guarantees and their measured effect are in [`METHODOLOGY.md`](../docs/METHODOLOGY.md).

- **Test suite**: `pytest` runs the fast suite (`slow` and `validity` tests are excluded by default).
  Last measured on Windows/Python 3.14.6 (2026-12-19): 6,246 passed, 17 skipped and 97 deselected
  in 39 min 56 s; three Git-helper environment failures from that run have since been fixed. Treat this
  as a machine-specific baseline; the previous parallel estimate has not been remeasured. Each test has
  its own database, caches and data root (see `tests/conftest.py`). Run `pytest -m slow` (full pipeline
  runs, worker subprocess, EGARCH, webapp smoke) before a
  commit/push or in CI.
  The `run_pipeline` golden master (`tests/pipeline/test_run_pipeline_golden.py`) is
  bit-exact only in the pinned CI environment that generated it: on another
  machine it is skipped, use a local golden (`PATRICK_GOLDEN_DIR`, see the
  test's docstring); regenerate the CI one by pushing a `golden-regen/<name>`
  branch.

## Development notes

Run `scripts/check_env_sync.sh` at the start of any agent session on this
repo, before any other git or Python command — it confirms the local
worktree's `HEAD` is a legitimate ancestor of (or in sync with) the remote,
and that `import patrick` resolves under the current worktree rather than a
stale path. This exists because an execution environment previously
restarted from a frozen snapshot without any error surfacing, silently
running work against outdated code for part of a session.
