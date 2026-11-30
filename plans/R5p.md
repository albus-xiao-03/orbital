# R5p Implementation Plan — quota-management skills for Codex CLI and Claude Code

> **Status:** Revision 1, for your review. Nothing is implemented. Implementation starts after you approve this plan, the recommendations in §5.4 and the requests in §3.2. Phase F, your feasibility runs in Appendix A.2, can start as soon as you approve it and can run in parallel with Phases 1–2.
> **Implements:** `specs/R5p.md` (R5p-01 … R5p-09, acceptance R5p-A1 … R5p-A9, release criterion) · **Builds on:** no ORBITAL code. R5p is independent of R1a–R4 and runs with the bridge stopped · **Governed by:** `CONSTRICTION.md`, which overrides this plan, every decision in it and every permission recorded in it.
> **Branch:** `feature/dynamic-workload` at `0bca944`, which is `origin/dev/advance` plus the R5p spec. For R5p only, the spec's `feature/dynamic-load` reads as this branch (your decision O-1, 2026-11-30).
> **Inputs:**
> - `specs/R5p.md`.
> - The environment record, `.tmp/r5p/setup-20261130/environment.md`.
> - Provider documentation, help texts and the offline app-server schema, collected on 2026-11-30 under `.tmp/r5p/plan-20261130/` and `.tmp/r5p/setup-20261130/reference/` (§2.3).
>
> **Labels:**
> - **Operator decision**: settled by you. O-n dates from 2026-11-30; OD-n comes from earlier plans.
> - **Recommendation**: my technical proposal, awaiting your approval.
> - **Assumption**: not yet established. The evidence that will settle it is named.
> - **Request**: a permission request, not granted.
> - **Granted permission**: a permission you gave earlier, with its date.
> - **F-…**: a Phase F feasibility run that you perform.
> - **L-…**: a Stage L live acceptance run that you perform.
>
> **Words used:**
> - *Skill*: one installed `quota-management` package for one CLI. It holds instructions, hooks, the `qm` command and a private copy of the runtime.
> - *Runtime*: the Python package `orbital_core.quota`.
> - *Runtime store*: the skill's private state directory in the sandbox that owns the session.
> - *Task*: your objective as the skill records it.
> - *Checkpoint*: a numbered, atomically saved record of a task's state.
> - *Wake*: one persisted, cancellable intent to continue one checkpoint once.
> - *Wake owner*: the single mechanism allowed to deliver that continuation.
> - *Helper*: the one-shot process `qm wake run`.
> - *Writer*: the process that currently owns a session's turns.
> - *Window*: a provider quota window. *Band*: the policy level that a window's usage selects.
> - *Operator*: you.

## Contents

