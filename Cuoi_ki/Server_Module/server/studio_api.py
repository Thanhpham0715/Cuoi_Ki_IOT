"""Admin routes and the public package catalog."""

import csv
import getpass
import hashlib
import io
import math
import re
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from typing_extensions import Annotated

from server.image_processing import BUILTIN_EFFECTS
from server.studio_store import KINDS, StudioStore

router = APIRouter()
COOKIE = "photobooth_admin"
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,63}$")]
FileId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
LOGIN_ATTEMPTS = {}
LOGIN_LOCK = threading.Lock()


class PackageInput(BaseModel):
    id: Slug
    name: Name
    description: str = Field(default="", max_length=1000)
    amount: int = Field(ge=0, le=100_000_000)
    photo_count: int = Field(ge=2, le=8)
    status: Literal["draft", "active", "archived"]
    sort_order: int = Field(default=0, ge=0, le=10000)
    revision: int | None = None
    cover_path: FileId | None = None
    asset_ids: list[Slug] = Field(max_length=200)


class AssetInput(BaseModel):
    code: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,49}$")]
    name: Name
    kind: Literal["frame", "filter", "sticker"]
    effect_type_id: Slug | None = None
    enabled: bool = True
    file_upload: FileId | None = None
    preview_path: FileId | None = None
    config: dict


class FrameInput(BaseModel):
    slots: list[tuple[int, int, int, int]] = Field(min_length=1, max_length=8)


class StickerInput(BaseModel):
    anchor: Literal["eyes", "forehead", "mouth"]
    width_ratio: float = Field(gt=0, le=5)
    pivot: tuple[float, float]
    offset: tuple[float, float]
    angle_offset: float = Field(default=0, ge=-180, le=180)


class FilterInput(BaseModel):
    processor_key: str


class TypeInput(BaseModel):
    id: Slug
    name: Name
    enabled: bool = True


class Login(BaseModel):
    username: Slug
    password: str = Field(min_length=1, max_length=256)


class Account(BaseModel):
    username: Slug
    password: str | None = Field(default=None, min_length=12, max_length=256)
    role: Literal["owner", "operator", "finance"]
    enabled: bool = True


class Refund(BaseModel):
    amount: int = Field(gt=0, le=100_000_000)
    reference: str = Field(min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    note: str = Field(min_length=3, max_length=260)


class Review(BaseModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=260)]


def actor(request, *roles):
    user = request.app.state.studio.session(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, detail="Vui lòng đăng nhập Admin.")
    if roles and user["role"] not in roles:
        raise HTTPException(403, detail="Tài khoản chưa có quyền thực hiện thao tác.")
    return user


def same_origin(request):
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, detail="Yêu cầu cần gửi từ trang quản trị.")
    origin = request.headers.get("origin")
    if origin:
        address = urlsplit(origin)
        if address.scheme not in {"http", "https"} or address.netloc.lower() != request.url.netloc.lower():
            raise HTTPException(403, detail="Nguồn yêu cầu không hợp lệ.")


def fail(exc):
    if isinstance(exc, LookupError):
        raise HTTPException(404, detail=str(exc)) from exc
    if isinstance(exc, sqlite3.IntegrityError):
        raise HTTPException(409, detail="Mã hoặc tham chiếu đã được sử dụng.") from exc
    if isinstance(exc, ValidationError):
        raise HTTPException(422, detail=exc.errors(include_context=False, include_url=False, include_input=False)) from exc
    raise HTTPException(422, detail=str(exc)) from exc


def file_path(studio, key):
    return studio.library / f"{key}.png"


def image_ref(studio, key):
    if key and not file_path(studio, key).is_file():
        raise ValueError("Ảnh tải lên không còn tồn tại. Hãy chọn lại file.")
    return key


def asset_summary(item):
    key = item["id"]
    return {**{field: item[field] for field in ("id", "code", "name", "kind", "effect_type_id", "enabled", "config", "preview_path")},
            "has_file": bool(item["file_path"]),
            "image_url": f"/api/v1/catalog/art/{key}" if item["file_path"] or item["preview_path"] else None}


def package_summary(item, public=False):
    result = {field: item[field] for field in ("id", "name", "description", "amount", "photo_count", "revision",
                                               "status", "sort_order", "cover_path")}
    result["cover_url"] = f"/api/v1/catalog/media/{item['cover_path']}" if item["cover_path"] else None
    result["assets"] = [asset_summary(asset) for asset in item["assets"]]
    if public:
        for field in ("status", "sort_order", "cover_path"):
            result.pop(field)
        for asset in result["assets"]:
            for field in ("enabled", "code", "preview_path", "has_file"):
                asset.pop(field)
    return result


