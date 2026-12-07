"""Fonds, pilote automatique : sélection automatique des modèles pertinents à trader.

Lecture seule. Une cellule est un couple (cible, horizon) ; son modèle est le champion en titre (table `champion`).
Les critères, dans l'ordre (le premier échec est le motif d'exclusion) : pas une série FRED, pas un modèle d'alpha, pas
un horizon descriptif, score non suspect, signal live frais ; puis, au niveau `strict`, la cible survit à la correction
de Benjamini-Hochberg et le test de Diebold-Mariano de la cellule conclut (p < `alpha_dm`). Au niveau `large`, seuls les
quatre premiers critères comptent ; au niveau `dm`, les quatre premiers plus le seul test de Diebold-Mariano ; au niveau `bh`,
les quatre premiers plus la seule correction de Benjamini-Hochberg. Au niveau `auc` (fonds réels PEA et CTO, ADR 0026), les critères communs
plus une AUC de direction du holdout strictement au-dessus de `auc_floor` (0,5 = le hasard) : tous les signaux qui classent mieux que le hasard, sans
preuve exigée. Chaque modèle retenu porte alors `evidence` : `tested` s'il passe en plus la correction de Benjamini-Hochberg ET le test de
Diebold-Mariano, `auc` sinon ; les modèles testés passent devant (ils prennent les premières places quand le capital n'en laisse pas pour tous). Spécification : `docs/superpowers/specs/2026-10-16-fonds-pilote-automatique-design.md`.

Gamme des fonds réels (ADR 0033) : `proof` ajoute une preuve exigée au niveau `auc` (`dm` : le test de Diebold-Mariano conclut ; `tested` :
il conclut ET la cible survit à la correction de Benjamini-Hochberg) ; `rank="score"` classe par le facteur de `fund.signal_score` (avantage
net attendu après frais) au lieu des preuves puis de la p ; `one_per_target` ne garde qu'un horizon par cible (le mieux classé) ; `admit`
(passé par le pilote) écarte AVANT le plafond `max_models` ce que l'enveloppe ne peut pas détenir, pour que le plafond ne soit pas rempli
de cellules inutilisables.

Ce module ne regarde ni les cotations ni l'instrument : ce qui rend une cellule négociable (cotation disponible,
instrument possible dans l'enveloppe) se vérifie dans `fund.autopilot`, qui ajoute ses propres motifs d'exclusion.
"""
from __future__ import annotations

import datetime as dt
import math
import sqlite3
from collections.abc import Callable
from dataclasses import asdict, dataclass

from patrick.config import defaults as D
from patrick.config import universe_extension as UX
from patrick.config.target_label import is_alpha_label, is_value_label, split_run_label
from patrick.config.targets import is_withdrawn_target, withdrawn_note
from patrick.core.clock import utc_today
from patrick.fund import signal_score, store
from patrick.simulate import engine as sim_engine
from patrick.tracking import db as trackdb
from patrick.tracking import history as trackhistory
from patrick.tracking import live_record
from patrick.tracking import stats as trackstats
from patrick.validation import suspicion
from patrick.validation.diebold_mariano import one_sided_better_p

TIERS = ("strict", "large", "dm", "bh", "auc")
PROOFS = ("none", "dm", "tested")      # preuve exigée en plus (niveau `auc`, fonds réels) : aucune, Diebold-Mariano, Diebold-Mariano et Benjamini-Hochberg
RANKS = ("evidence", "score")          # classement : preuves puis p de Diebold-Mariano, ou facteur `fund.signal_score`
BH_TIERS = ("strict", "bh")            # niveaux qui exigent la correction de Benjamini-Hochberg (cible)
DM_TIERS = ("strict", "dm")            # niveaux qui exigent le test de Diebold-Mariano (cellule)
AUC_TIERS = ("auc",)                   # niveaux qui exigent une AUC de direction au-dessus du hasard (holdout) ; la preuve statistique ne sert qu'à classer
EVIDENCE_TESTED, EVIDENCE_AUC = "tested", "auc"
PRIOR_MIN_CELLS = 30                   # cellules d'un horizon sous lesquelles la loi a priori du score se lit sur tous les horizons du périmètre
_CHUNK = 500

