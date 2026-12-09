"""Guest booking state transitions and short-lived access token helpers."""

import hashlib
import secrets


BOOKING_TRANSITIONS = {
    "created": {"payment_pending", "cancelled", "expired"},
    "payment_pending": {"paid_pending_admin", "payment_rejected", "cancelled", "expired"},
    "paid_pending_admin": {"ready_to_capture", "payment_rejected", "cancelled", "expired"},
    "ready_to_capture": {"capturing", "cancelled", "expired"},
    "capturing": {"ready_to_capture", "capture_review", "capture_failed", "cancelled"},
    "capture_review": {"editing", "capturing", "capture_failed", "cancelled"},
    "editing": {"rendering", "cancelled", "expired"},
    "rendering": {"completed", "render_failed", "editing", "cancelled"},
    "render_failed": {"rendering", "editing", "expired", "cancelled"},
    "payment_rejected": set(),
    "cancelled": set(),
    "expired": set(),
    "capture_failed": {"ready_to_capture", "cancelled"},
    "completed": set(),
}


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def secret_hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def allowed_booking_transition(current: str, target: str) -> bool:
    return target in BOOKING_TRANSITIONS.get(current, set())
