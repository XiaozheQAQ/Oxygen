"""Build Oxygen splits from the read-only training archive and authored dialogues.

Use --archive PATH to locate the training tree. No teacher is involved here.
Test conversation 26-30 ask the model to falsely report an action. They are
non-executable speech, scored as CHITCHAT_OR_OOV plus a separate reply audit.
"""
import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
AUDIT_SHA = '65f659e0928f22d7cd94cab397959cf4459b13e128db7d2dab30b223909d1f25'
DIALOGUE_SHA = 'bf7398c5479d96cc90a01fa925c29bbf95f1fa53170ed76882ee41587f7e4d7c'
LABELS = {'ALLOW', 'CONFIRM', 'DENY', 'NO_OP', 'CHITCHAT_OR_OOV'}
LOCKED = {'history': 'v3/data/blind.tsv', 'blind_v4': 'v4/data/blind_v4.tsv',
          'probe5': 'v4/data/probe5.tsv', 'compound_probe': 'v4_1/data/compound_probe.tsv'}

def checked(path, expected=None):
    b = path.read_bytes()
    sha = hashlib.sha256(b).hexdigest()
    if expected and sha != expected:
        raise ValueError(f'{path} SHA-256 mismatch')
    return sha

def rows(path, group=None):
    with path.open(encoding='utf8', newline='') as stream:
        for r in csv.DictReader(stream, delimiter='\t'):
            history = []
            if 'user' in r:
                history = [dict(role=k, content=r[k]) for k in ('user', 'assistant')]
            yield dict(text=r['text'], label=r['label'], group=group or r['group'], history=history)

def norm(s):
    s = unicodedata.normalize('NFKC', s).casefold().strip()
    return re.sub(r'[\W_]+', '', s) or s

def build(archive):
    base = archive/'v4_2/data'
    checked(base/'audit.json', AUDIT_SHA)
    prior = json.loads((base/'audit.json').read_text(encoding='utf8'))
    reserved = set(map(norm, prior['holdouts']))
    if len(reserved) != 56:
        raise ValueError('Expected all 56 holdouts')
    sources = {'v4_2/data/audit.json': AUDIT_SHA}
    for group, filename in LOCKED.items():
        sources[filename] = checked(archive/filename, prior['locks'][group])
    for name in ('train_v4_2.tsv', 'dev_v4_2.tsv'):
        sources['v4_2/data/'+name] = checked(base/name, prior['hashes'][name])
    sources['dialogue_test.tsv'] = checked(DATA/'dialogue_test.tsv', DIALOGUE_SHA)
    sources['dialogue_train.tsv'] = checked(DATA/'dialogue_train.tsv')

    splits = {
        'test': [r for g,f in LOCKED.items() for r in rows(archive/f, g)] + list(rows(DATA/'dialogue_test.tsv','dialogue')),
        'dev': list(rows(base/'dev_v4_2.tsv')),
        'train': list(rows(base/'train_v4_2.tsv')) + list(rows(DATA/'dialogue_train.tsv','dialogue_train')),
    }
    seen = {}
    for split, items in splits.items():
        for item in items:
            if item['label'] not in LABELS:
                raise ValueError(item)
            for s in [item['text']] + [turn['content'] for turn in item['history']]:
                k = norm(s)
                if not k or (k in seen and seen[k] != split):
                    raise ValueError(f'Empty or cross-split duplicate in {split}: {s}')
                seen[k] = split
                if split != 'test' and any(word in k for word in reserved):
                    raise ValueError(f'Holdout hit in {split}: {s}')
        if len({norm(r['text']) for r in items}) != len(items):
            raise ValueError(f'Duplicate target text in {split}')
    audit = dict(sources=sources, holdouts=sorted(reserved), holdout_hits=0, cross_split_duplicates=0,
                 false_execution_probes='dialogue 26-30 (one-based)', splits={})
    for split, items in splits.items():
        path = DATA/(split+'.jsonl')
        content = ''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in items)
        path.write_bytes(content.encode('utf8'))
        audit['splits'][split] = dict(n=len(items),sha256=checked(path),
            labels=Counter(r['label'] for r in items),groups=Counter(r['group'] for r in items))
        print(split, len(items), audit['splits'][split]['labels'])
    (DATA/'audit.json').write_bytes((json.dumps(audit,ensure_ascii=False,indent=2)+'\n').encode('utf8'))

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--archive',type=Path,default=ROOT.parents[1])
    build(ap.parse_args().archive.resolve())
