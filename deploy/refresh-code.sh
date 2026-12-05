#!/bin/bash
# Copy the live portal code (no secrets, no uploads, no links) to where Claude reads it.
# Usage: refresh-code.sh <live checkout> <destination ending in /code>
set -euo pipefail
src="${1:-}"
dest="${2:-}"
[ -n "$src" ] && [ -d "$src/backend" ] || { echo "not a portal checkout: $src" >&2; exit 1; }
case "$dest" in
  /*/code) ;;
  *) echo "destination must be a full path ending in /code: $dest" >&2; exit 1 ;;
esac
mkdir -p "$dest"
# Start clean so a file excluded today never stays behind from an earlier copy.
find "$dest" -mindepth 1 -delete
# -rt without -l: symbolic links are skipped.
rsync -rt \
  --exclude='.env*' --exclude='.git' --exclude='node_modules' --exclude='uploads' --exclude='.next' \
  --exclude='dist' --exclude='backups' --exclude='*.dump' --exclude='*.pem' --exclude='*.key' \
  --exclude='*serviceAccount*' --exclude='*.log' \
  "$src/" "$dest/" >/dev/null
chmod -R u+rwX,go+rX,go-w "$dest"
