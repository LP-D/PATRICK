"""Fonds réels : le facteur qui classe les signaux (ADR 0033), l'avantage net attendu après frais, en unités de risque.

Un fonds de 5 000 € à 1 € par ordre ne finance qu'une quinzaine de positions : il faut choisir. Le facteur estime, pour chaque modèle,
ce que rapporterait sa règle (achat au signal de hausse, sortie au signal de baisse ou à l'horizon) par an, frais déduits, rapporté
au risque du capital qu'on lui confie (une sorte de ratio de Sharpe attendu de la règle). Il combine quatre choses :

1. **La compétence** : l'AUC de direction du holdout, *rétrécie* vers le hasard selon sa précision (bayésien empirique). Sous le hasard,
   l'AUC de `n` prédictions indépendantes a une variance `1 / (3 n)` (Hanley-McNeil, classes équilibrées) ; les labels d'horizon `h` se
   chevauchent, ce qui la gonfle d'un facteur de Bartlett `I = 1 + 2 somme_k (1 - k/h) rho^k` (k < h), `rho` la persistance des prédictions
   (`1 - 2 x changements de sens par séance`) : `I = h` pour des prédictions qui ne changent jamais, 1 pour des prédictions qui changent au
   hasard chaque jour. La dispersion réelle des compétences, `tau2`, se lit sur toutes les cellules du périmètre (`prior_variance` :
   méthode des moments pondérée par la précision, centrée sur le hasard) ; l'avantage retenu est `(AUC - 0,5) x tau2 / (tau2 + bruit)`.
   Vérification sur la base du 29/11 : `tau2` ressort entre 0,0014 et 0,0025 à tous les horizons de 1 à 20 jours (0,005 à 30), un
   écart-type de compétence de 4 à 5 points d'AUC ; avec `n / h` observations indépendantes (sans tenir compte de la persistance), le bruit
   dépassait la dispersion observée dès 5 jours. La loi a priori est centrée sur le hasard, pas sur l'AUC moyenne des champions (0,52 à
   0,55) : les champions sont promus en partie sur le holdout, leur AUC moyenne y est flattée.
2. **La fréquence des paris** : la corrélation du signal avec le mouvement à `h` séances (`2 x avantage`, le D de Somers) ne vaut que
   `2 x avantage / racine(h)` par séance ; un horizon court fait plus de paris par an.
3. **La participation** : un fonds sans vente à découvert ne gagne que quand il est acheté. Le gain d'un signal acheté / à plat est
   proportionnel à `racine(f (1 - f))`, `f` la part des séances en signal de hausse : un modèle qui dit toujours « hausse » (ou toujours
   « baisse ») n'apporte rien de plus que de ne rien faire.
4. **Les frais** : un aller-retour coûte `2 x frais` ; rapporté au risque quotidien d'une position (`taille x σ`), c'est `trade_cost`. Le
   nombre d'allers-retours est celui du holdout : une entrée par série de signaux de hausse (un signal de même sens renouvelle la position
   sans ordre). Avec des poids en volatilité inverse, `taille x σ` est le même pour toutes les positions : le coût ne dépend que du
   nombre d'entrées, pas de l'actif.

Score annuel : `racine(252) x [2 x avantage x racine(f (1 - f)) / racine(h) - entrées par séance x trade_cost]`. Un score négatif dit que
les frais mangeraient l'avantage estimé ; le classement reste utile (le moins mauvais d'abord), mais le chiffre est là pour le dire. Un signal
« plat » (`flat` : moins de 5 % ou plus de 95 % des séances à la hausse) n'est pas classé mais écarté : sans gain ni frais, il aurait un
score nul et passerait devant tous les signaux dont les frais dépassent le gain estimé, sans jamais rien acheter.
La taille de référence d'une position est la taille minimale du fonds (200 €) : c'est prudent, et cela couvre aussi l'écart
achat-vente que le forfait ne compte pas. `REF_DAILY_VOL` est la volatilité quotidienne médiane des actions cotées dans la base.

Les profils du holdout (nombre de prédictions, part de hausse, entrées) ne changent jamais pour un essai donné : ils sont gardés en
mémoire par base et par essai (une base en mémoire, celle des tests, n'est jamais mise en cache).
"""
from __future__ import annotations

