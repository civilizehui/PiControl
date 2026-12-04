"""Observe model child memory in the already-running isolated soak process."""
import json,time,psutil
from pathlib import Path
output=Path('docs/control-0.7.0/normal-process-tree.json')
driver=next(p for p in psutil.process_iter(['cmdline']) if 'docs/control-0.7.0/soak-20min-normal.json' in (p.info['cmdline'] or []))
service=next(p for p in driver.children() if any('stress_service.py' in a for a in p.cmdline()))
rows=[];start=time.monotonic()
while service.is_running() and service.status()!=psutil.STATUS_ZOMBIE:
 try:
  children=service.children(recursive=True)
  rows.append(dict(seconds=round(time.monotonic()-start,1),panel_mb=service.memory_info().rss/2**20,children=[dict(pid=p.pid,name=p.name(),rss_mb=p.memory_info().rss/2**20) for p in children]))
  if len(rows)%30==0:output.write_text(json.dumps(rows,indent=2))
 except psutil.Error:break
 time.sleep(1)
output.write_text(json.dumps(rows,indent=2))
