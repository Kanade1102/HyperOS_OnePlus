#!/usr/bin/env python3
"""HyperOS 4 setup regression check: python3 tests/test_finddevice.py."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    text = (ROOT / "port.sh").read_text()
    detector = text[text.index("donor_os_major() {"):text.index("# build.prop helpers")]
    fix = text[text.index("# HyperOS 4 setup fix:"):text.index("# vendor line-based fixes")]
    assert text.index("# RES overlay") < text.index("# HyperOS 4 setup fix:") < text.index("# SELinux config synthesis")
    with tempfile.TemporaryDirectory(prefix="finddevice-check-") as temp:
        base = Path(temp)
        here = base / "repo"
        (here / "lib").mkdir(parents=True)
        (here / "lib/erofs_config.py").write_text((ROOT / "lib/erofs_config.py").read_text())
        (here / "lib/gdrive.py").write_text('''import os, pathlib, sys, zipfile
assert sys.argv[1] == "1mr5vCaqtqUHpM4Peu4wTMMdj8XZCuTGQ"
pathlib.Path(os.environ["DOWNLOAD_MARKER"]).write_text("called")
if os.environ.get("DOWNLOAD_MODE") == "fail":
    sys.exit(1)
if os.environ.get("DOWNLOAD_MODE") == "invalid":
    pathlib.Path(sys.argv[2]).write_text("<html>Google Drive error</html>")
else:
    with zipfile.ZipFile(sys.argv[2], "w") as apk:
        apk.writestr("AndroidManifest.xml", b"test manifest")
        apk.writestr("classes.dex", b"test replacement")
''')
        shell = base / "check.sh"
        shell.write_text('''set -euo pipefail
HERE="$1"; WORK="$2"; PY="$3"
PRODUCT="$WORK/product"; DL="$WORK/_inputs"
log() { printf '%s\\n' "$*"; }
run() { "$@"; }
die() { printf '%s\\n' "$*" >&2; exit 1; }
''' + detector + '''
DONOR_OS_MAJOR="$(donor_os_major || true)"
DONOR_ANDROID="$(donor_android_version || true)"
''' + fix + '''
"$PY" "$HERE/lib/erofs_config.py" sync "$WORK" product
''')
        cases = (("os4", "4", "ok", True), ("os4", "incremental", "ok", True),
                 ("os4", "3", "ok", False), ("os4", "2", "ok", False),
                 ("os4", "unknown", "ok", False), ("os3", "4", "ok", True),
                 ("os4", "os3-a16", "ok", False), ("os4", "os3-a15", "ok", False),
                 ("os4", "os3-vs-os4", "ok", False),
                 ("os4", "4", "fail", False), ("os4", "4", "invalid", False))
        for index, (flavor, version, download, applies) in enumerate(cases):
            work = base / f"case {index}"
            target = work / "product/priv-app/MIUIFindDeviceCN"
            (target / "oat/arm64").mkdir(parents=True)
            (target / "oat/arm64/old.odex").write_bytes(b"old oat")
            original = target / "MIUIFindDeviceCN.apk"
            original.write_bytes(b"original apk")
            original.chmod(0o600)
            old = target / "old.apk"
            old.write_bytes(b"older apk")
            (work / "_inputs").mkdir()
            props = work / "system/system/build.prop"
            props.parent.mkdir(parents=True)
            properties = {
                "incremental": "ro.system.build.version.incremental=17OS4.0.26\nro.build.version.release=17\n",
                "os3-a16": "ro.system.build.version.incremental=16OS3.0.301\nro.build.version.release=16\n",
                "os3-a15": "ro.mi.os.version.name=OS3.0\nro.build.version.release=15\n",
                "os3-vs-os4": "ro.mi.os.version.code=4\nro.build.version.incremental=16OS3.0.301\nro.build.version.release=16\n",
                "unknown": "ro.build.version.release=17\n",
            }
            props.write_text(properties.get(version, f"ro.mi.os.version.code={version}\n"))
            config = work / "config/product_fs_config"
            config.parent.mkdir()
            config.write_text("product/priv-app/MIUIFindDeviceCN 1000 1000 0700\n"
                              "product/priv-app/MIUIFindDeviceCN/MIUIFindDeviceCN.apk 1000 1000 0600\n")
            marker = work / "download-marker"
            result = subprocess.run(["bash", str(shell), str(here), str(work), sys.executable],
                                    env=dict(os.environ, PORT_FLAVOR=flavor, DOWNLOAD_MODE=download,
                                             DOWNLOAD_MARKER=str(marker)), text=True, capture_output=True)
            if download in ("fail", "invalid"):
                assert result.returncode != 0, (index, result.stdout, result.stderr)
                assert "donor app unchanged" in result.stderr
                assert original.read_bytes() == b"original apk"
                assert old.exists() and (target / "oat/arm64/old.odex").exists()
                assert not list((work / "_inputs").iterdir())
            elif applies:
                assert result.returncode == 0, (index, result.stdout, result.stderr)
                assert marker.exists()
                with zipfile.ZipFile(original) as apk:
                    assert apk.read("classes.dex") == b"test replacement"
                assert original.stat().st_mode & 0o777 == 0o644
                assert target.stat().st_mode & 0o777 == 0o755
                assert not old.exists() and not (target / "oat").exists()
                assert "product/priv-app/MIUIFindDeviceCN/MIUIFindDeviceCN.apk 0 0 0644" in config.read_text()
                assert "product/priv-app/MIUIFindDeviceCN 0 0 0755" in config.read_text()
                contexts = (work / "config/product_file_contexts").read_text()
                assert "system_file" in contexts
            else:
                assert result.returncode == 0, (index, result.stdout, result.stderr)
                assert not marker.exists()
                assert original.read_bytes() == b"original apk"
                assert original.stat().st_mode & 0o777 == 0o600
                assert old.exists() and (target / "oat/arm64/old.odex").exists()
        overlay = text[text.index("# RES overlay"):text.index("# HyperOS 4 setup fix:")]
        res = base / "RES"
        (res / "system_ext/priv-app/Provision/oat/arm64").mkdir(parents=True)
        (res / "system_ext/priv-app/Provision/Provision.apk").write_bytes(b"overlay Provision")
        (res / "system_ext/priv-app/Provision/oat/arm64/Provision.odex").write_bytes(b"overlay oat")
        (res / "system_ext/another-file").write_bytes(b"other overlay")
        for os_version, android in (("4", "17"), ("4", "16"), ("3", "16"), ("3", "15"), ("", "17")):
            work = base / f"overlay-{os_version}-{android}"
            provision = work / "system_ext/priv-app/Provision"
            (provision / "oat/arm64").mkdir(parents=True)
            (provision / "oat/arm64/Provision.odex").write_bytes(b"donor oat")
            (provision / "Provision.apk").write_bytes(b"donor Provision")
            script = base / "overlay.sh"
            script.write_text('''set -euo pipefail
RES="$1"; WORK="$2"; DONOR_OS_MAJOR="$3"; DONOR_ANDROID="$4"
log() { :; }
''' + overlay)
            subprocess.run(["bash", str(script), str(res), str(work), os_version, android], check=True)
            preserve = os_version != "3"
            assert (provision / "Provision.apk").read_bytes() == (b"donor Provision" if preserve else b"overlay Provision")
            assert (provision / "oat/arm64/Provision.odex").read_bytes() == (b"donor oat" if preserve else b"overlay oat")
            assert (work / "system_ext/another-file").read_bytes() == b"other overlay"
        for flavor in ("os3", "os4"):
            patched = base / f"{flavor}.sh"
            patched.write_text(text)
            subprocess.run([sys.executable, str(ROOT / "scripts/patch_port_for_actions.py"),
                            str(patched)], env=dict(os.environ, PORT_FLAVOR=flavor, FORCE_ADB="1"), check=True)
            subprocess.run(["bash", "-n", str(patched)], check=True)
            assert patched.read_text().count("donor_os_major() {") == 1
    print("PASS: OS4 FindDevice only; OS3 Provision replaced; OS4/unknown Provision preserved")


if __name__ == "__main__":
    main()
