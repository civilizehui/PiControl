import importlib.util
import math
from pathlib import Path
import signal
import tempfile
import time
import unittest
from unittest import mock

from panel.app import App
from panel.model import Store
from panel.head import HeadSession
from test_panel import ready_status

ROOT=Path(__file__).resolve().parents[1]
def load(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'remote'/f'{name}.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
head=load('head_control');audio=load('audio_control')


class HeadTests(unittest.TestCase):
    def test_big_slider_jumps_and_reversals_are_rate_limited(self):
        motion=head.Motion([0,0],0);last=[0,0]
        for i in range(1,2001):
            target=[80,45] if i<600 else [-80,-45]
            result=motion.step(target,i*.02)
            for j in range(2):
                self.assertLessEqual(abs(result[j]-last[j]),8*.02+1e-9)
                self.assertLessEqual(abs(result[j]),[80,45][j])
            last=result
        self.assertAlmostEqual(result[0],-80);self.assertAlmostEqual(result[1],-45)

    def test_scheduler_pause_does_not_create_a_catchup_jump(self):
        motion=head.Motion([0,0],0)
        for i in range(20):motion.step([80,45],i*.02)
        before=motion.position[:];after=motion.step([80,45],50)
        self.assertLessEqual(max(abs(a-b) for a,b in zip(after,before)),.24+1e-9)

    def test_remote_and_server_reject_unsafe_angles(self):
        session=HeadSession(mock.Mock())
        for value in ([90,0],[0,46],[False,0],[float('nan'),0],[0,float('inf')],{},[0]):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):head.angles(value)
                with self.assertRaises(ValueError):session.send(dict(angles=value,sent_at=time.time()))

    def test_expired_and_out_of_order_input_never_renews_lease(self):
        now=[100.];lease=head.Lease([0,0],lambda:now[0],lambda:now[0])
        self.assertTrue(lease.update(dict(seq=1,angles=[20,0],expires_at=100.5)))
        now[0]=100.4
        self.assertFalse(lease.update(dict(seq=1,angles=[80,45],expires_at=100.9)))
        now[0]=100.51
        with self.assertRaises(RuntimeError):lease.read()
        lease.update(dict(seq=2,stop=True))
        self.assertFalse(lease.update(dict(seq=3,angles=[0,0],expires_at=101)))

    def test_foreign_session_cannot_stop_current_head(self):
        session=HeadSession(mock.Mock());session.id='current';session.active=True;session.channel=mock.Mock()
        with self.assertRaises(ValueError):session.stop('old')
        self.assertTrue(session.active);session.channel.close.assert_not_called()

    def test_start_checks_site_body_state_and_concurrent_controls(self):
        with tempfile.TemporaryDirectory() as d:
            app=App(Store(d));rid=app.store.robots[0]['id'];app.store.robots[0]['gamepad_only']=False
            session=mock.Mock();session.head=HeadSession(session);session.head.start=mock.Mock(return_value={'active':True})
            snap=ready_status();snap['status']['controller']={'name':'standby'}
            snap['status']['telemetry']['joints']['value'].update(Head_Yaw=[0,0],Head_Pitch=[0,0])
            session.status.return_value=snap;app.sessions[rid]=session
            with self.assertRaises(ValueError):app.start_head(rid,{})
            app.keyboards[rid]=mock.Mock(active=True)
            with self.assertRaises(ValueError):app.start_head(rid,{'site_ready':True})
            app.keyboards.clear();snap['status']['telemetry']['battery']['value']=20
            with self.assertRaises(ValueError):app.start_head(rid,{'site_ready':True})
            snap['status']['telemetry']['battery']['value']=85
            app.start_head(rid,{'site_ready':True});session.head.start.assert_called_once()
            self.assertFalse(app.control_operations)


class AudioTests(unittest.TestCase):
    def test_player_requests_small_buffer_and_never_uses_shell(self):
        with tempfile.TemporaryDirectory() as d:
            file=Path(d)/'song;echo.wav';file.write_bytes(b'test')
            legacy=mock.Mock();player=audio.Player({'allowed_dir':d},legacy)
            proc=mock.Mock();proc.poll.return_value=None
            with mock.patch.object(audio.subprocess,'Popen',return_value=proc) as spawn,mock.patch.object(audio.time,'sleep'):
                player.command({'action':'play','file':file.name,'volume':.2})
            args=spawn.call_args.args[0]
            self.assertIn('--latency-msec=40',args);self.assertIn('--process-time-msec=10',args)
            self.assertEqual(args[-1],str(file));self.assertNotIn('shell',spawn.call_args.kwargs)
            legacy.assert_called_once_with({'action':'stop'})
            self.assertTrue(player.command({'action':'pause'})['paused'])
            player.command({'action':'pause'});proc.send_signal.assert_called_once_with(signal.SIGSTOP)
            player.command({'action':'resume'});self.assertEqual(proc.send_signal.call_args.args,(signal.SIGCONT,))

    def test_paths_and_volume_rejected_before_stopping_existing_music(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'music';root.mkdir();outside=Path(d)/'outside.wav';outside.write_bytes(b'x')
            (root/'link.wav').symlink_to(outside)
            legacy=mock.Mock();player=audio.Player({'allowed_dir':str(root)},legacy)
            for name,volume in (('../outside.wav',.2),('link.wav',.2),('any.wav',float('nan')),('any.wav',True)):
                with self.subTest(name=name,volume=volume),self.assertRaises((ValueError,FileNotFoundError)):
                    player.command({'action':'play','file':name,'volume':volume})
            legacy.assert_not_called()

    def test_paused_stop_does_not_resume_before_killing(self):
        player=audio.Player({'allowed_dir':'/tmp'},mock.Mock());proc=mock.Mock();proc.poll.return_value=None
        player.process,player.paused=proc,True;player.stop()
        proc.kill.assert_called_once();proc.send_signal.assert_not_called()

    def test_legacy_track_is_still_controllable_without_new_playback(self):
        legacy=mock.Mock();player=audio.Player({'allowed_dir':'/tmp'},legacy)
        self.assertFalse(player.command({'action':'pause'})['managed'])
        legacy.assert_called_once_with({'action':'pause'})

    def test_expired_play_never_starts_after_slow_legacy_stop(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'x.wav').write_bytes(b'x');player=audio.Player({'allowed_dir':d},mock.Mock())
            player.deadline=time.monotonic()-1
            with mock.patch.object(audio.subprocess,'Popen') as spawn,self.assertRaises(RuntimeError):
                player.command({'action':'play','file':'x.wav'})
            spawn.assert_not_called()
