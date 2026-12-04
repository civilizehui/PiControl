"""Reproducible 0.7.0 vs 0.8.0 snapshot microbenchmark; no robot or model.

The legacy function retains the original serialization algorithm for comparison.
This measures only deployment snapshots, not overall panel or robot performance.
"""
import json
from pathlib import Path
import statistics
import sys
import threading
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from panel.deployment import Deployments, TERMINAL


def legacy_snapshot(obj):
    with obj.lock:
        jobs = [j for j in obj.jobs if j['state'] in TERMINAL][-30:] + [j for j in obj.jobs if j['state'] not in TERMINAL]
        return json.loads(json.dumps(sorted(jobs, key=lambda j: j['created'])))


def main():
    obj = object.__new__(Deployments)
    obj.lock = threading.RLock()
    obj.jobs = [dict(id=str(i), state='installed', created=i,
                    logs=['benchmark event ' * 10] * 100) for i in range(100)]
    operations = {'before': lambda: legacy_snapshot(obj), 'after': obj.snapshots}
    assert operations['before']() == operations['after']()
    samples = {name: [] for name in operations}
    for index in range(500):
        for name in (list(operations) if index % 2 else list(reversed(operations))):
            start = time.perf_counter()
            operations[name]()
            samples[name].append((time.perf_counter() - start) * 1000)
    report = {'fixture': '100 completed jobs, 100 logs each; latest 30 returned; 500 alternating calls per algorithm',
              'scope': 'deployment snapshot only; not whole-system performance'}
    for name, operation in operations.items():
        tracemalloc.start()
        for _ in range(20):
            operation()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        values = samples[name]
        report[name] = {'median_ms': round(statistics.median(values), 4),
                        'p95_ms': round(sorted(values)[474], 4), 'peak_allocated_bytes': peak}
    destination = ROOT / 'docs/development-0.8.0/performance.json'
    destination.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
