"""Central FastAPI service for sessions, camera frames, gallery, and IoT."""

import asyncio
from base64 import b64encode
from hashlib import blake2s
import hmac
from http.client import HTTPConnection, HTTPSConnection, HTTPException as HTTPClientError
import json
import logging
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit, parse_qsl

import cv2
from fastapi import Body, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import ValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.background import BackgroundTask

from shared.config import PROJECT_ROOT, cfg
from shared.logging_config import configure_logging
from shared.schemas import (
    FaceOverlaySelection,
    FrameMeta,
    GuestBookingCreated,
    GuestBookingInfo,
    GuestBookingRedeem,
    GuestBookingRedeemed,
    GuestDeliverableInfo,
    GuestPhotoInfo,
    KioskButtonInput,
    PaymentDecision,
    PaymentInfo,
    SimulatedPaymentRequest,
    GestureFrameResult,
    HealthResponse,
    LEDRequest,
    PhotoLayoutSelection,
    PhotoMeta,
    PhotoStyle,
    SessionCreate,
    SessionInfo,
    WebSocketAuth,
)
from server.ai import FrameAnalyzer
from server.face_overlays import FaceLandmarkerUnavailable, FaceOverlayProcessor
from server.guest_access import allowed_booking_transition, new_secret, secret_hash
from server.studio_api import actor as admin_actor, published, router as studio_router, same_origin
from server.studio_store import StudioStore
from server.gesture_control import GestureControl, GestureDebouncer
from server.image_processing import (
    EFFECTS,
    apply_effect,
    apply_zoom,
    decode_image,
    encode_image,
    list_effects,
)
from server.iot import IoTManager
from server.payos import PayOS, PaymentGatewayError
from server.photo_layout import (
    FrameTemplate,
    crop_to_slot,
    load_frame_templates,
    render_frame,
)
from server.storage import Storage

configure_logging("server")
logger = logging.getLogger(__name__)
MAX_IMAGE_BYTES = int(cfg.get("server", {}).get("max_frame_bytes", 10 * 1024 * 1024))
WS_PATH = str(cfg.get("server", {}).get("ws_path", "/ws/frames"))
STARTED_AT = time.monotonic()
ADMIN_HISTORY_LIMIT = 50
ADMIN_FRAME_HISTORY_LIMIT = 10
ADMIN_PAGE = Path(__file__).parent / "static" / "admin.html"
PHOTO_EFFECTS_DIR = PROJECT_ROOT / "assets" / "photo_effects"
GUEST_WEB_DIR = PROJECT_ROOT.parent.parent / "photobooth-mobile" / "dist"
PAYOS_CREATE_LOCK = threading.Lock()
PAYMENT_TEST_PHOTO_COUNT = 2
ADMIN_REQUEST_AUTHENTICATED = ContextVar("admin_request_authenticated", default=False)


def _process_uploaded_photo(
    image_bytes: bytes,
    effect_id: str,
    zoom_factor: float,
    face_overlay_id: str | list[str] | None,
    face_overlays: FaceOverlayProcessor,
    sticker_positions: dict | None = None,
) -> tuple[bytes, int, bool]:
    image = apply_zoom(decode_image(image_bytes), zoom_factor)
    prepared, face_count = face_overlays.prepare(image, face_overlay_id, positions=sticker_positions)
    image = apply_effect(image, effect_id)
    applied_count = face_overlays.composite(image, prepared)
    return encode_image(image), face_count, applied_count > 0


def _render_saved_photo_layout(
    storage: Storage,
    layout: dict,
    frame_templates: dict[str, FrameTemplate],
    face_overlays: FaceOverlayProcessor,
    limit: int | None = None,
) -> bytes:
    template = frame_templates.get(layout["frame_id"])
    if template is None:
        raise ValueError(f"Unknown photo frame: {layout['frame_id']}")
    if len(layout["slots"]) != len(template.slots):
        raise ValueError("Saved photo selection does not match the frame slot count")

    slot_images = []
    for (_, _, width, height), slot in zip(template.slots, layout["slots"]):
        photo = storage.get_photo(slot["photo_id"])
        if (
            photo is None
            or photo["capture_batch_id"] != layout["batch_id"]
            or not photo["is_raw"]
            or not photo.get("raw_file_path")
        ):
            raise ValueError("A selected original photo is no longer available")
        raw_path = (
            storage.photo_dir / photo["raw_file_path"]
        ).resolve()
        if storage.photo_dir.resolve() not in raw_path.parents:
            raise ValueError("Selected original photo path is invalid")
        if not raw_path.is_file():
            raise ValueError(f"Selected original photo is missing: {photo['photo_id']}")

        source = decode_image(raw_path.read_bytes())
        overlay_ids = slot.get("face_overlay_ids")
        if not overlay_ids and slot.get("face_overlay_id"):
            overlay_ids = [slot["face_overlay_id"]]
        if overlay_ids:
            prepared, _ = face_overlays.prepare(source, overlay_ids, photo.get("face_landmarks"),
                                                slot.get("sticker_positions"), allow_manual_placement=True)
            image = apply_effect(source, slot["effect_id"])
            face_overlays.composite(image, prepared)
            image = crop_to_slot(image, width, height)
        else:
            image = apply_effect(crop_to_slot(source, width, height), slot["effect_id"])
        slot_images.append(image)

    image = render_frame(template, slot_images)
    if limit and max(image.shape[:2]) > limit:
        scale = limit / max(image.shape[:2])
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return encode_image(image)


def _render_guest_deliverable_file(
    storage: Storage,
    booking_id: str,
    session_id: str,
    layout: dict,
    frame_templates: dict[str, FrameTemplate],
    face_overlays: FaceOverlayProcessor,
) -> str:
    batch = storage.get_capture_batch(layout["batch_id"])
    if (
        batch is None
        or batch["session_id"] != session_id
        or batch["status"] != "completed"
    ):
        raise ValueError("The selected capture batch is not complete")
    photo_root = storage.photo_dir.resolve()
    final_image = _render_saved_photo_layout(
        storage, layout, frame_templates, face_overlays
    )
    output_dir = (storage.photo_dir / "deliverables" / booking_id).resolve()
    if photo_root not in output_dir.parents:
        raise ValueError("Deliverable output path is invalid")
    output_dir.mkdir(parents=True, exist_ok=True)
    final_path = output_dir / "photobook.jpg"
    final_temp = output_dir / "photobook.jpg.tmp"
    try:
        final_temp.write_bytes(final_image)
        final_temp.replace(final_path)
    finally:
        final_temp.unlink(missing_ok=True)
    return str(final_path.relative_to(photo_root))


async def _run_capture_sequence(app: FastAPI, batch_id: str) -> None:
    storage: Storage = app.state.storage
    iot: IoTManager = app.state.iot
    batch = storage.get_capture_batch(batch_id)
    if batch is None:
        raise ValueError(f"Capture batch not found: {batch_id}")

    session_id = batch["session_id"]
    device_id = batch["device_id"]
    try:
        shot_timeout_sec = int(
            cfg.get("capture_sequence", {}).get("shot_timeout_sec", 60)
        )
        if not 1 <= shot_timeout_sec <= 300:
            raise ValueError("shot_timeout_sec must be between 1 and 300")
        review_timeout_sec = int(
            cfg.get("capture_sequence", {}).get(
                "retake_decision_timeout_sec", 30
            )
        )
        if not 30 <= review_timeout_sec <= 60:
            raise ValueError(
                "retake_decision_timeout_sec must be between 30 and 60"
            )
        for shot_number in range(1, batch["target_count"] + 1):
            batch = storage.get_capture_batch(batch_id)
            if batch is None or batch["status"] == "cancelled":
                return
            session = storage.get_session(session_id)
            if session is None or session["status"] != "active":
                raise RuntimeError("Session ended during capture sequence")

            next_shot_at = time.time() + batch["countdown_sec"]
            storage.update_capture_batch(
                batch_id, "countdown", shot_number, next_shot_at
            )
            while time.time() < next_shot_at:
                await asyncio.sleep(min(0.25, next_shot_at - time.time()))
                batch = storage.get_capture_batch(batch_id)
                if batch is None or batch["status"] == "cancelled":
                    return

            photo_id = str(uuid.uuid4())
            command_id = uuid.uuid4().hex
            storage.create_capture_shot(
                batch_id, shot_number, photo_id, command_id
            )
            updated_batch = storage.update_capture_batch(
                batch_id, "capturing", shot_number
            )
            if updated_batch is None or updated_batch["status"] != "capturing":
                storage.update_capture_shot(
                    photo_id, "failed", "Capture sequence cancelled"
                )
                return
            try:
                iot.publish_capture(
                    device_id, session_id, photo_id=photo_id, command_id=command_id
                )
            except RuntimeError as exc:
                storage.update_capture_shot(photo_id, "failed", str(exc))
                raise

            deadline = time.monotonic() + shot_timeout_sec
            while time.monotonic() < deadline:
                batch = storage.get_capture_batch(batch_id)
                if batch is None or batch["status"] == "cancelled":
                    storage.update_capture_shot(
                        photo_id, "failed", "Capture sequence cancelled"
                    )
                    return
                session = storage.get_session(session_id)
                if session is None or session["status"] != "active":
                    raise RuntimeError("Session ended while waiting for captured photo")

                camera_status = iot.get_camera_status(device_id, command_id)
                if camera_status and camera_status.get("command_id") == command_id:
                    if camera_status.get("status") == "failed":
                        detail = str(camera_status.get("detail", "Pi capture failed"))
                        storage.update_capture_shot(photo_id, "failed", detail)
                        raise RuntimeError(detail)
                    if (
                        camera_status.get("status") == "completed"
                        and storage.get_photo(photo_id) is not None
                    ):
                        break
                await asyncio.sleep(0.2)
            else:
                storage.update_capture_shot(
                    photo_id,
                    "failed",
                    f"Pi did not complete shot {shot_number} within {shot_timeout_sec}s",
                )
                raise TimeoutError(
                    f"Pi did not complete shot {shot_number} within {shot_timeout_sec}s"
                )

        batch = storage.get_capture_batch(batch_id)
        if batch and batch["status"] != "cancelled":
            storage.complete_capture_batch(batch_id, review_timeout_sec)
            booking = storage.get_guest_booking_by_session(session_id)
            if booking and booking["status"] == "capturing":
                storage.transition_guest_booking(
                    booking["booking_id"], "capture_review", "system", "capture_sequence"
                )
    except asyncio.CancelledError:
        storage.cancel_capture_batch(batch_id)
        batch = storage.get_capture_batch(batch_id)
        if batch and batch["attempt_number"] == 2:
            storage.restore_capture_review_after_retake(
                batch_id,
                int(
                    cfg.get("capture_sequence", {}).get(
                        "retake_decision_timeout_sec", 30
                    )
                ),
            )
        booking = storage.get_guest_booking_by_session(session_id)
        if booking and booking["status"] == "capturing":
            target = "capture_review" if batch and batch["attempt_number"] == 2 else "capture_failed"
            storage.transition_guest_booking(
                booking["booking_id"], target, "system", "server_shutdown"
            )
            if target == "capture_failed":
                storage.end_session(session_id)
        raise
    except (RuntimeError, TimeoutError, ValueError) as exc:
        logger.exception("Capture sequence %s failed", batch_id)
        batch = storage.get_capture_batch(batch_id)
        if batch and batch["status"] in {"countdown", "capturing"}:
            storage.update_capture_batch(
                batch_id,
                "failed",
                batch["current_shot"],
                last_error=str(exc),
            )
            if batch["attempt_number"] == 2:
                storage.restore_capture_review_after_retake(
                    batch_id,
                    int(
                        cfg.get("capture_sequence", {}).get(
                            "retake_decision_timeout_sec", 30
                        )
                    ),
                )
            booking = storage.get_guest_booking_by_session(session_id)
            if booking and booking["status"] == "capturing":
                target = "capture_review" if batch and batch["attempt_number"] == 2 else "capture_failed"
                storage.transition_guest_booking(
                    booking["booking_id"], target, "system", "capture_sequence"
                )
                if target == "capture_failed":
                    storage.end_session(session_id)


def _capture_task_finished(app: FastAPI, batch_id: str, task: asyncio.Task) -> None:
    app.state.capture_tasks.pop(batch_id, None)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error(
            "Capture sequence task %s stopped unexpectedly",
            batch_id,
            exc_info=(type(error), error, error.__traceback__),
        )


def _api_token() -> str:
    return str(cfg.get("server", {}).get("static_token", ""))


def _authorized(token: str | None) -> bool:
    expected = _api_token()
    return not expected or (token is not None and hmac.compare_digest(token, expected))


