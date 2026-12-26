import sys,pickle; sys.path.insert(0,__file__.replace("\\","/").rsplit("/",1)[0])
from data import *
from patrick.placements import oos_judge as J, optimize as O
from patrick.placements.composition_bands import composition_bands
from patrick.placements.convex import min_variance,tangent,equal_risk
r=pickle.load(open(sys.argv[1],"rb"))
for n,x in r.items():
    e=x["excess"]
    for a,b in (("penalised_min_vol","min_vol"),("nco","min_vol"),("herc","risk_parity"),("robust_cvar","min_cvar"),("bagged_max_sharpe","max_sharpe")):
        g=J.paired_gap(e[a].to_numpy(),e[b].to_numpy()); print(n,a,"-",b,f"{g['gap']:+.3f} [{g['low']:+.3f};{g['high']:+.3f}] p={g['p']:.2f}")
mv=lambda t,c,h=None:pd.Series(min_variance(O.shrunk_cov(t.drop(columns=c))),index=t.columns.drop(c))
ms=lambda t,c,h=None:pd.Series(tangent(O.shrunk_cov(t.drop(columns=c)),t.drop(columns=c).sub(t[c],axis=0).mean().to_numpy()),index=t.columns.drop(c))
rp=lambda t,c,h=None:pd.Series(equal_risk(O.shrunk_cov(t.drop(columns=c))),index=t.columns.drop(c))
U=universes()
for n,w in (("industries",120),("taille_valeur",120),("etf",60)):
    R=U[n]
    for k,f in (("variance min",mv),("Sharpe max",ms),("parité",rp)):
        inn=[];keep=[];tot=[]
        for t in range(w,len(R)-w+1,w):
            b=composition_bands(R.iloc[t-w:t],"cash",f,100); nx=f(R.iloc[t:t+w],"cash").reindex(b.index).fillna(0); b=b.drop("cash"); nx=nx.drop("cash")
            inn.append(((nx>=b.low-1e-6)&(nx<=b.high+1e-6)).mean()); keep.append(np.minimum(nx,b.stable).sum()/max(b.stable.sum(),1e-9)); tot.append(b.stable.sum())
        print(n,k,"poids de la fenêtre suivante dans la bande 90 %%: %.0f%%, part stable %.0f%%, dont retrouvée %.0f%% (%d fenêtres)"%(100*np.mean(inn),100*np.mean(tot),100*np.mean(keep),len(inn)))
