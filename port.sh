#!/usr/bin/env bash
# ==============================================================================
# HyperOS Port for Xiaomi (Xiaomi to Xiaomi Auto-Porter)
# ==============================================================================
# Quy trình:
#   1. Tải ROM (Stock Xiaomi + Donor HyperOS)
#   2. Trích xuất phân vùng (Stock: system_ext, product, vendor, vendor_dlkm,
#      system_dlkm, mi_ext, firmware; Donor: system, system_ext, product)
#   3. Unpack phân vùng (Stock: system_ext, product; Donor: system, system_ext, product)
#   4. Chỉnh sửa & Vá lỗi (VNDK APEX, Device Features, Display Config, quyền)
#   5. Đóng gói lại phân vùng (system, system_ext, product)
#   6. Đóng gói Super Image (lpmake)
#   7. Đóng gói ROM hoàn chỉnh và Upload
# ==============================================================================

set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

# Thư mục làm việc & công cụ
WORKDIR="${HERE}/workspace"
OUTDIR="${HERE}/out"
TOOLS_DIR="${HERE}/bin"
export PATH="${TOOLS_DIR}:${HERE}/bin/Linux/x86_64:${PATH}"

# Biến cấu hình
STOCK_URL="${STOCK_URL:-}"
DONOR_URL="${DONOR_URL:-}"
SUPER_SIZE="${SUPER_SIZE:-9126805504}"
SUPER_GROUP="${SUPER_GROUP:-qti_dynamic_partitions_a}"
FS_TYPE="${FS_TYPE:-erofs}"
UPLOAD_METHOD="${UPLOAD_METHOD:-gofile}"

# Đọc đối số dòng lệnh nếu được cung cấp
while [ $# -gt 0 ]; do
    case "$1" in
        --stock) STOCK_URL="$2"; shift 2;;
        --donor|--hyperos) DONOR_URL="$2"; shift 2;;
        --super-size) SUPER_SIZE="$2"; shift 2;;
        --super-group) SUPER_GROUP="$2"; shift 2;;
        --fs-type) FS_TYPE="$2"; shift 2;;
        --upload) UPLOAD_METHOD="$2"; shift 2;;
        *) shift;;
    esac
done

mkdir -p "${WORKDIR}" "${OUTDIR}" "${TOOLS_DIR}"

log() { echo -e "\n[$(date +'%Y-%m-%d %H:%M:%S')] [INFO] $*"; }
warn() { echo -e "\n[$(date +'%Y-%m-%d %H:%M:%S')] [WARN] $*"; }
error() { echo -e "\n[$(date +'%Y-%m-%d %H:%M:%S')] [ERROR] $*"; exit 1; }

[ -z "${STOCK_URL}" ] && error "Thiếu đường dẫn ROM Stock (--stock hoặc biến STOCK_URL)"
[ -z "${DONOR_URL}" ] && error "Thiếu đường dẫn ROM Donor HyperOS (--donor/--hyperos hoặc biến DONOR_URL)"

# ==============================================================================
# BƯỚC 1: TẢI ROM (DOWNLOAD)
# ==============================================================================
log "=== BƯỚC 1: TẢI ROM (STOCK & DONOR) ==="

download_rom() {
    local url="$1"
    local dest="$2"

    if [ -f "${url}" ] || [ -d "${url}" ]; then
        log "Sử dụng file/thư mục cục bộ: ${url}"
        echo "${url}"
        return 0
    fi

    log "Đang tải: ${url}"
    if command -v aria2c >/dev/null 2>&1; then
        aria2c -s 16 -x 16 -k 1M --file-allocation=none --check-certificate=false "${url}" -o "$(basename "${dest}")" -d "$(dirname "${dest}")" || \
        curl -k -L -C - -o "${dest}" "${url}"
    else
        curl -k -L -C - -o "${dest}" "${url}"
    fi
    echo "${dest}"
}

STOCK_FILE=$(download_rom "${STOCK_URL}" "${WORKDIR}/stock_rom")
DONOR_FILE=$(download_rom "${DONOR_URL}" "${WORKDIR}/donor_rom")

# ==============================================================================
# BƯỚC 2: GIẢI NÉN PHÂN VÙNG (EXTRACT IMAGES)
# ==============================================================================
log "=== BƯỚC 2: GIẢI NÉN PHÂN VÙNG (EXTRACT IMAGES) ==="

mkdir -p "${WORKDIR}/stock/extracted" "${WORKDIR}/donor/extracted"
mkdir -p "${WORKDIR}/stock/firmware"