def _require_auth(authorization: str | None) -> None:
    if ADMIN_REQUEST_AUTHENTICATED.get():
        return
    expected = _api_token()
    if expected and not _authorized(
        authorization.removeprefix("Bearer ").strip() if authorization else None
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")


def _require_privileged_auth(authorization: str | None) -> None:
    # Local demo mode: privileged routes follow the optional static-token setting.
    _require_auth(authorization)


def _require_guest_booking(request: Request, booking_id: str, authorization: str | None) -> dict:
    token = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not token:
        raise HTTPException(status_code=401, detail="Missing guest access token")
    booking = request.app.state.storage.get_guest_booking_by_token_hash(secret_hash(token))
    if booking is None or booking["booking_id"] != booking_id:
        raise HTTPException(status_code=401, detail="Guest access token is invalid or expired")
    if (
        booking["status"] == "completed"
        and booking.get("result_expires_at") is not None
        and booking["result_expires_at"] <= time.time()
    ):
        raise HTTPException(status_code=410, detail="Guest result has expired")
    return booking


def _guest_setting(name: str, default: int) -> int:
    value = int(cfg.get("guest", {}).get(name, default))
    if value < 1:
        raise ValueError(f"guest.{name} must be a positive integer")
    return value


async def _guest_cleanup_loop(app: FastAPI) -> None:
    interval = _guest_setting("cleanup_interval_sec", 5)
    while True:
        with app.state.download_lock:
            protected = {
                path for path, count in app.state.download_leases.items() if count > 0
            }
        try:
            cleaned = app.state.storage.cleanup_expired_guest_results(
                time.time(), protected
            )
            if cleaned:
                logger.info("Cleaned %s expired guest result(s)", cleaned)
        except Exception:
            logger.exception("Guest result cleanup failed")
        await asyncio.sleep(interval)


def _leased_file_response(
    request: Request,
    path: Path,
    media_type: str,
    filename: str,
) -> FileResponse:
    key = str(path.resolve())
    with request.app.state.download_lock:
        request.app.state.download_leases[key] = request.app.state.download_leases.get(key, 0) + 1

    def release() -> None:
        with request.app.state.download_lock:
            count = request.app.state.download_leases.get(key, 0)
            if count <= 1:
                request.app.state.download_leases.pop(key, None)
            else:
                request.app.state.download_leases[key] = count - 1

    return FileResponse(
        path,
        media_type=media_type,
        filename=filename,
        background=BackgroundTask(release),
    )


def _payment_packages(studio=None) -> list[dict]:
    if studio is not None:
        return published(studio, _payment_mode(), str(cfg.get("payment", {}).get("currency", "VND")))
    packages = cfg.get("payment", {}).get("packages", [])
    if not isinstance(packages, list):
        raise ValueError("payment.packages must be a list")
    normalized = []
    seen_ids = set()
    for package in packages:
        if not isinstance(package, dict):
            raise ValueError("Each payment package must be a mapping")
        package_id = str(package.get("id", ""))
        name = str(package.get("name", ""))
        amount_env = package.get("amount_env")
        amount = int(os.getenv(amount_env, str(package.get("amount", -1))) if amount_env else package.get("amount", -1))
        if not package_id or not name or amount < 0 or package_id in seen_ids:
            raise ValueError("Payment packages need unique ids, names, and non-negative amounts")
        entitlements = {key: package.get(key, ["*"]) for key in ("frames", "effects", "overlays")}
        if any(not isinstance(items, list) or any(not isinstance(item, str) for item in items)
               for items in entitlements.values()):
            raise ValueError("Package entitlements must be lists of IDs")
        if not entitlements["frames"] or not {"original", "*"} & set(entitlements["effects"]):
            raise ValueError("Each package needs a frame and access to the original photo")
        seen_ids.add(package_id)
        normalized.append(
            {
                "id": package_id,
                "name": name,
                "amount": amount,
                "currency": str(cfg.get("payment", {}).get("currency", "VND")),
                "provider": _payment_mode(),
                "description": str(package.get("description", "")),
                "entitlements": entitlements,
            }
        )
    return normalized


def _payment_mode() -> str:
    return str(cfg.get("payment", {}).get("mode", "simulated"))


def _payos_payment(order: dict) -> dict:
    result = {**order, "provider": "payos"}
    if order["status"] != "pending" or order["expires_at"] <= time.time():
        result.update(checkout_url=None, qr_image=None)
    return result


def _booking_payment(storage, booking_id):
    sepay = storage.get_sepay_order(booking_id)
    if sepay:
        return {**sepay, "provider": "sepay", "qr_image": sepay["qr_image"] if sepay["status"] == "pending" else None}
    order = storage.get_payos_order(booking_id=booking_id)
    return _payos_payment(order) if order else storage.get_simulated_payment_for_booking(booking_id)


def _sepay_service(path: str, payload: dict | None = None, limit: int = 16384) -> dict:
    key = os.getenv("PHOTOBOOTH_PAYMENT_SERVICE_KEY", "").strip()
    if not key:
        raise PaymentGatewayError("Chưa cấu hình kết nối tới backend thanh toán.")
    port = int(cfg.get("payment", {}).get("sepay_service_port", 4001))
    connection = HTTPConnection("127.0.0.1", port, timeout=4)
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    try:
        connection.request(
            "POST" if payload is not None else "GET", path,
            body=json.dumps(payload) if payload is not None else None, headers=headers,
        )
        response = connection.getresponse()
        if response.status != 200:
            raise PaymentGatewayError(f"Backend thanh toán từ chối yêu cầu (HTTP {response.status}).")
        order = json.loads(response.read(limit))
        if not isinstance(order, dict):
            raise PaymentGatewayError("Backend thanh toán trả dữ liệu không hợp lệ.")
        return order
    except (OSError, HTTPClientError, ValueError) as exc:
        raise PaymentGatewayError("Không đọc được phản hồi từ backend thanh toán.") from exc
    finally:
        connection.close()


def _sepay_order_request(booking_id: str, payload: dict | None = None) -> dict:
    return _sepay_service(f"/api/internal/photobooth/orders/{booking_id}", payload)


def _sync_sepay_receipts(studio):
    cursor = studio.receipt_cursor()
    remote = _sepay_service(f"/api/internal/photobooth/transfers?after={cursor}", limit=65536)
    for row in remote.get("transfers", []):
        studio.record_receipt("sepay", row["reference"], row["amount"], row["occurred_at"], row["order_code"],
                              row["status"], row["sequence"])
    studio.link_receipts()


def _verify_sepay_order(local: dict, remote: dict) -> str:
    code = remote.get("order_code")
    if (type(code) is not str or not re.fullmatch(r"PB[A-Z0-9]{6}", code)
        or (local["order_code"] is not None and local["order_code"] != code)
        or remote.get("amount") != local["amount"] or remote.get("package_name") != local["package_name"]
        or remote.get("status") not in {"PENDING", "PAID"}):
        raise PaymentGatewayError("Không đối chiếu được đơn thanh toán SePay.")
    return code


async def _sepay_reconcile_loop(app):
    while True:
        await asyncio.sleep(4)
        storage = app.state.storage
        for order in storage.pending_sepay_orders():
            try:
                remote = await asyncio.to_thread(_sepay_order_request, order["booking_id"])
                code = _verify_sepay_order(order, remote)
                if remote["status"] == "PAID":
                    storage.confirm_sepay_order(order["booking_id"], code)
            except PaymentGatewayError as exc:
                logger.warning("Không đối chiếu được đơn SePay %s: %s", order["order_code"], exc)
        if _payment_mode() == "sepay" and os.getenv("PHOTOBOOTH_PAYMENT_SERVICE_KEY", "").strip():
            try:
                await asyncio.to_thread(_sync_sepay_receipts, app.state.studio)
            except (PaymentGatewayError, KeyError, TypeError, ValueError) as exc:
                logger.warning("Chưa đồng bộ được giao dịch SePay: %s", exc)


def _refresh_payos_order(storage, gateway, order):
    remote = gateway.status(order["order_code"])
    link = remote.get("id")
    if (remote.get("orderCode") != order["order_code"] or remote.get("amount") != order["amount"]
        or not isinstance(link, str) or not link.isascii() or not link.isalnum()
        or (order["link_id"] and order["link_id"] != link)):
        raise PaymentGatewayError("Không đối chiếu được giao dịch payOS.")
    if not order["link_id"]:
        url = "https://pay.payos.vn/web/" + link
        storage.save_payos_checkout(order["order_code"], link, url, _kiosk_qr_image(url))
    if remote.get("status") == "PAID" and remote.get("amountPaid") == order["amount"] and remote.get("amountRemaining") == 0:
        storage.settle_payos_order(order["order_code"], link, True)
    elif remote.get("status") in {"CANCELLED", "EXPIRED"} and remote.get("amountPaid") == 0:
        storage.settle_payos_order(order["order_code"], link, False)
    studio = getattr(storage, "studio", None)
    if studio:
        for transaction in remote.get("transactions") or []:
            amount, reference = transaction.get("amount"), transaction.get("reference")
            if type(amount) is not int or amount <= 0 or not isinstance(reference, str) or not reference:
                continue
            try:
                occurred = datetime.fromisoformat(transaction.get("transactionDateTime") or "")
            except ValueError:
                continue
            if occurred.tzinfo is None:
                occurred = occurred.replace(tzinfo=timezone(timedelta(hours=7)))
            status = "matched" if remote.get("status") == "PAID" else "short"
            studio.record_receipt("payos", reference, amount, occurred.timestamp(), order["order_code"], status)


async def _payos_reconcile_loop(app):
    while True:
        await asyncio.sleep(8)
        orders = app.state.storage.pending_payos_orders()
        if not orders:
            continue
        try:
            gateway = PayOS()
        except PaymentGatewayError:
            continue
        for order in orders:
            try:
                await asyncio.to_thread(_refresh_payos_order, app.state.storage, gateway, order)
            except PaymentGatewayError:
                continue


def _package_access(storage, booking) -> dict | None:
    if not booking:
        return None
    order = _booking_payment(storage, booking["booking_id"])
    if order and order["status"] == "confirmed" and order.get("entitlements"):
        return json.loads(order["entitlements"])
    studio = getattr(storage, "studio", None)
    if studio is not None:
        access = studio.active_access()
        if storage.has_guest_payment_test_pass(booking["booking_id"]) and "mint_duo_2" not in access["frames"]:
            access["frames"].append("mint_duo_2")
        return access
    return None


def _includes(access, kind: str, value: str | None) -> bool:
    return value is None or access is None or "*" in access[kind] or value in access[kind]


def _require_access(access, kind, value):
    if not _includes(access, kind, value):
        raise HTTPException(status_code=403, detail="Mục này không có trong gói đã mua.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage = Storage()
    storage.interrupt_active_capture_batches()
    storage.recover_guest_operations()
    analyzer = FrameAnalyzer()
    face_overlays = FaceOverlayProcessor()
    frame_templates = load_frame_templates(PHOTO_EFFECTS_DIR)
    studio = StudioStore(storage)
    manifest = json.loads((PHOTO_EFFECTS_DIR / "manifest.json").read_text(encoding="utf-8"))
    filter_names = {item["id"]: item["name"] for item in manifest.get("filters", []) if "id" in item and "name" in item}
    studio.seed(_payment_packages(), frame_templates, face_overlays,
                int(cfg.get("capture_sequence", {}).get("photo_count", 8)), filter_names)
    iot = IoTManager(storage)
    app.state.storage = storage
    app.state.analyzer = analyzer
    app.state.face_overlays = face_overlays
    app.state.frame_templates = frame_templates
    app.state.studio = storage.studio = studio
    studio.install_assets(app.state)
    app.state.iot = iot
    app.state.admin_state_lock = threading.Lock()
    app.state.frame_history = {}
    app.state.latest_results = {}
    app.state.result_history = {}
    app.state.gesture_controls = {}
    app.state.gesture_scopes = {}
    app.state.kiosk_presence = {}
    app.state.review_gestures = {}
    app.state.capture_tasks = {}
    app.state.download_lock = threading.Lock()
    app.state.download_leases = {}
    cleanup_task = asyncio.create_task(_guest_cleanup_loop(app))
    payos_task = asyncio.create_task(_payos_reconcile_loop(app))
    sepay_task = asyncio.create_task(_sepay_reconcile_loop(app))
    iot.start()
    if not _api_token():
        logger.warning("PHOTOBOOTH_STATIC_TOKEN is empty; API endpoints are unauthenticated")
    try:
        yield
    finally:
        cleanup_task.cancel()
        payos_task.cancel()
        sepay_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass
        await asyncio.gather(payos_task, sepay_task, return_exceptions=True)
        capture_tasks = list(app.state.capture_tasks.values())
        for task in capture_tasks:
            task.cancel()
        if capture_tasks:
            await asyncio.gather(*capture_tasks, return_exceptions=True)
        iot.stop()
        analyzer.close()
        face_overlays.close()
        storage.close()


app = FastAPI(title="AI Smart Photobooth Server", lifespan=lifespan)
app.include_router(studio_router)


@app.middleware("http")
async def authorize_admin_operations(request: Request, call_next):
    path = request.url.path
    admin_api = path.startswith("/api/v1/admin/") and not path.startswith(("/api/v1/admin/auth/", "/api/v1/admin/studio/"))
    legacy_tools = (
        (request.method in {"GET", "HEAD"} and (path == "/api/v1/photos" or path.startswith("/api/v1/photos/")))
        or path == "/api/v1/telemetry"
        or (path.startswith("/api/v1/sessions/") and any(part in path for part in (
            "/capture", "/photo-layout", "/face-overlay",
        )))
        or (path.startswith("/api/v1/devices/") and path.endswith("/led"))
    )
    if legacy_tools and _api_token() and _authorized(request.headers.get("authorization", "").removeprefix("Bearer ").strip()):
        return await call_next(request)
    if admin_api or legacy_tools:
        try:
            user = admin_actor(request, "owner", "operator")
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                same_origin(request)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        marker = ADMIN_REQUEST_AUTHENTICATED.set(True)
        try:
            response = await call_next(request)
            if request.method not in {"GET", "HEAD", "OPTIONS"} and response.status_code < 400:
                studio = request.app.state.studio
                with studio.change():
                    studio.audit(user["id"], "operations." + request.method.lower(), path)
            return response
        finally:
            ADMIN_REQUEST_AUTHENTICATED.reset(marker)
    return await call_next(request)
_cors_origins = cfg.get("server", {}).get("cors_allowed_origins", [])
if not isinstance(_cors_origins, list) or any(not isinstance(origin, str) for origin in _cors_origins):
    raise ValueError("server.cors_allowed_origins must be a list of origins")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "If-None-Match"],
    expose_headers=["ETag"],
)