LABELS = {
    "fred": "série FRED (non négociable)",
    "untradable": "indice non négociable (volatilité ou taux) : P&L seulement illustratif",
    "withdrawn": "plus une cible (rétrogradée en variable ou série inexploitable)",
    "alpha": "modèle d'alpha (paire couverte : non gérée par le pilote)",
    "descriptive": "horizon descriptif (pas un signal de portefeuille)",
    "suspect": "score suspect (fuite de données probable)",
    "alignment": "devise entraînée avant la correction d'alignement (signal du jour recouvrant le label)",
    "no_live": "aucun signal live",
    "stale": "signal live trop ancien",
    "live": "résultat réel nettement sous le hasard",
    "auc": "AUC de direction du holdout pas au-dessus du hasard",
    "no_auc": "AUC de direction non mesurée (rattrapage des mesures en cours)",
    "bh": "cible écartée par la correction pour tests multiples (Benjamini-Hochberg)",
    "dm": "test de Diebold-Mariano non concluant",
    "cap": "au-delà du nombre maximal de modèles",
    "duplicate": "cible déjà tenue sur un horizon mieux classé (une position par actif)",
    "flat": "signal qui ne change presque jamais de sens sur le holdout (rien à suivre sans vente à découvert)",
}


@dataclass(frozen=True)
class Policy:
    """Réglages de la sélection (valeurs par défaut : voir la spec, §3)."""
    tier: str = "strict"
    alpha_dm: float = 0.05
    alpha_bh: float = 0.10
    fresh_days: int = 7
    max_models: int | None = 40                     # None = aucun plafond
    horizons: tuple[int, ...] | None = None          # périmètre : seulement ces horizons (None = tous)
    groups: tuple[str, ...] | None = None            # périmètre : seulement ces groupes de l'univers (classes d'actifs)
    live_gate: bool = True                           # écarte un modèle dont le réel est nettement sous le hasard (`tracking/live_record.py`)
    auc_floor: float = 0.5                           # niveau `auc` : AUC de direction (holdout) strictement au-dessus de ce seuil
    proof: str = "none"                              # preuve exigée en plus : `none`, `dm` (Diebold-Mariano) ou `tested` (Diebold-Mariano + Benjamini-Hochberg)
    rank: str = "evidence"                           # `evidence` (preuves puis p de Diebold-Mariano) ou `score` (`fund.signal_score`)
    one_per_target: bool = False                     # un seul horizon par cible : le mieux classé

    @classmethod
    def from_dict(cls, raw: dict | None) -> Policy:
        raw = raw or {}
        if not isinstance(raw, dict):
            raise store.FundError("politique de sélection invalide : objet attendu")
        base = cls()
        tier = raw.get("tier", base.tier)
        if tier not in TIERS:
            raise store.FundError(f"tier inconnu : {tier!r} ({', '.join(TIERS)})")
        proof, rank = raw.get("proof", base.proof), raw.get("rank", base.rank)
        if proof not in PROOFS:
            raise store.FundError(f"proof inconnu : {proof!r} ({', '.join(PROOFS)})")
        if rank not in RANKS:
            raise store.FundError(f"rank inconnu : {rank!r} ({', '.join(RANKS)})")
        return cls(tier=tier,
                   alpha_dm=_probability(raw.get("alpha_dm", base.alpha_dm), "alpha_dm"),
                   alpha_bh=_probability(raw.get("alpha_bh", base.alpha_bh), "alpha_bh"),
                   fresh_days=_count(raw.get("fresh_days", base.fresh_days), "fresh_days", 365),
                   max_models=(None if "max_models" in raw and raw["max_models"] is None
                               else _count(raw.get("max_models", base.max_models), "max_models", 5000)),
                   horizons=_scope(raw.get("horizons"), "horizons", int), groups=_scope(raw.get("groups"), "groups", str),
                   live_gate=_flag(raw.get("live_gate", base.live_gate), "live_gate"),
                   auc_floor=_auc_floor(raw.get("auc_floor", base.auc_floor)), proof=proof, rank=rank,
                   one_per_target=_flag(raw.get("one_per_target", base.one_per_target), "one_per_target"))

    def to_dict(self) -> dict:
        return asdict(self)


