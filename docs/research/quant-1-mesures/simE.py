import sys,time,warnings,numpy as np
warnings.filterwarnings('ignore')
from judge_support import ar1,world
from scipy.stats import norm
from patrick.validation.small_sample import *
from patrick.validation.forecast_tests import delong_test
from patrick.validation.stability import *
from patrick.validation import discrimination as di
w=sys.argv[1];R=int(sys.argv[2]);t0=time.time();rng=np.random.default_rng(8)
def yy(z,h,n): C=np.r_[0,np.cumsum(rng.normal(size=n+h))]; return (.3*z+(C[h:h+n]-C[:n])/h**.5>0).astype(float)
if w=='auc':
  print('h | taille uni 5% DeLong, fixed-b (phi .95) | (phi .5) | puissance | TOST marge .05 : équiv à écart nul ; faux équiv à écart=marge')
  for h in (1,5,10,17,20,30):
    o=[];q=[]
    for r in range(R):
        row=[]
        for phi in (.95,.5):
            z=ar1(rng,260,phi); y=yy(z,h,260); a=z+.7*ar1(rng,260,phi); b=z+.7*ar1(rng,260,phi)
            d=delong_test(y,a,b,h); f=fixed_b_auc_gap(y,a,b,h); row+=[d['p_value']/2<.05 and d['z']>0,f['p_better']<.05]
            if phi==.95: eq=equivalence_test(f['diff'],f['se'],.05,f['df']); row0=[eq['p_equivalence']<.05]
        z=ar1(rng,260); y=yy(z,h,260); a=z+.3*ar1(rng,260); b=z+2.*ar1(rng,260)
        d=delong_test(y,a,b,h); f=fixed_b_auc_gap(y,a,b,h); row+=[d['p_value']/2<.05 and d['z']>0,f['p_better']<.05]; q.append(f['diff'])
        o.append(row+row0+[f['p_better']<.001,d['p_value']/2<.001 and d['z']>0])
    # TOST à la marge : marge = écart vrai moyen du monde de puissance
    m=np.mean(q); c=0;c2=0
    for r in range(R):
        z=ar1(rng,260); y=yy(z,h,260); a=z+.3*ar1(rng,260); b=z+2.*ar1(rng,260); f=fixed_b_auc_gap(y,a,b,h); c+=equivalence_test(f['diff'],f['se'],m,f['df'])['p_equivalence']<.05
    print(h,*np.round(np.mean(o,0),3),'écart vrai %.3f faux équivalents %.3f'%(m,c/R),f'{time.time()-t0:.0f}s',flush=True)
if w=='stab':
  print('fluctuation : H0, avantage permanent, avantage sur 30% seulement (contre fixed-b global)')
  for h in (1,5,10,20):
    o=[]
    for r in range(R):
        s=.15*ar1(rng,260); y=world(rng,n=260,h=h,b1=0,mu=0)['y']; la=(.5+s-y)**2; lb=(.5-s-y)**2
        row=[fluctuation_test(la,lb,h)['p_value']<.05]
        for b1 in ('perm','temp'):
            z=ar1(rng,260); sig=np.where((np.arange(260)<90)|(b1=='perm'),1.,-.45); b=.4 if b1=='perm' else .7
            C=np.r_[0,np.cumsum(rng.normal(size=260+h))]; y=(b*sig*z+(C[h:h+260]-C[:260])/h**.5>0).astype(float); p=norm.cdf(.4*z); l=(p-y)**2; g=(.5-y)**2+0*y
            row+=[fluctuation_test(l,g,h)['p_value']<.05,fixed_b_dm(l,g,h)['p_better']<.05]
        o.append(row)
    print('fluct h',h,*np.round(np.mean(o,0),3),f'{time.time()-t0:.0f}s',flush=True)
  for h in (1,5,10,20):
    o=[]
    for r in range(R):
        wd=world(rng,n=1560,h=h,b1=.4); l=(wd['p1']-wd['y'])**2-(norm.cdf(.1/1.16**.5)-wd['y'])**2
        w0=world(rng,n=1560,h=h,b1=0.); bad=(wd['p1'][-260:]-w0['y'][-260:])**2-(norm.cdf(.1/1.16**.5)-w0['y'][-260:])**2
        ref=(wd['p1']-wd['y'])**2
        # martingale sur P(hausse) et sur la perte ; dérive : saut de 1 écart-type
        o.append([forecast_breakdown(l[:1300],l[1300:],h)['p_value']<.05,forecast_breakdown(l[:1300],bad,h)['p_value']<.05]+([conformal_martingale(ref[:1300],ref[1300:],h,seed=r)['alarm_at'] is not None,conformal_martingale(wd['s1'][:1300],wd['s1'][1300:],h,seed=r)['alarm_at'] is not None,conformal_martingale(ref[:1300],(wd['p1'][-260:]-w0['y'][-260:])**2,h,seed=r)['alarm_at'] is not None,conformal_martingale(rng.normal(size=1300),rng.normal(size=260),h,seed=r)['alarm_at'] is not None,conformal_martingale(rng.normal(size=1300),rng.normal(size=260)+1,h,seed=r)['alarm_at'] is not None] if r<250 else [np.nan]*5))
    print('h',h,'rupture H0 %.3f, avantage perdu %.3f | martingale : perte sans rupture %.3f, variable persistante sans rupture %.3f, avantage perdu %.3f, iid %.3f, iid+1σ %.3f'%tuple(np.nanmean(o,0)),f'{time.time()-t0:.0f}s',flush=True)
if w=='disc':
  big=world(rng,n=400000,h=1,b1=.3); tru={k:f(big['y'],big['p1']) for k,f in (('auc',di._auc),('fort',di.strong_signal_auc),('H',di.h_measure))}; print('vrai',tru)
  for h in (1,5,10):
    o=[]
    for r in range(R):
        wd=world(rng,h=h,b1=.3); w2=world(rng,h=h,b1=.3); 
        A=[f(wd['y'],wd['p1']) for f in (di._auc,di.strong_signal_auc,di.h_measure)]; Z=[f(wd['y'],w2['p1']) for f in (di._auc,di.strong_signal_auc,di.h_measure)]
        row=A+Z
        if r<100:
            i=di.block_interval(di.strong_signal_auc,(wd['y'],wd['p1']),h,n_boot=200,seed=r); j=di.block_interval(di.h_measure,(wd['y'],wd['p1']),h,n_boot=100,seed=r)
            c=lambda p:np.digitize(p,[.35,.5,.65]); yc=np.clip(np.digitize(wd['noise']+.3*wd['s1']+.1,[-.67,0,.67]),0,3); k=di.block_interval(di.ordinal_kappa,(yc,rng.permutation(c(wd['p1']))),h,n_boot=100,seed=r)
            row+=[i['low']<=tru['fort']<=i['high'],j['low']<=tru['H']<=j['high'],k['low']<=0<=k['high']]
        else: row+=[np.nan]*3
        o.append(row)
    o=np.array(o,float); q=np.nanquantile(o[:,3:6],.95,axis=0)
    print('h',h,'sd auc/fort %.3f %.3f'%tuple(o[:,:2].std(0)),'H moyen signal/nul %.4f %.4f'%(o[:,2].mean(),o[:,5].mean()),'puissance à taille 5% exacte auc/fort/H',np.round((o[:,:3]>q).mean(0),3),'couverture 90% fort/H/kappa nul',np.round(np.nanmean(o[:,6:],0),2),f'{time.time()-t0:.0f}s',flush=True)
