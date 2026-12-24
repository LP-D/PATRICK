"""Exercices corrigés des cours (IM41) : réponse masquée au départ, et chaque chiffre d'un corrigé recalculé ici."""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import math
import re
import sqlite3
import sys
from pathlib import Path

import pytest
from scipy import stats

from patrick.knowledge import courses as C


def _source(slug: str) -> str:
    return (C.COURSES_DIR / C.get(slug).file).read_text(encoding="utf-8")


@pytest.mark.parametrize("slug, minimum", [("econometrie", 6), ("evenements-de-resultats", 8), ("lire-un-run", 6)])
def test_each_course_has_exercises_whose_answers_are_hidden(slug, minimum):
    html = C.load(slug).html
    answers = re.findall(r'<details class="kb-answer">.*?</details>', html, flags=re.DOTALL)
    assert len(answers) >= minimum
    visible = re.sub(r'<details class="kb-answer">.*?</details>', "", html, flags=re.DOTALL)
    assert "<em>Corrigé.</em>" not in visible and "<details open" not in html


def _fr(x: float, digits: int) -> str:
    return f"{x:.{digits}f}".replace(".", ",").replace("-", "−")


def test_the_numbers_of_the_econometrics_answers_are_right():
    text = _source("econometrie")
    parkinson = math.sqrt(math.log(102 / 99) ** 2 / (4 * math.log(2)))
    half_life = math.log(0.5) / math.log(0.08 + 0.90)
    long_run = math.sqrt(0.02 / (1 - 0.98))
    sigma2_next = 0.02 + 0.08 * 9 + 0.90 * 1.0
    five_ahead = 1.0 + 0.98 ** 4 * (sigma2_next - 1.0)
    n, x, p = 250, 6, 0.01
    pi = x / n
    lr = -2 * ((n - x) * math.log(1 - p) + x * math.log(p)) + 2 * ((n - x) * math.log(1 - pi) + x * math.log(pi))
    pval = stats.chi2.sf(lr, 1)
    ljung = 500 * 502 * 0.10 ** 2 / 499
    for value, digits in ((100 * math.log(105 / 100), 2), (100 * parkinson, 2), (half_life, 1), (long_run, 0), (sigma2_next, 2), (five_ahead, 2), (lr, 2),
                          (pval, 3), (ljung, 2)):
        assert _fr(value, digits) in text, (value, digits)


@pytest.fixture(scope="module")
def demo_run(tmp_path_factory):
    """Le run suivi par le cours « lire la page d'un run », tel que `patrick demo` le crée."""
    spec = importlib.util.spec_from_file_location("make_demo_db", Path(__file__).resolve().parents[2] / "scripts" / "make_demo_db.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    path = str(tmp_path_factory.mktemp("demo") / "patrick.db")
    module.build(path, dt.date(2026, 12, 23))
    with contextlib.closing(sqlite3.connect(path)) as conn:
        trial = conn.execute("SELECT trial_id FROM trial WHERE run_id = 'demo_AAPL_5'").fetchone()[0]
        folds = conn.execute("SELECT split, metric, value FROM fold_metric WHERE trial_id = ? ORDER BY split, metric, fold_index", (trial,)).fetchall()
        live = conn.execute("SELECT y_true, p_up FROM prediction WHERE trial_id = ? AND split = 'live' AND y_true IS NOT NULL", (trial,)).fetchall()
        n_runs = conn.execute("SELECT COUNT(*) FROM run WHERE run_id NOT LIKE '%_val'").fetchone()[0]
    return {"folds": folds, "live": live, "n_runs": n_runs}


def test_the_figures_of_the_run_course_are_those_of_the_demonstration_run(demo_run):
    from sklearn.metrics import balanced_accuracy_score, brier_score_loss, roc_auc_score

    text = _source("lire-un-run")
    values = {(s, m): [v for s2, m2, v in demo_run["folds"] if (s2, m2) == (s, m)] for s, m, _ in demo_run["folds"]}
    y, p = [int(a) for a, _ in demo_run["live"]], [b for _, b in demo_run["live"]]
    said = [int(b > 0.5) for b in p]

    def mean(x):
        return sum(x) / len(x)

    def row(name, chance, *x):
        return f"| {name} | {chance} | " + " | ".join(_fr(v, 3) for v in x) + " |"

    assert row("AUC de direction", "0,500", mean(values["test", "AUC_dir"]), values["holdout", "AUC_dir"][0], roc_auc_score(y, p)) in text
    assert row("Brier", "0,250", mean(values["test", "Brier_up"]), values["holdout", "Brier_up"][0], brier_score_loss(y, p)) in text
    assert "| AUC | " + " | ".join(_fr(v, 3) for v in values["test", "AUC_dir"]) + " |" in text
    right = sum(a == b for a, b in zip(y, said, strict=True))
    assert f"{len(y)} prédictions sont jugées et {right} sont justes : {_fr(100 * right / len(y), 1)} %" in text
    assert f"le cours a monté {sum(y)} fois, soit {_fr(100 * mean(y), 1)} %" in text
    assert f"elle vaut {_fr(100 * balanced_accuracy_score(y, said), 1)} %" in text and f"contient {demo_run['n_runs']} runs de ce type" in text


def test_the_numbers_of_the_run_course_answers_are_right():
    text = _source("lire-un-run")
    assert f"±{_fr(100 * math.sqrt(0.25 / 40), 1)} points" in text and round(100 * math.sqrt(0.25 / 8)) == 18
    assert f"= {_fr(30 / 32, 2)}" in text and f"= {_fr(100 * 0.5 ** 5, 1)} %" in text
    assert f"= {_fr(0.625 * 0.375 ** 2 + 0.375 * 0.625 ** 2, 3)}" in text and round(100 * (1 - 0.95 ** 20)) == 64
    assert math.isclose((0.49 + 0.50 + 0.50 + 0.51 + 0.70) / 5, 0.54)
    assert "synthétiques" in text[:600]                                       # le run de démonstration est présenté comme tel dès l'en-tête