def _auc_floor(value) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise store.FundError(f"auc_floor invalide : nombre attendu ({value!r})") from exc
    if isinstance(value, bool) or not math.isfinite(out) or not 0.5 <= out < 1.0:
        raise store.FundError("auc_floor invalide : entre 0,5 (inclus : le hasard) et 1 (exclu) attendu")
    return out


def _flag(value, name: str) -> bool:
    if not isinstance(value, bool):
        raise store.FundError(f"{name} invalide : booléen attendu")
    return value


def _scope(value, name: str, kind: type) -> tuple | None:
    """Liste d'entiers >= 1 (horizons) ou de textes non vides (groupes) ; None = pas de restriction."""
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or not value:
        raise store.FundError(f"{name} invalide : liste non vide attendue")
    for item in value:
        ok = (isinstance(item, int) and not isinstance(item, bool) and item >= 1) if kind is int else (
            isinstance(item, str) and item.strip() != "")
        if not ok:
            raise store.FundError(f"{name} invalide : {'entiers >= 1' if kind is int else 'textes'} attendus ({item!r})")
    return tuple(value)


def _probability(value, name: str) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise store.FundError(f"{name} invalide : nombre attendu ({value!r})") from exc
    if isinstance(value, bool) or not math.isfinite(out) or not 0.0 < out < 1.0:
        raise store.FundError(f"{name} invalide : entre 0 et 1 exclus attendu")
    return out


