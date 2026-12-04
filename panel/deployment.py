"""Persistent deployment jobs. Remote work is detached, never replayed after failure."""
import json
import copy
from pathlib import Path
import shlex
import threading
import time
import uuid
from .model import save_json
from .packages import Packages

TERMINAL={'prepared','installed','reloaded','rolled_back','failed'}

class Deployments:
    def __init__(self,app):
        self.app=app;self.packages=Packages(app.store.directory);self.file=app.store.directory/'deployments.json';self.lock=threading.RLock()
        self.jobs=json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else []
        for job in self.jobs:
            if job['state']=='reloaded':job['phase']='已重新加载原有运控；实时状态见机器人总览'
            if job['state'] not in TERMINAL:job.update(state='unknown',error='服务已重启，请核对机器人端结果；不会重发部署')
    def persist(self):
        with self.lock:save_json(self.file,self.jobs)
    def snapshots(self):
        with self.lock:
            jobs=[j for j in self.jobs if j['state'] in TERMINAL][-30:]+[j for j in self.jobs if j['state'] not in TERMINAL]
            return copy.deepcopy(sorted(jobs,key=lambda j:j['created']))
    def get(self,identifier):
        with self.lock:
            job=next((j for j in self.jobs if j['id']==identifier),None)
            if job is None:raise ValueError('部署记录不存在')
            return job
    def busy(self,robot):
        with self.lock:return any(j['robot']==robot and j['state'] not in TERMINAL for j in self.jobs)
    def reserve(self,robot,operation,values):
        app=self.app
        with app.lock:
            if app.store.get_robot(robot).get('gamepad_only'):raise ValueError('该机器人保留手柄，本次不部署')
            if app.active_tasks(robot) or robot in app.control_operations or app.manual_control_active(robot) or self.busy(robot):raise ValueError('机器人有任务、键盘、头部或部署占用')
            session=app.get_session(robot)
            if operation in ('prepare','apply','rollback'):
                status=session.status()
                if not status['fresh']:raise ValueError('需要正常连接并读取实时状态')
                if operation!='prepare' and (status['status'].get('pose')!='crouch' or values.get('stop_ready') is not True):raise ValueError('请先恢复初始蹲姿，并确认可靠支撑和允许停止运控')
            elif not session.status()['ssh']:raise ValueError('请先建立SSH连接')
            if operation=='restart' and values.get('stop_ready') is not True:raise ValueError('请确认机器人仍在初始蹲姿并可安全重新加载')
            app.control_operations.add(robot)
            return session
    def prepare(self,package,robot,label=''):
        self.packages.get(package)
        session=self.reserve(robot,'prepare',{})
        job=dict(id=uuid.uuid4().hex[:24],package=package,robot=robot,label=str(label)[:80],state='preparing',operation='prepare',created=time.time(),logs=[],phase='上传与预检查')
        with self.lock:self.jobs.append(job);self.persist()
        threading.Thread(target=self.follow,args=(job,session,'prepare',{},True),daemon=True).start()
        return {'id':job['id']}
    def action(self,identifier,operation,values):
        job=self.get(identifier)
        if operation=='reconcile':
            session=self.app.get_session(job['robot'])
            if job['state']!='unknown':raise ValueError('仅结束待核对的部署可读取原结果')
            with self.app.lock:self.app.control_operations.add(job['robot'])
            threading.Thread(target=self.follow,args=(job,session,job['operation'],{},False),daemon=True).start();return {'id':job['id']}
        if operation not in ('apply','rollback','restart'):raise ValueError('未知部署操作')
        if operation=='apply' and job['state']!='prepared':raise ValueError('请先完成部署预检查')
        if operation=='rollback' and not job.get('receipt'):raise ValueError('没有可回退的安装记录')
        session=self.reserve(job['robot'],operation,values)
        job.update(state='running',operation=operation,error=None,launch_attempted=False,phase={'apply':'准备安全停机与部署','restart':'准备重新加载原有运控','rollback':'准备安全停机与回退'}[operation],run_id=uuid.uuid4().hex[:24])
        with self.lock:self.persist()
        threading.Thread(target=self.follow,args=(job,session,operation,values,True),daemon=True).start();return {'id':job['id']}
    def upload(self,job,session):
        package=self.packages.get(job['package']);source=self.packages.folder(job['package'])/'source'/package['name']
        remote='/home/nvidia/pi_panel_deployments/'+job['id'];job['remote']=remote
        with session.sftp() as s:
            try:s.mkdir('/home/nvidia/pi_panel_deployments',mode=0o700)
            except IOError:
                if s.normalize('/home/nvidia/pi_panel_deployments')!='/home/nvidia/pi_panel_deployments':raise ValueError('远端部署根目录异常')
            s.mkdir(remote,mode=0o700);s.mkdir(remote+'/source',mode=0o700);s.mkdir(remote+'/source/'+package['name'],mode=0o700)
            for p in source.iterdir():
                if p.is_file():s.put(str(p),remote+'/source/'+package['name']+'/'+p.name)
        job['name']=package['name'];return remote
    def follow(self,job,session,operation,values,launch):
        app=self.app
        try:
            if launch:
                if operation=='prepare':
                    self.upload(job,session);job['run_id']=uuid.uuid4().hex[:24]
                request=dict(operation=operation,stage=job['id'],run_id=job['run_id'],name=job['name'],label=job['label'],key=values.get('key'),stop_ready=values.get('stop_ready') is True,prefer_amp=values.get('prefer_amp') is True)
                req=job['remote']+'/request_'+job['run_id']+'.json';log=job['remote']+'/events_'+job['run_id']+'.jsonl'
                session.write_json(req,request)
                if operation in ('apply','rollback','restart'):session.maintenance=True
                command='nohup python3 -u '+shlex.quote(session.remote_base+'/deployment.py')+' < '+shlex.quote(req)+' > '+shlex.quote(log)+' 2>&1 &'
                job['launch_attempted']=True
                with self.lock:self.persist()
                _,stdout,_=session.client.exec_command(session.shell(command),timeout=10);stdout.channel.recv_exit_status()
            result_file=job['remote']+'/result_'+job['run_id']+'.json';offset=0;buffer=b'';deadline=time.monotonic()+1800
            while time.monotonic()<deadline:
                with session.sftp() as s:
                    try:
                        with s.open(job['remote']+'/events_'+job['run_id']+'.jsonl','rb') as f:f.seek(offset);raw=f.read(65536);offset+=len(raw)
                    except IOError:raw=b''
                    buffer+=raw
                    while b'\n' in buffer:
                        line,buffer=buffer.split(b'\n',1)
                        if not line:continue
                        try:r=json.loads(line)
                        except ValueError:r={'text':line.decode('utf-8','replace')[:600]}
                        if r.get('type')=='progress':job['phase']=r['text']
                        job['logs'].append(r.get('text') or r.get('message') or ('完成' if r.get('type')=='result' else str(r)[:600]));job['logs']=job['logs'][-100:]
                    try:
                        with s.open(result_file) as f:result=json.loads(f.read())
                    except IOError:result=None
                with self.lock:self.persist()
                if result:
                    if not result['ok']:raise ValueError(result['error'])
                    data=result['result']
                    if operation=='prepare':job.update(state='prepared',plan=data,phase='检查完成，等待部署')
                    elif operation=='apply':job.update(state='installed',receipt=data,phase='磁盘部署完成，待重新加载')
                    elif operation=='rollback':job.update(state='rolled_back',rolled_back=True,phase='已回退，待重新加载')
                    else:
                        job.update(state='reloaded',reload_result=data,phase='已重新加载原有运控；实时状态见机器人总览')
                        if session.mon_channel:session.mon_channel.close()
                        session.last_rx=0;session.verified_control=None
                        threading.Thread(target=session.monitor,daemon=True).start()
                    app.log('info','动作部署：'+job['phase'],job['robot']);return
                time.sleep(.7)
            raise RuntimeError('部署超过等待时限，请核对机器人端原结果；不会重发')
        except Exception as exc:
            job.update(state='failed' if isinstance(exc,ValueError) or not job.get('launch_attempted') else 'unknown',error=str(exc),phase='部署失败' if isinstance(exc,ValueError) else '结果待核对')
            app.log('error','动作部署：'+str(exc),job['robot'])
        finally:
            session.maintenance=False
            with app.lock:app.control_operations.discard(job['robot'])
            with self.lock:self.persist()
