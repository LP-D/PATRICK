"""Dernière séance close d'un actif (ADR 0050) : c'est elle qui dit si un modèle est à jour et jusqu'où ses données sont des clôtures."""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from patrick.data.session_calendar import last_closed_session, signal_ready_utc


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)          # le 21/12/2026 est un lundi


@pytest.mark.parametrize(("symbol", "now", "expected"), [
    ("AAPL", _at(22, 15), 21),                 # en séance : la dernière clôture est celle de la veille
    ("AAPL", _at(22, 21, 10), 21),             # 16 h 10 à New York : la clôture officielle n'est pas encore publiée
    ("AAPL", _at(22, 21, 15), 22),
    ("MC.PA", _at(22, 16, 44), 21),            # Paris ferme à 17 h 30, soit 16 h 30 UTC en hiver
    ("MC.PA", _at(22, 16, 45), 22),
    ("^VIX", _at(21, 8), 18),                  # lundi matin : vendredi
    ("AAPL", _at(20, 12), 18),                 # dimanche : vendredi
    ("BTC-USD", _at(20, 12), 19),              # une crypto cote le week-end, sa journée finit à minuit UTC
    ("BTC-USD", _at(21, 0), 20),
    ("GC=F", _at(22, 20, 59), 21),
])
def test_last_closed_session_of_each_market(symbol, now, expected):
    assert last_closed_session(symbol, "yfinance", now) == date(2026, 12, expected)


def test_a_currency_pair_is_decided_at_the_start_of_its_day():
    """La barre Yahoo `=X` datée J porte le cours du début de J : attendre 22 h UTC donnerait un signal sur un mouvement déjà passé. Et dès
    minuit : l'app fait sa passe entre 0 h et 0 h 30 UTC, un seuil à 1 h laissait la paire à la nuit suivante, à 22 h."""
    assert last_closed_session("EURUSD=X", "yfinance", _at(21, 23, 59)) == date(2026, 12, 21)
    assert last_closed_session("EURUSD=X", "yfinance", _at(22, 0)) == date(2026, 12, 22)
    assert last_closed_session("EURUSD=X", "yfinance", _at(20, 12)) == date(2026, 12, 18)
    assert last_closed_session("DX-Y.NYB", "yfinance", _at(22, 12)) == date(2026, 12, 21)      # l'indice du dollar, lui, a une vraie clôture
    assert signal_ready_utc("EURUSD=X", "yfinance", date(2026, 12, 22)) == _at(22, 0)
    assert signal_ready_utc("AAPL", "yfinance", date(2026, 12, 22)) == _at(22, 21, 15)
