"""IV14 : une classe des feuilles de style est écrite telle quelle dans un gabarit, un script ou un module, ou fabriquée par eux (`"alloc-" + i`,
`ng-c{{ n }}`). Sinon elle est orpheline : la règle part avec ce qui l'utilisait."""
from __future__ import annotations

import re
from pathlib import Path

from patrick import webapp

PACKAGE = Path(webapp.__file__).parents[1]
# Un début de nom suivi d'une valeur calculée : concaténation (JavaScript, Jinja), gabarit de texte, f-string.
BUILT = re.compile(r"([A-Za-z_][\w-]*)(?:[\"'`]\s*[+~]|\$\{|\{\{|\{%|\{[a-z_.(]|%[sd])")


def _classes(css: str) -> set[str]:
    css = re.sub(r"/\*.*?\*/|url\([^)]*\)|\"[^\"]*\"", "", css, flags=re.DOTALL)
    return {name for selector in re.findall(r"([^{}]+)\{", css) if not selector.strip().startswith("@")
            for name in re.findall(r"\.(-?[A-Za-z_][\w-]*)", selector)}


def test_every_styled_class_is_used_or_built_by_the_code():
    code = "\n".join(p.read_text(encoding="utf-8") for p in PACKAGE.rglob("*") if p.suffix in (".html", ".js", ".py"))
    written, built = set(re.findall(r"[A-Za-z_][\w-]*", code)), set(BUILT.findall(code))
    styled = set().union(*(_classes(p.read_text(encoding="utf-8")) for p in PACKAGE.glob("webapp/static/*.css")))
    assert len(styled) > 1000                                             # la lecture des feuilles a bien trouvé les classes
    orphans = {c for c in styled - written if not any(c[:i] in built for i in range(2, len(c)))}
    assert not orphans
