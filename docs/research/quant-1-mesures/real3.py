import pickle,time,collections,warnings,numpy as np,sys
warnings.filterwarnings('ignore')
from patrick.validation.small_sample import *
from patrick.validation.multiplicity import *
from patrick.validation.stability import *
from patrick.validation import discrimination as di
from patrick.validation.fdr import benjamini_hochberg
from sklearn.metrics import matthews_corrcoef
from scipy.stats import spearmanr
t0=time.time(); say=lambda *a:print(*a,f'[{time.time()-t0:.0f}s]',flush=True)
C=pickle.load(open('champ.pkl','rb')); w=sys.argv[1]
if w=='cw':
    def ps(Y): return np.array([[fixed_b_dm(-(y-c['r'])*(c['p']-c['r']),0*y,c['h'])['p_better'],fixed_b_dm(-(y-y.mean())*(c['p']-c['p'].mean()),0*y,c['h'])['p_better']] for y,c in zip(Y,C)])
    f=lambda p:[round(float((p[:,j]<.05).mean()),3) for j in (0,1)]+[sum(v['significant'] for v in benjamini_hochberg(dict(enumerate(p[:,j])),.1)['results'].values()) for j in (0,1)]
    say('CW réel : part<5% (contre taux train ; centré), BH',f(ps([c['y'] for c in C])))
    rng=np.random.default_rng(3); say('CW témoins décalés',[f(ps([np.roll(c['y'],int(s*len(c['y']))) for c in C])) for s in rng.uniform(.2,.8,8)])
    say('CW marches',[f(ps([control_labels(rng,len(c['y']),c['h'],c['r']) for c in C])) for _ in range(4)])
    # AUC fixed-b contre 0,5
    a=[]
    for c in C:
        A,psi=auc_influence(c['y'],c['p']); k=cosine_count(len(c['y']),c['h']); 
        from scipy.stats import t as T
        a.append(T.sf((A[0]-.5)/(cosine_long_run_variance(psi[0],k)/len(c['y']))**.5,k) if k>=4 else np.nan)
    a=np.array(a); say('AUC>0,5 fixed-b : <5%%',np.nanmean(a<.05),'BH',sum(v['significant'] for v in benjamini_hochberg(dict(enumerate(a)),.1)['results'].values()))
if w=='meta':
    g=collections.defaultdict(list)
    for c in C: g[(c['cls'],c['h'])].append(c)
    n=collections.Counter()
    for (cl,h),v in sorted(g.items()):
        if len(v)<10 or h>30: continue
        se=[];e=[]
        for c in v:
            A,psi=auc_influence(c['y'],c['p']); k=max(cosine_count(len(c['y']),h),4); se.append((cosine_long_run_variance(psi[0],k)/len(c['y']))**.5); e.append(A[0]-.5)
        m=random_effects(e,se); q=panel_auc([dict(dates=c['ts'],y=c['y'],p=c['p']) for c in v],h); n['groupes']+=1; n['DL signif']+=m['p_value']<.05; n['panel signif']+=q['p_value']<.05; n['les deux']+=m['p_value']<.05 and q['p_value']<.05
        if h in (1,5,20): print(cl,h,'k',len(v),'méta %+.3f [%+.3f;%+.3f] tau %.3f I2 %.2f | panel %+.3f [%+.3f;%+.3f] p %.3f design %.1f'%(m['mean'],*m['ci'],m['tau'],m['i2'],q['mean']-.5,q['ci'][0]-.5,q['ci'][1]-.5,q['p_value'],q['design']))
    say(dict(n))
