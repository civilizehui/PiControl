#!/usr/bin/env python3
"""Local robot control service. No robot actions occur at startup."""
import argparse
import concurrent.futures
import json
import mimetypes
from pathlib import Path
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from panel.app import App
from panel.model import ROOT, DATA, validate_robot
from panel.transport import HostKeyRequired


class Handler(BaseHTTPRequestHandler):
    server_version = "PiPanel/0.5"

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
        if path == "/api/state":
            return self.reply(self.server.app.state())
        if path == "/api/live":
            after = parse_qs(urlparse(self.path).query).get("logs_after", ["0"])[0]
            if not after.isdigit():
                return self.reply({"error": "日志游标无效"}, 400)
            return self.reply(self.server.app.state(light=True, logs_after=int(after)))
        if path.startswith("/api/tasks/"):
            with self.server.app.lock:
                task = self.server.app.tasks.get(path.rsplit("/", 1)[-1])
                snapshot = dict(task, event_revision=task.get("event_revision", len(task.get("events", [])))) if task else None
                return self.reply({"task": snapshot}) if task else self.reply({"error":"任务不存在"},404)
        if path == "/api/bootstrap":
            return self.reply({"csrf": self.server.csrf, "version": "0.5.0"})
        if path == "/api/packages":
            return self.reply({'packages':self.server.app.deployments.packages.list()})
        file = ROOT/"web"/("index.html" if path == "/" else unquote(path).lstrip("/"))
        if not file.resolve().is_relative_to((ROOT/"web").resolve()) or not file.is_file():
            return self.reply({"error": "页面不存在"}, 404)
        body = file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(str(file))[0] or "application/octet-stream")+("; charset=utf-8" if file.suffix in (".html", ".js", ".css") else ""))
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self.valid_origin() or not secrets.compare_digest(self.headers.get("X-Pi-Token", ""), self.server.csrf):
            return self.reply({"error": "请求来源或页面令牌不匹配，请刷新面板"}, 403)
        route = urlparse(self.path)
        path = route.path.strip("/").split("/")
        app = self.server.app
        try:
            length = int(self.headers.get("Content-Length", "0"))
            maximum=200*1024*1024 if path==['api','deployments','upload'] else 50*1024*1024
            if length < 0 or length > maximum:
                raise ValueError("单个上传文件最大 %s MB" % (maximum//1024//1024))
            raw = self.rfile.read(length)
            if path==['api','deployments','upload']:
                name=parse_qs(route.query).get('name',[''])[0]
                return self.reply(app.deployments.packages.import_zip(name,raw))
            if len(path) == 5 and path[:2] == ["api", "robots"] and path[3:] == ["music", "upload"]:
                name = parse_qs(route.query).get("name", [""])[0]
                session = app.get_session(path[2])
                result = session.upload_music(name, raw)
                with session.lock:
                    session.metadata["music"] = result["music"]
                    session.metadata_changed()
                app.log("info", "音频已上传："+result["name"], path[2])
                return self.reply(result)
            body = json.loads(raw or b"{}")
            if path == ['api','deployments','import-local']:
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
                    app.disconnect(identifier)
                    item = validate_robot(dict(body, id=identifier))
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
        except HostKeyRequired as exc:
            self.reply({"error": str(exc), "host_key_required": True, "host": exc.host, "fingerprint": exc.fingerprint}, 409)
        except (ValueError, KeyError, TypeError) as exc:
            self.reply({"error": str(exc)}, 400)
        except Exception as exc:
            self.reply({"error": str(exc)}, 502)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    app = App()
    app.store.persist()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.app, server.csrf = app, secrets.token_urlsafe(32)
    print("Pi 机器人控制面板：http://127.0.0.1:%s" % args.port, flush=True)
    print("启动仅提供本机界面，连接和控制需要在面板中主动操作。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
        server.server_close()


if __name__ == "__main__":
    main()
