"""Empreinte du code des variables sur option qui entrent dans le pool de base (CO2 des 70 idées ; mesures et décision :
`docs/audits/cache-variables-2026-12-26.md`).

`pool_cache._FEATURE_SOURCES` ne couvre que les variables communes à tous les runs. Les modules ci-dessous alimentent aussi le pool mis en
cache : sans empreinte, un correctif y laissait servir l'ancien pool. Les ajouter à la liste commune jetterait tout le cache ; chacun a donc
la sienne, qui n'entre dans la clé que d'un run dont l'option est active (`pipeline/identity._features_payload`), et seulement au pool de
base (`pool_cache.cache_key`) : aucun d'eux ne participe au pool paramétrique, le plus long à refaire.

`REFERENCE` : l'empreinte du code le jour où ce contrôle a été posé. Tant que le code est celui-là, RIEN n'entre dans la clé : les pools déjà
en cache restent lisibles. C'est exact parce que le calcul de ces modules n'avait pas changé depuis que leur option existe (historique git
vérifié). Dès que le code change, son empreinte entre dans la clé, et y reste.

Ne jamais mettre `REFERENCE` à jour après un changement : la clé redeviendrait celle des anciens pools, faux. Un module AJOUTÉ à
`SOURCES` n'a pas besoin de référence s'il est neuf : son empreinte entre alors dans la clé dès le premier run."""
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path

BASE_KEY = "base_option_code"       # champ de la clé que `pool_cache.cache_key` ne garde que pour le pool de base
_PACKAGE = Path(__file__).resolve().parents[1]

# option -> fichiers dont dépendent ses valeurs (chemins depuis le paquet)
SOURCES: dict[str, tuple[str, ...]] = {
    "equity_context": ("features/equity_context.py", "config/equity_context.py"),
    "crypto_context": ("features/crypto_context.py", "features/equity_context.py", "config/crypto_context.py"),
    "cross_market": ("features/cross_market.py",),
    "calendar": ("features/calendar.py",),
    "cross_section": ("features/cross_section.py",),
    "cot": ("features/cot.py", "data/sources/cftc_source.py"),
    "macro_surprise": ("features/macro_surprise.py",),
    "fracdiff": ("features/fracdiff.py",),
    "text": ("features/text_features.py", "text/aggregate.py", "text/readiness.py"),
}


def code_hash(option: str) -> str:
    """Empreinte des fichiers de l'option, la même sous Windows et ailleurs (fins de ligne neutralisées)."""
    h = hashlib.sha256()
    for name in SOURCES[option]:
        h.update(name.encode())
        h.update((_PACKAGE / name).read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


REFERENCE: dict[str, str] = {
    "equity_context": "517d708cc73d1ec6",
    "crypto_context": "5ff4bd39a557c58d",
    "cross_market": "e67460fd54aa36a8",
    "calendar": "ffee1f4175cd3696",
    "cross_section": "cf8884054b969d57",
    "cot": "b195d2d58f4f629a",
    "macro_surprise": "3f1fc31c53d3952e",
    "fracdiff": "da897d05092a2def",
    "text": "4d9c3bd2b4f62584",
}
CODE = {option: code_hash(option) for option in SOURCES}


def changed(options: Iterable[str]) -> dict[str, str]:
    """`{option: empreinte}` des options actives dont le code n'est plus celui de référence : ce qui s'ajoute à la clé du cache."""
    return {o: CODE[o] for o in sorted(options) if CODE[o] != REFERENCE.get(o)}
