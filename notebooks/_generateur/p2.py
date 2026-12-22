# %% [markdown]
# ## 5. Les variables explicatives
#
# Toutes les variables créées au cours de la recherche sont regroupées ici par **famille**. Le mot entre parenthèses est l'étiquette utilisée dans la suite du notebook.
#
# - **Rendements, volatilité et écart à la moyenne** de chaque série (`base`).
# - **Forme du VIX** : écart à ses moyennes, élan, accélération, nervosité ; repli du S&P 500 et corrélation VIX–S&P 500 (`base`).
# - **Taux** : écart de taux et taux directeur, quasiment jamais révisés (`macro`).
# - **Indices de tension financière** NFCI et STLFSI, révisés après coup (`tension`). Ils servent à la démonstration de la partie 6, puis sont écartés.
# - **EGARCH et GJR-GARCH** : modèles où la volatilité du jour dépend de celle de la veille et réagit davantage aux baisses (`garch`).
# - **Filtre de Kalman** : sépare le niveau de fond du VIX et le bruit du jour (`kalman`).
# - **HMM** (modèle de Markov caché) : probabilité d'être dans un état de marché « stressé » (`hmm`).
# - **Heston** : approximations des paramètres d'un modèle classique de volatilité aléatoire (`heston`).
# - **VRP** (prime de risque de variance) : écart entre la volatilité payée dans les options et celle attendue (`vrp`).
# - **Sauts et processus de Hawkes** : intensité des chocs récents, qui s'attirent les uns les autres (`sauts`).
# - **Signaux de pics** : asymétrie des hausses, exposant de Hurst, structure par terme, SKEW, VVIX/VIX (`pics`).
# - **Filtre particulaire** : version du filtre de Kalman robuste aux sauts (`particules`).
# - **Volatilité OHLC** : Parkinson, Garman-Klass, Rogers-Satchell et Yang-Zhang, calculées avec les plus hauts et plus bas du jour (`ohlc`).
# - **Corrélation implicite** approchée entre secteurs (`base`).
#
# Les paramètres des modèles (GARCH, Kalman, HMM…) sont estimés sur le premier apprentissage seulement, puis appliqués à toute la série jour après jour.
#
# Deux nettoyages par rapport aux anciens notebooks : les variables EGARCH « h1, h3, h5 » étaient trois copies de la même colonne, et les prix bruts
# (qui montent sans fin et ne se comparent pas d'une époque à l'autre) sont retirés du choix.

# %%
import statsmodels.api as sm
from arch import arch_model
from hmmlearn.hmm import GaussianHMM
from scipy.optimize import minimize
from scipy.special import logsumexp
from scipy.stats import multivariate_normal

def kalman_niveau(y, n_fit):
    '''Niveau local : bruits estimés par maximum de vraisemblance sur les n_fit premières observations, puis filtrage jour après jour.'''
    y = np.asarray(y, float)
    def filtre(q, r, z):
        m, P, niv, inn, ll = z[0], r, np.empty(len(z)), np.empty(len(z)), 0.0
        for t, v in enumerate(z):
            P += q; F = P + r; e = v - m; K = P / F
            m += K * e; P *= (1 - K); niv[t], inn[t] = m, e; ll += math.log(F) + e * e / F
        return niv, inn, ll
    s2 = np.var(np.diff(y[:n_fit]))
    o = minimize(lambda p: filtre(math.exp(p[0]), math.exp(p[1]), y[:n_fit])[2], np.log([s2 * .8, s2 * .1]), method='Nelder-Mead', options={'maxiter': 60})
    niv, inn, _ = filtre(*np.exp(o.x), y)
    return niv, inn

def hmm_filtre(modele, X):
    '''Probabilités d'état connues au jour t (passe avant seule). predict_proba() lirait aussi le futur.'''
    L = np.column_stack([multivariate_normal.logpdf(X, modele.means_[s], modele.covars_[s] + 1e-6 * np.eye(X.shape[1])) for s in range(modele.n_components)])
    A, a = np.log(modele.transmat_ + 1e-300), np.empty_like(L)
    a[0] = np.log(modele.startprob_ + 1e-300) + L[0]; a[0] -= logsumexp(a[0])
    for t in range(1, len(X)):
        a[t] = logsumexp(a[t-1][:, None] + A, axis=0) + L[t]; a[t] -= logsumexp(a[t])
    return np.exp(a)

