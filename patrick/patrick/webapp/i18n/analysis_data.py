"""Chaînes FR/EN de la page Données (`/donnees`, `static/donnees.js`). Fusionnées dans `ANALYSIS_STRINGS`."""
from __future__ import annotations


def _s(fr: str, en: str) -> dict[str, str]:
    return {"fr": fr, "en": en}


DATA_STRINGS: dict[str, dict[str, str]] = {
    "nav_donnees": _s("Données", "Data"),
    "dx_title": _s("Explorateur de données", "Data explorer"),
    "dx_subtitle": _s("Ce que contient le data lake, tel qu'on le connaissait à une date donnée, les révisions entre deux instantanés, le calendrier estimé des publications, les listes de suivi et l'import d'une série personnelle.", "What the data lake holds, as it was known on a given date, revisions between two snapshots, the estimated release calendar, watchlists and personal series import."),
    "dx_tab_lake": _s("Data lake", "Data lake"), "dx_tab_pit": _s("Point dans le temps", "Point in time"), "dx_tab_rev": _s("Révisions", "Revisions"), "dx_tab_cal": _s("Calendrier", "Calendar"), "dx_tab_watch": _s("Listes de suivi", "Watchlists"), "dx_tab_import": _s("Importer", "Import"),
    "dx_loading": _s("Chargement…", "Loading…"), "dx_error": _s("Erreur :", "Error:"),
    "dx_err_unknown_key": _s("Clé introuvable dans le data lake.", "Key not found in the data lake."), "dx_err_unknown_snapshot": _s("Instantané introuvable.", "Snapshot not found."), "dx_err_unknown_column": _s("Colonne introuvable.", "Column not found."),
    "dx_err_bad_date": _s("Date illisible.", "Unreadable date."), "dx_err_before_start": _s("Cette date précède le début des données.", "This date precedes the start of the data."), "dx_err_bad_name": _s("Nom invalide : lettres minuscules, chiffres et _ (40 caractères au plus).", "Invalid name: lowercase letters, digits and _ (40 characters max)."),
    "dx_err_too_large": _s("Fichier trop volumineux (8 Mo au plus).", "File too large (8 MB max)."), "dx_err_bad_file": _s("Fichier illisible (CSV ou Excel .xlsx attendu).", "Unreadable file (CSV or Excel .xlsx expected)."), "dx_err_too_few_columns": _s("Il faut une colonne de dates et au moins une colonne de valeurs.", "A date column and at least one value column are required."),
    "dx_err_too_short": _s("Pas assez de lignes pour être enregistré.", "Not enough rows to be saved."), "dx_err_no_file": _s("Aucun fichier reçu.", "No file received."), "dx_err_bad_symbol": _s("Symbole invalide.", "Invalid symbol."),
    "dx_err_name_required": _s("Le nom est obligatoire.", "The name is required."), "dx_err_name_taken": _s("Ce nom existe déjà.", "This name already exists."), "dx_err_not_found": _s("Introuvable.", "Not found."), "dx_err_too_many_symbols": _s("Trop de symboles (200 au plus).", "Too many symbols (200 max)."),
    # lake
    "dx_lake_summary": _s("{k} clés, {s} instantanés dans {r}.", "{k} keys, {s} snapshots in {r}."), "dx_lake_hint": _s("Une clé `raw_<symbole>` est le cadre de données complet d'une cible (prix et séries macro alignés sur leur date de publication). Cliquez une ligne pour l'ouvrir.", "A `raw_<symbol>` key is the full data frame of a target (prices and macro series aligned on their publication date). Click a row to open it."),
    "dx_f_search": _s("Rechercher une clé", "Search a key"), "dx_f_kind": _s("Type", "Type"), "dx_k_all": _s("tous", "all"), "dx_k_raw": _s("pipeline (raw)", "pipeline (raw)"), "dx_k_user": _s("importées (user)", "imported (user)"), "dx_k_other": _s("autres", "other"),
    "dx_c_key": _s("Clé", "Key"), "dx_c_snaps": _s("Instantanés", "Snapshots"), "dx_c_rows": _s("Lignes", "Rows"), "dx_c_cols": _s("Colonnes", "Columns"), "dx_c_from": _s("Du", "From"), "dx_c_to": _s("Au", "To"), "dx_c_created": _s("Dernier instantané", "Latest snapshot"), "dx_c_pit": _s("Règle de publication", "Publication rule"),
    "dx_shown": _s("{n} lignes affichées sur {t} ; affinez la recherche pour voir les autres.", "{n} rows shown of {t}; refine the search to see the others."),
    # pit
    "dx_pit_hint": _s("Le cadre est déjà aligné sur les dates de publication. Ici, on le lit comme il était connu à la date choisie : la suite est masquée et chaque colonne montre sa dernière valeur visible.", "The frame is already aligned on publication dates. Here it is read as known on the chosen date: what follows is hidden and each column shows its last visible value."),
    "dx_f_key": _s("Clé", "Key"), "dx_f_snapshot": _s("Instantané", "Snapshot"), "dx_f_asof": _s("Date", "Date"), "dx_f_compare": _s("Comparer à l'instantané", "Compare with snapshot"), "dx_none": _s("aucun", "none"), "dx_open": _s("Ouvrir", "Open"),
    "dx_pit_head": _s("{k} · instantané {s} · du {a} au {b} ({r} lignes, {n} colonnes). Date lue : {t} ({v} lignes visibles).", "{k} · snapshot {s} · {a} to {b} ({r} rows, {n} columns). Date read: {t} ({v} rows visible)."),
    "dx_pit_known": _s("À cette date, l'instantané en vigueur dans le lake était {s}.", "On that date, the snapshot in force in the lake was {s}."), "dx_pit_unknown": _s("Aucun instantané du lake n'existait encore à cette date : la vue vient de l'instantané choisi.", "No lake snapshot existed yet on that date: the view comes from the chosen snapshot."),
    "dx_ok": _s("à jour", "up to date"), "dx_stale": _s("figée", "stale"), "dx_empty": _s("vide", "empty"),
    "dx_f_column": _s("Filtrer les colonnes", "Filter columns"), "dx_only_stale": _s("Figées seulement", "Stale only"),
    "dx_c_column": _s("Colonne", "Column"), "dx_c_status": _s("État", "Status"), "dx_c_value": _s("Dernière valeur", "Last value"), "dx_c_change": _s("Dernier changement", "Last change"), "dx_c_age": _s("Ancienneté (jours)", "Age (days)"), "dx_c_typ": _s("Rythme habituel (jours)", "Usual pace (days)"), "dx_c_cov": _s("Présence sur 252 j", "Presence over 252 d"), "dx_c_first": _s("Première valeur", "First value"),
    "dx_pit_note": _s("« Figée » : la valeur ne change plus depuis plus de deux fois son rythme habituel (+ 3 jours). Une série mensuelle garde sa valeur 30 jours, c'est normal ; une série quotidienne figée 10 jours ne l'est pas.", "“Stale”: the value has not changed for over twice its usual pace (+ 3 days). A monthly series keeps its value for 30 days, which is normal; a daily series frozen for 10 days is not."),
    "dx_series_title": _s("{c} à la date {t}", "{c} on {t}"), "dx_series_visible": _s("Visible à cette date", "Visible on that date"), "dx_series_after": _s("Postérieur (masqué au pipeline)", "Later (hidden from the pipeline)"), "dx_series_compare": _s("Instantané comparé", "Compared snapshot"),
    # rev
    "dx_rev_hint": _s("Compare deux instantanés d'une même clé : l'historique a-t-il été réécrit ? Une révision de dates anciennes est la trace d'une correction rétroactive, donc d'un risque de fuite si le modèle a appris sur l'ancienne version.", "Compares two snapshots of one key: was the history rewritten? A revision of old dates is the trace of a retroactive correction, hence a leakage risk if the model learned on the old version."),
    "dx_f_a": _s("Instantané A", "Snapshot A"), "dx_f_b": _s("Instantané B", "Snapshot B"), "dx_compare": _s("Comparer", "Compare"), "dx_need_two": _s("Il faut au moins deux instantanés pour cette clé.", "At least two snapshots are required for this key."),
    "dx_rev_head": _s("{o} → {n} · {c} lignes communes · {cc} cellules modifiées, dont {ro} sur des dates antérieures de plus de 5 jours à la création du plus récent · {ca} cellules apparues · {cv} disparues.", "{o} → {n} · {c} common rows · {cc} cells changed, of which {ro} on dates more than 5 days before the newer one was created · {ca} cells appeared · {cv} vanished."),
    "dx_rev_rows": _s("Lignes seulement dans l'ancien : {a} ; seulement dans le récent : {b}.", "Rows only in the older: {a}; only in the newer: {b}."), "dx_rev_clean": _s("Aucune cellule commune ne diffère : l'historique n'a pas été réécrit.", "No common cell differs: the history was not rewritten."),
    "dx_c_changed": _s("Modifiées", "Changed"), "dx_c_revold": _s("Dont anciennes", "Of which old"), "dx_c_appeared": _s("Apparues", "Appeared"), "dx_c_vanished": _s("Disparues", "Vanished"), "dx_c_maxrel": _s("Écart relatif max", "Max relative gap"), "dx_c_first_d": _s("Première date", "First date"), "dx_c_last_d": _s("Dernière date", "Last date"),
    "dx_rev_cols_only": _s("Colonnes seulement dans l'ancien : {a}. Seulement dans le récent : {b}.", "Columns only in the older: {a}. Only in the newer: {b}."),
    "dx_rb_title": _s("Barres modifiées : {c}", "Changed bars: {c}"), "dx_rb_head": _s("{n} barre(s) différente(s), de la plus récente à la plus ancienne.", "{n} different bar(s), most recent first."),
    "dx_rb_head_cut": _s("{n} barres différentes ; les {m} plus récentes sont affichées.", "{n} different bars; the {m} most recent are shown."),
    "dx_rb_changed": _s("modifiée", "changed"), "dx_rb_appeared": _s("apparue", "appeared"), "dx_rb_vanished": _s("disparue", "vanished"),
    "dx_c_date": _s("Date", "Date"), "dx_c_kind": _s("Nature", "Kind"), "dx_c_before": _s("Avant", "Before"), "dx_c_after": _s("Après", "After"), "dx_c_gap": _s("Écart", "Difference"),
    "dx_shown_of": _s("{n} lignes affichées sur {t}.", "{n} rows shown out of {t}."),
    # journal des révisions
    "dx_j_title": _s("Journal des révisions du fournisseur", "Provider revision journal"),
    "dx_j_hint": _s("Cours passés de la cible que le fournisseur a changés d'une version à la suivante. Un dividende ou une division réajuste tout le passé du même facteur : une seule ligne.", "Past prices of the target that the provider changed from one version to the next. A dividend or a split rescales the whole past by one factor: a single row."),
    "dx_j_none": _s("Aucune révision relevée depuis la mise en service du journal.", "No revision recorded since the journal was introduced."),
    "dx_j_adjust": _s("passé réajusté", "past rescaled"), "dx_j_bars": _s("cours réécrits", "prices rewritten"),
    "dx_c_seen": _s("Vu le (UTC)", "Seen on (UTC)"), "dx_c_nbars": _s("Barres", "Bars"), "dx_c_size": _s("Facteur ou écart maximal", "Factor or largest gap"),
    # trous
    "dx_tab_gaps": _s("Trous", "Gaps"),
    "dx_g_hint": _s("Périodes où une série n'a plus reçu de nouvelle valeur, bien au-delà de son rythme habituel, et date de reprise.", "Periods when a series received no new value, well beyond its usual pace, and the date it resumed."),
    "dx_g_head": _s("{k} : du {a} au {b} · {n} série(s) avec un trou sur {t}.", "{k}: from {a} to {b} · {n} series with a gap out of {t}."), "dx_g_clean": _s("Aucun trou dans ces séries.", "No gap in these series."),
    "dx_g_ok": _s("suivie", "updated"), "dx_g_bad": _s("trou", "gap"), "dx_g_open": _s("toujours en cours", "still open"),
    "dx_g_gap": _s("Du {a} au {b} : {n} jours", "From {a} to {b}: {n} days"), "dx_g_gap_open": _s("Depuis le {a} : {n} jours", "Since {a}: {n} days"),
    "dx_c_timeline": _s("Frise", "Timeline"), "dx_c_ngaps": _s("Trous", "Gaps"), "dx_c_gapdays": _s("Jours sans valeur", "Days without a value"), "dx_c_lastgap": _s("Dernier trou depuis", "Last gap since"), "dx_c_resumed": _s("Reprise", "Resumed"),
    # quarantaine
    "dx_tab_quar": _s("Quarantaine", "Quarantine"),
    "dx_u_hint": _s("Cours au saut anormal repérés pendant l'ingestion. Rien n'est écarté sans votre décision. Rejeter un cours le remplace par celui de la veille à la prochaine actualisation, pour tous les modèles qui lisent cette série.", "Prices with an abnormal jump found during ingestion. Nothing is dropped without your decision. Rejecting a price replaces it with the previous day's at the next refresh, for every model reading that series."),
    "dx_u_none": _s("Aucun cours signalé.", "No price flagged."), "dx_u_head": _s("{n} cours à valider sur {t} signalé(s).", "{n} price(s) to review out of {t} flagged."),
    "dx_u_pic": _s("pic isolé", "isolated spike"), "dx_u_rupture": _s("changement de niveau", "level shift"),
    "dx_u_a_valider": _s("à valider", "to review"), "dx_u_rejetee": _s("rejeté", "rejected"), "dx_u_gardee": _s("gardé", "kept"),
    "dx_u_reject": _s("Rejeter", "Reject"), "dx_u_keep": _s("Garder", "Keep"), "dx_u_undo": _s("Annuler", "Undo"),
    "dx_c_z": _s("Écart robuste (z)", "Robust z-score"), "dx_c_decision": _s("Décision", "Decision"),
    "dx_err_not_a_spike": _s("Un changement de niveau ne se corrige pas en retirant un cours : il peut seulement être gardé.", "A level shift cannot be fixed by removing one price: it can only be kept."),
    # cal
    "dx_s_title": _s("Fermetures et demi-séances des places", "Exchange closures and half days"),
    "dx_s_hint": _s("Jours fériés et séances écourtées des 45 prochains jours, d'après les calendriers publiés par les bourses.", "Holidays and shortened sessions over the next 45 days, from the calendars published by the exchanges."),
    "dx_s_none": _s("Aucune fermeture connue dans les 45 prochains jours.", "No known closure in the next 45 days."), "dx_c_place": _s("Place", "Exchange"),
    "dx_s_closed": _s("fermée", "closed"), "dx_s_half": _s("séance écourtée", "shortened session"), "dx_s_half_at": _s("séance écourtée, clôture à {h} (heure locale)", "shortened session, closes at {h} (local time)"),
    "dx_cal_hint": _s("Prochaine publication estimée de chaque série macro (FRED) : période suivante + délai de publication appliqué par le pipeline. Ce n'est pas un calendrier officiel.", "Estimated next release of each macro (FRED) series: next period + the publication delay the pipeline applies. Not an official calendar."),
    "dx_cal_head": _s("Au {d} : {l} série(s) en retard sur leur publication estimée, {s} attendue(s) dans les 14 jours.", "On {d}: {l} series late against their estimated release, {s} expected within 14 days."),
    "dx_c_series": _s("Série", "Series"), "dx_c_label": _s("Libellé", "Label"), "dx_c_per": _s("Périodicité", "Periodicity"), "dx_c_lastobs": _s("Dernière observation", "Last observation"), "dx_c_next": _s("Prochaine publication estimée", "Estimated next release"), "dx_c_days": _s("Dans (jours)", "In (days)"), "dx_c_late": _s("Retard (jours ouvrés)", "Delay (business days)"),
    "dx_per_daily": _s("quotidienne", "daily"), "dx_per_weekly": _s("hebdomadaire", "weekly"), "dx_per_monthly": _s("mensuelle", "monthly"), "dx_per_quarterly": _s("trimestrielle", "quarterly"),
    "dx_st_late": _s("en retard", "late"), "dx_st_soon": _s("bientôt", "soon"), "dx_st_later": _s("plus tard", "later"), "dx_st_unknown": _s("inconnue", "unknown"),
    # watchlists
    "dx_w_hint": _s("Regroupez des symboles du data lake sous un nom et des étiquettes. Rien n'est calculé ni écrit en dehors de la liste.", "Group data-lake symbols under a name and tags. Nothing is computed or written outside the list."),
    "dx_w_new": _s("Nouvelle liste", "New list"), "dx_w_name": _s("Nom", "Name"), "dx_w_symbols": _s("Symboles (séparés par des virgules ou espaces)", "Symbols (comma or space separated)"), "dx_w_tags": _s("Étiquettes (virgules)", "Tags (commas)"), "dx_w_note": _s("Note", "Note"),
    "dx_w_create": _s("Créer", "Create"), "dx_w_save": _s("Enregistrer", "Save"), "dx_w_delete": _s("Supprimer la liste", "Delete the list"), "dx_w_delete_confirm": _s("Supprimer la liste « {n} » ? Les données de marché ne sont pas touchées.", "Delete the list “{n}”? Market data is not touched."), "dx_w_delete_ok": _s("Supprimer", "Delete"),
    "dx_w_choose": _s("Liste", "List"), "dx_w_none": _s("Aucune liste pour l'instant.", "No list yet."), "dx_w_empty": _s("Cette liste est vide.", "This list is empty."), "dx_w_missing": _s("{n} symbole(s) absent(s) du data lake.", "{n} symbol(s) not in the data lake."),
    "dx_w_saved": _s("Enregistré.", "Saved."), "dx_w_add": _s("Ajouter un symbole", "Add a symbol"),
    "dx_c_symbol": _s("Symbole", "Symbol"), "dx_c_price": _s("Dernier cours", "Last price"), "dx_c_d1": _s("1 j", "1 d"), "dx_c_d5": _s("5 j", "5 d"), "dx_c_d21": _s("1 mois", "1 mo"), "dx_c_d63": _s("3 mois", "3 mo"), "dx_c_d252": _s("1 an", "1 yr"), "dx_c_stale": _s("Retard (séances)", "Delay (sessions)"), "dx_c_trend": _s("120 séances", "120 sessions"), "dx_not_in_lake": _s("absent du lake", "not in the lake"),
    "dx_w_check": _s("Vérifier un symbole sur Yahoo", "Check a symbol on Yahoo"), "dx_w_check_hint": _s("Interroge Yahoo en direct (seul appel réseau de la page) : cotation récente et historique suffisant.", "Queries Yahoo live (the page's only network call): recent quote and enough history."), "dx_w_check_go": _s("Vérifier", "Check"),
    "dx_chk_ok": _s("accepté : {n} séances du {a} au {b}", "accepted: {n} sessions from {a} to {b}"), "dx_chk_empty": _s("Yahoo ne sert aucune cotation pour ce symbole.", "Yahoo serves no quote for this symbol."), "dx_chk_stale": _s("dernière cotation ancienne : {r}", "last quote is old: {r}"), "dx_chk_short": _s("historique trop court : {r}", "history too short: {r}"), "dx_chk_error": _s("erreur : {r}", "error: {r}"),
    # import
    "dx_i_hint": _s("Importez un fichier CSV ou Excel (.xlsx) : une colonne de dates et des colonnes de valeurs. Les dates sont prises comme dates de DISPONIBILITÉ : une série publiée avec retard doit être décalée avant l'import. Le fichier est enregistré sous une clé `user_…` ; il ne remplace jamais une série du pipeline et n'entre dans aucun entraînement tant qu'il n'est pas branché.", "Import a CSV or Excel (.xlsx) file: a date column and value columns. Dates are taken as AVAILABILITY dates: a series published with a delay must be shifted before import. The file is saved under a `user_…` key; it never replaces a pipeline series and enters no training until wired in."),
    "dx_i_file": _s("Fichier", "File"), "dx_i_datecol": _s("Colonne de dates (auto si vide)", "Date column (auto if empty)"), "dx_i_dayfirst": _s("Format des dates", "Date format"), "dx_i_df_auto": _s("détecter", "detect"), "dx_i_df_day": _s("jour/mois/année", "day/month/year"), "dx_i_df_month": _s("mois/jour/année", "month/day/year"),
    "dx_i_preview": _s("Aperçu", "Preview"), "dx_i_name": _s("Nom de la série (minuscules, chiffres, _)", "Series name (lowercase, digits, _)"), "dx_i_save": _s("Enregistrer dans le lake", "Save in the lake"), "dx_i_saved": _s("Enregistré sous {k} (instantané {s}).", "Saved as {k} (snapshot {s})."),
    "dx_i_head": _s("{n} lignes valides du {a} au {b} · colonne de dates : {d} · {c} colonne(s) de valeurs.", "{n} valid rows from {a} to {b} · date column: {d} · {c} value column(s)."),
    "dx_i_bad_dates": _s("{n} date(s) illisible(s) ignorée(s).", "{n} unreadable date(s) ignored."), "dx_i_dups": _s("{n} date(s) en double : la dernière ligne est gardée.", "{n} duplicated date(s): the last row is kept."), "dx_i_dropped": _s("Colonnes non numériques écartées : {c}.", "Non-numeric columns dropped: {c}."),
    "dx_i_short": _s("Au moins {n} lignes sont nécessaires pour enregistrer.", "At least {n} rows are needed to save."), "dx_i_clean": _s("Aucun défaut repéré par les contrôles de qualité (prix figés, trous, variations aberrantes).", "No defect found by the quality checks (frozen prices, gaps, aberrant moves)."),
    "dx_q_prix_figes": _s("prix figés", "frozen prices"), "dx_q_trou_de_cotation": _s("trou de cotation", "quote gap"), "dx_q_rendement_aberrant": _s("variation aberrante", "aberrant move"),
    "dx_c_issue": _s("Contrôle", "Check"), "dx_c_detail": _s("Détail", "Detail"),
}
