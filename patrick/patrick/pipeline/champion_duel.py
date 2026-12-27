"""Champion / challenger duel (option A, 2026-09-28), run at the end of a
walk-forward run, once per exported horizon.

Rule (ADR 0023, `validation/metric_panel.py`): the new run's model (challenger) replaces the model in title
(champion) only if it RANKS better -- `AUC_dir` strictly greater -- WITHOUT less reliable probabilities -- `Brier_up` at most
`BRIER_TOLERANCE` above the champion's -- on the SAME holdout (the AUC alone when a side has no Brier, `MCC_4cls` when a side has
no P(up) at all; F1 no longer takes part), both configurations being retrained on the SAME pre-holdout data. A win on the AUC
must also be significant (one-sided DeLong test, C27 / ADR 0038) and testable: under `forecast_tests.MIN_BLOCKS` independent
blocks the champion keeps the title (ADR 0046). The
champion's exported model cannot be scored as-is: it was retrained on its
whole history (`tracking/export.py`), which may overlap this holdout. Its
CONFIGURATION is replayed instead -- feature families and settings,
selection method, N, sampler, algorithm, hyperparameters -- on this run's
data snapshot and pre-holdout bars, with this run's target definition
(`objective`) and split (`validation`), through the very function that
scores the challenger (`engine._evaluate_holdout`). Its feature pool is
rebuilt only if its feature settings differ from this run's, and once per
end of run for horizons whose champions share them (`_rebuilt_pool`); the
rebuild takes the series it shares with this run's pools (particle filter;
EGARCH through the vol-model cache) instead of fitting them again.

At a descriptive horizon (`D.DESCRIPTIVE_HORIZONS`, ADR 0045) the holdout never decides: the champion keeps the title
(`descriptive_not_compared`) unless a rule that does not compare replaces it.

When a duel cannot compare both on the same holdout (no holdout: CPCV or a
history too short; one side below the minimum row counts), nothing changes:
no promotion, nothing archived or pruned. A duel that fails keeps the status
quo too -- it never fails the run. The loser is archived then pruned
(`tracking/champions.py`). Its export had already replaced the drift
reference of (symbol, horizon): a rejected challenger gives it back to the
champion that stays in title.
"""
from __future__ import annotations

import inspect
import json
import logging
import math
import sqlite3
import time
import traceback
from collections import OrderedDict

import numpy as np
import pandas as pd

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.core import settings
from patrick.core.run_log import run_logger
from patrick.pipeline import engine
from patrick.tracking import champions, relaunch_stats, side_hits
from patrick.tracking import db as trackdb
from patrick.validation import metric_panel, suspicion

logger = logging.getLogger(__name__)
log = run_logger()



def _metric(evaluation: dict | None, name: str) -> float | None:
    if evaluation is None:
        return None
    value = evaluation.get("metrics", {}).get(name)
    return None if value is None or math.isnan(value) else float(value)


def _f1(evaluation: dict | None) -> float | None:
    """F1_dir du holdout : n'intervient plus dans la décision (ADR 0023), seulement dans la détection d'un score impossible
    (`suspicion.f1_suspect`) et dans la colonne `champion.holdout_f1_dir` qui la sert."""
    return _metric(evaluation, "F1_dir")


def _one_direction(evaluation: dict | None) -> bool:
    """Holdout à une seule direction (ADR 0044) : `Acc_dir_p` sans `AUC_dir`. Copie locale de `suspicion.one_direction` : un worker démarré
    avant la mise à jour garde l'ancien `suspicion` en mémoire mais charge ce module en fin de run."""
    metrics = (evaluation or {}).get("metrics") or {}

    def finite(v) -> bool:
        try:
            return math.isfinite(float(v))
        except (TypeError, ValueError):
            return False
    return finite(metrics.get("Acc_dir_p")) and not finite(metrics.get("AUC_dir"))


def _suspect(evaluation: dict | None) -> str | None:
    """`suspicion.suspect_reason` sans le F1 de direction quand le holdout n'a qu'une direction (ADR 0044) : marche aussi avec l'ancien module."""
    metrics = (evaluation or {}).get("metrics")
    if metrics and _one_direction(evaluation):
        metrics = {k: v for k, v in metrics.items() if k != "F1_dir"}
    return suspicion.suspect_reason(metrics)


def _kept_f1(evaluation: dict | None) -> float | None:
    """F1 du holdout à enregistrer avec un champion : aucun sur un holdout à une seule direction, sinon le prochain duel le prendrait pour
    une fuite (`suspicion.f1_suspect`) et l'éjecterait sans duel."""
    return None if _one_direction(evaluation) else _f1(evaluation)


def _ranks_by_ic(evaluation: dict | None) -> bool:
    """Valeur exacte : le duel se joue sur l'IC, qu'un holdout à une seule direction n'empêche pas."""
    return metric_panel.value((evaluation or {}).get("metrics"), "IC") is not None


def _evaluable(evaluation: dict | None) -> bool:
    """Le holdout a produit au moins une mesure du panneau (AUC_dir, Brier_up, MCC_4cls, Acc_dir_p) : on peut comparer."""
    return evaluation is not None and metric_panel.has_any(metric_panel.panel(evaluation.get("metrics")))


# Mémoire des pools du champion, le temps d'UNE fin de run (un appel de `duel_and_promote`). Les champions des horizons d'une même
# cible viennent souvent du même lancement : mêmes réglages de variables, donc même pool reconstruit sur les données de ce run. Le
# construire une fois et le resservir aux horizons suivants donne les mêmes variables au bit près (mêmes entrées : données du run,
# cible, coupes, réglages) ; seules les sections que la construction du pool ne lit jamais sont hors de la clé (test garde-fou
# `test_the_pool_building_code_never_reads_a_section_left_out_of_the_key`). Deux pools au plus restent en mémoire : un pool pèse
# plusieurs centaines de Mo (variables de base + cache des plis).
POOL_MEMO_SIZE = 2
POOL_FREE_SECTIONS = frozenset({"name", "models", "selection", "sampler", "sampling", "tuning", "preregistration"})


