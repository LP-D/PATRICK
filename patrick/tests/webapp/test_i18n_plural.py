"""Accord en nombre des textes traduits (`webapp/i18n/plural.py` côté serveur, `static/plural.js` côté navigateur) : « {n} run(s) »
s'écrit « 1 run » ou « 5 runs », jamais « 5 run(s) » à l'écran."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from patrick.webapp.i18n.core import STRINGS, translator
from patrick.webapp.i18n.plural import agree

JS_DIR = Path(__file__).resolve().parents[1] / "js"


@pytest.mark.parametrize(("template", "values", "lang", "expected"), [
    ("{n} run(s)", {"n": 5}, "fr", "{n} runs"),
    ("{n} run(s)", {"n": 1}, "fr", "{n} run"),
    ("{n} échec(s)", {"n": 0}, "fr", "{n} échec"),               # zéro : singulier en français, pluriel en anglais
    ("{n} failure(s)", {"n": 0}, "en", "{n} failures"),
    ("{n} an(s)", {"n": 1.5}, "fr", "{n} an"),
    ("{n} signal(aux) arrivé(s)", {"n": 3}, "fr", "{n} signaux arrivés"),
    ("{n} signal(aux) arrivé(s)", {"n": 1}, "fr", "{n} signal arrivé"),
    ("{n} entry(ies) · {g} categor(ies)", {"n": 2, "g": 1}, "en", "{n} entries · {g} category"),
    ("{n} modèle(s) ne (sait|savent) plus", {"n": 1}, "fr", "{n} modèle ne sait plus"),
    ("{n} modèle(s) ne (sait|savent) plus", {"n": 4}, "fr", "{n} modèles ne savent plus"),
    ("{n} cible(s) · {never} jamais lancée(s)", {"n": 20, "never": 1}, "fr", "{n} cibles · {never} jamais lancée"),
    ("{n:,} essai(s)", {"n": 1001}, "fr", "{n:,} essais"),
    ("{n} essai(s)", {"n": "1 001"}, "fr", "{n} essais"),         # nombre déjà mis en forme
])
def test_agree_follows_the_numeric_variable(template, values, lang, expected):
    assert agree(template, values, lang) == expected


def test_a_name_that_contains_digits_never_decides_the_number():
    # « OJ=F (1) » et « S&P 500 » ne sont pas des quantités : l'accord suit `n`, la dernière variable numérique.
    assert agree("{n} modèle(s) : {s} a disparu, (le|les) relancer", {"n": 1, "s": "OJ=F (1)"}, "fr").endswith("le relancer")
    assert agree("S&P 500 : {n} séance(s)", {"n": 1}, "fr") == "S&P 500 : {n} séance"


def test_without_a_number_the_text_is_left_alone():
    assert agree("{s} run(s)", {"s": "abc"}, "fr") == "{s} run(s)"
    assert agree("f(x) = P(s)", {"n": 3}, "fr") == "f(x) = P(s)"


def test_the_translator_applies_the_agreement():
    t = translator("fr")
    assert t("home_suspect", n=1) == "1 run affiche un score impossible (fuite de données) : il ne sert plus de référence."
    assert t("home_suspect", n=5) == "5 runs affichent un score impossible (fuite de données) : ils ne servent plus de référence."


def test_every_choice_marker_has_a_number_to_follow():
    """Un « (sait|savent) » sans variable s'afficherait tel quel."""
    import re
    for key, entry in STRINGS.items():
        for lang, text in entry.items():
            first = re.search(r"\([^()|{}]*\|[^()|{}]*\)", text)
            assert not first or re.search(r"\{\w+", text[:first.start()]), (key, lang)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
def test_the_browser_follows_the_same_rule():
    done = subprocess.run(["node", str(JS_DIR / "plural.test.js")], capture_output=True, text=True, timeout=60, check=False, encoding="utf-8")
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"


def test_every_accorded_text_is_given_a_number_first():
    """Sans variable avant lui, « (s) » resterait tel quel à l'écran."""
    from patrick.webapp.i18n.core import STRINGS

    token = re.compile(r"\w\((?:s|es|x|aux|ies)\)|\([^()|{}<>]+\|[^()|{}<>]+\)")
    orphans = [(key, lang) for key, entry in STRINGS.items() for lang, text in entry.items()
               if (m := token.search(text)) and "{" not in text[:m.start()]]
    assert orphans == []


def test_every_script_that_fills_a_text_agrees_it():
    """Un script qui a sa propre fonction de remplacement passe par `PatrickPlural`."""
    from patrick.webapp.i18n.core import STRINGS

    accorded = [k for k, e in STRINGS.items() if any(re.search(r"\w\((?:s|es|x|aux|ies)\)|\([^()|{}<>]+\|[^()|{}<>]+\)", t) for t in e.values())]
    shared = re.compile(r"PK\.T\b|C\.fmtStr\b|window\.PatrickPlural|PatrickKit\.fill\b|\bt = c\.t\b")   # boîtes communes : analysis_kit.js, charts.js, page_kit.js ; `t` prêté aux *_results.js
    missing = [f.name for f in sorted((JS_DIR.parents[1] / "patrick" / "webapp" / "static").glob("*.js"))
               if any(re.search(rf"[\"'.]{re.escape(k)}\b", text := f.read_text(encoding="utf-8")) for k in accorded) and not shared.search(text)]
    assert missing == []
