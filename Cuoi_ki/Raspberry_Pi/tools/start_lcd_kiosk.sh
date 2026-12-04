#!/usr/bin/env bash
set -euo pipefail

pi_dir="${PHOTOBOOTH_PI_DIR:-/home/pi/Raspberry_Pi}"
python="$pi_dir/.venv/bin/python"
script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
presence_script="${PHOTOBOOTH_PRESENCE_SCRIPT:-$script_dir/lcd_presence.py}"
presence=0
if [[ "${1:-}" == "--presence" ]]; then
  presence=1
  shift
fi
if (( ! presence && $# )); then
  printf 'Cách dùng: %s [--presence [--near-cm 100 --off-after 20]]\n' "$0" >&2
  exit 2
fi

cd "$pi_dir"
read -r host port device < <("$python" -c '
from shared.config import cfg
server = cfg["server"]
print(server["client_host"], server.get("http_port", 8000), cfg["mqtt"].get("device_id", "pi01"))
')
origin="http://$host:$port"
if ! curl -fsS --connect-timeout 3 --max-time 5 "$origin/health" >/dev/null; then
  printf 'Pi không truy cập được Server tại %s.\n' "$origin" >&2
  exit 1
fi
camera_device=$("$python" -c '
from shared.config import cfg
camera = cfg.get("camera", {})
print(camera.get("device_path") or "/dev/video" + str(camera.get("device_index", 0)))
')
if [[ ! -r "$camera_device" ]]; then
  printf 'Pi chưa thấy camera USB tại %s.\n' "$camera_device" >&2
  exit 1
fi
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"

pids=()
cleanup() {
  if (( ${#pids[@]} )); then
    kill "${pids[@]}" 2>/dev/null || true
    wait "${pids[@]}" 2>/dev/null || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"$python" -m pi.main &
pids+=("$!")
if (( presence )); then
  /usr/bin/python3 "$presence_script" "$@" --server "$origin" --device "$device" --enable-gpio &
  pids+=("$!")
fi
kiosk_url=$("$python" -c '
import sys
from urllib.parse import urlencode
print(sys.argv[1] + "/kiosk?" + urlencode({"device_id": sys.argv[2], "display": "lcd", "gpio": 0}))
' "$origin" "$device")
chromium --ozone-platform=x11 --disable-gpu \
  --user-data-dir="$HOME/.local/share/photobooth-lcd-chromium" --kiosk "$kiosk_url" &
pids+=("$!")
wait -n "${pids[@]}"
