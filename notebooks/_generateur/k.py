# noyau persistant de mise au point : start | run i j k (indices des cellules de code) | stop
import sys,os,json,time,re
from jupyter_client import KernelManager,BlockingKernelClient
S=os.path.dirname(os.path.abspath(__file__)); W=sys.argv[1]; cmd=sys.argv[2]; cf=S+'/kernel.json'
if cmd=='start':
    km=KernelManager(connection_file=cf); km.start_kernel(cwd=W,independent=True); print('ok'); os._exit(0)
c=BlockingKernelClient(connection_file=cf); c.load_connection_file(); c.start_channels(); c.wait_for_ready(timeout=60)
if cmd=='stop': c.shutdown(); sys.exit()
def run(src,maxi=6000):
    t=time.time(); mid=c.execute(src); out=[]
    while True:
        m=c.get_iopub_msg(timeout=3000)
        if m['parent_header'].get('msg_id')!=mid: continue
        ty,ct=m['msg_type'],m['content']
        if ty=='stream': out.append(ct['text'])
        elif ty in('display_data','execute_result'):
            d=ct['data']; out.append('[IMG]\n' if 'image/png' in d else d.get('text/markdown') or d.get('text/plain',''))
            if 'image/png' in d:
                import base64; n=len(os.listdir(S+'/img')); open(f'{S}/img/{n:03d}.png','wb').write(base64.b64decode(d['image/png']))
            out.append('\n')
        elif ty=='error': out.append(re.sub(r'\x1b\[[0-9;]*m','','\n'.join(ct['traceback'][-6:]))); err=True
        elif ty=='status' and ct['execution_state']=='idle': break
    print(f'--- {time.time()-t:.0f}s\n'+''.join(out)[:maxi],flush=True); return not any('Traceback' in o or 'Error' in o[-300:] for o in out)
if cmd=='code': run(sys.stdin.read())
else:
    nb=[x for x in json.load(open(W+'/VIX_RESEARCH_CONSOLIDATED.ipynb',encoding='utf-8'))['cells'] if x['cell_type']=='code']
    for i in map(int,sys.argv[3:]):
        print('##',i); 
        if not run(''.join(nb[i]['source'])): break
