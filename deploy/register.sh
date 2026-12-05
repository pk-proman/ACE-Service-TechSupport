#!/bin/bash
# Add ACE Tech Support to the Proman Agent Hub on this server. Run as root, after install.sh.
# No key or token is printed or put on a command line.
set -euo pipefail
HUB_DIR="${HUB_DIR:-/opt/proman-agents/agent-hub}"
ENVF="${ACE_ENV_FILE:-/etc/ace-tech-support.env}"
DEF="${ACE_REGISTER_JSON:-/var/lib/ace-tech-support/register.json}"
die() { echo "STOPPED: $*" >&2; exit 1; }
value() { sed -n "s/^$1=//p" "$ENVF" | head -1; }

[ -f "$HUB_DIR/.env" ] || die "no Hub settings at $HUB_DIR/.env"
[ -f "$ENVF" ] && [ -f "$DEF" ] || die "run deploy/install.sh first"
if [ -n "$(value ACE_INGEST_TOKEN)" ]; then
  echo "already registered: nothing changed"; exit 0
fi
HOST="$(value ACE_BIND_HOST)"
[ -n "$HOST" ] && [ -n "$(value ACE_HUB_TOKEN)" ] || die "the agent settings are incomplete"
cd "$HUB_DIR"

# Allow the Hub to call this address. An empty list means any host, so it is left as it is.
if grep -q '^ALLOWED_AGENT_HOSTS=.' .env && ! grep '^ALLOWED_AGENT_HOSTS=' .env | tr '=,' '\n\n' | grep -qx "$HOST"; then
  echo "== allowing $HOST in the Hub (copy of the old settings kept) and restarting the Hub"
  cp -p .env ".env.bak-$(date +%F-%H%M%S)"
  sed "s/^\(ALLOWED_AGENT_HOSTS=.*[^\"' ]\)\([\"']\{0,1\}\) *$/\1,$HOST\2/" .env > .env.new
  cat .env.new > .env && rm -f .env.new
  docker compose up -d
  sleep "${HUB_WAIT:-8}"
fi

echo "== registering"
OUT="$(ENVF="$ENVF" python3 -c '
import json, os, sys
env = dict(l.rstrip("\n").split("=", 1) for l in open(os.environ["ENVF"]) if "=" in l)
d = json.load(open(sys.argv[1]))
d["credentials"] = env["ACE_HUB_TOKEN"]
print(json.dumps(d))
' "$DEF" | docker compose exec -T agent-hub sh -c 'cat > /tmp/ace.json && node dist/cli/register.js /tmp/ace.json; s=$?; rm -f /tmp/ace.json; exit $s' 2>&1)" \
  || die "the Hub refused the registration: $(printf '%s' "$OUT" | tail -5)"
TOKEN="$(printf '%s\n' "$OUT" | tail -1 | tr -d '\r')"
case "$TOKEN" in ''|*' '*) die "the Hub did not return an ingest token";; esac

# Written with the shell's own redirection so the token never appears in the process list.
NEW="$(while IFS= read -r line; do
  case "$line" in (ACE_INGEST_TOKEN=*) printf 'ACE_INGEST_TOKEN=%s\n' "$TOKEN";; (*) printf '%s\n' "$line";; esac
done < "$ENVF")"
printf '%s\n' "$NEW" > "$ENVF"
systemctl restart ace-tech-support
echo "== done: 'ACE Tech Support' is in the Hub. It should show Healthy within a minute."
