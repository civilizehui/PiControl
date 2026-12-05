import http.client
import json
import unittest
from unittest.mock import patch,MagicMock
import launcher
from panel.version import VERSION

class LauncherTests(unittest.TestCase):
    def test_probe_uses_loopback_http_without_tls_or_proxy(self):
        connection=MagicMock();response=connection.getresponse.return_value
        response.status=200;response.read.return_value=json.dumps({'app':'pi-control','version':VERSION}).encode()
        with patch('launcher.http.client.HTTPConnection',return_value=connection) as factory:
            self.assertEqual(launcher.probe(18870)['app'],'pi-control')
        factory.assert_called_once_with('127.0.0.1',18870,timeout=.5)
        connection.request.assert_called_once_with('GET','/api/bootstrap');connection.close.assert_called_once()
    def test_probe_failure_closes_socket(self):
        for error in (OSError('offline'),http.client.RemoteDisconnected('closed')):
            connection=MagicMock();connection.request.side_effect=error
            with patch('launcher.http.client.HTTPConnection',return_value=connection):self.assertIsNone(launcher.probe(18870))
            connection.close.assert_called_once()
    def test_existing_correct_service_does_not_spawn(self):
        with patch('sys.argv',['launcher','--no-browser']),patch('launcher.probe',return_value={'app':'pi-control','version':VERSION}),patch('launcher.subprocess.Popen') as start:
            launcher.main();start.assert_not_called()
    def test_default_uses_native_window_with_existing_service(self):
        current = {'app': 'pi-control', 'version': VERSION}
        with patch('sys.argv', ['launcher', '--port', '18870']), patch('launcher.probe', return_value=current), \
                patch('panel.desktop.open_window', return_value=0) as show:
            self.assertEqual(launcher.main(), 0)
        self.assertEqual(show.call_args.args[0], 'http://127.0.0.1:18870')
    def test_existing_unrelated_or_old_service_is_not_reused(self):
        for result in ({'version':'0.5.1'},{'app':'unrelated','version':VERSION}):
            with patch('sys.argv',['launcher','--no-browser']),patch('launcher.probe',return_value=result),patch('launcher.subprocess.Popen') as start:
                with self.assertRaises(RuntimeError):launcher.main()
                start.assert_not_called()
