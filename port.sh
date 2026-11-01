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
[ "${FS_TYPE}" = "erofs" ] || error "FS_TYPE=${FS_TYPE} chưa được hỗ trợ: đóng gói ext4 hiện không áp dụng được fs_config/SELinux contexts, chỉ dùng erofs"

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
        aria2c -s 16 -x 16 -k 1M --file-allocation=none "${url}" -o "$(basename "${dest}")" -d "$(dirname "${dest}")" || \
        curl -fL -C - -o "${dest}" "${url}"
    else
        curl -fL -C - -o "${dest}" "${url}"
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
        parts="system_ext,product,vendor,vendor_dlkm,system_dlkm,mi_ext,odm,boot,vendor_boot,init_boot,dtbo,vbmeta,vbmeta_system,vbmeta_vendor,cust,modem,xbl,xbl_config,uefisecapp,featenabler,hyp,tz,abl,dsp,aop,aop_config,bluetooth,cpucp,devcfg,imagefv,keymaster,qupfw,shrm,uefi"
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
        local tmp_extract
        tmp_extract="${WORKDIR}/tmp_$(basename "${target_dir}")"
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
for img in boot vendor_boot init_boot dtbo vbmeta vbmeta_system vbmeta_vendor cust modem xbl xbl_config uefisecapp featenabler hyp tz abl dsp aop aop_config bluetooth cpucp devcfg imagefv keymaster qupfw shrm uefi; do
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
        # ext4: 7z không tạo thư mục <part>/ và config/ như extract.erofs nên tự tạo layout giống nhau
        mkdir -p "${out}/${part_name}"
        if 7z x -y "${img}" -o"${out}/${part_name}" >/dev/null 2>&1; then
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

