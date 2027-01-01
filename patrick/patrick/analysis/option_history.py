"""Volatilité implicite à 30 jours et asymétrie, une ligne par titre et par séance archivée (DN18).

L'archive (`data/option_chains.py`) garde les prix bruts, jamais modifiés. Relire un an de chaînes pour tracer deux courbes prendrait des minutes : les
lignes déjà calculées sont gardées dans le cache (`option_daily/<titre>.json`), qui se supprime et se recalcule sans perte."""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from patrick.core import atomic, paths
from patrick.core.lazy import lazy_module
from patrick.data import option_chains

option_smile = lazy_module("patrick.econometrics.option_smile")          # scipy : chargé au premier calcul, pas au démarrage

DAYS = 30
VERSION = 1                # à augmenter si le calcul change : les lignes gardées sont alors refaites


def term(chain: pd.DataFrame, session: str) -> list[dict]:
    """Volatilité à la monnaie et écart de part et d'autre, par échéance ; sans ajuster de courbe (rapide)."""
    rows = []
    for expiry, part in chain.groupby("expiry"):
        try:
            sm = option_smile.smile(option_chains.quoted(part, session))
        except ValueError as exc:
            rows.append({"expiry": expiry, "error": str(exc)})
            continue
        iv = np.sqrt(sm["w"] / sm["maturity"])
        order = np.argsort(sm["k"], kind="stable")
        k, iv = sm["k"][order], iv[order]
        atm = float(np.interp(0.0, k, iv))
        move = atm * math.sqrt(sm["maturity"])                       # un écart-type : l'écart se lit à la même distance à toute échéance
        rows.append({"expiry": expiry, "error": None, "days": round(sm["maturity"] * 365), "forward": sm["forward"], "atm": atm, "move": move,
                     "skew": float(np.interp(-move, k, iv) - np.interp(move, k, iv)) if k[0] <= -move and k[-1] >= move else None, "n": len(k)})
    return rows


def at_days(rows: list[dict], days: int = DAYS) -> dict:
    """`{vol, skew}` à une durée fixe, entre les deux échéances qui l'encadrent : la variance totale (volatilité² × durée) est interpolée, pas la
    volatilité. None si aucune échéance n'encadre la durée : rien n'est prolongé."""
    def between(points: list[tuple[int, float]]) -> float | None:
        points = sorted(points)
        if not points or not points[0][0] <= days <= points[-1][0]:
            return None
        return float(np.interp(days, [p[0] for p in points], [p[1] for p in points]))
    good = [r for r in rows if not r["error"] and r["days"] > 0]
    variance = between([(r["days"], r["atm"] ** 2 * r["days"]) for r in good])
    return {"vol": None if variance is None else math.sqrt(variance / days), "skew": between([(r["days"], r["skew"]) for r in good if r["skew"] is not None])}


def _kept(path) -> dict:
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
        return kept["sessions"] if kept["version"] == VERSION else {}
    except (OSError, ValueError, KeyError, TypeError):               # absent ou abîmé : tout se recalcule depuis l'archive
        return {}


def series(symbol: str) -> list[dict]:
    """`{session, spot, vol, skew}` de chaque séance archivée de `symbol`, la plus ancienne d'abord. Seules les séances nouvelles sont calculées. Une
    chaîne illisible donne une ligne vide, recalculée la fois suivante."""
    path = paths.cache_dir() / "option_daily" / f"{option_chains.file_name(symbol)}.json"
    before, out = _kept(path), {}
    for session in option_chains.sessions(symbol):
        if session in before:
            out[session] = before[session]
            continue
        try:
            chain = option_chains.load(symbol, session)
            out[session] = {"spot": float(chain["spot"].iloc[0]), **at_days(term(chain, session))}
        except (OSError, ValueError, KeyError, IndexError):
            out[session] = None
    done = {s: line for s, line in out.items() if line}
    if done != before:
        atomic.write_json(path, {"version": VERSION, "sessions": done})
    return [{"session": s, **(line or {"spot": None, "vol": None, "skew": None})} for s, line in out.items()]
