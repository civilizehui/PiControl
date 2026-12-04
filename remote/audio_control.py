"""Low-buffer audio RPC over SSH; no ROS imports or motion commands."""
import json
import math
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time


def playback_args(path, volume, device=None):
    return ['paplay','--latency-msec=40','--process-time-msec=10',
            '--volume='+str(round(volume*65536))]+(['--device='+str(device)] if device else [])+[str(path)]


class Player:
    def __init__(self, config, legacy):
        self.config, self.legacy = config, legacy
        self.process, self.file, self.paused, self.owned = None, None, False, False
        self.root = Path(config['allowed_dir']).expanduser().resolve()

    def status(self):
        playing = bool(self.process and self.process.poll() is None)
        return dict(playing=playing,paused=self.paused and playing,file=self.file if playing else None,
                    managed=self.owned,latency_ms=40)

    def stop(self):
        proc, self.process = self.process, None
        if proc and proc.poll() is None:
            # SIGKILL does not briefly resume queued audio from a paused process.
            if self.paused: proc.kill()
            else: proc.terminate()
            try: proc.wait(timeout=.3)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=.3)
        self.file, self.paused = None, False

    def command(self, audio):
        if not isinstance(audio,dict): raise ValueError('音乐指令格式无效')
        action = audio.get('action')
        if action not in ('play','pause','resume','stop'): raise ValueError('未知音乐操作')
        if action == 'play':
            name, volume = audio.get('file'), audio.get('volume', .65)
            if not isinstance(name,str) or not name: raise ValueError('请选择音乐文件')
            if type(volume) not in (int,float) or not math.isfinite(volume) or not 0<=volume<=1: raise ValueError('音量范围为0–100%')
            path = (self.root/name).resolve(strict=True)
            try: path.relative_to(self.root)
            except ValueError: raise ValueError('音乐文件超出允许目录')
            if not path.is_file() or path.suffix.lower() not in ('.wav','.flac','.ogg'): raise ValueError('请先上传并转换为可播放音频')
            # Explicit play replaces the old agent track; never stop body/motion.
            self.legacy({'action':'stop'})
            if getattr(self, 'deadline', float('inf')) < time.monotonic() or getattr(self, 'cancelled', lambda:False)():
                raise RuntimeError('播放请求已过期，未启动新曲目')
            self.stop()
            self.process = subprocess.Popen(playback_args(path,volume,self.config.get('device')),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.file, self.owned = path.name, True
            time.sleep(.04)
            if self.process.poll() not in (None,0): raise RuntimeError('低延迟播放器启动失败')
        elif not self.owned:
            self.legacy(audio)  # existing legacy track remains controllable
        elif action == 'stop': self.stop()
        else:
            if not self.process or self.process.poll() is not None: raise ValueError('当前没有在播放的音频')
            pause = action == 'pause'
            if self.paused != pause:
                self.process.send_signal(signal.SIGSTOP if pause else signal.SIGCONT)
                self.paused = pause
        return self.status()


def emit(value):
    print(json.dumps(value,ensure_ascii=False),flush=True)


def main():
    import fcntl
    from inventory import agent_config
    from control_core import Bridge
    request=json.loads(sys.stdin.readline(4096))
    config=((agent_config() or {}).get('config') or {}).get('audio',{})
    if not config.get('enabled') or not config.get('allowed_dir'): raise ValueError('机器人未启用音乐功能')
    if config.get('player','paplay')!='paplay': raise ValueError('此机器人未配置PulseAudio播放器')
    bridge=Bridge(request['robot_id'],port=int(request['agent_port']))
    def legacy(audio): return bridge.command('audio',audio=audio)
    with open('/tmp/pi_panel_audio.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        bridge.ping()
        player=Player(config,legacy)
        commands=queue.Queue(maxsize=16)
        ended=threading.Event()
        player.cancelled=ended.is_set
        def reader():
            try:
                while True:
                    line=sys.stdin.readline(8192)
                    if not line or len(line)>=8192: break
                    commands.put_nowait(json.loads(line))
            finally: ended.set()
        threading.Thread(target=reader,daemon=True).start()
        emit({'type':'ready'})
        last=None
        try:
            while not ended.is_set():
                try: item=commands.get(timeout=.1)
                except queue.Empty: item=None
                if item is not None:
                    try:
                        player.deadline = time.monotonic()+2.5
                        emit({'type':'result','id':item['id'],'result':player.command(item['audio'])})
                    except Exception as exc: emit({'type':'result','id':item.get('id'),'error':str(exc)})
                status=player.status()
                if status!=last: emit({'type':'status','status':status});last=status
        finally:
            player.stop();bridge.sock.close()


if __name__=='__main__':
    try: main()
    except Exception as exc: emit({'type':'error','error':str(exc)})
