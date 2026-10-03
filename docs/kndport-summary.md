# KNDPort — HyperOS porter for OnePlus: working summary

Status of what is **finished and verified** in this repository, and the requests
that produced it. Work-in-progress is deliberately not listed here.

Repository: <https://github.com/Kanade1102/HyperOS_OnePlus> (fork of
`ncd03-nb/HyperOS_OnePlus`, kept as the `origin` remote; pushes go to the
`kanade` remote).

Branch: `main`.

---

## 1. What this is

An auto-porter that builds a HyperOS ROM for OnePlus phones by combining a
HyperOS donor ROM (HyperOS 2 / 3 / 4) with an OnePlus stock ROM:

| Partition | Source |
|-----------|--------|
| `vendor`, `odm` | **OnePlus stock ROM** (keeps the hardware stack OnePlus) |
| `system`, `system_ext`, `product` | **HyperOS donor** |
| `mi_ext` | **HyperOS donor** (folded into `system` / `product`, not packed separately) |
| `my_manifest`, `my_product` | **OnePlus stock ROM** (identity source) |

Output: a DEFLATE level-5 compressed zip containing `system.img`,
`system_ext.img`, `product.img`, `vendor.img`, `odm.img`. Local packaging, the
Actions packaging, and the downloadable ROM artifact use level 5.
This is medium compression, not a guaranteed 50% size reduction.

### Donor super unpacking

