"""A15 : verrou des dépendances de l'appli (Windows, Python 3.12) — tenu en phase avec le pyproject et appliqué là où il vaut."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

from patrick.desktop import update

PROJECT = Path(__file__).resolve().parents[2]
LOCK = PROJECT / update.WINDOWS_LOCK


def _name(requirement: str) -> str:
    return re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def test_lock_pins_every_runtime_and_web_dependency():
    meta = tomllib.loads((PROJECT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    pinned = {_name(line) for line in LOCK.read_text(encoding="utf-8").splitlines() if "==" in line and not line.startswith("#")}
    wanted = {_name(r) for r in meta["dependencies"] + meta["optional-dependencies"]["web"]}
    assert wanted - pinned == set()


def test_lock_header_matches_the_regen_workflow():
    header = LOCK.read_text(encoding="utf-8").splitlines()[1].removeprefix("#").strip()
    workflow = (PROJECT.parent / ".github" / "workflows" / "constraints-regen.yml").read_text(encoding="utf-8")
    command = " ".join(re.sub(r"\\\s*\n\s*", " ", workflow).split())
    assert header.replace(" $args", "") in command


def test_lock_is_applied_only_on_windows_with_python_312(tmp_path):
    (tmp_path / update.WINDOWS_LOCK).write_text("x==1\n", encoding="utf-8")
    assert update.pip_install_args(tmp_path, (3, 12), "win32")[-2:] == ["-c", update.WINDOWS_LOCK]
    assert "-c" not in update.pip_install_args(tmp_path, (3, 13), "win32")
    assert "-c" not in update.pip_install_args(tmp_path, (3, 12), "linux")
    assert "-c" not in update.pip_install_args(tmp_path / "missing", (3, 12), "win32")
