# lecture seule, bornée : une requête indexée par essai
import sqlite3,os,sys,pickle,time
import numpy as np
S=os.path.dirname(os.path.abspath(__file__))
c=sqlite3.connect('file:'+os.path.expanduser('~/.patrick/patrick.db').replace('\\','/')+'?mode=ro',uri=True,timeout=30); c.execute('pragma query_only=1')
t0=time.time()
champs={(t,h):tr for t,h,tr in c.execute('select target,horizon,trial_id from champion')}
rows=c.execute("select r.run_id,r.target,r.horizon,r.started_at,t.trial_id,t.algo from run r join trial t on t.run_id=r.run_id and t.is_best=1 where r.status='done'").fetchall()
print(len(champs),len(rows),flush=True)
out=[]
for i,(run,tg,h,st,tid,algo) in enumerate(rows):
    r=c.execute("select ts,coalesce(y_class,y_true),y_pred,p_up,p_cls0,p_cls1,p_cls2,p_cls3 from prediction where trial_id=? and +split='holdout' and +path_id=-1 and y_true is not null order by ts",(tid,)).fetchall()
    if len(r)<40: continue
    a=np.array([[np.nan if v is None else v for v in x[1:]] for x in r],dtype=np.float32)
    fold=c.execute("select fold_index,count(*),avg(y_true>=2),avg((p_up-(y_true>=2))*(p_up-(y_true>=2))),min(ts),max(ts) from prediction where trial_id=? and +split='test' and +path_id=-1 and p_up is not null group by fold_index",(tid,)).fetchall() if champs.get((tg,h))==tid and tid%6==0 else None
    out.append(dict(run=run,target=tg,h=h,started=st,trial=tid,algo=algo,champion=champs.get((tg,h))==tid,ts=[x[0][:10] for x in r],a=a,folds=fold))
    if i%500==0: print(i,round(time.time()-t0),flush=True)
pickle.dump(out,open(S+'/holdouts.pkl','wb')); print('fini',len(out),round(time.time()-t0))
