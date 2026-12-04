import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'remote'))
import trajectory


class WaveTests(unittest.TestCase):
    def exercise(self, missed=False, cancel=False, recovery=True):
        clock=[100.0];phase=['idle'];calls=[];events=[]
        base={k:[1.0,0.0] for k in trajectory.ARMS}
        def joints():
            values={k:list(v) for k,v in base.items()}
            values.update(L_calf=[-.67,0], R_calf=[.67,0])
            if phase[0]=='wave' or phase[0]=='recover' and not recovery:
                values['R_arm_1']=[1.6,.4 if phase[0]=='recover' and not recovery else .1]
            return {'joints':(clock[0],values)}
        worker=mock.Mock();worker.pending_motion=False;worker.index=1
        worker.telemetry.snapshot.side_effect=joints
        worker.telemetry.log_after.side_effect=lambda since,text:clock[0] if phase[0]=='recover' and 'Switched back' in text or phase[0]=='wave' and 'starting' in text else None
        def trigger(*a,**kw):
            calls.append(kw)
            phase[0]=('idle' if missed else 'wave') if len(calls)==1 else 'recover'
            return clock[0]
        worker.bridge.trigger.side_effect=trigger
        waits=[0]
        def wait(pred,timeout):
            waits[0]+=1
            if cancel and waits[0]==2:raise RuntimeError('cancelled')
            until=clock[0]+timeout
            while clock[0]<until:
                if pred():return
                clock[0]+=.05
            raise RuntimeError('timeout')
        worker.wait.side_effect=wait
        context=mock.patch.object(trajectory,'controller_state',return_value={'name':'standby'})
        with context,mock.patch.object(trajectory.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(trajectory.time,'sleep',side_effect=lambda x:clock.__setitem__(0,clock[0]+x)):
            try:trajectory.wave(worker,{'duration':3},lambda name,**v:events.append(name))
            except RuntimeError as e:return worker,calls,events,str(e)
        return worker,calls,events,None

    def test_loop_finishes_only_after_native_recovery_log_and_stable_arms(self):
        worker,calls,events,error=self.exercise()
        self.assertIsNone(error);self.assertFalse(worker.pending_motion)
        self.assertEqual(len(calls),2)
        self.assertEqual(events[-1],'trajectory_recovered')

    def test_missed_start_is_not_toggled_again(self):
        worker,calls,events,error=self.exercise(missed=True)
        self.assertEqual(len(calls),1);self.assertTrue(worker.pending_motion)
        self.assertIsNotNone(error);self.assertNotIn('trajectory_recovered',events)

    def test_cancel_recovers_known_active_loop_without_suppressing_cancel(self):
        worker,calls,events,error=self.exercise(cancel=True)
        self.assertEqual(len(calls),2);self.assertFalse(worker.pending_motion)
        self.assertEqual(error,'cancelled')
        worker.guard.assert_called_with(ignore_cancel=True)

    def test_recovery_timeout_never_retries_or_marks_complete(self):
        worker,calls,events,error=self.exercise(recovery=False)
        self.assertEqual(len(calls),2);self.assertTrue(worker.pending_motion)
        self.assertIsNotNone(error);self.assertNotIn('trajectory_recovered',events)

    def test_recovery_checks_all_arm_positions_and_velocities(self):
        base={k:[0,0] for k in trajectory.ARMS};sample={k:[0,0] for k in trajectory.ARMS}
        sample['R_wrist']=[0,.4]
        self.assertFalse(trajectory.recovered(sample,base))