def _pool_key(duel_config: RunConfig) -> str:
    """Clé de la mémoire des pools : la configuration rejouée, sans les sections que la construction du pool ne lit pas."""
    return duel_config.model_dump_json(exclude=set(POOL_FREE_SECTIONS))


def _rebuilt_pool(st, duel_config: RunConfig, pools: OrderedDict | None):
    """(pool_builder, feature_pool) du champion sur les données de ce run : resservi par `pools` s'il a déjà été construit pendant cette
    fin de run, sinon construit (et mémorisé). Sans `pools`, toujours construit (comportement d'origine)."""
    key = None if pools is None else _pool_key(duel_config)
    if key is not None and key in pools:
        pools.move_to_end(key)
        log.info("[CHAMPION] pool du champion déjà construit à un horizon précédent (mêmes réglages) : resservi")
        return pools[key]
    if pools is not None:
        while len(pools) >= POOL_MEMO_SIZE:
            pools.popitem(last=False)   # libéré AVANT de construire le suivant : jamais plus de POOL_MEMO_SIZE pools en mémoire
    base_pool = engine.build_base_feature_pool(st.raw, duel_config, st.target_col)
    fold_cuts = st.pool_builder.fold_cuts
    # Mêmes données et mêmes coupes que le run : les séries paramétriques identiques à celles du challenger (filtre particulaire) sont
    # reprises de ses pools déjà en cache plutôt que refaites (`engine.build_parametric_pool`, `donor`).
    pool_builder = engine._FoldPoolBuilder(st.raw, duel_config, st.target_col, base_pool, fold_cuts,
                                           conn=st.conn, snapshot_id=st.snapshot_id, donor_config=st.config)
    feature_pool = [c for c in pool_builder.get(fold_cuts[0]).columns if c != st.target_col]
    if pools is not None:
        pools[key] = (pool_builder, feature_pool)
    return pool_builder, feature_pool


def _champion_setup(st, champion: dict, horizon: int, pools: OrderedDict | None = None):
    """(best_cfg, duel_config, pool_builder, feature_pool, universe, pool_mode) replaying
    the champion's configuration on this run's data. `pools` : mémoire des pools de cette fin de run (`_rebuilt_pool`)."""
    run = st.conn.execute("SELECT config_json FROM run WHERE run_id = ?", (champion["run_id"],)).fetchone()
    if run is None:
        raise ValueError(f"champion run {champion['run_id']} not found")
    trial = champions.best_trial(st.conn, champion["run_id"])
    if trial is None:
        raise ValueError(f"champion run {champion['run_id']} has no best trial")
    meta = champions.model_meta(trial["artifact_path"])
    best_params = meta.get("best_params")
    if best_params is None:
        best_params = engine._parse_params(trial["params_json"]) if trial["params_json"] else {}
    best_cfg = {"horizon": horizon, "regime": meta.get("regime", trial["regime"]),
                "N": int(meta.get("N", trial["n_features"])), "sampler": meta.get("sampler", trial["sampler"]),
                "algo": meta.get("algo", trial["algo"]), "best_params": best_params}
    champion_config = RunConfig.model_validate_json(run[0])
    duel_config = champion_config.model_copy(update={
        "objective": st.config.objective, "validation": st.config.validation, "output": st.config.output})
    if duel_config.features.model_dump() == st.config.features.model_dump():
        pool_builder, feature_pool, pool_mode = st.pool_builder, st.feature_pool, "reused"
    else:
        pool_builder, feature_pool = _rebuilt_pool(st, duel_config, pools)
        pool_mode = "rebuilt"
    universe = engine._FoldUniverse(st.raw, st.target_col, duel_config)
    return best_cfg, duel_config, pool_builder, feature_pool, universe, pool_mode



def same_predictions(a: dict | None, b: dict | None) -> bool:
    """I35 : deux évaluations du holdout aux mêmes classes et mêmes P(hausse) -- le challenger reproduit le champion (même configuration
    relancée sur le même instantané). Une telle « ombre » n'apprendrait rien : elle est élaguée comme un challenger battu."""
    if not a or not b:
        return False
    ya, yb = a.get("y_pred"), b.get("y_pred")
    if ya is None or yb is None or len(ya) != len(yb) or not np.array_equal(np.asarray(ya), np.asarray(yb)):
        return False
    pa, pb = a.get("p_up"), b.get("p_up")
    if pa is None or pb is None:
        return pa is None and pb is None
    pa, pb = np.asarray(pa, dtype=float), np.asarray(pb, dtype=float)
    return pa.shape == pb.shape and bool(np.allclose(pa, pb, rtol=0.0, atol=1e-12, equal_nan=True))


def _describe(side_run_id: str, trial_id: int, cfg: dict, evaluation: dict | None) -> dict:
    metrics = (evaluation or {}).get("metrics")
    return {"run_id": side_run_id, "trial_id": trial_id, "algo": cfg["algo"], "N": int(cfg["N"]),
            "sampler": cfg["sampler"], "regime": cfg["regime"], "f1_dir": _f1(evaluation),
            "panel": metric_panel.panel(metrics), "metrics": metrics}


