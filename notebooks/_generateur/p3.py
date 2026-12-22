# %% [markdown]
# ## 7. Fait-on mieux que le hasard et que des règles simples ?
#
# Le VIX revient vers sa moyenne : quand il est haut, il a tendance à baisser. Une règle d'une ligne capte déjà cet effet. Un modèle complexe n'a d'intérêt que s'il fait mieux.
#
# Pour mesurer la part de hasard, on décale les prévisions dans le temps d'un nombre de jours tiré au sort et on recalcule le score, plusieurs centaines de fois.
# Pour l'incertitude, on rééchantillonne des blocs de 20 jours consécutifs (*bootstrap* par blocs), car des prévisions à 5 jours faites deux jours de suite se recouvrent.

# %%
def evaluer_regle(f, h=CFG['h_ref']):
    '''f(pli, positions) renvoie un score : positif = hausse du VIX attendue.'''
    L = []
    for k in range(1, 6):
        p = Pli(h, k); s = np.nan_to_num(f(p, p.i_te)); L.append({'pli': k, **scores(p.y_te, np.where(s > 0, 2, 1), s)})
    return pd.DataFrame(L).set_index('pli')
val = lambda c: (lambda p, i: VAR[c].values[i])
def logit_simple(cols):
    def f(p, i):
        A, g = p.mat(cols); return LogisticRegression(class_weight='balanced').fit(A, p.y_tr >= 2).decision_function(g(i))
    return f
REGLES = {
    'toujours « baisse »': lambda p, i: -np.ones(len(i)),
    'VIX au-dessus de sa moyenne 20 j → baisse': lambda p, i: -val('vix_vs_moy20')(p, i),
    'le mouvement des 5 derniers jours continue': val('IDX_VIX_ret_5d'),
    'innovation de Kalman positive → baisse': lambda p, i: -val('kalman_innovation')(p, i),
    'EGARCH : la variance monte → hausse': val('egarch_delta'),
    'HMM : état stressé → baisse': lambda p, i: .5 - val('hmm_p_stress')(p, i),
    'régression logistique, 2 variables du VIX': logit_simple(['vix_niveau', 'IDX_VIX_z_60d']),
}
P7 = '7. Règles simples'
for n, f in REGLES.items(): inscrire(P7, n, evaluer_regle(f), historique={'innovation de Kalman positive → baisse': 'exactitude 0,552', 'EGARCH : la variance monte → hausse': 'exactitude 0,507'}.get(n, ''))
tableau(P7, ['F1_dir', 'écart-type', 'AUC_dir', 'écart F1_dir', 'plis gagnés', 'verdict'])
MEILLEURE_REGLE = max((r for r in REGISTRE if r['partie'] == P7), key=lambda r: r['F1_dir'])

