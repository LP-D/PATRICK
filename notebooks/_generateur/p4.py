# %% [markdown]
# ## 12. Régimes de marché
#
# **Regroupement automatique** (*clustering*) : sans rien dire du VIX futur, on demande à l'ordinateur de regrouper les jours qui se ressemblent. La *silhouette* mesure la netteté des groupes : proche de 0, ils se chevauchent ; proche de 1, ils sont bien séparés.
# Le *BIC* aide à choisir le nombre de groupes ; le plus bas est le meilleur.

# %%
from sklearn.cluster import KMeans
from sklearn.mixture import GaussianMixture
from sklearn.metrics import silhouette_score
cl = ['vix_niveau', 'vix_z_20d', 'IDX_VIX_ret_5d', 'IDX_VIX_vol_20d', 'spx_repli_252d', 'IDX_GSPC_vol_20d', 'vix_spx_corr_30d', 'TLT_ret_20d', 'vrp', 'egarch_vol']
Xc = VAR[cl].dropna(); tr = Xc.index < PAN.index[COUPES[0]]; Z = ((Xc - Xc[tr].median()) / (Xc[tr].quantile(.75) - Xc[tr].quantile(.25))).clip(-6, 6); L = []
for K in range(2, 7):
    km = KMeans(K, n_init=5, random_state=SEED).fit(Z[tr]); L.append({'K': K, 'silhouette': silhouette_score(Z[tr], km.labels_), 'BIC du mélange gaussien': GaussianMixture(K, n_init=2, random_state=SEED).fit(Z[tr]).bic(Z[tr])})
CL = pd.DataFrame(L).set_index('K'); display(CL.round(4)); K_SIL, K_BIC = int(CL.silhouette.idxmax()), int(CL.iloc[:, 1].idxmin())
km = KMeans(K_SIL, n_init=5, random_state=SEED).fit(Z[tr]); grp = pd.Series(km.predict(Z), Z.index)
fut = (VIX.shift(-5) / VIX - 1).reindex(Z.index)
display(pd.DataFrame({'jours': grp.value_counts(), 'VIX moyen': VIX.reindex(Z.index).groupby(grp).mean(), 'part de hausses à 5 j': (fut > 0).groupby(grp).mean(), 'variation médiane à 5 j': fut.groupby(grp).median(), 'persistance d\'un jour à l\'autre': (grp == grp.shift(1)).groupby(grp).mean()}).round(3))
fig, ax = plt.subplots(figsize=(10, 3))
for g in range(K_SIL): ax.plot(VIX.reindex(Z.index).where(grp == g), '.', ms=2.5, label=f'groupe {g}')
ax.set_title(f'VIX coloré par groupe (K = {K_SIL})'); ax.set_ylabel('points'); ax.legend(markerscale=4); plt.show()
print(f'Silhouette maximale pour K = {K_SIL} (historique : K = 2, 0,1245) ; BIC minimal pour K = {K_BIC} (historique : K = 4)')

# %% [markdown]
# ### Un modèle par régime, et la meilleure période d'apprentissage
#
# Le **routage** entraîne un spécialiste par régime (`CALM`, `NORMAL`, `STRESS`) et envoie chaque jour vers le sien. On le compare au modèle unique, sur les mêmes jours.
#
# On teste aussi la date de début de l'apprentissage : faut-il garder tout l'historique ou oublier les années anciennes ?

# %%
P12 = '12. Régimes'; L, detail = [], []
for k, p in PLIS_REF.items():
    P = np.zeros((len(p.i_te), 4))
    for r in range(3):
        tr, te = p.reg_tr == r, p.reg_te == r
        if not te.any(): continue
        if tr.sum() < 200 or len(np.unique(p.y_tr[tr])) < 4: tr = np.ones(len(tr), bool)                 # trop peu d'exemples : modèle unique
        A, g = p.mat(SOCLE); o, _ = importance_shap(A[tr], p.y_tr[tr]); s = [SOCLE[j] for j in o[:CFG['n_ref']]]
        A, g = p.mat(s); P[te] = proba4(modele('RandomForest').fit(*reequilibrer(A[tr], p.y_tr[tr])), g(p.i_te[te]))
    L.append({'pli': k, **scores(p.y_te, P.argmax(1), P[:, 2:].sum(1))}); detail.append(pd.DataFrame({'reg': p.reg_te, 'y': p.y_te, 'p': P.argmax(1)}))
