# %% [markdown]
# # Recherche VIX : notebook maître
#
# Le VIX est l'indice qui mesure la volatilité attendue du S&P 500 sur un mois, d'après le prix des options.
# Ce notebook reprend **toute la recherche menée dans ce projet** pour répondre à une question : peut-on prévoir si le VIX
# va monter ou baisser, et de combien, dans les prochains jours ?
#
# Il remplace 45 anciens notebooks. Chaque piste explorée y est recalculée avec le même protocole, sur les mêmes données,
# puis comparée au même modèle de référence. Le tableau de la dernière partie indique où se trouve la logique de chaque ancien notebook.
#
# ## Comment le lancer
#
# 1. Choisir le noyau Python de `patrick/.venv` (en haut à droite dans VS Code).
# 2. Cliquer sur **Tout exécuter** (*Run All*). Aucune saisie n'est demandée.
#
# Le premier lancement télécharge les données (Yahoo Finance et FRED, la base de la Réserve fédérale de Saint-Louis) puis les garde
# dans `notebooks/.cache_vix/`. Les suivants relisent ce cache. Pour des données fraîches, mettre `rafraichir_donnees` à `True` dans la configuration.
#
# Deux profils existent. `rapide` (par défaut) exécute toutes les parties avec un univers et des grilles réduits.
# `complet` élargit l'univers et les grilles, et demande plusieurs heures.
#
# ## Comment lire les résultats
#
# - **historique** : chiffre publié par un ancien notebook ou par le rapport, avec son protocole d'époque. Il n'est pas recalculé.
# - **recalculé** : chiffre produit par ce notebook, avec le protocole corrigé.
#
# Les deux ne sont pas directement comparables. Les anciens calculs contenaient des erreurs qui les avantageaient ou les faussaient, décrites en partie 3.
#
# > Ce notebook décrit des mesures statistiques. Il ne constitue pas un conseil en investissement.

# %% [markdown]
# ## 1. Configuration
#
# Tous les réglages sont dans cette cellule. Le reste du notebook n'a pas besoin d'être modifié.

# %%
import os
os.environ.setdefault('OMP_NUM_THREADS', '2')          # avant numpy : laisse du processeur aux autres programmes
import sys, time, json, math, warnings, itertools, contextlib, io, logging
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from IPython.display import display, Markdown

T_DEBUT = time.time()
SEED = 42
np.random.seed(SEED)

PROFIL = os.environ.get('VIX_PROFIL', 'rapide')        # 'rapide' ou 'complet'

CFG = dict(
    debut='2000-01-01',
    rafraichir_donnees=False,
    seuil_plat=0.003,          # variation du VIX inférieure à 0,3 % : jour jugé « plat », exclu de l'apprentissage et des scores
    n_plis=5, part_min_train=0.40,
    h_ref=5, n_ref=8,          # configuration de référence : horizon 5 jours, 8 variables
    n_jobs=2,
    horizons=[1, 3, 5, 7, 10],
    grille_n=[3, 5, 8, 12, 20, 30],
    dl_plis=[1, 3, 5], dl_epoques=12, dl_fenetre=20, dl_cache=32,
    essais_optuna=12, tirages_bootstrap=500,
    couts=0.0010,              # frais par unité échangée : 0,10 %
)
if PROFIL == 'complet':
    CFG.update(horizons=[1, 2, 3, 5, 7, 10], grille_n=[3, 5, 8, 10, 12, 14, 17, 20, 30],
               dl_plis=[1, 2, 3, 4, 5], dl_epoques=60, dl_cache=128, essais_optuna=60, tirages_bootstrap=2000, n_jobs=4)
elif PROFIL != 'rapide':
    raise ValueError("PROFIL doit valoir 'rapide' ou 'complet'")

# Dossiers de travail, à côté du notebook quel que soit le dossier de lancement
ICI = Path.cwd()
DOSSIER = next(p for p in [ICI, ICI / 'notebooks', *[q / 'notebooks' for q in ICI.parents]] if (p / 'VIX_RESEARCH_CONSOLIDATED.ipynb').exists())
CACHE = DOSSIER / '.cache_vix'; CACHE.mkdir(exist_ok=True)
SORTIES = DOSSIER / 'sorties_vix'; SORTIES.mkdir(exist_ok=True)

warnings.filterwarnings('ignore', category=FutureWarning)
warnings.filterwarnings('ignore', category=UserWarning, module='sklearn')
warnings.filterwarnings('ignore', message='All-NaN slice')      # variable encore inexistante dans un apprentissage ancien (VVIX, VIX9D…) : mise à 0
pd.set_option('display.width', 160, 'display.max_columns', 40, 'display.max_rows', 80, 'display.precision', 4)

