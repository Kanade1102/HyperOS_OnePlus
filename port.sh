#!/usr/bin/env bash
# ==============================================================================
# HyperOS Port for Xiaomi (Xiaomi to Xiaomi Auto-Porter)
# ==============================================================================
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

WORKDIR="${HERE}/workspace"
OUTDIR="${HERE}/out"
TOOLS_DIR="${HERE}/bin"
export PATH="${TOOLS_DIR}:${HERE}/bin/Linux/x86_64:/usr/local/bin:${PATH}"

STOCK_URL="${STOCK_URL:-}"
DONOR_URL="${DONOR_URL:-}"
SUPER_SIZE="${SUPER_SIZE:-9126805504}"
SUPER_GROUP="${SUPER_GROUP:-qti_dynamic_partitions_a}"
FS_TYPE="${FS_TYPE:-erofs}"
UPLOAD_METHOD="${UPLOAD_METHOD:-gdrive}"
BUILD_TARGET="${BUILD_TARGET:-full}" # full hoặc dsu

while [ $# -gt 0 ]; do
    case "$1" in
        --stock) STOCK_URL="$2"; shift 2;;
        --donor|--hyperos) DONOR_URL="$2"; shift 2;;
        --super-size) SUPER_SIZE="$2"; shift 2;;
        --super-group) SUPER_GROUP="$2"; shift 2;;
        --fs-type) FS_TYPE="$2"; shift 2;;
        --upload) UPLOAD_METHOD="$2"; shift 2;;
        --target|--build-target) BUILD_TARGET="$2"; shift 2;;
        *) shift;;
    esac
done

mkdir -p "${WORKDIR}" "${OUTDIR}" "${TOOLS_DIR}" "${HERE}/build_info"

log() { echo -e "\n[$(date +'%Y-%m-%d %H:%M:%S')] [INFO] $*" >&2; }
warn() { echo -e "\n[$(date +'%Y-%m-%d %H:%M:%S')] [WARN] $*" >&2; }
error() { echo -e "\n[$(date +'%Y-%m-%d %H:%M:%S')] [ERROR] $*" >&2; exit 1; }

notify_stage() {
    local stage="$1"
    if [ -f "${HERE}/scripts/notify.py" ]; then
        python3 "${HERE}/scripts/notify.py" "${stage}" >&2 || true
    fi
}

[ -z "${STOCK_URL}" ] && error "Thiếu đường dẫn ROM Stock (--stock hoặc biến STOCK_URL)"
[ -z "${DONOR_URL}" ] && error "Thiếu đường dẫn ROM Donor HyperOS (--donor/--hyperos hoặc biến DONOR_URL)"

# ==============================================================================
# BƯỚC 1: TẢI ROM (DOWNLOAD)
# ==============================================================================
log "=== BƯỚC 1: TẢI ROM (STOCK & DONOR) ==="
notify_stage "download"
download_rom() {
    local url="$1"
    local dest="$2"

    if [ -f "${url}" ] || [ -d "${url}" ]; then
        log "Sử dụng nguồn cục bộ: ${url}"
        cp -a "${url}" "${dest}" 2>/dev/null || ln -sf "${url}" "${dest}" 2>/dev/null || true
        return 0
    fi

    log "Đang tải: ${url} -> $(basename "${dest}")"
    if command -v aria2c >/dev/null 2>&1; then
        aria2c -s 16 -x 16 -k 1M --file-allocation=none --check-certificate=false "${url}" -o "$(basename "${dest}")" -d "$(dirname "${dest}")" || \
        curl -k -L -C - -o "${dest}" "${url}"
    else
        curl -k -L -C - -o "${dest}" "${url}"
    fi
}

STOCK_FILE="${WORKDIR}/stock_rom.zip"
DONOR_FILE="${WORKDIR}/donor_rom.zip"

download_rom "${STOCK_URL}" "${STOCK_FILE}"
download_rom "${DONOR_URL}" "${DONOR_FILE}"

# ==============================================================================
# BƯỚC 2: GIẢI NÉN PHÂN VÙNG (EXTRACT IMAGES)
# ==============================================================================
log "=== BƯỚC 2: GIẢI NÉN PHÂN VÙNG (EXTRACT IMAGES) ==="

mkdir -p "${WORKDIR}/stock/extracted" "${WORKDIR}/donor/extracted" "${WORKDIR}/stock/firmware"

extract_rom_images() {
    local file="$1"
    local target_dir="$2"
    local is_stock="$3"

    mkdir -p "${target_dir}"

    if [ -d "${file}" ]; then
        log "Nguồn là thư mục, sao chép: ${file}"
        cp -r "${file}/"* "${target_dir}/" 2>/dev/null || true
        return 0
    fi

    local parts
    if [ "${is_stock}" == "true" ]; then
        parts="system_ext,product,vendor,vendor_dlkm,system_dlkm,mi_ext,odm,boot,vendor_boot,dtbo,vbmeta,vbmeta_system,vbmeta_vendor,cust,modem,xbl,xbl_config,uefisecapp,featenabler,hyp,tz,abl,dsp"
    else
        parts="system,system_ext,product"
    fi

    log "Trích xuất $(basename "${file}") (${parts})..."

    if command -v payload-dumper-go >/dev/null 2>&1; then
        # Lọc triệt để ANSI escape codes (\x1b[...]), carriage return (\r) và các ký tự ellipsis (…)
        payload-dumper-go -o "${target_dir}" -p "${parts}" "${file}" 2>&1 | \
            sed -r 's/\x1b\[[0-9;]*[a-zA-Z]//g' | tr '\r' '\n' | \
            grep -v -E '^([[:space:]]*|[.…]+[[:space:]]*)$' >&2 || true
    fi

    # Kiểm tra nếu chưa trích xuất được (ví dụ fastboot rom)
    local found=false
    if [ -f "${target_dir}/system.img" ] || [ -f "${target_dir}/vendor.img" ]; then
        found=true
    fi

    if [ "${found}" != "true" ]; then
        log "Trích xuất archive dự phòng bằng 7z..."
        local tmp_extract="${WORKDIR}/tmp_$(basename "${target_dir}")"
        mkdir -p "${tmp_extract}"
        7z x -y "${file}" -o"${tmp_extract}" >/dev/null 2>&1 || true

        local payload_file
        payload_file=$(find "${tmp_extract}" -name "payload.bin" | head -n 1)

        if [ -n "${payload_file}" ] && [ -f "${payload_file}" ]; then
            payload-dumper-go -o "${target_dir}" -p "${parts}" "${payload_file}" 2>&1 | \
                sed -r 's/\x1b\[[0-9;]*[a-zA-Z]//g' | tr '\r' '\n' | \
                grep -v -E '^([[:space:]]*|[.…]+[[:space:]]*)$' >&2 || true
        else
            find "${tmp_extract}" -type f -name "*.img" -exec mv {} "${target_dir}/" \; 2>/dev/null || true
        fi
        rm -rf "${tmp_extract}"
    fi
}

