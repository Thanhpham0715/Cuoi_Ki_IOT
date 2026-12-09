# Đặc tả sản phẩm Photobooth

## 1. Quyết định đã chốt

- App khách hàng dùng Expo Router và React Native cho iOS, Android và web.
- Khách được dùng chế độ **guest**, không cần đăng nhập.
- QR mở app nếu đã cài; nếu chưa cài thì mở **web dự phòng** vào đúng phiên.
- Kiosk dùng màn hình thường và bốn nút vật lý: **Tiến, Lùi, Chọn/OK, Quay lại/Back**.
- Thời hạn lưu kết quả guest mặc định **60 giây sau khi hoàn tất**, cấu hình được. Khi hết hạn, link guest hết hiệu lực và dữ liệu phiên guest được đưa vào hàng đợi xóa. Cần giữ thời gian đủ cho tải đang diễn ra hoặc retry trong khoảng TTL.
- Triển khai **backend Server trước**, sau đó lần lượt frontend app, web dự phòng, Admin và kiosk.
- Capture sequence hiện có mặc định 8 ảnh. Chọn số ảnh bằng số ô của frame: frame 4 ô chọn 4/8; frame khác chọn đúng số slot khai báo.
- Hình tham khảo định hướng UI mobile: nền sáng, xanh lá làm màu hành động, thẻ bo góc, thanh điều hướng Trang chủ/Lịch sử/Cài đặt, màn chọn frame và lưới filter/sticker. Nội dung được điều chỉnh theo Photobooth, không giả định có điểm thưởng, studio hay chức năng nạp tiền thật.

## 2. Luồng nghiệp vụ

1. Kiosk tạo booking guest và hiện QR chứa URL web fallback và địa chỉ API. App quét QR để mở phiên; HTTPS App Links/Universal Links cần cấu hình khi có tên miền.
2. App/web đổi mã QR một lần thành guest access token; QR không chứa session ID tuần tự hay quyền Admin. Token được lưu an toàn phía client và có hạn dùng cấu hình.
3. Khách chọn gói; Server ghi payment giả lập ở trạng thái `pending_admin`.
4. Admin xác nhận hoặc từ chối. Chỉ booking đã xác nhận mới được bắt đầu capture.
5. Server gọi capture sequence hiện tại: 8 ảnh, trạng thái từng shot, timeout/cancel và review/retake theo logic hiện có.
6. Khách chọn frame, ảnh tương ứng số slot, thứ tự, filter/sticker từng slot. Gesture không điều khiển trình biên tập.
7. Server render preview rồi final photobook; raw bất biến. Khách tải bundle phiên gồm raw và final.
8. Khi hết TTL guest, link bị thu hồi và ảnh/raw/final cùng dữ liệu định danh guest được dọn theo chính sách cấu hình. Bản ghi thống kê không định danh có thể giữ nếu cần.

## 3. Trạng thái

Booking/payment workflow được tách khỏi `sessions.status` hiện có (`active`/`completed`) và capture batch:

`created → payment_pending → paid_pending_admin → ready_to_capture → capturing → capture_review → editing → rendering → completed`

Trạng thái kết thúc/lỗi: `payment_rejected`, `cancelled`, `expired`, `capture_failed`, `render_failed`.
Mỗi chuyển trạng thái phải được kiểm tra ở Server, ghi thời điểm và tác nhân. Admin approval chỉ áp dụng đúng booking; thao tác lặp phải idempotent.

## 4. Backend trước: module và bàn giao

### B1. Booking guest, token và state machine

- Thêm booking riêng liên kết với session/device, expiry, workflow state và audit timestamps.
- QR code chứa nonce ngẫu nhiên dùng một lần; endpoint redeem trả token có scope guest và TTL. Redeem lần hai bị từ chối; nếu mất phản hồi redeem, cần tạo lại QR ở kiosk.
- Không dùng static token Admin/Pi cho app khách. Token guest chỉ truy cập booking/session thuộc nó.
- Cấu hình riêng `qr_nonce_ttl_sec` (mặc định 600), `access_token_ttl_sec` (mặc định 86400) và `result_retention_sec` (mặc định 60 sau khi hoàn tất). Không dùng thời hạn lưu ảnh làm thời hạn thao tác capture.

### B2. Thanh toán giả lập và Admin

- API tạo payment intent giả lập, đọc trạng thái, Admin confirm/reject.
- Lưu amount/package, trạng thái, người duyệt và thời điểm duyệt; đây không phải tích hợp cổng thanh toán thật.
- Chặn API bắt đầu capture nếu chưa được duyệt.
- Mở rộng Admin hiện tại với danh sách chờ xác nhận và chi tiết booking.

### B3. Điều phối capture và tích hợp logic hiện có

- Reuse `capture-sequence`, cancel, retake, review, timeout và storage hiện tại.
- Chỉ booking `ready_to_capture` được khởi chạy sequence; ghi liên kết booking → session → capture batch.
- Không đổi gesture preview/capture hiện tại ngoài điều kiện quyền bắt đầu phiên.
- Chuẩn hóa API state cho app/Admin/kiosk; capture sequence vẫn mặc định 8 ảnh.

