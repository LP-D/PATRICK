"""Registre des essais de stratégies réuni entre deux PC (`sync/trials_share.py`, DN20) : deux dossiers isolés, aucune ligne perdue."""
from __future__ import annotations

import json
import threading

import pytest

from patrick.strategylab import trials
from patrick.sync import core, trials_share


@pytest.fixture
def pcs(tmp_path, monkeypatch):
    """`on("a")` : on est sur ce PC ; les deux partagent `tmp_path/partage`."""
    share = tmp_path / "partage"
    share.mkdir()

    def on(name):
        monkeypatch.setattr(trials, "path", lambda: tmp_path / name / "strategylab" / "trials.jsonl")
        return str(share), name
    return on


def _lines() -> list[str]:
    return [line for line in trials.path().read_text(encoding="utf-8").split("\n") if line]


def test_both_pcs_end_with_every_trial_and_their_own_lines_untouched(pcs):
    folder_a = pcs("a")
    trials.add(["SPY", "QQQ"], {"k1": 0.1, "commun": 0.5})
    own_a = trials.path().read_bytes()
    assert trials_share.exchange(*folder_a) == {"added": 0, "published": True}
    folder_b = pcs("b")
    trials.add(["SPY", "QQQ"], {"k2": 0.2, "commun": 0.7})
    own_b = trials.path().read_bytes()
    assert trials_share.exchange(*folder_b) == {"added": 1, "published": True}
    assert trials.path().read_bytes().startswith(own_b)
    assert trials.add(["SPY", "QQQ"], {}) == {"k1": 0.1, "k2": 0.2, "commun": 0.7}          # la mesure d'ici reste
    pcs("a")
    assert trials_share.exchange(*folder_a) == {"added": 1, "published": True}
    assert trials.path().read_bytes().startswith(own_a)
    assert trials.add(["SPY", "QQQ"], {}) == {"k1": 0.1, "k2": 0.2, "commun": 0.5}
    for where in (folder_a, folder_b, folder_a):                                            # plus rien à dire : pas de va-et-vient
        pcs(where[1])
        assert trials_share.exchange(*where) == {"added": 0, "published": False}


def test_a_cut_line_here_or_there_loses_nothing(pcs, tmp_path):
    folder = pcs("a")
    trials.add(["SPY"], {"k1": 0.1})
    with trials.path().open("a", encoding="utf-8") as f:
        f.write('{"key": "cou')                                                             # arrêt brutal
    good = json.dumps({"key": "k2", "sharpe": 0.2, "symbols": ["SPY"]})
    wrong = [json.dumps(r) for r in ({"key": "x"}, {"key": "y", "sharpe": None, "symbols": ["SPY"]}, {"key": "z", "sharpe": 1, "symbols": []}, [1])]
    other = tmp_path / "partage" / "strategylab-trials-b.jsonl"
    other.write_text("\n".join([*wrong, good, '{"key": "k3", "sha']), encoding="utf-8")      # recopie en cours
    assert trials_share.exchange(*folder)["added"] == 1
    assert trials.add(["SPY"], {"k4": 0.4}) == {"k1": 0.1, "k2": 0.2, "k4": 0.4}


def test_studies_running_during_the_exchange_keep_their_lines(pcs, tmp_path):
    folder = pcs("a")
    stop, n = threading.Event(), 150

    def study():
        for i in range(n):
            trials.add(["SPY"], {f"ici{i}": 0.1})
        stop.set()
    thread = threading.Thread(target=study)
    thread.start()
    i = 0
    while not stop.is_set():
        row = json.dumps({"key": f"la{i}", "sharpe": 0.2, "symbols": ["SPY"]})
        (tmp_path / "partage" / "strategylab-trials-b.jsonl").write_text(row + "\n", encoding="utf-8")
        trials_share.exchange(*folder)
        i += 1
    thread.join()
    seen = trials.add(["SPY"], {})
    assert i and all(f"ici{k}" in seen for k in range(n)) and len({json.loads(x)["key"] for x in _lines()}) == len(_lines())


def test_the_pass_reports_and_never_stops_on_it(pcs, monkeypatch):
    folder, _ = pcs("a")
    trials.add(["SPY"], {"k1": 0.1})
    out = {"actions": [], "skipped": []}
    core._trials_stage(folder, out)
    assert out == {"actions": ["essais de stratégies publiés"], "skipped": []}
    monkeypatch.setattr(trials_share, "exchange", lambda *a: (_ for _ in ()).throw(OSError("partage absent")))
    core._trials_stage(folder, out)
    assert out["skipped"] == ["essais de stratégies : partage absent"]
