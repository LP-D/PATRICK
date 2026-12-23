"""Comparaisons appariées de réglages RL (QT44, QT45), hors de l'application : même cible, mêmes plis, mêmes graines, un seul réglage change.

    python -m patrick.rl.experiments recompense --targets ^GSPC EURUSD=X GC=F --steps 30000
    python -m patrick.rl.experiments scenarios  --targets ^GSPC EURUSD=X GC=F --steps 30000

- `recompense` : la récompense actuelle (croissance au-delà d'acheter-garder) contre le Sharpe différentiel de Moody et Saffell ;
- `scenarios` : apprendre sur l'histoire réelle contre apprendre sur ses blocs remélangés, toujours jugé sur l'histoire réelle.
Le repli sur acheter-garder est coupé : il rendrait deux agents différents identiques. Chaque variante est un essai de plus dans le Sharpe
déflaté, en plus des runs déjà faits sur la cible. Aucun run n'est écrit dans la base ; les cours téléchargés vont
dans le cache, comme pour un run normal."""
from __future__ import annotations

import argparse
import json
from collections.abc import Callable

import numpy as np

from patrick.rl import metrics as rl_metrics
from patrick.rl import walkforward
from patrick.rl.config import RLRunConfig
from patrick.rl.data import RLData

VARIANTS: dict[str, dict[str, dict]] = {
    "recompense": {"excess": {"reward": "excess"}, "dsr": {"reward": "dsr"}},
    "scenarios": {"history": {"train_scenarios": "history"}, "blocks": {"train_scenarios": "blocks"}},
}


def config_for(target: str, overrides: dict | None = None, seed: int = 0) -> RLRunConfig:
    return RLRunConfig.model_validate({"name": f"essai_{target}", "objective": {"target_symbol": target}, "output": {"seed": seed},
                                       "rl": {"gate": False, **(overrides or {})}})


def compare(data: RLData, config: RLRunConfig, variants: dict[str, dict], agents, prior_trials: int = 0,
            progress: Callable[[str], None] = lambda line: None) -> dict:
    """Une ligne par variante, et l'écart de Sharpe apparié (mêmes dates, tirage par blocs) de chacune avec la première."""
    out: dict = {"target": config.objective.target_symbol, "n_trials": prior_trials + len(variants), "variants": {}, "gaps": {}}
    nets: dict[str, np.ndarray] = {}
    for name, overrides in variants.items():
        cfg = config.model_copy(update={"rl": type(config.rl).model_validate({**config.rl.model_dump(), **overrides})})
        res = walkforward.run_walkforward(data, cfg, agents.train_agent, agents.policy_from_model, agents.ensemble_policy, progress=progress,
                                          n_trials=out["n_trials"])
        s, st = res["strategy"], res["stats"]
        nets[name] = res["oos"]["net"]
        out["variants"][name] = {"sharpe": s["sharpe"], "excess": st["excess_log_growth"], "turnover": s["turnover"], "exposure": s["exposure"],
                                 "buy_hold": res["baselines"]["buy_hold"]["sharpe"], "dsr": st["dsr"].get("dsr"),
                                 "random_p": (st["vs_random"] or {}).get("p_one_sided"), "seeds": [x["sharpe"] for x in res["seeds"]], "seconds": res["elapsed_s"]}
    first = next(iter(variants))
    for name in list(variants)[1:]:
        out["gaps"][name] = rl_metrics.bootstrap_sharpe_diff(nets[name], nets[first], int(config.rl.bootstrap_samples), seed=1)
    return out


def load_data(config: RLRunConfig) -> RLData:
    """Mêmes données qu'un run lancé depuis la page (téléchargement, alignement, variables)."""
    from patrick.data.ingest import ensure_launchable_target, ingest
    from patrick.data.session_calendar import CURRENT_SESSION_RULE
    from patrick.data.sources.yfinance_source import clean_symbol
    from patrick.data.store import DataStore
    from patrick.pipeline.engine import _align_raw
    from patrick.rl.data import build_rl_data

    store = DataStore()
    config.objective.session_rule = CURRENT_SESSION_RULE

    def fetch(force: bool = False):
        return ingest(config.objective, config.universe, store, force=force, data_quality=config.data_quality)

    raw = ensure_launchable_target(fetch(), config.objective, config.data_quality, forced=False, reingest=lambda: fetch(True))
    return build_rl_data(_align_raw(raw, config.to_run_config(), resumed=False), config, clean_symbol(config.objective.target_symbol))


def main(argv: list[str] | None = None) -> list[dict]:
    from patrick.rl import agents
    from patrick.rl.run import _native, count_prior_rl_runs
    from patrick.tracking import db

    parser = argparse.ArgumentParser(prog="python -m patrick.rl.experiments")
    parser.add_argument("essai", choices=sorted(VARIANTS))
    parser.add_argument("--targets", nargs="+", required=True)
    parser.add_argument("--steps", type=int, default=30_000, help="pas d'entraînement par pli et par graine")
    parser.add_argument("--envs", type=int, default=1, help="épisodes avancés ensemble (OP37)")
    args = parser.parse_args(argv)
    agents.require_rl()
    results = []
    for target in args.targets:
        config = config_for(target, {"total_timesteps": args.steps, "n_envs": args.envs})
        prior = count_prior_rl_runs(db.default_db_path(), target)
        results.append(_native(compare(load_data(config), config, VARIANTS[args.essai], agents, prior, progress=print)))
        print(json.dumps(results[-1], ensure_ascii=False, indent=1))
    return results


if __name__ == "__main__":
    main()
