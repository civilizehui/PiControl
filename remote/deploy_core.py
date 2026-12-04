"""Policy deployment primitives adapted from the robot's existing bushu.py.
Source SHA256 e3d2ea8d092bc0c92aeafa8d49310a7eeea03a9ec7ae4573df917a536af11af9.
No operations occur on import. The panel wrapper chooses only unused keys.
"""
import argparse


from datetime import datetime, timezone, timedelta


import fcntl


import hashlib


import json


import math


import os


from pathlib import Path


import re


import shutil


import signal


import time


import subprocess


import sys


import tempfile


import numpy as np


import yaml


PROJECT = Path('/home/nvidia/sim2real_master-feature-master_and_slave')


ROOT = PROJECT / 'install/share/sim2real'


SOURCE = Path(__file__).resolve().parent


CONFIG = ROOT / 'action_config/config/pi_plus_22dof'


TRTEXEC = Path('/usr/src/tensorrt/bin/trtexec')


MODEL_FORMAT = 'rknn'


KEY = 'lt+rt+x'


KINDS = ('multi_waypoint_config', 'series_waypoint_config', 'policy_change_config')


class Error(Exception):
    pass


class UniqueLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if key in result:
            raise Error(f'YAML 重复字段: {key}')
        result[key] = loader.construct_object(value_node)
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def load(text):
    return yaml.load(text, Loader=UniqueLoader)


def dump(value):
    return yaml.safe_dump(value, allow_unicode=True, sort_keys=False, width=120)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def within(path, parent):
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def stamp():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')


def controllers():
    found = []
    for process in Path('/proc').iterdir():
        if not process.name.isdigit():
            continue
        try:
            args = (process / 'cmdline').read_bytes().split(b'\0')
            if args and Path(os.fsdecode(args[0])).name == 'sim2real_master_node':
                found.append((process.name, os.fsdecode(args[0])))
        except (OSError, ValueError):
            continue
    return found


def machine():
    info_path = Path.home() / '.sim2real_info.json'
    if info_path.is_file():
        info = json.loads(info_path.read_text())
        print(f'目标设备信息: {info}')
    print(f'目标 SDK: {PROJECT}; 配置: {CONFIG}; 架构: {os.uname().machine}')
    for filename in ('base_policy.yaml', 'custom_action.yaml'):
        if not (CONFIG / filename).is_file():
            raise Error(f'目标 SDK 缺少配置: {CONFIG / filename}')
    print('运行控制节点:', controllers() or '未发现')


def launchers():
    found = []
    for process in Path('/proc').iterdir():
        if not process.name.isdigit():
            continue
        try:
            args = [os.fsdecode(a) for a in (process / 'cmdline').read_bytes().split(b'\0') if a]
            if any(Path(a).name == 'roslaunch' for a in args[:2]) and 'sim2real_master' in args:
                found.append((process.name, ' '.join(args)))
        except OSError:
            continue
    return found


def stopped():
    active = controllers() + launchers()
    if active:
        raise Error(f'控制节点仍在运行（PID {", ".join(p for p, _ in active)}）。'
                    '请先按现场原有流程安全停止控制程序及其 respawn 启动器，再运行部署；自动停止后仍有进程，请检查服务是否重新拉起；脚本不会启动动作。')


def interrupt_process(pid, expected, finder):
    # 重新识别命令，避免使用上一次运行留下的 PID。
    if (pid, expected) not in finder():
        return
    try:
        os.kill(int(pid), signal.SIGINT)
        print(f'已发送 SIGINT: PID {pid} {expected}', flush=True)
    except ProcessLookupError:
        pass
    except PermissionError as error:
        raise Error(f'无权停止 PID {pid}，部署已取消。') from error


