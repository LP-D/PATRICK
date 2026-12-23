"""Ce que tous les fournisseurs de données partagent : messages d'erreur sans adresse ni clé (AM16), « série absente » distincte de « panne »
(CO17), reprises espacées et plafonnées (AM17), un seul téléchargement par série entre fils et processus (CO18)."""
from __future__ import annotations

import contextlib
import random
import re
import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import requests

from patrick.core import paths
from patrick.system.interprocess_lock import LockTimeout, file_lock

ATTEMPTS = 3
BASE_DELAY_S = 2.0
MAX_DELAY_S = 20.0
WAIT_BUDGET_S, WAIT_WINDOW_S = 60.0, 600.0        # au plus 60 s d'attente par fournisseur toutes les 10 minutes, puis échec immédiat
FLIGHT_TIMEOUT_S = 120.0

ABSENT, OUTAGE = "absente", "panne"

_URL = re.compile(r"https?://[^\s'\"<>)]+")
_PATH = re.compile(r"(\burl: )\S+", re.IGNORECASE)                                       # urllib3 : « Max retries exceeded with url: /fred/...&api_key=... »
_SECRET = re.compile(r"((?:api_?key|token|crumb|password|secret)['\"]?\s*[=:]\s*['\"]?)[^&\s'\",)]+", re.IGNORECASE)


# ---------------------------------------------------------------------------------------------------------------- messages
def safe_text(text: str, limit: int = 200) -> str:
    """`text` sans adresse complète (l'hôte reste) ni clé, puis coupé. La coupe ne sert qu'à la longueur."""
    text = _URL.sub(lambda m: urlsplit(m.group()).hostname or "adresse", str(text))
    text = _SECRET.sub(r"\1***", _PATH.sub(r"\1...", text))
    return " ".join(text.split())[:limit]


def safe_error(exc: BaseException) -> str:
    return safe_text(f"{type(exc).__name__}: {exc}")


def failure_kind(exc: BaseException | None) -> str:
    """`ABSENT` : le fournisseur répond que la série n'existe pas ; `OUTAGE` : tout le reste (réseau, délai, clé refusée, panne)."""
    if exc is None:
        return ABSENT
    if isinstance(exc, SeriesAbsentError):
        return ABSENT
    return ABSENT if re.search(r"\b404\b|does not exist|valid FRED series", str(exc)) else OUTAGE


class SeriesAbsentError(requests.HTTPError):
    """Le fournisseur a répondu : cette série n'existe pas (chez lui)."""


# ----------------------------------------------------------------------------------------------------------------- reprises
_waited: dict[str, deque] = defaultdict(deque)
_waited_lock = threading.Lock()


def _may_wait(host: str, delay: float) -> bool:
    now = time.monotonic()
    with _waited_lock:
        past = _waited[host]
        while past and now - past[0][0] > WAIT_WINDOW_S:
            past.popleft()
        if sum(d for _, d in past) + delay > WAIT_BUDGET_S:
            return False
        past.append((now, delay))
        return True


def _retry_after(resp) -> float:
    try:
        return float((getattr(resp, "headers", None) or {}).get("Retry-After") or 0)
    except (TypeError, ValueError):                                                      # forme « date » de l'en-tête
        return 0.0


def _failure(host: str, status: int, resp) -> requests.HTTPError:
    try:
        body = resp.json()
        detail = str(body.get("error_message") or "") if isinstance(body, dict) else ""
    except ValueError:
        detail = ""
    message = safe_text(f"HTTP {status} ({host})" + (f" : {detail}" if detail else ""))
    kind = SeriesAbsentError if status == 404 or "does not exist" in detail else requests.HTTPError
    return kind(message, response=resp)


def get_json(url: str, params: dict, *, session=requests, timeout: float = 60, attempts: int = ATTEMPTS):
    """Le JSON de `url`. Panne passagère (connexion, délai, 429, 5xx) : reprise après une attente qui double, dans la limite du budget du
    fournisseur. Toute erreur levée est réécrite sans l'adresse ni la clé, y compris dans la trace (`from None`) ; `.response` est gardé."""
    host = urlsplit(url).hostname or "fournisseur"
    for attempt in range(1, attempts + 1):
        wait = 0.0
        try:
            resp = session.get(url, params=params, timeout=timeout)
            status = getattr(resp, "status_code", 200)
            if status < 400:
                resp.raise_for_status()
                return resp.json()
            error: requests.RequestException = _failure(host, status, resp)
            transient, wait = status == 429 or status >= 500, _retry_after(resp)
        except (requests.ConnectionError, requests.Timeout) as exc:
            error, transient = type(exc)(safe_error(exc)), True
        except requests.RequestException as exc:
            error, transient = type(exc)(safe_error(exc), response=exc.response), False
        delay = min(MAX_DELAY_S, max(wait, BASE_DELAY_S * 2 ** (attempt - 1) + random.uniform(0, 0.5)))
        if not transient or attempt == attempts or not _may_wait(host, delay):
            break
        time.sleep(delay)
    raise error from None


# ------------------------------------------------------------------------------------------------------ un seul téléchargement
@contextlib.contextmanager
def single_flight(key: str, timeout_s: float | None = None, folder: Path | None = None) -> Iterator[None]:
    """Un seul fil, tous processus confondus, télécharge `key` à la fois. Les autres attendent : à l'entrée du bloc ils relisent le cache, que
    le premier vient d'écrire. Au bout du délai on entre quand même : un téléchargement en double vaut mieux qu'un blocage."""
    folder = folder or paths.cache_dir() / "locks"
    lock = file_lock(folder / f"{re.sub(r'[^A-Za-z0-9._=-]', '_', key)}.lock", timeout_s=FLIGHT_TIMEOUT_S if timeout_s is None else timeout_s, poll_s=0.1)
    try:
        lock.__enter__()
    except (LockTimeout, OSError):
        yield
        return
    try:
        yield
    finally:
        lock.__exit__(None, None, None)
