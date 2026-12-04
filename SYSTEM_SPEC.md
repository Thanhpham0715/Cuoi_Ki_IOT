# Đặc tả hệ thống Photobooth cho AI phát triển

Cập nhật theo code trong workspace ngày 26/11/2026. Đây là bản mô tả hiện trạng và việc còn làm. Đối chiếu code trước khi sửa vì `PRODUCT_SPEC.md` cũng chứa các yêu cầu và kế hoạch lịch sử.

## 1. Mục tiêu và quyết định sản phẩm

Hệ thống gồm Raspberry Pi có camera, màn hình kiosk thường và bốn nút vật lý, Server chạy trên PC, trang quản trị và app khách dùng chung codebase iOS/Android/Web. Khách có thể dùng guest không đăng nhập, quét QR vào phiên và tải ảnh theo phiên. Thanh toán đang là mô phỏng: khách chọn gói và xác nhận, Admin duyệt hoặc từ chối, không tích hợp cổng thanh toán thật.

Một lượt chụp mặc định **8 ảnh**, đếm ngược **3 giây trước mỗi ảnh**. Khách chọn số ảnh bằng số ô của frame, ảnh trong các ô phải khác nhau. Kết quả gồm ảnh raw của bộ chụp được chấp nhận và photobook cuối, đóng gói ZIP. Thời hạn kết quả mặc định **60 giây sau khi hoàn tất**, có thể cấu hình.

## 2. Kiến trúc và luồng dữ liệu

```text
Điện thoại app/web <-- HTTP guest token --> FastAPI trên PC <-- HTTP --> giao diện Admin/kiosk
                                             ^     |
                   frame + kết quả AI qua WebSocket | lệnh capture/LED, trạng thái, nút qua MQTT
                                             |     v
                                     Raspberry Pi: camera, GPIO, client MQTT
                                             |
                                   HTTP upload ảnh raw lên Server
```

- Pi đọc camera, gửi JPEG và metadata tới WebSocket `/ws/frames`, nhận kết quả AI. Server phân tích cử chỉ MediaPipe và giữ frame gần nhất cho giao diện.
- Server điều phối capture sequence qua MQTT. Pi chụp ảnh độ phân giải cao, upload HTTP và báo trạng thái camera. Server dùng SQLite và thư mục ảnh để lưu dữ liệu.
- Server cung cấp `/kiosk`, `/admin`, `/admin/debug`, `/health`, `/docs` và API. Bản Expo Web đã export tại `photobooth-mobile/dist` được Server phục vụ ở `/guest`; thư mục build bị Git bỏ qua, cần build lại trên máy khác.
- Broker MQTT là dịch vụ riêng, không khởi chạy tự động bởi FastAPI. Không có bằng chứng về cloud, đăng nhập người dùng hoặc thanh toán thật trong luồng guest hiện tại.

## 3. Module và file quan trọng

| Thành phần | Vị trí | Trách nhiệm |
| --- | --- | --- |
| Server API và điều phối | `Cuoi_ki/Server_Module/server/main.py` | FastAPI, WebSocket, guest, kiosk, Admin, capture, render, download và cleanup nền |
| Lưu trữ | `Cuoi_ki/Server_Module/server/storage.py` | SQLite, ảnh, booking/payment, capture batch, review, layout, deliverable, sự kiện và cleanup |
| Workflow guest | `Cuoi_ki/Server_Module/server/guest_access.py` | Chuyển trạng thái, tạo secret và SHA-256 |
| AI và cử chỉ | `Cuoi_ki/Server_Module/server/ai.py`, `gesture_control.py` | Nhận diện MediaPipe, debounce, filter và lệnh chụp |
| Xử lý ảnh | `Cuoi_ki/Server_Module/server/image_processing.py`, `face_overlays.py`, `photo_layout.py` | Filter, nhận diện và ghép phụ kiện, crop và render frame |
| MQTT Server | `Cuoi_ki/Server_Module/server/iot.py` | Telemetry, lệnh thiết bị, ACK/status, bộ đệm nút kiosk |
| Web quản lý | `Cuoi_ki/Server_Module/server/static/operations.html` | `/admin`: phiên, thanh toán, duyệt/từ chối và retry |
| Web kỹ thuật | `Cuoi_ki/Server_Module/server/static/admin.html` | `/admin/debug`: camera, AI, LED, capture và thông tin kỹ thuật |
| Web kiosk | `Cuoi_ki/Server_Module/server/static/kiosk.html` | `/kiosk`: QR, thanh toán, camera, review, chọn ảnh, thiết kế và kết quả |
| Pi | `Cuoi_ki/Raspberry_Pi/pi/main.py`, `pi/hardware.py` | Camera, GPIO, MQTT, streaming, upload và hàng đợi offline |
| App/web khách | `photobooth-mobile/app/guest.tsx`, `app/scan.tsx`, `app/(tabs)/` | Phiên, QR, thanh toán, chỉnh ảnh, lịch sử và cài đặt |
| App helpers | `photobooth-mobile/components/GuestLayoutEditor.tsx`, `GuestImage.tsx`, `src/api.ts`, `src/guestStore.ts` | Editor, ảnh xác thực, API và lưu phiên |
| Asset | `Cuoi_ki/Server_Module/assets/photo_effects/manifest.json`, `face_overlays/*/metadata.json` | Frame, slot, metadata và sticker; xem README/giấy phép trong cùng thư mục |
| Cấu hình | `Cuoi_ki/Server_Module/config/config.yaml`, `Cuoi_ki/Raspberry_Pi/config/config.yaml` | Các thông số độc lập của Server và Pi |