### B4. Catalog frame/effect và layout tổng quát

- Dùng manifest frame làm nguồn số slot; mở rộng schema hiện tại đang yêu cầu đúng 4 slot.
- Validate số lựa chọn khớp slot, photo thuộc batch đã được chấp nhận, không trùng nếu cấu hình yêu cầu ảnh khác nhau.
- Tách catalog filter, sticker/overlay, frame; không khẳng định mọi sticker đều đã sẵn có.
- Lưu layout guest theo booking/session và version để xử lý cập nhật đồng thời.

### B5. Render final, bundle và download authorization

- Reuse pipeline crop/filter/overlay/frame hiện dùng tạo preview; bổ sung lưu final artifact.
- Tạo ZIP phiên gồm toàn bộ raw hợp lệ và final photobook; không ghi đè raw.
- Endpoint tải kiểm tra token guest/TTL hoặc quyền Admin; trả lỗi hết hạn rõ ràng.
- Render có trạng thái và retry idempotent; dọn file theo TTL qua background cleanup có thể phục hồi sau restart.

### B6. Kiosk command channel

- Server cấp state/QR và nhận lệnh điều hướng kiosk có device/session binding.
- Nút tạo `next`, `previous`, `select`, `back`; Server từ chối lệnh sai state và chống duplicate bằng command ID/sequence.
- Dùng WebSocket/SSE cho UI kiosk nếu phù hợp; MQTT hiện hữu tiếp tục cho telemetry, LED, camera capture/status, không đưa thông tin nhạy cảm guest lên topic broadcast.
- Pi cần có khả năng chỉ hiển thị UI; nút cũ hiện được nối với manual capture nên phải đổi ánh xạ có kiểm soát theo state.

### B7. Cleanup và vận hành

- Config TTL, chu kỳ quét, trạng thái cleanup; xóa cả raw, preview/final, token và booking guest hết hạn.
- Không xóa file đang được tải/render; log chỉ lưu ID nội bộ và kết quả tác vụ, tránh token/QR.
- Admin xem lỗi capture/render/cleanup và có hành động retry phù hợp.

## 5. API backend dự kiến

Đây là hợp đồng mức chức năng; route cụ thể chốt trong B1 trước khi code.

- Guest: tạo booking/QR, redeem QR, đọc booking state, chọn package, tạo payment intent, đọc ảnh, lưu layout, lấy preview, yêu cầu render, tải bundle.
- Admin: danh sách payment chờ duyệt, confirm/reject, xem booking/session, retry render/cleanup khi được phép.
- Kiosk: lấy booking hiện tại/QR, gửi nút điều hướng, lấy state/preview.
- Thiết bị hiện có: giữ các route `/api/v1/sessions/.../capture-sequence`, `/capture-review/...`, `/photo-layout` và API Pi upload; bổ sung guard booking ở phía Server.

## 6. Frontend sau backend

### F1. App đa nền tảng

- Màn Trang chủ, phiên đang chạy, lịch sử guest cục bộ trong thời hạn link, Cài đặt.
- Quét QR/deep link; chọn gói và xác nhận payment giả lập; theo dõi capture.
- Chọn đúng số ảnh theo frame, kéo đổi thứ tự, filter/sticker, preview, render và tải bundle.
- Thiết kế theo hình tham khảo nhưng thay số liệu/điểm thưởng/studio thành nội dung thật của dự án.
- Đã chọn Expo Router/React Native: một codebase iOS, Android và web; API không phụ thuộc framework.

### F2. Web fallback

- Mobile-first, mở từ QR khi app chưa cài; cùng API và guest token scope với app.
- Hỗ trợ luồng tối thiểu end-to-end: trạng thái, payment giả lập, chọn ảnh/layout, tải kết quả.

### F3. Admin

- Tích hợp vào `server/static/admin.html` hiện tại: payment queue, xác nhận/từ chối, workflow và lỗi tác vụ.

### F4. Kiosk Pi

- Màn hình hướng dẫn, QR, capture progress, gallery/preview và trạng thái biên tập.
- Bốn nút vật lý Tiến/Lùi/Chọn/Quay lại; thao tác được Server xác thực theo trạng thái.

## 7. Thứ tự thực hiện và tiêu chí hoàn thành

1. **B1:** schema/migration, state machine, QR nonce, guest token, TTL config.
2. **B2:** payment giả lập và Admin approval; kiểm tra không thể capture trước duyệt.
3. **B3:** nối workflow với sequence 8 ảnh/retake/review hiện tại.
4. **B4:** layout slot theo frame metadata và guest authorization.
5. **B5:** render final, bundle raw+final, expiry/cleanup.
6. **B6–B7:** kiosk channel, nút và vận hành/cleanup.
7. **F1:** app đa nền tảng theo thiết kế tham khảo.
8. **F2–F4:** web fallback, hoàn thiện Admin và kiosk UI theo API ổn định.

MVP backend hoàn tất khi guest redeem QR, tạo payment giả lập, Admin duyệt, Server cho chụp đúng 8 ảnh, lưu layout đúng slot, render final, tải raw+final được và quyền truy cập/file hết hạn đúng TTL cấu hình.

