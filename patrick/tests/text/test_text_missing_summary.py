"""Dépêche sans résumé : le texte noté est son titre, sans « nan » ajouté par la lecture de la base."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.text import service, store
from patrick.tracking import db as trackdb


@pytest.mark.parametrize("missing", [None, np.nan, pd.NA, "", "   "])
def test_missing_summary_adds_nothing(missing):
    assert service._text({"title": "Fed holds rates", "summary": missing}) == "Fed holds rates."


def test_summary_is_kept():
    assert service._text({"title": "Fed holds rates", "summary": "No change."}) == "Fed holds rates. No change."


def test_stored_item_without_summary_is_scored_on_its_title(tmp_path):
    conn = trackdb.connect(str(tmp_path / "p.db"))
    now = pd.Timestamp("2026-12-01T10:00:00Z")
    store.add_items(conn, [store.NewsItem(source="s", source_kind="news", external_id=str(i), published_at=now, title=f"Titre {i}", first_seen_at=now,
                                          summary=None if i else "Un résumé") for i in range(3)])
    texts = [service._text(r) for _, r in store.load_items(conn).iterrows()]
    conn.close()
    assert sum("nan" in t for t in texts) == 0
    assert sorted(texts) == ["Titre 0. Un résumé", "Titre 1.", "Titre 2."]
