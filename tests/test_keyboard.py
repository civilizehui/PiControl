import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
from panel.app import App, motion_reasons
from panel.model import Store, validate_robot, keyboard_axes
from panel.transport import Session
from test_panel import ready_status

remote = Path(__file__).resolve().parents[1]/'remote'
sys.path.insert(0,str(remote))
import keyboard_control as control


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.now=100.0
        self.lease=control.Lease(clock=lambda:self.now,wall=lambda:self.now)
    def update(self,seq=1,value=None,**kw):
        return self.lease.update(dict(seq=seq,axes=value or {'forward':.2,'turn':0},expires_at=self.now+.5,**kw))
    def test_timeout_and_old_or_late_input_cannot_renew_lease(self):
        self.assertTrue(self.update());self.now+=.3
        self.assertFalse(self.update(1));self.assertFalse(self.update(0))
        self.now+=.21
        with self.assertRaises(RuntimeError):self.lease.read()
        self.assertFalse(self.lease.update(dict(seq=2,axes={},expires_at=self.now-.01)))
    def test_stop_is_irreversible_for_late_inflight_messages(self):
        self.update();self.assertTrue(self.lease.update(dict(seq=2,stop=True)))
        self.assertFalse(self.update(100))
        with self.assertRaises(RuntimeError):self.lease.read()
    def test_nonfinite_or_excessive_axes_are_rejected_on_both_sides(self):
        for v in (.264001,-.264001,float('nan'),float('inf'),True,'0.2'):
            with self.subTest(v=v):
                with self.assertRaises(ValueError):keyboard_axes({'forward':v})
                with self.assertRaises(ValueError):control.axes({'forward':v})
    def test_zero_input_is_valid_without_starting_any_motion(self):
        self.update(value={'forward':0,'turn':0})
        bridge=mock.Mock(robot_id='robot_test',mission='mission',seq=0);bridge.receive.return_value=None
        pump=control.Pump(bridge,self.lease,mock.Mock(),clock=lambda:self.now)
        pump.tick();pump.release();bridge.send.assert_not_called()
    def test_release_uses_only_neutral_stick_and_never_global_stop(self):
        self.update();bridge=mock.Mock(robot_id='robot_test',mission='mission',seq=0);bridge.receive.return_value=None
        pump=control.Pump(bridge,self.lease,mock.Mock(),clock=lambda:self.now);pump.tick();pump.release()
        messages=[c.args[0] for c in bridge.send.call_args_list]
        self.assertEqual([m['kind'] for m in messages],['stick','stick'])
        self.assertEqual(messages[0]['stick']['forward'],.2)
        self.assertFalse(any(messages[-1]['stick'].values()))
        self.assertLessEqual(messages[0]['hold'],.22)
    def test_no_ack_stops_renewal_without_resending_motion(self):
        self.update();bridge=mock.Mock(robot_id='robot_test',mission='mission',seq=0);bridge.receive.return_value=None
        pump=control.Pump(bridge,self.lease,mock.Mock(),clock=lambda:self.now);pump.tick()
        self.now+=.7;self.update(2)
        with self.assertRaisesRegex(RuntimeError,'回执'):pump.tick()
        self.assertEqual(bridge.send.call_count,1)
    def test_guard_failure_never_sends_motion(self):
        self.update();bridge=mock.Mock(seq=0)
        pump=control.Pump(bridge,self.lease,mock.Mock(side_effect=RuntimeError('lost owner')),clock=lambda:self.now)
        with self.assertRaises(RuntimeError):pump.tick()
        bridge.send.assert_not_called()

    def test_three_axes_stay_independent_through_finite_stick_messages(self):
        for values in ({'forward':.2},{'left':.2},{'left':-.2},{'turn':.2},{'turn':-.2},{'left':.4},{'turn':.4},{'turn':-.4},{'turn':.5},{'turn':.55},{'turn':-.55},{'forward':.2,'left':-.4,'turn':.4},{'forward':.264,'left':.402,'turn':.700},{'forward':-.264,'left':-.402,'turn':-.700}):
            with self.subTest(values=values):
                expected={k:float(values.get(k,0)) for k in ('forward','left','turn')}
                self.assertEqual(keyboard_axes(values),expected)
                self.assertEqual(control.axes(values),expected)
                self.lease=control.Lease(clock=lambda:self.now,wall=lambda:self.now);self.update(value=values)
                bridge=mock.Mock(robot_id='test',mission='test',seq=0);bridge.receive.return_value=None
                pump=control.Pump(bridge,self.lease,mock.Mock(),clock=lambda:self.now);pump.tick();pump.release()
                self.assertEqual(bridge.send.call_args_list[0].args[0]['stick'],expected)
                self.assertEqual(bridge.send.call_args_list[-1].args[0]['stick'],dict(forward=0,left=0,turn=0))
        for key in ('left','turn'):
            for value in (float('nan'),float('inf'),.402001 if key=='left' else .700001,True):
                with self.assertRaises(ValueError):keyboard_axes({key:value})
                with self.assertRaises(ValueError):control.axes({key:value})


