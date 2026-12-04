from pathlib import Path
import importlib.util
import sys
import tempfile
import types
import unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'remote'))
from policy_readiness import PreloadEvidence,NativePreload,action_blocker
from panel.app import motion_reasons
from test_panel import ready_status

class ReadinessTests(unittest.TestCase):
    def test_native_compatibility_block_applies_before_any_action(self):
        action=dict(id='hello',kind='trajectory',bound=True,missing=False,blocked_reason='native switch fault')
        self.assertEqual(action_blocker(action,{}),'native switch fault')
        self.assertIn('native switch fault',motion_reasons(ready_status(),[action],[dict(kind='action',action='hello')]))

    def test_output_fault_records_timestamp_and_survives_normal_policy_log(self):
        import inventory
        with tempfile.TemporaryDirectory() as d:
            log=Path(d)/'rosout.log'
            log.write_text('100 ERROR motorOutput.target_q size: 12 is not equal to policyCtrlJointsNum: 20\n101 INFO Switched back to all-body walk policy: amp\n')
            with mock.patch.object(inventory,'_controller_tail',inventory.TailReader(log)),mock.patch.object(inventory,'_controller_generation',-1):
                state=inventory.controller_state()
                self.assertEqual(state['name'],'running')
                self.assertEqual(state['fault']['stamp'],100)
                self.assertEqual(state['fault']['kind'],'output_dimension')
                self.assertTrue(state['fault']['latched'])
                self.assertIn('12',state['fault']['detail'])
                self.assertTrue(inventory.controller_state()['fault'])

    def test_old_completion_and_elapsed_time_never_prove_current_readiness(self):
        evidence=PreloadEvidence(200)
        evidence.feed(['[ INFO] [100.000]: Sim2Real started successfully','Finished loading all future files.'])
        self.assertEqual(evidence.state,'unknown')
        evidence.feed(['[ INFO] [201.000]: Sim2Real initMotor()','Loading future file: /sdk/long.json'])
        self.assertEqual(evidence.state,'loading')
        evidence.feed(['[ INFO] [900.000]: Power 10 W'])
        self.assertEqual(evidence.state,'loading')
        evidence.feed(['Finished loading all future files.']);self.assertEqual(evidence.state,'ready')
    def test_pid_change_cannot_reuse_same_output_file_completion(self):
        with tempfile.TemporaryDirectory() as d:
            log=Path(d)/'native.log';log.write_text('[ INFO] [100.000]: Sim2Real initMotor()\nFinished loading all future files.\n')
            monitor=NativePreload()
            with mock.patch('policy_readiness.controller_process',return_value=('10',1,100,log)):
                self.assertEqual(monitor.snapshot()['state'],'ready')
            monitor.checked=-100
            with mock.patch('policy_readiness.controller_process',return_value=('11',2,200,log)):
                self.assertEqual(monitor.snapshot()['state'],'unknown')
    def test_failed_selected_reference_stays_blocked_after_global_finish(self):
        e=PreloadEvidence(100);e.feed(['[ INFO] [101.000]: Sim2Real initMotor()','Loading future file: /sdk/bad.json','Failed to load future file: /sdk/bad.json','Finished loading all future files.'])
        bad={'requires_preload':True,'files':[{'role':'reference','path':'/sdk/bad.json'}]}
        good={'requires_preload':True,'files':[{'role':'reference','path':'/sdk/good.json'}]}
        self.assertTrue(action_blocker(bad,dict(preload=e.snapshot())))
        self.assertFalse(action_blocker(good,dict(preload=e.snapshot())))
    def test_missing_completion_does_not_block_but_native_fault_does(self):
        action=dict(id='dance',kind='policy',bound=True,missing=False,requires_preload=True,files=[])
        status=ready_status();steps=[dict(kind='action',action='dance')]
        for state,blocked in [('unknown',False),('loading',False),('ready',False)]:
            status['status']['controller']={'preload':{'state':state}}
            self.assertEqual(bool(motion_reasons(status,[action],steps)),blocked)
            self.assertEqual(bool(action_blocker(action,status['status']['controller'])),blocked)
            self.assertFalse(motion_reasons(status,[action],[dict(kind='crouch')]))
        status['status']['controller']['fault']={'message':'init policy error'}
        self.assertTrue(motion_reasons(status,[action],steps));self.assertTrue(action_blocker(action,status['status']['controller']))
    def test_init_policy_fault_persists_until_new_successful_initialization(self):
        import inventory
        with tempfile.TemporaryDirectory() as d:
            log=Path(d)/'rosout.log';log.write_text('1 ERROR init policy error\n2 INFO switched back to all-body walk policy: amp\n')
            with mock.patch.object(inventory,'_controller_tail',inventory.TailReader(log)),mock.patch.object(inventory,'_controller_generation',-1):
                self.assertTrue(inventory.controller_state()['fault'])
                with log.open('a') as f:f.write('3 INFO Sim2Real started successfully\n')
                self.assertIsNone(inventory.controller_state()['fault'])

    def test_worker_checks_cache_again_after_action_preparation_before_sending(self):
        sensor=types.ModuleType('sensor_msgs.msg');sensor.Joy=object
        with mock.patch.dict(sys.modules,{'rospy':types.ModuleType('rospy'),'sensor_msgs':types.ModuleType('sensor_msgs'),'sensor_msgs.msg':sensor}):
            spec=importlib.util.spec_from_file_location('readiness_worker',Path(__file__).resolve().parents[1]/'remote/worker.py')
            worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)
        action=dict(id='dance',kind='policy',bound=True,missing=False,requires_preload=True,files=[])
        ready={'preload':{'state':'ready'}}
        for before,after,blocked in [(ready,ready,False),(ready,{'preload':{'state':'loading'}},False),(ready,{'fault':{'message':'init policy error'}},True),({'preload':{'state':'unknown'}},ready,False)]:
            with self.subTest(before=before,after=after):
                w=worker.Worker.__new__(worker.Worker)
                w.guard=mock.Mock();w.ready=mock.Mock();w.wait=mock.Mock();w.bridge=mock.Mock();w.telemetry=mock.Mock();w.index=0
                with mock.patch.object(worker,'read_inventory',return_value={'actions':[action]}),mock.patch.object(worker,'controller_state',side_effect=[before,after]),mock.patch.object(worker,'event'):
                    if blocked:
                        with self.assertRaises(RuntimeError):w.execute({'kind':'action','action':'dance'})
                        w.bridge.trigger.assert_not_called()
                    else:
                        w.execute({'kind':'action','action':'dance'})
                        w.bridge.trigger.assert_called_once_with(w.telemetry,kind='action',action='dance')
