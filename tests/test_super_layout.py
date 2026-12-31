import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

from lib.super_layout import LayoutError, lpmake_arguments, parse_lp_image, parse_misc_info, parse_payload_metadata
from lib.rom_source import ingest


def varint(number):
    result = bytearray()
    while number > 127:
        result.append((number & 127) | 128)
        number >>= 7
    result.append(number)
    return bytes(result)


def field(number, wire, value):
    key = varint((number << 3) | wire)
    if wire == 0:
        return key + varint(value)
    return key + varint(len(value)) + value


def make_super(path):
    geometry = bytearray(52)
    struct.pack_into("<II", geometry, 0, 0x616C4467, 52)
    struct.pack_into("<III", geometry, 40, 65536, 2, 4096)
    geometry[8:40] = hashlib.sha256(geometry).digest()
    path.write_bytes(b"\0" * 4096 + geometry + b"\0" * 4044)

    group = struct.pack("<36sIQ", b"main_a", 0, 8 * 1024 * 1024)
    device = struct.pack("<QIIQ36sI", 2048, 4096, 0, 32 * 1024 * 1024, b"super", 0)
    extent = struct.pack("<QIQI", 2, 0, 2048, 0)
    partition = struct.pack("<36sIIII", b"system_a", 1, 0, 1, 0)
    tables = partition + extent + group + device
    header = bytearray(128)
    struct.pack_into("<IHHI", header, 0, 0x414C5030, 10, 0, 128)
    struct.pack_into("<IIIIIIIIIIII", header, 80, 0, 1, 52, 52, 1, 24, 76, 1, 48, 124, 1, 64)
    struct.pack_into("<I", header, 44, len(tables))
    header[48:80] = hashlib.sha256(tables).digest()
    header[12:44] = hashlib.sha256(header).digest()
    with path.open("r+b") as f:
        f.seek(12288); f.write(header); f.write(tables)
        f.seek(12288 + 65536); f.write(header); f.write(tables)
        f.seek(32 * 1024 * 1024 - 1); f.write(b"\0")


def make_payload(path):
    group = field(1, 2, b"main") + field(2, 0, 123456) + field(3, 2, b"system")
    dynamic = field(1, 2, group) + field(2, 0, 1)
    manifest = field(15, 2, dynamic)
    payload = b"CrAU" + struct.pack(">QQI", 2, len(manifest), 0) + manifest + b"payload data"
    path.write_bytes(payload)


