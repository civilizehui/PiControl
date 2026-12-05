import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import socketserver
import tarfile
import tempfile
import threading
import time
import unittest
import paramiko
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from panel.app import App
from panel.development import DevelopmentSession, Tunnel
from panel.model import ROOT, Store, validate_robot
from panel.transport import HostKeyRequired, fingerprint
from server import Handler, PanelHTTPServer
from development_fixture import LocalSSH

spec = importlib.util.spec_from_file_location('remote_development', ROOT / 'remote/development.py')
remote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote)


class DevelopmentTests(unittest.TestCase):
    def test_development_authentication_failure_stays_visible_after_poll(self):
        profile = validate_robot(dict(host='127.0.0.1', username='fixture'))
        session = DevelopmentSession(profile, {})
        with patch.object(session.client, 'connect', side_effect=paramiko.AuthenticationException('SSH authentication failed')):
            with self.assertRaises(paramiko.AuthenticationException):
                session.connect({'password': 'fixture-only'})
        status = session.status()
        self.assertTrue(session.closed.is_set())
        self.assertEqual(status['state'], 'error')
        self.assertEqual(status['message'], 'SSH authentication failed')
        self.assertNotIn('password', status)

    def test_installer_requires_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(remote.platform, 'machine', return_value='x86_64'), patch.object(remote.urllib.request, 'urlopen') as download:
                with self.assertRaisesRegex(RuntimeError, '尚未安装'):
                    remote.install(Path(directory), False, threading.Event())
                download.assert_not_called()

    def runtime_archive(self, name=None):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode='w:gz') as bundle:
            item = tarfile.TarInfo(name or ('code-server-%s-linux-amd64/bin/code-server' % remote.VERSION))
            item.size, item.mode = 5, 0o755
            bundle.addfile(item, io.BytesIO(b'hello'))
        return archive.getvalue()

    def cache_archive(self, root, raw, digest):
        archive = root / 'archives' / (digest + '.tar.gz')
        archive.parent.mkdir(exist_ok=True)
        archive.write_bytes(raw)
        return archive

    def test_installer_hash_and_cancel_cleanup(self):
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled), tempfile.TemporaryDirectory() as directory:
                root=Path(directory);stop=threading.Event()
                if cancelled: stop.set()
                archive=self.cache_archive(root,b'wrong content',remote.DIGESTS['amd64'])
                with patch.object(remote.platform,'machine',return_value='x86_64'):
                    with self.assertRaisesRegex(RuntimeError,'取消|SHA256'):
                        remote.install(root,True,stop)
                self.assertTrue(archive.exists())
                self.assertFalse(any(root.glob('code-server-*')))

    def test_installer_publishes_verified_archive_atomically(self):
        raw=self.runtime_archive();digest=hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as directory, patch.object(remote.platform,'machine',return_value='x86_64'), patch.dict(remote.DIGESTS,amd64=digest):
            root=Path(directory);archive=self.cache_archive(root,raw,digest)
            executable=remote.install(root,True,threading.Event())
            self.assertEqual(executable.read_bytes(),b'hello')
            self.assertEqual(remote.install(root,False,threading.Event()),executable)
            self.assertFalse(archive.exists())
            self.assertIn('-pi1',str(executable))

    def test_installer_rejects_path_traversal(self):
        raw=self.runtime_archive('../outside');digest=hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as directory, patch.object(remote.platform,'machine',return_value='x86_64'), patch.dict(remote.DIGESTS,amd64=digest):
            root=Path(directory);self.cache_archive(root,raw,digest)
            with self.assertRaisesRegex(RuntimeError,'路径无效'):
                remote.install(root,True,threading.Event())
            self.assertFalse(any(root.glob('code-server-*')))

    def test_installer_waits_for_upload_and_cancels(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(remote.platform,'machine',return_value='x86_64'), patch.object(remote,'emit') as emit:
            stop=threading.Event();stop.set()
            with self.assertRaisesRegex(RuntimeError,'取消'):
                remote.install(Path(directory),True,stop,threading.Event())
            self.assertEqual(emit.call_args.kwargs['state'],'need_runtime')

    def test_runtime_upload_uses_verified_local_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);ssh=LocalSSH(root/'home');resources=root/'resources/editor_runtime';resources.mkdir(parents=True)
            raw=self.runtime_archive();digest=hashlib.sha256(raw).hexdigest()
            (resources/'test.tar.gz').write_bytes(raw)
            (resources/'manifest.json').write_text(json.dumps({'amd64':{'file':'test.tar.gz','bytes':len(raw),'sha256':digest}}))
            profile=validate_robot(dict(id='fixture',host='127.0.0.1',port=ssh.port,username='fixture',sdk_path=str(root)))
            session=DevelopmentSession(profile,{})
            session.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                session.client.connect('127.0.0.1',port=ssh.port,username='fixture',password='fixture-only')
                with patch('panel.development.ROOT',resources.parent):
                    session.upload_runtime({'arch':'amd64','sha256':digest})
                    cached=root/'home/.local/share/pi-control/development/archives'/(digest+'.tar.gz')
                    self.assertEqual(cached.read_bytes(),raw)
                    (resources/'test.tar.gz').write_bytes(b'corrupt')
                    with self.assertRaisesRegex(RuntimeError,'损坏'):
                        session.upload_runtime({'arch':'amd64','sha256':digest})
            finally:
                session.close();ssh.close()

    def test_tunnel_roundtrip_and_cleanup(self):
        class Echo(socketserver.BaseRequestHandler):
            def handle(self):
                while True:
                    data = self.request.recv(65536)
                    if not data:
                        break
                    self.request.sendall(data)
        echo = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Echo)
        echo.daemon_threads = True
        threading.Thread(target=echo.serve_forever, daemon=True).start()
        class Transport:
            def open_channel(self, kind, destination, origin, timeout):
                self.destination = destination
                return socket.create_connection(destination, timeout)
        transport = Transport()
        tunnel = Tunnel(transport, echo.server_address[1])
        address = tunnel.server_address
        try:
            with socket.create_connection(address, timeout=3) as client:
                data = bytes(range(256)) * 512
                client.sendall(data)
                result = b''
                while len(result) < len(data):
                    result += client.recv(65536)
                self.assertEqual(result, data)
                self.assertEqual(transport.destination[0], '127.0.0.1')
            self.assertEqual(address[0], '127.0.0.1')
        finally:
            tunnel.close()
            echo.shutdown()
            echo.server_close()
        with self.assertRaises(OSError):
            socket.create_connection(address, timeout=.2)
        self.assertFalse(tunnel.thread.is_alive())

    def test_log_rotation_keeps_recent_records_and_bounded_segments(self):
        with tempfile.TemporaryDirectory() as directory:
            app = App(Store(directory))
            app.LOG_SEGMENT_BYTES = 1024
            try:
                for index in range(80):
                    app.log('info', 'event %d ' % index + '文' * 30)
                files = list(Path(directory).glob('events*.jsonl'))
                self.assertEqual(len(files), 4)
                self.assertTrue(all(path.stat().st_size <= 1024 for path in files))
                recent = [json.loads(line) for line in (Path(directory) / 'events.jsonl').read_text().splitlines()]
                self.assertEqual(recent[-1]['id'], 80)
                self.assertEqual(len(app.logs), 80)
            finally:
                app.close()

    def test_deployment_snapshots_are_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            app = App(Store(directory))
            try:
                app.deployments.jobs = [dict(id='test', state='installed', created=1, logs=['one'])]
                app.deployments.snapshots()[0]['logs'].append('two')
                self.assertEqual(app.deployments.jobs[0]['logs'], ['one'])
            finally:
                app.close()

    def test_oversized_log_does_not_defeat_memory_ring_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            app = App(Store(directory))
            try:
                app.log('error', 'x' * 200000)
                record = app.logs[-1]
                self.assertLess(len(record['text']), app.LOG_TEXT_CHARS + 50)
                self.assertIn('已截断', record['text'])
                self.assertEqual(record['text'], json.loads((Path(directory) / 'events.jsonl').read_text())['text'])
            finally:
                app.close()


