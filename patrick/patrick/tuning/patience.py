"""OP30 et OP31 : réglage Optuna arrêté après une série d'essais sans gain, et démarré depuis les réglages du champion. Deux options, désactivées.

`python -m patrick.tuning.patience <dossier des runs>` rejoue la règle d'arrêt sur les études déjà faites, en lecture seule : pour chaque patience,
la part des essais économisée et ce que l'arrêt aurait perdu sur le score de validation interne."""
from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import optuna

from patrick.config import defaults as D

MIN_TRIALS = 20          # l'échantillonneur TPE tire ses dix premiers essais au hasard : il lui faut le temps de s'en servir


def stop_index(values: Iterable[float | None], patience: int, min_trials: int = MIN_TRIALS) -> int | None:
    """Nombre d'essais après lequel la règle s'arrête (None : jamais). `values` : score de chaque essai fini, dans l'ordre ; None = essai élagué
    ou raté, qui compte comme un essai sans gain."""
    best, best_at = -np.inf, 0
    for n, value in enumerate(values, start=1):
        if value is not None and value > best:
            best, best_at = value, n
        if n >= min_trials and n - best_at >= patience:
            return n
    return None


def _value(trial) -> float | None:
    return trial.value if trial.state == optuna.trial.TrialState.COMPLETE else None


def exhausted(study: optuna.Study, patience: int) -> bool:
    """La série sans gain est-elle déjà atteinte ? Relu à chaque reprise : une étude arrêtée ne repart pas."""
    done = [t for t in study.trials if t.state.is_finished()]
    return bool(patience) and stop_index([_value(t) for t in done], patience) is not None


def stopper(patience: int):
    """Rappel Optuna : arrête l'étude à la fin de l'essai qui épuise la patience."""
    def callback(study: optuna.Study, _trial) -> None:
        if exhausted(study, patience):
            study.stop()
    return callback


def starting_point(algo: str, params: dict | None, space: dict[str, tuple[float, float]]) -> dict | None:
    """Réglages du champion ramenés dans l'espace de recherche du run, ou None s'il manque un réglage (autre version, autre algorithme)."""
    specs = D.OPTUNA_PARAM_SPECS.get(algo) or D.DL_OPTUNA_PARAM_SPECS.get(algo) or D.LINEAR_OPTUNA_PARAM_SPECS.get(algo) or {}
    if not params or not space or set(space) - set(params):
        return None
    try:
        clipped = {name: min(max(float(params[name]), float(lo)), float(hi)) for name, (lo, hi) in space.items()}
    except (TypeError, ValueError):
        return None
    return {name: round(v) if specs.get(name, {}).get("type") == "int" else v for name, v in clipped.items()}


# ------------------------------------------------------------------------------------------------------- mesure sur le passé
def past_studies(root: Path) -> list[list[float | None]]:
    """Scores des essais de chaque étude trouvée sous `root`, fichiers ouverts en lecture seule et sans verrou."""
    out = []
    for path in sorted(root.glob("*/optuna.db")):
        try:
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro&immutable=1", uri=True)
        except sqlite3.Error:
            continue
        try:
            studies: dict[int, list[float | None]] = {}
            for study, state, value in conn.execute(
                    "SELECT t.study_id, t.state, v.value FROM trials t LEFT JOIN trial_values v ON v.trial_id = t.trial_id "
                    "WHERE t.state != 'RUNNING' ORDER BY t.study_id, t.number"):
                studies.setdefault(study, []).append(value if state == "COMPLETE" else None)
            out += [s for s in studies.values() if any(v is not None for v in s)]
        except sqlite3.Error:
            continue
        finally:
            conn.close()
    return out


def replay(studies: list[list[float | None]], patience: int) -> dict:
    """Part des essais évités et score interne perdu si la règle avait été active."""
    kept = losses = 0
    lost = []
    total = sum(len(s) for s in studies)
    for values in studies:
        n = stop_index(values, patience) or len(values)
        kept += n
        best = max(v for v in values if v is not None)
        seen = [v for v in values[:n] if v is not None]
        lost.append(best - max(seen) if seen else np.nan)
        losses += int(not seen or max(seen) < best)
    return {"patience": patience, "studies": len(studies), "trials": total, "saved": 1 - kept / total if total else 0.0,
            "changed": losses / len(studies) if studies else 0.0, "mean_loss": float(np.nanmean(lost)) if lost else 0.0,
            "p90_loss": float(np.nanquantile(lost, 0.9)) if lost else 0.0}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Rejoue l'arrêt du réglage sur les études passées (lecture seule).")
    parser.add_argument("runs", type=Path)
    parser.add_argument("--patience", type=int, nargs="+", default=[10, 15, 20, 30, 40])
    parser.add_argument("--min-length", type=int, default=30, help="études d'au moins ce nombre d'essais")
    args = parser.parse_args(argv)
    studies = [s for s in past_studies(args.runs) if len(s) >= args.min_length]
    print(f"{len(studies)} études, {sum(map(len, studies))} essais")
    for patience in args.patience:
        r = replay(studies, patience)
        print(f"patience {patience:>3} : {r['saved']:6.1%} d'essais évités ; meilleur réglage différent dans {r['changed']:5.1%} des études ; "
              f"score interne perdu {r['mean_loss']:.4f} en moyenne, {r['p90_loss']:.4f} au 90e centile")


if __name__ == "__main__":
    main()
