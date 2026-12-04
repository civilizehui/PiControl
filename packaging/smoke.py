"""Artifact smoke test; uses isolated data, never connects to or moves a robot."""
import argparse,http.client,json,os,subprocess,sys,time
from pathlib import Path
for output in (sys.stdout,sys.stderr):
    if hasattr(output,'reconfigure'):output.reconfigure(encoding='utf-8',errors='replace')
p=argparse.ArgumentParser();p.add_argument('executable');p.add_argument('--port',type=int,default=18875);p.add_argument('--data',required=True);p.add_argument('--output',required=True);p.add_argument('--version',default='0.7.0');args=p.parse_args()
results=[]
data=Path(args.data).resolve();data.mkdir(parents=True,exist_ok=True)
command=[args.executable,'--no-browser','--port',str(args.port),'--data-dir',str(data)]
def request(path,body=None,headers=None):
 c=http.client.HTTPConnection('127.0.0.1',args.port,timeout=5)
 try:
  c.request('POST' if body is not None else 'GET',path,body=body,headers=headers or {})
  response=c.getresponse();return response.status,dict(response.getheaders()),response.read()
 finally:c.close()
def get(path):
 code,headers,body=request(path);assert code==200,(path,code,body);return json.loads(body)
def launch():
 result=subprocess.run(command,capture_output=True,text=True,timeout=45)
 assert result.returncode==0,(result.returncode,result.stdout,result.stderr)
def post(path,value,token):return request(path,json.dumps(value).encode(),{'X-Pi-Token':token,'Content-Type':'application/json'})
def stop(token):
 assert post('/api/service/stop',{},token)[0]==200
 for _ in range(50):
  try:request('/api/bootstrap')
  except ConnectionRefusedError:return
  except (OSError,http.client.HTTPException):pass
  time.sleep(.1)
 raise AssertionError('Service did not stop')
try:
 start=time.perf_counter();launch();startup=time.perf_counter()-start
 boot=get('/api/bootstrap');token=boot['csrf'];assert boot['app']=='pi-control' and boot['version']==args.version
 state=get('/api/state');assert not state['robots'] and not state['tasks'];first=state['boot_id'];results.append('Fresh install: no robot connections/tasks, UTF-8 data path')
 launch();assert get('/api/state')['boot_id']==first;results.append('Repeated launch reuses the same server')
 for asset in ['/','/app.js','/library.js','/bindings.js','/keyboard.js','/camera.js','/assistant.js','/assistant.css','/development.js','/development.css','/guide/knowledge.json','/guide/robot-basics.html','/guide/robot-basics.en.html','/preferences.js','/deployments.js','/discovery.js','/style.css','/translations.json','/guide/manual.html','/guide/manual.en.html','/guide/operation-guide.zip','/guide/images/camera-settings.png','/guide/images/overview.jpg','/guide/images/bindings.jpg','/guide/images/bindings-batch.jpg','/guide/images/bindings-review.jpg']:
  code,headers,body=request(asset);assert code==200 and body,asset
  assert request(asset,headers={'If-None-Match':headers['ETag']})[0]==304
 results.append('All entry assets and offline documentation available; conditional requests return 304')
 assert request('/api/state',headers={'Origin':'https://example.com'})[0]==403
 assert request('/api/robots',b'{}')[0]==403
 results.append('Foreign origin and missing CSRF token rejected')
 assert post('/api/development/status',{},token)[0]==200
 assert request('/api/development/status',b'{}')[0]==403
 results.append('Development API loads lazily and requires the page token')
 networks=get('/api/discovery/networks');assert isinstance(networks['networks'],list);results.append('Platform network-interface API loads')
 code,_,_=post('/api/robots',{'id':'smoke-only','host':'192.168.254.254'},token);assert code==200
 assert post('/api/tasks/run',{'targets':['smoke-only'],'steps':[{'kind':'stand'}],'site_ready':True},token)[0]==400
 assert not get('/api/state')['tasks'];results.append('Disconnected robot motion blocked without starting a task')
 seq={'id':'smoke-sequence','name':'中文验收 sequence','steps':[{'kind':'wait','seconds':1}]}
 assert post('/api/sequences/save',seq,token)[0]==200
 stop(token);launch();boot=get('/api/bootstrap');token=boot['csrf'];state=get('/api/state')
 assert any(s['name']==seq['name'] for s in state['sequences']);assert not state['robots'][0]['connection']['ssh'];results.append('Restart preserves Chinese user data and does not reconnect')
 assert post('/api/robots/smoke-only/remove',{},token)[0]==200
 stop(token);results.append('Controlled shutdown releases the port')
 report={'platform':sys.platform,'version':boot['version'],'startup_seconds':round(startup,3),'passed':results,'network_count':len(networks['networks'])}
 Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False,indent=2))
except BaseException:
 try:stop(get('/api/bootstrap')['csrf'])
 except Exception:pass
 raise