# Style des graphiques
BLEU, ORANGE, AQUA, JAUNE, ROSE, VERT, VIOLET, ROUGE = '#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'
ENCRE, GRIS, GRILLE = '#191919', '#666666', '#e7e7e7'
plt.rcParams.update({
    'figure.figsize': (9, 3.6), 'figure.dpi': 90, 'figure.facecolor': 'white', 'axes.facecolor': 'white',
    'axes.edgecolor': '#c2c2c2', 'axes.spines.top': False, 'axes.spines.right': False, 'axes.grid': True, 'axes.axisbelow': True,
    'grid.color': GRILLE, 'grid.linewidth': 0.8, 'axes.labelcolor': GRIS, 'xtick.color': GRIS, 'ytick.color': GRIS, 'text.color': ENCRE,
    'axes.titlesize': 11, 'axes.titleweight': 'bold', 'axes.titlelocation': 'left', 'axes.titlecolor': ENCRE,
    'legend.frameon': False, 'lines.linewidth': 2, 'font.size': 9,
    'axes.prop_cycle': plt.cycler(color=[BLEU, ORANGE, AQUA, JAUNE, ROSE, VERT, VIOLET, ROUGE]),
})
fr = lambda x, d=3: '—' if x is None or not np.isfinite(x) else f'{x:.{d}f}'.replace('.', ',')
def note(texte): display(Markdown(texte))

print(f'Profil : {PROFIL} | Python {sys.version.split()[0]} | pandas {pd.__version__}')

# %% [markdown]
# ## 2. Données
#
# Quatre familles de séries quotidiennes, toutes gratuites :
#
# - la famille du VIX : VIX, VVIX (volatilité du VIX), VIX à 9 jours et à 3 mois, SKEW (prix des options de protection extrême) ;
# - des indices, fonds cotés, matières premières et devises ;
# - quelques grandes actions ;
# - quatre séries macroéconomiques de FRED : NFCI et STLFSI4 (indices de tension financière), T10Y2Y (écart de taux 10 ans − 2 ans), EFFR (taux directeur américain).
#
# Une série est gardée si elle couvre au moins 85 % de la période (30 % pour la famille du VIX, plus récente).

# %%
FAMILLE_VIX = '^VIX ^VVIX ^VIX9D ^VIX3M ^SKEW ^VXN'.split()
UNIVERS = ('^GSPC ^IXIC ^RUT ^FTSE ^N225 ^HSI ^GDAXI ^FCHI ^STOXX50E ^BVSP ^AXJO '
           'SPY QQQ IWM TLT IEF SHY LQD HYG TIP GLD SLV USO UUP FXE FXY FXA EEM EFA EWJ EWG EWZ EWH EWU EWA '
           'XLK XLF XLE XLV XLU XLP XLI XLY XLB VNQ IYR SMH IBB XHB KRE GDX '
           'AAPL MSFT AMZN NVDA JPM BAC GS JNJ KO WMT XOM CVX GE BA CAT SBUX LUV T').split()
if PROFIL == 'complet':
    UNIVERS += ('^DJI ^IBEX ^AORD GOOG META TSLA V MA PG UNH HD PEP DIS VZ CSCO ORCL CRM AMD NFLX ADBE INTC CMCSA PFE ABT LLY DHR COST CMG MCD ACN '
                'QCOM TXN BABA ASML WFC BLK SCHW MS COF AXP EQR PLD AMT EQIX CCI PSA MRK BMY AMGN GILD VRTX CI HUM RTX LMT NOC GD DE ITT PAYX CTAS MMM HON '
                'ETN EMR JCI PTC COP SLB EOG OXY VLO PSX MPC HAL DVN FCX NEM NUE LIN APD SHW ECL DD DOW IP BHP RIO VALE GLNCY SCCO AEM WPM '
                'SAP SONY TM HMC SIEGY NVO NVS AZN GSK SNY UL DEO BP SHEL TTE EWI EWP EWQ EWL EWN EWD EWK EWO EWC EWW EWY EWT EWS EWM FXI EZU IEV VGK VPL '
                'IWB IWD IWF IWN IWO IVV IVW IVE IJH IJR MDY DIA RSP OEF SOXX IGV IGM IYW IYF IYE IYH IYZ IYT IDU IYK IYC IYM XME XOP XBI ITB '
                'AGG BND MBB SHV IEI TLH EMB BWX DBC DBA PPLT FXB FXC FXF').split()
