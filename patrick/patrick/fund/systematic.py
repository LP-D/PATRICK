"""Fonds, chantier 3 : mode systématique « modèle ML avec seuils saisis ».

Une règle (`fund_rule`) lie une stratégie à un essai de modèle et à un
instrument. Les signaux du modèle (`prediction`) deviennent des ordres du
fonds par une machine à états à seuils d'entrée/sortie (hystérésis); les
ordres passent par `service.place_order`, donc par les mêmes règles
d'enveloppe, frais et valorisation que les ordres manuels. Spécification :
`docs/superpowers/specs/2026-10-06-fonds-mode-ml-seuils-design.md`.

Garanties :
- retard : un signal du jour *t* est exécuté à la première séance du titre
  négocié à partir de *t + 1 jour* (jamais le jour du signal), au cours de
  clôture de cette séance : tant qu'elle n'est pas cotée et close, l'ordre
  attend le cycle suivant (`_settled_session`, ADR 0051) ; une fermeture
  ne s'exécute jamais sur la séance de l'ouverture, ni, à l'horizon, avant
  la N-ième séance qui la suit;
- idempotence : chaque ordre généré porte la note `auto:<règle>:<date>:<action>`
  et un identifiant de position déterministe; `apply` ignore ce qui existe déjà;
- honnêteté statistique : créer une règle compte les seuils comme une
  configuration essayée (`simulate.engine.save_simulation`, F03).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import sqlite3

import numpy as np
import pandas as pd

from patrick.config import defaults as D
from patrick.config import universe_extension as UX
from patrick.config.schema import RunConfig
from patrick.config.target_label import split_run_label
from patrick.config.targets import is_withdrawn_target
from patrick.core.sequences import chunked
from patrick.data import session_calendar
from patrick.features import alpha_target
from patrick.fund import instruments, prices, service, signal_score, store
from patrick.simulate import engine as sim_engine
from patrick.tracking import db as trackdb
from patrick.tracking import live_rows, trial_history
from patrick.validation import suspicion
from patrick.validation.diebold_mariano import one_sided_better_p

EQUITY_KINDS = ("equity", "etf")
NOTE_PREFIX = "auto"
MIN_CFD_QUANTITY = 0.0001
MAX_HOLD_SESSIONS = 250
DEFAULT_SATURATION = 0.75       # dimensionnement proportionnel : P(hausse) (ou 1 - P) à partir de laquelle la taille configurée est atteinte
DEFAULT_FLOOR = 0.25            # ... et fraction minimale de cette taille (un signal juste au seuil n'ouvre pas une position négligeable)


# --------------------------------------------------------------------------- configuration

def _float(value, name: str) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise store.FundError(f"{name} invalide : nombre attendu ({value!r})") from exc
    if not math.isfinite(out):
        raise store.FundError(f"{name} invalide : nombre fini attendu")
    return out


def validate_config(config: dict) -> dict:
    """Configuration normalisée d'une règle, ou `FundError` motivée."""
    if not isinstance(config, dict):
        raise store.FundError("configuration invalide : objet attendu")
    trial_id = config.get("trial_id")
    if isinstance(trial_id, bool) or not isinstance(trial_id, int) or trial_id < 1:
        raise store.FundError("trial_id invalide : entier >= 1 attendu")
    segment = config.get("segment") or "holdout"
    if segment not in sim_engine.SEGMENTS:
        raise store.FundError(f"segment inconnu : {segment!r} ({', '.join(sim_engine.SEGMENTS)})")
    signal = _validate_signal(config)
    hold = _validate_hold(config)
    if signal["mode"] == "score":
        enter = _float(config.get("enter"), "enter")
        if not 0.5 < enter < 1.0:
            raise store.FundError("enter doit être strictement entre 0,5 et 1")
        exit_ = _float(config.get("exit", 0.5), "exit")
        if not 0.5 <= exit_ <= enter:
            raise store.FundError("exit doit être entre 0,5 et enter")
    else:
        enter = exit_ = 0.5                      # mode direction : aucun seuil, ces champs ne servent à rien
    allow_short = bool(config.get("allow_short", False))

    instrument = config.get("instrument")
    if not isinstance(instrument, dict) or instrument.get("kind") not in store.INSTRUMENT_KINDS:
        raise store.FundError(f"instrument : type inconnu (attendu : {', '.join(store.INSTRUMENT_KINDS)})")
    kind = instrument["kind"]
    spec = instrument.get("spec") or {}
    if not isinstance(spec, dict):
        raise store.FundError("instrument : spec invalide (objet attendu)")
    symbol = str(instrument.get("symbol") or "").strip().upper()
    if kind == "future":
        _check_future_spec(spec)
    elif not symbol:
        raise store.FundError("symbole manquant")
    if allow_short and kind in EQUITY_KINDS:
        raise store.FundError("vente à découvert impossible sur action/ETF (compte comptant) : "
                              "utiliser un CFD ou un future")

    sizing = config.get("sizing") or {}
    if kind in EQUITY_KINDS:
        amount = sizing.get("amount")
        if amount is None or _float(amount, "montant") <= 0:
            raise store.FundError("montant requis (action/ETF) : sizing.amount > 0")
        norm_sizing = {"amount": _float(amount, "montant")}
    else:
        quantity = sizing.get("quantity")
        if kind == "future":
            if quantity is None or _float(quantity, "quantité") < 1 or _float(quantity, "quantité") != int(quantity):
                raise store.FundError("quantité entière >= 1 requise (future) : sizing.quantity")
            norm_sizing = {"quantity": int(quantity)}
        else:
            if quantity is None or _float(quantity, "quantité") < MIN_CFD_QUANTITY:
                raise store.FundError(f"quantité >= {MIN_CFD_QUANTITY} requise (CFD) : sizing.quantity")
            q = _float(quantity, "quantité")
            norm_sizing = {"quantity": int(q) if q == int(q) else q}

    out = {"trial_id": trial_id, "segment": segment, "enter": enter, "exit": exit_, "allow_short": allow_short,
           "instrument": {"kind": kind, "symbol": symbol, "spec": spec}, "sizing": norm_sizing,
           "signal": signal, "hold": hold}
    scaling = _validate_scaling(config, signal, hold)
    if scaling is not None:
        out["scale_by_score"] = scaling
    if config.get("hedge") is not None:
        out["hedge"] = _validate_hedge(config["hedge"])
    for key in ("since", "retired_on"):
        if config.get(key) is not None:
            out[key] = _date(config[key], key)
    if config.get("follow_champion") is not None:
        if not isinstance(config["follow_champion"], bool):
            raise store.FundError("follow_champion invalide : booléen attendu")
        if config["follow_champion"]:
            out["follow_champion"] = True
    if config.get("managed") is not None:
        if not isinstance(config["managed"], dict):
            raise store.FundError("managed invalide : objet attendu")
        out["managed"] = config["managed"]
    if config.get("combo_log") is not None:
        if signal["mode"] != "combo":
            raise store.FundError("combo_log : réservé au mode combo")
        from patrick.fund import combo
        out["combo_log"] = combo.check_log(config["combo_log"])
    return out


