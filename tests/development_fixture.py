"""Loopback-only SSH + web IDE acceptance fixture; never contacts robots.

Run with --ide pointing at an extracted, verified code-server directory.
"""
import argparse
import json
import os
from pathlib import Path
import select
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import paramiko


class LocalSSH:
    def __init__(self, home):
        self.home = Path(home)
        self.key = paramiko.RSAKey.generate(2048)
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(16)
        self.sock.settimeout(.2)
        self.port = self.sock.getsockname()[1]
        self.stopped = threading.Event()
        self.transports, self.processes = [], []
        self.thread = threading.Thread(target=self.accept, daemon=True)
        self.thread.start()

    def accept(self):
        while not self.stopped.is_set():
            try:
                sock, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self.serve, args=(sock,), daemon=True).start()

    def serve(self, sock):
        transport = paramiko.Transport(sock)
        self.transports.append(transport)
        fixture = self

        class Auth(paramiko.ServerInterface):
            def check_auth_password(self, username, password):
                return paramiko.AUTH_SUCCESSFUL if (username, password) == ('fixture', 'fixture-only') else paramiko.AUTH_FAILED

            def get_allowed_auths(self, username):
                return 'password'

            def check_channel_request(self, kind, channel_id):
                return paramiko.OPEN_SUCCEEDED if kind == 'session' else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

            def check_channel_direct_tcpip_request(self, channel_id, origin, destination):
                if destination[0] != '127.0.0.1':
                    return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
                def forward():
                    deadline = time.monotonic() + 5
                    channel = None
                    while time.monotonic() < deadline:
                        channel = transport._channels.get(channel_id)
                        if channel:
                            break
                        time.sleep(.01)
                    if channel is None:
                        return
                    peer = None
                    try:
                        peer = socket.create_connection(destination, timeout=5)
                        while not fixture.stopped.is_set():
                            ready, _, _ = select.select([channel, peer], [], [], .2)
                            for source in ready:
                                data = source.recv(65536)
                                if not data:
                                    return
                                (peer if source is channel else channel).sendall(data)
                    except (OSError, EOFError):
                        pass
                    finally:
                        channel.close()
                        if peer:
                            peer.close()
                threading.Thread(target=forward, daemon=True).start()
                return paramiko.OPEN_SUCCEEDED

            def check_channel_exec_request(self, channel, command):
                args = shlex.split(command.decode())
                source = (Path(__file__).resolve().parents[1] / 'remote/development.py').read_text()
                from panel.development import UPLOAD_SCRIPT
                if args[:3] != ['python3', '-u', '-c'] or len(args) != 4 or args[3] not in (source, UPLOAD_SCRIPT):
                    return False
                def execute():
                    env = dict(os.environ, HOME=str(fixture.home), XDG_DATA_HOME=str(fixture.home / '.local/share'),
                        XDG_CONFIG_HOME=str(fixture.home / '.config'), XDG_CACHE_HOME=str(fixture.home / '.cache'))
                    process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
                    fixture.processes.append(process)
                    def input_pipe():
                        try:
                            while True:
                                data = channel.recv(65536)
                                if not data:
                                    break
                                process.stdin.write(data)
                                process.stdin.flush()
                        except (OSError, EOFError):
                            pass
                        finally:
                            process.stdin.close()
                    threading.Thread(target=input_pipe, daemon=True).start()
                    try:
                        for line in process.stdout:
                            channel.sendall(line)
                        channel.send_exit_status(process.wait(timeout=10))
                    except (OSError, EOFError):
                        pass
                    finally:
                        process.stdout.close()
                        channel.close()
                threading.Thread(target=execute, daemon=True).start()
                return True

        try:
            transport.add_server_key(self.key)
            transport.start_server(server=Auth())
            channels = []
            while transport.is_active() and not self.stopped.is_set():
                # Keep accepted channels referenced until closed.
                channel = transport.accept(.2)
                if channel:
                    channels.append(channel)
                channels = [channel for channel in channels if not channel.closed]
        except (OSError, EOFError, paramiko.SSHException):
            pass

    def close(self):
        self.stopped.set()
        self.sock.close()
        for transport in self.transports:
            transport.close()
        for process in self.processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
        self.thread.join(2)


def prepare_home(home, ide):
    root = Path(home) / '.local/share/pi-control/development'
    root.mkdir(parents=True)
    (root / 'code-server-4.146.0-linux-amd64-pi1').symlink_to(Path(ide).resolve())
    workspace = Path(home) / 'demo-project'
    workspace.mkdir()
    (workspace / 'hello.py').write_text('print("Hello from Pi Control")\n')
    (workspace / 'README.md').write_text('# Remote development acceptance\n\nLocal SSH fixture only.\n')
    subprocess.run(['git', 'init', '-q', str(workspace)], check=True)
    return workspace


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--ide', required=True)
    parser.add_argument('--fresh', action='store_true')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='pi-development-preview-') as home:
        os.environ['PI_PANEL_DATA_DIR'] = str(Path(home) / 'panel-data')
        from panel.app import App
        from panel.model import Store, validate_robot
        from panel.transport import fingerprint
        from server import PanelHTTPServer, Handler
        workspace = prepare_home(home, args.ide)
        if args.fresh:
            (Path(home)/'.local/share/pi-control/development/code-server-4.146.0-linux-amd64-pi1').unlink()
        ssh = LocalSSH(home)
        app = App(Store(os.environ['PI_PANEL_DATA_DIR']))
        app.store.robots = [validate_robot(dict(id='local-dev', host='127.0.0.1', port=ssh.port,
            username='fixture', robot_id='fixture', sdk_path=str(workspace)))]
        server = PanelHTTPServer(('127.0.0.1', 0), Handler)
        server.app, server.csrf = app, 'local-development-fixture-token'
        server.start_control()
        print(json.dumps(dict(url='http://127.0.0.1:%d/#development' % server.server_port,
            fingerprint=fingerprint(ssh.key), password='fixture-only', home=home)), flush=True)
        try:
            server.serve_forever()
        finally:
            app.close()
            server.server_close()
            ssh.close()


if __name__ == '__main__':
    main()
