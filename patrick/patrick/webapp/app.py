"""`patrick`'s web interface: builds a `RunConfig` from a form (replaces
manual YAML editing), launches `run_pipeline` in the background, and
displays progress + leaderboard in the browser. User-facing strings (HTTP
error details, template labels) stay in French, matching the rest of the
web interface.
"""
from __future__ import annotations

import contextlib
import functools
import gzip
import hashlib
import html
import json
import logging
import math
import os
import re
import sqlite3
import threading
import uuid
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode, urlparse

import jinja2
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import (
    http_exception_handler as default_http_exception_handler,
)
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from markupsafe import Markup
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from patrick.config import asset_classes, dl_profiles, training_profiles
from patrick.config import defaults as D
from patrick.config import equity_universe as EQ
from patrick.config.schema import RunConfig
from patrick.config.target_label import is_value_label
from patrick.config.targets import (
    is_launchable,
    is_withdrawn_target,
    non_target_reason,
    withdrawn_note,
)
from patrick.core import paths, request_timing
from patrick.core import settings as settings_store
from patrick.core.clock import utc_now, utc_today
from patrick.core.lazy import lazy_module
from patrick.data import session_calendar
from patrick.features import equity_context, guida, parametric_parallel
from patrick.fund import families as fund_families
from patrick.live import refresh as live_refresh
from patrick.pipeline import parallel as scan_parallel
from patrick.rl import history as rl_history
from patrick.system import priority
from patrick.tracking import champions as trackchampions
from patrick.tracking import (
    class_balance,
    class_overview,
    data_health,
    memo,
    method_tags,
    no_signal,
    pooled_signal,
    recent_launches,
    retrain_advisor,
)
from patrick.tracking import db as trackdb
from patrick.tracking import history as trackhistory
from patrick.tracking import home as trackhome
from patrick.tracking import kpi_summary as trackkpi
from patrick.tracking import portfolio as trackportfolio
from patrick.tracking import trial_budget as trialbudget
from patrick.validation import equity_sufficiency, feasibility, metric_panel, suspicion
from patrick.validation.placebo import placebo_verdict
from patrick.webapp import (
    alerts,
    amplitude,
    asset_stats,
    asset_view,
    auto_update,
    cached_views,
    forms,
    forms_rl,
    fund_visuals,
    home_board,
    home_tiles,
    icons,
    instant,
    instrument_profile,
    instruments,
    launch_batches,
    live_edge_view,
    market_data,
    market_regime,
    nav_registry,
    numfmt,
    page_assets,
    predictions_snapshot,
    progress_steps,
    rl_compare,
    run_manager,
    run_stream,
    security,
    shap_chart,
    since_visit,
    sparks,
    stats_help,
    todo_actions,
    view_cache,
    visual_tags,
)
from patrick.webapp.glossary.core import GLOSSARY, TERM_LABEL_KEYS
from patrick.webapp.i18n import core as i18n
from patrick.webapp.i18n import server as i18n_server
from patrick.webapp.routes import (
    analysis as analysis_routes,
)
from patrick.webapp.routes import (
    assets as assets_routes,
)
from patrick.webapp.routes import (
    data as data_routes,
)
from patrick.webapp.routes import (
    decisions as decisions_routes,
)
from patrick.webapp.routes import (
    earnings as earnings_routes,
)
from patrick.webapp.routes import (
    econometrics as econometrics_routes,
)
from patrick.webapp.routes import (
    exploration as exploration_routes,
)
from patrick.webapp.routes import (
    fund as fund_routes,
)
from patrick.webapp.routes import (
    fundamentals as fundamentals_routes,
)
from patrick.webapp.routes import (
    hypotheses as hypotheses_routes,
)
from patrick.webapp.routes import (
    knowledge as knowledge_routes,
)
from patrick.webapp.routes import (
    macro as macro_routes,
)
from patrick.webapp.routes import (
    news as news_routes,
)
from patrick.webapp.routes import (
    phase9 as phase9_routes,
)
from patrick.webapp.routes import (
    placements as placements_routes,
)
from patrick.webapp.routes import (
    queue as queue_routes,
)
from patrick.webapp.routes import (
    risk as risk_routes,
)
from patrick.webapp.routes import (
    rl as rl_routes,
)
from patrick.webapp.routes import (
    settings as settings_routes,
)
from patrick.webapp.routes import (
    strategies as strategies_routes,
)
from patrick.webapp.routes import (
    volatility as volatility_routes,
)
from patrick.webapp.routes import (
    wealth as wealth_routes,
)
from patrick.webapp.routes import (
    workbench as workbench_routes,
)

logger = logging.getLogger(__name__)

# feature/ticker-stats-panel: the two DEFAULT_TARGET_GROUPS keys backing
# `/commodities` and `/macro` -- named once here rather than re-typed at
# each call site (route + tests both need the exact same key).

# P9 -- French display labels for `run_phase_timing` phases (migration
# 0016/0017), used by the `/targets/{ticker}` drift chart legend. Kept here
# (not `i18n.STRINGS`, English-translated) rather than there: these are
# internal pipeline-phase names, not user-facing copy that needs an English
# rendering -- same "hardcode the French label" convention `target.html`
# already uses for its own section titles/hints.
PHASE_LABELS = {
    "ingestion": "Ingestion",
    "pool_construction": "Construction du pool",
    "scan": "Scan (walk-forward / CPCV)",
    "tuning": "Tuning (Optuna)",
    "stability": "Stabilité de sélection",
    "holdout_diagnostic": "Diagnostic holdout",
    "export": "Export",
}

def _validate_alpha(value: float, name: str) -> float:
    """flexibility-gaps Gap 2/Gap 4: bounds guard shared by every
    significance-level query param on this module (`?dm_alpha=` on
    `/predictions`/`/runs/{run_id}/detail`, `?fdr_alpha=` on
    `/runs/{run_id}/detail`/`/targets/{ticker}`/`/`) -- a p-value/FDR
    threshold only means something as a probability strictly between 0 and
    1."""
    if not (0.0 < value < 1.0):
        raise HTTPException(
            status_code=400,
            detail=f"{name} doit être strictement compris entre 0 et 1 (reçu {value}).",
        )
    return value


BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="PATRICK")
# Toutes les routes (présentes et futures) : hôte local obligatoire, pas de requête venue d'un autre site.
app.add_middleware(security.LocalGuardMiddleware)
app.add_middleware(i18n.LangMiddleware)
# Pages de 100 à 700 Ko de HTML : compressées (le navigateur décompresse en quelques ms).
app.add_middleware(GZipMiddleware, minimum_size=2000)
# Chaque page demandée est notée : la passe live de l'app (des heures de calcul) attend qu'on ait fini de naviguer (`priority.wait_for_idle`).
app.add_middleware(priority.NavigationActivity)
# En-tête `Server-Timing` (base, rendu, calcul) et requêtes SQL lentes au journal, avec leur route.
app.add_middleware(request_timing.TimingMiddleware)


class _RevalidatedStaticFiles(StaticFiles):
    """Fichiers statiques : trois régimes de cache.

    - URL versionnée (`/static/app.js?v=3fa9c1d2`, voir `asset()`) : `immutable`, une semaine d'économie de requêtes par page — l'URL change
      dès que le fichier change, donc jamais de script périmé ;
    - polices (`/static/fonts/…`) : cache long, jamais modifiées sur place ;
    - le reste (URL sans version, ancien marque-page, JS dynamique) : `no-cache`, le navigateur revalide (réponse 304) avant chaque usage.
      Sans cet en-tête il réutilise le fichier de façon heuristique, et un script modifié par une mise à jour reste ancien pendant des
      heures (vu le 2026-10-09 sur `lazy.js`)."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200 and (b"v=" in scope.get("query_string", b"") or path.replace("\\", "/").startswith("fonts/")):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        if response.status_code == 200 and path.endswith((".js", ".css")):
            response = await self._packed(response, scope)
        return response

    async def _packed(self, response, scope):
        """RA13 : scripts et styles compressés une seule fois par version de fichier, puis gardés en mémoire (moins de 0,5 Mo en tout), au lieu
        de l'être à chaque réponse. Jamais de `.gz` écrit à côté du fichier : le dossier est celui que la mise à jour automatique compare."""
        response.headers["Vary"] = "Accept-Encoding"
        file = getattr(response, "path", None)
        accepted = next((v for k, v in scope["headers"] if k == b"accept-encoding"), b"")
        if scope["method"] != "GET" or file is None or b"gzip" not in accepted:
            return response
        st = response.stat_result
        stamp = (st.st_mtime_ns, st.st_size)
        known = _PACKED.get(str(file))
        if known is None or known[0] != stamp:
            data = await run_in_threadpool(lambda: gzip.compress(Path(file).read_bytes(), 9, mtime=0))
            known = _PACKED[str(file)] = (stamp, data)
        headers = {k: v for k, v in response.headers.items() if k not in ("content-length", "accept-ranges")}
        return Response(known[1], headers={**headers, "Content-Encoding": "gzip"})


_PACKED: dict[str, tuple[tuple[int, int], bytes]] = {}
_ASSET_VERSIONS: dict[str, tuple[tuple[int, int], str]] = {}


def asset(path: str) -> str:
    """URL d'un fichier statique avec sa version (`?v=…`, empreinte de la date et de la taille du fichier) : le navigateur le garde sans
    jamais revalider tant qu'il ne change pas. Utilisé par les gabarits (`{{ asset('app.js') }}`)."""
    try:
        st = (BASE_DIR / "static" / path).stat()
    except OSError:
        return f"/static/{path}"
    stamp = (st.st_mtime_ns, st.st_size)
    known = _ASSET_VERSIONS.get(path)
    if known is None or known[0] != stamp:
        known = (stamp, hashlib.blake2s(repr(stamp).encode(), digest_size=4).hexdigest())
        _ASSET_VERSIONS[path] = known
    return f"/static/{path}?v={known[1]}"


@functools.lru_cache(maxsize=1)
def _app_build() -> str:
    """Version en service, lue une fois par démarrage : elle range les mesures de vitesse du navigateur (`static/vitals.js`)."""
    from patrick.desktop import update

    return (update.installed_commit() or "?")[:8]


@app.get("/api/ui-data/{name}.js", include_in_schema=False)
def ui_data(name: str, lang: str = i18n.DEFAULT_LANG, page: str = "", v: str = ""):
    """Données communes des scripts (textes, glossaire, palette, noms) : `webapp/page_assets.py`. Gardées un an par le navigateur tant que
    l'empreinte de l'adresse est celle du contenu servi."""
    text = page_assets.body(name, lang, page)
    if text is None:
        raise HTTPException(status_code=404, detail="Fichier inconnu")
    cache = "public, max-age=31536000, immutable" if v == page_assets.version(text) else "no-cache"
    return Response(text, media_type="text/javascript", headers={"Cache-Control": cache})


app.mount("/static", _RevalidatedStaticFiles(directory=str(BASE_DIR / "static")), name="static")
class _TimedTemplate(jinja2.Template):
    def render(self, *args, **kwargs):
        with request_timing.rendering():
            return super().render(*args, **kwargs)


_KEPT_SPACES = re.compile(r"(<(pre|textarea)\b.*?</\2>)", re.DOTALL)


def _squeeze(html: str) -> Markup:
    """`{% filter squeeze %}` : une suite de blancs qui contient un retour à la ligne devient un seul retour à la ligne (même rendu : le navigateur
    n'en garde qu'un), sauf dans <pre> et <textarea>. L'indentation des gabarits faisait un tiers du poids de /ml (PE4)."""
    parts = _KEPT_SPACES.split(str(html))
    return Markup("".join(re.sub(r"\s*\n\s*", "\n", part) if i % 3 == 0 else part for i, part in enumerate(parts) if i % 3 != 2))


templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.template_class = _TimedTemplate
# feature/nav-categories-registry: sidebar built from the registry only
# (base_v2.html iterates `nav_sections(request.url.path)`).
templates.env.globals["nav_sections"] = nav_registry.nav_sections
templates.env.globals["page_urls"] = nav_registry.page_urls
templates.env.globals["utility_links"] = nav_registry.utility_links
templates.env.globals["page_tabs"] = nav_registry.page_tabs
# Bandeau défilant des plus fortes variations (base_v2.html, sur toutes les pages) : lu dans le cache en mémoire de `alerts`,
# jamais recalculé à l'affichage.
templates.env.globals["movers_snapshot"] = alerts.get_cached
templates.env.globals["world_map"] = alerts.world_map
# Design system v3: inline Lucide SVG icons (webapp/icons.py).
templates.env.globals["icon"] = icons.icon
templates.env.filters["squeeze"] = _squeeze
# visuels des fonds calculés côté serveur (VI2, VI6, 26/11)
templates.env.globals["fund_tiles"] = fund_visuals.position_tiles
templates.env.globals["fund_scatter"] = fund_visuals.risk_return_points
templates.env.globals["fund_families"] = fund_families.group
templates.env.globals["ui_t"] = i18n.ui_t
# A27 : la carte « Questions sur ce run » n'existe que si une clé Claude est posée (API payante à part, désactivée par défaut).
def _run_qa_enabled() -> bool:
    from patrick.analysis import run_qa
    return run_qa.enabled()


templates.env.globals["run_qa_enabled"] = _run_qa_enabled


# VI9 : poids des familles de variables pli par pli (page d'un run), lu dans la matrice de stabilité déjà chargée.
def _families_by_fold(pairwise):
    from patrick.analysis import sec_meta
    return sec_meta.families_by_fold(pairwise)


templates.env.globals["families_by_fold"] = _families_by_fold
# VI15 : mini-courbes des tableaux de /runs et /predictions (SVG écrit côté serveur, `webapp/sparks.py`)
templates.env.globals["spark"] = sparks.spark
# Noms d'affichage des instruments (webapp/instruments.py) : `{{ symbole | iname }}` (texte) ou `| iname_tip` (texte + symbole au survol).
deep_models = lazy_module("patrick.models.deep")   # A48 (200 idées) : sklearn et torch ne sont lus qu'à la première vérification
templates.env.filters["iname"] = instruments.display
templates.env.filters["iname_short"] = instruments.name_of     # le nom seul, sans genre (« S&P 500 »)
templates.env.filters["algo_tag"] = visual_tags.algo_tag      # VI21 : une couleur fixe par famille de modèle
templates.env.filters["iclass"] = visual_tags.iclass          # VI22 : badge de classe d'actifs devant un nom
templates.env.filters["iname_tip"] = instruments.display_with_tip
templates.env.filters["iname_h"] = instruments.display_html
templates.env.filters["iname_h"] = instruments.display_html
templates.env.globals["instrument_names"] = instruments.names_for_browser
templates.env.globals["instr_name"] = instruments.display_instrument
templates.env.globals["asset"] = asset
templates.env.globals["page_scripts"] = page_assets.for_page
templates.env.globals["app_build"] = _app_build
templates.env.globals["page_layout"] = instant.layout
templates.env.globals["nav_icon"] = icons.nav_icon
# 252/504/756-day horizons are descriptive (decisions of 2026-09-26 and ADR 0045): labelled everywhere.
templates.env.globals["descriptive_horizons"] = D.DESCRIPTIVE_HORIZONS
# Bandeau « disque de données introuvable » (base_v2.html, sur toutes les pages) : relu à chaque affichage.
templates.env.globals["data_root_missing"] = paths.data_root_missing
# Panneau de métriques d'un modèle (ADR 0023) : AUC de direction · Brier · MCC · bonne direction, partout et dans cet ordre.
templates.env.globals["PANEL_KEYS"] = metric_panel.PANEL_KEYS
templates.env.globals["VALUE_PANEL_KEYS"] = metric_panel.VALUE_PANEL_KEYS          # valeur exacte (ADR 0032)
templates.env.globals["VALUE_EXTRA_KEYS"] = metric_panel.VALUE_EXTRA_KEYS
templates.env.globals["panel_keys_for"] = metric_panel.keys_for
templates.env.globals["panel_cells"] = metric_panel.cells
templates.env.globals["panel_heads"] = metric_panel.heads
templates.env.globals["panel_best"] = metric_panel.best_of
@pass_context
def _pmfmt_filter(context, value, key):
    """Une mesure de modèle. AUC, Brier et MCC gardent le point décimal des articles ; un pourcentage s'écrit comme tous ceux de la page."""
    text = metric_panel.fmt(key, value)
    return text.replace(".", ",") if text.endswith("%") and (context.get("lang") or i18n.DEFAULT_LANG) != "en" else text


templates.env.filters["pmfmt"] = _pmfmt_filter


def _horizon_label(h) -> str:
    """« 5j » (FR) / « 5d » (EN), suivi de « descriptif » pour les horizons descriptifs."""
    day = i18n.ui_t("day_suffix")
    try:
        return f"{h}{day} · {i18n.ui_t('lg_descriptive')}" if int(h) in D.DESCRIPTIVE_HORIZONS else f"{h}{day}"
    except (TypeError, ValueError):
        return f"{h}{day}"


def run_status_label(status) -> str:
    """État d'un run dans la langue de la requête (« done » -> « terminé ») ; un état inconnu s'affiche tel quel."""
    key = f"run_st_{status}"
    return i18n.ui_t(key) if key in i18n.STRINGS else str(status or "—")


templates.env.filters["hlabel"] = _horizon_label
templates.env.filters["run_status"] = run_status_label          # « done » en base, « terminé » à l'écran (langue de la requête)


@pass_context
def _tx_filter(context, text):
    """`{{ message | tx }}` : message produit côté serveur, traduit dans la langue de la page (voir `i18n/server.py`)."""
    return i18n_server.translate(text, context.get("lang") or i18n.DEFAULT_LANG)


templates.env.filters["tx"] = _tx_filter


@pass_context
def _num_filter(context, value, digits: int = 2, signed: bool = False, unit: str | None = None, scale: float = 1.0):
    """`{{ v | num(1, unit="%", scale=100) }}` : nombre aux séparateurs de la langue de la page (D23, `webapp/numfmt.py`)."""
    return numfmt.number(value, digits, context.get("lang") or i18n.DEFAULT_LANG, signed=signed, unit=unit, scale=scale)


templates.env.filters["num"] = _num_filter


@app.exception_handler(StarletteHTTPException)
async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Même réponse que le gestionnaire par défaut de FastAPI ; seul le message texte est traduit selon la langue du visiteur."""
    if isinstance(exc.detail, str):
        exc = StarletteHTTPException(status_code=exc.status_code, headers=getattr(exc, "headers", None),
                                     detail=i18n_server.translate(exc.detail, i18n.get_lang(request)))
    return await default_http_exception_handler(request, exc)


@app.exception_handler(paths.DataRootUnavailable)
async def _data_root_unavailable_handler(request: Request, exc: paths.DataRootUnavailable):
    """Disque de données débranché : un 503 expliqué (jamais un 500 muet, jamais un repli sur un autre disque)."""
    message = i18n_server.translate(str(exc), i18n.get_lang(request))
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": message}, status_code=503)
    return HTMLResponse(f"<!doctype html><meta charset=\"utf-8\"><title>PATRICK</title><p>{html.escape(message)}</p>",
                        status_code=503)


@app.exception_handler(Exception)
async def _unexpected_error_handler(request: Request, exc: Exception):
    """Erreur imprévue (IV18) : un identifiant court, le même à l'écran et dans le journal. Le détail technique reste dans le journal."""
    error_id = uuid.uuid4().hex[:8]
    logger.error("erreur %s : %s %s", error_id, request.method, request.url.path, exc_info=exc)
    t = i18n.translator(i18n.get_lang(request))
    headers = {"X-Error-Id": error_id}
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": t("err_unexpected", id=error_id), "error_id": error_id}, status_code=500, headers=headers)
    return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta name="color-scheme" content="light dark">'
                        '<title>PATRICK</title><body style="max-width:40rem;margin:4rem auto;padding:0 1rem;font-family:system-ui,sans-serif;line-height:1.5">'
                        f'<h1>{html.escape(t("err_title"))}</h1><p>{html.escape(t("err_hint"))}</p>'
                        f'<p><input readonly size="10" value="{error_id}" aria-label="{html.escape(t("err_id"))}" onfocus="this.select()"></p>'
                        f'<p><a href="/diagnostics">{html.escape(t("err_log"))}</a> · <a href="/">{html.escape(t("nav_home"))}</a></p>', status_code=500, headers=headers)


def _translated_errors(request: Request, errors: list[str]) -> list[str]:
    lang = i18n.get_lang(request)
    return [i18n_server.translate(e, lang) for e in errors]

FORM_OPTIONS = {
    "all_families": forms.ALL_FEATURE_FAMILIES,
    "all_samplers": forms.ALL_SAMPLERS,
    "all_algos": forms.ALL_ALGOS,
    "all_vol_models": forms.ALL_VOL_MODELS,
    "all_horizons": forms.ALL_HORIZONS,
    "vol_model_labels": forms.VOL_MODEL_LABELS,
    "selection_methods": ["shap", "rfe", "lasso", "mda_cluster", "knockoff"],
    "calibration_methods": D.CALIBRATION_METHODS,
    "optional_feature_flags": D.OPTIONAL_FEATURE_FLAGS,
    "target_groups": forms.TARGET_GROUPS,
    # Phase 1 (feature/hyperparams-ui): drives the "Bornes Optuna" section --
    # one [low, high] input pair per (algo, hyperparameter), pre-filled from
    # `view.optuna_bounds` (see `forms.to_view`).
    "optuna_param_specs": D.OPTUNA_PARAM_SPECS,
    # Phase 3 (feature/hyperparams-lookbacks): drives the "Lookbacks
    # technical" section -- one comma-separated `<input>` per
    # `features/technical.py` function, pre-filled from
    # `view.technical_lookbacks` (see `forms.to_view`).
    "technical_lookback_fields": forms.TECHNICAL_LOOKBACK_FIELDS,
    "technical_lookback_bounds": D.TECHNICAL_LOOKBACK_BOUNDS,
}


