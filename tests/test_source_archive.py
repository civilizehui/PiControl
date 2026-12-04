import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

spec = importlib.util.spec_from_file_location('source_archive', Path(__file__).resolve().parents[1]/'packaging/source_archive.py')
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)


class SourceArchiveTests(unittest.TestCase):
    def test_new_runtime_modules_and_entry_assets_are_not_lost(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for folder in archive.RUNTIME_DIRS: (root/folder).mkdir()
            for name in ['panel/head.py', 'panel/audio.py', 'remote/head_control.py', 'web/head.js']:
                (root/name).write_text('fixture')
            (root/'web/index.html').write_text('<script src="head.js"></script>')
            previous = root/'previous.zip'
            with zipfile.ZipFile(previous, 'w') as z: z.writestr('old/web/index.html', 'old')
            paths = archive.source_paths(root, previous)
            archive.validate_resources(root, paths)
            self.assertIn('panel/head.py', paths)
            self.assertIn('web/head.js', paths)
            with self.assertRaisesRegex(ValueError, 'Missing web'): archive.validate_resources(root, ['web/index.html'])

    def test_private_and_generated_paths_are_excluded(self):
        for name in ['data/robots.json', '.build/executable', 'panel/__pycache__/app.pyc',
                     '/absolute/file', '../outside', 'models/weights.gguf', 'secret.pem']:
            with self.subTest(name=name): self.assertFalse(archive.allowed(name))
        self.assertTrue(archive.allowed('panel/app.py'))