def auto_stop(timeout=30):
    if not controllers() and not launchers():
        return
    print('自动停止冲突控制程序；请确保机器人已安全停机并支撑，现场有人看护。', flush=True)
    deadline = time.monotonic() + timeout
    # 先退出 roslaunch，防止 respawn 将节点重新拉起。
    for pid, command in launchers():
        interrupt_process(pid, command, launchers)
    while launchers():
        if time.monotonic() >= deadline:
            raise Error('roslaunch 未在期限内退出，取消部署；未强制 SIGKILL。')
        time.sleep(0.2)
    for pid, command in controllers():
        interrupt_process(pid, command, controllers)
    while controllers() or launchers():
        if time.monotonic() >= deadline:
            raise Error('控制程序未在期限内退出或被重新拉起，取消部署；未强制 SIGKILL。')
        time.sleep(0.2)
    # 覆盖已知的 3 秒 respawn 间隔，写入时还会再次检查。
    for _ in range(20):
        time.sleep(0.2)
        if controllers() or launchers():
            raise Error('控制程序自动重启，取消部署；请停止所属服务或启动器。')
    print('控制节点及 roslaunch 已退出；继续部署。', flush=True)


def policy_abi(folder, name, policy, files):
    """Select a verified ABI; auxiliary files are frozen with the deployment inputs."""
    group = policy.get('motor_group')
    names = policy.get('joint_names')
    head_names = isinstance(names, list) and names[-2:] == ['head_yaw_joint', 'head_pitch_joint']
    if group == 'all-pi_plus_bydmmc' and not head_names:
        baseline = load((ROOT / 'config/motion/byd_bf4.yaml').read_text())
        if policy.get('joint_names') == baseline['joint_names']:
            return 23, None, {}
    if group not in ('all', 'all-pi_plus_bydmmc'):
        raise Error(f'不支持 motor_group={group!r}；要求旧 bydmmc 或可核查的 head22 接口。')
    pd = load((ROOT / 'config/pi_plus_22dof_config/pi_plus_22dof_pd_config.yaml').read_text())
    names = policy.get('joint_names')
    if (pd.get('dofs') != 22 or names != pd.get('joint_names')
            or names[-2:] != ['head_yaw_joint', 'head_pitch_joint']):
        raise Error('joint_names 不匹配旧 bydmmc 或目标 SDK head22 PD 顺序。')
    contract_path = folder / 'contract.json'
    onnx_path = folder / f'{name}.onnx'
    if not onnx_path.is_file() or not onnx_path.stat().st_size:
        raise Error(f'head22/all 接口核查需要文件: {onnx_path}')
    auxiliary = {}
    if contract_path.exists():
        if not contract_path.is_file() or not contract_path.stat().st_size:
            raise Error(f'head22 contract 文件无效: {contract_path}')
        auxiliary['contract'] = contract_path
    if 'onnx' not in files:
        # 已有 TRT/RKNN 时仅用 ONNX 核查接口，不触发 TRT 重建。
        auxiliary['interface_onnx'] = onnx_path
    digests = {key: sha(path) for key, path in auxiliary.items()}
    files.update(auxiliary)
    if not contract_path.exists():
        # 明确标记为元数据核查，不生成或冒充源提供方 contract。
        interface = {'contract_id': 'piplus_s_head22_residual119_v1',
                     'fps': 50, 'contract_present': False}
        if group != 'all':
            print(f'识别 head22 关节布局：部署副本 motor_group 将由 {group} 修正为 all；源 YAML 保留。')
        policy['motor_group'] = 'all'
        print('未提供 contract.json：将核查 ONNX 接口元数据及 YAML/JSON；不声明已验证提供方同源性。')
        return None, interface, digests
    contract = json.loads(contract_path.read_text())
    if not isinstance(contract, dict) or contract.get('contract_id') != 'piplus_s_head22_residual119_v1':
        raise Error('不支持的 head22 contract_id。')
    if names != contract.get('joint_names'):
        raise Error('head22 joint_names 必须匹配目标 SDK PD 顺序和 contract。')
    bodies = contract.get('body_names')
    if (not isinstance(bodies, list) or not bodies
            or not all(isinstance(v, str) and v for v in bodies)
            or len(set(bodies)) != len(bodies) or bodies[0] != 'base_link'):
        raise Error('head22 body_names 必须唯一且第0个为 base_link。')
    declared = contract.get('sha256')
    if not isinstance(declared, dict):
        raise Error('head22 contract 缺少 sha256。')
    for path in files.values():
        if path == contract_path or path.suffix == '.trt':
            continue  # 目标机生成的 TRT 不在源导出 contract 中。
        expected = [digest for source, digest in declared.items() if Path(source).name == path.name]
        if len(expected) != 1 or sha(path) != expected[0]:
            raise Error(f'contract 同源哈希校验失败: {path.name}')
    contract['contract_present'] = True
    if group != 'all':
        print(f'识别 head22 关节布局：部署副本 motor_group 将由 {group} 修正为 all；源 YAML 保留。')
    policy['motor_group'] = 'all'
    print(f'接口: head22/all，目标 PD 顺序匹配，参考身体 {len(bodies)} 个；contract 同源校验通过。')
    return len(bodies), contract, digests


