#!/usr/bin/env python3
# Property-context guard (called by port.sh after the context fixes).
#   ctxcheck.py <work> <part> [<extra ctx file>...]
#
# A line in <part>_property_contexts whose type is declared by no policy file in
# the assembled tree labels nothing; init cannot give the property area that
# context.  Reports malformed lines and dangling types.  Warns only -- a build
# must not die because a policy file is missing from the work tree.

import glob
import os
import re
import sys

TYPE_RE = re.compile(r"u:object_r:([A-Za-z0-9_.\-]+):s0")


def policy_types(work):
    declared, roletype = set(), set()
    pats = ("*/etc/selinux/*.cil", "*/*/etc/selinux/*.cil")
    files = set()
    for p in pats:
        files |= set(glob.glob(os.path.join(work, p)))
    for f in files:
        try:
            txt = open(f, "r", encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        declared |= set(re.findall(r"\(type ([A-Za-z0-9_.\-]+)\)", txt))
        roletype |= set(re.findall(r"\(roletype object_r ([A-Za-z0-9_.\-]+)\)", txt))
    return declared, roletype, len(files)


def main(argv):
    work, part = argv[0], argv[1]
    targets = [os.path.join(work, part, "etc/selinux/%s_property_contexts" % part)]
    targets += [a for a in argv[2:] if os.path.isfile(a)]
    declared, roletype, ncils = policy_types(work)
    if not ncils:
        print("  ctxcheck: no .cil files under %s; skipped" % work)
        return 0

    bad = []
    for t in targets:
        if not os.path.isfile(t):
            continue
        for i, ln in enumerate(open(t, "r", encoding="utf-8", errors="replace"), 1):
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            f = s.split()
            if len(f) < 2:
                bad.append((t, i, "MALFORMED (too few fields)", s))
                continue
            m = TYPE_RE.fullmatch(f[1])
            if not m:
                bad.append((t, i, "MALFORMED (bad context)", s))
                continue
            ty = m.group(1)
            if ty not in declared:
                bad.append((t, i, "DANGLING (type declared nowhere)", s))
            elif ty not in roletype:
                bad.append((t, i, "NO-object_r (no role binding)", s))

    for t, i, kind, s in bad:
        print("  ctxcheck: %s:%d %s: %s" % (os.path.relpath(t, work), i, kind, s))
    print("  ctxcheck: %s -> %d problem(s) across %d policy file(s)"
          % (part, len(bad), ncils))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
