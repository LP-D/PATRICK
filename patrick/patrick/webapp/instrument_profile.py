"""Description d'un instrument pour sa fiche (`/targets/{symbole}`) : type, secteur, pays, place, taille et activité.

Source : `yfinance.Ticker(symbole).info` (état ACTUEL, aucune garantie point-in-time : affichage seulement, jamais une variable
d'entraînement). Gardée 30 jours dans `~/.patrick/instrument_profiles.json` : ces faits changent peu, et la fiche doit s'ouvrir même
quand Yahoo ne répond pas (on garde alors l'ancienne réponse). `PATRICK_INSTRUMENT_LOOKUP=0` (les tests) interdit tout appel réseau.

Rien n'est écrit de mémoire : ce que Yahoo ne dit pas n'est pas affiché. Pour les indices, futures, devises et taux, que Yahoo ne
décrit pas, le gabarit donne une phrase par GENRE d'instrument (ce qu'est un future), pas par symbole.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading

from patrick.analysis import valuation
from patrick.core import paths
from patrick.core.clock import utc_today
from patrick.fund.prices import iso_currency
from patrick.webapp import instruments

logger = logging.getLogger(__name__)

TTL_DAYS = 30
# Champs de `Ticker.info` gardés : rien d'autre n'est écrit sur disque.
FIELDS = ("sector", "industry", "country", "fullExchangeName", "exchange", "currency", "marketCap", "totalAssets", "category",
          "fundFamily", "website", "longBusinessSummary", "description")
LEAD_CHARS = 320
_lock = threading.Lock()


def _path():
    return paths.home_dir() / "instrument_profiles.json"


def _read() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(symbol: str, entry: dict) -> None:
    with _lock:
        data = _read()
        data[symbol] = entry
        try:
            target = _path()
            tmp = target.with_suffix(".json.part")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
        except OSError:
            logger.debug("description d'instrument : écriture impossible", exc_info=True)


def _age_days(entry: dict) -> int | None:
    from datetime import date

    try:
        return (utc_today() - date.fromisoformat(entry["fetched"])).days
    except (KeyError, TypeError, ValueError):
        return None


def profile_symbol(target: str) -> str | None:
    """Symbole à décrire pour une cible, étiquette dérivée comprise (`AAPL__val` -> `AAPL`) ; None pour une série macro ou un symbole
    inconnu de l'application. La fiche et le fragment suivent cette même règle : un bloc affiché a toujours sa réponse, et l'URL ne permet
    pas d'interroger Yahoo sur n'importe quoi."""
    from patrick.config.instrument_names import INSTRUMENTS
    from patrick.config.target_label import split_run_label
    from patrick.webapp import forms

    symbol = split_run_label(target)[0]
    source = forms.TARGET_SOURCE_BY_SYMBOL.get(symbol) or ("yfinance" if INSTRUMENTS.get(symbol, ("macro",))[0] != "macro" else None)
    return symbol if source == "yfinance" else None


def facts(symbol: str, fetch=None) -> dict:
    """`{"fetched": "AAAA-MM-JJ", champ: valeur…}` d'après Yahoo, `{}` quand rien n'est connu. Une réponse récente est relue sur disque."""
    cached = _read().get(symbol)
    cached = cached if isinstance(cached, dict) else {}
    age = _age_days(cached)
    if age is not None and age < TTL_DAYS:
        return cached
    if not instruments.lookup_enabled():
        return cached
    info = (fetch or valuation.load_info)(symbol)
    found = {k: info[k] for k in FIELDS if info.get(k) not in (None, "")}
    if not found:
        return cached                       # Yahoo muet : on garde l'ancienne réponse, et on redemandera la prochaine fois
    entry = {"fetched": utc_today().isoformat(), **found}
    _write(symbol, entry)
    return entry


def split_summary(text: str | None, lead_chars: int = LEAD_CHARS) -> tuple[str, str]:
    """`(début, suite)` : des phrases entières jusqu'à `lead_chars` environ (au moins une), le reste derrière « Lire la suite »."""
    text = (text or "").strip()
    if len(text) <= lead_chars:
        return text, ""
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", text)
    lead = sentences[0]
    used = 1
    while used < len(sentences) and len(lead) + 1 + len(sentences[used]) <= lead_chars:
        lead += " " + sentences[used]
        used += 1
    return lead, " ".join(sentences[used:])


def compact_amount(value, currency: str | None, lang: str) -> str | None:
    """« 3 520 Md USD » / « 3,520 bn USD » ; None si la valeur n'est pas un nombre positif. Yahoo cote Londres en pence (« GBp ») mais donne la
    capitalisation en livres : le montant porte la devise entière, sans changer d'échelle."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not number > 0:
        return None
    big = number >= 1e9
    scaled = number / (1e9 if big else 1e6)
    digits = 0 if scaled >= 100 else 1
    text = f"{scaled:,.{digits}f}"
    if lang == "en":
        unit = "bn" if big else "m"
    else:
        unit = "Md" if big else "M"
        text = text.replace(",", " ").replace(".", ",")
    return f"{text} {unit} {iso_currency(currency)[0] or ''}".strip()


def slug(text: str | None) -> str:
    """Clé de traduction d'un secteur ou d'un pays : « Consumer Cyclical » -> « consumer_cyclical »."""
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")


def describe(symbol: str, lang: str, fetch=None) -> dict:
    """Tout ce que le fragment affiche : `kind` (genre du catalogue), `facts`, `lead` et `rest` (texte Yahoo, en anglais), montants."""
    kind = instruments.kind_of(symbol)
    data = facts(symbol, fetch=fetch)
    lead, rest = split_summary(data.get("longBusinessSummary") or data.get("description"))
    website = data.get("website") or ""
    return {
        "kind": kind, "facts": data, "lead": lead, "rest": rest,
        "website": website if website.startswith(("http://", "https://")) else "",      # jamais un lien « javascript: »
        "market_cap": compact_amount(data.get("marketCap"), data.get("currency"), lang),
        "assets": compact_amount(data.get("totalAssets"), data.get("currency"), lang) if kind == "etf" else None,
    }
