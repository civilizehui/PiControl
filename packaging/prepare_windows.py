"""Download official Windows CPython and pinned wheels; no credentials involved."""
from pathlib import Path
import subprocess,sys,urllib.request,zipfile
root=Path(__file__).resolve().parent.parent
build=root/'.build/windows';build.mkdir(parents=True,exist_ok=True)
archive=build/'python.zip'
if not archive.exists():urllib.request.urlretrieve('https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip',archive)
python=build/'python';site=python/'Lib/site-packages';site.mkdir(parents=True,exist_ok=True)
with zipfile.ZipFile(archive) as z:z.extractall(python)
subprocess.run([sys.executable,'-m','pip','download','--only-binary=:all:','--platform','win_amd64','--python-version','313','--implementation','cp','--abi','cp313','--dest',str(build/'wheels'),'-r',str(root/'packaging/requirements-runtime-lock.txt'),'pyinstaller==6.22.3','pyinstaller-hooks-contrib==2026.10','pefile==2024.8.26','pywin32-ctypes==0.2.3'],check=True)
for wheel in (build/'wheels').glob('*.whl'):
 with zipfile.ZipFile(wheel) as z:z.extractall(site)
(python/'python313._pth').write_text('python313.zip\n.\nLib/site-packages\nimport site\n')
