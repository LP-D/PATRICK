import pickle,time,collections,sys,warnings,numpy as np
warnings.filterwarnings('ignore')
from scipy.stats import norm
from patrick.validation.small_sample import *
from patrick.validation.multiplicity import *
from patrick.validation.diebold_mariano import diebold_mariano,one_sided_better_p
from patrick.validation.fdr import benjamini_hochberg
from patrick.validation.forecast_tests import delong_test,encompassing_test
from patrick.validation.stability import control_labels
from patrick.config.asset_classes import class_of_symbol
t0=time.time(); say=lambda *a:print(*a,f'[{time.time()-t0:.0f}s]',flush=True)
H=[x for x in pickle.load(open('holdouts.pkl','rb')) if '__val' not in x['target'] and x['h']<=30]; U=pickle.load(open('uprate.pkl','rb'))
C=[]
for x in H:
    if not x['champion'] or x['run'] not in U or U[x['run']][0][0] is None: continue
    ok=np.isfinite(x['a'][:,2]); y=(x['a'][ok,0]>=2).astype(float); p=x['a'][ok,2].astype(float)
    if len(y)<100 or min(y.sum(),len(y)-y.sum())<5: continue
    C.append(dict(t=x['target'],h=x['h'],y=y,p=p,r=U[x['run']][0][0],cv=U[x['run']][1],cls=class_of_symbol(x['target'].split('__')[0]) or 'autre',ts=[t for t,o in zip(x['ts'],ok) if o]))
say('champions de direction h<=30 :',len(C),collections.Counter(c['h'] for c in C))
pickle.dump(C,open('champ.pkl','wb'))
def pv(y,p,r,h):
    la,lb=(p-y)**2,(r-y)**2; d=diebold_mariano(la,lb,h); q=one_sided_better_p(d['p_value'],d['dm_stat']); f=fixed_b_dm(la,lb,h); return (np.nan if q is None else q),f['p_better'],f
rows=[]
for c in C:
    a,b,f=pv(c['y'],c['p'],c['r'],c['h']); e=encompassing_test(c['y'],np.full(len(c['y']),c['r']),c['p'],c['h'])['p_value']; g=(c['p']-c['y'])**2-(c['r']-c['y'])**2
    fcw=fixed_b_dm(-2*(c['y']-c['r'])*(c['p']-c['r']),np.zeros(len(g)),c['h'])['p_better']
    ess=effective_sample_size(g,c['h']); L=automatic_block_length(g); A,psi=auc_influence(c['y'],c['p']); k=cosine_count(len(g),c['h']); se=(cosine_long_run_variance(psi[0],k)/len(g))**.5 if k>=4 else np.nan
    rows.append((c['h'],a,b,e,fcw,ess['ratio'],ess['n_eff'],L,A[0]-.5,se,k)); 
X=np.array(rows,float); hs=X[:,0]; say('calculé')
for h in sorted(set(hs)):
    m=hs==h; a,b=X[m,1],X[m,2]; print('h%d n=%d | testables DM %d fixed-b %d | p<5%% DM %d fb %d (communs %d) | CW HLN %d CW fb %d | n_eff/(n/h) médiane %.2f, n_eff méd %.0f | bloc auto méd %.1f (règle %d)'%(h,m.sum(),np.isfinite(a).sum(),np.isfinite(b).sum(),(a<.05).sum(),(b<.05).sum(),((a<.05)&(b<.05)).sum(),(X[m,3]<.05).sum(),(X[m,4]<.05).sum(),np.nanmedian(X[m,5]),np.nanmedian(X[m,6]),np.nanmedian(X[m,7]),max(h,5)))
