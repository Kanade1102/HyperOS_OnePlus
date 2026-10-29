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

    # payload-dumper-go
    if ! command -v payload-dumper-go >/dev/null 2>&1 && [ ! -f "$bin_dir/payload-dumper-go" ]; then
        echo "== Đang tải payload-dumper-go =="
        curl -sL https://github.com/ssut/payload-dumper-go/releases/download/1.2.2/payload-dumper-go_1.2.2_linux_amd64.tar.gz | tar -xz -C "$bin_dir" payload-dumper-go || true
    fi

    # lpmake
    if ! command -v lpmake >/dev/null 2>&1 && [ ! -f "$bin_dir/lpmake" ]; then
        if [ -f "$HERE/bin/Linux/x86_64/lpmake" ]; then
            cp -f "$HERE/bin/Linux/x86_64/lpmake" "$bin_dir/lpmake"
        else
            echo "== Đang tải lpmake =="
            curl -sL -o "$bin_dir/lpmake" https://raw.githubusercontent.com/Rprop/aosp15_partition_tools/main/linux_glibc_x86_64/lpmake || true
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