class SuperLayoutTest(unittest.TestCase):
    def test_parse_liblp_and_checksums(self):
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "super.img"
            make_super(image)
            layout = parse_lp_image(image)
            self.assertEqual(layout["super_size"], 32 * 1024 * 1024)
            self.assertEqual(layout["groups"][0]["name"], "main_a")
            self.assertEqual(layout["partitions"][0]["name"], "system_a")
            data = bytearray(image.read_bytes())
            data[12288 + 128] ^= 1
            image.write_bytes(data)
            with self.assertRaises(LayoutError):
                parse_lp_image(image)

    def test_payload_groups_and_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            payload = Path(temp) / "payload.bin"
            make_payload(payload)
            result = parse_payload_metadata(payload)
            self.assertEqual(result["groups"][0]["partitions"], ["system"])
            self.assertTrue(result["snapshot_enabled"])

    def test_misc_info_physical_size_and_groups(self):
        with tempfile.TemporaryDirectory() as temp:
            info = Path(temp) / "misc_info.txt"
            info.write_text("super_partition_size=1000000\nsuper_partition_groups=main\nsuper_main_group_size=900000\nsuper_main_partition_list=system vendor\nvirtual_ab=true\n")
            result = parse_misc_info(info)
            self.assertEqual(result["super_size"], 1000000)
            self.assertEqual(result["groups"][0]["partitions"], ["system", "vendor"])
            self.assertTrue(result["virtual_ab"])

    def test_ingest_raw_super_magic_is_at_geometry_offset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "super.img"
            make_super(image)
            target = root / "out"
            result = ingest(image, target, "stock", {"system"})
            self.assertIn("super_layout", result)
            self.assertTrue((target / "system.img").is_file())
            self.assertTrue((target / "super_layout.json").is_file())

    def test_ingest_nested_tgz_preserves_firmware_images(self):
        import io
        import tarfile
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            inner = root / "images.tar"
            with tarfile.open(inner, "w") as archive:
                for name, data in (("images/boot.img", b"boot"), ("images/vendor.img", b"vendor")):
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
            outer = root / "rom.tgz"
            with tarfile.open(outer, "w:gz") as archive:
                archive.add(inner, arcname="images.tar")
            target = root / "out"
            ingest(outer, target, "stock", {"vendor"})
            self.assertEqual((target / "boot.img").read_bytes(), b"boot")
            self.assertEqual((target / "vendor.img").read_bytes(), b"vendor")

    def test_ingest_sparse_super_with_mocked_converter(self):
        import shutil
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            raw = root / "raw.img"
            make_super(raw)
            source = root / "super.img"
            source.write_bytes(bytes.fromhex("3aff26ed") + b"sparse")
            def convert(args, check=False):
                destination = args[2]
                shutil.copyfile(raw, destination)
                class Result:
                    returncode = 0
                return Result()
            with patch("lib.rom_source.shutil.which", return_value="simg2img"), patch("lib.rom_source.subprocess.run", side_effect=convert):
                result = ingest(source, root / "out", "stock", {"system"})
            self.assertIn("super_layout", result)
            self.assertTrue((root / "out" / "system.img").is_file())

    def test_ingest_zip_payload_metadata(self):
        import zipfile
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            payload = root / "payload.bin"
            make_payload(payload)
            source = root / "recovery.zip"
            with zipfile.ZipFile(source, "w") as archive:
                archive.write(payload, "payload.bin")
            result = ingest(source, root / "out", "stock", {"system"})
            self.assertIn("payload_layout", result)
            self.assertTrue((root / "out" / "payload_layout.json").is_file())

    def test_build_args_preserve_capacity_and_reject_overflow(self):
        with tempfile.TemporaryDirectory() as temp:
            for name in ("system", "system_ext", "product", "vendor"):
                (Path(temp) / f"{name}.img").write_bytes(b"x" * (9 * 1024 * 1024 if name == "system" else 4096))
            layout = {"super_size": 64 * 1024 * 1024, "metadata_max_size": 65536,
                      "metadata_slots": 3, "logical_block_size": 4096, "virtual_ab": True,
                      "device": {"name": "super", "alignment": 4096, "alignment_offset": 0},
                      "groups": [{"name": "main_a", "maximum_size": 8 * 1024 * 1024}],
                      "partitions": [{"name": "system_a", "attributes": 1, "group": "main_a", "extents": [{"sectors": 1}]},
                                    {"name": "system_ext_a", "attributes": 1, "group": "main_a", "extents": [{"sectors": 1}]},
                                    {"name": "product_a", "attributes": 1, "group": "main_a", "extents": [{"sectors": 1}]},
                                    {"name": "vendor_a", "attributes": 1, "group": "main_a", "extents": [{"sectors": 1}]}]}
            with self.assertRaisesRegex(LayoutError, "exceeds Stock capacity"):
                lpmake_arguments(layout, temp, Path(temp) / "out.img")

    def test_manual_lpmake_has_empty_secondary_partitions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("system", "system_ext", "product", "vendor"):
                (root / f"{name}.img").write_bytes(b"x" * 4096)
            from lib.super_layout import manual_layout
            layout = manual_layout(32 * 1024 * 1024, "main_a", "ab")
            args = lpmake_arguments(layout, root, root / "out.img")
            self.assertIn("--block-size", args)
            self.assertNotIn("--virtual-ab", args)
            self.assertIn("system_b:readonly:0:main_b", args)
            self.assertIn("--group", args)

    def test_recovery_resolution_synthesizes_empty_b_slot(self):
        from lib.super_layout import recovery_layout
        with tempfile.TemporaryDirectory() as temp:
            metadata = Path(temp) / "payload_layout.json"
            metadata.write_text('{"groups":[{"name":"main","maximum_size":16777216,"partitions":["system","system_ext","product","vendor"]}],"snapshot_enabled":true}')
            layout = recovery_layout(None, metadata, 64 * 1024 * 1024, "", "auto")
            names = {part["name"] for part in layout["partitions"]}
            self.assertTrue({"system_a", "system_ext_a", "product_a", "vendor_a"}.issubset(names))
            self.assertTrue({"system_b", "system_ext_b", "product_b", "vendor_b"}.issubset(names))
            self.assertEqual({group["name"] for group in layout["groups"]}, {"main_a", "main_b"})

    def test_lpmake_uses_default_group_without_declaring_it(self):
        from lib.super_layout import manual_layout
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("system", "system_ext", "product", "vendor"):
                (root / f"{name}.img").write_bytes(b"x" * 4096)
            layout = manual_layout(32 * 1024 * 1024, "default", "a_only")
            args = lpmake_arguments(layout, root, root / "out.img")
            self.assertNotIn("--group", args)
            self.assertIn("--image", args)
            self.assertIn("system:readonly:4096:default", args)

    def test_payload_needs_physical_size(self):
        from lib.super_layout import payload_layout
        with self.assertRaisesRegex(LayoutError, "physical super size"):
            payload_layout({"groups": [{"name": "main", "partitions": ["system"]}], "snapshot_enabled": True}, 0, "auto")

    def test_physical_super_overflow_fails(self):
        from lib.super_layout import manual_layout
        with tempfile.TemporaryDirectory() as temp:
            for name in ("system", "system_ext", "product", "vendor"):
                (Path(temp) / f"{name}.img").write_bytes(b"x" * 4096)
            layout = manual_layout(256 * 1024, "main", "a_only")
            with self.assertRaisesRegex(LayoutError, "physical super size"):
                lpmake_arguments(layout, temp, Path(temp) / "out.img")

    def test_malformed_payload_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            payload = Path(temp) / "bad.bin"
            payload.write_bytes(b"bad")
            with self.assertRaises(LayoutError):
                parse_payload_metadata(payload)


if __name__ == "__main__":
    unittest.main()