def _validate_scaling(config: dict, signal: dict, hold: dict) -> dict | None:
    """`scale_by_score` : dimensionnement proportionnel à la conviction du signal. La taille de `sizing` devient un MAXIMUM, atteint quand P(hausse)
    (ou 1 - P pour une vente) vaut `saturation` ; plus bas, la taille vaut la fraction `(|P - 0,5|) / (saturation - 0,5)` de ce maximum, jamais moins que
    `floor`. Un score de 0,62 avec `saturation` 0,75 ouvre donc 48 % de la taille (0,12 / 0,25). Réservé aux règles à seuils tenues au signal : ce sont
    les seules dont chaque ouverture porte son score (le mode direction et la sortie à l'horizon n'en ont pas). Absent = taille fixe, comme avant."""
    raw = config.get("scale_by_score")
    if raw is None or raw is False:
        return None
    if signal["mode"] != "score" or hold["mode"] != "signal":
        raise store.FundError("dimensionnement proportionnel : réservé au mode score avec tenue au signal (les autres modes n'ont pas de score par ouverture)")
    raw = {} if raw is True else raw
    if not isinstance(raw, dict):
        raise store.FundError("scale_by_score invalide : objet {saturation, floor} ou true attendu")
    saturation = _float(raw.get("saturation", DEFAULT_SATURATION), "saturation")
    floor = _float(raw.get("floor", DEFAULT_FLOOR), "floor")
    if not 0.5 < saturation <= 1.0:
        raise store.FundError("saturation doit être strictement entre 0,5 et 1 (inclus)")
    if not 0.0 < floor <= 1.0:
        raise store.FundError("floor doit être entre 0 (exclu) et 1")
    return {"saturation": saturation, "floor": floor}


def conviction_weight(score: float, saturation: float = DEFAULT_SATURATION, floor: float = DEFAULT_FLOOR) -> float:
    """Fraction (floor..1) de la taille maximale pour un signal de P(hausse) `score` : proportionnelle à `|score - 0,5|`, atteignant 1 à `saturation`."""
    return float(min(1.0, max(floor, abs(score - 0.5) / (saturation - 0.5))))


def scaled_sizing(sizing: dict, kind: str, weight: float) -> dict:
    """`sizing` (montant d'une action/ETF, quantité d'un CFD ou d'un future) multiplié par `weight`. Future : entier >= 1 ; CFD : jamais sous le minimum,
    quatre décimales ; montant : au centime."""
    if kind in EQUITY_KINDS:
        return {"amount": round(sizing["amount"] * weight, 2)}
    quantity = sizing["quantity"] * weight
    if kind == "future":
        return {"quantity": max(1, round(quantity))}
    quantity = max(MIN_CFD_QUANTITY, round(quantity, 4))
    return {"quantity": int(quantity) if quantity == int(quantity) else quantity}


def _date(value, name: str) -> str:
    try:
        return store._iso(value)
    except store.FundError as exc:
        raise store.FundError(f"{name} invalide : date attendue ({value!r})") from exc


def _validate_signal(config: dict) -> dict:
    """`score` (défaut) : l'ancien score à seuils. `direction` : le sens vient de la classe prédite, la confiance
    (`y_proba` de cette classe) n'intervient que comme plancher `min_confidence`. `combo` (fonds de test combinés, `fund/combo.py`) : le sens
    du modèle croisé avec d'autres sources (agent RL, volatilité prévue, modèle de l'indice de volatilité, coût de l'aller-retour)."""
    signal = config.get("signal")
    if signal is None:
        return {"mode": "score"}
    if not isinstance(signal, dict) or signal.get("mode") not in ("score", "direction", "combo"):
        raise store.FundError("signal invalide : mode « score », « direction » ou « combo » attendu")
    if signal["mode"] == "score":
        return {"mode": "score"}
    if signal["mode"] == "combo":
        from patrick.fund import combo
        if (config.get("hold") or {}).get("mode") != "horizon":
            raise store.FundError("mode combo : sortie à l'horizon requise (hold.mode = horizon)")
        return combo.check_signal(signal)
    confidence = _float(signal.get("min_confidence", 0.0), "min_confidence")
    if not 0.0 <= confidence < 1.0:
        raise store.FundError("min_confidence doit être entre 0 (inclus) et 1 (exclu)")
    out = {"mode": "direction", "min_confidence": confidence}
    if signal.get("min_conviction") is not None:                       # zone sans ordre (QT8, ADR 0054) : absente = éteinte
        out["min_conviction"] = _float(signal["min_conviction"], "min_conviction")
        if out["min_conviction"] <= 0:
            raise store.FundError("min_conviction invalide : nombre strictement positif attendu")
        if (config.get("hold") or {}).get("mode") != "horizon":
            raise store.FundError("zone sans ordre : sortie à l'horizon requise (hold.mode = horizon)")
    return out


def _validate_hold(config: dict) -> dict:
    """`signal` (défaut) : la position dure tant que le signal tient. `horizon` : fermée `sessions` séances après son
    exécution, sauf renouvellement par un signal de même sens."""
    hold = config.get("hold")
    if hold is None:
        return {"mode": "signal"}
    if not isinstance(hold, dict) or hold.get("mode") not in ("signal", "horizon"):
        raise store.FundError("hold invalide : mode « signal » ou « horizon » attendu")
    if hold["mode"] == "signal":
        return {"mode": "signal"}
    sessions = hold.get("sessions")
    if isinstance(sessions, bool) or not isinstance(sessions, int) or not 1 <= sessions <= MAX_HOLD_SESSIONS:
        raise store.FundError(f"hold.sessions invalide : entier entre 1 et {MAX_HOLD_SESSIONS} attendu")
    return {"mode": "horizon", "sessions": sessions}


def _check_future_spec(spec: dict) -> None:
    if not spec.get("root"):
        raise store.FundError("future : racine requise dans spec (voir le catalogue)")
    year, month = spec.get("year"), spec.get("month")
    if (isinstance(year, bool) or not isinstance(year, int) or isinstance(month, bool)
            or not isinstance(month, int) or not 1 <= month <= 12):
        raise store.FundError("future : année et mois (1 à 12) du contrat requis dans spec")


def _validate_hedge(hedge) -> dict:
    """Jambe de couverture d'une règle d'alpha : CFD (indice, ETF...) ou future, jamais une action (pas de vente à
    découvert au comptant). Le symbole d'un CFD vaut par défaut le benchmark du modèle (complété à la création)."""
    if not isinstance(hedge, dict) or hedge.get("kind") not in ("cfd", "future"):
        raise store.FundError("couverture : type invalide (cfd ou future : la jambe benchmark se vend à découvert)")
    spec = hedge.get("spec") or {}
    if not isinstance(spec, dict):
        raise store.FundError("couverture : spec invalide (objet attendu)")
    if hedge["kind"] == "future":
        _check_future_spec(spec)
    elif spec.get("leverage") is not None and _float(spec["leverage"], "levier") < 1:
        raise store.FundError("levier invalide : minimum 1")
    return {"kind": hedge["kind"], "symbol": str(hedge.get("symbol") or "").strip().upper(), "spec": spec}


# --------------------------------------------------------------------------- signaux

def decide(scores: pd.Series, enter: float, exit_: float, allow_short: bool) -> list[dict]:
    """Machine à états à plat / long / short sur une série de scores haussiers
    indexée par date. Un score manquant ne change rien."""
    state: str | None = None
    out: list[dict] = []
    for ts, score in scores.sort_index().items():
        if score is None or math.isnan(score):
            continue
        if state == "long" and score < exit_:
            out.append({"ts": ts, "action": "close", "side": "long", "score": float(score)})
            state = None
        elif state == "short" and score > 1 - exit_:
            out.append({"ts": ts, "action": "close", "side": "short", "score": float(score)})
            state = None
        if state is None:
            if score >= enter:
                state = "long"
            elif allow_short and score <= 1 - enter:
                state = "short"
            if state:
                out.append({"ts": ts, "action": "open", "side": state, "score": float(score)})
    return out


NO_P_UP = ("ce modèle n'a pas de P(hausse) enregistrée (essai antérieur à la colonne `p_up`) : les seuils d'entrée et de sortie portent sur "
           "cette probabilité, la confiance de la classe prédite n'en tient pas lieu à 4 classes. Réentraîner le modèle.")


