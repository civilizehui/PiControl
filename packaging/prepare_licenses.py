"""Collect component licenses and the corresponding Python library sources."""
from pathlib import Path
import concurrent.futures
import hashlib
import importlib.metadata as metadata
import json
import shutil
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from panel.version import VERSION

def fetch(url, target, digest=None):
    if not target.exists():
        with urllib.request.urlopen(url, timeout=60) as response:
            target.write_bytes(response.read())
    actual = hashlib.sha256(target.read_bytes()).hexdigest()
    if digest and actual != digest:
        raise ValueError('Source checksum mismatch: '+target.name)
    return actual


def main():
    target = ROOT/'third_party'
    licenses = target/'licenses'
    sources = target/'sources'
    licenses.mkdir(parents=True, exist_ok=True)
    sources.mkdir(exist_ok=True)
    records = []
    names = ['paramiko','PyYAML','psutil','bcrypt','cryptography','cffi','PyNaCl','pycparser','invoke']
    for name in names:
        dist = metadata.distribution(name)
        record = dict(name=name, version=dist.version, licenses=[])
        for path in dist.files or []:
            if any(term in Path(path).name.lower() for term in ('license', 'copying', 'notice')):
                origin = dist.locate_file(path)
                if origin.is_file():
                    dest = licenses/name/str(path)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(origin, dest)
                    record['licenses'].append(str(dest.relative_to(target)))
        records.append(record)

    def source(record):
        url = 'https://pypi.org/pypi/%s/%s/json' % (record['name'],record['version'])
        with urllib.request.urlopen(url, timeout=30) as response:
            data = json.load(response)
        entry = next(x for x in data['urls'] if x['packagetype']=='sdist')
        dest = sources/entry['filename']
        record.update(source=str(dest.relative_to(target)), source_url=entry['url'],
                      source_sha256=fetch(entry['url'],dest,entry['digests']['sha256']))
        return record

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(source, records))
    for origin in (ROOT/'packaging/assistant-licenses').glob('*'):
        shutil.copyfile(origin,licenses/origin.name)
    shutil.copyfile(ROOT/'packaging/PYTHON_LICENSE.txt',licenses/'CPython-LICENSE.txt')
    extra = {
        'OpenSSL-3-LICENSE.txt':'https://raw.githubusercontent.com/openssl/openssl/openssl-3.0/LICENSE.txt',
        'LLVM-OpenMP-LICENSE.txt':'https://raw.githubusercontent.com/llvm/llvm-project/main/openmp/LICENSE.TXT',
        'nlohmann-json-LICENSE.txt':'https://raw.githubusercontent.com/nlohmann/json/v3.12.0/LICENSE.MIT',
        'libyaml-LICENSE.txt':'https://raw.githubusercontent.com/yaml/libyaml/0.2.5/License',
        'Node-LICENSE.txt':'https://raw.githubusercontent.com/nodejs/node/v24.22.1/LICENSE',
    }
    for name,url in extra.items():
        digest = fetch(url,licenses/name)
        records.append(dict(name=name,license_url=url,license_sha256=digest,licenses=['licenses/'+name]))
    for name in ['libssl3t64','libstdc++6','libgcc-s1','libgomp1','libffi8']:
        origin=Path('/usr/share/doc')/name/'copyright'
        if origin.is_file():
            shutil.copyfile(origin,licenses/(name+'-copyright.txt'))
    for name in ['Apache-2.0','GPL-3','LGPL-2.1','GFDL-1.3']:
        origin=Path('/usr/share/common-licenses')/name
        if origin.is_file():
            shutil.copyfile(origin,licenses/(name+'.txt'))
    manifest = dict(application='Pi Control',version=VERSION,components=records)
    (target/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    parts = ['Pi Control '+VERSION+' — third-party licenses',
             'Licenses below apply to their respective components, not to the entire application.']
    for path in sorted(licenses.rglob('*')):
        if path.is_file():
            parts.append('\n=== '+str(path.relative_to(licenses))+' ===\n'+path.read_text(errors='replace'))
    (ROOT/'packaging/THIRD_PARTY_NOTICES.txt').write_text('\n'.join(parts))
    print(json.dumps({'components':len(records),'sources':len(list(sources.iterdir()))}))


if __name__ == '__main__':
    main()
