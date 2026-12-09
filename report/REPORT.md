# Thiết kế và triển khai hệ thống Smart Photobooth ứng dụng IoT và thị giác máy tính

## Tóm tắt

Đề tài xây dựng trạm chụp ảnh tự phục vụ kết hợp Raspberry Pi, máy chủ xử lý ảnh và ứng dụng khách đa nền tảng. Khách quét mã QR mở phiên, chọn gói, thanh toán và điều khiển lượt chụp. Máy chủ thực hiện suy luận cử chỉ, đối chiếu đơn và ghép số ảnh phù hợp với số ô của khung. Dữ liệu điều khiển truyền qua MQTT, khung xem trực tiếp qua WebSocket và ảnh chụp qua HTTP. Kịch bản cục bộ dùng webhook tự tạo và camera giả đã khóa phiên chưa xác nhận và tạo ZIP gồm tám JPEG gốc cùng một photobook. Bộ kiểm thử hiện hành đạt 40 trên 43 ca, với các sai lệch ở nhánh xác nhận mô phỏng và dữ liệu giả lập của một ca cử chỉ. Độ chính xác cử chỉ, độ trễ trên Raspberry Pi và giao dịch ngân hàng thực tế vẫn cần đánh giá riêng.

**Từ khóa** — Photobooth, Raspberry Pi, IoT, MQTT, nhận dạng cử chỉ, ghép ảnh, thanh toán QR.

## 1. Giới thiệu

### 1.1. Bối cảnh và bài toán

Một trạm chụp ảnh tự phục vụ phải đồng thời tiếp nhận thao tác của khách, điều khiển camera và bảo toàn dữ liệu của từng lượt. Khách đứng trước camera có thể cần đổi hiệu ứng hoặc bắt đầu chụp từ xa, trong khi việc chọn ảnh cho từng ô đòi hỏi xem và xác nhận rõ ràng. Một thao tác mang ý nghĩa chuyển ảnh ở màn hình xem lại có thể dẫn đến chọn nhầm hiệu ứng nếu hệ thống sử dụng cùng một cách diễn giải trong mọi trạng thái. Tương tự, nút bắt đầu chỉ có giá trị khi thiết bị sẵn sàng và phiên đã được thanh toán đúng quy định.

Bài toán được mô hình hóa thành một quy trình có trạng thái. Đầu vào gồm hình ảnh camera, thao tác khách, sự kiện GPIO và kết quả đối chiếu thanh toán. Đầu ra là bộ ảnh thuộc đúng phiên, ảnh ghép theo mẫu được chọn và quyền tải có thời hạn. Vì nhiều giao diện cùng tham gia, máy chủ cần kiểm tra mọi yêu cầu thay đổi trạng thái ngay cả khi giao diện đã khóa những nút không hợp lệ.

### 1.2. Mục tiêu và phạm vi

Mục tiêu thứ nhất là duy trì một quy trình từ mở phiên đến nhận ảnh trên màn hình tại chỗ và điện thoại. Mục tiêu thứ hai là dùng cử chỉ cho các thao tác ngắn trước khi chụp và khi xem lại, đồng thời hỗ trợ thao tác chính xác bằng cảm ứng, nút vật lý tùy cấu hình hoặc ứng dụng khách. Mục tiêu thứ ba là tách phần điều khiển thời gian thực khỏi phần thanh toán và lưu trữ, để từng cơ chế có thể kiểm tra lỗi độc lập.

Phạm vi gồm nguyên mẫu Raspberry Pi kết nối máy chủ trong mạng cục bộ, màn hình cảm ứng LCD 480 × 320, kiosk web, ứng dụng Expo và giao diện quản trị. Báo cáo xem xét các câu hỏi liệu phiên chưa xác nhận có bị chặn, chuỗi tám ảnh có thể tạo đúng tệp kết quả và cử chỉ được giới hạn theo giai đoạn ra sao. Các nội dung cần khảo sát tiếp gồm độ ổn định trên thiết bị thật, độ chính xác cử chỉ trên người dùng và khả năng vận hành thanh toán trong môi trường thật. Bản đánh giá chốt theo mã nguồn trong workspace ngày 07/12/2026, gồm cả thay đổi cục bộ đang phát triển. Bằng chứng cho từng nhận định được lưu ở [PROJECT_FACTS.md](PROJECT_FACTS.md).

## 2. Cơ sở kỹ thuật

### 2.1. Theo dõi tay, nhận dạng cử chỉ và mốc khuôn mặt

MediaPipe Hands mô tả quy trình dùng bộ phát hiện lòng bàn tay để xác định vùng quan tâm, sau đó dự đoán các mốc trong vùng đó [1]. Thiết kế này giảm lượng thông tin cần xử lý ở bước ước lượng vị trí khớp. Nghiên cứu về bộ nhận dạng cử chỉ tương ứng giải thích cách sử dụng thông tin hình học của bàn tay cùng bộ phân lớp để tạo dự đoán cử chỉ [2]. Đồ án sử dụng MediaPipe Gesture Recognizer ở chế độ video [3]. Mỗi kết quả gồm nhãn và điểm tin cậy, được đưa vào bộ điều khiển để quyết định thời điểm phát lệnh. Điểm tin cậy giúp đặt ngưỡng xử lý, còn độ chính xác vận hành cần đo qua các lần thực hiện có nhãn đối chiếu.