def decide_directional(signals: pd.Series, allow_short: bool, sessions: int | None,
                       retired_on: str | None = None, strong: dict | None = None, weights: dict | None = None,
                       hold_on_weak: bool = False) -> list[dict]:
    """Machine à états sur des signaux +1 (long) / -1 (short) / 0 (neutre) indexés par jour de signal.

    `sessions` : sortie à l'horizon. La position ouverte à l'exécution d'un signal (jour suivant) est fermée `sessions`
    séances plus tard ; un signal de même sens avant l'échéance la renouvelle (aucun ordre) ; un signal opposé la ferme
    et rouvre le même jour (sans vente à découvert, il ne fait que fermer) ; un signal neutre ne change rien. Sans
    signal, elle se ferme à l'échéance. `sessions=None` : la position dure tant que le signal tient (un signal neutre
    ou opposé la ferme). `retired_on` : les signaux postérieurs sont ignorés (les positions ouvertes s'éteignent à
    leur échéance).

    `strong` (mode combo, jour -> bool) : seul un signal « fort » ouvre une position ; un signal faible de même sens la renouvelle, un signal
    faible opposé la ferme sans rouvrir. `weights` (jour -> fraction ou None) : taille de l'ouverture, portée par l'événement (`weight`).

    `hold_on_weak` (zone sans ordre, avec `strong`) : un signal faible opposé ne ferme pas non plus, l'échéance décide.

    Chaque événement : `signal` (jour du signal, ou l'échéance pour une fermeture à l'horizon), `requested` (jour
    d'exécution demandé), `action`, `side`, `reason` (`signal` | `horizon`), `score` (None), et `weight` quand `weights` est donné."""
    retired = pd.Timestamp(retired_on) if retired_on else None
    out: list[dict] = []
    side: str | None = None
    expiry: pd.Timestamp | None = None

    def event(signal_day: pd.Timestamp, requested: pd.Timestamp, action: str, direction: str, reason: str,
              weight: float | None = None) -> dict:
        out = {"signal": signal_day.date().isoformat(), "requested": requested.date().isoformat(), "action": action,
               "side": direction, "reason": reason, "score": None}
        if weights is not None:
            out["weight"] = weight
        return out

    def due(requested: pd.Timestamp) -> pd.Timestamp | None:
        return None if sessions is None else requested + pd.offsets.BDay(sessions)

    for ts, value in signals.sort_index().items():
        if retired is not None and ts > retired:
            continue
        requested = ts + pd.Timedelta(days=1)
        if side is not None and expiry is not None and expiry < requested:
            out.append(event(expiry, expiry, "close", side, "horizon"))       # arrivé à l'échéance sans renouvellement
            side, expiry = None, None
        if value is None or math.isnan(value):
            continue
        want = "long" if value > 0 else "short" if value < 0 else None
        if side is not None:
            if want == side:
                expiry = due(requested) if sessions is not None else None   # renouvellement
                continue
            if want is None and sessions is not None:
                continue                                                   # neutre : l'échéance décide
            if hold_on_weak and sessions is not None and strong is not None and not strong.get(ts, True):
                continue                                                   # opposé mais trop faible pour payer un aller-retour
            out.append(event(ts, requested, "close", side, "signal"))
            side, expiry = None, None
        if side is None and want is not None and (want == "long" or allow_short) and (strong is None or strong.get(ts, True)):
            out.append(event(ts, requested, "open", want, "signal", (weights or {}).get(ts)))
            side, expiry = want, due(requested)
    if side is not None and expiry is not None:
        out.append(event(expiry, expiry, "close", side, "horizon"))
    return out


def load_signals(conn: sqlite3.Connection, config: dict) -> pd.Series:
    """Signaux +1/-1/0 d'une règle (`signal.mode`) sur son segment, à partir de `since`. Mode `direction` : le sens
    est celui de la classe prédite ; un signal dont la probabilité est sous `min_confidence` est neutre. Mode `score` :
    +1 si la P(hausse) atteint `enter`, -1 si elle tombe sous `1 - enter`, sinon 0."""
    if config["signal"]["mode"] == "score":
        score = load_scores(conn, config)
        sign = pd.Series(np.where(score >= config["enter"], 1.0, np.where(score <= 1 - config["enter"], -1.0, 0.0)),
                         index=score.index)
    else:
        df = sim_engine._load_predictions(conn, config["trial_id"], config["segment"])
        if df.empty:
            raise store.FundError(f"aucun signal du segment {config['segment']!r} pour l'essai {config['trial_id']}")
        if df["ts"].duplicated().any():
            raise store.FundError("signaux dupliqués (essai CPCV) : choisir un essai walk-forward")
        y_pred, y_proba = df["y_pred"].to_numpy(), df["y_proba"].to_numpy()
        values = np.where(np.isin(y_pred, signal_score.UP_CLASSES), 1.0, -1.0)
        values[y_proba < config["signal"]["min_confidence"]] = 0.0
        sign = pd.Series(values, index=pd.DatetimeIndex(df["ts"])).sort_index()
    return sign[sign.index >= pd.Timestamp(config["since"])] if config.get("since") else sign


def load_scores(conn: sqlite3.Connection, config: dict) -> pd.Series:
    """Scores haussiers (P(hausse) du modèle) du segment, un par jour de signal. Une ligne sans `p_up` refuse la règle : jamais de repli
    sur la confiance de la classe prédite, qui à 4 classes donnait des scores haussiers aux signaux baissiers."""
    df = sim_engine._load_predictions(conn, config["trial_id"], config["segment"])
    if df.empty:
        raise store.FundError(f"aucun signal du segment {config['segment']!r} pour l'essai {config['trial_id']}")
    if df["ts"].duplicated().any():
        raise store.FundError("signaux dupliqués (essai CPCV) : choisir un essai walk-forward")
    if df["p_up"].isna().any():
        raise store.FundError(NO_P_UP)
    return pd.Series(df["p_up"].to_numpy(dtype=float), index=pd.DatetimeIndex(df["ts"])).sort_index()


# --------------------------------------------------------------------------- règles

def _row(raw: tuple) -> dict:
    return {"rule_id": raw[0], "strategy_id": raw[1], "name": raw[2], "config": json.loads(raw[3]),
            "created_at": raw[4]}


def get_rule(conn: sqlite3.Connection, rule_id: str) -> dict | None:
    raw = conn.execute("SELECT rule_id, strategy_id, name, config_json, created_at FROM fund_rule "
                       "WHERE rule_id = ?", (rule_id,)).fetchone()
    return _row(raw) if raw else None


def list_rules(conn: sqlite3.Connection, strategy_id: str) -> list[dict]:
    rows = conn.execute("SELECT rule_id, strategy_id, name, config_json, created_at FROM fund_rule "
                        "WHERE strategy_id = ? ORDER BY created_at, rule_id", (strategy_id,)).fetchall()
    return [_row(r) for r in rows]


def _model_of(conn: sqlite3.Connection, trial_id) -> dict | None:
    """Le modèle d'un essai : étiquette de cible, nature (`raw` | `alpha`), actif et benchmark."""
    row = conn.execute("SELECT run.target, run.config_json FROM trial JOIN run ON run.run_id = trial.run_id "
                       "WHERE trial.trial_id = ?", (trial_id,)).fetchone() if isinstance(trial_id, int) else None
    if row is None:
        return None
    asset, kind, benchmark = split_run_label(row[0])
    return {"label": row[0], "kind": kind, "asset": asset, "benchmark": benchmark, "config_json": row[1]}


