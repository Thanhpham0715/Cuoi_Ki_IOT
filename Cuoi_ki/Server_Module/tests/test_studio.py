import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw
from starlette.datastructures import State

from server import main
from server.face_overlays import FaceOverlayProcessor, load_overlays
from server.guest_access import secret_hash
from server.photo_layout import load_frame_templates
from server.storage import Storage
from server.studio_store import StudioStore


class StudioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.storage = Storage({"storage": {"photo_dir": str(root / "photos"), "db_path": str(root / "app.db")}})
        self.addCleanup(self.storage.close)
        self.studio = StudioStore(self.storage)
        self.storage.studio = self.studio
        original_state = main.app.state
        self.addCleanup(setattr, main.app, "state", original_state)
        main.app.state = State()
        main.app.state.storage = self.storage
        main.app.state.studio = self.studio
        overlays = FaceOverlayProcessor.__new__(FaceOverlayProcessor)
        overlays.asset_dir = main.PHOTO_EFFECTS_DIR / "face_overlays"
        overlays.overlays = load_overlays(overlays.asset_dir)
        overlays._landmarker = object()
        main.app.state.face_overlays = overlays
        self.studio.seed(main._payment_packages(), load_frame_templates(main.PHOTO_EFFECTS_DIR), overlays, 8)
        self.studio.install_assets(main.app.state)
        self.owner = self.studio.save_admin(None, "owner", "long-owner-test-password", "owner", True)
        self.studio.save_admin(None, "finance", "finance-test-password", "finance", True, self.owner)
        mode = patch.object(main, "_payment_mode", return_value="simulated")
        mode.start()
        self.addCleanup(mode.stop)

    async def send(self, method, path, *, body=None, content_type="application/json", cookie=None, token=None):
        route, _, query = path.partition("?")
        payload = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""
        headers = [(b"content-type", content_type.encode())]
        if cookie:
            headers.append((b"cookie", cookie.encode()))
        if token:
            headers.append((b"authorization", ("Bearer " + token).encode()))
        delivered = False
        messages = []

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": payload}
            import asyncio
            await asyncio.Future()

        async def send(message):
            messages.append(message)

        await main.app({"type": "http", "http_version": "1.1", "method": method, "path": route,
                        "query_string": query.encode(), "headers": headers, "scheme": "http",
                        "server": ("test", 80), "client": ("127.0.0.1", 1234)}, receive, send)
        data = b"".join(message.get("body", b"") for message in messages)
        return messages[0]["status"], dict(messages[0]["headers"]), json.loads(data) if data else None

    async def login(self, username, password):
        code, headers, response = await self.send("POST", "/api/v1/admin/auth/login",
                                                   body={"username": username, "password": password})
        self.assertEqual(code, 200, response)
        self.assertIn(b"HttpOnly", headers[b"set-cookie"])
        return headers[b"set-cookie"].decode().split(";", 1)[0]

    def booking(self, device, token):
        qr = secret_hash("qr-" + device)
        self.storage.create_guest_booking(device, qr, time.time() + 60)
        return self.storage.redeem_guest_booking(qr, secret_hash(token), time.time() + 300)["booking_id"]

    async def test_upload_package_revision_snapshot_and_permissions(self):
        path = "/api/v1/admin/studio"
        self.assertEqual((await self.send("GET", path + "/catalog"))[0], 401)
        owner = await self.login("owner", "long-owner-test-password")
        finance = await self.login("finance", "finance-test-password")
        self.assertEqual((await self.send("GET", path + "/catalog", cookie=finance))[0], 403)
        self.assertEqual((await self.send("POST", path + "/uploads", cookie=owner, body=b"invalid",
                                         content_type="image/png"))[0], 422)
        image = Image.new("RGBA", (240, 120))
        ImageDraw.Draw(image).rectangle((0, 0, 25, 119), fill="#226644")
        png = io.BytesIO()
        image.save(png, "PNG")
        code, _, file = await self.send("POST", path + "/uploads", cookie=owner, body=png.getvalue(), content_type="image/png")
        self.assertEqual(code, 201, file)
        frame = {"code": "duo_test", "name": "Khung đôi test", "kind": "frame", "file_upload": file["id"],
                 "config": {"slots": [[28, 0, 100, 120], [130, 0, 100, 120]]}}
        code, _, created = await self.send("POST", path + "/assets", body=frame, cookie=owner)
        self.assertEqual(code, 201, created)
        self.assertEqual(main.app.state.frame_templates["duo_test"].width, 240)
        package = {"id": "duo_pro", "name": "Gói thử", "amount": 5000, "photo_count": 2, "status": "active",
                   "cover_path": file["id"], "asset_ids": ["duo_test", "original", "mouth_moustache"]}
        code, _, created = await self.send("POST", path + "/packages", body=package, cookie=owner)
        self.assertEqual(code, 201, created)
        first = self.booking("pi-check", "token1")
        second = self.booking("pi-other", "token2")
        public = "/api/v1/guest/bookings/"
        code, _, options = await self.send("GET", public + first + "/payment-packages", token="token1")
        self.assertEqual(code, 200, options)
        shown = next(item for item in options if item["id"] == "duo_pro")
        self.assertEqual(shown["photo_count"], 2)
        self.assertEqual(len(shown["assets"]), 3)
        payload = {"package_id": package["id"], "package_revision": shown["revision"]}
        code, _, order = await self.send("POST", public + first + "/payment-intent", body=payload, token="token1")
        self.assertEqual(code, 201, order)
        code, _, update = await self.send("PUT", path + "/assets/duo_test", body={**frame, "name": "Khung đã sửa"}, cookie=owner)
        self.assertEqual(code, 200, update)
        self.assertNotEqual(update["id"], "duo_test")
        self.assertIn("duo_test", main.app.state.frame_templates)
        code, _, fail = await self.send("POST", public + second + "/payment-intent", body=payload, token="token2")
        self.assertEqual(code, 409, fail)
        code, _, saved = await self.send("POST", public + first + "/payment-intent", body=payload, token="token1")
        self.assertEqual(code, 201, saved)
        self.assertEqual(saved["payment_id"], order["payment_id"])
        snapshot = json.loads(self.storage.get_simulated_payment_for_booking(first)["entitlements"])
        self.assertEqual(snapshot["frames"], ["duo_test"])
        self.assertEqual(snapshot["photo_count"], 2)

    async def test_finance_receipt_and_refund_audit(self):
        finance = await self.login("finance", "finance-test-password")
        booking = self.booking("pi-sepay", "token")
        order = self.storage.reserve_sepay_order(booking, {"id": "standard_8", "name": "Standard",
                                                           "amount": 2000, "currency": "VND", "entitlements": {}})
        self.storage.save_sepay_checkout(booking, "PBTEST01", "https://example.invalid/qr")
        self.storage.confirm_sepay_order(booking, "PBTEST01")
        self.studio.record_receipt("sepay", "1234", 3000, time.time(), "PBTEST01", "extra", 1)
        self.studio.record_receipt("sepay", "1234", 3000, time.time(), "PBTEST01", "extra", 1)
        path = "/api/v1/admin/studio"
        request = {"amount": 1000, "reference": "RF001", "note": "Chuyển thừa"}
        endpoint = f"{path}/payments/{order['payment_id']}/refund"
        self.assertEqual((await self.send("POST", endpoint, body=request, cookie=finance))[0], 200)
        self.assertEqual((await self.send("POST", endpoint, body=request, cookie=finance))[0], 409)
        code, _, result = await self.send("GET", f"{path}/report?start={time.time()-10}&end={time.time()+10}", cookie=finance)
        self.assertEqual(code, 200, result)
        self.assertEqual((result["totals"]["receipts"], result["totals"]["sales"], result["totals"]["refunds"]), (3000, 2000, 1000))
        self.assertEqual(self.studio.receipt_cursor(), 1)
