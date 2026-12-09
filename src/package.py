#!/usr/bin/env python3
"""Build deterministic private-use source and runtime archives."""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile


PRODUCT = "bodyfat-analyzer"
RELEASE_FILES = (
    "CHANGELOG.md",
    "PRODUCT.md",
    "app.py",
    "bodyfat/__init__.py",
    "bodyfat/cloud.py",
    "bodyfat/config.py",
    "bodyfat/db.py",
    "bodyfat/schema.py",
    "bodyfat/server.py",
    "bodyfat/vision.py",
    "config.example.json",
    "requirements.lock",
    "requirements.txt",
    "start.command",
)
SOURCE_FILES = RELEASE_FILES + ("package.py",)
EXECUTABLES = {"package.py", "start.command"}
BUILD_PATTERN = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-fA-F]{8}")


def real_directory(path):
    for component in reversed((path,) + tuple(path.parents)):
        if not stat.S_ISDIR(component.lstat().st_mode):
            raise ValueError("Not a real directory (links forbidden): %s" % component)


def signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_mode, info.st_nlink)


def read_regular(root, relative):
    name = PurePosixPath(relative)
    if (name.is_absolute() or name.as_posix() != relative
            or any(part in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.-]+", part)
                   for part in name.parts)):
        raise ValueError("Unsafe allowlist path: %s" % relative)
    path = root.joinpath(*name.parts)
    real_directory(path.parent)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError("Expected regular file without symlinks/hardlinks: %s" % relative)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(str(path), flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if signature(opened) != signature(before):
            raise ValueError("File changed while opening: %s" % relative)
        data = stream.read()
        after = os.fstat(stream.fileno())
    if (signature(after) != signature(before) or signature(path.lstat()) != signature(before)
            or len(data) != before.st_size):
        raise ValueError("File changed while reading: %s" % relative)
    return data


def write_archive(destination, names, contents):
    with destination.open("xb") as output:
        with gzip.GzipFile(filename="", mode="wb", compresslevel=9,
                           mtime=0, fileobj=output) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                for name in sorted(names):
                    data = contents[name]
                    member = tarfile.TarInfo(PRODUCT + "/" + name)
                    member.type = tarfile.REGTYPE
                    member.size = len(data)
                    member.mode = 0o755 if name in EXECUTABLES else 0o644
                    member.uid = member.gid = 0
                    member.uname = member.gname = ""
                    member.mtime = 0
                    archive.addfile(member, io.BytesIO(data))


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, help="YYYYMMDD-HHMMSS-8hex build identifier")
    parser.add_argument("--output", required=True, type=Path, help="existing private output parent directory")
    args = parser.parse_args()
    if BUILD_PATTERN.fullmatch(args.build) is None:
        parser.error("--build must match YYYYMMDD-HHMMSS-8hex")
    root = Path(__file__).absolute().parent
    output = args.output.expanduser().absolute()
    build_dir = output / args.build
    try:
        real_directory(root)
        real_directory(output)
        if len(SOURCE_FILES) != len(set(SOURCE_FILES)):
            raise ValueError("Duplicate allowlist entry")
        contents = {name: read_regular(root, name) for name in sorted(SOURCE_FILES)}
        build_dir.mkdir(exist_ok=False)
        sums = []
        for kind, names in (("src", SOURCE_FILES), ("release", RELEASE_FILES)):
            filename = "%s-%s-%s.tar.gz" % (PRODUCT, kind, args.build)
            path = build_dir / filename
            write_archive(path, names, contents)
            sums.append((filename, sha256(path)))
        with (build_dir / "SHA256SUMS").open("x", encoding="ascii", newline="\n") as stream:
            for filename, digest in sorted(sums):
                stream.write("%s  %s\n" % (digest, filename))
    except (OSError, ValueError, tarfile.TarError) as exc:
        parser.exit(1, "Packaging failed: %s\nNo existing build is overwritten; inspect any incomplete new build before reuse.\n" % exc)
    print("Created %s" % build_dir)


if __name__ == "__main__":
    main()
