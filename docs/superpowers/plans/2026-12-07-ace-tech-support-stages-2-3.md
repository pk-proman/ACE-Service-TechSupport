# ACE Tech Support, Stages 2 and 3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** From the Agent Hub, approve data fixes (stage 2) and code changes that go to DEV and then live (stage 3). Pilot: an ASM "Close ticket" button.

**Architecture:** Claude still holds no live write access. It returns a *proposal* (data) or edits a plain copy of the code (stage 3). The service validates the proposal, shows it with an approval code, and on approval runs it: data through a narrow database login, code through a root-owned release helper that accepts only a reference and a verb.

**Tech Stack:** as stage 1, plus Docker (throwaway build container), git.

**Spec:** `docs/superpowers/specs/2026-12-06-ace-tech-support-agent-design.md`

## Global Constraints

- Everything in the stage 1 plan's constraints still holds.
- Nothing changes live data or code without the owner's approval of that exact proposal. Approval code: first 8 hex of SHA-256 of the canonical proposal JSON; single use.
- Data: `update` and `insert` only, at most 50 rows, one transaction. Tables: `Customer`, `CustomerSite`, `Equipment`, `Ticket`, `AmcContract`, `AmcScheduledVisit`, `RegionMapping`. Never `Ticket.status`, `closedAt`, `ticketNo`, or any `id`.
- Code: refused paths are `scripts/`, `ecosystem*`, `.env*`, `package.json`, `package-lock.json`, `tsconfig*`, `*.config.*`, `backend/src/auth/`, `.github/`, `.claude/`, `CLAUDE.md`, existing files under `prisma/migrations/`. New migrations may not drop, delete, truncate, rename or change a column type. No new dependencies.
- No existing GitHub branch is ever written. No force push.
- No `apt-get` without `NEEDRESTART_MODE=l`. Nothing restarts except `ace-tech-support` and, on an approved deploy, the portal's own PM2 processes.
- Part A ships and is piloted before Part B starts. Part B can reach DEV without GitHub write access; going live cannot.

## Review Focus

1. Rows change between proposal and approval, or match a different count: nothing is written. (Task 3)
2. The same approval arrives twice, or an old code after a revised proposal: runs once, or is refused. (Task 4)
3. A proposed value, column or table name carrying SQL: treated as a value or refused. (Task 2)
4. A changed file that is a symlink, has `..` in its path, or is a protected file under another letter case: refused. (Task 7)
5. A deploy that fails or is interrupted part-way: previous build restored, request marked, never retried by itself. (Task 9)

## Part A: data fixes

### Task 1: Close the stage 1 leftovers

**Files:** Create `acetech/launch.py`, `tests/test_launch.py`; Modify `acetech/runner.py`, `deploy/run-claude`, `acetech/service.py`, `acetech/store.py`, `deploy/register.json`

**Interfaces, produces:**
- `launch.argv(mode: str, session_id: str | None, code_dir: str) -> list[str]`: the fixed Claude flags for `mode` in `{"ask"}` (Task 6 adds `"code"`); raises `ValueError` on another mode or a session id that is not a UUID.
- `run-claude` accepts only `--check`, `ask [session-uuid]`, `code <ACE-ref> [session-uuid]`, and builds the command through `launch.py`.
- `runner.ask(config, prompt, session_id, mode="ask", ref=None) -> Answer`.
- `store.run_result(run_id) -> dict | None`: each run keeps its own final output.

- [ ] Failing tests: `test_extra_arguments_refused` (`run-claude ask --dangerously-skip-permissions` exits non-zero without starting Claude); `test_flags_fixed`; `test_old_run_keeps_its_answer`; `test_duplicate_reply_gets_first_state`; `test_health_check_cached_5_minutes`.
- [ ] Implement. Set `DISABLE_AUTOUPDATER=1` in `run-claude`; Hub `timeout_seconds` 21600.
- [ ] All tests pass; commit.

### Task 2: Data proposals

