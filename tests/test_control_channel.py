import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from panel.app import App
from panel.keyboard import KeyboardSession
from panel.model import Store, validate_robot
from server import Handler, PanelHTTPServer


class ControlChannelTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.app = App(Store(self.directory.name))
        class Small(PanelHTTPServer):
            max_connections = 4
            request_timeout = 1
        self.server = Small(('127.0.0.1', 0), Handler)
        self.server.app, self.server.csrf = self.app, 'test'
        self.server.start_control()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.sockets = []
        self.session = Mock()
        self.session.status.return_value = {'fresh': True, 'status': {
            'fsm': 5, 'control': {'owner': 'agent'},
            'telemetry': {'battery': {'age': .01, 'value': 85}}}}
        self.key = KeyboardSession(self.session, self.app.log)
        self.key.active = True
        self.key.stdin = Mock()
        self.key.done.set()
        self.app.keyboards['test'] = self.key

    def tearDown(self):
        for sock in self.sockets:
            sock.close()
        self.server.shutdown()
        self.server.server_close()
        self.app.close()
        self.directory.cleanup()

    def request(self, path='/api/robots/test/keyboard/input', body=None, method='POST', headers=None, main=False):
        port = self.server.server_port if main else self.server.control.server_port
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
        data = {'id': self.key.id, 'seq': time.time_ns(), 'axes': {}, 'sent_at': time.time()} if body is None else body
        hdr = {'X-Pi-Token': 'test', 'Origin': f'http://127.0.0.1:{self.server.server_port}'}
        hdr.update(headers or {})
        try:
            try:
                conn.request(method, path, json.dumps(data) if method == 'POST' else None, hdr)
            except BrokenPipeError:
                # The bounded server may send its 503 and close before the
                # separate body write. Still require a real, parseable response;
                # a broken pipe by itself never counts as an overload response.
                pass
            response = conn.getresponse()
            return response.status, dict(response.headers), response.read()
        finally:
            conn.close()

    def saturate(self, headers=False):
        for _ in range(4):
            sock = socket.create_connection(self.server.server_address, timeout=2)
            self.sockets.append(sock)
            sock.sendall(b'POST /api/sequences/save HTTP/1.1\r\n' if headers else
                         f'POST /api/sequences/save HTTP/1.1\r\nHost: 127.0.0.1:{self.server.server_port}\r\nX-Pi-Token: test\r\nContent-Length: 1000\r\n\r\n'.encode())
        time.sleep(.05)

    def test_slow_bodies_cannot_block_input_or_stop(self):
        self.saturate()
        self.assertEqual(self.request('/api/bootstrap', method='GET', main=True)[0], 503)
        for _ in range(12):
            self.assertEqual(self.request()[0], 200)
        self.assertEqual(self.request('/api/robots/test/keyboard/stop', {'id': self.key.id})[0], 200)
        self.assertFalse(self.key.active)

    def test_slow_headers_cannot_block_input(self):
        self.saturate(headers=True)
        self.assertEqual(self.request('/api/bootstrap', method='GET', main=True)[0], 503)
        self.assertEqual(self.request()[0], 200)

    def test_head_input_and_stop_survive_main_lane_overload(self):
        from panel.head import HeadSession
        from test_panel import ready_status
        self.session.status.return_value = ready_status()
        self.session.head = HeadSession(self.session)
        self.session.head.id = 'head-test'
        self.session.head.active = True
        self.session.head.stdin = Mock()
        self.session.head.channel = Mock()
        self.app.sessions['test'] = self.session
        self.saturate()
        body = dict(id='head-test', seq=1, angles=[5,-5], sent_at=time.time())
        self.assertEqual(self.request('/api/robots/test/head/input',body)[0],200)
        body['seq'] = 2;body['angles'] = [90,0]
        self.assertEqual(self.request('/api/robots/test/head/input',body)[0],400)
        self.assertEqual(self.request('/api/robots/test/head/start',{})[0],404)
        self.assertEqual(self.request('/api/robots/test/head/stop',{'id':'old'})[0],400)
        self.assertTrue(self.session.head.active)
        self.assertEqual(self.request('/api/robots/test/head/stop',{'id':'head-test'})[0],200)
        self.assertFalse(self.session.head.active)

    def test_cors_token_and_allowlist(self):
        for route in ['/api/bootstrap', '/api/assistant/ask', '/api/sequences/save', '/api/robots/test/keyboard/start']:
            self.assertEqual(self.request(route)[0], 404)
        self.assertEqual(self.request(headers={'Origin': 'http://evil.invalid'})[0], 403)
        self.assertEqual(self.request(headers={'X-Pi-Token': 'wrong'})[0], 403)
        status, headers, _ = self.request(method='OPTIONS', headers={
            'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'content-type,x-pi-token'})
        self.assertEqual(status, 204)
        self.assertEqual(headers['Access-Control-Allow-Origin'], f'http://127.0.0.1:{self.server.server_port}')
        self.assertEqual(self.request(method='OPTIONS', headers={'Origin': 'http://evil.invalid'})[0], 403)

    def test_stale_and_oversized_input_rejected(self):
        self.assertEqual(self.request(body={'id': self.key.id, 'sent_at': time.time()-2, 'seq': 1})[0], 400)
        self.assertEqual(self.request(body={'text': 'x'*2048})[0], 400)
        self.key.stdin.write.assert_not_called()

    def test_server_checks_robot_even_when_page_poll_is_unavailable(self):
        self.session.status.return_value['fresh'] = False
        self.assertEqual(self.request()[0], 400)
        self.assertFalse(self.key.active)

    def test_wrong_session_cannot_stop_current_session(self):
        self.session.status.return_value['fresh'] = False
        self.assertEqual(self.request(body={'id': 'old', 'seq': 1, 'sent_at': time.time()})[0], 400)
        self.assertTrue(self.key.active)

    def test_low_missing_stale_and_invalid_battery_stop_input(self):
        battery = self.session.status.return_value['status']['telemetry']['battery']
        for value, age in [(24, 0), (None, 0), (85, 3), (float('nan'), 0), (85, float('nan'))]:
            with self.subTest(value=value, age=age):
                self.key.active = True
                battery.update(value=value, age=age)
                self.assertEqual(self.request()[0], 400)
                self.assertFalse(self.key.active)

    def test_slow_control_bodies_have_their_own_small_bound_and_expire(self):
        for _ in range(8):
            sock = socket.create_connection(self.server.control.server_address, timeout=2)
            self.sockets.append(sock)
            sock.sendall(f'POST /api/robots/test/keyboard/input HTTP/1.1\r\nHost: 127.0.0.1:{self.server.control.server_port}\r\nX-Pi-Token: test\r\nContent-Length: 1000\r\n\r\n'.encode())
        time.sleep(.05)
        self.assertEqual(self.request('/api/bootstrap', method='GET', main=True)[0], 200)
        self.assertEqual(self.request()[0], 503)
        time.sleep(.4)
        self.assertEqual(self.request()[0], 200)

    def test_shutdown_releases_control_port(self):
        address = self.server.control.server_address
        thread = self.server.control_thread
        self.server.server_close()
        self.assertFalse(thread.is_alive())
        with self.assertRaises(OSError):
            socket.create_connection(address, timeout=.2)

    def test_disconnect_releases_inactive_keyboard_and_old_session_reference(self):
        self.key.active = False
        self.app.sessions['test'] = self.session
        self.app.disconnect('test')
        self.assertNotIn('test', self.app.keyboards)
        self.assertNotIn('test', self.app.sessions)
        self.session.close.assert_called_once()

    def test_reconnect_releases_inactive_keyboard_even_if_new_connection_fails(self):
        self.app.store.robots.append(validate_robot({'id': 'test', 'host': '192.0.2.1'}))
        for fail in (False, True):
            with self.subTest(fail=fail):
                self.key.active = False
                self.app.keyboards['test'] = self.key
                self.app.sessions['test'] = self.session
                with patch('panel.app.Session') as factory:
                    if fail:
                        factory.return_value.connect.side_effect = RuntimeError('simulated connection failure')
                        with self.assertRaises(RuntimeError):
                            self.app.connect('test', {})
                        factory.return_value.close.assert_called_once()
                    else:
                        self.app.connect('test', {})
                self.assertNotIn('test', self.app.keyboards)
                self.assertFalse(self.app.control_operations)

    def test_keyboard_cleanup_error_still_closes_transport_and_releases_reservation(self):
        self.key.active = False
        self.app.sessions['test'] = self.session
        with patch.object(self.key, 'stop', side_effect=RuntimeError('closed stream')):
            with self.assertRaises(RuntimeError):
                self.app.disconnect('test')
        self.session.close.assert_called_once()
        self.assertNotIn('test', self.app.keyboards)
        self.assertFalse(self.app.control_operations)

    def test_localhost_page_origin_and_bootstrap_csp(self):
        self.assertEqual(self.request(headers={'Origin': f'http://localhost:{self.server.server_port}'})[0], 200)
        boot = json.loads(self.request('/api/bootstrap', method='GET', main=True)[2])
        self.assertEqual(boot['control_origin'], self.server.control_origin)
        status, headers, _ = self.request('/', method='GET', main=True)
        self.assertEqual(status, 200)
        self.assertIn(self.server.control_origin, headers['Content-Security-Policy'])
