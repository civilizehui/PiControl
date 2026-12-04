import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch,MagicMock
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'remote'))
import bindings
from panel.app import App,motion_reasons
from panel.model import Store
from test_panel import ready_status

class BindingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.path=self.root/'custom_action.yaml'
        self.data=[{'production_type':'other','policy_change_config':[{'name':'other','key':'A'}]},
                   {'production_type':'custom','policy_change_config':[{'name':'first','key':'x','remark':'动作一'},{'name':'second','key':'null'}],
                    'multi_waypoint_config':[{'name':'wave','key':'rt+a'}],'series_waypoint_config':[], 'untouched':{'setting':True}}]
        self.path.write_text(yaml.safe_dump(self.data,allow_unicode=True,sort_keys=False))
        (self.root/'base_policy.yaml').write_text(yaml.safe_dump({'policy_change_config':[{'name':name,'remark':'动作 '+name} for name in ('first','second','third')]}))
        (self.root/'base_waypoint.yaml').write_text(yaml.safe_dump({'multi_waypoint_config':[{'name':'wave'}],'series_waypoint_config':[{'name':'climb'}]}))
        self.identity={'id':'boot:100:200','birth':time.time()-30};os.utime(self.path,(time.time()-100,time.time()-100))
    def tearDown(self):self.temp.cleanup()
    def info(self,identity=None):return bindings.snapshot(self.path,'custom',identity or self.identity)[0]
    def save(self,name,key,revision=None):return bindings.save(self.path,'custom',name,key,revision or self.info()['revision'],self.identity)
    def test_assign_modify_release_and_reuse_key_preserves_other_sections(self):
        original=self.path.read_bytes();base=(self.root/'base_policy.yaml').read_bytes()
        receipt=self.save('second','rt+y');self.assertTrue(receipt['changed'])
        self.assertEqual((Path(receipt['backup'])/self.path.name).read_bytes(),original)
        self.save('second','LT+B');self.assertEqual(self.info()['bindings']['second'],'LT+B')
        self.save('first','');self.save('third','X')
        info=self.info();self.assertEqual(info['bindings']['first'],'');self.assertEqual(info['bindings']['third'],'X')
        self.assertEqual(set(info['pending']),{'first','second','third'})
        changed=yaml.safe_load(self.path.read_text());self.assertEqual(changed[0],self.data[0]);self.assertEqual(changed[1]['untouched'],self.data[1]['untouched'])
        self.assertEqual((self.root/'base_policy.yaml').read_bytes(),base)
    def test_conflicts_and_system_keys_rejected_without_writes(self):
        original=self.path.read_bytes()
        for key in ('X','LT+RT+B','LT+RT+RB','CENTER','LT+RT+START','X+X','LT+NOPE'):
            with self.subTest(key=key),self.assertRaises(ValueError):self.save('second',key)
        self.assertEqual(self.path.read_bytes(),original);self.assertFalse(bindings.journal_path(self.path).exists())
    def test_optimistic_revision_prevents_stale_write(self):
        old=self.info()['revision'];self.save('second','LT+A')
        with self.assertRaisesRegex(ValueError,'配置已变化'):self.save('third','LT+B',old)
        self.assertNotIn('third',self.info()['bindings'])
    def test_unknown_action_cannot_be_registered(self):
        with self.assertRaisesRegex(ValueError,'不存在'):self.save('not-in-catalog','LT+A')
    def test_restart_required_and_only_changed_actions_blocked(self):
        self.save('second','LT+A')
        actions=[dict(id=n,sequence_supported=True) for n in ('first','second','wave')]
        with patch.object(bindings,'controller_identity',return_value=self.identity):bindings.annotate(self.path,'custom',actions)
        self.assertNotIn('blocked_reason',actions[0]);self.assertTrue(actions[1]['binding_pending']);self.assertFalse(actions[1]['sequence_supported'])
        restart={'id':'boot:101:300','birth':time.time()+10}
        self.assertEqual(self.info(restart)['pending'],{})
        # A new process that started before the write cannot clear pending changes.
        self.assertIn('second',self.info({'id':'boot:101:300','birth':time.time()-10})['pending'])
    def test_roundtrip_to_original_mapping_clears_pending(self):
        self.save('first','LT+X');self.save('first','X');self.assertEqual(self.info()['pending'],{})
    def test_noop_does_not_create_backup(self):
        result=self.save('first',' x ');self.assertFalse(result['changed']);self.assertFalse((self.root/'.pi-panel-binding-backups').exists())
    def test_scalar_edit_preserves_comments(self):
        self.path.write_text(self.path.read_text().replace('key: x','key: x # preserve me'))
        os.utime(self.path,(time.time()-100,time.time()-100));self.save('first','LT+X');self.assertIn('# preserve me',self.path.read_text())
    def test_external_edit_after_process_start_requires_reload(self):
        self.path.write_text(self.path.read_text()+'\n# external change\n')
        with self.assertRaisesRegex(ValueError,'其他程序修改'):self.save('second','LT+A')
    def test_failed_config_commit_retains_original_and_recoverable_backup(self):
        original=self.path.read_bytes();real=bindings.atomic_write
        def interrupted(path,raw):
            if path==self.path:raise OSError('simulated disk failure')
            return real(path,raw)
        with patch.object(bindings,'atomic_write',side_effect=interrupted),self.assertRaises(OSError):self.save('second','LT+A')
        self.assertEqual(self.path.read_bytes(),original);self.assertEqual(self.info()['pending'],{})
        self.assertEqual(next((self.root/'.pi-panel-binding-backups').glob('*/custom_action.yaml')).read_bytes(),original)
    def test_empty_section_and_new_action_insertion(self):
        self.save('climb','LT+LB');self.assertEqual(self.info()['bindings']['climb'],'LT+LB')
    def test_duplicate_names_and_yaml_fields_rejected(self):
        with self.assertRaises(ValueError):bindings.load('x: 1\nx: 2\n')
        bad=copy.deepcopy(self.data);bad[1]['multi_waypoint_config'].append({'name':'first','key':'Y'})
        with self.assertRaises(ValueError):bindings.section_of(bad,'custom')
    def test_process_identity_or_base_file_change_invalidates_revision(self):
        original=self.info()['revision'];(self.root/'base_policy.yaml').write_text((self.root/'base_policy.yaml').read_text()+'# changed\n')
        self.assertNotEqual(original,self.info()['revision'])
        self.assertNotEqual(self.info()['revision'],self.info({'id':'new','birth':time.time()+10})['revision'])

    def test_batch_swap_and_release_commit_once(self):
        original=self.path.read_bytes();real=bindings.atomic_write;writes=[]
        def track(path,raw):
            if path==self.path:writes.append(raw)
            return real(path,raw)
        changes=[dict(action='first',key='RT+A'),dict(action='wave',key='X'),dict(action='second',key='LT+B')]
        with patch.object(bindings,'atomic_write',side_effect=track):
            result=bindings.save_batch(self.path,'custom',changes,self.info()['revision'],self.identity)
        self.assertEqual(len(writes),1)
        self.assertEqual((Path(result['backup'])/self.path.name).read_bytes(),original)
        self.assertEqual(self.info()['bindings'],{'first':'RT+A','second':'LT+B','wave':'X'})
        self.assertEqual(set(self.info()['pending']),{'first','second','wave'})
        self.assertEqual(len(list((self.root/'.pi-panel-binding-backups').iterdir())),1)
        bindings.save_batch(self.path,'custom',[dict(action='first',key=''),dict(action='second',key='RT+A')],self.info()['revision'],self.identity)
        self.assertEqual(self.info()['bindings']['second'],'RT+A')

    def test_batch_invalid_or_conflicting_changes_never_partially_write(self):
        original=self.path.read_bytes()
        for changes in [[],[dict(action='second',key='LT+B'),dict(action='third',key='X')],
                        [dict(action='second',key='LT+B'),dict(action='first',key='CENTER')],
                        [dict(action='second',key='LT+B'),dict(action='absent',key='Y')],
                        [dict(action='second',key='LT+B'),dict(action='second',key='Y')],
                        [dict(action='second',key=['X'])]]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                bindings.save_batch(self.path,'custom',changes,self.info()['revision'],self.identity)
            self.assertEqual(self.path.read_bytes(),original)
            self.assertFalse(bindings.journal_path(self.path).exists())

    def test_failed_batch_retains_entire_original_and_pending_baseline(self):
        original=self.path.read_bytes();real=bindings.atomic_write
        def fail(path,raw):
            if path==self.path:raise OSError('disk full')
            return real(path,raw)
        with patch.object(bindings,'atomic_write',side_effect=fail),self.assertRaises(OSError):
            bindings.save_batch(self.path,'custom',[dict(action='first',key='RT+A'),dict(action='wave',key='X')],self.info()['revision'],self.identity)
        self.assertEqual(self.path.read_bytes(),original);self.assertEqual(self.info()['pending'],{})

    def test_batch_can_revert_pending_changes_to_original_mapping(self):
        original=self.info()['bindings']
        bindings.save_batch(self.path,'custom',[dict(action='first',key='RT+A'),dict(action='wave',key='X')],self.info()['revision'],self.identity)
        bindings.save_batch(self.path,'custom',[dict(action=n,key=k) for n,k in original.items()],self.info()['revision'],self.identity)
        self.assertEqual(self.info()['pending'],{})

