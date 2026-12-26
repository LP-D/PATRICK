import sys; sys.path.insert(0,__file__.replace("\\","/").rsplit("/",1)[0])
from data import *
from patrick.placements import asset_location as loc, horizon_rules as hz
from patrick.placements.oos_judge import block_draws
print("== AL13 (hypothèses : montants fictifs)")
A={"actions Europe":loc.Asset(.04,.03,pea=True),"actions Monde hors PEA":loc.Asset(.05,.015),"obligations":loc.Asset(0,.032),"fonds euros":loc.Asset(0,.025,euro=True)}
for tot in (50e3,300e3,600e3):
    for y in (10,20):
        sh={"actions Europe":.35,"actions Monde hors PEA":.25,"obligations":.2,"fonds euros":.2}
        g=loc.locate(A,{k:v*tot for k,v in sh.items()},y,{"pea":150e3,"cto":1e9,"av":1e9})
        # naïf : tout ce qui est admissible au prorata
        F=g["factors"]; naive=sum(sh[a]*tot*np.mean([F.loc[a,k] for k in F.columns if F.loc[a,k]>0]) for a in A)
        print(int(tot),y,"ans: meilleur vs parts égales %.2f pt/an, vs pire %.2f pt/an"%(100*loc.annual_gain(g["net"],naive,y),100*loc.annual_gain(g["net"],g["net_worst"],y)))
        if tot==300e3: print(g["placement"].round(0).to_string()); print(F.round(3).to_string())
B={**A,"obligations":loc.Asset(0,.032),"actions Monde hors PEA":loc.Asset(.05,.015,pea=True)}
g=loc.locate(B,{"actions Europe":105e3,"actions Monde hors PEA":75e3,"obligations":60e3,"fonds euros":60e3},20,{"pea":150e3,"cto":1e9,"av":1e9}); print("Monde éligible (ETF synthétique)",g["placement"].round(0).to_string())
ff=french("F-F_Research_Data_Factors.zip","1926-07-01"); fm=pd.read_csv(D/"fred_m.csv",index_col=0,parse_dates=True); fm.index=fm.index+pd.offsets.MonthEnd(0)
yr=lambda s:(1+s).groupby(s.index.year).prod()-1
mk=yr((ff["Mkt-RF"]+ff["RF"])["1954":"2025"]); y=fm.GS10.dropna()/100; ye=y[y.index.month==12]; ye.index=ye.index.year
bd=pd.Series(hz.bond_returns(ye.to_numpy()),index=ye.index[1:]); cpi=fm.CPIAUCSL.dropna(); c=cpi[cpi.index.month==12]; c.index=c.index.year; pi=c.pct_change().dropna()
E=pd.DataFrame({"s":mk,"b":bd,"pi":pi}).dropna(); print("\nannées",E.index[0],E.index[-1],E.mean().round(4).to_dict())
rs=((1+E.s)/(1+E.pi)-1).to_numpy(); rb_=((1+E.b)/(1+E.pi)-1).to_numpy(); p=E.pi.to_numpy(); n=len(E)
def hist(Y): i=np.arange(n-Y+1)[:,None]+np.arange(Y); return i
def q(x): return " ".join(f"{v:.2f}" for v in np.percentile(x,[5,25,50]))
print("== AL17 accumulation 40 ans, 1 réel par an ; p5 p25 p50 de la richesse réelle")
for nm,ix in (("blocs 5 ans",np.concatenate([np.random.default_rng(1).integers(0,n,(20000,8,1))+np.arange(5)],2).reshape(20000,-1)%n),("histoire",hist(40))):
    S_,B_=rs[ix],rb_[ix]; res={}
    for k,g in (("âge 75→35",hz.age_glide(.75,.35)),("fixe 55 %",hz.fixed_glide(.55)),("garde-fous",hz.guarded_glide(.75,.35)),("inverse 35→75",hz.age_glide(.35,.75)),("fixe 100 %",hz.fixed_glide(1.))):
        w,sh=hz.accumulate(S_,B_,g,cost=.002); res[k]=w; print(nm,f"{k:14s} part moy {sh.mean():.2f}",q(w),f"moy {w.mean():.0f} bas 10% {np.sort(w)[:max(1,len(w)//10)].mean():.1f}")
    w,sh=hz.accumulate(S_,B_,hz.guarded_glide(.75,.35)); c_=float(sh.mean()); w2,_=hz.accumulate(S_,B_,hz.fixed_glide(c_),cost=.002); print(nm,f"fixe {c_:.2f} (même part que garde-fous)",q(w2))
    print("  âge < fixe dans",round(float((res["âge 75→35"]<res["fixe 55 %"]).mean()),2))
print("== AL18 retraits 30 ans, 60/40")
for nm,ix in (("blocs 5 ans",(np.random.default_rng(2).integers(0,n,(20000,6,1))+np.arange(5)).reshape(20000,-1)%n),("histoire",hist(30))):
    for r in (.04,.05,.055):
        for g in (False,True):
            o=hz.withdraw(rs[ix],rb_[ix],r,.6,g,p[ix]); sp=o["spending"]; low=sp.min(1)/r
            print(nm,r,"garde-fous" if g else "fixe      ",f"ruine {o['ruined'].mean():.1%} total réel médian {np.median(sp.sum(1)):.2f} p5 {np.percentile(sp.sum(1),5):.2f} retrait min médian {np.median(low):.0%} p5 {np.percentile(low,5):.0%} part <70% du départ {np.mean((sp/r<.7).any(1)):.0%} reste médian {np.median(o['final']):.2f}")
# taux fixe qui a la même ruine que garde-fous à 5 %
ix=(np.random.default_rng(2).integers(0,n,(20000,6,1))+np.arange(5)).reshape(20000,-1)%n
for r in (.05,):
    goal=hz.withdraw(rs[ix],rb_[ix],r,.6,True,p[ix]); rr=goal["ruined"].mean(); f=[(x,hz.withdraw(rs[ix],rb_[ix],x)["ruined"].mean()) for x in np.arange(.02,.06,.0025)]
    x=min(f,key=lambda v:abs(v[1]-rr)); o=hz.withdraw(rs[ix],rb_[ix],x[0]); print("fixe à même ruine",x,"total médian",round(float(np.median(o["spending"].sum(1))),2),"p5",round(float(np.percentile(o["spending"].sum(1),5)),2))
