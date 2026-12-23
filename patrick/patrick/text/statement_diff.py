"""Deux communiqués de banque centrale comparés phrase à phrase (IM39) : ajoutées, retirées, modifiées.

Seuls se comparent deux documents successifs de la MÊME banque et du MÊME genre (décision, déclaration, procès-verbal, comité de
stabilité) : opposer un communiqué d'une page à un procès-verbal de cinquante ne dirait rien. Les textes viennent de `news_body`, pages
déjà lues par la collecte. La comparaison se fait à la demande et n'est pas enregistrée.
"""
from __future__ import annotations

import difflib
import re
import sqlite3

import numpy as np

from patrick.text import clusters

SAME_SENTENCE = 0.45        # similarité au-dessus de laquelle deux phrases sont la même, réécrite
_KINDS = (                  # (source, titre) -> genre ; premier motif reconnu
    ("rss:fed", r"^Federal Reserve issues FOMC statement", "decision"),
    ("rss:fed", r"^Minutes of the Federal Open Market Committee", "minutes"),
    ("rss:ecb", r"^Monetary policy decisions", "decision"),
    ("rss:ecb", r"Monetary policy statement", "statement"),
    ("rss:ecb", r"^Meeting of \d", "minutes"),
    ("rss:boe", r"Monetary Policy Summary and Minutes", "decision"),
    ("rss:boe", r"^Financial Policy Committee Record", "stability"),
    ("rss:boc", r"\b(?:maintains|holds|raises|increases|lowers|reduces|cuts)\b.*\bpolicy (?:interest )?rate\b", "decision"),
)
_NO_STOP = re.compile(r"(?:\b(?:Mr|Mrs|Ms|Dr|St|No|vs|etc|Sr|Jr|e\.g|i\.e)|\b[A-Z])\.$")


def kind_of(source: str, title: str) -> str | None:
    return next((kind for prefix, pattern, kind in _KINDS if source.startswith(prefix) and re.search(pattern, title, re.IGNORECASE)), None)


def sentences(text: str) -> list[str]:
    """Phrases d'un texte ; une fin de ligne coupe toujours, un point d'abréviation ou de sigle jamais."""
    out = []
    for line in (text or "").splitlines():
        current = ""
        for piece in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", line).strip()):
            current = f"{current} {piece}".strip()
            if not _NO_STOP.search(current):
                out.append(current)
                current = ""
        if current:
            out.append(current)
    return [s for s in out if s]


def _word_diff(old: str, new: str) -> list[tuple[str, str]]:
    """[("same" | "del" | "add", texte)] : les mots de `old` puis de `new`, dans l'ordre de lecture."""
    a, b = re.findall(r"\S+\s*", old), re.findall(r"\S+\s*", new)
    key = [w.strip().lower() for w in a], [w.strip().lower() for w in b]
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, *key, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(("same", "".join(b[j1:j2])))
            continue
        if i2 > i1:
            out.append(("del", "".join(a[i1:i2]).rstrip() + " "))
        if j2 > j1:
            out.append(("add", "".join(b[j1:j2]).rstrip() + " "))
    return out


def compare(old: str, new: str) -> dict:
    """`n_kept` phrases identiques (casse et espaces mis à part), `changed` (différence mot à mot), `added`, `removed`."""
    before, after = sentences(old), sentences(new)
    pool: dict[str, list[int]] = {}
    for i, s in enumerate(before):
        pool.setdefault(s.lower(), []).append(i)
    used, rest = set(), []
    for j, s in enumerate(after):
        same = pool.get(s.lower())
        if same:
            used.add(same.pop(0))
        else:
            rest.append(j)
    left = [i for i in range(len(before)) if i not in used]
    match: dict[int, int] = {}
    if rest and left:
        sims = clusters.similarities([before[i] for i in left] + [after[j] for j in rest])[:len(left), len(left):]
        for flat in np.argsort(-sims, axis=None, kind="stable"):          # paires les plus proches d'abord, chaque phrase une seule fois
            i, j = divmod(int(flat), len(rest))
            if sims[i, j] < SAME_SENTENCE:
                break
            if rest[j] not in match and left[i] not in match.values():
                match[rest[j]] = left[i]
    taken = set(match.values())
    return {"n_kept": len(used), "changed": [_word_diff(before[match[j]], after[j]) for j in rest if j in match],
            "added": [after[j] for j in rest if j not in match], "removed": [before[i] for i in left if i not in taken]}


def pairs(conn: sqlite3.Connection) -> list[dict]:
    """Documents comparables à leur précédent, du plus récent au plus ancien : `{source, kind, new, old}`."""
    rows = conn.execute("SELECT i.item_id, i.source, i.title, i.published_at, i.url FROM news_item i JOIN news_body b USING (item_id) "
                        "WHERE i.source_kind = 'central_bank' AND b.status = 'ok' AND b.text != '' ORDER BY i.published_at, i.item_id")
    last: dict[tuple, dict] = {}
    out = []
    for item_id, source, title, published, url in rows:
        kind = kind_of(source, title)
        if kind is None:
            continue
        doc = {"item_id": item_id, "title": title, "day": published[:10], "url": url}
        if (source, kind) in last:
            out.append({"source": source, "kind": kind, "new": doc, "old": last[source, kind]})
        last[source, kind] = doc
    return out[::-1]


def compare_document(conn: sqlite3.Connection, item_id: int) -> dict | None:
    """Le document `item_id` comparé au précédent de son genre ; `None` s'il n'en a pas."""
    pair = next((p for p in pairs(conn) if p["new"]["item_id"] == int(item_id)), None)
    if pair is None:
        return None
    text = dict(conn.execute("SELECT item_id, text FROM news_body WHERE item_id IN (?, ?)", (pair["old"]["item_id"], pair["new"]["item_id"])))
    return {**pair, "diff": compare(text[pair["old"]["item_id"]], text[pair["new"]["item_id"]])}
