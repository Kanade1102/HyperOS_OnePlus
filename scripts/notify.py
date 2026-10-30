#!/usr/bin/env python3
"""Telegram build progress and log uploader for HyperOS Port."""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_BOT_TOKEN = "8953505143:AAEdOsFcTs5pCTHGEIZqMqAcZJKRTgu20Wc"
INFO_DIR = Path("build_info")
FINAL = {"success", "fail", "cancelled"}
ALIASES = {"failure": "fail", "failed": "fail", "canceled": "cancelled"}
STAGES = [
    ("start", "Khởi tạo"),
    ("sync", "Đồng bộ"),
    ("download", "Tải ROM"),
    ("unpack", "Giải nén"),
    ("build", "Build & Patch"),
    ("pack", "Đóng gói Super/ROM"),
    ("upload", "Tải lên"),
    ("success", "Hoàn tất"),
]
STATUS = {
    "start": ("🚀 BẮT ĐẦU", "KHỞI TẠO MÔI TRƯỜNG BUILD"),
    "sync": ("⚙️ ĐỒNG BỘ", "CÀI ĐẶT CÔNG CỤ BUILD"),
    "download": ("📥 TẢI ROM", "TẢI STOCK & DONOR ROM"),
    "unpack": ("📦 GIẢI NÉN", "UNPACK CÁC PHÂN VÙNG"),
    "build": ("🔧 CHỈNH SỬA", "VÁ LỖI & ĐỒNG BỘ TÍNH NĂNG"),
    "pack": ("🗜️ ĐÓNG GÓI", "TẠO SUPER VÀ ĐÓNG GÓI ROM ZIP"),
    "upload": ("☁️ TẢI LÊN", "TẢI ROM LÊN DỊCH VỤ LƯU TRỮ"),
    "success": ("✅ HOÀN TẤT", "PORT HYPEROS THÀNH CÔNG"),
    "fail": ("❌ THẤT BẠI", "BUILD GẶP LỖI"),
    "cancelled": ("⛔ ĐÃ HỦY", "BUILD ĐÃ BỊ HỦY"),
}


def read(name: str) -> str:
    try:
        return (INFO_DIR / name).read_text("utf-8", errors="replace").strip()
    except Exception:
        return ""


def write(name: str, value: str) -> None:
    INFO_DIR.mkdir(parents=True, exist_ok=True)
    (INFO_DIR / name).write_text(str(value), "utf-8")


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def one_line(value: str, limit: int = 240) -> str:
    value = re.sub(r"\s+", " ", value or "").strip()
    return value if len(value) <= limit else value[: limit - 3] + "..."


def progress(status: str, previous: str) -> str:
    keys = [key for key, _ in STAGES]
    marker = previous if status in {"fail", "cancelled"} and previous else status
    current = keys.index(marker) if marker in keys else -1
    result = []
    for index, (key, label) in enumerate(STAGES):
        if status == "success" or index < current:
            mark = "🟢"
        elif index == current:
            mark = "🔴" if status in {"fail", "cancelled"} else "🟡"
        else:
            mark = "⚪"
        result.append(f"{mark} {label}")
    return "\n".join(result)


def actions_url() -> str:
    server = os.getenv("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    repo = os.getenv("GITHUB_REPOSITORY", "")
    run_id = os.getenv("GITHUB_RUN_ID", "")
    return f"{server}/{repo}/actions/runs/{run_id}" if repo and run_id else ""


def reason_from_log() -> str:
    explicit = os.getenv("NOTIFY_ERROR_REASON", "").strip()
    if explicit:
        return one_line(explicit)
    path = Path(os.getenv("NOTIFY_ERROR_LOG", "build_action.log"))
    if not path.exists():
        path = Path("out/port.log")
    try:
        lines = path.read_text("utf-8", errors="replace").splitlines()
    except Exception:
        return "Mở log để xem chi tiết."
    needles = ("error", "failed", "fatal", "exception", "traceback", "no space left")
    for line in reversed(lines):
        if any(word in line.lower() for word in needles):
            return one_line(line)
    return one_line(lines[-1]) if lines else "Mở log để xem chi tiết."


def get_token() -> str:
    return os.getenv("TELEGRAM_BOT_TOKEN") or DEFAULT_BOT_TOKEN


def get_chat_id(token: str) -> str:
    chat_id = os.getenv("TELEGRAM_CHAT_ID") or os.getenv("BUILDER_ID") or os.getenv("TELEGRAM_CHANNEL_ID", "")
    if chat_id:
        return str(chat_id).strip()
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/getUpdates")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok") and data.get("result"):
                for upd in reversed(data["result"]):
                    msg = upd.get("message") or upd.get("channel_post")
                    if msg and "chat" in msg:
                        cid = str(msg["chat"]["id"])
                        print(f"Auto-detected Telegram Chat ID: {cid}", flush=True)
                        return cid
    except Exception as exc:
        print(f"Không thể tự động dò chat_id: {exc}", flush=True)
    return ""


