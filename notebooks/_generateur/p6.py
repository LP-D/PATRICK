# %% [markdown]
# ## 18. Et si on suivait ces prévisions ?
#
# On simule un produit coté qui suit les contrats à terme sur le VIX à court terme (VIXY, coté depuis 2011) : acheté si le modèle prévoit une hausse, vendu à découvert s'il prévoit une baisse.
#
# Trois précautions absentes des anciens calculs :
#
# - la position décidée à la clôture d'un jour ne touche que le rendement **du lendemain** (l'ancienne simulation de portefeuille lui attribuait celui du jour même, déjà connu) ;
# - le modèle prévoit **tous les jours**. Retirer les jours plats, comme avant, suppose de savoir à l'avance qu'ils seront plats ;
# - les frais sont comptés : 0,10 % par unité échangée et 3 % par an pour la vente à découvert (hypothèses).
#
# Le **ratio de Sharpe** rapporte le rendement moyen à son risque. La **perte maximale** est la plus forte baisse depuis un sommet. Le VIXY perd de la valeur presque en continu : vendre en permanence est donc la vraie règle de comparaison.

# %%
ETF = BRUT['ohlc']['VIXY']['Close'].dropna().reindex(PAN.index); R_ETF = ETF.pct_change(fill_method=None); R_SPY = PAN['SPY'].pct_change(fill_method=None)
def nette(pos, r): return (pos.shift(1) * r - CFG['couts'] * pos.diff().abs().shift(1).fillna(0) - .03 / 252 * pos.shift(1).clip(upper=0).abs()).dropna()
def perf(r, graine=SEED):
    c = (1 + r).cumprod(); sh = lambda x: x.mean() / x.std() * 252 ** .5 if x.std() > 0 else np.nan; g = np.random.default_rng(graine); v = r.values; b = [sh(v[blocs(len(v), 20, g)]) for _ in range(CFG['tirages_bootstrap'])]; q = np.percentile(b, [2.5, 97.5])
    return {'Sharpe': sh(r), 'Sharpe, IC 95 %': f'[{fr(q[0], 2)} ; {fr(q[1], 2)}]', 'rendement annualisé': c.iloc[-1] ** (252 / len(r)) - 1 if c.min() > 0 else -1., 'volatilité': r.std() * 252 ** .5, 'perte maximale': (c / c.cummax()).min() - 1, 'jours gagnants': (r > 0).mean()}
PREV = {5: PREV_REF, **{h: evaluer(h=h, garder=True)[1] for h in (1, 3)}}; L, COURBES = [], {}
debut = max(ETF.first_valid_index(), PAN.index[COUPES[0]])
for h in (1, 3, 5):
    s = pd.Series(np.where(PREV[h][CLASSES].values.argmax(1) >= 2, 1., -1.), PREV[h].index).loc[debut:]; COURBES[f'modèle, horizon {h} j'] = nette(s.rolling(h, min_periods=1).mean(), R_ETF)
reg = -np.sign(VAR['vix_vs_moy20'].astype(float)).loc[debut:]; COURBES['règle : VIX contre sa moyenne 20 j'] = nette(reg.rolling(5, min_periods=1).mean(), R_ETF)
un = pd.Series(1., PAN.loc[debut:].index); COURBES['toujours vendeur'] = nette(-un, R_ETF); COURBES['toujours acheteur'] = nette(un, R_ETF)
ret5 = COURBES['modèle, horizon 5 j']; s = pd.Series(np.where(PREV[5][CLASSES].values.argmax(1) >= 2, 1., -1.), PREV[5].index).loc[debut:].rolling(5, min_periods=1).mean(); COURBES['modèle 5 j, exécuté un jour plus tard'] = nette(s.shift(1).dropna(), R_ETF)
STRAT = pd.DataFrame({n: perf(r) for n, r in COURBES.items()}).T; display(STRAT.map(lambda x: x if isinstance(x, str) else round(x, 3)))
fig, ax = plt.subplots(figsize=(9, 3.4))
for (n, c) in (('modèle, horizon 5 j', BLEU), ('règle : VIX contre sa moyenne 20 j', ORANGE), ('toujours vendeur', AQUA)): r = COURBES[n]; ax.plot((1 + r.clip(lower=-.99)).cumprod(), color=c, label=n, lw=1.5)
ax.set_yscale('log'); ax.set_ylabel('valeur de 1 investi (échelle log)'); ax.set_title('Simulation sur VIXY, frais compris'); ax.legend(); plt.show()
note('*Historique* (VXX, sans décalage d\'exécution complet et sans les jours plats) : Sharpe −0,154 à 1 jour, −0,242 à 3 jours, +0,435 à 5 jours.')