if w=='disc':
    A=[];ka=[]
    for c in C[::3]:
        p=c['p']; A.append((di._auc(c['y'],p),di.strong_signal_auc(c['y'],p),di.h_measure(c['y'],p),di.strong_signal_auc(c['y'],p)-di._auc(c['y'],p),c['h'],c['cv'] or np.nan))
    A=np.array(A,float); say('n',len(A),'AUC %.3f forte %.3f'%tuple(np.nanmean(A[:,:2],0)),'rho AUC/forte %.2f AUC/H %.2f'%(spearmanr(A[:,0],A[:,1],nan_policy='omit')[0],spearmanr(np.abs(A[:,0]-.5),A[:,2],nan_policy='omit')[0]),'rho AUC des plis avec : AUC %.3f forte %.3f H %.3f'%tuple(spearmanr(A[:,5],A[:,j],nan_policy='omit')[0] for j in (0,1,2)))
    H=[x for x in pickle.load(open('holdouts.pkl','rb')) if '__val' not in x['target'] and x['h']<=30]; g=collections.defaultdict(list); K=[]
    for x in H: g[(x['target'],x['h'])].append(x)
    o=[];flip=collections.Counter()
    for v in g.values():
        r=[]
        for x in v: 
            a=x['a'][np.isfinite(x['a'][:,2])]; 
            if len(a)<100: continue
            y=(a[:,0]>=2).astype(float)
            if min(y.sum(),len(y)-y.sum())<5: continue
            k=di.ordinal_kappa(a[:,0],a[:,1]); r.append((di._auc(y,a[:,2]),di.h_measure(y,a[:,2]),k,matthews_corrcoef(a[:,0].astype(int),a[:,1].astype(int)),di.strong_signal_auc(y,a[:,2]))); K.append(r[-1])
        if len(r)>1:
            p,q=r[-1],r[-2]
            flip['n']+=1
            for j,nm in ((1,'H'),(4,'forte')): flip[nm]+=(p[0]>q[0])!=(p[j]>q[j])
            flip['kappa/MCC']+=(p[2]>q[2])!=(p[3]>q[3])
        if time.time()-t0>85: break
    K=np.array(K); say('duels où la mesure désigne un autre gagnant que la référence',dict(flip),'rho kappa/MCC %.2f, kappa/AUC %.2f, MCC/AUC %.2f'%(spearmanr(K[:,2],K[:,3])[0],spearmanr(K[:,2],K[:,0])[0],spearmanr(K[:,3],K[:,0])[0]))
if w=='stab':
    T=pickle.load(open('tests.pkl','rb')); o=[]; 
    for tg,h,tid,ts,a in T:
        f=a[:,3]==0; y=(a[:,1]>=2).astype(float); p=a[:,2]; r=y[f].mean(); l=(p-y)**2-(r-y)**2
        if (~f).sum()<100 or f.sum()<300: continue
        b=forecast_breakdown(l[f],l[~f],h); fl=fluctuation_test(l[~f],0*l[~f],h); raw=forecast_breakdown((p-y)[f]**2,(p-y)[~f]**2,h)
        m=[conformal_martingale(s[f],s[~f],h)['alarm_at'] is not None for s in ((p-y)**2,p)]
        o.append((h,b['p_value'],fl['p_value'],fixed_b_dm(l[~f],0*l[~f],h)['p_better'],raw['p_value'],*m,b['surprise']))
    o=np.array(o,float); q=lambda j:'%d/%d'%((o[:,j]<.05).sum(),np.isfinite(o[:,j]).sum())
    say('rupture (excès de Brier)',q(1),'fluctuation',q(2),'fixed-b global',q(3),'rupture Brier brut',q(4),'martingale perte %.2f, P(hausse) %.2f'%(o[:,5].mean(),o[:,6].mean()),'par h1',(o[o[:,0]==1,5:7]).mean(0),'surprise médiane %.4f'%np.median(o[:,7]),'BH rupture',sum(v['significant'] for v in benjamini_hochberg(dict(enumerate(o[:,1])),.1)['results'].values()))