def _replace_suspect_champion(st, target: str, horizon: int, run_id: str, trial_id: int, champion: dict,
                              chal_f1: float | None, champ_f1: float | None, reason: str | None = None) -> dict:
    """Le titulaire affiche un score impossible (fuite de données) : il ne peut pas servir de référence, le challenger sain
    lui succède sans duel."""
    duel = {"rule": "champion suspect (score au-delà du plausible, voir validation/suspicion.py) : remplacé sans duel",
            "reason": reason or (f"F1_dir {champ_f1:.2f}" if champ_f1 is not None else None),
            "challenger": {"run_id": run_id, "trial_id": trial_id, "f1_dir": chal_f1},
            "champion": {"run_id": champion["run_id"], "trial_id": champion["trial_id"],
                         "f1_dir": champ_f1},
            "winner": "challenger"}
    champions.promote(st.conn, target, horizon, run_id, trial_id, reason="replaced_suspect_champion",
                      holdout_f1_dir=chal_f1)
    champions.archive(st.conn, champion["run_id"], role="replaced_champion", duel=duel)
    champions.prune_run(st.conn, champion["run_id"])
    return {"decision": "challenger_wins", "why": "suspect champion", "challenger_f1_dir": chal_f1,
            "champion_f1_dir": champ_f1, "pruned_run": champion["run_id"]}


def _replace_mute_champion(st, target: str, horizon: int, run_id: str, trial_id: int, champion: dict, chal_f1: float | None,
                           mute: dict) -> dict:
    """Le titulaire ne sait plus prédire depuis `relaunch_stats.MIN_FAILURES` jours ou plus : une série dont son modèle dépend est écartée par
    les portes de qualité du jour (`live_failure`). Le duel rejoue sa RECETTE sur les données d'aujourd'hui, qui sait se passer de la série ;
    son modèle enregistré, lui, ne le sait pas. Gagner ce duel le laissait muet en titre : 8 champions (GF=F, KE=F, OJ=F) le 01/12/2026, faute
    de LE=F, HE=F, ZO=F ou PL=F. Le challenger sain et évaluable lui succède sans duel."""
    duel = {"rule": "champion muet (une série d'entrée de son modèle est écartée, voir tracking/relaunch_stats.py) : remplacé sans duel",
            "reason": f"{mute['n']} jour(s) sans prédiction, colonnes absentes : {', '.join(mute.get('missing') or [])[:200]}",
            "challenger": {"run_id": run_id, "trial_id": trial_id, "f1_dir": chal_f1},
            "champion": {"run_id": champion["run_id"], "trial_id": champion["trial_id"]},
            "winner": "challenger"}
    champions.promote(st.conn, target, horizon, run_id, trial_id, reason="replaced_mute_champion", holdout_f1_dir=chal_f1)
    champions.archive(st.conn, champion["run_id"], role="replaced_champion", duel=duel)
    champions.prune_run(st.conn, champion["run_id"])
    return {"decision": "challenger_wins", "why": "mute champion", "challenger_f1_dir": chal_f1, "pruned_run": champion["run_id"]}


def legacy_reason(st, champion: dict) -> str | None:
    """Motif d'alignement du titulaire (`suspicion.alignment_reason` : change sous la règle des séances 1, Asie d'avant l'alignement version 2)
    quand le challenger, lui, en est exempt ; None sinon. Une cible macro retirée a son propre traitement : elle n'est pas concernée.
    N'appelle que des fonctions déjà là avant le 18/12/2026 : un worker démarré avant la mise à jour charge ce module en fin de run."""
    row = st.conn.execute("SELECT target, config_json FROM run WHERE run_id = ?", (champion["run_id"],)).fetchone()
    if row is None:
        return None
    try:
        cfg = json.loads(row[1]) if row[1] else {}
    except (TypeError, ValueError):
        return None
    reason = suspicion.alignment_reason(row[0], cfg if isinstance(cfg, dict) else {})
    if not reason or reason == suspicion.MACRO_TARGET_REASON:
        return None
    if suspicion.alignment_reason(st.config.objective.run_label(), st.config.model_dump(mode="json")):
        return None                         # un challenger sous la même règle ne vaut pas mieux : duel ordinaire
    return reason


def _replace_legacy_champion(st, target: str, horizon: int, run_id: str, trial_id: int, champion: dict, chal_f1: float | None,
                             reason: str) -> dict:
    """Le titulaire a été entraîné avant une correction d'alignement (`legacy_reason`). Le duel rejoue sa RECETTE avec l'alignement du
    challenger : la fuite n'y paraît plus et le titulaire gagnait, son modèle enregistré restant celui d'avant la correction (18/12/2026 : 27
    champions de change et d'Asie, 120 duels gagnés sur 124 relances, la ligne « À faire » ne baissait jamais). Le challenger aligné,
    évaluable et sain lui succède sans duel, comme pour un champion muet."""
    duel = {"rule": "champion entraîné avant une correction d'alignement (voir validation/suspicion.py) : remplacé sans duel",
            "reason": reason,
            "challenger": {"run_id": run_id, "trial_id": trial_id, "f1_dir": chal_f1},
            "champion": {"run_id": champion["run_id"], "trial_id": champion["trial_id"]},
            "winner": "challenger"}
    champions.promote(st.conn, target, horizon, run_id, trial_id, reason="replaced_legacy_champion", holdout_f1_dir=chal_f1)
    champions.archive(st.conn, champion["run_id"], role="replaced_champion", duel=duel)
    champions.prune_run(st.conn, champion["run_id"])
    return {"decision": "challenger_wins", "why": "legacy champion", "challenger_f1_dir": chal_f1, "pruned_run": champion["run_id"]}


