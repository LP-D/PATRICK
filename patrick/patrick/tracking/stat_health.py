"""Santé statistique de l'ensemble du projet (D18 des 200 idées, 2026-12-08).

Le tableau de bord des tests multiples à l'échelle de la station : combien de cibles forment la famille de Benjamini-Hochberg (m),
combien ont une p-value, combien de découvertes BH, et ce qu'on attendrait du hasard seul. Aucun calcul nouveau sur les modèles : la
famille et ses p-values sont celles de `stats.fdr_across_targets` (la même que l'accueil et la fiche d'un actif) ; s'y ajoutent
l'histogramme des p-values (plat sous H0), l'estimation de Storey de la part de cibles sans signal (pi0) et les attendus sous H0.
Lecture seule, ~1 s sur la vraie base (606 cibles) : la page la charge après son affichage.
"""
from __future__ import annotations

import sqlite3

from patrick.tracking import stats as trackstats

N_BINS = 20
STOREY_LAMBDA = 0.5
MIN_FOR_PI0 = 20


def storey_pi0(p_values: list[float], lam: float = STOREY_LAMBDA) -> float | None:
    """Part estimée de cibles SANS signal (Storey 2002) : sous H0 les p-values sont uniformes, donc celles au-dessus de `lam` viennent
    presque toutes des nulles, à raison de (1 - lam) chacune. Plafonnée à 1 ; None sous `MIN_FOR_PI0` p-values (trop bruitée)."""
    n = len(p_values)
    if n < MIN_FOR_PI0:
        return None
    return min(1.0, sum(1 for p in p_values if p > lam) / ((1.0 - lam) * n))


def p_histogram(p_values: list[float], n_bins: int = N_BINS) -> dict:
    """Effectifs des p-values par tranche de largeur 1/`n_bins`, et l'effectif attendu par tranche sous H0 (n / n_bins)."""
    counts = [0] * n_bins
    for p in p_values:
        counts[min(n_bins - 1, max(0, int(p * n_bins)))] += 1
    return {"counts": counts, "edges": [round(i / n_bins, 4) for i in range(n_bins + 1)],
            "expected": len(p_values) / n_bins if p_values else 0.0}


def _family(conn: sqlite3.Connection, alpha: float, family: str) -> dict:
    fdr = trackstats.fdr_across_targets(conn, alpha=alpha, family=family)
    results = fdr["results"]
    testable = {t: r for t, r in results.items() if not r.get("untestable")}
    p = [float(r["p_value"]) for r in testable.values()]
    n = len(p)
    raw = sum(1 for x in p if x < alpha)
    pi0 = storey_pi0(p)
    n_bh = int(fdr["n_bh_significant"])
    discoveries = sorted(
        ({"target": t, "p_value": float(r["p_value"]), "q_value": float(r["adjusted_p_value"]), "test": r.get("test_used"),
          "k": r.get("n_runs_with_p_value"), "k_effective": r.get("k_effective")}
         for t, r in testable.items() if r.get("significant")),
        key=lambda d: d["q_value"])
    n_bh_testable = n_bh                                          # CO30 : la même correction sans les cibles qui n'ont aucun test
    if int(fdr["n_untestable"]) and n:
        n_bh_testable = int(trackstats.fdr_across_targets(conn, alpha=alpha, family=family, testable_only=True)["n_bh_significant"])
    return {
        "n_bh_testable": n_bh_testable,
        "family": family, "alpha": alpha, "method": fdr.get("method", "bh"),
        "m": int(fdr["n_tested"]), "n_with_p": n, "n_untestable": int(fdr["n_untestable"]),
        "n_selection_biased": int(fdr.get("n_selection_biased", 0)), "n_by_test": fdr.get("n_by_test", {}),
        "n_raw": raw, "expected_raw_h0": alpha * n,               # p < alpha sans correction, et ce que le hasard seul en donnerait
        "n_bh": n_bh,
        # BH tient le taux de fausses découvertes sous alpha · pi0 : l'attendu de fausses découvertes parmi les n_bh retenues
        "expected_false_bh": alpha * (pi0 if pi0 is not None else 1.0) * n_bh,
        "pi0": pi0, "n_signal_est": None if pi0 is None else max(0.0, (1.0 - pi0) * n),
        "histogram": p_histogram(p),
        "discoveries": discoveries,
    }


def overview(conn: sqlite3.Connection, alpha: float = 0.10) -> dict:
    """Les deux familles séparées (directionnelle « raw » et alpha, F05 : jamais mélangées), plus le coût cumulé de la recherche."""
    trials = conn.execute("SELECT COUNT(*) FROM trial").fetchone()[0]
    runs, targets = conn.execute("SELECT COUNT(*), COUNT(DISTINCT target) FROM run").fetchone()
    return {"alpha": alpha, "families": [_family(conn, alpha, "raw"), _family(conn, alpha, "alpha")],
            "cumulative_trials": int(trials), "n_runs": int(runs), "n_targets": int(targets)}
