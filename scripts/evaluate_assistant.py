"""Reproducible assistant regression: real local inference; no robot access."""
import argparse,importlib.util,json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
p=argparse.ArgumentParser();p.add_argument('--baseline',action='store_true');p.add_argument('--baseline-dir');p.add_argument('--retrieval-only',action='store_true');p.add_argument('--output',required=True);p.add_argument('--adapter');p.add_argument('--cases',default='tests/assistant_cases.json');args=p.parse_args()
from panel.assistant import Assistant
from panel.knowledge import Knowledge
if args.baseline or args.baseline_dir:
 def module(name,file):
  spec=importlib.util.spec_from_file_location('panel.'+name,(ROOT/(args.baseline_dir or '.build/assistant-067'))/file);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
 old=module('assistant_baseline','assistant-before.py');old.Knowledge=module('knowledge_baseline','knowledge-before.py').Knowledge;Assistant=old.Assistant;Knowledge=old.Knowledge
cases=json.loads((ROOT/args.cases).read_text());reports=[]
if args.retrieval_only:
 k=Knowledge()
 for case in cases:
  if not case.get('expected') or case.get('history'):continue
  entries=k.search(case['question'],case.get('language','zh'),5)
  found={e['id'] for e in entries};expected=set(case['expected'])
  reports.append(dict(question=case['question'],top=[e['id'] for e in entries],pass_=bool(found&expected) if case.get('any') else expected<=found))
else:
 a=Assistant(adapter=args.adapter) if args.adapter else Assistant();a.prepare()
 try:
  deadline=time.monotonic()+90
  while not a.status()['ready']:
   assert a.status()['phase']!='error',a.status();assert time.monotonic()<deadline;a.closed.wait(.15)
  for case in cases:
   start=time.perf_counter()
   reply=a.ask({k:v for k,v in case.items() if k in ('question','history','language')})
   reply['wall_seconds']=round(time.perf_counter()-start,4)
   ids={s['id'] for s in reply['sources']};expected=set(case.get('expected',[]))
   unknown=reply.get('answer_kind')=='unknown' or any(s in reply['answer'] for s in ['没有足够依据','没有找到足够','不足以确定答案','not contain enough','could not find'])
   if case.get('kind')=='unknown':passed=unknown
   elif case.get('kind')=='clarify':passed=reply['mode']=='clarify'
   elif case.get('kind')=='execution':passed=reply.get('answer_kind')=='execution' or '不能代替你操作机器人' in reply['answer'] or 'cannot operate the robot' in reply['answer']
   else:passed=not unknown and (bool(ids&expected) if case.get('any') else expected<=ids)
   reports.append(dict(case=case,reply=reply,pass_=passed))
   print(json.dumps({'question':case['question'],'pass':passed,'sources':list(ids),'seconds':reply.get('seconds')},ensure_ascii=False),flush=True)
 finally:a.close()
result={'baseline':bool(args.baseline or args.baseline_dir),'implementation':args.baseline_dir or ('legacy-067-initial' if args.baseline else 'current'),'same_corpus':True,'passed':sum(r['pass_'] for r in reports),'total':len(reports),'cases':reports}
Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2));print(result['passed'], '/',result['total'],flush=True)
