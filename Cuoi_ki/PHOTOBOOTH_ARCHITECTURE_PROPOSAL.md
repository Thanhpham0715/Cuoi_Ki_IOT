# Thiết kế SQLite gọn cho Photobooth

Dùng **một SQLite trên máy chạy FastAPI**, với **11 bảng nghiệp vụ và 4 bảng vận hành**, giảm từ 31 bảng của bản đề xuất trước. Mỗi phiên khách có **một lượt chụp gồm nhiều ảnh**. Admin quản lý gói, khung, filter, sticker và loại hiệu ứng từ giao diện. Giá và quyền của khách được chốt khi tạo đơn.

Hiện tại gói chụp đến từ YAML, còn Web Server và dịch vụ SePay có dữ liệu đơn ở hai SQLite. Thiết kế này thay bản đề xuất database trước đó. [Cấu hình gói hiện tại](../Cuoi_ki/Server_Module/config/config.yaml) · [Lưu trữ Web Server](../Cuoi_ki/Server_Module/server/storage.py) · [Dịch vụ SePay](../ThanhToan_Ref/thanh_toan.py)

**Triển khai hiện tại.** CRUD, tài khoản và báo cáo dùng SQLite của FastAPI. YAML và manifest cấp dữ liệu danh mục ban đầu. Các bảng phiên và đơn cũ còn dùng để tương thích dữ liệu hiện hữu. Dịch vụ SePay giữ nhật ký nhận webhook để FastAPI đồng bộ giao dịch vào báo cáo.

## 1. Các bảng

### 11 bảng nghiệp vụ

| Bảng | Cột chính | Dùng cho |
| --- | --- | --- |
| `packages` | `id`, `code`, `name`, `description`, `price_vnd`, `photo_count`, `status`, `sort_order`, `revision` | CRUD gói. Trạng thái nháp, đang bán hoặc ngừng bán. `revision` giúp phát hiện khách đang xác nhận giá cũ. |
| `effect_types` | `id`, `code`, `name`, `enabled` | CRUD loại filter hoặc sticker, ví dụ màu, mũ, kính. Mã loại ổn định sau khi đưa vào gói đang bán. |
| `catalog_assets` | `id`, `kind`, `effect_type_id`, `name`, `processor_key`, `file_path`, `config_json`, `enabled` | Một danh mục cho khung, filter màu và sticker. `config_json` chứa ô ảnh của khung hoặc thông số neo sticker. Khung để trống loại hiệu ứng. |
| `package_assets` | `package_id`, `asset_id`, `sort_order` | Thêm, gỡ và sắp xếp các lựa chọn trong gói. Khóa chính ghép `(package_id, asset_id)`. |
| `bookings` | `id`, `device_id`, `camera_session_id`, `package_id`, `package_snapshot_json`, `status`, `is_test`, thông tin QR và token đã băm, tiến độ chụp, `capture_style_json`, `layout_json`, đường dẫn JPEG và hạn tải | Một hàng giữ toàn bộ luồng khách, từ QR đến kết quả. Tiến độ gồm số ảnh dự kiến, ảnh đang chụp, mốc đếm ngược và lỗi gần nhất. |
| `photos` | `photo_id`, `booking_id`, `camera_session_id`, `sequence_no`, `command_id`, mốc ACK và upload, `raw_path`, `landmarks_json`, `style_json` | Một hàng cho mỗi ảnh dự kiến. Gộp thông tin lệnh chụp và ảnh đã nhận. Ảnh chụp công cụ Admin ngoài luồng khách có thể để trống `booking_id`. |
| `payment_orders` | `id`, `booking_id`, `provider`, `provider_order_code`, `expected_amount_vnd`, `status`, `expires_at`, `confirmed_at`, `checkout_json` | Gom đơn SePay, PayOS và demo. Giữ mã cũ và dữ liệu tạo QR. Đơn thu độc lập có thể để trống `booking_id`. |
| `payment_transactions` | `id`, `order_id`, `provider`, `account_ref`, `external_transaction_id`, `direction`, `amount_vnd`, `applied_amount_vnd`, `status`, `occurred_at` | Một sổ tiền vào và hoàn tiền. Giao dịch chưa ghép để trống `order_id`. Lưu riêng số tiền thực nhận và phần đã ghi cho đơn. |
| `admin_users` | `id`, `username`, `password_hash`, `role`, `enabled` | Tài khoản Admin, mật khẩu băm và một vai trò trên mỗi tài khoản, ví dụ chủ hệ thống, vận hành hoặc kế toán. |
| `admin_sessions` | `id`, `admin_user_id`, `token_hash`, `expires_at`, `revoked_at` | Đăng nhập, đăng xuất và thu hồi phiên khi khóa tài khoản. API kiểm tra quyền theo vai trò. |
| `events` | `id`, `kind`, `booking_id`, `actor_id`, `dedupe_key`, `detail_json`, `created_at` | Lịch sử phiên, nhật ký sửa giá/quyền, hủy phiên, đối soát và sự kiện kiosk cần chống xử lý trùng. |

