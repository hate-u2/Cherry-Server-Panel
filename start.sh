#!/usr/bin/env sh
cd "$(dirname "$0")"
python3 -c "import psutil" 2>/dev/null || python3 -m pip install --quiet --user psutil 2>/dev/null
exec python3 panel.py
