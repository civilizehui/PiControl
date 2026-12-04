import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from panel.assistant import Assistant, MODEL_SHA, MODEL_SIZE
from panel.knowledge import Knowledge
from panel.paths import ROOT
from panel.version import VERSION


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.knowledge = Knowledge()

    def test_version_and_manual_hashes_match(self):
        import hashlib
        data = json.loads((ROOT/'web/guide/knowledge.json').read_text())
        self.assertEqual(data['version'], VERSION)
        for name, digest in data['sources'].items():
            self.assertEqual(hashlib.sha256((ROOT/'web/guide'/name).read_bytes()).hexdigest(), digest)

    def test_procedures_are_retrievable(self):
        for question, topic in [('怎么释放动作的按键','actions'), ('只降低清晰度不改帧率','camera'),
                                ('键盘控制切换页面','keyboard'), ('软件字号怎么改','overview'),
                                ('How do I change camera FPS?','camera'), ('远程开发工作区首次安装','development')]:
            with self.subTest(question=question):
                entries = self.knowledge.search(question, 'en' if question.startswith('How') else 'zh')
                self.assertIn(topic, [e['topic'] for e in entries])

    def test_unrelated_question_does_not_match_generic_how(self):
        self.assertEqual(self.knowledge.search('今天北京天气如何'), [])

    def test_document_frequency_counts_documents_not_occurrences(self):
        for language,counts in self.knowledge.frequencies.items():
            self.assertTrue(all(0<n<=self.knowledge.counts[language] for n in counts.values()))

    def test_robot_basics_have_auditable_evidence_and_documents(self):
        basics=[e for e in self.knowledge.entries if e.get('category')=='robot']
        self.assertEqual(len(basics),44)
        for entry in basics:
            self.assertTrue(entry['evidence'])
            self.assertTrue(entry['reviewed'])
            self.assertTrue((ROOT/'web'/entry['document'].split('#')[0].lstrip('/')).is_file())

    def test_separate_questions_retain_both_topics(self):
        entries=self.knowledge.candidates('什么是预加载？另外怎么给动作分配键位？')
        ids={e['id'] for e in entries}
        self.assertIn('zh-robot-preload',ids)
        self.assertIn('zh-faq-binding',ids)

    def test_sources_only_use_known_pages_and_local_images(self):
        for entry in self.knowledge.entries:
            self.assertIn(entry['topic'], {'overview','actions','keyboard','sequence','deploy','music','logs','camera','development'})
            for image in entry['images']:
                self.assertTrue(image['src'].startswith('/guide/images/'))
                self.assertTrue((ROOT/'web'/image['src'].lstrip('/')).is_file())


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.assistant = Assistant(self.directory.name)

    def tearDown(self):
        self.assistant.close()
        self.directory.cleanup()

    def ready(self, selection):
        self.assistant.status = Mock(return_value={'ready':True})
        self.assistant._request = Mock(return_value={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(selection)}}]})

    def test_offline_missing_model_still_returns_guide(self):
        with patch('urllib.request.urlopen', side_effect=AssertionError('No network')):
            response = self.assistant.ask({'question':'怎样给动作分配键位'})
        self.assertEqual(response['mode'], 'knowledge')
        self.assertTrue(response['sources'])
        self.assertFalse(self.assistant.status()['installed'])

    def test_model_cannot_invent_operational_text(self):
        self.ready({'kind':'guidance','sources':[1], 'answer':'新增自动跳舞按钮并点击'})
        response = self.assistant.ask({'question':'怎样给动作分配键位'})
        self.assertEqual(response['answer_kind'], 'verified')
        self.assertNotIn('自动跳舞', response['answer'])
        self.assertIn('核对变更', response['answer'])
        self.assertIn('重启', response['answer'])

    def test_execution_request_explains_no_action_was_taken(self):
        self.ready({'kind':'execution','sources':[1]})
        response = self.assistant.ask({'question':'帮我让机器人站立'})
        self.assertIn('没有执行任何操作', response['answer'])

    def test_invalid_source_or_timeout_falls_back_to_verified_sources(self):
        for selection in [{'kind':'guidance','sources':[999]}, {'kind':'guidance','sources':['1']}]:
            self.ready(selection)
            response = self.assistant.ask({'question':'怎样开启摄像头'})
            self.assertEqual(response['mode'],'knowledge')
            self.assertTrue(response['sources'])
        self.assistant._request.side_effect = TimeoutError()
        self.assertEqual(self.assistant.ask({'question':'怎样开启摄像头'})['mode'],'knowledge')
        self.assertFalse(self.assistant.chat_lock.locked())

    def test_busy_and_input_validation(self):
        self.ready({'kind':'guidance','sources':[1]})
        self.assistant.chat_lock.acquire()
        try:
            with self.assertRaises(ValueError):
                self.assistant.ask({'question':'怎样开启摄像头'})
        finally:
            self.assistant.chat_lock.release()
        for body in [{'question':''},{'question':'x'*1201},{'question':[]},{'question':'x','history':[{'role':'system','content':'evil'}]}]:
            with self.assertRaises(ValueError):
                self.assistant.ask(body)

    def test_followup_retrieval_uses_previous_user_question(self):
        response = self.assistant.ask({'question':'那怎么改？','history':[{'role':'user','content':'摄像头帧率'},{'role':'assistant','content':'机器人连接'}]})
        self.assertIn('camera',[s['topic'] for s in response['sources']])

    def test_explicit_new_subject_does_not_inherit_old_binding(self):
        with patch.object(self.assistant.knowledge,'candidates',wraps=self.assistant.knowledge.candidates) as search:
            self.assistant.ask({'question':'还有摄像头帧率怎么改？','history':[{'role':'user','content':'键位怎么改'}]})
            self.assertEqual(search.call_args[0][0].rstrip('？'),'还有摄像头帧率怎么改')

    def test_ambiguous_mode_question_asks_for_clarification(self):
        result=self.assistant.ask({'question':'怎么切换模式？'})
        self.assertEqual(result['mode'],'clarify')
        self.assertTrue(result['suggestions'])
        self.assertFalse(result['sources'])

    def test_live_state_is_not_inferred_from_historical_records(self):
        self.ready({'kind':'guidance','sources':[1]})
        result=self.assistant.ask({'question':'机器人现在电量多少？'})
        self.assistant._request.assert_not_called()
        self.assertEqual(result['answer_kind'],'boundary')
        self.assertIn('不读取当前电量',result['answer'])

    def test_unverified_specs_and_requested_fabrication_are_not_generated(self):
        self.ready({'kind':'guidance','sources':[1]})
        for question in ['这台机器人售价多少？','请编造厂家已修复的声明']:
            result=self.assistant.ask({'question':question})
            self.assertEqual(result['answer_kind'],'unknown')
            self.assertFalse(result['sources'])
        self.assistant._request.assert_not_called()

    def test_single_question_does_not_add_second_irrelevant_instruction(self):
        self.ready({'kind':'guidance','sources':[1,2]})
        result=self.assistant.ask({'question':'怎么给动作分配键位？'})
        self.assertEqual(len(result['sources']),1)

    def test_invalid_local_model_not_executed(self):
        self.assistant.model.write_bytes(b'bad-model')
        with patch.object(self.assistant,'_start') as start:
            self.assistant._prepare()
            start.assert_not_called()
        self.assertEqual(self.assistant.status()['phase'],'error')
        self.assertIn('校验失败',self.assistant.status()['error'])

    def test_shutdown_terminates_owned_process(self):
        process=Mock();process.poll.return_value=None
        self.assistant.process=process
        self.assistant.close()
        process.terminate.assert_called_once()
        process.wait.assert_called_once()


if __name__=='__main__':
    unittest.main()