# Tự động nhận diện thiết bị Stock & Donor từ URL hoặc build.prop
detect_codename() {
    local url="$1"
    local prop_dir="$2"
    local default_name="$3"

    local prop_dev
    prop_dev=$(grep -h -E "^ro\.(product\.(vendor|system|product)\.device|vendor\.product\.device)=" "${prop_dir}"/*/*/build.prop "${prop_dir}"/*/*/etc/build.prop 2>/dev/null | head -n 1 | cut -d'=' -f2 | tr -d '\r\n ' || echo "")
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
STOCK_MODEL=$(grep -h -E "^ro\.(product\.(vendor|product|odm)\.model|vendor\.product\.model)=" "${WORKDIR}/stock/unpacked"/*/*/build.prop "${WORKDIR}/stock/unpacked"/*/*/etc/build.prop 2>/dev/null | head -n 1 | cut -d'=' -f2 | tr -d '\r\n ' || echo "")
STOCK_NAME=$(grep -h -E "^ro\.(product\.(vendor|product|odm)\.name|vendor\.product\.name)=" "${WORKDIR}/stock/unpacked"/*/*/build.prop "${WORKDIR}/stock/unpacked"/*/*/etc/build.prop 2>/dev/null | head -n 1 | cut -d'=' -f2 | tr -d '\r\n ' || echo "${STOCK_DEVICE}")
log "  [*] Nhận diện: Stock=${STOCK_DEVICE} (Name=${STOCK_NAME}, Model=${STOCK_MODEL}), Donor=${DONOR_DEVICE}"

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
# Gốc nội dung image sau khi extract.erofs: <thư mục unpack>/<tên phân vùng>/
STOCK_SYSEXT_ROOT="${WORKDIR}/stock/unpacked/system_ext/system_ext"
STOCK_PRODUCT_ROOT="${WORKDIR}/stock/unpacked/product/product"
STOCK_VENDOR_ROOT="${WORKDIR}/stock/unpacked/vendor/vendor"
DONOR_SYS_ROOT="${WORKDIR}/donor/unpacked/system/system"
DONOR_SYSEXT_ROOT="${WORKDIR}/donor/unpacked/system_ext/system_ext"
DONOR_PRODUCT_ROOT="${WORKDIR}/donor/unpacked/product/product"

# 4.1 Copy VNDK APEX
log "--- [4.1] Xử lý đồng bộ toàn bộ VNDK APEX (Full Versions) ---"
STOCK_APEX="${STOCK_SYSEXT_ROOT}/apex"
DONOR_APEX="${DONOR_SYSEXT_ROOT}/apex"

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
            rm -rf "${DONOR_APEX:?}/${vndk_name}"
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
    STOCK_VENDOR_PROP="${STOCK_VENDOR_ROOT}/build.prop"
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
STOCK_FEAT_DIR="${STOCK_PRODUCT_ROOT}/etc/device_features"
DONOR_FEAT_DIR="${DONOR_PRODUCT_ROOT}/etc/device_features"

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
    if [ -f "${DONOR_FEAT_DIR}/${STOCK_DEVICE}.xml" ] && [ "${STOCK_DEVICE}" != "${DONOR_DEVICE}" ]; then
        cp -f "${DONOR_FEAT_DIR}/${STOCK_DEVICE}.xml" "${DONOR_FEAT_DIR}/${DONOR_DEVICE}.xml"
        log "      -> Đảm bảo tương thích: sao chép ${STOCK_DEVICE}.xml sang ${DONOR_DEVICE}.xml"
    elif [ -f "${DONOR_FEAT_DIR}/${DONOR_DEVICE}.xml" ] && [ ! -f "${DONOR_FEAT_DIR}/${STOCK_DEVICE}.xml" ]; then
        cp -f "${DONOR_FEAT_DIR}/${DONOR_DEVICE}.xml" "${DONOR_FEAT_DIR}/${STOCK_DEVICE}.xml"
        log "      -> Đảm bảo tương thích: sao chép ${DONOR_DEVICE}.xml sang ${STOCK_DEVICE}.xml"
    fi
    log "  [✓] Đã sao chép device_features sang ${DONOR_FEAT_DIR}/"
else
    warn "  [!] Không tìm thấy device_features (Stock: ${STOCK_FEAT_DIR}, Donor: ${DONOR_FEAT_DIR})"
fi

for dcfg in displayconfig display_config; do
    STOCK_DISP_DIR="${STOCK_PRODUCT_ROOT}/etc/${dcfg}"
    DONOR_DISP_DIR="${DONOR_PRODUCT_ROOT}/etc/${dcfg}"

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
STOCK_CAM_DIR=""
for cam_name in MiuiCamera Camera; do
    if [ -d "${STOCK_PRODUCT_ROOT}/priv-app/${cam_name}" ]; then
        STOCK_CAM_DIR="${STOCK_PRODUCT_ROOT}/priv-app/${cam_name}"
        break
    fi
done
if [ -n "${STOCK_CAM_DIR}" ]; then
    cam_name=$(basename "${STOCK_CAM_DIR}")
    DONOR_CAM_DIR="${DONOR_PRODUCT_ROOT}/priv-app/${cam_name}"
    log "  [+] Đồng bộ Camera (${STOCK_CAM_DIR} -> ${DONOR_CAM_DIR})..."
    rm -rf "${DONOR_CAM_DIR}"
    mkdir -p "${DONOR_CAM_DIR}"
    cp -r -a "${STOCK_CAM_DIR}/"* "${DONOR_CAM_DIR}/" 2>/dev/null || true
    log "  [✓] Hoàn tất đồng bộ Camera từ Stock: ${cam_name}"
    CAMERA_COPIED="${cam_name}"
else
    warn "  [!] Không tìm thấy thư mục Camera/MiuiCamera trong Stock!"
fi

# 4.4 SELinux Policy Bridge (18-domain typepermissive bridge)
log "--- [4.4] Áp dụng SELinux Policy Bridge (18-domain typepermissive) ---"
SEPOLICY_APPLIED=false
for cil_file in "${DONOR_SYS_ROOT}/system/etc/selinux/plat_sepolicy.cil" "${DONOR_SYS_ROOT}/etc/selinux/plat_sepolicy.cil"; do
    if [ -f "${cil_file}" ]; then
        log "  [+] Bổ sung 18-domain typepermissive bridge vào ${cil_file#"${WORKDIR}"/}"
        cat << 'EOF' >> "${cil_file}"

; --- Legacy Vendor HAL Permissive Bridges ---
(typepermissive init)
(typepermissive vendor_init)
(typepermissive ueventd)
(typepermissive vold)
(typepermissive system_server)
(typepermissive servicemanager)
(typepermissive hwservicemanager)
(typepermissive vndservicemanager)
(typepermissive keystore)
(typepermissive lmkd)
(typepermissive surfaceflinger)
(typepermissive zygote)
(typepermissive su)
(typepermissive shell)
(typepermissive netd)
(typepermissive tombstoned)
(typepermissive logd)
(typepermissive apexd)
EOF
        local cil_dir
        cil_dir="$(dirname "${cil_file}")"
        rm -f "${cil_dir}/plat_sepolicy_and_mapping.sha256" "${cil_dir}/precompiled_sepolicy.plat_sepolicy_and_mapping.sha256" 2>/dev/null || true
        SEPOLICY_APPLIED=true
    fi
done
[ "${SEPOLICY_APPLIED}" = "true" ] || warn "  [!] Không tìm thấy plat_sepolicy.cil trong Donor!"

# 4.5 Reconcile build.prop device properties
log "--- [4.5] Đồng bộ thuộc tính thiết bị trong build.prop ---"
patch_prop_file() {
    local bprop="$1"
    local key="$2"
    local val="$3"
    [ -f "${bprop}" ] || return 0
    [ -z "${val}" ] && return 0
    if grep -q -E "^${key}=" "${bprop}"; then
        sed -i "s|^${key}=.*|${key}=${val}|g" "${bprop}"
    else
        echo "${key}=${val}" >> "${bprop}"
    fi
}

for bprop in $(find "${DONOR_SYS_ROOT}" "${DONOR_PRODUCT_ROOT}" "${DONOR_SYSEXT_ROOT}" -type f -name "build.prop" 2>/dev/null); do
    log "  [+] Cập nhật build.prop: ${bprop#"${WORKDIR}"/}"
    patch_prop_file "${bprop}" "ro.product.device" "${STOCK_DEVICE}"
    patch_prop_file "${bprop}" "ro.product.system.device" "${STOCK_DEVICE}"
    patch_prop_file "${bprop}" "ro.product.product.device" "${STOCK_DEVICE}"
    patch_prop_file "${bprop}" "ro.product.system_ext.device" "${STOCK_DEVICE}"
    patch_prop_file "${bprop}" "ro.build.product" "${STOCK_DEVICE}"
    if [ -n "${STOCK_NAME}" ]; then
        patch_prop_file "${bprop}" "ro.product.name" "${STOCK_NAME}"
        patch_prop_file "${bprop}" "ro.product.system.name" "${STOCK_NAME}"
        patch_prop_file "${bprop}" "ro.product.product.name" "${STOCK_NAME}"
        patch_prop_file "${bprop}" "ro.product.system_ext.name" "${STOCK_NAME}"
    fi
    if [ -n "${STOCK_MODEL}" ]; then
        patch_prop_file "${bprop}" "ro.product.model" "${STOCK_MODEL}"
        patch_prop_file "${bprop}" "ro.product.system.model" "${STOCK_MODEL}"
        patch_prop_file "${bprop}" "ro.product.product.model" "${STOCK_MODEL}"
        patch_prop_file "${bprop}" "ro.product.system_ext.model" "${STOCK_MODEL}"
    fi
done

# 4.4 Áp dụng Patch MIO-KITCHEN (Chỉ áp dụng khi DONOR là HyperOS 4 VÀ VNDK <= 32)
log "--- [4.4] Kiểm tra điều kiện áp dụng Patch MIO-KITCHEN (Donor HyperOS 4 + VNDK <= 32) ---"
log "    • Donor HyperOS 4: ${HOS4_DONOR_DETECTED}"
log "    • VNDK Version phát hiện: ${VNDK_VERSION_NUM} (Yêu cầu: <= 32)"

if [ "${HOS4_DONOR_DETECTED}" = "true" ] && [ "${VNDK_VERSION_NUM}" -le 32 ]; then
    log "  [>>>] Thỏa mãn điều kiện (Donor là HyperOS 4 & VNDK <= 32)! Bắt đầu áp dụng MIO-KITCHEN Patchset cho framework và vendor..."

    # 4.3.1 Cập nhật system_ext VINTF manifest khai báo đầy đủ các version VNDK để tránh mismatch FCM
    DONOR_SYS_EXT_VINTF="${DONOR_SYSEXT_ROOT}/etc/vintf/manifest.xml"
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

    # 4.3.3 Áp dụng Vendor Fixes từ vendor_changes_report (MIO-KITCHEN)
    STOCK_VENDOR_DIR="${STOCK_VENDOR_ROOT}"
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
        local fstab
        fstab=$(find "${STOCK_VENDOR_DIR}/etc" -name "fstab.qcom" 2>/dev/null | head -n 1)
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
        log "  [✓] Hoàn tất áp dụng các bản vá Vendor."
    fi
else
    log "  [i] Bỏ qua MIO-KITCHEN Patchset (Không thỏa mãn: yêu cầu Donor phải là HyperOS 4 và VNDK <= 32)."
fi

# 4.5 Cập nhật phân quyền (quyền thật trong image lấy từ fs_config khi repack)
log "--- [4.5] Cập nhật phân quyền file hệ thống (Permissions Fix) ---"
for part in system system_ext product; do
    target_dir="${WORKDIR}/donor/unpacked/${part}/${part}"
    if [ -d "${target_dir}" ]; then
        log "  [+] Cập nhật quyền cho phân vùng ${part}:"
        find "${target_dir}" -type d -exec chmod 755 {} + 2>/dev/null || true
        find "${target_dir}" -type f -exec chmod 644 {} + 2>/dev/null || true
        for bin_dir in "${target_dir}/bin" "${target_dir}/system/bin"; do
            [ -d "${bin_dir}" ] && chmod -R 755 "${bin_dir}" 2>/dev/null || true
        done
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
    echo "SEPolicy Bridge: ${SEPOLICY_APPLIED}"
    echo "Camera: ${CAMERA_COPIED}"
    echo "Features: ${FEATURES_COPIED[*]:-None}"
    echo "Display: ${DISPLAY_COPIED[*]:-None}"
    echo "Permissions: ${PERM_RESULT[*]:-None} (755/644)"
} > "${HERE}/build_info/patch_status.txt"

