import sys,time,numpy as np
from judge_support import ar1,world
from patrick.validation.small_sample import *
from patrick.strategylab.robustness import stationary_bootstrap
R=int(sys.argv[1]); t0=time.time(); rng=np.random.default_rng(2)
print('VS22/23 : pertes (écart de Brier). vraie variance de la moyenne par simulation')
for h in (1,5,10,20):
    D=[]
    for r in range(R):
        s=.15*ar1(rng,260); y=world(rng,n=260,h=h,b1=0,mu=0)['y']; D.append((np.clip(.5+s,.02,.98)-y)**2-(np.clip(.5-s,.02,.98)-y)**2)
    D=np.array(D); true=D.mean(1).var(); neff=D.var()/true
    cov={'max(h,5)':[], 'auto':[]}; L=[];E=[]
    for r,d in enumerate(D[:500]):
        a=automatic_block_length(d); L.append(a); E.append(effective_sample_size(d,h)['n_eff'])
        for k,b in (('max(h,5)',max(h,5)),('auto',a)):
            m=d[stationary_bootstrap(d,299,max(1,round(b)),r)].mean(1)-d.mean(); lo,hi=np.quantile(m,[.05,.95]); cov[k].append(d.mean()-hi<=0<=d.mean()-lo)
    print('h',h,'n_eff vrai %.0f, n/h %.0f, n_eff estimé médian %.0f [%.0f;%.0f]'%(neff,260/h,np.nanmedian(E),*np.nanquantile(E,[.1,.9])),'bloc auto médian %.1f'%np.median(L),'couverture 90%%: %s'%{k:round(np.mean(v),3) for k,v in cov.items()},f'{time.time()-t0:.0f}s',flush=True)
print('VS16 : écart d AUC à talent égal (vrai écart 0) puis vrai écart = marge ; part de verdicts')
from collections import Counter
for h in (1,5,17):
    for n in (260,520):
        if n/h<15: continue
        c={m:Counter() for m in (.02,.03,.05,.08)}; ses=[]; T=[]
        for r in range(min(R,1500)):
            z=ar1(rng,n); e=rng.normal(size=n+h); C=np.r_[0,np.cumsum(e)]; y=(.3*z+(C[h:h+n]-C[:n])/h**.5>0).astype(float)
            a=z+.4*ar1(rng,n); b=z+.4*ar1(rng,n)
            g=auc_gap(y,a,b,h); ses.append(g['se']); T.append(g['diff'])
            for m in c: c[m][equivalence_test(g['diff'],g['se'],m)['verdict']]+=1
        print('h',h,'n',n,'se médiane %.3f, vraie dispersion %.3f'%(np.nanmedian(ses),np.nanstd(T)),{m:{k:round(v/len(ses),3) for k,v in q.items()} for m,q in c.items()},f'{time.time()-t0:.0f}s',flush=True)
