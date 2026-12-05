import collections
import copy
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
from .keyboard import KeyboardSession
from .deployment import Deployments
from .vision import Vision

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
    if live.get("controller",{}).get("fault"):
        reasons.append("原厂策略初始化或关节输出异常，请先检查并重新初始化运控")
    values = live.get("telemetry", {})
    for key in ("fsm", "battery", "voltage", "bms", "tilt", "joints"):
        if key not in values or values[key]["age"] > (2.5 if key in ("battery", "voltage", "bms") else 1):
            reasons.append("反馈缺失或过期："+key)
    battery = values.get("battery", {}).get("value")
    if not isinstance(battery, (int, float)) or not 25 <= battery <= 100:
        reasons.append("电量低于25%，运动已锁定")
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
        elif action.get('blocked_reason'):
            reasons.append(action['blocked_reason'])
        elif action.get("requires_preload") and {f['path'] for f in action.get('files',[]) if f.get('role')=='reference'}.intersection((live.get('controller',{}).get('preload') or {}).get('failed',[])):
            reasons.append('动作参考数据预加载失败：'+step['action'])
        elif action.get("loop") and not action.get("completion"):
            reasons.append("此循环动作尚无核对过的结束方式，暂不执行："+step["action"])
        elif action["kind"] == "trajectory" and not action.get("completion") and len(steps) != 1:
            reasons.append("轨迹动作尚无确认的完成反馈，只支持单独发送")
    return reasons


from .version import VERSION


