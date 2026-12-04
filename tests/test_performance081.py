import base64
import hashlib
import http.client
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from panel.app import App
from panel.model import Store
from panel.packages import Packages
from panel.transport import Session
from remote.camera_wire import HEADER, MAX_JPEG, read_frame, write_frame
from server import Handler, PanelHTTPServer
from test_deployment import archive, export_files


class WireTests(unittest.TestCase):
    def test_short_reads_binary_and_old_json_are_identical(self):
        jpeg=b'\xff\xd8payload\xff\xd9'
        output=io.BytesIO();write_frame(output,jpeg,1280,720)
        class Short(io.BytesIO):
            def read(self,n=-1):return super().read(min(n,2))
        old=(json.dumps(dict(jpeg=base64.b64encode(jpeg).decode(),width=1280,height=720))+'\n').encode()
        stream=Short(output.getvalue()+old)
        self.assertEqual(read_frame(stream),(jpeg,1280,720))
        self.assertEqual(read_frame(stream),(jpeg,1280,720))
        self.assertIsNone(read_frame(stream))

    def test_invalid_length_is_rejected_before_payload_allocation(self):
        for length,width,height in [(MAX_JPEG+1,640,480),(3,640,480),(4,0,480),(4,640,2161)]:
            stream=io.BytesIO(HEADER.pack(b'PICF',length,width,height)+b'abcd')
            with self.assertRaises(ValueError):read_frame(stream)
            self.assertEqual(stream.tell(),HEADER.size)

    def test_truncation_markers_and_remote_error_after_binary(self):
        output=io.BytesIO();write_frame(output,b'\xff\xd8ok\xff\xd9',640,480)
        raw=output.getvalue()
        for n in range(1,len(raw)):
            with self.subTest(n=n),self.assertRaises((ValueError,UnicodeError)):read_frame(io.BytesIO(raw[:n]))
        with self.assertRaisesRegex(ValueError,'格式'):read_frame(io.BytesIO(raw[:-2]+b'xx'))
        stream=io.BytesIO(raw+b'{"error":"camera unplugged"}\n')
        read_frame(stream)
        with self.assertRaisesRegex(RuntimeError,'unplugged'):read_frame(stream)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.app=App(Store(self.temp.name))
    def tearDown(self):self.app.close();self.temp.cleanup()

    def test_log_handle_reused_and_each_write_visible_before_close(self):
        path=Path(self.temp.name)/'events.jsonl'
        self.app.log('info','one');handle=self.app.log_file
        self.app.log('info','two')
        self.assertIs(self.app.log_file,handle)
        self.assertEqual([r['text'] for r in map(json.loads,path.read_text().splitlines())],['one','two'])
        self.app.close();self.assertTrue(handle.closed)

    def test_concurrent_logs_and_rotation_keep_valid_records(self):
        self.app.LOG_SEGMENT_BYTES=4096;self.app.LOG_BACKUPS=100
        threads=[threading.Thread(target=lambda:[self.app.log('info','event') for _ in range(30)]) for _ in range(4)]
        for thread in threads:thread.start()
        for thread in threads:thread.join()
        rows=[json.loads(line) for path in Path(self.temp.name).glob('events*.jsonl') for line in path.read_text().splitlines()]
        self.assertEqual(len(rows),120);self.assertEqual(len({r['id'] for r in rows}),120)

    def test_history_cursor_incremental_snapshot_and_unknown_retention(self):
        manager=self.app.deployments
        manager.jobs=[dict(id='%024x'%i,created=i//2,robot='r',state='installed',logs=['record']) for i in range(90)]
        manager.jobs.reverse()  # Imported histories need not be in time order.
        manager.jobs.append(dict(id='unknown',created=-1,robot='r',state='unknown',logs=[]))
        busy,first=manager.live_snapshot()
        self.assertEqual(busy,{'r'});self.assertEqual(len(first['deployments']),31)
        self.assertNotIn('deployments',manager.live_snapshot(first['deployments_revision'])[1])
        seen={j['id'] for j in first['deployments']};cursor=first['deployments_cursor']
        while cursor:
            page=manager.history(cursor)
            self.assertLessEqual(len(page['deployments']),30)
            for job in page['deployments']:self.assertNotIn(job['id'],seen);seen.add(job['id'])
            cursor=page['next_cursor']
        self.assertEqual(len(seen),91)
        manager.jobs[0]['logs'].append('changed');manager.persist()
        self.assertIn('deployments',manager.live_snapshot(first['deployments_revision'])[1])
        first['deployments'][0]['logs'].append('external')
        self.assertFalse(any('external' in j['logs'] for j in manager.jobs))
        for value in ('nan,x','inf,x','broken'):
            with self.assertRaises(ValueError):manager.history(value)

    def test_failed_persistence_still_invalidates_incremental_view(self):
        manager=self.app.deployments
        _,first=manager.live_snapshot()
        manager.jobs=[dict(id='test',created=1,robot='r',state='unknown',logs=[])]
        with patch('panel.deployment.save_json',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):manager.persist()
        busy,current=manager.live_snapshot(first['deployments_revision'])
        self.assertEqual(busy,{'r'});self.assertEqual(current['deployments'][0]['state'],'unknown')

    def test_no_event_deployment_poll_does_not_rewrite_history(self):
        manager=self.app.deployments;session=Mock();rounds=[0]
        def context():
            rounds[0]+=1;sftp=Mock()
            def opened(path,*args):
                if 'events_' in path:return io.BytesIO()
                if rounds[0]<3:raise FileNotFoundError()
                return io.BytesIO(b'{"ok":true,"result":{}}')
            sftp.open.side_effect=opened
            result=Mock();result.__enter__=Mock(return_value=sftp);result.__exit__=Mock(return_value=False)
            return result
        session.sftp.side_effect=context
        job=dict(id='a'*24,created=0,robot='r',remote='/test',run_id='b'*24,state='running',logs=[],launch_attempted=True)
        manager.jobs=[job]
        with patch.object(manager,'persist',wraps=manager.persist) as saved,patch('panel.deployment.time.sleep'):
            manager.follow(job,session,'prepare',{},False)
        self.assertEqual(job['state'],'prepared');self.assertEqual(saved.call_count,1)

    def test_package_import_hashes_once_and_cached_metadata_is_detached(self):
        import panel.packages as module
        files=export_files();stream=io.BytesIO(archive(files))
        with patch.object(module,'file_sha256',wraps=module.file_sha256) as hashed:
            result=self.app.deployments.packages.import_zip_file('test.zip',stream)
            self.assertEqual(hashed.call_count,len(files))
        packages=self.app.deployments.packages
        first=packages.list();first[0]['files'].clear()
        self.assertEqual(len(packages.list()[0]['files']),len(files))
        self.assertEqual(packages.get(result['id'])['name'],'new_move')
        self.assertFalse(list(packages.root.glob('.incoming-*')))

    def test_music_hash_and_sftp_write_use_bounded_chunks(self):
        class Bounded(io.BytesIO):
            def read(self,n=-1):
                if not 0<=n<=65536:raise AssertionError('Unbounded audio read')
                return super().read(n)
        content=b'a'*200000;uploaded=bytearray();sftp=Mock()
        def opened(path,mode):
            if mode=='rb':raise FileNotFoundError()
            handle=Mock()
            handle.write.side_effect=lambda chunk:uploaded.extend(chunk) if len(chunk)<=65536 else self.fail('Large SFTP write')
            context=Mock();context.__enter__=Mock(return_value=handle);context.__exit__=Mock(return_value=False)
            return context
        sftp.open.side_effect=opened;sftp.normalize.return_value='/music'
        context=Mock();context.__enter__=Mock(return_value=sftp);context.__exit__=Mock(return_value=False)
        session=Mock();session.sftp.return_value=context;session.rpc.return_value={'enabled':True,'directory':'/music','player':'paplay'}
        result=Session.upload_music_file(session,'song.wav',Bounded(content))
        self.assertEqual(uploaded,content);self.assertIn(hashlib.sha256(content).hexdigest()[:16],result['name'])


class StreamingHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.app=App(Store(self.temp.name));self.reads=[]
        reads=self.reads
        class BoundedReader:
            def __init__(self,stream):self.stream=stream
            def __getattr__(self,name):return getattr(self.stream,name)
            def read(self,n=-1):
                reads.append(n)
                if not 0<=n<=65536:raise AssertionError('HTTP body read is not bounded')
                return self.stream.read(n)
        class TestHandler(Handler):
            def setup(self):
                super().setup();self.rfile=BoundedReader(self.rfile)
        self.server=PanelHTTPServer(('127.0.0.1',0),TestHandler);self.server.app=self.app;self.server.csrf='test'
        self.thread=threading.Thread(target=self.server.serve_forever);self.thread.start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.app.close();self.temp.cleanup()
    def test_actual_zip_upload_streams_and_preserves_public_response(self):
        files=export_files();files['new_move.onnx']=b'x'*200000
        connection=http.client.HTTPConnection(*self.server.server_address)
        connection.request('POST','/api/deployments/upload?name=test.zip',archive(files),{'X-Pi-Token':'test'})
        response=connection.getresponse();result=json.loads(response.read());connection.close()
        self.assertEqual(response.status,200);self.assertEqual(result['name'],'new_move')
        self.assertGreater(len(self.reads),3);self.assertLessEqual(max(self.reads),65536)

    def test_partial_upload_closes_temporary_file_and_imports_nothing(self):
        opened=[];original=tempfile.TemporaryFile
        def temporary(*args,**kwargs):
            stream=original(*args,**kwargs);opened.append(stream);return stream
        with patch('server.tempfile.TemporaryFile',side_effect=temporary):
            sock=socket.create_connection(self.server.server_address)
            sock.sendall(('POST /api/deployments/upload?name=test.zip HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Pi-Token: test\r\nContent-Length: 9999\r\n\r\nbroken'%self.server.server_port).encode())
            sock.shutdown(socket.SHUT_WR)
            response=http.client.HTTPResponse(sock);response.begin();response.read();sock.close()
        self.assertEqual(response.status,400);self.assertTrue(opened[0].closed)
        self.assertEqual(self.app.deployments.packages.list(),[])
