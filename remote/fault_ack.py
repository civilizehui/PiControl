"""Explicit acknowledgement of one historical fault, shared by monitor/workers."""
import hashlib
import json
import os
from pathlib import Path
import time

ACK = Path('/tmp/pi_control_panel_fault_ack.json')
LOG = Path.home()/'.ros/log/latest/rosout.log'

def identity(fault):
    stat = LOG.stat()
    return {'boot':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'log':str(LOG.resolve()), 'inode':stat.st_ino,
            'fault':hashlib.sha256(json.dumps(fault,sort_keys=True).encode()).hexdigest()}

def acknowledged(fault):
    if not fault:return False
    try:
        saved=json.loads(ACK.read_text())
        return isinstance(saved,dict) and saved.get('identity') == identity(fault)
    except (OSError,ValueError):return False

def acknowledge(fault, note='user_requested_status_refresh'):
    if not fault:return
    data={'identity':identity(fault),'time':time.time(),'note':note}
    temporary=ACK.with_name(ACK.name+'.'+str(os.getpid()))
    temporary.write_text(json.dumps(data));temporary.chmod(0o600);temporary.replace(ACK)