inscrire(P12, 'routage : un spécialiste par régime', pd.DataFrame(L).set_index('pli'), historique='0,605 contre 0,617 pour le modèle unique')
d = pd.concat(detail); print('F1_dir par régime :'); display(pd.DataFrame({'spécialiste': d.groupby('reg')[['y', 'p']].apply(lambda g: scores(g.y, g.p)['F1_dir']), 'modèle unique': u.groupby('reg')[['y', *CLASSES]].apply(lambda g: scores(g.y, g[CLASSES].values.argmax(1))['F1_dir'])}).rename(index=dict(enumerate(REGIMES))).round(4))
plis_f = [2, 3, 4, 5]
for an in (2004, 2007, 2009):
    deb = int(PAN.index.searchsorted(pd.Timestamp(an, 1, 1))); inscrire(P12, f'apprentissage depuis {an} (plis 2 à 5)', evaluer(plis=plis_f, faire_pli=lambda h, k: Pli(h, k, debut=deb), cle=f'debut{an}'), base=REF.loc[plis_f], historique='meilleures années : calme 2007, normal 2008, stress 2010')
for ans in (4, 8): inscrire(P12, f'fenêtre glissante de {ans} ans (plis 2 à 5)', evaluer(plis=plis_f, faire_pli=lambda h, k: Pli(h, k, debut=max(0, COUPES[k-1] - 252 * ans)), cle=f'glisse{ans}'), base=REF.loc[plis_f])
tableau(P12)

# %% [markdown]
# ## 13. Modèles de volatilité
#
# Prévoir la **volatilité réalisée** du S&P 500 (l'ampleur de ses mouvements) est un problème différent de la direction du VIX, et bien plus facile.
# Le modèle **HAR-RV** la prévoit à partir de sa moyenne sur un jour, une semaine et un mois. L'ajout du VIX montre ce que les options savent en plus.
# Le R² est calculé hors échantillon : 0 signifie « pas mieux que la moyenne passée », 1 signifie « parfait ».

# %%
lr = np.log(PAN['IDX_GSPC']).diff(); pk = np.log(BRUT['ohlc']['^GSPC'].High / BRUT['ohlc']['^GSPC'].Low).reindex(PAN.index) ** 2 / (4 * np.log(2)) * 252
L = []
for h in (1, 5, 22):
    y = np.log(pk.rolling(h).mean().shift(-h).clip(lower=1e-6)); H = pd.DataFrame({'j': np.log(pk.clip(lower=1e-6)), 's': np.log(pk.rolling(5).mean()), 'm': np.log(pk.rolling(22).mean()), 'vix': np.log((VIX / 100) ** 2), 'gjr': np.log(VAR['gjr_vol'].astype(float) ** 2)})
    for n, c in (('HAR', ['j', 's', 'm']), ('HAR + VIX', ['j', 's', 'm', 'vix']), ('GJR-GARCH', ['gjr']), ('VIX seul', ['vix'])):
        e, b = [], []
        for k in range(1, 6):
            i = np.arange(len(PAN)); ok = (H[c].notna().all(axis=1) & y.notna()).values; tr, te = ok & (i < COUPES[k-1] - h), ok & (i >= COUPES[k-1]) & (i < COUPES[k])
            f = sm.OLS(y[tr], sm.add_constant(H.loc[tr, c])).fit(); e.append((y[te] - f.predict(sm.add_constant(H.loc[te, c]))) ** 2); b.append((y[te] - y[tr].mean()) ** 2)
        L.append({'horizon (jours)': h, 'modèle': n, 'R² hors échantillon': 1 - pd.concat(e).sum() / pd.concat(b).sum()})
HAR = pd.DataFrame(L).pivot(index='modèle', columns='horizon (jours)', values='R² hors échantillon'); display(HAR.round(3))
rvv = np.log(VIX).diff() ** 2; L = []
for h in (1, 5):
    y = rvv.rolling(h).mean().shift(-h); H = pd.DataFrame({'j': rvv, 's': rvv.rolling(5).mean(), 'm': rvv.rolling(22).mean()}); i = np.arange(len(PAN)); ok = (H.notna().all(axis=1) & y.notna()).values; tr, te = ok & (i < COUPES[0] - h), ok & (i >= COUPES[0])
    f = sm.OLS(y[tr], sm.add_constant(H[tr])).fit(); L.append(f'h={h} : R² sur l\'apprentissage {fr(f.rsquared)}, hors échantillon {fr(1 - ((y[te] - f.predict(sm.add_constant(H[te]))) ** 2).sum() / ((y[te] - y[tr].mean()) ** 2).sum())}')
