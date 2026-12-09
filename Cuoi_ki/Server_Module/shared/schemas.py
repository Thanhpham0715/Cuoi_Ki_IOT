"""Validated JSON contracts used by the Raspberry Pi client and AI server."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field


class FrameMeta(BaseModel):
    session_id: str = Field(min_length=1)
    device_id: str | None = None
    frame_id: int = Field(ge=0)
    timestamp: float = Field(gt=0)


class WebSocketAuth(BaseModel):
    type: Literal["auth"] = "auth"
    token: str = ""


class KeyPoint(BaseModel):
    name: str
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    visibility: float = Field(ge=0, le=1)


class FeedbackItem(BaseModel):
    body_part: str
    message: str


class GesturePrediction(BaseModel):
    hand_index: int = Field(ge=0)
    gesture: str | None = None
    score: float | None = Field(default=None, ge=0, le=1)
    handedness: str | None = None
    landmarks: list[tuple[float, float]] = Field(default_factory=list)
    world_landmarks: list[tuple[float, float, float]] = Field(default_factory=list)


class GestureFrameResult(BaseModel):
    session_id: str
    frame_id: int = Field(ge=0)
    hand_count: int = Field(default=0, ge=0)
    gestures: list[GesturePrediction] = Field(default_factory=list)
    control_active: bool = False
    control_state: Literal["inactive", "ready", "countdown", "capturing"] = "inactive"
    selected_effect_id: str = "original"
    zoom_factor: float = Field(default=1, ge=1, le=2.5)
    countdown_remaining: int = Field(default=0, ge=0)
    selected_gesture: str | None = None
    selected_gesture_score: float = Field(default=0, ge=0, le=1)
    zoom_active: bool = False
    last_action: str | None = None
    processing_ms: float = Field(default=0, ge=0)


class PoseResult(BaseModel):
    session_id: str
    frame_id: int = Field(ge=0)
    pose_score: int = Field(default=0, ge=0, le=100)
    status: Literal["ok", "adjusting", "no_person", "ai_unavailable"]
    keypoints: list[KeyPoint] = Field(default_factory=list)
    feedback: list[FeedbackItem] = Field(default_factory=list)
    ready_to_capture: bool = False
    hand_count: int = Field(default=0, ge=0)
    gestures: list[GesturePrediction] = Field(default_factory=list)
    processing_ms: float = Field(default=0, ge=0)


class DeviceStatus(BaseModel):
    device_id: str = Field(min_length=1)
    status: Literal["online", "offline"]
    version: str | None = None
    timestamp: float | None = None


class LightSensor(BaseModel):
    device_id: str = Field(min_length=1)
    lux: float = Field(ge=0)
    timestamp: float = Field(gt=0)


class LEDCommand(BaseModel):
    command_id: str = Field(min_length=1)
    brightness: int = Field(ge=0, le=100)


class LEDRequest(BaseModel):
    brightness: int = Field(ge=0, le=100)


class LEDAck(BaseModel):
    command_id: str = Field(min_length=1)
    applied: int = Field(ge=0, le=100)
    success: bool = True
    error: str | None = None


class LEDStatus(BaseModel):
    device_id: str = Field(min_length=1)
    brightness: int = Field(ge=0, le=100)
    timestamp: float = Field(gt=0)


class ButtonEvent(BaseModel):
    device_id: str = Field(min_length=1)
    action: Literal[
        "start_session", "manual_capture", "cancel_countdown",
        "next", "previous", "select", "back", "review_confirm", "review_next", "review_previous",
    ]
    timestamp: float = Field(gt=0)
    event_id: str | None = Field(default=None, max_length=100)


class SessionCreate(BaseModel):
    device_id: str = Field(min_length=1)
    pose_template_id: str | None = None
    effect_id: str = "original"
    face_overlay_id: str | None = None


class GuestBookingRedeem(BaseModel):
    code: Literal["0"] | Annotated[str, Field(min_length=32, max_length=128)]


class GuestBookingCreated(BaseModel):
    booking_id: str
    device_id: str
    status: Literal["created"]
    qr_url: str
    qr_image: str
    qr_expires_at: float


class GuestBookingRedeemed(BaseModel):
    booking_id: str
    session_id: str | None = None
    status: Literal[
        "created", "payment_pending", "paid_pending_admin", "ready_to_capture",
        "capturing", "capture_review", "editing", "rendering", "completed",
        "payment_rejected", "cancelled", "expired", "capture_failed", "render_failed",
    ]
    access_token: str
    expires_at: float


class GuestBookingInfo(BaseModel):
    booking_id: str
    session_id: str | None = None
    device_id: str
    status: Literal[
        "created", "payment_pending", "paid_pending_admin", "ready_to_capture",
        "capturing", "capture_review", "editing", "rendering", "completed",
        "payment_rejected", "cancelled", "expired", "capture_failed", "render_failed",
    ]
    created_at: float
    updated_at: float
    guest_expires_at: float | None = None
    result_expires_at: float | None = None
    payment_test_passed: bool = False
    capture_sequence: dict | None = None
    capture_review: dict | None = None
    server_time: float | None = None


class SimulatedPaymentRequest(BaseModel):
    package_revision: int | None = Field(default=None, ge=1)
    package_id: str = Field(min_length=1, max_length=80)


class PaymentDecision(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class PaymentInfo(BaseModel):
    payment_id: str
    booking_id: str
    package_id: str
    package_name: str
    amount: int = Field(ge=0)
    currency: str
    status: Literal["pending", "pending_admin", "confirmed", "rejected", "paid_late"]
    provider: str = "simulated"
    order_code: str | int | None = None
    checkout_url: str | None = None
    qr_image: str | None = None
    expires_at: float | None = None
    created_at: float
    decided_at: float | None = None
    decision_reason: str | None = None
    decided_by: str | None = None


class GuestDeliverableInfo(BaseModel):
    booking_id: str
    status: Literal["completed"]
    final_url: str
    download_url: str
    rendered_at: float
    expires_at: float


class StickerPosition(BaseModel):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


class StickerOffset(BaseModel):
    dx: float = Field(ge=-4, le=4)
    dy: float = Field(ge=-4, le=4)
    fallback: StickerPosition


class PhotoStyle(BaseModel):
    effect_id: str = "original"
    face_overlay_ids: list[str] = Field(default_factory=list, max_length=12)
    sticker_positions: dict[str, StickerPosition | StickerOffset] = Field(default_factory=dict, max_length=60)


class GuestPhotoInfo(BaseModel):
    photo_id: str
    sequence_number: int
    raw_url: str
    style: PhotoStyle | None = None


class KioskButtonInput(BaseModel):
    booking_id: str = Field(min_length=1)
    command_id: str = Field(min_length=1, max_length=100)
    screen_key: str = Field(min_length=1, max_length=40)
    action: Literal["next", "previous", "select", "back"]
    item_count: int = Field(ge=1, le=100)


class FaceOverlaySelection(BaseModel):
    overlay_id: str | None = None


class PhotoLayoutSlot(PhotoStyle):
    photo_id: str = Field(min_length=1)
    face_overlay_id: str | None = None


class PhotoLayoutSelection(BaseModel):
    frame_id: str = Field(min_length=1)
    slots: list[PhotoLayoutSlot] = Field(min_length=1, max_length=8)


class SessionInfo(BaseModel):
    session_id: str
    device_id: str
    status: Literal["active", "completed"]
    pose_template_id: str | None = None
    effect_id: str = "original"
    face_overlay_id: str | None = None
    zoom_factor: float = Field(default=1, ge=1, le=2.5)
    created_at: float
    ended_at: float | None = None


class PhotoMeta(BaseModel):
    photo_id: str
    session_id: str
    capture_batch_id: str | None = None
    sequence_number: int | None = Field(default=None, ge=1, le=8)
    is_raw: bool = False
    raw_available: bool = False
    pose_template_id: str | None = None
    effect_id: str = "original"
    face_overlay_id: str | None = None
    face_count: int = Field(default=0, ge=0)
    face_overlay_applied: bool = False
    zoom_factor: float = Field(default=1, ge=1, le=2.5)
    timestamp: float
    file_path: str
    pose_score: int = Field(default=0, ge=0, le=100)


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    uptime_sec: float = Field(ge=0)
    connected_devices: int = Field(ge=0)
    ai_available: bool
    mqtt_connected: bool
