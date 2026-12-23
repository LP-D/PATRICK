"""Résultat réel d'un modèle : ses prédictions quotidiennes (`split='live'`) dont l'horizon est écoulé, jugées sur la direction.

Le duel des champions, la sélection des fonds et le conseiller de relances ne lisaient que le holdout. Mesuré le 2026-11-13 sur les
3 375 champions : 20 075 prédictions réelles jugées, 49,5 % de bonne direction alors que 58,8 % des mouvements étaient des hausses
(les modèles n'en annonçaient que 48,8 %), et une corrélation de +0,07 entre la précision du holdout et la précision réelle d'une
cellule. `failing` repère un modèle dont le réel est nettement sous le hasard ; il sert de garde-fou, pas de classement : avec une
vingtaine de jugements par cellule, seul un écart franc se distingue du bruit.

Rappel : pour une ligne `live`, `y_true` est BINAIRE (1,0 = hausse réalisée), pas l'indice de classe 0-3 des splits `test` et
`holdout` (`predict.py`) ; `y_pred` reste l'indice de classe (2 et 3 = hausse).
"""
from __future__ import annotations

import math
import sqlite3

from patrick.tracking import live_rows

MIN_JUDGED = 20          # jugements réels minimaux avant de conclure
Z_FAIL = -1.645          # seuil unilatéral à 5 % : nettement sous une chance sur deux


def records(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, tuple[int, int]]:
    """`{essai: (jugements, bonnes directions)}` des essais qui ont au moins une prédiction réelle jugée."""
    out: dict[int, tuple[int, int]] = {}
    for trial_id, hit in live_rows.fetch(conn, "(y_pred >= 2) = (y_true >= 0.5)", trial_ids, "y_true IS NOT NULL"):
        n, hits = out.get(trial_id, (0, 0))
        out[trial_id] = (n + 1, hits + int(hit or 0))
    return out


def z_score(n: int, hits: int, horizon: int) -> float | None:
    """Écart au hasard, en écarts-types. Des prédictions quotidiennes à `horizon` jours se recouvrent : leurs jugements ne sont pas
    indépendants, la variance est donc gonflée d'un facteur `horizon` (n jugements valent environ n / horizon jugements indépendants)."""
    if n <= 0:
        return None
    return (hits - n / 2) / math.sqrt(n * max(1, int(horizon)) / 4)


def rolling_record(hits, ups, window: int, z: float = 1.96) -> dict:
    """D28 : réussite live glissante sur `window` appels indépendants (un tous les `horizon` jours), avec sa bande binomiale à 95 %
    (Wilson : reste dans [0, 1] et tient sur peu d'appels) et le taux de base sur la même fenêtre : la part des hausses réalisées, soit
    la réussite d'un modèle qui annoncerait toujours la hausse. Une réussite dont la bande reste sous le taux de base ne fait pas mieux
    que « toujours hausse ». Listes alignées sur les appels, `None` tant que la fenêtre n'est pas pleine."""
    h = [float(v) for v in hits]
    u = [float(v) for v in ups]
    n = len(h)
    out: dict = {"window": int(window), "rate": [None] * n, "lo": [None] * n, "hi": [None] * n, "base": [None] * n}
    if window < 1 or n < window or len(u) != n:
        return out
    for i in range(window - 1, n):
        p = sum(h[i - window + 1:i + 1]) / window
        centre = (p + z * z / (2 * window)) / (1 + z * z / window)
        half = z * math.sqrt(p * (1 - p) / window + z * z / (4 * window * window)) / (1 + z * z / window)
        out["rate"][i] = round(p, 4)
        out["lo"][i] = round(max(0.0, centre - half), 4)
        out["hi"][i] = round(min(1.0, centre + half), 4)
        out["base"][i] = round(sum(u[i - window + 1:i + 1]) / window, 4)
    return out


def failing(n: int, hits: int, horizon: int) -> bool:
    """Assez de jugements réels, et une part de bonnes directions nettement sous une chance sur deux."""
    z = z_score(n, hits, horizon)
    return n >= MIN_JUDGED and z is not None and z < Z_FAIL


