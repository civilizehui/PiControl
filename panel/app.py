import collections
import concurrent.futures
import json
import math
from pathlib import Path
import shlex
import threading
import time
import uuid

from .model import ROOT, Store, save_json, validate_robot, validate_steps
from .transport import Session

TERMINAL = {"completed", "failed", "cancelled", "unverified"}


def motion_reasons(status, actions, steps):
    reasons = []
    if not status.get("fresh") or not status.get("ssh"):
        return ["未连接或实时状态过期"]
    live = status["status"]
    if live.get("control", {}).get("owner") != "agent":
        reasons.append("请先将该机器人切换到程序控制")
    if live.get("fsm") != 5:
        reasons.append("当前总状态不是 DEFAULT；保护或故障需要先处理")
    if not live.get("agent_alive"):
        reasons.append("机器人控制代理未运行")
    values = live.get("telemetry", {})
    for key in ("fsm", "battery", "voltage", "bms", "tilt", "joints"):
        if key not in values or values[key]["age"] > (2.5 if key in ("battery", "voltage", "bms") else 1):
            reasons.append("反馈缺失或过期："+key)
    battery = values.get("battery", {}).get("value")
    if not isinstance(battery, (int, float)) or not 50 <= battery <= 100:
        reasons.append("本版运动测试要求电量至少 50%")
    bms = values.get("bms", {}).get("value", {})
    if any(not isinstance(bms.get(k), (int, float)) or not 0 <= bms[k] <= 45 for k in ("board_c", "cell_c")):
        reasons.append("电池温度不满足执行条件")
    tilt = values.get("tilt", {}).get("value")
    if not isinstance(tilt, (int, float)) or not math.isfinite(tilt) or tilt > 40:
        reasons.append("机身倾斜或姿态反馈异常")
    voltage = values.get("voltage", {}).get("value")
    if not isinstance(voltage, (int, float)) or not math.isfinite(voltage) or voltage <= 0:
        reasons.append("电压反馈无效")
    joints = values.get("joints", {}).get("value", {})
    if any(k not in joints or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in joints[k]) for k in ("L_calf", "R_calf")):
        reasons.append("膝关节反馈缺失或无效")
    first_motion = next((s for s in steps if s["kind"] != "wait"), None)
    if first_motion and first_motion["kind"] == "stand" and live.get("pose") not in ("stand", "crouch"):
        reasons.append("站立前未确认初始蹲姿，请核对现场与关节反馈")
    lookup = {a["id"]: a for a in actions}
    for step in steps:
        if step["kind"] != "action":
            continue
        action = lookup.get(step["action"])
        if not action or not action["bound"] or action["missing"]:
            reasons.append("动作未绑定或文件缺失："+step["action"])
        elif action["kind"] == "trajectory" and len(steps) != 1:
            reasons.append("轨迹动作尚无确认的完成反馈，只支持单独发送")
    return reasons


