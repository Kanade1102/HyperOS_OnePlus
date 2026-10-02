#!/usr/bin/env python3
"""Patch port.sh on the Actions runner with CI-only safety/auto-probe hooks.

The repository source stays readable while Actions can consume a generated
stock-ROM profile when no verified devices/<profile> matches.
"""
from pathlib import Path
import os
import sys

path = Path(sys.argv[1] if len(sys.argv) > 1 else "port.sh")
text = path.read_text("utf-8")
force_adb = os.environ.get("FORCE_ADB", "0").strip().lower() in {"1", "true", "yes", "on"}

# GNU cp refuses to write through a dangling destination symlink. RES overlays
# intentionally replace destination entries, so remove that entry first.
old_cp = '        cp -a "$part". "$WORK/$pname/"'
new_cp = '        cp -a --remove-destination "$part". "$WORK/$pname/"'
if old_cp in text:
    text = text.replace(old_cp, new_cp, 1)
elif new_cp not in text:
    raise SystemExit("could not locate RES overlay cp command")

# When auto-probe produced a device.conf, use it only in the existing fallback
# path (i.e. after verified profile matching already failed). This preserves all
# hand-tuned profiles while making unknown OnePlus devices data-driven.
needle = "configure_automatic_profile() {\n"
marker = "    # ACTIONS_AUTO_PROFILE_CONF\n"
if marker not in text:
    if needle not in text:
        raise SystemExit("could not locate configure_automatic_profile()")
    hook = r'''configure_automatic_profile() {
    # ACTIONS_AUTO_PROFILE_CONF
    if [ -n "${AUTO_PROFILE_CONF:-}" ] && [ -f "$AUTO_PROFILE_CONF" ]; then
        local line k v
        while IFS= read -r line; do
            case "$line" in ""|\#*) continue;; esac
            case "$line" in *=*) : ;; *) continue;; esac
            k="${line%%=*}"; v="${line#*=}"
            k="$(printf '%s' "$k" | tr -d '[:space:]')"
            v="$(printf '%s' "$v" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
            [ -n "$k" ] && eval "DEV_${k}=\$v"
        done < "$AUTO_PROFILE_CONF"
        DEVICE="Auto-$(safe_profile_component "${DEV_model:-${DEV_name:-OnePlus}}")"
        [ "$DEVICE" != "Auto-" ] || DEVICE="Auto-OnePlus"
        AUTO_PROFILE=1
        log "== using generated stock-ROM profile: $AUTO_PROFILE_CONF =="
        return 0
    fi
'''
    text = text.replace(needle, hook, 1)

# A device may keep the MiuiCamera that belongs to the selected donor instead
# of forcing the generic Google-Drive replacement.  This is useful when the
# replacement APK expects a different camera-vendor metadata layout (Ace 3V
# currently crashes CameraSetup with "invalid buffer length 68").
camera_marker = "# ACTIONS_DEVICE_CAMERA_SOURCE\n"
if camera_marker not in text:
    old_camera = r'''log "[12] removing product/priv-app/MiuiCamera (replaced from RES)"
rm -rf "$PRODUCT/priv-app/MiuiCamera"

# fetch MiuiCamera into RES if missing (too big for git)
CAM="$RES/product/priv-app/MiuiCamera/MiuiCamera.apk"
if [ ! -f "$CAM" ]; then
    log "[RES] MiuiCamera not present; downloading from Google Drive"
    mkdir -p "$RES/product/priv-app"
    run "$PY" "$HERE/lib/gdrive.py" "${DEV_camera_gdrive_id:-$DEFAULT_CAMERA_GDRIVE_ID}" "$RES/_MiuiCamera.zip"
    run unzip -o -q "$RES/_MiuiCamera.zip" -d "$RES/product/priv-app/"
    rm -f "$RES/_MiuiCamera.zip"
    [ -f "$CAM" ] || die "camera zip did not contain MiuiCamera/MiuiCamera.apk"
fi
'''
    new_camera = r'''# ACTIONS_DEVICE_CAMERA_SOURCE
CAMERA_SOURCE="${DEV_camera_source:-gdrive}"
case "$CAMERA_SOURCE" in
    donor)
        log "[12] keeping HyperOS donor MiuiCamera for $DEVICE"
        ;;
    gdrive|"")
        log "[12] removing product/priv-app/MiuiCamera (replaced from RES)"
        rm -rf "$PRODUCT/priv-app/MiuiCamera"

        # fetch MiuiCamera into RES if missing (too big for git)
        CAM="$RES/product/priv-app/MiuiCamera/MiuiCamera.apk"
        if [ ! -f "$CAM" ]; then
            log "[RES] MiuiCamera not present; downloading from Google Drive"
            mkdir -p "$RES/product/priv-app"
            run "$PY" "$HERE/lib/gdrive.py" "${DEV_camera_gdrive_id:-$DEFAULT_CAMERA_GDRIVE_ID}" "$RES/_MiuiCamera.zip"
            run unzip -o -q "$RES/_MiuiCamera.zip" -d "$RES/product/priv-app/"
            rm -f "$RES/_MiuiCamera.zip"
            [ -f "$CAM" ] || die "camera zip did not contain MiuiCamera/MiuiCamera.apk"
        fi
        ;;
    *)
        die "unsupported camera_source '$CAMERA_SOURCE' (expected donor or gdrive)"
        ;;
esac
'''
    if old_camera not in text:
        raise SystemExit("could not locate MiuiCamera replacement block")
    text = text.replace(old_camera, new_camera, 1)

