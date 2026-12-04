"""Exercise the built Linux application against real local SSH and code-server."""
import argparse
import http.cookiejar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

import psutil
from development_fixture import LocalSSH, prepare_home
from panel.transport import fingerprint


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--executable', required=True)
    parser.add_argument('--ide', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='pi-package-development-') as directory:
        home = Path(directory)
        workspace = prepare_home(home, args.ide)
        ssh = LocalSSH(home)
        with socket.socket() as reserve:
            reserve.bind(('127.0.0.1', 0))
            port = reserve.getsockname()[1]
        base = 'http://127.0.0.1:%d' % port
        log = (home / 'panel.log').open('wb')
        process = subprocess.Popen([str(Path(args.executable).resolve()), '--serve', '--port', str(port),
            '--data-dir', str(home / 'data')], stdout=log, stderr=log)
        token = ''

        def request(path, body=None):
            req = Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                          headers={'X-Pi-Token': token, 'Content-Type': 'application/json'})
            with urlopen(req, timeout=20) as response:
                return json.load(response)

        class Echo(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'forwarded-over-ssh')

        echo = ThreadingHTTPServer(('127.0.0.1', 0), Echo)
        threading.Thread(target=echo.serve_forever, daemon=True).start()
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    bootstrap = request('/api/bootstrap')
                    token = bootstrap['csrf']
                    break
                except OSError:
                    time.sleep(.1)
            assert token and bootstrap['version'] == '0.8.0'
            request('/api/robots', dict(id='fixture', host='127.0.0.1', port=ssh.port,
                username='fixture', robot_id='fixture', sdk_path=str(workspace)))
            body = dict(robot='fixture', folder=str(workspace), password='fixture-only')
            try:
                request('/api/development/start', body)
                raise AssertionError('First-use host verification was skipped')
            except HTTPError as error:
                assert error.code == 409
                challenge = json.load(error)
                assert challenge['fingerprint'] == fingerprint(ssh.key)
            request('/api/development/start', dict(body, trust_fingerprint=fingerprint(ssh.key)))
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                status = request('/api/development/status', {})
                if status['state'] in ('ready', 'error'):
                    break
                time.sleep(.2)
            assert status['state'] == 'ready', status.get('message')
            with urlopen(status['origin'], timeout=10) as response:
                assert '/login' in response.url, 'Unauthenticated access was not redirected'
            cookies = http.cookiejar.CookieJar()
            client = build_opener(HTTPCookieProcessor(cookies))
            login = Request(status['origin'] + '/login?to=' + '/?' + status['query'],
                data=urlencode({'password': status['password'], 'base': '/'}).encode())
            with client.open(login, timeout=15) as response:
                assert 'workbench' in response.read().decode(), 'Workbench HTML missing'
            forwarded = request('/api/development/forward', dict(id=status['id'], port=echo.server_port))['forwards'][0]
            with urlopen('http://127.0.0.1:%d' % forwarded['local'], timeout=5) as response:
                assert response.read() == b'forwarded-over-ssh'
            supervisor = ssh.processes[-1]
            children = [(p.pid, p.create_time()) for p in psutil.Process(supervisor.pid).children(recursive=True)]
            request('/api/development/stop', dict(id=status['id']))
            supervisor.wait(timeout=10)
            remaining = []
            for pid, created in children:
                try:
                    p = psutil.Process(pid)
                    if p.create_time() == created:
                        remaining.append(pid)
                except psutil.NoSuchProcess:
                    pass
            assert not remaining, remaining
            state = request('/api/state')
            assert not any(r['connection']['ssh'] for r in state['robots'])
            assert not state['tasks']
            request('/api/service/stop', {})
            process.wait(timeout=10)
            report = dict(version=bootstrap['version'], platform='Linux packaged executable',
                passed=['SSH fingerprint challenge', 'Authenticated embedded workbench HTML over real SSH',
                        'Unauthenticated IDE redirected to login', 'Raw TCP forwarding over SSH',
                        'Remote supervisor and editor descendants reaped', 'No robot-monitor connection or motion task',
                        'Controlled shutdown'], cleaned_child_processes=len(children))
            Path(args.output).write_text(json.dumps(report, indent=2) + '\n')
            print(json.dumps(report, indent=2))
        finally:
            if process.poll() is None:
                try:
                    request('/api/service/stop', {})
                    process.wait(timeout=10)
                except Exception:
                    process.terminate()
                    process.wait(timeout=10)
            ssh.close()
            echo.shutdown()
            echo.server_close()
            log.close()


if __name__ == '__main__':
    main()
