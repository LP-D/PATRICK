"""Phase 6 -- point d'entrée CLI pour la sauvegarde périodique de la base
SQLite de suivi (`patrick.db`).

La logique de sauvegarde elle-même (choix de la méthode, gestion du mode
WAL) vit dans `patrick.tracking.backup` -- testée par
`tests/repo/test_backup_db.py` sur des bases légères sous `tmp_path`, jamais sur
le fichier réel. Ce script n'est qu'un habillage CLI/logging autour de
`backup_database()`, destiné à être invoqué directement par le
Planificateur de tâches Windows (voir `schtasks_daily_dbbackup.ps1` pour la
commande de planification, documentée mais non exécutée par l'agent qui
l'a écrite).

Usage :
    python scripts/backup_db.py
    python scripts/backup_db.py --backup-dir D:\\backups\\patrick
    python scripts/backup_db.py --log-file %USERPROFILE%\\.patrick\\logs\\backup.log

`--log-file` existe car le Planificateur de tâches Windows ne capture pas
la sortie standard d'une tâche par défaut (même remarque déjà faite pour
`daily_predict.py` sur la branche `feature/scheduled-inference`) -- sans
ça, un échec silencieux ne laisserait aucune trace exploitable.
"""
from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import sys
import time

from patrick.core import paths
from patrick.storage import irreplaceable
from patrick.system.keep_awake import keep_awake
from patrick.system.logfiles import rotate_if_large
from patrick.tracking.backup import (
    DEFAULT_KEEP_COUNT,
    DEFAULT_RETENTION_DAYS,
    backup_database,
)

logger = logging.getLogger("patrick.scripts.backup_db")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", default=None,
        help="Chemin de la base a sauvegarder (defaut : $PATRICK_DB_PATH, sinon patrick.db du dossier maison).",
    )
    parser.add_argument(
        "--backup-dir", default=None,
        help="Dossier de destination des sauvegardes (defaut : le dossier backups de la racine de donnees, "
             "voir `patrick data status`).",
    )
    parser.add_argument(
        "--pages", type=int, default=-1,
        help="Pages copiees par lot par sqlite3.Connection.backup() (defaut : -1 = tout en un seul pas ; "
             "par lots, la copie d'une grosse base repart de zero a chaque ecriture et ne finit pas).",
    )
    parser.add_argument(
        "--sleep", type=float, default=0.0,
        help="Pause en secondes entre deux lots quand la source est occupee (defaut : 0, sans effet avec --pages -1).",
    )
    parser.add_argument(
        "--log-file", default=None,
        help="Fichier de log en plus de stdout (recommande sous le Planificateur de taches Windows).",
    )
    parser.add_argument(
        "--retention-days", type=int, default=DEFAULT_RETENTION_DAYS,
        help="Purge apres la sauvegarde les fichiers de --backup-dir plus vieux que N jours "
             f"(0 pour desactiver la purge, defaut : {DEFAULT_RETENTION_DAYS}).",
    )
    parser.add_argument(
        "--keep", type=int, default=DEFAULT_KEEP_COUNT,
        help="Nombre de sauvegardes completes conservees apres celle-ci (0 pour desactiver le plafond, "
             f"defaut : {DEFAULT_KEEP_COUNT}).",
    )
    args = parser.parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if args.log_file:
        os.makedirs(os.path.dirname(args.log_file) or ".", exist_ok=True)
        rotate_if_large(args.log_file)
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=handlers,
        force=True,
    )

    # Avant la base, et quoi qu'il lui arrive : ce qui ne se rachete pas et n'est pas dans la base (quelques Mo, seulement le nouveau).
    try:
        for name, state in irreplaceable.protect().items():
            logger.info("Copie de %s : %d fichier(s), %d a jour", name, state["files"], state["ok"])
            if state["shorter"]:
                logger.warning("%s : %d fichier(s) plus court(s) que leur copie, la copie est gardee", name, state["shorter"])
    except (OSError, paths.DataRootUnavailable):
        logger.exception("Copie de ce qui ne se rachete pas : echec")

    t0 = time.perf_counter()
    try:
        # La copie de la vraie base dure 40 à 70 min : une mise en veille pour inactivité au milieu la laisse inachevée (`.part` de
        # dizaines de Go). N'empêche ni l'écran de s'éteindre, ni la fermeture du capot, ni un arrêt demandé.
        with keep_awake():
            dest_path = backup_database(
                args.source, args.backup_dir, pages=args.pages, sleep_s=args.sleep,
                retention_days=args.retention_days, keep=args.keep,
            )
    except FileNotFoundError as exc:
        logger.error("Sauvegarde annulee : %s", exc)
        return 1
    except sqlite3.Error:
        # sqlite3.OperationalError (base verrouillee, disque plein, etc.) et
        # les autres sqlite3.Error pendant Connection.backup() -- log complet
        # (traceback) pour rester exploitable dans --log-file, seule trace
        # disponible sous le Planificateur de taches Windows (cf. docstring
        # du module). backup_database() a deja nettoye le fichier de
        # destination partiel avant de relever.
        logger.exception("Sauvegarde annulee : erreur SQLite pendant la copie")
        return 1

    dt = time.perf_counter() - t0
    size_mb = os.path.getsize(dest_path) / (1024 * 1024)
    logger.info("Sauvegarde terminee : %s (%.1f Mo, %.1fs)", dest_path, size_mb, dt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