MediaPipe Face Landmarker cung cấp các mốc khuôn mặt [4]. Các vị trí mắt và những mốc neo liên quan hỗ trợ đặt kính, mũ hoặc sticker theo tỷ lệ và hướng nghiêng. Điều chỉnh theo mốc hỗ trợ khuôn mặt đổi vị trí và kích thước giữa các ảnh. Khi người chụp nghiêng mạnh, kính che mốc hoặc ảnh thiếu sáng, sai lệch ở khâu định vị sẽ ảnh hưởng trực tiếp đến vị trí sticker.

Cử chỉ rời rạc cần cơ chế giữ và nhả để hạn chế thao tác lặp. Với thao tác phóng to bằng khoảng cách hai ngón ở luồng độc lập, hệ thống dùng bộ lọc 1 € [5]. Bộ lọc này thay đổi tần số cắt theo tốc độ biến thiên. Ở tốc độ thấp, tần số cắt nhỏ giúp giảm rung. Khi tín hiệu biến thiên nhanh, tần số cắt tăng để phản hồi kịp thao tác. Phóng to bằng cử chỉ được giới hạn trong luồng độc lập. Bộ điều phối cử chỉ của phiên khách tắt chức năng này.

### 2.2. Giao thức, giao dịch và lựa chọn công nghệ

MQTT tổ chức truyền thông theo mô hình xuất bản và đăng ký qua máy môi giới. Mức chất lượng dịch vụ (Quality of Service, QoS) 0 phù hợp với dữ liệu định kỳ có thể cập nhật bằng mẫu mới. QoS 1 ưu tiên khả năng giao bản tin và có thể giao lặp [6]. Do đó, lệnh thiết bị cần mã định danh và kiểm soát lặp ở tầng ứng dụng. WebSocket mở kênh hai chiều trên một kết nối, phù hợp với việc gửi khung JPEG và trả kết quả phân tích liên tục [7]. HTTP được sử dụng cho thao tác có tài nguyên và phản hồi xác định như tạo phiên, tải ảnh gốc lên, lưu bố cục và tải ZIP. SQLite cung cấp giao dịch nguyên tử để cập nhật đơn và trạng thái đồng bộ trong từng cơ sở dữ liệu [8]. Hệ thống cần đối chiếu riêng giữa hai cơ sở dữ liệu của máy chủ và dịch vụ thanh toán.

*Bảng 1. Lựa chọn tương tác và xử lý theo nhiệm vụ.*

| Nhu cầu | Cách tiếp cận trong đề tài | Chi phí hoặc điều kiện |
| --- | --- | --- |
| Điều khiển từ vị trí đứng chụp | Nhận dạng tay từ khung camera, xác nhận qua nhiều khung | Phụ thuộc góc nhìn, ánh sáng và tốc độ khung |
| Chọn chính xác ảnh hoặc tài nguyên | Danh sách ảnh thu nhỏ, chỉ báo đang chọn, nút/cảm ứng và app | Cần đồng bộ lựa chọn qua máy chủ |
| Giữ luồng xem trực tiếp nhẹ | Xem trước độ phân giải thấp, xử lý tập trung tại máy chủ | Phụ thuộc mạng và tài nguyên máy chủ |
| Giữ chất lượng ảnh tải về | Chụp riêng, gửi JPEG qua HTTP, ghép theo bố cục | Cần lưu trữ và xử lý nhiều ảnh mỗi lượt |

Bảng 1 cho thấy phương thức tương tác được chọn theo yêu cầu chính xác và vị trí của người dùng. Chi phí mạng của xử lý tập trung được giới hạn bằng cách tách khung xem trước khỏi ảnh chụp và không chuyển tệp ảnh qua môi giới MQTT.

## 3. Phân tích và thiết kế

### 3.1. Phân rã thành phần và giao tiếp

Raspberry Pi quản lý camera USB và ngoại vi qua chân GPIO, tức các chân vào ra đa dụng. Máy chủ FastAPI thực hiện suy luận, duy trì trạng thái có thẩm quyền của phiên, tiếp nhận ảnh và phục vụ giao diện. Môi giới MQTT định tuyến trạng thái thiết bị, sự kiện nút, lệnh LED và lệnh chụp theo thiết bị. Dịch vụ thanh toán duy trì cơ sở dữ liệu đơn riêng và cung cấp API nội bộ cho máy chủ Photobooth. Các thành phần và kênh giao tiếp được thể hiện ở Hình 1.

```mermaid
flowchart LR
    DEV[Camera USB và GPIO] --- PI[Raspberry Pi]
    PI <-->|Điều khiển và trạng thái MQTT| MQ[Môi giới MQTT]
    MQ <-->|MQTT| SV[Máy chủ FastAPI]
    PI <-->|JPEG và kết quả qua WebSocket| SV
    PI -->|JPEG gốc qua HTTP| SV
    UI[LCD Tkinter và kiosk web] <-->|HTTP| SV
    EX[Ứng dụng Expo và web khách] <-->|HTTP| SV
    AD[Web quản trị] <-->|HTTP| SV
    SV --> STORE[(SQLite và tệp ảnh)]
    SV <-->|API nội bộ HTTP loopback| PAY[Dịch vụ thanh toán]
    SEP[SePay] -->|Webhook qua đường dẫn công khai| PAY
    PAY --> PDB[(SQLite đơn thanh toán)]
```

*Hình 1. Kiến trúc Smart Photobooth và các kênh giao tiếp.*

