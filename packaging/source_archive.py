"""Repair a source archive by including complete runtime directories.

Historical documentation is retained from the supplied archive's allowlist;
private data, model weights, build caches and experiment toolchains are excluded.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIRS = ('panel', 'remote', 'web', 'assistant_runtime')
FORBIDDEN = {'.build', '.git', '.venv', '__pycache__', 'data', 'models', 'target'}


def allowed(name):
    path = Path(name)
    return (not path.is_absolute() and '..' not in path.parts and not FORBIDDEN.intersection(path.parts)
            and path.suffix.lower() not in ('.pyc', '.pem', '.key', '.gguf'))


def source_paths(root, previous):
    root = Path(root)
    with zipfile.ZipFile(previous) as old:
        paths = {n.split('/', 1)[1] for n in old.namelist()
                 if '/' in n and not n.endswith('/') and not n.endswith('/SOURCE_MANIFEST.json')}
    for folder in RUNTIME_DIRS:
        paths.update(p.relative_to(root).as_posix() for p in (root/folder).rglob('*') if p.is_file())
    for folder in ('tests','scripts','packaging'):
        paths.update(p.relative_to(root).as_posix() for p in (root/folder).rglob('*')
                     if p.is_file() and 'rust_eval' not in p.parts and not p.name.startswith('test_rust'))
    paths = sorted(name for name in paths if allowed(name))
    for name in paths:
        path = root/name
        if not path.is_file(): raise FileNotFoundError(name)
        if not path.resolve().is_relative_to(root.resolve()): raise ValueError('Source link leaves workspace: '+name)
    return paths


def validate_resources(root, paths):
    paths = set(paths)
    # Include every local entry asset, including JS files added after a previous release.
    for name in re.findall(r'(?:src|href)="([^"]+)"', (Path(root)/'web/index.html').read_text()):
        name = name.split('?', 1)[0].lstrip('/')
        if not name or name.startswith(('http:', 'https:', '#', 'data:')): continue
        if 'web/'+name not in paths: raise ValueError('Missing web entry asset: '+name)
    for folder in ('panel', 'remote'):
        for p in (Path(root)/folder).glob('*.py'):
            if p.relative_to(root).as_posix() not in paths: raise ValueError('Missing runtime module: '+str(p))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--previous', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--version', required=True)
    a = p.parse_args()
    paths = source_paths(ROOT, a.previous)
    evidence = ROOT/'docs'/('performance-'+a.version)
    paths += [p.relative_to(ROOT).as_posix() for p in evidence.rglob('*')
              if p.is_file() and p.name not in ('source-archive.json','source-smoke.json','source-smoke.log')
              and allowed(p.relative_to(ROOT).as_posix())]
    paths = sorted(set(paths))
    validate_resources(ROOT, paths)
    manifest = {'version': a.version, 'source_archive_repair': True,
                'files': {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in paths}}
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(a.output, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as out:
        for name in paths: out.write(ROOT/name, 'PiControl-'+a.version+'/'+name)
        out.writestr('PiControl-'+a.version+'/SOURCE_MANIFEST.json', json.dumps(manifest, indent=2))
    print(json.dumps({'output': str(a.output), 'files': len(paths)+1, 'bytes': a.output.stat().st_size,
                      'sha256': hashlib.sha256(a.output.read_bytes()).hexdigest()}, indent=2))


if __name__ == '__main__':
    main()
