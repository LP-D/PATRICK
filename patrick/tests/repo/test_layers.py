"""PR7 : le calcul n'importe pas l'interface (`patrick.webapp`). Les exceptions restantes sont écrites ici, avec leur raison ; ne pas en ajouter."""
from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "patrick"
# Ceux qui lancent l'interface ou l'habillent.
FRONT = ("webapp", "desktop", "cli.py")

EXCEPTIONS = {
    # Le formulaire (`webapp/forms.py`) est aussi la traduction « configuration -> réglages lisibles » : à sortir de l'interface un jour.
    "audit/placebo.py": {"forms", "launch_batches", "run_manager"},
    "pipeline/hierarchical.py": {"forms"},
    "tracking/launch_advice.py": {"forms"},
    "tracking/retrain_advisor.py": {"forms"},
    # Met des entraînements en file comme le bouton de la page.
    "tracking/auto_retrain.py": {"launch_batches", "run_manager"},
    # Prépare les pages après la passe du jour : l'appel vers l'interface est le but.
    "live/refresh.py": {"cached_views", "predictions_snapshot"},
    # Relit les définitions du glossaire des pages.
    "knowledge/dictionary.py": {"glossary", "i18n"},
    # Lit les cours par l'ancien nom : `patrick.data.symbol_history` suffit (lot « fonds »).
    "fund/regime.py": {"market_data"},
}


def _front_imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module == "patrick":
            found |= {"(paquet entier)" for a in node.names if a.name == "webapp"}
        elif isinstance(node, ast.ImportFrom) and node.module == "patrick.webapp":
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("patrick.webapp."):
            found.add((node.module or "").split(".")[2])
        elif isinstance(node, ast.Import):
            found |= {(a.name.split(".") + ["(paquet entier)"])[2] for a in node.names if a.name.startswith("patrick.webapp")}
    return found


def test_the_computation_does_not_import_the_interface():
    seen = {}
    for path in PACKAGE.rglob("*.py"):
        rel = path.relative_to(PACKAGE).as_posix()
        if not rel.startswith(FRONT) and (extra := _front_imports(path) - EXCEPTIONS.get(rel, set())):
            seen[rel] = sorted(extra)
    assert not seen, f"ces modules importent l'interface : {seen}. Mets ce qu'ils y cherchent dans un paquet de calcul."


def test_the_exceptions_still_exist():
    gone = {rel: names for rel, names in EXCEPTIONS.items() if rel != "fund/regime.py" and names - _front_imports(PACKAGE / rel)}
    assert not gone, f"exceptions devenues inutiles, à retirer de la liste : {gone}"


def test_the_former_name_is_the_same_module():
    from patrick.data import symbol_history
    from patrick.webapp import market_data

    assert market_data is symbol_history