import math
import sqlite3
import threading
from dataclasses import dataclass

from patrick.core.perf import TRADING_DAYS
from patrick.system import interprocess_lock

TAU2_FLOOR = 1e-4                  # (0,01)² : dispersion des compétences d'au moins un point d'AUC, pour que le classement garde un sens
REF_DAILY_VOL = 0.0175             # σ quotidienne médiane des actions cotées dans la base (1,75 % le 29/11/2026)
# Classes « hausse » et « forte hausse » : la seule copie de `fund/`. La référence est `models.calibration.UP_CLASSES`, mais l'importer charge
# scikit-learn (6 s) au démarrage de l'application (`tests/repo/test_startup_imports.py`) ; un test garde les deux égales.
UP_CLASSES = (2, 3)
FULL_SCAN_FROM = 2000              # au-delà de ce nombre d'essais à lire, une lecture du holdout entier est plus rapide qu'un essai à la fois
MIN_SWING = 0.05                   # part minimale des séances à la hausse (et à la baisse) d'un signal qu'un fonds sans vente à découvert peut suivre


@dataclass(frozen=True)
class Profile:
    """Le holdout d'un essai, vu par une règle sans vente à découvert."""
    n: int                         # prédictions du holdout
    up_share: float                # part des séances en signal de hausse
    entries: float                 # entrées en position (début d'une série de signaux de hausse) par séance


_MEMO: dict[tuple[str, int], Profile] = {}
_LOCK = threading.Lock()


def profile_of(predictions: list[float]) -> Profile | None:
    """Profil d'une suite de classes prédites, dans l'ordre des dates ; None si elle est vide."""
    ups = [round(p) in UP_CLASSES for p in predictions]
    if not ups:
        return None
    entries = sum(1 for i, up in enumerate(ups) if up and (i == 0 or not ups[i - 1]))
    return Profile(n=len(ups), up_share=sum(ups) / len(ups), entries=entries / len(ups))


def profiles(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, Profile]:
    """Profil du holdout de chaque essai qui en a un."""
    db = interprocess_lock.sqlite_file(conn)
    wanted = set(trial_ids)
    known = {t: _MEMO[(db, t)] for t in wanted if db is not None and (db, t) in _MEMO}
    missing = sorted(wanted - set(known))
    if missing:
        found = _read(conn, missing)
        if db is not None:
            with _LOCK:
                _MEMO.update({(db, t): p for t, p in found.items()})
        known.update(found)
    return known


def _read(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, Profile]:
    series: dict[int, list[float]] = {}
    if len(trial_ids) >= FULL_SCAN_FROM:
        wanted = set(trial_ids)
        for trial_id, y_pred in conn.execute("SELECT trial_id, y_pred FROM prediction WHERE split = 'holdout' AND path_id = -1 "
                                             "ORDER BY trial_id, ts"):
            if trial_id in wanted:
                series.setdefault(trial_id, []).append(y_pred)
    else:
        for trial_id in trial_ids:                    # l'index de la clé primaire (essai, date) : quelques millisecondes par essai
            rows = conn.execute("SELECT y_pred FROM prediction WHERE trial_id = ? AND split = 'holdout' AND path_id = -1 ORDER BY ts",
                                (trial_id,)).fetchall()
            if rows:
                series[trial_id] = [r[0] for r in rows]
    return {t: p for t, s in series.items() if (p := profile_of(s)) is not None}


