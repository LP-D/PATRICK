import sys,time,warnings,numpy as np
warnings.filterwarnings('ignore')
from patrick.validation.multiplicity import romano_wolf
from patrick.validation.fdr import benjamini_hochberg
from patrick.validation.small_sample import fixed_b_dm
from patrick.strategylab.robustness import stationary_bootstrap
from arch.bootstrap import SPA
w=sys.argv[1];R=int(sys.argv[2]);t0=time.time();rng=np.random.default_rng(6)
def gains(h,N,n=260,rho=.5):
    e=rng.normal(size=(n+h,N))*(1-rho)**.5+rng.normal(size=(n+h,1))*rho**.5
    C=np.vstack([np.zeros(N),np.cumsum(e,0)]); return (C[h:h+n]-C[:n])/h**.5
if w=='rw':
    for h in (1,5,10,20):
        for good in (0,3):
            o=[]
            for r in range(R):
                N=20;g=gains(h,N);g[:,:good]+=.25*h**.5
                a=romano_wolf(g,h,n_draws=999,seed=r)['rejected']
                b=benjamini_hochberg({i:fixed_b_dm(-g[:,i],np.zeros(260),h)['p_better'] for i in range(N)},.05)['results']; b=np.array([b[i]['significant'] for i in range(N)])
                o.append([a[good:].any(),b[good:].any(),b[good:].sum()/max(b.sum(),1),a[:good].mean() if good else 0,b[:good].mean() if good else 0])
            print('h',h,'bons',good,'P(faux) RW rotation %.3f BH %.3f FDP BH %.3f puissance RW %.3f BH %.3f'%tuple(np.mean(o,0)),f'{time.time()-t0:.0f}s',flush=True)
if w=='spa':
    for h in (1,5,10,20):
        for k in (1,2,4):
            c=0
            for r in range(R):
                g=gains(h,20); s=SPA(np.zeros(260),-g,reps=299,block_size=k*max(h,5),bootstrap='stationary',seed=r); s.compute(); c+=s.pvalues['consistent']<.05
            print('SPA h',h,'bloc',k*max(h,5),'taille à 5%% : %.3f'%(c/R),f'{time.time()-t0:.0f}s',flush=True)
if w=='cov':
    for h in (1,5,10,20):
        for k in (1,2,3,4):
            c=0
            for r in range(R):
                d=gains(h,1)[:,0]; m=d[stationary_bootstrap(d,299,k*max(h,5),r)].mean(1)-d.mean(); lo,hi=np.quantile(m,[.05,.95]); c+=d.mean()-hi<=0<=d.mean()-lo
            f=np.mean([fixed_b_dm(gains(h,1)[:,0],np.zeros(260),h)['p_value']>.1 for _ in range(R)])
            print('couverture 90% h',h,'bloc',k*max(h,5),round(c/R,3),'fixed-b',round(f,3),f'{time.time()-t0:.0f}s',flush=True)
