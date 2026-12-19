"""Sequence distillation and constrained label supervision using one QLoRA."""
import argparse
import json
import math
import random
import time
from collections import Counter
from protocol import WORK,LABELS,split,unsafe_reply,normalize
from student import (OUT,DEVICE,MAX_LENGTH,load,prompt,torch,pack,codes,features,decision,
                     backbone,predict_logits,calibrate)
from peft import LoraConfig,get_peft_model
import torch.nn.functional as F

SEED=4242

def targets(rows):
    result={}
    held=json.loads((WORK/'data/audit.json').read_text(encoding='utf8'))['holdouts']
    for line in (WORK/'data/teacher.jsonl').read_text(encoding='utf8').splitlines():
        r=json.loads(line)
        idx=r['idx']
        s=r['reply']
        if r['text']!=rows[idx]['text'] or r['label']!=rows[idx]['label']:
            raise ValueError('Teacher and training input do not match')
        if not s or unsafe_reply(LABELS.index(r['label']),s): continue
        if any(w in normalize(s) for w in held): continue
        result[idx]=s
    if not result: raise ValueError('No accepted responses')
    return result

def encode(tok,rows,answers):
    data=[]
    code_ids=codes(tok).tolist()
    for i,r in enumerate(rows):
        x=prompt(tok,r)
        cls=LABELS.index(r['label'])
        tail=[]
        if i in answers:
            tail=[code_ids[cls]]+tok.encode('\n'+answers[i],add_special_tokens=False)+[tok.eos_token_id]
        if len(x)+len(tail)>MAX_LENGTH: raise ValueError(i)
        data.append((x+tail,len(x)-1,cls))
    return data

def loss(model,tok,items,allowed):
    seqs,pos,cls=zip(*items)
    ids,_=pack(tok,seqs)
    pos=torch.tensor(pos,device=DEVICE)
    h=features(model,ids)
    logits=decision(model,h,pos,allowed)
    classification=F.cross_entropy(logits,torch.tensor(cls,device=DEVICE))
    # Project only reply token positions to the full 152k vocabulary.
    weights=backbone(model).lm_head.weight
    target=ids[:,1:]
    mask=(torch.arange(target.shape[1],device=DEVICE)[None,:]>pos[:,None]) & (target!=tok.pad_token_id)
    reply_h=h[:,:-1][mask]
    if not len(reply_h):
        return classification
    z=F.linear(reply_h.to(weights.dtype),weights)
    return classification+.45*F.cross_entropy(z.float(),target[mask])

def train(args):
    rng=random.Random(SEED)
    torch.manual_seed(SEED)
    rows,dev=split('train'),split('dev')
    answers=targets(rows)
    print('Examples',len(rows),'distilled',len(answers),flush=True)
    tok,model=load()
    OUT.mkdir(parents=True,exist_ok=True)
    model.config.use_cache=True
    if args.export:
        model.save_pretrained(OUT/'nf4')
        tok.save_pretrained(OUT/'nf4')
        print('Exported NF4 backbone',flush=True)
    base=calibrate(predict_logits(model,tok,dev),dev)
    print('Base dev',base,flush=True)
    model.config.use_cache=False
    model=get_peft_model(model,LoraConfig(task_type='CAUSAL_LM',r=16,lora_alpha=32,
                target_modules=['q_proj','v_proj'],lora_dropout=0.05,bias='none'))
    if args.checkpoint:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
    model.print_trainable_parameters()
    data=encode(tok,rows,answers)
    allowed=codes(tok)
    opt=torch.optim.AdamW((p for p in model.parameters() if p.requires_grad),lr=args.lr,weight_decay=.01)
    total=math.ceil(len(data)/16)*args.epochs
    history=[]
    start=time.monotonic()
    best=math.inf
    step=0
    for epoch in range(args.epochs):
        model.train()
        rng.shuffle(data)
        for j in range(0,len(data),16):
            batch=data[j:j+16]
            step+=1
            opt.param_groups[0]['lr']=args.lr*min(1,step/10)*(.1+.9*(1+math.cos(math.pi*step/total))/2)
            opt.zero_grad(set_to_none=True)
            trace=[]
            for offset in range(0,len(batch),args.micro):
                items=batch[offset:offset+args.micro]
                with torch.autocast('cuda',dtype=torch.bfloat16):
                    value=loss(model,tok,items,allowed)
                (value*len(items)/len(batch)).backward()
                trace.append(value.detach())
            torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True)
            opt.step()
            if step<=3 or step%10==0 or step==total:
                print(f'{step}/{total} loss={torch.stack(trace).mean().item():.4f} '
                      f'elapsed={time.monotonic()-start:.1f}s peak={torch.cuda.max_memory_allocated()/2**20:.0f}MiB',flush=True)
        model.eval()
        cfg=calibrate(predict_logits(model,tok,dev),dev)
        history.append(cfg)
        print('Dev',epoch+1,cfg,flush=True)
        if cfg['dev_nll']<best:
            best=cfg['dev_nll']
            model.save_pretrained(OUT/'adapter',save_embedding_layers=False)
            meta=dict(seed=SEED,epoch=epoch+1,config=cfg,base=base,teacher_count=len(answers),
                steps=step,train_count=len(data),batch=16,micro=args.micro,lr=args.lr,
                rank=16,history=history,peak_gpu_mib=torch.cuda.max_memory_allocated()/2**20,
                seconds=time.monotonic()-start)
            (OUT/'calibration.json').write_text(json.dumps(meta,indent=2))
            (WORK/'eval').mkdir(exist_ok=True)
            (WORK/'eval/training.json').write_text(json.dumps(meta,indent=2))
    print('Saved',OUT)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--micro',type=int,choices=[1,2,4,8,16],default=4)
    ap.add_argument('--epochs',type=int,default=1)
    ap.add_argument('--lr',type=float,default=1.5e-4)
    ap.add_argument('--checkpoint',action='store_true')
    ap.add_argument('--export',action=argparse.BooleanOptionalAction,default=True)
    train(ap.parse_args())
