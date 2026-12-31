#!/usr/bin/env python3
"""Read Android dynamic-partition metadata and recovery payload layout hints."""
from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import BinaryIO

GEOMETRY_MAGIC = 0x616C4467
HEADER_MAGIC = 0x414C5030
LP_METADATA_GEOMETRY_SIZE = 4096
LP_METADATA_HEADER_OFFSET = 12288
LP_SECTOR_SIZE = 512


class LayoutError(ValueError):
    pass


def _valid_name(value: str, label: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.+-]+", value):
        raise LayoutError(f"Unsafe or invalid {label} name")
    return value


def _read_exact(f: BinaryIO, offset: int, size: int) -> bytes:
    f.seek(offset)
    data = f.read(size)
    if len(data) != size:
        raise LayoutError(f"Truncated super image at offset {offset}")
    return data


def _sha256_valid(data: bytes, checksum_offset: int) -> bool:
    copy = bytearray(data)
    expected = bytes(copy[checksum_offset:checksum_offset + 32])
    copy[checksum_offset:checksum_offset + 32] = b"\0" * 32
    import hashlib
    return hashlib.sha256(copy).digest() == expected


def parse_lp_image(path: str | Path, slot: int = 0) -> dict:
    """Parse the primary liblp metadata slot; does not load partition contents."""
    path = Path(path)
    with path.open("rb") as f:
        geometry_prefix = _read_exact(f, LP_METADATA_GEOMETRY_SIZE, 12)
        magic, struct_size = struct.unpack_from("<II", geometry_prefix)
        if magic != GEOMETRY_MAGIC or struct_size < 52 or struct_size > LP_METADATA_GEOMETRY_SIZE:
            raise LayoutError("Not an Android liblp super image (geometry magic missing)")
        geometry = _read_exact(f, LP_METADATA_GEOMETRY_SIZE, struct_size)
        if not _sha256_valid(geometry, 8):
            raise LayoutError("liblp geometry checksum mismatch")
        geometry = _read_exact(f, LP_METADATA_GEOMETRY_SIZE, 52)
        metadata_max_size, metadata_slots, logical_block_size = struct.unpack_from("<III", geometry, 40)
        if not 1 <= metadata_slots <= 8 or metadata_max_size < 128 or metadata_max_size > 16 * 1024 * 1024:
            raise LayoutError("Unsupported or corrupt liblp geometry")
        if logical_block_size < LP_SECTOR_SIZE or logical_block_size & (logical_block_size - 1):
            raise LayoutError("Invalid logical block size")
        if slot < 0 or slot >= metadata_slots:
            raise LayoutError("Requested metadata slot is out of range")
        header_offset = LP_METADATA_HEADER_OFFSET + slot * metadata_max_size
        header_prefix = _read_exact(f, header_offset, 128)
        hmagic, major, minor, header_size = struct.unpack_from("<IHHI", header_prefix)
        if hmagic != HEADER_MAGIC or header_size < 128 or header_size > metadata_max_size:
            raise LayoutError("Invalid liblp metadata header")
        tables_size = struct.unpack_from("<I", header_prefix, 44)[0]
        if tables_size > metadata_max_size - header_size:
            raise LayoutError("liblp tables exceed metadata slot bounds")
        header = _read_exact(f, header_offset, header_size)
        if not _sha256_valid(header, 12):
            raise LayoutError("liblp header checksum mismatch")
        tables = _read_exact(f, header_offset + header_size, tables_size)
        expected_tables_sha = header_prefix[48:80]
        import hashlib
        if hashlib.sha256(tables).digest() != expected_tables_sha:
            raise LayoutError("liblp tables checksum mismatch")
        desc = struct.unpack_from("<IIIIIIIIIIII", header, 80)
        p_off, p_count, p_size, e_off, e_count, e_size, g_off, g_count, g_size, d_off, d_count, d_size = desc
        for offset, count, item_size, minimum, label in (
            (p_off, p_count, p_size, 52, "partition"), (e_off, e_count, e_size, 24, "extent"),
            (g_off, g_count, g_size, 48, "group"), (d_off, d_count, d_size, 64, "block device"),
        ):
            if item_size < minimum or offset + count * item_size > len(tables):
                raise LayoutError(f"Invalid {label} table bounds")
        groups = []
        for i in range(g_count):
            name, flags, maximum = struct.unpack_from("<36sIQ", tables, g_off + i * g_size)
            decoded_group = name.split(b"\0", 1)[0].decode("ascii")
            if flags != 0:
                raise LayoutError("Unsupported dynamic group flags")
            if not re.fullmatch(r"[A-Za-z0-9_.+-]+", decoded_group):
                raise LayoutError("Unsafe or invalid group name in liblp metadata")
            groups.append({"name": decoded_group, "flags": flags, "maximum_size": maximum})
        if len({g["name"] for g in groups}) != len(groups):
            raise LayoutError("Duplicate liblp group names")
        devices = []
        for i in range(d_count):
            first, alignment, align_offset, size, name, flags = struct.unpack_from("<QIIQ36sI", tables, d_off + i * d_size)
            if flags != 0:
                raise LayoutError("Unsupported super block-device flags")
            devices.append({"first_logical_sector": first, "alignment": alignment, "alignment_offset": align_offset,
                            "size": size, "name": _valid_name(name.split(b"\0", 1)[0].decode("ascii"), "block device"), "flags": flags})
        if len(devices) != 1:
            raise LayoutError("Only single-device super layouts are supported")
        if devices[0]["size"] <= 0 or devices[0]["size"] > path.stat().st_size:
            raise LayoutError("Invalid or truncated physical super device size")
        partitions = []
        raw_extents = []
        for i in range(e_count):
            sectors, target_type, target_data, target_source = struct.unpack_from("<QIQI", tables, e_off + i * e_size)
            if not sectors or target_type not in (0, 1) or target_source >= len(devices):
                raise LayoutError("Invalid liblp extent")
            if target_type == 0 and target_data + sectors > devices[target_source]["size"] // LP_SECTOR_SIZE:
                raise LayoutError("liblp extent exceeds physical device bounds")
            raw_extents.append({"sectors": sectors, "target_type": target_type, "target_data": target_data, "target_source": target_source})
        for i in range(p_count):
            name, attrs, first_extent, extent_count, group_index = struct.unpack_from("<36sIIII", tables, p_off + i * p_size)
            decoded_name = name.split(b"\0", 1)[0].decode("ascii")
            if decoded_name in ("super", "super_a", "super_b"):
                raise LayoutError("Dynamic partition name conflicts with super device")
            if not re.fullmatch(r"[A-Za-z0-9_.+-]+", decoded_name):
                raise LayoutError("Unsafe or invalid partition name in liblp metadata")
            if group_index >= len(groups) or first_extent + extent_count > len(raw_extents):
                raise LayoutError("Invalid partition references in liblp tables")
            part_extents = raw_extents[first_extent:first_extent + extent_count]
            if sum(extent["sectors"] for extent in part_extents) > devices[0]["size"] // LP_SECTOR_SIZE:
                raise LayoutError("Cumulative partition extents exceed physical super bounds")
            partitions.append({"name": decoded_name, "attributes": attrs,
                               "group": groups[group_index]["name"], "extents": part_extents})
        if len({p["name"] for p in partitions}) != len(partitions):
            raise LayoutError("Duplicate liblp partition names")
        virtual_ab = bool(header_size >= 132 and struct.unpack_from("<I", header, 128)[0] & 1)
        return {"source": str(path), "super_size": devices[0]["size"], "metadata_max_size": metadata_max_size,
                "metadata_slots": metadata_slots, "logical_block_size": logical_block_size, "virtual_ab": virtual_ab,
                "major": major, "minor": minor, "groups": groups, "device": devices[0], "partitions": partitions}


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while pos < len(data) and shift < 70:
        b = data[pos]; pos += 1
        value |= (b & 0x7F) << shift
        if not b & 0x80:
            return value, pos
        shift += 7
    raise LayoutError("Malformed protobuf varint")


