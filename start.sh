#!/usr/bin/env sh
cd "$(dirname "$0")"
python3 -c "import psutil" 2>/dev/null || python3 -m pip install --quiet --user psutil 2>/dev/null
if ! python3 -c "import discord" 2>/dev/null; then
  python3 -m pip install --quiet --user discord.py || {
    echo "Could not install Discord bot support." >&2
    exit 1
  }
fi
exec python3 panel.py