extract_rom_images "${DONOR_FILE}" "${WORKDIR}/donor/extracted" "false"
rm -f "${DONOR_FILE}" 2>/dev/null || true

extract_rom_images "${STOCK_FILE}" "${WORKDIR}/stock/extracted" "true"
rm -f "${STOCK_FILE}" 2>/dev/null || true

STOCK_EXT="${WORKDIR}/stock/extracted"
STOCK_FW="${WORKDIR}/stock/firmware"
for img in boot vendor_boot dtbo vbmeta vbmeta_system vbmeta_vendor cust modem xbl xbl_config uefisecapp featenabler hyp tz abl dsp; do
    if [ -f "${STOCK_EXT}/${img}.img" ]; then
        mv "${STOCK_EXT}/${img}.img" "${STOCK_FW}/"
    fi
done

# Kiểm tra phân vùng quan trọng
for part in system system_ext product; do
    [ -f "${WORKDIR}/donor/extracted/${part}.img" ] || error "Thiếu ${part}.img trong Donor!"
done
[ -f "${STOCK_EXT}/vendor.img" ] || error "Thiếu vendor.img trong Stock!"

# ==============================================================================
# BƯỚC 3: GIẢI NÉN IMAGE RA THƯ MỤC (UNPACK)
# ==============================================================================
log "=== BƯỚC 3: GIẢI NÉN IMAGE RA THƯ MỤC (UNPACK) ==="

unpack_img() {
    local img="$1"
    local out="$2"
    local part_name
    part_name="$(basename "${img}" .img)"
    local src_label
    src_label="$(basename "$(dirname "$(dirname "${out}")")")"

    if [ ! -f "${img}" ]; then
        warn "[-] Bỏ qua unpack ${part_name}: File ${img} không tồn tại!"
        return 0
    fi

    mkdir -p "${out}"
    log "unpacking ${part_name} partition"

    local status="failed"
    if command -v extract.erofs >/dev/null 2>&1; then
        if extract.erofs -i "${img}" -x -s -f -o "${out}" >/dev/null 2>&1; then
            status="extract.erofs"
        fi
    fi

    if [ "${status}" = "failed" ] && command -v fsck.erofs >/dev/null 2>&1; then
        if fsck.erofs --extract="${out}" "${img}" >/dev/null 2>&1; then
            status="fsck.erofs"
        fi
    fi

    if [ "${status}" = "failed" ]; then
        if 7z x -y "${img}" -o"${out}" >/dev/null 2>&1; then
            status="7z"
        fi
    fi

    local file_count
    file_count=$(find "${out}" -mindepth 1 2>/dev/null | wc -l)
    if [ "${file_count}" -eq 0 ]; then
        error "Failed to unpack ${part_name} partition (${img} -> ${out})"
    fi
}

log "--- [3.1] Unpack Stock Partitions ---"
UNPACKED_STOCK=()
unpack_img "${STOCK_EXT}/system_ext.img" "${WORKDIR}/stock/unpacked/system_ext" && UNPACKED_STOCK+=("system_ext")
unpack_img "${STOCK_EXT}/product.img" "${WORKDIR}/stock/unpacked/product" && UNPACKED_STOCK+=("product")
unpack_img "${STOCK_EXT}/vendor.img" "${WORKDIR}/stock/unpacked/vendor" && UNPACKED_STOCK+=("vendor")
log "--- [3.2] Unpack Donor Partitions ---"
UNPACKED_DONOR=()
unpack_img "${WORKDIR}/donor/extracted/system.img" "${WORKDIR}/donor/unpacked/system" && UNPACKED_DONOR+=("system")
unpack_img "${WORKDIR}/donor/extracted/system_ext.img" "${WORKDIR}/donor/unpacked/system_ext" && UNPACKED_DONOR+=("system_ext")
unpack_img "${WORKDIR}/donor/extracted/product.img" "${WORKDIR}/donor/unpacked/product" && UNPACKED_DONOR+=("product")

mkdir -p "${HERE}/build_info"
{
    echo "Stock: ${UNPACKED_STOCK[*]:-None}"
    echo "Donor: ${UNPACKED_DONOR[*]:-None}"
} > "${HERE}/build_info/unpacked_partitions.txt"

log "=========================================================="
log "[✓] Tổng hợp phân vùng đã unpack thành công:"
log "    • Stock: ${UNPACKED_STOCK[*]:-None}"
log "    • Donor: ${UNPACKED_DONOR[*]:-None}"
log "=========================================================="
notify_stage "unpack"

# ==============================================================================
# BƯỚC 4: CHỈNH SỬA & VÁ LỖI (MODIFY & PATCH)
# ==============================================================================
log "=== BƯỚC 4: CHỈNH SỬA & VÁ LỖI (MODIFY & PATCH) ==="

