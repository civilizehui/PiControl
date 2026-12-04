import http.client,json,socket,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from panel.app import App
from panel.model import Store
from server import Handler,PanelHTTPServer

class StatePressureTests(unittest.TestCase):
 def setUp(self):self.temp=tempfile.TemporaryDirectory();self.app=App(Store(self.temp.name))
 def tearDown(self):self.app.close();self.temp.cleanup()
 def test_cursor_cannot_skip_log_arriving_while_status_is_built(self):
  session=Mock();session.metadata=None
  def status(**kw):
   self.app.log('info','arrived during status')
   return {'ssh':False,'fresh':False,'status':None,'metadata':None}
  session.status.side_effect=status;self.app.sessions['robot139']=session
  first=self.app.state(light=True);second=self.app.state(light=True,logs_after=first['log_cursor'])
  self.assertEqual(first['log_cursor'],0)
  self.assertIn('arrived during status',[x['text'] for x in second['logs']])
 def test_pending_motion_is_persisted_before_monitor_returns(self):
  task=dict(id='pending',robot='robot139',state='unknown',pid=123,directory='/sim',events=[])
  from unittest.mock import MagicMock
  session=MagicMock();handle=session.sftp.return_value.__enter__.return_value.open.return_value.__enter__.return_value
  handle.read.return_value=b'{"event":"task_motion_pending","reason":"await confirmation"}\n'
  self.app.sessions['robot139']=session;self.app.tasks['pending']=task
  self.app.follow_task(task,resume=True)
  stored=json.loads((self.app.store.directory/'tasks.json').read_text())[0]
  self.assertEqual(stored['state'],'unknown');self.assertTrue(stored['motion_pending'])
  self.assertEqual(stored['events'][0]['event'],'task_motion_pending')
 def test_slow_log_file_does_not_hold_state_lock(self):
  started=threading.Event();finish=threading.Event();original=Path.open
  class Delayed:
   def __init__(self,f):self.f=f
   def __enter__(self):return self
   def __exit__(self,*args):return self.f.__exit__(*args)
   def write(self,value):started.set();finish.wait(2);return self.f.write(value)
  def open_file(p,*a,**kw):
   f=original(p,*a,**kw);return Delayed(f) if p.name=='events.jsonl' else f
  with patch.object(Path,'open',open_file):
   t=threading.Thread(target=self.app.log,args=('info','test'));t.start();self.assertTrue(started.wait(1))
   try:
    acquired=self.app.lock.acquire(timeout=.2)
    self.assertTrue(acquired,'global lock held during disk write')
    if acquired:self.app.lock.release()
   finally:finish.set();t.join(2)
 def test_slow_task_save_does_not_block_state_or_drop_new_tasks(self):
  started=threading.Event();finish=threading.Event()
  self.app.tasks={'old':dict(id='old',robot='robot139',state='completed')}
  def save(*args):started.set();finish.wait(2)
  with patch('panel.app.save_json',side_effect=save):
   t=threading.Thread(target=self.app.persist_tasks);t.start();self.assertTrue(started.wait(1))
   try:
    acquired=self.app.lock.acquire(timeout=.2);self.assertTrue(acquired)
    if acquired:
     self.app.tasks['new']=dict(id='new',robot='robot139',state='running');self.app.lock.release()
   finally:finish.set();t.join(2)
  self.assertIn('new',self.app.tasks)

class HttpPressureTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory()
  class SmallServer(PanelHTTPServer):max_connections=4;request_timeout=.3
  self.server=SmallServer(('127.0.0.1',0),Handler);self.server.app=App(Store(self.temp.name));self.server.csrf='test'
  self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.sockets=[]
 def tearDown(self):
  for s in self.sockets:s.close()
  self.server.shutdown();self.server.server_close();self.server.app.close();self.temp.cleanup()
 def partial(self,path='/api/sequences/save'):
  s=socket.create_connection(self.server.server_address,timeout=2);self.sockets.append(s)
  s.sendall(f'POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.server.server_port}\r\nX-Pi-Token: test\r\nContent-Length: 1000\r\n\r\n'.encode());return s
 def get(self):
  c=http.client.HTTPConnection(*self.server.server_address,timeout=2)
  try:c.request('GET','/api/bootstrap');r=c.getresponse();r.read();return r.status
  finally:c.close()
 def test_upload_admission_leaves_capacity_for_status(self):
  for _ in range(2):self.partial('/api/deployments/upload?name=test.zip')
  time.sleep(.05)
  s=self.partial('/api/deployments/upload?name=third.zip')
  self.assertIn(b'503',s.recv(2048));self.assertEqual(self.get(),200)
 def test_slow_body_expires_and_releases_worker(self):
  s=self.partial();self.assertIn(b'408',s.recv(2048));self.assertEqual(self.get(),200)
 def test_saturation_is_bounded_and_recovers(self):
  for _ in range(4):self.partial()
  time.sleep(.05)
  self.assertEqual(self.get(),503)
  for s in self.sockets:s.recv(2048)
  self.assertEqual(self.get(),200)
 def test_truncated_body_never_mutates_data(self):
  s=self.partial();s.sendall(b'{');s.shutdown(socket.SHUT_WR)
  self.assertIn(b'400',s.recv(2048));self.assertFalse(self.server.app.tasks)