def format_rom_name(url: str) -> str:
    if not url:
        return "N/A"
    name = url.split("?")[0].rstrip("/").split("/")[-1]
    return name if name else url


def message(status: str) -> str:
    previous = read("last_status.txt")
    if status not in FINAL:
        write("last_status.txt", status)
    marker, title = STATUS.get(status, (status.upper(), "CẬP NHẬT BUILD"))
    build_id = os.getenv("TELEGRAM_BUILD_ID") or os.getenv("GITHUB_RUN_NUMBER", "manual")
    build_target = os.getenv("BUILD_TARGET", "full").upper()
    updated = time.strftime("%H:%M:%S", time.localtime())

    stages = [key for key, _ in STAGES]
    reached = stages.index(previous) + 1 if previous in stages else 1
    if status in stages:
        reached = max(reached, stages.index(status) + 1)
    if status == "success":
        reached = len(stages)

    badge = f"🔥 {build_target} ROM" if "DSU" in build_target else f"📦 {build_target} ROM"

    lines = [
        f"<b>📱 HYPEROS PORT FOR XIAOMI</b>",
        f"━━━━━━━━━━━━━━━━━━",
        f"• <b>Trạng thái:</b> <code>{esc(marker)}</code> ({reached}/{len(stages)})",
        f"• <b>Giai đoạn:</b> <i>{esc(title)}</i>",
        f"• <b>Chế độ build:</b> <code>{badge}</code>",
        f"• <b>Mã Run ID:</b> <code>#{esc(build_id)}</code> · <i>{esc(updated)}</i>",
        f"━━━━━━━━━━━━━━━━━━",
        f"<b>📋 Tiến trình chi tiết:</b>",
        f"{progress(status, previous)}",
        f"━━━━━━━━━━━━━━━━━━",
    ]

    stock_url = os.getenv("STOCK_URL", "")
    donor_url = os.getenv("DONOR_URL", "")
    stock_link = f"<a href='{esc(stock_url)}'>{esc(format_rom_name(stock_url))}</a>" if stock_url else "<i>Chưa cấu hình</i>"
    lines.append(f"• <b>Stock:</b> {stock_link}")
    donor_link = f"<a href='{esc(donor_url)}'>{esc(format_rom_name(donor_url))}</a>" if donor_url else "<i>Chưa cấu hình</i>"
    lines.append(f"• <b>Donor:</b> {donor_link}")

    unpacked_info = read("unpacked_partitions.txt")
    if unpacked_info:
        lines.append(f"━━━━━━━━━━━━━━━━━━\n<b>📦 Phân vùng Unpack:</b>\n<code>{esc(unpacked_info)}</code>")

    patch_info = read("patch_status.txt")
    if patch_info:
        lines.append(f"━━━━━━━━━━━━━━━━━━\n<b>🔧 Chi tiết chỉnh sửa:</b>\n<code>{esc(patch_info)}</code>")

    output_url = read("output_url.txt")
    if output_url:
        lines.append(f"━━━━━━━━━━━━━━━━━━\n🎉 <b>Link tải ROM:</b>\n👉 <a href='{esc(output_url)}'>{esc(output_url)}</a>")

    if actions_url():
        lines.append(f"🔗 <a href='{esc(actions_url())}'>Xem trực tiếp trên GitHub Actions</a>")

    if status == "fail":
        lines.append(f"━━━━━━━━━━━━━━━━━━\n⚠️ <b>Lỗi phát hiện:</b>\n<code>{esc(reason_from_log())}</code>\n<i>(File log chi tiết đã được bot gửi bên dưới)</i>")

    return "\n".join(lines)[:4000]


def api(token: str, method: str, payload: dict[str, object]) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=body,
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        if "message is not modified" in detail.lower():
            return {"ok": True, "result": True}
        if "can't parse entities" in detail.lower() and "parse_mode" in payload:
            clean = dict(payload)
            del clean["parse_mode"]
            return api(token, method, clean)
        print(f"Telegram API Error ({method}): {exc.code} - {detail}", flush=True)
        raise


def send_document(token: str, chat_id: str, file_path: Path, caption: str = "") -> None:
    if not file_path.exists():
        print(f"File log {file_path} không tồn tại.", flush=True)
        return
    boundary = "----FormBoundary" + os.urandom(16).hex()
    body = bytearray()
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n".encode())
    if caption:
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption}\r\n".encode())
    filename = file_path.name
    data = file_path.read_bytes()
    body.extend(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{filename}\"\r\nContent-Type: text/plain\r\n\r\n".encode()
    )
    body.extend(data)
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendDocument",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            if res.get("ok"):
                print(f"Đã gửi file log {filename} thành công tới chat {chat_id}.", flush=True)
            else:
                print(f"Lỗi gửi log: {res}", flush=True)
    except Exception as exc:
        print(f"Lỗi upload log: {exc}", flush=True)


