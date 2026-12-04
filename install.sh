#!/usr/bin/env bash
set -euo pipefail
panel_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
panel_runtime="${PI_PANEL_PYTHON:-python3}"
panel_bundle="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
if [ -x "$panel_bundle" ]; then panel_runtime="$panel_bundle"; fi
"$panel_runtime" -m venv "$panel_root/.venv"
"$panel_root/.venv/bin/python" -m pip install -r "$panel_root/requirements.txt"
printf '%s\n' '环境已就绪。打开 launch.sh 或 Pi Control.desktop 启动软件。'
