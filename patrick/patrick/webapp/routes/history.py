"""Historique des runs : liste `/runs`, comparaison, renommage, étiquettes, suppression, panneau latéral.

IV20 (2027-01-01) : sorti de `webapp/app.py` tel quel ; enregistré à la même place que les routes d'origine (même ordre)."""
from __future__ import annotations

import html
import json
import math
from collections import Counter
from datetime import UTC, date, datetime
from typing import Annotated
from urllib.parse import urlencode, urlparse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from patrick.config import training_profiles
from patrick.rl import history as rl_history
from patrick.tracking import champions as trackchampions
from patrick.tracking import class_balance, method_tags
from patrick.tracking import db as trackdb
from patrick.tracking import history as trackhistory
from patrick.webapp import forms, instruments, rl_compare, run_manager
from patrick.webapp.i18n import core as i18n
from patrick.webapp.routes import rl as rl_routes

HISTORY_PAGE_SIZE = 50        # lignes par page quand une seule famille est affichée
HISTORY_PREVIEW = 12          # lignes par famille dans la vue « Tous » (le reste : lien « Voir les N runs »)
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


def _back_to_history(request: Request) -> RedirectResponse:
    """Retour à la page Historique d'où part l'action, onglet et filtres compris (`?family=rl&status=done`) ; `/runs` si la page d'origine est
    inconnue ou autre. Seuls le chemin et la requête du Referer sont repris : jamais d'adresse extérieure."""
    referer = urlparse(request.headers.get("referer") or "")
    target = f"/runs?{referer.query}" if referer.path == "/runs" and referer.query else "/runs"
    return RedirectResponse(target, status_code=303)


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


def register(app: FastAPI, templates, context) -> None:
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
                ctx = context(request)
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
                  ("horizon", "dq_col_horizon", templates.env.filters["hlabel"](chosen_horizon) if chosen_horizon else None),
                  ("status", "col_status", templates.env.filters["run_status"](status) if status else None),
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
             **context(request)},
        )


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
            return templates.TemplateResponse(request, "compare_rl.html", {"comparison": comparison, **context(request)})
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
             "config_diff": config_diff.differences(configs), "config_unified": config_unified, **context(request)},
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
            return templates.TemplateResponse(request, "_rl_run_panel.html", {**rl_run, **context(request)})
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
             "duration_s": _run_duration_seconds(run), **context(request)},
        )
