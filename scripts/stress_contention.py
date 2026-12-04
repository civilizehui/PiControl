"""Slow-disk and concurrent inference contention; isolated subprocess only."""
import argparse,concurrent.futures,http.client,json,os,statistics,subprocess,sys,tempfile,threading,time
from pathlib import Path
import psutil
ROOT=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--output',required=True);a=p.parse_args()
report={}
def summary(rows):
 from collections import Counter
 times=sorted(r[1] for r in rows)
 return {'requests':len(rows),'codes':dict(Counter(str(r[0]) for r in rows)),'p95_ms':times[min(len(times)-1,int(len(times)*.95))],'max_ms':max(times)}
with tempfile.TemporaryDirectory() as d:
 ready=Path(d)/'ready';log=open(Path(a.output).with_suffix('.log'),'w')
 proc=subprocess.Popen([sys.executable,str(ROOT/'scripts/stress_service.py'),'--root',a.root,'--ready',str(ready),'--slow-log-ms','20'],stdout=log,stderr=log)
 try:
  for _ in range(200):
   if ready.exists():break
   assert proc.poll() is None;time.sleep(.05)
  meta=json.loads(ready.read_text());port=meta['port'];seq=0
  def req(path,body=None):
   start=time.perf_counter();c=http.client.HTTPConnection('127.0.0.1',port,timeout=75)
   try:
    c.request('POST' if body is not None else 'GET',path,json.dumps(body).encode() if body is not None else None,{'X-Pi-Token':'isolated-test-token','Content-Type':'application/json'})
    r=c.getresponse();raw=r.read();return r.status,round((time.perf_counter()-start)*1000,3),raw
   finally:c.close()
  def key():
   global seq
   seq+=1;return req('/api/robots/sim0/keyboard/input',dict(id=meta['keyboard_id'],seq=seq,sent_at=time.time(),axes={}))
  states=[];controls=[];end=time.monotonic()+10
  def poll():
   while time.monotonic()<end:states.append(req('/api/live')[:2]);time.sleep(.01)
  t=threading.Thread(target=poll);t.start()
  while time.monotonic()<end:controls.append(key()[:2]);time.sleep(.15)
  t.join();report['slow_disk_20ms']={'state':summary(states),'keyboard':summary(controls)}
  req('/api/assistant/prepare',{})
  for _ in range(120):
   r=req('/api/assistant/status')
   if json.loads(r[2]).get('ready'):break
   time.sleep(.5)
  barrier=threading.Barrier(8)
  def ask(i):barrier.wait();return req('/api/assistant/ask',{'question':'音乐上传后怎么播放？'})[:2]
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
   pending=[pool.submit(ask,i) for i in range(8)];controls=[]
   while not all(f.done() for f in pending):controls.append(key()[:2]);time.sleep(.15)
   report['concurrent_model']={'answers':summary([f.result() for f in pending]),'keyboard':summary(controls)}
  parent=psutil.Process(proc.pid);report['memory_mb']={'panel':round(parent.memory_info().rss/1048576,2),'model_children':round(sum(c.memory_info().rss for c in parent.children())/1048576,2)}
 finally:
  proc.terminate()
  try:proc.wait(8)
  except subprocess.TimeoutExpired:proc.kill();proc.wait()
  log.close()
Path(a.output).write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
