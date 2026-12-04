"""Refresh real telemetry and acknowledge historical errors without issuing motion."""
import fcntl
import json
import math
from pathlib import Path
import time
from inventory import controller_state, TailReader
from fault_ack import acknowledge

JOB_ROOT = Path('/tmp/pi_control_panel_jobs')

OUTPUT_NAMES = set('l_hip_pitch_joint l_hip_roll_joint l_thigh_joint l_calf_joint l_ankle_pitch_joint l_ankle_roll_joint r_hip_pitch_joint r_hip_roll_joint r_thigh_joint r_calf_joint r_ankle_pitch_joint r_ankle_roll_joint l_shoulder_pitch_joint l_shoulder_roll_joint l_upper_arm_joint l_elbow_joint r_shoulder_pitch_joint r_shoulder_roll_joint r_upper_arm_joint r_elbow_joint head_yaw_joint head_pitch_joint'.split())

def output_valid(sample, now):
    if not sample or not 0 <= now-sample[0] < .5:return False
    names,positions=sample[1]
    return len(names)==len(positions)==22 and set(names)==OUTPUT_NAMES and all(math.isfinite(x) for x in positions)

def check_task(directory, lines):
    path=Path(directory).resolve()
    if path.parent != JOB_ROOT:raise ValueError('任务目录无效')
    events=[]
    for line in (path/'events.jsonl').read_text().splitlines():
        try:events.append(json.loads(line))
        except ValueError:pass
    if not events:raise ValueError('没有原任务记录，无法核对结束')
    if events[-1].get('event') in ('task_completed','task_failed','task_cancelled','task_input_sent'):
        return {'directory':str(path),'confirmed_stopped':True}
    if events[-1].get('event')!='task_motion_pending':raise ValueError('任务尚未取得终止记录，不能解除占用')
    sent=[e['time'] for e in events if e.get('event')=='input_sent' and e.get('action')=='hello']
    if not sent:raise ValueError('待核对任务不是已知招手循环')
    started=stopped=None
    for line in lines:
        try:stamp=float(line.split()[0])
        except (ValueError,IndexError):continue
        if 'DefaultControllerNode hello action starting' in line:started=stamp
        if 'Switched back to all-body walk policy:' in line:stopped=stamp
    if started is None or stopped is None or stopped < max(started,max(sent)):
        raise ValueError('没有原厂招手结束日志，不能解除循环占用')
    return {'directory':str(path),'confirmed_stopped':True,'native_stop_time':stopped}

def execute(request):
    import rospy
    from sensor_msgs.msg import JointState
    import control_core as core
    from worker import PanelTelemetry
    with open('/tmp/pi_panel_finite_task.lock','w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        telemetry=PanelTelemetry()
        subscriber=rospy.Subscriber('/sim2real_master_node/mtr_output',JointState,
            lambda msg:telemetry.store('output',(list(msg.name),list(msg.position))),queue_size=1)
        initial=controller_state().get('raw_fault')
        deadline=time.monotonic()+10;stable=None;anchor=None;reason='等待读取实时状态'
        while time.monotonic()<deadline:
            now=time.monotonic();snap=telemetry.snapshot();controller=controller_state()
            if controller.get('raw_fault')!=initial:raise RuntimeError('核对期间出现新的运控错误，保留锁定')
            # A low battery remains an independent motion interlock. Reading
            # state and acknowledging an ended task does not authorize motion.
            blockers=core.motion_blockers(snap,now,min_battery=0)
            joints=snap.get('joints',(0,{}))[1]
            if not output_valid(snap.get('output'),now):blockers.append('22关节输出缺失、过期或维数异常')
            if controller.get('name') not in ('running','standby','crouch'):blockers.append('运控尚未返回站立、运行或蹲姿保持状态')
            if not snap.get('input_neutral') or not 0<=now-snap['input_neutral'][0]<1 or not snap['input_neutral'][1]:blockers.append('控制输入未回中')
            if len(joints)!=22 or any(len(v)!=2 or not all(math.isfinite(x) for x in v) or abs(v[1])>.35 for v in joints.values()):blockers.append('关节尚未稳定')
            if not (core.pose_matches(joints,'stand') or core.pose_matches(joints,'crouch')):blockers.append('站姿或蹲姿尚未确认')
            if blockers:stable=None;anchor=None;reason='；'.join(blockers)
            else:
                if anchor is None or any(abs(joints[k][0]-anchor[k][0])>.08 for k in joints):
                    anchor=joints;stable=now
                if now-stable>=3:
                    lines=TailReader(Path.home()/'.ros/log/latest/rosout.log').lines()
                    checked=[check_task(d,lines) for d in request.get('directories',[])]
                    # Re-read after task checks; a newer fault must never be acknowledged.
                    if controller_state().get('raw_fault')!=initial:raise RuntimeError('出现新的运控错误，保留锁定')
                    acknowledge(initial)
                    return {'refreshed':True,'unlocked':True,'acknowledged_fault':initial,
                            'tasks':checked,'output_joints':22,'stable_seconds':3,
                            'note':'已核对状态并解除历史锁定；原任务不继续，新错误会重新锁定，原厂故障并未因此修复'}
                reason='正在连续核对关节稳定状态'
            time.sleep(.1)
        raise RuntimeError('未解除锁定：'+reason)
