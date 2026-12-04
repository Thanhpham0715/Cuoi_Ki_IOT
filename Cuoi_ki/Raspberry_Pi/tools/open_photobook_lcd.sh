#!/usr/bin/env bash
set -euo pipefail

app_dir=$(cd -- "$(dirname -- "$0")" && pwd)
state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/photobook-lcd"
mkdir -p -- "$state_dir"
exec 9>"$state_dir/app.lock"
if ! flock -n 9; then
  exit 0
fi

exec >>"$state_dir/app.log" 2>&1
printf '\nPhotobook · %s\n' "$(date -Is)"
exec /usr/bin/python3 "$app_dir/photobook_lcd.py" "$@"