**Files:** Create `acetech/changes.py`, `tests/test_changes.py`; Modify `acetech/runner.py` (schema), `guide/portal-guide.md`

**Interfaces, produces:**
- Answer status gains `proposal`, with `change`: `{"op": "update"|"insert", "table": str, "match": {col: value}, "set": {col: value}, "reason": str}` (`match` empty for insert).
- `validate(change: dict) -> dict` (canonical form) or raise `Refused(str)`.
- `code_of(change: dict) -> str` (8 hex).
- `preview(dsn: str, change: dict) -> Preview(rows_before: list[dict], rows_after: list[dict], sql_text: str)`.
- SQL is built only with `psycopg.sql.Identifier` and parameters. Column names must exist in `information_schema`. `updatedAt` is set to `now()` when the table has it. `match` values are equality or a list (`IN`).

- [ ] Failing tests: table and column limits; `match` empty on update refused; 51 rows refused; zero rows refused; a value `x'; drop table "Customer";--` stored literally; a column name `name" = 'x` refused; `code_of` changes when any value changes.
- [ ] Implement; guide tells Claude to check rows with `query` first, to warn when a field is synced from ERPNext, and to send status changes to Regularize.
- [ ] Tests pass; commit.

### Task 3: Writer login and executor

**Files:** Create `deploy/readwrite.sql`, `acetech/execute.py`, `tests/test_execute.py`

**Interfaces, produces:**
- Role `ace_tech_rw`: `SELECT, UPDATE, INSERT` on the seven tables only, no `DELETE`, connection limit 2, `statement_timeout` 15s, `lock_timeout` 5s, applied in one transaction.
- `apply(dsn: str, change: dict, expected_before: list[dict]) -> Result(ok: bool, message: str, after: list[dict])`: `SELECT … FOR UPDATE`, compare with `expected_before`, apply, check row count, commit.
- `undo_of(change, before) -> list[dict]`: proposals restoring each updated row by `id`. Inserts have no automatic undo; the reply names the new `id`.

- [ ] Failing tests on the fixture database: success; row edited in between; extra matching row appears; role cannot delete, alter, or write `User`/`AuditLog`; database error leaves nothing changed; undo restores.
- [ ] Implement; tests pass; commit.

### Task 4: Approvals in the Hub

**Files:** Modify `acetech/service.py`, `acetech/store.py`, `acetech/config.py` (`rw_dsn_file`), `deploy/register.json`; Test `tests/test_approval.py`

**Interfaces:**
- Consumes Tasks 2-3.
- New statuses `awaiting_approval`, `applying`, `done`, `rejected`, `needs_check`. New actions `approve` (needs `ref`, `body` = code), `reject` (`ref`), `undo` (`ref`, creates a new proposal).
- The reply for a proposal shows: reason, table, row count, before and after (changed columns only), the SQL, the undo, and `To apply: Action approve, Reference ACE-…, Details <code>`.

- [ ] Failing tests: propose then approve applies once; approve twice; wrong or old code; approve by a non-owner; reply after a proposal replaces it and the code; restart while `applying` gives `needs_check` and no rerun; drift message reaches the owner.
- [ ] Implement; tests pass; commit.

### Task 5: Install and pilot stage 2

**Files:** Modify `deploy/install.sh`, `deploy/RUNBOOK.md`, `tests/test_deploy.py`

- [ ] Installer creates `ace_tech_rw` and writes its login to `/var/lib/ace-tech-support/state/rw-dsn` (owner `aceagent`, mode 600; unreadable by `aceclaude`, checked by the installer).
- [ ] Final review of Part A by one fresh reviewer; one fix pass.
- [ ] With the owner: install, then one real, harmless fix and its undo.

## Part B: code changes

### Task 6: Working copy and guarded editing

**Files:** Create `acetech/release.py` (`snapshot` verb), `tests/test_workspace.py`; Modify `acetech/guard.py`, `acetech/launch.py`

