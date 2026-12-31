#!/usr/bin/env python3
"""Safely collect ROM images, OTA payload hints, and Android super metadata."""
from __future__ import annotations

import argparse
import json
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

try:
    from .super_layout import LayoutError, parse_lp_image, parse_payload_metadata, extract_partition
except ImportError:  # direct CLI execution adds lib/ to sys.path
    from super_layout import LayoutError, parse_lp_image, parse_payload_metadata, extract_partition

RAW_LP_MAGIC = struct.pack("<I", 0x616C4467)
SPARSE_MAGIC = bytes.fromhex("3aff26ed")
FIRMWARE_NAMES = {
    "boot", "vendor_boot", "init_boot", "dtbo", "vbmeta", "vbmeta_system", "vbmeta_vendor",
    "cust", "modem", "xbl", "xbl_config", "uefisecapp", "featenabler", "hyp", "tz", "abl",
    "dsp", "aop", "aop_config", "bluetooth", "cpucp", "devcfg", "imagefv", "keymaster",
    "qupfw", "shrm", "uefi",
}


def safe_basename(name: str) -> str | None:
    path = PurePosixPath(name.replace("\\", "/"))
    base = path.name
    if path.is_absolute() or base in ("", ".", "..") or ":" in base or "\x00" in base:
        return None
    return base


