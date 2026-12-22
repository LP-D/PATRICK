# %% [markdown]
# ## 16. Apprentissage profond
#
# Les réseaux de neurones lisent ici les 20 derniers jours de chaque variable, au lieu d'un seul. Neuf architectures ont été explorées :
#
# - **LSTM** : réseau à mémoire, qui lit les jours l'un après l'autre ;
# - **TCN** et **CNN-LSTM** : filtres qui repèrent des motifs courts dans le temps ;
# - **Transformer** : mécanisme d'attention, qui pèse l'importance de chaque jour ;
# - **TFT** (*Temporal Fusion Transformer*) : attention et sélection de variables ;
# - **N-BEATS** : blocs qui corrigent tour à tour ce que les précédents n'ont pas expliqué ;
# - **Mamba** : modèle à espace d'états ;
# - **GNN** : réseau sur graphe, où chaque actif est un nœud relié à ceux qui lui ressemblent ;
# - **MLP** : réseau simple sans notion de temps, comme point de comparaison.
#
# TFT, Mamba et N-BEATS sont des versions simplifiées, comme dans les notebooks d'origine. Elles reprennent l'idée principale, pas toute l'architecture des articles.
#
# **Erreur corrigée.** Les anciennes fenêtres de 20 jours s'arrêtaient la veille du jour à prévoir et sautaient les jours plats. Les réseaux ne voyaient donc jamais les données du jour, alors que la forêt aléatoire les avait.
# Ici la fenêtre se termine le jour même. L'ancienne version est gardée pour le TFT, afin de mesurer l'effet.

# %%
import torch, torch.nn as nn, torch.nn.functional as F
torch.set_num_threads(NJ); D, DR, FEN = CFG['dl_cache'], .3, CFG['dl_fenetre']
tete = lambda d: nn.Sequential(nn.LayerNorm(d), nn.Linear(d, D), nn.GELU(), nn.Dropout(DR), nn.Linear(D, 4))
attention = lambda n: nn.TransformerEncoder(nn.TransformerEncoderLayer(D, 4, 2 * D, DR, batch_first=True, norm_first=True), n, enable_nested_tensor=False)
class MLP(nn.Module):
    def __init__(s, d): super().__init__(); s.f = tete(d)
    def forward(s, x): return s.f(x[:, -1])
class LSTM(nn.Module):
    def __init__(s, d): super().__init__(); s.l = nn.LSTM(d, D, 2, batch_first=True, dropout=DR); s.f = tete(D)
    def forward(s, x): return s.f(s.l(x)[0][:, -1])
class BlocTCN(nn.Module):
    def __init__(s, a, b, dil): super().__init__(); s.p = 2 * dil; s.c = nn.Conv1d(a, b, 3, dilation=dil); s.r = nn.Conv1d(a, b, 1) if a != b else nn.Identity(); s.d = nn.Dropout(DR)
    def forward(s, x): return F.gelu(s.d(s.c(F.pad(x, (s.p, 0)))) + s.r(x))
class TCN(nn.Module):
    def __init__(s, d): super().__init__(); s.n = nn.Sequential(BlocTCN(d, D, 1), BlocTCN(D, D, 2), BlocTCN(D, D, 4)); s.f = tete(D)
    def forward(s, x): return s.f(s.n(x.transpose(1, 2))[..., -1])
class Transformer(nn.Module):
    def __init__(s, d): super().__init__(); s.p = nn.Linear(d, D); s.pos = nn.Parameter(torch.randn(FEN, D) * .02); s.e = attention(2); s.f = tete(D)
    def forward(s, x): return s.f(s.e(s.p(x) + s.pos)[:, -1])
class CNN_LSTM(nn.Module):
    def __init__(s, d): super().__init__(); s.c = nn.Conv1d(d, D, 3); s.l = nn.LSTM(D, D, batch_first=True); s.f = tete(D)
    def forward(s, x): return s.f(s.l(F.gelu(s.c(F.pad(x.transpose(1, 2), (2, 0)))).transpose(1, 2))[0][:, -1])
class TFT(nn.Module):
    def __init__(s, d): super().__init__(); s.v = nn.Sequential(nn.Linear(d, D), nn.GELU(), nn.Linear(D, d), nn.Softmax(-1)); s.p = nn.Linear(d, D); s.l = nn.LSTM(D, D, batch_first=True); s.n = nn.LayerNorm(D); s.a = attention(1); s.g = nn.Linear(D, 2 * D); s.f = tete(D)
    def forward(s, x): x = s.p(x * s.v(x) * x.shape[-1]); z = s.n(s.l(x)[0] + x); a = s.a(z); return s.f((F.glu(s.g(a)) + z)[:, -1])
