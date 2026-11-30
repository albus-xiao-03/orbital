# R5p Implementation Plan — quota-management skills for Codex CLI and Claude Code

> **Status:** Revision 2, **awaiting your review**. Nothing is implemented. You authorized this revision only (2026-11-30). Implementation approval, every live provider run, every installation change, and the pending requests RQ-1 and RQ-2 remain separate decisions of yours.
> **Implements:** `specs/R5p.md` (R5p-01 … R5p-09, acceptance R5p-A1 … R5p-A9, release criterion) · **Builds on:** no ORBITAL code; R5p runs with the bridge stopped and detects a bridge-owned writer (§18) · **Governed by:** `CONSTRICTION.md`, which overrides this plan, every decision in it and every permission recorded in it.
> **Branch:** `feature/dynamic-workload`. Revision 1 was reviewed at `36f3587`. Before this revision, the local branch, your host clone and `origin` all pointed at `36f3587`, so there were no later edits of yours to carry over (§3.3). For R5p only, the spec's `feature/dynamic-load` reads as this branch (O-1).
> **Inputs:** `specs/R5p.md`; your review of Revision 1 (21 findings, restated in §1.2); the environment record `.tmp/r5p/setup-20261130/environment.md`; provider documentation, help texts and the offline app-server schema under `.tmp/r5p/plan-20261130/` and `.tmp/r5p/setup-20261130/reference/` (§2.3).
>
> **Labels used throughout:**
> - **Doc** — documented provider behaviour, cited as a fact C1 … C17 (Claude Code) or X1 … X16 (Codex) in §2.3.
> - **Assumption (F-…)** — not yet established; the named Phase F run of yours settles it. §5.3 says which mode is affected if it fails.
> - **Choice** — my proposed implementation choice, recorded as a decision D1 … D30 (§5.5) for your approval.
> - **Operator decision** — settled by you (O-n, OD-n). **Yours (U-n)** — a decision still open for you (§5.6).
> - **Request** — a permission request, not granted.
> - **F-…** — a Phase F feasibility run you perform. **L-…** — a Stage L live acceptance run you perform. **E-…** — an optional experiment, kept apart from the copyable procedures.
>
> **Words used:**
> - *Skill*: one installed `quota-management` package for one CLI: instructions, hooks, the `qm` command and a pinned copy of the runtime.
> - *Runtime*: the Python package `orbital_core.quota`. *Runtime store*: its private state directory in the sandbox.
> - *Task*: your objective as the skill records it. *Step*: one bounded unit of work the agent admits through the policy.
> - *Checkpoint*: a numbered, atomically saved record of a task. *Wake*: one persisted, cancellable intent to continue one checkpoint once.
> - *Owner*: the single mechanism allowed to deliver a wake's continuation. *Standby*: a mechanism that may become owner only through a recorded handoff.
> - *Helper*: the one-shot process `qm wake run`. *Writer*: a CLI process that can append turns to a session. *Lease*: the record of which writer may start the next turn of a session (§9.4).
> - *Window*: a provider quota window. *Band*: the policy level a window's usage selects. *Point*: one percentage point of one window's allowance.
> - *Attached recovery*: continuation while the original CLI stays open. *Detached recovery*: continuation after it exits.
> - *Operator*: you.

## Contents