def create_rule(conn: sqlite3.Connection, strategy_id: str, name: str, config: dict) -> str:
    if store.get_strategy(conn, strategy_id) is None:
        raise store.FundError("stratégie introuvable")
    name = (name or "").strip()
    if not name:
        raise store.FundError("nom de règle manquant")
    config = json.loads(json.dumps(config)) if isinstance(config, dict) else config
    model = _model_of(conn, config.get("trial_id")) if isinstance(config, dict) else None
    if model is not None and model["kind"] == "alpha" and isinstance(config.get("instrument"), dict):
        inst = config["instrument"]
        if inst.get("kind") in ("equity", "etf", "cfd") and not str(inst.get("symbol") or "").strip():
            inst["symbol"] = model["asset"]                  # l'instrument négocié est la cible du modèle
    cfg = validate_config(config)
    if model is None:
        raise store.FundError(f"essai {cfg['trial_id']} introuvable")
    reason = _suspect_reason(conn, cfg["trial_id"])
    if reason:
        raise store.FundError(f"modèle suspect ({reason}) : un score pareil est une fuite de données, il ne se trade pas")
    if model["kind"] == "alpha":
        _check_alpha_rule(cfg, model)
    elif "hedge" in cfg:
        raise store.FundError("couverture : seulement pour un modèle d'alpha (un modèle de direction n'en a pas besoin)")
    if sim_engine.available_segments(conn, cfg["trial_id"]).get(cfg["segment"], 0) < 1:
        raise store.FundError(f"aucun signal du segment {cfg['segment']!r} pour l'essai {cfg['trial_id']}")
    if cfg["signal"]["mode"] == "score" and p_up_segments(conn, cfg["trial_id"]).get(cfg["segment"], 0) < 1:
        raise store.FundError(f"segment {cfg['segment']!r} : {NO_P_UP}")      # le mode direction n'a pas besoin de p_up
    rule_id = store.new_id("rule")
    with conn:
        conn.execute("INSERT INTO fund_rule (rule_id, strategy_id, name, config_json) VALUES (?, ?, ?, ?)",
                     (rule_id, strategy_id, name[:120], json.dumps(cfg)))
        store.touch_strategy(conn, strategy_id)
    if cfg["signal"]["mode"] == "score":
        # Les seuils saisis sont une configuration de plus essayée sur cette cible (F03). Le mode direction n'a aucun
        # seuil à chercher : rien à compter.
        sim_engine.save_simulation(
            conn, cfg["trial_id"],
            sim_engine.SimParams(position_mode="threshold", threshold=cfg["enter"], short_allowed=cfg["allow_short"]),
            {"ok": True, "kind": "fund_rule", "rule_id": rule_id, "enter": cfg["enter"], "exit": cfg["exit"]})
    return rule_id


def _suspect_reason(conn: sqlite3.Connection, trial_id: int) -> str | None:
    """Motif si le modèle de cet essai affiche un score au-delà du plausible (`validation/suspicion.py`)."""
    run = conn.execute("SELECT run_id FROM trial WHERE trial_id = ?", (trial_id,)).fetchone()
    if run is None:
        return None
    scores = trackdb.batch_best_metrics(conn, [run[0]]).get(run[0], {})
    return (suspicion.suspect_reason(scores.get("holdout")) or suspicion.suspect_reason(scores.get("test"))
            or trackdb.alignment_reasons(conn, [run[0]]).get(run[0]))


def _check_alpha_rule(cfg: dict, model: dict) -> None:
    """Un modèle d'alpha prédit la surperformance de l'actif sur son benchmark : on ne le trade que par une paire
    (actif d'un côté, benchmark de l'autre pour β × le montant), et sur l'actif du modèle lui-même."""
    inst = cfg["instrument"]
    if inst["kind"] != "future" and inst["symbol"] != model["asset"].upper():
        raise store.FundError(f"modèle d'alpha : l'instrument négocié doit être la cible du modèle ({model['asset']})")
    hedge = cfg.get("hedge")
    if hedge is None:
        raise store.FundError("modèle d'alpha : une couverture est requise (jambe benchmark, CFD ou future)")
    if hedge["kind"] == "cfd" and not hedge["symbol"]:
        hedge["symbol"] = model["benchmark"].upper()          # par défaut : le benchmark du modèle


def update_rule_config(conn: sqlite3.Connection, rule_id: str, config: dict) -> None:
    """Remplace la configuration d'une règle (validée comme à la création). Les ordres déjà passés ne bougent pas."""
    rule = get_rule(conn, rule_id)
    if rule is None:
        raise store.FundError("règle introuvable")
    cfg = validate_config(config)
    with conn:
        conn.execute("UPDATE fund_rule SET config_json = ? WHERE rule_id = ?", (json.dumps(cfg), rule_id))
        store.touch_strategy(conn, rule["strategy_id"])


def retire_rule(conn: sqlite3.Connection, rule_id: str, on: str) -> None:
    """Plus aucune ouverture ni renouvellement après la date `on` ; les positions ouvertes se ferment à leur échéance."""
    rule = get_rule(conn, rule_id)
    if rule is None:
        raise store.FundError("règle introuvable")
    update_rule_config(conn, rule_id, {**rule["config"], "retired_on": on})


def delete_rule(conn: sqlite3.Connection, rule_id: str) -> bool:
    """Supprime la règle (jamais les ordres déjà passés, qui restent des ordres du fonds). False si inconnue."""
    with conn:
        owner = conn.execute("SELECT strategy_id FROM fund_rule WHERE rule_id = ?", (rule_id,)).fetchone()
        cur = conn.execute("DELETE FROM fund_rule WHERE rule_id = ?", (rule_id,))
        if owner:
            store.touch_strategy(conn, owner[0])
    return cur.rowcount > 0


def purge_rule(conn: sqlite3.Connection, rule_id: str) -> int:
    """Supprime la règle ET tout ce qu'elle a fait dans le fonds : ses ordres automatiques et les ordres passés à la main sur ses
    positions (une fermeture manuelle d'une position de la règle n'a plus de sens sans son ouverture). C'est le P&L du modèle
    qu'elle rejouait qui disparaît, lui seul : les autres règles et les ordres manuels de la stratégie ne bougent pas. Sert au
    remplacement d'un modèle par un meilleur. Renvoie le nombre d'ordres supprimés (0 si la règle est inconnue)."""
    rule = get_rule(conn, rule_id)
    if rule is None:
        return 0
    prefix = f"{NOTE_PREFIX}:{rule_id}:"
    with conn:
        positions = [row[0] for row in conn.execute(
            "SELECT DISTINCT position_id FROM fund_order WHERE strategy_id = ? AND substr(note, 1, ?) = ?",
            (rule["strategy_id"], len(prefix), prefix))]
        removed = 0
        for chunk in chunked(positions):
            removed += conn.execute(
                f"DELETE FROM fund_order WHERE strategy_id = ? AND position_id IN ({','.join('?' for _ in chunk)})",
                (rule["strategy_id"], *chunk)).rowcount
        conn.execute("DELETE FROM fund_rule WHERE rule_id = ?", (rule_id,))
        store.touch_strategy(conn, rule["strategy_id"])
    return removed


def replace_model(conn: sqlite3.Connection, rule: dict, new_trial_id: int, today: dt.date | None = None) -> tuple[int, float | None]:
    """Supprime la règle d'un modèle remplacé (`purge_rule`) et note le remplacement au journal du fonds (`fund/insight.py`) avec le
    P&L qui sort du fonds, mesuré juste avant. Renvoie `(ordres supprimés, P&L retiré ou None)`."""
    from patrick.fund import (
        insight,  # import tardif : `insight` lit les règles par ce module
    )

    pnl = insight.rule_pnl(conn, rule["strategy_id"], rule["rule_id"], today)
    removed = purge_rule(conn, rule["rule_id"])
    insight.log_replacement(conn, rule, new_trial_id, removed, pnl)
    return removed, pnl


