"""Build editor archives without the bundled Copilot service components."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tarfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = '4.146.0'
UPSTREAM = {
    'amd64': 'cf7e82ca5fe1df664d43a43d900c3c9710f8f3403a5e8d0e18f6a12d10d7401b',
    'arm64': '3df88f7f1feecce3583ab0109c5f6bf14f90ae3a44939b4257ccd9850ef37a6e',
}


def excluded(name):
    parts = Path(name).parts
    return ('extensions' in parts and 'copilot' in parts) or any(
        ((parts[i] == '@vscode' and parts[i+1] == 'copilot-api') or
         (parts[i] == '@github' and parts[i+1].startswith('copilot') and parts[i+1] != 'copilot-sdk'))
        for i in range(len(parts)-1))


def prepare(archive, arch):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != UPSTREAM[arch]:
        raise ValueError('Editor upstream checksum mismatch')
    work = ROOT/'.build'/('editor-'+arch)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    with tarfile.open(archive) as bundle:
        members = [m for m in bundle.getmembers() if not excluded(m.name)]
        bundle.extractall(work, members=members, filter='data')
    base = work/('code-server-'+VERSION+'-linux-'+arch)
    shutil.copy2(ROOT/'third_party/licenses/Node-LICENSE.txt', base/'Node-LICENSE.txt')
    vscode = base/'lib/vscode'
    shutil.copy2(ROOT/'third_party/licenses/GitHub-Copilot-SDK-MIT.txt', vscode/'node_modules/@github/copilot-sdk/LICENSE')
    defaults = vscode/'extensions/pi-control-defaults'
    defaults.mkdir()
    (defaults/'package.json').write_text(json.dumps(dict(name='pi-control-defaults',publisher='pi-control',version='0.8.2',engines={'vscode':'*'},contributes={'configurationDefaults':{'chat.disableAIFeatures':True}}),indent=2))
    product = json.loads((vscode/'product.json').read_text())
    for key in ('defaultChatAgent', 'aiConfig', 'voiceWsUrl'):
        product.pop(key, None)
    product['builtInExtensions'] = [x for x in product.get('builtInExtensions', [])
                                    if 'copilot' not in json.dumps(x).lower()]
    product['configurationDefaults'] = dict(product.get('configurationDefaults', {}),
                                            **{'chat.disableAIFeatures': True})
    (vscode/'product.json').write_text(json.dumps(product, indent=2))
    package = json.loads((vscode/'package.json').read_text())
    for group in ('dependencies', 'optionalDependencies'):
        package[group] = {k:v for k,v in package.get(group, {}).items() if 'copilot' not in k.lower() or k == '@github/copilot-sdk'}
    (vscode/'package.json').write_text(json.dumps(package, indent=2))
    (base/'PiControl-Changes.txt').write_text(
        'Pi Control editor distribution, based on code-server '+VERSION+'.\n'
        'Bundled Copilot extension, proprietary API and native service runtime removed. The MIT JavaScript SDK remains for editor startup.\n'
        'Product defaults disable built-in AI chat. File editing, terminal, Git, debugging and Open VSX remain.\n'
        'Original copyrights, licenses and third-party notices retained.\n')
    forbidden = [str(p.relative_to(base)) for p in base.rglob('package.json') if excluded(str(p.relative_to(base)))]
    if forbidden:
        raise ValueError(forbidden)
    target = ROOT/'editor_runtime'/('code-server-'+VERSION+'-pi1-'+arch+'.tar.gz')
    target.parent.mkdir(exist_ok=True)
    with tarfile.open(target, 'w:gz', compresslevel=6) as bundle:
        bundle.add(base, arcname=base.name)
    return dict(file=target.name, sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                bytes=target.stat().st_size, upstream_sha256=UPSTREAM[arch])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--amd64', type=Path, required=True)
    parser.add_argument('--arm64', type=Path, required=True)
    args = parser.parse_args()
    manifest = {arch:prepare(getattr(args, arch), arch) for arch in UPSTREAM}
    (ROOT/'editor_runtime/manifest.json').write_text(json.dumps(manifest, indent=2))
    remote = ROOT/'remote/development.py'
    text = remote.read_text()
    start = text.index('DIGESTS = {')
    end = text.index('}', start)+1
    remote.write_text(text[:start]+'DIGESTS = '+repr({k:v['sha256'] for k,v in manifest.items()})+text[end:])
    print(json.dumps(manifest, indent=2))
