import base64
from collections import deque
import hashlib
import io
import json
from pathlib import Path
import shlex
import stat
import threading
import time
import uuid
import wave

import paramiko
from .model import DATA, ROOT, music_filename
from .camera import Camera
from .head import HeadSession
from .audio import AudioSession


def fingerprint(key):
    return "SHA256:"+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


class HostKeyRequired(Exception):
    def __init__(self, host, key):
        self.host, self.fingerprint = host, fingerprint(key)
        super().__init__("首次连接，需要确认 SSH 主机指纹")


class ConfirmKey(paramiko.MissingHostKeyPolicy):
    def __init__(self, trusted):
        self.trusted = trusted

    def missing_host_key(self, client, hostname, key):
        if self.trusted != fingerprint(key):
            raise HostKeyRequired(hostname, key)
        client.get_host_keys().add(hostname, key.get_name(), key)
        client.save_host_keys(str(DATA/"known_hosts"))


class Session:
    def __init__(self, profile, log):
        self.profile = profile
        self.log = log
        self.client = None
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.snapshot = None
        self.metadata = None
        self.last_rx = 0
        self.error = None
        self.mon_channel = None
        self.remote_base = None
        self.seen_logs = set()
        self.seen_log_order = deque(maxlen=2048)
        self.metadata_revision = uuid.uuid4().hex+":0"
        self.metadata_counter = 0
        self.verified_control = None
        self.maintenance = False
        self.camera = Camera(self)
        self.head = HeadSession(self)
        self.audio = AudioSession(self)

    def connect(self, password="", key_path="", trusted=None):
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        if (DATA/"known_hosts").exists():
            client.load_host_keys(str(DATA/"known_hosts"))
        client.set_missing_host_key_policy(ConfirmKey(trusted))
        try:
            client.connect(self.profile["host"], port=self.profile["port"], username=self.profile["username"],
                           password=password or None, key_filename=key_path or None,
                           allow_agent=not bool(password), look_for_keys=not bool(password),
                           timeout=6, auth_timeout=6, banner_timeout=6)
            client.get_transport().set_keepalive(5)
            self.client = client
            self.deploy()
            threading.Thread(target=self.monitor, daemon=True).start()
        except Exception:
            client.close()
            raise

    def shell(self, command):
        sdk = shlex.quote(self.profile["sdk_path"].rstrip("/")+"/install/setup.bash")
        text = "set -e; source /opt/ros/noetic/setup.bash; source "+sdk+"; export ROS_MASTER_URI=http://127.0.0.1:11311; "+command
        return "bash -c "+shlex.quote(text)

    def sftp(self):
        if self.client is None or not self.client.get_transport().is_active():
            raise RuntimeError("SSH 未连接")
        return self.client.open_sftp()

    def deploy(self):
        files = sorted((ROOT/"remote").glob("*.py"))
        digest = hashlib.sha256(b"".join(p.read_bytes() for p in files)).hexdigest()[:16]
        self.remote_base = "/tmp/pi_control_panel_v1_"+digest
        with self.sftp() as sftp:
            try:
                sftp.mkdir(self.remote_base, mode=0o700)
            except IOError:
                attrs = sftp.lstat(self.remote_base)
                if not stat.S_ISDIR(attrs.st_mode) or sftp.normalize(self.remote_base) != self.remote_base:
                    raise RuntimeError("临时程序目录异常")
            for file in files:
                with sftp.open(self.remote_base+"/"+file.name, "w") as handle:
                    handle.write(file.read_bytes())

    def monitor(self):
        try:
            _, stdout, stderr = self.client.exec_command(self.shell("python3 -u "+shlex.quote(self.remote_base+"/monitor.py")))
            self.mon_channel = stdout.channel
            stdout.channel.settimeout(8)
            for line in stdout:
                if self.closed.is_set():
                    return
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                pending_logs = []
                with self.lock:
                    if message.get("type") == "metadata":
                        actual = message.get("robot_id")
                        if actual and actual != self.profile["robot_id"]:
                            raise RuntimeError("机器人标识不匹配：配置为 %s，实机为 %s" % (self.profile["robot_id"], actual))
                        self.metadata = message
                        self.metadata_changed()
                    elif message.get("type") == "status":
                        confirmed = self.verified_control
                        if confirmed and message.get("control", {}).get("sample_mono", 0) < confirmed.get("sample_mono", 0):
                            message["control"] = confirmed
                        elif confirmed:
                            self.verified_control = None
                        self.snapshot = message
                        self.last_rx = time.monotonic()
                        self.error = None
                        for record in message.get("logs", []):
                            if record["id"] not in self.seen_logs:
                                if len(self.seen_log_order) == self.seen_log_order.maxlen:
                                    self.seen_logs.discard(self.seen_log_order.popleft())
                                self.seen_log_order.append(record["id"])
                                self.seen_logs.add(record["id"])
                                pending_logs.append(record)
                    elif message.get("type") == "error":
                        raise RuntimeError(message["message"])
                # Never acquire the application lock while holding the session
                # lock: execution preflight may acquire them in the other order.
                for record in pending_logs:
                    self.log(record["level"], record["text"], self.profile["id"], source="robot")
            if not self.closed.is_set():
                raise RuntimeError("监控进程已结束："+stderr.read(2000).decode("utf-8", "replace"))
        except Exception as exc:
            if not self.closed.is_set():
                self.error = str(exc)
                self.log("error", "连接或监控中断："+str(exc), self.profile["id"])
                if self.maintenance:
                    self.last_rx = 0
                    self.error = "运控正在部署或重新加载，实时状态暂不可用"
                else:
                    self.close()

    def metadata_changed(self):
        self.metadata_counter += 1
        self.metadata_revision = self.metadata_revision.split(":")[0]+":"+str(self.metadata_counter)

    def status(self, include_metadata=True):
        with self.lock:
            connected = self.client is not None and self.client.get_transport() is not None and self.client.get_transport().is_active() and not self.closed.is_set()
            age = round(time.monotonic()-self.last_rx, 2) if self.last_rx else None
            fresh = age is not None and age < 4 and connected
            result = {"ssh": connected, "fresh": fresh, "age": age, "error": self.error,
                      "status": self.snapshot, "metadata_revision": self.metadata_revision}
            audio = self.audio.status()
            if audio is not None and result['status'] is not None:
                result['status'] = dict(result['status'], audio=audio)
            if include_metadata:
                result["metadata"] = self.metadata
            return result

    def require_fresh(self):
        status = self.status()
        if not status["ssh"] or not status["fresh"]:
            raise RuntimeError("机器人未连接或实时状态已过期")
        return status["status"]

    def rpc(self, op, **values):
        self.require_fresh()
        timeout = 40 if op == "system-mode" else 15
        stdin, stdout, stderr = self.client.exec_command(self.shell("python3 "+shlex.quote(self.remote_base+"/ops.py")), timeout=timeout)
        request = dict(op=op, robot_id=self.profile["robot_id"], agent_port=self.profile["agent_port"], **values)
        stdin.write(json.dumps(request, ensure_ascii=False))
        stdin.channel.shutdown_write()
        stdout.channel.settimeout(timeout)
        result, error = None, None
        for line in stdout:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("type") == "result":
                result = record["result"]
            elif record.get("type") == "error":
                error = record["message"]
        code = stdout.channel.recv_exit_status()
        if code or error or result is None:
            raise RuntimeError(error or stderr.read(2000).decode("utf-8", "replace") or "机器人操作失败")
        return result

    def write_json(self, path, value):
        with self.sftp() as sftp:
            temp = path+".next."+uuid.uuid4().hex[:8]
            with sftp.open(temp, "w") as handle:
                handle.write(json.dumps(value, ensure_ascii=False))
            try:
                sftp.posix_rename(temp, path)
            except IOError:
                sftp.rename(temp, path)

    def upload_music(self, name, content):
        return self.upload_music_file(name, io.BytesIO(content))

    def upload_music_file(self, name, content):
        self.require_fresh()
        name = music_filename(name)
        def digest(stream):
            value=hashlib.sha256()
            for chunk in iter(lambda:stream.read(64*1024),b''):value.update(chunk)
            return value.hexdigest()
        content.seek(0)
        content_hash=digest(content)
        content.seek(0)
        music = self.rpc("music-list")
        if not music["enabled"]:
            raise RuntimeError("机器人未启用音乐功能")
        root = music["directory"]
        stem = Path(name).stem[:90]+"_"+content_hash[:16]
        target = root+"/"+stem+Path(name).suffix.lower()
        with self.sftp() as sftp:
            if sftp.normalize(root) != root:
                raise RuntimeError("音乐白名单目录异常")
            try:
                with sftp.open(target, "rb") as handle:
                    existing = digest(handle)
                if existing != content_hash:
                    raise RuntimeError("同名音频内容不同，未覆盖已有文件")
            except IOError:
                staging = root+"/.pi-upload-"+uuid.uuid4().hex+".part"
                try:
                    with sftp.open(staging, "wb") as handle:
                        handle.set_pipelined(True)
                        for chunk in iter(lambda:content.read(64*1024),b''):
                            handle.write(chunk)
                    # Standard SFTP rename refuses to replace a concurrently
                    # published file. Readers see the file only after close.
                    sftp.rename(staging, target)
                finally:
                    try:
                        sftp.remove(staging)
                    except IOError:
                        pass
        if Path(target).suffix in (".mp3", ".m4a") and music["player"] == "paplay":
            output = root+"/"+stem+".wav"
            with self.sftp() as sftp:
                try:
                    sftp.lstat(output)
                    exists = True
                except IOError:
                    exists = False
                staging = root+"/.pi-upload-"+uuid.uuid4().hex+".part"
                try:
                    if not exists:
                        args = ["timeout", "40s", "ffmpeg", "-nostdin", "-v", "error", "-i", target,
                                "-vn", "-acodec", "pcm_s16le", "-f", "wav", staging]
                        _, stdout, stderr = self.client.exec_command(shlex.join(args), timeout=45)
                        stdout.channel.settimeout(45)
                        error = stderr.read(2000).decode("utf-8", "replace")
                        if stdout.channel.recv_exit_status():
                            raise RuntimeError("音频格式准备失败："+error)
                    candidate = output if exists else staging
                    try:
                        with sftp.open(candidate, "rb") as handle, wave.open(handle, "rb") as wav:
                            if wav.getnframes() < 1:
                                raise ValueError("没有音频帧")
                            wav.setpos(wav.getnframes()-1)
                            if len(wav.readframes(1)) != wav.getnchannels()*wav.getsampwidth():
                                raise ValueError("音频尾部不完整")
                    except (wave.Error, EOFError, ValueError) as exc:
                        raise RuntimeError("转码文件不完整，未列为可播放："+str(exc)) from exc
                    if not exists:
                        sftp.rename(staging, output)
                finally:
                    try:
                        sftp.remove(staging)
                    except IOError:
                        pass
                sftp.remove(target)
            target = output
        return {"name": Path(target).name, "music": self.rpc("music-list")}

    def close(self):
        self.audio.close()
        self.head.stop()
        self.camera.stop()
        self.closed.set()
        if self.mon_channel:
            self.mon_channel.close()
        if self.client:
            self.client.close()