class NBEATS(nn.Module):
    def __init__(s, d): super().__init__(); e = d * FEN; s.b = nn.ModuleList([nn.Sequential(nn.Linear(e, 2 * D), nn.GELU(), nn.Dropout(DR), nn.Linear(2 * D, 2 * D), nn.GELU(), nn.Linear(2 * D, e + 4)) for _ in range(3)]); s.e = e
    def forward(s, x):
        r, o = x.flatten(1), 0
        for b in s.b: z = b(r); r = r - z[:, :s.e]; o = o + z[:, s.e:]
        return o
class CoucheSSM(nn.Module):
    '''Espace d'états diagonal : mémoire exponentielle apprise par canal, avec porte de sélection.'''
    def __init__(s): super().__init__(); s.a = nn.Parameter(torch.linspace(-1, 3, D)); s.g = nn.Linear(D, D); s.o = nn.Linear(D, D); s.n = nn.LayerNorm(D)
    def forward(s, x):
        z = s.n(x); L = x.shape[1]; a = torch.sigmoid(s.a); q = torch.arange(L); K = torch.tril(a[:, None, None] ** (q[:, None] - q[None]).clamp(min=0)) * (1 - a)[:, None, None]
        return x + s.o(torch.einsum('dts,bsd->btd', K, z) * torch.sigmoid(s.g(z)))
class Mamba(nn.Module):
    def __init__(s, d): super().__init__(); s.p = nn.Linear(d, D); s.c = nn.Sequential(CoucheSSM(), nn.Dropout(DR), CoucheSSM()); s.f = tete(D)
    def forward(s, x): return s.f(s.c(s.p(x))[:, -1])
class GNN(nn.Module):
    '''Deux passages de messages sur le graphe des corrélations; la prévision lit le nœud du VIX (nœud 0).'''
    def __init__(s, d): super().__init__(); s.a, s.b = nn.Linear(2 * d, D), nn.Linear(2 * D, D); s.f = tete(D)
    def forward(s, x):
        N = x.shape[1]; X, A = x[..., :-N], x[..., -N:]
        for l in (s.a, s.b): X = F.gelu(l(torch.cat([X, A @ X], -1)))
        return s.f(X[:, 0])
class PerteFocale(nn.Module):
    '''Donne plus de poids aux exemples difficiles et aux classes rares.'''
    def __init__(s, w): super().__init__(); s.w = w
    def forward(s, z, y): l = F.log_softmax(z, 1); t = F.one_hot(y, 4) * .9 + .025; return -(s.w[y][:, None] * (1 - l.exp()) ** 2 * t * l).sum(1).mean()

ACTIFS = [c for c in ('IDX_VIX', 'IDX_GSPC', 'IDX_IXIC', 'IDX_RUT', 'IDX_GDAXI', 'IDX_N225', 'IDX_HSI', 'XLF', 'XLK', 'XLE', 'XLU', 'XLV', 'JPM', 'XOM', 'MSFT', 'WMT') if c in PAN]
RA = np.log(PAN[ACTIFS]).diff().fillna(0).values; ADJ = np.zeros((len(PAN), len(ACTIFS), len(ACTIFS)), 'float32')
for t in range(60, len(PAN)): C = np.nan_to_num(np.abs(np.corrcoef(RA[t-59:t+1].T))); C[C < .4] = 0; np.fill_diagonal(C, 1); ADJ[t] = C / C.sum(1, keepdims=True)
NOEUD = [f'{a}_{s}' for a in ACTIFS for s in ('ret_1d', 'ret_5d', 'ret_20d', 'vol_20d', 'z_60d')]
def donnees_dl(p, graphe=False, retard=0):
    '''Fonction positions → tenseur (jours × fenêtre × variables), ou (jours × nœuds × [variables, liens]) pour le graphe.'''
    A, g = p.mat(NOEUD if graphe else classement(p, SOCLE, 'socle')[:12]); X = torch.tensor(np.clip(g(np.arange(len(PAN))), -5, 5), dtype=torch.float32)
    if graphe: Z = torch.cat([X.view(len(X), len(ACTIFS), -1), torch.tensor(ADJ)], -1); return lambda i: Z[torch.as_tensor(i)]
    dec = torch.arange(-FEN + 1, 1) - retard; return lambda i: X[(torch.as_tensor(i)[:, None] + dec).clamp(min=0)]