# %% [markdown]
# ### Portefeuille à trois poches
#
# L'ancien notebook de portefeuille réunissait trois règles à parts égales. Le modèle servait de garde-fou :
#
# - **portage** (*carry*) : vendre le VIXY quand le VIX à 3 mois est au-dessus du VIX ; le modèle coupe la position s'il prévoit une forte hausse ;
# - **tendance** : suivre le S&P 500 selon sa moyenne sur 200 jours ; le modèle réduit de moitié s'il prévoit un fort mouvement ;
# - **marché calme** : prendre le contre-pied des 5 derniers jours quand le VIX est bas ; le modèle désactive la poche s'il prévoit un fort mouvement.
#
# La **VaR** à 95 % est la perte dépassée un jour sur vingt. L'**ES** (*expected shortfall*) est la perte moyenne ces jours-là.

# %%
J = PREV[5].loc[debut:]; cl5 = J[CLASSES].values.argmax(1); fort, upf = np.isin(cl5, [0, 3]), cl5 == 3; idx = J.index; px = PAN['SPY']
contango = (PAN['IDX_VIX'] / PAN['IDX_VIX3M'] < 1).reindex(idx).values if 'IDX_VIX3M' in PAN else np.zeros(len(idx), bool)
tend = np.sign(px - px.rolling(200).mean()).reindex(idx).values; contre = -np.sign(px.pct_change(5)).reindex(idx).values; calme = (J.reg == 0).values; S_ = lambda a: pd.Series(np.asarray(a, float), idx)
POCHES = {'portage': (R_ETF, S_(-1. * contango), S_(-1. * (contango & ~upf))), 'tendance': (R_SPY, S_(tend), S_(tend * np.where(fort, .5, 1))), 'marché calme': (R_SPY, S_(contre * calme), S_(contre * (calme & ~fort)))}
sans = pd.DataFrame({n: nette(a, r) for n, (r, a, b) in POCHES.items()}).dropna(); avec = pd.DataFrame({n: nette(b, r) for n, (r, a, b) in POCHES.items()}).dropna(); PF = {'portefeuille avec modèle': avec.mean(axis=1), 'portefeuille sans modèle': sans.mean(axis=1), 'S&P 500 conservé (SPY)': R_SPY.loc[avec.index], **{f'poche {n}, avec modèle': avec[n] for n in avec}, **{f'poche {n}, sans modèle': sans[n] for n in sans}}
T_PF = pd.DataFrame({n: {**perf(r), 'VaR 95 %': r.quantile(.05), 'ES 95 %': r[r <= r.quantile(.05)].mean(), 'VaR 99 %': r.quantile(.01), 'ES 99 %': r[r <= r.quantile(.01)].mean()} for n, r in PF.items()}).T; display(T_PF.map(lambda x: x if isinstance(x, str) else round(x, 3)))
a, b = PF['portefeuille avec modèle'], PF['portefeuille sans modèle']; g = np.random.default_rng(SEED); sh = lambda x: x.mean() / x.std() * 252 ** .5; dS = np.percentile([sh(a.values[j]) - sh(b.values[j]) for j in (blocs(len(a), 20, g) for _ in range(CFG['tirages_bootstrap']))], [2.5, 97.5])
note(f"Apport du modèle au ratio de Sharpe : {fr(sh(a) - sh(b), 2)}, intervalle à 95 % [{fr(dS[0], 2)} ; {fr(dS[1], 2)}]. " + ("L'intervalle contient zéro : l'apport n'est pas établi." if dS[0] <= 0 <= dS[1] else "L'intervalle ne contient pas zéro."))
note('*Historique*, faussé par l\'erreur de date et donc à ne pas citer : Sharpe 1,007 avec modèle, 1,111 sans.')

