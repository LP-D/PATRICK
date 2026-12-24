"""Phase 2 -- inférence programmée quotidienne : appelle `patrick predict
--live` (`patrick.live.predict.predict_live`) pour CHAQUE (ticker, horizon) qui a
aujourd'hui un modèle réellement exploitable -- un run `status='done'` en
base ET dont le trial gagnant (`is_best=1`) a un `artifact_path` qui pointe
vers un fichier `.joblib` qui existe VRAIMENT sur disque (l'audit préalable
sur la DB de production a trouvé des lignes `trial.artifact_path` non NULL
pointant vers des fichiers déjà supprimés/déplacés -- la simple présence
d'une ligne en base ne suffit pas).

Ne ré-entraîne et ne resélectionne jamais rien (même garantie que
`predict_live` lui-même) : charge le modèle déjà exporté de chaque run et
écrit une prédiction `split='live'`.

Isolation des erreurs (exigence Phase 2) : une exception sur UN (ticker,
horizon) est capturée, loggée, et n'empêche JAMAIS le traitement des autres
candidats -- voir `run_daily_predictions`. Seule exception : un disque plein (espace libre
sous `predict_min_free_gb` malgré l'éviction du cache de variables, ou erreur « No space left on
device » sur une prédiction) arrête les prédictions avec UN message dans le journal et le code de
sortie `EXIT_DISK_FULL` (3) ; le cache de variables est ramené sous son plafond à la fin de chaque
exécution (`docs/ops/passage-de-nuit.md`).

Chemins relatifs (`trial.artifact_path`) : ils ont été écrits par le pipeline
avec, comme répertoire courant, le checkout de déploiement réel (typiquement
`C:\\...\\PATRICK\\patrick`), PAS forcément le répertoire courant de ce
script au moment où il est lancé (le Planificateur de tâches Windows peut
démarrer un script avec un tout autre "Start in"). `--base-dir` permet de le
préciser explicitement ; par défaut, c'est `os.getcwd()` au lancement.

Usage (exécuté avec le venv du projet, idéalement avec `--base-dir` pointant
vers le checkout de déploiement réel) :
    python scripts/daily_predict.py
    python scripts/daily_predict.py --base-dir "C:\\Users\\leonp\\PATRICK\\patrick"
    python scripts/daily_predict.py --dry-run
    python scripts/daily_predict.py --limit 3 --log-file daily_predict.log

Planification Windows : `scripts/schtasks_daily_predict.ps1` à côté de ce
fichier crée la tâche « Patrick-DailyPredict » (`-Install` ; sans option, il
affiche seulement ce qu'il ferait).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import faulthandler
import json
import logging
import os
import sys

from patrick.live import (
    predict as predict_module,  # noqa: F401  (re-exporté pour compatibilité)
)
from patrick.live import (
    second_pass,
)
from patrick.live.refresh import (  # noqa: F401  (la logique vit dans le package, partagée avec l'app web)
    PredictCandidate,
    PredictOutcome,
    RunSummary,
    describe_pass,
    find_predictable_candidates,
    order_stalest_first,
    predict_for_funds,
    refresh_health_state,
    refresh_metric_panel,
    refresh_pooled_signal,
    refresh_predictions_snapshot,
    run_autopilots,
    run_daily_predictions,
    shadow_round,
    shadow_slot,
    split_for_funds,
    summary_figures,
    tracked_pass,
    trim_feature_cache,
    useless_pass,
    write_weekly_report,
)
from patrick.system.keep_awake import keep_awake
from patrick.system.logfiles import rotate_if_large
from patrick.tracking import db as trackdb

logger = logging.getLogger("patrick.scripts.daily_predict")

EXIT_DISK_FULL = 3          # disque plein : prédictions arrêtées (le message est dans le journal) ; 1 reste « des prédictions ont échoué »


def remeasure_stale_drift(candidates: list[PredictCandidate], db_path: str | None = None,
                          measure_fn=None, today=None, limit: int = 10) -> dict:
    """Politique de dérive du 2026-09-26 (`validation/drift_policy.py`) :
    re-mesure le PSI des (ticker, horizon) jamais mesurés ou mesurés il y a
    plus de `REMEASURE_DAYS` jours, au plus `limit` par nuit (~30 s chacun :
    reconstruction complète du pool de features). Une erreur sur un item est
    loggée et n'arrête jamais les suivants ; elle ne change pas le code de
    sortie du script (celui-ci reste celui des prédictions)."""
    from patrick.core.clock import utc_today
    from patrick.validation import drift_policy

    if measure_fn is None:
        from patrick.live.explain import compute_drift_for_ticker_horizon as measure_fn
    today = today or utc_today()
    conn = trackdb.connect(db_path)
    try:
        latest = {(sym, int(h)): at for sym, h, at in conn.execute(
            "SELECT symbol, horizon, MAX(computed_at) FROM drift_psi_history GROUP BY symbol, horizon")}
    finally:
        conn.close()
    due = [c for c in candidates if drift_policy.needs_remeasure(latest.get((c.target, c.horizon)), today)]
    # Jamais mesurés d'abord, puis la mesure la plus ancienne : dans l'ordre des candidats (alphabétique), les mêmes premières cibles
    # redevenaient dues avant que les dernières aient été mesurées une seule fois (145 mesures pour 3 375 champions le 2026-11-13).
    due.sort(key=lambda c: str(latest.get((c.target, c.horizon)) or ""))
    report = {"measured": 0, "failed": 0, "skipped_fresh": len(candidates) - len(due),
              "deferred": max(0, len(due) - limit)}
    for c in due[:limit]:
        try:
            result = measure_fn(c.target, c.horizon, db_path=db_path)
            if result is None:
                logger.info("DRIFT target=%s horizon=%s : pas de référence de dérive", c.target, c.horizon)
                report["failed"] += 1
                continue
            logger.info("DRIFT target=%s horizon=%s : %d feature(s) mesurée(s)", c.target, c.horizon, len(result))
            report["measured"] += 1
        except Exception:
            logger.exception("DRIFT FAIL target=%s horizon=%s", c.target, c.horizon)
            report["failed"] += 1
    return report


def print_summary(summary: RunSummary) -> None:
    n_ok, n_fail = len(summary.successes), len(summary.failures)
    print(f"\n=== Résumé : {n_ok} succès / {n_fail} échec(s) sur {len(summary.outcomes)} "
          "(ticker, horizon) ===")
    n_done = sum(o.up_to_date for o in summary.outcomes)
    if n_done:
        print(f"  {n_done} déjà calculé(s) depuis la dernière clôture de leur marché, pas refait(s) (--force-predictions pour tout refaire)")
    n_paused = sum(o.paused for o in summary.outcomes)
    if n_paused:
        print(f"  {n_paused} en pause après plusieurs jours d'échec, réessayé(s) dans quelques jours (liste sur la page Santé)")
    for o in summary.successes:
        d = o.detail or {}
        print(f"  OK   {o.candidate.target:12s} h={o.candidate.horizon:<3} run_id={o.candidate.run_id} "
              f"ts={d.get('ts')} y_pred={d.get('y_pred')} y_proba={d.get('y_proba')}")
    for o in summary.failures:
        print(f"  FAIL {o.candidate.target:12s} h={o.candidate.horizon:<3} run_id={o.candidate.run_id} "
              f"-- {o.error}")


def _configure_logging(log_file: str | None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        rotate_if_large(log_file)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                        handlers=handlers, force=True)
    if log_file:
        # Un arrêt brutal (plantage d'une extension C) écrit sa pile dans le journal. Le 21/11, la phase `--funds-only` s'est arrêtée au
        # milieu d'une prédiction sans aucune trace (code 1) : la prochaine fois, le journal dira au moins si Python a fini lui-même.
        global _FAULT_LOG
        _FAULT_LOG = open(log_file, "a", encoding="utf-8")  # noqa: SIM115 -- tenu ouvert jusqu'à la fin du processus
        faulthandler.enable(_FAULT_LOG)


_FAULT_LOG = None


def main(argv: list[str] | None = None) -> int:
    from patrick.core import noise

    noise.install()             # joblib, arch... : des centaines de milliers d'avertissements sans action possible par passe
    parser = argparse.ArgumentParser(description=__doc__,
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db-path", default=None,
                         help="Chemin vers patrick.db (défaut : celui du dossier maison, "
                              "cf. patrick.tracking.db.default_db_path)")
    parser.add_argument("--base-dir", default=None,
                         help="Répertoire de base pour résoudre les artifact_path relatifs et pour "
                              "charger les modèles (chdir effectué dans ce répertoire avant tout "
                              "appel predict_live) -- défaut : cwd du process au lancement. En "
                              "production, doit être le checkout de déploiement réel "
                              "(ex: C:\\Users\\leonp\\PATRICK\\patrick).")
    parser.add_argument("--dry-run", action="store_true",
                         help="Liste les candidats trouvés sans appeler predict_live.")
    parser.add_argument("--limit", type=int, default=None,
                         help="Limite le nombre de candidats traités (utile pour un test manuel "
                              "restreint plutôt que l'univers complet).")
    parser.add_argument("--log-file", default=None,
                         help="Fichier de log en plus de stdout (utile sous le Planificateur de "
                              "tâches Windows, dont la sortie standard n'est pas toujours capturée).")
    parser.add_argument("--no-drift", action="store_true",
                         help="Ne re-mesure pas la dérive (PSI) des modèles après les prédictions.")
    parser.add_argument("--drift-limit", type=int, default=10,
                         help="Nombre maximal de (ticker, horizon) dont le PSI est re-mesuré par exécution "
                              "(~30 s chacun ; les suivants sont reportés).")
    parser.add_argument("--force-predictions", action="store_true",
                         help="Refait toutes les prédictions, même celles des modèles déjà calculés depuis la dernière clôture de leur marché, et "
                              "même si l'app ou une exécution précédente a terminé une passe complète depuis moins de "
                              "PATRICK_LIVE_REFRESH_MIN_GAP_H heures (12 par défaut) ou en fait une en ce moment.")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--funds-only", action="store_true",
                      help="Seulement les prédictions utiles aux fonds, puis leur cycle de pilote automatique (pas le reste, pas la dérive).")
    only.add_argument("--skip-funds", action="store_true",
                      help="Seulement les prédictions que les fonds n'utilisent pas (leur cycle a déjà eu lieu : il ne se relance pas).")
    parser.add_argument("--funds-stamp", default=None,
                        help="Fichier écrit quand le cycle des fonds est allé au bout (jour du cycle, en JSON). La tâche de nuit le lit pour "
                             "relancer une fois une phase `--funds-only` interrompue avant le cycle.")
    parser.add_argument("--stop-at", type=_parse_stop_at, default=None,
                        help="Heure limite des prédictions qui suivent le cycle des fonds et des challengers en ombre (date ISO, ex. "
                             "2026-12-19T21:30:00+01:00 ; sans fuseau : heure locale). Atteinte, la passe s'arrête proprement ; les modèles les "
                             "plus en retard passent en premier, donc ce qui reste passe en tête la fois suivante. La tâche de nuit la pose.")
    parser.add_argument("--helper", action="store_true",
                        help="Seconde passe lancée par la première (`patrick/live/second_pass.py`) : avec --skip-funds, seulement des prédictions.")
    args = parser.parse_args(argv)

    _configure_logging(args.log_file)
    logger.info("début (pid %d) : %s", os.getpid(), " ".join(argv if argv is not None else sys.argv[1:]))

    if args.base_dir:
        base_dir = os.path.abspath(args.base_dir)
        logger.info("chdir -> %s", base_dir)
        os.chdir(base_dir)

    conn = trackdb.connect(args.db_path)
    try:
        candidates = find_predictable_candidates(conn)
    finally:
        conn.close()

    if args.limit is not None:
        candidates = candidates[: args.limit]

    logger.info("%d (ticker, horizon) exploitable(s) trouvé(s)", len(candidates))
    for c in candidates:
        logger.info("  candidat : target=%s horizon=%s run_id=%s trial_id=%s", c.target, c.horizon,
                    c.run_id, c.trial_id)

    if args.dry_run:
        print(f"[DRY-RUN] {len(candidates)} candidat(s), aucun appel à predict_live.")
        return 0

    if not candidates:
        print("Aucun (ticker, horizon) exploitable trouvé -- rien à faire.")
        return 0

    if args.helper:
        return _help(args, candidates)

    # Le 29/11, PATRICK fermé (donc aucun worker pour tenir le PC éveillé), Windows s'est mis en veille à 21 h 26 au milieu de cette tâche :
    # ni cycle des fonds, ni dérive, ni vues ce soir-là, et la sauvegarde de 22 h 30 est partie le lendemain à 13 h 30.
    with keep_awake():
        redo = {"once_per_close": False} if args.force_predictions else {}
        tried: dict[str, str] = {}
        if args.skip_funds:                               # les fonds sont déjà servis : un créneau pour les ombres avant la longue file
            shadow_slot(args.db_path, args.stop_at, tried, **redo)
        code = _predict_and_report(args, candidates)
        if code != EXIT_DISK_FULL and not args.funds_only:
            # I35 : les autres challengers en ombre prédisent après les champions (jamais avant les fonds) ; une erreur n'est que journalisée.
            done = shadow_round(args.db_path, stop_at=args.stop_at, tried=tried, **redo)
            shadows = done["shadows"]
            if shadows["n"]:
                logger.info("Challengers en ombre : %d signal(aux), %d échec(s), %d reporté(s), %d déjà à jour, %d en pause", shadows["ok"],
                            shadows["failed"], shadows["deferred"], shadows["up_to_date"], shadows["paused"])
            # Décision du 2026-12-11 (ADR 0038) : une ombre nettement meilleure en réel prend le titre.
            for p in done["promoted"]:
                print(f"Ombre promue : {p['target']} h={p['horizon']} ({p['hit_shadow']:.0%} contre {p['hit_champion']:.0%} sur "
                      f"{p['n_independent']} appels indépendants, McNemar p = {p['p_value']})")
            # 18/12/2026 : l'ombre alignée d'un champion d'avant une correction d'alignement prend son titre (rattrapage des relances battues).
            for p in done["replaced"]:
                print(f"Champion d'avant correction remplacé par son ombre : {p['target']} h={p['horizon']} ({p['replaced']} -> {p['run_id']})")
        if not args.funds_only:
            refresh_health_state(args.db_path)
        refresh_predictions_snapshot(args.db_path, background=False)   # le tableau de /predictions est prêt le matin, calculé ici et non à l'ouverture de la page
        trim_feature_cache()                              # une fois par exécution : le cache de variables ne dépend plus de la fin d'un entraînement
    return code


def _help(args: argparse.Namespace, candidates: list[PredictCandidate]) -> int:
    """La seconde passe : les mêmes modèles, dans le même ordre que la première, qui tient tout le reste (fonds, ombres, rapports)."""
    stop_at = args.stop_at or dt.datetime.now(dt.UTC) + second_pass.FAR
    with keep_awake():
        rest = order_stalest_first(split_for_funds(candidates, args.db_path)[1], args.db_path)
        summary = run_daily_predictions(rest, db_path=args.db_path, stop_at=stop_at, clock=second_pass.memory_clock(stop_at))
    print_summary(summary)
    return EXIT_DISK_FULL if summary.aborted else 0          # modèles en échec : déjà notés dans `live_failure` ; un autre code = un plantage


def _beside(args: argparse.Namespace):
    """Une seconde passe pendant les « autres prédictions », si elle est demandée ; jamais pour une passe forcée (tout serait fait deux fois)
    ni pour un essai limité."""
    if args.force_predictions or args.limit is not None or not args.skip_funds:
        return contextlib.nullcontext()
    same = [("--db-path", args.db_path), ("--base-dir", args.base_dir), ("--stop-at", args.stop_at and args.stop_at.isoformat())]
    return second_pass.beside(os.path.abspath(__file__), ["--skip-funds", *(part for name, value in same if value for part in (name, value))], args.log_file)


def _parse_stop_at(text: str) -> dt.datetime:
    moment = dt.datetime.fromisoformat(text)
    return moment if moment.tzinfo is not None else moment.astimezone()        # sans fuseau : heure locale


def _write_funds_stamp(path: str | None) -> None:
    """Le cycle des fonds est allé au bout : la tâche de nuit ne relancera pas la phase des fonds."""
    if not path:
        return
    now = dt.datetime.now().astimezone()                # jour LOCAL : celui que la tâche de nuit compare (Get-Date)
    with contextlib.suppress(OSError), open(path, "w", encoding="utf-8") as f:
        json.dump({"day": now.date().isoformat(), "at": now.isoformat(timespec="seconds"), "pid": os.getpid()}, f)


def _predict_and_report(args: argparse.Namespace, candidates: list[PredictCandidate]) -> int:
    """Prédictions (fonds d'abord), cycle du pilote automatique, dérive, AUC regroupée, rapport ; renvoie le code de sortie. Un disque plein
    arrête tout ce qui suit les prédictions (un cycle du pilote lirait des signaux périmés) : `EXIT_DISK_FULL`, raison déjà dans le journal."""
    # Les modèles dont les fonds ont besoin d'abord, puis leur cycle, puis le reste (plus de 4 000 prédictions au 18/12/2026, plus d'une journée) : une nuit
    # interrompue ne laisse plus les fonds sans cycle. Aucun fonds concerné : tout, puis le cycle (l'ordre d'avant).
    first, rest = split_for_funds(candidates, args.db_path)
    if not first:
        first, rest = candidates, []
    logger.info("%d prédiction(s) utiles aux fonds d'abord, %d ensuite", len(first), len(rest))
    # Une passe complète = une douzaine d'heures de processeur, déjà faite par l'app (ou par la nuit d'avant) : pas refaite (elle n'écrirait aucune
    # nouvelle ligne), mais le pilote automatique et la suite (dérive, AUC regroupée, rapport) tournent comme d'habitude. Seul le passage complet
    # est concerné : `--funds-only` et `--skip-funds` sont des moitiés de passe, toujours faites. Dans tous les cas, un modèle déjà calculé depuis
    # la dernière clôture de son marché est sauté (ADR 0050), sauf avec `--force-predictions`.
    full_pass = not (args.funds_only or args.skip_funds)
    redo = {"once_per_close": False} if args.force_predictions else {}
    other = useless_pass(candidates, args.db_path) if full_pass and not args.force_predictions else None
    if other is not None:
        message = f"Prédictions non refaites : une autre passe complète est {describe_pass(other)} (--force-predictions pour les refaire)."
        logger.info(message)
        print(message)
    tracking = tracked_pass("nightly") if full_pass and other is None else contextlib.nullcontext({"completed": False})
    summary = RunSummary()
    with tracking as figures:
        if not args.skip_funds:
            if other is None:
                summary = predict_for_funds(first, lambda batch: run_daily_predictions(batch, db_path=args.db_path, **redo), args.db_path)
                print_summary(summary)
                if summary.aborted:
                    return EXIT_DISK_FULL
            try:
                for report in run_autopilots(args.db_path):
                    print(f"Pilote automatique {report['strategy_id']} : "
                          + (f"ERREUR {report['error']}" if "error" in report else
                             f"{report['selected']} modèle(s), {report['placed']} ordre(s) placé(s), {report['pending']} en attente."))
            except Exception:
                logger.exception("ÉTAPE EN ÉCHEC step=cycle des fonds")           # n'arrête rien et ne change pas le code de sortie
            else:
                _write_funds_stamp(args.funds_stamp)
        if args.funds_only:
            return 1 if summary.failures else 0
        stopped = None
        if other is None and (rest or args.skip_funds):
            bounded = {}
            if args.stop_at is not None:
                # Plus de 4 000 modèles ne tiennent plus dans une nuit (18/12/2026) : heure limite, les plus en retard d'abord.
                rest, bounded = order_stalest_first(rest, args.db_path), {"stop_at": args.stop_at}
            with _beside(args):
                later = run_daily_predictions(rest, db_path=args.db_path, **bounded, **redo)
            print_summary(later)
            summary.outcomes.extend(later.outcomes)
            if later.aborted:
                return EXIT_DISK_FULL
            stopped = later.stopped
            if stopped:
                print(stopped)
        figures.update(summary_figures(summary, len(candidates)), completed=stopped is None)
    if not args.no_drift:
        drift_report = remeasure_stale_drift(candidates, db_path=args.db_path, limit=args.drift_limit)
        print(f"Dérive (PSI) : {drift_report['measured']} re-mesurée(s), {drift_report['failed']} échec(s), "
              f"{drift_report['skipped_fresh']} à jour, {drift_report['deferred']} reportée(s) à demain.")
    pooled = refresh_pooled_signal(args.db_path)
    if pooled and pooled["refreshed"]:
        print(f"AUC regroupée : {pooled['n_pairs']} paire(s) testée(s), {pooled['n_significant']} significative(s).")
    panel = refresh_metric_panel(args.db_path)
    if panel and panel["n_rows"]:
        print(f"Panneau de métriques rattrapé : {panel['n_touched']} essai(s), {panel['n_rows']} mesure(s) ajoutée(s).")
    report_path = write_weekly_report(args.db_path)
    if report_path:
        print(f"Rapport hebdomadaire écrit : {report_path}")
    return 1 if summary.failures else 0


def _main_logged() -> int:
    code = 1
    try:
        code = main()
        return code
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        raise
    except BaseException:
        logger.exception("arrêt sur exception")
        raise
    finally:
        logger.info("fin (pid %d) : code %s", os.getpid(), code)


if __name__ == "__main__":
    raise SystemExit(_main_logged())
