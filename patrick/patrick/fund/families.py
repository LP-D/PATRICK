"""Familles de fonds de la page /fonds : les fonds qui posent la même question au marché sont rangés ensemble (complément du 26/12 à l'ADR 0030).

Affichage seulement : aucun fonds, ordre ni règle n'est lu en base ni modifié. La famille vient du nom donné par les gammes (`asset_classes`,
`real_funds`) ; un fonds au nom libre va dans « other ». Une famille ne mélange jamais deux catégories : l'appelant en passe une seule.
Calculé au rendu, donc aussi sur un instantané de `/fragments/fund-overview` gardé avant ce module.
"""
from __future__ import annotations

from patrick.fund import asset_classes, real_funds, service

SIGNALS, PROVEN, ROBUST, CLASSES, OTHER = KEYS = ("signals", "proven", "robust", "classes", "other")
_PROOF_FAMILY = {"none": SIGNALS, "dm": PROVEN, "tested": ROBUST}
_TIER_FAMILY = {"dm": PROVEN, "bh": ROBUST}
MIN_TITLES = 3                     # sous trois titres, tout avoir en commun avec un autre fonds ne dit rien


def _known() -> dict[str, tuple[str, int]]:
    """Nom de fonds -> (famille, rang dans la famille) pour toutes les gammes ; à rang égal, PEA et CTO d'une même question se suivent."""
    out: dict[str, tuple[str, int]] = {}
    for kind in real_funds.KINDS:
        for rank, (proof, band) in enumerate((p, b) for p in real_funds.PROOFS for b in real_funds.BANDS):
            out[real_funds.fund_name(kind, proof, band)] = (_PROOF_FAMILY[proof], rank)
        out[real_funds.legacy_name(kind)] = (SIGNALS, 0)
    for key in asset_classes.FAMILIES:
        for tier in asset_classes.TIER_STRATEGIES:
            out[asset_classes.tier_strategy_name(tier, key)] = (_TIER_FAMILY[tier], 100)
        for rank, name in enumerate(asset_classes.CLASSES):
            out[asset_classes.strategy_name(name, key)] = (CLASSES, rank)
    return out


def titles(snap: dict) -> frozenset:
    """Les titres que le fonds a pris, avec leur sens (positions ouvertes ou déjà fermées)."""
    return frozenset((o["symbol"], o["side"]) for o in snap.get("orders") or [] if o["action"] == "open")


def twins(snaps: list[dict]) -> dict[str, dict]:
    """Fonds dont TOUS les titres (`MIN_TITLES` au moins) ont aussi été pris, dans le même sens, par un autre fonds de `snaps` :
    `strategy_id` -> `name` de cet autre fonds (le plus proche en nombre de titres), `n` titres communs, `same` si les deux listes sont égales.
    Les dates et les montants ne sont pas comparés."""
    sets = [(s["strategy"], titles(s)) for s in snaps]
    out = {}
    for strategy, mine in sets:
        if len(mine) < MIN_TITLES:
            continue
        holders = [(len(other), s["name"]) for s, other in sets if s["strategy_id"] != strategy["strategy_id"] and mine <= other]
        if holders:
            size, name = min(holders)
            out[strategy["strategy_id"]] = {"name": name, "n": len(mine), "same": size == len(mine)}
    return out


def group(category: dict) -> list[dict]:
    """Les familles d'une catégorie de `service.overview`, dans l'ordre de `KEYS`, sans les vides. Chacune : `key`, `strategies` (rangées par
    question), `fund` (totaux), `share` (part de la valeur de la catégorie), `twins` (voir `twins`, cherchés dans toute la catégorie)."""
    snaps = [s for g in category["groups"] for s in g["strategies"]]
    known, double = _known(), twins(snaps)
    placed: dict[str, list] = {}
    for position, snap in enumerate(snaps):
        family, rank = known.get(snap["strategy"]["name"], (OTHER, 0))
        placed.setdefault(family, []).append((rank, position, snap))
    nav = category["fund"]["nav"]
    out = []
    for key in KEYS:
        members = [snap for _, _, snap in sorted(placed.get(key, []), key=lambda row: row[:2])]
        if members:
            fund = service._totals(members)
            ids = {s["strategy"]["strategy_id"] for s in members}
            out.append({"key": key, "strategies": members, "fund": fund, "share": fund["nav"] / nav if nav > 0 else None,
                        "twins": {i: t for i, t in double.items() if i in ids}})
    return out