def rule_summaries(conn: sqlite3.Connection, strategy_id: str) -> list[dict]:
    """Règles d'une stratégie avec le modèle visé et le nombre d'ordres déjà générés."""
    notes = [o["note"] for o in store.list_orders(conn, strategy_id) if o.get("note")]
    out = []
    for rule in list_rules(conn, strategy_id):
        prefix = f"{NOTE_PREFIX}:{rule['rule_id']}:"
        model = conn.execute(
            "SELECT run.target, run.horizon, trial.algo FROM trial JOIN run ON run.run_id = trial.run_id "
            "WHERE trial.trial_id = ?", (rule["config"]["trial_id"],)).fetchone()
        described = dict(zip(("target", "horizon", "algo"), model, strict=False)) if model else None
        if described:
            _, described["kind"], described["benchmark"] = split_run_label(described["target"])
        out.append({**rule, "n_orders": sum(1 for n in notes if n.startswith(prefix)), "model": described})
    return out


def p_up_segments(conn: sqlite3.Connection, trial_id: int) -> dict[str, int]:
    """Segments d'un essai dont TOUTES les lignes portent une P(hausse) : les seuls qu'une règle peut rejouer. Même requête que
    `_signal_segments`, sur l'index de la clé primaire pour la même raison."""
    complete = {split: n for split, (n, with_p) in _signal_segments(conn, [trial_id]).get(trial_id, {}).items() if n and n == with_p}
    return {seg: complete[seg] for seg in ("test", "holdout", "live") if seg in complete}


def instrument_hint(symbol: str, groups: dict[str, str]) -> dict:
    """Instrument conseillé pour trader la cible d'un modèle : action ou ETF au comptant quand c'est un titre coté, sinon CFD
    (indice, devise, matière première, future continu, crypto, volatilité, taux). `groups` : symbole -> groupe de l'univers."""
    sym = symbol.upper()
    if instruments.classify_cfd_underlying(sym) == "equity" and not sym.endswith(".NYB"):
        return {"kind": "etf" if "ETF" in groups.get(symbol, "") else "equity", "symbol": sym}
    return {"kind": "cfd", "symbol": sym}