# %% [markdown]
# ## 19. Comportement pendant les crises
#
# Pour chaque crise, le modèle apprend uniquement sur ce qui la précède, puis prévoit pendant la crise. Les périodes sont courtes : un écart de quelques points n'y a pas de sens statistique.

# %%
CRISES = {'Crise financière 2008': ('2008-09-01', '2009-03-31'), 'Dette européenne 2011': ('2011-07-01', '2011-12-31'), 'Covid 2020': ('2020-02-15', '2020-05-31'), 'Hausse des taux 2022': ('2022-01-01', '2022-10-31'), 'Banques régionales 2023': ('2023-03-01', '2023-05-31'), 'Débouclage du yen 2024': ('2024-07-15', '2024-09-30'), 'Droits de douane 2025': ('2025-03-01', '2025-05-31')}
L = []
for n, (a, b) in CRISES.items():
    ia, ib = PAN.index.searchsorted(pd.Timestamp(a)), PAN.index.searchsorted(pd.Timestamp(b), side='right')
    X = VAR if ia >= COUPES[0] else construire_variables(PAN, ia)[0]                                    # crise antérieure au premier pli : paramètres réestimés avant elle
    p = Pli(CFG['h_ref'], 1, X=X, coupes=[ia, ib]); s = classement(p, SOCLE, f'crise {n}')[:CFG['n_ref']]; A, g = p.mat(s); P = proba4(modele('RandomForest').fit(*reequilibrer(A, p.y_tr)), g(p.i_te)); sc = scores(p.y_te, P.argmax(1), P[:, 2:].sum(1)); r = -np.nan_to_num(X['vix_vs_moy20'].values[p.i_te])
    L.append({'crise': n, 'jours': len(p.i_te), 'VIX maximal': VIX.iloc[ia:ib].max(), 'F1_dir': sc['F1_dir'], 'AUC_dir': sc['AUC_dir'], 'F1_UP_FORT': sc['F1_UP_FORT'], 'F1_dir, règle de la moyenne 20 j': scores(p.y_te, np.where(r > 0, 2, 1))['F1_dir']})
CRISE = pd.DataFrame(L).set_index('crise'); display(CRISE.round(3))

# %% [markdown]
# ## 20. Prévision au dernier jour disponible
#
# Le modèle de référence est réentraîné sur tout l'historique dont l'issue est connue, puis appliqué au dernier jour. À lire avec la fiabilité mesurée plus haut.

# %%
N = len(PAN); L = []
for h in CFG['horizons']:
    p = Pli(h, 1, coupes=[N, N]); s = classement(p, SOCLE, 'final')[:CFG['n_ref']]; A, g = p.mat(s); P = proba4(modele('RandomForest').fit(*reequilibrer(A, p.y_tr)), g(np.array([N - 1])))[0]
    L.append({'horizon (jours)': h, 'classe la plus probable': CLASSES[P.argmax()], 'probabilité de hausse': P[2:].sum(), **dict(zip(CLASSES, P)), 'AUC mesurée en walk-forward': PAR_H[h].AUC_dir.mean()})