def inflation(horizon: int, entries: float) -> float:
    """Facteur de Bartlett des labels qui se chevauchent sur `horizon` séances, selon la persistance des prédictions (`entries` : entrées
    par séance ; deux changements de sens par entrée) : `horizon` pour des prédictions qui ne changent jamais, 1 au moins."""
    rho = 1.0 - 2.0 * min(1.0, 2.0 * entries)
    return max(1.0, 1.0 + 2.0 * sum((1.0 - k / horizon) * rho ** k for k in range(1, max(1, horizon))))


def noise(profile: Profile, horizon: int) -> float:
    """Variance de l'AUC du holdout sous le hasard : `inflation / (3 n)`."""
    return inflation(horizon, profile.entries) / (3.0 * max(1, profile.n))


def prior_variance(cells: list[tuple[float, Profile, int]]) -> float:
    """`tau2`, la dispersion des vraies compétences autour du hasard, à partir de cellules `(auc, profil, horizon)`, jamais sous `TAU2_FLOOR`.
    Méthode des moments pondérée par la précision (w = 1 / bruit, comme DerSimonian-Laird mais centrée sur le hasard) :
    `(somme w (auc - 0,5)² - k) / somme w`. Sans pondération, quelques cellules au holdout très court (bruit énorme) faisaient tomber
    l'estimation au plancher pour tout le CTO."""
    if not cells:
        return TAU2_FLOOR
    weights = [1.0 / noise(p, h) for _, p, h in cells]
    q = sum(w * (auc - 0.5) ** 2 for w, (auc, _, _) in zip(weights, cells, strict=True))
    return max(TAU2_FLOOR, (q - len(cells)) / sum(weights))


def flat(profile: Profile) -> bool:
    """Un signal qui ne change presque jamais de sens (moins de `MIN_SWING` ou plus de `1 - MIN_SWING` des séances à la hausse) : sans
    vente à découvert, rien à suivre (toujours à plat, ou toujours acheté sans timing)."""
    return not MIN_SWING <= profile.up_share <= 1.0 - MIN_SWING


def trade_cost(fee: float | None, position: float | None, daily_vol: float = REF_DAILY_VOL) -> float:
    """Frais d'un aller-retour en unités du risque quotidien d'une position : `2 x frais / (taille x σ)` ; 0 sans frais forfaitaires."""
    if not fee or not position or position <= 0:
        return 0.0
    return 2.0 * float(fee) / (float(position) * daily_vol)


def min_conviction(cost_rt: float, daily_vol: float, horizon: int, multiple: float) -> float:
    """Zone sans ordre (QT8, ADR 0054) : la conviction `|2 P(hausse) - 1|` à partir de laquelle le gain attendu d'un signal sur son horizon,
    `conviction x racine(2 / pi) x σ x racine(h)` (mouvement absolu moyen d'une loi normale), paie `multiple` allers-retours. Au-dessus de 1,
    aucun signal n'y arrive : le modèle n'ouvre rien."""
    return multiple * cost_rt / (math.sqrt(2.0 / math.pi) * daily_vol * math.sqrt(max(1, horizon)))


def score(auc: float, horizon: int, profile: Profile, tau2: float, cost: float) -> dict:
    """Le facteur d'un modèle et ses composantes : `score` (annuel, en unités de risque), `edge` (avantage d'AUC retenu après
    rétrécissement), `shrink` (part de l'avantage mesuré qui est gardée), `gross` et `fees` (les deux termes du score),
    `up_share` et `entries_per_year`."""
    shrink = tau2 / (tau2 + noise(profile, horizon))
    edge = (auc - 0.5) * shrink
    root = math.sqrt(TRADING_DAYS)
    gross = root * 2.0 * edge * math.sqrt(profile.up_share * (1.0 - profile.up_share)) / math.sqrt(max(1, horizon))
    fees = root * profile.entries * cost
    return {"score": gross - fees, "edge": edge, "shrink": shrink, "gross": gross, "fees": fees, "up_share": profile.up_share,
            "entries_per_year": profile.entries * TRADING_DAYS}
