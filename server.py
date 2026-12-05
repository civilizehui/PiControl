#!/usr/bin/env python3
"""Local robot control service. No robot actions occur at startup."""
import argparse
import concurrent.futures
import json
import mimetypes
from pathlib import Path
import secrets
import sys
import shutil
import threading
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from panel.app import App
from panel.model import ROOT, DATA, validate_robot
from panel.transport import HostKeyRequired
from panel.version import VERSION
from panel.vision import MAX_MODEL_BYTES


class PanelHTTPServer(ThreadingHTTPServer):
    """Bounded socket workers; overload fails promptly instead of growing forever."""
    request_queue_size = 128
    max_connections = 64
    request_timeout = 5

    def __init__(self, *args, **kwargs):
        self.connections = threading.BoundedSemaphore(self.max_connections)
        self.uploads = threading.BoundedSemaphore(2)
        self.control = None
        super().__init__(*args, **kwargs)

    def start_control(self):
        """A separate origin also avoids the browser's per-origin socket queue."""
        self.control = ControlHTTPServer(('127.0.0.1', 0), ControlHandler)
        self.control.app, self.control.csrf = self.app, self.csrf
        self.control.page_origins = {f'http://{host}:{self.server_port}' for host in ('127.0.0.1', 'localhost')}
        self.control_origin = f'http://127.0.0.1:{self.control.server_port}'
        self.control_thread = threading.Thread(target=self.control.serve_forever, daemon=True)
        self.control_thread.start()

    def server_close(self):
        if self.control:
            self.control.shutdown()
            self.control.server_close()
            self.control_thread.join()
            self.control = None
        super().server_close()

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(self.request_timeout)
        return sock, address

    def process_request(self, request, client_address):
        if not self.connections.acquire(blocking=False):
            try:
                body = b'{"error":"Local service busy; retry shortly"}'
                request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nRetry-After: 1\r\nContent-Type: application/json\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connections.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "PiPanel/"+VERSION

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    def log_message(self, fmt, *args):
        pass

    def reply(self, value, code=200):
        body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def valid_origin(self):
        host = self.headers.get("Host", "")
        if host not in ("127.0.0.1:%s" % self.server.server_port, "localhost:%s" % self.server.server_port):
            return False
        origin = self.headers.get("Origin")
        return not origin or origin in ("http://"+host,)

    def do_GET(self):
        if not self.valid_origin():
            return self.reply({"error": "请求来源不匹配"}, 403)
        path = urlparse(self.path).path
        parts = path.strip('/').split('/')
        if len(parts) == 5 and parts[:2] == ['api','robots'] and parts[3:] == ['camera','frame']:
            try:
                query = parse_qs(urlparse(self.path).query)
                identifier = query.get('id', [''])[0]
                after = query.get('after', [''])[0]
                if after and (not after.isdigit() or len(after) > 15):
                    raise ValueError('相机帧序号无效')
                confidence = None
                if 'confidence' in query:
                    confidence = float(query['confidence'][0])
                    if not 0.05 <= confidence <= 0.95:
                        raise ValueError('识别置信度须介于 5% 与 95% 之间')
                snapshot = self.server.app.get_session(parts[2]).camera.frame_snapshot(identifier, int(after) if after else None)
                if snapshot is None:
                    self.send_response(204)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    return
                jpeg, sequence, dimensions = snapshot
                vision = self.server.app.vision.detect(jpeg, confidence) if confidence is not None else None
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('X-Frame-Sequence', str(sequence))
                self.send_header('X-Frame-Width', str(dimensions[0]))
                self.send_header('X-Frame-Height', str(dimensions[1]))
                if vision is not None:
                    self.send_header('X-Pi-Vision', json.dumps(vision, separators=(',', ':'), allow_nan=False))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Length', str(len(jpeg)))
                self.end_headers()
                self.wfile.write(jpeg)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as exc:
                self.reply({'error':str(exc)}, 409)
            return
        if path == "/api/state":
            return self.reply(self.server.app.state())
        if path == '/api/assistant/status':
            return self.reply(self.server.app.assistant.status())
        if path == '/api/vision/status':
            return self.reply(self.server.app.vision.status())
        if path == "/api/live":
            query=parse_qs(urlparse(self.path).query)
            after = query.get("logs_after", ["0"])[0]
            if not after.isdigit() or len(after) > 20:
                return self.reply({"error": "日志游标无效"}, 400)
            revision=query.get('deployments_after',[None])[0]
            if revision is not None and (not revision.isdigit() or len(revision)>20):
                return self.reply({'error':'部署游标无效'},400)
            return self.reply(self.server.app.state(light=True, logs_after=int(after),deployments_after=int(revision) if revision is not None else None))
        if path == '/api/deployments':
            query=parse_qs(urlparse(self.path).query)
            try:return self.reply(self.server.app.deployments.history(query.get('before',[''])[0],int(query.get('limit',['30'])[0])))
            except ValueError as exc:return self.reply({'error':str(exc)},400)
        if path.startswith("/api/tasks/"):
            with self.server.app.lock:
                task = self.server.app.tasks.get(path.rsplit("/", 1)[-1])
                snapshot = dict(task, event_revision=task.get("event_revision", len(task.get("events", [])))) if task else None
                return self.reply({"task": snapshot}) if task else self.reply({"error":"任务不存在"},404)
        if path == "/api/bootstrap":
            return self.reply({"csrf": self.server.csrf, "version": VERSION, "app": "pi-control", "control_origin": getattr(self.server, 'control_origin', '')})
        if path == '/api/discovery/networks':
            from panel.discovery import networks
            try:return self.reply({'networks':networks()})
            except ValueError as exc:return self.reply({'error':str(exc)},400)
        if path == "/api/packages":
            return self.reply({'packages':self.server.app.deployments.packages.list()})
        file = ROOT/"web"/("index.html" if path == "/" else unquote(path).lstrip("/"))
        if not file.resolve().is_relative_to((ROOT/"web").resolve()) or not file.is_file():
            return self.reply({"error": "页面不存在"}, 404)
        info = file.stat()
        etag = '"%x-%x"' % (info.st_mtime_ns, info.st_size)
        cached = self.headers.get('If-None-Match') == etag
        self.send_response(304 if cached else 200)
        mime = {'.js':'text/javascript','.css':'text/css','.html':'text/html','.svg':'image/svg+xml'}.get(file.suffix) or mimetypes.guess_type(str(file))[0] or 'application/octet-stream'
        self.send_header("Content-Type", mime+("; charset=utf-8" if file.suffix in (".html", ".js", ".css") else ""))
        control_origin = getattr(self.server, 'control_origin', '')
        self.send_header("Content-Security-Policy", f"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self' {control_origin}; frame-src 'self' http://127.0.0.1:* http://localhost:*; form-action 'self' http://127.0.0.1:* http://localhost:*; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", etag)
        if not cached:self.send_header("Content-Length", str(info.st_size))
        self.end_headers()
        if not cached:
            with file.open('rb') as stream:
                try:shutil.copyfileobj(stream,self.wfile,64*1024)
                except (BrokenPipeError,ConnectionResetError):pass

    def do_POST(self):
        path = urlparse(self.path).path.strip('/').split('/')
        bulk = path in (['api','deployments','upload'], ['api','vision','import']) or (len(path)==5 and path[:2]==['api','robots'] and path[3:]==['music','upload'])
        slots = getattr(self.server, 'uploads', None) if bulk else None
        if slots is not None and not slots.acquire(blocking=False):
            return self.reply({'error':'上传任务繁忙，请稍后重试'}, 503)
        try:
            return self._do_POST()
        finally:
            if slots is not None:
                slots.release()

    def _do_POST(self):
        if not self.valid_origin() or not secrets.compare_digest(self.headers.get("X-Pi-Token", ""), self.server.csrf):
            return self.reply({"error": "请求来源或页面令牌不匹配，请刷新面板"}, 403)
        route = urlparse(self.path)
        path = route.path.strip("/").split("/")
        app = self.server.app
        try:
            length = int(self.headers.get("Content-Length", "0"))
            is_audio = len(path)==5 and path[:2]==['api','robots'] and path[3:]==['music','upload']
            is_model = path == ['api','vision','import']
            maximum = MAX_MODEL_BYTES if is_model else 200*1024*1024 if path==['api','deployments','upload'] else 50*1024*1024 if is_audio else 32*1024 if path[:2]==['api','assistant'] else 64*1024
            maximum = min(maximum, getattr(self.server, 'body_limit', maximum))
            if length < 0 or length > maximum:
                raise ValueError("请求内容超过大小限制（%s KB）" % (maximum//1024))
            if path==['api','deployments','upload'] or is_audio or is_model:
                name=parse_qs(route.query).get('name',[''])[0]
                with tempfile.TemporaryFile(mode='w+b') as upload:
                    remaining=length
                    while remaining:
                        chunk=self.rfile.read(min(64*1024,remaining))
                        if not chunk:raise ValueError('请求未完整接收，请重试')
                        upload.write(chunk);remaining-=len(chunk)
                    upload.seek(0)
                    if is_model:
                        return self.reply(app.vision.import_file(name, upload))
                    if not is_audio:
                        return self.reply(app.deployments.packages.import_zip_file(name,upload))
                    session=app.get_session(path[2])
                    result=session.upload_music_file(name,upload)
                with session.lock:
                    session.metadata['music']=result['music']
                    session.metadata_changed()
                app.log('info','音频已上传：'+result['name'],path[2])
                return self.reply(result)
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("请求未完整接收，请重试")
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError("请求内容必须是JSON对象")
            if path == ['api', 'development', 'start']:
                result = app.development.start(body)
            elif path == ['api', 'development', 'status']:
                result = app.development.status()
            elif path == ['api', 'development', 'stop']:
                result = app.development.stop(body.get('id'))
            elif path == ['api', 'development', 'forward']:
                result = app.development.forward(body)
            elif path == ['api','assistant','prepare']:
                result=app.assistant.prepare()
            elif path == ['api','assistant','ask']:
                if not isinstance(body,dict):
                    raise ValueError('问题格式无效')
                result=app.assistant.ask(body,app.assistant_context())
            elif path == ['api','discovery','scan']:
                with app.store.lock:profiles=list(app.store.robots)
                result=app.discovery.scan(body.get('network',''),profiles)
            elif path == ['api','deployments','import-local']:
                result=app.deployments.packages.import_local(body.get('path',''))
            elif path == ['api','deployments','prepare']:
                result=app.deployments.prepare(body['package'],body['robot'],body.get('label',''))
            elif len(path)==4 and path[:2]==['api','deployments']:
                result=app.deployments.action(path[2],path[3],body)
            elif path == ["api", "robots"]:
                item = validate_robot(body)
                with app.store.lock:
                    if any(r["id"] == item["id"] for r in app.store.robots):
                        raise ValueError("机器人编号重复")
                    app.store.robots.append(item)
                    app.store.persist()
                result = item
            elif path == ["api", "service", "stop"]:
                if app.control_operations or any(app.deployments.busy(r['id']) for r in app.store.robots) or any(k.active for k in app.keyboards.values()) or any(t["state"] not in ("completed", "failed", "cancelled", "unverified") for t in app.tasks.values()):
                    raise ValueError("仍有运行或状态待确认的任务，请先处理任务")
                self.reply({"stopping": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            elif len(path) == 5 and path[:2] == ['api','robots'] and path[3] == 'head':
                operation = path[4]
                if operation == 'start': result = app.start_head(path[2], body)
                elif operation == 'input': result = app.head_input(path[2], body)
                elif operation == 'stop': result = app.stop_head(path[2], body)
                else: raise ValueError('未知头部操作')
            elif len(path) == 5 and path[:2] == ['api','robots'] and path[3] == 'camera':
                camera = app.get_session(path[2]).camera
                if path[4] == 'list':
                    result = camera.list()
                elif path[4] == 'start':
                    result = camera.start(body.get('device'), body.get('view','left'), body.get('resolution',720), body.get('fps',30))
                elif path[4] == 'stop':
                    if not body.get('id'):
                        raise ValueError('缺少相机预览标识')
                    result = camera.stop(body['id'])
                else:
                    raise ValueError('未知摄像头操作')
            elif len(path) == 5 and path[:2] == ["api", "robots"] and path[3] == "keyboard":
                identifier, operation = path[2], path[4]
                if operation == "start":
                    result = app.start_keyboard(identifier, body)
                elif operation == "input":
                    result = app.keyboard_input(identifier, body)
                elif operation == "stop":
                    result = app.stop_keyboard(identifier, body)
                else:
                    raise ValueError("未知键盘操作")
            elif len(path) == 4 and path[:2] == ["api", "robots"]:
                identifier, operation = path[2:]
                if operation == "connect":
                    result = app.connect(identifier, body)
                elif operation == "disconnect":
                    result = app.disconnect(identifier)
                elif operation == "remove":
                    app.disconnect(identifier)
                    with app.store.lock:
                        app.store.robots = [r for r in app.store.robots if r["id"] != identifier]
                        app.store.persist()
                    result = {"removed": True}
                elif operation == "update":
                    item = validate_robot(dict(body, id=identifier))
                    app.store.get_robot(identifier)
                    app.disconnect(identifier)
                    with app.store.lock:
                        app.store.robots = [item if r["id"] == identifier else r for r in app.store.robots]
                        app.store.persist()
                    result = item
                elif operation == "mode":
                    result = app.operation(identifier, "mode", owner=body["owner"])
                elif operation == "system-mode":
                    result = app.change_system_mode(identifier, body)
                elif operation == "inventory":
                    result = app.operation(identifier, "inventory")
                elif operation == 'refresh-unlock':
                    result = app.refresh_unlock(identifier)
                elif operation == "bindings":
                    result = app.bindings(identifier)
                elif operation == "binding-save":
                    result = app.bindings(identifier,body)
                elif operation == "music-list":
                    result = app.operation(identifier, "music-list")
                else:
                    raise ValueError("未知机器人操作")
            elif path == ["api", "sequences", "save"]:
                result = app.save_sequence(body)
            elif path == ["api", "tasks", "run"]:
                result = app.run_sequence(body.get("targets"), body.get("steps"), body.get("site_ready"), body.get("sequence_id"))
            elif len(path) == 4 and path[:2] == ["api", "tasks"] and path[3] == "cancel":
                result = app.cancel_task(path[2])
            elif len(path) == 4 and path[:2] == ["api", "tasks"] and path[3] == "reconcile":
                result = app.reconcile_task(path[2])
            elif path == ["api", "music", "command"]:
                audio = body["audio"]
                if audio.get("action") not in ("play", "pause", "resume", "stop"):
                    raise ValueError("未知音乐操作")
                if not isinstance(audio.get("volume", .8), (int, float)) or not 0 <= audio.get("volume", .8) <= 1:
                    raise ValueError("音量范围为 0–100%")
                targets = body.get("targets", [])
                if not isinstance(targets, list) or not targets or len(targets) != len(set(targets)):
                    raise ValueError("请选择音乐播放机器人")
                def perform(robot):
                    try:
                        result = app.operation(robot, "audio", audio=audio)
                        return {"robot": robot, "ok": True, "result": result}
                    except Exception as exc:
                        return {"robot": robot, "ok": False, "error": str(exc)}
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(targets))) as executor:
                    result = {"results": list(executor.map(perform, targets))}
            else:
                return self.reply({"error": "接口不存在"}, 404)
            self.reply(result)
        except TimeoutError:
            self.reply({"error":"请求读取超时，请重试"}, 408)
        except HostKeyRequired as exc:
            self.reply({"error": str(exc), "host_key_required": True, "host": exc.host, "fingerprint": exc.fingerprint}, 409)
        except (ValueError, KeyError, TypeError) as exc:
            self.reply({"error": str(exc)}, 400)
        except Exception as exc:
            self.reply({"error": str(exc)}, 502)


class ControlHTTPServer(PanelHTTPServer):
    """Only short keyboard input/stop requests; never upload, infer or open SSH."""
    max_connections = 8
    request_timeout = .35
    body_limit = 2048


class ControlHandler(Handler):
    def valid_origin(self):
        host = self.headers.get('Host', '')
        origin = self.headers.get('Origin')
        return host == f'127.0.0.1:{self.server.server_port}' and (not origin or origin in self.server.page_origins)

    def end_headers(self):
        origin = self.headers.get('Origin')
        if self.valid_origin() and origin:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Vary', 'Origin')
        self.send_header('Connection', 'close')
        super().end_headers()

    def control_route(self):
        path = urlparse(self.path).path.strip('/').split('/')
        return len(path) == 5 and path[:2] == ['api', 'robots'] and path[3] in ('keyboard', 'head') and path[4] in ('input', 'stop')

    def do_OPTIONS(self):
        requested = {s.strip().lower() for s in self.headers.get('Access-Control-Request-Headers', '').split(',') if s.strip()}
        if not self.valid_origin() or not self.control_route() or self.headers.get('Access-Control-Request-Method') != 'POST' or not requested <= {'content-type', 'x-pi-token'}:
            return self.reply({'error': '请求来源或接口不匹配'}, 403)
        self.send_response(204)
        self.send_header('Access-Control-Allow-Methods', 'POST')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-Pi-Token')
        self.send_header('Access-Control-Max-Age', '600')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        self.reply({'error': '接口不存在'}, 404)

    def do_POST(self):
        if not self.control_route():
            return self.reply({'error': '接口不存在'}, 404)
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            return self.reply({'error': '请求长度无效'}, 400)
        return self._do_POST()


def main(argv=None):
    for output in (sys.stdout,sys.stderr):
        if hasattr(output,"reconfigure"):output.reconfigure(encoding="utf-8",errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args(argv)
    DATA.mkdir(parents=True, exist_ok=True)
    app = App()
    app.store.persist()
    server = PanelHTTPServer(("127.0.0.1", args.port), Handler)
    server.app, server.csrf = app, secrets.token_urlsafe(32)
    server.start_control()
    print("Pi 机器人控制面板：http://127.0.0.1:%s" % args.port, flush=True)
    print("启动仅提供本机界面，连接和控制需要在面板中主动操作。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.close()


if __name__ == "__main__":
    main()
