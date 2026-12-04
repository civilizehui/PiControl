"""Run with the target platform's Python. Release resources use an allowlist."""
from pathlib import Path
import os
import subprocess
import sys

ROOT=Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0,str(ROOT))
from panel.version import VERSION
windows=sys.platform=='win32'
platform='windows' if windows else 'linux'
command=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--name','PiControl',
         '--onefile' if windows else '--onedir','--distpath',str(ROOT/'.build'/platform/'dist'),
         '--workpath',str(ROOT/'.build'/platform/'work'),'--specpath',str(ROOT/'.build'/platform),
         '--add-data',str(ROOT/'web')+os.pathsep+'web',
         '--add-data',str(ROOT/'docs/robot139_reference_inventory.json')+os.pathsep+'docs',
         '--add-data',str(ROOT/'packaging/THIRD_PARTY_NOTICES.txt')+os.pathsep+'.',
         '--exclude-module','numpy','--exclude-module','onnx','--exclude-module','tkinter',
         '--exclude-module','pytest','--exclude-module','coverage']
command+=['--add-data',str(ROOT/'assistant_runtime'/platform)+os.pathsep+'assistant_runtime/'+platform]
release_docs=ROOT/'docs'/('release-'+VERSION)
for name in (VERSION+'正式版更新报告.md', VERSION+'正式版更新报告.html', 'memory-curves.png'):
    document=release_docs/name
    if release_docs.is_dir():
        if not document.is_file():
            raise FileNotFoundError('Missing release document (check build locale): '+str(document))
        command+=['--add-data',str(document)+os.pathsep+'docs/release-'+VERSION]
if not windows:
    import ssl
    extra_ca=Path(ssl.__file__).parent/'codex-rejected-cas.pem'
    if extra_ca.is_file():
        command+=['--add-data',str(extra_ca)+os.pathsep+'.']
for helper in sorted((ROOT/'remote').glob('*.py')):
    command+=['--add-data',str(helper)+os.pathsep+'remote']
if windows:
    version_file=ROOT/'.build/windows/version-info.txt'
    version_file.parent.mkdir(parents=True,exist_ok=True)
    numbers=tuple(map(int,VERSION.split('.')))+(0,)
    strings={'FileDescription':'Pi Control','FileVersion':VERSION,'ProductName':'Pi Control',
             'ProductVersion':VERSION,'OriginalFilename':'PiControl.exe','Comments':'Remote development preview'}
    entries=','.join('StringStruct(%r,%r)' % pair for pair in strings.items())
    version_file.write_text("VSVersionInfo(ffi=FixedFileInfo(filevers=%r,prodvers=%r,mask=0x3f,flags=0,OS=0x40004,fileType=1,subtype=0,date=(0,0)),kids=[StringFileInfo([StringTable('040904B0',[%s])]),VarFileInfo([VarStruct('Translation',[1033,1200])])])" % (numbers,numbers,entries),encoding='utf-8')
    command+=['--windowed','--version-file',str(version_file)]
command+=[str(ROOT/'launcher.py')]
subprocess.run(command,check=True)
