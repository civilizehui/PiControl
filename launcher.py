#!/usr/bin/env python3
"""Desktop entry point: one local service, no automatic robot connection."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import http.client


def probe(port):
    # Local HTTP only: no proxy, DNS, HTTPS context or certificate-store dependency.
    connection=http.client.HTTPConnection('127.0.0.1',port,timeout=.5)
    try:
        connection.request('GET','/api/bootstrap')
        response=connection.getresponse()
        if response.status!=200:return None
        return json.loads(response.read(65536))
    except (OSError,ValueError,http.client.HTTPException):
        return None
    finally:
        connection.close()


def main():
    parser=argparse.ArgumentParser(description='Pi Control desktop launcher')
    parser.add_argument('--port',type=int,default=8770)
    parser.add_argument('--serve',action='store_true',help='Run local service in the foreground')
    parser.add_argument('--no-browser', '--no-window', dest='no_window', action='store_true',
                        help='Start the local service without showing a desktop window')
    parser.add_argument('--data-dir',help='Override the writable user data directory')
    parser.add_argument('--version',action='store_true')
    args=parser.parse_args()
    if args.data_dir:os.environ['PI_PANEL_DATA_DIR']=str(Path(args.data_dir).expanduser().resolve())
    from panel.paths import DATA,PACKAGED
    from panel.version import VERSION
    if args.version:
        print(VERSION);return
    if not 1<=args.port<=65535:raise ValueError('Port must be between 1 and 65535')
    if args.serve:
        if sys.stdout is None or sys.stderr is None:
            DATA.mkdir(parents=True,exist_ok=True)
            output=(DATA/'service.log').open('a',encoding='utf-8',buffering=1)
            sys.stdout=sys.stderr=output
        from server import main as serve
        serve(['--port',str(args.port)]);return
    show_window = not args.no_window and os.environ.get('PI_PANEL_OPEN_BROWSER', '1') != '0'
    if show_window:
        from panel.desktop import open_window
    current=probe(args.port)
    if current and (current.get('app')!='pi-control' or current.get('version')!=VERSION):
        raise RuntimeError('Port %s is used by another/older service. Stop it in the panel first, or use --port. / 请先在旧面板停止服务，或指定其他端口。'%args.port)
    DATA.mkdir(parents=True,exist_ok=True)
    if not current:
        with socket.socket() as sock:
            sock.settimeout(.5)
            if sock.connect_ex(('127.0.0.1',args.port))==0:
                raise RuntimeError('Port %s is occupied by an unrecognized service. Use --port. / 端口已被其他服务占用。'%args.port)
        log=DATA/'service.log'
        if log.exists() and log.stat().st_size>5*1024*1024:
            log.replace(DATA/'service.previous.log')
        command=[sys.executable] if PACKAGED else [sys.executable,str(Path(__file__).resolve())]
        command+=['--serve','--port',str(args.port)]
        options={'creationflags':subprocess.CREATE_NO_WINDOW} if sys.platform=='win32' else {'start_new_session':True}
        env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1')
        with log.open('ab') as output:
            process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=output,stderr=output,env=env,**options)
        for _ in range(150):
            current=probe(args.port)
            if current and current.get('app')=='pi-control' and current.get('version')==VERSION:break
            if process.poll() is not None:raise RuntimeError('Service exited; see '+str(log))
            time.sleep(.2)
        else:raise RuntimeError('Startup timed out; see '+str(log))
    url='http://127.0.0.1:%s'%args.port
    if sys.stdout:print(url)
    if show_window:
        return open_window(url, DATA, PACKAGED)


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        if sys.platform=='win32':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,str(exc),'Pi Control',0x10)
        elif sys.stderr:print(str(exc),file=sys.stderr)
        sys.exit(1)
