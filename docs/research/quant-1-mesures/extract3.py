import sqlite3,os,pickle,time
c=sqlite3.connect('file:'+os.path.expanduser('~/.patrick/patrick.db').replace('\\','/')+'?mode=ro',uri=True,timeout=30); c.execute('pragma query_only=1')
t0=time.time(); H=pickle.load(open('holdouts.pkl','rb')); U={}
for x in H:
    if '__val' in x['target'] or x['h']>30: continue
    if x['champion']: U[x['run']]=(c.execute("select avg(y_true>=2),count(*) from prediction where trial_id=? and +split='test' and +path_id=-1 and y_true is not null",(x['trial'],)).fetchone(),c.execute("select avg(value) from fold_metric where trial_id=? and split='test' and metric='AUC_dir'",(x['trial'],)).fetchone()[0])
pickle.dump(U,open('uprate.pkl','wb')); print(len(U),time.time()-t0)
print(c.execute("select sql from sqlite_master where name='simulation'").fetchone()[0]); print(c.execute('select count(*) from simulation').fetchone()); print(c.execute('select * from simulation limit 1').fetchone().__str__()[:900])
