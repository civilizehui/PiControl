"""Synthetic, read-only performance checks. No robot connections or commands."""
import importlib.util,json,statistics,sys,tempfile,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from panel.knowledge import Knowledge
from panel.app import App
from panel.model import Store
spec=importlib.util.spec_from_file_location('panel.oldknowledge',ROOT/'.build/audit-070/knowledge-before.py')
old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
queries=[x['question'] for x in json.loads((ROOT/'tests/assistant_colloquial_070.json').read_text())]
def stats(values):return {'median_ms':round(statistics.median(values),3),'p95_ms':round(sorted(values)[int(len(values)*.95)],3),'max_ms':round(max(values),3)}
report={'fixture':'same 168-document corpus, repeated 55 colloquial questions; no network'}
for name,cls in [('old_retrieval',old.Knowledge),('new_retrieval',Knowledge)]:
 k=cls();times=[]
 for _ in range(10):
  for q in queries:
   start=time.perf_counter();k.search(q);times.append((time.perf_counter()-start)*1000)
 report[name]=stats(times)
with tempfile.TemporaryDirectory() as directory:
 app=App(Store(directory))
 app.tasks={str(i):dict(id=str(i),robot='robot139',state='completed',created=i,events=[{'text':'synthetic event '*30}]*40) for i in range(500)}
 for i in range(1200):app.logs.append(dict(id=i,text='synthetic log '*10))
 values={}
 for light in (False,True):
  times=[]
  for _ in range(50):
   start=time.perf_counter();payload=json.dumps(app.state(light=light,logs_after=1190)).encode();times.append((time.perf_counter()-start)*1000)
  values['live' if light else 'full']=dict(stats(times),bytes=len(payload))
 report['existing_incremental_state']=values
 app.persist_tasks();report['retained_completed_tasks']=len(app.tasks);app.close()
(ROOT/'docs/update-0.7.0/performance.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