def validate_head22_metadata(model, policy, contract):
    metadata = {item.key: item.value for item in model.metadata_props}
    required = {
        'contract_id': contract['contract_id'],
        'joint_names': ','.join(policy['joint_names']),
        'anchor_body_name': 'base_link',
        'observation_names': 'command,motion_anchor_ori_b,base_ang_vel,joint_pos,joint_vel,actions',
        'action_offset_mode': 'default_joint_pos',
        'feedback_semantics': 'recover residual using previous_reference=current_reference-0.02*current_reference_velocity; zero history initialization',
    }
    for key, value in required.items():
        if metadata.get(key) != value:
            raise Error(f'head22 ONNX 元数据 {key} 与接口约定不符。')
    for meta_key, yaml_key in (('joint_stiffness', 'kp'), ('joint_damping', 'kd'),
                               ('action_scale', 'action_scales'), ('default_joint_pos', 'default_pose')):
        values = np.asarray([float(v) for v in metadata.get(meta_key, '').split(',')])
        if values.shape != (22,) or not np.allclose(values, policy[yaml_key], rtol=1e-6, atol=1e-7):
            raise Error(f'head22 ONNX {meta_key} 与 YAML {yaml_key} 不符。')
    if policy['rl_ctrl_f'] != 50 or contract.get('fps') != 50:
        raise Error('head22 反馈适配步长要求 rl_ctrl_f 和 contract fps 均为 50。')


