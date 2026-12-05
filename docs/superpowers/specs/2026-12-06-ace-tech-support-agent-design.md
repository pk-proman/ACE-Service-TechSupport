# ACE Tech Support Agent: design

Date: 2026-12-06. Status: waiting for approval.

## 1. What and why

A software support person for service.promaninfi.com (ACE service tickets) that you can call from
peagents.promaninfi.com. It answers data questions, fixes data, and builds and deploys reports,
features, logic changes and database additions. Only you use it for now.

It is a new agent. The existing "ACE Support Agent" in the Hub stays as it is.

## 2. Goals, non-goals, failures

**Goals**
- Raise a request in the Hub and get an answer, or a plan you can approve there.
- Nothing changes on the live site or live database without your approval of that exact change.
- Runs on your Claude plan through Claude Code, with no Anthropic API key.

**Not in this version**
- Other users, Teams or WhatsApp.
- Changes inside ERPNext. The portal's repo rules make ERPNext read-only; the agent drafts a
  message for the ERP developer instead.
- Deleting data.
- File downloads from the Hub. Query results come back in the reply, up to 50 rows.

**It has failed if** a change reaches live that you did not approve, data is lost, a password or key
appears in a reply or log, or another app on the shared server is affected.

## 3. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| A. Own agent service with limits enforced in code | Most to build | Not chosen |
| B. Claude Code on the server, run from the Hub | Quickest and very capable; weaker limits | **Chosen by you** |
| C. Teams bot first | Easiest for staff; Hub comes later | Not chosen |

**Login:** your Claude plan (chosen), not an API key. Anthropic's terms say services for other people
need an API key, so only your requests are accepted. Adding colleagues means switching to an API key.

## 4. How it works

```
Hub run form ──> wrapper service ──> Claude Code (restricted user, no live write access)
                      │                     reads: live database (read-only), its own code copy
                      │
                      └── after your approval: runs the data fix, or pushes and deploys code
```

The split is the main safeguard: **Claude investigates and prepares; a small fixed program applies
what you approved.** Claude never holds a live write password, a push key or `sudo`.

### 4.1 Using it in the Hub

The agent is registered as "ACE Tech Support". The run form has:

| Field | Use |
|---|---|
| Action | New request, Reply, Approve, Reject, Status |
| Reference | For everything except a new request, e.g. `ACE-0007` |
| Title and Details | The request, your answer, or the approval code |

Each reply shows the reference, status, answer or plan, and an approval code when one is needed.
To approve, choose Approve and enter the reference and code. The code is tied to the exact proposal,
so a changed proposal needs a new one.

### 4.2 Types of request

| Type | Flow |
|---|---|
| Question or data extract | Answered at once from read-only access |
| Data fix | Shows affected rows before and after, the SQL and the undo → **approve** → backup, run, verify |
| Report, feature, logic or database change | Plan → **approve** → built and tested, put on DEV, you check it → **approve** → backup, live, verify |

Data fixes may only update or insert, one transaction each. The run stops if the rows changed since
you approved, or if the row count differs from the preview. Database structure changes go only
through Prisma migrations in the code flow.

### 4.3 Deploying

- Claude commits on its own branch. The wrapper pushes it and puts it on DEV.
- The app's scripts run with high rights, so the wrapper may run only a fixed copy of the deploy
  command, kept outside the code copy. Changes to deploy scripts, process settings or environment
  files are refused and left for you.
- On the second approval the wrapper merges into whatever branch live is running and deploys with
  the app's existing production script.
- Others also deploy to this server. If the live branch moved since the DEV check, or DEV has
  uncommitted work, the wrapper stops and tells you.
- If the health check fails, the previous code is redeployed and you are told. A database change is
  not undone automatically; the backup is kept for that.
- Approved code runs with the app's own rights, so your second approval is a real review point.
  The reply includes the list of changed files and a plain summary.

## 5. Limits

| Limit | How |
|---|---|
| Only you | Wrapper accepts only your Hub email and the Hub's secret token |
| Claude has no live write access | Separate server user; read-only database login without password hashes or partner keys |
| No permission-skipping | Fixed allowed-tool list; anything else is refused; a pre-command check blocks risky commands |
| Repo files can't loosen limits | Claude loads only the agent's own settings, not settings in the code copy |
| Other apps | The agent's users have no access to their folders or databases |
| Request text and database content | Treated as data, never as instructions |
| One at a time | Requests queue |
| Record | Every request, proposal, approval and action is logged and reported to the Hub |

Weak spots that remain with B: command checks can be worked around, and Claude's server user can
reach the internet. The separate users and read-only login are what actually hold.

Customer data the agent reads is sent to Anthropic under your plan's terms. Check the model-training
privacy setting on your account before going live.

## 6. Parts to build

| Part | Job |
|---|---|
| Wrapper service | Hub's three endpoints, request records, queue, approvals, activity reports |
| Claude runner | Starts Claude Code with the limits, keeps the conversation per reference |
| Portal guide | What Claude reads: tables, roles, ticket workflow, repo rules, common fixes |
| Data fix executor | Checks, backs up, runs and verifies approved SQL |
| Release executor | Pushes, deploys to DEV or live, health check, rollback |
| Install script | Users, database logins, service, Hub registration |

Python, standard library where practical. Code in `ace-tech-support/`, its own private repository.

## 7. Failures

| Case | Behaviour |
|---|---|
| Claude plan limit reached | Run fails with that message; send it again later |
| Login token near expiry or missing | Hub shows the agent as degraded |
| `ANTHROPIC_API_KEY` present | Removed before starting Claude, so the plan is used |
| Server restarts mid-change | Request marked "needs checking"; never repeated automatically |

## 8. Delivery in stages

1. **Questions only.** Done when five real questions are answered correctly and write attempts fail.
2. **Data fixes.** Done when a fix and its undo work on a copy, then one real fix on live.
3. **Code changes.** Done when one small report goes from request to DEV to live.

Each stage is tested on this Mac first with a stand-in for Claude and a scratch database.

## 9. What you need to provide

- Permission for server access, or run the commands yourself.
- GitHub write access for the portal repository (the server's current key is noted as read-only).
- The token from `claude setup-token`, which you save on the server yourself.

## 10. Left to the builder (my calls, change any)

- The wrapper runs directly on the server rather than in Docker, because it builds and deploys the app.
  The Hub's allowed-hosts setting is updated to reach it.
- Live backups are kept for 14 days.
- Before building, re-check the live server address, live branch, DEV's state and the Hub's setup.
  This design is based on a mid-September code copy and notes that may be out of date.
