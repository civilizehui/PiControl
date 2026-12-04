"""Restore verified runtime resources from the original v0.8.2 source archive."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_SHA256 = "c9af879de914a5a185158c37199b863b17a0621b162e560bdda138e66211e57f"
PREFIX = "PiControl-0.8.2/"
RESOURCE_PATHS = ("assistant_runtime/", "editor_runtime/", "third_party/sources/")


def restore(archive, destination=ROOT):
    archive, destination = Path(archive), Path(destination)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ARCHIVE_SHA256:
            raise ValueError("Source archive checksum mismatch")
    destination.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(archive) as bundle, tempfile.TemporaryDirectory(prefix=".resources-", dir=destination) as directory:
        stage = Path(directory)
        manifest = json.loads(bundle.read(PREFIX+"SOURCE_MANIFEST.json"))["files"]
        for name, digest in manifest.items():
            if not name.startswith(RESOURCE_PATHS):
                continue
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("Invalid resource path")
            target = stage.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            hash_value = hashlib.sha256()
            with bundle.open(PREFIX+name) as source, target.open("wb") as out:
                for chunk in iter(lambda: source.read(1024*1024), b""):
                    out.write(chunk)
                    hash_value.update(chunk)
            if hash_value.hexdigest() != digest:
                raise ValueError("Resource checksum mismatch: "+name)
            if name == "assistant_runtime/linux/llama-server":
                target.chmod(0o755)
            count += 1
        for path in stage.rglob("*"):
            if path.is_file():
                target = destination/path.relative_to(stage)
                target.parent.mkdir(parents=True, exist_ok=True)
                path.replace(target)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    print("Restored", restore(args.archive), "verified resource files")


if __name__ == "__main__":
    main()
