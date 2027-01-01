"""Orchestration de l'analyse textuelle : collecte -> magasin -> notes -> liens -> vues pour la page /news.

`refresh` est ce que lance `patrick news refresh` et le bouton « Actualiser » de la page : il ne touche que le magasin de
news de la base de suivi (jamais le cache de séries ni le data lake). Les notes sont **incrémentales** : une news déjà notée
par un outil (même version) n'est pas recalculée, et la nouveauté d'une news ne change jamais quand d'autres arrivent.
"""
from __future__ import annotations

import json
import os
import sqlite3

import pandas as pd

from patrick.core import settings as machine_settings
from patrick.text import (
    central_bank,
    clusters,
    events,
    fulltext,
    lexicon,
    novelty,
    readiness,
    sources,
    store,
)
from patrick.text.entities import EntityLinker, universe_linker

LEXICON = "lexicon"
TONE = "cb_tone"
NOVELTY = "novelty"
EVENTS = "events"
LINKS = "entity_link"
VERSION = "1"
TONE_VERSION = "3"        # 3 : texte complet de la page + expressions Fed/BoE + filtre de pertinence (central_bank.py)
LINKS_VERSION = "2"       # 2 : orthographes de presse, tickers de place de cotation, indices, devises, taux (entities.py)
NOVELTY_WINDOW_DAYS = 7.0
NOVELTY_VERSION = novelty.VERSION


def lexicon_from_settings(settings: dict | None = None) -> lexicon.Lexicon:
    """Dictionnaire LM du fichier indiqué par `news_lm_dictionary`, sinon le lexique réduit intégré."""
    settings = machine_settings.load() if settings is None else settings
    path = settings.get("news_lm_dictionary")
    if path and os.path.isfile(path):
        try:
            return lexicon.load_loughran_mcdonald(path)
        except (OSError, ValueError):
            pass
    return lexicon.default_lexicon()


def lexicon_version(settings: dict | None = None) -> str:
    return lexicon_from_settings(settings).name


def lexicon_coverage(conn: sqlite3.Connection, lex: lexicon.Lexicon) -> tuple[int, int]:
    """(nouvelles où `lex` trouve au moins un mot de sentiment, nouvelles en base) : mesure ce qu'un lexique apporte sans rien écrire."""
    items = store.load_items(conn)
    scored = sum(lexicon.score_text(_text(r), lex).polarity is not None for _, r in items.iterrows())
    return scored, len(items)


def _text(row) -> str:
    """Titre puis résumé. Un résumé absent revient de la base en NaN, qui est « vrai » en Python : `summary or ''` ajoutait le mot « nan » au texte noté."""
    summary = row["summary"]
    return f"{row['title']}. {summary if isinstance(summary, str) else ''}".strip()


def score_pending(conn: sqlite3.Connection, linker: EntityLinker | None = None, settings: dict | None = None) -> int:
    """Note et rattache toutes les news qui ne l'ont pas encore été. Renvoie le nombre de news notées par le lexique."""
    lex = lexicon_from_settings(settings)
    linker = linker or universe_linker()
    items = store.load_items(conn)
    if items.empty:
        return 0
    rows = {int(r["item_id"]): r for _, r in items.iterrows()}

    pending_lex = store.unscored_item_ids(conn, LEXICON, lex.name)
    scores = {}
    for i in pending_lex:
        s = lexicon.score_text(_text(rows[i]), lex)
        scores[i] = (s.polarity, {"pos": s.n_positive, "neg": s.n_negative, "unc": s.n_uncertainty,
                                  "lit": s.n_litigious, "tokens": s.n_tokens})
    store.save_scores(conn, LEXICON, lex.name, scores)

    pending_tone = [i for i in store.unscored_item_ids(conn, TONE, TONE_VERSION) if rows[i]["source_kind"] == "central_bank"]
    ready = fulltext.tone_ready_ids(conn)
    bodies = fulltext.load_body_texts(conn, [i for i in pending_tone if i in ready])
    tone = {}
    for i in pending_tone:
        if i not in ready:                      # page pas encore lue : le ton attend (sinon il serait calculé sur une phrase)
            continue
        text = _text(rows[i]) + ("\n" + bodies[i] if bodies.get(i) else "")
        t = central_bank.score_tone(text)
        tone[i] = (t.tone, {"hawkish": t.n_hawkish, "dovish": t.n_dovish, "monetary": t.n_monetary, "chars": len(text),
                            "full_text": bool(bodies.get(i))})
    store.save_scores(conn, TONE, TONE_VERSION, tone)

    tags = {i: (None, {"tags": events.extract_events(_text(rows[i]))}) for i in store.unscored_item_ids(conn, EVENTS, VERSION)}
    store.save_scores(conn, EVENTS, VERSION, tags)

    pending_nov = store.unscored_item_ids(conn, NOVELTY, NOVELTY_VERSION)
    if pending_nov:
        floor = items.loc[items["item_id"].isin(pending_nov), "known_at"].min() - pd.Timedelta(days=NOVELTY_WINDOW_DAYS)
        ctx = items[items["known_at"] >= floor]
        series = novelty.novelty_scores([_text(r) for _, r in ctx.iterrows()], ctx["known_at"],
                                        window_days=NOVELTY_WINDOW_DAYS, index=ctx["item_id"],
                                        reference=((ctx["lag_hours"] <= MAX_LAG_HOURS)                    # C47
                                                   & ~ctx["item_id"].isin(store.set_aside_ids(conn))).to_numpy())        # CO37
        store.save_scores(conn, NOVELTY, NOVELTY_VERSION, {int(i): (float(series[i]), None) for i in pending_nov})

    links = []
    pending_links = store.unscored_item_ids(conn, LINKS, LINKS_VERSION)
    for i in pending_links:
        links.extend((i, symbol, method) for symbol, method in linker.link(_text(rows[i])))
    store.save_links(conn, links)
    store.save_scores(conn, LINKS, LINKS_VERSION, {i: (None, None) for i in pending_links})
    return len(pending_lex)


