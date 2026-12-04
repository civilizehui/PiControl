import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock
import yaml

MODULE = Path(__file__).resolve().parents[1]/"remote/inventory.py"
spec = importlib.util.spec_from_file_location("inventory_under_test", MODULE)
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)


class InventoryTests(unittest.TestCase):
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
