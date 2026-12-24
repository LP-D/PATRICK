"""Chaînes FR/EN de la section Black-Litterman de `/portfolio` et de la page `/news` (analyse textuelle). Fusionnées dans
`i18n.STRINGS` ; `TEXT_JS_KEYS` complète `i18n.js_strings` (lues côté navigateur par `static/news.js`)."""
from __future__ import annotations

from patrick.webapp.glossary.text import LABEL_STRINGS


def _s(fr: str, en: str) -> dict[str, str]:
    return {"fr": fr, "en": en}


TEXT_STRINGS: dict[str, dict[str, str]] = {
    # ------------------------------------------------------------------ /portfolio : Black-Litterman
    "pf_bl_title": _s("Black-Litterman (probabilités calibrées)", "Black-Litterman (calibrated probabilities)"),
    # D35 (200 idées, 2026-12-08) : corrélations dynamiques (DCC-GARCH) entre cibles
    "dcc_title": _s("Corrélations dynamiques entre cibles", "Dynamic correlations between targets"),
    "dcc_sub": _s("Corrélations conditionnelles d'un DCC-GARCH (Engle 2002) sur les rendements journaliers, une date par semaine sur trois ans : en crise, elles montent en quelques jours au lieu de se diluer dans une moyenne d'un an.", "Conditional correlations of a DCC-GARCH (Engle 2002) on daily returns, one date a week over three years: in a crisis they rise within days instead of fading into a one-year average."),
    "dcc_symbols": _s("Cibles (séparées par des virgules, 10 au plus)", "Targets (comma-separated, 10 at most)"),
    "dcc_date": _s("Date", "Date"),
    "dcc_params": _s("DCC(1,1) : a = {a}, b = {b}, persistance {p} ; {n} dates.", "DCC(1,1): a = {a}, b = {b}, persistence {p}; {n} dates."),
    "dcc_too_short": _s("Pas assez d'historique commun (250 séances et deux cibles au moins).", "Not enough common history (at least 250 sessions and two targets)."),
    "dcc_missing": _s("Absentes du lac local : {s}.", "Missing from the local data lake: {s}."),
    "pf_bl_term": _s("Black-Litterman", "Black-Litterman"),
    "pf_bl_sub": _s(
        "Déplace le portefeuille de référence HRP vers les actifs dont le modèle annonce une hausse (ou une baisse) nette ; "
        "seules les probabilités calibrées servent de vues.",
        "Shifts the HRP reference portfolio toward the assets the model clearly expects to rise (or fall); only calibrated "
        "probabilities are used as views."),
    "pf_bl_horizon": _s("Horizon", "Horizon"),
    "pf_bl_days": _s("{h} j", "{h} d"),
    "pf_bl_empty": _s("Aucune probabilité de hausse calibrée et récente à cet horizon.",
                      "No recent calibrated probability of a rise at this horizon."),
    "pf_bl_empty_hint": _s(
        "Lance un run avec la calibration activée puis la prédiction du jour. Une probabilité non calibrée n'est pas utilisée.",
        "Launch a run with calibration enabled, then the daily prediction. An uncalibrated probability is not used."),
    "pf_bl_no_prices": _s("Historique de prix insuffisant en cache local pour estimer la covariance.",
                          "Not enough price history in the local cache to estimate the covariance."),
    "pf_bl_col_ref": _s("Poids de référence (HRP)", "Reference weight (HRP)"),
    "pf_bl_col_bl": _s("Poids Black-Litterman", "Black-Litterman weight"),
    "pf_bl_col_tilt": _s("Écart (pts)", "Shift (pts)"),
    "pf_bl_col_p": _s("Probabilité de hausse", "Probability of a rise"),
    "pf_bl_col_view": _s("Rendement visé (an)", "Target return (yr)"),
    "pf_bl_col_conf": _s("Confiance", "Confidence"),
    "pf_bl_footer": _s(
        "{n} actif(s), {v} vue(s) nette(s) sur {p} probabilité(s) calibrée(s) ; covariance Ledoit-Wolf sur {o} rendements communs ; "
        "prix au {d}.",
        "{n} asset(s), {v} decisive view(s) out of {p} calibrated probabilit(ies); Ledoit-Wolf covariance over {o} common returns; "
        "prices as of {d}."),
    "pf_bl_caveat": _s(
        "Le portefeuille n'a pas été comparé à la référence hors échantillon : c'est une lecture, pas une preuve de supériorité. "
        "Le point de départ est le portefeuille HRP, pas un équilibre de marché (aucune capitalisation pour les matières premières, "
        "les devises ou les cryptos) : les écarts se lisent « vues contre la référence HRP ». Rendement visé : tailles de hausse et "
        "de baisse mesurées sur 5 ans d'historique de l'actif, pas supposées égales.",
        "The portfolio has not been compared with the reference out of sample: it is a reading, not proof of superiority. "
        "The starting point is the HRP portfolio, not a market equilibrium (no capitalisation exists for commodities, currencies "
        "or cryptos): the shifts read as \"views against the HRP reference\". Target return: up and down move sizes measured over "
        "5 years of the asset's history, not assumed equal."),

    # ------------------------------------------------------------------ navigation et page /news
    "nav_news": _s("News", "News"),
    "news_title": _s("News et sentiment", "News and sentiment"),
    "news_sub": _s(
        "Flux de nouvelles horodaté point-in-time, noté par dictionnaire, rattaché aux actifs suivis.",
        "Point-in-time news feed, scored by dictionary, linked to the tracked assets."),
    "news_refresh": _s("Actualiser", "Refresh"),
    "news_refreshing": _s("Collecte en cours…", "Collecting…"),
    "news_refresh_done": _s("{added} nouvelle(s) ajoutée(s), {scored} notée(s).", "{added} new item(s) added, {scored} scored."),
    "news_refresh_errors": _s("Sources en échec : {names}", "Sources that failed: {names}"),
    "news_refresh_failed": _s("La collecte a échoué : {e}", "Collection failed: {e}"),
    "news_k_total": _s("Nouvelles en base", "Stored stories"),
    "news_k_total_rel": _s("{n} depuis 24 h ; {s} anciennes écartées", "{n} in the last 24 h; {s} stale ones set aside"),
    "news_k_set_aside": _s("{n} mise(s) à part (date future ou sans fuseau)", "{n} set aside (future date or no time zone)"),
    "news_k_linked": _s("Rattachées à un actif", "Linked to an asset"),
    "news_k_linked_rel": _s("{n} actif(s) concerné(s)", "{n} asset(s) concerned"),
    "news_k_sources": _s("Sources", "Sources"),
    "news_k_sources_rel": _s("{n} flux différent(s) en base", "{n} distinct feed(s) stored"),
    "news_k_history": _s("Historique pour l'entraînement", "History for training"),
    "news_k_history_val": _s("{n} / {m} séances", "{n} / {m} sessions"),
    "news_k_history_rel": _s("{d} jour(s) avec nouvelles ; hors entraînement tant que la durée n'est pas atteinte",
                             "{d} day(s) with stories; kept out of training until the length is reached"),
    "news_k_last": _s("Dernière nouvelle connue", "Latest known story"),
    "news_k_last_none": _s("aucune", "none"),
    "news_window": _s("Fenêtre", "Window"),
    "news_win_1": _s("24 h", "24 h"),
    "news_win_7": _s("7 jours", "7 days"),
    "news_win_30": _s("30 jours", "30 days"),
    "news_assets_title": _s("Sentiment par actif", "Sentiment by asset"),
    "news_assets_empty": _s("Aucune nouvelle rattachée à un actif sur cette fenêtre.",
                            "No story linked to an asset in this window."),
    "news_assets_empty_hint": _s("Lance « Actualiser » pour collecter les flux.", "Press \"Refresh\" to collect the feeds."),
    "news_col_asset": _s("Actif", "Asset"),
    "news_col_n": _s("Nouvelles", "Stories"),
    "news_col_scored": _s("Notées", "Scored"),
    "news_col_mean": _s("Note moyenne", "Mean score"),
    "news_col_n_events": _s("Événements distincts", "Distinct events"),
    "news_col_event_mean": _s("Note par événement", "Score per event"),
    "news_col_pos": _s("Part positive", "Positive share"),
    "news_assets_events_note": _s(
        "Une dépêche reprise plusieurs fois ne compte qu'une fois dans « événements distincts » et « note par événement » (titres presque "
        "identiques à moins de 72 h). Lecture seulement : les variables des modèles n'en dépendent pas.",
        "A story carried several times counts once in \"distinct events\" and \"score per event\" (near-identical headlines within 72 h). "
        "Display only: model variables do not depend on it."),
    "news_col_nov": _s("Nouveauté moy.", "Mean novelty"),
    "news_col_last": _s("Dernière", "Latest"),
    "news_feed_title": _s("Flux", "Feed"),
    "news_feed_filter": _s("Actif : {s}", "Asset: {s}"),
    "news_feed_all": _s("Tout afficher", "Show all"),
    "news_feed_empty": _s("Aucune nouvelle.", "No story."),
    "news_group": _s("{n} dépêche(s), {s} source(s)", "{n} stor(ies), {s} source(s)"),
    "news_feed_more": _s("Afficher {n} événements de plus", "Show {n} more events"),
    "news_feed_more_done": _s("{n} événement(s) ajouté(s).", "{n} event(s) added."),
    "news_feed_more_failed": _s("Suite non chargée : réessaie.", "Could not load more: try again."),
    "news_published": _s("publiée {d}", "published {d}"),
    "news_col_time": _s("Connue à", "Known at"),
    "news_col_title": _s("Titre", "Headline"),
    "news_col_source": _s("Source", "Source"),
    "news_col_score": _s("Note", "Score"),
    "news_col_tone": _s("Ton", "Tone"),
    "news_col_novelty": _s("Nouveauté", "Novelty"),
    "news_col_events": _s("Événements", "Events"),
    "news_col_assets": _s("Actifs", "Assets"),
    "news_ev_supply_shock": _s("choc d'offre", "supply shock"),
    "news_ev_sanction": _s("sanction", "sanction"),
    "news_ev_strike": _s("grève", "strike"),
    "news_ev_weather": _s("météo", "weather"),
    "news_es_title": _s("Réaction des prix aux nouvelles fortes", "Price reaction to strong stories"),
    "news_es_button": _s("Mesurer la réaction", "Measure the reaction"),
    "news_es_need_symbol": _s("Choisis un actif dans le tableau pour mesurer la réaction de son prix.",
                              "Pick an asset in the table to measure its price reaction."),
    "news_es_no_prices": _s("Prix de {s} absents du cache local : l'étude ne télécharge rien.",
                            "No cached prices for {s}: the study downloads nothing."),
    "news_es_too_few": _s(
        "Seulement {n} nouvelle(s) forte(s) et nouvelle(s) pour {s} (minimum {m}). Le flux s'accumule au fil des collectes ; "
        "GDELT permet de remonter plus loin.",
        "Only {n} strong, new stor(ies) for {s} (minimum {m}). The feed accumulates with each collection; GDELT can go further back."),
    "news_es_group_positive": _s("Nouvelles positives", "Positive stories"),
    "news_es_group_negative": _s("Nouvelles négatives", "Negative stories"),
    "news_es_n": _s("{n} événement(s)", "{n} event(s)"),
    "news_es_caar": _s("Rendement anormal cumulé [0, +1]", "Cumulative abnormal return [0, +1]"),
    "news_es_p": _s("p (BMP)", "p (BMP)"),
    "news_es_warn_few": _s("Moins de 30 événements : lecture indicative seulement.", "Fewer than 30 events: indicative only."),
    "news_es_warn_overlap": _s("{n} paires d'événements se chevauchent : les tests surestiment la significativité.",
                               "{n} event pairs overlap: the tests overstate significance."),
    "news_agenda_title": _s("Calendrier économique", "Economic calendar"),
    "news_agenda_sub": _s("Publications américaines à venir (dates officielles FRED) et dernières décisions de taux ; les mêmes repères "
                          "sont posés sur la courbe de chaque actif.",
                          "Upcoming US releases (official FRED dates) and the latest rate decisions; the same markers are drawn on "
                          "each asset's price chart."),
    "news_agenda_upcoming": _s("À venir", "Upcoming"),
    "news_agenda_decisions": _s("Décisions de taux récentes", "Recent rate decisions"),
    "news_agenda_none": _s("Aucune publication prévue dans les 45 prochains jours.", "No release scheduled in the next 45 days."),
    "news_agenda_no_data": _s("Calendrier pas encore chargé : il se remplit à la prochaine collecte des nouvelles (clé FRED requise).",
                              "Calendar not loaded yet: it fills at the next news refresh (FRED key required)."),
    "news_agenda_no_decision": _s("Aucune décision de taux reconnue dans les communiqués des 60 derniers jours.",
                                  "No rate decision found in the last 60 days of press releases."),
    "news_agenda_in": _s("dans {n} j", "in {n} d"),
    "news_agenda_today": _s("aujourd'hui", "today"),
    "news_agenda_col_day": _s("Date", "Date"),
    "news_agenda_col_what": _s("Publication", "Release"),
    "news_agenda_col_when": _s("Échéance", "When"),
    "news_agenda_col_bank": _s("Banque", "Bank"),
    "news_load_failed": _s("Calcul non reçu : réessaie.", "No result received: try again."),
    "news_cmp_title": _s("Comparer deux communiqués", "Compare two statements"),
    "news_cmp_none": _s("Aucun couple de documents du même genre pour l'instant : il en faut deux, pages lues.",
                        "No pair of same-type documents yet: two are needed, with their pages read."),
    "news_cmp_label": _s("Document et le précédent du même genre", "Document and the previous one of the same type"),
    "news_cmp_run": _s("Comparer", "Compare"),
    "news_cmp_kind_decision": _s("décision de taux", "rate decision"),
    "news_cmp_kind_statement": _s("conférence de presse", "press conference"),
    "news_cmp_kind_minutes": _s("procès-verbal", "minutes"),
    "news_cmp_kind_stability": _s("stabilité financière", "financial stability"),
    "news_cmp_between": _s("Du", "From"),
    "news_cmp_kept": _s("{n} phrase(s) identique(s)", "{n} identical sentence(s)"),
    "news_cmp_changed_n": _s("{n} modifiée(s)", "{n} changed"),
    "news_cmp_added_n": _s("{n} ajoutée(s)", "{n} added"),
    "news_cmp_removed_n": _s("{n} retirée(s)", "{n} removed"),
    "news_cmp_changed": _s("Phrases modifiées", "Changed sentences"),
    "news_cmp_added": _s("Phrases ajoutées", "Added sentences"),
    "news_cmp_removed": _s("Phrases retirées", "Removed sentences"),
    "news_cmp_more": _s("{n} autre(s) non affichée(s) : ouvre les originaux par leur date.", "{n} more not shown: open the originals from their dates."),
    "news_cmp_qa": _s("Une version avec questions et réponses est plus longue : les phrases ajoutées peuvent venir de là.",
                      "A version with questions and answers is longer: added sentences may come from there."),
    "news_top_title": _s("Thèmes par semaine et par actif", "Topics by week and by asset"),
    "news_top_run": _s("Afficher la carte", "Show the map"),
    "news_top_few": _s("Trop peu d'événements pour dégager des thèmes (minimum {n}).", "Too few events to find topics (minimum {n})."),
    "news_top_weeks": _s("Part des événements de la semaine", "Share of the week's events"),
    "news_top_assets": _s("Part des événements de l'actif", "Share of the asset's events"),
    "news_top_topic": _s("Thème (mots principaux)", "Topic (main words)"),
    "news_top_events": _s("Événements", "Events"),
    "news_top_cell": _s("{n} sur {m}", "{n} of {m}"),
    "news_top_partial": _s("* semaine en cours, incomplète.", "* current week, incomplete."),
    "news_top_note": _s(
        "Chaque événement compte dans son thème principal. Les thèmes sont trouvés d'un coup sur toute la période : lecture de ce qui s'est "
        "dit, jamais une variable de modèle.",
        "Each event counts in its main topic. Topics are found once over the whole period: a reading of what was said, never a model variable."),
    "news_src_title": _s("Fiabilité par source", "Reliability by source"),
    "news_src_lag": _s("Retard médian", "Median delay"),
    "news_src_repeat": _s("Déjà parues", "Already out"),
    "news_src_stale": _s("Anciennes", "Stale"),
    "news_src_aside": _s("Mises à part", "Set aside"),
    "news_src_note": _s(
        "Retard : de la publication annoncée à la première lecture par PATRICK, il dépend surtout de l'heure des collectes. "
        "Déjà parues : titre presque identique à une dépêche connue avant. Anciennes : lues plus de 72 h après leur publication. "
        "Mises à part : date future ou sans fuseau.",
        "Delay: from the announced publication to PATRICK's first read; it mostly depends on when collections run. "
        "Already out: headline nearly identical to a story known earlier. Stale: read more than 72 h after publication. "
        "Set aside: future date or no time zone."),
    "news_central_title": _s("Banques centrales", "Central banks"),
    "news_central_empty": _s("Aucun communiqué ni discours de banque centrale collecté.",
                             "No central bank statement or speech collected."),
    "news_method_title": _s("Méthode et limites", "Method and limits"),
    "news_method": _s(
        "Une nouvelle compte à partir de la plus tardive de sa publication annoncée et de la première fois que PATRICK l'a vue ; "
        "après la clôture, elle compte pour la séance suivante. Les notes viennent d'un lexique réduit (anglais, français) : un "
        "fichier Loughran-McDonald complet se branche par le réglage news_lm_dictionary. Le rattachement aux actifs privilégie la "
        "précision (casse respectée) ; un lien manqué est préféré à un faux lien. Le ton des banques centrales est calculé sur la "
        "page complète du document, et seulement s'il parle de politique monétaire. Aucune variable de ce flux n'entre dans les "
        "entraînements tant qu'un historique suffisant n'est pas constitué.",
        "A story counts from the later of its announced publication and the first time PATRICK saw it; after the close it counts for "
        "the next session. Scores come from a reduced lexicon (English, French): a full Loughran-McDonald file plugs in through the "
        "news_lm_dictionary setting. Linking to assets favours precision (case respected); a missed link is preferred to a false "
        "one. The central bank tone is computed on the full page of the document, and only if it is about monetary policy. No "
        "variable from this feed enters training until enough history has accumulated."),
}

TEXT_STRINGS.update(LABEL_STRINGS)

TEXT_JS_KEYS: list[str] = ["news_refreshing", "news_refresh_done", "news_refresh_errors", "news_refresh_failed", "news_refresh",
                          "news_feed_more_done", "news_feed_more_failed", "news_load_failed"]
