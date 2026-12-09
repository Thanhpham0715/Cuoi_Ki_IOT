"""Touch kiosk for the 480 × 320 Pi LCD. The Pi client owns the camera."""

import argparse
import base64
import io
import json
import logging
import os
import sys
import threading
import time
import tkinter as tk
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.client import HTTPSConnection, HTTPException as HTTPClientError
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from PIL import Image, ImageTk


BG = "#0b1413"
PANEL = "#182925"
INK = "#f0f9f5"
MUTED = "#abc4b9"
ACCENT = "#9deabc"
logger = logging.getLogger(__name__)
CATALOG_TITLES = {
    "packages": "Chọn gói chụp",
    "review": "Xem bộ ảnh", "frames": "Chọn khung", "slots": "Chọn ô ảnh",
    "photos": "Chọn ảnh", "effects": "Chọn filter", "stickers": "Chọn sticker",
}
PAGE_SIZE = 4
SESSION_LIGHT_STAGES = {"ready_to_capture", "capturing", "capture_review", "editing", "rendering", "render_failed"}
SESSION_LIGHT_STATE_TTL = 12
TILE_SCREENS = set(CATALOG_TITLES) | {"editor", "slot"}
TITLES = {
    "created": "Mở phiên chụp", "payment_pending": "Chờ thanh toán",
    "paid_pending_admin": "Chờ Admin duyệt", "ready_to_capture": "Sẵn sàng chụp",
    "capturing": "Đang chụp", "capture_review": "Xem lại bộ ảnh",
    "editing": "Thiết kế Photobook", "rendering": "Đang ghép ảnh",
    "render_failed": "Chưa ghép được ảnh",
}


def q(value):
    return quote(str(value), safe="")


def package_image(package):
    return package.get("cover_url") or next(
        (asset["image_url"] for asset in package.get("assets", [])
         if asset.get("kind") == "frame" and asset.get("image_url")), None)


def svg_qr_to_png(raw):
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")

    def limit_size(pixbuf_loader, width, height):
        if max(width, height) > 1024:
            scale = 1024 / max(width, height)
            pixbuf_loader.set_size(max(1, round(width * scale)), max(1, round(height * scale)))

    loader.connect("size-prepared", limit_size)
    loader.write(raw)
    loader.close()
    pixbuf = loader.get_pixbuf()
    if pixbuf is None:
        raise ValueError("Không đọc được ảnh SVG VietQR.")
    saved, png = pixbuf.save_to_bufferv("png", [], [])
    if not saved:
        raise ValueError("Không chuyển được ảnh SVG VietQR.")
    return bytes(png)


def load_vietqr(url):
    limit = 2 * 1024 * 1024
    for _ in range(3):
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc != "img.vietqr.io" or not target.path.startswith("/image/"):
            raise ValueError("Địa chỉ ảnh VietQR không hợp lệ.")
        connection = HTTPSConnection("img.vietqr.io", timeout=5)
        try:
            connection.request("GET", urlunsplit(("", "", target.path, target.query, "")))
            response = connection.getresponse()
            location = response.getheader("Location")
            if response.status in {301, 302, 303, 307, 308} and location:
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise ValueError(f"VietQR báo lỗi HTTP {response.status}.")
            media_type = (response.getheader("Content-Type") or "").partition(";")[0].strip().lower()
            raw = response.read(limit + 1)
            if not raw or len(raw) > limit:
                raise ValueError("Ảnh VietQR trống hoặc quá lớn.")
            if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                return raw
            if media_type == "image/svg+xml":
                return svg_qr_to_png(raw)
            if media_type in {"image/jpeg", "image/webp"}:
                with Image.open(io.BytesIO(raw), formats=("JPEG", "WEBP")) as image:
                    if max(image.size) > 4096:
                        raise ValueError("Kích thước ảnh VietQR vượt giới hạn.")
                    image.verify()
                return raw
            raise ValueError("VietQR chưa trả về định dạng ảnh hợp lệ.")
        finally:
            connection.close()
    raise ValueError("Ảnh VietQR chuyển hướng quá nhiều lần.")


def vietqr_for_lcd(url):
    target = urlsplit(url)
    if target.path.endswith(("-compact2.png", "-compact2.svg")):
        path = target.path.rsplit("-compact2.", 1)[0] + "-qr_only.svg"
        try:
            return load_vietqr(urlunsplit(target._replace(path=path)))
        except (OSError, ValueError, HTTPClientError):
            pass
    return load_vietqr(url)


class Api:
    def __init__(self, origin, device, token):
        self.origin = origin.rstrip("/")
        self.base = "/api/v1/kiosk/devices/" + q(device)
        self.token = token

    def request(self, path, method="GET", body=None, *, timeout=4, binary=False):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        request = Request(self.origin + path, data, headers, method=method)
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read() if binary else json.load(response)
        except HTTPError as error:
            try:
                detail = json.load(error).get("detail")
            except (ValueError, OSError):
                detail = None
            raise RuntimeError(detail if isinstance(detail, str) else f"Server báo lỗi HTTP {error.code}") from error


