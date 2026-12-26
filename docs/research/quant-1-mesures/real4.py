import pickle,time,collections,warnings,numpy as np
warnings.filterwarnings('ignore')
from patrick.validation.small_sample import *
from patrick.validation.multiplicity import *
from patrick.validation.fdr import benjamini_hochberg
from patrick.validation.pbo import compute_pbo
from scipy.stats import spearmanr,t as T
t0=time.time(); say=lambda *a:print(*a,f'[{time.time()-t0:.0f}s]',flush=True)
F=pickle.load(open('folds.pkl','rb')); o=[]
for run,tg,h,M,ho in F:
    M=M[:,-10:]
    d=cscv_degradation(M); p=compute_pbo(M)
    if d and np.isfinite(ho) and h<=30: 
        X=M[:,np.isfinite(M).all(0)]; o.append((p['pbo'],d['prob_loss'],d['slope'],d['shrinkage'],ho,h,X.shape[1]>1 and rademacher_bound(X.T,n_draws=200)['lower'].max()>.5))
o=np.array(o,float); m=(o[:,0]>=.5)&(o[:,1]<=.1)
say('VS21 n',len(o),'rho avec AUC holdout : PBO %.3f, P(perte) %.3f, pente %.3f, recul %.3f'%tuple(spearmanr(o[:,j],o[:,4],nan_policy='omit')[0] for j in range(4)),'PBO>=.5 et P(perte)<=.1 :',int(m.sum()),'AUC holdout %.3f ; PBO<.5 %.3f ; P(perte)>=.5 %.3f'%(o[m,4].mean(),o[o[:,0]<.5,4].mean(),o[o[:,1]>=.5,4].mean()),'Rademacher>0,5 :',int(o[:,6].sum()),'pente médiane %.2f'%np.nanmedian(o[:,2]))
H=[x for x in pickle.load(open('holdouts.pkl','rb')) if '__val' not in x['target'] and x['h']<=30]; n=collections.Counter((x['target'],x['h']) for x in H)
C=pickle.load(open('champ.pkl','rb'))
for lab,S in (('un seul run',[c for c in C if n[(c['t'],c['h'])]==1]),('plusieurs runs',[c for c in C if n[(c['t'],c['h'])]>1])):
    q=[];a=[];b=[]
    for c in S:
        y=c['y'];p=c['p'];h=c['h']; q.append(fixed_b_dm(-(y-c['r'])*(p-c['r']),0*y,h)['p_better']); b.append(fixed_b_dm((p-y)**2,(c['r']-y)**2,h)['p_better']); A,psi=auc_influence(y,p); k=cosine_count(len(y),h); a.append(T.sf((A[0]-.5)/(cosine_long_run_variance(psi[0],k)/len(y))**.5,k) if k>=4 else np.nan)
    f=lambda p:('<5%% %.3f'%np.nanmean(np.array(p)<.05),'BH',sum(v['significant'] for v in benjamini_hochberg(dict(enumerate(p)),.1)['results'].values()))
    say(lab,len(S),'CW',f(q),'Brier',f(b),'AUC>0,5',f(a))
