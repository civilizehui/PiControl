import json
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from panel.discovery import networks, heartbeat, Discovery, ssh_banner

class DiscoveryTests(unittest.TestCase):
    def test_network_bounds_and_exclusions(self):
        def addr(ip,mask='255.255.255.0',ptp=None):
            return SimpleNamespace(family=socket.AF_INET,address=ip,netmask=mask,ptp=ptp)
        rows={'Wi-Fi':[addr('192.168.1.101')],'eth0':[addr('10.2.3.4','255.255.0.0')],
              'docker0':[addr('172.17.0.1')],'tun0':[addr('172.19.0.1',ptp='172.19.0.2')],
              'eth1':[addr('8.8.8.8')],'eth2':[addr('192.168.4.1','255.255.255.254')],
              'Offline':[addr('192.168.9.1')],'vEthernet (Default Switch)':[addr('172.18.0.1')]}
        stats={name:SimpleNamespace(isup=name!='Offline',flags='') for name in rows}
        with patch('panel.discovery.psutil.net_if_addrs',return_value=rows),patch('panel.discovery.psutil.net_if_stats',return_value=stats):
            result=networks()
        self.assertEqual([n['cidr'] for n in result],['192.168.1.0/24','10.2.3.0/24'])
        self.assertTrue(result[1]['limited'])

    def test_untrusted_heartbeat(self):
        for data in [b'bad',b'[]',b'null',b'{"v":1,"type":"ping"}',b'{"v":1,"type":"heartbeat","robot_id":"<script>"}',b'{"v":1,"type":"heartbeat","robot_id":"robot_1","status":[]}']:
            self.assertIsNone(heartbeat(data))
        item=heartbeat(b'{"v":1,"type":"heartbeat","robot_id":"robot_139","status":{"battery_level":93}}')
        self.assertEqual(item['robot_id'],'robot_139');self.assertEqual(item['battery'],93)

    def test_rejects_arbitrary_scan_target_and_releases_lock(self):
        discovery=Discovery()
        with patch('panel.discovery.networks',return_value=[dict(id='wlan0:192.168.1.0/24')]),patch('panel.discovery.socket.socket') as sock:
            with self.assertRaises(ValueError):discovery.scan('8.8.8.0/24')
            sock.assert_not_called()
        self.assertFalse(discovery.lock.locked())

    def test_concurrent_scan_rejected(self):
        discovery=Discovery();discovery.lock.acquire()
        with self.assertRaises(ValueError):discovery.scan()
        discovery.lock.release()

    def test_banner_probe_never_sends_authentication(self):
        connection=MagicMock();connection.__enter__.return_value=connection
        connection.recv.return_value=b'SSH-2.0-OpenSSH_8.2\r\n'
        with patch('panel.discovery.socket.create_connection',return_value=connection):
            self.assertEqual(ssh_banner('192.168.1.102','192.168.1.101'),'SSH-2.0-OpenSSH_8.2')
        connection.send.assert_not_called();connection.sendall.assert_not_called()