# HyperOS 2/3 donors must adopt the donor vendor/etc/{group,passwd}.  The AID
# set has to match the donor system that ships the services which reference it;
# a HyperOS 4 donor keeps the stock OnePlus files.  Patching this in removes the
# block locally and re-inserts it here, so the repo's base script stays clean
# for OS4 and both local and CI builds run the same code.
donor_etc_marker = "# ACTIONS_DONOR_VENDOR_ETC_END\n"
donor_etc_begin = "# ACTIONS_DONOR_VENDOR_ETC_BEGIN\n"
donor_etc_block = r'''# [13] HyperOS 2/3 donors: take vendor/etc/{group,passwd} from the donor vendor
# (the port base vendor) so the AID set matches the donor system that ships the
# services referencing it. HyperOS 4 donors keep the stock OnePlus files, i.e.
# exactly the behavior from before this step existed.
# ACTIONS_DONOR_VENDOR_ETC_BEGIN
donor_os_major() {   # donor HyperOS major version (2, 3, 4) from donor props
    # ro.mi.os.version.code is the direct answer but is absent on real builds
    # (OS3.0.301 annibale ships none), which would silently skip this step.
    # ro.build.version.incremental encodes it as 16OS3.1.260824.../17OS4.0.26...,
    # where 16/17 is the Android API level and OS3/OS4 is the HyperOS major.
    # $HOS4_SRC is the donor argument, never the stock one.
    local f v inc
    for f in "$WORK/system/system/build.prop" "$WORK/product/etc/build.prop" \
             "$WORK/mi_ext/etc/build.prop"; do
        [ -f "$f" ] || continue
        v="$(grep -a -m1 -hE '^ro\.mi\.os\.version\.code=' "$f" 2>/dev/null \
             | grep -oE '[0-9]+' | head -n1)"
        [ -n "$v" ] || v="$(grep -a -m1 -hE '^ro\.(system\.)?build\.version\.incremental=' "$f" \
             2>/dev/null | grep -oE 'OS[0-9]+' | head -n1 | tr -d 'OS')"
        [ -n "$v" ] && { printf '%s\n' "$v"; return 0; }
    done
    # no props on disk yet: read the donor incremental out of the donor system
    # image. $HOS4_SRC is the donor argument and must never fall back to stock.
    inc="$HOS4_SRC"
    [ -d "$inc" ] && inc="$inc/system.img"
    [ -f "$inc" ] || return 1
    local tmp; tmp="$(mktemp -d)"
    "$EXTRACT" -i "$inc" -X system/build.prop -f -s -o "$tmp" >/dev/null 2>&1 || true
    v="$(grep -a -m1 -hE '^ro\.(system\.)?build\.version\.incremental=' \
         "$tmp/system/system/build.prop" 2>/dev/null | grep -oE 'OS[0-9]+' | head -n1)"
    rm -rf "$tmp"
    v="${v#OS}"
    [ -n "$v" ] && { printf '%s\n' "$v"; return 0; }
    return 1
}

donor_vendor_image() {   # echoes the DONOR vendor.img (never the stock one)
    local out="$DL/hyperos_img/vendor.img" src="$HOS4_SRC"
    [ -d "$src" ] && src="$src/vendor.img"
    [ -f "$src" ] && { printf '%s\n' "$src"; return 0; }
    [ -f "$out" ] && { printf '%s\n' "$out"; return 0; }
    ( dump_payload "$HOS4_SRC" "$DL/hyperos_img" hyperos vendor >/dev/null 2>&1 ) || return 1
    [ -f "$out" ] && printf '%s\n' "$out"
}

donor_vendor_file() {   # rel dest -> single-file extract from donor vendor image
    local rel="$1" dest="$2" tmp="$WORK/_donorvendor"
    rm -rf "$tmp"; mkdir -p "$tmp"
    "$EXTRACT" -i "$DVENDOR" -X "$rel" -f -s -o "$tmp" >/dev/null 2>&1 || true
    [ -f "$tmp/vendor/$rel" ] || { rm -rf "$tmp"; return 1; }
    mkdir -p "$(dirname "$dest")"
    cp "$tmp/vendor/$rel" "$dest"
    rm -rf "$tmp"
    return 0
}

OS_MAJOR="$(donor_os_major || true)"
case "${OS_MAJOR:-}" in
    2|3)
        log "[13] donor HyperOS $OS_MAJOR: vendor/etc/{group,passwd} from donor vendor"
        DVENDOR="$(donor_vendor_image || true)"
        if [ -z "${DVENDOR:-}" ] || [ ! -f "$DVENDOR" ]; then
            log "    WARNING: donor vendor.img unavailable; stock files kept"
        else
            log "    donor vendor image: $DVENDOR"
            for f in group passwd; do
                if donor_vendor_file "etc/$f" "$VENDOR/etc/$f"; then
                    log "    donor vendor/etc/$f -> stock vendor/etc/$f"
                else
                    log "    WARNING: donor vendor/etc/$f not found; stock kept"
                fi
            done
        fi
        printf 'HyperOS %s / OnePlus base\n' "$OS_MAJOR" > "$HERE/build_info/rom_version.txt"
        ;;
    *)
        log "[13] donor HyperOS ${OS_MAJOR:-unknown}: stock vendor/etc/{group,passwd} kept"
        [ -n "${OS_MAJOR:-}" ] && printf 'HyperOS %s / OnePlus base\n' "$OS_MAJOR" \
            > "$HERE/build_info/rom_version.txt"
        ;;
esac
# ACTIONS_DONOR_VENDOR_ETC_END

'''