UNIVERS = list(dict.fromkeys(UNIVERS))
ETP = ['VIXY', 'VXX']                                  # produits cotés sur le VIX, réservés à la partie 18
FRED = {'NFCI': 'NFCI', 'STLFSI': 'STLFSI4', 'T10Y2Y': 'T10Y2Y', 'EFFR': 'EFFR'}
nom_col = lambda t: t.replace('^', 'IDX_').replace('-', '_')

def telecharger_yahoo(tickers):
    '''Cours ajustés + OHLC. Les titres absents du lot sont redemandés un par un : un échec ne fait perdre que ce titre.'''
    import yfinance as yf
    logging.getLogger('yfinance').setLevel(logging.CRITICAL)
    brut = yf.download(tickers, start=CFG['debut'], auto_adjust=True, progress=False, threads=4, group_by='ticker')
    out, perdus = {}, []
    for t in tickers:
        d = brut[t].dropna(how='all') if t in brut.columns.get_level_values(0) else pd.DataFrame()
        if len(d) < 100:
            with contextlib.redirect_stderr(io.StringIO()):
                d = yf.Ticker(t).history(start=CFG['debut'], auto_adjust=True)
        if len(d) < 100: perdus.append(t); continue
        d.index = pd.DatetimeIndex(d.index).tz_localize(None).normalize()
        out[t] = d[['Open', 'High', 'Low', 'Close']].astype('float64')
    if perdus: print('Titres introuvables chez Yahoo :', ', '.join(perdus))
    return out

def telecharger_fred(series):
    '''FRED sans clé, par son export CSV public.'''
    out = {}
    for nom, sid in series.items():
        d = pd.read_csv(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}', na_values='.', index_col=0, parse_dates=True)
        out[nom] = d.iloc[:, 0].dropna().loc[CFG['debut']:]
    return out

def charger():
    f = CACHE / f'donnees_{PROFIL}.pkl'
    if f.exists() and not CFG['rafraichir_donnees']:
        return pd.read_pickle(f)
    t = time.time()
    try:
        ohlc = telecharger_yahoo(FAMILLE_VIX + UNIVERS + ETP)
        if '^VIX' not in ohlc or '^GSPC' not in ohlc:
            raise RuntimeError('Yahoo n\'a pas renvoyé le VIX ou le S&P 500')
        fred = telecharger_fred(FRED)
    except Exception as e:
        if f.exists():
            print(f'Téléchargement impossible ({type(e).__name__}) : reprise du cache existant.')
            return pd.read_pickle(f)
        raise RuntimeError('Téléchargement impossible et aucun cache disponible. Vérifier la connexion Internet puis relancer.') from e
    # la séance du jour peut être incomplète : on s'arrête à la veille
    veille = pd.Timestamp.today().normalize() - pd.Timedelta(days=1)
    d = {'ohlc': {k: v.loc[:veille] for k, v in ohlc.items()}, 'fred': {k: v.loc[:veille] for k, v in fred.items()}}
    pd.to_pickle(d, f)
    print(f'Données téléchargées en {time.time()-t:.0f} s.')
    return d

BRUT = charger()
vix_brut = BRUT['ohlc']['^VIX']['Close'].dropna()
print(f"{len(BRUT['ohlc'])} séries Yahoo, {len(BRUT['fred'])} séries FRED")
print(f'VIX : {len(vix_brut)} séances, du {vix_brut.index[0]:%d/%m/%Y} au {vix_brut.index[-1]:%d/%m/%Y}')

# %% [markdown]
# ## 3. Aligner les séries sans voir le futur
#
# C'est l'étape où une recherche de ce type se trompe le plus facilement. On dit qu'il y a **fuite** quand le modèle utilise, à une date donnée,
# une information qui n'était pas encore connue. La relecture des anciens notebooks a montré plusieurs erreurs, corrigées ici :
#
# | Problème dans les anciens notebooks | Correction |
# |---|---|
# | Les séries FRED étaient datées de la période décrite. Le NFCI d'une semaine est pourtant publié la semaine suivante. | Chaque valeur est datée de sa **publication** (un jour ouvré pour les séries quotidiennes, sept jours pour les hebdomadaires). |
# | Le calendrier mélangeait les séances de toutes les places. Un jour férié américain devenait une fausse séance où le VIX « ne bougeait pas ». | Seules les séances réelles du VIX sont gardées. |
# | Les trous de début de série étaient remplis avec la première valeur future (`bfill`). | Le passé inconnu reste inconnu, puis prend une valeur neutre. |
# | Les derniers jours d'apprentissage avaient une cible qui se réalisait pendant la période de test. | Ces jours sont retirés (**purge** de *h* jours), y compris du calcul des seuils. |
#
# La fonction ci-dessous sait construire les deux versions, `corrige` et `epoque`, pour mesurer l'effet de ces erreurs en partie 6.
#
# Un cinquième problème est plus discret. Le NFCI et le STLFSI sont **révisés** : leur passé est recalculé à chaque publication, avec des données postérieures.
# FRED donne la version d'aujourd'hui, pas celle que l'on pouvait lire à l'époque. Or le NFCI était la variable la plus utilisée de toute la recherche.
# Le fichier `reference/alfred_premieres_publications.csv` contient les valeurs réellement publiées à l'époque (source : ALFRED, les archives de FRED, relevé du 22/12/2026 ;
# elles existent depuis juin 2011 pour le NFCI et novembre 2022 pour le STLFSI4). La partie 6 mesure ce que ces révisions changent.