class PolicyTests(unittest.TestCase):
    def test_25_percent_boundary_is_enforced(self):
        for battery,blocked in ((24.99,True),(25,False),(35,False),(50,False),(100,False),(101,True)):
            state=ready_status();state['status']['telemetry']['battery']['value']=battery
            self.assertEqual(bool(motion_reasons(state,[],[])),blocked)
    def test_names_follow_ip_and_keep_stable_profile_id(self):
        a=validate_robot({'id':'stable','host':'192.168.1.104','name':'测试机'})
        self.assertEqual(a['name'],'Pi Plus·104')
        b=validate_robot(dict(a,host='192.168.1.107'))
        self.assertEqual((b['id'],b['name']),('stable','Pi Plus·107'))
    def test_state_and_persistence_keep_every_active_robot_and_task(self):
        with tempfile.TemporaryDirectory() as d:
            app=App(Store(d));app.store.robots=[]
            status=ready_status()
            for i in range(125):
                p=validate_robot({'id':str(i),'host':'192.168.2.'+str(i+1),'gamepad_only':False});app.store.robots.append(p)
                s=mock.Mock();s.status.return_value=status;s.metadata={};app.sessions[p['id']]=s
                app.tasks[str(i)]={'id':str(i),'robot':p['id'],'state':'running','events':[],'created':i}
            state=app.state();app.persist_tasks()
            self.assertEqual(len(state['robots']),125);self.assertEqual(len(state['tasks']),125)
            self.assertEqual(len(json.loads((Path(d)/'tasks.json').read_text())),125)
            app.close()
    def test_keyboard_requires_site_and_ready_live_owner_and_capability(self):
        with tempfile.TemporaryDirectory() as d:
            app=App(Store(d));app.store.robots[0]['gamepad_only']=False
            session=mock.Mock();state=ready_status();state['status']['controller']={'name':'running'};state['metadata']={'keyboard':{'enabled':True}}
            session.status.return_value=state;app.sessions['robot139']=session
            for reason in ('site','offline','gamepad','crouch','unsupported'):
                data=copy.deepcopy(state);values={'site_ready':True}
                if reason=='site':values={}
                if reason=='offline':data['fresh']=False
                if reason=='gamepad':data['status']['control']['owner']='gamepad'
                if reason=='crouch':data['status']['pose']='crouch'
                if reason=='unsupported':data['metadata']['keyboard']['enabled']=False
                session.status.return_value=data
                with mock.patch('panel.app.KeyboardSession') as factory,self.assertRaises(ValueError):app.start_keyboard('robot139',values)
                factory.assert_not_called()
            app.close()
    def test_verified_control_ignores_older_cached_graph_but_accepts_new_owner(self):
        captured=[]
        session=Session({'id':'r','robot_id':'robot_test','sdk_path':'/tmp/sdk'},lambda level,text,*a,**kw:captured.append(session.snapshot['control']['owner']) if text in ('old','new') else None)
        session.verified_control={'owner':'agent','sample_mono':20}
        class Stream(list):channel=mock.Mock()
        stream=Stream([json.dumps({'type':'status','control':{'owner':'gamepad','sample_mono':10},'logs':[{'id':1,'level':'info','text':'old'}]}),json.dumps({'type':'status','control':{'owner':'gamepad','sample_mono':21},'logs':[{'id':2,'level':'info','text':'new'}]})])
        session.client=mock.Mock();session.client.exec_command.return_value=(None,stream,mock.Mock(read=lambda *a:b''));session.remote_base='/tmp/test'
        session.monitor();self.assertEqual(captured,['agent','gamepad'])

