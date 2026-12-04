"""User-owned web IDE supervisor. Python 3.8+, no ROS or robot operations.

The SSH stdin lease owns the process group. EOF or 45 seconds without a
heartbeat terminates it, including when the desktop process crashes.
"""
import collections
import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request

VERSION = '4.146.0'
# 固定编辑器安装包的SHA256。
DIGESTS = {'amd64': 'b9c7bd448d9a2573b4df6ba62e3126b3dba3f20ede675b7b2c88aebd7a6bac03', 'arm64': 'b60888e0cc3beccf994e80420eff55aa392aa2af0dd4991a9448e4fe1af69e9d'}


def emit(**record):
    print(json.dumps(record, ensure_ascii=False), flush=True)


def install(root, allowed, stopped, runtime_ready=None):
    arch = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(platform.machine())
    if platform.system() != 'Linux' or arch not in DIGESTS:
        raise RuntimeError('内嵌开发环境支持 Linux x86_64 / ARM64')
    name = 'code-server-%s-linux-%s' % (VERSION, arch)
    destination = root / (name + '-pi1')
    executable = destination / 'bin/code-server'
    if executable.is_file():
        return executable
    if not allowed:
        raise RuntimeError('尚未安装开发环境，请勾选首次安装后重新连接')
    if shutil.disk_usage(str(root)).free < 1600 * 1024 * 1024:
        raise RuntimeError('远端可用磁盘不足1.6GB，请先释放空间')
    digest = DIGESTS[arch]
    archive = root / 'archives' / (digest + '.tar.gz')
    if not archive.is_file():
        if runtime_ready is None:
            raise RuntimeError('编辑器安装包尚未上传')
        emit(state='need_runtime', arch=arch, sha256=digest)
        while not runtime_ready.wait(.25):
            if stopped.is_set():
                raise RuntimeError('开发环境安装已取消')
    check = hashlib.sha256()
    with archive.open('rb') as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            if stopped.is_set():
                raise RuntimeError('开发环境安装已取消')
            check.update(chunk)
    if check.hexdigest() != digest:
        raise RuntimeError('开发环境 SHA256 校验失败，未安装')
    emit(state='installing', message='正在安装远程编辑器')
    with tempfile.TemporaryDirectory(prefix='.install-', dir=str(root)) as directory:
        with tarfile.open(str(archive)) as bundle:
            base = Path(directory).resolve()
            for member in bundle.getmembers():
                target = (base / member.name).resolve()
                if base not in target.parents or member.isdev() or member.isfifo():
                    raise RuntimeError('开发环境压缩包路径无效')
                if member.issym() or member.islnk():
                    link = ((target.parent if member.issym() else base) / member.linkname).resolve()
                    if base not in link.parents:
                        raise RuntimeError('开发环境压缩包链接无效')
            if hasattr(tarfile, 'data_filter'):
                bundle.extractall(directory, filter='data')
            else:
                bundle.extractall(directory)
        if stopped.is_set():
            raise RuntimeError('开发环境安装已取消')
        os.rename(str(Path(directory) / name), str(destination))
    archive.unlink(missing_ok=True)
    return executable


def descendants():
    """PID + start tick identities avoid signalling a recycled unrelated PID."""
    tree = {}
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
            tree[int(entry.name)] = (int(fields[1]), fields[19])
        except (OSError, ValueError, IndexError):
            continue
    owned, parents = {}, {os.getpid()}
    while parents:
        found = {pid: identity for pid, identity in tree.items()
                 if identity[0] in parents and pid not in owned}
        owned.update(found)
        parents = set(found)
    return owned


def signal_descendants(owned, signum):
    for pid, (_, started) in owned.items():
        try:
            fields = Path('/proc/%d/stat' % pid).read_text().rsplit(')', 1)[1].split()
            if fields[19] == started:
                os.kill(pid, signum)
        except (OSError, ValueError, IndexError):
            pass


