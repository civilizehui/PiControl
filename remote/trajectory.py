"""The inspected hello loop: finite duration, native recovery, feedback check."""
import math
import time
from inventory import controller_state

ARMS = tuple(side+joint for side in ("L_", "R_") for joint in ("shoulder", "arm_1", "arm_2", "wrist"))


def arm_sample(telemetry):
    sample = telemetry.snapshot().get("joints")
    joints = sample[1] if sample and 0 <= time.monotonic()-sample[0] < 1 else {}
    if any(k not in joints or len(joints[k]) != 2 or not all(math.isfinite(v) for v in joints[k]) for k in ARMS):
        raise RuntimeError("手臂关节反馈缺失或过期")
    return {k:joints[k] for k in ARMS}


def recovered(sample, anchor):
    return all(abs(sample[k][0]-anchor[k][0]) < .05 and abs(sample[k][1]) < .2 for k in ARMS)


def wait_recovery(worker, logged):
    stable, anchor = None, None
    deadline = time.monotonic()+7
    while time.monotonic() < deadline:
        worker.guard(ignore_cancel=True)
        sample = arm_sample(worker.telemetry)
        if logged():
            if anchor is None or not recovered(sample, anchor):
                anchor, stable = sample, None
            if recovered(sample, anchor):
                stable = stable or time.monotonic()
                if time.monotonic()-stable >= .7:
                    return sample
        time.sleep(.05)
    raise RuntimeError("招手恢复未取得原厂处理日志及稳定手臂反馈，不执行后续动作")


def wave(worker, step, event):
    from control_core import pose_matches
    if controller_state().get("name") not in ("standby", "running"):
        raise RuntimeError("招手需要先站立并确认待机状态，不进入策略运行模式")
    if not pose_matches(worker.telemetry.snapshot().get("joints", (0, {}))[1], "stand"):
        raise RuntimeError("招手前未确认稳定站姿")
    baseline = arm_sample(worker.telemetry)
    if any(abs(v[1]) >= .2 for v in baseline.values()):
        raise RuntimeError("手臂仍在运动，未触发招手")
    duration = float(step.get("duration", 5))
    if not 3 <= duration <= 30:
        raise ValueError("招手持续时间范围为3–30秒")
    worker.pending_motion = True
    since = worker.bridge.trigger(worker.telemetry, kind="action", action="hello")
    # A second press could start a missed first press. Never send recovery until
    # actual arm movement has established that this loop is active.
    worker.wait(lambda:worker.telemetry.log_after(since, "DefaultControllerNode hello action starting") is not None and
                any(abs(v[0]-baseline[k][0]) > .15 for k,v in arm_sample(worker.telemetry).items()), 4)
    event("trajectory_motion_observed", index=worker.index, action="hello")
    start = time.monotonic()
    try:
        worker.wait(lambda:time.monotonic()-start >= duration, duration+2)
    finally:
        # Cancellation still permits this already planned native loop termination;
        # changed FSM, lost input ownership or bad telemetry prevents any input.
        worker.guard(ignore_cancel=True)
        since = worker.bridge.trigger(worker.telemetry, kind="action", action="hello")
        event("trajectory_recovery_requested", index=worker.index, action="hello")
        sample = wait_recovery(worker, lambda:worker.telemetry.log_after(since, "Switched back to all-body walk policy:") is not None)
        worker.pending_motion = False
        event("trajectory_recovered", index=worker.index, action="hello", duration=duration, arms=sample)


def reconcile(directory):
    """Read-only recovery of a completed worker whose loop verdict was unknown."""
    import fcntl
    import json
    from pathlib import Path
    from inventory import TailReader
    from worker import Worker
    path = Path(directory).resolve()
    if path.parent != Path("/tmp/pi_control_panel_jobs"):
        raise ValueError("任务目录无效")
    events = []
    for line in (path/"events.jsonl").read_text().splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    if not events or events[-1].get("event") != "task_motion_pending":
        raise RuntimeError("任务不是待核对的循环动作")
    since = max(e["time"] for e in events if e.get("event") == "input_sent" and e.get("action") == "hello")
    with open("/tmp/pi_panel_finite_task.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        worker = Worker(directory)
        time.sleep(2)
        started, stopped = None, None
        for line in TailReader(Path.home()/".ros/log/latest/rosout.log").lines():
            try:
                stamp = float(line.split()[0])
            except (IndexError, ValueError):
                continue
            if "DefaultControllerNode hello action starting" in line:
                started = stamp
            if "Switched back to all-body walk policy:" in line:
                stopped = stamp
        if stopped is None or stopped < since or started is None or stopped < started:
            raise RuntimeError("原厂日志尚未确认最后一次招手已停止，不解除任务锁定")
        arms = wait_recovery(worker, lambda:True)
        return {"confirmed_stopped":True, "native_stop_time":stopped, "arms":arms,
                "note":"只核对已结束状态，不继续原任务、不发送动作"}