def bundle(name, model_format="rknn"):
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*', name):
        raise Error('动作名只允许字母、数字、下划线、短横线，不允许路径。')
    folder = SOURCE / name
    model_ext = model_format
    if model_format == 'trt' and not (folder / f'{name}.trt').exists():
        model_ext = 'onnx'
    files = {ext: folder / f'{name}.{ext}' for ext in (model_ext, 'yaml', 'json')}
    for p in files.values():
        if not p.is_file() or p.stat().st_size == 0:
            raise Error(f'缺少文件: {p}；需要所选模型（TRT 缺失时需 ONNX）、同名 YAML 和 JSON。')
    validated_sha = {ext: sha(p) for ext, p in files.items()}
    manifest_path = folder / 'manifest.json'
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        for filename, expected in manifest.get('files_sha256', {}).items():
            if Path(filename).name != filename or sha(folder / filename) != expected:
                raise Error(f'manifest 校验失败: {filename}（请核对是否混用了动作文件）')
        if manifest.get('input_dim', 119) != 119 or manifest.get('output_dim', 22) != 22:
            raise Error('manifest 的观测/动作维度不是本机已核实的 119 -> 22。')
    elif not (folder / 'contract.json').is_file():
        print('未提供 manifest.json；仍会检查模型文件、YAML、JSON，文件同源性需由提供者保证。')
    policy = load(files['yaml'].read_text())
    if not isinstance(policy, dict):
        raise Error('动作 YAML 须为映射。')
    required = {'dofs': 22, 'num_single_obs': 119, 'algorithm': 'bydmmc'}
    for key, expected in required.items():
        if policy.get(key) != expected:
            raise Error(f'YAML {key}={policy.get(key)!r}，要求 {expected!r}；不能仅改维度绕过 ABI 核查。')
    body_count, contract, auxiliary_sha = policy_abi(folder, name, policy, files)
    validated_sha.update(auxiliary_sha)
    for key in ('action_scales', 'kp', 'kd', 'urdf_offset', 'default_pose', 'clip_actions_lower',
                'clip_actions_upper', 'clip_output_lower', 'clip_output_upper'):
        values = np.asarray(policy.get(key), dtype=float)
        if values.shape != (22,) or not np.isfinite(values).all():
            raise Error(f'{key} 必须有 22 个有限数值。')
    for lower, upper in (('clip_actions_lower', 'clip_actions_upper'), ('clip_output_lower', 'clip_output_upper')):
        if np.any(np.asarray(policy[lower]) >= np.asarray(policy[upper])):
            raise Error(f'{lower}/{upper} 上下限无效。')
    if any(v <= 0 for v in policy['kp']) or any(v < 0 for v in policy['kd']) or any(v <= 0 for v in policy['action_scales']):
        raise Error('kp/action_scales 必须为正数，kd 不可为负数。')
    for key in ('pd_ctrl_f', 'rl_ctrl_f', 'motion_len', 'clip_obs', 'action_scale'):
        value = policy.get(key)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise Error(f'{key} 必须为正的有限数值。')
    if model_ext == 'onnx' or contract is not None:
        import onnx
        model = onnx.load(str(files.get('onnx', files.get('interface_onnx'))),load_external_data=False)
        if any(onnx.external_data_helper.uses_external_data(t) for t in model.graph.initializer):
            raise Error('请导出单文件ONNX；不读取动作包之外的外部权重路径。')
        onnx.checker.check_model(model)
        shapes = []
        for tensors in (model.graph.input, model.graph.output):
            if len(tensors) != 1 or tensors[0].type.tensor_type.elem_type != onnx.TensorProto.FLOAT:
                raise Error('ONNX 须为单输入、单输出 float32。')
            shapes.append([d.dim_value for d in tensors[0].type.tensor_type.shape.dim])
        if shapes != [[1, 119], [1, 22]]:
            raise Error(f'ONNX 形状不匹配 119→22: {shapes}')
        if contract is not None:
            validate_head22_metadata(model, policy, contract)
    reference = json.loads(files['json'].read_text())
    if body_count is None:
        body_positions = np.asarray(reference.get('body_pos_w'), dtype=float)
        if body_positions.ndim != 3 or body_positions.shape[2] != 3 or body_positions.shape[1] < 1:
            raise Error('head22 JSON body_pos_w 要求 [帧数,身体数,3]，身体数必须为正。')
        body_count = body_positions.shape[1]
        print(f'head22 参考身体数: {body_count}；按 JSON 实际数量核对位置/四元数，不固定为23。')
    arrays = {}
    for key, tail in (('joint_pos', (22,)), ('joint_vel', (22,)),
                      ('body_pos_w', (body_count, 3)), ('body_quat_w', (body_count, 4))):
        arrays[key] = np.asarray(reference.get(key), dtype=float)
        a = arrays[key]
        if a.ndim != len(tail) + 1 or a.shape[1:] != tail or not len(a) or not np.isfinite(a).all():
            raise Error(f'JSON {key} 的维度或数值无效，要求 [帧数,{tail}]。')
    frames = len(arrays['joint_pos'])
    if any(len(a) != frames for a in arrays.values()):
        raise Error('JSON 各字段帧数不一致。')
    if contract is not None and contract['contract_present'] and contract.get('frames') != frames:
        raise Error('JSON 帧数与 head22 contract 不符。')
    if not np.allclose(np.linalg.norm(arrays['body_quat_w'], axis=-1), 1, atol=0.02):
        raise Error('JSON body_quat_w 包含非单位四元数。')
    # 原厂动作常用 motion_len 占位值；部署副本按参考数据计算，源 YAML 保留。
    policy['motion_len'] = frames / policy['rl_ctrl_f']
    policy['policy_name'] = f'motion/{name}.{model_format}'
    policy['future_file_name'] = f'motion/{name}.json'
    print(f'动作文件检查通过: {model_ext.upper()}，JSON {frames} 帧，{policy["motion_len"]} 秒')
    if model_ext == 'onnx':
        print('动作目录没有 TRT：部署时将从 ONNX 构建、验证并保存 TRT。')
    else:
        print(f'所选部署版本: {model_format.upper()}；已有模型原样复制，不执行加载或推理。')
    if any(sha(files[ext]) != digest for ext, digest in validated_sha.items()):
        raise Error("动作文件在检查期间发生变化，请重新运行。")
    return files, policy, validated_sha


