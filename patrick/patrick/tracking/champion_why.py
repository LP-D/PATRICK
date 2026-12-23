"""`patrick why <cible> <horizon>` : pourquoi ce modèle tient le titre, depuis quand, contre qui (IM22). Lecture seule.

Le duel qui a donné le titre est enregistré avec le champion qu'il a détrôné (`model_archive`, rôle `replaced_champion`) ; ceux que le
champion a gagnés depuis le sont avec chaque challenger refusé. Tout ce qui manque (duel ancien, base partielle) est dit, jamais supposé.
"""
from __future__ import annotations

import difflib
import json
import sqlite3

from patrick.tracking import champion_history
from patrick.validation import metric_panel

REASONS = {
    "first": "premier modèle de cette cible à cet horizon : aucun duel",
    "initial_latest": "modèle le plus récent lors de la mise en place des titres : aucun duel",
    "kept_descriptive": "gardé à titre descriptif : aucun duel",
    "won_duel": "a gagné son duel contre le modèle en titre",
    "replaced_legacy_champion": "a remplacé, sans duel, un modèle entraîné avant une correction de l'alignement des dates",
    "replaced_mute_champion": "a remplacé, sans duel, un modèle devenu muet (une de ses séries d'entrée n'arrive plus)",
    "replaced_suspect_champion": "a remplacé, sans duel, un modèle dont le score était trop beau pour être vrai",
    "restored_after_sync": "titre rendu après une synchronisation entre PC qui l'avait écrasé",
}
CRITERIA = {
    "AUC_dir+Brier_up": "AUC de direction plus haute sur la même période de contrôle, sans probabilités nettement moins justes (score de Brier)",
    "AUC_dir": "AUC de direction plus haute sur la même période de contrôle",
    "MCC_4cls": "corrélation de Matthews plus haute sur la même période de contrôle",
    "IC+R2_oos": "corrélation de rang (IC) plus haute sur la même période de contrôle, sans erreur quadratique nettement pire",
    "IC": "corrélation de rang (IC) plus haute sur la même période de contrôle",
    "live_mcnemar": "meilleur sur les mêmes jours réels (test de McNemar)",
}
SCORE_NAME = {"AUC_dir+Brier_up": "AUC", "AUC_dir": "AUC", "MCC_4cls": "MCC", "IC+R2_oos": "IC", "IC": "IC"}
OLD_CRITERION = "F1 de direction plus haut (ancienne règle)"


class UnknownTarget(LookupError):
    """Aucun modèle en titre pour cette cible ; `close` : cibles au nom voisin, `horizons` : horizons connus de la cible."""

    def __init__(self, target: str, close: list[str], horizons: list[int]) -> None:
        super().__init__(target)
        self.close, self.horizons = close, horizons


def _load(text: str | None) -> dict:
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _resolve(conn: sqlite3.Connection, target: str, horizon: int) -> str:
    names = [r[0] for r in conn.execute("SELECT DISTINCT target FROM champion")]
    found = next((n for n in names if n.upper() == target.upper()), None)
    if found is None:
        near = difflib.get_close_matches(target.upper(), [n.upper() for n in names], n=5, cutoff=0.5)
        raise UnknownTarget(target, [n for n in names if n.upper() in near], [])
    horizons = [int(r[0]) for r in conn.execute("SELECT horizon FROM champion WHERE target = ? ORDER BY horizon", (found,))]
    if horizon not in horizons:
        raise UnknownTarget(found, [], horizons)
    return found


def _duel(raw: dict, horizon: int) -> dict:
    f1 = [(raw.get(side) or {}).get("f1_dir") for side in ("challenger", "champion")]
    return {**champion_history.duel_detail(raw, horizon), "challenger_score": raw.get("challenger_score"), "champion_score": raw.get("champion_score"),
            "f1": f1, "holdout_start": raw.get("holdout_start"), "holdout_end": raw.get("holdout_end")}