print(f'Dernière séance : {PAN.index[-1]:%d/%m/%Y}, VIX = {VIX.iloc[-1]:.2f}, régime {REGIMES[int(p.c.reg.iloc[-1])]}'); display(pd.DataFrame(L).set_index('horizon (jours)').round(3))

# %% [markdown]
# ## 21. Synthèse
#
# Toutes les expériences du notebook, avec le verdict calculé selon une règle fixée d'avance : « améliore » ou « dégrade » exige un écart moyen d'au moins 0,005 et le même signe dans presque tous les plis.
#
# Avec 5 plis, une modification sans aucun effet gagne au moins 4 plis sur 5 environ une fois sur cinq (19 %), avant de compter l'exigence sur la taille de l'écart. Sur plusieurs dizaines d'essais, quelques « améliore » apparaissent donc par chance.

# %%
SYN = pd.DataFrame(REGISTRE); SYN.to_csv(SORTIES / 'synthese_vix.csv', index=False)
display(SYN.groupby('partie', sort=False).verdict.value_counts().unstack(fill_value=0))
print('Essais classés « améliore » :'); display(SYN[(SYN.verdict == 'améliore')].sort_values('écart F1_dir', ascending=False)[['partie', 'essai', 'F1_dir', 'comparateur', 'écart F1_dir', 'plis gagnés']].round(4).reset_index(drop=True))
H = SYN[SYN.historique != '']; print('Historique et recalculé, côte à côte :')
with pd.option_context('display.max_colwidth', 90, 'display.max_rows', 200): display(H[['partie', 'essai', 'historique', 'F1_dir', 'verdict']].rename(columns={'F1_dir': 'recalculé (F1_dir)'}).round(4).reset_index(drop=True))
Q = SYN[SYN.partie.isin([P7, P9, P10, P11, P15])].sort_values('écart F1_dir'); Q = Q[Q['écart F1_dir'] > -.08]
fig, ax = plt.subplots(figsize=(9, .19 * len(Q) + 1)); co = Q.verdict.map({'améliore': BLEU, 'dégrade': ORANGE, 'non concluant': '#b5b5b5'}); ax.hlines(range(len(Q)), 0, Q['écart F1_dir'], color=co, lw=2); ax.scatter(Q['écart F1_dir'], range(len(Q)), color=co, s=28, zorder=3)
ax.set_yticks(range(len(Q)), [e if len(e) < 52 else e[:50] + '…' for e in Q.essai], fontsize=7.5); ax.axvline(0, color='#c2c2c2', lw=1); ax.grid(axis='y', visible=False); ax.set_xlabel('écart de F1_dir avec le comparateur'); ax.set_title('Effet de chaque essai à 5 jours')
for v, c in (('améliore', BLEU), ('non concluant', '#b5b5b5'), ('dégrade', ORANGE)): ax.scatter([], [], color=c, label=v)
ax.legend(loc='lower right'); plt.show()

# %% [markdown]
# ### Les 7 435 modèles du panel historique
#
# La recherche a entraîné des milliers de modèles, dont les scores sont conservés dans `reference/vix_models_metadata.parquet`. Le meilleur de 7 435 modèles paraît toujours bon, même si aucun n'a d'avantage réel. La valeur centrale est plus instructive que le maximum.
# Tous ces scores utilisent l'ancien alignement des données.