class App:
    LOG_SEGMENT_BYTES = 8 * 1024 * 1024
    LOG_BACKUPS = 3
    LOG_TEXT_CHARS = 16384

    def __init__(self, store=None):
        from .discovery import Discovery
        self.discovery = Discovery()
        self.store = store or Store()
        self.vision = Vision(self.store.directory)
        self.sessions = {}
        self.tasks = {}
        self.logs = collections.deque(maxlen=1200)
        self.log_id = 0
        self.lock = threading.RLock()
        self.log_file_lock = threading.Lock()
        self.log_file = None
        self.log_file_size = 0
        self.log_closed = False
        self.persist_lock = threading.Lock()
        self.control_operations = set()
        self.keyboards = {}
        self.boot_id = uuid.uuid4().hex
        self.deployments = Deployments(self)
        self._assistant = None
        self._development = None
        self.reference = self.load_reference()
        task_file = self.store.directory/"tasks.json"
        if task_file.exists():
            for task in json.loads(task_file.read_text(encoding="utf-8")):
                if task["state"] not in TERMINAL:
                    task.update(state="unknown", reason="本机服务已重启，连接机器人后读取原任务")
                self.tasks[task["id"]] = task

    def persist_tasks(self):
        # Serialize saves but release the state lock before slow disk I/O.
        # Callers must not hold self.lock; snapshot before writing preserves events.
        with self.persist_lock:
            with self.lock:
                tasks = list(self.tasks.values())
                retained = [t for t in tasks if t["state"] in TERMINAL][-100:]+[t for t in tasks if t["state"] not in TERMINAL]
                snapshot = copy.deepcopy(retained)
            save_json(self.store.directory/"tasks.json", snapshot)
            with self.lock:
                retained_ids = {t['id'] for t in retained}
                discarded_ids = {t['id'] for t in tasks} - retained_ids
                for identifier in discarded_ids:
                    if self.tasks.get(identifier, {}).get('state') in TERMINAL:
                        self.tasks.pop(identifier, None)

    def load_reference(self):
        file = ROOT/"resources/reference_inventory.json"
        if not file.exists():
            return []
        result = []
        for row in json.loads(file.read_text(encoding="utf-8"))["registered"]:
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
        text = str(text)
        if len(text) > self.LOG_TEXT_CHARS:
            text = text[:self.LOG_TEXT_CHARS] + '… [日志过长，已截断]'
        with self.lock:
            self.log_id += 1
            record = {"id": self.log_id, "time": time.time(), "level": level, "text": text, "robot": robot, "source": source}
            self.logs.append(record)
        # Disk serialization is separate from the global state lock. IDs/timestamps
        # remain authoritative if independent writers arrive out of order.
        with self.log_file_lock:
            if self.log_closed:
                return
            path = self.store.directory / 'events.jsonl'
            encoded = (json.dumps(record, ensure_ascii=False) + '\n').encode('utf-8')
            if self.log_file is None:
                self.log_file_size = path.stat().st_size if path.exists() else 0
            if self.log_file_size + len(encoded) > self.LOG_SEGMENT_BYTES:
                if self.log_file is not None:
                    self.log_file.__exit__(None, None, None)
                    self.log_file = None
                for index in range(self.LOG_BACKUPS, 0, -1):
                    source = path if index == 1 else path.with_name('events.%d.jsonl' % (index - 1))
                    target = path.with_name('events.%d.jsonl' % index)
                    if source.exists():
                        source.replace(target)
                self.log_file_size = 0
            if self.log_file is None:
                # Unbuffered writes keep the existing visibility guarantee;
                # reuse the handle without a queue, worker or shutdown backlog.
                self.log_file = path.open('ab', buffering=0)
            try:
                pending = memoryview(encoded)
                while pending:
                    written = self.log_file.write(pending)
                    if not written: raise OSError('日志写入未完成')
                    self.log_file_size += written
                    pending = pending[written:]
            except BaseException:
                self.log_file.__exit__(None, None, None)
                self.log_file = None
                raise

    def get_session(self, identifier):
        session = self.sessions.get(identifier)
        if not session:
            raise ValueError("请先连接该机器人")
        return session

    def state(self, light=False, logs_after=0, deployments_after=None):
        robots = []
        deployment_robots,deployment_state=self.deployments.live_snapshot(deployments_after if light else None)
        with self.lock:
            profiles = list(self.store.robots)
            sessions = dict(self.sessions)
            history = list(self.tasks.values())
            active = [t for t in history if t["state"] not in TERMINAL]
            active_robots = {t["robot"] for t in active}
            visible = [t for t in history if t["state"] in TERMINAL][-100:]+active
            tasks = [dict({k:v for k,v in t.items() if not light or k!="events"}, event_revision=t.get("event_revision", len(t.get("events", [])))) for t in visible]
            logs = [l for l in self.logs if not light or l["id"]>logs_after]
            log_cursor = self.log_id
        for profile in profiles:
            session = sessions.get(profile["id"])
            connection = session.status(include_metadata=False) if session and light else session.status() if session else {"ssh": False, "fresh": False, "age": None, "error": None, "status": None, "metadata": None}
            metadata = (session.metadata if session else None) if light else connection.get("metadata")
            actions = ((metadata or {}).get("inventory") or {}).get("actions", [])
            if light and connection.get("status"):
                connection["status"] = {k:v for k,v in connection["status"].items() if k!="logs"}
            deployment_busy = profile["id"] in deployment_robots
            busy = profile["id"] in self.control_operations or deployment_busy
            keyboard = self.keyboards.get(profile["id"])
            keyboard_status = keyboard.status() if keyboard else {"active":False}
            head = getattr(session, 'head', None)
            head_status = head.status() if head and type(head.active) is bool else {'active':False}
            reasons = motion_reasons(connection, [], [])
            if profile.get("gamepad_only"):
                reasons.append("保留手柄")
            if busy or profile["id"] in active_robots or keyboard_status["active"] or head_status['active']:
                reasons.append("控制或任务占用中")
            if (connection.get("status") or {}).get("pose") not in ("stand","crouch"):
                reasons.append("姿态尚未稳定确认")
            robots.append(dict(profile, connection=connection, action_count=len(actions), control_busy=busy, deployment_busy=deployment_busy,
                               keyboard=keyboard_status, head=head_status, execution_ready=not reasons, execution_reasons=reasons))
        visible_tasks = [t for t in tasks if t["state"] in TERMINAL][-100:]+[t for t in tasks if t["state"] not in TERMINAL]
        result = {"robots": robots, "tasks": sorted(visible_tasks,key=lambda t:t.get("created",0)), "logs": logs, "log_cursor": log_cursor,
                  "boot_id": self.boot_id, "version": VERSION}
        result.update(deployment_state)
        if not light:
            result.update(sequences=self.store.sequences, reference_actions=self.reference, reference_date="2026-10-14")
            result['packages'] = self.deployments.packages.list()
        return result

    def connect(self, identifier, values):
        profile = self.store.get_robot(identifier)
        with self.lock:
            if identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                raise ValueError("控制或连接切换中，请等待完成后再连接")
            active = self.active_tasks(identifier)
            if any(t["state"] != "unknown" for t in active):
                raise ValueError("任务运行中，不允许重新连接")
            self.control_operations.add(identifier)
            previous = self.sessions.pop(identifier, None)
            previous_keyboard = self.keyboards.pop(identifier, None)
        session = None
        try:
            try:
                if previous_keyboard:
                    previous_keyboard.stop()
            finally:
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
        except Exception:
            if session:
                session.close()
            raise
        finally:
            with self.lock:
                self.control_operations.discard(identifier)

    def disconnect(self, identifier):
        with self.lock:
            if self.active_tasks(identifier) or identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                raise ValueError("该机仍有运行任务或连接切换；请先停止后续步骤并确认现场状态，再断开")
            self.control_operations.add(identifier)
            session = self.sessions.pop(identifier, None)
            keyboard = self.keyboards.pop(identifier, None)
        try:
            try:
                if keyboard:
                    keyboard.stop()
            finally:
                if session:
                    session.close()
            self.log("info", "已断开连接", identifier)
            return {"disconnected": True}
        finally:
            with self.lock:
                self.control_operations.discard(identifier)

    def active_tasks(self, robot):
        with self.lock:
            return [t for t in self.tasks.values() if t["robot"] == robot and t["state"] not in TERMINAL]

    def operation(self, identifier, op, **values):
        profile = self.store.get_robot(identifier)
        if op == "mode" and values.get("owner") != "gamepad" and profile.get("gamepad_only"):
            raise ValueError("该机已设置保留手柄输入，请先在机器人设置中解除限制")
        session = self.get_session(identifier)
        if op == "mode":
            with self.lock:
                if self.active_tasks(identifier) or identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                    raise ValueError("先停止该机后续步骤，再切换控制来源")
                self.control_operations.add(identifier)
        try:
            if op == 'audio' and (session.metadata or {}).get('music',{}).get('player') == 'paplay':
                result = session.audio.command(values['audio'])
            else:
                result = session.rpc(op, **values)
            if op == "mode":
                live = result.get("graph", {}).get("live", [])
                names = [n["name"] for n in live]
                owner = values["owner"]
                valid = names == ["/joy_node"] if owner == "gamepad" else len(names) == 1 and names[0].startswith("/fleet_robot_agent_")
                if not valid:
                    raise RuntimeError("切换回执已返回，但实际输入来源未核实；请查看状态")
                with session.lock:
                    session.verified_control = dict(result["graph"], owner=owner, driver_present=True)
                    if isinstance(session.snapshot, dict):
                        session.snapshot = dict(session.snapshot, control=session.verified_control)
                self.log("info", "控制来源已切换为"+("手柄" if owner == "gamepad" else "程序"), identifier)
            elif op == "inventory":
                with session.lock:
                    session.metadata["inventory"] = result
                    session.metadata_changed()
            elif op == "music-list":
                with session.lock:
                    session.metadata["music"] = result
                    session.metadata_changed()
            elif op == "audio":
                self.log("info", "音乐操作："+values["audio"]["action"], identifier)
            return result
        finally:
            if op == "mode":
                with self.lock:
                    self.control_operations.discard(identifier)

    def bindings(self,identifier,values=None):
        session=self.get_session(identifier)
        if values is None:return session.rpc('bindings')
        if self.store.get_robot(identifier).get('gamepad_only'):
            raise ValueError('该机器人保留手柄输入，不允许在本面板修改键位')
        changes=values.get('changes') if 'changes' in values else [dict(action=values.get('action'),key=values.get('key'))]
        if not isinstance(values.get('revision'),str) or not isinstance(changes,list) or not 1<=len(changes)<=200 or any(not isinstance(c,dict) or not isinstance(c.get('action'),str) or not isinstance(c.get('key'),str) for c in changes):
            raise ValueError('键位修改参数不完整')
        with self.lock:
            if self.active_tasks(identifier) or identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                raise ValueError('机器人有任务、键盘或部署占用，请结束后再修改键位')
            self.control_operations.add(identifier)
        try:
            payload=dict(changes=changes) if 'changes' in values else dict(action=values['action'],key=values['key'])
            result=session.rpc('binding-save',revision=values['revision'],**payload)
            with session.lock:
                session.metadata['inventory']=result['inventory'];session.metadata_changed()
            if result.get('changed'):
                self.log('info','动作键位已保存：'+'；'.join(c['action']+' → '+(c['key'] or '未分配') for c in changes)+'；重启机器人后生效。备份：'+str(result.get('backup','')),identifier)
            return result
        finally:
            with self.lock:self.control_operations.discard(identifier)

    def change_system_mode(self, identifier, values):
        profile = self.store.get_robot(identifier)
        if profile.get("gamepad_only"):
            raise ValueError("该机保留手柄输入，不允许本面板修改系统模式")
        if values.get("supported_site") is not True:
            raise ValueError("请先确认机器人有可靠支撑、现场可立即急停")
        if values.get("target") not in ("default", "protect", "teach", "init"):
            raise ValueError("不支持的系统模式")
        session = self.get_session(identifier)
        status = session.require_fresh()
        if status.get("control", {}).get("owner") != "agent":
            raise ValueError("请先将这台机器人切到程序输入")
        if not ((session.status().get("metadata") or {}).get("system_modes") or {}).get("supported"):
            raise ValueError("该运控版本尚未核对，不开放模式写入")
        if values.get("expected_fsm") != status.get("fsm"):
            raise ValueError("系统模式已变化，请重新打开切换窗口核对")
        with self.lock:
            if self.active_tasks(identifier) or identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                raise ValueError("该机仍有任务或模式操作，请等待完成")
            self.control_operations.add(identifier)
        try:
            result = session.rpc("system-mode", target=values["target"], supported_site=True)
            self.log("info", "系统模式已确认："+values["target"].upper(), identifier)
            return result
        finally:
            with self.lock:
                self.control_operations.discard(identifier)

    def run_sequence(self, targets, steps, site_ready, sequence_id=None):
        steps = validate_steps(steps)
        if site_ready is not True:
            raise ValueError("执行前请确认现场准备条件")
        if not isinstance(targets, list) or not targets or len(targets) != len(set(targets)):
            raise ValueError("请选择有效且不重复的目标机器人")
        with self.lock:
            blockers = {}
            for identifier in targets:
                if identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                    blockers[identifier] = ["控制切换中或键盘控制占用中，请先停用或等待完成"]
                    continue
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
                task["launch_attempted"] = True
                self.persist_tasks()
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
                        task["event_revision"] = task.get("event_revision", len(task["events"]))+1
                        task["events"].append(record)
                        task["events"] = task["events"][-120:]
                        event = record.get("event")
                        if event == "task_started":
                            task["state"] = "running"
                        elif event == "step_started":
                            task.update(state="running", index=record["index"])
                        elif event == "task_motion_pending":
                            task.update(state="unknown", motion_pending=True, reason=record.get("reason", "循环动作结束尚未确认，请现场处理后核对"))
                        elif event in ("task_completed", "task_failed", "task_cancelled", "task_input_sent"):
                            task["state"] = {"task_completed": "completed", "task_failed": "failed", "task_cancelled": "cancelled", "task_input_sent": "unverified"}[event]
                            task["reason"] = record.get("reason")
                            task["finished"] = time.time()
                    if event in ("task_failed", "task_completed", "task_cancelled", "task_input_sent"):
                        self.log("error" if task["state"] == "failed" else "info", "任务"+task["state"]+"："+str(task.get("reason") or task["id"]), task["robot"])
                    self.persist_tasks()
                    if event == "task_motion_pending":
                        return
                if time.monotonic()-idle > 12:
                    _, out, _ = session.client.exec_command("ps -o stat= -p "+str(task["pid"]), timeout=5)
                    process_state = out.read().decode().strip()
                    if not process_state or process_state.startswith("Z"):
                        raise RuntimeError("机器人任务进程已退出，但没有返回结束记录")
                    idle = time.monotonic()
                time.sleep(.5)
        except Exception as exc:
            with self.lock:
                task.update(state="unknown" if task.get("pid") or task.get("launch_attempted") else "failed", reason="任务反馈中断；连接后将读取原任务，不重新执行："+str(exc))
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

    def reconcile_task(self, identifier):
        with self.lock:
            task = self.tasks.get(identifier)
            if not task or task["state"] != "unknown" or not any(e.get("event") == "task_motion_pending" for e in task["events"]):
                raise ValueError("仅支持核对循环动作结束状态不明的任务")
        result = self.get_session(task["robot"]).rpc("reconcile-wave", directory=task["directory"])
        if not result.get("confirmed_stopped"):
            raise RuntimeError("机器人未确认循环结束")
        with self.lock:
            task.update(state="failed", motion_pending=False, reason="原任务未完成；现已核对招手停止，后续步骤未执行", finished=time.time())
            task["events"].append({"event":"task_reconciled", "time":time.time(), **result})
        self.persist_tasks()
        self.log("info", "已核对招手停止；原任务保持失败，不恢复后续步骤", task["robot"])
        return result

    def refresh_unlock(self, identifier):
        with self.lock:
            if identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                raise ValueError('请先结束键盘控制、模式切换或部署，再刷新状态')
            tasks=self.active_tasks(identifier)
            if any(t['state']!='unknown' for t in tasks):
                raise ValueError('任务仍在执行，刷新不会中断或释放正在运行的任务')
            session=self.get_session(identifier)
            self.control_operations.add(identifier)
        try:
            result=session.rpc('refresh-unlock',directories=[t['directory'] for t in tasks])
            if not result.get('unlocked'):raise RuntimeError('未取得解除锁定的核对结果')
            checked={t['directory'] for t in result.get('tasks',[]) if t.get('confirmed_stopped')}
            with self.lock:
                for task in tasks:
                    if task['directory'] not in checked:continue
                    task.update(state='failed',motion_pending=False,finished=time.time(),reason='状态刷新已核对任务结束；原任务不继续')
                    task['events'].append({'event':'task_reconciled','time':time.time(),'reason':'手动刷新状态并解除历史锁定'})
                    task['event_revision']=task.get('event_revision',0)+1
            self.persist_tasks()
            self.log('info','已刷新机器人状态并解除历史锁定；原任务不继续，新故障仍会锁定',identifier)
            return result
        finally:
            with self.lock:self.control_operations.discard(identifier)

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
        for keyboard in list(self.keyboards.values()):
            keyboard.stop()
        for session in list(self.sessions.values()):
            session.close()
        if self._development is not None:
            self._development.close()
        if self._assistant is not None:
            self._assistant.close()
        with self.log_file_lock:
            self.log_closed = True
            if self.log_file is not None:
                self.log_file.__exit__(None, None, None)
                self.log_file = None

    @property
    def development(self):
        with self.lock:
            if self._development is None:
                from .development import Development
                self._development = Development(self)
            return self._development

    @property
    def assistant(self):
        with self.lock:
            if self._assistant is None:
                from .assistant import Assistant
                self._assistant = Assistant()
            return self._assistant

    def assistant_context(self):
        # Explicit allowlist: no credentials, IPs, logs, camera images or motion tools.
        with self.lock:
            connections = [session.status(include_metadata=False) for session in self.sessions.values()]
            return {'connected_robots': sum(bool(c.get('ssh') and c.get('fresh')) for c in connections),
                    'keyboard_enabled': any(k.active for k in self.keyboards.values())}

    def keyboard_active(self, identifier):
        keyboard = self.keyboards.get(identifier)
        return bool(keyboard and keyboard.active)

    def head_active(self, identifier):
        head = getattr(self.sessions.get(identifier), 'head', None)
        return bool(head and head.active is True)

    def manual_control_active(self, identifier):
        return self.keyboard_active(identifier) or self.head_active(identifier)

    def start_head(self, identifier, values):
        if values.get('site_ready') is not True:
            raise ValueError('请确认机器人已站稳、头部周围无遮挡')
        with self.lock:
            if self.store.get_robot(identifier).get('gamepad_only'):
                raise ValueError('该机器人保留手柄输入')
            if self.active_tasks(identifier) or identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                raise ValueError('请先停止键盘、动作或其他控制操作')
            session = self.get_session(identifier)
            snapshot = session.status()
            reasons = motion_reasons(snapshot, [], [])
            live = snapshot.get('status') or {}
            joints = (live.get('telemetry',{}).get('joints') or {}).get('value',{})
            if live.get('pose') != 'stand' or live.get('controller',{}).get('name') not in ('standby','running'):
                reasons.append('请先站稳，结束当前动作')
            if not all(name in joints for name in ('Head_Yaw','Head_Pitch')):
                reasons.append('缺少头部电机反馈')
            if reasons: raise ValueError('；'.join(reasons))
            self.control_operations.add(identifier)
        try:
            result = session.head.start()
            self.log('info','头部控制已启用',identifier)
            return result
        except Exception:
            session.head.stop()
            raise
        finally:
            with self.lock: self.control_operations.discard(identifier)

    def head_input(self, identifier, values):
        session = self.get_session(identifier)
        if session.head.id == values.get('id') and session.head.active:
            snapshot = session.status(include_metadata=False)
            if motion_reasons(snapshot, [], []) or self.active_tasks(identifier):
                session.head.stop(values.get('id'))
                raise ValueError('机器人状态变化，头部控制已停止')
        return session.head.send(values)

    def stop_head(self, identifier, values):
        if not values.get('id'): raise ValueError('缺少头部会话标识')
        return self.get_session(identifier).head.stop(values['id'])

    def start_keyboard(self, identifier, values):
        if values.get("site_ready") is not True:
            raise ValueError("请先确认现场可以行走并能立即停机")
        with self.lock:
            if self.store.get_robot(identifier).get("gamepad_only"):
                raise ValueError("该机器人保留手柄输入")
            if self.active_tasks(identifier) or identifier in self.control_operations or self.manual_control_active(identifier) or self.deployments.busy(identifier):
                raise ValueError("机器人已有任务或控制操作")
            session = self.get_session(identifier)
            status = session.status()
            reasons = motion_reasons(status, [], [])
            live = status.get("status") or {}
            if live.get("pose") != "stand" or live.get("controller", {}).get("name") != "running":
                reasons.append("请先站立并完成动作准备")
            if not (status.get("metadata") or {}).get("keyboard", {}).get("enabled"):
                reasons.append("机器人摇杆接口尚未启用，连接后需核对allow_stick设置")
            if reasons:
                raise ValueError("；".join(reasons))
            self.control_operations.add(identifier)
        keyboard = KeyboardSession(session, self.log)
        try:
            result = keyboard.start()
            with self.lock:
                self.keyboards[identifier] = keyboard
            self.log("info", "键盘输入已启用", identifier)
            return result
        except Exception:
            keyboard.stop()
            raise
        finally:
            with self.lock:
                self.control_operations.discard(identifier)

    def keyboard_input(self, identifier, values):
        keyboard = self.keyboards.get(identifier)
        if not keyboard:
            raise ValueError("请先启用键盘控制")
        # Input must remain safe even when the browser's status poll is busy.
        # A stale/foreign session must never stop the current owner's session.
        if values.get('id') == keyboard.id and keyboard.active:
            snapshot = keyboard.session.status(include_metadata=False)
            live = snapshot.get('status') or {}
            battery = (live.get('telemetry') or {}).get('battery') or {}
            if (not snapshot.get('fresh') or live.get('fsm') != 5 or
                    (live.get('control') or {}).get('owner') != 'agent' or
                    not isinstance(battery.get('age'), (int, float)) or not 0 <= battery['age'] <= 2.5 or
                    not isinstance(battery.get('value'), (int, float)) or not 25 <= battery['value'] <= 100):
                keyboard.stop(values.get('id'))
                raise ValueError('机器人控制条件变化，键盘输入已停止')
        return keyboard.send(values.get("id"), values.get("seq"), values.get("axes", {}), values.get("sent_at"))

    def stop_keyboard(self, identifier, values):
        keyboard = self.keyboards.get(identifier)
        return keyboard.stop(values.get("id")) if keyboard else {"active":False}