if donor_etc_marker in text:
    start = text.index(donor_etc_begin)
    end = text.index(donor_etc_marker, start) + len(donor_etc_marker)
    text = text[:start] + text[end:]
anchor13 = "\n# RES overlay\n"
if anchor13 not in text:
    raise SystemExit("could not locate RES overlay anchor for the donor vendor/etc step")
text = text.replace(anchor13, "\n" + donor_etc_block + "# RES overlay\n", 1)

# Device-specific FeatureParser overrides.  Keep the large donor-derived XML
# readable in git while allowing verified scalar values to live in device.conf.
# In particular, Ace 3V originally used fod_solution=2 based on an unverified
# assumption.  Current Xiaomi optical-FOD profiles (e.g. houji) use solution 3.
feature_marker = "# ACTIONS_DEVICE_FEATURE_OVERRIDES\n"
if feature_marker not in text:
    anchor = 'prop_set "$VENDOR/build.prop" "persist.vendor.sys.fp.fod.location.X_Y" "${DEV_fod_location:-}"\n'
    if anchor not in text:
        raise SystemExit("could not locate FOD scalar override anchor")
    block = r'''# ACTIONS_DEVICE_FEATURE_OVERRIDES
if [ -n "${DEV_fod_solution:-}" ] && [ -n "$DEVNAME" ]; then
    FEATURE_FILE="$WORK/product/etc/device_features/$DEVNAME.xml"
    if [ -f "$FEATURE_FILE" ]; then
        if grep -q '<integer name="fod_solution">' "$FEATURE_FILE"; then
            sed -i -E "s#<integer name=\"fod_solution\">[^<]*</integer>#<integer name=\"fod_solution\">${DEV_fod_solution}</integer>#" "$FEATURE_FILE"
            log "    device_features: fod_solution=${DEV_fod_solution}"
        else
            sed -i "s#</features>#    <integer name=\"fod_solution\">${DEV_fod_solution}</integer>\n</features>#" "$FEATURE_FILE"
            log "    device_features: added fod_solution=${DEV_fod_solution}"
        fi
    fi
fi
'''
    text = text.replace(anchor, block + anchor, 1)

