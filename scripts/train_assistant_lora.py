"""Small reproducible selector-only LoRA experiment. Never overwrites production GGUF."""
import argparse,json,random,sys,time,hashlib,gc
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
p=argparse.ArgumentParser();p.add_argument('--steps',type=int,default=96);p.add_argument('--probe',action='store_true');args=p.parse_args()
import torch
from transformers import AutoConfig,AutoTokenizer,Qwen3_5ForCausalLM
from safetensors.torch import load_file
from peft import LoraConfig,get_peft_model
from unittest.mock import Mock
from panel.assistant import Assistant
base=ROOT/'.build/assistant-067/base-model';out=ROOT/'.build/assistant-067/training';out.mkdir(exist_ok=True)
torch.manual_seed(6721);random.seed(6721);torch.set_num_threads(4)
tokenizer=AutoTokenizer.from_pretrained(base,local_files_only=True)
config=AutoConfig.from_pretrained(base,local_files_only=True).text_config;config._attn_implementation='sdpa'
model=Qwen3_5ForCausalLM(config)
state={k.replace('model.language_model.','model.'):v for k,v in load_file(str(base/'model.safetensors-00001-of-00001.safetensors')).items() if k.startswith('model.language_model.')}
state['lm_head.weight']=state['model.embed_tokens.weight']
model.load_state_dict(state,assign=True,strict=True);model.tie_weights();del state
model.to('cuda');model.config.use_cache=False
print('Loaded text backbone',sum(p.numel() for p in model.parameters()),torch.cuda.memory_allocated(),flush=True)
rows=[json.loads(s) for s in (out/'train.jsonl').read_text().splitlines()]
def encode(messages):
 prefix=tokenizer.apply_chat_template(messages[:-1],tokenize=True,add_generation_prompt=True,enable_thinking=False)
 if hasattr(prefix,'keys'):prefix=prefix['input_ids']
 answer=tokenizer.encode(messages[-1]['content'],add_special_tokens=False)+[tokenizer.eos_token_id]
 assert len(prefix)+len(answer)<=6000,len(prefix)+len(answer)
 return prefix,answer
encoded=[encode(r['messages']) for r in rows];print('Examples/longest',len(encoded),max(len(a)+len(b) for a,b in encoded),flush=True)
# Capture the actual app's candidate prompt; no robot state/tools are involved.
a=Assistant();a.status=Mock(return_value={'ready':True});evals=[]
for case in json.loads((ROOT/'tests/assistant_cases.json').read_text()):
 if case.get('kind')=='clarify':continue
 captured={}
 def capture(path,body):
  captured.update(body);return {'choices':[{'finish_reason':'stop','message':{'content':'{"kind":"unknown","sources":[]}'}}]}
 a._request=capture
 result=a.ask({k:v for k,v in case.items() if k in ('question','history','language')})
 if captured:
  evals.append((case,captured['messages'],[s['id'] for s in result['sources']]))
a.close()
def evaluate(label):
 model.eval();results=[]
 for case,messages,ids in evals:
  tokens=tokenizer.apply_chat_template(messages,tokenize=True,add_generation_prompt=True,enable_thinking=False)
  if hasattr(tokens,'keys'):tokens=tokens['input_ids']
  x=torch.tensor([tokens],device='cuda')
  with torch.inference_mode():
   y=model.generate(x,max_new_tokens=60,do_sample=False,use_cache=True,pad_token_id=tokenizer.eos_token_id)
  text=tokenizer.decode(y[0,len(tokens):],skip_special_tokens=True).strip()
  try:
   value=json.loads(text);selected=[ids[i-1] for i in value['sources'] if type(i)==int and 1<=i<=len(ids)]
   expected=set(case.get('expected',[]))
   passed=value.get('kind')=='unknown' if case.get('kind')=='unknown' else value.get('kind')!='unknown' and (bool(expected&set(selected)) if case.get('any') else expected<=set(selected))
  except Exception:selected=[];passed=False
  results.append({'question':case['question'],'raw':text,'selected':selected,'passed':passed})
  print(label,len(results),passed,case['question'],text[:120],flush=True)
 report={'passed':sum(r['passed'] for r in results),'total':len(results),'cases':results}
 (out/(label+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2));return report
if args.probe:
 evals=evals[:2];evaluate('probe');raise SystemExit()
before=evaluate('base-evaluation')
model=get_peft_model(model,LoraConfig(r=8,lora_alpha=16,lora_dropout=.05,bias='none',task_type='CAUSAL_LM',target_modules=['q_proj','k_proj','v_proj','o_proj','in_proj_qkv','out_proj']))
model.print_trainable_parameters();model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False});model.enable_input_require_grads();model.train()
opt=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=1e-4,weight_decay=.01)
started=time.monotonic();losses=[];random.shuffle(encoded)
for step in range(args.steps):
 opt.zero_grad()
 for micro in range(2):
  prefix,answer=encoded[(step*2+micro)%len(encoded)]
  x=torch.tensor([prefix+answer],device='cuda')
  logits=model(input_ids=x,use_cache=False,logits_to_keep=len(answer)+1).logits[:,:-1].float()
  loss=torch.nn.functional.cross_entropy(logits.reshape(-1,logits.shape[-1]),torch.tensor(answer,device='cuda'))/2
  loss.backward();losses.append(float(loss.detach())*2)
 torch.nn.utils.clip_grad_norm_(model.parameters(),1.)
 opt.step()
 if step%8==0:print('train',step,round(sum(losses[-16:])/len(losses[-16:]),4),'seconds',round(time.monotonic()-started),'vram_mb',round(torch.cuda.max_memory_allocated()/1024**2),flush=True)
model.save_pretrained(out/'adapter');tokenizer.save_pretrained(out/'adapter')
model.gradient_checkpointing_disable();after=evaluate('adapter-evaluation')
summary={'base':before['passed'],'adapter':after['passed'],'total':after['total'],'steps':args.steps,'examples':len(rows),'seconds':round(time.monotonic()-started),'max_vram_mb':round(torch.cuda.max_memory_allocated()/1024**2),'trainable_parameters':sum(p.numel() for p in model.parameters() if p.requires_grad),'loss_first16':sum(losses[:16])/16,'loss_last16':sum(losses[-16:])/16,'promoted':False,'base_sha':json.loads((ROOT/'docs/update-0.6.7/qwen-source.json').read_text())['sha']}
(out/'experiment.json').write_text(json.dumps(summary,indent=2));print(summary,flush=True)
if after['passed']>before['passed']:
 merged=model.merge_and_unload();merged.save_pretrained(out/'merged');tokenizer.save_pretrained(out/'merged');print('Saved candidate merged model, not promoted',flush=True)
