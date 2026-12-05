"""Read the active robot configuration without publishing commands (Python 3.8)."""
import hashlib
import json
import os
import re
from pathlib import Path
import yaml

FIELDS = ("policy_change_config", "multi_waypoint_config", "series_waypoint_config")


def agent_config():
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            args = (proc / "cmdline").read_bytes().decode().split("\0")
            if not any(Path(a).name == "robot_agent.py" for a in args):
                continue
            path = Path(args[args.index("--config") + 1])
            if not path.is_absolute():
                path = (proc / "cwd").resolve() / path
            config = yaml.safe_load(path.read_text())
            return {"pid": int(proc.name), "path": str(path), "config": config,
                    "mode": "monitor" if "--monitor" in args else "publish" if "--publish" in args else "observe"}
        except (OSError, ValueError, IndexError, UnicodeError):
            continue
    return None


def read_inventory():
    import rospy
    params = rospy.get_param("/sim2real_master_node", {})
    action_path = Path(params.get("action_path", "/nonexistent"))
    config_path = Path(params.get("config_path", "/nonexistent"))
    root = config_path.parent
    production = params.get("production_type", "custom")
    custom_path = action_path / "custom_action.yaml"
    binding_path = action_path / (str(production) + "_action.yaml")
    if not binding_path.is_file():
        binding_path = custom_path
    bindings, binding_error, binding_section = {}, '', None
    binding_production = production
    if binding_path.is_file():
        from bindings import load, matching_sections, section_of
        try:
            document = load(binding_path.read_text(encoding='utf-8'))
            if binding_path == custom_path and production != 'custom' and not matching_sections(document, production):
                binding_production = 'custom'
            binding_section = section_of(document, binding_production)
            bindings = {item['name']: item for field in FIELDS for item in binding_section.get(field, []) or []}
            if binding_production != production:
                binding_error = f'当前生产配置为 {production}。显示机器人 custom 配置中保存的键位，仅供查看。'
        except (OSError, ValueError, yaml.YAMLError) as exc:
            binding_error = str(exc)
    result = []
    native_trt = Path("/etc/nv_tegra_release").exists()
    policy_root = Path(params.get("policy_path", str(root / "policy")))
    for filename in ("base_policy.yaml", "base_waypoint.yaml"):
        file = action_path / filename
        if not file.is_file():
            continue
        for section, items in (yaml.safe_load(file.read_text()) or {}).items():
            if section not in FIELDS or not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict) or not item.get("name"):
                    continue
                bound = bindings.get(item["name"], {})
                key = str(bound.get("key") or "").strip().upper()
                if key in ("NULL", "NONE"):
                    key = ""
                files, issues, requires_preload = [], [], False
                for part in [item] + list(item.get("waypoint_config", []) or []):
                    if part.get("path"):
                        path = (config_path if filename == "base_policy.yaml" else root) / part["path"]
                        files.append({"path": str(path), "exists": path.is_file(), "role": "config" if filename == "base_policy.yaml" else "trajectory"})
                        if filename == "base_policy.yaml" and path.is_file():
                            try:
                                policy = yaml.safe_load(path.read_text())
                                if not isinstance(policy, dict) or not policy.get("policy_name"):
                                    raise ValueError("缺少 policy_name")
                                requires_preload = policy.get("algorithm")=="bydmmc"
                                model = policy_root / policy["policy_name"]
                                if native_trt and model.suffix == ".rknn":
                                    model = model.with_suffix(".trt")
                                files.append({"path": str(model), "exists": model.is_file(), "role": "model"})
                                if policy.get("future_file_name"):
                                    future = config_path / "future" / policy["future_file_name"]
                                    files.append({"path": str(future), "exists": future.is_file(), "role": "reference"})
                            except (OSError, ValueError, yaml.YAMLError) as exc:
                                issues.append("策略配置无法解析："+str(exc))
                missing = bool(issues) or any(not f["exists"] for f in files)
                completion, warning = None, ''
                if item["name"] == "hello" and section == "multi_waypoint_config" and key and not missing and not binding_error:
                    # Recovery is supported only for this controller and trajectory.
                    from system_modes import capabilities
                    expected = {"type":5, "duration":.013125, "back_to_zero":True,
                                "back_to_walk":True, "loop":True, "time_interval":.07}
                    if all(item.get(k) == v for k,v in expected.items()) and len(files) == 1:
                        digest = hashlib.sha256(Path(files[0]["path"]).read_bytes()).hexdigest()
                        if digest == "f3eddbf1bfada039fb2139bc939962336b7d5d8d90796cde6c71f18a40227141" and capabilities()["supported"]:
                            # Completion requires live feedback.
                            completion = 'hello_recover_v1'
                            warning = "使用招手后可能出现错误：结束时会从 LR 切回 AMP，已发生12/20关节输出不一致。若异常，请停止后续动作，在总览刷新状态并解除历史锁定。"
                result.append({"id": item["name"], "name": item["name"],
                    "label": bound.get("remark") or item.get("remark") or item["name"],
                    "kind": "policy" if section == "policy_change_config" else "trajectory",
                    "combo": key, "bound": bool(key), "files": files,
                    "missing": missing, "issues": issues, "requires_preload":requires_preload, "loop": bool(item.get("loop", False)),
                    "verified": False, "loaded": None,
                    "completion": completion,
                    "warning": warning,
                    "sequence_supported": bool(completion) or section == "policy_change_config" and not item.get("loop") and bool(key) and not missing})
    pending_count=0
    if binding_section is not None:
        from bindings import annotate
        pending_count=annotate(binding_path,binding_production,result,section=binding_section)
    if binding_error:
        for action in result:
            action['blocked_reason'] = '动作键位配置待核对：' + binding_error
            action['sequence_supported'] = False
    return {"actions": result, "action_path": str(action_path), "config_path": str(config_path),
            "production_type": production, "binding_pending_count":pending_count, "binding_error":binding_error,
            "scope": "disk_files_at_runtime_paths", "engine": "TensorRT" if native_trt else "configured",
            "config_hash": hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode()).hexdigest()}