Server dùng Python >=3.10,<3.13, FastAPI, Uvicorn, SQLite, OpenCV, MediaPipe, Pydantic và Paho MQTT. App dùng Expo SDK 58, Expo Router, React Native 0.88 và TypeScript; phiên bản cụ thể nằm trong `photobooth-mobile/package.json`. Các project phụ `AI/prediction_api`, `AI/api` và demo webcam tồn tại riêng, không coi là entry point của luồng trên.

## 4. Luồng chức năng đã có trong code

1. Kiosk tạo booking theo device, hiện QR chứa URL web guest và địa chỉ API. Guest quét trong app hoặc camera điện thoại. Mã ngẫu nhiên được redeem một lần lấy guest token, Server lưu hash; token gắn booking và có thời hạn. Kiosk có thể tạo lại QR khi booking đủ điều kiện và chưa được nhận.
2. App hoặc kiosk chọn gói và xác nhận giao dịch mô phỏng. Server lưu một payment theo booking. Admin `/admin` xác nhận hoặc từ chối; UI khách có trạng thái chờ và lý do từ chối nếu có. Payment cùng package có xử lý gửi lặp, quyết định trái chiều bị từ chối. Giá mẫu trong config là **0 VND**, cần tự đặt giá demo.
3. Sau khi Admin duyệt, khách bấm chụp trên kiosk/app hoặc dùng cử chỉ. Server kiểm tra MQTT và frame camera mới, gắn booking với session Pi, chạy batch 8 shot. Mỗi shot có countdown, timeout, photo ID và command ID; Pi nhận lệnh, upload raw và gửi status. Có kiểm soát capture ngoài batch khi booking guest đang mở.
4. Sau bộ chụp, khách xem ảnh, có thể retake toàn bộ khi review cho phép, hoặc tiếp tục chỉnh ảnh. Review và retake có timeout/các giới hạn theo Server; xác nhận hành vi trên thiết bị thật trước khi thay đổi.
5. App và kiosk có editor chọn frame, ảnh theo slot, filter và face overlay từng ô. Ảnh đã dùng ở ô khác được hoán đổi khi chọn. API xác thực số slot, ảnh thuộc batch review và không trùng. Preview nháp không lưu layout; xác nhận render gửi layout để lưu và tạo photobook.
6. Face Landmarker gắn sticker theo mắt hoặc trán. Kiosk có lựa chọn phụ kiện trực tiếp ở giai đoạn sẵn sàng chụp; lựa chọn làm mặc định cho các ô và có thể sửa. Asset hiện có `glasses`, `crown`, `cat_ears`, `halo`, `twemoji_glasses`, `twemoji_hat`. Hai asset Twemoji có ghi nguồn và giấy phép tại `assets/photo_effects/README.md`, `TWEMOJI-LICENSE.txt`.
7. Filter tích hợp trong `image_processing.py`: `original`, `gray`, `sepia`, `warm`, `negative`, `cartoon`, `pixel`. Manifest đang có ba frame bốn ô: `classic_strip_4`, `pastel_pink_strip_4`, `grid_2x2_retro`. Loader và schema hỗ trợ 1–8 ô, chưa suy ra có sẵn template tám ô.
8. Server tạo photobook JPEG và ZIP chứa raw + final. Guest tải với token trong TTL. Cleanup quét định kỳ, kiểm tra file đang tải, xóa raw/final/ZIP/layout và thu hồi token khi result hết hạn. Bản ghi thống kê/workflow vẫn được giữ.
9. App có Trang chủ/Lịch sử/Cài đặt; lịch sử lưu trên thiết bị, SecureStore trên native và localStorage trên web. Nút về trang chủ giữ phiên đã lưu; dữ liệu tải về vẫn tuân theo TTL Server.
10. Admin xem phiên, payment, danh sách thiết bị theo heartbeat, thời điểm frame gần nhất và tình trạng broker; có thể huỷ phiên trước capture, cho thử lại sau lỗi chụp đã duyệt và tạo lại photobook sau lỗi render. Giao diện debug giữ điều khiển/giám sát kỹ thuật tách biệt.

