"""Passive ROS/agent/BMS monitor. Never creates a publisher."""
import collections
import json
import math
import os
from pathlib import Path
import socket
import struct
import threading
import time
import xmlrpc.client
import yaml
import rospy
import rosgraph
from sensor_msgs.msg import Imu, JointState
from std_msgs.msg import Int32, UInt8, Float32
from rosgraph_msgs.msg import Log
from inventory import agent_config, controller_state, read_inventory, music_files, audio_status
from system_modes import capabilities
from transition_health import OutputHealth
from fault_ack import acknowledge

FSM = {0: "INIT", 1: "ERROR", 2: "CANDIDATE_DEFAULT", 3: "CANDIDATE_CUSTOM", 4: "CANDIDATE_REMOTE",
       5: "EXEC_DEFAULT", 6: "EXEC_CUSTOM", 7: "EXEC_REMOTE", 8: "PROTECTION_SHUTDOWN",
       9: "CANDIDATE_CALIBRATION", 10: "EXEC_CALIBRATING", 11: "EXEC_CALIBRATION_SUCCESSFULLY",
       12: "EXEC_CALIBRATION_FAILED", 13: "CANDIDATE_TEACHING", 14: "EXEC_TEACHING",
       15: "CANDIDATE_DEVELOP", 16: "EXEC_DEVELOP"}
data, logs = {}, collections.deque(maxlen=160)
lock = threading.Lock()


def store(key, value):
    with lock:
        data[key] = (time.monotonic(), value)


def bms():
    try:
        sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        sock.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER, struct.pack("=II", 0x302, 0x7ff))
        sock.settimeout(2)
        sock.bind(("",))
        while not rospy.is_shutdown():
            try:
                frame = sock.recv(72)
                cid, length, raw = struct.unpack("=IB3x8s", frame[:16])
                if length != 8:
                    continue
                store("bms", {"board_c": raw[4], "cell_c": raw[5], "source": "CAN 0x302",
                              "raw": raw.hex(), "battery": struct.unpack("<H", raw[6:8])[0]})
            except socket.timeout:
                pass
    except Exception as exc:
        store("bms_error", str(exc))


def graph():
    sampled_at = time.time()
    sampled_mono = time.monotonic()
    master = rosgraph.Master(rospy.get_name())
    pub, sub, _ = master.getSystemState()
    live, uncertain = [], []
    for topic, nodes in pub:
        if topic != "/joy_input":
            continue
        for node in nodes:
            try:
                code, _, pid = xmlrpc.client.ServerProxy(master.lookupNode(node)).getPid(rospy.get_name())
                if code != 1:
                    raise RuntimeError("node unavailable")
                live.append({"name": node, "pid": pid})
            except Exception:
                uncertain.append(node)
    names = [x["name"] for x in live]
    owner = "conflict" if len(names) > 1 else "gamepad" if names == ["/joy_node"] else (
        "agent" if len(names) == 1 and names[0].startswith("/fleet_robot_agent_") else "unknown")
    return {"live": live, "uncertain": uncertain, "owner": owner, "sample_time": sampled_at, "sample_mono": sampled_mono,
            "driver_present": any(t == "/joy_input" and "/humanoid_driver" in ns for t, ns in sub)}


