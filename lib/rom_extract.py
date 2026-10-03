#!/usr/bin/env python3
"""Unpack ZIP/tar ROMs before scanning; identify archives by content, not URL suffix."""
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


def unpack(source, output, partitions=()):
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

        def selected(name):
            if not partitions:
                return True
            basename = PurePosixPath(name).name
            return (basename == "payload.bin" or basename == "super.img"
                    or (basename.startswith("super.img.") and basename[10:].isdigit())
                    or basename in {part + ".img" for part in partitions})

        def copy_file(stream, name):
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            size = 0
            with path.open("wb") as output:
                while chunk := stream.read(1 << 20):
                    size += len(chunk)
                    if chunk.count(0) == len(chunk):
                        output.seek(len(chunk), 1)  # Keep empty super regions sparse on disk.
                    else:
                        output.write(chunk)
                output.truncate(size)

        if is_zip:
            with zipfile.ZipFile(source) as archive:
                for entry in archive.infolist():
                    check_name(entry.filename)
                    mode = entry.external_attr >> 16
                    if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                        raise ValueError(f"unsupported ROM archive entry: {entry.filename}")
                for entry in archive.infolist():
                    if not selected(entry.filename):
                        continue
                    if entry.is_dir():
                        (target / entry.filename).mkdir(parents=True, exist_ok=True)
                    else:
                        with archive.open(entry) as stream:
                            copy_file(stream, entry.filename)
        else:
            with tarfile.open(source) as archive:
                for entry in archive.getmembers():
                    check_name(entry.name)
                    if not (entry.isfile() or entry.isdir()):
                        raise ValueError(f"unsupported ROM archive entry: {entry.name}")
                for entry in archive.getmembers():
                    if not selected(entry.name):
                        continue
                    if entry.isdir():
                        (target / entry.name).mkdir(parents=True, exist_ok=True)
                    else:
                        with archive.extractfile(entry) as stream:
                            copy_file(stream, entry.name)
        return target
    except Exception:
        shutil.rmtree(target)
        raise


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: rom_extract.py <ROM input> <extraction parent> [partitions...]")
    try:
        print(unpack(sys.argv[1], sys.argv[2], sys.argv[3:]))
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, tarfile.TarError) as error:
        sys.exit(f"ROM unpacking failed: {error}")
