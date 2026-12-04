import copy
import io
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
import yaml
from panel.packages import Packages,inspect_folder
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'remote'))
import deployment as remote_deployment
import deploy_core as core
import walking


def archive(files):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        for name,data in files.items():z.writestr(name,data)
    return out.getvalue()


def export_files():
    return {'new_move.yaml':yaml.safe_dump(dict(algorithm='bydmmc',num_single_obs=119,dofs=22,motion_len=3)),'new_move.json':'{}','new_move.onnx':b'inert test model','contract.json':json.dumps({'validation_status':'TEST_ONLY','hardware_motion_validation':'not_performed'})}

class PackageTests(unittest.TestCase):
    def test_zip_and_folder_with_spaces_import_by_model_name(self):
        with tempfile.TemporaryDirectory() as d:
            packages=Packages(d);result=packages.import_zip('new_move (3).zip',archive({'new_move (3)/'+k:v for k,v in export_files().items()}))
            self.assertEqual(result['name'],'new_move');self.assertEqual(result['validation'],'TEST_ONLY')
            self.assertTrue(packages.folder(result['id']).is_dir());self.assertEqual(len(packages.list()),1)
    def test_unsafe_zip_paths_and_symlinks_rejected(self):
        for filename in ('../outside.yaml','/tmp/outside.yaml','a/../../outside.yaml','a\\outside.yaml'):
            with self.subTest(filename=filename),tempfile.TemporaryDirectory() as d,self.assertRaises(ValueError):Packages(d).import_zip('a.zip',archive({filename:'x'}))
        with tempfile.TemporaryDirectory() as d:
            out=io.BytesIO()
            with zipfile.ZipFile(out,'w') as z:
                info=zipfile.ZipInfo('model.onnx');info.external_attr=(stat.S_IFLNK|0o777)<<16;z.writestr(info,'/etc/passwd')
            with self.assertRaises(ValueError):Packages(d).import_zip('a.zip',out.getvalue())
    def test_uploaded_training_scripts_are_never_copied_or_run(self):
        with tempfile.TemporaryDirectory() as d:
            files=export_files();files['run.py']='raise RuntimeError("must never run")';files['model.pt']=b'pickle'
            p=Packages(d);r=p.import_zip('a.zip',archive(files));folder=p.folder(r['id'])/'source'/r['name']
            self.assertFalse((folder/'run.py').exists());self.assertFalse((folder/'model.pt').exists())
    def test_rknn_only_and_wrong_abi_rejected(self):
        for changed in ('rknn','abi'):
            with tempfile.TemporaryDirectory() as d:
                files=export_files()
                if changed=='rknn':files['new_move.rknn']=files.pop('new_move.onnx')
                else:files['new_move.yaml']=yaml.safe_dump(dict(algorithm='bydmmc',num_single_obs=109,dofs=20))
                with self.assertRaises(ValueError):Packages(d).import_zip('a.zip',archive(files))
    def test_duplicate_paths_and_multiple_models_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            files=export_files();files.update({'other/'+k:v for k,v in export_files().items()})
            with self.assertRaises(ValueError):Packages(d).import_zip('a.zip',archive(files))

