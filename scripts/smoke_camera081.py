"""Short real SSH -> production Camera -> HTTP smoke, synthetic JPEG only."""
import argparse
import base64
import http.client
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tests'))
import paramiko
from development_fixture import LocalSSH
from panel.app import App
from panel.model import Store
from panel.camera import Camera
from panel.transport import ConfirmKey,fingerprint
from remote.camera_wire import write_frame
from server import Handler,PanelHTTPServer


def check(jpeg,protocol):
    with tempfile.TemporaryDirectory(prefix='pi-081-ssh-') as directory:
        ssh=LocalSSH(directory);client=paramiko.SSHClient()
        client.set_missing_host_key_policy(ConfirmKey(fingerprint(ssh.key)))
        client.connect('127.0.0.1',port=ssh.port,username='fixture',password='fixture-only',look_for_keys=False,allow_agent=False)
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(1)
        stop=threading.Event()
        def produce():
            peer,_=listener.accept()
            try:
                with peer,peer.makefile('wb') as output:
                    while not stop.is_set():
                        if protocol=='binary':write_frame(output,jpeg,1280,720)
                        else:output.write((json.dumps(dict(jpeg=base64.b64encode(jpeg).decode(),width=1280,height=720))+'\n').encode());output.flush()
                        stop.wait(1/30)
            except (OSError,EOFError):pass
        producer=threading.Thread(target=produce);producer.start()
        channel=client.get_transport().open_channel('direct-tcpip',listener.getsockname(),('127.0.0.1',0))
        channel.settimeout(4);stream=channel.makefile('rb')
        session=Mock();camera=session.camera=Camera(session)
        camera.id='synthetic';camera.stdin=Mock();camera.channel=channel
        reader=threading.Thread(target=camera.read,args=(camera.id,stream));reader.start()
        app=App(Store(directory));app.sessions={'sim':session}
        server=PanelHTTPServer(('127.0.0.1',0),Handler);server.app=app;server.csrf='test'
        http_thread=threading.Thread(target=server.serve_forever);http_thread.start()
        frames=0;last=0;started=time.monotonic()
        try:
            assert camera.ready.wait(4) and camera.jpeg
            while time.monotonic()-started<2:
                connection=http.client.HTTPConnection(*server.server_address,timeout=3)
                connection.request('GET','/api/robots/sim/camera/frame?id=synthetic&after='+str(last))
                response=connection.getresponse();body=response.read();connection.close()
                assert response.status==200 and body==jpeg
                last=int(response.headers['X-Frame-Sequence']);frames+=1
            elapsed=time.monotonic()-started
        finally:
            camera.stop();stop.set();reader.join(5);producer.join(5)
            stream.close();client.close();listener.close();ssh.close()
            server.shutdown();server.server_close();http_thread.join();app.close()
        assert not reader.is_alive() and not producer.is_alive() and camera.jpeg is None and camera.id is None
        assert frames/elapsed>20
        return dict(protocol=protocol,frames=frames,seconds=elapsed,delivered_fps=frames/elapsed,reader_released=True,source_released=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--frame',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    result={'scope':'loopback Paramiko SSH and real camera HTTP; synthetic pre-encoded JPEG, no sensor/robot',
            'runs':[check(args.frame.read_bytes(),protocol) for protocol in ('binary','legacy-json')]}
    args.output.write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
