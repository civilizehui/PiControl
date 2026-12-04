"""Local durable definitions and validation; credentials are never stored."""
import json
import math
from pathlib import Path
import re
import threading
import uuid

from .paths import ROOT, DATA, PACKAGED


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix+".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def robot_name(host):
    return "Pi Plus·"+str(host).rsplit(".", 1)[-1]


def keyboard_axes(value):
    if not isinstance(value, dict):
        raise ValueError("键盘输入格式无效")
    result = {}
    for key in ("forward", "left", "turn"):
        v = value.get(key, 0)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > {'forward':.264,'left':.402,'turn':.700}[key]:
            raise ValueError("前后输入范围±0.264，横移±0.402，转向±0.700")
        result[key] = float(v)
    return result


def validate_robot(value):
    host = str(value.get("host", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}", host):
        raise ValueError("请输入 IP 地址或主机名")
    user = str(value.get("username", "nvidia")).strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", user):
        raise ValueError("SSH 用户名无效")
    robot_id = str(value.get("robot_id", "robot_"+host.split(".")[-1]))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", robot_id):
        raise ValueError("机器人标识只能使用字母、数字、下划线和连字符")
    port = int(value.get("port", 22))
    agent_port = int(value.get("agent_port", 48900))
    if not 1 <= port <= 65535 or not 1 <= agent_port <= 65535:
        raise ValueError("端口范围为 1–65535")
    return {"id": str(value.get("id") or uuid.uuid4().hex[:12]),
            "name": robot_name(host), "host": host, "port": port,
            "username": user, "robot_id": robot_id, "agent_port": agent_port,
            "sdk_path": str(value.get("sdk_path") or "/home/nvidia/sim2real_master-feature-master_and_slave"),
            "gamepad_only": value.get("gamepad_only") is True,
            "legacy_temperature": bool(value.get("legacy_temperature", True))}


def validate_steps(steps):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 50:
        raise ValueError("序列需要 1–50 个步骤")
    result = []
    ids = set()
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("步骤格式无效")
        kind = step.get("kind")
        if kind not in ("stand", "crouch", "ready", "wait", "action"):
            raise ValueError("不支持的步骤类型")
        identifier = str(step.get("id") or uuid.uuid4().hex[:12])
        if identifier in ids:
            raise ValueError("步骤编号重复")
        ids.add(identifier)
        item = {"id": identifier, "kind": kind}
        if kind == "wait":
            seconds = float(step.get("seconds", 3))
            if not math.isfinite(seconds) or not .1 <= seconds <= 600:
                raise ValueError("等待时间范围为 0.1–600 秒")
            item["seconds"] = seconds
        if kind == "action":
            name = str(step.get("action", ""))
            if not name or len(name) > 150 or any(x in name for x in "\x00\n\r"):
                raise ValueError("动作名称无效")
            timeout = float(step.get("timeout", 300))
            if not math.isfinite(timeout) or not 5 <= timeout <= 900:
                raise ValueError("动作等待上限范围为 5–900 秒")
            item.update(action=name, timeout=timeout)
            duration = float(step.get("duration", 5))
            if not math.isfinite(duration) or not 3 <= duration <= 30:
                raise ValueError("招手持续时间范围为 3–30 秒")
            item["duration"] = duration
        result.append(item)
    return result


def music_filename(name):
    name = str(name)
    if name != Path(name).name or any(c in name for c in ("\x00", "\n", "\r", "/", "\\")) or len(name) > 160:
        raise ValueError("音频文件名无效")
    if Path(name).suffix.lower() not in (".wav", ".flac", ".ogg", ".mp3", ".m4a"):
        raise ValueError("支持 WAV、FLAC、OGG、MP3、M4A")
    return name


class Store:
    def __init__(self, directory=DATA):
        self.directory = Path(directory)
        self.lock = threading.RLock()
        file = self.directory/"robots.json"
        self.robots = json.loads(file.read_text(encoding="utf-8")) if file.exists() else [validate_robot({
            "id": "robot139", "name": "Pi Plus·139", "host": "192.168.1.139", "robot_id": "robot_139", "gamepad_only": True})]
        if PACKAGED and not file.exists():
            self.robots = []
        self.robots = [validate_robot(r) for r in self.robots]
        file = self.directory/"sequences.json"
        self.sequences = json.loads(file.read_text(encoding="utf-8")) if file.exists() else [{"id": "stand_wait_crouch", "name": "站立 · 等待三秒 · 蹲下",
            "steps": [{"id": "initial_stand", "kind": "stand"}, {"id": "wait_3", "kind": "wait", "seconds": 3}, {"id": "final_crouch", "kind": "crouch"}]}]

    def persist(self):
        with self.lock:
            save_json(self.directory/"robots.json", self.robots)
            save_json(self.directory/"sequences.json", self.sequences)

    def get_robot(self, identifier):
        with self.lock:
            robot = next((x for x in self.robots if x["id"] == identifier), None)
            if robot is None:
                raise ValueError("机器人不存在")
            return dict(robot)
