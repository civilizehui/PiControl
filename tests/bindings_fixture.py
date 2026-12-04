"""Local UI acceptance server. Edits temporary YAML only, never contacts a robot."""
import copy,json,os,secrets,sys,tempfile,threading,time
from pathlib import Path
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]));sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'remote'))
import bindings
from panel.app import App
from panel.model import Store,validate_robot
from server import Handler
from test_panel import ready_status
import yaml

class Session:
    def __init__(self,profile,path,connected=True):
        self.profile=profile;self.path=path;self.connected=connected;self.lock=threading.RLock();self.revision=0
        self.identity={'id':'fixture-boot:1:2','birth':time.time()-20}
        self.metadata={'keyboard':{'enabled':True},'inventory':{}}
        self.reload()
    def reload(self):
        info=bindings.snapshot(self.path,'custom',self.identity)[0];keys=info['bindings'];actions=[]
        for name,detail in bindings.catalog(self.path).items():
            key=keys.get(name,'');pending=name in info['pending']
            actions.append(dict(id=name,name=name,label=detail['label'],kind='policy',combo=key,bound=bool(key),missing=False,files=[],sequence_supported=bool(key) and not pending,binding_pending=pending,blocked_reason='此动作键位已修改，重启机器人并重新连接后生效' if pending else ''))
        self.metadata['inventory']={'actions':actions,'config_hash':info['revision'],'binding_pending_count':len(info['pending'])};self.revision+=1
    def status(self,include_metadata=True):
        s=ready_status();s['status'].update(fsm_name='DEFAULT',pose='stand',controller={'name':'running'},audio={});s.update(ssh=self.connected,fresh=self.connected,age=.1,metadata=copy.deepcopy(self.metadata) if include_metadata else None,metadata_revision=self.revision);return s
    def rpc(self,op,**values):
        if op=='bindings':return bindings.snapshot(self.path,'custom',self.identity)[0]
        if op=='binding-save':
            if 'changes' in values:result=bindings.save_batch(self.path,'custom',values['changes'],values['revision'],self.identity)
            else:result=bindings.save(self.path,'custom',values['action'],values['key'],values['revision'],self.identity)
            self.reload();result['inventory']=self.metadata['inventory'];return result
        raise ValueError('模拟环境不发送操作')
    def metadata_changed(self):self.revision+=1
    def close(self):pass

class Fixture(App):
    def connect(self,*a,**kw):raise ValueError('模拟环境不连接机器人')
    def run_sequence(self,*a,**kw):raise ValueError('模拟环境不执行运动')

if __name__=='__main__':
 with tempfile.TemporaryDirectory(prefix='binding-ui-') as folder:
    root=Path(folder);app=Fixture(Store(root));app.store.robots=[]
    for identifier,connected in [('201',True),('202',False)]:
        profile=validate_robot({'id':'qa'+identifier,'host':'192.168.2.'+identifier});app.store.robots.append(profile)
        directory=root/identifier;directory.mkdir();path=directory/'custom_action.yaml'
        path.write_text(yaml.safe_dump([{'production_type':'custom','policy_change_config':[{'name':'first','key':'x'},{'name':'second','key':'null'}],'multi_waypoint_config':[],'series_waypoint_config':[]}]))
        (directory/'base_policy.yaml').write_text(yaml.safe_dump({'policy_change_config':[{'name':'first','remark':'已分配测试动作'},{'name':'second','remark':'未分配测试动作'},{'name':'third','remark':'空余键位复用测试'}]},allow_unicode=True));(directory/'base_waypoint.yaml').write_text('{}')
        os.utime(path,(time.time()-60,time.time()-60));app.sessions[profile['id']]=Session(profile,path,connected)
    server=ThreadingHTTPServer(('127.0.0.1',18890),Handler);server.app=app;server.csrf=secrets.token_urlsafe(32)
    print('Binding UI fixture http://127.0.0.1:18890 — temporary YAML only',flush=True)
    try:server.serve_forever()
    finally:app.close();server.server_close()