def _fields(data: bytes):
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        number, wire = key >> 3, key & 7
        if not number:
            raise LayoutError("Invalid protobuf field number")
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire == 1:
            if pos + 8 > len(data): raise LayoutError("Truncated protobuf fixed64")
            value, pos = data[pos:pos + 8], pos + 8
        elif wire == 2:
            size, pos = _varint(data, pos)
            if size > len(data) - pos: raise LayoutError("Truncated protobuf field")
            value, pos = data[pos:pos + size], pos + size
        elif wire == 5:
            if pos + 4 > len(data): raise LayoutError("Truncated protobuf fixed32")
            value, pos = data[pos:pos + 4], pos + 4
        else:
            raise LayoutError("Unsupported protobuf wire type")
        yield number, wire, value


from contextlib import contextmanager


@contextmanager
def _open_payload_member(path: Path):
    with zipfile.ZipFile(path) as zf:
        candidates = [n for n in zf.namelist() if n.endswith("payload.bin") and not n.startswith("/")]
        if len(candidates) != 1:
            raise LayoutError("Expected exactly one payload.bin in recovery ZIP")
        with zf.open(candidates[0]) as src:
            yield src


def parse_payload_metadata(path: str | Path) -> dict:
    """Return dynamic partition group hints from an OTA payload or a ZIP containing one."""
    path = Path(path)
    with path.open("rb") if not zipfile.is_zipfile(path) else _open_payload_member(path) as src:
        prefix = src.read(24)
        if len(prefix) != 24 or prefix[:4] != b"CrAU":
            raise LayoutError("Not a supported OTA payload")
        version, manifest_size, _metadata_sig_size = struct.unpack_from(">QQI", prefix, 4)
        if version not in (2, 3):
            raise LayoutError("Unsupported OTA payload header version")
        start = 24
        if manifest_size > 64 * 1024 * 1024:
            raise LayoutError("OTA manifest exceeds safety limit")
        src.seek(start)
        manifest = src.read(manifest_size)
        if len(manifest) != manifest_size:
            raise LayoutError("Truncated OTA manifest")
    dynamic = next((v for n, w, v in _fields(manifest) if n == 15 and w == 2), None)
    if dynamic is None:
        return {"groups": [], "snapshot_enabled": None}
    groups, snapshot = [], None
    for n, w, v in _fields(dynamic):
        if n == 1 and w == 2:
            group = {"name": "", "maximum_size": 0, "partitions": []}
            for gn, gw, gv in _fields(v):
                if gn == 1 and gw == 2: group["name"] = _valid_name(gv.decode("utf-8"), "group")
                elif gn == 2 and gw == 0: group["maximum_size"] = gv
                elif gn == 3 and gw == 2: group["partitions"].append(_valid_name(gv.decode("utf-8"), "partition"))
            groups.append(group)
        elif n == 2 and w == 0:
            snapshot = bool(v)
    return {"groups": groups, "snapshot_enabled": snapshot}


