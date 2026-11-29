"""Fonds « réels » : des PEA et des CTO fictifs d'un particulier qui suivent les signaux (ADR 0026, gamme : ADR 0033).

Des stratégies en pilote automatique de catégorie `real` : capital de 5 000 €, frais de 1 € par ordre tout compris (`fee_flat`), niveau de
sélection `auc` (les modèles dont l'AUC de direction du holdout dépasse le hasard), taille minimale d'une position (`REAL_MIN_POSITION`) pour
que les frais forfaitaires ne rongent pas des positions de quelques euros. Le PEA est borné aux actions de l'UE/EEE en euro, à l'achat
(`fund/envelopes.py`) ; le CTO aux actions et ETF au comptant des places américaines et européennes, à l'achat (`cash_only` : ce qu'un
courtier grand public propose, pour qu'on puisse refaire le fonds soi-même ; ni CFD, ni indice, ni place asiatique).

La gamme (ADR 0033) croise, pour chaque enveloppe, trois niveaux de preuve et quatre bandes d'horizons, du moins au plus exigeant :
- `Tous signaux` : AUC de direction au-dessus du hasard, sans autre preuve ;
- `Significatifs` : en plus, le test de Diebold-Mariano conclut (p < 0,05 : le modèle bat sa référence sur le holdout) ;
- `Robustes` : en plus, la cible survit à la correction de Benjamini-Hochberg (tests multiples) ;
et tous les horizons, 1 à 3 jours, 5 à 10 jours, 15 à 30 jours. `PEA Tous signaux` et `CTO Tous signaux` (tous horizons) sont les deux fonds
d'origine. Dans chaque fonds, les signaux sont classés par le facteur de `fund.signal_score` (avantage net attendu après frais), une seule
position par actif (l'horizon le mieux classé).

Même logique que `asset_classes` : une stratégie qui porte déjà le nom est reprise, jamais dupliquée ; tout est validé avant la première écriture ;
`dry_run` n'écrit rien et compte les modèles candidats.
"""
from __future__ import annotations

import datetime as dt
import sqlite3

from patrick.fund import asset_classes, autopilot, envelopes, service, store

KINDS = ("PEA", "CTO")
# Niveaux de preuve, du moins au plus exigeant : `proof` de `fund.selection.Policy` -> nom dans la gamme.
PROOFS = {"none": "Tous signaux", "dm": "Significatifs", "tested": "Robustes"}
# Bandes d'horizons (jours de bourse) -> (suffixe du nom, horizons ; None = tous).
BANDS = {"all": ("", None), "short": ("1-3 j", (1, 2, 3)), "medium": ("5-10 j", (5, 7, 10)), "long": ("15-30 j", (15, 20, 30))}

DEFAULTS = {"capital": envelopes.REAL_CAPITAL, "fee_flat": envelopes.REAL_FLAT_FEE, "tier": "auc",
            "min_position": envelopes.REAL_MIN_POSITION, "max_models": envelopes.REAL_MAX_MODELS, "gross": 1.0}


def fund_name(kind: str, proof: str = "none", band: str = "all") -> str:
    suffix = BANDS[band][0]
    return f"{kind} {PROOFS[proof]}" + (f" {suffix}" if suffix else "")


def variants(full_range: bool = False) -> list[tuple[str, str]]:
    """`(proof, band)` des fonds de chaque enveloppe : le seul fonds d'origine (tous signaux, tous horizons), ou toute la gamme (tous horizons
    d'abord, puis du plus court au plus long ; dans chaque bande, du moins au plus exigeant)."""
    if not full_range:
        return [("none", "all")]
    return [(proof, band) for band in BANDS for proof in PROOFS]


def all_names() -> set[str]:
    """Les noms de toute la gamme, dans les deux enveloppes."""
    return {fund_name(kind, proof, band) for kind in KINDS for proof, band in variants(full_range=True)}


def legacy_name(kind: str) -> str:
    """Nom d'avant l'ADR 0030 : une stratégie de ce nom, de catégorie `real`, est reprise et renommée."""
    return f"Systematic {kind}"


def _rename_legacy(conn: sqlite3.Connection, kind: str) -> None:
    names = {s["name"]: s for s in store.list_strategies(conn)}
    old = names.get(legacy_name(kind))
    if fund_name(kind) not in names and old is not None and old["category"] == "real":
        store.update_strategy(conn, old["strategy_id"], name=fund_name(kind))


def pilot_settings(kind: str, *, proof: str = "none", band: str = "all", tier: str = "auc", gross: float = 1.0,
                   max_models: int | None = envelopes.REAL_MAX_MODELS, min_position: float | None = envelopes.REAL_MIN_POSITION) -> dict:
    """Réglages du pilote d'un fonds réel : preuve exigée (`proof`), horizons de la bande, classement par le score de `fund.signal_score`, une
    position par actif, achat seulement (ADR 0028). PEA : groupes d'actions européennes, bornes d'enveloppe ; CTO : tout l'univers, actions et
    ETF au comptant des places américaines et européennes seulement (`cash_only`)."""
    horizons = BANDS[band][1]
    return {"tier": tier, "proof": proof, "rank": "score", "one_per_target": True, "gross": gross, "max_models": max_models,
            "min_position": min_position, "horizons": list(horizons) if horizons else None, "allow_short": False,
            "cash_only": kind == "CTO", "groups": list(envelopes.PEA_GROUPS) if kind == "PEA" else None}


def setup(conn: sqlite3.Connection, *, today: dt.date | None = None, only: list[str] | None = None,
          capital: float = envelopes.REAL_CAPITAL, fee_flat: float | None = envelopes.REAL_FLAT_FEE, tier: str = "auc", gross: float = 1.0,
          max_models: int | None = envelopes.REAL_MAX_MODELS, min_position: float | None = envelopes.REAL_MIN_POSITION,
          full_range: bool = False, dry_run: bool = False) -> list[dict]:
    """Le fonds PEA et le fonds CTO d'origine (ou `only`), ou toute la gamme avec `full_range` : créés, ou repris par leur nom, avec leur
    pilote automatique (un fonds repris prend les réglages de la gamme). Renvoie, par fonds : `kind`, `proof`, `band`, `name`,
    `strategy_id`, `created`, `capital_changed`, `candidates` (comme `asset_classes.setup`)."""
    today = service._today(today)
    unknown = [k for k in (only or []) if k not in KINDS]
    if unknown:
        raise store.FundError(f"fonds réel inconnu : {', '.join(unknown)} (fonds : {', '.join(KINDS)})")
    store.check_flat_fee(fee_flat)
    plan = [(kind, proof, band) for kind in KINDS if not only or kind in only for proof, band in variants(full_range)]
    for kind in KINDS:
        store._check_capital(capital, kind)                  # tout est validé AVANT la première écriture (le plafond du PEA compris)
    for kind, proof, band in plan:
        autopilot.Settings.from_dict(pilot_settings(kind, proof=proof, band=band, tier=tier, gross=gross, max_models=max_models,
                                                    min_position=min_position))
    out = []
    for kind, proof, band in plan:
        if not dry_run and (proof, band) == ("none", "all"):
            _rename_legacy(conn, kind)
        row = asset_classes._provision(
            conn, name=fund_name(kind, proof, band), wrapper=kind, capital=capital, today=today, dry_run=dry_run, category="real",
            fee_flat=fee_flat, settings=pilot_settings(kind, proof=proof, band=band, tier=tier, gross=gross, max_models=max_models,
                                                       min_position=min_position))
        out.append({"kind": kind, "proof": proof, "band": band, **row})
    return out
