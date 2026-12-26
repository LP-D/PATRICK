"""`patrick demo` : base synthétique, dossiers à part et port libre, pour ouvrir l'interface sans approcher les vraies données (EF5)."""
from __future__ import annotations

import datetime as dt
import importlib.util
import socket
import sqlite3
import sys
from pathlib import Path

from patrick.core import paths

DEFAULT_PORT = 8765
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_demo_db.py"


class DemoRefused(RuntimeError):
    """La démonstration ne peut pas s'ouvrir là (message destiné à l'utilisateur)."""


def environment(root: Path) -> dict[str, str]:
    """Toutes les variables d'emplacement, même celles que rien n'a réglées : une seule héritée du vrai PATRICK mélangerait les deux."""
    folders = {"DATA_ROOT": "data", "CACHE_ROOT": "cache", "FEATURE_CACHE_ROOT": "feature_cache", "FEATURE_CACHE_SHARED_ROOT": "shared",
               "STORE_ROOT": "store", "ARTIFACT_BASE": "data", "SHORTCUTS_ROOT": "shortcuts", "SETTINGS_PATH": "settings.json"}
    return {"PATRICK_DB_PATH": str(root / "patrick.db"), **{f"PATRICK_{name}": str(root / folder) for name, folder in folders.items()},
            "PATRICK_LIVE_REFRESH": "0", "PATRICK_NO_AUTO_WORKER": "1", "PATRICK_AUTO_UPDATE": "0", "PATRICK_INSTRUMENT_LOOKUP": "0",
            "PATRICK_ADVICE_PREWARM": "0", "AMPLITUDE_API_KEY": ""}


def _is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def free_port(wanted: int | None = None) -> int:
    """`wanted` s'il est libre, refus sinon ; sans demande, 8765 ou un port libre donné par le système."""
    if wanted is not None:
        if not _is_free(wanted):
            raise DemoRefused(f"Le port {wanted} est déjà pris : choisis-en un autre, ou enlève --port pour en prendre un libre.")
        return wanted
    if _is_free(DEFAULT_PORT):
        return DEFAULT_PORT
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _is_demo(db: Path) -> bool:
    """Lecture seule : ouvrir une vraie base normalement lui appliquerait les migrations de cette version."""
    try:
        conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            return conn.execute("SELECT 1 FROM snapshot WHERE snapshot_id = 'demo_snapshot'").fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def prepare(root: Path) -> Path:
    """Crée les dossiers et la base si elle manque ; refuse le dossier des vraies données et toute base qui n'est pas de démonstration."""
    db = root / "patrick.db"
    if root.resolve() in (paths.home_dir().resolve(), (Path.home() / ".patrick").resolve()) or (db.exists() and not _is_demo(db)):
        raise DemoRefused(f"{root} contient de vraies données : la démonstration ne s'y ouvre pas. Choisis un autre dossier.")
    for name in ("data", "shared"):
        (root / name).mkdir(parents=True, exist_ok=True)
    if not db.exists():
        spec = importlib.util.spec_from_file_location("make_demo_db", SCRIPT)
        if spec is None or spec.loader is None:
            raise DemoRefused(f"{SCRIPT} est introuvable : `patrick demo` demande une installation depuis le dépôt.")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        module.build(str(db), dt.date.today())  # noqa: DTZ011 -- date locale, comme la base de démonstration
    return db
