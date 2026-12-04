"""End-to-end installed offline model check. No robot connections or motion."""
import argparse,concurrent.futures,json,http.client,subprocess,sys,time
from pathlib import Path
for output in (sys.stdout,sys.stderr):
 if hasattr(output,'reconfigure'):output.reconfigure(encoding='utf-8',errors='replace')
p=argparse.ArgumentParser();p.add_argument('executable');p.add_argument('--port',type=int,default=18876);p.add_argument('--data',required=True);p.add_argument('--output',required=True);p.add_argument('--expect-download',action='store_true');args=p.parse_args()
def request(path,body=None):
 c=http.client.HTTPConnection('127.0.0.1',args.port,timeout=90)
 try:
  headers={'Content-Type':'application/json'}
  if body is not None:headers['X-Pi-Token']=token
  c.request('POST' if body is not None else 'GET',path,body=json.dumps(body).encode() if body is not None else None,headers=headers)
  r=c.getresponse();data=json.loads(r.read());assert r.status==200,(r.status,data);return data
 finally:c.close()
subprocess.run([args.executable,'--no-browser','--port',str(args.port),'--data-dir',args.data],check=True,timeout=45)
token=request('/api/bootstrap')['csrf'];report={}
try:
 before=request('/api/state');assert not any(r['connection']['ssh'] for r in before['robots'])
 initial=request('/api/assistant/status');assert initial['installed'] != args.expect_download and not initial['ready'];report['initial']=initial
 request('/api/assistant/prepare',{})
 deadline=time.monotonic()+75
 while time.monotonic()<deadline:
  status=request('/api/assistant/status')
  if status['ready']:break
  assert status['phase']!='error',status
  time.sleep(.2)
 assert status['ready'],status
 report['ready']=status
 with concurrent.futures.ThreadPoolExecutor() as pool:
  pending=pool.submit(request,'/api/assistant/ask',{'question':'音乐上传后怎么播放？'})
  timings=[]
  while not pending.done():
   start=time.perf_counter();request('/api/live');timings.append(time.perf_counter()-start);time.sleep(.05)
  result=pending.result()
 assert result['mode']=='model',result
 assert any(s['topic']=='music' for s in result['sources']),result
 verified=request('/api/assistant/ask',{'question':'转向速度最高一档是多少？'})
 assert '0.700' in verified['answer'] and verified.get('answer_kind')=='verified',verified
 report['verified_answer']=verified
 assert len(result['sources'])==1,result
 report['answer']=result
 report['state_latency_ms']={'samples':len(timings),'maximum':round(max(timings)*1000,2),'average':round(sum(timings)/len(timings)*1000,2)}
 after=request('/api/state');assert before['tasks']==after['tasks'];assert not any(r['connection']['ssh'] for r in after['robots'])
 report['no_robot_side_effects']=True
finally:
 request('/api/service/stop',{})
Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,indent=2))
