# Kế hoạch hình, bảng và dữ liệu minh họa

## Sơ đồ và bảng đã đưa vào bản Markdown

| Mục | Vị trí | Nội dung cần đọc được | Nguồn |
| --- | --- | --- | --- |
| Hình 1. Kiến trúc tổng thể | `3.1 | Camera và GPIO, máy chủ, MQTT, LCD, web khách, Admin, SQLite và ranh giới thanh toán | Hai module Server/Pi, dịch vụ thanh toán. Đã có Mermaid |
| Hình 2. Trạng thái phiên khách | `3.2 | Chờ thanh toán, chụp, xem lại, chỉnh sửa, hoàn tất và nhánh lỗi | Trạng thái booking trong `storage.py` và điều phối trong `main.py`. Đã có Mermaid |
| Hình 3. Trình tự một phiên | `3.3 | Hai loại QR, đối chiếu, MQTT chụp, tải JPEG và nhận ZIP | Các route và luồng Pi/Server/SePay. Đã có Mermaid |
| Hình 4. Quá trình ghép ảnh | `4.3 | Ảnh gốc, bố cục, filter, mốc mặt, cắt ô, khung và đóng gói | `image_processing.py`, `face_overlays.py`, `photo_layout.py`. Đã có Mermaid |
| Bảng 1–5 và công thức (1)–(4) | Chương 2–4 | So sánh phương thức, định danh, giao thức, cử chỉ, gói, hình học ghép ảnh | Cấu hình và code, nguồn gốc công nghệ ở [REFERENCES.md](REFERENCES.md) |
| Bảng 6–8 và công thức (5) | Chương 5 | Thiết lập, kết quả và phương án đo cử chỉ | [PROJECT_FACTS.md](PROJECT_FACTS.md), phép thử T01–T03 |

## Hình cần thu từ hệ thống

| Tên dự kiến | Vị trí chèn | Nội dung cần thể hiện | Nguồn hoặc dữ liệu cần thu |
| --- | --- | --- | --- |
| Hình 5. Màn hình LCD của trạm | Cuối `4.4, sau đoạn LCD | Nhìn rõ khu vực ảnh, tài nguyên đang được trỏ và nhãn thao tác. Có thể ghép hai trạng thái xem lại và chọn khung | Chụp trực tiếp LCD Waveshare 480 × 320 trên Pi, dùng ảnh thử có đồng ý. Ghi cấu hình Pi, camera và phiên bản ứng dụng |
| Hình 6. Mở phiên từ điện thoại | Cuối `4.4, sau đoạn ứng dụng | Quét, chọn gói, xác nhận thanh toán và lựa chọn tài nguyên. Chú thích rõ trạng thái dùng dữ liệu thử | Ảnh app hoặc web khách chạy cùng Server. Cắt hoặc che QR dùng được, token, địa chỉ mạng cá nhân và tài khoản nhận tiền |
| Hình 7. Gói kết quả của một lượt | Sau Bảng 7 ở `5.2 | Ảnh photobook và danh sách tệp ZIP, số ảnh được dùng trong khung và số ảnh gốc trong ZIP | Xuất một lượt bằng ảnh tổng hợp hoặc ảnh có đồng ý. Ghi khung, số ô và số JPEG |
| Biểu đồ 1. Phân bố độ trễ thao tác | `5.3, sau Bảng 8 khi đủ dữ liệu | Trung vị và phân vị 95 theo điều kiện, có số mẫu và đơn vị mili giây | Log có mốc thời gian từ Pi, Server và giao diện. Ghi điều kiện mạng, camera và chế độ preview |
| Biểu đồ 2. Ma trận nhầm lẫn cử chỉ | `5.3, sau phần chỉ số khi đủ dữ liệu | Nhãn dự định, nhãn/sự kiện ghi nhận, lớp không thao tác và điều kiện ánh sáng | Bộ thử có nhãn, quy ước ghép theo thời gian và sự đồng ý của người tham gia |

Hình 5–7 và hai biểu đồ đang chờ dữ liệu. Khi bổ sung, dẫn hình tại đoạn phân tích liên quan, ghi rõ môi trường thử và dùng ảnh có tỷ lệ đúng. Biểu đồ cần cỡ mẫu và đơn vị. Ảnh chụp màn hình minh họa thao tác. Dữ liệu đo theo thời gian dùng để đánh giá tốc độ và độ ổn định.
