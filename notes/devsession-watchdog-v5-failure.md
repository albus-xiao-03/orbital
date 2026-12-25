# Development-session continuation watchdog, version 5: failure note for 2026-12-21 (QA not passed: a re-armed run never takes up an interruption that `check` says it retries, and the suite does not test `begin_run` where it runs)

A separate session (Claude Code background job `654de704`) wrote this note on 2026-12-21, from about 16:30Z. It was written at the user's request and before any fix. The same session wrote versions 2 to 5 of the watchdog, the notes on versions 1 to 4, and the memory that tells the development session how to use the watchdog (§3.10).

- **Why a note.** The user's rule of 2026-12-09: "Before conducting any fix to the current watchdog implementation, leave a note about the current implementation's failure, so that the future development will not reach this mistake again."
  - The rule requires a comprehensive, self-contained note giving at least the watchdog's objective, its current implementation, the evidence of the failure and its causes.
  - At 16:24:48Z the user chose to fix the findings below in a version 6 ("option A"), then repeat the QA, then pack the watchdog for other Claude agents. This note comes first.
- **What failed.** Version 5 has never run. The watchdog has been stopped since 2026-12-21 06:53:40Z on the user's order, and version 5 was installed unarmed at 07:29:35Z.
  - What failed is the QA the user asked for at 15:41:15Z: "Conduct a comprehensive QA for the latest watchdog version. If passed, pack it with necessary information and instructions for exporting to other Claude agents."
  - The QA ran from 15:45:44Z to about 16:24Z. Its verdict was NOT PASSED, so nothing was packed.
- **Where it lives.** The user decided on 2026-12-09 that a watchdog failure note is not a temporary file. Like the first four notes, this one is tracked in the original repository (`/home/albusxiao/orbital`, branch `dev/advance`) under `notes/`, not in the development clone.
- **The earlier notes.** This note is self-contained: it repeats what it needs from them.

  | Note | Commit | Records |
  |---|---|---|
  | `notes/devsession-watchdog-failure.md` | `ae28f74` | version 1, 2026-12-09 |
  | `notes/devsession-watchdog-v2-failure.md` | `6e260d6` | version 2, 2026-12-11 |
  | `notes/devsession-watchdog-v3-failure.md` | `57b5583` | version 3, 2026-12-13 and 2026-12-14 |
  | `notes/devsession-watchdog-v4-failure.md` | `48a60c8` | version 4, 2026-12-20; version 5 was written to fix it |

- **Who may know what.** For the first failure, the user directed that the development session learn only through memories the user requests. This step writes no memory, and what the session learns of this note is the user's decision.
- **What else changed.**
  - The QA wrote only temporary files, under `/home/agent/orbital-clone/.tmp/devsession/watchdog/v5-qa/`, plus the scenario directories of its test runs in `watchdog/tests/runs/`. They are kept.
  - The watchdog's code, tests, ledger, heartbeat, lock and stop requests are unchanged. Snapshots at 15:54:42Z and 16:22:25Z are equal, and the file hashes match §3.
  - The checkpoint, the development session and the memories are unchanged.

Conventions in this note:
- All times are UTC. Each time carries its date unless its paragraph or table names the day.
- "The session" means the development session `a88edf4a-48bd-428d-b2b3-3f1cb5195051`.
- "The watchdog" or "version 5" means `/home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py` with `VERSION = "5"` (sha256 `a5b0cfd604a1fc10eb9375486071ab03ca4054b11cec3c9b37cfb1fa4bba3144`), an untracked temporary harness in the development clone. Versions 1–4 are kept read-only in `watchdog/v1/` to `watchdog/v4/`.
- `watchdog.py:N` means a line of version 5. `test_watchdog.py:N` means a line of its suite in `watchdog/tests/` (sha256 `83cf59f3…600f`; `fake_claude.py` `5c90343d…3a0f`).
- **F1–F12** are the QA's findings (§4, §6). **m01–m37** are its mutants (§4.4). `v5-qa/` means the QA's directory above.
- A **run** is one `watchdog.py run` process, from its `start` record to its `exit` record.
- Statements marked *(inference)* were not verified directly.

Contents: §0 summary · §1 context · §2 objective · §3 implementation · §4 evidence · §5 causes · §6 latent defects found on the way · §7 environment facts established · §8 what a fix must address · §9 state at the time of writing · §10 how to re-check · §11 constraints on any fix.

---

## 0. Summary

**What failed.** Version 5 did not pass a comprehensive QA. Two findings failed it, and a third blocked the requested packing.

1. **F1, a defect in version 5's new code**, reproduced on the installed file. It is a silent stall, the very failure the watchdog exists to prevent.
   - When the session dies mid-turn, the watchdog gives the interruption one resume. If that resume is not seen in the transcript, the run ends with `terminal:resume-attempts-exhausted`.
   - `check` then ends its line with "Re-arming retries: a new run tries the event again with fresh attempts".
   - A re-armed run never retries an interruption. It reports `ARMED … no open event` (exit 0), while the session stays gone.
   - F1b, part of F1: a run ended by `reset-time-unknown` gets the same "fresh attempts" hint, although no attempts are involved. Its new run ends again at its first step unless a reset time can now be found.