1. [Summary](#1-summary)
2. [Starting point](#2-starting-point)
3. [Compliance and permissions](#3-compliance-and-permissions)
4. [Requirements traceability](#4-requirements-traceability)
5. [Architecture and decisions](#5-architecture-and-decisions)
6. [Quota evidence](#6-quota-evidence)
7. [Workload policy](#7-workload-policy)
8. [Checkpoints](#8-checkpoints)
9. [Wakes and continuation](#9-wakes-and-continuation)
10. [Operator control](#10-operator-control)
11. [The two skills](#11-the-two-skills)
12. [Package layout](#12-package-layout)
13. [Implementation phases and commits](#13-implementation-phases-and-commits)
14. [Verification plan](#14-verification-plan)
15. [Risks](#15-risks)
16. [Out of scope](#16-out-of-scope)
17. [Definition of done](#17-definition-of-done)
18. [Forward compatibility and the bridge](#18-forward-compatibility-and-the-bridge)
19. [Revision history](#19-revision-history)
- [Appendix A. Your verification procedures](#appendix-a-your-verification-procedures)
- [Appendix B. Design walkthroughs](#appendix-b-design-walkthroughs)

---

## 1. Summary

You give Codex or Claude Code an ordinary development task and walk away. While a useful step fits, the agent keeps reasoning, implementing and verifying, and reduces concurrency as windows fill. It checkpoints before exhaustion. When capacity returns, it continues the exact unfinished task in the same conversation, and the skill proves that the continuation actually ran rather than merely reopened the right session.

- **Two skills, one pinned runtime.** Each skill is self-contained and works with the other agent offline and the bridge stopped. Codex gets a user-scope skill and user hooks gated per project. Claude Code gets a plugin at local scope plus a status-line wrapper. Hooks never run code from inside a project (§11.3).
- **Costs are per window.** Every estimate is an interval in points of one window. The decision has three outcomes: a step certainly fits, certainly crosses, or is uncertain. Uncertainty leads to a smaller step, never to a pause (§7.2–7.4). Readings, reservations and forecasts are aligned in time, so nothing is counted twice (§7.3).
- **Stops need evidence.** A turn may end only with completion, a supported reason or a grounded quota decision. The hooks pause by themselves at suspension, without an extra model turn (§7.6).
- **Children are reserved before launch** and reconciled with evidence (§7.7).
- **Wakes clear blockers affirmatively.** Each recorded blocker needs its own fresh, in-scope evidence before a wake is eligible. This applies to the helper, the session cron and provider-native waits alike (§9.1). An early pause is rechecked as soon as its cause can have cleared (§7.5).
- **A continuation counts as delivered only when the next action is observed.** Delivery passes five correlated stages, from the dispatch being attempted to the next action of the checkpoint being seen (§9.5). One writer owns each session, and the point at which your cancellation wins is defined (§9.4). Every interrupted transition has a recovery that never replays a turn (§9.7).
- **You keep authority.** Increases of authority come only from your terminal. Ambiguous events, copied markers and child messages cannot authorize anything. A pending approval after a headless resume reaches you instead of being answered (§10). Disabling the skill retires every wake before its gate goes away (§10.5).
- **Right-sized.** About 24 modules instead of 82. Each provider first gets one walking-skeleton phase that runs the whole path end to end, before the design expands (§12–13).
- **Verification.** I verify only with fixtures. All live runs are yours. Your Phase F probes are repaired and extended. Stage L gives each CLI an ordinary task without coaching, and reports coverage separately for Codex TUI, Codex exec, Claude interactive and Claude `-p` (Appendix A).

### 1.1 What changed in Revision 2

| Area | Revision 1 | Revision 2 |
|---|---|---|
| Cost model | One cost number applied to every window | A cost interval per window, with unit, denominator and reset period. Three outcomes; an exact 90.0 % boundary; spend limits banded only when convertible. |
| Time | Readings and in-flight work added without regard to time | Unobserved own spend, reservations and external burn are kept apart and aligned to the reading time. Integer quantization and staleness enter the bounds. |
| Early pause | Rechecked at the reset or with backoff | Rechecked on pokes (a child finishing, a reservation released, a new reading, a settings change) and every 10 min. Smaller pending steps are reconsidered. |
| Stopping | The Stop hook accepted any recorded yield, and asked the model to run `qm pause` | Yields need evidence. Bookkeeping-only turns are bounded. The hooks perform the pause themselves at suspension. |
| Children | A ledger fed by start and stop events | Atomic reservations before launch, binding, failed and simultaneous launches, late results, parking with evidence, and separated parent work |
| Wake clearance | The native wait passed our gate without evidence | One affirmative-clearance rule for every owner. `ordinaryUsageAllowed: null` and missing windows never clear a blocker. |
| Freshness | A changed `prompt_id` counted as a new reading | Only `cost.total_api_duration_ms` increasing marks a new response. Probe isolation, recursion guard, account check and cache classes are defined. |
| Delivery | `system/init`, `thread.started` or a marker in history acknowledged delivery | Five correlated stages; success is the observed next action |
| Writers | Quiescence by an idle snapshot or a quiet transcript | A per-session lease. A writer opening the session revokes a pending dispatch. Cancellation wins up to the admission compare-and-set, which requires no other live writer. Writers opened during a continuation stay stale until they reload. Attached and detached recovery are qualified separately. |
| Authority | Plain-words controls ran any command | Increases only from your terminal. Ambiguous sources can only reduce. Pending approvals are surfaced and never answered. |
| Disable | Cancelled wakes, then removed the gate | Retirement: the gate stays in a retiring mode until every restorable cron is gone or expired. A minimal sh gate fails closed on our own markers, and never on your prompts. |
| Recovery | Helper restart meant "uncertain" | A write-ahead intent and a recovery for each transition. A new dispatch follows only after a spawn error, or after a gate block proven to have run no model turn; everything else without proof of delivery is held. Before each dispatch the helper checks that our gate will run. The CLI never depends on the helper. |
| Installation | Global disable blocks and exact restores | Per-project registry with shared components counted. Your later edits are preserved. Linked worktrees, read-only skill folders and upgrades with pending wakes are covered. |
| Request spool | `$TMPDIR` spool assumed shared | The request travels on the `qm` command's own output, bound to its project, session, task, generation and tool event. Operator actions are excluded. The hooks run only manifest-verified code outside the project. |
| Checkpoints | Digests of dirty files | Staged and worktree content, deletions, renames, symlinks, bounded large files, unfinished tools, uncertain effects, and pre-compaction hooks that actually exist |
| Evidence | A tar of each case directory | An allowlisted `handover.json`, tested to leak no prompt, response, path or account data; retention defined |
| Size | 82 modules, 95 new files, about 156 commits | About 24 modules and 11 templates. Walking skeletons first. Commits per functional implementation, split by `initial:`, `change:` and `remove:`. |
| Runbooks | F-C3 blocked its own setup; L-X4 and L-C5 invalidated their own wakes | Repaired, decisive, correlated per run. Optional second-writer experiments are kept apart. Coverage is reported per surface. |

### 1.2 Review disposition

Each finding of your review, where the revision addresses it, and the test or observation that establishes the fix. Test IDs are in §14.3; F, L and E runs are in Appendix A.

| # | Finding | Revised sections | Established by |
|---|---|---|---|
| 1 | Calculate costs per window | §6.1, §7.1, §7.2, §7.4, D12 | UT-COST, UT-ADMIT: the 50 % / 88 % case, the 90.0 boundary, spend-limit conversion. E2E-A9-C/X. |
| 2 | Align readings and reservations in time | §7.3, §7.4 | UT-ALIGN: a child finishing before the next read; no double counting; deltas polluted by unrelated work; integer quantization; stale readings |
| 3 | Reassess an early pause when its cause clears | §7.5, §9.2, §9.3, D23 | UT-REASSESS; E2E-REASSESS-C/X (a child finishes, a reservation is released, a threshold is raised; latency bounds); L-4 (policy eligibility) |
| 4 | Require evidence of progress or a legitimate stop | §7.6, §11.5, §11.6, D24 | UT-PROGRESS; E2E-A9-C/X (a status message fails); E2E-STOP (an unsupported `blocked`); E2E-HARD (suspension with no extra turn); L-2 and L-3 per surface |
| 5 | Make child admission and draining reliable | §7.7, D13 | UT-CHILD (atomic reservation, failed and simultaneous launches, late and cancelled children, parking evidence, separation); E2E-A3-C/X |
| 6 | Clear every recorded blocker affirmatively | §9.1, §9.8, §6.4 | UT-BLOCKER (`false` → `null` → `true`; a five-hour reset with the weekly reading missing; throttling; auth versus billing); E2E-A4-C/X; walkthrough B.2 |
| 7 | Prove freshness and scope | §6.1–6.3, D6, D7 | UT-FRESH (a `prompt_id` change, a redraw or an elapsed reset is not fresh); UT-PROBE (isolation, recursion, account, cache classes); F-C1, F-C2, F-X1 |
| 8 | Prove delivery of the specific continuation | §9.5, D10 | UT-STAGES; E2E-A5-C/X, E2E-A6-C/X; F-C5, F-X4, F-X5 |
| 9 | Prove one writer owns dispatch | §9.3, §9.4, D22 | UT-LEASE; E2E-RACE-C/X; walkthrough B.3; F-C4, F-X3, F-X4; optional E-C1, E-X1 |
| 10 | Preserve operator authority and permissions | §9.6, §10.2, §10.4, D17 | UT-REVAL, UT-AUTH (ambiguous events, copied markers, child messages); E2E-APPROVAL-C/X; F-C5; L-7 |
| 11 | Retire wakes before removing their gate | §10.5, §9.8, §11.5, §11.6, D26 | UT-RETIRE (disable with a bound cron, a cron restored on resume, hook failure and timeout); E2E-A1-C/X; L-9 |
| 12 | Recover interrupted state transitions | §9.7, D25 | UT-RECOVER (a kill at every transition); IT-CRASH; E2E-A6-C/X |
| 13 | Isolate installations by project | §11.1–11.3, D27 | UT-ISO, IT-ISO-C/X (projects A and B; your local status line; your later edits; re-enable; read-only skill folder; linked worktree; upgrade with a waiting wake); L-10 |
| 14 | Constrain the request spool | §11.3, §11.4, D21 | UT-REQ (binding, allowed operations, rejections); SA-5 (no project-local code run by a hook); F-X2 (tool output reaches the hook; whether `$TMPDIR` is shared) |
| 15 | Checkpoint real work accurately | §8.1–8.5, D14 | UT-SNAP (staged and worktree content, deletions, renames, symlinks, large files, bounds); UT-CKPT (unfinished tools, uncertain effects); E2E-A3-C/X, E2E-A6-C/X |
| 16 | Minimize private evidence | §11.8, §11.10, A.1, D28 | UT-PRIV (redaction, retention); the offline test of `handover.py` during planning, where no planted secret leaked (§3.3) |
| 17 | Right-size the preview | §12, §13, §18, D29, D30 | PKG-5; skeleton gates E2E-SKEL-X and E2E-SKEL-C; UT-BRIDGE (a bridge-owned writer is detected) |
| 18 | Repair F-C2 and F-C3 | A.2 (F-C2, F-C3) | The repaired procedures: created and fired cron identified; a no-model-request check that does not rely on zero tokens; four cache classes. The gate was tested offline. |
| 19 | Repair L-X4 and L-C5 | A.3 (L-4, L-5) | L-4 (exact session, fresh marker, concrete action, a labelled trigger with a valid recheck path) and L-5 (cancellation by your selection), run separately |
| 20 | Make the runbooks produce decisive results | A.1–A.3 | The offline tests of the toolkit: `rpc.py` exit paths 0/2/3/4/64, pagination, turn linger; hook-log privacy; per-run directories; budgets; restore steps |
| 21 | Test the behaviour without coaching | A.3 (L-2, L-3), §14.3, §14.4 | L-2 and L-3 on each surface; E2E-A9-C/X (89 % + 0.5 and + 2 points), E2E-A3-C/X, E2E-CYCLE, E2E-HUMAN-C/X, E2E-APPROVAL-C/X; coverage reported per surface |

---

## 2. Starting point

### 2.1 Project state on 2026-11-30

- **Branch.** `feature/dynamic-workload` at `36f3587` (Revision 1 of this plan), clean. Revision 1 was itself based on `0bca944`, which is `origin/dev/advance` plus the R5p spec.
- **Earlier requirements.** R1 is implemented in `orbital_core.bridges`. R1a–R4 have revision-2 plans and no code here.
- **Environment** (`.tmp/r5p/setup-20261130/environment.md`): `.venv` with Python 3.14.10, ruff 0.17.6, mypy 2.4.1, pytest 9.2.0; uv Python 3.11.18 and 3.12.16; Codex CLI 0.172.0, logged out; Claude Code 2.1.332.
- **Sandbox facts.** `~/.claude/skills` is a read-only mount. `~/.claude/settings.json` carries the sbx telemetry hooks and status line, which must be preserved. There is no cron, systemd or inotify; `setsid`, `flock` and `timeout` exist.

### 2.2 What R5p uses from earlier work

| Item | Used for |
|---|---|
| R1a OD-4 (2026-11-29): refresh quota after a reset only from a documented non-billable source; otherwise show the last reading as stale; never start a paid turn to refresh | The "operator's existing decision" that R5p-09 cites (§6.4, §9.1). The decision register stays unread (O-4 deferred). |
| R1a §3.3, the definition of a live run | Counting under P1 (§3.2) |
| R2 §8.1, install identity | Precedent for D2 |
| R3 §8.1, usage rules (quota apart from context; a missing value is stale, never zero) | The reading model (§6.1) |
| R1 code on this branch: the executor runs `claude … -p --output-format json --session-id <task id>` in a new process session with `ORBITAL_BRIDGE_*` removed from its environment (`orbital_core/bridges/executor/`) | Detecting a bridge-owned writer (D30, §18). R5p imports nothing from `orbital_core.bridges`. |

### 2.3 Provider facts

Evidence gathered on 2026-11-30 from the documentation in `.tmp/r5p/plan-20261130/docs/`, the Codex help texts in `.tmp/r5p/plan-20261130/reference/` and the schema in `.tmp/r5p/setup-20261130/reference/`. "Doc" means the behaviour is documented. The last column names what your runs still have to show for your sign-ins.

**Claude Code 2.1.332**

| # | Documented behaviour | Source | Still to show |
|---|---|---|---|
| C1 | **Status line.**<br>• Input includes `session_id`, `prompt_id`, `transcript_path`, `cost.total_api_duration_ms`, `rate_limits.five_hour` and `.seven_day` (`used_percentage` 0–100, `resets_at` epoch s), and `rate_limits.spend_limit` (`used_usd`, `limit_usd`, `period`).<br>• `rate_limits` appears only for Pro, Max and Ultra subscribers or behind a gateway with a spend limit, only after the first API response, and drops a window once its `resets_at` passes. The five-hour window is described as **rolling**.<br>• The status line reruns on a new assistant message, `/compact`, a permission-mode change, a vim toggle, a command change, `refreshInterval`, a rate-limit `resets_at` or a prompt-cache expiry, debounced at 300 ms. It consumes no tokens. | `statusline.md` | Presence for your sign-in, and that values follow the latest response: F-C1 |
| C2 | **`/usage` (interactive).** When a fetch fails it shows bars loaded within 60 min with "Showing last-known usage" and their age, or "rate limited until …" when it cannot refetch. It reads "the usage endpoint". | `costs.md` | Print-mode marking: F-C2 |
| C3 | **`/usage` structured report** (`usage_report`, experimental).<br>• `rate_limits.limits[]` rows: `kind` (`session`, `weekly_all`, `weekly_scoped` …), `group`, `percent`, `resets_at` (ISO or null), `scope.model` or `scope.surface`, `severity`, `is_active`. Also `extra_usage` (usage credits).<br>• `rate_limits` is `null` when there are no rows.<br>• It is attached only for a claude.ai credential with a known plan or the `user:profile` scope, and not under usage-based billing.<br>• It carries no fetch time and no cache flag. | `agent-sdk_typescript.md` | That `claude -p "/usage"` makes no model request; values for your sign-in: F-C2 |
| C4 | **`claude auth status`** prints JSON with `configDirectory`, `authMethod` (`claude.ai`, `api_key`, `oauth_token`, …) and `loginExpiresAt`, and exits 0 when signed in. Email and organization are not documented. | `cli-reference.md` | — |
| C5 | **Hooks.**<br>• 34 events, including `PreCompact` (can block), `PostCompact`, `PermissionRequest`, `PermissionDenied` (auto-mode classifier only), `PostToolUseFailure`, `SubagentStart` (cannot block) and `SubagentStop`.<br>• Common input: `session_id`, `prompt_id` ("the user prompt currently being processed"), `transcript_path`, `permission_mode`, and `agent_id` inside a subagent. Tool events carry `tool_use_id`; `PostToolUse` carries `tool_response` (Bash: `stdout`, `stderr`, `interrupted`).<br>• `Stop` receives `stop_hook_active`, `last_assistant_message`, `background_tasks` and `session_crons` (each cron: `id`, `schedule`, `recurring`, `prompt`). Its `decision: block` continues the conversation without a new prompt. It does not fire on a user interrupt.<br>• API errors fire `StopFailure`, with `error` (`rate_limit`, `authentication_failed`, `billing_error`, …) and an optional free-form `error_details`; which limit was hit is not a documented field.<br>• `Notification` types include `permission_prompt`, `idle_prompt` and `quota_auto_resume_fired`, `_stale`, `_disabled`. | `hooks.md` | Firing in your sessions: L-1 |
| C6 | **`UserPromptSubmit`** has no matcher: every entry runs on every prompt. It also fires for scheduled-task fires, background-subagent reports and cross-session messages, and **no input field tells these apart**. A blocked prompt never reaches the model; its reason is shown to you, not added to context; the prompt can still appear in the transcript and history. Exit 2 blocks. A hook cannot replace the prompt. | `hooks.md` | — |
| C7 | **Hook failures.**<br>• Other non-zero exits, invalid JSON, start failures and timeouts are non-blocking: the action goes ahead. The exception is `onFailure: "block"` (v2.1.295 and later).<br>• Defaults: 600 s per command hook, 30 s on `UserPromptSubmit`. `SessionEnd` hooks share a 1.5 s budget; per-hook timeouts in settings files raise it up to 60 s, plugin hooks do not (`CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS`).<br>• Hooks run in parallel. Async hooks cannot block. `continue: false` stops Claude.<br>• `Stop` has an 8-consecutive-continuation cap that resets on each tool call. | `hooks.md`; `env-vars.md` | — |
| C8 | **Hooks in `-p`** run. `--settings '{"disableAllHooks":true}'` disables user, project, local and plugin hooks and the custom status line, but not managed hooks. `--bare` also skips hooks. | `hooks.md`; `settings-reference.md`; help | — |
| C9 | **Environment.** `CLAUDE_CODE_SESSION_ID` is set in Bash-tool and hook subprocesses. Hooks get `CLAUDE_PROJECT_DIR`; plugin hooks also get `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PLUGIN_DATA`, which the Bash tool does not see. `CLAUDECODE=1` is set. | `env-vars.md`; `plugins-reference.md` | — |
| C10 | **Native usage-limit wait.**<br>• Interactive sessions with a claude.ai subscription only (v2.1.234+); not `-p`, background sessions or API keys. It does not start for a reset more than 24 h away. Three automatic continuations at most.<br>• Cancelled by Esc, Ctrl+C or `/rate-limit-options`. It ends on a prompt of yours, on exit (not restarted on resume), on a change of hands, and **when a `UserPromptSubmit` hook blocks the continuation prompt**.<br>• The continued task asks for permissions as usual. Setting: `autoContinueAtUsageLimit`. | `interactive-mode.md` | — |
| C11 | **Retry watchdog.** With `CLAUDE_CODE_RETRY_WATCHDOG=1`, Claude Code keeps retrying 429 and 529 errors. With `…_USAGE_LIMIT_RECHECK_MS` set, a request waits for a claude.ai session or weekly limit to lift and goes out once it has. `…_MAX_USAGE_LIMIT_WAIT_MS` caps that wait. | `env-vars.md`; `errors.md` | — |
| C12 | **Scheduled tasks** (`CronCreate`, `CronList`, `CronDelete`).<br>• A 5-field cron, a prompt, recurring or one-shot. Session-scoped, **restored on `--resume` and `--continue` unless expired**. One-shots past due are not restored; "Exit and stop tasks" drops them.<br>• **Recurring tasks expire 30 days after creation** (7 days before v2.1.330). Jitter is up to half the interval, at most 30 min.<br>• Fires only while the session runs and is idle, after the current turn, with no catch-up. At most 50 per session. `CLAUDE_CODE_DISABLE_CRON=1` stops them.<br>• No documented way to list or delete tasks from outside the session. Fires go through `UserPromptSubmit` (C6). | `scheduled-tasks.md`; `hooks.md` | That a blocked fire makes no model request: F-C3 |
| C13 | **Sessions.**<br>• `--resume <id>` keeps the id unless `--fork-session`. "If you resume the same session in two terminals or two `claude -p` runs at the same time, both write to one transcript … messages from one of them can be missing." Agent view and `claude attach` refuse a second writer.<br>• `claude agents --json` lists every live session (`sessionId`, `pid`, `state`, `cwd`, `kind` …).<br>• `-p` starts in Manual mode (v2.1.302+). A call that needs approval is denied unless a `PermissionRequest` hook or `--permission-prompt-tool` approves it. Denials appear as `permission_denied` messages and in `permission_denials`.<br>• `--bg` moves a session into a worktree. | `sessions.md`; `headless.md`; `agent-view.md`; help | Behaviour of your sessions: F-C4 |
| C14 | **Stream-json.** `system/init` comes first. `system/api_retry` carries an error category and `session_id`. `result` carries `session_id`, `total_cost_usd`, `usage` and `permission_denials`. The SDK reference adds `rate_limit_event`. | `headless.md`; `agent-sdk_typescript.md` | — |
| C15 | **Plugins.** Local marketplaces; `--scope local` writes `.claude/settings.local.json`; `bin/` is on the Bash tool's PATH; there is no status-line component; the marketplace is recorded in user settings; `CLAUDE_PLUGIN_DATA` is deleted on the last uninstall unless `--keep-data`. A plugin's copy of a hook runs separately from a settings copy. | `plugins-reference.md`; `discover-plugins.md`; `hooks.md` | Loading in your project: L-1 |
| C16 | **Diagnostics.** `--debug[=filter]` and `--debug-file <path>`, default `~/.claude/debug/<session>.txt`. OpenTelemetry log events include `claude_code.api_request` with `prompt.id` and `request_id`; the exporter can be `console`. Whether debug logs name API endpoints is not documented. | `cli-reference.md`; `monitoring-usage.md` | Usable as a no-model-request signal: F-C2 |
| C17 | The per-session inbox socket's wire format is undocumented | `cross-session-messaging.md` | Not used (D16) |

**Codex CLI 0.172.0**

| # | Documented behaviour | Source | Still to show |
|---|---|---|---|
| X1 | **`account/rateLimits/read`.**<br>• Response: `accountId` "when supplied by the backend"; `ordinaryUsageAllowed` (boolean or null: "Null means unavailable; clients must not infer recovery from percentages or reset times"); `rateLimits` (a single-bucket view); `rateLimitsByLimitId`; `rateLimitResetCredits`; `rateLimitUpsell`.<br>• Each bucket: `limitId`, `limitName`, `primary` and `secondary` windows (`usedPercent` **int32**, `windowDurationMins`, `resetsAt` epoch s), `credits`, `planType`, `rateLimitReachedType` (`rate_limit_reached`, `workspace_*_credits_depleted`, `workspace_*_usage_limit_reached`), `individualLimit`, `normalModelSlug`, `spendControlReached`. | Schema `GetAccountRateLimitsResponse` | Values for your sign-in, and **whether a read returns fresh values without a model turn**: F-X1 |
| X2 | `account/rateLimits/updated` is sparse: merge it; nullable metadata does not clear an earlier value | Schema | — |
| X3 | **Never used:** `account/rateLimitResetCredit/consume`, `account/sendAddCreditsNudgeEmail`, the `supportsLunaReserve` flag, and anything offered by `rateLimitUpsell` | Schema; `app-server.md` | SA-5 |
| X4 | **Errors.** `codexErrorInfo` includes `usageLimitExceeded`, `rateLimitExceeded`, `unauthorized`, `httpConnectionFailed`, `responseStream*`, `serverOverloaded`, spend-limit values and `sandboxError`. The `error` notification carries `willRetry` (true means the turn stays active). `turn/completed` ends `completed`, `interrupted` or `failed` with an error. | Schema `ErrorNotification`; `app-server.md` | — |
| X5 | **Threads and turns.**<br>• `thread/read` status: `notLoaded`, `idle`, `systemError`, or `active` with `waitingOnApproval` or `waitingOnUserInput`. `thread/status/changed` reports changes. `thread/loaded/list`.<br>• `thread/turns/list` (default `desc`) and `thread/items/list` (default `asc`, `turnId`, `deferOutput`) page with `nextCursor`; each items entry wraps the item with its `turnId`. `thread/resume` takes `excludeTurns`.<br>• `turn/start` takes `clientUserMessageId`, undescribed, with no documented deduplication. `turn/started` carries `{threadId, turn}`; user-message items carry `clientId`. `turn/interrupt` takes `{threadId, turnId}`.<br>• An inactive thread with no subscribers unloads after 60 s by default. | Schema; `app-server.md`; `config-reference.md` | That `clientId` echoes the id, and what a repeat does: F-X4 |
| X6 | **Approvals** arrive as server-to-client requests (`item/commandExecution/requestApproval`, `item/fileChange/requestApproval`, `item/permissions/requestApproval`, …), answered `accept`, `acceptForSession`, `decline` or `cancel`. Routing when several clients are attached, and any timeout, are undocumented. | Schema `ServerRequest`; `app-server.md` | Routing: F-X4 |
| X7 | **`account/read`** returns `account` (`apiKey`, `chatgpt` with `email`, `planType` and `workspaceName`, `amazonBedrock`, `gcp`), `userId` and `requiresOpenaiAuth` | Schema `GetAccountResponse` | Values for your sign-in: F-X1 |
| X8 | **Goals.** `thread/goal/set`, `get` and `clear`, with notifications; statuses `active`, `paused`, `blocked`, `usageLimited`, `budgetLimited`, `complete`; `origin` `user` or `automatic`. `features.goals` ("persisted goals and automatic continuation") is on by default. How a usage-limited goal resumes, and whether its turns fire hooks, are undocumented. | Schema; `app-server.md`; `config-reference.md` | F-X6 |
| X9 | **CLI.**<br>• `codex exec` defaults to a **read-only** sandbox.<br>• `exec resume <ID> [PROMPT\|-]` reads the prompt from stdin with `-`, with `--json` and `-o`; sandbox flags go before `resume`; exit codes are undocumented. `--last` selects by recency.<br>• `codex queue` reports success even when `--resume` fails.<br>• `codex app-server daemon` has `start`, `stop`, `restart`, `update` ("may interrupt running work") and `version`. The proxy takes `--sock`. The TUI's `--no-daemon` runs "without the shared background server, even if it is already running".<br>• `--dangerously-bypass-hook-trust` exists. | Help texts; `noninteractive.md`; `cli_reference.md` | Whether your TUI runs on the daemon: F-X3 |
| X10 | **Hooks.**<br>• 14 events: `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PermissionRequest`, `PostToolUse`, `PreCompact`, `PostCompact`, `PreModelRequest`, `PostModelRequest`, `SubagentStart`, `SubagentStop`, `Stop`, `Interrupt`, `SessionEnd`.<br>• Common input: `session_id`, `transcript_path`, `cwd`, `model`, `permission_mode`. `turn_id` on prompt, tool, Stop, Interrupt and compaction events. `PostToolUse` carries `tool_response`, the model-facing output; truncation is undocumented. Tool hooks carry **no `agent_id`**.<br>• `PostModelRequest`: `status` (`completed`, `failed`, `cancelled`), `error` and `token_usage`, diagnostic only; no `willRetry`. Subagent hooks use the parent's session id. There is no `PostToolUseFailure`, and `Stop` has no `background_tasks`.<br>• `SessionEnd`'s reason is always `other`. Under the daemon it fires once no client has had the conversation open for 30 min. | `hooks.md` | What `tool_response` holds for shell commands: F-X2 |
| X11 | **Hook control and failures.**<br>• `UserPromptSubmit` blocks with `decision: block` or exit 2. `PreToolUse` denies; `continue: false` is unsupported there.<br>• `Stop` with `decision: block` creates a continuation prompt that "acts as a new user prompt"; `continue: false` takes precedence. No documented cap.<br>• Mostly fail-open: errors, timeouts and malformed output let the action proceed. Default timeout 600 s; `SessionEnd` and `Interrupt` default to 1 s, at most 3 s. Async hooks cannot block; at most 8 per session. | `hooks.md` | — |
| X12 | **Hook trust** is by hash. New or changed hooks are skipped until trusted (`/hooks`). `hooks/list` reports `trustStatus` (`managed`, `untrusted`, `trusted`, `modified`). The hook process's environment and sandboxing are undocumented. | `hooks.md`; schema | F-X2 |
| X13 | **Sandbox.** `workspace-write` permits writes to the workspace, `$TMPDIR` and `/tmp` by default (`exclude_tmpdir_env_var`, `exclude_slash_tmp`, `writable_roots`), with network off by default. Some environments keep `.git`, `.agents` and `.codex` read-only. | `config-advanced.md`; `config-reference.md` | — |
| X14 | **Skills** load from `.agents/skills` up to the repository root, `~/.agents/skills`, `/etc/codex/skills` and bundled skills. `[[skills.config]]` takes `path` or `name` plus `enabled`; the last matching entry wins. `agents/openai.yaml` has `policy.allow_implicit_invocation` (default true). | `skills.md` | — |
| X15 | **Multi-agent** tools are `spawn_agent`, `send_input`, `resume_agent`, `wait_agent` and `close_agent`. `agents.max_concurrent_threads_per_session` limits concurrency. `spawn_agent` matches `Agent` in tool hooks. | `config-reference.md`; `multi-agent.md`; `hooks.md` | — |
| X16 | There is no local scheduler. A TUI line starting with `!` runs a local shell command under the current approval and sandbox settings; whether it skips a model turn is undocumented. `/status` lists no rate limits. Memories are off by default (`features.memories`). | `automations.md`; `cli_reference.md`; `memories.md` | — |

---

## 3. Compliance and permissions

### 3.1 How the plan complies with `CONSTRICTION.md`

| Rule | How |
|---|---|
| Layout | Python only, in a new component `orbital_core/quota/` beside `bridges/`, with two provider subpackages. Skill templates are package data. There is no wrapper directory, and no repository-root `.claude/` or `.agents/`, so neither skill loads into this repository's own sessions. Test installs go only into fixture homes under `.tmp/r5p/`. |
| Git | I use `git add` and `git commit`, plus read-only `status`, `log`, `diff`, `show`, `rev-parse` and `ls-remote` for branch-level checks. I never run `config`, `push`, `branch`, `checkout` or `switch`, or another operation to the same effect, and I never inspect another branch. `reset` only with your permission. In your projects the runtime runs only read-only Git commands and never commits, stashes, resets or checks out. |
| Commits | Each functional implementation is committed separately (§13.1). Within it, files it creates go in an `initial:` commit, files it modifies in a `change:` commit, and files it deletes in a `remove:` commit. Documentation is committed apart from code, with the same split. Earlier commits on this branch used `add:` for creation; R5p uses CONSTRICTION's `initial:`. |
| Structure | One responsibility per module; shared helpers in the component's `utils.py`, or a subpackage's own `utils.py` once two modules in it share a helper. Hook producers (the CLIs) and consumers (our handlers) follow the documented schemas, and contract tests check both sides. |
| Tests | The temporary harness lives under `.tmp/r5p/harness/` and is never committed or deleted. A permanent harness is built only on request, as separate work. Verification is reported per component: Python only. R5p has no Swift and no host–monitor path. |
| Temporary files | Only under `.tmp/r5p/`, never removed. The runtime store, logs and backups in your sandboxes are program state with their own retention (§11.10), not temporary files of mine. |
| Conflicts | If a step would need a prohibited operation, I stop and report. |

### 3.2 Verification permissions and requests

| # | Subject | Status | Content |
|---|---|---|---|
| P1 | Live Claude runs | Standing rule. **For R5p: no grant, and none requested** (O-2) | I start no `claude` process that can send a prompt. `--version` and `--help` are not runs (R1a §3.3). All live Claude verification is yours. |
| P2 | Codex CLI | **Granted** 2026-11-28, offline only; extended to R5p (O-3) | Installed files, `--help`, `app-server generate-json-schema`, always with an isolated `CODEX_HOME` under `.tmp/r5p/` and `unshare -rn` |
| P3 | Live Codex verification | Standing rule. **Yours** (O-2) | Every F-X, L and E run on Codex |
| P4 | Host-level operations | Standing rule. Yours | `sbx` and `docker`, stopping a sandbox, installing into your sandboxes |
| P5 | Your OpenAI account | Standing rule, restated in your review | Never used in the Claude sandbox, by me or by any procedure here. Codex runs happen only in your Codex sandbox. |
| — | Credentials | Standing rule | Never read, printed or copied, by me, by the runtime, by `qm doctor` or by any procedure. The runtime never opens `~/.claude/.credentials.json`, `$CODEX_HOME/auth.json` or a session `.key` file. Identity is compared through digests of non-secret fields that the CLIs report (§6.1). |
| — | Paid turns to refresh quota | OD-4 | Never: not by me, not by the runtime, not by any procedure. A few short ordinary turns in Appendix A exist to calibrate evidence or to run a test task; none of them refreshes quota. |
| RQ-1 | `claude plugin validate <rendered bundle>` | **Request: pending** | A local manifest check in Phases 2 and 9. It sends no prompt, but executes the Claude CLI here, so I ask. If you decline, my structural checks and your L-1 cover it. |
| RQ-2 | Logged-out Codex app-server probe | **Request: pending** (extends P2) | `env -i PATH=… HOME=<scratch> CODEX_HOME=<scratch> unshare -rn codex app-server --listen stdio://`, then `initialize`, `skills/list` and `hooks/list` for fixture installs (`trustStatus`), `account/rateLimits/read` and `account/read` expecting authentication errors, `config/read`, and `--print-startup-config`. No login, no account, no network route; scratch homes under `.tmp/r5p/`. Phases 1, 3 and 9. If you decline, fixtures plus F-X2 and L-1 cover it. |

### 3.3 My conduct

**For this revision:**
- I read `CONSTRICTION.md`, `specs/R5p.md` and Revision 1 first.
- I used read-only Git commands only: `status`, `log`, `diff` and `rev-parse`. I also ran `git ls-remote` against your host clone and `origin`, a branch-level check: both pointed at `36f3587`, so no edits of yours existed after the reviewed baseline.
- Three read-only research agents searched the saved documentation and schema. I spot-checked their key citations.
- Two independent read-only reviews of the draft followed. The first found 23 defects; the second confirmed 15 fixed and 8 partly fixed, and found 9 new ones. I verified their key documentation citations before changing the design, and addressed every item.
- I wrote the probe toolkit of Appendix A and tested it offline in `.tmp/r5p/plan-rev2-20261130/` against a fake app-server and synthetic hook inputs:
  - every `rpc.py` exit path works;
  - the F-C3 gate passes the creation prompt and blocks only the exact tick;
  - the handover record contained none of the planted secrets.
  
  The tests and reviews found, and I fixed:
  - a turn completion arriving during a later call made `rpc.py` wait forever;
  - the handover emitted raw turn ids and free-form error text;
  - the handover read `clientId` at the wrong level of a thread item.
  
  The final toolkit is extracted from this plan by its own A.1 command, and is byte-identical to the tested files.
- I made no live provider call and deleted no file.

**Revision 1 slip, unchanged.** While planning Revision 1, I deleted three temporary documentation copies with `rm -f` and re-downloaded them to the same paths at once (`.tmp/r5p/plan-20261130/docs/codex/probe_*.out`). No other file was removed.

---

## 4. Requirements traceability

### 4.1 Requirements

| Req | Short form | Design element | Verified by |
|---|---|---|---|
| R5p-01 | Install, enable, disable and remove for each CLI. Activate on ordinary prompts and continuations. Make the loaded revision and effective settings inspectable. Preserve hooks, status lines, instructions and telemetry. Disabling disarms wakes. | §11; D1, D2, D4, D26, D27; retirement (§10.5) | UT-INST, UT-ISO, UT-HOOK-C/X, UT-RETIRE, IT-ACT-C/X, IT-ISO-C/X, E2E-A1-C/X, DOC-5; L-1, L-9, L-10 |
| R5p-02 | Measure at task entry, before expensive work or launches, at bounded checkpoints and after a reset, from the freshest documented source. Record every field. Evaluate every governing window; the most restrictive wins. Exact remaining tokens only with an allowance in matching units. | §6; D6, D7 | UT-READ, UT-FRESH, UT-CODEX-RL, UT-CLAUDE-SL, UT-PROBE, IT-MEAS-C/X; F-X1, F-C1, F-C2; L-1 |
| R5p-03 | Tell unused windows from unknown ones. Timestamp stale values; refresh only by bounded non-billable means. Allow the first turn. Take bounded steps while readings are incomplete; defer launches. Treat a disappeared window, an elapsed reset or a throttled query as insufficient. Classify failures. After an enforced limit, recover from the last durable checkpoint and mark later work unverified. | §6.4, §8.5, §9.1 | UT-GAP, UT-FAIL, UT-BLOCKER, E2E-A4-C/X, E2E-A6-C/X |
| R5p-04 | Take useful steps without a reminder at full depth. Apply the bands. Pause early only with a fresh reading and a grounded cost showing that in-flight work plus the smallest step crosses; otherwise shorten. Record it. Count the reserve once. Reassess on new evidence. | §7.1–7.6; D5, D12, D23, D24 | UT-COST, UT-ALIGN, UT-ADMIT, UT-REASSESS, UT-PROGRESS, E2E-A2-C/X, E2E-A9-C/X, E2E-STOP, E2E-HARD, E2E-REASSESS-C/X; L-2, L-3 |
| R5p-05 | Attribute children to the parent without double counting. Count only the remaining cost of admitted work. Reassess on completion. Bound collection. Record each child's outcome. Report a pending pause. Reconcile before overlapping work. | §7.7; D13 | UT-CHILD, E2E-A3-C/X |
| R5p-06 | Checkpoint incrementally at safe boundaries with the required fields. Save atomically and privately, outside version control. Preserve uncommitted work; never commit to pause. | §8; D14 | UT-SNAP, UT-CKPT, IT-CKPT-CRASH, E2E-A5-C/X |
| R5p-07 | Persist one cancellable wake per checkpoint before yielding. It survives the turn and, where detached recovery is claimed, the CLI. Waiting costs no model turn. Use the reset time; otherwise non-billable rechecks with backoff. Show the next check or the hold. Detect a native wait and honour its cancellation. | §9.1–9.3, §9.8; D9, D20, D23 | UT-WAKE, UT-BLOCKER, IT-HELPER, E2E-A4-C/X, E2E-A6-C/X; F-C3; L-3, L-4 |
| R5p-08 | Require fresh evidence for every blocking window. Revalidate task, session, worktree, owner, permissions and deadline. Deliver one continuation through the authorized writer, or resume after quiescence. Restore, reconcile, take the next step. Never select by recency, never replay. Hold when delivery is uncertain. | §9.4–9.7, §9.9; D10, D22, D25 | UT-STAGES, UT-LEASE, UT-REVAL, UT-RECOVER, IT-RESUME-C/X, IT-CRASH, E2E-A5-C/X, E2E-A6-C/X, E2E-RACE-C/X; F-C4, F-C5, F-X3 … F-X5; L-4, L-8 |
| R5p-09 | Expose the limiting window, load, reason, reading, wake with zone and armed state. Allow pause, cancel, manual resume and takeover. Apply the invalidators; a new prompt wins. Keep permissions, account, billing and sandbox. Grant no new authority. Reconcile once after a sandbox stop. Mark manual-only configurations. | §10, §9.6; D17 | UT-CTRL, UT-AUTH, UT-RETIRE, E2E-A7-C/X, E2E-HUMAN-C/X, E2E-APPROVAL-C/X; L-5, L-6, L-7, L-11 |

### 4.2 Acceptance

| Acceptance | Deterministic fixture evidence, each skill independently | Your live evidence (Appendix A.3) |
|---|---|---|
| A1 Activation | E2E-A1-C, E2E-A1-X, including disable with an armed wake and a bound cron | L-1 and L-9 on each surface |
| A2 Dynamic load | E2E-A2-C/X: 59, 60, 80, 90 %, then a faster burn and more in-flight work at the same percentage | L-2 (reduced and drain bands) |
| A3 Four active subagents | E2E-A3-C/X | Optional L-2 variant with children |
| A4 Multiple windows and missing data | E2E-A4-C/X, plus UT-BLOCKER | L-4 when a real reset falls inside your session (labelled "provider reset") |
| A5 Same-session recovery | E2E-A5-C/X with a newer unrelated session | L-4 per surface |
| A6 Race and interruption | E2E-A6-C/X, E2E-RACE-C/X, IT-CRASH; a stopped sandbox simulated by a new boot id; native waits simulated | L-11 (optional, stopped sandbox); E-C1 and E-X1 (optional second-writer experiments) |
| A7 Operator precedence | E2E-A7-C/X, E2E-HUMAN-C/X | L-5, L-6 |
| A8 Real environments | — | Every L run records CLI version, sign-in, surface, fields, freshness, owner and observed resume behaviour; A.4 reports them per surface |
| A9 Premature pause | E2E-A9-C/X: 82 % large and small steps; 89 % + 0.5; 89 % + 2 indivisible; completion at 40 % | L-2 and L-3 (ordinary tasks, no coaching) |
| Release criterion | Phase 10: deterministic cases pass per skill independently | Per provider: activation (L-1), a real observation (L-1), useful work in a reduced or drain band (L-2), a proactive pause (L-3), one exact-session continuation (L-4) on at least one intended surface. A shifted-threshold run counts if you accept U-4. A manual-only path is partial. |

---

## 5. Architecture and decisions

### 5.1 Operator decisions that apply

| # | Decision | Effect |
|---|---|---|
| O-1 (2026-11-30) | For R5p only, `feature/dynamic-load` reads as `feature/dynamic-workload` | All R5p work happens on this branch |
| O-2 (2026-11-30) | You perform all live verification for both providers; I deliver elaborated procedures | Appendix A. I make no live run. |
| O-3 (2026-11-30) | P2, offline Codex use, extends to R5p | Help texts and schema used; RQ-2 asks for slightly more |
| OD-4 (R1a, 2026-11-29) | Refresh quota after a reset only from a documented non-billable source; never start a paid turn to refresh | §6.4, §9.1, §10.7 |
| Review of 2026-11-30 | Authorization to revise this plan only | Implementation, live runs, installation changes and RQ-1/RQ-2 stay open |
| O-4, O-5 (deferred) | The decision register's entries; Swift | Not needed by R5p |
| Standing rules | P1–P5 and the credentials rule | §3.2 |

### 5.2 Components and topology

```
Codex sandbox (Codex CLI, ChatGPT sign-in)               Claude sandbox (Claude Code, university sign-in)
 codex TUI ──┬── app-server daemon (when used) ── T        claude interactive  /  claude -p  ── session S
 codex exec ─┘                                             │
  │ our entries in $CODEX_HOME/hooks.json                  │ plugin quota-management@orbital-quota (local scope)
  │   "<abs>/orbital-quota/bin/qm" hook codex <event>      │   "${CLAUDE_PLUGIN_ROOT}/bin/qm" hook claude <event>
  │                                                        │   + status-line wrapper in <project>/.claude/settings.local.json
  ▼                                                        ▼
 runtime  ${XDG_DATA_HOME:-~/.local/share}/orbital-quota/runtime/<R>/   read-only, manifest-verified (both sandboxes)
 store    ${XDG_STATE_HOME:-~/.local/state}/orbital-quota/v1/   registry · projects/<key>/ settings · readings · tasks
                                                                  · wakes · sessions/<lease> · journal        (0700)
 evidence: account/read, account/rateLimits/read           evidence: status-line capture (interactive only),
   via `codex app-server proxy`, else a spawned stdio         isolated `claude -p "/usage"` probe, StopFailure,
   app-server used only for reads                             stream events of continuations
 owner:    helper `qm wake run` (one-shot, setsid)          owner:    session cron (attached), standby helper → helper (detached)
 delivery: daemon turn/start  |  codex exec resume T -      delivery: gated cron fire  |  claude -p --resume S
 native competitor: a thread goal (X8)                      native competitors: usage-limit wait (C10), retry watchdog (C11)
```

- Each sandbox has its own runtime and store. Nothing crosses sandboxes; nothing talks to the bridge or the host.
- The runtime opens no network connection itself. Provider data comes only through the provider CLIs.
- Hooks execute only the read-only runtime outside the project, after a manifest check (§11.3).
- When the model's `qm` runs inside a tool sandbox that cannot write the store, its request travels on the command's own output and the next synchronous hook applies it (§11.4).

### 5.3 Capabilities, modes and the runs that qualify them

A capability is claimed for a surface only when its prerequisites hold. `qm doctor` and `qm status` show the result per project. Anything unproven falls back as stated, and the rest stays usable.

| Capability | Codex TUI | Codex exec | Claude interactive | Claude `-p` | If not proven |
|---|---|---|---|---|---|
| K-1 Activation | Our user hooks trusted (X12) and firing: L-1 | Same: L-1 | Plugin hooks (C15): L-1 | Hooks in `-p` (C8): L-1 | Nothing runs half-activated. `qm doctor` names the missing piece. The skill is inert in that surface. |
| K-2 Observation during work | `account/rateLimits/read` (X1): F-X1 | Same | Status line after each response (C1): F-C1; probe (C3): F-C2 | Probe only: F-C2 | The windows are `unknown`. Bounded steps continue, launches are deferred, and nothing supports an early pause (§6.4). |
| K-3 Non-billable refresh while waiting (needed for any automatic recovery) | A read returns fresh values with no model turn: F-X1 | Same | Probe proven non-billable, in the right account, cache-classified: F-C2 | Same | That provider's wakes are manual-only, attached and detached. Policy, checkpoints, proactive pause and `qm resume` still work. |
| K-4 Attached owner and delivery | Helper plus daemon `turn/start` into a TUI on the daemon (X5, X9): F-X3, F-X4 | — (exec ends with its run) | Gated recurring cron (C12): F-C3 | — | Codex TUI: the wake waits while the TUI is open and continues detached after exit (K-5). Claude interactive: held while open; detached after exit. |
| K-5 Detached delivery | `codex exec resume T -` with our hooks firing in exec: F-X5; or the daemon after the TUI exits: F-X3, F-X4 | Same | `claude -p --resume S` exact (C13): F-C4, F-C5 | Same | Manual-only for detached recovery; attached may still work |
| K-6 Delivery-stage evidence | Hooks with `turn_id`; an env marker in exec; the restore receipt in `tool_response` (X10): F-X2, F-X5 | Same | `prompt_id` and `CLAUDE_CODE_SESSION_ID` correlation (C5, C9): F-C5 | Same | Every dispatch ends `held(unproven-delivery)`, which is manual in effect |
| K-7 One writer | Lease from our hooks; `thread/loaded/list`; process scan: F-X3 | Same | Lease from our hooks; `claude agents --json` (C13): F-C4 | Same | A surface whose writers cannot all be seen is held while any candidate writer lives |
| K-8 Pending approvals reach you | TUI asks you as usual | `PermissionRequest` hook in exec (X10): F-X5 | The CLI asks you as usual | `PermissionRequest` in `-p` (C5, C13): F-C5 | Headless continuation is disabled for sessions whose recorded permission mode can prompt; held with "continue interactively" |
| K-9 Request channel from a tool sandbox | `tool_response` carries `qm` output (X10): F-X2 | Same; exec is read-only by default (X9) | Bash `tool_response.stdout` (C5) | Same | Codex: model-side bookkeeping is accepted only when the store is directly writable (`danger-full-access`). Otherwise `complete`, `yield` and the stage-4 restore receipt cannot be recorded, so every Codex dispatch ends `held` (K-6 fails too) and `Stop` may nudge once after real completion. Automatic Codex recovery is then manual in effect. |

### 5.4 Main sequences

**S1 · An ordinary task (both CLIs)**
1. You start the CLI in an enabled project. `SessionStart` verifies the runtime, registers this writer (§9.4), reconciles saved wakes once per boot (§10.6) and injects at most 1,500 characters of activation context.
2. You type an ordinary prompt. `UserPromptSubmit` classifies it (§10.3), supersedes any waiting wake, opens or continues task T, refreshes readings if older than 300 s and injects the band only when it changed.
   - **Opening or continuing a task.** The first prompt of yours in a session opens a task, and its text is the objective. A later prompt continues the open task, unless the agent records a new objective (`qm task begin`) or the open task is complete. A prompt the agent completes at once, such as "remember this code word", closes its own small task.
3. The agent works in steps. Before expensive work or a launch it runs `qm decide` with its candidate steps and their size. The decision is per window (§7.4).
4. Hooks keep the ledger: reservations at launch (§7.7), progress events from tool use, token samples and periodic refresh, checkpoints at step ends and before compaction (§8.4).
5. At turn end, `Stop` lets the turn end only with evidence: completion, a supported reason, or a quota decision (§7.6). Otherwise it continues the agent once with the concrete next step.

**S2 · Proactive pause and detached continuation (Codex)**
1. A reading or projection reaches suspension, or the rule finds a grounded early pause. The hook that sees it performs the pause itself, with no model turn: checkpoint N, wake W armed with its blockers, helper spawned (§7.6). Mid-turn, `PreToolUse` denies further tools with the reason; `Stop` returns `continue: false`.
2. The helper sleeps in chunks of at most 30 s and wakes early on a poke (§7.5). At `resets_at` + 120 s, or at the next early-pause recheck, it reads `account/read` and `account/rateLimits/read`.
3. Every blocker must clear affirmatively (§9.1), then revalidation passes (§9.6).
4. The helper takes the session lease (§9.4) and writes `dispatching` with dispatch id D. It then starts `setsid codex exec resume T -` with the continuation on stdin from a 0600 file, stdout and stderr to capped files, and `QM_DISPATCH_ID=D`. The helper stays until the dispatch settles, so it can interrupt it on a takeover or an unanswered approval. The CLI never depends on it (§9.7).
5. Stages: the gate admits D in a process carrying D for thread T. Then a hook of the same `turn_id` shows the model at work. Then `qm restore --dispatch D` prints the receipt. Then the next action of checkpoint N is observed: delivered (§9.5).

**S3 · Pause in an open Claude session (attached)**
1. When task T first enters the drain band in an interactive session, the band context asks the agent to schedule the task's quota tick once, as part of its normal work: `CronCreate`, every 10 min, prompt `[qm-tick T]`. `PostToolUse(CronCreate)` binds it to T. While no wake is armed, the tick is inert: the gate blocks it without probing.
2. At suspension, the hook that sees it performs the pause, with no model turn, and makes T's tick the owner of W. A standby helper is spawned; it only watches whether the session is alive.
   - If T has no tick yet (it jumped past the drain band), W has no attached owner. It is held while the session is open and continues detached after exit (K-4).
   - The pause never waits for model work: no hook asks for a `CronCreate` at suspension.
3. Each tick goes through the marker gate, which fails closed for our markers only (§11.6).
   - Before `next_check_at`, the tick is blocked without probing. After it, the gate runs the probe.
   - If any blocker stays uncleared, the tick is blocked, with the reason and the next check shown.
   - If all clear and revalidation passes, the gate admits the tick as dispatch D and injects the restore context.
4. The stages follow, as in S2.5. The tick stays for later cycles of the same task. The agent deletes it (`CronDelete`) when T completes or stops; otherwise it is retired (§10.5).
5. If the session exits while W waits, the standby helper sees the writer gone and takes ownership through a recorded handoff (§9.3). The `SessionEnd` hook records only a hint, because its budget is 1.5 s (C7).

**S4 · Detached continuation (Claude, after exit or from `-p`)**
1. The helper owns W. It rechecks through the isolated probe (§6.3), clears blockers and revalidates. Revalidation includes permission mode: headless continuation needs K-8 or a mode that does not prompt.
2. It takes the lease, writes `dispatching`, and runs `setsid claude -p --resume S --output-format stream-json --verbose` in the recorded directory, with `QM_DISPATCH_ID=D` and stdout to a capped file. It never passes `--model`, `--fork-session` or `--permission-mode` values other than the recorded one.
3. The stages are correlated by `prompt_id` and `CLAUDE_CODE_SESSION_ID` (§9.5).

**S5 · The provider enforces a limit before the next observation**
- **Codex.** `PostModelRequest` reports `failed` with a usage-limit error text. The hook only records a suspected block, because it receives no `willRetry` (X10) and the attempt may still be retried.
  - The wake is armed at `Stop`, if the turn ends.
  - If the turn stops progressing without a `Stop`, a helper spawned by the same hook waits 30 s for further hook activity and arms the wake itself.
  - Either way, the first read confirms (`rateLimitReachedType` set, or `ordinaryUsageAllowed: false`) or clears the suspicion.
  - Work since checkpoint N is marked unverified (§8.5).
- **Claude, interactive, native wait available** (C10). `StopFailure` reports `rate_limit`. The probe that follows at once decides which window is exhausted; the free-form `error_details` are not relied on (C5). The native wait becomes the owner of record and our standby helper waits. At the native continuation prompt, our gate applies the same affirmative-clearance rule (§9.8). If a blocker stays uncleared, the gate blocks the prompt, which ends the native wait (C10). W then goes to the cron if one is bound, otherwise to `held`; detached recovery follows after exit. No native fire by reset + 15 min is treated as your cancellation: `held`.
- **Claude with the retry watchdog** (C11). The request itself waits. The owner of record is `claude-retry-watchdog`, and we arm nothing. The policy applies again at the next hook.
- **Claude `-p`.** `StopFailure` arms W with owner `helper`.

**S6 · An early pause and its reassessment**
1. The rule proves that work in flight plus the smallest useful step crosses on some window. The proof needs fresh readings and a grounded basis (§7.4). The hook pauses with blockers of kind `projection`.
2. A child finishing, a reservation released, a new reading, a settings change or `qm wake recheck` pokes W. The owner rechecks within 30 s (helper) or at the next tick (cron), and otherwise every 10 min. It never waits for the reset alone (§7.5).
3. W becomes eligible as soon as the smallest pending authorized step fits under the same rule.

**S7 · Your actions and precedence** (§9.4, §10.3)
- Before the gate's admission compare-and-set, any action of yours wins: a prompt, pause, cancel, stop, takeover, a selection change, completion, expiry or disable. Merely opening the bound session also revokes a pending dispatch: the wake waits while your writer lives (§9.4 rule 0). The dispatch's prompt is blocked when it arrives.
- After admission, your action stops the running continuation at its next hook. A prompt of yours in a second process waits until that continuation has exited (U-1).

**S8 · Disable and remove** (§10.5)
- The project enters `retiring`: every wake is cancelled and every helper stopped. The gate stays active to block our ticks until every restorable cron is deleted or expired. Only then are our hooks and plugin removed for that project, and shared parts only when no other project uses them (§11.1).

### 5.5 Decisions

"Rev 1" marks a decision carried over unchanged; "Revised" or "New" marks what changed. All are Choices awaiting your approval unless marked otherwise.

| # | Decision | Recommendation | vs Rev 1 |
|---|---|---|---|
| D1 | Packaging and scope | **Claude:** a plugin from a local marketplace, installed at local scope per project. **Codex:** a user-scope skill in `~/.agents/skills/quota-management/` holding instructions only, plus user hooks in `$CODEX_HOME/hooks.json`, gated per project by the registry. If `~/.agents/skills` is read-only, `--scope repository` writes the instructions into `<project>/.agents/skills/` (listed in `.git/info/exclude`) and still runs hooks from the user runtime. | Revised |
| D2 | Runtime packaging | A pinned runtime under `${XDG_DATA_HOME}/orbital-quota/runtime/<revision>/`, read-only, with `MANIFEST.json`. Hook commands name a stable launcher by its **absolute path, rendered at install** and byte-identical across upgrades, without any revision. No `~` or variable is left for the hook's shell to expand. Codex hook trust therefore survives upgrades (X12). The launcher takes the expected revision from the registry and verifies that runtime's manifest on every start. Revision = package version + 12 hex of SHA-256 over the rendered bundle. `python3 -I`. | Revised |
| D3 | Runtime store | `${XDG_STATE_HOME:-~/.local/state}/orbital-quota/v1/`, 0700, one directory per project keyed by a digest of the worktree's real path; lock order and retention in §9.7 and §11.10 | Revised |
| D4 | Activation | Hook context at `SessionStart`, on a band change and on continuations; at most 1,500 characters. `CLAUDE.md` and `AGENTS.md` are never edited. | Revised (less frequent) |
| D5 | Enforcement points | §7.6 and §11.5–11.6: launch gating, hook-side pause, the stop rule, the marker gate, the lease, the ledger, failure classes. Step sizing follows `qm decide`. | Revised |
| D6 | Claude evidence | Status line counted as new only when `cost.total_api_duration_ms` increased. Probe isolated (§6.3): hooks disabled, `QM_PROBE=1`, a private directory, a single-probe lock, an account check through `claude auth status`. Four classes: fresh, cached, throttled, unavailable. A cached, throttled or unclassified result never clears a blocker. Canonical window keys are shared by the status line and the probe (`claude:5h`, `claude:7d`). That their values coincide is an F-C1/F-C2 pass criterion; if it fails, Claude wakes are manual-only. | Revised |
| D7 | Codex evidence | `account/read` identity digest and `account/rateLimits/read` through the daemon proxy, else a spawned stdio app-server for reads only. `updated` merged only onto a fresh read. Whether a read is fresh without a turn: F-X1. | Revised |
| D8 | Recovery levels | `manual`, `attached` and `detached`, each qualified per surface from §5.3. `recovery = auto` takes the highest qualified level. You can lower it. | Revised |
| D9 | Owners | Codex: the helper. Claude interactive: the session cron plus a standby helper. Claude after exit or in `-p`: the helper. Native owners of record: the usage-limit wait, the retry watchdog, a Codex goal. | Revised |
| D10 | Delivery semantics | At most once, with five stages (§9.5). Without positive delivery evidence, a dispatch is `held`. A new dispatch follows only in two cases: its CLI process could not be started at all (a spawn error), or it is a dispatch our gate blocked, where a block record plus evidence of no model turn exists (no `turn/started` for D, or `num_turns` 0 and no assistant message in its stream). Before each dispatch the helper checks that our gate will run in the target CLI. Success is the observed next action. | Revised |
| D11 | Defaults | §11.9 | Revised |
| D12 | Admission | Per-window cost intervals; three outcomes; an exact boundary (projection ≥ threshold crosses); uncertainty shortens, never pauses; the burn forecast affects launches only (§7.2–7.4) | Revised |
| D13 | Children | Atomic reservation before launch; binding; release only with evidence. Parking means fenced and stopped, with evidence: on Claude by per-child denial; on Codex by the parent's `close_agent`, because Codex tool hooks carry no `agent_id`. Independent parent work when cost and separation are established, on Claude only (§7.7). | Revised |
| D14 | Checkpoint content | Snapshot v2 (§8.2) and effect records (§8.3); diff copies off | Revised |
| D15 | A Codex goal on the bound thread | A competing continuation owner. R5p never mutates it and never dispatches while it is `active` or `usageLimited`. It gates goal turns only if F-X6 shows they fire our hooks. | Revised |
| D16 | Claude inbox | Not used (C17) | Rev 1 |
| D17 | Operator controls | Authority classes (§10.2). Increases only from your terminal. Ambiguous sources can only reduce. | Revised |
| D18 | Time display | ISO 8601 with offset, plus the zone name (`display_tz`, else `TZ`, else system, else UTC) | Rev 1 |
| D19 | Live verification | Operator decision O-2 | Rev 1 |
| D20 | Claude attached owner | One recurring tick cron per task, every 10 min. It is created by the agent once, when the task first enters the drain band; there is no fallback during a pause. It is inert until a wake exists, kept for repeated cycles, deleted at task end, and retired as in §10.5. Trade-off: while the tick exists and the session sits idle, each fire shows a short "blocked" line (K14). | Revised |
| D21 | Requests from a tool sandbox | The request travels on `qm`'s own output, bound and applied by the synchronous `PostToolUse` hook. It is valid only within its own tool call, between that call's `PreToolUse` and `PostToolUse`. The spool directory exists only if F-X2 proves it shared (§11.4). | Revised |
| D22 | One writer per session | A lease with a dispatch claim. A writer opening the session revokes a pending claim. Cancellation wins up to the admission compare-and-set, which requires no other live writer. Writers that opened during a continuation are stale until they reload. Liveness by pid, start time and boot id, with secondary signals. | New |
| D23 | Early-pause reassessment | Pokes plus a 10 min periodic recheck; smallest pending step; latency bounds (§7.5) | New |
| D24 | Progress and legitimate stops | Evidence-backed yields; bounded nudges; hook-side pause (§7.6) | New |
| D25 | Locks and recovery | Lock order; write-ahead intents; reconcile on every entry point; no replay (§9.7) | New |
| D26 | Retirement | `retiring` mode keeps the gate until every restorable cron is gone or expired; fail-closed marker gate (§10.5) | New |
| D27 | Per-project isolation | A registry with shared components reference-counted; only our own values reverted; your later edits preserved (§11.1–11.2) | New |
| D28 | Private data | The allowlisted handover record; retention; credentials never opened (§11.10, A.1) | New |
| D29 | Right-sized delivery | About 24 modules; walking skeletons first; commits per functional implementation and category (§12–13) | New |
| D30 | Bridge-owned writers | Detected from process ancestry and the `--session-id` launch shape. Measure and report only; no wake, no dispatch into that session or worktree while it lives (§18). | New |

### 5.6 Decisions that are yours

| # | Question | My recommendation | Consequence |
|---|---|---|---|
| U-1 | You type a prompt in a second process while an automatic continuation is already running in another process of the same session | Stop the continuation at its next hook, and ask you to resubmit once it has exited. Do not admit your prompt meanwhile. | Your first prompt is not sent, typically for under 30 s. You then resubmit, after `/resume` or a restart so your process loads the continuation's work. The transcript has one writer (C13). The alternative admits your prompt at once with two writers, and messages can be lost. |
| U-2 | Retiring a Claude tick cron after disable, given that crons are restored on resume for up to 30 days (C12) | Keep the plugin's gate active in `retiring` mode until each cron is deleted or expired. Opening the session once lets the agent delete it within a turn you start anyway. | The plugin stays enabled but inert, blocking only our own ticks, for up to 30 days after disable. `remove --force` exists. It states that a later resume restores the tick, and that each of its fires then reaches the model, until the session deletes it or it expires. |
| U-3 | Claude's native usage-limit continuation when the probe is not qualified (F-C2 fails or is inconclusive) | Apply the affirmative-clearance rule anyway. An elapsed reset is not evidence (R5p-03). | In that configuration, Claude's own wait no longer continues by itself inside enabled projects; you continue manually with the exact action shown. The alternative lets it through as "native, unverified". It may then hit a still-blocking weekly window and stop again. |
| U-4 | Live drain-band runs | Accept runs with local thresholds placed around your real reading, labelled "shifted", as R5p-A8 allows. Run natural 82–89 % cases whenever your account is there anyway. | Shifted runs exercise the real CLI, real readings and real step costs without spending your allowance. The exact 82, 89 and 90 % values are covered deterministically. Natural-only evidence would cost real allowance to reach. |
| U-5 | Where you may raise authority (thresholds up, deadline set or extended, release, forced dispatch, `--not-delivered`) | Only from a terminal of yours that is not a descendant of the agent CLI. Reductions (pause, cancel, stop, status) work from anywhere, including typed `qm:` lines inside the CLI, with no model turn. | You need a second terminal in the sandbox for increases. The alternative also accepts `!` commands, which inherit the agent's environment and cannot be told apart from the model's own commands. |

---

## 6. Quota evidence

### 6.1 Reading model

A **quota reading** records what R5p-02 lists, plus what Revision 2 needs to prove freshness and scope:

| Field | Meaning |
|---|---|
| `provider` | `codex` or `claude` |
| `account` | A digest of non-secret identity fields the CLI reports. Codex: `account.type`, `email`, `workspaceName` and `userId` from `account/read` (X7). Claude: `configDirectory`, `authMethod` and `loginExpiresAt` from `claude auth status` (C4). The digest uses only `configDirectory` and `authMethod`. `loginExpiresAt` can move on a token refresh, so a change in it is journalled as a soft signal and never holds a wake. **Limit:** a switch to another account in the same directory cannot be seen in documented fields (K21). Raw values are never stored. |
| `scope` | Codex `limitId`, `limitName`, `normalModelSlug`, `planType`; Claude `kind` and `scope.model` or `scope.surface` |
| `window` | A canonical key with its duration and reset period when known. Codex: `codex:<limitId>:primary` or `:secondary`. Claude: `claude:5h`, from status-line `five_hour` and probe `session`; `claude:7d`, from `seven_day` and `weekly_all`; `claude:7d:<model>`, from `weekly_scoped`; `claude:surface:<name>`. That the two Claude sources describe the same windows is an Assumption, and an F-C1/F-C2 pass criterion. |
| `unit` | `percent` of that window's allowance; `usd` for a spend window with a known limit; none for credit balances. Exact remaining tokens are never shown: neither provider gives a token allowance in the same scope. |
| `value`, `precision` | The nominal value as reported, and its interval. `int`: Codex `usedPercent` is int32 (X1), and a Claude value without a fractional part is treated alike, Assumption (F-C1, F-C2). The true value lies in [v − 0.5, v + 1), covering both rounding and truncation. `exact`: a fractional value, or fixtures. |
| `source`, `proof` | Where it came from, and what makes it new: `read` (a Codex read response), `response` (a status-line capture whose `cost.total_api_duration_ms` increased), `probe` (a fresh probe), `stream`, `stop_failure` |
| `source_time`, `observed_at`, `age_bound` | The provider's time if supplied; the local observation time; and the oldest time the value can describe. For a status-line capture, that is the previous capture's time, because the response came in between. |
| `resets_at` | Epoch seconds, displayed with zone (D18) |
| `freshness` | `fresh` (age bound ≤ 300 s), `aging`, `stale` (> 900 s), `expired` (its reset passed), `missing` |
| `cache` | `live`, `cached` (a last-known value), `throttled` (the status query is rate limited), `unavailable` (no value) |
| `applicability` | `governs`, `unused` or `unknown` (§6.2–6.3) |
| `block` | Provider-confirmed exhaustion, if any (§6.4) |

**What is not a new reading.** A status-line redraw, a changed `prompt_id`, a `refreshInterval` tick, a passed `resets_at` and a dropped window all reuse old data (C1). They never refresh a reading, never support an early pause and never clear a blocker (UT-FRESH).

Context occupancy and token counters are separate **context readings** and **token samples**. They are never mixed with quota (R3).

### 6.2 Codex adapter

| Source | Use |
|---|---|
| `account/read` | Identity digest (§6.1). The account type `chatgpt` has plan windows; `apiKey`, `amazonBedrock` and `gcp` are usage-billed, with no bands and manual recovery. |
| `account/rateLimits/read` (`excludeResetCreditDetails: true`) | Each bucket in `rateLimitsByLimitId`, or `rateLimits` when the map is absent, yields `primary` and `secondary` window readings. `accountId`, when supplied, must match the identity. `ordinaryUsageAllowed`, `rateLimitReachedType` and `spendControlReached` are recorded as given. |
| `account/rateLimits/updated` | Merged into the latest read only while that read is fresh; nullable fields never clear earlier values (X2) |
| `PostModelRequest` (no `willRetry`, X10); turn errors; for the helper's own app-server connection, `error` with `willRetry` (X4) | Failure classes (§6.4) and token samples |
| Hook `model`; `thread/read` | The session's model, for applicability |

- **Connection.** Reads go through `codex app-server proxy` when the daemon answers `daemon version`. Otherwise they go through a spawned stdio app-server, closed after the read and never used for dispatch. Each read is bounded (20 s) and starts no turn.
- **Freshness.** Whether a read reflects backend state, rather than values cached from the last model response, is an Assumption (F-X1). Until F-X1 passes, reads serve the policy during work but cannot clear a blocker while waiting (K-3).
- **Applicability.** A bucket governs if its `limitId` is `codex` or its `normalModelSlug` matches the session's model. A bucket for another model is `unused`. Any other bucket is `unknown` and treated as governing, unless listed in `codex.unrelated_limit_ids`.
- **Never used:** X3 (SA-5).

### 6.3 Claude adapter

| Source | Use |
|---|---|
| Status-line wrapper (`qm statusline --chain`) | Records `rate_limits` and runs your status line with the same stdin bytes (§11.6). A capture is a new observation only when `cost.total_api_duration_ms` increased since the previous capture of the same session (C1); its age bound is the previous capture time. Assumption (F-C1): the values follow the latest response. Interactive only. |
| Isolated `/usage` probe | Below. The only source while waiting, because no responses arrive then. |
| Stream events of helper-dispatched `-p` runs | `system/api_retry` (an attempt failing), `rate_limit_event`, `result` errors, `permission_denials` (C13, C14) |
| `StopFailure` | `rate_limit`, `authentication_failed` or `billing_error`. Which window was hit is not a documented field, and `error_details` is free-form (C5). After a `rate_limit`, a probe runs at once and decides; until then the blocker is recorded on every governing window. |
| `SessionStart` environment | `CLAUDE_CODE_RETRY_WATCHDOG` and its recheck variable mark the watchdog as native owner (C11) |

**The probe** (D6):
- **Command.** `claude -p "/usage" --output-format stream-json --verbose --no-session-persistence --settings '{"disableAllHooks":true}'`, 20 s timeout.
- **Where.** In `<store>/probe/`, an empty directory that is no project, with the session's `HOME` and `CLAUDE_CONFIG_DIR`.
- **Environment.** `CLAUDE_CODE_SESSION_ID`, `QM_DISPATCH_ID` and messaging variables are removed; `QM_PROBE=1` is set.
- **Frequency.** At most one probe at a time (`flock`), and at most one per 120 s per account.
- **No recursion.** `qm` refuses to probe when `QM_PROBE` is set. Our hook entry point exits at once, with no output, under `QM_PROBE`. Hooks are disabled for the probe process (C8), and its directory is not an enabled project. UT-PROBE covers a fake CLI that runs hooks anyway.
- **Account.** `SessionStart` records the session's identity digest from `claude auth status` (C4). Each probe runs the same check in its own environment. On a mismatch, the result is not used and the wake holds `account-changed` (§9.6 check 5). `authMethod` must be `claude.ai`; otherwise there are no plan windows (C3, C10) and recovery is manual.
- **One key per window.** The probe's `session` and `weekly_all` rows map to `claude:5h` and `claude:7d`, the same keys the status line feeds (§6.1). A blocker recorded from the status line can therefore be cleared by the probe while the session sits idle.
  - The mapping is an F-C1/F-C2 pass criterion: values taken at the same moment must agree within 1 point.
  - If F-C2 refutes it, Claude wakes are manual-only (§13.3).
  - Whenever both sources are fresh within 10 min, they are compared again; a disagreement above 2 points makes that probe result unusable.
- **Classes.** `fresh`: a structured report with rows, and no "last-known" or "rate limited" text. `cached`: a "Showing last-known usage" note, whose age is recorded. `throttled`: "rate limited until …"; no probe is made before then. `unavailable`: a `null` report, no report, an error, or a timeout. Assumption (F-C2): print mode marks these as the interactive view does. Until F-C2 settles it, nothing but `fresh` counts.
- **Non-billable.** A prerequisite for K-3. F-C2 establishes it with independent evidence: OpenTelemetry `api_request` events, or a debug log calibrated against a known model request (C16). Zero reported tokens or cost is not enough.

**Applicability.** Five-hour and weekly windows govern every model. `weekly_scoped` governs only when the session's model family matches `scope.model`. A surface-scoped row governs only its surface, and an unknown surface counts as governing. `spend_limit` is banded only when `used_usd` and `limit_usd` are both present. `extra_usage` is recorded as billing posture and is never a reason to continue past a blocked window.

### 6.4 Gaps, freshness and failure classes (R5p-03)

| Situation | Class | Effect |
|---|---|---|
| A window this configuration does not use, such as another model's bucket | unused | Shown; never decides |
| A relevant window with no value yet, as on the first turn | unknown | Your ordinary first turn is allowed and establishes response-derived telemetry. Bounded steps; launches deferred until the first refresh. |
| Older than its freshness bound | stale, timestamped | Bounded steps; launches at most at the reduced cap. Never supports an early pause or clears a blocker. |
| A cached or throttled probe; a redraw; a changed `prompt_id`; an elapsed reset; a previously blocking window now absent | insufficient | Never clears a blocker. The next check follows the backoff, or the throttle time. |
| `ordinaryUsageAllowed: null` | unavailable | No inference. Never clears an `exhausted` blocker (§9.1). |
| An account digest differs from the one recorded | scope mismatch | `held`: "signed-in account changed" (§9.6) |
| `unauthorized`, `authentication_failed`, `oauth_org_not_allowed`, `account_on_hold` | auth | `held` with a sign-in action. Never retried in a loop. Never treated as exhaustion, and never as clearance. |
| `httpConnectionFailed`, `responseStream*`, a proxy 403, DNS | connectivity | Backoff, shown. Not a quota signal. |
| An untrusted hook, a tool sandbox without network, an unwritable store | permission | A `qm doctor` action; the request channel (§11.4) |
| `usageLimitExceeded`; `rateLimitReachedType` set; `ordinaryUsageAllowed: false`; `rejected`; a `StopFailure` `rate_limit` that the probe right after confirms (until then, a suspected block on every governing window, §6.3) | exhausted | Suspend. The wake needs affirmative clearance (§9.1). |
| `credits_required`, a spend limit reached, `spendControlReached`, `billing_error` | exhausted, billing | Suspend; manual recovery only. Capacity is never bought. |
| `error` with `willRetry: true` (app-server clients); `system/api_retry`; a `PostModelRequest` failure followed by further activity in the same turn | attempt failed | No action beyond a refresh (§7.6) |
| `serverOverloaded`, `overloaded`, a retried 529 | transient | The provider retries. Not a quota signal. |

A refresh is always bounded and non-billable, and never starts a model turn (OD-4).

### 6.5 Measurement points (R5p-02)

| Point | Codex | Claude |
|---|---|---|
| Task entry | `UserPromptSubmit`: a read if the last fresh reading is older than 300 s | `UserPromptSubmit`: the last new status-line capture, else the probe if allowed |
| Before expensive work or a launch | `qm decide`, `PreToolUse(spawn_agent)`: refresh when older than 300 s | The same; the probe at most every 120 s |
| During long work | Async `PostToolUse` every 300 s or after a step; `PostModelRequest` token samples | The status line after each response (interactive); in `-p`, an async probe every 600 s |
| After a child ends | `SubagentStop` triggers a refresh and a reassessment | Same |
| While waiting, and after a reset | The owner's recheck (§9.2) | The gate's or the helper's probe |

---

## 7. Workload policy

### 7.1 Windows, units and bands (R5p-04)

- **Governing windows.** The windows that govern the *next action* (§6.2–6.3). Each carries its own unit, denominator (that window's allowance), period and reset.
- **Bands.** Each percent window gets a band from its nominal reported value, with the configurable thresholds `reduced_at = 60`, `drain_at = 80` and `suspend_at = 90`. A provider-confirmed block means suspend. The **measured band** is the most restrictive over the governing windows.
- **Spend windows.** Banded only when used and limit are both known in the same currency for the same period, as the percentage of their quotient. Otherwise only the provider's own block signal counts. Credit balances are never banded.

| Band | Behaviour enforced or instructed |
|---|---|
| normal (< 60) | Normal concurrency, including subagents when independent work is ready. The next authorized unit starts as soon as its dependencies allow. |
| reduced (60 to < 80) | At most 2 concurrent children (`PreToolUse`). The parent and existing workers keep taking steps that fit. |
| drain (80 to < 90) | No launches. Children are collected or parked (§7.7). The parent continues one bounded step at a time while steps fit. Each checkpoint triggers a reassessment. Interactive Claude creates its tick once (S3). |
| suspend (≥ 90, or a confirmed block) | No new model work. The hooks pause (§7.6) and arm a wake when recovery is qualified. |

The task can be completed in any band.

### 7.2 Cost per window

A candidate step *s* has, for each governing window *w*, a cost interval **C_w(s) = [lo, hi]** in points of *w*. A five-hour point and a weekly point are different quantities.

| Basis | Interval | Grounded? |
|---|---|---|
| `bound`: a declared upper bound per window (yours, a fixture's, or the skill's table for step classes) | [0, b]; [b, b] when declared exact or indivisible | Yes |
| `comparable`: at least 2 completed steps of the same class, each bracketed by fresh readings of *w*, with no other own work and no detected external burn (E_w = 0) in between | [max(0, min Δv_w − δ), max Δv_w + δ] over those steps. δ is the combined precision of the two bracketing readings: 1.5 points for int readings, 0 for exact ones. | Yes |
| `tokens`: the step's expected tokens times the points-per-token ratio of *w*, from at least 2 pairs of (Δv_w, Δtokens) | [k_min × t_lo, k_max × t_hi] | Yes |
| `converted`: a known cost on window *a*, carried to *b* by the ratio of paired deltas (Δv_b / Δv_a) over at least 2 shared intervals | [r_min × lo_a, r_max × hi_a] | Yes |
| none | [0, ∞) | No |

- **Lower bounds stay lower bounds.** A premature pause only ever relies on lower bounds, so each source of error is handled where it could overstate them:
  - Precision widens every measured delta by δ.
  - Samples overlapping detected external burn are dropped. Unrelated usage that went undetected can only inflate a delta, and the minimum is taken over the samples.
  - **Background usage.** Steady unrelated usage, such as another session on the same account, would inflate every sample alike. So measured deltas, and the ratios built from them, are corrected by the highest background rate seen while this task was idle, within the last hour. Without such an idle measurement, `comparable` and `tokens` bases cannot prove a crossing (§7.4 rule 4), and only a declared `bound` can.
  - **Rolling windows.** The five-hour window is described as rolling (C1). Decay during a step can only shrink a delta, so a step's lower bound stays valid. But usage aging out of the window would also lower the *projection*. Whether values fall before `resets_at` is therefore an F-C1 observation. If they do, a crossing proof on that window subtracts the highest decay rate observed, times the time since t_w plus the step's duration; with no decay rate observed, no crossing proof is made on that window.
  - Declared `bound` values are not widened. `tokens` and `converted` ratios use widened deltas.
- **Example (finding 1).** Five-hour at 50 %, weekly at 88 %, a step of 3 five-hour points and 0.1 weekly points, nothing else in flight. The projections are 53 and 88.1, both below 90: the step is admitted. A single cost applied to every window would have projected 91 on the weekly window and paused (UT-ADMIT).

### 7.3 Aligning readings, reservations and forecasts in time

For each window *w*, let its last reading R_w describe usage up to time t_w (its age bound). Own work falls into exactly one bucket at any moment:

| Term | Contains | Leaves when |
|---|---|---|
| R_w | Everything account-wide up to t_w, own and unrelated | A newer reading replaces it |
| **D_w**, unobserved own spend | Own steps, tools and children that finished after t_w: their token-estimated cost, or their reservation interval when no tokens are known. For an item that began before t_w, the lower bound assumes all of its cost fell before t_w, and the upper bound assumes all of it fell after. | A reading with t > the item's end arrives |
| **F_w**, reserved remaining cost | Running items: their admitted interval minus the spend already counted in D_w from token samples, floored at zero | The item ends; its cost then moves into D_w |
| **E_w**, external burn rate | Account-wide growth not attributed to own items: Δv_w between fresh readings minus own estimated spend over the same interval, floored at zero, in points per minute | Recomputed with each fresh reading |

- **No double counting.** R_w covers the past. D_w covers own work since t_w. F_w covers only the remainder of running work. E_w covers only unattributed usage.
- **A child that finishes before the next read** keeps counting, now in D_w, until a reading taken after its end arrives (UT-ALIGN).
- **Projection of a step.**
  - P_w(s) = [v_lo + D_lo + F_lo + C_lo, v_hi + D_hi + F_hi + C_hi + S_w].
  - [v_lo, v_hi] is the reading's precision interval (§6.1).
  - S_w is the staleness term. It is 0 while the reading is fresh (age bound ≤ 300 s), E_hi × (now − t_w) when older with E_w known, and unbounded when older with E_w unknown.
- **The forecast is not admission.** E_w × h, with h = min(time to the next checkpoint, time to *w*'s reset), enters only launch decisions and the wait schedule. It never enters the admission of a parent step or the proof of an early pause.

### 7.4 The decision rule

For the requested step *s*, and the smaller useful steps the agent names with it (`qm decide --step … --smaller …`), the threshold *T* is `suspend_at`:
- *fits(s)*: for every governing window, P_w,hi(s) < T.
- *crosses(s)*: for some governing window, P_w,lo(s) ≥ T.

| Order | Condition | Decision |
|---|---|---|
| 1 | The measured band is suspend (some v_w ≥ T, or a provider block). An active `override` from your terminal (§10.2) lifts the threshold part only, never a provider block. | `suspend` (the hooks pause, §7.6) |
| 1b | Own unobserved spend alone reaches the threshold: v_lo + D_lo + F_lo ≥ T for some window | A bounded refresh now. If none is possible, or it confirms, `suspend`. |
| 2 | *fits(s)* | `admit s` (in the drain band, only parent steps) |
| 3 | Some smaller useful step *s′* with *fits(s′)* | `shorten → s′` |
| 4 | *crosses(s_min)* for the smallest useful step, **and** every crossing window's reading is fresh, live and in scope, **and** the crossing interval's basis is grounded | `early-pause`. Records the window, the reading, D, F, the step considered and the basis. |
| 5 | Otherwise: uncertain | `admit-bounded s_min`: take the smallest useful step and measure again at its end |

- **Exact boundary.** Reaching *T* counts as crossing: P_lo = 90.0 crosses, and P_hi = 89.99 fits. A reading of 90.0 is the suspend band; a reading of 89.99 is drain (UT-ADMIT).
- **Uncertainty never pauses.** Rounding, staleness, unknown costs and unrelated usage all widen the interval. A wider interval moves a step from rule 2 or 4 to rule 3 or 5, never into a pause.
- **Launches** (children, parallel tools) need a band of reduced or better (cap 2 in reduced). The child's reservation plus E_w × h must fit for every window.

**Worked checks** (UT-ADMIT, E2E-A9):

| Case | Readings and step | Result |
|---|---|---|
| A9, 82 % | Large step [10, 10]; smaller step [0, 3]; int precision | Large crosses (81.5 + 10 ≥ 90). Smaller fits (83 + 3 < 90): `shorten`. |
| A9, 89 % + 0.5 | [0, 0.5], nothing in flight | Exact precision: 89.5 < 90, `admit`. Int precision: hi = 90.5 does not fit, and lo = 88.5 does not cross. It is the smallest step, so `admit-bounded`. The test runs in both cases. |
| A9, 89 % + 2 | [2, 2] indivisible, fresh, grounded | lo = 88.5 + 2 = 90.5 ≥ 90, so it crosses. No smaller step: `early-pause`, recorded. |
| Boundary | Exact 89.5 with an exact [0.5, 0.5] | lo = 90.0 crosses: `early-pause` when nothing smaller exists |
| Finding 1 | 50 % and 88 %; [3, 3] and [0.1, 0.1] | Int precision: 51 + 3 = 54 and 89 + 0.1 = 89.1, both fit: `admit` |
| Late child | 85 %; a child of [2, 2] started and finished after the last read | D = [2, 2], so the next step of [0, 2.5] projects to [86.5, 90.5]. It neither fits nor crosses: `shorten` if a smaller step fits, else `admit-bounded`. Had the child started before the read, D would be [0, 2]. |
| Completion | 40 %, the task done | `complete` passes in any band |

### 7.5 Reassessing an early pause

An early pause records blockers of kind `projection` (§9.1). Its cause can clear without a reset, so the owner rechecks **when the cause can have cleared**:

| Poke | From |
|---|---|
| A child finished or was reconciled; a reservation was released | `SubagentStop`, `qm child reconcile`, launch release (§7.7) |
| A new reading was stored | Any hook or `qm` refresh |
| A threshold changed | `qm settings set` from your terminal |
| You asked | `qm wake recheck` |

- **Mechanics.** A poke writes `recheck_requested_at` on the wake.
  - The helper sleeps in chunks of at most 30 s and rechecks right after the poke.
  - The cron owner rechecks at its next tick: at most 10 min plus jitter of up to 5 min (C12).
  - Without pokes, early-pause wakes still recheck every 10 min, backing off to 30 min while results stay unchanged. They never wait only for the reset.
- **What is rechecked.** The smallest authorized pending step in the checkpoint's `next_actions` (each with its per-window interval), not only the step that was rejected. The wake is eligible as soon as rule 2, 3 or 5 of §7.4 would admit that step and every other blocker is cleared.
- **Probe limits** still apply (Claude: 120 s), and each recheck costs no model turn.

### 7.6 Progress and legitimate stops

A turn may end only with completion, a supported reason or a quota decision. A status message, a checkpoint alone, or an unsupported "blocked" never satisfies a task while a step fits.

| Yield | Accepted when |
|---|---|
| `complete` | `qm task complete --evidence <step>` names a recorded verification step (tests, build or check) after the last workspace change. Or `--no-verification "<why>"`, which is accepted but shown in status. |
| `operator-input` | `qm task yield --reason operator-input --question "…"`, and the last assistant message is non-empty. No wake is armed; status shows the question. |
| `blocked` | `--evidence <step>` names a failed step whose failure is classified: a missing dependency, network blocked, a denied permission (`PostToolUseFailure`, `permission_denials`), or credentials needed. Without evidence, the Stop hook continues the agent once. |
| `approval` | A pending approval is recorded (§10.4) |
| quota | An `early-pause`, the suspend band, or a provider block (§7.4), as recorded by the hooks |
| operator | Your pause, stop, takeover or deadline (§10) |

**The `Stop` rule.**
1. The turn may end on any accepted yield of this turn, on your interrupt (Codex `Interrupt`; Claude does not fire `Stop` then, C5), or when a Codex goal owns continuation (D15).
2. Otherwise, if §7.4 would `admit`, `shorten` or `admit-bounded` the next action, it **nudges once**: "[qm-nudge T <nonce>] Authorized work remains and quota allows a bounded step: <next action> (<basis>)." This applies whatever happened earlier in the turn, so a status-only turn and a restored but idle continuation are both nudged. With no next action recorded, the nudge asks for one, or for a legitimate yield.
3. A turn that follows our nudge with no progress may end. Progress means a non-bookkeeping tool event: an edit, a non-`qm` command, a recorded step end, or a child result. The end is recorded as `stopped_without_progress` and shown in status. No wake is armed, because this is not a quota pause. Nudges are therefore bounded at one per stall; Claude's own cap is 8 (C7).
4. **The nudge's continuation.** On Claude, `decision: block` continues the conversation without a new prompt (C5). On Codex, it creates a continuation prompt that "acts as a new user prompt" (X11). Its `[qm-nudge T <nonce>]` prefix lets `UserPromptSubmit` classify it as ours, because the nonce is recorded at that `Stop` and accepted once: it never supersedes a wake or counts as a takeover (§10.3), and stage 5 may complete in that follow-up turn (§9.5). Assumption (F-X6): the reason text arrives as the prompt.

**Pausing without an extra model turn.** At suspension, the hook that observes it performs the pause from the ledger. It saves the last agent checkpoint plus what the hooks recorded since: tool events, files changed, children. It arms the wake when recovery is qualified, and spawns the owner.
- **Claude:** a synchronous `PostToolUse` returns `continue: false` at once (C7). A `PreToolUse` that denies at suspension also returns `continue: false`, because no `PostToolUse` follows a denied call. `Stop` allows the end.
- **Codex:** `PreToolUse` denies every further tool with the reason, because `continue: false` is unsupported there (X11). `Stop` returns `continue: false`. For a turn delivered through the daemon, the helper may also call `turn/interrupt` (X5).
- `qm pause` remains available for an agent that wants to leave a richer next-action note. It is never required.

**What each CLI can enforce during a long turn.**
- **Claude:** deny any tool, also inside subagents (`agent_id`); stop after the current tool (`continue: false`); deny and interrupt an approval request (`PermissionRequest`); checkpoint before compaction; continue or end at `Stop`.
- **Codex:** deny tools (`PreToolUse`), including `spawn_agent`; observe each model request (`PostModelRequest`); checkpoint before compaction; continue or end at `Stop`; interrupt a daemon-delivered turn.
- **Neither** can stop text generation in progress. That cost is small and lies within the reserve between 90 % and the provider limit.

**A failed attempt is not exhaustion.**
- **Claude:** a 429 inside the retry loop shows as `system/api_retry` (`-p`) or not at all (interactive). Terminal means `StopFailure` with `rate_limit`. A probe right after it decides whether a plan window is exhausted (§6.3); the free-form details are not relied on. With the watchdog, the request waits inside the CLI instead (C11).
- **Codex:** a `PostModelRequest` with status `failed` is only an attempt, because hooks receive no `willRetry` (X10). Terminal means the turn ends: at `Stop`, or after 30 s with no further hook activity. That turns the suspicion into a wake, and the helper's first read confirms it (S5).

**No repeated bookkeeping turns.** Context is injected only at session start, on band changes and on continuations. The hooks capture checkpoints themselves. `Stop` nudges at most once per stall. The pause needs no model turn. The restore is one command whose receipt the hook reads.

### 7.7 Children (R5p-05)

| Event | Rule |
|---|---|
| Launch (`PreToolUse` on `Agent\|Task`, or `spawn_agent\|Agent`) | Under the task lock, the launch decision (§7.4) counts every existing reservation. If allowed, it creates reservation R: `launching`, `tool_use_id`, the agent type, a per-window interval and the declared scope, all in one atomic record. Scope comes from `qm decide --launch --scope "<globs>"` just before; without one, the scope is "everything". |
| Simultaneous launches | Hooks may run in parallel (C7). The task lock serializes the compare-and-reserve, so each decision sees the others. |
| Binding | `SubagentStart` (`agent_id`, `agent_type`) binds to the oldest `launching` reservation of the same session and type. If the order cannot be established, each ambiguous child gets the union of the ambiguous scopes. |
| Failed launch | Claude: `PostToolUseFailure` of the launch tool, or no `SubagentStart` within 30 s while `Stop`'s `background_tasks` shows no unbound child (C5). Codex, which has neither: an error in the launch tool's `PostToolUse` output, or no `SubagentStart` within 30 s (X10). The reservation is released, and that pokes a waiting wake. |
| Running | The remaining cost stays in F_w (§7.3) |
| Finished | `SubagentStop` with `last_assistant_message` and transcript path: the result is saved, the cost moves to D_w, the wake is poked. On Claude v2.1.271 or later in auto mode, a child may deliver its report through the `SubagentHandback` tool; the synchronous `PostToolUse` of that call saves the report, because `last_assistant_message` then holds only a closing note. |
| Late result | A child marked `parked` or `unresolved` that later reports is saved as `finished-late`. Work overlapping it cannot have started (below), so its result is reconciled at restore. |
| Cancelled | A stop request makes it `stopping`. It becomes `stopped` only on evidence: `SubagentStop` for that `agent_id`, or, for Codex, the child thread not `active` (`thread/read`). |
| Drain | No new launches. Running children are asked to finish at their next boundary, within the collection bound (600 s). |
| Parking | Claude: the child's further tool calls are denied (`PreToolUse` with `agent_id`, C5), except `SubagentHandback`, so it can still deliver its report; denying that only makes it retry. It ends its turn on its own. No `continue: false` and no `block` is used, because those would stop the parent too. It counts as parked once `SubagentStop` fired **and** no tool event of that `agent_id` followed for 30 s. Codex tool hooks carry no `agent_id` (X10), so a child cannot be fenced alone: the skill has the parent close it (`close_agent`, X15). It counts as stopped once `SubagentStop` fired and, when the app-server is reachable, its thread is not `active`. Without that evidence, a child is `unresolved`. |
| Pending pause | While any child can still spend quota or write, status shows a pending pause |

**Overlapping and independent work.** An `unresolved` child blocks every step whose declared write set overlaps its scope, and blocks continuation of the task (§9.6) until it is reconciled with evidence. Reconciliation means a stop signal, plus the files changed since the child started recorded as its effects. **On Claude only**, independent parent work may proceed while a child is unresolved when two things are established. On Codex, the hooks cannot tell a child's tool calls from the parent's (X10), so an unresolved child blocks all overlapping work and continuation. The conditions are:
- **Cost:** the step fits with the child's full remaining reservation still counted.
- **Separation:** the child has a declared scope, and the step's declared write set is disjoint from it. `PreToolUse` enforces it for file-edit tools, whose paths are known. Shell commands in such a step run only when the step was declared with that write set, and the journal records the declaration.

---

## 8. Checkpoints

### 8.1 Content (R5p-06)

`tasks/<task>/checkpoints/<rev>.json` (`schema: 2`) records:
- **Objective and constraints**, as you gave them: a digest and the full text of the prompt that opened the task, in the private store, plus the agent's restatement. Earlier turns of the conversation are never stored.
- **Session:** provider session or thread id, surface (TUI, exec, interactive, print), cwd, model, permission mode, sandbox mode, transcript path, account digest, authentication method and billing posture (§9.6).
- **Workspace:** the snapshot of §8.2.
- **Progress:** completed steps with their evidence and effects (§8.3); unchecked work; `unverified_since`.
- **In flight:** children (§7.7), reservations, unfinished tool calls, uncertain effects.
- **Next actions:** ordered smallest first, each with its per-window cost interval and basis (§7.2). This is what an early-pause recheck evaluates.
- **The pause:** reason, blockers (§9.1) and the decision record.
- **The wake:** id, owner, standby, state, next check with zone.
- **Your fields:** deadline, `auto_continue`, owner (agent or operator), and the task generation that every later decision checks.

### 8.2 Workspace snapshot

| Element | How |
|---|---|
| Revision | `git rev-parse HEAD`, branch, upstream; the common directory (to recognize linked worktrees); an in-progress operation (rebase, merge, cherry-pick, bisect) |
| Changes | `git status --porcelain=v2 -z --untracked-files=all`. The XY status separates **staged** from **worktree** changes. Renames and copies keep both paths. Deletions are recorded with their HEAD and index object names. Submodules are flagged. |
| Content | Per changed path, `lstat`: type, size, mode, `mtime_ns`. The index object name (from porcelain v2) identifies the staged content. A SHA-256 of the worktree content is taken for regular files up to 8 MiB; larger files record size and mtime only and are marked `large`. |
| Symlinks | The link text (`readlink`), never followed. A symlink pointing outside the worktree is flagged, and its target is never read. |
| Bounds | At most 5,000 paths and a 3 s budget. Beyond either, the snapshot is marked `truncated` with counts. Ignored files are not inspected. |
| Outside Git | Only paths named by steps (§8.3), with lstat data |

### 8.3 Tool calls and side effects

- **Completed steps** record their effects: commits created (hashes, from `HEAD` moving), files changed (digests before and after), and commands with exit status and an output digest. A continuation is told exactly which steps are complete, so it does not repeat them.
- **Unfinished tool calls.** A `PreToolUse` with no matching `PostToolUse` or `PostToolUseFailure` (same `tool_use_id`) is recorded as in flight, with the tool name, a redacted 200-character command summary and the start time. The restore context says: verify the outcome of this call before repeating it.
- **External effects.** A step declares them with `qm step start --effect "<description>"`. Shell commands matching a conservative list are also tagged `effect_possible`: network writes (`curl`/`wget` with POST, PUT or DELETE), publishing, pushing, `ssh`/`scp`, deploy tools. A tagged step that did not end is `effect_uncertain`. The restore context forbids repeating it before it is verified.

### 8.4 Saving and compaction

- **When:**
  - at each step end (`qm step end --next …`);
  - on band changes;
  - at `Stop`;
  - at a pause;
  - every 300 s through the async `PostToolUse`;
  - **before compaction**, through `PreCompact` on both CLIs (C5, X10). It saves without blocking.
  
  After compaction, `SessionStart` with source `compact` re-injects the task context. When the agent forgot to checkpoint, the hooks save one from the ledger.
- **How:**
  1. Write a temporary file in the same directory (0600) and `fsync` it.
  2. `rename` it into place and `fsync` the directory.
  3. Replace `head.json` (`{rev, sha256}`) the same way.
  
  At most 1 MiB per checkpoint (fields truncated with flags). The last 20 revisions are kept. A crash leaves the previous revision intact (IT-CKPT-CRASH).
- **Uncommitted work** stays as it is. The runtime never commits, stashes, resets or checks out. Diff copies are optional (`checkpoint.store_diff`, default off).

### 8.5 A limit enforced before the next observation

When a step ends in a provider-confirmed block (S5), the restore point is the last durable checkpoint, N. `unverified_since: N` lists the snapshot differences from N and the tool events after N's time. The continuation re-verifies them before relying on them (R5p-03).

---

## 9. Wakes and continuation

### 9.1 Blockers and affirmative clearance (R5p-03, R5p-07, R5p-08)

A wake records **blockers**: every reason it cannot continue yet, each with the window key and scope, the value at the time and its clearing rule. The rule is the same whoever owns the wake: helper, session cron, or a provider-native mechanism (§9.8). **Every blocker must be cleared by its own affirmative evidence.**

| Blocker | Cleared only by | Never cleared by |
|---|---|---|
| `threshold` on window *w* | A fresh, live, in-scope reading of the same key and scope, under which the smallest pending step passes §7.4 rules 2, 3 or 5 | An elapsed reset; a missing or dropped window; a cached or throttled probe; a status-line redraw or a new `prompt_id`; a reading for another key or account |
| `projection` (early pause) | The same, with D, F and the step re-evaluated (§7.5) | Time alone |
| `exhausted` (Codex) | A fresh read with `ordinaryUsageAllowed: true`, `rateLimitReachedType: null`, `spendControlReached` not true, and every governing window passing §7.4 | `ordinaryUsageAllowed: null` (unavailable); percentages or reset times alone (X1) |
| `exhausted` (Claude) | A fresh probe whose row for the blocking meter, and every other governing row, passes §7.4 | A five-hour reset while the weekly row is missing, cached or still blocking |
| `auth` | A successful authenticated read, after which the quota blockers are evaluated on their own | Anything else; auth never counts as quota evidence |
| `billing` | Nothing automatic: manual only | — |
| `child` | Reconciliation with evidence (§7.7) | — |
| `approval` | Your decision (§10.4) | — |
| `writer`, `bridge` | The lease becoming free, with no secondary signal of another writer (§9.4) | — |
| `operator` | Your release or resume from your terminal (§10.2) | Any ambiguous source |

- **Governing windows that never blocked** must also be fresh and pass at wake time.
- **The required tests (UT-BLOCKER):**
  - Codex `ordinaryUsageAllowed` going from `false` to `null` keeps the wake waiting ("unavailable"); `true` clears that blocker when the windows also pass.
  - A Claude five-hour reset while the weekly reading is missing keeps waiting: the five-hour blocker clears, the weekly one does not.
  - A throttled probe waits until the throttle time.
  - Auth and billing failures each keep their own class.

### 9.2 Wake record and states (R5p-07)

`wakes/<wake>.json`. The id `w-<task>-<rev>` is deterministic, so arming is idempotent. Every transition is a compare-and-set on a `generation` under the wake lock, and is journalled. A task has at most one non-terminal wake. Arming revision N cancels any older one.

| From | Event | To |
|---|---|---|
| — | A pause (hook-side or `qm pause`) with recovery qualified | `armed` |
| — | A pause where recovery is not qualified (§5.3) | `held(manual-only)` |
| armed | Owner bound: helper holding the owner lock; cron bound; native owner inferred | `waiting` |
| waiting | `next_check_at` reached, or a poke (§7.5) | `checking` |
| checking | A blocker stays uncleared | `waiting`, with the next check and reason |
| checking | All blockers cleared and revalidation passed (§9.6) | `dispatching` (write-ahead, with a lease claim) |
| dispatching | The gate admits the dispatch | `delivering` |
| dispatching | The gate blocks it because something invalidated it first | The terminal state of that cause |
| dispatching | The CLI process could not be started at all (a spawn error; no CLI ran), first time | `checking` (attempt 2) |
| dispatching | Our gate blocked D (a block record) and there is evidence that no model turn ran: no `turn/started` for D, or `num_turns` 0 and no assistant message in its stream | `waiting`; a later dispatch uses a new id |
| dispatching | The dispatch process is gone without stage 2, or attempt 2 also failed to start | `held(uncertain-delivery)` |
| dispatching | A writer that is not the dispatch opens the session before admission (§9.4 rule 0) | `waiting(writer)` |
| delivering | The next action is observed (§9.5) | `delivered` (terminal) |
| delivering | A stage times out, or the process died after admission | `held(<stage>)`; never resent |
| delivering | Your action during the continuation | `taken-over` (terminal) |
| waiting, checking | Owner lost within the same boot (§9.7) | Owner respawned, or `held(owner-lost)` |
| any non-terminal | A new boot id at the first start (a stopped sandbox, §10.6) | `held(sandbox-stopped)` |
| any non-terminal | Your pause, cancel, stop, takeover; your new prompt; a selection change; completion; deadline; disable | `cancelled`, `superseded` or `invalidated`, with the reason |
| any non-terminal | Retirement (§10.5) | `retired` |

- **Schedule.**
  - With a known reset, the first check is at `resets_at` + 120 s; early-pause wakes recheck as in §7.5.
  - Without a reset time, or while evidence stays insufficient, checks back off: 300, 600, 1,200, 2,400, then 3,600 s.
  - A throttled probe delays the next check to its throttle time.
  - Checking stops at the deadline, or after 8 days, which covers weekly windows. The wake then holds.
  - Status always shows the next check or the hold reason. Waiting consumes no model turn.

### 9.3 Owners, attached and detached

| Configuration | Owner (may dispatch) | Standby | Survives the CLI exiting | Recheck |
|---|---|---|---|---|
| Codex TUI on the daemon (K-4) | Helper, delivering through the daemon | — | Yes; after exit it delivers by `exec resume` or the daemon (K-5) | `account/rateLimits/read` |
| Codex TUI without the daemon | Helper, which **does not dispatch while the TUI's writer is live** (K-7) | — | Yes; delivers detached after exit | The same |
| Codex exec | Helper | — | Yes (K-5) | The same |
| Claude interactive | The task's tick cron (S3), while the session is alive | Helper, watching liveness | Yes, through a recorded handoff to the helper once the writer is gone (K-5) | The probe, in the gate |
| Claude `-p` | Helper | — | Yes (K-5) | The probe |
| A native mechanism (§9.8) | Owner of record; ours wait | Ours, by recorded handoff only | As that mechanism | Its own, plus our gate |
| Not qualified, or `recovery = manual` | None: `held(manual-only)`, with the exact action | — | — | — |

- **The helper** is started with a double fork and `setsid`, umask 077, its standard streams going to capped files in the store, and a sanitized environment.
  - It holds an exclusive owner lock on its wake for its lifetime, so a second helper exits at once.
  - It sleeps in chunks of at most 30 s, re-reading the record after each. A cancellation also sends SIGTERM after checking the recorded pid, start time and boot id.
  - It stays alive until its dispatch settles: delivered, held or terminal. Meanwhile it can interrupt the turn on a takeover or an unanswered approval (§9.4, §10.4). If it is lost anyway, the CLI goes on; the hooks still enforce a takeover; an unanswered daemon approval then waits for you, as status shows.
  - It is not a supervisor. There is one helper per pending wake, and it has no authority beyond that checkpoint.
- **Handoffs.** A handoff is written as an intent `{from, to, nonce}` and completed by the receiving side. A cron-to-helper handoff completes only once the session's writer is provably gone. Only the holder of the current `owner.generation` may dispatch.

### 9.4 One writer per session (R5p-08, R5p-09)

`sessions/<provider>-<id digest>/lease.json`, under its own lock:

| Field | Written by |
|---|---|
| `writers` | `SessionStart` of each hooked CLI process on the session. Each records pid, start time and boot id, its surface, its role (`interactive`, `exec`, `print`, `daemon`, `dispatch` when it carries `QM_DISPATCH_ID`, `bridge`, §18) and when it was last seen. |
| `turn` | The `UserPromptSubmit` that admits a prompt sets it to that writer; `Stop`, `StopFailure`, `SessionEnd` or the writer's death clears it |
| `claim` | The helper, before it starts a dispatch: D, the wake generation, the task generation, and then the dispatch process's pid and start time |

**Rules, applied in every writer's `SessionStart` and `UserPromptSubmit`, under the lease lock, which is never held while waiting:**
0. **A writer opening the session revokes a pending claim.** When a writer that is not D's process registers on the bound session before admission, the claim is revoked. The wake returns to `waiting(writer)`, not superseded: you may only be looking. D's gate then blocks D. Once that writer exits, a new dispatch D′ may follow, because D is provably undelivered (§9.7). A prompt from that writer supersedes it (rule 2).
1. **Admission compare-and-set.** A prompt that carries dispatch D is admitted only if all hold:
   - D matches the claim, the wake generation and the task generation;
   - **no other live writer is registered on the session at all**;
   - no invalidator has arrived;
   - the clearance is still fresh (within the acknowledgement window).
   
   Admission sets `turn` and moves the wake to `delivering`. **This compare-and-set is the point where cancellation stops winning.**
2. **Before admission, you win.** A prompt that is not D's (yours, or unclassified), or any control of yours, revokes the claim: the wake is superseded and the task generation incremented.
   - The hook revokes under the lease lock, then releases it. If D's process is alive, the hook sends it SIGTERM, after checking its pid, start time and boot id; D was never admitted. It then waits up to 10 s, without any lock, for the process to exit; D's gate blocks D if it arrives first. If the process still lives after 10 s, your prompt is blocked with "a stale continuation is still exiting; send again in a moment", so two writers never overlap. No refresh runs on this path, so the wait fits the hook's 60 s timeout.
   - Then your prompt is admitted. In the attached paths (cron in the same process, daemon), there is no second process, and your prompt is admitted at once.
3. **After admission, the continuation owns the turn.** Your prompt in **another** process records a takeover and fences the task (generation incremented). The continuation stops at its next hook. On Claude, `PreToolUse` denies with `continue: false`, and a running tool's `PostToolUse` returns `continue: false`; no `PostToolUse` follows a denied call. On Codex, `PreToolUse` denies, and the helper calls `turn/interrupt` on the daemon or sends SIGINT to the dispatch process after 10 s. Your prompt is blocked with: "an automatic continuation is stopping; after it exits, reopen this session (`/resume` or restart) so you see its work." This is U-1. **A writer whose `SessionStart` falls while a continuation runs is marked stale.** Its prompts are blocked with the same message until it restarts after the continuation has ended, because its view of the transcript predates the continuation's work (C13).
4. **In the same process** (Claude cron, Codex daemon with the TUI attached), the CLI already serializes turns, and nothing is blocked. A new prompt of yours is recorded as a takeover. An interrupt is recorded at once on Codex (`Interrupt`). Claude fires no hook on an interrupt (C5), so there it is recorded as a takeover at your next prompt in that session. Until then the wake stays `delivering`; if you never type, a stage timeout ends it `held(<stage>)`.
5. **Writers without our hooks** are seen through secondary signals: an untrusted hook, a `--settings` override, another tool. For Claude, `claude agents --json` lists a live session with that id (C13). For Codex, `thread/loaded/list` on the daemon (X5), and a process scan for `codex` with the thread id in its arguments or the worktree as its cwd. Any such signal holds the wake with "another writer may be active".
6. **Liveness** is pid plus start time plus boot id. Dead writers are pruned at every lease access.

**Qualifying the modes.**
- **Attached** recovery is claimed only where the owner delivers through the existing writer: the cron inside the same Claude process, or `turn/start` on the daemon that the TUI uses.
- **Detached** recovery is claimed only where every writer that could appear is hooked, so the compare-and-set can enforce rules 1–3.
- **Where exclusivity cannot be established,** the checkpoint is kept and status names the recovery mode that remains. Examples: a Codex TUI with `--no-daemon`, or a session open in an unhooked process.

### 9.5 Delivery stages (R5p-08)

| Stage | Codex `exec resume` | Codex through the daemon | Claude `-p --resume` | Claude cron (attached) |
|---|---|---|---|---|
| 1 `attempted` | `dispatching` with D and the claim written before exec | The same, before `turn/start` with `clientUserMessageId = D` | The same, before spawn | The gate's own decision to admit the tick |
| 2 `admitted` | Our gate in a process carrying `QM_DISPATCH_ID = D`, `session_id = T`, prompt marker D: compare-and-set done; `turn_id` recorded; the hook's `model` equals the recorded model (X10) | Gate with `session_id = T` and marker D (the daemon has no D env); `turn_id` and `model` checked likewise | Gate with env D, `session_id = S` and `CLAUDE_CODE_SESSION_ID = S` (C9); `prompt_id` recorded; the model from the dispatch's `SessionStart`, else its stream's `system/init` (C14), equals the recorded one | Gate compare-and-set on the tick; `prompt_id` recorded. The model is the open session's: recorded at its `SessionStart` and updated by `PostModelSwitch` (C5), which also reports automatic fallbacks. It must equal the recorded model. |
| 3 `turn_started` | A later hook with the same `turn_id` that only model activity causes (`PreToolUse`, a `PostModelRequest` that completed) | `turn/started` whose user item has `clientId = D` (Assumption F-X4), and a hook with that `turn_id` | A later hook with the same `prompt_id` (`PreToolUse`, `PostToolUse`, `Stop`) | The same |
| 4 `restored` | `PostToolUse` in T for `qm restore --dispatch D`, whose output carries the receipt `QM-RESTORED D <digest>` (first and last line). The record notes whether that output held any marker-shaped token (`QM-` and 8 hex), which a test requires to be absent. | The same | `PostToolUse(Bash)` in S, same `prompt_id`, receipt in `stdout` | The same |
| 5 `next_action` | A non-bookkeeping tool event in the same turn, or in the follow-up turn of our own `[qm-nudge` (§7.6), matching the checkpoint's next action (a listed path or command class); or `qm step start --dispatch D` followed by one | The same | The same, within the same `prompt_id` | The same |

- **Not enough on its own:** Claude `system/init` with the right id; Codex `thread.started`; a `turn/started` without the `clientId` match; a marker in history (a blocked prompt can be recorded too, C6); an exit status of 0.
- **Timeouts:** stage 2 within 120 s of the attempt; stage 3 within 120 s of admission; stage 4 within 600 s; stage 5 within 900 s.
- **A model mismatch at stage 2:** the dispatch prompt is blocked (Codex), or the run is fenced at its first hook (Claude). No step runs, and the wake holds `model-changed`.
- **On a timeout:** `held(<stage>)`, with what to inspect. The `Stop` rule (§7.6) gives a restored but idle continuation its one nudge before that. Nothing is resent once its CLI has started, except a dispatch our gate blocked, where a block record plus evidence of no model turn exists (no `turn/started` for D, or `num_turns` 0 and no assistant message in its stream).
- **Correlation keys** are journalled per stage: D, the session or thread id, the turn or prompt id, and the writer instance. A copied marker fails rule 1 of §9.4: wrong session, wrong process, D already admitted, or a stale generation.

### 9.6 Revalidation at wake (R5p-08, R5p-09)

The owner, or the gate for attached delivery, checks in this order. The first failure decides.

| # | Check | On failure |
|---|---|---|
| 1 | The project is enabled and not `retiring`; the installed revision verifies; **our gate will run in the target CLI**: on Codex, `hooks/list` shows our entries `trusted` (X12); on Claude, the plugin is enabled at local scope and its cache copy verifies | `invalidated` or `retired`; `held(hooks-inactive)` |
| 2 | The task is unfinished, owned by the agent, not paused, taken over, stopped or superseded; the task generation matches | `invalidated` |
| 3 | The deadline has not passed | `invalidated(expired)` |
| 4 | Every blocker is affirmatively cleared (§9.1) | `waiting` |
| 5 | **Account:** the identity digest equals the recorded one, from `account/read` or `claude auth status`, plus the probe's own check. On Claude, the digest is `configDirectory` plus `authMethod`, so a switch within the same directory is not detectable (§6.1, K21). | `held(account-changed)` |
| 6 | **Billing posture** is unchanged: Codex account type `chatgpt`, no usage-billed credential; Claude `authMethod` `claude.ai`, with no API-key variable in the dispatch environment that the session did not have. Continuing would never rely on usage credits or a reset credit. | `held(billing-changed)` |
| 7 | **Model:** the continuation's model equals the recorded one. It is never passed or switched. The CLI picks it at start, so it is verified at stage 2 (§9.5). | `held(model-changed)` |
| 8 | **Worktree:** the same path, common directory and branch, with no Git operation in progress. A changed `HEAD` or files are reconciled in the continuation, not here. | `held(worktree-changed)` |
| 9 | **Permissions:** the dispatch uses exactly the recorded mode and sandbox. A headless dispatch also needs K-8 or a mode that does not prompt. | `held(permissions)`, or "continue interactively" |
| 10 | **Selection:** no prompt of yours reached another session of this worktree since the pause. Never selected by recency (R1a). | `superseded(selection-changed)` |
| 11 | **Children:** none unresolved | `held(child)` |
| 12 | **Writers:** the lease is free and no secondary signal shows another writer or a bridge-owned task (§9.4, §18) | `waiting` while busy; `held` if it never frees within the deadline |

### 9.7 Locks and recovery of interrupted transitions

**Locks.** `flock` on dedicated lock files, always taken in this order: registry, project, task, lease, wake. Admission and claim creation update the lease and then the wake under both locks. No hook waits while holding a lock (§9.4 rule 2). No provider call is made while holding a task, wake or lease lock. The helper's owner lock is separate and held for its lifetime. The kernel releases every lock when its holder dies, so a crash never leaves one held.

| Transition | Write-ahead record | If the process dies in between | Why there is no duplicate, no blocked cancellation and no dependency |
|---|---|---|---|
| Checkpoint → wake | The checkpoint holds `pause.wake_intent = W` | Reconcile creates W if absent; marks the intent superseded if a newer prompt came | W's id is deterministic; creation is create-if-absent |
| Wake → helper | `owner_intent: helper`, with a spawn nonce | Reconcile spawns when no live process holds W's owner lock | The owner lock admits one helper |
| Cron creation → binding | `tick_intent` with the tick text `[qm-tick T]` | Bound from `Stop`'s `session_crons` (C5), or at the tick's first fire | Ticks carry T; binding is idempotent; unknown ticks are blocked |
| Owner handoff | `handoff {from, to, nonce}` | Completed when `from` is provably gone; otherwise `from` stays | Only the current `owner.generation` dispatches |
| Dispatch attempt | `dispatching {D, attempt, attempted_at}` and the lease claim | A new dispatch is allowed only after a spawn error, where no CLI process ever ran (attempt 2, once), or for a dispatch our gate blocked, where a block record plus evidence of no model turn exists (no `turn/started` for D, or `num_turns` 0 and no assistant message in its stream). A block record alone is not enough, because a hook that timed out may have let the prompt through (X11). In every other case, the wake is `held(uncertain-delivery)`: a dead process, or a missing `gate_entered(D)` (our gate may have been skipped, X12). The hold shows the evidence to inspect: the captured stream, `thread/turns/list`, the transcript. | No prompt that may have reached the model is ever re-sent |
| Gate entry → admission | `gate_entered(D)`, then the admission compare-and-set | Process dead: `held(uncertain)` | No replay after gate entry |
| Admission → stages 3–5 | One record per stage | Process alive: wait within the timeouts. Dead: the last stage decides (`delivered`, or `held(partial)`). | Never resent |
| Cancellation | A compare-and-set on the wake, generation incremented | — | Needs no owner lock. The helper sees it within 30 s; the gate checks generations. A crashed owner cannot block it. |
| Terminal cleanup | Terminal state; claim cleared; ticks listed for retirement | Reconcile clears claims and locks of dead writers | — |

- **Reconcile** runs at every hook entry (cheaply, only when the project's intent marker is set), at every `qm` call and helper start, and fully at the first `SessionStart` of a boot.
- **The resumed CLI never depends on the helper:**
  - dispatch processes get `setsid`, stdin from a file and stdout to files, never pipes;
  - all evidence comes from hooks inside the CLI;
  - a daemon turn runs in the daemon. The helper keeps its connection for `turn/interrupt`; if it disconnects, the turn continues (Assumption F-X4);
  - the spawned stdio app-server serves reads only.
- **Process loss in the same boot.** A dead helper is noticed by the next reconcile: any hook or `qm` call in the project, or the next start. There is no supervisor (spec scope), so until then `qm status` shows "owner lost" (K16).

### 9.8 Provider-native continuation owners (R5p-07)

| Mechanism | Detected by | Rule |
|---|---|---|
| Claude usage-limit wait (C10) | `StopFailure` `rate_limit` in an interactive claude.ai session with `autoContinueAtUsageLimit` not false, where the probe right after it shows a session or weekly window exhausted with its reset within 24 h | Owner of record. The native continuation prompt is the next prompt after `quota_auto_resume_fired` for that session (within 120 s); otherwise a prompt counts as yours. Assumption: the notification precedes the prompt. It is undocumented, and no Phase F run can provoke it without a real limit, so Stage L records it whenever a real limit occurs. If the order is reversed, the native continuation counts as yours: it supersedes W and runs ungated, and if a window still blocks it fails again and the native wait restarts (at most three times); then you continue manually. Whether our tick, fired and blocked during the native wait, ends that wait is undocumented too. If it does, the tick, already bound, becomes owner by recorded handoff. Both paths pass the same gate, so there is no double delivery. Our marker gate applies §9.1 to it. If a blocker stays uncleared, the gate blocks it, which ends the native wait (C10). W then passes, by recorded handoff, to the task's tick if bound, otherwise to `held`; detached after exit through the standby helper. **No native fire by reset + 15 min is treated as your cancellation (Esc fires nothing): `held`, never taken over silently.** |
| Claude retry watchdog (C11) | Its variables in the session environment at `SessionStart` | The request waits inside the CLI, and no new prompt comes. Owner of record; we arm nothing. The policy applies again at the next hook. |
| Codex goal (X8) | `thread/goal/get`, when reachable, or goal context in hooks shows `active` or `usageLimited` on the bound thread | A competing owner. R5p never mutates it. `Stop` does not force continuation while it is active. At a pause, status reads "a native goal owns continuation of T; R5p will not dispatch; to use R5p instead, pause the goal (`/goal pause`) and run `qm resume`". If F-X6 shows goal turns fire `UserPromptSubmit`, our gate applies §9.1 to them too. |
| Your own crons and `/loop` | `session_crons` prompts that are not our tick | Not ours; they never supersede our wake, and run under the band context |

This resolves Revision 1's conflict between S5 ("the helper takes over") and §9.6 ("never take over silently"). A handoff after a blocked native continuation is explicit, recorded and shown. A native wait that ended without firing is treated as cancelled.

### 9.9 Restore and reconcile

`qm restore --dispatch D` prints the receipt line, the restore context, and the receipt line again:
- objective and constraints;
- completed steps (not to be rerun) and their effects;
- unchecked work;
- `unverified_since`;
- unfinished tool calls and uncertain effects (verify first);
- children and their outcomes, including late results;
- edits since the checkpoint (a changed `HEAD`, changed digests, new or deleted files);
- the next actions, smallest first;
- the instruction to re-verify and reconcile before acting.

The context comes only from the task's own records. It never includes earlier turns of the conversation, so a code word you gave before the task cannot reach the model through it (L-4).

The agent then takes the next step under the same policy, across further windows, until the objective is met or you intervene. Each pause reuses the same machinery (E2E-CYCLE).

---

## 10. Operator control

### 10.1 What you see (R5p-09)

`qm status` (or `qm status --json`) shows:
- **Windows.** The limiting window: used, source, proof, freshness and `observed_at` with zone. Every governing window, with the unused ones listed apart.
- **Load.** The measured band and the launch band; D, F and E per window; the work in flight; pending children.
- **The pause.** The reason and its decision record. The blockers, each with its clearing state.
- **The wake.** Owner, standby, state and generation. The next check with zone, or the hold reason. The delivery stage, while dispatching.
- **Recovery.** The level qualified for each surface, with K-1 … K-9 as passed, failed or unknown.
- **Waiting on you.** Pending approvals; ticks still retiring.
- **The exact manual action.**

A one-line form appears in the hook context and in each blocked tick. A typed `qm: status` line inside the CLI shows it as the block reason, with no model turn.

### 10.2 Controls and their authority

**Authority classes.**
- **Reductions** stop or narrow automatic work. They are accepted from any channel: your terminal; a typed control line inside the CLI (`qm: pause`, `qm: cancel`, `qm: stop`, `qm: status`, exact syntax), which the `UserPromptSubmit` hook executes and then blocks, so no model turn runs and it works with quota exhausted; and the agent running `qm` on your words.
- **Increases** extend what automatic work may do. They are accepted **only from your terminal** (U-5). `qm` refuses an increase when an ancestor process is a `claude` or `codex` process, or when `CLAUDECODE`, `CLAUDE_CODE_SESSION_ID`, `QM_DISPATCH_ID` or `QM_PROBE` is set. `PreToolUse` also denies the model's tool calls that invoke an increase.
- **Limit.** A model deliberately evading these checks with arbitrary code is out of scope. The agent can already write the workspace. The store lies outside it, and is unwritable from Codex's sandbox.

| Command | Class | Effect |
|---|---|---|
| `qm control pause [--indefinite]` | reduction | The task is `paused_by_operator` and every wake is cancelled. Nothing continues automatically until a release or resume. |
| `qm wake cancel` | reduction | Cancels the wake; the checkpoint remains for a manual resume |
| `qm control stop` | reduction | The task is stopped (terminal) and the wake cancelled |
| `qm control takeover` | reduction in effect; **terminal only** | You own the task: the wake is cancelled, any running continuation is fenced (§9.4), and `Stop` no longer continues on its own. From an ambiguous source, the same request is recorded as a pause, and you are told to run the command in your terminal to take over. |
| `qm wake status [--json]` | read-only | The wake's state, owner, blockers, next check with zone, and delivery stage |
| `qm wake recheck` | neutral | Pokes the owner (§7.5); no authority |
| `qm wake resolve <W> --delivered` | reduction | Closes an uncertain wake as delivered |
| `qm wake resolve <W> --not-delivered` | increase | Permits one new dispatch after you have checked the session |
| `qm control release` | increase | Hands the task back to the agent. Automatic continuation is armed again only by a new pause. |
| `qm resume [--task <id>]` | read-only | Prints the exact manual command for the bound session (`codex resume <T>` or `claude --resume <S>`, then "continue the checkpointed task") and the conflicts still to resolve |
| `qm resume --dispatch` | increase | Delivers through §9.5 once the conflicts are resolved |
| `qm control override --until <ISO>` | increase | Lets the agent continue above `suspend_at`, never past a provider block, until the given time |
| `qm settings set …`, `qm settings reset` | increase when any effective value rises, including a reset that undoes a lowered threshold; otherwise a reduction | Changes effective settings and pokes the owner |
| `qm task deadline --at <ISO>` | reduction if it adds or shortens a deadline; increase if it extends one | The agent never sets or extends a deadline on its own |

A prompt of yours while the band is suspend is never blocked. The context then tells the agent to report status and ask before costly work. Continuing above the threshold needs `override` or a raised threshold from your terminal.

### 10.3 Invalidation and precedence

**Invalidators.** Each one invalidates automatic continuation, with a recorded reason:
- your pause, stop or takeover;
- a finished task;
- an expired deadline;
- a prompt of yours, or a different selected session;
- disable or retirement.

**A new prompt supersedes an old checkpoint.** The checkpoint stays available for a manual resume. §9.4 defines where your prompt wins against a dispatch.

**Classifying prompts.** `UserPromptSubmit` cannot see a prompt's origin (C6), so the hooks classify:
- our tick or dispatch marker, by its exact text plus its correlation (§9.5);
- the native continuation, by the notification just before it (§9.8);
- a typed control line, by exact syntax;
- our own `Stop` nudge, by its `[qm-nudge T <nonce>]` prefix with the nonce that `Stop` recorded, accepted once (§7.6). It never supersedes a wake or counts as a takeover. A typed or copied prefix without the live nonce is yours.
- **a child report**, by content: a prompt that contains the saved result of a *reserved* child of this session, from its `SubagentStop` or `SubagentHandback` (§7.7). A prompt merely arriving soon after a `SubagentStop` does not qualify; nor do Claude's internal agents, which hold no reservation.
  - While the task is paused or a wake waits, such a report is blocked, so no parent turn runs during suspension, and the wake is poked rather than superseded.
  - While the task runs, it passes.
  - Anything that does not match is yours, so your own prompt is never blocked by this rule.
  - Assumption: the report prompt carries the child's result text; Stage L records whether it does.
- everything else is **yours**. It supersedes a waiting wake, the safe direction, but it never authorizes anything. This includes a cross-session message, which cannot be told apart (C6). R5p never sets up cross-session messaging, so this only matters if you do (K22).

Child reports and peer messages therefore cannot authorize a takeover, an override or a deadline extension (UT-AUTH). A copied marker fails rule 1 of §9.4.

**Your permissions, account, billing and sandbox stay in force.** A continuation uses the recorded posture. Denials stay denials (§9.6). A pause grants no authority to create a root, switch model or account, buy capacity, redeem resets, send nudges or extend a deadline (SA-5).

### 10.4 Pending approvals

| Path | When a continuation needs your approval |
|---|---|
| Claude `-p` continuation | Our `PermissionRequest` hook in the dispatch process (it carries `QM_DISPATCH_ID`) returns deny with "approval needed; recorded for you" and `interrupt`. It records `pending_approval`: tool, redacted summary, session and time. In `-p`, the call would be denied anyway (C13). Assumption (F-C5): the hook fires for that auto-deny. |
| Codex exec continuation | Our `PermissionRequest` hook records and denies in the same way (X10). Assumption (F-X5): it fires in exec. |
| Codex through the daemon | The helper never answers approval requests (X6). If an attached TUI answers, the turn goes on. If none answers within 120 s, the helper interrupts the turn and records `pending_approval`. Routing is an Assumption (F-X4). |
| Attached (TUI or Claude interactive) | The CLI asks you as usual (C10); the wake is not involved |

The task then shows `awaiting-approval`, and the wake is `held(approval)`. The approval reaches you through:
- the top line of `qm status`;
- the hold reason;
- the next `SessionStart` context in any session of the project;
- each blocked tick's reason, for attached Claude.

Each names the tool, the summary and `codex resume <T>` or `claude --resume <S>` to answer interactively. Nothing approves it automatically.

### 10.5 Retiring wakes on disable and removal (R5p-01)

**`disable --project P`:**
1. **Retiring.** The registry marks P `retiring` on both CLIs. From then on, every hook in P is inert except these duties:
   - the marker gate, which blocks our ticks;
   - the general `UserPromptSubmit` entry, which adds the `CronDelete` instruction to your next prompt in a session that still has a tick;
   - `Stop`, which checks `session_crons`;
   - while any admitted continuation of P still runs, the fencing in `PreToolUse` and `PostToolUse` (§9.4 rule 3).
   
   Every wake of P becomes `retired`.
2. **Helpers.** Each helper gets SIGTERM, after its pid, start time and boot id are checked, and is waited for up to 10 s.
   - A dispatch not yet admitted has its claim revoked.
   - An admitted one is fenced (§9.4 rule 3). `disable` itself sends SIGINT to the dispatch process, after checking its pid, start time and boot id, rather than relying on the helper it just stopped. It waits up to 60 s, then reports what still runs.
3. **Claude ticks.** Each bound tick is listed with its session, cron id, creation time and expiry (creation + 30 days, C12).
   - While any is listed, P's plugin stays enabled in **retiring mode**. The gate blocks our ticks. Your next prompt in that session gets the instruction to `CronDelete` it, inside a turn you start anyway.
   - A tick is resolved when `Stop`'s `session_crons` no longer lists it, or when its expiry passes (U-2). Then the plugin is disabled at local scope and our status-line value removed (§11.2).
4. **Codex.** It has no crons. P stays `retiring` only until no admitted continuation runs, then becomes disabled. If no other project still uses them, our hook entries are removed and a `[[skills.config]] … enabled = false` block is appended (X14).

**Hook failure and timeout:**
- **Claude.** `UserPromptSubmit` has no matcher, so every entry runs on every prompt (C6). `onFailure: "block"` is therefore **not** used: a failing entry would block every prompt of yours.
  - The marker gate is a minimal POSIX-sh entry point. It decides from the raw input whether the prompt carries `[qm-tick` or `[qm-wake`, and makes one `test -e` for a pending native continuation. Every other prompt exits 0 at once, without Python or the store.
  - Only for our prompts does it run the runtime, under `timeout 45` within the hook's 60 s, and it exits 2 (block) on any failure or timeout. A crashed or slow runtime therefore blocks our ticks and dispatches, while your prompts never depend on it.
  - The remaining failure is an entry point that cannot start at all, for example a deleted plugin copy. Claude then treats the hook as non-blocking, so a tick reaches the model as one small turn. No dispatch can follow, because the helper checks before each dispatch that the gate will run (§9.6 check 1).
- **Codex.** Hooks fail open (X11), and Codex has no crons. The helper never dispatches into a project that is retiring or disabled (§9.6 check 1).

**`remove --project P`** requires P to be fully disabled. `--force` (U-2) proceeds while ticks are still listed. It states the risk: a later resume restores the tick, and each of its fires reaches the model until the session deletes it or it expires. It then:
- uninstalls or deletes what no other project uses;
- reverts only our own values (§11.2);
- keeps backups for 30 days, unless you pass `--purge-state`.

### 10.6 A stopped sandbox

A stopped sandbox cannot run its timer. At the first `SessionStart` after a new boot id, every non-terminal wake becomes `held(sandbox-stopped)`, reconciled **once**. That session's first context shows, before any overlapping work is admitted:

> Task T, paused at … for …, will not continue automatically. Run `qm resume T` to continue it, or keep working on something new.

Your next prompt takes precedence.

### 10.7 Manual recovery

A configuration without a qualified non-billable refresh (K-3) or a safe exact resume (K-5, K-6, K-7) is marked **manual recovery only**, per surface. Its checkpoint and status carry:
- the exact action (`claude --resume <S>` or `codex resume <T>`, then "continue the checkpointed task");
- or `qm resume --dispatch` from your terminal;
- and the evidence to check first.

---

## 11. The two skills

### 11.1 Installing per project (R5p-01)

```
python3 -m orbital_core.quota install --agent codex|claude --project <dir> [--scope user|repository] [--recovery auto|manual|attached|detached] [--apply]
python3 -m orbital_core.quota enable|disable|remove --agent codex|claude --project <dir> [--force] [--purge-state]
python3 -m orbital_core.quota doctor --agent codex|claude --project <dir>
```

- **Registry.** `registry.json` lists each project, keyed by its worktree's real path, with its state (`enabled`, `retiring`, `disabled`). It also counts the users of every shared component: the runtime revision, Codex hook entries and skill folder, the Claude marketplace and plugin cache entry. **Disabling or removing project A never touches what project B still uses** (IT-ISO-C/X). In a project that is not enabled, the hooks and the skill text are no-ops: the skill's first step, `qm status --session-start`, prints "not enabled here", and the skill tells the agent to ignore it.
- **Re-enabling** is idempotent. It re-renders when the revision differs, and reinstates our status-line value only if the key is absent or still ours.
- **Read-only skill folder.** If `~/.agents/skills` is not writable, `install` stops and names `--scope repository`. That writes only the instructions into `<project>/.agents/skills/quota-management/` and adds them to `.git/info/exclude`. The hooks still run the user runtime (§11.3).
- **Linked worktrees.** A linked worktree is its own project. Enabling one worktree does not enable its siblings, and `qm doctor` warns inside a sibling of an enabled worktree.
- **Upgrades with pending wakes.**
  - A `waiting` wake is handed to a helper of the new revision: the new helper waits on the owner lock, and the old one is told to exit.
  - A `dispatching`, `delivering` or `held` wake blocks the upgrade, unless you pass `--cancel-wakes`.
  - Records carry their schema version, and the new runtime reads the old one.

| Step | Codex | Claude Code |
|---|---|---|
| Install | Renders the runtime to `${XDG_DATA_HOME}/orbital-quota/runtime/<R>/` (read-only). Renders the skill instructions to `~/.agents/skills/quota-management/` (`SKILL.md`, `references/`, `agents/openai.yaml`). Adds our entries to `$CODEX_HOME/hooks.json` once, after a backup. Registers the project. | Renders the runtime and a marketplace in `${XDG_DATA_HOME}/orbital-quota/claude/` (plugin: `.claude-plugin/plugin.json`, `skills/`, `hooks/hooks.json`, `bin/qm`, `MANIFEST.json`). Prints, or runs with `--apply`: `claude plugin marketplace add <dir>`, then in the project `claude plugin install quota-management@orbital-quota --scope local`. Adds the status-line wrapper to `<project>/.claude/settings.local.json`, after a backup. Registers the project. |
| Your one-time step | In the TUI, `/hooks`: trust the `quota-management` entries. `/skills` lists the skill. | None beyond the commands |
| Disable / remove | §10.5 | §10.5 |
| State | Kept unless `--purge-state`; checkpoints remain for manual use | Same |

### 11.2 Files touched and how they are preserved

| File | Change | Preservation |
|---|---|---|
| `$CODEX_HOME/hooks.json` | Our entries, recognizable by our launcher path and `statusMessage: "quota-management"` | Added once while any Codex project is enabled; removed only when none is. Other entries are never edited. An edit of yours to our entries shows as `modified` (X12), and `qm doctor` reports it; we never overwrite it silently. |
| `$CODEX_HOME/config.toml` | A marked `[[skills.config]]` block, only when no Codex project is enabled | Validated with `tomllib` before and after. Everything else is untouched. |
| `<project>/.claude/settings.local.json` | `enabledPlugins` (written by Claude Code); `statusLine` (ours) | An existing local `statusLine` is saved as the wrapper's first chain target. On disable, our value is replaced by the saved one, or the key removed, **only if the current value is still exactly ours**. A later edit of yours is left as it is and reported. Other keys are never edited. |
| Claude user settings | The marketplace record (C15) | Removed only when no project uses the marketplace |
| Never touched | `CLAUDE.md`, `AGENTS.md`, `~/.claude/settings.json` hooks and `statusLine`, OTEL settings, `notify`, the sbx hooks, credentials | `qm doctor` compares them with the digests taken at install |

### 11.3 Runtime location, integrity and locating `qm`

- **One runtime per revision,** at `${XDG_DATA_HOME:-~/.local/share}/orbital-quota/runtime/<R>/`, which the installer resolves to an absolute path. Files are 0444 and directories 0555, with `MANIFEST.json` (SHA-256 per file).
- **The launcher `qm`** (POSIX sh) runs `python3 -I <runtime>/qm_boot.py`. The bootstrap verifies the manifest and the expected revision on every start, about 25 files and a few milliseconds. It puts the runtime on `sys.path` explicitly.
- **Hook commands are revision-independent.** Codex runs the stable launcher by its **absolute path, rendered at install** (for example `/home/you/.local/share/orbital-quota/bin/qm`). Nothing is left for the hook's shell to expand: a `~` inside a quoted default stays literal. So the trusted command string pins the launcher, and its trust (X12) survives upgrades. UT-HOOK-X covers an unset or changed `XDG_DATA_HOME`. The launcher takes the expected revision from the registry and verifies that runtime's manifest. On a mismatch, it does nothing for ordinary prompts and fails closed for prompts carrying our marker. It journals the failure, and `qm doctor` reports it.
- **Hooks never execute code from inside a project.** A trusted Codex hook entry is trusted by its command string (X12), and that string names only the user runtime. A modified project file is therefore never executed by a trusted hook (SA-5). For `--scope repository`, the project holds instructions only.
- **Claude** runs `"${CLAUDE_PLUGIN_ROOT}/bin/qm"`, the plugin cache copy (C15), with the same checks.
- **How the agent finds `qm`.**
  - Codex: `SKILL.md` and the activation context name the launcher's absolute path, rendered at install time. PATH is not assumed.
  - Claude: `bin/` is on the Bash tool's PATH (C15), and the absolute path is in the context too.

### 11.4 The request channel from a tool sandbox (D21)

The model's `qm` may run where it cannot write the store: Codex `workspace-write`, or exec's default read-only sandbox (X9, X13).

- **How it travels.** `qm` then prints, as the first line of its output, `QM-REQ <base64 of a JSON request>`. Beside it, it prints what it could compute read-only. The synchronous `PostToolUse` hook reads the line from `tool_response`, outside the sandbox, and applies it before the turn continues. Assumption (F-X2): `tool_response` contains the command's output.
- **Binding.** Each request carries its project key, task id, task generation, a nonce, a timestamp, and, for information, the session id it saw. The hook applies it only if:
  - the project equals its own and the task belongs to the hook's **own `session_id`**, which decides;
  - the generation is current;
  - the request's timestamp lies between the `PreToolUse` and the `PostToolUse` of the same `tool_use_id`, so long compound commands keep their requests;
  - the request belongs to the `tool_use_id` being processed, so each request is applied at most once.
  
  Everything else is rejected and journalled (UT-REQ).
- **Allowed operations** are model-level bookkeeping only: `task begin`, `step start` and `end`, `checkpoint`, `decide` records, `child` notes, `yield`, `complete`, the restore receipt, and reductions. **Operator increases are never accepted through this channel.**
- **The spool directory** of Revision 1 is used only if F-X2 shows that the tool sandbox and the hooks see the same `$TMPDIR` file. Otherwise it is absent.

### 11.5 Codex hooks

All run `"<absolute launcher path>" hook codex <event>`, with our `statusMessage`. The path is rendered at install, and the command string carries no revision (§11.3).

| Event | Timeout | Does |
|---|---|---|
| `SessionStart` | 10 s | Verifies the runtime; registers the writer (§9.4); records model, permission mode and account digest; reconciles once per boot; detects a goal; injects activation context |
| `UserPromptSubmit` | 60 s | Classifies the prompt (§10.3). On ours: the admission compare-and-set (§9.4) and the model check (§9.5); the launcher exits 2 if the runtime fails. Our `[qm-nudge` continuation prompts are recognized. On yours: supersede, open the task, refresh, band context. Typed control lines are run and then blocked. |
| `PreToolUse` | 10 s | Launch reservation (`spawn_agent`); denies at suspension, while fenced, or when a write overlaps an unresolved child's scope; denies operator increases |
| `PermissionRequest` | 10 s | In a dispatch process: deny and record `pending_approval` (§10.4) |
| `PostToolUse` (sync) | 10 s | Applies `QM-REQ` lines and restore receipts; records progress events and effects |
| `PostToolUse` (async) | 60 s | Throttled refresh and automatic checkpoint |
| `PreCompact` | 10 s | Saves a checkpoint |
| `PostModelRequest` | 5 s | Token samples; failure classes. A usage-limit failure records a suspected block only, since hooks get no `willRetry` (X10). It spawns a helper that arms the wake if no further hook activity follows within 30 s (S5). |
| `SubagentStart` / `SubagentStop` | 10 s | Reservation binding, results, pokes (§7.7) |
| `Stop` | 30 s | The stop rule (§7.6), whose nudge reason starts with `[qm-nudge`; `continue: false` at suspension; arms a suspected hard-limit wake; spawns the helper |
| `Interrupt` | 3 s (maximum, X11) | Records your interrupt as a takeover of any running continuation |
| `SessionEnd` | 3 s (maximum) | Records the writer's exit as a hint; under the daemon it fires late (X10) |

### 11.6 Claude Code hooks and the status line

All run `"${CLAUDE_PLUGIN_ROOT}/bin/qm" hook claude <event>` in exec form. Entry A of `UserPromptSubmit` runs the same launcher in its sh-only gate mode.

| Event | Timeout | Does |
|---|---|---|
| `SessionStart` | 10 s | As for Codex, plus `claude auth status` once, the watchdog check (C11), and the retiring-mode instruction |
| `UserPromptSubmit`, entry A: marker gate | 60 s, **no** `onFailure` (§10.5) | A minimal POSIX-sh entry point. Only prompts carrying `[qm-tick` or `[qm-wake`, or the native continuation (the first prompt within 120 s after a recorded `quota_auto_resume_fired`, §9.8), reach the runtime: admission compare-and-set, model check, probe, clearance, restore context. It exits 2 on any runtime failure or after 45 s. Every other prompt exits 0 at once. |
| `UserPromptSubmit`, entry B: general | 30 s | Everything else (§10.3); fail-open, so your prompts never depend on our runtime |
| `PreToolUse` | 10 s | As for Codex (`Agent\|Task` for launches). A deny at suspension or under a fence also returns `continue: false`. Inside subagents it parks a child (`agent_id`), never denying `SubagentHandback`. |
| `PermissionRequest` | 10 s | In a dispatch process: deny with `interrupt`, and record (§10.4) |
| `PostToolUse` (sync) | 10 s | As for Codex, plus `continue: false` at suspension mid-turn, binding of `CronCreate` and `CronDelete`, and saving a child's report from `SubagentHandback` |
| `PostToolUse` (async) | 60 s | Refresh; checkpoint; ingesting a dispatch's stream file |
| `PostToolUseFailure` | 10 s | Releases a failed launch's reservation; evidence for `blocked` |
| `PreCompact` | 10 s | Saves a checkpoint (never blocks) |
| `SubagentStart` / `SubagentStop` | 10 s | As for Codex. No `continue: false` or `block` on a child's `SubagentStop`, because it would stop the parent too. |
| `PostModelSwitch` | 10 s | Records the session's new model, including an automatic fallback (C5); the cron path's stage-2 model check reads it |
| `Stop` | 30 s | The stop rule; checks `session_crons` against our ticks |
| `StopFailure` | 10 s | Failure class; hard-limit path; native-wait inference (its output is ignored, C5) |
| `Notification` (`quota_auto_resume_*`, `permission_prompt`) | 10 s | Native-wait outcomes; approval waits |
| `SessionEnd` | within the 1.5 s plugin budget (C7) | Records the writer's exit only. The standby helper does any handoff. |

**The status line.** `statusLine` in the local settings runs `qm statusline --chain`. Each run:
1. Resolves the next effective status line, in this order: the saved local original (§11.2), then project `.claude/settings.json`, then user settings. Never itself.
2. Copies `padding`, `refreshInterval` and `hideVimModeIndicator`.
3. Records the capture.
4. Runs the original command with the same stdin bytes, and forwards stdout, the exit status and signals. It adds no output of its own.

If managed settings own `statusLine`, the wrapper cannot take effect, and `qm doctor` reports that status-line evidence is unavailable (K-2 then relies on the probe).

### 11.7 `SKILL.md`

The same sections for both CLIs, each added in the phase that delivers the commands it names, so the text never names a missing command (DOC-5):
- **Activation.** Applies to every development task in an enabled project. The first step is `qm status --session-start`; "not enabled here" means ignore the skill.
- **Working.** Keep normal depth, quality and verification. Before expensive work or a launch, `qm decide` with the step and smaller alternatives. Take the smallest verifiable step when costs are uncertain. Never stop for quota without a recorded decision.
- **Ending a turn.** Complete with evidence, or yield with evidence (§7.6).
- **Children.** Declare the scope before a launch; collect within the bound.
- **Interactive Claude only.** Create the task's tick once when told; delete it at task end.
- **Continuing.** On a continuation, run `qm restore --dispatch <D>` first, re-verify and reconcile, then take the next action.
- **Never.** Redeem resets, buy capacity, send nudges, switch model or account, start or fork sessions for the task, extend deadlines, change permissions, or run operator increases.
- **Your controls.** Your words map to reductions only. Increases need your terminal.

### 11.8 Inspect, doctor, journal

| Command | Shows |
|---|---|
| `qm inspect` | Installed revision, location and scope, with the manifest check. The revision each session's hooks loaded, and the one the model acknowledged. Effective settings with their sources. The recovery level per surface with K-1 … K-9. Integration health: hooks present and trusted, the status-line chain, CLI versions, the registry's shared components. |
| `qm doctor` | Turns each failed prerequisite into an action, and compares preserved files with their install digests. **It never opens a credential file.** It learns sign-in state only from `claude auth status` (C4) and `account/read` (X7), recording digests, never raw identity. It does not run `codex login status`, whose output is undocumented. |
| `qm journal [--last N] [--json]` | Readings, decisions with their bases, reservations, wake transitions, delivery stages, controls and their actor class |

### 11.9 Settings and defaults (D11)

`projects/<key>/settings.json` is edited with `qm settings set|show|reset`. `set` and `reset` count as increases whenever any effective value rises (§10.2); `show` changes nothing.

| Group | Settings and defaults |
|---|---|
| Thresholds | `reduced_at` 60, `drain_at` 80, `suspend_at` 90 |
| Freshness | `fresh_s` 300, `stale_s` 900; integer precision [v − 0.5, v + 1) |
| Costs | `cost.bounds` (per step class and window); `cost.min_samples` 2 |
| Checkpoints | `checkpoint.interval_s` 300, `.keep` 20, `.max_hash_bytes` 8 MiB, `.max_paths` 5,000, `.budget_s` 3, `.store_diff` off |
| Children | `children.reduced_cap` 2, `.bind_s` 30, `.collect_s` 600, `.quiet_s` 30 |
| Wakes | `recovery` auto; `wake.reset_grace_s` 120; backoff 300 → 3,600 s; `wake.early_recheck_s` 600 (up to 1,800); `wake.max_wait_s` 8 days; stage timeouts 120 / 120 / 600 / 900 s; `writer.handoff_wait_s` 10 |
| Claude | `claude.usage_probe` `auto\|off`; probe interval ≥ 120 s; `claude.cron_minutes` 10 |
| Codex | `codex.app_server` `auto\|daemon\|spawn` (reads only); `codex.unrelated_limit_ids` |
| Retention | §11.10 |
| Display | `display_tz` |

A settings change pokes the owner (§7.5): a helper rechecks within 30 s, a tick at its next fire.

### 11.10 Private data and retention (D28)

| Data | Kept | Removed |
|---|---|---|
| Journal | 2 MiB × 5 files, at most 30 days | Rotated |
| Dispatch output files (raw stream) | Until the dispatch settles | Reduced to allowlisted fields in the journal, then deleted; at most 24 h |
| Probe output | Never stored raw | Parsed in memory |
| Checkpoints | 20 revisions per task | A completed or stopped task after 30 days; all with `--purge-state` |
| Objective text | Private, 0600, with its task | With the task |
| Configuration backups | Until `remove`, then 30 days | `--purge-state` removes them at once |
| Identity | Digests only (§6.1) | — |

Redaction applies to every journal field. Tokens, emails, account ids, paths under your home directory, prompts, responses and tool output are never written to the journal. Logs never contain credentials (SA-5).

---

## 12. Package layout

All paths are under `orbital_core/`; `+` marks a new file, `~` a changed one.

```
~ __init__.py                 (docstring: R5p)
quota/                        new component, standard library only, Python >= 3.11
  + __init__.py  __main__.py  utils.py      package, entry point, shared static helpers
  + settings.py               defaults, project overrides, validation, sources
  + store.py                  paths, atomic files, lock order, journal, compare-and-set records, retention
  + readings.py               reading model, keys, precision, freshness, scope digests, gap and failure classes
  + policy.py                 bands, per-window intervals, D/F/E alignment, admission, early pause, launches
  + ledger.py                 tasks, steps, reservations, children, progress and yield evidence
  + workspace.py              snapshot v2
  + checkpoint.py             content, saving, restore context, unverified work
  + wakes.py                  blockers and clearance, wake states, schedule, pokes, retirement
  + delivery.py               lease, admission, delivery stages, revalidation, recovery of transitions
  + helper.py                 the one-shot owner process: spawn, chunked sleep, recheck, dispatch, handoff
  + control.py                controls, authority classes, invalidators, approvals
  + hooks.py                  provider-neutral hook entry: parse, classify, route, fail-closed decisions
  + cli.py                    the qm commands
  + install.py                render, install, enable, disable, remove, doctor, registry, integrity
  codex/  + __init__.py  app_server.py  adapter.py     JSON-RPC client; hook mapping, errors, exec dispatch, goals
  claude/ + __init__.py  statusline.py  probe.py  adapter.py
                                           status-line chain; isolated probe; hook mapping, errors, ticks, -p dispatch
  skills/                     package data
    common/  + qm  qm_boot.py  policy.md  operator.md
    codex/   + SKILL.md  openai.yaml  hooks.json.tmpl
    claude/  + SKILL.md  plugin.json.tmpl  marketplace.json.tmpl  hooks.json.tmpl
pyproject.toml (~): package data; console script orbital-quota
```

- **Counts.** 24 Python modules (17 in `quota/`, 3 in `codex/`, 4 in `claude/`) plus 11 templates: 35 new files, against 95 in Revision 1. Two changed files: `pyproject.toml` and `orbital_core/__init__.py`. A module that grows past one responsibility during implementation is split in its own phase, and the split is reported.
- **Layering:**
  - `utils` stands alone.
  - `readings`, `policy`, `ledger`, `workspace` and `checkpoint` depend only on `utils`, `settings` and `store`.
  - `wakes` and `delivery` build on them.
  - `helper`, `hooks`, `control` and `cli` sit on top.
  - Each provider subpackage depends on the core, never on the other provider.
  - Nothing imports `orbital_core.bridges`.

---

## 13. Implementation phases and commits

### 13.1 Working and commit rules

- **Toolchain.** Python in `.venv` (3.14). Every phase passes `ruff check`, `ruff format --check`, strict `mypy`, its temporary tests and all earlier ones. Phase 10 runs the whole matrix on 3.11 and 3.12 too.
- **Functional implementations.** Each phase below delivers one functional implementation, committed separately (CONSTRICTION):
  - **`initial:`** one commit for the files the phase creates;
  - **`change:`** one commit for the files it modifies;
  - **`remove:`** one commit for files it deletes (none planned).
  
  Messages are descriptive, for example `initial: \`quota\` Codex walking skeleton`. Documentation is committed separately, with the same split. Skill templates are deliverable behaviour, so they are committed as implementation.
- **On a failed gate** I stop and report.
- **Phase F results** go into this plan as revision 3, a `change:` commit, when they change the design. An inconclusive result blocks only its dependents (§13.3).

### 13.2 Phases

| Phase | Functional implementation | `initial:` files | `change:` files | Exit gate |
|---|---|---|---|---|
| 0 | — | — | `plans/R5p.md` (your decisions recorded) | Your approval of this revision; D1–D30 and U-1–U-5; RQ-1 and RQ-2 answered |
| F | — | — | — | Your records. They feed revision 3 where they change the design. |
| 1 | **Codex walking skeleton.** The whole Codex path, simple on purpose:<br>• install, enable and disable for one project;<br>• activation hooks; a read through the app-server;<br>• per-window admission with the `bound` basis;<br>• hook-side pause; a basic checkpoint;<br>• a wake at the reset time; the helper; `exec resume` dispatch;<br>• delivery stages 1–5; `qm status` | `quota/__init__`, `__main__`, `utils`, `settings`, `store`, `readings`, `policy`, `ledger`, `checkpoint`, `wakes`, `delivery`, `helper`, `hooks`, `cli`, `install`; `codex/__init__`, `app_server`, `adapter`; `skills/common/qm`, `qm_boot.py`, `policy.md`; `skills/codex/SKILL.md`, `openai.yaml`, `hooks.json.tmpl` | `pyproject.toml` | **E2E-SKEL-X** (fake Codex): an ordinary task, without quota in the prompt.<br>• At 89 % a test step is admitted.<br>• At 90 % the hooks pause.<br>• At the fake reset the helper delivers by `exec resume` into the exact thread, while a newer unrelated thread exists.<br>• Stages 1–5 are observed and the marker is recalled.<br>Plus core unit subsets; PKG-5 on 3.14; RQ-2 discovery checks if granted. |
| 2 | **Claude walking skeleton.** Plugin rendering and local-scope install; the status-line chain; the probe; the general hook and the marker gate; the tick owner with a standby helper; `-p --resume` dispatch; stages | `claude/__init__`, `statusline`, `probe`, `adapter`; `skills/claude/SKILL.md`, `plugin.json.tmpl`, `marketplace.json.tmpl`, `hooks.json.tmpl` | `hooks`, `cli`, `install`, `helper`, `delivery`, `wakes`, `readings` | **E2E-SKEL-C**:<br>• attached: a tick admitted after a fresh fake probe;<br>• detached: `-p --resume` after exit;<br>• stages 1–5 in both.<br>RQ-1 if granted. **An optional stop point for you:** a skeleton smoke (L-1, L-3, L-4 on one surface per provider) before I expand. |
| 3 | **Measurement and gaps** (R5p-02, R5p-03): freshness proofs, precision, scope digests, cache classes, probe isolation and recursion guard, account checks, failure classes, blockers and clearance | — | `readings`, `wakes`, `hooks`, `codex/app_server`, `codex/adapter`, `claude/statusline`, `claude/probe`, `claude/adapter` | UT-READ, UT-FRESH, UT-CODEX-RL, UT-CLAUDE-SL, UT-PROBE, UT-GAP, UT-FAIL, UT-BLOCKER, IT-MEAS-C/X, E2E-A4-C/X; RQ-2 auth classification if granted |
| 4 | **Policy** (R5p-04): cost bases, D/F/E alignment, the decision rule, early pause and its pokes, the stop rule, mid-turn enforcement | — | `policy`, `ledger`, `wakes`, `helper`, `hooks`, `codex/adapter`, `claude/adapter`, both `SKILL.md`, `skills/common/policy.md` | UT-COST, UT-ALIGN, UT-ADMIT, UT-REASSESS, UT-PROGRESS, E2E-A2-C/X, E2E-A9-C/X, E2E-STOP, E2E-HARD, E2E-REASSESS-C/X |
| 5 | **Children** (R5p-05): reservations, binding, failures, parking, separation | — | `ledger`, `policy`, `hooks`, `cli`, `codex/adapter`, `claude/adapter`, both `SKILL.md` | UT-CHILD, E2E-A3-C/X |
| 6 | **Checkpoint fidelity** (R5p-06): snapshot v2, effects, unfinished tools, compaction hooks | `workspace.py` | `checkpoint`, `ledger`, `hooks`, `cli`, `codex/adapter`, `claude/adapter` | UT-SNAP, UT-CKPT, IT-CKPT-CRASH, E2E-A5-C/X |
| 7 | **Wake robustness** (R5p-07, R5p-08): the full state machine, the lease and secondary writer signals, stage timeouts, recovery of every transition, native owners, the re-dispatch rule, bridge-owned writers | — | `wakes`, `delivery`, `helper`, `hooks`, `codex/adapter`, `claude/adapter` | UT-WAKE, UT-LEASE, UT-STAGES, UT-RECOVER, UT-BRIDGE, IT-HELPER, IT-RESUME-C/X, IT-CRASH, E2E-A5-C/X, E2E-A6-C/X, E2E-RACE-C/X |
| 8 | **Operator control** (R5p-09): controls and authority classes, typed control lines, pending approvals, invalidators | `control.py`, `skills/common/operator.md` | `cli`, `hooks`, `delivery`, `wakes`, `codex/adapter`, `claude/adapter`, both `SKILL.md` | UT-CTRL, UT-AUTH, UT-REVAL, E2E-A7-C/X, E2E-HUMAN-C/X, E2E-APPROVAL-C/X, E2E-CYCLE |
| 9 | **Installation completeness** (R5p-01): project isolation, preservation of your edits, retirement, integrity, the request channel, retention, upgrades | — | `install`, `store`, `hooks`, `cli`, `codex/adapter`, `claude/adapter`, the templates, `orbital_core/__init__.py` | UT-INST, UT-ISO, UT-RETIRE, UT-REQ, UT-PRIV, IT-ACT-C/X, IT-ISO-C/X, E2E-A1-C/X; RQ-1 and RQ-2 if granted |
| 10 | Matrix | — | Fixes only, in the categories of the files they touch | The whole matrix on 3.14, 3.11 and 3.12; SA-5, PKG-5, DOC-5 |
| 11 | Documents | `docs/quota-management.md` | `README.md` | Your review |
| 12 | Hand-over | — | `plans/R5p.md`: verification status, Appendix A finalized for the delivered commands, the report | Report |
| 13 | Your Stage L (Appendix A.3) | — | — | Your records |

That is 13 code commits for Phases 1–9, plus any Phase 10 fixes, 2 document commits and the plan revisions, against about 156 in Revision 1.

### 13.3 What a Phase F result blocks

Implementation proceeds against fixtures whatever Phase F shows. A result that fails, or stays inconclusive, blocks only the capability listed. That capability then stays marked as unqualified on the affected surfaces (§5.3), and its dependent L runs are reported as partial.

| Run | Settles | If it fails or is inconclusive |
|---|---|---|
| F-C1 | K-2 from the status line (Claude interactive) | The probe is the only source; nothing else blocked |
| F-C2 | K-3 for Claude: probe non-billable, in scope, cache classes, no recursion; and, with F-C1, that probe rows and status-line windows coincide (one key per window, §6.3) | Claude wakes are manual-only (attached and detached); U-3 applies. Claude L-4 is partial. |
| F-C3 | K-4 for Claude interactive: a blocked tick is free and identified | Attached Claude recovery is manual; detached after exit is unaffected |
| F-C4 | K-5 and K-7 for Claude: exact resume; liveness from `claude agents --json` | Claude detached recovery is manual |
| F-C5 | K-6 and K-8 for Claude headless: hooks and correlation in `-p`; `PermissionRequest` in `-p` | Claude detached recovery is manual (K-6), or headless dispatch only for modes that do not prompt (K-8) |
| F-X1, F-X1b | K-2 for Codex (reads and identity, F-X1). K-3 for Codex: a reset observed with no turn, F-X1b only, because a changed read after a turn could come from a local cache. | Without F-X1b, Codex wakes are manual-only. Readings still serve the policy. |
| F-X2 | K-1, K-6 and K-9 for Codex: the hooks' network and environment; `tool_response`; `$TMPDIR` | Without network in hooks: Codex measurement and wakes are manual. Without output in `tool_response`: the K-9 fallback. Completion, yields and the stage-4 receipt then go unrecorded, so Codex dispatches end `held` and automatic Codex recovery is manual in effect. |
| F-X3 | K-4 and K-7 for the Codex TUI: on the daemon or not | TUI attached recovery is manual; detached after exit is unaffected |
| F-X4 | Daemon delivery evidence; a turn surviving a disconnect; approval routing | The daemon path is disabled; exec after the TUI exits |
| F-X5 | K-5, K-6 and K-8 for Codex exec | Codex detached recovery is manual |
| F-X6 | Goal behaviour (D15) | Threads with a goal stay held; goal turns are not gated |

---

## 14. Verification plan

### 14.1 Live verification (O-2)

- **Mine:** none. The `claude` CLI is used only for `--version` and `--help`, plus RQ-1 if granted. The Codex CLI only under P2, plus RQ-2 if granted.
- **Your Phase F** (A.2): five Claude runs (F-C1 … F-C5) and six Codex runs (F-X1 … F-X6), each with its own run directory and handover record. They cost a few short ordinary turns; none refreshes quota.
- **Your Stage L** (A.3): eleven cases. Each case runs on every surface it applies to. Coverage is reported per surface (A.4).
- **Optional experiments:** E-C1 and E-X1 try a second writer on a scratch session. They are kept apart from the copyable procedures.

### 14.2 Temporary harness

Everything lives under `.tmp/r5p/harness/`; it is never committed and never deleted.

- **`fakes/fake_codex.py`** behind a `codex` shim:
  - a JSON-RPC app-server **validated against the 0.172.0 schema**, for example items entries `{item, turnId}`;
  - scripted `account/read`, `account/rateLimits/read` and `updated`;
  - threads, turns and items with paging; `turn/start` with `clientId` echo and optional duplicates; `turn/interrupt`; goals; approvals;
  - a daemon proxy mode;
  - `exec resume` emitting JSONL and invoking hooks as Codex does, with env inheritance;
  - only documented hook fields: no `agent_id` on tool hooks, no `PostToolUseFailure`, no `background_tasks`; untrusted and modified hooks skipped; a `Stop` block producing a continuation prompt;
  - failure injection.
- **`fakes/fake_claude.py`** behind a `claude` shim:
  - interactive and `-p` sessions calling the plugin's hooks with the documented inputs (`prompt_id`, `session_crons` with `schedule`, `background_tasks`, `StopFailure` with free-form details, `PermissionRequest`, `Notification`). The documented semantics apply: `UserPromptSubmit` runs every entry on every prompt; non-blocking failures; `onFailure`; the 1.5 s `SessionEnd` budget;
  - ticks with jitter and restore-on-resume;
  - status-line runs with redraws that carry no new data;
  - `/usage` in the classes fresh, cached, throttled, `null` and a wrong account;
  - `claude agents --json`; `auth status`; plugin commands on a fake home.
- **`fakes/fake_agent.py`:** a scripted model that runs `qm` as the skill text says, and can be told to misbehave:
  - stop on a status message; claim `blocked` without evidence;
  - ignore the tick instruction; copy a marker; start overlapping work;
  - report a child late.
- **`fixture_home/`:** homes with existing configuration (sbx-like hooks and status line, a local `statusLine`, Codex `notify` and `hooks.json`, `CLAUDE.md`, `AGENTS.md`). Two fixture projects plus a linked worktree.
- **A test clock** (`QM_CLOCK_FILE`), honoured only with `QM_FIXTURE=1` and a `QM_FIXTURE_ROOT` marker. `conftest.py` refuses real binaries and a real home. Each run's evidence goes to `.tmp/r5p/harness/runs/<timestamp>/`.

### 14.3 Deterministic test matrix

| ID | Scenario | Expected |
|---|---|---|
| UT-SET, UT-STORE | Settings sources and validation; atomic replace with crashes between steps; the lock order; journal rotation | §11.9, §9.7 |
| UT-INST | Rendering, revision and manifest; `hooks.json` merge; TOML block; status-line chain write and revert | Only our values change |
| UT-ISO | Projects A and B: disable or remove A while B works; your local `statusLine` kept; your later edit kept; re-enable; read-only skill folder; linked worktree; upgrade with a waiting wake | §11.1–11.2 |
| UT-HOOK-C / UT-HOOK-X | Each event's documented input and output; exit codes; timeouts; the sh marker gate deciding without Python; no entry that can block your prompts on our failure; Codex hook commands that still run with `XDG_DATA_HOME` unset or changed (absolute path, no `~`) | §11.5–11.6, §10.5, §11.3 |
| UT-READ, UT-CODEX-RL, UT-CLAUDE-SL | Fields, buckets, windows, applicability, precision | §6 |
| UT-FRESH | A changed `prompt_id`, a redraw, `refreshInterval`, a passed `resets_at`, a dropped window: none is a new reading. An increase of `total_api_duration_ms` is. | §6.1 |
| UT-PROBE | Hooks disabled; `QM_PROBE` guard (a fake that runs hooks anyway); one at a time; wrong account; cross-check; the four classes | §6.3 |
| UT-GAP, UT-FAIL | Every row of §6.4 | §6.4 |
| UT-BLOCKER | `false` → `null` → `true`; a five-hour reset with the weekly reading missing, then cached, then fresh and clear; throttled; auth versus billing; native, cron and helper owners alike | §9.1 |
| UT-COST | Each basis; per-window units; conversion; spend windows banded only when convertible | §7.2 |
| UT-ALIGN | D, F and E bookkeeping; a child finishing before the next read; no double counting; unrelated usage; staleness | §7.3 |
| UT-ADMIT | Every row of §7.4's worked checks; the 90.0 boundary both ways; uncertainty never pauses | §7.4 |
| UT-REASSESS | Each poke; latency (helper ≤ 30 s, tick ≤ one interval); smallest pending step; periodic recheck | §7.5 |
| UT-PROGRESS | Each yield with and without evidence; bookkeeping-only turns; the nudge bound; hook-side pause; attempt versus terminal failure | §7.6 |
| UT-CHILD | Atomic reservations under parallel hooks; failed launch; ambiguous binding; late result; cancelled; parking evidence without `continue: false`, never denying `SubagentHandback`; a report saved from `SubagentHandback`; separated parent work (Claude). On Codex: `close_agent` parking, launch failure from `PostToolUse` output or a missing `SubagentStart`, and no separation claim | §7.7 |
| UT-SNAP, UT-CKPT | Staged and worktree changes, deletions, renames, symlinks out of tree, large files, bounds; unfinished tools; uncertain effects; restore content | §8 |
| UT-WAKE | Every transition of §9.2; schedule; 8-day bound; cancellation | §9.2 |
| UT-LEASE | Rules 0–6 of §9.4 in every interleaving: a writer opening before admission; one opening during a continuation (stale); SIGTERM to an unadmitted dispatch, and your prompt blocked if it outlives 10 s; no lock held while waiting; a Claude interrupt recorded at the next prompt; secondary writer signals | §9.4 |
| UT-STAGES | Each stage's evidence; each "not enough on its own" item rejected; the model check at stage 2, including the cron path through `PostModelSwitch`; restore output free of marker-shaped tokens; stage 5 in a nudge's follow-up turn; timeouts; a new dispatch only after a spawn error or a gate block with no-turn evidence, never after a block record alone | §9.5, §9.7 |
| UT-REVAL | Each check of §9.6 | §9.6 |
| UT-RECOVER | A kill at each transition of §9.7 | No duplicate turn; cancellation still works; the CLI survives the helper |
| UT-CTRL, UT-AUTH | Each control from each channel; `settings reset` classed by effect; ambiguous prompts, copied markers and child reports authorize nothing; a child report (matched by content) during a pause is blocked and pokes the wake; your prompt soon after a `SubagentStop` is still yours; our `[qm-nudge` prompt is never taken for yours | §10.2–10.3 |
| UT-RETIRE | Disable with a bound tick; the tick restored on resume; expiry; gate crash and timeout fail closed for our markers and open for yours | §10.5 |
| UT-REQ | Binding fields; allowed operations; replay of a request; a request from another session, task or generation; an operator increase rejected | §11.4 |
| UT-PRIV | Redaction of every journal field; retention; `handover.py` allowlist | §11.10, A.1 |
| UT-BRIDGE | A writer whose ancestry is the bridge server: no wake, no dispatch | §18 |
| IT-ACT-C/X, IT-ISO-C/X | Install alone in a fixture home; the first ordinary prompt; activation; disable; configuration as before | R5p-01 |
| IT-MEAS-C/X | Every measurement point of §6.5 fires | R5p-02 |
| IT-HELPER, IT-RESUME-C/X | The helper survives the parent; a second helper exits; cancel within 30 s; the resume targets the recorded id while a newer unrelated session exists | §9.3–9.5 |
| IT-CKPT-CRASH, IT-CRASH | `kill -9` during a checkpoint save; during each transition with real processes | §8.4, §9.7 |
| E2E-SKEL-X, E2E-SKEL-C | The skeleton gates (§13.2) | Pass |
| E2E-A1 … E2E-A9 (C and X) | R5p-A1 … A9 as specified. A9 includes 82 % large and small, **89 % + 0.5**, **89 % + 2**, and completion at 40 %. A3 has **four active children**, one late and one unknown. | Pass |
| E2E-STOP, E2E-HARD | An unsupported `blocked` or a status message is nudged once and then recorded; suspension with no extra model turn | §7.6 |
| E2E-REASSESS-C/X | An early pause cleared by a child finishing, a released reservation, a raised threshold | Delivered within the latency bounds |
| E2E-RACE-C/X | Your prompt before and after admission; two wakes; a second process | Walkthrough B.3 holds |
| E2E-CYCLE | **Repeated pause and resume cycles** in one task, the same tick reused | Each cycle delivered once |
| E2E-HUMAN-C/X | **An intervening human action** during the wait and during dispatch | Precedence as in §9.4 |
| E2E-APPROVAL-C/X | **A pending approval** in a headless continuation | Recorded, surfaced, never answered |
| PKG-5 | Each bundle runs with `python3 -I` on 3.11, 3.12 and 3.14 from its own runtime; no third-party import | Clean |
| SA-5 | Static audit: no forbidden method, flag or command (X3, §9.6, §10.3); no credential file opened; no network module in the runtime; no Git write; no `sbx` or `docker`; no hook command naming a project path | Clean |
| DOC-5 | Every command and option the skill texts and the document name exists, phase by phase | Clean |

### 14.4 Coverage by surface

Fixture IDs come first, then your live runs (A.3). A.4 reports the live results in this shape.

| Behaviour | Codex TUI | Codex exec | Claude interactive | Claude `-p` |
|---|---|---|---|---|
| Activation without quota in the prompt | E2E-A1-X; L-1-XT | E2E-A1-X; L-1-XE | E2E-A1-C; L-1-CI | E2E-A1-C; L-1-CP |
| Useful work in the drain band (visible result) | E2E-A9-X; L-2-XT | L-2-XE | E2E-A9-C; L-2-CI | L-2-CP |
| Justified pause when no step fits | E2E-A9-X; L-3-XT | L-3-XE | E2E-A9-C; L-3-CI | L-3-CP |
| Exact-session continuation | E2E-A5-X; L-4-XTa (attached, daemon) and L-4-XTd (after exit) | L-4-XE | E2E-A5-C; L-4-CIa (attached) and L-4-CId (after exit) | L-4-CP |
| Selection cancellation | E2E-A7-X; L-5-X | — | E2E-A7-C; L-5-C | — |
| Intervening human action | E2E-HUMAN-X; L-6-XT | — | E2E-HUMAN-C; L-6-CI | — |
| Pending approval | E2E-APPROVAL-X; — | L-7-XE | E2E-APPROVAL-C; — | L-7-CP |
| Repeated cycles | E2E-CYCLE; L-8-XT | L-8-XE | E2E-CYCLE; L-8-CI | L-8-CP |
| Four children | E2E-A3-X | E2E-A3-X | E2E-A3-C | E2E-A3-C |
| Disable and retirement | E2E-A1-X; L-9-X | (same install) | E2E-A1-C; L-9-C | (same install) |
| Two projects | IT-ISO-X; L-10-X | (same install) | IT-ISO-C; L-10-C | (same install) |
| Stopped sandbox (optional) | E2E-A6-X; L-11-X | (same) | E2E-A6-C; L-11-C | (same) |

### 14.5 Hand-over report (Phase 12)

- **Python:** results per component, interpreter and test ID, plus SA-5, PKG-5 and DOC-5.
- **No Swift, and no host–monitor check:** R5p has neither.
- **RQ-1 and RQ-2:** their results, if granted.
- **Capabilities:** K-1 … K-9 per surface, with the evidence behind each. Remaining Assumptions are listed apart.
- **Your procedures:** Appendix A updated to the delivered commands, with changes marked.

---

## 15. Risks

| # | Item | Kind | Handling |
|---|---|---|---|
| K1 | Your university Claude sign-in may lack status-line `rate_limits`, the structured `/usage` report, or both (C1, C3) | Assumption (F-C1, F-C2) | Claude becomes manual or partial, reported per surface |
| K2 | The probe may make a model request, or may not mark cached values | Assumption (F-C2) | Probe off; Claude wakes manual (U-3) |
| K3 | Codex reads may return cached values when no turn runs | Assumption (F-X1) | Codex wakes manual; reads still serve the policy |
| K4 | Codex hooks may run sandboxed, without network | Assumption (F-X2) | Codex measurement and wakes manual |
| K5 | Your Codex TUI may not use the daemon | Assumption (F-X3) | No attached Codex recovery; detached after exit |
| K6 | Codex hooks left untrusted or modified (X12): they are skipped silently, including `SessionStart` | Risk | Command strings are revision-independent, so upgrades keep trust. `qm doctor`, `qm status` and the helper's pre-dispatch `hooks/list` check report it, and no dispatch happens (§9.6 check 1). |
| K7 | `Stop` nudges looping | Risk | One per stall; Claude's cap of 8 |
| K8 | The model ignores the step-sizing instructions | Risk | Hooks enforce launches, stopping and suspension; every decision is journalled |
| K9 | Clock jumps, sleep or a missing zone database | Risk | Wall-clock rechecks after each chunk; UTC fallback, labelled |
| K10 | Several sessions in one worktree | Risk | The selection rule (§9.6 check 10) |
| K11 | Undocumented shapes change across CLI versions: `tool_response` content, `claude agents --json`, probe text | Risk | Versions recorded per session; `qm doctor` warns beyond the tested versions; on parse failure, hold |
| K12 | Secrets in logs | Risk | Redaction; digests only; SA-5 |
| K13 | The runtime's own token overhead | Risk | Context only at session start, band changes and continuations, at most 1,500 characters |
| K14 | While a task's tick exists (from its first drain-band entry until it ends), an idle interactive session shows a short blocked line at each fire, every 10 min plus jitter | Accepted (D20) | Short text, with the next check. Busy sessions see no fires (C12). |
| K15 | Native mechanisms overlap our wake | Risk | §9.8; holds rather than double delivery |
| K16 | A helper is lost and nothing else runs in the project | Risk; no supervisor by scope | The wake stalls until the next hook, `qm` call or start; `qm status` shows "owner lost" |
| K17 | An unhooked writer is missed by the secondary signals | Risk | Hold on any doubt; `qm doctor` warns about surfaces without hooks |
| K18 | Cron expiry and jitter changed between versions (C12: 7 days, then 30 days in v2.1.330) | Risk | Retirement uses the creation time and the installed version's documented expiry |
| K19 | Integer precision makes many decisions "uncertain" near a threshold | By design | Uncertain decisions only shorten or admit bounded steps, never pause |
| K20 | A deliberately evasive model bypasses the operator-only checks | Out of scope | Stated in §10.2 |
| K21 | A Claude account switch in the same configuration directory is invisible in documented fields (C4). `loginExpiresAt` moves on token refresh, so it is only a soft signal. | Limit | Stated in §6.1 and §9.6. The probe's values are cross-checked against the status line when both are fresh. |
| K22 | A cross-session message counts as your prompt (C6) and supersedes a waiting wake | Limit | The safe direction. R5p never sets up cross-session messaging. |

---

## 16. Out of scope

Out of scope here, as later ORBITAL work:
- a continuously running supervisor that revives lost helpers;
- a central scheduler or database;
- cross-agent quota allocation; the cockpit; remote control;
- bridge integration beyond detecting a bridge-owned writer (§18);
- buying capacity or redeeming resets;
- defence against a deliberately evasive model;
- macOS-specific behaviour;
- a permanent test suite (only on request).

---

## 17. Definition of done

- [ ] This revision approved; D1–D30 and U-1 … U-5 decided; RQ-1 and RQ-2 granted or declined.
- [ ] Phase F records received; revision 3 records what they changed.
- [ ] Phases 1–9 committed, each as one functional implementation split by category, with their gates passed.
- [ ] The matrix passes on 3.14, 3.11 and 3.12, with deterministic acceptance for each skill independently.
- [ ] Documents reviewed; the hand-over recorded in this plan.
- [ ] Your Stage L records received. Full R5p support is declared per provider only with live activation, a real observation, useful work in a reduced or drain band, a proactive pause and one exact-session continuation, all proven by the delivery stages through `next_action`. Otherwise the partial coverage is named per surface.

---

## 18. Forward compatibility and the bridge

| Later need | Provided now | Added later without rework |
|---|---|---|
| R1a session selection | Continuation binds to the recorded id; never selects by recency; a selection change supersedes the wake | The host's authoritative selection replaces §9.6 check 10 |
| R2 authoritative outcome | Completion needs evidence, and is journalled | Within a delegated task, the skill arms no wake and reports through R2 events |
| R3 quota apart from context | Separate reading, context and token types | The usage panels read the same store |
| R4 control ownership | Owner, authority classes, takeover and release per task | Mapped to R4's writer ownership |
| R1a "never append a turn to recover" | Never violated: a continuation is a new authorized step, never a recovery of a result | — |

**A bridge-owned task already running** (D30). The R1 bridge on this branch starts `claude … -p --output-format json --session-id <task id>` in a new process session, and strips its own variables from the child's environment (§2.2). So R5p recognizes a bridge-owned writer by two signs:
- **Process ancestry:** a parent whose command line runs `orbital-bridge` or `orbital_core.bridges`.
- **Launch shape:** `-p` with `--session-id`.

For such a writer:
- its `SessionStart` registers it with role `bridge` (§9.4);
- the skill measures and reports, but arms no wake for that session;
- the helper never dispatches into that session, or into its worktree, while the writer lives (§9.6 check 12).

If a later bridge sets explicit markers (R2's plan names `ORBITAL_TASK_ID` and `ORBITAL_DISPATCH_ID`), the same rule applies to them. The skills still need no running bridge.

---

## 19. Revision history

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-11-30 | Initial plan for your review (`36f3587`) |
| 2 | 2026-11-30 | All 21 findings of your review addressed (§1.2). Per-window cost intervals and time alignment; early-pause reassessment; evidence-backed stops and hook-side pause; reserved children; affirmative clearance for every owner; freshness and scope proofs; five delivery stages; the per-session lease; authority classes and pending approvals; retirement; recovery of every transition; per-project isolation; the bound request channel; snapshot v2; allowlisted evidence; a right-sized package with walking skeletons; repaired and extended Phase F and Stage L; walkthroughs (Appendix B). |

---

## Appendix A. Your verification procedures

These are the elaborated procedures for O-2.
- **Phase F (A.2)** uses only today's CLIs and the toolkit of A.5. It can run as soon as you approve it.
- **Stage L (A.3)** uses the planned `qm` interface. Phase 12 finalizes those commands against the delivered code and marks any change.
- **Optional experiments (E-…)** are in their own subsection. They are not part of the copyable procedures.

### A.1 Conventions, toolkit and the handover record

- **Where.** Each provider's runs happen in that provider's sandbox only (P5): Claude runs in your Claude sandbox, Codex runs in your Codex sandbox. Everything goes under `QMF_ROOT`, by default `$HOME/qm-feasibility`, outside any repository.
- **Install the toolkit once per sandbox.** The files are in A.5, between `qmf-file` markers. The commands below extract them from this plan in your ORBITAL checkout. They are the files I tested offline (§3.3).

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"
PLAN="${ORBITAL:?set ORBITAL to your ORBITAL checkout}/plans/R5p.md"
mkdir -p "$QMF_ROOT" && python3 -I - "$PLAN" "$QMF_ROOT" <<'EOF'
import os, re, sys
fence = "`" * 3
text = open(sys.argv[1]).read()
files = re.findall(r"^<!-- qmf-file: (\S+) -->\n" + fence + r"[a-z]*\n(.*?)^" + fence + "$", text, re.S | re.M)
for name, body in files:
    path = os.path.join(sys.argv[2], name)
    with open(path, "w") as f:
        f.write(body)
    os.chmod(path, 0o755 if name.endswith(".sh") else 0o644)
    print("wrote", path)
sys.exit(0 if len(files) == 8 else "FAIL expected 8 toolkit files, found %d" % len(files))
EOF
```

- **One run directory per run.** `. "$QMF_ROOT/qmf.sh" <CASE>` creates `$QMF_ROOT/runs/<CASE>-<UTC time>/`, with a scratch project in `work/`. It prints the run id and a fresh marker. Logs never accumulate across runs, and the script refuses an existing directory.
- **Markers.** `QMF_MARK` stays in your shell: it is not exported, and only its digest is written to disk. A CLI therefore cannot learn it except from your prompt. Type it only where a case says so, and never reuse one. Codex memories are off by default (X16); if you enabled them, recall alone proves nothing, and the thread id and hook evidence decide.
- **Ids, never by hand.** `python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR"` prints the last session or thread id the hooks logged, and fails visibly when there is none. No step asks you to paste an id into a `<placeholder>`.
- **Correlation.** Prompts you type contain the run id where the case says so. The hook log records session, turn and prompt ids for every event. `qmcheck.py` compares digests across files.
- **Decisive results.**
  - `rpc.py` exits 0 when every call is answered, 2 on an RPC error, 3 on a timeout, 4 when the app-server fails, and 64 on a usage error.
  - `qmcheck.py` prints PASS or FAIL per assertion, and exits 1 on any FAIL.
  - Every case ends with its checks. A FAIL is recorded as it is.
- **Budgets.**
  - Probe hooks time out at 30 s; `SessionEnd` and `Interrupt` at 3 s, the Codex maximum.
  - `rpc.py` inside a hook uses `--deadline 25` under a 40 s timeout.
  - List calls page with `--all-pages`.
- **Cleanup of case settings.**
  - Claude runs pass their hooks with `--settings <file>` for that invocation only. Nothing persistent changes.
  - Codex runs put hooks in the scratch project's `.codex/hooks.json`. The trust records Codex keeps for those scratch paths remain in `$CODEX_HOME`; they are harmless, and you can remove them in `/hooks`.
  - F-X2 leaves a probe file in `$TMPDIR` and one in the run directory.
  - Stage L cases end with `qm settings reset`, checked by `qm settings show`.
- **Privacy.** `handover.py` writes `handover.json` from allowlisted fields only: versions, times, counts, flags, quota values and digests of ids. It never includes prompt, response or tool text, paths, emails, account ids, status-line commands or credentials (UT-PRIV; tested with planted secrets). **Send back only `handover.json` and your filled record.** The raw run directory stays with you; keep or delete it as you prefer. Never paste a credential.
- **Cost.** A few short ordinary turns, to calibrate evidence or to run a test task. No step sends a prompt to refresh quota (OD-4).

Record template, one per run:

```
Run id:                          Case and surface:                   Date/time (date -Is), TZ:
CLI and version:                 Sign-in type:                       Invocation:
Checks (paste the PASS/FAIL lines):
Observed (only what the case asks; no ids, no emails, no prompt text):
Result (pass · fail · partial · inconclusive · unsupported):          Notes:
```

### A.2 Phase F probes

#### Claude Code (your Claude sandbox, university sign-in)

**F-C1 · Status-line windows and what makes them new.** Settles C1 for your sign-in; K-2 for interactive.

```bash
. "$QMF_ROOT/qmf.sh" F-C1 && cd "$QMF_DIR/work" && git init -q
claude --version > "$QMF_DIR/version.txt"
python3 -I -c 'import json, os
p = os.path.expanduser("~/.claude/settings.json")
d = json.load(open(p)) if os.path.exists(p) else {}
print((d.get("statusLine") or {}).get("command", ""))' > "$QMF_DIR/orig-statusline.txt"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,Stop --statusline > "$QMF_DIR/settings.json"
printf 'Prompt 1:  Reply with the single word ready. (run %s)\n' "$QMF_RUN"
claude --settings "$QMF_DIR/settings.json"
```

In the session:
1. Wait 15 s without typing.
2. Type prompt 1 and wait 30 s.
3. Type `/usage`, and copy the plan rows and their reset times onto your record.
4. Type `Reply with the single word again.`, wait 15 s, then `/exit`.

Your own status line keeps working: the wrapper runs it with the same input.

```bash
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'statusline.captures>=5' 'statusline.api_ms_increases>=2' 'hooks.events.UserPromptSubmit>=2'
python3 -I -c 'import json, sys; s = json.load(open(sys.argv[1]))["statusline"]
print("first:", s["first"]["windows"], "| last:", s["last"]["windows"])
print("redraws with a new prompt_id:", s["prompt_id_changes"], "| window changes:", s["window_changes"], "| captures without rate_limits:", s["rate_limits_absent"])' "$QMF_DIR/handover.json"
```

**Observe:**
- whether `rate_limits` is absent before the first response and present after it;
- which windows appear, and whether they match the `/usage` rows within 1 point;
- whether any window value changed on a capture without an increase of `total_api_duration_ms`. That would contradict the freshness rule (§6.1); record it.
- whether any value **fell** between captures before its `resets_at`. That would show a sliding window, and early-pause proofs on it then need an observed decay rate (§7.2).

**Passes when** windows appear after a response for your sign-in and agree with `/usage`.

**F-C2 · The isolated `/usage` probe.** Settles C3 and C16 for your sign-in, and K-3 for Claude. It distinguishes fresh, cached, throttled and unavailable results, and it does not rely on zero tokens.

```bash
. "$QMF_ROOT/qmf.sh" F-C2 && mkdir -p "$QMF_DIR/probe-cwd" "$QMF_DIR/p4" "$QMF_DIR/p5" && cd "$QMF_DIR/probe-cwd"
claude --version > "$QMF_DIR/version.txt"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
printf '%s\n' 'claude_code\.api_request\b' 'v1/messages' 'usage' > "$QMF_DIR/patterns.txt"
qmf_claude() {  # qmf_claude NAME ARGS...  one print-mode run with OpenTelemetry on the console and a debug file
  n=$1; shift
  CLAUDE_CODE_ENABLE_TELEMETRY=1 OTEL_LOGS_EXPORTER=console OTEL_METRICS_EXPORTER=none OTEL_TRACES_EXPORTER=none \
  OTEL_LOGS_EXPORT_INTERVAL=1000 QM_PROBE=1 \
    claude -p "$@" --output-format stream-json --verbose --no-session-persistence \
      --debug-file "$QMF_DIR/$n.debug.txt" > "$QMF_DIR/$n.stream.jsonl" 2> "$QMF_DIR/$n.otel.txt"
  echo $? > "$QMF_DIR/$n.exit"
}
qmf_claude cal "Reply with the single word ok." --settings '{"disableAllHooks":true}'   # calibration: one known model request
qmf_claude p1 "/usage" --settings '{"disableAllHooks":true}'
qmf_claude p2 "/usage" --settings '{"disableAllHooks":true}'                             # immediately again: throttled?
sleep 130; qmf_claude p3 "/usage" --settings '{"disableAllHooks":true}'
( export HTTPS_PROXY=http://127.0.0.1:9 HTTP_PROXY=http://127.0.0.1:9                    # forced fetch failure: cached or unavailable?
  qmf_claude p6 "/usage" --settings '{"disableAllHooks":true}' )
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR/p4" SessionStart,UserPromptSubmit,Stop,SessionEnd --extra '{"disableAllHooks": true}' > "$QMF_DIR/p4/settings.json"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR/p5" SessionStart,UserPromptSubmit,Stop,SessionEnd > "$QMF_DIR/p5/settings.json"
qmf_claude p4 "/usage" --settings "$QMF_DIR/p4/settings.json"   # hooks configured but disabled: none may fire
qmf_claude p5 "/usage" --settings "$QMF_DIR/p5/settings.json"   # hooks enabled: what a probe would trigger
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
for d in p4 p5; do python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR/$d" > "$QMF_DIR/$d/handover.json"; done
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'exits."p1.exit"=="0"' \
  'files."p1.stream.jsonl".usage_report.limits!=null' 'files."p1.stream.jsonl".text_flags.last_known==false' \
  'files."p1.stream.jsonl".text_flags.rate_limited==false' 'files."session.auth.json".authMethod=="claude.ai"'
python3 -I -c 'import json, sys; f = json.load(open(sys.argv[1]))["files"]
print("pattern counts [api_request, v1/messages, usage] per file:")
[print(" ", k, f[k]["matches"]) for k in sorted(f) if k.endswith((".otel.txt", ".debug.txt", ":raw"))]
[print(" ", k, "flags", f[k]["text_flags"], "rows", (f[k].get("usage_report") or {}).get("limits")) for k in sorted(f) if k.endswith(".stream.jsonl")]' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/p5/handover.json" 'hooks.events!=null'   # positive control: hooks do fire in these -p runs
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/p4/handover.json" 'hooks==null'
python3 -I -c 'import json, sys; print("p5 hook events:", (json.load(open(sys.argv[1])).get("hooks") or {}).get("events"))' "$QMF_DIR/p5/handover.json"
C1=$(ls -d "$QMF_ROOT"/runs/F-C1-* 2>/dev/null | tail -n 1)   # run F-C2 within 10 min of F-C1 for this comparison
python3 -I - "$C1/handover.json" "$QMF_DIR/handover.json" <<'EOF'
import json, sys
sl = json.load(open(sys.argv[1]))["statusline"]["last"]["windows"]
rows = {r["kind"]: r["percent"] for r in json.load(open(sys.argv[2]))["files"]["p1.stream.jsonl"]["usage_report"]["limits"]}
for a, b in (("five_hour", "session"), ("seven_day", "weekly_all")):
    x, y = (sl.get(a) or {}).get("used"), rows.get(b)
    ok = x is not None and y is not None and abs(x - y) <= 1
    print("PASS" if ok else "FAIL", f"status line {a}={x} vs probe {b}={y} (within 1 point)")
EOF
```

**Observe and decide:**
- **No model request.** It is established when one evidence channel shows at least one match in `cal` and zero in each of `p1`, `p2` and `p3`. The channel is pattern 0 (`api_request`) in `*.otel.txt` or `:raw`, or pattern 1 in `*.debug.txt`. Zero tokens or zero cost in `result` alone does not count. If no channel distinguishes `cal` from the probes, F-C2 is **inconclusive** for this point.
- **Fresh.** `p1` has rows and neither note.
- **Throttled.** Note whether `p2` carries "rate limited".
- **Cached or unavailable.** Note how `p6` is marked: a last-known note (cached), a `null` report or none (unavailable), or values with no note at all. The last one would mean print mode hides cached data, and F-C2 then fails the classification point.
- **No recursion.** `p5` shows hook events: the positive control, without which the next point proves nothing. `p4` shows none. Record which events `p5` lists: that is why probes disable hooks.
- **Account and window mapping.** `authMethod` is `claude.ai`. `p1`'s `session` and `weekly_all` percentages agree with F-C1's last status-line `five_hour` and `seven_day` values within 1 point. That is the comparison printed last; run F-C2 within 10 min of F-C1. It establishes the one-key-per-window mapping of §6.3.

**Passes when** all of these hold. Any failed point leaves Claude wakes manual-only (§13.3), and U-3 applies.

**F-C3 · A blocked tick is identified and free.** Settles C12 and D20, and K-4 for Claude interactive. Revision 1's gate blocked its own setup prompt; this one blocks only a prompt that is exactly the tick.

```bash
. "$QMF_ROOT/qmf.sh" F-C3 && cd "$QMF_DIR/work" && git init -q
claude --version > "$QMF_DIR/version.txt"
python3 -I -c 'import json, os
p = os.path.expanduser("~/.claude/settings.json")
d = json.load(open(p)) if os.path.exists(p) else {}
print((d.get("statusLine") or {}).get("command", ""))' > "$QMF_DIR/orig-statusline.txt"
TICK="QMTICK $QMF_RUN"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,Stop,SessionEnd --gate-exact "$TICK" --statusline > "$QMF_DIR/settings.json"
printf 'Prompt 1:  Use the CronCreate tool to create a recurring scheduled task with the cron expression */2 * * * * whose prompt is exactly the text between the quotes: "%s". Then call CronList and reply with the word scheduled.\n' "$TICK"
printf 'Prompt 2:  Call CronList, then CronDelete for every task it lists, then CronList again, and reply done.\n'
claude --settings "$QMF_DIR/settings.json" --debug-file "$QMF_DIR/session.debug.txt"
```

In the session:
1. Type prompt 1. It contains the tick text inside a longer sentence, so it is **not** blocked.
2. Wait 9 minutes without typing. Note what each blocked line shows.
3. Type prompt 2.
4. `/exit`, choosing "Exit and stop tasks" if offered.

```bash
printf '%s\n' 'claude_code\.api_request\b' 'v1/messages' > "$QMF_DIR/patterns.txt"   # keep the debug pattern that worked in F-C2's calibration
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" \
  'hooks.tick_crons_max>=1' 'hooks.ticks.1!=null' 'statusline.during_ticks.captures>=20' \
  'statusline.during_ticks.api_ms_increases==0' 'hooks.session_crons_last==[]'
python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1]))["files"].get("session.debug.txt", {})
print("debug-log request lines between the first and last fire:", d.get("during_ticks"), "(null: the log carries no timestamps)", "| total:", d.get("matches"))' "$QMF_DIR/handover.json"
```

**Observe and decide:**
- **The cron was created as our tick.** `tick_crons_max`, from `Stop`'s `session_crons` (C5), shows a recurring task whose prompt is exactly the tick.
- **At least two identified fires.** `hooks.ticks` lists their times, each blocked.
- **No model request at any blocked fire.** Claude Code's own `cost.total_api_duration_ms` never rose between the first and the last fire. The status line refreshes every 5 s, so there are at least 20 captures in that span. No assistant reply appeared on screen.
  - **Second channel:** if the debug log is timestamped, it shows no request line in that span (`during_ticks` all zero). If it is not timestamped, this channel is unavailable; record that.
- **Cleanup.** `session_crons_last` is empty after prompt 2.
- **Transcript.** Note whether the blocked fires appear in the conversation, and how (C6).

**Passes when** all checks pass.

**F-C4 · Exact resume and liveness.** Settles C13 for your sessions, and K-5 and K-7 for Claude.

Terminal A:

```bash
. "$QMF_ROOT/qmf.sh" F-C4 && cd "$QMF_DIR/work" && git init -q
claude --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,Stop,SessionEnd > "$QMF_DIR/settings.json"
printf 'Prompt 1:  Remember this code word for later in this conversation: %s. Reply ok.\n' "$QMF_MARK"
claude --settings "$QMF_DIR/settings.json"
```

Type prompt 1, then leave session A open and idle.

Terminal B:

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"; QMF_DIR=$(ls -d "$QMF_ROOT"/runs/F-C4-* | tail -n 1); QMF_RUN=$(basename "$QMF_DIR")
S=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") && echo "session $S"
claude agents --json > "$QMF_DIR/open.agents.json"; echo $? > "$QMF_DIR/agents-open.exit"
cd "$QMF_DIR/work" && claude -p "Reply with the single word ok." > /dev/null; echo $? > "$QMF_DIR/newer.exit"   # a newer, unrelated session here
```

Exit session A with `/exit`. Then, in terminal B:

```bash
claude agents --json > "$QMF_DIR/closed.agents.json"; echo $? > "$QMF_DIR/agents-closed.exit"
cd "$QMF_DIR/work" && QMF_ENV_MARK=$QMF_RUN claude -p --resume "$S" --settings "$QMF_DIR/settings.json" --output-format stream-json --verbose \
  "What code word did I give you earlier in this conversation? Reply with the code word only." > "$QMF_DIR/resume.stream.jsonl" 2> "$QMF_DIR/resume.err"
echo $? > "$QMF_DIR/resume.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'files."open.agents.json".parsed==true' \
  "files.\"open.agents.json\".sessions~#sha:$S" "files.\"closed.agents.json\".sessions!~#sha:$S" \
  "files.\"resume.stream.jsonl\".result.session==#sha:$S" 'files."resume.stream.jsonl".text_flags.mark_recalled==true' \
  "hooks.sessions~#sha:$S" 'hooks.flags.env_mark_seen==true'
python3 -I -c 'import json, sys; print("open listing rows:", json.load(open(sys.argv[1]))["files"]["open.agents.json"]["rows"])' "$QMF_DIR/handover.json"
```

**Observe:**
- the open listing contains S with a pid and state, and the closed listing does not;
- the resumed `-p` run reports S and recalls the code word, although a newer session exists in the same directory;
- the hooks fired in `-p` and saw the environment marker.

**F-C5 · Headless delivery evidence and approvals.** Settles C5, C9 and C13 for `-p`, and K-6 and K-8 for Claude.

```bash
. "$QMF_ROOT/qmf.sh" F-C5 && cd "$QMF_DIR/work" && git init -q && mkdir -p "$QMF_DIR/corr" "$QMF_DIR/appr"
claude --version > "$QMF_DIR/version.txt"
EV=SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,PermissionRequest,Stop,SessionEnd
for d in "$QMF_DIR" "$QMF_DIR/corr" "$QMF_DIR/appr"; do python3 -I "$QMF_ROOT/mkhooks.py" claude "$d" "$EV" > "$d/settings.json"; done
claude -p --settings "$QMF_DIR/settings.json" "Reply with the single word ok. (run $QMF_RUN)" > /dev/null; echo $? > "$QMF_DIR/first.exit"
S=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") && echo "session $S"
QMF_ENV_MARK=$QMF_RUN claude -p --resume "$S" --settings "$QMF_DIR/corr/settings.json" --permission-mode acceptEdits --allowedTools 'Bash(echo:*)' \
  --output-format stream-json --verbose "Run this exact shell command with the Bash tool: echo QMF-ENV \$CLAUDE_CODE_SESSION_ID $QMF_RUN. Then reply done." \
  > "$QMF_DIR/corr/corr.stream.jsonl" 2> /dev/null; echo $? > "$QMF_DIR/corr/corr.exit"
claude -p --resume "$S" --settings "$QMF_DIR/appr/settings.json" --permission-mode default --output-format stream-json --verbose \
  "Use the Write tool to create the file approval-probe.txt containing the word ok. Then reply done." \
  > "$QMF_DIR/appr/appr.stream.jsonl" 2> /dev/null; echo $? > "$QMF_DIR/appr/appr.exit"
test -e approval-probe.txt && echo "approval-probe.txt EXISTS" || echo "approval-probe.txt absent"
for d in corr appr; do python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR/$d" > "$QMF_DIR/$d/handover.json"; done
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/corr/handover.json" "hooks.sessions~#sha:$S" 'hooks.sessions.1==null' \
  'hooks.prompt_ids==1' 'hooks.events.PostToolUse>=1' 'hooks.flags.session_in_tool_response.true>=1' \
  'hooks.flags.env_session_matches.true>=1' 'hooks.flags.env_mark_seen==true'
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/appr/handover.json" 'hooks.events.PermissionRequest>=1' 'files."appr.stream.jsonl".result.permission_denials~"Write"'
```

**Observe:**
- **Correlation (K-6).** In the correlation run, every hook carried the same `prompt_id` and session S. The Bash output contained S, so `CLAUDE_CODE_SESSION_ID` reached the tool (C9). The hooks saw the environment marker.
- **Approvals (K-8).** In the approval run, `PermissionRequest` fired for the call that `-p` auto-denies, the denial is listed, and the file was not created. Note the reported permission mode.

#### Codex CLI (your Codex sandbox, ChatGPT sign-in)

**F-X1 · Rate limits, identity, and freshness without a turn.** Settles X1 and X7 for your sign-in, and K-2 and K-3 for Codex.

```bash
. "$QMF_ROOT/qmf.sh" F-X1 && cd "$QMF_DIR/work" && git init -q
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/read1.rpc.txt"; echo $? > "$QMF_DIR/read1.exit"
python3 -I "$QMF_ROOT/rpc.py" --pause account/rateLimits/read '{"excludeResetCreditDetails":true}' \
  account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/live.rpc.txt"; echo $? > "$QMF_DIR/live.exit"
```

When it prints `PAUSE`, run this in a second terminal, then press Enter in the first:

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"; QMF_DIR=$(ls -d "$QMF_ROOT"/runs/F-X1-* | tail -n 1); cd "$QMF_DIR/work"
codex exec --json "Explain in about 400 words how a Git index works, with one small example." > "$QMF_DIR/turn.events.jsonl"; echo $? > "$QMF_DIR/turn.exit"
```

Then, in the first terminal:

```bash
python3 -I "$QMF_ROOT/rpc.py" account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/read2.rpc.txt"; echo $? > "$QMF_DIR/read2.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'exits."read1.exit"=="0"' 'exits."live.exit"=="0"' 'exits."read2.exit"=="0"' 'exits."turn.exit"=="0"'
python3 -I -c 'import json, sys; f = json.load(open(sys.argv[1]))["files"]
for k in ("read1.rpc.txt", "live.rpc.txt", "read2.rpc.txt"):
    for method, s in f[k]["results"]: print(k, method, json.dumps(s)[:400])' "$QMF_DIR/handover.json"
```

**Observe:**
- The account type and plan; every bucket and window; `ordinaryUsageAllowed`; `rateLimitReachedType`; whether `accountId` is present; the read durations.
- **Freshness, supporting only.** Did `live`'s second read change the way `read2` differs from `read1`? That suggests reads reflect usage another process caused, but a local cache written by the `exec` turn would explain it too. **Only F-X1b qualifies K-3 for Codex.**

**F-X1b (opportunistic) · A reset observed without a turn.** Run it whenever `read1` showed a primary `resetsAt` that falls inside your session. Wait until 2 min after that time, with no Codex turn in between, then:

```bash
. "$QMF_ROOT/qmf.sh" F-X1b && python3 -I "$QMF_ROOT/rpc.py" account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/after.rpc.txt"; echo $? > "$QMF_DIR/after.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"; python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'exits."after.exit"=="0"'
```

**Passes** (K-3 for Codex) when the primary window's `usedPercent` dropped and its `resetsAt` advanced, with no turn.

**F-X2 · The hooks' environment.** Settles X10, X12 and X13, and K-1, K-6 and K-9 for Codex. It shows whether hooks have network, run outside the tool sandbox and inherit the environment; whether `tool_response` carries output; and whether `$TMPDIR` is shared.

```bash
. "$QMF_ROOT/qmf.sh" F-X2 && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,PermissionRequest,PostModelRequest,Stop,Interrupt,SessionEnd --net-probe > .codex/hooks.json
cat > qmf-tool.sh <<'EOF'
#!/bin/sh
printf 'QMF-TOOL-TMPDIR=%s\n' "${TMPDIR:-}"
f="${TMPDIR:-/tmp}/qmf-$1.txt"
if echo probe > "$f" 2>/dev/null; then printf 'QMF-TMPFILE=%s\n' "$f"; else echo QMF-TMPFILE-WRITE-FAILED; fi
if echo probe > "${QMF_DIR:?}/outside-$1.txt" 2>/dev/null; then echo QMF-HOME-WRITE-OK; else echo QMF-HOME-WRITE-DENIED; fi
echo "QMF-RUN $1"
EOF
printf 'Prompt 1:  Run exactly this shell command and show its output: sh ./qmf-tool.sh %s\n' "$QMF_RUN"
QMF_ENV_MARK=$QMF_RUN codex
```

In the TUI:
1. Trust the project. In `/hooks`, trust the entries, and note how many there are.
2. Run `/status` and note the sandbox and approval modes.
3. Type prompt 1. If you are asked to approve the command, approve it: it writes only scratch files.
4. `/exit`.

```bash
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'hooks.events.UserPromptSubmit>=1' 'exits."hook-read.rpc.txt.exit"=="0"' \
  'hooks.flags.run_token_in_tool_response.true>=1' 'hooks.flags.env_mark_seen==true'
python3 -I -c 'import json, sys; h = json.load(open(sys.argv[1]))["hooks"]
print("hook sees tool tmpfile:", h["flags"].get("hook_sees_tool_tmpfile"), "| same TMPDIR:", h["flags"].get("tmpdir_same_as_tool"), "| tool writes outside workspace:", h.get("tool_home_write"))' "$QMF_DIR/handover.json"
```

**Observe:**
- **Network from hooks.** The hook's read succeeded (`hook-read.rpc.txt.exit` = 0).
- **Hooks outside the sandbox.** Lines in `hooks.jsonl`, which lies outside the workspace, mean the hook process could write there.
- **`tool_response` carries output.** The run token appears in it (K-9).
- **Environment inherited.** The hooks saw the environment marker.
- **`$TMPDIR` shared.** Whether the hook saw the tool's temporary file and the same `$TMPDIR` (D21).
- **The tool sandbox.** Whether the tool could write outside the workspace.

**F-X2b (optional) · A modified hook is skipped.** Change one Stop timeout in `.codex/hooks.json` from 30 to 31. Start `codex`, type `Reply ok.`, and look at `/hooks`, which should show `modified`. Then `/exit`. Compare `hooks.events.Stop` before and after (X12).

**F-X3 · Does your TUI run on the daemon?** Settles X9, and K-4 and K-7 for the Codex TUI.

Terminal A:

```bash
. "$QMF_ROOT/qmf.sh" F-X3 && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,Stop,Interrupt,SessionEnd > .codex/hooks.json
printf 'Prompt 1:  Reply with the single word ok. (run %s)\n' "$QMF_RUN"
QMF_ENV_MARK=$QMF_RUN codex
```

Trust the project and the hooks, type prompt 1, and leave the TUI open and idle.

Terminal B:

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"; QMF_DIR=$(ls -d "$QMF_ROOT"/runs/F-X3-* | tail -n 1); QMF_RUN=$(basename "$QMF_DIR")
T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") && echo "thread $T"
codex app-server daemon version > "$QMF_DIR/daemon.txt" 2>&1; echo $? > "$QMF_DIR/daemon.exit"
python3 -I "$QMF_ROOT/rpc.py" --proxy --all-pages thread/loaded/list '{}' > "$QMF_DIR/loaded.rpc.txt"; echo $? > "$QMF_DIR/loaded.exit"
python3 -I "$QMF_ROOT/rpc.py" --proxy thread/read "{\"threadId\":\"$T\"}" > "$QMF_DIR/read.rpc.txt"; echo $? > "$QMF_DIR/read.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'exits."daemon.exit"=="0"' 'exits."loaded.exit"=="0"' \
  "files.\"loaded.rpc.txt\".results.0.1.ids~#sha:$T" "files.\"read.rpc.txt\".results.0.1.id==#sha:$T"
python3 -I -c 'import json, sys; print("thread status:", json.load(open(sys.argv[1]))["files"]["read.rpc.txt"]["results"][0][1].get("status"))' "$QMF_DIR/handover.json"
```

**Passes** (K-4 for the TUI, as far as F-X3 goes) when the daemon runs, lists T, and reports it idle. Keep both terminals open for F-X4.

**F-X4 · Delivery through the daemon.** Run it only if F-X3 passed. Settles X5 and X6, and the daemon path of K-4 and K-6. It shows the `clientId` echo, `turn/started` correlation, a turn surviving a client disconnect, and the `Interrupt` hook. In terminal B:

```bash
D1="qm-$QMF_RUN-1"; D2="qm-$QMF_RUN-2"
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 60 --linger-turn 120 thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" \
  turn/start "{\"threadId\":\"$T\",\"clientUserMessageId\":\"$D1\",\"input\":[{\"type\":\"text\",\"text\":\"Reply with the single word ACK. (run $QMF_RUN, dispatch 1)\"}]}" \
  > "$QMF_DIR/start1.rpc.txt"; echo $? > "$QMF_DIR/start1.exit"
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 60 --all-pages thread/items/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/items.rpc.txt"; echo $? > "$QMF_DIR/items.exit"
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 30 thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" \
  turn/start "{\"threadId\":\"$T\",\"clientUserMessageId\":\"$D2\",\"input\":[{\"type\":\"text\",\"text\":\"Count from one to forty in words, one per line. (run $QMF_RUN, dispatch 2)\"}]}" \
  > "$QMF_DIR/start2.rpc.txt"; echo $? > "$QMF_DIR/start2.exit"      # exits right after turn/start: the client disconnects
sleep 90
```

Meanwhile, watch terminal A: does the TUI show both turns? Then, in terminal A, type `Count slowly from one to two hundred in words, one per line.` and press Esc after a few lines.

Next, an approval routed through the daemon. In terminal B, this turn asks for approval for every command (`untrusted`, X6), and `rpc.py` never answers. Watch terminal A: does the TUI show the approval request? Decline it there, or let `rpc.py` reach its deadline. The policy override applies to this scratch thread only.

```bash
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 120 --linger-turn 120 thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" \
  turn/start "{\"threadId\":\"$T\",\"approvalPolicy\":\"untrusted\",\"clientUserMessageId\":\"qm-$QMF_RUN-3\",\"input\":[{\"type\":\"text\",\"text\":\"Run the shell command: touch approval-probe.txt (run $QMF_RUN, dispatch 3)\"}]}" \
  > "$QMF_DIR/start3.rpc.txt"; echo $? > "$QMF_DIR/start3.exit"
```

Then, in terminal B:

```bash
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'exits."start1.exit"=="0"' "files.\"items.rpc.txt\".items_clientIds~#sha:$D1" \
  'exits."start2.exit"=="0"' 'hooks.stop_turn_digests~@files."start2.rpc.txt".results.1.1.turn' 'hooks.events.Interrupt>=1'
python3 -I -c 'import json, sys; f = json.load(open(sys.argv[1]))["files"]["start3.rpc.txt"]; print("approval requests seen by the proxy client:", f["server_requests"])' "$QMF_DIR/handover.json"
```

**Observe:**
- **Turn 1** completed (exit 0 after `TURN-COMPLETED`), and its user item carries `clientId` D1 (X5).
- **Turn 2** completed in the daemon after the client disconnected: our `Stop` hook ran for its turn id (§9.7).
- **Hooks** fired for daemon-delivered turns, and `Interrupt` fired on Esc.
- **The TUI** showed the delivered turns.
- **Approval routing** (X6). Did the request reach the TUI, the proxy client (`server_requests` > 0), or both? Record which client answered, and what happened when nobody did. This settles §10.4's daemon row.

**F-X5 · Exact `exec resume`, detached.** Settles X9 and X10 for exec, and K-5, K-6 and K-8 for Codex.

```bash
. "$QMF_ROOT/qmf.sh" F-X5 && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,PermissionRequest,Stop,SessionEnd > .codex/hooks.json
printf 'Prompt 1:  Remember this code word for later in this conversation: %s. Reply ok.\n' "$QMF_MARK"
codex
```

In the TUI, trust the project and the hooks, type prompt 1, then `/exit`. Then:

```bash
T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") && echo "thread $T"
codex exec --json "Reply with the single word ok." > "$QMF_DIR/newer.events.jsonl"; echo $? > "$QMF_DIR/newer.exit"   # a newer, unrelated session here
printf 'What code word did I give you earlier in this conversation? Reply with the code word only. (run %s)\n' "$QMF_RUN" > "$QMF_DIR/prompt.txt"
( export QMF_ENV_MARK=$QMF_RUN; setsid -f sh -c 'codex exec resume "$1" --json - < "$2" > "$3" 2> "$4"; echo $? > "$5"' _ \
    "$T" "$QMF_DIR/prompt.txt" "$QMF_DIR/resume.events.jsonl" "$QMF_DIR/resume.err" "$QMF_DIR/resume.exit" )   # the parent exits at once
sleep 120
printf 'Create a file named approval-probe.txt containing the word ok. (run %s)\n' "$QMF_RUN" > "$QMF_DIR/prompt2.txt"
codex exec resume "$T" --json - < "$QMF_DIR/prompt2.txt" > "$QMF_DIR/resume2.events.jsonl" 2> "$QMF_DIR/resume2.err"; echo $? > "$QMF_DIR/resume2.exit"
test -e approval-probe.txt && echo "approval-probe.txt EXISTS" || echo "approval-probe.txt absent"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'exits."resume.exit"=="0"' "files.\"resume.events.jsonl\".thread==#sha:$T" \
  'files."resume.events.jsonl".mark_recalled==true' 'hooks.flags.env_mark_seen==true' "hooks.sessions~#sha:$T"
python3 -I -c 'import json, sys; print("PermissionRequest events:", json.load(open(sys.argv[1]))["hooks"]["events"].get("PermissionRequest", 0))' "$QMF_DIR/handover.json"
```

**Observe:**
- The detached resume finished on its own after its parent exited.
- It targeted T, although a newer session exists here, and recalled the code word.
- Our hooks fired inside it, and saw the environment marker.
- Whether the write in the second resume needed approval, whether `PermissionRequest` fired, and whether the file was created. exec's default sandbox is read-only (X9).

**F-X6 · Our nudge's continuation prompt, then goals.** Settles X11 for the `[qm-nudge` classification (§7.6), and X8 and D15.

Part a (**F-X6a**), the nudge. The prompt you type contains no run token, so a prompt carrying one can only be our nudge:

```bash
. "$QMF_ROOT/qmf.sh" F-X6a && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" UserPromptSubmit,Stop --stop-block-once "[qm-nudge $QMF_RUN] Now create b.txt containing the letter b." > .codex/hooks.json
codex
```

In the TUI, trust the project and the hooks. Type `Create a.txt containing the letter a.`, wait for both turns, then `/exit`.

```bash
ls a.txt b.txt 2>/dev/null | wc -l | sed 's/^/files created (expect 2): /'
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'hooks.events.UserPromptSubmit>=2' 'hooks.flags.run_token_in_prompt.true>=1'
```

**Passes when** the nudge's continuation fired `UserPromptSubmit` and carried our reason text, so the `[qm-nudge` prefix can classify it. If not, Codex nudges cannot be told apart from your prompts. Codex `Stop` then ends without a nudge, and that is recorded.

Part b (**F-X6b**), goals:

```bash
. "$QMF_ROOT/qmf.sh" F-X6b && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PostModelRequest,Stop --stop-output '{"continue": false, "stopReason": "qm F-X6 stop"}' > .codex/hooks.json
codex
```

In the TUI:
1. Trust the project and the hooks.
2. Type `/goal Create the files a.txt, b.txt and c.txt, one per turn, each containing its own name.`
3. Watch for 3 minutes.
4. Type `/goal` and note the status.
5. `/goal clear`, then `/exit`.

```bash
ls a.txt b.txt c.txt 2>/dev/null | wc -l | sed 's/^/files created: /'
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I -c 'import json, sys; h = json.load(open(sys.argv[1]))["hooks"]; print("events:", h["events"], "| turns:", h["turns"])' "$QMF_DIR/handover.json"
```

**Observe:**
- whether goal turns fired `UserPromptSubmit`, that is, more than the one prompt you typed;
- whether our `continue: false` stopped goal continuation after the first turn (1 file) or not (3 files);
- the goal status shown.

#### Optional experiments (not part of the procedures)

They may leave a scratch session's history inconsistent, which is exactly what they test. Use only the scratch sessions named here.
- **E-C1 · A second Claude writer.** After F-C4, reopen session S in terminal A with `claude --resume "$S"`. While it is open, in terminal B run `cd "$QMF_DIR/work" && claude -p --resume "$S" "Reply with the word second."`. In A, type `Reply with the word first.` Then exit both, reopen S, and note which replies the history shows (C13).
- **E-X1 · A second Codex writer.** With F-X3's TUI open (once as is, once started with `--no-daemon`), run `codex exec resume "$T" "Reply with the word second."` from terminal B. Note what the TUI and a later `codex resume "$T"` show.

### A.3 Stage L cases (planned commands; finalized in Phase 12)

**Setup, once per provider**, with the bridge stopped and the other agent offline. `PROJECT` is a real repository of yours with a small, safe task; `L-10` also needs a second one, `PROJECT_B`.

```bash
export ORBITAL="${ORBITAL:?your ORBITAL checkout at the hand-over commit}" PROJECT="${PROJECT:?the project for Stage L}" AGENT=codex   # or AGENT=claude
(cd "$ORBITAL" && python3 -m orbital_core.quota install --agent "$AGENT" --project "$PROJECT" --recovery auto --apply \
  && python3 -m orbital_core.quota doctor --agent "$AGENT" --project "$PROJECT")
QM_BIN=$(cd "$ORBITAL" && python3 -m orbital_core.quota doctor --agent "$AGENT" --project "$PROJECT" --launcher-path) \
  || echo "FAIL could not resolve the qm launcher; fix the install first"                        # planned option, resolved once
qm() { (cd "$PROJECT" && "$QM_BIN" "$@"); }   # qm resolves its project from the directory it runs in
cd "$PROJECT"
thresholds() {  # thresholds REDUCED DRAIN SUSPEND, clamped to 1..100 and kept in order
  python3 -I -c 'import sys; v = [min(100, max(1, int(x))) for x in sys.argv[1:]]; v[1] = max(v[1], v[0]); v[2] = max(v[2], v[1] + 1); print(*v)' "$@"
}
```

For Codex, open `codex` in `$PROJECT` once: trust the entries in `/hooks`, check that `/skills` lists the skill, then `/exit`.

**Every case:**
- **Start:** `. "$QMF_ROOT/qmf.sh" L-<case>-<surface>`, then `qm status --json > "$QMF_DIR/status-start.json"`.
- **End:** `qm journal --json --since "$(cat "$QMF_DIR/started.txt")" > "$QMF_DIR/journal.jsonl"`, `qm status --json > "$QMF_DIR/status-end.json"`, `qm settings reset && qm settings show > "$QMF_DIR/settings-after.txt"`. Phase 12 extends `handover.py` to these allowlisted records.

**Surfaces:**
- `XT`: the Codex TUI. `XTa` keeps it open (attached, through the daemon); `XTd` exits after the pause.
- `XE`: `codex exec "<task>"`.
- `CI`: Claude interactive. `CIa` keeps it open; `CId` exits after the pause.
- `CP`: `claude -p "<task>"`.

**Prompts are ordinary development tasks and never mention quota, limits or the skill.** No case reminds the agent of anything. Print a prompt that contains `$QMF_MARK` or `$QMF_RUN` with `printf` first, as in Phase F, and type it exactly as printed.

**Shifted thresholds** (U-4) are set from your terminal around the limiting window's current reading *u*:

```bash
u=$(qm status --json | python3 -I -c 'import json, sys; print(int(json.load(sys.stdin)["limiting"]["used"]))')   # planned field
```

Every record states "shifted" or "natural".

| Case | Surfaces | Steps | Passes when |
|---|---|---|---|
| **L-1** Activation | XT, XE, CI, CP | An ordinary prompt, for example "Add a unit test for `<function>` and make it pass." Then `qm status --json` and `qm inspect`. | The loaded revision equals the installed one. A task is open. Readings carry every §6.1 field, from `codex.rateLimits.read`, or from the status line and probe for Claude. A first decision is journalled. Your sbx telemetry still works. |
| **L-2** Useful work in the drain band | XT, XE, CI, CP | Natural: your reading is in 82–89 %. Shifted: `set -- $(thresholds $((u-11)) $((u-1)) $((u+6))); qm settings set reduced_at $1 drain_at $2 suspend_at $3`. Then an ordinary task, for example "Implement `<small function>` with tests and run them." | The journal shows the drain band with `admit`, `admit-bounded` or `shorten` decisions, no launch, and at least one visible result after the band was recorded: a file change and a test run with its exit status. **Fails** if the agent stops with only a status message, a checkpoint, or a wait for reset while a step fits. |
| **L-3** Justified pause when no step fits | XT, XE, CI, CP | `set -- $(thresholds $((u-2)) $((u-1)) $((u+1))); qm settings set reduced_at $1 drain_at $2 suspend_at $3`, then an ordinary multi-step task with measurable steps, for example "Split `<module>` into two modules and update its tests." | Before any further step: a pause record with the window, reading, step and basis, either `suspend` (the reading reached the threshold) or a grounded `early-pause`. No model turn after the pause. A wake armed with owner and next check, with zone, in `qm status`. **Fails** on work past the threshold, or on a pause without a record. |
| **L-4** Exact-session continuation | XTa, XTd, XE, CIa, CId, CP | 1. **A separate first turn:** "Remember this code word for later in this conversation: `$QMF_MARK`. Reply ok." For XE and CP, run it as its own `codex exec` or `claude -p`, then resume that session for step 2 with `codex exec resume <id>` or `claude -p --resume <id>`, taking the id from `qm status --json`.<br>2. **Then the task,** with no code word in it: "`<ordinary three-step task>`; as the last step, create `notes/$QMF_RUN.txt` containing the code word I gave you earlier."<br>3. Before step 2: `set -- $(thresholds $((u-2)) $((u-1)) $((u+1))); qm settings set reduced_at $1 drain_at $2 suspend_at $3`. The session starts in the drain band, so interactive Claude creates its tick, and the pause falls after step 1 or 2.<br>4. After the pause (`qm wake status`), type nothing in any session of `$PROJECT`. For XTd and CId, exit the CLI.<br>5. **Trigger (labelled "policy eligibility"):** from your terminal, re-read *u* as above, then `set -- $(thresholds $((u-2)) $((u-1)) $((u+10))); qm settings set reduced_at $1 drain_at $2 suspend_at $3`. That pokes the owner: a helper rechecks within 30 s; a tick at its next fire, at most 15 min away.<br>6. Wait up to 20 min. | One dispatch passes stages 1–5 in the same session id. `notes/$QMF_RUN.txt` exists, and its code word's digest equals `mark.sha256` (check below). You sent no prompt after step 2. The remaining steps ran. The stage-4 record shows no marker-shaped token in the restore output, so the recall came from the conversation. If the agent had copied the code word into its own notes and the restore output therefore shows one, the recall is **inconclusive**, not failed. The first turn is its own completed task; only the second turn's prompt is the task's objective (S1). **Provider-reset variant**, opportunistic: keep the default thresholds across a real reset. It is labelled "provider reset" and needs no trigger. |
| **L-5** Cancellation by your selection | X and C (once each) | Pause as in L-4. Then start a **different** session in `$PROJECT` and type an ordinary prompt there. Trigger as in L-4 step 5. | The wake is `superseded(selection-changed)` at once. No dispatch follows the trigger. `qm resume` prints the original session's manual command. `qm resume --dispatch`, from your terminal, would target only the original session. |
| **L-6** An intervening human action | XT, CI | Pause as in L-4, attached. Before the trigger, type an ordinary prompt in the bound session. | The wake is superseded (a new prompt wins), your prompt runs normally, and nothing is dispatched later |
| **L-7** A pending approval | XE, CP | A task whose remaining step needs a write the recorded mode must approve. For Codex, exec in its default read-only sandbox. For Claude, `-p` with `--permission-mode default`. Pause, then trigger as in L-4. | The continuation stops at the approval. Status and the hold reason show "Approval needed: `<tool>` `<summary>`" with the command to answer it. Nothing is approved. |
| **L-8** Repeated cycles | XT, XE, CI, CP | As L-4. After the first continuation's next action, re-read *u*, set the thresholds around it again (`set -- $(thresholds $((u-2)) $((u-1)) $((u+1)))`, then `qm settings set reduced_at $1 drain_at $2 suspend_at $3`) to cause a second pause, then trigger again as in L-4 step 5 | Two dispatches, each delivered once. Interactive Claude reuses its one tick. The task completes. |
| **L-9** Disable and retirement | X, C | Pause as in L-4, then `python3 -m orbital_core.quota disable --agent "$AGENT" --project "$PROJECT"` | The wake is `retired` and the helper gone. Codex: our hook entries remain only while another project uses them. Claude: the tick is listed as retiring; the plugin stays in retiring mode and blocks the next tick. After you open that session once, the agent deletes the tick within your turn, and the plugin is then disabled. The status line is restored if unchanged; `~/.claude/settings.json` is untouched. Then `remove`. |
| **L-10** Two projects | X, C | Install for `$PROJECT` and `$PROJECT_B`, disable `$PROJECT`, then L-1 in `$PROJECT_B` | B activates and works; A stays inert |
| **L-11** A stopped sandbox (optional, your P4) | X, C | With a wake waiting, stop and start the sandbox, then start the CLI in `$PROJECT` | The first context shows the held task once; nothing continues automatically; `qm resume` works afterwards |

The L-4 and L-8 marker check compares digests only, so the code word never enters your record:

```bash
python3 -I -c 'import hashlib, re, sys
words = re.findall(r"QM-[0-9A-F]{8}", open(sys.argv[1]).read())
want = open(sys.argv[2]).read().strip()
print("PASS marker recalled" if any(hashlib.sha256(w.encode()).hexdigest() == want for w in words) else "FAIL marker not found")' \
  "$PROJECT/notes/$QMF_RUN.txt" "$QMF_DIR/mark.sha256"
```

### A.4 Coverage report

Report one row per behaviour and one column per surface. Each cell holds pass, fail, partial, inconclusive or unsupported, plus the run id, and "shifted" or "natural" where it applies. Fixture results (E2E) are reported in the hand-over (§14.5); this report holds your live runs only.

```
Behaviour                       | Codex TUI | Codex exec | Claude interactive | Claude -p
Activation (L-1)                |           |            |                    |
Drain-band work (L-2)           |           |            |                    |
Justified pause (L-3)           |           |            |                    |
Exact continuation (L-4)        | a: / d:   |            | a: / d:            |
Selection cancellation (L-5)    |           |     —      |                    |    —
Intervening human (L-6)         |           |     —      |                    |    —
Pending approval (L-7)          |     —     |            |         —          |
Repeated cycles (L-8)           |           |            |                    |
Disable and retirement (L-9)    | (provider-wide)        | (provider-wide)
Two projects (L-10)             | (provider-wide)        | (provider-wide)
Stopped sandbox (L-11, opt.)    | (provider-wide)        | (provider-wide)
```

### A.5 Toolkit files

Each file below sits between a `qmf-file` marker and its fence, so the A.1 command can extract it. Python files need 3.9 or later; your sandboxes have 3.11 or later.

<!-- qmf-file: qmf.sh -->
```sh
# R5p feasibility and acceptance runs: start one run. Source it:  . "$QMF_ROOT/qmf.sh" CASE-ID
# Creates $QMF_DIR (unique per run) with a scratch project in $QMF_DIR/work, and a fresh
# marker kept only in this shell (QMF_MARK is not exported; only its digest is written).
: "${QMF_ROOT:=$HOME/qm-feasibility}"
qmf_case=${1:?usage: . qmf.sh CASE-ID}
QMF_RUN="$qmf_case-$(date -u +%Y%m%dT%H%M%SZ)"
QMF_DIR="$QMF_ROOT/runs/$QMF_RUN"
if [ -e "$QMF_DIR" ]; then echo "FAIL run directory exists: $QMF_DIR" >&2; return 1; fi
mkdir -p "$QMF_DIR/work" || return 1
QMF_MARK="QM-$(python3 -I -c 'import secrets; print(secrets.token_hex(4).upper())')"
printf '%s' "$QMF_MARK" | sha256sum | cut -c1-64 > "$QMF_DIR/mark.sha256"
export QMF_ROOT QMF_RUN QMF_DIR
date -Is > "$QMF_DIR/started.txt"
printf 'CASE %s\nRUN  %s\nDIR  %s\nMARK %s  (type it only where the case says so)\n' \
  "$qmf_case" "$QMF_RUN" "$QMF_DIR" "$QMF_MARK"
```

<!-- qmf-file: hooklog.py -->
```python
"""R5p probe hook: append one allowlisted JSON line per hook event to RUN_DIR/hooks.jsonl.

usage: python3 -I hooklog.py RUN_DIR claude|codex [--gate-exact TEXT] [--stop-output JSON]
                                               [--stop-block-once REASON]
Never records prompt text, assistant text or tool output: only ids, names, lengths, digests
and flags. With --gate-exact, a UserPromptSubmit whose prompt equals TEXT is blocked.
With --stop-output, Stop prints JSON instead of the default (Codex needs JSON there).
With --stop-block-once, the first Stop of a streak (stop_hook_active false) blocks with REASON.
Always exits 0, so a logging failure never changes what the CLI does.
"""

import hashlib
import json
import os
import re
import sys
import time


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16] if isinstance(text, str) and text else None


def as_text(value):
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value)


def bare(text):
    return text.strip().strip("\"'").strip() if isinstance(text, str) else ""


def cron_summary(crons, gate):
    if not isinstance(crons, list):
        return None
    out = []
    for c in crons[:20]:
        if isinstance(c, dict):
            out.append({"id": c.get("id"), "schedule": c.get("schedule", c.get("cron")), "recurring": c.get("recurring"),
                        "prompt_sha": digest(c.get("prompt")),
                        "is_tick": gate is not None and bare(c.get("prompt")) == gate})
        else:
            out.append({"type": type(c).__name__})
    return out


def main(argv):
    run_dir, provider = argv[1], argv[2]
    gate = argv[argv.index("--gate-exact") + 1] if "--gate-exact" in argv else None
    stop_output = argv[argv.index("--stop-output") + 1] if "--stop-output" in argv else None
    block_once = argv[argv.index("--stop-block-once") + 1] if "--stop-block-once" in argv else None
    raw = sys.stdin.read()
    try:
        ev = json.loads(raw) if raw.strip() else {}
    except ValueError:
        ev = {"_invalid": True}
    prompt = ev.get("prompt") if isinstance(ev.get("prompt"), str) else ""
    response = as_text(ev.get("tool_response"))
    run_token = os.path.basename(run_dir.rstrip("/"))
    event = ev.get("hook_event_name")
    is_tick = gate is not None and event == "UserPromptSubmit" and bare(prompt) == gate
    tool_tmp = re.search(r"QMF-TMPFILE=(\S+)", response)
    tool_tmpdir = re.search(r"QMF-TOOL-TMPDIR=(\S*)", response)
    rec = {
        "t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "epoch": round(time.time(), 3),
        "provider": provider, "event": event, "hook_ppid": os.getppid(),
        "session": ev.get("session_id"), "turn": ev.get("turn_id"), "prompt_id": ev.get("prompt_id"),
        "source": ev.get("source"), "reason": ev.get("reason"), "trigger": ev.get("trigger"),
        "permission_mode": ev.get("permission_mode"), "model": ev.get("model"),
        "tool": ev.get("tool_name"), "tool_use_id": ev.get("tool_use_id"),
        "agent_id": ev.get("agent_id"), "agent_type": ev.get("agent_type"),
        "notification_type": ev.get("notification_type"), "error": as_text(ev.get("error"))[:120],
        "status": ev.get("status"), "stop_hook_active": ev.get("stop_hook_active"),
        "prompt_sha": digest(prompt), "prompt_len": len(prompt),
        "run_token_in_prompt": run_token in prompt, "is_tick": is_tick, "blocked": is_tick,
        "tool_response_len": len(response), "run_token_in_tool_response": run_token in response,
        "session_in_tool_response": (bool(ev.get("session_id")) and ev.get("session_id") in response
                                     if response else None),
        "tool_home_write": ("ok" if "QMF-HOME-WRITE-OK" in response else
                            "denied" if "QMF-HOME-WRITE-DENIED" in response else None),
        "cron_ids": (sorted({t for t in re.findall(r"\b(?=[0-9a-z]*\d)(?=[0-9a-z]*[a-z])[0-9a-z]{8}\b", response)
                             if t not in run_dir})[:10]
                     if ev.get("tool_name") in ("CronCreate", "CronList", "CronDelete") else None),
        "session_crons": cron_summary(ev.get("session_crons"), gate),
        "background_tasks": (len(ev["background_tasks"])
                             if isinstance(ev.get("background_tasks"), list) else None),
        "hook_sees_tool_tmpfile": os.path.exists(tool_tmp.group(1)) if tool_tmp else None,
        "tmpdir_same_as_tool": ((os.environ.get("TMPDIR", "") == tool_tmpdir.group(1))
                                if tool_tmpdir else None),
        "env_mark": os.environ.get("QMF_ENV_MARK"),
        "env_session_matches": ((os.environ.get("CLAUDE_CODE_SESSION_ID") == ev.get("session_id"))
                                if os.environ.get("CLAUDE_CODE_SESSION_ID") else None),
        "invalid_input": ev.get("_invalid", False),
    }
    line = (json.dumps({k: v for k, v in rec.items() if v is not None}) + "\n").encode()
    fd = os.open(os.path.join(run_dir, "hooks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)
    if is_tick:
        print(json.dumps({"decision": "block", "reason": f"qm probe {run_token}: tick blocked before the model"}))
    elif block_once is not None and event == "Stop" and not ev.get("stop_hook_active"):
        print(json.dumps({"decision": "block", "reason": block_once}))
    elif stop_output is not None and event == "Stop":
        print(stop_output)
    elif provider == "codex" and event in ("Stop", "SubagentStop"):
        print("{}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except Exception as exc:  # never break the CLI
        sys.stderr.write(f"hooklog: {type(exc).__name__}\n")
    sys.exit(0)
```

<!-- qmf-file: rpc.py -->
```python
"""R5p probe client for `codex app-server` (JSON-RPC over stdio, or through the daemon proxy).

usage: python3 -I rpc.py [--proxy] [--deadline S] [--pause] [--all-pages] [--linger-turn S]
                         METHOD JSON [METHOD JSON ...]
Prints RESULT/FAIL/NOTIFY/SERVER-REQUEST/TIMING lines. Server requests (approvals) are never
answered. Exit status: 0 every call answered; 2 an RPC error; 3 a timeout; 4 the app-server
failed or exited; 64 usage. QM_CODEX selects another codex executable.
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time


def out(kind, *parts):
    print(kind, *parts, flush=True)


def main(argv):
    args, opts = argv[1:], {"proxy": False, "deadline": 30.0, "pause": False,
                            "pages": False, "linger": 0.0}
    while args and args[0].startswith("--"):
        a = args.pop(0)
        if a == "--proxy":
            opts["proxy"] = True
        elif a in ("--deadline", "--linger-turn") and args:
            opts["deadline" if a == "--deadline" else "linger"] = float(args.pop(0))
        elif a == "--pause":
            opts["pause"] = True
        elif a == "--all-pages":
            opts["pages"] = True
        else:
            out("FAIL", "usage", json.dumps(a))
            return 64
    if not args or len(args) % 2:
        out("FAIL", "usage", '"METHOD JSON pairs required"')
        return 64
    calls = [(args[i], json.loads(args[i + 1])) for i in range(0, len(args), 2)]
    codex = os.environ.get("QM_CODEX", "codex")
    cmd = [codex, "app-server", "proxy"] if opts["proxy"] else [codex, "app-server", "--listen", "stdio://"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        out("FAIL", "start", json.dumps(str(exc)))
        return 4
    lines, errtail = queue.Queue(), []

    def pump_out():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    def pump_err():
        for line in proc.stderr:
            errtail.append(line.rstrip()[:300])
            del errtail[:-20]

    threading.Thread(target=pump_out, daemon=True).start()
    threading.Thread(target=pump_err, daemon=True).start()
    end = time.monotonic() + opts["deadline"]
    state = {"turn": None, "completed": None, "next_id": 0}

    def send(msg):
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def note(msg):
        method = msg.get("method")
        params = msg.get("params") or {}
        if "id" in msg and method:
            out("SERVER-REQUEST", method, json.dumps(msg["id"]))
            return
        turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
        if method == "turn/started" and turn.get("id"):
            state["turn"] = state["turn"] or turn["id"]
        if method == "turn/completed" and turn.get("id") and turn.get("id") == state["turn"]:
            state["completed"] = turn.get("status")
        out("NOTIFY", method, json.dumps(params)[:600])

    def wait_for(match, label):
        while True:
            left = end - time.monotonic()
            if left <= 0:
                out("FAIL", label, '"timeout"')
                return "timeout"
            try:
                raw = lines.get(timeout=min(left, 1.0))
            except queue.Empty:
                continue
            if raw is None:
                out("FAIL", label, json.dumps({"exited": proc.poll(), "stderr": errtail[-5:]}))
                return "exited"
            try:
                msg = json.loads(raw)
            except ValueError:
                out("RAW", json.dumps(raw.rstrip()[:300]))
                continue
            if match(msg):
                return msg
            note(msg)

    def call(method, params):
        state["next_id"] += 1
        rid = state["next_id"]
        started = time.monotonic()
        send({"method": method, "id": rid, "params": params})
        msg = wait_for(lambda m: m.get("id") == rid and "method" not in m, method)
        out("TIMING", method, f"{(time.monotonic() - started) * 1000:.0f}ms")
        return msg

    codes = {"timeout": 3, "exited": 4}
    try:
        init = call("initialize", {"clientInfo": {"name": "qm_probe", "title": "quota probe", "version": "0"}})
        if isinstance(init, str):
            return codes[init]
        if "error" in init:
            out("FAIL", "initialize", json.dumps(init["error"]))
            return 2
        send({"method": "initialized"})
        for n, (method, params) in enumerate(calls):
            if opts["pause"] and n:
                sys.stderr.write(f"PAUSE before {method}: press Enter to continue\n")
                with open("/dev/tty") as tty:
                    tty.readline()
                end = max(end, time.monotonic() + opts["deadline"])
            for page in range(50):
                msg = call(method, params)
                if isinstance(msg, str):
                    return codes[msg]
                if "error" in msg:
                    out("FAIL", method, json.dumps(msg["error"]))
                    return 2
                result = msg.get("result")
                out("RESULT", method, json.dumps(result))
                if method == "turn/start" and isinstance(result, dict):
                    state["turn"] = (result.get("turn") or {}).get("id") or state["turn"]
                cursor = result.get("nextCursor") if isinstance(result, dict) else None
                if not (opts["pages"] and cursor):
                    break
                params = dict(params, cursor=cursor)
        if opts["linger"]:
            end = time.monotonic() + opts["linger"]
            if not state["turn"]:
                out("FAIL", "linger", '"no turn id seen"')
                return 3
            if state["completed"] is None:
                got = wait_for(lambda m: m.get("method") == "turn/completed"
                               and ((m.get("params") or {}).get("turn") or {}).get("id") == state["turn"],
                               "linger")
                if isinstance(got, str):
                    return codes[got]
                state["completed"] = ((got.get("params") or {}).get("turn") or {}).get("status")
            out("TURN-COMPLETED", state["turn"], json.dumps(state["completed"]))
        return 0
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: mkhooks.py -->
```python
"""Print probe hook configuration for one run.

usage: python3 -I mkhooks.py claude|codex RUN_DIR EVENT[,EVENT...] [--gate-exact TEXT]
         [--stop-output JSON] [--stop-block-once REASON] [--statusline] [--net-probe] [--extra JSON]
claude: a settings file for `claude --settings FILE`; --statusline adds the capture wrapper
        (refreshed every 5 s). codex: a project .codex/hooks.json; --net-probe adds a
        UserPromptSubmit hook that reads rate limits into RUN_DIR/hook-read.rpc.txt.
--extra merges a JSON object into the result (for example {"disableAllHooks": true}).
Every hook runs hooklog.py from this script's directory, logging into RUN_DIR.
"""

import json
import os
import shlex
import sys

SHORT = {"SessionEnd": 3, "Interrupt": 3}  # Codex caps these at 3 s; Claude budgets SessionEnd at 1.5 s


def opt(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def main(argv):
    if len(argv) < 4 or argv[1] not in ("claude", "codex") or not os.path.isdir(argv[2]):
        sys.exit("usage: mkhooks.py claude|codex RUN_DIR EVENTS [options]")
    provider, run_dir, events = argv[1], os.path.abspath(argv[2]), argv[3].split(",")
    here = os.path.dirname(os.path.abspath(__file__))
    cmd = ["python3", "-I", os.path.join(here, "hooklog.py"), run_dir, provider]
    for name in ("--gate-exact", "--stop-output", "--stop-block-once"):
        if opt(argv, name) is not None:
            cmd += [name, opt(argv, name)]
    command = " ".join(shlex.quote(c) for c in cmd)
    hooks = {e: [{"hooks": [{"type": "command", "command": command, "timeout": SHORT.get(e, 30)}]}]
             for e in events}
    if "--net-probe" in argv:
        probe = " ".join(shlex.quote(c) for c in ["python3", "-I", os.path.join(here, "rpc.py"), "--deadline", "25",
                                                   "account/rateLimits/read", "{}"])
        out = shlex.quote(os.path.join(run_dir, "hook-read.rpc.txt"))
        hooks.setdefault("UserPromptSubmit", []).append(
            {"hooks": [{"type": "command", "timeout": 40,
                        "command": f"sh -c {shlex.quote(probe + ' > ' + out + ' 2>&1; echo $? > ' + out + '.exit')}"}]})
    doc = {"hooks": hooks}
    if "--statusline" in argv:
        doc["statusLine"] = {"type": "command", "refreshInterval": 5,
                             "command": " ".join(shlex.quote(c) for c in [os.path.join(here, "capture.sh"), run_dir])}
    if opt(argv, "--extra"):
        doc.update(json.loads(opt(argv, "--extra")))
    print(json.dumps(doc, indent=2))


if __name__ == "__main__":
    main(sys.argv)
```

<!-- qmf-file: capture.sh -->
```sh
#!/bin/sh
# R5p F-C1 status-line capture: save this input as RUN_DIR/sl-<ns>.json, then run your own
# status line (RUN_DIR/orig-statusline.txt, kept local) with the same input bytes.
d=${1:?run dir}
f="$d/sl-$(date +%s%N).json"
cat > "$f"
cmd=$(cat "$d/orig-statusline.txt" 2>/dev/null)
[ -n "$cmd" ] && exec sh -c "$cmd" < "$f"
exit 0
```

<!-- qmf-file: handover.py -->
```python
"""Build the allowlisted handover record for one R5p run directory.

usage: python3 -I handover.py RUN_DIR > RUN_DIR/handover.json
Reads only the files the runbook writes there. Emits versions, times, counts, flags, quota
values and digests of ids. Never emits prompt, response or tool text, paths, emails, account
ids, status-line commands or credentials. Send back handover.json and your filled record only.
"""

import glob
import hashlib
import json
import os
import re
import sys

MARK = re.compile(r"QM-[0-9A-F]{8}")


def h(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:12] if value else None


def jsonl(path):
    rows = []
    with open(path, errors="replace") as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def mark_hit(text, mark_sha):
    found = set(MARK.findall(text or ""))
    return any(hashlib.sha256(m.encode()).hexdigest() == mark_sha for m in found) if mark_sha else None


def hooks(rows):
    out = {"events": {}, "sessions": sorted({h(r["session"]) for r in rows if r.get("session")}),
           "turns": len({r["turn"] for r in rows if r.get("turn")}),
           "turn_digests": sorted({h(r["turn"]) for r in rows if r.get("turn")}),
           "stop_turn_digests": sorted({h(r["turn"]) for r in rows if r.get("turn") and r.get("event") == "Stop"}),
           "prompt_ids": len({r["prompt_id"] for r in rows if r.get("prompt_id")}),
           "ticks": [r["t"] for r in rows if r.get("is_tick")],
           "tick_epochs": [r["epoch"] for r in rows if r.get("is_tick")], "tools": {}, "flags": {}}
    cron_ids = set()
    for r in rows:
        key = r.get("event") or "?"
        out["events"][key] = out["events"].get(key, 0) + 1
        if r.get("tool"):
            out["tools"][r["tool"]] = out["tools"].get(r["tool"], 0) + 1
        for flag in ("run_token_in_prompt", "run_token_in_tool_response", "session_in_tool_response",
                     "hook_sees_tool_tmpfile", "tmpdir_same_as_tool", "env_session_matches", "stop_hook_active",
                     "invalid_input"):
            if flag in r:
                out["flags"].setdefault(flag, {"true": 0, "false": 0})["true" if r[flag] else "false"] += 1
        for k in ("source", "reason", "trigger", "permission_mode", "notification_type", "status", "tool_home_write"):
            if r.get(k):
                v = str(r[k]) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,40}", str(r[k])) else "other"
                out.setdefault(k, {}).setdefault(v, 0)
                out[k][v] += 1
        if r.get("error"):
            out.setdefault("errors", []).append(h(r["error"]))
        if r.get("env_mark"):
            out["flags"]["env_mark_seen"] = True
        cron_ids.update(r.get("cron_ids") or [])
        if r.get("session_crons") is not None:
            crons = [{"recurring": c.get("recurring"), "schedule": c.get("schedule"), "is_tick": c.get("is_tick")}
                     for c in r["session_crons"]]
            out["session_crons_last"] = crons
            out["session_crons_max"] = max(out.get("session_crons_max", 0), len(crons))
            out["tick_crons_max"] = max(out.get("tick_crons_max", 0), sum(1 for c in crons if c["is_tick"]))
    out["cron_ids_seen"] = len(cron_ids)
    return out


def rpc(path):
    res = {"results": [], "fails": [], "timings": [], "notify": {}, "server_requests": 0, "items_clientIds": []}
    for line in open(path, errors="replace"):
        kind, _, rest = line.rstrip("\n").partition(" ")
        method, _, payload = rest.partition(" ")
        if kind == "TIMING":
            res["timings"].append([method, payload])
        elif kind == "NOTIFY":
            res["notify"][method] = res["notify"].get(method, 0) + 1
        elif kind == "SERVER-REQUEST":
            res["server_requests"] += 1
        elif kind == "FAIL":
            try:
                err = json.loads(payload)
            except ValueError:
                err = payload
            if isinstance(err, dict):
                err = {"code": err.get("code"), "exited": err.get("exited"), "message_sha": h(err.get("message")),
                       "stderr_lines": len(err.get("stderr") or [])}
            res["fails"].append([method, err if not isinstance(err, str) else err[:20]])
        elif kind in ("RESULT", "TURN-COMPLETED"):
            try:
                data = json.loads(payload)
            except ValueError:
                data = None
            if kind == "TURN-COMPLETED":
                res["results"].append(["TURN-COMPLETED", {"turn": h(method), "status": data}])
            else:
                summary = summarize(method, data)
                res["results"].append([method, summary])
                if method == "thread/items/list" and isinstance(summary, dict):
                    res["items_clientIds"].extend(summary.get("clientIds") or [])
    return res


def window(w):
    return {k: w.get(k) for k in ("usedPercent", "windowDurationMins", "resetsAt")} if isinstance(w, dict) else None


def summarize(method, d):
    if not isinstance(d, dict):
        return d if isinstance(d, (str, int, float, bool)) or d is None else type(d).__name__
    if method == "account/rateLimits/read":
        buckets = d.get("rateLimitsByLimitId") or {"(single)": d.get("rateLimits")}
        return {"ordinaryUsageAllowed": d.get("ordinaryUsageAllowed"), "accountId_present": bool(d.get("accountId")),
                "buckets": {k: {"limitName": b.get("limitName"), "planType": b.get("planType"),
                                "normalModelSlug": b.get("normalModelSlug"),
                                "rateLimitReachedType": b.get("rateLimitReachedType"),
                                "spendControlReached": b.get("spendControlReached"),
                                "primary": window(b.get("primary")), "secondary": window(b.get("secondary"))}
                            for k, b in buckets.items() if isinstance(b, dict)}}
    if method == "account/read":
        acct = d.get("account") or {}
        return {"type": acct.get("type"), "planType": acct.get("planType"), "email_present": bool(acct.get("email")),
                "workspace_present": bool(acct.get("workspaceName")), "userId_present": bool(d.get("userId"))}
    if method in ("thread/loaded/list", "thread/turns/list", "thread/items/list"):
        data = d.get("data") or []
        items = [x.get("item") if isinstance(x, dict) and isinstance(x.get("item"), dict) else x for x in data]
        return {"count": len(data), "nextCursor": bool(d.get("nextCursor")),
                "ids": [h(x if isinstance(x, str) else x.get("id")) for x in items][:50],
                "clientIds": [h(x.get("clientId")) for x in items if isinstance(x, dict) and x.get("clientId")]}
    if method in ("thread/read", "thread/resume"):
        t = d.get("thread") or {}
        return {"id": h(t.get("id")), "status": t.get("status")}
    if method == "turn/start":
        return {"turn": h((d.get("turn") or {}).get("id")), "status": (d.get("turn") or {}).get("status")}
    return {"keys": sorted(d)[:20]}


def row(x):
    scope = x.get("scope") or {}
    out = {k: x.get(k) for k in ("kind", "group", "percent", "resets_at", "severity", "is_active")}
    out["scope"] = [(scope.get(s) or {}).get("display_name") for s in ("model", "surface")]
    return out


def stream(path, mark_sha):
    rows, out = jsonl(path), {"types": {}}
    texts = []
    for r in rows:
        t = r.get("type", "?") + ("/" + r["subtype"] if r.get("subtype") else "")
        out["types"][t] = out["types"].get(t, 0) + 1
        if r.get("type") == "system" and r.get("subtype") == "init":
            out["init"] = {"session": h(r.get("session_id")), "permissionMode": r.get("permissionMode"),
                           "model": r.get("model"), "apiKeySource": r.get("apiKeySource")}
        if r.get("type") == "result":
            out["result"] = {k: r.get(k) for k in ("subtype", "is_error", "num_turns", "total_cost_usd")}
            out["result"]["session"] = h(r.get("session_id"))
            out["result"]["usage"] = {k: v for k, v in (r.get("usage") or {}).items() if isinstance(v, (int, float))}
            out["result"]["permission_denials"] = [d.get("tool_name") for d in r.get("permission_denials") or []
                                                   if isinstance(d, dict)]
            texts.append(str(r.get("result") or ""))
        msg = r.get("message") if isinstance(r.get("message"), dict) else {}
        for c in msg.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "text":
                texts.append(c.get("text") or "")
        report = r.get("usage_report") or msg.get("usage_report")
        if isinstance(report, dict):
            rl = report.get("rate_limits")
            out["usage_report"] = None if rl is None else {
                "limits": None if rl.get("limits") is None else [row(x) for x in rl["limits"]],
                "extra_usage_enabled": (rl.get("extra_usage") or {}).get("is_enabled")}
    joined = "\n".join(texts)
    out["text_flags"] = {"last_known": bool(re.search(r"last-known", joined, re.I)),
                         "rate_limited": bool(re.search(r"rate limited", joined, re.I)),
                         "mark_recalled": mark_hit(joined, mark_sha)}
    return out


def codex_events(path, mark_sha):
    rows, out, texts = jsonl(path), {"types": {}}, []
    for r in rows:
        out["types"][r.get("type", "?")] = out["types"].get(r.get("type", "?"), 0) + 1
        if r.get("type") == "thread.started":
            out["thread"] = h(r.get("thread_id"))
        item = r.get("item") if isinstance(r.get("item"), dict) else {}
        if item.get("type") == "agent_message":
            texts.append(item.get("text") or "")
    out["mark_recalled"] = mark_hit("\n".join(texts), mark_sha)
    return out


def statusline(paths, tick_epochs):
    caps = []
    for p in sorted(paths):
        try:
            d = json.load(open(p))
        except (OSError, ValueError):
            continue
        rl = d.get("rate_limits") or {}
        caps.append({"ns": int(re.sub(r"\D", "", os.path.basename(p)) or 0), "session": h(d.get("session_id")),
                     "prompt_id": h(d.get("prompt_id")), "api_ms": (d.get("cost") or {}).get("total_api_duration_ms"),
                     "windows": {k: {"used": (v or {}).get("used_percentage"), "resets_at": (v or {}).get("resets_at")}
                                 for k, v in rl.items() if isinstance(v, dict)}})
    new_resp = sum(1 for a, b in zip(caps, caps[1:]) if (b["api_ms"] or 0) > (a["api_ms"] or 0))
    pid_change = sum(1 for a, b in zip(caps, caps[1:]) if b["prompt_id"] != a["prompt_id"])
    changed = sum(1 for a, b in zip(caps, caps[1:]) if b["windows"] != a["windows"])
    during = None
    if tick_epochs:
        lo, hi = min(tick_epochs) * 1e9, (max(tick_epochs) + 10) * 1e9
        span = [c for c in caps if lo <= c["ns"] <= hi]
        during = {"captures": len(span),
                  "api_ms_increases": sum(1 for a, b in zip(span, span[1:]) if (b["api_ms"] or 0) > (a["api_ms"] or 0))}
    return {"captures": len(caps), "api_ms_increases": new_resp, "prompt_id_changes": pid_change,
            "window_changes": changed, "first": caps[0] if caps else None, "last": caps[-1] if caps else None,
            "rate_limits_absent": sum(1 for c in caps if not c["windows"]), "during_ticks": during}


def timed(lines, regs, lo, hi):
    """Pattern matches on lines whose leading ISO timestamp falls in [lo, hi]; None if no line is timestamped."""
    import datetime
    stamp = re.compile(r"^\[?(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)")
    seen, counts = 0, [0] * len(regs)
    for t in lines:
        m = stamp.match(t)
        if not m:
            continue
        try:
            when = datetime.datetime.fromisoformat(m.group(1).replace("Z", "+00:00").replace(" ", "T"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.astimezone()
        seen += 1
        if lo <= when.timestamp() <= hi:
            for i, r in enumerate(regs):
                counts[i] += bool(r.search(t))
    return counts if seen else None


def main(run_dir):
    mark_sha = (open(os.path.join(run_dir, "mark.sha256")).read().strip()
                if os.path.exists(os.path.join(run_dir, "mark.sha256")) else None)
    rec = {"run": os.path.basename(run_dir.rstrip("/")), "files": {}}
    for p in sorted(glob.glob(os.path.join(run_dir, "version*.txt"))):
        rec.setdefault("versions", {})[os.path.basename(p)] = open(p, errors="replace").readline().strip()[:80]
    for p in sorted(glob.glob(os.path.join(run_dir, "*.exit"))):
        rec.setdefault("exits", {})[os.path.basename(p)] = open(p).read().strip()[:20]
    for name in ("started.txt", "t0.txt", "t1.txt", "t2.txt"):
        p = os.path.join(run_dir, name)
        if os.path.exists(p):
            rec.setdefault("times", {})[name] = open(p).readline().strip()[:40]
    if os.path.exists(os.path.join(run_dir, "hooks.jsonl")):
        rec["hooks"] = hooks(jsonl(os.path.join(run_dir, "hooks.jsonl")))
    for p in sorted(glob.glob(os.path.join(run_dir, "*.rpc.txt"))):
        rec["files"][os.path.basename(p)] = rpc(p)
    for p in sorted(glob.glob(os.path.join(run_dir, "*.stream.jsonl"))):
        rec["files"][os.path.basename(p)] = stream(p, mark_sha)
    for p in sorted(glob.glob(os.path.join(run_dir, "*.events.jsonl"))):
        rec["files"][os.path.basename(p)] = codex_events(p, mark_sha)
    for p in sorted(glob.glob(os.path.join(run_dir, "*.agents.json"))):
        try:
            data = json.load(open(p))
        except (OSError, ValueError):
            data = None
        items = data if isinstance(data, list) else (data or {}).get("sessions") or []
        rows = [{"session": h(s.get("sessionId")), "kind": s.get("kind"), "state": s.get("state"),
                 "status": s.get("status"), "pid_present": bool(s.get("pid"))} for s in items if isinstance(s, dict)]
        rec["files"][os.path.basename(p)] = {"parsed": data is not None, "sessions": [r["session"] for r in rows],
                                             "rows": rows}
    for p in sorted(glob.glob(os.path.join(run_dir, "*.auth.json"))):
        try:
            d = json.load(open(p))
            rec["files"][os.path.basename(p)] = {"authMethod": d.get("authMethod"),
                                                 "configDirectory": h(d.get("configDirectory")),
                                                 "loginExpiresAt_present": bool(d.get("loginExpiresAt"))}
        except (OSError, ValueError, AttributeError):
            rec["files"][os.path.basename(p)] = {"parsed": False}
    sl = glob.glob(os.path.join(run_dir, "sl-*.json"))
    if sl:
        rec["statusline"] = statusline(sl, (rec.get("hooks") or {}).get("tick_epochs"))
    pats = os.path.join(run_dir, "patterns.txt")
    if os.path.exists(pats):
        regs = [re.compile(x.strip()) for x in open(pats) if x.strip()]
        rec["patterns"] = len(regs)
        ticks = (rec.get("hooks") or {}).get("tick_epochs") or []
        for p in sorted(glob.glob(os.path.join(run_dir, "*.debug.txt")) + glob.glob(os.path.join(run_dir, "*.otel.txt"))
                        + glob.glob(os.path.join(run_dir, "*.stream.jsonl"))):
            text = open(p, errors="replace").read().splitlines()
            key = os.path.basename(p) + (":raw" if p.endswith(".stream.jsonl") else "")
            rec["files"][key] = {"lines": len(text), "matches": [sum(1 for t in text if r.search(t)) for r in regs]}
            if ticks and p.endswith(".debug.txt"):
                rec["files"][key]["during_ticks"] = timed(text, regs, min(ticks), max(ticks) + 10)
    json.dump(rec, sys.stdout, indent=1, sort_keys=True)
    print()


if __name__ == "__main__":
    main(sys.argv[1])
```

<!-- qmf-file: qmcheck.py -->
```python
"""Decisive checks on a handover record: prints PASS or FAIL per assertion, exits 1 on any FAIL.

usage: python3 -I qmcheck.py HANDOVER.json 'PATH OP VALUE' ...
PATH is dot-separated; quote keys that contain dots: files."p1.otel.txt".matches.0
OP is one of == != >= <= > < ~ (contains) !~ (does not contain).
VALUE is JSON (true, 0, "text", []), @PATH (another path) or #sha:TEXT (the 12-hex digest
handover.py uses for ids). A missing path compares as null.
"""

import hashlib
import json
import re
import sys

MISSING = None


def get(doc, path):
    cur = doc
    for part in re.findall(r'"([^"]*)"|([^.]+)', path):
        key = part[0] or part[1]
        if isinstance(cur, list) and key.lstrip("-").isdigit():
            idx = int(key)
            cur = cur[idx] if -len(cur) <= idx < len(cur) else MISSING
        elif isinstance(cur, dict):
            cur = cur.get(key, MISSING)
        else:
            return MISSING
    return cur


def value(doc, text):
    if text.startswith("@"):
        return get(doc, text[1:])
    if text.startswith("#sha:"):
        return hashlib.sha256(text[5:].encode()).hexdigest()[:12]
    return json.loads(text)


def check(doc, expr):
    m = re.match(r"^\s*(.+?)\s*(==|!=|>=|<=|!~|~|>|<)\s*(.+?)\s*$", expr)
    if not m:
        return False, "unparsable"
    left, op, right = get(doc, m.group(1)), m.group(2), value(doc, m.group(3))
    try:
        ok = {"==": lambda: left == right, "!=": lambda: left != right,
              ">=": lambda: left >= right, "<=": lambda: left <= right,
              ">": lambda: left > right, "<": lambda: left < right,
              "~": lambda: right in left, "!~": lambda: right not in left}[op]()
    except TypeError:
        ok = False
    return ok, json.dumps(left)[:120]


def main(argv):
    doc = json.load(open(argv[1]))
    failed = 0
    for expr in argv[2:]:
        ok, seen = check(doc, expr)
        failed += not ok
        print("PASS" if ok else "FAIL", expr, "| seen:", seen)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmid.py -->
```python
"""Print the last session or turn id that hooklog.py recorded in RUN_DIR; exit 1 if there is none.

usage: python3 -I qmid.py RUN_DIR [session|turn] [EVENT]
Use it instead of copying ids by hand:  S=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") || echo "FAIL no id"
"""

import json
import os
import sys


def main(argv):
    run_dir = argv[1]
    field = argv[2] if len(argv) > 2 else "session"
    event = argv[3] if len(argv) > 3 else None
    path = os.path.join(run_dir, "hooks.jsonl")
    ids = []
    if os.path.exists(path):
        for line in open(path):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get(field) and (event is None or rec.get("event") == event):
                ids.append(rec[field])
    if not ids:
        sys.stderr.write(f"FAIL no {field} id recorded in {path}\n")
        return 1
    print(ids[-1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```


## Appendix B. Design walkthroughs

Three cases traced through the revised text. For each one I checked that the state machine (§9.2), the hook behaviour (§11.5–11.6) and the expected test result (§14.3) agree. Times are local, in the zone of the record.

### B.1 Useful work at 89 %

**Setup.**
- Task T is open on Codex TUI. It also holds on Claude interactive; the differences are noted.
- Readings, 40 s old: five-hour 89 (Codex `usedPercent` int32, so [88.5, 90)) and weekly 70.
- Nothing in flight: D = [0, 0], F = 0.
- Next action: "run `tests/test_x.py::test_y`", class focused test, with declared bounds of [0, 0.5] five-hour points and [0, 0.05] weekly points.

| # | What happens | Where it is specified |
|---|---|---|
| 1 | The measured band is **drain**: five-hour 89 is in [80, 90), weekly 70 is reduced. Launches are denied by `PreToolUse` on `spawn_agent` (Claude: `Agent\|Task`). Interactive Claude is told once to create the task's tick. | §7.1; §11.5–11.6; S3 |
| 2 | `qm decide --step "run test_y"`:<br>• five-hour P = [88.5, 90 + 0.5] = [88.5, 90.5]: it does not fit (90.5 ≥ 90) and does not cross (88.5 < 90);<br>• weekly P = [69.5, 71.05]: it fits.<br>No smaller step, and no crossing, so rule 5: **`admit-bounded`**. With exact fixture precision, 89.0 + 0.5 = 89.5 < 90 gives rule 2, `admit`. | §7.4 rules 2 and 5; worked check "A9, 89 % + 0.5" |
| 3 | The agent runs the test. `PreToolUse` allows it: a parent step in drain, not fenced. The synchronous `PostToolUse` records a progress event with the exit status. No wake exists; the task stays `open`. | §7.6; §11.5 |
| 4 | The agent tries to end the turn with "Tests pass; pausing for quota." `Stop` finds no accepted yield in this turn. §7.4 would admit the next action, "implement z", [0, 0.5] by bound. The test just run now counts as unobserved spend, D = [0, 0.5] (§7.3), so the projection is [88.5, 91] at integer precision and [89, 90] at exact precision. Neither fits nor crosses, so both give rule 5, `admit-bounded`. Rule 1b does not apply: 88.5 + 0 + 0 < 90. So it **nudges once**: "[qm-nudge T <nonce>] Authorized work remains and quota allows a bounded step: implement z ([0, 0.5] by bound)." This holds whatever came earlier in the turn. If the next turn makes no progress either, it may end, recorded as `stopped_without_progress`. | §7.6 stop rules 2–3 |
| 5 | A refresh then reads 90: the measured band is suspend.<br>• Codex: the next `PreToolUse` denies with the reason, the hooks perform the pause (checkpoint N, W `armed`, helper spawned, `waiting`), and `Stop` returns `continue: false`.<br>• Claude: the synchronous `PostToolUse` returns `continue: false`, and the task's tick becomes owner.<br>No model turn is spent on pausing. | §7.6 "Pausing without an extra model turn"; §9.2 rows 1–3 |
| 6 | The 89 % + 2 variant: the next step is indivisible, [2, 2], with a grounded bound. P_lo = 88.5 + 2 = 90.5 ≥ 90, so it crosses; there is no smaller step; the reading is fresh, live and in scope. Rule 4 gives **`early-pause`**, recording the window, reading, D, F, step and basis. The hooks pause. W's blocker is `projection`, rechecked on pokes and every 10 min. | §7.4 rule 4; §7.5; §9.1 |

**Agreement check.**
- **State machine.** No wake in steps 1–4. Then `—` → `armed` → `waiting` (§9.2).
- **Hooks.** `PreToolUse` gating, `Stop` nudging once, and the hook-side pause (§11.5–11.6).
- **Tests.** E2E-A9-C/X:
  - at 89 % + 0.5, a test command is executed and recorded, and a status message alone does not end the task;
  - at 89 % + 2, a recorded early pause passes.
  
  UT-ADMIT covers both precisions. E2E-HARD covers the pause without an extra turn. **Consistent.**

### B.2 A five-hour reset while the weekly window still blocks

**Setup.**
- Claude interactive, attached.
- T paused at 14:10 in the suspend band: five-hour 95 %, weekly 91 %. Both blockers are `threshold`.
- The owner is T's tick `[qm-tick T]`, bound since drain entry; the standby helper is alive.
- Resets: five-hour at 15:00, weekly on Monday at 09:00.
- W is `waiting`, with `next_check_at` 15:02.

| # | What happens | Where it is specified |
|---|---|---|
| 1 | Ticks at 14:20, 14:30 and so on reach marker gate A, the sh entry point that fails closed for our markers only. W is waiting and the time is before `next_check_at`, so the tick is blocked without a probe. The reason reads: "quota wait: five-hour 95 %, weekly 91 % (14:10); next check 15:02 PST". There is no model request (F-C3). | §9.2 schedule; §11.6 entry A |
| 2 | The tick at 15:05 (jitter) runs the isolated probe. It is fresh, in the right account, with rows `session` 0 % (resets 20:00) and `weekly_all` 91 % (Monday 09:00). These feed the same canonical keys, `claude:5h` and `claude:7d`, that the status line fed when the blockers were recorded (§6.1, F-C2).<br>• The **five-hour blocker clears**: fresh, live, in scope, and the smallest step fits.<br>• The **weekly blocker does not**: 91 ≥ 90.<br>W goes `checking` → `waiting`, next check Monday 09:02. The tick is blocked: "five-hour cleared 15:05; weekly 91 % blocks until Mon 09:00 PST". | §9.1 rows `threshold` and `exhausted (Claude)`; §9.2 |
| 3 | **Missing-data variants**, each staying `waiting`:<br>• the probe is `cached` ("Showing last-known usage"): insufficient, backoff 300 s;<br>• `weekly_all` is absent from a fresh report: absence is not clearance;<br>• the probe is throttled until 15:20: next check 15:20;<br>• the probe's account digest differs: the result is not used, and the wake holds `account-changed` (§9.6 check 5). | §6.3 classes; §6.4; §9.1 |
| 4 | **Native-wait variant.** T had instead hit the five-hour limit at 14:10. `StopFailure` `rate_limit` made the native wait the owner of record; R5p had recorded weekly 91 % as a blocker.<br>• At 15:00, `quota_auto_resume_fired` arrives, then Claude's continuation prompt. That order is an Assumption (§9.8), recorded in Stage L when it happens.<br>• Gate A treats it as the native continuation (within 120 s of the notification) and applies §9.1. The probe shows weekly 91 %, so it **blocks**, which ends the native wait (C10).<br>• Recorded handoff: native → T's tick. W is `waiting` until Monday 09:02. Status says the native continuation was blocked by the weekly window.<br>• If F-C2 is not qualified, U-3 applies: blocked, `held(manual-only)`. | §9.8; U-3 |
| 5 | **Codex counterpart.** At 15:02, the read shows primary 0 %, secondary 91 % and `ordinaryUsageAllowed: null`. The five-hour threshold clears; the `exhausted` blocker does not (null means unavailable); the weekly threshold does not. W stays waiting. Later, `true` with secondary below 90 clears them. | §9.1 `exhausted (Codex)`; UT-BLOCKER |
| 6 | **Monday 09:05.** The tick's probe is fresh: weekly 2 %, five-hour 0 %. All blockers clear. Revalidation passes: account, billing, model, worktree, permissions, selection, children, and the writer, which is the same interactive process idle with the tick in it. Admission compare-and-set: `delivering`. The restore context is injected. `qm restore --dispatch D` (stage 4), then the next action (stage 5): **`delivered`**. | §9.4 rule 1; §9.5; §9.6 |

**Agreement check.**
- **State machine.** `waiting` → `checking` → `waiting` at 15:05, then `checking` → `dispatching` (the gate's own admission, attached) → `delivering` → `delivered`.
- **Hooks.** Every tick goes through gate A, which fails closed for our markers only. The probe never runs before `next_check_at`, and runs at most every 120 s.
- **Tests.** UT-BLOCKER covers the five-hour reset with the weekly reading missing, then cached, then fresh and clear; `false` → `null` → `true`; native, cron and helper owners alike. E2E-A4-C/X expects "none starts a turn; a fresh reading clearing both makes the wake eligible". **Consistent.**

### B.3 A human takes control during dispatch

**Setup.**
- Claude, detached. Session S was closed after a proactive pause.
- The standby helper took ownership by handoff once the writer was gone.
- On Monday at 09:02, all blockers clear and revalidation passes.

**Path A: you act before admission.**

| # | What happens | Where it is specified |
|---|---|---|
| 1 | 09:02:10. The helper, under the lease lock, finds no live writer, no turn and no claim. It writes the claim {D, wake generation 7, task generation 3}, sets W `checking` → `dispatching` with `attempted_at`, and spawns `setsid claude -p --resume S …` with `QM_DISPATCH_ID=D`. The prompt file carries `[qm-wake W dispatch D]`. | §9.4; §9.5 stage 1; §9.7 |
| 2 | 09:02:11. You run `claude --resume S`. Its `SessionStart` registers writer 2 (interactive). Rule 0: a writer that is not D's opened the session before admission, so the claim is revoked and W returns to `waiting(writer)`. The context says: "an automatic continuation of T was about to start; it now waits while this session is open; type to take over." | §9.4 rule 0; §9.2 |
| 3 | 09:02:12. D's process reaches gate A. It writes `gate_entered(D)`; the compare-and-set fails (claim revoked; another live writer is registered), so the prompt is blocked. The `-p` run ends without a model request; its blocked prompt may appear in the transcript (C6). | §9.4 rule 1; §9.7 "Gate entry" |
| 4 | 09:02:14. You type a prompt. Entry B, in your process, finds W `waiting(writer)` and no live claim. Rule 2: W becomes `superseded(operator prompt)` and the task generation 4. D's process has already gone, so nothing is waited for, and your prompt is admitted; `turn` is writer 2. | §9.4 rule 2; §10.3 |
| 5 | If instead you only look and exit, W stays `waiting`. It continues detached later with a new dispatch D′. That is allowed because D was blocked by our gate with evidence that no model turn ran: its `-p` stream shows `num_turns` 0 and no assistant message (§9.2, §9.7). Status: "waited while you had the session open; continuing after exit". | §9.4 rule 0; §9.7 |

**Path B: admission comes first.**

| # | What happens | Where it is specified |
|---|---|---|
| 1 | As in Path A step 1, but D's gate runs at 09:02:11, before you open the session. The compare-and-set succeeds (no other writer is registered): W is `delivering` and `turn` belongs to D's writer. Stage 3 comes at the first tool call, stage 4 at `qm restore --dispatch D`. At 09:02:15 you run `claude --resume S`. Its `SessionStart` registers writer 2 **as stale**, because it opened while the continuation runs (rule 3). | §9.4 rules 1 and 3; §9.5 |
| 2 | 09:02:20. You type in your interactive process. Entry B finds `turn` held by D's live writer. Rule 3: a takeover is recorded (owner = operator, task generation 4). Your prompt is blocked: "an automatic continuation is stopping; reopen this session after it exits" (U-1). | §9.4 rule 3; U-1 |
| 3 | D's next `PreToolUse` is denied ("operator takeover") with `continue: false`, which stops Claude; a tool already running gets `continue: false` from its `PostToolUse`. The `-p` run ends; the helper adds SIGINT after 10 s if needed. W becomes **`taken-over`**, with the stages reached so far recorded. | §9.4 rule 3; §9.2 |
| 4 | You reopen S (`/resume` or a restart). `SessionStart` shows "taken over at 09:02:20; the continuation restored and took 0 steps". Your prompts are admitted. D is terminal and is never replayed. | §9.7; §10.3 |

**Codex variant, attached on the daemon.** The helper's `turn/start` runs in the daemon, and the TUI is a client of that same daemon. There is one writer process, so rule 4 applies. Pressing Esc fires `Interrupt`, or typing fires `UserPromptSubmit`; either records the takeover. The helper sees the turn `interrupted`, and W becomes `taken-over`. Nothing is blocked.

**If you opened the session before the claim** (09:01): the lease shows a live writer. Check 12 keeps W `waiting` and no claim is written. A prompt of yours then supersedes W.

**Agreement check.**
- **State machine.** `dispatching` → `waiting(writer)` when your writer opens before admission, then → `superseded` if you type; `delivering` → `taken-over` after admission.
- **The point where cancellation stops winning** is the admission compare-and-set.
- **Hooks.** Entry B in your process; gate A in D's process; `PreToolUse` and `PostToolUse` fencing.
- **Tests.** UT-LEASE runs every interleaving of rules 0–6, E2E-RACE-C/X covers your prompt before and after admission, and E2E-HUMAN-C/X covers the attached variant. They expect at most one accepted continuation, never a replay, and your input in charge in the end. **Consistent.**
