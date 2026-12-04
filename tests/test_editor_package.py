"""Check runtime archive boundaries and installer integrity pins."""
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prepare_editor', ROOT/'packaging/prepare_editor.py')
editor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(editor)


class EditorPackageTests(unittest.TestCase):
    def test_required_mit_sdk_is_kept_and_service_components_are_excluded(self):
        self.assertFalse(editor.excluded('lib/vscode/node_modules/@github/copilot-sdk/dist/index.js'))
        for name in ('lib/vscode/extensions/copilot/package.json',
                     'lib/vscode/node_modules/@vscode/copilot-api/package.json',
                     'lib/vscode/node_modules/@github/copilot-sdk-linux-x64/copilot-sdk/runtime.node'):
            self.assertTrue(editor.excluded(name), name)

    def test_installer_pins_match_packaged_archives(self):
        spec = importlib.util.spec_from_file_location('remote_development', ROOT/'remote/development.py')
        remote = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(remote)
        manifest = json.loads((ROOT/'editor_runtime/manifest.json').read_text())
        for arch, item in manifest.items():
            self.assertEqual(remote.DIGESTS[arch], item['sha256'])
            path = ROOT/'editor_runtime'/item['file']
            self.assertEqual(path.stat().st_size, item['bytes'])
            with path.open('rb') as stream:
                self.assertEqual(hashlib.file_digest(stream, 'sha256').hexdigest(), item['sha256'])