def _link_hints(conn: sqlite3.Connection, hints: dict[str, list[str]], source: str) -> None:
    links = []
    for ext, symbols in hints.items():
        row = conn.execute("SELECT item_id FROM news_item WHERE source = ? AND external_id = ?", (source, ext)).fetchone()
        if row:
            links.extend((row[0], s, "feed") for s in symbols)
    store.save_links(conn, links)


def refresh(conn: sqlite3.Connection, feeds=None, fetch=None, now=None, linker: EntityLinker | None = None,
            with_gdelt: bool = False, gdelt_queries=None, gdelt_fetch=None, yahoo_symbols=None, yahoo_fetch=None,
            score: bool = True, settings: dict | None = None, bodies: bool = True, calendar: bool | None = None,
            calendar_session=None) -> dict:
    settings = machine_settings.load() if settings is None else settings
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    feeds = sources.feeds_from_settings(settings) if feeds is None else feeds
    collected = sources.collect_feeds(feeds, fetch=fetch or sources.fetch_url, now=now)
    items = list(collected.items)
    errors = list(collected.errors)
    skipped = collected.skipped_without_date
    hints_by_source: dict[str, dict[str, list[str]]] = {}

    if with_gdelt:
        g = sources.collect_gdelt(gdelt_queries or sources.DEFAULT_GDELT_QUERIES, fetch=gdelt_fetch or sources.fetch_url)
        items += g.items
        errors += g.errors
        skipped += g.skipped_without_date

    if yahoo_symbols:
        if yahoo_fetch is None:
            from patrick.data import symbol_history

            def yahoo_fetch(symbol):
                return symbol_history.latest_news(symbol, limit=20)
        yahoo_hints: dict[str, list[str]] = {}
        for symbol in yahoo_symbols:
            try:
                parsed = sources.parse_yahoo(symbol, yahoo_fetch(symbol), now)
            except Exception as exc:  # noqa: BLE001 -- frontière fournisseur : une panne Yahoo n'arrête pas la collecte
                errors.append((f"yahoo:{symbol}", str(exc)))
                continue
            items += parsed.items
            skipped += parsed.skipped_without_date
            for ident, syms in parsed.hints.items():
                yahoo_hints.setdefault(ident, []).extend(syms)
        hints_by_source["yahoo"] = yahoo_hints

    added = store.add_items(conn, items)
    for source, hints in hints_by_source.items():
        _link_hints(conn, hints, source)
    body_report = {"fetched": 0, "failed": 0, "skipped": 0}
    if bodies:
        # les hôtes lisibles sont ceux des flux de banque centrale demandés ET des flux des réglages (un appel sans flux, par
        # exemple Yahoo seul, ne doit pas déclarer « illisibles » des pages dont l'hôte est connu)
        body_report = fulltext.fetch_bodies(conn, list(feeds) + sources.feeds_from_settings(settings), fetch or sources.fetch_url,
                                            now=now)
    scored = score_pending(conn, linker=linker, settings=settings) if score else 0
    calendar_report = {"stored": 0, "errors": [], "skipped": True}
    if calendar is None:                                # par défaut : seulement pour une vraie collecte (un test injecte `fetch`)
        calendar = fetch is None
    if calendar:
        # A17 : dates officielles des publications macro (FRED), la nuit avec les nouvelles
        from patrick.data import econ_calendar

        calendar_report = econ_calendar.refresh(conn, session=calendar_session) if calendar_session else econ_calendar.refresh(conn)
        errors += calendar_report["errors"]
    return {"added": added, "scored": scored, "errors": errors, "skipped_without_date": skipped, "bodies": body_report,
            "calendar": calendar_report}