def _read_holdout(purpose: str, run_id: str, *args, **kwargs):
    """`engine._evaluate_holdout` -- the only function that reads the holdout -- with the registry's `purpose` and
    `run_id` (`holdout_access`). A worker started before the update keeps the old `engine` in memory but loads this
    module at the end of the run (same case as `persist_holdout` below): that old function has no registry, the
    duel must still run."""
    read = engine._evaluate_holdout
    if "purpose" in inspect.signature(read).parameters:
        kwargs.update(purpose=purpose, run_id=run_id)
    return read(*args, **kwargs)


def _note_reuse(st, horizon: int, run_id: str, known_eval: dict) -> None:
    """Le challenger de l'horizon principal est jugé sur la lecture `final_eval` déjà faite par le run : pas de nouvelle lecture des
    données, mais la même lecture sert désormais à CHOISIR. Inscrite comme `champion_duel_reuse` (migration 0064), comptée dans
    `selecting`. Une base pas encore migrée refuse la finalité : le duel se joue quand même."""
    try:
        trackdb.record_holdout_access(
            st.conn, st.config.objective.run_label(), horizon, "champion_duel_reuse", run_id=run_id,
            holdout_start=str(st.all_dates_full[st.n_wf].date()), holdout_end=str(st.all_dates_full[-1].date()),
            n_rows=known_eval.get("n_test"), detail="réemploi de la lecture final_eval")
    except sqlite3.IntegrityError:
        traceback.print_exc()


RULE_LIVE = ("champion clearly below chance on its judged live predictions (tracking/live_record.failing): the title goes to an "
             "evaluable, non-suspect challenger whatever the holdout scores")


WORSE_THAN_BASELINE_ALPHA = 0.05

# C27 (200 idées, décision du 2026-12-11) : un challenger qui gagne le duel SUR L'AUC ne prend le titre que si l'écart est significatif
# au test de DeLong unilatéral à `DELONG_ALPHA` (dates de holdout communes, variance multipliée par l'horizon). Mesuré (A24,
# `validation/duel_noise.py`) : à talent égal, le challenger gagnait 48 à 51 % des duels ; avec DeLong décisif, 4 à 5 %. Une victoire
# « dans le bruit » laisse le titre au champion et garde le challenger en OMBRE (I35) : il se juge alors sur l'avenir, et une ombre
# nettement meilleure en réel est promue (`champions.promote_ahead_shadows`). Sous `forecast_tests.MIN_BLOCKS` blocs indépendants,
# voir `untestable_gate` (ADR 0046). Quand DeLong n'est pas calculable pour une autre raison (pas de P(hausse) ou de dates, variance
# nulle), la règle d'avant s'applique. Réglage machine `duel_delong_alpha` (0 = règle d'avant partout, ADR 0046 compris).
DELONG_ALPHA = 0.05
KEY_DELONG_ALPHA = "duel_delong_alpha"
DELONG_CRITERIA = (metric_panel.CRITERION_AUC_BRIER, metric_panel.CRITERION_AUC)
RULE_DELONG = ("challenger ahead on AUC_dir but not significantly (one-sided DeLong test, C27): the champion keeps the title, the "
               "challenger is judged on live data as a shadow")
# ADR 0046 (décision de Léon du 2026-12-18) : sous `forecast_tests.MIN_BLOCKS` blocs indépendants communs (lignes / h), DeLong n'est pas
# calculé et l'écart d'AUC ne peut pas être montré significatif. Mesuré à h20 et h30, ces victoires étaient dans le bruit (aucune sous
# 5 % à talent égal) et chacune élaguait l'ancien champion. Le titulaire garde donc le titre, comme pour une victoire dans le bruit.
RULE_UNTESTABLE = ("challenger ahead on AUC_dir but the common holdout has fewer than MIN_BLOCKS independent blocks: the gap cannot be "
                   "tested (ADR 0046), the champion keeps the title, the challenger is judged on live data as a shadow")


def delong_alpha() -> float:
    """Seuil unilatéral du test de DeLong décisif (réglage `duel_delong_alpha`, défaut `DELONG_ALPHA`) ; 0 = jamais décisif. Une valeur
    illisible ou hors de [0, 1) rend le défaut."""
    value = settings.load().get(KEY_DELONG_ALPHA, DELONG_ALPHA)
    try:
        alpha = float(value)
    except (TypeError, ValueError):
        return DELONG_ALPHA
    return alpha if 0.0 <= alpha < 1.0 else DELONG_ALPHA


def delong_gate(criterion: str | None, delong: dict | None, alpha: float) -> dict | None:
    """C27 : `{"alpha", "p_one_sided", "significant"}` quand le duel se joue sur l'AUC et que DeLong est calculable ; `None` sinon (la règle
    d'avant s'applique). `p_one_sided` : H1 = l'AUC du challenger est PLUS HAUTE."""
    if alpha <= 0 or criterion not in DELONG_CRITERIA or not delong:
        return None
    p, z = delong.get("p_value"), delong.get("z")
    if p is None or z is None or not (math.isfinite(float(p)) and math.isfinite(float(z))):
        return None
    p_one = float(p) / 2.0 if float(z) > 0 else 1.0 - float(p) / 2.0
    return {"alpha": alpha, "p_one_sided": round(p_one, 6), "significant": p_one < alpha}


def untestable_gate(criterion: str | None, delong: dict | None, horizon: int, alpha: float) -> dict | None:
    """ADR 0046 : `{"alpha", "p_one_sided": None, "significant": False, "testable": False, "blocks", "min_blocks"}` quand le duel se
    joue sur l'AUC et que le holdout commun (`delong["n"]` lignes) compte moins de `MIN_BLOCKS` blocs indépendants ; `None` sinon (pas de
    test enregistré, réglage à 0, autre critère, ou assez de blocs)."""
    from patrick.validation.forecast_tests import MIN_BLOCKS

    if alpha <= 0 or criterion not in DELONG_CRITERIA or not delong:
        return None
    blocks = float(delong.get("n") or 0) / max(int(horizon), 1)
    if blocks >= MIN_BLOCKS:
        return None
    return {"alpha": alpha, "p_one_sided": None, "significant": False, "testable": False, "blocks": round(blocks, 2),
            "min_blocks": MIN_BLOCKS}