class BindingAppTests(unittest.TestCase):
    def test_pending_binding_guard_affects_only_requested_action(self):
        actions=[dict(id='pending',bound=True,missing=False,kind='policy',blocked_reason='待重启'),dict(id='ok',bound=True,missing=False,kind='policy')]
        self.assertIn('待重启',motion_reasons(ready_status(),actions,[{'kind':'action','action':'pending'}]))
        self.assertEqual(motion_reasons(ready_status(),actions,[{'kind':'action','action':'ok'}]),[])
    def test_failed_rpc_releases_reservation_and_keeps_inventory(self):
        with tempfile.TemporaryDirectory() as d:
            app=App(Store(d));app.store.robots[0]['gamepad_only']=False
            session=MagicMock();session.rpc.side_effect=RuntimeError('conflict');app.sessions['robot139']=session
            with self.assertRaises(RuntimeError):app.bindings('robot139',{'action':'a','key':'X','revision':'old'})
            self.assertNotIn('robot139',app.control_operations)
    def test_active_task_prevents_binding_write(self):
        with tempfile.TemporaryDirectory() as d:
            app=App(Store(d));app.store.robots[0]['gamepad_only']=False;session=MagicMock();app.sessions['robot139']=session
            app.tasks['active']={'robot':'robot139','state':'running'}
            with self.assertRaisesRegex(ValueError,'占用'):app.bindings('robot139',{'action':'a','key':'X','revision':'old'})
            session.rpc.assert_not_called()