MAX_LAG_HOURS = 72.0      # au-delà, une news n'est plus de l'actualité (flux relu après coup) : stockée mais écartée


def asset_overview(conn: sqlite3.Connection, since, now=None) -> pd.DataFrame:
    """Par actif : nombre de news utilisables depuis `since`, note moyenne du lexique, part de notes positives, nouveauté
    moyenne, dernière parution connue ; `n_events` et `event_mean_score` ne comptent qu'une fois les dépêches presque identiques."""
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    items = store.load_items(conn, start=since, end=(now + pd.Timedelta(days=1)), max_lag_hours=MAX_LAG_HOURS)
    items = clusters.with_events(items[items["known_at"] <= now])
    links = store.load_links(conn)
    score = store.load_scores(conn, LEXICON, lexicon_version())[["item_id", "score"]]
    nov = store.load_scores(conn, NOVELTY, NOVELTY_VERSION)[["item_id", "score"]].rename(columns={"score": "novelty"})
    df = links.merge(items[["item_id", "known_at", "published_at", "event_id"]], on="item_id").merge(score, on="item_id", how="left") \
              .merge(nov, on="item_id", how="left")
    cols = ["symbol", "n_items", "n_scored", "mean_score", "share_positive", "mean_novelty", "last_known_at",
            "n_events", "event_mean_score"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    out = df.groupby("symbol").agg(
        n_items=("item_id", "count"), n_scored=("score", "count"), mean_score=("score", "mean"),
        share_positive=("score", lambda s: float((s.dropna() > 0).mean()) if s.notna().any() else float("nan")),
        mean_novelty=("novelty", "mean"), last_known_at=("known_at", "max")).reset_index()
    first = df.sort_values(["known_at", "published_at", "item_id"]).drop_duplicates(["symbol", "event_id"])
    out = out.merge(first.groupby("symbol").agg(n_events=("event_id", "count"), event_mean_score=("score", "mean")).reset_index(),
                    on="symbol")
    return out.sort_values(["n_items", "symbol"], ascending=[False, True]).reset_index(drop=True)[cols]


def item_feed(conn: sqlite3.Connection, symbol: str | None = None, limit: int = 50, kinds=None,
              include_stale: bool = False) -> list[dict]:
    """Les `limit` news les plus récentes (par `known_at`), avec notes, étiquettes d'événement et actifs rattachés. Les news
    périmées (vues plus de 72 h après leur publication) sont exclues sauf `include_stale`."""
    items = store.load_items(conn, kinds=kinds, max_lag_hours=None if include_stale else MAX_LAG_HOURS)
    links = store.load_links(conn)
    by_item = links.groupby("item_id")["symbol"].apply(list).to_dict() if not links.empty else {}
    if symbol is not None:
        items = items[items["item_id"].map(lambda i: symbol in by_item.get(i, []))]
    if items.empty:                  # base sans actualités : pas de colonnes à trier
        return []
    return _details(conn, items.sort_values(["known_at", "item_id"], ascending=False).head(limit))


FEED_PAGE = 30


def event_feed(conn: sqlite3.Connection, symbol: str | None = None, before: str | None = None, limit: int = FEED_PAGE) -> dict:
    """Une page du fil, une entrée par événement (`text/clusters.py`), du plus récent au plus ancien (AF41, RA32).

    Un événement est daté par sa PREMIÈRE dépêche : `before` (curseur « heure|identifiant ») désigne donc un endroit fixe du fil, qui ne
    bouge pas quand des nouvelles arrivent entre deux pages. Le regroupement lit titres et heures de tout le magasin ; notes, résumés et
    liens ne sont lus que pour les dépêches de la page. Renvoie `{"groups": [...], "next": curseur ou None}` ; chaque groupe est la
    première dépêche (mêmes champs que `item_feed`) plus `n_items`, `n_sources` et `others` (les suivantes)."""
    keys = clusters.with_events(store.usable_keys(conn, MAX_LAG_HOURS))
    if symbol is not None:
        linked = {r[0] for r in conn.execute("SELECT item_id FROM news_link WHERE symbol = ?", (symbol,))}
        keys = keys[keys["event_id"].isin(set(keys.loc[keys["item_id"].isin(linked), "event_id"]))]
    heads = keys[keys["item_id"] == keys["event_id"]].sort_values(["known_at", "item_id"], ascending=False)
    if before is not None:
        stamp, ident = before.split("|")
        heads = heads[(heads["known_at"] < stamp) | ((heads["known_at"] == stamp) & (heads["item_id"] < int(ident)))]
    page = heads.head(limit)
    if page.empty:
        return {"groups": [], "next": None}
    members = keys[keys["event_id"].isin(page["item_id"])]
    detail = {d["item_id"]: d for d in _details(conn, store.load_items(conn, item_ids=members["item_id"]))}
    groups = []
    for head in page["item_id"]:
        items = [detail[i] for i in members.loc[members["event_id"] == head, "item_id"]]
        first = detail[head]
        groups.append({**first, "n_items": len(items), "n_sources": len({i["source"] for i in items}),
                       "others": [i for i in items if i is not first],
                       "symbols": sorted({s for i in items for s in i["symbols"]}),
                       "events": sorted({e for i in items for e in i["events"]})})
    last = page.iloc[-1]
    return {"groups": groups, "next": f"{last['known_at']}|{last['item_id']}" if len(heads) > limit else None}


def _details(conn: sqlite3.Connection, items: pd.DataFrame) -> list[dict]:
    """Les dépêches de `items`, dans l'ordre reçu, avec notes, étiquettes d'événement et actifs rattachés."""
    ids = items["item_id"].tolist()
    links = store.load_links(conn, ids)
    by_item = links.groupby("item_id")["symbol"].apply(list).to_dict() if not links.empty else {}

    def by_id(scorer, version):
        df = store.load_scores(conn, scorer, version, ids)
        return df.set_index("item_id") if not df.empty else df

    lex, tone, nov, ev = (by_id(LEXICON, lexicon_version()), by_id(TONE, TONE_VERSION), by_id(NOVELTY, NOVELTY_VERSION),
                          by_id(EVENTS, VERSION))

    def val(df, i, col="score"):
        if df.empty or i not in df.index:
            return None
        v = df.loc[i, col]
        return None if v is None or (isinstance(v, float) and pd.isna(v)) else v

    out = []
    for _, r in items.iterrows():
        i = int(r["item_id"])
        tags = val(ev, i, "detail_json")
        out.append({
            "item_id": i, "title": r["title"], "source": r["source"], "kind": r["source_kind"],
            "url": r["url"] if isinstance(r["url"], str) else None,
            "known_at": r["known_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "published_at": r["published_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "lag_hours": float(r["lag_hours"]),
            "score": val(lex, i), "tone": val(tone, i), "novelty": val(nov, i),
            "events": json.loads(tags)["tags"] if tags else [], "symbols": by_item.get(i, []),
        })
    return out


def summary(conn: sqlite3.Connection, now=None) -> dict:
    """Chiffres de tête de /news (comptages SQL seulement : la page doit s'ouvrir tout de suite)."""
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    day_ago = (now - pd.Timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    n_items, n_sources = conn.execute("SELECT COUNT(*), COUNT(DISTINCT source) FROM news_item").fetchone()
    last, n_24h = conn.execute(
        "SELECT MAX(MAX(published_at, first_seen_at)), COALESCE(SUM(MAX(published_at, first_seen_at) >= ?), 0) "
        f"FROM news_item WHERE NOT {store.SET_ASIDE_SQL}", (day_ago,)).fetchone()
    n_linked, n_symbols = conn.execute("SELECT COUNT(DISTINCT item_id), COUNT(DISTINCT symbol) FROM news_link").fetchone()
    n_stale = conn.execute(f"SELECT COUNT(*) FROM news_item WHERE {store.LAG_SQL} > ?", (MAX_LAG_HOURS,)).fetchone()[0]
    return {"n_items": n_items, "n_24h": n_24h, "n_linked": n_linked, "n_symbols": n_symbols, "n_sources": n_sources,
            "last_known_at": last, "n_stale": n_stale, "n_set_aside": sum(store.set_aside_counts(conn).values()), "history": readiness.quick_counts(conn)}


def scored_items_for_symbol(conn: sqlite3.Connection, symbol: str) -> pd.DataFrame:
    """News rattachées à `symbol` avec leur note du lexique et leur nouveauté (colonnes `known_at`, `score`, `novelty`)."""
    items = store.load_items(conn, max_lag_hours=MAX_LAG_HOURS)
    links = store.load_links(conn)
    ids = set(links.loc[links["symbol"] == symbol, "item_id"])
    items = items[items["item_id"].isin(ids)]
    score = store.load_scores(conn, LEXICON, lexicon_version())[["item_id", "score"]]
    nov = store.load_scores(conn, NOVELTY, NOVELTY_VERSION)[["item_id", "score"]].rename(columns={"score": "novelty"})
    return items.merge(score, on="item_id", how="left").merge(nov, on="item_id", how="left")[
        ["item_id", "title", "known_at", "score", "novelty"]]