class KeyboardLifecycleTests(unittest.TestCase):
    def app_with_keyboard_ready_robot(self, directory):
        app=App(Store(directory));app.store.robots[0]['gamepad_only']=False
        state=ready_status();state['status']['controller']={'name':'running'};state['metadata']={'keyboard':{'enabled':True}}
        session=mock.Mock();session.status.return_value=state;app.sessions['robot139']=session
        return app

    def test_keyboard_reserves_robot_against_source_modes_and_sequences(self):
        with tempfile.TemporaryDirectory() as d:
            app=self.app_with_keyboard_ready_robot(d)
            with mock.patch('panel.app.KeyboardSession') as factory:
                k=factory.return_value;k.active=True;k.start.return_value={'active':True,'id':'keyboard-test'}
                self.assertTrue(app.start_keyboard('robot139',{'site_ready':True})['active'])
                self.assertFalse(app.control_operations)
                for call in (lambda:app.operation('robot139','mode',owner='gamepad'),lambda:app.disconnect('robot139'),lambda:app.run_sequence(['robot139'],[{'kind':'wait','seconds':1}],True)):
                    with self.assertRaises(ValueError):call()
                app.keyboard_input('robot139',dict(id='keyboard-test',seq=1,axes={'forward':.2},sent_at=100))
                k.send.assert_called_once_with('keyboard-test',1,{'forward':.2},100)
                app.stop_keyboard('robot139',{'id':'keyboard-test'});k.stop.assert_called_once_with('keyboard-test')
                app.close()

    def test_failed_keyboard_start_closes_channel_and_releases_reservation(self):
        with tempfile.TemporaryDirectory() as d:
            app=self.app_with_keyboard_ready_robot(d)
            with mock.patch('panel.app.KeyboardSession') as factory:
                factory.return_value.start.side_effect=RuntimeError('unsupported agent')
                with self.assertRaisesRegex(RuntimeError,'unsupported'):app.start_keyboard('robot139',{'site_ready':True})
                factory.return_value.stop.assert_called_once()
                self.assertFalse(app.control_operations);self.assertFalse(app.keyboards)
                app.close()

    def test_local_stream_rejects_old_order_expired_and_post_stop_inputs(self):
        from panel.keyboard import KeyboardSession
        s=mock.Mock();s.profile={'id':'robot-test'}
        k=KeyboardSession(s,mock.Mock());k.stdin=mock.Mock();k.active=True;k.done.set()
        with mock.patch('panel.keyboard.time.time',return_value=100):
            self.assertTrue(k.send(k.id,2,{'forward':.2},100)['accepted'])
            self.assertFalse(k.send(k.id,1,{'forward':.2},100)['accepted'])
            with self.assertRaises(ValueError):k.send(k.id,3,{'forward':.2},98)
            self.assertEqual(k.stdin.write.call_count,1)
            k.stop(k.id)
            with self.assertRaises(ValueError):k.send(k.id,4,{'forward':.2},100)
        messages=[json.loads(c.args[0]) for c in k.stdin.write.call_args_list]
        self.assertEqual(len(messages),2);self.assertTrue(messages[-1]['stop'])