Luồng MQTT điều khiển có thể hoạt động song song với quá trình truyền ảnh. Khi nhận lệnh, Pi xử lý yêu cầu chụp và gửi ảnh qua một kênh riêng, giúp máy chủ phân biệt việc thiết bị đã nhận lệnh với việc ảnh thực sự đã được lưu. Ở phía khách, các giao diện đọc cùng một trạng thái nghiệp vụ bằng HTTP. Điều này cho phép điện thoại tiếp tục theo dõi phiên trong khi màn hình LCD hiển thị tiến độ tại chỗ.

### 3.2. Mô hình dữ liệu và máy trạng thái

Mô hình lưu trữ tách người dùng ẩn danh, kết nối vật lý, lượt chụp và ảnh. Booking là phạm vi thanh toán và tải về. Phiên camera biểu diễn phiên làm việc của thiết bị. Một lần chụp lại tạo lượt mới, vì vậy đối chiếu về ảnh phải thông qua `batch_id` và phiên khách đang sở hữu lượt đó.

*Bảng 2. Định danh, vai trò và quy tắc dữ liệu.*

| Định danh | Đại diện | Công dụng |
| --- | --- | --- |
| `device_id` | Raspberry Pi/kiosk | Định tuyến MQTT, gắn trạng thái và lệnh với đúng thiết bị |
| `booking_id` | Phiên khách | Sở hữu mã truy cập, gói thanh toán và kết quả cuối |
| `session_id` | Phiên camera | Ghép luồng camera với lệnh và ảnh tải lên |
| `batch_id` | Lượt chụp | Nhóm tám ảnh và phân biệt lượt chụp lại |
| `photo_id` | Ảnh đơn | Kiểm tra quyền dùng ảnh và dựng thứ tự các ô |
| Mã đơn thanh toán | Đơn do cổng thanh toán quản lý | Đối chiếu trạng thái và liên kết về booking |

Bảng 2 phản ánh cách hệ thống cô lập các tài nguyên cùng tồn tại. Chẳng hạn, hai ảnh trên cùng Pi có thể thuộc các lượt khác nhau. Kiểm tra `photo_id` cùng `session_id` và `batch_id` giúp ngăn việc dùng nhầm ảnh khi khách chỉnh khung sau một lượt chụp lại.

```mermaid
flowchart LR
    C[created] --> P[payment_pending]
    P -->|Đã xác nhận| R[ready_to_capture]
    R --> S[capturing]
    S --> V[capture_review]
    V -->|Chụp lại nếu còn lượt| S
    V -->|Dùng bộ ảnh| E[editing]
    E --> G[rendering]
    G --> D[completed]
    G -->|Dựng ảnh lỗi| RF[render_failed]
    RF -->|Thử dựng lại| G
    S -->|Lượt chụp lỗi| F[capture_failed]
```

*Hình 2. Các trạng thái chính của phiên khách. Sơ đồ thể hiện đường đi nghiệp vụ và hai nhánh lỗi tiêu biểu.*

Ở Hình 2, một phiên chỉ vào `capturing` sau bước kiểm tra trạng thái thanh toán và khả năng nhận lệnh của thiết bị. Bước `capture_review` là ranh giới giữa thu ảnh và biên tập. Ở `completed`, máy chủ đặt hạn giữ kết quả là 60 giây theo cấu hình hiện tại. Tác vụ dọn dẹp chạy định kỳ mỗi 5 giây. Mã QR mở phiên có hạn 600 giây và token khách có hạn cấu hình 86.400 giây sau khi đổi mã. Thời hạn của từng tài nguyên được kiểm tra theo mục đích sử dụng. Một token khách còn hiệu lực vẫn chịu giới hạn giữ tệp kết quả.

### 3.3. Luồng tuần tự từ QR đến bàn giao

Kiosk lấy URL mở phiên và hiển thị QR. Khách đổi mã một lần để nhận quyền truy cập phiên. Sau khi chọn gói, dịch vụ thanh toán tạo một QR riêng cho giao dịch. Máy chủ nhận trạng thái đã đối chiếu trước khi cho phép chụp. Hình 3 theo dõi một phiên đi hết đường xử lý thành công.

```mermaid
sequenceDiagram
    participant K as Kiosk/LCD
    participant G as Khách/App hoặc Web
    participant S as Máy chủ Photobooth
    participant T as Thanh toán/SePay
    participant P as Raspberry Pi
    K->>S: Tạo phiên khách
    S-->>K: URL và QR mở phiên
    G->>S: Đổi mã QR và chọn gói
    S->>T: Tạo đơn nội bộ
    T-->>S: Mã đơn và URL QR thanh toán
    S-->>G: Hiển thị QR thanh toán
    T->>T: Kiểm tra thông báo giao dịch
    S->>T: Đọc và đối chiếu trạng thái đơn
    G->>S: Bắt đầu chụp
    loop Tám lần chụp
        S->>P: Lệnh capture qua MQTT
        P->>S: JPEG gốc qua HTTP và trạng thái MQTT
    end
    S-->>G: Bộ ảnh để xem lại
    G->>S: Xác nhận bộ ảnh, lưu bố cục và dựng kết quả
    S-->>G: Ảnh ghép, ZIP và thời hạn tải
```

*Hình 3. Trình tự trao đổi giữa kiosk, khách, máy chủ, dịch vụ thanh toán và Pi.*

Giao diện tại chỗ cũng có thể chọn gói và khởi động thao tác có quyền trong phiên. Mã QR truy cập dùng để cấp quyền theo phiên. Mã QR thanh toán mang thông tin đối chiếu giao dịch. Khi khách quét mã truy cập bằng camera điện thoại, đường dẫn web dự phòng cho phép tiếp tục luồng mà không cần cài app.