def parse_misc_info(path: str | Path) -> dict:
    values = {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1); values[key.strip()] = value.strip()
    groups = []
    names = values.get("super_partition_groups", "").split()
    for name in names:
        partitions = values.get(f"super_{name}_partition_list", "").split()
        groups.append({"name": name, "maximum_size": int(values.get(f"super_{name}_group_size", "0") or 0), "partitions": partitions})
    size = int(values.get("super_partition_size", "0") or 0)
    return {"super_size": size or None, "groups": groups, "virtual_ab": values.get("virtual_ab", "").lower() in ("true", "1", "yes"),
            "raw": values}


def extract_partition(image: str | Path, layout: dict, partition: dict, destination: str | Path) -> None:
    image, destination = Path(image), Path(destination)
    block = layout["logical_block_size"]
    with image.open("rb") as src, destination.open("wb") as out:
        for extent in partition["extents"]:
            length = extent["sectors"] * LP_SECTOR_SIZE
            if extent["target_type"] == 0:
                if extent["target_source"] != 0:
                    raise LayoutError("Extent references unsupported block device")
                offset = extent["target_data"] * LP_SECTOR_SIZE
                if offset + length > image.stat().st_size:
                    raise LayoutError("Partition extent exceeds super image")
                src.seek(offset)
                remaining = length
                while remaining:
                    chunk = src.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise LayoutError("Truncated super extent")
                    out.write(chunk); remaining -= len(chunk)
            elif extent["target_type"] == 1:
                remaining = length
                zero = b"\0" * min(block, 1024 * 1024)
                while remaining:
                    chunk = min(len(zero), remaining)
                    out.write(zero[:chunk]); remaining -= chunk
            else:
                raise LayoutError("Unsupported liblp extent type")


