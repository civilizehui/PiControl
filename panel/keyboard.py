"""One browser's leased keyboard channel; no robot input on construction."""
import json
import shlex
import threading
import time
import uuid


class KeyboardSession:
    def __init__(self, session, log):
        self.session, self.log = session, log
        self.id = 'pi-keyboard-'+uuid.uuid4().hex
        self.active, self.reason, self.stdin = False, '', None
        self.lock = threading.RLock()
        self.seq, self.offset = -1, 0
        self.done = threading.Event()

    def start(self):
        s = self.session
        self.stdin, out, error = s.client.exec_command(s.shell('python3 -u '+shlex.quote(s.remote_base+'/keyboard_control.py')),timeout=12)
        self.channel = out.channel
        self.channel.settimeout(12)
        self.stdin.write(json.dumps(dict(keyboard_id=self.id,robot_id=s.profile['robot_id'],agent_port=s.profile['agent_port']))+'\n')
        self.stdin.flush()
        for line in out:
            try:record = json.loads(line)
            except ValueError:continue
            if record.get('type') == 'ready':
                self.offset = record['time']-time.time()
                self.active = True
                self.channel.settimeout(None)
                threading.Thread(target=self.monitor,args=(out,),daemon=True).start()
                return self.status()
            if record.get('type') == 'stopped':
                self.channel.close()
                raise RuntimeError(record.get('reason','键盘启动失败'))
        raise RuntimeError('键盘控制进程未就绪')

    def monitor(self, stream):
        try:
            for line in stream:
                try:r = json.loads(line)
                except ValueError:continue
                if r.get('type') == 'stopped':
                    self.reason = r.get('reason','键盘已停止')
        except Exception as exc:
            self.reason = str(exc)
        finally:
            self.active = False
            self.done.set()
            self.log('info','键盘控制已停止：'+self.reason,self.session.profile['id'])

    def send(self, identifier, seq, value, sent_at):
        from .model import keyboard_axes
        value = keyboard_axes(value)
        if not isinstance(sent_at,(int,float)) or not abs(time.time()-sent_at)<1:
            raise ValueError('键盘输入已过期')
        with self.lock:
            if identifier != self.id or not self.active:
                raise ValueError('键盘会话已结束，请重新启用')
            if not isinstance(seq,int) or isinstance(seq,bool) or seq<=self.seq:
                return {'accepted':False}
            self.seq = seq
            try:
                self.stdin.write(json.dumps(dict(seq=seq,axes=value,expires_at=time.time()+self.offset+.5))+'\n')
                self.stdin.flush()
            except Exception:
                self.active = False
                raise
        return {'accepted':True}

    def stop(self, identifier=None):
        with self.lock:
            if identifier is not None and identifier != self.id:
                raise ValueError('键盘会话不匹配')
            if self.active:
                self.active = False
                self.seq += 1
                try:
                    self.stdin.write(json.dumps(dict(seq=self.seq,stop=True))+'\n')
                    self.stdin.flush()
                    self.stdin.channel.shutdown_write()
                except Exception:
                    pass
        if self.stdin and not self.done.wait(1.0):
            self.stdin.channel.close()
        return self.status()

    def status(self):
        return {'active':self.active,'id':self.id,'reason':self.reason}
