import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from panel.app import App
from panel.model import Store
from server import Handler


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.app = App(Store(cls.temp.name))
        cls.server.csrf = "test-only-token"
        cls.url = "http://127.0.0.1:"+str(cls.server.server_port)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.server.app.close()
        cls.temp.cleanup()

    def test_mutation_without_page_token_rejected(self):
        req=Request(self.url+"/api/robots",data=b'{"host":"192.168.1.140"}',headers={"Content-Type":"application/json"})
        with self.assertRaises(HTTPError) as error: urlopen(req)
        self.assertEqual(error.exception.code,403)

    def test_foreign_origin_and_host_rejected(self):
        for headers in ({"Origin":"https://example.com"},{"Host":"attacker.invalid"}):
            with self.subTest(headers=headers), self.assertRaises(HTTPError) as error:
                urlopen(Request(self.url+"/api/bootstrap",headers=headers))
            self.assertEqual(error.exception.code,403)

    def test_live_route_and_invalid_cursor(self):
        with urlopen(self.url+'/api/live?logs_after=0') as response:
            state=json.load(response)
        self.assertIn('log_cursor',state)
        self.assertNotIn('reference_actions',state)
        with self.assertRaises(HTTPError) as error:urlopen(self.url+'/api/live?logs_after=bad')
        self.assertEqual(error.exception.code,400)

    def test_saved_sequence_and_offline_execution_guard(self):
        body={"id":"test-only-sequence","name":"测试序列","steps":[{"id":"a","kind":"stand"},{"id":"b","kind":"crouch"}]}
        req=Request(self.url+"/api/sequences/save",data=json.dumps(body).encode(),headers={"Content-Type":"application/json","X-Pi-Token":self.server.csrf})
        with urlopen(req) as response:
            result=json.load(response)
        self.assertEqual(result["sequence"]["name"],"测试序列")
        req=Request(self.url+"/api/tasks/run",data=json.dumps({"targets":["robot139"],"steps":body["steps"],"site_ready":True}).encode(),headers={"Content-Type":"application/json","X-Pi-Token":self.server.csrf})
        with self.assertRaises(HTTPError) as error: urlopen(req)
        self.assertEqual(error.exception.code,400)
        self.assertEqual(self.server.app.tasks,{})

    def test_static_cache_revalidation_and_javascript_mime(self):
        with urlopen(self.url+'/app.js') as response:
            etag=response.headers['ETag']
            self.assertIn('javascript',response.headers['Content-Type'])
            self.assertIn('blob:',response.headers['Content-Security-Policy'])
            self.assertGreater(len(response.read()),100)
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.url+'/app.js',headers={'If-None-Match':etag}))
        self.assertEqual(error.exception.code,304)
        self.assertEqual(error.exception.read(),b'')
        with urlopen(self.url+'/api/bootstrap') as response:
            bootstrap=json.load(response)
            self.assertEqual(bootstrap['app'],'pi-control')
            self.assertEqual(response.headers['Cache-Control'],'no-store')


if __name__ == "__main__":
    unittest.main()
