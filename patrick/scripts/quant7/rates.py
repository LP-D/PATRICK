import sys,time; sys.path.insert(0,__file__.replace("\\","/").rsplit("/",1)[0])
from data import *
from scipy.interpolate import CubicSpline
from patrick.wealth import rates_curve as rc, rates_forecast as rf, rates_premium as rp, rates_bond as rbd, bonds
from patrick.placements.oos_judge import paired_gap,block_draws
print("== AL20 maturité cachée, taux du Trésor US, un point par trimestre 2006-2026")
M={"DGS3MO":.25,"DGS6MO":.5,"DGS1":1,"DGS2":2,"DGS3":3,"DGS5":5,"DGS7":7,"DGS10":10,"DGS20":20,"DGS30":30}
Y=pd.concat([pd.read_csv(D/f"{k}.csv",index_col=0,parse_dates=True).iloc[:,0].rename(v) for k,v in M.items()],axis=1).apply(pd.to_numeric,errors="coerce").dropna()/100
Y=Y["2006-03":].resample("QE").last().dropna(); t=np.array(Y.columns,float); err={k:[] for k in("svensson","nelson-siegel","linéaire","spline")}; fit={"svensson":[],"nelson-siegel":[]}; T0=time.time()
for _,y in Y.iterrows():
    y=y.to_numpy()
    for k,s in(("svensson",True),("nelson-siegel",False)): fit[k].append(rc.fit_par(t,y,2,s,rounds=2).par(t,2)-y)
    row={k:[] for k in err}
    for j in range(1,len(t)-1):
        m=np.arange(len(t))!=j
        row["svensson"].append(rc.fit_par(t[m],y[m],2,True,rounds=2).par([t[j]],2)[0]-y[j]); row["nelson-siegel"].append(rc.fit_par(t[m],y[m],2,False,rounds=2).par([t[j]],2)[0]-y[j])
        row["linéaire"].append(np.interp(t[j],t[m],y[m])-y[j]); row["spline"].append(float(CubicSpline(t[m],y[m],bc_type="natural")(t[j]))-y[j])
    for k in err: err[k].append(row[k])
print(len(Y),"dates",round(time.time()-T0),"s")
for k,v in fit.items(): print("ajustement",k,"RMSE pb",round(1e4*float(np.sqrt(np.mean(np.square(v)))),1))
for k,v in err.items(): print(f"{k:14s} RMSE pb {1e4*np.sqrt(np.mean(np.square(v))):.1f} médiane |e| {1e4*np.median(np.abs(v)):.1f}  par maturité",dict(zip(t[1:-1].tolist(),(1e4*np.sqrt(np.mean(np.square(v),axis=0))).round(1).tolist())))
a,b=(np.mean(np.square(err[k]),axis=1)*1e8 for k in("svensson","spline")); print("svensson - spline (pb²)",paired_gap(a,b,lambda x:x.mean(-1),block=4))
G=pd.read_csv(D/"feds200628.csv",skiprows=9,index_col=0,parse_dates=True); Z=G[[f"SVENY{i:02d}" for i in range(1,11)]].apply(pd.to_numeric,errors="coerce").resample("ME").last(); Z.columns=range(1,11); Z=Z["1972":"2026-11"].dropna()/100
P=G[["BETA0","BETA1","BETA2","BETA3","TAU1","TAU2"]].apply(pd.to_numeric,errors="coerce").dropna()
s=P.iloc[-1]; print("Fed",P.index[-1].date(),"écart max pb à la courbe publiée",1e4*np.abs(rc.Curve(tuple(s.iloc[:4]/100),s.TAU1,s.TAU2).zero(np.arange(1,11))-G.loc[P.index[-1],[f"SVENY{i:02d}" for i in range(1,11)]].astype(float)/100).max())
print("== AL21 Diebold-Li contre courbe inchangée, RMSE en pb,",Z.index[0].date(),Z.index[-1].date())
Ym=Z.set_axis([12*i for i in range(1,11)],axis=1)
for h in (1,6,12):
    for nm,w in (("croissant",None),("glissant 120",120)):
        o,nv=rf.backtest(Ym,h,120,w); a,b=(o**2).mean(axis=1).to_numpy()*1e8,(nv**2).mean(axis=1).to_numpy()*1e8
        g=paired_gap(a,b,lambda x:np.sqrt(x.mean(-1)),block=24); half=len(a)//2
        sub=(o.index>="1994")&(o.index<="2000-12-31"); print(h,nm,f"DL {np.sqrt(a.mean()):.1f} RW {np.sqrt(b.mean()):.1f} écart {g['gap']:+.1f} [{g['low']:+.1f};{g['high']:+.1f}] p={g['p']:.2f} | 1994-2000 (article) {np.sqrt(a[sub].mean()):.1f}/{np.sqrt(b[sub].mean()):.1f} | 2e moitié {np.sqrt(a[half:].mean()):.1f}/{np.sqrt(b[half:].mean()):.1f}")