def delong_record(chal_eval: dict | None, champ_eval: dict | None, horizon: int) -> dict | None:
    """Test de DeLong de l'écart d'AUC de direction entre challenger et champion, sur leurs dates de holdout communes
    (`validation/forecast_tests.delong_test`). Enregistré avec le duel ; décisif depuis C27 quand le duel se joue sur l'AUC
    (`delong_gate`, ADR 0038). `None` quand une P(hausse) ou les dates manquent."""
    from patrick.validation.forecast_tests import delong_test

    try:
        frames = []
        for ev in (chal_eval, champ_eval):
            if not ev or ev.get("p_up") is None or ev.get("test_dates") is None:
                return None
            frames.append(pd.DataFrame({"y": np.isin(np.asarray(ev["y_true"]), (2, 3)).astype(float),
                                        "p": np.asarray(ev["p_up"], dtype=float)}, index=pd.Index(ev["test_dates"])))
        common = frames[0].join(frames[1], lsuffix="_chal", rsuffix="_champ", how="inner")
        out = delong_test(common["y_chal"], common["p_chal"], common["p_champ"], h=horizon)
    except Exception:  # noqa: BLE001 -- mesure d'appoint : jamais un échec de duel
        traceback.print_exc()
        return None
    return {"auc_challenger": out["auc_a"], "auc_champion": out["auc_b"], "z": out["z"], "p_value": out["p_value"], "n": out["n"]}


def linear_baseline_record(st, horizon: int, best_h: dict, run_id: str, chal_eval: dict | None) -> dict | None:
    """A35 (200 idées, 2026-12-08) : la configuration du challenger (variables, N, échantillonneur, régime) rejouée sur le MÊME holdout avec
    une régression logistique à filet élastique, réglages par défaut (`models/linear.py`). Un modèle qui ne bat pas cette logistique
    n'apporte rien. INFORMATIF : enregistré avec le duel (`duel_outcome.beats_linear`, migration 0065), il ne change pas la règle (ADR
    0023). La lecture du holdout est inscrite comme `diagnostic` : elle ne sert pas à choisir. `None` quand le challenger est lui-même
    linéaire, non évaluable, ou en cas de panne."""
    from patrick.models.linear import LINEAR_ALGO

    if chal_eval is None or best_h.get("algo") == LINEAR_ALGO or not _evaluable(chal_eval):
        return None
    cfg = {**best_h, "algo": LINEAR_ALGO, "best_params": {}}
    try:
        lin_eval = _read_holdout(
            "diagnostic", run_id,
            st.conn, st.snapshot_id, st.pool_builder, st.target_col, st.feature_pool, st.config,
            st.all_dates_full, st.n_wf, cfg, st.seed, universe=st.universe)
    except Exception:  # noqa: BLE001 -- mesure d'appoint : jamais un échec de duel
        traceback.print_exc()
        return None
    if not _evaluable(lin_eval):
        return None
    verdict = metric_panel.duel_verdict(chal_eval.get("metrics"), (lin_eval or {}).get("metrics"))
    if verdict is None:
        return None
    return {"algo": LINEAR_ALGO, "N": int(best_h["N"]), "sampler": best_h.get("sampler"), "criterion": verdict["criterion"],
            "challenger_score": verdict["challenger_score"], "linear_score": verdict["champion_score"],
            "challenger_beats_linear": verdict["winner"] == "challenger", "reason": verdict["reason"],
            "panel": verdict["champion"], "delong": delong_record(chal_eval, lin_eval, horizon)}


def worse_than_baseline(conn, run_id: str) -> dict | None:
    """Le modèle de ce run fait-il SIGNIFICATIVEMENT PIRE que sa baseline sur le holdout ? DM bilatéral de `dm_result` (classe d'actifs,
    échantillon holdout), statistique positive (le modèle perd plus) et p < `WORSE_THAN_BASELINE_ALPHA`. `None` sinon ou sans résultat.

    Mesuré dans les mondes nuls (KNOWN_ISSUES, « Validité statistique mesurée ») : 3 marches aléatoires sur 12 donnaient un modèle
    significativement pire qu'une persistance naïve, et rien n'empêchait un tel modèle de prendre le titre (ajout du 2026-12-06)."""
    try:
        row = conn.execute(
            "SELECT baseline, dm_stat, p_value FROM dm_result WHERE run_id = ? AND kind = 'class_specific' AND sample = 'holdout'",
            (run_id,)).fetchone()
    except sqlite3.OperationalError:    # A44 : base sans la table (pas encore migrée) ; toute autre erreur remonte, la garde ne saute pas en silence
        return None
    if row is None or row[1] is None or row[2] is None:
        return None
    baseline, stat, p = row[0], float(row[1]), float(row[2])
    return {"baseline": baseline, "dm_stat": stat, "p_value": p} if stat > 0 and p < WORSE_THAN_BASELINE_ALPHA else None


def _champion_live(conn, champion: dict, horizon: int) -> dict | None:
    """`{"n", "hits", "failing"}` du champion en réel, ou `None` sans prédiction jugée. Une panne de lecture ne fausse jamais un duel :
    elle le laisse se jouer sur le holdout seul."""
    try:
        from patrick.tracking import live_record

        n, hits = live_record.records(conn, [champion["trial_id"]]).get(champion["trial_id"], (0, 0))
        return {"n": n, "hits": hits, "failing": live_record.failing(n, hits, horizon)} if n else None
    except Exception:  # noqa: BLE001 -- mesure d'appoint
        traceback.print_exc()
        return None