print('HAR appliqué aux carrés des variations du VIX, comme dans les anciens notebooks (historique : R² 0,062) —', ' | '.join(L))
note('Prévoir l\'ampleur des mouvements du S&P 500 est nettement plus facile que prévoir la direction du VIX. La direction dans les modèles de volatilité (EGARCH, Kalman, HMM) est évaluée en partie 7.')

# %% [markdown]
# ## 14. Peut-on se fier aux probabilités du modèle ?
#
# Un modèle est **calibré** si, parmi les jours où il annonce 60 % de chances de hausse, le VIX monte bien 60 % du temps. L'**ECE** mesure l'erreur moyenne (0 : parfait).
# Pour régler ces outils sans regarder le test, chaque apprentissage est coupé en deux : 80 % pour apprendre, 20 % pour régler.
#
# - **Calibration isotonique** et **température** : deux façons de corriger les probabilités.
# - **Seuil ajusté** : au lieu de décider « hausse » à 50 %, on cherche le seuil qui marche le mieux sur la partie de réglage.
# - **Prédiction conforme** : le modèle donne un ensemble de classes censé contenir la bonne 90 % du temps. Plus l'ensemble est large, moins le modèle est informatif.

# %%
from scipy.optimize import minimize_scalar
from sklearn.calibration import CalibratedClassifierCV
from sklearn.frozen import FrozenEstimator
from sklearn.metrics import log_loss
BASES = ['RandomForest', 'XGBoost', 'LightGBM', 'GradientBoosting', 'CatBoost']
class Coupe:
    '''Apprentissage coupé en 80 % / 20 % (purgé). Contient les prévisions des 5 modèles sur le réglage et sur le test.'''
    def __init__(self, p):
        h = p.h; lim = p.i_tr[int(len(p.i_tr) * .8)]; q = Pli(h, 1, coupes=[lim, p.i_tr[-1] + 1]); self.sel = classement_interne(q, p.k); self.p = p
        A, g = q.mat(self.sel); Xr, yr = reequilibrer(A, q.y_tr); self.q, self.A, self.g = q, A, g; self.m = {n: modele(n).fit(Xr, yr) for n in BASES}
        self.i_va = p.i_tr[p.i_tr >= lim]; self.y_va, self.reg_va = p.y_tr[p.i_tr >= lim], p.reg_tr[p.i_tr >= lim]            # classes définies par les seuils du pli complet
        self.va = {n: proba4(m, g(self.i_va)) for n, m in self.m.items()}; self.te = {n: proba4(m, g(p.i_te)) for n, m in self.m.items()}
def classement_interne(q, k):
    A, _ = q.mat(SOCLE); o, _i = importance_shap(A, q.y_tr); return [SOCLE[j] for j in o[:CFG['n_ref']]]
t0 = time.time(); COUPE = {k: Coupe(p) for k, p in PLIS_REF.items()}; print(f'5 modèles × 5 plis entraînés en {time.time()-t0:.0f} s')

def ece(y, pr, n=10):
    b = np.minimum((pr * n).astype(int), n - 1); return sum((b == j).mean() * abs(y[b == j].mean() - pr[b == j].mean()) for j in range(n) if (b == j).any())
def temperature(P, y):
    l = np.log(P + 1e-6); f = lambda T, l=l: np.exp(l / T) / np.exp(l / T).sum(1, keepdims=True); T = minimize_scalar(lambda T: log_loss(y, f(T), labels=[0, 1, 2, 3]), bounds=(.2, 5), method='bounded').x
    return T, lambda Q: f(T, np.log(Q + 1e-6))
def decider(P, s_dir=.5, s_up=.5, s_dn=.5):
    up = P[:, 2:].sum(1); fu, fd = P[:, 3] / np.maximum(up, 1e-9), P[:, 0] / np.maximum(1 - up, 1e-9); return np.where(up > s_dir, np.where(fu > s_up, 3, 2), np.where(fd > s_dn, 0, 1))
def meilleur_seuil(P, y):
    G = np.arange(.35, .66, .025); s = max(G, key=lambda t: scores(y, decider(P, t))['F1_dir']); return s, max(G, key=lambda t: scores(y, decider(P, s, t))['F1_UP_FORT']), max(G, key=lambda t: scores(y, decider(P, s, .5, t))['F1_DOWN_FORT'])
