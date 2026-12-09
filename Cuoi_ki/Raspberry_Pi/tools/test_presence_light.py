"""Standalone HC-SR04 test with optional LED output on Pi 4."""

import argparse
import os
import signal
import threading
import time
from contextlib import ExitStack
from importlib.util import find_spec
from pathlib import Path

TRIGGER = 5
ECHO = 6
LED = 26
RING = 12
RING_PHYSICAL = 32
RING_PWM_CHANNEL = 0
RING_COUNT = 16
SPI_RING_DATA = 6
SPI_RING_ECHO = 26
SPI_RING_SPEED = 7_200_000
SPI_RING_RESET = 288  # At least 320 microseconds low at 7.2 MHz
SPI_RING_NODE = Path("/proc/device-tree/soc/spi@7e204800/photobooth-ring@0/photobooth,mosi-only")


class Presence:
    def __init__(self, near_cm, off_after):
        self.near_cm = near_cm
        self.off_after = off_after
        self.near_samples = 0
        self.last_near = float("-inf")

    def update(self, distance, now):
        if distance is not None and 2 <= distance <= self.near_cm:
            self.near_samples += 1
            if self.near_samples >= 2:
                self.last_near = now
        else:
            self.near_samples = 0
        return now - self.last_near < self.off_after


def simulate(args):
    sensor = Presence(args.near_cm, args.off_after)
    cases = [
        (0, 401, False),
        (1, args.near_cm, False),
        (2, args.near_cm, True),
        (2 + args.off_after / 2, None, True),
        (2 + args.off_after + 0.01, 401, False),
    ]
    for now, distance, expected in cases:
        state = sensor.update(distance, now)
        if state != expected:
            raise RuntimeError(f"Unexpected presence state at {now:g}s")
        reading = f"{distance:g} cm" if distance is not None else "no echo"
        print(f"{now:g}s | {reading} | {state_label(args.output, state)}")
    if args.output == "ring-spi4":
        on = spi_ring_frame(args.brightness)
        off = spi_ring_frame(0)
        if (
            len(on) != RING_COUNT * 24 + SPI_RING_RESET
            or off[:RING_COUNT * 24] != bytes([0xC0]) * (RING_COUNT * 24)
            or on[-SPI_RING_RESET:] != bytes(SPI_RING_RESET)
            or on == off
        ):
            raise RuntimeError("Unexpected SPI encoding for the ring.")
        print("SPI4 white/off frames encoded with a 320 us reset.")


def state_label(output, active):
    if output == "sensor":
        return "PRESENCE ACTIVE" if active else "PRESENCE INACTIVE"
    return "LED ON" if active else "LED OFF"


def hardware_issues(output, echo, *, show_pins=False, ring_only=False):
    import lgpio

    pins = [] if ring_only else [(TRIGGER, 29, "TRIG"), (echo, 31 if echo == ECHO else 37, "ECHO")]
    if output == "ring":
        pins.append((RING, RING_PHYSICAL, "WS2812B DI"))
    elif output == "led":
        pins.append((LED, 37, "LED"))
    issues = []
    chip = lgpio.gpiochip_open(0)
    try:
        for gpio, physical, label in pins:
            _, _, _, _, consumer = lgpio.gpio_get_line_info(chip, gpio)
            if show_pins:
                print(f"{label}: GPIO{gpio}, physical pin {physical} | {consumer or 'unclaimed'}")
            if consumer:
                issues.append(f"GPIO{gpio} is claimed by {consumer}.")
    finally:
        lgpio.gpiochip_close(chip)
    if output == "ring":
        pwm_chips = Path("/sys/class/pwm").glob("pwmchip*")
        if any("fe20c000.pwm" in str(chip.resolve()) for chip in pwm_chips):
            issues.append("The kernel already controls the PWM peripheral shared by GPIO12 and GPIO13.")
        if find_spec("rpi_ws281x") is None:
            issues.append("rpi_ws281x is missing from this Python environment.")
        if os.geteuid() != 0:
            issues.append("Run ring output with sudo after the GPIO and PWM checks pass.")
    elif output == "ring-spi4":
        if show_pins:
            print(f"WS2812B DI: GPIO{SPI_RING_DATA}, physical pin 31 | SPI4 MOSI")
        if not SPI_RING_NODE.is_file():
            issues.append("The SPI4 MOSI-only overlay is inactive.")
        elif not Path("/dev/spidev4.0").exists():
            issues.append("The SPI4 overlay is active, but the driver did not create /dev/spidev4.0. Check the kernel log.")
        if find_spec("spidev") is None:
            issues.append("spidev is missing from this Python environment.")
        elif Path("/dev/spidev4.0").exists() and not os.access("/dev/spidev4.0", os.R_OK | os.W_OK):
            issues.append("This user cannot open /dev/spidev4.0.")
    return issues