if w=='reads':
    M=pickle.load(open('misc.pkl','rb')); k=collections.Counter(); 
    for t,h,pu,*_ in M['access']:
        if h<=30 and pu in('champion_duel_challenger',): k[(t,h)]+=1
    q=np.array(list(k.values())); say('défis par couple : médiane %d, p90 %d, p99 %d, max %d, couples %d'%(np.median(q),*np.quantile(q,[.9,.99]),q.max(),len(q)))
    rng=np.random.default_rng(1); from patrick.validation.multiplicity import Thresholdout
    for K in (2,5,15,50):
      out=collections.defaultdict(list)
      for r in range(3000):
        th=rng.normal(.53,.02,K); com=rng.normal(0,.03); ho=th+com+rng.normal(0,.045/2**.5,K); cv=th+rng.normal(0,.02,K); T=Thresholdout(.04,.01,max(3,K//3),r)
        for name in ('strict','test 5 %','plis seuls','thresholdout','holdout frais'):
            best=0; s0=ho[0] if name!='plis seuls' else cv[0]
            if name=='thresholdout': s0=T.query(cv[0],ho[0])
            for i in range(1,K):
                if name=='strict': win=ho[i]>ho[best]
                elif name=='test 5 %': win=ho[i]-ho[best]>1.645*.045
                elif name=='plis seuls': win=cv[i]>cv[best]
                elif name=='holdout frais': win=th[i]+rng.normal(0,.045/2**.5)>th[best]+rng.normal(0,.045/2**.5)
                else:
                    v=T.query(cv[i],ho[i]); win=v is not None and v>s0; s0=v if win else s0
                if win: best=i
            out[name].append((th[best]-th[0],ho[best]-com-th[best]))
      print('K',K,{k:'vrai gain %+.4f biais affiché %+.4f'%tuple(np.mean(v,0)) for k,v in out.items()})
    say('fait')
if w=='obf':
    from judge_support import world; from scipy.stats import norm
    from patrick.tracking.live_record import e_process
    rng=np.random.default_rng(4); f=np.arange(1,13)/12; b=obrien_fleming_bounds(f)
    for h in (1,5):
        for b1 in (0,.4):
            o=[]
            for r in range(500):
                if b1: d=world(rng,h=h,b1=b1); y,p,q=d['y'],d['p1'],np.full(260,norm.cdf(.1/1.16**.5))
                else:
                    from judge_support import ar1
                    s=.15*ar1(rng,260); y=world(rng,n=260,h=h,b1=0,mu=0)['y']; p,q=.5+s,.5-s
                g=(q-y)**2-(p-y)**2; e=max(e_process(p,q,y,h))>=20; hit=False;nav=False
                for i,k in enumerate((f*260).astype(int)):
                    z=norm.isf(fixed_b_dm(-g[:k],0*g[:k],h)['p_better']) if cosine_count(k,h)>=4 else -9
                    hit|=z>b[i]; nav|=z>1.645
                o.append((hit,nav,e,fixed_b_dm(-g,0*g,h)['p_better']<.05))
            print('h',h,'effet',b1,'OBF 12 lectures %.3f, naïf %.3f, e-valeur %.3f, lecture unique %.3f'%tuple(np.mean(o,0)))
    say('ok')
if w=='panelsim':
    from judge_support import ar1
    rng=np.random.default_rng(9)
    for h in (1,5,20):
        for rho in (0,.4):
            c=[];d=[]
            for r in range(300):
                as_=[];E=[];S=[]; com=rng.normal(size=280)
                sc=ar1(rng,260)
                for i in range(30):
                    e=np.sqrt(1-rho)*rng.normal(size=280)+np.sqrt(rho)*com; K=np.r_[0,np.cumsum(e)]; y=(K[h:h+260]-K[:260]>0).astype(int); p=(sc*rho**.5+ar1(rng,260)*(1-rho)**.5)
                    if min(y.sum(),260-y.sum())<5: continue
                    as_.append(dict(dates=list(range(260)),y=y,p=p)); A,psi=auc_influence(y,p); E.append(A[0]-.5); S.append((cosine_long_run_variance(psi[0],cosine_count(260,h))/260)**.5)
                q=panel_auc(as_,h); m=random_effects(E,S); c.append(q['p_value']<.05); d.append(m['p_value']<.05)
            print('panel H0 h',h,'corr',rho,'rejet panel %.3f, effets aléatoires %.3f'%(np.mean(c),np.mean(d)),f'{time.time()-t0:.0f}s',flush=True)