modify_and_patch() {

VNDK_RESULTS=()
VNDK_VERSIONS=()
VNDK_VERSION_NUM=99
FEATURES_COPIED=()
CAMERA_COPIED="None"
DISPLAY_COPIED=()
PERM_RESULT=()
HOS4_DONOR_DETECTED=false
HOS4_PATCHES_APPLIED=()

# Tự động phát hiện HyperOS 4 từ DONOR ROM (Android 17 / SDK 37 / OS4.x)
if [[ "${DONOR_URL}" =~ (OS4\.|OS4_|HyperOS4|hyperos4) ]]; then
    HOS4_DONOR_DETECTED=true
fi
DONOR_BUILD_PROPS=$(find "${WORKDIR}/donor/unpacked" -type f -name "build.prop" 2>/dev/null)
for bprop in ${DONOR_BUILD_PROPS}; do
    if grep -q -E "ro\.build\.version\.incremental=.*OS4\.|ro\.system\.build\.version\.sdk=37|ro\.build\.version\.sdk=37|ro\.system\.build\.version\.release=17|ro\.build\.version\.release=17" "${bprop}" 2>/dev/null; then
        HOS4_DONOR_DETECTED=true
        break
    fi
done
log "  [*] Nhận diện hệ điều hành Donor: HOS4_DONOR_DETECTED=${HOS4_DONOR_DETECTED}"
# 4.1 Copy VNDK APEX
log "--- [4.1] Xử lý đồng bộ toàn bộ VNDK APEX (Full Versions) ---"
STOCK_APEX=$(find "${WORKDIR}/stock/unpacked/system_ext" -type d -name "apex" 2>/dev/null | head -n 1)
[ -z "${STOCK_APEX}" ] && STOCK_APEX=$(find "${WORKDIR}/stock" -type d -name "apex" 2>/dev/null | head -n 1)

DONOR_APEX=$(find "${WORKDIR}/donor/unpacked/system_ext" -type d -name "apex" 2>/dev/null | head -n 1)
[ -z "${DONOR_APEX}" ] && DONOR_APEX="${WORKDIR}/donor/unpacked/system_ext/system_ext/apex"
[ ! -d "${DONOR_APEX}" ] && DONOR_APEX="${WORKDIR}/donor/unpacked/system_ext/apex"

if [ -n "${STOCK_APEX}" ] && [ -d "${STOCK_APEX}" ]; then
    mkdir -p "${DONOR_APEX}"
    local vndk_found=false
    for vndk_item in "${STOCK_APEX}"/com.android.vndk.v*; do
        if [ -e "${vndk_item}" ]; then
            vndk_found=true
            local vndk_name
            vndk_name=$(basename "${vndk_item}")
            log "  [+] Phát hiện VNDK APEX: ${vndk_name}"
            log "      -> Xóa bản cũ trong Donor (nếu có): ${DONOR_APEX}/${vndk_name}"
            rm -rf "${DONOR_APEX}/${vndk_name}"
            log "      -> Sao chép full: ${vndk_item} -> ${DONOR_APEX}/"
            cp -r -a "${vndk_item}" "${DONOR_APEX}/"
            log "  [✓] Hoàn tất đồng bộ: ${vndk_name}"
            VNDK_RESULTS+=("${vndk_name}")
            
            local vnum
            vnum=$(echo "${vndk_name}" | grep -o -E '[0-9]+' | head -n 1 || echo "")
            if [ -n "${vnum}" ]; then
                VNDK_VERSIONS+=("${vnum}")
                if [ "${vnum}" -lt "${VNDK_VERSION_NUM}" ]; then
                    VNDK_VERSION_NUM="${vnum}"
                fi
            fi
        fi
    done
    if [ "${vndk_found}" != "true" ]; then
        warn "  [!] Không tìm thấy bất kỳ gói com.android.vndk.v* nào trong ${STOCK_APEX}"
        VNDK_RESULTS+=("None")
    fi
else
    warn "  [!] Không tìm thấy thư mục Stock APEX tại ${STOCK_APEX}"
    VNDK_RESULTS+=("Missing_Stock_APEX")
fi

# Fallback nếu chưa nhận diện được VNDK version từ APEX
if [ "${VNDK_VERSION_NUM}" -eq 99 ]; then
    STOCK_VENDOR_PROP=$(find "${WORKDIR}/stock/unpacked/vendor" -type f -name "build.prop" 2>/dev/null | head -n 1)
    if [ -f "${STOCK_VENDOR_PROP}" ]; then
        local prop_vndk
        prop_vndk=$(grep -E "^ro\.vndk\.version=" "${STOCK_VENDOR_PROP}" | head -n 1 | cut -d'=' -f2 | tr -d '\r\n ' || echo "")
        if [ -n "${prop_vndk}" ] && [[ "${prop_vndk}" =~ ^[0-9]+$ ]]; then
            log "  [+] Bổ sung nhận diện VNDK version từ Stock vendor build.prop: v${prop_vndk}"
            VNDK_VERSIONS+=("${prop_vndk}")
            VNDK_VERSION_NUM="${prop_vndk}"
            VNDK_RESULTS+=("v${prop_vndk}_vendor_prop")
        fi
    fi
fi
# 4.2 Copy Device Features & Display Config
log "--- [4.2] Đồng bộ Device Features & Display Config ---"
STOCK_FEAT_DIR=$(find "${WORKDIR}/stock/unpacked/product" -type d -name "device_features" 2>/dev/null | head -n 1)
[ -z "${STOCK_FEAT_DIR}" ] && STOCK_FEAT_DIR=$(find "${WORKDIR}/stock" -type d -name "device_features" 2>/dev/null | head -n 1)

DONOR_FEAT_DIR=$(find "${WORKDIR}/donor/unpacked/product" -type d -name "device_features" 2>/dev/null | head -n 1)
if [ -z "${DONOR_FEAT_DIR}" ]; then
    DONOR_PROD_ETC=$(find "${WORKDIR}/donor/unpacked/product" -type d -name "etc" 2>/dev/null | head -n 1)
    [ -n "${DONOR_PROD_ETC}" ] && DONOR_FEAT_DIR="${DONOR_PROD_ETC}/device_features"
fi

if [ -n "${STOCK_FEAT_DIR}" ] && [ -d "${STOCK_FEAT_DIR}" ] && [ -n "${DONOR_FEAT_DIR}" ]; then
    log "  [+] Đồng bộ device_features (${STOCK_FEAT_DIR} -> ${DONOR_FEAT_DIR}):"
    log "      -> Xóa sạch toàn bộ device_features cũ của Donor..."
    rm -rf "${DONOR_FEAT_DIR}"
    mkdir -p "${DONOR_FEAT_DIR}"
    for feat in "${STOCK_FEAT_DIR}"/*; do
        if [ -e "${feat}" ]; then
            local fname
            fname=$(basename "${feat}")
            log "      -> Copy feature: ${fname}"
            cp -r -f "${feat}" "${DONOR_FEAT_DIR}/"
            FEATURES_COPIED+=("${fname}")
        fi
    done
    log "  [✓] Đã sao chép ${#FEATURES_COPIED[@]} file device_features sang ${DONOR_FEAT_DIR}/ (chỉ giữ của Stock)"
else
    warn "  [!] Không tìm thấy device_features (Stock: ${STOCK_FEAT_DIR}, Donor: ${DONOR_FEAT_DIR})"
fi

for dcfg in displayconfig display_config; do
    STOCK_DISP_DIR=$(find "${WORKDIR}/stock/unpacked/product" -type d -name "${dcfg}" 2>/dev/null | head -n 1)
    [ -z "${STOCK_DISP_DIR}" ] && STOCK_DISP_DIR=$(find "${WORKDIR}/stock" -type d -name "${dcfg}" 2>/dev/null | head -n 1)

    DONOR_DISP_DIR=$(find "${WORKDIR}/donor/unpacked/product" -type d -name "${dcfg}" 2>/dev/null | head -n 1)
    if [ -z "${DONOR_DISP_DIR}" ]; then
        DONOR_PROD_ETC=$(find "${WORKDIR}/donor/unpacked/product" -type d -name "etc" 2>/dev/null | head -n 1)
        [ -n "${DONOR_PROD_ETC}" ] && DONOR_DISP_DIR="${DONOR_PROD_ETC}/${dcfg}"
    fi

    if [ -n "${STOCK_DISP_DIR}" ] && [ -d "${STOCK_DISP_DIR}" ] && [ -n "${DONOR_DISP_DIR}" ]; then
        log "  [+] Đồng bộ ${dcfg} (${STOCK_DISP_DIR} -> ${DONOR_DISP_DIR}):"
        log "      -> Xóa sạch toàn bộ ${dcfg} cũ của Donor..."
        rm -rf "${DONOR_DISP_DIR}"
        mkdir -p "${DONOR_DISP_DIR}"
        for cfg in "${STOCK_DISP_DIR}"/*; do
            if [ -e "${cfg}" ]; then
                local cname
                cname=$(basename "${cfg}")
                log "      -> Copy config: ${cname}"
                cp -r -f "${cfg}" "${DONOR_DISP_DIR}/"
                DISPLAY_COPIED+=("${cname}")
            fi
        done
        log "  [✓] Đã sao chép display config sang ${DONOR_DISP_DIR}/ (chỉ giữ của Stock)"
    fi
done

# 4.3 Đồng bộ Camera từ Stock sang Donor (MiuiCamera / Camera)
log "--- [4.3] Đồng bộ Camera từ Stock sang Donor ---"
STOCK_CAM_DIR=$(find "${WORKDIR}/stock/unpacked" -type d \( -name "MiuiCamera" -o -name "Camera" \) 2>/dev/null | head -n 1)
if [ -n "${STOCK_CAM_DIR}" ] && [ -d "${STOCK_CAM_DIR}" ]; then
    local cam_name
    cam_name=$(basename "${STOCK_CAM_DIR}")
    DONOR_CAM_DIR=$(find "${WORKDIR}/donor/unpacked" -type d -name "${cam_name}" 2>/dev/null | head -n 1)
    if [ -z "${DONOR_CAM_DIR}" ]; then
        DONOR_PRIV_APP=$(find "${WORKDIR}/donor/unpacked/product" -type d -name "priv-app" 2>/dev/null | head -n 1)
        [ -z "${DONOR_PRIV_APP}" ] && DONOR_PRIV_APP=$(find "${WORKDIR}/donor/unpacked/system" -type d -name "priv-app" 2>/dev/null | head -n 1)
        [ -n "${DONOR_PRIV_APP}" ] && DONOR_CAM_DIR="${DONOR_PRIV_APP}/${cam_name}"
    fi
    if [ -n "${DONOR_CAM_DIR}" ]; then
        log "  [+] Đồng bộ Camera (${STOCK_CAM_DIR} -> ${DONOR_CAM_DIR})..."
        rm -rf "${DONOR_CAM_DIR}"
        mkdir -p "${DONOR_CAM_DIR}"
        cp -r -a "${STOCK_CAM_DIR}/"* "${DONOR_CAM_DIR}/" 2>/dev/null || true
        log "  [✓] Hoàn tất đồng bộ Camera từ Stock: ${cam_name}"
        CAMERA_COPIED="${cam_name}"
    else
        warn "  [!] Không xác định được thư mục đích cho Camera trong Donor!"
    fi
else
    warn "  [!] Không tìm thấy thư mục Camera/MiuiCamera trong Stock!"
fi

# 4.4 Áp dụng Patch MIO-KITCHEN (Chỉ áp dụng khi DONOR là HyperOS 4 VÀ VNDK <= 32)
log "--- [4.4] Kiểm tra điều kiện áp dụng Patch MIO-KITCHEN (Donor HyperOS 4 + VNDK <= 32) ---"
log "    • Donor HyperOS 4: ${HOS4_DONOR_DETECTED}"
log "    • VNDK Version phát hiện: ${VNDK_VERSION_NUM} (Yêu cầu: <= 32)"

if [ "${HOS4_DONOR_DETECTED}" = "true" ] && [ "${VNDK_VERSION_NUM}" -le 32 ]; then
    log "  [>>>] Thỏa mãn điều kiện (Donor là HyperOS 4 & VNDK <= 32)! Bắt đầu áp dụng MIO-KITCHEN Patchset cho framework và vendor..."

    # 4.3.1 Cập nhật system_ext VINTF manifest khai báo đầy đủ các version VNDK để tránh mismatch FCM
    DONOR_SYS_EXT_VINTF=$(find "${WORKDIR}/donor/unpacked/system_ext" -type f -path "*/etc/vintf/manifest.xml" 2>/dev/null | head -n 1)
    if [ -f "${DONOR_SYS_EXT_VINTF}" ]; then
        for ver in "${VNDK_VERSIONS[@]}"; do
            if [ "${ver}" -le 32 ]; then
                if ! grep -q "<version>${ver}</version>" "${DONOR_SYS_EXT_VINTF}"; then
                    log "  [+] Bổ sung <vendor-ndk><version>${ver}</version></vendor-ndk> vào ${DONOR_SYS_EXT_VINTF}..."
                    sed -i "/<\/manifest>/i \    <vendor-ndk>\n        <version>${ver}<\/version>\n    <\/vendor-ndk>" "${DONOR_SYS_EXT_VINTF}"
                    HOS4_PATCHES_APPLIED+=("VINTF_VNDK_${ver}")
                fi
            fi
        done
    fi

    # 4.4.2 Force init set permissive (write /sys/fs/selinux/enforce 0)
    log "  [+] Cấu hình force init set permissive..."
    local init_rc_found=false
    while IFS= read -r rc_file; do
        if [ -n "${rc_file}" ] && [ -f "${rc_file}" ]; then
            if ! grep -q "write /sys/fs/selinux/enforce 0" "${rc_file}"; then
                log "  [+] Thêm lệnh force permissive vào ${rc_file}..."
                cat << 'EOF' >> "${rc_file}"

on early-init
    write /sys/fs/selinux/enforce 0

on init
    write /sys/fs/selinux/enforce 0

on post-fs
    write /sys/fs/selinux/enforce 0
EOF
                init_rc_found=true
            fi
        fi
    done < <(find "${WORKDIR}/donor/unpacked/system" -type f \( -path "*/etc/init/hw/init.rc" -o -name "init.rc" \) 2>/dev/null)

    DONOR_SYS_ETC_INIT=$(find "${WORKDIR}/donor/unpacked/system" -type d -path "*/etc/init" ! -path "*/hw*" 2>/dev/null | head -n 1)
    if [ -n "${DONOR_SYS_ETC_INIT}" ] && [ -d "${DONOR_SYS_ETC_INIT}" ]; then
        log "  [+] Tạo ${DONOR_SYS_ETC_INIT}/permissive.rc..."
        cat << 'EOF' > "${DONOR_SYS_ETC_INIT}/permissive.rc"
on early-init
    write /sys/fs/selinux/enforce 0

on init
    write /sys/fs/selinux/enforce 0

on post-fs
    write /sys/fs/selinux/enforce 0
EOF
        init_rc_found=true
    fi

    if [ "${init_rc_found}" = "true" ]; then
        log "  [✓] Đã kích hoạt lệnh force init set permissive."
        HOS4_PATCHES_APPLIED+=("INIT_FORCE_PERMISSIVE")
    fi
    # 4.3.3 Áp dụng Vendor Fixes từ vendor_changes_report (MIO-KITCHEN)
    STOCK_VENDOR_DIR="${WORKDIR}/stock/unpacked/vendor"
    if [ -d "${STOCK_VENDOR_DIR}" ]; then
        log "  [+] Donor là HyperOS 4 -> Áp dụng Vendor Fixes từ MIO-KITCHEN (vendor_changes_report)..."
        # 1. Bật ClearKey CAS HAL service
        local cas_rc="${STOCK_VENDOR_DIR}/etc/init/android.hardware.cas@1.2-service.rc"
        if [ -f "${cas_rc}" ]; then
            sed -i 's/^#[[:space:]]*service vendor\.cas/service vendor.cas/' "${cas_rc}"
            HOS4_PATCHES_APPLIED+=("VENDOR_CAS_RC")
        fi

        # 2. Bật OMX Codec service
        local omx_rc="${STOCK_VENDOR_DIR}/etc/init/android.hardware.media.omx@1.0-service.rc"
        if [ -f "${omx_rc}" ]; then
            sed -i 's/^#[[:space:]]*service vendor\.media\.omx/service vendor.media.omx/' "${omx_rc}"
            HOS4_PATCHES_APPLIED+=("VENDOR_OMX_RC")
        fi

        # 3. Bật Dolby Codec2 media service
        local dolby_rc="${STOCK_VENDOR_DIR}/etc/init/vendor.dolby.media.c2@1.0-service.rc"
        if [ -f "${dolby_rc}" ]; then
            sed -i 's/^#[[:space:]]*service dolbycodec2/service dolbycodec2/' "${dolby_rc}"
            HOS4_PATCHES_APPLIED+=("VENDOR_DOLBY_RC")
        fi

        # 4. Bật Virtual SIM service
        local vsim_rc="${STOCK_VENDOR_DIR}/etc/init/vendor.xiaomi.hardware.vsimapp@1.0-service.rc"
        if [ -f "${vsim_rc}" ]; then
            sed -i 's/^#[[:space:]]*service vendor\.vsimservice/service vendor.vsimservice/' "${vsim_rc}"
            HOS4_PATCHES_APPLIED+=("VENDOR_VSIM_RC")
        fi


        # 6. Tắt speculative fence trong display HAL để chống giật lag UI
        local disp_sh="${STOCK_VENDOR_DIR}/bin/init.qti.display_boot.sh"
        if [ -f "${disp_sh}" ]; then
            sed -i 's/setprop vendor\.display\.enable_spec_fence 1/setprop vendor.display.enable_spec_fence 0/g' "${disp_sh}"
            HOS4_PATCHES_APPLIED+=("VENDOR_SPEC_FENCE_0")
        fi

        # 7. Un-comment mi_ext overlay mounts trong fstab
        local fstab=$(find "${STOCK_VENDOR_DIR}/etc" -name "fstab.qcom" 2>/dev/null | head -n 1)
        if [ -f "${fstab}" ]; then
            sed -i '/overlay.*mi_ext/s/^#[[:space:]]*//' "${fstab}"
            HOS4_PATCHES_APPLIED+=("FSTAB_MI_EXT_UNCOMMENT")
        fi

        # 8. Thêm Consumer IR hardware support
        local perm_dir="${STOCK_VENDOR_DIR}/etc/permissions"
        if [ -d "${perm_dir}" ] && [ ! -f "${perm_dir}/android.hardware.consumerir.xml" ]; then
            cat << 'EOF' > "${perm_dir}/android.hardware.consumerir.xml"
<permissions>
    <feature name="android.hardware.consumerir" />
</permissions>
EOF
            HOS4_PATCHES_APPLIED+=("VENDOR_CONSUMER_IR")
        fi

        # 9. Force init set permissive in vendor init rc scripts
        local vendor_init_dir="${STOCK_VENDOR_DIR}/etc/init"
        if [ -d "${vendor_init_dir}" ]; then
            log "  [+] Thêm permissive.rc vào vendor/etc/init/..."
            cat << 'EOF' > "${vendor_init_dir}/permissive.rc"
on early-init
    write /sys/fs/selinux/enforce 0

on init
    write /sys/fs/selinux/enforce 0

on post-fs
    write /sys/fs/selinux/enforce 0
EOF
            HOS4_PATCHES_APPLIED+=("VENDOR_FORCE_PERMISSIVE")
        fi
        log "  [✓] Hoàn tất áp dụng các bản vá Vendor."
    fi
else
    log "  [i] Bỏ qua MIO-KITCHEN Patchset (Không thỏa mãn: yêu cầu Donor phải là HyperOS 4 và VNDK <= 32)."
fi

# 4.5 Cập nhật phân quyền
log "--- [4.5] Cập nhật phân quyền file hệ thống (Permissions Fix) ---"
for part in system system_ext product; do
    target_dir="${WORKDIR}/donor/unpacked/${part}"
    if [ -d "${target_dir}" ]; then
        log "  [+] Cập nhật quyền cho phân vùng ${part}:"
        log "      - Đặt quyền thư mục (chmod 755)..."
        find "${target_dir}" -type d -exec chmod 755 {} + 2>/dev/null || true
        log "      - Đặt quyền tệp tin (chmod 644)..."
        find "${target_dir}" -type f -exec chmod 644 {} + 2>/dev/null || true
        if [ -d "${target_dir}/bin" ]; then
            log "      - Cấp quyền thực thi thư mục bin (chmod 755)..."
            chmod -R 755 "${target_dir}/bin" 2>/dev/null || true
        fi
        log "  [✓] Hoàn tất phân quyền cho ${part}."
        PERM_RESULT+=("${part}")
    else
        warn "  [!] Phân vùng ${part} không tồn tại tại ${target_dir}!"
    fi
done

mkdir -p "${HERE}/build_info"
{
    echo "VNDK: ${VNDK_RESULTS[*]:-None} (v${VNDK_VERSIONS[*]:-None})"
    echo "HOS4 Patches: ${HOS4_PATCHES_APPLIED[*]:-None}"
    echo "Camera: ${CAMERA_COPIED}"
    echo "Features: ${FEATURES_COPIED[*]:-None}"
    echo "Display: ${DISPLAY_COPIED[*]:-None}"
    echo "Permissions: ${PERM_RESULT[*]:-None} (755/644)"
} > "${HERE}/build_info/patch_status.txt"

log "=========================================================="
log "[✓] Tổng kết trạng thái chỉnh sửa ROM (Patch Summary):"
log "    • VNDK APEX: ${VNDK_RESULTS[*]:-None} (v${VNDK_VERSIONS[*]:-None})"
log "    • HOS4 Patches: ${HOS4_PATCHES_APPLIED[*]:-None}"
log "    • Camera: ${CAMERA_COPIED}"
log "    • Device Features: ${FEATURES_COPIED[*]:-None}"
log "    • Display Config: ${DISPLAY_COPIED[*]:-None}"
log "    • Permissions Fix: ${PERM_RESULT[*]:-None} (755/644)"
log "=========================================================="
    notify_stage "build"
}
modify_and_patch
# ==============================================================================
# BƯỚC 5: ĐÓNG GÓI LẠI PHÂN VÙNG (REPACK PARTITIONS)
# ==============================================================================
log "=== BƯỚC 5: ĐÓNG GÓI LẠI PHÂN VÙNG (${FS_TYPE}) ==="
notify_stage "pack"
mkdir -p "${WORKDIR}/repacked"

