#!/usr/bin/env python3
"""Unpack ZIP/tar ROMs before scanning; identify archives by content, not URL suffix."""
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


def unpack(source, output):
    source = Path(source)
    if source.is_dir():
        return source
    if not source.is_file():
        raise ValueError(f"ROM input not found: {source}")
    is_zip = zipfile.is_zipfile(source)
    if not is_zip and not tarfile.is_tarfile(source):
        return source  # Bare payload/super image.
    Path(output).mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix="rom-", dir=output))
    print(f"unpacking {source.name} into {target}", file=sys.stderr)
    try:
        seen = set()

        def check_name(name):
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or "\\" in name:
                raise ValueError(f"unsafe ROM archive path: {name}")
            if path in seen:
                raise ValueError(f"duplicate ROM archive path: {name}")
            seen.add(path)

        if is_zip:
            with zipfile.ZipFile(source) as archive:
                for entry in archive.infolist():
                    check_name(entry.filename)
                    mode = entry.external_attr >> 16
                    if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                        raise ValueError(f"unsupported ROM archive entry: {entry.filename}")
                archive.extractall(target)
        else:
            with tarfile.open(source) as archive:
                for entry in archive.getmembers():
                    check_name(entry.name)
                    if not (entry.isfile() or entry.isdir()):
                        raise ValueError(f"unsupported ROM archive entry: {entry.name}")
                archive.extractall(target, filter="data")
        return target
    except Exception:
        shutil.rmtree(target)
        raise


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: rom_extract.py <ROM input> <extraction parent>")
    try:
        print(unpack(sys.argv[1], sys.argv[2]))
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, tarfile.TarError) as error:
        sys.exit(f"ROM unpacking failed: {error}")