## 4. Triển khai

### 4.1. Truyền hình ảnh, điều khiển IoT và chụp theo lượt

Pi mở camera qua OpenCV và gửi cặp bản tin siêu dữ liệu và JPEG trên WebSocket `/ws/frames` sau khi gửi bản tin xác thực ban đầu. Mỗi khung có định danh phiên và định danh khung. Pi đợi kết quả của khung đã gửi trước khi chuyển lượt gửi, còn máy chủ giữ bộ đệm khung mới gần đây cho chức năng xem trực tiếp. Với đường truyền kiểu gửi–đợi, thời gian phản hồi dài sẽ làm giảm tốc độ cấp khung cho suy luận dù camera vẫn có thể đọc khung nhanh hơn. Việc giảm kích thước ảnh xem trước hạn chế chi phí mã hóa và truyền. Pi yêu cầu 480 × 360 ở mức JPEG 55 và nhịp gửi tối đa theo cấu hình 8 khung/giây. Chế độ ảnh chụp yêu cầu 1920 × 1080 và mức JPEG 90. Giá trị kích thước mà driver thực sự trả về còn phụ thuộc camera, định dạng và chế độ được thiết bị hỗ trợ. OpenCV hỗ trợ giải mã từ bộ nhớ và mã hóa JPEG theo tham số chất lượng [9].

*Bảng 3. Dữ liệu và cơ chế giao tiếp tại thiết bị.*

| Kênh | Dữ liệu hoặc endpoint | Cơ chế phía ứng dụng |
| --- | --- | --- |
| WebSocket | `/ws/frames`, metadata, JPEG và kết quả phân tích | Liên kết từng ảnh với phiên đang hoạt động, trả trạng thái điều khiển |
| MQTT | `photobooth/{device_id}/status`, `sensor/light`, `led/set`, `led/status`, `device/ack`, `button` | Heartbeat, đo sáng, điều khiển LED và thao tác nút theo thiết bị |
| MQTT | `photobooth/{device_id}/camera/capture` và `camera/status` | Lệnh và trạng thái có `command_id`, QoS 1, kiểm tra lệnh quá hạn hoặc lặp |
| HTTP | `POST /api/v1/photos` | Tải ảnh chụp kèm phiên và định danh ảnh để máy chủ đối chiếu |

Tên `photobooth/{device_id}/` là tiền tố chung của các topic MQTT trong Bảng 3. Trạng thái kết nối có thông điệp giữ lại và bản tin mất kết nối Last Will and Testament (LWT) để môi giới báo mất thiết bị. Pi kiểm tra thời hạn, bỏ lệnh giữ lại và khử lặp lệnh bằng bộ nhớ trong tiến trình. Cơ chế này giới hạn tác động của giao lặp QoS 1 trong một lần chạy. Sau khi tiến trình khởi động lại, bộ nhớ khử lặp được tạo mới. Pi có thể giữ ảnh chụp để đồng bộ lại trong trường hợp tải lên chưa thành công. Máy chủ vẫn áp dụng hạn của lượt và xác minh liên kết ảnh để xử lý sự kiện đến trễ.

Trước khi bắt đầu, máy chủ kiểm tra trạng thái broker, phiên camera còn hoạt động và có khung từ đúng thiết bị trong 10 giây gần nhất. Với nhánh SePay, hồ sơ đơn phải có trạng thái `confirmed`. Mỗi ảnh được đếm ngược 3 giây, cấp `photo_id` và `command_id`, rồi mới gửi lệnh. Bộ điều phối chỉ tiến sang ảnh tiếp theo khi nhận trạng thái camera `completed` đúng lệnh và tìm thấy ảnh đã lưu tương ứng. Hạn cấu hình cho mỗi lần chờ là 60 giây. Khi đủ tám ảnh, phiên chuyển sang xem lại. Khách có tối đa một lượt chụp lại toàn bộ. Mốc quyết định mặc định là 30 giây. Bố cục dựa trên lượt đang được giữ sau khi xác nhận hoặc hết thời hạn xem lại.

### 4.2. Suy luận và điều phối cử chỉ

Máy chủ giải mã khung, chuyển dữ liệu sang định dạng ảnh của MediaPipe và gọi mô hình ở chế độ video với dấu thời gian tăng đơn điệu. Kết quả thô được đưa qua bộ khử dội cử chỉ. Khi cùng nhãn đạt ngưỡng đủ số khung, bộ điều khiển phát một sự kiện. Cử chỉ đã kích hoạt cần được nhả theo quy tắc giữ–nhả trước khi lặp, đồng thời chịu một khoảng chờ giữa các sự kiện. Với $N$ khung hợp lệ liên tiếp ở tần số quan sát đều $f$, phương trình (1) xấp xỉ thời gian từ khung hợp lệ đầu đến khung đủ điều kiện.

$$
T_{\mathrm{giu}} \approx \frac{N-1}{f}.
\tag{1}
$$

Phương trình (1) biểu diễn thời gian thu khung cho bước giữ, tính bằng giây khi $f$ đo theo khung/giây. Với 8 khung/giây giả định, bốn khung cách nhau khoảng 0,375 giây từ khung đầu đến khung thứ tư, còn tám khung cách nhau khoảng 0,875 giây. Đây là ví dụ tính theo nhịp đều, chưa gồm thời gian phát hiện, khoảng chờ giữa lệnh, mạng và cập nhật giao diện. Thiếu khung hợp lệ làm tăng thời gian xác nhận, do đó ngưỡng theo số khung có thể tạo trải nghiệm khác nhau giữa các cấu hình.