log "=========================================================="
log "[✓] Tổng kết trạng thái chỉnh sửa ROM (Patch Summary):"
log "    • VNDK APEX: ${VNDK_RESULTS[*]:-None} (v${VNDK_VERSIONS[*]:-None})"
log "    • HOS4 Patches: ${HOS4_PATCHES_APPLIED[*]:-None}"
    log "    • SEPolicy Bridge: ${SEPOLICY_APPLIED}"
log "    • Camera: ${CAMERA_COPIED}"
log "    • Device Features: ${FEATURES_COPIED[*]:-None}"
log "    • Display Config: ${DISPLAY_COPIED[*]:-None}"
log "    • Permissions Fix: ${PERM_RESULT[*]:-None} (755/644)"
log "=========================================================="
    notify_stage "build"
}
modify_and_patch
# Nhận diện version HyperOS của Donor (OS1, OS2, OS3, OS4...)
HOS_VER="HyperOS"
if [ "${HOS4_DONOR_DETECTED}" = "true" ]; then
    HOS_VER="HyperOS4"
else
    DONOR_INCREMENTAL=$(grep -h -E "^ro\.build\.version\.incremental=" "${WORKDIR}/donor/unpacked"/*/*/build.prop "${WORKDIR}/donor/unpacked"/*/*/etc/build.prop 2>/dev/null | head -n 1 | cut -d'=' -f2 || echo "${DONOR_URL}")
    VER_NUM=$(echo "${DONOR_INCREMENTAL}" | grep -o -E 'OS[0-9]+' | head -n 1 | tr -d 'OS' || echo "")
    if [ -n "${VER_NUM}" ]; then
        HOS_VER="HyperOS${VER_NUM}"
    else
        HOS_VER="HyperOS"
    fi