def ring_output(args, cleanup):
    import rpi_ws281x

    strip = rpi_ws281x.PixelStrip(RING_COUNT, RING, dma=10, brightness=args.brightness, channel=RING_PWM_CHANNEL)
    strip.begin()

    def set_ring(active):
        color = rpi_ws281x.Color(255, 255, 255) if active else rpi_ws281x.Color(0, 0, 0)
        for index in range(RING_COUNT):
            strip.setPixelColor(index, color)
        strip.show()

    cleanup.callback(set_ring, False)
    set_ring(False)
    return set_ring


def spi_ring_frame(value):
    # SPI4 on this Pi uses interrupts and the controller inserts an idle
    # cycle after each byte. One symbol therefore spans nine clock periods.
    channel = bytes(0xFC if value & (1 << shift) else 0xC0 for shift in range(7, -1, -1))
    return channel * (RING_COUNT * 3) + bytes(SPI_RING_RESET)


def spi_ring_output(args, cleanup):
    import spidev

    spi = spidev.SpiDev()
    spi.open(4, 0)
    cleanup.callback(spi.close)
    spi.max_speed_hz = SPI_RING_SPEED
    spi.mode = 0
    spi.no_cs = True
    white = list(spi_ring_frame(args.brightness))
    dark = list(spi_ring_frame(0))

    def set_ring(active):
        spi.xfer2(white if active else dark)

    cleanup.callback(set_ring, False)
    set_ring(False)
    return set_ring


def blink_ring(args, make_output):
    with ExitStack() as cleanup:
        set_ring = make_output(args, cleanup)
        for _ in range(3):
            set_ring(True)
            print("Frame sent: 16 LEDs white", flush=True)
            time.sleep(1)
            set_ring(False)
            print("Frame sent: 16 LEDs off", flush=True)
            time.sleep(1)


def hold_ring(args, make_output):
    with ExitStack() as cleanup:
        set_ring = make_output(args, cleanup)
        duration = args.duration or 10
        set_ring(True)
        print(f"Frame sent: 16 LEDs white for {duration:g} seconds", flush=True)
        time.sleep(duration)
    print("Frame sent: 16 LEDs off", flush=True)


