#!/usr/bin/env bash
set -euo pipefail
panel_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
panel_python="$panel_root/.venv/bin/python"
if [ ! -x "$panel_python" ]; then
  printf '%s\n' '请先运行 install.sh 准备软件环境。'
  exit 1
fi
mkdir -p "$panel_root/data"
if ! "$panel_python" -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8770/api/bootstrap", timeout=1)' >/dev/null 2>&1; then
  nohup "$panel_python" "$panel_root/server.py" --port 8770 > "$panel_root/data/service.log" 2>&1 < /dev/null &
  for panel_attempt in 1 2 3 4 5 6 7 8 9 10; do
    if "$panel_python" -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8770/api/bootstrap", timeout=1)' >/dev/null 2>&1; then break; fi
    sleep 0.3
  done
fi
if [ "${PI_PANEL_OPEN_BROWSER:-1}" = "1" ]; then
  "$panel_python" -c 'import webbrowser; webbrowser.open("http://127.0.0.1:8770")'
else
  printf '%s\n' 'http://127.0.0.1:8770'
fi
