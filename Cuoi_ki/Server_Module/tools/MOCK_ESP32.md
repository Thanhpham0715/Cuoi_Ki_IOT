# Mô phỏng ESP32 với HC-SR04 và LED

Chạy từ `Cuoi_ki/Server_Module`, dùng Python của môi trường Server đã cài Paho MQTT.

```powershell
.\.venv\ai\Scripts\python.exe tools/mock_esp32.py --self-test
```

Kịch bản khởi động Mosquitto trên một cổng loopback tạm, kết nối hai client MQTT để mô phỏng thiết bị và quan sát bản tin, sau đó dừng broker khi kết thúc. Trên Windows mặc định tìm Mosquitto tại `C:\Program Files\mosquitto\mosquitto.exe`, hoặc tìm trong PATH.

Các trường hợp được kiểm tra gồm khoảng cách xa, số đo lỗi, hai mẫu gần liên tiếp, lệnh LED ON/OFF và ACK, mã lệnh lặp, tự tắt sau 20 giây từ mẫu gần cuối. Có thể chỉnh `--near-cm 80 --off-after 10`.

Để chạy cùng kịch bản trên broker hiện có với thiết bị thử riêng, dùng lệnh sau.

```powershell
.\.venv\ai\Scripts\python.exe tools/mock_esp32.py --broker 127.0.0.1 --port 1883 --device esp32-mock
```

Thiết bị thử xuất bản các topic `photobooth/esp32-mock/status`, `led/status`, `device/ack` và nhận `led/set`. LED hai trạng thái nhận độ sáng 0 hoặc 100. Quy tắc hiện diện được áp dụng lại ở mẫu cảm biến kế tiếp nên lệnh thủ công chỉ tác động tức thời trong kịch bản này.

Topic đề xuất `photobooth/esp32-mock/sensor/distance` có `distance_cm`, `presence`, `led_on`, `device_id`, `timestamp`. Server hiện chưa đăng ký xử lý khoảng cách, và mock chưa gửi trạng thái đánh thức LCD qua HTTP. Cần bổ sung tích hợp đó khi chuyển cảm biến sang ESP32 thật.

Chương trình Python này mô phỏng logic firmware và truyền MQTT. Kiểm tra trên board thật cần chương trình ESP32, sơ đồ chân, mạch HC-SR04 và LED thực tế.
