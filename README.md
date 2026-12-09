# Photobooth IoT

FastAPI điều phối phiên chụp, nhận diện cử chỉ, xử lý ảnh và phục vụ giao diện kiosk, quản trị. Ứng dụng Expo cho khách quét QR, theo dõi thanh toán, xem lại ảnh, chọn khung và tải photobook. Client Raspberry Pi được triển khai riêng trên thiết bị. Pi gửi frame qua WebSocket `/ws/frames`, trao đổi lệnh và trạng thái qua MQTT, rồi tải ảnh gốc lên `POST /api/v1/photos`.

## Cấu trúc repository

```text
.
├── Cuoi_ki/Server_Module/
│   ├── server/       FastAPI, AI, MQTT, xử lý ảnh và giao diện web tĩnh
│   ├── config/       Cấu hình Server và thiết bị
│   ├── shared/       Schema, MQTT topic và logic đọc cấu hình
│   ├── assets/       Khung và phụ kiện ảnh
│   ├── templates/    Mẫu tư thế
│   ├── tests/        Kiểm thử Server
│   └── tools/        Công cụ mô phỏng khi phát triển
├── Cuoi_ki/Raspberry_Pi/  Client camera, MQTT và app LCD
├── AI/models/             Hai mô hình MediaPipe dùng trên Server
├── photobooth-mobile/     Expo Router cho iOS, Android và web
└── ThanhToan_Ref/         Dịch vụ thanh toán SePay chạy riêng
```

| Muốn đọc phần nào | Bắt đầu ở đâu |
| --- | --- |
| API, WebSocket, phiên chụp và thanh toán | [Cuoi_ki/Server_Module/server/main.py](Cuoi_ki/Server_Module/server/main.py) |
| Điều khiển thiết bị qua MQTT | [Cuoi_ki/Server_Module/server/iot.py](Cuoi_ki/Server_Module/server/iot.py) |
| SQLite, ảnh và thông tin phiên | [Cuoi_ki/Server_Module/server/storage.py](Cuoi_ki/Server_Module/server/storage.py) |
| Nhận diện cử chỉ, ghép khung | [AI](Cuoi_ki/Server_Module/server/ai.py), [bố cục ảnh](Cuoi_ki/Server_Module/server/photo_layout.py) |
| Kiosk, Admin và trang kỹ thuật | [Cuoi_ki/Server_Module/server/static/](Cuoi_ki/Server_Module/server/static/) |
| Luồng khách, API và lưu phiên | [guest.tsx](photobooth-mobile/app/guest.tsx), [api.ts](photobooth-mobile/src/api.ts), [guestStore.ts](photobooth-mobile/src/guestStore.ts) |
| Tạo đơn SePay, webhook, tra trạng thái | [ThanhToan_Ref/thanh_toan.py](ThanhToan_Ref/thanh_toan.py) |
| Tích hợp PayOS trong FastAPI | [Cuoi_ki/Server_Module/server/payos.py](Cuoi_ki/Server_Module/server/payos.py) |

## Chạy Server

Từ thư mục gốc, tạo môi trường ảo và cài Server. Dùng Python 3.12 hoặc phiên bản được khai báo trong [pyproject.toml](Cuoi_ki/Server_Module/pyproject.toml).

```powershell
Set-Location Cuoi_ki/Server_Module
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[server]"
python -m server.main
```

Trên Linux hoặc macOS, kích hoạt bằng `source .venv/bin/activate`. Khởi động MQTT broker trước khi kết nối Pi. Sửa [Cuoi_ki/Server_Module/config/config.yaml](Cuoi_ki/Server_Module/config/config.yaml) theo môi trường triển khai.

- Dùng `server.host: 0.0.0.0` để thiết bị trong LAN kết nối. Dùng địa chỉ LAN của Server khi mở kiosk và tạo QR cho điện thoại.
- Đặt `mqtt.broker_host` theo địa chỉ broker mà Server truy cập được. Cấu hình broker và `device_id` tương ứng trong client Pi. Nếu dùng `server.static_token` cho thiết bị, cấu hình cùng token trên Pi.
- `gesture.model_path` và `face_effects.model_path` trỏ tới `AI/models/`. Các đường dẫn tương đối trong cấu hình được tính từ thư mục `Cuoi_ki/Server_Module/` đối với hai mô hình này.
- Ảnh, SQLite và log mặc định nằm dưới `Cuoi_ki/Server_Module/data/`. `capture_sequence` điều chỉnh số ảnh, thời gian đếm ngược và thời hạn chụp hoặc xem lại. Bộ ảnh gốc được lưu riêng với ảnh đã ghép.

| Đường dẫn mặc định trên cổng `8000` | Chức năng |
| --- | --- |
| `/health`, `/docs` | Trạng thái Server và tài liệu API |
| `/kiosk?device_id=pi01` | Mở phiên, tạo QR và thao tác tại booth |
| `/admin` | Admin Studio quản lý gói chụp, tài nguyên và đối soát |
| `/admin/operations` | Theo dõi và điều hành phiên chụp |
| `/admin/debug` | Xem camera, cử chỉ và điều khiển thiết bị |
| `/guest?code=...` | Mở phiên khách trên web sau khi build ứng dụng |