def run(args):
    import lgpio

    sensor = Presence(args.near_cm, args.off_after)
    echo_ready = threading.Event()
    pulse_start = None
    distance = None

    def on_edge(_chip, _gpio, level, timestamp):
        nonlocal pulse_start, distance
        if level == 1:
            pulse_start = timestamp
        elif level == 0 and pulse_start is not None:
            distance = (timestamp - pulse_start) * 0.00001715
            pulse_start = None
            echo_ready.set()

    with ExitStack() as cleanup:
        chip = lgpio.gpiochip_open(0)
        cleanup.callback(lgpio.gpiochip_close, chip)
        lgpio.gpio_claim_output(chip, TRIGGER, 0)
        lgpio.gpio_claim_alert(chip, args.echo_gpio, lgpio.BOTH_EDGES, lgpio.SET_PULL_DOWN)
        callback = lgpio.callback(chip, args.echo_gpio, lgpio.BOTH_EDGES, on_edge)
        cleanup.callback(callback.cancel)
        set_light = None
        if args.output == "ring":
            set_light = ring_output(args, cleanup)
        elif args.output == "ring-spi4":
            set_light = spi_ring_output(args, cleanup)
        elif args.output == "led":
            lgpio.gpio_claim_output(chip, LED, 0)
            cleanup.callback(lgpio.gpio_write, chip, LED, 0)

            def set_light(active):
                lgpio.gpio_write(chip, LED, int(active))

        previous = False
        next_log = 0.0
        end_at = time.monotonic() + args.duration if args.duration else float("inf")
        while time.monotonic() < end_at:
            pulse_start = distance = None
            echo_ready.clear()
            lgpio.tx_pulse(chip, TRIGGER, 10, 1000, pulse_cycles=1)
            measured = distance if echo_ready.wait(0.04) else None
            now = time.monotonic()
            active = sensor.update(measured, now)
            if active != previous:
                if set_light is not None:
                    set_light(active)
                previous = active
                next_log = 0
            if now >= next_log:
                reading = f"{measured:.1f} cm" if measured is not None else "no echo"
                print(f"{reading} | {state_label(args.output, active)}", flush=True)
                next_log = now + 1
            time.sleep(.11)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", choices=("sensor", "led", "ring", "ring-spi4"), default="led")
    parser.add_argument("--echo-gpio", type=int, choices=(ECHO, SPI_RING_ECHO),
                        help="ECHO uses GPIO6 by default, or GPIO26 for ring-spi4")
    parser.add_argument("--near-cm", type=float, default=100)
    parser.add_argument("--off-after", type=float, default=20)
    parser.add_argument("--brightness", type=int, default=24, help="Ring brightness from 1 to 255")
    parser.add_argument("--duration", type=float, default=0, help="Stop automatically after this many seconds")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate", action="store_true")
    mode.add_argument("--check", action="store_true", help="Read GPIO and driver status without driving pins")
    mode.add_argument("--blink-ring", action="store_true", help="Blink the ring three times without the sensor")
    mode.add_argument("--hold-ring", action="store_true", help="Light the ring for 10 seconds without the sensor")
    mode.add_argument("--enable-gpio", action="store_true")
    args = parser.parse_args()
    if args.echo_gpio is None:
        args.echo_gpio = SPI_RING_ECHO if args.output == "ring-spi4" else ECHO
    if args.output == "ring-spi4" and args.echo_gpio == SPI_RING_DATA:
        parser.error("Move the ECHO divider output to GPIO26 for ring-spi4.")
    if args.output == "led" and args.echo_gpio == LED:
        parser.error("The two-pin LED and ECHO cannot both use GPIO26.")
    ring_only = args.blink_ring or args.hold_ring
    if ring_only and args.output not in {"ring", "ring-spi4"}:
        parser.error("Use --output ring or ring-spi4 with --blink-ring or --hold-ring.")
    if not 2 <= args.near_cm <= 400 or not 0 < args.off_after <= 3600 or not 1 <= args.brightness <= 255:
        parser.error("Use --near-cm 2..400, --off-after >0..3600 and --brightness 1..255.")
    if not 0 <= args.duration < float("inf"):
        parser.error("--duration must be a finite non-negative number.")
    if args.simulate:
        simulate(args)
        return
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        issues = hardware_issues(args.output, args.echo_gpio, show_pins=args.check,
                                 ring_only=ring_only or (args.check and args.output in {"ring", "ring-spi4"}))
        if issues:
            parser.exit(1, "\n".join(issues) + "\n")
        if args.check:
            print("GPIO and driver checks passed.")
            return
        if ring_only:
            make_output = ring_output if args.output == "ring" else spi_ring_output
            if args.blink_ring:
                blink_ring(args, make_output)
            else:
                hold_ring(args, make_output)
        else:
            run(args)
    except KeyboardInterrupt:
        return
    except (ImportError, OSError, RuntimeError) as exc:
        parser.exit(1, f"Hardware test: {exc}\n")


if __name__ == "__main__":
    main()