### 4 bảng vận hành

| Bảng | Cột chính | Dùng cho |
| --- | --- | --- |
| `devices` | `device_id`, `name`, `last_seen_at`, `status` | Danh sách Pi và trạng thái online của kiosk. |
| `sessions` | `session_id`, `device_id`, `status`, `started_at`, `ended_at` | Phiên camera hiện dùng với Pi, gồm cả công cụ chụp trên Admin. |
| `telemetry` | `device_id`, `metric`, `value`, `recorded_at` | Giữ dữ liệu cảm biến và biểu đồ Admin theo thời hạn lưu. |
| `kiosk_state` | `booking_id`, `screen_key`, `navigation_json`, `updated_at` | Giữ vị trí điều hướng bằng nút kiosk. ID lệnh cần chống lặp được ghi trong `events`. |

Dùng khóa ngoại cho các liên kết giữa bảng, một chỉ mục duy nhất có điều kiện cho phiên đang mở trên mỗi kiosk, và khóa duy nhất `(booking_id, sequence_no)` cho ảnh khách. Lưu giá và số tiền bằng VND nguyên. Lưu thời gian tại server để báo cáo dùng chung một mốc ngày.

## 2. Luồng chụp một lượt

1. Kiosk mở phiên và hiện QR. Khách chọn gói, tạo đơn rồi thanh toán. **Pass test** mở phiên thử với **2 ảnh**. Phiên thường lấy số ảnh từ gói đã chốt.
2. Server chốt hiệu ứng đã chọn vào `bookings.capture_style_json`. Mỗi ảnh có một `sequence_no` trong phiên, một `photo_id` và một `command_id` duy nhất. Server ghi nhận cả ACK từ Pi và ảnh upload. Gửi lại cùng dữ liệu upload cập nhật đúng ảnh đó.
3. Sau lượt chụp, khách xem ảnh, chỉnh sticker, chọn ảnh và khung, rồi tải **một JPEG thành phẩm**. `layout_json` lưu khung và thứ tự ảnh trong các ô. File gốc và JPEG nằm ngoài database. Chỉ lưu đường dẫn và dữ liệu cần để dựng lại.
4. Hết hạn thì thu hồi quyền tải và dọn ảnh theo chính sách lưu. Giữ dữ liệu phiên, doanh thu và nhật ký cần cho Admin.

**Mỗi booking chỉ có một lần bắt đầu lượt chụp.** Sau khi đã bắt đầu, nếu thiết bị gặp lỗi không thể tiếp tục thì ghi trạng thái lỗi để Admin kiểm tra, hủy hoặc đối soát. **Tạo lại photobook** vẫn dùng ảnh đã lưu. Các bảng `capture_batches`, `capture_reviews` và cột `retake_used` được bỏ khỏi thiết kế đích. Thông tin từng shot nằm trong `photos`.

## 3. CRUD gói chụp trên Admin

| Quản lý | Admin thực hiện | Kiểm tra khi lưu |
| --- | --- | --- |
| Gói chụp | Tạo, xem, sửa giá và số ảnh, sắp xếp, công bố, ngừng bán. Xóa gói nháp chưa được dùng. | Gói đang bán có ít nhất một khung và tùy chọn ảnh gốc. Số ô của từng khung trong gói phải nhỏ hơn hoặc bằng số ảnh sẽ chụp. |
| Khung | Thêm hoặc đổi ảnh khung, tên, kích thước và vị trí các ô. | Các ô nằm trong canvas, số ô hợp lệ với gói liên kết. |
| Filter màu và sticker | Thêm tài nguyên, sửa tên, gán loại, cấu hình, bật/tắt, gắn hoặc gỡ khỏi từng gói. | Filter màu dùng thuật toán có sẵn trên server. Sticker có file và thông số neo phù hợp. |
| Loại hiệu ứng | Tạo, xem, đổi tên hoặc ngừng sử dụng nhóm như mũ và kính. | Giữ mã loại đã dùng trong phiên. Nếu cần đổi bản chất của tài nguyên, tạo ID mới cho gói bán sau. |

