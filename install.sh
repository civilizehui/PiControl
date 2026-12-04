#!/usr/bin/env bash
set -euo pipefail
panel_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
panel_runtime="${PI_PANEL_PYTHON:-python3}"
"$panel_runtime" -m venv "$panel_root/.venv"
"$panel_root/.venv/bin/python" -m pip install -r "$panel_root/requirements.txt"
printf '%s\n' '环境已就绪。打开 launch.sh 或 Pi Control.desktop 启动软件。'
mkdir -p "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/scalable/apps"
"$panel_root/.venv/bin/python" - "$panel_root" <<'PY'
import pathlib,sys
root=pathlib.Path(sys.argv[1])
def quote(value):return '"'+str(value).replace('\\','\\\\').replace('"','\\"').replace('`','\\`').replace('$','\\$').replace('%','%%')+'"'
text=(root/'Pi Control.desktop').read_text(encoding='utf-8').replace('Exec=pi-control','Exec='+quote(root/'launch.sh'))
(pathlib.Path.home()/'.local/share/applications/pi-control-source.desktop').write_text(text,encoding='utf-8')
import shutil
shutil.copy2(root/'web/favicon.svg',pathlib.Path.home()/'.local/share/icons/hicolor/scalable/apps/pi-control.svg')
PY