def _partition_name(name: str) -> tuple[str, str]:
    if name.endswith("_a"):
        return name[:-2], "a"
    if name.endswith("_b"):
        return name[:-2], "b"
    return name, ""


def manual_layout(size: int, group: str, layout_type: str) -> dict:
    if size <= 0:
        raise LayoutError("SUPER_SIZE must be a positive physical super size for Full ROM")
    if layout_type not in ("virtual_ab", "ab", "a_only"):
        raise LayoutError("SUPER_LAYOUT must be virtual_ab, ab, or a_only for manual layout")
    base = group.removesuffix("_a").removesuffix("_b")
    names = [base] if layout_type == "a_only" else [base + "_a", base + "_b"]
    return {"source": "manual", "manual_layout": "a_only" if layout_type == "a_only" else layout_type,
            "super_size": size, "metadata_max_size": 65536,
            "metadata_slots": 3 if layout_type == "virtual_ab" else 2, "logical_block_size": 4096,
            "virtual_ab": layout_type == "virtual_ab", "device": {"name": "super", "alignment": 4096, "alignment_offset": 0},
            "groups": [{"name": name, "maximum_size": size if i == 0 else 0} for i, name in enumerate(names)],
            "partitions": []}


def misc_layout(info: dict, layout_type: str, size_override: int = 0, group_override: str = "") -> dict:
    size = info.get("super_size") or size_override
    groups = info.get("groups", [])
    if not groups and group_override:
        base = _valid_name(group_override, "group").removesuffix("_a").removesuffix("_b")
        groups = [{"name": base if layout_type == "a_only" else base + "_a", "maximum_size": 0, "partitions": []}]
    if not size:
        raise LayoutError("Stock misc_info.txt does not specify super_partition_size")
    if layout_type == "auto":
        if info.get("virtual_ab"):
            layout_type = "virtual_ab"
        else:
            raise LayoutError("misc_info does not identify Virtual A/B; set SUPER_LAYOUT=virtual_ab, ab, or a_only")
    partitions = []
    normalized_groups = []
    for group in groups:
        group_name = group["name"]
        if layout_type in ("ab", "virtual_ab") and not group_name.endswith(("_a", "_b")):
            group_name += "_a"
        normalized_groups.append({**group, "name": group_name})
        for name in group["partitions"]:
            pname = name
            if layout_type != "a_only" and not pname.endswith(("_a", "_b")):
                pname += "_a"
            partitions.append({"name": pname, "attributes": 1, "group": group_name, "extents": [{"sectors": 1}]})
    groups = normalized_groups
    if layout_type in ("ab", "virtual_ab"):
        group_names = {group["name"] for group in groups}
        partition_names = {part["name"] for part in partitions}
        for group in list(groups):
            if group["name"].endswith("_a"):
                secondary = group["name"][:-2] + "_b"
                if secondary not in group_names:
                    groups.append({"name": secondary, "maximum_size": 0, "partitions": []})
                for part in list(partitions):
                    secondary_part = part["name"][:-2] + "_b" if part["name"].endswith("_a") else ""
                    if part["group"] == group["name"] and secondary_part and secondary_part not in partition_names:
                        partitions.append({"name": secondary_part, "attributes": 1, "group": secondary, "extents": []})
    return {"source": "misc_info", "manual_layout": "a_only" if layout_type == "a_only" else layout_type,
            "super_size": size, "metadata_max_size": 65536,
            "metadata_slots": 3 if layout_type == "virtual_ab" else 2, "logical_block_size": 4096,
            "virtual_ab": layout_type == "virtual_ab", "device": {"name": "super", "alignment": 4096, "alignment_offset": 0},
            "groups": groups, "partitions": partitions}


