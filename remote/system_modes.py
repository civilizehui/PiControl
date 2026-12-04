"""Finite requests through the installed vendor FSM; never publishes /fsm_state."""
import hashlib
import time
from pathlib import Path

NODE = Path('/home/nvidia/sim2real_master-feature-master_and_slave/install/lib/sim2real_master/sim2real_master_node')
VERIFIED_SHA256 = '5a4064e488483f75f0880ad5d3c305ad44308541b159259cf0ee759a45f49a80'
TARGETS = {'default': 5, 'protect': 8, 'teach': 14, 'init': 0}
CANDIDATES = {0, 2, 3, 4, 9, 13, 15}
ACTIVE = {5, 6, 7, 14, 16}


def capabilities():
    digest = hashlib.sha256(NODE.read_bytes()).hexdigest() if NODE.is_file() else None
    return {'supported': digest == VERIFIED_SHA256, 'node_sha256': digest,
            'targets': list(TARGETS), 'method': 'vendor_joy_fsm',
            'note': '经本机二进制核对的状态机接口；切换必须有可靠支撑并逐次确认反馈'}


def next_request(current, target):
    """One edge only. Calibration/remote/develop are never confirmed."""
    if target not in TARGETS:
        raise ValueError('本版只提供 DEFAULT、PROTECT、TEACH 和 INIT')
    if current == TARGETS[target]:
        return None
    if current == 1 or current in (10, 11, 12) or current not in CANDIDATES | ACTIVE | {8}:
        raise RuntimeError('当前故障/标定状态不允许面板切换，请先排查现场')
    if target == 'default':
        return 'CENTER', 5
    if target == 'protect':
        if current not in ACTIVE:
            raise RuntimeError('候选/初始状态不支持直接进入保护，未发送输入')
        return 'LT+RT+B', 8
    if current in ACTIVE:
        return 'LT+RT+B', 8
    if current == 8:
        return 'LT+RT+B', 0
    if target == 'init':
        # Right from DEVELOP returns INIT; other candidates move left toward it.
        return ('LT+RT+DPR', 0) if current == 15 else ('LT+RT+DPL', {2:0,3:2,4:3,9:4,13:9}[current])
    # Enter TEACH via INIT -> DEVELOP candidate -> TEACH candidate, avoiding calibration confirmation.
    return {0:('LT+RT+DPL',15),15:('LT+RT+DPL',13),13:('LT+RT+A',14),
            2:('LT+RT+DPL',0),3:('LT+RT+DPL',2),4:('LT+RT+DPR',9),9:('LT+RT+DPR',13)}[current]


class Switcher:
    def __init__(self, telemetry, bridge, emit, guard, clock=time.monotonic, sleep=time.sleep):
        self.telemetry, self.bridge, self.emit, self.guard = telemetry, bridge, emit, guard
        self.clock, self.sleep = clock, sleep

    def current(self):
        self.guard()
        sample = self.telemetry.snapshot().get('fsm')
        if not sample or not 0 <= self.clock()-sample[0] <= 1:
            raise RuntimeError('状态机反馈缺失或过期')
        return sample[1]

    def run(self, target):
        transitions = []
        for _ in range(9):
            current = self.current()
            request = next_request(current, target)
            if request is None:
                return {'target': target, 'fsm': current, 'confirmed': True, 'transitions': transitions}
            combo, expected = request
            self.emit('fsm_input', before=current, expected=expected, combo=combo)
            self.bridge.trigger(self.telemetry, combo=combo, hold=.12)
            deadline, stable = self.clock()+7, None
            while self.clock() < deadline:
                observed = self.current()
                if observed not in (current, expected):
                    raise RuntimeError('模式切换出现意外状态 %s（期望 %s），已停止；不自动重发' % (observed, expected))
                if observed == expected:
                    stable = stable or self.clock()
                    if self.clock()-stable >= .65:
                        break
                else:
                    stable = None
                self.sleep(.05)
            else:
                raise RuntimeError('未确认模式切换至 %s；不自动重试或重启运控' % expected)
            transitions.append({'from':current,'to':expected,'combo':combo})
            self.emit('fsm_confirmed', before=current, fsm=expected)
        raise RuntimeError('模式切换步骤超限')


def execute(request):
    import fcntl
    import math
    import control_core as core
    from worker import PanelTelemetry, PanelBridge, event
    if not capabilities()['supported']:
        raise RuntimeError('当前运控版本尚未核对，不开放模式写入')
    if request.get('supported_site') is not True:
        raise ValueError('先确认机器人有可靠支撑且现场有人可急停')
    target = request['target']
    if target not in TARGETS:
        raise ValueError('不支持的目标模式')
    with open('/tmp/pi_panel_finite_task.lock','w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        telemetry = PanelTelemetry()
        bridge = PanelBridge(request['robot_id'],port=int(request.get('agent_port',48900)))
        time.sleep(1.5)
        last_graph = [0]
        def guard():
            sample = telemetry.snapshot()
            if time.monotonic()-last_graph[0]>.5:
                graph = core.live_input_graph()
                names = [n['name'] for n in graph['live']]
                if len(names)!=1 or not names[0].startswith('/fleet_robot_agent_'):
                    raise RuntimeError('模式切换需要程序独占输入')
                last_graph[0] = time.monotonic()
            battery = sample.get('battery')
            if target in ('default','teach') and (not battery or time.monotonic()-battery[0]>2.5 or not 25<=battery[1]<=100):
                raise RuntimeError('进入运行模式要求新鲜电量反馈且至少25%')
            temperature = sample.get('temperature')
            if target in ('default','teach') and (not temperature or time.monotonic()-temperature[0]>2.5 or any(t>45 for t in core.decode_legacy_temperature(temperature[1]).values())):
                raise RuntimeError('原始电池温度反馈缺失、过期或超出测试范围')
        return Switcher(telemetry,bridge,event,guard).run(target)
