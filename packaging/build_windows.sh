#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
.venv/bin/python packaging/prepare_windows.py
.venv/bin/python packaging/collect_notices.py
docker build -t pi-control-windows-build -f packaging/Dockerfile.windows packaging
docker run --rm -e LC_ALL=C.UTF-8 -v "$PWD:/work" -w /work pi-control-windows-build bash -c 'Xvfb :99 -screen 0 1280x1024x24 -ac >/tmp/xvfb.log 2>&1 & export DISPLAY=:99; wine64 "Z:\work\.build\windows\python\python.exe" "Z:\work\packaging\build.py"'