def recovery_layout(misc_path: str | None, payload_path: str | None, size_override: int, group_override: str, layout_type: str) -> dict:
    info = parse_misc_info(misc_path) if misc_path else {"super_size": None, "groups": [], "virtual_ab": False}
    payload = json.loads(Path(payload_path).read_text(encoding="utf-8")) if payload_path else {"groups": [], "snapshot_enabled": None}
    known_size = info.get("super_size")
    if known_size and size_override and known_size != size_override:
        raise LayoutError(f"SUPER_SIZE conflicts with Stock metadata ({size_override} != {known_size})")
    size = known_size or size_override
    if info.get("groups"):
        effective = layout_type
        if effective == "auto" and info.get("virtual_ab"):
            effective = "virtual_ab"
        elif effective == "auto" and payload.get("snapshot_enabled") is True:
            effective = "virtual_ab"
        return misc_layout(info, effective, size, group_override)
    if payload.get("groups"):
        return payload_layout(payload, size, layout_type, group_override)
    if group_override and size:
        return manual_layout(size, group_override, layout_type)
    raise LayoutError("Missing physical super size or dynamic groups; set SUPER_SIZE, SUPER_GROUP, and SUPER_LAYOUT")


def payload_layout(payload: dict, size: int, layout_type: str, group_override: str = "") -> dict:
    if size <= 0:
        raise LayoutError("Recovery payload does not reveal physical super size; set SUPER_SIZE")
    if layout_type == "auto":
        if payload.get("snapshot_enabled") is True:
            layout_type = "virtual_ab"
        else:
            raise LayoutError("Payload does not identify Virtual A/B; set SUPER_LAYOUT=virtual_ab, ab, or a_only")
    if layout_type not in ("virtual_ab", "ab", "a_only"):
        raise LayoutError("Invalid SUPER_LAYOUT")
    groups = payload.get("groups", [])
    if not groups and group_override:
        base = _valid_name(group_override, "group").removesuffix("_a").removesuffix("_b")
        groups = [{"name": base, "maximum_size": 0, "partitions": []}]
    if not groups:
        raise LayoutError("Payload has no dynamic partition group metadata; set SUPER_GROUP")
    converted = []
    partitions = []
    for group in groups:
        name = group["name"]
        group_name = name
        if layout_type != "a_only" and not name.endswith(("_a", "_b")):
            group_name = name + "_a"
        converted.append({"name": group_name, "maximum_size": group.get("maximum_size", 0)})
        for part_name in group["partitions"]:
            if layout_type != "a_only" and not part_name.endswith(("_a", "_b")):
                part_name += "_a"
            partitions.append({"name": part_name, "attributes": 1, "group": group_name,
                              "extents": [{"sectors": 1}]})
    if layout_type in ("ab", "virtual_ab"):
        group_names = {group["name"] for group in converted}
        partition_names = {part["name"] for part in partitions}
        for group in list(converted):
            if group["name"].endswith("_a"):
                secondary = group["name"][:-2] + "_b"
                if secondary not in group_names:
                    converted.append({"name": secondary, "maximum_size": 0})
                for part in list(partitions):
                    secondary_part = part["name"][:-2] + "_b" if part["name"].endswith("_a") else ""
                    if part["group"] == group["name"] and secondary_part and secondary_part not in partition_names:
                        partitions.append({"name": secondary_part, "attributes": 1, "group": secondary, "extents": []})
    return {"source": "payload", "manual_layout": "a_only" if layout_type == "a_only" else layout_type,
            "super_size": size, "metadata_max_size": 65536,
            "metadata_slots": 3 if layout_type == "virtual_ab" else 2, "logical_block_size": 4096,
            "virtual_ab": layout_type == "virtual_ab", "device": {"name": "super", "alignment": 4096, "alignment_offset": 0},
            "groups": converted, "partitions": partitions}