# %%
def date_publication(s, nom):
    ecart = pd.Series(s.index).diff().dt.days.median()
    if ecart <= 4:  return s.index + pd.offsets.BDay(1)
    if ecart <= 10: return s.index + pd.Timedelta(days=7)
    raise ValueError(f'{nom} : fréquence non prévue')

def construire_panneau(mode='corrige'):
    clot = {nom_col(t): d['Close'].dropna() for t, d in BRUT['ohlc'].items() if t not in ETP}
    if mode == 'epoque':
        cal = pd.DatetimeIndex(sorted(set().union(*[s.index for s in clot.values()])))
    else:
        cal = clot['IDX_VIX'].index
    aligne = lambda s: s.reindex(cal.union(s.index)).ffill().reindex(cal)
    cols = {}
    fam = {nom_col(t) for t in FAMILLE_VIX}
    for c, s in clot.items():
        a = aligne(s[~s.index.duplicated(keep='last')])
        if a.notna().mean() >= (0.30 if c in fam else 0.85): cols[c] = a
    for n, s in BRUT['fred'].items():
        if mode == 'corrige':
            s = pd.Series(s.values, index=date_publication(s, n)); s = s[~s.index.duplicated(keep='last')].sort_index()
        cols[f'FRED_{n}'] = aligne(s)
    df = pd.DataFrame(cols, index=cal)
    return df.bfill() if mode == 'epoque' else df

PAN = construire_panneau('corrige')
PAN_EPOQUE = construire_panneau('epoque')
print(f'Panneau corrigé : {PAN.shape[0]} séances × {PAN.shape[1]} séries')
print(f'Panneau d\'époque : {PAN_EPOQUE.shape[0]} lignes, dont {len(PAN_EPOQUE.index.difference(PAN.index))} jours où le VIX n\'est pas coté')
assert PAN.index.equals(vix_brut.index)

# %% [markdown]
# ### Découpage dans le temps (*walk-forward*)
#
# On n'évalue jamais un modèle sur son passé. L'historique est coupé en 5 périodes de test qui se suivent. Pour chacune, le modèle apprend uniquement sur ce qui la précède.
# C'est ce qu'on appelle un **walk-forward**, ici à fenêtre croissante : le premier apprentissage utilise 40 % de l'historique, le dernier presque tout.

# %%
def bornes_plis(index, n=CFG['n_plis'], part=CFG['part_min_train']):
    c0 = int(len(index) * part); pas = (len(index) - c0) // n
    return [c0 + k * pas for k in range(n)] + [len(index)]

COUPES = bornes_plis(PAN.index)
PLIS = pd.DataFrame([{'pli': k + 1, 'apprentissage jusqu\'au': PAN.index[COUPES[k] - 1].date(), 'test du': PAN.index[COUPES[k]].date(),
                      'test au': PAN.index[COUPES[k + 1] - 1].date(), 'séances de test': COUPES[k + 1] - COUPES[k]} for k in range(CFG['n_plis'])]).set_index('pli')
display(PLIS)

VIX = PAN['IDX_VIX']
fig, ax = plt.subplots(figsize=(10, 3.4))
ax.plot(VIX.index, VIX, lw=1.2)
for k in range(CFG['n_plis']):
    a, b = PAN.index[COUPES[k]], PAN.index[COUPES[k + 1] - 1]
    if k % 2 == 0: ax.axvspan(a, b, color='#efefef', zorder=0)
    ax.text(a + (b - a) / 2, VIX.max() * 0.97, f'test {k+1}', ha='center', color=GRIS, fontsize=8)
ax.set_title('VIX et périodes de test'); ax.set_ylabel('points')
plt.show()

