"""Isolated browser acceptance fixture. No SSH, sockets to robots, or real motion.
Run: .venv/bin/python tests/preview_fixture.py (127.0.0.1:8771 only).
"""
import copy
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from panel.app import App
from panel.model import ROOT, Store, validate_robot
from server import Handler
from test_panel import ready_status
import panel.app as application

RECORD = Path('/tmp/pi-v04-keyboard-fixture.jsonl')

class FakeSession:
    def __init__(self, profile, battery, owner, connected, inventory):
        self.profile, self.lock = profile, threading.RLock()
        self.snapshot = ready_status()['status']
        self.snapshot.update(fsm_name='DEFAULT', controller={'name':'running','preload':{'state':'ready','failed':[]}}, audio={'playing':False})
        self.snapshot['control']={'owner':owner,'sample_mono':time.monotonic(),'driver_present':True}
        self.snapshot['telemetry']['battery']['value']=battery
        self.connected, self.old_control, self.until = connected, None, 0
        self.metadata={'keyboard':{'enabled':True},'inventory':{'actions':inventory,'config_hash':'fixture-v04'},'music':{'files':[{'name':'模拟音乐.wav','size':1230000}]}}
    def status(self, include_metadata=True):
        snapshot=copy.deepcopy(self.snapshot)
        if self.old_control and time.monotonic()<self.until:snapshot['control']=copy.deepcopy(self.old_control)
        return dict(ssh=self.connected,fresh=self.connected,age=.1,error=None,status=snapshot,metadata=copy.deepcopy(self.metadata) if include_metadata else None,metadata_revision=1)
    def close(self):pass

class FakeKeyboard:
    def __init__(self, session, log):
        self.id='fixture-keyboard';self.active=False;self.reason='';self.session=session
    def status(self):return dict(id=self.id,active=self.active,reason=self.reason)
    def start(self):self.active=True;return self.status()
    def send(self, identifier, seq, axes, sent_at):
        if not self.active or identifier!=self.id:raise ValueError('模拟会话已停止')
        with RECORD.open('a') as out:out.write(json.dumps(dict(seq=seq,axes=axes,time=time.time()))+'\n')
        return {'accepted':True}
    def stop(self, identifier=None):
        self.active=False
        with RECORD.open('a') as out:out.write(json.dumps(dict(stop=True,time=time.time()))+'\n')
        return self.status()

class FixtureApp(App):
    def operation(self, identifier, operation, **values):
        if operation!='mode':raise ValueError('模拟验收不发送实际操作')
        s=self.sessions[identifier]
        time.sleep(1.2)
        with s.lock:
            s.old_control=copy.deepcopy(s.snapshot['control']);s.until=time.monotonic()+2.5
            graph=dict(owner=values['owner'],sample_mono=time.monotonic(),driver_present=True)
            s.snapshot['control']=graph
        return dict(graph=graph)
    def run_sequence(self,*a,**kw):raise ValueError('模拟验收禁止实际任务')
    def connect(self,*a,**kw):raise ValueError('模拟验收不连接实体机器人')

class PreviewHandler(Handler):
    def do_POST(self):
        if self.path=='/api/fixture/advance':
            if not self.valid_origin() or not secrets.compare_digest(self.headers.get('X-Pi-Token',''),self.server.csrf):
                return self.reply({'error':'fixture token required'},403)
            self.rfile.read(int(self.headers.get('Content-Length','0')))
            task=self.server.app.tasks['task201']
            task['events'].append(dict(event='step_completed',time=time.time(),step={'kind':'wait','seconds':61}))
            task['event_revision']+=1
            return self.reply({'event_revision':task['event_revision']})
        super().do_POST()
    def do_GET(self):
        if self.path=='/' and self.valid_origin():
            body=(ROOT/'web/index.html').read_text().replace('<title>Pi Control', '<title>模拟验收 · Pi Control').replace('<header class="topbar">','<div class="info-band amber">软件模拟验收 · 全部状态为测试数据 · 不连接实体机器人</div><header class="topbar">').encode()
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
        super().do_GET()

if __name__=='__main__':
    application.KeyboardSession=FakeKeyboard
    with tempfile.TemporaryDirectory(prefix='pi-panel-ui-fixture-') as folder:
        app=FixtureApp(Store(folder));app.store.robots=[]
        for octet,battery,owner,connected in [(201,40,'agent',True),(202,35,'gamepad',True),(203,20,'agent',True),(204,95,'agent',False)]:
            p=validate_robot(dict(host='192.168.2.'+str(octet),id='qa'+str(octet),robot_id='fixture_'+str(octet),gamepad_only=False))
            app.store.robots.append(p);app.sessions[p['id']]=FakeSession(p,battery,owner,connected,app.reference)
            app.tasks['task'+str(octet)]=dict(id='task'+str(octet),robot=p['id'],state='completed',index=2,created=time.time()-60,steps=[],events=[dict(event='step_completed',time=time.time()-60+i,step={'kind':'wait','seconds':i+1}) for i in range(60)],event_revision=60)
        RECORD.write_text('')
        server=ThreadingHTTPServer(('127.0.0.1',8771),PreviewHandler);server.app=app;server.csrf=secrets.token_urlsafe(32)
        print('UI fixture: http://127.0.0.1:8771 (NO ROBOT CONNECTIONS)',flush=True)
        try:server.serve_forever()
        finally:app.close();server.server_close()