def _duel_one(st, horizon: int, best_h: dict, trial_id: int, known_eval: dict | None, *, pools: OrderedDict | None = None) -> dict:
    target = st.config.objective.run_label()
    run_id = st.run_ids[horizon]
    champion = champions.current(st.conn, target, horizon, exclude_run_ids=list(st.run_ids.values()))
    if not (st.is_walkforward and st.has_holdout):
        if champion is None:
            champions.promote(st.conn, target, horizon, run_id, trial_id, reason="first_no_holdout")
            return {"decision": "promoted_first", "run_id": run_id}
        return {"decision": "not_compared", "why": "no holdout for this run", "champion": champion["run_id"]}

    if known_eval is not None:
        _note_reuse(st, horizon, run_id, known_eval)
    chal_eval = known_eval if known_eval is not None else _read_holdout(
        "champion_duel_challenger", run_id,
        st.conn, st.snapshot_id, st.pool_builder, st.target_col, st.feature_pool, st.config,
        st.all_dates_full, st.n_wf, best_h, st.seed, universe=st.universe)
    if chal_eval is not None and known_eval is None:
        # Le holdout de CET horizon fait partie du run, qu'il gagne le duel ou non. `getattr` : un worker démarré avant la mise à jour garde
        # l'ancien `engine` en mémoire (sans `persist_holdout`) mais charge ce module-ci à la fin du run ; le duel ne doit pas en échouer.
        persist = getattr(engine, "persist_holdout", None)
        if persist is not None:
            try:
                persist(st, trial_id, chal_eval)
            except Exception:  # noqa: BLE001 -- enregistrer le holdout est de l'archivage : il ne doit jamais empêcher le duel
                traceback.print_exc()
    chal_f1 = _kept_f1(chal_eval)
    chal_reason = _suspect(chal_eval)
    if chal_reason:
        # Un score pareil est une fuite de données, pas une performance : jamais de titre (data/alignment.py).
        return {"decision": "suspect_not_promoted", "why": chal_reason, "challenger_f1_dir": chal_f1}
    linear = linear_baseline_record(st, horizon, best_h, run_id, chal_eval)
    decision = _judge(st, target, horizon, run_id, trial_id, best_h, champion, chal_eval, chal_f1, linear, pools=pools)
    decision.setdefault("linear_baseline", linear)
    return decision


