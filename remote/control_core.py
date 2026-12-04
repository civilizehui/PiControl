#!/usr/bin/env python3
"""机器人本机运行的有限任务。默认预览，--execute 才调用现有代理。

通过 SSH 在机器人 ROS 环境执行，输出 JSONL。只复用现有代理，
不新建 Joy 发布者，不直接写电机，不自动重启运控。sequence 单次运行。
"""
import argparse
import collections
import fcntl
import json
import math
import os
import signal
import socket
import threading
import time
import uuid

STAND = "LT+RT+START"
CROUCH = "LT+RT+RB"
KNEES = ("L_calf", "R_calf")
FRESH = {"fsm": 1.0, "battery": 2.5, "voltage": 2.5,
         "temperature": 2.5, "imu": 1.0, "joints": 1.0}


def emit(event, **data):
    print(json.dumps(dict(event=event, wall=time.time(), mono=time.monotonic(),
                          **data), ensure_ascii=False), flush=True)


def decode_legacy_temperature(value):
    """仅用于已核对的旧 power_node：其错误地把两温度字节合并/100。"""
    if not math.isfinite(value):
        raise ValueError("温度数据非有限数值")
    packed = round(value * 100) & 0xffff
    return {"board_c": packed & 255, "cell_c": packed >> 8}


def motion_blockers(snapshot, now, min_battery=25, allowed_fsm=(5,)):
    blockers = []
    for field, age in FRESH.items():
        if field not in snapshot or not 0 <= now - snapshot[field][0] <= age:
            blockers.append("反馈缺失或过期:" + field)
    if blockers:
        return blockers
    if snapshot["fsm"][1] not in allowed_fsm:
        blockers.append("总状态不允许运动:" + str(snapshot["fsm"][1]))
    battery = snapshot["battery"][1]
    if not isinstance(battery, (int, float)) or not min_battery <= battery <= 100:
        blockers.append("电量未达到本次测试门槛:%s%%" % battery)
    voltage = snapshot["voltage"][1]
    if not math.isfinite(voltage) or voltage <= 0:
        blockers.append("电压反馈无效")
    try:
        temps = decode_legacy_temperature(snapshot["temperature"][1])
        if any(not 0 <= t <= 45 for t in temps.values()):
            blockers.append("电池温度超出本次测试范围:" + str(temps))
    except (TypeError, ValueError):
        blockers.append("温度反馈无效")
    tilt = snapshot["imu"][1]
    if not math.isfinite(tilt) or tilt > 40:
        blockers.append("机身倾斜过大或无效")
    joints = snapshot["joints"][1]
    if any(k not in joints for k in KNEES):
        blockers.append("膝关节反馈缺失")
    elif any(not all(math.isfinite(x) for x in joints[k]) for k in KNEES):
        blockers.append("膝关节反馈无效")
    return blockers


def pose_matches(joints, pose):
    """用双膝位置及速度确认；IMU 倾斜不能区分站姿与蹲姿。"""
    if any(k not in joints for k in KNEES):
        return False
    for knee in KNEES:
        position, velocity = joints[knee]
        if not math.isfinite(position) or not math.isfinite(velocity) or abs(velocity) > 0.15:
            return False
        if pose == "stand" and abs(position) > 1.0:
            return False
        if pose == "crouch" and abs(position) < 1.5:
            return False
    return pose in ("stand", "crouch")


