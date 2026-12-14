"""`python -m patrick.desktop <commande>` : point d'entrée de l'application de bureau.

    launch [--no-update] [--no-ui]   ouvre PATRICK (ce que fait l'icône du bureau)
    stop [--keep-run]                arrête PATRICK : fenêtre, serveur et entraînement (qui reprendra où il en était)
    update [--check] [--pause]       met à jour (ou dit s'il y a du neuf)
    relaunch [--sync] [--update]     interne : relance demandée depuis la page Réglages, ou mise à jour entre deux runs
    after-close [--update] [--push]  interne : mise à jour et publication une fois la fenêtre fermée
    resume-queue                     interne : relance un worker s'il reste des runs en file
    pick-folder [--initial D]        interne : sélecteur de dossier natif, imprime le chemin choisi
    shortcuts                        (re)crée les raccourcis du bureau et du menu Démarrer
"""
from __future__ import annotations

import argparse
import json
import sys


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m patrick.desktop", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    launch = sub.add_parser("launch", help="ouvre PATRICK")
    launch.add_argument("--no-update", action="store_true", help="ne cherche pas de mise à jour")
    launch.add_argument("--no-ui", action="store_true", help="sans fenêtres natives (messages dans la console)")
    stop = sub.add_parser("stop", help="arrête PATRICK (fenêtre, serveur, entraînement)")
    stop.add_argument("--keep-run", action="store_true", help="laisse finir en arrière-plan un run qui se calcule")
    upd = sub.add_parser("update", help="met à jour PATRICK")
    upd.add_argument("--check", action="store_true", help="dit seulement s'il y a une nouvelle version")
    upd.add_argument("--pause", action="store_true", help="attend une touche à la fin (fenêtre de commande)")
    upd.add_argument("--now", action="store_true", help="même si un entraînement tourne : il est arrêté puis repris où il en était")
    upd.add_argument("--after-run", action="store_true", help="pendant un entraînement : mise à jour à la fin du run en cours")
    relaunch = sub.add_parser("relaunch", help="relance le serveur (interne)")
    relaunch.add_argument("--sync", action="store_true")
    relaunch.add_argument("--update", action="store_true")
    relaunch.add_argument("--stop-worker", action="store_true")
    relaunch.add_argument("--wait-pid", type=int, default=None)
    relaunch.add_argument("--server-pid", type=int, default=None)
    closing = sub.add_parser("after-close", help="mise à jour et publication après la fermeture (interne)")
    closing.add_argument("--update", action="store_true")
    closing.add_argument("--push", action="store_true")
    sub.add_parser("resume-queue", help="relance un worker s'il reste des runs en file (interne)")
    pick = sub.add_parser("pick-folder", help="sélecteur de dossier (interne)")
    pick.add_argument("--initial", default=None)
    sub.add_parser("shortcuts", help="(re)crée les raccourcis")
    return parser


def _launch(*, no_update: bool, no_ui: bool) -> int:
    """Ouvre PATRICK. Sans console (`pythonw`), toute erreur est journalisée ET affichée : jamais d'échec muet."""
    from patrick.desktop import launcher, ui

    try:
        if no_ui:
            return launcher.run(ui.ConsoleReporter(), skip_update=no_update)
        try:
            reporter = ui.TkReporter()
        except Exception as exc:  # noqa: BLE001 -- tkinter absent / pas d'affichage : on continue sans fenêtres
            launcher.log(f"fenêtres natives indisponibles ({exc}) : démarrage sans assistant")
            return launcher.run(ui.ConsoleReporter(), skip_update=no_update)
        return reporter.run(lambda rep: launcher.run(rep, skip_update=no_update))
    except Exception as exc:  # noqa: BLE001
        import traceback

        launcher.log("erreur fatale du lanceur :\n" + traceback.format_exc())
        ui.notify(f"PATRICK n'a pas pu démarrer : {exc}\n\nJournal : {launcher.runtime.log_dir() / 'launcher.log'}",
                  error=True)
        return 1


def _stop(*, keep_run: bool) -> int:
    """« Arrêter PATRICK ». Toute erreur est journalisée et affichée : sans console, le raccourci échouerait en silence."""
    from patrick.desktop import launcher, ui

    try:
        return _ask_and_stop(keep_run=keep_run)
    except Exception as exc:
        import traceback

        launcher.log("erreur de « Arrêter PATRICK » :\n" + traceback.format_exc())
        if sys.stdout is not None:
            raise
        ui.notify(f"PATRICK n'a pas pu être arrêté entièrement : {exc}\n\nJournal : {launcher.runtime.log_dir() / 'launcher.log'}", error=True)
        return 1


def _ask_and_stop(*, keep_run: bool) -> int:
    """Depuis le raccourci (pas de console), un run qui se calcule est d'abord signalé : l'arrêter ou le laisser finir."""
    from patrick.desktop import launcher, prefs, training, ui

    shortcut = sys.stdout is None
    if shortcut and not keep_run:
        work = training.status()
        if work["state"] == training.RUNNING:
            choice = ui.ask(f"Un run se calcule : {', '.join(work['runs'])}.\n\n"
                            "Oui : tout arrêter. Il reprendra où il en était au prochain lancement.\n"
                            "Non : fermer PATRICK et laisser ce run finir en arrière-plan.")
            if choice is None:
                return 0
            keep_run = not choice
    result = launcher.stop(stop_run=not keep_run)
    if result["stopped"] and prefs.get_bool(prefs.KEY_AUTO_UPDATE) and not result["left"]:
        launcher.start_after_close(do_update=True, do_push=False)
    message = launcher.stop_message(result)
    if shortcut:
        ui.notify(message)
    else:
        print(message)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "launch":
        return _launch(no_update=args.no_update, no_ui=args.no_ui)
    if args.command == "stop":
        return _stop(keep_run=args.keep_run)
    if args.command == "update":
        from patrick.desktop import update

        if args.after_run:
            update.request_after_run()
            print("Mise à jour demandée : elle se fera à la fin du run en cours (le worker s'arrête entre deux jobs, puis la file reprend).")
            return 0
        result = update.check() if args.check else update.apply(progress=print, stop_worker=args.now)
        if result.get("interrupted"):                   # --now, ou run en pause : il est de retour dans la file, un worker le reprend
            from patrick.desktop import launcher
            launcher.resume_queue_detached()
        print(json.dumps(result, ensure_ascii=False, indent=1) if args.check else result["message"])
        if args.pause:
            input("Appuie sur Entrée pour fermer…")
        return 0 if result.get("status", result.get("state")) != "failed" else 1
    if args.command == "relaunch":
        from patrick.desktop import launcher

        return launcher.relaunch(do_sync=args.sync, do_update=args.update, server_pid=args.server_pid, stop_worker=args.stop_worker,
                                 wait_pid=args.wait_pid)
    if args.command == "after-close":
        from patrick.desktop import launcher

        return launcher.after_close(do_update=args.update, do_push=args.push)
    if args.command == "resume-queue":
        from patrick.webapp import run_manager

        run_manager.recover_interrupted_runs(force=True)
        return 0
    if args.command == "pick-folder":
        from patrick.desktop import ui

        print(json.dumps({"folder": ui.pick_folder(args.initial)}))
        return 0
    if args.command == "shortcuts":
        from patrick.desktop import shortcuts

        return shortcuts.create()
    return 2


if __name__ == "__main__":
    sys.exit(main())
