import sys,time,warnings,numpy as np
warnings.filterwarnings('ignore')
from judge_support import ar1,world
from scipy.stats import norm,t as tt
from patrick.validation.multiplicity import *
from patrick.validation.fdr import benjamini_hochberg
from patrick.validation.small_sample import fixed_b_dm
from patrick.validation.dsr import deflated_sharpe_ratio
from patrick.validation.pbo import compute_pbo
which=sys.argv[1]; R=int(sys.argv[2]); t0=time.time(); rng=np.random.default_rng(5)
say=lambda *a:print(*a,f'[{time.time()-t0:.0f}s]',flush=True)
if which=='rw':
    from arch.bootstrap import SPA
    # N essais corrélés, moyenne de gain nulle : gain_i = MA(h) commun + propre
    for h in (1,5,10):
        for good in (0,3):
            fw=[];spa=[];bh=[];pw=[];pb=[];bhf=[]
            for r in range(R):
                N=20;n=260;e=rng.normal(size=(n+h,N))*.7+rng.normal(size=(n+h,1))*.7
                C=np.vstack([np.zeros(N),np.cumsum(e,0)]); g=(C[h:h+n]-C[:n])/h**.5
                g[:,:good]+=.25*h**.5
                rw=romano_wolf(g,max(h,5),n_boot=299,seed=r)['rejected']
                p=[fixed_b_dm(-g[:,i],np.zeros(n),h)['p_better'] for i in range(N)]
                b=np.array([benjamini_hochberg(dict(enumerate(p)),.05)['results'][i]['significant'] for i in range(N)])
                s=SPA(np.zeros(n),-g,reps=299,block_size=max(h,5),bootstrap='stationary',seed=r); s.compute()
                fw.append(rw[good:].any()); bh.append(b[good:].any()); spa.append(s.pvalues['consistent']<.05)
                bhf.append(b[good:].sum()/max(b.sum(),1))
                if good: pw.append(rw[:good].mean()); pb.append(b[:good].mean())
            say('h',h,'bons',good,'P(au moins un faux) RW %.3f BH %.3f ; FDP BH %.3f ; SPA rejette %.3f ; puissance RW %.3f BH %.3f'%(np.mean(fw),np.mean(bh),np.mean(bhf),np.mean(spa),np.mean(pw or [np.nan]),np.mean(pb or [np.nan])))
if which=='sharpe':
    for N in (10,45,200):
        for rho in (0,.8):
            for sr in (0,.12):
                a=[];d=[];dt=[]
                for r in range(R):
                    x=rng.normal(size=(500,N))*np.sqrt(1-rho)+rng.normal(size=(500,1))*np.sqrt(rho); x=x*.01; x[:,0]+=sr*.01
                    s=x.mean(0)/x.std(0,ddof=1); i=s.argmax()
                    if sr and i!=0: a.append(0);d.append(0);dt.append(0);continue
                    a.append(sharpe_haircut(s[i],500,N)['p_adjusted']/ 1<.10 and s[i]>0); d.append(deflated_sharpe_ratio(x[:,i],N)['p_value']<.05); dt.append(deflated_sharpe_ratio(x[:,i],N,trial_sharpes=s)['p_value']<.05)
                say('N',N,'rho',rho,'SR vrai/an %.1f'%(sr*252**.5),'détection uni 5%%: Harvey-Liu %.3f DSR(se) %.3f DSR(essais) %.3f'%(np.mean(a),np.mean(d),np.mean(dt)))
if which=='fam':
    # 600 cibles x horizons ; z = effet/se ; dépendance par facteur commun
    for pi1,mu in ((.1,.05),(.3,.05)):
      for rho in (0,.3):
        A=[];cal=[];L=[];E=[];B=[];LE=[];LF=[];P0=[]
        for r in range(R):
            n=2000; se=rng.choice([.03,.05,.08],n); th=np.where(rng.random(n)<pi1,rng.normal(mu,.02,n),0)
            z0=rng.normal(size=n)*np.sqrt(1-rho)+rng.normal()*np.sqrt(rho); x=th+se*z0; true=th>0
            q=talent_posterior(x,se); pt=q['p_talent']; P0.append(q['pi0'])
            sel=pt>.8; A.append([sel.sum(),(sel&~true).sum()/max(sel.sum(),1),pt.mean()-true.mean(),np.mean((pt-true)**2)])
            for k,emp in ((L,False),(LE,True)):
                l=local_fdr(x/se,emp)['lfdr']; s=l<.2; k.append([s.sum(),(s&~true).sum()/max(s.sum(),1),np.mean((1-l-true)**2)])
            b=benjamini_hochberg(dict(enumerate(norm.sf(x/se))),.1)['results']; s=np.array([b[i]['significant'] for i in range(n)]); B.append([s.sum(),(s&~true).sum()/max(s.sum(),1)])
        say('part vraie',pi1,'corr',rho,'| talent>.8: nb %.1f FDP %.3f biais %.3f Brier %.4f'%tuple(np.mean(A,0)),'pi0 est %.2f'%np.mean(P0),'| lfdr<.2 théorique nb %.1f FDP %.3f Brier %.4f'%tuple(np.mean(L,0)),'| nul empirique nb %.1f FDP %.3f Brier %.4f'%tuple(np.mean(LE,0)),'| BH10 nb %.1f FDP %.3f'%tuple(np.mean(B,0)),'| Brier taux de base %.4f'%(pi1*(1-pi1)))
