"""Leased head-only position stream. ROS imports occur only on explicit start."""
import json
import math
import sys
import threading
import time

LIMITS = (80.0, 45.0)  # local Pi Plus URDF: yaw ±1.43 rad, pitch -1.23..1.01
SPEED = 8.0
ACCELERATION = 32.0


def angles(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError('头部目标需要左右和俯仰两个角度')
    if any(type(v) not in (int, float) or not math.isfinite(v) or abs(v) > bound
           for v, bound in zip(value, LIMITS)):
        raise ValueError('头部范围：左右±80°，俯仰±45°')
    return list(map(float, value))


class Motion:
    def __init__(self, actual, now):
        self.position = angles(actual)
        self.target = list(self.position)
        self.velocity = [0.0, 0.0]
        self.last = now

    def step(self, target, now):
        target = angles(target)
        dt = min(.03, max(0.0, now-self.last))
        self.last = now
        for i in range(2):
            delta = target[i]-self.position[i]
            speed = math.copysign(min(SPEED, math.sqrt(2*ACCELERATION*abs(delta))), delta) if delta else 0
            self.velocity[i] += max(-ACCELERATION*dt, min(ACCELERATION*dt, speed-self.velocity[i]))
            step = self.velocity[i]*dt
            if abs(step) >= abs(delta) and step*delta >= 0:
                self.position[i], self.velocity[i] = target[i], 0.0
            else:
                self.position[i] = max(-LIMITS[i], min(LIMITS[i], self.position[i]+step))
        return list(self.position)


class Lease:
    def __init__(self, actual, clock=time.monotonic, wall=time.time):
        self.clock, self.wall = clock, wall
        self.target, self.seq, self.closed = angles(actual), -1, False
        self.until = clock()+1.5
        self.lock = threading.Lock()

    def update(self, message):
        if not isinstance(message, dict): raise ValueError('头部输入格式无效')
        with self.lock:
            seq = message.get('seq')
            if self.closed or type(seq) is not int or seq <= self.seq: return False
            if message.get('stop') is True:
                self.closed = True
                return True
            expiry = message.get('expires_at')
            if type(expiry) not in (int, float) or not math.isfinite(expiry) or not 0 < expiry-self.wall() <= .8:
                return False
            self.target = angles(message.get('angles'))
            self.seq, self.until = seq, self.clock()+min(.6, expiry-self.wall())
            return True

    def read(self):
        with self.lock:
            if self.closed or self.clock() >= self.until: raise RuntimeError('头部控制已停止')
            return list(self.target)


def emit(kind, **values):
    print(json.dumps(dict(type=kind, time=time.time(), **values), ensure_ascii=False), flush=True)


def main():
    import fcntl
    import socket
    import rospy
    import rosgraph
    import control_core as core
    from worker import PanelTelemetry
    from inventory import controller_state
    from sensor_msgs.msg import JointState
    socket.setdefaulttimeout(.3)
    request = json.loads(sys.stdin.readline(4096))
    telemetry = PanelTelemetry()
    master = rosgraph.Master(rospy.get_name())

    def graph_guard():
        pubs, subs, _ = master.getSystemState()
        publishers = dict(pubs)
        # ROS can retain an exited joy_node registration after input switches.
        # Match the panel's existing live-PID ownership check, not stale names.
        owners = [node['name'] for node in core.live_input_graph()['live']]
        if len(owners) != 1 or not owners[0].startswith('/fleet_robot_agent_'):
            raise RuntimeError('程序失去独占输入来源，头部控制已停止')
        for topic in ('/pi_plus_absolute', '/pi_plus_relative'):
            if any(n != rospy.get_name() for n in publishers.get(topic, [])):
                raise RuntimeError('其他程序正在控制头部，请先停止该程序')
        if '/sim2real_master_node' not in dict(subs).get('/pi_plus_absolute', []):
            raise RuntimeError('机器人没有可用的头部位置接口')
        controller = controller_state()
        if controller.get('fault') or controller.get('name') not in ('standby','running'):
            raise RuntimeError('请先站稳，结束当前动作后再控制头部')

    def feedback():
        now = time.monotonic()
        snap = telemetry.snapshot()
        reasons = core.motion_blockers(snap, now)
        if reasons: raise RuntimeError('；'.join(reasons))
        joints = snap['joints'][1]
        if now-snap['joints'][0] > .2 or snap['imu'][1] > 20:
            raise RuntimeError('姿态或头部反馈不可用')
        if not core.pose_matches(joints, 'stand'):
            raise RuntimeError('请先站稳，头部控制已停止')
        names = ('Head_Yaw','Head_Pitch')
        if any(n not in joints or len(joints[n]) != 2 or not all(math.isfinite(v) for v in joints[n]) for n in names):
            raise RuntimeError('缺少两个头部电机的有效反馈')
        if any(abs(v[1]) > .4 for n,v in joints.items() if n.startswith(('L_','R_'))):
            raise RuntimeError('身体正在运动，头部控制已停止')
        return [math.degrees(joints[n][0]) for n in names]

    with open('/tmp/pi_panel_head.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deadline = time.monotonic()+3
        while True:
            try: actual = angles(feedback()); break
            except RuntimeError:
                if time.monotonic() >= deadline: raise
                time.sleep(.05)
        graph_guard()
        pub = rospy.Publisher('/pi_plus_absolute', JointState, queue_size=1)
        lease, motion = Lease(actual), Motion(actual, time.monotonic())
        def receive():
            try:
                while True:
                    line = sys.stdin.readline(4096)
                    if not line or len(line) >= 4096: break
                    lease.update(json.loads(line))
            finally:
                with lease.lock: lease.closed = True
        threading.Thread(target=receive, daemon=True).start()
        emit('ready', id=request.get('id'), angles=actual, limits=LIMITS, speed=SPEED)
        checked, reported = 0.0, 0.0
        try:
            while not rospy.is_shutdown():
                now = time.monotonic()
                lease.read()
                if now-checked >= .5:
                    graph_guard(); checked = time.monotonic()
                # Graph lookup can wait on another ROS node. Recheck the lease
                # and feedback after it, before publishing any position.
                target, actual = lease.read(), feedback()
                if any(abs(a) > bound+2 for a,bound in zip(actual,LIMITS)):
                    raise RuntimeError('头部反馈超出控制范围，请用手柄核对位置')
                if max(abs(a-b) for a,b in zip(actual,motion.position)) > 8:
                    raise RuntimeError('头部未跟随目标或受到外力，控制已停止')
                position = motion.step(target, time.monotonic())
                msg = JointState()
                msg.header.stamp = rospy.Time.now(); msg.header.frame_id = 'head_joints'
                msg.name = ['head_yaw_joint','head_pitch_joint']
                msg.position = [math.radians(v) for v in position]
                pub.publish(msg)
                if now-reported >= .2:
                    emit('position', angles=actual, command=position); reported = now
                time.sleep(.02)
        finally:
            pub.unregister()  # no return-to-centre or queued motion on stop


if __name__ == '__main__':
    try: main()
    except Exception as exc: emit('stopped', reason=str(exc))
