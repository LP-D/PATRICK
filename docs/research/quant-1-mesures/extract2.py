import sqlite3,os,pickle,time
import numpy as np
S=os.path.dirname(os.path.abspath(__file__))
c=sqlite3.connect('file:'+os.path.expanduser('~/.patrick/patrick.db').replace('\\','/')+'?mode=ro',uri=True,timeout=30); c.execute('pragma query_only=1')
t0=time.time()
ch=c.execute("select target,horizon,trial_id,run_id from champion where trial_id%14=0 and horizon<=30 and target not like '%\\_\\_val' escape '\\'").fetchall(); T=[]
for tg,h,tid,run in ch:
    r=c.execute("select ts,fold_index,coalesce(y_class,y_true),p_up,+split from prediction where trial_id=? and +path_id=-1 and +split in('test','holdout') and y_true is not null and p_up is not null order by ts",(tid,)).fetchall()
    if len(r)>300: T.append((tg,h,tid,[x[0][:10] for x in r],np.array([[x[1] if x[1] is not None else -1,x[2],x[3],x[4]=='holdout'] for x in r],np.float32)))
pickle.dump(T,open(S+'/tests.pkl','wb')); print('tests',len(T),round(time.time()-t0),flush=True)
F=[]
runs=c.execute("select run_id,target,horizon,n_trials from run where status='done' and n_trials>=10 and target not like '%\\_\\_val' escape '\\'").fetchall()
rng=np.random.default_rng(0); runs=[runs[i] for i in rng.permutation(len(runs))[:900]]
for run,tg,h,n in runs:
    r=c.execute("select m.trial_id,m.fold_index,m.value,t.is_best from trial t join fold_metric m on m.trial_id=t.trial_id where t.run_id=? and +m.split='test' and +m.metric='AUC_dir'",(run,)).fetchall()
    if not r: continue
    ids=sorted({x[0] for x in r}); fo=sorted({x[1] for x in r}); M=np.full((len(ids),len(fo)),np.nan)
    for a,b,v,_ in r: M[ids.index(a),fo.index(b)]=v
    ho=c.execute("select value from trial t join fold_metric m on m.trial_id=t.trial_id where t.run_id=? and t.is_best=1 and +m.split='holdout' and +m.metric='AUC_dir'",(run,)).fetchone()
    F.append((run,tg,h,M,ho[0] if ho else np.nan))
pickle.dump(F,open(S+'/folds.pkl','wb')); print('folds',len(F),round(time.time()-t0),flush=True)
q=lambda s:c.execute(s).fetchall()
pickle.dump(dict(duel=q("select run_id,target,horizon,decision,criterion,challenger_score,champion_score,decided_at from duel_outcome"),brier=q("select * from dm_brier_result"),pooled=q("select target,horizon,n_runs,n_dates,auc,p_value,q_value,significant from pooled_signal"),access=q("select target,horizon,purpose,run_id,holdout_start,holdout_end,accessed_at from holdout_access"),dm=q("select run_id,kind,baseline,dm_stat,p_value,n_obs,loss,sample from dm_result"),reg=q("select target,horizon,sum(n_trials) from trial_registry group by 1,2")),open(S+'/misc.pkl','wb'))
