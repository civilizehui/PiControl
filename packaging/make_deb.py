"""Assemble an Ubuntu 24.04 amd64 package without modifying the build host."""
from pathlib import Path
import shutil,subprocess,sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from panel.version import VERSION
root=Path(__file__).resolve().parent.parent
stage=root/'.build/deb-root'
if stage.exists():shutil.rmtree(stage)
bundle=root/'.build/linux/dist/PiControl'
shutil.copytree(bundle,stage/'opt/pi-control')
(stage/'DEBIAN').mkdir()
size=sum(p.stat().st_size for p in bundle.rglob('*') if p.is_file())//1024
(stage/'DEBIAN/control').write_text(f'''Package: pi-control
Version: {VERSION}
Section: utils
Priority: optional
Architecture: amd64
Maintainer: Pi Control Project <noreply@localhost>
Installed-Size: {size}
Depends: libc6 (>= 2.39), zlib1g, libgcc-s1, libstdc++6, libgomp1, libssl3t64, ca-certificates, libnss3, libnspr4, libasound2t64, libgbm1, libegl1, libxkbcommon0, libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-render-util0, libxcb-shape0, libxcb-xinerama0, libxcb-xkb1, libxcomposite1, libxdamage1, libxrandr2, libxtst6, libfontconfig1
Recommends: xdg-utils
Description: Local MiniPi robot control panel
 Standalone desktop control panel with SSH transport, action sequencing,
 keyboard drive, camera preview and local ONNX object detection.
 No robot connection or motion occurs at startup.
''',encoding='utf-8')
for directory in ['usr/bin','usr/share/applications','usr/share/icons/hicolor/scalable/apps','usr/share/doc/pi-control']:(stage/directory).mkdir(parents=True,exist_ok=True)
launcher=stage/'usr/bin/pi-control';launcher.write_text('#!/bin/sh\nexec /opt/pi-control/PiControl "$@"\n');launcher.chmod(0o755)
shutil.copy2(root/'Pi Control.desktop',stage/'usr/share/applications/pi-control.desktop')
shutil.copy2(root/'web/favicon.svg',stage/'usr/share/icons/hicolor/scalable/apps/pi-control.svg')
shutil.copy2(root/'packaging/THIRD_PARTY_NOTICES.txt',stage/'usr/share/doc/pi-control/copyright')
release=root/'release';release.mkdir(exist_ok=True)
subprocess.run(['dpkg-deb','--root-owner-group','--build',str(stage),str(release/f'pi-control_{VERSION}_amd64.deb')],check=True)
