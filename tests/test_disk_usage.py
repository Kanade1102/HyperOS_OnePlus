#!/usr/bin/env python3
"""Disk-lifecycle regression check: python3 tests/test_disk_usage.py."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
STOCK_PARTS = ("vendor", "odm", "my_manifest", "my_product")
spec = importlib.util.spec_from_file_location("rom_extract", ROOT / "lib/rom_extract.py")
rom = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rom)


def main():
    with tempfile.TemporaryDirectory(prefix="disk-check-") as temp:
        base = Path(temp)
        archive = base / "stock.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for part in STOCK_PARTS + ("system", "system_ext", "product"):
                z.writestr(f"images/{part}.img", part.encode() * 100)
        out = rom.unpack(archive, base / "selected", STOCK_PARTS)
        assert {p.name for p in out.rglob("*.img")} == {p + ".img" for p in STOCK_PARTS}
        sparse_zip = base / "sparse.zip"
        data = b"\0" * (4 << 20) + b"donor marker"
        with zipfile.ZipFile(sparse_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("hyperos/super/super.img", data)
        sparse = rom.unpack(sparse_zip, base / "sparse") / "hyperos/super/super.img"
        assert sparse.read_bytes() == data
        assert sparse.stat().st_blocks * 512 < sparse.stat().st_size // 2

        text = (ROOT / "port.sh").read_text()
        helpers = text[text.index("resolve_input() {"):text.index("config_value() {")]
        here = base / "repo"
        (here / "lib").mkdir(parents=True)
        (here / "lib/rom_extract.py").write_text((ROOT / "lib/rom_extract.py").read_text())
        (here / "lib/super_extract.py").write_text((ROOT / "lib/super_extract.py").read_text())
        tools = base / "bin"
        tools.mkdir()
        marker = base / "parts-requested"
        dumper = tools / "payload_dumper"
        dumper.write_text('''#!/usr/bin/env bash
printf '%s' "$5" > "$PARTS_MARKER"
mkdir -p "$3"
IFS=, read -ra parts <<< "$5"
for p in "${parts[@]}"; do printf component > "$3/$p.img"; done
''')
        dumper.chmod(0o755)
        extract = tools / "extract"
        extract.write_text('''#!/usr/bin/env bash
[ "${EXTRACT_FAIL:-0}" = 0 ] || exit 1
mkdir -p "$7/$(basename "$2" .img)"
''')
        extract.chmod(0o755)
        dl = base / "work/_inputs"
        dl.mkdir(parents=True)
        downloaded = dl / "stock_download.zip"
        with zipfile.ZipFile(downloaded, "w") as z:
            z.writestr("payload.bin", b"payload")
        script = base / "check.sh"
        script.write_text('''set -euo pipefail
HERE="$1"; PY="$2"; DL="$3"; EROFS_BIN=/nonexistent; EXTRACT="$4"
log() { :; }; run() { "$@"; }; quiet_run() { "$@"; }; die() { exit 1; }
''' + helpers + '''
get_images "$DL/stock_download.zip" "$DL/stock_img" stock vendor odm my_manifest my_product
[ ! -e "$DL/stock_download.zip" ]
[ -z "$(find "$DL" -name payload.bin -print -quit)" ]
[ -z "$(find "$DL/stock_img" -name 'rom-*' -print -quit)" ]
[ -f "$IMG_vendor" ] && [ -f "$IMG_odm" ] && [ -f "$IMG_my_manifest" ] && [ -f "$IMG_my_product" ]
unpack_erofs "$IMG_vendor" "$DL/.."
[ ! -e "$IMG_vendor" ]
''')
        env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"], PARTS_MARKER=str(marker))
        subprocess.run(["bash", str(script), str(here), sys.executable, str(dl), str(extract)], env=env, check=True)
        assert marker.read_text() == ",".join(STOCK_PARTS)
        assert not list((dl / "stock_img").rglob("system*.img"))

        # Run the Actions stock probe with mocks, retaining components not caches.
        scripts = here / "scripts"
        scripts.mkdir()
        probe = scripts / "actions_probe_stock.sh"
        probe.write_text((ROOT / "scripts/actions_probe_stock.sh").read_text())
        binary = here / "bin/Linux/x86_64"
        binary.mkdir(parents=True)
        (binary / "payload_dumper").write_text(dumper.read_text())
        (binary / "payload_dumper").chmod(0o755)
        (binary / "extract.erofs").write_text(extract.read_text())
        (binary / "extract.erofs").chmod(0o755)
        (scripts / "probe_unpacked.py").write_text('''from pathlib import Path
import sys
out=Path(sys.argv[sys.argv.index('--out-dir')+1]); out.mkdir(parents=True,exist_ok=True)
(out/'probe_report.txt').write_text('fixture probe')
(out/'device.conf.generated').write_text('model=test')
(out/'probe.json').write_text('{}')
''')
        for fail in (False, True):
            probe_out = base / ("probe-fail" if fail else "probe-ok")
            cache = probe_out / "download"
            cache.mkdir(parents=True)
            stock = cache / "stock.zip"
            with zipfile.ZipFile(stock, "w") as z:
                z.writestr("payload.bin", b"payload")
            outputs = base / "github-output"
            result = subprocess.run(["bash", str(probe), str(stock), str(probe_out)],
                                    env=dict(env, GITHUB_OUTPUT=str(outputs), EXTRACT_FAIL="1" if fail else "0"),
                                    capture_output=True, text=True)
            if fail:
                assert result.returncode != 0
                assert stock.exists(), "failed probe must preserve fallback input"
            else:
                assert result.returncode == 0, (result.stdout, result.stderr)
                assert not cache.exists() and not (probe_out / "root").exists()
                images = probe_out / "images"
                assert {p.name for p in images.glob("*.img")} == {p + ".img" for p in STOCK_PARTS}
                assert f"stock_path={images}" in outputs.read_text()
        assert 'get_images "$STOCK_SRC" "$DL/stock_img" stock vendor odm my_manifest my_product' in text
        assert text.index('cleanup_download "$STOCK_SRC"') < text.index('HOS4_SRC="$(resolve_input')
    print("PASS: stock components only, probe reuse, early cache cleanup, sparse super storage, originals preserved")


if __name__ == "__main__":
    main()
