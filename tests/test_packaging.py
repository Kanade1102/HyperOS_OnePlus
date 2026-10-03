#!/usr/bin/env python3
"""Compression regression check: python3 tests/test_packaging.py."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PARTS = ("system", "system_ext", "product", "vendor", "odm")


def main():
    original = (ROOT / "port.sh").read_text()
    with tempfile.TemporaryDirectory(prefix="packaging-check-") as temp:
        base = Path(temp)
        scripts = [("local", original)]
        for flavor in ("os3", "os4"):
            patched = base / f"{flavor}.sh"
            patched.write_text(original)
            subprocess.run([sys.executable, str(ROOT / "scripts/patch_port_for_actions.py"),
                            str(patched)], check=True,
                           env=dict(os.environ, PORT_FLAVOR=flavor, FORCE_ADB="0"))
            subprocess.run(["bash", "-n", str(patched)], check=True)
            scripts.append((flavor, patched.read_text()))
        empty_path = base / "empty-bin"
        empty_path.mkdir()
        (empty_path / "rm").symlink_to("/usr/bin/rm")
        for label, text in scripts:
            out = base / f"{label} output"
            out.mkdir()
            content = b"ROM image compression fixture\0" * 4096
            for part in PARTS:
                (out / f"{part}.img").write_bytes(content)
            start = text.index("# medium-compression zip\n")
            end = text.index(" > \"$HERE/build_info/output_zip.txt\"", start)
            block = text[start:text.rfind("\n", start, end)]
            assert "zipfile.ZIP_DEFLATED, compresslevel=5" in block
            assert "zip -" not in block
            shell = base / "package.sh"
            shell.write_text('''set -euo pipefail
OUT="$1"; PY="$2"; NAME=port
IMGS=(system.img system_ext.img product.img vendor.img odm.img)
log() { :; }
''' + block + "\n")
            # Only rm is on PATH; packaging cannot use zip(1).
            subprocess.run(["/usr/bin/bash", str(shell), str(out), sys.executable],
                           env=dict(os.environ, PATH=str(empty_path)), check=True)
            with zipfile.ZipFile(out / "port.zip") as archive:
                assert archive.testzip() is None
                assert set(archive.namelist()) == {f"{p}.img" for p in PARTS}
                for entry in archive.infolist():
                    assert entry.compress_type == zipfile.ZIP_DEFLATED
                    assert entry.compress_size < entry.file_size
                    assert archive.read(entry) == content
        workflow = (ROOT / ".github/workflows/port.yml").read_text()
        rom_artifact = workflow.split("      - name: Upload artifact\n", 1)[1].split(
            "      - name:", 1)[0]
        assert "compression-level: 5" in rom_artifact
    print("PASS: local/OS3/OS4 level-5 ZIPs without zip(1), integrity, ROM artifact level 5")


if __name__ == "__main__":
    main()
