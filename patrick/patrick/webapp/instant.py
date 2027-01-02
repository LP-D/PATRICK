"""Ouverture immédiate des pages lourdes (ADR 0052) : le navigateur reçoit d'abord le cadre (titre, squelette), puis demande le corps.

Une page qui lit plusieurs mégaoctets ou un gros tableau répondait en 0,5 à 5 s : pendant ce temps, l'écran restait sur la page précédente.
Ici, une NAVIGATION (`Sec-Fetch-Dest: document` ou `iframe`, en-tête posé par le navigateur, jamais par une page) reçoit le cadre sans aucune
lecture en base ; `static/lazy.js` redemande la même adresse avec `corps=1` et reçoit le contenu seul (`_bare.html`).

Si `lazy.js` ne démarre pas (JavaScript coupé ou en erreur), le cadre propose la page entière (`corps=0`).

Sans cet en-tête (tests, `curl`, client Python, vieux navigateur), la page complète est rendue comme avant : rien ne dépend du découpage.
Le gabarit de la page commence par `{% extends page_layout(request) %}`. Il ne doit poser aucun `<script>` : un script inséré par `innerHTML`
n'est pas exécuté (contrôlé par `tests/webapp/test_instant_pages.py`)."""
from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import Response

BODY_PARAM = "corps"            # « 1 » : le contenu seul (`lazy.js`) ; toute autre valeur : la page entière, sans passer par le cadre
_NAVIGATION = ("document", "iframe")


def wants_body(request: Request) -> bool:
    """La demande de `lazy.js` : le contenu seul, sans la coque."""
    return request.query_params.get(BODY_PARAM) == "1"


def layout(request: Request) -> str:
    """Gabarit parent d'une page découpée : la coque complète, ou rien autour du corps."""
    return "_bare.html" if wants_body(request) else "base_v2.html"


def frame(request: Request, templates, context: Callable[[Request], dict], title_key: str, subtitle_key: str | None = None, *,
          views: tuple[str, ...] = (), live: bool = False, marks: str = "") -> Response | None:
    """Le cadre à renvoyer tout de suite, ou None quand il faut rendre la page. `views` : vues en cache suivies par la barre de chargement
    (elle vit dans la coque, pas dans le corps). `marks` : repère du corps (`page_assets.MARKERS`) dont la coque doit déjà charger le script."""
    if BODY_PARAM in request.query_params or request.headers.get("sec-fetch-dest") not in _NAVIGATION:
        return None
    def address(body: str) -> str:
        return f"{request.url.path}?{urlencode([*request.query_params.multi_items(), (BODY_PARAM, body)])}"

    return templates.TemplateResponse(request, "_instant_page.html", {
        **context(request), "body_url": address("1"), "full_url": address("0"), "title_key": title_key, "subtitle_key": subtitle_key, "marks": marks,
        **({"refresh_views": list(views), "refresh_live": live} if views else {})})