class TailReader:
    """Read appended complete lines; reset cached state on rotation or truncation."""
    def __init__(self, path, limit=8*1024*1024):
        self.path, self.limit = Path(path), limit
        self.identity, self.offset, self.pending = None, 0, b""
        self.generation, self.bytes_read = 0, 0

    def lines(self):
        try:
            info = self.path.stat()
            identity = (info.st_dev, info.st_ino)
            reset = identity != self.identity or info.st_size < self.offset
            if reset:
                self.identity, self.offset, self.pending = identity, max(0, info.st_size-self.limit), b""
                self.generation += 1
            discard = reset and self.offset > 0
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                raw = handle.read(self.limit)
                self.offset = handle.tell()
            self.bytes_read += len(raw)
            parts = (self.pending+raw).split(b"\n")
            self.pending = parts.pop()
            if discard and parts:
                parts.pop(0)
            return [line.decode("utf-8", "replace") for line in parts]
        except FileNotFoundError:
            if self.identity is not None:
                self.identity, self.offset, self.pending = None, 0, b""
                self.generation += 1
            return []


_controller_tail = TailReader(Path.home()/".ros/log/latest/rosout.log")
_controller = {"name": None, "source": "current_boot_log", "stamp": None, "policy":None,"fault":None}
_controller_generation = -1
_audio_tail = TailReader(Path.home()/"fleet_agent/autostart.log", 512*1024)
_audio_last, _audio_generation = None, -1


