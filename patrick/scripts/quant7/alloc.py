import sys,time,pickle,json
from functools import partial
sys.path.insert(0,__file__.rsplit("\\",1)[0].rsplit("/",1)[0])
from data import universes
from patrick.placements import oos_judge as J, optimize as O, clustered_alloc as cl, factor_budget as fb, cvar_alloc as cv, three_fund as kz, turnover_penalty as tp
from patrick.placements.composition_bands import bagged, composition_bands
from patrick.placements.convex import min_variance, equal_risk
import pandas as pd, numpy as np
def mv(tr,c,h=None):
    r=tr.drop(columns=c); return pd.Series(min_variance(O.shrunk_cov(r)),index=r.columns)
def erc(tr,c,h=None):
    r=tr.drop(columns=c); return pd.Series(equal_risk(O.shrunk_cov(r)),index=r.columns)
def ms(tr,c,h=None):
    from patrick.placements.convex import tangent
    r=tr.drop(columns=c); return pd.Series(tangent(O.shrunk_cov(r),r.sub(tr[c],axis=0).mean().to_numpy()),index=r.columns)
M={"min_vol":mv,"max_sharpe":ms,"risk_parity":erc,"nco":cl.nco,"nco_sharpe":cl.nco_sharpe,"herc":cl.herc,"factor_budget":fb.factor_budget,"min_cvar":cv.min_cvar,"robust_cvar":cv.robust_cvar,"three_fund":kz.three_fund,"bagged_max_sharpe":bagged(ms,30)}
res={}
for n,R in universes().items():
    t=time.time(); w=60 if n=="etf" else 120
    pen,ch=tp.tuned(R,"cash",window=w)
    r=J.judge(R,"cash",M,window=w,extra={"penalised_min_vol":pen}); r["lambda"]=ch
    r["radius"]=[cv.choose_radius(R.drop(columns="cash").iloc[t0-w:t0].to_numpy()) for t0 in range(w,len(R),12)]
    r["bands"]={k:composition_bands(R.iloc[-w:],"cash",f,100) for k,f in {"min_vol":mv,"max_sharpe":ms,"risk_parity":erc,"hrp":J.hrp}.items()}
    res[n]=r; pickle.dump(res,open(sys.argv[1],"wb"))
    print("\n##",n,"mois jugés",len(r["excess"]),"durée",round(time.time()-t),"s"); print(J.table(r)); print("lambda",pd.Series(ch).value_counts().to_dict(),"radius",pd.Series(r["radius"]).value_counts().to_dict())
    print({k:(round(float(b["stable"].sum()),2)) for k,b in r["bands"].items()},flush=True)
