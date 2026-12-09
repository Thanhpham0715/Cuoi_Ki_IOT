"""Simulate HC-SR04 presence and LED firmware over MQTT, without GPIO.

Run --self-test for an isolated broker and a repeatable integration scenario.
The proposed sensor/distance topic carries distance_cm, presence and led_on.
It is published for inspection. The current Server has no distance subscriber.
"""

import argparse
import json
import math
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt


class MockESP32:
    def __init__(self, device, near_cm, off_after):
        self.device = device
        self.near_cm = near_cm
        self.off_after = off_after
        self.last_near = float('-inf')
        self.near_samples = 0
        self.led_on = False
        self.commands = {}
        self.lock = threading.Lock()
        self.connected = threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=device)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.client.will_set(self.topic('status'), json.dumps({
            'device_id': device, 'status': 'offline', 'version': 'esp32-mock-1',
        }), qos=1, retain=True)

    def topic(self, suffix):
        return f'photobooth/{self.device}/{suffix}'

    def publish(self, suffix, payload, retain=False):
        result = self.client.publish(self.topic(suffix), json.dumps(payload), qos=1, retain=retain)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f'MQTT publish failed: {result.rc}')

    def on_connect(self, client, userdata, flags, reason, properties):
        if reason.is_failure:
            return
        client.subscribe(self.topic('led/set'), qos=1)
        self.publish('status', {'device_id': self.device, 'status': 'online', 'version': 'esp32-mock-1'}, True)
        self.connected.set()

    def report_led(self):
        self.publish('led/status', {'device_id': self.device, 'brightness': 100 if self.led_on else 0,
                                    'timestamp': time.time()})

    def on_message(self, client, userdata, message):
        try:
            data = json.loads(message.payload)
            command = data['command_id']
            brightness = data['brightness']
            if (message.retain or not isinstance(command, str) or not command
                    or type(brightness) is not int or brightness not in (0, 100)):
                return
            with self.lock:
                # This mock models a two-pin on/off LED. Replay returns the original ACK.
                if command not in self.commands:
                    self.led_on = brightness == 100
                    self.commands[command] = {'command_id': command, 'applied': brightness, 'success': True}
                    if len(self.commands) > 128:
                        del self.commands[next(iter(self.commands))]
                    self.report_led()
                self.publish('device/ack', self.commands[command])
        except (ValueError, KeyError, TypeError):
            return

    def sample(self, distance, now):
        with self.lock:
            valid = distance is not None and math.isfinite(distance) and 2 <= distance <= 400
            near = valid and distance <= self.near_cm
            self.near_samples = self.near_samples + 1 if near else 0
            if self.near_samples >= 2:
                self.last_near = now
            desired = now - self.last_near < self.off_after
            if desired != self.led_on:
                self.led_on = desired
                self.report_led()
            self.publish('sensor/distance', {'device_id': self.device, 'timestamp': time.time(),
                'distance_cm': distance if valid else None, 'presence': desired, 'led_on': self.led_on})
            return self.led_on

    def start(self, host, port):
        self.client.connect(host, port, keepalive=15)
        self.client.loop_start()
        if not self.connected.wait(5):
            self.close()
            raise RuntimeError('MQTT connection timeout')

    def close(self):
        if self.connected.is_set():
            self.publish('status', {'device_id': self.device, 'status': 'offline', 'version': 'esp32-mock-1'}, True)
        self.client.disconnect()
        self.client.loop_stop()


def wait_for(condition):
    deadline = time.monotonic() + 3
    while not condition() and time.monotonic() < deadline:
        time.sleep(.02)
    assert condition(), 'MQTT response timeout'


def scenario(args, host, port):
    device = MockESP32(args.device, args.near_cm, args.off_after)
    messages = []
    monitor = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=args.device + '-monitor')
    subscribed = threading.Event()
    monitor.on_connect = lambda client, *_: client.subscribe(device.topic('#'), qos=1)
    monitor.on_subscribe = lambda *_: subscribed.set()
    monitor.on_message = lambda client, userdata, message: messages.append((message.topic, json.loads(message.payload)))
    monitor.connect(host, port)
    monitor.loop_start()
    try:
        assert subscribed.wait(5), 'Monitor subscription timeout'
        device.start(host, port)
        for value in (250, None, 0, 500, float('nan'), 70):
            assert not device.sample(value, time.monotonic()), 'Invalid or single sample activated LED'
        assert device.sample(65, time.monotonic())
        print('PASS far / invalid / single near sample ignored; two near samples turn LED on', flush=True)
        def send(command, brightness):
            monitor.publish(device.topic('led/set'), json.dumps({'command_id': command, 'brightness': brightness}), qos=1)
        send('test-off', 0)
        wait_for(lambda: any(t.endswith('/device/ack') and p.get('command_id') == 'test-off' for t, p in messages))
        assert not device.led_on
        send('test-off', 100)
        wait_for(lambda: sum(t.endswith('/device/ack') and p.get('command_id') == 'test-off' for t, p in messages) >= 2)
        assert not device.led_on
        send('test-on', 100)
        wait_for(lambda: any(t.endswith('/device/ack') and p.get('command_id') == 'test-on' for t, p in messages))
        assert device.led_on
        print('PASS MQTT LED OFF/ON and duplicate command ACK', flush=True)
        device.sample(60, time.monotonic())
        started = time.monotonic()
        print(f'Waiting {args.off_after:g}s after last near sample...', flush=True)
        while time.monotonic() - started < args.off_after - .05:
            assert device.sample(250, time.monotonic()), 'LED turned off too early'
            time.sleep(.1)
        while time.monotonic() - started < args.off_after + .15:
            time.sleep(.02)
        assert not device.sample(250, time.monotonic()), 'LED did not turn off'
        wait_for(lambda: any(t.endswith('/led/status') and p['brightness'] == 0 for t, p in messages))
        print(f'PASS auto-off after {time.monotonic()-started:.2f}s; {len(messages)} MQTT messages observed', flush=True)
    finally:
        device.close()
        monitor.disconnect()
        monitor.loop_stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--broker', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=1883)
    parser.add_argument('--device', default='esp32-mock')
    parser.add_argument('--near-cm', type=float, default=100)
    parser.add_argument('--off-after', type=float, default=20)
    args = parser.parse_args()
    if not math.isfinite(args.near_cm) or not 2 <= args.near_cm <= 400:
        parser.error('--near-cm must be 2..400')
    if not math.isfinite(args.off_after) or not .2 <= args.off_after <= 3600:
        parser.error('--off-after must be .2..3600 seconds')
    if not args.device or any(c in args.device for c in '/+#'):
        parser.error('Use a device ID without MQTT topic separators or wildcards')
    if not args.self_test:
        scenario(args, args.broker, args.port)
        return
    executable = shutil.which('mosquitto') or r'C:\Program Files\mosquitto\mosquitto.exe'
    with tempfile.TemporaryDirectory(prefix='esp32-mock-') as tmp:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        config = Path(tmp) / 'mosquitto.conf'
        config.write_text(f'listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n', encoding='ascii')
        broker = subprocess.Popen([executable, '-c', str(config)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 5
            while True:
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.2):
                        break
                except OSError:
                    if broker.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError('Temporary MQTT broker failed to start')
                    time.sleep(.05)
            print(f'Isolated broker 127.0.0.1:{port}; device={args.device}', flush=True)
            scenario(args, '127.0.0.1', port)
        finally:
            broker.terminate()
            broker.wait(timeout=5)


if __name__ == '__main__':
    main()
