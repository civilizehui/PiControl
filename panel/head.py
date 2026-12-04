"""Bounded browser head session over one leased SSH channel."""
import json
import math
import shlex
import threading
import time
import uuid


class HeadSession:
    def __init__(self, session):
        self.session = session
        self.lock = threading.Lock()
        self.active = False
        self.id, self.reason = '', ''
        self.stdin, self.channel = None, None
        self.angles, self.command = None, None
        self.seq, self.offset, self.last_rx = -1, 0, 0

    def status(self):
        return dict(active=self.active, id=self.id, reason=self.reason, angles=self.angles,
                    command=self.command, speed=8, limits=[80,45], age=time.monotonic()-self.last_rx if self.last_rx else None)

    def start(self):
        if self.active: raise ValueError('头部控制已经启用')
        self.stop()
        self.id, self.seq, self.reason = uuid.uuid4().hex, -1, ''
        self.stdin, out, error = self.session.client.exec_command(self.session.shell('python3 -u '+shlex.quote(self.session.remote_base+'/head_control.py')), timeout=7)
        self.channel = out.channel; self.channel.settimeout(7)
        self.stdin.write(json.dumps({'id':self.id})+'\n'); self.stdin.flush()
        for line in out:
            try: record=json.loads(line)
            except ValueError: continue
            if record.get('type') == 'stopped': raise RuntimeError(record.get('reason','头部启动失败'))
            if record.get('type') == 'ready':
                self.active, self.angles, self.command = True, record['angles'], record['angles']
                self.offset = record['time']-time.time(); self.last_rx = time.monotonic()
                self.channel.settimeout(2)
                threading.Thread(target=self.read, args=(out,self.id), daemon=True).start()
                return self.status()
        raise RuntimeError('头部控制进程未就绪')

    def read(self, stream, identifier):
        try:
            for line in stream:
                record = json.loads(line)
                if identifier != self.id: return
                if record.get('type') == 'stopped': self.reason = record.get('reason','头部控制已停止')
                elif record.get('type') == 'position':
                    self.angles, self.command, self.last_rx = record['angles'], record['command'], time.monotonic()
        except Exception as exc:
            if identifier == self.id: self.reason = str(exc)
        finally:
            if identifier == self.id:
                self.active = False
                if self.channel: self.channel.close()

    def send(self, values):
        target = values.get('angles')
        sent = values.get('sent_at')
        if not isinstance(target,list) or len(target)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>limit for v,limit in zip(target,(80,45))):
            raise ValueError('头部范围：左右±80°，俯仰±45°')
        if type(sent) not in (int,float) or not abs(time.time()-sent)<1: raise ValueError('头部输入已过期')
        with self.lock:
            if values.get('id') != self.id or not self.active: raise ValueError(self.reason or '请先启用头部控制')
            seq = values.get('seq')
            if type(seq) is not int or seq<=self.seq: return {'accepted':False}
            self.seq = seq
            self.stdin.write(json.dumps(dict(seq=seq,angles=target,expires_at=time.time()+self.offset+.5))+'\n')
            self.stdin.flush()
        return dict(accepted=True, **self.status())

    def stop(self, identifier=None):
        with self.lock:
            if identifier is not None and identifier != self.id: raise ValueError('头部控制会话不匹配')
            self.active = False
            if self.channel: self.channel.close()
            self.stdin, self.channel = None, None
        return self.status()
