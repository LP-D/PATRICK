"""Bibliothèque de stratégies (IM13), univers daté (IM14), premiers résultats (RA7) et étude identique resservie (RA8)."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd
import pytest

from patrick.strategylab import data, jobs, library, service, universe


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path))


def _frame(seed: int, start="2010-01-01", end="2016-12-30") -> pd.DataFrame:
    idx = pd.bdate_range(start, end)
    close = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0.0003, 0.01, len(idx))))
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": np.nan}, index=idx)


def _book(symbols=("AAA", "BBB", "CCC")) -> data.PriceBook:
    return data.PriceBook({s: _frame(i) for i, s in enumerate(symbols)}, allow_yahoo=False)


SPEC = {"name": "Essai", "symbols": ["AAA", "BBB"], "start": "2012-01-02", "end": "2016-12-30", "template": "sma_cross", "robustness": {"random": False, "bootstrap": False}}


# ------------------------------------------------------------------ IM13
def test_library_keeps_every_version_and_ignores_an_unchanged_one():
    first = library.save("Ma règle", SPEC, note="départ")
    assert first["v"] == 1 and first["added"]
    assert library.save("ma RÈGLE", {**SPEC, "name": "autre nom"}) == {"id": first["id"], "v": 1, "added": False}
    second = library.save("Ma règle", {**SPEC, "start": "2013-01-01"}, run_id="abc")
    assert second == {"id": first["id"], "v": 2, "added": True}
    rows = library.listing()
    assert len(rows) == 1 and [v["v"] for v in rows[0]["versions"]] == [1, 2] and "spec" not in rows[0]["versions"][0]
    assert library.load(first["id"])["spec"]["start"] == "2013-01-01" and library.load(first["id"], 1)["spec"]["start"] == "2012-01-02"
    assert library.load(first["id"], 9) is None and library.load("inconnu") is None
    library.delete(first["id"])
    assert library.listing() == []


def test_library_refuses_what_could_not_run_and_never_overwrites_an_unreadable_file():
    with pytest.raises(service.StudyError):
        library.save("  ", SPEC)
    with pytest.raises(service.StudyError):
        library.save("X", {**SPEC, "costs": {"commission": 50}})
    path = library.library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{abîmé", encoding="utf-8")
    with pytest.raises(service.StudyError):
        library.save("X", SPEC)
    assert path.read_text(encoding="utf-8") == "{abîmé"


def test_an_unchanged_version_only_gains_the_study_that_shows_its_result():
    library.save("X", SPEC)
    assert not library.save("X", service.normalise(SPEC), run_id="abc")["added"]
    assert library.listing()[0]["versions"] == [{**library.listing()[0]["versions"][0], "v": 1, "run_id": "abc"}]


# ------------------------------------------------------------------ AF14
def test_compared_studies_share_their_dates_and_show_what_differs():
    a = service.run({**SPEC, "template": "buy_hold", "name": "A"}, _book())
    b = service.run({**SPEC, "template": "buy_hold", "name": "B", "start": "2014-01-02", "costs": {"commission": 0.3}}, _book())
    out = library.compare([a, b])
    assert out["start"] == "2014-01-02" and out["end"] == a["period"]["end"] and [r["values"][0] for r in out["rows"]] == [100, 100]
    assert {d["key"] for d in out["differences"]} == {"start", "costs.commission"}
    # base 100 à la première clôture : la comparaison laisse de côté les frais d'entrée, que le résumé de l'étude compte (CO1)
    entry = b["series"]["equity"][0] / b["spec"]["capital"]
    assert entry < 1 and (1 + out["rows"][1]["cagr"]) * entry ** (1 / b["summary"]["years"]) == pytest.approx(1 + b["summary"]["cagr"], rel=1e-9)
    # une étude courte et la même étude longue, sans frais : même courbe sur les dates communes
    free = {"commission": 0, "min_fee": 0, "slippage": 0, "cash_rate": 0}
    one = {**SPEC, "symbols": ["AAA"], "template": "buy_hold", "costs": free}
    long, short = service.run(one, _book()), service.run({**one, "start": "2014-01-02"}, _book())
    both = library.compare([long, short])["rows"]
    assert both[0]["total_return"] == pytest.approx(both[1]["total_return"], abs=2e-3) and both[0]["max_dd"] == pytest.approx(both[1]["max_dd"], abs=2e-3)
    with pytest.raises(service.StudyError):
        library.compare([a])
    with pytest.raises(service.StudyError):
        library.compare([a] * 4)


# ------------------------------------------------------------------ IM14
CSV = "Symbole;Entrée;Sortie\nAAA;;30/06/2014\nBBB;01/07/2014;\nDEAD;02/01/2012;31/12/2013\n"


def test_members_file_is_read_and_a_bad_date_is_refused():
    rows = universe.parse_file("indice.csv", CSV.encode())
    assert rows == [{"symbol": "AAA", "start": "1900-01-01", "end": "2014-06-30"}, {"symbol": "BBB", "start": "2014-07-01", "end": None},
                    {"symbol": "DEAD", "start": "2012-01-02", "end": "2013-12-31"}]
    with pytest.raises(data.DataError, match="illisible"):
        universe.parse_file("indice.csv", CSV.replace("31/12/2013", "bientôt").encode())
    with pytest.raises(data.DataError, match="introuvables"):
        universe.parse_file("indice.csv", b"a;b\n1;2\n")
    with pytest.raises(data.DataError, match="avant d'entrer"):
        universe.clean([{"symbol": "A", "start": "2014-01-01", "end": "2013-01-01"}])


@pytest.mark.parametrize("template", ["buy_hold", "sma_cross"])
def test_nothing_is_held_outside_its_membership(template):
    rows = universe.parse_file("indice.csv", CSV.encode())
    res = service.run({**SPEC, "template": template, "membership": rows}, _book())
    held = {t["symbol"]: [] for t in res["trades"]}
    for t in res["trades"]:
        held[t["symbol"]].append(t)
    assert held["AAA"] and held["BBB"]
    assert all(t["entry"] <= "2014-07-01" and t["exit"] <= "2014-07-02" for t in held["AAA"]) and all(t["entry"] > "2014-07-01" for t in held["BBB"])
    if template == "buy_hold":
        assert held["AAA"][0]["reason"] == "sortie de l'univers"
        assert res["summary"]["cagr"] == pytest.approx(service.run({**SPEC, "template": template, "membership": rows, "benchmark": "__EQUAL__"}, _book())["benchmark"]["metrics"]["cagr"], abs=0.01)
    c = res["composition"]
    assert c["not_requested"] == ["DEAD"] and c["without_prices"] == [] and c["members"] == 3 and 0.2 < c["uncovered"] < 0.35


def test_a_requested_member_without_prices_is_told_apart_from_one_left_out():
    rows = universe.parse_file("indice.csv", CSV.encode())
    c = service.run({**SPEC, "symbols": ["AAA", "BBB", "DEAD"], "membership": rows}, _book())["composition"]
    assert c["without_prices"] == ["DEAD"] and c["not_requested"] == []


def test_membership_of_all_dates_changes_nothing_and_a_foreign_one_is_refused():
    plain = service.run(SPEC, _book())
    always = service.run({**SPEC, "membership": [{"symbol": "AAA"}, {"symbol": "BBB"}]}, _book())
    assert always["summary"] == plain["summary"] and always["composition"]["uncovered"] == 0 and plain["composition"] is None
    with pytest.raises((data.DataError, service.StudyError)):
        service.run({**SPEC, "membership": [{"symbol": "ZZZ"}]}, _book())


# ------------------------------------------------------------------ RA7 et RA8
def _wait(job):
    for _ in range(400):
        if job.status != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("l'étude ne se termine pas")


def _start(spec, book=None, slow=0.0):
    def runner(progress):
        def say(f, message):
            progress(f, message)
            if message == "Robustesse":
                time.sleep(slow)
        return service.run(spec, book or _book(), say, partial=jobs.publish, known=jobs.find)
    return jobs.start(runner)


def test_first_results_are_readable_before_robustness_and_never_saved():
    job = _start(SPEC, slow=1.5)
    for _ in range(300):
        if job.partial:
            break
        time.sleep(0.02)
    early = jobs.partial_result(job.id)
    assert early["partial"] and early["verdict"] is None and early["robustness"] is None and early["summary"]["sharpe"] is not None and jobs.list_runs() == []
    _wait(job)
    final = jobs.load_run(job.run_id)
    assert jobs.partial_result(job.id) is None and "partial" not in final and final["verdict"]["state"]
    assert all(final[k] == early[k] for k in ("summary", "decomposition", "regimes", "excursions", "trades"))


def test_an_identical_study_is_served_again_and_any_difference_recomputes():
    first = _wait(_start(SPEC))
    again = _wait(_start({**SPEC, "name": "Même étude"}))
    assert again.reused and again.run_id == first.run_id and len(jobs.list_runs()) == 1
    assert not first.reused
    other_cost = _wait(_start({**SPEC, "costs": {"commission": 0.2}}))
    book = _book()
    book.uploaded["AAA"].iloc[-1, book.uploaded["AAA"].columns.get_loc("close")] *= 1.001
    other_price = _wait(_start(SPEC, book))
    assert not other_cost.reused and not other_price.reused and len({first.run_id, other_cost.run_id, other_price.run_id}) == 3
    # Yahoo : deux téléchargements diffèrent d'environ un millionième ; c'est la même étude
    noisy = _book()
    rng = np.random.default_rng(0)
    for frame in noisy.uploaded.values():
        frame[["open", "high", "low", "close"]] *= 1 + rng.uniform(-1.5e-6, 1.5e-6, (len(frame), 4))
    assert _wait(_start(SPEC, noisy)).run_id == first.run_id
    one_bar = _book()
    one_bar.uploaded["AAA"].iloc[700, one_bar.uploaded["AAA"].columns.get_loc("close")] *= 1.0003
    assert not _wait(_start(SPEC, one_bar)).reused
    jobs.delete_run(first.run_id)
    assert not _wait(_start(SPEC)).reused
