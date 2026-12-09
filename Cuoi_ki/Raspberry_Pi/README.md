# Raspberry Pi module

This is the standalone Raspberry Pi client. Copy the entire `Raspberry_Pi`
folder to the Pi; do not copy only `pi/`, because `shared/` and `config/` are
required at runtime.

## Configure

Edit `config/config.yaml`:

- Set `server.client_host` to the PC/laptop's LAN IP address.
- Set `mqtt.broker_host` to the MQTT broker's LAN IP address.
- The default `camera.mock_hardware: false` uses the real Pi camera/GPIO. Set
  it to `true` only for a software-only demo; startup logs state which source
  is active.
- LED PWM is configured on BCM GPIO18; the physical button defaults to BCM
  GPIO17. With GPIO Zero's default pull-up, wire the button between GPIO17 and
  GND. Set `camera.button_gpio_pin: null` if no physical button is connected.
- To disable the optional BH1750 sensor, set
  `camera.light_sensor_address: null` and `light_control.enabled: false`.
- Set the same `server.static_token` value as the Server module if token
  authentication is enabled there.

For real GPIO hardware, GPIO Zero also needs the `lgpio` pin backend. Install
its build dependencies on Raspberry Pi OS, then install `lgpio` into the active
virtual environment:

```bash
sudo apt update
sudo apt install python3-dev swig liblgpio-dev -y
source .venv/bin/activate
python -m pip install lgpio
```

The `lgpio` backend provides the PWM support required by the configured LED.

The BH1750 backend is only needed if the sensor is enabled. The Pi and PC must
be able to reach each other, and the configured API and MQTT ports must be
reachable through the network/firewall.
The checked-in Pi config uses `10.228.70.213` for both Server and broker;
change those values if the PC's LAN IP changes.

## Install and run

From inside `Raspberry_Pi`:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[pi]"
python -m pi.main
```

The client sends camera frames to the Server over WebSocket and communicates
device status, sensor readings, and commands over MQTT. Captures queued while
offline are stored under `data/offline_photos/` and uploaded after reconnecting.
The default stream resolution is 480x360 at JPEG quality 60 for smoother
preview; high-resolution capture remains configured separately.
The Server recognizes hand gestures and sends capture commands over MQTT; no
pose template or pose-scoring model is required.

The stream defaults to 480x360 at 8 FPS. Pi logs include AI processing time
and observed frame interval/FPS, so you can tell whether the target rate is
actually being met. If the observed rate is low, check network and Pi capture
time as well as AI inference time. If AI time is high, reduce
`camera.width`/`camera.height` to `320x240` and `jpeg_quality` to 50; lower
resolution can reduce gesture accuracy, so verify gestures remain reliable.

## Native touch kiosk on the 480 × 320 LCD

On the LCD Pi, open **Photobook** from the desktop icon or application menu.
The launcher records startup output in `~/.local/state/photobook-lcd/app.log`.

Keep the regular Pi client running for camera capture, upload and gesture AI.
Run the Tkinter kiosk from a second Pi terminal:

```bash
DISPLAY=:0 XAUTHORITY=/home/pi/.Xauthority /usr/bin/python3 /home/pi/iot/photobook_lcd.py
```

The kiosk reads the Server address and device ID from
`/home/pi/Raspberry_Pi/config/config.yaml`. It uses Tkinter and Pillow and
shows the live feed provided by Server. Use **Lùi**, **Tiến**, **Chọn** and
**Quay lại** on the LCD. Tap **Thoát** or press Escape to close the app.
F11 toggles full screen.

### Arduino Uno R3 presence and ring over USB

Upload [photobooth_presence.ino](firmware/photobooth_presence/photobooth_presence.ino)
with the Arduino Uno board selected and the Adafruit NeoPixel library installed.
With power off, wire the HC-SR04 to the Uno.

| Signal | Connection |
| --- | --- |
| HC-SR04 VCC / GND | Uno 5V / GND |
| HC-SR04 TRIG / ECHO | Uno D7 / D8 |
| Ring DI | Uno D6 through 330 Ω |
| Ring 5V / GND | Separate regulated 5 V supply, with its negative tied to Uno GND |
| Uno to Pi | USB data cable |

Remove the old HC-SR04 and ring signal wires from the Pi. The Uno R3 uses 5 V
logic so the HC-SR04 ECHO connects directly to D8. Keep the ring's positive
supply separate from the Uno 5V pin when using an external supply.

Verify the Uno first in Arduino Serial Monitor at 115200 baud. At <=20 cm
the ring lights for 10 s once per approach. It can light again after the
visitor moves away for 1.5 s and returns. The presence signal stays active
for 20 s after the last nearby reading so the kiosk can remain awake.
The Uno sends `PRESENCE 1` or `PRESENCE 0` once per second.

Connect USB to the Pi and check the device name with `ls -l /dev/serial/by-id/`.
Use that path or the detected `/dev/ttyACM0` (some boards use `/dev/ttyUSB0`).
After copying `photobook_lcd.py` and `lcd_presence.py` to `/home/pi/iot`,
set the following keys under the existing `kiosk_presence` section in
`/home/pi/Raspberry_Pi/config/config.yaml` and reopen the Tkinter kiosk.

```yaml
kiosk_presence:
  enabled: true
  source: arduino
  serial_port: /dev/ttyACM0
