import io
import base64
import json
import time
import unittest
from unittest.mock import Mock, patch
from panel.camera import Camera

class CameraTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock(remote_base='/tmp/panel')
        self.camera = Camera(self.session)
    def test_device_and_view_validation_never_executes_shell(self):
        for device, view in [('/tmp/file','left'),('/dev/video0; reboot','left'),('/dev/video0','bad'),(None,'left')]:
            with self.subTest(device=device,view=view), self.assertRaises(ValueError):
                self.camera.start(device,view)
        self.session.client.exec_command.assert_not_called()
    def test_old_viewer_cannot_stop_or_renew_new_stream(self):
        self.camera.id='new';self.camera.stdin=Mock();self.camera.channel=Mock()
        self.camera.jpeg=b'jpeg';self.camera.stamp=time.monotonic()
        self.assertFalse(self.camera.stop('old')['stopped'])
        with self.assertRaises(ValueError):self.camera.frame('old')
        self.camera.stdin.write.assert_not_called()
        self.assertEqual(self.camera.frame('new'),b'jpeg')
        self.camera.stdin.write.assert_called_once_with('\n')
    def test_stale_frame_is_never_reported_as_live_or_renews_lease(self):
        self.camera.id='test';self.camera.stdin=Mock();self.camera.jpeg=b'old';self.camera.stamp=time.monotonic()-3
        with self.assertRaisesRegex(ValueError,'过期'):self.camera.frame('test')
        self.camera.stdin.write.assert_not_called()
    def test_stop_clears_frame_and_closes_channel(self):
        self.camera.id='test';self.camera.stdin=Mock();channel=self.camera.channel=Mock();self.camera.jpeg=b'frame'
        self.assertTrue(self.camera.stop('test')['stopped']);channel.close.assert_called_once()
        self.assertIsNone(self.camera.jpeg);self.assertIsNone(self.camera.id)
    def test_malformed_remote_frame_clears_stream_and_wakes_start(self):
        self.camera.id='test';self.camera.channel=Mock()
        self.camera.read('test',io.StringIO(json.dumps({'jpeg':base64.b64encode(b'not jpeg').decode()})+'\n'))
        self.assertIsNone(self.camera.id);self.assertTrue(self.camera.ready.is_set());self.assertIn('格式',self.camera.error)
    def test_remote_eof_clears_preview_and_reports_stop(self):
        self.camera.id='test';self.camera.jpeg=b'old';self.camera.read('test',io.StringIO(''))
        self.assertIsNone(self.camera.jpeg);self.assertIsNone(self.camera.id);self.assertIn('停止',self.camera.error)
    def test_two_starts_cannot_take_over_active_camera(self):
        self.camera.id='existing'
        with self.assertRaisesRegex(ValueError,'已有'):self.camera.start('/dev/video0','left')
        self.session.client.exec_command.assert_not_called()

    def test_camera_settings_reject_invalid_values_before_execution(self):
        for resolution, fps in [(1080,30),(720,60),('720',30),(720,True),(None,15)]:
            with self.subTest(resolution=resolution,fps=fps), self.assertRaises(ValueError):
                self.camera.start('/dev/video0','left',resolution,fps)
        self.session.client.exec_command.assert_not_called()

    def test_snapshot_returns_matching_image_sequence_and_size(self):
        self.camera.id='test';self.camera.stdin=Mock();self.camera.jpeg=b'image'
        self.camera.stamp=time.monotonic();self.camera.sequence=7;self.camera.dimensions=(1280,720)
        self.assertEqual(self.camera.frame_snapshot('test',6),(b'image',7,(1280,720)))
        with patch.object(self.camera.changed,'wait_for'):
            self.assertIsNone(self.camera.frame_snapshot('test',7))

    def test_settings_forwarded_independently_to_robot(self):
        for resolution in (480,720):
            for fps in (15,30):
                camera=Camera(self.session)
                self.session.client.exec_command.return_value=(Mock(),Mock(),Mock())
                def ready(timeout):
                    camera.jpeg=b'image'
                    return True
                with patch('panel.camera.threading.Thread'), patch.object(camera.ready,'wait',side_effect=ready):
                    result=camera.start('/dev/video0','left',resolution,fps)
                command=self.session.client.exec_command.call_args.args[0]
                self.assertIn('--resolution '+str(resolution),command)
                self.assertIn('--fps '+str(fps),command)
                self.assertEqual((result['resolution'],result['fps']),(resolution,fps))
                camera.stop()