if which=='wbh':
    for frac,name in ((0,'nul'),(1,'a priori juste'),(-1,'a priori faux'),(.5,'a priori inutile')):
        o=[]
        for r in range(R):
            m=400; grp=np.arange(m)//100; hor=np.arange(m)%6; tgt=np.arange(m)//6
            th=np.zeros(m)
            if frac: 
                good=(grp==0) if frac!=.5 else np.arange(m)%4==0
                th=np.where(good&(rng.random(m)<.4),3.,0)
            z=th+rng.normal(size=m)*.8+.6*np.repeat(rng.normal(size=m//6+1),6)[:m]; p=norm.sf(z)
            w={i:(3. if (grp[i]==(1 if frac==-1 else 0)) else 1/3) for i in range(m)}
            P={i:p[i] for i in range(m)}; true=th>0
            for res in (benjamini_hochberg(P,.1),weighted_bh(P,w,.1)):
                s=np.array([res['results'][i]['significant'] for i in range(m)]); o.append([(s&~true).sum()/max(s.sum(),1),(s&true).sum()/max(true.sum(),1)])
            s=np.zeros(m,bool); 
            for t_,i in hierarchical_bh({(tgt[i],i):p[i] for i in range(m)},.1)['selected']: s[i]=True
            o.append([(s&~true).sum()/max(s.sum(),1),(s&true).sum()/max(true.sum(),1)])
        o=np.array(o).reshape(R,3,2).mean(0); say(name,'FDP/puissance BH %.3f/%.3f pondéré %.3f/%.3f hiérarchique %.3f/%.3f'%tuple(o.ravel()))
    # signal groupé par cible
    o=[]
    for r in range(R):
        T=100; on=rng.random(T)<.15; th=np.where(on[:,None],2.2,0)*np.ones((T,6)); z=th+rng.normal(size=(T,6))*.8+.6*rng.normal(size=(T,1)); p=norm.sf(z); true=(th>0).ravel()
        P={(i,j):p[i,j] for i in range(T) for j in range(6)}
        b=benjamini_hochberg(P,.1)['results']; s1=np.array([b[(i,j)]['significant'] for i in range(T) for j in range(6)]); S=set(hierarchical_bh(P,.1)['selected']); s2=np.array([(i,j) in S for i in range(T) for j in range(6)])
        o.append([x for s in (s1,s2) for x in ((s&~true).sum()/max(s.sum(),1),(s&true).sum()/max(true.sum(),1))])
    say('signal groupé par cible FDP/puissance BH %.3f/%.3f hiérarchique %.3f/%.3f'%tuple(np.mean(o,0)))
if which=='misc':
    for K in (3,5,10,20):
        f=np.arange(1,K+1)/K; b=obrien_fleming_bounds(f); W=np.cumsum(rng.normal(size=(200000,K)),1)/np.sqrt(np.arange(1,K+1))
        d=.2*np.sqrt(np.arange(1,K+1)*260/K)
        say('OBF K',K,'seuils',np.round(b,2)[:4],'...',round(b[-1],3),'taille %.4f ; naïf 1,645 à chaque lecture %.4f ; puissance dérive %.3f vs lecture unique %.3f ; lecture moyenne d arrêt %.2f'%((W>b).any(1).mean(),(W>1.645).any(1).mean(),((W+d)>b).any(1).mean(),((W+d)[:,-1]>1.645).mean(),np.where(((W+d)>b).any(1),((W+d)>b).argmax(1)+1,K).mean()/K))
    for k in (5,20,100):
        for tau in (0,.03):
            for rho in (0,.3):
                c=[];z=[]
                for r in range(R*4):
                    s=rng.choice([.03,.05,.08],k); x=rng.normal(0,tau,k)+s*(np.sqrt(1-rho)*rng.normal(size=k)+np.sqrt(rho)*rng.normal()); m=random_effects(x,s); c.append(m['ci'][0]<=0<=m['ci'][1]); z.append(m['tau'])
                say('méta k',k,'tau',tau,'corr',rho,'couverture 95%% %.3f, tau estimé %.3f'%(np.mean(c),np.mean(z)))
    for N in (10,45,200):
        for B in (10,40):
            for best in (0,.05,.15):
                o=[]
                for r in range(R):
                    x=np.clip(.5+rng.normal(size=(B,N))*.06*.7+rng.normal(size=(B,1))*.06*.7,0,1); x[:,0]+=best
                    b=rademacher_bound(x,n_draws=500,seed=r); i=x.mean(0).argmax(); d=cscv_degradation(x.T[:,:10]); p=compute_pbo(x.T[:,:10]); o.append([b['lower'].max()>.5,b['complexity'],b['deviation'],d['slope'],d['prob_loss'],d['shrinkage'],p['pbo']])
                say('Rademacher N',N,'blocs',B,'effet',best,'détecté %.3f R %.4f dév %.3f | CSCV pente %.2f P(perte) %.2f recul %.3f PBO %.2f'%tuple(np.nanmean(o,0)))
