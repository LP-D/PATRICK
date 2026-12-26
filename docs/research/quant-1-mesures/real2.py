import pickle,time,collections,warnings,numpy as np
warnings.filterwarnings('ignore')
from patrick.validation.small_sample import *
from patrick.validation.multiplicity import *
from patrick.validation.forecast_tests import delong_test
from patrick.validation.pbo import compute_pbo
from arch.bootstrap import SPA
t0=time.time(); say=lambda *a:print(*a,f'[{time.time()-t0:.0f}s]',flush=True)
H=[x for x in pickle.load(open('holdouts.pkl','rb')) if '__val' not in x['target'] and x['h']<=30]; U=pickle.load(open('uprate.pkl','rb'))
G=collections.defaultdict(list)
for x in H: G[(x['target'],x['h'])].append(x)
G={k:sorted(v,key=lambda x:x['started']) for k,v in G.items() if len(v)>1}; say('paires à >=2 runs',len(G))
def common(xs):
    D=[{t:(r[0]>=2,r[2]) for t,r in zip(x['ts'],x['a']) if np.isfinite(r[2])} for x in xs]; K=sorted(set.intersection(*[set(d) for d in D])); 
    return np.array([D[0][t][0] for t in K],float),np.array([[d[t][1] for t in K] for d in D],float)
cnt=collections.Counter(); tost=collections.defaultdict(collections.Counter); byh=collections.defaultdict(collections.Counter); ses=collections.defaultdict(list); fam=[]
for (t,h),xs in G.items():
    y,P=common(xs)
    if len(y)<100 or min(y.sum(),len(y)-y.sum())<5: cnt['trop court']+=1; continue
    # duel : dernier run (challenger) contre le précédent
    a,b=P[-1],P[-2]
    if np.allclose(a,b): cnt['identiques']+=1; continue
    d=delong_test(y,a,b,h); f=fixed_b_auc_gap(y,a,b,h); z=d['z']; cur='non testable' if not np.isfinite(z) else 'gagne' if z>0 and d['p_value']/2<.05 else 'garde'
    new='non testable' if not np.isfinite(f['p_better']) else 'gagne' if f['p_better']<.05 else 'garde'; byh[h][(cur,new)]+=1; ses[h].append(f['se'])
    for m in (.02,.03,.05): tost[(h,m)][equivalence_test(f['diff'],f['se'],m,f['df'])['verdict']]+=1
    bg=(( a-y)**2-(b-y)**2); fb=fixed_b_dm((a-y)**2,(b-y)**2,h); tost[(h,'Brier .005')][equivalence_test(fb['mean'],fb['se'],.005,fb['df'])['verdict']]+=1
    ch=[x for x in xs if x['run'] in U and U[x['run']][0][0] is not None]
    if ch: fam.append((t,h,y,P,U[ch[0]['run']][0][0]))
say(dict(cnt),'duels',sum(sum(v.values()) for v in byh.values()))
for h in sorted(byh): print('duel h',h,dict(byh[h]),'se médiane %.3f'%np.nanmedian(ses[h]))
for m in (.02,.03,.05,'Brier .005'):
    for grp in ((1,2,3),(5,7,10),(15,20,30)):
        q=collections.Counter(); [q.update(tost[(h,m)]) for h in grp]; print('TOST marge',m,'h',grp,dict(q))
r=collections.Counter()
for i,(t,h,y,P,b) in enumerate(fam):
    g=(b-y)[:,None]**2-(P.T-y[:,None])**2; keep=np.ptp(g,0)>0; g=g[:,keep]
    if g.shape[1]<2: continue
    w=romano_wolf(g,h,n_draws=999); mc=(P.T-y[:,None])**2
    try:
        s=SPA(np.full(len(y),.25),mc,reps=299,block_size=max(h,5),bootstrap='stationary',seed=0); s.compute(); s2=SPA((b-y)**2,mc,reps=299,block_size=max(h,5),bootstrap='stationary',seed=0); s2.compute(); a,b2=s.pvalues['consistent']<.05,s2.pvalues['consistent']<.05
    except Exception: continue
    r['n']+=1; r['SPA vs 0,5']+=a; r['SPA vs taux de hausse']+=b2; r['RW >=1']+=w['rejected'].any(); r['RW et SPA']+=bool(w['rejected'].any() and b2); r['RW testable']+=np.isfinite(w['p_adjusted']).all(); r['0,5 seulement']+=bool(a and not b2)
    if time.time()-t0>85: break
say('familles',dict(r))
# VS20/21
F=pickle.load(open('folds.pkl','rb')); o=[]; 
for run,tg,h,M,ho in F:
    d=cscv_degradation(M); p=compute_pbo(M)
    if d and np.isfinite(ho) and h<=30: o.append((p['pbo'],d['prob_loss'],d['slope'],d['shrinkage'],ho,h,rademacher_bound(M[:,np.isfinite(M).all(0)].T,n_draws=200)['lower'].max()>.5))
o=np.array(o,float); from scipy.stats import spearmanr
say('VS21 n',len(o),'rho avec AUC holdout : PBO %.3f, P(perte) %.3f, pente %.3f, recul %.3f'%tuple(spearmanr(o[:,j],o[:,4],nan_policy='omit')[0] for j in range(4)),'PBO>=.5 mais P(perte)<=.1 :',int(((o[:,0]>=.5)&(o[:,1]<=.1)).sum()),'leur AUC holdout %.3f ; PBO<.5 %.3f ; P(perte)>=.5 %.3f'%(o[(o[:,0]>=.5)&(o[:,1]<=.1),4].mean(),o[o[:,0]<.5,4].mean(),o[o[:,1]>=.5,4].mean()),'Rademacher>0,5 :',int(o[:,6].sum()),'pente médiane %.2f'%np.nanmedian(o[:,2]))