repack_partition() {
    local part="$1"
    local src_dir="${WORKDIR}/donor/unpacked/${part}"
    local out_img="${WORKDIR}/repacked/${part}.img"

    [ -d "${src_dir}" ] || error "Thư mục ${src_dir} không tồn tại để đóng gói ${part}!"

    log "Đóng gói ${part}.img..."
    if [ "${FS_TYPE}" == "erofs" ]; then
        mkfs.erofs --quiet -zlz4hc,0 -T 1230768000 "--mount-point=/${part}" "${out_img}" "${src_dir}" 2>/dev/null || \
        mkfs.erofs --quiet -zlz4hc,0 -T 1230768000 "${out_img}" "${src_dir}" 2>/dev/null || \
        mkfs.erofs -zlz4hc,0 -T 1230768000 "--mount-point=/${part}" "${out_img}" "${src_dir}"
    else
        local dir_size
        dir_size=$(du -sb "${src_dir}" | cut -f1)
        local img_size=$(( dir_size + 64 * 1024 * 1024 ))
        truncate -s "${img_size}" "${out_img}"
        mke2fs -O ^has_journal -m 0 -F -t ext4 "${out_img}" >/dev/null 2>&1
        e2cp -a "${src_dir}/." "${out_img}:/" >/dev/null 2>&1 || true
    fi
}

