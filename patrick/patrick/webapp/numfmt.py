"""Format des nombres de l'interface, en un seul endroit (D23 des 200 idées, 2026-12-08).

Français : espace fine insécable (U+202F) entre les milliers, virgule décimale, espace insécable (U+00A0) avant « % » et « € »
(« 1 234,56 € », « 12,5 % »). Anglais : séparateurs usuels, symbole collé (« €1,234.56 », « 12.5% »). Une valeur absente ou NaN
s'écrit « — ».

Les filtres de gabarit `eur`, `pct` et `qty` (patrimoine, fonds) et le filtre général `num` passent tous par `number`. Écarts restants,
volontaires et documentés (KNOWN_ISSUES, « Format des nombres ») :
- `pmfmt` (panneau des mesures de modèle) garde le point décimal pour AUC, Brier et MCC, qui se comparent aux articles et aux journaux ;
  ses pourcentages (bonne direction) prennent la virgule ;
- le JavaScript formate avec `toLocaleString(LANG)` / `Intl.NumberFormat`, qui donne les mêmes séparateurs en français (U+202F, virgule) ;
- les anciens `'%.3f' | format(v)` des gabarits : leur nombre ne peut que baisser (test `test_numfmt`).
"""
from __future__ import annotations

import math

DASH = "—"
NNBSP = " "            # espace fine insécable : séparateur de milliers français
NBSP = " "             # espace insécable : avant « % » et « € »


def _missing(value) -> bool:
    if value is None:
        return True
    try:
        return math.isnan(float(value))
    except (TypeError, ValueError):
        return True


def grouped(value: float, digits: int, lang: str = "fr") -> str:
    """Le nombre seul, séparateurs de la langue (`lang` != "en" : français)."""
    text = f"{value:,.{digits}f}"
    return text if lang == "en" else text.replace(",", NNBSP).replace(".", ",")


def number(value, digits: int = 2, lang: str = "fr", *, signed: bool = False, unit: str | None = None, scale: float = 1.0) -> str:
    """`value * scale` à `digits` décimales ; `signed` ajoute « + » devant un positif ; `unit` : « % » ou « € » (placés selon la langue),
    toute autre unité suit le nombre après une espace insécable."""
    if _missing(value):
        return DASH
    v = float(value) * scale
    body = ("+" if signed and v > 0 else "") + grouped(v, digits, lang)
    if not unit:
        return body
    if lang == "en":
        if unit == "€":
            return ("+" if signed and v > 0 else "") + "€" + grouped(v, digits, lang)
        if unit == "%":
            return body + "%"
    return body + NBSP + unit


def eur(value, digits: int = 2, lang: str = "fr") -> str:
    return number(value, digits, lang, unit="€")


def pct(value, digits: int = 1, signed: bool = False, lang: str = "fr") -> str:
    """Une fraction (0,125) écrite en pourcentage (« 12,5 % »)."""
    return number(value, digits, lang, signed=signed, unit="%", scale=100.0)


def qty(value, lang: str = "fr") -> str:
    """Une quantité : entière sans décimale, sinon quatre décimales."""
    if _missing(value):
        return DASH
    v = float(value)
    return grouped(v, 0 if abs(v - round(v)) < 1e-9 else 4, lang)
