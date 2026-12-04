"""Generate notices from the collected license files."""
from pathlib import Path
import sys
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from panel.version import VERSION
parts=['Pi Control '+VERSION+' — third-party licenses',
       'These licenses apply to their respective components. Corresponding library sources are provided in third_party/sources.']
for path in sorted((root/'third_party/licenses').rglob('*')):
    if path.is_file():
        parts.append('\n=== '+str(path.relative_to(root/'third_party/licenses'))+' ===\n'+path.read_text(errors='replace'))
(root/'packaging/THIRD_PARTY_NOTICES.txt').write_text('\n'.join(parts),encoding='utf-8')