repack_partition "system"
repack_partition "system_ext"
repack_partition "product"

# Nếu Donor là HyperOS 4 và có vá Vendor, repack lại vendor.img
if [ "${HOS4_DONOR_DETECTED}" = "true" ] && [ "${VNDK_VERSION_NUM}" -le 32 ] && [ -d "${WORKDIR}/stock/unpacked/vendor" ]; then
    log "Đóng gói lại vendor.img sau khi vá (Donor HyperOS 4)..."
    if [ "${FS_TYPE}" == "erofs" ]; then
        mkfs.erofs --quiet -zlz4hc,0 -T 1230768000 "--mount-point=/vendor" "${WORKDIR}/repacked/vendor.img" "${WORKDIR}/stock/unpacked/vendor" 2>/dev/null || \
        mkfs.erofs --quiet -zlz4hc,0 -T 1230768000 "${WORKDIR}/repacked/vendor.img" "${WORKDIR}/stock/unpacked/vendor" 2>/dev/null || \
        mkfs.erofs -zlz4hc,0 -T 1230768000 "--mount-point=/vendor" "${WORKDIR}/repacked/vendor.img" "${WORKDIR}/stock/unpacked/vendor"
    else
        local dir_size
        dir_size=$(du -sb "${WORKDIR}/stock/unpacked/vendor" | cut -f1)
        local img_size=$(( dir_size + 64 * 1024 * 1024 ))
        truncate -s "${img_size}" "${WORKDIR}/repacked/vendor.img"
        mke2fs -O ^has_journal -m 0 -F -t ext4 "${WORKDIR}/repacked/vendor.img" >/dev/null 2>&1
        e2cp -a "${WORKDIR}/stock/unpacked/vendor/." "${WORKDIR}/repacked/vendor.img}:/" >/dev/null 2>&1 || true
    fi
    # Dùng vendor.img vừa repack thay cho stock vendor gốc
    mv -f "${WORKDIR}/repacked/vendor.img" "${STOCK_EXT}/vendor.img"
