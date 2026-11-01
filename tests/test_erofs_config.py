"""Tests for lib/erofs_config.py, which port.sh calls before every repack."""

import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("erofs_config", ROOT / "lib/erofs_config.py")
erofs_config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(erofs_config)


def make_unpacked(work: Path, part: str, label: str) -> None:
    """Build the layout extract.erofs produces: <work>/<part>/ and <work>/config/."""
    (work / part / "apex").mkdir(parents=True)
    (work / part / "apex" / "old.apex").write_text("x")
    cfg = work / "config"
    cfg.mkdir()
    (cfg / f"{part}_fs_config").write_text(
        f"/ 0 0 0755\n{part}/ 0 0 0755\n{part}/apex 0 0 0755\n{part}/apex/old.apex 0 0 0644\n"
    )
    (cfg / f"{part}_file_contexts").write_text(
        f"/{part} u:object_r:{label}:s0\n"
        f"/{part}/apex u:object_r:system_apex_file:s0\n"
        f"/{part}/apex/old\\.apex u:object_r:system_apex_file:s0\n"
    )


class SyncConfigTest(unittest.TestCase):
    def test_new_file_inherits_parent_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            make_unpacked(work, "system_ext", "system_file")
            (work / "system_ext" / "apex" / "com.android.vndk.v31.apex").write_text("y")

            erofs_config.sync_config(str(work), "system_ext")

            fs_config = (work / "config" / "system_ext_fs_config").read_text()
            contexts = (work / "config" / "system_ext_file_contexts").read_text()
            self.assertIn("system_ext/apex/com.android.vndk.v31.apex 0 0 0644", fs_config)
            self.assertIn(
                "/system_ext/apex/com\\.android\\.vndk\\.v31\\.apex u:object_r:system_apex_file:s0",
                contexts,
            )

    def test_vendor_new_dir_uses_shell_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            make_unpacked(work, "vendor", "vendor_file")
            (work / "vendor" / "etc" / "init").mkdir(parents=True)
            (work / "vendor" / "etc" / "init" / "permissive.rc").write_text("on init\n")

            erofs_config.sync_config(str(work), "vendor")

            fs_config = (work / "config" / "vendor_fs_config").read_text()
            self.assertIn("vendor/etc/init 0 2000 0755", fs_config)
            self.assertIn("vendor/etc/init/permissive.rc 0 2000 0644", fs_config)

    def test_existing_entries_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            make_unpacked(work, "product", "system_file")

            erofs_config.sync_config(str(work), "product")

            fs_config = (work / "config" / "product_fs_config").read_text().splitlines()
            self.assertEqual(fs_config.count("product/apex/old.apex 0 0 0644"), 1)

    def test_executable_files_mode_0755(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            make_unpacked(work, "system", "system_file")
            (work / "system" / "bin").mkdir(parents=True)
            (work / "system" / "bin" / "toybox").write_text("#!/bin/sh\n")
            (work / "system" / "etc").mkdir(parents=True)
            (work / "system" / "etc" / "init.setup.sh").write_text("#!/bin/sh\n")

            erofs_config.sync_config(str(work), "system")

            fs_config = (work / "config" / "system_fs_config").read_text()
            self.assertIn("system/bin/toybox 0 2000 0755", fs_config)
            self.assertIn("system/etc/init.setup.sh 0 2000 0755", fs_config)

if __name__ == "__main__":
    unittest.main()
