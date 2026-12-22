"""Éviction du cache de variables sans relire tous les fichiers `.cost` (ADR 0009, mise à jour du 22/12/2026).

Ouvrir les ~34 500 pools et lire leurs `.cost` sur un disque dur occupait l'essentiel des cinq minutes entre deux entraînements. Le parcours lit maintenant tailles et dates dans
les dossiers, et un `.cost` seulement quand il peut changer l'ordre. `_reference` est l'ancien code, recopié tel quel : mêmes fichiers
retirés, dans le même ordre.
"""
from __future__ import annotations

import os
import random
from pathlib import Path

import pytest

from patrick.storage import cache_eviction
from patrick.storage.cache_eviction import COST_BONUS_MAX_S, COST_BONUS_S, MIN_AGE_S

NOW = 2_000_000_000.0


def _reference(max_bytes: int, root: Path, now: float) -> tuple[list[Path], int, int]:
    """L'éviction telle qu'elle était avant le 22/12/2026, sans les suppressions : (fichiers retirés dans l'ordre, nombre, octets)."""
    def cost_s(path: Path) -> float:
        try:
            return max(0.0, float(path.with_suffix(".cost").read_text(encoding="ascii")))
        except (OSError, ValueError):
            return 0.0

    files = []
    for path in root.rglob("*.parquet"):
        st = path.stat()
        files.append((st.st_mtime + min(COST_BONUS_MAX_S, COST_BONUS_S * cost_s(path)), st.st_size, path))
    files.sort()
    total = size_all = sum(size for _, size, _ in files)
    removed = []
    for _, size, path in files:
        if total <= max_bytes:
            break
        if now - path.stat().st_mtime < MIN_AGE_S:
            continue
        total -= size
        removed.append(path)
    return removed, len(files), size_all


def _pool(root: Path, name: str, *, size: int, age_s: float, cost: str | None = None) -> Path:
    path = root / name[:2] / f"{name}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    os.utime(path, (NOW - age_s, NOW - age_s))
    if cost is not None:
        path.with_suffix(".cost").write_text(cost, encoding="ascii")
    return path


@pytest.fixture
def removed(monkeypatch) -> list[Path]:
    """Les `.parquet` réellement supprimés, dans l'ordre."""
    seen: list[Path] = []
    unlink = Path.unlink

    def spy(self, missing_ok=False):
        unlink(self, missing_ok=missing_ok)
        if self.suffix == ".parquet":
            seen.append(self)

    monkeypatch.setattr(Path, "unlink", spy)
    return seen


@pytest.fixture
def cost_reads(monkeypatch) -> list[Path]:
    """Les pools dont le fichier `.cost` a été lu."""
    seen: list[Path] = []
    read = cache_eviction._cost_s
    monkeypatch.setattr(cache_eviction, "_cost_s", lambda path: seen.append(path) or read(path))
    return seen


def _random_cache(root: Path, seed: int, n: int = 120) -> int:
    """Dates resserrées (beaucoup d'égalités), coûts variés, `.cost` absents ou illisibles, fichiers de moins d'une heure ; renvoie le total."""
    rng = random.Random(seed)
    total = 0
    for i in range(n):
        size = rng.choice((10, 20, 30, 40))
        age = rng.choice((60, 1800, MIN_AGE_S - 1, MIN_AGE_S, *(3600 * h for h in range(2, 60))))
        cost = rng.choice((None, None, "0.000", "2.044", "15", "30", f"{rng.uniform(0, 300):.3f}", "600", "5000", "-3", "nan", "inf", "", "abc"))
        _pool(root, f"{rng.randrange(256):02x}{i:04d}", size=size, age_s=age, cost=cost)
        total += size
    return total


@pytest.mark.parametrize("seed", range(8))
@pytest.mark.parametrize("share", [0.0, 0.3, 0.75, 0.97, 1.0])
def test_the_same_files_go_in_the_same_order_as_before(tmp_path, removed, seed, share):
    cap = int(_random_cache(tmp_path, seed) * share)
    expected, n_files, n_bytes = _reference(cap, tmp_path, NOW)

    dry = cache_eviction.evict_feature_cache(cap, root=tmp_path, now=NOW, dry_run=True)
    assert removed == []                                                        # `dry_run` ne supprime rien
    out = cache_eviction.evict_feature_cache(cap, root=tmp_path, now=NOW)

    assert removed == expected
    assert dry == out
    assert (out["files"], out["bytes"], out["removed_files"]) == (n_files, n_bytes, len(expected))
    assert out["removed_bytes"] == n_bytes - sum(p.stat().st_size for p in tmp_path.rglob("*.parquet"))
    assert not any(p.with_suffix(".cost").exists() for p in expected)           # le `.cost` part avec son pool
    if share == 0.97:
        assert expected                                                         # le cas utile : quelques fichiers seulement à retirer