@app.on_event("startup")
def _on_startup() -> None:
    # Première installation : crée / migre la base AVANT de lancer les fils d'arrière-plan, sinon ils se disputent
    # la création du fichier (« database is locked » dans le journal).
    try:
        trackdb.connect().close()
    except (sqlite3.Error, OSError):
        pass
    # PC éteint ou plantage pendant un entraînement : le job « en cours » dont le worker a disparu est remis en file et un worker relancé,
    # sans attendre qu'on soumette un nouveau job (il resterait « en cours » pour toujours).
    try:
        run_manager.recover_interrupted_runs(force=True)
    except (sqlite3.Error, OSError):
        pass
    # Mesure d'usage anonyme (version, système) : inerte sans AMPLITUDE_API_KEY, envoyée en arrière-plan.
    amplitude.track_app_started("web")
    # Nouvelle version validée : redémarrage automatique quand personne ne se sert de PATRICK (préférence « mettre à jour automatiquement »).
    auto_update.start()
    # Les trois rafraîchissements d'arrière-plan (cours des « plus fortes variations », signaux live, état du marché)
    # occupent le processeur pendant des dizaines de secondes : lancés tout de suite, ils ralentiraient précisément les
    # premières pages. Ils démarrent après un court délai (PATRICK_BACKGROUND_DELAY_S, 20 s par défaut, 0 = aussitôt).
    try:
        delay = max(0.0, float(os.environ.get("PATRICK_BACKGROUND_DELAY_S", "20")))
    except ValueError:
        delay = 20.0

    def start_background_jobs() -> None:
        alerts.start_background_refresh()
        live_refresh.start_background_refresh()
        market_regime.start_background_refresh()
        if os.environ.get("PATRICK_LIVE_REFRESH", "1") != "0":
            # Tableau de /predictions : calculé ici, en tâche de fond, s'il manque ou date de plus de 24 h -- jamais à l'ouverture de la page.
            predictions_snapshot.get(live_running=True)
            # RA23 : /runs relit ~190 Mo de résultats RL à sa première ouverture (jusqu'à 5 s, disque froid) ; gardés en mémoire ensuite.
            threading.Thread(target=rl_routes.list_rl_history, name="rl-history-warm", daemon=True).start()
            cached_views.warm_async()                    # les autres pages lourdes : prêtes avant leur première ouverture

    if delay == 0:
        start_background_jobs()
    else:
        timer = threading.Timer(delay, start_background_jobs)
        timer.daemon = True
        timer.start()


def _station_verdict(fdr_alpha: float = 0.10) -> dict | None:
    """The station's verdict -- `verdict.alpha`/`verdict.survivors`/etc.,
    read by `synthesis.html` (the only template that still renders it;
    `runs.html`/`universe.html` carry a stale "le bandeau porte le verdict
    global" comment from the pre-`base_v2.html` banner architecture, but
    neither actually reads `verdict.*` today). A single aggregated query,
    read-only, fails silently — must render even with no database (first
    install).

    flexibility-gaps Gap 4: `fdr_alpha` (default 0.10, matching
    `trackhistory.station_verdict`'s own default) -- forwarded by
    `synthesis_page` (`/`, the only caller that has a validated
    request-level value to give it); every other route keeps calling
    `_i18n_context(request)` with no override, so this default is
    unchanged for them."""
    try:
        conn = trackdb.connect()
    except (sqlite3.Error, OSError):
        return None
    try:
        return trackhistory.station_verdict(conn, fdr_alpha=fdr_alpha)
    except sqlite3.Error:
        return None
    finally:
        conn.close()


_METRIC_LABEL_KEYS = (
    "split_test", "split_test_path", "split_holdout", "split_valid", "fold", "folds_word", "mean", "test", "holdout",
    "more", "less",
)
_METRIC_NAMES = ("AUC_dir", "Brier_up", "MCC_4cls", "Acc_dir_p", "F1_dir_p", "AUC_ovr_4cls", "F1_dir", "F1_4cls", "Acc_dir",
                 "BalAcc_4cls", "F1_DOWN_FORT", "F1_UP_FORT", "ECE_up")


def _metric_labels(t) -> dict:
    """Traductions passées aux macros `fold_metrics_table` / `headline_metrics` (un macro importé ne voit pas `t()`)."""
    out = {k: t(f"m_{k}") if k not in ("more", "less") else t(f"rows_{k}") for k in _METRIC_LABEL_KEYS}
    out.update({f"metric_{m}": t(f"metric_{m}") for m in _METRIC_NAMES})
    out.update({f"pm_{m}": t(f"pm_{m}") for m in (*metric_panel.PANEL_KEYS, *metric_panel.VALUE_PANEL_KEYS, *metric_panel.VALUE_EXTRA_KEYS)})
    out.update({f"metric_{m}": t(f"metric_{m}") for m in (*metric_panel.VALUE_PANEL_KEYS, *metric_panel.VALUE_EXTRA_KEYS)})
    return out


def _i18n_context(request: Request, fdr_alpha: float = 0.10, with_verdict: bool = False) -> dict:
    """`with_verdict`: only the synthesis page reads `verdict` -- computing it (a full FDR pass, a `COUNT(*)` on `trial` and a
    second connection) for every other page cost time and a database connection for nothing."""
    lang = i18n.get_lang(request)
    t = i18n.translator(lang)
    return {
        "m_labels": _metric_labels(t),
        "lang": lang,
        "t": t,
        "glossary": {k: t_entry.get(lang) or t_entry.get(i18n.DEFAULT_LANG) for k, t_entry in GLOSSARY.items()},
        "group_labels": {k: t(v) for k, v in i18n.TARGET_GROUP_LABEL_KEYS.items()},
        # Human-readable name per glossary term; terms that already carry
        # their own name (`technical`, `XGBoost`…) are absent from it and
        # the template falls back to the term itself.
        "glossary_labels": {k: t(v) for k, v in TERM_LABEL_KEYS.items()},
        "i18n_js": i18n.js_strings(lang, request.url.path),
        "verdict": _station_verdict(fdr_alpha) if with_verdict else None,
    }


def _safe_redirect_target(next_path: str) -> str:
    """Security (open redirect) -- `/set-lang?next=` used to 303-redirect to
    `next` with no validation: a link that looks internal
    (`/set-lang/fr?next=...`) could send the visitor anywhere. Accepts only
    an internal relative path: must start with a single `/` (never `//`,
    which browsers resolve as a scheme-relative absolute URL, e.g.
    `next=//evil.com`) and must not embed an explicit `http(s)://` scheme
    anywhere (e.g. `next=https://evil.com`). Anything else falls back to
    `/`, the same default this route already had before `next` existed."""
    if not next_path or not next_path.startswith("/") or next_path.startswith("//"):
        return "/"
    lowered = next_path.lower()
    if "http://" in lowered or "https://" in lowered:
        return "/"
    return next_path


@app.get("/set-lang/{lang}")
def set_lang(lang: str, next: str = "/"):
    lang = lang if lang in i18n.SUPPORTED_LANGS else i18n.DEFAULT_LANG
    resp = RedirectResponse(_safe_redirect_target(next), status_code=303)
    resp.set_cookie(i18n.LANG_COOKIE, lang, max_age=60 * 60 * 24 * 365)
    return resp


def _recent_launches() -> list[dict]:
    """Les derniers lancements terminés et leur conclusion (`tracking/recent_launches.py`) : lecture seule, sans bruit : la
    base peut ne pas exister encore (première installation)."""
    try:
        conn = trackdb.connect()
    except (sqlite3.Error, OSError):
        return []
    try:
        return recent_launches.recent(conn)[0]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


@app.get("/fragments/recent-results")
def recent_results_fragment(request: Request):
    """Le cadre « Derniers résultats » : chargé après la page (0,45 s de lectures sur la vraie base), et redemandé par `app.js` à la fin de chaque run."""
    launches = _recent_launches()
    if not launches:
        return HTMLResponse(f'<p class="hint" data-keep>{i18n.translator(i18n.get_lang(request))("no_run_yet")}</p>')
    return templates.TemplateResponse(request, "_recent_results.html", {"launches": launches, **_i18n_context(request)})


def _target_groups_with_equity_badges() -> dict:
    """Badge d'insuffisance de donnees (`validation/equity_sufficiency.py`) injecte dans le libelle de l'option des actions
    declarees sans assez d'historique (`config.equity_universe.history_proxies`, aujourd'hui D.A.T.E) sur `/launch`, dans
    leur groupe habituel (seuil ABSOLU de jours de cotation, independant du garde-fou horizon, `/api/horizon-feasibility`).
    Recompute a CHAQUE requete (pas au chargement du module, contrairement a `forms.TARGET_GROUPS`) :
    `equity_sufficiency.check_data_sufficiency` appelle yfinance (via `download_one`, deja mis en cache localement 7 jours).
    Les autres actions ne sont pas touchees : aucun appel reseau supplementaire pour elles (la page grise deja les cibles
    trop recentes d'apres leur premiere date declaree)."""
    declared = EQ.history_proxies()
    groups = {}
    for group, items in forms.TARGET_GROUPS.items():
        out = []
        for sym, label in items:
            if sym in declared:
                result = equity_sufficiency.check_data_sufficiency(sym)
                if not result.sufficient:
                    label = f"{label}" + i18n_server.translate(
                        f" [données insuffisantes : {result.n_trading_days}j/{result.min_required}j]", i18n.request_lang())
            out.append((sym, label))
        groups[group] = out
    return groups


def _profile_gallery(family: str = "ml") -> list[dict]:
    """Profils d'entraînement fournis (`config/training_profiles.py` pour le ML, `config/dl_profiles.py` pour le DL) avec le nombre de
    réglages qu'ils changent par rapport à la configuration de départ de la famille."""
    base = forms.to_view(forms.default_config_dict(family))
    out = []
    module = dl_profiles if family == "dl" else training_profiles
    for p in training_profiles.gallery(module.PROFILES, module.GALLERY):
        patch = p.resolved_patch()
        out.append({"key": p.key, "cost": p.cost, "needs": p.needs, "task": p.task,
                    "n_changes": sum(1 for k, v in patch.items() if base.get(k) != v)})
    return out


def _deep_field_groups() -> list[dict]:
    """Champs du réseau pour le formulaire DL, groupés (`dl_<réglage>`) : bornes issues de `config.defaults.DEEP_BOUNDS`."""
    groups = (("arch", ("hidden_size", "n_layers", "dropout", "lookback", "n_heads", "kernel_size")),
              ("train", ("epochs", "batch_size", "learning_rate", "weight_decay", "patience", "val_fraction", "grad_clip", "class_weight")),
              ("compute", ("n_seeds", "device", "threads")))
    out = []
    for name, keys in groups:
        fields = []
        for key in keys:
            if key == "class_weight":
                fields.append({"key": key, "kind": "choice", "options": list(D.DEEP_CLASS_WEIGHTS)})
            elif key == "device":
                fields.append({"key": key, "kind": "choice", "options": list(D.DEEP_DEVICES)})
            else:
                lo, hi = D.DEEP_BOUNDS[key]
                is_int = key in forms._DEEP_INT_KEYS
                fields.append({"key": key, "kind": "int" if is_int else "float", "min": lo, "max": hi, "step": "1" if is_int else "any"})
        out.append({"key": name, "fields": fields})
    return out


def _render_launch(request: Request, view: dict, errors: list[str], status_code: int = 200,
                    initial_run_id: str | None = None, duplicated_run_id: str | None = None, applied: dict | None = None,
                    family: str = "ml"):
    """Poste de lancement d'une famille de modèles (`ml.html`, `dl.html`) : même gabarit de base, même `app.js`."""
    active = run_manager.active_run()
    family_options = {}
    if family == "dl":
        family_options = {"all_algos": forms.ALL_DL_ALGOS, "optuna_param_specs": D.DL_OPTUNA_PARAM_SPECS,
                          "deep_groups": _deep_field_groups()}
    torch_ok = family != "dl" or deep_models.torch_available()
    return templates.TemplateResponse(
        request,
        f"{family}.html",
        {"family": family,
            "torch_ok": torch_ok,
            "view": view,
            "usual": {"flat_thr": D.DEFAULT_FLAT_THR, "regimes": ",".join(D.DEFAULT_REGIMES)},      # IV7 : un réglage masqué mais changé reste affiché
            "errors": _translated_errors(request, errors),
            "active_run": active,
            "queued_runs": run_manager.queued_runs(),
            "initial_run_id": initial_run_id if initial_run_id is not None else (active["id"] if active else None),
            "duplicated_run_id": duplicated_run_id,
            "applied": applied,
            "training_profiles": _profile_gallery(family),
            **FORM_OPTIONS,
            **family_options,
            "target_groups": forms.picker_groups(_target_groups_with_equity_badges()),
            # Première date connue de chaque cible (données ingérées, sinon première cotation vérifiée) : la page grise
            # les cibles plus récentes que « Historique minimum (années) » sans appel réseau.
            "depth_first": data_health.depth_by_symbol_for_form(),
            "min_history_bounds": D.MIN_HISTORY_YEARS_BOUNDS,
            "min_history_default": D.DEFAULT_MIN_HISTORY_YEARS,
            "min_history_by_class": D.MIN_HISTORY_YEARS_BY_CLASS,
            "class_min_years": forms.class_min_years(),
            "stacking_bounds": D.STACKING_N_MODELS_BOUNDS,
            **_i18n_context(request),
        },
        status_code=status_code,
    )


@app.get("/launch")
def launch_legacy_redirect(request: Request):
    """Ancien poste de lancement : devenu la page Machine learning (`/ml`). La requête (`?target=`, `?run_id=`,
    `?profile=`, `?suggest=`) est conservée pour que les anciens liens et marque-pages continuent de fonctionner."""
    query = request.url.query
    return RedirectResponse("/ml" + (f"?{query}" if query else ""), status_code=308)


@app.get("/fragments/launch-batches")
def launch_batches_fragment(request: Request, family: str = "ml", task: str = "direction"):
    """Fragment des lots prêts à lancer d'une page Modèles (chargé par `static/lazy.js` après l'affichage de la page) :
    une carte par classe d'actifs, horizons jamais lancés (ML/DL) et runs conseillés (ML). `task=value` : les lots de la valeur exacte, demandés à l'ouverture de leur bloc.
    Lecture seule ; rien n'est lancé ici."""
    if family not in ("ml", "dl", "rl") or task not in ("direction", "value") or (family == "rl" and task == "value"):
        raise HTTPException(status_code=404, detail="Famille inconnue")
    groups = forms_rl.rl_target_groups() if family == "rl" else forms.TARGET_GROUPS
    conn = trackdb.connect()
    try:
        evidence = {c["class"]: c for c in pooled_signal.class_summary(pooled_signal.load(conn))}
        symbols = [sym for items in groups.values() for sym, _ in items]
        depths = data_health.depth_by_symbol_for_form()
        stale = data_health.stale_targets()           # cibles sans cotation récente : hors des lots, listées sous les cartes
        tradable = [s for s in symbols if is_launchable(s) and s not in stale]
        if task == "value":     # mêmes lots, comptés pour cet objectif, plus « là où la direction a un signal » et « déjà essayées dans l'autre famille »
            value = launch_batches.overview(conn, family, symbols, depths, utc_today(), sources=forms.TARGET_SOURCE_BY_SYMBOL,
                                            evidence=evidence, task="value", stale=stale)
            value["signal"] = launch_batches.value_where_signal(conn, tradable, value["never"])
            value["n_missing_pairs"] = sum(len(gaps) for gaps in value["missing"].values())
            return templates.TemplateResponse(request, "_launch_batches_value.html", {"family": family, "value": value, **_i18n_context(request)})
        overview = launch_batches.overview(conn, family, symbols, depths, utc_today(),
                                           sources=forms.TARGET_SOURCE_BY_SYMBOL, evidence=evidence, stale=stale)
        top_signal = [] if family == "rl" else launch_batches.top_signal(conn, tradable)
        rl = None
        if family == "rl":
            candidates = [s for group in overview["by_class"] for s in group["symbols"]]
            rl = launch_batches.rl_batches(conn, overview["never"], candidates, forms_rl.untradable_targets())
    finally:
        conn.close()
    missing = overview["missing"]
    if family == "ml":
        launch_batches.prewarm()           # l'analyse des runs conseillés (~70 s) se fait pendant que la page est lue, pas au clic
    return templates.TemplateResponse(
        request, "_launch_batches.html",
        {"family": family, "by_class": overview["by_class"], "missing": missing, "top_signal": top_signal,
         "rl": rl, "stale": overview["stale"],
         "missing_horizons": sorted({h for gaps in missing.values() for h in gaps}),
         "n_missing_pairs": sum(len(gaps) for gaps in missing.values()), **_i18n_context(request)},
    )


@app.get("/api/launch-batches/recommended/progress")
def launch_batches_recommended_progress():
    """`{"running", "done", "total"}` : où en est l'analyse du lot « runs conseillés » (la page la montre pendant l'attente de la réponse)."""
    return JSONResponse(launch_batches.analysis_progress())


@app.get("/api/launch-batches/recommended")
async def launch_batches_recommended(request: Request):
    """Lot « runs conseillés » : l'analyse (conseiller de réentraînement sur le dernier run terminé de chaque cible), à la demande.
    `lines` et `costs` = la répartition, déjà traduite, que la page montre dans sa confirmation."""
    t = i18n.translator(i18n.get_lang(request))

    def analyse() -> dict:
        conn = trackdb.connect()
        try:
            ranked = launch_batches.recommended(conn, data_health.history_depths(), workers=launch_batches.ADVICE_WORKERS)
        finally:
            conn.close()
        items = ranked[:launch_batches.BATCH_SIZE]       # liste roulante : les suivants au prochain clic (`launch_batches.rolling_order`)
        summary = launch_batches.summarize(items)
        return {"items": items, "n": summary["n"], "total": len(ranked), "worst": summary["worst"], "repeat": summary["repeat"],
                "lines": " ; ".join(f"{t(f'adv_{key}_title')} ({n})" for key, n in sorted(summary["by_key"].items(), key=lambda kv: -kv[1])),
                "costs": ", ".join(f"{t(f'adv_cost_{cost}')} {n}" for cost, n in summary["by_cost"].items())}
    return await run_in_threadpool(analyse)


@app.post("/api/launch-batches/recommended")
async def launch_batches_recommended_launch(request: Request):
    """Met en file les runs conseillés confirmés : `{"items": [{"run_id", "key"}]}`. Chaque configuration est reconstruite comme le
    formulaire pré-rempli par la suggestion (`/ml?run_id=…&suggest=…`) puis soumis ; une seule invalide et rien n'est mis en file,
    comme pour `POST /runs`."""
    body = await request.json()
    pairs = [(str(i.get("run_id") or ""), str(i.get("key") or "")) for i in body.get("items") or [] if isinstance(i, dict)]
    if not pairs:
        return JSONResponse({"errors": _translated_errors(request, ["Aucun run conseillé à lancer."])}, status_code=400)

    def build() -> tuple[list[RunConfig], list[str]]:
        configs: list[RunConfig] = []
        errors: list[str] = []
        history = data_health.history_depths()
        conn = trackdb.connect()
        try:
            for run_id, key in pairs:
                config, errs = launch_batches.build_recommended_config(conn, run_id, key, history)
                errors.extend(errs)
                if config is not None:
                    configs.append(config)
        finally:
            conn.close()
        return configs, errors

    configs, errors = await run_in_threadpool(build)
    if errors:
        return JSONResponse({"errors": _translated_errors(request, errors)}, status_code=400)
    runs = []
    for (parent_run_id, key), config in zip(pairs, configs, strict=True):
        job_view = run_manager.start_run(config)
        launch_batches.note_relaunch(job_view["id"], parent_run_id, key, "batch")
        runs.append({"run_id": job_view["id"], "status": job_view["status"], "queue_position": job_view["queue_position"],
                     "target": config.objective.target_symbol})
    return JSONResponse({"runs": runs})


def _launch_page(request: Request, family: str, run_id: str | None, target: str | None, profile: str | None,
                 suggest: str | None):
    cfg = forms.default_config_dict(family)
    if target and target in forms.TARGET_SOURCE_BY_SYMBOL and is_launchable(target):
        # lien « Lancer » des pages de classes d'actifs : la cible est présélectionnée (jamais une série macro ni un actif rétrogradé)
        cfg["objective"]["target_symbol"] = target
        cfg["objective"]["target_source"] = forms.TARGET_SOURCE_BY_SYMBOL[target]
    if run_id:
        config = run_manager.get_run_config(run_id)
        if config is None:
            conn = trackdb.connect()
            try:
                row = trackdb.get_run(conn, run_id)
            finally:
                conn.close()
            if row is None or not row.get("config_json"):
                raise HTTPException(status_code=404, detail="Configuration de run introuvable.")
            try:
                config = RunConfig.model_validate_json(row["config_json"])
            except ValidationError as exc:      # configuration d'un run ancien, devenue incompatible avec le schéma actuel
                fields = ", ".join(sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()}))
                raise HTTPException(status_code=409, detail=f"Configuration du run illisible : {fields}") from exc
        if config.family != family:
            # un run de réseaux de neurones se rouvre sur /dl, un run d'arbres sur /ml : mêmes paramètres de requête
            return RedirectResponse(f"/{config.family}" + (f"?{request.url.query}" if request.url.query else ""), status_code=303)
        cfg = config.model_dump()
        cfg["output"]["dir"] = ""
    view, applied = forms.to_view(cfg), None
    if profile:
        chosen = (dl_profiles if family == "dl" else training_profiles).get(profile)
        if chosen is None:
            raise HTTPException(status_code=404, detail="Profil d'entraînement inconnu.")
        view = training_profiles.apply_patch(view, chosen.resolved_patch())
        applied = {"kind": "profile", "key": chosen.key, "warnings": chosen.warnings}
    elif suggest and run_id:
        if family != "ml":
            raise HTTPException(status_code=404, detail="Suggestion de réentraînement indisponible pour cette famille.")
        conn = trackdb.connect()
        try:
            advice = retrain_advisor.advise_run(conn, run_id, limit=20)
        finally:
            conn.close()
        found = next((s for s in (advice or {}).get("suggestions", []) if s.key == suggest), None)
        if found is None:
            raise HTTPException(status_code=404, detail="Suggestion de réentraînement introuvable pour ce run.")
        view = training_profiles.apply_patch(view, {k: v for k, v in found.patch.items() if k in view})
        applied = {"kind": "suggest", "key": found.key, "run_id": run_id, "warnings": []}
    return _render_launch(request, view, [], duplicated_run_id=run_id if not applied else None, applied=applied, family=family)