class Kiosk:
    def __init__(self, root, api):
        self.root, self.api = root, api
        self.pool = ThreadPoolExecutor(max_workers=3)
        self.state, self.catalog = {}, {}
        self.booking_key = None
        self.cursor = self.watching = None
        self.screen, self.focus, self.slot = "menu", 0, 0
        self.draft = self.qr = self.preview = None
        self.error = ""
        self.online = False
        self.action = self.poll = self.image_job = None
        self.next_poll = self.next_image = 0
        self.image_key = self.image_painted = None
        self.options = []
        self.applied_options = set()
        self.tile_urls = {}
        self.thumbnails = OrderedDict()
        self.thumbnail_job = None
        self.thumbnail_retry = {}
        self.tiles_key = None
        self.sleeping = False
        self.manual_wake_until = 0.0
        self.session_light_until = 0.0

        root.title("Photobooth · Kiosk")
        root.configure(bg=BG)
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(2, weight=1)
        header = tk.Frame(root, bg=BG)
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=(5, 0))
        header.columnconfigure(0, weight=1)
        self.title = tk.Label(header, bg=BG, fg=INK, wraplength=352,
                              font=("DejaVu Sans", 16, "bold"))
        self.title.grid(row=0, column=0, sticky="ew")
        exit_button = tk.Button(header, text="Thoát", command=self.close,
                                bg=PANEL, fg=INK, activebackground=ACCENT,
                                activeforeground=BG, relief="flat", bd=0,
                                font=("DejaVu Sans", 11, "bold"), width=7, pady=7)
        exit_button.grid(row=0, column=1, sticky="ne", padx=(6, 0))
        self.status = self.label(1, 10, MUTED)
        content = tk.Frame(root, bg=BG)
        content.grid(row=2, column=0, sticky="nsew", padx=7)
        content.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=1, minsize=0)
        self.picture = tk.Label(content, bg=BG, fg=MUTED, wraplength=210,
                                font=("DejaVu Sans", 11))
        self.picture.grid(row=0, column=0, sticky="nsew")
        self.catalog_panel = tk.Frame(content, bg=BG, width=227, height=164)
        self.catalog_panel.grid_propagate(False)
        self.catalog_panel.grid(row=0, column=1, sticky="nsew")
        self.catalog_panel.grid_remove()
        for index in range(2):
            self.catalog_panel.rowconfigure(index, weight=1, uniform="tile")
            self.catalog_panel.columnconfigure(index, weight=1, uniform="tile")
        self.tiles = []
        for index in range(PAGE_SIZE):
            tile = tk.Button(
                self.catalog_panel, compound="top", wraplength=104, font=("DejaVu Sans", 9, "bold"),
                bg=PANEL, fg=INK, activebackground=ACCENT, activeforeground=BG,
                bd=0, highlightthickness=2, highlightbackground=BG, takefocus=False,
                padx=2, pady=1, command=lambda offset=index: self.select_tile(offset),
            )
            tile.grid(row=index // 2, column=index % 2, sticky="nsew", padx=2, pady=2)
            self.tiles.append(tile)
        self.choice = self.label(3, 12, ACCENT, bold=True)
        footer = tk.Frame(root, bg=BG)
        footer.grid(row=4, column=0, sticky="ew", padx=6, pady=(3, 7))
        self.buttons = []
        for index, (label, command) in enumerate([
            ("‹ Lùi", lambda: self.move_footer(-1)), ("Tiến ›", lambda: self.move_footer(1)),
            ("Chọn", self.choose), ("Quay lại", self.back),
        ]):
            footer.columnconfigure(index, weight=1, uniform="buttons")
            color = ACCENT if index == 2 else PANEL
            button = tk.Button(
                footer, text=label, command=command, font=("DejaVu Sans", 12, "bold"),
                bg=color, fg=BG if index == 2 else INK, activebackground=ACCENT,
                activeforeground=BG, relief="flat", bd=0, pady=10, takefocus=False,
            )
            button.grid(row=0, column=index, sticky="ew", padx=2)
            self.buttons.append(button)
        root.bind("<Left>", lambda _: self.move(-1))
        root.bind("<Right>", lambda _: self.move(1))
        root.bind("<Return>", lambda _: self.choose())
        root.bind("<BackSpace>", lambda _: self.back())
        root.bind("<F11>", lambda _: self.fullscreen(not root.overrideredirect()))
        root.bind("<Escape>", lambda _: self.close())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.standby = tk.Button(root, text="Photobooth\n\nĐến gần hoặc chạm để bắt đầu",
                                 command=self.wake, bg="#050b09", fg=MUTED,
                                 activebackground=PANEL, activeforeground=INK,
                                 font=("DejaVu Sans", 15, "bold"), relief="flat", bd=0)
        self.tick()

    def label(self, row, size, color, bold=False):
        label = tk.Label(self.root, bg=BG, fg=color, wraplength=462,
                         font=("DejaVu Sans", size, "bold" if bold else "normal"))
        label.grid(row=row, column=0, sticky="nsew", padx=7, pady=2)
        return label

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()

    def wake(self):
        self.manual_wake_until = time.monotonic() + 20
        self.update_standby()

    def should_hold_light(self):
        return time.monotonic() < self.session_light_until

    def update_standby(self):
        state = self.state
        sleeping = (self.online and state.get("presence_active") is False
                    and not (state.get("booking") or state.get("result") or self.action)
                    and time.monotonic() >= self.manual_wake_until)
        if sleeping == self.sleeping:
            return
        self.sleeping = sleeping
        if sleeping:
            self.standby.place(relwidth=1, relheight=1)
            self.standby.lift()
            self.standby.focus_set()
        else:
            self.standby.place_forget()

    def fullscreen(self, enabled):
        self.root.withdraw()
        self.root.overrideredirect(enabled)
        if enabled:
            width, height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.root.geometry(f"{width}x{height}+0+0")
        self.root.deiconify()
        self.root.lift()

    def go(self, screen):
        self.screen, self.focus = screen, 0
        self.error = ""
        if screen in CATALOG_TITLES and self.state.get("booking"):
            self.build_options()
            self.focus = min(self.applied_options, default=0)

    def focus_on(self, label):
        self.focus = next((i for i, item in enumerate(self.build_options()) if item[0] == label), 0)

    def move(self, step):
        if self.options and not self.action:
            self.focus = (self.focus + step) % len(self.options)
            self.render()

    def move_footer(self, step):
        if self.screen in CATALOG_TITLES and len(self.options) > PAGE_SIZE and not self.action:
            count = (len(self.options) + PAGE_SIZE - 1) // PAGE_SIZE
            self.focus = (self.focus // PAGE_SIZE + step) % count * PAGE_SIZE
            self.render()
        else:
            self.move(step)

    def select_tile(self, offset):
        index = self.focus // PAGE_SIZE * PAGE_SIZE + offset
        if not self.action and index < len(self.options):
            self.focus = index
            if self.screen in {"packages", "editor", "slots", "slot"}:
                self.choose()
            else:
                self.render()

    def render_tiles(self):
        show = self.screen in TILE_SCREENS and bool(self.options)
        packages = show and self.screen == "packages"
        if packages:
            self.picture.grid_remove()
        else:
            self.picture.grid()
        if not show:
            self.catalog_panel.grid_remove()
            self.tiles_key = None
            return
        self.catalog_panel.grid(column=0 if packages else 1, columnspan=2 if packages else 1)
        first = self.focus // PAGE_SIZE * PAGE_SIZE
        visible = self.options[first:first + PAGE_SIZE]
        key = (self.screen, self.focus, bool(self.action), tuple(
            (label, image, first + offset in self.applied_options,
             self.tile_urls.get(image, image) in self.thumbnails, image in self.thumbnails)
            for offset, (label, _, image) in enumerate(visible)))
        if key == self.tiles_key:
            return
        self.tiles_key = key
        for offset, tile in enumerate(self.tiles):
            if offset >= len(visible):
                tile.grid_remove()
                continue
            label, _, image = visible[offset]
            index = first + offset
            short = label if packages or len(label) <= 23 else label[:22].rstrip() + "…"
            thumb_url = self.tile_urls.get(image, image)
            photo = (self.thumbnails.get(thumb_url) or self.thumbnails.get(image)) if self.screen in CATALOG_TITLES else None
            selected = index == self.focus
            tile.configure(text=("✓ " if index in self.applied_options else "") + short,
                           wraplength=216 if packages else 104,
                           image=photo or "", bg=ACCENT if selected else PANEL,
                           fg=BG if selected else INK,
                           highlightbackground=ACCENT if selected else BG,
                           state="disabled" if self.action else "normal")
            tile.image = photo
            tile.grid()

    def back(self):
        if self.action:
            return
        parents = {"frames": "editor", "slots": "editor", "slot": "slots",
                   "photos": "slot", "effects": "slot", "stickers": "slot",
                   "preview": "editor", "packages": "menu", "confirm_payment": "packages",
                   "live_stickers": "menu"}
        self.go(parents.get(self.screen, "menu"))
        self.render()

    def choose(self):
        if self.sleeping:
            self.wake()
            return
        if self.online and self.options and not self.action:
            self.error = ""
            self.options[self.focus][1]()
            self.render()

    def mutate(self, path, body=None, done=None, method="POST", timeout=12):
        self.next_poll = 0
        self.action = (self.pool.submit(self.api.request, path, method, body, timeout=timeout), done)

    def remember_qr(self, result):
        self.qr = result
        self.watching = result["booking_id"]

    def booking_url(self, booking_id):
        return self.api.base + "/guest-bookings/" + q(booking_id)

    def photo_url(self, photo_id, style=None):
        style = style or {}
        query = [("effect_id", style.get("effect_id", "original"))]
        overlay_ids = style.get("face_overlay_ids") or []
        if not overlay_ids and style.get("face_overlay_id"):
            overlay_ids = [style["face_overlay_id"]]
        query.extend(("overlay_ids", overlay_id) for overlay_id in overlay_ids)
        if style.get("sticker_positions"):
            query.append(("positions", json.dumps(style["sticker_positions"], separators=(",", ":"))))
        return self.api.base + "/photos/" + q(photo_id) + "/preview?" + urlencode(query)

    def photo_style(self, photo_id):
        photo = next((photo for photo in self.state.get("photos", []) if photo["photo_id"] == photo_id), {})
        style = photo.get("style")
        if style is not None:
            return deepcopy(style)
        overlay_id = self.state.get("default_overlay_id")
        return {"effect_id": self.state.get("default_effect_id") or "original",
                "face_overlay_ids": [overlay_id] if overlay_id else [], "sticker_positions": {}}

    def set_frame(self, frame):
        photos = self.state["photos"]
        previous = self.draft["slots"] if self.draft else []
        available = {photo["photo_id"] for photo in photos}
        slots = []
        for index in range(len(frame["slots"])):
            old = previous[index] if index < len(previous) else {}
            photo_id = old.get("photo_id")
            if photo_id not in available:
                photo_id = next(photo["photo_id"] for photo in photos if photo["photo_id"] in available)
            available.remove(photo_id)
            style = old if old.get("photo_id") == photo_id else self.photo_style(photo_id)
            slots.append({**style, "photo_id": photo_id})
        self.draft = {"frame_id": frame["frame_id"], "slots": slots}
        self.go("editor")
        self.focus_on("Chỉnh từng ô ảnh")

    def open_editor(self, frames):
        saved = self.state.get("photo_layout")
        if not self.draft and saved:
            self.draft = {"frame_id": saved["frame_id"], "slots": deepcopy(saved["slots"])}
        if self.draft:
            self.go("editor")
        elif frames:
            self.set_frame(frames[0])

    def use_photo(self, photo_id):
        slots = self.draft["slots"]
        if slots[self.slot]["photo_id"] == photo_id:
            self.finish_slot_edit()
            return
        for index, slot in enumerate(slots):
            if index != self.slot and slot["photo_id"] == photo_id:
                slots[self.slot], slots[index] = slot, slots[self.slot]
                break
        else:
            slots[self.slot] = {**self.photo_style(photo_id), "photo_id": photo_id}
        self.finish_slot_edit()

    def slot_value(self, key, value):
        self.draft["slots"][self.slot][key] = value
        self.finish_slot_edit()

    def set_stickers(self, style):
        self.draft["slots"][self.slot] = style
        self.finish_slot_edit()

    def finish_slot_edit(self):
        self.go("slot")
        self.focus_on("Xong ô này")

    def close_slot(self):
        self.go("slots")
        self.focus = min(self.slot + 1, len(self.draft["slots"]))

    def request_preview(self, url):
        self.mutate(url + "/photo-layout/preview", self.draft, self.show_preview)

    def confirm_review(self, url):
        self.mutate(url + "/capture-review/continue")

    def open_slot(self, index):
        self.slot = index
        self.go("slot")

    def show_preview(self, result):
        self.preview = result["image"]
        self.go("preview")

    def open_payment(self, package):
        self.package = package
        self.go("confirm_payment")

    def build_options(self):
        options = []
        self.applied_options = set()
        self.tile_urls = {}

        def add(label, command, image=None, *, applied=False, thumbnail=None):
            if applied:
                self.applied_options.add(len(options))
            if thumbnail:
                self.tile_urls[image] = thumbnail
            options.append((label, command, image))

        state = self.state
        booking = state.get("booking")
        result = state.get("result")
        if not booking:
            if result and not result["claimed"]:
                add("Tạo QR tải ảnh", lambda: self.mutate(self.booking_url(result["booking_id"]) + "/qr", done=self.remember_qr))
            add("Tạo phiên mới", lambda: self.mutate(self.api.base + "/guest-bookings", done=self.remember_qr))
            return options

        stage, url = booking["status"], self.booking_url(booking["booking_id"])
        photos = state.get("photos", [])
        overlays = self.catalog.get("face_overlays", [])
        frames = [f for f in self.catalog.get("frame_templates", []) if len(f["slots"]) <= len(photos)]
        if self.screen == "packages":
            for package in state.get("payment_packages", []):
                if package.get("provider") in {"payos", "sepay"} and package["amount"] <= 0:
                    continue
                amount = f'{package["amount"]:,} {package["currency"]}' if package["amount"] else "Demo"
                count = f' · {package["photo_count"]} ảnh' if package.get("photo_count") else ""
                add(package["name"] + "\n" + amount + count,
                    lambda pack=package: self.open_payment(pack), package_image(package))
        elif self.screen == "confirm_payment":
            add("Tạo QR thanh toán" if self.package.get("provider") in {"payos", "sepay"} else "Thanh toán mô phỏng",
                lambda: self.mutate(url + "/payment-intent", {
                    "package_id": self.package["id"], "package_revision": self.package.get("revision"),
                }))
        elif self.screen == "review":
            for index, photo in enumerate(photos, 1):
                add(f"Ảnh {index}/{len(photos)}", lambda: self.confirm_review(url),
                    self.photo_url(photo["photo_id"], photo.get("style")))
        elif self.screen == "live_stickers":
            add("Bỏ phụ kiện", lambda: self.mutate(self.api.base + "/face-overlay", {"overlay_id": None}, method="PUT"))
            for overlay in overlays:
                add(overlay["name"], lambda o=overlay: self.mutate(
                    self.api.base + "/face-overlay", {"overlay_id": o["overlay_id"]}, method="PUT"))
        elif self.screen == "editor":
            add("Đổi khung", lambda: self.go("frames"))
            add("Chỉnh từng ô ảnh", lambda: self.go("slots"))
            add("Xem trước Photobook", lambda: self.request_preview(url))
        elif self.screen == "frames":
            for frame in frames:
                add(f'{frame["name"]} · {len(frame["slots"])} ô', lambda f=frame: self.set_frame(f),
                    "/api/v1/photo-frames/" + q(frame["frame_id"]),
                    applied=self.draft["frame_id"] == frame["frame_id"])
        elif self.screen == "slots":
            for index, slot in enumerate(self.draft["slots"]):
                photo_num = next((p["sequence_number"] for p in photos if p["photo_id"] == slot["photo_id"]), "–")
                add(f"Ô {index + 1} · Ảnh {photo_num}", lambda i=index: self.open_slot(i),
                    self.photo_url(slot["photo_id"], slot))
            add("Xong · Xem trước", lambda: self.request_preview(url))
        elif self.screen in {"slot", "photos", "effects", "stickers"}:
            slot = self.draft["slots"][self.slot]
            current = self.photo_url(slot["photo_id"], slot)
            if self.screen == "slot":
                add("Đổi ảnh", lambda: self.go("photos"), current)
                add("Đổi filter", lambda: self.go("effects"), current)
                if overlays:
                    add("Đổi sticker", lambda: self.go("stickers"), current)
                add("Xong ô này", self.close_slot, current)
            elif self.screen == "photos":
                for index, photo in enumerate(photos, 1):
                    add(f"Ảnh {index}/{len(photos)}", lambda p=photo: self.use_photo(p["photo_id"]),
                        self.photo_url(photo["photo_id"], self.photo_style(photo["photo_id"])),
                        applied=photo["photo_id"] == slot["photo_id"])
            elif self.screen == "effects":
                for effect in self.catalog.get("effects", []):
                    add(effect["name"],
                        lambda e=effect: self.slot_value("effect_id", e["effect_id"]),
                        self.photo_url(slot["photo_id"], {**slot, "effect_id": effect["effect_id"]}),
                        applied=effect["effect_id"] == slot["effect_id"])
            else:
                selected = slot.get("face_overlay_ids") or ([slot["face_overlay_id"]] if slot.get("face_overlay_id") else [])
                cleared = {**slot, "face_overlay_ids": [], "face_overlay_id": None, "sticker_positions": {}}
                add("Không dùng sticker", lambda: self.set_stickers(cleared),
                    self.photo_url(slot["photo_id"], cleared), applied=not selected)
                groups = {overlay["overlay_id"]: overlay.get("effect_type_id") or overlay.get("anchor")
                          for overlay in overlays}
                for overlay in overlays:
                    overlay_id = overlay["overlay_id"]
                    ids = [item for item in selected if groups.get(item) != groups[overlay_id]]
                    if overlay_id not in selected:
                        ids.append(overlay_id)
                    style = {**slot, "face_overlay_ids": ids, "face_overlay_id": None, "sticker_positions": {
                        key: position for key, position in (slot.get("sticker_positions") or {}).items()
                        if key.partition(":")[0] in ids
                    }}
                    add(overlay["name"], lambda value=style: self.set_stickers(value),
                        self.photo_url(slot["photo_id"], style), applied=overlay_id in selected,
                        thumbnail=self.api.base + "/face-overlays/" + q(overlay_id))
        elif self.screen == "preview":
            add("Hoàn tất photobook", lambda: self.mutate(url + "/render", self.draft, timeout=45), self.preview)
            add("Tiếp tục chỉnh", lambda: self.go("editor"), self.preview)
        else:
            if stage == "created" and any(p.get("provider") not in {"payos", "sepay"} or p["amount"] > 0
                                         for p in state.get("payment_packages", [])):
                add("Chọn gói chụp", lambda: self.go("packages"))
            elif stage == "payment_pending":
                payment = state.get("payment") or {}
                if payment.get("provider") in {"payos", "sepay"} and not payment.get("qr_image"):
                    add("Thử lấy lại QR thanh toán", lambda: self.mutate(
                        url + "/payment-intent", {"package_id": payment["package_id"]}))
            elif stage == "ready_to_capture" and state.get("capture_ready"):
                add("Bắt đầu chụp", lambda: self.mutate(url + "/capture-sequence"))
                if overlays:
                    add("Phụ kiện trực tiếp", lambda: self.go("live_stickers"))
            elif stage == "capture_review":
                if photos:
                    add("Xem từng ảnh", lambda: self.go("review"))
                add("Dùng bộ ảnh này", lambda: self.confirm_review(url))
            elif stage == "editing" and frames:
                add("Chỉnh Photobook", lambda: self.open_editor(frames))
            elif stage == "render_failed":
                add("Thử ghép lại", lambda: self.mutate(url + "/render", timeout=45))
            if not booking["qr_redeemed"] and stage != "capturing":
                add("Tạo QR mới", lambda: self.mutate(url + "/qr", done=self.remember_qr))
        return options

    def render(self):
        state = self.state
        booking, result = state.get("booking"), state.get("result")
        stage = booking["status"] if booking else None
        self.options = self.build_options() if self.online else []
        self.focus = min(self.focus, max(0, len(self.options) - 1))
        label, _, image = self.options[self.focus] if self.options else ("", None, None)
        if self.screen == "packages":
            image = None
        title = TITLES.get(stage, "Photobook đã hoàn tất" if result else "Photobooth")
        status = "Chọn để tiếp tục."
        fallback = ""
        now = time.time()

        if not self.online:
            status = "Đang kết nối Server…" if not self.error else self.error
            fallback = "Camera và phiên sẽ hiện khi kết nối."
        elif result:
            seconds = max(0, round(result["expires_at"] - now))
            status = f"Tải ảnh trên điện thoại · còn {seconds} giây"
            image = self.booking_url(result["booking_id"]) + "/final"
        elif stage in {"created", "payment_pending", "paid_pending_admin"}:
            payment = state.get("payment") or {}
            if stage == "payment_pending" and payment.get("provider") in {"payos", "sepay"}:
                title = f'Thanh toán {payment["amount"]:,} VND'
                image = payment.get("qr_image")
                status = "Quét QR thanh toán · Phiên tự mở khi nhận tiền" if image else "Đang chờ mã QR thanh toán."
            elif stage == "created":
                status = "Quét QR hoặc chọn gói"
                if self.screen == "packages":
                    status = "Chạm vào gói hoặc dùng nút Lùi / Tiến."
                elif self.screen == "confirm_payment":
                    title = self.package["name"]
                    status = self.package.get("description") or "Kiểm tra gói trước khi thanh toán."
                    image = package_image(self.package)
            else:
                status = "Chờ nhân viên duyệt thanh toán demo"
        elif stage in {"ready_to_capture", "capturing"}:
            gesture = state.get("gesture") or {}
            status = ("👍 Chụp · ✌ Đổi filter" if gesture.get("active") else "Giơ bàn tay mở để bật AI") if gesture.get("available") else ""
            if state.get("capture_ready"):
                image = self.api.base + "/camera?" + urlencode({"effect_id": state.get("default_effect_id") or "original"})
            else:
                status = state.get("capture_message") or "Camera chưa sẵn sàng."
            if stage == "capturing":
                batch = state.get("capture_sequence") or {}
                shots = sum(shot["status"] == "completed" for shot in batch.get("shots", []))
                remaining = max(0, int((batch.get("next_shot_at") or 0) - now + .999)) if batch.get("status") == "countdown" else 0
                title = f"Chuẩn bị · {remaining}" if remaining else "Đang chụp"
                status = f"Đã chụp {shots}/{batch.get('target_count', 8)} ảnh"
        elif stage == "capture_review":
            status = "✌ Ảnh tiếp · ☝ Ảnh trước · 👍 Dùng bộ ảnh" if (state.get("gesture") or {}).get("available") else "Chạm Lùi hoặc Tiến để xem ảnh."
        elif stage == "editing":
            status = "Chọn khung, ảnh và hiệu ứng."
            if self.screen == "editor" and self.draft:
                frame_id = self.draft["frame_id"]
                frame = next((f for f in self.catalog["frame_templates"] if f["frame_id"] == frame_id), None)
                if frame:
                    image = "/api/v1/photo-frames/" + q(frame_id)
                    status = f'{frame["name"]} · {len(frame["slots"])} ô'
            elif self.screen == "slot":
                slot = self.draft["slots"][self.slot]
                number = next((p["sequence_number"] for p in state["photos"] if p["photo_id"] == slot["photo_id"]), "–")
                effect = next((item["name"] for item in self.catalog["effects"]
                               if item["effect_id"] == slot["effect_id"]), slot["effect_id"])
                ids = slot.get("face_overlay_ids") or [slot.get("face_overlay_id")]
                sticker = ", ".join(item["name"] for item in self.catalog["face_overlays"]
                                    if item["overlay_id"] in ids) or "Không sticker"
                title = f"Ô ảnh {self.slot + 1}"
                status = f"Ảnh {number} · {effect} · {sticker}"
            elif self.screen in CATALOG_TITLES:
                status = "Chạm một ô để xem trước · ✓ Đang dùng" if self.applied_options else "Chạm một ô để xem trước"
                if self.screen == "stickers":
                    status = "Sticker xuất hiện trên ảnh khi nhận được khuôn mặt."
        if self.screen in CATALOG_TITLES and self.options:
            title = CATALOG_TITLES[self.screen]
            if len(self.options) > PAGE_SIZE:
                title += f" · {self.focus // PAGE_SIZE + 1}/{(len(self.options) + PAGE_SIZE - 1) // PAGE_SIZE}"
        if self.qr and self.qr.get("qr_expires_at", 0) > now:
            claim = booking or result or {}
            show_claim_qr = stage != "payment_pending"
            if show_claim_qr and claim.get("booking_id") == self.qr["booking_id"] and not (claim.get("qr_redeemed") or claim.get("claimed")) and self.screen == "menu" and stage != "capturing":
                image = self.qr["qr_image"]
        if self.action:
            status = "Đang xử lý…"
        elif self.error:
            status = self.error
        self.title.configure(text=title)
        self.status.configure(text=status)
        self.choice.configure(text="" if self.screen == "packages" else label)
        if self.screen == "packages" or (stage == "payment_pending" and image):
            self.choice.grid_remove()
        else:
            self.choice.grid()
        paginate = self.screen in CATALOG_TITLES and len(self.options) > PAGE_SIZE
        self.buttons[0].configure(text="‹ Trang" if paginate else "‹ Lùi",
                                  state="normal" if len(self.options) > 1 and not self.action else "disabled")
        self.buttons[1].configure(text="Trang ›" if paginate else "Tiến ›",
                                  state="normal" if len(self.options) > 1 and not self.action else "disabled")
        confirm_labels = {"review": "Dùng bộ", "frames": "Dùng khung", "photos": "Dùng ảnh",
                          "effects": "Áp dụng", "stickers": "Áp dụng"}
        self.buttons[2].configure(text=confirm_labels.get(self.screen, "Chọn gói" if self.screen == "packages" else "Chọn"),
                                  state="normal" if self.options and not self.action else "disabled")
        self.buttons[3].configure(state="normal" if self.screen != "menu" and not self.action else "disabled")
        self.render_tiles()
        payment_qr = stage == "payment_pending" and image
        image_key = (image, 218 if self.screen in TILE_SCREENS and self.options else 450,
                     190 if payment_qr else 146) if image else None
        if image_key != self.image_key:
            self.image_key, self.image_painted, self.next_image = image_key, None, 0
            self.picture.configure(image="", text=fallback or ("Đang tải ảnh…" if image else ""))
            self.picture.image = None
        elif not image:
            self.picture.configure(text=fallback)

    def load_image(self, key, size):
        qr = key.startswith(("data:image/png", "https://"))
        if key.startswith("data:"):
            raw = base64.b64decode(key.split(",", 1)[1])
        elif key.startswith("https://"):
            raw = vietqr_for_lcd(key)
        else:
            raw = self.api.request(key, binary=True)
        with Image.open(io.BytesIO(raw)) as source:
            transparent = "A" in source.getbands() or "transparency" in source.info
            image = source.convert("RGBA" if transparent else "RGB")
        if key.startswith("https://") and image.mode == "RGBA":
            white = Image.new("RGBA", image.size, "white")
            white.alpha_composite(image)
            image = white.convert("RGB")
        image.thumbnail(size, Image.Resampling.NEAREST if qr else Image.Resampling.BILINEAR)
        return image

    def update_thumbnails(self, now):
        if self.thumbnail_job and self.thumbnail_job[1].done():
            url, future = self.thumbnail_job
            self.thumbnail_job = None
            try:
                self.thumbnails[url] = ImageTk.PhotoImage(future.result(), master=self.root)
                self.thumbnail_retry.pop(url, None)
                if len(self.thumbnails) > 64:
                    self.thumbnails.popitem(last=False)
                self.render_tiles()
            except Exception:
                self.thumbnail_retry[url] = now + 10
        if self.thumbnail_job or self.screen not in CATALOG_TITLES or self.action:
            return
        first = self.focus // PAGE_SIZE * PAGE_SIZE
        for _, _, preview in self.options[first:first + PAGE_SIZE]:
            url = self.tile_urls.get(preview, preview)
            if url != preview and now < self.thumbnail_retry.get(url, 0):
                url = preview
            if url and url not in self.thumbnails and now >= self.thumbnail_retry.get(url, 0):
                size = (180, 48) if self.screen == "packages" else (96, 42)
                self.thumbnail_job = (url, self.pool.submit(self.load_image, url, size))
                break

    def apply_state(self, state):
        if not self.online:
            self.error = ""
        self.online = True
        if not self.catalog or state.get("catalog_scope") != self.state.get("catalog_scope"):
            self.catalog = {key: state[key] for key in ("effects", "face_overlays", "frame_templates")}
        self.state = state
        booking = state.get("booking") or {}
        payment = state.get("payment") or {}
        self.session_light_until = (
            time.monotonic() + SESSION_LIGHT_STATE_TTL
            if booking.get("status") in SESSION_LIGHT_STAGES and payment.get("status") == "confirmed"
            else 0.0
        )
        key = (booking.get("booking_id"), booking.get("status"))
        if key != self.booking_key:
            if not self.booking_key or key[0] != self.booking_key[0]:
                self.thumbnail_retry.clear()
            self.booking_key = key
            self.go("review" if key[1] == "capture_review" and state.get("photos") else "menu")
            self.draft = self.preview = None
        self.watching = key[0] or self.watching
        inputs = state.get("inputs") or {}
        self.cursor = inputs.get("cursor")
        if self.screen == "review" and state.get("photos") and not self.action:
            for action in inputs.get("actions", []):
                if action == "review_confirm":
                    self.confirm_review(self.booking_url(key[0]))
                    break
                if action in {"review_next", "review_previous"}:
                    self.focus = (self.focus + (1 if action == "review_next" else -1)) % len(state["photos"])
        self.render()

    def tick(self):
        now = time.monotonic()
        if self.action and self.action[0].done():
            future, done = self.action
            self.action = None
            try:
                result = future.result()
                if done:
                    done(result)
            except Exception as error:
                logger.warning("Kiosk action failed on screen %s: %s", self.screen, error)
                self.error = str(error)
            self.next_poll = 0
            self.render()
        if self.poll and self.poll.done():
            future, self.poll = self.poll, None
            try:
                self.apply_state(future.result())
            except Exception as error:
                self.online = False
                self.error = f"Không kết nối được Server · {error}"
                self.render()
        if not self.poll and now >= self.next_poll:
            query = {"catalog": str(not self.catalog).lower()}
            if self.catalog:
                query["catalog_scope"] = self.state.get("catalog_scope", "")
            if self.watching:
                query["watching"] = self.watching
            if self.cursor:
                query["after"] = self.cursor
            self.poll = self.pool.submit(self.api.request, self.api.base + "/state?" + urlencode(query))
            self.next_poll = now + .75
        self.update_standby()
        if self.sleeping:
            self.root.after(70, self.tick)
            return
        if self.image_job and self.image_job[1].done():
            key, future = self.image_job
            self.image_job = None
            if key == self.image_key:
                try:
                    photo = ImageTk.PhotoImage(future.result(), master=self.root)
                    self.picture.configure(image=photo, text="")
                    self.picture.image = photo
                    self.image_painted = key
                except Exception as error:
                    payment_qr = key[2] == 190
                    self.next_image = now + (3 if payment_qr else 1)
                    if not self.picture.image:
                        if payment_qr:
                            logger.warning("Payment QR load failed: %s", type(error).__name__)
                        self.picture.configure(text="Chưa tải được QR. Đang thử lại…" if payment_qr else "Chưa tải được ảnh")
        if self.image_key and not self.image_job and now >= self.next_image:
            key = self.image_key
            url, width, height = key
            live = url.startswith(self.api.base + "/camera?")
            if live or key != self.image_painted:
                self.image_job = (key, self.pool.submit(self.load_image, url, (width, height)))
                self.next_image = now + .25
        self.update_thumbnails(now)
        self.root.after(70, self.tick)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--pi-dir", type=Path, default=Path("/home/pi/Raspberry_Pi"))
    parser.add_argument("--server", help="Override the server origin")
    parser.add_argument("--device", help="Override the Pi device ID")
    parser.add_argument("--windowed", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.pi_dir.resolve()))
    from shared.config import cfg

    server = cfg["server"]
    origin = args.server or f'http://{server["client_host"]}:{server.get("http_port", 8000)}'
    device = args.device or cfg.get("mqtt", {}).get("device_id", "pi01")
    token = os.environ.get("PHOTOBOOTH_STATIC_TOKEN") or server.get("static_token")
    root = tk.Tk()
    root.geometry("480x320")
    app = Kiosk(root, Api(origin, device, token))
    app.fullscreen(not args.windowed)
    settings = cfg.get("kiosk_presence", {})
    stop_sensor = threading.Event()
    sensor = None
    if settings.get("enabled"):
        from lcd_presence import run, run_serial

        sensor_args = argparse.Namespace(
            server=origin, device=device, trigger=settings.get("trigger_gpio", 5),
            echo=settings.get("echo_gpio", 26), led=None,
            near_cm=settings.get("near_cm", 20), off_after=settings.get("off_after_sec", 20),
            serial_port=settings.get("serial_port", "/dev/ttyACM0"),
        )

        def monitor():
            try:
                source = settings.get("source", "gpio")
                if source == "arduino":
                    run_serial(sensor_args, stop_sensor, token, app.should_hold_light)
                elif source == "gpio":
                    run(sensor_args, stop_sensor, token)
                else:
                    raise ValueError("kiosk_presence.source phải là gpio hoặc arduino")
            except Exception:
                logger.exception("Cảm biến HC-SR04 không hoạt động. Kiosk vẫn dùng được bằng cảm ứng.")

        sensor = threading.Thread(target=monitor, name="kiosk-presence", daemon=True)
        sensor.start()
    try:
        root.mainloop()
    finally:
        stop_sensor.set()
        if sensor:
            sensor.join(timeout=2)


if __name__ == "__main__":
    main()
