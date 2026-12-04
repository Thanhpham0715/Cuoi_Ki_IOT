"""Drive the LCD kiosk's presence light and report its state to Photobooth."""

import argparse
import json
import os
import signal
import threading
import time
from contextlib import ExitStack
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


def report(url: str, active: bool) -> None:
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("PHOTOBOOTH_STATIC_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, json.dumps({"active": active}).encode(), headers, method="PUT")
    with urlopen(request, timeout=0.8):
        pass


def run(args: argparse.Namespace) -> None:
    import lgpio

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
        lgpio.gpio_claim_output(chip, args.led, 0)
        cleanup.callback(lgpio.gpio_write, chip, args.led, 0)
        lgpio.gpio_claim_output(chip, args.trigger, 0)
        lgpio.gpio_claim_alert(chip, args.echo, lgpio.BOTH_EDGES, lgpio.SET_PULL_DOWN)
        callback = lgpio.callback(chip, args.echo, lgpio.BOTH_EDGES, on_edge)
        cleanup.callback(callback.cancel)

        while True:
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
                lgpio.gpio_write(chip, args.led, int(desired))
                active = desired
                next_report = 0
            if now >= next_report:
                try:
                    report(url, active)
                except (URLError, OSError) as exc:
                    if server_available:
                        print(f"Server chưa nhận trạng thái hiện diện: {exc}", flush=True)
                    server_available = False
                else:
                    if not server_available:
                        print("Đã kết nối lại Server.", flush=True)
                    server_available = True
                next_report = time.monotonic() + 2
            time.sleep(0.11)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, help="Server origin, e.g. http://192.168.1.10:8000")
    parser.add_argument("--device", default="pi01")
    parser.add_argument("--trigger", type=int, default=5)
    parser.add_argument("--echo", type=int, default=6)
    parser.add_argument("--led", type=int, default=26)
    parser.add_argument("--near-cm", type=float, default=100)
    parser.add_argument("--off-after", type=float, default=20)
    parser.add_argument("--enable-gpio", action="store_true", help="Confirm the wiring and enable GPIO")
    args = parser.parse_args()
    pins = {args.trigger, args.echo, args.led}
    if len(pins) != 3 or not pins <= {0, 1, 5, 6, 12, 13, 16, 19, 20, 21, 26}:
        parser.error("Choose three distinct BCM pins outside physical pins 1–26.")
    if not 2 <= args.near_cm <= 400 or not 0 < args.off_after <= 3600:
        parser.error("Set --near-cm to 2–400 and --off-after to >0–3600 seconds.")
    origin = urlsplit(args.server)
    if origin.scheme not in {"http", "https"} or not origin.hostname or origin.path not in {"", "/"} or origin.query or origin.fragment:
        parser.error("Set --server to an HTTP(S) origin without a path or query.")
    if not args.enable_gpio:
        parser.error("After checking all wiring and the ECHO voltage divider, pass --enable-gpio.")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        run(args)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
