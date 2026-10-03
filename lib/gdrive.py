#!/usr/bin/env python3
# Google Drive large-file downloader (handles the confirm-token interstitial).
# Usage: gdrive.py <file_id> <output_path>

import html
import http.cookiejar
import re
import sys
import urllib.request
from urllib.parse import urlencode
from pathlib import Path

BASE = "https://drive.usercontent.google.com/download"


def _opener():
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    op.addheaders = [("User-Agent", "Mozilla/5.0")]
    return op


def _form_params(page):
    params = {}
    for tag in re.findall(r"<input[^>]+>", page):
        n = re.search(r'name="([^"]+)"', tag)
        v = re.search(r'value="([^"]*)"', tag)
        if n:
            params[n.group(1)] = html.unescape(v.group(1)) if v else ""
    return params


def download(file_id, out, log=print):
    op = _opener()
    resp = op.open(BASE + "?" + urlencode({"id": file_id, "export": "download"}))
    ctype = resp.headers.get("Content-Type", "")
    if "text/html" in ctype.lower():
        page = resp.read().decode("utf-8", "replace")
        resp.close()
        p = _form_params(page)
        q = {"id": p.get("id") or file_id,
             "export": p.get("export") or "download",
             "confirm": p.get("confirm") or "t"}
        for k in ("uuid", "at"):
            if p.get(k):
                q[k] = p[k]
        resp = op.open(BASE + "?" + urlencode(q))
    if "text/html" in resp.headers.get("Content-Type", "").lower():
        resp.close()
        raise ValueError("Google Drive returned HTML, not the file; check sharing permissions or download quota")
    total = resp.headers.get("Content-Length")
    log("  downloading %s%s" % (file_id, " (%s bytes)" % total if total else ""))
    got = 0
    temporary = Path(str(out) + ".partial")
    try:
        with resp, temporary.open("wb") as f:
            first = resp.read(1 << 20)
            if first.lstrip().lower().startswith((b"<!doctype html", b"<html")):
                raise ValueError("Google Drive returned an HTML error page, not the file")
            chunk = first
            while chunk:
                f.write(chunk)
                got += len(chunk)
                chunk = resp.read(1 << 20)
        if got < 1024:
            raise ValueError("download too small (%d bytes) - link/id may be wrong" % got)
        if total and got != int(total):
            raise ValueError("incomplete Google Drive download: %d of %s bytes" % (got, total))
        temporary.replace(out)
        return out
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("usage: gdrive.py <file_id> <output_path>", file=sys.stderr)
        sys.exit(2)
    try:
        download(sys.argv[1], sys.argv[2])
    except (OSError, ValueError) as error:
        sys.exit(f"Google Drive download failed: {error}")
