"""Before/after reference-retention experiment; fake connections, no SSH."""
import argparse,gc,importlib.util,json,sys,tempfile,time,tracemalloc,weakref
from pathlib import Path
import psutil
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from panel.model import Store,validate_robot
from panel.keyboard import KeyboardSession
p=argparse.ArgumentParser();p.add_argument('--before',action='store_true');p.add_argument('--baseline',type=Path);p.add_argument('--rounds',type=int,default=1000);p.add_argument('--output',required=True);a=p.parse_args()
if a.before:
 if not a.baseline or not a.baseline.is_file():p.error('旧候选源码已清理；复跑旧版对照请提供 --baseline /path/to/panel_app.py')
 spec=importlib.util.spec_from_file_location('panel.app_retention_before',a.baseline);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
else:
 import panel.app as module
class Session:
 def __init__(self,profile,log):self.profile=profile;self.payload=bytearray(128*1024);self.closed=False
 def connect(self,**kw):pass
 def close(self):self.closed=True
module.Session=Session
process=psutil.Process();tracemalloc.start(1);rows=[];refs=[];start=time.monotonic()
with tempfile.TemporaryDirectory(prefix='pi-reference-retention-') as directory:
 app=module.App(Store(directory));app.store.robots=[]
 for i in range(a.rounds):
  identifier='retention'+str(i);profile=validate_robot({'id':identifier,'host':'192.0.2.1'})
  app.store.robots.append(profile);app.connect(identifier,{})
  session=app.sessions[identifier];key=KeyboardSession(session,app.log);key.done.set();app.keyboards[identifier]=key
  refs.append(weakref.ref(session));app.disconnect(identifier);app.store.robots=[]
  del session,key
  if (i+1)%100==0:
   gc.collect();live,peak=tracemalloc.get_traced_memory()
   rows.append(dict(rounds=i+1,rss_mb=process.memory_info().rss/2**20,live_python_mb=live/2**20,retained_sessions=sum(r() is not None for r in refs),keyboards=len(app.keyboards),sessions=len(app.sessions),threads=process.num_threads(),fds=process.num_fds()))
 app.close()
report=dict(before=a.before,rounds=a.rounds,seconds=time.monotonic()-start,synthetic_payload_per_session_bytes=128*1024,real_robot_connections=0,samples=rows)
Path(a.output).write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