def canonical(key):
    if key is None or str(key).lower() == 'null':
        return None
    return tuple(sorted(t.strip().lower() for t in str(key).split('+')))


def yaml_fields(node):
    return {k.value: v for k, v in node.value}


def patch_document(text, list_node, rows, updates, append=None):
    """只改指定条目，不重写其他内容和注释。标记以 PyYAML 源位置为准。"""
    patches = []
    for index, fields in updates.items():
        node = list_node.value[index]
        existing = yaml_fields(node)
        for key, value in fields.items():
            if key in rows[index] and rows[index][key] == value:
                continue
            if key not in existing:
                raise Error(f'现有条目缺少字段 {key}，请先修复 YAML。')
            n = existing[key]
            scalar = json.dumps(value, ensure_ascii=False)
            patches.append((n.start_mark.index, n.end_mark.index, scalar))
    if append:
        if list_node.flow_style or not isinstance(rows, list):
            raise Error('目标 YAML 列表必须使用多行格式。')
        # end_mark 指向下一字段；插入前补换行，兼容文件末尾没有换行。
        at = list_node.end_mark.index
        indent = list_node.value[0].start_mark.column - 2 if rows else list_node.start_mark.column
        block = dump([append])
        block = ''.join(' ' * indent + line + '\n' for line in block.splitlines())
        prefix = '\n' if at and text[at - 1] != '\n' else ''
        patches.append((at, at, prefix + block + (' ' * list_node.end_mark.column if at < len(text) else '')))
        # 下一字段前的原有缩进已包含在切片中，移到行首避免重复。
        if at < len(text) and list_node.end_mark.column:
            patches[-1] = (at - list_node.end_mark.column, at, prefix + block + ' ' * list_node.end_mark.column)
    for start, end, value in sorted(patches, reverse=True):
        text = text[:start] + value + text[end:]
    load(text)
    return text


def plan(name, remark, waypoint=None):
    target_kind = 'multi_waypoint_config' if waypoint is not None else 'policy_change_config'
    base_path = CONFIG / ('base_waypoint.yaml' if waypoint is not None else 'base_policy.yaml')
    custom_path = CONFIG / 'custom_action.yaml'
    base_text, custom_text = base_path.read_text(), custom_path.read_text()
    base, custom = load(base_text), load(custom_text)
    if not isinstance(base, dict) or not isinstance(base.get(target_kind), list):
        raise Error(f'{base_path.name} 缺少 {target_kind} 列表。')
    if waypoint is not None:
        policies = load((CONFIG / 'base_policy.yaml').read_text())
        if any(r.get('name') == name for r in policies.get('policy_change_config', [])):
            raise Error('同名动作已经用作 policy，不能自动改为 waypoint。')
        if any(r.get('name') == name for r in base.get('series_waypoint_config', [])):
            raise Error('同名动作已经用作 series waypoint，不能自动改为单段。')
    if not isinstance(custom, list):
        raise Error('custom_action.yaml 须为 production_type 列表。')
    indices = [i for i, item in enumerate(custom) if item.get('production_type') == 'custom']
    if len(indices) != 1:
        raise Error('custom_action.yaml 须有且仅有一个 custom 段。')
    index = indices[0]
    section = custom[index]
    base_node = yaml_fields(yaml.compose(base_text))[target_kind]
    new_base = waypoint if waypoint is not None else dict(
        name=name, policy=name, path=f'motion/{name}.yaml', remark=remark,
        back_to_walk=True, back_to_zero=True, loop=False)
    rows = base[target_kind]
    matches = [i for i, row in enumerate(rows) if row.get('name') == name]
    if len(matches) > 1:
        raise Error(f'{base_path.name} 存在重复动作名。')
    if matches:
        row = rows[matches[0]]
        if set(row) != set(new_base):
            raise Error('同名 base 动作包含额外或缺失字段，请手工核对后再更新，避免遗留触发条件。')
        base_text = patch_document(base_text, base_node, rows, {matches[0]: new_base})
    else:
        base_text = patch_document(base_text, base_node, rows, {}, new_base)
    conflicts = []
    for kind in KINDS:
        rows = section.get(kind)
        if not isinstance(rows, list):
            raise Error(f'custom 的 {kind} 必须是列表。')
        if len({r['name'] for r in rows}) != len(rows):
            raise Error(f'custom 的 {kind} 有重复动作名。')
        if kind != target_kind and any(r['name'] == name for r in rows):
            raise Error('同名动作已用作其他类型，不能自动切换。')
        for row in rows:
            if canonical(row.get('key')) == canonical(KEY) and row['name'] != name:
                conflicts.append((kind, row['name']))
    # 分区顺序修改后重新 compose，源坐标始终对应当前文本。
    for kind in KINDS:
        data = load(custom_text)[index]
        node = yaml_fields(yaml.compose(custom_text).value[index])[kind]
        rows = data[kind]
        updates = {i: {'key': 'null'} for i, row in enumerate(rows)
                   if canonical(row.get('key')) == canonical(KEY) and row['name'] != name}
        append = None
        if kind == target_kind:
            match = next((i for i, row in enumerate(rows) if row['name'] == name), None)
            fields = dict(name=name, remark=remark, key=KEY)
            if match is None:
                append = fields
            else:
                updates[match] = fields
        custom_text = patch_document(custom_text, node, rows, updates, append)
    final = load(custom_text)[index]
    seen = {}
    for kind in KINDS:
        for row in final[kind]:
            key = canonical(row.get('key'))
            if key is not None:
                if key in seen:
                    raise Error(f'仍存在重复按键: {seen[key]} 与 {row["name"]}，请先修复。')
                seen[key] = row['name']
    print(f'绑定: {KEY} -> {name}; 解除原绑定: {conflicts or "无"}')
    return {base_path: base_text.encode(), custom_path: custom_text.encode()}, final, conflicts