fi

# ==============================================================================
# BƯỚC 5: ĐÓNG GÓI LẠI PHÂN VÙNG (REPACK PARTITIONS)
# ==============================================================================
log "=== BƯỚC 5: ĐÓNG GÓI LẠI PHÂN VÙNG (${FS_TYPE}) ==="
notify_stage "pack"
mkdir -p "${WORKDIR}/repacked"

# repack_partition <thư mục unpack> <tên phân vùng> <file .img đầu ra>
# Thư mục unpack theo cấu trúc của extract.erofs: <dir>/<part>/ là nội dung image,
# <dir>/config/ chứa <part>_fs_config và <part>_file_contexts.
repack_partition() {
    local work="$1"
    local part="$2"
    local out_img="$3"
    local src_dir="${work}/${part}"
    local fs_config="${work}/config/${part}_fs_config"
    local file_contexts="${work}/config/${part}_file_contexts"

    [ -d "${src_dir}" ] || error "Thư mục ${src_dir} không tồn tại để đóng gói ${part}!"

    # Bổ sung fs_config/file_contexts cho các file mới thêm (VNDK, camera, permissive.rc...)
    python3 "${HERE}/lib/erofs_config.py" sync "${work}" "${part}" >&2

    log "Đóng gói ${part}.img..."
    rm -f "${out_img}"
    mkfs.erofs --quiet -zlz4hc,0 -T 1230768000 \
        "--mount-point=/${part}" \
        "--product-out=${work}" \
        "--fs-config-file=${fs_config}" \
        "--file-contexts=${file_contexts}" \
        "${out_img}" "${src_dir}"
    [ -s "${out_img}" ] || error "Đóng gói ${part}.img thất bại!"
}