# fixes/vendor.build.prop originated with the LTPO OnePlus 13 profile.  Do not
# leave its 10/30Hz LTPO policy enabled on a fixed-mode panel such as Ace 3V;
# that causes the FOD session to bounce between 60 and 120 Hz while the finger
# is down. Device profiles can opt out with ltpo=false.
panel_marker = "# ACTIONS_DEVICE_PANEL_POLICY\n"
if panel_marker not in text:
    anchor = 'prop_set "$PROD_BP" "persist.miui.density_v2" "${DEV_density:-}"\n'
    if anchor not in text:
        raise SystemExit("could not locate density scalar override anchor")
    block = r'''# ACTIONS_DEVICE_PANEL_POLICY
if [ "${DEV_ltpo:-}" = "false" ]; then
    log "    panel policy: fixed-mode/non-LTPO (${DEV_refresh_rates:-120,90,60})"
    prop_set "$VENDOR/build.prop" "ro.vendor.mi_sf.ltpo.support" "false"
    prop_set "$VENDOR/build.prop" "ro.vendor.mi_sf.support_gradient_idleframerate" "false"
    prop_set "$VENDOR/build.prop" "ro.vendor.mi_sf.aod_mode_ddic_refresh_rate" "60"
    prop_set "$VENDOR/build.prop" "ro.vendor.display.primary_idle_refresh_rate" "60"
    prop_set "$VENDOR/build.prop" "ro.vendor.display.idle_default_fps" "60"
    prop_set "$VENDOR/build.prop" "ro.vendor.display.dynamic_refresh_rate" "${DEV_refresh_rates:-120,90,60}"
fi
'''
    text = text.replace(anchor, block + anchor, 1)

# Optional Actions-only debug mode.  This is intentionally injected after all
# device scalar overrides and before SELinux/fs-config synthesis so the new rc
# file receives normal system_file metadata when the images are repacked.
force_marker = "# ACTIONS_FORCE_ADB\n"
if force_adb and force_marker not in text:
    anchor = 'prop_set "$ODM/build.prop" "ro.product.odm.marketname" "${DEV_marketname:-}"\n'
    if anchor not in text:
        raise SystemExit("could not locate device override anchor for force-ADB patch")
    block = r'''

# ACTIONS_FORCE_ADB
log "[DEBUG] forcing ADB for early boot diagnostics"
PROP_DEFAULT="$SYS/etc/prop.default"
[ -f "$PROP_DEFAULT" ] || PROP_DEFAULT="$SYS/build.prop"
prop_set "$PROP_DEFAULT" "ro.debuggable" "1"
prop_set "$PROP_DEFAULT" "ro.secure" "0"
prop_set "$PROP_DEFAULT" "ro.adb.secure" "0"
prop_set "$SYS/build.prop" "persist.sys.usb.config" "adb"
prop_set "$PROD_BP" "persist.sys.usb.config" "adb"
prop_set "$VENDOR/build.prop" "persist.vendor.usb.config" "adb"
mkdir -p "$SYS/etc/init"
cat > "$SYS/etc/init/hyperos_force_adb.rc" <<'EOF'
# Generated by HyperOS_OnePlus GitHub Actions debug mode.
# Keep USB in ADB-only mode so a userspace boot hang can still be diagnosed.
on early-init
    setprop persist.sys.usb.config adb
    setprop persist.vendor.usb.config adb

on boot
    setprop persist.sys.usb.config adb
    setprop persist.vendor.usb.config adb
    setprop sys.usb.config adb
    start adbd

on post-fs-data
    setprop persist.sys.usb.config adb
    setprop persist.vendor.usb.config adb
    setprop sys.usb.config adb
    start adbd
EOF
'''
    text = text.replace(anchor, anchor + block, 1)

