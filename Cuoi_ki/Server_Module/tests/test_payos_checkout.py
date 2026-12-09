import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from server.guest_access import secret_hash
from server.main import _includes, _package_access, _refresh_payos_order, _submit_payos_payment
from server.payos import PayOS, PaymentGatewayError
from server.storage import Storage


class PayOSCheckoutTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.storage = Storage({"storage": {"photo_dir": str(root / "photos"), "db_path": str(root / "db.sqlite")}})
        self.addCleanup(self.storage.close)
        self.booking = self.storage.create_guest_booking("pi01", secret_hash("qr"), time.time() + 600)
        self.id = self.booking["booking_id"]
        self.package = {"id": "basic", "name": "Basic", "amount": 20000, "currency": "VND",
                        "entitlements": {"frames": ["classic"], "effects": ["original"], "overlays": []}}

    def test_checkout_reuses_order_and_only_settles_matching_full_payment(self):
        gateway = Mock()
        gateway.create.side_effect = lambda order: {
            "orderCode": order["order_code"], "amount": order["amount"], "currency": "VND",
            "paymentLinkId": "abc123", "checkoutUrl": "https://pay.payos.vn/web/abc123",
        }
        with patch("server.main.PayOS", return_value=gateway):
            first = _submit_payos_payment(self.storage, self.id, self.package)
            second = _submit_payos_payment(self.storage, self.id, self.package)
        self.assertEqual(first["payment_id"], second["payment_id"])
        gateway.create.assert_called_once()
        self.assertTrue(first["qr_image"].startswith("data:image/png"))
        self.assertEqual(self.storage.get_guest_booking(self.id)["status"], "payment_pending")
        remote = {"id": "wrong", "orderCode": first["order_code"], "amount": 20000,
                  "status": "PAID", "amountPaid": 20000, "amountRemaining": 0}
        gateway.status.return_value = remote
        with self.assertRaises(PaymentGatewayError):
            _refresh_payos_order(self.storage, gateway, first)
        remote.update(id="abc123", amountPaid=10000, amountRemaining=10000)
        _refresh_payos_order(self.storage, gateway, first)
        self.assertEqual(self.storage.get_guest_booking(self.id)["status"], "payment_pending")
        remote.update(amountPaid=20000, amountRemaining=0)
        _refresh_payos_order(self.storage, gateway, first)
        _refresh_payos_order(self.storage, gateway, first)
        booking = self.storage.get_guest_booking(self.id)
        self.assertEqual(booking["status"], "ready_to_capture")
        self.assertEqual(sum(event["to_status"] == "ready_to_capture" for event in self.storage.list_guest_booking_events(self.id)), 1)
        access = _package_access(self.storage, booking)
        self.assertTrue(_includes(access, "frames", "classic"))
        self.assertFalse(_includes(access, "frames", "premium"))
        self.assertFalse(_includes(access, "overlays", "glasses"))

    def test_paid_after_booking_closes_is_recorded_without_reopening(self):
        first = self.storage.reserve_payos_order(self.id, self.package, 60)
        self.storage.save_payos_checkout(first["order_code"], "abc", "https://pay.payos.vn/web/abc", "")
        self.storage.cleanup_expired_guest_results(first["expires_at"] + 61)
        self.assertEqual(self.storage.get_guest_booking(self.id)["status"], "expired")
        self.storage.settle_payos_order(first["order_code"], "abc", True)
        self.assertEqual(self.storage.get_payos_order(booking_id=self.id)["status"], "paid_late")
        self.assertEqual(self.storage.get_guest_booking(self.id)["status"], "expired")

    def test_webhook_rejects_modified_amount(self):
        gateway = PayOS.__new__(PayOS)
        gateway.checksum = "fixture-key"
        webhook = {"data": {"orderCode": 10, "amount": 20000, "currency": "VND"}}
        webhook["signature"] = gateway.signature(webhook["data"])
        self.assertEqual(gateway.verified_webhook(webhook)["amount"], 20000)
        webhook["data"]["amount"] = 1
        with self.assertRaises(ValueError):
            gateway.verified_webhook(webhook)
