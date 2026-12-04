"""Isolated real HTTP/App/Camera/Keyboard code with in-memory robot transport.
No SSH/network scan/robot hardware calls. Real model inference is optional.
"""
import argparse,json,sys,tempfile,threading,time,io
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--ready',required=True);p.add_argument('--robots',type=int,default=16);p.add_argument('--slow-log-ms',type=float,default=0);p.add_argument('--profile',default='');p.add_argument('--ui',action='store_true');args=p.parse_args()
sys.path.insert(0,args.root)
from panel.app import App
from panel.model import Store,validate_robot
from panel.camera import Camera
from panel.keyboard import KeyboardSession
from server import Handler
import server as server_module
from http.server import ThreadingHTTPServer

class Sink:
    def write(self,value):pass
    def flush(self):pass
    def shutdown_write(self):pass
    def close(self):pass
    @property
    def channel(self):return self

class SimRobot:
    def __init__(self,i):
        self.profile=validate_robot({'id':'sim'+str(i),'host':'192.0.2.'+str(i+1),'robot_id':'sim'+str(i)})
        self.metadata={'keyboard':{'enabled':True},'inventory':{'actions':[dict(id='action'+str(j),label='模拟动作'+str(j),bound=True,missing=False,kind='policy',files=[]) for j in range(60)]}}
        self.camera=Camera(self);self.camera.id='sim-camera';self.camera.stdin=Sink();self.camera.channel=Sink()
        self.live={'fsm':5,'pose':'stand','agent_alive':True,'control':{'owner':'agent'},'controller':{'name':'running'},'telemetry':{k:{'age':.01,'value':v} for k,v in {'fsm':5,'battery':85,'voltage':24,'bms':{'board_c':25,'cell_c':25},'tilt':0,'joints':{'L_calf':[0,0],'R_calf':[0,0]}}.items()}}
    def status(self,include_metadata=True):
        d=dict(ssh=True,fresh=True,age=.01,status=self.live,metadata_revision='1')
        if include_metadata:d['metadata']=self.metadata
        return d
    def require_fresh(self):return self.live
    def close(self):self.camera.stop()

# Optional controlled slow-disk injection, only the isolated events file.
original_open=Path.open
class SlowFile:
    def __init__(self,stream):self.stream=stream
    def __enter__(self):return self
    def __exit__(self,*a):return self.stream.__exit__(*a)
    def write(self,value):time.sleep(args.slow_log_ms/1000);return self.stream.write(value)
    def __getattr__(self,key):return getattr(self.stream,key)
def slow_open(path,*a,**kw):
    f=original_open(path,*a,**kw)
    return SlowFile(f) if path.name=='events.jsonl' and args.slow_log_ms else f
if args.slow_log_ms:Path.open=slow_open
if args.profile:
 import tracemalloc
 tracemalloc.start(1)

with tempfile.TemporaryDirectory(prefix='pi-stress-') as directory:
 from panel.assistant import model_directory, MODEL_FILE
 source_model=model_directory()/MODEL_FILE
 model_cache=Path(directory)/'models';model_cache.mkdir()
 if source_model.is_file():(model_cache/MODEL_FILE).symlink_to(source_model)
 __import__('os').environ['PI_PANEL_MODEL_DIR']=str(model_cache)
 app=App(Store(directory));app.store.robots=[]
 for i in range(args.robots):
  s=SimRobot(i);app.store.robots.append(s.profile);app.sessions[s.profile['id']]=s
 key=KeyboardSession(app.sessions['sim0'],app.log);key.active=not args.ui;key.stdin=Sink();key.done.set();app.keyboards['sim0']=key
 if args.ui:
  def simulated_start(identifier, body):
   if identifier!='sim0' or not body.get('site_ready'):raise ValueError('仅模拟机器人 sim0 可启用')
   key.active=True;return key.status()
  app.start_keyboard=simulated_start
 app.tasks={str(i):dict(id=str(i),robot='sim0',state='completed',created=i,events=[{'text':'test event '*10}]*40) for i in range(100)}
 stop=threading.Event()
 def producer():
  jpeg=b'\xff\xd8'+bytes(120*1024)+b'\xff\xd9';lastlog=0
  while not stop.wait(1/30):
   for s in app.sessions.values():
    c=s.camera
    with c.lock:c.jpeg=jpeg;c.stamp=time.monotonic();c.sequence+=1;c.dimensions=(1280,720);c.changed.notify_all()
 def logger():
  while not stop.wait(.02):app.log('info','synthetic telemetry '+('sample '*10),'sim0')
 threading.Thread(target=producer,daemon=True).start();threading.Thread(target=logger,daemon=True).start()
 # Exercise actual handlers, only /api/.../keyboard/input ever targets the dummy sink.
 cls=getattr(server_module,'PanelHTTPServer',ThreadingHTTPServer)
 http=cls(('127.0.0.1',0),Handler);http.app=app;http.csrf='isolated-test-token'
 if hasattr(http,'start_control'):http.start_control()
 if args.profile:
  from scripts.stress_memory import MemoryRecorder
  memory=MemoryRecorder(app,Path(args.profile));memory.start()
 __import__('signal').signal(__import__('signal').SIGTERM, lambda *a: threading.Thread(target=http.shutdown,daemon=True).start())
 Path(args.ready).write_text(json.dumps(dict(port=http.server_port,pid=__import__('os').getpid(),keyboard_id=key.id,control_port=http.control.server_port if getattr(http,'control',None) else http.server_port)))
 try:http.serve_forever()
 finally:
  stop.set();http.server_close()
  if args.profile:memory.finish()
  app.close()
