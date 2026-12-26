import sys; sys.path.insert(0,__file__.replace("\\","/").rsplit("/",1)[0])
from data import *
from patrick.placements import oos_judge as J, exposure_rules as ex, rebalance_rules as rb, online_weights as ow, asset_location as loc, horizon_rules as hz
from patrick.placements.optimize import mdd_series,cagr
U=universes()
def sh(a): return float(J.sharpe(np.asarray(a)))
def gap(a,b): 
    g=J.paired_gap(np.asarray(a),np.asarray(b)); return f"{g['gap']:+.3f} [{g['low']:+.3f};{g['high']:+.3f}] p={g['p']:.2f}"
def mix(panel,share):  # panel cols m,cash ; share series
    s=share; return lambda t,held: pd.Series({"m":float(s.iloc[t]),"cash":1-float(s.iloc[t])}) if np.isfinite(s.iloc[t]) else None
def rep(name,R,rule,start,ref=None,cost=J.COST):
    r,e=J.summary(R,"cash",rule,start,cost)
    print(f"{name:26s} Sh {r['sharpe']:.2f} MDD {r['max_dd']:.0%} rot {r['turnover']:.0%} cagr {r['cagr']:.2%} cto {r['cagr_cto']:.2%} pea {r['cagr_pea']:.2%}", "" if ref is None else gap(e,ref)); return e
