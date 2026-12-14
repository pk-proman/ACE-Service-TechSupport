#!/bin/bash
# Install or update ACE Tech Support on the portal server. Run as root from the repository folder.
# Safe to run again. Usage:
#   OWNER_EMAIL=you@company PORTAL_DIR=/root/proman-edge-ace-prod PORTAL_DB=proman_ace_prod bash deploy/install.sh
set -euo pipefail
say() { echo "== $*"; }
die() { echo "STOPPED: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run as root"
: "${OWNER_EMAIL:?set OWNER_EMAIL to your Agent Hub sign-in email}"
: "${PORTAL_DIR:?set PORTAL_DIR to the live portal checkout}"
: "${PORTAL_DB:?set PORTAL_DB to the live portal database name}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
LIB=/usr/local/lib/ace-tech-support
VAR=/var/lib/ace-tech-support
CH=/var/lib/aceclaude
ENVF=/etc/ace-tech-support.env

for c in python3 git rsync psql docker sudo visudo openssl claude; do
  command -v "$c" >/dev/null || die "'$c' is not installed (see deploy/RUNBOOK.md)"
done
case "$(command -v claude)" in /usr/local/bin/claude|/usr/bin/claude) ;; *) die "claude must be in /usr/local/bin or /usr/bin";; esac
python3 -c 'import ensurepip' 2>/dev/null || die "Python cannot make environments: apt install python3-venv"
[ -d "$PORTAL_DIR/backend" ] || die "no portal checkout at $PORTAL_DIR"
BIND="$(docker network inspect proman_agents -f '{{(index .IPAM.Config 0).Gateway}}')" || die "the Docker network proman_agents was not found"
[ -n "$BIND" ] || die "proman_agents has no gateway address"

say "users"
id aceagent >/dev/null 2>&1 || useradd --system --home-dir "$VAR/state" --shell /usr/sbin/nologin aceagent
id aceclaude >/dev/null 2>&1 || useradd --system --create-home --home-dir "$CH" --shell /usr/sbin/nologin aceclaude
chmod 700 "$CH"

say "check that the agent's user can start Claude"
as_claude() { (cd /tmp && sudo -u aceclaude env HOME="$CH" PATH=/usr/local/bin:/usr/bin:/bin "$@"); }
as_claude claude --version >/dev/null || die "aceclaude cannot run claude --version (is it installed under /root?)"
HELP="$(as_claude claude --help)"
for opt in --restricted --permission-prompts; do
  case "$HELP" in *$opt*) ;; *) die "this Claude Code is too old: it has no $opt option (see RUNBOOK step 1)";; esac
done