def published(studio, provider, currency):
    result = []
    for item in studio.packages(active=True):
        package = package_summary(item, public=True)
        entitlements = {key: [asset["id"] for asset in item["assets"] if KINDS[asset["kind"]] == key]
                        for key in KINDS.values()}
        entitlements["photo_count"] = item["photo_count"]
        entitlements["asset_types"] = {asset["id"]: asset["effect_type_id"] for asset in item["assets"]
                                       if asset["kind"] == "sticker"}
        result.append({**package, "provider": provider, "currency": currency, "entitlements": entitlements})
    return result


@router.get("/api/v1/admin/auth/me")
def whoami(request: Request):
    studio = request.app.state.studio
    return {"user": studio.session(request.cookies.get(COOKIE)), "initialized": bool(studio.admin_count())}


@router.post("/api/v1/admin/auth/login")
def login(value: Login, request: Request, response: Response):
    same_origin(request)
    key = request.client.host if request.client else "local"
    now = time.monotonic()
    with LOGIN_LOCK:
        for address, attempts in list(LOGIN_ATTEMPTS.items()):
            if attempts[-1] < now - 60:
                del LOGIN_ATTEMPTS[address]
        attempts = LOGIN_ATTEMPTS.setdefault(key, deque())
        while attempts and attempts[0] < now - 60:
            attempts.popleft()
        if len(attempts) >= 8:
            raise HTTPException(429, detail="Thử đăng nhập lại sau một phút.")
        attempts.append(now)
    studio = request.app.state.studio
    token = studio.login(value.username, value.password)
    if not token:
        raise HTTPException(401, detail="Tên đăng nhập hoặc mật khẩu không đúng.")
    response.set_cookie(COOKIE, token, max_age=28800, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
    response.headers["Cache-Control"] = "no-store"
    return {"user": studio.session(token)}


@router.post("/api/v1/admin/auth/logout")
def logout(request: Request, response: Response):
    same_origin(request)
    request.app.state.studio.logout(request.cookies.get(COOKIE, ""))
    response.delete_cookie(COOKIE, httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return {"ok": True}


@router.get("/api/v1/admin/studio/catalog")
def admin_catalog(request: Request):
    actor(request, "owner", "operator")
    studio = request.app.state.studio
    return {"types": studio.types(), "assets": [asset_summary(item) for item in studio.assets(current=True)],
            "packages": [package_summary(item) for item in studio.packages()], "processors": BUILTIN_EFFECTS}


@router.post("/api/v1/admin/studio/uploads", status_code=201)
async def upload(request: Request):
    same_origin(request)
    actor(request, "owner")
    mime = request.headers.get("content-type", "").split(";", 1)[0]
    if mime not in {"image/png", "image/jpeg", "image/webp", "application/octet-stream"}:
        raise HTTPException(415, detail="Chọn file PNG, JPEG hoặc WebP.")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > 8_388_608:
            raise HTTPException(413, detail="Dung lượng tối đa là 8 MB.")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as source:
            if not (1 <= source.width <= 4096 and 1 <= source.height <= 4096):
                raise ValueError("Ảnh tối đa 4096 × 4096 px.")
            if getattr(source, "n_frames", 1) != 1:
                raise ValueError("Chọn ảnh tĩnh.")
            image = source.convert("RGBA")
            buffer = io.BytesIO()
            image.save(buffer, "PNG")
            normalized = buffer.getvalue()
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(422, detail="File không hợp lệ hoặc ảnh vượt kích thước cho phép.") from exc
    key = hashlib.sha256(normalized).hexdigest()
    studio = request.app.state.studio
    stored = file_path(studio, key)
    with studio.lock:
        if not stored.exists():
            temporary = stored.with_suffix(".tmp")
            try:
                temporary.write_bytes(normalized)
                temporary.replace(stored)
            finally:
                temporary.unlink(missing_ok=True)
    return {"id": key, "url": f"/api/v1/catalog/media/{key}", "width": image.width, "height": image.height}


@router.get("/api/v1/catalog/media/{key}")
def catalog_media(key: FileId, request: Request):
    path = file_path(request.app.state.studio, key)
    if not path.is_file():
        raise HTTPException(404, detail="Không tìm thấy ảnh.")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/api/v1/catalog/art/{key}")
def catalog_art(key: Slug, request: Request):
    studio = request.app.state.studio
    item = studio.asset(key)
    if not item:
        raise HTTPException(404, detail="Không tìm thấy tài nguyên.")
    path = file_path(studio, item["preview_path"]) if item["preview_path"] else Path(item["file_path"]) if item["file_path"] else None
    if not path or not path.is_file():
        raise HTTPException(404, detail="Tài nguyên chưa có ảnh.")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


def save_package(value, request, updating):
    same_origin(request)
    user = actor(request, "owner")
    studio = request.app.state.studio
    try:
        image_ref(studio, value.cover_path)
        revision = studio.save_package(value.id, value, user["id"], updating)
    except (ValueError, sqlite3.IntegrityError) as exc:
        fail(exc)
    return {"id": value.id, "revision": revision}


@router.post("/api/v1/admin/studio/packages", status_code=201)
def new_package(value: PackageInput, request: Request):
    return save_package(value, request, False)


@router.put("/api/v1/admin/studio/packages/{key}")
def edit_package(key: Slug, value: PackageInput, request: Request):
    if key != value.id:
        raise HTTPException(422, detail="Mã gói không thể đổi.")
    return save_package(value, request, True)


@router.delete("/api/v1/admin/studio/packages/{key}")
def stop_package(key: Slug, request: Request):
    same_origin(request)
    user = actor(request, "owner")
    try:
        request.app.state.studio.archive_package(key, user["id"])
    except LookupError as exc:
        fail(exc)
    return {"id": key, "status": "archived"}


def asset_config(studio, value, path):
    if value.kind == "filter":
        model = FilterInput.model_validate(value.config)
        if value.effect_type_id != "color" or model.processor_key not in BUILTIN_EFFECTS:
            raise ValueError("Chọn thuật toán có sẵn và loại filter màu.")
        return model.model_dump()
    if path is None:
        raise ValueError("Chọn và tải ảnh từ máy tính.")
    with Image.open(path) as source:
        width, height = source.size
        transparent = source.convert("RGBA").getchannel("A")
        if transparent.getextrema()[0] == 255 or transparent.getextrema()[1] == 0:
            raise ValueError("Khung và sticker cần có cả vùng trong suốt và vùng có hình.")
    if value.kind == "frame":
        if value.effect_type_id is not None:
            raise ValueError("Khung không có loại hiệu ứng.")
        model = FrameInput.model_validate(value.config)
        for x, y, w, h in model.slots:
            if min(x, y) < 0 or min(w, h) < 1 or x+w > width or y+h > height:
                raise ValueError("Mỗi ô ảnh phải nằm trọn trong ảnh khung.")
        return {**model.model_dump(), "width": width, "height": height}
    if not value.effect_type_id or value.effect_type_id == "color":
        raise ValueError("Chọn loại sticker phù hợp.")
    model = StickerInput.model_validate(value.config)
    if any(not math.isfinite(n) or not 0 <= n <= 1 for n in model.pivot):
        raise ValueError("Điểm neo ảnh cần nằm trong khoảng 0–1.")
    if any(not math.isfinite(n) or abs(n) > 3 for n in model.offset):
        raise ValueError("Tọa độ lệch phải nằm trong khoảng −3 đến 3.")
    return model.model_dump()


def save_asset(value, request, old_id=None):
    same_origin(request)
    user = actor(request, "owner")
    studio = request.app.state.studio
    try:
        if value.code == "original":
            raise ValueError("Ảnh gốc là tùy chọn mặc định.")
        with studio.lock:
            old = studio.asset(old_id) if old_id else None
            if old_id and (not old or old["code"] != value.code or old["kind"] != value.kind):
                raise ValueError("Tài nguyên đã đổi hoặc mã và nhóm tài nguyên không khớp.")
            image_ref(studio, value.preview_path)
            source = (str(file_path(studio, image_ref(studio, value.file_upload))) if value.file_upload
                      else old["file_path"] if old else None)
            config = asset_config(studio, value, source)
            key = studio.save_asset(old, value.code, value, config, source, user["id"])
            studio.install_assets(request.app.state)
    except (ValueError, sqlite3.IntegrityError, OSError) as exc:
        fail(exc)
    return asset_summary(studio.asset(key))


@router.post("/api/v1/admin/studio/assets", status_code=201)
def new_asset(value: AssetInput, request: Request):
    return save_asset(value, request)


@router.put("/api/v1/admin/studio/assets/{key}")
def edit_asset(key: Slug, value: AssetInput, request: Request):
    return save_asset(value, request, key)


def save_type(value, request, updating):
    same_origin(request)
    user = actor(request, "owner")
    try:
        request.app.state.studio.save_type(value.id, value.name, value.enabled, user["id"], updating)
    except (ValueError, sqlite3.IntegrityError) as exc:
        fail(exc)
    return {"id": value.id}


@router.post("/api/v1/admin/studio/types", status_code=201)
def new_type(value: TypeInput, request: Request):
    return save_type(value, request, False)


@router.put("/api/v1/admin/studio/types/{key}")
def edit_type(key: Slug, value: TypeInput, request: Request):
    if key != value.id:
        raise HTTPException(422, detail="Mã loại không thể đổi.")
    return save_type(value, request, True)


@router.get("/api/v1/admin/studio/accounts")
def accounts(request: Request):
    actor(request, "owner")
    return request.app.state.studio.admin_users()


def save_account(value, request, key=None):
    same_origin(request)
    user = actor(request, "owner")
    try:
        key = request.app.state.studio.save_admin(key, value.username, value.password, value.role, value.enabled, user["id"])
    except (ValueError, LookupError, sqlite3.IntegrityError) as exc:
        fail(exc)
    return {"id": key}


@router.post("/api/v1/admin/studio/accounts", status_code=201)
def new_account(value: Account, request: Request):
    return save_account(value, request)


@router.put("/api/v1/admin/studio/accounts/{key}")
def edit_account(key: str, value: Account, request: Request):
    return save_account(value, request, key)


@router.post("/api/v1/admin/studio/accounts/{key}/revoke-sessions")
def revoke_sessions(key: str, request: Request):
    same_origin(request)
    user = actor(request, "owner")
    try:
        request.app.state.studio.revoke_admin_sessions(key, user["id"])
    except LookupError as exc:
        fail(exc)
    return {"ok": True}


@router.get("/api/v1/admin/studio/report")
def report(request: Request, start: float, end: float, provider: Literal["sepay", "payos", "simulated"] | None = None,
           device: str | None = None, package: str | None = None, csv_export: bool = False):
    actor(request, "owner", "finance")
    if not math.isfinite(start) or not math.isfinite(end) or end <= start or end-start > 366*86400:
        raise HTTPException(422, detail="Chọn khoảng thời gian hợp lệ, tối đa 366 ngày.")
    result = request.app.state.studio.report(start, end, provider, device, package)
    if not csv_export:
        return result

    def safe_csv(value):
        return "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r", "\n")) else value

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(("record_type", "provider", "reference", "status", "device", "package", "amount_vnd",
                     "refund_period_vnd", "timestamp_utc_epoch"))
    for item in result["orders"]:
        writer.writerow(map(safe_csv, ("order", item["provider"], item["order_code"], item["status"], item["device_id"],
                                       item["package_name"], item["amount"], item["period_refunds"],
                                       item["decided_at"] or item["created_at"])))
    for item in result["transactions"]:
        writer.writerow(map(safe_csv, (item["direction"], item["provider"], item["external_ref"], item["status"], "", "",
                                       item["amount"], "", item["actual_at"])))
    return Response("\ufeff" + output.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="photobooth-report.csv"'})


@router.post("/api/v1/admin/studio/payments/{key}/refund")
def record_refund(key: str, value: Refund, request: Request):
    same_origin(request)
    user = actor(request, "owner", "finance")
    try:
        request.app.state.studio.refund(key, value.amount, value.reference, value.note.strip(), user["id"])
    except (ValueError, sqlite3.IntegrityError) as exc:
        fail(exc)
    return {"ok": True}


@router.post("/api/v1/admin/studio/transactions/{key}/review")
def review_receipt(key: str, value: Review, request: Request):
    same_origin(request)
    user = actor(request, "owner", "finance")
    try:
        request.app.state.studio.review_receipt(key, value.note, user["id"])
    except LookupError as exc:
        fail(exc)
    return {"ok": True}


if __name__ == "__main__":
    from server.storage import Storage
    storage = Storage()
    try:
        studio = StudioStore(storage)
        if studio.admin_count():
            raise SystemExit("Tài khoản chủ đã tồn tại.")
        username = input("Tên đăng nhập Admin: ").strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_-]{1,63}", username):
            raise SystemExit("Tên đăng nhập dùng chữ thường, số, dấu gạch.")
        password = getpass.getpass("Mật khẩu (từ 12 ký tự): ")
        if password != getpass.getpass("Nhập lại: "):
            raise SystemExit("Mật khẩu không khớp.")
        studio.save_admin(None, username, password, "owner", True)
        print("Đã tạo tài khoản chủ hệ thống.")
    finally:
        storage.close()
