"""Mesure de puissance de l'AUC ancrée (VF16) : mêmes définitions que la mesure sans signal, et force du signal bien réglée."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import mesure_auc_sans_signal as base
import mesure_puissance_auc_ancree as mesure


def test_both_aucs_match_the_reference_definitions_row_by_row():
    rng = np.random.default_rng(0)
    y, p = (rng.random((3, 180)) < 0.5).astype(float), np.round(rng.normal(size=(3, 180)), 1)          # avec des ex æquo
    assert mesure.raw_auc(y, p) == pytest.approx([base.auc(a, b) for a, b in zip(y, p, strict=True)])
    assert mesure.anchored_auc(y, p) == pytest.approx([base.anchored_auc(a, b) for a, b in zip(y, p, strict=True)])


@pytest.mark.parametrize(("h", "life"), [(1, 5), (5, 60), (20, 60)])
def test_the_signal_strength_gives_the_requested_auc(h, life):
    phi = 0.5 ** (1 / life)
    y, p, _ = mesure.world(np.random.default_rng(1), 400, 200, h, phi, mesure.strength(0.55, phi, h))
    assert base.auc(y.ravel(), p.ravel()) == pytest.approx(0.55, abs=0.015)
    assert mesure.strength(0.60, 0.0, 30) is None                                # un signal d'un jour ne porte pas 30 séances