def run_trtexec(arguments, log_path):
    with log_path.open('w') as output:
        result = subprocess.run([str(TRTEXEC)] + arguments, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        lines = log_path.read_text(errors='replace').splitlines()
        errors = [line for line in lines if '[E]' in line or 'Error' in line or 'error' in line]
        details = '\n'.join(errors[-10:] or lines[-15:])
        raise Error(f'TensorRT 返回 {result.returncode}；日志: {log_path}\n{details}')


def build(files, stage, name):
    engine = stage / f'{name}.trt'
    build_log = stage / 'trtexec_build.log'
    load_log = stage / 'trtexec_load.log'
    print(f'开始 ONNX -> TRT（FP32/noTF32）；日志: {build_log}', flush=True)
    run_trtexec([f'--onnx={files["onnx"]}', f'--saveEngine={engine}',
                 '--memPoolSize=workspace:512', '--noTF32', '--buildOnly'], build_log)
    if not engine.is_file() or engine.stat().st_size == 0:
        raise Error('TensorRT 构建未生成有效文件。')
    import tensorrt as trt
    with trt.Runtime(trt.Logger(trt.Logger.WARNING)) as runtime:
        model = runtime.deserialize_cuda_engine(engine.read_bytes())
        if model is None or model.num_io_tensors != 2:
            raise Error('TRT 无法反序列化或 tensor 数量无效。')
        tensors = [model.get_tensor_name(i) for i in range(model.num_io_tensors)]
        if sum(model.get_tensor_mode(t) == trt.TensorIOMode.INPUT for t in tensors) != 1:
            raise Error('TRT 须为单输入、单输出。')
        for tensor in tensors:
            shape = tuple(model.get_tensor_shape(tensor))
            wanted = (1, 119) if model.get_tensor_mode(tensor) == trt.TensorIOMode.INPUT else (1, 22)
            if shape != wanted or model.get_tensor_dtype(tensor) != trt.float32:
                raise Error(f'TRT tensor {tensor} 形状/类型不符: {shape}')
    print(f'TRT 构建通过，开始独立加载及推理检查；日志: {load_log}', flush=True)
    run_trtexec([f'--loadEngine={engine}', '--duration=1', '--warmUp=0', '--iterations=1'], load_log)
    return engine


def atomic_write(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(prefix='.bushu-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def commit(payload, backup, expected=None):
    backup.mkdir(parents=True)
    manifest = {'project': str(PROJECT), 'date': stamp(), 'status': 'prepared', 'files': []}
    for path, content in payload.items():
        relative = path.relative_to(PROJECT)
        if path.is_symlink() or not within(path.resolve(),PROJECT.resolve()):
            raise Error(f'拒绝覆盖符号链接: {path}')
        original = sha(path)
        if expected is not None and original != expected[path]:
            raise Error(f'文件在部署准备后被修改: {path}')
        record = {'path': str(relative), 'existed': path.exists(), 'before_sha256': original,
                  'after_sha256': hashlib.sha256(content).hexdigest(),
                  'mode': path.stat().st_mode & 0o777 if path.exists() else 0o644}
        if path.exists():
            saved = backup / 'files' / relative
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, saved)
        manifest['files'].append(record)
    manifest_path = backup / 'restore.json'
    atomic_write(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2).encode())
    written = []
    try:
        stopped()
        for record, (path, content) in zip(manifest['files'], payload.items()):
            if sha(path) != record['before_sha256']:
                raise Error(f'文件在检查后被其他程序修改: {path}')
            written.append(record)
            atomic_write(path, content)
            if sha(path) != record['after_sha256']:
                raise Error(f'写入校验失败: {path}')
        manifest['status'] = 'deployed'
        atomic_write(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2).encode())
    except BaseException:
        for record in reversed(written):
            restore_one(backup, record)
        print(f'部署中断，已恢复本次写入的原文件；备份: {backup}', file=sys.stderr)
        raise


