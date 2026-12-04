"""Bounded LAN discovery: read-only agent pings and SSH banners, never login."""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import re
import socket
import psutil
import threading
import time

PRIVATE = tuple(ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))
AGENT_PORT = 48900
PING = b'{"v":1,"type":"ping"}'

def networks():
    try:
        addresses=psutil.net_if_addrs();stats=psutil.net_if_stats()
    except (OSError,psutil.Error) as exc:
        raise ValueError('无法读取本机局域网接口，请检查网络连接') from exc
    found=[]
    for name,rows in addresses.items():
        state=stats.get(name)
        if not state or not state.isup or name.lower().startswith(('lo','docker','veth','virbr','br-','tun','tap','vethernet')):continue
        flags=getattr(state,'flags','')
        if 'pointopoint' in flags or 'loopback' in flags:continue
        for addr in rows:
            if addr.family!=socket.AF_INET or addr.ptp or not addr.netmask:continue
            try:
                ip=ipaddress.ip_address(addr.address)
                prefix=ipaddress.ip_network('%s/%s'%(ip,addr.netmask),strict=False).prefixlen
                if not any(ip in n for n in PRIVATE) or prefix>30:continue
                network=ipaddress.ip_network('%s/%s'%(ip,max(prefix,24)),strict=False)
            except ValueError:continue
            found.append({'id':name+':'+str(network),'interface':name,'address':str(ip),'cidr':str(network),'limited':prefix<24})
    return found

def heartbeat(data):
    try:
        item=json.loads(data)
        if not isinstance(item,dict) or item.get('v')!=1 or item.get('type')!='heartbeat':return None
        robot_id=item.get('robot_id')
        if not isinstance(robot_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',robot_id):return None
        status=item.get('status',{})
        if not isinstance(status,dict):return None
        return {'robot_id':robot_id,'agent_state':str(item.get('state',''))[:40],
                'battery':status.get('battery_level') if isinstance(status.get('battery_level'),(int,float)) and not isinstance(status.get('battery_level'),bool) and 0<=status['battery_level']<=100 else None,
                'fsm':status.get('fsm_state') if isinstance(status.get('fsm_state'),int) else None}
    except (ValueError,UnicodeError,TypeError):return None

def ssh_banner(host,source,port=22):
    try:
        with socket.create_connection((host,port),timeout=.4,source_address=(source,0)) as connection:
            connection.settimeout(.4);data=connection.recv(512)
            line=next((x for x in data.splitlines() if x.startswith((b'SSH-2.0-',b'SSH-1.99-'))),None)
            return line.decode('ascii','replace')[:160] if line else None
    except OSError:return None

class Discovery:
    def __init__(self):self.lock=threading.Lock()

    def scan(self,network_id='',profiles=()):
        if not self.lock.acquire(blocking=False):raise ValueError('正在扫描，请等待本次扫描完成')
        try:
            adapters=networks()
            if not adapters:raise ValueError('没有可扫描的局域网，请先连接机器人所在的Wi-Fi或网线')
            adapter=next((n for n in adapters if n['id']==network_id),None) if network_id else adapters[0]
            if adapter is None:raise ValueError('网络接口已变化，请重新打开扫描窗口')
            net=ipaddress.ip_network(adapter['cidr']);source=adapter['address']
            hosts=[str(ip) for ip in net.hosts() if str(ip)!=source]
            saved={p['host']:p for p in profiles}
            ports={h:int(saved.get(h,{}).get('agent_port',AGENT_PORT)) for h in hosts}
            started=time.monotonic();agents={}
            with ThreadPoolExecutor(max_workers=32) as pool,socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as listener:
                futures={h:pool.submit(ssh_banner,h,source,int(saved.get(h,{}).get('port',22))) for h in hosts}
                listener.bind((source,0));listener.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1);listener.settimeout(.08)
                def probe():
                    try:listener.sendto(PING,(str(net.broadcast_address),AGENT_PORT))
                    except OSError:pass
                    for h in hosts:
                        try:listener.sendto(PING,(h,ports[h]))
                        except OSError:pass
                probe();deadline=time.monotonic()+2.5;retried=False
                while time.monotonic()<deadline:
                    if not retried and time.monotonic()>=deadline-1.2:probe();retried=True
                    try:data,address=listener.recvfrom(8192)
                    except socket.timeout:continue
                    except OSError:continue
                    host,port=address
                    if host not in ports or port!=ports[host]:continue
                    record=heartbeat(data)
                    if record:agents[host]=record
                results=[]
                for host,future in futures.items():
                    banner=future.result();agent=agents.get(host);profile=saved.get(host,{})
                    if not agent and not banner:continue
                    results.append({'host':host,'robot_id':agent['robot_id'] if agent else profile.get('robot_id'),
                        'kind':'robot' if agent else 'ssh','agent_responding':bool(agent),
                        'ssh':bool(banner),'ssh_banner':banner,'port':int(profile.get('port',22)),
                        'agent_port':ports[host],'saved_id':profile.get('id'),
                        'battery':agent['battery'] if agent else None,'fsm':agent['fsm'] if agent else None})
            return {'network':adapter,'scanned':len(hosts),'seconds':round(time.monotonic()-started,1),
                    'devices':sorted(results,key=lambda r:(r['kind']!='robot',int(ipaddress.ip_address(r['host']))))}
        finally:self.lock.release()