*Bảng 4. Cử chỉ và điều kiện tác động theo giai đoạn.*

| Giai đoạn | Cử chỉ | Hành động hoặc giới hạn |
| --- | --- | --- |
| Trước chụp | `Open_Palm` | Kích hoạt điều khiển. Ngưỡng kích hoạt cấu hình 0,5 |
| Trước chụp | `Victory`, `Pointing_Up`, `Thumb_Up` | Đổi filter tiến/lùi, yêu cầu bắt đầu chụp. Ngưỡng chung 0,6, giữ 4 khung, nhả 5 khung, khoảng chờ 0,8 giây |
| Đếm ngược luồng độc lập | `Closed_Fist` | Hủy lệnh đang đếm ngược của bộ điều khiển cử chỉ độc lập |
| Xem lại | `Victory`, `Pointing_Up`, `Thumb_Up` | Chuyển ảnh kế, ảnh trước hoặc xác nhận qua điều hướng kiosk. Ngưỡng 0,7, giữ 8 khung, nhả 5 khung, khoảng chờ 1,2 giây |
| Chỉnh photobook | Cảm ứng, nút cấu hình hoặc app | Chọn khung, ảnh từng ô, filter và sticker theo quyền của gói |

Bảng 4 dùng cùng ba nhãn ở hai giai đoạn với tập hành động khác nhau. Máy chủ đặt lại ngữ cảnh cử chỉ khi thiết bị chuyển phiên hoặc phiên khách chuyển giai đoạn. Sau khi suy luận, máy chủ đọc lại trạng thái hiện hành trước khi áp dụng kết quả. Cách kiểm tra này giảm trường hợp khung được xử lý ở giai đoạn cũ nhưng đến sau thao tác đã thực hiện trên điện thoại. Trong phiên khách, quy trình chụp hàng loạt chịu trách nhiệm đếm ngược. Ở luồng độc lập, bộ lọc 1 € làm mượt tỷ lệ dùng cho phóng to [5]. Tần số cắt $f_c=f_{\min}+\beta|\hat{v}|$ tăng theo tốc độ thay đổi đã làm mượt $\hat{v}$. Với khoảng thời gian lấy mẫu $\Delta t$, trọng số mẫu mới là $\alpha=\Delta t/(\Delta t+1/(2\pi f_c))$. Trọng số nhỏ ổn định tín hiệu lúc tay gần như đứng yên, còn trọng số tăng khi hai ngón di chuyển nhanh.

### 4.3. Xử lý ảnh, đặt sticker và ghép khung

Ảnh gốc là JPEG được Pi tải lên trước khi áp hiệu ứng cho photobook. Sau khi khách chọn khung, máy chủ kiểm tra số ô và tính duy nhất của các ảnh, quyền sử dụng theo gói và sự liên kết với lượt được giữ. Filter màu thay đổi giá trị điểm ảnh, với một số hiệu ứng dùng bảng tra để ánh xạ nhanh các mức màu. Sticker khuôn mặt cần kết quả định vị trước khi quay và trộn ảnh. Hình 4 thể hiện cách bố cục đi từ lựa chọn của người dùng đến tệp tải về.

```mermaid
flowchart LR
    RAW[Ảnh JPEG gốc của lượt] --> SEL[Kiểm tra quyền gói và ảnh từng ô]
    DRAFT[Mẫu khung và lựa chọn từng ô] --> SEL
    SEL --> IMG[Giải mã ảnh]
    IMG --> FILTER[Áp filter]
    IMG --> FACE[Tính mốc và chuẩn bị sticker nếu chọn]
    FILTER --> OVL[Hòa trộn sticker nếu chọn]
    FACE --> OVL
    OVL --> SLOT[Cắt theo tỷ lệ và đổi kích thước ô]
    SLOT --> CMP[Ghép lớp khung]
    CMP --> VIEW[Ảnh xem trước hoặc photobook JPEG]
    RAW --> ZIP[ZIP theo phiên khi hoàn tất]
    VIEW -->|Photobook cuối| ZIP
```

*Hình 4. Quy trình tạo ảnh xem trước và tạo kết quả photobook.*

Với ô đích có kích thước $w_t \times h_t$ và ảnh nguồn $w_s \times h_s$, phương trình (2) cho hệ số phủ tương đương với cách cắt giữa để lấp đầy ô.

$$
s=\max\left(\frac{w_t}{w_s},\frac{h_t}{h_s}\right).
\tag{2}
$$

Theo (2), phần vượt ra khỏi kích thước đích được cắt đối xứng. Mã thực tế tính vùng cắt theo tỷ lệ khung trước rồi đổi kích thước. Cách này giữ đúng tỷ lệ, đồng thời có thể làm mất nội dung sát mép khi ảnh nguồn khác tỷ lệ ô. Với sticker, mốc chuẩn hóa được quy đổi ra tọa độ điểm ảnh. Hai mốc mắt có tọa độ $p_l=(x_l,y_l)$ và $p_r=(x_r,y_r)$ xác định góc đường mắt theo phương trình (3).

$$
\theta = \operatorname{atan2}(y_r-y_l, x_r-x_l).
\tag{3}
$$

