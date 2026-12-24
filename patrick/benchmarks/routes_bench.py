"""RA20 : durée des neuf routes à données (P50, P95), et ce qui la compose, sur une COPIE de la base.

    python benchmarks/routes_bench.py --db D:/copie/patrick.db [--repeat 30] [--json sortie.json]

Chaque route est appelée une fois à froid (premier appel du processus) puis `--repeat` fois. La décomposition vient de l'en-tête `Server-Timing`
(`core/request_timing.py`) : base, rendu, calcul. Les vues gardées sur disque sont lues dans `views/`, à côté de la copie, et jamais recalculées
pendant la mesure : on mesure ce que la page attend, pas le recalcul de fond. Tous les dossiers `PATRICK_*` sont isolés à côté de la copie, et la
vraie base est refusée."""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_FOLDERS = {"DATA_ROOT": "data", "CACHE_ROOT": "cache", "FEATURE_CACHE_ROOT": "feature_cache", "FEATURE_CACHE_SHARED_ROOT": "shared",
            "STORE_ROOT": "store", "SERIES_ROOT": "series", "SETTINGS_PATH": "settings.json", "SHORTCUTS_ROOT": "shortcuts",
            "ARTIFACT_BASE": "artifacts"}
_SWITCHES = {"LIVE_REFRESH": "0", "NO_AUTO_WORKER": "1", "INSTRUMENT_LOOKUP": "0", "ADVICE_PREWARM": "0", "AUTO_UPDATE": "0", "PAGE_REFRESH": "0"}


def isolate(db: Path) -> None:
    """Toutes les variables `PATRICK_*` vers le dossier de la copie ; refuse la vraie base."""
    sys.path.insert(0, str(ROOT))
    from patrick.core import paths

    real = Path(paths.db_path())
    if not db.exists():
        raise SystemExit(f"Base introuvable : {db}")
    if real.exists() and real.samefile(db):
        raise SystemExit("C'est la vraie base : mesure une copie.")
    for name in [n for n in os.environ if n.startswith("PATRICK_")]:
        del os.environ[name]
    os.environ["PATRICK_DB_PATH"] = str(db)
    for name, leaf in _FOLDERS.items():
        os.environ[f"PATRICK_{name}"] = str(db.parent / leaf)
    (db.parent / "data").mkdir(exist_ok=True)
    os.environ.update({f"PATRICK_{k}": v for k, v in _SWITCHES.items()})


def routes(conn) -> dict[str, str]:
    """Les neuf routes, sur le champion le plus récent de la copie."""
    target, run_id = conn.execute("SELECT c.target, c.run_id FROM champion c JOIN run r ON r.run_id = c.run_id "
                                  "WHERE r.target NOT LIKE '%\\_\\_%' ESCAPE '\\' ORDER BY r.finished_at DESC LIMIT 1").fetchone()
    return {"accueil": "/fragments/home", "prédictions": "/fragments/predictions", "historique": "/runs", "classement": "/runs?family=ml&ordre=best",
            "détail d'un run": f"/runs/{run_id}/detail", "fiche d'un actif": f"/targets/{target}", "fonds": "/fragments/fund-overview",
            "résultat réel": "/reel", "qualité des données": "/data-quality"}


def percentile(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, round(q * (len(values) - 1)))]


def measure(client, url: str, repeat: int, budget_s: float) -> dict:
    samples, parts, answer = [], [], None
    started = time.perf_counter()
    for i in range(repeat + 1):
        t0 = time.perf_counter()
        answer = client.get(url)
        samples.append(1000 * (time.perf_counter() - t0))
        parts.append({k: float(v) for k, v in re.findall(r"(\w+);dur=([\d.]+)", answer.headers.get("server-timing", ""))})
        if i >= 5 and time.perf_counter() - started > budget_s:
            break
    warm, warm_parts = samples[1:], parts[1:]
    return {"status": answer.status_code, "ko": len(answer.content) // 1024, "n": len(warm), "froid": samples[0], "p50": statistics.median(warm),
            "p95": percentile(warm, 0.95), "froid_base": parts[0].get("db", 0.0),
            **{k: statistics.median(p.get(k, 0.0) for p in warm_parts) for k in ("db", "render", "calc")}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=30)
    parser.add_argument("--budget", type=float, default=20.0, help="secondes au plus par route (au moins 5 mesures)")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    isolate(args.db.resolve())

    from fastapi.testclient import TestClient

    from patrick.tracking import db as trackdb
    from patrick.webapp import view_cache
    from patrick.webapp.app import app

    view_cache.CachedView.get = lambda self, key=None, db_path=None, *_a, **_k: self.load(key, db_path)      # la copie affichée, sans attente
    view_cache.CachedView.request_refresh = lambda *_a, **_k: False
    conn = trackdb.connect()
    todo = routes(conn)
    conn.close()
    client = TestClient(app, base_url="http://localhost")               # sans `with` : les tâches de fond du démarrage ne partent pas
    client.get("/healthz")
    out = {}
    print("| Route | Froid | P50 | P95 | dont base | rendu | calcul | Taille |\n|---|---|---|---|---|---|---|---|")
    for name, url in todo.items():
        r = out[name] = measure(client, url, args.repeat, args.budget)
        note = "" if r["status"] == 200 else f" (HTTP {r['status']})"
        print(f"| {name}{note} | {r['froid']:.0f} ms | {r['p50']:.0f} ms | {r['p95']:.0f} ms | {r['db']:.0f} ms | {r['render']:.0f} ms | "
              f"{r['calc']:.0f} ms | {r['ko']} Ko |", flush=True)
    if args.json:
        args.json.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
