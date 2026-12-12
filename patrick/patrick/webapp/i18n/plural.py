"""Accord en nombre des textes traduits, avant leur mise en forme.

Trois écritures dans les chaînes (`i18n/*.py`), résolues selon la dernière variable NUMÉRIQUE qui les précède :

- `{n} run(s)`, `{n} signal(aux)`, `{n} entry(ies)` : terminaison du pluriel ;
- `{n} modèle(s) ne (sait|savent) plus` : singulier | pluriel, pour un verbe, un article ou un possessif.

Une variable texte (« OJ=F (1) », une date) ne décide jamais. Français : pluriel à partir de 2 ; anglais : tout sauf 1.
`static/plural.js` applique la même règle aux textes composés dans le navigateur ; les deux partagent les cas de
`tests/webapp/test_i18n_plural.py` et `tests/js/plural.test.js`.
"""
from __future__ import annotations

import re

_TOKEN = re.compile(r"\{(\w+)[^{}]*\}|([^\W\d_]{2,})\((s|es|x|aux|ies)\)|\(([^()|{}]*)\|([^()|{}]*)\)")


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = re.sub(r"(?<=\d)[   ](?=\d{3}(?!\d))", "", value.strip())
        if not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", value):
            return None
        value = value.replace(",", ".")
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _inflect(word: str, ending: str, plural: bool) -> str:
    if ending == "aux":                                   # signal(aux) -> signal / signaux
        return word[:-2] + "aux" if plural and word.endswith("al") else word
    if ending == "ies":                                   # entry(ies), categor(ies) -> entry / entries, category / categories
        stem = word[:-1] if word.endswith("y") else word
        return stem + ("ies" if plural else "y")
    return word + ending if plural else word


def agree(template: str, values: dict, lang: str) -> str:
    """Le gabarit accordé, variables `{…}` intactes. Sans variable numérique avant elle, une marque reste telle quelle."""
    if "(" not in template or not values:
        return template
    count: float | None = None

    def resolve(m: re.Match) -> str:
        nonlocal count
        if m.group(1):
            number = _number(values.get(m.group(1)))
            count = number if number is not None else count
            return m.group(0)
        if count is None:
            return m.group(0)
        plural = abs(count) >= 2 if lang == "fr" else abs(count) != 1
        if m.group(2):
            return _inflect(m.group(2), m.group(3), plural)
        return m.group(5) if plural else m.group(4)

    return _TOKEN.sub(resolve, template)
