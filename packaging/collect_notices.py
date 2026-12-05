"""Generate notices from the collected license files."""
from pathlib import Path
from importlib.metadata import PackageNotFoundError, distribution
import sys
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from panel.version import VERSION
parts=['Pi Control '+VERSION+' — third-party licenses',
       'These licenses apply to their respective components. Corresponding library sources are provided in third_party/sources.']
for path in sorted((root/'third_party/licenses').rglob('*')):
    if path.is_file():
        parts.append('\n=== '+str(path.relative_to(root/'third_party/licenses'))+' ===\n'+path.read_text(errors='replace'))

for package in ('onnxruntime', 'numpy', 'Pillow', 'flatbuffers', 'protobuf', 'sympy', 'mpmath', 'packaging'):
    try:
        dependency = distribution(package)
    except PackageNotFoundError:
        continue
    for path in dependency.files or ():
        if not (path.name.lower().startswith(('license', 'copying', 'thirdpartynotices')) and
                ('.dist-info' in str(path) or path.parts[0] == 'onnxruntime')):
            continue
        filename = dependency.locate_file(path)
        if filename.is_file():
            text = '\n'.join(line.rstrip() for line in filename.read_text(errors='replace').splitlines())
            parts.append(f'\n=== {package} {dependency.version} / {path} ===\n'+text)

try:
    qt = distribution('PySide6')
except PackageNotFoundError:
    pass
else:
    parts.append(f"""
=== Qt for Python / PySide6, Shiboken6 and Qt {qt.version} ===
Copyright The Qt Company Ltd and respective contributors. These Qt components are
provided under the GNU Lesser General Public License, version 3. Qt WebEngine
also includes portions of Chromium under their respective licenses.
Qt for Python source: https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v{qt.version}
Qt and WebEngine source: https://download.qt.io/archive/qt/6.10/{qt.version}/single/
Qt notices: https://doc.qt.io/qt-6.10/licenses-used-in-qt.html
Qt for Python notices: https://doc.qt.io/qtforpython-6.10/licenses.html
WebEngine notices: https://doc.qt.io/qtforpython-6.10/overviews/qtwebengine-licensing.html
""")
(root/'packaging/THIRD_PARTY_NOTICES.txt').write_text('\n'.join(parts),encoding='utf-8')
