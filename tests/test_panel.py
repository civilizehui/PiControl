import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from panel.app import App, motion_reasons
from panel.model import Store, music_filename, validate_robot, validate_steps
from panel.transport import Session


def ready_status():
    return {"fresh": True, "ssh": True, "status": {"fsm": 5, "pose": "stand", "agent_alive": True,
        "control": {"owner": "agent"}, "telemetry": {
            "fsm": {"age": .1, "value": 5}, "battery": {"age": .1, "value": 95},
            "voltage": {"age": .1, "value": 24.4}, "bms": {"age": .1, "value": {"board_c": 32, "cell_c": 26}},
            "tilt": {"age": .1, "value": 4}, "joints": {"age": .1, "value": {"L_calf":[-.67,0],"R_calf":[.67,0]}}}}}


class ValidationTests(unittest.TestCase):
    def test_sequence_preserves_order_and_insertion(self):
        steps = validate_steps([{"id":"a","kind":"stand"},{"id":"b","kind":"wait","seconds":3},{"id":"c","kind":"crouch"}])
        self.assertEqual([x["kind"] for x in steps], ["stand","wait","crouch"])
        self.assertEqual(steps[1]["seconds"], 3)

    def test_invalid_sequences_rejected(self):
        for steps in ([], [{"kind":"shell"}], [{"kind":"wait","seconds":float("nan")}],
                      [{"kind":"wait","seconds":-1}], [{"kind":"action","action":""}],
                      [{"id":"a","kind":"stand"},{"id":"a","kind":"crouch"}]):
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                validate_steps(steps)

    def test_robot_profile_never_contains_credentials(self):
        value = validate_robot({"host":"192.168.1.139","password":"secret","key_path":"private"})
        self.assertNotIn("password", value)
        self.assertNotIn("key_path", value)
        for host in ("x; shutdown", "$(pwd)", "", "a\nwhoami"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                validate_robot({"host":host})

    def test_audio_path_traversal_rejected(self):
        for name in ("../file.wav", "/etc/test.wav", "a\\b.wav", "test.exe", "bad\nname.wav"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                music_filename(name)
        self.assertEqual(music_filename("音乐 1.wav"), "音乐 1.wav")

    def test_guard_blocks_stale_offline_protect_gamepad_low_battery(self):
        steps = [{"id":"a","kind":"stand"}]
        self.assertEqual(motion_reasons(ready_status(), [], steps), [])
        for key in ("offline", "protect", "gamepad", "battery", "temperature", "stale", "nan"):
            status = ready_status()
            if key == "offline": status["fresh"] = False
            if key == "protect": status["status"]["fsm"] = 8
            if key == "gamepad": status["status"]["control"]["owner"] = "gamepad"
            if key == "battery": status["status"]["telemetry"]["battery"]["value"] = 18
            if key == "temperature": status["status"]["telemetry"]["bms"]["value"]["cell_c"] = 80
            if key == "stale": status["status"]["telemetry"]["joints"]["age"] = 9
            if key == "nan": status["status"]["telemetry"]["tilt"]["value"] = float("nan")
            with self.subTest(key=key): self.assertTrue(motion_reasons(status, [], steps))

    def test_unbound_missing_and_unverified_trajectory_sequence(self):
        for action in ({"id":"x","bound":False,"missing":False,"kind":"policy"},
                       {"id":"x","bound":True,"missing":True,"kind":"policy"},
                       {"id":"x","bound":True,"missing":False,"kind":"trajectory"}):
            self.assertTrue(motion_reasons(ready_status(), [action], [{"kind":"action","action":"x"},{"kind":"wait","seconds":3}]))

    def test_unbounded_loops_are_rejected_but_verified_wave_can_chain(self):
        action={"id":"x","bound":True,"missing":False,"kind":"policy","loop":True}
        self.assertTrue(motion_reasons(ready_status(),[action],[{"kind":"action","action":"x"}]))
        action.update(kind="trajectory",completion="hello_recover_v1")
        self.assertEqual(motion_reasons(ready_status(),[action],[{"kind":"action","action":"x"},{"kind":"crouch"}]),[])

    def test_wave_duration_must_be_finite_and_bounded(self):
        for duration in (0,2,31,float('nan'),float('inf')):
            with self.subTest(duration=duration),self.assertRaises(ValueError):
                validate_steps([{'kind':'action','action':'hello','duration':duration}])


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = App(Store(self.temp.name))

    def tearDown(self):
        self.app.close()
        self.temp.cleanup()

    def test_startup_never_connects_or_runs_robot(self):
        self.assertEqual(self.app.sessions, {})
        self.assertEqual(self.app.tasks, {})
        self.assertTrue(all(not r["connection"]["ssh"] for r in self.app.state()["robots"]))

    def test_connect_only_opens_passive_session(self):
        session = mock.Mock()
        with mock.patch("panel.app.Session", return_value=session):
            self.app.connect("robot139", {"password":"not_saved_password"})
        session.connect.assert_called_once()
        session.rpc.assert_not_called()
        self.app.store.persist()
        text = "".join(p.read_text() for p in Path(self.temp.name).glob("*") if p.is_file())
        self.assertNotIn("not_saved_password", text)

    def test_group_preflight_fails_before_any_task_starts(self):
        session = mock.Mock()
        status = ready_status()
        status["status"]["fsm"] = 8
        session.status.return_value = status
        self.app.sessions["robot139"] = session
        with mock.patch("panel.app.threading.Thread") as thread, self.assertRaises(ValueError):
            self.app.run_sequence(["robot139"], [{"id":"a","kind":"stand"}], True)
        thread.assert_not_called()
        self.assertEqual(self.app.tasks, {})

    def test_site_readiness_is_required(self):
        with self.assertRaises(ValueError):
            self.app.run_sequence(["robot139"], [{"kind":"stand"}], False)

    def test_gamepad_reserved_robot_rejects_program_before_any_rpc(self):
        self.app.store.robots[0]["gamepad_only"] = True
        session = mock.Mock()
        self.app.sessions["robot139"] = session
        with self.assertRaisesRegex(ValueError, "保留手柄"):
            self.app.operation("robot139", "mode", owner="agent")
        session.rpc.assert_not_called()
        with mock.patch("panel.app.threading.Thread") as thread, self.assertRaisesRegex(ValueError, "保留手柄"):
            self.app.run_sequence(["robot139"], [{"kind":"stand"}], True)
        thread.assert_not_called()
        session.status.assert_not_called()

    def test_reservation_allows_gamepad_and_music(self):
        self.app.store.robots[0]["gamepad_only"] = True
        session = mock.Mock()
        session.lock = threading.RLock()
        session.snapshot = {}
        session.rpc.return_value = {"graph":{"live":[{"name":"/joy_node"}],"sample_mono":100}}
        self.app.sessions["robot139"] = session
        self.app.operation("robot139", "mode", owner="gamepad")
        self.app.operation("robot139", "audio", audio={"action":"stop"})
        self.assertEqual(session.rpc.call_count, 2)

    def test_input_change_reserves_robot_until_rpc_finishes_and_releases_on_error(self):
        self.app.store.robots[0]['gamepad_only']=False
        session=mock.Mock();self.app.sessions['robot139']=session
        def changing(*args,**kwargs):
            self.assertIn('robot139',self.app.control_operations)
            with self.assertRaisesRegex(ValueError,'切换中'):
                self.app.run_sequence(['robot139'],[{'kind':'wait','seconds':1}],True)
            raise RuntimeError('connection lost')
        session.rpc.side_effect=changing
        with self.assertRaisesRegex(RuntimeError,'connection lost'):
            self.app.operation('robot139','mode',owner='agent')
        self.assertNotIn('robot139',self.app.control_operations)

    def test_unknown_launch_cannot_be_resolved_as_a_loop(self):
        self.app.tasks['t']={'id':'t','state':'unknown','events':[]}
        with self.assertRaises(ValueError):self.app.reconcile_task('t')

    def test_stable_unknown_pose_cannot_start_standing(self):
        status = ready_status()
        status["status"]["pose"] = "unknown"
        self.assertTrue(any("初始蹲姿" in reason for reason in motion_reasons(status, [], [{"kind":"stand"}])))

    def test_uncertain_launch_is_not_reported_as_safe_to_retry(self):
        session=mock.MagicMock()
        session.profile={'robot_id':'robot_139','agent_port':48900}
        session.remote_base='/tmp/test-worker'
        session.client.exec_command.side_effect=TimeoutError('delivery status unknown')
        self.app.sessions['robot139']=session
        task={'id':'ambiguous-launch','robot':'robot139','directory':'/tmp/pi_control_panel_jobs/test','state':'starting','steps':[{'id':'w','kind':'wait','seconds':1}], 'events':[]}
        self.app.tasks[task['id']]=task
        self.app.follow_task(task)
        self.assertTrue(task['launch_attempted'])
        self.assertEqual(task['state'],'unknown')
        session.client.exec_command.assert_called_once()

    def test_mode_change_rejects_gamepad_reserved_stale_intent_and_missing_support(self):
        with self.assertRaisesRegex(ValueError,'保留手柄'):
            self.app.change_system_mode('robot139',{'target':'teach','supported_site':True})
        self.app.store.robots[0]['gamepad_only']=False
        with self.assertRaisesRegex(ValueError,'可靠支撑'):
            self.app.change_system_mode('robot139',{'target':'teach'})
        session=mock.Mock();self.app.sessions['robot139']=session
        session.require_fresh.return_value={'fsm':8,'control':{'owner':'agent'}}
        session.status.return_value={'metadata':{'system_modes':{'supported':True}}}
        with self.assertRaisesRegex(ValueError,'模式已变化'):
            self.app.change_system_mode('robot139',{'target':'teach','supported_site':True,'expected_fsm':5})
        session.rpc.assert_not_called()

    def test_live_payload_omits_large_static_data_and_filters_log_cursor(self):
        self.app.log('info','one');self.app.log('info','two')
        full=self.app.state();delta=self.app.state(light=True,logs_after=1)
        self.assertEqual([l['text'] for l in delta['logs']],['two'])
        self.assertNotIn('reference_actions',delta)
        self.assertNotIn('sequences',delta)
        self.assertEqual(delta['boot_id'],full['boot_id'])
        self.assertLess(len(json.dumps(delta)),len(json.dumps(full)))

    def test_resume_reads_task_without_launching_another_worker(self):
        session = mock.MagicMock()
        record = json.dumps({"event":"task_completed"}).encode()+b"\n"
        sftp = mock.MagicMock()
        sftp.open.return_value.__enter__.return_value = io.BytesIO(record)
        session.sftp.return_value.__enter__.return_value = sftp
        self.app.sessions["robot139"] = session
        task = {"id":"task1","robot":"robot139","directory":"/tmp/task1","state":"unknown","index":0,"events":[],"pid":123}
        with mock.patch("panel.app.time.sleep"):
            self.app.follow_task(task, resume=True)
        self.assertEqual(task["state"], "completed")
        session.client.exec_command.assert_not_called()
        session.write_json.assert_not_called()


class AgentProtocolTests(unittest.TestCase):
    def test_monitor_logs_outside_session_lock(self):
        held=[]
        session=Session({"id":"robot139","robot_id":"robot_139","sdk_path":"/home/nvidia/sdk"},lambda *a,**k:held.append(session.lock._is_owned()))
        class Stream(list):
            channel=mock.Mock()
        stream=Stream([json.dumps({"type":"status","logs":[{"id":1,"level":"info","text":"status"}]})])
        session.client=mock.Mock()
        session.remote_base="/tmp/test"
        stderr=mock.Mock()
        stderr.read.return_value=b""
        session.client.exec_command.return_value=(None,stream,stderr)
        session.monitor()
        self.assertTrue(held)
        self.assertFalse(any(held))

    def test_short_input_does_not_require_misrouted_finished_ack(self):
        remote = Path(__file__).resolve().parents[1]/"remote"
        sys.path.insert(0, str(remote))
        rospy = types.ModuleType("rospy")
        sensor = types.ModuleType("sensor_msgs.msg")
        sensor.Joy = object
        with mock.patch.dict(sys.modules, {"rospy":rospy,"sensor_msgs":types.ModuleType("sensor_msgs"),"sensor_msgs.msg":sensor}):
            spec = importlib.util.spec_from_file_location("panel_worker_test", remote/"worker.py")
            worker = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(worker)
        bridge = worker.PanelBridge.__new__(worker.PanelBridge)
        bridge.seq, bridge.mission, bridge.robot_id = 0, "test-mission", "robot_139"
        bridge.send = mock.Mock()
        bridge.receive = mock.Mock(return_value={"mission_id":"test-mission","seq":1,"state":"started"})
        telemetry = mock.Mock()
        telemetry.snapshot.return_value = {"input_neutral":(100.4, True)}
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(worker.time, "monotonic", side_effect=[100,100,100.1,100.5,100.5]):
            since = bridge.trigger(telemetry, combo="LT+RT+START")
        self.assertEqual(since, 100)
        bridge.send.assert_called_once()
        records = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([r["event"] for r in records], ["input_sent", "input_released"])
        self.assertEqual(records[0]["kind"], "combo")

    def test_active_plan_prefix_is_immutable_but_pending_steps_can_be_inserted(self):
        remote = Path(__file__).resolve().parents[1]/"remote"
        sys.path.insert(0, str(remote))
        import ops
        base=Path("/tmp/pi_control_panel_jobs")
        base.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as directory:
            path=Path(directory)
            old=[{"id":"a","kind":"stand"},{"id":"b","kind":"crouch"}]
            (path/"plan.json").write_text(json.dumps({"task_id":"test","steps":old}))
            (path/"state.json").write_text(json.dumps({"index":0}))
            new=[old[0],{"id":"w","kind":"wait","seconds":3},old[1]]
            def call(steps):
                payload=json.dumps({"op":"edit-plan","directory":directory,"steps":steps})
                with mock.patch("sys.stdin",io.StringIO(payload)), contextlib.redirect_stdout(io.StringIO()):
                    ops.main()
            call(new)
            self.assertEqual(json.loads((path/"plan.json").read_text())["steps"],new)
            with self.assertRaises(ValueError): call([new[1],new[0],new[2]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