def lpmake_arguments(layout: dict, image_dir: str | Path, output: str | Path) -> list[str]:
    image_dir, args = Path(image_dir), ["--metadata-size", str(layout["metadata_max_size"]),
        "--super-name", layout["device"].get("name") or "super", "--metadata-slots", str(layout["metadata_slots"])]
    device = layout["device"]
    device_name = _valid_name(device.get("name") or "super", "block device")
    device_arg = f"{device_name}:{layout['super_size']}"
    if device.get("alignment"):
        device_arg += f":{device['alignment']}:{device.get('alignment_offset', 0)}"
    if layout["super_size"] <= 0 or layout["metadata_max_size"] <= 0 or layout["metadata_slots"] <= 0:
        raise LayoutError("Invalid physical super or metadata size")
    args += ["--block-size", str(layout["logical_block_size"]), "--device", device_arg]
    if layout.get("virtual_ab"):
        args.append("--virtual-ab")
    groups = layout["groups"]
    if len({g["name"] for g in groups}) != len(groups):
        raise LayoutError("Duplicate group names")
    for group in groups:
        _valid_name(group["name"], "group")
    used: dict[str, int] = {g["name"]: 0 for g in groups}
    partitions = list(layout["partitions"])
    if not partitions:
        primary_group = next((g["name"] for g in groups if not g["name"].endswith("_b")), groups[0]["name"])
        suffix = "" if layout.get("manual_layout") == "a_only" else "_a"
        known = {"system", "system_ext", "product", "vendor", "odm", "vendor_dlkm", "system_dlkm", "mi_ext"}
        discovered = [p.stem for p in sorted(image_dir.glob("*.img")) if p.stem in known]
        if not {"system", "system_ext", "product", "vendor"}.issubset(discovered):
            raise LayoutError("Manual super layout requires system, system_ext, product, and vendor images")
        partitions = [{"name": name + suffix, "attributes": 1, "group": primary_group, "extents": [{"sectors": 1}]}
                      for name in discovered]
        if layout.get("manual_layout") in ("virtual_ab", "ab"):
            secondary_group = next((g["name"] for g in groups if g["name"].endswith("_b")), None)
            if secondary_group:
                partitions.extend({"name": name + "_b", "attributes": 1, "group": secondary_group, "extents": []} for name in discovered)
    entries = []
    names_seen = set()
    suffix_modes = set()
    for part in partitions:
        name = _valid_name(part["name"], "partition")
        if _partition_name(name)[0] == "super":
            raise LayoutError("Partition name conflicts with super device")
        if name in names_seen:
            raise LayoutError(f"Duplicate partition name: {name}")
        names_seen.add(name)
        base, suffix = _partition_name(name)
        if suffix == "b" and part["extents"]:
            raise LayoutError(f"Non-empty secondary slot is unsupported: {name}")
        if suffix not in ("", "a", "b"):
            raise LayoutError(f"Unsupported partition slot: {name}")
        if suffix in ("", "a"):
            suffix_modes.add(suffix)
        if len(suffix_modes) > 1:
            raise LayoutError("Mixed suffixed and unsuffixed partition layouts are not supported")
        image = image_dir / f"{base}.img"
        if suffix == "b":
            size = 0
            image = None
        elif image.is_file():
            size = image.stat().st_size
            if size % LP_SECTOR_SIZE:
                raise LayoutError(f"Image size is not sector aligned: {image}")
        elif part["extents"]:
            raise LayoutError(f"Missing required image for non-empty partition {name}: {image}")
        else:
            size = 0
        group = part["group"]
        if group not in used:
            raise LayoutError(f"Partition references unknown group: {group}")
        used[group] += size
        attributes = part["attributes"]
        if attributes & ~1:
            raise LayoutError(f"Unsupported partition attributes for {name}: {attributes:#x}")
        attr = "readonly" if attributes & 1 else "none"
        entries.append((name, attr, size, group, image if size else None))
    for mandatory in ("system", "system_ext", "product", "vendor"):
        if not any(_partition_name(name)[0] == mandatory and size > 0 for name, _, size, _, _ in entries):
            raise LayoutError(f"Required image is missing: {mandatory}")
    for group in groups:
        capacity = group["maximum_size"]
        if capacity and used[group["name"]] > capacity:
            raise LayoutError(f"Group {group['name']} exceeds Stock capacity ({used[group['name']]} > {capacity})")
        if group["name"] != "default":
            args += ["--group", f"{group['name']}:{capacity}"]
    alignment = device.get("alignment") or LP_SECTOR_SIZE
    align_offset = device.get("alignment_offset", 0)
    if alignment < LP_SECTOR_SIZE or alignment % LP_SECTOR_SIZE or align_offset != 0:
        raise LayoutError("Unsupported super device alignment or nonzero alignment offset")
    reserved = LP_METADATA_HEADER_OFFSET + 2 * layout["metadata_max_size"] * layout["metadata_slots"]
    cursor = max(reserved, device.get("first_logical_sector", 0) * LP_SECTOR_SIZE)
    for _, _, size, _, _ in entries:
        if size:
            cursor = (cursor + alignment - 1) // alignment * alignment
            cursor += size
    if cursor > layout["super_size"]:
        raise LayoutError(f"Partitions exceed physical super size ({cursor} > {layout['super_size']})")
    for name, attr, size, group, image in entries:
        args += ["--partition", f"{name}:{attr}:{size}:{group}"]
        if image:
            args += ["--image", f"{name}={image}"]
    args += ["--sparse", "--output", str(output)]
    return args


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect")
    inspect.add_argument("image")
    inspect.add_argument("--slot", type=int, default=0)
    extract = sub.add_parser("extract")
    extract.add_argument("image")
    extract.add_argument("directory")
    payload = sub.add_parser("payload")
    payload.add_argument("image")
    misc = sub.add_parser("misc-info")
    misc.add_argument("file")
    manual = sub.add_parser("manual")
    manual.add_argument("size", type=int)
    manual.add_argument("group")
    manual.add_argument("layout", choices=("virtual_ab", "ab", "a_only"))
    from_payload = sub.add_parser("from-payload")
    from_payload.add_argument("metadata_json")
    from_payload.add_argument("size", type=int)
    from_payload.add_argument("layout", choices=("auto", "virtual_ab", "ab", "a_only"))
    from_payload.add_argument("--group", default="")
    from_misc = sub.add_parser("from-misc")
    from_misc.add_argument("file")
    from_misc.add_argument("layout", choices=("auto", "virtual_ab", "ab", "a_only"))
    from_misc.add_argument("--size", type=int, default=0)
    from_misc.add_argument("--group", default="")
    resolve = sub.add_parser("resolve-recovery")
    resolve.add_argument("--misc", default="")
    resolve.add_argument("--payload", default="")
    resolve.add_argument("--size", type=int, default=0)
    resolve.add_argument("--group", default="")
    resolve.add_argument("--layout", choices=("auto", "virtual_ab", "ab", "a_only"), default="auto")
    build = sub.add_parser("build")
    build.add_argument("layout_json")
    build.add_argument("image_dir")
    build.add_argument("output")
    build.add_argument("lpmake")
    args = parser.parse_args()
    try:
        if args.command == "inspect": result = parse_lp_image(args.image, args.slot)
        elif args.command == "payload": result = parse_payload_metadata(args.image)
        elif args.command == "extract":
            result = parse_lp_image(args.image)
            nonempty_b = [p["name"] for p in result["partitions"] if p["extents"] and p["name"].endswith("_b")]
            if nonempty_b:
                raise LayoutError("Non-empty _b partitions are not supported for repack: " + ", ".join(nonempty_b))
            output = Path(args.directory); output.mkdir(parents=True, exist_ok=True)
            for part in result["partitions"]:
                base, suffix = _partition_name(part["name"])
                if suffix == "b" or not part["extents"]:
                    continue
                if suffix not in ("", "a"):
                    raise LayoutError("Unsupported partition slot suffix: " + part["name"])
                target = output / f"{base}.img"
                extract_partition(args.image, result, part, target)
            print(json.dumps(result, sort_keys=True))
            return 0
        elif args.command == "misc-info": result = parse_misc_info(args.file)
        elif args.command == "manual": result = manual_layout(args.size, args.group, args.layout)
        elif args.command == "from-payload":
            result = payload_layout(json.loads(Path(args.metadata_json).read_text(encoding="utf-8")), args.size, args.layout, args.group)
        elif args.command == "from-misc":
            result = misc_layout(parse_misc_info(args.file), args.layout, args.size, args.group)
        elif args.command == "resolve-recovery":
            result = recovery_layout(args.misc or None, args.payload or None, args.size, args.group, args.layout)
        else:
            layout = json.loads(Path(args.layout_json).read_text(encoding="utf-8"))
            cmd = [args.lpmake, *lpmake_arguments(layout, args.image_dir, args.output)]
            print("Running lpmake from detected layout: " + json.dumps({"size": layout["super_size"], "groups": layout["groups"], "slots": layout["metadata_slots"], "virtual_ab": layout["virtual_ab"]}), file=sys.stderr)
            return subprocess.run(cmd, check=False).returncode
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, LayoutError, zipfile.BadZipFile) as exc:
        print(f"super_layout: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