2. **Test gaps, found by mutation testing (32 of 37 mutants killed).**
   - Deleting the call to `begin_run` from `run()` (m12), or from `plan` (m13), still passes all 152 cases. `begin_run` is the centre of version 5's fix: each run starts the refusal streak and the attempts of open events again.
   - The suite's `Scenario.rearm` calls `begin_run` itself (`test_watchdog.py:430-438`), so no test checks that the real `run()` or `plan` does.
   - Two minor gaps also survived: m22 (`check` takes the lifetime left from another run's heartbeat) and m28 (`arm` no longer refuses a FAILED checkpoint).
   - m15 does not change when a run ends.
3. **Not portable, which blocks the requested pack.** Version 5 hard-codes this deployment, so it cannot be handed to another agent:
   - the session's ids, transcript path and launch directory;
   - the user's home paths, and this sandbox's `PATH`;
   - an ORBITAL-specific resume prompt and marker.
   - Its configuration loader also accepts unknown keys silently and validates nothing.

**What passed.**
- Integrity, and static analysis no worse than version 4.
- The suite: 152 of 152 cases, five times (Python 3.14 three times, 3.11 and 3.12).
- An end-to-end check with real processes, a real-clock fake CLI and no model call: 20 of 20.
- `check`, `status` and `plan` on the real files, which wrote nothing.
- The Claude Code 2.1.339 CLI facts version 5 relies on.
- Traceability: the version 4 note's requirements R1, R3–R5 and R7–R10 are met. R2 (re-arming gives a run that can resume) and R6 (`check` says whether re-arming helps) are met only in part, because of F1.

**Other findings.** All were verified; none failed the QA on its own (§6).
- A rate hold also holds the ending of idle commands (F2).
- A re-armed run inherits the previous run's wait clocks (F3).
- The `signal` hint invites re-arming even after a deliberate kill (F4).
- Configuration values can crash the run or flood the ledger (F6, F11).
- `check` ignores repeated step errors (F8).
- Four display issues (F5, F9, F10, F12) and one busy loop after SIGTERM (F7, inherited).

**Primary causes** (§5):
- The re-arm hints were written per terminal reason, not per event kind.
- Version 5's re-arm design (`begin_run` plus adoption) covers events that are still `open`, and API errors that adoption re-opens. An interruption has neither path.
- The tests could not see either: the hint test passes no events, and the harness calls `begin_run` on the runs' behalf.

**Likelihood and reach.**
- The real ledger (425 records, 2026-12-08 to 2026-12-21) holds no interruption event and no unverified resume; all 24 launches were verified. F1 has never happened here.
- It needs two rare things together.
- It would mislead anyone who re-arms while the session is gone: the user, another session, or agents given the exported watchdog.

**What happens next** (the user's choice, 16:24:48Z): fix in a version 6, repeat the QA in full, and pack only if it passes (§8).

---

## 1. Context

### 1.1 Identifiers and paths

| Item | Value |
| --- | --- |
| Development session | `a88edf4a-48bd-428d-b2b3-3f1cb5195051`, short `a88edf4a`: a Claude Code background job, created 2026-12-08T02:30:18Z |
| Saved launch options (job `respawnFlags`) | `--agent claude --effort max --permission-mode bypassPermissions` |
| Launch cwd | `/home/albusxiao/orbital`: the original checkout (this note's repository) |
| Workspace | `/home/agent/orbital-clone`: the local-only clone on branch `dev/advance`, where all development happens |
| Temporary files | the clone's `.tmp/` is a bind mount of the original's `.tmp/`, on `/dev/vdf` (since 2026-12-12); 92% full, 4.2 GB free at 16:22Z |
| Checkpoint | `/home/agent/orbital-clone/.tmp/devsession/CHECKPOINT.md`, with a `state:` line |
| Watchdog directory | `/home/agent/orbital-clone/.tmp/devsession/watchdog/`: `watchdog.py`, `ledger.jsonl` (425 records), `watchdog.out`, `heartbeat`, `watchdog.lock`, `stop-requests/`, `tests/`, `v1/` to `v4/`, `v4-build/`, `v5-build/`, `v5-qa/` |
| Transcript | `/home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl` |
| Job state | `/home/agent/.claude/jobs/a88edf4a/state.json` |
| Daemon log | `/home/agent/.claude/daemon.log` |
| Claude Code | 2.1.339, launcher `/home/agent/.local/bin/claude` |
| QA files | `/home/agent/orbital-clone/.tmp/devsession/watchdog/v5-qa/` (§10) |

### 1.2 How the session runs, and how the watchdog continues it

- **Hosting.**
  - A daemon hosts each background session. It retires a session that has waited at its prompt for about an hour (18 of 20 idle stops measured took 60–67 min).
  - A session refused by its five-hour limit waits at its prompt, so it is usually retired before its reset.
- **CLI commands.**
  - `claude stop <short>` ends a running session.
  - `claude --bg --resume <full-id> <prompt>` continues a stopped or retired session under the same id, with its saved options. On a running session it starts a copy, which is why the watchdog stops a running session first. The 2.1.339 help says so (§7.1).
  - `claude agents --json --all` lists sessions with their pid, `status` (idle, busy) and `state` (working, blocked, …).
- **A refused request.** The transcript gets an `assistant` row with `isApiErrorMessage: true` and `error: "rate_limit"`, with the text `You've hit your 5-hour limit · resets <h[:mm]>am|pm (UTC)`. The turn ends.
- **An interruption.** The session's process ends mid-turn, with no API error. For example, it crashes, or the sandbox stops under it. The transcript's last row is then a turn row, such as a tool result, with no turn end. No daemon line explains the stop (no retire, no `claude stop`, no normal end), and the job state still says `working`.
- **What starts a turn:**
  - a task notification (a background command or sub-agent finishing, a Monitor event);
  - the user typing;
  - the watchdog's resume prompt. That prompt begins `[orbital-watchdog resume <nonce>]` and tells the session to reconcile with the checkpoint and to run the watchdog's `check`.

### 1.3 History of the watchdog

| When | What |
| --- | --- |
| 2026-12-08 | Version 1 armed. Failed 2026-12-09: its busy rule ended it before it acted (first note) |
| 2026-12-10 | Version 2. Failed 2026-12-11: it waited without limit on an open-ended background command (second note) |
| 2026-12-12 | Version 3. Failed 2026-12-13 and 2026-12-14: it took in-flight counts that outlive their tasks as live work, so resumes came an hour late (third note) |
| 2026-12-16 | Version 4 armed. Failed 2026-12-20, twice: its resume budget (24) counted every launch in the ledger since 2026-12-08, across runs, so each run ended at its first attempt (fourth note) |
| 2026-12-21 06:53:40Z | Run 9 (version 4) stopped by `654de704` on the user's order: "so that its issue can be fixed; do not re-arm until the user says so" |
| 2026-12-21 07:08:17Z | Fourth note committed (`48a60c8`) |
| 2026-12-21 07:29:35Z | Version 5 installed, unarmed. Version 4 is kept in `v4/`. Version 5's suite: 152 cases, all passing. 25 of them fail on version 4 |
| 2026-12-21 07:46:50Z, 07:47:12Z | The session refused by its five-hour limit (reset 11:40Z). Nothing resumed it, since no watchdog was armed |
| 2026-12-21 about 15:17Z | The sandbox restarted. The `.tmp` bind mount was restored at 15:25:16Z |
| 2026-12-21 15:20:30Z–15:32Z | At the user's request ("DO NOT rearm the watchdog, DO NOT resume the development session"), `654de704` updated the memories for version 5 |
| 2026-12-21 15:41:15Z | The user asks for the QA, and for a pack if it passes |
| 2026-12-21 15:45:44Z–about 16:24Z | The QA of version 5 (§4). Verdict: NOT PASSED; nothing packed |
| 2026-12-21 16:24:48Z | The user chose option A: a version 6, the QA again, then the pack |

---

## 2. Objective of the watchdog

**The user's requirements.** The user's start call for the session ("Stage 2 — Automatic Session Continuation") requires the following.

- **Step 5:** identify the actual reset time of the current five-hour limit.
- **Step 6:** establish an automatic continuation mechanism that resumes the **same** Claude Code session after the five-hour limit resets. Use a native mechanism if it is reliable; otherwise use an independent shell watchdog subprocess. The mechanism must:
  - explicitly identify the current session and preserve its identity across resumptions;
  - preserve the existing development workspace, environment and session configuration;
  - use the actual quota reset time rather than an assumed fixed interval;
  - **remain operational during quota exhaustion** and, where applicable, termination of the Claude Code process;
  - prevent concurrent development instances and duplicate resumptions;
  - distinguish five-hour quota exhaustion from authentication failures, network failures, other usage limits, permission failures and **unexpected interruptions**;
  - operate entirely within the authorized development environment, without circumventing security or permission constraints;
  - terminate on successful delivery or on an unrecoverable failure.
- **Step 7:** verify operational readiness with a controlled test, without exhausting the quota. "Do not claim that automatic continuation is operational unless the relevant behavior has been verified."
- **Stage 3:**
  - on reaching the limit, let the mechanism resume the same session after the actual reset;
  - on resumption, reconcile the workspace with the checkpoint, identify the latest actual reset time, and rearm or verify the mechanism;
  - "If an interruption cannot be safely or reliably recovered from, stop and report back rather than entering an uncontrolled restart loop."
- **Stage 4:** terminate the mechanism at delivery.
- **General:** work continuously across five-hour cycles, and never circumvent usage limits.

**What version 5 was meant to add** (the fourth note's §8):
- **R1.** A limit on resumes bounds a runaway, not a deployment.
- **R2.** Re-arming gives a run that can resume; `arm` refuses, saying why, if a limit holds.
- **R3.** Keep the loop protections, and decide which limits end the run and which delay a resume.
- **R4.** Look before giving up.
- **R5.** Settle the lifetime and the other terminal reasons.
- **R6.** Make the limits visible: `check`'s exit-1 line says whether re-arming can help.
- **R7.** Tests (a)–(g).
- **R8.** Keep what version 4 fixed.
- **R9.** The session side, only through memories the user requests.
- **R10.** Re-verify the environment facts.

**What the user asked of this QA.**
- A comprehensive QA of the latest version.
- If it passes, a pack "with necessary information and instructions for exporting to other Claude agents".
- The export makes portability, and hints that other agents can follow safely, part of the objective from now on.

---

## 3. Current implementation (version 5, unchanged since 2026-12-21 07:29:35Z)

### 3.1 Process model

- **Code.** One file, standard library only, Python 3.11 or later (`datetime.UTC`). The shebang is `#!/usr/bin/python3 -I`. Subcommands: `arm`, `run`, `check`, `status`, `plan`, `request-stop`, `classify`, `probe-reset`.
  - `probe-reset` is the only one that can make a model call. It refuses a second run.
- **`arm`** (`watchdog.py:2350-2385`):
  - It refuses while the checkpoint says DELIVERED or FAILED (`:2359`).
  - It appends an `armed` record with a horizon (`arm_horizon`, `:2135`).
  - It starts `watchdog.py [--config F] run` detached, in its own session, with `clean_env()`, and its output going to `watchdog.out`.
  - It waits until the run's `start` record appears and the lock is held.
- **`run`** (`:1491-1515`), in order:
  1. it takes the flock `watchdog.lock`;
  2. it appends `start` with the resume rate;
  3. it calls `begin_run()` and `beat(first=True)`;
  4. it loops on `step()` every `poll_seconds` (30), catching each step's exception as a `step-error` record;
  5. on leaving the loop, it appends `exit` with the reason (and the stop request's author and reason).
- **The ledger** (`ledger.jsonl`) is append-only and shared by every run since 2026-12-08. Each run replays it at start: the events, the launch times, the refusal streak.
- **`heartbeat`** is JSON: pid, version, start, `quiet_since`, `lifetime_ends`. It is written at start and rewritten when the session's activity moves the lifetime. Otherwise it is touched on every step.

### 3.2 Events

- **API errors** (`register_errors`, from the transcript):
  - **five-hour limit:** wait for the actual reset, plus `native_grace_seconds` (300). The reset comes from the refusal text, the one-time probe, Claude Code's usage cache, or the session's own terminal output. Then resume, unless a model turn has run since the reset.
  - **network or server failure:** bounded resumes with backoff (120, 600, 1200 s).
  - **auth, permission, other usage limit, unknown:** terminal.
- **Adoption** (`adopt_pending`, `:1681-1697`, once per run): the session's latest API error, when no model turn has run since it and it is a five-hour or transient error, is opened as a fresh event. This holds even when the error lies before the horizon.
  - Adoption is how a re-armed run takes up a refusal whose event an earlier run ended (`terminal`). `open_error` replaces that event with a new one, with 0 attempts.
- **Interruptions** (`check_interruption`, `:2085-2115`, run only while no event is open and the checkpoint says RUNNING). All of these must hold:
  - the transcript's last turn row has no turn end (`mid_turn`);
  - its last activity is 15 min to 24 h old (`interrupt_quiet_seconds`, `interrupt_max_age_hours`);
  - no daemon line explains a stop since then;
  - fewer than 2 interruption resumes in the last 24 h (`max_interrupt_resumes_per_day`);
  - the agents listing (at most every 5 min) shows no live process;
  - the state is `working`.

  The event's key is `interrupt:<key of the last transcript message>`. **If that key is already among the events, nothing happens** (`:2092-2094`).

### 3.3 `attempt_resume` (`:1945-2069`), in order

1. **Attempts.** `limit = 1` for an interruption, else `max_attempts_per_event` (3). With `ev.attempts >= limit`, the result is **terminal `resume-attempts-exhausted`** (`:1946-1948`).
2. **Backoff:** wait until `ev.next_try_at`.
3. **Interval:** at least `min_resume_interval_seconds` (600) since the last launch.
4. **Rate:** at most `max_resumes_per_window` (24) launches in any `resume_window_hours` (24), counted over the whole ledger.
   - Beyond it, `hold()` sets `next_try_at` to the moment a launch leaves the window and records a wait (`RATE_MARK`). That is a hold, never an end.
   - This check comes **before** step 5 (`:1957-1960`).
5. **The agents listing.** Two live instances are terminal.
6. **A running session** is observed and judged (`decide`, the version 4 rules):
   - wait for a turn in progress, active commands, working sub-agents (up to a bound) or writing commands (up to a bound);
   - end idle commands: SIGTERM, then SIGKILL, to their process subtrees;
   - or proceed.
7. **Stop** the session and wait until it is gone.
8. **Launch.**
   - Before launching, it appends a `resume-launch` record (nonce, prompt, timing).
   - Then it runs `claude --bg --resume <id> <prompt>`.
   - A copy reported by the CLI is stopped, and the run ends (terminal).
9. **Verify:** wait up to `resume_verify_seconds` (300) for the nonce's marker in the transcript.
   - Seen: `resume-ok`, and the event is resolved.
   - Not seen: `resume-unverified`, and the backoff applies.

`terminal(reason, ev)` (`:1725-1732`) sets the event's status to `terminal`, snapshots it, and appends a `terminal` record with `event`, `kind` and `text`.

### 3.4 Limits and the start of a run

- **Limits that only delay:**
  - backoff;
  - the interval;
  - the rate (a hold, flagged by `check` with exit 2);
  - interruption resumes per day (more are not taken up).
- **Limits that end the run:**
  - attempts per event;
  - `max_refusals_after_resume` (3) five-hour refusals in a row, each within 15 min of a resume, recorded as `unknown_api_error`;
  - a copy;
  - two instances;
  - a five-hour refusal without a reset time (`reset-time-unknown`);
  - the error kinds that need the user.
- **`begin_run`** (`:1216-1224`): "A new run: the refusal streak and the attempts of events left open by an earlier run start again." It touches only `status == "open"` events.
- **Lifetime** (`:1538-1560`). The run ends with terminal `lifetime-exceeded` only while no event is open, and only once the session has written nothing and the watchdog has launched nothing for `max_lifetime_hours` (168). A `limit-near` record comes `lifetime_near_hours` (24) before.

### 3.5 Terminal stops and the re-arm hints

- **What `check` prints.** For a stopped watchdog (`verdict`, `:2256`), it prints "NOT ARMED: <why>. Nothing restarts it: arm it again deliberately (`watchdog.py arm --by <who>`) after reading why it stopped." Then comes `rearm_hint(...)` (`:2190-2232`), chosen by the last `exit` reason only:

| Exit reason | Hint |
|---|---|
| none (gone without exit) | "Re-arming helps: a new run takes up a refusal that still waits for its reset" |
| `stop-requested` | "Re-arm only when the one who asked for the stop agrees" |
| `signal` | "Re-arming helps: the run was signalled, not ended by a limit" |
| `checkpoint-*` | "Re-arming does not help while the checkpoint says …: `arm` refuses" |
| `resume-budget-exhausted` (v4) | "Re-arming helps: version 5 has no resume total, …" |
| `lifetime-exceeded` | "Re-arming helps: a new run starts its lifetime again" |
| **`resume-attempts-exhausted`, `reset-time-unknown`** | **"Re-arming retries: a new run tries the event again with fresh attempts; read the ledger's resume and stop records first"** |
| `unknown_api_error` | from repeated refusals: "Re-arming retries: … stops again after 3 in a row"; otherwise "Re-arming alone does not help: …" |
| auth, permission, other limit, duplicates, copy | "Re-arming alone does not help: …" |

- **The kind is never consulted.** The hint uses only the reason, never the event's kind, although the `terminal` record carries it.
- **`check` reads only cheap sources.** By design it reads the ledger, the heartbeat and `/proc`: no transcript and no CLI call (`cmd_check`'s docstring). So it cannot tell whether a new run would find anything to do.

### 3.6 `check`, `status` and `plan`

- **`check`** prints one line:
  - exit 0: ARMED, with the limits (launches in the rate window, and the lifetime left from the heartbeat of the same pid) and the open event, if any;
  - exit 1: NOT ARMED, with the hint;
  - exit 2: ARMED but needs attention: STALLED, a stale heartbeat, a rate hold, or a version mismatch.
  - `step-error` records are never consulted.
- **`status`** prints JSON, starting and ending with that line. It includes `limits_view` (`:1565-1591`).
- **`plan`** (`:2471-2484`) is a dry run: `Watchdog(dry=True)`, the arming horizon, then `begin_run()` and one `step()`.
  - Dry runs record `would-stop`, `would-resume` and `would-end`.
  - `cli()` refuses anything but `agents` and `logs` (`:1434`).

### 3.7 Configuration

- **`DEFAULTS`** (`:183-251`) holds this deployment's values:
  - the session id and short id;
  - the transcript path (it contains the user's name);
  - `launch_cwd`, `respawn_flags`, `checkpoint`, `job_state`, `daemon_log`, `claude_json` and `claude_bin`, all under `/home/agent` or `/home/albusxiao`;
  - every limit.
- **Other hard-coded deployment values:**
  - `DEFAULT_PATH` (`:177-180`) is this sandbox's `PATH`;
  - `clean_env` (`:402-414`) hard-codes `/home/agent/.local/bin` and `HOME=/home/agent`;
  - `MARKER_RE` (`:314`) is `\[orbital-watchdog resume …\]`;
  - the resume prompt (`:2019-2028`) says "Continue the previously instructed ORBITAL development workflow: read <checkpoint> …".
- **`load_config`** (`:1143-1147`) is `dict(DEFAULTS)` updated by the optional `--config` JSON. It has no validation, and it accepts unknown keys.
- **The deployment uses no configuration file.**

### 3.8 Tests

- **Size.** `tests/test_watchdog.py` has 91 functions and 152 cases, with offline scenarios on a fake clock.
  - A fake CLI (`fake_claude.py`) records calls.
  - A per-scenario process table simulates background commands; a few tests use real processes.
- **`Scenario.rearm()`** (`:430-438`) "does what `arm` does to the state: a new horizon record, then a fresh run". It **calls `w.begin_run()` itself**, because "version 5: what `run` does first".
- **The hint test** `test_f_a_stopped_watchdog_says_whether_re_arming_helps` (`:2337-2367`) calls `wdm.verdict(recs, {})`. It passes **no events**, and expects "Re-arming retries: a new run tries the event again" for both `resume-attempts-exhausted` and `reset-time-unknown`.
- **Arm refusal.** `test_arm_refuses_while_the_checkpoint_says_delivered` tests DELIVERED only.
- **Real-ledger tests.** Two tests read the real ledger, read-only (`WATCHDOG_REAL_LEDGER`).
- **Deployment data in the suite.** It carries this deployment's session id, paths, command lines and marker.

### 3.9 What the session is told

The memory written for the session at the user's request (2026-12-21 15:32Z) has a "Re-arming" rule.

- **When the user has stopped the watchdog**, never re-arm it on your own. At the time of writing, the user has stopped it.
- **When the user has had it re-armed** and `check` exits 1, read the line's last sentence:
  - "Re-arming helps: …" or "Re-arming retries: …": re-arm it, and mention the line in the next report;
  - "Re-arming alone does not help: …", "Re-arming does not help while …" or "Read the ledger before re-arming": do not re-arm; quote the line in the next report.

The resume prompt tells the session to run `check` and, on exit 1, to re-arm "after reading the reason it prints".

### 3.10 Who wrote what

The session `654de704` wrote versions 2 to 5, their suites, the four notes and the memories about the watchdog. It also ran this QA. The development session wrote none of it.

---

## 4. Evidence

All evidence is under `v5-qa/` (§10). Every command was read-only on the real watchdog files, or ran on copies in scratch directories.

### 4.1 The QA

| Stage | Result | Evidence |
|---|---|---|
| QA1 integrity | pass. All three files compile on 3.14.11, 3.11.18 and 3.12.16 (3.13 is not installed). Standard library only. One intended non-ASCII "…". Mode 0755. Version 4 copies read-only | `integrity.txt`, `under-test.sha256` |
| QA2 static analysis | pass, no new finding. `ruff`: the same 5 style findings as version 4. `ruff` S: the same 4 (S101 ×1, S603 ×3); no `shell=True`, `eval`, `exec`, pickle or YAML. `mypy --strict`: clean for the 3.14 and 3.11 targets. Tests' mypy: 20, equal to version 4 | `static.txt` |
| QA3 suite | pass: 152 of 152, five runs (about 85 s each) | `suites-summary.txt`, `suite-*.txt` |
| QA4 mutation | 32 of 37 killed; m12, m13, m15, m22 and m28 survived (§4.4) | `mutants/results.tsv` |
| QA5 end-to-end | pass: 20 of 20 (§4.6) | `e2e/run-v5-20261221T155211Z/e2e-report.json`, `.log` |
| QA5 dry commands on the real files | pass: snapshots before and after are identical | `dry/` |
| QA5 CLI facts | pass (§7.1) | `dry/cli-help.txt` |
| QA6 independent review | 1 defect, 7 risks, 2 doc mismatches, 2 nits. Ten were reproduced; F4 rests on the end-to-end output and F7 on the code | `review-verify/FINDINGS.md`, `review-verify/tests/test_repro.py`, `review-verify/repro-run.txt` |
| QA6 traceability | R1, R3–R5 and R7–R10 met; R2 and R6 in part | `TRACEABILITY.md` |

- **The independent review.** A fresh general-purpose agent did it, read-only: it loaded the module into memory and called pure functions.
- **The reproductions.** Each of its claims was then reproduced with the suite's own harness, in a byte-identical copy of the suite in `review-verify/tests/`.
  - Scenarios ran in that directory's `runs/`.
  - The installed file was only imported.

### 4.2 F1, step by step (`review-verify/tests/test_repro.py::test_f1_interruption_exhausted_hint_says_retry_but_a_new_run_never_retries`)

1. **Setup.**
   - A scenario session is gone (not alive) and mid-turn.
   - Its transcript: a user prompt at 03:00, an assistant tool call at 03:00:30, and a tool result at 03:01.
   - The fake CLI writes nothing on a resume (`on_resume: nothing`).
2. **The first run.** At 03:20 it registers the interruption and resumes it once. The marker never appears, so the resume is unverified. The run ends `terminal:resume-attempts-exhausted` (03:27).
3. **`check` printed:**
   > NOT ARMED: the last run (pid 999999) exited at 2026-12-08T03:27:00.000Z: terminal:resume-attempts-exhausted. Nothing restarts it: arm it again deliberately (`watchdog.py arm --by <who>`) after reading why it stopped. Re-arming retries: a new run tries the event again with fresh attempts; read the ledger's resume and stop records first
4. **Re-armed** with resumes that now work (`on_resume: marker`), the new run stepped every minute for four hours.
   - Result: `None`.
   - Resumes in total: 1.
   - Its only event stayed `('unexpected_interruption', 'terminal', 'resume-attempts-exhausted')`.
5. **`check` while re-armed printed:**
   > ARMED: pid …, version 5, running since 2026-12-08T07:27:00.000Z; limits: 1 of 24 resumes in the last 24 h; no open event

   That is exit 0. The session stayed gone.

**Why the new run does not retry:**
- `terminal()` set the event's status to `terminal`.
- `begin_run` restarts only `open` events.
- `adopt_pending` takes up API errors only, and the interruption is not an API error.
- `check_interruption` finds the same key, `interrupt:<last message>`, among the replayed events and returns (`:2092-2094`).

### 4.3 F1b (`test_f1b_reset_time_unknown_rearm_ends_again_at_once`)

- **The first run.** A refusal without a reset time ("You've hit your limit"), with no probe, cache or log to supply one. The run ends `terminal:reset-time-unknown`.
- **`check`** ends with the same "Re-arming retries: a new run tries the event again with fresh attempts".
- **Re-armed**, the new run adopts the refusal and ends `terminal:reset-time-unknown` at its first step, with no resume.
- **What the hint should say.** No attempts were involved. A new run can only help if a reset time can now be found.

### 4.4 Mutation testing

- **Method** (`mutate.py`).
  - 37 targeted mutants of version 5's own logic, each one exact replacement in a copy under `mutants/<id>/`.
  - First, the 38-case version 5 subset passed on the unmutated file (m00).
  - Each mutant then ran the subset with `-x`; a survivor ran the full suite.
  - Run from 15:55:42Z to 16:21Z.
- **Killed: 32**, each by a test of the feature it breaks:
  - test_c (a runaway held by the rate) killed m01–m09, m30 and m36;
  - the test_e pair (lifetime) killed m14, m16–m20 and m37;
  - test_f and the hint test killed m21, m23, m26 and m34;
  - test_a_24 killed m31–m33;
  - each of m10, m11, m24, m25, m27, m29 and m35 was killed by its own feature's test.
- **Survived the full suite: 5.** A candidate test for each is in `review-verify/tests/test_gaps.py`.
  - Each passes on version 5 and fails on its own mutant only (`review-verify/gap-tests-on-survivors.txt`).
  - The copies are in `review-verify/mutant-copies/`.

| Mutant | Change | Verdict |
|---|---|---|
| m12 | `run()` no longer calls `begin_run()` | **Gap.** A re-armed run would keep the old attempts and refusal streak, the version 4 failure. Untested, because `Scenario.rearm` calls `begin_run` itself |
| m13 | `plan` no longer calls `begin_run()` | **Gap.** `plan` would predict `terminal:resume-attempts-exhausted` where a new run resumes |
| m22 | `check` takes the lifetime left from any heartbeat, not only the running run's | **Minor gap.** It matters only after a failed first beat, or while an older file remains |
| m28 | `arm` refuses on DELIVERED but no longer on FAILED | **Minor gap.** Only DELIVERED is tested |
| m15 | the lifetime counts from the last transcript row, not also the last launch | **Equivalent for when a run ends.** A launch always precedes the rows it causes, and the lifetime is checked only with no event open. It shows only in the lifetime displayed while a launch is unverified |

- **Score.** 32 of 37 (86%); 32 of 36 if m15 counts as equivalent.
- **m34's killer.** It was the hint test's `resume-attempts-exhausted` case: the test encodes the F1 text for an event of unknown kind.
- **m15's leftovers.** The "leftover pids ended" on m15's row were the QA's own shell command. Its command line named `mutants/m15`, and the runner ends whatever `pgrep -f <mutant dir>` matches. The other full runs left nothing.

### 4.5 The other findings, reproduced

| # | Reproduction (all in `review-verify/tests/test_repro.py`; output in `repro-run.txt`) |
|---|---|
| F2 | 24 launches in the window, an idle alarm under the session, a refusal resetting at 04:00. At 04:05 the hold returned before the observation: no signal, no ending. The alarm was ended only at 07:00, when the oldest launch left the window |
| F3 | Run A waited on a working sub-agent from 04:05 and was stopped at 04:15. Run B, armed at 06:00, carried over `agents_since` 04:05. At its first step it stopped the session while the sub-agent still wrote: "waited 1 h 55 min … delayed by a bound: sub-agents still working after 1 h 55 min of waiting on them" |
| F5 | A transcript row dated 9999-12-31 makes `beat(first=True)` raise `OverflowError('date value out of range')`. `beat` is outside `run()`'s try |
| F6 | Lifetime `limit-near` records in one active hour: 60 with `max_lifetime_hours` 12 (near 24); 0 with the defaults |
| F8 | 20 `step-error` records under a live run; the verdict was `0 ARMED: …; no open event` |
| F9 | `0 ARMED: …, lifetime left 0 min (renewed by the session's activity); open five_hour_limit event …` |
| F10 | A prompt typed during a rate hold; the resolution read "went on after the reset: … delayed by a bound: the resume rate limit (24 launches in 24 h)" |
| F11 | `next_rate_slot` and `rate_view` with `max_resumes_per_window` 0 raise `IndexError`. 30 launches dated after now: `in_window: 0` |
| F12 | `limits_view` has no backoff sequences and no `max_nudges_per_event` |

F4 comes from the end-to-end step S11: "Re-arming helps: the run was signalled, not ended by a limit". F7 comes from the code (§6).

### 4.6 What the end-to-end check showed (`e2e/e2e_live.py` on a copy of version 5)

- **Setup.** A real-clock fake CLI, a dummy session process (`sleep 3600`), and fast settings (poll 1 s, grace 3 s). No model call.
- **Steps:**
  - S1: `check` before any run (exit 1).
  - S2: `arm` (detached, its own session, the lock held).
  - S3: arming again starts nothing.
  - S4: `check` exit 0, with "limits: 0 of 24 … lifetime left 167 h 59 min".
  - S5–S7: a refusal "resets 3:53pm (UTC)" opened an event with `reset_at` 15:53:00Z. 3.5 s after reset + grace, the running session was stopped, then resumed once, with the marker, from `launch_cwd`, without leaked session variables.
  - S8–S9: the limits in `check` and `status`.
  - S10: `request-stop`, with its hint.
  - S11: SIGTERM, with its hint.
  - S12: SIGKILL ("gone without an exit record").
  - S13: an auth failure is terminal, with the log-in hint.
  - S14: `plan` writes nothing.
  - S15: `arm` refuses on DELIVERED.
- **After it:** no process left.

### 4.7 The dry commands on the real files (20261221T155442Z)

- **`check`** (exit 1): NOT ARMED, stop requested by the user at 06:53:22Z, with the hint "Re-arm only when the one who asked for the stop agrees".
- **`status`** (exit 0): armed false, the lock not held, the session listed with pid 862, idle, blocked.
- **`plan`** (exit 0), dry decisions only:
  - the session's refusals of 07:46:50Z and 07:47:12Z (reset 11:40Z) open an event;
  - `would-stop` (nothing in progress);
  - `would-resume`, attempt 1, 15292 s after the reset;
  - `stalled` since 11:40Z.
- **Arming now would at once stop and resume the session.**
- The watchdog directory's snapshots before and after were identical, and equal again at 16:22:25Z.

### 4.8 The real ledger, for scale

- 425 records, 2026-12-08T04:10:41Z to 2026-12-21T06:53:40Z.
- 9 starts and 9 exits.
- 24 `resume-launch` records, all followed by `resume-ok`; no `resume-unverified`.
- 91 events (89 five-hour, 2 server failures), no interruption.
- 4 terminals:
  - 2 × `session-busy-without-transcript-activity` (version 1);
  - 2 × `resume-budget-exhausted` (version 4).

### 4.9 Portability, for the requested pack

- **The values to remove.** §3.7 lists them. A pack for other agents must carry none of them, and none of the project's name, the user's name, ids or ledger.
- **The suite.** It carries the same deployment data, and two of its tests need the real ledger.

---

## 5. Causes

### E1: the re-arm hints are keyed on the terminal reason, not on the event's kind (primary; design defect)

- **What the hint assumes.** `rearm_hint` chooses its text from the last exit reason alone. For `resume-attempts-exhausted` it says that a new run "tries the event again with fresh attempts".
- **Where that holds.** It holds for API-error events: a new run's `adopt_pending` replaces such an event with a fresh one when no model turn has run since.
- **Where it fails.** An interruption is not an API error. Its terminal event stays terminal, and `check_interruption` skips a key it already knows (§4.2).
- **The data was there.** The kind is in the `terminal` record (`kind=ev.kind`), but `rearm_hint` never reads it.

### E2: version 5's re-arm design covered the failure that prompted it, not every terminal path (requirement defect)

- **What R2 asked.** "A run must not start in a state in which its first attempt is terminal". It was derived from version 4's budget failure, a five-hour refusal.
- **What version 5 built** to meet it:
  - `begin_run` (for `open` events);
  - adoption (for API errors);
  - tests (d), the repeated-refusal re-arm, and the open-event re-arm.
- **What was never examined.** The interruption path, whose event ends `terminal` after its single attempt, was not examined against R2 or R6. Neither was `reset-time-unknown`, whose hint promises attempts that do not exist.

### E3: the hint test cannot see an event's kind (verification defect)

- **What the test does.** `test_f_a_stopped_watchdog_says_whether_re_arming_helps` builds records without an event and calls `verdict(recs, {})`.
- **What that encoded.** It fixed "Re-arming retries: a new run tries the event again" as correct for `resume-attempts-exhausted` and `reset-time-unknown`, whatever the event. So F1's text passed.
- **What was missing.** No test re-armed after an interruption's terminal stop and checked that a resume follows.

### E4: the harness stands in for the code it should test (verification defect)

- **`Scenario.rearm`.** It calls `begin_run()` itself (`test_watchdog.py:430-438`). Every re-arm test therefore passes whether or not `run()` calls it (m12). No test runs `plan` on an event left at its attempt limit (m13).
- **Tested by one case only:**
  - the refusal on FAILED (m28) is untested, since only DELIVERED is;
  - the heartbeat's pid match (m22) is untested.
- **When this surfaced.** Version 5's build ran its own tests only. Mutation testing, which shows such gaps, was first done in this QA.

### E5: `check` is cheap by design, so its hint cannot know what a new run would find (visibility design)

- **What `check` reads.** By design it reads neither the transcript nor the CLI, so the hint must be a rule that is always true for its reason and kind.
- **What the hint did instead.** It stated a promise that depends on what a new run would find.
- **No silent stall is flagged.** A re-armed run that finds nothing to do while the session is gone reports "no open event", exit 0. In the same way, a run whose every step fails stays ARMED (F8).

### E6: version 5 was reviewed only by its author before installation (process)

- **Who checked version 5.** The session that wrote it built and tested it. Its tests were written from the same understanding as the code.
- **When the defects surfaced.** The independent review and the mutation run that found F1–F12 and the gaps came later, in this QA.

### E7: portability was never a requirement (scope)

- **The deployment.** Versions 1–5 were written for this session in this sandbox. Their defaults are the deployment, and no configuration file has ever been used.
- **The request.** The user's request to pack the watchdog for other agents is the first to need otherwise.

---

## 6. Latent defects found on the way (none failed the QA alone)

| # | Class | Finding | Where |
|---|---|---|---|
| F2 | risk (v5) | A rate hold returns before the agents listing and the observation, so during the hold idle commands are not ended and duplicates are not detected. Ending idle commands launches nothing and can unblock the session alone (the version 2 failure's pattern). The hold's `next_try_at` also blocks the next steps until the slot. Only after 24 launches in 24 h (a runaway) | `attempt_resume` `:1957-1960`, before `:1961-1980`; `hold` `:1593-1602` |
| F3 | risk (v4 semantics, v5 scope) | `begin_run` restarts attempts but not the wait clocks (`busy_since`, `agents_since`, `waiting_since`) of carried-over open events. A re-armed run may count an earlier run's waiting against its bounds and stop the session at once while sub-agents work (§4.5) | `begin_run` `:1216-1224`; `decide` |
| F4 | risk (v5) | The `signal` hint says "Re-arming helps". A person may have sent the signal on purpose, and the session's re-arm rule re-arms on "Re-arming helps" | `rearm_hint` `:2198-2199` |
| F5 | robustness (v5) | An implausible transcript timestamp (year 9999) makes `beat` raise outside `run()`'s try, so the run dies without an exit record | `beat` `:1517-1535`, `run` `:1491-1515` |
| F6 | config hazard (v5) | `lifetime_near_hours >= max_lifetime_hours` gives a `limit-near` record at every step with activity (about 2,880 a day) | `check_lifetime` `:1547-1560` |
| F7 | risk (inherited) | After SIGTERM, `interruptible_sleep` returns at once, so the verification loop (≤ 300 s), `stop_session`'s listing loop (≤ 120 s) and `wait_gone` poll without pausing. A follow-up SIGKILL leaves no exit record | `cmd_run` `:2340-2343` |
| F8 | risk (inherited) | `check` never reads `step-error`. A step that fails every poll keeps the heartbeat fresh: ARMED, exit 0 | `verdict` `:2256` and following |
| F9 | cosmetic (v5) | With an event open the lifetime is suspended, yet `check` prints "lifetime left 0 min" | `limits_note` `:2176-2187` |
| F10 | cosmetic (v5) | A hold's wait reason and `bounded_by` outlive the hold: a resolution by the session itself says "delayed by a bound: the resume rate limit" | `hold`, `resolve` |
| F11 | config hazard (v5) | `max_resumes_per_window` 0 raises `IndexError` in `start` (outside the step's try) and in `check`. Launches dated after now (a clock stepped back) are not counted | `next_rate_slot` `:568-576`, `resumes_in_window` `:560-564` |
| F12 | cosmetic (v5) | `status` omits the backoff sequences and `max_nudges_per_event`. `check` uses the built-in defaults unless `--config` is given, and the resume prompt's `check` command passes none | `limits_view` `:1565-1591`; the prompt |

Also confirmed on the way: a valid JSON ledger line that is not an object crashes the replay, `check` and `status` (inherited; the watchdog writes only objects).

---

## 7. Environment facts established (2026-12-21)

### 7.1 Claude Code 2.1.339 CLI (`claude --help`, `claude agents --help`; read only)

- `--bg, --background` "with --resume <session-id>, continues that session in the background under the same ID, or starts a copy and says so when the session is already running".
- `stop|kill <id>` "Stop a background session. Its conversation is kept".
- `agents --json` "Print active sessions (interactive and background) as a JSON array"; `--all` "also include completed background sessions".
- `logs <id|name>` prints a background session's recent terminal output.

### 7.2 The session at the time of the QA

- It is listed with pid 862, idle, state `blocked`.
- Its last refusals came at 07:46:50Z and 07:47:12Z ("You've hit your 5-hour limit · resets 11:40am (UTC)"). No model turn has run since the reset.

### 7.3 The disk

`/dev/vdf` (all temporary files) is 92% full, with 4.2 GB free at 16:22Z. Running out of disk is not handled: a `Ledger.append` failure inside a step is caught as `step-error`, which itself needs the disk *(inference)*.

---

## 8. What a fix must address (requirements, not a design)

1. **F1:**
   - A re-armed run takes up an interruption that an earlier run ended with `resume-attempts-exhausted` while it is still unresolved: the session still gone where it stopped, and nothing run since. It gets one attempt per arming, under the same age and daily limits as a new interruption.
   - Every re-arm hint says what a new run will actually do, by the event's kind as well as the reason. Where it depends on what only a run can see, the hint says so.
2. **F1b:** `reset-time-unknown`'s hint says that re-arming helps only if a reset time can now be found.
3. **Tests that the QA found missing:**
   - the real `run()` and `plan` call `begin_run` (m12, m13);
   - `arm` refuses on FAILED (m28);
   - `check` uses only the running run's heartbeat (m22);
   - re-arming after an interruption's terminal stop resumes it;
   - the hint test knows each event's kind.
4. **F2:** limits on launches delay only the stop and the launch. Observation, the ending of idle commands and duplicate detection go on during a hold, at the waiting cadence.
5. **F3:** a new run restarts the wait clocks of the open events it carries over, as it restarts their attempts.
6. **F4:** the `signal` hint is conditional (a sandbox shutdown also signals). A lasting stop is made with `request-stop`, and the instructions say so.
7. **F6, F11:** the configuration is validated at load:
   - types;
   - `max_resumes_per_window >= 1`;
   - `resume_window_hours > 0`;
   - `lifetime_near_hours < max_lifetime_hours`;
   - positive intervals;
   - unknown keys refused.
8. **F8:** `check` flags a run whose recent steps all failed.
9. **Portability (for the pack):**
   - no deployment value in the code;
   - the session's ids, paths and prompt come from a configuration file found next to the script, with required keys checked;
   - the resume prompt is a template;
   - the marker is configurable (this deployment keeps `orbital-watchdog`, so transcripts and the session stay consistent);
   - the suite is generic, and the real-ledger tests skip where no ledger exists;
   - nothing personal is exported.
10. **Keep everything version 5 fixed:**
    - the fourth note's R1–R10;
    - the waiting rules and their order;
    - the bounds and the visibility;
    - the ledger's continuity, so every earlier record replays;
    - the session's commands (`watchdog.py check|arm|status|request-stop` from the same path) unchanged.
11. **Repeat the whole QA** before packing: integrity, static, five suite runs, mutation (version 5's mutants carried forward, plus new ones), end-to-end, dry commands on the real files, an independent review with reproduction, and traceability. Pack only if it passes.
12. **The session side changes only through memories the user requests.** That includes the version number, the configuration file, and any changed hint wording that the memory quotes.

---

## 9. State at the time of writing (2026-12-21, about 16:30Z)

- **Watchdog.**
  - NOT ARMED since 06:53:40.223Z.
  - `check` (exit 1) prints the user's stop request: "the user ordered the watchdog terminated so that its issue can be fixed; do not re-arm until the user says so".
  - Version 5 is installed (sha256 above) and has never run. The lock is not held.
- **Session.** Idle and blocked since its refusals of 07:46–07:47Z (reset 11:40Z). Nothing has resumed it, by the user's instruction "DO NOT resume the development session". Not touched by the QA.
- **Files.**
  - `v5-qa/` (11 MB) and 93 MB of scenario directories in `tests/runs/` were added.
  - The watchdog's own files are unchanged.
- **Memories.** Unchanged since 15:32Z.
- **Repositories.**
  - The original `dev/advance` is at `48a60c8` before this note's commit.
  - The clone is untouched by the QA.

---

## 10. How to re-check the evidence (read-only)

From `/home/agent/orbital-clone`:

```bash
Q=.tmp/devsession/watchdog/v5-qa
sha256sum .tmp/devsession/watchdog/watchdog.py           # a5b0cfd6…3144 (version 5)
cat $Q/QA-REPORT.md $Q/review-verify/FINDINGS.md $Q/TRACEABILITY.md
cut -f1-4 $Q/mutants/results.tsv                         # 32 KILLED, 5 SURVIVED
# F1 and the other reproductions, on the installed file (scenarios go to review-verify/tests/runs/):
PYTHONDONTWRITEBYTECODE=1 WATCHDOG_UNDER_TEST=$PWD/.tmp/devsession/watchdog/watchdog.py \
  .venv/bin/pytest -q -s -p no:cacheprovider $Q/review-verify/tests/test_repro.py
# The gap tests: pass on version 5, each fails on its mutant's copy:
PYTHONDONTWRITEBYTECODE=1 WATCHDOG_UNDER_TEST=$PWD/$Q/review-verify/mutant-copies/m12-watchdog.py \
  .venv/bin/pytest -q -p no:cacheprovider $Q/review-verify/tests/test_gaps.py
/usr/bin/python3 -I .tmp/devsession/watchdog/watchdog.py check   # exit 1, the user's stop
```

The real ledger can be summarized with a short read-only script, as in §4.8. Do not run `arm`, `run` or `probe-reset`.

---

## 11. Constraints any fix must respect

- **CONSTRICTION.md.**
  - No `git config`, `push`, `branch`, `checkout` or `switch`.
  - Temporary files only under `.tmp/`, never removed.
  - One file per commit.
  - Documentation separate from code.
- **The watchdog.** Do not re-arm it, and do not resume the session, until the user says so. Arming now resumes the session at once (§4.7).
- **The development session is read-only to the fixing session.** Change nothing it uses except the watchdog's own files. Install the new version unarmed, keeping version 5 read-only in `v5/`.
- **Memories** change only at the user's request.
- **No model call** without the user's consent; `probe-reset` is one.
- **Beside a gate or kernel run:** no recursive searches over `.tmp/`; named files only.
