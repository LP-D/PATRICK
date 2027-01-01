"""Courbe des taux sans risque de la zone euro, publiée chaque jour ouvré par la BCE (RP19) : États notés AAA, paramètres de Svensson.

API publique et gratuite de la BCE, sans clé. Le dernier fichier reçu est gardé sur le disque : sans réseau, la page garde la dernière courbe
connue et en dit la date. Aucune donnée personnelle ne part dans la requête.
"""
from __future__ import annotations

import csv
import io
import json
import time
import urllib.request

from patrick.core.paths import cache_dir
from patrick.wealth.rates_curve import Curve

URL = "https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.{}?lastNObservations=1&format=csvdata"
PAGE = "https://www.ecb.europa.eu/stats/financial_markets_and_interest_rates/euro_area_yield_curves/html/index.en.html"
PARAMETERS = ("BETA0", "BETA1", "BETA2", "BETA3", "TAU1", "TAU2")
MAX_AGE_S = 12 * 3600
RETRY_S = 600                                    # après un échec, pas de nouvelle demande à chaque page
_last_failure = 0.0


def parse(text: str) -> tuple[str, Curve]:
    """`(date, courbe)` d'une réponse CSV. Refuse une réponse incomplète ou de dates mêlées : ses paramètres ne formeraient aucune courbe."""
    got = {r["DATA_TYPE_FM"]: (r["TIME_PERIOD"], float(r["OBS_VALUE"])) for r in csv.DictReader(io.StringIO(text))}
    days = {got[p][0] for p in PARAMETERS if p in got}
    if any(p not in got for p in PARAMETERS) or len(days) != 1:
        raise ValueError("réponse de la BCE incomplète")
    v = {p: got[p][1] for p in PARAMETERS}
    return days.pop(), Curve(tuple(v[p] / 100 for p in PARAMETERS[:4]), v["TAU1"], v["TAU2"])


def _fetch() -> str:
    request = urllib.request.Request(URL.format("+".join(PARAMETERS)), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=8) as response:
        return response.read().decode("utf-8")


def latest(now: float | None = None) -> tuple[str, Curve] | None:
    """Dernière courbe connue, redemandée à la BCE au plus deux fois par jour ; `None` si elle n'a jamais pu être lue."""
    global _last_failure
    now = time.time() if now is None else now
    path = cache_dir() / "ecb_curve.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        known = parse(saved["csv"])
    except (OSError, ValueError, KeyError, TypeError):
        saved, known = None, None
    if (known and now - saved["fetched"] < MAX_AGE_S) or now - _last_failure < RETRY_S:
        return known
    try:
        text = _fetch()
        fresh = parse(text)
    except (OSError, ValueError, KeyError):
        _last_failure = now
        return known
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"fetched": now, "csv": text}), encoding="utf-8")
    except OSError:
        pass                                     # disque absent ou plein : la courbe sert quand même à cette page
    return fresh
