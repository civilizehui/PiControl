"""Short isolated component comparisons. No robot connections or motion.

Timings are CPU microbenchmarks, not end-to-end panel speed claims. Upload
allocation tracking is separate and its timings are deliberately not reported.
"""
import argparse
import base64
import io
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
import zipfile


def worker(root, package, frame):
    sys.path.insert(0,str(root))
    from panel.app import App
    from panel.model import Store,validate_robot
    from panel.camera import Camera
    from panel.packages import Packages
    from panel.version import VERSION
    current=VERSION=='0.8.1'
    rows={'version':VERSION,'scope':'component CPU time; synthetic data; no network, sensor, model or IDE'}
    jpeg=frame.read_bytes()
    if current:
        from remote.camera_wire import write_frame
        stream=io.BytesIO();write_frame(stream,jpeg,1280,720);packet=stream.getvalue()
    else:packet=(json.dumps(dict(jpeg=base64.b64encode(jpeg).decode(),width=1280,height=720))+'\n').encode()
    class Repeated:
        def __init__(self):self.left=300;self.offset=0
        def read(self,n):
            if not self.left:return b''
            value=packet[self.offset:self.offset+n];self.offset+=len(value)
            if self.offset==len(packet):self.left-=1;self.offset=0
            return value
        def readline(self,n):
            if not self.left:return b''
            self.left-=1;return packet
    timings=[]
    for _ in range(5):
        camera=Camera(None);camera.id='bench';start=time.process_time()
        camera.read('bench',Repeated());timings.append((time.process_time()-start)*1000/300)
        assert camera.sequence==300
    rows['camera_ms_per_frame']=timings;rows['camera_wire_bytes_per_frame']=len(packet)
    timings=[]
    for _ in range(5):
        with tempfile.TemporaryDirectory(prefix='pi-081-log-') as directory:
            app=App(Store(directory));start=time.process_time()
            for i in range(2000):app.log('info','synthetic record '+str(i))
            timings.append((time.process_time()-start)*1000/2000);app.close()
    rows['log_ms_per_record']=timings
    with tempfile.TemporaryDirectory(prefix='pi-081-state-') as directory:
        app=App(Store(directory));app.store.robots=[validate_robot(dict(id='sim'+str(i),host='192.0.2.'+str(i+1))) for i in range(16)]
        app.deployments.jobs=[dict(id='%024x'%i,created=i,robot='sim0',state='installed',logs=['synthetic '*10]*50) for i in range(1000)]
        kwargs=dict(light=True,logs_after=0)
        first=app.state(**kwargs)
        if current:kwargs['deployments_after']=first['deployments_revision']
        timings=[]
        for _ in range(5):
            start=time.process_time()
            for i in range(100):payload=json.dumps(app.state(**kwargs))
            timings.append((time.process_time()-start)*10)
        rows['unchanged_state_ms']=timings;rows['unchanged_state_bytes']=len(payload.encode());app.close()
    with tempfile.TemporaryDirectory(prefix='pi-081-upload-') as directory:
        packages=Packages(directory);tracemalloc.start(1)
        if current:
            with package.open('rb') as source:packages.import_zip_file('fixture.zip',source)
        else:packages.import_zip('fixture.zip',package.read_bytes())
        _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
        rows['upload_python_peak_bytes']=peak;rows['upload_zip_bytes']=package.stat().st_size
    return rows


def main():
    p=argparse.ArgumentParser();p.add_argument('--baseline',type=Path);p.add_argument('--current',type=Path)
    p.add_argument('--output',type=Path);p.add_argument('--frame',type=Path,required=True)
    p.add_argument('--worker',type=Path);p.add_argument('--package',type=Path)
    a=p.parse_args()
    if a.worker:
        print(json.dumps(worker(a.worker.resolve(),a.package,a.frame)));return
    with tempfile.TemporaryDirectory(prefix='pi-081-input-') as directory:
        package=Path(directory)/'fixture.zip'
        with zipfile.ZipFile(package,'w',zipfile.ZIP_STORED) as archive:
            archive.writestr('move.yaml','algorithm: bydmmc\nnum_single_obs: 119\ndofs: 22\nmotion_len: 3\n')
            archive.writestr('move.json','{}')
            with archive.open('move.onnx','w') as model:
                for _ in range(32):model.write(bytes(1024*1024))
        results=[]
        for root in (a.baseline,a.current):
            reply=subprocess.run([sys.executable,__file__,'--worker',str(root),'--package',str(package),'--frame',str(a.frame)],capture_output=True,text=True,check=True)
            results.append(json.loads(reply.stdout))
        result=dict(baseline=results[0],optimized=results[1],scope='Short component measurements, not whole-panel speed or hardware acceptance')
        a.output.write_text(json.dumps(result,indent=2));print(json.dumps({r['version']:{k:statistics.median(v) if isinstance(v,list) else v for k,v in r.items()} for r in results},indent=2))


if __name__=='__main__':main()
