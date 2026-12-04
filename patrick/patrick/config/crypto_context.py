"""Références de marché d'une cible crypto (ADR 0035, `features/crypto_context.py`).

Une cible de la classe crypto (`config/asset_classes.py` : cryptos majeures, mais aussi les produits cotés et les actions exposées, futures
CME, GBTC, Coinbase, Strategy, mineurs) est comparée au Bitcoin, à l'Ether (le marché crypto lui-même) et au Nasdaq (l'appétit pour le
risque des actions de croissance, qui porte les cryptos depuis 2020). Une action de la classe reçoit aussi son contexte d'action
(`config/equity_context.py`) : pour Strategy ou un mineur, le bêta au Bitcoin est le premier moteur, l'indice de la place le second.

Le Nasdaq ne cote qu'en semaine : ses relations avec une cible qui cote le week-end sont calculées sur les jours ouvrés seulement (sinon
deux rendements nuls sur sept tirent le bêta et la corrélation vers zéro).
"""
from __future__ import annotations

BITCOIN, ETHER, NASDAQ = "BTC-USD", "ETH-USD", "^IXIC"
REFERENCES: tuple[str, ...] = (BITCOIN, ETHER, NASDAQ)
WEEKDAY_REFERENCES: frozenset[str] = frozenset({NASDAQ})


def is_crypto_target(symbol: str) -> bool:
    from patrick.config.asset_classes import class_of_symbol

    return class_of_symbol(symbol) == "crypto"


def references_for(symbol: str) -> list[str]:
    """Références d'une cible crypto, elle-même exclue (jamais de comparaison du Bitcoin à lui-même) ; liste vide pour tout autre actif."""
    if not is_crypto_target(symbol):
        return []
    return [t for t in REFERENCES if t != symbol]


def context_tickers(symbol: str) -> list[str]:
    """Séries Yahoo à ajouter à l'univers de variables d'un run sur cette cible (déjà présentes dans l'univers étendu : la liste garantit
    qu'elles y restent si l'univers change)."""
    return references_for(symbol)