def explain(conn: sqlite3.Connection, target: str, horizon: int, now=None) -> dict:
    """`{target, horizon, champion, opponent, duel, defended, refused, shadow, n_reigns}`. `opponent` et `duel` valent None quand le titre n'a
    pas été gagné sur un autre modèle ; `defended` : le champion était déjà en place et a repoussé ce challenger. Lève `UnknownTarget`."""
    target, horizon = _resolve(conn, target, int(horizon)), int(horizon)
    reigns = champion_history.history(conn, target, now=now)[horizon]
    champion = reigns[-1]
    previous = conn.execute(
        "SELECT run_id, algo, duel_json FROM model_archive WHERE target = ? AND horizon = ? AND role = 'replaced_champion' "
        "ORDER BY decided_at DESC, archive_id DESC LIMIT 1", (target, horizon)).fetchone()
    opponent = duel = None
    defended = False
    if previous is not None:
        raw = _load(previous[2])
        crowned = (raw.get("challenger") or {}).get("run_id")
        # une archive dont le vainqueur est un autre modèle ne raconte pas ce titre-ci (titre rendu après une synchronisation, par exemple)
        if crowned in (None, champion["run_id"]) and champion.get("reason") not in ("first", "restored_after_sync"):
            opponent, duel = {"run_id": previous[0], "algo": previous[1]}, _duel(raw, horizon)
    since = conn.execute("SELECT promoted_at FROM champion WHERE target = ? AND horizon = ?", (target, horizon)).fetchone()[0]
    refused = conn.execute(
        "SELECT run_id, algo, decided_at, duel_json FROM model_archive WHERE target = ? AND horizon = ? AND role = 'rejected_challenger' "
        "AND decided_at >= ? ORDER BY decided_at DESC, archive_id DESC", (target, horizon, since)).fetchall()
    if opponent is None and champion.get("reason") == "won_duel":
        # Modèle déjà en place, sans titre écrit : son premier duel gagné le lui a donné. L'adversaire est alors le challenger refusé ce jour-là.
        first = conn.execute(
            "SELECT run_id, algo, duel_json FROM model_archive WHERE target = ? AND horizon = ? AND role = 'rejected_challenger' "
            "ORDER BY decided_at, archive_id", (target, horizon)).fetchall()
        won = next(((run_id, algo, raw) for run_id, algo, raw in ((r, a, _load(d)) for r, a, d in first)
                    if (raw.get("champion") or {}).get("run_id") == champion["run_id"]), None)
        if won is not None:
            opponent, duel, defended = {"run_id": won[0], "algo": won[1]}, _duel(won[2], horizon), True
    last = None
    if refused:
        raw = _load(refused[0][3])
        last = {"run_id": refused[0][0], "algo": refused[0][1], "day": str(refused[0][2])[:10], "criterion": raw.get("criterion"),
                "challenger_score": raw.get("challenger_score"), "champion_score": raw.get("champion_score")}
    try:
        shadow = conn.execute("SELECT run_id, since FROM shadow_challenger WHERE target = ? AND horizon = ?", (target, horizon)).fetchone()
    except sqlite3.Error:                                    # base d'avant les ombres
        shadow = None
    return {"target": target, "horizon": horizon, "champion": champion, "opponent": opponent, "duel": duel, "defended": defended, "n_reigns": len(reigns),
            "refused": {"n": len(refused), "last": last}, "shadow": {"run_id": shadow[0], "day": str(shadow[1])[:10]} if shadow else None}


def _scores(criterion: str | None, challenger, champion) -> str:
    name = SCORE_NAME.get(criterion or "")
    if name is None or challenger is None or champion is None:
        return ""
    key = {"AUC": "AUC_dir", "MCC": "MCC_4cls", "IC": "IC"}[name]
    return f"{name} {metric_panel.fmt(key, challenger)} contre {metric_panel.fmt(key, champion)}".replace(".", ",")


def lines(out: dict) -> list[str]:
    """L'explication en phrases, pour le terminal."""
    c, duel = out["champion"], out["duel"]
    reason = REASONS.get(c.get("reason"), c.get("reason") or "raison non enregistrée")
    if out["defended"]:
        reason = "déjà en place, il a repoussé un challenger"
    text = [f"{out['target']}, horizon {out['horizon']} : {c['algo'] or 'algorithme inconnu'} ({c['run_id']})",
            f"En titre depuis le {c['start'] or 'date inconnue'}" + (f", soit {c['days']} jour(s)." if c["days"] is not None else "."),
            f"Pourquoi : {reason}."]
    if out["opponent"] is not None:
        text.append(f"Contre : {out['opponent']['algo'] or 'algorithme inconnu'} ({out['opponent']['run_id']}).")
    if duel is not None and c.get("reason") == "won_duel":
        rule = CRITERIA.get(duel["criterion"], OLD_CRITERION if duel["criterion"] is None else duel["criterion"])
        scores = [duel["challenger_score"], duel["champion_score"]]
        if out["defended"]:                                      # le score du champion d'abord, dans les deux cas
            scores.reverse()
        score = _scores(duel["criterion"], *scores)
        if duel["criterion"] is None and None not in duel["f1"]:
            mine, other = reversed(duel["f1"]) if out["defended"] else duel["f1"]
            score = f"F1 {mine:.3f} contre {other:.3f}".replace(".", ",")
        text.append(f"Règle du duel : {rule}." + (f" {score}." if score else ""))
        if duel["live_override"]:
            text.append("L'ancien modèle faisait nettement moins bien que le hasard sur ses prédictions réelles : il perdait le titre quel que soit le score.")
        if duel["holdout_start"] and duel["holdout_end"]:
            blocks = f", environ {duel['n_blocks']} période(s) indépendante(s)" if duel["n_blocks"] else ""
            text.append(f"Période de contrôle : du {str(duel['holdout_start'])[:10]} au {str(duel['holdout_end'])[:10]}{blocks}.")
        if duel["noise"] is not None:
            p = f"{duel['delong_p']:.3f}".replace(".", ",")
            text.append(f"Test de DeLong : p = {p}, " + ("l'écart peut venir du hasard." if duel["noise"] else "l'écart dépasse le hasard."))
    elif c.get("reason") == "won_duel":
        text.append("Détail du duel : non enregistré sur ce PC.")
    n, last = out["refused"]["n"], out["refused"]["last"]
    if last is None:
        text.append("Depuis : aucun challenger refusé.")
    else:
        score = _scores(last["criterion"], last["challenger_score"], last["champion_score"])
        text.append(f"Depuis : {n} challenger(s) refusé(s), le dernier le {last['day']} ({last['algo'] or '?'}, {last['run_id']}{', ' + score if score else ''}).")
    if out["shadow"]:
        text.append(f"En observation : {out['shadow']['run_id']}, jugé en réel à côté du champion depuis le {out['shadow']['day']}.")
    if out["n_reigns"] > 1:
        text.append(f"Modèles ayant tenu ce titre : {out['n_reigns']}. Détail : patrick champions history --target \"{out['target']}\" --horizon {out['horizon']}")
    return text