@app.post(
    "/api/v1/kiosk/devices/{device_id}/guest-bookings",
    response_model=GuestBookingCreated,
    status_code=201,
)
def create_guest_booking(
    device_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    try:
        qr_ttl = _guest_setting("qr_nonce_ttl_sec", 600)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    code = new_secret()
    qr_url = _guest_qr_url(request, code)
    qr_image = _kiosk_qr_image(qr_url)
    try:
        booking = request.app.state.storage.create_guest_booking(
            device_id, secret_hash(code), time.time() + qr_ttl
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return GuestBookingCreated(
        booking_id=booking["booking_id"],
        device_id=device_id,
        status=booking["status"],
        qr_url=qr_url,
        qr_image=qr_image,
        qr_expires_at=booking["qr_expires_at"],
    )


@app.get("/kiosk", include_in_schema=False)
def kiosk_page():
    return FileResponse(ADMIN_PAGE.with_name("kiosk.html"), headers={"Cache-Control": "no-store"})


def _guest_qr_url(request: Request, code: str) -> str:
    settings = cfg.get("guest", {})
    api_base = str(settings.get("public_api_base_url") or "").strip()
    if not api_base:
        incoming = urlsplit(str(request.base_url))
        if incoming.hostname in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
            server = cfg.get("server", {})
            host = server.get("client_host", "127.0.0.1")
            api_base = f"{incoming.scheme}://{host}:{incoming.port or server.get('http_port', 8000)}"
        else:
            api_base = f"{incoming.scheme}://{incoming.netloc}"
    try:
        api = urlsplit(api_base)
        fallback = urlsplit(settings.get("web_fallback_base_url") or f"{api_base.rstrip('/')}/guest")
        if any(p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password
               for p in (api, fallback)):
            raise ValueError("Expected an absolute HTTP(S) URL")
        if api.path not in {"", "/"} or api.query or api.fragment:
            raise ValueError("Expected an API origin without a path")
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=500, detail="Invalid guest API or web fallback URL") from exc
    query = dict(parse_qsl(fallback.query, keep_blank_values=True))
    query.update(code=code, api=f"{api.scheme}://{api.netloc}")
    return urlunsplit((fallback.scheme, fallback.netloc, fallback.path, urlencode(query), fallback.fragment))


def _kiosk_qr_image(url: str) -> str:
    try:
        modules = cv2.QRCodeEncoder_create().encode(url)
        modules = cv2.copyMakeBorder(modules, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
        image = cv2.resize(modules, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
        success, png = cv2.imencode(".png", image)
    except cv2.error as exc:
        raise HTTPException(status_code=422, detail="Could not generate guest QR") from exc
    if not success:
        raise HTTPException(status_code=500, detail="Could not encode guest QR")
    return "data:image/png;base64," + b64encode(png.tobytes()).decode("ascii")


@app.put("/api/v1/kiosk/devices/{device_id}/presence")
async def report_kiosk_presence(
    device_id: str, request: Request, active: bool = Body(embed=True),
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    reports = request.app.state.kiosk_presence
    now = time.monotonic()
    for key in [key for key, (_, seen) in reports.items() if now - seen > 10]:
        del reports[key]
    reports[device_id] = (active, now)
    return {"active": active}


@app.get("/api/v1/kiosk/devices/{device_id}/state")
def kiosk_state(
    device_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
    after: int | None = Query(default=None, ge=0),
    watching: str | None = Query(default=None, max_length=100),
    catalog: bool = True,
    catalog_scope: str | None = Query(default=None, max_length=100),
):
    _require_privileged_auth(authorization)
    storage: Storage = request.app.state.storage
    booking = storage.get_open_guest_booking_for_device(device_id)
    previous = storage.get_guest_booking(watching) if watching and not booking else None
    if previous and previous["device_id"] != device_id:
        previous = None
    previous_batch = (
        storage.get_latest_capture_batch(previous["session_id"])
        if previous and previous["status"] == "capture_failed" and previous["session_id"] else None
    )
    can_capture, capture_message, live_session_id = _capture_readiness(request, device_id)
    session_id = booking["session_id"] if booking else None
    selected_session_id = session_id or live_session_id
    session = storage.get_session(selected_session_id) if selected_session_id else None
    with request.app.state.admin_state_lock:
        snapshot = request.app.state.latest_results.get(device_id)
    controls = snapshot["result"] if snapshot and snapshot["result"]["session_id"] == live_session_id else {}
    analyzer = request.app.state.analyzer
    review = storage.get_capture_review(session_id) if session_id else None
    review_batch = storage.get_capture_batch(review["batch_id"]) if review else None
    presence = getattr(request.app.state, "kiosk_presence", {}).get(device_id)
    access = _package_access(storage, booking)
    payment = _booking_payment(storage, booking["booking_id"]) if booking else None
    scope = (payment["payment_id"] if payment and payment["status"] == "confirmed"
             else blake2s(json.dumps(access).encode(), digest_size=8).hexdigest())
    include_catalog = catalog or (catalog_scope is not None and catalog_scope != scope)
    return {
        "presence_active": presence[0] if presence and time.monotonic() - presence[1] <= 10 else None,
        "inputs": request.app.state.iot.kiosk_inputs(device_id, after),
        "last_status": previous["status"] if previous else None,
        "last_capture_error": previous_batch["last_error"] if previous_batch else None,
        "result": (
            {
                "booking_id": previous["booking_id"],
                "expires_at": previous["result_expires_at"],
                "claimed": previous["redeemed_at"] is not None,
            }
            if previous and previous["status"] == "completed"
            and (previous["result_expires_at"] or 0) > time.time() else None
        ),
        "capture_ready": can_capture,
        "capture_message": capture_message,
        "default_effect_id": session["effect_id"] if session and _includes(access, "effects", session["effect_id"]) else "original",
        "default_overlay_id": session["face_overlay_id"] if session and _includes(access, "overlays", session["face_overlay_id"]) else None,
        "catalog_scope": scope,
        "gesture": {
            "available": analyzer.available,
            "reason": analyzer.unavailable_reason,
            "active": controls.get("control_active", False),
            "detected": controls.get("selected_gesture"),
            "score": controls.get("selected_gesture_score", 0),
            "action": controls.get("last_action"),
        },
        "face_overlay_available": request.app.state.face_overlays.available,
        "payment_packages": _payment_packages(getattr(storage, "studio", None)) if booking and booking["status"] == "created" else [],
        "payment": PaymentInfo.model_validate(payment).model_dump() if payment else None,
        "face_overlays": (
            [overlay for overlay in request.app.state.face_overlays.catalog()
             if _includes(access, "overlays", overlay["overlay_id"])]
            if include_catalog and request.app.state.face_overlays.available else []
        ),
        "effects": [effect for effect in list_effects() if _includes(access, "effects", effect["effect_id"])] if include_catalog else [],
        "photos": [
            {"photo_id": photo["photo_id"], "sequence_number": photo["sequence_number"],
             "style": photo.get("style") or (review_batch.get("style") if review_batch else None)}
            for photo in _kiosk_review_photos(storage, booking, review)
        ],
        "device_id": device_id,
        "booking": (
            {
                "booking_id": booking["booking_id"],
                "status": booking["status"],
                "qr_redeemed": booking["redeemed_at"] is not None,
                "qr_expires_at": booking["qr_expires_at"],
                "guest_expires_at": booking["guest_expires_at"],
            }
            if booking
            else None
        ),
        "active_session_id": live_session_id,
        "capture_sequence": (
            storage.get_latest_capture_batch(session_id) if session_id else None
        ),
        "capture_review": review,
        "photo_layout": storage.get_photo_layout(session_id)
        if session_id and booking["status"] == "editing" else None,
        "frame_templates": [
            template.public_dict()
            for template in request.app.state.frame_templates.values()
            if _includes(access, "frames", template.frame_id)
        ] if include_catalog else [],
    }


@app.get("/api/v1/kiosk/devices/{device_id}/inputs")
async def kiosk_inputs(
    device_id: str, request: Request, after: int | None = Query(default=None, ge=0),
    wait: float = Query(default=0, ge=0, le=2),
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    iot = request.app.state.iot
    deadline = time.monotonic() + wait
    while True:
        inputs = iot.kiosk_inputs(device_id, after)
        if inputs["actions"] or after is None or time.monotonic() >= deadline:
            return inputs
        await asyncio.sleep(0.075)


@app.get("/api/v1/kiosk/devices/{device_id}/camera")
def kiosk_camera(
    device_id: str, request: Request, effect_id: str = "original",
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    if effect_id not in EFFECTS:
        raise HTTPException(status_code=422, detail="Unsupported image effect")
    with request.app.state.admin_state_lock:
        frames = request.app.state.frame_history.get(device_id)
        image = frames[-1][1] if frames else None
    if image is None:
        raise HTTPException(status_code=404, detail="No camera frame")
    _, _, session_id = _capture_readiness(request, device_id)
    storage = request.app.state.storage
    session = storage.get_session(session_id) if session_id else None
    overlay = session.get("face_overlay_id") if session else None
    booking = storage.get_open_guest_booking_for_device(device_id)
    access = _package_access(storage, booking)
    overlay_ids = [overlay] if overlay and _includes(access, "overlays", overlay) else []
    positions = None
    if booking and booking["status"] == "capturing" and booking["session_id"]:
        batch = storage.get_active_capture_batch(booking["session_id"])
        if batch and batch.get("style"):
            effect_id = batch["style"]["effect_id"]
            overlay_ids = batch["style"]["face_overlay_ids"]
            positions = batch["style"].get("sticker_positions")
    _require_access(access, "effects", effect_id)
    if effect_id != "original" or overlay_ids:
        try:
            image, _, _ = _process_uploaded_photo(
                image, effect_id, 1, overlay_ids, request.app.state.face_overlays, positions
            )
        except (FaceLandmarkerUnavailable, ValueError):
            image = encode_image(apply_effect(decode_image(image), effect_id))
    return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _validate_photo_style(access, style: PhotoStyle, overlays: FaceOverlayProcessor) -> dict:
    _require_access(access, "effects", style.effect_id)
    if style.effect_id not in EFFECTS:
        raise HTTPException(status_code=422, detail="Unsupported image effect")
    for overlay_id in style.face_overlay_ids:
        _require_access(access, "overlays", overlay_id)
        if overlay_id not in overlays.overlays:
            raise HTTPException(status_code=422, detail="Unsupported face overlay")
    if style.face_overlay_ids and not overlays.available:
        raise HTTPException(status_code=503, detail="Face Landmarker is unavailable")
    ids = list(dict.fromkeys(style.face_overlay_ids))
    type_map = access.get("asset_types") if access else None
    if type_map is not None:
        types = [type_map[key] for key in ids if type_map.get(key)]
        if len(types) != len(set(types)):
            raise HTTPException(422, detail="Mỗi ảnh chỉ dùng một sticker trong mỗi loại.")
    positions = {}
    for key, position in style.sticker_positions.items():
        asset_id, separator, index = key.rpartition(":")
        if separator and asset_id in ids and re.fullmatch(r"0|[1-9][0-9]?", index):
            positions[key] = position.model_dump()
    return {"effect_id": style.effect_id, "face_overlay_ids": ids, "sticker_positions": positions}


def _guest_camera_frame(state, booking: dict) -> tuple[bytes, float]:
    if booking["status"] not in {"ready_to_capture", "capturing"}:
        raise HTTPException(status_code=409, detail="Camera preview is unavailable for this booking")
    with state.admin_state_lock:
        history = state.frame_history.get(booking["device_id"])
        latest = state.latest_results.get(booking["device_id"])
        image = history[-1][1] if history and latest and time.time() - latest["received_at"] <= 10 else None
    if image is None:
        raise HTTPException(status_code=404, detail="No camera frame")
    return image, latest["received_at"]


@app.get("/api/v1/guest/bookings/{booking_id}/camera")
def guest_camera(
    booking_id: str, request: Request, effect_id: str = "original",
    overlay_ids: list[str] = Query(default=[], max_length=12),
    positions: str | None = Query(default=None, max_length=8192),
    authorization: str | None = Header(default=None),
    if_none_match: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    state = request.app.state
    image, received_at = _guest_camera_frame(state, booking)
    style = _preview_photo_style(_package_access(state.storage, booking), effect_id, overlay_ids,
                                 positions, state.face_overlays)
    etag = '"' + blake2s(json.dumps([booking_id, received_at, style]).encode(), digest_size=12).hexdigest() + '"'
    headers = {"Cache-Control": "private, no-store", "ETag": etag}
    if if_none_match == etag:
        return Response(status_code=304, headers=headers)
    if effect_id != "original" or style["face_overlay_ids"]:
        image, _, _ = _process_uploaded_photo(image, effect_id, 1, style["face_overlay_ids"],
                                              state.face_overlays, style["sticker_positions"])
    return Response(image, media_type="image/jpeg", headers=headers)


@app.post("/api/v1/guest/bookings/{booking_id}/camera/sticker-layers")
def guest_camera_sticker_layers(booking_id: str, style: PhotoStyle, request: Request,
                                authorization: str | None = Header(default=None)):
    booking = _require_guest_booking(request, booking_id, authorization)
    state = request.app.state
    frame, _ = _guest_camera_frame(state, booking)
    selected = _validate_photo_style(_package_access(state.storage, booking), style, state.face_overlays)
    try:
        image = decode_image(frame)
        return _sticker_layers_response(image, state.face_overlays, selected["face_overlay_ids"])
    except (FaceLandmarkerUnavailable, ValueError, cv2.error) as exc:
        raise HTTPException(status_code=409, detail="Không tải được sticker trên camera.") from exc


@app.get("/api/v1/guest/bookings/{booking_id}/payment/qr-download")
def download_guest_payment_qr(booking_id: str, request: Request,
                              authorization: str | None = Header(default=None)):
    _require_guest_booking(request, booking_id, authorization)
    payment = _booking_payment(request.app.state.storage, booking_id)
    if not payment or payment.get("provider") != "sepay" or not payment.get("qr_image"):
        raise HTTPException(status_code=404, detail="Mã QR thanh toán chưa sẵn sàng.")
    upstream_url = payment["qr_image"]
    connection = HTTPSConnection("img.vietqr.io", timeout=8)
    try:
        max_bytes = 2 * 1024 * 1024
        for _ in range(3):
            upstream = urlsplit(upstream_url)
            if upstream.scheme != "https" or upstream.netloc != "img.vietqr.io" or not upstream.path.startswith("/image/"):
                raise HTTPException(status_code=502, detail="Địa chỉ ảnh VietQR không hợp lệ.")
            upstream_path = urlunsplit(("", "", upstream.path, upstream.query, ""))
            connection.request("GET", upstream_path)
            response = connection.getresponse()
            location = response.getheader("Location")
            if response.status in {301, 302, 303, 307, 308} and location:
                connection.close()
                upstream_url = urljoin(upstream_url, location)
                continue
            media_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if response.status != 200 or media_type not in {"image/png", "image/svg+xml"}:
                raise HTTPException(status_code=502, detail="Không tải được ảnh VietQR.")
            image = response.read(max_bytes + 1)
            if not image or len(image) > max_bytes or (media_type == "image/png" and not image.startswith(b"\x89PNG\r\n\x1a\n")):
                raise HTTPException(status_code=502, detail="Ảnh VietQR không hợp lệ.")
            break
        else:
            raise HTTPException(status_code=502, detail="Ảnh VietQR chuyển hướng quá nhiều lần.")
    except (OSError, HTTPClientError) as exc:
        raise HTTPException(status_code=502, detail="Không tải được ảnh VietQR.") from exc
    finally:
        connection.close()
    suffix = "svg" if media_type == "image/svg+xml" else "png"
    return Response(image, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="photobooth-vietqr.{suffix}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@app.put("/api/v1/kiosk/devices/{device_id}/face-overlay")
def kiosk_set_live_overlay(
    device_id: str, payload: FaceOverlaySelection, request: Request,
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    booking = request.app.state.storage.get_open_guest_booking_for_device(device_id)
    if not booking or booking["status"] != "ready_to_capture":
        raise HTTPException(status_code=409, detail="Chỉ chọn phụ kiện trực tiếp trước khi chụp.")
    _require_access(_package_access(request.app.state.storage, booking), "overlays", payload.overlay_id)
    ready, message, session_id = _capture_readiness(request, device_id)
    if not ready or not session_id:
        raise HTTPException(status_code=503, detail=message)
    processor = request.app.state.face_overlays
    if payload.overlay_id and (not processor.available or payload.overlay_id not in processor.overlays):
        raise HTTPException(status_code=422, detail="Phụ kiện chưa sẵn sàng.")
    updated = request.app.state.storage.update_session_face_overlay(session_id, payload.overlay_id)
    if not updated:
        raise HTTPException(status_code=409, detail="Phiên camera đã kết thúc.")
    return {"overlay_id": updated["face_overlay_id"]}


@app.post(
    "/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/qr",
    response_model=GuestBookingCreated,
)
def rotate_kiosk_guest_qr(
    device_id: str,
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    current = request.app.state.storage.get_guest_booking(booking_id)
    if current is None or current["device_id"] != device_id:
        raise HTTPException(status_code=404, detail="Booking not found for this device")
    try:
        ttl = _guest_setting("qr_nonce_ttl_sec", 600)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    code = new_secret()
    qr_url = _guest_qr_url(request, code)
    qr_image = _kiosk_qr_image(qr_url)
    booking = request.app.state.storage.rotate_guest_booking_qr(
        booking_id, secret_hash(code), time.time() + ttl
    )
    if booking is None:
        raise HTTPException(status_code=409, detail="Booking QR cannot be rotated")
    return GuestBookingCreated(
        booking_id=booking_id,
        device_id=device_id,
        status="created",
        qr_url=qr_url,
        qr_image=qr_image,
        qr_expires_at=booking["qr_expires_at"],
    )


def _kiosk_review_photos(storage: Storage, booking: dict | None, review: dict | None) -> list[dict]:
    if not review or not booking or booking["status"] not in {"capture_review", "editing", "render_failed"}:
        return []
    photos = [
        photo for photo in storage.list_photos(booking["session_id"])
        if photo.get("capture_batch_id") == review["batch_id"]
        and photo.get("is_raw") and photo.get("raw_file_path")
    ]
    return sorted(photos, key=lambda photo: photo.get("sequence_number") or 0)


@app.get("/api/v1/kiosk/devices/{device_id}/photos/{photo_id}/preview")
def kiosk_photo_preview(
    device_id: str,
    photo_id: str,
    request: Request,
    effect_id: str = "original",
    overlay_id: str | None = None,
    overlay_ids: list[str] = Query(default=[], max_length=12),
    positions: str | None = Query(default=None, max_length=8192),
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    if effect_id not in EFFECTS:
        raise HTTPException(status_code=422, detail="Unsupported image effect")
    storage = request.app.state.storage
    booking = storage.get_open_guest_booking_for_device(device_id)
    access = _package_access(storage, booking)
    style = _preview_photo_style(access, effect_id, overlay_ids or ([overlay_id] if overlay_id else []),
                                 positions, request.app.state.face_overlays)
    session_id = booking["session_id"] if booking else None
    review = storage.get_capture_review(session_id) if session_id else None
    photo = next(
        (entry for entry in _kiosk_review_photos(storage, booking, review)
         if entry["photo_id"] == photo_id),
        None,
    )
    if photo is None:
        raise HTTPException(status_code=404, detail="No photo available for this kiosk")
    return _photo_thumbnail(storage, photo, effect_id, request.app.state.face_overlays, style["face_overlay_ids"],
                            size=960, positions=style["sticker_positions"])


@app.get("/api/v1/guest/bookings/{booking_id}/photos/{photo_id}/preview")
def guest_photo_thumbnail(
    booking_id: str, photo_id: str, request: Request, effect_id: str = "original",
    overlay_id: str | None = None,
    overlay_ids: list[str] = Query(default=[], max_length=12),
    positions: str | None = Query(default=None, max_length=8192),
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    access = _package_access(request.app.state.storage, booking)
    selected = _preview_photo_style(access, effect_id, overlay_ids or ([overlay_id] if overlay_id else []),
                                    positions, request.app.state.face_overlays)
    storage = request.app.state.storage
    photo = _require_review_photo(storage, booking, photo_id)
    return _photo_thumbnail(storage, photo, effect_id, request.app.state.face_overlays,
                            selected["face_overlay_ids"], positions=selected["sticker_positions"])


def _preview_photo_style(access, effect_id: str, overlay_ids: list[str], positions: str | None,
                         overlays: FaceOverlayProcessor) -> dict:
    try:
        style = PhotoStyle(effect_id=effect_id, face_overlay_ids=overlay_ids,
                           sticker_positions=json.loads(positions) if positions else {})
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="Invalid sticker placement") from exc
    return _validate_photo_style(access, style, overlays)


def _require_review_photo(storage: Storage, booking: dict, photo_id: str) -> dict:
    session_id = booking["session_id"]
    review = storage.get_capture_review(session_id) if session_id else None
    photo = storage.get_photo(photo_id)
    if not (review and photo and photo["session_id"] == session_id
            and photo["capture_batch_id"] == review["batch_id"]
            and photo["is_raw"] and photo.get("raw_file_path")):
        raise HTTPException(status_code=404, detail="Photo does not belong to this booking")
    return photo


def _read_thumbnail(storage: Storage, photo: dict, size: int):
    path = (storage.photo_dir / photo["raw_file_path"]).resolve()
    if storage.photo_dir.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Photo file is unavailable")
    image = cv2.imread(str(path), cv2.IMREAD_REDUCED_COLOR_2)
    if image is None:
        raise ValueError("Could not read capture image")
    scale = min(1.0, size / max(image.shape[:2]))
    if scale < 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return image


@app.post("/api/v1/guest/bookings/{booking_id}/photos/{photo_id}/sticker-layers")
def guest_sticker_layers(booking_id: str, photo_id: str, style: PhotoStyle, request: Request,
                         authorization: str | None = Header(default=None)):
    booking = _require_guest_booking(request, booking_id, authorization)
    state = request.app.state
    photo = _require_review_photo(state.storage, booking, photo_id)
    selected = _validate_photo_style(_package_access(state.storage, booking), style, state.face_overlays)
    try:
        image = _read_thumbnail(state.storage, photo, 480)
        return _sticker_layers_response(image, state.face_overlays, selected["face_overlay_ids"], photo.get("face_landmarks"))
    except (OSError, FaceLandmarkerUnavailable, ValueError, cv2.error) as exc:
        raise HTTPException(status_code=409, detail="Không tải được sticker của ảnh.") from exc


def _sticker_layers_response(image, overlays: FaceOverlayProcessor, overlay_ids: list[str], landmarks=None) -> dict:
    layers, _ = overlays.prepare(image, overlay_ids, landmarks, allow_manual_placement=True)
    height, width = image.shape[:2]
    values = []
    for layer in layers:
        layer_height, layer_width = layer.image.shape[:2]
        ok, encoded = cv2.imencode(".png", layer.image)
        if ok:
            values.append({"key": layer.key, "x": (layer.x + layer_width / 2) / width,
                           "y": (layer.y + layer_height / 2) / height,
                           "has_face": layer.has_face,
                           "width": layer_width / width, "height": layer_height / height,
                           "image": "data:image/png;base64," + b64encode(encoded).decode("ascii")})
    return {"width": width, "height": height, "layers": values}


def _photo_thumbnail(
    storage: Storage, photo: dict, effect_id: str,
    overlays: FaceOverlayProcessor, overlay_id: str | list[str] | None = None, size: int = 480,
    positions: dict | None = None,
):
    overlay_ids = [overlay_id] if isinstance(overlay_id, str) else (overlay_id or [])
    if any(asset_id not in overlays.overlays for asset_id in overlay_ids):
        raise HTTPException(status_code=422, detail="Unsupported face overlay")
    try:
        image = _read_thumbnail(storage, photo, size)
        prepared, _ = overlays.prepare(image, overlay_ids or None, photo.get("face_landmarks"), positions,
                                        allow_manual_placement=True)
        image = apply_effect(image, effect_id)
        overlays.composite(image, prepared)
        jpeg = encode_image(image)
    except FaceLandmarkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (OSError, ValueError, cv2.error) as exc:
        raise HTTPException(status_code=409, detail="Could not generate the photo preview") from exc
    return Response(content=jpeg, media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=10", "Vary": "Authorization"})


@app.get("/api/v1/guest/bookings/{booking_id}/face-overlays/{overlay_id}")
def guest_face_overlay_asset(
    booking_id: str, overlay_id: str, request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    _require_access(_package_access(request.app.state.storage, booking), "overlays", overlay_id)
    return _face_overlay_asset(request, overlay_id)


@app.get("/api/v1/kiosk/devices/{device_id}/face-overlays/{overlay_id}")
def kiosk_face_overlay_asset(
    device_id: str, overlay_id: str, request: Request,
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    storage = request.app.state.storage
    booking = storage.get_open_guest_booking_for_device(device_id)
    _require_access(_package_access(storage, booking), "overlays", overlay_id)
    return _face_overlay_asset(request, overlay_id)


def _face_overlay_asset(request: Request, overlay_id: str):
    processor = request.app.state.face_overlays
    if overlay_id not in processor.overlays:
        raise HTTPException(status_code=404, detail="Face overlay not found")
    return FileResponse(
        getattr(processor, "paths", {}).get(overlay_id, processor.asset_dir / overlay_id / "overlay.png"),
        media_type="image/png", headers={"Cache-Control": "private, max-age=3600"},
    )


@app.post("/api/v1/kiosk/devices/{device_id}/buttons")
def kiosk_button(
    device_id: str,
    payload: KioskButtonInput,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    try:
        return request.app.state.storage.record_kiosk_button(
            device_id,
            payload.booking_id,
            payload.command_id,
            payload.screen_key,
            payload.action,
            payload.item_count,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/v1/guest/redeem", response_model=GuestBookingRedeemed)
def redeem_guest_booking(payload: GuestBookingRedeem, request: Request):
    try:
        access_ttl = _guest_setting("access_token_ttl_sec", 86400)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    storage = request.app.state.storage
    code = payload.code
    now = time.time()
    if code == "0":
        if os.getenv("PHOTOBOOTH_LOCAL_TEST_CODE") != "1":
            raise HTTPException(status_code=410, detail="Mã phiên thử chỉ dùng khi máy chủ bật chế độ thử.")
        device_id = cfg.get("mqtt", {}).get("device_id")
        if not device_id:
            raise HTTPException(status_code=503, detail="Chưa cấu hình mqtt.device_id cho phiên thử.")
        code = new_secret()
        try:
            storage.create_guest_booking(device_id, secret_hash(code), now + 60)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail="Kiosk đã có phiên đang hoạt động. Hãy dùng phiên hiện tại.") from exc
        access_ttl = min(access_ttl, 1800)

    token = new_secret()
    booking = storage.redeem_guest_booking(
        secret_hash(code), secret_hash(token), now + access_ttl
    )
    if booking is None:
        raise HTTPException(status_code=410, detail="QR code is invalid, expired, or already used")
    return GuestBookingRedeemed(
        booking_id=booking["booking_id"],
        session_id=booking["session_id"],
        status=booking["status"],
        access_token=token,
        expires_at=booking["guest_expires_at"],
    )


@app.get("/api/v1/guest/bookings/{booking_id}", response_model=GuestBookingInfo)
def get_guest_booking(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    return GuestBookingInfo(
        booking_id=booking["booking_id"],
        session_id=booking["session_id"],
        device_id=booking["device_id"],
        status=booking["status"],
        created_at=booking["created_at"],
        updated_at=booking["updated_at"],
        guest_expires_at=booking["guest_expires_at"],
        result_expires_at=booking["result_expires_at"],
        payment_test_passed=request.app.state.storage.has_guest_payment_test_pass(booking_id),
        capture_sequence=(
            request.app.state.storage.get_latest_capture_batch(booking["session_id"])
            if booking["session_id"]
            else None
        ),
        capture_review=(
            request.app.state.storage.get_capture_review(booking["session_id"])
            if booking["session_id"]
            else None
        ),
        server_time=time.time(),
    )


@app.post("/api/v1/guest/bookings/{booking_id}/capture-sequence")
async def start_guest_capture_sequence(
    booking_id: str,
    request: Request,
    style: PhotoStyle | None = None,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    return _start_booking_capture(request, booking, "guest", style)


@app.post("/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/capture-sequence")
async def start_kiosk_capture_sequence(
    device_id: str,
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    booking = request.app.state.storage.get_guest_booking(booking_id)
    if not booking or booking["device_id"] != device_id:
        raise HTTPException(status_code=404, detail="Booking not found for this device")
    return _start_booking_capture(request, booking, "kiosk")


def _start_booking_capture(
    request: Request | WebSocket, booking: dict, actor: str, style: PhotoStyle | None = None
) -> dict:
    storage: Storage = request.app.state.storage
    booking_id = booking["booking_id"]
    if booking["status"] != "ready_to_capture":
        raise HTTPException(status_code=409, detail="Booking is not approved for capture")
    _require_sepay_capture_payment(storage, booking_id)
    selected_style = _validate_photo_style(_package_access(storage, booking), style, request.app.state.face_overlays) if style is not None else None
    ready, message, session_id = _capture_readiness(request, booking["device_id"])
    if not ready or not session_id:
        raise HTTPException(status_code=503, detail=message)
    if storage.get_active_capture_batch(session_id):
        raise HTTPException(status_code=409, detail="Camera đang chạy một lượt chụp. Hãy chờ lượt đó kết thúc.")
    owner = storage.get_guest_booking_by_session(session_id)
    if (owner and owner["booking_id"] != booking_id) or (not owner and storage.get_capture_review(session_id)):
        storage.end_session(session_id)
        raise HTTPException(
            status_code=409,
            detail="Camera đang chuyển sang phiên mới. Khi báo Sẵn sàng, hãy nhấn Bắt đầu chụp lại.",
        )
    try:
        storage.attach_guest_booking_session(booking_id, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    batch = _create_capture_sequence(request, session_id, style=selected_style)
    storage.transition_guest_booking(booking_id, "capturing", actor, booking_id)
    return batch


def _capture_readiness(request: Request | WebSocket, device_id: str) -> tuple[bool, str, str | None]:
    if not request.app.state.iot.connected:
        return False, "Server chưa kết nối MQTT. Kiểm tra broker trước khi chụp.", None
    with request.app.state.admin_state_lock:
        latest = request.app.state.latest_results.get(device_id)
    if latest and time.time() - latest["received_at"] <= 10:
        session_id = latest["result"].get("session_id")
        session = request.app.state.storage.get_session(session_id) if session_id else None
        if session and session["device_id"] == device_id and session["status"] == "active":
            return True, "Camera và MQTT đã sẵn sàng.", session_id
    return False, "Chưa nhận được hình ảnh trực tiếp từ Pi. Kiểm tra client Pi và Device ID.", None


@app.post("/api/v1/guest/bookings/{booking_id}/capture-sequence/retake")
async def retake_guest_capture_sequence(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_guest_booking(request, booking_id, authorization)
    raise HTTPException(409, detail="Mỗi phiên chỉ có một lượt chụp.")


@app.post("/api/v1/guest/bookings/{booking_id}/capture-sequence/cancel")
def cancel_guest_capture_sequence(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    storage: Storage = request.app.state.storage
    booking = _require_guest_booking(request, booking_id, authorization)
    if booking["status"] != "capturing" or not booking["session_id"]:
        raise HTTPException(status_code=409, detail="Booking has no active capture sequence")
    batch = storage.get_active_capture_batch(booking["session_id"])
    if batch is None:
        raise HTTPException(status_code=404, detail="No active capture sequence")
    storage.cancel_capture_batch(batch["batch_id"])
    target = "capture_review" if batch["attempt_number"] == 2 else "capture_failed"
    updated = storage.transition_guest_booking(
        booking_id, target, "guest", booking_id
    )
    if batch["attempt_number"] == 2:
        timeout_sec = int(cfg.get("capture_sequence", {}).get("retake_decision_timeout_sec", 30))
        storage.restore_capture_review_after_retake(batch["batch_id"], timeout_sec)
    else:
        storage.end_session(booking["session_id"])
    return {"batch_id": batch["batch_id"], "status": "cancelled", "booking": updated}


@app.post("/api/v1/guest/bookings/{booking_id}/capture-review/continue")
async def continue_guest_capture_review(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    return _continue_booking_review(request, booking, "guest")


@app.post("/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/capture-review/continue")
async def continue_kiosk_capture_review(
    device_id: str, booking_id: str, request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _kiosk_booking(request, device_id, booking_id, authorization)
    return _continue_booking_review(request, booking, "kiosk")


def _continue_booking_review(request: Request, booking: dict, actor: str):
    storage: Storage = request.app.state.storage
    booking_id = booking["booking_id"]
    if booking["status"] != "capture_review" or not booking["session_id"]:
        raise HTTPException(status_code=409, detail="Booking is not in capture review")
    review = storage.decide_capture_review(booking["session_id"])
    if review is None:
        raise HTTPException(status_code=404, detail="No capture review is pending")
    if review["status"] == "retake_started":
        raise HTTPException(status_code=409, detail="Retake is still in progress")
    storage.transition_guest_booking(booking_id, "editing", actor, booking_id)
    return review


@app.get(
    "/api/v1/guest/bookings/{booking_id}/payment-packages",
    response_model=list[dict],
)
def list_guest_payment_packages(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_guest_booking(request, booking_id, authorization)
    try:
        return _payment_packages(getattr(request.app.state.storage, "studio", None))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=500, detail="Payment package configuration is invalid") from exc


@app.post(
    "/api/v1/guest/bookings/{booking_id}/payment-intent",
    response_model=PaymentInfo,
    status_code=201,
)
def create_guest_payment_intent(
    booking_id: str,
    payload: SimulatedPaymentRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_guest_booking(request, booking_id, authorization)
    return _submit_booking_payment(request, booking_id, payload, "guest")


def _kiosk_booking(request: Request, device_id: str, booking_id: str, authorization: str | None) -> dict:
    _require_privileged_auth(authorization)
    booking = request.app.state.storage.get_guest_booking(booking_id)
    if not booking or booking["device_id"] != device_id:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên trên kiosk này.")
    return booking


@app.post("/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/payment-intent",
          response_model=PaymentInfo, status_code=201)
def create_kiosk_payment_intent(
    device_id: str,
    booking_id: str,
    payload: SimulatedPaymentRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _kiosk_booking(request, device_id, booking_id, authorization)
    return _submit_booking_payment(request, booking_id, payload, "kiosk")


def _submit_booking_payment(request: Request, booking_id: str, payload: SimulatedPaymentRequest, actor: str):
    storage = request.app.state.storage
    try:
        existing = _booking_payment(storage, booking_id)
        if existing:
            if existing["package_id"] != payload.package_id:
                raise HTTPException(409, detail="Phiên đã tạo đơn cho một gói khác.")
            if existing.get("provider") == "sepay" and not existing.get("order_code"):
                return _submit_sepay_payment(storage, booking_id, {**existing, "id": existing["package_id"], "name": existing["package_name"]})
            if existing.get("provider") == "payos" and not existing.get("checkout_url") and existing["status"] == "pending":
                return _submit_payos_payment(storage, booking_id, {**existing, "id": existing["package_id"], "name": existing["package_name"]})
            return existing
        package = next(
            (item for item in _payment_packages(getattr(storage, "studio", None)) if item["id"] == payload.package_id),
            None,
        )
        if package is None:
            raise HTTPException(status_code=409, detail="Gói đã ngừng bán. Hãy tải lại danh sách.")
        if payload.package_revision is not None and payload.package_revision != package.get("revision"):
            raise HTTPException(409, detail="Gói vừa được cập nhật. Hãy xem lại thông tin và xác nhận lại.")
        if _payment_mode() == "sepay":
            if package["amount"] <= 0 or package["currency"] != "VND":
                raise HTTPException(status_code=503, detail="Giá gói thanh toán chưa được cấu hình.")
            return _submit_sepay_payment(request.app.state.storage, booking_id, package)
        if _payment_mode() == "payos":
            if package["amount"] <= 0 or package["currency"] != "VND":
                raise HTTPException(status_code=503, detail="Giá gói thanh toán chưa được cấu hình.")
            return _submit_payos_payment(request.app.state.storage, booking_id, package)
        if _payment_mode() != "simulated":
            raise HTTPException(status_code=503, detail="Chế độ thanh toán chưa được cấu hình.")
        payment = request.app.state.storage.create_simulated_payment(
            booking_id,
            package["id"],
            package["name"],
            package["amount"],
            package["currency"],
            actor,
            entitlements=package["entitlements"],
        )
    except HTTPException:
        raise
    except PaymentGatewayError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return payment


def _submit_sepay_payment(storage, booking_id: str, package: dict) -> dict:
    order = storage.reserve_sepay_order(booking_id, package)
    if not order["order_code"]:
        booking = storage.get_guest_booking(booking_id)
        if booking["status"] != "payment_pending":
            raise ValueError("Phiên không còn nhận thanh toán.")
        remote = _sepay_order_request(booking_id, {
            "booth_id": booking["device_id"], "package_name": order["package_name"], "amount": order["amount"],
        })
        code = _verify_sepay_order(order, remote)
        qr_url = remote.get("qr_url", "")
        parsed = urlsplit(qr_url)
        params = parse_qsl(parsed.query)
        if (parsed.scheme != "https" or parsed.netloc != "img.vietqr.io" or not parsed.path.startswith("/image/")
            or ("addInfo", code) not in params or ("amount", str(order["amount"])) not in params):
            raise PaymentGatewayError("Backend thanh toán trả mã QR không hợp lệ.")
        storage.save_sepay_checkout(booking_id, code, qr_url)
        if remote["status"] == "PAID":
            storage.confirm_sepay_order(booking_id, code)
    return _booking_payment(storage, booking_id)


def _payment_test_enabled() -> bool:
    return os.getenv("PHOTOBOOTH_TEST_PAYMENT_PASS") == "1"


def _require_sepay_capture_payment(storage, booking_id: str) -> None:
    if storage.has_guest_payment_test_pass(booking_id):
        if _payment_test_enabled():
            return
        order = _booking_payment(storage, booking_id)
        if not order or order["status"] != "confirmed":
            raise HTTPException(status_code=409, detail="Chế độ bỏ qua thanh toán đã tắt.")
    if _payment_mode() == "sepay":
        payment = storage.get_sepay_order(booking_id)
        if not payment or payment["status"] != "confirmed":
            raise HTTPException(status_code=409, detail="Phiên chưa được xác nhận thanh toán SePay.")


def _submit_payos_payment(storage, booking_id, package):
    gateway = PayOS()
    ttl = int(cfg.get("payment", {}).get("checkout_ttl_sec", 600))
    if not 60 <= ttl <= 1800:
        raise PaymentGatewayError("Thời hạn thanh toán phải từ 60 đến 1800 giây.")
    with PAYOS_CREATE_LOCK:
        order = storage.reserve_payos_order(booking_id, package, ttl)
        if order["checkout_url"] or order["status"] != "pending":
            return _payos_payment(order)
        if time.time() >= order["expires_at"]:
            raise PaymentGatewayError("Yêu cầu thanh toán đã hết hạn.")
        try:
            remote = gateway.create(order)
        except PaymentGatewayError:
            _refresh_payos_order(storage, gateway, order)
        else:
            link, url = remote.get("paymentLinkId"), remote.get("checkoutUrl")
            if (remote.get("orderCode") != order["order_code"] or remote.get("amount") != order["amount"]
                or remote.get("currency") != "VND" or not isinstance(link, str) or not link.isascii()
                or not link.isalnum() or url != "https://pay.payos.vn/web/" + link):
                raise PaymentGatewayError("payOS trả về thông tin thanh toán không hợp lệ.")
            qr = remote.get("qrCode")
            storage.save_payos_checkout(order["order_code"], link, url, _kiosk_qr_image(qr or url))
        return _payos_payment(storage.get_payos_order(booking_id=booking_id))


@app.post("/api/v1/payments/payos/webhook")
def payos_webhook(request: Request, payload: dict = Body(...)):
    try:
        gateway = PayOS()
        data = gateway.verified_webhook(payload)
        code = data.get("orderCode")
        if type(code) is not int:
            raise ValueError("Invalid payOS order")
        storage = request.app.state.storage
        order = storage.get_payos_order(order_code=code)
        if (order and order["status"] == "pending" and data.get("currency") == "VND"
            and (not order["link_id"] or data.get("paymentLinkId") == order["link_id"])):
            _refresh_payos_order(storage, gateway, order)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Webhook payOS không hợp lệ.") from exc
    except PaymentGatewayError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"received": True}


@app.get("/payment-return", include_in_schema=False)
def payment_return():
    return Response("Quay lại Photobook để xem trạng thái thanh toán.", media_type="text/plain")


@app.get(
    "/api/v1/guest/bookings/{booking_id}/payment",
    response_model=PaymentInfo | None,
)
def get_guest_payment(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_guest_booking(request, booking_id, authorization)
    return _booking_payment(request.app.state.storage, booking_id)


@app.get("/api/v1/admin/payments/pending", response_model=list[PaymentInfo])
def list_pending_payments(
    request: Request,
    authorization: str | None = Header(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    _require_privileged_auth(authorization)
    if _payment_mode() != "simulated":
        return []
    return request.app.state.storage.list_pending_simulated_payments(limit)


def _decide_admin_payment(
    payment_id: str,
    decision: str,
    payload: PaymentDecision,
    request: Request,
):
    if _payment_mode() != "simulated":
        raise HTTPException(status_code=409, detail="Thanh toán thật do payOS xác nhận.")
    try:
        payment = request.app.state.storage.decide_simulated_payment(
            payment_id, decision, "admin", payload.reason
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


@app.post("/api/v1/admin/payments/{payment_id}/confirm", response_model=PaymentInfo)
def confirm_admin_payment(
    payment_id: str,
    request: Request,
    payload: PaymentDecision = PaymentDecision(),
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    return _decide_admin_payment(payment_id, "confirmed", payload, request)


@app.post("/api/v1/admin/payments/{payment_id}/reject", response_model=PaymentInfo)
def reject_admin_payment(
    payment_id: str,
    request: Request,
    payload: PaymentDecision = PaymentDecision(),
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    return _decide_admin_payment(payment_id, "rejected", payload, request)


@app.get("/admin", include_in_schema=False)
def admin_page():
    return FileResponse(ADMIN_PAGE.with_name("studio.html"), headers={"Cache-Control": "no-store"})


@app.get("/admin/operations", include_in_schema=False)
def admin_operations_page(request: Request):
    admin_actor(request, "owner", "operator")
    return FileResponse(ADMIN_PAGE.with_name("operations.html"), headers={"Cache-Control": "no-store"})


@app.get("/admin/debug", include_in_schema=False)
def admin_debug_page(request: Request):
    admin_actor(request, "owner", "operator")
    return FileResponse(ADMIN_PAGE, media_type="text/html")


@app.get("/api/v1/admin/operations")
def admin_operations(
    request: Request,
    device_id: str = Query(default="pi01", min_length=1, max_length=100),
    authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    storage: Storage = request.app.state.storage
    ready, message, _ = _capture_readiness(request, device_id)
    active = storage.get_open_guest_booking_for_device(device_id)
    active_session = active["session_id"] if active else None
    batch = storage.get_latest_capture_batch(active_session) if active_session else None
    return {
        "bookings": storage.list_guest_operations(device_id),
        "payment_mode": _payment_mode(),
        "payment_test_enabled": _payment_test_enabled(),
        "active_booking_id": active["booking_id"] if active else None,
        "capture_ready": ready,
        "capture_message": message,
        "mqtt_connected": request.app.state.iot.connected,
        "capture": (
            {"done": sum(shot["status"] == "completed" for shot in batch["shots"]),
             "total": batch["target_count"], "error": batch["last_error"]}
            if batch else None
        ),
    }


@app.post("/api/v1/admin/bookings/{booking_id}/pass-payment-test")
def pass_admin_payment_test(booking_id: str, request: Request,
                            authorization: str | None = Header(default=None)):
    _require_privileged_auth(authorization)
    if not _payment_test_enabled():
        raise HTTPException(status_code=403, detail="Chế độ bỏ qua thanh toán chưa được bật.")
    storage = request.app.state.storage
    if not storage.pass_guest_payment_for_test(booking_id):
        raise HTTPException(status_code=409, detail="Phiên đã hết hạn hoặc không thể bỏ qua thanh toán.")
    return {"status": "ready_to_capture", "payment_test_passed": True,
            "photo_count": PAYMENT_TEST_PHOTO_COUNT}


@app.post("/api/v1/admin/bookings/{booking_id}/capture")
async def start_admin_guest_capture(booking_id: str, request: Request):
    booking = request.app.state.storage.get_guest_booking(booking_id)
    if not booking:
        raise HTTPException(404, detail="Không tìm thấy phiên.")
    return _start_booking_capture(request, booking, "admin")


@app.get("/api/v1/admin/devices")
def admin_devices(request: Request, authorization: str | None = Header(default=None)):
    _require_privileged_auth(authorization)
    now = time.time()
    iot = request.app.state.iot
    with request.app.state.admin_state_lock:
        snapshots = dict(request.app.state.latest_results)
    devices = []
    for device in request.app.state.storage.list_devices():
        last_seen = device["updated_at"]
        online = iot.connected and device["status"] == "online" and now - last_seen <= 20
        frame = snapshots.get(device["device_id"])
        camera_recent = bool(frame and now - frame["received_at"] <= 10)
        devices.append({
            **device,
            "online": online,
            "camera_recent": camera_recent,
            "camera_last_frame_at": frame["received_at"] if frame else None,
            "mqtt_connected": iot.connected,
        })
    return {"devices": devices, "mqtt_connected": iot.connected}


@app.post("/api/v1/admin/bookings/{booking_id}/cancel")
async def cancel_admin_booking(
    booking_id: str, request: Request, authorization: str | None = Header(default=None)
):
    _require_privileged_auth(authorization)
    storage = request.app.state.storage
    booking = storage.get_guest_booking(booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên.")
    if booking["status"] != "cancelled":
        if not allowed_booking_transition(booking["status"], "cancelled"):
            raise HTTPException(status_code=409, detail="Phiên đã kết thúc hoặc không thể huỷ.")
        try:
            booking = storage.transition_guest_booking(booking_id, "cancelled", "admin", "admin")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if booking is None:
            raise HTTPException(status_code=409, detail="Trạng thái phiên đã thay đổi. Hãy tải lại.")
    if booking["session_id"]:
        batch = storage.get_active_capture_batch(booking["session_id"])
        if batch:
            storage.cancel_capture_batch(batch["batch_id"])
        storage.end_session(booking["session_id"])
    return {"status": "cancelled"}


@app.post("/api/v1/admin/bookings/{booking_id}/retry-render", response_model=GuestDeliverableInfo)
async def retry_admin_render(
    booking_id: str, request: Request, authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    booking = request.app.state.storage.get_guest_booking(booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên.")
    if booking["status"] not in {"render_failed", "completed"}:
        raise HTTPException(status_code=409, detail="Phiên không ở trạng thái cần tạo lại ảnh.")
    return await _render_booking_deliverable(request, booking, "admin")


@app.post("/api/v1/admin/bookings/{booking_id}/retry-capture")
def retry_admin_capture(
    booking_id: str, request: Request, authorization: str | None = Header(default=None),
):
    _require_privileged_auth(authorization)
    raise HTTPException(409, detail="Mỗi phiên chỉ có một lượt chụp. Kiểm tra đơn để đối soát.")


@app.get("/health", response_model=HealthResponse)
def health(request: Request):
    analyzer: FrameAnalyzer = request.app.state.analyzer
    iot: IoTManager = request.app.state.iot
    return HealthResponse(
        status="ok" if analyzer.available and iot.connected else "degraded",
        uptime_sec=max(0, time.monotonic() - STARTED_AT),
        connected_devices=request.app.state.storage.connected_devices(),
        ai_available=analyzer.available,
        mqtt_connected=iot.connected,
    )


@app.get("/api/v1/admin/state")
def admin_state(
    request: Request,
    device_id: str | None = None,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    selected_device = device_id or str(cfg.get("mqtt", {}).get("device_id", "pi01"))
    sessions = request.app.state.storage.list_active_sessions(selected_device)
    with request.app.state.admin_state_lock:
        latest_result = request.app.state.latest_results.get(selected_device)
        history = list(request.app.state.result_history.get(selected_device, [])[-12:])
    active_session = sessions[0] if sessions else None
    sequence_settings = cfg.get("capture_sequence", {})
    capture_review = (
        request.app.state.storage.get_capture_review(active_session["session_id"])
        if active_session
        else None
    )
    capture_sequence = (
        request.app.state.storage.get_latest_capture_batch(
            active_session["session_id"]
        )
        if active_session
        else None
    )
    return {
        "device_id": selected_device,
        "health": health(request).model_dump(mode="json"),
        "active_session": active_session,
        "capture_sequence": capture_sequence,
        "capture_review": capture_review,
        "photo_layout": (
            request.app.state.storage.get_photo_layout(active_session["session_id"])
            if active_session
            else None
        ),
        "frame_templates": [
            template.public_dict()
            for template in request.app.state.frame_templates.values()
        ],
        "capture_sequence_config": {
            "photo_count": int(sequence_settings.get("photo_count", 8)),
            "countdown_sec": int(sequence_settings.get("countdown_sec", 3)),
            "retake_decision_timeout_sec": int(
                sequence_settings.get("retake_decision_timeout_sec", 30)
            ),
        },
        "latest_result": latest_result,
        "result_history": history,
        "effects": list_effects(),
        "face_overlays": request.app.state.face_overlays.catalog(),
        "face_overlay_model_available": request.app.state.face_overlays.available,
        "face_overlay_model_error": request.app.state.face_overlays.unavailable_reason,
    }


@app.get("/api/v1/photo-frames/{frame_id}")
def get_photo_frame(
    frame_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    template = request.app.state.frame_templates.get(frame_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Photo frame not found")
    return FileResponse(
        template.image_path,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.put("/api/v1/sessions/{session_id}/photo-layout")
def save_photo_layout(
    session_id: str,
    payload: PhotoLayoutSelection,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    return _save_photo_layout(request, session_id, payload)


def _save_photo_layout(
    request: Request, session_id: str, payload: PhotoLayoutSelection, *, require_active: bool = True
) -> dict:
    layout = _validate_photo_layout(request, session_id, payload, require_active=require_active)
    try:
        return request.app.state.storage.save_photo_layout(
            session_id, layout["batch_id"], layout["frame_id"], layout["slots"],
            expected_slot_count=len(layout["slots"]),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _validate_photo_layout(
    request: Request, session_id: str, payload: PhotoLayoutSelection, *, require_active: bool
) -> dict:
    storage: Storage = request.app.state.storage
    access = _package_access(storage, storage.get_guest_booking_by_session(session_id))
    _require_access(access, "frames", payload.frame_id)
    session = storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if require_active and session["status"] != "active":
        raise HTTPException(status_code=409, detail="Session is not active")
    if payload.frame_id not in request.app.state.frame_templates:
        raise HTTPException(status_code=422, detail="Unsupported photo frame")
    template = request.app.state.frame_templates[payload.frame_id]
    if len(payload.slots) != len(template.slots):
        raise HTTPException(
            status_code=422,
            detail=f"Choose exactly {len(template.slots)} photos for this frame",
        )
    review = storage.get_capture_review(session_id)
    if review is None or review["status"] not in {"accepted", "timed_out"}:
        raise HTTPException(status_code=409, detail="Complete the capture review first")

    photo_ids = [slot.photo_id for slot in payload.slots]
    if len(set(photo_ids)) != len(photo_ids):
        raise HTTPException(status_code=422, detail="Choose a different photo for each frame slot")
    face_overlays: FaceOverlayProcessor = request.app.state.face_overlays
    normalized_slots = []
    for slot in payload.slots:
        style = _validate_photo_style(access, PhotoStyle(effect_id=slot.effect_id,
                     face_overlay_ids=slot.face_overlay_ids or ([slot.face_overlay_id] if slot.face_overlay_id else []),
                     sticker_positions=slot.sticker_positions),
                     face_overlays)
        normalized_slots.append({"photo_id": slot.photo_id, **style, "face_overlay_id": slot.face_overlay_id})
    return {"batch_id": review["batch_id"], "frame_id": payload.frame_id, "slots": normalized_slots}


@app.get("/api/v1/guest/bookings/{booking_id}/photo-layout/options")
def guest_photo_layout_options(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    storage = request.app.state.storage
    access = _package_access(storage, booking)
    session_id = booking["session_id"]
    session = storage.get_session(session_id) if session_id else None
    return {
        "frame_templates": [
            template.public_dict()
            for template in request.app.state.frame_templates.values()
            if _includes(access, "frames", template.frame_id)
        ],
        "effects": [effect for effect in list_effects() if _includes(access, "effects", effect["effect_id"])],
        "face_overlays": [overlay for overlay in request.app.state.face_overlays.catalog()
                          if _includes(access, "overlays", overlay["overlay_id"])],
        "face_overlay_model_available": request.app.state.face_overlays.available,
        "booking_status": booking["status"],
        "default_effect_id": session["effect_id"] if session and _includes(access, "effects", session["effect_id"]) else "original",
        "default_overlay_id": session["face_overlay_id"] if session and _includes(access, "overlays", session["face_overlay_id"]) else None,
        "photo_layout": storage.get_photo_layout(session_id) if session_id else None,
    }


@app.get(
    "/api/v1/guest/bookings/{booking_id}/photos",
    response_model=list[GuestPhotoInfo],
)
def list_guest_capture_photos(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    if booking["status"] not in {"capture_review", "editing", "rendering", "completed"}:
        raise HTTPException(status_code=409, detail="Capture photos are not ready for review")
    review = request.app.state.storage.get_capture_review(booking["session_id"])
    if review is None:
        raise HTTPException(status_code=404, detail="Capture review not found")
    photos = [
        photo
        for photo in request.app.state.storage.list_photos(booking["session_id"])
        if photo.get("capture_batch_id") == review["batch_id"]
        and photo.get("is_raw")
        and photo.get("raw_file_path")
    ]
    photos.sort(key=lambda photo: photo.get("sequence_number") or 0)
    batch = request.app.state.storage.get_capture_batch(review["batch_id"])
    return [
        GuestPhotoInfo(
            photo_id=photo["photo_id"],
            sequence_number=photo["sequence_number"],
            style=photo.get("style") or (batch.get("style") if batch else None),
            raw_url=(
                f"/api/v1/guest/bookings/{booking_id}/photos/"
                f"{photo['photo_id']}/raw"
            ),
        )
        for photo in photos
    ]


@app.put("/api/v1/guest/bookings/{booking_id}/photos/{photo_id}/style")
def update_guest_photo_style(booking_id: str, photo_id: str, style: PhotoStyle, request: Request,
                             authorization: str | None = Header(default=None)):
    booking = _require_guest_booking(request, booking_id, authorization)
    storage = request.app.state.storage
    selected = _validate_photo_style(_package_access(storage, booking), style, request.app.state.face_overlays)
    if not storage.set_guest_photo_style(booking_id, photo_id, selected):
        raise HTTPException(status_code=409, detail="Ảnh không thuộc bộ ảnh đang chỉnh sửa.")
    return selected


@app.get("/api/v1/guest/bookings/{booking_id}/photos/{photo_id}/raw")
def get_guest_raw_photo(
    booking_id: str,
    photo_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    if booking["status"] not in {"capture_review", "editing", "rendering", "completed"}:
        raise HTTPException(status_code=409, detail="Capture photos are not ready for review")
    photo = request.app.state.storage.get_photo(photo_id)
    review = (
        request.app.state.storage.get_capture_review(booking["session_id"])
        if booking["session_id"]
        else None
    )
    if (
        photo is None
        or review is None
        or photo["session_id"] != booking["session_id"]
        or photo["capture_batch_id"] != review["batch_id"]
        or not photo["is_raw"]
        or not photo.get("raw_file_path")
    ):
        raise HTTPException(status_code=404, detail="Raw photo not found for this booking")
    path = (request.app.state.storage.photo_dir / photo["raw_file_path"]).resolve()
    if request.app.state.storage.photo_dir.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Raw photo file is unavailable")
    media_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return _leased_file_response(request, path, media_type, path.name)


@app.get("/api/v1/guest/bookings/{booking_id}/photo-frames/{frame_id}")
def guest_photo_frame(
    booking_id: str,
    frame_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    _require_access(_package_access(request.app.state.storage, booking), "frames", frame_id)
    template = request.app.state.frame_templates.get(frame_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Photo frame not found")
    return FileResponse(
        template.image_path,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.put("/api/v1/guest/bookings/{booking_id}/photo-layout")
async def save_guest_photo_layout(
    booking_id: str,
    payload: PhotoLayoutSelection,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    if booking["status"] != "editing" or not booking["session_id"]:
        raise HTTPException(status_code=409, detail="Booking is not ready for photo editing")
    return _save_photo_layout(request, booking["session_id"], payload, require_active=False)


@app.get("/api/v1/guest/bookings/{booking_id}/photo-layout/preview")
async def preview_guest_photo_layout(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    return await _preview_booking_layout(request, booking)


@app.put("/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/photo-layout")
async def save_kiosk_photo_layout(
    device_id: str, booking_id: str, payload: PhotoLayoutSelection, request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _kiosk_booking(request, device_id, booking_id, authorization)
    if booking["status"] != "editing" or not booking["session_id"]:
        raise HTTPException(status_code=409, detail="Phiên chưa sẵn sàng để chỉnh ảnh.")
    return _save_photo_layout(request, booking["session_id"], payload, require_active=False)


@app.get("/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/photo-layout/preview")
async def preview_kiosk_photo_layout(
    device_id: str, booking_id: str, request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _kiosk_booking(request, device_id, booking_id, authorization)
    if booking["status"] != "editing":
        raise HTTPException(status_code=409, detail="Phiên chưa sẵn sàng để chỉnh ảnh.")
    return await _preview_booking_layout(request, booking)


@app.post("/api/v1/guest/bookings/{booking_id}/photo-layout/preview")
async def preview_guest_draft(
    booking_id: str, payload: PhotoLayoutSelection, request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    return await _preview_draft(request, booking, payload)


@app.post("/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/photo-layout/preview")
async def preview_kiosk_draft(
    device_id: str, booking_id: str, payload: PhotoLayoutSelection, request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _kiosk_booking(request, device_id, booking_id, authorization)
    return await _preview_draft(request, booking, payload)


async def _preview_draft(request: Request, booking: dict, payload: PhotoLayoutSelection):
    if booking["status"] != "editing" or not booking["session_id"]:
        raise HTTPException(status_code=409, detail="Booking is not ready for photo editing")
    layout = _validate_photo_layout(request, booking["session_id"], payload, require_active=False)
    jpeg = await _render_booking_preview(request, layout, limit=800)
    return {"image": "data:image/jpeg;base64," + b64encode(jpeg).decode("ascii")}


async def _preview_booking_layout(request: Request, booking: dict):
    if not booking["session_id"]:
        raise HTTPException(status_code=409, detail="Booking has no capture session")
    storage: Storage = request.app.state.storage
    layout = storage.get_photo_layout(booking["session_id"])
    if layout is None:
        raise HTTPException(status_code=409, detail="Save a photo layout first")
    image = await _render_booking_preview(request, layout)
    return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def _render_booking_preview(request: Request, layout: dict, limit: int | None = None):
    try:
        return await asyncio.to_thread(
            _render_saved_photo_layout,
            request.app.state.storage,
            layout,
            request.app.state.frame_templates,
            request.app.state.face_overlays,
            limit,
        )
    except FaceLandmarkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _guest_deliverable_response(booking: dict, deliverable: dict) -> GuestDeliverableInfo:
    return GuestDeliverableInfo(
        booking_id=booking["booking_id"],
        status="completed",
        final_url=f"/api/v1/guest/bookings/{booking['booking_id']}/final",
        download_url=f"/api/v1/guest/bookings/{booking['booking_id']}/download",
        rendered_at=deliverable["rendered_at"],
        expires_at=booking["result_expires_at"],
    )


def _deliverable_path(storage: Storage, relative_path: str) -> Path:
    root = storage.photo_dir.resolve()
    path = (storage.photo_dir / relative_path).resolve()
    if root not in path.parents:
        raise HTTPException(status_code=500, detail="Invalid deliverable path")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Deliverable file is missing")
    return path


@app.post(
    "/api/v1/guest/bookings/{booking_id}/render",
    response_model=GuestDeliverableInfo,
)
async def render_guest_deliverable(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
    payload: PhotoLayoutSelection | None = None,
):
    booking = _require_guest_booking(request, booking_id, authorization)
    if payload and booking["status"] == "editing":
        _save_photo_layout(request, booking["session_id"], payload, require_active=False)
    return await _render_booking_deliverable(request, booking, "guest")


@app.post("/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/render",
          response_model=GuestDeliverableInfo)
async def render_kiosk_deliverable(
    device_id: str, booking_id: str, request: Request,
    payload: PhotoLayoutSelection | None = None, authorization: str | None = Header(default=None),
):
    booking = _kiosk_booking(request, device_id, booking_id, authorization)
    if payload and booking["status"] == "editing":
        _save_photo_layout(request, booking["session_id"], payload, require_active=False)
    return await _render_booking_deliverable(request, booking, "kiosk")


async def _render_booking_deliverable(request: Request, booking: dict, actor: str):
    storage: Storage = request.app.state.storage
    booking_id = booking["booking_id"]
    existing = storage.get_guest_deliverable(booking_id)
    if booking["status"] == "completed" and existing:
        _deliverable_path(storage, existing["final_file_path"])
        return _guest_deliverable_response(booking, existing)
    if booking["status"] not in {"editing", "render_failed"} or not booking["session_id"]:
        raise HTTPException(status_code=409, detail="Booking is not ready to render")
    layout = storage.get_photo_layout(booking["session_id"])
    if layout is None:
        raise HTTPException(status_code=409, detail="Save a photo layout first")
    try:
        retention_sec = _guest_setting("result_retention_sec", 60)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    try:
        storage.transition_guest_booking(booking_id, "rendering", actor, booking_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Phiên đang được xử lý hoặc đã thay đổi.") from exc
    try:
        if (
            existing
            and existing["layout_updated_at"] == layout["updated_at"]
            and (storage.photo_dir / existing["final_file_path"]).is_file()
        ):
            final_path = existing["final_file_path"]
        else:
            final_path = await asyncio.to_thread(
                _render_guest_deliverable_file,
                storage,
                booking_id,
                booking["session_id"],
                layout,
                request.app.state.frame_templates,
                request.app.state.face_overlays,
            )
            current = storage.get_guest_booking(booking_id)
            if current and current["status"] == "cancelled":
                photo_root = storage.photo_dir.resolve()
                if not existing or final_path != existing["final_file_path"]:
                    output = (photo_root / final_path).resolve()
                    if photo_root in output.parents:
                        try:
                            output.unlink(missing_ok=True)
                        except OSError:
                            logger.exception("Could not remove cancelled guest deliverable %s", output)
                raise HTTPException(status_code=409, detail="Phiên đã bị huỷ khi đang ghép ảnh.")
        deliverable = storage.save_guest_deliverable(
            booking_id,
            booking["session_id"],
            layout["batch_id"],
            final_path,
            layout["updated_at"],
        )
        completed = storage.transition_guest_booking(
            booking_id,
            "completed",
            "system",
            "render",
            result_retention_sec=retention_sec,
        )
        storage.end_session(booking["session_id"])
        return _guest_deliverable_response(completed, deliverable)
    except (FaceLandmarkerUnavailable, OSError, RuntimeError, ValueError, cv2.error) as exc:
        current = storage.get_guest_booking(booking_id)
        if current and current["status"] == "rendering":
            storage.transition_guest_booking(
                booking_id, "render_failed", "system", "render"
            )
        if isinstance(exc, FaceLandmarkerUnavailable):
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/v1/kiosk/devices/{device_id}/guest-bookings/{booking_id}/final")
def get_kiosk_final(
    device_id: str, booking_id: str, request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _kiosk_booking(request, device_id, booking_id, authorization)
    storage: Storage = request.app.state.storage
    deliverable = storage.get_guest_deliverable(booking_id)
    if booking["status"] != "completed" or not deliverable:
        raise HTTPException(status_code=404, detail="Photobook chưa sẵn sàng.")
    if (booking["result_expires_at"] or 0) <= time.time():
        raise HTTPException(status_code=410, detail="Ảnh đã hết hạn.")
    response = _leased_file_response(
        request, _deliverable_path(storage, deliverable["final_file_path"]), "image/jpeg", "photobook.jpg"
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/v1/guest/bookings/{booking_id}/deliverable", response_model=GuestDeliverableInfo)
def get_guest_deliverable(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    deliverable = request.app.state.storage.get_guest_deliverable(booking_id)
    if booking["status"] != "completed" or deliverable is None:
        raise HTTPException(status_code=404, detail="Final result is not ready")
    return _guest_deliverable_response(booking, deliverable)


@app.get("/api/v1/guest/bookings/{booking_id}/final")
@app.get("/api/v1/guest/bookings/{booking_id}/download")
def download_guest_final(
    booking_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    booking = _require_guest_booking(request, booking_id, authorization)
    deliverable = request.app.state.storage.get_guest_deliverable(booking_id)
    if booking["status"] != "completed" or deliverable is None:
        raise HTTPException(status_code=404, detail="Final result is not ready")
    path = _deliverable_path(request.app.state.storage, deliverable["final_file_path"])
    response = _leased_file_response(request, path, "image/jpeg", "photobook.jpg")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/v1/sessions/{session_id}/photo-layout/preview")
async def preview_photo_layout(
    session_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    storage: Storage = request.app.state.storage
    session = storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    layout = storage.get_photo_layout(session_id)
    if layout is None:
        raise HTTPException(status_code=409, detail="Save a photo layout first")
    try:
        image = await asyncio.to_thread(
            _render_saved_photo_layout,
            storage,
            layout,
            request.app.state.frame_templates,
            request.app.state.face_overlays,
        )
    except FaceLandmarkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(
        content=image,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/v1/admin/frame/{device_id}")
def admin_frame(
    device_id: str,
    request: Request,
    frame_id: int | None = Query(default=None, ge=0),
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    with request.app.state.admin_state_lock:
        frames = request.app.state.frame_history.get(device_id, [])
        if frame_id is None:
            frame = frames[-1][1] if frames else None
        else:
            frame = next(
                (image for stored_id, image in reversed(frames) if stored_id == frame_id),
                None,
            )
    if frame is None:
        raise HTTPException(status_code=404, detail="No camera frame is available yet")
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/v1/sessions", response_model=SessionInfo, status_code=201)
def create_session(
    payload: SessionCreate,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    if payload.effect_id not in EFFECTS:
        raise HTTPException(status_code=422, detail="Unsupported image effect")
    face_overlays: FaceOverlayProcessor = request.app.state.face_overlays
    if payload.face_overlay_id is not None:
        if payload.face_overlay_id not in face_overlays.overlays:
            raise HTTPException(status_code=422, detail="Unsupported face overlay")
        if not face_overlays.available:
            raise HTTPException(
                status_code=503,
                detail=face_overlays.unavailable_reason or "Face Landmarker is unavailable",
            )
    try:
        return request.app.state.storage.create_session(
            payload.device_id,
            payload.pose_template_id,
            payload.effect_id,
            payload.face_overlay_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/v1/effects")
def list_image_effects(
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    return list_effects()


@app.get("/api/v1/sessions/active/{device_id}", response_model=SessionInfo)
def active_session(
    device_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    storage: Storage = request.app.state.storage
    sessions = storage.list_active_sessions(device_id)
    if not sessions:
        raise HTTPException(status_code=404, detail="No active session for this device")
    return sessions[0]


@app.get("/api/v1/sessions/{session_id}", response_model=SessionInfo)
def get_session(
    session_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    session = request.app.state.storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@app.put("/api/v1/sessions/{session_id}/face-overlay", response_model=SessionInfo)
def update_session_face_overlay(
    session_id: str,
    payload: FaceOverlaySelection,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    storage: Storage = request.app.state.storage
    session = storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session["status"] != "active":
        raise HTTPException(status_code=409, detail="Session is not active")

    booking = storage.get_open_guest_booking_for_device(session["device_id"])
    _require_access(_package_access(storage, booking), "overlays", payload.overlay_id)
    face_overlays: FaceOverlayProcessor = request.app.state.face_overlays
    if payload.overlay_id is not None:
        if payload.overlay_id not in face_overlays.overlays:
            raise HTTPException(status_code=422, detail="Unsupported face overlay")
        if not face_overlays.available:
            raise HTTPException(
                status_code=503,
                detail=face_overlays.unavailable_reason or "Face Landmarker is unavailable",
            )

    updated = storage.update_session_face_overlay(session_id, payload.overlay_id)
    if updated is None:
        raise HTTPException(status_code=409, detail="Session is not active")
    return updated


@app.post("/api/v1/sessions/{session_id}/end", response_model=SessionInfo)
def end_session(
    session_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    session = request.app.state.storage.end_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@app.post("/api/v1/sessions/{session_id}/capture")
def request_capture(
    session_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    session = request.app.state.storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session["status"] != "active":
        raise HTTPException(status_code=409, detail="Session is not active")
    if request.app.state.storage.get_open_guest_booking_for_device(session["device_id"]):
        raise HTTPException(
            status_code=409,
            detail="Guest booking captures must use the approved eight-photo sequence",
        )
    controls = request.app.state.gesture_controls.get(session["device_id"])
    if controls and controls.session_id == session_id:
        request.app.state.storage.update_session_controls(
            session_id, controls.effect_id, controls.zoom_controller.zoom
        )
    try:
        command_id = request.app.state.iot.publish_capture(session["device_id"], session_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"command_id": command_id, "status": "queued"}


def _create_capture_sequence(
    request: Request | WebSocket, session_id: str, is_retake: bool = False, style: dict | None = None
) -> dict:
    storage: Storage = request.app.state.storage
    session = storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session["status"] != "active":
        raise HTTPException(status_code=409, detail="Session is not active")
    if not request.app.state.iot.connected:
        raise HTTPException(status_code=503, detail="MQTT broker is not connected")

    settings = cfg.get("capture_sequence", {})
    try:
        photo_count = int(settings.get("photo_count", 8))
        countdown_sec = int(settings.get("countdown_sec", 3))
        shot_timeout_sec = int(settings.get("shot_timeout_sec", 60))
        review_timeout_sec = int(
            settings.get("retake_decision_timeout_sec", 30)
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=500, detail="Invalid capture sequence configuration"
        ) from exc
    if (
        not 4 <= photo_count <= 8
        or not 1 <= countdown_sec <= 30
        or not 1 <= shot_timeout_sec <= 300
        or not 30 <= review_timeout_sec <= 60
    ):
        raise HTTPException(
            status_code=500, detail="Invalid capture sequence configuration"
        )
    booking = storage.get_guest_booking_by_session(session_id)
    if booking and (is_retake or storage.get_latest_capture_batch(session_id)):
        raise HTTPException(409, detail="Mỗi phiên chỉ có một lượt chụp.")
    if booking and storage.has_guest_payment_test_pass(booking["booking_id"]):
        photo_count = PAYMENT_TEST_PHOTO_COUNT
    elif booking:
        access = _package_access(storage, booking)
        if access and "photo_count" in access:
            photo_count = access["photo_count"]
    if is_retake and style is None:
        review = storage.get_capture_review(session_id)
        previous = storage.get_capture_batch(review["batch_id"]) if review else None
        style = previous.get("style") if previous else None
    try:
        batch = storage.create_capture_batch(
            session_id, photo_count, countdown_sec, is_retake=is_retake, style=style
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    task = asyncio.create_task(_run_capture_sequence(request.app, batch["batch_id"]))
    request.app.state.capture_tasks[batch["batch_id"]] = task
    task.add_done_callback(
        lambda finished, app=request.app, batch_id=batch["batch_id"]:
        _capture_task_finished(app, batch_id, finished)
    )
    return batch


@app.post("/api/v1/sessions/{session_id}/capture-sequence")
async def start_capture_sequence(
    session_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    storage: Storage = request.app.state.storage
    session = storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    booking = storage.get_open_guest_booking_for_device(session["device_id"])
    if booking and booking["session_id"] != session_id:
        raise HTTPException(status_code=409, detail="Start capture through the guest booking")
    if booking and booking["status"] != "ready_to_capture":
        raise HTTPException(status_code=409, detail="Guest booking is not approved for capture")
    if booking:
        _require_sepay_capture_payment(storage, booking["booking_id"])
    batch = _create_capture_sequence(request, session_id)
    if booking:
        storage.transition_guest_booking(
            booking["booking_id"], "capturing", "admin", "admin"
        )
    return batch


@app.post("/api/v1/sessions/{session_id}/capture-sequence/retake")
async def retake_capture_sequence(
    session_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    storage: Storage = request.app.state.storage
    session = storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    booking = storage.get_open_guest_booking_for_device(session["device_id"])
    if booking and booking["session_id"] != session_id:
        raise HTTPException(status_code=409, detail="Guest booking does not own this session")
    if booking and booking["status"] != "capture_review":
        raise HTTPException(status_code=409, detail="Guest booking is not in capture review")
    batch = _create_capture_sequence(request, session_id, is_retake=True)
    if booking:
        storage.transition_guest_booking(
            booking["booking_id"], "capturing", "admin", "admin"
        )
    return batch


@app.post("/api/v1/sessions/{session_id}/capture-sequence/cancel")
async def cancel_capture_sequence(
    session_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    storage: Storage = request.app.state.storage
    batch = storage.get_active_capture_batch(session_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="No active capture sequence")
    cancelled = storage.cancel_capture_batch(batch["batch_id"])
    booking = storage.get_guest_booking_by_session(session_id)
    if booking and booking["status"] == "capturing":
        target = "capture_review" if batch["attempt_number"] == 2 else "capture_failed"
        storage.transition_guest_booking(
            booking["booking_id"], target, "admin", "admin"
        )
        if target == "capture_failed":
            storage.end_session(session_id)
    if batch["attempt_number"] == 2:
        timeout_sec = int(
            cfg.get("capture_sequence", {}).get(
                "retake_decision_timeout_sec", 30
            )
        )
        storage.restore_capture_review_after_retake(batch["batch_id"], timeout_sec)
    return cancelled


@app.post("/api/v1/sessions/{session_id}/capture-review/continue")
def continue_capture_review(
    session_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    session = request.app.state.storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session["status"] != "active":
        raise HTTPException(status_code=409, detail="Session is not active")
    review = request.app.state.storage.decide_capture_review(session_id)
    if review is None:
        raise HTTPException(status_code=404, detail="No capture review is pending")
    if review["status"] == "retake_started":
        raise HTTPException(status_code=409, detail="Retake is still in progress")
    booking = request.app.state.storage.get_guest_booking_by_session(session_id)
    if booking and booking["status"] == "capture_review":
        request.app.state.storage.transition_guest_booking(
            booking["booking_id"], "editing", "admin", "admin"
        )
    return review


@app.post("/api/v1/devices/{device_id}/led")
def set_led(
    device_id: str,
    payload: LEDRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    try:
        command_id = request.app.state.iot.publish_led(device_id, payload.brightness)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"command_id": command_id, "status": "queued"}


@app.get("/api/v1/telemetry")
def telemetry(
    request: Request,
    device_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    return request.app.state.storage.list_telemetry(device_id, limit)


@app.get("/api/v1/photos", response_model=list[PhotoMeta])
def list_photos(
    request: Request,
    session_id: str | None = None,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    return request.app.state.storage.list_photos(session_id)


@app.post("/api/v1/photos", response_model=PhotoMeta, status_code=201)
async def upload_photo(
    request: Request,
    session_id: str,
    pose_score: int = Header(default=0, ge=0, le=100, alias="X-Pose-Score"),
    photo_id: str | None = Header(default=None, alias="X-Photo-ID"),
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    session = request.app.state.storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    if content_type not in {"image/jpeg", "image/png"}:
        raise HTTPException(status_code=415, detail="Send a JPEG or PNG image")
    image = bytearray()
    async for chunk in request.stream():
        image.extend(chunk)
        if len(image) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image exceeds the configured size limit")
    if not image:
        raise HTTPException(status_code=400, detail="Image body is empty")
    capture_shot = (
        request.app.state.storage.get_capture_shot_by_photo_id(photo_id)
        if photo_id
        else None
    )
    if (
        capture_shot is None
        and request.app.state.storage.get_open_guest_booking_for_device(session["device_id"])
    ):
        raise HTTPException(
            status_code=409,
            detail="Guest booking photos must belong to the approved capture sequence",
        )
    if capture_shot:
        if capture_shot["batch_id"] is None:
            raise HTTPException(status_code=409, detail="Capture sequence metadata is invalid")
        landmarks = None
        overlays = request.app.state.face_overlays
        if overlays.available:
            try:
                landmarks = await asyncio.to_thread(lambda: overlays.detect_landmarks(decode_image(bytes(image))))
            except (FaceLandmarkerUnavailable, ValueError, RuntimeError, cv2.error):
                logger.warning("Could not detect landmarks for photo %s", photo_id, exc_info=True)
        try:
            raw_photo = request.app.state.storage.save_raw_photo(
                session_id,
                bytes(image),
                photo_id,
                capture_shot["batch_id"],
                int(capture_shot["shot_number"]),
                pose_score,
                "png" if content_type == "image/png" else "jpg",
                face_landmarks=landmarks,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OSError as exc:
            logger.exception(
                "Could not save raw photo %s for session %s", photo_id, session_id
            )
            raise HTTPException(status_code=500, detail="Could not save raw photo") from exc
        return raw_photo
    try:
        effect_id = session["effect_id"]
        zoom_factor = float(session.get("zoom_factor", 1.0))
        face_overlay_id = session.get("face_overlay_id")
        processed_image, face_count, face_overlay_applied = await asyncio.to_thread(
            _process_uploaded_photo,
            bytes(image),
            effect_id,
            zoom_factor,
            face_overlay_id,
            request.app.state.face_overlays,
        )
    except FaceLandmarkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return request.app.state.storage.save_photo(
            session_id,
            processed_image,
            pose_score,
            photo_id,
            effect_id,
            zoom_factor,
            face_overlay_id,
            face_count,
            face_overlay_applied,
            bytes(image),
            "png" if content_type == "image/png" else "jpg",
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception("Could not save uploaded photo for session %s", session_id)
        raise HTTPException(status_code=500, detail="Could not save photo") from exc


@app.get("/api/v1/photos/{photo_id}")
def get_photo(
    photo_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    photo = request.app.state.storage.get_photo(photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    path = request.app.state.storage.photo_dir / photo["file_path"]
    if not path.is_file():
        logger.error("Photo metadata exists but file is missing: %s", path)
        raise HTTPException(status_code=404, detail="Photo file is missing")
    return FileResponse(path, media_type="image/jpeg", filename=f"{photo_id}.jpg")


@app.get("/api/v1/photos/{photo_id}/raw")
def get_raw_photo(
    photo_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    photo = request.app.state.storage.get_photo(photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    raw_file_path = photo.get("raw_file_path")
    if not raw_file_path:
        raise HTTPException(status_code=404, detail="Raw original is not available")
    path = (request.app.state.storage.photo_dir / raw_file_path).resolve()
    if request.app.state.storage.photo_dir.resolve() not in path.parents:
        logger.error("Raw photo path escapes storage directory: %s", path)
        raise HTTPException(status_code=500, detail="Invalid raw photo path")
    if not path.is_file():
        logger.error("Raw photo metadata exists but file is missing: %s", path)
        raise HTTPException(status_code=404, detail="Raw photo file is missing")
    return FileResponse(path, media_type="application/octet-stream", filename=path.name)


def _apply_frame_gestures(
    websocket: WebSocket, session: dict, controls: GestureControl,
    gestures: list, guest_booking: dict | None,
) -> dict:
    state = websocket.app.state
    session_id, device_id = session["session_id"], session["device_id"]
    if controls.pending_command_id:
        camera_status = state.iot.get_camera_status(device_id, controls.pending_command_id)
        if camera_status:
            controls.capture_finished(
                camera_status.get("status") == "completed", str(camera_status.get("detail", ""))
            )
    access = _package_access(state.storage, guest_booking)
    effect = session.get("effect_id", "original")
    control = controls.process(
        session_id, [gesture.model_dump() for gesture in gestures],
        effect if _includes(access, "effects", effect) else "original",
        [name for name in EFFECTS if _includes(access, "effects", name)],
        allow_zoom=guest_booking is None,
    )
    if control["effect_changed"] or (
        not guest_booking and abs(control["zoom_factor"] - session.get("zoom_factor", 1.0)) >= 0.03
    ):
        state.storage.update_session_controls(
            session_id, control["selected_effect_id"], control["zoom_factor"]
        )
    if control["capture_requested"]:
        if guest_booking:
            try:
                batch = _start_booking_capture(websocket, guest_booking, "gesture")
                controls.last_action = f"Đã bắt đầu chụp {batch['target_count']} ảnh"
            except HTTPException as exc:
                controls.capture_failed(str(exc.detail))
        else:
            try:
                command_id = state.iot.publish_capture(device_id, session_id)
            except RuntimeError as exc:
                controls.capture_failed(str(exc))
            else:
                controls.capture_queued(command_id)
    return control


@app.websocket(WS_PATH)
async def stream_frames(websocket: WebSocket):
    await websocket.accept()
    try:
        auth_message = WebSocketAuth.model_validate(await websocket.receive_json())
    except (ValidationError, ValueError):
        await websocket.close(code=1008, reason="Invalid authentication message")
        return
    if not _authorized(auth_message.token):
        await websocket.send_json({"type": "auth", "authenticated": False})
        await websocket.close(code=1008, reason="Invalid or missing token")
        return
    await websocket.send_json({"type": "auth", "authenticated": True})
    try:
        while True:
            try:
                metadata = await websocket.receive_json()
                frame_meta = FrameMeta.model_validate(metadata)
                image = await websocket.receive_bytes()
                if len(image) > MAX_IMAGE_BYTES:
                    await websocket.send_json({"error": "Frame exceeds configured size limit"})
                    continue
                session = websocket.app.state.storage.get_session(frame_meta.session_id)
                if session is None or session["status"] != "active":
                    await websocket.send_json({"error": "Session is not active"})
                    continue
                if frame_meta.device_id and frame_meta.device_id != session["device_id"]:
                    await websocket.send_json({"error": "Frame device does not own this session"})
                    continue
                app_state = websocket.app.state
                storage = app_state.storage
                device_id = session["device_id"]
                guest_booking = storage.get_open_guest_booking_for_device(device_id)
                guest_status = guest_booking["status"] if guest_booking else None
                ai_enabled = guest_status in {None, "ready_to_capture", "capture_review"}
                scope = (frame_meta.session_id, guest_booking["booking_id"] if guest_booking else None, guest_status)
                if app_state.gesture_scopes.get(device_id) != scope:
                    settings = cfg.get("gesture", {})
                    app_state.gesture_controls[device_id] = GestureControl(
                        hold_frames=int(settings.get("hold_frames", 4)),
                        min_score=float(settings.get("min_score", 0.6)),
                        activation_min_score=float(settings.get("activation_min_score", 0.5)),
                        cooldown_sec=float(settings.get("cooldown_sec", 0.8)),
                        release_frames=int(settings.get("release_frames", 5)),
                        countdown_sec=0 if guest_booking else int(settings.get("countdown_sec", 3)),
                    )
                    app_state.gesture_scopes[device_id] = scope
                    app_state.review_gestures[device_id] = GestureDebouncer(
                        hold_frames=8, min_score=0.7, cooldown_sec=1.2, release_frames=5
                    )
                controls = app_state.gesture_controls[device_id]
                analysis = {"hand_count": 0, "gestures": [], "processing_ms": 0.0}
                control = {"countdown_remaining": 0, "selected_gesture": None,
                           "selected_gesture_score": 0, "zoom_active": False}
                controls.effect_id = session.get("effect_id", "original")
                if ai_enabled and app_state.analyzer.available:
                    analysis = await asyncio.to_thread(app_state.analyzer.analyze, image)
                    # An app/kiosk request may have changed the booking while inference was running.
                    latest_booking = storage.get_open_guest_booking_for_device(device_id)
                    same_stage = (
                        (latest_booking["booking_id"], latest_booking["status"]) if latest_booking else (None, None)
                    ) == scope[1:]
                    if same_stage:
                        if guest_status == "capture_review":
                            hand = max(analysis["gestures"], key=lambda item: item.score or 0, default=None)
                            gesture = hand.gesture if hand else None
                            event = app_state.review_gestures[device_id].update(
                                gesture, hand.score or 0 if hand else 0, time.monotonic()
                            )
                            actions = {"Victory": "review_next", "Pointing_Up": "review_previous", "Thumb_Up": "review_confirm"}
                            if event in actions:
                                app_state.iot.publish_review_gesture(device_id, actions[event])
                            control["selected_gesture"] = gesture
                            control["selected_gesture_score"] = hand.score or 0 if hand else 0
                        else:
                            control = _apply_frame_gestures(
                                websocket, session, controls, analysis["gestures"], guest_booking
                            )

                result = GestureFrameResult(
                    session_id=frame_meta.session_id,
                    frame_id=frame_meta.frame_id,
                    hand_count=analysis["hand_count"],
                    gestures=analysis["gestures"],
                    control_active=controls.active,
                    control_state=controls.state,
                    selected_effect_id=controls.effect_id,
                    zoom_factor=controls.zoom_controller.zoom,
                    countdown_remaining=control["countdown_remaining"],
                    selected_gesture=control["selected_gesture"],
                    selected_gesture_score=control["selected_gesture_score"],
                    zoom_active=control["zoom_active"],
                    last_action=controls.last_action,
                    processing_ms=analysis["processing_ms"],
                )
                result_payload = result.model_dump(mode="json")
                snapshot = {
                    "received_at": time.time(),
                    "result": result_payload,
                }
                with websocket.app.state.admin_state_lock:
                    frames = websocket.app.state.frame_history.setdefault(device_id, [])
                    frames.append((frame_meta.frame_id, image))
                    del frames[:-ADMIN_FRAME_HISTORY_LIMIT]
                    websocket.app.state.latest_results[device_id] = snapshot
                    history = websocket.app.state.result_history.setdefault(device_id, [])
                    history.append(snapshot)
                    del history[:-ADMIN_HISTORY_LIMIT]
                await websocket.send_json(result_payload)
            except (ValidationError, ValueError) as exc:
                await websocket.send_json({"error": str(exc)})
    except WebSocketDisconnect:
        logger.info("Camera WebSocket disconnected")


@app.get("/{web_path:path}", include_in_schema=False)
def guest_web(web_path: str):
    if web_path in {"", "guest", "scan", "two", "settings"}:
        index = GUEST_WEB_DIR / "index.html"
        if not index.is_file():
            return Response(
                "Chưa có bản web khách. Chạy npm run build:web trong photobooth-mobile.",
                status_code=503,
                media_type="text/plain",
            )
        return FileResponse(index, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    if web_path.startswith(("_expo/", "assets/")) or web_path == "favicon.ico":
        asset = (GUEST_WEB_DIR / web_path).resolve()
        if GUEST_WEB_DIR.resolve() in asset.parents and asset.is_file():
            return FileResponse(asset)
    raise HTTPException(status_code=404, detail="Not found")


if __name__ == "__main__":
    import uvicorn

    server_settings = cfg.get("server", {})
    uvicorn.run(
        "server.main:app",
        host=server_settings.get("host", "0.0.0.0"),
        port=int(server_settings.get("http_port", 8000)),
        reload=False,
    )
