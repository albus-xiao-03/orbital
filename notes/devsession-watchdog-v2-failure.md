# Development-session continuation watchdog, version 2: failure note for 2026-12-11 (no resume after the 20:50Z reset)

A separate investigation session (Claude Code background job `654de704`) wrote this note on
2026-12-11 at about 23:25Z, at the user's request and before any fix. The same session wrote
version 2 of the watchdog on 2026-12-09 and the memory that told the development session how to use
it (§3.10).

- **Where it lives.** The user decided on 2026-12-09 that a watchdog failure note is not a
  temporary file. Like the first note, this one is tracked in the original repository
  (`/home/albusxiao/orbital`, branch `dev/advance`) under `notes/`. This step does not place it in
  the development clone.
- **The first note.** `notes/devsession-watchdog-failure.md` (commit `ae28f74`) records version 1's
  failure of 2026-12-09. Version 2 was written to fix that failure. This note is self-contained: it
  repeats what it needs from the first one.
- **Who may know what.** For the first failure, the user directed that the development session
  learn only four things, through memories the user requests: that the failure happened, that it
  was fixed separately, that the note exists, and that committing the note changed the original
  repository. This step writes no memory. What the session learns about this failure is the user's
  decision.
- **What else changed.** Nothing. The watchdog (still running and still waiting), its ledger and
  tests, the checkpoint, the development session and the memories are exactly as the failure left
  them.

Conventions in this note:
- All times are UTC. A time without a date is on 2026-12-11.
- "The session" means the development session `a88edf4a-48bd-428d-b2b3-3f1cb5195051`.
- "The watchdog" or "version 2" means `/home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py`
  with `VERSION = "2"`, an untracked temporary harness in the development clone. "Version 1" is its
  predecessor, kept read-only in `watchdog/v1/`.
- `watchdog.py:N` means a line of version 2 as it was when this note was written (sha256 in §3).
- "The alarm" means the session's background command `blgo83ia5` (§4.2).
- Statements marked *(inference)* were not verified directly.

Contents: §0 summary · §1 context · §2 objective · §3 implementation · §4 evidence · §5 causes ·
§6 latent defects found on the way · §7 environment facts established · §8 what a fix must address ·
§9 state at the time of writing · §10 how to re-check · §11 constraints on any fix.

---

## 0. Summary

