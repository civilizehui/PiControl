"""Import inert RL export packages. Never executes uploaded Python or pickle."""
import hashlib
import io
import json
import math
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import uuid
import zipfile
import copy
import threading
import yaml
from .model import save_json

MAX_ZIP=200*1024*1024
MAX_EXPANDED=768*1024*1024
EXTENSIONS={'.onnx','.yaml','.yml','.json','.rknn','.trt','.npz','.md','.txt','.log','.csv'}


def file_sha256(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            digest.update(chunk)
    return digest.hexdigest()


def portable_zip_path(name):
    path=PurePosixPath(name)
    reserved={'CON','PRN','AUX','NUL'}|{f'{prefix}{i}' for prefix in ('COM','LPT') for i in range(1,10)}
    if path.is_absolute() or '..' in path.parts or not path.parts or any(c in name for c in '\\\x00:'):
        raise ValueError('ZIP包含越界路径或无效文件名')
    for part in path.parts:
        if part.rstrip(' .')!=part or part.split('.')[0].upper() in reserved or any(ord(c)<32 or c in '<>"|?*' for c in part):
            raise ValueError('ZIP包含不兼容Windows的文件名')
    return path


def inspect_folder(folder, hash_files=True):
    folder=Path(folder)
    policies=[]
    for path in list(folder.glob('*.yaml'))+list(folder.glob('*.yml')):
        if path.stat().st_size>1024*1024:raise ValueError('策略YAML超过1MB')
        try:config=yaml.safe_load(path.read_text(encoding="utf-8"))
        except (yaml.YAMLError,UnicodeError) as exc:raise ValueError('策略YAML无法读取：'+path.name) from exc
        if isinstance(config,dict) and config.get('algorithm'):
            policies.append((path,config))
    if len(policies)!=1:raise ValueError('动作包根目录需要且仅需一份策略YAML，另可包含param和PD配置')
    path,config=policies[0];name=path.stem
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]{0,79}',name):raise ValueError('动作文件名仅支持英文、数字、下划线、短横线')
    required=[folder/(name+'.json'),path]
    models=[folder/(name+suffix) for suffix in ('.onnx','.trt') if (folder/(name+suffix)).is_file()]
    if not models:raise ValueError('Orin部署需要同名ONNX或TRT；PT/RKNN不能直接用于TensorRT')
    if not all(p.is_file() and p.stat().st_size for p in required+models):raise ValueError('需要同名策略YAML、参考JSON和ONNX/TRT')
    if config.get('algorithm')!='bydmmc' or (config.get('num_single_obs'),config.get('dofs'))!=(119,22):raise ValueError('当前部署器支持经核对的BYDMMC 119→22接口；其他接口需先做适配')
    try:duration=float(config.get('motion_len',0))
    except (ValueError,TypeError) as exc:raise ValueError('动作时长无效') from exc
    if not math.isfinite(duration) or duration<=0:raise ValueError('动作时长必须为有限正数')
    contract={}
    if (folder/'contract.json').is_file():
        try:contract=json.loads((folder/'contract.json').read_text(encoding="utf-8"))
        except (ValueError,UnicodeError) as exc:raise ValueError('contract.json无法读取') from exc
        if not isinstance(contract,dict):raise ValueError('contract.json需要为对象')
    return dict(name=name,algorithm=config['algorithm'],observations=119,outputs=22,engine='TensorRT',has_onnx=(folder/(name+'.onnx')).is_file(),frames=contract.get('frames'),duration=round(duration,3),validation=contract.get('validation_status','未提供验收说明'),hardware_validation=contract.get('hardware_motion_validation','未声明'),files=[dict(name=p.name,size=p.stat().st_size,sha256=file_sha256(p) if hash_files else None) for p in sorted(folder.iterdir()) if p.is_file()])


