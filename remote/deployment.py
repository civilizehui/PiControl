"""Inert model import, conflict-free key planning and transactional disk install."""
import contextlib
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import time
import deploy_core as core

HOME=Path.home()/'pi_panel_deployments'
# Single-trigger combinations only. Never allocate the two-trigger system shortcuts.
KEY_POOL=['rt+start','lt+start','lt+lb','rt+lb','lt+rb','rt+rb','lt+back','rt+back']+[t+'+'+b for t in ('lt','rt') for b in ('a','b','x','y')]
KINDS=core.KINDS


def progress(phase,text,**values):
    print(json.dumps(dict(type='progress',phase=phase,text=text,time=time.time(),**values),ensure_ascii=False),flush=True)


def stage_path(identifier):
    if not re.fullmatch('[a-f0-9]{24}',str(identifier)):raise ValueError('部署编号无效')
    path=HOME/identifier
    if not path.is_dir() or path.is_symlink():raise ValueError('上传目录不存在')
    return path


def active_context():
    import rospy
    if not rospy.core.is_initialized():rospy.init_node('pi_panel_deployment_check',anonymous=True,disable_signals=True)
    params=rospy.get_param('/sim2real_master_node',{})
    config=Path(params.get('config_path','/nonexistent')).resolve()
    action=Path(params.get('action_path','/nonexistent')).resolve()
    root=config.parent;project=root.parent.parent.parent
    expected=project/'install/share/sim2real'
    if root!=expected or action.parent.parent!=root/'action_config' or params.get('production_type')!='custom':raise ValueError('只支持已核对的活动custom SDK目录，当前运行路径不匹配')
    if Path(params.get('policy_path','/nonexistent')).resolve()!=root/'policy':raise ValueError('活动模型目录不匹配')
    launch_args=[]
    for pid,_ in core.launchers():
        args=[a.decode() for a in (Path('/proc')/pid/'cmdline').read_bytes().split(b'\0') if a]
        if len(args)>=4 and args[2]=='sim2real_master':launch_args.append(args)
    return dict(project=str(project),root=str(root),config=str(config),action=str(action),production='custom',rl_config_file=params.get('rl_config_file'),launch_args=launch_args[0] if len(launch_args)==1 else None)


def configure(context,stage,key=None):
    project=Path(context['project']).resolve();root=Path(context['root']).resolve();action=Path(context['action']).resolve()
    if root!=project/'install/share/sim2real' or not core.within(action,root/'action_config/config'):raise ValueError('部署路径校验失败')
    core.PROJECT,core.ROOT,core.CONFIG,core.SOURCE=project,root,action,stage/'source'
    core.MODEL_FORMAT='trt'
    if key is not None:core.KEY=key


def key_plan(custom,name):
    sections=core.load(custom.read_text())
    chosen=[s for s in sections if isinstance(s,dict) and s.get('production_type')=='custom'] if isinstance(sections,list) else []
    if len(chosen)!=1:raise ValueError('需要唯一custom键位分区')
    occupied={}
    names=set()
    for kind in KINDS:
        for row in chosen[0].get(kind,[]) or []:
            names.add(row['name']);key=core.canonical(row.get('key'))
            if key:
                if key in occupied:raise ValueError('现有键位重复，先修复冲突：'+str(row['key']))
                occupied[key]=row['name']
    if name in names:raise ValueError('动作名已登记；本版只新增动作，不覆盖现有动作')
    free=[key for key in KEY_POOL if core.canonical(key) not in occupied]
    if not free:raise ValueError('已核对的组合键已用完；不会解除已有动作绑定')
    return free,chosen[0]


def fingerprint():return {str(p):core.sha(p) for p in (core.CONFIG/'base_policy.yaml',core.CONFIG/'base_waypoint.yaml',core.CONFIG/'custom_action.yaml')}


def prepare(request):
    stage=stage_path(request['stage']);name=request['name'];context=active_context();configure(context,stage)
    if any(p.get('name')==name for field in KINDS for p in (core.load((core.CONFIG/('base_policy.yaml' if field=='policy_change_config' else 'base_waypoint.yaml')).read_text()) or {}).get(field,[])):raise ValueError('动作名已存在，拒绝覆盖：'+name)
    free,_=key_plan(core.CONFIG/'custom_action.yaml',name);core.KEY=free[0]
    files,policy,hashes=core.bundle(name,'trt')
    configs,_,conflicts=core.plan(name,request.get('label') or name)
    if conflicts:raise ValueError('分配键位发生冲突，未修改')
    targets=[str(core.ROOT/f'config/motion/{name}.yaml'),str(core.ROOT/f'config/future/motion/{name}.json'),str(core.ROOT/f'policy/motion/{name}.trt')]+[str(p) for p in configs]
    if any(Path(p).exists() for p in targets[:3]):raise ValueError('部署目标文件已存在，拒绝覆盖')
    result=dict(stage=request['stage'],name=name,label=request.get('label') or name,key=free[0],free_keys=free,context=context,config_sha=fingerprint(),source_sha=hashes,targets=targets,build_from_onnx='onnx' in files,requires_restart=True)
    from walking import plan as walk_plan
    result['walking'],_=walk_plan(context['rl_config_file'],context['config'],core.ROOT/'policy')
    core.atomic_write(stage/'plan.json',json.dumps(result,ensure_ascii=False,indent=2).encode())
    return result