## 5. Trạng thái và quy tắc

Booking tách khỏi `sessions.status` và capture batch. Luồng chính:

`created → payment_pending → paid_pending_admin → ready_to_capture → capturing → capture_review → editing → rendering → completed`

Các trạng thái khác: `payment_rejected`, `cancelled`, `expired`, `capture_failed`, `render_failed`. Admin có thể chuyển `capture_failed → ready_to_capture` nếu payment đã duyệt, quyền guest còn hạn và device không có booking đang mở. `render_failed` có thể retry. Chi tiết chuyển trạng thái là `server/guest_access.py`; payment có một số cập nhật transaction trực tiếp trong `storage.py`.

Một device có tối đa một booking đang mở theo SQLite index. Một session chỉ thuộc tối đa một booking và một device có tối đa một session active. Batch/review gắn session; binding booking-session diễn ra khi bắt đầu capture. Code recovery đánh dấu batch gián đoạn và phục hồi trạng thái guest khi Server khởi động.

Hiệu ứng trên app và kiosk là bản nháp riêng khi preview. Lưu/render dùng layout gửi lên Server. Chưa thấy cơ chế version/optimistic locking cho hai thiết bị cùng xác nhận đồng thời; cần thiết kế và kiểm tra khi mở rộng cộng tác.

## 6. Cử chỉ, màn kiosk và GPIO

- Trước khi chụp ở `ready_to_capture`: Open Palm kích hoạt, Victory chuyển filter kế, Pointing Up filter trước, Thumb Up bắt đầu sequence sau khi đã duyệt. Bộ lọc/zoom và trạng thái được quản lý bởi `GestureControl`.
- Trong `capture_review`: Victory ảnh tiếp, Pointing Up ảnh trước, Thumb Up xác nhận dùng bộ ảnh. Debounce review hiện giữ 8 frame, score tối thiểu 0.7, cooldown 1.2 giây và release 5 frame. UI chỉ xử lý cử chỉ review khi đang ở gallery review.
- Giai đoạn chỉnh từng ô dùng kiosk buttons hoặc app. Không điều khiển editor bằng cử chỉ.
- Pi `kiosk.enabled: false` theo config hiện tại. Khi bật, bốn nút mặc định BCM Next 22, Previous 27, Select 17, Back 23, dây nối GPIO–GND. Khi tắt, nút cũ `camera.button_gpio_pin: 17` là manual capture. Không bật hai chế độ phần cứng cùng lúc.
- Pi mặc định stream 480×360, JPEG 55, mục tiêu 8 FPS; ảnh chụp cấu hình 1920×1080, JPEG 90. FPS và vị trí sticker thực tế cần đo trên Pi/camera thật.

## 7. API và MQTT cần biết

API chi tiết, request/response và trạng thái thực tế là `server/main.py`, `shared/schemas.py` và `/docs`. Các nhóm chính:

- Guest `/api/v1/guest/redeem`, `/api/v1/guest/bookings/{booking_id}` và hậu tố `payment-packages`, `payment-intent`, `payment`, `capture-sequence`, `capture-review/continue`, `photos`, `photo-frames`, `face-overlays`, `photo-layout`, `photo-layout/preview`, `render`, `deliverable`, `final`, `download`. Đọc method và schema cụ thể trong code.
- Kiosk `/api/v1/kiosk/devices/{device_id}/...`: tạo/xoay QR booking, state, inputs long poll, camera, overlay trực tiếp, payment intent, capture, review, preview layout và render. `buttons` là API command idempotency riêng. GPIO thực tế đi MQTT → bộ đệm Server → kiosk long poll.
- Admin `/api/v1/admin/operations`, `payments/pending`, `payments/{id}/confirm|reject`, `bookings/{id}/cancel|retry-capture|retry-render`; `/api/v1/admin/state` và `frame/{device_id}` phục vụ debug.
- Pi `POST /api/v1/sessions`, `GET /api/v1/sessions/active/{device_id}`, `POST /api/v1/photos` và `/ws/frames`. Các API session/capture hiện hữu vẫn được dùng.

MQTT topic theo `photobooth/{device_id}/`: `status`, `sensor/light`, `led/set`, `led/status`, `device/ack`, `button`, `camera/capture`, `camera/status`. Mặc định QoS telemetry 0, command/status 1. Lệnh capture có thời điểm hết hạn, Pi bỏ qua lệnh retained hoặc đã hết hạn; loại lệnh cũ không có hạn vẫn được chấp nhận để tương thích. Khử trùng lệnh chỉ nằm trong bộ nhớ Pi; chưa bảo đảm chống lặp sau khi Pi khởi động lại. Đồng hồ Pi và Server cần đồng bộ. Schema và topic có bản riêng ở cả Server và Pi; kiểm tra cả hai khi đổi hợp đồng.