def main():
    socket.setdefaulttimeout(1.0)
    rospy.init_node("pi_panel_readonly_monitor", anonymous=True, disable_signals=True)
    subscriptions = []
    for key, topic, cls in [("fsm", "/fsm_state", Int32), ("battery", "/battery_level", UInt8),
                            ("voltage", "/battery_voltage", Float32), ("current", "/battery_current", Float32),
                            ("legacy_temperature", "/battery_temperature", Float32)]:
        subscriptions.append(rospy.Subscriber(topic, cls, lambda msg, k=key: store(k, msg.data), queue_size=1))
    def imu(msg):
        q = msg.orientation
        norm = q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w
        store("tilt", None if abs(norm-1) > .1 else math.degrees(math.acos(max(-1, min(1, 1-2*(q.x*q.x+q.y*q.y))))))
    def joints(msg):
        store("joints", {n: [p, v] for n, p, v in zip(msg.name, msg.position, msg.velocity)})
    output_health=OutputHealth()
    def output(msg):
        with lock:
            output_health.observe(list(msg.name),list(msg.position),time.monotonic())
    subscriptions.append(rospy.Subscriber('/sim2real_master_node/mtr_output',JointState,output,queue_size=1))
    log_counter = [0]
    last_log = [None, 0]
    def log(msg):
        if msg.name in ("/sim2real_master_node", "/humanoid_driver") and (msg.level >= 4 or any(x in msg.msg.lower() for x in ("switch to", "completed", "protection", "finished", "hello action", "switched back to", "executing upperbody"))):
            now = time.monotonic()
            if msg.msg == last_log[0] and now - last_log[1] < 60:
                return
            last_log[:] = [msg.msg, now]
            with lock:
                log_counter[0] += 1
                logs.append({"id": log_counter[0], "time": time.time(), "level": "error" if msg.level >= 8 else "warn" if msg.level >= 4 else "info", "text": msg.msg})
    subscriptions += [rospy.Subscriber("/imu/data", Imu, imu, queue_size=1),
                      rospy.Subscriber("/error_joint_states", JointState, joints, queue_size=1),
                      rospy.Subscriber("/rosout_agg", Log, log, queue_size=200)]
    threading.Thread(target=bms, daemon=True).start()
    agent = agent_config()
    try:
        inventory = read_inventory()
    except (OSError, ValueError, TypeError, yaml.YAMLError) as exc:
        inventory = {"actions": [], "binding_error": str(exc)}
    if inventory.get("binding_error"):
        with lock:
            log_counter[0] += 1
            logs.append({"id": log_counter[0], "time": time.time(), "level": "warn",
                         "text": "动作库存配置待核对：" + inventory["binding_error"]})
    metadata = {"type": "metadata", "machine_id": Path("/etc/machine-id").read_text().strip(),
                "inventory": inventory, "agent": {k: v for k, v in (agent or {}).items() if k != "config"},
                "robot_id": ((agent or {}).get("config", {}).get("robot", {}) or {}).get("id"),
                "music": music_files((agent or {}).get("config")), "system_modes": capabilities(),
                "keyboard": {"enabled": bool(((agent or {}).get("config") or {}).get("safety", {}).get("allow_stick", False))}}
    print(json.dumps(metadata, ensure_ascii=False), flush=True)
    tick, cached_graph, ctrl, audio, gamepad = 0, {}, {}, {}, {}
    while not rospy.is_shutdown():
        started = time.monotonic()
        if tick % 3 == 0:
            try:
                cached_graph = graph()
            except Exception as exc:
                cached_graph = {"owner": "unknown", "error": str(exc), "live": []}
            device = rospy.get_param('/joy_node/dev', '/dev/input/js0')
            gamepad = {'device': device, 'device_present': Path(device).exists()}
        ctrl = controller_state()
        fault=ctrl.get('fault')
        with lock:
            recovered=output_health.recovered(fault,data,time.monotonic(),time.time())
        if recovered and controller_state().get('raw_fault')==fault:
            acknowledge(fault,note='verified_policy_transition_output')
            ctrl=controller_state()
            with lock:
                log_counter[0]+=1
                logs.append({'id':log_counter[0],'time':time.time(),'level':'info','text':'策略切换报错后，已核对连续22关节输出与实时反馈恢复；保留原厂日志。'})
        audio = audio_status()
        with lock:
            sampled = time.monotonic()
            snapshot = {k: {"value": v, "age": round(sampled-t, 3)} for k, (t, v) in data.items()}
            recent_logs = list(logs)
        fsm = snapshot.get("fsm", {}).get("value")
        if fsm != 5:
            ctrl = {"name": {8:'protected',0:'initial',14:'teaching',13:'teaching_candidate'}.get(fsm,'other'), "source": "fsm", "stamp": time.time()}
        knees = snapshot.get("joints", {}).get("value", {})
        pose = "unknown"
        if all(k in knees for k in ("L_calf", "R_calf")):
            a = [abs(knees[k][0]) for k in ("L_calf", "R_calf")]
            if any(abs(knees[k][1]) > .15 for k in ("L_calf", "R_calf")):
                pose = "transition"
            else:
                pose = "stand" if max(a) <= 1 else "crouch" if min(a) >= 1.5 else "unknown"
        print(json.dumps({"type": "status", "time": time.time(), "fsm": fsm,
                          "fsm_name": FSM.get(fsm, "UNKNOWN"), "telemetry": snapshot,
                          "control": cached_graph, "controller": ctrl, "pose": pose,
                          "agent_alive": bool(agent and Path("/proc/%s" % agent["pid"]).exists()),
                          "audio": audio, "gamepad": gamepad,
                          "logs": recent_logs}, ensure_ascii=False, allow_nan=False), flush=True)
        tick += 1
        time.sleep(max(.05, 1.0-(time.monotonic()-started)))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"type": "error", "message": str(exc)}, ensure_ascii=False), flush=True)
        raise