Phương trình (3) cho hướng tham chiếu của sticker. Siêu dữ liệu từng sticker quy định mốc neo, kích thước tương đối, độ lệch và hiệu chỉnh góc. Sau khi quay và tịnh tiến ảnh sticker, bộ xử lý giới hạn miền trộn trong vùng giao của sticker và ảnh nền. Phương trình (4) xác định giá trị kênh màu $C$ khi hệ số alpha $\alpha$ thuộc đoạn $[0,1]$.

$$
C_{\mathrm{ra}} = \alpha C_{\mathrm{sticker}} + (1-\alpha)C_{\mathrm{nen}}.
\tag{4}
$$

Phương trình (4) giữ ảnh nền tại điểm hoàn toàn trong suốt và dùng màu sticker tại điểm hoàn toàn đục. Sau khi ghép các ô, hệ thống áp lớp khung và mã hóa JPEG. Xem trước bản nháp trả ảnh thu gọn và cho phép chỉnh tiếp. Lần dựng cuối tạo `photobook.jpg` và ZIP chứa ảnh ghép cùng toàn bộ tám JPEG gốc của lượt được dùng, kể cả ảnh khách không đưa vào khung. Máy chủ lưu thời hạn và kiểm tra quyền khi tải. Tác vụ dọn dẹp xét đường dẫn đang được giữ cho yêu cầu tải đang chạy.

### 4.4. Giao diện khách, LCD và quản trị

Màn hình Waveshare 3,5 inch (C) có độ phân giải 480 × 320 và dùng cảm ứng điện trở [10]. Giao diện Tkinter chạy toàn màn hình và dùng Pillow để hiển thị ảnh. Phần chọn tài nguyên được phân trang bốn ô để người dùng có thể đọc ảnh thu nhỏ, nhận ra mục đang được trỏ đến và quan sát lựa chọn đã áp dụng. Yêu cầu lấy trạng thái và ảnh chạy ngoài luồng vẽ chính, giúp giới hạn tác động của việc chờ HTTP lên xử lý chạm. Luồng camera chính vẫn do Pi client quản lý. Công cụ GPIO tùy chọn có thể báo hiện diện cho giao diện và điều khiển LED với ngưỡng mặc định 100 cm và thời gian giữ 20 giây. Khi dùng cùng LCD, cần kiểm tra chân vật lý và nguồn của cảm biến trước khi kích hoạt.

Ứng dụng Expo Router sử dụng một nền mã cho giao diện Android, iOS và web [11]. Các bản dựng phát hành cần được kiểm thử riêng. Khách đổi mã QR lấy token theo phiên và có thể dùng web dự phòng khi truy cập được máy chủ. Phần chọn ảnh hiển thị danh mục bố cục, filter và sticker theo gói. Lịch sử trên app gắn với các phiên lưu ở thiết bị khách. Khả năng tải lại chịu quy tắc giữ kết quả phía máy chủ. Web quản trị tại `/admin` phục vụ vận hành, còn `/admin/debug` hiển thị dữ liệu chẩn đoán thiết bị và camera. Cách bố trí này giúp nhân viên theo dõi phiên mà vẫn có dữ liệu để phân biệt sự cố camera, mạng và xử lý.

Nếu QR hoặc địa chỉ API dùng `127.0.0.1` trên thiết bị khác máy chủ, yêu cầu sẽ trỏ về chính thiết bị thực thi. Vì vậy URL cho điện thoại và Pi phải dùng tên hoặc địa chỉ mạng mà các thiết bị truy cập được. Điều kiện này áp dụng cho việc đổi QR và tải ảnh thu nhỏ hoặc tệp kết quả. Khi dùng tuyến `/guest` tích hợp, máy chủ cần bản xuất web của ứng dụng trong `photobooth-mobile/dist`.

### 4.5. Thanh toán và ranh giới truy cập

Máy chủ đọc danh mục gói từ cấu hình và cố định gói khi thiết lập đơn. API kiểm tra quyền sử dụng tài nguyên khi xem trước và lưu bố cục. Bảng 5 ghi giá trị trong cấu hình của nguyên mẫu.

*Bảng 5. Danh mục gói và quyền dùng tài nguyên.*

| Gói | Số tiền cấu hình (VND) | Khung | Hiệu ứng ảnh ngoài lựa chọn giữ nguyên | Sticker |
| --- | ---: | ---: | ---: | ---: |
| Cơ bản | 2.000 | 2 | 3 | 0 |
| Sáng tạo | 4.000 | 5 | 8 | 4 |
| Trọn bộ | 6.000 | Toàn bộ 8 | Toàn bộ 12 | Toàn bộ 10 |

Gói xác định tài nguyên có thể sử dụng trong khi mặc định mỗi lượt vẫn chụp tám ảnh. Danh mục có mẫu 2, 3, 4, 6 hoặc 8 ô tùy gói. Số ảnh đưa vào ảnh ghép có thể ít hơn số ảnh nhận trong ZIP.

Ở chế độ SePay, máy chủ gọi API thanh toán qua loopback và trình bày khóa dịch vụ. Dịch vụ tạo tối đa một đơn cho mỗi booking, sinh mã đơn và URL VietQR chứa số tiền cùng nội dung chuyển khoản. Webhook là yêu cầu HTTP do nhà cung cấp gửi khi có sự kiện. Dịch vụ xác thực khóa theo định dạng SePay [12], kiểm tra giao dịch tiền vào, mã đơn, người nhận và số tiền. Một lần chuyển thiếu bị từ chối. Khoản chuyển ít nhất bằng mức yêu cầu có thể được ghi nhận. Giao dịch SQLite có ràng buộc duy nhất trên mã giao dịch để ngăn dùng cùng sự kiện cho hai đơn. Webhook lặp cho đơn đã ghi nhận có thể nhận phản hồi đã xử lý. Cấu hình ngrok chỉ cho tuyến webhook công khai nhận POST [13].

