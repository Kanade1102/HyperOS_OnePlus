#!/usr/bin/env python3
"""Dependency-free regression check: python3 tests/test_super_extract.py."""
import importlib.util
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("super_extract", ROOT / "lib/super_extract.py")
super_extract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(super_extract)
PARTS = ("system", "system_ext", "product", "mi_ext")


def fixture(suffix="_a"):
    names = PARTS + ("vendor", "odm")
    data = bytearray(49152)
    header = bytearray(256)
    struct.pack_into("<IHHI", header, 0, super_extract.LP_MAGIC, 10, 0, len(header))
    tables = bytearray()
    expected = {}
    for i, name in enumerate(names):
        tables += struct.pack("<36s4I", (name + suffix).encode(), 0, i, 1, 0)
        body = bytes([i + 1]) * 4096
        offset = 16384 + i * 4096
        data[offset:offset + len(body)] = body
        expected[name] = body
    extents_offset = len(tables)
    for i in range(len(names)):
        tables += struct.pack("<QIQI", 8, 0, (16384 + i * 4096) // 512, 0)
    struct.pack_into("<I", header, 44, len(tables))
    struct.pack_into("<3I", header, 80, 0, len(names), 52)
    struct.pack_into("<3I", header, 92, extents_offset, len(names), 24)
    data[12288:12544] = header
    data[12544:12544 + len(tables)] = tables
    return bytes(data), expected


def sparse(data):
    chunks = []
    for offset in range(0, len(data), 4096):
        block = data[offset:offset + 4096]
        if block == b"\0" * 4096:
            kind, body = super_extract.CHUNK_DONT_CARE, b""
        elif block == block[:4] * 1024:
            kind, body = super_extract.CHUNK_FILL, block[:4]
        else:
            kind, body = super_extract.CHUNK_RAW, block
        chunks.append(struct.pack("<2H2I", kind, 0, 1, 12 + len(body)) + body)
    return struct.pack("<IHHHHIIII", super_extract.SPARSE_MAGIC, 1, 0, 28, 12,
                       4096, len(data) // 4096, len(chunks), 0) + b"".join(chunks)


def run(command, **kwargs):
    result = subprocess.run(command, text=True, capture_output=True, **kwargs)
    assert result.returncode == 0, (command, result.stdout, result.stderr)
    return result


def main():
    with tempfile.TemporaryDirectory(prefix="super-check-") as temp:
        base = Path(temp)
        raw, expected = fixture()
        raw_path = base / "super.img"
        raw_path.write_bytes(raw)
        sparse_path = base / "sparse.img"
        sparse_path.write_bytes(sparse(raw))
        split_dir = base / "split"
        split_dir.mkdir()
        # Concatenated sparse pieces; system_ext begins in the second piece.
        for i, piece in enumerate((raw[:20480], raw[20480:])):
            (split_dir / f"super.img.{i}").write_bytes(sparse(piece))
        split_path = split_dir / "super.img.0"
        overlay_dir = base / "overlay"
        overlay_dir.mkdir()
        # Fastboot resparse pieces each span the whole logical image.
        for i, piece in enumerate((raw[:20480] + b"\0" * (len(raw) - 20480),
                                   b"\0" * 20480 + raw[20480:])):
            (overlay_dir / f"super.img.{i}").write_bytes(sparse(piece))
        overlay_path = overlay_dir / "super.img.0"
        equal_dir = base / "equal-split"
        equal_dir.mkdir()
        for i, piece in enumerate((raw[:24576], raw[24576:])):
            (equal_dir / f"super.img.{i}").write_bytes(sparse(piece))
        equal_path = equal_dir / "super.img.0"
        for index, path in enumerate((raw_path, sparse_path, split_path, overlay_path, equal_path)):
            out = base / f"direct-{index}"
            out.mkdir()
            super_extract.extract(path, PARTS, out, 0)
            assert {p.name for p in out.iterdir()} == {f"{p}.img" for p in PARTS}
            for part in PARTS:
                assert (out / f"{part}.img").read_bytes() == expected[part]
        reader_path = base / "fill.img"
        pattern = b"\x12\x34\x56\x78" * 1024
        reader_path.write_bytes(sparse(pattern))
        reader = super_extract.SparseReader(reader_path)
        try:
            assert reader.read_at(1, 100) == pattern[1:101]
        finally:
            reader.close()
        assert super_extract.match_partition({"system_dlkm": object()}, "system", 0) is None
        missing = base / "missing"
        missing.mkdir()
        (missing / "absent.img").write_bytes(b"stale")
        try:
            super_extract.extract(raw_path, ("absent",), missing, 0)
        except super_extract.SuperError:
            pass
        else:
            raise AssertionError("missing partition accepted")
        assert (missing / "absent.img").read_bytes() == b"stale"
        truncated = base / "truncated.img"
        truncated.write_bytes(raw[:20000])
        bad_out = base / "bad-out"
        bad_out.mkdir()
        try:
            super_extract.extract(truncated, PARTS, bad_out, 0)
        except super_extract.SuperError:
            pass
        else:
            raise AssertionError("truncated partition accepted")
        assert not list(bad_out.iterdir())
        for damaged in (sparse(raw)[:-1], sparse(raw)[:30]):
            truncated.write_bytes(damaged)
            try:
                super_extract.extract(truncated, PARTS, bad_out, 0)
            except super_extract.SuperError:
                pass
            else:
                raise AssertionError("truncated sparse image accepted")
        # 64-bit target_data/source layout, ZERO extents, unsuffixed names.
        metadata = super_extract.open_super(raw_path)
        try:
            table, _ = super_extract.parse_metadata(metadata,
                super_extract.find_metadata_bases(metadata), 0)
            assert table["system_a"].extents[0]["target_source"] == 0
            assert table["system_a"].extents[0]["target_data"] == 32
        finally:
            metadata.close()
        unsuffixed = base / "unsuffixed.img"
        unsuffixed.write_bytes(fixture("")[0])
        out = base / "unsuffixed-out"
        out.mkdir()
        super_extract.extract(unsuffixed, PARTS, out, 0)
        for part in PARTS:
            assert (out / f"{part}.img").read_bytes() == expected[part]
        zero = super_extract.Partition("zero", 0, 1, 0)
        zero.extents = [{"target_type": 1, "target_data": 0,
                         "num_sectors": 8, "target_source": 0}]
        output = io.BytesIO()
        multi = super_extract.open_super(raw_path)
        try:
            super_extract.write_partition(multi, zero, output)
        finally:
            multi.close()
        assert output.getvalue() == b"\0" * 4096

        text = (ROOT / "port.sh").read_text()
        helpers = text[text.index("resolve_input() {"):text.index("unpack_erofs() {")]
        shell = base / "helpers.sh"
        shell.write_text('''set -euo pipefail
HERE="$1"; PY="$2"; DL="$4"
log() { printf '%s\\n' "$*" >&2; }
run() { "$@"; }
quiet_run() { "$@"; }
die() { printf '%s\\n' "$*" >&2; exit 1; }
EROFS_BIN=/nonexistent
''' + helpers + '''
get_images "$3" "$4" hyperos system system_ext product mi_ext
for p in system system_ext product mi_ext; do
    eval 'printf "%s\\n" "$IMG_'"$p"'"'
done
''')
        tool_dir = base / "bin"
        tool_dir.mkdir()
        dumper = tool_dir / "payload_dumper"
        dumper.write_text('''#!/usr/bin/env bash
printf 'called\\n' >> "$DUMPER_MARKER"
case "$(basename "$1")" in payload.bin|payload.zip) ;; *) exit 91;; esac
mkdir -p "$3"
IFS=, read -ra parts <<< "$5"
for p in "${parts[@]}"; do printf payload > "$3/$p.img"; done
''')
        dumper.chmod(0o755)
        marker = base / "dumper-called"
        env = dict(os.environ, PATH=str(tool_dir) + os.pathsep + os.environ["PATH"],
                   DUMPER_MARKER=str(marker))
        inputs = [raw_path, sparse_path, split_path, overlay_path, equal_path,
                  split_dir, overlay_dir, equal_dir]
        plain = base / "plain"
        plain.mkdir()
        for part in PARTS:
            (plain / f"{part}.img").write_bytes(expected[part])
        inputs.append(plain)
        nested = base / "nested"
        (nested / "hyperos/super").mkdir(parents=True)
        (nested / "hyperos/super/super.img").write_bytes(raw)
        (nested / "hyperos/payload.bin").write_bytes(b"payload")
        inputs.append(nested)
        for label, files in (
            ("root", [("super.img", raw)]),
            ("nested", [("rom/images/super.img", raw)]),
            ("super-priority", [("hyperos/super/super.img", raw),
                                ("hyperos/payload.bin", b"payload")]),
            ("split", [(f"rom/images/{p.name}", p.read_bytes())
                       for p in sorted(split_dir.iterdir())]),
            ("overlay", [(f"rom/images/{p.name}", p.read_bytes())
                         for p in sorted(overlay_dir.iterdir())]),
            ("equal-split", [(f"rom/images/{p.name}", p.read_bytes())
                             for p in sorted(equal_dir.iterdir())]),
            ("plain", [(f"images/{p.name}", p.read_bytes())
                       for p in sorted(plain.iterdir())]),
        ):
            archive = base / f"{label}.zip"
            with zipfile.ZipFile(archive, "w") as z:
                for name, content in files:
                    z.writestr(name, content)
            inputs.append(archive)
        # Content-based archive detection, including URLs saved under misleading suffixes.
        for suffix in ("zip", "tgz", "tar.xz"):
            archive = base / f"full-rom.{suffix}"
            files = {"hyperos/super/super.img": raw, "hyperos/payload.bin": b"payload",
                     "hyperos/rom-info.txt": b"keep the whole ROM folder"}
            if suffix == "zip":
                with zipfile.ZipFile(archive, "w") as z:
                    for name, content in files.items():
                        z.writestr(name, content)
            else:
                with tarfile.open(archive, "w:gz" if suffix == "tgz" else "w:xz") as z:
                    for name, content in files.items():
                        entry = tarfile.TarInfo(name)
                        entry.size = len(content)
                        z.addfile(entry, io.BytesIO(content))
            disguised = base / f"download-{suffix}.bin"
            disguised.write_bytes(archive.read_bytes())
            inputs.extend((archive, disguised))
        for index, source in enumerate(inputs):
            out = base / f"shell-{index}"
            result = run(["bash", str(shell), str(ROOT), sys.executable,
                          str(source), str(out)], env=env)
            paths = result.stdout.strip().splitlines()
            assert len(paths) == 4, result.stdout
            for part, path in zip(PARTS, paths):
                assert Path(path).read_bytes() == expected[part]
            assert not marker.exists(), "image inputs called payload-dumper"
            if source.name.startswith(("full-rom.", "download-")):
                assert not list(out.glob("rom-*")), "temporary ROM tree not released after extracting components"
            assert source.exists(), "user original must not be deleted"
        payload = base / "payload.zip"
        with zipfile.ZipFile(payload, "w") as z:
            z.writestr("payload.bin", b"payload")
        result = run(["bash", str(shell), str(ROOT), sys.executable,
                      str(payload), str(base / "payload-out")], env=env)
        assert marker.read_text() == "called\ncalled\n"
        for path in result.stdout.strip().splitlines():
            assert Path(path).read_bytes() == b"payload"
        payload_dir = base / "payload-rom"
        (payload_dir / "hyperos/ota").mkdir(parents=True)
        (payload_dir / "hyperos/ota/payload.bin").write_bytes(b"payload")
        result = run(["bash", str(shell), str(ROOT), sys.executable,
                      str(payload_dir), str(base / "payload-folder-out")], env=env)
        assert marker.read_text() == "called\n" * 4
        for path in result.stdout.strip().splitlines():
            assert Path(path).read_bytes() == b"payload"
        duplicate = base / "duplicate.zip"
        with zipfile.ZipFile(duplicate, "w") as z:
            z.writestr("a/super.img", raw)
            z.writestr("b/super.img", raw)
        result = subprocess.run(["bash", str(shell), str(ROOT), sys.executable,
                                 str(duplicate), str(base / "duplicate-out")],
                                env=env, capture_output=True, text=True)
        assert result.returncode != 0 and "multiple super images" in result.stderr
        malicious = base / "traversal.zip"
        with zipfile.ZipFile(malicious, "w") as z:
            z.writestr("../escaped.txt", b"bad")
        result = subprocess.run([sys.executable, str(ROOT / "lib/rom_extract.py"),
                                 str(malicious), str(base / "unsafe-out")],
                                capture_output=True, text=True)
        assert result.returncode != 0 and "unsafe ROM archive path" in result.stderr
        assert not (base / "escaped.txt").exists()
        run(["bash", "-n", str(ROOT / "port.sh")])
        for flavor in ("os3", "os4"):
            patched = base / f"{flavor}.sh"
            patched.write_text(text)
            run([sys.executable, str(ROOT / "scripts/patch_port_for_actions.py"),
                 str(patched)], env=dict(os.environ, PORT_FLAVOR=flavor, FORCE_ADB="0"))
            run(["bash", "-n", str(patched)])
    print("PASS: full ZIP/tar ROM extraction, recursive super/payload scan, sparse/split, safe archive paths")


if __name__ == "__main__":
    main()
