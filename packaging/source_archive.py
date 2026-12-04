"""Package application source, runtime resources and dependency licenses."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIRS = ('panel', 'remote', 'web', 'resources', 'assistant_runtime', 'editor_runtime', 'third_party')
SOURCE_DIRS = RUNTIME_DIRS + ('tests', 'scripts', 'packaging', 'docs', 'history')
ROOT_FILES = ('README.md', 'CHANGELOG.md', 'server.py', 'launcher.py', 'requirements.txt', 'requirements-dev.txt',
              'launch.sh', 'install.sh', 'Pi Control.desktop', '.gitignore')
FORBIDDEN = {'.build', '.git', '.venv', '__pycache__', 'data', 'models', 'target', '.pytest_cache'}


def allowed(name):
    path = Path(name)
    return (not path.is_absolute() and '..' not in path.parts and not FORBIDDEN.intersection(path.parts)
            and path.suffix.lower() not in ('.pyc', '.pem', '.key', '.gguf'))


def source_paths(root, previous=None):
    root = Path(root)
    paths = {name for name in ROOT_FILES if (root/name).is_file()}
    for folder in SOURCE_DIRS:
        paths.update(p.relative_to(root).as_posix() for p in (root/folder).rglob('*') if p.is_file())
    paths = sorted(name for name in paths if allowed(name))
    for name in paths:
        if not (root/name).resolve().is_relative_to(root.resolve()):
            raise ValueError('Source link leaves workspace: '+name)
    return paths


def validate_resources(root, paths):
    paths = set(paths)
    for name in re.findall(r'(?:src|href)="([^"]+)"', (Path(root)/'web/index.html').read_text()):
        name = name.split('?', 1)[0].lstrip('/')
        if not name or name.startswith(('http:', 'https:', '#', 'data:')): continue
        if 'web/'+name not in paths: raise ValueError('Missing web entry asset: '+name)
    for folder in ('panel', 'remote'):
        for p in (Path(root)/folder).glob('*.py'):
            if p.relative_to(root).as_posix() not in paths: raise ValueError('Missing runtime module: '+str(p))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--version', required=True)
    a = p.parse_args()
    paths = source_paths(ROOT)
    validate_resources(ROOT, paths)
    manifest = {'version': a.version,
                'files': {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in paths}}
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(a.output, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as out:
        for name in paths: out.write(ROOT/name, 'PiControl-'+a.version+'/'+name)
        out.writestr('PiControl-'+a.version+'/SOURCE_MANIFEST.json', json.dumps(manifest, indent=2))
    print(json.dumps({'output': str(a.output), 'files': len(paths)+1, 'bytes': a.output.stat().st_size,
                      'sha256': hashlib.sha256(a.output.read_bytes()).hexdigest()}, indent=2))


if __name__ == '__main__':
    main()