Máy chủ đọc các đơn đang chờ với khoảng nghỉ 4 giây giữa các vòng đối chiếu. Sau khi so mã đơn, tên gói, số tiền và trạng thái, máy chủ mở chụp nếu phiên còn hợp lệ. Trường hợp thu tiền khi phiên đã hết hạn được ghi `paid_late`. Độ trễ thực tế gồm thời gian nhận webhook, đối chiếu và cập nhật giao diện, nên khoảng nghỉ 4 giây chỉ mô tả một bước. payOS là chế độ cấu hình khác, xác minh mã xác thực thông điệp và truy vấn trạng thái đơn tại nhà cung cấp [14]. Chế độ hiện được chọn là SePay.

Mã đổi phiên và token khách được sinh ngẫu nhiên, chỉ lưu bản băm tại máy chủ. Mã đổi phiên dùng một lần. Token dùng tiêu đề HTTP `Authorization: Bearer` và giới hạn theo `booking_id`. Khóa dịch vụ nội bộ và khóa webhook phục vụ các ranh giới khác với token khách. `server.static_token` trong cấu hình demo để trống, vì vậy các tuyến đặc quyền dựa vào cấu hình này cần giới hạn trong môi trường thử. Trước khi công khai hệ thống cần xác thực quản trị và cô lập môi giới MQTT cùng API nội bộ.

## 5. Kiểm thử và thảo luận

### 5.1. Thiết lập và dữ liệu kiểm thử

Các phép kiểm thực hiện ngày 07/12/2026 trên Windows với Python 3.12. Phép thứ nhất chạy toàn bộ bộ kiểm thử Python của Server. Phép thứ hai chạy dịch vụ thanh toán HTTP và vòng đối chiếu thực trên loopback, với cơ sở dữ liệu tạm, webhook tự tạo và camera giả. JPEG tổng hợp phục vụ kiểm tra việc ghi, ghép và đóng gói ảnh.

*Bảng 6. Thiết lập thực nghiệm đối chiếu với cấu hình ứng dụng.*

| Hạng mục | Ứng dụng | Phép kiểm cục bộ |
| --- | --- | --- |
| Camera và truyền hình | Pi với camera, MQTT, WebSocket và HTTP | Camera giả sinh JPEG 100 × 80, mô phỏng trạng thái chụp và lưu ảnh |
| Lượt chụp | 8 ảnh, 3 giây đếm ngược mỗi ảnh | 8 ảnh, đếm ngược 1 giây trong kịch bản tích hợp |
| Thanh toán | SePay gửi webhook, backend đối chiếu | HTTP loopback, khóa và tài khoản giả, thông báo giao dịch tự tạo |
| Lưu trữ | SQLite và thư mục ảnh theo cấu hình | Hai cơ sở dữ liệu và thư mục ảnh tạm, gọi tác vụ dọn sau hạn |
| Hiệu ứng | MediaPipe dùng mô hình đã huấn luyện | Ảnh nguyên bản và bộ giả lập bước sticker trong kịch bản tích hợp |

Luồng chính dùng mô hình có sẵn của MediaPipe. Dữ liệu tổng hợp ở Bảng 6 phục vụ kiểm tra logic, còn độ chính xác cử chỉ cần tập dữ liệu gắn nhãn có điều kiện thu rõ ràng. Các chương trình nhận dạng thử nghiệm trong thư mục AI chạy độc lập với luồng khách và chưa cung cấp một tập đánh giá cho nguyên mẫu.

### 5.2. Kết quả kiểm thử

Lệnh hồi quy từ Server_Module là `python -m unittest discover -s tests`. Trong 43 ca có 40 ca đạt, hai ca sai kỳ vọng và một ca lỗi khi chạy. Hai sai kỳ vọng thuộc `test_guest_workflow`. Ca chụp và dựng đầy đủ dừng ở kiểm tra trạng thái duyệt nên chưa đến bước dựng ảnh. Ca lỗi thuộc `test_guest_controls`, có mock lưu trữ chưa cung cấp cấu trúc dữ liệu của đơn SePay. Xử lý quyền phát sinh `TypeError` trước khi kết luận về phát lệnh chụp bằng cử chỉ.

*Bảng 7. Kết quả và phạm vi bằng chứng.*

| Phép kiểm | Kết quả quan sát | Phạm vi diễn giải |
| --- | --- | --- |
| Bộ kiểm thử Server | 40/43 đạt, 2 sai kỳ vọng, 1 lỗi chạy | Test lệch hành vi mô phỏng tự xác nhận và thiếu fixture cho một ca cử chỉ |
| Tạo đơn và khóa chụp | QR đối chiếu được mã đơn và số tiền. Đơn còn chờ bị từ chối khi xin mở quyền chụp | API nội bộ và điều kiện nghiệp vụ |
| Webhook và đối chiếu | Khóa sai, sai người nhận và thiếu tiền bị từ chối. Gửi lại webhook được xử lý lặp an toàn. Một mã giao dịch không dùng được cho đơn khác | HTTP cục bộ, hai cơ sở dữ liệu tạm và thông báo tổng hợp |
| Chụp và bàn giao | Phiên đã trả tiền được mở. Tám JPEG tổng hợp tạo ZIP chứa chín ảnh, gồm `photobook.jpg`. Dọn sau hạn gỡ tệp kết quả và vô hiệu tra cứu token trong fixture | Một bố cục, camera giả và bộ giả lập bước sticker |
| Giao dịch đến muộn | Đơn ghi `paid_late`, phiên hết hạn vẫn bị khóa | Nhánh đối chiếu trong điều kiện thử |