fi

# Dọn dẹp thư mục unpack để tiết kiệm dung lượng
rm -rf "${WORKDIR}/donor/unpacked" "${WORKDIR}/stock/unpacked" 2>/dev/null || true
# ==============================================================================
# BƯỚC 6: ĐÓNG GÓI HÌNH ẢNH (REPACK SUPER HOẶC XUẤT PHÂN VÙNG DSU)
# ==============================================================================
PKG_DIR="${WORKDIR}/package"
mkdir -p "${PKG_DIR}"

if [ "${BUILD_TARGET}" = "dsu" ]; then
    log "=== BƯỚC 6: CHẾ ĐỘ DSU ROM (BỎ QUA REPACK SUPER) ==="
    log "Thu thập 5 phân vùng .img độc lập: system, system_ext, product (donor) + vendor, odm (stock)..."

    mv "${WORKDIR}/repacked/system.img" "${PKG_DIR}/system.img"
    mv "${WORKDIR}/repacked/system_ext.img" "${PKG_DIR}/system_ext.img"
    mv "${WORKDIR}/repacked/product.img" "${PKG_DIR}/product.img"
    cp "${STOCK_EXT}/vendor.img" "${PKG_DIR}/vendor.img"
    if [ -f "${STOCK_EXT}/odm.img" ]; then
        cp "${STOCK_EXT}/odm.img" "${PKG_DIR}/odm.img"
    else
        warn "Không tìm thấy odm.img trong Stock!"
    fi

    rm -rf "${WORKDIR}/repacked" 2>/dev/null || true