def _judge(st, target: str, horizon: int, run_id: str, trial_id: int, best_h: dict, champion: dict | None, chal_eval: dict | None,
           chal_f1: float | None, linear: dict | None, *, pools: OrderedDict | None = None) -> dict:
    """Suite du duel, une fois le challenger lu, sain, et mesuré contre la référence linéaire (`linear`)."""
    if champion is None:
        champions.promote(st.conn, target, horizon, run_id, trial_id, reason="first", holdout_f1_dir=chal_f1)
        return {"decision": "promoted_first", "run_id": run_id, "challenger_f1_dir": chal_f1}
    if suspicion.f1_suspect(champion.get("holdout_f1_dir")):
        return _replace_suspect_champion(st, target, horizon, run_id, trial_id, champion, chal_f1,
                                         float(champion["holdout_f1_dir"]))
    if not _evaluable(chal_eval):
        return {"decision": "not_compared", "why": "challenger not evaluable on the holdout",
                "champion": champion["run_id"]}
    worse = worse_than_baseline(st.conn, run_id)
    if worse is not None:
        return {"decision": "worse_than_baseline_not_promoted", "champion": champion["run_id"], "challenger_f1_dir": chal_f1,
                "why": f"significativement pire que la baseline {worse['baseline']} sur le holdout (DM = {worse['dm_stat']:.2f}, "
                       f"p = {worse['p_value']:.3f})"}
    mute = relaunch_stats.live_failure(st.conn, champion["run_id"])
    if mute is not None:
        return _replace_mute_champion(st, target, horizon, run_id, trial_id, champion, chal_f1, mute)
    legacy = legacy_reason(st, champion)
    if legacy is not None:
        return _replace_legacy_champion(st, target, horizon, run_id, trial_id, champion, chal_f1, legacy)
    if horizon in D.DESCRIPTIVE_HORIZONS:
        # ADR 0045 (décision de Léon du 2026-12-18) : à un horizon descriptif, le holdout ne départage pas deux modèles (h252 : 0,29 bloc
        # indépendant, une seule direction dans 60 % des runs). Le titulaire garde le titre, sans relire le holdout pour lui ; ni archive ni
        # élagage, comme `holdout_not_evaluable`. Seul un champion nettement sous le hasard en réel suit encore la règle d'avant.
        live = _champion_live(st.conn, champion, horizon)
        if not (live and live["failing"]):
            if champion.get("implicit"):
                # Titulaire implicite (dernier run terminé, sans ligne `champion`) : inscrit, sinon le run qui vient de finir le deviendrait.
                champions.promote(st.conn, target, horizon, champion["run_id"], champion["trial_id"], reason="kept_descriptive",
                                  holdout_f1_dir=champion.get("holdout_f1_dir"))
            return {"decision": "descriptive_not_compared", "why": f"horizon descriptif ({horizon} j) : le holdout ne départage pas",
                    "champion": champion["run_id"], "challenger_f1_dir": chal_f1, **({"champion_live": live} if live else {})}
    if _one_direction(chal_eval) and not _ranks_by_ic(chal_eval):
        # ADR 0044 : un holdout sans les deux directions ne classe pas deux modèles de direction (AUC indéfinie, F1 trivial). Ni suspect ni
        # promu : le titulaire garde le titre, sans relire le holdout pour lui.
        return {"decision": "holdout_not_evaluable", "why": "holdout à une seule direction (AUC de direction indéfinie)", "champion": champion["run_id"], "challenger_f1_dir": None}

    champ_cfg, duel_config, pool_builder, feature_pool, universe, pool_mode = _champion_setup(st, champion, horizon, pools=pools)
    champ_eval = _read_holdout(
        "champion_duel_champion", run_id,
        st.conn, st.snapshot_id, pool_builder, st.target_col, feature_pool, duel_config,
        st.all_dates_full, st.n_wf, champ_cfg, st.seed, universe=universe)
    champ_f1 = _kept_f1(champ_eval)
    if not _evaluable(champ_eval):
        return {"decision": "not_compared", "why": "champion configuration not evaluable on this holdout",
                "champion": champion["run_id"]}
    # Même règle que pour le challenger (`suspect_reason` : F1, AUC à 4 classes, AUC de direction), pas le seul F1.
    champ_reason = _suspect(champ_eval)
    if champ_reason:
        return _replace_suspect_champion(st, target, horizon, run_id, trial_id, champion, chal_f1, champ_f1, champ_reason)

    verdict = metric_panel.duel_verdict((chal_eval or {}).get("metrics"), (champ_eval or {}).get("metrics"))
    if verdict is None:
        return {"decision": "not_compared", "why": "no common metric on this holdout", "champion": champion["run_id"]}
    chal_score, champ_score = verdict["challenger_score"], verdict["champion_score"]
    delong = delong_record(chal_eval, champ_eval, horizon)
    gate = None
    if verdict["winner"] == "challenger":
        alpha = delong_alpha()
        gate = delong_gate(verdict["criterion"], delong, alpha) or untestable_gate(verdict["criterion"], delong, horizon, alpha)
    in_noise = gate is not None and not gate["significant"]          # C27 : victoire sur l'AUC dans le bruit, ou non testable (ADR 0046)
    untestable = in_noise and gate.get("testable") is False
    holdout_wins = verdict["winner"] == "challenger" and not in_noise
    # Le holdout date de l'entraînement du champion ; son résultat RÉEL, lui, continue de s'écrire. Un champion nettement sous le hasard en
    # réel (`live_record.failing`) cède le titre à un challenger évaluable et non suspect, même mieux noté que lui sur le holdout.
    live = _champion_live(st.conn, champion, horizon)
    live_override = bool(live and live["failing"]) and not holdout_wins
    challenger_wins = holdout_wins or live_override
    shadow_kept = False
    duel = {
        "rule": RULE_LIVE if live_override else (RULE_UNTESTABLE if untestable else RULE_DELONG if in_noise else verdict["rule"]),
        "champion_live": live,
        "criterion": verdict["criterion"],
        "reason": verdict["reason"],
        "brier_tolerance": metric_panel.BRIER_TOLERANCE,
        **({"r2_tolerance": metric_panel.R2_TOLERANCE} if verdict["criterion"] == metric_panel.CRITERION_IC_R2 else {}),
        "challenger_score": chal_score,
        "champion_score": champ_score,
        "holdout_start": str(st.all_dates_full[st.n_wf].date()),
        "holdout_end": str(st.all_dates_full[-1].date()),
        "data_snapshot": st.snapshot_id,
        "champion_pool": pool_mode,
        "challenger": _describe(run_id, trial_id, best_h, chal_eval),
        "champion": _describe(champion["run_id"], champion["trial_id"], champ_cfg, champ_eval),
        "winner": "challenger" if challenger_wins else "champion",
        "delong": delong,
        **({"delong_gate": gate} if gate is not None else {}),
        "linear_baseline": linear,
    }
    if challenger_wins:
        champions.promote(st.conn, target, horizon, run_id, trial_id, reason="won_duel", holdout_f1_dir=chal_f1)
        champions.archive(st.conn, champion["run_id"], role="replaced_champion", duel=duel)
        champions.prune_run(st.conn, champion["run_id"])
        loser = champion["run_id"]
    else:
        champions.promote(st.conn, target, horizon, champion["run_id"], champion["trial_id"],
                          reason="won_duel", holdout_f1_dir=champ_f1)
        champions.archive(st.conn, run_id, role="rejected_challenger", duel=duel)
        if not live_override and champions.shadow_eligible(chal_score, champ_score) and not same_predictions(chal_eval, champ_eval):
            # I35 : battu de peu, il reste en ombre et se juge sur l'avenir (`champions.keep_as_shadow`).
            champions.keep_as_shadow(st.conn, target, horizon, run_id, trial_id, champion["run_id"], verdict["criterion"],
                                     None if chal_score is None or champ_score is None else round(champ_score - chal_score, 4))
            shadow_kept = True
        else:
            champions.prune_run(st.conn, run_id)
        loser = run_id
    return {"decision": duel["winner"] + "_wins", "challenger_f1_dir": chal_f1, "champion_f1_dir": champ_f1,
            **({"shadow": run_id} if shadow_kept else {}),
            "criterion": verdict["criterion"], "reason": verdict["reason"], "challenger_score": chal_score, "champion_score": champ_score,
            "challenger_panel": verdict["challenger"], "champion_panel": verdict["champion"], "pruned_run": None if shadow_kept else loser,
            **({"live_override": True, "champion_live": live} if live_override else {}),
            **({"delong_gate": gate} if gate is not None else {}),
            **({"in_noise": True} if in_noise and not untestable and not live_override else {}),
            **({"untestable": True} if untestable and not live_override else {})}