@app.get("/ml")
def ml_page(request: Request, run_id: str | None = None, target: str | None = None, profile: str | None = None,
            suggest: str | None = None):
    """Poste de lancement du machine learning (arbres, forêts, boosting). P8 (synthesis dashboard chantier) l'avait
    déplacé de `/` vers `/launch` ; il vit désormais sur `/ml`, `/dl` et `/rl` étant ses pages sœurs."""
    return _launch_page(request, "ml", run_id, target, profile, suggest)


@app.get("/dl")
def dl_page(request: Request, run_id: str | None = None, target: str | None = None, profile: str | None = None):
    """Poste de lancement du deep learning (MLP, GRU, LSTM, CNN1D, Transformer) : mêmes cibles, horizons, validation, sélection et
    tuning que le machine learning (les réseaux sont des algos de plus du même pipeline), avec un cadrage propre aux réseaux."""
    return _launch_page(request, "dl", run_id, target, profile, None)


@app.get("/")
def synthesis_page(request: Request, fdr_alpha: float = 0.10):
    """P8 -- synthesis dashboard, replaces the old `/` (now `/launch`).
    Structure: coverage banner, per-target DM/BH quality, latest prediction
    per target, winning-model metrics per target (split by direction),
    condensed recent-run history -- all read live from the database on
    every request (no page cache), same components/tokens as `/phase9`.
    Reliability detail (full p-value, cumulative trials, BH detail) is not
    duplicated inline: it lives on `/targets/{ticker}`/`/runs/{id}`, one
    click away.

    flexibility-gaps Gap 4: `fdr_alpha` (`?fdr_alpha=`, default 0.10, same
    literal `trackhistory.synthesis_overview`'s own `alpha` default) --
    `synthesis_overview` internally calls `station_verdict(conn,
    fdr_alpha=alpha)` (one of the three functions named in this gap) plus
    its own per-target FDR table, both fixed at 0.10 with no way to change
    it from the web before this. Plumbing only.

    NOT covered here: the small "verdict" banner shown in EVERY page's
    header chrome (`_station_verdict()`/`_i18n_context()` above) also
    calls `station_verdict()`, unconditionally at the 0.10 default -- it is
    shared header chrome rendered by every single route in this module,
    not this page's own content, so threading `fdr_alpha` through it would
    mean adding the parameter to every route in `app.py` rather than just
    the ones whose PAGE is about FDR/quality detail. The adjustable detail
    is one click away on this same page, `/targets/{ticker}`, and
    `/runs/{run_id}/detail` -- all three now support `?fdr_alpha=`."""
    fdr_alpha = _validate_alpha(fdr_alpha, "fdr_alpha")
    summary = cached_views.HOME_SUMMARY.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)     # lu dans le cache : jamais calculé à l'ouverture
    if summary is None:
        return _preparing_page(request, (cached_views.HOME_SUMMARY, None, None), (cached_views.HOME_OVERVIEW, fdr_alpha, None))
    overview = cached_views.HOME_OVERVIEW.load(fdr_alpha)                # le tableau lourd (chargé après) : prépare son calcul sans l'attendre
    if overview is None:
        cached_views.HOME_OVERVIEW.request_refresh(fdr_alpha, rerun_if_running=False)
    return templates.TemplateResponse(
        request, "synthesis.html",
        {"coverage": summary.value["coverage"], "home": summary.value["home"], "fdr_alpha": fdr_alpha,
         **_view_context((cached_views.HOME_SUMMARY, None, summary), (cached_views.HOME_OVERVIEW, fdr_alpha, overview)),
         **_i18n_context(request, fdr_alpha=fdr_alpha, with_verdict=True)},
    )


@app.get("/a-faire/{key}")
def todo_page(request: Request, key: str):
    """Page dédiée d'une ligne « À faire » de la Synthèse (`webapp/todo_actions.py`) : ce qui est concerné, la cause, et les
    réentraînements adaptés à cette cause (jamais lancés ici : le bouton de la page demande confirmation puis met en file)."""
    conn = trackdb.connect()
    try:
        page = todo_actions.detail(conn, key)
    finally:
        conn.close()
    if page is None:
        raise HTTPException(status_code=404, detail="Page « À faire » inconnue.")
    return templates.TemplateResponse(
        request, "todo.html",
        {"key": key, "page": page, "recent_days": trackhome.RECENT_DAYS, **_i18n_context(request)},
    )


@app.post("/api/a-faire/{key}/launch")
async def todo_launch(request: Request, key: str):
    """Met en file les lignes cochées d'un réentraînement proposé : `{"group": id, "sources": [id, …]}`. Le serveur relit la page : il
    ne reçoit jamais les réglages, seulement « ce groupe, ces sources ». Réponse : `{"runs": [...], "errors": [...]}` (400 si rien n'a été mis en file)."""
    if key not in todo_actions.KEYS:
        raise HTTPException(status_code=404, detail="Page « À faire » inconnue.")
    body = await request.json()
    group = str(body.get("group") or "")
    sources = [str(s) for s in body.get("sources") or [] if isinstance(s, str)]

    def work() -> tuple[list[dict], list[str]]:
        conn = trackdb.connect()
        try:
            return todo_actions.launch(conn, key, group, sources, run_manager.start_run)
        finally:
            conn.close()

    runs, errors = await run_in_threadpool(work)
    return JSONResponse({"runs": runs, "errors": _translated_errors(request, errors)}, status_code=200 if runs else 400)


@app.get("/fragments/home")
def home_fragment(request: Request, fdr_alpha: float = 0.10):
    """Fragment de la synthèse : les tableaux qui lisent les prédictions (6 s sur la vraie base), chargés après le cadre."""
    fdr_alpha = _validate_alpha(fdr_alpha, "fdr_alpha")
    snap = cached_views.HOME_OVERVIEW.get(fdr_alpha, wait_first=cached_views.FIRST_BUILD_WAIT_S)     # 22-25 s à froid : lu, jamais calculé ici
    if snap is None:
        return _preparing_fragment(request, (cached_views.HOME_OVERVIEW, fdr_alpha, None))
    return templates.TemplateResponse(
        request, "_home_details.html",
        {"overview": snap.value, **_view_context((cached_views.HOME_OVERVIEW, fdr_alpha, snap)), **_i18n_context(request, fdr_alpha=fdr_alpha)},
    )


@app.get("/fragments/home-live")
def home_live_fragment(request: Request):
    """Grande tuile de la Synthèse : part de bonnes directions semaine après semaine (`/reel` en donne le détail)."""
    snap = cached_views.LIVE_BOARD.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return _preparing_fragment(request, (cached_views.LIVE_BOARD, None, None))
    return templates.TemplateResponse(
        request, "_home_live.html",
        {"board": snap.value, "series": home_board.weekly_series(snap.value), **_i18n_context(request)},
    )


@app.get("/fragments/home-signals")
def home_signals_fragment(request: Request):
    """Carte des signaux du jour : un avis par cible, colorée seulement là où un signal est démontré (`home_board.signal_map`)."""
    snap = cached_views.LIVE_BOARD.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return _preparing_fragment(request, (cached_views.LIVE_BOARD, None, None))
    conn = trackdb.connect()
    try:
        proven = home_board.proven_pairs(pooled_signal.load(conn))
    finally:
        conn.close()
    return templates.TemplateResponse(
        request, "_home_signals.html", {"map": home_board.signal_map(snap.value["consensus"], proven), **_i18n_context(request)},
    )


@app.get("/fragments/home-funds")
def home_funds_fragment(request: Request):
    """Tuile « Fonds, dernière séance » de la Synthèse : lue dans la vue des fonds (`FUND_OVERVIEW`), jamais calculée ici."""
    snap = cached_views.FUND_OVERVIEW.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return _preparing_fragment(request, (cached_views.FUND_OVERVIEW, None, None))
    return templates.TemplateResponse(request, "_home_funds.html", {"days": home_tiles.fund_day(snap.value), **_i18n_context(request)})


@app.get("/fragments/home-journal")
def home_journal_fragment(request: Request):
    """Tuile « Dernières 24 heures » : lancements terminés, nouveaux champions, erreurs, et la passe de prédictions (quelques lignes de la base)."""
    conn = trackdb.connect()
    try:
        log = home_tiles.journal(conn)
    finally:
        conn.close()
    return templates.TemplateResponse(request, "_home_journal.html", {
        "log": log, "live_pass": home_tiles.predictions_pass(live_refresh.read_pass_state()), **_i18n_context(request)})


@app.get("/fragments/home-since")
def home_since_fragment(request: Request, depuis: str = ""):
    """Encadré « Depuis ma dernière visite » (IV6) : la date vient du navigateur (`static/since_visit.js`)."""
    since = since_visit.parse_since(depuis)
    if since is None:
        raise HTTPException(status_code=400, detail="Date de visite illisible")
    conn = trackdb.connect()
    try:
        log = since_visit.overview(conn, since, home_board.proven_pairs(pooled_signal.load(conn)))
    finally:
        conn.close()
    return templates.TemplateResponse(request, "_home_since.html", {"log": log, "since": since, **_i18n_context(request)})


@app.get("/fragments/home-advice")
def home_advice_fragment(request: Request):
    """Tuile « Conseils de lancement » : le lot « runs conseillés » résumé (`LAUNCH_ADVICE`, calculé en tâche de fond à la première demande)."""
    snap = cached_views.LAUNCH_ADVICE.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return _preparing_fragment(request, (cached_views.LAUNCH_ADVICE, None, None))
    return templates.TemplateResponse(request, "_home_advice.html", {"advice": snap.value, **_i18n_context(request)})


@app.get("/api/preview/{symbol}")
def preview(symbol: str, period: str = "1y"):
    source = forms.TARGET_SOURCE_BY_SYMBOL.get(symbol)
    if source is None:
        raise HTTPException(status_code=404, detail="Symbole inconnu")
    return market_data.price_history(symbol, source, period)


@app.get("/api/news/{symbol}")
def news(symbol: str):
    if symbol not in forms.TARGET_SOURCE_BY_SYMBOL:
        raise HTTPException(status_code=404, detail="Symbole inconnu")
    return {"items": market_data.latest_news(symbol)}


@app.get("/api/movers")
def movers():
    return alerts.get_cached()


@app.get("/api/market-state")
def market_state_api():
    """HMM market state (descriptive), refreshed in the background every 6 h."""
    return market_regime.get_cached()


@app.get("/api/next-run-names")
def next_run_names(target: Annotated[list[str] | None, Query()] = None):
    """(Read-only) preview of the name that will be assigned to each target
    if the form is submitted now — called by `app.js` when the target
    selection changes. Reserves nothing: the actual number may differ if
    other runs for the same target slot in before submission (see the
    batch-run-launch spec, known limitation)."""
    return {t: run_manager.next_run_name(t) for t in dict.fromkeys(target or [])}


@app.get("/api/horizon-feasibility")
def horizon_feasibility(target: Annotated[list[str] | None, Query()] = None):
    """Phase 1 (feature/expanded-horizons) -- data for `app.js` to disable
    infeasible `<option>`s in the shared `<select multiple name="horizons">`
    (index.html) as the target selection changes, mirroring
    `/api/next-run-names`'s pattern. A batch submission applies the SAME
    horizons list to every selected target (`create_run` calls
    `build_config_dict` once per target with the same form), so a horizon is
    reported infeasible here as soon as it is infeasible for ANY currently
    selected target -- the first blocking target/reason is surfaced.

    Based on the REAL cached history depth (`validation/feasibility.py`,
    `data/store.py`) -- never a static table, and never blocked when nothing
    is cached yet for a target (exposed with a warning instead, per this
    phase's guiding principle)."""
    symbols = list(dict.fromkeys(target or []))
    out: dict[str, dict] = {}
    for h in D.SELECTABLE_HORIZONS:
        blocking = None
        for sym in symbols:
            result = feasibility.check_feasibility(sym, h)
            if not result.feasible:
                blocking = result
                break
        if blocking is None:
            out[str(h)] = {"feasible": True}
        else:
            out[str(h)] = {
                "feasible": False,
                "symbol": blocking.symbol,
                "reason": blocking.reason,
                "n_obs": blocking.n_obs,
                "n_obs_required": blocking.n_obs_required,
            }
    return out


@app.get("/api/trial-budget")
def trial_budget_api(target: str, horizons: str = "1", profile: str | None = None):
    """Budget d'essais d'un lancement (ADR 0010) : essais déjà comptés pour la cible, ceux que le run ajoute, seuil de Sharpe sous H0 avant /
    après. Config par défaut de l'application (ou celle de `profile` s'il est connu) ; lecture seule."""
    if target not in forms.TARGET_SOURCE_BY_SYMBOL:
        raise HTTPException(status_code=404, detail="Symbole inconnu")
    try:
        hs = sorted({int(h) for h in horizons.split(",") if h.strip()})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="horizons : entiers séparés par des virgules") from exc
    if not hs or any(h < 1 or h > 800 for h in hs):
        raise HTTPException(status_code=422, detail="horizons hors limites")
    config = RunConfig.model_validate({"objective": {"target_symbol": target, "horizons": hs}})
    conn = trackdb.connect()
    try:
        return trialbudget.trial_budget(conn, config)
    finally:
        conn.close()


@app.get("/api/predictions/reliability")
def prediction_reliability(request: Request, target: str, horizon: int):
    """Diagramme de fiabilité de P(hausse) du modèle en titre d'une cible et d'un horizon (page Prédictions, au survol d'une case) : par tranche de
    même effectif, probabilité annoncée contre fréquence observée de hausses, sur les prédictions hors échantillon (test et holdout). Lecture seule ;
    textes dans la langue de la requête. `bins` vide sous 30 prédictions avec probabilité : un diagramme sur si peu de points tromperait."""
    from patrick.analysis import stats_core
    from patrick.config.target_label import split_run_label
    from patrick.tracking import champions as trackchampions

    if split_run_label(target)[0] not in forms.TARGET_SOURCE_BY_SYMBOL or not 1 <= horizon <= 800:
        raise HTTPException(status_code=404, detail="Cible ou horizon inconnu")
    t = i18n.translator(i18n.get_lang(request))
    conn = trackdb.connect()
    try:
        champ = trackchampions.current(conn, target, horizon)
        rows = conn.execute(
            "SELECT p_up, y_true FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? "
            "AND split IN ('test', 'holdout') AND p_up IS NOT NULL AND y_true IS NOT NULL", (champ["trial_id"],)).fetchall() if champ else []
    finally:
        conn.close()
    rel = stats_core.reliability([r[0] for r in rows], [1.0 if r[1] >= 2 else 0.0 for r in rows], 5, "quantile") if len(rows) >= 30 else None
    out = {"title": t("pb_rel_title"), "axes": t("pb_rel_axes"), "none": t("pb_rel_none"), "bins": [], "caption": ""}
    if rel and rel["bins"]:
        out["bins"] = [{"p": b["p_mean"], "freq": b["freq"], "n": b["n"]} for b in rel["bins"]]
        out["caption"] = t("pb_rel_caption", n=rel["n"], brier=f"{rel['brier']:.3f}", ece=f"{rel['ece']:.3f}")
    return out


@app.get("/api/settings")
def get_settings():
    """Réglages machine exposés à la page « Lancer » (hors config des runs)."""
    cpu = os.cpu_count() or 1
    return {"parametric_jobs": settings_store.get_parametric_jobs(), "max_parametric_jobs": cpu,
            "env_override": os.environ.get(parametric_parallel.ENV_JOBS),
            "scan_jobs": settings_store.get_scan_jobs(), "env_override_scan": os.environ.get(scan_parallel.ENV_JOBS)}


@app.post("/api/settings/parametric-jobs")
async def set_parametric_jobs(request: Request):
    try:
        jobs = int((await request.json())["jobs"])
    except (ValueError, KeyError, TypeError):
        return JSONResponse({"error": "jobs doit être un entier."}, status_code=400)
    cpu = os.cpu_count() or 1
    if not 1 <= jobs <= cpu:
        return JSONResponse({"error": f"jobs doit être compris entre 1 et {cpu}."}, status_code=400)
    settings_store.save({settings_store.KEY_PARAMETRIC_JOBS: jobs})
    return {"parametric_jobs": jobs}


@app.post("/api/settings/scan-jobs")
async def set_scan_jobs(request: Request):
    try:
        jobs = int((await request.json())["jobs"])
    except (ValueError, KeyError, TypeError):
        return JSONResponse({"error": "jobs doit être un entier."}, status_code=400)
    cpu = os.cpu_count() or 1
    if not 1 <= jobs <= cpu:
        return JSONResponse({"error": f"jobs doit être compris entre 1 et {cpu}."}, status_code=400)
    settings_store.save({settings_store.KEY_SCAN_JOBS: jobs})
    return {"scan_jobs": jobs}


@app.post("/runs")
async def create_run(request: Request):
    """Responds in JSON (consumed by `app.js` via AJAX, no page reload): a
    run starts immediately if none is active, otherwise queued — never
    rejected, `start_run` no longer raises an error in that case (see
    `run_manager.py`).

    A single submission can target several symbols at once (`<select
    multiple name="target_symbols">`): one job is enqueued per target, with
    distinct name/output directory (`run_manager.next_run_name`) — the
    existing FIFO queue chains them, no new orchestrator. If a single config
    is invalid among the submitted targets, nothing is enqueued."""
    form = await request.form()
    targets = list(dict.fromkeys(form.getlist("target_symbols")))
    if not targets:
        return JSONResponse({"errors": _translated_errors(request, ["Sélectionne au moins une cible."])}, status_code=400)
    if any(a in D.ALL_DL_ALGOS for a in form.getlist("algos")) and not deep_models.torch_available():
        message = ("PyTorch n'est pas installé : les réseaux de neurones sont indisponibles. "
                   "Installe-le avec : pip install -e \".[deep]\" (ou pip install torch).")
        return JSONResponse({"errors": _translated_errors(request, [message])}, status_code=400)

    raw_output_dir = (form.get("output_dir") or "").strip()
    errors: list[str] = []
    if raw_output_dir and not forms.validate_output_dir(raw_output_dir, errors):
        # Rejected (path traversal / invalid character, see
        # `forms.validate_output_dir`) -- clear it so the batch override
        # below never applies; each target's own `build_config_dict` call
        # independently re-validates the same raw form field and falls
        # back to its own `runs/{name}` default.
        raw_output_dir = ""
    # Lot « horizons jamais lancés » : `only_missing=1` limite chaque cible aux horizons qu'elle n'a pas encore (fait, en cours ou en
    # file) et saute celles qui n'en ont plus ; sans lui, la soumission reste exactement celle du formulaire.
    only_missing = form.get("only_missing") == "1"
    done_pairs: dict[str, set[int]] = {}
    if only_missing:
        conn = trackdb.connect()
        try:
            done_pairs = launch_batches.executed_pairs(conn, "dl" if form.get("family") == "dl" else "ml",
                                                       "value" if form.get("task") == "value" else "direction")
        finally:
            conn.close()
    skipped: list[str] = []
    configs: list[RunConfig] = []
    for sym in targets:
        sym_form = form
        if only_missing:
            gaps = [h for h in (int(h) for h in form.getlist("horizons") if str(h).strip()) if h not in done_pairs.get(sym, set())]
            if not gaps:
                skipped.append(sym)
                continue
            sym_form = launch_batches.FormOverride(form, horizons=gaps)
        name = run_manager.next_run_name(sym)
        config_dict, errs = forms.build_config_dict(sym_form, target_symbol=sym, name=name)
        if errs:
            errors.extend(f"{sym} : {e}" for e in errs)
            continue
        # A manually entered output directory applies as-is to a single
        # target; for a batch, it is shared across the form -- without this
        # guard, N targets with the same explicit `output_dir` would
        # overwrite each other's artifacts.
        if len(targets) > 1 and raw_output_dir:
            config_dict["output"]["dir"] = f"{raw_output_dir}/{name}"
        try:
            configs.append(RunConfig.model_validate(config_dict))
        except ValidationError as exc:
            errors.extend(
                f"{sym} : {'.'.join(str(p) for p in e['loc'])} : {e['msg']}" for e in exc.errors()
            )

    if errors:
        return JSONResponse({"errors": _translated_errors(request, errors)}, status_code=400)

    suggest_key, suggest_run = (form.get("suggest_key") or "").strip(), (form.get("suggest_run_id") or "").strip()
    runs = []
    for config in configs:
        job_view = run_manager.start_run(config)
        if suggest_key and suggest_run:                      # formulaire pré-rempli par une suggestion du conseiller (`/ml?run_id=…&suggest=…`)
            launch_batches.note_relaunch(job_view["id"], suggest_run, suggest_key, "form")
        runs.append({
            "run_id": job_view["id"],
            "status": job_view["status"],
            "queue_position": job_view["queue_position"],
            "target": config.objective.target_symbol,
        })
    return JSONResponse({"runs": runs, "skipped": skipped})