## 8. Vị trí code hiện tại cần tích hợp

- API và điều phối: `Cuoi_ki/Server_Module/server/main.py`.
- SQLite/session/photo/capture batch/review/layout: `Cuoi_ki/Server_Module/server/storage.py`.
- Frame slot/render: `Cuoi_ki/Server_Module/server/photo_layout.py`.
- Filter/overlay: `Cuoi_ki/Server_Module/server/image_processing.py`, `face_overlays.py`.
- Admin quản lý: `Cuoi_ki/Server_Module/server/static/operations.html`; debug kỹ thuật: `server/static/admin.html`; kiosk: `server/static/kiosk.html`.
- MQTT phía Server: `Cuoi_ki/Server_Module/server/iot.py` và `Cuoi_ki/Server_Module/shared/mqtt_topics.py`. Phần điều khiển phần cứng chạy trong client triển khai riêng trên Pi.
- Cấu hình Server: `Cuoi_ki/Server_Module/config/config.yaml`.

Code hiện có render final, ZIP, QR guest, thanh toán giả lập và kiosk. Các luồng cần tiếp tục kiểm tra trên thiết bị thật.

## 9. Tiến độ triển khai

- **B1 hoàn tất:** bảng booking guest và audit event, state transition map, endpoint kiosk tạo QR, endpoint redeem một lần, endpoint đọc booking bằng guest token và TTL/base URL trong config Server.
- Booking được tạo độc lập với session chụp; liên kết `session_id` để trống đến module điều phối capture. Điều này tránh gắn nhiều lượt khách vào session Pi đang chạy lâu dài.
- **B2 đã triển khai:** package config, payment intent giả lập, queue Admin và API confirm/reject. Với cấu hình demo `server.static_token` để trống, API Admin/kiosk không yêu cầu token; guest dùng token riêng.
- **B3 backend hoàn tất:** booking được nối với session Pi khi bắt đầu; sequence guest yêu cầu payment đã duyệt; capture đơn và upload ngoài batch bị chặn khi booking mở; trạng thái capture/review/retake/cancel được đồng bộ.
- **B4 backend hoàn tất:** số slot frame hỗ trợ 1–8; API guest đọc catalog, tải frame, xem raw ảnh, lưu slot count khớp và lấy preview.
- **B5 backend hoàn tất:** render final photobook, đóng gói raw + final, API tải có guest-token guard và expiry.
- **B6 backend hoàn tất:** kiosk lấy workflow state, xoay QR chưa redeem, gửi nút next/previous/select/back với command ID idempotent.
- **B7 backend hoàn tất:** cleanup nền quét theo config, giữ file khi đang tải, xóa file raw/final/ZIP và layout sau TTL, thu hồi token. Bản ghi workflow/thanh toán và capture aggregate được giữ để Admin tra cứu.
- **F1 app khách đã triển khai:** Expo Router cho iOS/Android/Web; Home/History/Settings, QR scan/deep link, guest token, fake payment, trạng thái Admin, capture/review, chọn frame/ảnh/filter/overlay, preview, render và tải ZIP.
- Web fallback `/guest?code=...` dùng chung giao diện app, được build tại `photobooth-mobile/dist` và phục vụ bởi Server. Cần địa chỉ LAN truy cập được; chỉ cần CORS và `EXPO_PUBLIC_API_URL` khi web chạy khác origin.
- Deep link theo custom scheme `photobooth://`; để HTTPS QR tự mở app đã cài cần thêm Associated Domains/App Links cho hostname triển khai cùng association files. Host hiện chưa được chốt.
- **F3/F4 đã có mã triển khai:** `/admin` quản lý phiên và thanh toán; `/admin/debug` cho kỹ thuật; `/kiosk` hiển thị QR, camera, tiến độ, review và chỉnh photobook. App hoặc kiosk có thể xác nhận thiết kế cuối. Bốn nút GPIO qua MQTT chỉ hoạt động khi `kiosk.enabled: true`; cần đấu và kiểm tra trên Pi thật.
- Capture mặc định 8 ảnh, đếm ngược 3 giây mỗi ảnh; kết quả lưu 60 giây sau khi hoàn tất, cấu hình được. Cử chỉ trước chụp điều khiển filter và bắt đầu; bước review điều khiển chuyển ảnh và xác nhận; bước chỉnh layout dùng nút hoặc app.
- Đã có sticker thử trực tiếp và trong ảnh cuối. Đã chạy 37 test Server, gồm luồng thanh toán, chụp 8 ảnh bằng camera giả lập, render, ZIP và cleanup; kiểm tra kiểu TypeScript và build web. Chưa xác nhận toàn bộ workflow trên Pi, camera và điện thoại thật.
- Admin xem lỗi capture và có nút cho chụp lại sau lỗi, tạo lại photobook khi render lỗi. Cần hoàn thiện hỗ trợ cleanup, kiểm tra mất kết nối, đo độ mượt/GPIO trên Pi, cấu hình HTTPS App Links/Universal Links và bảo vệ Admin khi triển khai ngoài mạng demo.