say "program in $LIB"
install -d -m 755 "$LIB" "$LIB/acetech" "$LIB/guide" "$LIB/deploy" "$VAR"
install -m 644 "$SRC"/acetech/*.py "$LIB/acetech/"
install -m 644 "$SRC/guide/portal-guide.md" "$LIB/guide/"
install -m 755 "$SRC/deploy/run-claude" "$LIB/run-claude"
install -m 755 "$SRC/deploy/refresh-code.sh" "$LIB/deploy/refresh-code.sh"
[ -x "$LIB/venv/bin/python" ] || python3 -m venv "$LIB/venv"
"$LIB/venv/bin/pip" install -q -r "$SRC/requirements.txt"
chmod -R go+rX,go-w "$LIB"
install -d -m 700 -o aceagent -g aceagent "$VAR/state"

say "code copy"
CODE_GROUP=aceclaude "$LIB/deploy/refresh-code.sh" "$PORTAL_DIR" "$VAR/code"
printf '30 4 * * * root CODE_GROUP=aceclaude %s/deploy/refresh-code.sh %q %s/code\n' "$LIB" "$PORTAL_DIR" "$VAR" > /etc/cron.d/ace-tech-support

say "permission to start Claude (and nothing else)"
TMP="$(mktemp)"
echo "aceagent ALL=(aceclaude) NOPASSWD: $LIB/run-claude" > "$TMP"
visudo -cf "$TMP" >/dev/null || die "sudo rule did not validate"
install -m 440 "$TMP" /etc/sudoers.d/ace-tech-support
rm -f "$TMP"

say "read-only database login on $PORTAL_DB"
if [ ! -s "$CH/.ace-ro-dsn" ]; then PW="$(openssl rand -hex 24)"; else PW="$(sed -E 's#^.*://[^:]+:([^@]+)@.*$#\1#' "$CH/.ace-ro-dsn")"; fi
# The password goes through standard input so it never appears in the process list.
{ printf "\\\\set ro_password '%s'\n" "$PW"; cat "$SRC/deploy/readonly.sql"; } | sudo -u postgres psql -q -d "$PORTAL_DB" >/dev/null
( umask 077; printf 'postgresql://ace_tech_ro:%s@127.0.0.1:5432/%s\n' "$PW" "$PORTAL_DB" > "$CH/.ace-ro-dsn" )
chown aceclaude:aceclaude "$CH/.ace-ro-dsn"

say "check: secret-looking columns the read-only login can still read (review any listed)"
sudo -u postgres psql -tA -d "$PORTAL_DB" -c "SELECT 'WARNING: readable column ' || table_name || '.' || column_name
  FROM information_schema.columns
 WHERE table_schema = 'public' AND data_type IN ('text', 'character varying', 'json', 'jsonb')
   AND column_name ~* '(password|secret|token|otp|apikey|api_key|keyhash)'
   AND has_column_privilege('ace_tech_ro', format('%I.%I', table_schema, table_name), column_name, 'SELECT')"

say "write login for approved data fixes on $PORTAL_DB"
RWF="$VAR/state/rw-dsn"
if [ ! -s "$RWF" ]; then RWPW="$(openssl rand -hex 24)"; else RWPW="$(sed -E 's#^.*://[^:]+:([^@]+)@.*$#\1#' "$RWF")"; fi
{ printf "\\set rw_password '%s'\n" "$RWPW"; cat "$SRC/deploy/readwrite.sql"; } | sudo -u postgres psql -q -d "$PORTAL_DB" >/dev/null
( umask 077; printf 'postgresql://ace_tech_rw:%s@127.0.0.1:5432/%s\n' "$RWPW" "$PORTAL_DB" > "$RWF" )
chown aceagent:aceagent "$RWF"; chmod 600 "$RWF"
# The Claude user must never be able to read it.
if sudo -u aceclaude test -r "$RWF"; then die "aceclaude can read $RWF"; fi

say "settings in $ENVF"
if [ ! -f "$ENVF" ]; then
  ( umask 077; cat > "$ENVF" <<CONF
ACE_OWNER_EMAIL=$OWNER_EMAIL
ACE_HUB_TOKEN=$(openssl rand -hex 24)
ACE_HUB_URL=http://127.0.0.1:8090
ACE_INGEST_TOKEN=
ACE_BIND_HOST=$BIND
ACE_BIND_PORT=8089
ACE_DB_PATH=$VAR/state/requests.db
ACE_CODE_DIR=$VAR/code
ACE_CLAUDE_CMD="sudo -n -u aceclaude $LIB/run-claude"
ACE_CHECK_CMD="sudo -n -u aceclaude $LIB/run-claude --check"
ACE_CLAUDE_TIMEOUT=900
ACE_TOKEN_ISSUED=
CONF
  )
fi
grep -q '^ACE_RW_DSN_FILE=' "$ENVF" || echo "ACE_RW_DSN_FILE=$RWF" >> "$ENVF"
chown root:aceagent "$ENVF"; chmod 640 "$ENVF"

say "service"
install -m 644 "$SRC/deploy/ace-tech-support.service" /etc/systemd/system/
sed "s#__BASE_URL__#http://$BIND:8089#" "$SRC/deploy/register.json" > "$VAR/register.json"
systemctl daemon-reload
systemctl enable -q ace-tech-support
systemctl restart ace-tech-support

say "check: secret files other users (including the agent) can read"
find /root /opt /var/www /home -maxdepth 4 -name '.env*' -type f -perm -004 2>/dev/null | head -20 | while read -r f; do
  sudo -u aceclaude test -r "$f" && echo "WARNING: aceclaude can read $f" || true
done

say "done. Agent address: http://$BIND:8089 . Next: deploy/RUNBOOK.md from step 3."
