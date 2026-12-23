"""Exercices corrigés des cours (IM41) : réponse masquée au départ, et chaque chiffre d'un corrigé recalculé ici."""
from __future__ import annotations

import math
import re

import pytest
from scipy import stats

from patrick.knowledge import courses as C


def _source(slug: str) -> str:
    return (C.COURSES_DIR / C.get(slug).file).read_text(encoding="utf-8")


@pytest.mark.parametrize("slug, minimum", [("econometrie", 6), ("evenements-de-resultats", 8)])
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