def filtre_particulaire(y, n_fit, n_part=500, nu=4):
    '''Suit le niveau du log-VIX avec un nuage de particules et un bruit de Student (tolère les sauts).'''
    y = np.asarray(y, float); rng = np.random.default_rng(SEED)
    q = r = max(np.var(np.diff(y[:n_fit])) * .5, 1e-6)
    x = y[0] + rng.normal(0, r ** .5, n_part); out = np.empty((len(y), 4))
    for t, v in enumerate(y):
        x = x + rng.normal(0, q ** .5, n_part); pred = x.mean()
        w = -.5 * (nu + 1) * np.log1p((v - x) ** 2 / (nu * r)); w = np.exp(w - w.max()); w /= w.sum()
        m = w @ x; ess = 1 / (w @ w)
        out[t] = v - m, v - pred, (w @ (x - m) ** 2) ** .5, ess / n_part
        if ess < n_part / 2: x = x[np.searchsorted(np.cumsum(w), (rng.random() + np.arange(n_part)) / n_part).clip(max=n_part - 1)]
    return out

def hurst(x):
    lags = np.array([1, 2, 4, 8]); v = [np.var(x[:len(x) // L * L].reshape(-1, L).sum(1)) for L in lags]
    return np.polyfit(np.log(lags), np.log(v), 1)[0] / 2 if min(v) > 0 else np.nan

def ohlc_vol(d, w):
    '''Quatre estimateurs de volatilité annualisée à partir de l'ouverture, du plus haut, du plus bas et de la clôture.'''
    O, H, L, C = d.Open, d.High, d.Low, d.Close
    hl, co, on = np.log(H / L), np.log(C / O), np.log(O / C.shift(1))
    rs = np.log(H / C) * np.log(H / O) + np.log(L / C) * np.log(L / O)
    k = .34 / (1.34 + (w + 1) / (w - 1)); an = lambda v: np.sqrt(v.clip(lower=0) * 252)
    return {'parkinson': an((hl ** 2).rolling(w).mean() / (4 * np.log(2))),
            'gk': an((.5 * hl ** 2 - (2 * np.log(2) - 1) * co ** 2).rolling(w).mean()), 'rs': an(rs.rolling(w).mean()),
            'yz': an(on.rolling(w).var() + k * co.rolling(w).var() + (1 - k) * rs.rolling(w).mean())}

def construire_variables(P, n_fit, ohlc=True):
    '''Renvoie (variables, famille de chaque variable). n_fit : nombre de premières lignes servant à estimer les paramètres.'''
    V, F = {}, {}
    def pose(fam, nom, s): V[nom] = s; F[nom] = fam
    log = np.log; vix = P['IDX_VIX']; spx = P['IDX_GSPC']
    rv, rs = log(vix).diff(), log(spx).diff()
    for c in P.columns:
        s, macro = P[c], c.startswith('FRED_'); fam = 'base' if not macro else 'tension' if c in ('FRED_NFCI', 'FRED_STLFSI') else 'macro'
        for w in (1, 5, 20): pose(fam, f'{c}_{"var" if macro else "ret"}_{w}d', s.diff(w) if macro else log(s).diff(w))
        pose(fam, f'{c}_vol_20d', (s.diff() if macro else log(s).diff()).rolling(20, min_periods=10).std())
        pose(fam, f'{c}_z_60d', (s - s.rolling(60, min_periods=30).mean()) / s.rolling(60, min_periods=30).std().replace(0, np.nan))
        if macro: pose(fam, f'{c}_niveau', s)
    # forme du VIX et du S&P 500
    for w in (5, 10, 20):
        m, e = vix.rolling(w).mean(), vix.rolling(w).std().replace(0, np.nan)
        pose('base', f'vix_z_{w}d', (vix - m) / e); pose('base', f'vix_vs_moy{w}', vix / m - 1)
    pose('base', 'vix_niveau', vix); pose('base', 'vix_moy_20', vix.rolling(20).mean())
    for w in (5, 10): pose('base', f'vix_vol_de_vol_{w}d', rv.rolling(w).std())
    for w in (2, 3): pose('base', f'vix_elan_{w}d', vix.pct_change(w))
    pose('base', 'vix_accel_1d', rv.diff()); pose('base', 'vix_accel_3d', rv.diff(3))
    a = rv.abs(); pose('base', 'vix_max_abs_5d', a.rolling(5).max()); pose('base', 'vix_moy_abs_5d', a.rolling(5).mean())
    pose('base', 'vix_ratio_erratique', a.rolling(5).max() / a.rolling(5).mean().replace(0, np.nan))
    pose('base', 'vix_ratio_vol_5_60', rv.rolling(5).std() / rv.rolling(60).std().replace(0, np.nan))
    pose('base', 'spx_repli_252d', spx / spx.rolling(252, min_periods=126).max() - 1)
    pose('base', 'spx_vol_5d', rs.rolling(5).std()); pose('base', 'spx_max_abs_5d', rs.abs().rolling(5).max())
    pose('base', 'vix_spx_corr_30d', rv.rolling(30).corr(rs))
    sect = [c for c in P if c in ('XLK', 'XLF', 'XLE', 'XLV', 'XLU', 'XLP', 'XLI', 'XLY', 'XLB')]
    if len(sect) > 3:
        R = log(P[sect]).diff(); vi, vm = R.rolling(21).var(), R.mean(axis=1).rolling(21).var()
        n = len(sect); pose('base', 'corr_implicite_approx', ((vix / 100) ** 2 / 252 - vi.mean(axis=1) / n) / (vi.mean(axis=1) * (1 - 1 / n)))
        pose('base', 'corr_realisee_secteurs', (vm - vi.mean(axis=1) / n) / (vi.mean(axis=1) * (1 - 1 / n)))
    # EGARCH et GJR-GARCH sur le S&P 500
    r100 = (rs * 100).fillna(0)
    for nom, kw in {'egarch': dict(vol='EGARCH', p=1, o=1, q=1), 'gjr': dict(vol='GARCH', p=1, o=1, q=1)}.items():
        prm = arch_model(r100.iloc[:n_fit], dist='skewt', rescale=False, **kw).fit(disp='off', show_warning=False).params
        am = arch_model(r100, dist='skewt', rescale=False, **kw)
        # bornes initiales figées sur l'apprentissage : sinon arch les recalcule sur toute la série
        v0 = float(r100.iloc[:n_fit].var()); am._backcast = np.log(v0) if nom == 'egarch' else v0
        sig = am.fix(prm).conditional_volatility
        pose('garch', f'{nom}_vol', sig); pose('garch', f'{nom}_delta', sig.diff())
        pose('garch', f'{nom}_sur_vix', sig * 252 ** .5 / vix)
    # Kalman (décalage d'un jour sur le résidu, comme dans la version validée)
    niv, inn = kalman_niveau(vix, n_fit)
    pose('kalman', 'kalman_residu', (vix - niv).shift(1)); pose('kalman', 'kalman_innovation', pd.Series(inn, P.index)); pose('kalman', 'kalman_niveau', pd.Series(niv, P.index))
    # HMM à deux états
    v5 = np.sqrt((rv ** 2).rolling(5, min_periods=3).mean())
    X = pd.DataFrame({'r': rv, 'v': v5, 'l': log(vix)}).dropna(); n0 = len(P) - len(X); tr = X.iloc[:n_fit - n0]; Z = ((X - tr.mean()) / tr.std()).values
    hm = GaussianHMM(2, covariance_type='full', n_iter=200, random_state=SEED).fit(Z[:len(tr)])
    stress = int(np.argmax(hm.means_[:, 2])); pose('hmm', 'hmm_p_stress', pd.Series(hmm_filtre(hm, Z)[:, stress], X.index).reindex(P.index))
    # Heston (approximations)
    v0, th = (vix / 100) ** 2, (rs ** 2).rolling(60).mean() * 252
    xi = P['IDX_VVIX'] / 100 if 'IDX_VVIX' in P else rv.rolling(20).std() * 252 ** .5
    kap = -log(vix.rolling(252).corr(vix.shift(1)).clip(1e-4, .9999)) * 252
    pose('heston', 'heston_theta', th); pose('heston', 'heston_xi', xi); pose('heston', 'heston_kappa', kap); pose('heston', 'heston_rho_60', rv.rolling(60).corr(rs))
    pose('heston', 'heston_v0_moins_theta', v0 - th); pose('heston', 'heston_feller', 2 * kap * th / xi ** 2)
    for h in (1, 5, 10): pose('heston', f'heston_ecart_h{h}', (v0 - th) * (1 - np.exp(-kap * h / 252)))
    # Prime de risque de variance : la variance future du S&P 500 est prévue par une régression HAR
    r2 = rs ** 2 * 252; H = pd.DataFrame({'j': r2, 's': r2.rolling(5).mean(), 'm': r2.rolling(22).mean()}); fut = r2.rolling(22).mean().shift(-22)
    ok = (H.notna().all(axis=1) & fut.notna()).values & (np.arange(len(P)) < n_fit - 22)
    prev = sm.OLS(fut[ok], sm.add_constant(H[ok])).fit().predict(sm.add_constant(H, has_constant='add'))
    pose('vrp', 'vrp', v0 - prev); pose('vrp', 'vrp_moy5', (v0 - prev).rolling(5).mean()); pose('vrp', 'vrp_ratio', prev.clip(lower=1e-6) / v0)
    # Sauts et Hawkes
    s60 = rv.rolling(60, min_periods=30).std().shift(1); saut = (a > 3 * s60).astype(float); choc = (a > 2 * s60).astype(float).values
    pose('sauts', 'sauts_20d', saut.rolling(20).mean()); pose('sauts', 'sauts_60d', saut.rolling(60).mean())
    hw = np.zeros(len(P))
    for t in range(1, len(P)): hw[t] = (hw[t-1] + choc[t-1]) * math.exp(-.1)
    pose('sauts', 'hawkes', pd.Series(.3 + .3 * hw, P.index))
    # Signaux de pics
    up = rv.clip(lower=0) ** 2
    for w in (20, 60): pose('pics', f'semivar_hausse_{w}d', up.rolling(w).sum() / (rv ** 2).rolling(w).sum().replace(0, np.nan))
    hs, bs = (rv > 2 * s60).astype(float), (rv < -2 * s60).astype(float)
    pose('pics', 'sauts_hausse_20d', hs.rolling(20).mean()); pose('pics', 'asym_sauts_20d', (hs - bs).rolling(20).mean())
    pose('pics', 'hurst_120d', rv.rolling(120).apply(hurst, raw=True))
    if 'IDX_VIX9D' in P: pose('pics', 'vix9d_sur_vix', P['IDX_VIX9D'] / vix)
    if 'IDX_VIX3M' in P: pose('pics', 'vix_sur_vix3m', vix / P['IDX_VIX3M'])
    for n, s in {'skew': P.get('IDX_SKEW'), 'vvix_sur_vix': P['IDX_VVIX'] / vix if 'IDX_VVIX' in P else None}.items():
        if s is None: continue
        pose('pics', n, s); pose('pics', f'{n}_z_252d', (s - s.rolling(252, min_periods=120).mean()) / s.rolling(252, min_periods=120).std())
    # Filtre particulaire
    for j, n in enumerate(['residu', 'innovation', 'dispersion', 'part_efficace']):
        if j == 0: fp = filtre_particulaire(log(vix), n_fit)
        pose('particules', f'fp_{n}', pd.Series(fp[:, j], P.index).shift(1))
    # Volatilité OHLC
    if ohlc:
        for t, n in {'^VIX': 'vix', '^GSPC': 'spx'}.items():
            d = BRUT['ohlc'][t].dropna().reindex(P.index); d = d.where((d > 0).all(axis=1))
            for w in (5, 20):
                for est, s in ohlc_vol(d, w).items(): pose('ohlc', f'ohlc_{n}_{est}_{w}d', s)
    X = pd.DataFrame(V, index=P.index).replace([np.inf, -np.inf], np.nan).astype('float32')
    return X, pd.Series(F)

t0 = time.time()
VAR, FAM = construire_variables(PAN, COUPES[0])
print(f'{VAR.shape[1]} variables construites en {time.time()-t0:.0f} s')
display(FAM.value_counts().rename('nombre de variables').to_frame().T)

# %% [markdown]
# ### Test automatique d'absence de fuite
#
# On reconstruit toutes les variables avec un historique coupé à une date donnée, puis on compare le dernier jour avec la version calculée sur tout l'historique.
# Si une variable change, c'est qu'elle regardait le futur, et le notebook s'arrête.

# %%
def verifier_causalite(dates_tests):
    for T in dates_tests:
        court, _ = construire_variables(PAN.iloc[:T], COUPES[0])
        a, b = court.iloc[-1].astype(float), VAR.iloc[T - 1].astype(float)
        fautives = a.index[(a.isna() != b.isna()) | ((a - b).abs() > 1e-3 * (1 + b.abs()))]
        if len(fautives): raise AssertionError(f'Fuite détectée au {PAN.index[T-1].date()} : {list(fautives)[:10]}')
        print(f'{PAN.index[T-1].date()} : {len(a)} variables identiques avec ou sans le futur.')
verifier_causalite([COUPES[1] + 111, COUPES[3] + 57])

# %% [markdown]
# ## 6. Le modèle de référence, et ce que valaient les anciens chiffres
#
# La référence issue de la recherche est une **forêt aléatoire** (*random forest* : des centaines d'arbres de décision qui votent) à l'horizon de 5 jours, avec 8 variables.
# Les 8 variables sont choisies dans chaque pli par **SHAP**, une méthode qui mesure la contribution de chaque variable aux prévisions d'un modèle.
# Le **SMOTE** complète l'apprentissage en fabriquant des exemples artificiels pour équilibrer les quatre classes.
#
# Les fonctions ci-dessous servent à toutes les expériences suivantes. Changer une seule chose à la fois permet de savoir ce qui aide vraiment.

# %%
from sklearn.base import clone
from sklearn.preprocessing import RobustScaler, StandardScaler, MinMaxScaler
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from imblearn.over_sampling import SMOTE
import xgboost as xgb
from xgboost import XGBClassifier
from lightgbm import LGBMClassifier
from catboost import CatBoostClassifier

NJ = CFG['n_jobs']
def modele(nom):
    if nom == 'RandomForest': return RandomForestClassifier(200, max_depth=6, min_samples_leaf=5, class_weight='balanced', random_state=SEED, n_jobs=NJ)
    if nom == 'XGBoost': return XGBClassifier(n_estimators=200, max_depth=4, learning_rate=.05, subsample=.8, colsample_bytree=.8, min_child_weight=3, random_state=SEED, n_jobs=NJ, verbosity=0)
    if nom == 'LightGBM': return LGBMClassifier(n_estimators=200, max_depth=5, learning_rate=.05, num_leaves=31, min_child_samples=10, subsample=.8, class_weight='balanced', random_state=SEED, verbose=-1, n_jobs=NJ)
    if nom == 'GradientBoosting': return GradientBoostingClassifier(n_estimators=100, learning_rate=.05, max_depth=3, min_samples_leaf=10, subsample=.8, random_state=SEED)
    if nom == 'CatBoost': return CatBoostClassifier(iterations=200, depth=6, learning_rate=.05, loss_function='MultiClass', auto_class_weights='Balanced', random_state=SEED, verbose=False, allow_writing_files=False, thread_count=NJ)
    if nom == 'LogisticRegression': return LogisticRegression(C=.1, max_iter=2000, class_weight='balanced')
    raise ValueError(nom)

class Pli:
    '''Données d'un pli : apprentissage purgé, test, mise à l'échelle estimée sur l'apprentissage.'''
    def __init__(self, h, k, X=None, vix=None, coupes=None, purge=None, debut=0):
        X = VAR if X is None else X; vix = VIX if vix is None else vix; coupes = COUPES if coupes is None else coupes
        self.h, self.k = h, k; a, b = coupes[k - 1], coupes[k]
        purge = h if purge is None else purge
        self.c = c = construire_cible(vix, h, a, purge=purge > 0)
        pos = np.arange(len(vix)); u = c.utile.values
        self.i_tr, self.i_te = pos[u & (pos >= debut) & (pos < a - purge)], pos[u & (pos >= a) & (pos < b)]
        self.i_tout = pos[(pos >= a) & (pos < b)]                     # toutes les séances du test, y compris les jours plats
        self.y_tr, self.y_te = c.y.values[self.i_tr], c.y.values[self.i_te]
        self.reg_tr, self.reg_te = c.reg.values[self.i_tr], c.reg.values[self.i_te]
        self.X, self.noms = X, np.array(X.columns); self._ech = {}
    def mat(self, cols):
        '''(apprentissage, fonction de transformation) pour les colonnes demandées : échelle robuste, manquants à la valeur neutre 0.'''
        A = self.X[list(cols)].values; sc = RobustScaler().fit(A[self.i_tr])
        f = lambda i: np.clip(np.nan_to_num(sc.transform(A[i])), -20, 20)
        return f(self.i_tr), f

def importance_shap(X, y, filtre=150):
    '''Classement des colonnes par SHAP exact pour arbres (calcul natif d'XGBoost), après un premier tri rapide.'''
    def pilote(A, n): return XGBClassifier(n_estimators=n, max_depth=4, learning_rate=.1, colsample_bytree=.5, tree_method='hist', max_bin=64, random_state=SEED, n_jobs=NJ, verbosity=0).fit(A, y)
    garde = np.arange(X.shape[1])
    if len(garde) > filtre: garde = np.argsort(-pilote(X, 25).feature_importances_, kind='stable')[:filtre]
    m = pilote(X[:, garde], 50); ech = np.random.default_rng(SEED).choice(len(X), min(500, len(X)), replace=False)
    sv = np.abs(m.get_booster().predict(xgb.DMatrix(X[ech][:, garde]), pred_contribs=True))[..., :-1]
    imp = sv.reshape(-1, sv.shape[-1]).mean(0); o = np.argsort(-imp, kind='stable')
    return garde[o], imp[o]

_CLASSEMENT = {}
def classement(p, cols, cle):
    '''Variables triées par importance dans le pli; gardé en mémoire car réutilisé par beaucoup d'expériences.'''
    cle = (cle, p.h, p.k)
    if cle not in _CLASSEMENT:
        A, _ = p.mat(cols); o, _imp = importance_shap(A, p.y_tr); _CLASSEMENT[cle] = [list(cols)[j] for j in o[:60]]
    return _CLASSEMENT[cle]

def reequilibrer(X, y, ech='SMOTE'):
    if ech is None: return X, y
    n = np.bincount(y, minlength=4); n = n[n > 0].min()
    if n < 7: return X, y                                             # trop peu d'exemples pour interpoler entre voisins
    return (SMOTE(random_state=SEED) if ech == 'SMOTE' else ech).fit_resample(X, y)

def proba4(m, X):
    '''Probabilités sur les 4 classes, même si l'une d'elles manquait dans l'apprentissage.'''
    P = np.zeros((len(X), 4)); P[:, np.asarray(m.classes_, int)] = m.predict_proba(X); return P

FAM_SOCLE = ('base', 'macro', 'garch', 'kalman', 'hmm', 'heston', 'vrp', 'sauts')
SOCLE = [c for c in VAR if FAM[c] in FAM_SOCLE]                       # socle commun des anciens notebooks, sans les indices révisés

def evaluer(h=CFG['h_ref'], n=CFG['n_ref'], algo='RandomForest', cols=None, cle='socle', ech='SMOTE', plis=None, faire_pli=None, choix=None, garder=False):
    '''Une expérience complète en walk-forward. Renvoie une ligne de scores par pli (et les prévisions si garder=True).'''
    L, prev = [], []
    for k in plis or range(1, CFG['n_plis'] + 1):
        p = (faire_pli or Pli)(h, k); cc = SOCLE if cols is None else cols
        sel = choix(p) if choix else classement(p, cc, cle)[:n]
        A, f = p.mat(sel); Xr, yr = reequilibrer(A, p.y_tr, ech)
        m = (modele(algo) if isinstance(algo, str) else clone(algo)).fit(Xr, yr); P = proba4(m, f(p.i_te))
        L.append({'pli': k, **scores(p.y_te, P.argmax(1), P[:, 2:].sum(1)), 'n_test': len(p.i_te)})
        if garder:
            Pt = proba4(m, f(p.i_tout)); prev.append(pd.DataFrame(Pt, index=p.X.index[p.i_tout], columns=CLASSES).assign(pli=k, reg=p.c.reg.values[p.i_tout], y=p.c.y.values[p.i_tout], ret=p.c.ret.values[p.i_tout], utile=p.c.utile.values[p.i_tout]))
    r = pd.DataFrame(L).set_index('pli')
    return (r, pd.concat(prev)) if garder else r

# Registre : toutes les expériences y sont inscrites et la synthèse finale est calculée à partir de lui
REGISTRE = []
def verdict(d):
    '''Règle fixée d'avance : il faut un écart moyen d'au moins 0,005 et le même signe dans presque tous les plis.'''
    m, n = d.mean(), len(d); tol = 1 if n >= 4 else 0
    if m >= .005 and (d > 0).sum() >= n - tol: return 'améliore'
    if m <= -.005 and (d < 0).sum() >= n - tol: return 'dégrade'
    return 'non concluant'
def inscrire(partie, essai, r, base=None, historique='', fuite=False):
    base = REF if base is None else base; d = (r.F1_dir - base.F1_dir).dropna()
    REGISTRE.append({'partie': partie, 'essai': essai, 'F1_dir': r.F1_dir.mean(), 'écart-type': r.F1_dir.std(), 'AUC_dir': r.AUC_dir.mean(), 'F1_UP_FORT': r.F1_UP_FORT.mean(), 'F1_DOWN_FORT': r.F1_DOWN_FORT.mean(),
                     'comparateur': base.F1_dir.reindex(d.index).mean(), 'écart F1_dir': d.mean(), 'plis gagnés': '—' if r is base else f'{(d > 0).sum()}/{len(d)}', 'verdict': 'comparateur' if r is base else 'non valable (fuite)' if fuite else verdict(d), 'historique': historique})
    return REGISTRE[-1]
def tableau(partie, cols=('F1_dir', 'écart-type', 'AUC_dir', 'F1_UP_FORT', 'F1_DOWN_FORT', 'écart F1_dir', 'plis gagnés', 'verdict')):
    display(pd.DataFrame([r for r in REGISTRE if r['partie'] == partie]).set_index('essai')[list(cols)].round(4))

t0 = time.time()
REF, PREV_REF = evaluer(garder=True)
print(f'Référence calculée en {time.time()-t0:.0f} s')
display(REF.round(4)); display(REF.agg(['mean', 'std']).round(4))
print('Variables retenues par pli :'); [print(f'  {k} :', ', '.join(_CLASSEMENT[('socle', CFG['h_ref'], k)][:CFG['n_ref']])) for k in range(1, 6)];

# %% [markdown]
# ### Ce que valaient vraiment les anciens chiffres
#
# Même modèle et mêmes réglages dans les quatre cas. Seule la préparation des données change :
#
# 1. **ancien alignement**, avec toutes les erreurs de la partie 3 ;
# 2. **dates corrigées, indices révisés** : NFCI et STLFSI décalés à leur date de publication, mais dans leur version d'aujourd'hui ;
# 3. **valeurs d'époque** : NFCI et STLFSI tels que publiés à l'origine, dès que les archives existent ;
# 4. **sans indice révisé** : NFCI et STLFSI retirés. C'est la référence retenue pour la suite.

# %%
COUPES_EP = bornes_plis(PAN_EPOQUE.index)
VAR_EP, FAM_EP = construire_variables(PAN_EPOQUE, COUPES_EP[0], ohlc=False)
TOUT = FAM_SOCLE + ('tension',)
EPOQUE = evaluer(cols=[c for c in VAR_EP if FAM_EP[c] in TOUT], cle='epoque', faire_pli=lambda h, k: Pli(h, k, X=VAR_EP, vix=PAN_EPOQUE['IDX_VIX'], coupes=COUPES_EP, purge=0))
REVISE = evaluer(cols=[c for c in VAR if FAM[c] in TOUT], cle='revise')

def panneau_premieres_publications():
    '''Remplace NFCI et STLFSI par leur première valeur publiée; avant le début des archives, la version révisée est gardée.'''
    d = pd.read_csv(DOSSIER / 'reference' / 'alfred_premieres_publications.csv', parse_dates=['semaine', 'publie_le']); P = PAN.copy()
    for sid, n in {'NFCI': 'NFCI', 'STLFSI4': 'STLFSI'}.items():
        e = d[d.serie == sid]; e = e[e.publie_le > e.publie_le.min()].drop_duplicates('publie_le', keep='last').set_index('publie_le').valeur.sort_index()
        r = BRUT['fred'][n]; r = pd.Series(r.values, index=date_publication(r, n)); s = pd.concat([r[r.index < e.index[0]], e, r[r.index > e.index[-1]]])
        P[f'FRED_{n}'] = s.reindex(PAN.index.union(s.index)).ffill().reindex(PAN.index)
    return P
VAR_PP, _ = construire_variables(panneau_premieres_publications(), COUPES[0])
PREMIERE = evaluer(cols=[c for c in VAR if FAM[c] in TOUT], cle='premiere', faire_pli=lambda h, k: Pli(h, k, X=VAR_PP))

HIST_REF = '0,6085 ± 0,022 (rapport)'
P6 = '6. Référence'
inscrire(P6, 'référence : sans indice révisé', REF, historique=HIST_REF)
inscrire(P6, 'ancien alignement (toutes les erreurs)', EPOQUE, historique=HIST_REF, fuite=True)
inscrire(P6, 'dates corrigées, indices révisés', REVISE, fuite=True)
inscrire(P6, 'valeurs d\'époque (premières publications)', PREMIERE)
tableau(P6)

rang = lambda V: [classement_rang.index('FRED_NFCI_var_5d') + 1 if 'FRED_NFCI_var_5d' in classement_rang else None for classement_rang in (_CLASSEMENT[(V, CFG['h_ref'], k)] for k in range(1, 6))]
print('Rang de la variation du NFCI sur 5 jours, par pli : révisé', rang('revise'), '| valeurs d\'époque', rang('premiere'))
fig, ax = plt.subplots(figsize=(8, 3))
for (n, r), c in zip({'ancien alignement': EPOQUE, 'dates corrigées, révisé': REVISE, 'valeurs d\'époque': PREMIERE, 'référence': REF}.items(), [GRIS, ORANGE, AQUA, BLEU]):
    ax.plot(r.index, r.F1_dir, marker='o', color=c, label=n)
ax.axhline(.5, color='#c2c2c2', lw=1); ax.set_xticks(range(1, 6)); ax.set_xlabel('période de test'); ax.set_ylabel('F1_dir'); ax.set_title('Le même modèle avec quatre préparations des données'); ax.legend(ncol=2, fontsize=8)
plt.show()
note(f"**Lecture.** Avec l'ancien alignement, on retrouve le chiffre du rapport : {fr(EPOQUE.F1_dir.mean())} contre 0,6085 publié. Avec les valeurs du NFCI et du STLFSI connues à l'époque, le même modèle tombe à {fr(PREMIERE.F1_dir.mean())}, "
     f"et sans ces deux indices il obtient {fr(REF.F1_dir.mean())}. L'écart de {fr(REVISE.F1_dir.mean() - PREMIERE.F1_dir.mean())} entre la version révisée et la version d'époque correspond à une information qui n'existait pas encore au moment de la prévision.")
note('La référence exclut donc ces deux indices par principe, car une donnée révisée ne peut pas servir à une prévision réelle. Ce choix ne dépend pas de son score. '
     'La troisième variante garde un défaut : avant 2011, faute d\'archives, son apprentissage utilise encore les valeurs révisées.')