R = {n: [] for n in ('brut (80 % de l\'apprentissage)', 'direction = somme des classes', 'calibration isotonique', 'température', 'seuils ajustés')}; QUAL, CONF, TEMP = [], [], []
for k, c in COUPE.items():
    y, V, T = c.p.y_te, c.va['RandomForest'], c.te['RandomForest']; up = (y >= 2).astype(float)
    iso = CalibratedClassifierCV(FrozenEstimator(c.m['RandomForest']), method='isotonic').fit(c.g(c.i_va), c.y_va); Ti = proba4(iso, c.g(c.p.i_te)); tau, ft = temperature(V, c.y_va); TEMP.append(tau); s = meilleur_seuil(V, c.y_va)
    for n, P, pred in zip(R, (T, T, Ti, ft(T), T), (T.argmax(1), decider(T), decider(Ti), decider(ft(T)), decider(T, *s))):
        R[n].append({'pli': k, **scores(y, pred, P[:, 2:].sum(1))})
        if n in ('brut (80 % de l\'apprentissage)', 'calibration isotonique', 'température'): QUAL.append({'méthode': n, 'ECE hausse': ece(up, P[:, 2:].sum(1)), 'perte logarithmique': log_loss(y, np.clip(P, 1e-4, 1) / np.clip(P, 1e-4, 1).sum(1, keepdims=True), labels=[0, 1, 2, 3])})
    nc = 1 - V[np.arange(len(V)), c.y_va]; q = np.quantile(nc, min(1, math.ceil((len(nc) + 1) * .9) / len(nc))); E = (1 - T) <= q; CONF.append({'pli': k, 'couverture (visée 90 %)': E[np.arange(len(y)), y].mean(), 'taille moyenne de l\'ensemble (sur 4)': E.sum(1).mean(), 'jours tranchés (1 classe)': (E.sum(1) == 1).mean()})
P14 = '14. Probabilités'; R = {n: pd.DataFrame(v).set_index('pli') for n, v in R.items()}; BASE80 = R['brut (80 % de l\'apprentissage)']
for n, r in R.items(): inscrire(P14, n, r, base=BASE80)
tableau(P14); display(pd.DataFrame(QUAL).groupby('méthode').mean().round(4)); display(pd.DataFrame(CONF).set_index('pli').round(3)); print('Températures par pli :', np.round(TEMP, 2), '(> 1 : modèle trop sûr de lui)')

# %% [markdown]
# ### Le passé ressemble-t-il au présent ?
#
# La **validation adversariale** entraîne un modèle à distinguer les jours d'apprentissage des jours de test. S'il y parvient facilement (AUC proche de 1), les deux périodes sont différentes, et les relations apprises risquent de ne plus tenir.

# %%
from sklearn.model_selection import cross_val_score
L = []
for k, p in PLIS_REF.items():
    c = classement(p, SOCLE, 'socle')[:30]; A, g = p.mat(c); n = min(len(A), len(p.i_te)); X = np.vstack([A[-n:], g(p.i_te[:n])]); y = np.r_[np.zeros(n), np.ones(n)]
    bl = np.arange(2 * n) // 40; from sklearn.model_selection import GroupKFold
    m = RandomForestClassifier(100, max_depth=5, random_state=SEED, n_jobs=NJ); a = cross_val_score(m, X, y, groups=bl, cv=GroupKFold(4), scoring='roc_auc').mean(); im = pd.Series(m.fit(X, y).feature_importances_, c).nlargest(3)
    L.append({'pli': k, 'AUC apprentissage / test': a, 'variables qui ont le plus changé': ', '.join(im.index)})
ADV = pd.DataFrame(L).set_index('pli'); display(ADV.round(3))
note('Les jours sont groupés par blocs de 40 dans cette vérification : sans cela, deux jours voisins se retrouveraient des deux côtés et l\'AUC serait artificiellement proche de 1.')

# %% [markdown]
# ## 15. Combiner plusieurs modèles, et optimiser les réglages
#
# - **Vote** : moyenne des probabilités de cinq modèles.
# - **Empilement** (*stacking*) : un second modèle, le méta-modèle, apprend à combiner les cinq premiers. Six méta-modèles sont comparés.
# - **Ensemble asymétrique** : des poids différents selon le régime, tirés au sort 200 fois et choisis sur la partie de réglage.
# - **Optuna** : recherche automatique des meilleurs réglages de la forêt aléatoire.
#
# Tous ces choix se font sur la partie de réglage. Le comparateur est la forêt aléatoire entraînée sur les mêmes 80 % ; la dernière ligne la compare à la version entraînée sur 100 %.