def mapping_text(section,name,backup,rollback=False):
    path=core.PROJECT/'按键动作映射表.md';old=path.read_text() if path.exists() else '# 按键动作映射表\n'
    rows=['## 当前配置（production_type: custom）','',f'更新：{core.stamp()}。磁盘配置；尚未验证实机加载和动作。','','| 类型 | 键位 | 动作名 |','| --- | --- | --- |']
    for kind in KINDS:
        for row in section.get(kind,[]):rows.append(f'| {kind} | `{row.get("key")}` | `{row["name"]}` |')
    rows+=['',f'控制面板新增 `{core.KEY} -> {name}`；事务备份 `{backup}`。部署不自动启动运控或执行动作。','']
    block='\n'.join(rows)
    pattern=r'^## 当前配置.*?(?=^## |\Z)'
    return re.sub(pattern,lambda m:block+'\n',old,count=1,flags=re.M|re.S) if re.search(pattern,old,flags=re.M|re.S) else old+'\n'+block


def append_notes(text):
    for file in ('JOURNAL.md','MEMORY.md','LESSONS.md'):
        path=core.PROJECT/file
        with path.open('a') as out:out.write('\n- '+core.stamp()+'：'+text+'\n')


def validate_engine(path,policy,stage):
    import tensorrt as trt
    with trt.Runtime(trt.Logger(trt.Logger.WARNING)) as runtime:
        model=runtime.deserialize_cuda_engine(path.read_bytes())
        if model is None or model.num_io_tensors!=2:raise ValueError('目标机无法加载TRT或接口数量不符')
        for index in range(model.num_io_tensors):
            name=model.get_tensor_name(index)
            expected=(1,int(policy['num_single_obs'])) if model.get_tensor_mode(name)==trt.TensorIOMode.INPUT else (1,int(policy['dofs']))
            if tuple(model.get_tensor_shape(name))!=expected or model.get_tensor_dtype(name)!=trt.float32:raise ValueError('TRT接口维度或类型不匹配')
    core.run_trtexec(['--loadEngine='+str(path),'--duration=1','--warmUp=0','--iterations=1'],stage/'trtexec_validation.log')


def apply(request):
    stage=stage_path(request['stage']);plan=json.loads((stage/'plan.json').read_text());name=plan['name']
    configure(plan['context'],stage,request.get('key') or plan['key'])
    free,_=key_plan(core.CONFIG/'custom_action.yaml',name)
    if core.KEY not in free:raise ValueError('键位已被使用或不在已核对范围，请重新预检查')
    if fingerprint()!=plan['config_sha']:raise ValueError('机器人配置已变化，请重新预检查')
    files,policy,hashes=core.bundle(name,'trt')
    if hashes!=plan['source_sha']:raise ValueError('导入文件已经变化，请重新导入')
    if any(Path(p).exists() for p in plan['targets'][:3]):raise ValueError('目标文件已经存在，未覆盖')
    if request.get('stop_ready') is not True:raise ValueError('未确认安全停机和可靠支撑条件')
    walking_payload={}
    if request.get('prefer_amp') is True:
        from walking import plan as walk_plan
        walking,contents=walk_plan(plan['context']['rl_config_file'],plan['context']['config'],core.ROOT/'policy')
        if walking['sha256']!=plan['walking']['sha256']:raise ValueError('行走配置已变化，请重新预检查')
        if contents:walking_payload[Path(walking['path'])]=contents
    build=stage/'build';build.mkdir(exist_ok=True)
    frozen=build/'source';frozen.mkdir(exist_ok=True)
    snapshots={}
    for extension,path in files.items():
        target=frozen/path.name;shutil.copy2(path,target);snapshots[extension]=target
    if {k:core.sha(p) for k,p in snapshots.items()}!=hashes:raise ValueError('冻结动作包时文件变化，取消部署')
    files=snapshots
    progress('stopping','停止原有运控及respawn启动器；不强杀、不自动重启')
    core.auto_stop();core.stopped()
    progress('building','在目标机器人构建并验证TensorRT' if 'onnx' in files else '在目标机器人验证已有TensorRT')
    engine=core.build(files,build,name) if 'onnx' in files else files['trt']
    validate_engine(engine,policy,build)
    core.stopped()
    if fingerprint()!=plan['config_sha']:raise ValueError('构建期间共享配置变化，未写入')
    configs,section,conflicts=core.plan(name,plan['label'])
    if conflicts:raise ValueError('提交时键位冲突，未修改')
    backup=core.PROJECT/'backups'/('pi_panel_'+request['stage'])
    payload={core.ROOT/f'config/motion/{name}.yaml':core.dump(policy).encode(),core.ROOT/f'config/future/motion/{name}.json':files['json'].read_bytes(),core.ROOT/f'policy/motion/{name}.trt':engine.read_bytes(),**configs}
    for p in list(payload)[:3]:
        if p.exists():raise ValueError('目标文件已经存在，未覆盖')
    payload[core.PROJECT/'按键动作映射表.md']=mapping_text(section,name,backup).encode()
    payload.update(walking_payload)
    expected={p:core.sha(p) for p in payload}
    progress('installing','保存原文件、原子写入新文件及空余键位，并核对哈希')
    core.commit(payload,backup,expected)
    result=dict(name=name,key=core.KEY,backup=str(backup),requires_restart=True,engine_verified=True,motion_verified=False,targets=plan['targets'],context=plan['context'],stage=request['stage'],initial_walk='amp' if request.get('prefer_amp') else plan['walking']['before'])
    core.atomic_write(stage/'receipt.json',json.dumps(result,ensure_ascii=False,indent=2).encode())
    append_notes(f'控制面板磁盘部署{name}，分配原空余键{core.KEY}，未解除已有绑定。备份{backup}；TRT加载/推理检查通过，运控未重启，实体动作未验证。记录与功能文件分开保存，后续追加记录不破坏功能回退哈希。')
    return result