@app.post("/runs/{run_id}/relaunch")
def relaunch_run(run_id: str):
    """Relaunches a past run identically, except for name/output directory
    (new number, see `run_manager.next_run_name`) -- a new attempt must be
    distinguishable in the history, not confused with the original. Works
    for a run submitted via the web (config found in the `job` table) and
    for a run launched via CLI (falls back to `run.config_json`, absent from
    `job`)."""
    config = run_manager.get_run_config(run_id)
    if config is None:
        conn = trackdb.connect()
        try:
            row = trackdb.get_run(conn, run_id)
        finally:
            conn.close()
        if row is None or not row["config_json"]:
            raise HTTPException(status_code=404, detail="Run introuvable (config indisponible)")
        config = RunConfig.model_validate_json(row["config_json"])

    new_name = run_manager.next_run_name(config.objective.target_symbol)
    cfg_dict = config.model_dump()
    cfg_dict["name"] = new_name
    # Une relance suit les règles d'aujourd'hui pour les séries FRED : première publication ALFRED (`data/alfred.py`), sauf
    # pour un audit en `reference_date` qui mesure justement l'ancienne fuite.
    if cfg_dict["universe"].get("fred_point_in_time") != "reference_date":
        cfg_dict["universe"]["fred_point_in_time"] = D.DEFAULT_FRED_POINT_IN_TIME
    # The relaunch's output directory reuses the ROOT (parent) of the
    # original config's directory -- a batch submitted with an explicit
    # `output_dir`, or a CLI-launched run with its own root, must not get
    # overwritten in favor of a hardcoded `runs/` relative to the web
    # process's cwd. Only the last component (the run's name) changes.
    original_dir = Path(config.output.dir)
    cfg_dict["output"]["dir"] = (
        str(original_dir.parent / new_name) if original_dir.parent != Path(".") else f"runs/{new_name}"
    )
    new_config = RunConfig.model_validate(cfg_dict)

    job_view = run_manager.start_run(new_config)
    return RedirectResponse(f"/runs/{job_view['id']}", status_code=303)


# A20 : file d'attente des runs (webapp/routes/queue.py), à la place d'origine.
queue_routes.register(app, templates, lambda request: _i18n_context(request))