`port.sh` accepts a bare raw/sparse `super.img`, local split
`super.img.0` + numbered siblings, a ROM directory, or a ZIP/tar/tgz ROM.
`lib/rom_extract.py` identifies archives by content (not the link's suffix),
unpacks the entire ROM folder while preserving its paths, then scans recursively
for `super.img` / `super.img.0`, including `hyperos/super/super.img`. When none is
found, a nested `payload.bin` is used. Super takes priority when both are
present; nested loose partition images also work. Unsafe archive paths and
ambiguous multiple super images fail clearly.

- Drive ROM links use `lib/gdrive.py`'s confirmation flow instead of downloading
  an expiring confirmation URL verbatim. HTML/quota pages and incomplete
  downloads fail explicitly; existing cached outputs are preserved on failure.
- Run `37121244554` downloaded an HTML page instead of its donor ZIP. A later
  read-only check of that same donor file returned **Google Drive: Quota
  exceeded**. A valid mirror or quota reset is still required for that input.
- `python3 tests/test_gdrive.py`: confirmation routing, HTML/quota rejection,
  incomplete downloads and previous-output preservation **passed**.

- Extracts **`mi_ext`, `system`, `system_ext`, `product`** from the donor using
  `lib/super_extract.py`; `_a` / `_b` names become the existing unsuffixed
  image filenames. Optional donor `vendor` is retained separately only for
  OS2/OS3 account-file copying; stock vendor/odm remain the hardware base.
- Streams LP extents in bounded chunks, without `lpunpack`, `simg2img`, or a
  fully expanded temporary super image. Sparse RAW/FILL/DONT_CARE chunks and
  LP ZERO extents are supported; incomplete inputs fail instead of being padded.
- Unpacks these images through the existing EROFS flow. `mi_ext/product` and
  `mi_ext/system` merge into product/system; its build properties merge into
  both. Final output remains the five images listed above.
- Regression check: `python3 tests/test_super_extract.py` — **passed** with
  synthetic raw/sparse/split fixtures, full ZIP/tgz/tar.xz extraction (including
  misleading filename extensions), recursive super/payload selection, nested
  loose images, unsafe archive rejection, missing/truncated inputs, ambiguous
  super candidates, and generated OS3/OS4 shell syntax checks.
- Native `lpmake` sparse fixtures: all four extracted partitions matched their
  input bytes, including slot-B images with empty slot-A entries.
- Real HyperOS 4 donor super: `system` (933,691,392 bytes), `system_ext`
  (807,530,496 bytes), `product` (4,071,120,896 bytes), and `mi_ext`
  (168,148,992 bytes) extracted. All four SHA-256 hashes matched native AOSP
  `lpunpack` outputs; EROFS signatures verified.

No full ROM build or physical-device validation was performed for this change.

### Disk usage / stock components

Run `37126488656` started with about 32 GiB free, then retained stock ZIP,
unpacked payload, donor ZIP and donor super simultaneously. Super extraction
failed with `No space left on device`.

- Stock probe/build extract only `vendor`, `odm`, `my_manifest`, `my_product`;
  never stock `system`, `system_ext`, or `product`. Actions reuses the probe's
  component directory instead of dumping the stock archive again.
- After successful stock component extraction, generated stock downloads and
  payload caches are deleted. Tiny probe reports and component images remain.
  Local user-supplied original ROM files are not deleted.
- Stock OTA ZIPs use direct selective Rust extraction, avoiding a second full
  payload copy. Local fallback archive extraction filters stock component images.
- Stock processing completes before donor download. Donor archives are removed
  after unpacking; temporary super trees after selected component extraction;
  generated partition images after successful EROFS unpacking. Optional donor
  vendor remains until the account-file step finishes.
- Raw super zero-filled regions are written as filesystem holes instead of
  allocated zeros. Sparse-reader behavior and extracted bytes remain unchanged.
- CI frees additional unused SDK/container storage on its disposable runner.
- `python3 tests/test_disk_usage.py`: selective stock extraction, probe reuse,
  cache cleanup, sparse disk allocation and user-original preservation **passed**.
  No hosted full-build rerun was performed for this change.

### HyperOS 4 setup fix — MIUIFindDeviceCN

- After donor/mi_ext/RES overlays, replaces
  `product/priv-app/MIUIFindDeviceCN/MIUIFindDeviceCN.apk` from
  [the supplied Drive folder](https://drive.google.com/drive/folders/1q-KLP7JYF5kAxNzBfLjoPtr34GXtdJqo).
  Pinned file ID: `1mr5vCaqtqUHpM4Peu4wTMMdj8XZCuTGQ`.
- Removes obsolete APKs and the app's `oat` directory. APK mode `0644`, directory
  `0755`, root ownership and `system_file` labels pinned in EROFS metadata.
- Runs only for positively detected HyperOS 4 donors, independent of the
  manually selected flavor. OS3 on Android 15/16, OS2, unknown or conflicting
  donor OS evidence never downloads/replaces FindDevice. Android version alone
  does not imply HyperOS 4. Detection is logged before any donor overlays.
- Detected HyperOS 3 replaces `system_ext/priv-app/Provision` from RES,
  including Android 15/16 donors. HyperOS 4 and unknown versions keep donor
  Provision and its `oat` untouched, regardless of Android version.
- Download and APK integrity validation finish before the donor app changes;
  failed downloads/invalid APKs stop the build with the original app preserved.
- `python3 tests/test_finddevice.py`: replacement, cleanup, packed permissions,
  failure preservation and version guards **passed**. Real Drive download:
  **50,899,237 bytes**, manifest present, ZIP integrity valid. No boot test.

---

## 2. The thing that was asked for

### 2.1 Telegram bot front-end — `@KNDPort_bot`

> "add to the kndport bot"

Fully implemented and live.

- Bridge: `/home/Kanade/KNDPort/tg_bridge.py`
- Service: `kndport-bridge.service` (working dir `%h/KNDPort`, env mode `600`)
- The bridge is a **Telegram front-end only** — it does not build. It dispatches
  the GitHub Actions workflow and reports on it.

Command:

```text
/op <stock_ota_url> <donor_ota_url> [os3|os4]
```

- `stock_ota_url` — the OnePlus stock full OTA / fastboot zip for the device.
- `donor_ota_url` — the HyperOS ROM (HyperOS 2–4).
- `os3` / `os4` — optional flavor; defaults to `os4`.

Other commands: `/status`, `/log`, `/cancel`, `/help`.
Access is restricted by an allowlist.

### 2.2 No device argument

> "cause this port is for oneplus only not needed device option cause it will
> read in my_manifest and my_product partiton"

Implemented. The device is **detected**, never passed:

- The workflow builds identity from the stock ROM's `my_manifest` /
  `my_product` partitions (device name, LCD density, model).
- `scripts/actions_probe_stock.sh` probes the stock ROM and
  `devices/OnePlusAce3V/device.conf` matches on `match_models` /
  `match_devices`.
- A verified folder under `devices/` is preferred; otherwise an in-memory
  automatic profile is built from the stock model, codename, density, market
  name and FOD props, and the build continues.
- The parser in `/home/Kanade/KNDPort/test_parse.py` has **11 assertions
  passing**, and the device argument was removed from the parser, help text,
  workflow payload and tests.

### 2.3 Automatic optical / ultrasonic fingerprint selection

> "fix the ultrasonic one add ( the current one is for oneplus 13 only i need
> you to make it support other devices ) add logic that it will check the phone
> device properties to know that if the phone is ultrasonic or optical after
> that it will choose which one to add"

Implemented and tested. The old handling was OnePlus-13-only; it now classifies
any OPLUS device from stock vendor/ODM evidence.

- Detector: `lib/fp_profile.py` — prints exactly one word: `ultrasonic`,
  `optical` or `unknown`.
- **Ultrasonic** evidence: `odm/etc/permissions/oplus.fingerprint.ultrasonic_fp_support.xml`,
  the `com.oplus.software.fp.ultrasonic*` feature names, the
  `ro.vendor.fp.ultrasonic.*` / `persist.vendor.fp.ultrasonic.*` props, and the
  `vendor.oplus.hardware.biometrics.fingerprint@<x>.<y>-service_uff` HAL.
- **Absence** of that evidence means optical (OP11/12, Realme GT series,
  Ace 3V). Shared init strings — `fpc`, `silead`, `/dev/homekey` — are noise
  and are deliberately ignored.
- Ultrasonic evidence always wins: adding the ultrasonic path to an optical
  phone is the damaging direction.
- Selection then picks the context fix:
  - ultrasonic → `fixes/vendor.property_contexts_ultrasonic`
  - optical → `fixes/vendor_property_context_optical`
  - An explicit `property_contexts=` in a device profile overrides.
- Labels use `vendor_public_vendor_default_prop` — verified as declared,
  `object_r`-bound and **vendor-init settable**. `oppo_fingerprint_prop` was
  rejected because vendor init cannot set it.
- A detector failure applies **no** technology-specific fix (safe default), and
  an unwritable `--evidence` path no longer erases the classification.

Verification:

| Check | Result |
|-------|--------|
| RMX3371 (Realme GT Neo 3T) tree | `optical` |
| PJZ110 (OnePlus 15) ODM tree | `ultrasonic` |
| Integration harness | 11 pass, 0 fail |
| `lib/ctxcheck.py` on policy files | 0 problems (no dangling types, no duplicate property names) |
| `bash -n port.sh` | passes |

Harness: `/home/Kanade/.hermes/cache/scratch/test_ctx_e2e.sh` (covers ultrasonic,
optical, profile override, detector-unavailable, no-duplicate cases).

---

## 3. Devices

| Device | Codename | Status |
|--------|----------|--------|
| OnePlus 13 | `PJZ110` | Fully supported |
| OnePlus 15 | `PLK110` | Supported, untested |
| OnePlus Ace 3V | `PJF110` / `CPH2621` (`ossi`) | Testing |

Ace 3V specifics (verified against a real dump): optical FOD, `fod_solution=3`
(matching the Xiaomi 14 `houji`), non-LTPO panel with fixed 60/90/120 Hz modes,
density 560, and `camera_source=donor` because the generic replacement
MiuiCamera crashes on that camera HAL (`invalid buffer length 68`).

---

## 4. Fingerprint fixes carried in the port

- FOD geometry props, the enrolment gate (`vendor.fingerprint.cali=1`), the
  fingerprint permission xml labelled `vendor_configs_file`, and the SELinux
  property contexts, so system_server can read the props and the fingerprint HAL
  can set its own. Without these there is no way to enrol, or enrolment dies
  with `invalid cali data`.
- Validator `lib/ctxcheck.py` catches malformed property contexts, dangling
  SELinux types and missing `object_r` bindings before they reach the build.

---

## 5. Other fixes baked in

- **120 Hz** — vendor display props plus the product refresh-rate config and
  device-features flags.
- **Brightness curve / boot hang** — the bundled display config starts at the
  real panel minimum; starting below it makes the brightness spline blow up and
  the phone hang on the boot animation.
- **Status bar icon tint** — `debug.layered.strategy.phone=99`.
- **Per-device fixed-mode display policy** (`37c6b50`) and **force-ADB debug
  patch** (`84a7520`, `462e363`) for bootloop diagnostics.
- **Camera** — the ported MiuiCamera is replaced with a working build downloaded
  into `RES/` (too big for git). Per-device override supported.

Known-unfixed: face-unlock enrolment freeze (needs `Settings.apk` edits) and
slightly buggy fullscreen AOD.

---

## 6. OS3 / OS4 flavors

`PORT_FLAVOR` (default `os4`) selects the flow:

- **os4** — the established flow.
- **os3** — drops two OnePlus-13/OS4-specific fixes, takes the device name and
  LCD density from the stock `my_manifest` / `my_product` partitions, and
  overwrites the donor `vendor/etc/{group,passwd}` with the donor's own copies
  (OS2/OS3 AID tables). OS4/unknown preserves the stock account files.

Identity and flavor harness: **18/18 assertions passed**.
Donor account-copy harness: **16 assertions passed**.
OS3 contexts: **0 problems across 10 policy files**.

---

## 7. Progress notifications (Telegram) — one message, one writer

- The bridge creates the pending message.
- `scripts/notify.py` is the **sole live editor** of that message and also sends
  the final alert.
- The bridge resolves run IDs and serves `/status`, `/log`, `/cancel`.

Stages reported: `start → sync → download → unpack → build → pack → upload →
success`, plus `fail` / `cancelled`.

- Flavor-aware labels, stage counter and clock.
- Only steps with `conclusion == "success"` count toward the bar (a failed run
  previously showed a full bar because failed steps also report `completed`).
- Verified with a real API edit: `editMessageText → ok=True msg_id=56`.
- `Send start notification` is `if: always()` + `continue-on-error: true`.

Repository secrets `TELEGRAM_BOT_TOKEN` / channel config are set (values not
recorded here).

---

## 8. Google Drive upload

- Uploader: `scripts/upload_gdrive.py`, on by default in the workflow.
- OAuth uses the **TVs and Limited Input devices** client type with the
  `drive.file` scope. Desktop/Web clients failed with
  `invalid_client: Invalid client type.`; the broad `drive` scope failed with
  `invalid_scope`.
- Folder `403`/`404` falls back to uploading then moving the file.
- Verified end-to-end: run `37105450432` succeeded and the file reached the
  configured folder.
- Setup guide: `docs/drive-upload-setup.md`.
- A failed Drive upload leaves the GitHub artifact available.

Caveat: while the OAuth consent screen stays in **Testing**, refresh tokens can
expire after roughly seven days.

---

## 9. CI hardening

- Full stdout mirrored to a build log next to the build, so the artifact zip
  keeps its own record.
- Build artifacts and an optional full work-tree artifact (`keep_work`) for
  debugging.
- Packaging uses Python stdlib `zipfile` with DEFLATE level 5 locally and in
  Actions, so it no longer needs `zip(1)` or a runner-only fallback.
- `python3 tests/test_packaging.py`: local/OS3/OS4 ZIP compression and integrity
  checks pass without `zip(1)`; ROM artifact compression level checked.
- Stock-ROM probe diagnostics uploaded separately.
- `.gitignore` excludes generated build trees, outputs, local images (except
  `RES/**/*.img`), camera cache, generated `buildlocal_*.sh`, `CLAUDE.md`, and
  never commits credentials, tokens or generated output archives.

---

## 10. Commits (working)

| Commit | Subject |
|--------|---------|
| `93cad25` | feat(notify): make Telegram progress live and flavor-aware |
| `fb14556` | fix(gdrive): use drive.file scope for OAuth device-flow clients |
| `2d51bb3` | docs: manual Google Drive OAuth setup (device flow, phone-friendly) |
| `7b568e8` | feat: HyperOS 3 port flavor, stock identity source, CI logging |
| `63b86c1` | feat: automatic HyperOS device detection and Drive upload |
| `37c6b50` | ci: apply per-device fixed-mode display policy |
| `a7a82a7` | ace3v: mark panel non-LTPO |
| `2ae93aa` | ci: avoid nested ROM zip in Actions artifact |
| `95afe3e` | ci: honor per-device camera and FOD feature overrides |
| `51c5875` | ace3v: select optical FOD path and donor camera |
| `6bc43e5` | ci: improve OAuth Google Drive upload handling |
| `8e9c32f` | ci: harden Google Drive OAuth uploads |
| `644f3e0` | fix(ace3v): cover HyperOS minimum backlight in display map |
| `462e363` | ci: expose Force ADB debug mode in Actions |
| `84a7520` | ci: add force-ADB debug patch for bootloop diagnostics |

---

## 11. Verification performed

- Local OS4 build: `HyperOS-OnePlusAce3V-port.zip`, 9,832,817,286 bytes,
  `testzip: OK`.
- Local OS3 build: `HyperOS-OnePlusAce3V-port.zip`, 8,385,593,990 bytes,
  `testzip: None`.
- Hosted workflow observed running successfully through all 20 steps.
- Shell/Python syntax checks, parser assertions (11), flavor/identity harness
  (18/18), donor account harness (16), fingerprint harness (11/11), context
  validation (0 problems).
- Real Telegram progress message edit confirmed.

**No physical-device boot or hardware validation has been performed.**

---

## 12. Secrets

Never committed and never printed: `GOOGLE_OAUTH_CREDENTIALS_JSON`,
`GDRIVE_FOLDER_ID`, `TELEGRAM_BOT_TOKEN`, `PIXELDRAIN_API_KEY`, and everything
in `/home/Kanade/.config/kndport-bridge.env`. They live in GitHub repository
secrets and local mode-600 files only.
