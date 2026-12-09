"""SQLite catalog, administration and payment reporting."""

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from server.face_overlays import OverlayAsset
from server.image_processing import BUILTIN_EFFECTS, EFFECTS, EFFECT_PROCESSORS
from server.photo_layout import FrameTemplate

KINDS = {"frame": "frames", "filter": "effects", "sticker": "overlays"}
DEFAULT_TYPES = {
    "color": "Filter màu", "headwear": "Đồ đội đầu", "eyewear": "Kính",
    "decoration": "Phụ kiện trang trí", "mouth": "Phụ kiện vùng miệng",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS effect_types (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, enabled INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_assets (
    id TEXT PRIMARY KEY, code TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
    effect_type_id TEXT REFERENCES effect_types(id), file_path TEXT,
    preview_path TEXT, config_json TEXT NOT NULL, enabled INTEGER NOT NULL, current INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS catalog_current_code ON catalog_assets(code) WHERE current = 1;
CREATE TABLE IF NOT EXISTS packages (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK(amount >= 0), photo_count INTEGER NOT NULL CHECK(photo_count BETWEEN 1 AND 8),
    status TEXT NOT NULL CHECK(status IN ('draft','active','archived')),
    sort_order INTEGER NOT NULL, revision INTEGER NOT NULL, cover_path TEXT
);
CREATE TABLE IF NOT EXISTS package_assets (
    package_id TEXT NOT NULL REFERENCES packages(id) ON DELETE CASCADE,
    asset_id TEXT NOT NULL REFERENCES catalog_assets(id), sort_order INTEGER NOT NULL,
    PRIMARY KEY(package_id, asset_id)
);
CREATE TABLE IF NOT EXISTS admin_users (
    id TEXT PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE UNIQUE, password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('owner','operator','finance')), enabled INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash TEXT PRIMARY KEY, admin_user_id TEXT NOT NULL REFERENCES admin_users(id),
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_events (
    id INTEGER PRIMARY KEY, admin_user_id TEXT REFERENCES admin_users(id), action TEXT NOT NULL,
    target TEXT NOT NULL, detail_json TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS payment_transactions (
    id TEXT PRIMARY KEY, provider TEXT NOT NULL, external_ref TEXT NOT NULL, payment_id TEXT,
    amount INTEGER NOT NULL CHECK(amount > 0), direction TEXT NOT NULL CHECK(direction IN ('in','refund')),
    status TEXT NOT NULL, actual_at REAL NOT NULL, note TEXT, source_sequence INTEGER, provider_order_code TEXT,
    UNIQUE(provider, direction, external_ref)
);
"""

def _password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=64*1024*1024)
    return f"{salt}:{digest.hex()}"


class StudioStore:
    def __init__(self, storage):
        self.storage = storage
        self.library = storage.photo_dir.parent / "catalog"
        self.library.mkdir(parents=True, exist_ok=True)
        self.database = storage._connection
        self.lock = storage._lock
        with self.lock, self.database:
            self.database.executescript(SCHEMA)
            columns = {row[1] for row in self.database.execute("PRAGMA table_info(payment_transactions)")}
            for name, sql_type in (("source_sequence", "INTEGER"), ("provider_order_code", "TEXT")):
                if name not in columns:
                    self.database.execute(f"ALTER TABLE payment_transactions ADD COLUMN {name} {sql_type}")

    @contextmanager
    def change(self):
        with self.lock, self.database:
            self.database.execute("BEGIN IMMEDIATE")
            yield self.database

    def rows(self, query, args=()):
        with self.lock:
            return [dict(row) for row in self.database.execute(query, args)]

    def audit(self, actor, action, target, detail=None):
        self.database.execute(
            "INSERT INTO admin_events(admin_user_id,action,target,detail_json,created_at) VALUES(?,?,?,?,?)",
            (actor, action, target, json.dumps(detail or {}, ensure_ascii=False), time.time()),
        )

    def seed(self, packages, frames, overlays, photo_count, filter_names=None):
        with self.change() as db:
            db.executemany("INSERT OR IGNORE INTO effect_types VALUES(?,?,1)", DEFAULT_TYPES.items())
            for frame in frames.values():
                config = {"width": frame.width, "height": frame.height, "slots": frame.slots}
                self._seed_asset(db, frame.frame_id, frame.name, "frame", None, str(frame.image_path), config)
            for item in overlays.overlays.values():
                type_id = {"eyes": "eyewear", "mouth": "mouth"}.get(item.anchor, "headwear")
                if item.overlay_id in {"halo", "twemoji_bow"}:
                    type_id = "decoration"
                config = {key: getattr(item, key) for key in ("anchor", "pivot", "offset", "width_ratio", "angle_offset")}
                self._seed_asset(db, item.overlay_id, item.name, "sticker", type_id,
                                 str(overlays.asset_dir / item.overlay_id / "overlay.png"), config)
            for key, name in BUILTIN_EFFECTS.items():
                self._seed_asset(db, key, (filter_names or {}).get(key, name), "filter", "color", None, {"processor_key": key})
            if db.execute("SELECT 1 FROM admin_events WHERE action='studio.seed' LIMIT 1").fetchone():
                return
            available = self.assets(current=True)
            for index, package in enumerate(packages):
                cursor = db.execute(
                    """INSERT OR IGNORE INTO packages VALUES(?,?,?,?,?,'active',?,1,NULL)""",
                    (package["id"], package["name"], package["description"], package["amount"], photo_count, index),
                )
                if cursor.rowcount:
                    ids = []
                    known = {asset["id"] for asset in available}
                    for kind, name in KINDS.items():
                        selection = package["entitlements"][name]
                        ids.extend((asset["id"] for asset in available if asset["kind"] == kind)
                                   if "*" in selection else (key for key in selection if key in known))
                    self._set_package_assets(db, package["id"], ids)
            for table in ("sepay_orders", "payos_orders", "simulated_payments"):
                for row in db.execute(f"SELECT payment_id,entitlements FROM {table} WHERE entitlements LIKE ?", ('%"*"%',)).fetchall():
                    rights = json.loads(row["entitlements"])
                    for name in KINDS.values():
                        if "*" in rights.get(name, []):
                            rights[name] = [asset["id"] for asset in available if KINDS[asset["kind"]] == name]
                    db.execute(f"UPDATE {table} SET entitlements=? WHERE payment_id=?", (json.dumps(rights), row["payment_id"]))
            self.audit(None, "studio.seed", "catalog")

    @staticmethod
    def _seed_asset(db, key, name, kind, type_id, file_path, config):
        db.execute("INSERT OR IGNORE INTO catalog_assets VALUES(?,?,?,?,?,?,NULL,?,1,1)",
                   (key, key, name, kind, type_id, file_path, json.dumps(config)))

    def assets(self, current=False):
        rows = self.rows("SELECT * FROM catalog_assets " + ("WHERE current=1 " if current else "") + "ORDER BY kind, name")
        for row in rows:
            row["config"] = json.loads(row.pop("config_json"))
        return rows

    def types(self):
        return self.rows("SELECT * FROM effect_types ORDER BY name")

    def asset(self, asset_id):
        return next((item for item in self.assets() if item["id"] == asset_id), None)

    def packages(self, active=False):
        with self.lock:
            rows = self.rows("SELECT * FROM packages " + ("WHERE status='active' " if active else "") + "ORDER BY sort_order, name")
            assets = {row["id"]: row for row in self.assets()}
            ids = self.rows("SELECT * FROM package_assets ORDER BY sort_order")
        for row in rows:
            row["assets"] = [assets[link["asset_id"]] for link in ids if link["package_id"] == row["id"]]
        return rows

    def active_access(self):
        with self.lock:
            disabled_types = {item["id"] for item in self.types() if not item["enabled"]}
            assets = [item for item in self.assets(current=True) if item["enabled"] and item["effect_type_id"] not in disabled_types]
        access = {key: [item["id"] for item in assets if KINDS[item["kind"]] == key] for key in KINDS.values()}
        access["asset_types"] = {item["id"]: item["effect_type_id"] for item in assets if item["kind"] == "sticker"}
        return access

    @staticmethod
    def _set_package_assets(db, package_id, asset_ids):
        db.execute("DELETE FROM package_assets WHERE package_id=?", (package_id,))
        db.executemany("INSERT INTO package_assets VALUES(?,?,?)",
                       [(package_id, asset_id, sort) for sort, asset_id in enumerate(asset_ids)])

    def save_package(self, key, value, actor, updating):
        with self.change() as db:
            existing = db.execute("SELECT revision FROM packages WHERE id=?", (key,)).fetchone()
            if bool(existing) != updating or (existing and existing["revision"] != value.revision):
                raise ValueError("Gói đã thay đổi. Tải lại danh sách trước khi lưu.")
            selected = set(value.asset_ids)
            assets = [item for item in self.assets(current=True) if item["id"] in selected]
            if len(assets) != len(value.asset_ids):
                raise ValueError("Có tài nguyên đã thay đổi hoặc bị chọn trùng.")
            if value.status == "active":
                active_ids = {asset_id for ids in self.active_access().values() for asset_id in ids}
                frames = [item for item in assets if item["kind"] == "frame"]
                if not frames or "original" not in selected or not selected <= active_ids:
                    raise ValueError("Gói đang bán cần khung, ảnh gốc và tài nguyên đang bật.")
                if any(len(item["config"]["slots"]) > value.photo_count for item in frames):
                    raise ValueError("Số ô của khung vượt quá số ảnh trong gói.")
                if value.amount <= 0:
                    raise ValueError("Gói đang bán cần giá lớn hơn 0.")
            revision = existing["revision"] + 1 if existing else 1
            db.execute(
                """INSERT INTO packages VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   name=excluded.name, description=excluded.description, amount=excluded.amount,
                   photo_count=excluded.photo_count,status=excluded.status,
                   sort_order=excluded.sort_order,revision=excluded.revision,cover_path=excluded.cover_path""",
                (key, value.name, value.description, value.amount, value.photo_count,
                 value.status, value.sort_order, revision, value.cover_path),
            )
            self._set_package_assets(db, key, value.asset_ids)
            self.audit(actor, "package.save", key, {"revision": revision, "amount": value.amount})
        return revision

    def archive_package(self, key, actor):
        with self.change() as db:
            row = db.execute("SELECT status FROM packages WHERE id=?", (key,)).fetchone()
            if not row:
                raise LookupError("Không tìm thấy gói.")
            used = any(db.execute(f"SELECT 1 FROM {table} WHERE package_id=? LIMIT 1", (key,)).fetchone()
                       for table in ("sepay_orders", "payos_orders", "simulated_payments"))
            if row["status"] == "draft" and not used:
                db.execute("DELETE FROM package_assets WHERE package_id=?", (key,))
                db.execute("DELETE FROM packages WHERE id=?", (key,))
            else:
                db.execute("UPDATE packages SET status='archived',revision=revision+1 WHERE id=?", (key,))
            self.audit(actor, "package.archive", key)

    def selling(self, asset_id):
        return self.rows("""SELECT p.id, p.name, p.photo_count FROM packages p JOIN package_assets x
                          ON x.package_id=p.id WHERE x.asset_id=? AND p.status='active'""", (asset_id,))

    def save_asset(self, old, code, value, config, file_path, actor):
        with self.change() as db:
            if old:
                current = db.execute("SELECT current FROM catalog_assets WHERE id=?", (old["id"],)).fetchone()
                if not current or not current["current"]:
                    raise ValueError("Tài nguyên đã được sửa. Hãy tải lại.")
            if value.effect_type_id and not any(row["id"] == value.effect_type_id and row["enabled"] for row in self.types()):
                raise ValueError("Loại hiệu ứng đang tắt hoặc không tồn tại.")
            if old:
                for package in self.selling(old["id"]):
                    if not value.enabled or (value.kind == "frame" and len(config["slots"]) > package["photo_count"]):
                        raise ValueError(f"Tài nguyên đang dùng trong gói {package['name']}. Hãy sửa gói trước.")
                key = f"{code}-v{uuid.uuid4().hex[:10]}"
                db.execute("UPDATE catalog_assets SET current=0 WHERE id=?", (old["id"],))
            else:
                key = code
            db.execute("INSERT INTO catalog_assets VALUES(?,?,?,?,?,?,?,?,?,1)",
                       (key, code, value.name, value.kind, value.effect_type_id, file_path, value.preview_path,
                        json.dumps(config), value.enabled))
            if old:
                db.execute("""UPDATE packages SET revision=revision+1 WHERE id IN (
                              SELECT package_id FROM package_assets WHERE asset_id=?)""", (old["id"],))
                db.execute("UPDATE package_assets SET asset_id=? WHERE asset_id=?", (key, old["id"]))
            self.audit(actor, "asset.save", key, {"kind": value.kind, "code": code})
        return key

    def save_type(self, key, name, enabled, actor, updating):
        if key == "color" and not enabled:
            raise ValueError("Loại filter màu chứa hiệu ứng ảnh gốc.")
        with self.change() as db:
            exists = db.execute("SELECT 1 FROM effect_types WHERE id=?", (key,)).fetchone()
            if bool(exists) != updating:
                raise ValueError("Mã loại đã tồn tại hoặc không còn dùng.")
            if not enabled and db.execute("""SELECT 1 FROM packages p JOIN package_assets x ON p.id=x.package_id
                                             JOIN catalog_assets a ON x.asset_id=a.id
                                             WHERE p.status='active' AND a.effect_type_id=? LIMIT 1""", (key,)).fetchone():
                raise ValueError("Loại đang được dùng trong gói đang bán.")
            db.execute("""INSERT INTO effect_types VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
                          name=excluded.name,enabled=excluded.enabled""", (key, name, enabled))
            self.audit(actor, "type.save", key, {"enabled": enabled})

    def install_assets(self, state):
        import cv2
        with self.lock:
            frame_templates = {}
            overlay_assets = {}
            overlay_paths = {}
            type_ids = {}
            for item in self.assets():
                key, name, config = item["id"], item["name"], item["config"]
                if item["kind"] == "filter":
                    EFFECT_PROCESSORS[key] = config["processor_key"]
                    EFFECTS[key] = name
                elif item["kind"] == "frame":
                    frame_templates[key] = FrameTemplate(key, name, Path(item["file_path"]), config["width"],
                                                         config["height"], tuple(map(tuple, config["slots"])))
                else:
                    image = cv2.imread(item["file_path"], cv2.IMREAD_UNCHANGED)
                    if image is None:
                        raise ValueError(f"Không thể mở sticker {key}")
                    overlay_assets[key] = OverlayAsset(key, name, image=image, **config)
                    overlay_paths[key] = item["file_path"]
                    type_ids[key] = item["effect_type_id"]
            state.frame_templates = frame_templates
            state.face_overlays.overlays = overlay_assets
            state.face_overlays.paths = overlay_paths
            state.face_overlays.type_ids = type_ids

    def admin_count(self):
        return self.rows("SELECT count(*) AS n FROM admin_users")[0]["n"]

    def admin_users(self):
        return self.rows("SELECT id, username, role, enabled FROM admin_users ORDER BY username")

    def save_admin(self, user_id, username, password, role, enabled, actor=None):
        if password is not None and not 12 <= len(password) <= 256:
            raise ValueError("Mật khẩu cần từ 12 đến 256 ký tự.")
        hash_value = _password_hash(password) if password is not None else None
        with self.change() as db:
            if actor is None and db.execute("SELECT 1 FROM admin_users LIMIT 1").fetchone():
                raise ValueError("Tài khoản chủ đã tồn tại.")
            old = db.execute("SELECT * FROM admin_users WHERE id=?", (user_id,)).fetchone() if user_id else None
            if user_id and not old:
                raise LookupError("Không tìm thấy tài khoản.")
            if old and old["role"] == "owner" and old["enabled"] and (role != "owner" or not enabled):
                if not db.execute("SELECT 1 FROM admin_users WHERE role='owner' AND enabled=1 AND id!=?", (user_id,)).fetchone():
                    raise ValueError("Cần giữ ít nhất một tài khoản chủ đang hoạt động.")
            if old:
                db.execute("UPDATE admin_users SET username=?,password_hash=?,role=?,enabled=? WHERE id=?",
                           (username, hash_value or old["password_hash"], role, enabled, user_id))
                if hash_value or role != old["role"] or not enabled:
                    db.execute("DELETE FROM admin_sessions WHERE admin_user_id=?", (user_id,))
            else:
                if not hash_value:
                    raise ValueError("Cần nhập mật khẩu.")
                user_id = uuid.uuid4().hex
                db.execute("INSERT INTO admin_users VALUES(?,?,?,?,?)", (user_id, username, hash_value, role, enabled))
            self.audit(actor, "admin.save", user_id, {"role": role, "enabled": enabled})
        return user_id

    def login(self, username, password):
        rows = self.rows("SELECT * FROM admin_users WHERE username=? AND enabled=1", (username,))
        stored_hash = rows[0]["password_hash"] if rows else "0" * 32 + ":" + "0" * 128
        matches = hmac.compare_digest(_password_hash(password, stored_hash.split(":")[0]), stored_hash)
        if not rows or not matches:
            return None
        actor = rows[0]
        token = secrets.token_urlsafe(32)
        with self.change() as db:
            current = db.execute("SELECT enabled,password_hash FROM admin_users WHERE id=?", (actor["id"],)).fetchone()
            if not current["enabled"] or current["password_hash"] != actor["password_hash"]:
                return None
            db.execute("DELETE FROM admin_sessions WHERE expires_at<=?", (time.time(),))
            db.execute("INSERT INTO admin_sessions VALUES(?,?,?)", (self.hash_token(token), actor["id"], time.time() + 28800))
        return token

    @staticmethod
    def hash_token(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def session(self, token):
        if not token:
            return None
        rows = self.rows("""SELECT u.id,u.username,u.role FROM admin_users u JOIN admin_sessions s ON u.id=s.admin_user_id
                            WHERE s.token_hash=? AND s.expires_at>? AND u.enabled=1""", (self.hash_token(token), time.time()))
        return rows[0] if rows else None

    def logout(self, token):
        with self.change() as db:
            db.execute("DELETE FROM admin_sessions WHERE token_hash=?", (self.hash_token(token),))

    def revoke_admin_sessions(self, user_id, actor):
        with self.change() as db:
            if not db.execute("SELECT 1 FROM admin_users WHERE id=?", (user_id,)).fetchone():
                raise LookupError("Không tìm thấy tài khoản.")
            db.execute("DELETE FROM admin_sessions WHERE admin_user_id=?", (user_id,))
            self.audit(actor, "admin.revoke_sessions", user_id)

    def report(self, start, end, provider, device, package=None):
        rows = self.rows("""
            WITH orders AS (
                SELECT payment_id,booking_id,package_id,package_name,amount,status,created_at,decided_at,
                       'sepay' AS provider,order_code FROM sepay_orders
                UNION ALL SELECT payment_id,booking_id,package_id,package_name,amount,status,created_at,decided_at,
                       'payos',CAST(order_code AS TEXT) FROM payos_orders
                UNION ALL SELECT payment_id,booking_id,package_id,package_name,amount,status,created_at,decided_at,
                       'simulated',NULL FROM simulated_payments
            )
            SELECT o.*, b.device_id,
              COALESCE((SELECT sum(t.amount) FROM payment_transactions t WHERE t.payment_id=o.payment_id
                        AND t.direction='refund' AND t.actual_at < ?),0) AS refunded,
              (SELECT sum(t.amount) FROM payment_transactions t WHERE t.payment_id=o.payment_id
                        AND t.direction='in' AND t.status IN ('matched','extra')) AS verified_receipt,
              COALESCE((SELECT sum(t.amount) FROM payment_transactions t WHERE t.payment_id=o.payment_id
                        AND t.direction='refund' AND t.actual_at>=? AND t.actual_at<?),0) AS period_refunds
            FROM orders o JOIN guest_bookings b USING(booking_id)
            WHERE (? IS NULL OR o.provider=?) AND (? IS NULL OR b.device_id=?) AND (? IS NULL OR o.package_id=?)
            AND (COALESCE(o.decided_at,o.created_at)>=? AND COALESCE(o.decided_at,o.created_at)<?
                 OR EXISTS(SELECT 1 FROM payment_transactions t WHERE t.payment_id=o.payment_id AND t.actual_at>=? AND t.actual_at<?))
            ORDER BY COALESCE(o.decided_at,o.created_at) DESC
        """, (end, start, end, provider, provider, device, device, package, package, start, end, start, end))
        sale = late = refunded = demo = 0
        for row in rows:
            occurred = row["decided_at"] or row["created_at"]
            if start <= occurred < end:
                if row["provider"] == "simulated":
                    demo += int(row["status"] == "confirmed")
                elif row["status"] == "confirmed":
                    sale += row["amount"]
                elif row["status"] == "paid_late":
                    late += row["amount"]
            refunded += row["period_refunds"]
        transactions = self.rows("""SELECT t.* FROM payment_transactions t WHERE actual_at>=? AND actual_at<?
             AND (? IS NULL OR provider=?) ORDER BY actual_at DESC""", (start, end, provider, provider))
        order_ids = {row["payment_id"] for row in rows}
        transactions = [row for row in transactions
                        if row["payment_id"] in order_ids or (not device and not package and not row["payment_id"])]
        receipts = sum(row["amount"] for row in transactions if row["direction"] == "in")
        return {"orders": rows, "transactions": transactions,
                "totals": {"sales": sale, "late": late, "refunds": refunded, "net": sale-refunded, "demo": demo,
                           "receipts": receipts}}

    def refund(self, payment_id, amount, reference, note, actor):
        with self.change() as db:
            order = None
            for provider in ("sepay", "payos"):
                order = db.execute(f"SELECT amount,status FROM {provider}_orders WHERE payment_id=?", (payment_id,)).fetchone()
                if order:
                    break
            if not order or order["status"] not in {"confirmed", "paid_late"}:
                raise ValueError("Chỉ ghi hoàn tiền cho đơn thu thật đã xác nhận.")
            refunded = db.execute("""SELECT COALESCE(sum(amount),0) FROM payment_transactions WHERE
                                     payment_id=? AND direction='refund'""", (payment_id,)).fetchone()[0]
            received = db.execute("""SELECT sum(amount) FROM payment_transactions WHERE payment_id=?
                 AND direction='in'""", (payment_id,)).fetchone()[0]
            if received is not None:
                received = max(received, order["amount"])
            if amount + refunded > (received if received is not None else order["amount"]):
                raise ValueError("Số tiền hoàn vượt số tiền có thể hoàn.")
            db.execute("""INSERT INTO payment_transactions(id,provider,external_ref,payment_id,amount,direction,status,actual_at,note)
                       VALUES(?,?,?,?,?,'refund','confirmed',?,?)""",
                       (uuid.uuid4().hex, provider, reference, payment_id, amount, time.time(), note))
            self.audit(actor, "payment.refund_recorded", payment_id, {"amount": amount, "reference": reference})

    def receipt_cursor(self):
        return self.rows("SELECT COALESCE(max(source_sequence),0) AS cursor FROM payment_transactions WHERE provider='sepay'")[0]["cursor"]

    def record_receipt(self, provider, reference, amount, occurred, order_code, status, sequence=None):
        table = {"sepay": "sepay_orders", "payos": "payos_orders"}[provider]
        with self.change() as db:
            order = db.execute(f"SELECT payment_id FROM {table} WHERE order_code=?", (order_code,)).fetchone()
            db.execute("""INSERT INTO payment_transactions(id,provider,external_ref,payment_id,amount,direction,status,
                       actual_at,source_sequence,provider_order_code) VALUES(?,?,?,?,?,'in',?,?,?,?)
                       ON CONFLICT(provider,direction,external_ref) DO UPDATE SET
                       payment_id=COALESCE(payment_transactions.payment_id, excluded.payment_id),
                       source_sequence=COALESCE(excluded.source_sequence, payment_transactions.source_sequence)""",
                       (uuid.uuid4().hex, provider, reference, order["payment_id"] if order else None,
                        amount, status, occurred, sequence, order_code))

    def link_receipts(self):
        with self.change() as db:
            db.execute("""UPDATE payment_transactions SET payment_id=(SELECT payment_id FROM sepay_orders
                           WHERE order_code=payment_transactions.provider_order_code)
                           WHERE provider='sepay' AND payment_id IS NULL AND status!='unmatched'
                           AND provider_order_code IN (SELECT order_code FROM sepay_orders WHERE order_code IS NOT NULL)""")

    def review_receipt(self, key, note, actor):
        with self.change() as db:
            if not db.execute("UPDATE payment_transactions SET note=? WHERE id=? AND direction='in'", (note, key)).rowcount:
                raise LookupError("Không tìm thấy giao dịch.")
            self.audit(actor, "payment.review", key, {"note": note})
