"""A temporary native switch error pauses task progress; real faults still abort."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'remote'))

class GuardTests(unittest.TestCase):
    def worker(self):
        with patch.dict(sys.modules,{'rospy':types.SimpleNamespace(),'sensor_msgs.msg':types.SimpleNamespace(Joy=object)}):
            spec=importlib.util.spec_from_file_location('guard_worker',Path(__file__).resolve().parents[1]/'remote/worker.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        w=module.Worker.__new__(module.Worker);w.cancelled=Mock(return_value=False);w.telemetry=Mock();w.last_graph=100
        return module,w

    def exercise(self,faults,blockers=()):
        module,w=self.worker();clock=[100.]
        states=iter(faults);last=[faults[-1]]
        def state():
            last[0]=next(states,last[0]);return {'fault':last[0]}
        with patch.object(module,'controller_state',side_effect=state),patch.object(module.core,'motion_blockers',return_value=list(blockers)),patch.object(module.time,'monotonic',side_effect=lambda:clock[0]),patch.object(module.time,'sleep',side_effect=lambda x:clock.__setitem__(0,clock[0]+x)):
            w.guard()
        return clock[0]

    def test_verified_recovery_allows_task_progress_without_resend(self):
        self.assertGreater(self.exercise([{'switch_candidate':True},None]),100)
    def test_persistent_error_aborts(self):
        with self.assertRaisesRegex(RuntimeError,'恢复未通过'):self.exercise([{'switch_candidate':True}])
    def test_unknown_or_initialization_fault_aborts(self):
        with self.assertRaisesRegex(RuntimeError,'恢复未通过'):self.exercise([{'kind':'policy_init'}])
    def test_bad_feedback_still_aborts_during_transition(self):
        with self.assertRaisesRegex(RuntimeError,'stale'):self.exercise([{'switch_candidate':True}],['stale'])