def terminate_group(process):
    if process is None:
        return
    signal_descendants(descendants(), signal.SIGTERM)
    # The leader may have exited while terminals/extension hosts remain.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()
    # PTY shells create their own process groups. The subreaper also owns
    # detached extension/terminal descendants after their original parent exits.
    for _ in range(5):
        owned = descendants()
        if not owned:
            break
        signal_descendants(owned, signal.SIGKILL)
        time.sleep(.05)
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            pass


def main():
    request = json.loads(sys.stdin.readline())
    # Linux PR_SET_CHILD_SUBREAPER: orphaned PTY/extension processes stay ours,
    # rather than leaking into PID 1 when the main editor exits.
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
        raise RuntimeError('无法启用开发进程回收')
    stopped = threading.Event()
    last_beat = [time.monotonic()]
    runtime_ready = threading.Event()

    def lease():
        try:
            for line in sys.stdin:
                if line.strip() == 'runtime_ready':
                    runtime_ready.set()
                if line.strip() == 'stop':
                    break
                last_beat[0] = time.monotonic()
        finally:
            stopped.set()

    def watchdog():
        while not stopped.wait(1):
            if time.monotonic() - last_beat[0] > 45:
                stopped.set()

    threading.Thread(target=lease, daemon=True).start()
    threading.Thread(target=watchdog, daemon=True).start()
    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(signum, lambda *_: stopped.set())
    root = Path.home() / '.local/share/pi-control/development'
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = Path(request['folder']).expanduser().resolve()
    if not folder.is_dir():
        raise RuntimeError('远端工作目录不存在：' + str(folder))
    # Prevent simultaneous installers and multiple IDEs consuming robot memory.
    import fcntl
    process = None
    with (root / 'session.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('该远端用户已有开发会话，请先在原面板停止开发环境')
        try:
            executable = install(root, request.get('install') is True, stopped, runtime_ready)
            if stopped.is_set():
                return
            emit(state='starting', message='启动远程编辑器')
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1', 0))
                port = reservation.getsockname()[1]
            env = dict(os.environ, PASSWORD=request['password'])
            # Exclude inherited options that could change authentication.
            env.pop('HASHED_PASSWORD', None)
            process = subprocess.Popen([
                str(executable), '--config', '/dev/null', '--bind-addr', '127.0.0.1:%d' % port,
                '--auth', 'password', '--disable-telemetry', '--disable-update-check',
                # A stable cookie name replaces the previous login instead of
                # accumulating one cookie per reconnect on the loopback domain.
                '--cookie-suffix', 'pi-control-development', '--user-data-dir', str(root / 'user-data'),
                '--extensions-dir', str(root / 'extensions'), str(folder),
            ], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=True)
            tail = collections.deque(maxlen=24)

            def drain():
                # Fixed blocks bound memory even for an arbitrarily long line.
                while True:
                    block = process.stdout.read(1024)
                    if not block:
                        break
                    tail.append(block.decode('utf-8', 'replace'))

            reader = threading.Thread(target=drain, daemon=True)
            reader.start()
            deadline = time.monotonic() + 60
            while not stopped.wait(.25):
                if process.poll() is not None:
                    reader.join(1)
                    raise RuntimeError('开发环境启动失败：' + ''.join(tail)[-4000:])
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.5):
                        break
                except OSError:
                    if time.monotonic() > deadline:
                        raise RuntimeError('开发环境启动超时（请检查远端glibc及可用内存）')
            if not stopped.is_set():
                emit(state='ready', port=port, folder=str(folder), version=VERSION)
            while not stopped.wait(.5):
                if process.poll() is not None:
                    raise RuntimeError('远程编辑器已退出')
        finally:
            terminate_group(process)
            if process and process.stdout:
                process.stdout.close()
    emit(state='stopped', message='远程开发环境已停止')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        emit(state='error', message=str(exc))
        sys.exit(1)
