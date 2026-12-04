"""Finite robot-side sequence, using the existing input agent; Python 3.8."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import struct
import sys
import threading
import time
import uuid
import rospy
from sensor_msgs.msg import Joy
import control_core as core
from inventory import read_inventory, controller_state


def event(event_name, **values):
    print(json.dumps(dict(event=event_name, time=time.time(), mono=time.monotonic(), **values),
                     ensure_ascii=False), flush=True)


class PanelTelemetry(core.Telemetry):
    def __init__(self):
        super().__init__()
        self.subs.append(rospy.Subscriber("/joy_input", Joy, self.joy, queue_size=1))
        threading.Thread(target=self.read_bms, daemon=True).start()

    def store(self, field, value):
        # The old and corrected ROS temperature layouts differ. Use passive CAN
        # for the motion guard, rather than guessing a layout on a different robot.
        if field != "temperature":
            super().store(field, value)

    def read_bms(self):
        try:
            sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
            sock.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER, struct.pack("=II", 0x302, 0x7ff))
            sock.settimeout(2)
            sock.bind(("",))
            while not rospy.is_shutdown():
                try:
                    frame = sock.recv(72)
                    _, length, raw = struct.unpack("=IB3x8s", frame[:16])
                    if length == 8:
                        # Preserve the tested core guard's input contract.
                        core.Telemetry.store(self, "temperature", (raw[4] + 256*raw[5])/100)
                except socket.timeout:
                    pass
        except Exception as exc:
            event("bms_unavailable", reason=str(exc))

    def joy(self, msg):
        axes, buttons = list(msg.axes), list(msg.buttons)
        neutral = len(axes) >= 8 and all(abs(x) < .01 for i, x in enumerate(axes) if i not in (2, 5))
        neutral = neutral and axes[2] > .99 and axes[5] > .99 and not any(buttons)
        self.store("input_neutral", neutral)

    def log_after(self, since, contains):
        with self.lock:
            return next((t for t, msg in self.logs if t >= since and contains in msg), None)


class PanelBridge(core.Bridge):
    def trigger(self, telemetry, kind="combo", hold=.30, **values):
        """Started is addressed directly; finished in old agents may go to a monitor.

        Verify the actual released input instead of relying on that misroutable ack.
        Physical completion is checked separately by the worker.
        """
        self.seq += 1
        sent = time.monotonic()
        message = dict(v=1, type="command", robot_ids=[self.robot_id], mission_id=self.mission,
                       seq=self.seq, kind=kind, hold=hold, ttl_seconds=2.0, **values)
        self.send(message)
        event("input_sent", seq=self.seq, kind=kind, combo=values.get("combo"), action=values.get("action"))
        started = False
        deadline = sent + 4
        while time.monotonic() < deadline:
            msg = self.receive()
            if msg and msg.get("mission_id") == self.mission and msg.get("seq") == self.seq:
                if msg.get("state") in ("rejected", "aborted", "duplicated"):
                    raise RuntimeError("输入代理拒绝命令:" + str(msg.get("reason")))
                if msg.get("state") in ("started", "finished"):
                    started = True
            sample = telemetry.snapshot().get("input_neutral")
            if started and time.monotonic() >= sent+.45 and sample and sample[0] >= sent+.35 and sample[1]:
                event("input_released", seq=self.seq)
                return sent
        raise RuntimeError("未确认输入短按和释放；不重试运动指令")


class Worker:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.plan = json.loads((self.directory / "plan.json").read_text())
        self.bridge = PanelBridge(self.plan["robot_id"], port=int(self.plan.get("agent_port", 48900)))
        self.bridge.mission = self.plan["task_id"]
        self.telemetry = PanelTelemetry()
        self.last_graph = 0
        self.started = time.monotonic()
        self.index = -1
        self.agent_log = Path.home() / "fleet_agent/autostart.log"
        self.agent_offset = self.agent_log.stat().st_size if self.agent_log.exists() else 0
        self.unverified = False
        self.pending_motion = False

    def cancelled(self):
        return (self.directory / "cancel").exists()

    def guard(self, ignore_cancel=False):
        if not ignore_cancel and self.cancelled():
            raise RuntimeError("队列已停止；当前整机动作由原厂控制器处理")
        fault=controller_state().get("fault")
        deadline=time.monotonic()+6.5
        while fault and fault.get('switch_candidate') and time.monotonic()<deadline:
            # Pause sequence progress while the passive monitor checks recovery.
            # Do not resend the action or weaken telemetry/cancel checks.
            if not ignore_cancel and self.cancelled():raise RuntimeError('队列已停止')
            reasons=core.motion_blockers(self.telemetry.snapshot(),time.monotonic())
            if reasons:raise RuntimeError('；'.join(reasons))
            time.sleep(.1)
            fault=controller_state().get('fault')
        if fault:
            raise RuntimeError("运控输出恢复未通过核对，已停止后续；请查看机器人状态与日志")
        blockers = core.motion_blockers(self.telemetry.snapshot(), time.monotonic())
        if blockers:
            raise RuntimeError("；".join(blockers))
        now = time.monotonic()
        if now-self.last_graph > 1:
            graph = core.live_input_graph()
            names = [n["name"] for n in graph["live"]]
            if len(names) != 1 or not names[0].startswith("/fleet_robot_agent_"):
                raise RuntimeError("程序失去独占输入来源，停止后续步骤")
            self.last_graph = now
            if self.agent_log.exists():
                with self.agent_log.open("rb") as handle:
                    handle.seek(self.agent_offset)
                    raw = handle.read(256*1024)
                    self.agent_offset = handle.tell()
                for line in raw.decode("utf-8", "replace").splitlines():
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if record.get("event") == "command_started" and record.get("kind") in ("action", "combo", "stick") and record.get("mission_id") != self.plan["task_id"]:
                        raise RuntimeError("检测到另一控制客户端的运动指令，停止后续步骤")

    def wait(self, predicate, timeout):
        deadline = time.monotonic()+timeout
        while time.monotonic() < deadline:
            self.guard()
            if predicate():
                return
            time.sleep(.05)
        raise RuntimeError("等待动作完成超时；不执行下一步")

    def pose(self, pose, since):
        stable = [None]
        def check():
            snap = self.telemetry.snapshot()
            valid = core.pose_matches(snap["joints"][1], pose)
            valid = valid and (pose != "stand" or self.telemetry.new_stand_event(since) is not None)
            if valid:
                stable[0] = stable[0] or time.monotonic()
                return time.monotonic()-stable[0] >= .5
            stable[0] = None
            return False
        self.wait(check, 20)
        event("pose_confirmed", index=self.index, pose=pose,
              knees={k: self.telemetry.snapshot()["joints"][1][k] for k in core.KNEES})

    def ready(self):
        state = controller_state().get("name")
        if state == "running":
            return
        snap = self.telemetry.snapshot()
        if state != "standby" or not core.pose_matches(snap["joints"][1], "stand"):
            raise RuntimeError("请先站立并确认待机状态，再执行策略动作")
        since = self.bridge.trigger(self.telemetry, combo="LT+RT+LB")
        self.wait(lambda: self.telemetry.log_after(since, "sim2real switch to running state") is not None, 5)

    def execute(self, step):
        self.guard()
        kind = step["kind"]
        if kind == "wait":
            start = time.monotonic()
            self.wait(lambda: time.monotonic()-start >= step["seconds"], step["seconds"]+2)
            event("wait_complete", index=self.index, elapsed=time.monotonic()-start)
        elif kind in ("stand", "crouch"):
            desired = kind
            snap = self.telemetry.snapshot()
            if core.pose_matches(snap["joints"][1], desired):
                event("step_already_satisfied", index=self.index, pose=desired)
                return
            if kind == "stand" and not core.pose_matches(snap["joints"][1], "crouch"):
                raise RuntimeError("站立前没有确认初始蹲姿")
            since = self.bridge.trigger(self.telemetry, combo=core.STAND if kind == "stand" else core.CROUCH)
            self.pose(kind, since)
        elif kind == "ready":
            self.ready()
        elif kind == "action":
            actions = {a["id"]: a for a in read_inventory()["actions"]}
            action = actions.get(step["action"])
            if not action or not action["bound"] or action["missing"]:
                raise RuntimeError("动作不存在、未绑定、文件缺失或没有确认的串联完成入口")
            from policy_readiness import action_blocker
            reason=action_blocker(action,controller_state())
            if reason:raise RuntimeError(reason)
            if action.get("loop") and not action.get("completion"):
                raise RuntimeError("此循环动作尚无核对过的结束方式，未触发")
            if action["kind"] == "trajectory" and action.get("completion") == "hello_recover_v1":
                from trajectory import wave
                wave(self, step, event)
                return
            if action["kind"] == "trajectory" and len(self.plan["steps"]) != 1:
                raise RuntimeError("该轨迹没有确认的完成反馈，只支持单独发送")
            if action["kind"] == "trajectory":
                if controller_state().get("name") != "standby":
                    raise RuntimeError("轨迹动作需要先站立并进入待机状态")
            else:
                self.ready()
            # Readiness can change while entering RUNNING (for example, a native
            # respawn). Recheck at the actual policy trigger, not only at entry.
            self.guard()
            reason=action_blocker(action,controller_state())
            if reason:raise RuntimeError(reason)
            since = self.bridge.trigger(self.telemetry, kind="action", action=step["action"])
            if action["kind"] == "trajectory":
                self.unverified = True
                event("unverified_action_sent", index=self.index, action=step["action"])
                return
            self.wait(lambda: self.telemetry.log_after(since, "POST_POLICY_CHANGE trajectory finished, switch to RUNNING") is not None, step.get("timeout", 300))
            event("policy_completion_log", index=self.index, action=step["action"])
        else:
            raise ValueError("未知步骤")

    def run(self):
        with open("/tmp/pi_panel_finite_task.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            time.sleep(2)
            event("task_started", task_id=self.plan["task_id"])
            while True:
                with (self.directory / "queue.lock").open("w") as queue_lock:
                    fcntl.flock(queue_lock, fcntl.LOCK_EX)
                    self.plan = json.loads((self.directory / "plan.json").read_text())
                    self.index += 1
                    if self.index >= len(self.plan["steps"]):
                        break
                    state = {"index": self.index, "state": "running"}
                    (self.directory / "state.json").write_text(json.dumps(state))
                step = self.plan["steps"][self.index]
                event("step_started", index=self.index, step=step)
                self.execute(step)
                event("step_completed", index=self.index, step_id=step["id"])
            event("task_input_sent" if self.unverified else "task_completed", task_id=self.plan["task_id"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True)
    args = parser.parse_args()
    worker = Worker(args.directory)
    signal.signal(signal.SIGTERM, lambda *_: (worker.directory / "cancel").touch())
    try:
        worker.run()
    except Exception as exc:
        event("task_motion_pending" if worker.pending_motion else "task_cancelled" if worker.cancelled() else "task_failed", reason=str(exc), index=worker.index)
        # Agent short inputs expire automatically. Do not send its global `stop`,
        # which would also stop unrelated music or another client's current input.
        sys.exit(1)


if __name__ == "__main__":
    main()
