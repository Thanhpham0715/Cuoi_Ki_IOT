import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from server.guest_access import secret_hash
from server.main import (
    PHOTO_EFFECTS_DIR,
    _render_booking_deliverable,
    _start_booking_capture,
    cfg,
    download_guest_final,
    get_guest_booking,
    pass_admin_payment_test,
)
from server.photo_layout import load_frame_templates
from server.storage import Storage


class FakeCamera:
    connected = True

    def __init__(self, storage):
        self.storage = storage
        self.results = {}
        _, encoded = cv2.imencode(".jpg", np.full((80, 100, 3), 120, np.uint8))
        self.image = encoded.tobytes()

    def publish_capture(self, device_id, session_id, photo_id, command_id):
        shot = self.storage.get_capture_shot_by_photo_id(photo_id)
        self.storage.save_raw_photo(session_id, self.image, photo_id, shot["batch_id"], shot["shot_number"])
        self.results[command_id] = {"status": "completed", "command_id": command_id}

    def get_camera_status(self, device_id, command_id):
        return self.results.get(command_id)


class GuestWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_cleanup_failed_retries_removes_all_session_photos_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage({"storage": {"photo_dir": str(root / "photos"), "db_path": str(root / "state.db")}})
            try:
                now = time.time()
                booking = storage.create_guest_booking("pi01", secret_hash("qr"), now + 60)
                storage.redeem_guest_booking(secret_hash("qr"), secret_hash("token"), now + 120)
                payment = storage.create_simulated_payment(booking["booking_id"], "standard", "8 photos", 1000, "VND")
                storage.decide_simulated_payment(payment["payment_id"], "confirmed", "admin")
                paths = []
                for attempt in range(2):
                    session = storage.create_session("pi01", None)
                    storage.attach_guest_booking_session(booking["booking_id"], session["session_id"])
                    storage.transition_guest_booking(booking["booking_id"], "capturing", "guest")
                    photo = storage.save_photo(session["session_id"], b"photo")
                    paths.append(storage.photo_dir / photo["file_path"])
                    storage.transition_guest_booking(booking["booking_id"], "capture_failed", "system")
                    storage.end_session(session["session_id"])
                    if attempt == 0:
                        storage.retry_failed_guest_capture(booking["booking_id"])
                self.assertEqual(storage.cleanup_expired_guest_results(now + 121), 1)
                self.assertTrue(all(not path.exists() for path in paths))
                self.assertEqual(storage.get_guest_booking(booking["booking_id"])["status"], "expired")
                self.assertEqual(storage.cleanup_expired_guest_results(now + 90000), 0)
            finally:
                storage.close()

    async def test_simulated_payment_is_scoped_and_idempotent_after_auto_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage({"storage": {"photo_dir": str(root / "photos"), "db_path": str(root / "state.db")}})
            try:
                booking = storage.create_guest_booking("pi01", secret_hash("qr"), time.time() + 60)
                payment = storage.create_simulated_payment(booking["booking_id"], "standard", "8 ảnh", 1000, "VND", "kiosk")
                again = storage.create_simulated_payment(booking["booking_id"], "standard", "8 ảnh", 1000, "VND", "guest")
                self.assertEqual(payment["payment_id"], again["payment_id"])
                self.assertEqual(storage.get_guest_booking(booking["booking_id"])["status"], "ready_to_capture")
                with self.assertRaises(ValueError):
                    storage.create_simulated_payment(booking["booking_id"], "other", "Gói khác", 2000, "VND")
                with self.assertRaises(ValueError):
                    storage.decide_simulated_payment(payment["payment_id"], "rejected", "admin", "Không hợp lệ")
                self.assertEqual(storage.get_simulated_payment(payment["payment_id"])["status"], "confirmed")
                events = storage.list_guest_booking_events(booking["booking_id"])
                self.assertTrue(any(event["actor_type"] == "kiosk" and event["to_status"] == "payment_pending" for event in events))
            finally:
                storage.close()

    async def test_admin_retry_requires_paid_failed_booking_and_free_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage({"storage": {"photo_dir": str(root / "photos"), "db_path": str(root / "state.db")}})
            try:
                booking = storage.create_guest_booking("pi01", secret_hash("qr"), time.time() + 60)
                payment = storage.create_simulated_payment(booking["booking_id"], "standard", "8 ảnh", 1000, "VND")
                storage.decide_simulated_payment(payment["payment_id"], "confirmed", "admin")
                storage.transition_guest_booking(booking["booking_id"], "capturing", "guest")
                storage.transition_guest_booking(booking["booking_id"], "capture_failed", "system")
                other = storage.create_guest_booking("pi01", secret_hash("other"), time.time() + 60)
                with self.assertRaises(ValueError):
                    storage.retry_failed_guest_capture(booking["booking_id"])
                storage.transition_guest_booking(other["booking_id"], "cancelled", "admin")
                retried = storage.retry_failed_guest_capture(booking["booking_id"])
                self.assertEqual(retried["status"], "ready_to_capture")
                self.assertIsNone(retried["session_id"])
                with self.assertRaises(ValueError):
                    storage.retry_failed_guest_capture(booking["booking_id"])
            finally:
                storage.close()

    async def test_capture_countdown_render_jpeg_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage({"storage": {"photo_dir": str(root / "photos"), "db_path": str(root / "state.db")}})
            try:
                session = storage.create_session("pi01", None)
                booking = storage.create_guest_booking("pi01", secret_hash("qr"), time.time() + 60)
                booking = storage.redeem_guest_booking(secret_hash("qr"), secret_hash("token"), time.time() + 600)

                overlays = SimpleNamespace(prepare=lambda image, overlay: ([], 0), composite=lambda image, prepared: 0)
                state = SimpleNamespace(
                    storage=storage, iot=FakeCamera(storage), admin_state_lock=threading.Lock(),
                    latest_results={"pi01": {"received_at": time.time(), "result": {"session_id": session["session_id"]}}},
                    capture_tasks={}, frame_templates=load_frame_templates(PHOTO_EFFECTS_DIR), face_overlays=overlays,
                    download_lock=threading.Lock(), download_leases={},
                )
                request = SimpleNamespace(app=SimpleNamespace(state=state))
                with (
                    patch.dict(cfg["capture_sequence"], {"photo_count": 8, "countdown_sec": 1}),
                    patch("server.main._payment_test_enabled", return_value=True),
                    patch("server.main._api_token", return_value=""),
                ):
                    passed = pass_admin_payment_test(booking["booking_id"], request, None)
                    self.assertEqual(passed["photo_count"], 2)
                    booking = storage.get_guest_booking(booking["booking_id"])
                    batch = _start_booking_capture(request, booking, "guest")
                    self.assertEqual(batch["target_count"], 2)
                    await asyncio.sleep(0)
                    active = get_guest_booking(booking["booking_id"], request, "Bearer token")
                    self.assertEqual(active.capture_sequence["status"], "countdown")
                    self.assertEqual(active.capture_sequence["current_shot"], 1)
                    self.assertGreater(active.capture_sequence["next_shot_at"], active.server_time)
                    await asyncio.wait_for(state.capture_tasks[batch["batch_id"]], timeout=15)
                booking = storage.get_guest_booking(booking["booking_id"])
                self.assertEqual(booking["status"], "capture_review")
                photos = [photo for photo in storage.list_photos(session["session_id"]) if photo["is_raw"]]
                self.assertEqual(len(photos), 2)
                storage.decide_capture_review(session["session_id"])
                storage.transition_guest_booking(booking["booking_id"], "editing", "guest")
                template = state.frame_templates["mint_duo_2"]
                slots = [{"photo_id": photo["photo_id"], "effect_id": "original", "face_overlay_id": None}
                         for photo in photos]
                storage.save_photo_layout(session["session_id"], batch["batch_id"], template.frame_id, slots)
                result = await _render_booking_deliverable(
                    request, storage.get_guest_booking(booking["booking_id"]), "guest"
                )
                deliverable = storage.get_guest_deliverable(booking["booking_id"])
                final_path = storage.photo_dir / deliverable["final_file_path"]
                self.assertEqual({path.name for path in final_path.parent.iterdir()}, {"photobook.jpg"})
                self.assertEqual(final_path.read_bytes()[:2], b"\xff\xd8")
                response = download_guest_final(booking["booking_id"], request, "Bearer token")
                self.assertEqual(response.media_type, "image/jpeg")
                self.assertIn('filename="photobook.jpg"', response.headers["content-disposition"])
                self.assertEqual(Path(response.path), final_path)
                self.assertGreater(result.expires_at, time.time())
                self.assertEqual(storage.cleanup_expired_guest_results(result.expires_at + 1, set(state.download_leases)), 0)
                await response.background()
                storage.cleanup_expired_guest_results(result.expires_at + 1)
                self.assertFalse(final_path.exists())
                self.assertIsNone(storage.get_guest_deliverable(booking["booking_id"]))
                self.assertIsNone(storage.get_guest_booking_by_token_hash(secret_hash("token")))
            finally:
                storage.close()
