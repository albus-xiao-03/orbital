# Development-session continuation watchdog: failure note for 2026-12-09 (no resume after the 17:30Z reset)

A separate investigation session (Claude Code background job `654de704`) wrote this note on
2026-12-09 at about 21:50Z, at the user's request and before any fix.

- **Where it lives.** The user decided on 2026-12-09 that this note is not a temporary file. It is
  tracked in the original repository (`/home/albusxiao/orbital`, branch `dev/advance`) under
  `notes/`, and it is not placed in the development clone.
- **Who may know what.** At the user's direction, the development session learns only four things,
  through memories that are written only when the user asks:
  - that the failure happened;
  - that the watchdog is fixed in a separate step;
  - that this note exists;
  - that committing it changed the original repository.

  The details stay in this note.
- **What else changed.** Nothing. The watchdog, its ledger and tests, the checkpoint, the
  development session and the memories are exactly as the failure left them.
- **An earlier draft.** An untracked draft of this note was first left at
  `/home/agent/orbital-clone/.tmp/devsession/watchdog/FAILURE-NOTE-20261209.md`. This file
  supersedes it.

Conventions in this note:
- All times are UTC.
- "The session" means the development session `a88edf4a-48bd-428d-b2b3-3f1cb5195051`.
- "The watchdog" means `/home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py`, an
  untracked temporary harness in the development clone.
- `file:N` means a line of that file as it was when this note was written (sha256 values in §3).
- Statements marked *(inference)* were not verified directly.

Contents: §0 summary · §1 context · §2 objective · §3 implementation · §4 evidence · §5 causes ·
§6 latent defects found on the way · §7 environment facts established · §8 what a fix must address ·
§9 state at the time of writing · §10 how to re-check · §11 constraints on any fix.

---

## 0. Summary

**What failed.**
- The session hit the five-hour usage limit at 14:27:33Z ("resets 5:30pm (UTC)").
- Nothing resumed it after the 17:30Z reset. It stayed blocked until the user stepped in at
  about 21:08Z.
- After confirming the failure, the user upgraded the sandbox package and restarted the sandbox
  for that. PID 1 started at 21:07:54Z, so the restart came after the failure and played no part
  in it.

**Why.** No watchdog was running at the reset. It had ended itself at 12:30:18Z with
`terminal: session-busy-without-transcript-activity`, and nobody re-armed it.

1. **The rule that ended it is a design defect** (`watchdog.py:872-879`).
   - What the rule does: if the agents listing marks the session `busy` for 15 minutes after a
     reset, it treats that as unrecoverable, and the watchdog process exits.
   - Why it fired: a long gate running in the background kept the session listed as `busy`,
     while the session's own turn sat blocked on the limit. That is a normal state in this
     workflow, not a fault.
   - It had happened before: the same exit occurred at 07:10:15Z.
2. **The session missed the exit.**
   - After 12:30Z the session checked the watchdog only once, at 13:21:09Z, with
     `watchdog.py status 2>&1 | tail -8`.
   - `status` prints `lock_held` and `last_exit` first, so the `tail` cut them off. What
     remained looked like a live watchdog.
   - The checkpoint never recorded the exit.
3. **Luck hid the defect.**
   - After both terminal exits (and once before), the session carried on only because a gate
     happened to finish just after the reset. Its completion notice started a new turn.
   - These recoveries were recorded as a "native resume". No native auto-resume ever fired in
     this session.
   - This time the gate finished at 16:19:52Z, 70 minutes *before* the reset. Its notice was
     refused too, and after the reset nothing was left to start a turn.

**Not the cause:**
- the sandbox restart and package upgrade (both after the failure);
- the Claude Code version (still 2.1.339);
- the resume budget (3 of 24 used);
- the resume command itself (`claude --bg --resume` worked three times on 2026-12-08).

---

## 1. Context

### 1.1 Identifiers and paths

