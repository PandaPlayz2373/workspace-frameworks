#!/bin/bash
# 07:00 daily (launchd com.tfs.disk-report): free space on the mini as JSON for the ops page's Health tab.
# Writes disk.json next to this script; the ops page reads it from there.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
FREE_KB=$(df -k / | awk 'NR==2 {print $4}')
TOTAL_KB=$(df -k / | awk 'NR==2 {print $2}')
uv run --quiet --script "$HERE/disk_json.py" "$FREE_KB" "$TOTAL_KB" > "$HERE/disk.json.tmp"
mv "$HERE/disk.json.tmp" "$HERE/disk.json"
echo "$(date '+%F %T') disk.json written"
