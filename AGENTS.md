# Hướng dẫn làm việc với repository

## Khảo sát trước khi sửa
- Chỉ tìm kiếm và đọc các file liên quan trực tiếp đến nhiệm vụ; bắt đầu từ README/cấu hình/entry point của module đó. Không đọc toàn bộ source hay `repomix-output.md`.
- Bỏ qua `.venv`, `node_modules`, `__pycache__`, `.git`, model AI, ảnh, database và logs trừ khi nhiệm vụ yêu cầu cụ thể.
- Không suy đoán hành vi chưa xác minh. Đối chiếu tài liệu với code/config liên quan; nếu còn chưa rõ, ghi rõ giới hạn.
- Hai module trong `Cuoi_ki/` là các dự án độc lập có bản `shared/` riêng. Khi thay đổi schema/topic, xem xét đồng bộ cả hai bản.

## Bản đồ dự án
- `Cuoi_ki/Raspberry_Pi/`: client Raspberry Pi, camera/GPIO, MQTT, gửi frame và ảnh chụp.
- `Cuoi_ki/Server_Module/`: FastAPI/Admin, nhận frame, gesture AI, điều phối capture, xử lý ảnh, SQLite và MQTT.
- `photobooth-mobile/`: app Expo Router đa nền tảng (iOS/Android/Web); route màn hình trong `app/`, API và lưu guest token trong `src/`.
- `AI/prediction_api/`: API FastAPI độc lập cho dự đoán gesture từ ảnh (`/predict`), entry `app.py`.
- `AI/api/`: API Flask/Waitress cũ hơn, nhận diện video qua `/recognize`, entry `server.py`.
- `AI/gesture_photobooth_demo*.py`: demo webcam nguyên khối; không nhầm với luồng module độc lập.
- `photo_effects_pack/`: gói asset nguồn; asset cài cho Server nằm ở `Cuoi_ki/Server_Module/assets/photo_effects/`.

## Luồng chính Photobooth
- Pi gửi frame JPEG cùng metadata qua WebSocket `server.ws_path` (mặc định `/ws/frames`); Server phân tích MediaPipe và trả kết quả/trạng thái gesture.
- Lệnh capture/LED, trạng thái thiết bị, telemetry và nút đi qua MQTT. Pi upload ảnh chụp qua HTTP API; Server lưu ảnh/session và SQLite, có thể tạo preview layout.
- Cấu hình độc lập: `Cuoi_ki/Raspberry_Pi/config/config.yaml` và `Cuoi_ki/Server_Module/config/config.yaml`. Có thể dùng `PHOTOBOOTH_CONFIG` và các override `PHOTOBOOTH_*` trong `shared/config.py`.
- Stack: Python >=3.10; Server dùng FastAPI, Uvicorn, Paho MQTT, OpenCV, MediaPipe, Pydantic, PyYAML; Pi dùng OpenCV, Paho MQTT, websockets, GPIO Zero, smbus2.

## File quan trọng
- `Cuoi_ki/Server_Module/server/main.py`: khởi tạo ứng dụng và định nghĩa HTTP/WebSocket API; `/admin`, `/health`, `/api/v1/admin/state`, session, capture/sequence, devices/LED, telemetry, photos, photo layout.
- Guest API trong cùng file: `/api/v1/guest/redeem`, `/api/v1/guest/bookings/{id}` payment, capture/review, photo layout/preview, render/final/download; token guest gửi bằng `Authorization: Bearer ...`.
- `Cuoi_ki/Server_Module/server/ai.py`, `gesture_control.py`: nhận diện frame và điều khiển gesture/zoom.
- `server/iot.py`: kết nối MQTT phía Server; `server/storage.py`: SQLite và metadata ảnh/session; `image_processing.py`, `face_overlays.py`, `photo_layout.py`: xử lý ảnh, sticker và ghép khung.
- `Cuoi_ki/Raspberry_Pi/pi/main.py`: entry `python -m pi.main`, WebSocket/MQTT, camera và upload; `pi/hardware.py`: hardware thật/mô phỏng.
- `shared/schemas.py`, `shared/mqtt_topics.py`, `shared/config.py` ở mỗi module: hợp đồng dữ liệu, topic và cấu hình. Không sửa một bản mà quên bản còn lại khi đổi giao thức.
- Giao thức MQTT theo `device_id` trong `shared/mqtt_topics.py`: status, sensor/light, led/set, led/status, device/ack, button, camera/capture, camera/status. QoS mặc định lần lượt là telemetry 0, command/status 1.
- Tài liệu module: `Cuoi_ki/Server_Module/README.md`, `Cuoi_ki/Raspberry_Pi/README.md`; tổng quan chức năng: `Cuoi_ki/PROJECT_FUNCTIONALITY.md`.
- App: `photobooth-mobile/app/guest.tsx` điều phối luồng phiên; `src/api.ts` chứa client API; `src/guestStore.ts` lưu token; `EXPO_PUBLIC_API_URL` phải trỏ tới Server mà điện thoại truy cập được.

## Kiểm chứng
- Chỉ chạy kiểm thử khi nhiệm vụ yêu cầu xác minh/thử nghiệm. Bộ test Server ở `Cuoi_ki/Server_Module/tests/`; README hướng dẫn `python -m unittest discover -s tests` từ thư mục Server_Module.
