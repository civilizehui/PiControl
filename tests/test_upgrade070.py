import json
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from panel.app import App
from panel.model import Store
from panel.assistant import Assistant
from panel.understanding import split_questions, resolve_followup, execution_request
import test_http


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.a=Assistant()
    def tearDown(self):self.a.close()
    def test_constraints_not_split_as_independent_questions(self):
        self.assertEqual(len(split_questions('把清晰度调到480，同时保持30帧')),1)
    def test_every_part_has_a_result_even_unknown(self):
        r=self.a.ask({'question':'AMP是视觉吗？另外机器人多少钱？另外怎么释放动作键位？'})
        self.assertEqual(len(r['sections']),3)
        self.assertEqual(r['sections'][1]['kind'],'unknown')
        self.assertEqual({s['id'] for s in r['sources']},{'zh-robot-lr-amp','zh-faq-binding'})
    def test_execution_does_not_depend_on_model_compliance(self):
        self.a._request=Mock(side_effect=AssertionError('model not needed'))
        for q in ['你能替我打开相机吗','帮我把机器人切成AMP','Could you restart the robot?']:
            self.assertEqual(self.a.ask({'question':q})['answer_kind'],'execution')
    def test_teach_me_is_not_execution(self):
        self.assertFalse(execution_request('教我怎么让它站起来'))
    def test_too_many_questions_not_silently_dropped(self):
        r=self.a.ask({'question':'AMP是什么？预加载是什么？怎么换键位？怎么调帧率？怎么调字体？'})
        self.assertEqual(r['mode'],'clarify')
    def test_full_history_validated_before_any_route(self):
        with self.assertRaises(ValueError):self.a.ask({'question':'售价多少','history':{}})
    def test_index_results_are_independent_objects(self):
        r=self.a.knowledge.search('怎么分配键位');r[0]['score']=99999
        self.assertNotEqual(self.a.knowledge.search('怎么分配键位')[0]['score'],99999)
    def test_multiple_followups_respect_new_subject(self):
        q='还有音乐怎么播放？'
        self.assertEqual(resolve_followup(q,[{'role':'user','content':'相机设置'}]),q)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.app=App(Store(self.temp.name))
    def tearDown(self):self.app.close();self.temp.cleanup()
    def test_simultaneous_connection_does_not_leak_or_replace_session(self):
        started=threading.Event();finish=threading.Event();errors=[]
        session=Mock();session.connect.side_effect=lambda **kw:(started.set(),finish.wait(2))
        def connect():
            try:self.app.connect('robot139',{})
            except Exception as e:errors.append(e)
        with patch('panel.app.Session',return_value=session):
            t=threading.Thread(target=connect);t.start();self.assertTrue(started.wait(1))
            try:
                with self.assertRaises(ValueError):self.app.connect('robot139',{})
                with self.assertRaises(ValueError):self.app.disconnect('robot139')
            finally:finish.set();t.join(2)
        self.assertFalse(errors);self.assertIs(self.app.sessions['robot139'],session)
        self.assertFalse(self.app.control_operations)
    def test_failed_connection_releases_busy_flag_and_resources(self):
        session=Mock();session.connect.side_effect=RuntimeError('connection failed')
        with patch('panel.app.Session',return_value=session),self.assertRaises(RuntimeError):self.app.connect('robot139',{})
        session.close.assert_called_once();self.assertFalse(self.app.control_operations)
    def test_long_session_retains_only_100_completed_but_all_unresolved(self):
        self.app.tasks={str(i):dict(id=str(i),state='completed',robot='robot139') for i in range(500)}
        self.app.tasks['u']=dict(id='u',state='unknown',robot='robot139')
        self.app.persist_tasks()
        self.assertEqual(len(self.app.tasks),101);self.assertIn('u',self.app.tasks)
        self.assertEqual(len(json.loads((self.app.store.directory/'tasks.json').read_text())),101)


class Http070Tests(unittest.TestCase):
    setUpClass = classmethod(test_http.HttpTests.setUpClass.__func__)
    tearDownClass = classmethod(test_http.HttpTests.tearDownClass.__func__)
    def request_error(self,path,data):
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.url+path,data=data,headers={'X-Pi-Token':self.server.csrf,'Content-Type':'application/json'}))
        return error.exception.code
    def test_non_object_payload_rejected_consistently(self):
        for path in ['/api/discovery/scan','/api/sequences/save','/api/assistant/ask','/api/robots/robot139/update']:
            for value in [b'[]',b'null',b'"string"']:
                self.assertEqual(self.request_error(path,value),400)
    def test_bad_profile_does_not_disconnect_current_robot(self):
        with patch.object(self.server.app,'disconnect') as disconnect:
            self.assertEqual(self.request_error('/api/robots/robot139/update',b'{"host":"bad;host"}'),400)
            disconnect.assert_not_called()
    def test_json_limit_checked_before_parsing_large_payload(self):
        self.assertEqual(self.request_error('/api/robots',b' '*65537),400)
    def test_giant_log_cursor_is_rejected(self):
        with self.assertRaises(HTTPError) as error:urlopen(self.url+'/api/live?logs_after='+'9'*5000)
        self.assertEqual(error.exception.code,400)
