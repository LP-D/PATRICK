"""Analyses de placements lancées en tâche de fond (un fil de calcul par analyse), avec avancement lisible par la page.

Une analyse dure de quelques secondes à une minute : assez pour ne pas bloquer la requête qui la lance, trop peu pour justifier la file de jobs
des entraînements (qui survit au serveur). L'état vit donc en mémoire ; le RÉSULTAT, lui, est écrit sur disque (`store.save_result`) et se relit
après un redémarrage. Une seule analyse à la fois par jeu de données : relancer pendant qu'elle tourne renvoie la même tâche.
"""
from __future__ import annotations

from dataclasses import dataclass

from patrick.core import background
from patrick.core.background import snapshot
from patrick.placements import envelopes, service, store

__all__ = ["Job", "apply_profile", "get", "snapshot", "start"]


@dataclass
class Job(background.Job):
    dataset_id: str = ""


_board = background.JobBoard("placements", Job, user_errors=(service.AnalysisError, store.StoreError, envelopes.EnvelopeError))
get = _board.get


def apply_profile(params: service.Params, meta: dict) -> service.Params:
    """Complète les paramètres d'analyse avec le profil du jeu de données : enveloppe, versements, bornes, groupes, avoirs, fonds en euros."""
    params.amount = meta["amount"]
    params.rf_annual = meta.get("rf_annual", store.DEFAULT_RF)
    env = meta.get("envelope") or {"kind": "none"}
    params.envelope = envelopes.normalise(env.get("kind", "none"), env.get("overrides"))
    params.contrib = envelopes.contributions(meta.get("contributions"))
    funds = {k: f for k, f in meta["funds"].items() if not f.get("excluded") or k == meta.get("cash")}
    params.bounds = {k: (float(f.get("min") or 0.0), float(f["max"]) if f.get("max") is not None else 1.0)
                     for k, f in funds.items() if f.get("min") is not None or f.get("max") is not None}
    params.euro_keys = tuple(k for k, f in funds.items() if f.get("role") == "euro")
    groups = []
    for g in meta.get("groups") or []:
        keys = list(g.get("keys") or []) or [k for k, f in funds.items() if f.get("category") == g.get("category")]
        if keys:
            groups.append((keys, float(g.get("min") or 0.0), float(g.get("max") if g.get("max") is not None else 1.0), g.get("category") or "sélection"))
    params.groups = groups
    params.holdings = dict(meta.get("holdings") or {})
    params.couple = bool(meta.get("couple"))
    return params


def start(dataset_id: str, params: service.Params) -> Job:
    """Lance l'analyse (ou renvoie celle qui tourne déjà pour ce jeu de données)."""
    def work(job: Job) -> None:
        navs, meta = store.load_navs(dataset_id)
        apply_profile(params, meta)
        labels = {k: f["label"] for k, f in meta["funds"].items()}
        result = service.analyse(navs, labels, meta.get("cash"), params, job.progress)
        result["dataset"] = {"id": meta["id"], "name": meta["name"]}
        store.save_result(dataset_id, result)

    return _board.start(work, dataset_id=dataset_id)