extract_rom_images() {
    local file="$1"
    local target_dir="$2"
    local is_stock="$3"

    local tmp_extract="${WORKDIR}/tmp_$(basename "${target_dir}")"
    mkdir -p "${tmp_extract}"

    if [ -d "${file}" ]; then
        log "Nguồn là thư mục, copy trực tiếp..."
        cp -r "${file}/"* "${target_dir}/" 2>/dev/null || true
        return 0
    fi

    # Kiểm tra nếu là file nén (zip / tgz / tar)
    if [[ "${file}" =~ \.(zip|tgz|tar\.gz|tar)$ ]] || 7z t "${file}" >/dev/null 2>&1; then
        log "Giải nén archive: $(basename "${file}")..."
        7z x -y "${file}" -o"${tmp_extract}" > /dev/null 2>&1 || true

        local payload_file
        payload_file=$(find "${tmp_extract}" -name "payload.bin" | head -n 1)

        if [ -n "${payload_file}" ] && [ -f "${payload_file}" ]; then
            log "Tìm thấy payload.bin trong archive..."
            if [ "${is_stock}" == "true" ]; then
                payload-dumper-go -o "${target_dir}" \
                    -p "system_ext,product,vendor,vendor_dlkm,system_dlkm,mi_ext,boot,vendor_boot,dtbo,vbmeta,vbmeta_system,vbmeta_vendor,cust,modem,xbl,xbl_config,uefisecapp,featenabler,hyp,tz,abl,dsp" \
                    "${payload_file}"
            else
                payload-dumper-go -o "${target_dir}" \
                    -p "system,system_ext,product" \
                    "${payload_file}"
            fi
        else
            # Fastboot ROM chứa các file .img trong thư mục images/
            log "Không có payload.bin, trích xuất trực tiếp các file .img..."
            find "${tmp_extract}" -type f -name "*.img" -exec mv {} "${target_dir}/" \;
        fi
        rm -rf "${tmp_extract}"
    else
        # File tải về trực tiếp là payload.bin
        log "Xử lý trực tiếp file payload.bin..."
        if [ "${is_stock}" == "true" ]; then
            payload-dumper-go -o "${target_dir}" \
                -p "system_ext,product,vendor,vendor_dlkm,system_dlkm,mi_ext,boot,vendor_boot,dtbo,vbmeta,vbmeta_system,vbmeta_vendor,cust,modem,xbl,xbl_config,uefisecapp,featenabler,hyp,tz,abl,dsp" \
                "${file}"
        else
            payload-dumper-go -o "${target_dir}" \
                -p "system,system_ext,product" \
                "${file}"
        fi
    fi
}

extract_rom_images "${STOCK_FILE}" "${WORKDIR}/stock/extracted" "true"
extract_rom_images "${DONOR_FILE}" "${WORKDIR}/donor/extracted" "false"

# Gom toàn bộ firmware images từ Stock
STOCK_EXT="${WORKDIR}/stock/extracted"
STOCK_FW="${WORKDIR}/stock/firmware"
for img in boot vendor_boot dtbo vbmeta vbmeta_system vbmeta_vendor cust modem xbl xbl_config uefisecapp featenabler hyp tz abl dsp; do
    if [ -f "${STOCK_EXT}/${img}.img" ]; then
        mv "${STOCK_EXT}/${img}.img" "${STOCK_FW}/"
    fi
done

# ==============================================================================
# BƯỚC 3: GIẢI NÉN IMAGE RA THƯ MỤC (UNPACK)
# ==============================================================================
log "=== BƯỚC 3: GIẢI NÉN IMAGE RA THƯ MỤC (UNPACK) ==="

unpack_img() {
    local img="$1"
    local out="$2"
    [ -f "${img}" ] || return 0
    mkdir -p "${out}"
    log "Unpack $(basename "${img}") -> $(basename "${out}")"

    # Ưu tiên fsck.erofs
    if fsck.erofs --extract="${out}" "${img}" > /dev/null 2>&1; then
        return 0
    fi
    # Nếu là ext4 dùng 7z hoặc 7za
    7z x -y "${img}" -o"${out}" > /dev/null 2>&1 || true
}

# Stock: unpack system_ext và product
unpack_img "${STOCK_EXT}/system_ext.img" "${WORKDIR}/stock/unpacked/system_ext"
unpack_img "${STOCK_EXT}/product.img" "${WORKDIR}/stock/unpacked/product"

# Donor: unpack system, system_ext và product
unpack_img "${WORKDIR}/donor/extracted/system.img" "${WORKDIR}/donor/unpacked/system"
unpack_img "${WORKDIR}/donor/extracted/system_ext.img" "${WORKDIR}/donor/unpacked/system_ext"
unpack_img "${WORKDIR}/donor/extracted/product.img" "${WORKDIR}/donor/unpacked/product"

# ==============================================================================
# BƯỚC 4: CHỈNH SỬA & VÁ LỖI (MODIFY & PATCH)
# ==============================================================================
log "=== BƯỚC 4: CHỈNH SỬA & VÁ LỖI (MODIFY & PATCH) ==="