def restore_one(backup, record):
    relative = Path(record['path'])
    if relative.is_absolute() or '..' in relative.parts:
        raise Error('回退清单包含非法路径。')
    path = PROJECT / relative
    if not within(path.resolve(), PROJECT.resolve()) or path.is_symlink():
        raise Error(f'回退路径越界/符号链接: {path}')
    if record['existed']:
        saved = backup / 'files' / relative
        if sha(saved) != record['before_sha256']:
            raise Error(f'备份校验失败: {saved}')
        atomic_write(path, saved.read_bytes())
        os.chmod(path, record['mode'])
    else:
        path.unlink(missing_ok=True)


def rollback(backup):
    stopped()
    backup = Path(backup).resolve()
    if not within(backup, (PROJECT / 'backups').resolve()):
        raise Error('请指定本 SDK backups 下由 bushu.sh 生成的备份目录。')
    manifest = json.loads((backup / 'restore.json').read_text())
    if manifest.get('project') != str(PROJECT) or manifest.get('status') != 'deployed':
        raise Error('此备份不是有效、尚未回退的部署记录。')
    for record in manifest['files']:
        relative = Path(record['path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise Error('备份路径不合法。')
        target = PROJECT / relative
        if not within(target.resolve(), PROJECT.resolve()) or target.is_symlink():
            raise Error('回退目标路径越界。')
        if sha(target) != record['after_sha256']:
            raise Error(f'部署后文件已被修改，拒绝覆盖: {target}')
        if record['existed'] and sha(backup / 'files' / relative) != record['before_sha256']:
            raise Error(f'备份内容校验失败: {relative}')
    current = {r['path']: (PROJECT / r['path']).read_bytes() for r in manifest['files']}
    restored = []
    try:
        stopped()
        for record in reversed(manifest['files']):
            restored.append(record)
            restore_one(backup, record)
    except BaseException:
        for record in reversed(restored):
            atomic_write(PROJECT / record['path'], current[record['path']])
        print('回退中断，已还原回退前的部署文件；可排除错误后重试。', file=sys.stderr)
        raise
    manifest['status'] = 'rolled_back'
    atomic_write(backup / 'restore.json', json.dumps(manifest, ensure_ascii=False, indent=2).encode())
    for filename in ('JOURNAL.md', 'MEMORY.md'):
        path = PROJECT / filename
        text = path.read_text() if path.exists() else f'# {filename[:-3]}\n'
        atomic_write(path, (text + f'\n- {stamp()}：已回退部署 `{backup}`；恢复磁盘文件，未重启/实体验证。\n').encode())
    print('已回退；控制节点未启动。备份:', backup)

