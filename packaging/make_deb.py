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
Depends: libc6 (>= 2.39), zlib1g, libgcc-s1, libstdc++6, libgomp1, libssl3t64, ca-certificates
Recommends: xdg-utils
Description: Local MiniPi robot control panel
 Browser-based desktop control panel with SSH transport, action sequencing,
 keyboard drive, camera preview and an offline operating manual.
 Requires a modern browser. No robot connection or motion occurs at startup.
''',encoding='utf-8')
for directory in ['usr/bin','usr/share/applications','usr/share/icons/hicolor/scalable/apps','usr/share/doc/pi-control']:(stage/directory).mkdir(parents=True,exist_ok=True)
launcher=stage/'usr/bin/pi-control';launcher.write_text('#!/bin/sh\nexec /opt/pi-control/PiControl "$@"\n');launcher.chmod(0o755)
shutil.copy2(root/'Pi Control.desktop',stage/'usr/share/applications/pi-control.desktop')
shutil.copy2(root/'web/favicon.svg',stage/'usr/share/icons/hicolor/scalable/apps/pi-control.svg')
shutil.copy2(root/'packaging/THIRD_PARTY_NOTICES.txt',stage/'usr/share/doc/pi-control/copyright')
for name in (VERSION+'正式版更新报告.md', VERSION+'正式版更新报告.html', 'memory-curves.png'):
    document=root/'docs'/('release-'+VERSION)/name
    if document.is_file():shutil.copy2(document,stage/'usr/share/doc/pi-control'/name)
release=root/'release';release.mkdir(exist_ok=True)
subprocess.run(['dpkg-deb','--root-owner-group','--build',str(stage),str(release/f'pi-control_{VERSION}_amd64.deb')],check=True)
