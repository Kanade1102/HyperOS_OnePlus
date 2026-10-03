#!/usr/bin/env python3
"""Drive ROM download regression check: python3 tests/test_gdrive.py."""
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gdrive", ROOT / "lib/gdrive.py")
gdrive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gdrive)


class Response(io.BytesIO):
    def __init__(self, content, ctype="application/octet-stream", length=None):
        super().__init__(content)
        self.headers = {"Content-Type": ctype, "Content-Length": str(length if length is not None else len(content))}


class Opener:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.urls = []

    def open(self, url):
        self.urls.append(url)
        return next(self.responses)


def main():
    binary = b"PK\x03\x04" + b"ROM bytes" * 1024
    confirm = b'<input name="confirm" value="t"><input name="at" value="x&amp;y">'
    with tempfile.TemporaryDirectory(prefix="gdrive-check-") as temp:
        base = Path(temp)
        output = base / "rom.zip"
        opener = Opener(Response(confirm, "text/html"), Response(binary))
        with patch.object(gdrive, "_opener", return_value=opener):
            gdrive.download("file-id", output, log=lambda _: None)
        assert output.read_bytes() == binary
        assert "at=x%26y" in opener.urls[1]
        for response in (Response(b"<!DOCTYPE html>quota exceeded" * 200, "text/html"),
                         Response(b"<!DOCTYPE html>quota exceeded" * 200),
                         Response(binary, length=len(binary) + 100)):
            opener = Opener(Response(confirm, "text/html"), response)
            with patch.object(gdrive, "_opener", return_value=opener):
                try:
                    gdrive.download("file-id", output, log=lambda _: None)
                except ValueError:
                    pass
                else:
                    raise AssertionError("invalid download accepted")
            assert output.read_bytes() == binary, "existing output must be preserved"
            assert not list(base.glob("*.partial"))
        here = base / "repo"
        (here / "lib").mkdir(parents=True)
        (here / "lib/gdrive.py").write_text('''from pathlib import Path
import sys
assert sys.argv[1] == "file-id"
Path(sys.argv[2]).write_bytes(b"downloaded binary")
''')
        text = (ROOT / "port.sh").read_text()
        helper = text[text.index("download() {"):text.index("find_dumper() {")]
        shell = base / "download.sh"
        shell.write_text('''set -euo pipefail
HERE="$1"; PY="$2"
log() { :; }
run() { "$@"; }
die() { exit 1; }
''' + helper + '''source="$(resolve_input "$3" "$4" hyperos)" || exit 1
printf '%s\\n' "$source"
''')
        for url in ("https://drive.google.com/file/d/file-id/view?usp=sharing",
                    "https://drive.usercontent.google.com/download?id=file-id&export=download&confirm=expired"):
            result = subprocess.run(["bash", str(shell), str(here), sys.executable, url, str(base)],
                                    capture_output=True, text=True, check=True)
            assert Path(result.stdout.strip()).read_bytes() == b"downloaded binary"
        (here / "lib/gdrive.py").write_text('''import sys
sys.exit("Google Drive returned HTML, not the file")
''')
        result = subprocess.run(["bash", str(shell), str(here), sys.executable,
                                 "https://drive.google.com/file/d/file-id/view", str(base)],
                                capture_output=True, text=True)
        assert result.returncode != 0, "download failure was swallowed by command substitution"
        assert not result.stdout.strip(), "failed download emitted a successful input path"
        assert "Google Drive returned HTML" in result.stderr
    print("PASS: Drive confirmation, HTML/quota rejection, incomplete downloads, Drive URL routing")


if __name__ == "__main__":
    main()
