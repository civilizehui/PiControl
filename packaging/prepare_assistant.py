"""Reproducible CPU runtime staging; model weights are downloaded separately by the app."""
import hashlib
from pathlib import Path
import shutil
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ASSETS = {
    'linux': ('llama-b12318-bin-ubuntu-x64.tar.gz', '092ee3cb21574ff3a451557f7dd45a815a5c8fd1bc62923b48c916d04c5e4443'),
    'windows': ('llama-b12318-bin-win-cpu-x64.zip', 'df4b8ca49b5d21202238faafe6685affcd3012dcc523be1ad0d74fda6a72c235'),
}


def wanted(name):
    return (name in ('llama-server','llama-server.exe') or '.so' in name or name.endswith('.dll')) and ('impl.' not in name or 'server-impl.' in name)


if __name__ == '__main__':
    cache = ROOT/'.build/assistant'
    cache.mkdir(parents=True,exist_ok=True)
    for platform, (name, digest) in ASSETS.items():
        archive = cache/name
        if not archive.is_file():
            urllib.request.urlretrieve('https://github.com/ggml-org/llama.cpp/releases/download/b12318/'+name, archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise RuntimeError('Runtime checksum mismatch: '+name)
        out = ROOT/'assistant_runtime'/platform
        out.mkdir(parents=True,exist_ok=True)
        if platform == 'linux':
            with tarfile.open(archive) as bundle:
                unpacked = cache/'runtime-unpacked'
                bundle.extractall(unpacked,filter='data')
                for item in (unpacked/'llama-b12318').iterdir():
                    if wanted(item.name):
                        target = out/item.name
                        if target.exists() and hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(item.read_bytes()).digest():
                            continue
                        temporary = out/(item.name+'.new')
                        shutil.copy2(item,temporary)
                        temporary.replace(target)
        else:
            with zipfile.ZipFile(archive) as bundle:
                for item in bundle.namelist():
                    if wanted(Path(item).name):
                        (out/Path(item).name).write_bytes(bundle.read(item))
        print(platform, 'CPU runtime b12318 verified and staged')