# %%
def blocs(n, taille, rng): return (rng.integers(0, n, n // taille + 1)[:, None] + np.arange(taille)).ravel()[:n] % n
u = PREV_REF[PREV_REF.utile]; yv = (u.y >= 2).values; yp = (u[CLASSES].values.argmax(1) >= 2); rng = np.random.default_rng(SEED)
f1 = lambda a, b: f1_score(a, b, average='macro', zero_division=0); obs = f1(yv, yp); B = CFG['tirages_bootstrap']
nul = np.array([f1(yv, np.roll(yp, rng.integers(60, len(yp) - 60))) for _ in range(B)])
ic = np.array([f1(yv[j], yp[j]) for j in (blocs(len(yv), 20, rng) for _ in range(B))])
logi = np.concatenate([(lambda p: logit_simple(['vix_niveau', 'IDX_VIX_z_60d'])(p, p.i_te) > 0)(Pli(CFG['h_ref'], k)) for k in range(1, 6)])
ecart_simple = np.array([f1(yv[j], yp[j]) - f1(yv[j], logi[j]) for j in (blocs(len(yv), 20, rng) for _ in range(B))])
IC_REF, IC_ECART = np.percentile(ic, [2.5, 97.5]), np.percentile(ecart_simple, [2.5, 97.5]); P_HASARD = (1 + (nul >= obs).sum()) / (B + 1)
fig, ax = plt.subplots(figsize=(8, 2.8)); ax.hist(nul, 40, color='#c2c2c2', edgecolor='white', label='prévisions décalées au hasard'); ax.axvline(obs, color=BLEU, label='référence'); ax.set_xlabel('F1_dir'); ax.set_ylabel('tirages'); ax.set_title('La référence face au hasard'); ax.legend(); plt.show()
note(f"F1_dir de la référence, tous plis réunis : **{fr(obs)}**, intervalle à 95 % [{fr(IC_REF[0])} ; {fr(IC_REF[1])}]. Probabilité d'obtenir au moins ce score par hasard : {fr(P_HASARD, 4)}.")
note(f"Écart avec la régression logistique à 2 variables : {fr(obs - f1(yv, logi))}, intervalle à 95 % [{fr(IC_ECART[0])} ; {fr(IC_ECART[1])}]. "
     + ("L'intervalle contient zéro : la forêt aléatoire ne se distingue pas nettement de cette règle à deux variables." if IC_ECART[0] <= 0 <= IC_ECART[1] else "L'intervalle ne contient pas zéro : l'écart est net sur cet échantillon."))

# %% [markdown]
# ## 8. Horizons, régimes et découpage unique
#
# Trois questions des premiers notebooks : à quel horizon le VIX est-il le plus prévisible ? Dans quel régime ? Et pourquoi les premiers scores étaient-ils plus élevés ?
# Ces premiers scores utilisaient un **découpage unique** : 80 % des dates pour apprendre, 20 % pour tester. Un seul essai peut tomber sur une période facile.

# %%
P8 = '8. Horizons et régimes'
HIST_H = {1: '0,5709', 2: '0,5703', 3: '0,5856', 5: '0,5972', 7: '0,6204', 10: '0,6181'}
PAR_H, LOGI_H = {}, {}
for h in CFG['horizons']:
    PAR_H[h] = REF if h == CFG['h_ref'] else evaluer(h=h); LOGI_H[h] = evaluer_regle(REGLES['régression logistique, 2 variables du VIX'], h)
    inscrire(P8, f'horizon {h} j (contre logistique à 2 variables)', PAR_H[h], base=LOGI_H[h], historique=HIST_H.get(h, '') + ' (référence de STACKING_WF)')
tableau(P8, ['F1_dir', 'écart-type', 'AUC_dir', 'F1_UP_FORT', 'F1_DOWN_FORT', 'comparateur', 'écart F1_dir', 'plis gagnés', 'verdict'])
fig, axs = plt.subplots(1, 2, figsize=(10, 3.2), sharex=True)
for a, m in zip(axs, ['F1_dir', 'AUC_dir']):
    for D, n, c in ((PAR_H, 'forêt aléatoire', BLEU), (LOGI_H, 'logistique à 2 variables', ORANGE)): a.errorbar(list(D), [r[m].mean() for r in D.values()], [r[m].std() for r in D.values()], marker='o', capsize=3, color=c, label=n)
    a.set_title(f'{m} selon l\'horizon'); a.set_xlabel('horizon (jours)'); a.axhline(.5, color='#c2c2c2', lw=1); a.set_xticks(list(PAR_H))
axs[0].legend(); plt.tight_layout(); plt.show()

# %%
par_regime = pd.DataFrame([{'régime': REGIMES[r], 'jours': len(g), 'part de hausses': (g.y >= 2).mean(), **scores(g.y, g[CLASSES].values.argmax(1), g[['UP_FAIBLE', 'UP_FORT']].sum(axis=1))} for r, g in u.groupby('reg')]).set_index('régime')
display(par_regime.round(4))
L = []
for part in (.5, .6, .7, .8, .9):
    a = int(len(VIX) * part); p = Pli(CFG['h_ref'], 1, coupes=[a, len(VIX)]); sel = classement(p, SOCLE, f'fixe{part}')[:CFG['n_ref']]; A, g = p.mat(sel)
    m = modele('RandomForest').fit(*reequilibrer(A, p.y_tr)); P = proba4(m, g(p.i_te)); L.append({'part d\'apprentissage': f'{part:.0%}', 'test à partir du': VIX.index[a].date(), **scores(p.y_te, P.argmax(1), P[:, 2:].sum(1))})
FIXE = pd.DataFrame(L).set_index('part d\'apprentissage'); display(FIXE.round(4))
note(f"Selon la date de coupure choisie, le même modèle obtient entre {fr(FIXE.F1_dir.min())} et {fr(FIXE.F1_dir.max())}. Un découpage unique ne suffit donc pas pour comparer des modèles. "
     "Le rapport constatait le même effet : son meilleur modèle à découpage unique passait de 0,6371 à 0,5539 en walk-forward (*historique*).")

# %% [markdown]
# ## 9. Quel algorithme ?
#
# On essaie tous les classifieurs disponibles dans scikit-learn (la bibliothèque standard d'apprentissage automatique), plus XGBoost, LightGBM et CatBoost.
# Pour éviter de couronner un gagnant par chance, le choix se fait sur les plis 1 à 3 et la vérification sur les plis 4 et 5.
#
# L'ancien scan comptait 72 échecs, car certains modèles exigent des données positives ou un sous-modèle. Chacun reçoit ici la préparation qu'il lui faut.
# Les modèles écartés le sont explicitement, avec la raison.

# %%
from sklearn.utils import all_estimators
from sklearn.preprocessing import KBinsDiscretizer
ECARTES = {'GaussianProcessClassifier': 'coût cubique', 'LabelPropagation': 'mémoire quadratique', 'LabelSpreading': 'mémoire quadratique', 'DummyClassifier': 'règle de hasard, voir partie 7',
           'ClassifierChain': 'multi-étiquettes', 'MultiOutputClassifier': 'multi-étiquettes', 'FixedThresholdClassifier': 'deux classes seulement', 'TunedThresholdClassifierCV': 'deux classes seulement',
           'StackingClassifier': 'voir partie 15', 'VotingClassifier': 'voir partie 15', 'CalibratedClassifierCV': 'voir partie 14', 'LogisticRegressionCV': 'doublon de LogisticRegression', 'RidgeClassifierCV': 'doublon de RidgeClassifier',
           'SelfTrainingClassifier': 'identique au modèle de base sans données non étiquetées',
           'PassiveAggressiveClassifier': 'retiré de scikit-learn, cas particulier de SGDClassifier'}
def preparer_classifieur(nom, C):
    lr = LogisticRegression(max_iter=1000)
    if nom in ('OneVsRestClassifier', 'OneVsOneClassifier', 'OutputCodeClassifier'): return C(lr)
    if nom in ('MultinomialNB', 'ComplementNB'): return make_pipeline(MinMaxScaler(clip=True), C())
    if nom == 'CategoricalNB': return make_pipeline(KBinsDiscretizer(8, encode='ordinal', quantile_method='averaged_inverted_cdf'), C(min_categories=8))
    if nom == 'RadiusNeighborsClassifier': return make_pipeline(StandardScaler(), C(radius=1.5, outlier_label='most_frequent'))
    prm = {'QuadraticDiscriminantAnalysis': dict(reg_param=.1), 'NuSVC': dict(nu=.3), 'MLPClassifier': dict(hidden_layer_sizes=(32,), early_stopping=True, max_iter=200), 'GradientBoostingClassifier': dict(n_estimators=50),
           'KNeighborsClassifier': dict(n_neighbors=25), 'DecisionTreeClassifier': dict(max_depth=6), 'ExtraTreeClassifier': dict(max_depth=6), 'ExtraTreesClassifier': dict(n_estimators=200, max_depth=6, min_samples_leaf=5),
           'BaggingClassifier': dict(n_estimators=30), 'HistGradientBoostingClassifier': dict(max_iter=100, max_depth=4)}.get(nom, {})
    m = C(**prm); dispo = m.get_params()
    m.set_params(**{k: v for k, v in dict(random_state=SEED, n_jobs=NJ).items() if k in dispo}); return m
CANDIDATS = {n: preparer_classifieur(n, C) for n, C in all_estimators(type_filter='classifier') if n not in ECARTES and n != 'RandomForestClassifier'}
CANDIDATS.update({n: modele(n) for n in ('RandomForest', 'XGBoost', 'LightGBM', 'CatBoost')})

t0 = time.time(); PLIS_REF = {k: Pli(CFG['h_ref'], k) for k in range(1, 6)}; DON = {}
for k, p in PLIS_REF.items(): A, g = p.mat(classement(p, SOCLE, 'socle')[:CFG['n_ref']]); DON[k] = (*reequilibrer(A, p.y_tr), g(p.i_te), p.y_te)
SCAN, ECHECS = {}, {}
for n, m in CANDIDATS.items():
    try:
        L = []
        for k, (A, y, T, yt) in DON.items():
            e = clone(m).fit(A, y)
            if hasattr(e, 'predict_proba'): P = proba4(e, T); L.append({'pli': k, **scores(yt, P.argmax(1), P[:, 2:].sum(1))})
            else: L.append({'pli': k, **scores(yt, np.ravel(e.predict(T)).astype(int))})
        SCAN[n] = pd.DataFrame(L).set_index('pli')
    except (ValueError, np.linalg.LinAlgError) as ex: ECHECS[n] = f'{type(ex).__name__} : {str(ex)[:90]}'
print(f'{len(SCAN)} algorithmes évalués en {time.time()-t0:.0f} s, {len(ECHECS)} échec(s) {ECHECS or ""}, {len(ECARTES)} écartés : ' + ' ; '.join(f'{k} ({v})' for k, v in ECARTES.items()))
S9 = pd.DataFrame({n: {'choix (plis 1-3)': r.F1_dir.loc[1:3].mean(), 'vérification (plis 4-5)': r.F1_dir.loc[4:5].mean(), 'F1_dir, 5 plis': r.F1_dir.mean(), 'AUC_dir': r.AUC_dir.mean(), 'F1_UP_FORT': r.F1_UP_FORT.mean(), 'F1_DOWN_FORT': r.F1_DOWN_FORT.mean()} for n, r in SCAN.items()}).T.sort_values('choix (plis 1-3)', ascending=False)
display(S9.round(4)); ELU = S9.index[0]; RANG_V = int(S9['vérification (plis 4-5)'].rank(ascending=False)[ELU]); COR = S9.iloc[:, 0].corr(S9.iloc[:, 1], method='spearman')
P9 = '9. Algorithmes'
for n in dict.fromkeys([ELU, 'XGBoost', 'LightGBM', 'CatBoost', 'LogisticRegression', 'ExtraTreesClassifier', 'SVC']): inscrire(P9, n + (' (élu sur les plis 1-3)' if n == ELU else ''), SCAN[n], historique={'ExtraTreesClassifier': '0,5907 validation croisée ; 0,5490 test final (h5)', 'SVC': '0,5721 ; 0,5716 (h3)', 'CatBoost': '0,5449 ; 0,5299 (h1)'}.get(n, ''))
tableau(P9)
note(f"**{ELU}** gagne sur les plis 1 à 3, puis arrive {RANG_V}ᵉ sur {len(S9)} aux plis 4 et 5. La corrélation de rang entre les deux classements est de {fr(COR, 2)} "
     "(1 : même ordre ; 0 : aucun rapport). Plus elle est faible, moins un scan aide à choisir le bon algorithme pour la suite.")

# %% [markdown]
# ## 10. Réglages du protocole : variables, équilibrage, purge, forme de la cible
#
# Une seule chose change à chaque ligne. Les méthodes de sélection comparées :
#
# - **SHAP** : contribution de chaque variable aux prévisions ;
# - **RFE** : on retire les variables les moins utiles, une par une ;
# - **LASSO** : une régression qui met à zéro les coefficients superflus ;
# - **information mutuelle** : mesure la dépendance entre une variable et la cible, même non linéaire.
#
# Pour l'équilibrage des classes, on compare SMOTE et ses variantes à l'absence d'exemples artificiels.

# %%
from sklearn.feature_selection import RFE, mutual_info_classif
from imblearn.over_sampling import BorderlineSMOTE, ADASYN
from imblearn.combine import SMOTETomek
def choix_rfe(p):
    c = classement(p, SOCLE, 'socle')[:40]; A, _ = p.mat(c); r = RFE(modele('LogisticRegression'), n_features_to_select=CFG['n_ref'], step=4).fit(A, p.y_tr); return list(np.array(c)[r.support_])
def choix_lasso(p):
    A, _ = p.mat(SOCLE); m = LogisticRegression(C=.02, l1_ratio=1, solver='saga', max_iter=60, tol=1e-2, class_weight='balanced').fit(np.clip(A, -5, 5), p.y_tr >= 2); return list(np.array(SOCLE)[np.argsort(-np.abs(m.coef_[0]))[:CFG['n_ref']]])
def choix_im(p):
    A, _ = p.mat(SOCLE); return list(np.array(SOCLE)[np.argsort(-mutual_info_classif(A[::3], p.y_tr[::3], random_state=SEED))[:CFG['n_ref']]])
P10 = '10. Protocole'
with warnings.catch_warnings():
    warnings.simplefilter('ignore')                                    # avertissements de convergence : le LASSO sert ici à classer, pas à prévoir
    for n, f, hi in (('sélection RFE', choix_rfe, '0,5791 (SHAP : 0,5972)'), ('sélection LASSO', choix_lasso, '0,5716 (SHAP : 0,5972)'), ('sélection information mutuelle', choix_im, '')): inscrire(P10, n, evaluer(choix=f), historique=hi)
PAR_N = {n: REF if n == CFG['n_ref'] else evaluer(n=n) for n in CFG['grille_n']}
for n, r in PAR_N.items():
    if n != CFG['n_ref']: inscrire(P10, f'{n} variables au lieu de {CFG["n_ref"]}', r)
for n, e in {'sans équilibrage artificiel': None, 'BorderlineSMOTE': BorderlineSMOTE(random_state=SEED), 'ADASYN': ADASYN(random_state=SEED, sampling_strategy='minority'), 'SMOTETomek': SMOTETomek(random_state=SEED)}.items():
    try: inscrire(P10, n, evaluer(ech=e), historique={'ADASYN': '0,6355 (h10, N14)', 'SMOTETomek': '0,6351 (h7, N10)'}.get(n, ''))
    except ValueError as ex: print(f'{n} : non applicable ({str(ex)[:80]})')
inscrire(P10, 'sans purge (fuite volontaire)', evaluer(faire_pli=lambda h, k: Pli(h, k, purge=0), cle='purge0'), fuite=True); inscrire(P10, 'purge de 20 jours', evaluer(faire_pli=lambda h, k: Pli(h, k, purge=20), cle='purge20'))

# Autres formes de cible : hausse/baisse directement, ou prévision de la variation en %
from sklearn.linear_model import Ridge
from sklearn.ensemble import RandomForestRegressor
def cible_directe(m, regression):
    L = []
    for k, p in PLIS_REF.items():
        A, g = p.mat(classement(p, SOCLE, 'socle')[:CFG['n_ref']]); r = p.c.ret.values
        s = clone(m).fit(A, r[p.i_tr]).predict(g(p.i_te)) if regression else clone(m).fit(A, p.y_tr >= 2).predict_proba(g(p.i_te))[:, 1] - .5
        L.append({'pli': k, **scores(p.y_te, np.where(s > 0, 2, 1), s), 'spearman': pd.Series(s).corr(pd.Series(r[p.i_te]), method='spearman')})
    return pd.DataFrame(L).set_index('pli').assign(F1_UP_FORT=np.nan, F1_DOWN_FORT=np.nan)       # ces modèles ne prévoient pas l'amplitude
CORR = {}
for n, m, reg in (('cible à 2 classes', modele('RandomForest'), False), ('régression Ridge sur la variation', Ridge(10.), True), ('forêt de régression sur la variation', RandomForestRegressor(200, max_depth=6, min_samples_leaf=20, random_state=SEED, n_jobs=NJ), True)):
    r = cible_directe(m, reg); CORR[n] = r.spearman.mean(); inscrire(P10, n, r)
tableau(P10)
print('Corrélation de rang entre variation prévue et réalisée :', {k: round(float(v), 3) for k, v in CORR.items()})

# %% [markdown]
# ## 11. Les familles de variables et leurs interactions
#
# Chaque ligne ajoute une famille au socle (ou l'en retire) et refait la sélection. Si une famille apporte de l'information, le score doit monter dans presque tous les plis.
#
# Les **interactions** combinent deux variables de six façons (rapport, différence, produit, différence normalisée, rapport de moyennes, élan × niveau).
# Elles sont découvertes dans chaque pli, sur l'apprentissage seulement, parmi les 20 meilleures variables.

# %%
P11 = '11. Variables'
HIST_F = {'pics': 'semi-variance utile à la marge ; 0,6101 avec toutes les familles', 'particules': 'jamais dans les 30 meilleures', 'kalman': 'jamais dans les 30 meilleures', 'heston': '« utile » sur 2 configurations sur 3'}
SEL_FAM = {}
for f in ('pics', 'particules', 'ohlc'): inscrire(P11, f'+ {f}', evaluer(cols=SOCLE + list(FAM.index[FAM == f]), cle='+' + f), historique=HIST_F.get(f, '')); SEL_FAM[f] = np.mean([sum(FAM[c] == f for c in _CLASSEMENT[('+' + f, 5, k)][:30]) for k in range(1, 6)])
for f in ('macro', 'garch', 'kalman', 'hmm', 'heston', 'vrp', 'sauts'): inscrire(P11, f'− {f}', evaluer(cols=[c for c in SOCLE if FAM[c] != f], cle='-' + f), historique=HIST_F.get(f, '')); SEL_FAM[f] = np.mean([sum(FAM[c] == f for c in _CLASSEMENT[('socle', 5, k)][:30]) for k in range(1, 6)])
vix_seul = [c for c in VAR if c.startswith(('vix', 'IDX_VIX', 'IDX_VVIX', 'IDX_VXN', 'kalman', 'hmm', 'ohlc_vix', 'fp_')) or FAM[c] == 'pics']
inscrire(P11, 'variables de la famille du VIX seulement', evaluer(cols=vix_seul, cle='vix_seul'))

def interactions(X, base):
    cols = {}
    for a, b in itertools.combinations(base, 2):
        x, y = X[a], X[b]; d = x - y; nz = lambda s: s.where(s.abs() > 1e-8)
        cols[f'{a}__div__{b}'] = x / nz(y); cols[f'{a}__moins__{b}'] = d; cols[f'{a}__prod__{b}'] = x * y; cols[f'{a}__zrel__{b}'] = d / nz(d.rolling(20, min_periods=10).std())
        cols[f'{a}__moy__{b}'] = x.rolling(20, min_periods=10).mean() / nz(y.rolling(20, min_periods=10).mean()); cols[f'{a}__elan__{b}'] = x.diff(5) * y
    return pd.DataFrame(cols).replace([np.inf, -np.inf], np.nan).astype('float32')
def pli_inter(h, k):
    c = classement(Pli(h, k), SOCLE, 'socle'); return Pli(h, k, X=pd.concat([VAR[c[:40]], interactions(VAR, c[:20])], axis=1))
INTER = evaluer(faire_pli=pli_inter, choix=lambda p: classement(p, list(p.noms), 'inter')[:CFG['n_ref']]); inscrire(P11, '+ interactions (6 types)', INTER, historique='abandonnées : gain non reproduit en walk-forward')
tableau(P11)
print('Nombre moyen de variables de chaque famille dans les 30 meilleures :', {k: round(float(v), 1) for k, v in SEL_FAM.items()})
stab = pd.Series([c for k in range(1, 6) for c in _CLASSEMENT[('socle', 5, k)][:CFG['n_ref']]]).value_counts()
print('Variables retenues dans au moins 3 plis sur 5 :', ', '.join(f'{c} ({n}/5)' for c, n in stab[stab >= 3].items()))