def bh(p,al=.1): r=benjamini_hochberg({i:v for i,v in enumerate(p)},al)['results']; return {i for i,v in r.items() if v['significant']}
B1,B2,B3=bh(X[:,1]),bh(X[:,2]),bh(X[:,4]); say('BH 10%% par cellule : DM %d, fixed-b %d, communs %d ; CW fixed-b %d'%(len(B1),len(B2),len(B1&B2),len(B3)))
tg=[c['t'] for c in C]
def by_target(p):
    d=collections.defaultdict(list)
    for t,v in zip(tg,p):
        if np.isfinite(v): d[t].append(v)
    q={t:-np.expm1(len(v)*np.log1p(-min(min(v),1-1e-12))) for t,v in d.items()}; r=benjamini_hochberg(q,.1)['results']; return {t for t,v in r.items() if v['significant']},len(q)
s1,n1=by_target(X[:,1]); s2,n2=by_target(X[:,2]); say('règle actuelle (Sidak par cible puis BH) : DM %d/%d ; fixed-b %d/%d ; communs %d'%(len(s1),n1,len(s2),n2,len(s1&s2)),sorted(s1)[:12],sorted(s2-s1)[:12])
pickle.dump((X,tg),open('X.pkl','wb'))
# VS12
P={(tg[i],int(hs[i])):X[i,2] for i in range(len(C))}; hb=hierarchical_bh(P,.1); say('VS12 hiérarchique : cibles %d, couples %d ; BH à plat %d'%(len(hb['targets']),len(hb['selected']),len(B2)))
# VS11 : poids = AUC des plis par (classe,horizon)
g=[(c['cls'],c['h']) for c in C]; cv=np.array([np.nan if c['cv'] is None else c['cv'] for c in C]); gm={k:np.nanmean(cv[[i for i,q in enumerate(g) if q==k]]) for k in set(g)}
w={i:max(gm[g[i]]-.5,.001) for i in range(len(C))}; wb=weighted_bh(dict(enumerate(X[:,2])),w,.1); wb={i for i,v in wb['results'].items() if v['significant']}; say('VS11 pondéré %d vs BH %d, communs %d ; corr. AUC des plis / AUC holdout par groupe %.2f'%(len(wb),len(B2),len(wb&B2),np.corrcoef([gm[k] for k in gm],[np.mean(X[[i for i,q in enumerate(g) if q==k],8]) for k in gm])[0,1]))
# VS9, VS10
ok=np.isfinite(X[:,9])&(X[:,9]>0); T=talent_posterior(X[ok,8],X[ok,9]); say('VS9 pi0 %.2f mu %.3f tau %.3f ; P(talent)>.8 : %d, <.5 : %d'%(T['pi0'],T['mu'],T['tau'],(T['p_talent']>.8).sum(),(T['p_talent']<.5).sum()))
z=norm.isf(np.clip(X[ok,2],1e-9,1-1e-9))
for e in (False,True): l=local_fdr(z,e); say('VS10 nul',('N(0,1)','empirique')[e],'pi0 %.2f centre %.2f largeur %.2f ; lfdr<.2 : %d ; BH %d'%(l['pi0'],l['null_mean'],l['null_sd'],(l['lfdr']<.2).sum(),len(B2)))
# VS25
rng=np.random.default_rng(3)
def chain(lab):
    p=[pv(l,c['p'],c['r'],c['h'])[:2] for l,c in zip(lab,C)]; p=np.array(p); return (p[:,0]<.05).sum()/np.isfinite(p[:,0]).sum(),(p[:,1]<.05).sum()/np.isfinite(p[:,1]).sum(),len(bh(p[:,0])),len(bh(p[:,1]))
o=[chain([control_labels(rng,len(c['y']),c['h'],c['r']) for c in C]) for _ in range(6)]; say('VS25 marches : p<5% DM, fb ; rejets BH DM, fb',np.round(np.mean(o,0),3),[q[2:] for q in o])
o=[]
for _ in range(8):
    s=rng.uniform(.2,.8); o.append(chain([np.roll(c['y'],int(s*len(c['y']))) for c in C]))
say('VS25 étiquettes décalées ensemble :',np.round(np.mean(o,0),3),[q[2:] for q in o])
