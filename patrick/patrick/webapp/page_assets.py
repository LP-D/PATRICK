"""Scripts et données communes de chaque page (`base_v2.html`) : ce que la page utilise, rien d'autre, et rien qui bloque l'affichage.

- **Scripts utiles seulement** (RA10). Le gabarit rend d'abord le contenu de la page, `for_page()` y lit les scripts posés et les repères
  HTML (`id="target_symbols"`, `asset-panel`…), puis suit les dépendances lues DANS les fichiers : un script qui nomme `PatrickPlot` ou
  `PatrickCharts` amène `chart_kit.js`, un script qui nomme `PatrickNames` amène `names.js` et ses données, `PatrickKit` amène `page_kit.js`
  (fonctions communes) et `PatrickWatch` amène `watch.js` (suivi périodique). Rien à déclarer dans les gabarits, donc rien à oublier.
- **Sans bloquer l'affichage** (RA11). Tout est en `defer` : le navigateur lance ces scripts dans l'ordre du document, page affichée. Un
  gabarit qui pose encore un script SANS `defer` (il s'exécute avant tous les autres) reçoit ses dépendances sans `defer` elles aussi.
- **Données gardées par le navigateur** (RA14, RA15). Textes, glossaire, palette Ctrl K et noms d'instruments étaient recopiés dans chaque
  page (118 Ko sur 190). Ils sont servis par `/api/ui-data/<nom>.js?lang=…&v=<empreinte du contenu>`, en cache un an : la langue et le contenu
  sont dans l'adresse, un changement de l'un ou de l'autre se voit donc à la page suivante."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from patrick.webapp import instruments, nav_registry
from patrick.webapp.glossary.core import GLOSSARY, TERM_LABEL_KEYS
from patrick.webapp.i18n import core as i18n
from patrick.webapp.i18n.models import PAGE_JS_KEYS

STATIC = Path(__file__).resolve().parent / "static"
_SCRIPT = re.compile(r'<script\b([^>]*?)\bsrc="/static/([\w.-]+\.js)[^"]*"([^>]*)>')
_USES = {"chart_kit.js": re.compile(r"\bPatrick(?:Plot|Charts)\b"), "names.js": re.compile(r"\bPatrickNames\b"),
         "page_kit.js": re.compile(r"\bPatrickKit\b"), "watch.js": re.compile(r"\bPatrickWatch\b")}
# Scripts de pied de page : posés seulement si le contenu porte le repère qu'ils cherchent (ils ne font rien sans lui).
MARKERS = {"market.js": 'id="target_symbols"', "asset_stats.js": "asset-panel", "shap_waterfall.js": 'id="shap-waterfall-widget"',
           "home_board.js": "data-live-weeks"}
# Contenu écrit dans la police à chasse fixe dès l'ouverture (PE8) : balises et classes de `patrick.css` et `patrick-pages.css` qui prennent
# `--mono` (contrôlé par `test_page_assets.py`). Sans ce repère, la police n'est pas demandée d'avance.
MONO = re.compile(r"<(?:code|pre|textarea)\b|<input\b[^>]*\breadonly\b|class=\"[^\"]*\b(?:log-tail|config-dump|session-context|earn-textarea)\b")
# Pages qui ont leurs textes à elles : l'adresse de référence suffit à retrouver le lot (`i18n.js_strings`).
TEXT_SETS = ("/analyses", "/news", "/resultats", "/a-faire/", *PAGE_JS_KEYS)
_uses_cache: dict[str, tuple[int, frozenset[str]]] = {}


def script_needs(name: str) -> frozenset[str]:
    """Dépendances directes d'un script, lues dans son texte (relu si le fichier change)."""
    path = STATIC / name
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return frozenset()
    known = _uses_cache.get(name)
    if known is None or known[0] != stamp:
        text = path.read_text(encoding="utf-8")
        known = (stamp, frozenset(kit for kit, pattern in _USES.items() if kit != name and pattern.search(text)))
        _uses_cache[name] = known
    return known[1]


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


@lru_cache(maxsize=32)
def _texts(lang: str, page: str) -> dict[str, str]:
    return i18n.js_strings(lang, page)


def _own_texts(lang: str, page: str) -> dict[str, str]:
    common = _texts(lang, "")
    return {k: v for k, v in _texts(lang, page).items() if common.get(k) != v}


