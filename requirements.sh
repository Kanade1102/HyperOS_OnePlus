#!/usr/bin/env bash
# Cài đặt dependencies cho HyperOS Port for Xiaomi
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

need_sudo() { if [ "$(id -u)" -ne 0 ]; then echo "sudo"; fi; }
SUDO="$(need_sudo)"

detect_distro() {
    if [ -r /etc/os-release ]; then
        . /etc/os-release
        echo "${ID:-unknown} ${ID_LIKE:-}"
    else
        echo "unknown"
    fi
}

install_packages() {
    local id_line; id_line="$(detect_distro)"
    echo "== Detected: $id_line =="
    case "$id_line" in
        *arch*|*manjaro*|*cachyos*|*endeavour*)
            $SUDO pacman -Sy --needed --noconfirm python aria2 curl unzip zip tar erofs-utils zstd p7zip jq || true
            ;;
        *debian*|*ubuntu*|*mint*|*pop*)
            $SUDO apt-get update || true
            $SUDO apt-get install -y python3 aria2 curl unzip zip tar p7zip-full erofs-utils zstd liblz4-tool jq e2fsprogs android-sdk-libsparse-utils || \
            $SUDO apt-get install -y python3 aria2 curl unzip zip tar p7zip-full erofs-utils zstd liblz4-tool jq e2fsprogs || true
            ;;
        *fedora*|*rhel*|*centos*)
            $SUDO dnf install -y python3 aria2 curl unzip zip tar erofs-utils zstd p7zip jq || true
            ;;
        *)
            echo "Vui lòng cài thủ công: python3 aria2 curl unzip zip tar 7z erofs-utils zstd jq"
            ;;
    esac
}

install_tools() {
    local bin_dir="$HERE/bin"
    mkdir -p "$bin_dir"

    # payload-dumper-go (bản 1.2.2 linux_amd64, kiểm tra SHA-256 trước khi giải nén)
    if ! command -v payload-dumper-go >/dev/null 2>&1 && [ ! -f "$bin_dir/payload-dumper-go" ]; then
        echo "== Đang tải payload-dumper-go =="
        local pdg_url="https://github.com/ssut/payload-dumper-go/releases/download/1.2.2/payload-dumper-go_1.2.2_linux_amd64.tar.gz"
        local pdg_sha="55015ae32ee0156bd9b64c58c6c1d7753773a286232254af3b0c67fcc8d7960a"
        local pdg_tmp
        pdg_tmp="$(mktemp)"
        if curl -fsSL -o "$pdg_tmp" "$pdg_url" && echo "$pdg_sha  $pdg_tmp" | sha256sum -c --quiet -; then
            tar -xzf "$pdg_tmp" -C "$bin_dir" payload-dumper-go
        else
            echo "!! Tải hoặc kiểm tra checksum payload-dumper-go thất bại, port.sh sẽ thử giải nén bằng 7z" >&2
        fi
        rm -f "$pdg_tmp"
    fi

    # lpmake: chỉ dùng bản đi kèm repo, không tải từ nguồn ngoài
    if ! command -v lpmake >/dev/null 2>&1 && [ ! -f "$bin_dir/lpmake" ]; then
        if [ -f "$HERE/bin/Linux/x86_64/lpmake" ]; then
            cp -f "$HERE/bin/Linux/x86_64/lpmake" "$bin_dir/lpmake"
        else
            echo "!! Thiếu bin/Linux/x86_64/lpmake, build full (super.img) sẽ thất bại" >&2
        fi
    fi
    chmod +x "$bin_dir"/* 2>/dev/null || true
    chmod +x "$HERE/bin/Linux/x86_64"/* 2>/dev/null || true

    if [ -n "$SUDO" ]; then
        $SUDO cp -f "$bin_dir"/* /usr/local/bin/ 2>/dev/null || true
        $SUDO cp -f "$HERE/bin/Linux/x86_64"/* /usr/local/bin/ 2>/dev/null || true
    fi
}

install_packages
install_tools
echo "== Hoàn tất cài đặt phụ thuộc =="