**Interfaces, produces:**
- `release snapshot <ref>`: plain files of live `HEAD` (no `.git`) in `/var/lib/ace-tech-support/work/<ref>/`, writable by `aceclaude`, readable by `aceagent`; records the base commit outside that folder.
- Guard mode `code`: also allows `Edit` and `Write` inside the work folder, refusing the protected paths.
- Request type is chosen by Claude's first answer: status `needs_code` re-runs the same request in `code` mode.

- [ ] Failing tests: no `.git`, no `.env`; writes outside the folder or to protected paths refused; symlink creation cannot escape.
- [ ] Implement; tests pass; commit.

### Task 7: Collect and check the change

**Files:** Create `acetech/diff.py`, `tests/test_diff.py`

**Interfaces, produces:** `collect(repo_dir, base: str, work_dir) -> Change(files: list[FileChange], patch: str, migrations: list[str])` or raise `Refused`. At most 40 files and 3,000 changed lines. Deletions listed separately.

- [ ] Failing tests: protected path in any letter case; symlink; `..`; binary file; destructive migration words; too large; no change at all.
- [ ] Implement; tests pass; commit.

### Task 8: Sandbox build

**Files:** Create `deploy/Dockerfile.build`, `release.py` (`build` verb), `tests/test_build.py`

**Interfaces, produces:** `release build <ref>` → `{"ok": bool, "log_tail": str}`. Image holds `node_modules` from the live lockfiles (rebuilt only when they change). Run with `--network none`, non-root, `--memory 4g --cpus 2`, 15-minute limit, source mounted read-only and copied inside. Runs `prisma generate`, backend build, frontend build.

- [ ] Failing tests with a small fake project: pass, failing build, no network inside, cannot write the source.
- [ ] Implement; tests pass; commit.

### Task 9: Release helper

**Files:** Modify `acetech/release.py`; Create `tests/test_release.py`

**Interfaces, produces:** root-owned verbs, each taking only a validated `ACE-nnnn`:
- `commit <ref>`: branch `agent/<ref>` in the helper's own repository from the recorded base.
- `dev <ref>`: refuse unless DEV is clean; remember its branch; check out the commit; migrate if needed; build; restart `proman-backend`, `proman-frontend`; health check.
- `restore <ref>`: DEV back to its remembered branch, build, restart.
- `push <ref>`: push `agent/<ref>` with the agent's key.
- `live <ref>`: refuse unless live `HEAD` equals the base and is clean and `push` succeeded; `pg_dump` the live database (kept 14 days); keep copies of `backend/dist` and `frontend/.next`; fast-forward; migrate under Doppler; build under Doppler; restart; health check (`/api/v1/auth/me` returns 401 and `/login` returns 200). Any failure restores code and build copies and restarts.

- [ ] Failing tests with temporary repositories and stand-in `pm2`, `npm`, `doppler`, `pg_dump`, `curl`: each refusal; success order; build failure restores; health failure restores; interrupted run reports `needs_check`; arguments other than a reference refused.
- [ ] Implement; tests pass; commit.

### Task 10: Code approvals, install and pilot

**Files:** Modify `acetech/service.py`, `deploy/install.sh`, `deploy/register.json`, `deploy/RUNBOOK.md`, `guide/portal-guide.md`

**Interfaces:** Statuses `awaiting_dev_approval`, `on_dev`, `done`; `approve` uses the code shown for the current stage (the live code differs from the DEV code); action `restore`.

- [ ] Failing tests: two approvals in order; second code refused at the first stage; revision after DEV returns to the first stage; build failure offers no approval.
- [ ] Implement; sudo rule allows `aceagent` to run only the release helper's verbs; tests pass; commit.
- [ ] Final review of Part B by one fresh reviewer; one fix pass.
- [ ] With the owner: install; pilot "ASM Close button: ASM of the ticket's region, any stage, reason recorded, customer survey sent"; DEV check; live only after GitHub write access works.
