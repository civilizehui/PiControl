#!/usr/bin/env python3
"""离线验证运动前的拒绝条件；不会连接机器人。"""
import collections
import threading
import time
import unittest
from unittest import mock

import robot_task as task


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.now = time.monotonic()
        self.good = {"fsm": (self.now, 5), "battery": (self.now, 96),
                     "voltage": (self.now, 24.44), "temperature": (self.now, 66.88),
                     "imu": (self.now, 25),
                     "joints": (self.now, {"L_calf": (-2.15, 0), "R_calf": (2.19, 0)})}

    def test_legacy_temperature_uses_two_separate_bytes(self):
        self.assertEqual(task.decode_legacy_temperature(89.9800033569),
                         {"board_c": 38, "cell_c": 35})
        self.assertEqual(task.decode_legacy_temperature(66.8799972534),
                         {"board_c": 32, "cell_c": 26})

    def test_reject_actual_initial_low_battery_and_protection(self):
        bad = dict(self.good, fsm=(self.now, 8), battery=(self.now, 18))
        reasons = task.motion_blockers(bad, self.now)
        self.assertTrue(any("总状态" in r for r in reasons))
        self.assertTrue(any("电量" in r for r in reasons))

    def test_each_required_stream_must_be_fresh(self):
        for field in task.FRESH:
            with self.subTest(field=field):
                bad = dict(self.good)
                bad[field] = (self.now-10, self.good[field][1])
                self.assertTrue(task.motion_blockers(bad, self.now))

    def test_sensor_faults_block_motion(self):
        for field, value in [("voltage", float("nan")), ("temperature", float("nan")),
                             ("temperature", 129.0), ("imu", float("nan")), ("imu", 50),
                             ("joints", {"L_calf": (-2.1, 0)})]:
            with self.subTest(field=field, value=value):
                bad = dict(self.good)
                bad[field] = (self.now, value)
                self.assertTrue(task.motion_blockers(bad, self.now))
        self.assertEqual(task.motion_blockers(self.good, self.now), [])

    def test_pose_needs_both_knees_and_low_velocity(self):
        self.assertTrue(task.pose_matches(self.good["joints"][1], "crouch"))
        self.assertFalse(task.pose_matches(self.good["joints"][1], "stand"))
        self.assertTrue(task.pose_matches({"L_calf": (-.67, 0), "R_calf": (.67, 0)}, "stand"))
        self.assertFalse(task.pose_matches({"L_calf": (-.67, 1), "R_calf": (.67, 0)}, "stand"))
        self.assertFalse(task.pose_matches({"L_calf": (-.67, 0)}, "stand"))

    def test_previous_stand_log_is_not_completion_of_new_command(self):
        telemetry = task.Telemetry.__new__(task.Telemetry)
        telemetry.lock = threading.Lock()
        telemetry.logs = collections.deque([
            (self.now-1, "STANDING trajectory finished, switch to STANDBY")])
        self.assertIsNone(telemetry.new_stand_event(self.now))
        telemetry.logs.append((self.now+.1, "STANDING trajectory finished, switch to STANDBY"))
        self.assertEqual(telemetry.new_stand_event(self.now), self.now+.1)

    def test_protected_sequence_sends_no_control_command(self):
        bridge = mock.Mock()
        bridge.ping.return_value = {"status": {"joy_owner": "agent"}}
        telemetry = mock.Mock()
        telemetry.snapshot.return_value = dict(self.good, fsm=(self.now, 8))
        graph = {"live": [{"name": "/fleet_robot_agent_123", "pid": 123}],
                 "subscribers": ["/humanoid_driver"]}
        with mock.patch("sys.argv", ["robot_task.py", "sequence", "--robot-id", "robot_139",
                                     "--execute", "--site-ready"]), \
             mock.patch.object(task, "Bridge", return_value=bridge), \
             mock.patch.object(task, "Telemetry", return_value=telemetry), \
             mock.patch.object(task, "live_input_graph", return_value=graph), \
             mock.patch.object(task, "emit"), \
             mock.patch.object(task.time, "sleep"), \
             mock.patch.object(task.fcntl, "flock"), \
             mock.patch("builtins.open", mock.mock_open()):
            with self.assertRaisesRegex(RuntimeError, "总状态"):
                task.main()
        bridge.command.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
