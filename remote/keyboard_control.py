"""Leased keyboard input through the existing finite stick protocol; Python 3.8."""
import json
import math
import sys
import threading
import time

LIMITS = {'forward':.264,'left':.402,'turn':.700}
LEASE_SECONDS = .6


def axes(value):
    result = {}
    for name in ('forward', 'left', 'turn'):
        v = value.get(name, 0)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > LIMITS[name]:
            raise ValueError('前后输入范围±0.264，横移±0.402，转向±0.700')
        result[name] = float(v)
    return result


class Lease:
    def __init__(self, clock=time.monotonic, wall=time.time):
        self.clock, self.wall = clock, wall
        self.seq, self.until, self.closed = -1, clock()+1.5, False
        self.value = axes({})
        self.lock = threading.Lock()

    def update(self, message):
        with self.lock:
            seq = message.get('seq')
            if self.closed or not isinstance(seq, int) or isinstance(seq, bool) or seq <= self.seq:
                return False
            if message.get('stop') is True:
                self.closed = True
                self.value = axes({})
                self.seq = seq
                return True
            deadline = message.get('expires_at')
            if not isinstance(deadline, (int, float)) or not math.isfinite(deadline) or not 0 < deadline-self.wall() <= .8:
                return False
            value = axes(message.get('axes', {}))
            self.value, self.seq = value, seq
            self.until = self.clock()+min(LEASE_SECONDS, deadline-self.wall())
            return True

    def read(self):
        with self.lock:
            if self.closed or self.clock() >= self.until:
                raise RuntimeError('键盘输入已停止')
            return dict(self.value)


class Pump:
    def __init__(self, bridge, lease, guard, clock=time.monotonic):
        self.bridge, self.lease, self.guard, self.clock = bridge, lease, guard, clock
        self.last_sent, self.last_value, self.pending = -100, axes({}), {}
        self.sent_motion = False

    def send(self, value):
        self.bridge.seq += 1
        self.bridge.send(dict(v=1,type='command',robot_ids=[self.bridge.robot_id],mission_id=self.bridge.mission,
                              seq=self.bridge.seq,kind='stick',stick=value,hold=.22,ttl_seconds=.4))
        self.pending[self.bridge.seq] = self.clock()
        self.last_sent, self.last_value = self.clock(), value
        self.sent_motion = self.sent_motion or any(value.values())

    def tick(self):
        self.guard()
        value = self.lease.read()
        for _ in range(16):
            reply = self.bridge.receive()
            if not reply:
                break
            if reply.get('mission_id') != self.bridge.mission:
                continue
            if reply.get('state') in ('rejected','aborted'):
                raise RuntimeError('摇杆代理拒绝输入：'+str(reply.get('reason')))
            if reply.get('state') in ('started','finished'):
                self.pending.pop(reply.get('seq'),None)
        if any(self.clock()-stamp > .65 for stamp in self.pending.values()):
            raise RuntimeError('摇杆输入未收到回执，已停止续发')
        moving = any(value.values())
        if value != self.last_value or moving and self.clock()-self.last_sent >= .12:
            self.send(value)

    def release(self):
        if self.sent_motion:
            # Only a finite neutral stick frame, never the agent's global stop
            # (that would also stop unrelated music).
            self.send(axes({}))


def emit(kind, **values):
    print(json.dumps(dict(type=kind,time=time.time(),**values),ensure_ascii=False),flush=True)


def main():
    import fcntl
    import tempfile
    from pathlib import Path
    import control_core as core
    from inventory import agent_config, controller_state
    from worker import Worker
    request = json.loads(sys.stdin.readline())
    config = (agent_config() or {}).get('config') or {}
    if not config.get('safety',{}).get('allow_stick'):
        raise RuntimeError('机器人尚未启用摇杆接口（allow_stick），未接管键盘')
    with open('/tmp/pi_panel_finite_task.lock','w') as lock, tempfile.TemporaryDirectory(prefix='pi_keyboard_') as directory:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        path = Path(directory)
        (path/'plan.json').write_text(json.dumps(dict(task_id=request['keyboard_id'],robot_id=request['robot_id'],agent_port=request['agent_port'],steps=[])))
        worker = Worker(directory)
        time.sleep(2)
        worker.guard()
        if controller_state().get('name') != 'running' or not core.pose_matches(worker.telemetry.snapshot().get('joints',(0,{}))[1],'stand'):
            raise RuntimeError('请先站稳并进入动作运行模式，再启用键盘')
        worker.bridge.sock.settimeout(.001)
        worker.bridge.mission = request['keyboard_id']
        lease = Lease()
        def receive():
            try:
                for line in sys.stdin:
                    lease.update(json.loads(line))
            finally:
                with lease.lock:
                    lease.closed = True
        threading.Thread(target=receive,daemon=True).start()
        def guard():
            worker.guard()
            if controller_state().get('name') != 'running':
                raise RuntimeError('已离开动作运行模式，键盘停止')
        pump = Pump(worker.bridge,lease,guard)
        emit('ready')
        try:
            while True:
                pump.tick()
                time.sleep(.025)
        finally:
            pump.release()
            time.sleep(.25)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        emit('stopped',reason=str(exc))