def _count(value, name: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise store.FundError(f"{name} invalide : entier entre 1 et {maximum} attendu")
    return value


def _chunks(items: list, size: int = _CHUNK):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _fred_symbols() -> frozenset[str]:
    return frozenset(sym for sym, _, src in D.DEFAULT_TARGET_CHOICES if src == "fred")


def _latest_live(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    for chunk in _chunks(trial_ids):
        marks = ",".join("?" for _ in chunk)
        out.update(conn.execute(f"SELECT trial_id, MAX(ts) FROM prediction WHERE split = 'live' "
                                f"AND trial_id IN ({marks}) GROUP BY trial_id", chunk).fetchall())
    return out


def _dm_results(conn: sqlite3.Connection, run_ids: list[str]) -> dict[str, dict]:
    """Test de Diebold-Mariano de chaque run, lu comme la famille BH le lit (ADR 0003) : `p_value` = p UNILATÉRALE « le modèle fait mieux
    que sa baseline », calculée sur le holdout seulement. La p stockée est bilatérale : prise telle quelle (jusqu'au 24/11), un modèle
    significativement MOINS BON passait le niveau `dm`. Un test du dernier pli de walk-forward (données qui ont servi à choisir le modèle,
    biaisées vers la significativité) n'est pas une preuve : `p_value` None et `reason` le dit."""
    out: dict[str, dict] = {}
    for chunk in _chunks(run_ids):
        marks = ",".join("?" for _ in chunk)
        for run_id, dm_stat, p_value, sample in conn.execute(
                f"SELECT run_id, dm_stat, p_value, sample FROM dm_result WHERE kind = 'class_specific' "
                f"AND run_id IN ({marks})", chunk):
            on_holdout = sample == "holdout"
            p_better = one_sided_better_p(p_value, dm_stat) if on_holdout else None
            reason = None
            if not on_holdout:
                reason = "test de Diebold-Mariano calculé sur le dernier pli (données de sélection), pas sur le holdout"
            elif p_better is not None and dm_stat is not None and not math.isnan(dm_stat) and dm_stat > 0:
                reason = f"le modèle fait moins bien que sa référence (Diebold-Mariano, p bilatérale = {_p(p_value)})"
            out[run_id] = {"p_value": p_better, "p_two_sided": p_value, "dm_stat": dm_stat, "sample": sample, "reason": reason}
    return out


def select_models(conn: sqlite3.Connection, policy: Policy | None = None, today: dt.date | None = None, *,
                  admit: Callable[[str], tuple[str, str] | None] | None = None, trade_cost: float = 0.0) -> dict:
    """Les modèles à trader selon `policy`.

    Renvoie `selected` (classés par p de Diebold-Mariano croissant, puis signal le plus récent ; par score décroissant avec
    `rank="score"`), `excluded` (par motif : `code`, `label`, `n`), `excluded_cells` (chaque cellule exclue avec son `detail`) et
    `n_cells` (champions examinés). `admit(cible)` : None si l'enveloppe peut détenir la cible, sinon `(code, libellé)` du motif ;
    appliqué après le classement et avant le plafond. `trade_cost` : frais d'un aller-retour en unités du risque quotidien d'une
    position (`signal_score.trade_cost`), pour `rank="score"`."""
    policy = policy or Policy()
    today = today or utc_today()
    champions = conn.execute(
        "SELECT champion.target, champion.horizon, champion.run_id, champion.trial_id, trial.algo "
        "FROM champion LEFT JOIN trial ON trial.trial_id = champion.trial_id "
        "ORDER BY champion.target, champion.horizon").fetchall()
    total = len(champions)
    if policy.horizons:
        champions = [c for c in champions if c[1] in policy.horizons]
    if policy.groups:
        group_of = {sym: group for group, items in UX.all_target_groups().items() for sym, _ in items}
        champions = [c for c in champions if group_of.get(split_run_label(c[0])[0]) in policy.groups]
    champions = [c for c in champions if not is_value_label(c[0])]
    run_ids = sorted({c[2] for c in champions})
    metrics = {}
    for chunk in _chunks(run_ids):
        metrics.update(trackdb.batch_best_metrics(conn, chunk))
    latest_live = _latest_live(conn, [c[3] for c in champions])
    realised = live_record.records(conn, [c[3] for c in champions]) if policy.live_gate else {}
    legacy_alignment = trackdb.alignment_reasons(conn, run_ids)
    dm = _dm_results(conn, run_ids)
    fdr = (trackstats.fdr_across_targets(conn, alpha=policy.alpha_bh)["results"]
           if policy.tier in (*BH_TIERS, *AUC_TIERS) or policy.proof == "tested" else {})
    fred = _fred_symbols()
    freshest = (today - dt.timedelta(days=policy.fresh_days)).isoformat()

    selected: list[dict] = []
    excluded_cells: list[dict] = []
    reached: list[tuple[float, int, int]] = []          # (AUC, essai, horizon) des cellules arrivées au critère d'AUC : la loi a priori du score

    def reject(target: str, horizon: int, code: str, detail: str | None = None) -> None:
        excluded_cells.append({"target": target, "horizon": horizon, "code": code, "label": LABELS[code],
                               "detail": detail or LABELS[code]})

    for target, horizon, run_id, trial_id, algo in champions:
        if target in fred:
            reject(target, horizon, "fred")
        elif sim_engine.untradable_target(target):     # C35 : ^VIX, ^TNX... ne s'achètent pas ; leur règle sort au cycle suivant
            reject(target, horizon, "untradable")
        elif is_withdrawn_target(target):          # ADR 0035 : ses signaux ne sont plus suivis, le pilote retire sa règle au cycle suivant
            reject(target, horizon, "withdrawn", withdrawn_note(split_run_label(target)[0]) or None)
        elif is_alpha_label(target):
            reject(target, horizon, "alpha")
        elif horizon in D.DESCRIPTIVE_HORIZONS:
            reject(target, horizon, "descriptive")
        elif run_id in legacy_alignment:
            reject(target, horizon, "alignment", legacy_alignment[run_id])
        else:
            scores = metrics.get(run_id, {})
            suspect = suspicion.suspect_reason(scores.get("holdout")) or suspicion.suspect_reason(scores.get("test"))
            last_ts = latest_live.get(trial_id)
            auc = (scores.get("holdout") or {}).get("AUC_dir")
            if suspect:
                reject(target, horizon, "suspect", f"score suspect : {suspect}".replace(".", ","))
            elif last_ts is None:
                reject(target, horizon, "no_live")
            elif str(last_ts)[:10] < freshest:
                reject(target, horizon, "stale", f"dernier signal live le {str(last_ts)[:10]} (plus de {policy.fresh_days} jours)")
            elif trial_id in realised and live_record.failing(*realised[trial_id], horizon):
                judged, hits = realised[trial_id]
                reject(target, horizon, "live", f"{hits} bonne(s) direction(s) sur {judged} prédictions réelles jugées "
                                                 f"({hits / judged:.0%})".replace(".", ","))
            elif auc is not None and _reach(reached, auc, trial_id, horizon):
                pass                                                          # `_reach` note la cellule et rend False : on continue
            elif policy.tier in AUC_TIERS and auc is None:
                reject(target, horizon, "no_auc")
            elif policy.tier in AUC_TIERS and auc is not None and auc <= policy.auc_floor:
                reject(target, horizon, "auc", f"AUC de direction du holdout : {auc:.3f} (seuil {policy.auc_floor:.2f})".replace(".", ","))
            else:
                evidence = fdr.get(target, {})
                dm_row = dm.get(run_id)
                tested = (bool(evidence.get("significant")) and dm_row is not None and dm_row["p_value"] is not None
                          and dm_row["p_value"] < policy.alpha_dm)
                if (policy.tier in BH_TIERS or policy.proof == "tested") and not evidence.get("significant"):
                    reject(target, horizon, "bh", f"p corrigé de la cible : {_p(evidence.get('p_value'))}")
                elif (policy.tier in DM_TIERS or policy.proof in ("dm", "tested")) and (
                        dm_row is None or dm_row["p_value"] is None or dm_row["p_value"] >= policy.alpha_dm):
                    reject(target, horizon, "dm", "pas de test de Diebold-Mariano" if dm_row is None
                           else dm_row["reason"] or f"test de Diebold-Mariano non concluant (p = {_p(dm_row['p_value'])})")
                else:
                    selected.append({"target": target, "horizon": horizon, "trial_id": trial_id, "run_id": run_id,
                                     "algo": algo, "last_signal": {"ts": str(last_ts)[:10], "direction": None},
                                     "dm_p": dm_row["p_value"] if dm_row else None,
                                     "dm_sample": dm_row["sample"] if dm_row else None,
                                     "bh_p": evidence.get("p_value"), "bh_significant": evidence.get("significant"),
                                     "auc_dir": scores.get("holdout", {}).get("AUC_dir"),
                                     "evidence": (EVIDENCE_TESTED if tested else EVIDENCE_AUC) if policy.tier in AUC_TIERS else None,
                                     "live_hit_rate": None, "live_n": None, "score": None, "score_detail": None})

    selected.sort(key=lambda m: (m["target"], m["horizon"]))                    # tris stables : le dernier prime
    if policy.rank == "score":
        kept = []
        for model in _score(conn, selected, reached, trade_cost):
            detail = model["score_detail"]
            if detail is not None and detail["flat"]:
                reject(model["target"], model["horizon"], "flat", f"{detail['up_share'] * 100:.0f} % des séances du holdout à la hausse")
            else:
                kept.append(model)
        selected = sorted(kept, key=lambda m: -m["score"] if m["score"] is not None else math.inf)
    else:
        selected.sort(key=lambda m: m["last_signal"]["ts"], reverse=True)
        selected.sort(key=lambda m: 1.0 if m["dm_p"] is None else m["dm_p"])
        if policy.tier in AUC_TIERS:
            selected.sort(key=lambda m: m["evidence"] != EVIDENCE_TESTED)     # les modèles qui passent les tests d'abord, puis le classement ci-dessus
    if admit is not None:
        kept = []
        for model in selected:
            why = admit(model["target"])
            if why is None:
                kept.append(model)
            else:
                excluded_cells.append({"target": model["target"], "horizon": model["horizon"], "code": why[0], "label": why[1],
                                       "detail": why[1]})
        selected = kept
    if policy.one_per_target:
        best: dict[str, int] = {}
        kept = []
        for model in selected:
            if model["target"] in best:
                reject(model["target"], model["horizon"], "duplicate",
                       f"{model['target']} déjà tenu sur l'horizon {best[model['target']]} j, mieux classé (une position par actif)")
            else:
                best[model["target"]] = model["horizon"]
                kept.append(model)
        selected = kept
    if policy.max_models is not None:
        for over in selected[policy.max_models:]:
            reject(over["target"], over["horizon"], "cap", f"au-delà de {policy.max_models} modèles")
        selected = selected[:policy.max_models]
    _describe(conn, selected, latest_live)
    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    for cell in excluded_cells:
        counts[cell["code"]] = counts.get(cell["code"], 0) + 1
        labels.setdefault(cell["code"], cell["label"])
    return {"selected": selected, "n_cells": len(champions), "n_total": total, "excluded_cells": excluded_cells,
            "excluded": [{"code": code, "label": labels[code], "n": n} for code, n in counts.items()]}


def _reach(reached: list[tuple[float, int, int]], auc: float, trial_id: int, horizon: int) -> bool:
    """Note une cellule arrivée au critère d'AUC (la loi a priori du score se lit sur elles, retenues ou non) ; rend False."""
    reached.append((auc, trial_id, horizon))
    return False


def _score(conn: sqlite3.Connection, selected: list[dict], reached: list[tuple[float, int, int]], trade_cost: float) -> list[dict]:
    """Pose `score` (None sans holdout lisible) et `score_detail` (avec `flat`) sur chaque modèle retenu (`fund.signal_score`) et les
    rend. La loi a priori des compétences se lit, horizon par horizon, sur toutes les cellules du périmètre arrivées au critère d'AUC,
    retenues ou non (sur toutes à la fois pour un horizon qui en a moins de `PRIOR_MIN_CELLS`) : un même modèle garde ainsi le même score
    dans un fonds de tous horizons et dans celui de sa bande."""
    if not selected:
        return selected
    found = signal_score.profiles(conn, sorted({trial for _, trial, _ in reached} | {m["trial_id"] for m in selected}))
    cells = [(auc, found[trial], h) for auc, trial, h in reached if trial in found]
    pooled = signal_score.prior_variance(cells)
    by_horizon: dict[int, list] = {}
    for cell in cells:
        by_horizon.setdefault(cell[2], []).append(cell)
    tau2 = {h: signal_score.prior_variance(c) if len(c) >= PRIOR_MIN_CELLS else pooled for h, c in by_horizon.items()}
    for model in selected:
        profile, auc = found.get(model["trial_id"]), model["auc_dir"]
        if profile is not None and auc is not None:
            detail = signal_score.score(auc, model["horizon"], profile, tau2.get(model["horizon"], pooled), trade_cost)
            model["score"], model["score_detail"] = detail["score"], {**detail, "flat": signal_score.flat(profile)}
    return selected


def _p(value) -> str:
    return "n.d." if value is None else f"{value:.3f}".replace(".", ",")


def _describe(conn: sqlite3.Connection, selected: list[dict], latest_live: dict[int, str]) -> None:
    """Sens du dernier signal et taux de réussite live (pour affichage) des seuls modèles retenus."""
    for model in selected:
        row = conn.execute("SELECT y_pred FROM prediction WHERE trial_id = ? AND split = 'live' AND ts = ?",
                           (model["trial_id"], latest_live[model["trial_id"]])).fetchone()
        up = row is not None and round(row[0]) in sim_engine._UP_CLASSES
        model["last_signal"]["direction"] = "UP" if up else "DOWN"
    if not selected:
        return
    rates = trackhistory.live_hit_rate_by_target_and_horizon(
        conn, sorted({m["target"] for m in selected}), sorted({m["horizon"] for m in selected}))
    for model in selected:
        rate = rates.get((model["target"], model["horizon"]))
        if rate:
            model["live_hit_rate"], model["live_n"] = rate.get("hit_rate"), rate.get("n")