def entrainer(C, p, graine=SEED, **kw):
    torch.manual_seed(graine); f = donnees_dl(p, C is GNN, **kw); n = int(len(p.i_tr) * .85); tr = p.i_tr[:n]; va = p.i_tr[p.i_tr > tr[-1] + p.h]; y = torch.tensor(p.c.y.values, dtype=torch.long); m = C(f(tr[:2]).shape[-1] - (len(ACTIFS) if C is GNN else 0))
    w = 1 / np.bincount(p.y_tr[:n], minlength=4); perte = PerteFocale(torch.tensor(w / w.mean(), dtype=torch.float32)); o = torch.optim.AdamW(m.parameters(), 1e-3, weight_decay=1e-2); best, etat, att = np.inf, None, 0
    for ep in range(CFG['dl_epoques']):
        m.train()
        for b in torch.as_tensor(tr)[torch.randperm(len(tr))].split(128): o.zero_grad(); perte(m(f(b)), y[b]).backward(); nn.utils.clip_grad_norm_(m.parameters(), 1.); o.step()
        m.eval()
        with torch.no_grad(): v = perte(m(f(va)), y[va]).item()
        if v < best - 1e-4: best, etat, att = v, {k: t.clone() for k, t in m.state_dict().items()}, 0
        else:
            att += 1
            if att >= 4: break
    m.load_state_dict(etat); m.eval()
    with torch.no_grad(): return torch.softmax(m(f(p.i_te)), 1).numpy()
P16 = '16. Apprentissage profond'; ARCHI = [MLP, LSTM, TCN, Transformer, CNN_LSTM, TFT, NBEATS, Mamba, GNN]; t0 = time.time(); DLP = {}
HD = {'TFT': '0,559 ± 0,049 en walk-forward ; 0,6225 en découpage unique', 'CNN_LSTM': '0,6188 en découpage unique (h3)'}
base = REF.loc[CFG['dl_plis']]; lig = lambda P: pd.DataFrame([{'pli': k, **scores(PLIS_REF[k].y_te, v.argmax(1), v[:, 2:].sum(1))} for k, v in P.items()]).set_index('pli')
for C in ARCHI: DLP[C.__name__] = {k: entrainer(C, PLIS_REF[k]) for k in CFG['dl_plis']}; inscrire(P16, C.__name__.replace('_', '-'), lig(DLP[C.__name__]), base=base, historique=HD.get(C.__name__, ''))
inscrire(P16, 'TFT, ancienne fenêtre (s\'arrête la veille)', lig({k: entrainer(TFT, PLIS_REF[k], retard=1) for k in CFG['dl_plis']}), base=base)
inscrire(P16, 'moyenne des 9 réseaux', lig({k: np.mean([DLP[n][k] for n in DLP], axis=0) for k in CFG['dl_plis']}), base=base)
tableau(P16); print(f'{len(ARCHI) + 1} réseaux × {len(CFG["dl_plis"])} plis entraînés en {time.time()-t0:.0f} s')
note(f"Les réseaux sont évalués sur {len(CFG['dl_plis'])} plis ({', '.join(map(str, CFG['dl_plis']))}) et comparés à la forêt aléatoire sur ces mêmes plis. Le profil rapide utilise de petits réseaux et {CFG['dl_epoques']} passages au maximum : ces scores donnent un ordre de grandeur, pas le maximum atteignable.")

# %% [markdown]
# ## 17. Modèles économétriques : VAR et VECM
#
# Un **VAR** (vecteur autorégressif) prévoit plusieurs séries ensemble à partir de leur passé commun. Un **VECM** ajoute l'hypothèse que certaines séries reviennent vers un équilibre de long terme (*cointégration*, testée ici par la méthode de Johansen).
#
# Les modèles sont estimés sur chaque apprentissage. La prévision du VIX à *h* jours est ensuite rangée dans les quatre classes et notée comme les autres.
# Correction : le test de Johansen s'arrête maintenant au premier rang non rejeté, comme le prévoit la méthode.

# %%
from statsmodels.tsa.api import VAR as ModeleVAR
from statsmodels.tsa.vector_ar.vecm import VECM, coint_johansen
SYS = pd.DataFrame({'VIX': np.log(PAN['IDX_VIX']), 'SPX': np.log(PAN['IDX_GSPC']), 'T10Y2Y': PAN['FRED_T10Y2Y'], 'EFFR': PAN['FRED_EFFR']}).dropna(); S0 = len(PAN) - len(SYS); Sv = SYS.values
def prevoir_niveaux(coefs, cst, pos, h):
    H = [Sv[pos - S0 - j] for j in range(len(coefs))]                   # du plus récent au plus ancien
    for _ in range(h): H = [cst + sum(H[j] @ coefs[j].T for j in range(len(coefs)))] + H[:-1]
    return H[0][:, 0]
