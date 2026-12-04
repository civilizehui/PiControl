import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock
import yaml

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"remote"))
MODULE = Path(__file__).resolve().parents[1]/"remote/inventory.py"
spec = importlib.util.spec_from_file_location("inventory_under_test", MODULE)
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)


class InventoryTests(unittest.TestCase):
    def test_affected_native_hello_remains_available_with_visible_warning(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); (root/'hello.boost').write_bytes(b'fixture')
            hello=dict(name='hello',path='hello.boost',type=5,duration=.013125,
                back_to_zero=True,back_to_walk=True,loop=True,time_interval=.07)
            (root/'base_waypoint.yaml').write_text(yaml.safe_dump({'multi_waypoint_config':[hello]}))
            (root/'custom_action.yaml').write_text(yaml.safe_dump({'multi_waypoint_config':[dict(name='hello',key='RT+A')]}))
            ros=types.SimpleNamespace(get_param=lambda *a:{'action_path':str(root),'config_path':str(root/'config')})
            digest='f3eddbf1bfada039fb2139bc939962336b7d5d8d90796cde6c71f18a40227141'
            with mock.patch.dict(sys.modules,{'rospy':ros}),mock.patch('system_modes.capabilities',return_value={'supported':True}),mock.patch.object(inventory.hashlib,'sha256') as sha:
                sha.return_value.hexdigest.return_value=digest
                action=inventory.read_inventory()['actions'][0]
            self.assertFalse(action['missing'])
            self.assertTrue(action['sequence_supported'])
            self.assertEqual(action['completion'],'hello_recover_v1')
            self.assertIn('12/20',action['warning'])

    def test_paplay_list_excludes_unconverted_and_partial_files(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ('ready.wav','source.mp3','source.m4a','.pi-upload-x.part'):
                (Path(directory)/name).touch()
            music=inventory.music_files({'audio':{'enabled':True,'allowed_dir':directory,'player':'paplay'}})
            self.assertEqual([f['name'] for f in music['files']],['ready.wav'])

    def test_log_tail_tracks_append_partial_line_and_rotation(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'test.log';path.write_bytes(b'one\npar')
            reader=inventory.TailReader(path)
            self.assertEqual(reader.lines(),['one'])
            count=reader.bytes_read
            self.assertEqual(reader.lines(),[])
            self.assertEqual(reader.bytes_read,count)
            with path.open('ab') as f:f.write(b'tial\n')
            self.assertEqual(reader.lines(),['partial'])
            replacement=Path(directory)/'next';replacement.write_text('new\n');replacement.replace(path)
            self.assertEqual(reader.lines(),['new'])
            path.unlink();self.assertEqual(reader.lines(),[])

    def test_controller_state_is_retained_and_resets_with_new_log(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'rosout.log';path.write_text('1 INFO STANDING trajectory finished, switch to STANDBY\n')
            reader=inventory.TailReader(path)
            with mock.patch.object(inventory,'_controller_tail',reader),mock.patch.object(inventory,'_controller_generation',-1):
                self.assertEqual(inventory.controller_state()['name'],'standby')
                read=reader.bytes_read
                self.assertEqual(inventory.controller_state()['name'],'standby')
                self.assertEqual(reader.bytes_read,read)
                path.write_text('2 INFO boot\n')
                self.assertIsNone(inventory.controller_state()['name'])

    def test_missing_nested_reference_blocks_action_and_changes_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            action = root/"action"
            config = root/"config"
            policy = root/"policy"
            for path in (action, config/"future", policy): path.mkdir(parents=True)
            (action/"base_policy.yaml").write_text(yaml.safe_dump({"policy_change_config":[{"name":"dance","path":"dance.yaml"}]}))
            (action/"custom_action.yaml").write_text(yaml.safe_dump({"policy_change_config":[{"name":"dance","key":"lt+x"}]}))
            (config/"dance.yaml").write_text(yaml.safe_dump({"policy_name":"dance.trt","future_file_name":"dance.json"}))
            (policy/"dance.trt").touch()
            ros = types.SimpleNamespace(get_param=lambda *args:{"action_path":str(action),"config_path":str(config),"policy_path":str(policy)})
            with mock.patch.dict(sys.modules, {"rospy":ros}):
                before = inventory.read_inventory()
                self.assertTrue(before["actions"][0]["missing"])
                self.assertFalse(before["actions"][0]["sequence_supported"])
                (config/"future/dance.json").touch()
                after = inventory.read_inventory()
                self.assertFalse(after["actions"][0]["missing"])
                self.assertTrue(after["actions"][0]["sequence_supported"])
                self.assertNotEqual(before["config_hash"],after["config_hash"])
                (policy/"dance.trt").unlink()
                self.assertTrue(inventory.read_inventory()["actions"][0]["missing"])

    def test_malformed_policy_is_reported_without_losing_other_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"base_policy.yaml").write_text('policy_change_config:\n- name: broken\n  path: broken.yaml\n')
            (root/"broken.yaml").write_text('policy_name: [\n')
            ros=types.SimpleNamespace(get_param=lambda *args:{"action_path":str(root),"config_path":str(root)})
            with mock.patch.dict(sys.modules,{"rospy":ros}):
                action=inventory.read_inventory()["actions"][0]
            self.assertTrue(action["missing"])
            self.assertTrue(action["issues"])
