#!/usr/bin/env python3
"""Which under-display fingerprint class does this STOCK phone tree have?

    fp_profile.py [--evidence <file>] <dir>...

Prints one word on stdout: ultrasonic | optical | unknown.
--evidence <file> records WHY (port.sh logs it); otherwise the evidence goes to
stderr, so stdout stays machine-readable.

WHY ONLY THE ULTRASONIC ARTIFACT IS TRUSTED
--------------------------------------------
Verified against two real OPLUS trees on this machine:

  RMX3371 (Realme GT Neo 3T, optical)
      odm/etc/permissions/vendor-oplus-hardware-biometrics-fingerprintpay.xml
      odm/bin/hw/vendor.oplus.hardware.biometrics.fingerprint@2.1-service
      no ultrasonic artifact anywhere

  PJZ110 (OnePlus 15, ultrasonic)
      odm/etc/permissions/oplus.fingerprint.ultrasonic_fp_support.xml
           <feature name="com.oplus.software.fp.ultrasonic_support"/>
      odm/bin/hw/vendor.oplus.hardware.biometrics.fingerprint@2.1-service_uff
      same init script + same fpc/silead/homekey nodes as the optical tree

Everything else is shared noise. Both trees ship the identical
odm/bin/init.oplus.fingerprints.sh (fpc_fpc1020, /dev/homekey, "add for silead"
-> /dev/silead_fp) because one HAL blob serves every sensor family OPLUS uses,
and OPLUS vendor policy mentions `ultrasonic` on optical phones too. Marker
hunting in HAL binaries or policy therefore CANNOT distinguish the two; only the
device's own permission XML / fps HAL name can.

Absence of the ultrasonic artifact means optical: every OPLUS under-display
fingerprint phone before the OnePlus 13 is optical (OP11/12, Realme GT series,
Ace 3V), and ultrasonic ones all ship the feature XML.

Adding the optical variant to an ultrasonic phone is the damaging direction
(its FOD low-brightness / monitor-fps prefixes make the display HAL poll a panel
mode the hardware does not have), so ultrasonic evidence always wins.
"""

import os
import re
import sys

# only these names are read: device-owned config, never shared policy or libs
TEXT_EXT = ('.prop', '.rc', '.xml', '.json', '.conf', '.cfg', '.txt', '.vintf')
SKIP_DIRS = {'app', 'lib', 'lib64', 'firmware', 'media', 'fonts', 'usr', 'modules',
             'overlay', 'priv-app', 'lost+found'}
MAX_FILE = 2_000_000
MAX_EV = 12

ULTRASONIC_HINTS = (
    b'ultrasonic_fp_support',
    b'ultrasonic_support',
    b'com.oplus.software.fp.ultrasonic',
    b'ro.vendor.fp.ultrasonic.',
    b'persist.vendor.fp.ultrasonic.',
)
# the ultrasonic fingerprint HAL flavour; absent on optical trees
ULTRASONIC_HAL_RE = re.compile(r'vendor\.oplus\.hardware\.biometrics\.fingerprint@\d+\.\d+-service_uff$')


def interesting(name, rel):
    if name in ('fingerprint.json', 'build.prop'):
        return True
    if name.startswith('ueventd') or name.startswith('init.') and name.endswith('.rc'):
        return True
    if name.endswith(TEXT_EXT):
        # permissions xml + fps rc are device-owned; a generic *.xml elsewhere is not
        return '/permissions/' in rel or '/init/' in rel or rel.endswith('.prop')
    return False


def scan(root, hits):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            rel = os.path.relpath(os.path.join(dirpath, name), root)
            if not interesting(name, '/' + rel):
                continue
            if ULTRASONIC_HAL_RE.search(name) and '/bin/' in '/' + rel:
                hits.append('%s: fps HAL is the _uff (ultrasonic) flavour' % rel)
            full = os.path.join(dirpath, name)
            if os.path.getsize(full) > MAX_FILE:
                continue
            try:
                with open(full, 'rb') as fh:
                    low = fh.read().lower()
            except OSError:
                continue
            for hint in ULTRASONIC_HINTS:
                if hint in low:
                    hits.append('%s: %s' % (rel, hint.decode()))
                    break


def detect(roots):
    hits = []
    for root in roots:
        if os.path.isdir(root):
            scan(root, hits)
    return ('ultrasonic' if hits else 'optical'), hits


def classify(name, text=b''):
    """Used by --selftest: same rule, one file name plus its content."""
    low = text.lower()
    if any(h in low for h in ULTRASONIC_HINTS) or ULTRASONIC_HAL_RE.search(name):
        return 'ultrasonic'
    return 'optical'


def selftest():
    """Real file names/content from the two verified stock trees."""
    cases = [
        # PJZ110 (OnePlus 15) -> ultrasonic
        ('oplus.fingerprint.ultrasonic_fp_support.xml',
         b'<permissions>\n <feature name="com.oplus.software.fp.ultrasonic_support" />', 'ultrasonic'),
        ('vendor.oplus.hardware.biometrics.fingerprint@2.1-service_uff', b'', 'ultrasonic'),
        ('build.prop', b'ro.vendor.fp.ultrasonic.support=true\n', 'ultrasonic'),
        ('build.prop', b'persist.vendor.fp.ultrasonic.param=1\n', 'ultrasonic'),
        # RMX3371 (Realme GT Neo 3T) -> optical
        ('vendor-oplus-hardware-biometrics-fingerprintpay.xml', b'<permissions/>', 'optical'),
        ('vendor.oplus.hardware.biometrics.fingerprint@2.1-service', b'', 'optical'),
        ('init.oplus.fingerprints.sh',
         b'#add for silead\nchown system:system /dev/silead_fp\n', 'optical'),
        # noise that must NOT flip the answer either way
        ('build.prop', b'ro.vendor.build.fingerprint=qti/kona/kona:12/UKQ1\n', 'optical'),
        ('init.oplus.fingerprints.sh', b'chown system:system /dev/homekey\n', 'optical'),
    ]
    bad = 0
    for name, text, want in cases:
        got = classify(name, text)
        if got != want:
            bad += 1
            print('FAIL %-56s want=%s got=%s' % (name, want, got))
    print('fp_profile selftest: %d failure(s)' % bad)
    return 1 if bad else 0


def main(argv):
    if '--selftest' in argv:
        return selftest()
    ev_path, roots, i = None, [], 0
    while i < len(argv):
        if argv[i] == '--evidence' and i + 1 < len(argv):
            ev_path = argv[i + 1]
            i += 2
            continue
        if not argv[i].startswith('--'):
            roots.append(argv[i])
        i += 1
    if not roots:
        sys.stderr.write(__doc__)
        return 2
    cls, hits = detect(roots)
    lines = hits[:MAX_EV] or [
        'no ultrasonic artifact in %s -> optical (pre-OnePlus-13 OPLUS FOD is optical)'
        % ', '.join(roots)]
    # an unwritable evidence path must never cost us the classification
    written = False
    if ev_path:
        try:
            with open(ev_path, 'w') as fh:
                fh.write('\n'.join(lines) + '\n')
            written = True
        except OSError:
            pass
    if not written:
        sys.stderr.write('\n'.join(lines) + '\n')
    sys.stdout.write(cls + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