else
    log "=== BƯỚC 6: ĐÓNG GÓI SUPER IMAGE (LPMAKE) CHO FULL ROM ==="

    PART_ARGS=()
    LP_GROUP_SIZE=0

    add_partition_to_super() {
        local name="$1"
        local path="$2"

        if [ -f "${path}" ]; then
            local psize
            psize=$(stat -c%s "${path}")
            PART_ARGS+=(--partition "${name}:none:${psize}:${SUPER_GROUP}")
            PART_ARGS+=(--image "${name}=${path}")
            LP_GROUP_SIZE=$(( LP_GROUP_SIZE + psize ))
            log "Thêm vào super: ${name} (${psize} bytes)"
        else
            warn "Không tìm thấy file ${path}, bỏ qua ${name}."
        fi
    }

    add_partition_to_super "system" "${WORKDIR}/repacked/system.img"
    add_partition_to_super "system_ext" "${WORKDIR}/repacked/system_ext.img"
    add_partition_to_super "product" "${WORKDIR}/repacked/product.img"
    add_partition_to_super "vendor" "${STOCK_EXT}/vendor.img"
    add_partition_to_super "vendor_dlkm" "${STOCK_EXT}/vendor_dlkm.img"
    add_partition_to_super "system_dlkm" "${STOCK_EXT}/system_dlkm.img"
    add_partition_to_super "mi_ext" "${STOCK_EXT}/mi_ext.img"
    add_partition_to_super "odm" "${STOCK_EXT}/odm.img"

    if [ "${SUPER_SIZE}" -lt "${LP_GROUP_SIZE}" ]; then
        SUPER_SIZE=$(( LP_GROUP_SIZE + 64 * 1024 * 1024 ))
        log "Tự động tăng SUPER_SIZE: ${SUPER_SIZE} bytes"
    fi
    SUPER_IMG="${WORKDIR}/super.img"
    LPMAKE_BIN="$(command -v lpmake || echo "${HERE}/bin/Linux/x86_64/lpmake")"
    [ -x "${LPMAKE_BIN}" ] || chmod +x "${LPMAKE_BIN}" 2>/dev/null || true
    log "Sử dụng lpmake: ${LPMAKE_BIN}"
    "${LPMAKE_BIN}" \
        --metadata-size 65536 \
        --super-name super \
        --metadata-slots 2 \
        --device "super:${SUPER_SIZE}" \
        --group "${SUPER_GROUP}:${LP_GROUP_SIZE}" \
        "${PART_ARGS[@]}" \
        --sparse \
        --output "${SUPER_IMG}"
    log "Nén super.img bằng zstandard..."
    zstd --rm -12 "${SUPER_IMG}" -o "${WORKDIR}/super.zst"

    rm -rf "${WORKDIR}/repacked" 2>/dev/null || true

    mkdir -p "${PKG_DIR}/images"
    mv "${WORKDIR}/super.zst" "${PKG_DIR}/images/"
    if [ -d "${STOCK_FW}" ]; then
        cp -r "${STOCK_FW}/"* "${PKG_DIR}/images/" 2>/dev/null || true
    fi

    cat << 'EOF' > "${PKG_DIR}/flash_all.sh"
#!/usr/bin/env bash
set -e
echo "=========================================="
echo "   Flashing Ported HyperOS for Xiaomi     "
echo "=========================================="
[ -f images/boot.img ] && fastboot flash boot images/boot.img || true
[ -f images/vendor_boot.img ] && fastboot flash vendor_boot images/vendor_boot.img || true
[ -f images/dtbo.img ] && fastboot flash dtbo images/dtbo.img || true
[ -f images/vbmeta.img ] && fastboot flash vbmeta images/vbmeta.img --disable-verity --disable-verification || true
[ -f images/vbmeta_system.img ] && fastboot flash vbmeta_system images/vbmeta_system.img || true
[ -f images/vbmeta_vendor.img ] && fastboot flash vbmeta_vendor images/vbmeta_vendor.img || true
[ -f images/cust.img ] && fastboot flash cust images/cust.img || true
[ -f images/modem.img ] && fastboot flash modem images/modem.img || true

echo "Chuyển sang fastbootd..."
fastboot reboot fastboot
sleep 3

if [ -f images/super.zst ]; then
    echo "Giải nén super.zst..."
    zstd -d images/super.zst -o images/super.img
fi
if [ -f images/super.img ]; then
    fastboot flash super images/super.img
fi
fastboot reboot
echo "Flash hoàn tất! Thiết bị đang khởi động lại."
EOF
    chmod +x "${PKG_DIR}/flash_all.sh"

    cat << 'EOF' > "${PKG_DIR}/flash_all.bat"
@echo off
echo ==========================================
echo    Flashing Ported HyperOS for Xiaomi     
echo ==========================================
if exist images\boot.img fastboot flash boot images\boot.img
if exist images\vendor_boot.img fastboot flash vendor_boot images\vendor_boot.img
if exist images\dtbo.img fastboot flash dtbo images\dtbo.img
if exist images\vbmeta.img fastboot flash vbmeta images\vbmeta.img --disable-verity --disable-verification
if exist images\vbmeta_system.img fastboot flash vbmeta_system images\vbmeta_system.img
if exist images\vbmeta_vendor.img fastboot flash vbmeta_vendor images\vbmeta_vendor.img
if exist images\cust.img fastboot flash cust images\cust.img
if exist images\modem.img fastboot flash modem images\modem.img

echo Chuyen sang fastbootd...
fastboot reboot fastboot
timeout /t 5

if exist images\super.zst (
    echo Giai nen super.zst...
    zstd -d images\super.zst -o images\super.img
)
if exist images\super.img (
    fastboot flash super images\super.img
)
fastboot reboot
echo Flash hoan tat! Thiet bi dang khoi dong lai.
pause
EOF

fi

# ==============================================================================
# BƯỚC 7: ĐÓNG GÓI ROM HOÀN CHỈNH & TẢI LÊN (PACKAGE & UPLOAD)
# ==============================================================================
log "=== BƯỚC 7: ĐÓNG GÓI ROM VÀ UPLOAD ==="

