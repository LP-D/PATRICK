"""Hook PostToolUse de Claude Code (`.claude/settings.json`) : Ruff sur le fichier Python qui vient d'être modifié.

Muet quand tout va bien. En cas de violation, sort avec le code 2 : l'agent reçoit la liste et corrige aussitôt, sans attendre la CI.
Ne corrige rien lui-même et ne bloque jamais faute d'outil (Ruff absent, entrée illisible, fichier hors du dépôt).
F401 est laissé à `ruff check .` : un import est souvent ajouté juste avant le code qui l'utilise. RUF100 l'est aussi, car sans F401 il
signalerait à tort les `noqa: F401`.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parent
MAX_LINES = 20


def _ruff() -> str | None:
    for candidate in (PACKAGE_ROOT / ".venv/Scripts/ruff.exe", PACKAGE_ROOT / ".venv/bin/ruff"):
        if candidate.exists():
            return str(candidate)
    return shutil.which("ruff")


def main() -> int:
    try:
        path = Path(json.loads(sys.stdin.buffer.read())["tool_input"]["file_path"]).resolve()
    except (ValueError, KeyError, TypeError):
        return 0
    ruff = _ruff()
    if ruff is None or path.suffix != ".py" or not path.is_file() or not path.is_relative_to(REPO_ROOT):
        return 0
    try:
        out = subprocess.run(
            [ruff, "check", "--quiet", "--force-exclude", "--output-format", "concise", "--extend-ignore", "F401,RUF100", str(path)],
            cwd=PACKAGE_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0
    if out.returncode != 1:
        return 0
    lines = out.stdout.strip().splitlines()
    print("\n".join(lines[:MAX_LINES]), file=sys.stderr)
    if len(lines) > MAX_LINES:
        print(f"... et {len(lines) - MAX_LINES} autres violations", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
