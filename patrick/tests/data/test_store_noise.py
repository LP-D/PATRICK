"""Yahoo renvoie les mêmes cours ajustés à quelques millionièmes près d'un téléchargement à l'autre : ce bruit seul n'écrit pas de nouvelle
version, et le run qui suit lit la version gardée, celle que son `snapshot_id` désigne."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.data import store as store_mod
from patrick.data.store import NOISE_RTOL, DataStore, only_noise_apart

KEY = "raw_AAPL"
META = {"pit_version": "v1"}


def _frame(n=60):
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"AAPL": 100 + rng.normal(0, 1, n).cumsum(), "CL_F": rng.normal(0, 1, n), "NFCI": np.nan},
                      index=pd.bdate_range("2020-01-01", periods=n, name="Date"))
    df.loc[df.index[10:], "NFCI"] = -0.5
    return df


def _noisy(df, rtol=2e-6, column="AAPL"):
    out = df.copy()
    out[column] *= 1 + rtol * np.random.default_rng(1).uniform(-1, 1, len(out))
    return out


@pytest.fixture
def store(tmp_path):
    return DataStore(root=str(tmp_path))


def _files(store):
    from pathlib import Path

    return sorted(Path(store.root).glob("snapshot=*/*.parquet"))


def test_noise_alone_writes_nothing_and_hands_back_the_stored_values(store):
    first = store.save_or_reuse(KEY, _frame(), META)
    used = store.save_or_reuse(KEY, _noisy(_frame()), META)
    assert len(_files(store)) == len(store.list_snapshots(KEY)) == 1
    assert used.attrs["snapshot_id"] == first.attrs["snapshot_id"] and used.attrs["data_hash"] == first.attrs["data_hash"]
    # au bit près : c'est ce que relira `patrick resume`, qui ne connaît que l'identifiant
    pd.testing.assert_frame_equal(used, store.load(KEY, used.attrs["snapshot_id"]), check_exact=True)


def test_the_reference_does_not_drift_with_repeated_noise(store):
    """Chaque téléchargement se compare à la version gardée, pas au précédent : une dérive lente finit par écrire une version."""
    base = _frame()
    store.save_or_reuse(KEY, base, META)
    assert store.save_or_reuse(KEY, base * (1 + 3e-6), META).equals(base)
    assert not store.save_or_reuse(KEY, base * (1 + 6e-6), META).equals(base)
    assert len(store.list_snapshots(KEY)) == 2


def _new_day(df):
    out = df.copy()
    out.loc[out.index[-1] + pd.offsets.BDay()] = out.iloc[-1]
    return out


def _last_price_moved(df):
    out = df.copy()
    out.iloc[-1, 0] *= 1 + 2e-5
    return out


def _smallest_real_revision(df):
    out = df.copy()
    out.iloc[5, 0] *= 1 + 1.8e-5          # PIB de la zone euro, la plus petite révision vue du 05 au 14/12/2026
    return out


def _value_appeared(df):
    out = df.copy()
    out.iloc[9, 2] = -0.5
    return out


@pytest.mark.parametrize("change", [_new_day, _last_price_moved, _smallest_real_revision, _value_appeared, lambda df: df[["CL_F", "AAPL", "NFCI"]],
                                    lambda df: df.astype({"AAPL": "float32"}),
                                    lambda df: df.set_axis(df.index + pd.Timedelta(days=1)), lambda df: df.drop(index=df.index[3])])
def test_a_real_change_is_always_a_new_version(store, change):
    store.save_or_reuse(KEY, _frame(), META)
    changed = change(_frame())
    used = store.save_or_reuse(KEY, changed, META)
    pd.testing.assert_frame_equal(used, changed, check_exact=True)
    assert len(store.list_snapshots(KEY)) == 2
    assert store.latest_snapshot_id(KEY) == used.attrs["snapshot_id"]


def test_infinite_values_are_never_noise():
    a = pd.DataFrame({"x": [1.0, np.inf]})
    assert only_noise_apart(a, a.copy())
    assert not only_noise_apart(a, pd.DataFrame({"x": [1.0, 5.0]}))
    assert not only_noise_apart(a, pd.DataFrame({"x": [1.0, -np.inf]}))


def test_renamed_columns_are_not_the_same_table():
    assert not only_noise_apart(_frame(), _frame().rename(columns={"CL_F": "GC_F"}))


def test_text_columns_must_be_identical():
    a = pd.DataFrame({"x": [1.0, 2.0], "s": ["a", "b"]})
    assert only_noise_apart(a, a.assign(x=a["x"] * (1 + 1e-6)))
    assert not only_noise_apart(a, a.assign(s=["a", "c"]))


def test_another_configuration_in_between_does_not_hide_the_twin(store):
    """Une même cible est téléchargée sous plusieurs univers dans la même passe (117, 147 puis 155 colonnes)."""
    small, wide = _frame(), _frame().assign(GLD=1.0)
    kept = store.save_or_reuse(KEY, small, META).attrs["snapshot_id"]
    store.save_or_reuse(KEY, wide, META)
    again = store.save_or_reuse(KEY, _noisy(small), META)
    assert again.attrs["snapshot_id"] == kept and len(store.list_snapshots(KEY)) == 2
    assert store.latest_snapshot_id(KEY) == kept                      # « dernière » veut dire « dernière produite »


def test_a_version_built_under_another_rule_is_not_reused(store):
    store.save_or_reuse(KEY, _frame(), META)
    store.save_or_reuse(KEY, _noisy(_frame()), {"pit_version": "v2"})
    assert [e["pit_version"] for e in store.list_snapshots(KEY)] == ["v1", "v2"]


def test_the_confirmed_version_takes_the_new_fields(store):
    store.save_or_reuse(KEY, _frame(), {**META, "target_frozen": {"issue": None}})
    store.save_or_reuse(KEY, _noisy(_frame()), {**META, "target_frozen": {"issue": {"detail": "x"}}})
    assert store.latest_entry(KEY)["target_frozen"] == {"issue": {"detail": "x"}}


def test_a_missing_or_truncated_twin_is_ignored(store):
    store.save_or_reuse(KEY, _frame(), META)
    _files(store)[0].write_bytes(b"PAR1")
    fresh = _noisy(_frame())
    used = store.save_or_reuse(KEY, fresh, META)
    pd.testing.assert_frame_equal(used, fresh, check_exact=True)
    assert len(store.list_snapshots(KEY)) == 2


def test_a_twin_withdrawn_meanwhile_is_written_again(store, monkeypatch):
    """La version a perdu sa ligne entre la comparaison et le verrou (purge) : le tableau neuf est enregistré, jamais un identifiant sans fichier."""
    store.save_or_reuse(KEY, _frame(), META)
    real = DataStore._noise_twin

    def withdrawn(self, *args):
        found = real(self, *args)
        with store_mod.update_json(self._index_path()) as idx:
            idx[KEY]["snapshots"].clear()
        return found
    monkeypatch.setattr(DataStore, "_noise_twin", withdrawn)
    fresh = _noisy(_frame())
    used = store.save_or_reuse(KEY, fresh, META)
    pd.testing.assert_frame_equal(used, fresh, check_exact=True)
    assert store.load(KEY, used.attrs["snapshot_id"]).equals(fresh)


def test_noise_is_not_reported_as_a_dividend(store):
    """163 des 670 réajustements notés du 12 au 14/12/2026 n'étaient que ce bruit."""
    assert NOISE_RTOL == store_mod.READJUST_TOLERANCE
    store.save(KEY, _frame(), META)
    store.save(KEY, _new_day(_noisy(_frame())), META)
    assert "readjusted_vs_previous" not in store.latest_entry(KEY)


def test_new_files_are_compressed_with_zstd(store):
    import pyarrow.parquet as pq

    store.save(KEY, _frame(), META)
    assert pq.ParquetFile(_files(store)[0]).metadata.row_group(0).column(0).compression == "ZSTD"
