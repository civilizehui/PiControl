"""Connection storms against fake SSH constructors; no network operations."""
import concurrent.futures,json,sys,tempfile,threading,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from panel.app import App
from panel.model import Store
class Session:
 created=closed=0
 def __init__(self,*a):type(self).created+=1
 def connect(self,**kw):time.sleep(.03)
 def close(self):type(self).closed+=1
results=[]
with tempfile.TemporaryDirectory() as d:
 app=App(Store(d))
 with patch('panel.app.Session',Session):
  for wave in range(30):
   barrier=threading.Barrier(16)
   def connect(i):
    barrier.wait()
    try:app.connect('robot139',{});return 'connected'
    except ValueError:return 'busy'
   with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:results.extend(pool.map(connect,range(16)))
  remaining=len(app.sessions);app.close()
report={'attempts':len(results),'connected':results.count('connected'),'busy':results.count('busy'),'sessions_before_shutdown':remaining,'constructed':Session.created,'closed':Session.closed,'locks_released':not app.control_operations}
assert report==dict(attempts=480,connected=30,busy=450,sessions_before_shutdown=1,constructed=30,closed=30,locks_released=True),report
(ROOT/'docs/stress-0.7.0/connection-storm.json').write_text(json.dumps(report,indent=2));print(report)