print("== AL9 volatilité gérée")
ffd=french("ffd.zip","1926-07-01",True) if False else None
import zipfile
z=zipfile.ZipFile(D/"ffd.zip"); raw=z.read(z.namelist()[0]).decode("latin1").splitlines()
rows=[l.split(",") for l in raw if l[:8].strip().isdigit() and len(l[:8].strip())==8]
fd=pd.DataFrame([[float(x) for x in r[1:5]] for r in rows],index=pd.to_datetime([r[0].strip() for r in rows]),columns=["mkt","smb","hml","rf"])/100
mk=(fd.mkt+fd.rf); 
ff=french("F-F_Research_Data_Factors.zip","1926-07-01")
series={"marché US 1931-2026":(mk,pd.DataFrame({"m":ff["Mkt-RF"]+ff["RF"],"cash":ff["RF"]}).dropna())}
e=pd.read_csv(D/"etf_daily.csv",index_col=0,parse_dates=True); dr=e.pct_change(fill_method=None).dropna()
series["ETF 1/N 2011-2026"]=(dr.mean(axis=1),pd.DataFrame({"m":U["etf"].drop(columns="cash").mean(axis=1),"cash":U["etf"]["cash"]}))
for n,(d,R) in series.items():
    x=ex.managed_exposure(d,R.index); st=int(np.argmax(x.notna().to_numpy())); c=float(x.iloc[st:].mean())
    k=pd.Series(c,index=R.index); print(n,"expo moyenne",round(c,2))
    ref=rep(" part constante",R,mix(R,k),st); full=rep(" 100 % risqué",R,lambda t,h,st=st: pd.Series({"m":1.0}) if t==st else None,st)
    rep(" volatilité gérée",R,mix(R,x),st,ref); a=rep(" gérée sans frais",R,mix(R,x),st,ref,0.0)
    half=x.iloc[st:].index[len(x.iloc[st:])//2]
    M=J.simulate(R,mix(R,x),"cash",st).net-R.cash.iloc[st:]; C=J.simulate(R,mix(R,k),"cash",st).net-R.cash.iloc[st:]
    print("  moitiés:",gap(M[:half],C[:half]),"|",gap(M[half:],C[half:]))
print("== AL11 rééquilibrage")
for n,R,tg in (("actions US/obligations 60-40 ETF",U["etf"][["SPY","IEF","cash"]],{"SPY":.6,"IEF":.4}),("5 ETF 1/5",U["etf"][["SPY","EFA","EEM","GLD","TLT","cash"]],dict.fromkeys(["SPY","EFA","EEM","GLD","TLT"],.2)),("industries 1/N",U["industries"],dict.fromkeys(U["industries"].columns.drop("cash"),.1))):
    T=pd.Series(tg); print(n)
    rules={"annuel":rb.calendar_rule(T,12),"jamais":rb.calendar_rule(T,0),"mensuel":rb.calendar_rule(T,1),"trimestriel":rb.calendar_rule(T,3),"bande 5pt/25%":rb.band_rule(T),"bande contrôle trim.":rb.band_rule(T,check=3),"bande contrôle an.":rb.band_rule(T,check=12)}
    ref=None
    for k,r in rules.items():
        e_=rep(" "+k,R,r,0,ref); ref=e_ if ref is None else ref
        p=J.simulate(R,r,"cash"); print(f"     échanges/an {p.trades/len(R)*12:.1f} écart cible {rb.tracking_gap(R,r,T,'cash'):.1%} frais cumulés {p.costs:.2%}")
print("== AL12 versements seuls")
for n,R,tg in (("60-40 ETF",U["etf"][["SPY","IEF"]],{"SPY":.6,"IEF":.4}),("5 ETF",U["etf"][["SPY","EFA","EEM","GLD","TLT"]],dict.fromkeys(["SPY","EFA","EEM","GLD","TLT"],.2)),("industries",U["industries"].drop(columns="cash"),dict.fromkeys(U["industries"].columns.drop("cash"),.1))):
    T=pd.Series(tg)
    for yrs in (10,20):
        res={m:[] for m in ("contributions","pro_rata","yearly")}
        for s in range(0,len(R)-yrs*12+1,12):
            for m in res:
                w=R.iloc[s:s+yrs*12]; a=rb.save_monthly(w,T,100,mode=m); b=rb.save_monthly(w,T,100,mode=m,tax=0.,exit_tax=J.PEA_TAX); res[m].append((a.irr,b.irr,a.gap,a.costs/(1200*yrs),a.taxes/(1200*yrs),rb.save_monthly(w.iloc[-1:]*0,T,1,mode="pro_rata").gap if 0 else 0))
        print(n,yrs,"ans fenêtres",len(res["yearly"]))
        for m,v in res.items(): print("  ",m,"TRI CTO %.2f%% PEA %.2f%% écart %.1f%% frais %.2f%% impôts %.1f%%"%tuple(100*np.mean(v,axis=0)[:5]))
        d=np.array(res["contributions"])[:,:2]-np.array(res["yearly"])[:,:2]; print("   contributions - annuel (pts TRI) CTO moy %.3f min %.3f max %.3f part>0 %.0f%% | PEA %.3f"%(100*d[:,0].mean(),100*d[:,0].min(),100*d[:,0].max(),100*(d[:,0]>0).mean(),100*d[:,1].mean()))
        g=[rb.save_monthly(R.iloc[-120:],T,100,initial=i,mode="contributions").gap for i in (0,12000,60000)]; 
    print("   écart cible 10 dernières années selon capital de départ 0/10/50 ans de versements:",[f"{x:.1%}" for x in g])
print("== AL14 Kelly marché US, fenêtre 120 mois, révision annuelle")
R=series["marché US 1931-2026"][1]; exm=(R.m-R.cash).to_numpy(); ref=None
for nme,c in (("plein",.5),("prudent 75 %",.75),("prudent 90 %",.9),("demi",None),("60 % fixe",-1),("100 % fixe",-2)):
    f=np.full(len(R),np.nan)
    for t in range(120,len(R),12): f[t]=(.6 if c==-1 else 1. if c==-2 else ex.kelly_share(exm[t-120:t],.5,None)/2 if c is None else ex.kelly_share(exm[t-120:t],c,None)); f[t]=min(f[t],1)
    e_=rep(" "+nme,R,mix(R,pd.Series(f,index=R.index)),120,ref); ref=e_ if ref is None else ref; print("     part moyenne %.2f"%np.nanmean(f))
print("== AL15 universel et gradient")
for n in U:
    R=U[n]; X=R.drop(columns="cash"); T=pd.Series(1/X.shape[1],index=X.columns)
    W={"universel":ow.universal_weights(X),"gradient":ow.gradient_weights(X)}
    print(n); keep=rep(" conserver",R,rb.calendar_rule(T,0),0); eq=rep(" 1/N mensuel",R,rb.calendar_rule(T,1),0,keep)
    for k,w in W.items():
        rep(" "+k,R,lambda t,h,w=w:w.iloc[t],0,keep); rep(" "+k+" sans frais",R,lambda t,h,w=w:w.iloc[t],0,eq,0.0); print("     écart max à 1/N",round(float((w-1/X.shape[1]).abs().to_numpy().max()),3))
print("== AL16 coussin, marché US")
R=series["marché US 1931-2026"][1]
for yrs in (5,10):
    out={k:[] for k in("cppi","tipp","mix_cppi","mix_tipp","risqué")}; br={"cppi":0,"tipp":0}
    for s in range(0,len(R)-yrs*12+1,12):
        w=R.iloc[s:s+yrs*12]
        for k,rt in (("cppi",False),("tipp",True)):
            p=ex.cushion_path(w.m,w.cash,.8,4,rt,cost=J.COST); v=p.value; out[k].append((v.iloc[-1],(v/v.cummax()).min()-1)); br[k]+=int((v<p.floor-1e-9).any())
            m=float(p.share.mean()); r=m*w.m+(1-m)*w.cash; v=(1+r).cumprod(); out["mix_"+k].append((v.iloc[-1],(v/v.cummax()).min()-1))
        v=(1+w.m).cumprod(); out["risqué"].append((v.iloc[-1],(v/v.cummax()).min()-1))
    N=len(out["cppi"]); print(yrs,"ans, fenêtres",N,"franchissements",br)
    for k,v in out.items(): v=np.array(v); print(f"  {k:9s} TRI médian {np.median(v[:,0])**(1/yrs)-1:.2%} p5 final {np.percentile(v[:,0],5):.2f} pire {v[:,0].min():.2f} moy {v[:,0].mean():.2f} repli moyen {v[:,1].mean():.1%}")