## Chạy ứng dụng khách

Build ứng dụng web từ thư mục gốc trong terminal riêng. FastAPI phục vụ `photobooth-mobile/dist/` tại `/guest`.

```powershell
Set-Location photobooth-mobile
npm ci
npm run build:web
```

Để build cùng origin với Server, để `EXPO_PUBLIC_API_URL` chưa được đặt. Sau khi build, mở kiosk bằng IP LAN của Server, tạo QR rồi quét bằng app hoặc camera điện thoại. Điện thoại phải truy cập được địa chỉ Server trong QR.

Để phát triển bằng một Expo Web server riêng, chạy từ `photobooth-mobile/`:

```powershell
$env:EXPO_PUBLIC_API_URL = "http://<server-lan-ip>:8000"
npm run web
```

Đặt `guest.web_fallback_base_url` thành URL `/guest` của Expo Web và thêm origin đó vào `server.cors_allowed_origins`. Dùng `npm start` cho luồng phát triển native. Nếu muốn QR HTTPS mở thẳng app đã cài, cấu hình iOS Associated Domains, Android App Links và các tệp association trên tên miền triển khai.

`app/scan.tsx` quét QR. `app/guest.tsx` điều phối đổi mã, xem chi tiết gói, thanh toán, chụp một lượt, xem lại, chọn khung và tải JPEG. Khách xem ảnh bìa, số ảnh, khung, filter và sticker được cấp trước khi xác nhận gói. `src/guestStore.ts` lưu phiên bằng SecureStore trên native và `localStorage` trên web. Thời hạn tải kết quả do Server quản lý qua `guest.result_retention_sec`, mặc định 60 giây.

## Quản trị danh mục

Tạo tài khoản chủ lần đầu bằng PowerShell từ thư mục `Cuoi_ki/Server_Module`.

```powershell
& .\.venv\Scripts\python.exe -m server.studio_api
```

Đăng nhập ở `/admin`. Trang **Gói chụp** quản lý giá, số ảnh và danh sách khung/filter/sticker. Giao diện dùng bộ chọn file cho ảnh bìa, ảnh mẫu, khung PNG và sticker PNG. Với khung PNG, kéo trên bản xem trước hoặc nhập tọa độ để tạo ô. **Vận hành phiên** chứa Pass test, bắt đầu, hủy và tạo lại photobook khi ghép lỗi.

FastAPI nhập danh mục mẫu từ YAML/manifest trong lần khởi động đầu, sau đó đọc cấu hình nghiệp vụ từ SQLite. File ảnh danh mục nằm ở thư mục `catalog` cạnh thư mục ảnh của Server. Đơn mới chốt giá và tài nguyên ngay lúc tạo. Phiên bản tài nguyên cũ được giữ để dựng ảnh cho đơn đã chốt. Sao lưu SQLite và thư mục `catalog` cùng kho ảnh.

**Doanh thu** phân biệt số tiền đơn đã xác nhận với khoản tiền có giao dịch đã đối soát. Để nhận giao dịch SePay mới trên báo cáo, cập nhật và khởi động lại cả tiến trình `ThanhToan_Ref/` lẫn FastAPI. Ghi hoàn tiền trong Admin lưu tham chiếu ngân hàng của khoản đã hoàn. Áp dụng HTTPS khi mở Admin qua mạng.

## Thanh toán

Chọn `payment.mode` trong [cấu hình Server](Cuoi_ki/Server_Module/config/config.yaml). Cấu hình mẫu dùng `sepay`. Dùng `simulated` cho demo. Các giá trong `payment.packages` được dùng để khởi tạo danh mục lần đầu, sau đó cập nhật giá qua `/admin`.

### SePay

Sao chép `ThanhToan_Ref/.env.example` thành `ThanhToan_Ref/.env`. Điền `SEPAY_API_KEY`, `BANK_ID`, `ACCOUNT_NO`, `ACCOUNT_NAME` và một giá trị riêng cho `PHOTOBOOTH_PAYMENT_SERVICE_KEY`. Trong môi trường Python của dịch vụ, chạy các lệnh sau từ thư mục gốc.

```powershell
python -m pip install fastapi "uvicorn[standard]" python-dotenv
python -m uvicorn thanh_toan:app --app-dir ThanhToan_Ref --host 127.0.0.1 --port 4001
```

Đặt cùng giá trị `PHOTOBOOTH_PAYMENT_SERVICE_KEY` trong môi trường của tiến trình FastAPI chính. Giá trị `payment.sepay_service_port` phải khớp với cổng dịch vụ. Nếu dùng ngrok, sao chép [file cấu hình mẫu](ThanhToan_Ref/ngrok-webhook.example.yml) thành `ThanhToan_Ref/ngrok-webhook.yml`, thay API key và domain bằng thông tin riêng rồi trỏ tunnel tới cổng `4001`. File cấu hình có thông tin xác thực sẽ được Git bỏ qua. Cấu hình SePay gửi webhook chuyển khoản đến bằng JSON và API Key tới `POST /api/payments/sepay-webhook`. Tạo phiên khách mới sau khi đổi chế độ thanh toán.

