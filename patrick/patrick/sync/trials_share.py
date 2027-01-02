"""Registre des réglages de stratégies essayés (`strategylab/trials.py`), réuni entre les PC (DN20).

Le Sharpe corrigé d'une étude compte tous les réglages déjà essayés sur les mêmes titres : dix essais faits sur l'autre PC sont aussi dix essais. Chaque PC dépose
son registre dans le dossier partagé privé (`strategylab-trials-<pc>.jsonl`, jamais sur GitHub) et AJOUTE au sien les réglages qu'il ne connaît pas.

Rien ne se perd : une ligne d'ici n'est jamais retirée ni remplacée, même si l'autre PC a mesuré un autre Sharpe pour le même réglage (ses cours diffèrent). Un fichier
du partage recopié à moitié donne ses lignes complètes, les autres arrivent au passage suivant."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

from patrick.strategylab import trials

PREFIX = "strategylab-trials-"


def _rows(path: Path) -> list[dict]:
    """Lignes valides d'un registre : une ligne coupée ou d'une autre forme est passée, elle ferait échouer les études qui la relisent."""
    try:
        lines = path.read_bytes().decode("utf-8", errors="replace").split("\n")
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
            if isinstance(row["key"], str) and math.isfinite(row["sharpe"]) and row["symbols"] and all(isinstance(s, str) for s in row["symbols"]):
                out.append({"key": row["key"], "sharpe": row["sharpe"], "symbols": row["symbols"]})
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _append(path: Path, data: bytes) -> None:
    """Ajout fait d'un bloc par le système, à la fin réelle du fichier. Sous Windows, le mode « a » de Python cherche la fin PUIS écrit : une étude qui ajoute sa
    ligne entre les deux la verrait recouverte. `FILE_APPEND_DATA` confie les deux gestes au système, comme `O_APPEND` ailleurs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import ctypes
        import msvcrt

        create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
        create.restype, create.argtypes = ctypes.c_void_p, [ctypes.c_wchar_p, *[ctypes.c_uint32] * 2, ctypes.c_void_p, *[ctypes.c_uint32] * 2, ctypes.c_void_p]
        handle = create(str(path), 0x4, 0x7, None, 4, 0x80, None)     # ajout seul, partagé avec tous, créé s'il manque
        if handle is None or handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        fd = msvcrt.open_osfhandle(handle, 0)
    else:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def exchange(folder: str, pc: str) -> dict:
    """Ajoute ici les réglages inconnus des fichiers du partage, puis dépose le registre de ce PC s'il a changé. Rend `{added, published}`."""
    here, shared = trials.path(), Path(folder)
    known, new = {r["key"] for r in _rows(here)}, {}
    for path in sorted(shared.glob(f"{PREFIX}*.jsonl")):             # le nôtre aussi : deux PC du même nom ne s'effacent pas
        for row in _rows(path):
            if row["key"] not in known:
                new[row["key"]] = row                                # une même clé plusieurs fois : la dernière mesure, comme `trials.add`
    if new:
        # la première fin de ligne ferme une éventuelle ligne coupée par un arrêt ; une ligne vide est ignorée à la lecture
        _append(here, ("\n" + "".join(json.dumps(r) + "\n" for r in new.values())).encode("utf-8"))
    mine = shared / f"{PREFIX}{pc}.jsonl"
    data = here.read_bytes() if here.is_file() else b""
    published = bool(data) and (not mine.is_file() or mine.read_bytes() != data)
    if published:
        mine.write_bytes(data)                                       # sous son nom final : Google Drive gêne un renommage (`core.FolderTransport.upload`)
    return {"added": len(new), "published": published}
