"""Le protocole protège-t-il vraiment ? Le pipeline COMPLET sur des marches aléatoires (audit externe du 2026-10-19).

Sur une marche aléatoire il n'y a rien à prédire : tout ce que le pipeline y « trouve » est du hasard. Les garde-fous
statistiques doivent donc faire leur travail :
- la correction multi-tests (BH) ne rejette pas, et aucune cible ou presque n'a de p-value Diebold-Mariano « le modèle
  fait mieux » < 5 % ;
- le PBO (probabilité de surapprentissage) est élevé : le meilleur essai du passé ne gagne pas hors échantillon ;
- le Sharpe déflaté (DSR) de la stratégie simulée sur le holdout reste bas.
Un monde à SIGNAL sert de contrôle positif : si la chaîne ne voit pas un vrai signal, le monde nul ne prouve rien --
le protocole serait aveugle, pas prudent. Le signal passe par le NIVEAU d'un facteur lent (voir
`null_world_support.make_raw`), pas par un rendement de la veille : le garde anti-fuite d'alignement écarterait celui-là,
à raison.

Ce que la mesure a montré (12 mondes nuls, 3 mondes à signal, 2026-10-19), et que ces tests ne masquent pas :
- aucune p-value « modèle meilleur » < 5 %, aucun rejet BH, PBO moyen 0,59, aucun DSR >= 0,95 sur le bruit ;
- MAIS la p-value Diebold-Mariano BILATÉRALE est < 5 % dans 3 mondes nuls sur 12 (~0,6 attendu), toujours avec le modèle
  PIRE que sa baseline (statistique moyenne +0,75, p ≈ 0,08) : soit le modèle sélectionné sur du bruit fait vraiment moins bien
  qu'une baseline naïve, soit la variance du test ne couvre pas la dérive du chemin du holdout -- 12 mondes ne départagent pas.
  Le garde de la famille BH ne regarde que le sens « le modèle fait mieux » : protégé dans les deux cas ;
- le test DM a peu de puissance : sur 3 mondes à signal fort (Sharpe holdout 2 à 9) aucune p-value « meilleur » < 5 %.
Voir `KNOWN_ISSUES.md`.

Ajouts du 2026-12-08 (paquet 9 des 200 idées) :
- I37 : mondes nuls RÉALISTES, GARCH-t (queues épaisses, grappes de volatilité) et bootstrap par blocs : mêmes gardes que sur
  les marches gaussiennes ;
- A46 : mondes à signal FAIBLE (Sharpe théorique ~0,4) : la puissance du pipeline y est MESURÉE (part des mondes vus), pas
  exigée -- c'est la taille d'effet réaliste, et la réponse attendue est « rarement » ;
- A47 : le test hebdomadaire passe à 50 mondes nuls, répartis en tranches parallèles (`PATRICK_WORLD_SHARD=k/n` : la tranche
  calcule ses mondes et s'arrête) puis jugés ensemble par un dernier job qui relit les JSON (`PATRICK_WORLD_NO_COMPUTE=1`).

Lent (~1 min par monde) : marqueur `validity`, exclu de `pytest` et de la CI poussée ; lancer `pytest -m validity`
(hebdomadaire : `.github/workflows/validity.yml`). Effectifs : `PATRICK_NULL_WORLD_RUNS` (12), `PATRICK_SIGNAL_WORLD_RUNS`
(3), `PATRICK_GARCH_WORLD_RUNS` (4), `PATRICK_BOOTSTRAP_WORLD_RUNS` (4), `PATRICK_WEAK_WORLD_RUNS` (4).
`PATRICK_WORLD_CACHE_DIR` : dossier où les mondes calculés sont conservés (base, magasin, un JSON par monde) -- une exécution
interrompue reprend où elle s'est arrêtée.
"""
from __future__ import annotations

import contextlib
import dataclasses
import json
import os
from pathlib import Path

