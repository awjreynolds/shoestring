#!/usr/bin/env bash
set -euo pipefail
file=$1; out=$2; scale=$3; width=$4
tmp=$(mktemp -d); trap 'rm -r "$tmp"' EXIT
timeout 60 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor="$scale" --user-data-dir="$tmp/chrome" --virtual-time-budget=4000 --window-size="$width,6500" --screenshot="$tmp/raw.png" "file://$PWD/$file" >/dev/null 2>&1
uv run -q --with pillow python - "$tmp/raw.png" "$out" "$scale" <<'P'
import sys
from PIL import Image
im = Image.open(sys.argv[1]).convert("RGB"); bg = im.getpixel((2, 2)); w, h = im.size; y = h - 1
while all(im.getpixel((x, y)) == bg for x in range(0, w, 3)): y -= 1
im = im.crop((0, 0, w, min(y + 55 * int(sys.argv[3]), h))); im.save(sys.argv[2]); print(im.size)
P