print("== AL22")
cp=rp.cp_forecast(Z,120); r2=rp.oos_r2(cp.actual,cp.cp,cp["mean"]); r0=rp.oos_r2(cp.actual,cp.cp,0*cp["mean"]); print("R² HE face à la moyenne",round(r2,3),"face à zéro",round(r0,3),"mois",len(cp),"R² moyenne vs zéro",round(rp.oos_r2(cp.actual,cp["mean"],0*cp["mean"]),3))
# monde nul : facteurs en marche aléatoire (variations tirées dans l'histoire), prime constante nulle
F=rf.factors(Ym).to_numpy(); dF=np.diff(F,axis=0); L=rf.loadings(np.array(Ym.columns,float)); res=(Ym.to_numpy()-F@L.T); rng=np.random.default_rng(0); null=[]
for i in range(200):
    ix=block_draws(len(dF),12,1,i)[0]; W=np.vstack([F[0],F[0]+np.cumsum(dF[ix]-dF.mean(0),axis=0)])@L.T+res[rng.integers(0,len(res),len(res))]
    c_=rp.cp_forecast(pd.DataFrame(W,index=Z.index,columns=Z.columns),120); null.append(rp.oos_r2(c_.actual,c_.cp,c_["mean"]))
null=np.array(null); print("monde sans prévisibilité : R² médian",round(float(np.median(null)),3),"p95",round(float(np.percentile(null,95)),3),"probabilité",round(float((null>=r2).mean()),3))
sig=np.sign(cp.cp); st=(cp.cp>0).astype(float)*cp.actual; print("détenir si prévision > 0 : moyenne %.2f%% contre toujours %.2f%%, part investie %.0f%%"%(100*st.mean(),100*cp.actual.mean(),100*(cp.cp>0).mean()))
tp=rp.term_premium(Z); kw=pd.read_csv(D/"acm.csv",index_col=0,parse_dates=True).iloc[:,0].pipe(pd.to_numeric,errors="coerce").resample("ME").last(); j=pd.concat([tp*100,kw,Z[10]*100],axis=1).dropna(); j.columns=["ours","kw","y10"]; print("prime : corr niveaux",round(j.ours.corr(j.kw),2),"variations 12 m",round(j.ours.diff(12).corr(j.kw.diff(12)),2),"écart moyen pt",round((j.ours-j.kw).mean(),2),"dernier",j.iloc[-1].round(2).to_dict(),"corr au taux",round(j.ours.corr(j.y10),2))
print("== AL23 roulement : rendement à courbe inchangée contre rendement réalisé à un an")
rx=rp.excess_returns(Z); f=rp.forwards(Z)
for m in (2,5,10):
    hat=(f[m]-Z[1]); d=pd.concat([hat,rx[m]],axis=1).dropna(); d.columns=["h","r"]; sl=np.polyfit(d.h,d.r,1); ix=block_draws(len(d),24,2000,1); A=d.to_numpy()[ix]; hh=A[:,:,0]-A[:,:,0].mean(1,keepdims=True); bs=(hh*A[:,:,1]).sum(1)/(hh**2).sum(1)
    hi=d[d.h>d.h.median()].r.mean(); lo=d[d.h<=d.h.median()].r.mean(); print(m,"ans : portage+roulement moyen %.2f%%, réalisé %.2f%%, écart-type réalisé %.1f%%, pente %.2f [%.2f;%.2f], corr %.2f, réalisé si fort/faible %.2f%%/%.2f%%, erreur abs moyenne %.1f pt"%(100*d.h.mean(),100*d.r.mean(),100*d.r.std(),sl[0],*np.percentile(bs,[2.5,97.5]),d.h.corr(d.r),100*hi,100*lo,100*(d.h-d.r).abs().mean()))
print("== AL24 KRD contre sensibilité unique, variations mensuelles 2003-2026, courbe Fed")
P=P.resample("ME").last()["2003":"2026-11"].dropna(); cs=[rc.Curve(tuple(float(x)/100 for x in r[:4]),float(r[4]),float(r[5])) for r in P.to_numpy()]
day="2026-01-25"; K=np.array(rbd.KEYS)
for nm,(cp_,mat) in {"2 % 5 ans":(.02,"2031-01-25"),"3 % 10 ans":(.03,"2036-01-25"),"3 % 30 ans":(.03,"2056-01-25"),"haltère 2+30":(None,None)}.items():
    e1,e2,pl=[],[],[]
    for a,b in zip(cs,cs[1:]):
        legs=[(.5,.03,"2028-01-25"),(.5,.03,"2056-01-25")] if cp_ is None else [(1.,cp_,mat)]
        real=k_=0; D1=0
        for w,c0,m0 in legs:
            tt,cf=rbd.cash_flows(c0,m0,day); v0=rbd.present_value(tt,cf,a); real+=w*(rbd.present_value(tt,cf,b)/v0-1)
            k=rbd.key_rate_durations(c0,m0,day,v0,a); dk=b.zero(K)-a.zero(K); k_+=w*-sum(k[x]*dk[i] for i,x in enumerate(K)); D1+=w*sum(k.values())
        one=-D1*float(b.zero(10.)-a.zero(10.)); e1.append(one-real); e2.append(k_-real); pl.append(real)
    s_=lambda x:1e4*np.std(x); print(f"{nm:14s} écart-type du mois {s_(pl):.0f} pb, erreur sensibilité unique (10 ans) {s_(e1):.0f}, par points de courbe {s_(e2):.0f}")
print("== AL25")
C=rc.Curve((np.log(1.03),0,0,0),1.)
for sp in (.005,.01,.03,.08):
    tt,cf=rbd.cash_flows(.04,"2031-12-25","2026-12-25"); px=rbd.present_value(tt,cf,C,sp); print("écart",sp,"prix",round(px,4)); print((100*rbd.default_table(.04,"2031-12-25","2026-12-25",px,C)).round(2).to_string())