# %%
from sklearn.neural_network import MLPClassifier
import optuna; optuna.logging.set_verbosity(optuna.logging.WARNING)
METAS = {'logistique': LogisticRegression(C=.1, max_iter=2000), 'forêt': RandomForestClassifier(200, max_depth=3, min_samples_leaf=20, random_state=SEED, n_jobs=NJ), 'XGBoost': XGBClassifier(n_estimators=60, max_depth=2, learning_rate=.05, random_state=SEED, n_jobs=NJ, verbosity=0),
         'LightGBM': LGBMClassifier(n_estimators=60, num_leaves=4, learning_rate=.05, min_child_samples=30, random_state=SEED, verbose=-1, n_jobs=NJ), 'gradient boosting': GradientBoostingClassifier(n_estimators=60, max_depth=2, random_state=SEED), 'réseau de neurones': make_pipeline(StandardScaler(), MLPClassifier((16,), alpha=1., max_iter=300, early_stopping=True, random_state=SEED))}
R = {n: [] for n in [*[f'modèle seul : {b}' for b in BASES[1:]], 'vote à parts égales', *[f'empilement, méta-modèle {m}' for m in METAS], 'ensemble asymétrique par régime', 'réglages Optuna']}; rng = np.random.default_rng(SEED); BEST = []
for k, c in COUPE.items():
    y = c.p.y_te; pose = lambda n, P: R[n].append({'pli': k, **scores(y, P.argmax(1), P[:, 2:].sum(1))}); V, T = np.stack([c.va[b] for b in BASES]), np.stack([c.te[b] for b in BASES])
    for b in BASES[1:]: pose(f'modèle seul : {b}', c.te[b])
    pose('vote à parts égales', T.mean(0)); MV, MT = np.hstack(list(V)), np.hstack(list(T))
    for n, m in METAS.items(): pose(f'empilement, méta-modèle {n}', proba4(clone(m).fit(MV, c.y_va), MT))
    W, Q = rng.dirichlet(np.ones(len(BASES)), 200), np.zeros_like(T[0])
    for r in range(3):
        v, t = c.reg_va == r, c.p.reg_te == r; w = max(W, key=lambda w: scores(c.y_va[v], np.tensordot(w, V[:, v], 1).argmax(1))['F1_dir']) if v.sum() >= 50 else np.ones(len(BASES)) / len(BASES)
        if t.any(): Q[t] = np.tensordot(w, T[:, t], 1)
    pose('ensemble asymétrique par régime', Q)
    A, yq = reequilibrer(c.A, c.q.y_tr); vaX = c.g(c.i_va)
    def objectif(e):
        m = RandomForestClassifier(e.suggest_int('arbres', 80, 200, step=40), max_depth=e.suggest_int('profondeur', 3, 10), min_samples_leaf=e.suggest_int('feuille', 2, 40), max_features=e.suggest_float('part_variables', .2, 1.), class_weight='balanced', random_state=SEED, n_jobs=NJ).fit(A, yq); e.set_user_attr('m', m)
        return scores(c.y_va, proba4(m, vaX).argmax(1))['F1_dir']
    et = optuna.create_study(direction='maximize', sampler=optuna.samplers.TPESampler(seed=SEED)); et.optimize(objectif, n_trials=CFG['essais_optuna'])
    pose('réglages Optuna', proba4(et.best_trial.user_attrs['m'], c.g(c.p.i_te))); BEST.append({'pli': k, **et.best_params, 'F1_dir réglage': et.best_value, 'F1_dir test': R['réglages Optuna'][-1]['F1_dir']}); del et
P15 = '15. Ensembles et réglages'; HI = {'empilement, méta-modèle LightGBM': '0,6578 (découpage unique, ML3)', 'empilement, méta-modèle logistique': '0,5542 contre 0,5937 (STACKING_WF)', 'réglages Optuna': '1 configuration améliorée sur 10, −0,0145 en moyenne', 'vote à parts égales': '0,5848 (découpage unique, STACKING_FINAL)'}
for n, r in R.items(): inscrire(P15, n, pd.DataFrame(r).set_index('pli'), base=BASE80, historique=HI.get(n, ''))
inscrire(P15, 'forêt aléatoire sur 100 % de l\'apprentissage', REF, base=BASE80); tableau(P15); print('Réglages choisis par Optuna :'); display(pd.DataFrame(BEST).set_index('pli').round(3))
