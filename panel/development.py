"""Independent SSH connection and bounded loopback forwarding for the web IDE."""
import json
import hashlib
import secrets
import select
import shlex
import socket
import socketserver
import threading
import time
import uuid
from urllib.parse import urlencode

import paramiko
from .model import DATA, ROOT
from .transport import ConfirmKey



UPLOAD_SCRIPT = '''import sys,json,hashlib,tempfile,os
from pathlib import Path
s=sys.stdin.buffer
h=json.loads(s.readline())
root=Path.home()/'.local/share/pi-control/development/archives'
root.mkdir(parents=True,exist_ok=True,mode=0o700)
name=h['sha256']
assert len(name)==64 and all(c in '0123456789abcdef' for c in name)
assert 0<h['bytes']<600*1024*1024
fd,tmp=tempfile.mkstemp(prefix='.upload-',dir=str(root))
try:
 d=hashlib.sha256();remaining=h['bytes']
 with os.fdopen(fd,'wb') as out:
  while remaining:
   b=s.read(min(262144,remaining))
   if not b:raise RuntimeError('incomplete upload')
   out.write(b);d.update(b);remaining-=len(b)
 if d.hexdigest()!=name:raise RuntimeError('checksum mismatch')
 os.replace(tmp,str(root/(name+'.tar.gz')))
 print('OK',flush=True)
finally:
 if os.path.exists(tmp):os.unlink(tmp)
'''