class KeyTests(unittest.TestCase):
    def config(self,path,keys):
        data=[dict(production_type='custom',**{kind:[] for kind in core.KINDS})]
        data[0]['policy_change_config']=[dict(name='action'+str(i),key=k) for i,k in enumerate(keys)]
        path.write_text(yaml.safe_dump(data));return data
    def test_free_key_respects_existing_normalized_bindings(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'custom.yaml';before=self.config(p,['START+RT','x','lt+a'])
            keys,_=remote_deployment.key_plan(p,'new_move')
            self.assertNotIn('rt+start',keys);self.assertEqual(keys[0],'lt+start')
            self.assertEqual(yaml.safe_load(p.read_text()),before)
            self.assertTrue(all(not ('lt' in k.split('+') and 'rt' in k.split('+')) for k in keys))
    def test_full_keys_name_collision_and_duplicates_never_unbind(self):
        for keys,name in ((remote_deployment.KEY_POOL,'new'),(['rt+a'],'action0'),(['rt+a','A+RT'],'new')):
            with tempfile.TemporaryDirectory() as d:
                p=Path(d)/'custom.yaml';self.config(p,keys);original=p.read_bytes()
                with self.assertRaises(ValueError):remote_deployment.key_plan(p,name)
                self.assertEqual(p.read_bytes(),original)

class TransactionTests(unittest.TestCase):
    def test_backup_rollback_preserves_later_work_notes(self):
        with tempfile.TemporaryDirectory() as d,mock.patch.object(core,'stopped'):
            project=Path(d);target=project/'install/config.yaml';target.parent.mkdir();target.write_text('old');note=project/'JOURNAL.md';note.write_text('initial\n')
            with mock.patch.object(core,'PROJECT',project):
                backup=project/'backups'/'test';core.commit({target:b'new'},backup,{target:core.sha(target)})
                note.write_text(note.read_text()+'later unrelated note\n');core.rollback(backup)
                self.assertEqual(target.read_text(),'old');self.assertIn('later unrelated note',note.read_text())
    def test_changed_target_blocks_rollback_before_any_write(self):
        with tempfile.TemporaryDirectory() as d,mock.patch.object(core,'stopped'):
            project=Path(d);a=project/'a';b=project/'b';a.write_text('a0');b.write_text('b0')
            with mock.patch.object(core,'PROJECT',project):
                backup=project/'backups'/'test';core.commit({a:b'a1',b:b'b1'},backup,{a:core.sha(a),b:core.sha(b)})
                b.write_text('edited externally')
                with self.assertRaises(core.Error):core.rollback(backup)
                self.assertEqual(a.read_text(),'a1');self.assertEqual(b.read_text(),'edited externally')
    def test_install_failure_restores_every_written_file(self):
        with tempfile.TemporaryDirectory() as d,mock.patch.object(core,'stopped'):
            project=Path(d);a=project/'a';b=project/'b';a.write_text('a0');b.write_text('b0');write=core.atomic_write;failed=[False]
            def atomic(path,contents):
                if path==b and contents==b'b1' and not failed[0]:failed[0]=True;raise OSError('test interruption')
                return write(path,contents)
            with mock.patch.object(core,'PROJECT',project),mock.patch.object(core,'atomic_write',side_effect=atomic):
                with self.assertRaises(OSError):core.commit({a:b'a1',b:b'b1'},project/'backups'/'test',{a:core.sha(a),b:core.sha(b)})
                self.assertEqual(a.read_text(),'a0');self.assertEqual(b.read_text(),'b0')

class WalkingTests(unittest.TestCase):
    def fixture(self,d):
        root=Path(d);config=root/'config';policy=root/'policy';(config/'walk').mkdir(parents=True);(policy/'walk').mkdir(parents=True)
        (config/'walk'/'amp.yaml').write_text(yaml.safe_dump(dict(algorithm='amp',dofs=20,policy_name='walk/amp.rknn')));(policy/'walk'/'amp.trt').write_bytes(b'test')
        path=config/'rl.yaml';path.write_text('# original\nwalk:\n  - name: lr\n    path: walk/lr.yaml\n  - name: amp\n    path: walk/amp.yaml\n  - name: footstep\n    path: walk/footstep.yaml\nmotion: []\nup: []\n');return path,config,policy
    def test_amp_reorder_changes_only_initial_selection_and_preserves_other_fields(self):
        with tempfile.TemporaryDirectory() as d:
            path,config,policy=self.fixture(d);before=yaml.safe_load(path.read_text());info,changed=walking.plan(path,config,policy)
            self.assertTrue(info['can_patch']);self.assertEqual(info['before'],'lr');self.assertEqual(yaml.safe_load(changed)['walk'][0]['name'],'amp')
            self.assertEqual(yaml.safe_load(path.read_text()),before)
            path.write_bytes(changed);info,again=walking.plan(path,config,policy);self.assertFalse(info['can_patch']);self.assertIsNone(again)
    def test_missing_or_wrong_amp_engine_is_not_silently_enabled(self):
        with tempfile.TemporaryDirectory() as d:
            path,config,policy=self.fixture(d);(policy/'walk'/'amp.trt').unlink()
            with self.assertRaises(ValueError):walking.plan(path,config,policy)

class DeploymentRecoveryTests(unittest.TestCase):
    def test_lost_connection_after_launch_is_unknown_and_never_replayed(self):
        from panel.deployment import Deployments
        with tempfile.TemporaryDirectory() as d:
            app=mock.MagicMock();app.store.directory=Path(d);app.lock=__import__('threading').RLock();app.control_operations={'r'}
            manager=Deployments(app);session=mock.MagicMock();session.remote_base='/tmp/test';session.sftp.side_effect=OSError('SSH disconnected');session.client.exec_command.return_value=(mock.Mock(),mock.Mock(),mock.Mock())
            job=dict(id='a'*24,robot='r',name='move',label='move',remote='/home/nvidia/pi_panel_deployments/'+'a'*24,run_id='b'*24,created=0,state='running',logs=[])
            manager.jobs=[job];manager.follow(job,session,'apply',dict(stop_ready=True),True)
            self.assertEqual(job['state'],'unknown');self.assertEqual(session.client.exec_command.call_count,1)
            manager.follow(job,session,'apply',{},False)
            self.assertEqual(job['state'],'unknown');self.assertEqual(session.client.exec_command.call_count,1)
            self.assertFalse(session.maintenance);self.assertNotIn('r',app.control_operations)
    def test_restart_requires_new_initialization_log_and_one_controller(self):
        with tempfile.TemporaryDirectory() as d:
            stage=Path(d);(stage/'plan.json').write_text(json.dumps(dict(context={'launch_args':['/usr/bin/python3','/opt/ros/noetic/bin/roslaunch','sim2real_master','original.launch']},name='move')))
            log=stage/'reload.log';log.write_text('Sim2Real started successfully\n')
            proc=mock.Mock(pid=100);proc.poll.return_value=None
            import subprocess
            with mock.patch.object(remote_deployment,'stage_path',return_value=stage),mock.patch.object(remote_deployment,'configure'),mock.patch.object(remote_deployment,'append_notes'),mock.patch.object(core,'stopped'),mock.patch.object(core,'controllers',return_value=[('100','node')]),mock.patch.object(subprocess,'Popen',return_value=proc),mock.patch.object(remote_deployment.time,'monotonic',side_effect=[100,131]):
                with self.assertRaisesRegex(ValueError,'未确认运控初始化成功'):remote_deployment.restart(dict(stage='a'*24,stop_ready=True))
            def started(*args,**kwargs):
                with log.open('ab') as out:out.write(b'Sim2Real started successfully\n')
                return proc
            with mock.patch.object(remote_deployment,'stage_path',return_value=stage),mock.patch.object(remote_deployment,'configure'),mock.patch.object(remote_deployment,'append_notes'),mock.patch.object(core,'stopped'),mock.patch.object(core,'controllers',return_value=[('100','node')]),mock.patch.object(subprocess,'Popen',side_effect=started):
                result=remote_deployment.restart(dict(stage='a'*24,stop_ready=True))
                self.assertTrue(result['controller_initialized'])
    def test_running_controller_blocks_duplicate_restart(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            stage=Path(d);(stage/'plan.json').write_text(json.dumps(dict(context={'launch_args':['/usr/bin/python3','/opt/ros/noetic/bin/roslaunch','sim2real_master','original.launch']},name='move')))
            with mock.patch.object(remote_deployment,'stage_path',return_value=stage),mock.patch.object(remote_deployment,'configure'),mock.patch.object(core,'stopped',side_effect=core.Error('controller running')),mock.patch.object(subprocess,'Popen') as launch:
                with self.assertRaises(core.Error):remote_deployment.restart(dict(stage='a'*24,stop_ready=True))
                launch.assert_not_called()
    def test_invalid_duration_or_contract_rejected_without_partial_package(self):
        for bad in ('nan','broken_yaml','contract_array'):
            with self.subTest(bad=bad),tempfile.TemporaryDirectory() as d:
                packages=Packages(d);files=export_files()
                if bad=='nan':files['new_move.yaml']=yaml.safe_dump(dict(algorithm='bydmmc',num_single_obs=119,dofs=22,motion_len=float('nan')))
                elif bad=='broken_yaml':files['new_move.yaml']='algorithm: [invalid'
                else:files['contract.json']='[]'
                with self.assertRaises(ValueError):packages.import_zip('a.zip',archive(files))
                self.assertEqual(packages.list(),[]);self.assertEqual(list(packages.root.iterdir()),[])
