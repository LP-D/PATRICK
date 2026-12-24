"""IM14 : univers dont la composition change avec le temps (entrées et sorties d'un indice, d'une liste).

Sans cela, une étude faite sur les membres d'AUJOURD'HUI d'un indice choisit d'avance les titres qui ont réussi (biais du survivant). La
composition vient d'un fichier importé (symbole, entrée, sortie), jamais devinée : aucune source gratuite sûre n'existe. Un titre n'est
achetable qu'entre son entrée et sa sortie, comprises ; à la sortie, la position est vendue comme sur un signal. Ce qui reste invisible est dit :
les membres sans cours (souvent les titres radiés) ou laissés hors de l'étude laissent une partie du biais, mesurée par `uncovered`."""
from __future__ import annotations

import pandas as pd

from patrick.strategylab import data
from patrick.strategylab.indicators import Market

MAX_ROWS = 5000
START_NAMES = {"start", "from", "in", "entree", "entrée", "debut", "début", "added", "date_in", "start_date"}
END_NAMES = {"end", "to", "out", "sortie", "fin", "removed", "date_out", "end_date"}
SYMBOL_NAMES = {"symbol", "symbole", "ticker", "instrument", "code"}


def clean(rows) -> list[dict]:
    """Lignes validées `{symbol, start, end}` (`end` None : toujours membre), sans période à l'envers."""
    out = []
    for r in rows or []:
        symbol = str(r.get("symbol") or "").strip().upper()
        if not data.SYMBOL_RE.match(symbol):
            raise data.DataError(f"Composition : symbole illisible ({symbol[:20] or 'vide'}).")
        try:
            start = pd.Timestamp(r["start"]).normalize() if r.get("start") else pd.Timestamp("1900-01-01")
            end = pd.Timestamp(r["end"]).normalize() if r.get("end") else None
        except (ValueError, TypeError) as exc:
            raise data.DataError(f"Composition : date illisible pour {symbol}.") from exc
        if end is not None and end < start:
            raise data.DataError(f"Composition : {symbol} sort avant d'entrer.")
        out.append({"symbol": symbol, "start": start.date().isoformat(), "end": end.date().isoformat() if end is not None else None})
    if len(out) > MAX_ROWS:
        raise data.DataError(f"Composition : {len(out)} lignes, au plus {MAX_ROWS}.")
    return sorted(out, key=lambda r: (r["symbol"], r["start"]))


def parse_file(filename: str, raw: bytes) -> list[dict]:
    """Composition d'un fichier (CSV, Excel, ODS) : une colonne de symbole, une d'entrée, une de sortie (vide si le titre est encore membre)."""
    from patrick.tabular import parse, reader
    for _sheet, grid in reader.read_tables(filename, raw):
        for r in range(min(len(grid), 30)):
            labels = {c: str(grid.iat[r, c]).strip().lower() for c in grid.columns if isinstance(grid.iat[r, c], str)}
            pick = lambda names, labels=labels: next((c for c, lab in labels.items() if lab in names), None)
            sym, a, b = pick(SYMBOL_NAMES), pick(START_NAMES), pick(END_NAMES)
            if sym is None or a is None or b is None:
                continue
            body = grid.iloc[r + 1:]
            body = body[body[sym].notna() & (body[sym].astype(str).str.strip() != "")]
            cells = {}
            for name, col in (("start", a), ("end", b)):
                days = pd.Series(parse.to_dates(list(body[col]))[0]).reset_index(drop=True)
                text = body[col].fillna("").astype(str).str.strip().reset_index(drop=True)
                bad = days.isna() & (text != "") & (text.str.lower() != "nan")
                if bad.any():                       # une date illisible prise pour « encore membre » fausserait l'étude sans bruit
                    raise data.DataError(f"Composition : date illisible « {text[bad].iloc[0][:20]} ».")
                cells[name] = [None if pd.isna(d) else d for d in days]
            rows = clean({"symbol": s, "start": x, "end": y} for s, x, y in zip(body[sym], cells["start"], cells["end"], strict=True))
            if rows:
                return rows
    raise data.DataError(f"{filename} : colonnes `symbole`, `entrée` et `sortie` (ou symbol, start, end) introuvables.")


def attach(m: Market, rows: list[dict], start: str, missing: list[str]) -> tuple[dict, list[str]]:
    """Pose le masque `m.members` et mesure ce que les cours ne couvrent pas, sur les séances de l'étude."""
    if any("/" in s for s in m.traded):
        raise data.DataError("Une paire n'a pas de composition datée.")
    index = m.index
    symbols = sorted({r["symbol"] for r in rows})
    grid = pd.DataFrame(False, index=index, columns=sorted(set(symbols) | set(m.traded)))
    for r in rows:
        grid.loc[(index >= pd.Timestamp(r["start"])) & (index <= pd.Timestamp(r["end"] or "2262-01-01")), r["symbol"]] = True
    never = [s for s in m.traded if s not in symbols]
    if len(never) == len(m.traded):
        raise data.DataError("Aucun instrument de l'étude ne figure dans la composition importée.")
    m.members = grid[m.traded]
    study = grid[index >= pd.Timestamp(start)]
    quoted = m.close.reindex(columns=grid.columns)[index >= pd.Timestamp(start)].notna()
    total = int(study.to_numpy().sum())
    absent = sorted(s for s in symbols if study[s].any() and not (study[s] & quoted[s]).any())
    uncovered = 1 - int((study & quoted).to_numpy().sum()) / total if total else None
    requested = set(m.traded) | set(missing)
    notes = [f"hors composition, jamais achetés : {', '.join(never[:12])}"] if never else []
    return {"rows": len(rows), "members": int((study.any()).sum()), "average": float(study.sum(axis=1).mean()), "uncovered": uncovered,
            "without_prices": [s for s in absent if s in requested], "not_requested": [s for s in absent if s not in requested]}, notes
