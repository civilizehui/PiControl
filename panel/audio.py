"""Reuse a single SSH audio RPC channel, separate from motion and file transfer."""
import json
import shlex
import threading
import time
import uuid


class AudioSession:
    def __init__(self, session):
        self.session=session
        self.lock=threading.Lock()
        self.stdin,self.channel=None,None
        self.state=None
        self.waiter=None
        self.error=''
        self.generation=0

    def status(self):
        return dict(self.state) if self.state and self.state.get('managed') else None

    def start(self):
        self.close()
        self.stdin,out,error=self.session.client.exec_command('python3 -u '+shlex.quote(self.session.remote_base+'/audio_control.py'),timeout=4)
        self.channel=out.channel;self.channel.settimeout(4)
        self.stdin.write(json.dumps({k:self.session.profile[k] for k in ('robot_id','agent_port')})+'\n');self.stdin.flush()
        for line in out:
            try:r=json.loads(line)
            except ValueError:continue
            if r.get('type')=='error':raise RuntimeError(r['error'])
            if r.get('type')=='ready':
                self.error='';self.channel.settimeout(None)
                threading.Thread(target=self.read,args=(out,self.generation),daemon=True).start();return
        raise RuntimeError('音乐控制连接未就绪')

    def read(self, stream, generation):
        try:
            for line in stream:
                r=json.loads(line)
                if generation!=self.generation:return
                if r.get('type')=='status':self.state=r['status']
                elif r.get('type')=='result':
                    pending=self.waiter
                    if pending and pending['id']==r.get('id'):
                        if 'result' in r:self.state=r['result']
                        pending['reply']=r;pending['event'].set()
                elif r.get('type')=='error':self.error=r['error']
        except Exception as exc:
            if generation==self.generation:self.error=str(exc)
        finally:
            if generation==self.generation:
                self.error=self.error or '音乐控制连接已关闭'
                if self.state:self.state=dict(self.state,playing=False,paused=False,file=None)
                if self.waiter:self.waiter['event'].set()

    def command(self, audio):
        self.session.require_fresh()
        if not self.lock.acquire(timeout=.5):raise ValueError('音乐操作正在处理，请稍后重试')
        try:
            if not self.channel or self.channel.closed or self.error:self.start()
            pending={'id':uuid.uuid4().hex,'event':threading.Event()}
            self.waiter=pending
            self.stdin.write(json.dumps({'id':pending['id'],'audio':audio},ensure_ascii=False)+'\n');self.stdin.flush()
            if not pending['event'].wait(4):
                self.close()
                raise RuntimeError('音乐操作未收到回执，已关闭播放连接；请核对状态')
            reply=pending.get('reply')
            if not reply or reply.get('error'):raise RuntimeError((reply or {}).get('error') or self.error)
            return reply['result']
        finally:
            self.waiter=None;self.lock.release()

    def close(self):
        self.generation+=1
        if self.channel:self.channel.close()
        self.stdin,self.channel=None,None
        if self.waiter:self.waiter['event'].set()
        if self.state:self.state=dict(self.state,playing=False,paused=False,file=None)