L, INFO = {}, []
for k in range(1, 6):
    tr = Sv[:COUPES[k-1] - S0]; mod = ModeleVAR(tr); lag = max(1, mod.select_order(10).bic); v = mod.fit(lag); jo = coint_johansen(tr, 0, max(lag - 1, 1)); rej = jo.lr1 > jo.cvt[:, 1]; rang = int(np.argmin(rej)) if not rej.all() else len(rej)
    INFO.append({'pli': k, 'retards (BIC)': lag, 'stable': v.is_stable(), 'rang de cointégration': rang, 'ancien décompte': int(np.max(np.where(rej)[0]) + 1) if rej.any() else 0}); mods = {'VAR en niveaux': (v.coefs, v.intercept)}
    if 0 < rang < 4: ve = VECM(tr, k_ar_diff=max(lag - 1, 1), coint_rank=rang, deterministic='co').fit(); mods['VECM'] = (ve.var_rep, ve.const.ravel())
    for h in CFG['horizons']:
        p = PLIS_REF[k] if h == CFG['h_ref'] else Pli(h, k)
        for n, (co, cs) in mods.items():
            r = np.exp(prevoir_niveaux(co, cs, p.i_te, h) - Sv[p.i_te - S0, 0]) - 1; c = p.c.iloc[p.i_te]; L.setdefault((n, h), []).append({'pli': k, **scores(p.y_te, np.select([r < c.bas, r < 0, r < c.haut], [0, 1, 2], 3), r)})
display(pd.DataFrame(INFO).set_index('pli')); P17 = '17. VAR et VECM'
HV = {'VAR en niveaux': dict(zip([1, 2, 3, 5, 7, 10], ['0,5302', '0,5399', '0,5409', '0,5495', '0,5483', '0,5321'])), 'VECM': {h: '0,5365 en moyenne' for h in CFG['horizons']}}
for (n, h), r in L.items(): inscrire(P17, f'{n}, horizon {h} j', pd.DataFrame(r).set_index('pli'), base=PAR_H[h], historique=HV[n].get(h, ''))
tableau(P17)

# %% [markdown]
# ### Qui influence le VIX ?
#
# Le test de **causalité de Granger** demande si le passé d'une série améliore la prévision du VIX (une valeur p inférieure à 0,05 répond « oui »). Ce n'est pas une causalité au sens courant.
# La décomposition de variance (**FEVD**) attribue l'incertitude sur le VIX à 20 jours à chaque série, et la réponse impulsionnelle (**IRF**) trace l'effet d'un choc.
#
# Le NFCI est réintroduit ici dans ses deux versions, révisée et d'époque, sur la même période.

# %%
from statsmodels.tsa.stattools import adfuller
print('Test de racine unitaire (valeur p < 0,05 : la série revient vers sa moyenne) :', {c: round(adfuller(SYS[c], maxlag=10)[1], 3) for c in SYS})
PPUB = panneau_premieres_publications(); G = SYS.assign(NFCI_revise=PAN['FRED_NFCI'], NFCI_epoque=PPUB['FRED_NFCI']).loc['2011-07-01':]; L = []
for c in ('SPX', 'T10Y2Y', 'EFFR', 'NFCI_revise', 'NFCI_epoque'):
    dg = G[['VIX', c]].diff().dropna().values
    r = ModeleVAR(dg).fit(10); L.append({'série': c, 'valeur p (→ VIX)': r.test_causality(0, [1], kind='wald').pvalue})
GRANGER = pd.DataFrame(L).set_index('série'); display(GRANGER.round(4))
vd = ModeleVAR(SYS.diff().dropna().values).fit(10); fe = vd.fevd(20).decomp[0][-1]; print('Part de chaque série dans l\'incertitude sur le VIX à 20 jours :', {c: f'{x:.1%}' for c, x in zip(SYS, fe)}, '(historique : VIX 96,3 %)')
ir = vd.irf(20); cu, se = ir.orth_cum_effects, ir.cum_effect_stderr(orth=True); fig, axs = plt.subplots(1, 3, figsize=(10, 2.8), sharey=True)
for a, j in zip(axs, (1, 2, 3)): a.plot(cu[:, 0, j]); a.fill_between(range(21), cu[:, 0, j] - 1.96 * se[:, 0, j], cu[:, 0, j] + 1.96 * se[:, 0, j], alpha=.15); a.axhline(0, color='#c2c2c2', lw=1); a.set_title(f'choc sur {list(SYS)[j]}'); a.set_xlabel('jours')
axs[0].set_ylabel('effet cumulé sur log(VIX)'); plt.tight_layout(); plt.show()
