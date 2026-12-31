# HyperOS Port for Xiaomi

Tự động port HyperOS từ một máy Xiaomi (Donor) sang một máy Xiaomi khác (Stock).
Chạy trên GitHub Actions hoặc máy Linux x86_64.

> **Lưu ý:** tự chịu rủi ro khi flash. Luôn giữ đường vào fastboot/recovery và
> sao lưu dữ liệu trước.

## Phân vùng lấy từ đâu

| Nguồn | Phân vùng |
|-------|-----------|
| Donor (HyperOS) | `system`, `system_ext`, `product` (đã chỉnh sửa) |
| Stock (máy của bạn) | `vendor`, `odm`, `vendor_dlkm`, `system_dlkm`, `mi_ext` và firmware (`boot`, `vendor_boot`, `dtbo`, `vbmeta*`, `modem`...) |

## Các bước script thực hiện

1. Tải ROM Stock và Donor (Recovery/Fastboot zip, tgz hoặc `payload.bin`).
2. Trích xuất các image cần dùng.
3. Unpack `system_ext`, `product`, `vendor` của Stock và `system`, `system_ext`,
   `product` của Donor.
4. Chỉnh sửa Donor:
   - Copy toàn bộ `com.android.vndk.v*` từ Stock sang `system_ext/apex`.
   - Thay `product/etc/device_features` và `displayconfig` bằng bản của Stock
     (xóa bản của Donor).
   - Thay `MiuiCamera` bằng bản của Stock.
   - Nếu Donor là HyperOS 4 và VNDK của Stock ≤ 32: khai báo VNDK trong
     `system_ext/etc/vintf/manifest.xml` và áp các bản vá vendor từ MIO-KITCHEN.
5. Bổ sung `fs_config`/`file_contexts` cho file mới (`lib/erofs_config.py`) rồi
   đóng gói lại `system`, `system_ext`, `product`, `vendor`.
6. Đóng gói kết quả:
   - **Full ROM:** gộp vào `super.img` bằng `lpmake`, nén `super.zst`, kèm firmware
     Stock và `flash_all.bat` / `flash_all.sh`.
   - **DSU ROM:** chỉ 5 file `system.img`, `system_ext.img`, `product.img`,
     `vendor.img`, `odm.img`.
7. Nén zip và upload (Google Drive, mặc định có PixelDrain dự phòng).

Tên file đầu ra: `HyperOS<bản>_<stock>_<donor>.zip` hoặc
`HyperOS<bản>DSU_<stock>_<donor>.zip`, ví dụ `HyperOS3DSU_ziyi_annibale.zip`.

## Chạy trên GitHub Actions

Vào tab **Actions → HyperOS Port for Xiaomi → Run workflow**, điền:

| Input | Ý nghĩa |
|-------|---------|
| `STOCK_URL` | Link ROM Stock của máy bạn |
| `DONOR_URL` | Link ROM HyperOS Donor |
| `BUILD_TARGET` | `full` hoặc `dsu` |
| `UPLOAD_METHOD` | `gdrive`, `gofile`, `pixeldrain`, `release` |
| `FS_TYPE` | `erofs` (ext4 tạm thời chưa hỗ trợ khi repack) |
| `SUPER_SIZE` | Kích thước vật lý `super` (bytes). Tự lấy từ `super.img` hoặc `META/misc_info.txt`; nhập tay nếu Recovery không có dữ liệu physical. |
| `SUPER_GROUP` | Chỉ dùng làm fallback thủ công khi Stock không cung cấp dynamic groups. |
| `SUPER_LAYOUT` | `auto`, `virtual_ab`, `ab` hoặc `a_only`; `auto` ưu tiên metadata Stock. |

Secrets cần cho upload Google Drive: `GDRIVE_FOLDER_ID` và
`GOOGLE_OAUTH_CREDENTIALS_JSON` (hoặc `GOOGLE_SERVICE_ACCOUNT_JSON`). Xem
[docs/drive-upload-setup.md](docs/drive-upload-setup.md).

Thông báo tiến trình qua Telegram dùng secrets `TELEGRAM_BOT_TOKEN` và
`TELEGRAM_CHANNEL_ID`. File log chỉ được gửi khi build lỗi.

## Detect và đóng gói `super`

Với Full ROM, script ưu tiên metadata theo thứ tự: layout `super.img` của Stock Fastboot, `META/misc_info.txt`, group metadata trong Recovery `payload.bin`, rồi cấu hình thủ công. Hỗ trợ raw/sparse `super.img`, `.tgz`/`.tar`, Recovery ZIP, payload trực tiếp và thư mục chứa image. Sparse image cần `simg2img`; Ubuntu Actions cài qua `android-sdk-libsparse-utils`.

Recovery payload thường chỉ mô tả logical groups, không tiết lộ dung lượng vật lý của `super` trên thiết bị. Khi đó cần nhập `SUPER_SIZE`; không suy ra từ tổng image và không tự tăng kích thước. Nếu metadata không nêu layout, chọn `SUPER_LAYOUT=virtual_ab`, `ab` hoặc `a_only`; nếu thiếu groups, nhập `SUPER_GROUP`. DSU không cần layout `super`.

Hiện chỉ hỗ trợ một block device và dừng nếu metadata có phân vùng `_b` còn dữ liệu, layout retrofit/mixed hoặc thuộc tính không hỗ trợ. Không âm thầm bỏ phân vùng. Nên thử trên ROM/thiết bị phù hợp; việc parse metadata chưa thay thế kiểm thử flash/boot thực tế.

## Chạy trên máy Linux

```bash
./requirements.sh
./port.sh --stock <stock-rom> --donor <donor-rom> [--target full|dsu] [--super-size BYTES] [--super-group GROUP] [--super-layout auto|virtual_ab|ab|a_only] [--upload gdrive]
```

File zip nằm trong `out/`.

## Kiểm tra

```bash
python -m unittest discover -s tests
```

## Credits

- **MIO Kitchen**: `extract.erofs`, `mkfs.erofs` trong `bin/`.
- **[payload-dumper-go](https://github.com/ssut/payload-dumper-go)**: trích xuất `payload.bin`.
- **[aosp15_partition_tools](https://github.com/Rprop/aosp15_partition_tools)**: `lpmake`.

## License

GPLv3. Xem [LICENSE](LICENSE).
