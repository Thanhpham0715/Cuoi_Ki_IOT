"""SQLite persistence for sessions, captured photos, and device telemetry."""

import json
import sqlite3
import threading
import time
import uuid
import logging
from pathlib import Path

from shared.config import PROJECT_ROOT, cfg

logger = logging.getLogger(__name__)


def _configured_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


class Storage:
    def __init__(self, config: dict | None = None) -> None:
        settings = (config or cfg).get("storage", {})
        self.photo_dir = _configured_path(settings.get("photo_dir", "data/photos"))
        database_path = _configured_path(settings.get("db_path", "data/photobooth.db"))
        self.photo_dir.mkdir(parents=True, exist_ok=True)
        database_path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(database_path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._initialize()

    def _initialize(self) -> None:
        with self._lock, self._connection:
            self._connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    device_id TEXT NOT NULL,
                    pose_template_id TEXT,
                    effect_id TEXT NOT NULL DEFAULT 'original',
                    face_overlay_id TEXT,
                    zoom_factor REAL NOT NULL DEFAULT 1.0,
                    status TEXT NOT NULL CHECK (status IN ('active', 'completed')),
                    created_at REAL NOT NULL,
                    ended_at REAL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_session_per_device
                    ON sessions(device_id) WHERE status = 'active';
                CREATE TABLE IF NOT EXISTS photos (
                    photo_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(session_id),
                    timestamp REAL NOT NULL,
                    file_path TEXT NOT NULL UNIQUE,
                    raw_file_path TEXT,
                    capture_batch_id TEXT,
                    sequence_number INTEGER,
                    is_raw INTEGER NOT NULL DEFAULT 0,
                    pose_score INTEGER NOT NULL DEFAULT 0,
                    effect_id TEXT NOT NULL DEFAULT 'original',
                    face_overlay_id TEXT,
                    face_count INTEGER NOT NULL DEFAULT 0,
                    face_overlay_applied INTEGER NOT NULL DEFAULT 0,
                    zoom_factor REAL NOT NULL DEFAULT 1.0
                );
                CREATE TABLE IF NOT EXISTS telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    metric TEXT NOT NULL,
                    value REAL NOT NULL,
                    timestamp REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS devices (
                    device_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    version TEXT,
                    updated_at REAL NOT NULL,
                    led_brightness INTEGER
                );
                CREATE TABLE IF NOT EXISTS capture_batches (
                    batch_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(session_id),
                    device_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (
                        status IN ('countdown', 'capturing', 'completed',
                                   'failed', 'cancelled', 'interrupted')
                    ),
                    target_count INTEGER NOT NULL,
                    countdown_sec INTEGER NOT NULL,
                    current_shot INTEGER NOT NULL DEFAULT 0,
                    next_shot_at REAL,
                    last_error TEXT,
                    started_at REAL NOT NULL,
                    completed_at REAL,
                    attempt_number INTEGER NOT NULL DEFAULT 1
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_capture_batch_per_session
                    ON capture_batches(session_id)
                    WHERE status IN ('countdown', 'capturing');
                CREATE TABLE IF NOT EXISTS capture_shots (
                    batch_id TEXT NOT NULL REFERENCES capture_batches(batch_id),
                    shot_number INTEGER NOT NULL,
                    photo_id TEXT NOT NULL UNIQUE,
                    command_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL CHECK (status IN ('queued', 'completed', 'failed')),
                    error TEXT,
                    created_at REAL NOT NULL,
                    completed_at REAL,
                    PRIMARY KEY (batch_id, shot_number)
                );
                CREATE TABLE IF NOT EXISTS capture_reviews (
                    session_id TEXT PRIMARY KEY REFERENCES sessions(session_id),
                    batch_id TEXT NOT NULL REFERENCES capture_batches(batch_id),
                    status TEXT NOT NULL CHECK (
                        status IN ('pending', 'retake_started', 'accepted', 'timed_out')
                    ),
                    retake_used INTEGER NOT NULL DEFAULT 0,
                    decision_deadline REAL,
                    decided_at REAL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS photo_layouts (
                    session_id TEXT PRIMARY KEY REFERENCES sessions(session_id),
                    batch_id TEXT NOT NULL REFERENCES capture_batches(batch_id),
                    frame_id TEXT NOT NULL,
                    slots_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS guest_bookings (
                    booking_id TEXT PRIMARY KEY,
                    session_id TEXT REFERENCES sessions(session_id),
                    device_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN (
                        'created', 'payment_pending', 'paid_pending_admin',
                        'ready_to_capture', 'capturing', 'capture_review',
                        'editing', 'rendering', 'completed', 'payment_rejected',
                        'cancelled', 'expired', 'capture_failed', 'render_failed'
                    )),
                    qr_code_hash TEXT NOT NULL UNIQUE,
                    qr_expires_at REAL NOT NULL,
                    redeemed_at REAL,
                    guest_token_hash TEXT UNIQUE,
                    guest_expires_at REAL,
                    result_expires_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS guest_bookings_device_status
                    ON guest_bookings(device_id, status, created_at);
                CREATE UNIQUE INDEX IF NOT EXISTS one_open_guest_booking_per_device
                    ON guest_bookings(device_id)
                    WHERE status IN (
                        'created', 'payment_pending', 'paid_pending_admin',
                        'ready_to_capture', 'capturing', 'capture_review',
                        'editing', 'rendering', 'render_failed'
                    );
                CREATE UNIQUE INDEX IF NOT EXISTS one_guest_booking_per_session
                    ON guest_bookings(session_id) WHERE session_id IS NOT NULL;
                CREATE TABLE IF NOT EXISTS guest_capture_sessions (
                    booking_id TEXT NOT NULL REFERENCES guest_bookings(booking_id),
                    session_id TEXT NOT NULL UNIQUE REFERENCES sessions(session_id),
                    PRIMARY KEY (booking_id, session_id)
                );
                INSERT OR IGNORE INTO guest_capture_sessions (booking_id, session_id)
                    SELECT booking_id, session_id FROM guest_bookings WHERE session_id IS NOT NULL;
                CREATE TABLE IF NOT EXISTS guest_booking_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    booking_id TEXT NOT NULL REFERENCES guest_bookings(booking_id),
                    action TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT NOT NULL,
                    actor_type TEXT NOT NULL,
                    actor_id TEXT,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS guest_booking_events_booking
                    ON guest_booking_events(booking_id, created_at);
                CREATE TABLE IF NOT EXISTS simulated_payments (
                    payment_id TEXT PRIMARY KEY,
                    booking_id TEXT NOT NULL UNIQUE REFERENCES guest_bookings(booking_id),
                    package_id TEXT NOT NULL,
                    package_name TEXT NOT NULL,
                    amount INTEGER NOT NULL CHECK (amount >= 0),
                    currency TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (
                        status IN ('pending_admin', 'confirmed', 'rejected')
                    ),
                    created_at REAL NOT NULL,
                    decided_at REAL,
                    decision_reason TEXT,
                    decided_by TEXT,
                    entitlements TEXT
                );
                CREATE INDEX IF NOT EXISTS simulated_payments_status
                    ON simulated_payments(status, created_at);
                CREATE TABLE IF NOT EXISTS payos_orders (
                    payment_id TEXT PRIMARY KEY,
                    booking_id TEXT NOT NULL UNIQUE REFERENCES guest_bookings(booking_id),
                    order_code INTEGER NOT NULL UNIQUE,
                    package_id TEXT NOT NULL,
                    package_name TEXT NOT NULL,
                    amount INTEGER NOT NULL CHECK(amount > 0),
                    currency TEXT NOT NULL,
                    entitlements TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    checkout_url TEXT,
                    qr_image TEXT,
                    link_id TEXT UNIQUE,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    decided_at REAL
                );
                CREATE TABLE IF NOT EXISTS sepay_orders (
                    booking_id TEXT PRIMARY KEY REFERENCES guest_bookings(booking_id),
                    payment_id TEXT NOT NULL UNIQUE,
                    order_code TEXT UNIQUE,
                    package_id TEXT NOT NULL,
                    package_name TEXT NOT NULL,
                    amount INTEGER NOT NULL CHECK(amount > 0),
                    currency TEXT NOT NULL,
                    entitlements TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    qr_image TEXT,
                    created_at REAL NOT NULL,
                    decided_at REAL
                );
                CREATE TABLE IF NOT EXISTS guest_deliverables (
                    booking_id TEXT PRIMARY KEY REFERENCES guest_bookings(booking_id),
                    session_id TEXT NOT NULL REFERENCES sessions(session_id),
                    batch_id TEXT NOT NULL REFERENCES capture_batches(batch_id),
                    final_file_path TEXT NOT NULL,
                    bundle_file_path TEXT NOT NULL,
                    layout_updated_at REAL NOT NULL,
                    rendered_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS kiosk_navigation (
                    booking_id TEXT NOT NULL REFERENCES guest_bookings(booking_id),
                    screen_key TEXT NOT NULL,
                    selected_index INTEGER NOT NULL DEFAULT 0,
                    item_count INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (booking_id, screen_key)
                );
                CREATE TABLE IF NOT EXISTS kiosk_button_events (
                    command_id TEXT PRIMARY KEY,
                    booking_id TEXT NOT NULL REFERENCES guest_bookings(booking_id),
                    screen_key TEXT NOT NULL,
                    action TEXT NOT NULL CHECK (action IN ('next', 'previous', 'select', 'back')),
                    selected_index INTEGER NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )
            capture_batch_columns = {
                row["name"]
                for row in self._connection.execute(
                    "PRAGMA table_info(capture_batches)"
                ).fetchall()
            }
            if "attempt_number" not in capture_batch_columns:
                self._connection.execute(
                    "ALTER TABLE capture_batches ADD COLUMN attempt_number INTEGER NOT NULL DEFAULT 1"
                )
            if "style_json" not in capture_batch_columns:
                self._connection.execute("ALTER TABLE capture_batches ADD COLUMN style_json TEXT")
            payment_columns = {
                row["name"] for row in self._connection.execute("PRAGMA table_info(simulated_payments)")
            }
            if "entitlements" not in payment_columns:
                self._connection.execute("ALTER TABLE simulated_payments ADD COLUMN entitlements TEXT")
            session_columns = {
                row["name"]
                for row in self._connection.execute("PRAGMA table_info(sessions)").fetchall()
            }
            if "effect_id" not in session_columns:
                self._connection.execute(
                    "ALTER TABLE sessions ADD COLUMN effect_id TEXT NOT NULL DEFAULT 'original'"
                )
            if "face_overlay_id" not in session_columns:
                self._connection.execute(
                    "ALTER TABLE sessions ADD COLUMN face_overlay_id TEXT"
                )
            if "zoom_factor" not in session_columns:
                self._connection.execute(
                    "ALTER TABLE sessions ADD COLUMN zoom_factor REAL NOT NULL DEFAULT 1.0"
                )
            photo_columns = {
                row["name"]
                for row in self._connection.execute("PRAGMA table_info(photos)").fetchall()
            }
            if "effect_id" not in photo_columns:
                self._connection.execute(
                    "ALTER TABLE photos ADD COLUMN effect_id TEXT NOT NULL DEFAULT 'original'"
                )
            if "face_overlay_id" not in photo_columns:
                self._connection.execute(
                    "ALTER TABLE photos ADD COLUMN face_overlay_id TEXT"
                )
            if "face_count" not in photo_columns:
                self._connection.execute(
                    "ALTER TABLE photos ADD COLUMN face_count INTEGER NOT NULL DEFAULT 0"
                )
            if "face_overlay_applied" not in photo_columns:
                self._connection.execute(
                    "ALTER TABLE photos ADD COLUMN face_overlay_applied INTEGER NOT NULL DEFAULT 0"
                )
            if "zoom_factor" not in photo_columns:
                self._connection.execute(
                    "ALTER TABLE photos ADD COLUMN zoom_factor REAL NOT NULL DEFAULT 1.0"
                )
            for column, definition in (
                ("raw_file_path", "TEXT"),
                ("capture_batch_id", "TEXT"),
                ("sequence_number", "INTEGER"),
                ("is_raw", "INTEGER NOT NULL DEFAULT 0"),
                ("style_json", "TEXT"),
                ("face_landmarks_json", "TEXT"),
            ):
                if column not in photo_columns:
                    self._connection.execute(
                        f"ALTER TABLE photos ADD COLUMN {column} {definition}"
                    )
            retention_days = int(cfg.get("storage", {}).get("telemetry_retention_days", 7))
            if retention_days < 0:
                raise ValueError("telemetry_retention_days cannot be negative")
            cutoff = time.time() - retention_days * 86400
            self._connection.execute(
                "DELETE FROM telemetry WHERE timestamp < ?",
                (cutoff,),
            )

    def create_session(
        self,
        device_id: str,
        pose_template_id: str | None,
        effect_id: str = "original",
        face_overlay_id: str | None = None,
    ) -> dict:
        session_id = str(uuid.uuid4())
        created_at = time.time()
        try:
            with self._lock, self._connection:
                self._connection.execute(
                    """INSERT INTO sessions
                       (session_id, device_id, pose_template_id, effect_id,
                        face_overlay_id, status, created_at)
                       VALUES (?, ?, ?, ?, ?, 'active', ?)""",
                    (
                        session_id,
                        device_id,
                        pose_template_id,
                        effect_id,
                        face_overlay_id,
                        created_at,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Device {device_id} already has an active session") from exc
        return self.get_session(session_id)

    def get_session(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_active_sessions(self, device_id: str) -> list[dict]:
        with self._lock:
            rows = self._connection.execute(
                """SELECT * FROM sessions
                   WHERE device_id = ? AND status = 'active'
                   ORDER BY created_at DESC""",
                (device_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def end_session(self, session_id: str) -> dict | None:
        with self._lock, self._connection:
            now = time.time()
            self._connection.execute(
                """UPDATE sessions SET status = 'completed', ended_at = ?
                   WHERE session_id = ? AND status = 'active'""",
                (now, session_id),
            )
            self._connection.execute(
                """UPDATE capture_reviews SET status = 'timed_out',
                       decision_deadline = NULL, decided_at = ?, updated_at = ?
                   WHERE session_id = ?
                     AND status IN ('pending', 'retake_started')""",
                (now, now, session_id),
            )
        return self.get_session(session_id)

    def create_guest_booking(
        self,
        device_id: str,
        qr_code_hash: str,
        qr_expires_at: float,
    ) -> dict:
        now = time.time()
        booking_id = str(uuid.uuid4())
        with self._lock, self._connection:
            expired_rows = self._connection.execute(
                """SELECT booking_id, status FROM guest_bookings
                   WHERE status IN ('created', 'payment_pending', 'paid_pending_admin')
                     AND ((redeemed_at IS NULL AND qr_expires_at <= ?)
                       OR (guest_expires_at IS NOT NULL AND guest_expires_at <= ?))""",
                (now, now),
            ).fetchall()
            for expired in expired_rows:
                self._connection.execute(
                    """UPDATE guest_bookings SET status = 'expired', updated_at = ?
                       WHERE booking_id = ? AND status = ?""",
                    (now, expired["booking_id"], expired["status"]),
                )
                self._connection.execute(
                    """INSERT INTO guest_booking_events
                       (booking_id, action, from_status, to_status, actor_type,
                        created_at)
                       VALUES (?, 'status_transition', ?, 'expired', 'system', ?)""",
                    (expired["booking_id"], expired["status"], now),
                )
            existing = self._connection.execute(
                """SELECT booking_id FROM guest_bookings
                   WHERE device_id = ? AND status NOT IN
                     ('completed', 'payment_rejected', 'cancelled', 'expired',
                      'capture_failed')
                   LIMIT 1""",
                (device_id,),
            ).fetchone()
            if existing:
                raise ValueError("Device already has an active guest booking")
            self._connection.execute(
                """INSERT INTO guest_bookings
                    (booking_id, session_id, device_id, status, qr_code_hash,
                    qr_expires_at, created_at, updated_at)
                   VALUES (?, NULL, ?, 'created', ?, ?, ?, ?)""",
                (
                    booking_id,
                    device_id,
                    qr_code_hash,
                    qr_expires_at,
                    now,
                    now,
                ),
            )
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type,
                    actor_id, created_at)
                   VALUES (?, 'created', NULL, 'created', 'kiosk', ?, ?)""",
                (booking_id, device_id, now),
            )
        return self.get_guest_booking(booking_id)

    def rotate_guest_booking_qr(
        self, booking_id: str, qr_code_hash: str, qr_expires_at: float
    ) -> dict | None:
        now = time.time()
        with self._lock, self._connection:
            row = self._connection.execute(
                """SELECT device_id, status FROM guest_bookings
                   WHERE booking_id = ? AND redeemed_at IS NULL
                     AND (status IN ('created', 'payment_pending', 'paid_pending_admin',
                                     'ready_to_capture', 'capturing', 'capture_review',
                                     'editing', 'rendering', 'render_failed')
                          OR (status = 'completed' AND result_expires_at > ?))""",
                (booking_id, now),
            ).fetchone()
            if row is None:
                return None
            self._connection.execute(
                """UPDATE guest_bookings SET qr_code_hash = ?, qr_expires_at = ?,
                       updated_at = ? WHERE booking_id = ?""",
                (qr_code_hash, qr_expires_at, now, booking_id),
            )
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type,
                    actor_id, created_at)
                   VALUES (?, 'qr_rotated', ?, ?, 'kiosk', ?, ?)""",
                (booking_id, row["status"], row["status"], row["device_id"], now),
            )
        return self.get_guest_booking(booking_id)

    def record_kiosk_button(
        self,
        device_id: str,
        booking_id: str,
        command_id: str,
        screen_key: str,
        action: str,
        item_count: int,
    ) -> dict:
        if action not in {"next", "previous", "select", "back"}:
            raise ValueError("Unsupported kiosk button action")
        if not 1 <= item_count <= 100:
            raise ValueError("item_count must be between 1 and 100")
        now = time.time()
        with self._lock, self._connection:
            prior = self._connection.execute(
                """SELECT selected_index, screen_key, action FROM kiosk_button_events
                   WHERE command_id = ? AND booking_id = ?""",
                (command_id, booking_id),
            ).fetchone()
            if prior:
                if prior["screen_key"] != screen_key or prior["action"] != action:
                    raise ValueError("command_id was already used for a different action")
                return {
                    "booking_id": booking_id,
                    "screen_key": screen_key,
                    "action": action,
                    "selected_index": prior["selected_index"],
                    "duplicate": True,
                }
            booking = self._connection.execute(
                """SELECT device_id, status FROM guest_bookings
                   WHERE booking_id = ?""",
                (booking_id,),
            ).fetchone()
            if booking is None or booking["device_id"] != device_id:
                raise ValueError("Guest booking does not belong to this device")
            if booking["status"] in {
                "completed", "payment_rejected", "cancelled", "expired", "capture_failed"
            }:
                raise ValueError("Guest booking is not active")
            state = self._connection.execute(
                """SELECT selected_index FROM kiosk_navigation
                   WHERE booking_id = ? AND screen_key = ?""",
                (booking_id, screen_key),
            ).fetchone()
            selected_index = int(state["selected_index"]) if state else 0
            selected_index %= item_count
            if action == "next":
                selected_index = (selected_index + 1) % item_count
            elif action == "previous":
                selected_index = (selected_index - 1) % item_count
            self._connection.execute(
                """INSERT INTO kiosk_navigation
                   (booking_id, screen_key, selected_index, item_count, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(booking_id, screen_key) DO UPDATE SET
                     selected_index = excluded.selected_index,
                     item_count = excluded.item_count,
                     updated_at = excluded.updated_at""",
                (booking_id, screen_key, selected_index, item_count, now),
            )
            self._connection.execute(
                """INSERT INTO kiosk_button_events
                   (command_id, booking_id, screen_key, action, selected_index, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (command_id, booking_id, screen_key, action, selected_index, now),
            )
        return {
            "booking_id": booking_id,
            "screen_key": screen_key,
            "action": action,
            "selected_index": selected_index,
            "duplicate": False,
        }

    def get_guest_booking(self, booking_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM guest_bookings WHERE booking_id = ?", (booking_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_guest_booking_by_session(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM guest_bookings WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_open_guest_booking_for_device(self, device_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                """SELECT * FROM guest_bookings WHERE device_id = ?
                   AND status NOT IN
                     ('completed', 'payment_rejected', 'cancelled', 'expired',
                      'capture_failed')
                   ORDER BY created_at DESC LIMIT 1""",
                (device_id,),
            ).fetchone()
        return dict(row) if row else None

    def attach_guest_booking_session(
        self, booking_id: str, session_id: str
    ) -> dict | None:
        with self._lock, self._connection:
            booking = self._connection.execute(
                "SELECT device_id, status, session_id FROM guest_bookings WHERE booking_id = ?",
                (booking_id,),
            ).fetchone()
            if booking is None:
                return None
            session = self._connection.execute(
                "SELECT device_id, status FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if session is None or session["status"] != "active":
                raise ValueError("No active device session is available")
            if session["device_id"] != booking["device_id"]:
                raise ValueError("Session belongs to a different device")
            if booking["status"] != "ready_to_capture":
                raise ValueError("Booking is not ready to capture")
            if booking["session_id"] and booking["session_id"] != session_id:
                previous = self._connection.execute(
                    "SELECT status FROM sessions WHERE session_id = ?", (booking["session_id"],)
                ).fetchone()
                review = self._connection.execute(
                    "SELECT 1 FROM capture_reviews WHERE session_id = ?", (booking["session_id"],)
                ).fetchone()
                if previous and (previous["status"] == "active" or review):
                    raise ValueError("Booking is already linked to another session")
            other_booking = self._connection.execute(
                "SELECT booking_id FROM guest_bookings WHERE session_id = ? AND booking_id != ?",
                (session_id, booking_id),
            ).fetchone()
            if other_booking:
                raise ValueError("Session is already linked to another guest booking")
            self._connection.execute(
                "UPDATE guest_bookings SET session_id = ?, updated_at = ? WHERE booking_id = ?",
                (session_id, time.time(), booking_id),
            )
            self._connection.execute(
                "INSERT OR IGNORE INTO guest_capture_sessions (booking_id, session_id) VALUES (?, ?)",
                (booking_id, session_id),
            )
        return self.get_guest_booking(booking_id)

    def redeem_guest_booking(
        self,
        qr_code_hash: str,
        guest_token_hash: str,
        guest_expires_at: float,
    ) -> dict | None:
        now = time.time()
        with self._lock, self._connection:
            row = self._connection.execute(
                """SELECT booking_id, status FROM guest_bookings
                   WHERE qr_code_hash = ? AND redeemed_at IS NULL
                     AND qr_expires_at > ?
                     AND (status IN ('created', 'payment_pending', 'paid_pending_admin',
                                     'ready_to_capture', 'capturing', 'capture_review',
                                     'editing', 'rendering', 'render_failed')
                          OR (status = 'completed' AND result_expires_at > ?))""",
                (qr_code_hash, now, now),
            ).fetchone()
            if row is None:
                return None
            cursor = self._connection.execute(
                """UPDATE guest_bookings SET redeemed_at = ?, guest_token_hash = ?,
                       guest_expires_at = ?, updated_at = ?
                   WHERE booking_id = ? AND redeemed_at IS NULL""",
                (now, guest_token_hash, guest_expires_at, now, row["booking_id"]),
            )
            if cursor.rowcount != 1:
                return None
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type,
                    created_at)
                   VALUES (?, 'qr_redeemed', ?, ?, 'guest', ?)""",
                (row["booking_id"], row["status"], row["status"], now),
            )
        return self.get_guest_booking(row["booking_id"])

    def get_guest_booking_by_token_hash(self, guest_token_hash: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                """SELECT * FROM guest_bookings
                   WHERE guest_token_hash = ? AND guest_expires_at > ?
                     AND status != 'expired'""",
                (guest_token_hash, time.time()),
            ).fetchone()
        return dict(row) if row else None

    def transition_guest_booking(
        self,
        booking_id: str,
        new_status: str,
        actor_type: str,
        actor_id: str | None = None,
        result_retention_sec: int | None = None,
    ) -> dict | None:
        from server.guest_access import allowed_booking_transition

        now = time.time()
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT status FROM guest_bookings WHERE booking_id = ?",
                (booking_id,),
            ).fetchone()
            if row is None:
                return None
            current_status = row["status"]
            if new_status == "cancelled" and self._connection.execute(
                "SELECT 1 FROM payos_orders WHERE booking_id = ? AND status IN ('pending', 'confirmed')",
                (booking_id,),
            ).fetchone():
                raise ValueError("Đơn payOS đang chờ đối soát hoặc đã có tiền.")
            if not allowed_booking_transition(current_status, new_status):
                raise ValueError(
                    f"Invalid guest booking transition: {current_status} -> {new_status}"
                )
            result_expires_at = (
                now + result_retention_sec
                if new_status == "completed" and result_retention_sec is not None
                else None
            )
            cursor = self._connection.execute(
                """UPDATE guest_bookings SET status = ?, updated_at = ?,
                       result_expires_at = COALESCE(?, result_expires_at)
                   WHERE booking_id = ? AND status = ?""",
                (new_status, now, result_expires_at, booking_id, current_status),
            )
            if cursor.rowcount == 0:
                return None
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type,
                    actor_id, created_at)
                   VALUES (?, 'status_transition', ?, ?, ?, ?, ?)""",
                (booking_id, current_status, new_status, actor_type, actor_id, now),
            )
        return self.get_guest_booking(booking_id)

    def list_guest_booking_events(self, booking_id: str) -> list[dict]:
        with self._lock:
            rows = self._connection.execute(
                """SELECT * FROM guest_booking_events
                   WHERE booking_id = ? ORDER BY event_id""",
                (booking_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def reserve_sepay_order(self, booking_id: str, package: dict) -> dict:
        now = time.time()
        with self._lock, self._connection:
            order = self._connection.execute(
                "SELECT * FROM sepay_orders WHERE booking_id = ?", (booking_id,)
            ).fetchone()
            if order:
                if order["package_id"] != package["id"]:
                    raise ValueError("Phiên đã chọn một gói thanh toán khác.")
                return dict(order)
            updated = self._connection.execute(
                """UPDATE guest_bookings SET status = 'payment_pending', updated_at = ?
                   WHERE booking_id = ? AND status = 'created'
                     AND COALESCE(guest_expires_at, qr_expires_at) > ?""", (now, booking_id, now)
            )
            if not updated.rowcount:
                raise ValueError("Phiên không còn nhận thanh toán.")
            self._connection.execute(
                """INSERT INTO sepay_orders
                   (booking_id, payment_id, package_id, package_name, amount, currency, entitlements, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (booking_id, uuid.uuid4().hex, package["id"], package["name"], package["amount"],
                 package["currency"], json.dumps(package["entitlements"]), now),
            )
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type, actor_id, created_at)
                   VALUES (?, 'status_transition', 'created', 'payment_pending', 'gateway', 'sepay', ?)""",
                (booking_id, now),
            )
            return dict(self._connection.execute(
                "SELECT * FROM sepay_orders WHERE booking_id = ?", (booking_id,)
            ).fetchone())

    def get_sepay_order(self, booking_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM sepay_orders WHERE booking_id = ?", (booking_id,)
            ).fetchone()
        return dict(row) if row else None

    def pending_sepay_orders(self) -> list[dict]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM sepay_orders WHERE status = 'pending' AND order_code IS NOT NULL"
            ).fetchall()
        return [dict(row) for row in rows]

    def save_sepay_checkout(self, booking_id: str, code: str, qr_image: str) -> None:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """UPDATE sepay_orders SET order_code = ?, qr_image = ? WHERE booking_id = ?
                   AND (order_code IS NULL OR order_code = ?)""", (code, qr_image, booking_id, code)
            )
            if not cursor.rowcount:
                raise ValueError("Mã đơn SePay không khớp với phiên.")

    def confirm_sepay_order(self, booking_id: str, code: str) -> None:
        now = time.time()
        with self._lock, self._connection:
            order = self._connection.execute(
                "SELECT 1 FROM sepay_orders WHERE booking_id = ? AND order_code = ? AND status = 'pending'",
                (booking_id, code),
            ).fetchone()
            if not order:
                return
            updated = self._connection.execute(
                """UPDATE guest_bookings SET status = 'ready_to_capture', updated_at = ?
                   WHERE booking_id = ? AND status = 'payment_pending'
                     AND COALESCE(guest_expires_at, qr_expires_at) > ?""", (now, booking_id, now)
            )
            self._connection.execute(
                "UPDATE sepay_orders SET status = ?, decided_at = ? WHERE booking_id = ?",
                ("confirmed" if updated.rowcount else "paid_late", now, booking_id),
            )
            if updated.rowcount:
                self._connection.execute(
                    """INSERT INTO guest_booking_events
                       (booking_id, action, from_status, to_status, actor_type, actor_id, created_at)
                       VALUES (?, 'status_transition', 'payment_pending', 'ready_to_capture', 'gateway', 'sepay', ?)""",
                    (booking_id, now),
                )

    def reserve_payos_order(self, booking_id: str, package: dict, ttl: int) -> dict:
        now = time.time()
        with self._lock, self._connection:
            existing = self._connection.execute(
                "SELECT * FROM payos_orders WHERE booking_id = ?", (booking_id,)
            ).fetchone()
            if existing:
                if existing["package_id"] != package["id"]:
                    raise ValueError("Phiên đã chọn một gói thanh toán khác.")
                return dict(existing)
            updated = self._connection.execute(
                """UPDATE guest_bookings SET status = 'payment_pending', updated_at = ?
                   WHERE booking_id = ? AND status = 'created'
                     AND ((redeemed_at IS NOT NULL AND guest_expires_at > ?)
                          OR (redeemed_at IS NULL AND qr_expires_at > ?))""", (now, booking_id, now, now)
            )
            if not updated.rowcount:
                raise ValueError("Phiên không còn nhận thanh toán.")
            code = int(time.time_ns() // 1000)
            self._connection.execute(
                """INSERT INTO payos_orders
                   (payment_id, booking_id, order_code, package_id, package_name, amount,
                    currency, entitlements, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (uuid.uuid4().hex, booking_id, code, package["id"], package["name"], package["amount"],
                 package["currency"], json.dumps(package["entitlements"]), now, now + ttl),
            )
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type, actor_id, created_at)
                   VALUES (?, 'status_transition', 'created', 'payment_pending', 'gateway', 'payos', ?)""",
                (booking_id, now),
            )
            return dict(self._connection.execute(
                "SELECT * FROM payos_orders WHERE booking_id = ?", (booking_id,)
            ).fetchone())

    def get_payos_order(self, *, booking_id: str | None = None, order_code: int | None = None) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM payos_orders WHERE booking_id = ? OR order_code = ?", (booking_id, order_code)
            ).fetchone()
        return dict(row) if row else None

    def pending_payos_orders(self) -> list[dict]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM payos_orders WHERE status = 'pending' AND expires_at > ? ORDER BY created_at",
                (time.time() - 86400,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_payos_checkout(self, code: int, link_id: str, url: str, qr_image: str) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """UPDATE payos_orders SET link_id = ?, checkout_url = ?, qr_image = ?
                   WHERE order_code = ? AND (link_id IS NULL OR link_id = ?)""",
                (link_id, url, qr_image, code, link_id),
            )

    def settle_payos_order(self, code: int, link_id: str, paid: bool) -> None:
        now = time.time()
        with self._lock, self._connection:
            row = self._connection.execute(
                """SELECT p.*, b.status AS booking_status FROM payos_orders p
                   JOIN guest_bookings b USING (booking_id) WHERE order_code = ? AND p.status = 'pending'""",
                (code,),
            ).fetchone()
            if not row or row["link_id"] != link_id:
                return
            waiting = row["booking_status"] == "payment_pending"
            status = ("confirmed" if waiting else "paid_late") if paid else "rejected"
            self._connection.execute(
                "UPDATE payos_orders SET status = ?, decided_at = ? WHERE order_code = ?", (status, now, code)
            )
            if waiting:
                next_status = "ready_to_capture" if paid else "payment_rejected"
                self._connection.execute(
                    "UPDATE guest_bookings SET status = ?, updated_at = ? WHERE booking_id = ?",
                    (next_status, now, row["booking_id"]),
                )
                self._connection.execute(
                    """INSERT INTO guest_booking_events
                       (booking_id, action, from_status, to_status, actor_type, actor_id, created_at)
                       VALUES (?, 'status_transition', 'payment_pending', ?, 'gateway', 'payos', ?)""",
                    (row["booking_id"], next_status, now),
                )

    def pass_guest_payment_for_test(self, booking_id: str) -> bool:
        now = time.time()
        with self._lock, self._connection:
            booking = self._connection.execute(
                "SELECT status FROM guest_bookings WHERE booking_id = ?", (booking_id,),
            ).fetchone()
            if booking is None or booking["status"] not in {"created", "payment_pending", "paid_pending_admin"}:
                return False
            changed = self._connection.execute(
                """UPDATE guest_bookings SET status = 'ready_to_capture', updated_at = ?
                   WHERE booking_id = ? AND status = ?
                     AND COALESCE(guest_expires_at, qr_expires_at) > ?""",
                (now, booking_id, booking["status"], now),
            )
            if not changed.rowcount:
                return False
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type, actor_id, created_at)
                   VALUES (?, 'payment_test_pass', ?, 'ready_to_capture', 'admin', 'admin', ?)""",
                (booking_id, booking["status"], now),
            )
        return True

    def has_guest_payment_test_pass(self, booking_id: str) -> bool:
        with self._lock:
            row = self._connection.execute(
                "SELECT 1 FROM guest_booking_events WHERE booking_id = ? AND action = 'payment_test_pass' LIMIT 1",
                (booking_id,),
            ).fetchone()
        return row is not None

    def create_simulated_payment(
        self,
        booking_id: str,
        package_id: str,
        package_name: str,
        amount: int,
        currency: str,
        actor_type: str = "guest",
        *,
        entitlements: dict | None = None,
    ) -> dict:
        if amount < 0:
            raise ValueError("Payment amount cannot be negative")
        now = time.time()
        payment_id = str(uuid.uuid4())
        with self._lock, self._connection:
            existing = self._connection.execute(
                "SELECT * FROM simulated_payments WHERE booking_id = ?",
                (booking_id,),
            ).fetchone()
            if existing:
                payment = dict(existing)
                if payment["package_id"] != package_id:
                    raise ValueError("A different payment is already attached to this booking")
                return payment
            booking_row = self._connection.execute(
                "SELECT status FROM guest_bookings WHERE booking_id = ?",
                (booking_id,),
            ).fetchone()
            if booking_row is None:
                raise ValueError("Guest booking not found")
            if booking_row["status"] != "created":
                raise ValueError("Booking is not accepting a payment")
            self._connection.execute(
                """UPDATE guest_bookings SET status = 'payment_pending', updated_at = ?
                   WHERE booking_id = ? AND status = 'created'""",
                (now, booking_id),
            )
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type,
                    created_at)
                   VALUES (?, 'status_transition', 'created', 'payment_pending', ?, ?)""",
                (booking_id, actor_type, now),
            )
            self._connection.execute(
                """INSERT INTO simulated_payments
                   (payment_id, booking_id, package_id, package_name, amount,
                    currency, status, created_at, decided_at, decided_by, entitlements)
                   VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, 'system', ?)""",
                (payment_id, booking_id, package_id, package_name, amount, currency, now, now,
                 json.dumps(entitlements) if entitlements is not None else None),
            )
            self._connection.execute(
                """UPDATE guest_bookings SET status = 'ready_to_capture', updated_at = ?
                   WHERE booking_id = ? AND status = 'payment_pending'""",
                (now, booking_id),
            )
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type,
                    created_at)
                   VALUES (?, 'status_transition', 'payment_pending',
                           'ready_to_capture', 'system', ?)""",
                (booking_id, now),
            )
        return self.get_simulated_payment(payment_id)

    def get_simulated_payment(self, payment_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM simulated_payments WHERE payment_id = ?",
                (payment_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_simulated_payment_for_booking(self, booking_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM simulated_payments WHERE booking_id = ?",
                (booking_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_pending_simulated_payments(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._connection.execute(
                """SELECT p.*, b.device_id, b.created_at AS booking_created_at
                   FROM simulated_payments p
                   JOIN guest_bookings b USING (booking_id)
                   WHERE p.status = 'pending_admin'
                     AND b.status = 'paid_pending_admin'
                   ORDER BY p.created_at LIMIT ?""",
                (max(1, min(limit, 500)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_guest_operations(self, device_id: str, limit: int = 60) -> list[dict]:
        with self._lock:
            rows = self._connection.execute(
                """SELECT b.booking_id, b.session_id, b.device_id, b.status, b.created_at,
                          b.updated_at, b.result_expires_at, b.redeemed_at,
                          COALESCE(s.payment_id, r.payment_id, p.payment_id) AS payment_id,
                          COALESCE(s.package_name, r.package_name, p.package_name) AS package_name,
                          COALESCE(s.amount, r.amount, p.amount) AS amount,
                          COALESCE(s.currency, r.currency, p.currency) AS currency,
                          COALESCE(s.status, r.status, p.status) AS payment_status, p.decision_reason,
                          CASE WHEN s.payment_id IS NOT NULL THEN 'sepay' WHEN r.payment_id IS NOT NULL THEN 'payos'
                               WHEN p.payment_id IS NOT NULL THEN 'simulated' END AS payment_provider,
                          s.order_code AS sepay_order_code,
                          EXISTS (SELECT 1 FROM guest_booking_events e WHERE e.booking_id = b.booking_id
                                  AND e.action = 'payment_test_pass') AS payment_test_passed,
                          (SELECT cb.last_error FROM capture_batches cb
                           WHERE cb.session_id = b.session_id
                           ORDER BY cb.started_at DESC LIMIT 1) AS capture_error
                   FROM guest_bookings b LEFT JOIN simulated_payments p USING (booking_id)
                   LEFT JOIN payos_orders r USING (booking_id)
                   LEFT JOIN sepay_orders s USING (booking_id)
                   WHERE b.device_id = ?
                   ORDER BY b.created_at DESC LIMIT ?""",
                (device_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def retry_failed_guest_capture(self, booking_id: str) -> dict:
        now = time.time()
        with self._lock, self._connection:
            row = self._connection.execute(
                """SELECT b.status, b.device_id, b.guest_expires_at, b.redeemed_at,
                          COALESCE(s.status, r.status, p.status) AS payment_status
                   FROM guest_bookings b LEFT JOIN simulated_payments p USING (booking_id)
                   LEFT JOIN payos_orders r USING (booking_id)
                   LEFT JOIN sepay_orders s USING (booking_id)
                   WHERE b.booking_id = ?""",
                (booking_id,),
            ).fetchone()
            if row is None:
                raise ValueError("Không tìm thấy phiên.")
            if row["status"] != "capture_failed" or row["payment_status"] != "confirmed":
                raise ValueError("Chỉ thử lại phiên chụp lỗi đã được duyệt thanh toán.")
            if row["redeemed_at"] is not None and (row["guest_expires_at"] or 0) <= now:
                raise ValueError("Quyền truy cập phiên đã hết hạn.")
            active = self._connection.execute(
                """SELECT 1 FROM guest_bookings WHERE device_id = ?
                   AND status IN ('created', 'payment_pending', 'paid_pending_admin',
                                  'ready_to_capture', 'capturing', 'capture_review',
                                  'editing', 'rendering', 'render_failed') LIMIT 1""",
                (row["device_id"],),
            ).fetchone()
            if active:
                raise ValueError("Kiosk đang có phiên khác. Hoàn tất phiên đó trước khi thử lại.")
            self._connection.execute(
                "UPDATE guest_bookings SET status = 'ready_to_capture', session_id = NULL, updated_at = ? WHERE booking_id = ?",
                (now, booking_id),
            )
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type, actor_id, created_at)
                   VALUES (?, 'status_transition', 'capture_failed', 'ready_to_capture', 'admin', 'admin', ?)""",
                (booking_id, now),
            )
        return self.get_guest_booking(booking_id)

    def recover_guest_operations(self) -> None:
        with self._lock:
            rows = self._connection.execute(
                """SELECT booking_id, session_id, status FROM guest_bookings
                   WHERE status IN ('capturing', 'rendering')"""
            ).fetchall()
        for booking in rows:
            if booking["status"] == "rendering":
                target = "render_failed"
            else:
                session_id = booking["session_id"]
                review = self.get_capture_review(session_id) if session_id else None
                target = "capture_review" if review else "capture_failed"
            self.transition_guest_booking(booking["booking_id"], target, "system", "server_restart")
            if target == "capture_failed" and booking["session_id"]:
                self.end_session(booking["session_id"])

    def get_guest_deliverable(self, booking_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM guest_deliverables WHERE booking_id = ?",
                (booking_id,),
            ).fetchone()
        return dict(row) if row else None

    def cleanup_expired_guest_results(
        self, now: float | None = None, protected_paths: set[str] | None = None
    ) -> int:
        current_time = time.time() if now is None else now
        protected = protected_paths or set()
        root = self.photo_dir.resolve()
        cleaned = 0
        with self._lock, self._connection:
            expired_qr = self._connection.execute(
                """SELECT booking_id, status FROM guest_bookings
                   WHERE status IN ('created', 'payment_pending', 'paid_pending_admin')
                     AND NOT EXISTS (SELECT 1 FROM payos_orders p WHERE p.booking_id = guest_bookings.booking_id
                                     AND p.status = 'pending' AND p.expires_at + 60 > ?)
                     AND ((redeemed_at IS NULL AND qr_expires_at <= ?)
                       OR (guest_expires_at IS NOT NULL AND guest_expires_at <= ?)
                       OR EXISTS (SELECT 1 FROM payos_orders p WHERE p.booking_id = guest_bookings.booking_id
                                  AND p.status = 'pending' AND p.expires_at + 60 <= ?))""",
                (current_time, current_time, current_time, current_time),
            ).fetchall()
            for booking in expired_qr:
                self._connection.execute(
                    "UPDATE guest_bookings SET status = 'expired', updated_at = ? WHERE booking_id = ?",
                    (current_time, booking["booking_id"]),
                )
                self._connection.execute(
                    """INSERT INTO guest_booking_events
                       (booking_id, action, from_status, to_status, actor_type, created_at)
                       VALUES (?, 'status_transition', ?, 'expired', 'cleanup', ?)""",
                    (booking["booking_id"], booking["status"], current_time),
                )

            rows = self._connection.execute(
                """SELECT b.booking_id, b.session_id, b.status, d.final_file_path,
                          d.bundle_file_path
                   FROM guest_bookings b LEFT JOIN guest_deliverables d USING (booking_id)
                   WHERE (b.status = 'completed' AND b.result_expires_at IS NOT NULL
                          AND b.result_expires_at <= ? AND d.booking_id IS NOT NULL)
                      OR (b.status = 'capture_failed' AND b.session_id IS NOT NULL
                          AND COALESCE(b.guest_expires_at, b.updated_at + 86400) <= ?)""",
                (current_time, current_time),
            ).fetchall()
            for booking in rows:
                session_ids = [
                    row["session_id"] for row in self._connection.execute(
                        "SELECT session_id FROM guest_capture_sessions WHERE booking_id = ?",
                        (booking["booking_id"],),
                    ).fetchall()
                ] or [booking["session_id"]]
                placeholders = ",".join("?" for _ in session_ids)
                photo_rows = self._connection.execute(
                    f"SELECT file_path, raw_file_path FROM photos WHERE session_id IN ({placeholders})",
                    session_ids,
                ).fetchall()
                relative_paths = {
                    value
                    for row in photo_rows
                    for value in (row["file_path"], row["raw_file_path"])
                    if value
                }
                relative_paths.update(
                    value for value in (booking["final_file_path"], booking["bundle_file_path"]) if value
                )
                paths = [(root / value).resolve() for value in relative_paths]
                if any(root not in path.parents for path in paths):
                    logger.error("Skipping cleanup for guest booking with unsafe paths: %s", booking["booking_id"])
                    continue
                if any(str(path) in protected for path in paths):
                    continue
                removal_failed = False
                for path in paths:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        logger.exception("Could not remove expired guest file %s", path)
                        removal_failed = True
                if removal_failed:
                    continue
                self._connection.execute(
                    f"DELETE FROM photo_layouts WHERE session_id IN ({placeholders})", session_ids
                )
                self._connection.execute(
                    f"DELETE FROM photos WHERE session_id IN ({placeholders})", session_ids
                )
                self._connection.execute(
                    "DELETE FROM guest_deliverables WHERE booking_id = ?",
                    (booking["booking_id"],),
                )
                self._connection.execute(
                    """UPDATE guest_bookings SET guest_token_hash = NULL,
                           guest_expires_at = NULL, qr_code_hash = ?, updated_at = ?
                       WHERE booking_id = ?""",
                    (uuid.uuid4().hex, current_time, booking["booking_id"]),
                )
                if booking["status"] == "capture_failed":
                    self._connection.execute(
                        "UPDATE guest_bookings SET status = 'expired' WHERE booking_id = ?",
                        (booking["booking_id"],),
                    )
                    self._connection.execute(
                        """INSERT INTO guest_booking_events
                           (booking_id, action, from_status, to_status, actor_type, created_at)
                           VALUES (?, 'status_transition', 'capture_failed', 'expired', 'cleanup', ?)""",
                        (booking["booking_id"], current_time),
                    )
                cleaned += 1
        return cleaned

    def save_guest_deliverable(
        self,
        booking_id: str,
        session_id: str,
        batch_id: str,
        final_file_path: str,
        layout_updated_at: float,
    ) -> dict:
        rendered_at = time.time()
        # Keep existing bundle paths available for expiry cleanup.
        with self._lock, self._connection:
            self._connection.execute(
                """INSERT INTO guest_deliverables
                   (booking_id, session_id, batch_id, final_file_path,
                    bundle_file_path, layout_updated_at, rendered_at)
                   VALUES (?, ?, ?, ?, '', ?, ?)
                   ON CONFLICT(booking_id) DO UPDATE SET
                     session_id = excluded.session_id,
                     batch_id = excluded.batch_id,
                     final_file_path = excluded.final_file_path,
                     layout_updated_at = excluded.layout_updated_at,
                     rendered_at = excluded.rendered_at""",
                (
                    booking_id,
                    session_id,
                    batch_id,
                    final_file_path,
                    layout_updated_at,
                    rendered_at,
                ),
            )
        return self.get_guest_deliverable(booking_id)

    def decide_simulated_payment(
        self,
        payment_id: str,
        decision: str,
        actor_id: str,
        reason: str | None = None,
    ) -> dict | None:
        if decision not in {"confirmed", "rejected"}:
            raise ValueError("Payment decision must be confirmed or rejected")
        next_booking_status = (
            "ready_to_capture" if decision == "confirmed" else "payment_rejected"
        )
        now = time.time()
        with self._lock, self._connection:
            payment_row = self._connection.execute(
                "SELECT * FROM simulated_payments WHERE payment_id = ?",
                (payment_id,),
            ).fetchone()
            if payment_row is None:
                return None
            payment = dict(payment_row)
            if payment["status"] == decision:
                return payment
            if payment["status"] != "pending_admin":
                raise ValueError("Payment has already been decided differently")
            booking_row = self._connection.execute(
                "SELECT status FROM guest_bookings WHERE booking_id = ?",
                (payment["booking_id"],),
            ).fetchone()
            if booking_row is None or booking_row["status"] != "paid_pending_admin":
                raise ValueError("Booking is not awaiting payment confirmation")
            self._connection.execute(
                """UPDATE simulated_payments SET status = ?, decided_at = ?,
                       decision_reason = ?, decided_by = ?
                   WHERE payment_id = ? AND status = 'pending_admin'""",
                (decision, now, reason, actor_id, payment_id),
            )
            self._connection.execute(
                """UPDATE guest_bookings SET status = ?, updated_at = ?
                   WHERE booking_id = ? AND status = 'paid_pending_admin'""",
                (next_booking_status, now, payment["booking_id"]),
            )
            self._connection.execute(
                """INSERT INTO guest_booking_events
                   (booking_id, action, from_status, to_status, actor_type,
                    actor_id, created_at)
                   VALUES (?, 'status_transition', 'paid_pending_admin', ?,
                           'admin', ?, ?)""",
                (payment["booking_id"], next_booking_status, actor_id, now),
            )
        return self.get_simulated_payment(payment_id)

    def update_session_controls(
        self, session_id: str, effect_id: str, zoom_factor: float
    ) -> dict | None:
        if not 1 <= zoom_factor <= 2.5:
            raise ValueError("zoom_factor must be between 1.0 and 2.5")
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """UPDATE sessions SET effect_id = ?, zoom_factor = ?
                   WHERE session_id = ? AND status = 'active'""",
                (effect_id, zoom_factor, session_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_session(session_id)

    def update_session_face_overlay(
        self, session_id: str, face_overlay_id: str | None
    ) -> dict | None:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """UPDATE sessions SET face_overlay_id = ?
                   WHERE session_id = ? AND status = 'active'""",
                (face_overlay_id, session_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_session(session_id)

    def create_capture_batch(
        self,
        session_id: str,
        target_count: int,
        countdown_sec: int,
        is_retake: bool = False,
        style: dict | None = None,
    ) -> dict:
        if not 1 <= target_count <= 8:
            raise ValueError("target_count must be between 1 and 8")
        if not 1 <= countdown_sec <= 30:
            raise ValueError("countdown_sec must be between 1 and 30")
        if is_retake:
            self.get_capture_review(session_id)
        batch_id = str(uuid.uuid4())
        started_at = time.time()
        with self._lock, self._connection:
            session = self._connection.execute(
                """SELECT device_id FROM sessions
                   WHERE session_id = ? AND status = 'active'""",
                (session_id,),
            ).fetchone()
            if session is None:
                raise ValueError("Session is not active")
            attempt_number = 1
            review = self._connection.execute(
                "SELECT * FROM capture_reviews WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if is_retake:
                if (
                    review is None
                    or review["status"] != "pending"
                    or review["retake_used"]
                ):
                    raise ValueError("No unused retake is available")
                if (
                    review["decision_deadline"] is not None
                    and review["decision_deadline"] <= started_at
                ):
                    raise ValueError("Retake decision has timed out")
                attempt_number = 2
                self._connection.execute(
                    """UPDATE capture_reviews SET status = 'retake_started',
                           retake_used = 1, decision_deadline = NULL,
                           decided_at = NULL, updated_at = ?
                       WHERE session_id = ? AND status = 'pending'
                         AND retake_used = 0""",
                    (started_at, session_id),
                )
            elif review is not None:
                raise ValueError("The initial capture set has already completed")
            try:
                self._connection.execute(
                    """INSERT INTO capture_batches
                       (batch_id, session_id, device_id, status, target_count,
                        countdown_sec, started_at, attempt_number, style_json)
                       VALUES (?, ?, ?, 'countdown', ?, ?, ?, ?, ?)""",
                    (
                        batch_id,
                        session_id,
                        session["device_id"],
                        target_count,
                        countdown_sec,
                        started_at,
                        attempt_number,
                        json.dumps(style) if style is not None else None,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("A capture sequence is already active") from exc
        batch = self.get_capture_batch(batch_id)
        if batch is None:
            raise RuntimeError(f"Capture batch metadata missing after creating {batch_id}")
        return batch

    def get_capture_batch(self, batch_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM capture_batches WHERE batch_id = ?", (batch_id,)
            ).fetchone()
            if row is None:
                return None
            batch = dict(row)
            style_json = batch.pop("style_json")
            batch["style"] = json.loads(style_json) if style_json is not None else None
            shots = self._connection.execute(
                """SELECT shot_number, photo_id, command_id, status, error,
                          created_at, completed_at
                   FROM capture_shots WHERE batch_id = ? ORDER BY shot_number""",
                (batch_id,),
            ).fetchall()
        batch["shots"] = [dict(shot) for shot in shots]
        return batch

    def get_latest_capture_batch(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                """SELECT batch_id FROM capture_batches
                   WHERE session_id = ? ORDER BY started_at DESC LIMIT 1""",
                (session_id,),
            ).fetchone()
        return self.get_capture_batch(row["batch_id"]) if row else None

    def get_active_capture_batch(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                """SELECT batch_id FROM capture_batches
                   WHERE session_id = ? AND status IN ('countdown', 'capturing')
                   ORDER BY started_at DESC LIMIT 1""",
                (session_id,),
            ).fetchone()
        return self.get_capture_batch(row["batch_id"]) if row else None

    def get_capture_review(self, session_id: str) -> dict | None:
        now = time.time()
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM capture_reviews WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if (
                row is not None
                and row["status"] == "pending"
                and row["decision_deadline"] is not None
                and row["decision_deadline"] <= now
            ):
                with self._connection:
                    self._connection.execute(
                        """UPDATE capture_reviews SET status = 'timed_out',
                               decision_deadline = NULL, decided_at = ?, updated_at = ?
                           WHERE session_id = ? AND status = 'pending'
                             AND decision_deadline <= ?""",
                        (now, now, session_id, now),
                    )
                row = self._connection.execute(
                    "SELECT * FROM capture_reviews WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
        if row is None:
            return None
        review = dict(row)
        review["retake_used"] = bool(review["retake_used"])
        return review

    def decide_capture_review(self, session_id: str) -> dict | None:
        now = time.time()
        with self._lock, self._connection:
            self._connection.execute(
                """UPDATE capture_reviews SET status = 'accepted',
                       decision_deadline = NULL, decided_at = ?, updated_at = ?
                   WHERE session_id = ? AND status = 'pending'
                     AND decision_deadline > ?""",
                (now, now, session_id, now),
            )
        return self.get_capture_review(session_id)

    def get_photo_layout(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM photo_layouts WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        layout = dict(row)
        layout["slots"] = json.loads(layout.pop("slots_json"))
        return layout

    def save_photo_layout(
        self,
        session_id: str,
        batch_id: str,
        frame_id: str,
        slots: list[dict],
        expected_slot_count: int | None = None,
    ) -> dict:
        if not 1 <= len(slots) <= 8:
            raise ValueError("A photo layout must contain between one and eight slots")
        if expected_slot_count is not None and len(slots) != expected_slot_count:
            raise ValueError("The number of selected photos must match the frame slots")
        photo_ids = [slot["photo_id"] for slot in slots]
        if len(set(photo_ids)) != len(slots):
            raise ValueError("Each photo can be selected only once")

        now = time.time()
        with self._lock, self._connection:
            review = self._connection.execute(
                """SELECT batch_id, status FROM capture_reviews
                   WHERE session_id = ?""",
                (session_id,),
            ).fetchone()
            if (
                review is None
                or review["status"] not in {"accepted", "timed_out"}
                or review["batch_id"] != batch_id
            ):
                raise ValueError("The capture review must be completed first")

            batch = self._connection.execute(
                """SELECT status FROM capture_batches
                   WHERE batch_id = ? AND session_id = ?""",
                (batch_id, session_id),
            ).fetchone()
            if batch is None or batch["status"] != "completed":
                raise ValueError("The selected capture batch is not complete")

            placeholders = ",".join("?" for _ in photo_ids)
            photos = self._connection.execute(
                f"""SELECT photo_id FROM photos
                    WHERE session_id = ? AND capture_batch_id = ?
                      AND is_raw = 1 AND photo_id IN ({placeholders})""",
                (session_id, batch_id, *photo_ids),
            ).fetchall()
            if len(photos) != len(slots):
                raise ValueError("All selected photos must belong to this set")

            self._connection.execute(
                """INSERT INTO photo_layouts
                   (session_id, batch_id, frame_id, slots_json, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                       batch_id = excluded.batch_id,
                       frame_id = excluded.frame_id,
                       slots_json = excluded.slots_json,
                       updated_at = excluded.updated_at""",
                (
                    session_id,
                    batch_id,
                    frame_id,
                    json.dumps(slots, separators=(",", ":")),
                    now,
                ),
            )
        layout = self.get_photo_layout(session_id)
        if layout is None:
            raise RuntimeError(f"Photo layout missing after saving for {session_id}")
        return layout

    def restore_capture_review_after_retake(
        self, batch_id: str, timeout_sec: int
    ) -> dict | None:
        if not 30 <= timeout_sec <= 60:
            raise ValueError("retake decision timeout must be between 30 and 60 seconds")
        now = time.time()
        with self._lock, self._connection:
            batch = self._connection.execute(
                """SELECT session_id, attempt_number FROM capture_batches
                   WHERE batch_id = ?""",
                (batch_id,),
            ).fetchone()
            if batch is None or batch["attempt_number"] != 2:
                return None
            session = self._connection.execute(
                "SELECT status FROM sessions WHERE session_id = ?",
                (batch["session_id"],),
            ).fetchone()
            active = session is not None and session["status"] == "active"
            deadline = now + timeout_sec if active else None
            self._connection.execute(
                """UPDATE capture_reviews SET status = ?, decision_deadline = ?,
                       decided_at = ?, updated_at = ?
                   WHERE session_id = ? AND status = 'retake_started'""",
                (
                    "pending" if active else "timed_out",
                    deadline,
                    None if active else now,
                    now,
                    batch["session_id"],
                ),
            )
        return self.get_capture_review(batch["session_id"])

    def complete_capture_batch(
        self, batch_id: str, review_timeout_sec: int
    ) -> dict | None:
        if not 30 <= review_timeout_sec <= 60:
            raise ValueError("retake decision timeout must be between 30 and 60 seconds")
        now = time.time()
        deadline = now + review_timeout_sec
        with self._lock, self._connection:
            batch = self._connection.execute(
                """SELECT session_id, attempt_number, target_count FROM capture_batches
                   WHERE batch_id = ? AND status IN ('countdown', 'capturing')""",
                (batch_id,),
            ).fetchone()
            if batch is None:
                return self.get_capture_batch(batch_id)
            saved_shots = self._connection.execute(
                """SELECT COUNT(*) AS count FROM capture_shots cs
                   JOIN photos p ON p.photo_id = cs.photo_id
                   WHERE cs.batch_id = ? AND cs.status = 'completed'
                     AND p.is_raw = 1""",
                (batch_id,),
            ).fetchone()["count"]
            if saved_shots != batch["target_count"]:
                raise ValueError(
                    "Capture sequence cannot complete before all raw photos are saved"
                )

            self._connection.execute(
                """UPDATE capture_batches SET status = 'completed',
                       next_shot_at = NULL, last_error = NULL, completed_at = ?
                   WHERE batch_id = ? AND status IN ('countdown', 'capturing')""",
                (now, batch_id),
            )
            if batch["attempt_number"] == 1:
                self._connection.execute(
                    """INSERT INTO capture_reviews
                       (session_id, batch_id, status, retake_used,
                        decision_deadline, updated_at)
                       VALUES (?, ?, 'pending', 0, ?, ?)""",
                    (batch["session_id"], batch_id, deadline, now),
                )
            else:
                cursor = self._connection.execute(
                    """UPDATE capture_reviews SET batch_id = ?, status = 'pending',
                           decision_deadline = ?, decided_at = NULL, updated_at = ?
                       WHERE session_id = ? AND status = 'retake_started'
                         AND retake_used = 1""",
                    (batch_id, deadline, now, batch["session_id"]),
                )
                if cursor.rowcount == 0:
                    raise ValueError("Retake review state is missing")
        return self.get_capture_batch(batch_id)

    def create_capture_shot(
        self, batch_id: str, shot_number: int, photo_id: str, command_id: str
    ) -> None:
        photo_id = str(uuid.UUID(photo_id))
        with self._lock, self._connection:
            self._connection.execute(
                """INSERT INTO capture_shots
                   (batch_id, shot_number, photo_id, command_id, status, created_at)
                   VALUES (?, ?, ?, ?, 'queued', ?)""",
                (batch_id, shot_number, photo_id, command_id, time.time()),
            )

    def get_capture_shot_by_photo_id(self, photo_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM capture_shots WHERE photo_id = ?", (photo_id,)
            ).fetchone()
        return dict(row) if row else None

    def update_capture_shot(
        self, photo_id: str, status: str, error: str | None = None
    ) -> None:
        if status not in {"queued", "completed", "failed"}:
            raise ValueError(f"Unsupported capture shot status: {status}")
        completed_at = time.time() if status in {"completed", "failed"} else None
        with self._lock, self._connection:
            self._connection.execute(
                """UPDATE capture_shots SET status = ?, error = ?, completed_at = ?
                   WHERE photo_id = ?""",
                (status, error, completed_at, photo_id),
            )

    def update_capture_batch(
        self,
        batch_id: str,
        status: str,
        current_shot: int,
        next_shot_at: float | None = None,
        last_error: str | None = None,
    ) -> dict | None:
        allowed_statuses = {
            "countdown",
            "capturing",
            "failed",
            "cancelled",
            "interrupted",
        }
        if status not in allowed_statuses:
            raise ValueError(f"Unsupported capture batch status: {status}")
        completed_at = (
            time.time()
            if status in {"failed", "cancelled", "interrupted"}
            else None
        )
        with self._lock, self._connection:
            self._connection.execute(
                """UPDATE capture_batches SET status = ?, current_shot = ?,
                       next_shot_at = ?, last_error = ?, completed_at = ?
                   WHERE batch_id = ?
                     AND status IN ('countdown', 'capturing')""",
                (
                    status,
                    current_shot,
                    next_shot_at,
                    last_error,
                    completed_at,
                    batch_id,
                ),
            )
        return self.get_capture_batch(batch_id)

    def cancel_capture_batch(self, batch_id: str) -> dict | None:
        with self._lock, self._connection:
            self._connection.execute(
                """UPDATE capture_batches SET status = 'cancelled',
                       next_shot_at = NULL, last_error = 'Cancelled by operator',
                       completed_at = ?
                   WHERE batch_id = ? AND status IN ('countdown', 'capturing')""",
                (time.time(), batch_id),
            )
        return self.get_capture_batch(batch_id)

    def interrupt_active_capture_batches(self) -> None:
        with self._lock, self._connection:
            now = time.time()
            review_timeout_sec = int(
                cfg.get("capture_sequence", {}).get(
                    "retake_decision_timeout_sec", 30
                )
            )
            self._connection.execute(
                """UPDATE capture_batches SET status = 'interrupted',
                       next_shot_at = NULL,
                       last_error = 'Server restarted before sequence completed',
                       completed_at = ?
                   WHERE status IN ('countdown', 'capturing')""",
                (now,),
            )
            self._connection.execute(
                """UPDATE capture_reviews SET status = 'pending',
                       decision_deadline = ?, decided_at = NULL, updated_at = ?
                   WHERE status = 'retake_started'""",
                (now + review_timeout_sec, now),
            )
            self._connection.execute(
                """UPDATE capture_shots SET status = 'failed',
                       error = 'Server restarted before photo upload completed',
                       completed_at = ?
                   WHERE status = 'queued'
                     AND batch_id IN (
                         SELECT batch_id FROM capture_batches WHERE status = 'interrupted'
                     )""",
                (now,),
            )

    def save_photo(
        self,
        session_id: str,
        image: bytes,
        pose_score: int = 0,
        photo_id: str | None = None,
        effect_id: str = "original",
        zoom_factor: float = 1.0,
        face_overlay_id: str | None = None,
        face_count: int = 0,
        face_overlay_applied: bool = False,
        raw_image: bytes | None = None,
        raw_extension: str = "jpg",
    ) -> dict:
        if not 1 <= zoom_factor <= 2.5:
            raise ValueError("zoom_factor must be between 1.0 and 2.5")
        if face_count < 0:
            raise ValueError("face_count cannot be negative")
        photo_id = str(uuid.UUID(photo_id)) if photo_id else str(uuid.uuid4())
        if raw_extension not in {"jpg", "png"}:
            raise ValueError("raw_extension must be jpg or png")
        timestamp = time.time()
        filename = f"{photo_id}.jpg"
        destination = self.photo_dir / filename
        raw_relative_path = None
        raw_destination = None
        if raw_image is not None:
            session_folder = str(uuid.UUID(session_id))
            raw_relative_path = str(
                Path("raw") / session_folder / f"{photo_id}.{raw_extension}"
            )
            raw_destination = self.photo_dir / raw_relative_path
        with self._lock:
            existing = self._connection.execute(
                "SELECT session_id FROM photos WHERE photo_id = ?", (photo_id,)
            ).fetchone()
            if existing:
                if existing["session_id"] != session_id:
                    raise ValueError("Photo ID is already associated with another session")
                return self.get_photo(photo_id)

            try:
                destination.write_bytes(image)
                if raw_destination is not None and raw_image is not None:
                    raw_destination.parent.mkdir(parents=True, exist_ok=True)
                    raw_destination.write_bytes(raw_image)
                with self._connection:
                    self._connection.execute(
                        """INSERT INTO photos
                           (photo_id, session_id, timestamp, file_path, raw_file_path,
                            pose_score,
                            effect_id, zoom_factor, face_overlay_id, face_count,
                            face_overlay_applied)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            photo_id,
                            session_id,
                            timestamp,
                            filename,
                            raw_relative_path,
                            pose_score,
                            effect_id,
                            zoom_factor,
                            face_overlay_id,
                            face_count,
                            int(face_overlay_applied),
                        ),
                    )
            except (OSError, sqlite3.Error):
                for path in (destination, raw_destination):
                    if path is not None:
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            logger.exception("Could not remove incomplete photo file %s", path)
                raise
        session = self.get_session(session_id)
        return {
            "photo_id": photo_id,
            "session_id": session_id,
            "pose_template_id": session["pose_template_id"] if session else None,
            "effect_id": effect_id,
            "face_overlay_id": face_overlay_id,
            "face_count": face_count,
            "face_overlay_applied": face_overlay_applied,
            "zoom_factor": zoom_factor,
            "timestamp": timestamp,
            "file_path": filename,
            "raw_file_path": raw_relative_path,
            "raw_available": raw_relative_path is not None,
            "is_raw": False,
            "capture_batch_id": None,
            "sequence_number": None,
            "pose_score": pose_score,
        }

    def save_raw_photo(
        self,
        session_id: str,
        image: bytes,
        photo_id: str,
        batch_id: str,
        sequence_number: int,
        pose_score: int = 0,
        extension: str = "jpg",
        face_landmarks: list | None = None,
    ) -> dict:
        if not 1 <= sequence_number <= 8:
            raise ValueError("sequence_number must be between 1 and 8")
        if extension not in {"jpg", "png"}:
            raise ValueError("Raw photo extension must be jpg or png")
        photo_id = str(uuid.UUID(photo_id))
        session_id = str(uuid.UUID(session_id))
        batch_id = str(uuid.UUID(batch_id))
        relative_path = str(
            Path("raw")
            / session_id
            / batch_id
            / f"raw_{sequence_number:02}.{extension}"
        )
        destination = self.photo_dir / relative_path
        timestamp = time.time()
        with self._lock:
            shot = self._connection.execute(
                """SELECT cs.photo_id, cb.session_id, cb.status FROM capture_shots cs
                   JOIN capture_batches cb USING (batch_id)
                   WHERE cs.batch_id = ? AND cs.shot_number = ? AND cs.photo_id = ?""",
                (batch_id, sequence_number, photo_id),
            ).fetchone()
            if shot is None or shot["session_id"] != session_id:
                raise ValueError("Raw photo does not match a capture sequence shot")
            existing = self._connection.execute(
                "SELECT session_id FROM photos WHERE photo_id = ?", (photo_id,)
            ).fetchone()
            if existing:
                if existing["session_id"] != session_id:
                    raise ValueError("Photo ID is already associated with another session")
                return self.get_photo(photo_id)
            if shot["status"] not in {"countdown", "capturing"}:
                raise ValueError("The capture sequence is no longer active")

            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(image)
                with self._connection:
                    self._connection.execute(
                        """INSERT INTO photos
                           (photo_id, session_id, timestamp, file_path, raw_file_path,
                            capture_batch_id, sequence_number, is_raw, pose_score,
                            effect_id, zoom_factor, face_landmarks_json)
                           VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 'original', 1.0, ?)""",
                        (
                            photo_id,
                            session_id,
                            timestamp,
                            relative_path,
                            relative_path,
                            batch_id,
                            sequence_number,
                            pose_score,
                            json.dumps(face_landmarks) if face_landmarks is not None else None,
                        ),
                    )
                    self._connection.execute(
                        """UPDATE capture_shots SET status = 'completed', error = NULL,
                               completed_at = ?
                           WHERE batch_id = ? AND shot_number = ? AND photo_id = ?""",
                        (timestamp, batch_id, sequence_number, photo_id),
                    )
            except (OSError, sqlite3.Error):
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    logger.exception("Could not remove incomplete raw photo %s", destination)
                raise
        photo = self.get_photo(photo_id)
        if photo is None:
            raise RuntimeError(f"Raw photo metadata missing after saving {photo_id}")
        return photo

    def set_guest_photo_style(self, booking_id: str, photo_id: str, style: dict) -> bool:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """UPDATE photos SET style_json = ? WHERE photo_id = ? AND is_raw = 1
                   AND EXISTS (SELECT 1 FROM guest_bookings b JOIN capture_reviews r USING (session_id)
                               WHERE b.booking_id = ? AND b.status IN ('capture_review', 'editing')
                                 AND b.session_id = photos.session_id AND r.batch_id = photos.capture_batch_id)""",
                (json.dumps(style), photo_id, booking_id),
            )
            return bool(cursor.rowcount)

    def get_photo(self, photo_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                """SELECT p.*, s.pose_template_id FROM photos p
                   JOIN sessions s USING (session_id) WHERE p.photo_id = ?""",
                (photo_id,),
            ).fetchone()
        return self._photo_dict(row) if row else None

    def list_photos(self, session_id: str | None = None) -> list[dict]:
        query = """SELECT p.*, s.pose_template_id FROM photos p
                   JOIN sessions s USING (session_id)"""
        parameters: tuple = ()
        if session_id:
            query += " WHERE p.session_id = ?"
            parameters = (session_id,)
        query += " ORDER BY p.timestamp DESC"
        with self._lock:
            rows = self._connection.execute(query, parameters).fetchall()
        return [self._photo_dict(row) for row in rows]

    @staticmethod
    def _photo_dict(row: sqlite3.Row) -> dict:
        photo = dict(row)
        for column in ("style", "face_landmarks"):
            value = photo.pop(f"{column}_json", None)
            photo[column] = json.loads(value) if value is not None else None
        photo["raw_available"] = photo.get("raw_file_path") is not None
        photo["is_raw"] = bool(photo.get("is_raw", False))
        photo["face_overlay_applied"] = bool(
            photo.get("face_overlay_applied", False)
        )
        return photo

    def record_telemetry(self, device_id: str, metric: str, value: float, timestamp: float) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT INTO telemetry (device_id, metric, value, timestamp) VALUES (?, ?, ?, ?)",
                (device_id, metric, value, timestamp),
            )

    def list_telemetry(self, device_id: str | None = None, limit: int = 100) -> list[dict]:
        query = "SELECT device_id, metric, value, timestamp FROM telemetry"
        parameters: tuple = ()
        if device_id:
            query += " WHERE device_id = ?"
            parameters = (device_id,)
        query += " ORDER BY timestamp DESC LIMIT ?"
        parameters += (limit,)
        with self._lock:
            rows = self._connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

    def update_device(self, device_id: str, status: str, version: str | None = None) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """INSERT INTO devices (device_id, status, version, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(device_id) DO UPDATE SET status = excluded.status,
                       version = excluded.version, updated_at = excluded.updated_at""",
                (device_id, status, version, time.time()),
            )

    def update_led(self, device_id: str, brightness: int) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """INSERT INTO devices (device_id, status, updated_at, led_brightness)
                   VALUES (?, 'unknown', ?, ?)
                   ON CONFLICT(device_id) DO UPDATE SET
                       led_brightness = excluded.led_brightness""",
                (device_id, time.time(), brightness),
            )

    def connected_devices(self) -> int:
        with self._lock:
            row = self._connection.execute(
                "SELECT COUNT(*) AS count FROM devices WHERE status = 'online'"
            ).fetchone()
        return int(row["count"])

    def list_devices(self) -> list[dict]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT device_id, status, version, updated_at, led_brightness FROM devices ORDER BY device_id"
            ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        with self._lock:
            self._connection.close()
