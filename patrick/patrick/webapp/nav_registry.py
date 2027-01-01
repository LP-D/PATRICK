"""feature/nav-categories-registry -- SEULE source de la navigation laterale
(`templates/base_v2.html`). Remplace les 12 liens `<a href="/...">` codes en
dur qui y vivaient. Documente dans docs/design/MASTER.md, section
"Navigation Registry".

Regle : toute page HTML servie par `webapp/app.py` est declaree ici --
soit comme entree de nav (`NavEntry.url`), soit comme route enfant d'une
entree (`NavEntry.child_routes`, page parametree non listee dans la nav :
detail d'un run, fiche cible...). Toute autre route GET doit correspondre a
`NON_PAGE_PREFIXES`/`NON_PAGE_ROUTES` (API JSON, fichiers, redirects).
`tests/webapp/test_nav_registry.py::test_no_orphan_page_route` echoue sinon.

Aucune logique de nav ailleurs : le template itere `nav_sections(path)`
(expose en global Jinja par `app.py`), rien d'autre.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache


@dataclass(frozen=True)
class NavCategory:
    key: str
    label: str        # libelle FR de repli (si `t` absent du contexte)
    label_key: str    # cle i18n.STRINGS


@dataclass(frozen=True)
class NavGroup:
    """Sous-dossier de l'arborescence (style explorateur de VS Code) : regroupe des entrees d'une meme categorie."""
    key: str
    category: str     # NavCategory.key
    label: str        # libelle FR de repli
    label_key: str    # cle i18n.STRINGS


@dataclass(frozen=True)
class NavEntry:
    slug: str
    label: str                  # libelle FR de repli
    url: str
    category: str               # NavCategory.key
    order: int                  # tri a l'interieur de la categorie
    label_key: str | None = None  # cle i18n.STRINGS, None = `label` tel quel
    child_routes: tuple[str, ...] = ()  # patterns FastAPI des pages enfants
    group: str = ""             # NavGroup.key ; vide = feuille directement sous la categorie


# Ordre fixe, jamais trie : c'est l'ordre des sections dans la sidebar.
CATEGORIES: tuple[NavCategory, ...] = (
    NavCategory("pilotage", "Pilotage", "nav_cat_pilotage"),
    NavCategory("modeles", "Modèles", "nav_cat_models"),
    NavCategory("classes_actifs", "Classes d'actifs", "nav_cat_classes_actifs"),
    NavCategory("simulation", "Simulation", "nav_cat_simulation"),
    NavCategory("patrimoine", "Patrimoine", "nav_cat_patrimoine"),
    NavCategory("connaissances", "Connaissances", "nav_cat_connaissances"),
)

# Sous-dossiers de l'arborescence. Un dossier prend la place de sa premiere entree (plus petit `order`) dans sa categorie ;
# une entree sans `group` est une feuille posee directement sous la categorie.
GROUPS: tuple[NavGroup, ...] = (
    NavGroup("suivi", "pilotage", "Suivi des modèles", "nav_grp_suivi"),
    NavGroup("signaux", "pilotage", "Signaux", "nav_grp_signaux"),
    NavGroup("recherche", "pilotage", "Recherche", "nav_grp_recherche"),
    NavGroup("marches", "classes_actifs", "Marchés", "nav_grp_marches"),
)

NAV_ENTRIES: tuple[NavEntry, ...] = (
    # PILOTAGE -- piloter la station : vue d'ensemble, suivi des modeles, signaux, recherche, sante des donnees.
    NavEntry("synthese", "Synthèse", "/", "pilotage", 10, "nav_home", child_routes=("/a-faire/{key}",)),
    # Historique = la liste des runs ET leurs analyses (vue « Analyses » : carte cible x horizon, scores par algorithme, nuage RL) ;
    # la page d'analyse d'un run et la comparaison detaillee en dependent.
    NavEntry("runs", "Historique", "/runs", "pilotage", 20, "nav_runs", group="suivi",
             child_routes=("/runs/{run_id}", "/runs/{run_id}/detail", "/compare-runs",
                           "/runs/{run_id}/analyse", "/analyses/comparer")),
    NavEntry("models_registry", "Registre de modèles", "/modeles", "pilotage", 21, "nav_models_registry", group="suivi",
             child_routes=("/modeles/fiche",)),
    NavEntry("guardrails", "Garde-fous", "/garde-fous", "pilotage", 22, "nav_guardrails", group="suivi",
             child_routes=("/sante-statistique",)),
    NavEntry("predictions", "Prédictions", "/predictions", "pilotage", 30, "nav_predictions", group="signaux"),
    NavEntry("drift", "Dérive", "/derive", "pilotage", 31, "nav_drift", group="signaux"),
    NavEntry("journal", "Journal", "/journal", "pilotage", 32, "nav_journal", group="signaux", child_routes=("/decisions",)),
    NavEntry("live_board", "Résultat réel", "/reel", "pilotage", 33, "nav_live_board", group="signaux"),
    NavEntry("analysis", "Séries & modèles", "/analysis", "pilotage", 40, "nav_analysis", group="recherche",
             child_routes=("/variables",)),
    NavEntry("exploration", "Exploration", "/exploration", "pilotage", 42, "nav_exploration", group="recherche"),
    NavEntry("econometrics", "Économétrie", "/econometrie", "pilotage", 43, "nav_econometrics", group="recherche"),
    NavEntry("news", "News", "/news", "pilotage", 44, "nav_news", group="recherche"),
    NavEntry("carnet", "Carnet", "/carnet", "pilotage", 45, "nav_carnet", group="recherche"),
    NavEntry("earnings", "Résultats", "/resultats", "pilotage", 46, "nav_earnings", group="recherche",
             child_routes=("/resultats/titre/{symbol}", "/resultats/evenement")),
    NavEntry("donnees", "Données", "/donnees", "pilotage", 50, "nav_donnees",
             child_routes=("/data-quality", "/audit-fuite")),
    # Écrans côte à côte : plusieurs pages de l'application affichées en même temps, dans des volets (dispositions de type Windows).
    NavEntry("split", "Côte à côte", "/split", "pilotage", 60, "nav_split"),
    # MODELES -- cadrer et lancer l'entrainement, une page par famille : machine learning (arbres, boosting),
    # deep learning (reseaux de neurones, memes runs que le ML), reinforcement learning (agent qui apprend une position).
    NavEntry("ml", "Machine learning", "/ml", "modeles", 10, "nav_ml"),
    NavEntry("dl", "Deep learning", "/dl", "modeles", 20, "nav_dl"),
    NavEntry("rl", "Reinforcement learning", "/rl", "modeles", 30, "nav_rl"),
    NavEntry("hypotheses", "Hypothèses", "/hypotheses", "modeles", 40, "nav_hypotheses"),          # D42
    # CLASSES D'ACTIFS -- ce que PATRICK modelise, par famille de sous-jacents.
    NavEntry("universe", "Univers", "/universe", "classes_actifs", 10, "nav_universe",
             child_routes=("/targets/{ticker}",)),
    # /portfolio = agregation de signaux par classe d'actifs + allocation HRP
    # sur l'univers PATRICK : vue cross-actifs, pas gestion patrimoniale.
    NavEntry("portfolio", "Portefeuille", "/portfolio", "classes_actifs", 11, "nav_portfolio"),
    NavEntry("equity", "Equity", "/equity", "classes_actifs", 20, "nav_equity", group="marches"),
    NavEntry("fundamentals", "Fondamentaux", "/fondamentaux", "classes_actifs", 21, "nav_fundamentals", group="marches"),
    NavEntry("indices", "Indices", "/indices", "classes_actifs", 22, "nav_indices", group="marches"),
    NavEntry("crypto", "Cryptos", "/crypto", "classes_actifs", 24, "nav_crypto", group="marches"),
    NavEntry("fx", "Devises", "/fx", "classes_actifs", 26, "nav_fx", group="marches"),
    NavEntry("rates", "Taux & crédit", "/rates", "classes_actifs", 28, "nav_rates", group="marches"),
    NavEntry("commodities", "Matières premières", "/commodities", "classes_actifs", 30, "nav_commodities", group="marches"),
    NavEntry("etfs", "ETF", "/etfs", "classes_actifs", 32, "nav_etfs", group="marches"),
    NavEntry("volatility", "Volatilité", "/volatilite", "classes_actifs", 34, "nav_volatility", group="marches"),
    NavEntry("macro", "Macro (FRED)", "/macro", "classes_actifs", 40, "nav_macro", group="marches"),
    # SIMULATION -- ouvrir des positions fictives (ticket d'ordres) puis suivre les strategies du fonds.
    NavEntry("simulate", "Simulation", "/simulate", "simulation", 10, "nav_simulate"),
    NavEntry("fonds", "Fonds", "/fonds", "simulation", 20, "nav_fonds"),
    # Placements : import de VL de fonds, allocations optimales, test hors échantillon et scénarios à plusieurs années (patrick/placements/).
    NavEntry("placements", "Placements", "/placements", "simulation", 30, "nav_placements"),
    # Stratégies : laboratoire « acheter avant / vendre après un événement » et straddles autour des résultats (patrick/strategylab/).
    NavEntry("strategies", "Stratégies", "/strategies", "simulation", 40, "nav_strategies"),
    # PATRIMOINE -- comptes reels et fictifs (PEA, CTO, AV, livret, DAT) et
    # leurs mouvements (roadmap bloc 4, webapp/routes/wealth.py). URLs a plat
    # (`/mouvements`, pas `/patrimoine/mouvements`) : l'etat actif est par
    # prefixe, une page enfant allumerait aussi `/patrimoine`.
    NavEntry("patrimoine", "Comptes", "/patrimoine", "patrimoine", 10, "nav_patrimoine",
             child_routes=("/patrimoine/comptes/{account_id}",)),
    NavEntry("mouvements", "Mouvements", "/mouvements", "patrimoine", 20, "nav_mouvements"),
    NavEntry("risque", "Risque", "/risque", "patrimoine", 30, "nav_risque"),
    # CONNAISSANCES -- apprendre : parcours du debutant a l'avance, cours detailles, dictionnaire du quant.
    NavEntry("knowledge_hub", "Parcours", "/connaissances", "connaissances", 10, "nav_knowledge_hub"),
    NavEntry("knowledge_courses", "Cours", "/connaissances/cours", "connaissances", 20, "nav_knowledge_courses",
             child_routes=("/connaissances/cours/{slug}",)),
    NavEntry("knowledge_dictionary", "Dictionnaire", "/connaissances/dictionnaire", "connaissances", 30, "nav_knowledge_dictionary"),
)

# Pages d'USAGE de l'application (pas des classes d'analyse) : hors des 4 categories, elles ont leur propre
# bouton en pied de barre laterale (engrenage) et figurent dans la palette de commandes.
UTILITY_ENTRIES: tuple[NavEntry, ...] = (
    NavEntry("settings", "Réglages", "/reglages", "utility", 10, "nav_settings"),
    NavEntry("health", "Santé", "/sante", "utility", 15, "nav_health", child_routes=("/sante/rapport/{name}", "/diagnostics")),
)


@dataclass(frozen=True)
class PageTab:
    """Un onglet entre pages sœurs (ADR 0052) : même sujet, deux lectures. Chaque page garde son adresse."""
    url: str
    label: str
    label_key: str


# Pages sœurs réunies sous UNE entrée du menu (la première) ; les autres sont ses `child_routes` et restent dans la palette Ctrl K et dans
# le choix des volets de /split. Avant, chacune avait sa ligne dans la barre latérale, le menu en blocs et la palette.
PAGE_TABS: tuple[tuple[PageTab, ...], ...] = (
    (PageTab("/garde-fous", "Garde-fous", "nav_guardrails"), PageTab("/sante-statistique", "Santé statistique", "nav_stat_health")),
    (PageTab("/journal", "Prédictions", "nav_tab_predictions_journal"), PageTab("/decisions", "Mes décisions", "nav_decisions")),
    (PageTab("/analysis", "Modèles finaux", "nav_tab_final_models"), PageTab("/variables", "Variables, run par run", "nav_tab_variables")),
    (PageTab("/donnees", "Explorer", "nav_tab_data_explorer"), PageTab("/data-quality", "Qualité des données", "nav_data_quality"),
     PageTab("/audit-fuite", "Audit de fuite", "nav_leak_audit")),
    (PageTab("/sante", "Santé", "nav_health"), PageTab("/diagnostics", "Diagnostics", "nav_diagnostics")),
)

# Routes GET qui ne sont PAS des pages (JSON, fichiers, redirects).
NON_PAGE_PREFIXES: tuple[str, ...] = ("/api/", "/static", "/set-lang/", "/fragments/")
NON_PAGE_ROUTES: frozenset[str] = frozenset({
    "/healthz",                 # état du serveur en JSON (AM27 du 25/11)
    "/runs/{run_id}/status",
    "/runs/{run_id}/panel",
    "/runs/{run_id}/results",
    "/runs/{run_id}/download/{artifact}",
    "/runs/{run_id}/analyse/export",   # rapport HTML autonome (téléchargement)
    "/sante/rapport/{name}.pdf",      # rapport hebdomadaire en PDF (téléchargement, A16)
    "/launch",                  # redirection permanente vers /ml (ancien poste de lancement, liens et marque-pages conserves)
    "/patrimoine-simulation",   # redirection permanente vers /fonds (ancienne page « Simulateur patrimoine »)
    "/equities",                # redirection permanente vers /equity (ancienne page « Actions individuelles »)
    "/data-freshness",          # redirection permanente vers /universe (page « Fraîcheur » fusionnée avec l'Univers)
    "/vocabulary",              # redirection permanente vers /connaissances/dictionnaire (mêmes termes, mêmes ancres `#term-…`)
    "/analyses",                # redirection permanente vers /runs?vue=analyses (page « Analyses » fusionnée avec l'Historique)
})


def entries_for(category: str) -> list[NavEntry]:
    return sorted((e for e in NAV_ENTRIES if e.category == category), key=lambda e: e.order)


def registered_routes() -> list[str]:
    """Toutes les routes de page connues du registre (entrees + enfants)."""
    return [r for e in (*NAV_ENTRIES, *UTILITY_ENTRIES) for r in (e.url, *e.child_routes)]


def is_non_page_route(path: str) -> bool:
    return path in NON_PAGE_ROUTES or path.startswith(NON_PAGE_PREFIXES)


_PARAM = re.compile(r"\{[^/}]+\}")


@cache
def _child_pattern(route: str) -> re.Pattern[str]:
    """`/targets/{ticker}` -> motif qui reconnait `/targets/^VIX` (un segment par parametre)."""
    return re.compile("[^/]+".join(re.escape(part) for part in _PARAM.split(route)))


def is_active(entry: NavEntry, path: str) -> bool:
    """`/` en egalite stricte, les autres par prefixe de segment (`/runs` allume `/runs/{id}/detail`) ; une page enfant declaree dans
    `child_routes` allume aussi son entree (`/targets/^VIX` allume Univers, `/compare-runs` allume Historique)."""
    if entry.url == "/":
        return path == "/"
    if path == entry.url or any(_child_pattern(route).fullmatch(path) for route in entry.child_routes):
        return True
    if not path.startswith(entry.url + "/"):
        return False
    # par préfixe seulement si aucune entrée plus précise ne couvre la page (`/connaissances/cours/x` allume Cours, pas aussi Parcours)
    return not any(other.url != entry.url and other.url.startswith(entry.url + "/")
                   and (path == other.url or path.startswith(other.url + "/"))
                   for other in NAV_ENTRIES + UTILITY_ENTRIES)


def page_tabs(path: str) -> list[dict]:
    """Les onglets de la page `path` (vide si elle n'a pas de page sœur)."""
    group = next((g for g in PAGE_TABS if any(tab.url == path for tab in g)), ())
    return [{"url": tab.url, "label": tab.label, "label_key": tab.label_key, "active": tab.url == path} for tab in group]


def tab_pages() -> list[dict]:
    """Pages atteintes par un onglet seulement, à la forme des entrées de `nav_sections` : la palette et /split les proposent encore."""
    listed = {e.url for e in (*NAV_ENTRIES, *UTILITY_ENTRIES)}
    return [{"slug": tab.url.strip("/"), "url": tab.url, "label": tab.label, "label_key": tab.label_key, "active": False}
            for group in PAGE_TABS for tab in group if tab.url not in listed]


def page_urls() -> list[str]:
    """Toutes les pages sans paramètre : entrées, pages d'usage et onglets (contrôles de qualité page par page)."""
    return sorted({e.url for e in (*NAV_ENTRIES, *UTILITY_ENTRIES)} | {tab.url for group in PAGE_TABS for tab in group})


def labelled_pages(t: Callable[[str], str], path: str = "") -> list[dict[str, str]]:
    """Toutes les pages sans paramètre, dans l'ordre de la navigation : `url`, `label`, `group` (titre de la section, ou PATRICK)."""
    def page(entry: dict, group: str) -> dict[str, str]:
        return {"url": entry["url"], "label": t(entry["label_key"]) if entry["label_key"] else entry["label"], "group": group}
    return [page(e, t(section["label_key"])) for section in nav_sections(path) for e in section["entries"]] + \
           [page(e, "PATRICK") for e in (*tab_pages(), *utility_links(path))]


def utility_links(path: str) -> list[dict]:
    """Pages d'usage (Réglages) pour le pied de barre laterale : meme forme que les entrees de `nav_sections`."""
    return [{"slug": e.slug, "url": e.url, "label": e.label, "label_key": e.label_key,
             "active": is_active(e, path)} for e in sorted(UTILITY_ENTRIES, key=lambda e: e.order)]


def _node(e: NavEntry, path: str) -> dict:
    return {"slug": e.slug, "url": e.url, "label": e.label, "label_key": e.label_key, "active": is_active(e, path)}


def _tree(category: str, entries: list[NavEntry], path: str) -> list[dict]:
    """Arbre d'une categorie : feuilles et dossiers (`NavGroup`) dans l'ordre des entrees ; un dossier prend la place de sa premiere
    entree. `active` d'un dossier = il contient la page courante (il s'ouvre alors tout seul)."""
    groups = {g.key: g for g in GROUPS if g.category == category}
    nodes: list[dict] = []
    folders: dict[str, dict] = {}
    for e in entries:
        leaf = _node(e, path)
        g = groups.get(e.group)
        if g is None:
            nodes.append({"type": "leaf", **leaf})
            continue
        folder = folders.get(g.key)
        if folder is None:
            folder = {"type": "folder", "key": f"{category}/{g.key}", "label": g.label, "label_key": g.label_key,
                      "entries": [], "active": False}
            folders[g.key] = folder
            nodes.append(folder)
        folder["entries"].append(leaf)
        folder["active"] = folder["active"] or leaf["active"]
    return nodes


def nav_sections(path: str) -> list[dict]:
    """Structure consommee par base_v2.html. Une categorie sans entree n'est pas rendue (pas d'en-tete orphelin).
    `entries` : liste plate de toutes les entrees (palette de commandes, etat actif) ; `nodes` : la meme chose en arbre
    (feuilles et dossiers) pour la barre laterale."""
    sections = []
    for cat in CATEGORIES:
        entries = entries_for(cat.key)
        if not entries:
            continue
        sections.append({
            "key": cat.key,
            "label": cat.label,
            "label_key": cat.label_key,
            "entries": [_node(e, path) for e in entries],
            "nodes": _tree(cat.key, entries, path),
        })
    return sections