class App:
    def __init__(self, store=None):
        self.store = store or Store()
        self.sessions = {}
        self.tasks = {}
        self.logs = collections.deque(maxlen=1200)
        self.log_id = 0
        self.lock = threading.RLock()
        self.reference = self.load_reference()
        task_file = self.store.directory/"tasks.json"
        if task_file.exists():
            for task in json.loads(task_file.read_text()):
                if task["state"] not in TERMINAL:
                    task.update(state="unknown", reason="本机服务已重启，连接机器人后读取原任务")
                self.tasks[task["id"]] = task

    def persist_tasks(self):
        with self.lock:
            tasks = list(self.tasks.values())
            save_json(self.store.directory/"tasks.json", tasks[-100:])

    def load_reference(self):
        file = ROOT/"docs/robot139_reference_inventory.json"
        if not file.exists():
            return []
        result = []
        for row in json.loads(file.read_text())["registered"]:
            binding = row.get("binding") or {}
            key = str(binding.get("key") or "").upper()
            if key in ("NULL", "NONE"):
                key = ""
            result.append({"id": row["name"], "name": row["name"], "label": binding.get("remark") or row.get("remark") or row["name"],
                "kind": "policy" if row["section"] == "policy_change_config" else "trajectory", "combo": key,
                "bound": bool(key), "missing": any(not f["exists"] for f in row["files"]),
                "files": row["files"], "verified": False, "loaded": None,
                "sequence_supported": row["section"] == "policy_change_config" and bool(key) and all(f["exists"] for f in row["files"])})
        return result

    def log(self, level, text, robot=None, source="panel"):
        with self.lock:
            self.log_id += 1
            record = {"id": self.log_id, "time": time.time(), "level": level, "text": str(text), "robot": robot, "source": source}
            self.logs.append(record)
            # Credentials and request bodies never enter this event log.
            with (self.store.directory/"events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False)+"\n")

    def get_session(self, identifier):
        session = self.sessions.get(identifier)
        if not session:
            raise ValueError("请先连接该机器人")
        return session

    def state(self):
        robots = []
        with self.lock:
            profiles = list(self.store.robots)
            sessions = dict(self.sessions)
            tasks = [dict(t) for t in self.tasks.values()]
            logs = list(self.logs)
        for profile in profiles:
            session = sessions.get(profile["id"])
            connection = session.status() if session else {"ssh": False, "fresh": False, "age": None, "error": None, "status": None, "metadata": None}
            actions = ((connection.get("metadata") or {}).get("inventory") or {}).get("actions", [])
            robots.append(dict(profile, connection=connection, action_count=len(actions)))
        return {"robots": robots, "sequences": self.store.sequences, "tasks": tasks[-50:], "logs": logs,
                "reference_actions": self.reference, "reference_date": "2026-10-14", "version": "0.2.0"}

    def connect(self, identifier, values):
        profile = self.store.get_robot(identifier)
        active = self.active_tasks(identifier)
        if any(t["state"] != "unknown" for t in active):
            raise ValueError("任务运行中，不允许重新连接")
        with self.lock:
            previous = self.sessions.pop(identifier, None)
        if previous:
            previous.close()
        session = Session(profile, self.log)
        session.connect(password=values.get("password", ""), key_path=values.get("key_path", ""), trusted=values.get("trust_fingerprint"))
        with self.lock:
            self.sessions[identifier] = session
        self.log("info", "SSH 已连接，正在读取实时状态", identifier)
        for task in active:
            threading.Thread(target=self.follow_task, args=(task, True), daemon=True).start()
        return {"connected": True}

    def disconnect(self, identifier):
        if self.active_tasks(identifier):
            raise ValueError("该机仍有运行任务；请先停止后续步骤并确认现场状态，再断开")
        session = self.sessions.pop(identifier, None)
        if session:
            session.close()
        self.log("info", "已断开连接", identifier)
        return {"disconnected": True}

    def active_tasks(self, robot):
        with self.lock:
            return [t for t in self.tasks.values() if t["robot"] == robot and t["state"] not in TERMINAL]

    def operation(self, identifier, op, **values):
        profile = self.store.get_robot(identifier)
        if op == "mode" and values.get("owner") != "gamepad" and profile.get("gamepad_only"):
            raise ValueError("该机已设置保留手柄输入，请先在机器人设置中解除限制")
        session = self.get_session(identifier)
        if op == "mode" and self.active_tasks(identifier):
            raise ValueError("先停止该机后续步骤，再切换控制来源")
        result = session.rpc(op, **values)
        if op == "mode":
            live = result.get("graph", {}).get("live", [])
            names = [n["name"] for n in live]
            owner = values["owner"]
            valid = names == ["/joy_node"] if owner == "gamepad" else len(names) == 1 and names[0].startswith("/fleet_robot_agent_")
            if not valid:
                raise RuntimeError("切换回执已返回，但实际输入来源未核实；请查看状态")
            self.log("info", "控制来源已切换为"+("手柄" if owner == "gamepad" else "程序"), identifier)
        elif op == "inventory":
            with session.lock:
                session.metadata["inventory"] = result
        elif op == "music-list":
            with session.lock:
                session.metadata["music"] = result
        elif op == "audio":
            self.log("info", "音乐操作："+values["audio"]["action"], identifier)
        return result

    def run_sequence(self, targets, steps, site_ready, sequence_id=None):
        steps = validate_steps(steps)
        if site_ready is not True:
            raise ValueError("执行前请确认现场准备条件")
        if not isinstance(targets, list) or not targets or len(targets) != len(set(targets)):
            raise ValueError("请选择有效且不重复的目标机器人")
        with self.lock:
            blockers = {}
            for identifier in targets:
                if self.store.get_robot(identifier).get("gamepad_only"):
                    blockers[identifier] = ["该机已设置保留手柄输入，不允许程序运动"]
                    continue
                session = self.get_session(identifier)
                status = session.status()
                actions = ((status.get("metadata") or {}).get("inventory") or {}).get("actions", [])
                reasons = motion_reasons(status, actions, steps)
                if self.active_tasks(identifier):
                    reasons.append("已有运行任务")
                if reasons:
                    blockers[identifier] = reasons
            if blockers:
                raise ValueError("执行前检查未通过："+json.dumps(blockers, ensure_ascii=False))
            group = uuid.uuid4().hex[:12]
            tasks = []
            for identifier in targets:
                task_id = "pi-panel-"+uuid.uuid4().hex
                task = {"id": task_id, "group": group, "robot": identifier, "state": "starting", "index": -1,
                        "steps": steps, "sequence_id": sequence_id, "created": time.time(), "events": [],
                        "directory": "/tmp/pi_control_panel_jobs/"+task_id}
                self.tasks[task_id] = task
                tasks.append(task)
        for task in tasks:
            threading.Thread(target=self.follow_task, args=(task,), daemon=True).start()
        self.log("info", "已创建任务组 "+group+"，目标 "+str(len(targets))+" 台")
        self.persist_tasks()
        return {"group": group, "tasks": [t["id"] for t in tasks]}

    def follow_task(self, task, resume=False):
        session = self.get_session(task["robot"])
        try:
            if not resume:
                with session.sftp() as sftp:
                    try:
                        sftp.mkdir("/tmp/pi_control_panel_jobs", mode=0o700)
                    except IOError:
                        if sftp.normalize("/tmp/pi_control_panel_jobs") != "/tmp/pi_control_panel_jobs":
                            raise RuntimeError("任务根目录异常")
                    sftp.mkdir(task["directory"], mode=0o700)
                plan = {"task_id": task["id"], "robot_id": session.profile["robot_id"], "agent_port": session.profile["agent_port"], "steps": task["steps"]}
                session.write_json(task["directory"]+"/plan.json", plan)
                command = "nohup python3 -u "+shlex.quote(session.remote_base+"/worker.py")+" --directory "+shlex.quote(task["directory"])+" > "+shlex.quote(task["directory"]+"/events.jsonl")+" 2>&1 < /dev/null & panel_task_pid=$!; printf '%s\\n' \"$panel_task_pid\" > "+shlex.quote(task["directory"]+"/pid")+"; printf '%s\\n' \"$panel_task_pid\""
                _, stdout, _ = session.client.exec_command(session.shell(command), timeout=10)
                task["pid"] = int(stdout.read().decode().strip())
                self.persist_tasks()
            else:
                task.update(state="starting", events=[])
                if not task.get("pid"):
                    with session.sftp() as sftp:
                        with sftp.open(task["directory"]+"/pid", "r") as handle:
                            task["pid"] = int(handle.read().decode().strip())
            offset, buffer, idle = 0, b"", time.monotonic()
            while task["state"] not in TERMINAL:
                with session.sftp() as sftp:
                    with sftp.open(task["directory"]+"/events.jsonl", "rb") as handle:
                        handle.seek(offset)
                        chunk = handle.read()
                        offset += len(chunk)
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    idle = time.monotonic()
                    with self.lock:
                        task["events"].append(record)
                        task["events"] = task["events"][-120:]
                        event = record.get("event")
                        if event == "task_started":
                            task["state"] = "running"
                        elif event == "step_started":
                            task.update(state="running", index=record["index"])
                        elif event in ("task_completed", "task_failed", "task_cancelled", "task_input_sent"):
                            task["state"] = {"task_completed": "completed", "task_failed": "failed", "task_cancelled": "cancelled", "task_input_sent": "unverified"}[event]
                            task["reason"] = record.get("reason")
                            task["finished"] = time.time()
                            self.log("error" if task["state"] == "failed" else "info", "任务"+task["state"]+"："+str(task.get("reason") or task["id"]), task["robot"])
                    self.persist_tasks()
                if time.monotonic()-idle > 12:
                    _, out, _ = session.client.exec_command("ps -o stat= -p "+str(task["pid"]), timeout=5)
                    process_state = out.read().decode().strip()
                    if not process_state or process_state.startswith("Z"):
                        raise RuntimeError("机器人任务进程已退出，但没有返回结束记录")
                    idle = time.monotonic()
                time.sleep(.5)
        except Exception as exc:
            with self.lock:
                task.update(state="unknown" if task.get("pid") else "failed", reason="任务反馈中断；连接后将读取原任务，不重新执行："+str(exc))
            self.log("error", task["reason"], task["robot"])
            self.persist_tasks()

    def cancel_task(self, identifier):
        with self.lock:
            task = self.tasks.get(identifier)
        if not task:
            raise ValueError("任务不存在")
        if task["state"] in TERMINAL:
            return {"already_finished": True}
        session = self.get_session(task["robot"])
        with session.sftp() as sftp:
            with sftp.open(task["directory"]+"/cancel", "w") as handle:
                handle.write("stop future steps")
        self.log("warn", "已请求停止后续步骤；当前整机动作不保证取消", task["robot"])
        return {"requested": True, "note": "停止后续步骤；当前整机动作由原厂控制器处理"}

    def save_sequence(self, value):
        steps = validate_steps(value["steps"])
        name = str(value.get("name", "新动作序列")).strip()[:80]
        if not name:
            raise ValueError("请填写序列名称")
        identifier = str(value.get("id") or uuid.uuid4().hex[:12])
        updates = []
        for task in list(self.tasks.values()):
            if task["sequence_id"] == identifier and task["state"] not in TERMINAL:
                try:
                    result = self.get_session(task["robot"]).rpc("edit-plan", directory=task["directory"], steps=steps)
                    task["steps"] = steps
                    updates.append({"robot": task["robot"], "updated": True, **result})
                except Exception as exc:
                    updates.append({"robot": task["robot"], "updated": False, "error": str(exc)})
        item = {"id": identifier, "name": name, "steps": steps}
        with self.store.lock:
            self.store.sequences = [s for s in self.store.sequences if s["id"] != identifier]+[item]
            self.store.persist()
        return {"sequence": item, "running_updates": updates}

    def close(self):
        for session in list(self.sessions.values()):
            session.close()