def palette(lang: str) -> list[dict]:
    """Entrées de la palette Ctrl K : toutes les pages du registre de navigation, dans la langue demandée."""
    t = i18n.translator(lang)
    out = [{"url": item["url"], "label": t(item["label_key"]) if item["label_key"] else item["label"], "group": t(section["label_key"]), "slug": item["slug"]}
           for section in nav_registry.nav_sections("") for item in section["entries"]]
    out += [{"url": u["url"], "label": t(u["label_key"]) if u["label_key"] else u["label"], "group": "PATRICK", "slug": u["slug"]}
            for u in (*nav_registry.tab_pages(), *nav_registry.utility_links(""))]
    return out


@lru_cache(maxsize=32)
def _fixed_body(name: str, lang: str, page: str) -> str | None:
    if name == "ui":
        t = i18n.translator(lang)
        glossary = {k: e.get(lang) or e.get(i18n.DEFAULT_LANG) for k, e in GLOSSARY.items()}
        labels = {k: t(v) for k, v in TERM_LABEL_KEYS.items()}
        return (f"window.I18N={_dump(_texts(lang, ''))};window.PATRICK_PALETTE={_dump(palette(lang))};"
                f"window.PATRICK_GLOSSARY={_dump({'definitions': glossary, 'labels': labels})};")
    if name == "textes" and page in TEXT_SETS:
        return f"window.I18N=Object.assign(window.I18N||{{}},{_dump(_own_texts(lang, page))});"
    return None


def body(name: str, lang: str, page: str = "") -> str | None:
    """Contenu d'un fichier `/api/ui-data/<name>.js`, ou None s'il n'existe pas."""
    if lang not in i18n.SUPPORTED_LANGS:
        return None
    if name == "noms":                       # le registre apprend des noms en cours de route : jamais gardé en mémoire
        return f"window.PATRICK_NAMES={_dump(instruments.names_for_browser(lang))};"
    return _fixed_body(name, lang, page if name == "textes" else "")


def version(text: str) -> str:
    return hashlib.blake2s(text.encode(), digest_size=6).hexdigest()


def data_url(name: str, lang: str, page: str = "") -> str:
    where = f"&page={page}" if page else ""
    return f"/api/ui-data/{name}.js?lang={lang}{where}&v={version(body(name, lang, page) or '')}"


def _text_set(lang: str, strings: dict[str, str]) -> str | None:
    """Lot de textes propre à la page : son adresse de référence, « » s'il n'y en a pas, None si les textes ne viennent d'aucun lot connu."""
    if strings == _texts(lang, ""):
        return ""
    return next((page for page in TEXT_SETS if _texts(lang, page) == strings), None)


def for_page(content: str, lang: str, strings: dict[str, str] | None = None, *, ticker: bool = False) -> dict:
    """Scripts de la page : `head` (dans l'ordre, avec `defer` ou non), `foot` (scripts de pied propres à la page), `extra_texts`
    (textes inconnus des lots, à poser dans la page ; vide en pratique) et `kit` (ce serveur sait placer `page_kit.js` et `watch.js`) et `mono`
    (la page emploie la police à chasse fixe dès l'ouverture)."""
    placed = [(m.group(2), "defer" in m.group(1) + m.group(3)) for m in _SCRIPT.finditer(content)]
    foot = [name for name, marker in MARKERS.items() if marker in content]
    blocking = any(not deferred for _, deferred in placed)
    now, later = set(), set()
    for name, deferred in placed:
        (later if deferred else now).update(script_needs(name))
    for name in ("shell.js", *foot, *(["ticker.js"] if ticker else [])):        # `shell.js` : en bas de toutes les pages
        later.update(script_needs(name))
    for group in (now, later):               # une dépendance peut en avoir une à son tour
        for name in list(group):
            group.update(script_needs(name))

    head = [{"static": "plural.js", "defer": not blocking}, {"url": data_url("ui", lang), "defer": not blocking}]
    own = _text_set(lang, strings) if strings else ""
    extra: dict[str, str] = {}
    if own:
        head.append({"url": data_url("textes", lang, own), "defer": not blocking})
    elif own is None and strings:
        common = _texts(lang, "")
        extra = {k: v for k, v in strings.items() if common.get(k) != v}
    head += [{"static": name, "defer": name not in now} for name in ("page_kit.js", "watch.js") if name in now | later]
    if "names.js" in now | later:
        defer = "names.js" not in now
        head += [{"url": data_url("noms", lang), "defer": defer}, {"static": "names.js", "defer": defer}]
    if "chart_kit.js" in now | later:
        head.append({"static": "chart_kit.js", "defer": "chart_kit.js" not in now})
    return {"head": head, "foot": foot, "extra_texts": extra, "kit": True, "mono": bool(MONO.search(content))}