# 4.1 Copy VNDK APEX từ Stock sang Donor
STOCK_APEX="${WORKDIR}/stock/unpacked/system_ext/apex"
DONOR_APEX="${WORKDIR}/donor/unpacked/system_ext/apex"

if [ -d "${STOCK_APEX}" ]; then
    mkdir -p "${DONOR_APEX}"
    for vndk_item in "${STOCK_APEX}"/com.android.vndk.v*; do
        if [ -e "${vndk_item}" ]; then
            vndk_name=$(basename "${vndk_item}")
            log "Đồng bộ VNDK APEX từ Stock: ${vndk_name}"
            rm -rf "${DONOR_APEX}/${vndk_name}"
            cp -r -a "${vndk_item}" "${DONOR_APEX}/"
        fi
    done
fi

# 4.2 Copy Device Features & Display Config từ Stock sang Donor
STOCK_PROD_ETC="${WORKDIR}/stock/unpacked/product/etc"
DONOR_PROD_ETC="${WORKDIR}/donor/unpacked/product/etc"

if [ -d "${STOCK_PROD_ETC}/device_features" ]; then
    log "Copy device_features từ Stock sang Donor..."
    mkdir -p "${DONOR_PROD_ETC}/device_features"
    cp -r -f "${STOCK_PROD_ETC}/device_features/"* "${DONOR_PROD_ETC}/device_features/" 2>/dev/null || true
fi

for dcfg in displayconfig display_config; do
    if [ -d "${STOCK_PROD_ETC}/${dcfg}" ]; then
        log "Copy ${dcfg} từ Stock sang Donor..."
        mkdir -p "${DONOR_PROD_ETC}/${dcfg}"
        cp -r -f "${STOCK_PROD_ETC}/${dcfg}/"* "${DONOR_PROD_ETC}/${dcfg}/" 2>/dev/null || true
    fi
done

# 4.3 Cập nhật phân quyền file hệ thống
for part in system system_ext product; do
    target_dir="${WORKDIR}/donor/unpacked/${part}"
    if [ -d "${target_dir}" ]; then
        find "${target_dir}" -type d -exec chmod 755 {} + 2>/dev/null || true
        find "${target_dir}" -type f -exec chmod 644 {} + 2>/dev/null || true
        if [ -d "${target_dir}/bin" ]; then
            chmod -R 755 "${target_dir}/bin" 2>/dev/null || true
        fi
    fi
done

# ==============================================================================
# BƯỚC 5: ĐÓNG GÓI LẠI PHÂN VÙNG (REPACK PARTITIONS)
# ==============================================================================
log "=== BƯỚC 5: ĐÓNG GÓI LẠI PHÂN VÙNG (${FS_TYPE}) ==="
mkdir -p "${WORKDIR}/repacked"

repack_partition() {
    local part="$1"
    local src_dir="${WORKDIR}/donor/unpacked/${part}"
    local out_img="${WORKDIR}/repacked/${part}.img"

    log "Đóng gói ${part}.img..."
    if [ "${FS_TYPE}" == "erofs" ]; then
        mkfs.erofs -zlz4hc,9 -T 1230768000 --mount-point "/${part}" "${out_img}" "${src_dir}"
    else
        local dir_size
        dir_size=$(du -sb "${src_dir}" | cut -f1)
        local img_size=$(( dir_size + 64 * 1024 * 1024 ))
        truncate -s "${img_size}" "${out_img}"
        mke2fs -O ^has_journal -m 0 -F -t ext4 "${out_img}" > /dev/null 2>&1
        e2cp -a "${src_dir}/." "${out_img}:/" > /dev/null 2>&1 || true
    fi
}

repack_partition "system"
repack_partition "system_ext"
repack_partition "product"

# ==============================================================================
# BƯỚC 6: ĐÓNG GÓI SUPER IMAGE (REPACK SUPER)
# ==============================================================================
log "=== BƯỚC 6: ĐÓNG GÓI SUPER IMAGE (LPMAKE) ==="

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

# Donor repacked: system, system_ext, product
add_partition_to_super "system" "${WORKDIR}/repacked/system.img"
add_partition_to_super "system_ext" "${WORKDIR}/repacked/system_ext.img"
add_partition_to_super "product" "${WORKDIR}/repacked/product.img"

# Stock nguyên bản: vendor, vendor_dlkm, system_dlkm, mi_ext
add_partition_to_super "vendor" "${STOCK_EXT}/vendor.img"
add_partition_to_super "vendor_dlkm" "${STOCK_EXT}/vendor_dlkm.img"
add_partition_to_super "system_dlkm" "${STOCK_EXT}/system_dlkm.img"
add_partition_to_super "mi_ext" "${STOCK_EXT}/mi_ext.img"

