"""`patrick storage ...` : entretien du stockage (ADR 0009). Toutes les commandes qui suppriment ou réécrivent en masse refusent de tourner
avec un worker vivant : une suppression en masse tient le verrou d'écriture et a déjà tué deux runs (incident du 27/09)."""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import typer

from patrick.core import paths, settings
from patrick.storage import cache_eviction
from patrick.sync import feature_cache_share
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.tracking import prediction_archive as archive

storage_app = typer.Typer(help="Stockage : archivage des prédictions du scan, index, statistiques, caches. Jamais avec un worker vivant.")


def _db_files(path: str) -> int:
    p = Path(path)
    return sum(f.stat().st_size for f in (p, Path(f"{path}-wal"), Path(f"{path}-shm")) if f.exists())


def _gb(n: float) -> str:
    return f"{n / 1e9:,.2f} Go".replace(",", " ").replace(".", ",")


def _n(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def _connect_idle(*, force: bool = False):
    """Connexion pour un entretien en masse : refuse si un worker est vivant ou si un job tourne."""
    conn = trackdb.connect(trackdb.default_db_path())
    busy = jobs_db.worker_is_alive(conn) or conn.execute("SELECT 1 FROM job WHERE status = 'running' LIMIT 1").fetchone()
    if busy and not force:
        conn.close()
        typer.echo("Un worker est vivant ou un job tourne : arrête-le (et `patrick serve`) avant cet entretien de la base.", err=True)
        raise typer.Exit(code=2)
    return conn


@storage_app.command(name="report")
def report_cmd() -> None:
    """Ce qui pèse : fichier de la base, lignes de prédiction par échantillon, caches, archive, cache de variables."""
    db = trackdb.default_db_path()
    conn = trackdb.connect(db)
    try:
        typer.echo(f"base : {_gb(_db_files(db))} ({db})")
        for split, n in conn.execute("SELECT split, COUNT(*) FROM prediction GROUP BY split ORDER BY 2 DESC"):
            typer.echo(f"  prédictions {split:<8} {_n(n):>14}")
        for table in ("vol_model_cache", "shap_selection_cache", "fold_metric", "trial"):
            typer.echo(f"  {table:<26} {_n(conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]):>14} lignes")
        n_text = conn.execute("SELECT COUNT(*) FROM vol_model_cache WHERE typeof(result_json) = 'text'").fetchone()[0]
        typer.echo(f"  vol_model_cache en clair (à compresser) : {_n(n_text)}")
        index_sql = "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'prediction'"
        typer.echo("  index de prédiction : " + ", ".join(r[0] for r in conn.execute(index_sql)))
    finally:
        conn.close()
    files = cache_eviction.evict_feature_cache(root=paths.feature_cache_dir(), dry_run=True)
    typer.echo(f"cache de variables : {files['files']} fichiers, {_gb(files['bytes'])} (plafond {_gb(files['cap'])})")
    arch = archive.archive_root()
    size = sum(f.stat().st_size for f in arch.glob("*.parquet")) if arch.is_dir() else 0
    typer.echo(f"archive des prédictions : {_gb(size)} ({arch})")


@storage_app.command(name="archive-predictions")
def archive_predictions_cmd(
    run: list[str] = typer.Option(None, "--run", help="Seulement ce run (répétable) ; sans option : tous les runs terminés"),  # noqa: B008
    top_k: int = typer.Option(archive.DEFAULT_TOP_K, "--top-k", help="Essais de tête gardés en base en plus du meilleur"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Compte seulement, ne modifie rien"),
    restore: list[str] = typer.Option(None, "--restore", help="Remet en base l'archive de ce run (répétable)"),  # noqa: B008
    archived_runs: bool = typer.Option(False, "--archived-runs",
                                       help="Runs archivés (cibles sorties de l'univers) : TOUTES leurs prédictions sauf `live`"),
    superseded_days: int = typer.Option(0, "--superseded-older-than",
                                        help="Runs remplacés terminés depuis plus de N jours : seul le meilleur essai garde ses prédictions de scan"),
) -> None:
    """Archive en Parquet puis retire de la base les prédictions de scan des essais hors tête (le meilleur et le top-K restent).
    `--archived-runs` (A49) : pour les runs archivés, toutes les prédictions sauf `live` ; champions et ombres jamais touchés."""
    conn = _connect_idle()
    try:
        if restore:
            for run_id in restore:
                typer.echo(f"{run_id} : {_n(archive.restore_run(conn, run_id))} lignes remises en base")
            return
        run_ids = list(run) if run else archive.finished_run_ids(conn)
        totals = {"rows": 0, "deleted": 0, "bytes": 0}

        def show(result: dict) -> None:
            for key in totals:
                totals[key] += result[key]
            if result["rows"]:
                suffix = "à archiver" if dry_run else f"-> {_gb(result['bytes'])}"
                typer.echo(f"{result['run_id']} : {_n(result['rows'])} lignes de {result['trials']} essais {suffix}")

        if archived_runs:
            run_ids = list(run) if run else archive.archived_run_ids(conn)
            for run_id in run_ids:
                show(archive.archive_archived_run(conn, run_id, dry_run=dry_run))
        elif superseded_days > 0:
            run_ids = list(run) if run else archive.superseded_run_ids(conn, superseded_days)
            archive.archive_runs(conn, run_ids, top_k=0, dry_run=dry_run, progress=show)
        else:
            archive.archive_runs(conn, run_ids, top_k=top_k, dry_run=dry_run, progress=show)
        verb = "à archiver" if dry_run else "archivées"
        typer.echo(f"{len(run_ids)} runs examinés : {_n(totals['rows'])} lignes {verb}, {_n(totals['deleted'])} supprimées de la base, "
                   f"{_gb(totals['bytes'])} d'archive. L'espace libéré n'est rendu au disque que par `patrick storage vacuum`.")
    finally:
        conn.close()


@storage_app.command(name="reindex")
def reindex_cmd() -> None:
    """Supprime `idx_pred_path`, remplace `idx_pred_split` par un index partiel sur les prédictions `live`. À lancer APRÈS l'archivage."""
    conn = _connect_idle()
    try:
        for line in archive.reindex_predictions(conn):
            typer.echo(line)
    finally:
        conn.close()


@storage_app.command(name="analyze")
def analyze_cmd(limit: int = typer.Option(1000, "--limit", help="Lignes examinées par index (PRAGMA analysis_limit)")) -> None:
    """Statistiques du planificateur SQLite (`sqlite_stat1`, absent jusqu'ici) : ANALYZE borné, puis `PRAGMA optimize`."""
    conn = _connect_idle()
    try:
        archive.optimize_planner(conn, limit)
        conn.execute("PRAGMA optimize")
        typer.echo(f"sqlite_stat1 : {conn.execute('SELECT COUNT(*) FROM sqlite_stat1').fetchone()[0]} lignes")
    finally:
        conn.close()


@storage_app.command(name="verify-backup")
def verify_backup_cmd(full: bool = typer.Option(False, "--full", help="Ajoute PRAGMA quick_check (relit tout le fichier : plusieurs minutes)")) -> None:
    """Vérifie que la sauvegarde la plus récente se restaure (A29) : lecture seule absolue, schéma, tables clés comparées à la base vivante,
    dernières prédictions relues. Sans danger avec un worker vivant (rien n'est écrit). Code de sortie 1 si un contrôle échoue."""
    from patrick.tracking import backup_verify
    from patrick.tracking import db as trackdb

    path = backup_verify.latest_backup()
    if path is None:
        typer.echo("[BACKUP] aucune sauvegarde complète trouvée.")
        raise typer.Exit(code=1)
    live = trackdb.connect()
    try:
        report = backup_verify.verify(path, live, full=full)
    finally:
        live.close()
    for c in report["checks"]:
        typer.echo(f"  {'OK ' if c['ok'] else 'KO '} {c['name']:<20} {c['detail']}")
    typer.echo(f"[BACKUP] {path.name} : {'restaurable' if report['ok'] else 'PROBLÈME'}")
    if not report["ok"]:
        raise typer.Exit(code=1)


@storage_app.command(name="compress-caches")
def compress_caches_cmd(limit: int = typer.Option(0, "--limit", help="Nombre maximal d'entrées à compresser (0 : toutes)")) -> None:
    """Compresse (zlib, sans perte) les entrées en clair de `vol_model_cache` (~26 Go sur 31 : environ 2,3 fois plus petit)."""
    conn = _connect_idle()
    try:
        def show(done: int, saved: int) -> None:
            if done % 5000 < 500:
                typer.echo(f"  {_n(done)} entrées, {_gb(saved)} gagnés")

        result = cache_eviction.recompress_vol_cache(conn, limit_rows=limit or None, progress=show)
        typer.echo(f"{_n(result['recompressed'])} entrées compressées, {_gb(result['bytes_saved'])} gagnés.")
    finally:
        conn.close()


@storage_app.command(name="evict")
def evict_cmd(
    feature_cache_gb: float = typer.Option(None, "--feature-cache-gb", help="Plafond du cache de variables (défaut : réglage ou 150 Go)"),
    db_days: int = typer.Option(0, "--db-days", help="Supprime les entrées de cache de la base plus vieilles que N jours (0 : aucune)"),
    vol_cache_days: int = typer.Option(None, "--vol-cache-days", help="Ne garde dans le cache de volatilité que les snapshots des N derniers jours "
                                       "(0 : aucune éviction ; défaut du réglage `vol_cache_keep_days` : 3)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Compte seulement"),
) -> None:
    """Éviction : cache de variables (les moins récemment lus d'abord) et, si demandé, entrées anciennes des caches de la base."""
    cap = None if feature_cache_gb is None else int(feature_cache_gb * 1e9)
    result = cache_eviction.evict_feature_cache(cap, dry_run=dry_run)
    typer.echo(f"cache de variables : {_gb(result['bytes'])} -> retire {result['removed_files']} fichiers ({_gb(result['removed_bytes'])}), "
               f"plafond {_gb(result['cap'])}")
    if db_days:
        conn = _connect_idle()
        try:
            for table, n in cache_eviction.prune_db_caches(conn, db_days, dry_run=dry_run).items():
                typer.echo(f"{table} : {_n(n)} entrées de plus de {db_days} jours")
        finally:
            conn.close()
    if vol_cache_days is not None:
        conn = _connect_idle()
        try:
            n = cache_eviction.evict_vol_cache(conn, vol_cache_days, dry_run=dry_run)
            typer.echo(f"vol_model_cache : {_n(n)} entrées de snapshots de plus de {vol_cache_days} jours")
        finally:
            conn.close()


@storage_app.command(name="share-feature-cache")
def share_feature_cache_cmd(
    to: str = typer.Option(None, "--to", help="Dossier de la réserve partagée (ex. un dossier d'un Google Drive vu par les deux PC)"),
    off: bool = typer.Option(False, "--off", help="Désactive la réserve de ce PC (rien n'est supprimé dans le dossier partagé)"),
    max_gb: float = typer.Option(None, "--max-gb", help="Plafond de la réserve en Go, enregistré (défaut : réglage feature_cache_shared_max_gb, sinon 150)"),
    min_free_gb: float = typer.Option(20.0, "--min-free-gb", help="Espace libre minimal du disque de la réserve : la copie attend, puis s'arrête sous ce seuil"),
    seed: bool = typer.Option(True, "--seed/--no-seed", help="Copie aussi le cache local existant, les fichiers récents d'abord"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Compte seulement : ne règle rien, ne copie rien"),
) -> None:
    """Réserve partagée du cache de variables entre deux PC (ADR 0021) : règle le dossier de ce PC, puis y copie le cache local.

    Les runs continuent de lire le cache LOCAL ; la réserve ne sert qu'aux défauts de cache et ne reçoit que du neuf. Reprenable : relancer
    la même commande continue où elle s'est arrêtée. À lancer dans ta propre fenêtre PowerShell (la première copie dure des heures)."""
    if off:
        settings.save({paths.KEY_FEATURE_CACHE_SHARED: None})
        typer.echo("Réserve partagée désactivée sur ce PC. Le dossier partagé n'a pas été touché.")
        return
    if not to:
        typer.echo("Indique --to <dossier> (ou --off pour désactiver).")
        raise typer.Exit(code=1)
    shared, local = Path(to).resolve(), paths.feature_cache_dir().resolve()
    if shared == local or local in shared.parents or shared in local.parents:
        typer.echo("Refusé : la réserve partagée ne peut être ni le cache local ni un de ses dossiers.")
        raise typer.Exit(code=1)
    if max_gb is not None and not dry_run:
        settings.save({feature_cache_share.KEY_MAX_GB: max_gb})
    cap = int(max_gb * 1e9) if max_gb is not None else feature_cache_share.max_bytes()
    if not dry_run:
        try:
            shared.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            typer.echo(f"Refusé : dossier inaccessible ({exc}).")
            raise typer.Exit(code=1) from exc
        settings.save({paths.KEY_FEATURE_CACHE_SHARED: str(shared)})
        typer.echo(f"Réserve partagée de ce PC : {shared} (plafond {_gb(cap)}).")
    if not seed or not local.is_dir():
        return
    waits = {"n": 0}

    def on_wait(why: str, waited: float) -> None:      # une ligne à la première attente, puis toutes les 5 minutes
        if waits["n"] % 10 == 0:
            what = {"indisponible": "le disque de la réserve ne répond pas (Google Drive est-il lancé ?)", "memoire": "la mémoire de l'ordinateur est presque saturée",
                    "espace": "pas assez d'espace libre sur le disque de la réserve"}.get(why, why)
            typer.echo(f"  ... en attente ({int(waited // 60)} min) : {what} ; reprise automatique.")
        waits["n"] += 1

    result = feature_cache_share.seed(local, shared, max_bytes=cap, min_free_bytes=int(min_free_gb * 1e9), dry_run=dry_run,
                                      progress=lambda n, b: typer.echo(f"  ... {_n(n)} fichiers, {_gb(b)}"), on_wait=on_wait)
    typer.echo(f"{'À copier' if dry_run else 'Copié'} : {_n(result['copied_files'])} fichier(s), {_gb(result['copied_bytes'])} ; "
               f"déjà présents : {_n(result['skipped_files'])} ; réserve : {_gb(result['shared_bytes'])} sur {_gb(cap)}.")
    if result["stopped"] == "plafond":
        typer.echo("Arrêt : le plafond de la réserve est atteint (les fichiers les plus anciens du cache local n'y sont pas).")
    elif result["stopped"] == "indisponible":
        typer.echo("Arrêt : le disque de la réserve ne répond pas. Google Drive est-il lancé et connecté (menu Démarrer, Google Drive ; attends que "
                   "le lecteur réapparaisse dans l'Explorateur) ? Puis relance la même commande : elle reprend où elle s'est arrêtée.")
        raise typer.Exit(code=1)
    elif result["stopped"] == "memoire":
        typer.echo("Arrêt : la mémoire de l'ordinateur est presque saturée. Cherche l'application qui en tient le plus (Gestionnaire des tâches, "
                   "colonne Mémoire) ; si c'est l'interface de Google Drive (msedgewebview2), quitte Drive puis rouvre-le sans ouvrir sa "
                   "fenêtre d'activité. Puis relance la même commande : elle reprend où elle s'est arrêtée.")
        raise typer.Exit(code=1)
    elif result["stopped"] == "espace":
        typer.echo("Arrêt : pas assez d'espace libre sur le disque de la réserve. Attends que Google Drive ait fini d'envoyer, "
                   "puis relance la même commande : elle reprend où elle s'est arrêtée.")
        raise typer.Exit(code=1)


@storage_app.command(name="offsite")
def offsite_cmd(
    to: str = typer.Option(..., "--to", help="Dossier de destination (Drive, clé USB...)"),
    keep: int = typer.Option(3, "--keep", help="Nombre de copies gardées dans ce dossier"),
) -> None:
    """Copie hors site chiffrée de la base (FO30) : instantané, compression (zstd sous Python 3.14, sinon gzip), AES-256-GCM.

    Phrase secrète : variable d'environnement PATRICK_BACKUP_PASSPHRASE (12 caractères au moins), jamais sur la ligne de commande."""
    from patrick.storage import offsite
    from patrick.tracking import db as trackdb

    try:
        out = offsite.make_offsite_copy(trackdb.default_db_path(), to, keep=keep)
    except offsite.OffsiteError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from None
    typer.echo(f"Copie chiffrée : {out['path']} ({out['compression']}, {_gb(out['db'])} -> {_gb(out['encrypted'])}), {out['kept']} gardée(s).")


@storage_app.command(name="offsite-restore")
def offsite_restore_cmd(
    source: str = typer.Argument(..., help="Fichier patrick-*.db.*.enc"),
    out: str = typer.Option(..., "--out", help="Base à créer (jamais la base en service)"),
) -> None:
    """Déchiffre une copie hors site vers un fichier neuf et vérifie son intégrité (PATRICK_BACKUP_PASSPHRASE)."""
    from patrick.storage import offsite

    try:
        done = offsite.restore_offsite_copy(source, out)
    except offsite.OffsiteError as exc:
        typer.echo(f"Refusé : {exc}")
        raise typer.Exit(code=1) from None
    typer.echo(f"Base restaurée : {done['path']} ({_gb(done['size'])}), intégrité {done['integrity']}.")


@storage_app.command(name="repair-store-index")
def repair_store_index_cmd(dry_run: bool = typer.Option(False, "--dry-run", help="Lit et compte seulement, n'écrit rien")) -> None:
    """Redonne leur ligne dans `_index.json` aux fichiers de cours qui l'ont perdue (deux programmes enregistraient en même temps, avant le
    13/12/2026). Relit chaque fichier sans ligne : compter quatre fichiers par seconde. L'index d'avant est copié à côté."""
    from patrick.data.store import DataStore
    from patrick.storage import store_index

    if not dry_run:
        _connect_idle().close()

    def show(done: int, total: int) -> None:
        if done % 500 == 0:
            typer.echo(f"  {_n(done)} / {_n(total)} fichiers relus")

    out = store_index.repair(DataStore(), dry_run=dry_run, progress=show)
    n = len(out.added)
    verb = "à réinscrire" if dry_run else "réinscrite" if n < 2 else "réinscrites"
    typer.echo(f"{_n(out.files)} fichiers de cours, lignes perdues : {_n(n)} {verb}.")
    if out.before_last:
        typer.echo(f"  dont {len(out.before_last)} plus récentes que la dernière ligne de leur clé, placées juste avant elle.")
    for label, ids in (("illisibles (coupés), laissés sans ligne", out.unreadable), ("sans clé correspondante dans l'index", out.unknown_key)):
        if ids:
            typer.echo(f"  {label} : {len(ids)}\n    " + "\n    ".join(ids))
    if out.backup:
        typer.echo(f"index d'avant : {out.backup}")


def _read_only_db() -> sqlite3.Connection:
    return sqlite3.connect(Path(trackdb.default_db_path()).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


def _show_files(done: int, total: int) -> None:
    if done % 5000 == 0:
        typer.echo(f"  {_n(done)} / {_n(total)} fichiers")


def _show_removed(out) -> None:
    typer.echo(f"Supprimé : {_n(out.removed)} fichiers, {_gb(out.bytes)}.")
    if out.failed:
        typer.echo(f"  {_n(len(out.failed))} tenus par un autre programme : ils partiront au passage suivant.")


def _why_not_now(*, in_nightly: bool) -> str | None:
    """Ce qui interdit de supprimer des cours à cet instant. `in_nightly` : l'appel vient de la tâche de nuit, dont les étapes se suivent."""
    from patrick.desktop import runtime

    conn = trackdb.connect(trackdb.default_db_path())
    try:
        busy = jobs_db.worker_is_alive(conn) or conn.execute("SELECT 1 FROM job WHERE status = 'running' LIMIT 1").fetchone()
    finally:
        conn.close()
    if busy or runtime.worker_running():
        return "un worker est vivant ou un job tourne"
    if not in_nightly and runtime.nightly_running():
        return "la tâche de nuit (Patrick-Nightly) tourne"
    return "un partage entre les deux PC est en cours" if runtime.sync_running() else None


@storage_app.command(name="prune-prices")
def prune_prices_cmd(
    apply: bool = typer.Option(False, "--apply", help="Supprime vraiment ; sans cette option, la commande montre et n'écrit rien"),
    keep_days: int = typer.Option(None, "--keep-days", help="Garde toutes les versions des N derniers jours (défaut et minimum : 11)"),
    nightly: bool = typer.Option(None, "--nightly/--no-nightly", help="Réglage de ce PC : la tâche de nuit applique la règle (éteint par défaut)"),
    auto: bool = typer.Option(False, "--auto", help="Appel de la tâche de nuit : ne fait rien si le réglage est éteint ou si un worker travaille"),
) -> None:
    """Versions de l'historique des cours dont plus rien n'a besoin (ADR 0041). Montre ce qui partirait et la place gagnée ; supprime
    seulement avec `--apply`, sans worker, hors de la tâche de nuit et hors d'un partage."""
    from patrick.data.store import DataStore
    from patrick.storage import price_history
    from patrick.sync import core as sync

    if nightly is not None:
        settings.save({price_history.KEY_NIGHTLY: nightly or None})
        typer.echo(f"Purge de nuit {'allumée' if nightly else 'éteinte'} sur ce PC.")
        return
    if auto and not price_history.nightly_enabled():
        typer.echo("Purge de nuit éteinte sur ce PC : rien à faire (`patrick storage prune-prices --nightly` pour l'allumer).")
        return
    days = price_history.KEEP_DAYS if keep_days is None else keep_days
    store, conn = DataStore(), _read_only_db()
    try:
        try:
            plan = price_history.plan(store, conn, keep_days=days)
        except ValueError as exc:
            typer.echo(f"Refusé : {exc}.", err=True)
            raise typer.Exit(code=1) from None
        kept_n, kept_size = plan.kept_total
        typer.echo(f"Historique des cours : {store.root}")
        typer.echo(f"À garder : {_n(kept_n)} versions, {_gb(kept_size)}")
        for reason, (n, size) in plan.kept.items():
            typer.echo(f"  {reason:<42} {_n(n):>9} {_gb(size):>12}")
        if plan.unlisted[0]:
            typer.echo(f"  {'sans ligne dans l index, jamais touchées':<42} {_n(plan.unlisted[0]):>9} {_gb(plan.unlisted[1]):>12}")
        typer.echo(f"À retirer : {_n(len(plan.drop))} versions, {_gb(plan.drop_bytes)}")
        if not (apply or auto):
            typer.echo("Rien n'a été supprimé. Pour le faire : la même commande avec --apply.")
            return
        why = _why_not_now(in_nightly=auto)
        if why:
            typer.echo(f"Rien n'a été supprimé : {why}.", err=not auto)
            raise typer.Exit(code=0 if auto else 2)

        try:
            out = price_history.apply(store, conn, keep_days=days, progress=_show_files)
        except sync.SyncError as exc:
            typer.echo(f"Rien n'a été supprimé : {exc}.", err=not auto)
            raise typer.Exit(code=0 if auto else 2) from None
    finally:
        conn.close()
    _show_removed(out)
    typer.echo(f"  libre sur ce disque : {_gb(shutil.disk_usage(store.root).free)}")
    if out.backup:
        typer.echo(f"  index d'avant : {out.backup}")


@storage_app.command(name="prune-share")
def prune_share_cmd(
    apply: bool = typer.Option(False, "--apply", help="Supprime vraiment ; sans cette option, la commande montre et n'écrit rien"),
    folder: str = typer.Option(None, "--folder", help="Dossier partagé (défaut : celui de `patrick sync setup`)"),
) -> None:
    """Cours du dossier partagé dont plus aucun run n'a besoin (ADR 0041). Montre, et supprime seulement avec `--apply`, une fois les deux PC à
    jour et une publication complète faite avec cette version. Sur Google Drive, les fichiers vont à la corbeille du Drive."""
    from patrick.sync import core as sync
    from patrick.sync import price_share

    folder = folder or sync.configured_folder()
    if not folder:
        typer.echo("Aucun dossier de partage : indique --folder, ou lance d'abord `patrick sync setup --folder <dossier>`.", err=True)
        raise typer.Exit(code=1)
    conn = _read_only_db()
    try:
        plan = price_share.plan(folder, conn)
        typer.echo(f"Cours du dossier partagé : {folder}")
        typer.echo(f"  présents  : {_n(plan.files)} fichiers, {_gb(plan.bytes)}")
        typer.echo(f"  à garder  : {_n(plan.files - len(plan.drop))} fichiers, {_gb(plan.bytes - plan.drop_bytes)}")
        typer.echo(f"  à retirer : {_n(len(plan.drop))} fichiers, {_gb(plan.drop_bytes)}")
        if not apply:
            if plan.announced:
                typer.echo("Avant de supprimer : mettre les deux PC à jour, puis faire une publication complète (`patrick sync push`).")
            typer.echo("Rien n'a été supprimé. Pour le faire : la même commande avec --apply.")
            return
        why = _why_not_now(in_nightly=False)
        if why:
            typer.echo(f"Rien n'a été supprimé : {why}.", err=True)
            raise typer.Exit(code=2)
        _show_removed(price_share.apply(folder, conn, progress=_show_files))
    except sync.SyncError as exc:
        typer.echo(f"Refusé : {exc}", err=True)
        raise typer.Exit(code=1) from None
    finally:
        conn.close()


@storage_app.command(name="vacuum")
def vacuum_cmd(yes: bool = typer.Option(False, "--yes", help="Confirme (réécrit tout le fichier ; arrêter aussi `patrick serve`)")) -> None:
    """Rend l'espace libéré au disque (VACUUM). Réécrit toute la base : demande autant d'espace libre que son poids."""
    db = trackdb.default_db_path()
    size = _db_files(db)
    free = shutil.disk_usage(Path(db).parent).free
    if free < size * 1.1:
        typer.echo(f"Espace libre insuffisant : {_gb(free)} pour une base de {_gb(size)} (il en faut {_gb(size * 1.1)}).", err=True)
        raise typer.Exit(code=1)
    if not yes:
        typer.echo(f"VACUUM réécrit {_gb(size)} et bloque la base le temps qu'il dure. Relance avec --yes (worker et `patrick serve` arrêtés).")
        raise typer.Exit(code=0)
    conn = _connect_idle()
    try:
        conn.execute("VACUUM")
        # En mode WAL, VACUUM écrit d'abord la nouvelle base dans le journal : sans cette troncature, la taille lue juste après
        # compte encore le journal (44 Go affichés le 29/10 pour une base qui n'en faisait plus que 13).
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    typer.echo(f"base après VACUUM : {_gb(_db_files(db))} (avant : {_gb(size)})")
