"""Page /news : cadre immédiat (chiffres de tête, fenêtre, bouton), tableaux par fragments, collecte en arrière-plan, étude
d'événement textuelle à la demande — sans réseau ni écriture dans le vrai cache."""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from page_support import FullPageClient

from patrick.text import service, sources, store
from patrick.tracking import db
from patrick.webapp.app import app
from patrick.webapp.routes import news as news_routes

NOW = pd.Timestamp.now(tz="UTC").floor("s")


def _rss(*entries):
    items = "".join(f"<item><title>{t}</title><link>https://x.example/{i}</link><description>{d}</description>"
                    f"<pubDate>{p}</pubDate></item>" for i, (t, d, p) in enumerate(entries))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{items}</channel></rss>'


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    path = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", path)
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    stamp = (NOW - pd.Timedelta(hours=3)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    press = _rss(("Apple shares surge as profit beats forecasts", "Strong demand", stamp),
                 ("Oil prices plunge after sanctions are lifted", "Brent falls", stamp))
    fed = _rss(("FOMC statement", "Further rate hikes may be appropriate; inflation remains elevated.", stamp))
    conn = db.connect(path)
    service.refresh(conn, feeds=[sources.Feed("press", "https://press.example/rss", "news"),
                                 sources.Feed("fedx", "https://fed.example/rss", "central_bank")],
                    fetch=lambda u: press if "press" in u else fed, now=NOW, with_gdelt=False)
    conn.close()
    return path


def test_the_frame_opens_with_figures_and_lazy_blocks(seeded):
    resp = TestClient(app).get("/news")
    assert resp.status_code == 200
    for needle in ("News et sentiment", "/fragments/news-assets", "/fragments/news-feed", "/fragments/news-central", "/fragments/news-agenda",
                   "Actualiser", "Méthode et limites"):
        assert needle in resp.text
    assert "Sentiment par actif" in resp.text and "surge as profit" not in resp.text      # les titres arrivent par fragment


def test_the_frame_shows_how_much_history_is_gathered_for_training(seeded):
    text = TestClient(app).get("/news").text
    assert "Historique pour l&#39;entraînement" in text and "1 / 250 séances" in text


def test_an_empty_database_still_renders_the_frame(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    resp = TestClient(app).get("/news")
    assert resp.status_code == 200 and "Nouvelles en base" in resp.text


def test_assets_fragment_lists_sentiment_per_linked_asset(seeded):
    resp = TestClient(app).get("/fragments/news-assets", params={"window": 7})
    assert resp.status_code == 200
    assert "AAPL" in resp.text and "CL=F" in resp.text
    assert "/news?symbol=AAPL" in resp.text


def test_feed_fragment_shows_scores_events_and_filters_by_symbol(seeded):
    client = TestClient(app)
    everything = client.get("/fragments/news-feed").text
    assert "Apple shares surge" in everything and "Oil prices plunge" in everything
    assert "sanction" in everything
    only = client.get("/fragments/news-feed", params={"symbol": "AAPL"}).text
    assert "Apple shares surge" in only and "Oil prices plunge" not in only


def test_central_bank_fragment_shows_the_hawkish_tone(seeded):
    text = TestClient(app).get("/fragments/news-central").text
    assert "FOMC statement" in text and "+1.00" in text


def test_agenda_fragment_without_and_with_fred_dates(seeded):
    client = TestClient(app)
    empty = client.get("/fragments/news-agenda").text
    assert "Calendrier pas encore chargé" in empty
    conn = db.connect(seeded)
    upcoming = (pd.Timestamp.now() + pd.Timedelta(days=3)).strftime("%Y-%m-%d")
    conn.execute("INSERT INTO econ_release (day, release_id, label) VALUES (?, 10, 'IPC')", (upcoming,))
    conn.commit()
    conn.close()
    text = client.get("/fragments/news-agenda").text
    assert upcoming in text and "IPC" in text and "dans 3 j" in text


def test_full_page_shows_every_block(seeded):
    resp = FullPageClient(app).get("/news")
    assert "Apple shares surge" in resp.text and "FOMC statement" in resp.text and "AAPL" in resp.text


def test_bad_parameters_are_refused(seeded):
    client = TestClient(app)
    assert client.get("/fragments/news-assets", params={"window": 999}).status_code == 400
    assert client.get("/fragments/news-feed", params={"symbol": "<script>"}).status_code == 400
    assert client.get("/fragments/news-event-study", params={"symbol": "../x"}).status_code == 400


def test_refresh_runs_in_the_background_and_reports_its_result(seeded, monkeypatch):
    gate = {"go": False}

    def runner():
        while not gate["go"]:
            time.sleep(0.01)
        return {"added": 4, "scored": 4, "errors": [("down", "hors ligne")], "skipped_without_date": 0}

    monkeypatch.setattr(news_routes, "refresh_runner", runner)
    client = TestClient(app)
    first = client.post("/api/newsflow/refresh").json()
    again = client.post("/api/newsflow/refresh").json()
    assert first["started"] is True and again["started"] is False                      # une seule collecte à la fois
    assert client.get("/api/newsflow/status").json()["running"] is True
    gate["go"] = True
    for _ in range(200):
        status = client.get("/api/newsflow/status").json()
        if not status["running"]:
            break
        time.sleep(0.01)
    assert status["running"] is False and status["result"]["added"] == 4 and status["error"] is None


def test_a_failing_collection_is_reported_not_raised(seeded, monkeypatch):
    def runner():
        raise OSError("réseau coupé")

    monkeypatch.setattr(news_routes, "refresh_runner", runner)
    client = TestClient(app)
    client.post("/api/newsflow/refresh")
    for _ in range(200):
        status = client.get("/api/newsflow/status").json()
        if not status["running"]:
            break
        time.sleep(0.01)
    assert "réseau coupé" in status["error"]


# --- étude d'événement textuelle --------------------------------------------------------------------------------------------

def _prices_with_jumps(days, jump_days, size=0.03, seed=1):
    rng = np.random.default_rng(seed)
    r = rng.normal(0.0002, 0.01, len(days))
    for d in jump_days:
        r[days.get_loc(d)] += size
    return pd.Series(100 * np.exp(np.cumsum(r)), index=days)


def test_event_study_asks_for_an_asset_first(seeded):
    assert "Choisis un actif" in TestClient(app).get("/fragments/news-event-study").text


def test_event_study_does_not_download_missing_prices(seeded, monkeypatch):
    monkeypatch.setattr(news_routes, "price_loader", lambda symbol: None)
    assert "absents du cache" in TestClient(app).get("/fragments/news-event-study", params={"symbol": "AAPL"}).text


def test_event_study_needs_enough_strong_stories(seeded, monkeypatch):
    days = pd.bdate_range("2018-01-01", periods=1500)
    monkeypatch.setattr(news_routes, "price_loader", lambda symbol: _prices_with_jumps(days, []))
    text = TestClient(app).get("/fragments/news-event-study", params={"symbol": "AAPL"}).text
    assert "minimum" in text and "Nouvelles positives" not in text


def test_event_study_reports_the_reaction_when_there_are_enough_events(seeded, monkeypatch):
    days = pd.bdate_range("2018-01-01", periods=1500)
    jumps = list(days[300:1400:50])
    monkeypatch.setattr(news_routes, "price_loader", lambda symbol: _prices_with_jumps(days, jumps))
    conn = db.connect(seeded)
    items = [store.NewsItem("rss:t", "news", f"e{i}", (d + pd.Timedelta(hours=14)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            f"Distinct headline number {i} about Apple {'x' * i}", first_seen_at=(d + pd.Timedelta(hours=14)).strftime("%Y-%m-%dT%H:%M:%SZ"))
             for i, d in enumerate(jumps)]
    store.add_items(conn, items)
    rows = conn.execute("SELECT item_id FROM news_item WHERE source = 'rss:t'").fetchall()
    store.save_scores(conn, service.LEXICON, service.lexicon_version(), {r[0]: (0.8, None) for r in rows})
    store.save_scores(conn, service.NOVELTY, service.NOVELTY_VERSION, {r[0]: (1.0, None) for r in rows})
    store.save_links(conn, [(r[0], "AAPL", "name") for r in rows])
    conn.close()
    text = TestClient(app).get("/fragments/news-event-study", params={"symbol": "AAPL"}).text
    assert "Nouvelles positives" in text and "Rendement anormal cumulé" in text
    assert "Moins de 30 événements" in text


# --- rendu HTML : de vrais liens, et un titre venu d'un flux externe n'injecte jamais de balise ---------------------------

def test_tables_render_real_links_not_escaped_markup(seeded):
    client = TestClient(app)
    assets = client.get("/fragments/news-assets", params={"window": 7}).text
    assert '<a href="/news?symbol=AAPL&amp;window=7" title="AAPL">Apple</a>' in assets and "&lt;a" not in assets
    feed = client.get("/fragments/news-feed").text
    assert '<a href="https://x.example/0" target="_blank" rel="noopener noreferrer">Apple shares surge' in feed
    assert '<a href="/news?symbol=AAPL" title="AAPL">Apple</a>' in feed and "&lt;a" not in feed
    central = client.get("/fragments/news-central").text
    assert '<a href="https://x.example/0"' in central and "&lt;a" not in central


def test_a_hostile_headline_is_escaped(tmp_path, monkeypatch):
    path = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", path)
    stamp = (NOW - pd.Timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = db.connect(path)
    store.add_items(conn, [store.NewsItem("evil", "news", "e1", stamp, "Gold <script>alert(1)</script> rallies",
                                          url="https://evil.example/a?x=1&y=\"2\"", first_seen_at=stamp)])
    conn.close()
    text = TestClient(app).get("/fragments/news-feed").text
    assert "<script>alert(1)</script>" not in text and "&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert 'href="https://evil.example/a?x=1&amp;y=&#34;2&#34;"' in text


def test_a_non_http_link_is_never_rendered_as_a_link(tmp_path, monkeypatch):
    path = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", path)
    stamp = (NOW - pd.Timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    rss = ('<?xml version="1.0"?><rss version="2.0"><channel><title>x</title><item><title>Gold rallies</title>'
           f"<link>javascript:alert(1)</link><pubDate>{stamp}</pubDate></item></channel></rss>")
    conn = db.connect(path)
    service.refresh(conn, feeds=[sources.Feed("evil", "https://evil.example/rss", "news")], fetch=lambda u: rss, now=NOW,
                    with_gdelt=False)
    conn.close()
    text = TestClient(app).get("/fragments/news-feed").text
    assert "javascript:" not in text and "Gold rallies" in text


def test_the_frame_says_how_many_stories_are_set_aside(seeded):
    """CO37 : une dépêche datée du futur est comptée à part, dite sur la page, absente du fil."""
    assert "mise" not in TestClient(app).get("/news").text.split("metric-grid")[1][:900]
    conn = db.connect(seeded)
    store.add_items(conn, [store.NewsItem("rss:press", "news", "f", (NOW + pd.Timedelta(days=2)).isoformat(), "Annonce de demain",
                                          first_seen_at=NOW.isoformat())])
    conn.close()
    assert "1 mise à part (date future ou sans fuseau)" in TestClient(app).get("/news").text
    assert "Annonce de demain" not in TestClient(app).get("/fragments/news-feed").text


def _add_many(path, n):
    conn = db.connect(path)
    store.add_items(conn, [store.NewsItem("rss:press", "news", f"m{i}", (NOW - pd.Timedelta(hours=50, minutes=i)).isoformat(),
                                          f"word{i}x other{i}y thing{i}z", first_seen_at=(NOW - pd.Timedelta(hours=50, minutes=i)).isoformat())
                           for i in range(n)])
    conn.close()


def test_the_feed_comes_by_pages_of_thirty(seeded):
    import re
    _add_many(seeded, 40)
    client = TestClient(app)
    first = client.get("/fragments/news-feed").text
    assert first.count("<tr class") == 30
    nxt = re.search(r'data-news-more="([^"]+)"', first).group(1).replace("&amp;", "&")
    second = client.get(nxt).text
    assert second.count("<tr class") == 13 and "data-news-more=" not in second
    assert client.get("/fragments/news-feed?before=n'importe quoi").status_code == 400


def test_an_event_shows_its_sources_and_escapes_hostile_titles(seeded):
    conn = db.connect(seeded)
    stamp = (NOW - pd.Timedelta(hours=2)).isoformat()
    store.add_items(conn, [store.NewsItem("rss:<b>x", "news", "h", stamp, "Oil prices plunge after sanctions are lifted <script>alert(1)</script>",
                                          url="javascript:alert(1)", first_seen_at=stamp)])
    conn.close()
    text = TestClient(app).get("/fragments/news-feed").text
    assert "2 dépêches, 2 sources" in text and "<script>alert" not in text and "javascript:" not in text and "<b>x" not in text


def test_the_sources_block_gives_delay_and_repeats(seeded):
    text = TestClient(app).get("/fragments/news-sources").text
    assert "rss:press" in text and "3,0 h" in text and "Retard médian" in text
    assert "/fragments/news-sources" in TestClient(app).get("/news").text


def test_two_statements_are_compared_on_demand(seeded):
    """IM39 : la liste des documents arrive avec le bloc, la comparaison seulement quand on la demande ; tout est échappé."""
    client = TestClient(app)
    assert "Aucun couple" in client.get("/fragments/news-compare").text
    conn = db.connect(seeded)
    ids = []
    for day, text in (("2026-07-08", "The Committee keeps the policy rate at 3.00 percent today. Growth is solid."),
                      ("2026-08-19", "The Committee raises the policy rate to 3.25 percent today. Growth is solid. <b>New risk</b> appeared in energy markets.")):
        store.add_items(conn, [store.NewsItem("rss:fed_monetary", "central_bank", day, f"{day}T18:00:00Z",
                                              f"Minutes of the Federal Open Market Committee, {day}", first_seen_at=f"{day}T19:00:00Z")])
        ids.append(conn.execute("SELECT MAX(item_id) FROM news_item").fetchone()[0])
        conn.execute("INSERT INTO news_body (item_id, fetched_at, status, text) VALUES (?, ?, 'ok', ?)", (ids[-1], day, text))
    conn.commit()
    conn.close()
    menu = client.get("/fragments/news-compare").text
    assert f'value="{ids[1]}"' in menu and "Growth is solid" not in menu
    out = client.get(f"/fragments/news-compare?doc={ids[1]}").text
    assert "<ins>" in out and "<del>" in out and "&lt;b&gt;New risk" in out and "<b>New" not in out
    assert "1 phrase identique" in out
    assert client.get(f"/fragments/news-compare?doc={ids[0]}").status_code == 404


def test_the_topic_map_is_only_computed_on_request(seeded, monkeypatch):
    client = TestClient(app)
    assert 'data-news-load="/fragments/news-topics"' in client.get("/news").text
    assert "Trop peu d&#39;événements" in client.get("/fragments/news-topics").text
    fake = {"topics": [{"words": ["oil", "<b>"], "n": 3}, {"words": ["bank"], "n": 1}], "n_events": 5,
            "weeks": [{"monday": "2026-10-05", "partial": True, "n": 5, "counts": [3, 1], "none": 1}],
            "assets": [{"symbol": "CL=F", "n": 3, "counts": [3, 0], "none": 0}]}
    monkeypatch.setattr(news_routes.topic_map, "build", lambda conn: fake)
    text = client.get("/fragments/news-topics").text
    assert "oil, &lt;b&gt;" in text and "2026-10-05" in text and "60 %" in text and "100 %" in text and "/news?symbol=CL%3DF" in text


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
def test_fragments_asked_on_click_keep_the_language_of_the_address():
    script = Path(__file__).resolve().parents[1] / "js" / "news.test.js"
    done = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"
