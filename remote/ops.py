"""One requested operation; no operations on import."""
import json
import fcntl
from pathlib import Path
import sys
from control_core import Bridge, live_input_graph
from inventory import agent_config, music_files, read_inventory


def main():
    request = json.load(sys.stdin)
    op = request["op"]
    if op == "inventory":
        result = read_inventory()
    elif op in ("bindings","binding-save"):
        from bindings import execute
        result = execute(request,write=op=="binding-save")
    elif op == "music-list":
        result = music_files((agent_config() or {}).get("config"))
    elif op == "system-mode":
        from system_modes import execute
        result = execute(request)
    elif op == "reconcile-wave":
        from trajectory import reconcile
        result = reconcile(request["directory"])
    elif op == 'refresh-unlock':
        from recovery import execute
        result = execute(request)
    elif op == "edit-plan":
        directory = Path(request["directory"]).resolve()
        if directory.parent != Path("/tmp/pi_control_panel_jobs"):
            raise ValueError("任务目录无效")
        with (directory / "queue.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            old = json.loads((directory / "plan.json").read_text())
            state_file = directory / "state.json"
            frozen = json.loads(state_file.read_text())["index"]+1 if state_file.exists() else 0
            steps = request["steps"]
            if steps[:frozen] != old["steps"][:frozen]:
                raise ValueError("已开始的步骤不能修改，请只编辑后续步骤")
            old["steps"] = steps
            temp = directory / "plan.next.json"
            temp.write_text(json.dumps(old, ensure_ascii=False))
            temp.replace(directory / "plan.json")
            result = {"updated": True, "frozen": frozen}
    else:
        bridge = Bridge(request["robot_id"], port=int(request.get("agent_port", 48900)))
        heartbeat = bridge.ping()
        if op == "mode":
            if request["owner"] not in ("agent", "gamepad"):
                raise ValueError("未知控制来源")
            with open("/tmp/pi_panel_finite_task.lock", "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = bridge.command("mode", mode=request["owner"])
            result["graph"] = live_input_graph()
            result["heartbeat"] = bridge.ping()
        elif op == "audio":
            result = bridge.command("audio", audio=request["audio"])
        elif op == "stop":
            result = bridge.command("stop")
        else:
            raise ValueError("不支持的操作")
    print(json.dumps({"type": "result", "result": result}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"type": "error", "message": str(exc)}, ensure_ascii=False), flush=True)
        sys.exit(1)