# Tự động nhận diện thiết bị Stock & Donor từ URL hoặc build.prop
detect_codename() {
    local url="$1"
    local prop_dir="$2"
    local default_name="$3"

    local prop_dev
    prop_dev=$(grep -h -E "^ro\.(product\.(vendor|system|product)\.device|vendor\.product\.device)=" "${prop_dir}"/*/etc/build.prop 2>/dev/null | head -n 1 | cut -d'=' -f2 | tr -d '\r\n ' || echo "")
    if [ -n "${prop_dev}" ]; then
        echo "${prop_dev}" | tr '[:upper:]' '[:lower:]'
        return
    fi

    local fn
    fn=$(basename "${url%%\?*}")
    local url_dev
    url_dev=$(echo "${fn}" | sed -n -E 's/([a-zA-Z0-9]+)_(eea_global|global|in_global|ru_global|id_global|tr_global|tw_global|cn|user).*/\1/p')
    [ -z "${url_dev}" ] && url_dev=$(echo "${fn}" | sed -n -E 's/miui_([a-zA-Z0-9]+)_.*/\1/p')
    if [ -n "${url_dev}" ]; then
        echo "${url_dev}" | tr '[:upper:]' '[:lower:]'
        return
    fi

    echo "${default_name}"
}

STOCK_DEVICE=$(detect_codename "${STOCK_URL}" "${WORKDIR}/stock/unpacked" "stock")
DONOR_DEVICE=$(detect_codename "${DONOR_URL}" "${WORKDIR}/donor/unpacked" "donor")

# Nhận diện version HyperOS của Donor (OS1, OS2, OS3, OS4...)
HOS_VER="HyperOS"
if [ "${HOS4_DONOR_DETECTED}" = "true" ]; then
    HOS_VER="HyperOS4"
else
    DONOR_INCREMENTAL=$(grep -h -E "^ro\.build\.version\.incremental=" "${WORKDIR}/donor/unpacked"/*/etc/build.prop 2>/dev/null | head -n 1 | cut -d'=' -f2 || echo "${DONOR_URL}")
    VER_NUM=$(echo "${DONOR_INCREMENTAL}" | grep -o -E 'OS[0-9]+' | head -n 1 | tr -d 'OS' || echo "")
    if [ -n "${VER_NUM}" ]; then
        HOS_VER="HyperOS${VER_NUM}"
    else
        HOS_VER="HyperOS"
    fi
fi

if [ "${BUILD_TARGET}" = "dsu" ]; then
    ZIP_NAME="${HOS_VER}DSU_${STOCK_DEVICE}_${DONOR_DEVICE}.zip"
else
    ZIP_NAME="${HOS_VER}_${STOCK_DEVICE}_${DONOR_DEVICE}.zip"
fi
log "Định danh file ROM: ${ZIP_NAME} (Stock: ${STOCK_DEVICE}, Donor: ${DONOR_DEVICE})"
cd "${PKG_DIR}"
7z a -tzip -mx=4 "${OUTDIR}/${ZIP_NAME}" ./* >&2
cd "${HERE}"

FINAL_ZIP="${OUTDIR}/${ZIP_NAME}"
log "Đã tạo ROM flashable: ${FINAL_ZIP}"
echo "${ZIP_NAME}" > "${HERE}/build_info/output_zip.txt"

notify_stage "upload"
# Upload
DOWNLOAD_URL=""
case "${UPLOAD_METHOD}" in
    gdrive)
        log "Tiến hành upload Google Drive..."
        if [ -f "${HERE}/scripts/upload_gdrive.py" ]; then
            python3 -m pip install --disable-pip-version-check --quiet google-api-python-client google-auth || true
            DOWNLOAD_URL=$(python3 "${HERE}/scripts/upload_gdrive.py" "${FINAL_ZIP}" 2>&1 | tail -n 1) || true
            echo "::notice title=Google Drive URL::${DOWNLOAD_URL}"
            echo "ROM Link: ${DOWNLOAD_URL}"
        fi
        if [ -z "${DOWNLOAD_URL}" ] || [[ "${DOWNLOAD_URL}" == *"error"* ]]; then
            warn "Google Drive upload gặp sự cố, fallback sang PixelDrain..."
            UPLOAD_RES=$(curl -s -T "${FINAL_ZIP}" https://pixeldrain.com/api/file/ || true)
            FILE_ID=$(echo "${UPLOAD_RES}" | jq -r '.id // empty')
            [ -n "${FILE_ID}" ] && DOWNLOAD_URL="https://pixeldrain.com/u/${FILE_ID}"
        fi
        ;;
    gofile)
        SERVER=$(curl -s https://api.gofile.io/servers | jq -r '.data.servers[0].name')
        if [ -n "${SERVER}" ] && [ "${SERVER}" != "null" ]; then
            UPLOAD_RES=$(curl -F "file=@${FINAL_ZIP}" "https://${SERVER}.gofile.io/contents/uploadFile")
            DOWNLOAD_URL=$(echo "${UPLOAD_RES}" | jq -r '.data.downloadPage')
            echo "::notice title=Download Link::${DOWNLOAD_URL}"
            echo "ROM Link: ${DOWNLOAD_URL}"
        else
            warn "GoFile bận, chuyển sang PixelDrain..."
            UPLOAD_RES=$(curl -s -T "${FINAL_ZIP}" https://pixeldrain.com/api/file/)
            FILE_ID=$(echo "${UPLOAD_RES}" | jq -r '.id')
            DOWNLOAD_URL="https://pixeldrain.com/u/${FILE_ID}"
        fi
        ;;
    pixeldrain)
        UPLOAD_RES=$(curl -s -T "${FINAL_ZIP}" https://pixeldrain.com/api/file/)
        FILE_ID=$(echo "${UPLOAD_RES}" | jq -r '.id')
        DOWNLOAD_URL="https://pixeldrain.com/u/${FILE_ID}"
        echo "::notice title=Download Link::${DOWNLOAD_URL}"
        echo "ROM Link: ${DOWNLOAD_URL}"
        ;;
    release)
        TAG="port-$(date +'%Y%m%d-%H%M%S')"
        gh release create "${TAG}" "${FINAL_ZIP}" --title "HyperOS Port Xiaomi ${TAG}" --notes "Automated Port Build"
        DOWNLOAD_URL="https://github.com/${GITHUB_REPOSITORY:-Kanade1102/HyperOS_OnePlus}/releases/tag/${TAG}"
        ;;
esac

[ -n "${DOWNLOAD_URL}" ] && echo "${DOWNLOAD_URL}" > "${HERE}/build_info/output_url.txt"

log "Hoàn tất Port HyperOS cho Xiaomi!"