def _restore_drift_reference(st, horizon: int) -> None:
    """A rejected challenger was pruned, but its export (before the duel) had replaced the drift reference of
    (symbol, horizon), shared by every run of the pair: put back what the champion in title had. A challenger
    still there (crowned, or not judged) keeps its own, the latest run being the one the app uses. A challenger kept in shadow (I35)
    is not the model of the cell either: the champion's reference is put back."""
    before = getattr(st, "drift_reference_before", {}).get(horizon)
    if before is None:
        return
    row = st.conn.execute("SELECT status, error FROM run WHERE run_id = ?", (st.run_ids[horizon],)).fetchone()
    if row is not None and trackdb.status_label(row[0], row[1]) != "shadow":
        return
    if row is not None:
        # I35 : la référence de l'ombre est gardée, elle lui revient si elle est promue (`champions.promote_ahead_shadows`).
        champions.stash_shadow_drift_reference(
            st.conn, st.run_ids[horizon], trackdb.get_drift_references(st.conn, st.config.objective.target_symbol, horizon))
    trackdb.replace_drift_references(st.conn, st.config.objective.target_symbol, horizon, before)


def _job_of(st, horizon: int) -> str | None:
    try:
        row = st.conn.execute("SELECT job_id FROM run WHERE run_id = ?", (st.run_ids[horizon],)).fetchone()
        return row[0] if row else None
    except Exception as exc:  # noqa: BLE001 -- mesure : jamais bloquante
        logger.debug("mesure : jamais bloquante : %s: %s", type(exc).__name__, exc)
        return None


def _note_duel(st, horizon: int, job_id: str | None, decision: dict, duration_s: float) -> None:
    """Garde l'issue du duel (`duel_outcome`) : sans elle, savoir si une relance conseillée a valu son temps de calcul est impossible, le run battu étant élagué.
    `shadow` : ce que la règle d'arrêt anticipé (`early_stop_shadow`), observée sans agir, aurait fait pour cet horizon."""
    try:
        relaunch_stats.record_duel(st.conn, job_id=job_id, run_id=st.run_ids[horizon], target=st.config.objective.run_label(), horizon=horizon,
                                   decision=decision, duration_s=duration_s, shadow=getattr(st, "early_stop_shadow", {}).get(horizon))
    except Exception:  # noqa: BLE001 -- mesure : jamais bloquante
        traceback.print_exc()


def _tested(st, horizon: int) -> dict | None:
    """Ce que le modèle de cet horizon vaut sur ses plis de test (AUC, Brier..., réussite des annonces de hausse et de baisse), lu AVANT le
    duel : battu, il est élagué avec ses prédictions, et le lancement ne pourrait plus rien dire de lui (`tracking/recent_launches.py`)."""
    run_id = st.run_ids[horizon]
    try:
        metrics = (trackdb.batch_best_metrics(st.conn, [run_id]).get(run_id) or {}).get("test")
        return {"run_id": run_id, "panel": metric_panel.panel(metrics), "sides": side_hits.batch_side_hits(st.conn, [run_id]).get(run_id)}
    except Exception:  # noqa: BLE001 -- mesure : jamais bloquante
        traceback.print_exc()
        return None


def duel_and_promote(st, final_best_by_horizon: dict[int, dict], trial_id_by_horizon: dict[int, int],
                     holdout_evals: dict[int, dict] | None = None) -> dict[int, dict]:
    """One duel per exported horizon. `holdout_evals`: challenger holdout
    evaluations already computed by the run (`_final_holdout`), reused."""
    holdout_evals = holdout_evals or {}
    decisions: dict[int, dict] = {}
    pools: OrderedDict = OrderedDict()     # pools du champion déjà construits pendant CETTE fin de run (`_rebuilt_pool`)
    for horizon, best_h in final_best_by_horizon.items():
        trial_id = trial_id_by_horizon.get(horizon)
        if trial_id is None:
            continue
        t_start = time.time()
        job_id, tested = _job_of(st, horizon), _tested(st, horizon)      # avant le duel : le run d'un challenger battu est élagué avec lui
        try:
            decisions[horizon] = _duel_one(st, horizon, best_h, trial_id, holdout_evals.get(horizon), pools=pools)
        except Exception as exc:  # noqa: BLE001 -- a failed duel keeps the status quo, it never fails a finished run
            traceback.print_exc()
            decisions[horizon] = {"decision": "error", "error": f"{type(exc).__name__}: {exc}"}
        if tested is not None:
            decisions[horizon]["tested"] = tested
        try:
            _restore_drift_reference(st, horizon)
        except Exception:  # noqa: BLE001 -- same rule: housekeeping after a duel never fails a finished run
            traceback.print_exc()
        d = decisions[horizon]
        _note_duel(st, horizon, job_id, d, time.time() - t_start)
        scores = ""
        if "challenger_panel" in d:
            scores = " (" + " · ".join(
                f"{key} {metric_panel.fmt(key, d['challenger_panel'].get(key))} vs {metric_panel.fmt(key, d['champion_panel'].get(key))}"
                for key in metric_panel.PANEL_KEYS) + f" ; {d['criterion']} -> {d.get('reason')})"
        elif "champion_score" in d and d["champion_score"] is not None and d["challenger_score"] is not None:
            scores = f" (challenger {d['criterion']}={d['challenger_score']:.4f} vs champion {d['champion_score']:.4f})"
        linear = d.get("linear_baseline")
        if linear:
            scores += (f" ; référence logistique {linear['criterion']}={linear['linear_score']:.4f} : "
                       + ("battue" if linear["challenger_beats_linear"] else "NON battue"))
        log.info(f"[CHAMPION] h={horizon}d: {d['decision']}{scores} [{time.time() - t_start:.0f}s]")
    return decisions