def forward_test(conn: sqlite3.Connection, target: str, horizon: int) -> dict:
    """I36 (200 idées, 2026-12-11) : holdout gelé glissant. Les prédictions réelles du champion datées APRÈS sa promotion (le duel)
    forment un vrai test vers l'avant : le modèle était figé, ces jours n'existaient pas quand il a été choisi. Lecture diagnostique ;
    aucune sélection ne lit ce segment (le seul usage du réel ailleurs est la garde `failing`, qui écarte, ne choisit pas).

    Renvoie jugements, bonnes directions, taux de base (part des hausses), écart au hasard (`z_score`), Brier de P(hausse) quand elle
    est enregistrée, et la mesure du holdout pour comparaison ; `reason` si rien n'est encore jugé."""
    champ = conn.execute("SELECT trial_id, promoted_at, run_id FROM champion WHERE target = ? AND horizon = ?", (target, horizon)).fetchone()
    out: dict = {"target": target, "horizon": int(horizon), "n": 0, "reason": None}
    if champ is None:
        out["reason"] = "pas de champion"
        return out
    trial_id, promoted_at, run_id = champ
    out.update({"run_id": run_id, "trial_id": trial_id, "promoted_at": promoted_at})
    rows = conn.execute(
        "SELECT y_pred, y_true, p_up FROM prediction WHERE trial_id = ? AND split = 'live' AND y_true IS NOT NULL AND ts > ? ORDER BY ts",
        (trial_id, str(promoted_at or ""))).fetchall()
    if not rows:
        out["reason"] = "aucune prédiction réelle jugée depuis la promotion"
        return out
    n = len(rows)
    hits = sum(int((yp >= 2) == (yt >= 0.5)) for yp, yt, _p in rows)
    ups = sum(int(yt >= 0.5) for _yp, yt, _p in rows)
    with_p = [(p, float(yt >= 0.5)) for _yp, yt, p in rows if p is not None]
    hold = conn.execute("SELECT AVG(value) FROM fold_metric WHERE trial_id = ? AND split = 'holdout' AND metric = 'Acc_dir'",
                        (trial_id,)).fetchone()
    out.update({"n": n, "hits": hits, "hit_rate": hits / n, "base_rate_up": ups / n, "z": z_score(n, hits, horizon),
                "brier_up": (sum((p - y) ** 2 for p, y in with_p) / len(with_p)) if with_p else None,
                "holdout_acc_dir": float(hold[0]) if hold and hold[0] is not None else None,
                "enough": n >= MIN_JUDGED})
    return out


E_BETS = (0.1, 0.25, 0.5, 0.75)      # mises essayées en parallèle, moyennées : aucun réglage à choisir après coup
E_ALARM = 20.0                       # 1 / 5 % : sous H0, l'e-valeur ne dépasse JAMAIS 20, à aucune date, dans au moins 95 % des cas


def e_process(p_model, p_reference, up, horizon: int = 1) -> list[float]:
    """QT19 (lot J, 2026-12-23) : e-valeur courante après chaque jugement. On peut la regarder tous les jours sans fausser le verdict.

    Un test classique refait chaque jour finit presque toujours par passer sous 5 % par hasard. Ici un parieur fictif mise à chaque jugement
    sur « le modèle a un meilleur Brier que la référence », à cote juste : son capital ne monte durablement que si c'est vrai (inégalité de
    Ville : sous H0, la chance qu'il dépasse un jour 20 est d'au plus 5 %, quelle que soit la date où l'on s'arrête).

    H0 : à chaque date, sachant le passé, la référence vaut au moins le modèle. À l'horizon h, une mise attend h lignes : les signaux forment
    h files entrelacées, chacune avec son capital, et l'e-valeur est leur moyenne ; la garantie n'est démontrée qu'à h = 1, au-delà elle est
    vérifiée par simulation (0,05 % de fausses alarmes à 5 jours). Rend la liste alignée sur les jugements."""
    h = max(1, int(horizon))
    capital = [[1.0] * len(E_BETS) for _ in range(h)]
    streams = [1.0] * h
    out: list[float] = []
    for i, (p, r, y) in enumerate(zip(p_model, p_reference, up, strict=True)):
        gain = (float(r) - float(y)) ** 2 - (float(p) - float(y)) ** 2        # dans [-1, 1] : une mise < 1 ne ruine jamais
        k = i % h
        if math.isfinite(gain):
            capital[k] = [c * (1.0 + bet * gain) for c, bet in zip(capital[k], E_BETS, strict=True)]
            streams[k] = sum(capital[k]) / len(E_BETS)
        out.append(sum(streams) / h)
    return out