class Tunnel(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False

    def __init__(self, transport, port, slots=None):
        self.transport, self.remote_port = transport, port
        self.slots = slots or threading.BoundedSemaphore(32)
        self.peers = set()
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        super().__init__(('127.0.0.1', 0), Forward)
        self.thread = threading.Thread(target=self.serve_forever, kwargs={'poll_interval': .1}, daemon=True)
        self.thread.start()

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def close(self):
        self.stopped.set()
        self.shutdown()
        with self.lock:
            peers = list(self.peers)
        for peer in peers:
            try:
                peer.close()
            except OSError:
                pass
        self.server_close()
        self.thread.join(2)


class Forward(socketserver.BaseRequestHandler):
    def handle(self):
        channel = None
        try:
            channel = self.server.transport.open_channel(
                'direct-tcpip', ('127.0.0.1', self.server.remote_port), self.client_address, timeout=5)
            if channel is None:
                return
            with self.server.lock:
                if self.server.stopped.is_set():
                    return
                self.server.peers.update((self.request, channel))
            self.request.settimeout(5)
            channel.settimeout(5)
            while not self.server.stopped.is_set():
                ready, _, _ = select.select([self.request, channel], [], [], 1)
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    (channel if source is self.request else self.request).sendall(data)
        except (OSError, EOFError, paramiko.SSHException):
            pass
        finally:
            if channel:
                channel.close()
            with self.server.lock:
                self.server.peers.discard(self.request)
                self.server.peers.discard(channel)


class DevelopmentSession:
    def __init__(self, profile, values):
        self.id = uuid.uuid4().hex
        self.profile = dict(profile)
        self.folder = values.get('folder') or profile.get('sdk_path') or '~'
        if not isinstance(self.folder, str) or len(self.folder) > 4096 or any(c in self.folder for c in '\x00\r\n'):
            raise ValueError('远端目录格式无效')
        self.allow_install = values.get('install') is True
        self.password = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.client = paramiko.SSHClient()
        self.channel = self.tunnel = self.worker = self.lease_thread = None
        self.forwards = {}
        self.forward_slots = threading.BoundedSemaphore(32)
        self.phase, self.message = 'connecting', '建立独立开发连接'
        self.last_seen = time.monotonic()

    def update(self, phase, message=''):
        with self.lock:
            self.phase, self.message = phase, message

    def connect(self, values):
        self.client.load_system_host_keys()
        if (DATA / 'known_hosts').exists():
            self.client.load_host_keys(str(DATA / 'known_hosts'))
        self.client.set_missing_host_key_policy(ConfirmKey(values.get('trust_fingerprint')))
        try:
            password = values.get('password', '')
            self.client.connect(self.profile['host'], port=self.profile['port'], username=self.profile['username'],
                password=password or None, key_filename=values.get('key_path') or None,
                allow_agent=not bool(password), look_for_keys=not bool(password),
                timeout=6, auth_timeout=6, banner_timeout=6)
            self.client.get_transport().set_keepalive(5)
            with self.lock:
                if self.closed.is_set():
                    raise RuntimeError('开发连接已取消')
                self.worker = threading.Thread(target=self.run, daemon=True)
                self.worker.start()
        except Exception as exc:
            message = str(exc)
            if isinstance(values.get('password'), str) and values['password']:
                message = message.replace(values['password'], '[redacted]')
            with self.lock:
                if not self.closed.is_set():
                    self.phase, self.message = 'error', message
            self.close(preserve_error=True)
            # A stop can race with connect before Paramiko assigns transport.
            self.client.close()
            raise

    def run(self):
        try:
            script = (ROOT / 'remote/development.py').read_text(encoding='utf-8')
            transport = self.client.get_transport()
            channel = transport.open_session(timeout=10)
            with self.lock:
                if self.closed.is_set():
                    channel.close()
                    return
                self.channel = channel
            channel.set_combine_stderr(True)
            channel.settimeout(10)
            channel.exec_command('python3 -u -c ' + shlex.quote(script))
            channel.sendall((json.dumps({'id': self.id, 'folder': self.folder,
                'password': self.password, 'install': self.allow_install}) + '\n').encode())
            self.lease_thread = threading.Thread(target=self.lease, daemon=True)
            self.lease_thread.start()
            channel.settimeout(None)
            with channel.makefile('rb') as stream:
                while not self.closed.is_set():
                    line = stream.readline(16385)
                    if not line:
                        break
                    if len(line) > 16384:
                        raise RuntimeError('开发环境返回内容异常')
                    try:
                        record = json.loads(line)
                    except (ValueError, UnicodeError):
                        raise RuntimeError('远端需要可运行的 Python 3.8+：' + line.decode('utf-8', 'replace')[:500])
                    phase = record.get('state')
                    if phase == 'need_runtime':
                        self.upload_runtime(record)
                        channel.sendall(b'runtime_ready\n')
                        continue
                    if phase == 'error':
                        raise RuntimeError(record.get('message', '远程开发环境出错'))
                    if phase == 'ready':
                        port = record.get('port')
                        if type(port) is not int or not 1 <= port <= 65535:
                            raise RuntimeError('开发环境端口无效')
                        tunnel = Tunnel(transport, port)
                        with self.lock:
                            if self.closed.is_set():
                                tunnel.close()
                                return
                            self.tunnel = tunnel
                            self.folder = record['folder']
                        self.update('ready', '开发环境已就绪')
                    elif phase in ('installing', 'starting', 'stopped'):
                        self.update(phase, record.get('message', ''))
            if not self.closed.is_set() and self.phase != 'stopped':
                raise RuntimeError('开发 SSH 会话已断开，请重新连接')
        except Exception as exc:
            if not self.closed.is_set():
                self.update('error', str(exc).replace(self.password, '[redacted]'))
        finally:
            self.close(preserve_error=True)

    def upload_runtime(self, record):
        arch = record.get('arch')
        manifest = json.loads((ROOT/'editor_runtime/manifest.json').read_text())
        if arch not in ('amd64', 'arm64') or arch not in manifest:
            raise RuntimeError('不支持的远端编辑器架构')
        item = manifest[arch]
        if record.get('sha256') != item['sha256']:
            raise RuntimeError('编辑器安装版本不匹配')
        path = ROOT/'editor_runtime'/item['file']
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024*1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != item['sha256'] or path.stat().st_size != item['bytes']:
            raise RuntimeError('本机编辑器安装包损坏，请重新安装面板')
        self.update('installing', '正在上传远程编辑器')

        transfer = self.client.get_transport().open_session(timeout=10)
        try:
            transfer.settimeout(30)
            transfer.set_combine_stderr(True)
            transfer.exec_command('python3 -u -c '+shlex.quote(UPLOAD_SCRIPT))
            transfer.sendall((json.dumps(item)+'\n').encode())
            with path.open('rb') as stream:
                while chunk := stream.read(262144):
                    if self.closed.is_set():
                        raise RuntimeError('开发连接已取消')
                    transfer.sendall(chunk)
            transfer.shutdown_write()
            response = transfer.makefile('rb').read(4096)
            if response.strip() != b'OK' or transfer.recv_exit_status() != 0:
                raise RuntimeError('编辑器上传失败：'+response.decode('utf-8','replace')[:1000])
        finally:
            transfer.close()

    def lease(self):
        while not self.closed.wait(10):
            # Browser status polls renew the lease, also while another panel page
            # is selected. Closing all tabs releases the remote IDE after 30 min.
            if time.monotonic() - self.last_seen > 1800:
                self.update('error', '面板已关闭超过30分钟，开发环境已释放')
                self.close(preserve_error=True)
                return
            try:
                with self.lock:
                    channel = self.channel
                if channel is None:
                    return
                channel.sendall(b'heartbeat\n')
            except (OSError, EOFError):
                self.update('error', '开发 SSH 会话已断开，请重新连接')
                self.close(preserve_error=True)
                return

    def status(self):
        with self.lock:
            self.last_seen = time.monotonic()
            result = {'id': self.id, 'robot': self.profile['id'], 'state': self.phase,
                'message': self.message, 'folder': self.folder,
                'forwards': [{'remote': port, 'local': tunnel.server_address[1]}
                             for port, tunnel in self.forwards.items()]}
            if self.phase == 'ready' and self.tunnel:
                result.update(origin='http://127.0.0.1:%d' % self.tunnel.server_address[1],
                    query=urlencode({'folder': self.folder}), password=self.password)
            return result

    def forward(self, port, remove=False):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('远端端口范围为1–65535')
        closing = None
        with self.lock:
            if self.closed.is_set() or self.phase != 'ready':
                raise ValueError('请先连接开发环境')
            if remove:
                closing = self.forwards.pop(port, None)
            elif port not in self.forwards:
                if len(self.forwards) >= 8:
                    raise ValueError('最多同时转发8个端口')
                self.forwards[port] = Tunnel(self.client.get_transport(), port, self.forward_slots)
        if closing:
            closing.close()
        return self.status()

    def close(self, preserve_error=False):
        with self.lock:
            if self.closed.is_set():
                return
            self.closed.set()
            channel, tunnel = self.channel, self.tunnel
            forwards = list(self.forwards.values())
            self.forwards.clear()
            self.channel = self.tunnel = None
            if not preserve_error or self.phase != 'error':
                self.phase, self.message = 'stopped', '开发连接已关闭'
            self.password = ''
        if tunnel:
            tunnel.close()
        for forward in forwards:
            forward.close()
        if channel:
            try:
                channel.sendall(b'stop\n')
                channel.shutdown_write()
                # Allow supervisor to kill/wait for its owned process group.
                deadline = time.monotonic() + 5
                while not channel.exit_status_ready() and time.monotonic() < deadline:
                    time.sleep(.05)
            except (OSError, EOFError):
                pass
            channel.close()
        self.client.close()


class Development:
    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.session = None

    def start(self, values):
        profile = self.app.store.get_robot(values.get('robot'))
        session = DevelopmentSession(profile, values)
        with self.lock:
            if self.session and not self.session.closed.is_set():
                raise ValueError('已有开发会话，请先停止当前环境')
            self.session = session
        session.connect(values)
        return session.status()

    def status(self):
        with self.lock:
            session = self.session
        return session.status() if session else {'state': 'stopped'}

    def stop(self, identifier=None):
        with self.lock:
            session = self.session
            if session and identifier and identifier != session.id:
                raise ValueError('开发会话已变化，请刷新页面')
        if session:
            session.close()
        return {'state': 'stopped'}

    def forward(self, values):
        with self.lock:
            session = self.session
            if not session or values.get('id') != session.id:
                raise ValueError('开发会话已变化，请刷新页面')
        return session.forward(values.get('port'), values.get('remove') is True)

    close = stop
