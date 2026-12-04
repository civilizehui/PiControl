import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'remote'))
import fault_ack
import recovery

class RecoveryTests(unittest.TestCase):
    def test_acknowledges_only_exact_error_and_boot(self):
        with tempfile.TemporaryDirectory() as d,mock.patch.object(fault_ack,'ACK',Path(d)/'ack.json'):
            with mock.patch.object(fault_ack,'identity',side_effect=lambda f:{'boot':'a','fault':f}):
                fault_ack.acknowledge({'stamp':100})
                self.assertTrue(fault_ack.acknowledged({'stamp':100}))
                self.assertFalse(fault_ack.acknowledged({'stamp':101}))
            with mock.patch.object(fault_ack,'identity',return_value={'boot':'b','fault':{'stamp':100}}):
                self.assertFalse(fault_ack.acknowledged({'stamp':100}))

    def test_output_requires_current_exact_joint_mapping_and_finite_values(self):
        names=list(recovery.OUTPUT_NAMES)
        self.assertTrue(recovery.output_valid((100,(names,[0]*22)),100.1))
        for sample in [(99,(names,[0]*22)),(100,(names[:12],[0]*12)),(100,(names,[float('nan')]*22)),(100,(['wrong']*22,[0]*22))]:
            self.assertFalse(recovery.output_valid(sample,100.1))

    def test_unknown_wave_requires_a_later_native_stop(self):
        with tempfile.TemporaryDirectory() as d,mock.patch.object(recovery,'JOB_ROOT',Path(d)):
            task=Path(d)/'task';task.mkdir()
            (task/'events.jsonl').write_text('\n'.join(json.dumps(e) for e in [
                {'event':'input_sent','action':'hello','time':100},
                {'event':'task_motion_pending','time':101}]))
            with self.assertRaisesRegex(ValueError,'结束日志'):
                recovery.check_task(str(task),['99 INFO Switched back to all-body walk policy: amp','100 INFO DefaultControllerNode hello action starting'])
            result=recovery.check_task(str(task),['100 INFO DefaultControllerNode hello action starting','102 INFO Switched back to all-body walk policy: amp'])
            self.assertTrue(result['confirmed_stopped'])
            with self.assertRaisesRegex(ValueError,'结束日志'):
                recovery.check_task(str(task),['100 INFO DefaultControllerNode hello action starting','102 INFO Switched back to all-body walk policy: amp','103 INFO DefaultControllerNode hello action starting'])

    def exercise(self,new_fault=False,bad_output=False):
        clock=[100.];fault={'stamp':1}
        joints={name:(0,0) for name in recovery.OUTPUT_NAMES}
        telemetry=mock.Mock()
        telemetry.snapshot.side_effect=lambda:{'joints':(clock[0],joints),'input_neutral':(clock[0],True),
            'output':(clock[0],(list(recovery.OUTPUT_NAMES),[0]*(12 if bad_output else 22)))}
        modules={'rospy':types.SimpleNamespace(Subscriber=mock.Mock()),'sensor_msgs.msg':types.SimpleNamespace(JointState=object),
                 'worker':types.SimpleNamespace(PanelTelemetry=lambda:telemetry)}
        with mock.patch.dict(sys.modules,modules),mock.patch('control_core.motion_blockers',return_value=[]),mock.patch('control_core.pose_matches',return_value=True),mock.patch.object(recovery,'controller_state',side_effect=lambda:{'name':'running','raw_fault':{'stamp':2} if new_fault and clock[0]>101 else fault}),mock.patch.object(recovery.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(recovery.time,'sleep',side_effect=lambda seconds:clock.__setitem__(0,clock[0]+seconds)),mock.patch.object(recovery,'acknowledge') as ack:
            if new_fault or bad_output:
                with self.assertRaises(RuntimeError):recovery.execute({'directories':[]})
                ack.assert_not_called()
            else:
                result=recovery.execute({'directories':[]})
                self.assertTrue(result['unlocked']);self.assertGreaterEqual(clock[0],103)
                ack.assert_called_once_with(fault)

    def test_new_fault_during_refresh_keeps_lock(self):self.exercise(new_fault=True)
    def test_incorrect_output_never_unlocks(self):self.exercise(bad_output=True)
    def test_stable_feedback_allows_explicit_historical_acknowledgement(self):self.exercise()

class TransitionHealthTests(unittest.TestCase):
    def test_recognizes_only_short_known_switch_errors(self):
        from transition_health import switch_fault
        self.assertTrue(switch_fault('motorOutput.target_q size 12 is not equal to policyCtrlJointsNum 20',101,100))
        self.assertTrue(switch_fault('updateAction error 24',101,100))
        for text,stamp,start in [('updateAction error 25',101,100),('updateAction error 1',106,100),('updateAction error 1',101,None),('init policy error',101,100),('motorOutput.target_q size 5 is not equal to policyCtrlJointsNum 20',101,100)]:
            self.assertFalse(switch_fault(text,stamp,start))

    def test_output_must_remain_complete_fresh_and_healthy(self):
        from transition_health import OutputHealth
        health=OutputHealth();names=list(recovery.OUTPUT_NAMES)
        fault={'switch_candidate':True,'stamp':100}
        for i in range(21):health.observe(names,[0]*22,100+i*.1)
        snap={'fsm':(102,5),'tilt':(102,0),'joints':(102,{str(i):[0,0] for i in range(22)})}
        self.assertTrue(health.recovered(fault,snap,102,102))
        self.assertFalse(health.recovered(fault,snap,102.5,102.5))
        self.assertFalse(health.recovered({'switch_candidate':False,'stamp':100},snap,102,102))
        self.assertFalse(health.recovered({'switch_candidate':True,'stamp':101.5},snap,102,102))
        snap['fsm']=(102,8);self.assertFalse(health.recovered(fault,snap,102,102));snap['fsm']=(102,5)
        health.observe(names,[float('nan')]*22,102);self.assertFalse(health.recovered(fault,snap,102,102))
        health.observe(names,[0]*22,102.1);self.assertFalse(health.recovered(fault,snap,102.1,102.1))
        health.observe(names[:12],[0]*12,102.2);self.assertIsNone(health.since)