class Bridge:
    def __init__(self, robot_id, address="127.0.0.1", port=48900):
        self.robot_id = robot_id
        self.target = (address, port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(0.1)
        self.mission = "panel-test-" + uuid.uuid4().hex
        self.seq = 0

    def send(self, message):
        self.sock.sendto(json.dumps(message).encode(), self.target)

    def receive(self):
        try:
            data, addr = self.sock.recvfrom(65535)
        except socket.timeout:
            return None
        if addr != self.target:
            return None
        msg = json.loads(data)
        return msg if msg.get("robot_id") == self.robot_id and msg.get("v") == 1 else None

    def ping(self):
        self.send({"v": 1, "type": "ping"})
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            msg = self.receive()
            if msg and msg.get("type") == "heartbeat":
                return msg
        raise RuntimeError("代理心跳超时或机器人身份不匹配")

    def command(self, kind, **data):
        self.seq += 1
        message = dict(v=1, type="command", robot_ids=[self.robot_id],
                       mission_id=self.mission, seq=self.seq, kind=kind,
                       ttl_seconds=2.0, hold=0.30, **data)
        self.send(message)  # 一次发送；不对运动命令盲目重试
        emit("command_sent", message=message)
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            msg = self.receive()
            if not msg or msg.get("mission_id") != self.mission or msg.get("seq") != self.seq:
                continue
            emit("agent_ack", message=msg)
            if msg.get("state") in ("rejected", "aborted", "duplicated"):
                raise RuntimeError("代理拒绝或终止命令:" + str(msg))
            if msg.get("state") == "finished":
                return msg
        raise RuntimeError("代理回执超时；不重试运动命令")


class Telemetry:
    def __init__(self):
        import rospy
        from sensor_msgs.msg import Imu, JointState
        from std_msgs.msg import Int32, UInt8, Float32
        from rosgraph_msgs.msg import Log
        self.rospy = rospy
        self.data = {}
        self.logs = collections.deque(maxlen=500)
        self.lock = threading.Lock()
        self.subs = []
        rospy.init_node("panel_finite_task", anonymous=True, disable_signals=True)
        for field, topic, cls in [("fsm", "/fsm_state", Int32),
                                  ("battery", "/battery_level", UInt8),
                                  ("voltage", "/battery_voltage", Float32),
                                  ("temperature", "/battery_temperature", Float32)]:
            self.subs.append(rospy.Subscriber(topic, cls,
                lambda m, f=field: self.store(f, m.data), queue_size=1))
        def imu(m):
            q = m.orientation
            norm = q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w
            tilt = float("nan") if abs(norm-1) > 0.1 else math.degrees(
                math.acos(max(-1, min(1, 1-2*(q.x*q.x+q.y*q.y)))))
            self.store("imu", tilt)
        def joints(m):
            self.store("joints", {n: (p, v) for n, p, v in zip(m.name, m.position, m.velocity)})
        def log(m):
            if m.name == "/sim2real_master_node":
                with self.lock:
                    self.logs.append((time.monotonic(), m.msg))
        self.subs += [rospy.Subscriber("/imu/data", Imu, imu, queue_size=1),
                      rospy.Subscriber("/error_joint_states", JointState, joints, queue_size=1),
                      rospy.Subscriber("/rosout_agg", Log, log, queue_size=200)]

    def store(self, field, value):
        with self.lock:
            self.data[field] = (time.monotonic(), value)

    def snapshot(self):
        with self.lock:
            return dict(self.data)

    def new_stand_event(self, since):
        with self.lock:
            return next((t for t, msg in self.logs if t >= since and
                         "STANDING trajectory finished, switch to STANDBY" in msg), None)


def live_input_graph():
    sampled_mono = time.monotonic()
    import rosgraph
    import xmlrpc.client
    master = rosgraph.Master("/panel_finite_task_graph")
    publishers, subscribers, _ = master.getSystemState()
    result = {"live": [], "stale_or_unreachable": [], "subscribers": []}
    for topic, nodes in publishers:
        if topic != "/joy_input":
            continue
        for node in nodes:
            try:
                code, _, pid = xmlrpc.client.ServerProxy(master.lookupNode(node)).getPid("/panel_finite_task_graph")
                if code != 1:
                    raise RuntimeError("invalid node response")
                result["live"].append({"name": node, "pid": pid})
            except Exception:
                result["stale_or_unreachable"].append(node)
    for topic, nodes in subscribers:
        if topic == "/joy_input":
            result["subscribers"] = nodes
    result["sample_time"] = time.time()
    result["sample_mono"] = sampled_mono
    return result


def verify_owner(bridge, owner):
    hb = bridge.ping()
    graph = live_input_graph()
    names = [n["name"] for n in graph["live"]]
    expected = len(names) == 1 and ((owner == "agent" and names[0].startswith("/fleet_robot_agent_"))
                                   or (owner == "gamepad" and names[0] == "/joy_node"))
    if hb["status"].get("joy_owner") != owner or not expected or "/humanoid_driver" not in graph["subscribers"]:
        raise RuntimeError("输入来源核实失败:" + str((hb, graph)))
    emit("owner_verified", owner=owner, heartbeat=hb, graph=graph)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["status", "owner-agent", "owner-gamepad", "default-mode", "stand", "crouch", "sequence"])
    parser.add_argument("--robot-id", required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--site-ready", action="store_true", help="现场已确认稳定蹲姿及停机条件")
    args = parser.parse_args()
    if not args.execute:
        emit("preview", robot_id=args.robot_id, command=args.command,
             steps=["stand", "wait_stand_feedback", "wait_monotonic_3s", "crouch", "wait_crouch_feedback"]
             if args.command == "sequence" else [args.command])
        return
    motion = args.command in ("default-mode", "stand", "crouch", "sequence")
    if motion and not args.site_ready:
        raise RuntimeError("本次运动需要现场准备确认")
    # 串行化本工具的本机任务；不代表现有代理已具备跨客户端控制权锁。
    lockfile = open("/tmp/pi_panel_finite_task.lock", "w")
    fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
    socket.setdefaulttimeout(1.0)
    bridge = Bridge(args.robot_id)
    telemetry = Telemetry()
    time.sleep(2.0)
    emit("initial", heartbeat=bridge.ping(), telemetry=telemetry.snapshot(), graph=live_input_graph())
    if args.command == "status":
        return
    if args.command.startswith("owner-"):
        owner = args.command.split("-", 1)[1]
        bridge.command("mode", mode=owner)
        time.sleep(0.5)
        verify_owner(bridge, owner)
        return
    verify_owner(bridge, "agent")

    def healthy(allowed=(5,)):
        blockers = motion_blockers(telemetry.snapshot(), time.monotonic(), allowed_fsm=allowed)
        if blockers:
            raise RuntimeError("；".join(blockers))

    def wait_pose(pose, since, timeout=15.0):
        deadline = time.monotonic() + timeout
        stable_since = None
        while time.monotonic() < deadline:
            healthy()
            snap = telemetry.snapshot()
            matches = pose_matches(snap["joints"][1], pose)
            if pose == "stand":
                matches = matches and telemetry.new_stand_event(since) is not None
            if matches:
                stable_since = stable_since or time.monotonic()
                if time.monotonic() - stable_since >= 0.5:
                    confirmed = time.monotonic()
                    emit("pose_confirmed", pose=pose, confirmed_mono=confirmed,
                         new_stand_log_mono=telemetry.new_stand_event(since), telemetry=snap)
                    return confirmed
            else:
                stable_since = None
            time.sleep(0.05)
        raise RuntimeError("姿态完成确认超时:" + pose)

    healthy((5, 8) if args.command == "default-mode" else (5,))
    if args.command == "default-mode":
        if not pose_matches(telemetry.snapshot()["joints"][1], "crouch"):
            raise RuntimeError("只有已确认蹲姿才允许本次恢复默认模式")
        bridge.command("combo", combo="CENTER")
        time.sleep(2.0)
        healthy()
        emit("default_mode_verified", telemetry=telemetry.snapshot())
        return

    started_standing = False
    crouch_sent = False
    try:
        if args.command in ("stand", "sequence"):
            if not pose_matches(telemetry.snapshot()["joints"][1], "crouch"):
                raise RuntimeError("初始双膝反馈不符合蹲姿；不发送站立")
            since = time.monotonic()
            bridge.command("combo", combo=STAND)
            confirmed = wait_pose("stand", since)
            started_standing = True
            if args.command == "stand":
                emit("task_success", command=args.command)
                return
            deadline = confirmed + 3.0
            emit("hold_started", seconds=3.0, deadline_mono=deadline)
            while time.monotonic() < deadline:
                healthy()
                time.sleep(min(0.02, max(0, deadline-time.monotonic())))
            emit("hold_finished", elapsed=time.monotonic()-confirmed)
        healthy()
        since = time.monotonic()
        crouch_sent = True
        bridge.command("combo", combo=CROUCH)
        wait_pose("crouch", since)
        emit("task_success", command=args.command)
    except BaseException:
        # 仅在确认站立、尚未发蹲下且反馈正常时，尽力收尾；保护/失联不盲目发动作。
        if args.command == "sequence" and started_standing and not crouch_sent:
            try:
                healthy()
                bridge.command("combo", combo=CROUCH)
                emit("cleanup_crouch_sent")
            except Exception as exc:
                emit("cleanup_unavailable", reason=str(exc))
        try:
            bridge.command("stop")  # 只清输入/队列；不是独立急停或动作取消。
        except Exception:
            pass
        raise


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        emit("task_failed", reason=str(exc))
        raise SystemExit(1)