def _signal_segments(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, dict[str, tuple[int, int]]]:
    """`{essai: {segment: (lignes, lignes avec p_up)}}`. Une requête par essai, sur l'index de la clé primaire : la requête groupée
    sur une liste d'essais faisait choisir au planificateur de SQLite un parcours de la table `prediction` (18 millions de lignes,
    plusieurs minutes : la page d'une stratégie ne s'ouvrait plus)."""
    out: dict[int, dict[str, tuple[int, int]]] = {}
    for trial_id in trial_ids:
        for split, n, with_p in conn.execute(
                "SELECT split, COUNT(*), SUM(p_up IS NOT NULL) FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                "WHERE trial_id = ? AND y_proba IS NOT NULL AND split IN ('test', 'holdout', 'live') GROUP BY split", (trial_id,)):
            out.setdefault(trial_id, {})[split] = (int(n), int(with_p or 0))
    return out


def _finished_segments(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, dict[str, tuple[int, int]]]:
    """Ce que rend `_signal_segments`, pour une longue liste : l'historique vient du relevé partagé (`tracking/trial_history.py`), les signaux
    réels de leur seul index. Relire toutes les prédictions de 5 600 modèles prenait 182 s à chaque actualisation du sélecteur (22/12/2026)."""
    out = {t: dict(past.signals) for t, past in trial_history.read(conn, trial_ids).items() if past.signals}
    for trial_id, with_p in live_rows.fetch(conn, "p_up IS NOT NULL", trial_ids, "y_proba IS NOT NULL"):
        n, n_p = out.setdefault(trial_id, {}).get("live", (0, 0))
        out[trial_id]["live"] = (n + 1, n_p + with_p)
    return out


def available_models(conn: sqlite3.Connection, limit: int = 5000) -> list[dict]:
    """TOUS les modèles qu'une règle peut rejouer : un par cellule (cible x horizon), le champion en titre ou, à défaut, le
    meilleur essai du dernier run terminé ; jamais un horizon descriptif ; au moins un signal. Les champions d'abord.

    `segments` : segments qui ont des signaux ; `pup_segments` : ceux dont TOUTES les lignes portent une P(hausse) (seuls
    utilisables avec des seuils ; le mode « direction » n'en a pas besoin) ; `dm_p` : p unilatérale de Diebold-Mariano du run sur le holdout (None si
    absente) ; `instrument_hint` : action/ETF au comptant ou CFD sur la cible. Un modèle d'alpha (`kind == "alpha"`) se trade
    en paire couverte contre son benchmark."""
    descriptive = sorted(D.DESCRIPTIVE_HORIZONS)
    rows = conn.execute(
        "SELECT trial.trial_id, trial.run_id, trial.algo, run.target, run.horizon, run.started_at, "
        "       (champion.trial_id IS NOT NULL) "
        "FROM trial JOIN run ON run.run_id = trial.run_id "
        "LEFT JOIN champion ON champion.trial_id = trial.trial_id "
        f"WHERE trial.is_best = 1 AND run.status = 'done' AND run.horizon NOT IN ({','.join('?' for _ in descriptive)}) "
        "ORDER BY 7 DESC, run.started_at DESC, trial.trial_id DESC", descriptive).fetchall()
    seen: set[tuple[str, int]] = set()
    cells = []
    for row in rows:                                     # un modèle par cellule : le premier (champion, sinon le plus récent)
        if not is_withdrawn_target(row[3]) and (row[3], row[4]) not in seen:               # séries macro : pas négociables, jamais proposées
            seen.add((row[3], row[4]))
            cells.append(row)
    cells = cells[:limit]
    segments = _finished_segments(conn, [c[0] for c in cells])
    run_ids = [c[1] for c in cells]
    headline: dict = {}
    dm_p: dict[str, float] = {}
    for chunk in chunked(run_ids):
        headline.update(trackdb.batch_best_metrics(conn, chunk))
        marks = ",".join("?" for _ in chunk)
        # p UNILATÉRALE « le modèle fait mieux », holdout seulement : comme la sélection des fonds et la famille BH (ADR 0003).
        for run_id, dm_stat, p_value, sample in conn.execute(
                f"SELECT run_id, dm_stat, p_value, sample FROM dm_result WHERE kind = 'class_specific' AND run_id IN ({marks})", chunk):
            dm_p[run_id] = one_sided_better_p(p_value, dm_stat) if sample == "holdout" else None
    groups = {sym: group for group, items in UX.all_target_groups().items() for sym, _ in items}
    legacy_alignment = trackdb.alignment_reasons(conn, run_ids)
    out = []
    for trial_id, run_id, algo, target, horizon, started_at, is_champion in cells:
        by_split = segments.get(trial_id)
        if not by_split:
            continue
        asset, kind, benchmark = split_run_label(target)
        scores = headline.get(run_id, {})
        hold, test = scores.get("holdout", {}), scores.get("test", {})
        order = ("test", "holdout", "live")
        out.append({"trial_id": trial_id, "run_id": run_id, "algo": algo, "target": target, "horizon": horizon,
                    "started_at": started_at, "champion": bool(is_champion),
                    "segments": {seg: by_split[seg][0] for seg in order if seg in by_split},
                    "pup_segments": {seg: by_split[seg][0] for seg in order if seg in by_split and by_split[seg][0] == by_split[seg][1]},
                    "kind": kind, "asset": asset, "benchmark": benchmark, "dm_p": dm_p.get(run_id),
                    "instrument_hint": instrument_hint(asset, groups),
                    "auc": hold.get("AUC_ovr_4cls", test.get("AUC_ovr_4cls")),
                    "f1_dir": hold.get("F1_dir", test.get("F1_dir")),
                    # un score impossible = fuite de données : un modèle suspect ne se trade jamais
                    "suspect": (suspicion.suspect_reason(hold) or suspicion.suspect_reason(test)
                                or legacy_alignment.get(run_id))})
    return out


def roll_to_champions(conn: sqlite3.Connection, today: dt.date | None = None) -> list[dict]:
    """Remplace par le champion en titre le modèle de chaque règle `follow_champion` (segment live) quand un meilleur modèle a
    été entraîné. Même principe que le pilote : une règle neuve, aux mêmes réglages, démarre aujourd'hui avec le champion, et
    l'ancienne est supprimée avec ses ordres (`purge_rule`) : le P&L de l'ancien modèle sort du fonds, celui des autres règles
    reste. Si la règle neuve est refusée (modèle suspect, pas de P(hausse) pour des seuils...), l'ancienne reste en place avec
    son historique. Renvoie un compte rendu par règle (`retired` : la règle remplacée, `purged_orders` : ses ordres supprimés)."""
    today = service._today(today)
    out: list[dict] = []
    for strategy in store.list_strategies(conn):
        for rule in list_rules(conn, strategy["strategy_id"]):
            cfg = rule["config"]
            if not cfg.get("follow_champion") or "retired_on" in cfg or cfg["segment"] != "live":
                continue
            cell = conn.execute("SELECT run.target, run.horizon FROM trial JOIN run ON run.run_id = trial.run_id "
                                "WHERE trial.trial_id = ?", (cfg["trial_id"],)).fetchone()
            champion = conn.execute("SELECT trial_id FROM champion WHERE target = ? AND horizon = ?", cell).fetchone() if cell else None
            if champion is None or champion[0] == cfg["trial_id"]:
                continue
            fresh = {k: v for k, v in cfg.items() if k != "retired_on"}
            fresh.update(trial_id=champion[0], since=today.isoformat())
            try:
                created = create_rule(conn, strategy["strategy_id"], rule["name"], fresh)
            except store.FundError as exc:
                out.append({"strategy_id": strategy["strategy_id"], "rule_id": rule["rule_id"], "error": str(exc)})
                continue
            purged, _pnl = replace_model(conn, rule, champion[0], today)
            out.append({"strategy_id": strategy["strategy_id"], "retired": rule["rule_id"], "created": created,
                        "trial_id": champion[0], "replaced_trial_id": cfg["trial_id"], "purged_orders": purged})
    return out


# --------------------------------------------------------------------------- plan et exécution

def _position_id(rule_id: str, signal_day: str, side: str) -> str:
    digest = hashlib.sha1(f"{rule_id}:{signal_day}:{side}".encode()).hexdigest()
    return f"pos_{digest[:10]}"


def plan(conn: sqlite3.Connection, rule: dict) -> list[dict]:
    """Tous les ordres que la règle implique sur l'historique de signaux, dans l'ordre chronologique.
    Règle d'alpha : chaque élément est une PAIRE (jambe actif dans `request`, jambe benchmark décrite par
    `hedge_position_id`, `hedge_note` et, à la fermeture, `hedge_request`)."""
    cfg, rule_id = rule["config"], rule["rule_id"]
    inst, sizing, hedged = cfg["instrument"], cfg["sizing"], "hedge" in cfg
    open_pid = open_hedge_pid = None
    out: list[dict] = []
    for sig in _events(conn, cfg):
        signal_day, requested = sig["signal"], sig["requested"]
        note = f"{NOTE_PREFIX}:{rule_id}:{signal_day}:{sig['action']}"
        extra: dict = {}
        if sig["action"] == "open":
            open_pid = _position_id(rule_id, signal_day, sig["side"])
            request = {"strategy_id": rule["strategy_id"], "action": "open", "instrument_kind": inst["kind"],
                       "side": sig["side"], "date": requested, "position_id": open_pid, "note": note}
            if inst["kind"] != "future":
                request["symbol"] = inst["symbol"]
            if inst["spec"]:
                request["spec"] = dict(inst["spec"])
            scaling = cfg.get("scale_by_score")
            if scaling and sig["score"] is not None:
                request.update(scaled_sizing(sizing, inst["kind"], conviction_weight(sig["score"], scaling["saturation"], scaling["floor"])))
            elif sig.get("weight") is not None:                     # mode combo : taille selon conviction, volatilité prévue et régime
                request.update(scaled_sizing(sizing, inst["kind"], sig["weight"]))
            else:
                request.update(sizing)
            if hedged:
                open_hedge_pid = _position_id(rule_id, signal_day, sig["side"] + "_hedge")
                extra = {"hedge_position_id": open_hedge_pid, "hedge_note": note + "_hedge"}
        else:
            request = {"strategy_id": rule["strategy_id"], "action": "close", "position_id": open_pid,
                       "date": requested, "note": note}
            if hedged:
                extra = {"hedge_position_id": open_hedge_pid, "hedge_note": note + "_hedge",
                         "hedge_request": {"strategy_id": rule["strategy_id"], "action": "close",
                                           "position_id": open_hedge_pid, "date": requested,
                                           "note": note + "_hedge"}}
        out.append({"signal": signal_day, "action": sig["action"], "side": sig["side"], "score": sig["score"],
                    "requested": requested, "note": note, "request": request, "reason": sig["reason"], **extra})
    return out


def _events(conn: sqlite3.Connection, cfg: dict) -> list[dict]:
    """Événements d'une règle : `signal` / `requested` (ISO), `action`, `side`, `score`. Les règles à seuils et à tenue
    « signal » gardent l'hystérésis d'origine ; toutes les autres passent par la machine directionnelle."""
    if cfg["signal"]["mode"] == "combo":
        from patrick.fund import combo
        return combo.events(conn, cfg)
    if cfg["signal"]["mode"] == "score" and cfg["hold"]["mode"] == "signal":
        scores = load_scores(conn, cfg)
        if cfg.get("since"):
            scores = scores[scores.index >= pd.Timestamp(cfg["since"])]
        retired = cfg.get("retired_on")
        if retired:
            scores = scores[scores.index <= pd.Timestamp(retired)]
        events = [{"signal": sig["ts"].date().isoformat(),
                   "requested": (sig["ts"] + pd.Timedelta(days=1)).date().isoformat(), "action": sig["action"],
                   "side": sig["side"], "score": sig["score"], "reason": "signal"}
                  for sig in decide(scores, cfg["enter"], cfg["exit"], cfg["allow_short"])]
        if retired and events and events[-1]["action"] == "open":      # règle retirée : la position ouverte se ferme le lendemain
            events.append({"signal": retired, "requested": (pd.Timestamp(retired) + pd.Timedelta(days=1)).date().isoformat(),
                           "action": "close", "side": events[-1]["side"], "score": None, "reason": "retired"})
        return events
    sessions = cfg["hold"]["sessions"] if cfg["hold"]["mode"] == "horizon" else None
    strong = _strong_signals(conn, cfg) if cfg["signal"].get("min_conviction") else None
    return decide_directional(load_signals(conn, cfg), cfg["allow_short"], sessions, cfg.get("retired_on"), strong=strong,
                              hold_on_weak=strong is not None)


def _strong_signals(conn: sqlite3.Connection, cfg: dict) -> dict:
    """Zone sans ordre (QT8) : jour de signal -> la conviction `|2 P(hausse) - 1|` atteint-elle le seuil figé dans la règle ? Sans P(hausse)
    enregistrée, la confiance de la classe prédite en tient lieu (`combo._p_up`)."""
    from patrick.fund import combo
    p_up = combo._p_up(sim_engine._load_predictions(conn, cfg["trial_id"], cfg["segment"]))
    return {ts: abs(2.0 * p - 1.0) >= cfg["signal"]["min_conviction"] for ts, p in p_up.items()}


# --------------------------------------------------------------------------- paire couverte (modèle d'alpha)

def _beta_at(conn: sqlite3.Connection, rule: dict, signal_day: str) -> float:
    """β actif / benchmark connu à la date du signal, estimé sur les cotations du fonds (mêmes règles que la cible
    alpha : fenêtre glissante, jamais le futur, décalé du retard de séance du benchmark)."""
    model = _model_of(conn, rule["config"]["trial_id"])
    config = RunConfig.model_validate_json(model["config_json"])
    asset = prices.ensure_bars(conn, model["asset"]).df
    bench = prices.ensure_bars(conn, model["benchmark"]).df
    if asset is None or bench is None or asset.empty or bench.empty:
        raise store.FundError(f"β inconnu : cotations indisponibles pour {model['asset']} ou {model['benchmark']}")
    lag = alpha_target.bench_lag(config.objective)
    beta = alpha_target.point_in_time_beta(asset["close"], bench["close"]).shift(lag)
    known = beta.loc[:pd.Timestamp(signal_day)].dropna()
    if known.empty:
        raise store.FundError(f"β inconnu à la date du signal ({signal_day}) : moins de "
                              f"{alpha_target.DEFAULT_MIN_OBS} rendements communs avec le benchmark")
    return float(known.iloc[-1])


def _hedge_request(rule: dict, item: dict, side: str, quantity: float) -> dict:
    hedge = rule["config"]["hedge"]
    req = {"strategy_id": rule["strategy_id"], "action": "open", "instrument_kind": hedge["kind"], "side": side,
           "date": item["requested"], "position_id": item["hedge_position_id"], "note": item["hedge_note"],
           "quantity": quantity}
    if hedge["kind"] == "cfd":
        req["symbol"] = hedge["symbol"]
    if hedge["spec"]:
        req["spec"] = dict(hedge["spec"])
    return req


def _open_pair(conn: sqlite3.Connection, rule: dict, item: dict, today: dt.date) -> list[int]:
    """Cote la jambe actif, calcule la jambe de couverture (β × montant de l'actif), cote la couverture, puis place
    les deux. Rien n'est placé si l'une des deux est refusée ; si la seconde échoue après la première (course),
    la première est retirée : jamais de jambe actif non couverte."""
    asset_req = item["request"]
    quote = service.quote(conn, asset_req, today)
    if not quote["ok"]:
        raise service.FundRuleError(quote["blocking"])
    beta = _beta_at(conn, rule, item["signal"])
    long_asset = item["side"] == "long"
    hedge_side = ("short" if long_asset else "long") if beta > 0 else ("long" if long_asset else "short")
    hedge_notional = abs(beta) * quote["preview"]["notional_base"]

    unit = service.quote(conn, _hedge_request(rule, item, hedge_side, 1), today)
    if unit["preview"] is None or unit["preview"]["notional_base"] in (None, 0):
        raise service.FundRuleError(unit["blocking"] or ["couverture : cotation indisponible"])
    if unit["blocking"]:
        raise service.FundRuleError(unit["blocking"])
    quantity = hedge_notional / unit["preview"]["notional_base"]
    quantity = float(max(1, round(quantity))) if rule["config"]["hedge"]["kind"] == "future" else round(quantity, 4)
    if quantity <= 0:
        raise store.FundError("couverture : quantité nulle (montant de l'actif trop petit pour ce β)")
    hedge_req = _hedge_request(rule, item, hedge_side, quantity)
    checked = service.quote(conn, hedge_req, today)
    if not checked["ok"]:
        raise service.FundRuleError(checked["blocking"])

    first = service.place_order(conn, asset_req, today)
    try:
        second = service.place_order(conn, hedge_req, today)
    except Exception:
        store.delete_position(conn, asset_req["position_id"])
        raise
    return [first["order_id"], second["order_id"]]


def _close_pair(conn: sqlite3.Connection, item: dict, today: dt.date) -> list[int]:
    first = service.place_order(conn, item["request"], today)
    second = service.place_order(conn, item["hedge_request"], today)
    return [first["order_id"], second["order_id"]]


def open_positions(conn: sqlite3.Connection, rule: dict) -> list[dict]:
    """Positions que la règle a ouvertes (ordre d'ouverture automatique) et que rien n'a refermées, pas même un ordre manuel :
    `{position_id, opened (AAAA-MM-JJ), side}`, les plus anciennes d'abord."""
    prefix = f"{NOTE_PREFIX}:{rule['rule_id']}:"
    opens = conn.execute("SELECT position_id, ts, side FROM fund_order WHERE strategy_id = ? AND action = 'open' AND substr(note, 1, ?) = ? "
                         "ORDER BY ts, order_id", (rule["strategy_id"], len(prefix), prefix)).fetchall()
    if not opens:
        return []
    closed: set[str] = set()
    ids = [row[0] for row in opens]
    for chunk in chunked(ids):
        closed.update(row[0] for row in conn.execute(
            f"SELECT DISTINCT position_id FROM fund_order WHERE strategy_id = ? AND action = 'close' "
            f"AND position_id IN ({','.join('?' for _ in chunk)})", (rule["strategy_id"], *chunk)))
    return [{"position_id": pid, "opened": str(ts)[:10], "side": side} for pid, ts, side in opens if pid not in closed]


def orphan_closes(conn: sqlite3.Connection, rule: dict) -> list[dict]:
    """Plan de repli d'une règle RETIRÉE dont le plan ne se calcule plus : le run de son modèle a été élagué après un duel perdu, ses
    prédictions avec, et `plan` lève « aucun signal ». Sans ce repli, ses positions ouvertes ne se refermaient jamais (247 positions le
    2026-11-27, ouvertes depuis fin octobre, jusqu'à 1,8 fois le capital d'un fonds).

    Chaque position encore ouverte se ferme à l'échéance qu'aurait donnée le dernier signal avant le retrait : jour du retrait + 1 jour
    + `sessions` séances (règle à l'horizon), ou le lendemain du retrait (tenue au signal), jamais avant l'échéance de son ouverture.
    Pourquoi pas l'échéance de l'ouverture seule : tant que le plan se calculait, toute fermeture échue était passée ; une position encore
    ouverte au retrait était donc renouvelée (ou à échoir) à ce moment-là. Mêmes éléments que `plan` (`reason` = `orphan`) ; une règle
    d'alpha ferme ses deux jambes séparément."""
    cfg = rule["config"]
    retired = cfg.get("retired_on")
    if not retired:
        return []
    sessions = int(cfg["hold"]["sessions"]) if cfg["hold"]["mode"] == "horizon" and cfg["hold"].get("sessions") else 0
    after_retired = pd.Timestamp(retired) + pd.Timedelta(days=1) + pd.offsets.BDay(sessions)
    out: list[dict] = []
    for pos in open_positions(conn, rule):
        due = max(pd.Timestamp(pos["opened"]) + pd.offsets.BDay(max(sessions, 1)), after_retired)
        requested = due.date().isoformat()
        note = f"{NOTE_PREFIX}:{rule['rule_id']}:{pos['position_id']}:close_orphan"
        out.append({"signal": retired, "action": "close", "side": pos["side"], "score": None, "requested": requested, "note": note,
                    "reason": "orphan", "request": {"strategy_id": rule["strategy_id"], "action": "close", "position_id": pos["position_id"],
                                                    "date": requested, "note": note}})
    return out


def _read_after_close(conn: sqlite3.Connection, symbol: str, day: pd.Timestamp, today: dt.date) -> bool:
    """La DERNIÈRE barre stockée de `symbol` (datée `day`) est-elle la clôture ? Oui si les cours ont été relus après la fin de la séance
    (`session_calendar.bar_is_final` à l'heure du relevé, pas à l'heure du cycle : une lecture de 15 h servie à 23 h reste un cours de 15 h).
    Heure du relevé inconnue : seule une séance d'avant aujourd'hui compte comme close."""
    read_at = (prices.get_meta(conn, symbol) or {}).get("refreshed_at")
    try:
        read = dt.datetime.strptime(read_at or "", "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.UTC)    # stocké en UTC sans fuseau
    except ValueError:
        return day.date() < today
    return session_calendar.bar_is_final(session_calendar.classify_asset_class(symbol), day.date(), read, symbol)


def _settled_session(conn: sqlite3.Connection, req: dict, orders: list[dict], today: dt.date, *, opened: str | None = None,
                     sessions: int = 1, refresh: bool = True) -> str | None:
    """Séance (AAAA-MM-JJ) où s'exécute un ordre automatique, ou `None` : il attend le cycle suivant (ADR 0051).

    C'est la première barre du titre à partir du jour demandé (`req["date"]`), jamais après `today`. Pour une fermeture (`opened` : séance
    de l'ouverture), c'est aussi au plus tôt la `sessions`-ième barre qui suit l'ouverture : jamais de vente sur la séance de l'achat (un
    signal du vendredi est demandé le samedi, samedi + 1 séance = lundi, le jour où l'achat s'exécute), et l'horizon se compte depuis
    l'exécution quand un jour sans séance l'a retardée. Cette barre doit porter le cours de clôture : une barre suivie d'une autre le porte,
    la dernière seulement si elle a été lue après la fin de sa séance (`_read_after_close`). Sinon `None` : le cycle de la nuit passait
    l'ordre au dernier cours connu, celui de la veille (vente au cours de l'achat, achat au cours du jour du signal que le modèle venait de
    lire). Une série arrêtée depuis plus de `service.MAX_STALE_DAYS`, ou introuvable, rend le jour demandé : `place_order` refuse alors
    avec son motif au lieu d'une attente sans fin. `refresh=False` : cotations stockées seulement, sans réseau (recalage de l'historique,
    `resettle`)."""
    fallback = req["date"] if opened is None else max(req["date"], (pd.Timestamp(opened) + pd.Timedelta(days=1)).date().isoformat())
    symbol = service.order_symbol(req, orders)
    since = (pd.Timestamp(min(req["date"], opened or req["date"])) - pd.Timedelta(days=14)).date().isoformat()
    if not symbol:
        return fallback
    df = prices.ensure_bars(conn, symbol, since=since).df if refresh else prices.load_bars(conn, symbol, since)
    if df is None or df.empty:
        return fallback
    stored = df.index
    known = stored[stored <= pd.Timestamp(today)]
    eligible = known[known >= pd.Timestamp(req["date"])]
    if opened is not None:
        following = known[known > pd.Timestamp(opened)]
        eligible = eligible[eligible >= following[sessions - 1]] if len(following) >= sessions else eligible[:0]
    if eligible.empty:
        frozen = known.empty or (pd.Timestamp(today) - known[-1]).days > service.MAX_STALE_DAYS
        return fallback if frozen else None
    day = eligible[0]
    if day == stored[-1] and not _read_after_close(conn, symbol, day, today):
        return None
    return day.date().isoformat()


def _opening_day(orders: list[dict], position_id: str) -> str | None:
    opening = next((o for o in orders if o["position_id"] == position_id and o["action"] == "open"), None)
    return str(opening["ts"])[:10] if opening else None


def _at_settled_session(conn: sqlite3.Connection, rule: dict, item: dict, orders: list[dict], today: dt.date, hedged: bool) -> dict | None:
    """`item` dont chaque jambe est datée de sa séance d'exécution (`_settled_session`), ou `None` si l'une d'elles attend encore : une paire
    couverte part entière ou pas du tout. Une fermeture à l'horizon compte ses séances depuis l'ouverture, les autres au moins une."""
    hold = rule["config"].get("hold") or {}
    sessions = int(hold["sessions"]) if item.get("reason") == "horizon" and hold.get("mode") == "horizon" and hold.get("sessions") else 1

    def leg(req: dict) -> dict | None:
        opened = _opening_day(orders, req["position_id"]) if req.get("action") == "close" else None
        day = _settled_session(conn, req, orders, today, opened=opened, sessions=sessions)
        return None if day is None else {**req, "date": day}

    out = {**item, "request": leg(item["request"])}
    if out["request"] is None:
        return None
    if "hedge_request" in item:                                   # fermeture d'une paire
        out["hedge_request"] = leg(item["hedge_request"])
        if out["hedge_request"] is None:
            return None
    elif hedged and item["action"] == "open":                     # ouverture d'une paire : la couverture part à la séance de l'actif ou après
        out["requested"] = out["request"]["date"]
        if leg(_hedge_request(rule, out, "long", 1)) is None:
            return None
    return out


def apply(conn: sqlite3.Connection, rule_id: str, today: dt.date | None = None) -> dict:
    """Place les ordres de la règle qui n'existent pas encore.

    `placed` : ordres passés; `refused` : refusés par les règles (avec motifs);
    `skipped` : fermetures d'une position jamais ouverte; `pending` : exécution
    dans le futur; `already` : déjà présents; `drift` : ordres automatiques
    existants qui ne sont plus dans le plan (jamais supprimés). Règle d'alpha :
    un élément = une paire (actif + couverture), placée ou refusée ensemble."""
    rule = get_rule(conn, rule_id)
    if rule is None:
        raise store.FundError("règle introuvable")
    today = service._today(today)
    orphan = False
    try:
        planned = plan(conn, rule)
    except store.FundError:
        if "retired_on" not in rule["config"]:
            raise                                    # une règle active sans signal reste une erreur (le pilote la retirera)
        planned, orphan = orphan_closes(conn, rule), True   # retirée et sans plan : ses positions se ferment quand même
    hedged = "hedge" in rule["config"] and not orphan
    prefix = f"{NOTE_PREFIX}:{rule_id}:"
    orders = store.list_orders(conn, rule["strategy_id"])
    existing = {o["note"] for o in orders if o.get("note") and o["note"].startswith(prefix)}
    planned_notes = {p["note"] for p in planned} | {p["hedge_note"] for p in planned if "hedge_note" in p}
    result: dict = {"placed": [], "refused": [], "skipped": [], "pending": [], "already": 0,
                    "drift": sorted(existing - planned_notes),
                    "segment_warning": sim_engine.SEGMENT_WARNINGS.get(rule["config"]["segment"])}
    unopened: set[str] = set()
    waiting: set[str] = set()                    # ouvertures qui attendent leur séance : leurs fermetures aussi
    for item in planned:
        brief = {k: item[k] for k in ("signal", "action", "side", "requested")}
        if item["note"] in existing:
            result["already"] += 1
            continue
        if item["requested"] > today.isoformat():
            result["pending"].append(brief)
            continue
        req = item["request"]
        if item["action"] == "close" and req["position_id"] in unopened:
            result["skipped"].append({**brief, "reason": "ouverture refusée : rien à fermer"})
            continue
        settled = None if item["action"] == "close" and req["position_id"] in waiting else \
            _at_settled_session(conn, rule, item, orders, today, hedged)
        if settled is None:                      # séance pas encore cotée ou pas encore close : le cycle suivant la passera
            result["pending"].append(brief)
            if item["action"] == "open":
                waiting.add(req["position_id"])
            continue
        item, req = settled, settled["request"]
        try:
            if not hedged:
                order_ids = [service.place_order(conn, req, today)["order_id"]]
            elif item["action"] == "open":
                order_ids = _open_pair(conn, rule, item, today)
            else:
                order_ids = _close_pair(conn, item, today)
        except service.FundRuleError as exc:
            result["refused"].append({**brief, "reasons": list(exc.blocking)})
        except store.FundError as exc:
            result["refused"].append({**brief, "reasons": [str(exc)]})
        else:
            result["placed"].append({**brief, "order_id": order_ids[0], "order_ids": order_ids})
            orders.extend(o for o in (store.get_order(conn, i) for i in order_ids) if o)   # sa fermeture, plus loin, voit l'ouverture
            continue
        if item["action"] == "open":
            unopened.add(req["position_id"])
    if orphan:
        result["orphan"] = True
        return result
    if rule["config"]["signal"]["mode"] == "combo":
        from patrick.fund import combo
        result["frozen"] = combo.freeze(conn, rule, today)         # les séances passées ne se recalculeront plus jamais
    return result
