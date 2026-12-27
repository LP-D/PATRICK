"""Client Python léger de l'API JSON de PATRICK, pour les notebooks (I43 des 200 idées, 2026-12-11).

Relit runs, essais, prédictions, sections d'analyse et hypothèses sans SQL direct, depuis l'interface qui tourne
(`patrick serve`, port 8000 par défaut ; l'application de bureau aussi) :

    from patrick.client import PatrickClient
    pc = PatrickClient()                         # http://127.0.0.1:8000
    runs = pc.runs(target="^GSPC", horizon=5)    # DataFrame
    preds = pc.predictions(runs.run_id[0])       # DataFrame (export CSV de la page d'un run)
    pc.analysis(runs.run_id[0], "calibration")   # dict, même JSON que la page

Lecture seule : le client n'appelle que des routes GET. `session` accepte tout objet doté d'une méthode `get(url, params=, timeout=)`
renvoyant une réponse de type `requests` (le `TestClient` de FastAPI en test).
"""
from __future__ import annotations

import io
import os

import pandas as pd

DEFAULT_URL = os.environ.get("PATRICK_URL", "http://127.0.0.1:8000")


class PatrickClient:
    def __init__(self, base_url: str = DEFAULT_URL, timeout: float = 120.0, session=None):
        if session is None:
            import requests
            session = requests.Session()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session

    def _get(self, path: str, **params):
        resp = self.session.get(self.base_url + path, params={k: v for k, v in params.items() if v is not None}, timeout=self.timeout)
        resp.raise_for_status()
        return resp

    def json(self, path: str, **params):
        """Le JSON d'une route GET."""
        return self._get(path, **params).json()

    def runs(self, target: str | None = None, horizon: int | None = None, status: str | None = None, limit: int = 200) -> pd.DataFrame:
        return pd.DataFrame(self._get("/api/runs", target=target, horizon=horizon, status=status, limit=limit).json())

    def trials(self, run_id: str) -> pd.DataFrame:
        return pd.DataFrame(self._get(f"/api/runs/{run_id}/trials").json()["trials"])

    def predictions(self, run_id: str, trial: int | None = None) -> pd.DataFrame:
        return pd.read_csv(io.StringIO(self._get(f"/api/runs/{run_id}/export/predictions.csv", trial=trial).text))

    def equity(self, run_id: str) -> pd.DataFrame:
        return pd.read_csv(io.StringIO(self._get(f"/api/runs/{run_id}/export/equity.csv").text))

    def analysis(self, run_id: str, section: str, **params) -> dict:
        return self._get(f"/api/runs/{run_id}/analysis/{section}", **params).json()

    def hypotheses(self) -> pd.DataFrame:
        return pd.DataFrame(self._get("/api/hypotheses").json())