def test_a_tie_between_a_cheap_and_a_dear_pool_is_still_broken_by_size(tmp_path, removed):
    """15 s de calcul valent une heure : les deux pools ont la même date effective, le plus petit part d'abord comme avant."""
    dear = _pool(tmp_path, "aa1", size=200, age_s=10 * 3600, cost="15")
    cheap = _pool(tmp_path, "bb2", size=100, age_s=9 * 3600)
    assert _reference(0, tmp_path, NOW)[0] == [cheap, dear]
    cache_eviction.evict_feature_cache(0, root=tmp_path, now=NOW)
    assert removed == [cheap, dear]


def test_under_the_cap_no_cost_file_is_read(tmp_path, removed, cost_reads):
    total = _random_cache(tmp_path, seed=1)
    out = cache_eviction.evict_feature_cache(total, root=tmp_path, now=NOW)
    assert (out["bytes"], out["removed_files"]) == (total, 0)
    assert removed == [] and cost_reads == []


def test_over_the_cap_only_the_oldest_cost_files_are_read(tmp_path, removed, cost_reads):
    """200 pools lus à une heure d'écart, cinq à retirer : les `.cost` des pools bien plus récents ne changent rien, ils ne sont pas lus."""
    pools = [_pool(tmp_path, f"{i:02x}{i:04d}", size=10, age_s=3600.0 * (300 - i), cost="30") for i in range(200)]      # 30 s : 2 h de bonus
    cache_eviction.evict_feature_cache(195 * 10, root=tmp_path, now=NOW)
    assert removed == pools[:5]
    assert cost_reads == pools[:7]                                              # les cinq retirés, plus ceux que deux heures de bonus rattrapent


def test_a_file_that_cannot_be_removed_is_skipped_and_the_next_one_goes(tmp_path, monkeypatch):
    locked, following = (_pool(tmp_path, "aa1", size=10, age_s=9 * 3600), _pool(tmp_path, "bb2", size=10, age_s=8 * 3600))
    unlink = Path.unlink

    def refuse(self, missing_ok=False):
        if self == locked:
            raise PermissionError("ouvert par un autre programme")
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", refuse)
    out = cache_eviction.evict_feature_cache(10, root=tmp_path, now=NOW)
    assert (out["removed_files"], out["removed_bytes"]) == (1, 10)
    assert locked.exists() and not following.exists()


def test_a_pool_read_while_the_folder_is_being_listed_is_kept(tmp_path, monkeypatch):
    """La date est relue juste avant de supprimer : un pool relu par un run entre le parcours et la suppression reste."""
    path = _pool(tmp_path, "aa1", size=10, age_s=9 * 3600)
    listed = cache_eviction._cache_files

    def then_read(root):
        files = listed(root)
        os.utime(path, (NOW - 5, NOW - 5))
        return files

    monkeypatch.setattr(cache_eviction, "_cache_files", then_read)
    assert cache_eviction.evict_feature_cache(0, root=tmp_path, now=NOW)["removed_files"] == 0
    assert path.exists()


def test_files_that_are_not_pools_are_ignored_at_any_depth(tmp_path, removed):
    deep = tmp_path / "aa" / "plus" / "bas" / "deep.parquet"
    deep.parent.mkdir(parents=True)
    deep.write_bytes(b"x" * 10)
    os.utime(deep, (NOW - 9 * 3600, NOW - 9 * 3600))
    top = tmp_path / "top.parquet"
    top.write_bytes(b"x" * 10)
    os.utime(top, (NOW - 8 * 3600, NOW - 8 * 3600))
    for other in (tmp_path / "aa" / ".tmp123.parquet.tmp", tmp_path / "aa" / "orphelin.cost", tmp_path / "README.txt"):
        other.write_bytes(b"x" * 999)
    out = cache_eviction.evict_feature_cache(0, root=tmp_path, now=NOW)
    assert (out["files"], out["bytes"]) == (2, 20)
    assert removed == [deep, top]