# ------------------------------------------------------- HyperOS 3 target flavor
# PORT_FLAVOR=os3 generates the HyperOS 3 build script.  Two OnePlus 13 / OS4
# specific fixes are dropped, and the stock my_manifest / my_product partitions
# become the authoritative source for the device name and LCD density.
myid_end = "# ACTIONS_STOCK_MY_IDENTITY_END\n"
stock_my_identity_step = r'''# ACTIONS_STOCK_MY_IDENTITY_BEGIN
# The stock OnePlus identity (device name + LCD density) lives only in the stock
# my_manifest / my_product partitions -- HyperOS donors ship no my_* partitions
# at all, so a devices/<profile>/device.conf value is a hand-typed copy of these
# and must not be treated as the source of truth.  Read the real thing.
stock_my_bp() {   # <image> <outdir> -> extracted build.prop path on stdout
    local img="$1" out="$2"
    [ -n "$img" ] || return 1
    [ -f "$img" ] || return 1
    rm -rf "$out"; mkdir -p "$out"
    "$EXTRACT" -i "$img" -X build.prop -f -s -o "$out" >/dev/null 2>&1 || true
    find "$out" -name build.prop -type f 2>/dev/null | head -n1
}
stock_my_img() {   # <part> -> sets IMG_<part>, dumping it from the stock if needed
    local part="$1"
    local cur=""
    local target="$DL/stock_img/$part.img"
    eval "cur=\"\${IMG_$part:-}\""
    if [ -n "$cur" ] && [ -f "$cur" ]; then return 0; fi
    if [ ! -f "$target" ]; then
        ( dump_payload "$STOCK_SRC" "$DL/stock_img" stock "$part" >/dev/null 2>&1 ) || true
    fi
    [ -f "$target" ] || return 1
    eval "IMG_$part=\"$target\""
    return 0
}
stock_my_identity() {   # sets DEV_name DEV_model DEV_density DEV_marketname
    local p m v
    stock_my_img my_product  || true
    stock_my_img my_manifest || true
    p="$(stock_my_bp "${IMG_my_product:-}"  "$WORK/_myid/product"  || true)"
    m="$(stock_my_bp "${IMG_my_manifest:-}" "$WORK/_myid/manifest" || true)"
    if [ -z "$p" ] && [ -z "$m" ]; then
        log "    stock my_manifest/my_product unavailable; profile values kept"
        return 0
    fi
    if [ -n "$p" ]; then
        v="$(grep -a -m1 -hE '^ro\.sf\.lcd_density=' "$p" | cut -d= -f2- | tr -d '[:space:]\r')"
        if [ -n "$v" ]; then DEV_density="$v"; log "    lcd_density: $v (stock my_product)"; fi
    fi
    if [ -n "$m" ]; then
        v="$(grep -a -m1 -hE '^ro\.product\.model=' "$m" | cut -d= -f2- | tr -d '[:space:]\r')"
        if [ -n "$v" ]; then DEV_model="$v"; log "    model: $v (stock my_manifest)"; fi
        v="$(grep -a -m1 -hE '^ro\.vendor\.oplus\.market\.enname=' "$m" | cut -d= -f2- | sed 's/[[:space:]]*$//')"
        if [ -z "$v" ]; then
            v="$(grep -a -m1 -hE '^ro\.product\.model=' "$m" | cut -d= -f2- | tr -d '[:space:]\r')"
        fi
        if [ -n "$v" ]; then DEV_name="$v"; log "    device name: $v (stock my_manifest)"; fi
        v="$(grep -a -m1 -hE '^ro\.vendor\.oplus\.market\.name=' "$m" | cut -d= -f2- | sed 's/[[:space:]]*$//')"
        if [ -n "$v" ]; then DEV_marketname="$v"; fi
    fi
    return 0
}
log "[MYID] stock my_manifest/my_product: device name + LCD density"
stock_my_identity
# ACTIONS_STOCK_MY_IDENTITY_END
'''

