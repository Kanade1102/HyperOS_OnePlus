#!/usr/bin/env python3
"""Extract named partitions from an Android super image.

Handles raw super images, sparse super images (magic 0xED26FF3A) and split
super images (super.img.0, super.img.1, ...), where each part may itself be raw
or sparse. Reads the LP metadata directly, so no liblp/lpunpack binary is
required, and reads through the sparse map instead of desparsing first -- which
matters because a donor super can expand to tens of GB of temp space.

Only enough of the metadata is parsed to locate each requested partition's
extents (layouts from AOSP fs_mgr/liblp/include/liblp/metadata_format.h).
"""

import argparse
from bisect import bisect_right
import struct
import sys
from pathlib import Path

SPARSE_MAGIC = 0xED26FF3A
LP_MAGIC = 0x414C5030  # "LP"
HEADER_SIZE = 256

# LpMetadataTableDescriptor triples sit at this offset in the metadata header.
TABLE_DESC_OFFSET = 80

PARTITION_ENTRY_SIZE = 52
EXTENT_ENTRY_SIZE = 24
NAME_LEN = 36

CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4

EXTENT_LINEAR = 0


class SuperError(Exception):
    pass


def decode_name(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", "replace")


def slot_suffix(slot: int) -> str:
    """liblp suffixes names with the slot letter once slots exist."""
    return chr(ord("a") + (slot & 1)) if slot >= 0 else ""


def match_partition(partitions, name: str, slot: int):
    """Find `name`, tolerating liblp's `_a`/`_b` slot suffix."""
    if name in partitions and partitions[name].num_extents:
        return partitions[name]
    suffixed = f"{name}_{slot_suffix(slot)}"
    if suffixed in partitions and partitions[suffixed].num_extents:
        return partitions[suffixed]
    # `system` must not be satisfied by `system_dlkm` etc.
    matches = [p for n, p in partitions.items()
               if n in (name + "_a", name + "_b") and p.num_extents]
    return matches[0] if len(matches) == 1 else None


class Partition:
    def __init__(self, name: str, first_extent_index: int, num_extents: int,
                 group_index: int):
        self.name = name
        self.first_extent_index = first_extent_index
        self.num_extents = num_extents
        self.group_index = group_index
        self.extents = []


class SparseReader:
    """Random-access reader over a raw file or a sparse image."""

    def __init__(self, path: Path):
        self.path = path
        self.handle = path.open("rb")
        head = self.handle.read(28)
        self.handle.seek(0)
        self.sparse = len(head) == 28 and \
            struct.unpack_from("<I", head, 0)[0] == SPARSE_MAGIC
        if self.sparse:
            (_magic, _major, _minor, self.file_hdr_sz, self.chunk_hdr_sz,
             self.blk_sz, self.total_blks, self.total_chunks,
             _checksum) = struct.unpack_from("<IHHHHIIII", head, 0)
            if (_major != 1 or self.file_hdr_sz < 28 or self.chunk_hdr_sz < 12
                    or not self.blk_sz or self.blk_sz % 4):
                self.handle.close()
                raise SuperError(f"{path.name}: invalid sparse header")
        else:
            self.blk_sz = 4096
            self.total_blks = 0
        self._chunks = None
        self._starts = None

    def close(self):
        self.handle.close()

    def raw_size(self) -> int:
        size = self.handle.seek(0, 2)
        self.handle.seek(0)
        return size

    def size(self) -> int:
        """Logical size: expanded for sparse, file size for raw."""
        return self.total_blks * self.blk_sz if self.sparse else self.raw_size()

    def _chunk_map(self):
        """[(logical_byte_offset, byte_len, file_offset, is_fill, fill_pattern)]."""
        entries = []
        cursor = self.file_hdr_sz
        raw_size = self.raw_size()
        expanded = 0
        for _ in range(self.total_chunks):
            if cursor + self.chunk_hdr_sz > raw_size:
                raise SuperError(f"{self.path.name}: sparse chunk header past EOF")
            self.handle.seek(cursor)
            (chunk_type, _reserved, chunk_sz, total_sz) = struct.unpack(
                "<2H2I", self.handle.read(12))
            body = cursor + self.chunk_hdr_sz
            length = chunk_sz * self.blk_sz
            payload_size = {CHUNK_RAW: length, CHUNK_FILL: 4,
                            CHUNK_DONT_CARE: 0, CHUNK_CRC32: 4}.get(chunk_type)
            if payload_size is None:
                raise SuperError(
                    f"{self.path.name}: unknown sparse chunk type {chunk_type:#x}")
            if (total_sz != self.chunk_hdr_sz + payload_size
                    or cursor + total_sz > raw_size
                    or (chunk_type == CHUNK_CRC32 and chunk_sz != 0)):
                raise SuperError(f"{self.path.name}: invalid sparse chunk size")
            if chunk_type == CHUNK_RAW:
                entries.append((expanded, length, body, False, b""))
            elif chunk_type == CHUNK_FILL:
                self.handle.seek(body)
                entries.append((expanded, length, body, True, self.handle.read(4)))
            elif chunk_type == CHUNK_DONT_CARE:
                entries.append((expanded, length, 0, True, None))
            expanded += length
            cursor += total_sz
        if expanded != self.size():
            raise SuperError(f"{self.path.name}: sparse block count mismatch")
        return entries

    def read_at(self, offset: int, length: int) -> bytes:
        """Read `length` logical bytes at logical byte `offset`."""
        if length == 0:
            return b""
        if length < 0 or offset < 0 or offset + length > self.size():
            raise SuperError(f"{self.path.name}: read outside image")
        if not self.sparse:
            self.handle.seek(offset)
            data = self.handle.read(length)
            if len(data) != length:
                raise SuperError(f"{self.path.name}: short read")
            return data

        if self._chunks is None:
            self._chunks = self._chunk_map()
            self._starts = [c[0] for c in self._chunks]
        chunks, starts = self._chunks, self._starts

        # first chunk whose end is past `offset`
        lo, hi = 0, len(chunks)
        while lo < hi:
            mid = (lo + hi) // 2
            if starts[mid] + chunks[mid][1] <= offset:
                lo = mid + 1
            else:
                hi = mid

        want = length
        out = bytearray()
        for index in range(lo, len(chunks)):
            chunk_off, chunk_len, file_off, is_fill, fill = chunks[index]
            if want <= 0 or chunk_off >= offset + length:
                break
            skip = max(0, offset - chunk_off)
            take = min(chunk_len - skip, want)
            if take <= 0:
                continue
            if is_fill:
                fill = fill or b"\0" * 4
                phase = skip % 4
                out += (fill * ((phase + take + 3) // 4))[phase:phase + take]
            else:
                self.handle.seek(file_off + skip)
                out += self.handle.read(take)
            want -= take
        if len(out) != length:
            raise SuperError(f"{self.path.name}: short sparse read")
        return bytes(out)


class MultiReader:
    """One logical byte stream over a single or split super image.

    Raw pieces are concatenated. Fastboot sparse pieces of equal logical size
    overlay one another: DONT_CARE chunks leave other pieces' data untouched.
    """

    def __init__(self, readers):
        self.readers = readers
        self.overlay = (len(readers) > 1 and all(r.sparse for r in readers)
                        and len({r.size() for r in readers}) == 1)
        self.boundaries = []
        acc = 0
        for r in readers:
            acc += r.size()
            self.boundaries.append(acc)
        self.size = readers[0].size() if self.overlay else acc
        self.segments = []
        if self.overlay:
            for reader in readers:
                for offset, length, _file, is_fill, fill in reader._chunk_map():
                    if length and not (is_fill and fill is None):
                        self.segments.append((offset, length, reader))
            self.segments.sort(key=lambda segment: segment[0])
            previous_end = 0
            for offset, length, _reader in self.segments:
                if offset < previous_end:
                    self.overlay = False
                    self.size = acc
                    self.segments = []
                    break
                previous_end = offset + length
            self.starts = [segment[0] for segment in self.segments]

    def close(self):
        for r in self.readers:
            r.close()

    def read(self, offset: int, length: int) -> bytes:
        if length == 0:
            return b""
        if length < 0 or offset < 0 or offset + length > self.size:
            raise SuperError("read outside super image")
        if len(self.readers) == 1:
            return self.readers[0].read_at(offset, length)
        if self.overlay:
            out = bytearray(length)
            index = max(0, bisect_right(self.starts, offset) - 1)
            while index < len(self.segments):
                start, size, reader = self.segments[index]
                if start >= offset + length:
                    break
                lo, hi = max(start, offset), min(start + size, offset + length)
                if lo < hi:
                    out[lo - offset:hi - offset] = reader.read_at(lo, hi - lo)
                index += 1
            return bytes(out)

        out = bytearray()
        for r, end in zip(self.readers, self.boundaries):
            if len(out) >= length:
                break
            start = end - r.size()
            if end <= offset:
                continue
            if start >= offset + length:
                break
            local = max(0, offset - start)
            want = min(r.size() - local, length - len(out))
            if want > 0:
                out += r.read_at(local, want)
        return bytes(out)


def split_files(path: Path):
    """super.img -> [super.img]; super.img.0 -> [super.img.0, super.img.1, ...]."""
    if path.name.endswith(".img.0"):
        parts = sorted((p for p in path.parent.glob(path.name[:-1] + "*")
                        if p.name.rsplit(".", 1)[1].isdigit()),
                       key=lambda p: int(p.name.rsplit(".", 1)[1]))
        indices = [int(p.name.rsplit(".", 1)[1]) for p in parts]
        if indices != list(range(len(parts))) or not all(p.is_file() for p in parts):
            raise SuperError("split super image has missing or duplicate pieces")
        if parts:
            return parts
    return [path]


def open_super(path: Path) -> MultiReader:
    if not path.exists():
        raise SuperError(f"{path} not found")
    readers = []
    try:
        for piece in split_files(path):
            readers.append(SparseReader(piece))
        return MultiReader(readers)
    except Exception:
        for reader in readers:
            reader.close()
        raise


def parse_metadata(multi: MultiReader, bases, slot: int):
    """Return ({name: Partition}, [extent dicts]) for one metadata slot.

    `bases` is the ascending list of validated metadata starting offsets found
    in the image; slot N uses the Nth copy when present.
    """
    base = bases[slot] if slot < len(bases) else bases[0]
    header = multi.read(base, HEADER_SIZE)
    if len(header) < HEADER_SIZE or struct.unpack_from("<I", header, 0)[0] != LP_MAGIC:
        raise SuperError(f"slot {slot}: bad metadata header magic at {base}")

    header_size = struct.unpack_from("<I", header, 8)[0]
    if header_size == 0 or header_size > 4096:
        raise SuperError(f"slot {slot}: implausible header_size {header_size}")

    # LpMetadataTableDescriptor triples live at +80: partitions, extents,
    # groups, block_devices (offset, num_entries, entry_size).
    descriptors = {}
    for i, name in enumerate(("partitions", "extents", "groups", "block_devices")):
        off, num, size = struct.unpack_from("<3I", header, TABLE_DESC_OFFSET + 12 * i)
        descriptors[name] = (off, num, size)

    p_off, p_num, p_size = descriptors["partitions"]
    x_off, x_num, x_size = descriptors["extents"]
    if p_size != PARTITION_ENTRY_SIZE or x_size != EXTENT_ENTRY_SIZE:
        raise SuperError(f"slot {slot}: unexpected entry sizes "
                         f"partitions={p_size} extents={x_size}")
    if p_num == 0:
        raise SuperError(f"slot {slot}: empty partition table")

    tables_size = struct.unpack_from("<I", header, 44)[0]
    table_base = base + header_size
    if header_size < 128 or table_base + tables_size > multi.size:
        raise SuperError(f"slot {slot}: invalid metadata size")
    for off, count, size in descriptors.values():
        if off + count * size > tables_size:
            raise SuperError(f"slot {slot}: table outside metadata")
    partitions = {}
    for i in range(p_num):
        raw = multi.read(table_base + p_off + i * p_size, p_size)
        if len(raw) < p_size:
            raise SuperError(f"slot {slot}: short read on partition entry {i}")
        name = decode_name(raw[0:NAME_LEN])
        if not name:
            continue
        _attrs, first, count, group = struct.unpack_from("<4I", raw, NAME_LEN)
        partitions[name] = Partition(name, first, count, group)

    extents = []
    for i in range(x_num):
        raw = multi.read(table_base + x_off + i * x_size, x_size)
        if len(raw) < x_size:
            raise SuperError(f"slot {slot}: short read on extent entry {i}")
        num_sectors, target_type, target_data, target_source = \
            struct.unpack_from("<QIQI", raw, 0)
        extents.append({"num_sectors": num_sectors, "target_type": target_type,
                        "target_data": target_data,
                        "target_source": target_source})

    for part in partitions.values():
        end = part.first_extent_index + part.num_extents
        if end > len(extents):
            raise SuperError(f"partition {part.name}: extent range past table")
        part.extents = extents[part.first_extent_index:end]
    return partitions, extents


def find_metadata_bases(multi: MultiReader, scan_limit: int = 1 << 20) -> list:
    """Ascending offsets of every valid LP metadata header near the start.

    Most super images place a 4096-byte geometry block at 0 and the first
    metadata copy right after it, but images built without one (as some OPLUS
    donors are) start the metadata at an arbitrary 4096-aligned offset instead,
    so the location is discovered rather than assumed.
    """
    window = multi.read(0, min(scan_limit, multi.size))
    bases = []
    offset = 0
    while True:
        idx = window.find(struct.pack("<I", LP_MAGIC), offset)
        if idx < 0:
            break
        offset = idx + 1
        if idx % 512 or idx + HEADER_SIZE > multi.size:
            continue
        header = multi.read(idx, HEADER_SIZE)
        if len(header) < HEADER_SIZE:
            continue
        header_size = struct.unpack_from("<I", header, 8)[0]
        if not 0 < header_size <= 4096:
            continue
        p_size = struct.unpack_from("<I", header, TABLE_DESC_OFFSET + 8)[0]
        x_size = struct.unpack_from("<I", header, TABLE_DESC_OFFSET + 12 + 8)[0]
        if p_size == PARTITION_ENTRY_SIZE and x_size == EXTENT_ENTRY_SIZE:
            bases.append(idx)
    if not bases:
        raise SuperError("no valid LP metadata found in the super image")
    return bases


def write_partition(multi: MultiReader, part, output):
    """Stream LP extents in 1 MiB chunks; LP sectors are always 512 bytes."""
    for ext in part.extents:
        kind = ext["target_type"]
        if kind not in (EXTENT_LINEAR, 1):  # liblp ZERO extent
            raise SuperError(f"{part.name}: unsupported extent type {kind}")
        if kind == EXTENT_LINEAR and ext["target_source"] != 0:
            raise SuperError(f"{part.name}: extent source {ext['target_source']} "
                             f"is not the default block device")
        offset = ext["target_data"] * 512
        remaining = ext["num_sectors"] * 512
        if kind == EXTENT_LINEAR and offset + remaining > multi.size:
            raise SuperError(f"{part.name}: extent outside super image")
        while remaining:
            length = min(remaining, 1 << 20)
            output.write(multi.read(offset, length) if kind == EXTENT_LINEAR
                         else b"\0" * length)
            offset += length
            remaining -= length


def extract(path: Path, wanted, outdir: Path, slot: int) -> list:
    multi = open_super(path)
    try:
        if multi.size == 0:
            raise SuperError("super image is empty")
        bases = find_metadata_bases(multi)
        partitions, _ = parse_metadata(multi, bases, slot)
        if not partitions:
            raise SuperError(f"slot {slot}: metadata holds no partitions")

        selected = [(name, match_partition(partitions, name, slot)) for name in wanted]
        missing = [name for name, part in selected if part is None]
        if missing:
            raise SuperError(f"not present in super metadata: {', '.join(missing)}")
        written = []
        for name, part in selected:
            out_path = outdir / f"{name}.img"
            temporary = outdir / f"{name}.img.partial"
            try:
                with temporary.open("wb") as output:
                    write_partition(multi, part, output)
                temporary.replace(out_path)
            finally:
                temporary.unlink(missing_ok=True)
            size = sum(ext["num_sectors"] * 512 for ext in part.extents)
            print(f"  {name}: {size // 1048576}M "
                  f"({len(part.extents)} extent(s))", file=sys.stderr)
            written.append(out_path)
        return written
    finally:
        multi.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="extract partitions from a super image")
    ap.add_argument("super", help="super.img (raw or sparse), or super.img.0")
    ap.add_argument("-o", "--out", default=".", help="output directory")
    ap.add_argument("-p", "--partition", action="append", default=[],
                    help="partition name (repeatable)")
    ap.add_argument("-S", "--slot", type=int, default=0,
                    help="slot number (default 0)")
    ap.add_argument("--list", action="store_true", help="list partitions and exit")
    args = ap.parse_args()

    src = Path(args.super)
    if not src.is_file():
        print(f"error: {src} is not a file", file=sys.stderr)
        return 1
    if args.slot not in (0, 1):
        ap.error("slot must be 0 or 1")
    if any(not name or not all(c.isascii() and (c.isalnum() or c == "_")
                              for c in name) for name in args.partition):
        ap.error("partition names must contain only ASCII letters, digits or underscores")

    try:
        if args.list:
            multi = open_super(src)
            try:
                bases = find_metadata_bases(multi)
                partitions, _ = parse_metadata(multi, bases, args.slot)
            finally:
                multi.close()
            for name in sorted(partitions):
                sectors = sum(e["num_sectors"] for e in partitions[name].extents)
                print(f"{name}\t{sectors * 512}")
            return 0

        if not args.partition:
            print("error: no --partition given", file=sys.stderr)
            return 1

        outdir = Path(args.out)
        outdir.mkdir(parents=True, exist_ok=True)
        extract(src, args.partition, outdir, args.slot)
        missing = [p for p in args.partition
                   if not (outdir / f"{p}.img").exists()]
        if missing:
            print(f"error: not extracted: {', '.join(missing)}", file=sys.stderr)
            return 1
        return 0
    except (SuperError, OSError, struct.error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