def rollback(request):
    stage=stage_path(request['stage']);receipt=json.loads((stage/'receipt.json').read_text());configure(receipt['context'],stage)
    if request.get('stop_ready') is not True:raise ValueError('未确认安全停机和可靠支撑')
    progress('stopping','停止原有运控，准备回退此次部署')
    core.auto_stop();core.rollback(receipt['backup'])
    append_notes('控制面板回退'+receipt['name']+'；功能文件哈希核对后恢复，原动作键位与文件恢复，未自动启动运控或执行动作。')
    return dict(rolled_back=True,requires_restart=True,name=receipt['name'],backup=receipt['backup'])


def restart(request):
    import subprocess
    stage=stage_path(request['stage'])
    source=stage/('receipt.json' if (stage/'receipt.json').is_file() else 'plan.json')
    plan=json.loads(source.read_text());configure(plan['context'],stage)
    if request.get('stop_ready') is not True:raise ValueError('请确认初始蹲姿、可靠支撑与可安全重新加载')
    args=plan['context'].get('launch_args')
    if not args or len(args)<4 or Path(args[1]).name!='roslaunch' or args[2]!='sim2real_master':raise ValueError('没有可核对的原启动命令，请使用机器人原有启动流程')
    core.stopped()
    progress('reloading','启动预检查时记录的原有运控命令，不执行动作')
    reload_log=stage/'reload.log';offset=reload_log.stat().st_size if reload_log.exists() else 0
    with reload_log.open('ab') as log:
        proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    deadline=time.monotonic()+30
    while True:
        if proc.poll() is not None:raise ValueError('原启动命令退出，请查看重新加载日志')
        with reload_log.open('rb') as log:log.seek(offset);output=log.read().decode('utf-8','replace')
        active=core.controllers()
        if len(active)>1:raise ValueError('检测到多个运控节点，加载结果异常，请检查原有启动器')
        if len(active)==1 and 'Sim2Real started successfully' in output:break
        if time.monotonic()>=deadline:raise ValueError('启动器仍在运行，但未确认运控初始化成功，请查看重新加载日志；不会重复启动')
        time.sleep(.3)
    append_notes('控制面板按原命令重新加载配置，PID '+str(proc.pid)+'；启动不等于动作实机验证。')
    return dict(reloaded=True,pid=proc.pid,name=plan['name'],controller_initialized=True)


def main(request):
    HOME.mkdir(exist_ok=True)
    with (HOME/'deployment.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        operation=request['operation']
        if operation not in ('prepare','apply','rollback','restart'):raise ValueError('未知部署操作')
        result={'prepare':prepare,'apply':apply,'rollback':rollback,'restart':restart}[operation](request)
        print(json.dumps(dict(type='result',result=result),ensure_ascii=False),flush=True)
        return result

if __name__=='__main__':
    output=None
    status=1
    try:
        request=json.load(sys.stdin)
        if not re.fullmatch('[a-f0-9]{24}',str(request.get('run_id'))):raise ValueError('执行编号无效')
        output=stage_path(request['stage'])/('result_'+request['run_id']+'.json')
        result=main(request);record=dict(ok=True,result=result);status=0
    except Exception as exc:
        record=dict(ok=False,error=str(exc))
        print(json.dumps(dict(type='error',message=str(exc)),ensure_ascii=False),flush=True)
    if output:core.atomic_write(output,json.dumps(record,ensure_ascii=False).encode())
    sys.exit(status)
