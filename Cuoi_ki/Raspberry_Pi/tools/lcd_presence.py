"""Read the HC-SR04 and report kiosk presence to Photobooth."""

import argparse
import json
import logging
import os
import signal
import threading
import time
from contextlib import ExitStack
from typing import Callable
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

LCD_FREE_PINS = {0, 1, 5, 6, 12, 13, 16, 19, 20, 21, 26}
logger = logging.getLogger(__name__)


def report(url: str, active: bool, token: str | None = None) -> None:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, json.dumps({"active": active}).encode(), headers, method="PUT")
    with urlopen(request, timeout=0.8):
        pass


def run_serial(
    args: argparse.Namespace, stop: threading.Event, token: str | None = None,
    should_hold_light: Callable[[], bool] | None = None,
) -> None:
    """Forward presence to Server and refresh the Arduino's session light."""
    import select
    import termios
    import tty

    path = f"/api/v1/kiosk/devices/{quote(args.device, safe='')}/presence"
    url = args.server.rstrip("/") + path
    last_error = None
    while not stop.is_set():
        try:
            mode = os.O_RDWR if should_hold_light else os.O_RDONLY
            fd = os.open(args.serial_port, mode | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                tty.setraw(fd, termios.TCSANOW)
                attrs = termios.tcgetattr(fd)
                attrs[2] |= termios.CLOCAL | termios.CREAD
                attrs[4] = attrs[5] = termios.B115200
                termios.tcsetattr(fd, termios.TCSANOW, attrs)
                buffer = b""
                active = None
                next_report = 0.0
                next_light_update = 0.0
                last_hold = None
                last_message = time.monotonic()
                while not stop.is_set():
                    if select.select([fd], [], [], 0.25)[0]:
                        chunk = os.read(fd, 256)
                        if not chunk:
                            raise OSError("Arduino đã ngắt USB")
                        *lines, buffer = (buffer + chunk).split(b"\n")
                        if len(buffer) > 256:
                            buffer = b""
                        for line in lines:
                            message = line.rstrip(b"\r")
                            if message in (b"PRESENCE 0", b"PRESENCE 1"):
                                seen = message == b"PRESENCE 1"
                                if seen != active:
                                    next_report = 0.0
                                    logger.info("Arduino: %s", message.decode("ascii"))
                                active = seen
                                last_message = time.monotonic()
                                last_error = None
                    now = time.monotonic()
                    if now - last_message >= 5:
                        raise OSError("Arduino không gửi trạng thái trong 5 giây")
                    if active is not None and should_hold_light:
                        hold = should_hold_light()
                        if hold != last_hold or (hold and now >= next_light_update):
                            os.write(fd, b"L" if hold else b"l")
                            last_hold = hold
                            next_light_update = now + 1
                    if active is not None and now >= next_report:
                        try:
                            report(url, active, token)
                        except (URLError, OSError) as exc:
                            logger.warning("Server chưa nhận trạng thái Arduino: %s", exc)
                        next_report = time.monotonic() + 2
            finally:
                if should_hold_light and stop.is_set():
                    try:
                        os.write(fd, b"l")
                    except OSError:
                        pass
                os.close(fd)
        except (OSError, termios.error) as exc:
            if str(exc) != last_error:
                logger.warning("Cổng hiện diện %s: %s", args.serial_port, exc)
                last_error = str(exc)
            stop.wait(2)


def validate(args: argparse.Namespace) -> None:
    pins = [args.trigger, args.echo]
    if args.led is not None:
        pins.append(args.led)
    if len(set(pins)) != len(pins) or not set(pins) <= LCD_FREE_PINS:
        raise ValueError("Chọn các GPIO BCM khác nhau, ngoài 26 chân vật lý đầu.")
    if not 2 <= args.near_cm <= 400 or not 0 < args.off_after <= 3600:
        raise ValueError("Ngưỡng hiện diện phải từ 2–400 cm, thời gian chờ từ trên 0 đến 3600 giây.")
    origin = urlsplit(args.server)
    if origin.scheme not in {"http", "https"} or not origin.hostname or origin.path not in {"", "/"} or origin.query or origin.fragment:
        raise ValueError("Địa chỉ Server phải là HTTP(S) origin.")


def run(args: argparse.Namespace, stop: threading.Event | None = None, token: str | None = None) -> None:
    validate(args)
    import lgpio

    stop = stop if stop is not None else threading.Event()
    active = False
    near_samples = 0
    last_near = float("-inf")
    next_report = 0.0
    server_available = True
    echo_ready = threading.Event()
    pulse_start = None
    distance_cm = None

    def on_edge(_chip, _gpio, level, timestamp):
        nonlocal pulse_start, distance_cm
        if level == 1:
            pulse_start = timestamp
        elif level == 0 and pulse_start is not None:
            distance_cm = (timestamp - pulse_start) * 0.00001715
            echo_ready.set()

    path = f"/api/v1/kiosk/devices/{quote(args.device, safe='')}/presence"
    url = args.server.rstrip("/") + path
    with ExitStack() as cleanup:
        chip = lgpio.gpiochip_open(0)
        cleanup.callback(lgpio.gpiochip_close, chip)
        if args.led is not None:
            lgpio.gpio_claim_output(chip, args.led, 0)
            cleanup.callback(lgpio.gpio_write, chip, args.led, 0)
        lgpio.gpio_claim_output(chip, args.trigger, 0)
        lgpio.gpio_claim_alert(chip, args.echo, lgpio.BOTH_EDGES, lgpio.SET_PULL_DOWN)
        callback = lgpio.callback(chip, args.echo, lgpio.BOTH_EDGES, on_edge)
        cleanup.callback(callback.cancel)

        print(f"HC-SR04 TRIG=BCM{args.trigger} ECHO=BCM{args.echo} · {args.near_cm:g} cm · {args.off_after:g} giây", flush=True)
        while not stop.is_set():
            pulse_start = distance_cm = None
            echo_ready.clear()
            lgpio.tx_pulse(chip, args.trigger, 10, 1000, pulse_cycles=1)
            received = echo_ready.wait(0.04)
            now = time.monotonic()
            if received and distance_cm is not None and 2 <= distance_cm <= args.near_cm:
                near_samples += 1
                if near_samples >= 2:
                    last_near = now
            else:
                near_samples = 0
            desired = now - last_near < args.off_after
            if desired != active:
                if args.led is not None:
                    lgpio.gpio_write(chip, args.led, int(desired))
                active = desired
                print(f"Hiện diện: {'có người' if active else 'không có người'}", flush=True)
                next_report = 0
            if now >= next_report:
                try:
                    report(url, active, token)
                except (URLError, OSError) as exc:
                    if server_available:
                        print(f"Server chưa nhận trạng thái hiện diện: {exc}", flush=True)
                    server_available = False
                else:
                    if not server_available:
                        print("Đã kết nối lại Server.", flush=True)
                    server_available = True
                next_report = time.monotonic() + 2
            stop.wait(0.11)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, help="Server origin, e.g. http://192.168.1.10:8000")
    parser.add_argument("--device", default="pi01")
    parser.add_argument("--serial-port", help="Read Arduino presence over USB instead of claiming GPIO")
    parser.add_argument("--trigger", type=int, default=5)
    parser.add_argument("--echo", type=int, default=26)
    parser.add_argument("--led", type=int, help="Optional output GPIO for a two-pin LED")
    parser.add_argument("--near-cm", type=float, default=20)
    parser.add_argument("--off-after", type=float, default=20)
    parser.add_argument("--enable-gpio", action="store_true", help="Confirm the wiring and enable GPIO")
    args = parser.parse_args()
    if not args.serial_port and not args.enable_gpio:
        parser.error("After checking all wiring and the ECHO voltage divider, pass --enable-gpio.")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        token = os.environ.get("PHOTOBOOTH_STATIC_TOKEN")
        if args.serial_port:
            logging.basicConfig(level=logging.INFO)
            run_serial(args, threading.Event(), token)
        else:
            run(args, token=token)
    except ValueError as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
