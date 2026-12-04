"""Bounded, leased JPEG preview through the existing authenticated SSH session."""
import base64
import json
import re
import shlex
import threading
import time
import uuid


class Camera:
    def __init__(self, session):
        self.session = session
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.sequence = 0
        self.dimensions = (0, 0)
        self.id = None
        self.stdin = None
        self.channel = None
        self.jpeg = None
        self.stamp = 0
        self.error = ''
        self.ready = threading.Event()

    def command(self):
        return 'python3 -u '+shlex.quote(self.session.remote_base+'/camera.py')

    def list(self):
        self.session.require_fresh()
        _, out, err = self.session.client.exec_command(self.command()+' --list', timeout=6)
        result = json.loads(out.read(65536))
        if result.get('error'):
            raise RuntimeError(result['error'])
        return result

    def start(self, device, view, resolution=720, fps=30):
        self.session.require_fresh()
        if not isinstance(device, str) or not re.fullmatch(r'/dev/video[0-9]+', device):
            raise ValueError('摄像头设备无效')
        if view not in ('left','right','stereo'):
            raise ValueError('画面模式无效')
        if type(resolution) is not int or resolution not in (480, 720) or type(fps) is not int or fps not in (15, 30):
            raise ValueError('相机参数无效')
        with self.lock:
            if self.id:
                raise ValueError('已有相机预览，请先关闭或等待预览超时')
            self.id = uuid.uuid4().hex
            identifier = self.id
            self.jpeg, self.stamp, self.error = None, 0, ''
            self.sequence = 0
            self.dimensions = (0, 0)
            self.ready.clear()
            try:
                self.stdin, out, err = self.session.client.exec_command(
                    self.command()+' --device '+shlex.quote(device)+' --view '+shlex.quote(view)+' --resolution '+str(resolution)+' --fps '+str(fps), timeout=10)
                self.channel = out.channel
                self.channel.settimeout(10)
            except Exception:
                self.id = None
                raise
            threading.Thread(target=self.read, args=(identifier, out), daemon=True).start()
        if not self.ready.wait(9):
            self.stop(identifier)
            raise RuntimeError('读取摄像头超时，请检查设备或其他程序占用')
        with self.lock:
            if self.id != identifier or self.jpeg is None:
                error = self.error or '摄像头未返回画面'
                self.stop(identifier)
                raise RuntimeError(error)
        return dict(id=identifier, device=device, view=view, resolution=resolution, fps=fps)

    def read(self, identifier, out):
        try:
            while True:
                line = out.readline(2*1024*1024)
                if not line:
                    break
                if len(line) >= 2*1024*1024:
                    raise RuntimeError('相机帧超出预览大小限制')
                record = json.loads(line)
                if record.get('error'):
                    raise RuntimeError(record['error'])
                jpeg = base64.b64decode(record['jpeg'], validate=True)
                if not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9'):
                    raise RuntimeError('相机帧格式无效')
                with self.lock:
                    if self.id != identifier:
                        return
                    self.jpeg, self.stamp = jpeg, time.monotonic()
                    self.sequence += 1
                    self.dimensions = (int(record.get('width', 0)), int(record.get('height', 0)))
                    self.changed.notify_all()
                    self.ready.set()
        except Exception as exc:
            with self.lock:
                if self.id == identifier:
                    self.error = str(exc)
        finally:
            with self.lock:
                if self.id == identifier:
                    self.error = self.error or '预览已停止或连接已断开，请重新开启'
                    self.stop(identifier)
                    self.ready.set()

    def frame(self, identifier):
        return self.frame_snapshot(identifier)[0]

    def frame_snapshot(self, identifier, after=None):
        self.session.require_fresh()
        with self.lock:
            if not identifier or self.id != identifier:
                raise ValueError(self.error or '预览已关闭，请重新开启')
            if after is not None and self.sequence <= after:
                self.changed.wait_for(lambda: self.id != identifier or self.sequence > after, timeout=.75)
            if self.id != identifier:
                raise ValueError(self.error or '预览已关闭')
            if not self.jpeg or time.monotonic()-self.stamp > 2:
                raise ValueError('画面已过期，预览已暂停')
            self.stdin.write('\n')
            self.stdin.flush()
            if after is not None and self.sequence <= after:
                return None
            return self.jpeg, self.sequence, self.dimensions

    def stop(self, identifier=None):
        with self.lock:
            if identifier is not None and self.id != identifier:
                return {'stopped': False}
            self.id = None
            if self.stdin:
                try:
                    self.stdin.write('stop\n')
                    self.stdin.flush()
                    self.stdin.channel.shutdown_write()
                except Exception:
                    pass
            if self.channel:
                self.channel.close()
            self.stdin, self.channel, self.jpeg = None, None, None
            self.changed.notify_all()
            return {'stopped': True}