flavor = os.environ.get("PORT_FLAVOR", "os4").strip().lower()
if flavor == "os3":
    os4_only = [
        (
            '# step 6 vendor props live in fixes/vendor.build.prop, applied in [FIX] below\n'
            'log "[6] OP13 vendor props applied from fixes/vendor.build.prop (in [FIX])"\n',
            '# OS3: the fixes/vendor.build.prop vendor props are the OP13 panel block; not applied.\n'
            'log "[6] vendor props: fixes/vendor.build.prop not applied (see [FIX])"\n',
        ),
        (
            'log "[10] product/etc/build.prop: density 600 + status bar tint"\n'
            'apply_fix "$PROD_BP" "# $SIG" product.build.prop\n',
            'log "[10] product/etc/build.prop: density comes from stock my_product"\n'
            '# OS3: fixes/product.build.prop pins the OnePlus 13 density 600.  The stock\n'
            '# my_product ro.sf.lcd_density is authoritative; see [MYID] below.\n',
        ),
        (
            'log "[FIX] vendor build.prop + property_contexts fixes"\n'
            'apply_fix "$VENDOR/build.prop" "# OP13 vendor props + FOD ($SIG)" vendor.build.prop\n',
            'log "[FIX] vendor build.prop + property_contexts fixes"\n'
            '# OS3: fixes/vendor.build.prop is the OnePlus 13 LTPO panel block\n'
            '# (1440x3168, FOD 628,2200, 10/30Hz idle); not applicable to the\n'
            '# fixed-mode panel of this target.\n',
        ),
    ]
    for old, new in os4_only:
        if old not in text:
            raise SystemExit("could not locate the OS4-only fix block:\n" + old)
        text = text.replace(old, new, 1)

    if myid_end not in text:
        name_anchor = '[ -n "$NAME" ] || NAME="HyperOS-$DEVICE-port"\n'
        if name_anchor not in text:
            raise SystemExit("could not locate the NAME anchor for the stock my_* step")
        text = text.replace(name_anchor, stock_my_identity_step + name_anchor, 1)

    old_rom = """printf '%s\\n' "HyperOS 4 / OnePlus base" > "$HERE/build_info/rom_version.txt\""""
    new_rom = """printf '%s\\n' "HyperOS 3 / OnePlus base" > "$HERE/build_info/rom_version.txt\""""
    text = text.replace(old_rom, new_rom, 1)

# zip(1) is not installed on every build host (this one included), which made the
# final packaging step die with "zip: command not found" AFTER all images were
# packed.  Same semantics via python: store, junk paths.
old_zip = '( cd "$OUT" && zip -0 -X -j "$ZIP" "${IMGS[@]##*/}" >/dev/null )\n'
new_zip = (
    'if command -v zip >/dev/null 2>&1; then\n'
    '    ( cd "$OUT" && zip -0 -X -j "$ZIP" "${IMGS[@]##*/}" >/dev/null )\n'
    'else\n'
    '    log "  zip(1) not installed; storing the zip with python"\n'
    '    ( cd "$OUT" && "$PY" -c \'import sys,zipfile,os;'
    'z=zipfile.ZipFile(sys.argv[1],"w",zipfile.ZIP_STORED);'
    '[z.write(f,os.path.basename(f)) for f in sys.argv[2:]];z.close()\''
    ' "$ZIP" "${IMGS[@]##*/}" )\n'
    'fi\n'
)
if old_zip not in text:
    raise SystemExit("could not locate the final zip step")
text = text.replace(old_zip, new_zip, 1)

# --keep-work already exists, but a CI run needs the tree to survive the step so
# it can be uploaded as an artifact for debugging.
old_keep = '[ "$KEEP_WORK" -eq 1 ] || rm -rf "$DL"\n'
new_keep = (
    'if [ "$KEEP_WORK" -eq 1 ]; then\n'
    '    log "keeping the build tree (--keep-work): $WORK"\n'
    'else\n'
    '    rm -rf "$DL"\n'
    'fi\n'
)
if old_keep not in text:
    raise SystemExit("could not locate the --keep-work cleanup line")
text = text.replace(old_keep, new_keep, 1)

path.write_text(text, "utf-8")
print(f"patched {path}; force_adb={int(force_adb)}; flavor={flavor}")