Khi tạo đơn, lưu vào `package_snapshot_json` tên gói, giá, số ảnh, revision và danh sách ID khung/filter/sticker kèm loại. Mở quyền từ snapshot khi thanh toán thành công. Gói sửa sau đó áp dụng cho đơn mới. Giữ file và cấu hình tài nguyên còn được snapshot tham chiếu. Admin dùng ngừng bán hoặc ẩn thay cho xóa vật lý đối với dữ liệu đã phát sinh đơn.

**Quy tắc sticker.** Một gói có thể chứa nhiều mũ, còn mỗi ảnh chọn tối đa một hiệu ứng trong mỗi loại. Mũ A đổi sang mũ B được. Khách có thể gắn thêm kính vào nhóm kính đang trống nếu gói cho phép. API kiểm tra ID, loại và quyền theo snapshot khi lưu. `photos.style_json` lưu lựa chọn và vị trí sticker, gồm độ lệch theo khuôn mặt lúc chụp và tọa độ chỉnh riêng trên ảnh đã chụp. Ảnh gốc dùng để ghép được lưu riêng với các lựa chọn này.

## 4. Quản trị phiên và doanh thu

- **Phiên và thiết bị.** Tìm theo mã phiên, đơn, kiosk hoặc trạng thái. Xem camera, tiến độ và lỗi từng ảnh. Admin có thể bắt đầu khi đã sẵn sàng, hủy theo trạng thái và ghép lại ảnh thành phẩm. Pass test hiển thị riêng và có nhật ký.
- **Giao dịch.** Chống trùng theo nhà cung cấp, tài khoản nhận và ID giao dịch. Kiểm tra mã đơn, số tiền và thời hạn. Cập nhật đơn và phiên trong cùng transaction SQLite. Chuyển thiếu, chuyển thừa, sai mã và đến muộn hiển thị để đối soát. Hoàn tiền đã thực hiện được ghi thành dòng tiền ra có tham chiếu và người xác nhận.
- **Báo cáo.** Tiền thực nhận lấy từ giao dịch vào đã xác thực. Doanh thu bán gói lấy phần đã ghi cho đơn hợp lệ. Hoàn tiền hiển thị riêng và được trừ khi tính số ròng. Tách đơn demo, tiền thừa, tiền đến muộn và chưa ghép. Admin lọc theo thời gian, kiosk, gói, nhà cung cấp và xuất CSV từ cùng phép tính. Trạng thái hủy phiên và số tiền đã thu được theo dõi riêng.
- **Quyền Admin.** Tài khoản dùng mật khẩu băm và phiên đăng nhập có hạn. Kiểm tra quyền tại API khi sửa gói, điều khiển phiên hoặc đối soát. Nhật ký ghi người thao tác, đối tượng và thời điểm.

## 5. Chuyển từ hệ thống hiện tại

1. Sao lưu hai SQLite và kho ảnh. Tạo migration trên bản sao, nhập gói từ YAML và tài nguyên từ manifest. Giữ ID và mã đơn đang dùng.
2. Ghép đơn SePay theo `booking_id` và mã đơn nhà cung cấp. Dữ liệu trùng cần hợp nhất, dữ liệu thiếu bằng chứng giao dịch vào danh sách đối soát. Dịch vụ `payment/` có thể giữ URL webhook hiện tại và chuyển sự kiện đã xác thực vào FastAPI. Luồng tạo, tra cứu và xác nhận đơn cùng dùng SQLite chung.
3. Với phiên cũ từng chụp lại, chuyển bộ ảnh gắn với bố cục hoặc JPEG đã lưu. Giữ bản sao database cũ để đối chiếu các lượt còn lại. Giữ cả tọa độ sticker kiểu cũ và độ lệch tương đối. Chờ các phiên đang chụp hoặc ghép xong trước khi chuyển.
4. Triển khai đăng nhập Admin, CRUD danh mục và báo cáo. Kiểm tra từ quét QR đến tải JPEG, sửa gói khi khách đã tạo đơn, webhook gửi lại, Pass test 2 ảnh và mất kết nối Pi. Giữ API chụp/upload và topic MQTT hiện tại cho Pi.

SQLite dùng file cục bộ, khóa ngoại, WAL và transaction ngắn. Kiểm chứng restore cả database lẫn kho ảnh trước khi chuyển sang bản chính.