class DevelopmentLifecycleTests(unittest.TestCase):
    def test_real_ssh_supervisor_stop_reaps_detached_children(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / '.local/share/pi-control/development'
            executable = root / ('code-server-%s-linux-amd64-pi1/bin/code-server' % remote.VERSION)
            executable.parent.mkdir(parents=True)
            # A fixture IDE intentionally creates a detached, signal-ignoring
            # terminal child to exercise cleanup beyond the editor process group.
            executable.write_text('''#!/usr/bin/env python3
import http.server,sys,os,subprocess
from pathlib import Path
child=subprocess.Popen([sys.executable,'-c','import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(120)'],start_new_session=True)
Path(os.environ['HOME']+'/child.pid').write_text(str(child.pid))
port=int(sys.argv[sys.argv.index('--bind-addr')+1].rsplit(':',1)[1])
http.server.HTTPServer(('127.0.0.1',port),http.server.BaseHTTPRequestHandler).serve_forever()
''')
            executable.chmod(0o755)
            ssh = LocalSSH(home)
            profile = validate_robot(dict(id='fixture', host='127.0.0.1', port=ssh.port, username='fixture', sdk_path=str(home)))
            session = None
            try:
                with patch('panel.development.DATA', home), patch('panel.transport.DATA', home):
                    session = DevelopmentSession(profile, {})
                    with self.assertRaises(HostKeyRequired):
                        session.connect({'password': 'fixture-only'})
                    self.assertTrue(session.closed.is_set())
                    session = DevelopmentSession(profile, {})
                    session.connect({'password': 'fixture-only', 'trust_fingerprint': fingerprint(ssh.key)})
                    deadline = time.monotonic() + 15
                    while session.phase not in ('ready', 'error') and time.monotonic() < deadline:
                        time.sleep(.05)
                    self.assertEqual(session.phase, 'ready', session.message)
                    snapshot = session.status()
                    self.assertNotEqual(snapshot['password'], 'fixture-only')
                    with self.assertRaises(HTTPError) as response:
                        urlopen(snapshot['origin'], timeout=3)
                    self.assertEqual(response.exception.code, 501)
                    # Raw TCP forwarding is separate from code-server's HTTP proxy.
                    extra = session.forward(session.tunnel.remote_port)
                    forwarded = extra['forwards'][0]
                    with self.assertRaises(HTTPError) as response:
                        urlopen('http://127.0.0.1:%d' % forwarded['local'], timeout=3)
                    self.assertEqual(response.exception.code, 501)
                    with self.assertRaises(ValueError):
                        session.forward(True)
                    self.assertEqual(session.forward(forwarded['remote'], remove=True)['forwards'], [])
                    with self.assertRaises(OSError):
                        socket.create_connection(('127.0.0.1', forwarded['local']), timeout=.2)
                    child = int((home / 'child.pid').read_text())
                    self.assertTrue(Path('/proc/%d' % child).exists())
                    session.close()
                    if session.worker:
                        session.worker.join(6)
                    self.assertEqual(session.status()['state'], 'stopped')
                    self.assertNotIn('password', session.status())
                    deadline = time.monotonic() + 5
                    while Path('/proc/%d' % child).exists() and time.monotonic() < deadline:
                        time.sleep(.1)
                    self.assertFalse(Path('/proc/%d' % child).exists(), 'detached terminal child leaked')
                    self.assertFalse(session.worker.is_alive())
            finally:
                if session:
                    session.close()
                ssh.close()


class DevelopmentHTTPTests(unittest.TestCase):
    def test_development_status_requires_token_and_valid_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            app = App(Store(directory))
            server = PanelHTTPServer(('127.0.0.1', 0), Handler)
            server.app, server.csrf = app, 'fixture-token'
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = 'http://127.0.0.1:%d/api/development/status' % server.server_port
            try:
                for headers in ({}, {'X-Pi-Token': 'fixture-token', 'Origin': 'https://example.org'}):
                    with self.assertRaises(HTTPError) as error:
                        urlopen(Request(url, data=b'{}', headers=headers))
                    self.assertEqual(error.exception.code, 403)
                with urlopen(Request(url, data=b'{}', headers={'X-Pi-Token': 'fixture-token'})) as response:
                    self.assertEqual(json.load(response), {'state': 'stopped'})
                with urlopen(url.replace('/api/development/status', '/')) as response:
                    self.assertIn('frame-src', response.headers['Content-Security-Policy'])
            finally:
                server.shutdown()
                server.server_close()
                app.close()


if __name__ == '__main__':
    unittest.main()
