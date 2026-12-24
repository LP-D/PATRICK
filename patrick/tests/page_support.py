"""Les pages lourdes (synthèse, prédictions) n'envoient que leur cadre : leurs tableaux arrivent par des fragments HTML
(`data-lazy-url`, `static/lazy.js`). Ce client de test fait ce que fait le navigateur : un GET d'une page renvoie la page PLUS
ses fragments, de sorte que les tests lisent ce que l'utilisateur voit."""
from __future__ import annotations

import html
import json
import re

from fastapi.testclient import TestClient

_LAZY = re.compile(r'data-lazy-url="([^"]+)"')
_POP = re.compile(r'data-pop-url="([^"]+)"')


_UI_DATA = re.compile(r'<script src="(/api/ui-data/[^"]+)"')
_ASSIGN = re.compile(r"window\.(\w+)=(?:Object\.assign\(window\.I18N\|\|\{\},)?(\{.*?\}|\[.*?\])\)?;(?=window\.|$)", re.DOTALL)


def shared_data(client: TestClient, page: str) -> dict:
    """Données communes que la page fait lire à ses scripts (`webapp/page_assets.py`), telles que le navigateur les voit :
    `I18N`, `PATRICK_PALETTE`, `PATRICK_GLOSSARY` et, si la page en a besoin, `PATRICK_NAMES`."""
    out: dict = {"I18N": {}}
    for url in _UI_DATA.findall(page):
        response = client.get(html.unescape(url))
        assert response.status_code == 200, url
        for name, value in _ASSIGN.findall(response.text):
            data = json.loads(value)
            out[name] = {**out["I18N"], **data} if name == "I18N" else data
    return out


class FullPageClient(TestClient):
    def get(self, url, *args, **kwargs):
        response = super().get(url, *args, **kwargs)
        if response.status_code == 200 and "text/html" in response.headers.get("content-type", ""):
            extra = b"".join(super(FullPageClient, self).get(html.unescape(u)).content for u in _LAZY.findall(response.text))
            # Les bulles chargées au survol (grand tableau de /predictions) : lues aussi, comme le fait le navigateur quand on survole une case.
            fragments = response.text + extra.decode("utf-8", "replace")
            extra += b"".join(super(FullPageClient, self).get(html.unescape(u)).content for u in dict.fromkeys(_POP.findall(fragments)))
            if extra:
                response._content = response.content + extra
                response.__dict__.pop("_text", None)
        return response