| Item | Value |
| --- | --- |
| Development session | `a88edf4a-48bd-428d-b2b3-3f1cb5195051`, short `a88edf4a`; a Claude Code background job named "complete r1a-r4 plans", created 2026-12-08T02:30:18Z |
| Saved launch options (job `respawnFlags`) | `--agent claude --effort max --permission-mode bypassPermissions` |
| Launch cwd | `/home/albusxiao/orbital`: the original checkout (this note's repository) and a trusted workspace; development does not write it before delivery |
| Workspace | `/home/agent/orbital-clone`: the local-only clone on branch `dev/advance`, where all development happens |
| Checkpoint | `/home/agent/orbital-clone/.tmp/devsession/CHECKPOINT.md`: append-only, with a `state:` line; its recovery steps start at line 161 |
| Watchdog directory | `/home/agent/orbital-clone/.tmp/devsession/watchdog/` (`watchdog.py`, `ledger.jsonl`, `watchdog.out`, `watchdog.lock`, `probe-20261208T040531Z/`, `tests/`, `research/`) |
| Transcript | `/home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl` (about 195 MB); subagent transcripts are in the directory of the same name, under `subagents/` |
| Job state | `/home/agent/.claude/jobs/a88edf4a/state.json` and `timeline.jsonl` |
| Daemon | `/home/agent/.claude/daemon.log` and `/home/agent/.claude/daemon/roster.json` |
| Claude Code | 2.1.339: binary `/home/agent/.local/share/claude/versions/2.1.339`, launcher `/home/agent/.local/bin/claude` |

### 1.2 How the session runs and how the limit shows

**Hosting.**
- `claude daemon run --origin transient` hosts each background session as
  `claude bg-pty-host … -- <binary> --bg-spare`, with a claimed spare.
- The daemon exits when no client is connected and no background session runs. No service is
  installed.

**A refused request.**
- It is written to the transcript as an `assistant` entry with `isApiErrorMessage: true`,
  `error: "rate_limit"` and the text `You've hit your 5-hour limit · resets <h[:mm]>am|pm (UTC)`.
- The job state becomes `blocked`, with
  `needs: "rate limited — wait and retry · You've hit your 5-hour limit · resets …"`.
- The turn ends and the session waits at its prompt.

**What wakes it.**
- Every task notification starts a new turn. Notices come from:
  - a background command finishing;
  - a "still running after 1h" check-in;
  - a Monitor event or expiry;
  - a subagent finishing or failing.
- Before the reset, that turn is refused again; after the reset, it is accepted.

**Resume.**
- `claude --bg --resume <full-id> [prompt]` on a *stopped* session wakes it under the same id
  with its saved options. It prints
  `note: woke session a88edf4a with its saved options (--agent, --effort, --permission-mode).`
- On a *running* session it starts a copy with a new id.
- `claude stop <short>` stops a session and keeps its conversation.

**This workflow.**
- Gates (three interpreters, 1–4 hours each) run as `run_in_background` Bash commands.
- Monitors, re-armed every 30 minutes, watch them "so the session never idles past the ~90 min
  idle stop while the gate runs" (CHECKPOINT.md:562).

---

## 2. Objective of the watchdog

The user's start call for the session (the job's `intent`, "Stage 2 — Automatic Session
Continuation") requires the following.

- **Step 5:** identify the actual reset time of the current five-hour limit.
- **Step 6:** establish an automatic continuation mechanism that resumes the **same** Claude Code
  session after the five-hour limit resets. Use a native mechanism if it is reliable; otherwise use
  an independent watchdog subprocess. The mechanism must:
  - explicitly identify the current session and preserve its identity across resumptions;
  - preserve the existing development workspace, environment and session configuration;
  - use the actual quota reset time rather than an assumed fixed interval;
  - **remain operational during quota exhaustion** and, where applicable, termination of the
    Claude Code process;
  - prevent concurrent development instances and duplicate resumptions;
  - distinguish five-hour quota exhaustion from authentication failures, network failures, other
    usage limits, permission failures and unexpected interruptions;
  - operate entirely within the authorized development environment, without circumventing
    security or permission constraints;
  - terminate on successful delivery or on an unrecoverable failure.
- **Step 7:** verify operational readiness with a controlled test, without exhausting the quota.
  Report what cannot be verified without a real exhaustion.
- **Stage 3, steps 10–13:**
  - on reaching the limit, let the mechanism resume the same session after the actual reset;
  - on resumption, reconcile the workspace with the checkpoint, identify the latest actual reset
    time, and **rearm or verify** the mechanism;
  - "If an interruption cannot be safely or reliably recovered from, stop and report back rather
    than entering an uncontrolled restart loop."
- **Stage 4:** terminate the mechanism at delivery.
- **General:** work continuously across five-hour cycles, and never circumvent usage limits.

**Stage 2's choice.** Stage 2 (2026-12-08, done 04:10Z) chose an independent watchdog, because the
native mechanism's behaviour in a daemon-hosted session was unverified. It recorded as not
verifiable without a real exhaustion (CHECKPOINT.md:31-34):
- the exact refusal wording;
- whether the native auto-resume arms in a daemon-hosted session;
- delivery of the continuation prompt on a real resume;
- survival of a sandbox restart (there is none).

What the listing's `busy` status means was **not** on that list (see C7).

---

## 3. Current implementation (unchanged since 2026-12-08T04:10:00Z)

**Files** (paths relative to the watchdog directory of §1.1).
- `watchdog.py`: VERSION "1", 1225 lines, standard library only,
  sha256 `a60cbe4eefa2d3fefdb0336f5a19434ab1010099ded5e146d8ab5532577205d2`.
- `tests/test_watchdog.py`: 637 lines,
  sha256 `2a20546453d76c3cf0af6111b7c6e0099d4eed4401fe77da0ef0b5e92725e944`.

**Footprint.**
- It writes only in its own directory (plus whatever `claude` itself writes) and never reads
  credentials.
- Its only model call is `probe-reset`. That call was used once, at 2026-12-08T04:05:31Z (result
  `probe-20261208T040531Z/result.json`, reset 05:50:00Z). The claim file `probe-reset.claimed`
  makes it refuse to run again.

### 3.1 Process model

**`arm --by <who>`** (`cmd_arm`, :1028-1061):
- If the lock is held, it reports "already armed".
- Otherwise it appends an `armed` record with a horizon (see 3.9).
- It then spawns `python3 -I watchdog.py run`, detached: `start_new_session=True`, stdin
  `/dev/null`, stdout and stderr appended to `watchdog.out`, environment from `clean_env()`.
- Finally it confirms a `start` record with that pid while the lock is held.

**`run`** (`cmd_run`, :1000-1025):
- Takes `flock(LOCK_EX|LOCK_NB)` on `watchdog.lock`; a second instance exits with status 3.
- SIGTERM or SIGINT: records `signal` and ends. SIGHUP is ignored.
- Runs `step()` every 30 s and exits with status 4 on any terminal reason.

**Detachment.**
- The process is reparented to PID 1 (there is no subreaper). It survives the session's death but
  not a container stop: PID 1 runs `kill -TERM -1`.
- `clean_env()` (:239-251) drops the session-only variables (`CLAUDECODE`, `CLAUDE_PID`,
  `CLAUDE_JOB_DIR`, `CLAUDE_EFFORT`, and `CLAUDE_CODE_*` except `CLAUDE_CODE_ENTRYPOINT`).
- Every CLI call runs with that environment in `/home/albusxiao/orbital`.

**Armings so far:**
- 2026-12-08T04:10:41.492Z: pid 49263, "Stage 2 Step 6".
- 2026-12-09T07:49:12.578Z: pid 1694663, "re-arm after the 2026-12-09T07:10:15Z terminal stop".

### 3.2 What it reads

**The transcript**, incrementally (class `Transcript`, :410-494). Sidechain entries are skipped.
- *Error entries* (`is_error_entry`, :394-407): `isApiErrorMessage: true`; an `error` field from a
  known set; synthetic-model entries with error wording; system `api_error` entries.
- *Activity* (:474-484): **any** `user` or `assistant` entry, and any `api-request` entry whose
  `querySource` is absent or `repl_main_thread`.
- *Turn ends:* system `turn_duration` or `stop_hook_summary`.
- *Resume markers:* `[orbital-watchdog resume <nonce>]` inside user prompts.

**Other inputs:**
- `claude agents --json --all`: entries with this `sessionId`, where *alive* means
  `/proc/<pid>/cmdline` contains "claude" (:697-718);
- the job state file (`state`, `respawnFlags`);
- the daemon log (lines that contain the short id);
- the checkpoint's `state:` line;
- `stop-requests/*.req`;
- `probe-*/result.json`;
- the usage cache in `~/.claude.json` (`cachedUsageUtilization`).

### 3.3 Main loop (`step`, :751-768)

1. A lifetime over 168 h ends the watchdog (terminal `lifetime-exceeded`).
2. A checkpoint `state:` of DELIVERED or FAILED ends it.
3. A stop request newer than the start ends it.
4. Poll the transcript, then register new API errors at or after the horizon (`register_errors`,
   :770-785):
   - classify each one and complete the five-hour reset time;
   - mark every older open event `superseded`;
   - record `event … "new API error"`.
5. Handle the newest open event. If none is open and the checkpoint says RUNNING, run the
   interruption check (3.7).

### 3.4 Classification (`classify`, :323-351)

- **five_hour_limit:** limit wording with a reset at most 5 h 15 min after the refusal, or
  five-hour wording or `rate_limit` without a reset time.
- **Terminal kinds:**
  - other_usage_limit: weekly, model, monthly or spend wording, or a reset farther out;
  - auth_failure;
  - permission_failure;
  - unknown_api_error.
- **Transient kinds:** network_failure and server_failure. They get bounded resumes with backoff
  of 120, 600 and 1200 s, unless the session recovers alone.
- **unexpected_interruption** comes from 3.7 and gets one resume.

### 3.5 Reset time (`parse_reset` :256-320, `complete_reset` :787-813)

**Sources, in order:**
1. The refusal text: epoch, ISO, "in …", "h[:mm] am/pm (TZ)" or a date.
2. Otherwise the probe's reset instant (`five_hour_resets_at` in `probe-*/result.json`), if the
   refusal came before it (60 s tolerance).
3. Otherwise the usage cache, if it was fetched no earlier than 10 minutes before the refusal
   and names a later reset.
4. Otherwise `claude logs <short>`, if it names a reset within the five-hour horizon.

A text time is raised to the probe's instant when the refusal came before that instant and the
instant is later than the text time.

**Loop protection.** A five-hour refusal within 15 minutes of a successful resume increments a
streak. The third refusal in a row is reclassified as unknown, which is terminal.

### 3.6 Five-hour path (`handle` :827-851, `attempt_resume` :853-936)

1. No reset time: terminal `reset-time-unknown`.
2. Activity after max(refusal + 1 s, reset): the event is resolved as
   **"activity after the reset (native resume or the user)"**.
3. Before reset + 300 s (`native_grace_seconds`): wait.
4. `attempt_resume`:
   - **Limits:** 3 attempts per event and 24 resumes in total (counted from the ledger across
     runs). `next_try_at` is honoured, and resumes are at least 600 s apart.
   - **Listing:** if the session listing fails, retry in 60 s. More than one alive instance is
     terminal `duplicate-instances-running`.
   - **One alive instance with `status == "busy"`** (:872-879): the first time, it records
     `busy_since` with the note "session busy; not interfering". It keeps waiting while less than
     900 s (`busy_grace_seconds`) have passed since then. **After that it returns terminal
     `session-busy-without-transcript-activity`.** It never stops a busy session.
   - **One alive instance that is not busy:** `claude stop <short>`, then wait up to 120 s until
     no instance is alive. If it is still alive, that counts as an attempt and is retried after a
     backoff of 600, 1200 or 1800 s.
   - **Before launching:** re-poll the transcript. Activity after the reset resolves the event.
   - **Launch:**
     - add one to the attempts and append `resume-launch` (counted before launching);
     - run `claude --bg --resume <session-id> "<prompt>"` with no flags, since the CLI re-applies
       the saved ones;
     - if the output mentions a copy, stop the copy and end with terminal `resume-started-a-copy`.
   - **Verify:**
     - wait up to 300 s for the nonce marker in the transcript;
     - then `resume-ok`, which records the listing and whether the saved flags are unchanged, and
       the event is resolved;
     - otherwise `resume-unverified`, with backoff.
   - **The prompt (verbatim form):** `[orbital-watchdog resume <nonce>] This message was sent
     automatically by this session's continuation watchdog (…/watchdog.py), not by the user.
     Reason: five-hour usage limit; reset <iso> (<source>). Continue the previously instructed
     ORBITAL development workflow: read …/CHECKPOINT.md, reconcile the workspace with it, identify
     the latest actual reset time (watchdog ledger: …/ledger.jsonl), verify or rearm the watchdog,
     then continue from the first unfinished item without redoing completed stages.`

### 3.7 Interruption path (`check_interruption`, :951-979)

An `unexpected_interruption` event (one resume) is raised only when all of these hold:
- no event is open, and the checkpoint says RUNNING;
- the transcript is mid-turn: the last message is not an error, and no turn end follows it;
- the last activity is after the horizon and at least 900 s old;
- the daemon log has no deliberate-stop line after it (`bg retire …:` or
  `bg settled … (killed|done)`);
- fewer than 2 such resumes in the past day;
- at most one session listing every 5 minutes for this check (a long tool run looks quiet too);
- no instance is alive, and the listing or job state says `working`.

### 3.8 What "terminal" does

- `terminal()` (:815-821) marks the event terminal and appends a `terminal` record.
- `step()` returns `terminal:<reason>`, and `run()` (:733-749) leaves its loop, appends `exit` and
  exits with status 4. The lock is released.
- **Nothing else happens:**
  - no notice to the user or the session;
  - no checkpoint entry;
  - no retry and no supervisor.
- Continuation comes back only if someone runs `arm` again.

**Terminal reasons in the code:**
- `lifetime-exceeded`, `reset-time-unknown`;
- the four terminal kinds (3.4);
- `resume-attempts-exhausted`, `resume-budget-exhausted`;
- `duplicate-instances-running`, `session-busy-without-transcript-activity`;
- `resume-started-a-copy`, `unhandled-kind:*`.

### 3.9 Re-arming and the horizon

- In `cmd_arm` (:1036-1043), if the last `terminal` record is newer than the last `armed` record,
  the new horizon is "now". Otherwise the previous horizon is kept.
- `register_errors` ignores errors before the horizon (:772).
- `check_interruption` ignores activity before it (:953).

### 3.10 The `status` command (`cmd_status`, :1064-1087)

- It prints one JSON object with these fields, in this order:
  - `lock_held`, `last_start`, `last_exit`, `horizon`;
  - `checkpoint_state`, `job_state`;
  - `transcript_entries`, `last_activity`, `last_message`, `mid_turn`;
  - `errors_in_transcript`;
  - `events` (every event ever recorded, oldest first);
  - `resumes_launched`, `probe_five_hour_reset`.
- Whether a watchdog runs appears **only in the first fields**.
- `status` (like `arm`) briefly takes the lock to test it.

### 3.11 Configuration (`DEFAULTS`, :59-96; no config file was used, `config: null`)

| Setting | Value |
| --- | --- |
| poll interval | 30 s |
| native grace after a reset | 300 s |
| **busy grace** | **900 s** |
| stop wait | 120 s |
| resume verification | 300 s |
| attempts per event | 3 |
| retry backoff | 600 / 1200 / 1800 s |
| transient backoff | 120 / 600 / 1200 s |
| quiet time before an interruption counts | 900 s |
| interruption resumes per day | 2 |
| resumes in total | 24 |
| minimum time between resumes | 600 s |
| refusals in a row after a resume | 3 |
| lifetime | 168 h |
| five-hour horizon | 5 h 15 min |
| CLI timeout | 90 s |

### 3.12 Tests

**Offline suite.**
- `tests/test_watchdog.py`: 73 tests according to the checkpoint (not re-run for this note).
- It uses a fake CLI, `tests/fake_claude.py`, whose listing reports a **fixed** `status` for each
  scenario, with no link to background work.

**Relevant cases:**
- `test_five_hour_busy_session_is_not_interrupted` (:303): busy at reset + 6 minutes, then
  activity 4 minutes later, so the event is resolved. The busy period never exceeds the grace.
- `test_session_busy_but_silent_after_resume_ends_the_watchdog` (:453): after a network error, the
  watchdog's *own* resume leaves the session busy and silent, so the watchdog ends. **This is the
  case the busy rule was written for.**
- `test_history_before_horizon_is_ignored` (:552).
- `test_five_hour_native_resume_means_no_action` (:281) assumes a native resume writes "Usage
  limit available · Claude is continuing your task." That wording was never observed.

**Not covered:**
- busy for longer than the grace before any resume;
- what happens after a terminal stop;
- re-arming while a refusal is still waiting for its reset;
- activity that is not a model turn.

**Live checks** (zero model calls, 2026-12-08):
- `tests/live-20261208T040625Z/report.json`: a background session in an untrusted directory is
  refused with "Workspace not trusted …".
- `tests/live2-20261208T040854Z/report.json`:
  - an empty background session survives stop plus `--bg --resume` and keeps its id;
  - a second resume starts a copy, and the watchdog detects the wording.
- The test sessions `afa22a6a` and `b9738bad` were left stopped; their job directories remain
  under `~/.claude/jobs/`.

### 3.13 How the session was meant to use it

CHECKPOINT.md:161-171, "Recovery actions (on resumption)", step 2:
1. Run `watchdog.py status` and check whether the lock is held, the last start and exit, and the
   events.
2. Read the newest refusal's reset time from the ledger.
3. If no watchdog holds the lock, run `watchdog.py arm --by "<who>"`.

---

## 4. Evidence

### 4.1 Every five-hour event of the session

| Refusal(s) | Reset | What the watchdog did | What actually brought the session back |
| --- | --- | --- | --- |
| 12-08 10:18:14Z | 10:50Z | 10:55:14Z stop; 10:55:15Z resume `979425bd-1-4c81dd`; `resume-ok` 10:55:20Z | the watchdog |
| 12-08 15:29:23Z | 15:50Z | 15:55:23Z stop and resume `6611ad94-1-50122d`; `resume-ok` 15:55:28Z | the watchdog |
| 12-08 20:17:45Z (×2) | 20:50Z | 20:55:01Z stop and resume `d6fce405-1-c094ea`; `resume-ok` 20:55:07Z | the watchdog |
| 12-09 00:30:50Z, 00:58:14Z | 01:50Z | 01:55:08Z busy, so it waited; 01:59:09Z resolved as "activity after the reset (native resume or the user)" | the Phase 4 gate's completion notice (task `byr182p4b`, 01:59:03Z), 4 minutes into the 15-minute grace |
| 12-09 06:21:56Z, 06:23:52Z, 06:23:53Z, 06:38:35Z | 06:50Z | 06:55:11Z busy; **07:10:15Z terminal, exit** | the Phase 5 gate's completion notice (`b955bqhu3`, 07:12:49Z); the session re-armed at 07:49:12Z |
| 12-09 11:10:25Z, 11:21:29Z | 12:10Z | 12:15:15Z busy; **12:30:18Z terminal, exit** | the Phase 6 gate's completion notice (`b24zu5cug`, 12:34:26Z); **never re-armed** |
| 12-09 14:27:33Z, 16:19:52Z | 17:30Z | **not running** | **nothing**, until the user at about 21:08Z |

The later refusal in each cycle was each started by a task notification:
- 00:58:13Z: a Claude Code check-in, "Background command … is still running after 1h, with no new
  output for 1h";
- 06:23:51–52Z: Monitor events;
- 06:38:34Z and 11:21:29Z: Monitor expiries;
- 16:19:52Z: the Phase 8 gate's completion.

### 4.2 The failure, step by step (2026-12-09)

- **09:29:25Z:** the Phase 6 gate `p6-gate-20261209T092925Z` starts in the background (task
  `b24zu5cug`).
- **11:10:25.490Z:** refusal, "resets 12:10pm (UTC)". At 11:21:29.866Z a Monitor expiry triggers
  another. The job timeline is `blocked` from 11:10:25Z, with no `working` entry until after
  12:34Z.
- **12:15:15.235Z** (reset + 315 s): the listing marks the session busy. Ledger note:
  "session busy; not interfering".
- **12:30:18.990Z:** terminal `session-busy-without-transcript-activity`. At 12:30:18.992Z,
  `exit`. These are the last records in `ledger.jsonl` and `watchdog.out`.
- **12:34:26Z:** the gate's completion notice starts a turn, which is accepted.
  - The session works on: Phase 6 committed, Phase 7, Phase 8 applied, Phase 9 drafted.
  - Context compactions follow at 12:56:40Z, 13:19:44Z, 13:51:31Z and 14:25:13Z.
  - Each summary lists "Stage 2 (automatic continuation): done … 3 of 24 resumes used" and says
    nothing about the exit.
- **13:04:42Z:** the Phase 8 full-matrix gate starts in the background (task `btpl932f5`, about
  3.3 h).
- **13:21:09Z:** the session's only watchdog check after the exit:
  `/usr/bin/python3 -I .tmp/devsession/watchdog/watchdog.py status 2>&1 | tail -8`. What it saw:
  ```
     "next_try_at": null,
     "busy_since": "2026-12-09T12:15:15.235Z",
     "streak": 0
    }
   ],
   "resumes_launched": 3,
   "probe_five_hour_reset": "2026-12-08T05:50:00.000Z"
  }
  ```
  - `lock_held` (false) and `last_exit`
    (`terminal:session-busy-without-transcript-activity`) were in the part that was cut off.
  - No re-arm followed.
  - CHECKPOINT.md has no record of the 12:30Z exit; its only terminal note is the 07:10Z one, at
    line 642.
- **13:56:51Z:** the subagent "Draft the plan's deviation list" (`a662c546398067cdb`) starts.
- **14:23:38Z:** the last checkpoint write.
- **14:27:33.412Z:** refusal, "You've hit your 5-hour limit · resets 5:30pm (UTC)". The turn
  stops partway through "applying 14 review fixes to sessions.md".
  - At 14:27:34Z the subagent fails on the same limit ("Agent terminated early due to an API
    error … rate_limit, HTTP 429").
- **16:19:52.116Z:** the Phase 8 gate's completion notice ("completed (exit code 0)"). The turn it
  starts is refused at 16:19:52.972Z.
- **17:30Z:** the reset, and nothing happens.
  - The transcript has no timestamped entry between 16:19:52.972Z and 21:10:28Z.
  - The daemon log has no `a88edf4a` line between 2026-12-08T20:55:01Z and the restart.
  - No watchdog process exists.
- **After the user confirmed the failure:** the user upgraded the sandbox package and restarted the
  sandbox (PID 1 started at 21:07:54Z).
  - 21:08:16Z: a new daemon starts (pid 508) and logs `bg adopt: adopted=0 respawned=0 dead=1`.
  - 21:08:24Z: `bg claimed-spare a88edf4a (fleet)`: the session is loaded in resume mode and
    becomes idle at its prompt.
  - 21:10:28Z: a `/effort` local command appears in its transcript.

### 4.3 Excerpts

`watchdog.out` (long fields shortened with "…"):
```
2026-12-09T12:15:15.410Z event {"event": {"key": "c41bbdb5-1c48-4e27-8cbf-905afdbcdb55", "kind": "five_hour_limit", "ts": "2026-12-09T11:21:29.866Z", … "reset_at": "2026-12-09T12:10:00.000Z", "reset_source": "refusal-text", "status": "open", … "attempts": 0, … "busy_since": "2026-12-09T12:15:15.235Z", …}, "note": "session busy; not interfering"}
2026-12-09T12:30:18.990Z event {"event": {… "status": "terminal", "resolution": "session-busy-without-transcript-activity", "attempts": 0, …}, "note": "terminal"}
2026-12-09T12:30:18.991Z terminal {"reason": "session-busy-without-transcript-activity", "event": "c41bbdb5-1c48-4e27-8cbf-905afdbcdb55", "kind": "five_hour_limit", …}
2026-12-09T12:30:18.992Z exit {"reason": "terminal:session-busy-without-transcript-activity"}
```
The 07:10:15Z exit has the same form (event `ae138c96-…`, `busy_since` 06:55:11.276Z,
`attempts: 0`).

`~/.claude/jobs/a88edf4a/timeline.jsonl`, the last three lines:
```
{"at":"2026-12-09T14:27:33.019Z","state":"working","detail":"applying 14 review fixes to sessions.md; checking code sites","text":""}
{"at":"2026-12-09T14:27:33.424Z","state":"blocked","detail":"You've hit your 5-hour limit · resets 5:30pm (UTC)",…}
{"at":"2026-12-09T16:19:52.988Z","state":"blocked","detail":"You've hit your 5-hour limit · resets 5:30pm (UTC)",…}
```

`~/.claude/jobs/a88edf4a/state.json`, as of 21:46Z:
```
state = blocked, tempo = blocked, inFlight = {"tasks": 0, "queued": 0, "kinds": []},
needs = "rate limited — wait and retry · You've hit your 5-hour limit · resets 5:30pm (UTC)"
```

`~/.claude/daemon.log`:
```
[2026-12-08T20:55:01.820Z] [bg] bg claimed-spare a88edf4a (fleet)      (the old daemon's last a88edf4a line)
[2026-12-09T20:31:27.441Z] … a short slash session 04fa463c, retired at 20:32:13Z (empty-quit); it did not touch a88edf4a
[2026-12-09T21:08:16.141Z] [supervisor] ─── daemon start ─── version=2.1.339 pid=508 origin=transient
[2026-12-09T21:08:16.697Z] [bg] bg adopt: adopted=0 respawned=0 dead=1
[2026-12-09T21:08:24.127Z] [bg] bg claimed-spare a88edf4a (fleet)
```

### 4.4 What the busy readings had in common

- **Not busy** on 2026-12-08 at 10:55Z, 15:55Z and 20:55Z: the watchdog could stop the session and
  resume it.
- **Busy** on 2026-12-09 at 01:55Z, 06:55Z and 12:15Z. At each of those readings:
  - the job state was `blocked`, and the transcript's last entry was the refusal, so the turn had
    ended;
  - a gate started with `run_in_background` was still running (each confirmed by its later
    completion notice: `byr182p4b`, `b955bqhu3`, `b24zu5cug`);
  - no subagent was active (all 13 subagent transcripts were checked);
  - the gate's last Monitor had already expired (06:38:34Z and 11:21:29Z), and a blocked session
    cannot start a new one.

---

## 5. Causes

### C1: the busy rule ends the watchdog before it has acted (primary; design defect)

- **The code** (`attempt_resume`, :872-879):
  - from reset + 300 s on, a session listed as `busy` gets 900 s from the first busy reading;
  - after that, the method returns a terminal reason, and `run()` exits.
- **The intent:**
  - the rule's only test is a session that the watchdog itself resumed and that then stays busy
    and silent: a stuck resume (`test_session_busy_but_silent_after_resume_ends_the_watchdog`);
  - the code never checks that a resume happened, and `ev.attempts` was 0 in both real cases;
  - so it also fires on a session that is busy for a legitimate reason *before* any resume.
- **The reality:**
  - in this workflow, hitting the limit while a gate runs is normal: all four hits on 2026-12-09
    happened while a background gate was running (§4.1);
  - a gate runs 1–4 hours, far longer than the 900 s grace;
  - meanwhile the listing said `busy` (§4.4), although the turn had ended on the refusal and the
    job state was `blocked`;
  - the rule fired at 07:10:15Z and 12:30:18Z. At 01:55Z it was 11 minutes from firing when the
    gate ended.
- **The effect:**
  - the state that triggered the rule would have resolved by itself when the gate ended;
  - its notice starts a turn: accepted after the reset; before the reset it is refused, after
    which the session is idle and the normal stop-and-resume path applies;
  - instead the watchdog ended, and every later reset went unguarded.

### C2: a terminal stop is silent and final (design defect)

- `terminal()` only writes the ledger, and then the process exits.
  - Nobody is told.
  - Nothing re-arms the watchdog, and no supervisor exists.
- The user's requirement "remain operational during quota exhaustion" holds only while the process
  runs.
- The requirement to "stop and report back" has no channel: the watchdog cannot reach the user or
  the session.
- After a terminal stop, continuation depends on the session noticing at a later turn and running
  `arm`. That needs a turn, which the limit may prevent.

### C3: the session's check missed the exit (process)

- **The check:**
  - after the 12:34Z continuation, the session checked once, at 13:21:09Z, right after the
    13:19:44Z compaction, using `status 2>&1 | tail -8`;
  - `status` prints `lock_held` and `last_exit` first and the full event list after them;
  - so the tail showed only the last event's `busy_since` and `resumes_launched: 3`, which reads
    like a live watchdog.
- **The recovery procedure:**
  - its step 2 (CHECKPOINT.md:161-171) is written for "on resumption";
  - a continuation started by a task notice inside the same conversation was not handled as a
    resumption;
  - the exit was never written where the session re-reads its state (checkpoint, summaries), and
    the summaries carried "Stage 2 … done" forward.
- **The contrast:** after the 07:10:15Z exit, the session read the tail of `watchdog.out` and the
  ledger after a compaction (07:48Z) and re-armed at 07:49:12Z.

### C4: the recoveries were credited to a native resume, which hid C1 (diagnosis)

- **What really happened:**
  - after the 01:50Z, 06:50Z and 12:10Z resets, the session carried on because a gate's
    completion notice arrived just after the reset;
  - the ledger called the first one "activity after the reset (native resume or the user)";
  - the checkpoint said the session "went on natively" in the 07:10Z case (line 642);
  - no native auto-resume fired at any of the seven resets (§7.2).
- **The consequence:**
  - the first terminal stop looked harmless and was handled by re-arming, without changing the
    rule;
  - the job-state lag was handled the same way at 09:21Z ("verified mechanism kept as is",
    line 724);
  - the last cycle broke the pattern: the gate ended at 16:19:52Z, 70 minutes before the reset,
    its notice was refused, and after the reset nothing was left to start a turn.

### C5: the development workflow makes the trigger routine (interaction)

- Gates run in the background for hours, watched by Monitors re-armed every 30 minutes
  (CHECKPOINT.md:562). A blocked session cannot re-arm a Monitor.
- Before the reset, each of these notices starts a turn that is refused:
  - a Monitor event or expiry;
  - a "still running after 1h" check-in;
  - a gate's completion.
- Each such refusal supersedes the open event, giving a new event key and a fresh `busy_since`.
  That is harmless in itself.
- But the session is never idle while a gate runs, and the gate decides when the session can move
  again.

### C6: the tests did not cover the real case (verification gap)

- In the only five-hour busy test, the busy period ends within 4 minutes.
- No test keeps the session busy past the grace before any resume.
- No test looks at what happens after a terminal stop.
- The fake CLI's `status` is a fixed value with no link to background work.
- So the 73 passing tests said nothing about this failure.

### C7: the meaning of `busy` was assumed, not verified (verification gap)

- Stage 2 listed what it could not verify (CHECKPOINT.md:31-34), but `busy` was not on the list.
- The rule assumes that `busy` means "a turn is running".
- What `busy` really means is still unknown (§7.1).

---

## 6. Latent defects found while reading the code (they did not cause this failure)

### L1: re-arming while a refusal is pending does nothing

- After a terminal stop, `cmd_arm` sets the horizon to "now" (:1036-1041).
- `register_errors` skips errors before the horizon (:772), and `check_interruption` skips activity
  before it (:953).
- So a refusal that is already waiting for its reset is never handled by the new run. The 07:49Z
  re-arm escaped this only because the session was active at that moment.
- **Consequence today:** arming the unchanged watchdog now would not resume the session for the
  14:27Z and 16:19Z refusals. It would sit idle until a new refusal appears.

### L2: entries that are not a model turn count as activity

- Every `user` or `assistant` entry counts (:478-480). That includes:
  - local slash-command records: `/effort` at 21:10:28Z wrote three `user` entries without any
    model call;
  - task-notice entries whose turn is then refused. This is harmless only because those come
    before the reset.
- A local command after a reset would resolve the open event as "native resume or the user",
  although nothing continued.

### L3: the job state lags

- `state.json` showed `blocked` during long working turns (CHECKPOINT.md:217 and 724).
- The interruption path requires `working`, so it can skip a real interruption.
- This was already recorded as a known limitation.

### L4: stopping the session ends its background work *(inference)*

- Background commands run as children of the session process, so `claude stop` would most likely
  end them. A `setsid` child would be reparented to PID 1 instead. Not verified.
- Stopping while a gate runs would kill the gate. The development's own rule is "never interrupt a
  kernel pytest; let it end" (CHECKPOINT.md:470), and kernel tests share system-wide state
  (line 517).
- So "just stop the busy session" is not a fix.

### L5: nothing survives a sandbox restart

- Everything dies with the container (a known Stage 2 limitation).
- After the restart, the new daemon reported `adopted=0 respawned=0 dead=1`: it does not respawn
  dead sessions by itself.
- After every restart a watchdog has to be re-armed, and L1 applies.

---

## 7. Environment facts established (Claude Code 2.1.339)

### 7.1 What `status: busy` in `claude agents --json --all` means: unverified

**Observations:** see §4.4.

**The likeliest reading** *(inference)*: live background work counts as busy.

**Conflicting evidence from the binary:**
- The binary has a definition for a *different* feature (`reload_plugins_refuse_if_busy_v1`, read
  only by `claude -p`): "Busy: a turn is running or still ending, a message is queued for one, a
  permission prompt taken over from an earlier process is unanswered, background work that keeps
  the session at running (an agent, a workflow and the like) is live, or an in-process teammate is
  at work; a session that only waits for a background shell command is not busy."
- So the listing may follow a different rule, or something else kept the session busy.

**Signals not yet examined:**
- the job state's `inFlight` (now `{"tasks":0,…}`; earlier values were never recorded);
- the listing's `state` field (the watchdog did not log it for the busy readings).

**Verifying this** needs a session that runs a long background command, which takes a model call.
That is outside the zero-call budget, so ask the user first.

### 7.2 No native auto-resume was observed

**Reset by reset:**

| Resets | What came after |
| --- | --- |
| 2026-12-08: 10:50Z, 15:50Z, 20:50Z | no activity until the watchdog resumed at reset + 5 min |
| 2026-12-09: 01:50Z, 06:50Z, 12:10Z | no activity until a gate's completion notice (01:59:03Z, 07:12:49Z, 12:34:26Z) |
| 2026-12-09: 17:30Z | no activity at all |

**What exists:**
- Every mention of `quota_auto_resume` or `rate-limit-options` in the transcript is the session's
  own research text.
- The binary contains the telemetry names `tengu_quota_auto_resume_setting_changed` and
  `tengu_quota_auto_resume_cancelled`, so the feature exists and is a setting.
- The Stage 2 research (2026-12-08, from the binary's strings) recorded that it is cancelled when
  the session moves to the background. This was not re-checked here.

**Treat it as absent** for daemon-hosted background sessions unless proven otherwise.

**The daemon doesn't retry either:** during the whole wait, its log has no line for the session.

### 7.3 What starts a turn in a blocked background session

- **Task notices:**
  - a background command finishing;
  - "still running after 1h, with no new output for 1h" check-ins;
  - Monitor events and expiries;
  - a subagent finishing or failing.
- **The user**, by attaching and typing.
- **`claude --bg --resume`** (stop the session first, or it starts a copy).

Before the reset, each of these turns is refused and adds a new error entry.

### 7.4 A blocked session is not retired as idle

- The log has no `bg retire a88edf4a` line for the whole 6 h 40 min it was blocked. Elsewhere the
  idle stop came after about 90 minutes (`bg retire e0997ac9: idle-prompt, idle 91m`).
- So after a long wait the session is still running, and a resume must stop it first.

### 7.5 Subagents fail on the same limit

- They end early ("Agent terminated early due to an API error … HTTP 429").
- The notice says to message the agent again after the reset.

### 7.6 Reset instants

- The refusal text gives a display time in UTC.
- Every reset seen fell on a 10-minute boundary, exactly 5 h after the 10-minute slot of the first
  accepted request after the previous reset. That held in six of six cases:

  | First accepted request | Next reset |
  | --- | --- |
  | 2026-12-08 10:55:15Z | 15:50Z |
  | 2026-12-08 15:55:23Z | 20:50Z |
  | 2026-12-08 20:55:01Z | 2026-12-09 01:50Z |
  | 2026-12-09 01:59:03Z | 06:50Z |
  | 2026-12-09 07:12:49Z | 12:10Z |
  | 2026-12-09 12:34:26Z | 17:30Z |

- Resets therefore drift; there is no fixed grid. Use the refusal text or the API's `resetsAt`.

---

## 8. What a fix must address (requirements, not a design)

1. **Don't end continuation on a state that can clear by itself.**
   - "Busy after the reset" must mean "keep waiting and look again".
   - Any limit on that wait must rest on evidence that something is really stuck, not on a fixed
     15 minutes.
   - Loop protection (refusals right after resumes, attempt and resume budgets) must stay.
2. **Tell "a turn is running" apart from "background work is live"**, using signals verified on
   the installed version (§7.1).
   - Never stop a session while background work is live (L4).
   - Once that work settles, the normal path handles the session, whether it is idle or refused.
3. **Make every terminal stop visible where the session's recovery step looks**, for example in the
   checkpoint, so that "stop and report back" means something.
   - Decide explicitly whether anything may restart the watchdog afterwards.
4. **Make re-arming work while a refusal is pending** (L1), including right after a sandbox restart
   (L5).
5. **Count only evidence of a model turn as activity** (L2).
   - Record what actually caused each recovery: the watchdog, a task notice (with its id), the
     user, or a native resume.
   - Never write "native" by default (C4).
6. **On the session side:**
   - test `lock_held` and `last_exit` explicitly, never through `tail` or `head`;
   - do it on every turn that follows a refusal or a compaction, not only on formal resumptions;
   - record every terminal stop in the checkpoint (C3).
7. **Tests to add:**
   - (a) a limit hit during a background gate that outlasts the grace and ends after the reset:
     the watchdog stays armed and the session continues;
   - (b) the same gate ending before the reset: its notice is refused, and the watchdog resumes
     after the reset;
   - (c) re-arming while a refusal is pending: the session is resumed after the reset;
   - (d) a local command after the reset does not resolve the event;
   - (e) a terminal stop is detected by the session-side check;
   - (f) the fake listing models background work as the real CLI does, once that is verified.
8. **Re-verify environment facts after the user's sandbox package upgrade.** Only
   `claude --version` (still 2.1.339) was checked for this note.

---

## 9. State at the time of writing (2026-12-09, about 21:46Z)

**Watchdog:** not running, so the lock is free. The ledger's last record is the 12:30:18Z exit.
Resumes used: 3 of 24.

**Session `a88edf4a`:**
- It has been loaded in the new daemon since 21:08:24Z and is idle at its prompt. It is
  *running*, so `claude --bg --resume` now would start a copy.
- The job state still says `blocked` ("resets 5:30pm (UTC)"), with `inFlight` 0.
- The transcript's last entry is the 21:10:28Z `/effort`. No development turn has run since
  14:27:33Z.

**Checkpoint:** `state: RUNNING`, last written at 14:23:38Z. The interrupted turn was applying 14
review fixes to `.tmp/r1a/drafts/docs/sessions.md`.

**Left unprocessed by the limit:**
- the Phase 8 full-matrix gate's result: completed with exit code 0 at 16:19:52Z, log
  `.tmp/r1a/runs/p8-gate-20261209T130442Z.log`;
- the failed and unfinished subagent "Draft the plan's deviation list" (`a662c546398067cdb`).

**Repositories:**
- Until this note's commit, the original (`/home/albusxiao/orbital`) was at `3b3ab85` on
  `dev/advance`, in step with `origin/dev/advance`.
- The clone's `dev/advance` is 200 commits ahead of `3b3ab85`, unpushed, with Phase 8's 9 files
  changed but not committed.
- This note's commit exists only in the original. The clone's history therefore no longer contains
  the original's tip, and delivery has to integrate this commit.

**Environment:** Claude Code 2.1.339.

---

## 10. How to re-check the evidence (read-only)

These commands take no lock. `watchdog.py status` and `plan` would take it or list sessions.

```
# Arming, start, resume and exit history
python3 -I -c "
import json,sys
for l in open(sys.argv[1]):
    r=json.loads(l)
    if r['ev'] in ('armed','start','terminal','exit','resume-ok'): print(r['t'], r['ev'], r.get('reason') or r.get('by') or r.get('pid') or r.get('nonce'))
" /home/agent/orbital-clone/.tmp/devsession/watchdog/ledger.jsonl

# Is a watchdog process running?
ps -eo pid,lstart,args | grep '[w]atchdog.py' || echo "no watchdog process"

# Refusals in the transcript
python3 -I -c "
import json,sys
for l in open(sys.argv[1],'rb'):
    if b'isApiErrorMessage' not in l: continue
    d=json.loads(l)
    if d.get('isApiErrorMessage') and not d.get('isSidechain'):
        c=d['message']['content']; t=c[0].get('text','') if isinstance(c,list) and c else str(c)
        print(d['timestamp'], t[:70])
" /home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl

# Job state and timeline
tail -n 5 /home/agent/.claude/jobs/a88edf4a/timeline.jsonl
```

---

## 11. Constraints any fix must respect

- **CONSTRICTION.md** (in the root of both the original repository and the clone) binds all work.
  It overrides prompts and plans:
  - temporary files go only under `.tmp/` beneath the project root, and are never removed;
  - never use `git config`, `push`, `branch`, `checkout` or `switch`;
  - `git reset` only with explicit permission;
  - on a conflict, stop and report.
- **Where work happens:**
  - develop only in the clone `/home/agent/orbital-clone`;
  - the original checkout is written only for the final delivery push and for what the user
    directs explicitly, such as this note.
- **Settings:**
  - don't change user-level Claude Code settings; that includes workspace trust in
    `~/.claude.json`;
  - background sessions need a trusted cwd, and `/home/albusxiao/orbital` is trusted.
- **Usage limits:**
  - don't circumvent them;
  - the one authorized probe call has been used.
- **Running gates:**
  - never interrupt a running kernel pytest or gate (CHECKPOINT.md:470);
  - never run kernel tests while a kernel gate runs (line 517).
- **What the development session learns:** only what the header allows, through memories the user
  requests. This note's details are not to be placed in the clone.
- **Scope:** the user explicitly deferred fixing the watchdog to a separate, later step. Tracking
  this note in the original repository is the only change of the step that wrote it.
