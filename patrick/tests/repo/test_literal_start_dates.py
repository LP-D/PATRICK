"""C42 (200 idées) : une date de début LITTÉRALE dans un test qui passe par l'ingestion casse dès que la règle d'historique minimum
(`data/ingest.py`, `D.DEFAULT_MIN_HISTORY_YEARS`) la dépasse : quatre fois la même famille d'échecs (KNOWN_ISSUES, points 1, 2, 4
et 6). Les nouveaux tests prennent `tests/conftest.py::OLD_ENOUGH_START` (aujourd'hui − 30 ans). Cliquet : les occurrences
existantes sont figées par fichier, le compte ne peut que baisser."""
from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
LITERAL_START = re.compile(r"""start_date["']?\s*[:=]\s*["'](19|20)\d{2}""")
USES_INGEST = re.compile(r"\bingest\(|ingest\.ingest|_ingest\(|run_pipeline\(")

FROZEN = {
    "data/test_data_quality.py": 1,
    "data/test_quality_gates_calendars.py": 1,
    "data/test_quality_window.py": 1,
    "data/test_target_freshness.py": 2,
    "data/test_target_frozen.py": 2,
    "features/test_guida_scan_cost.py": 1,
    "live/test_alpha_live.py": 3,
    "live/test_explain.py": 1,
    "live/test_predict_live.py": 2,
    "models/test_deep_pipeline.py": 1,
    "models/test_feature_stability.py": 1,
    "models/test_smote_vs_class_weight.py": 1,
    "models/test_stacking.py": 1,
    "models/test_uniqueness.py": 1,
    "null_world_support.py": 1,
    "pipeline/test_alpha_pipeline.py": 1,
    "pipeline/test_champion_duel_pipeline.py": 1,
    "pipeline/test_pipeline_smoke.py": 1,
    "pipeline/test_resume_snapshot_replay.py": 1,
    "pipeline/test_run_pipeline_golden.py": 1,
    "pipeline/test_scan_checkpoint.py": 1,
    "pipeline/test_value_pipeline.py": 1,
    "rl/test_rl_run.py": 1,
    "system/test_worker.py": 1,
    "tracking/test_phase_timing_log.py": 1,
    "tracking/test_report.py": 1,
    "validation/test_drift_psi_infrastructure.py": 1,
    "validation/test_fdr_integration.py": 1,
    "webapp/test_webapp_smoke.py": 1,
}


def _counts() -> dict[str, int]:
    out = {}
    for path in TESTS.rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if path.name == Path(__file__).name or not USES_INGEST.search(text):
            continue
        n = len(LITERAL_START.findall(text))
        if n:
            out[path.relative_to(TESTS).as_posix()] = n
    return out


def test_no_new_literal_start_date_in_tests_that_ingest():
    grown = {f: n for f, n in _counts().items() if n > FROZEN.get(f, 0)}
    assert not grown, (f"date de début littérale ajoutée dans un test qui passe par l'ingestion : {grown}. "
                       "Utiliser `from conftest import OLD_ENOUGH_START` (aujourd'hui − 30 ans).")
