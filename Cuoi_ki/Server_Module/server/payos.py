"""Merchant-side payOS checkout and signed webhook handling."""

import hashlib
import hmac
import json
import os
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class PaymentGatewayError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PayOS:
    def __init__(self):
        self.client_id = os.getenv("PAYOS_CLIENT_ID", "")
        self.api_key = os.getenv("PAYOS_API_KEY", "")
        self.checksum = os.getenv("PAYOS_CHECKSUM_KEY", "")
        self.return_url = os.getenv("PAYOS_RETURN_URL", "")
        target = urlsplit(self.return_url)
        if not all((self.client_id, self.api_key, self.checksum)) or target.scheme != "https" or not target.hostname:
            raise PaymentGatewayError("payOS chưa được cấu hình trên Server.")
        self.opener = build_opener(NoRedirect())

    def signature(self, data):
        def encode(value):
            if value is None or value in ("null", "undefined"):
                return ""
            if isinstance(value, (bool, list, dict)):
                return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            return str(value)

        canonical = "&".join(f"{key}={encode(data[key])}" for key in sorted(data))
        return hmac.new(self.checksum.encode(), canonical.encode(), hashlib.sha256).hexdigest()

    def verified_webhook(self, payload):
        data, signature = payload.get("data"), payload.get("signature")
        if not isinstance(data, dict) or not isinstance(signature, str) or not signature.isascii():
            raise ValueError("Invalid webhook")
        if not hmac.compare_digest(self.signature(data), signature.lower()):
            raise ValueError("Invalid webhook signature")
        return data

    def request(self, suffix="", body=None):
        request = Request(
            "https://api-merchant.payos.vn/v2/payment-requests" + suffix,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"x-client-id": self.client_id, "x-api-key": self.api_key,
                     "Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=5) as response:
                payload = json.load(response)
            if payload.get("code") == "00" and isinstance(payload.get("data"), dict):
                return payload["data"]
        except (URLError, OSError, ValueError) as error:
            raise PaymentGatewayError("Không kết nối được cổng thanh toán.") from error
        raise PaymentGatewayError("Cổng thanh toán chưa chấp nhận yêu cầu.")

    def create(self, order):
        fields = {
            "amount": order["amount"], "cancelUrl": self.return_url,
            "description": f'PHOTO {order["order_code"]}', "orderCode": order["order_code"],
            "returnUrl": self.return_url,
        }
        return self.request(body={
            **fields, "signature": self.signature(fields), "expiredAt": int(order["expires_at"]),
        })

    def status(self, order_code):
        return self.request(f"/{int(order_code)}")