def controller_state():
    global _controller_generation, _controller
    lines = _controller_tail.lines()
    if _controller_generation != _controller_tail.generation:
        _controller = {"name":None,"source":"current_boot_log","stamp":None,"policy":None,"fault":None}
        _controller_generation = _controller_tail.generation
    for line in lines:
        low = line.lower()
        policy = re.search(r'algorithm:\s*\[([^]]+)\],\s*policy name:\s*\[([^]]+)\]',line)
        if policy:
            _controller['policy']={'algorithm':policy.group(1),'name':policy.group(2),'source':'current_boot_log'}
            try:_controller['switch_stamp']=float(line.split()[0])
            except (ValueError,IndexError):_controller['switch_stamp']=None
        if 'Sim2Real started successfully' in line:_controller['fault']=None
        if 'init policy error' in low or 'updateaction error' in low or ('motoroutput.target_q size' in low and 'not equal' in low):
            try:
                fault_stamp = float(line.split()[0])
            except (ValueError, IndexError):
                fault_stamp = None
            mismatch = 'motoroutput.target_q size' in low
            detail = line[line.lower().find('motoroutput.target_q size'):] if mismatch else line[line.lower().find('updateaction error'):] if 'updateaction error' in low else 'init policy error'
            from transition_health import switch_fault
            from fault_ack import acknowledged
            previous=_controller.get('fault')
            eligible=switch_fault(detail,fault_stamp,_controller.get('switch_stamp'))
            if previous and not previous.get('switch_candidate') and not acknowledged(previous):eligible=False
            _controller['fault']={'switch_candidate':eligible,'message':'运控曾报告关节输出维数不一致，恢复尚未验证' if mismatch else '运控曾报告策略输出更新失败，恢复尚未验证' if 'updateaction error' in low else '运控曾报告策略初始化失败，恢复尚未验证',
                'source':'current_boot_log', 'latched':True, 'stamp':fault_stamp,
                'kind':'output_dimension' if mismatch else 'policy_update' if 'updateaction error' in low else 'policy_init', 'detail':detail[:500]}
        candidate = None
        if "from " in low and ("to protectionshutdown" in low or "to init" in low):
            candidate = "unknown"
        elif "standing trajectory finished, switch to standby" in low or "switch to standby state" in low:
            candidate = "standby"
        elif "switch to running" in low or "switched back to all-body walk policy:" in low:
            candidate = "running"
        elif "defaultcontrollernode hello action starting" in low:
            candidate = "upper_body"
        elif "sitting completed, entering damping mode" in low:
            candidate = "crouch"
        if candidate is not None:
            try:
                stamp = float(line.split()[0])
            except (ValueError, IndexError):
                stamp = None
            _controller.update(name=candidate,source="current_boot_log",stamp=stamp)
    from policy_readiness import policy_preload
    from fault_ack import acknowledged
    raw=_controller.get('fault');ack=acknowledged(raw)
    return dict(_controller,raw_fault=raw,fault=None if ack else raw,acknowledged_fault=raw if ack else None,preload=policy_preload())


def music_files(config):
    audio = (config or {}).get("audio", {})
    suffixes = (".wav", ".flac", ".ogg") if audio.get("player", "paplay") == "paplay" else (".wav", ".flac", ".ogg", ".mp3", ".m4a")
    root = Path(audio.get("allowed_dir", str(Path.home() / "music"))).resolve()
    files = []
    if root.is_dir():
        for file in sorted(root.iterdir()):
            try:
                if file.is_file() and file.resolve().parent == root and file.suffix.lower() in suffixes:
                    files.append({"name": file.name, "size": file.stat().st_size})
            except OSError:
                pass
    return {"enabled": bool(audio.get("enabled")), "directory": str(root), "files": files,
            "player": audio.get("player", "paplay")}


def audio_status():
    global _audio_last, _audio_generation
    lines = _audio_tail.lines()
    if _audio_generation != _audio_tail.generation:
        _audio_last, _audio_generation = None, _audio_tail.generation
    for line in lines:
        try:
            record = json.loads(line)
            if record.get("event") in ("audio_playing", "audio_stopped"):
                _audio_last = record
        except ValueError:
            pass
    last = _audio_last
    if not last or last["event"] == "audio_stopped":
        return {"playing": False, "paused": False, "file": None}
    try:
        proc = Path("/proc") / str(int(last["pid"]))
        command = (proc/"cmdline").read_bytes().decode("utf-8", "replace")
        state = (proc/"stat").read_text().rsplit(")", 1)[1].strip()[0]
        alive = last["file"] in command and state != "Z"
        return {"playing": alive, "paused": alive and state in ("T", "t"),
                "file": Path(last["file"]).name if alive else None}
    except (OSError, KeyError, ValueError):
        return {"playing": False, "paused": False, "file": None}
