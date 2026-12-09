#!/usr/bin/env bash
set -euo pipefail

test_dir=$(cd -- "$(dirname -- "$0")" && pwd)
spi_node=/proc/device-tree/soc/spi@7e204800/photobooth-ring@0/photobooth,mosi-only

case "${1:-}" in
    --prepare|--blink-ring|--hold-ring|--enable-gpio) ;;
    *)
        printf '%s\n' 'Usage: bash run_ring_test.sh --prepare | --blink-ring | --hold-ring | --enable-gpio [test options]' >&2
        exit 2
        ;;
esac

if [[ ! -f "$spi_node" ]]; then
    sudo modprobe spidev
    sudo dtoverlay -d "$test_dir" photobooth-spi4-mosi
    udevadm settle --timeout=5
fi

if [[ "$1" == --prepare ]]; then
    exec /usr/bin/python3 "$test_dir/test_presence_light.py" --output ring-spi4 --check
fi

exec /usr/bin/python3 "$test_dir/test_presence_light.py" --output ring-spi4 "$@"