# %%
M = pd.read_parquet(DOSSIER / 'reference' / 'vix_models_metadata.parquet'); ML = M[~M.is_dl.astype(bool)]
display(pd.DataFrame({'modèles': M.groupby('horizon').size(), 'médiane F1_dir': M.groupby('horizon').F1_dir.median(), '90ᵉ centile': M.groupby('horizon').F1_dir.quantile(.9), 'maximum': M.groupby('horizon').F1_dir.max()}).round(4))
fig, axs = plt.subplots(1, 2, figsize=(10, 3), sharey=True)
for a, c, o in ((axs[0], 'algo', ML.algo.value_counts().index[:8]), (axs[1], 'regime', ['GLOBAL', 'CALM', 'NORMAL', 'STRESS'])):
    o = [x for x in o if (ML[c] == x).any()]; bp = a.boxplot([ML.F1_dir[ML[c] == x].dropna() for x in o], vert=False, showfliers=False, patch_artist=True, medianprops=dict(color=ENCRE)); [b.set(facecolor='#cce3fd', edgecolor=BLEU) for b in bp['boxes']]; a.set_title(f'F1_dir historique par {"algorithme" if c == "algo" else "régime"}'); a.axvline(.5, color='#c2c2c2', lw=1)
    if a is axs[0]: a.set_yticks(range(1, len(o) + 1), o)
    else:
        for i, x in enumerate(o): a.text(a.get_xlim()[0], i + 1.32, x, fontsize=8, color=GRIS)
plt.tight_layout(); plt.show()

# %% [markdown]
# ### Conclusions, calculées à partir des résultats ci-dessus

# %%
r_ = lambda e, p=None: next(x for x in REGISTRE if x['essai'].startswith(e) and (p is None or x['partie'] == p)); nb = lambda P: (sum(x['verdict'] == 'améliore' for x in REGISTRE if x['partie'] == P), sum(1 for x in REGISTRE if x['partie'] == P))
dl_best = max((x for x in REGISTRE if x['partie'] == P16), key=lambda x: x['F1_dir']); h_auc = max(PAR_H, key=lambda h: PAR_H[h].AUC_dir.mean()); T = []
T.append(f"**Un signal existe, mais il est modeste.** La référence obtient un F1_dir de {fr(REF.F1_dir.mean())} et une AUC de {fr(REF.AUC_dir.mean())} (0,50 : hasard). La probabilité d'obtenir ce score par hasard est de {fr(P_HASARD, 4)}.")
T.append(f"**Il vient surtout du retour à la moyenne.** La meilleure règle simple, « {MEILLEURE_REGLE['essai']} », obtient {fr(MEILLEURE_REGLE['F1_dir'])}. L'avantage de la forêt aléatoire sur une régression logistique à deux variables " + ("n'est pas établi." if IC_ECART[0] <= 0 <= IC_ECART[1] else "est net."))
T.append(f"**Le chiffre de 0,61 du rapport reposait en partie sur des données révisées.** Avec la même préparation, ce notebook retrouve {fr(EPOQUE.F1_dir.mean())}. Avec les valeurs du NFCI et du STLFSI réellement connues à l'époque, il tombe à {fr(PREMIERE.F1_dir.mean())}.")
T.append(f"**Horizon.** La meilleure AUC est obtenue à {h_auc} jours ({fr(PAR_H[h_auc].AUC_dir.mean())}), contre {fr(PAR_H[1].AUC_dir.mean())} à 1 jour.")
T.append(f"**Le choix de l'algorithme compte peu.** L'algorithme élu sur les plis 1 à 3 ({ELU}) finit {RANG_V}ᵉ sur {len(S9)} aux plis 4 et 5.")
for P, n in ((P11, 'Variables ajoutées ou retirées'), (P15, 'Ensembles et réglages')): a, b = nb(P); T.append(f"**{n}** : {a} essai(s) sur {b} classé(s) « améliore ».")
T.append(f"**Apprentissage profond.** Le meilleur réseau ({dl_best['essai']}) obtient {fr(dl_best['F1_dir'])}, contre {fr(dl_best['comparateur'])} pour la forêt aléatoire sur les mêmes plis ({dl_best['verdict']}).")
T.append(f"**Les fortes hausses restent mal reconnues.** Le F1_UP_FORT de la référence est de {fr(REF.F1_UP_FORT.mean())}, contre {fr(REF.F1_DOWN_FORT.mean())} pour les fortes baisses.")
T.append(f"**Stratégie.** À 5 jours, frais compris, le ratio de Sharpe simulé est de {fr(STRAT.loc['modèle, horizon 5 j', 'Sharpe'], 2)} {STRAT.loc['modèle, horizon 5 j', 'Sharpe, IC 95 %']}, contre {fr(STRAT.loc['toujours vendeur', 'Sharpe'], 2)} pour une vente permanente. Une simulation ne garantit rien pour l'avenir.")
note('\n'.join(f'{i}. {t}' for i, t in enumerate(T, 1))); print(f'Durée totale : {(time.time() - T_DEBUT) / 60:.0f} min (profil {PROFIL}). Tableau complet : sorties_vix/synthese_vix.csv')

