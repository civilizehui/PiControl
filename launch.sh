#!/usr/bin/env bash
set -euo pipefail
panel_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -x "$panel_root/.venv/bin/python" ]; then
  printf '%s\n' '请先运行 install.sh 准备软件环境。'
  exit 1
fi
exec "$panel_root/.venv/bin/python" "$panel_root/launcher.py" "$@"
