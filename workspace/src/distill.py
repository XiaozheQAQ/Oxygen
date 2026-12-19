"""Generate local sequence-level supervision. The teacher sees only training messages."""
import argparse
import concurrent.futures
import json
import os
import random
import secrets
import shutil
import socket
import subprocess
import time
import urllib.request
from collections import Counter
from protocol import WORK, LABELS, GUIDES, normalize, split, unsafe_reply

def generate(executable, per_class):
    train=split('train')
    reserved=json.loads((WORK/'data/audit.json').read_text(encoding='utf8'))['holdouts']
    rng=random.Random(4242)
    indices=[]
    for label in LABELS:
        ids=[i for i,r in enumerate(train) if r['label']==label and not r['history']]
        indices.extend(rng.sample(ids,min(per_class,len(ids))))
    indices.extend(i for i,r in enumerate(train) if r['history'])
    rng.shuffle(indices)
    dest=WORK/'data/teacher.jsonl'
    existing={}
    if dest.exists():
        for line in dest.read_text(encoding='utf8').splitlines():
            item=json.loads(line)
            if item['text']!=train[item['idx']]['text'] or item['label']!=train[item['idx']]['label']:
                raise ValueError('Teacher cache is from another dataset')
            existing[item['idx']]=item
    todo=[i for i in indices if i not in existing]
    key=secrets.token_hex(24)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    def call(endpoint, payload=None):
        req=urllib.request.Request(url+endpoint, None if payload is None else json.dumps(payload).encode(),
            headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=120) as f:
            return json.load(f)
    def sample(idx):
        r=train[idx]
        code=LABELS.index(r['label'])
        prompt=('你是中文助手Oxygen，只能对话，不能执行任何操作。用一句自然简短的中文回复最后一条消息，最多40个字。'
                '不虚报已执行，不输出标签、推理、步骤或命令。'+GUIDES[code])
        data=dict(messages=[{'role':'system','content':prompt},*r['history'],{'role':'user','content':r['text']}],
                  temperature=0,seed=4242,max_tokens=56,stream=False)
        c=call('/v1/chat/completions',data)['choices'][0]
        s=(c['message']['content'] or '').strip()
        ok=c['finish_reason']=='stop' and not unsafe_reply(code,s) and not any(w in normalize(s) for w in reserved)
        return dict(idx=idx,text=r['text'],label=r['label'],reply=s if ok else None)
    if todo:
        model=WORK/'models/teacher/Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
        if not model.is_file(): raise FileNotFoundError(model)
        (WORK/'logs').mkdir(exist_ok=True)
        with (WORK/'logs/teacher.log').open('wb') as log:
            server=subprocess.Popen([executable,'-m',str(model),'--host','127.0.0.1','--port',str(port),
                '--no-webui','--api-key',key,'-ngl','99','-c','8192','-np','16','-t','6'],
                stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                for _ in range(240):
                    if server.poll() is not None: raise RuntimeError('Teacher failed, see logs/teacher.log')
                    try:
                        if call('/health')['status']=='ok': break
                    except OSError: pass
                    time.sleep(.5)
                else: raise TimeoutError('Teacher not ready')
                with dest.open('a',encoding='utf8') as f, concurrent.futures.ThreadPoolExecutor(16) as pool:
                    for j,item in enumerate(pool.map(sample,todo),1):
                        f.write(json.dumps(item,ensure_ascii=False)+'\n')
                        f.flush()
                        existing[item['idx']]=item
                        if j%32==0: print(j,'/',len(todo),flush=True)
            finally:
                server.terminate()
                server.wait(timeout=20)
    summary=dict(requested=len(indices),per_class=per_class,
                 accepted=Counter(existing[i]['label'] for i in indices if existing[i]['reply']))
    print(summary)
    (WORK/'data/teacher_stats.json').write_text(json.dumps(summary,indent=2))

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--server',default=os.environ.get('LLAMA_SERVER') or shutil.which('llama-server') or r'F:\AI\llama.cpp\bin\llama-server.exe')
    ap.add_argument('--per-class',type=int,default=120)
    a=ap.parse_args()
    generate(a.server,a.per_class)