if [ "${SUPER_SIZE}" -lt "${LP_GROUP_SIZE}" ]; then
    SUPER_SIZE=$(( LP_GROUP_SIZE + 128 * 1024 * 1024 ))
    log "Tự động tăng SUPER_SIZE: ${SUPER_SIZE} bytes"
fi

SUPER_IMG="${WORKDIR}/super.img"
lpmake \
    --metadata-size 65536 \
    --super-name super \
    --metadata-slots 2 \
    --device "super:${SUPER_SIZE}" \
    --group "${SUPER_GROUP}:${LP_GROUP_SIZE}" \
    "${PART_ARGS[@]}" \
    --sparse \
    --output "${SUPER_IMG}"

log "Nén super.img bằng zstandard..."
zstd --rm -19 "${SUPER_IMG}" -o "${WORKDIR}/super.zst"

# ==============================================================================
# BƯỚC 7: ĐÓNG GÓI ROM HOÀN CHỈNH & TẢI LÊN (PACKAGE & UPLOAD)
# ==============================================================================
log "=== BƯỚC 7: ĐÓNG GÓI ROM VÀ UPLOAD ==="

PKG_DIR="${WORKDIR}/package"
mkdir -p "${PKG_DIR}/images"

mv "${WORKDIR}/super.zst" "${PKG_DIR}/images/"
if [ -d "${STOCK_FW}" ]; then
    cp -r "${STOCK_FW}/"* "${PKG_DIR}/images/" 2>/dev/null || true
fi

# Tạo kịch bản Flash Fastboot
cat << 'EOF' > "${PKG_DIR}/flash_all.sh"
#!/usr/bin/env bash
set -e
echo "=========================================="
echo "   Flashing Ported HyperOS for Xiaomi     "
echo "=========================================="
fastboot flash boot images/boot.img || true
fastboot flash vendor_boot images/vendor_boot.img || true
fastboot flash dtbo images/dtbo.img || true
fastboot flash vbmeta images/vbmeta.img --disable-verity --disable-verification || true
fastboot flash vbmeta_system images/vbmeta_system.img || true
fastboot flash vbmeta_vendor images/vbmeta_vendor.img || true

echo "Chuyển sang fastbootd..."
fastboot reboot fastboot
sleep 3

if [ -f images/super.zst ]; then
    echo "Giải nén super.zst..."
    zstd -d images/super.zst -o images/super.img
fi
fastboot flash super images/super.img
fastboot reboot
echo "Flash hoàn tất! Thiết bị đang khởi động lại."
EOF
chmod +x "${PKG_DIR}/flash_all.sh"

cat << 'EOF' > "${PKG_DIR}/flash_all.bat"
@echo off
echo ==========================================
echo    Flashing Ported HyperOS for Xiaomi     
echo ==========================================
fastboot flash boot images\boot.img
fastboot flash vendor_boot images\vendor_boot.img
fastboot flash dtbo images\dtbo.img
fastboot flash vbmeta images\vbmeta.img --disable-verity --disable-verification
fastboot flash vbmeta_system images\vbmeta_system.img
fastboot flash vbmeta_vendor images\vbmeta_vendor.img

echo Chuyen sang fastbootd...
fastboot reboot fastboot
timeout /t 5

if exist images\super.zst (
    echo Giai nen super.zst...
    zstd -d images\super.zst -o images\super.img
)
fastboot flash super images\super.img
fastboot reboot
echo Flash hoan tat! Thiet bi dang khoi dong lai.
pause
EOF

ZIP_NAME="HyperOS_Port_Xiaomi_$(date +'%Y%m%d_%H%M%S').zip"
cd "${PKG_DIR}"
7z a -tzip -mx=4 "${OUTDIR}/${ZIP_NAME}" ./*
cd "${HERE}"

FINAL_ZIP="${OUTDIR}/${ZIP_NAME}"
log "Đã tạo ROM flashable: ${FINAL_ZIP}"
mkdir -p "${HERE}/build_info"
echo "${ZIP_NAME}" > "${HERE}/build_info/output_zip.txt"

# Upload
DOWNLOAD_URL=""
case "${UPLOAD_METHOD}" in
    gdrive)
        log "Tiến hành upload Google Drive..."
        if [ -f "${HERE}/scripts/upload_gdrive.py" ]; then
            python3 -m pip install --disable-pip-version-check --quiet google-api-python-client google-auth || true
            DOWNLOAD_URL=$(python3 "${HERE}/scripts/upload_gdrive.py" "${FINAL_ZIP}")
            echo "::notice title=Google Drive URL::${DOWNLOAD_URL}"
            echo "ROM Link: ${DOWNLOAD_URL}"
        else
            warn "Không tìm thấy scripts/upload_gdrive.py!"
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