def _copy_stream(src, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise LayoutError(f"Duplicate archive basename: {dest.name}")
    with dest.open("wb") as out:
        shutil.copyfileobj(src, out, length=1024 * 1024)


def _copy_path(source: Path, target: Path, name: str) -> None:
    base = safe_basename(name)
    if not base:
        return
    destination = target / base
    if destination.exists() and destination.stat().st_size != source.stat().st_size:
        raise LayoutError(f"Duplicate archive basename with different sizes: {base}")
    if not destination.exists():
        shutil.copyfile(source, destination)


def _wanted(name: str, role: str, parts: set[str]) -> bool:
    base = safe_basename(name)
    if not base:
        return False
    low = base.lower()
    if low == "payload.bin" or low in {"misc_info.txt", "dynamic_partitions_info.txt"}:
        return True
    if not low.endswith(".img"):
        return low in {"super.img", "super_empty.img"} and role == "stock"
    image = base[:-4]
    bare = image.removesuffix("_a").removesuffix("_b")
    return image in parts or bare in parts or (role == "stock" and (bare in FIRMWARE_NAMES or image.startswith("super"))) or image.startswith("super")


def _collect_zip(path: Path, target: Path, role: str, parts: set[str]) -> None:
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            mode = (info.external_attr >> 16) & 0o170000
            if info.is_dir() or mode == 0o120000 or not _wanted(info.filename, role, parts):
                continue
            base = safe_basename(info.filename)
            if base:
                destination = target / base
                if destination.exists():
                    raise LayoutError(f"Duplicate archive basename: {base}")
                with archive.open(info) as src:
                    _copy_stream(src, destination)


def _collect_tar(path: Path, target: Path, role: str, parts: set[str]) -> None:
    with tarfile.open(path, mode="r|*") as archive:
        for member in archive:
            if not member.isfile() or not _wanted(member.name, role, parts):
                continue
            base = safe_basename(member.name)
            source = archive.extractfile(member)
            if base and source:
                destination = target / base
                if destination.exists():
                    raise LayoutError(f"Duplicate archive basename: {base}")
                with source:
                    _copy_stream(source, destination)


def _source_images(source: Path, target: Path, role: str, parts: set[str]) -> None:
    if source.is_dir():
        for item in source.rglob("*"):
            if item.is_file() and not item.is_symlink() and _wanted(item.name, role, parts):
                _copy_path(item, target, item.name)
        return
    with source.open("rb") as stream:
        head = stream.read(4100)
    if head.startswith(b"CrAU"):
        _copy_path(source, target, "payload.bin")
    elif head[:4] == SPARSE_MAGIC or head[4096:4100] == RAW_LP_MAGIC:
        _copy_path(source, target, "super.img")
    elif zipfile.is_zipfile(source):
        _collect_zip(source, target, role, parts)
    elif tarfile.is_tarfile(source):
        _collect_tar(source, target, role, parts)
        # Xiaomi .tgz fastboot archives may wrap an inner .tar; process only the regular tar member.
        with tempfile.TemporaryDirectory(prefix="hyperos-tar-") as temp:
                temp_path = Path(temp) / "inner.tar"
                with tarfile.open(source, mode="r|*") as outer:
                    for member in outer:
                        if member.isfile() and member.name.lower().endswith(".tar"):
                            data = outer.extractfile(member)
                            if data:
                                with data, temp_path.open("wb") as out:
                                    shutil.copyfileobj(data, out, 1024 * 1024)
                                _collect_tar(temp_path, target, role, parts)
                                break
    else:
        # A direct loose partition image is accepted by basename.
        if source.suffix.lower() == ".img" and _wanted(source.name, role, parts):
            _copy_path(source, target, source.name)
        else:
            raise LayoutError(f"Unsupported ROM source: {source}")


def ingest(source: str | Path, target: str | Path, role: str, parts: set[str]) -> dict:
    source, target = Path(source), Path(target)
    target.mkdir(parents=True, exist_ok=True)
    _source_images(source, target, role, parts)
    payload_file = target / "payload.bin"
    metadata: dict = {"role": role, "images": []}
    if payload_file.is_file():
        payload_info = parse_payload_metadata(payload_file)
        payload_json = target / "payload_layout.json"
        payload_json.write_text(json.dumps(payload_info, sort_keys=True), encoding="utf-8")
        metadata["payload_layout"] = str(payload_json)
    misc = target / "misc_info.txt"
    if not misc.exists() and (target / "dynamic_partitions_info.txt").exists():
        misc = target / "dynamic_partitions_info.txt"
    if role == "stock" and misc.is_file():
        metadata["misc_info"] = str(misc)
    super_file = target / "super.img"
    if super_file.is_file():
        with super_file.open("rb") as f:
            f.seek(4096)
            raw_magic = f.read(4)
            f.seek(0)
            sparse_magic = f.read(4)
        if (target / "super_empty.img").exists() or (target / "super_1.img").exists():
            raise LayoutError("Split/retrofit super layouts are not supported")
        raw_path = super_file
        with tempfile.TemporaryDirectory(prefix="hyperos-sparse-") as temp:
            if sparse_magic == bytes.fromhex("3aff26ed"):
                simg2img = shutil.which("simg2img")
                if not simg2img:
                    raise LayoutError("Sparse super needs simg2img (android-sdk-libsparse-utils)")
                raw_path = Path(temp) / "super.raw.img"
                result = subprocess.run([simg2img, str(super_file), str(raw_path)], check=False)
                if result.returncode:
                    raise LayoutError("simg2img failed for sparse super")
            elif raw_magic != RAW_LP_MAGIC:
                raise LayoutError("super.img is not sparse or Android liblp format")
            layout = parse_lp_image(raw_path)
            if role == "stock":
                layout_file = target / "super_layout.json"
                layout_file.write_text(json.dumps(layout, sort_keys=True), encoding="utf-8")
                metadata["super_layout"] = str(layout_file)
            for part in layout["partitions"]:
                name = part["name"]
                base = name.removesuffix("_a").removesuffix("_b")
                if name.endswith("_b") or not part["extents"]:
                    continue
                if role == "donor" and base not in ("system", "system_ext", "product"):
                    continue
                extract_partition(raw_path, layout, part, target / (base + ".img"))
    for suffixed in target.glob("*_a.img"):
        normalized = target / (suffixed.name[:-6] + ".img")
        if not normalized.exists():
            shutil.copyfile(suffixed, normalized)
    metadata["images"] = sorted(p.name for p in target.glob("*.img"))
    return metadata


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("target")
    parser.add_argument("role", choices=("stock", "donor"))
    parser.add_argument("parts", help="Comma-separated partition names to retain")
    args = parser.parse_args()
    try:
        result = ingest(args.source, args.target, args.role, set(filter(None, args.parts.split(","))))
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, LayoutError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"rom_source: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