**What failed.**
- The session hit the five-hour usage limit at 19:42:57Z, in the middle of a turn ("resets 8:50pm
  (UTC)"). A check-in about a background command started another turn at 19:43:19Z, and it was
  refused at 19:43:20Z.
- The limit reset at 20:50Z. Nothing has resumed the session since. At the time of writing (about
  23:25Z) it is still waiting at its prompt.
- The watchdog did not crash, stop or miss anything. It is running (pid 1080902), it registered
  the refusal, and it read the reset time correctly. It *decided* to wait, and it will keep
  waiting.

**Why.**
1. **Version 2 waits for background work with no limit** (`watchdog.py:1110-1112`). It never stops
   a session while a background command of the session runs. It waits for that command to end,
   on the assumption that "background work ends with a task notification, which starts a turn"
   (`watchdog.py:30-33`).
2. **The session has a background command that never ends.** At 12:23:29Z, after the disk had
   filled up, the session started a disk-space alarm in the background:
   `until [ <free MB> -lt 700 ]; do sleep 30; done; echo "LOW DISK at …"`. It ends only if free
   space falls below 700 MB. Free space has stayed near 1,100 MB, so the alarm loops `sleep 30`
   forever, and the watchdog waits forever.
3. **Nothing else starts a turn.**
   - The alarm never completes, so no completion notice comes.
   - No check-in has come since 19:43:19Z.
   - The alarm keeps the session listed `busy`, so the daemon never retires it as idle.
4. **The wait is silent.** `check` keeps exiting 0 ("ARMED …; waiting since 20:55:24Z: background
   work in progress"). The only escalation is an attention flag after 6 h, due at 02:55Z on
   2026-12-12, and it changes nothing but `check`'s exit status.
5. **It was designed and tested that way.**
   - Version 2 followed the first note's requirements literally: "never stop a session while
     background work is live", with no fixed limit. Those requirements assumed that background
     work settles.
   - A test (`test_a_long_wait_is_flagged_for_attention`) even runs background work that never
     ends, and asserts that the watchdog only waits and raises the flag.
6. **The session was told to rely on that wait.** The memory written for it after the fix says
   the watchdog "never stops the session while a background command of the session runs; it waits
   for it to end". Nothing warns that a background command that never ends blocks continuation.

**A near miss earlier the same day.**
- The alarm was already running at the 15:30Z reset. The watchdog waited then too, on two
  background commands: a gate and the alarm.
- The gate finished at 16:06:06Z. Its completion notice started an accepted turn, and the session
  went on.
- So the defect stayed hidden because a gate happened to end, the same masking pattern as in the
  first failure.

**Not the cause:**
- the watchdog process: alive since 2026-12-10T23:26:28Z, no `step-error`, no CLI failure;
- error detection (all 8 API errors since the arming are in the ledger) and reset parsing (20:50:00Z
  from the refusal text);
- the resume mechanism: it resumed the session twice that day, at 05:35Z and 10:35Z;
- the resume budget (5 of 24 used), the Claude Code version (2.1.339, binary unchanged), the
  sandbox (no restart) and the disk (1.1 GB free; the watchdog's writes work).

**Version 1 and version 2 failed on the same question**, what to do while the session is listed
`busy` because of background work after a reset, from opposite ends:

| | Version 1 (failed 2026-12-09) | Version 2 (failed 2026-12-11) |
| --- | --- | --- |
| A busy session after the reset | gave up after 15 min: terminal, the process exits | waits, with no limit, while any background command runs |
| What was left | no watchdog at the next reset | a live watchdog that never acts |
| What hid it | gates that happened to finish just after resets | a gate that happened to finish just after the 15:30Z reset |

---

## 1. Context

### 1.1 Identifiers and paths

| Item | Value |
| --- | --- |
| Development session | `a88edf4a-48bd-428d-b2b3-3f1cb5195051`, short `a88edf4a`: a Claude Code background job named "complete r1a-r4 plans", created 2026-12-08T02:30:18Z |
| Saved launch options (job `respawnFlags`) | `--agent claude --effort max --permission-mode bypassPermissions` |
| Launch cwd | `/home/albusxiao/orbital`: the original checkout (this note's repository), a trusted workspace |
| Workspace | `/home/agent/orbital-clone`: the local-only clone on branch `dev/advance`, where all development happens |
| Checkpoint | `/home/agent/orbital-clone/.tmp/devsession/CHECKPOINT.md`: append-only, with a `state:` line (line 6) |
| Watchdog directory | `/home/agent/orbital-clone/.tmp/devsession/watchdog/`: `watchdog.py`, `ledger.jsonl`, `watchdog.out`, `watchdog.lock`, `stop-requests/`, `tests/`, `v1/`, `probe-20261208T040531Z/` |
| Transcript | `/home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl` (342 MB at the time of writing) |
| Job state | `/home/agent/.claude/jobs/a88edf4a/state.json` |
| Output of background commands | `/tmp/claude-1000/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051/tasks/<task-id>.output` |
| Daemon log | `/home/agent/.claude/daemon.log` |
| Claude Code | 2.1.339: binary `/home/agent/.local/share/claude/versions/2.1.339` (sha256 `d75a18d2410ad9e4…`, unchanged since 2026-12-07), launcher `/home/agent/.local/bin/claude` |
| First failure note | `notes/devsession-watchdog-failure.md`, commit `ae28f74` |

### 1.2 How the session runs, how the limit shows, and what starts a turn

**Hosting.**
- A daemon (`claude daemon run --origin transient`) hosts each background session as
  `claude bg-pty-host … -- <binary> --bg-spare`. The session's own process is that
  `claude bg-spare` (pid 1355193 at the time of writing).
- The daemon exits about 5 s after its last session settles, if no client is connected
  (05:06:46Z: "idle 5s with no clients — exiting"). `claude --bg --resume` starts it again
  ("Starting background service…", 05:35:03Z).
- The daemon retires an *idle* session after about an hour at its prompt (05:06:41Z:
  `bg retire a88edf4a: idle-prompt, idle 61m`). It does not retire a `busy` one (§7.4).

**A refused request.**
- The transcript gets an `assistant` row with `isApiErrorMessage: true`, `error: "rate_limit"`,
  model `<synthetic>` and the text `You've hit your 5-hour limit · resets <h[:mm]>am|pm (UTC)`.
- The job state becomes `blocked`, with `needs: "rate limited — wait and retry · …"`.
- The turn ends, and the session waits at its prompt.

**What starts a turn.**
- A task notification:
  - a background command finishing;
  - a check-in about a long background command ("still running after …", §7.3);
  - a Monitor event;
  - a subagent finishing.
- The user, by attaching and typing.
- `claude --bg --resume <full-id> <prompt>`:
  - on a *stopped* session it wakes the session under the same id, with its saved options;
  - on a *running* one it starts a copy with a new id. So a running session must be stopped first
    (`claude stop <short>`), and stopping it ends its background commands *(inference; L4)*.
- Before the reset each such turn is refused and adds an error row. After the reset it is
  accepted.

**Background commands in this workflow.**
- Gates (full test matrices on three interpreters, 1–4 h each) run as Bash commands with
  `run_in_background: true`.
- The session also runs helper commands in the background, for example log watchers tied to a
  gate. Since 12:23:29Z it has also run the alarm, which has no end of its own.
- Each background command runs in a Bash-tool shell under the session process and is counted in
  the job state's `inFlight` (§7.1).

### 1.3 History of the watchdog

| When | What |
| --- | --- |
| 2026-12-08 04:10:41Z | Version 1 armed (pid 49263) |
| 2026-12-09 07:10:15Z and 12:30:18Z | Version 1 ended itself on a busy session (`session-busy-without-transcript-activity`); nothing resumed the session after the 17:30Z reset (first note) |
| 2026-12-09 | Version 2 written and tested by the investigation session `654de704`; version 1 kept in `v1/` |
| 2026-12-10 03:23Z | Memory `orbital-watchdog-fix` written for the development session at the user's request (§3.10) |
| 2026-12-10 03:33:19Z | Version 2 armed by the session (pid 4899), "re-armed at the user's request on 2026-12-10" |
| 2026-12-10 22:08:05Z | Stop requested by the session at R1a's delivery ("continuation no longer needed"); the run exited at 22:08:24Z with `stop-requested` |
| 2026-12-10 23:26:28Z | Version 2 re-armed for R2–R4 (pid 1080902), horizon kept at 03:33:19Z; still running at the time of writing |

---

## 2. Objective of the watchdog

**The user's requirements.** The user's start call for the session (the job's `intent`, "Stage 2 —
Automatic Session Continuation") requires the following.

- **Step 5:** identify the actual reset time of the current five-hour limit.
- **Step 6:** establish an automatic continuation mechanism that resumes the **same** Claude Code
  session after the five-hour limit resets. Use a native mechanism if it is reliable; otherwise use
  an independent shell watchdog subprocess. The mechanism must:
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
  "Do not claim that automatic continuation is operational unless the relevant behavior has been
  verified. Report any limitations that cannot be verified without an actual quota exhaustion
  event."
- **Stage 3, steps 10–13:**
  - on reaching the limit, let the mechanism resume the same session after the actual reset;
  - on resumption, reconcile the workspace with the checkpoint, identify the latest actual reset
    time, and rearm or verify the mechanism;
  - "If an interruption cannot be safely or reliably recovered from, stop and report back rather
    than entering an uncontrolled restart loop."
- **Stage 4:** terminate the mechanism at delivery.
- **General:** work continuously across five-hour cycles, and never circumvent usage limits.

Stage 2 (2026-12-08) chose an independent watchdog because the native auto-resume was unverified
in a daemon-hosted session. No native auto-resume was ever observed (first note, §7.2).

**What version 2 was meant to add.** These come from the first note's §8 and the memory given to
the session:
- continue the session after **every** five-hour reset, and never end continuation on a state that
  clears by itself;
- never stop a session while background work is live, because stopping it would kill a running
  gate;
- make a terminal stop visible (`check`), and let re-arming pick up a refusal that still waits for
  its reset;
- count only model responses as the session going on, and name what started each continuation;
- let development rely on it without attention: "Rely on it and continue development. Don't
  investigate, change or work around the watchdog" (memory, §3.10).

---

## 3. Current implementation (version 2, unchanged since 2026-12-09T22:58:35Z)

**Files**, relative to the watchdog directory:
- `watchdog.py`: `VERSION = "2"`, 1606 lines, standard library only,
  sha256 `bc64fb5a4a583d5832b0b55c9c037cdb707370f4937e42533f7764ba0e6a46aa`.
- `tests/test_watchdog.py`: 1102 lines, 97 tests,
  sha256 `1a664df670dd56391cb73aa396ef5de1d43f6364e2e9bbd3e5af464c88e3de1c`.
- The fake CLI `tests/fake_claude.py`,
  sha256 `5c90343d819b0b98190b1439d505a1f931e1c2771e3212bee6895f6c7ac63a0f`.
- Live checks: `tests/live_busy_probe.py` (output in `tests/live3-20261209T223630Z/`) and
  `tests/live_observe_check.py` (output in `tests/live4-20261209T230516Z/`).
- Version 1, read-only: `v1/watchdog.py.v1` (sha256 `a60cbe4eefa2d3fe…`), `v1/test_watchdog.py.v1`,
  `v1/fake_claude.py.v1`.

**Footprint.**
- It writes only in its own directory (plus whatever `claude` itself writes), and it never reads
  credentials.
- It makes no model call except the one-time `probe-reset`, which was used on 2026-12-08.

### 3.1 Process model

**`arm --by <who>`** (`cmd_arm`, :1403-1431):
- If the lock is held, it prints `{"armed": true, "already": true, …}` and changes nothing.
- Otherwise it appends an `armed` record (horizon, `version`) and spawns `python3 -I watchdog.py run`
  detached: a new session, stdin `/dev/null`, output appended to `watchdog.out`, and the environment
  from `clean_env()`.
- It then confirms the `start` record.

**`run`** (`cmd_run`, :1375-1400):
- It holds `flock` on `watchdog.lock`, so a second instance exits with status 3.
- SIGTERM or SIGINT records `signal` and ends the run. SIGHUP is ignored.
- It runs `step()` every 30 s (`poll_seconds`).

**When it ends:**
- its lifetime exceeds 168 h (terminal `lifetime-exceeded`);
- the checkpoint's `state:` is DELIVERED or FAILED;
- a stop request is newer than the start;
- or any terminal reason. Nothing restarts it.

### 3.2 What it reads

**The transcript**, incrementally in 8 MiB chunks (`Transcript`, :552-672). It reads the main
thread only, and only rows with a `timestamp`.
- Local-command rows are skipped: `user` rows with `isMeta`, `rowSource` local or harness, or a
  command prefix.
- API-error rows become *errors*.
- An `assistant` row from a real model (not `<synthetic>`, not an error) is a *model response*.
- `user` prompts are recorded with their origin: a watchdog nonce, a task notification or a typed
  prompt.
- `last_any` (:617) is the newest timestamp of **any** other row.

**Other inputs:**
- `claude agents --json --all`: the session's entries. *Alive* means `/proc/<pid>/cmdline`
  contains "claude".
- `/proc`: the descendants of the session's pid. A *Bash-tool shell* is one whose command line
  contains `/.claude/shell-snapshots/snapshot-` (`bash_shells`, :323).
- The job state: `inFlight.tasks`, `inFlight.kinds`, `state` and `respawnFlags`.
- The checkpoint's `state:` line, `stop-requests/*.req`, and the daemon log.
- Reset-time sources: the refusal text, the probe result, the usage cache and `claude logs`.

### 3.3 Main loop (`step`, :972-991)

1. Check the lifetime, the checkpoint and stop requests.
2. Poll the transcript.
3. Once per run, adopt the newest API error even if it is older than the horizon
   (`adopt_pending`, :1023-1038). This applies only if no model response followed it and it is a
   five-hour or transient error.
4. Register new API errors at or after the horizon. Each newer error supersedes older open events.
5. Handle the newest open event. If none is open and the checkpoint says RUNNING, run the
   interruption check (:1265-1295).

### 3.4 The five-hour path (`handle`, :1080-1106)

- If a model response came after `max(refusal + 1 s, reset)`, resolve the event ("went on after
  the reset: …", naming what started that turn).
- Before `reset + 300 s` (`native_grace_seconds`), do nothing.
- Otherwise, call `attempt_resume`.

### 3.5 `attempt_resume` (:1149-1250)

1. **Limits:**
   - 3 attempts per event (terminal `resume-attempts-exhausted`);
   - 24 resumes in all (`resume-budget-exhausted`);
   - at least 10 min between resumes;
   - and the event's `next_try_at`.
2. List the session. If more than one instance runs, stop (terminal `duplicate-instances-running`).
3. **If the session is running, `observe()` it (:882-896) and ask `wait_reason()` (§3.6).** If
   there is a reason, record the wait (`note_wait`), look again in 2 min, and **return without
   acting** (:1168-1174):

   ```python
           if running:
               obs = self.observe(running[0])
               wait = self.wait_reason(ev, obs, now)
               if wait is not None:
                   self.note_wait(ev, now, wait, obs)
                   ev.next_try_at = now + dt.timedelta(seconds=self.cfg["wait_poll_seconds"])
                   return None
   ```

4. **If nothing is in progress:**
   - poll once more, and resolve the event if a model response has come;
   - otherwise run `claude stop <short>` and wait up to 120 s until the session is gone.
5. **Launch:**
   - poll again, then launch `claude --bg --resume <full-id> <prompt>` with a nonce marker;
   - verify the marker in the transcript within 300 s (`resume-ok`), or back off and retry;
   - stop any copy that the CLI reports.

**The prompt:** "[orbital-watchdog resume <nonce>] This message was sent automatically by this
session's continuation watchdog (…), not by the user. Reason: <reason>. Continue the previously
instructed ORBITAL development workflow: read <checkpoint>, reconcile the workspace with it,
identify the latest actual reset time (watchdog ledger: …), check the watchdog with
`… watchdog.py check` (exit status 0: armed; otherwise re-arm it with its `arm` command after
reading the reason it prints), then continue from the first unfinished item without redoing
completed stages."

### 3.6 Waiting: the rule at the centre of this failure

`wait_reason` (`watchdog.py:1108-1129`), verbatim:

```python
    def wait_reason(self, ev: Event, obs: dict[str, Any], now: dt.datetime) -> str | None:
        """Why a running session must not be stopped now, or None when nothing is in progress."""
        if obs["shells"] or (obs["inflight_tasks"] or 0) > 0:
            ev.busy_since = None
            return "background work in progress"
        if obs["status"] != "busy":
            ev.busy_since = None
            return None
        stuck = dt.timedelta(seconds=self.cfg["stuck_busy_seconds"])
        since = max(self.after_point(ev), ev.last_launch_at or self.after_point(ev))
        last = self.tr.last_any
        if last is not None and last > since and now - last < stuck:
            ev.busy_since = None
            return "a turn is in progress"
        if obs["inflight_tasks"] is None and ev.attempts == 0:
            ev.busy_since = None
            return "listed busy; background work cannot be ruled out (no job state inFlight)"
        if ev.busy_since is None:
            ev.busy_since = now
        if now - ev.busy_since < stuck:
            return "listed busy with nothing in progress"
        return None
```

- **The first branch decides this failure.** One Bash-tool shell or one in-flight task, of any
  kind and any age, means "wait", every time it is asked, without end.
- That branch also clears `busy_since`, so the 30-minute "stuck" rule further down can never start.
- The third branch ("background work cannot be ruled out") is unbounded in the same way when the
  job state has no `inFlight` (L1).

**`note_wait`** (:1131-1147):
- It writes a `waiting` ledger record when the reason changes, and every 30 min
  (`wait_note_seconds`).
- After 6 h (`attention_after_seconds`) it sets `attention_at` once.
- **Nothing else changes:** it takes no action and sends no notice to anyone.

**The design, as the module docstring states it** (`watchdog.py:30-39`), verbatim:

> Waiting. A running session is never stopped while work is in progress in it: background work
> (the job state's inFlight tasks, or Bash-tool shells under the session process) or a turn in
> progress (listed busy, and its transcript written to lately). The watchdog then waits as long as
> it takes and looks again; background work ends with a task notification, which starts a turn.
> Verified live on 2.1.339: a session whose turn has ended while a background command of its own
> runs is listed `busy`, its job state shows inFlight tasks 1 (local_bash), and the command runs
> in a Bash-tool shell (`.../shell-snapshots/snapshot-...`) under the session process. A session
> listed busy with nothing in progress for `stuck_busy_seconds` is stuck: it is stopped and resumed
> like an idle one, which counts as an attempt. A wait longer than `attention_after_seconds` is
> flagged for attention; nothing else changes.

### 3.7 What `check`, `status` and `plan` show

- **`check`** (`verdict`, :1336-1370) prints one line. Its exit status:
  - 0 when a run is alive; the line adds the open event, its reset and any wait reason;
  - 1 when no run is alive;
  - 2 when a run is alive but flagged (`attention_at` is set) or runs another version.
- **During this failure** `check` has printed this, with exit status 0:
  `ARMED: pid 1080902, version 2, running since 2026-12-10T23:26:28.553Z; open five_hour_limit event of 2026-12-11T19:43:20.559Z, reset 2026-12-11T20:50:00.000Z; waiting since 2026-12-11T20:55:24.745Z: background work in progress`.
- **`status`** (JSON that starts and ends with that line) and **`plan`** (a dry run of one step)
  show the same decision.

### 3.8 Configuration (`DEFAULTS`, :86-129; no config file in use)

| Setting | Value |
| --- | --- |
| `poll_seconds` | 30 |
| `native_grace_seconds` | 300 |
| `max_attempts_per_event` | 3 |
| `max_resumes_total` | 24 |
| `min_resume_interval_seconds` | 600 |
| `max_lifetime_hours` | 168 |
| `stuck_busy_seconds` | 1800 |
| `wait_poll_seconds` | 120 |
| `wait_note_seconds` | 1800 |
| `attention_after_seconds` | 21600 (6 h) |
| `shell_marker` | `/.claude/shell-snapshots/snapshot-` |
| `resume_flags` | none: `--bg --resume` re-applies the saved options by itself |

### 3.9 Tests (97 offline tests, all passing on 2026-12-09)

**The fake CLI** lists a session as `busy` while it has background work, as verified live.

**The waiting tests and what they assert:**
- `test_gate_outlasting_any_grace_keeps_the_watchdog_waiting_until_its_notice`: background work
  outlasts the reset by 2.5 h, and the watchdog must not act. Then the gate ends, and its accepted
  notice resolves the event.
- `test_gate_ending_before_the_reset_gets_a_resume_after_it`: the gate ends before the reset, and
  the watchdog resumes the session after it.
- `test_a_development_day_with_gates_keeps_one_watchdog_through_both_cycles`: both of the above in
  one run.
- `test_a_real_bash_tool_shell_under_the_session_is_background_work`: a real process carrying the
  shell marker is detected and waited for. Once it is killed, the watchdog stops and resumes the
  session.
- **`test_a_long_wait_is_flagged_for_attention`:**
  - its background work **never ends** (the attention threshold is lowered to 1 h);
  - the watchdog keeps waiting for 190 min without acting, sets the flag, and `check` exits 2;
  - *this test encodes the failure as the intended behaviour.*
- `test_busy_without_a_readable_job_state_is_never_treated_as_stuck`: the watchdog waits 300 min
  without acting.

**What no test asks:** whether the session continues, within some bound, while a background
command never ends.

**The live checks** (2026-12-09, no model call) used background commands that ended within
minutes:
- `live3` verified the busy semantics;
- `live4` ran version 2's own `observe()` against a real 75-second `sleep`.

**A correction:** the investigation session's report to the user of 2026-12-11 said that no test
had a background command that never ends. That was wrong: `test_a_long_wait_is_flagged_for_attention`
has one, and asserts the wait.

### 3.10 What the session was told

The memory `orbital-watchdog-fix` was written at the user's request on 2026-12-10 at 03:23Z, after
the fix. These are verbatim excerpts:
- "Rely on it and continue development. Don't investigate, change or work around the watchdog, and
  spend no effort on the failure."
- "`… watchdog.py check` prints one line, and its exit status is the answer: 0: armed. 1: not
  armed. … 2: armed but flagged; the line says why. Carry on, and mention it in your next report."
- "Run `check` after re-arming, after a compaction, and on the first turn after a usage-limit
  refusal."
- "Background gates may run through a usage limit: the watchdog never stops the session while a
  background command of the session runs; it waits for it to end."

Nothing in it says that a background command that never ends blocks continuation.

---

## 4. Evidence

### 4.1 Every event of version 2

From `ledger.jsonl`, records 51–93:

| Refusal or error | Kind and reset | What the watchdog did | Outcome |
| --- | --- | --- | --- |
| none on 2026-12-10 | — | armed 03:33:19Z; stopped on request 22:08:24Z; re-armed 23:26:28Z | — |
| 04:06:00Z | five-hour, reset 05:30Z | the daemon had retired the idle session (05:06:41Z) and exited, so it resumed the stopped session at 05:35:02Z | `resume-ok` 05:35:08Z |
| 07:18:51Z | server failure ("Connection lost mid-response") | waited for the transient backoff | went on by itself at 07:19:45Z, in a turn started by a check-in about the gate `bncf0420w` |
| 09:38:01Z | five-hour, reset 10:30Z | session idle with nothing in progress: stopped it at 10:35:11Z and resumed it | `resume-ok` 10:35:17Z |
| 13:52:53Z, 13:53:20Z, 14:53:20Z | five-hour, reset 15:30Z (the last two on check-in turns) | 15:35:19Z: **waiting, "background work in progress"** (2 shells, `inFlight` 2) | the gate `bd2uzqjib` completed at 16:06:06Z; its notice's turn was accepted; resolved 16:06:52Z |
| **19:42:57Z, 19:43:20Z** | five-hour, reset **20:50Z** (the second on the alarm's check-in turn) | **20:55:24Z: waiting, "background work in progress"** (1 shell, `inFlight` 1) | **still waiting at 23:21Z**; `waiting` records at 20:55:24, 21:25:27, 21:55:29, 22:25:32 and 22:55:35Z |

The table holds every API error in the transcript's main thread since the arming (8 rows), so the
watchdog missed none.

### 4.2 The failure, step by step

| Time | What happened | Source |
| --- | --- | --- |
| 12:16Z | The root volume (a 20 GB overlay holding the clone, `.tmp/` and `/tmp`) filled up, and the running Phase 2 gate became invalid | checkpoint entry "2026-12-11T12:32:00Z" |
| 12:23:19Z | The session re-ran the Phase 2 gate in the background (task `bd2uzqjib`) | the same entry; check-ins |
| **12:23:29.048Z** | **The session started the alarm** (task `blgo83ia5`), quoted below | transcript |
| 12:32Z–12:35Z | The session's checkpoint entry records the alarm as a standing alert ("A background alert (task blgo83ia5) fires if free space drops below 700 MB"). It sets a rule: start no gate or mutation suite with less than 1.5 GB free. Freeing more space is the user's decision, so it asked the user (12:35Z) | checkpoint entry "2026-12-11T12:32:00Z"; later entries ("asked 12:35Z") |
| 13:52:53Z–14:53:20Z | Five-hour refusals (reset 15:30Z); check-ins about the gate started two of those turns | transcript; ledger 71–75 |
| 15:35:19Z | The watchdog waits: 2 shells (the gate and the alarm), `inFlight` 2 | ledger 76–77 |
| 16:06:06Z | The gate completed; its notice started an accepted turn; the event was resolved at 16:06:52Z | ledger 80 |
| 16:06Z–19:42Z | Development went on: Phase 2's commits, then R2 Phase 4 drafting. Gates paused at 16:12Z with 1,224 MB free (under 1.5 GB); 1,109 MB were free at 19:20Z. The session ran `check` 12 times between 16:09Z and 19:41:30Z, the last 87 s before the refusal. It always got "ARMED: pid 1080902, version 2, running since 2026-12-10T23:26:28.553Z; no open event" | checkpoint; transcript (tool results) |
| **19:42:57.270Z** | Five-hour refusal in the middle of a turn, after a tool result: "You've hit your 5-hour limit · resets 8:50pm (UTC)" | transcript |
| 19:43:19.875Z | A check-in about the alarm: "Background command "Alert when root-volume free space drops below 700 MB" is still running after 7h 20m, with no new output for 7h 20m" | transcript |
| 19:43:20.559Z | That turn was refused too. The job state: `blocked`, with `inFlight` `{"tasks": 1, "kinds": ["local_bash"]}` | transcript; job state (updated 19:43:20.572Z) |
| 20:50:00Z | The reset | refusal text |
| **20:55:24Z** | The watchdog's `wait_reason` returned "background work in progress". It recorded the wait and has checked again every 2 min since | ledger 84–85 |
| 22:12:56.946Z | A system `away_summary` row (an automatic recap), which is not a turn | transcript |
| 23:21Z | Still waiting. No model response since 19:42:56.904Z | `check`; transcript |

**The alarm's launch** (transcript, 12:23:29.048Z), verbatim:

```
Bash {"command": "until [ \"$(df -m --output=avail / | tail -1 | tr -d ' ')\" -lt 700 ]; do sleep 30; done; echo \"LOW DISK at $(date -u +%H:%M:%SZ): $(df -h / | tail -1)\"", "description": "Alert when root-volume free space drops below 700 MB", "run_in_background": true}

result: Command running in background with ID: blgo83ia5. Output is being written to: /tmp/claude-1000/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051/tasks/blgo83ia5.output. You will be notified when it completes — do not poll that file or sleep while waiting. …
```

### 4.3 Excerpts

**Ledger 85**, one `waiting` record (the others repeat it every 30 min), abridged and with its
fields reordered:

```
{"t": "2026-12-11T20:55:24.930Z", "ev": "waiting", "event": "57b56565-bd8b-4910-b630-28d18cce88f9",
 "reason": "background work in progress", "since": "2026-12-11T20:55:24.745Z", "attention": false,
 "observed": {"pid": 1355193, "status": "busy", "state": "blocked", "shells": 1,
              "inflight_tasks": 1, "inflight_kinds": ["local_bash"], "job_state": "blocked",
              "shell_cmds": ["/bin/bash -c source /home/agent/.claude/shell-snapshots/snapshot-bash-1796985323454-qi8tbx.sh 2>/dev/null || true && # ORBITAL development environment …"]}}
```

**The session's process tree** (from `/proc`, 23:20Z):

```
1355193  claude bg-spare --bg-spare /tmp/cc-daemon-1000/939665dd/spare/fa24d65d.claim.sock   (since 06:11:39Z)
  1875600  [S] since 12:23:28Z  /bin/bash -c source …/shell-snapshots/snapshot-bash-1796985323454-qi8tbx.sh … && eval 'until [ "$(df -m --output=avail / | tail -1 | tr -d ' ')" -lt 700 ]; do sleep 30; done; echo "LOW DISK at …"' < /dev/null && pwd -P >| /tmp/claude-a63a-cwd
    2318557  [S] since 23:20:15Z  sleep 30   (a new one every 30 s)
```

**The job state** (`state.json`, updated 19:43:20.572Z):

```
state: blocked   detail: "You've hit your 5-hour limit · resets 8:50pm (UTC)"
needs: "rate limited — wait and retry · You've hit your 5-hour limit · resets 8:50pm (UTC)"
inFlight: {"tasks": 1, "queued": 0, "kinds": ["local_bash"], "drainableMonitors": 0}
fan (the only shell entry): {"id": "blgo83ia5", "kind": "shell", "startedAt": 1796991809121 (12:23:29.121Z), no "endedAt",
  "label": "until [ \"$(df -m --output=avail / | tail -1 | tr -d ' ')\" -lt 700 ]; do sleep 30; done; echo …"}
```

**Other readings:**
- **The listing:** `{"id": "a88edf4a", "pid": 1355193, "status": "busy", "state": "blocked"}`.
- **The alarm's output file** has been empty (0 bytes) since 12:23Z: the alarm prints only when it
  ends.
- **Free space** (`df -m /`): 1,105 MB at 22:50Z, 1,101 MB at 23:07Z and 1,100 MB at 23:18Z.
- **The daemon log** has no `retire`, `settled` or `claimed` line for `a88edf4a` since the 10:35:11Z
  resume.

### 4.4 What the waiting observations had in common

- Every one, at 15:35Z–16:05Z and from 20:55Z on, had:
  - listing `status: busy` and `state: blocked`, and job state `blocked`;
  - as many shells as `inFlight` tasks, at least one, all of kind `local_bash`.
- The two cycles differed only in *what* the background commands were: at 15:35Z a finite gate
  plus the alarm, and at 20:55Z the alarm alone.

### 4.5 Check-ins observed

Check-ins are task notifications of the form "still running after …". All 14 in the transcript:

| Time | Task | Running for |
| --- | --- | --- |
| 2026-12-08 13:41:10Z | `bgq056l3f` (gate; its description is the command itself) | 31m |
| 2026-12-08 21:39:42Z | `bsb2sivsb` (3.14 regression) | 31m |
| 2026-12-09 00:58:13Z | `byr182p4b` (Phase 4 gate) | 1h |
| 2026-12-09 04:17:05Z | `bnfvtbx0f` (Phase 4 gate) | 2h |
| 2026-12-10 04:52:16Z, 06:07:16Z | `biz39hi69` (G1) | 31m, 1h 46m |
| 2026-12-10 09:37:59Z | `b1sb4g89x` (G1 again) | 2h 1m |
| 2026-12-10 19:06:40Z, 20:06:40Z | `blin9fu15` (G1, fourth run) | 31m, 1h 31m |
| 2026-12-11 07:19:40Z, 08:57:40Z | `bncf0420w` (Phase 1 gate) | 1h 42m, 3h 20m |
| 2026-12-11 13:53:19Z, 14:53:19Z | `bd2uzqjib` (Phase 2 gate) | 1h 30m, 2h 30m |
| **2026-12-11 19:43:19Z** | **`blgo83ia5` (the alarm)** | **7h 20m** |

- None came from 19:43:19Z to at least 23:21Z (3 h 38 min), although the session sat blocked at
  its prompt the whole time. Earlier that day, in the same state, two came an hour apart (13:53Z
  and 14:53Z).
- Intervals between check-ins about the same command varied: 1 h 15 min, 1 h, 1 h 38 min and 1 h
  (2026-12-10 04:52Z→06:07Z, 19:06Z→20:06Z; 2026-12-11 07:19Z→08:57Z, 13:53Z→14:53Z).
- Each check-in starts a turn. Before the reset that turn is refused (13:53:20Z, 14:53:20Z,
  19:43:20Z).

### 4.6 Ruled out

- **The watchdog process:** alive (pid 1080902, since 2026-12-10T23:26:28.553Z), with the lock
  held. There is no `step-error`, `cli-failed` or `cli-unparsable` in the ledger or `watchdog.out`.
- **Detection and parsing:** 8 of 8 API errors registered; the reset, 20:50:00Z, was read from the
  refusal text.
- **The resume path:** it worked twice that day:
  - at 05:35Z on a stopped session, after the daemon had exited (the resume started it again);
  - at 10:35Z, with a stop first.
- **Budgets:** 5 of 24 resumes used (3 by version 1, 2 by version 2). No attempt has been made for
  the open event.
- **Version and environment:**
  - Claude Code 2.1.339, binary unchanged;
  - no sandbox restart: the watchdog has run since 2026-12-10 23:26Z and the session's process
    since 06:11Z;
  - the disk is not full: 1.1 GB free, and the watchdog's writes work.
- **The user:** no attach or input since the refusal (no prompt row, no daemon claim line).

---

## 5. Causes

### D1: an unbounded wait on background work (primary; design defect)

- **The code** (`watchdog.py:1110-1112`): one Bash-tool shell or one in-flight task always means
  "background work in progress". `attempt_resume` then returns without acting and looks again in
  2 min (:1168-1174).
- **The assumption** (`watchdog.py:32-33`): "The watchdog then waits as long as it takes and looks
  again; background work ends with a task notification, which starts a turn."
- **The reality:** not all background work ends.
  - The alarm ends only on a condition that may never occur.
  - Other open-ended commands behave the same way: a watcher or monitor loop, a server, `tail -f`,
    a command waiting on input or on a lock, a hung test.
  - The check-in text itself warns that a quiet command "may be hung: waiting on a lock, on input,
    or on a process that will never exit".
- **The effect:** a single open-ended background command turns continuation off for as long as it
  runs. Here that is from 20:55Z on, indefinitely.

### D2: finite work and open-ended commands look the same (design defect)

- In all three signals that version 2 reads, the 15:35Z gate and the 20:55Z alarm are
  indistinguishable: the listing says `busy`, and each is one Bash-tool shell and one `local_bash`
  task.
- "No new output" doesn't separate them: gates are also quiet for hours (check-in: "no new output
  for 3h 19m").
- Signals that do differ were not used *(none verified yet as reliable)*:
  - the command text (`until … sleep`);
  - the shell's children (`sleep 30` versus `pytest` processes);
  - the CPU time of the subtree, and process states.

### D3: the wait is silent and looks healthy (visibility defect)

- `check` exits 0 throughout: "ARMED …; waiting since 20:55:24Z: background work in progress".
  Nothing in that line says that the session has been resumable for hours.
- The only escalation is the 6-hour attention flag, due at 02:55:24Z on 2026-12-12.
  - It changes `check`'s exit status to 2, and nothing more.
  - Nobody runs `check` while the session is blocked.
  - The memory tells the session to "carry on" on exit status 2.
- No notice reaches the user. The user had to notice the stall.
- The session checked by the book: 31 times on 2026-12-11, from 00:12Z to 19:41:30Z, the last 87 s
  before the refusal. It always got "ARMED …; no open event". `check` cannot show a trap that has
  not yet been sprung: before a refusal there is no event, and after it the session cannot run
  `check`.

### D4: version 2's requirements assumed that background work settles (requirement defect)

- Version 2 implemented the first note's §8 literally:
  - "Never stop a session while background work is live (L4). Once that work settles, the normal
    path handles the session."
  - "Any limit on that wait must rest on evidence that something is really stuck, not on a fixed
    15 minutes."
- Both rest on the gates of 2026-12-09, which always settled. Neither asks what happens when
  background work never settles. Neither defines the evidence of "stuck" for a live background
  command.
- The result over-corrected. Version 1 gave up on a busy session after 15 min; version 2 never
  gives up while any background command exists.

### D5: the tests encoded the wait as correct (verification defect)

- `test_a_long_wait_is_flagged_for_attention` runs background work that never ends. It asserts
  that the watchdog keeps waiting and only raises the flag, and it passed, as designed.
- `test_gate_outlasting_any_grace_keeps_the_watchdog_waiting_until_its_notice` asserts that waiting
  2.5 h past the reset is right, because its gate ends later.
- The live checks used background commands that ended within minutes.
- No test asked the question that matters: does the session continue within a bound after the
  reset, whatever background commands it has?

### D6: open-ended background commands are normal in this workflow, and the session was told to rely on the wait (interaction)

- **Background helpers are routine.** The session runs helper commands in the background, for
  example log watchers tied to gates. After the disk filled, it added an alarm with no end of its
  own, which was a reasonable response to a full disk. Its checkpoint records the alarm as a
  standing alert ("A background alert (task blgo83ia5) fires if free space drops below 700 MB"),
  not as work that would end.
- **The memory reassured it.** It said that the watchdog "never stops the session while a
  background command of the session runs; it waits for it to end", and told the session not to
  investigate or work around the watchdog.
  - Nothing warned that an endless command turns continuation off.
  - So the session had no reason to avoid one, and its `check` calls could not reveal the problem
    (D3).
- **The disk shortage is why the alarm existed and why it never ended.** With gates paused, disk
  use barely moved: 1,224 MB free at 16:12Z, about 1,100 MB from 19:20Z on.

### D7: nothing else rescues the session, and an earlier rescue hid the defect (environment interaction)

- **No completion notice:** the alarm never completes.
- **No check-in:** none since 19:43:19Z, although two came an hour apart in the same state earlier
  that day (§4.5).
- **No idle retirement:** the alarm keeps the session `busy`, and the daemon retires only idle
  sessions (§7.4). A retirement would have ended the alarm *(inference)* and let version 2 resume
  a stopped session.
- **The 15:35Z near miss:**
  - the same alarm was running, and the gate's completion at 16:06Z started the turn;
  - the event was recorded as "went on after the reset: … task notification bd2uzqjib
    (completed)", which looked like the design working;
  - like the first failure's "native resume", a lucky rescue hid the defect.

---

## 6. Latent defects found on the way (they did not cause this failure)

### L1: the same unbounded wait without a job state

- `wait_reason`'s third branch (`watchdog.py:1122-1124`) waits without end when the job state has
  no `inFlight` field ("background work cannot be ruled out"), as long as no attempt has been made.
- `test_busy_without_a_readable_job_state_is_never_treated_as_stuck` asserts 300 min of waiting.
- This is the same class of defect as D1.

### L2: `last_any` counts rows that are not turns

- `Transcript.last_any` (`watchdog.py:617`) takes the newest timestamp of every non-local row. That
  includes system `away_summary` recaps (one came at 22:12:56Z), `queue-operation` rows,
  `attachment` rows and API-error rows.
- Without background work, such a row after the reset reads as "a turn is in progress" for 30
  min. Only then can the 30-minute "stuck" rule start, so the resume can be delayed by up to an hour
  *(inference from the code)*.

### L3: a hung gate is waited for forever

- A gate that hangs (a deadlock, or waiting on a lock) is a background command that never ends, so
  D1 applies.
- The project rule never to interrupt a running kernel pytest or gate leaves no automatic way out
  either. A hung gate needs a decision, probably the user's.

### L4: stopping a session ends its background commands *(inference, still unverified)*

- Any bounded wait that ends in "stop, then resume" kills the session's background commands. That
  is cheap for the alarm, and costly for a gate.
- A fix has to choose per command (D2), or find a way to start a turn in a running session without
  stopping it. No such way is known in 2.1.339: `--bg --resume` on a running session starts a copy.

### L5: terminal stops and the lifetime limit are still silent

- Version 2 records terminal stops, and `check` reports them, but only to whoever runs `check`.
- The 168-hour lifetime ends this run at about 2026-12-17T23:26:28Z (`lifetime-exceeded`) unless it
  is re-armed, and a blocked session would not notice.
- Nothing restarts the watchdog, by the design decision of 2026-12-09.

---

## 7. Environment facts established (Claude Code 2.1.339, 2026-12-11)

### 7.1 A background Bash command

- `run_in_background: true` returns "Command running in background with ID: <id>. Output is being
  written to: /tmp/claude-1000/<project>/<session>/tasks/<id>.output. You will be notified when it
  completes …".
- It runs as
  `/bin/bash -c source <home>/.claude/shell-snapshots/snapshot-bash-<n>.sh … && eval '<command>' < /dev/null && pwd -P >| /tmp/claude-<x>-cwd`,
  a child of the session process (`claude bg-spare`).
- The job state lists it in `fan` (`kind: "shell"`, `label` = the command, `startedAt`, and no
  `endedAt` while it runs). It also counts it in `inFlight` (`tasks`, `kinds: ["local_bash"]`).
- When the command ends, `inFlight` drops at once (verified on 2026-12-09 with version 2's
  `observe()`).

### 7.2 Busy while blocked

A session whose turn ended on a refusal, but which has a background command running, is listed
`status: busy` and `state: blocked`. It stays that way for hours: observed from 20:55Z to 23:21Z.

### 7.3 Check-ins

- **The text:** `<task-notification> <task-id>…</task-id> … <summary>Background command "<description>"
  is still running after <t>, with no new output for <t'></summary> </task-notification> This is a
  check-in, not a completion. …`. There is no `<status>` tag.
- **The effect:** each one starts a turn (`origin.kind: "task-notification"`). While the session is
  blocked, that turn is refused and adds an error row.
- **The timing** (14 observed, §4.5):
  - from 30 min to 7 h 20 min into a command;
  - an hourly repeat while blocked was seen once (13:53Z, 14:53Z), but none came from 19:43:19Z to
    at least 23:21Z;
  - the rule is unknown, so treat check-in timing as unreliable.

### 7.4 Idle retirement and the daemon

- An idle session is retired after about an hour at its prompt (05:06:41Z: "idle-prompt, idle
  61m"). A `busy` one is not. With the alarm running, the session has been listed `busy` since
  12:23Z. It sat at its prompt from 14:53Z to 16:06Z and from 19:43Z on, and the daemon log has no
  line for it after 10:35:11Z.
- The daemon exits about 5 s after its last session settles, if no client is connected.
  `claude --bg --resume` starts it again ("Starting background service…") and wakes the session
  with its saved options (05:35:03Z).

### 7.5 Rows that are not turns

- System `away_summary` rows ("I'm implementing … (turn off recaps in /config)") appear while a
  session waits at its prompt (22:12:56Z).
- `queue-operation` rows come just before each task notification.

### 7.6 Refusal wording and reset instants

- The wording is unchanged: "You've hit your 5-hour limit · resets <time> (UTC)". The resets on
  2026-12-11 were at 05:30, 10:30, 15:30 and 20:50Z.
- The first note's rule (§7.6 there): every reset falls exactly 5 h after the 10-minute slot of
  the first accepted request after the previous reset. It held for 05:30Z → 10:30Z (resume at
  05:35Z) and 10:30Z → 15:30Z (resume at 10:35Z).
- The 20:50Z reset does not fit the session's own first accepted request after 15:30Z: that came at
  16:06Z, which by the rule gives a 21:00Z reset. The window evidently opened in the 15:50Z slot,
  through use outside this session *(inference: the limit is per account, and the daemon spawned
  another background session at 15:50:48Z, `bg spawned 3e2e0805 (slash)`)*.
- So resets cannot be predicted from this session alone. Read them from the refusal text or from
  the API's `resetsAt`.

---

## 8. What a fix must address (requirements, not a design)

1. **Never wait without a bound after a reset.** Waiting for background work is right only while
   there is evidence that the work is finite and progressing. Once the session has been resumable
   past a bound, it must continue.
2. **Tell finite work from open-ended commands**, using signals verified on the installed version:
   - the command itself (the job state's `fan` label, the process command line);
   - its process tree (a `sleep` loop versus `pytest`);
   - CPU time, and output.

   Don't rely on "no new output": gates are quiet for hours.
3. **Decide what to do with an open-ended command once the session is resumable.**
   - Stopping and resuming the session ends the command (L4). That is acceptable for an alarm, but
     not for a gate.
   - First find out whether Claude Code 2.1.339 can deliver a prompt to a *running* background
     session without stopping it. `--bg --resume` starts a copy, and `claude attach` is
     interactive.
   - A hung gate (L3) is a separate case, and probably needs the user.
4. **Keep protecting real gates.** Never stop a session while a CPU-busy gate or kernel pytest
   runs (project rule), however long it takes. But make that wait visible to the user.
5. **Make a stall visible.**
   - `check` must not exit 0 when the session has been resumable for longer than a short bound
     without continuing.
   - The stall must reach the user without depending on the blocked session.
6. **Tests to add or change:**
   - (a) this case: a refusal, one background command that never ends, and no check-in. The
     session continues within the bound after the reset;
   - (b) the 15:35Z case: a gate plus the alarm. Wait for the gate, then continue even though the
     alarm stays;
   - (c) a hung gate (no CPU, no output): whatever rule is chosen, it must not wait silently
     forever;
   - (d) a CPU-busy gate that outlasts the reset by hours: not stopped, but visible;
   - (e) `check` and `status` report a stall;
   - (f) change the expectation of `test_a_long_wait_is_flagged_for_attention`, and bound
     `test_busy_without_a_readable_job_state_is_never_treated_as_stuck` (L1);
   - (g) check-ins absent or irregular: no scenario may depend on one arriving.
7. **On the session side**, only through memories the user requests:
   - tell the session which background commands block continuation, or make the watchdog
     independent of them;
   - correct the memory's sentence that presents the wait as unconditional.
8. **Re-verify the environment facts the fix relies on** (§7) on the installed version, within the
   usage limits.

---

## 9. State at the time of writing (2026-12-11, about 23:20Z)

**Watchdog:**
- Running: pid 1080902, since 2026-12-10T23:26:28.553Z, with the lock held. The ledger has 93
  records; the last one is a `waiting` record at 22:55:35Z.
- The open event is `57b56565-bd8b-4910-b630-28d18cce88f9`: refusal 19:43:20.559Z, reset 20:50:00Z
  from the refusal text, no attempt made. It has been waiting since 20:55:24.745Z.
- `check` exits 0. The attention flag is due at about 02:55Z on 2026-12-12, and the lifetime ends
  at about 2026-12-17T23:26Z.
- Resumes used: 5 of 24.

**Session `a88edf4a`:**
- Running, listed `busy`/`blocked`. Its process, 1355193, is a spare spawned at 06:11:39Z and
  claimed at the 10:35:11Z resume.
- The job state is `blocked` ("resets 8:50pm (UTC)"), with `inFlight` 1 (`local_bash`).
- The transcript has 342,060,916 bytes. The last model response was at 19:42:56.904Z; the last row
  is the 22:12:56Z recap.
- The interrupted turn was reading host code in R2 Phase 4's scratch tree for the next item, #117
  (the UT-EVT and UT-CAP unit tests). The 22:12:56Z recap says the same.

**The alarm:** shell pid 1875600 (task `blgo83ia5`, since 12:23:28Z), cycling `sleep 30`. Its output
file is empty. Free space is 1,100 MB (23:18Z), and the alarm fires below 700 MB.

**Checkpoint:** `state: RUNNING`, last written at 19:36:41Z (entry "2026-12-11T19:36Z — #116 fakes
done; …; #117 next").

**Repositories:**
- **Original** (`/home/albusxiao/orbital`): `dev/advance` at `42b98c9`, R1a's delivery, which
  contains `ae28f74`. It is 227 commits ahead of `origin/dev/advance` and not pushed. This note's
  commit goes on top of it.
- **Clone:** `dev/advance` is 70 commits ahead of `42b98c9` (R2 Phases 1–2). It does not have this
  note's commit, so the next delivery has to integrate it, as R1a's delivery integrated `ae28f74`.

**Other sessions:** `259a6bf4` ("read saved context", since 22:28:28Z) and this investigation
session, `654de704`.

**Environment:** Claude Code 2.1.339.

---

## 10. How to re-check the evidence (read-only)

These commands take no lock and change nothing. Of the watchdog's other read-only commands,
`status` briefly takes the lock when no run holds it and reads the whole transcript, and `plan`
runs `claude agents`.

```
# The verdict line (exit status 0 armed, 1 not armed, 2 flagged)
/usr/bin/python3 -I /home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py check

# Events, waits and resumes since version 2 was first armed (record 51 on)
python3 -I -c "
import json,sys
for i,l in enumerate(open(sys.argv[1]),1):
    r=json.loads(l)
    if i<51: continue
    e=r['event'] if isinstance(r.get('event'),dict) else {}
    o=r.get('observed') or {}
    print(i, r['t'], r['ev'], r.get('note') or r.get('reason') or '', e.get('status') or '',
          {k:o.get(k) for k in ('shells','inflight_tasks','status')} if o else '')
" /home/agent/orbital-clone/.tmp/devsession/watchdog/ledger.jsonl

# The session's direct children (the pid comes from: claude agents --json --all)
ps -o pid,lstart,args --ppid <session pid>

# Background shells according to the job state
python3 -I -c "
import json; d=json.load(open('/home/agent/.claude/jobs/a88edf4a/state.json'))
print(d['state'], d.get('inFlight'))
[print(f['id'], f.get('label','')[:120]) for f in d.get('fan',[]) if f.get('kind')=='shell']"

# API errors (refusals) and check-ins in the transcript (one pass over ~342 MB, about a minute)
python3 -I -c "
import json,re,sys
for l in open(sys.argv[1],'rb'):
    if b'isApiErrorMessage' not in l and b'is still running after' not in l: continue
    d=json.loads(l)
    if d.get('isSidechain'): continue
    c=d.get('content') or (d.get('message') or {}).get('content')
    s=c if isinstance(c,str) else json.dumps(c, ensure_ascii=False)
    if d.get('isApiErrorMessage'): print(d.get('timestamp'), 'error:', s[:110])
    elif d.get('type')=='queue-operation':
        m=re.search(r'<summary>(.*?)</summary>', s, re.S)
        if m and 'still running after' in m.group(1): print(d.get('timestamp'), 'check-in:', m.group(1)[-110:])
" /home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl

# Daemon lines for the session
grep a88edf4a /home/agent/.claude/daemon.log | tail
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
  - develop only in the clone, `/home/agent/orbital-clone`;
  - the original checkout is written only for delivery and for what the user directs explicitly,
    such as these notes.
- **Settings:**
  - don't change user-level Claude Code settings, including workspace trust in `~/.claude.json`;
  - `/home/albusxiao/orbital` and `/` are trusted.
- **Usage limits:**
  - never circumvent them;
  - the one authorized probe call has been used;
  - live checks that need a model call need the user's consent.
- **Running gates:**
  - never interrupt a running kernel pytest or gate;
  - never run kernel tests while a kernel gate runs.
- **The session's background commands belong to the session.** Stopping the session, or killing
  one of them, changes its work (L4). Ask the user before any live test that touches the session.
- **Disk:** the root volume is nearly full (about 1.1 GB free, and the session pauses gates below
  1.5 GB). Keep test output small.
- **What the development session learns:** only what the user decides, through memories the user
  requests.
- **Scope:** the user deferred the fix to a separate step. Tracking this note in the original
  repository is the only change of the step that wrote it.