import numpy as np
import pytest
from null_world_support import NULL_KINDS, WorldResult, one_sided_p, run_world

from patrick.data.store import DataStore
from patrick.pipeline import engine
from patrick.validation.fdr import benjamini_hochberg

pytestmark = pytest.mark.validity

N_NULL = int(os.environ.get("PATRICK_NULL_WORLD_RUNS", "12"))
N_SIGNAL = int(os.environ.get("PATRICK_SIGNAL_WORLD_RUNS", "3"))
COUNTS = {"null": N_NULL, "signal": N_SIGNAL, "garch": int(os.environ.get("PATRICK_GARCH_WORLD_RUNS", "4")),
          "bootstrap": int(os.environ.get("PATRICK_BOOTSTRAP_WORLD_RUNS", "4")),
          "weak": int(os.environ.get("PATRICK_WEAK_WORLD_RUNS", "4"))}


def _shard() -> tuple[int, int] | None:
    """`PATRICK_WORLD_SHARD=k/n` : cette exécution ne calcule que les mondes de rang k modulo n (tous genres confondus)."""
    value = os.environ.get("PATRICK_WORLD_SHARD")
    if not value:
        return None
    k, n = (int(x) for x in value.split("/"))
    return k, n


@pytest.fixture(scope="module")
def worlds(tmp_path_factory):
    """Tous les mondes, calculés une fois pour le module (le coût est là), ou relus du cache s'ils y sont déjà. En tranche
    (`PATRICK_WORLD_SHARD`), seuls les mondes de la tranche sont calculés et les verdicts sont sautés."""
    cache = os.environ.get("PATRICK_WORLD_CACHE_DIR")
    root = Path(cache) if cache else tmp_path_factory.mktemp("worlds")
    (root / "results").mkdir(parents=True, exist_ok=True)
    patch = pytest.MonkeyPatch()
    for var, sub in (("PATRICK_STORE_ROOT", "store"), ("PATRICK_CACHE_ROOT", "cache"),
                     ("PATRICK_FEATURE_CACHE_ROOT", "fcache")):
        patch.setenv(var, str(root / sub))
    patch.setattr(engine, "download_ohlc", lambda *a, **k: None)
    with contextlib.suppress(Exception):   # ne pas écraser une machine qui fait déjà autre chose (confort seulement)
        import psutil
        psutil.Process().nice(getattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS", 10))
    shard = _shard()
    no_compute = bool(os.environ.get("PATRICK_WORLD_NO_COMPUTE"))
    out: dict[str, list[WorldResult]] = {kind: [] for kind in COUNTS}
    missing: list[str] = []
    store = DataStore(root=str(root / "store"))
    rank = 0
    try:
        for kind, count in COUNTS.items():
            for k in range(count):
                mine = shard is None or rank % shard[1] == shard[0]
                rank += 1
                saved = root / "results" / f"{kind.upper()}_{k:02d}.json"
                if saved.exists():
                    out[kind].append(WorldResult(**json.loads(saved.read_text(encoding="utf-8"))))
                    continue
                if not mine:
                    continue
                if no_compute:
                    missing.append(saved.name)
                    continue
                world = run_world(kind, k, root / "runs", str(root / f"{kind}.db"), store)
                saved.write_text(json.dumps(dataclasses.asdict(world)), encoding="utf-8")
                out[kind].append(world)
        if shard is not None:
            pytest.skip(f"tranche {shard[0]}/{shard[1]} calculée ({rank} mondes au total) : verdicts au job final")
        if missing:
            pytest.fail(f"mondes absents (une tranche a échoué ?) : {missing}")
        yield {"results": out}
    finally:
        patch.undo()


def _summary(worlds_, kinds=("null", "signal")) -> str:
    return "\n".join(f"  {w.target}: p1={one_sided_p(w):.3f} F1={w.holdout_f1} PBO={w.pbo} Sharpe={w.sharpe} DSR={w.dsr}"
                     for kind in kinds for w in worlds_["results"][kind])


def _bh_family(results: list[WorldResult]) -> dict:
    """La famille BH des cibles, comme `tracking/stats.py::fdr_across_targets` (une cible par monde, p unilatérale « le modèle fait
    mieux », un monde non testable hors de la famille) -- relue des JSON, car en tranches chaque job a sa propre base."""
    def p(w: WorldResult) -> float:
        untestable = w.dm_p_two_sided is None or w.dm_stat is None or np.isnan(w.dm_p_two_sided)
        return float("nan") if untestable else one_sided_p(w)
    return benjamini_hochberg({w.target: p(w) for w in results}, alpha=0.10)


def test_pure_noise_is_rarely_found_better_than_the_baseline(worlds):
    """Au plus 5 % de cibles « le modèle fait mieux » à 5 % (Diebold-Mariano du holdout, unilatéral) ; la borne
    laisse la place au hasard : P(X >= borne) < 1 % pour X ~ Binomiale(N, 5 %)."""
    from scipy import stats

    p_values = [one_sided_p(w) for w in worlds["results"]["null"]]
    n_significant = sum(p < 0.05 for p in p_values)
    bound = int(stats.binom.ppf(0.99, len(p_values), 0.05)) + 1
    assert n_significant < bound, (f"{n_significant}/{len(p_values)} marches aléatoires 'meilleures que la baseline' "
                                   f"à 5 % (borne {bound}) :\n{_summary(worlds)}")


def test_the_multiple_testing_family_rejects_nothing_on_noise(worlds):
    fdr = _bh_family(worlds["results"]["null"])
    assert fdr["n_tested"] >= N_NULL * 0.8, "Diebold-Mariano non testable sur la plupart des mondes"
    assert fdr["n_bh_significant"] == 0, f"BH a rejeté du bruit :\n{fdr['results']}\n{_summary(worlds)}"


def test_pbo_flags_overfitting_on_noise(worlds):
    """Sur du bruit, l'essai gagnant en échantillon n'a aucune raison de gagner hors échantillon : PBO ~ 0,5 en
    moyenne (écart-type ~0,16 sur un tirage, plus avec 6 blocs). Un PBO moyen bas voudrait dire que le PBO ne voit
    pas le surapprentissage."""
    pbos = [w.pbo for w in worlds["results"]["null"] if w.pbo is not None and not np.isnan(w.pbo)]
    assert len(pbos) >= N_NULL * 0.8, "PBO non calculable sur la plupart des mondes"
    assert float(np.mean(pbos)) >= 0.40, f"PBO moyen {np.mean(pbos):.2f} sur du bruit :\n{_summary(worlds)}"


def test_the_deflated_sharpe_stays_low_on_noise(worlds):
    dsr = [w.dsr for w in worlds["results"]["null"] if w.dsr is not None and not np.isnan(w.dsr)]
    assert len(dsr) >= N_NULL * 0.8, "stratégie non simulable sur la plupart des mondes"
    n_confident = sum(d >= 0.95 for d in dsr)
    assert n_confident <= max(1, int(0.1 * len(dsr))), f"{n_confident}/{len(dsr)} DSR >= 0,95 :\n{_summary(worlds)}"


def test_positive_control_the_chain_does_see_a_real_signal(worlds):
    """Sans ce contrôle, une chaîne qui répondrait toujours « rien de convaincant » passerait tout ce qui précède.
    Le critère est le Sharpe holdout et son DSR, pas la p-value DM (peu puissante, voir l'en-tête)."""
    signal, null = worlds["results"]["signal"], worlds["results"]["null"]
    confident = sum(w.dsr is not None and w.dsr >= 0.95 for w in signal)
    assert confident >= int(np.ceil(len(signal) * 2 / 3)), f"DSR >= 0,95 dans {confident}/{len(signal)} mondes à signal :\n{_summary(worlds)}"
    sharpe_signal = float(np.mean([w.sharpe for w in signal if w.sharpe is not None]))
    sharpe_null = float(np.mean([w.sharpe for w in null if w.sharpe is not None]))
    assert sharpe_signal - sharpe_null >= 1.0, f"Sharpe signal {sharpe_signal:.2f} vs bruit {sharpe_null:.2f}"


def test_realistic_null_worlds_keep_the_same_guards(worlds):
    """I37 : queues épaisses et grappes de volatilité (GARCH-t, bootstrap par blocs) ne doivent pas faire passer du bruit pour un
    signal : même borne binomiale sur les p « meilleur », aucun rejet BH, Sharpe déflaté rarement >= 0,95."""
    from scipy import stats

    realistic = [w for kind in NULL_KINDS if kind != "null" for w in worlds["results"][kind]]
    if not realistic:
        pytest.skip("aucun monde nul réaliste demandé")
    summary = _summary(worlds, kinds=("garch", "bootstrap"))
    n_significant = sum(one_sided_p(w) < 0.05 for w in realistic)
    bound = int(stats.binom.ppf(0.99, len(realistic), 0.05)) + 1
    assert n_significant < bound, f"{n_significant}/{len(realistic)} mondes réalistes 'meilleurs' à 5 % (borne {bound}) :\n{summary}"
    assert _bh_family(realistic)["n_bh_significant"] == 0, f"BH a rejeté du bruit réaliste :\n{summary}"
    dsr = [w.dsr for w in realistic if w.dsr is not None and not np.isnan(w.dsr)]
    assert sum(d >= 0.95 for d in dsr) <= max(1, int(0.1 * len(dsr))), f"DSR >= 0,95 sur du bruit réaliste :\n{summary}"
    pbos = [w.pbo for w in realistic if w.pbo is not None and not np.isnan(w.pbo)]
    assert not pbos or float(np.mean(pbos)) >= 0.40, f"PBO moyen {np.mean(pbos):.2f} sur du bruit réaliste :\n{summary}"


def test_power_on_weak_signal_worlds_is_measured(worlds):
    """A46 : sur un signal réaliste (Sharpe théorique ~0,4 sur 4 ans), quelle part des mondes le pipeline voit-il ? Mesure écrite
    dans le résumé de l'exécution (et `power.json`), sans seuil : la réponse honnête peut être « presque jamais ». Seule exigence :
    la chaîne tourne jusqu'au bout sur chaque monde."""
    weak = worlds["results"]["weak"]
    if not weak:
        pytest.skip("aucun monde à signal faible demandé")
    assert all(w.holdout_f1 is not None for w in weak), _summary(worlds, kinds=("weak",))
    null = worlds["results"]["null"]

    def rate(ws, pred):
        return round(sum(pred(w) for w in ws) / len(ws), 3) if ws else None

    table = {kind: {"n": len(ws), "dsr_95": rate(ws, lambda w: w.dsr is not None and w.dsr >= 0.95),
                    "dm_better_5pct": rate(ws, lambda w: one_sided_p(w) < 0.05),
                    "mean_sharpe": round(float(np.mean([w.sharpe for w in ws if w.sharpe is not None] or [np.nan])), 3)}
             for kind, ws in (("weak", weak), ("null", null), ("signal", worlds["results"]["signal"]))}
    text = "\n".join(["| monde | n | DSR >= 0,95 | DM « meilleur » < 5 % | Sharpe moyen |", "|---|---|---|---|---|"]
                     + [f"| {kind} | {v['n']} | {v['dsr_95']} | {v['dm_better_5pct']} | {v['mean_sharpe']} |" for kind, v in table.items()])
    cache = os.environ.get("PATRICK_WORLD_CACHE_DIR")
    if cache:
        (Path(cache) / "power.json").write_text(json.dumps(table), encoding="utf-8")
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as fh:
            fh.write("### Puissance sur signal faible (A46)\n\n" + text + "\n")
    print(text)