class Packages:
    def __init__(self,directory):
        self.root=Path(directory)/'packages';self.root.mkdir(parents=True,exist_ok=True)
        self.cache={};self.cache_lock=threading.Lock()
    def list(self):
        paths=sorted(((p,p.stat()) for p in self.root.glob('*/package.json')),key=lambda row:row[1].st_mtime_ns,reverse=True)[:50]
        with self.cache_lock:
            fresh={}
            for path,info in paths:
                key=(str(path),info.st_mtime_ns,info.st_size)
                fresh[key]=self.cache[key] if key in self.cache else json.loads(path.read_text(encoding='utf-8'))
            self.cache=fresh
            return copy.deepcopy(list(fresh.values()))
    def folder(self,identifier):
        if not re.fullmatch('[a-f0-9]{24}',str(identifier)):raise ValueError('动作包编号无效')
        folder=self.root/identifier
        if not (folder/'package.json').is_file():raise ValueError('动作包不存在')
        return folder
    def get(self,identifier):return json.loads((self.folder(identifier)/'package.json').read_text(encoding="utf-8"))
    def finish(self,identifier,folder,move=False):
        result=inspect_folder(folder);result.update(id=identifier)
        target=self.root/identifier;target.mkdir()
        try:
            if move:
                (target/'source').mkdir()
                shutil.move(str(folder),str(target/'source'/result['name']))
            else:shutil.copytree(folder,target/'source'/result['name'])
            save_json(target/'package.json',result);return result
        except BaseException:
            shutil.rmtree(target,ignore_errors=True);raise
    def import_zip(self,filename,raw):
        if not filename.lower().endswith('.zip') or not raw or len(raw)>MAX_ZIP:raise ValueError('请选择200MB以内的ZIP动作包')
        return self.import_zip_file(filename,io.BytesIO(raw))
    def import_zip_file(self,filename,stream):
        stream.seek(0,2);size=stream.tell();stream.seek(0)
        if not filename.lower().endswith('.zip') or not 0<size<=MAX_ZIP:raise ValueError('请选择200MB以内的ZIP动作包')
        identifier=uuid.uuid4().hex[:24];temp=self.root/('.incoming-'+identifier);temp.mkdir()
        try:
            with zipfile.ZipFile(stream) as archive:
                entries=archive.infolist()
                if len(entries)>1000 or sum(i.file_size for i in entries)>MAX_EXPANDED:raise ValueError('动作包展开过大或文件数量超过1000')
                seen=set()
                for item in entries:
                    path=portable_zip_path(item.filename)
                    if path.is_absolute() or '..' in path.parts or '\\' in item.filename or '\x00' in item.filename or stat.S_ISLNK(item.external_attr>>16):raise ValueError('ZIP包含越界路径或符号链接')
                    if str(path).casefold() in seen:raise ValueError('ZIP有重复文件路径')
                    seen.add(str(path).casefold())
                    if item.is_dir():continue
                    if path.suffix.lower() not in EXTENSIONS:continue
                    dest=temp.joinpath(*path.parts)
                    if not dest.resolve().is_relative_to(temp.resolve()):raise ValueError('ZIP包含越界路径')
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    with archive.open(item) as src,dest.open('wb') as dst:shutil.copyfileobj(src,dst)
            candidates=[p.parent for p in temp.rglob('*.yaml') if p.parent==temp or p.parent.parent==temp]
            roots=[]
            for candidate in set(candidates):
                try:inspect_folder(candidate,hash_files=False);roots.append(candidate)
                except ValueError:pass
            if len(roots)!=1:raise ValueError('ZIP需要包含一个完整动作目录：同名ONNX/TRT、YAML、JSON；支持外包一层目录')
            return self.finish(identifier,roots[0],move=True)
        except (zipfile.BadZipFile,RuntimeError) as exc:raise ValueError('ZIP动作包无法读取：'+str(exc)) from exc
        finally:shutil.rmtree(temp,ignore_errors=True)
    def import_local(self,path):
        folder=Path(path).expanduser().resolve()
        if not folder.is_dir():raise ValueError('本机动作目录不存在')
        if any(p.is_symlink() for p in folder.iterdir()):raise ValueError('动作目录不能包含符号链接')
        # Only root-level inert export files; training scripts and checkpoints are not imported.
        identifier=uuid.uuid4().hex[:24];temp=self.root/('.incoming-'+identifier);temp.mkdir()
        try:
            files=[p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in EXTENSIONS]
            if sum(p.stat().st_size for p in files)>MAX_EXPANDED:raise ValueError('动作包过大')
            for p in files:shutil.copy2(p,temp/p.name)
            return self.finish(identifier,temp,move=True)
        finally:shutil.rmtree(temp,ignore_errors=True)
