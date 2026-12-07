"""Embargo (López de Prado): beyond purge (removes from train the rows whose
LABEL window overlaps the cut), embargo removes from TEST the `e` bars
immediately following the cut. Distinct motivation from purge: rolling-
window features (rolling mean/std/EWMA...) computed just after the cut
still include train observations in their window, so can stay correlated
with it even once the label is "clean" (already handled by purge). Default
`e = horizon` (see `ValidationConfig.embargo_bars=None` -> derived from the
current horizon rather than hardcoded).

C12 (200 idées, 2026-12-07) -- what this embargo does and does not protect.
In walk-forward the train always PRECEDES the test: a test row whose feature
window reaches back into the train sees only the past, exactly as a live
prediction does, so it leaks nothing and `e = horizon` (1 bar at h = 1) is
no weakness there -- the label overlap is the purge's job
(`validation/purge.py`, also `horizon` wide). The leak the feature windows
can cause runs the other way: a TRAIN row placed just AFTER a test group
carries that group's realised returns in its features. That only happens in
CPCV, and it is handled by the post-test purge of `validation/cpcv.py`
(`cpcv_post_test_purge_bars`), as wide as the run's longest feature window
for a new run (`features/lookback.py`, A12) -- not by this embargo.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def embargo_mask(full_index: pd.DatetimeIndex, mask: np.ndarray, cut_date,
                  embargo_bars: int) -> np.ndarray:
    """Removes from `mask` (typically the test mask, aligned on `full_index`)
    the first `embargo_bars` rows at or after `cut_date`. Only modifies
    positions already True; does not touch positions before `cut_date`
    (embargo applies to the start of test, not the end of train -- see
    purge for that side)."""
    if embargo_bars <= 0:
        return mask
    out = mask.copy()
    positions = np.where(mask)[0]
    if len(positions) == 0:
        return out
    dates_at_positions = full_index[positions]
    is_at_or_after_cut = dates_at_positions >= cut_date
    to_drop = positions[is_at_or_after_cut][:embargo_bars]
    out[to_drop] = False
    return out
