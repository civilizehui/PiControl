"""Select the already-installed AMP walk policy as the initial walking entry."""
import hashlib
from pathlib import Path
import yaml


def plan(path,config_root,policy_root):
    path=Path(path).resolve();config_root=Path(config_root).resolve();policy_root=Path(policy_root).resolve()
    if config_root not in path.parents:raise ValueError('RL配置不在活动配置目录内')
    text=path.read_text();data=yaml.safe_load(text)
    walk=data.get('walk',[]) if isinstance(data,dict) else []
    names=[row.get('name') for row in walk]
    result=dict(path=str(path),before=names[0] if names else None,can_patch=False,sha256=hashlib.sha256(text.encode()).hexdigest())
    if names.count('amp')!=1:return result,None
    index=names.index('amp');cfg=(config_root/walk[index]['path']).resolve()
    if config_root not in cfg.parents:raise ValueError('AMP配置路径越界')
    amp=yaml.safe_load(cfg.read_text());model=(policy_root/amp['policy_name']).with_suffix('.trt').resolve()
    if policy_root not in model.parents or not model.is_file() or amp.get('algorithm')!='amp' or amp.get('dofs')!=20:raise ValueError('当前AMP策略与已核对的20关节TensorRT接口不匹配')
    result.update(can_patch=index!=0,after='amp',model=str(model),config=str(cfg))
    if index==0:return result,None
    tree=yaml.compose(text);sequence=next(v for k,v in tree.value if k.value=='walk')
    starts=[n.start_mark.index for n in sequence.value]
    end=sequence.end_mark.index
    # Preserve each mapping's exact text and indentation, including its line prefix.
    starts=[text.rfind('\n',0,i)+1 for i in starts]
    chunks=[text[a:b] for a,b in zip(starts,starts[1:]+[end])]
    order=[index]+[i for i in range(len(chunks)) if i!=index]
    edited=text[:starts[0]]+''.join(chunks[i] for i in order)+text[end:]
    parsed=yaml.safe_load(edited)
    if parsed['walk'][0]!=walk[index] or sorted(parsed['walk'],key=lambda x:x['name'])!=sorted(walk,key=lambda x:x['name']):raise ValueError('行走配置重排核对失败')
    if {k:v for k,v in parsed.items() if k!='walk'}!={k:v for k,v in data.items() if k!='walk'}:raise ValueError('行走配置重排影响其他字段')
    return result,edited.encode()
