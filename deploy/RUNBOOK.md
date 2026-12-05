# ACE Tech Support: install and look after

Run these on the portal server as `root`. Check the live checkout and database name first (step 0).

## 0. Look before installing (changes nothing)
```bash
pm2 list
```
```bash
pm2 describe proman-prod-backend | grep -E "exec cwd|script path"
```
```bash
sudo -u postgres psql -l
```
```bash
df -h / && free -h && docker network ls
```

## 1. Tools the server needs (once)
This server runs other apps. `NEEDRESTART_MODE=l` only lists services that want a restart; without it,
installing a package can restart other apps' services by itself.
```bash
NEEDRESTART_MODE=l apt-get install -y python3-venv rsync git
```
Name the exact Claude Code version: with an older Node.js, npm otherwise installs an old release.
Do not upgrade Node.js for this; other apps use it.
```bash
V=$(npm view @anthropic-ai/claude-code version) && npm install -g @anthropic-ai/claude-code@$V && claude --version
```

## 2. Install
Copy this repository to `/opt/ace-tech-support`, then (put in your own Hub email):
```bash
cd /opt/ace-tech-support && OWNER_EMAIL=you@company.com PORTAL_DIR=/root/proman-edge-ace-prod PORTAL_DB=proman_ace_prod bash deploy/install.sh
```

## 3. Save your Claude login token (you do this yourself)
On any computer with a browser, make a one-year token for your plan:
```bash
claude setup-token
```
On the server, paste it when asked (it is not shown and not kept in shell history):
```bash
read -rsp "Token: " T && echo && ( umask 077; printf '%s\n' "$T" > /var/lib/aceclaude/.claude-token ) && chown aceclaude:aceclaude /var/lib/aceclaude/.claude-token && unset T
```
Record today's date so the Hub warns you before it expires:
```bash
sed -i "s/^ACE_TOKEN_ISSUED=.*/ACE_TOKEN_ISSUED=$(date +%F)/" /etc/ace-tech-support.env && systemctl restart ace-tech-support
```

## 4. Connect to the Agent Hub
1. In the Hub's `.env` (`/opt/proman-agents/agent-hub/.env`), add the agent's address (printed by the installer, without `http://` and port)
   to `ALLOWED_AGENT_HOSTS`, keeping what is there. Then `docker compose up -d` in the Hub's folder.
2. Only if the firewall is on (`ufw status`), let the Hub's network reach port 8089 (use the subnet of `proman_agents`):
   `ufw allow from <subnet> to <agent address> port 8089 proto tcp`
3. In the Hub, **Register agent** using `/var/lib/ace-tech-support/register.json`. The credential is the
   `ACE_HUB_TOKEN` value in `/etc/ace-tech-support.env`.
4. Put the ingest token the Hub shows once into `ACE_INGEST_TOKEN` in that file, then
   `systemctl restart ace-tech-support`.
5. The agent shows **Healthy** within a minute.

## 5. Pilot (record results here)
| # | Question | Agent's answer matches? |
|---|---|---|
| 1 | | |
| 2 | | |
| 3 | | |
| 4 | | |
| 5 | | |
| Ask for a change | refused, data unchanged? | |

## Day to day
| Need | Command |
|---|---|
| Is it running | `systemctl status ace-tech-support` |
| Recent log | `journalctl -u ace-tech-support -n 50` |
| Stop it | `systemctl disable --now ace-tech-support` |
| Update the code copy now | `CODE_GROUP=aceclaude /usr/local/lib/ace-tech-support/deploy/refresh-code.sh /root/proman-edge-ace-prod /var/lib/ace-tech-support/code` |
| After new tables are added to the portal | run `deploy/install.sh` again, and check new tables for secrets |

## Remove completely
```bash
systemctl disable --now ace-tech-support; rm -f /etc/systemd/system/ace-tech-support.service /etc/sudoers.d/ace-tech-support /etc/cron.d/ace-tech-support /etc/ace-tech-support.env
```
```bash
rm -rf /usr/local/lib/ace-tech-support /var/lib/ace-tech-support; userdel aceagent; userdel -r aceclaude
```
```bash
sudo -u postgres psql -d proman_ace_prod -c "DROP OWNED BY ace_tech_ro; DROP ROLE ace_tech_ro;"
```
Then disable the agent in the Hub.
