"""Opt-in instrumentation for the isolated simulator, never shipped/enabled in app."""
import gc
import json
import threading
import time
import tracemalloc


class MemoryRecorder:
    def __init__(self, app, path):
        self.app, self.path = app, path
        self.stop = threading.Event()
        self.started = time.monotonic()
        self.rows = []
        self.baseline = None

    def capture(self, label):
        import psutil
        process = psutil.Process()
        if self.baseline is None:
            self.baseline = tracemalloc.take_snapshot()
        # Measure before allocating the temporary snapshot/diff itself.
        current, peak = tracemalloc.get_traced_memory()
        row = dict(label=label, seconds=round(time.monotonic()-self.started, 1),
                   rss_mb=process.memory_info().rss/1048576,
                   live_python_mb=current/1048576, peak_python_mb=peak/1048576,
                   trace_overhead_mb=tracemalloc.get_tracemalloc_memory()/1048576,
                   gc_objects=len(gc.get_objects()), threads=process.num_threads(),
                   fds=process.num_fds(), logs=len(self.app.logs), tasks=len(self.app.tasks),
                   children=[dict(pid=c.pid, rss_mb=c.memory_info().rss/1048576) for c in process.children()])
        snapshot = tracemalloc.take_snapshot()
        difference = snapshot.compare_to(self.baseline, 'lineno')
        row['growth'] = [dict(location=str(d.traceback), bytes=d.size_diff, objects=d.count_diff)
                         for d in difference[:12]]
        self.rows.append(row)
        self.path.write_text(json.dumps(self.rows, indent=2))

    def start(self):
        def run():
            if self.stop.wait(60):
                return
            gc.collect()
            self.capture('warm')
            while not self.stop.wait(120):
                self.capture('load')
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def finish(self):
        self.stop.set()
        self.thread.join()
        self.capture('idle_before_gc')
        gc.collect()
        self.capture('idle_after_gc')
        # Diagnostic only: show whether glibc can return already-free pages.
        # Never loaded by the production service or release binaries.
        import ctypes
        libc = ctypes.CDLL(None)
        trim = getattr(libc, 'malloc_trim', None)
        if trim is not None:
            trim.argtypes = [ctypes.c_size_t]
            trim.restype = ctypes.c_int
            trim(0)
            self.capture('idle_after_allocator_trim')
