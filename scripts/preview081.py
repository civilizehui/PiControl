"""Loopback-only history UI fixture; no connected robots or motion endpoints enabled."""
import argparse
import json
from pathlib import Path
import signal
import sys
import tempfile
import threading

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from panel.app import App
from panel.model import Store
from server import Handler,PanelHTTPServer

parser=argparse.ArgumentParser();parser.add_argument('--ready',type=Path,required=True);args=parser.parse_args()
with tempfile.TemporaryDirectory(prefix='pi-081-browser-') as directory:
    app=App(Store(directory));app.store.robots=[]
    app.deployments.jobs=[dict(id='%024x'%i,created=i,robot='隔离模拟设备',name='示例动作 %02d'%i,state='installed',phase='历史记录展示 · 未连接机器人',logs=['模拟部署记录，仅用于界面检查']) for i in range(1,96)]
    app.deployments.jobs.append(dict(id='unknown-fixture',created=0,robot='隔离模拟设备',name='待核对示例',state='unknown',phase='结果待核对始终保留',logs=[]))
    server=PanelHTTPServer(('127.0.0.1',0),Handler);server.app=app;server.csrf='isolated-preview'
    server.start_control()
    signal.signal(signal.SIGTERM,lambda *args:threading.Thread(target=server.shutdown).start())
    args.ready.write_text(json.dumps({'url':'http://127.0.0.1:%d/#deploy'%server.server_port}))
    try:server.serve_forever()
    finally:server.server_close();app.close()