```

Use only one serial reader at a time. Keep the Server running and set the
serial port to the value detected on the Pi. Adjust `NEAR_CM`,
`WELCOME_LIGHT_MS` or `PRESENCE_HOLD_MS` in the Uno sketch. The Pi forwards
presence to Server and holds the light on for a confirmed, active booking.
Arduino releases the hold if USB commands stop for 5 s. To return to direct Pi sensing,
restore the original sensor wiring and set `source: gpio`.

## Full-screen web kiosk

### Waveshare 480 × 320 LCD

Open `http://<server-LAN-IP>:8000/kiosk?device_id=pi01&display=lcd&gpio=0` in Chromium.
Use **Toàn màn hình** or launch Chromium with `--kiosk` from the Pi desktop.
The four touch buttons navigate the Photobook UI. The regular Pi client owns
the USB camera and sends frames to Server, which continues to run gesture AI.
On the LCD Pi, set `camera.button_gpio_pin: null` and
`camera.led_gpio_pin: null` in the regular Pi client if they still use GPIO17
and GPIO27. Keep physical kiosk navigation disabled for this touch setup.

The independent presence process owns these BCM pins on the LCD Pi:

| Connection | BCM | Physical pin |
| --- | --- | --- |
| HC-SR04 TRIG | 5 | 29 |
| HC-SR04 ECHO through voltage divider | 6 | 31 |
| LED anode through series resistor | 26 | 37 |
| Common ground | — | 39 |

Power off before wiring. Standard HC-SR04 requires a regulated 5 V supply and
common ground. Because physical pins 1–26 are reserved for the LCD and the
remaining header has no 5 V pin, use a separate regulated 5 V supply. Use a
voltage divider on ECHO as shown in the [GPIO Zero HC-SR04 wiring guide](https://gpiozero.readthedocs.io/en/stable/api_input.html#distancesensor-hc-sr04).
Use a 330 Ω series resistor for a basic indicator LED, with cathode to GND.

On the LCD Pi the script can be run from `/home/pi/iot` after installation:

```bash
/usr/bin/python3 lcd_presence.py --server http://<server-LAN-IP>:8000 \
  --device pi01 --near-cm 100 --off-after 20 --enable-gpio
```

It turns on the LED on two consecutive nearby readings and switches it off
after the configured interval without a nearby reading. With the script
connected, the LCD shows a dark standby screen while idle. Proximity or a tap
wakes it. Active bookings and results remain on screen.

The LCD Pi launcher at `/home/pi/iot/start_lcd_kiosk.sh` reads the Server
address and device ID from the camera client's config, checks Server and
camera availability, and starts the camera client and Chromium. Run it with
`--presence --near-cm 100 --off-after 20` to start the HC-SR04 and LED after
wiring. Stop a separately running camera client before using the launcher.

Run Server and the Pi client. Build the Expo web fallback once with
`npm run build:web` inside `photobooth-mobile` so Server can serve it at `/guest`.
On the Pi desktop open
`http://<server-LAN-IP>:8000/kiosk?device_id=pi01` in Chromium and select
**Toàn màn hình**. Use the same device ID as `mqtt.device_id`. The QR uses the
Server address in the kiosk URL by default. If you open the kiosk from
`localhost`, update Server `server.client_host` with the PC's current LAN IP.

Use the on-screen controls or Left, Right, Enter, and Escape on a keyboard.
For physical buttons, set `kiosk.enabled: true` in the Pi configuration and
restart `python -m pi.main`. Each button connects its BCM GPIO to GND:

| Action | Default BCM GPIO |
| --- | --- |
| Next | 22 |
| Previous | 27 |
| Select / OK | 17 |
| Back | 23 |

These pins can be changed under `kiosk.button_pins`. In kiosk mode the Pi sends
the four navigation actions over MQTT. Outside kiosk mode, the legacy capture
button is used.

Press OK to create a booking. Select a package and submit payment on the kiosk
or from the guest page on the phone. Press **Bắt đầu chụp** after the Server
confirms payment and the kiosk reports that the camera is ready. The Server
requires a live stream from the matching Pi and an MQTT broker connection.
For a software demo, the Pi client can use `camera.mock_hardware`.

Each booking allows one capture sequence. The package sets the number of
photos. Review the set and use it to design the photobook. The kiosk and phone
support choosing frames, photos, filters, and stickers. The finished photobook
is available as a JPEG on the phone. A customer who has not claimed the
booking can scan its QR within the configured retention period.

Once the booth is ready, hold an open palm in the camera to
activate AI. Thumbs up starts the capture sequence. A V sign selects the
next filter and an upward index finger selects the previous one. The selected
filter is the default for new photobook slots. Use the buttons or phone to
adjust each slot after capture. For keyboard-only use, append `&gpio=0` to
the kiosk URL to stop polling physical buttons.

In capture review the kiosk opens the photo gallery. Hold a V sign for the next
photo, hold an upward index finger for the previous photo, or hold thumbs up to
accept the set. Release the gesture between commands. GPIO buttons remain
available. Gestures are disabled while editing the photobook.

Before capture, choose **Phụ kiện trực tiếp** to try a face accessory on the
live camera. It becomes the default accessory for each photobook slot, which
can be changed in the editor. Frame rate depends on the Server and network.

## Test real hardware over MQTT only

To check the camera, physical LED, and MQTT connection without starting the
full camera-streaming client, set `camera.mock_hardware: false` and run from
the project folder. The BH1750 test is skipped when its address is `null`:

```bash
python tools/mock_pi_hardware.py
```

The test publishes device status, applies received LED commands to the
configured GPIO, and publishes ACK/status messages. If BH1750 is enabled it
also publishes measured light readings; if a button GPIO is configured, button
presses are sent over MQTT. Press `Ctrl+C` to stop; unexpected disconnects are
reported offline through MQTT Last Will.
