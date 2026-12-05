#!/bin/bash
# Make the copy of the portal code that Claude reads: committed files only, minus anything that
# could hold a secret or instruct Claude. Untracked files (local settings, uploads, keys) never go.
# Usage: refresh-code.sh <live checkout> <destination ending in /code>   (CODE_GROUP = group that may read)
set -euo pipefail
src="${1:-}"
dest="${2:-}"
[ -n "$src" ] && [ -d "$src/backend" ] || { echo "not a portal checkout: $src" >&2; exit 1; }
case "$dest" in
  /*/code) ;;
  *) echo "destination must be a full path ending in /code: $dest" >&2; exit 1 ;;
esac
# Only ever replace a folder this script made.
if [ -d "$dest" ] && [ -n "$(ls -A "$dest")" ] && [ ! -f "$dest/.ace-code-copy" ]; then
  echo "refusing to replace a folder this script did not make: $dest" >&2; exit 1
fi
parent="$(dirname "$dest")"
mkdir -p "$parent"
raw="$(mktemp -d "$parent/.raw.XXXXXX")"
new="$(mktemp -d "$parent/.new.XXXXXX")"
trap 'rm -rf "$raw" "$new" "$parent/.old.$$"' EXIT
git -c safe.directory="$src" -C "$src" archive HEAD | tar -x -C "$raw"
# -rt without -l: symbolic links are skipped.
rsync -rt \
  --exclude='.env*' --exclude='*.pem' --exclude='*.key' --exclude='id_rsa*' --exclude='id_ed25519*' \
  --exclude='.npmrc' --exclude='*serviceAccount*' --exclude='*firebase-adminsdk*' --exclude='*.dump' \
  --exclude='CLAUDE.md' --exclude='AGENTS.md' --exclude='.claude' --exclude='.mcp.json' \
  "$raw/" "$new/" >/dev/null
: > "$new/.ace-code-copy"
chmod -R u=rwX,g=rX,o= "$new"
[ -z "${CODE_GROUP:-}" ] || chgrp -R "$CODE_GROUP" "$new"
# Swap in one step so a running request never sees a half-made copy.
[ ! -d "$dest" ] || mv "$dest" "$parent/.old.$$"
mv "$new" "$dest"