### PayOS

Chọn `payment.mode: payos`. Đặt `PAYOS_CLIENT_ID`, `PAYOS_API_KEY`, `PAYOS_CHECKSUM_KEY`, `PAYOS_RETURN_URL` trong môi trường Server. Giá gói có thể đặt bằng `PHOTOBOOTH_PRICE_BASIC`, `PHOTOBOOTH_PRICE_PLUS` và `PHOTOBOOTH_PRICE_PREMIUM`. Gói có giá `0` sẽ không khả dụng trong chế độ này.

Đặt `PAYOS_RETURN_URL` tới `/payment-return` trên HTTPS. Cấu hình webhook HTTPS tới `/api/v1/payments/payos/webhook`. Khi dùng proxy công khai cho thanh toán, chỉ công bố hai route này và giữ kiosk, Admin trong LAN. Server kiểm tra chữ ký webhook và xác nhận qua API PayOS trước khi duyệt.

## Tài nguyên ảnh và mẫu tư thế

- `Cuoi_ki/Server_Module/assets/photo_effects/manifest.json` mô tả kích thước khung, tọa độ ô ảnh và danh mục hiệu ứng. Các filter có sẵn được triển khai trong `Cuoi_ki/Server_Module/server/image_processing.py`.
- Mỗi `face_overlays/<overlay_id>/` chứa `overlay.png` có kênh alpha và `metadata.json`. `anchor` nhận `eyes` hoặc `forehead`. `width_ratio` và `offset` dùng đơn vị theo kích thước tham chiếu khuôn mặt. `pivot` được chuẩn hóa theo kích thước PNG. Khởi động lại Server sau khi cập nhật tài nguyên.
- Mỗi mẫu trong `Cuoi_ki/Server_Module/templates/poses/` là một tệp JSON UTF-8 cho bộ so khớp trong `server/pose_matching.py`. Dùng `template_id` duy nhất, `name`, `tolerance` và `keypoints`. Tọa độ lấy trung điểm vai làm gốc `(0, 0)` và chiều rộng vai làm đơn vị `1`. Bộ so khớp có thể dùng hông hoặc hộp bao cơ thể khi thiếu điểm vai.

Mẫu metadata cho phụ kiện:

```json
{
  "id": "crown",
  "name": "Crown",
  "anchor": "forehead",
  "width_ratio": 1.15,
  "pivot": [0.5, 0.85],
  "offset": [0.0, -0.08],
  "angle_offset": 0.0
}
```

Mẫu tư thế `arms-out.json`:

```json
{
  "template_id": "arms-out",
  "name": "Arms out",
  "tolerance": 0.35,
  "keypoints": {
    "left_shoulder": [-0.5, 0.0],
    "right_shoulder": [0.5, 0.0],
    "left_elbow": [-1.0, 0.0],
    "right_elbow": [1.0, 0.0]
  }
}
```

Các đồ họa Twemoji do Twitter, Inc. và những người đóng góp thực hiện, dùng theo CC BY 4.0. Các PNG gốc được giữ nguyên, còn vị trí, tỷ lệ và góc xoay được khai báo riêng. [Giấy phép trong repo](Cuoi_ki/Server_Module/assets/photo_effects/TWEMOJI-LICENSE.txt) · [Twemoji](https://github.com/jdecked/twemoji) · [mũ](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f3a9.png) · [kính](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f576.png) · [nơ](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f380.png) · [mũ lưỡi trai](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f9e2.png) · [mũ tốt nghiệp](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f393.png) · [vương miện](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f451.png).

Sticker vùng miệng gồm **Môi hoạt hình** và **Kẹo mút** từ Twemoji v14.0.2 (CC BY 4.0). **Ria mép** và **Răng nanh ma cà rồng** từ SVG Repo (CC0), được chuyển sang PNG nền trong suốt và cắt phần lề thừa. [Môi](https://github.com/twitter/twemoji/blob/v14.0.2/assets/72x72/1f444.png) · [Kẹo mút](https://github.com/twitter/twemoji/blob/v14.0.2/assets/72x72/1f36d.png) · [Ria mép](https://www.svgrepo.com/svg/119586/moustache) · [Răng nanh](https://www.svgrepo.com/svg/196426/fangs-vampire)

## Kiểm thử và đặc tả

Trong môi trường Python của Server, chạy từ `Cuoi_ki/Server_Module/`:

```powershell
python -m unittest discover -s tests
```

- [Luồng chức năng](Cuoi_ki/PROJECT_FUNCTIONALITY.md)
- [Đặc tả sản phẩm](PRODUCT_SPEC.md)
- [Đặc tả hệ thống](SYSTEM_SPEC.md)
