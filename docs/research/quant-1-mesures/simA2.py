import sys,time,numpy as np
from judge_support import ar1,world
from scipy.stats import norm
from patrick.validation.diebold_mariano import diebold_mariano,one_sided_better_p
from patrick.validation.small_sample import *
from patrick.validation import small_sample as ss
R=int(sys.argv[1]); t0=time.time()
def kv(d,h):   # Bartlett fixed-b, seuil bilatéral 5 % de Kiefer-Vogelsang
    n=len(d); M=max(int(1.3*n**.5),2*h); b=M/n; e=d-d.mean()
    v=e@e/n+2*sum((1-k/M)*(e[k:]@e[:-k])/n for k in range(1,M))
    cv=1.96+2.9694*b+.4160*b*b-.5324*b**3
    return abs(d.mean()/np.sqrt(v/n))>cv
rng=np.random.default_rng(int(sys.argv[2]))
print('h blocs | H0 rejet bilatéral 5%: DM fixedb wild KV | unilatéral : DM fb wild | 1e-3 uni DM fb | puissance uni 5% b=.3: DM fb wild | CW taille? | non testable DM')
for h in (1,5,10,17,20,30):
    o=[];pw=[];small=[]
    for r in range(R):
        s=.15*ar1(rng,260); y=world(rng,n=260,h=h,b1=0,mu=0)['y']; la=(np.clip(.5+s,.02,.98)-y)**2; lb=(np.clip(.5-s,.02,.98)-y)**2
        dm=diebold_mariano(la,lb,h); f=fixed_b_dm(la,lb,h); w=wild_block_dm(la,lb,h,n_boot=299,seed=r)
        p1=one_sided_better_p(dm['p_value'],dm['dm_stat']); p1=9 if p1 is None else p1
        o.append([dm['p_value']<.05,f['p_value']<.05,w['p_value']<.05,kv(la-lb,h),p1<.05,f['p_better']<.05,w['p_better']<.05,p1<=.001,f['p_better']<=.001])
        wd=world(rng,h=h,b1=.4,mu=.1); la=(wd['p1']-wd['y'])**2; lb=(norm.cdf(.1/np.sqrt(1.16))-wd['y'])**2
        dm=diebold_mariano(la,lb,h); f=fixed_b_dm(la,lb,h); w=wild_block_dm(la,lb,h,n_boot=299,seed=r)
        p1=one_sided_better_p(dm['p_value'],dm['dm_stat']); p1=9 if p1 is None else p1
        pw.append([p1<.05,f['p_better']<.05,w['p_better']<.05,p1<.001,f['p_better']<.001])
    o=np.mean(o,0);pw=np.mean(pw,0)
    print(h,round(260/h,1),'|',*np.round(o[:4],3),'|',*np.round(o[4:7],3),'|',*np.round(o[7:],4),'|',*np.round(pw,3),f'{time.time()-t0:.0f}s',flush=True)
