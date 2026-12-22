import json,re,sys,glob,hashlib
S=sys.argv[1]; out=sys.argv[2]
src='\n'.join(open(f,encoding='utf-8').read().rstrip('\n')+'\n' for f in sorted(glob.glob(S+'/src/p*.py')))
cells=[]
for bloc in re.split(r'^# %%',src,flags=re.M)[1:]:
    tete,_,corps=bloc.partition('\n'); md='[markdown]' in tete; corps=corps.strip('\n')
    if md: corps='\n'.join(re.sub(r'^# ?','',l) for l in corps.split('\n'))
    c={'cell_type':'markdown' if md else 'code','id':hashlib.md5((str(len(cells))+corps).encode()).hexdigest()[:8],'metadata':{},'source':corps.splitlines(True)}
    if not md: c.update(execution_count=None,outputs=[])
    cells.append(c)
nb={'cells':cells,'metadata':{'kernelspec':{'display_name':'Python 3 (patrick)','language':'python','name':'python3'},'language_info':{'name':'python'}},'nbformat':4,'nbformat_minor':5}
json.dump(nb,open(out,'w',encoding='utf-8',newline='\n'),ensure_ascii=False,indent=1); print(len(cells),'cellules',sum(c['cell_type']=='code' for c in cells),'code')
