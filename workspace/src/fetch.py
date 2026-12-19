"""Download only the pinned public weights. Run from workspace/."""
import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

def valid(path, entry):
    if not path.is_file() or path.stat().st_size != entry['size']:
        return False
    expected=entry['digest']
    digest=hashlib.sha256() if len(expected)==64 else hashlib.sha1(f"blob {entry['size']}\0".encode())
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024**2),b''):
            digest.update(b)
    return digest.hexdigest()==expected

def download(entry):
    target=Path(entry['path'])
    target.parent.mkdir(parents=True,exist_ok=True)
    if valid(target,entry):
        return
    url='https://huggingface.co/{repo}/resolve/{sha}/{file}'.format(**entry)
    tmp=target.with_suffix(target.suffix+'.part')
    for suffix in ('?download=true','','?raw=true'):
        cmd=['curl','-fsSL','--connect-timeout','15','--speed-limit','4096','--speed-time','40',
             '--max-filesize',str(entry['size']),url+suffix,'-o',str(tmp)]
        if subprocess.run(cmd).returncode==0 and valid(tmp,entry):
            tmp.replace(target)
            print('Verified',target,flush=True)
            return
    raise RuntimeError(target)

if __name__=='__main__':
    entries=json.loads(Path('configs/models.json').read_text())
    if sum(f.stat().st_size for f in Path('..').rglob('*') if f.is_file())+sum(x['size'] for x in entries)>80_000_000_000:
        raise RuntimeError('Insufficient project budget')
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(download,entries))