def final_alert(status: str) -> tuple[str, dict | None]:
    build_id = os.getenv("TELEGRAM_BUILD_ID") or os.getenv("GITHUB_RUN_NUMBER", "manual")
    build_target = os.getenv("BUILD_TARGET", "full").upper()
    output_zip = read("output_zip.txt")
    url = read("output_url.txt")
    badge = f"🔥 {build_target} ROM" if "DSU" in build_target else f"📦 {build_target} ROM"

    if status == "success":
        lines = [
            "🎉 <b>PORT HYPEROS THÀNH CÔNG!</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"• <b>Mã build:</b> <code>#{esc(build_id)}</code>",
            f"• <b>Chế độ build:</b> <code>{badge}</code>",
        ]
        if output_zip:
            lines.append(f"• <b>Tệp ROM:</b> <code>{esc(output_zip)}</code>")
        if url:
            lines.append(f"• <b>Link tải ROM:</b>\n👉 <a href='{esc(url)}'>{esc(url)}</a>")
        lines.append("━━━━━━━━━━━━━━━━━━")
        lines.append("<i>Quá trình port đã hoàn tất và sẵn sàng flash!</i>")
    elif status == "cancelled":
        lines = [
            "⛔ <b>BUILD HYPEROS ĐÃ BỊ HỦY!</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"• <b>Mã build:</b> <code>#{esc(build_id)}</code>",
            "• <b>Trạng thái:</b> <i>Đã bị hủy bởi người dùng hoặc hệ thống.</i>"
        ]
    else:
        lines = [
            "❌ <b>BUILD HYPEROS THẤT BẠI!</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"• <b>Mã build:</b> <code>#{esc(build_id)}</code>",
            f"• <b>Lý do lỗi:</b> <code>{esc(reason_from_log())}</code>",
            "━━━━━━━━━━━━━━━━━━",
            "<i>(File log build_action.log chi tiết được đính kèm bên dưới)</i>"
        ]

    kb_buttons = []
    if status == "success" and url:
        btn_label = "📥 Tải ROM (Google Drive)" if "drive.google" in url else ("📥 Tải ROM (PixelDrain)" if "pixeldrain" in url else "📥 Tải ROM Ngay")
        kb_buttons.append([{"text": btn_label, "url": url}])
    if actions_url():
        kb_buttons.append([{"text": "🌐 Chi Tiết GitHub Actions", "url": actions_url()}])

    reply_markup = {"inline_keyboard": kb_buttons} if kb_buttons else None
    return "\n".join(lines), reply_markup


def main() -> int:
    cmd = sys.argv[1].lower() if len(sys.argv) > 1 else "start"
    token = get_token()
    chat_id = get_chat_id(token)

    if not chat_id:
        print("Bỏ qua gửi Telegram: không có TELEGRAM_CHAT_ID và chưa có update nào từ bot.", flush=True)
        return 0

    if cmd == "send_log":
        log_file = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("build_action.log")
        if not log_file.exists():
            log_file = Path("out/port.log")
        caption = "📄 Log chi tiết quá trình Port HyperOS Xiaomi"
        send_document(token, chat_id, log_file, caption=caption)
        return 0

    status = ALIASES.get(cmd, cmd)
    message_id = os.getenv("TELEGRAM_MSG_ID", "") or read("message_id.txt")
    url = read("output_url.txt")

    edit_kb = []
    if status == "success" and url:
        edit_kb.append([{"text": "📥 Tải ROM Ngay", "url": url}])
    if actions_url():
        edit_kb.append([{"text": "🌐 Xem Trên GitHub Actions", "url": actions_url()}])

    payload: dict[str, object] = {
        "chat_id": chat_id,
        "text": message(status),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if edit_kb:
        payload["reply_markup"] = {"inline_keyboard": edit_kb}

    try:
        if message_id:
            try:
                api(token, "editMessageText", {**payload, "message_id": message_id})
                write("message_id.txt", message_id)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                if "message is not modified" not in detail.lower():
                    result = api(token, "sendMessage", payload)
                    new_id = str(result.get("result", {}).get("message_id", ""))
                    if new_id:
                        write("message_id.txt", new_id)
        else:
            result = api(token, "sendMessage", payload)
            new_id = str(result.get("result", {}).get("message_id", ""))
            if new_id:
                write("message_id.txt", new_id)

        if status in FINAL:
            alert_text, alert_kb = final_alert(status)
            final_payload = {
                "chat_id": chat_id,
                "text": alert_text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if alert_kb:
                final_payload["reply_markup"] = alert_kb
            api(token, "sendMessage", final_payload)
            print(f"Đã gửi thông báo hoàn tất ({status}) tới chat {chat_id}.", flush=True)
    except Exception as exc:
        print(f"Lỗi gửi tin nhắn Telegram: {exc}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
