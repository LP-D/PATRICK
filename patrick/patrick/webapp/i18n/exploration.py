"""Chaînes FR/EN des analyses de dépendance de la page Exploration (corrélation croisée préblanchie, Granger robuste et matrice « qui mène
qui », dépendance non linéaire, ratio de variance, corrélation partielle). Fusionné dans `i18n_models.MODELS_STRINGS` ; les clés `exp_*` qui
ne finissent pas par `_hint` partent au navigateur (`PAGE_JS_KEYS`). Les textes explicatifs sont écrits une fois ici et affichés derrière
un « ? » (`static/help.js`)."""
from __future__ import annotations


def _s(fr: str, en: str) -> dict[str, str]:
    return {"fr": fr, "en": en}


EXPLORATION_STRINGS: dict[str, dict[str, str]] = {
    # --- onglet et corrélation partielle
    "exp_tab_dep": _s("Dépendance", "Dependence"),
    "exp_m_partial": _s("Partielle (sachant les autres)", "Partial (given the others)"),

    # --- ratio de variance (onglet Mémoire)
    "exp_vr_title": _s("Ratio de variance", "Variance ratio"),
    "exp_vr_hint": _s(
        "Si les rendements sont imprévisibles, la variance sur q périodes vaut q fois celle d'une période : le ratio vaut 1. Au-dessus de "
        "1, les mouvements se prolongent (momentum) ; en dessous, ils se corrigent (retour à la moyenne). Le z robuste (Lo-MacKinlay) tient "
        "compte d'une variance qui change dans le temps ; le test d'ensemble (Chow-Denning) évite de compter plusieurs fois la même chance "
        "d'un horizon à l'autre.",
        "If returns are unpredictable, the variance over q periods is q times that of one period: the ratio is 1. Above 1, moves tend to "
        "continue (momentum); below, they correct (mean reversion). The robust z (Lo-MacKinlay) allows for variance that changes over time; "
        "the joint test (Chow-Denning) avoids counting the same chance several times across horizons."),
    "exp_vr_horizon": _s("Horizon (périodes)", "Horizon (periods)"),
    "exp_vr_ratio": _s("Ratio", "Ratio"),
    "exp_vr_z": _s("z robuste", "Robust z"),
    "exp_vr_joint": _s("Test d'ensemble (p)", "Joint test (p)"),
    "exp_vr_v_random_walk": _s("marche aléatoire", "random walk"),
    "exp_vr_v_momentum": _s("les mouvements se prolongent", "moves tend to continue"),
    "exp_vr_v_mean_reversion": _s("les mouvements se corrigent", "moves tend to correct"),

    # --- corrélation croisée (onglet Lien)
    "exp_ccf_basis": _s("Série croisée", "Crossed series"),
    "exp_basis_returns": _s("Rendements", "Returns"),
    "exp_basis_diff": _s("Différences de niveau", "Level differences"),
    "exp_basis_abs": _s("Volatilité (|rendement|)", "Volatility (|return|)"),
    "exp_prewhiten": _s("Préblanchir", "Prewhiten"),
    "exp_rank": _s("Rangs (Spearman)", "Ranks (Spearman)"),
    "exp_ccf_b_leads": _s("{b} mène {a} (p {p})", "{b} leads {a} (p {p})"),
    "exp_ccf_a_leads": _s("{a} mène {b} (p {p})", "{a} leads {b} (p {p})"),
    "exp_ccf_ar": _s("Blanchiment AR : {a} p = {pa}, {b} p = {pb}", "AR prewhitening: {a} p = {pa}, {b} p = {pb}"),
    "exp_ccf_raw_warn": _s("Sans blanchiment, des séries persistantes affichent de fausses corrélations croisées.",
                           "Without prewhitening, persistent series show spurious cross-correlations."),

    # --- Granger sur un couple
    "exp_gr_order": _s("Ordre", "Order"),
    "exp_gr_p": _s("p robuste", "Robust p"),
    "exp_gr_gain": _s("Gain de variance", "Variance gain"),
    "exp_gr_bonf": _s("p Bonferroni", "Bonferroni p"),
    "exp_gr_nonstat": _s("Série non stationnaire : {s}. Granger suppose des séries stationnaires.",
                         "Non-stationary series: {s}. Granger assumes stationary series."),
    "exp_gr_on_abs": _s("Test sur la volatilité (|rendement|)", "Test on volatility (|return|)"),

    # --- dépendance non linéaire d'un couple (onglet Lien)
    "exp_depp_title": _s("Dépendance non linéaire par décalage", "Nonlinear dependence by lag"),
    "exp_depp_hint": _s(
        "Corrélation de distance et information mutuelle entre A(t) et B(t−k). Contrairement à la corrélation croisée, elles voient aussi "
        "les liens en U, les liens de volatilité et les effets de seuil. Ligne pointillée : seuil à 95 % d'une loi nulle obtenue en "
        "décalant circulairement une série (chaque série garde sa dynamique propre, grappes de volatilité comprises). Barres pleines : "
        "significatives après correction de Benjamini-Hochberg sur les décalages. Calculé sur les 1 500 dernières observations au plus.",
        "Distance correlation and mutual information between A(t) and B(t−k). Unlike cross-correlation they also see U-shaped links, "
        "volatility links and threshold effects. Dotted line: 95% threshold of a null law built by circularly shifting one series (each "
        "series keeps its own dynamics, volatility clustering included). Solid bars: significant after Benjamini-Hochberg correction "
        "across the lags. Computed on the last 1,500 observations at most."),
    "exp_dcor_title": _s("Corrélation de distance", "Distance correlation"),
    "exp_mi_title": _s("Information mutuelle (échelle de corrélation)", "Mutual information (correlation scale)"),
    "exp_depp_threshold": _s("Seuil à 95 %", "95% threshold"),
    "exp_depp_pearson": _s("|ρ| de Pearson, maximum sur ces décalages", "Pearson |ρ|, maximum over these lags"),
    "exp_depp_window": _s("Calculé sur les {n} dernières observations (sur {total})", "Computed on the last {n} observations (of {total})"),
    "exp_v_nonlinear_only": _s("lien non linéaire : Pearson ne le voit pas", "nonlinear link: Pearson misses it"),
    "exp_v_linear_too": _s("lien aussi visible en linéaire", "link also visible linearly"),
    "exp_v_no_link": _s("pas de lien simultané détecté par cette mesure", "no same-day link detected by this measure"),

    # --- dépendance non linéaire, matrice (onglet Dépendance)
    "exp_dep_title": _s("Dépendance non linéaire", "Nonlinear dependence"),
    "exp_dep_hint": _s(
        "Corrélation de distance : vaut 0 seulement si les séries sont indépendantes, quelle que soit la forme du lien (version corrigée "
        "du biais). Information mutuelle : information partagée, ramenée à l'échelle d'une corrélation (Linfoot) et calculée sur les rangs. "
        "Cases pleines : significatives après correction de Benjamini-Hochberg ; ce test suppose des séries sans mémoire et les grappes de "
        "volatilité le rendent un peu optimiste : confirmer un couple dans l'onglet « Lien entre deux actifs ». « Ce que Pearson ne voit pas » "
        "classe les couples par dépendance moins |ρ|.",
        "Distance correlation: 0 only if the series are independent, whatever the shape of the link (bias-corrected version). Mutual "
        "information: shared information, brought back to a correlation scale (Linfoot) and computed on ranks. Solid cells: significant "
        "after Benjamini-Hochberg correction; the test assumes memoryless series and volatility clustering makes it a little optimistic: "
        "confirm a pair in the \"Link between two assets\" tab. \"What Pearson misses\" ranks pairs by dependence minus |ρ|."),
    "exp_measure": _s("Mesure", "Measure"),
    "exp_m_dcor": _s("Corrélation de distance", "Distance correlation"),
    "exp_m_mi": _s("Information mutuelle", "Mutual information"),
    "exp_dep_strongest": _s("Les plus dépendants", "Most dependent"),
    "exp_dep_hidden": _s("Ce que Pearson ne voit pas", "What Pearson misses"),
    "exp_dep_col_pair": _s("Couple", "Pair"),
    "exp_dep_col_value": _s("Mesure", "Measure"),
    "exp_dep_col_pearson": _s("|ρ| Pearson", "Pearson |ρ|"),
    "exp_dep_col_gap": _s("Écart", "Gap"),
    "exp_dep_mean": _s("Dépendance moyenne", "Mean dependence"),
    "exp_dep_mean_pearson": _s("contre |ρ| moyen", "versus mean |ρ|"),
    "exp_dep_window": _s("Calculé sur les {n} dernières observations (sur {total})", "Computed on the last {n} observations (of {total})"),
    "exp_dep_no_hidden": _s("Aucun couple où la dépendance dépasse nettement la corrélation.",
                            "No pair where dependence clearly exceeds correlation."),

    # --- qui mène qui (onglet Dépendance)
    "exp_gm_title": _s("Qui mène qui", "Who leads whom"),
    "exp_gm_hint": _s(
        "Test de Granger de chaque couple (cause en ligne, effet en colonne), corrigé de Benjamini-Hochberg sur tous les sens testés. "
        "Conditionnelle : chaque actif est expliqué par le passé de TOUS les autres, ce qui écarte les chaînes (A → B → C n'affiche pas "
        "A → C). Par couple : un couple à la fois, chaînes comprises. Un marché qui clôture plus tôt (Tokyo avant New York) « mène » "
        "mécaniquement d'un jour sans que ce soit exploitable. C'est un pouvoir prédictif linéaire, jamais une cause économique.",
        "Granger test of every pair (cause in rows, effect in columns), Benjamini-Hochberg corrected across all directions tested. "
        "Conditional: each asset is explained by the past of ALL the others, which rules out chains (A → B → C does not show A → C). "
        "Pairwise: one pair at a time, chains included. A market that closes earlier (Tokyo before New York) mechanically \"leads\" by "
        "a day without being exploitable. This is linear predictive power, never an economic cause."),
    "exp_gm_on": _s("Série", "Series"),
    "exp_gm_on_returns": _s("Rendements", "Returns"),
    "exp_gm_on_abs": _s("Volatilité (|rendement|)", "Volatility (|return|)"),
    "exp_gm_scope": _s("Portée", "Scope"),
    "exp_gm_conditional": _s("Conditionnelle (liens directs)", "Conditional (direct links)"),
    "exp_gm_pairwise": _s("Par couple", "Pairwise"),
    "exp_gm_leaders": _s("Meneurs", "Leaders"),
    "exp_gm_out": _s("Mène", "Leads"),
    "exp_gm_in": _s("Suit", "Follows"),
    "exp_gm_net": _s("Solde", "Net"),
    "exp_gm_edges": _s("Liens significatifs", "Significant links"),
    "exp_gm_col_link": _s("Cause → effet", "Cause → effect"),
    "exp_gm_col_order": _s("Ordre", "Order"),
    "exp_gm_col_q": _s("p corrigée", "Adjusted p"),
    "exp_gm_col_gain": _s("Gain de variance", "Variance gain"),
    "exp_gm_none": _s("Aucun lien significatif après correction.", "No significant link after correction."),
    "exp_gm_summary": _s("{e} liens sur {t} sens testés", "{e} links out of {t} directions tested"),
    "exp_gm_cell": _s("{a} → {b} · p corrigée {q} · gain {g}", "{a} → {b} · adjusted p {q} · gain {g}"),
    "exp_gm_legend": _s("lien significatif (couleur plus franche = lien plus net)", "significant link (stronger color = clearer link)"),

    # --- onglet Multivarié : VAR, réponses impulsionnelles, décomposition de la variance, Johansen, VECM
    "exp_tab_multi": _s("Multivarié", "Multivariate"),
    "exp_tab_ask": _s("À la demande", "On demand"),
    "exp_ask_hint": _s("Études de quelques secondes, lancées au clic. Elles décrivent le passé : aucune ne prévoit la suite.",
                       "Studies that take a few seconds, run on click. They describe the past: none predicts what comes next."),
    "exp_ask_run": _s("Calculer", "Compute"),
    "exp_ask_kind": _s("Étude", "Study"),
    "exp_ask_k_bubble": _s("Phase explosive (bulle)", "Explosive phase (bubble)"),
    "exp_ask_k_threshold": _s("Écart qui se referme au-delà d'un seuil", "Gap that closes past a threshold"),
    "exp_ask_k_response": _s("Réponse de B après un choc de A", "Response of B after a shock to A"),
    "exp_ask_k_granger_time": _s("A aide-t-il à prévoir B, et quand ?", "Does A help predict B, and when?"),
    "exp_ask_k_contagion": _s("Contagion dans la sélection", "Spillovers within the selection"),
    "exp_ask_v_bubble_yes": _s("Phase explosive détectée", "Explosive phase detected"),
    "exp_ask_v_bubble_no": _s("Aucune phase explosive établie", "No explosive phase established"),
    "exp_ask_v_threshold_yes": _s("L'écart se referme surtout au-delà du seuil", "The gap mostly closes past the threshold"),
    "exp_ask_v_threshold_no": _s("Lien de long terme, mais pas de seuil établi", "Long-run link, but no threshold established"),
    "exp_ask_v_threshold_unlinked": _s("Pas de lien de long terme établi : seuil et vitesses ne se lisent pas", "No long-run link established: threshold and speeds cannot be read"),
    "exp_ask_v_response_after": _s("B continue de bouger après le jour du choc", "B keeps moving after the day of the shock"),
    "exp_ask_v_response_same_day": _s("B bouge le jour du choc, rien d'établi ensuite", "B moves on the day of the shock, nothing established after"),
    "exp_ask_v_response_none": _s("Aucune réponse établie", "No response established"),
    "exp_ask_v_granger_yes": _s("Lien établi à au moins une date", "Link established on at least one date"),
    "exp_ask_v_granger_no": _s("Aucun lien établi", "No link established"),
    "exp_ask_v_contagion_yes": _s("Contagion au-dessus du bruit", "Spillovers above the noise"),
    "exp_ask_v_contagion_no": _s("Contagion pas distincte du bruit", "Spillovers not distinct from noise"),
    "exp_ask_p_adj": _s("p corrigée ({n} tests possibles dans la sélection)", "adjusted p ({n} possible tests in the selection)"),
    "exp_ask_f_gsadf": _s("Statistique GSADF", "GSADF statistic"),
    "exp_ask_f_critical": _s("Seuil à 5 %", "5% threshold"),
    "exp_ask_f_n": _s("Observations", "Observations"),
    "exp_ask_f_coint_p": _s("p du lien de long terme", "Long-run link p"),
    "exp_ask_f_band": _s("Écart à partir duquel il se referme", "Gap from which it closes"),
    "exp_ask_f_half_in": _s("Demi-vie sous le seuil (périodes)", "Half-life below the threshold (periods)"),
    "exp_ask_f_half_out": _s("Demi-vie au-delà (périodes)", "Half-life past it (periods)"),
    "exp_ask_f_outside": _s("Temps passé au-delà", "Time spent past it"),
    "exp_ask_f_shock": _s("Taille du choc de A", "Size of the shock to A"),
    "exp_ask_f_last": _s("Réponse cumulée de B, 12 périodes après", "Cumulative response of B, 12 periods later"),
    "exp_ask_f_later_p": _s("p corrigée, à partir du lendemain", "Adjusted p, from the next period on"),
    "exp_ask_f_window": _s("Fenêtre (périodes)", "Window (periods)"),
    "exp_ask_f_total": _s("Indice de contagion", "Spillover index"),
    "exp_ask_f_floor": _s("Plancher de bruit", "Noise floor"),
    "exp_ask_s_stat": _s("Statistique", "Statistic"),
    "exp_ask_s_threshold": _s("Seuil à 5 % de chaque date", "5% threshold at each date"),
    "exp_ask_s_gap": _s("Écart (logarithme)", "Gap (log)"),
    "exp_ask_s_response": _s("Réponse", "Response"),
    "exp_ask_s_lower": _s("Bas à 90 %", "90% low"),
    "exp_ask_s_upper": _s("Haut à 90 %", "90% high"),
    "exp_ask_s_index": _s("Indice de contagion", "Spillover index"),
    "exp_ask_start": _s("Début", "Start"),
    "exp_ask_end": _s("Fin", "End"),
    "exp_ask_open": _s("en cours", "ongoing"),
    "exp_ask_change": _s("Variation", "Change"),
    "exp_ask_to": _s("Donné aux autres", "Given to others"),
    "exp_ask_from": _s("Reçu des autres", "Received from others"),
    "exp_ask_weekly": _s("Série longue : calcul sur les clôtures de fin de semaine.", "Long series: computed on end-of-week closes."),
    "exp_ask_n_bubble": _s("Le test dit que le cours a accéléré, pas qu'il va retomber. Environ une date sur vingt dépasse le seuil par hasard.",
                           "The test says the price accelerated, not that it will fall. About one date in twenty exceeds the threshold by chance."),
    "exp_ask_n_threshold": _s("Un écart refermé dans le passé peut rester ouvert. Frais et risque de rupture du lien ne sont pas comptés.",
                              "A gap that closed in the past can stay open. Costs and the risk of the link breaking are not counted."),
    "exp_ask_n_response": _s("Association datée, pas une cause : une même nouvelle peut faire bouger A et B.", "A dated association, not a cause: the same news can move both A and B."),
    "exp_ask_n_granger_time": _s("Environ une date sur vingt dépasse son seuil par hasard ; seules les suites d'au moins trois dates sont listées.",
                                 "About one date in twenty exceeds its threshold by chance; only runs of at least three dates are listed."),
    "exp_ask_n_contagion": _s("Même sans aucun lien, l'indice n'est pas nul : il ne se lit que contre le plancher de bruit.", "Even with no link the index is not zero: read it only against the noise floor."),
    "exp_var_title": _s("VAR : réponses à un choc et décomposition de la variance", "VAR: shock responses and variance decomposition"),
    "exp_var_hint": _s(
        "Le VAR relie chaque rendement à ses propres retards et à ceux des autres. Une réponse impulsionnelle montre l'effet d'un choc d'un écart-type "
        "sur une série. L'ordre des séries (celui de la sélection) compte : la première ne réagit pas à l'instant 0 aux chocs des suivantes.",
        "The VAR links each return to its own lags and to the others'. An impulse response shows the effect of a one-standard-deviation shock to one series. "
        "The order of the series (the selection order) matters: the first does not react at time 0 to shocks in the following ones."),
    "exp_var_lags": _s("Retards max", "Max lags"),
    "exp_var_periods": _s("Horizon", "Horizon"),
    "exp_var_shock": _s("Choc sur", "Shock to"),
    "exp_var_summary": _s("VAR({p}) · {n} observations · {stable}", "VAR({p}) · {n} observations · {stable}"),
    "exp_var_stable": _s("stable", "stable"),
    "exp_var_unstable": _s("instable (racine proche de 1 ou au-delà)", "unstable (root near or beyond 1)"),
    "exp_var_irf": _s("Réponse de {a} à un choc sur {b} (bande à 90 %)", "Response of {a} to a shock to {b} (90% band)"),
    "exp_var_fevd": _s("Part de la variance de l'erreur de prévision due à chaque choc (horizon {h})", "Share of forecast-error variance due to each shock (horizon {h})"),
    "exp_var_fevd_row": _s("Variance de", "Variance of"),
    "exp_joh_title": _s("Cointégration de Johansen et VECM", "Johansen cointegration and VECM"),
    "exp_joh_hint": _s(
        "Des séries de prix qui dérivent chacune peuvent rester liées : leur écart à une relation de long terme est stationnaire. Le test de la trace compte ces "
        "relations (le rang). Le VECM mesure alors à quelle vitesse l'écart se résorbe.",
        "Price series that each drift can stay linked: their gap to a long-run relation is stationary. The trace test counts these relations (the rank). "
        "The VECM then measures how fast the gap closes."),
    "exp_joh_det": _s("Terme déterministe", "Deterministic term"),
    "exp_joh_det_m1": _s("aucun", "none"), "exp_joh_det_0": _s("constante", "constant"), "exp_joh_det_1": _s("tendance linéaire", "linear trend"),
    "exp_joh_lags": _s("Retards (différences)", "Lags (differences)"),
    "exp_joh_rank_tested": _s("Rang testé (H0 : au plus)", "Rank tested (H0: at most)"), "exp_joh_trace": _s("Statistique de la trace", "Trace statistic"),
    "exp_joh_crit": _s("Valeur critique à 5 %", "5% critical value"), "exp_joh_reject": _s("Rejet", "Reject"),
    "exp_joh_v_rank": _s("Rang de cointégration retenu : {r} sur {n} séries.", "Cointegration rank chosen: {r} out of {n} series."),
    "exp_joh_v_none": _s("Aucune relation de long terme détectée (rang 0) : les séries dérivent sans lien durable.", "No long-run relation detected (rank 0): the series drift with no lasting link."),
    "exp_joh_v_full": _s("Rang plein : toutes les séries sont stationnaires en niveau (Johansen ne s'applique pas).", "Full rank: every series is stationary in levels (Johansen does not apply)."),
    "exp_joh_vector": _s("Relation de long terme (normalisée sur la première série)", "Long-run relation (normalized on the first series)"),
    "exp_vecm_speed": _s("Retour de l'écart vers la relation de long terme : {s} par période · demi-vie {h} périodes", "Gap closing toward the long-run relation: {s} per period · half-life {h} periods"),
    "exp_vecm_nohalf": _s("Retour de l'écart : {s} par période (pas de demi-vie : l'écart ne se résorbe pas de façon régulière)", "Gap closing: {s} per period (no half-life: the gap does not close steadily)"),
    "exp_vecm_alpha": _s("Vitesse d'ajustement de chaque série (α)", "Adjustment speed of each series (α)"),
    "exp_vecm_ect": _s("Écart à la relation de long terme (centré)", "Gap to the long-run relation (centered)"),
    "exp_dcc_title": _s("DCC-GARCH : corrélations dynamiques", "DCC-GARCH: dynamic correlations"),
    "exp_dcc_hint": _s(
        "Deux étapes (Engle, 2002) : un GARCH par série, puis une corrélation qui suit les chocs communs récents avec deux paramètres a et b. "
        "Comparée par le BIC à une corrélation constante (CCC). Lecture descriptive, estimée sur tout l'échantillon.",
        "Two steps (Engle, 2002): one GARCH per series, then a correlation that follows recent common shocks through two parameters a and b. "
        "Compared by BIC with a constant correlation (CCC). Descriptive reading, estimated on the whole sample."),
    "exp_dcc_model": _s("GARCH de chaque série", "GARCH of each series"),
    "exp_dcc_m_garch": _s("GARCH(1,1)", "GARCH(1,1)"), "exp_dcc_m_gjr": _s("GJR-GARCH", "GJR-GARCH"),
    "exp_dcc_dist": _s("Loi des innovations", "Innovation distribution"),
    "exp_dcc_d_normal": _s("normale", "normal"), "exp_dcc_d_t": _s("Student", "Student"),
    "exp_dcc_window": _s("Fenêtre glissante comparée", "Rolling window compared"),
    "exp_dcc_run": _s("Estimer le DCC", "Estimate the DCC"),
    "exp_dcc_v_dynamic": _s("Corrélations dynamiques : le DCC bat la corrélation constante (ΔBIC = {d}).", "Dynamic correlations: the DCC beats the constant correlation (ΔBIC = {d})."),
    "exp_dcc_v_constant": _s("Pas de dynamique démontrée : la corrélation constante suffit (ΔBIC = {d}).", "No dynamics shown: the constant correlation is enough (ΔBIC = {d})."),
    "exp_dcc_ab": _s("a = {a} · b = {b} · a + b = {p}", "a = {a} · b = {b} · a + b = {p}"),
    "exp_dcc_halflife": _s("demi-vie d'un choc de corrélation : {h} périodes", "half-life of a correlation shock: {h} periods"),
    "exp_dcc_on_bound": _s("a + b touche la borne de stationnarité : la corrélation est presque intégrée.", "a + b hits the stationarity bound: the correlation is nearly integrated."),
    "exp_dcc_b_unidentified": _s("a ≈ 0 : la corrélation ne bouge pas, b n'est alors pas identifié (pas d'erreur-type).", "a ≈ 0: the correlation does not move, so b is not identified (no standard error)."),
    "exp_dcc_se_note": _s("Erreurs-types conditionnelles à la première étape : elles ignorent l'incertitude des GARCH univariés.",
                          "Standard errors conditional on the first step: they ignore the uncertainty of the univariate GARCH fits."),
    "exp_dcc_not_converged": _s("L'optimisation n'a pas convergé : {m}", "The optimization did not converge: {m}"),
    "exp_dcc_univ": _s("Première étape : GARCH de chaque série", "First step: GARCH of each series"),
    "exp_dcc_col_series": _s("Série", "Series"), "exp_dcc_col_pers": _s("Persistance", "Persistence"), "exp_dcc_col_conv": _s("Convergence", "Convergence"),
    "exp_dcc_conv_yes": _s("oui", "yes"), "exp_dcc_conv_no": _s("non", "no"),
    "exp_dcc_col_param": _s("Paramètre", "Parameter"), "exp_dcc_col_value": _s("Valeur", "Value"), "exp_dcc_col_se": _s("Erreur-type", "Std. error"),
    "exp_dcc_pairs": _s("Corrélation par paire", "Correlation by pair"),
    "exp_dcc_col_pair": _s("Paire", "Pair"), "exp_dcc_col_mean": _s("Moyenne", "Mean"), "exp_dcc_col_min": _s("Min", "Min"), "exp_dcc_col_max": _s("Max", "Max"),
    "exp_dcc_col_last": _s("Dernière", "Last"), "exp_dcc_col_next": _s("Prévue demain", "Forecast for tomorrow"), "exp_dcc_col_uncond": _s("Long terme", "Long run"),
    "exp_dcc_pair_chart": _s("Corrélation {a} × {b}", "Correlation {a} × {b}"),
    "exp_dcc_s_dcc": _s("DCC", "DCC"), "exp_dcc_s_rolling": _s("glissante {w} périodes", "rolling {w} periods"),
    "exp_dcc_matrix_last": _s("Matrice de corrélation du dernier jour", "Correlation matrix on the last day"),
    "exp_dcc_matrix_next": _s("Matrice prévue pour la période suivante", "Matrix forecast for the next period"),
    # --- copules (QT48) et indice de queue (QT50)
    "exp_cancelled": _s("Calcul annulé : un réglage a changé. Relance-le pour voir le résultat.", "Computation cancelled: a setting changed. Run it again to see the result."),
    "exp_cop_title": _s("Krachs communs : trois copules comparées", "Joint crashes: three copulas compared"),
    "exp_cop_hint": _s(
        "Une copule décrit le lien entre deux actifs, sans la forme de chacun. La gaussienne suppose que les krachs communs disparaissent à l'extrême ; celle "
        "de Student les garde en baisse et en hausse, celle de Clayton en baisse seulement. Le BIC le plus petit décrit le mieux les données. Lecture "
        "descriptive : les dates sont supposées indépendantes, alors que les krachs se suivent.",
        "A copula describes the link between two assets, without the shape of each. The Gaussian one assumes joint crashes vanish in the extreme; the Student "
        "one keeps them in falls and rises, the Clayton one in falls only. The smallest BIC describes the data best. Descriptive reading: dates are assumed "
        "independent, whereas crashes cluster."),
    "exp_cop_v_student": _s("Les extrêmes restent liés, en baisse comme en hausse : {l} des jours extrêmes seraient communs à la limite (Student).",
                            "Extremes stay linked, in falls and rises alike: {l} of extreme days would be shared in the limit (Student)."),
    "exp_cop_v_clayton": _s("Les fortes baisses restent liées, pas les fortes hausses : {l} des pires jours seraient communs à la limite (Clayton).",
                            "Large falls stay linked, large rises do not: {l} of the worst days would be shared in the limit (Clayton)."),
    "exp_cop_v_gaussian": _s("Rien de plus que la corrélation : la copule gaussienne suffit, sans lien propre aux extrêmes.",
                             "Nothing beyond correlation: the Gaussian copula is enough, with no link specific to extremes."),
    "exp_cop_v_no_link": _s("Aucun lien mesurable entre les deux actifs.", "No measurable link between the two assets."),
    "exp_cop_family": _s("Copule", "Copula"), "exp_cop_params": _s("Paramètres", "Parameters"),
    "exp_cop_low": _s("Baisses liées à la limite", "Linked falls in the limit"), "exp_cop_high": _s("Hausses liées à la limite", "Linked rises in the limit"),
    "exp_cop_joint": _s("Baisses communes prévues au seuil de {q}", "Joint falls implied at the {q} threshold"),
    "exp_cop_f_gaussian": _s("Gaussienne", "Gaussian"), "exp_cop_f_student": _s("Student", "Student"), "exp_cop_f_clayton": _s("Clayton", "Clayton"),
    "exp_cop_na": _s("sans objet : lien négatif ou nul", "not applicable: negative or no link"),
    "exp_cop_seen": _s("Observé au seuil de {q} : {l} de baisses communes, {u} de hausses communes ({n} jours)", "Observed at the {q} threshold: {l} joint falls, {u} joint rises ({n} days)"),
    "exp_hill_title": _s("Indice de queue", "Tail index"),
    "exp_hill_hint": _s(
        "Plus l'indice est petit, plus les mouvements extrêmes sont fréquents. Sous 4, le coefficient d'aplatissement (kurtosis) d'un échantillon ne veut plus "
        "rien dire ; sous 2, la volatilité non plus. L'estimation est corrigée de son biais (Huisman). L'intervalle annoncé à 95 % a contenu la vraie valeur "
        "dans 79 à 93 % des simulations : il est un peu trop étroit.",
        "The smaller the index, the more frequent the extreme moves. Below 4, a sample's kurtosis no longer means anything; below 2, neither does volatility. "
        "The estimate is bias-corrected (Huisman). The interval stated at 95% contained the true value in 79 to 93% of simulations: it is slightly too narrow."),
    "exp_hill_side": _s("Côté", "Side"), "exp_hill_lower": _s("baisses", "falls"), "exp_hill_upper": _s("hausses", "rises"),
    "exp_hill_alpha": _s("Indice", "Index"), "exp_hill_ci": _s("Intervalle à 95 %", "95% interval"), "exp_hill_raw": _s("Hill non corrigé", "Uncorrected Hill"),
    "exp_hill_k": _s("Valeurs au-delà du seuil", "Values beyond the threshold"), "exp_hill_read": _s("Lecture", "Reading"),
    "exp_hill_v_heavy": _s("queue épaisse (indice sous 4)", "heavy tail (index below 4)"), "exp_hill_v_light": _s("queue modérée (indice au-dessus de 4)", "moderate tail (index above 4)"),
    "exp_hill_v_uncertain": _s("non tranché", "undecided"), "exp_hill_v_unknown": _s("intervalle non calculable", "interval not available"),
    "exp_dcc_max_pairs": _s("Graphiques limités aux {k} premières paires ; le tableau les donne toutes.", "Charts limited to the first {k} pairs; the table lists them all."),

    # --- choix des actifs, historique, affichages et vue d'ensemble (2026-12-25)
    "exp_tab_overview": _s("Vue d'ensemble", "Overview"),
    "exp_pick_open": _s("Choisir les actifs", "Choose assets"),
    "exp_view": _s("Affichage", "View"),
    "exp_end": _s("Fin (vide : dernière cotation)", "End (empty: latest quote)"),
    "exp_more": _s("Plus de réglages", "More settings"),
    "exp_auto": _s("Recalculer dès qu'un réglage change", "Recompute as soon as a setting changes"),
    "exp_group_all": _s("Tout cocher", "Tick all"),
    "exp_group_none": _s("Tout décocher", "Untick all"),
    "exp_filter_none": _s("Aucun actif ne correspond.", "No matching asset."),
    "exp_too_many": _s("{n} actifs choisis : {max} au plus. Retires-en quelques-uns.", "{n} assets selected: {max} at most. Remove a few."),
    "exp_need_two": _s("Cet onglet compare des actifs : choisis-en au moins deux.", "This tab compares assets: pick at least two."),
    "exp_swap": _s("Inverser A et B", "Swap A and B"),
    "exp_fav_add": _s("Garder en favori", "Add to favourites"),
    "exp_fav_on": _s("En favori", "Favourite"),
    "exp_copy_link": _s("Copier le lien", "Copy link"),
    "exp_copied": _s("Lien copié", "Link copied"),
    "exp_copy_failed": _s("Copie impossible", "Copy failed"),
    "exp_history": _s("Historique", "History"),
    "exp_history_filter": _s("Chercher un actif ou un nom", "Search an asset or a name"),
    "exp_history_clear": _s("Effacer (sauf favoris)", "Clear (keep favourites)"),
    "exp_history_cleared": _s("Historique effacé, favoris gardés.", "History cleared, favourites kept."),
    "exp_history_empty": _s("Chaque exploration lancée s'ajoute ici toute seule.", "Every exploration you run is added here on its own."),
    "exp_history_nomatch": _s("Aucune exploration ne correspond.", "No matching exploration."),
    "exp_rename": _s("Renommer", "Rename"),
    "exp_delete": _s("Supprimer", "Delete"),
    "exp_deleted": _s("Exploration supprimée.", "Exploration deleted."),
    "exp_undo": _s("Annuler", "Undo"),
    "exp_question": _s("Que veux-tu savoir ?", "What do you want to know?"),
    "exp_question_none": _s("Choisir une question…", "Choose a question…"),
    "exp_q_perf": _s("Lequel a le mieux marché ?", "Which one did best?"),
    "exp_q_together": _s("Lesquels bougent ensemble ?", "Which ones move together?"),
    "exp_q_stable": _s("Leur lien est-il stable dans le temps ?", "Is their link stable over time?"),
    "exp_q_risk": _s("Lequel est le plus risqué ?", "Which one is riskiest?"),
    "exp_q_leads": _s("A annonce-t-il B ?", "Does A lead B?"),
    "exp_q_leader": _s("Qui mène les autres ?", "Who leads the others?"),
    "exp_q_spread": _s("L'écart entre A et B se referme-t-il ?", "Does the gap between A and B close?"),
    "exp_q_crash": _s("Chutent-ils en même temps ?", "Do they crash together?"),
    "exp_q_trend": _s("Les mouvements se prolongent-ils ?", "Do moves persist?"),
    "exp_q_factor": _s("Un seul facteur explique-t-il tout ?", "Does a single factor explain it all?"),
    "exp_q_season": _s("Y a-t-il un jour ou un mois favorable ?", "Is there a good day or month?"),
    "exp_size": _s("Taille des graphiques", "Chart size"),
    "exp_size_compact": _s("Compacte", "Compact"),
    "exp_size_normal": _s("Normale", "Normal"),
    "exp_size_large": _s("Grande", "Large"),
    "exp_pins": _s("Résultats gardés pour comparer", "Results kept to compare"),
    "exp_pin": _s("Garder pour comparer", "Keep to compare"),
    "exp_pinned": _s("Gardé en haut de page", "Kept at the top"),
    "exp_pin_drop": _s("Retirer", "Remove"),
    "exp_view_map": _s("Carte", "Map"),
    "exp_view_rank": _s("Classement", "Ranking"),
    "exp_order": _s("Ordre", "Order"),
    "exp_order_cluster": _s("Par ressemblance", "By similarity"),
    "exp_order_selection": _s("Ma sélection", "My selection"),
    "exp_order_alpha": _s("Alphabétique", "Alphabetical"),
    "exp_only": _s("Actif", "Asset"),
    "exp_only_all": _s("Tous", "All"),
    "exp_min": _s("Masquer les liens faibles", "Hide weak links"),
    "exp_values": _s("Chiffres", "Figures"),
    "exp_rank_none": _s("Aucun couple au-dessus de ce seuil.", "No pair above this threshold."),
    "exp_rank_strength": _s("Force", "Strength"),
    "exp_rank_sig": _s("Test corrigé", "Corrected test"),
    "exp_rank_cap": _s("Les {n} liens les plus forts sur {total}.", "The {n} strongest links out of {total}."),
    "exp_cell_help": _s(
        "Survole une case pour la lire, clique pour étudier le couple (clavier : flèches puis Entrée).",
        "Hover a cell to read it, click to study the pair (keyboard: arrows, then Enter)."),
    "exp_open_pair": _s("Étudier ce couple", "Study this pair"),
    "exp_focus": _s("Mettre en avant", "Highlight"),
    "exp_focus_none": _s("Aucun", "None"),
    "exp_ov_rebased": _s("Base 100", "Rebased to 100"),
    "exp_ov_level": _s("Niveau (cours ou taux)", "Level (price or rate)"),
    "exp_ov_drawdown": _s("Baisse depuis le plus haut", "Drawdown from peak"),
    "exp_ov_vol": _s("Volatilité glissante", "Rolling volatility"),
    "exp_ov_last": _s("Dernier niveau", "Last level"),
    "exp_ov_total": _s("Performance", "Performance"),
    "exp_ov_cagr": _s("Par an", "Per year"),
    "exp_ov_map": _s("Rendement et risque", "Return and risk"),
    "exp_ov_step": _s(
        "courbe allégée : une date sur {k}, le tableau utilise toutes les dates",
        "thinned curve: one date in {k}, the table uses every date"),
    "exp_ov_skipped": _s(
        "Sans objet ici (ce ne sont pas des prix) : {s}. La vue « Niveau » les montre.",
        "Not applicable here (not prices): {s}. The \"Level\" view shows them."),
    "exp_ov_hint": _s(
        "Les courbes partent de la première date commune à tous les actifs. Clique sur un nom du tableau ou un point du nuage pour le mettre en avant, sur la légende pour cacher une courbe ; le graphique a ses propres boutons (échelle logarithmique, plein écran, image, données).",
        "Curves start on the first date common to all assets. Click a name in the table or a dot to highlight it, a legend entry to hide a curve; the chart has its own buttons (log scale, full screen, image, data)."),
    "exp_dot_help": _s("Survole un point pour le lire.", "Hover a dot to read it."),
    "exp_scatter_title": _s("Nuage de points", "Scatter plot"),
    "exp_scatter_hint": _s(
        "Un point par date : rendement de A en abscisse, de B en ordonnée, avec la droite des moindres carrés ; le plus gros point est la dernière date. Avec un décalage de 1, on lit le rendement de B le lendemain de celui de A.",
        "One dot per date: return of A across, of B up, with the least-squares line; the largest dot is the latest date. With a lag of 1, B's return is read the day after A's."),
    "exp_scatter_lag": _s("Décalage de A", "Lag of A"),
    "exp_scatter_before": _s("({k} périodes avant)", "({k} periods earlier)"),
    "exp_scatter_slope": _s("pente", "slope"),
    "exp_scatter_shown": _s("{n} points affichés", "{n} dots shown"),
}
