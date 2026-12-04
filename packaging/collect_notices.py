"""Collect redistribution notices before a build (use the build environment)."""
import importlib.metadata as metadata
import sys
from pathlib import Path
root=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(root))
from panel.version import VERSION
parts=[f'Pi Control {VERSION} — third-party components',
       'CPython: https://docs.python.org/3/license.html',
       'PyInstaller bootloader distribution exception: https://pyinstaller.org/en/stable/license.html']
python_license=root/'packaging/PYTHON_LICENSE.txt'
if python_license.exists():parts.append(python_license.read_text(encoding='utf-8'))
for name in ['paramiko','PyYAML','psutil','bcrypt','cryptography','cffi','PyNaCl','pycparser','invoke','pyinstaller']:
 d=metadata.distribution(name);parts.append('\n=== '+name+' '+d.version+' ===')
 for f in d.files or []:
  if any(n in f.name.lower() for n in ('license','copying')) and d.locate_file(f).is_file():
   try:parts.append(d.locate_file(f).read_text(encoding='utf-8'))
   except UnicodeError:pass
for license in sorted((root/'packaging/assistant-licenses').glob('*')):
 parts.append('\n=== '+license.name+' ===\n'+license.read_text(encoding='utf-8'))
parts.append('Local inference: llama.cpp b12318, https://github.com/ggml-org/llama.cpp. Model: Qwen/Qwen3.5-0.8B, Unsloth GGUF Q8_0 conversion; model downloaded separately, Apache-2.0.')
(root/'packaging/THIRD_PARTY_NOTICES.txt').write_text('\n'.join(parts),encoding='utf-8')
