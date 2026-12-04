import importlib.util
from pathlib import Path
import unittest
from unittest import mock

spec=importlib.util.spec_from_file_location('fsm_under_test',Path(__file__).resolve().parents[1]/'remote/system_modes.py')
fsm=importlib.util.module_from_spec(spec);spec.loader.exec_module(fsm)


class FsmTests(unittest.TestCase):
    def test_teach_route_never_confirms_calibration_or_remote(self):
        state=5;route=[]
        for _ in range(9):
            step=fsm.next_request(state,'teach')
            if step is None:break
            combo,next_state=step;route.append((state,combo,next_state));state=next_state
        self.assertEqual(state,14)
        self.assertEqual([x[2] for x in route],[8,0,15,13,14])
        self.assertEqual([x[0] for x in route if x[1]=='LT+RT+A'],[13])

    def test_faults_and_calibration_are_not_automatically_recovered(self):
        for current in (1,10,11,12,999):
            with self.subTest(current=current),self.assertRaises(RuntimeError):fsm.next_request(current,'default')
        for target in ('remote','calibrate','develop','custom'):
            with self.assertRaises(ValueError):fsm.next_request(0,target)

    def test_already_satisfied_mode_produces_no_input(self):
        for target,state in fsm.TARGETS.items():self.assertIsNone(fsm.next_request(state,target))

    def test_unexpected_candidate_stops_before_any_confirmation(self):
        clock=[10.0];state=[15]
        telemetry=mock.Mock();telemetry.snapshot.side_effect=lambda:{'fsm':(clock[0],state[0])}
        bridge=mock.Mock();bridge.trigger.side_effect=lambda *a,**k:state.__setitem__(0,9)
        switch=fsm.Switcher(telemetry,bridge,mock.Mock(),lambda:None,clock=lambda:clock[0],sleep=lambda x:clock.__setitem__(0,clock[0]+x))
        with self.assertRaisesRegex(RuntimeError,'意外状态'):switch.run('teach')
        bridge.trigger.assert_called_once()
        self.assertEqual(bridge.trigger.call_args.kwargs['combo'],'LT+RT+DPL')
        self.assertEqual(bridge.trigger.call_args.kwargs['hold'],.12)

    def test_default_requires_stable_feedback(self):
        clock=[10.0];state=[8]
        telemetry=mock.Mock();telemetry.snapshot.side_effect=lambda:{'fsm':(clock[0],state[0])}
        bridge=mock.Mock();bridge.trigger.side_effect=lambda *a,**k:state.__setitem__(0,5)
        switch=fsm.Switcher(telemetry,bridge,mock.Mock(),lambda:None,clock=lambda:clock[0],sleep=lambda x:clock.__setitem__(0,clock[0]+x))
        result=switch.run('default')
        self.assertTrue(result['confirmed']);self.assertGreaterEqual(clock[0],10.65)
        bridge.trigger.assert_called_once()
