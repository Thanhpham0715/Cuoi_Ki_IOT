import asyncio
import tempfile
import time
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from server.main import (
    PHOTO_EFFECTS_DIR,
    _apply_frame_gestures,
    _photo_thumbnail,
    _preview_draft,
)
from server.gesture_control import GestureControl
from server.photo_layout import load_frame_templates
from server.storage import Storage
from shared.schemas import GesturePrediction, PhotoLayoutSelection


class GuestControlsTests(unittest.TestCase):
    def test_thumbnail_applies_selected_overlay_and_rejects_unknown(self):
        from fastapi import HTTPException

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = np.full((120, 120, 3), 50, dtype=np.uint8)
            cv2.imwrite(str(root / "capture.jpg"), image)
            overlays = Mock()
            overlays.overlays = {"hat": object()}
            overlays.prepare.return_value = (["prepared"], 1)
            overlays.composite.side_effect = lambda frame, prepared: frame.__setitem__((slice(10, 30), slice(10, 30)), 240)
            storage = SimpleNamespace(photo_dir=root)
            photo = {"raw_file_path": "capture.jpg"}
            response = _photo_thumbnail(storage, photo, "original", overlays, "hat")
            decoded = cv2.imdecode(np.frombuffer(response.body, dtype=np.uint8), cv2.IMREAD_COLOR)
            self.assertGreater(float(decoded[20, 20].mean()), 200)
            overlays.prepare.assert_called_once()
            with self.assertRaises(HTTPException):
                _photo_thumbnail(storage, photo, "original", overlays, "unknown")

    def test_thumbs_up_dispatches_guest_capture_sequence(self):
        control = GestureControl(hold_frames=2, countdown_sec=0)
        session = {"session_id": "session-1", "device_id": "pi01", "effect_id": "original"}
        booking = {"booking_id": "booking-1", "status": "ready_to_capture"}
        state = SimpleNamespace(storage=Mock(), iot=Mock())
        state.storage.studio = None
        state.storage.get_sepay_order.return_value = None
        state.storage.get_payos_order.return_value = None
        state.storage.get_simulated_payment_for_booking.return_value = None
        websocket = SimpleNamespace(app=SimpleNamespace(state=state))
        now = time.monotonic() - 5
        for tick in (now, now + 0.1):
            control.process("session-1", [{"gesture": "Open_Palm", "score": 0.99}],
                            "original", ["original"], now=tick, allow_zoom=False)
        thumb = GesturePrediction(hand_index=0, gesture="Thumb_Up", score=0.99)
        with patch("server.main._start_booking_capture", return_value={"target_count": 2}) as start:
            _apply_frame_gestures(websocket, session, control, [thumb], booking)
            _apply_frame_gestures(websocket, session, control, [thumb], booking)
            _apply_frame_gestures(websocket, session, control, [thumb], booking)
        start.assert_called_once_with(websocket, booking, "gesture")
        self.assertEqual(control.last_action, "Đã bắt đầu chụp 2 ảnh")
        state.iot.publish_capture.assert_not_called()

    def test_two_preview_drafts_do_not_mutate_saved_layout(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            base = Path(temporary)
            storage = Storage({"storage": {"photo_dir": str(base / "photos"), "db_path": str(base / "test.db")}})
            resources.callback(storage.close)
            session_id = storage.create_session("pi01", None)["session_id"]
            templates = load_frame_templates(PHOTO_EFFECTS_DIR)
            frame = next(iter(templates.values()))
            count = len(frame.slots)
            batch_id = storage.create_capture_batch(session_id, count, 1)["batch_id"]
            _, jpg = cv2.imencode(".jpg", np.full((96, 96, 3), (28, 88, 130), dtype=np.uint8))
            photos = []
            for index in range(1, count + 1):
                photo_id = str(uuid.uuid4())
                storage.create_capture_shot(batch_id, index, photo_id, uuid.uuid4().hex)
                storage.save_raw_photo(session_id, jpg.tobytes(), photo_id, batch_id, index)
                photos.append(photo_id)
            storage.complete_capture_batch(batch_id, 30)
            storage.decide_capture_review(session_id)
            overlays = SimpleNamespace(prepare=lambda image, overlay: ([], 0), composite=lambda image, overlays: 0)
            state = SimpleNamespace(storage=storage, frame_templates=templates, face_overlays=overlays)
            request = SimpleNamespace(app=SimpleNamespace(state=state))
            booking = {"status": "editing", "session_id": session_id}
            original_slots = [{"photo_id": photo, "effect_id": "original", "face_overlay_id": None} for photo in photos]
            stored = storage.save_photo_layout(session_id, batch_id, frame.frame_id, original_slots)
            first = PhotoLayoutSelection(frame_id=frame.frame_id, slots=original_slots)
            second = PhotoLayoutSelection(frame_id=frame.frame_id,
                slots=[{**slot, "effect_id": "negative" if index == 0 else "original"}
                       for index, slot in enumerate(original_slots)])
            first_result = asyncio.run(_preview_draft(request, booking, first))
            second_result = asyncio.run(_preview_draft(request, booking, second))
            self.assertNotEqual(first_result["image"], second_result["image"])
            self.assertEqual(storage.get_photo_layout(session_id), stored)
