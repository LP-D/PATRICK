"""Chaînes FR/EN de la page Réglages (`/reglages`). Fusionnées dans `i18n.STRINGS` ; `SETTINGS_JS_KEYS` complète
`i18n.js_strings` (clés lues par `reglages.js` via `window.I18N`)."""
from __future__ import annotations


def _s(fr: str, en: str) -> dict[str, str]:
    return {"fr": fr, "en": en}


SETTINGS_STRINGS: dict[str, dict[str, str]] = {
    "nav_settings": _s("Réglages", "Settings"),
    "app_title": _s("Réglages", "Settings"),
    "app_subtitle": _s("Dossier partagé entre tes PC, mises à jour, fenêtre, performances et sauvegardes.",
                       "Folder shared between your PCs, updates, window, performance and backups."),
    "app_open": _s("Ouvrir", "Open"),
    "app_saved": _s("Enregistré.", "Saved."),
    "app_error": _s("Erreur : {error}", "Error: {error}"),

    # --- partage entre PC
    "app_share_title": _s("Partage entre PC", "Sharing between PCs"),
    "app_share_intro": _s(
        "Un dossier synchronisé (OneDrive, disque réseau…) permet à tes PC d'échanger leurs résultats. "
        "Rien n'est jamais écrasé : les résultats de chaque PC s'additionnent.",
        "A synced folder (OneDrive, network drive…) lets your PCs exchange their results. "
        "Nothing is ever overwritten: each PC's results are added together."),
    "app_share_none": _s("Aucun dossier partagé : ce PC travaille seul.", "No shared folder: this PC works alone."),
    "app_share_current": _s("Dossier partagé : {folder}", "Shared folder: {folder}"),
    "app_share_folder_label": _s("Dossier partagé", "Shared folder"),
    "app_share_browse": _s("Parcourir…", "Browse…"),
    "app_share_save": _s("Enregistrer le dossier", "Save folder"),
    "app_share_clear": _s("Ne plus partager (ce PC seul)", "Stop sharing (this PC only)"),
    "app_share_wealth_hint": _s(
        "Le patrimoine (comptes, mouvements) est fusionné entre les PC, sans PC de référence : une modification faite sur l'un "
        "arrive sur les autres au prochain échange ; si deux PC modifient la même ligne, la modification la plus récente l'emporte. "
        "Choisis donc un dossier privé.",
        "Wealth data (accounts, movements) is merged between the PCs, with no reference PC: a change made on one reaches the "
        "others at the next exchange; if two PCs change the same row, the most recent change wins. Pick a private folder."),
    "app_share_schedule": _s("Publier ce PC automatiquement toutes les heures (tâche planifiée Windows)",
                             "Publish this PC automatically every hour (Windows scheduled task)"),
    "app_share_auto_title": _s("Au démarrage et à la fermeture", "At startup and on exit"),
    "app_share_sync_start": _s("Fusionner les résultats des autres PC au démarrage",
                               "Merge the other PCs' results at startup"),
    "app_share_sync_close": _s("Publier ce PC à la fermeture", "Publish this PC on exit"),
    "app_notify_night": _s("Notification Windows en fin de nuit s'il y a quelque chose à signaler (nuit en échec, champions remplacés, fonds arrêtés)", "Windows notification at the end of the night when there is something to report (failed night, replaced champions, halted funds)"),
    "app_share_sync_now": _s("Synchroniser maintenant", "Sync now"),
    "app_share_clear_label": _s("Ne plus partager", "Stop sharing"),
    "app_share_sync_now_label": _s("Synchroniser", "Sync"),
    "app_update_apply_label": _s("Mettre à jour", "Update"),
    "app_share_sync_now_hint": _s("PATRICK se ferme un instant, fusionne le dossier partagé puis se rouvre.",
                                  "PATRICK closes for a moment, merges the shared folder, then reopens."),
    "app_share_open": _s("Ouvrir le dossier", "Open folder"),
    "app_inspect_share": _s("Partage PATRICK trouvé : {runs} run(s), publié le {date}.",
                            "PATRICK share found: {runs} run(s), published on {date}."),
    "app_inspect_empty": _s("Dossier vide : ce PC sera le premier à publier.",
                            "Empty folder: this PC will be the first to publish."),
    "app_inspect_create": _s("Ce dossier sera créé.", "This folder will be created."),
    "app_inspect_readonly": _s("PATRICK ne peut pas écrire dans ce dossier.", "PATRICK cannot write to this folder."),
    "app_inspect_missing": _s("Dossier introuvable (le dossier parent doit exister).",
                              "Folder not found (its parent folder must exist)."),
    "app_inspect_other": _s("Ce dossier contient d'autres fichiers : PATRICK y ajoutera les siens.",
                            "This folder contains other files: PATRICK will add its own."),
    "app_status_title": _s("État de la synchronisation", "Sync status"),
    "app_status_loading": _s("Calcul en cours…", "Computing…"),
    "app_status_local": _s("Ce PC : {n} run(s)", "This PC: {n} run(s)"),
    "app_status_remote": _s("Partage : {n} run(s), publié le {date}", "Share: {n} run(s), published on {date}"),
    "app_status_remote_empty": _s("Partage : vide", "Share: empty"),
    "app_status_remote_missing": _s("Partage : introuvable (Google Drive est-il lancé ?)", "Share: not found (is Google Drive running?)"),

    # --- échange par lots et publication complète (fragment `_share_exchange.html`, ADR 0047)
    "app_xchg_title": _s("Échange avec les autres PC", "Exchange with the other PCs"),
    "app_xchg_sent": _s("Dernier envoi", "Last send"),
    "app_xchg_sent_sub": _s("lot n° {number} · {runs} run(s) · {at}", "batch #{number} · {runs} run(s) · {at}"),
    "app_xchg_sent_none": _s("aucun lot envoyé par ce PC", "no batch sent by this PC yet"),
    "app_xchg_off": _s("coupé", "off"),
    "app_xchg_off_sub": _s("échange par lots coupé sur ce PC", "batch exchange off on this PC"),
    "app_xchg_waiting": _s("Runs en attente", "Runs waiting"),
    "app_xchg_waiting_oldest": _s("le plus ancien fini le {at}", "the oldest finished on {at}"),
    "app_xchg_waiting_none": _s("tout est parti", "everything has left"),
    "app_xchg_waiting_unknown": _s("connu après le premier passage", "known after the first pass"),
    "app_xchg_received": _s("Lots reçus", "Batches received"),
    "app_xchg_received_sub": _s("dernier {ago}, de {pc}", "latest {ago}, from {pc}"),
    "app_xchg_received_none": _s("aucun pour l'instant", "none yet"),
    "app_xchg_pending": _s("{n} champion(s) (attend son|attendent leur) run ou modèle", "{n} champion(s) (waits for its|wait for their) run or model"),
    "app_xchg_full": _s("Publication complète", "Full publication"),
    "app_xchg_full_daily": _s("au plus une par jour", "at most one a day"),
    "app_xchg_full_every": _s("au plus une toutes les {n} heure(s)", "at most one every {n} hour(s)"),
    "app_xchg_full_anytime": _s("dès qu'il y a du neuf", "as soon as there is something new"),
    "app_xchg_full_light": _s("allègement : une par mois, prochaine le {at}", "lightened: one a month, next on {at}"),
    "app_xchg_full_light_due": _s("allègement : une par mois, due au prochain passage", "lightened: one a month, due at the next pass"),
    "app_xchg_full_blocked_packets_off": _s("allègement demandé, sans effet : échange par lots coupé",
                                            "lightening requested, no effect: batch exchange off"),
    "app_xchg_full_blocked_wealth_not_merged": _s("allègement demandé, sans effet : patrimoine pas encore fusionné",
                                                  "lightening requested, no effect: wealth not merged yet"),
    "app_xchg_now": _s("à l'instant", "just now"),
    "app_xchg_ago_min": _s("il y a {n} min", "{n} min ago"),
    "app_xchg_ago_h": _s("il y a {n} h", "{n} h ago"),
    "app_xchg_ago_d": _s("il y a {n} jour(s)", "{n} day(s) ago"),
    "app_xchg_since": _s("depuis le {at}", "since {at}"),
    "app_xchg_code_share_missing": _s("Dossier partagé introuvable : Google Drive est-il lancé ? Rien n'est perdu, tout part à son retour.",
                                      "Shared folder not found: is Google Drive running? Nothing is lost; everything leaves once it is back."),
    "app_xchg_code_training": _s("Un entraînement est en cours : la publication complète attend sa fin, les lots partent quand même.",
                                 "A training is running: the full publication waits for its end, batches still leave."),
    "app_xchg_code_not_merged": _s("Publication de l'autre PC pas encore fusionnée : elle le sera au prochain lancement de PATRICK.",
                                   "The other PC's publication is not merged yet: it will be at the next PATRICK launch."),
    "app_xchg_code_busy": _s("Une autre synchronisation tournait sur ce PC : nouvel essai au passage suivant.",
                             "Another sync was running on this PC: new try at the next pass."),
    "app_xchg_recent": _s("Derniers lots reçus", "Latest batches received"),
    "app_xchg_col_pc": _s("PC", "PC"),
    "app_xchg_col_lot": _s("Lot", "Batch"),
    "app_xchg_col_runs": _s("Runs", "Runs"),
    "app_xchg_col_champions": _s("Champions", "Champions"),
    "app_xchg_col_received": _s("Reçu", "Received"),
    "app_xchg_last_pass": _s("Dernier passage : {ago} ({kind}).", "Last pass: {ago} ({kind})."),
    "app_xchg_kind_push": _s("tâche horaire ou fermeture", "hourly task or exit"),
    "app_xchg_kind_pull": _s("lancement", "launch"),
    "app_xchg_kind_all": _s("à la main", "manual"),
    "app_xchg_no_pass": _s("Aucun passage noté depuis la mise à jour.", "No pass recorded since the update."),
    "app_xchg_error": _s("Base illisible pour l'instant : {error}", "Database unreadable for now: {error}"),
    "app_status_last": _s("Dernier échange : {date}", "Last exchange: {date}"),
    "app_status_never": _s("jamais", "never"),
    "app_status_todo": _s("À faire : {todo}", "To do: {todo}"),
    "app_status_uptodate": _s("rien, tout est à jour", "nothing, everything is up to date"),
    "app_status_pull": _s("fusionner le partage", "merge the share"),
    "app_status_push": _s("publier ce PC", "publish this PC"),
    "app_status_disk": _s("Disque : {free} Go libres (base locale : {db} Go).", "Disk: {free} GB free (local database: {db} GB)."),
    "app_status_disk_low": _s("Disque presque plein : {free} Go libres seulement (base locale : {db} Go). La synchronisation et les runs risquent d'échouer : libère de la place (caches de variables, anciennes sauvegardes).",
                              "Disk almost full: only {free} GB free (local database: {db} GB). Sync and runs may fail: free some space (feature caches, old backups)."),
    "app_status_data_disk": _s("Données : {path}, {free} Go libres.", "Data: {path}, {free} GB free."),
    "app_status_data_low": _s("Disque de données presque plein : {free} Go libres seulement ({path}). Les caches et sauvegardes risquent d'échouer : libère de la place.",
                              "Data disk almost full: only {free} GB free ({path}). Caches and backups may fail: free some space."),
    "app_status_data_missing": _s("Disque de données introuvable : {path}.", "Data disk not found: {path}."),
    "app_status_role_merge": _s("Patrimoine : fusionné avec les autres PC à chaque échange.",
                                "Wealth: merged with the other PCs at every exchange."),
    "app_status_role_switch": _s("Patrimoine : passage à la fusion entre PC au prochain échange (après la mise à jour de "
                                 "l'ancien PC de référence).",
                                 "Wealth: switching to merging between PCs at the next exchange (once the former reference "
                                 "PC is updated)."),
    "app_task_on": _s("Publication horaire active (prochaine : {next})", "Hourly publication active (next: {next})"),
    "app_task_off": _s("Publication horaire inactive.", "Hourly publication inactive."),
    "app_lastsync_title": _s("Dernière synchronisation au démarrage", "Last sync at startup"),
    "app_confirm_clear": _s(
        "Ne plus partager ? Tes données restent sur ce PC et la publication horaire est arrêtée. "
        "Le dossier partagé n'est pas touché.",
        "Stop sharing? Your data stays on this PC and hourly publication stops. The shared folder is untouched."),
    "app_confirm_sync": _s(
        "PATRICK va se fermer un instant pour fusionner le dossier partagé, puis se rouvrir. Continuer ?",
        "PATRICK will close for a moment to merge the shared folder, then reopen. Continue?"),
    "app_confirm_update": _s(
        "PATRICK va se fermer un instant pour se mettre à jour, puis se rouvrir. Continuer ?",
        "PATRICK will close for a moment to update, then reopen. Continue?"),
    "app_relaunch_title": _s("PATRICK redémarre…", "PATRICK is restarting…"),
    "app_relaunch_hint": _s("Cette page se rechargera toute seule. Une synchronisation peut durer plusieurs minutes.",
                            "This page will reload by itself. A sync can take several minutes."),
    "app_relaunch_lost": _s("Le serveur ne répond plus. Relance PATRICK avec son icône.",
                            "The server is not responding. Relaunch PATRICK from its icon."),
    "app_update_busy_title": _s("Mise à jour pendant un entraînement", "Update during a training run"),
    "app_update_busy_text": _s("Un entraînement est en cours. À la fin du run en cours : il finit sur la version actuelle, puis PATRICK se met à jour et la file reprend. Maintenant : l'entraînement est arrêté, PATRICK se met à jour, puis le run reprend où il en était (les calculs déjà faits sont gardés) avec la nouvelle version.", "A training run is in progress. At the end of the current run: it finishes on the current version, then PATRICK updates and the queue resumes. Now: the training is stopped, PATRICK updates, then the run resumes where it was (finished computations are kept) on the new version."),
    "app_update_after_run": _s("À la fin du run en cours", "At the end of the current run"),
    "app_update_now": _s("Maintenant (le run reprend)", "Now (the run resumes)"),
    "app_update_now_confirm": _s("Arrêter l'entraînement en cours pour mettre à jour maintenant ? Il reprendra où il en était, avec la nouvelle version.", "Stop the current training to update now? It will resume where it was, on the new version."),
    "app_update_scheduled": _s("Mise à jour programmée : elle se fera à la fin du run en cours.", "Update scheduled: it will happen at the end of the current run."),
    "app_busy_training": _s("Un entraînement est en cours : réessaie à la fin.",
                            "A training run is in progress: try again when it finishes."),

    # --- mises à jour
    "app_update_title": _s("Mises à jour", "Updates"),
    "app_update_version": _s("Version installée : {commit} ({date}, branche {branch})",
                             "Installed version: {commit} ({date}, branch {branch})"),
    "app_update_auto": _s("Mettre à jour automatiquement", "Update automatically"),
    "app_update_check": _s("Rechercher maintenant", "Check now"),
    "app_update_apply": _s("Mettre à jour maintenant", "Update now"),
    "app_update_uptodate": _s("PATRICK est à jour.", "PATRICK is up to date."),
    "app_update_validating": _s(
        "PATRICK est à jour. {n} nouveauté(s) en cours de validation sur GitHub (environ 30 minutes après une fusion).",
        "PATRICK is up to date. {n} update(s) being validated on GitHub (about 30 minutes after a merge)."),
    "app_update_available": _s("{n} nouveauté(s) disponible(s) :", "{n} update(s) available:"),
    "app_update_hint": _s(
        "Au démarrage, à la fermeture, entre deux runs, et quand PATRICK reste ouvert sans être utilisé. Un run en cours finit d'abord ; un "
        "run en pause reste en pause. La base est sauvegardée avant une mise à jour qui la modifie.",
        "At startup, on close, between two runs, and when PATRICK stays open unused. A run in progress finishes first; a paused run stays "
        "paused. The database is backed up before an update that changes it."),
    "app_update_checking": _s("Recherche en cours…", "Checking…"),

    # --- fenêtre et démarrage
    "app_window_title": _s("Fenêtre et démarrage", "Window and startup"),
    "app_window_dedicated": _s("Ouvrir PATRICK dans sa propre fenêtre (Chrome ou Edge en mode application)",
                               "Open PATRICK in its own window (Chrome or Edge in app mode)"),
    "app_window_hint": _s(
        "Désactivé : PATRICK s'ouvre dans ton navigateur par défaut et le serveur reste actif "
        "jusqu'à « Arrêter PATRICK » (menu Démarrer).",
        "Off: PATRICK opens in your default browser and the server keeps running until "
        "“Stop PATRICK” (Start menu)."),
    "app_port_label": _s("Port local du serveur", "Local server port"),
    "app_port_hint": _s("À changer seulement si un autre programme utilise ce port (effet au prochain démarrage).",
                        "Change only if another program uses this port (takes effect at next startup)."),
    "app_shortcuts": _s("Recréer les raccourcis", "Recreate shortcuts"),
    "app_shortcuts_hint": _s("Icône du bureau et dossier PATRICK du menu Démarrer.",
                             "Desktop icon and the PATRICK folder in the Start menu."),
    "app_shortcuts_done": _s("Raccourcis recréés.", "Shortcuts recreated."),

    # --- données et sauvegardes
    "app_data_title": _s("Données et sauvegardes", "Data and backups"),
    "app_data_dir": _s("Données de ce PC", "This PC's data"),
    "app_data_logs": _s("Journaux", "Logs"),
    "app_data_backups": _s("Sauvegardes", "Backups"),
    "app_data_install": _s("Dossier d'installation", "Installation folder"),
    "app_backup_info": _s("{n} sauvegarde(s) de la base, la dernière le {date}.",
                          "{n} database backup(s), the latest on {date}."),
    "app_backup_none": _s("Aucune sauvegarde pour l'instant.", "No backup yet."),
    "app_backup_now": _s("Sauvegarder maintenant", "Back up now"),
    "app_backup_started": _s("Sauvegarde lancée en arrière-plan.", "Backup started in the background."),
}

SETTINGS_JS_KEYS: tuple[str, ...] = (
    "app_saved", "app_error", "app_share_none", "app_share_current", "app_inspect_share",
    "app_inspect_empty", "app_inspect_create", "app_inspect_readonly", "app_inspect_missing", "app_inspect_other",
    "app_status_loading", "app_status_local", "app_status_remote", "app_status_remote_empty", "app_status_remote_missing", "app_status_last",
    "app_status_never", "app_status_todo", "app_status_uptodate", "app_status_pull", "app_status_push",
    "app_status_disk", "app_status_disk_low", "app_status_data_disk", "app_status_data_low", "app_status_data_missing", "app_status_role_merge", "app_status_role_switch", "app_task_on", "app_task_off", "app_confirm_clear",
    "app_confirm_sync", "app_confirm_update",
    "app_share_clear_label", "app_share_sync_now_label", "app_update_apply_label", "app_relaunch_lost", "app_busy_training", "app_update_uptodate",
    "app_update_available", "app_update_validating", "app_update_checking", "app_shortcuts_done", "app_backup_info", "app_backup_none",
    "app_backup_started", "app_lastsync_title", "app_update_version", "setting_saved", "app_update_now_confirm", "app_update_now", "app_update_scheduled",
)