1. [Summary](#1-summary)
2. [Starting point](#2-starting-point)
3. [Compliance with `CONSTRICTION.md` and verification permissions](#3-compliance-with-constrictionmd-and-verification-permissions)
4. [Requirements traceability](#4-requirements-traceability)
5. [Architecture and decisions](#5-architecture-and-decisions)
6. [Quota evidence](#6-quota-evidence)
7. [Workload policy](#7-workload-policy)
8. [Checkpoints](#8-checkpoints)
9. [Wakes, revalidation and continuation](#9-wakes-revalidation-and-continuation)
10. [Operator control](#10-operator-control)
11. [The two skills](#11-the-two-skills)
12. [Package layout](#12-package-layout)
13. [Implementation phases and commit plan](#13-implementation-phases-and-commit-plan)
14. [Verification plan](#14-verification-plan)
15. [Risks and assumptions](#15-risks-and-assumptions)
16. [Out of scope](#16-out-of-scope)
17. [Definition of done](#17-definition-of-done)
18. [Forward compatibility with R1a–R4](#18-forward-compatibility-with-r1ar4)
19. [Revision history](#19-revision-history)
- [Appendix A. Your verification procedures](#appendix-a-your-verification-procedures)

---

## 1. Summary

With R5p, you can give Codex or Claude Code an ordinary development task and walk away across a quota reset. The agent spends its allowance on the work and keeps a checkpoint it can continue from. It pauses before a window runs out, then continues the same conversation once capacity returns.

- **Two skills, one runtime.** `quota-management` for Codex CLI and `quota-management` for Claude Code are rendered from one standard-library Python package, `orbital_core.quota`. Each installed copy carries a private copy of the runtime, a revision and a manifest, so it works alone in its own sandbox, with the other agent offline and the bridge stopped.
- **Automatic activation.** Hooks inject the policy and the current band at session start and on every prompt, so an ordinary prompt activates it without any mention of quota.
  - Codex gets a user-scope skill and user hooks, enabled per project.
  - Claude Code gets a plugin installed at local scope for the project, plus a status-line wrapper that runs your existing status line with the same input.
  - Your hooks, status line, project instructions and telemetry are left as they are. Disabling disarms every pending wake.
- **Evidence.** Every reading records provider, scope, window, unit, amount, time, reset and freshness. Account quota and context occupancy are kept apart.
  - Codex reads `account/rateLimits/read`, an account read that starts no model turn, per limit bucket and window.
  - Claude Code uses three sources: the status-line `rate_limits` captured by the wrapper; the structured `/usage` report from a `claude -p "/usage"` probe, if Phase F shows that the probe starts no model request; and its error and notification hooks.
- **Policy.**
  - Bands sit at 60 / 80 / 90 % used, applied per window. The most restrictive window wins.
  - Step admission counts in-flight work plus the step's estimated cost. An early pause needs a fresh reading and a grounded cost estimate; without them the agent shortens the step instead. The 90 % reserve is counted once.
  - Hooks gate subagent launches. A Stop hook keeps the agent working while useful work fits, so it never stops at a status message.
- **Checkpoints and wakes.**
  - Checkpoints are saved atomically to the private store. Git is never touched.
  - A pause arms one wake per checkpoint revision. Its owner is one of three: a gated session cron (Claude, session open); the one-shot helper (Codex always; Claude after exit or in `-p`); or a detected native wait (Claude's usage-limit wait).
  - Waiting costs no model turn. Rechecks are non-billable and back off.
- **Exact continuation, at most once.**
  - At wake, fresh evidence must clear every window that blocked. Task, session, worktree, owner, permissions and deadline are revalidated.
  - One continuation goes to the bound session: through its live writer, or by resuming the saved ID once the old writer is quiescent.
  - A write-ahead record, a marker and a dedupe check in the receiving hook mean a possibly delivered turn is never replayed. When delivery is uncertain, the wake holds and shows what to reconcile.
- **You stay in control.**
  - Status shows the limiting window, the load, the pause reason, the last reading and the expected wake with its time zone.
  - You can pause, cancel, resume, take over or stop. A new prompt supersedes an old checkpoint.
  - A pause never buys capacity, redeems resets, switches model or account, creates a session or extends a deadline.
- **Verification.**
  - I build and test everything with fake CLIs and a test clock, on Python 3.14, 3.11 and 3.12.
  - All live verification is yours (O-2). Phase F (10 short probes) settles the provider facts the adapters depend on. Stage L (13 cases, plus 2 optional) covers R5p-A8 and the release criterion.
  - Appendix A gives the exact commands and a fill-in record for each case.

---

## 2. Starting point

### 2.1 Project state on 2026-11-30

- **Branch.** `feature/dynamic-workload` at `0bca944`, clean.
- **Earlier requirements.** R1 is implemented in `orbital_core.bridges` (46 modules, standard library only). R1a–R4 have revision-2 plans and no code here.
- **Environment** (`.tmp/r5p/setup-20261130/environment.md`):
  - `.venv` with Python 3.14.10, ruff 0.17.6, mypy 2.4.1 and pytest 9.2.0; uv Python 3.11.18 and 3.12.16.
  - Node 24.22.3; Codex CLI 0.172.0, logged out; Claude Code 2.1.332.
- **Sandbox facts.**
  - `~/.claude/skills` is a read-only mount of the host's shared skills store.
  - `~/.claude/settings.json` carries the sbx telemetry hooks and status line, which must be preserved.
  - PID 1 is `sh`. There is no cron, systemd or inotify. `setsid`, `flock` and `timeout` are available.

### 2.2 What R5p uses from earlier work

| Item | Used for |
|---|---|
| R1a OD-4 (2026-11-29): after a reset, refresh quota only from a documented non-billable source, otherwise show the last reading as stale, and never start a paid turn to refresh | This is the "operator's existing decision" that R5p-09 cites (§6.4, §9.4). The decision register itself stays unread (O-4 deferred). Nothing here depends on it beyond the spec's text and OD-4. |
| R1a §3.3, the definition of a live run | Counting under P1 (§3.2) |
| R2 §8.1, install identity (revision, manifest) | Precedent for D2 |
| R3 §8.1, usage rules (consumption, allowance and context kept apart; percentage arithmetic; a missing value is stale, never zero) | The same rules in the reading model (§6.1), so later integration needs no rework (§18) |
| R1a–R4 code | None. R5p imports nothing from `orbital_core.bridges`. |

### 2.3 Facts established while planning

Evidence was gathered on 2026-11-30:
- Documentation in `.tmp/r5p/plan-20261130/docs/` (`claude/`, `codex/`, `openai-plugins/`).
- Codex help texts in `.tmp/r5p/plan-20261130/reference/`, captured with an isolated `CODEX_HOME` under `unshare -rn` (P2).
- The app-server schema from `.tmp/r5p/setup-20261130/reference/`.

| # | Fact | Source | Status |
|---|---|---|---|
| 1 | **Codex `account/rateLimits/read` response.** `rateLimits` is a single-bucket view; `rateLimitsByLimitId` holds every bucket. Each bucket carries `limitId`, `limitName`, `normalModelSlug`, `planType`, `primary` and `secondary` windows (`usedPercent`, `windowDurationMins`, `resetsAt` in epoch s), `rateLimitReachedType` and spend-control fields. The response also carries `ordinaryUsageAllowed`, where "null means unavailable; clients must not infer recovery from percentages or reset times". Background polls can set `excludeResetCreditDetails`. | Schema `GetAccountRateLimitsResponse`; `codex/app-server.md` §6 | Documented. Values for your sign-in: F-X1 |
| 2 | `account/rateLimits/updated` is a sparse rolling update, to be merged into the latest read | Schema | Documented |
| 3 | **Never to be used.** The methods `account/rateLimitResetCredit/consume` and `account/sendAddCreditsNudgeEmail`, and the request flag `supportsLunaReserve` (an automatic fallback once ordinary usage is blocked) | Schema; `app-server.md` §8–9 | Documented; enforced by SA-5 |
| 4 | **Turn error classes.** Turn errors carry `codexErrorInfo`, including `usageLimitExceeded`, `rateLimitExceeded`, `unauthorized`, `httpConnectionFailed`, `responseStreamConnectionFailed`, `responseStreamDisconnected`, `serverOverloaded`, spend-limit values and `sandboxError` | Schema `TurnError`; `app-server.md` Errors | Documented |
| 5 | **Thread interfaces.**<br>• `thread/read` returns a status of `notLoaded`, `idle`, `systemError`, or `active` with flags.<br>• `thread/loaded/list`, `thread/turns/list`, `thread/items/list` and `thread/resume` are available.<br>• `turn/start` takes `clientUserMessageId`, and user-message items carry `clientId`. | Schema; `app-server.md` Threads and Turns | Documented. That `clientId` echoes `clientUserMessageId`: F-X4 |
| 6 | **Persisted thread goals.** Goals (`thread/goal/*`, `/goal`) have the statuses `active`, `paused`, `blocked`, `usageLimited`, `budgetLimited` and `complete`. `features.goals` means "persisted goals and automatic continuation" and is on by default. | Schema; docs; configuration reference | Documented. Behaviour after a usage limit is unknown (D15) |
| 7 | **CLI commands.**<br>• `codex exec resume <SESSION_ID> [PROMPT\|-]` reuses the session's directory, roots and sandbox. `--last` selects by recency.<br>• `codex queue --thread … --resume` reports success even when the resume fails.<br>• `codex app-server daemon` exists, and `codex app-server proxy` connects stdio to the running daemon's socket. The TUI has `--no-daemon`. | Help texts; `codex/noninteractive.md`; `cli_slash-commands.md` | Documented. Whether your TUI runs on the daemon: F-X3 |
| 8 | **Codex hooks.**<br>• `SessionStart`.<br>• `UserPromptSubmit`: adds context, can block.<br>• `PreToolUse`: can deny; `spawn_agent` matches `Agent`.<br>• `PostToolUse`: adds context; can run `async`.<br>• `SubagentStart` and `SubagentStop`.<br>• `Stop`: `decision: block` creates a continuation prompt; `continue: false` takes precedence.<br>• `Interrupt`.<br>• `PreModelRequest` and `PostModelRequest`: status, error, `token_usage`.<br>• `SessionEnd`.<br>Hook files load from `/etc/codex`, `$CODEX_HOME/hooks.json`, a trusted project's `.codex/hooks.json`, and plugins. Non-managed hooks must be trusted by hash (`/hooks`). `hooks/list` reports `trustStatus`. | `codex/hooks.md`; schema `HooksListResponse` | Documented. That hooks have network access outside the tool sandbox: F-X2 |
| 9 | **Codex skills** load from `$CWD/.agents/skills` up to the repository root, `$HOME/.agents/skills` and `/etc/codex/skills`. Implicit invocation goes by description. `[[skills.config]] path = … enabled = false` disables one skill. | `codex/skills.md` | Documented |
| 10 | Codex CLI has no local scheduler. Scheduled tasks exist only in ChatGPT web and desktop. | `codex/automations.md` | Documented |
| 11 | **Claude status line.**<br>• `rate_limits.five_hour` and `seven_day` each carry `used_percentage` (0–100) and `resets_at` (epoch s); `spend_limit` appears behind a gateway.<br>• `rate_limits` appears only for Pro, Max and Ultra subscribers or behind a gateway, and only after the first API response.<br>• Each window may be absent, and a window is dropped once its `resets_at` passes.<br>• The status line runs locally, consumes no tokens, and reruns on events or on `refreshInterval`. | `claude/statusline.md` | Documented. Presence for your university sign-in: F-C1 |
| 12 | **Claude `/usage`.**<br>• Shows plan bars on Pro, Max, Ultra, Team and Enterprise.<br>• When its request fails, it shows the last bars loaded within 60 min with a "Showing last-known usage" note, or "rate limited until …" when throttled.<br>• Team and Enterprise seats have a rolling five-hour window and a weekly window. | `claude/costs.md` | Documented |
| 13 | **`/usage` in print/SDK mode.**<br>• The result arrives as an assistant message carrying `usage_report` (experimental).<br>• Its `rate_limits.limits[]` rows carry `kind` (`session`, `weekly_all`, `weekly_scoped` …), `group`, `percent`, `resets_at`, `scope.model`, `severity` and `is_active`.<br>• The report is `null` when Claude Code could not get the plan's usage. | `claude/agent-sdk_typescript.md`, `SDKUsageReport` | Documented. That the probe starts no model request, its values for your sign-in, and how a cached value is marked: F-C2 |
| 14 | Stream-json output carries `rate_limit_event` (`status` allowed / allowed_warning / rejected, `resetsAt`, `utilization`) and `system/api_retry` with an `error` category | SDK reference; `claude/headless.md` | Documented |
| 15 | **Claude hooks.**<br>• `SessionStart`: adds context.<br>• `UserPromptSubmit`: adds context, can block. It also fires on scheduled-task fires, background subagent reports and cross-session messages. A blocked prompt never reaches Claude.<br>• `PreToolUse`; `SubagentStart` and `SubagentStop`.<br>• `Stop`: `decision: block`; inputs `background_tasks` and `session_crons`; an 8-continuation cap.<br>• `StopFailure`: `error` such as `rate_limit`, `authentication_failed`, `billing_error`.<br>• `Notification`: `quota_auto_resume_fired`, `_stale`, `_disabled`.<br>• `SessionEnd`.<br>`continue: false` stops Claude entirely. Plugin hooks run while the plugin is enabled; skill-frontmatter hooks only after the skill is invoked. | `claude/hooks.md` | Documented. Firing in your interactive and `-p` sessions: L-C1 |
| 16 | **Claude's native usage-limit wait.**<br>• Only in interactive sessions with a claude.ai subscription; not in background sessions or `-p`.<br>• Ends on exit, on a new prompt, on a change of hands, or when its continuation is blocked. It is not restarted after a resume.<br>• Stops after three automatic continuations, and does not start for a reset more than 24 h away.<br>• Cancelling it with Esc fires no notification. | `claude/interactive-mode.md`; `hooks.md` | Documented |
| 17 | **Claude session-scoped scheduling** (`CronCreate`, `CronList`, `CronDelete`).<br>• Fires only while the session runs and is idle.<br>• Restored on `--resume`, except one-shot tasks already past due.<br>• Recurring tasks run up to half their interval late.<br>• Disabled by `CLAUDE_CODE_DISABLE_CRON`. | `claude/scheduled-tasks.md` | Documented. That a blocked fire costs nothing: F-C3 |
| 18 | **Claude plugins.**<br>• Install from local marketplaces, at user, project or local scope. Local scope writes `.claude/settings.local.json`, which Claude Code keeps out of Git when it writes the file.<br>• `bin/` is on the Bash tool's PATH; `${CLAUDE_PLUGIN_ROOT}` is available.<br>• A plugin cannot set a status line.<br>• Adding a marketplace is recorded in user settings. | `claude/plugins-reference.md`; `discover-plugins.md`; `settings.md` | Documented |
| 19 | **Claude resume.**<br>• `--resume <session-id>` is exact; `-c` selects by recency.<br>• A `--bg` resume may start a copy, and moves sessions into `.claude/worktrees/`.<br>• `-p --resume` starts in a new `-p` run's permission mode. | `claude/sessions.md`; `agent-view.md`; `cli-reference.md` | Documented. Behaviour while the original process is still open: F-C4 |
| 20 | **Running-session files.** `~/.claude/sessions/` holds one file per running session, "used to detect concurrent sessions and crashes". Here it holds `<pid>.json` (`pid`, `sessionId`, `cwd`, `kind`, `status`, `procStart`, `version`) and a private `.key` file, which the runtime never reads. | `claude/claude-directory.md`; local observation | Purpose documented, format not: F-C4. Read-only, fail closed (K5) |
| 21 | Claude's per-session inbox socket accepts posts from the session's own child processes, but the message wire format is not documented | `claude/cross-session-messaging.md` | Not used (D16) |

---

## 3. Compliance with `CONSTRICTION.md` and verification permissions

### 3.1 How the plan complies

| Rule | How |
|---|---|
| Layout | Python only, in a new component `orbital_core/quota/` beside `bridges/`. Skill templates are its package data. There is no wrapper directory, and no repository-root `.claude/` or `.agents/` directory, so neither skill loads into this repository's own sessions. Test installs go only into fixture homes under `.tmp/r5p/`. |
| Git | I use `git add` and `git commit`, plus read-only `status`, `log`, `diff`, `show` and `rev-parse`. I never run `config`, `push`, `branch`, `checkout`, `switch` or another operation to the same effect, and I never touch another branch. `reset` only with your permission. In your projects the runtime runs only read-only Git commands (`rev-parse`, `status --porcelain=v2`, `diff --stat`). It never commits, stashes or checks out. |
| Commits | One file and one whole-file operation per commit (`add:`, `change:`, `remove:`). Code and documents go in separate commits. Skill templates are deliverable behaviour, so they are committed as implementation. |
| Structure | One responsibility per module; shared helpers in each component's `utils.py`; each provider adapter in its own subpackage. The hook producers (the CLIs) and consumers (our handlers) follow each CLI's documented schema, and contract tests check that they match. |
| Tests | The temporary harness lives under `.tmp/r5p/harness/` and is never committed or deleted. A permanent harness is built only on request, as separate work. Verification is reported per component: Python only. R5p has no Swift and no host–monitor path. |
| Temporary files | Only under `.tmp/r5p/`, and never removed (see §3.3). The runtime store and the skills' logs in your sandboxes are program state, not temporary files of mine. |
| Conflicts | If a step would need a prohibited operation, I stop and report. |

### 3.2 Verification permissions

| # | Subject | Status | Content |
|---|---|---|---|
| P1 | Live Claude runs | Standing rule. **For R5p: no grant, and none requested** (O-2) | I start no `claude` process that can send a prompt. `--version` and `--help` are not runs (R1a §3.3). All live Claude verification is yours: F-C1 … F-C4 and L-C1 … L-C8. |
| P2 | Codex CLI | **Granted** 2026-11-28, offline only; extended to R5p (O-3) | Installed files, `--help`, `app-server generate-json-schema`. Always with an isolated `CODEX_HOME` under `.tmp/r5p/` and `unshare -rn`. |
| P3 | Live Codex verification | Standing rule. **Yours** (O-2) | F-X1 … F-X6 and L-X1 … L-X7 |
| P4 | Host-level operations | Standing rule. Yours | `sbx` and `docker`, stopping a sandbox for R5p-A6, installing into your sandboxes |
| — | Credentials | Standing rule | Never read, printed or copied, by me or by the runtime. The runtime never opens `~/.claude/.credentials.json`, `$CODEX_HOME/auth.json` or a session `.key` file; the CLIs authenticate themselves. Logs redact token-like values. |
| — | Paid turns to refresh quota | OD-4 | Never: not by me, not by the runtime, not by any procedure in Appendix A |
| RQ-1 | `claude plugin validate <rendered bundle>` | **Request: not granted** | A local manifest check in Phases 1 and 8. It sends no prompt and is not a run under R1a §3.3, but it executes the Claude CLI in this sandbox, so I ask. If you decline, my structural checks and your L-C1 cover it. |
| RQ-2 | Logged-out Codex app-server probe | **Request: not granted** (extends P2) | `env -i PATH=… HOME=<scratch> CODEX_HOME=<scratch> unshare -rn codex app-server --listen stdio://`, then:<br>• `initialize`.<br>• `skills/list` and `hooks/list` for fixture installs (scope, `trustStatus`).<br>• `account/rateLimits/read`, expecting an authentication error, to test failure classification.<br>• `config/read`.<br>• `codex app-server --print-startup-config` on the fixture configuration.<br>No login, no account, no network route; scratch homes under `.tmp/r5p/`. Phases 1, 3 and 8 only. If you decline, fixtures plus your F-X2 and L-X1 cover it. |

### 3.3 My conduct while planning

- I read `CONSTRICTION.md` and the previous session's memory first. I used no Git command beyond `status`, `log` and `rev-parse`.
- **One slip.** In `.tmp/r5p/plan-20261130/docs/codex/` I deleted three temporary files of mine with `rm -f`: `probe_skills.out`, `probe_app-server.out` and `probe_noninteractive.out`, which were HTML copies of public documentation pages. This broke "Claude MUST NOT remove temporary files". I re-downloaded the same pages to the same paths straight away, so the files exist again. No other file was removed.
- I fetched provider documentation from `code.claude.com` and `developers.openai.com` and sent no personal data. Codex help texts were captured offline under P2. I made no live provider call.

---

## 4. Requirements traceability

### 4.1 Requirements

| Req | Short form | Design element | Verified by |
|---|---|---|---|
| R5p-01 | Install, enable, disable and remove for each CLI. Activate on ordinary prompts and on continuations. Make the loaded revision and effective settings inspectable. Preserve hooks, status lines, instructions and telemetry. Disabling disarms wakes. | §11; activation hooks (D4); `qm inspect`; a config editor with backups and exact restore; disable cancels wakes and stops helpers | UT-INST, UT-HOOK-C/X, IT-ACT-C/X, E2E-A1-C/X, DOC-5, L-C1, L-C7, L-X1, L-X5 |
| R5p-02 | Measure at task entry, before expensive work or launches, at bounded checkpoints and after a reset, from the freshest documented source. Record every reading field. Evaluate every governing window; the most restrictive wins. Use local counts only for estimates. Exact remaining tokens only with an allowance in matching units. | §6; measurement points (§6.5); reading model; applicability rules | UT-READ, UT-CODEX-RL, UT-CLAUDE-SL, UT-CLAUDE-USAGE, IT-MEAS-C/X, F-X1, F-C1, F-C2, L-X1, L-C1 |
| R5p-03 | Tell unused windows from unknown ones. Timestamp stale values; refresh only by bounded non-billable means. Allow the first turn. Take bounded steps while readings are incomplete, and defer costly launches. Treat some evidence as insufficient. Classify failures. After an enforced limit, recover from the last durable checkpoint and mark later work unverified. | §6.4 gap rules; failure classes; §8.3 | UT-GAP, UT-FAIL, E2E-A4-C/X, E2E-A6-C/X |
| R5p-04 | Use quota for useful work without reminders, keeping depth, quality and verification. Apply the bands. Pause early only with a fresh reading, a grounded cost, in-flight work and the smallest step all accounted for; otherwise shorten the step. Record each pause. Count the reserve once. Reassess on new evidence. Keep other pause reasons distinct. | §7.1–7.2; Stop enforcement (§7.4) | UT-POL, UT-EST, UT-ADMIT, E2E-A2-C/X, E2E-A9-C/X, L-X2, L-C2 |
| R5p-05 | Attribute children to their parent, without double counting. Count the remaining cost of admitted work. Reassess when a child completes or a window recovers. Bound collection time. Record each child's outcome. Report a pending pause. Reconcile unresolved children before overlapping work. | §7.3 child ledger | UT-CHILD, E2E-A3-C/X |
| R5p-06 | Checkpoint incrementally at safe boundaries, with the required fields. Save atomically, privately, in the sandbox and outside version control. Preserve uncommitted work; never commit to pause. | §8 | UT-CKPT, IT-CKPT-CRASH, E2E-A5-C/X |
| R5p-07 | Arm one cancellable wake per checkpoint before yielding. It must survive the end of the turn and, where detached recovery is claimed, the CLI exiting. Waiting consumes no model turn. Use the provider's reset time; recheck only by bounded, non-billable means with backoff. Show the next check or the hold reason. Detect a native wait and honour its cancellation. | §9.1–9.2; §9.6 | UT-WAKE, IT-HELPER, E2E-A4, E2E-A6, F-C3, L-X3, L-C3 |
| R5p-08 | Require fresh evidence for every window that blocked. Revalidate task, session, worktree, owner, permissions and deadline. Deliver one continuation through the live writer, or resume the exact session after quiescence. Restore and reconcile, then reapply the policy. Never select by recency, never replay. Hold when delivery is uncertain. | §9.3–9.5 | UT-DISPATCH, IT-RESUME-C/X, E2E-A5, E2E-A6, E2E-A7, F-X4, F-X5, F-C4, L-X4, L-C4, L-C5, L-C6 |
| R5p-09 | Expose the limiting window, load, reason, last reading, expected wake with zone, and whether continuation is armed. Allow pause, cancel, resume and takeover. Apply the invalidators; a new prompt wins. Keep permissions, account, billing and sandbox unchanged; grant no new authority. Reconcile once after a sandbox stop. Mark manual-only configurations. | §10 | UT-CTRL, E2E-A6, E2E-A7, L-X3, L-C3 |

### 4.2 Acceptance

| Acceptance | Deterministic fixture evidence, for each skill independently | Your live evidence |
|---|---|---|
| A1 Activation | E2E-A1-C, E2E-A1-X | L-X1, L-X5, L-C1, L-C7 |
| A2 Dynamic load | E2E-A2-C, E2E-A2-X | L-X2, L-C2 (reduced band) |
| A3 Four active subagents | E2E-A3-C, E2E-A3-X | — |
| A4 Multiple windows and missing data | E2E-A4-C, E2E-A4-X | — |
| A5 Same-session recovery | E2E-A5-C, E2E-A5-X | L-X4, L-C5, L-C6 |
| A6 Race and interruption | E2E-A6-C, E2E-A6-X. A stopped sandbox is simulated by owner loss and a new boot id; a native wait is simulated. | Optional L-X7 and L-C8 (stopped sandbox, using your P4) |
| A7 Operator precedence | E2E-A7-C, E2E-A7-X | — |
| A8 Real environments | — | Every L case records CLI version, sign-in, invocation mode, fields, freshness, wake owner and resume behaviour |
| A9 Premature pause | E2E-A9-C, E2E-A9-X | — (live costs cannot be made exact) |
| Release criterion | Phase 10: the deterministic cases pass for each skill independently | Per provider:<br>• activation: L-X1, L-C1<br>• a real quota observation: L-X1, L-C1<br>• useful work in the reduced band: L-X2, L-C2<br>• a proactive pause: L-X3, L-C3<br>• one exact-session continuation: L-X4; L-C4 or L-C5<br>A manual-only path is reported as partial coverage. |

---

## 5. Architecture and decisions

### 5.1 Operator decisions that apply to R5p

| # | Decision | Effect on R5p |
|---|---|---|
| O-1 (2026-11-30) | For R5p only, the spec's branch name `feature/dynamic-load` reads as `feature/dynamic-workload` | All work happens on this branch |
| O-2 (2026-11-30) | You perform all live verification, for both providers. I deliver elaborated procedures: exact commands, what to observe, and a fill-in record. | Appendix A. I make no live run. |
| O-3 (2026-11-30) | P2, offline Codex use, extends to R5p | Help texts and schema used. RQ-2 asks for slightly more. |
| OD-4 (R1a, 2026-11-29) | After a reset, refresh quota only from a documented non-billable source, otherwise keep a stale reading; never start a paid turn to refresh | §6.4, §9.4, §10 |
| O-4 (deferred) | Entries of the decision register | Not needed. The spec and OD-4 state what R5p relies on. |
| O-5 (deferred) | Swift | Not needed. R5p has no monitor code. |
| Standing rules | P1–P4 and the credentials rule | §3.2 |

### 5.2 Components and topology

```
Codex sandbox (Codex CLI, ChatGPT sign-in)                  Claude sandbox (Claude Code, university sign-in)
  codex TUI / codex exec ── thread T                           claude (interactive) / claude -p ── session S
   ├ skill ~/.agents/skills/quota-management/                   ├ plugin quota-management@orbital-quota, local scope
   │    SKILL.md · references/ · scripts/qm · runtime/           │    skills/quota-management/ · hooks/hooks.json · bin/qm · runtime/
   ├ hooks in $CODEX_HOME/hooks.json (our entries tagged)       ├ statusLine in <project>/.claude/settings.local.json:
   │    SessionStart · UserPromptSubmit · PreToolUse(spawn)      │    qm statusline --chain → your status line, same stdin
   │    PostToolUse(async) · PostModelRequest · Subagent*        ├ hooks: SessionStart · UserPromptSubmit · PreToolUse(Agent)
   │    Stop · Interrupt · SessionEnd                            │    PostToolUse(async) · Subagent* · Stop · StopFailure
   │         │  qm hook codex <event>                            │    Notification(quota_auto_resume_*) · SessionEnd
   │         ▼                                                   │         │  qm hook claude <event>
   │    runtime store ~/.local/state/orbital-quota/v1/           │         ▼
   │      projects/<key>/ settings.json · readings/ · tasks/     │    runtime store, same layout, in this sandbox
   │      wakes/ · journal.jsonl                                 │
   ├ evidence: codex app-server (stdio, or proxy to daemon)     ├ evidence: status-line capture · claude -p "/usage" probe
   │    account/rateLimits/read                                  │    StopFailure · Notification · stream rate_limit_event
   └ wake owner: helper `qm wake run` (one-shot, detached)      └ wake owner: gated session cron (session open),
        recheck: account/rateLimits/read                              helper (after exit, or in -p), native wait (detected)
        deliver: daemon turn/start, or codex exec resume T             recheck: /usage probe
                                                                       deliver: gated cron fire, or claude -p --resume S
```

- Each sandbox has its own runtime store. Nothing crosses sandboxes, and nothing talks to the bridge or the host.
- The runtime opens no network connection itself. Provider data comes only through the provider CLIs.
- **Store access modes.** The model's `qm` commands may run inside a CLI's tool sandbox, where writes outside the workspace can be refused. In that case `qm` writes its request to a private spool in `$TMPDIR` (D21). The next hook applies the request to the store outside the sandbox, synchronously and before the turn continues, and returns the result as context. Hooks, the helper and the installers always write the store directly.

### 5.3 Main sequences

**S1 · An ordinary task (both CLIs)**
1. You start the CLI in an enabled project. The `SessionStart` hook records the loaded revision and the writer, reconciles saved wakes once (R5p-09), and injects the activation context: revision, band, open task and rules, in at most 1,500 characters.
2. You type an ordinary prompt. The `UserPromptSubmit` hook classifies it as an operator prompt, supersedes any armed wake, and opens task T. It refreshes readings: a Codex app-server read; for Claude, the last status-line capture, or the probe when that is stale. Then it injects the band and what is allowed.
3. The agent loads the skill, runs `qm status --session-start` and `qm task begin --objective … --constraint …`, and then works in steps. It runs `qm decide` before expensive steps or launches, and `qm checkpoint` after each step.
4. `PreToolUse` admits or denies subagent launches. `PostToolUse` refreshes readings at a bounded interval. `SubagentStart` and `SubagentStop` keep the child ledger.
5. The agent finishes with `qm task complete`, and the Stop hook lets the turn end. Completion is allowed at any utilization.

**S2 · Proactive pause and continuation (Codex)**
1. `qm decide` returns `suspend` or `early-pause`. The agent runs `qm pause`: checkpoint revision N is saved atomically, and wake W is armed with owner `helper`.
2. The agent reports the pause and its turn ends. The Stop hook verifies W, spawns the helper (detached, one-shot) and records its pid, start time and boot id.
3. The helper sleeps until `resetsAt` + 120 s, which costs no model turns. It then rechecks with `account/rateLimits/read`. Every window that blocked must have a fresh reading that clears it, and the next action's estimate must fit.
4. Revalidation (§9.4): task, session, worktree, owner, permissions, deadline, enablement and children.
5. The helper checks the writer. If the thread is loaded and idle on the daemon, it sends `turn/start` through the daemon with the marker and `clientUserMessageId`. If no process holds the thread, it runs `codex exec resume <T> --json -`.
6. In the target session, the `UserPromptSubmit` hook recognizes the marker. It records the delivery once and blocks any duplicate, then injects the restore context. The agent runs `qm restore`, reconciles intervening edits, re-verifies unverified work and takes the next safe action. The policy applies again.

**S3 · Pause in an open Claude session (attached)**
1. `qm pause` saves the checkpoint and arms wake W with owner `claude-session-cron`. It prints the `CronCreate` arguments: recurring, every 10 minutes on an off-minute, with the marker as the prompt.
2. The agent calls `CronCreate`, then `qm wake bind --cron-id <id>`, and ends its turn. The Stop hook checks that `session_crons` contains the cron. If not, it blocks once with the exact instruction.
3. Each fire runs the `UserPromptSubmit` gate. Before `next_check_at`, the fire is blocked without probing. After it, the hook runs the `/usage` probe. If the evidence is insufficient, the fire is blocked and the message shows the reason and the next check. If the wake is eligible, the hook records the delivery (once), lets the prompt through and injects the restore context. A blocked prompt never reaches the model.
4. The agent runs `qm restore`, deletes the cron with `CronDelete`, and continues.
5. If you exit Claude while W is pending, the `SessionEnd` hook acts. Where detached recovery is supported, it hands W to the helper (S4). Otherwise W becomes `orphaned`, and its status tells you how to continue manually.

**S4 · Detached continuation (Claude, after exit or in `-p`)**
1. The helper rechecks with the `/usage` probe: the eligibility rule of S2.3.
2. It confirms the session is quiescent: no live process for S in the session registry, no process command line naming S, and a transcript unchanged for 30 s.
3. It runs `claude -p --resume S --output-format stream-json --verbose --permission-mode <recorded>` in the recorded directory, with the marker prompt. `system/init` must report S, and the receiving hook records the delivery. The helper then exits.

**S5 · The provider enforces a limit before the next observation**
- **Codex.** The turn fails with `usageLimitExceeded`. The `PostModelRequest` hook sees the failure without needing the model. It records the block and marks work since checkpoint N as unverified (§8.3). It then arms wake W with owner `helper` and spawns the helper; the Stop hook does the same if it runs.
- **Claude, interactive, native wait available.** The `StopFailure` hook reports `rate_limit`, and W gets the owner `claude-native-wait`; nothing of ours is armed. On `quota_auto_resume_fired`, the native continuation passes our `UserPromptSubmit` gate, unless an invalidator applies or a governing window is freshly known to be at or above the threshold. The native wait is the provider's own wake, so our gate does not demand evidence of its own. If the gate blocks it, the helper takes over where detached recovery is supported. If no notification arrives by the reset plus 15 minutes, W is held with a manual action. This honours a cancellation by Esc.
- **Claude, `-p`.** `StopFailure` arms W with owner `helper`.

**S6 · Operator actions.** The following invalidate an armed wake with a recorded reason:
- a new prompt;
- `qm control pause`, `qm wake cancel`, `qm control takeover` or `qm control stop`;
- task completion;
- an expired deadline;
- a change of session selection.

The receiving hook re-checks validity, so a continuation that was already sent is blocked if any of these arrived first.

### 5.4 Decisions

| # | Decision | Status | Options | Recommendation |
|---|---|---|---|---|
| D1 | Packaging and scope for each CLI | Recommendation; Assumption (L-C1, F-X2) | **Claude:**<br>A. A plugin from a local marketplace, at local scope.<br>B. A project `.claude/skills/` folder plus hooks in `.claude/settings.local.json`.<br>C. `--plugin-dir` on every launch.<br>**Codex:**<br>A. A user-scope skill in `~/.agents/skills/` plus `$CODEX_HOME/hooks.json`, enabled per project in the runtime registry. If `~/.agents/skills` is read-only, repository scope instead: `<project>/.agents/skills/` and `.codex/hooks.json`, which needs a trusted project.<br>B. A Codex plugin from a local marketplace, enabled in the trusted project's `.codex/config.toml`. | **Claude A.** The user skills folder can be the read-only host store, as it is here. Plugin hooks cover the whole session, `bin/` puts `qm` on PATH, and local scope writes only the Git-excluded local settings file.<br>**Codex A.** Both skill locations and both hook layers are documented. Nothing is written into the project tree. User hooks load even in untrusted projects. Plugin hooks need re-review after every update, and local plugin installs are documented mainly for the desktop app. |
| D2 | Runtime packaging | Recommendation | A. Each bundle carries a private copy of `orbital_core.quota`.<br>B. Depend on an installed `orbital` package. | **A.** Each skill is self-contained and pinned to its revision. The revision is `<package version>+<12 hex of SHA-256 over the rendered bundle>`, and `MANIFEST.json` lists every file's digest. The launcher runs `python3 -I`, so a module planted in the project cannot shadow the runtime. |
| D3 | Runtime store | Recommendation | A. `${XDG_STATE_HOME:-~/.local/state}/orbital-quota/v1/`, mode 0700, one subdirectory per project, keyed by a digest of the real path.<br>B. `${CLAUDE_PLUGIN_DATA}` (Claude only, deleted on uninstall). | **A.** The same on both CLIs, outside every repository, and kept on removal unless you pass `--purge-state`. |
| D4 | Activation | Recommendation | Hook context (`SessionStart`, `UserPromptSubmit`) plus the skill text. `CLAUDE.md` and `AGENTS.md` are never edited. | As stated |
| D5 | Enforcement points | Recommendation | Hooks enforce the parts that must not depend on the model:<br>• launch gating (`PreToolUse`);<br>• continuing while work fits, or a recorded yield (`Stop`);<br>• `continue: false` at suspension;<br>• the wake gate and dedupe (`UserPromptSubmit`);<br>• the child ledger; failure classes.<br>Step sizing follows the skill text and `qm decide`. | As stated |
| D6 | Claude evidence sources | Recommendation; Assumption (F-C1, F-C2) | Precedence:<br>1. the `/usage` probe when it is fresh;<br>2. the status line, which is response-derived and counts as fresh for 5 min after its response;<br>3. stream `rate_limit_event`, a status only;<br>4. `StopFailure`, block evidence.<br>The probe runs with `--no-session-persistence` in a private empty directory, with the parent session's identity variables removed. Probe hooks can be `skip` (`--settings '{"disableAllHooks":true}'` for the probe process only) or `inherit`. | **`skip`.** A probe is not a session of yours, it sends no prompt, and it should not fire your telemetry hooks. Your configuration is unchanged. |
| D7 | Codex evidence | Recommendation; Assumption (F-X1 … F-X3) | `account/rateLimits/read` with `excludeResetCreditDetails: true`, read through `codex app-server proxy` when the daemon runs, otherwise through a spawned stdio app-server. It is called from hooks and from the helper. `updated` notifications are merged only onto a fresh read. | As stated, with the never-used list of fact 3 |
| D8 | Recovery levels | Recommendation | `manual`, `attached` (the CLI stays open) and `detached` (also after the CLI exits). `recovery = auto` selects the highest level whose prerequisites pass `qm doctor` and Phase F. The level is recorded on each checkpoint and shown in status. You can lower it. | As stated |
| D9 | Wake owner for each configuration | Recommendation | Codex: the helper. Claude in an open session: the gated session cron. Claude after exit or in `-p`: the helper. A native wait: owner of record (§9.2). | As stated |
| D10 | Delivery semantics | Recommendation | At most once:<br>• a write-ahead `dispatching` record;<br>• a marker and a delivery id;<br>• a dedupe check in the receiving hook;<br>• an acknowledgement wait;<br>• no automatic retry once delivery is uncertain, only a hold with reconciliation. | As stated |
| D11 | Defaults | Recommendation | Thresholds (all configurable):<br>• bands at 60 / 80 / 90 % used;<br>• a reading is fresh for 300 s and stale after 900 s.<br>Timing:<br>• reset grace 120 s;<br>• backoff 300 → 600 → 1,200 → 2,400 → 3,600 s;<br>• acknowledgement timeout 120 s;<br>• child collection bound 600 s;<br>• probe interval at least 120 s;<br>• cron every 10 min;<br>• periodic refresh every 300 s.<br>Caps:<br>• concurrent children in the reduced band: 2.<br>• launches while readings are incomplete: 0 until the first refresh; then the reduced cap, if the configuration cannot observe that window. | As stated |
| D12 | Admission and early pause | Recommendation | §7.2. The burn rate drives launch decisions and step-size guidance, never the admission of a small step. The reserve is counted once. | As stated |
| D13 | Children | Recommendation | §7.3. In drain: collect within the bound, then park, stop, or mark unresolved. An unresolved child blocks continuation. | As stated |
| D14 | Checkpoint content | Recommendation | §8. Digests of dirty files. Diff copies off by default (`checkpoint.store_diff`). | As stated |
| D15 | A native Codex goal on the bound thread | Recommendation; Assumption (F-X6) | A. Pause the goal with `origin: automatic` and reactivate it at wake, but never an operator-paused goal.<br>B. Detect it: our Stop hook suspends with `continue: false`, the wake is not armed automatically, and status shows the overlap and a manual action. | **B.** R5p does not mutate your goal state. A can follow once F-X6 has shown how goals behave at limits. |
| D16 | Claude cross-session inbox | Recommendation | Not used, because its message wire format is undocumented | As stated; a later option |
| D17 | Operator controls | Recommendation | `qm control …` and `qm wake …`. When you ask in plain words, the skill runs the matching command. A new prompt always supersedes. | As stated |
| D18 | Time display | Recommendation | ISO 8601 with offset, plus the zone name. The zone is `display_tz`, else `TZ`, else the system zone, else UTC. | As stated |
| D19 | Live verification | Operator decision O-2 | Phase F early, Stage L at the end, both yours. Mine is fixture-only. | As decided |
| D20 | Claude wake owner while the session is open | Recommendation; Assumption (F-C3) | A. A recurring cron every 10 min, gated by `UserPromptSubmit`.<br>B. A one-shot cron at the reset time. It cannot recheck, and it is lost after resume once its time has passed.<br>C. Always the helper. It cannot deliver into an open session without the inbox. | **A** |
| D21 | Store writes from inside a tool sandbox | Recommendation | `qm` probes the store. If the store is not writable, `qm` uses a private spool in `$TMPDIR/orbital-quota-<uid>/` (0700), which the next hook applies outside the sandbox. | As stated |

---

## 6. Quota evidence

### 6.1 Reading model

A **quota reading** (`model/reading.py`) records the fields that R5p-02 lists:

| Field | Meaning |
|---|---|
| `provider` | `codex` or `claude` |
| `scope` | The account as seen by the CLI; the Codex `limitId`, `limitName`, `normalModelSlug` and `planType`; the Claude `kind` and `scope.model` |
| `window` | A key such as `codex:codex/primary` or `claude:seven_day`, with its duration when the provider supplies one |
| `unit` | `percent`, or `usd` for a gateway spend limit (an estimate) |
| `used`, `remaining` | `remaining = 100 − used` for percentages. Exact remaining tokens are never shown, because neither provider gives an allowance in tokens for the same scope. |
| `source` | For example `codex.rateLimits.read`, `codex.rateLimits.updated`, `claude.statusline`, `claude.usage_probe`, `claude.stream`, `claude.stop_failure` |
| `source_time`, `observed_at` | The provider's time when it supplies one, and the local observation time |
| `resets_at` | Epoch seconds, displayed with zone (D18) |
| `freshness` | `fresh`, `aging`, `stale`, `cached`, `throttled`, `expired` (past the reset) or `missing` |
| `applicability` | `governs`, `unused` or `unknown` |
| `block` | Provider-confirmed exhaustion, if any: `rateLimitReachedType`, `ordinaryUsageAllowed: false`, `usageLimitExceeded`, `rejected`, or a session/weekly-limit `StopFailure` |

Context occupancy (`context_window.*`) and token counters are a separate **context reading** and **token sample**. They are never mixed with quota (R3).

### 6.2 Codex sources

| Source | Use |
|---|---|
| `account/rateLimits/read` (D7) | Each bucket in `rateLimitsByLimitId`, or in `rateLimits` when the map is absent, yields up to two readings, `primary` and `secondary`. Spend-control limits (`individualLimit`) yield a spend reading. `ordinaryUsageAllowed` is recorded as given, and `null` means unavailable. |
| `account/rateLimits/updated` | Merged into the latest read only while that read is fresh; otherwise it triggers a full read |
| Turn errors, `PostModelRequest` | Failure classes (§6.4), and token samples for cost estimates |
| `thread/read` metadata, hook `model` field | The session's model, used for applicability |

**Applicability.** A bucket governs if its `limitId` is `codex` or its `normalModelSlug` matches the session's model. A bucket whose slug names another model is `unused`: shown, never blocking. Any other bucket is `unknown` and, to be conservative, treated as governing, unless you list it in `codex.unrelated_limit_ids`.

### 6.3 Claude sources

| Source | Use |
|---|---|
| Status-line capture (`qm statusline --chain`) | Each run records `rate_limits.five_hour`, `seven_day` and `spend_limit`, then runs your status line with the same stdin bytes and passes its stdout and exit status through. A value counts as new only when it changed or a new response arrived (`cost.total_api_duration_ms` or `prompt_id` changed). Its `source_time` is the time of that response. |
| `/usage` probe (D6) | `usage_report.rate_limits.limits[]`: `session` maps to the five-hour window, `weekly_all` to the weekly window, and `weekly_scoped` to a model-scoped weekly window. Whether `session` and `five_hour` are the same window is an Assumption; F-C1 and F-C2 compare the values. A cached or throttled result is marked by the rule F-C2 establishes. Until then, every probe result counts as `cached` for eligibility. |
| Stream events (continuations the helper starts) | `rate_limit_event` gives a status: `rejected` is a block. `system/api_retry` gives a category. The receiving hooks read them from the helper's log. |
| `StopFailure`, `Notification` | Failure classes; native-wait outcomes |

**Applicability.** The five-hour and weekly windows govern every model. `weekly_scoped` governs only when the session's model family matches `scope.model`. `spend_limit` governs.

### 6.4 Gaps, freshness and failures (R5p-03)

| Situation | Class | Effect |
|---|---|---|
| A window this configuration does not use, such as a bucket for another model or a billing mode without windows | unused | Ignored for decisions; shown as unused |
| A relevant window with no value yet, as on the first turn | unknown | Your ordinary first turn is allowed and establishes response-derived telemetry. Bounded steps; launches deferred until the first refresh completes. |
| A value older than its freshness bound | stale, with timestamp | Bounded steps; launches at most at the reduced cap. It never supports an early pause or a wake. |
| A window that blocked but is now absent, an elapsed reset, or a cached or throttled status | insufficient | Never makes a wake eligible. The next check follows the backoff. |
| `ordinaryUsageAllowed: null` | unavailable | No inference |
| `unauthorized`, `authentication_failed`, `oauth_org_not_allowed`, `account_on_hold` | auth | Hold. Status shows a sign-in action. Never retried in a loop. |
| `httpConnectionFailed`, `responseStream*`, proxy 403, DNS failure | connectivity | Backoff, shown. Never treated as exhaustion. |
| A tool sandbox blocking network or sockets, an untrusted hook, an unwritable store | permission | `qm doctor` action; spool mode (D21) |
| `usageLimitExceeded`, `rateLimitReachedType`, `ordinaryUsageAllowed: false`, `rejected`, "You've hit your session/weekly limit" | exhausted | Suspend. A wake needs fresh clearance. |
| `credits_required`, a spend limit, `billing_error` | exhausted, purchase | Suspend; manual recovery only. Capacity is never bought. |
| `serverOverloaded`, `overloaded`, a retried 529 | transient | The provider retries. Not a quota signal. |

A refresh is always bounded (timeout 20 s) and non-billable. It never starts a model turn (OD-4).

### 6.5 Measurement points (R5p-02)

| Point | Codex | Claude |
|---|---|---|
| Task entry | `UserPromptSubmit`: a read if the last fresh reading is older than 300 s | `UserPromptSubmit`: the last capture, or the probe if stale and supported |
| Before expensive work or launches | `qm decide` and `PreToolUse(spawn)`: refresh through the hook when older than 300 s | The same, with the probe at most every 120 s |
| Bounded checkpoints during long work | `PostToolUse` (async) every 300 s or after a step; `PostModelRequest` token samples | The status line after each response (interactive); in `-p`, a `PostToolUse` probe every 600 s |
| After a reset | The helper's recheck at `resetsAt` + 120 s; `SessionStart` | The gated cron or the helper's recheck through the probe |

---

## 7. Workload policy

### 7.1 Bands and the most restrictive rule (R5p-04)

Each window that governs gets a band from its `used` value, using the configurable thresholds `reduced_at = 60`, `drain_at = 80` and `suspend_at = 90`. A provider-confirmed block means `suspend`. The **measured band** is the most restrictive over all governing windows.

| Band | Behaviour enforced or instructed |
|---|---|
| normal (< 60) | Normal concurrency, including subagents when independent work is ready. The next authorized unit starts as soon as its dependencies allow. |
| reduced (60 to < 80) | At most 2 concurrent children (`PreToolUse`). The parent and existing workers keep taking useful steps that fit. |
| drain (80 to < 90) | No launches. The agent checkpoints and collects or parks children (§7.3). The parent continues one bounded step at a time while steps fit. Each completed checkpoint triggers a reassessment. |
| suspend (≥ 90, or a confirmed block) | No new model work. `qm pause` saves the checkpoint and arms a wake when recovery is eligible. The Stop hook returns `continue: false` if the agent has not yielded. |

The task can be completed in any band.

### 7.2 Step admission, cost and early pause

For a governing window *w*, `qm decide` computes:

- `u_w`: the used value from the latest reading.
- `f_w`: the expected **remaining** cost of admitted work (running children and running tools), in points of *w*. Spent usage is already inside `u_w`, which is account-wide, so it is not added again (R5p-05).
- `c`: the step's cost estimate in points, with its basis: a known per-step bound you or the fixture declared; comparable completed steps of the same class (at least 2 samples, Δused between bracketing readings); or token samples × the observed points-per-token ratio (at least 2 pairs).
- `b_w`: the burn rate in points per minute, from fresh readings over the last 30 min.

| Decision | Rule |
|---|---|
| admit | `max_w(u_w + f_w + c) < suspend_at`. In the drain band, only for parent steps. |
| shorten | The step would cross. The agent named a smaller useful step `c'`, and `max_w(u_w + f_w + c') < suspend_at`: admit that step. Also used when `c` has no basis: take the smallest verifiable step (one function, or its focused test) and measure again at its end. |
| early-pause | The step would cross, no smaller useful step exists, every limiting reading is fresh, and `c` has a basis. The pause records the window, the reading, the outstanding work, the step considered and the basis of its cost. |
| suspend | Measured band suspend |
| launch decision | Uses `p_w = u_w + f_w + b_w × h`, where `h = min(time to the next checkpoint, time to w's reset)`. A faster burn or more in-flight work moves launch decisions into a stricter band earlier (R5p-A2). The step-size guidance also asks for smaller steps when `b_w × h` is large. |

- **Reserve counted once.** No margin is added below `suspend_at`, and the checkpoint itself is not costed. The gap from 90 % to the provider's limit already protects it.
- **Reassessment.** It happens on `SubagentStop`, on every new reading and after every step.
- **Other pause reasons.** Operator pauses, approvals, deadlines and confirmed provider blocks keep their own reasons in the record.
- **Worked check of R5p-A9.**
  - 82 % used, large step 10 points: 92 crosses 90. The smaller step of 3 points gives 85, so the decision is `shorten`.
  - 89 % with a focused test of at most 0.5 points and nothing in flight: 89.5 is below 90, so the test is admitted. The burn term is not part of admission.
  - 89 % with an indivisible step of 2 points: 91 crosses, there is no smaller step, the reading is fresh and the bound is known, so the agent pauses early and records why.
  - The task completed at 40 % passes.

### 7.3 Subagents (R5p-05)

The **child ledger** belongs to the parent task. Each entry holds the provider's child id (Claude `agent_id`; Codex `agent_id` or thread id with `parent_thread_id`), its type, start and stop times, its state (`running`, `finished`, `parked`, `stopped` or `unresolved`), its expected remaining cost and a reference to its saved result.

- **Sources.**
  - Claude: `SubagentStart`, `SubagentStop`, and the `background_tasks` input of `Stop`.
  - Codex: `SubagentStart` and `SubagentStop`, plus `thread/read` of child threads when the app-server is reachable.
- **Accounting.** Account-wide readings are used directly. Only the expected remaining cost of admitted children enters `f_w`.
- **Drain.**
  1. New launches are denied.
  2. The skill asks running children to finish at their next boundary (`SubagentStart` context and the agent's own messages).
  3. It waits up to the collection bound (600 s) and saves each completed result.
  4. Each child still running is then `parked` (if its type supports a later handback), `stopped` (if the agent stopped it), or `unresolved` when there is no evidence either way.
- **While any child can still spend quota or change the workspace,** status reports a **pending pause**.
- **An unresolved child blocks continuation** (§9.4) until it is reconciled. Reconciliation needs provider evidence that the child no longer runs, its effects recorded as the files changed since it started, and either `qm child reconcile` or automatic evidence. The checkpoint then lists completed steps so they are not rerun (R5p-A3).

### 7.4 Enforcement points

| Point | Rule |
|---|---|
| `PreToolUse` (`Agent\|Task` for Claude; `spawn_agent\|Agent` for Codex) | Denies a launch with a reason in the drain or suspend band, or above the cap of the launch band |
| `Stop` | Lets the turn end when the agent recorded a yield (`qm task complete`, `qm task yield --reason operator-input\|blocked\|operator-override`, or `qm pause`), when you interrupted, or when no task is open. Otherwise:<br>• Below suspension, it blocks with "authorized work remains; quota allows a bounded step: <next action>".<br>• At suspension, it blocks once and asks for `qm pause`, then returns `continue: false`.<br>Loops are bounded: after 3 consecutive blocks without a tool call, it lets the turn end and records `stopped_without_yield`. Claude also caps at 8. |
| `UserPromptSubmit` | Classifies the prompt as operator, wake marker, our own Stop continuation (Codex nonce), native continuation, cron fire of yours, child report or peer message. If unsure, it treats the prompt as yours. Each class has its own rules (§9, §10). |
| Skill text and `qm decide` | Step sizing, the choice of parallel work, checkpoints and the restore steps |

If you send a prompt while the band is suspend, the hook does not block it. It injects the band and asks the agent to report status and to ask you before starting costly new work. If you say to proceed, the agent records `operator-override`. Automatic continuation itself is never allowed above the threshold.

---

## 8. Checkpoints

### 8.1 Content (R5p-06)

`tasks/<task>/checkpoints/<rev>.json` is versioned (`schema: 1`). It records:

- **Objective and constraints**, as you gave them: the prompt digest, plus the full text in the private store, and the agent's restatement.
- **Session:** provider session or thread id, kind (TUI, exec, interactive, print), cwd, model, permission mode or sandbox, transcript path.
- **Workspace:** root, Git branch and observed `HEAD`, and the digests of dirty files (`git status --porcelain=v2` plus SHA-256 of each changed file).
- **Progress:** completed steps with their evidence, unchecked work, and the first unverified revision.
- **In flight:** the children (§7.3) and running tool calls.
- **The next safe action**, with its cost estimate.
- **The pause:** reason, blocking windows, and references to the readings and the decision.
- **The wake:** id, owner, state, expected time, next check and zone.
- **Any existing deadline**, and the operator fields (`auto_continue`, owner).

### 8.2 Saving

- **When.** Incrementally at safe boundaries: after each completed step (`qm checkpoint --next …`), on band changes, at the end of each turn (Stop), before compaction, and at pause. Hooks save a minimal checkpoint if the agent forgot.
- **How.**
  1. Write a temporary file in the same directory (0600) and `fsync` it.
  2. `rename` it into place and `fsync` the directory.
  3. Then atomically replace `head.json` (`{rev, sha256}`).
  - The last 20 revisions are kept. A crash leaves the previous revision intact (IT-CKPT-CRASH).
- **Uncommitted work.** It stays as it is. The runtime never commits, stashes, resets or checks out. Diff copies are optional (`checkpoint.store_diff`, default off).

### 8.3 A limit enforced before the next observation

When a step ends in a provider-confirmed block (S5), the task's restore point is the last durable checkpoint, N. Work since N is listed as `unverified_since: N`: the files changed, compared with N's digests, and the tool calls after N's time. The continuation's restore context tells the agent to re-verify them before relying on them (R5p-03).

---

## 9. Wakes, revalidation and continuation

### 9.1 Wake records and states (R5p-07)

`wakes/<wake>.json` is updated under a per-task `flock` with compare-and-set transitions, and every transition is journalled. A task never has more than one non-terminal wake. Arming a wake for revision N cancels any wake for an older revision first.

| From | Event | To |
|---|---|---|
| — | `qm pause` | `armed` |
| armed | Owner bound: helper spawned and alive, cron present in `session_crons`, or native wait inferred | `waiting` |
| waiting | `next_check_at` reached | `checking` |
| checking | Still blocked, or evidence insufficient (§6.4) | `waiting`, with the next check and the reason |
| checking | Eligible and revalidated (§9.4) | `dispatching` (write-ahead) |
| dispatching | Acknowledged (§9.3) | `delivered` |
| dispatching | No acknowledgement within 120 s, or the helper restarted | `uncertain` |
| uncertain | The marker is found in provider history | `delivered` |
| uncertain | Not found | `held`: needs your reconciliation (`qm wake resolve`) |
| any non-terminal state | Operator pause, cancel, takeover or stop; a new prompt; task completion; deadline; selection change; disable | `cancelled`, `superseded` or `invalidated`, with the reason |
| waiting, checking | Owner lost: helper dead, a new boot id, the session ended without a handover | `orphaned` |

**Schedule.** When a reset time is known, the first check is at `resets_at` + 120 s. Otherwise, or while evidence stays insufficient, checks back off from 300 s to 3,600 s. Checking stops at the deadline, or after 8 days, which covers weekly windows; the wake then holds. Status always shows the next check, or the reason for the hold. Waiting consumes no model turn.

### 9.2 Wake owners

| Configuration | Owner | Survives the turn ending | Survives the CLI exiting | Recheck |
|---|---|---|---|---|
| Codex, any invocation | Helper, spawned outside the tool sandbox by the Stop hook, or by `PostModelRequest` after an enforced limit | Yes | Yes, if F-X2/X4/X5 pass | `account/rateLimits/read` |
| Claude, interactive | Gated recurring cron (D20) | Yes | No. At `SessionEnd`, the wake is handed to the helper if detached recovery is supported; otherwise it is `orphaned`. | The `/usage` probe in the gate |
| Claude, `-p` | Helper | Yes | Yes, if F-C2 and F-C4 pass | `/usage` probe |
| Claude, interactive, after a hard limit with the native wait available | `claude-native-wait`, the owner of record. Nothing of ours is armed. | Yes, while the session is open | No; the native wait ends | Claude Code's own |
| Codex thread with an active native goal | None automatic (D15 B): status shows the overlap | — | — | — |
| No non-billable recovery signal, no safe resume, or `recovery = manual` | None: **manual recovery only**, marked on the checkpoint and in status | — | — | — |

- **The helper process.** It is started with a double fork and `setsid`, umask 077, and its standard streams redirected to logs in the store. Its environment is sanitized: the parent session's identity variables are removed, and no token is ever written to a file.
- **Locks and state.** It holds an exclusive `flock` on its wake for its whole lifetime, so a second helper for the same wake exits at once. It sleeps in chunks of at most 60 s and re-reads the ledger after each one. A cancellation also sends SIGTERM, after checking the recorded pid and start time.
- **Lifetime.** It ends with the wake: `delivered`, `held`, cancelled or invalidated. It is not a supervisor: one helper exists per pending wake, and it has no authority beyond that checkpoint.

### 9.3 Delivery protocol (R5p-08)

1. Under the wake lock, set `dispatching`, with `dispatch_id` (a UUID) and `attempted_at`, and `fsync` before any provider call.
2. Deliver one continuation. Its text begins with `[quota-management wake <wake> dispatch <dispatch_id> checkpoint <task>@<rev>]`, followed by "Continue the checkpointed task: run `qm restore` first." Codex `turn/start` also carries `clientUserMessageId = dispatch_id`.
3. **The receiving gate.** In the target session, the `UserPromptSubmit` hook looks up the marker. It blocks the prompt, so no model turn starts, if any of these hold:
   - the marker is unknown;
   - the wake is no longer valid (§10 invalidators);
   - the same `dispatch_id`, or any delivery for `<task>@<rev>`, was already recorded.

   Otherwise it records `delivered_seen` atomically and injects the restore context. This is the last point before the model, so the gate wins every race in R5p-A6 and R5p-A7.
4. **Acknowledgement.** `delivered_seen` in the store, or provider evidence: for Codex, `turn/started` for that turn, a user item with that `clientId`, or `thread.started` with the bound thread id in exec JSON; for Claude, `system/init` with the bound session id. When acknowledged, the wake becomes `delivered` and the helper exits.
5. **No acknowledgement.** The wake becomes `uncertain`, and **nothing is ever resent**. The helper searches the provider history for the marker: `thread/items/list` for Codex, a read-only scan of the session transcript's tail for Claude. Found means `delivered`. Not found means `held`, with "delivery cannot be established; inspect session <id>; then `qm wake resolve <wake> --delivered|--not-delivered`".
6. **Helper restart.** A helper that finds `dispatching` treats it as uncertain (step 5). Duplicate wakes and helper restarts therefore never replay a turn that may have been delivered.

| Path | When | Command |
|---|---|---|
| Codex, live writer | The daemon has T loaded with status `idle`. F-X3 shows whether your TUI runs on the daemon. | `codex app-server proxy`: `initialize`, `thread/resume` (`excludeTurns`), `turn/start` |
| Codex, resume | No process holds T: T is not in `thread/loaded/list` (when a daemon runs), no `codex` process runs with T or with the workspace as its cwd, and the rollout file has been quiet for 30 s | `codex exec resume <T> --json -` with the continuation on stdin, stdout to a log |
| Claude, live writer | The session is open, and the cron owns the wake | The gated cron fire (S3) |
| Claude, resume | Quiescent (S4) | `claude -p --resume <S> --output-format stream-json --verbose --permission-mode <recorded>`, plus `--permission-prompts none` if the recorded mode prompts. It runs in the recorded cwd, with stdout to a log. If `system/init` reports a different id, the helper kills the process and holds. |

The continuation never uses `--last`, `-c`, `--continue`, `--fork-session`, `--bg`, `thread/fork`, `thread/start`, `codex queue`, `--model` or `--fallback-model` (SA-5).

### 9.4 Revalidation at wake

The helper or the gate checks each point, in this order. The first failure decides.

| # | Check | On failure |
|---|---|---|
| 1 | The skill is still enabled for the project: registry and provider configuration (Claude `enabledPlugins`; Codex hook entries and `skills.config`) | `invalidated` (disabled) |
| 2 | The task is unfinished and not paused, taken over, stopped or superseded | `invalidated` |
| 3 | The deadline has not passed | `invalidated` (expired) |
| 4 | Every window that blocked has a **fresh** reading permitting the next action (`u_w + f_w + c_next < suspend_at`). The other governing windows are fresh and not blocking. Codex `ordinaryUsageAllowed` is not `false`. | `waiting`, with the next check |
| 5 | No unresolved child | `held` (reconcile the child) |
| 6 | The bound session exists, and no other session has received your prompts for this workspace since the pause (a selection change). No recency selection is ever made. | `invalidated` (selection changed), or `held` while another writer is active |
| 7 | The worktree path, the repository and the branch are as recorded. A changed `HEAD` or changed dirty files are reconciled in the continuation, not here. | `held` if the path, repository or branch differ |
| 8 | Owner is the agent; the permission mode or sandbox is unchanged. Nothing is ever escalated. | `held` |
| 9 | The writer state allows the chosen path (§9.3) | `waiting` while the writer is `busy`; `held` if it is never quiescent |

### 9.5 Restore and reconcile

`qm restore` prints the restore context. It contains:
- objective and constraints;
- completed steps (not to be rerun);
- unchecked work;
- the `unverified_since` list;
- children and their outcomes;
- edits since the checkpoint: changed `HEAD`, files whose digests differ, new untracked files;
- the next safe action;
- the instruction to re-verify unverified work and reconcile intervening edits before acting.

The agent then takes the next authorized step under the same policy, and continues across further windows until the objective is met or you intervene.

### 9.6 Provider-native waits and overlap

- **Claude's usage-limit wait.** It is inferred when `StopFailure` reports `rate_limit` with a session or weekly limit, the session is interactive, the login is a claude.ai subscription, `autoContinueAtUsageLimit` is not `false`, and the reset is less than 24 h away. The native wait is then the owner of record.
  - `quota_auto_resume_fired`: the native continuation passes our gate once. The gate blocks it only if an invalidator applies (§10.3), or a governing window is freshly known to be at or above `suspend_at`, as when the five-hour window resets while the weekly one still blocks. The provider owns this wake, so our gate does not demand fresh evidence of its own.
  - `_stale`: Claude Code waits for your Enter. Status shows this.
  - `_disabled`, or no notification by the reset plus 15 min (which covers a cancellation by Esc): `held`, with the manual action. We never take over silently. The cancellation is honoured.
- **Your own `/loop` or cron tasks.** They are recognized by their prompt, from the `session_crons` input. They do not supersede our wake. They are subject to the band context.
- **Codex goals.** At pause, `thread/goal/get` (when reachable) and the hook context reveal an active goal. Our Stop hook returns `continue: false` at suspension. No wake is armed automatically (D15 B). Status shows "native goal active on T: continue manually".

---

## 10. Operator control

### 10.1 What you see (R5p-09)

`qm status` (or `qm status --json`) shows:
- the limiting window, with used %, source, freshness and `observed_at`;
- every governing window, with the unused ones listed apart;
- the measured band and the launch band, and the in-flight work;
- the pause reason;
- the expected wake with zone, and the next check or the reason for a hold;
- whether automatic continuation is armed, and the owner and state;
- the recovery level of this configuration;
- pending children;
- the exact manual recovery action.

The hook context and each blocked cron fire show a one-line form of the same.

### 10.2 Controls

| Command | Effect |
|---|---|
| `qm control pause [--indefinite]` | The task is `paused_by_operator`, and every wake is cancelled. Nothing continues automatically until `qm resume`. |
| `qm wake cancel` | Cancels the armed wake. The checkpoint remains for a manual resume. |
| `qm resume [--task <id>] [--dispatch]` | Manual continuation. Without `--dispatch`, it prints the exact command for the bound session: `codex resume <T>`, or `claude --resume <S>`, followed by "continue the checkpointed task". With `--dispatch`, it delivers through §9.3. Either way it waits until conflicts are resolved: unresolved children, `held` or `uncertain` wakes, another active writer. |
| `qm control takeover` | You own the task. The wake is cancelled, and the Stop hook stops continuing on its own. |
| `qm control stop` | The task is stopped (terminal), and the wake is cancelled |
| `qm control release` | Hands the task back to the agent. Automatic continuation is armed again only by a new `qm pause`. |
| `qm task deadline --at <ISO>` or `--clear` | Recorded from your words only. The agent never extends a deadline on its own. |

When you ask in plain words ("pause", "don't continue automatically", "take over"), the skill runs the matching command.

### 10.3 Invalidation and precedence

- **Invalidators.** Each invalidates automatic continuation, with a recorded reason:
  - a manual pause, stop or takeover;
  - a finished task;
  - an expired deadline;
  - a different selected session;
  - a new prompt of yours;
  - disabling the skill.
- **A new prompt supersedes an old checkpoint.** The checkpoint stays available for a manual resume.
- **Your existing permission prompts, provider account, billing mode and sandbox restrictions stay in force.** Continuations reuse the session's recorded permission posture, and denials stay denials.
- **A pause grants no authority** to create a new root, switch model or account, buy capacity, redeem resets, send nudges or extend a deadline (SA-5).

### 10.4 A stopped sandbox

A sandbox that stops cannot run its timer. On the next ordinary start in the project, `SessionStart` reconciles each non-terminal wake **once**: a helper with a dead pid or another boot id, or a cron whose session is gone, makes the wake `orphaned`. The first context of that session then shows:

> Task T, paused at … for …, will not continue automatically. Run `qm resume T` to continue, or keep working on something new.

This happens before any overlapping work is admitted. Your next prompt then takes precedence.

### 10.5 Manual recovery

A configuration without a fresh non-billable recovery signal, or without a safe way to resume the exact session, is marked **manual recovery only**. Examples: Claude, if F-C2 fails; any `recovery = manual` setting. Its checkpoints and status carry the exact action, such as `claude --resume <S>` and then "continue the checkpointed task", or `qm resume --dispatch`, together with the evidence needed first.

---

## 11. The two skills

### 11.1 Installation, enabling, disabling, removal (R5p-01)

Every command runs from an ORBITAL checkout at the hand-over commit. The runtime needs nothing installed beyond `python3` ≥ 3.11:

```
python3 -m orbital_core.quota install --agent codex|claude --project <dir> [--scope user|repository] [--recovery auto|manual|attached|detached] [--apply]
python3 -m orbital_core.quota enable|disable|remove --agent codex|claude --project <dir> [--purge-state]
python3 -m orbital_core.quota doctor --agent codex|claude --project <dir>
```

| Step | Codex | Claude Code |
|---|---|---|
| Install | Renders the skill to `~/.agents/skills/quota-management/`: `SKILL.md`, `references/`, `agents/openai.yaml`, `scripts/qm`, `runtime/` and `MANIFEST.json`. If that folder is read-only, the skill goes to `<project>/.agents/skills/quota-management/` instead, with an entry in `.git/info/exclude`. Our handlers are appended to `$CODEX_HOME/hooks.json`, after a backup. The project is registered. | Renders a marketplace to `~/.local/share/orbital-quota/claude/marketplace/` (plugin `quota-management`: `.claude-plugin/plugin.json`, `skills/`, `hooks/hooks.json`, `bin/qm`, `runtime/`, `MANIFEST.json`). Prints, or runs with `--apply`: `claude plugin marketplace add <dir>`, then in the project `claude plugin install quota-management@orbital-quota --scope local`. Writes the status-line chain into `<project>/.claude/settings.local.json`, after a backup. The project is registered. |
| Your one-time step | In the Codex TUI: `/hooks`, trust the `quota-management` hooks; `/skills` lists `quota-management` | None beyond the commands above |
| Enable | Registry on; our `[[skills.config]]` block removed if present | Registry on; `claude plugin enable … --scope local`; status-line chain restored |
| Disable | 1. Cancel every wake of the project and stop its helpers.<br>2. Registry off.<br>3. Remove our hook entries.<br>4. Append a marked `[[skills.config]] path=… enabled=false` block to `$CODEX_HOME/config.toml`, validated with `tomllib` before and after. | 1. Cancel every wake and stop helpers; cron fires are blocked by the gate, and the hook context asks the agent to `CronDelete`.<br>2. Registry off.<br>3. `claude plugin disable … --scope local`.<br>4. Restore the original `statusLine` exactly. |
| Remove | Disable; delete the skill folder; restore `hooks.json` from the backup when nothing else changed in it, otherwise delete only our entries | Disable; `claude plugin uninstall`; `claude plugin marketplace remove orbital-quota`; delete the rendered marketplace |
| State | Kept unless you pass `--purge-state`. Checkpoints survive for manual use. | Same |

**Files touched, and how they are preserved:**

| File | Change | Preservation |
|---|---|---|
| `$CODEX_HOME/hooks.json` | Our handlers, tagged by command path and `statusMessage: "quota-management"` | Original backed up in the store. Removing restores it exactly, or deletes only our entries. Other entries are never edited. |
| `$CODEX_HOME/config.toml` | Only while disabled: one block between `# quota-management begin` and `# quota-management end` markers | Removed on enable and on remove. `notify`, `[hooks]`, `[features]` and everything else are untouched. |
| `<project>/.claude/settings.local.json` | `enabledPlugins`, written by Claude Code itself; `statusLine`, written by the installer | The original `statusLine` value is saved and restored exactly. Other keys are never edited. |
| Claude user settings | The marketplace declaration, written by `claude plugin marketplace add` (fact 18) | Reverted by `marketplace remove`. Your hooks and `statusLine` are never touched. |
| Never touched | `CLAUDE.md`, `AGENTS.md`, `~/.claude/settings.json` hooks and `statusLine`, OTEL settings, `notify`, the sbx hook, credentials | `qm doctor` compares them with the backups taken at install |

### 11.2 Codex `quota-management`

**Hooks**, all running `<skill>/scripts/qm hook codex <event>`:

| Event | Timeout | Does |
|---|---|---|
| `SessionStart` (`startup\|resume\|clear\|compact\|fork`) | 10 s | Records the revision and writer; reconciles wakes once; injects the activation context. If you reopen the bound thread while its wake waits, it shows the wake; the helper waits while the writer is active. A resume during `dispatching` is the helper's own continuation. |
| `UserPromptSubmit` | 30 s | Applies spooled requests; classifies the prompt; on operator prompts: supersede, open the task, refresh, band context; on markers: gate, dedupe, restore |
| `PreToolUse` (`spawn_agent\|Agent`) | 10 s | Launch gating |
| `PostToolUse` (`Bash`) | 10 s | Synchronous. Applies the spooled request of a `qm` command that just ran and returns its result as context; for any other command, a fast no-op |
| `PostToolUse` (async) | 60 s | Throttled refresh and checkpoint |
| `PostModelRequest` | 5 s | Token samples; request errors as failure classes |
| `SubagentStart` / `SubagentStop` | 10 s | Child ledger; reassessment |
| `Stop` | 30 s | Applies the spool; yield rule; `continue: false` at suspension; spawns the helper |
| `Interrupt` | 3 s | Records your interrupt. The Stop hook then does not continue the task on its own until your next prompt. |
| `SessionEnd` | 10 s | Records the writer's exit, used for quiescence |

**`SKILL.md` sections**, each added in the phase that delivers the commands it names (§13), so the skill never mentions a command that does not exist yet:

| Section | Content | Phase |
|---|---|---|
| Purpose and activation | It applies to every development task in an enabled project. First step: `qm status --session-start`; if the project is not enabled, nothing further. States the revision. | 1 |
| Measuring | When to run `qm status --refresh`; reading the band line; unknown vs unused windows | 2, 3 |
| Working by band | The band table; `qm decide` before expensive work or launches; keep normal depth, quality and verification; finish at any utilization | 4 |
| Steps | `qm step start\|end`; the smallest verifiable step when costs are uncertain; never stop for quota alone without an `early-pause` decision | 4 |
| Ending a turn | Always one of `qm task complete`, `qm task yield --reason …` or `qm pause` | 4 |
| Subagents | Drain rules; collect within the bound; `qm child …` | 5 |
| Checkpoints | `qm checkpoint --next …` after each step; never commit to pause | 6 |
| Pausing | `qm pause`; report the expected wake with zone and how to cancel | 7 |
| Continuing | On a marker: `qm restore` first, reconcile edits, re-verify unverified work, then the next safe action | 8 |
| Never | Redeem resets, buy capacity, send nudges, switch model or account, start or fork threads for the task, extend deadlines, change permissions | 4, 9 |
| Your controls | Mapping your words to `qm control …` | 9 |

### 11.3 Claude Code `quota-management`

**Hooks**, in the plugin's `hooks/hooks.json`, all running `"${CLAUDE_PLUGIN_ROOT}/bin/qm" hook claude <event>` in exec form:

| Event | Timeout | Does |
|---|---|---|
| `SessionStart` (`startup\|resume\|clear\|compact\|fork`) | 10 s | As for Codex. When you reopen the bound session while its wake waits, the context shows the wake. The helper waits while your session is open, your next prompt supersedes the wake, and exiting lets it continue later. A resume during `dispatching` is the helper's own continuation. |
| `UserPromptSubmit` | 60 s | As for Codex, plus the cron gate (S3) and recognition of native continuations |
| `PreToolUse` (`Agent\|Task`) | 10 s | Launch gating |
| `PostToolUse` (`Bash`) | 10 s | Synchronous. Applies the spooled request of a `qm` command that just ran; for any other command, a fast no-op |
| `PostToolUse` (async) | 60 s | Throttled refresh and checkpoint; ingests stream events from the helper's logs |
| `SubagentStart` / `SubagentStop` | 10 s | Child ledger |
| `Stop` | 30 s | Yield rule; checks that the cron owner appears in `session_crons`; `continue: false`; spawns the helper in `-p` |
| `StopFailure` | 10 s | Failure class; block evidence; native-wait inference |
| `Notification` (`quota_auto_resume_fired\|quota_auto_resume_stale\|quota_auto_resume_disabled`) | 10 s | Native-wait outcomes |
| `SessionEnd` | 10 s | Hands a cron-owned wake to the helper, or marks it `orphaned` |

**The status line.** `statusLine` in the local settings runs `qm statusline --chain`. Each run, it resolves the next effective `statusLine` (project `.claude/settings.json`, then user settings, never itself) and copies its `padding`, `refreshInterval` and `hideVimModeIndicator`. It records the capture, runs the original command with the same stdin bytes, forwards stdout, the exit status and signals, and adds no output of its own. If managed settings own `statusLine`, the wrapper cannot take effect, and `qm doctor` reports that status-line evidence is unavailable.

**`SKILL.md`** uses the Codex sections, plus:
- **Pausing (Phase 7):** call `CronCreate` with the arguments `qm pause` prints, then `qm wake bind --cron-id`.
- **Continuing (Phase 8):** after `qm restore`, `CronDelete` the wake cron.

The plugin skill appears as `/quota-management:quota-management`. The hook context names it.

### 11.4 Loaded revision and effective settings

| Command | Shows |
|---|---|
| `qm inspect` | The installed revision, location, scope and manifest check. The revision each session's hooks loaded, and the revision the model acknowledged (`qm status --session-start`). The effective settings with their sources (default, project file, environment). The recovery level and the reasons for it. Integration health: hooks present and trusted, the status-line chain, CLI versions. |
| `qm doctor` | Turns each failed prerequisite into an action. Compares the preserved files with their backups. |
| `qm journal [--last N] [--json]` | The decision and event journal: readings taken, decisions with their basis, spawn denials, wake transitions, deliveries |

### 11.5 Settings

`projects/<key>/settings.json` is edited with `qm settings set|show|reset`:

| Group | Settings |
|---|---|
| Thresholds | `reduced_at`, `drain_at`, `suspend_at` |
| Freshness | `fresh_s`, `stale_s` |
| Checkpoints | `checkpoint.interval_s`, `checkpoint.keep`, `checkpoint.store_diff` |
| Children | `children.reduced_cap`, `children.collect_s` |
| Wakes | `recovery`, `wake.reset_grace_s`, `wake.min_backoff_s`, `wake.max_backoff_s`, `wake.max_wait_s`, `wake.ack_s` |
| Claude | `claude.usage_probe` (`auto\|off`), `claude.probe_hooks` (`skip\|inherit`), `claude.cron_minutes` |
| Codex | `codex.app_server` (`auto\|daemon\|spawn`), `codex.unrelated_limit_ids` |
| Display | `display_tz` |

A threshold change takes effect at the next check. Stage L uses this to exercise pause and continuation with real readings in minutes (R5p-A8).

---

## 12. Package layout

All paths below are under `orbital_core/`. `+` marks a new file, `~` a changed one.

```
~ __init__.py                     (docstring: R5p)
quota/                            (new component, standard library only, Python ≥ 3.11)
  + __init__.py · __main__.py · utils.py · quota_settings.py · state_paths.py · clock.py · workspace_probe.py
  model/
    + __init__.py · reading.py · window_key.py · failure_class.py · band.py · decision.py
    + task_record.py · step_record.py · child_record.py · checkpoint.py · wake_record.py
  policy/
    + __init__.py · window_evaluator.py · gap_classifier.py · cost_estimator.py · step_admission.py
    + child_accounting.py · wake_eligibility.py
  store/
    + __init__.py · atomic_file.py · file_lock.py · journal.py · project_registry.py
    + reading_store.py · task_store.py · wake_ledger.py · request_spool.py
  wake/
    + __init__.py · helper_main.py · helper_spawn.py · wake_schedule.py · dispatch_protocol.py
    + revalidation.py · restore_context.py
  providers/
    + __init__.py · provider_adapter.py
    codex/   + __init__.py · app_server_client.py · rate_limit_reader.py · thread_inspector.py
             + codex_dispatcher.py · codex_hooks.py · codex_errors.py · utils.py
    claude/  + __init__.py · statusline_chain.py · usage_probe.py · stream_events.py · session_registry.py
             + claude_dispatcher.py · claude_hooks.py · claude_errors.py · settings_reader.py · utils.py
  cli/
    + __init__.py · main.py · status_command.py (status, inspect, journal) · settings_command.py
    + task_command.py · decide_command.py · checkpoint_command.py · pause_command.py · wake_command.py
    + control_command.py · child_command.py · hook_command.py · statusline_command.py
    + install_command.py (install, enable, disable, remove, doctor) · utils.py
  install/
    + __init__.py · bundle_renderer.py · codex_installer.py · claude_installer.py · config_editor.py · doctor.py
  skills/                         (package data: templates without dot-directories; the renderer
                                   creates .claude-plugin/ and agents/ at install time)
    common/  + qm_launcher.sh · qm_bootstrap.py
    codex/   + SKILL.md · references/policy.md · references/operator.md · agents_openai.yaml · hooks.json
    claude/  + SKILL.md · references/policy.md · references/operator.md · plugin.json · marketplace.json · hooks.json
pyproject.toml (~): package data for quota/skills/; console script orbital-quota
```

**Layering:**
- `model` depends only on `utils`. `policy` depends on `model`. `store` depends on `model`.
- `wake` depends on `policy`, `store` and `providers.provider_adapter`.
- Each provider subpackage depends on `model`, `policy` and `store`, never on the other provider.
- `cli` and `install` sit on top.
- Nothing imports `orbital_core.bridges`.

**Counts.** 82 Python modules and 13 templates, so 95 new files. Two changes: `pyproject.toml` and `orbital_core/__init__.py`.

---

## 13. Implementation phases and commit plan

**Working rules.**
- Python in `.venv` (3.14). Every phase passes `ruff check`, `ruff format --check`, strict `mypy`, its temporary tests and all earlier ones. The whole matrix also runs on 3.11 and 3.12 in Phase 10.
- One file per commit, `add:` or `change:`, one commit per file per phase. Documents are committed separately.
- On a failed gate I stop and report.
- Phases 1–9 follow `specs/R5p.md` in order. A mechanism that a later requirement completes is first built in its final shape.

| Phase | Requirement | Files (one commit each) | Exit gate |
|---|---|---|---|
| 0 | — | `plans/R5p.md` (this revision, then your decisions) | Your approval |
| F | R5p-02, 07, 08 | None. You run F-C1 … F-C4 and F-X1 … F-X6 (Appendix A.2), any time after approval; Phases 1–2 proceed meanwhile. Then `~ plans/R5p.md` with the results and the adjusted Assumptions. | Your records |
| 1 | **R5p-01** | `+ quota/__init__`, `__main__`, `utils`, `quota_settings`, `state_paths`, `clock`<br>`+ store/__init__`, `atomic_file`, `file_lock`, `journal`, `project_registry`, `request_spool`<br>`+ providers/__init__`, `provider_adapter`<br>`+ providers/codex/__init__`, `codex_hooks`, `utils`<br>`+ providers/claude/__init__`, `claude_hooks`, `settings_reader`, `statusline_chain`, `utils`<br>`+ cli/__init__`, `main`, `status_command`, `settings_command`, `hook_command`, `statusline_command`, `install_command`, `utils`<br>`+ install/__init__`, `bundle_renderer`, `codex_installer`, `claude_installer`, `config_editor`, `doctor`<br>`+ skills/common/` 2 templates; `+ skills/codex/SKILL.md`, `references/operator.md`, `agents_openai.yaml`, `hooks.json`; `+ skills/claude/SKILL.md`, `references/operator.md`, `plugin.json`, `marketplace.json`, `hooks.json`<br>`~ pyproject.toml` | UT-SET, UT-STORE, UT-INST, UT-HOOK-C/X (activation), IT-ACT-C/X; PKG-5 (bundle on 3.14); discovery checks under RQ-1 and RQ-2, if granted |
| 2 | **R5p-02** | `+ model/__init__`, `reading`, `window_key`, `band`<br>`+ store/reading_store`; `+ policy/__init__`, `window_evaluator`<br>`+ providers/codex/app_server_client`, `rate_limit_reader`; `~ codex_hooks`<br>`+ providers/claude/usage_probe`, `stream_events`; `~ statusline_chain`, `~ claude_hooks`<br>`~ cli/status_command`, `~ cli/main`; `~` both `SKILL.md` | UT-READ, UT-CODEX-RL, UT-CLAUDE-SL, UT-CLAUDE-USAGE, IT-MEAS-C/X |
| 3 | **R5p-03** | `+ model/failure_class`; `+ policy/gap_classifier`; `+ providers/codex/codex_errors`; `+ providers/claude/claude_errors`<br>`~ policy/window_evaluator`, `~ store/reading_store`, `~ codex_hooks`, `~ claude_hooks`; `~` both `SKILL.md` | UT-GAP, UT-FAIL; the logged-out classification under RQ-2, if granted |
| 4 | **R5p-04** | `+ model/decision`, `task_record`, `step_record`; `+ policy/cost_estimator`, `step_admission`; `+ store/task_store`<br>`+ cli/task_command`, `decide_command`; `~ cli/main`<br>`~ codex_hooks`, `~ claude_hooks` (Stop, PreToolUse, task opening)<br>`+` both `references/policy.md`; `~` both `SKILL.md` | UT-POL, UT-EST, UT-ADMIT; E2E-A2-C/X, E2E-A9-C/X |
| 5 | **R5p-05** | `+ model/child_record`; `+ policy/child_accounting`; `+ cli/child_command`<br>`~ store/task_store`, `~ policy/step_admission`, `~ codex_hooks`, `~ claude_hooks`, `~ cli/main`; `~` both `SKILL.md` | UT-CHILD; E2E-A3-C/X |
| 6 | **R5p-06** | `+ model/checkpoint`; `+ quota/workspace_probe`; `+ cli/checkpoint_command`<br>`~ store/task_store`, `~ codex_hooks`, `~ claude_hooks`, `~ cli/main`; `~` both `SKILL.md` | UT-CKPT; IT-CKPT-CRASH |
| 7 | **R5p-07** | `+ model/wake_record`; `+ store/wake_ledger`; `+ wake/__init__`, `helper_main`, `helper_spawn`, `wake_schedule`; `+ policy/wake_eligibility`<br>`+ cli/pause_command`, `wake_command`<br>`~ cli/main`, `~ providers/provider_adapter`, `~ app_server_client`, `~ usage_probe`, `~ codex_hooks`, `~ claude_hooks`, `~ install/doctor`; `~` both `SKILL.md` | UT-WAKE; IT-HELPER; E2E-A4-C/X |
| 8 | **R5p-08** | `+ wake/dispatch_protocol`, `revalidation`, `restore_context`<br>`+ providers/codex/thread_inspector`, `codex_dispatcher`<br>`+ providers/claude/session_registry`, `claude_dispatcher`<br>`~ wake/helper_main`, `~ codex_hooks`, `~ claude_hooks`, `~ cli/checkpoint_command` (`restore`), `~ cli/wake_command` (`resolve`); `~` both `SKILL.md` | UT-DISPATCH; IT-RESUME-C/X; E2E-A5-C/X, E2E-A6-C/X; RQ-1 and RQ-2 if granted |
| 9 | **R5p-09** | `+ cli/control_command`<br>`~ cli/main`, `~ cli/status_command`, `~ store/wake_ledger`, `~ codex_hooks`, `~ claude_hooks`<br>`~ install/codex_installer`, `~ install/claude_installer`, `~ cli/install_command` (disable disarms)<br>`~` both `references/operator.md`, `~` both `SKILL.md`<br>`~ orbital_core/__init__.py` | UT-CTRL; E2E-A7-C/X; E2E-A1-C/X complete |
| 10 | all | Fixes only | The whole matrix on 3.14, 3.11 and 3.12; SA-5, DOC-5, PKG-5 |
| 11 | — | `+ docs/quota-management.md` (install, enable, disable, remove, controls, recovery levels, for each CLI); `~ README.md` | Your review |
| 12 | — | `~ plans/R5p.md`: verification status, Appendix A finalized for the delivered commands, and the hand-over report | Report |
| 13 | — | Your Stage L (Appendix A.3) | Your records |

That is **95 `add:`** and about **61 `change:`** code commits as planned, plus any Phase 10 fixes. A file changed in several phases gets one commit per phase. Add 2 document commits and the plan revisions.

---

## 14. Verification plan

### 14.1 Live verification (O-2)

- **My live runs:** none. The `claude` CLI is used only for `--version` and `--help`, plus RQ-1 if granted. The Codex CLI is used only under P2, plus RQ-2 if granted.
- **Your Phase F, in Appendix A.2.** Four Claude probes (F-C1 … F-C4) and six Codex probes (F-X1 … F-X6). They cost a few ordinary short turns, and none is a turn to refresh quota. Their results decide:
  - the Claude evidence precedence and its recovery level (F-C1, F-C2);
  - the cron gate (F-C3);
  - Claude resume and quiescence (F-C4);
  - the Codex read path and hook network access (F-X1 … F-X3);
  - Codex delivery and its idempotency (F-X4, F-X5);
  - D15 (F-X6).
- **Your Stage L, in Appendix A.3.** L-X1 … L-X6 and L-C1 … L-C7, plus the optional stopped-sandbox cases L-X7 and L-C8, using local thresholds and accelerated backoff with real readings (R5p-A8).

### 14.2 Temporary harness

Everything lives under `.tmp/r5p/harness/`, is never committed and is never deleted:

- **`fakes/fake_codex.py`** behind a `codex` shim:
  - A JSON-RPC stdio app-server that follows the 0.172.0 schema: `initialize`, scripted `account/rateLimits/read` and `updated`, `thread/read`, `loaded/list`, `turns/list`, `items/list` (with `clientId`), `thread/resume`, `turn/start`, `thread/goal/get`, `hooks/list`, `skills/list`.
  - An `app-server proxy` mode with a fake daemon socket.
  - `exec resume` emitting JSONL and invoking the configured hooks the way Codex does.
  - Failure injection: `usageLimitExceeded`, `unauthorized`, connection errors, timeouts, dropped acknowledgements.
- **`fakes/fake_claude.py`** behind a `claude` shim:
  - Interactive and `-p` session emulation that calls the plugin's hooks in order, with the documented inputs (`background_tasks`, `session_crons`, `StopFailure`, `Notification`, `SessionEnd`).
  - Status-line invocation with scripted JSON.
  - `-p "/usage"` with scripted reports: fresh, cached, throttled, `null`.
  - `-p --resume`, with transcript marker recall.
  - A `~/.claude/sessions` registry.
  - `plugin marketplace add`, `install --scope local`, `disable` and `uninstall`, acting on a fake home.
- **`fakes/fake_agent.py`:** a scripted "model" that runs `qm` as the skill text instructs. It drives the deterministic acceptance cases and can be told to misbehave, for example by forgetting to yield.
- **`fixture_home/`:** fake homes with existing user configuration: sbx-like hooks and status line for Claude; `notify` and an existing `hooks.json` for Codex; `CLAUDE.md` and `AGENTS.md`. Fixture projects are Git repositories.
- **A test clock.** The runtime honours `QM_CLOCK_FILE` only when `QM_FIXTURE=1` and the store lies under a directory holding a `QM_FIXTURE_ROOT` marker.
- **`conftest.py`** refuses to run any `claude` or `codex` binary other than the shims, and refuses a real `HOME` or `CODEX_HOME`.
- Logs and evidence for each run go to `.tmp/r5p/harness/runs/<timestamp>/`.

### 14.3 Test matrix

| ID | Scenario | Expected |
|---|---|---|
| UT-SET | Defaults; project file; environment; validation; sources shown | Settings as in §11.5 |
| UT-STORE | Atomic replace with a crash between the steps; `flock` contention and timeouts; journal rotation; registry; spool apply-once | No torn file; each request applied once |
| UT-INST | Rendering, revision, manifest. `hooks.json` merge and exact restore. TOML block append and remove, with `tomllib` validation. Status-line chain write and restore. Read-only `~/.agents/skills` fallback. Conflict with an existing installation. | Byte-identical restores; others' entries untouched |
| UT-HOOK-C / UT-HOOK-X | Each event: the exact JSON input and output per documented schema; exit codes; no stdout noise; timeouts | Contract matches §11.2 and §11.3 |
| UT-READ | Reading fields; bucket and window parsing; applicability (governs, unused, unknown); context kept apart | §6.1–6.3 |
| UT-CODEX-RL | Multi-bucket reads; a sparse update merged onto a fresh read; `ordinaryUsageAllowed` null, false and true; reached types; a spend-control window | §6.2 |
| UT-CLAUDE-SL | Captures with and without `rate_limits`; a window dropped after its reset; detecting a new response; chain resolution order; `padding` copied; signals forwarded; managed `statusLine` | §6.3, §11.3 |
| UT-CLAUDE-USAGE | Report rows; `null`; the cached marker; throttled text; probe environment sanitized; `disableAllHooks` applied | §6.3, D6 |
| UT-GAP / UT-FAIL | Every row of §6.4; first-turn allowance; incomplete readings defer launches | §6.4 |
| UT-POL | Bands per window; most restrictive; launch band with burn and in-flight work at 59 / 60 / 80 / 90 | §7.1–7.2 |
| UT-EST | Known bound; comparable steps; token ratio; no basis means uncertain | §7.2 |
| UT-ADMIT | The worked R5p-A9 numbers; reserve counted once; drain allows only parent steps | §7.2 |
| UT-CHILD | Ledger transitions; collection bound; pending pause; unresolved blocks continuation | §7.3 |
| UT-CKPT | Schema; revisions; digests; `unverified_since`; restore context content | §8 |
| UT-WAKE | Every transition of §9.1; schedule and backoff; the 8-day bound; cancellation through the ledger and SIGTERM; orphaned by pid, start time and boot id | §9.1–9.2 |
| UT-DISPATCH | The write-ahead record; kill points before the record, after it, after the send, and before the acknowledgement; marker search; dedupe by `dispatch_id` and by `<task>@<rev>`; never a resend | §9.3 |
| UT-CTRL | Each control and invalidator, at each wake state; precedence; authority limits | §10 |
| IT-ACT-C / IT-ACT-X | Install alone in a fixture home; first ordinary prompt; context injected; revision recorded; first decision; disable; configuration byte-identical to before | R5p-01 |
| IT-MEAS-C / IT-MEAS-X | Every measurement point of §6.5 fires once in scripted sessions | R5p-02 |
| IT-HELPER | The helper survives the parent's exit (`setsid`); a second helper exits on the lock; cancel within 60 s; logs contain no token | §9.2 |
| IT-RESUME-C / IT-RESUME-X | Resume targets the recorded id while a more recent unrelated session exists; a different id at `init` is killed and held; a busy writer means wait | §9.3–9.4 |
| IT-CKPT-CRASH | `kill -9` during a checkpoint save, at every step | The previous revision stays intact |
| E2E-A1-C / E2E-A1-X | R5p-A1 in fixtures, with an armed wake disarmed by `disable` | Pass |
| E2E-A2 … E2E-A9 (C and X) | R5p-A2 … R5p-A9 as specified. A4: a five-hour reset with the weekly window still blocking; a cached observation; a window that blocked now absent; a failed refresh; a fresh reading clearing both; an unrelated bucket. A6: two wakes; a helper killed around dispatch; a missing acknowledgement; a hard rejection mid-step; a stopped sandbox (new boot id); a native wait armed. A7: each control racing a wake. | At most one accepted continuation; holds shown; stale execution blocked |
| PKG-5 | Each rendered bundle runs with `python3 -I` on 3.11, 3.12 and 3.14, from its own `runtime/`; no third-party import; wheel package data present | Clean |
| SA-5 | Static audit: no forbidden method, flag or command (fact 3, §9.3, §10.3); no credential file read; no network module in the runtime; no Git write; no `sbx` or `docker` | Clean |
| DOC-5 | Every command and option named in the skill texts and the document exists, phase by phase | Clean |

### 14.4 Verification split

| Requirement | Fixture (mine) | Only your runs |
|---|---|---|
| R5p-01 | Installation, preservation, activation and disable in fake homes; hook contracts | Real hook loading and trust; the plugin at local scope; sbx telemetry preserved (L-X1, L-X5, L-C1, L-C7) |
| R5p-02, 03 | Parsing, applicability and gaps with the documented shapes | Real fields and freshness for your sign-ins (F-X1, F-C1, F-C2, L-X1, L-C1) |
| R5p-04, 05 | Policy, enforcement and children, with the fake agent | A real agent following the skill in reduced and drain bands (L-X2, L-C2) |
| R5p-06 … 09 | Checkpoints, wakes, delivery, races and controls, with the test clock | Real delivery into the bound session; the helper surviving the CLI; non-billable rechecks; a stopped sandbox (F-X3 … F-X5, F-C3, F-C4, L-X3 … L-X7, L-C3 … L-C8) |

### 14.5 Hand-over report (Phase 12)

- **Python.** Per component, interpreter and test ID: results of the unit, integration and E2E tests, plus SA-5, PKG-5 and DOC-5.
- **No Swift, and no host–monitor check:** R5p has neither.
- **Granted requests.** RQ-1 and RQ-2 results, if granted.
- **Known gaps and remaining Assumptions,** listed apart.
- **Your procedures.** Appendix A updated to the delivered commands, with any changes since this revision highlighted.

---

## 15. Risks and assumptions

| # | Item | Kind | Handling |
|---|---|---|---|
| K1 | Your university Claude sign-in may lack status-line `rate_limits`, the `/usage` report, or both | Assumption (F-C1, F-C2) | Claude becomes manual recovery only, or partial. Reported honestly as partial coverage. |
| K2 | A `/usage` probe could start a model request, or a cached result could be indistinguishable from a fresh one | Assumption (F-C2) | Probe disabled (`claude.usage_probe = off`); Claude manual-only for rechecks after a reset |
| K3 | Codex hooks may run inside the tool sandbox without network | Assumption (F-X2) | Readings and the helper both need hooks to have network. If F-X2 shows they have none, Codex falls back to manual recovery only, with readings limited to what can be reached. Spool mode still covers store writes. |
| K4 | Your Codex TUI may not run on the daemon, so there is no live delivery while it is open | Assumption (F-X3) | The wake waits while the TUI holds the thread, and continues after you exit; status explains this |
| K5 | The format of `~/.claude/sessions/*.json` is undocumented and can change | Risk | Read-only; any parse failure means "not quiescent", and the wake holds. Process scan and transcript quiet period as second signals. |
| K6 | Codex hooks left untrusted | Risk | `qm doctor` and the activation context report it; nothing runs half-activated |
| K7 | Stop-hook loops | Risk | Yield records; 3-block bound; Claude's cap of 8; your interrupt always wins |
| K8 | The model ignores step-sizing instructions | Risk | Hooks enforce launches, stopping and suspension (D5); every decision is journalled for audit |
| K9 | Clock jumps, sleep or a missing time-zone database | Risk | Wall-clock rechecks after each chunk; `zoneinfo` falls back to UTC with an explicit label |
| K10 | Several sessions in one project | Risk | One task per session; overlap holds the wake (§9.4, check 6) |
| K11 | Provider CLI upgrades | Risk | Versions recorded per session; `qm doctor` warns beyond the tested 2.1.332 and 0.172.0 |
| K12 | Messaging tokens or other secrets reaching logs | Risk | The helper drops identity variables; redaction; SA-5 |
| K13 | The runtime's own token overhead | Risk | Context of at most 1,500 characters per injection; the full policy lives in the skill text, loaded once |
| K14 | A blocked cron fire shows a line in the conversation every 10 minutes | Accepted | Short text with the next check (`suppressOriginalPrompt`); it also serves R5p-09's exposure |
| K15 | A native wait or goal overlaps our wake | Risk | §9.6 rules; holds rather than double delivery (E2E-A6) |

---

## 16. Out of scope

Out of scope here, as later ORBITAL work:
- a continuously running supervisor, a central scheduler or a database;
- cross-agent quota allocation; the cockpit; remote control;
- any bridge integration (§18);
- buying capacity or redeeming resets;
- macOS-specific behaviour (the sandboxes are Linux);
- a permanent test suite (only on request).

---

## 17. Definition of done

- [ ] This revision approved; D1–D21 decided; RQ-1 and RQ-2 granted or declined.
- [ ] Phase F records received; the plan revised accordingly (revision 2).
- [ ] Phases 1–9 committed in order, with their gates passed.
- [ ] The matrix passes on 3.14, 3.11 and 3.12, with deterministic acceptance for each skill independently.
- [ ] Documents reviewed; the hand-over recorded in this plan.
- [ ] Your Stage L records received. Full R5p support is declared per provider only with live activation, a real observation, reduced-band work, a proactive pause and one exact-session continuation. Otherwise the partial coverage is named.

---

## 18. Forward compatibility with R1a–R4

| Later need | Provided now | Added later without rework |
|---|---|---|
| R1a session selection | Continuation binds to the recorded session id and never selects by recency; a selection change invalidates the wake | The host's authoritative selection replaces the per-project overlap check (check 6) |
| R2 authoritative task outcome | Task completion is the agent's statement, journalled | Within a delegated task (`ORBITAL_TASK_ID` present), the skill arms no wake of its own and reports through R2 events; R2's result settles the task |
| R3 separation of quota from context | Quota readings, context readings and token samples are separate types | The usage panels read the same store |
| R4 control ownership | Owner (`agent` or `operator`), takeover and release are recorded per task | Mapped to R4's writer ownership |
| R1a "never append a turn to recover" | Never violated: a continuation is a new authorized step, never a recovery of a result | Bridge-launched turns (`ORBITAL_DISPATCH_ID`) are manual-only for wakes |

---

## 19. Revision history

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-11-30 | Initial plan for your review |

---

## Appendix A. Your verification procedures

These are elaborated procedures for O-2: the exact commands, what to observe, and a record per case.
- **Phase F (A.2)** uses only today's CLIs and can run as soon as you approve it.
- **Stage L (A.3)** uses the planned `qm` interface. Phase 12 finalizes those commands against the delivered code and marks any change.

### A.1 Conventions and record

- **Working directories.** Phase F works in `export QMF=$HOME/qm-feasibility`, and Stage L in `export QME=$HOME/qm-evidence`. Each case has its own subdirectory.
- **Times.** Note every time with `date -Is` (ISO with offset), and record the sandbox's `TZ`.
- **No credentials.** Never paste a credential. If an output contains an account id or an email, record only "present".
- **Cost.** Use short, ordinary prompts. No step in this appendix sends a prompt only to refresh quota.
- **What to send back:** the filled records, plus a tar of each case directory. Exclude everything under `~/.claude/` and `$CODEX_HOME`, except the files a step names explicitly.

Record template (copy one per case):

```
Case:                     Date/time (date -Is):              Sandbox / TZ:
CLI and version:          Sign-in type:                      Invocation (TUI · exec · interactive · -p):
Skill revision installed / loaded (Stage L):                 Settings overrides (Stage L):
Commands run, as given or with deviations:
Observed windows (id · used % · resets at, local time with zone · source · freshness):
Observed decision / band / wake owner / wake states (Stage L):
Session or thread id before → after:
Result (pass · fail · partial · unsupported):                Notes:
```

### A.2 Phase F probes

**Claude probes.** Run these in your Claude sandbox, with the university sign-in.

**F-C1 · Status-line `rate_limits` in an interactive session.** Settles fact 11 for your sign-in (D6).

```bash
export QMF=$HOME/qm-feasibility; mkdir -p "$QMF/f-c1"; cd "$QMF/f-c1"; git init -q
claude --version | tee version.txt
jq -r '.statusLine.command // ""' ~/.claude/settings.json > orig-statusline.txt
cat > capture.sh <<'EOF'
#!/bin/sh
d="$HOME/qm-feasibility/f-c1"; f="$d/sl-$(date +%s%N).json"
cat > "$f"
cmd=$(cat "$d/orig-statusline.txt")
[ -n "$cmd" ] && exec sh -c "$cmd" < "$f"
exit 0
EOF
chmod +x capture.sh
claude --settings "{\"statusLine\":{\"type\":\"command\",\"command\":\"$QMF/f-c1/capture.sh\"}}"
```

In the session:
1. Wait 5 s.
2. Type `Reply with the single word ready.`
3. Type `/usage` and copy the plan bars and their reset times.
4. `/exit`.

Then:

```bash
ls "$QMF"/f-c1/sl-*.json | wc -l
for f in $(ls "$QMF"/f-c1/sl-*.json | head -n 1; ls "$QMF"/f-c1/sl-*.json | tail -n 2); do
  jq -c '{version, session_id, model: .model.id, rate_limits, api_ms: .cost.total_api_duration_ms}' "$f"; done
jq -r '.rate_limits // {} | to_entries[] | "\(.key) used=\(.value.used_percentage) resets_at=\(.value.resets_at)"' "$(ls "$QMF"/f-c1/sl-*.json | tail -n 1)"
# for each resets_at value:  date -d @<resets_at>
```

**Observe:**
- whether `rate_limits` is absent before the first response and present after it;
- which windows appear, with their values and reset times;
- whether they agree with the `/usage` bars.

Your existing status line kept working through `capture.sh`.

**F-C2 · The `/usage` probe in print mode.** Settles fact 13: no model request, the report's values, and the cached marker (D6, K2).

```bash
mkdir -p "$QMF/f-c2"; cd "$QMF/f-c2"; date -Is > t0.txt
claude -p "/usage" --output-format stream-json --verbose --no-session-persistence > run1.jsonl 2> run1.err; echo "exit=$?" | tee run1.exit
jq -c '.. | objects | select(has("usage_report")) | .usage_report.rate_limits' run1.jsonl
jq -c 'select(.type=="result") | {subtype, is_error, num_turns, total_cost_usd, usage, modelUsage}' run1.jsonl
jq -r 'select(.type=="assistant") | .message.content[]? | select(.type=="text") | .text' run1.jsonl | head -n 40
for i in 2 3 4; do claude -p "/usage" --output-format stream-json --verbose --no-session-persistence > run$i.jsonl 2>&1; echo "run$i exit=$?"; done
for i in 2 3 4; do echo "== run$i"; jq -c '.. | objects | select(has("usage_report")) | .usage_report.rate_limits.limits' run$i.jsonl
  jq -r 'select(.type=="assistant") | .message.content[]? | select(.type=="text") | .text' run$i.jsonl | grep -i -E 'last-known|rate limited' ; done
claude -p "/usage" --output-format stream-json --verbose --no-session-persistence --settings '{"disableAllHooks":true}' > run5.jsonl 2>&1; echo "run5 exit=$?"
jq -c '.. | objects | select(has("usage_report")) | .usage_report.rate_limits.limits' run5.jsonl
```

**Observe:**
- whether `usage_report.rate_limits.limits` is present and not `null`, with each row's `kind`, `percent`, `resets_at`, `severity` and `is_active`;
- in the result line: `num_turns`, `total_cost_usd` and the `usage` tokens (zero tokens means no model request);
- in runs 2–4: any "last-known" or "rate limited" text, and whether the structured report differs when it appears;
- whether run 5 works with hooks disabled;
- whether the percentages agree with F-C1 (whether `session` equals `five_hour`, and `weekly_all` equals `seven_day`).

**F-C3 · A blocked scheduled fire costs nothing.** Settles fact 17 and D20.

```bash
mkdir -p "$QMF/f-c3"; cd "$QMF/f-c3"; git init -q
cat > gate.py <<'EOF'
import json, os, sys, time
d = json.load(sys.stdin)
with open(os.path.expanduser("~/qm-feasibility/f-c3/gate-log.jsonl"), "a") as f:
    f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "prompt": d.get("prompt", "")[:120],
                        "session_id": d.get("session_id")}) + "\n")
if "QM-PROBE" in d.get("prompt", ""):
    print(json.dumps({"decision": "block", "reason": "qm F-C3: scheduled fire blocked before the model",
                      "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}}))
EOF
printf '{"hooks":{"UserPromptSubmit":[{"hooks":[{"type":"command","command":"python3 %s/gate.py","timeout":30}]}]}}\n' "$QMF/f-c3" > f-c3-settings.json
claude --settings ./f-c3-settings.json
```

In the session:
1. Type `Use the CronCreate tool to schedule a recurring task with cron expression */2 * * * * and the prompt "QM-PROBE fire". Then reply with the word scheduled.`
2. Run `/usage` and note the Session block's cost.
3. Wait 8 minutes without typing, and note the block lines that appear.
4. Run `/usage` again and note the cost.
5. Type `Use CronList, then CronDelete every task you created. Reply done.`
6. `/exit`.

Then: `cat gate-log.jsonl`.

**Observe:**
- the number of `QM-PROBE` fires logged;
- the block lines shown;
- no assistant message after any fire;
- the session cost unchanged between steps 2 and 4.

**F-C4 · Exact resume and the running-session file.** Settles facts 19–20 (S4, K5).

In terminal A:

```bash
mkdir -p "$QMF/f-c4"; cd "$QMF/f-c4"; git init -q; claude
```

In session A, type `Remember the code word BLUE-HERON-42 for later. Reply ok.`, then leave the session idle and copy its id from `/status`.

In terminal B:

```bash
cd "$QMF/f-c4"; S=<session id of A>
jq -c '{pid, sessionId, kind, status, cwd, version}' ~/.claude/sessions/*.json | tee registry-open.txt
claude -p "Reply ok." > newer.txt                      # a more recent, unrelated session in the same directory
# optional, while A is still open: creates a second writer on this scratch session
claude -p --resume "$S" --output-format stream-json --verbose "What code word did I give you? Reply with it only." > while-open.jsonl 2>&1; echo "exit=$?"
jq -c 'select(.type=="system" and .subtype=="init") | {session_id}' while-open.jsonl; jq -r 'select(.type=="result") | .result' while-open.jsonl
```

Exit A with `/exit`. Then in terminal B:

```bash
jq -c '{pid, sessionId, status}' ~/.claude/sessions/*.json | tee registry-closed.txt
claude -p --resume "$S" --output-format stream-json --verbose "What code word did I give you? Reply with it only." > after-exit.jsonl 2>&1; echo "exit=$?"
jq -c 'select(.type=="system" and .subtype=="init") | {session_id, permissionMode}' after-exit.jsonl; jq -r 'select(.type=="result") | .result' after-exit.jsonl
```

**Observe:**
- the registry's `status` while A is idle, and that A's file disappears on exit;
- what the optional resume while A is open did: refused, attached, a copy, or a second writer;
- after exit: `init.session_id` equals S, and the code word is recalled;
- the reported permission mode.

**Codex probes.** Run these in your Codex sandbox, with the intended ChatGPT sign-in. First create the probe client:

```bash
export QMF=$HOME/qm-feasibility; mkdir -p "$QMF"; cd "$QMF"; codex --version | tee version.txt
cat > "$QMF/rpc.py" <<'EOF'
# usage: [QM_LINGER=<s>] python3 rpc.py [--proxy] METHOD JSON_PARAMS [METHOD JSON_PARAMS ...]
import json, os, queue, subprocess, sys, threading, time
args = sys.argv[1:]
proxy = args[:1] == ["--proxy"]
args = args[1:] if proxy else args
cmd = ["codex", "app-server", "proxy"] if proxy else ["codex", "app-server", "--listen", "stdio://"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
lines = queue.Queue()
def pump():
    for line in p.stdout:
        lines.put(line)
threading.Thread(target=pump, daemon=True).start()
def send(m):
    p.stdin.write(json.dumps(m) + "\n"); p.stdin.flush()
def read_until(match, timeout):
    end = time.time() + timeout
    while time.time() < end:
        try:
            raw = lines.get(timeout=max(0.1, end - time.time()))
        except queue.Empty:
            break
        try:
            m = json.loads(raw)
        except ValueError:
            print("RAW", raw.rstrip()[:400], flush=True); continue
        if match(m):
            return m
        print("NOTIFY", json.dumps(m)[:400], flush=True)
    return {"error": "timeout"}
send({"method": "initialize", "id": 0, "params": {"clientInfo": {"name": "qm_probe", "title": "quota probe", "version": "0"}}})
print("INIT", json.dumps(read_until(lambda m: m.get("id") == 0, 60))[:400], flush=True)
send({"method": "initialized"})
for n, (method, params) in enumerate(zip(args[::2], args[1::2]), start=1):
    send({"method": method, "id": n, "params": json.loads(params)})
    print("RESULT", method, json.dumps(read_until(lambda m, n=n: m.get("id") == n, 60), indent=1)[:8000], flush=True)
linger = float(os.environ.get("QM_LINGER", "0"))
if linger:
    print("LINGER", json.dumps(read_until(lambda m: m.get("method") == "turn/completed", linger))[:800], flush=True)
p.terminate()
EOF
```

**F-X1 · Rate limits for your sign-in.** Settles fact 1 (D7).

```bash
mkdir -p "$QMF/f-x1"; cd "$QMF/f-x1"; git init -q; date -Is > t0.txt
python3 "$QMF/rpc.py" account/rateLimits/read '{"excludeResetCreditDetails": true}' | tee read1.txt
codex exec --json "Reply with the single word ok." > turn.jsonl; tail -n 1 turn.jsonl
python3 "$QMF/rpc.py" account/rateLimits/read '{"excludeResetCreditDetails": true}' | tee read2.txt
# for each resetsAt:  date -d @<resetsAt>
```

**Observe:**
- every bucket id, with its `limitName`, `normalModelSlug` and `planType`;
- `primary` and `secondary` windows: `usedPercent`, `windowDurationMins` and `resetsAt`;
- `rateLimitReachedType` and `ordinaryUsageAllowed`;
- the change between reads 1 and 2;
- the duration of each read.

**F-X2 · Hooks run outside the tool sandbox and have network.** Settles fact 8 (K3, D21).

```bash
mkdir -p "$QMF/f-x2/.codex"; cd "$QMF/f-x2"; git init -q
cat > .codex/hooks.json <<EOF
{"hooks": {
 "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 $QMF/rpc.py account/rateLimits/read '{}' > $QMF/f-x2/hook-read.txt 2>&1", "timeout": 60}]}],
 "Stop": [{"hooks": [{"type": "command", "command": "sh -c 'date -Is >> $QMF/f-x2/stop-ran.txt; echo {}'", "timeout": 10}]}]}}
EOF
codex
```

In the TUI:
1. Trust the project when asked.
2. Open `/hooks` and trust the two hooks.
3. Run `/status` and note the sandbox and approval modes.
4. Type `Run this shell command and show its output: python3 ~/qm-feasibility/rpc.py account/rateLimits/read '{}' | head -n 20`.
5. `/exit`.

Then: `head -n 20 hook-read.txt; cat stop-ran.txt`.

**Observe:**
- whether the hook's read succeeded, which means the hook has network;
- whether the model's own shell command succeeded or was blocked;
- the modes from step 3.

**F-X3 · Does the TUI run on the shared daemon?** Settles fact 7 (K4).

Keep a `codex` TUI open and idle in `$QMF/f-x2` after one prompt (`Reply ok.`), and note its session id from `/status`. In a second terminal:

```bash
mkdir -p "$QMF/f-x3"; cd "$QMF/f-x3"; T=<session id>
codex app-server daemon version | tee daemon-version.json
python3 "$QMF/rpc.py" --proxy thread/loaded/list '{}' "thread/read" "{\"threadId\":\"$T\"}" | tee proxy.txt
```

**Observe:**
- whether the daemon runs;
- whether `thread/loaded/list` contains T, and T's status (`idle`?).

**F-X4 · Delivery with `clientUserMessageId`.** Settles fact 5. Only if F-X3 showed T on the daemon; otherwise exit the TUI first, and drop `--proxy` below.

```bash
cd "$QMF/f-x3"
QM_LINGER=90 python3 "$QMF/rpc.py" --proxy thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" turn/start "{\"threadId\":\"$T\",\"clientUserMessageId\":\"qm-f-x4-0001\",\"input\":[{\"type\":\"text\",\"text\":\"Reply with the single word ACK.\"}]}" | tee start.txt
python3 "$QMF/rpc.py" --proxy thread/items/list "{\"threadId\":\"$T\",\"sortDirection\":\"desc\",\"limit\":6}" | tee items.txt
```

**Observe:**
- `turn/started` and `turn/completed` (the LINGER line) arriving;
- whether the open TUI showed the turn;
- whether a `userMessage` item carries `clientId: "qm-f-x4-0001"`.

**F-X5 · `codex exec resume` targets the exact thread.** Settles fact 7 (S2).

In `$QMF/f-x2`, start `codex`, type `Remember the code word AMBER-FALCON-7 for later. Reply ok.`, copy the id from `/status`, and `/exit`. Then:

```bash
cd "$QMF/f-x2"; T=<that id>
codex exec --json "Reply ok." > newer.jsonl                 # a more recent, unrelated session in the same directory
codex exec resume "$T" --json "What code word did I give you? Reply with it only." > resume.jsonl; echo "exit=$?"
jq -c 'select(.type=="thread.started")' resume.jsonl; jq -c 'select(.type=="item.completed") | .item | select(.type=="agent_message") | .text' resume.jsonl
cat stop-ran.txt
```

**Observe:**
- `thread.started.thread_id` equals T;
- the code word is recalled;
- the project hooks ran in exec (a new line in `stop-ran.txt`).

**F-X6 · Native goals and our Stop hook.** Settles fact 6 (D15).

```bash
mkdir -p "$QMF/f-x6/.codex"; cd "$QMF/f-x6"; git init -q
cat > prompt.sh <<'EOF'
#!/bin/sh
f="$HOME/qm-feasibility/f-x6/prompts.jsonl"; cat >> "$f"; echo >> "$f"
EOF
cat > stop.sh <<'EOF'
#!/bin/sh
cat > /dev/null
printf '%s\n' '{"continue": false, "stopReason": "qm F-X6 stop"}'
EOF
chmod +x prompt.sh stop.sh
cat > .codex/hooks.json <<EOF
{"hooks": {
 "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "$QMF/f-x6/prompt.sh", "timeout": 10}]}],
 "Stop": [{"hooks": [{"type": "command", "command": "$QMF/f-x6/stop.sh", "timeout": 10}]}]}}
EOF
codex
```

In the TUI:
1. Trust the project and the hooks.
2. Type `/goal Create three files a.txt, b.txt and c.txt, one per turn, each containing its own name.`
3. Watch for 3 minutes.
4. `/goal clear`, then `/exit`.

Then: `ls; wc -l prompts.jsonl`.

**Observe:**
- whether goal continuation stopped after the first turn (`continue: false` honoured);
- whether `UserPromptSubmit` fired for goal turns;
- the goal status shown.

### A.3 Stage L cases (planned commands; finalized in Phase 12)

Install each skill alone, with the bridge stopped and the other agent offline. Project = a real repository of yours with a small, safe task. Below, `qm` means the launcher path that `install` prints, which `doctor` shows again. From a terminal it runs the same runtime the agent uses.

**Codex:**

```bash
cd <ORBITAL checkout at the hand-over commit>
python3 -m orbital_core.quota install --agent codex --project <project> --recovery auto
python3 -m orbital_core.quota doctor --agent codex --project <project> | tee $QME/install-codex.txt
cd <project>; codex      # /hooks: trust every quota-management hook; /skills: quota-management listed
```

| Case | Covers | Steps and expected observations |
|---|---|---|
| L-X1 | A1, A8, RC activation and observation (TUI) | 1. In the TUI, an ordinary prompt with no mention of quota, for example "Add a unit test for `<function>` and make it pass".<br>2. Afterwards, in a second terminal: `qm status --json`, `qm inspect`, `qm journal --last 10`.<br>Expect: loaded revision equal to the installed one; task opened; readings with every §6.1 field from `codex.rateLimits.read`, fresh; the first decision recorded. |
| L-X2 | RC reduced band | From `qm status`, note *u*, the used % of the limiting window. Run `qm settings set reduced_at <u−1> drain_at <u+20> suspend_at <u+25>`, then give a task with three independent parts and ask for subagents.<br>Expect: at most 2 concurrent children (`spawn denied: reduced cap` in the journal); the parent keeps working; the task completes. |
| L-X3 | RC proactive pause; A8 wake owner | `qm settings set suspend_at <u+1> drain_at <u> reduced_at <u−1> wake.min_backoff_s 60`. First prompt: "Remember the code word AMBER-FALCON-7." Then give a multi-step task that ends by printing that code word.<br>Expect: once the reading reaches the threshold, `qm pause` runs; the agent reports the expected wake and next check with zone; `qm wake status` shows owner `helper` and a live pid; no further turns. |
| L-X4 | A5, RC exact-session continuation | Continuing L-X3:<br>1. `/exit` the TUI.<br>2. In the project, `codex exec "Reply ok."` (a more recent, unrelated session).<br>3. `qm settings set suspend_at 95`.<br>4. Wait at most 3 min.<br>Expect: the journal shows the recheck, eligibility and dispatch by `codex exec resume <T>`; the same thread id (`qm wake status`, the helper log); the next step completes and the code word is printed, with no prompt from you. |
| L-X5 | A1 disable and preservation | Arm a new pause, as in L-X3. Then `python3 -m orbital_core.quota disable --agent codex --project <project>`.<br>Expect: `qm wake status` cancelled, the helper gone; `qm doctor` shows `$CODEX_HOME/hooks.json` and `config.toml` unchanged apart from the documented block. Then `remove`, and check the backups are restored. |
| L-X6 | A8 headless invocation | L-X1 and L-X3 with `codex exec "<task>"` instead of the TUI |
| L-X7 (optional) | A6 stopped sandbox | With a wake armed: stop and start the Codex sandbox (your P4), then start `codex` in the project.<br>Expect: the first context shows the orphaned task once; nothing continues automatically; `qm resume` works afterwards. |

**Claude Code:**

```bash
cd <ORBITAL checkout at the hand-over commit>
python3 -m orbital_core.quota install --agent claude --project <project> --recovery auto --apply
python3 -m orbital_core.quota doctor --agent claude --project <project> | tee $QME/install-claude.txt
```

| Case | Covers | Steps and expected observations |
|---|---|---|
| L-C1 | A1, A8, RC activation and observation (interactive) | `claude` in the project; an ordinary prompt; then `qm status --json`, `qm inspect`.<br>Expect: plugin hooks fired; revision recorded; readings from `claude.statusline` (if F-C1 found them) and from `claude.usage_probe` (if F-C2 passed); the sbx telemetry still forwarded: the desktop app shows model and context, and `${TMPDIR:-/tmp}/sbx-agent-hook/` shows activity. |
| L-C2 | RC reduced band | As L-X2, interactive |
| L-C3 | RC proactive pause; F-C3 live | As L-X3.<br>Expect: `qm pause` prints the `CronCreate` arguments; `CronList` shows the cron; every 10 min a short blocked line with the next check appears; the session cost is unchanged across blocked fires. |
| L-C4 | Attached continuation | Keep the session open. `qm settings set suspend_at 95`.<br>Expect: the next fire passes the gate (fresh probe), and one continuation runs in the same session; the code word is recalled; the agent deletes the cron. |
| L-C5 | A5 detached continuation | Pause again, then `/exit`. `claude -p "Reply ok."` in the project (more recent, unrelated). `qm settings set suspend_at 95`.<br>Expect: `SessionEnd` handed the wake to the helper; the helper resumes the recorded id with `claude -p --resume <S>`; `init` shows S; the code word is recalled; the next step completes. |
| L-C6 | A8 headless `-p` | `claude -p "<multi-step task>"` with the L-X3 thresholds.<br>Expect: the pause arms the helper; after `suspend_at 95`, a `-p --resume` continuation of the same session. |
| L-C7 | A1 disable and preservation | Arm a pause, then `disable`.<br>Expect: the wake cancelled; the next cron fire blocked; `.claude/settings.local.json` `statusLine` restored exactly; `~/.claude/settings.json` hooks and status line unchanged; then `remove`. |
| L-C8 (optional) | A6 stopped sandbox | As L-X7, in the Claude sandbox |

If F-C2 fails, record L-C4 … L-C6 as **manual recovery only (partial)**. Follow the printed manual action instead, and note it.