Hai ca sai kỳ vọng yêu cầu trạng thái `paid_pending_admin`, trong khi mã mô phỏng hiện ghi `confirmed` và cập nhật `ready_to_capture` ngay. API quản trị vẫn có nhánh xử lý hồ sơ cũ đang chờ. Nhánh SePay tự xác nhận từ dịch vụ thanh toán và kiểm tra lại điều kiện trước khi chụp. Kịch bản tích hợp độc lập cho phép xác minh hành vi backend hiện tại trong khi bộ hồi quy còn ba ca chưa đạt.

### 5.3. Diễn giải và phương pháp đo trên thiết bị thật

Kết quả xác nhận liên kết theo phiên giữa đơn, lượt chụp, bố cục và tệp kết quả. Việc thử sự kiện lặp và đến muộn cho thấy một giao dịch chỉ cấp quyền cho một đơn và phiên hết hạn vẫn bị khóa. Kịch bản mô phỏng lượt chụp bỏ qua camera, GPIO và broker thật. Cần lặp lại trên Pi để biết hệ thống phản ứng ra sao khi camera mất kết nối, Wi-Fi chập chờn hoặc app và LCD gửi thao tác gần nhau. Tốc độ xem trực tiếp chịu ảnh hưởng đồng thời của camera, chi phí mã hóa, đường truyền, suy luận và cập nhật giao diện.

*Bảng 8. Thiết kế đo đề xuất trên hệ thống thật.*

| Mục tiêu | Dữ liệu cần thu | Chỉ số hoặc tiêu chí |
| --- | --- | --- |
| Phản hồi trên Pi | Mốc nhận khung, hoàn tất suy luận, ghi sự kiện và cập nhật giao diện | Khung/giây được xử lý, trung vị và phân vị 95 độ trễ |
| Độ tin cậy của cử chỉ | Cử chỉ dự định, nhãn mô hình và sự kiện theo ánh sáng, khoảng cách và người dùng | Ma trận nhầm lẫn, tỷ lệ nhận đúng, số kích hoạt sai mỗi phút |
| Độ bền quy trình | Thiếu ảnh, ngắt mạng, tải lại, hết hạn, thao tác đồng thời | Tỷ lệ hoàn thành, số kết quả sai, khả năng phục hồi |
| Thanh toán ngoài loopback | Mốc nhận webhook và mở chụp, sự kiện lặp hoặc đến muộn | Độ trễ xác nhận, tỷ lệ đối chiếu đúng, số phiên cấp quyền sai |

Bảng 8 quy định dữ liệu cần thu trước khi đánh giá. Với mỗi cử chỉ, phương trình (5) mô tả độ chính xác của các lần kích hoạt (precision) và độ bao phủ thao tác dự định (recall).

$$
\mathrm{Precision} = \frac{TP}{TP+FP}, \qquad \mathrm{Recall} = \frac{TP}{TP+FN}.
\tag{5}
$$

Trong (5), $TP$ là số thao tác được nhận đúng, $FP$ là số hành động kích hoạt sai và $FN$ là số thao tác dự định bị bỏ sót. Cần thống nhất khoảng ghép theo thời gian giữa cử chỉ và sự kiện, cách xử lý mẫu số bằng 0 và cách ghi nhận kích hoạt khi khách không thao tác. Để so sánh ngưỡng giữ cử chỉ, kiểm soát hoặc ghi lại ánh sáng, góc nhìn, khoảng cách và nhịp khung. Dữ liệu này có thể giúp xác định khi nào nên điều chỉnh ngưỡng hoặc ưu tiên cảm ứng.

## 6. Kết luận và hướng phát triển

Đồ án xây dựng quy trình từ mở phiên qua QR đến tải photobook theo phiên, với Raspberry Pi điều khiển thiết bị và máy chủ quản lý nghiệp vụ. Việc phân chia MQTT, WebSocket và HTTP đáp ứng nhu cầu điều khiển, xem trước và tải ảnh. Phạm vi cử chỉ thay đổi theo giai đoạn. Cảm ứng và ứng dụng khách hỗ trợ chọn ảnh và tài nguyên. Thử nghiệm cục bộ đã tạo ZIP gồm tám JPEG tổng hợp và ảnh ghép, đồng thời xác minh các nhánh từ chối giao dịch thiếu tiền và nhận diện thanh toán đến muộn.

Ưu tiên tiếp theo là thống nhất yêu cầu của chế độ mô phỏng và cập nhật các ca hồi quy theo hành vi đã chốt. Sau đó cần chạy đủ lượt trên Pi 4 có LCD, đo độ trễ và kiểm tra chuyển hướng QR trong mạng sử dụng. Khi đánh giá với nhà cung cấp thanh toán, cần đặc tả cách xử lý giao dịch đến muộn, phần tiền dư và quyền quản trị. [FIGURES_PLAN.md](FIGURES_PLAN.md) ghi các bằng chứng trực quan có thể thu trong những lần kiểm tra đó.

## Tài liệu tham khảo

Danh mục [1]–[14] và liên kết gốc có trong [REFERENCES.md](REFERENCES.md).
