#!/bin/bash
# Send the current definition (input form, purpose, timeout) to the Agent Hub for the already
# registered agent. The stored credential is kept. Run as root, after install.sh.
set -euo pipefail
HUB_DIR="${HUB_DIR:-/opt/proman-agents/agent-hub}"
DEF="${ACE_REGISTER_JSON:-/var/lib/ace-tech-support/register.json}"
[ -d "$HUB_DIR" ] && [ -f "$DEF" ] || { echo "STOPPED: Hub folder or definition missing" >&2; exit 1; }
cd "$HUB_DIR"
OUT="$(docker compose exec -T agent-hub sh -c 'cat > /tmp/ace.json && node --input-type=module -e "
import fs from \"node:fs\";
import { AgentInput, updateAgent } from \"./dist/core/registry.js\";
import { db, closeDb } from \"./dist/db/pool.js\";
const def = JSON.parse(fs.readFileSync(\"/tmp/ace.json\", \"utf8\"));
const { rows } = await db().query(\"select id from agent where slug=\$1\", [def.slug]);
if (!rows[0]) throw new Error(\"agent not found\");
await updateAgent(String(rows[0].id), AgentInput.parse(def), \"cli\");
await closeDb();
console.log(\"updated\");
"; s=$?; rm -f /tmp/ace.json; exit $s' < "$DEF" 2>&1)" || { echo "STOPPED: the Hub refused the update: $(printf '%s' "$OUT" | tail -5)" >&2; exit 1; }
echo "$OUT" | tail -1
