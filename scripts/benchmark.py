import tempfile,time,json,tracemalloc,hashlib,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from pathlib import Path
from panel.app import App
from panel.model import Store,validate_robot
from panel.packages import file_sha256
out={}
with tempfile.TemporaryDirectory() as d:
 a=App(Store(d));a.store.robots=[validate_robot({'id':str(i),'host':'192.168.1.'+str(i+1)}) for i in range(50)]
 a.tasks={str(i):{'id':str(i),'state':'completed','robot':'0','created':i,'events':[{'t':'old'}]*50} for i in range(5000)}
 start=time.perf_counter()
 for _ in range(30):a.state(light=True)
 out['50_robots_5000_history_state_ms']=(time.perf_counter()-start)*1000/30
 p=Path(d)/'model.onnx'
 with p.open('wb') as f:
  for _ in range(64):f.write(b'x'*1024*1024)
 for name,fn in [('old',lambda:hashlib.sha256(p.read_bytes()).hexdigest()),('stream',lambda:file_sha256(p))]:
  tracemalloc.start();start=time.perf_counter();digest=fn()
  out[name+'_hash']={'seconds':time.perf_counter()-start,'peak_mib':tracemalloc.get_traced_memory()[1]/1024**2,'sha256':digest};tracemalloc.stop()
print(json.dumps(out,indent=2))
Path('.build/optimized-performance.json').write_text(json.dumps(out,indent=2))