# %% [markdown]
# ## 4. La cible : direction et amplitude
#
# Pour un horizon de *h* jours, on calcule la variation du VIX entre aujourd'hui et dans *h* jours, puis on la range dans quatre classes :
#
# | Code | Classe | Sens |
# |---|---|---|
# | 0 | `DOWN_FORT` | forte baisse (parmi les 25 % les plus basses) |
# | 1 | `DOWN_FAIBLE` | baisse modérée |
# | 2 | `UP_FAIBLE` | hausse modérée |
# | 3 | `UP_FORT` | forte hausse (parmi les 25 % les plus hautes) |
#
# Les seuils de 25 % sont calculés séparément selon le **régime**, c'est-à-dire le niveau du VIX : `CALM`, `NORMAL` ou `STRESS` (tiers bas, médian et haut).
# Tout est estimé sur la période d'apprentissage seulement. Les jours presque plats (moins de 0,3 % de variation) sont exclus des scores.
#
# **Scores utilisés**
#
# - **F1_dir** : qualité de la prévision hausse/baisse, moyenne des deux sens. 0,50 correspond à peu près au hasard, 1 à la perfection.
# - **AUC_dir** : probabilité que le modèle classe une hausse au-dessus d'une baisse. 0,50 correspond au hasard. Ce score ne dépend pas du seuil de décision.
# - **F1_UP_FORT** et **F1_DOWN_FORT** : parmi les vraies hausses (ou baisses), capacité à reconnaître les fortes.

# %%
from sklearn.metrics import f1_score, accuracy_score, roc_auc_score
CLASSES = ['DOWN_FORT', 'DOWN_FAIBLE', 'UP_FAIBLE', 'UP_FORT']
REGIMES = ['CALM', 'NORMAL', 'STRESS']

def construire_cible(vix, h, coupe, purge=True):
    '''Cible à h jours. Seuils et régimes estimés avant `coupe`; si purge, sans les h derniers jours dont l'issue n'est connue qu'après.'''
    ret = vix.shift(-h) / vix - 1
    q33, q67 = vix.iloc[:coupe].quantile([1/3, 2/3])
    reg = pd.Series(np.select([vix < q33, vix >= q67], [0, 2], 1), index=vix.index)
    fin = coupe - h if purge else coupe
    utile = ret.notna() & (ret.abs() >= CFG['seuil_plat'])
    train = utile & (np.arange(len(vix)) < fin)
    bas, haut = {}, {}
    for r in range(3):
        v = ret[train & (reg == r)]
        v = v if len(v) >= 20 else ret[train]
        bas[r], haut[r] = v.quantile(0.25), v.quantile(0.75)
    b, H = reg.map(bas), reg.map(haut)
    y = pd.Series(np.select([ret < b, ret < 0, ret < H], [0, 1, 2], 3), index=vix.index)
    return pd.DataFrame({'ret': ret, 'reg': reg, 'y': y, 'utile': utile, 'bas': b, 'haut': H})

def scores(y, p, proba_up=None):
    y, p = np.asarray(y), np.asarray(p)
    yd, pd_ = y >= 2, p >= 2
    m = {'F1_dir': f1_score(yd, pd_, average='macro', zero_division=0), 'Acc_dir': accuracy_score(yd, pd_)}
    m['AUC_dir'] = roc_auc_score(yd, proba_up) if proba_up is not None and 0 < yd.sum() < len(yd) else np.nan
    m['F1_4cls'] = f1_score(y, p, average='macro', labels=[0, 1, 2, 3], zero_division=0)
    m['F1_UP_FORT'] = f1_score(y[yd] == 3, p[yd] == 3, zero_division=0) if yd.sum() >= 10 else np.nan
    m['F1_DOWN_FORT'] = f1_score(y[~yd] == 0, p[~yd] == 0, zero_division=0) if (~yd).sum() >= 10 else np.nan
    return m

lignes = []
for h in CFG['horizons']:
    c = construire_cible(VIX, h, COUPES[0]); u = c[c.utile]
    lignes.append({'horizon (jours)': h, 'jours plats exclus': f"{1 - c.utile[c.ret.notna()].mean():.1%}", 'part de hausses': f"{(u.y >= 2).mean():.1%}",
                   **{n: f'{(u.y == i).mean():.1%}' for i, n in enumerate(CLASSES)}})
display(pd.DataFrame(lignes).set_index('horizon (jours)'))
note('La part de hausses est inférieure à 50 % : le VIX monte vite et redescend lentement. Répondre toujours « baisse » donne donc une exactitude supérieure à 50 %, '
     'mais un F1_dir d\'environ 0,35. C\'est la raison pour laquelle on suit le F1_dir plutôt que l\'exactitude.')
