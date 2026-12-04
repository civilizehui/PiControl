"""Repeatable pressure/soak runner; creates its own isolated subprocess only."""
import argparse,signal,collections,concurrent.futures,http.client,json,os,socket,statistics,subprocess,sys,tempfile,threading,time
from pathlib import Path
import psutil
ROOT=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser();p.add_argument('--root',default=str(ROOT));p.add_argument('--output',required=True);p.add_argument('--soak',type=int,default=60);p.add_argument('--slow-log-ms',type=float,default=0);p.add_argument('--profile',action='store_true');p.add_argument('--model',action='store_true');args=p.parse_args()
cancelled=threading.Event()
signal.signal(signal.SIGINT,lambda *a:cancelled.set())
signal.signal(signal.SIGTERM,lambda *a:cancelled.set())
report={'root':args.root,'robots':16,'actions_per_robot':60,'camera_payload_bytes':122884,'camera_source_fps':30,'real_robot_commands':0,'slow_log_ms':args.slow_log_ms,'phases':[]};seq=0;seq_lock=threading.Lock()
def percentile(v,p):return round(sorted(v)[min(len(v)-1,int(len(v)*p))],2) if v else None
def summarize(rows):
 times=[r[1] for r in rows];return {'requests':len(rows),'codes':dict(collections.Counter(str(r[0]) for r in rows)),'p50_ms':percentile(times,.5),'p95_ms':percentile(times,.95),'p99_ms':percentile(times,.99),'max_ms':max(times) if times else None}
with tempfile.TemporaryDirectory(prefix='pi-load-driver-') as directory:
 ready=Path(directory)/'ready.json';log=open(Path(args.output).with_suffix('.server.log'),'w')
 proc=subprocess.Popen([sys.executable,str(ROOT/'scripts/stress_service.py'),'--root',args.root,'--ready',str(ready),'--slow-log-ms',str(args.slow_log_ms)]+(['--profile',str(Path(args.output).with_suffix('.memory.json'))] if args.profile else []),stdout=log,stderr=log)
 try:
  for _ in range(200):
   if ready.exists():break
   assert proc.poll() is None,'test service failed';time.sleep(.05)
  info=json.loads(ready.read_text());port=info['port'];server=psutil.Process(proc.pid)
  resources=[];monitor_stop=threading.Event()
  def sample():
   while not monitor_stop.wait(.25):
    try:resources.append(dict(at=time.monotonic(),rss_mb=round(server.memory_info().rss/1048576,2),threads=server.num_threads(),fds=server.num_fds(),cpu_s=sum(server.cpu_times()[:2])))
    except psutil.Error:return
  threading.Thread(target=sample,daemon=True).start()
  def request(path,body=None):
   start=time.perf_counter();c=http.client.HTTPConnection('127.0.0.1',info.get('control_port',port) if '/keyboard/' in path else port,timeout=5)
   try:
    c.request('POST' if body is not None else 'GET',path,json.dumps(body).encode() if body is not None else None,{'X-Pi-Token':'isolated-test-token','Content-Type':'application/json'})
    r=c.getresponse();data=r.read();return r.status,round((time.perf_counter()-start)*1000,3),data
   except Exception as e:return type(e).__name__,round((time.perf_counter()-start)*1000,3),b''
   finally:c.close()
  def keyboard():
   global seq
   with seq_lock:seq+=1;n=seq
   return request('/api/robots/sim0/keyboard/input',{'id':info['keyboard_id'],'seq':n,'sent_at':time.time(),'axes':{}})
  def load(name,workers,seconds,mixed=False,interval=0):
   if cancelled.is_set():raise KeyboardInterrupt('isolated stress cancelled')
   print('starting '+name,flush=True)
   end=time.monotonic()+seconds;rows=[];controls=[];lock=threading.Lock()
   def worker(i):
    j=0
    while time.monotonic()<end and not cancelled.is_set():
     if mixed and i%4==0:r=request('/api/robots/sim1/camera/frame?id=sim-camera&after=0')
     elif mixed and i%4==1:r=request('/api/state')
     else:r=request('/api/live?logs_after=999999')
     with lock:rows.append(r[:2])
     j+=1
     if interval:time.sleep(interval)
   def control():
    while time.monotonic()<end and not cancelled.is_set():
     controls.append(keyboard()[:2]);time.sleep(.15)
   before=server.cpu_times();start=time.monotonic()
   with concurrent.futures.ThreadPoolExecutor(max_workers=workers+1) as pool:
    futures=[pool.submit(worker,i) for i in range(workers)]+[pool.submit(control)]
    for f in futures:f.result()
   if cancelled.is_set():raise KeyboardInterrupt('isolated stress cancelled')
   elapsed=time.monotonic()-start;after=server.cpu_times()
   report['phases'].append(dict(name=name,workers=workers,seconds=round(elapsed,2),throughput=round(len(rows)/elapsed,2),http=summarize(rows),keyboard=summarize(controls),cpu_core_pct=round(((after.user+after.system)-(before.user+before.system))/elapsed*100,1)))
  load('steady-browser-like',8,12,True,.15)
  for workers in [8,32,64]:load('burst-'+str(workers),workers,10)
  load('mixed-camera-full-state',32,15,True)
  if args.model:
   request('/api/assistant/prepare',{})
   for _ in range(120):
    if cancelled.is_set():raise KeyboardInterrupt('isolated stress cancelled')
    status=request('/api/assistant/status')
    if status[0]==200 and json.loads(status[2]).get('ready'):break
    time.sleep(.5)
   model=[]
   def ask():
    for _ in range(8):
     if cancelled.is_set():break
     model.append(request('/api/assistant/ask',{'question':'音乐上传后怎么播放？'})[:2])
   t=threading.Thread(target=ask);t.start();load('real-model-with-controls',16,25,True,.05);t.join(45)
   report['model_requests']=summarize(model)
  # Partial-body clients hold sockets without sending the declared body.
  sockets=[]
  for _ in range(80):
   try:
    s=socket.create_connection(('127.0.0.1',port),timeout=.3);s.sendall(f'POST /api/sequences/save HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Pi-Token: isolated-test-token\r\nContent-Length: 1024\r\n\r\n'.encode());sockets.append(s)
   except OSError:pass
  time.sleep(1);held=dict(threads=server.num_threads(),fds=server.num_fds(),rss_mb=round(server.memory_info().rss/1048576,2));control=keyboard()
  time.sleep(6);expired=dict(threads=server.num_threads(),fds=server.num_fds());recovered=keyboard()
  for s in sockets:s.close()
  report['slow_clients']={'opened':len(sockets),'held':held,'after_6s':expired,'during_keyboard':list(control[:2]),'after_keyboard':list(recovered[:2])}
  load('soak',12,args.soak,True,.1)
  time.sleep(10);report['stop_request']=list(request('/api/robots/sim0/keyboard/stop',{'id':info['keyboard_id']})[:2]);monitor_stop.set();report['resources']=resources
  report['resources_summary']={'peak_rss_mb':max(x['rss_mb'] for x in resources),'peak_threads':max(x['threads'] for x in resources),'peak_fds':max(x['fds'] for x in resources),'first':resources[0],'last':resources[-1]}
 finally:
  children=psutil.Process(proc.pid).children(recursive=True) if proc.poll() is None else []
  proc.terminate()
  try:proc.wait(timeout=8)
  except subprocess.TimeoutExpired:proc.kill();proc.wait()
  for child in children:
   try:child.terminate()
   except psutil.Error:pass
  log.close()
Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps({k:v for k,v in report.items() if k!='resources'},ensure_ascii=False,indent=2))
