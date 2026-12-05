"""Transactional action-key editing. Writes configuration only; never sends Joy."""
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid
import yaml

FIELDS=('policy_change_config','multi_waypoint_config','series_waypoint_config')
KEY_POOL=['A','B','X','Y']+[t+'+'+b for t in ('LT','RT') for b in ('A','B','X','Y','LB','RB','BACK','START')]+['LT+RT+A','LT+RT+X']
ORDER=['LT','RT','LB','RB','A','B','X','Y','BACK','START','CENTER','L','R','DPU','DPD','DPL','DPR']

def canonical(value):
    if value is None or str(value).strip().lower() in ('','null','none'):return ''
    parts=[p.strip().upper() for p in str(value).split('+')]
    if len(parts)!=len(set(parts)) or any(p not in ORDER for p in parts):raise ValueError('键位格式无效')
    return '+'.join(sorted(parts,key=ORDER.index))

class Loader(yaml.SafeLoader):pass
def mapping(loader,node,deep=False):
    result={}
    for key,value in node.value:
        k=loader.construct_object(key,deep=deep)
        if k in result:raise ValueError('配置包含重复字段：'+str(k))
        result[k]=loader.construct_object(value,deep=deep)
    return result
Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,mapping)
def load(text):return yaml.load(text,Loader=Loader)
def sha(raw):return hashlib.sha256(raw).hexdigest()