def _get_run_or_404(run_id: str) -> dict:
    job = run_manager.get_run(run_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Run introuvable (redémarrage du serveur ?)")
    return job


@app.get("/runs/{run_id}")
def run_page(request: Request, run_id: str, dm_alpha: float = trackhistory.DM_SIGNIFICANCE_ALPHA,
             fdr_alpha: float = 0.10):
    """Same dashboard as the launch page (`launch_base.html`) — only
    `initial_run_id` changes, forced to this specific run rather than the
    current active one. Allows reopening/sharing the link of a past or
    ongoing run without duplicating the template. The settings form is
    prefilled with this run's real config (not the defaults).

    Phase 7.2 (P7.2) -- `run_manager.get_run` only knows about runs launched
    from the web interface (`job` table): a CLI `patrick run`/`patrick
    resume` never has an associated `job` row, and is therefore never found
    there. If this run_id has no job but exists in `run` (a table populated
    by every run, CLI or web), we fall back to the read-only detail page
    (`run_detail.html`) rather than returning a 404 -- the history must
    never become inaccessible through this link (see PRODUCT.md, "nothing
    is silently lost").

    flexibility-gaps Gap 2: this fallback renders the same
    `run_detail.html` template as `run_detail_page` below, so it needs the
    same `dm_significance_alpha` context value (`?dm_alpha=`) -- otherwise
    the template's comparison against an undefined value would raise.

    flexibility-gaps Gap 4: `fdr_alpha` (`?fdr_alpha=`, default 0.10 --
    same literal `tracking.history.run_detail`'s own default already uses)
    was already a parameter on `trackhistory.run_detail` (used by `patrick
    report --fdr-alpha`) but never reached this route -- every web visitor
    saw the FDR correction fixed at 0.10 no matter what. No new FDR
    calculation here, only the missing plumbing to the existing param."""
    if run_manager.get_run_kind(run_id) == "rl":
        return RedirectResponse(f"/rl?open={run_id}", status_code=303)
    job = run_manager.get_run(run_id)
    if job is not None and job["status"] == "done":
        # Lancement terminé (lien d'une notification) : sa page de détail, pas le formulaire avec une jauge à 100 %.
        conn = trackdb.connect()
        try:
            kept = recent_launches.kept_run_id(conn, run_id)
        finally:
            conn.close()
        if kept is not None:
            return RedirectResponse(f"/runs/{kept}", status_code=303)
    if job is not None:
        config = run_manager.get_run_config(run_id)
        view = forms.to_view(config.model_dump())
        return _render_launch(request, view, [], initial_run_id=run_id, family=config.family)

    dm_alpha = _validate_alpha(dm_alpha, "dm_alpha")
    fdr_alpha = _validate_alpha(fdr_alpha, "fdr_alpha")
    conn = trackdb.connect()
    try:
        detail = trackhistory.run_detail(conn, run_id, fdr_alpha=fdr_alpha)
        kpi = trackkpi.summarize(conn, trackkpi.sibling_run_ids(conn, run_id))
        run_method = _run_method_context(conn, run_id, detail)
        files = _run_files(conn, run_id, detail["run"]["horizon"]) if detail else []
    finally:
        conn.close()
    if detail is None:
        raise HTTPException(status_code=404, detail="Run introuvable (ni en mémoire, ni en base)")
    return templates.TemplateResponse(
        request, "run_detail.html",
        {"detail": detail, "files": files, "kpi": kpi, "dm_significance_alpha": dm_alpha, "stats_run_id": run_id, "run_method": run_method,
         **_i18n_context(request)},
    )


@app.get("/runs/{run_id}/status")
def run_status(run_id: str, request: Request):
    job = _get_run_or_404(run_id)
    # `log_tail` stays the raw pipeline output ("Journal technique"); `steps` is
    # the same log rewritten as readable sentences for the Avancement panel.
    return {**job, "steps": progress_steps.humanize_log(job.get("log_tail") or [], i18n.get_lang(request))}


@app.get("/api/runs/{run_id}/status/stream")
def run_status_stream(run_id: str, request: Request):
    """A18 (200 idées) : le même état que `/runs/{run_id}/status`, poussé en Server-Sent Events et seulement quand il change
    (`webapp/run_stream.py`). La page revient à l'interrogation si le flux tombe."""
    _get_run_or_404(run_id)
    lang = i18n.get_lang(request)
    version = run_stream.data_version(trackdb.default_db_path())

    def build() -> dict | None:
        job = run_manager.get_run(run_id)
        if job is None:
            return None
        return {**job, "steps": progress_steps.humanize_log(job.get("log_tail") or [], lang)}

    return StreamingResponse(run_stream.status_events(build, version.read, request.is_disconnected),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/runs/{run_id}/results")
def run_results(run_id: str):
    job = _get_run_or_404(run_id)
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail=f"Run pas encore terminé (status={job['status']})")
    result = run_manager.get_run_result(run_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Résultat introuvable")
    if isinstance(result, dict) and result.get("kind") == "rl":
        # Run RL de change d'avant la règle des séances : signalé à la lecture ; chiffres de lecture (verdict, moteur...) ajoutés.
        from patrick.rl import reading as rl_reading
        from patrick.rl.history import display_warnings

        result = {**display_warnings(result), "reading": rl_reading.of_result(result)}
    return result


@app.get("/runs/{run_id}/download/{artifact}")
def download_artifact(run_id: str, artifact: str):
    job = _get_run_or_404(run_id)
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail="Run pas encore terminé")
    result = run_manager.get_run_result(run_id) or {}
    path = result.get("artifacts", {}).get(artifact)
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Artefact introuvable")
    return FileResponse(path, filename=os.path.basename(path))


HISTORY_PAGE_SIZE = 50        # lignes par page quand une seule famille est affichée
HISTORY_PREVIEW = 12          # lignes par famille dans la vue « Tous » (le reste : lien « Voir les N runs »)


@app.get("/runs")
def runs_explorer(request: Request, target: str | None = None, status: str | None = None,
                   scheme: str | None = None, q: str | None = None, algo: str | None = None,
                   kind: str | None = None, family: str | None = None, vue: str | None = None,
                   page: int = Query(default=1, ge=1), vides: int = Query(default=0, ge=0, le=1),
                   started_after: date | None = None, started_before: date | None = None,
                   min_duration_s: float | None = Query(default=None, ge=0),
                   max_duration_s: float | None = Query(default=None, ge=0),
                   ordre: str | None = None, mesure: str | None = None, compare: str | None = None,
                   horizon: str | None = None, etiquette: str | None = None, groupes: int = Query(default=0, ge=0, le=1)):
    """Phase 7.1 — full run-history explorer.

    `compare=<run_id>` (onglet « Comparer » de la page d'un run, A28) : sans cible choisie, la liste se restreint d'office à la cible de ce run
    (comparer un modèle de l'or à un modèle du CAC n'apprend rien) ; la page de comparaison signale ensuite des profils différents.

    Deux vues sur la même page : la liste des runs (défaut) et, avec `vue=analyses`, les analyses transverses (carte cible × horizon, scores
    par algorithme, nuage RL — ancienne page `/analyses`, dessinées par `analyses_hub.js`).

    Trois familles qui ne se mélangent jamais : machine learning (arbres), deep learning (réseaux de neurones : mêmes tables `run` et
    mêmes mesures que le ML) et reinforcement learning (table `job` seule, mesures de performance de stratégie). `family` en choisit une ;
    sans lui, une section par famille.

    `ordre` classe toujours à horizon égal (AM26) : l'AUC à un jour et celle à un an ne se comparent pas. Sans `horizon` choisi, c'est celui
    que le plus de runs filtrés ont mesuré. `groupes=1` (AF28) réunit les runs d'une même cible et d'un même horizon, le meilleur en tête.

    Légère : les comptes, filtres et la pagination se font sur un index sans chiffres (`trackdb.list_run_index`), et seules les lignes
    affichées sont complétées (`trackdb.enrich_runs`) -- la page relisait les prédictions de tous les runs (17 s) pour rendre 12 Mo de HTML.
    Les runs VIDES (échoués ou arrêtés avant le moindre essai : rien n'a été effectué) sont masqués, `vides=1` les montre."""
    if started_after and started_before and started_after > started_before:
        raise HTTPException(status_code=400, detail="La date de début doit précéder la date de fin.")
    if min_duration_s is not None and max_duration_s is not None and min_duration_s > max_duration_s:
        raise HTTPException(status_code=400, detail="La durée minimale dépasse la durée maximale.")
    conn = trackdb.connect()
    try:
        if compare and not target:
            row = conn.execute("SELECT target FROM run WHERE run_id = ?", (compare,)).fetchone()
            target = row[0] if row else None
        index = trackdb.list_run_index(conn)
        every = {"ml": [r for r in index if r["family"] != "dl"], "dl": [r for r in index if r["family"] == "dl"], "rl": _rl_history_rows()}
        if vue == "analyses":
            counts = {f: len(rows) for f, rows in every.items()}
            ctx = _i18n_context(request)
            ctx["i18n_js"] = i18n.js_strings(ctx["lang"], "/analyses")        # textes du navigateur des pages d'analyse
            return templates.TemplateResponse(
                request, "runs.html", {"view": "analyses", "family_counts": counts, "n_all_runs": sum(counts.values()), **ctx})
        n_empty = sum(1 for rows in every.values() for r in rows if r.get("empty"))
        by_family = every if vides else {f: [r for r in rows if not r.get("empty")] for f, rows in every.items()}
        family_counts = {f: len(rows) for f, rows in by_family.items()}
        family = family if family in by_family else None
        scope = (family,) if family else tuple(by_family)

        n_pages = 1
        # Directional (price-direction) and alpha (excess return vs a benchmark) models are never mixed: a tab each.
        # Ils n'existent que pour le ML et le DL (une stratégie RL n'a pas de cible directionnelle ou alpha).
        classif_scope = [r for f in scope if f != "rl" for r in by_family[f]]
        kind_counts = {"directional": sum(1 for r in classif_scope if r.get("kind") == "directional"),
                       "alpha": sum(1 for r in classif_scope if r.get("kind") == "alpha"),
                       "value": sum(1 for r in classif_scope if r.get("kind") == "value")}
        kind = kind if kind in kind_counts and family != "rl" else None
        ordre = ordre if ordre in HISTORY_ORDERS else None
        mesure = mesure if mesure in HISTORY_MEASURES else HISTORY_DEFAULT_MEASURE
        n_unscored = 0
        horizons = sorted({int(r["horizon"]) for r in classif_scope if r.get("horizon") is not None})
        chosen_horizon = int(horizon) if horizon and horizon.isdecimal() else None          # « horizon= » vide : tous
        tags = trackdb.run_tags(conn)
        for r in classif_scope:
            r["tags"] = tags.get(r["run_id"], [])
        scope_runs = [r for f in scope for r in by_family[f]]
        algorithm_options = sorted({model for run in scope_runs for model in _run_algorithms(run)})
        sections, filtered_classif, filtered_rl = [], [], []
        shown_total = 0
        # filtrer par type, par horizon ou par étiquette écarte la famille RL, qui n'en a pas
        wanted = [f for f in scope if f != "rl" or not (kind or chosen_horizon or etiquette)]
        matching = {fam: _filter_history_runs(
            by_family[fam], kind=kind, target=target, status=status, scheme=scheme, algo=algo, q=q,
            started_after=started_after, started_before=started_before, min_duration_s=min_duration_s, max_duration_s=max_duration_s,
            horizon=chosen_horizon, tag=etiquette) for fam in wanted}
        scores = {fam: _history_scores(conn, runs, fam, mesure) for fam, runs in matching.items()} if ordre else {}
        ranking_horizon = chosen_horizon
        if ordre and not chosen_horizon:
            ranking_horizon = _most_scored_horizon([r for fam, runs in matching.items() if fam != "rl" for r in runs if r["run_id"] in scores[fam]])
        for fam in wanted:
            runs = matching[fam]
            if ordre:                       # classement : les meilleurs (ou les pires) modèles d'abord, runs sans la mesure écartés
                if fam != "rl" and ranking_horizon is not None:
                    runs = [r for r in runs if r.get("horizon") == ranking_horizon]
                ranked = sorted((r for r in runs if r["run_id"] in scores[fam]), key=lambda r, s=scores[fam]: s[r["run_id"]], reverse=ordre == "best")
                n_unscored += len(runs) - len(ranked)
                runs = ranked
            total, groups = len(runs), None
            if groupes:                     # AF28 : on pagine des groupes, pas des lignes
                groups = _history_groups(runs)
                n_pages = max(1, -(-len(groups) // HISTORY_GROUPS_PER_PAGE)) if family else 1
                page = min(page, n_pages)
                groups = groups[(page - 1) * HISTORY_GROUPS_PER_PAGE:page * HISTORY_GROUPS_PER_PAGE] if family else groups[:HISTORY_PREVIEW]
                _best_run_first(conn, groups, fam, mesure if ordre else None)
                shown = [r for g in groups for r in g["runs"]]
            elif family:                    # une seule famille : paginée
                n_pages = max(1, -(-total // HISTORY_PAGE_SIZE))
                page = min(page, n_pages)
                shown = runs[(page - 1) * HISTORY_PAGE_SIZE:page * HISTORY_PAGE_SIZE]
            else:
                shown = runs[:HISTORY_PREVIEW]
            shown_total += len(shown)
            (filtered_rl if fam == "rl" else filtered_classif).extend(runs)
            if fam == "rl":                 # VI15 : courbe de capital des seules lignes affichées (une requête)
                trails = rl_routes.equity_trails(conn, [r["run_id"] for r in shown])
                rows = [{**r, "equity": trails.get(r["run_id"])} for r in shown]
            else:                           # VI15 : mesure pli par pli des seules lignes affichées (une requête)
                rows = trackdb.enrich_runs(conn, shown, with_folds=True)
            if groups is None:
                groups = [{"target": None, "runs": rows}]
            else:
                by_id = {r["run_id"]: r for r in rows}
                for g in groups:
                    g["runs"] = [by_id[r["run_id"]] for r in g["runs"]]
            sections.append({"family": fam, "total": total, "runs": rows, "groups": groups})
        # « runs comparés aux baselines » : sur TOUS les runs filtrés, pas seulement ceux de la page (une seule requête).
        with_dm = len(trackdb.batch_dm_results(conn, [r["run_id"] for r in filtered_classif])) if filtered_classif else 0
    finally:
        conn.close()
    rl_done = [r for r in filtered_rl if r.get("sharpe") is not None and r.get("sharpe_buy_hold") is not None]
    scope_dm = {"with": with_dm, "total": len(filtered_classif)}
    # RL : les runs qui battent acheter-garder de façon significative, sans alerte de fuite ni cible non négociable (`rl.reading`) ;
    # ceux qui sont au-dessus en Sharpe sans écart significatif sont comptés à part (le hasard en met une part au-dessus).
    scope_rl = {"with": sum(1 for r in rl_done if r.get("verdict") == "beats"), "total": len(rl_done),
                "above": sum(1 for r in rl_done if r.get("verdict") == "better")}
    n_listed = sum(s["total"] for s in sections)

    # Count runs per target for the dropdown filter
    target_counts = {}
    for r in scope_runs:
        tgt = r.get("target")
        if tgt:
            target_counts[tgt] = target_counts.get(tgt, 0) + 1
    targets = [{"target": k, "n_runs": v} for k, v in sorted(target_counts.items())]

    def history_url(**override) -> str:
        """Adresse de la page avec les filtres actuels (sauf ceux qu'on remplace ; `None` retire un paramètre)."""
        params = {"family": family, "kind": kind, "target": target, "status": status, "scheme": scheme, "q": q, "algo": algo,
                  "started_after": started_after.isoformat() if started_after else None,
                  "started_before": started_before.isoformat() if started_before else None,
                  "min_duration_s": min_duration_s, "max_duration_s": max_duration_s, "vides": 1 if vides else None,
                  "horizon": chosen_horizon, "etiquette": etiquette, "groupes": 1 if groupes else None,
                  "ordre": ordre, "mesure": mesure if ordre and mesure != HISTORY_DEFAULT_MEASURE else None}
        params.update(override)
        query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
        return "/runs?" + query if query else "/runs"

    for section in sections:
        for g in section["groups"]:
            if g["target"]:
                g["url"] = history_url(family=section["family"], target=g["target"], horizon=g["horizon"], groupes=None, page=None)
    # VI1 : une puce par filtre actif, avec l'adresse de la page sans lui ; valeurs brutes, échappées par le gabarit.
    t = i18n.translator(i18n.get_lang(request))
    active = [("q", "hist_search", q), ("target", "col_target", instruments.display(target) if target else None),
              ("horizon", "dq_col_horizon", _horizon_label(chosen_horizon) if chosen_horizon else None),
              ("status", "col_status", run_status_label(status) if status else None),
              ("scheme", "col_scheme", {"walkforward": "walk-forward", "cpcv": "CPCV"}.get(scheme, scheme) if scheme else None),
              ("algo", "rd_c_algo", algo), ("etiquette", "hist_tag", etiquette),
              ("started_after", "rn_since", started_after), ("started_before", "rn_until", started_before),
              ("min_duration_s", "rn_dur_min", f"{min_duration_s:g}" if min_duration_s is not None else None),
              ("max_duration_s", "rn_dur_max", f"{max_duration_s:g}" if max_duration_s is not None else None),
              ("groupes", "hist_layout", t("hist_layout_groups") if groupes else None)]
    chips = [{"label": t(label), "value": str(value), "url": history_url(**{key: None}, page=None)} for key, label, value in active if value not in (None, "")]
    page_base = history_url(page=None)
    page_base += ("&" if "?" in page_base else "?") + "page="

    # Security (reflected XSS) -- `runs.html`'s footer concatenates these
    # three query-param-derived strings directly into an HTML string that
    # is then rendered with `{{ footer | safe }}` (`_components.html::
    # data_table`) -- escaped here, at the one place they enter the
    # template context, rather than in the template (which legitimately
    # needs `|safe` for the rest of the footer's own server-built markup).
    # A no-op for every real filter value (ticker symbols, "done"/
    # "running"/..., "walkforward"/"cpcv" never contain HTML metacharacters).
    return templates.TemplateResponse(
        request, "runs.html",
        {"view": "list", "family_sections": sections, "n_listed": n_listed, "n_shown": shown_total, "targets": targets,
         "filter_family": family or "", "family_counts": family_counts, "scope_dm": scope_dm, "scope_rl": scope_rl,
         "page": page, "n_pages": n_pages, "page_base": page_base, "page_size": HISTORY_PAGE_SIZE,
         "family_links": {f: history_url(family=f, page=None) for f in by_family}, "chips": chips,
         "clear_url": history_url(page=None, **{key: None for key, _, _ in active}),
         "n_empty": n_empty, "show_empty": bool(vides),
         "empty_link": history_url(vides=None if vides else 1, page=None),
         "filter_target": html.escape(target) if target else "",
         "filter_status": html.escape(status) if status else "",
         "filter_scheme": html.escape(scheme) if scheme else "",
         "filter_query": q or "",
         "filter_kind": kind or "", "kind_counts": kind_counts, "n_all_runs": sum(family_counts.values()),
         "filter_algo": algo or "",
         "filter_started_after": started_after.isoformat() if started_after else "",
         "filter_started_before": started_before.isoformat() if started_before else "",
         "filter_min_duration_s": min_duration_s if min_duration_s is not None else "",
         "filter_max_duration_s": max_duration_s if max_duration_s is not None else "",
         "filter_vides": 1 if vides else "",
         "filter_horizon": chosen_horizon or "", "horizon_options": horizons, "ranking_horizon": ranking_horizon,
         "filter_tag": etiquette or "", "tag_options": sorted({tag for names in tags.values() for tag in names}, key=str.casefold),
         "filter_groups": groupes,
         "filter_ordre": ordre or "", "filter_mesure": mesure, "history_measures": HISTORY_MEASURES, "n_unscored": n_unscored,
         "algorithms": algorithm_options,
         **_i18n_context(request)},
    )


# Classement de l'Historique (« les meilleurs / les pires modèles ») : la mesure de tri d'un run ML ou DL est celle de son meilleur essai,
# sur la période de contrôle finale par défaut (jamais vue pour choisir ni régler le modèle : la mesure la moins flatteuse) ; un run RL est
# classé sur son Sharpe hors échantillon (walk-forward), la seule mesure commune à tous.
HISTORY_ORDERS = ("best", "worst")
HISTORY_MEASURES = {"auc_holdout": ("holdout", "AUC_dir"), "auc_test": ("test", "AUC_dir"), "f1_holdout": ("holdout", "F1_dir"),
                    "mcc_holdout": ("holdout", "MCC_4cls"), "ic_holdout": ("holdout", "IC"), "r2_holdout": ("holdout", "R2_oos")}
HISTORY_DEFAULT_MEASURE = "auc_holdout"


def _history_scores(conn, runs: list[dict], family: str, mesure: str) -> dict[str, float]:
    """`{run_id: mesure}` des runs qui l'ont. Une seule passe groupée (~2 s pour 4 000 runs), faite seulement quand un classement est
    demandé, ou pour les seuls runs des groupes affichés : la liste par défaut reste sur l'index léger."""
    if family == "rl":
        scores = {r["run_id"]: r.get("sharpe") for r in runs}
    else:
        ids = [r["run_id"] for r in runs]
        best = trackdb.best_trials(conn, ids)
        split, key = HISTORY_MEASURES[mesure]
        headline = trackdb.batch_best_metrics(conn, ids, metrics=(key,), best_trial_by_run=best)      # la seule mesure du classement
        scores = {run_id: (headline.get(run_id, {}).get(split) or {}).get(key) for run_id in ids}
    return {run_id: v for run_id, v in scores.items() if isinstance(v, (int, float)) and not math.isnan(v)}


HISTORY_GROUPS_PER_PAGE = 15
HISTORY_GROUP_ROWS = 8           # lignes montrées par groupe, meilleur run compris (le reste : lien « Voir les N runs »)


def _most_scored_horizon(scored: list[dict]) -> int | None:
    """L'horizon que le plus de runs ont mesuré, le plus court à égalité (même règle que `class_overview.common_horizon`)."""
    counts = Counter(int(r["horizon"]) for r in scored if r.get("horizon") is not None)
    return min(counts, key=lambda h: (-counts[h], h)) if counts else None


def _history_groups(runs: list[dict]) -> list[dict]:
    """Les runs réunis par cible et horizon, dans l'ordre reçu : un groupe se place à son premier run."""
    groups: dict[tuple, dict] = {}
    for r in runs:
        key = (r.get("target"), r.get("horizon"))
        groups.setdefault(key, {"target": key[0], "horizon": key[1], "runs": []})["runs"].append(r)
    return list(groups.values())


def _best_run_first(conn, groups: list[dict], family: str, mesure: str | None) -> None:
    """Met le meilleur run de chaque groupe en tête et ne garde que `HISTORY_GROUP_ROWS` lignes (`total` : combien il y en a). Sans mesure
    choisie : l'AUC du contrôle final, ou l'IC pour un groupe de valeur exacte. Un groupe sans mesure garde son ordre."""
    members = [r for g in groups for r in g["runs"]]
    if mesure or family == "rl":
        scores = _history_scores(conn, members, family, mesure or HISTORY_DEFAULT_MEASURE)
    else:
        scores = {**_history_scores(conn, [r for r in members if r.get("kind") != "value"], family, HISTORY_DEFAULT_MEASURE),
                  **_history_scores(conn, [r for r in members if r.get("kind") == "value"], family, "ic_holdout")}
    for g in groups:
        best = max((r for r in g["runs"] if r["run_id"] in scores), key=lambda r: scores[r["run_id"]], default=None)
        g["best"] = best["run_id"] if best else None
        g["total"] = len(g["runs"])
        g["runs"] = ([best] if best else []) + [r for r in g["runs"] if r is not best]
        g["runs"] = g["runs"][:HISTORY_GROUP_ROWS]


def _rl_history_rows() -> list[dict]:
    """Runs RL (table `job`, jamais dans `run`) au format de la liste Historique : un job en erreur s'affiche « failed » et un job encore
    en file porte sa date de création comme date de départ."""
    rows = []
    for r in rl_routes.list_rl_history():
        status = "failed" if r["status"] == "error" else r["status"]
        rows.append({**r, "family": "rl", "status": status, "status_label": trackdb.status_label(status, r.get("error")),
                     "empty": status == "failed", "started_at": r.get("started_at") or r.get("created_at")})
    return rows


def _run_algorithms(run: dict) -> list[str]:
    """Algorithmes d'une ligne de l'Historique : celui de l'agent pour un run RL, ceux de la configuration sinon."""
    if run.get("family") == "rl":
        return [run["algo"]] if run.get("algo") else []
    if run.get("algorithms") is not None:                 # ligne de l'index léger : déjà lue
        return run["algorithms"]
    return _extract_algorithms(run.get("config_json"))


def _filter_history_runs(runs: list[dict], *, kind: str | None, target: str | None, status: str | None, scheme: str | None,
                         algo: str | None, q: str | None, started_after: date | None, started_before: date | None,
                         min_duration_s: float | None, max_duration_s: float | None, horizon: int | None = None,
                         tag: str | None = None) -> list[dict]:
    """Filtres de la page Historique, communs aux trois familles (un run RL évalue en walk-forward : son schéma est « walkforward »)."""
    if kind:
        runs = [r for r in runs if r.get("kind") == kind]
    if target:
        runs = [r for r in runs if r.get("target") == target]
    if horizon:
        runs = [r for r in runs if r.get("horizon") == horizon]
    if tag:
        runs = [r for r in runs if tag in r.get("tags", ())]
    if status:
        runs = [r for r in runs if (r.get("status_label") or r.get("status")) == status]
    if scheme:
        # Scheme stored in config_json — read by `list_run_index` (a RL run is always walk-forward)
        runs = [r for r in runs if (r.get("scheme") or _extract_scheme(r)) == scheme]
    if algo:
        runs = [r for r in runs if algo in _run_algorithms(r)]
    if q:
        needle = q.casefold()
        runs = [
            r for r in runs
            if needle in str(r.get("name") or "").casefold()
            or needle in str(r.get("target") or "").casefold()
            or needle in str(r.get("run_id") or "").casefold()
        ]
    if started_after:
        runs = [r for r in runs if r.get("started_at") and r["started_at"][:10] >= started_after.isoformat()]
    if started_before:
        runs = [r for r in runs if r.get("started_at") and r["started_at"][:10] <= started_before.isoformat()]
    if min_duration_s is not None or max_duration_s is not None:
        runs = [
            r for r in runs
            if (duration := _run_duration_seconds(r)) is not None
            and (min_duration_s is None or duration >= min_duration_s)
            and (max_duration_s is None or duration <= max_duration_s)
        ]
    return runs


def _extract_algorithms(config_json: str | None) -> list[str]:
    if not config_json:
        return []
    try:
        config = json.loads(config_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(config, dict):
        return []
    models = config.get("models")
    algorithms = models.get("algos", []) if isinstance(models, dict) else []
    return [algorithm for algorithm in algorithms if isinstance(algorithm, str)] if isinstance(algorithms, list) else []


def _run_duration_seconds(run: dict) -> float | None:
    if not run.get("started_at") or not run.get("finished_at"):
        return None
    try:
        started = datetime.strptime(run["started_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
        finished = datetime.strptime(run["finished_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None
    return max(0.0, (finished - started).total_seconds())


@app.get("/compare-runs")
def compare_runs(request: Request, run_ids: Annotated[list[str] | None, Query()] = None):
    selected_ids = list(dict.fromkeys(run_ids or []))
    if not 2 <= len(selected_ids) <= 4:
        raise HTTPException(status_code=400, detail="Sélectionne entre 2 et 4 runs à comparer.")
    conn = trackdb.connect()
    try:
        rl_ids = rl_history.live_rl_job_ids(conn, selected_ids)
        runs_by_id = {run["run_id"]: run for run in trackdb.run_rows(conn, selected_ids)} if len(rl_ids) < len(selected_ids) else {}
        balance = class_balance.for_runs(conn, list(runs_by_id)) if runs_by_id else {}           # D20 : taux de base
    finally:
        conn.close()
    if rl_ids:
        # Les runs RL (mesures de stratégie) ne se comparent qu'entre eux : ni AUC ni F1 en commun avec le ML ou le DL.
        if len(rl_ids) < len(selected_ids):
            raise HTTPException(status_code=400, detail="Les runs de reinforcement learning se comparent entre eux, pas avec des runs ML ou DL.")
        t = i18n.translator(i18n.get_lang(request))
        loaded = [rl_routes.get_rl_run(run_id) for run_id in selected_ids]
        if any(run is None for run in loaded):
            raise HTTPException(status_code=404, detail="Un run sélectionné est introuvable.")
        comparison = rl_compare.build(loaded, t)
        return templates.TemplateResponse(request, "compare_rl.html", {"comparison": comparison, **_i18n_context(request)})
    if any(run_id not in runs_by_id for run_id in selected_ids):
        raise HTTPException(status_code=404, detail="Un run sélectionné est introuvable.")
    selected_runs = []
    for run_id in selected_ids:
        run = runs_by_id[run_id]
        try:
            config = json.loads(run["config_json"]) if run.get("config_json") else {}
        except (TypeError, ValueError):
            config = {}
        if not isinstance(config, dict):
            config = {}
        objective = config.get("objective") if isinstance(config.get("objective"), dict) else {}
        sampler = config.get("sampler") if isinstance(config.get("sampler"), dict) else {}
        horizons = objective.get("horizons", [run.get("horizon")])
        try:
            profile = training_profiles.identify(forms.to_view(config), forms.to_view(forms.default_config_dict("ml")))
        except (KeyError, TypeError, ValueError, AttributeError):
            profile = None
        selected_runs.append({
            **run,
            "profile": profile,
            "method": int((config.get("validation") or {}).get("method_version", 1) or 1),
            "method_tags": method_tags.tags(config),
            "class_balance": balance.get(run_id),
            "config_dict": config,
            "name": config.get("name") or run_id,
            "target": html.unescape(run.get("target") or ""),
            "algorithms": _extract_algorithms(run.get("config_json")),
            "samplers": sampler.get("candidates", []) if isinstance(sampler.get("candidates", []), list) else [],
            "horizons": horizons if isinstance(horizons, list) else [run.get("horizon")],
            "duration_s": _run_duration_seconds(run),
        })
    # D11 (2026-12-08) : les clés de configuration qui diffèrent, et pour deux runs le diff unifié des YAML complets
    from patrick.tracking import config_diff
    configs = [r["config_dict"] for r in selected_runs]
    config_unified = (config_diff.unified(configs[0], configs[1], selected_runs[0]["name"], selected_runs[1]["name"])
                      if len(configs) == 2 else "")
    return templates.TemplateResponse(
        request, "compare_runs.html",
        {"runs": selected_runs, "method_mismatch": method_tags.mismatched(configs),
         "config_diff": config_diff.differences(configs), "config_unified": config_unified, **_i18n_context(request)},
    )


@app.post("/runs/{run_id}/rename")
async def rename_historical_run(run_id: str, request: Request):
    form = await request.form()
    name = form.get("name")
    conn = trackdb.connect()
    try:
        run = trackdb.get_run(conn, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        if run["status"] in {"running", "queued"}:
            raise HTTPException(status_code=409, detail="Un run en cours ne peut pas être renommé.")
        try:
            trackdb.rename_run(conn, run_id, name if isinstance(name, str) else "")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Run introuvable") from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        conn.close()
    return RedirectResponse("/runs", status_code=303)


def _back_to_history(request: Request) -> RedirectResponse:
    """Retour à la page Historique d'où part l'action, onglet et filtres compris (`?family=rl&status=done`) ; `/runs` si la page d'origine est
    inconnue ou autre. Seuls le chemin et la requête du Referer sont repris : jamais d'adresse extérieure."""
    referer = urlparse(request.headers.get("referer") or "")
    target = f"/runs?{referer.query}" if referer.path == "/runs" and referer.query else "/runs"
    return RedirectResponse(target, status_code=303)


@app.post("/runs/{run_id}/tags")
async def tag_historical_run(run_id: str, request: Request):
    """IM27 : étiquettes libres d'un run ML ou DL, séparées par des virgules (champ vide = aucune)."""
    text = (await request.form()).get("tags")
    conn = trackdb.connect()
    try:
        trackdb.set_run_tags(conn, run_id, trackdb.parse_tags(text if isinstance(text, str) else ""))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Run introuvable") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        conn.close()
    return _back_to_history(request)


@app.post("/runs/{run_id}/delete")
def delete_historical_run(run_id: str, request: Request):
    run_manager.recover_interrupted_runs(force=True)      # un run laissé « running » par un worker mort doit pouvoir être supprimé
    conn = trackdb.connect()
    try:
        if rl_history.is_live_rl_job(conn, run_id):
            try:
                rl_history.delete_rl_run(conn, run_id)
            except LookupError as exc:
                raise HTTPException(status_code=404, detail="Run introuvable") from exc
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return _back_to_history(request)
        if trackdb.get_run(conn, run_id) is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        try:
            trackchampions.delete_non_champion_run(conn, run_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    finally:
        conn.close()
    return _back_to_history(request)


@app.get("/runs/{run_id}/panel")
def run_side_panel(request: Request, run_id: str):
    """HTML fragment for the history page's right-hand panel (one section per
    selected run, fetched by `static/runs_panel.js`)."""
    rl_run = rl_routes.get_rl_run(run_id)
    if rl_run is not None:
        return templates.TemplateResponse(request, "_rl_run_panel.html", {**rl_run, **_i18n_context(request)})
    conn = trackdb.connect()
    try:
        run = next(iter(trackdb.run_rows(conn, [run_id])), None)
    finally:
        conn.close()
    if run is None:
        raise HTTPException(status_code=404, detail="Run introuvable")
    try:
        config = json.loads(run["config_json"]) if run.get("config_json") else {}
    except (TypeError, ValueError):
        config = {}
    config = config if isinstance(config, dict) else {}
    objective = config.get("objective") if isinstance(config.get("objective"), dict) else {}
    sampler = config.get("sampler") if isinstance(config.get("sampler"), dict) else {}
    samplers = sampler.get("candidates", [])
    conn = trackdb.connect()
    try:
        best = trackhistory._best_trial_id(conn, run_id)
        if best is None and run.get("partial"):           # run interrompu : ses résultats provisoires (meilleur essai déjà évalué)
            best = trackdb.partial_best_trials(conn, [run_id]).get(run_id)
        folds = trackhistory.fold_metrics(conn, best) if best else []
        headline = trackhistory._headline_for_trial(conn, best) if best else {}
    finally:
        conn.close()
    return templates.TemplateResponse(
        request, "_run_panel.html",
        {"r": run, "fold_blocks": folds, "headline": headline,
         "algorithms": _extract_algorithms(run.get("config_json")),
         "samplers": [s for s in samplers if isinstance(s, str)] if isinstance(samplers, list) else [],
         "horizons": objective.get("horizons") or [run.get("horizon")],
         "duration_s": _run_duration_seconds(run), **_i18n_context(request)},
    )


def _extract_scheme(run: dict) -> str:
    """Extract the validation scheme from the run (stored in config_json)."""
    import json
    try:
        if run.get("config_json"):
            cfg = json.loads(run["config_json"])
            return cfg.get("validation", {}).get("scheme", "walkforward")
    except (json.JSONDecodeError, TypeError):
        pass
    return "walkforward"


def _universe_groups(request: Request, key: str | None = None) -> list[dict]:
    """Les classes de `/universe` (`key` : une seule) : chaque série avec sa fraîcheur (`data/freshness.py`, data lake local, jamais le réseau)
    et son historique de runs (`tracking/history.py::universe_overview`), jointes par symbole."""
    from patrick.data import freshness as data_freshness

    conn = trackdb.connect()
    try:
        raw_groups = trackhistory.universe_overview(conn)
    finally:
        conn.close()
    runs = {s["symbol"]: s for g in raw_groups for s in g["symbols"]}
    t = i18n.translator(i18n.get_lang(request))
    return [{"key": g["group"], "group": t(i18n.TARGET_GROUP_LABEL_KEYS.get(g["group"], f"group_{g['group']}")),
             "rows": [{"fresh": r, "run": runs.get(r.symbol)} for r in g["results"]]}
            for g in data_freshness.freshness_overview() if key is None or g["group"] == key]


@app.get("/universe")
def universe_page(request: Request):
    """Univers de séries : une ligne par classe (combien de séries, en cache, déjà modélisées) ; le tableau d'une classe arrive à son ouverture
    (`/fragments/universe-class`, PE3) : la page entière faisait 8 126 éléments pour 474 cibles que personne ne lit d'un coup."""
    if (frame := instant.frame(request, templates, _i18n_context, "nav_universe", "un_sub3")) is not None:
        return frame
    return templates.TemplateResponse(request, "universe.html", {"groups": _universe_groups(request), **_i18n_context(request)})


@app.get("/fragments/universe-class")
def universe_class_fragment(request: Request, classe: str):
    """Le tableau d'une classe de `/universe`."""
    groups = _universe_groups(request, classe)
    if not groups:
        raise HTTPException(status_code=404, detail="Classe inconnue")
    return templates.TemplateResponse(
        request, "_universe_class.html", {"g": groups[0], "known_targets": forms.TARGET_SOURCE_BY_SYMBOL, **_i18n_context(request)})


@app.get("/data-freshness")
def data_freshness_redirect(request: Request):
    """Ancienne page « Fraîcheur » : fusionnée dans /universe (mêmes groupes de séries, mêmes lignes) ; liens et marque-pages conservés."""
    return RedirectResponse("/universe", status_code=308)


@app.get("/data-quality")
def data_quality_page(request: Request, min_history_years: int = D.DEFAULT_MIN_HISTORY_YEARS):
    """Qualité des données telle que les entraînements l'ont vécue (`tracking/data_health.py`) : échecs et leur cause,
    séries écartées à l'ingestion, historique par cible comparé au seuil, résultats suspects. Lecture seule, sans réseau."""
    bounds = D.MIN_HISTORY_YEARS_BOUNDS
    if not bounds["min_allowed"] <= min_history_years <= bounds["max_allowed"]:
        raise HTTPException(status_code=400, detail=f"min_history_years doit être compris entre "
                                                    f"{bounds['min_allowed']} et {bounds['max_allowed']}.")
    t = i18n.translator(i18n.get_lang(request))
    view = cached_views.DATA_QUALITY
    if view.load(min_history_years) is None:
        paths.store_dir()            # disque des données débranché : le dire (503) au lieu d'attendre un premier calcul qui échouera
    snap = view.get(min_history_years, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return _preparing_page(request, (view, min_history_years, None))
    # l'instantané reste en mémoire et sert les deux langues : les libellés vont dans une copie des lignes, jamais dedans
    history = [{**row, "group_label": t(i18n.TARGET_GROUP_LABEL_KEYS.get(row["group"], f"group_{row['group']}"))}
               for row in snap.value["history"]]
    return templates.TemplateResponse(
        request, "data_quality.html",
        {"o": {**snap.value, "history": history}, "bounds": bounds, **_view_context((view, min_history_years, snap)), **_i18n_context(request)},
    )


@app.get("/vocabulary")
def vocabulary_redirect():
    """Ancienne page « Vocabulaire » : ses termes sont tous dans le Dictionnaire, avec les mêmes ancres (`#term-p_value`)."""
    return RedirectResponse("/connaissances/dictionnaire", status_code=308)


@app.get("/analysis")
def analysis_page(request: Request):
    """Séries, features et modèles, vus de haut : lesquels reviennent le plus dans les modèles finaux, lesquels ne servent
    jamais, leur meilleure contribution, et les caractéristiques des modèles (algorithme, nombre de features, horizon, type).
    Lecture seule : base de suivi et fichiers méta des modèles exportés (`tracking/usage.py`)."""
    view = cached_views.ANALYSIS_USAGE
    if (frame := instant.frame(request, templates, _i18n_context, "an_title", "an_subtitle", views=(view.name,))) is not None:
        return frame
    snap = view.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return (_preparing_fragment if instant.wants_body(request) else _preparing_page)(request, (view, None, None))
    return templates.TemplateResponse(
        request, "analysis.html", {"a": snap.value, **_view_context((cached_views.ANALYSIS_USAGE, None, snap)), **_i18n_context(request)})


@app.get("/fragments/analysis-models")
def analysis_models_fragment(request: Request):
    """La liste de tous les modèles finaux de /analysis (~5 000 lignes, 2,5 Mo) : demandée seulement quand on ouvre son bloc."""
    snap = cached_views.ANALYSIS_USAGE.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return _preparing_fragment(request, (cached_views.ANALYSIS_USAGE, None, None))
    return templates.TemplateResponse(request, "_analysis_models.html", {"models": snap.value["models"], **_i18n_context(request)})


def _alpha_run_labels(conn) -> list[tuple[str, str, str | None]]:
    """(étiquette de run, actif, benchmark) de chaque modèle alpha en base."""
    from patrick.config.target_label import split_run_label
    out = []
    for (label,) in conn.execute("SELECT DISTINCT target FROM run WHERE target LIKE ? ESCAPE '\\' ORDER BY target",
                                 ("%\\_\\_alpha\\_%",)):
        asset, _, benchmark = split_run_label(label)
        out.append((label, asset, benchmark))
    return out


_OTHER_ASSETS_GROUP = "Autres actifs"
# Marchés dont la « séance » est la journée UTC entière (pas d'heure de clôture à afficher).
_ROUND_THE_CLOCK = ("crypto", "macro", "other")


def _approx_target_session(session: date, horizon: int, round_the_clock: bool) -> date:
    """Date de la séance où le mouvement prédit se termine : `horizon` séances après `session`. Approximation : les week-ends
    sont sautés (sauf marché 24 h/24), les jours fériés non."""
    day = session
    for _ in range(horizon):
        day += timedelta(days=1)
        while not round_the_clock and day.weekday() >= 5:
            day += timedelta(days=1)
    return day


def _market_view(asset_class: str, session: date, now: datetime, bar_final: bool | None,
                 ref_price: float | None = None, horizon: int = 1, last: dict | None = None,
                 symbol: str | None = None) -> dict:
    """Sur quel marché on est, s'il est ouvert, la dernière valeur de l'actif et par rapport à quoi le mouvement prédit est
    mesuré, pour la bulle de /predictions.

    `open_now` : le marché est en séance principale MAINTENANT (True, vert) / non (False) / sans séance (None) ; `state` précise
    `regular`, `extended` (négociable hors séance principale : pré-ouverture, après-clôture, nuit 23/5 ; orange) ou `closed` (rouge)
    -- horaires datés par place ou par classe, heure d'été, week-ends et jours fériés détectés (`data/session_calendar.py`,
    `data/trading_hours.py`).
    `last` : ligne `asset_last_value` de l'actif (migration 0035) -> `last_value` = dernier cours, sa séance, clôture ou cours en
    séance, et l'heure de la mise à jour (None si pas encore enregistré). `bar_final` : au moment où le signal a été calculé, la
    barre était-elle déjà la clôture (True), un cours en séance (False) ou on ne sait pas (None, avant la migration 0032). `price` :
    le cours de départ tel que le modèle l'a vu (None si non enregistré, migration 0034). `target` : séance d'arrivée du mouvement,
    environ."""
    round_the_clock = asset_class in _ROUND_THE_CLOCK
    last_value = None
    last_session = updated = None
    if last:
        last_session = date.fromisoformat(last["session_date"])
        updated = datetime.fromisoformat(last["updated_at"])
        last_value = {"price": f"{last['value']:.6g}", "date": last["session_date"], "final": last["bar_final"],
                      "updated": updated.astimezone().strftime("%Y-%m-%d %H:%M")}
    return {"class": asset_class, "session": session.isoformat(),
            "open_now": session_calendar.market_open_now(asset_class, now, last_session, updated, symbol),
            "state": session_calendar.market_state_now(asset_class, now, last_session, updated, symbol),
            "symbol": symbol,
            # De quoi recalculer `open_now` à l'affichage : l'instantané de /predictions date de plusieurs heures (`_refresh_time_dependent`).
            "open_args": (None if last_session is None else last_session.isoformat(), None if updated is None else updated.isoformat()),
            "bar_final": bar_final, "last_value": last_value,
            "price": None if ref_price is None else f"{ref_price:.6g}",
            "target": _approx_target_session(session, horizon, round_the_clock).isoformat()}


def _refresh_time_dependent(overview: dict, now: datetime) -> dict:
    """Remet à l'heure ce qui dépend de MAINTENANT dans un tableau lu depuis l'instantané (calculé il y a des heures) : marché ouvert /
    fermé (vert / rouge) et « marché fermé » d'une case. Le reste du tableau est volontairement celui du dernier calcul."""
    for group in overview["groups"]:
        for asset in group["assets"]:
            for cell in asset["cells"].values():
                _refresh_cell(cell, now)
    return overview


def _refresh_cell(cell: dict, now: datetime) -> dict:
    """`_refresh_time_dependent` pour une seule case (le popover servi à la demande)."""
    if cell["ts"]:
        with contextlib.suppress(ValueError):
            cell["market_closed"] = date.fromisoformat(str(cell["ts"])[:10]) < now.date()
    market = cell["market"]
    if market:
        last_session, updated = market["open_args"]
        args = (market["class"], now, None if last_session is None else date.fromisoformat(last_session),
                None if updated is None else datetime.fromisoformat(updated), market.get("symbol"))
        market["open_now"] = session_calendar.market_open_now(*args)
        market["state"] = session_calendar.market_state_now(*args)
    return cell


def _snapshot_context(payload: dict) -> dict:
    """Ce que la page dit de l'instantané qu'elle affiche : quand il a été calculé, et si un nouveau calcul est en cours."""
    computed = datetime.fromisoformat(payload["computed_at"])
    return {"snapshot_at": computed.astimezone().strftime("%Y-%m-%d %H:%M"),
            "snapshot_refreshing": predictions_snapshot.status()["running"]}


def _view_context(*views, live: bool = False) -> dict:
    """Ce qu'une page lue dans des vues en cache dit d'elle-même : de quand datent ses chiffres (la plus ancienne vue), si un recalcul tourne, et
    les vues dont la barre de chargement suit l'avancement. `views` = triplets (vue, clé, instantané) ; `live` : la barre suit aussi la
    passe de prédictions de l'app."""
    oldest = min((s.computed_at for _, _, s in views if s is not None), default=None)
    return {"snapshot_at": None if oldest is None else oldest.astimezone().strftime("%Y-%m-%d %H:%M"),
            "snapshot_refreshing": any(view.status(key)["running"] for view, key, _ in views),
            "refresh_views": [view.name for view, _, _ in views], "refresh_live": live}


def _preparing_page(request: Request, *views, live: bool = False) -> HTMLResponse:
    """Premier calcul d'une page (aucun instantané) : le cadre, un message et la barre de chargement ; la page se recharge toute seule quand
    le calcul est fini (202 : accepté, pas encore prêt)."""
    return templates.TemplateResponse(request, "_preparing_page.html", {**_view_context(*views, live=live), "auto_reload": True,
                                                                          **_i18n_context(request)}, status_code=202)


def _preparing_fragment(request: Request, *views) -> HTMLResponse:
    """Idem pour un bloc chargé après la page : `static/lazy.js` redemande toutes les 10 s sur un 202."""
    return templates.TemplateResponse(request, "_view_preparing.html", {**_view_context(*views), **_i18n_context(request)}, status_code=202)


def _predictions_snapshot() -> dict | None:
    """L'instantané de /predictions, jamais un calcul à l'ouverture : le dernier connu (même vieux), recalculé en tâche de fond ; sans
    aucun instantané, attend quelques secondes le premier calcul (`predictions_snapshot.get`)."""
    return predictions_snapshot.get(live_running=live_refresh.refresh_status()["running"],
                                    wait_first=predictions_snapshot.FIRST_BUILD_WAIT_S)


def _directional_prediction_groups(conn: sqlite3.Connection) -> dict[str, list[tuple[str, str]]]:
    """Lignes du tableau directionnel de `/predictions` : les actifs par défaut (`DEFAULT_TARGET_GROUPS`, toujours présents,
    avec une case « aucune prédiction » tant qu'ils n'ont pas de modèle), PLUS tout autre actif du catalogue des cibles
    (`forms.TARGET_GROUPS`) qui a un modèle entraîné (un run `done`), rangé dans son groupe du catalogue. Un actif entraîné
    qui n'est dans aucun groupe du catalogue finit dans « Autres actifs ». Sans ça, les ETF, actions et indices entraînés
    hors de la liste par défaut avaient bien des prédictions chaque jour mais n'apparaissaient nulle part."""
    groups = {name: list(items) for name, items in D.DEFAULT_TARGET_GROUPS.items() if name not in D.NON_TARGET_GROUPS}
    shown = {sym for items in groups.values() for sym, _ in items}
    trained = {r[0] for r in conn.execute("SELECT DISTINCT target FROM run WHERE status = 'done'")
               if "__alpha_" not in r[0]}
    for name, items in forms.TARGET_GROUPS.items():
        extra = [(sym, label) for sym, label, *_ in items if sym in trained and sym not in shown]
        if extra:
            groups.setdefault(name, []).extend(extra)
            shown.update(sym for sym, _ in extra)
    # Ni une série macro ou un actif rétrogradé (leurs signaux ne sont plus suivis, `config/targets.py`), ni un modèle de valeur exacte
    # (`X__val` : il prédit un rendement, pas une direction ; ses valeurs sont sur la fiche de l'actif).
    others = sorted(sym for sym in trained - shown if not is_withdrawn_target(sym) and not is_value_label(sym))
    if others:
        groups[_OTHER_ASSETS_GROUP] = [(sym, sym) for sym in others]
    return groups


def _predictions_overview(kind: str = "directional", only: str | None = None, db_path: str | None = None,
                          report: bool = False) -> dict:
    """feature/predictions-overview: universe-wide (target x horizon) table
    -- one row per pair, grouped by `DEFAULT_TARGET_GROUPS` category (same
    grouping `/universe` already uses) plus every other trained asset of the
    target catalog (`_directional_prediction_groups`). Server-rendered live from the DB on
    every request (no page cache, same philosophy as `/phase9`/`/universe`)
    via three small grouped queries (`trackhistory.
    latest_predictions_by_target_and_horizon`/
    `direction_metrics_by_target_and_horizon`/
    `live_hit_rate_by_target_and_horizon`) -- NOT a page-load client fetch
    like `asset_stats.js`: this data lives in our own indexed sqlite DB, not
    an external API, so there is no latency reason to defer it.

    `live_hit_rate_by_target_and_horizon` (Phase 3, suivi prediction ->
    realise) is a DISTINCT signal from `dm_p_value`: the Diebold-Mariano
    p-value comes from the backtest (`split IN ('test', 'holdout')`), while
    the live hit rate comes from actual `split='live'` calls already
    resolved against reality (`y_true IS NOT NULL`, backfilled by
    `predict.py::_update_live_outcomes`) -- a target can look good on
    backtest and still be missing live track record (`live_hit_rate is
    None`), or vice versa.

    Returns `{"groups": [{group, assets: [{symbol, label, cells: {horizon: cell}}]}], "horizons": [...]}`:
    one row per ASSET, one cell per horizon. Raw data (direction, confidence, dm p-value, live hit rate,
    live tally per movement) -- the
    ok/warning state and badge label are computed in the template, same
    convention as `universe.html`'s own inline `{% set state = ... %}`, not
    precomputed here as HTML strings."""
    alpha = kind == "alpha"
    conn = trackdb.connect(db_path)
    try:
        if alpha:
            alpha_labels = _alpha_run_labels(conn)
            all_symbols = [label for label, _, _ in alpha_labels]
            item_groups = {"Modèles alpha": [(label, f"{asset} α vs {bench}") for label, asset, bench in alpha_labels]}
            trained = {int(r[0]) for r in conn.execute("SELECT DISTINCT horizon FROM run WHERE target LIKE ? ESCAPE '\\'",
                                                       ("%\\_\\_alpha\\_%",))}
            horizons = sorted(trained & set(D.SELECTABLE_HORIZONS)) or list(D.DEFAULT_HORIZONS)
            market_class = {label: session_calendar.classify_asset_class(asset) for label, asset, _ in alpha_labels}
        else:
            item_groups = _directional_prediction_groups(conn)
            if only is not None:          # fiche d'un actif : une seule ligne, ses horizons seulement
                item_groups = {g: [(sym, label) for sym, label in items if sym == only] for g, items in item_groups.items()}
                item_groups = {g: items for g, items in item_groups.items() if items} or {_OTHER_ASSETS_GROUP: [(only, only)]}
            all_symbols = [sym for items in item_groups.values() for sym, _ in items]
            market_class = {sym: session_calendar.classify_asset_class(sym, forms.TARGET_SOURCE_BY_SYMBOL.get(sym, "yfinance"))
                            for sym in all_symbols}
            # Colonnes = horizons par defaut + tout horizon deja entraine (ex. 15/20/30 j).
            trained = {int(r[0]) for r in (conn.execute("SELECT DISTINCT horizon FROM run WHERE target = ?", (only,)) if only is not None
                                           else conn.execute("SELECT DISTINCT horizon FROM run"))}
            horizons = sorted(set(D.DEFAULT_HORIZONS) | (trained & set(D.SELECTABLE_HORIZONS)))
        # `report` : calcul d'une vue en tâche de fond -- chaque lecture annonce son étape à la barre de chargement (`view_cache.current_progress`).
        step = view_cache.current_progress().step if report else (lambda label: None)
        step("Derniers signaux")
        preds = trackhistory.latest_predictions_by_target_and_horizon(conn, all_symbols, horizons)
        step("Mesures de direction")
        metrics = trackhistory.direction_metrics_by_target_and_horizon(conn, all_symbols, horizons)
        before = trackhistory.previous_signals(conn, preds)          # AF30 : ce qui a changé depuis la séance précédente
        step("Fiabilité live")
        live_hit_rates = trackhistory.live_hit_rate_by_target_and_horizon(conn, all_symbols, horizons)
        step("Suivi par mouvement")
        tallies = trackhistory.live_class_tally_by_target_and_horizon(conn, all_symbols, horizons)
        step("Dérive et métriques")
        last_values = trackdb.asset_last_values(conn, all_symbols)
        drift = trackhistory.drift_badges(conn, all_symbols, horizons)
        # VI15 : cours des dernières séances vus par les signaux live (mini-courbe de la colonne de l'actif) ; sans objet pour l'alpha.
        price_trails = {} if alpha else trackhistory.live_price_trail(conn, all_symbols)
        # Un modèle au score impossible (fuite de données) n'affiche pas de signal : `validation/suspicion.py`.
        shown = trackdb.batch_best_metrics(conn, sorted({p["run_id"] for p in preds.values()}))
        # D17 : de quoi dire pourquoi une case n'a pas de signal du jour (`tracking/no_signal.py`).
        trained_pairs = no_signal.trained_pairs(conn, all_symbols, horizons)
        frozen = no_signal.frozen_series(conn)
        n_alpha = len(_alpha_run_labels(conn)) if not alpha else len(all_symbols)
    finally:
        conn.close()
    step("Assemblage du tableau")
    try:
        stale = data_health.stale_targets()
    except (OSError, ValueError):          # index des séries illisible : la raison « données arrêtées » manque, le tableau reste
        stale = {}

    now = utc_now()
    today = now.date()
    signals = _PREDICTION_SIGNALS_ALPHA if alpha else _PREDICTION_SIGNALS
    groups = []
    for group_name, items in item_groups.items():
        assets = []
        for sym, label in items:
            cells = {}
            for h in horizons:
                pred = preds.get((sym, h))
                dm = (metrics.get((sym, h)) or {}).get("dm_result") if metrics.get((sym, h)) else None
                hit_rate = live_hit_rates.get((sym, h))
                tally = tallies.get((sym, h))
                signal = None
                market_closed = False
                suspect = None
                market = None
                if pred:
                    scores = shown.get(pred["run_id"], {})
                    suspect = suspicion.suspect_reason(scores.get("holdout")) or suspicion.suspect_reason(scores.get("test"))
                    signal = None if suspect else signals.get((pred["direction"], pred["amplitude"]))
                    try:
                        session = date.fromisoformat(str(pred["ts"])[:10])
                        market_closed = session < today
                        if pred["split"] == "live":
                            market = _market_view(market_class.get(sym, "other"), session, now, pred.get("bar_final"),
                                                  pred.get("ref_price"), h, last_values.get(sym), symbol=sym)
                    except ValueError:
                        market_closed = False
                # D13 : l'ensemble conforme de direction ne contient pas une seule direction : la case dit « pas d'avis ».
                conformal_set = pred.get("conformal") if pred and pred["split"] == "live" else None
                cells[h] = {
                    "symbol": sym,
                    "market": market,
                    "extrapolation": pred.get("extrapolation") if pred else None,
                    "conformal": conformal_set,
                    "no_opinion": conformal_set in ("both", "none") and signal is not None,
                    "no_signal": no_signal.reason(pred, trained=(sym, h) in trained_pairs, suspect=suspect, signal=signal,
                                                  last_value=last_values.get(sym), stale=sym in stale, frozen=sym in frozen),
                    "horizon": h,
                    "change": _signal_change(pred, before.get((sym, h)), signals) if signal else None,
                    "direction": pred["direction"] if pred else None,
                    "signal": signal,
                    "confidence": pred["confidence"] if pred else None,
                    "p_up": pred.get("p_up") if pred else None,
                    "p_up_calibrated": bool(pred and pred.get("p_up_calibrated")),
                    "reliability": pred.get("reliability") if pred else None,
                    "ts": pred["ts"] if pred else None,
                    "split": pred["split"] if pred else None,
                    "market_closed": market_closed,
                    "run_id": pred["run_id"] if pred else None,
                    "suspect": suspect,
                    "dm_p_value": dm["p_value"] if dm else None,
                    "dm_sample": dm.get("sample") if dm else None,
                    "drift": drift.get((sym, h)),
                    "live_hit_rate": hit_rate["hit_rate"] if hit_rate else None,
                    "live_hit_rate_n": hit_rate["n"] if hit_rate else None,
                    "tally": _tally_view(tally),
                }
            assets.append({"symbol": sym, "label": label, "cells": cells, "trail": price_trails.get(sym)})
        groups.append({"group": group_name, "assets": assets})
    return {"groups": groups, "horizons": horizons, "kind": kind, "n_alpha": n_alpha}


def _signal_change(pred: dict, before: dict | None, signals: dict) -> dict | None:
    """AF30 : le signal de la séance précédente, et en quoi celui du jour diffère : `direction` (hausse / baisse), `strength` (même sens,
    autre intensité) ou None (inchangé). Sans signal récent à comparer : None."""
    label = signals.get((before["direction"], before["amplitude"])) if before else None
    if label is None:
        return None
    kind = "direction" if before["direction"] != pred["direction"] else "strength" if before["amplitude"] != pred["amplitude"] else None
    return {"kind": kind, "date": before["date"], "before": label, "same_model": before["same_model"]}


# (direction, amplitude) -> (libelle, fleches, etat du badge) : les 4 mouvements du modele. Une baisse est rouge (`error` = `--neg`) :
# le jaune (`warning`) reste a l'alerte.
_PREDICTION_SIGNALS = {
    ("UP", "FORT"): ("Hausse forte", "▲▲", "ok"),
    ("UP", "FAIBLE"): ("Hausse faible", "▲", "ok"),
    ("DOWN", "FAIBLE"): ("Baisse faible", "▼", "error"),
    ("DOWN", "FORT"): ("Baisse forte", "▼▼", "error"),
}
# Idem pour un modèle alpha : il prédit l'écart de rendement face au benchmark, pas le sens du prix.
_PREDICTION_SIGNALS_ALPHA = {
    ("UP", "FORT"): ("Surperformance forte", "▲▲", "ok"),
    ("UP", "FAIBLE"): ("Surperformance faible", "▲", "ok"),
    ("DOWN", "FAIBLE"): ("Sous-performance faible", "▼", "error"),
    ("DOWN", "FORT"): ("Sous-performance forte", "▼▼", "error"),
}
_LIVE_CLASS_ORDER = (3, 2, 1, 0)  # indices de classe : 3 hausse forte ... 0 baisse forte
_LIVE_CLASS_LABELS = {3: "Hausse forte", 2: "Hausse faible", 1: "Baisse faible", 0: "Baisse forte"}


_LIVE_CLASS_ARROWS = {3: "▲▲", 2: "▲", 1: "▼", 0: "▼▼"}


def _pct(hits: int, n: int) -> int | None:
    return round(100 * hits / n) if n else None


def _journal_entry(rec: dict) -> dict:
    """Une ligne du journal : ce que le modèle avait prédit, ce qui s'est passé, et le verdict (`exact` : bon mouvement ;
    `direction` : bon sens mais mauvaise intensité ; `wrong` : mauvais sens). Sans classe réalisée (ligne antérieure à la
    migration 0028), seul le sens est connu."""
    pred, up, y_class = rec["pred"], rec["up"], rec["y_class"]
    if y_class is not None and y_class == pred:
        verdict = "exact"
    elif (pred >= 2) == up:
        verdict = "direction"
    else:
        verdict = "wrong"
    real = _LIVE_CLASS_LABELS.get(y_class, "Hausse" if up else "Baisse")
    return {"date": str(rec["ts"])[:10], "predicted": _LIVE_CLASS_LABELS.get(pred, str(pred)), "real": real,
            "verdict": verdict}


def _tally_view(tally: dict | None) -> dict | None:
    """Suivi live prêt à afficher : la matrice prédit × réel sur les 4 mouvements avec le % de réussite de chaque classe,
    la même chose réduite aux 2 directions, et le journal des derniers signaux jugés.

    `matrix` : une ligne par mouvement prédit ; `cells` = effectifs par mouvement réalisé (même ordre que `columns`),
    `pct` = part de bonnes prédictions (case de la diagonale / jugés). `exact + intensity + wrong_way = n` : l'erreur
    d'intensité (hausse forte prédite, hausse faible réalisée) garde le bon sens, l'erreur de sens est la plus coûteuse.
    `direction` / `direction_matrix` : HAUSSE / BAISSE seules (inclut les signaux sans classe réalisée)."""
    if not tally:
        return None
    classes = []
    for c in _LIVE_CLASS_ORDER:
        row = (tally.get("matrix") or {}).get(c, {})
        n = sum(row.values())
        up = c >= 2
        exact = row.get(c, 0)
        same_side = sum(v for a, v in row.items() if (a >= 2) == up)
        classes.append({"label": _LIVE_CLASS_LABELS[c], "arrow": _LIVE_CLASS_ARROWS[c], "n": n, "hits": exact,
                        "exact": exact, "pct": _pct(exact, n),
                        "intensity": same_side - exact, "wrong_way": n - same_side,
                        "cells": [row.get(a, 0) for a in _LIVE_CLASS_ORDER],
                        "share": {_LIVE_CLASS_LABELS[a]: row.get(a, 0) for a in _LIVE_CLASS_ORDER}})
    d = tally.get("direction") or {"up": {"up": 0, "down": 0}, "down": {"up": 0, "down": 0}}
    direction = []
    for side, label in (("up", "Hausse prédite"), ("down", "Baisse prédite")):
        n = d[side]["up"] + d[side]["down"]
        hits = d[side][side]
        direction.append({"label": label, "n": n, "hits": hits, "wrong": n - hits, "pct": _pct(hits, n),
                          "cells": [d[side]["up"], d[side]["down"]]})
    n_four = sum(c["n"] for c in classes)
    exact_four = sum(c["exact"] for c in classes)
    return {
        "since": str(tally["since"])[:10],
        "pending": tally["pending"],
        "direction_n": tally["direction_n"],
        "direction_hits": tally["direction_hits"],
        # Taux de réussite en direction (hit rate) : part des signaux jugés dont le sens (hausse / baisse) était le bon.
        "direction_pct": _pct(tally["direction_hits"], tally["direction_n"]),
        "classes": classes,
        "columns": [{"label": _LIVE_CLASS_LABELS[a], "arrow": _LIVE_CLASS_ARROWS[a]} for a in _LIVE_CLASS_ORDER],
        "direction": direction,
        "n_four": n_four,
        "four_hits": exact_four,
        "four_pct": _pct(exact_four, n_four),
        "journal": [_journal_entry(r) for r in tally.get("recent") or []],
    }


@app.get("/predictions")
def predictions_page(request: Request, dm_alpha: float = trackhistory.DM_SIGNIFICANCE_ALPHA,
                     kind: str = "directional", view: str = "asset"):
    """feature/predictions-overview: tableau universel (cible x horizon) -- signal, significativité Diebold-Mariano, fiabilité
    live. La page n'envoie que son cadre (titre, onglets, légende) ; le tableau, qui lit ~24 millions de prédictions
    (3 s sur la vraie base), arrive par `/fragments/predictions` après l'affichage et est mémorisé tant que la base ne change pas.

    `live_hit_rate_window`/`live_hit_rate_warning_threshold` (Phase 3): passés au fragment pour nommer la fenêtre et le seuil
    plutôt que de coder un nombre qui pourrait diverger de `tracking/history.py`.

    flexibility-gaps Gap 2: `dm_significance_alpha` (`?dm_alpha=`, défaut `tracking.history.DM_SIGNIFICANCE_ALPHA` = 0.05).

    `view=horizon` : les mêmes signaux regroupés par horizon puis par classe d'actifs, avec l'avantage mesuré sur les signaux live
    déjà jugés (`tracking/live_edge.py`) ; réservé aux modèles directionnels (un modèle alpha prédit un écart, pas un sens)."""
    dm_alpha = _validate_alpha(dm_alpha, "dm_alpha")
    kind = "alpha" if kind == "alpha" else "directional"
    view = "horizon" if (view == "horizon" and kind != "alpha") else "asset"
    conn = trackdb.connect()
    try:
        n_alpha = len(_alpha_run_labels(conn))
    finally:
        conn.close()
    return templates.TemplateResponse(
        request, "predictions.html",
        {"kind": kind, "view": view, "n_alpha": n_alpha, "live_refresh": live_refresh.refresh_status(),
         "dm_significance_alpha": dm_alpha, "refresh_views": [predictions_snapshot.VIEW.name], "refresh_live": True,
         **_i18n_context(request)},
    )


_CELL_INDEX: dict = {"key": None, "cells": {}}


def _snapshot_cell(payload: dict, kind: str, symbol: str, horizon: int) -> dict | None:
    """Une case de l'instantané, retrouvée par (kind, actif, horizon) ; l'index se refait quand l'instantané change."""
    if _CELL_INDEX["key"] != payload["computed_at"]:
        _CELL_INDEX["cells"] = {(k, a["symbol"], h): c for k in ("directional", "alpha") for g in payload[k]["groups"]
                                for a in g["assets"] for h, c in a["cells"].items()}
        _CELL_INDEX["key"] = payload["computed_at"]
    return _CELL_INDEX["cells"].get((kind, symbol, horizon))


@app.get("/fragments/pred-pop")
def prediction_popover_fragment(request: Request, symbol: str, h: int, kind: str = "directional",
                                dm_alpha: float = trackhistory.DM_SIGNIFICANCE_ALPHA):
    """Détail (popover) d'une case de /predictions, lu dans l'instantané : le tableau est trop grand pour embarquer le détail de chaque case
    (500 actifs x 9 horizons), le navigateur le demande au survol."""
    dm_alpha = _validate_alpha(dm_alpha, "dm_alpha")
    kind = "alpha" if kind == "alpha" else "directional"
    payload = predictions_snapshot.load()
    cell = None if payload is None else _snapshot_cell(payload, kind, symbol, h)
    if cell is None:
        raise HTTPException(status_code=404, detail="Case inconnue")
    _refresh_cell(cell, utc_now())               # l'état ouvert / fermé est celui de MAINTENANT, pas celui du calcul de l'instantané
    return templates.TemplateResponse(
        request, "_pred_pop.html",
        {"cell": cell, "symbol": symbol, "dm_significance_alpha": dm_alpha,
         "live_hit_rate_warning_threshold": trackhistory.LIVE_HIT_RATE_WARNING_THRESHOLD, **_i18n_context(request)})


def _asset_overview_from_snapshot(symbol: str) -> dict | None:
    """Les cases d'un actif lues dans l'instantané de /predictions (rien à recalculer à l'ouverture de sa fiche) ; None si l'instantané
    n'existe pas encore ou ne connaît pas cet actif : la fiche calcule alors sa seule ligne."""
    payload = predictions_snapshot.load()
    if payload is None:
        return None
    overview = payload["directional"]
    for group in overview["groups"]:
        for asset in group["assets"]:
            if asset["symbol"] == symbol:
                single = {"groups": [{"group": group["group"], "assets": [asset]}], "horizons": overview["horizons"],
                          "kind": overview["kind"], "n_alpha": overview["n_alpha"]}
                return _refresh_time_dependent(single, utc_now())
    return None


@app.get("/fragments/asset-signals/{symbol}")
def asset_signals_fragment(request: Request, symbol: str, dm_alpha: float = trackhistory.DM_SIGNIFICANCE_ALPHA):
    """Fiche d'un actif : ses signaux du jour, un par horizon (même cellule et même bulle que `/predictions`), avec le champion de
    chaque horizon. Chargé par `static/lazy.js` après l'affichage de la page."""
    if symbol not in forms.TARGET_SOURCE_BY_SYMBOL:
        raise HTTPException(status_code=404, detail="Cible inconnue")
    dm_alpha = _validate_alpha(dm_alpha, "dm_alpha")
    if is_withdrawn_target(symbol):
        # série macro ou actif rétrogradé : ses anciens signaux seraient de la fausse information (`config/targets.py`)
        return HTMLResponse(f'<p class="hint">{html.escape(i18n.translator(i18n.get_lang(request))("as_signals_withdrawn"))}</p>')
    overview = _asset_overview_from_snapshot(symbol) or _predictions_overview("directional", only=symbol)
    cells = overview["groups"][0]["assets"][0]["cells"] if overview["groups"] else {}
    conn = trackdb.connect()
    try:
        champions = asset_view.champions_by_horizon(conn, symbol)
        values = asset_view.value_champions(conn, symbol)
    finally:
        conn.close()
    horizons = sorted({h for h in overview["horizons"] if cells.get(h, {}).get("direction") or h in champions} | set(values))
    return templates.TemplateResponse(
        request, "_asset_signals.html",
        {"symbol": symbol, "cells": cells, "horizons": horizons, "champions": champions, "values": values,
         "live_hit_rate_warning_threshold": trackhistory.LIVE_HIT_RATE_WARNING_THRESHOLD,
         "dm_significance_alpha": dm_alpha, **_i18n_context(request)},
    )


def _class_signal_rows(conn: sqlite3.Connection, symbols: list[str]) -> dict[str, list]:
    """Le dernier signal de chaque horizon par défaut des `symbols` : `{symbole: [[horizon, flèches, état, libellé]]}`. Un modèle au score
    impossible n'affiche rien (`validation/suspicion.py`), comme sur `/predictions`. Une seule lecture groupée, sans les tableaux de fiabilité
    et de dérive de la vue complète (89 s sur la vraie base) : seul le signal compte ici."""
    preds = trackhistory.latest_predictions_by_target_and_horizon(conn, symbols, list(D.DEFAULT_HORIZONS)) if symbols else {}
    shown = trackdb.batch_best_metrics(conn, sorted({p["run_id"] for p in preds.values()}))
    out: dict[str, list] = {}
    for (sym, h), pred in sorted(preds.items()):
        scores = shown.get(pred["run_id"], {})
        if suspicion.suspect_reason(scores.get("holdout")) or suspicion.suspect_reason(scores.get("test")):
            continue
        signal = _PREDICTION_SIGNALS.get((pred["direction"], pred["amplitude"]))
        if signal:
            out.setdefault(sym, []).append([h, signal[1], signal[2], signal[0]])
    return out


@app.get("/api/class-signals/{class_key}")
async def class_signals_api(request: Request, class_key: str):
    """Pages de classes d'actifs : le signal de chaque horizon de chaque actif entraîné de la classe, `{symbole: [[horizon, flèches, état,
    libellé]]}`. Mémorisé tant que la base ne change pas ; le premier calcul (quelques secondes à quelques dizaines de secondes sur la
    vraie base, disque froid) se fait en tâche de fond : la page est déjà ouverte."""
    cls = asset_classes.BY_KEY.get(class_key)
    if cls is None:
        raise HTTPException(status_code=404, detail="Classe inconnue")
    t = i18n.translator(i18n.get_lang(request))

    def compute() -> dict[str, list]:
        snap = cached_views.CLASS_STATS.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)
        if snap is None:
            return {}
        stats = snap.value
        conn = trackdb.connect()
        try:
            symbols = [sym for g in cls.groups for sym, *_ in forms.TARGET_GROUPS.get(g, [])
                       if stats.get(sym, {}).get("directional", {}).get("n_done", 0) > 0]
            return memo.memoize(conn, ("class-signals", class_key), lambda: _class_signal_rows(conn, symbols))
        finally:
            conn.close()

    rows = await run_in_threadpool(compute)
    return {sym: [[h, arrows, state, t.tx(label)] for h, arrows, state, label in row] for sym, row in rows.items()}


@app.get("/api/refresh-status")
def refresh_status_api(request: Request, views: str = "", live: int = 0):
    """Où en est l'actualisation des vues de la page ouverte (`static/refresh_bar.js`, 2 s pendant un calcul, 15 s sinon) : pour chaque vue
    demandée (`?views=a,b`) si elle se recalcule, l'étape et l'avancement (None = indéterminé), et avec `?live=1` la passe de prédictions de l'app. Lecture en mémoire,
    jamais de calcul."""
    t = i18n.translator(i18n.get_lang(request))
    wanted = {v for v in views.split(",") if v}
    out = []
    for state in view_cache.all_status():
        if state["name"] in wanted:
            out.append({**state, "title": t(f"rb_view_{state['name']}"), "label": None if not state["label"] else t.tx(state["label"])})
    passe = live_refresh.refresh_status()
    return {"views": out, "live": ({"running": passe["running"], "done": passe["done"], "total": passe["total"],
                                   "finished_at": passe.get("finished_at")} if live else None)}


@app.get("/fragments/predictions")
def predictions_fragment(request: Request, dm_alpha: float = trackhistory.DM_SIGNIFICANCE_ALPHA,
                         kind: str = "directional"):
    """Fragment HTML du tableau des prédictions (chargé par `static/lazy.js`)."""
    dm_alpha = _validate_alpha(dm_alpha, "dm_alpha")
    kind = "alpha" if kind == "alpha" else "directional"
    payload = _predictions_snapshot()
    if payload is None:
        return templates.TemplateResponse(request, "_predictions_preparing.html", _i18n_context(request), status_code=202)
    overview = _refresh_time_dependent(payload[kind], utc_now())
    return templates.TemplateResponse(
        request, "_predictions_body.html",
        {**overview, "live_hit_rate_window": trackhistory.LIVE_HIT_RATE_WINDOW,
         "live_hit_rate_warning_threshold": trackhistory.LIVE_HIT_RATE_WARNING_THRESHOLD,
         "dm_significance_alpha": dm_alpha, **_snapshot_context(payload), **_i18n_context(request)},
    )


@app.get("/fragments/predictions-horizon")
def predictions_horizon_fragment(request: Request, dm_alpha: float = trackhistory.DM_SIGNIFICANCE_ALPHA):
    """Vue « Par horizon » de `/predictions` : signaux du jour regroupés par horizon puis par classe d'actifs, et avantage live mesuré
    (`tracking/live_edge.py`). Réutilise le tableau mémorisé de `/fragments/predictions` (même clé) ; l'avantage a sa propre mémoïsation."""
    dm_alpha = _validate_alpha(dm_alpha, "dm_alpha")
    payload = _predictions_snapshot()
    if payload is None:
        return templates.TemplateResponse(request, "_predictions_preparing.html", _i18n_context(request), status_code=202)
    overview = _refresh_time_dependent(payload["directional"], utc_now())
    return templates.TemplateResponse(
        request, "_predictions_horizon.html",
        {**live_edge_view.build(overview, payload["edge"]), "live_hit_rate_warning_threshold": trackhistory.LIVE_HIT_RATE_WARNING_THRESHOLD,
         "dm_significance_alpha": dm_alpha, **_snapshot_context(payload), **_i18n_context(request)},
    )


BL_DEFAULT_HORIZON = 5


def _bl_horizons() -> list[int]:
    """Horizons proposés à Black-Litterman : les horizons sélectionnables hors horizons descriptifs (252/504/756 j)."""
    return [h for h in D.SELECTABLE_HORIZONS if h not in D.DESCRIPTIVE_HORIZONS]


@app.get("/fragments/portfolio-bl")
def portfolio_bl_fragment(request: Request, horizon: int = BL_DEFAULT_HORIZON):
    """Portefeuille Black-Litterman de /portfolio (prix déjà en cache, P(hausse) calibrées), chargé après la page."""
    if horizon not in _bl_horizons():
        raise HTTPException(status_code=400, detail=f"horizon inconnu : {horizon}")
    snap = cached_views.PORTFOLIO_BL.get(horizon, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return _preparing_fragment(request, (cached_views.PORTFOLIO_BL, horizon, None))
    return templates.TemplateResponse(
        request, "_portfolio_bl.html",
        {"bl": snap.value["overview"], "rows": snap.value["rows"], **_view_context((cached_views.PORTFOLIO_BL, horizon, snap)),
         **_i18n_context(request)})


@app.get("/portfolio")
def portfolio_page(request: Request, pairs: str | None = None, bl_horizon: int = BL_DEFAULT_HORIZON):
    """Phase 8 (feature/portfolio-view): cross-asset aggregated synthesis --
    bullish/bearish signal counts per `DEFAULT_TARGET_GROUPS` category, plus
    contradiction detection between historically correlated pairs (DXY/EUR-
    USD, WTI/Brent, S&P500/VIX -- see
    `tracking.portfolio.CORRELATED_PAIRS`). All aggregation happens in
    `tracking.portfolio.portfolio_overview()`, which sources its data from
    the SAME grouped query `/predictions` already uses
    (`history.latest_predictions_by_target_and_horizon`) -- no new DB query
    written for this page, same read-only-on-every-request philosophy as
    every other page in this module.

    flexibility-gaps Gap 6: `pairs` (`?pairs=`, GET form on `portfolio.html`
    itself -- one `symbol_a:symbol_b:sens` per line) overrides the
    hardcoded `CORRELATED_PAIRS`. Not routed through `/launch`: that form
    builds a `RunConfig` for the ML pipeline, which this read-only,
    run-independent aggregation page has no relationship to (it reads
    `latest_predictions_by_target_and_horizon` directly, not any specific
    run's config) -- a GET query param on this page's own route, same
    pattern as every other display-time override in this session
    (`?zscore_window=` on `/api/asset-stats`, `?dm_alpha=`/`?fdr_alpha=`
    above), fits the data flow here. Malformed input (see
    `tracking.portfolio.parse_correlated_pairs`) is this route's only 400;
    missing/blank keeps the 3 defaults."""
    try:
        trackportfolio.parse_correlated_pairs(pairs)             # saisie invalide : 400 tout de suite, avant tout calcul
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    key = (pairs or "").strip()                                   # le texte saisi est la clé de la vue : chaque jeu de paires a son instantané
    snap = cached_views.PORTFOLIO.get(key, wait_first=cached_views.FIRST_BUILD_WAIT_S)
    if snap is None:
        return _preparing_page(request, (cached_views.PORTFOLIO, key, None))
    # La synthèse des signaux et les poids HRP (calcul indépendant, prix en cache local) viennent du même instantané ; un échec du panneau
    # HRP y est déjà devenu un panneau vide (`cached_views._portfolio`).
    overview = snap.value["overview"]
    return templates.TemplateResponse(
        request, "portfolio.html",
        {
            "overview": overview,
            "pairs_text": trackportfolio.format_correlated_pairs(overview["pairs_used"]),
            "hrp": snap.value["hrp"],
            "bl_horizon": bl_horizon if bl_horizon in _bl_horizons() else BL_DEFAULT_HORIZON,
            "bl_horizons": _bl_horizons(),
            **_view_context((cached_views.PORTFOLIO, key, snap)),
            **_i18n_context(request),
        },
    )


@app.post("/api/drift/{target}/{horizon}")
def api_measure_drift(target: str, horizon: int):
    """Roadmap bloc 3 -- on-demand PSI of the exported model's features for
    ONE (target, horizon) (`explain.compute_drift_for_ticker_horizon`, which
    records it in `drift_psi_history`, read by the /predictions badge).
    Rebuilds the feature pool: an explicit user action, never a page loop."""
    from patrick.live import explain as explain_module
    from patrick.validation.drift import data_drift_status

    try:
        result = explain_module.compute_drift_for_ticker_horizon(target, horizon)
    except (ValueError, FileNotFoundError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=f"Mesure impossible : {exc}") from exc
    if not result:
        raise HTTPException(status_code=404, detail="Pas de modèle exporté avec une référence de dérive "
                                                    "pour cette cible et cet horizon (ou historique récent insuffisant).")
    features = sorted(({"feature": f, "psi": v["psi"], "status": v.get("status") or data_drift_status(v["psi"])}
                       for f, v in result.items()), key=lambda r: -r["psi"])
    return {"target": target, "horizon": horizon, "features": features}


# Roadmap bloc 4 -- PATRIMOINE (pages /patrimoine, /mouvements + /api/wealth/*).
wealth_routes.register(app, templates, lambda request: _i18n_context(request))

# Application de bureau : page Réglages (/reglages) et API /api/app/* (dossier partagé, mises à jour, fenêtre).
settings_routes.register(app, templates, lambda request: _i18n_context(request))

# Refonte Simulation + Fonds (chantier 1) : pages /simulate, /fonds et API /api/fund/*.
fund_routes.register(app, templates, lambda request: _i18n_context(request))

# Page Exploration (/exploration) et API /api/exploration/* : études statistiques entre actifs (patrick/exploration/).
exploration_routes.register(app, templates, lambda request: _i18n_context(request))
# Page Économétrie (/econometrie) et API /api/econometrics/* : l'économétrie d'une série à la fois (patrick/econometrics/).
econometrics_routes.register(app, templates, lambda request: _i18n_context(request))
# Section Connaissances (/connaissances) : parcours, cours (docs/cours/) et dictionnaire du quant (patrick/knowledge/).
knowledge_routes.register(app, templates, lambda request: _i18n_context(request))

# Page News (/news) et API /api/news/* : flux de nouvelles point-in-time, sentiment par actif (patrick/text/).
news_routes.register(app, templates, lambda request: _i18n_context(request))

# Page Résultats (/resultats) et API /api/earnings/* : événements de résultats, event study et bibliothèque d'études (patrick/earnings/).
earnings_routes.register(app, templates, lambda request: _i18n_context(request))

# Page Reinforcement learning (/rl) et API /api/rl/* : cadrage, lancement et lecture des runs RL (patrick/rl/).
rl_routes.register(app, templates, lambda request: _i18n_context(request))

# Pages d'analyse des entraînements (/runs/{id}/analyse, /analyses) et API /api/runs/{id}/analysis/* (patrick/analysis/).
analysis_routes.register(app, templates, lambda request: _i18n_context(request))

# Page Risque (/risque) et API /api/risque/* : VaR/ES, contributions, crises, simulation marche avant, écarts à une cible (patrick/analysis/portfolio_risk.py).
risk_routes.register(app, templates, lambda request: _i18n_context(request))
decisions_routes.register(app, templates, lambda request: _i18n_context(request))      # journal des décisions humaines
volatility_routes.register(app, templates, lambda request: _i18n_context(request))
fundamentals_routes.register(app, templates, lambda request: _i18n_context(request))
hypotheses_routes.register(app, templates, lambda request: _i18n_context(request))     # D42

# Page Données (/donnees) et API /api/donnees/* : data lake, vue point dans le temps, révisions, calendrier, listes de suivi, import (patrick/analysis/data_explorer.py).
data_routes.register(app, templates, lambda request: _i18n_context(request))

# Recherche d'actifs de la palette (/api/asset-index) et page Écrans côte à côte (/split).
workbench_routes.register(app, templates, lambda request: _i18n_context(request))

# Page Placements (/placements) et API /api/placements/* : simulation complète à partir de VL importées (patrick/placements/).
placements_routes.register(app, templates, lambda request: _i18n_context(request))

# Page Stratégies (/strategies) et API /api/strategies/* : laboratoire acheter avant / vendre après un événement, straddles (patrick/strategylab/).
strategies_routes.register(app, templates, lambda request: _i18n_context(request))

# Fiche d'un actif : export Excel, volatilité prévue, valorisation, carte de chaleur, frise des champions (B6, sortis de ce fichier).
assets_routes.register(app, templates, lambda request: _i18n_context(request))


def _check_min_history_years(min_history_years: int) -> None:
    bounds = D.MIN_HISTORY_YEARS_BOUNDS
    if not bounds["min_allowed"] <= min_history_years <= bounds["max_allowed"]:
        raise HTTPException(status_code=400, detail=f"min_history_years doit être compris entre "
                                                    f"{bounds['min_allowed']} et {bounds['max_allowed']}.")


def _asset_class_context(request: Request, class_key: str, min_history_years: int) -> dict:
    """Cadre des pages de classes d'actifs (`templates/asset_class.html`) : la classe et la grille de cours (si la classe est assez petite).
    Rien ne lit la base ici, la page s'ouvre tout de suite : compteurs et tableaux arrivent par `/fragments/asset-class/{classe}`."""
    _check_min_history_years(min_history_years)
    cls = asset_classes.BY_KEY[class_key]
    items = [(sym, label) for g in cls.groups for sym, label, *_ in forms.TARGET_GROUPS.get(g, [])]
    panels = ([{"symbol": sym, "label": label, "slug": forms.slug_target(sym)} for sym, label in items] if len(items) <= 40 else [])
    return {"cls": cls, "panels": panels, "min_years": min_history_years, **_i18n_context(request)}


@app.get("/fragments/asset-class/{class_key}")
def asset_class_fragment(request: Request, class_key: str, min_history_years: int = D.DEFAULT_MIN_HISTORY_YEARS):
    """Compteurs, recherche, filtres et tableaux d'une classe d'actifs : une ligne par cible avec son historique et ses modèles
    directionnels / alpha. Chargé par `static/lazy.js` ; la lecture de tous les runs est mémorisée tant que la base ne change pas."""
    if class_key not in asset_classes.BY_KEY:
        raise HTTPException(status_code=404, detail="Classe inconnue")
    _check_min_history_years(min_history_years)
    stats = cached_views.CLASS_STATS.get(None, wait_first=cached_views.FIRST_BUILD_WAIT_S)     # la lecture de tous les runs : en cache
    if stats is None:
        return _preparing_fragment(request, (cached_views.CLASS_STATS, None, None))
    conn = trackdb.connect()
    try:
        page = class_overview.class_page(conn, class_key, forms.TARGET_GROUPS, min_history_years, stats=stats.value)
    finally:
        conn.close()
    return templates.TemplateResponse(
        request, "_asset_class_body.html",
        {"cls": page["class"], "groups": page["groups"], "kpi": page["kpi"], "min_years": min_history_years,
         **_view_context((cached_views.CLASS_STATS, None, stats)), **_i18n_context(request)})


def _register_asset_class_pages() -> None:
    """Une page par classe d'actifs (hors Equity et Macro, qui ont leur propre gabarit) : mêmes colonnes, mêmes filtres."""
    def make(class_key: str):
        def page(request: Request, min_history_years: int = D.DEFAULT_MIN_HISTORY_YEARS):
            # la page Crypto décrit en plus les variables de contexte crypto (ADR 0035)
            return templates.TemplateResponse(request, "crypto.html" if class_key == "crypto" else "asset_class.html",
                                              _asset_class_context(request, class_key, min_history_years))
        page.__name__ = f"{class_key}_page"
        return page

    for cls in asset_classes.ASSET_CLASSES:
        if cls.key not in ("equity", "macro"):
            app.add_api_route(cls.url, make(cls.key), methods=["GET"], name=f"{cls.key}_page")


_register_asset_class_pages()


# A20 : page Macro et ses fragments (webapp/routes/macro.py), à la place d'origine.
macro_routes.register(app, templates, lambda request: _i18n_context(request))


@app.get("/equities")
def equities_legacy_redirect():
    """Ancienne page « Actions individuelles » : devenue le module Equity (`/equity`)."""
    return RedirectResponse("/equity", status_code=308)


@app.get("/equity")
def equity_page(request: Request, min_history_years: int = D.DEFAULT_MIN_HISTORY_YEARS):
    """Module Equity : toutes les actions de l'univers (US, France, Allemagne, Royaume-Uni, Europe, Asie), avec pour chacune
    son historique et ses modèles directionnels / alpha ; puis les features propres aux actions (contexte de marché) et
    celles qui ne s'appliquent pas."""
    ctx = _asset_class_context(request, "equity", min_history_years)
    return templates.TemplateResponse(
        request, "equity.html",
        {**ctx, "exclusions": guida.equity_feature_exclusions(), "context_features": equity_context.describe()},
    )


@app.get("/api/asset-stats/{symbol}")
def asset_stats_api(
    symbol: str,
    period: str = "5y",
    zscore_window: int = asset_stats.ZSCORE_WINDOW,
    ma_windows: str | None = None,
    long_windows_bars: str | None = None,
    events: bool = False,
):
    """`events=1` (page d'un actif, D3) : ajoute les changements de champion et les publications de résultats à poser sur la courbe.

    feature/ticker-stats-panel: fetched client-side, once per panel, by
    `asset_stats.js`. Same data-access path as `/api/preview/{symbol}`
    (`forms.TARGET_SOURCE_BY_SYMBOL` -> `market_data.price_history`) --
    `asset_stats.compute_stats` only adds the display-stats layer on top,
    it does not fetch anything itself. `period="5y"`: comfortably covers
    every window this module computes (longest is the 252-bar view /
    200-bar MA) without requesting `"max"` for every asset on every page
    load.

    flexibility-gaps Gap 1: `zscore_window`/`ma_windows`/`long_windows_bars`
    (e.g. `?zscore_window=90&ma_windows=20,50,100`) override
    `asset_stats.py`'s fixed `ZSCORE_WINDOW`/`MA_WINDOWS`/`LONG_WINDOWS_BARS`
    defaults -- unset means unchanged default, matching every other
    optional query param in this module. Only this API route takes the
    parameter: `/commodities`/`/macro` (`commodities_page`/`macro_page`
    above) render static panel skeletons with no computation of their own
    (see their docstrings and `asset_stats.py` module docstring) --
    `asset_stats.js` fetches this route per panel without forwarding any
    query string today, so a page-level query param here would reach no
    code at all. Validated via `asset_stats.validate_window`/
    `parse_window_list`; a `ValueError` from either becomes this route's
    only 400 (every other error path here is a 404 on an unknown
    symbol)."""
    source = forms.TARGET_SOURCE_BY_SYMBOL.get(symbol)
    if source is None and symbol in D.MACRO_DISPLAY_IDS:
        source = "fred"     # shown on /macro, but not a target
    if source is None:
        raise HTTPException(status_code=404, detail="Symbole inconnu")
    try:
        zscore_window = asset_stats.validate_window(zscore_window, name="zscore_window")
        ma_windows_list = asset_stats.parse_window_list(
            ma_windows, asset_stats.MA_WINDOWS, name="ma_windows"
        )
        long_windows_list = asset_stats.parse_window_list(
            long_windows_bars, asset_stats.LONG_WINDOWS_BARS, name="long_windows_bars"
        )
    except asset_stats.InvalidWindowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if source == "fred" and period == "5y":
        # 5 years of a quarterly series is 19 points, under the stats
        # minimum: slow series get their whole (still small) history.
        from patrick.data.freshness import fred_periodicity
        if fred_periodicity(symbol) in ("monthly", "quarterly"):
            period = "max"
    series = market_data.price_history(symbol, source, period)
    stats = asset_stats.compute_stats(
        series,
        zscore_window=zscore_window,
        ma_windows=ma_windows_list,
        long_windows_bars=long_windows_list,
    )
    if events:
        from patrick.tracking import asset_events
        conn = trackdb.connect()
        try:
            stats["events"] = asset_events.events(conn, symbol)
            from patrick.tracking import (
                chart_notes,  # VI24 : notes libres datées, repères de la courbe
            )
            stats["events"] = stats["events"] + chart_notes.as_events(chart_notes.list_notes(conn, symbol))
        finally:
            conn.close()
        stats["cone"] = _forecast_cone(series)                # VI1 : fourchette probable des prochaines séances
    return stats


def _forecast_cone(series: dict) -> dict | None:
    """Volatilité journalière qui dessine le cône de prévision (VI1 du 26/11) : HAR du lendemain (`fund/vol_forecast.har_sigma`), sinon
    l'écart-type des 60 dernières séances. Le cône dit la fourchette probable du cours, jamais une direction."""
    import pandas as pd

    from patrick.fund import vol_forecast
    closes, dates = series.get("closes") or [], series.get("dates") or []
    if len(closes) < 80 or len(closes) != len(dates):
        return None
    df = pd.DataFrame({"close": closes}, index=pd.to_datetime(dates))
    for key, col in (("opens", "open"), ("highs", "high"), ("lows", "low")):
        if series.get(key) and len(series[key]) == len(df):
            df[col] = pd.to_numeric(pd.Series(series[key], index=df.index), errors="coerce")
    try:
        forecast = vol_forecast.har_sigma(df)
    except (ValueError, ArithmeticError, KeyError):
        forecast = None
    if forecast and forecast.get("sigma"):
        return {"sigma": float(forecast["sigma"]), "basis": "har"}
    rets = df["close"].pct_change().dropna().tail(60)
    return {"sigma": float(rets.std()), "basis": "trailing"} if len(rets) >= 30 else None


@app.get("/targets/{ticker}")
def target_page(request: Request, ticker: str, fdr_alpha: float = 0.10):
    """Phase 7.3 — aggregated view of all runs for a target.

    flexibility-gaps Gap 4: `fdr_alpha` (`?fdr_alpha=`, default 0.10, same
    literal as `trackhistory.target_detail`'s own default) -- plumbing
    only, same rationale as `run_detail_page`/`run_page` above.
    `target.html` already reads `detail.fdr_result.alpha` dynamically.

    Une cible qui n'en est plus une (série macro, actif rétrogradé, sortie du catalogue avec des runs en base : `config/targets.py`)
    garde sa fiche, sans lien de lancement ni signal suivi, avec un bandeau qui dit pourquoi."""
    fdr_alpha = _validate_alpha(fdr_alpha, "fdr_alpha")

    conn = trackdb.connect()
    try:
        if ticker not in forms.TARGET_SOURCE_BY_SYMBOL and conn.execute(
                "SELECT 1 FROM run WHERE target = ? LIMIT 1", (ticker,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Cible inconnue")
        detail = trackhistory.target_detail(conn, ticker, fdr_alpha=fdr_alpha)
        # P9 -- phase-timing drift, independent of `detail`'s None-ness on
        # purpose: cheap either way (empty list when there is no
        # `run_phase_timing` row for this target), and computing it inside
        # the same connection avoids a second `trackdb.connect()`.
        phase_drift = trackhistory.phase_timing_drift_for_target(conn, ticker)
        alpha_runs = trackhistory.alpha_runs_for_asset(conn, ticker)
        # Runs devenus champions de cette cible : repères verticaux du graphique de dérive (promotion de champion)
        champion_runs = [r[0] for r in conn.execute("SELECT run_id FROM champion WHERE target = ?", (ticker,))]
    finally:
        conn.close()

    # feature/shap-waterfall (Phase 7): horizons offered in the on-demand
    # SHAP selector -- any horizon with at least one DONE run MAY have an
    # exported model (`explain.explain_last_prediction` checks for real,
    # returns `ok: False` otherwise; this list is only there to avoid
    # offering an horizon that obviously never finished a run).
    done_horizons = sorted({r["horizon"] for r in (detail["runs"] if detail else []) if r["status"] == "done"})

    non_target = non_target_reason(ticker)
    group, class_key = asset_view.locate(ticker, forms.CATALOGUE_GROUPS if non_target else forms.TARGET_GROUPS)
    conn = trackdb.connect()
    try:
        funds = asset_view.fund_usage(conn, ticker)
    finally:
        conn.close()
    asset = {"symbol": ticker, "group": group, "class_key": class_key,
             "class_url": asset_classes.BY_KEY[class_key].url if class_key else None,
             "profile_symbol": instrument_profile.profile_symbol(ticker),
             "source": forms.TARGET_SOURCE_BY_SYMBOL.get(ticker, "yfinance"), "history": asset_view.history(ticker),
             "freshness": asset_view.freshness(ticker, forms.TARGET_SOURCE_BY_SYMBOL.get(ticker, "yfinance")),     # D40
             "peers": [] if non_target else asset_view.peers(ticker, group, forms.TARGET_GROUPS), "funds": funds,
             "context": asset_view.market_context(ticker),
             "slug": forms.slug_target(ticker),
             "non_target": non_target, "non_target_note": withdrawn_note(ticker)}

    return templates.TemplateResponse(
        request, "target.html",
        {"target": ticker, "fiche": asset, "detail": detail, "phase_drift": phase_drift, "alpha_runs": alpha_runs,
         "champion_runs": champion_runs, "phase_labels": PHASE_LABELS, "shap_horizons": done_horizons, **_i18n_context(request)},
    )


@app.get("/api/targets/{ticker}/shap-waterfall")
def target_shap_waterfall(ticker: str, horizon: int):
    """feature/shap-waterfall (Phase 7): on-demand SHAP explanation of the
    most recent RECORDED prediction for (ticker, horizon) -- see
    `patrick.live.explain.explain_last_prediction` for the feasibility rationale
    (cost measured on a real exported model, why the selection-time SHAP
    cache is not reused) and `docs/historique/rapports-de-chantier.md` for the
    numbers. Computed synchronously on request (button-triggered from
    `shap_waterfall.js`), never on page load."""
    if ticker not in forms.TARGET_SOURCE_BY_SYMBOL:
        raise HTTPException(status_code=404, detail="Cible inconnue")
    try:
        from patrick.live import (
            explain,  # chargé à la demande : shap + pipeline coûtent ~3,5 s à l'import (démarrage de l'app)
        )

        result = explain.explain_last_prediction(ticker, horizon)
    except Exception as exc:  # noqa: BLE001 -- never let an explanation failure break the page
        return JSONResponse({"ok": False, "message": f"Erreur de calcul SHAP : {exc}"})
    if result is None:
        return JSONResponse({"ok": False, "message": "Aucune prédiction exploitable pour cet horizon."})
    svg = shap_chart.render_waterfall_svg(result["base_value"], result["contributions"], result["final_value"])
    from patrick.live.explain import (
        plain_summary,  # FO17 : aussi pour une explication déjà en cache, d'avant le champ
    )
    plain = result.get("plain") or plain_summary(result["contributions"])
    return JSONResponse({
        "ok": True, "svg": svg, "ts": result["ts"], "split": result["split"], "plain": plain,
        "y_pred": result["y_pred"], "y_pred_label": result["y_pred_label"],
        "y_proba": result["y_proba"], "n_features_total": result["n_features_total"],
        "units": result.get("units", "raw"),
    })


@app.get("/runs/{run_id}/detail")
def run_detail_page(request: Request, run_id: str, dm_alpha: float = trackhistory.DM_SIGNIFICANCE_ALPHA,
                     fdr_alpha: float = 0.10):
    """Phase 7.2 — read-only detail page for a run (CLI or web).

    flexibility-gaps Gap 2: `dm_significance_alpha` (`?dm_alpha=`), same
    constant/param/validation as `predictions_page` above -- single source
    for the Diebold-Mariano ok/warning threshold this template shows.

    flexibility-gaps Gap 4: `fdr_alpha` (`?fdr_alpha=`, default 0.10, same
    literal as `trackhistory.run_detail`'s own default) -- plumbing only,
    `trackhistory.run_detail` already accepted this parameter (used by
    `patrick report --fdr-alpha`), no web route forwarded it. `template
    (`run_detail.html`) already reads the resulting `detail.fdr_result.alpha`
    dynamically, so no template change is needed here."""
    dm_alpha = _validate_alpha(dm_alpha, "dm_alpha")
    fdr_alpha = _validate_alpha(fdr_alpha, "fdr_alpha")
    conn = trackdb.connect()
    try:
        # Sans le méta-étiquetage (2 à 4 s) ni le conseil de ré-entraînement : ils arrivent après l'affichage, par
        # `/fragments/run-meta/{run_id}` et `/fragments/run-advice/{run_id}`.
        detail = trackhistory.run_detail(conn, run_id, fdr_alpha=fdr_alpha, with_meta_labeling=False)
        # KPI of the WHOLE launch (all the horizons that share this run's job)
        kpi = trackkpi.summarize(conn, trackkpi.sibling_run_ids(conn, run_id))
        run_method = _run_method_context(conn, run_id, detail)
        files = _run_files(conn, run_id, detail["run"]["horizon"]) if detail else []
    finally:
        conn.close()
    if detail is None:
        raise HTTPException(status_code=404, detail="Run introuvable")
    return templates.TemplateResponse(
        request, "run_detail.html",
        {"detail": detail, "files": files, "kpi": kpi, "dm_significance_alpha": dm_alpha, "stats_run_id": run_id, "run_method": run_method,
         **_i18n_context(request)},
    )


def _run_files(conn, run_id: str, horizon: int) -> list[dict]:
    """Fichiers du lancement de ce run encore sur le disque : tous les essais, et le modèle de CET horizon. `{key, job_id, label}`."""
    row = conn.execute("SELECT job_id FROM run WHERE run_id = ?", (run_id,)).fetchone()
    result = (run_manager.get_run_result(row[0]) if row and row[0] else None) or {}
    artifacts = result.get("artifacts") or {}
    own = {f"best_model_h{horizon}": "artifact_best_model", f"best_model_meta_h{horizon}": "artifact_best_model_meta"}
    if (result.get("final_best") or {}).get("horizon") == horizon:                  # l'horizon retenu garde les noms sans suffixe
        own.update(best_model="artifact_best_model", best_model_meta="artifact_best_model_meta")
    labels = {"leaderboard_xlsx": "artifact_leaderboard_xlsx", "leaderboard_csv": "artifact_leaderboard_csv", "tuned_csv": "artifact_tuned_csv", **own}
    return [{"key": key, "job_id": row[0], "label": label} for key, label in labels.items() if os.path.exists(artifacts.get(key) or "")]


def _run_method_context(conn, run_id: str, detail: dict | None) -> dict:
    """Version de méthode et d'alignement d'un run (ADR 0007 et 0008), placebo de décalage, DM sur le Brier : ce qui dit si ses chiffres
    sont comparables à ceux d'un autre run. Un run d'avant les champs est de méthode 1 et de règle d'alignement 1."""
    out: dict = {"method": 1, "session_rule": 1, "placebo": None, "placebo_verdict": None, "dm_brier": None, "alignment_reason": None,
                 "profile": None, "robustness": None}
    if detail is None:
        return out
    try:
        cfg = json.loads(detail["run"].get("config_json") or "{}")
    except (TypeError, ValueError):
        cfg = {}
    try:
        out["profile"] = training_profiles.identify(forms.to_view(cfg), forms.to_view(forms.default_config_dict("ml")))
    except (KeyError, TypeError, ValueError, AttributeError):
        out["profile"] = None
    out["method"] = int((cfg.get("validation") or {}).get("method_version", 1) or 1)
    out["session_rule"] = int((cfg.get("objective") or {}).get("session_rule", 1) or 1)
    out["alignment_reason"] = suspicion.alignment_reason(detail["run"].get("target"), cfg, trackdb.fx_model_features(conn, [run_id]).get(run_id))
    placebo = trackdb.get_placebo(conn, run_id)
    if placebo.get("real") and placebo.get("lag1"):
        out["placebo"] = placebo
        out["placebo_verdict"] = placebo_verdict(placebo["real"], placebo["lag1"])
    out["dm_brier"] = trackdb.get_dm_brier(conn, run_id)
    from patrick.validation import robustness
    out["robustness"] = robustness.score(detail, out)                  # FO8 : les preuves de la page rassemblées en une note
    return out


@app.get("/fragments/run-advice/{run_id}")
def run_advice_fragment(request: Request, run_id: str):
    """Fragment du conseil de ré-entraînement d'un run (chargé par `static/lazy.js` depuis `/runs/{id}/detail`). Vide si le run
    n'a rien à proposer ; une erreur de calcul n'affiche rien plutôt qu'un échec : le conseil est un plus."""
    conn = trackdb.connect()
    try:
        advice = retrain_advisor.advise_run(conn, run_id, history=data_health.history_depths())
    except Exception as exc:  # noqa: BLE001 -- le conseil ne doit jamais faire échouer la page du run
        logger.warning("le conseil ne doit jamais faire échouer la page du run : %s: %s", type(exc).__name__, exc)
        advice = None
    finally:
        conn.close()
    return templates.TemplateResponse(request, "_retrain_advice.html", {"advice": advice, **_i18n_context(request)})


@app.get("/fragments/run-meta/{run_id}")
def run_meta_fragment(request: Request, run_id: str):
    """Fragment du méta-étiquetage d'un run (~170 régressions logistiques sur ses prédictions hors échantillon), mémorisé tant
    que la base ne change pas."""
    conn = trackdb.connect()
    try:
        run = trackdb.get_run(conn, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        trial_id = trackhistory._best_trial_id(conn, run_id)
        meta = (memo.memoize(conn, ("run-meta", run_id), lambda: trackhistory.meta_labeling_for_trial(
            conn, trial_id, int(run["horizon"]))) if trial_id is not None else None)
    finally:
        conn.close()
    return templates.TemplateResponse(request, "_run_meta_labeling.html", {"m": meta, **_i18n_context(request)})


@app.get("/api/stats-help/runs")
def stats_help_runs():
    """Runs proposés comme référence du bandeau d'aide statistique : les terminés, les plus récents d'abord."""
    conn = trackdb.connect()
    try:
        runs = trackdb.list_done_runs(conn, limit=60)
    finally:
        conn.close()
    return {"runs": [{"run_id": r["run_id"], "label": f"{r['name'] or r['run_id']} · {r['target']} · {r['horizon']}{i18n.ui_t('day_suffix')}"}
                     for r in runs]}


@app.get("/api/stats-help")
def stats_help_fragment(request: Request, run_id: str | None = None, dm_alpha: float = trackhistory.DM_SIGNIFICANCE_ALPHA,
                        fdr_alpha: float = 0.10):
    """Fragment HTML du bandeau d'aide statistique : les p-values et la procédure du run de référence (`run_id`), ou
    l'explication générale sans run."""
    dm_alpha = _validate_alpha(dm_alpha, "dm_alpha")
    fdr_alpha = _validate_alpha(fdr_alpha, "fdr_alpha")
    detail = None
    if run_id:
        conn = trackdb.connect()
        try:
            detail = trackhistory.run_detail(conn, run_id, fdr_alpha=fdr_alpha)
        finally:
            conn.close()
        if detail is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
    if detail is not None:
        run = {"name": detail["config"].get("name") or run_id, "target": detail["run"]["target"],
               "horizon": detail["run"]["horizon"]}
        items = stats_help.pvalue_items(detail, dm_alpha, fdr_alpha)
        steps = stats_help.procedure_steps(detail, dm_alpha, fdr_alpha)
    else:
        run, steps = None, []
        items = [{"key": k, "state": "neutral", "value": None, "reading": "", "args": {}}
                 for k in ("dm", "bh", "spearman", "pbo", "trials")]
    return templates.TemplateResponse(
        request, "_stats_help.html",
        {"run": run, "items": items, "steps": steps, "dm_alpha": f"{dm_alpha:g}", "fdr_alpha": f"{fdr_alpha:g}",
         **_i18n_context(request)},
    )


# A20 : API du journal de la phase 9 (webapp/routes/phase9.py), à la place d'origine.
phase9_routes.register(app, templates, lambda request: _i18n_context(request))


@app.get("/api/runs/{run_id}/trials")
def api_list_trials(run_id: str):
    conn = trackdb.connect()
    try:
        return {"trials": trackdb.list_trials_for_run(conn, run_id)}
    finally:
        conn.close()


def main() -> None:
    import uvicorn

    uvicorn.run("patrick.webapp.app:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
