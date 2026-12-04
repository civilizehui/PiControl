import hashlib
import io
import os
from pathlib import Path
import tempfile
import tracemalloc
import unittest
from unittest.mock import patch
import zipfile
from panel import paths
from panel.app import App
from panel.model import Store
from panel.packages import Packages,file_sha256

class ReleaseTests(unittest.TestCase):
    def test_user_data_locations(self):
        with patch.object(paths,'PACKAGED',True),patch.dict(os.environ,{},clear=True):
            with patch.object(paths.sys,'platform','win32'):
                self.assertEqual(paths.data_directory(),Path.home()/'AppData/Local/PiControl')
                with patch.dict(os.environ,{'LOCALAPPDATA':'/tmp/user'}):self.assertEqual(paths.data_directory(),Path('/tmp/user/PiControl'))
            with patch.object(paths.sys,'platform','linux'),patch.dict(os.environ,{'XDG_DATA_HOME':'/tmp/xdg'}):
                self.assertEqual(paths.data_directory(),Path('/tmp/xdg/pi-control'))
            with patch.dict(os.environ,{'PI_PANEL_DATA_DIR':'/tmp/自定义'}):self.assertEqual(paths.data_directory(),Path('/tmp/自定义'))

    def test_fresh_packaged_install_has_no_real_robot(self):
        with tempfile.TemporaryDirectory() as d,patch('panel.model.PACKAGED',True):
            self.assertEqual(Store(d).robots,[])

    def test_zip_rejects_windows_paths_and_aliases(self):
        for names in [('C:/outside.txt',),('C:outside.txt',),('a/NUL.txt',),('a./x.txt',),('a/x.txt','A/X.txt'),('../out.txt',),('a\\x.txt',)]:
            with self.subTest(names=names),tempfile.TemporaryDirectory() as d:
                data=io.BytesIO()
                with zipfile.ZipFile(data,'w') as z:
                    for name in names:z.writestr(name,'test')
                packages=Packages(d)
                with self.assertRaises(ValueError):packages.import_zip('a.zip',data.getvalue())
                self.assertEqual(list(packages.root.iterdir()),[])

    def test_hash_memory_bounded_and_digest_identical(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'large.onnx';chunk=b'large-model-data'*65536
            expected=hashlib.sha256()
            with p.open('wb') as f:
                for _ in range(32):f.write(chunk);expected.update(chunk)
            tracemalloc.start()
            try:
                self.assertEqual(file_sha256(p),expected.hexdigest())
                self.assertLess(tracemalloc.get_traced_memory()[1],3*1024*1024)
            finally:tracemalloc.stop()

    def test_live_history_limit_retains_all_active_tasks(self):
        with tempfile.TemporaryDirectory() as d:
            app=App(Store(d))
            app.tasks={str(i):{'id':str(i),'robot':'robot139','state':'completed','created':i,'events':[1,2]} for i in range(350)}
            app.tasks['active']={'id':'active','robot':'robot139','state':'running','created':0,'events':[1]}
            state=app.state(light=True)
            self.assertEqual(len(state['tasks']),101)
            self.assertEqual(state['tasks'][0]['id'],'active')
            self.assertTrue(all('events' not in t for t in state['tasks']))
            self.assertIn('控制或任务占用中',state['robots'][0]['execution_reasons'])
