"""Prime de terme approchée et rendement excédentaire obligataire (AL22 ; Cochrane et Piazzesi, 2005).

- `excess_returns` : acheter une obligation zéro-coupon à n ans, la revendre un an plus tard, moins le taux à un an ;
- `cp_forecast` : ce rendement, moyenné sur les maturités, prévu par une combinaison des taux à terme, estimée sur le passé seulement ;
- `term_premium` : taux long moins la moyenne des taux courts attendus, prévus par une autorégression sur niveau, pente et courbure. C'est une
  approximation : l'autorégression sous-estime la persistance des taux et fait bouger la prime avec le niveau des taux.
Taux zéro-coupon continus en fraction, une colonne par maturité entière en années (1, 2, 3...), une ligne par mois.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HOLD = 12


def forwards(zero: pd.DataFrame) -> pd.DataFrame:
    """Taux à un an aujourd'hui, puis taux à terme d'un an entre n-1 et n années."""
    n = np.asarray(zero.columns, dtype=float)
    P = -zero.to_numpy(dtype=float) * n
    return pd.DataFrame(np.column_stack([-P[:, 0], P[:, :-1] - P[:, 1:]]), index=zero.index, columns=zero.columns)


def excess_returns(zero: pd.DataFrame) -> pd.DataFrame:
    """Rendement logarithmique sur un an au-delà du taux à un an, daté de l'ACHAT ; `NaN` pour les douze derniers mois."""
    out = {}
    for n in list(zero.columns)[1:]:
        out[n] = zero[n] * n - (n - 1) * zero[n - 1].shift(-HOLD) - zero[zero.columns[0]]
    return pd.DataFrame(out)


def cp_forecast(zero: pd.DataFrame, start: int = 120, maturities: tuple[int, ...] = (1, 3, 5), ridge: float = 0.0) -> pd.DataFrame:
    """Prévisions hors échantillon : `actual`, `cp`, `mean` (moyenne du passé, la référence). Une date n'apprend que des achats déjà dénoués."""
    y = excess_returns(zero).mean(axis=1)
    X = forwards(zero)[list(maturities)].to_numpy()
    rows = []
    for t in range(start, len(zero) - HOLD):
        A, b = X[:t - HOLD + 1], y.to_numpy()[:t - HOLD + 1]
        mu, sd = A.mean(axis=0), A.std(axis=0)
        Z = (A - mu) / sd
        beta = np.linalg.solve(Z.T @ Z + ridge * len(Z) * np.eye(Z.shape[1]), Z.T @ (b - b.mean()))
        rows.append((zero.index[t], y.iloc[t], b.mean() + (X[t] - mu) / sd @ beta, b.mean()))
    return pd.DataFrame(rows, columns=["date", "actual", "cp", "mean"]).set_index("date")


def oos_r2(actual: np.ndarray, model: np.ndarray, reference: np.ndarray) -> float:
    """Part d'erreur quadratique gagnée sur `reference`. Les rendements annuels se chevauchent et les taux sont presque une marche aléatoire :
    sans aucune prévisibilité, la valeur face à la moyenne du passé est couramment de quelques points AU-DESSUS de zéro. À comparer à des
    histoires simulées sans prime, jamais à zéro."""
    return 1 - float(((actual - model) ** 2).sum() / ((actual - reference) ** 2).sum())


def term_premium(zero: pd.DataFrame, maturity: int = 10) -> pd.Series:
    """Taux à `maturity` ans moins la moyenne attendue du taux à un an sur cette durée. Estimé sur tout l'échantillon : descriptif seulement."""
    from patrick.wealth.rates_forecast import factors, loadings

    monthly = zero.set_axis(np.asarray(zero.columns, dtype=float) * 12, axis=1)
    F = factors(monthly).to_numpy()
    X = np.column_stack([np.ones(len(F) - 1), F[:-1]])
    B = np.linalg.lstsq(X, F[1:], rcond=None)[0].T
    short = loadings(np.array([12.0]))[0]
    state, total = F.copy(), np.zeros(len(F))
    for m in range(maturity * 12):
        if m % 12 == 0:
            total += state @ short
        state = B[:, 0] + state @ B[:, 1:].T
    return pd.Series(zero[maturity].to_numpy() - total / maturity, index=zero.index)