# %% [markdown]
# ### Résultats historiques non recalculés
#
# Ces chiffres viennent du rapport `reference/RAPPORT_VIX.pdf` et des sorties des anciens notebooks. Ils utilisent l'ancien alignement des données et servent de trace.
#
# | Sujet | Résultat publié | Protocole |
# |---|---|---|
# | Meilleur F1_dir | 0,6371 (LightGBM, horizon 7 j, 17 variables) | découpage unique 80/20 ; 0,5539 ± 0,076 en walk-forward |
# | Régime de stress, 5 j | F1_dir 0,5596, F1_UP_FORT 0,5785, F1_DOWN_FORT 0,5936 (gradient boosting, 5 variables) | découpage unique |
# | TFT, 5 j | F1_UP_FORT 0,5879, mais F1_DOWN_FORT 0,0894 | découpage unique |
# | Première phase à 2 classes, 1 j | AUC de 0,588 à 0,615 | test sur 2024 |
# | Scan final | 25 080 lignes calculées sur environ 66 000 prévues ; meilleur : forêt aléatoire, 10 j, ADASYN, 0,6355 | walk-forward |
# | Filtre de Kalman sans décalage | 0,948 | **faux** : le filtre utilisait la valeur à prévoir |
# | Double mise à l'échelle | 0,325 | **faux** : erreur de préparation corrigée ensuite |
# | Google Trends | abandonné | blocages de l'accès, et variables non retenues à la sélection |
#
# ### Où est passée la logique de chaque ancien notebook
#
# Les originaux restent consultables dans l'historique git, au commit `0b84c3fc`. Les chemins partent de `notebooks/`.
#
# | Ancien notebook | Repris en partie | Remarque |
# |---|---|---|
# | `VIX_ML3` | 5, 6, 9, 15, 16 | pipeline principal ; les probabilités de son empilement n'étaient pas hors échantillon, corrigé |
# | `archive/Untitled0` | 2, 5, 10, 12, 16, 18 | premier carnet : régimes gaussiens, information mutuelle, réseaux, VaR |
# | `archive/VIX_AMPLITUDE_FINAL` | 4, 10 | cible à 4 classes et régression sur l'amplitude |
# | `archive/VIX_AMPLITUDE_H5_FINAL` | 4, 6, 8 | cible à 5 jours par régime |
# | `archive/VIX_BALANCED_FOLDS_NO_TRENDS` | 3, 8 | plis d'évaluation ; remplacés par le walk-forward commun |
# | `archive/VIX_BEST_WINDOW_PER_REGIME` | 12 | date de début de l'apprentissage |
# | `archive/vix_deep_learning_pipeline_enriched` | 5, 16 | réseaux ; se terminait par une erreur |
# | `archive/VIX_DL_FINAL_CONSOLIDATED` | 16 | réseaux, dont N-BEATS |
# | `archive/VIX_DL_PIPELINE_ADVANCED` | 16 | réseaux et perte focale |
# | `archive/VIX_DL_V2_EXTENSIONS` | 5, 16 | graphe d'actifs, structure par terme ; se terminait par une erreur |
# | `archive/VIX_DL_V2_FINAL` | 14, 15, 16, 19 | température, conforme, validation adversariale, crises, ensemble asymétrique |
# | `archive/VIX_EGARCH_SPX_AMPLITUDE` | 5, 7, 8 | EGARCH du S&P 500 |
# | `archive/VIX_EGARCH_SPX_AMPLITUDE (1)` | 5, 7, 8 | variante ; se terminait par une erreur |
# | `archive/VIX_EGARCH_SPX_AMPLITUDE (2)` | 5, 7, 8 | variante sur trois horizons |
# | `archive/VIX_FULL_UPGRADE_1` | 5, 9, 11 | variables enrichies et interactions |
# | `archive/VIX_HESTON_SHAP_TEST` | 5, 11 | famille Heston |
# | `archive/vix_max_stacking_training_complete` | 15, 21 | entraînement du panel de 7 435 modèles |
# | `archive/VIX_ML3_original_uncorrected` | 6 | version avant correctifs ; seule la comparaison des alignements est gardée |
# | `archive/VIX_MULTIHORIZON_STACKING` | 8, 15 | empilement sur plusieurs horizons |
# | `archive/VIX_REFERENCE_MODELS_AMPLITUDE` | 6, 8 | modèles de référence |
# | `archive/VIX_REFERENCE_TEST2022` | 6, 8 | test sur 2022-2026, couvert par les plis 4 et 5 |
# | `archive/VIX_REGIME_CLUSTERING_EXPLORATION` | 12 | K-means, mélange gaussien |
# | `archive/VIX_SHAP_INTERACTIONS_FINAL` | 11 | interactions en deux passes |
# | `archive/VIX_STACKING_FINAL` | 15 | vote et méta-modèles |
# | `archive/VIX_STACKING_V2` | 15 | variante ; se terminait par une erreur |
# | `archive/VIX_TIMESERIES_MODELS` | 7, 13 | HAR-RV, EGARCH, Kalman, HMM |
# | `archive/VIX_WALKFORWARD_MULTIHORIZON` | 3, 8, 11 | walk-forward sur trois horizons ; Google Trends abandonné |
# | `final_campaign/VIX_FINAL_FEATURES` | 5, 11 | construction des variables |
# | `final_campaign/VIX_FINAL_ML_SCAN` | 8, 9, 10 | algorithmes, nombre de variables, équilibrage ; la grille complète de 66 000 essais n'est pas reproduite |
# | `final_campaign/VIX_FINAL_OPTUNA` | 15 | optimisation des réglages |
# | `final_campaign/VIX_FINAL_TFT` | 16 | TFT ; les variantes par régime (0,41 à 0,51) ne sont pas recalculées |
# | `production/VIX_PORTFOLIO_SIM` | 18 | trois poches ; erreur de date corrigée |
# | `production/VIX_PRODUCTION` | 18, 20 | prévision du jour et signal |
# | `research/VIX_VAR_BENCHMARK` | 17 | VAR en niveaux |
# | `research/VIX_VAR_MACRO` | 17 | Granger, FEVD, réponses impulsionnelles |
# | `research/VIX_VECM` | 17 | VECM ; test de Johansen corrigé |
# | `validation/VIX_CALIBRATED_THRESHOLD` | 14 | calibration et seuils |
# | `validation/VIX_CHAMPION_WF` | 6, 8 | champion en walk-forward |
# | `validation/VIX_FEATURE_SELECTION` | 10 | SHAP, RFE, LASSO |
# | `validation/VIX_OHLC_VOL` | 5, 11 | quatre estimateurs de volatilité |
# | `validation/VIX_PURGED_CV` | 10 | effet de la purge |
# | `validation/VIX_REGIME_ROUTER` | 12 | routage par régime |
# | `validation/VIX_SPIKE_SCAN` | 5, 11 | signaux de pics, filtre particulaire |
# | `validation/VIX_STACKING_WF` | 15 | empilement en walk-forward |
# | `validation/VIX_TFT_WF` | 16 | TFT en walk-forward |
