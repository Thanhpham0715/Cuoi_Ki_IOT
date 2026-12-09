# Quy chuẩn viết báo cáo Smart Photobooth

## Hai tài liệu tham khảo về cách trình bày

| Tài liệu đã đọc | Điểm nên vận dụng | Điểm cần cải thiện khi áp dụng |
| --- | --- | --- |
| `báo cáo hệ thống iot.docx`, bản trong `report_thamkhao/`. Đề tài thiết bị hỗ trợ người khiếm thị. | Bắt đầu từ tình huống người dùng, đi qua sơ đồ khối, thiết bị và giao thức rồi mới giải thích thuật toán và tích hợp. Dùng sơ đồ kết nối và bảng dữ liệu giao thức để độc giả theo dõi đường truyền. | Một số đoạn dựa nhiều vào danh sách. Phần kết quả chủ yếu minh họa chức năng nên cần nêu điều kiện kiểm thử và giới hạn của từng ảnh minh họa. Chuẩn hóa tên và cách dẫn hình trong nội dung. |
| `BaoCaoDSS (1).docx`, bản tìm thấy trong thư mục Downloads theo tên `BaoCaoDSS.docx`. Đề tài tinh chỉnh mô hình ngôn ngữ cho hệ gợi ý. | Định nghĩa đầu vào, đầu ra và ký hiệu trước khi viết thuật toán. Đặt cấu hình và tiêu chí đánh giá trước phần kết quả. Giải thích tác động của kích thước mẫu lên khả năng khái quát. | Một số chú thích hình thiếu số và một số đoạn giải thích lẫn ghi chú biên tập. Giữ riêng phương pháp, kết quả và bàn luận. Chỉ dùng chỉ số phù hợp với bài toán và dữ liệu thật. |

## Cách viết cho đề tài

Trình bày mỗi cơ chế theo thứ tự vấn đề, lựa chọn thiết kế, triển khai và hệ quả. Chẳng hạn, giải thích vì sao luồng ảnh và luồng điều khiển có yêu cầu khác nhau trước khi giới thiệu MQTT và WebSocket. Chỉ đưa tên hàm hoặc tệp vào chỗ cần truy vết. Giải nghĩa chữ viết tắt ở lần xuất hiện đầu tiên và dùng thống nhất “phiên khách”, “phiên camera”, “lượt chụp”, “ảnh gốc”, “ảnh ghép” và “ghi nhận thanh toán”.

Viết phần kết quả theo trình tự thiết lập, dữ liệu, quan sát, diễn giải và giới hạn. Ghi nhãn số từ cấu hình, kết quả kiểm thử tự động, kết quả thử tích hợp cục bộ và thông số thiết bị do nhà sản xuất công bố. Chỉ đánh giá độ chính xác, độ trễ hoặc khả năng triển khai ngoài phòng thử khi có phép đo tương ứng. Hình và bảng có chú thích, được dẫn trong văn bản và trả lời một câu hỏi kỹ thuật. Công thức có ký hiệu, đơn vị hoặc điều kiện áp dụng.

Trích nguồn kỹ thuật theo thứ tự xuất hiện bằng chỉ mục IEEE trong [REFERENCES.md](REFERENCES.md). Dùng [PROJECT_FACTS.md](PROJECT_FACTS.md) để truy lại kết luận về mã nguồn và kiểm thử. Hai tài liệu mẫu là nguồn tham khảo phương pháp trình bày của hồ sơ biên tập này.