Cleanup theo dõi các session liên kết booking để xóa ảnh của cả những lần chụp lỗi trước retry khi kết quả hết hạn. Booking `capture_failed` đã hết quyền guest cũng được dọn; nếu chưa nhận QR, dọn sau 24 giờ kể từ cập nhật cuối. Những session cũ đã mất liên kết trước khi bổ sung bảng liên kết không tự khôi phục được.

## 8. Cấu hình và chạy

- Server `config/config.yaml`: `guest.qr_nonce_ttl_sec=600`, `access_token_ttl_sec=86400`, `result_retention_sec=60`, `cleanup_interval_sec=5`; `capture_sequence.photo_count=8`, `countdown_sec=3`, `shot_timeout_sec=60`, `retake_decision_timeout_sec=30`.
- `server.client_host` và Pi `server.client_host`/`mqtt.broker_host` đang là địa chỉ LAN cục bộ và phải cập nhật theo mạng thực tế. `guest.public_api_base_url` và `web_fallback_base_url` để trống thì dùng origin kiosk và `/guest` tương ứng. Web khác origin cần cấu hình CORS và API URL.
- `server.static_token` hiện để trống theo yêu cầu demo; API Admin/kiosk không được bảo vệ bằng token ở cấu hình này. Guest token là cơ chế riêng. Trước khi triển khai ngoài môi trường tin cậy cần thiết kế xác thực Admin/kiosk phù hợp.
- Web khách: `npm run build:web` trong `photobooth-mobile`. Server Windows môi trường đã tạo trong workspace: `.\.venv\ai\Scripts\python.exe -m server.main` từ `Cuoi_ki/Server_Module`; xem README để cài môi trường ở máy khác. Pi chạy `python -m pi.main` từ `Cuoi_ki/Raspberry_Pi`; cần broker, địa chỉ LAN và thiết bị hợp lệ.
- QR HTTPS tự mở app đã cài còn cần tên miền, iOS Associated Domains và Android App Links cùng association files. Custom scheme trong `photobooth-mobile/app.json` không tự hoàn tất cấu hình đó.

## 9. Kiểm chứng đã có và việc ưu tiên

**Đã kiểm tra:** 39 test Server chạy thành công; sau đó 4 test workflow chạy thành công, gồm test mới cho dọn ảnh nhiều lượt chụp lỗi. Các test dùng camera giả, không thay thế kiểm tra thiết bị thật. TypeScript và Expo Web build từng chạy thành công ở lượt trước.

**Chưa xác nhận:** luồng end-to-end với Pi + camera + MQTT + bốn nút thật + điện thoại, độ mượt kiosk, độ chính xác cử chỉ và căn phụ kiện trên nhiều khuôn mặt. Cần kiểm tra lại ảnh/sticker trong app sau các sửa gần đây.

**Ưu tiên nâng cấp:**

1. Chạy thử thực tế QR → payment → Admin → capture 8 ảnh → review/retake → layout → ZIP trước và sau TTL. Ghi rõ bước lỗi, log và device.
2. Kiểm tra mất mạng, restart, retry trùng và request đồng thời trên Pi thật; bổ sung khả năng xem/retry cleanup trong Admin và xử lý dữ liệu cũ mất liên kết nếu cần.
3. Kiểm tra xung đột khi app và kiosk cùng render, bổ sung version/kiểm soát đồng thời nếu cần. Kiểm tra 60 giây với tải lớn và download đang chạy.
4. Xác minh UI và hiệu năng Pi, GPIO, gestures, Face Landmarker và độ mượt live overlay; tinh chỉnh dựa trên số đo.
5. Thiết kế xác thực Admin/kiosk, HTTPS và domain association trước khi đưa ra mạng ngoài. Không gắn token quản trị vào client guest.
6. Cấu hình giá mô phỏng thực tế của bản demo. Thanh toán thật, tài khoản, ví hoặc nạp tiền cần đặc tả và quyết định riêng.

## 10. Chỉ dẫn cho AI kế tiếp

Đọc `AGENTS.md`, tài liệu này, rồi chỉ tìm/đọc các file liên quan nhiệm vụ. Không đưa `.venv`, `node_modules`, `.git`, database, logs, model, ảnh hoặc `repomix-output.md` vào khảo sát thường lệ. Giữ raw bất biến; không giả định các chức năng đã chạy trên phần cứng chỉ vì có code. Kiểm tra quyền guest, trạng thái booking, đồng bộ Server–Pi khi sửa API/MQTT và cập nhật tài liệu nếu hành vi thay đổi.