def controller_identity():
    found=[]
    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    boot=int(next(line.split()[1] for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime ')))
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():continue
        try:
            args=(proc/'cmdline').read_bytes().split(b'\0')
            if Path(os.fsdecode(args[0])).name!='sim2real_master_node':continue
            ticks=int((proc/'stat').read_text().rsplit(')',1)[1].split()[19])
            found.append(dict(id=boot_id+':'+proc.name+':'+str(ticks),birth=boot+ticks/os.sysconf('SC_CLK_TCK')))
        except (OSError,ValueError,IndexError):continue
    return found[0] if len(found)==1 else None

def active_path():
    import rospy
    params=rospy.get_param('/sim2real_master_node',{})
    production=params.get('production_type','custom')
    if not re.fullmatch(r'[A-Za-z0-9_]{1,60}',str(production)):raise ValueError('机器人生产配置类型无效')
    folder=Path(params.get('action_path','/nonexistent')).resolve()
    path=folder/(production+'_action.yaml')
    if not path.is_file():path=folder/'custom_action.yaml'
    if path.is_symlink() or not path.is_file():raise ValueError('没有可编辑的机器人键位配置')
    return path,production

def matching_sections(document, production):
    sections = document if isinstance(document, list) else [document]
    return [section for section in sections if isinstance(section, dict)
            and section.get('production_type', production) == production]

def section_of(document,production):
    matched = matching_sections(document, production)
    if len(matched)!=1:raise ValueError('需要唯一的当前生产配置分区')
    section=matched[0];seen=set()
    for field in FIELDS:
        rows=section.get(field,[]) or []
        if not isinstance(rows,list):raise ValueError('动作键位分区不是列表')
        for row in rows:
            if not isinstance(row,dict) or not isinstance(row.get('name'),str) or row['name'] in seen:raise ValueError('配置存在无效或重复动作名')
            seen.add(row['name']);canonical(row.get('key'))
    return section

def key_map(section):return {r['name']:canonical(r.get('key')) for field in FIELDS for r in section.get(field,[]) or []}
def journal_path(path):return path.parent/('.'+path.name+'.pi-panel-bindings.json')
def pending_state(path,current,identity=None):
    file=journal_path(path)
    if not file.exists():return {},None
    try:
        state=json.loads(file.read_text(encoding='utf-8'))
        if not isinstance(state.get('baseline'),dict):raise ValueError('baseline')
        identity=identity if identity is not None else controller_identity()
        restarted=identity and identity['id']!=state['controller_id'] and identity['birth']>max(state['written_at'],path.stat().st_mtime)+1
        baseline=current if restarted else state['baseline']
        pending={name:baseline.get(name,'') for name in set(baseline)|set(current) if baseline.get(name,'')!=current.get(name,'')}
        return pending,state
    except (OSError,ValueError,KeyError,TypeError):
        return {name:None for name in current},dict(error='键位变更记录无法读取，请恢复备份后重新核对')

def annotate(path,production,actions,*,section=None):
    if section is None:
        section=section_of(load(path.read_text(encoding='utf-8')),production)
    pending,_=pending_state(path,key_map(section))
    for action in actions:
        if action['id'] in pending:
            action['binding_pending']=True;action['previous_combo']=pending[action['id']]
            action['blocked_reason']='此动作键位已修改，重启机器人并重新连接后生效'
            action['sequence_supported']=False
    return len(pending)

def catalog(path):
    result={}
    for filename in ('base_policy.yaml','base_waypoint.yaml'):
        document=load((path.parent/filename).read_text(encoding='utf-8')) or {}
        for field in FIELDS:
            for row in document.get(field,[]) or []:
                if row['name'] in result:raise ValueError('基础动作名称重复')
                result[row['name']]={'field':field,'label':row.get('remark') or row['name']}
    return result

def snapshot(path,production,identity=None):
    raw=path.read_bytes();document=load(raw.decode('utf-8'));section=section_of(document,production);current=key_map(section)
    identity=identity if identity is not None else controller_identity()
    pending,state=pending_state(path,current,identity)
    resources=[raw]+[(path.parent/f).read_bytes() for f in ('base_policy.yaml','base_waypoint.yaml')]
    resources.append(journal_path(path).read_bytes() if journal_path(path).exists() else b'')
    revision=sha(b'\0'.join(resources)+json.dumps(identity,sort_keys=True).encode())
    choices=[]
    for key in KEY_POOL:
        occupied=[name for name,value in current.items() if value==key]
        choices.append(dict(key=key,occupied=occupied))
    return dict(revision=revision,keys=choices,bindings=current,pending=pending,editable=bool(identity) and not (state or {}).get('error'),reason=(state or {}).get('error') or ('' if identity else '未核对到唯一运控进程，请在总览确认机器人运控在线'),requires_restart=True),document,section,identity

def edit_text(text,production,field,name,key,label):
    before=load(text);updated=copy.deepcopy(before);section=section_of(updated,production)
    rows=section.setdefault(field,[])
    if rows is None:rows=section[field]=[]
    row=next((r for r in rows if r['name']==name),None)
    if row is None:rows.append(dict(name=name,key=key.lower() if key else 'null',remark=label))
    else:row['key']=key.lower() if key else 'null'
    # Scalar edits retain exact comments/formatting. Structural insertions preserve
    # every parsed setting, with a complete original-file backup before writing.
    tree=yaml.compose(text);sections=tree.value if isinstance(tree,yaml.SequenceNode) else [tree]
    original_sections=before if isinstance(before,list) else [before]
    index=next(i for i,s in enumerate(original_sections) if s.get('production_type',production)==production)
    node=sections[index];fields={k.value:v for k,v in node.value}
    original=section_of(before,production);old_rows=original.get(field,[]) or []
    match=next((i for i,r in enumerate(old_rows) if r['name']==name),None)
    seq=fields.get(field)
    if match is not None and isinstance(seq,yaml.SequenceNode):
        key_node=next((v for k,v in seq.value[match].value if k.value=='key'),None)
        if isinstance(key_node,yaml.ScalarNode):
            edited=text[:key_node.start_mark.index]+json.dumps(row['key'],ensure_ascii=False)+text[key_node.end_mark.index:]
            if load(edited)!=updated:raise ValueError('键位修改影响了其他配置，未写入')
            return edited
    # A new row/field uses a structural representation; validate its full semantics.
    edited=yaml.safe_dump(updated,allow_unicode=True,sort_keys=False)
    if load(edited)!=updated:raise ValueError('键位配置序列化核对失败')
    return edited

def atomic_write(path,raw):
    temp=path.with_name(path.name+'.next-'+uuid.uuid4().hex)
    try:
        with temp.open('xb') as handle:handle.write(raw);handle.flush();os.fsync(handle.fileno())
        temp.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o600)
        os.replace(str(temp),str(path))
        descriptor=os.open(str(path.parent),os.O_DIRECTORY)
        try:os.fsync(descriptor)
        finally:os.close(descriptor)
    finally:
        if temp.exists():temp.unlink()

def save(path,production,action,key,revision,identity=None):
    result=save_batch(path,production,[dict(action=action,key=key)],revision,identity)
    if result['changed']:result.update(action=action,key=canonical(key))
    return result

def save_batch(path,production,changes,revision,identity=None):
    supplied_identity=identity
    info,document,section,identity=snapshot(path,production,identity)
    if not info['editable']:raise ValueError(info.get('reason') or '未核对到唯一运控进程，暂不能修改键位')
    if not revision or info['revision']!=revision:raise ValueError('键位配置已变化，请重新打开编辑窗口')
    if not isinstance(changes,list) or not 1<=len(changes)<=200:raise ValueError('请提交1到200项键位修改')
    known=catalog(path);current=key_map(section);desired=dict(current);seen=set();edits=[]
    for change in changes:
        if not isinstance(change,dict) or not isinstance(change.get('action'),str) or not isinstance(change.get('key'),str):raise ValueError('键位修改参数不完整')
        action=change['action'];key=canonical(change['key'])
        if action in seen:raise ValueError('同一动作不能重复提交')
        seen.add(action)
        if action not in known:raise ValueError('机器人不存在此动作')
        old=current.get(action,'')
        if key==old:continue
        if key and key not in KEY_POOL:raise ValueError('请选择支持的动作键位；系统控制键不可分配')
        desired[action]=key;edits.append(dict(action=action,old_key=old,new_key=key))
    if not edits:return dict(changed=False,backup=None,changes=[])
    occupied={}
    for action,key in desired.items():
        if not key:continue
        if key in occupied:raise ValueError('键位已被占用：'+key+' → '+occupied[key]+' / '+action)
        occupied[key]=action
    pending,state=pending_state(path,current,identity)
    if state and state.get('error'):raise ValueError(state['error'])
    if not state and path.stat().st_mtime>identity['birth']+1:
        raise ValueError('配置在运控启动后被其他程序修改，请重启机器人并重新连接后再编辑')
    baseline=current if not pending else state['baseline']
    text=path.read_text(encoding='utf-8');edited=text
    for change in edits:
        action=change['action'];edited=edit_text(edited,production,known[action]['field'],action,change['new_key'],known[action]['label'])
    # Validate the complete mapping before a single atomic config commit. Swaps
    # never expose a half-updated file and share one recoverable original backup.
    if key_map(section_of(load(edited),production))!=desired:raise ValueError('批量键位核对失败，未写入')
    if snapshot(path,production,supplied_identity)[0]['revision']!=revision:
        raise ValueError('写入前配置发生变化，未修改')
    backup=path.parent/'.pi-panel-binding-backups'/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);backup.mkdir(parents=True,mode=0o700)
    atomic_write(backup/path.name,text.encode('utf-8'))
    if journal_path(path).exists():atomic_write(backup/'previous-state.json',journal_path(path).read_bytes())
    record=dict(controller_id=identity['id'],written_at=time.time(),baseline=baseline,backup=str(backup),changes=edits)
    atomic_write(journal_path(path),json.dumps(record,ensure_ascii=False,indent=2).encode('utf-8'))
    atomic_write(path,edited.encode('utf-8'))
    if path.read_bytes()!=edited.encode('utf-8'):raise RuntimeError('键位写入核对失败，备份：'+str(backup))
    return dict(changed=True,backup=str(backup),changes=edits,requires_restart=True)

def execute(request,write=False):
    path,production=active_path()
    if not write:return snapshot(path,production)[0]
    # Shared with finite motion workers and detached deployments, including other panels.
    deploy=Path.home()/'pi_panel_deployments';deploy.mkdir(exist_ok=True)
    with Path('/tmp/pi_panel_finite_task.lock').open('a') as task_lock,(deploy/'deployment.lock').open('a') as deployment_lock:
        try:
            fcntl.flock(task_lock,fcntl.LOCK_EX|fcntl.LOCK_NB);fcntl.flock(deployment_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('机器人正在执行任务或部署，请结束后再修改键位')
        if 'changes' in request:result=save_batch(path,production,request['changes'],request.get('revision'))
        else:result=save(path,production,request.get('action'),request.get('key'),request.get('revision'))
    from inventory import read_inventory
    result['inventory']=read_inventory()
    return result
