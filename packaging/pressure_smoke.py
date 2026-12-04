"""Real release binary: busy normal channel, separate keyboard route, no robots."""
import argparse,http.client,json,socket,subprocess,time
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('executable');p.add_argument('--data',required=True);p.add_argument('--output',required=True);p.add_argument('--port',type=int,default=18879);a=p.parse_args()
token='';control_port=None
origin=f'http://127.0.0.1:{a.port}'
def request(path,body=None,control=False,method=None,extra=None):
 c=http.client.HTTPConnection('127.0.0.1',control_port if control else a.port,timeout=5)
 try:
  c.request(method or ('POST' if body is not None else 'GET'),path,body,{'X-Pi-Token':token,'Content-Type':'application/json','Origin':origin,**(extra or {})})
  r=c.getresponse();return r.status,r.read(),dict(r.headers)
 finally:c.close()
subprocess.run([a.executable,'--no-browser','--port',str(a.port),'--data-dir',a.data],check=True,timeout=45)
boot=json.loads(request('/api/bootstrap')[1]);token=boot['csrf'];control_port=int(boot['control_origin'].rsplit(':',1)[1]);sockets=[];phases=[]
try:
 before=json.loads(request('/api/state')[1]);assert before['robots']==[]
 for kind in ['partial-body','partial-header']:
  for _ in range(80):
   s=socket.create_connection(('127.0.0.1',a.port),timeout=2);sockets.append(s)
   s.sendall(b'POST /api/sequences/save HTTP/1.1\r\n' if kind=='partial-header' else f'POST /api/sequences/save HTTP/1.1\r\nHost: 127.0.0.1:{a.port}\r\nX-Pi-Token: {token}\r\nContent-Length: 1024\r\n\r\n'.encode())
  time.sleep(.15)
  try:saturated=request('/api/bootstrap')[0]
  except ConnectionResetError:saturated='connection_reset'
  # WinSock may reset an overloaded socket closed before its request is read.
  # Only the normal lane may reject here; control input/stop must still respond.
  assert saturated in (503, 'connection_reset'),saturated
  timings=[]
  for _ in range(10):
   start=time.perf_counter();code,body,headers=request('/api/robots/none/keyboard/input',b'{}',True)
   timings.append((time.perf_counter()-start)*1000)
   assert code==400 and '请先启用键盘控制' in body.decode(),(code,body)
   assert headers['Access-Control-Allow-Origin']==origin
  stop=request('/api/robots/none/keyboard/stop',b'{}',True);assert stop[0]==200
  cors=request('/api/robots/none/keyboard/input',control=True,method='OPTIONS',extra={'Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'content-type,x-pi-token'});assert cors[0]==204
  assert request('/api/assistant/ask',b'{}',True)[0]==404
  time.sleep(5.5);recovered=request('/api/bootstrap')[0];assert recovered==200,recovered
  phases.append(dict(kind=kind,clients=80,main_status=saturated,control_input_expected_400=10,control_stop_status=stop[0],max_control_ms=round(max(timings),2),recovered_status=recovered))
  for s in sockets:s.close()
  sockets=[]
 after=json.loads(request('/api/state')[1]);assert before['tasks']==after['tasks'];assert before['sequences']==after['sequences']
finally:
 for s in sockets:s.close()
 request('/api/service/stop',b'{}')
for _ in range(50):
 try:
  with socket.create_connection(('127.0.0.1',control_port),timeout=.1):pass
 except OSError:break
 time.sleep(.1)
else:raise AssertionError('control listener not closed')
report={'phases':phases,'control_cors_and_allowlist':True,'control_listener_closed':True,'no_data_mutations':True,'robot_connections':0}
Path(a.output).write_text(json.dumps(report,indent=2));print(json.dumps(report))
