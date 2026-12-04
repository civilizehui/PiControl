"""Repeated slow-header/body saturation with real input code and simulated sink."""
import argparse,collections,concurrent.futures,http.client,json,socket,subprocess,sys,tempfile,threading,time
from pathlib import Path
import psutil
root=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser();p.add_argument('--seconds',type=int,default=180);p.add_argument('--output',required=True);a=p.parse_args()
def stats(rows):
 t=sorted(x[1] for x in rows)
 return dict(count=len(t),codes=dict(collections.Counter(str(x[0]) for x in rows)),p95_ms=t[int(len(t)*.95)] if t else None,p99_ms=t[int(len(t)*.99)] if t else None,max_ms=max(t,default=0))
with tempfile.TemporaryDirectory(prefix='pi-control-stress-') as directory:
 ready=Path(directory)/'ready.json'
 log=open(Path(a.output).with_suffix('.server.log'),'w')
 proc=subprocess.Popen([sys.executable,str(root/'scripts/stress_service.py'),'--root',str(root),'--ready',str(ready)],stdout=log,stderr=log)
 try:
  for _ in range(200):
   if ready.exists():break
   assert proc.poll() is None;time.sleep(.05)
  info=json.loads(ready.read_text());service=psutil.Process(proc.pid);start=time.monotonic();end=start+a.seconds
  stop=threading.Event();control=[];main=[];resources=[];wave_count=0
  def request(path,body=None,lane=False,method=None,extra=None):
   c=http.client.HTTPConnection('127.0.0.1',info['control_port'] if lane else info['port'],timeout=2);t=time.perf_counter()
   try:
    c.request(method or ('POST' if body is not None else 'GET'),path,json.dumps(body) if body is not None else None,{'X-Pi-Token':'isolated-test-token','Origin':f"http://127.0.0.1:{info['port']}",**(extra or {})});r=c.getresponse();r.read();return [r.status,round((time.perf_counter()-t)*1000,3)]
   except Exception as e:return [type(e).__name__,round((time.perf_counter()-t)*1000,3)]
   finally:c.close()
  def flood():
   global wave_count
   while not stop.is_set():
    sockets=[];wave_count+=1
    try:
     for i in range(80):
      s=socket.create_connection(('127.0.0.1',info['port']),timeout=.5);sockets.append(s)
      s.sendall(b'GET /api/state HTTP/1.1\r\n' if i%2 else f"POST /api/sequences/save HTTP/1.1\r\nHost: 127.0.0.1:{info['port']}\r\nX-Pi-Token: isolated-test-token\r\nContent-Length: 1024\r\n\r\n".encode())
     stop.wait(4)
    finally:
     for s in sockets:s.close()
  def normal():
   while not stop.wait(.15):main.append(request('/api/live'))
  def monitor():
   while not stop.wait(1):resources.append(dict(seconds=round(time.monotonic()-start,2),rss_mb=service.memory_info().rss/1048576,threads=service.num_threads(),fds=service.num_fds()))
  with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
   futures=[pool.submit(flood),pool.submit(normal),pool.submit(monitor)];seq=0
   while time.monotonic()<end:
    seq+=1
    control.append(request('/api/robots/sim0/keyboard/input',dict(id=info['keyboard_id'],seq=seq,axes={},sent_at=time.time()),True))
    time.sleep(.15)
   stop_result=request('/api/robots/sim0/keyboard/stop',{'id':info['keyboard_id']},True)
   stop.set()
   for f in futures:f.result()
  time.sleep(2)
  report=dict(seconds=round(time.monotonic()-start,2),slow_connections_per_wave=80,waves=wave_count,keyboard=stats(control),main=stats(main),stop=stop_result,resources=resources,idle=dict(rss_mb=service.memory_info().rss/1048576,threads=service.num_threads(),fds=service.num_fds()),real_robot_commands=0)
  Path(a.output).write_text(json.dumps(report,indent=2));print(json.dumps({k:v for k,v in report.items() if k!='resources'},indent=2))
 finally:
  proc.terminate()
  try:proc.wait(8)
  except subprocess.TimeoutExpired:proc.kill();proc.wait()
  log.close()