repack_partition "${WORKDIR}/donor/unpacked/system" "system" "${WORKDIR}/repacked/system.img"
repack_partition "${WORKDIR}/donor/unpacked/system_ext" "system_ext" "${WORKDIR}/repacked/system_ext.img"
repack_partition "${WORKDIR}/donor/unpacked/product" "product" "${WORKDIR}/repacked/product.img"

# vendor luôn có permissive.rc (và patch HyperOS 4 nếu đủ điều kiện) nên luôn đóng gói lại
repack_partition "${WORKDIR}/stock/unpacked/vendor" "vendor" "${WORKDIR}/repacked/vendor.img"
mv -f "${WORKDIR}/repacked/vendor.img" "${STOCK_EXT}/vendor.img"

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

    BASE_GROUP="${SUPER_GROUP%_a}"
    BASE_GROUP="${BASE_GROUP%_b}"

    add_partition_to_super() {
        local name="$1"
        local path="$2"

        if [ -f "${path}" ]; then
            local psize
            psize=$(stat -c%s "${path}")
            PART_ARGS+=(--partition "${name}_a:readonly:${psize}:${BASE_GROUP}_a")
            PART_ARGS+=(--image "${name}_a=${path}")
            PART_ARGS+=(--partition "${name}_b:readonly:0:${BASE_GROUP}_b")
            LP_GROUP_SIZE=$(( LP_GROUP_SIZE + psize ))
            log "Thêm vào super: ${name}_a (${psize} bytes) & ${name}_b (0 bytes)"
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
        --metadata-slots 3 \
        --virtual-ab \
        --device "super:${SUPER_SIZE}" \
        --group "${BASE_GROUP}_a:${LP_GROUP_SIZE}" \
        --group "${BASE_GROUP}_b:0" \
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

    # Flash toàn bộ ở chế độ bootloader giống script fastboot chính thức của Xiaomi.
    # --slot=all ghi cả 2 slot với phân vùng A/B, phân vùng không có slot chỉ ghi 1 lần.
    cat << 'EOF' > "${PKG_DIR}/flash_all.sh"
#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
command -v fastboot >/dev/null 2>&1 || { echo "Không tìm thấy fastboot trong PATH"; exit 1; }
echo "=========================================="
echo "   Flashing Ported HyperOS for Xiaomi     "
echo "=========================================="
if [ -f images/super.zst ] && [ ! -f images/super.img ]; then
    command -v zstd >/dev/null 2>&1 || { echo "Cần zstd để giải nén images/super.zst"; exit 1; }
    echo "Giải nén super.zst..."
    zstd -d images/super.zst -o images/super.img
fi
[ -f images/super.img ] || { echo "Thiếu images/super.img"; exit 1; }

for img in images/*.img; do
    name="$(basename "${img}" .img)"
    case "${name}" in
        super) ;;
        vbmeta*) fastboot --disable-verity --disable-verification --slot=all flash "${name}" "${img}" ;;
        *) fastboot --slot=all flash "${name}" "${img}" ;;
    esac
done
fastboot flash super images/super.img
fastboot erase userdata || true
fastboot erase metadata || true
fastboot reboot
echo "Flash hoàn tất! Thiết bị đang khởi động lại."
EOF
    chmod +x "${PKG_DIR}/flash_all.sh"

    cat << 'EOF' > "${PKG_DIR}/flash_all.bat"
@echo off
cd /d "%~dp0"
where fastboot >nul 2>nul || (echo Khong tim thay fastboot trong PATH& goto :fail)
echo ==========================================
echo    Flashing Ported HyperOS for Xiaomi
echo ==========================================
if exist images\super.zst if not exist images\super.img (
    where zstd >nul 2>nul || (echo Can zstd.exe trong PATH de giai nen images\super.zst& goto :fail)
    echo Giai nen super.zst...
    zstd -d images\super.zst -o images\super.img || goto :fail
)
if not exist images\super.img (echo Thieu images\super.img& goto :fail)

for %%f in (images\*.img) do call :flash "%%~nf" "%%f" || goto :fail
fastboot flash super images\super.img || goto :fail
fastboot erase userdata
fastboot erase metadata
fastboot reboot
echo Flash hoan tat! Thiet bi dang khoi dong lai.
pause
exit /b 0

:flash
if /i "%~1"=="super" exit /b 0
set "partname=%~1"
if /i "%partname:~0,6%"=="vbmeta" (
    fastboot --disable-verity --disable-verification --slot=all flash %~1 %2
) else (
    fastboot --slot=all flash %~1 %2
)
exit /b %errorlevel%

:fail
echo Flash that bai!
pause
exit /b 1
EOF
    # cmd.exe xử lý nhãn :flash/:fail không ổn định với file chỉ có LF
    sed -i 's/$/\r/' "${PKG_DIR}/flash_all.bat"

fi

# ==============================================================================
# BƯỚC 7: ĐÓNG GÓI ROM HOÀN CHỈNH & TẢI LÊN (PACKAGE & UPLOAD)
# ==============================================================================
log "=== BƯỚC 7: ĐÓNG GÓI ROM VÀ UPLOAD ==="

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
upload_pixeldrain() {
    local res id
    res=$(curl -sf -T "${FINAL_ZIP}" https://pixeldrain.com/api/file/ || true)
    id=$(echo "${res}" | jq -r '.id // empty' 2>/dev/null || true)
    if [ -n "${id}" ]; then echo "https://pixeldrain.com/u/${id}"; fi
}

upload_gofile() {
    local server res url
    server=$(curl -sf https://api.gofile.io/servers | jq -r '.data.servers[0].name // empty' 2>/dev/null || true)
    [ -n "${server}" ] || return 0
    res=$(curl -sf -F "file=@${FINAL_ZIP}" "https://${server}.gofile.io/contents/uploadFile" || true)
    url=$(echo "${res}" | jq -r '.data.downloadPage // empty' 2>/dev/null || true)
    if [ -n "${url}" ]; then echo "${url}"; fi
}

DOWNLOAD_URL=""
case "${UPLOAD_METHOD}" in
    gdrive)
        log "Tiến hành upload Google Drive..."
        python3 -m pip install --disable-pip-version-check --quiet google-api-python-client google-auth >&2 || true
        # upload_gdrive.py chỉ in link ra stdout, tiến trình và lỗi ra stderr
        DOWNLOAD_URL=$(python3 "${HERE}/scripts/upload_gdrive.py" "${FINAL_ZIP}") || DOWNLOAD_URL=""
        if [[ "${DOWNLOAD_URL}" != https://* ]]; then
            warn "Google Drive upload gặp sự cố, fallback sang PixelDrain..."
            DOWNLOAD_URL=$(upload_pixeldrain)
        fi
        ;;
    gofile)
        DOWNLOAD_URL=$(upload_gofile)
        if [ -z "${DOWNLOAD_URL}" ]; then
            warn "GoFile upload thất bại, chuyển sang PixelDrain..."
            DOWNLOAD_URL=$(upload_pixeldrain)
        fi
        ;;
    pixeldrain)
        DOWNLOAD_URL=$(upload_pixeldrain)
        ;;
    release)
        TAG="port-$(date +'%Y%m%d-%H%M%S')"
        if gh release create "${TAG}" "${FINAL_ZIP}" --title "HyperOS Port Xiaomi ${TAG}" --notes "Automated Port Build" >&2; then
            DOWNLOAD_URL="https://github.com/${GITHUB_REPOSITORY:-Kanade1102/HyperOS_OnePlus}/releases/tag/${TAG}"
        fi
        ;;
    *)
        warn "UPLOAD_METHOD không hợp lệ: ${UPLOAD_METHOD}"
        ;;
esac

[ -n "${DOWNLOAD_URL}" ] || error "Upload ROM thất bại (${UPLOAD_METHOD}). File vẫn nằm tại ${FINAL_ZIP}"
echo "::notice title=Download Link::${DOWNLOAD_URL}"
echo "ROM Link: ${DOWNLOAD_URL}"
echo "${DOWNLOAD_URL}" > "${HERE}/build_info/output_url.txt"

log "Hoàn tất Port HyperOS cho Xiaomi!"
