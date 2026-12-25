# Development-session continuation watchdog, version 3: failure note for 2026-12-13 and 2026-12-14 (resumes held for an hour by in-flight tasks that had already ended)

A separate investigation session (Claude Code background job `654de704`) wrote this note on
2026-12-15 at about 21:45Z, at the user's request and before any fix. The same session wrote
versions 2 and 3 of the watchdog, and the memory that tells the development session how to use it
(§3.10).

- **Where it lives.** The user decided on 2026-12-09 that a watchdog failure note is not a
  temporary file. Like the first two notes, this one is tracked in the original repository
  (`/home/albusxiao/orbital`, branch `dev/advance`) under `notes/`. This step does not place it in
  the development clone.
- **The earlier notes.**
  - `notes/devsession-watchdog-failure.md` (commit `ae28f74`) records version 1's failure of
    2026-12-09.
  - `notes/devsession-watchdog-v2-failure.md` (commit `6e260d6`) records version 2's failure of
    2026-12-11. Version 3 was written to fix it.
  - This note is self-contained: it repeats what it needs from both.
- **Who may know what.** For the first failure, the user directed that the development session
  learn only four things, through memories the user requests: that the failure happened, that it
  was fixed separately, that the note exists, and that committing the note changed the original
  repository. This step writes no memory. What the session learns about this failure is the user's
  decision.
- **What else changed.**
  - On the user's order, this session stopped the watchdog before writing this note. It filed a
    stop request at 2026-12-15 21:11:15Z, and the run exited at 21:11:39.798Z (§9).
  - Nothing else changed: the watchdog's code, ledger and tests, the checkpoint, the development
    session and the memories are as they were.
  - The only file this investigation added is the output of one read-only scan, under the clone's
    `.tmp/` (§9).

Conventions in this note:
- All times are UTC. Each time carries its date unless its paragraph or table names the day.
- "The session" means the development session `a88edf4a-48bd-428d-b2b3-3f1cb5195051`.
- "The watchdog" or "version 3" means
  `/home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py` with `VERSION = "3"`, an
  untracked temporary harness in the development clone. "Version 1" and "version 2" are its
  predecessors, kept read-only in `watchdog/v1/` and `watchdog/v2/`.
- `watchdog.py:N` means a line of version 3 as it was when this note was written (sha256 in §3).
  `test_watchdog.py:N` and `fake_claude.py:N` mean lines of its tests in `watchdog/tests/`.
- "Ledger N" means record N (counted from 1) of `watchdog/ledger.jsonl`.
- **Cases A, B and C** are the three delayed resumes, after the resets of 2026-12-13 18:30Z,
  2026-12-14 04:30Z and 2026-12-14 15:30Z.
- A **stale in-flight task** is a task that the job state's `inFlight` still counts although it has
  ended, so no process runs for it.
- Statements marked *(inference)* were not verified directly.

Contents: §0 summary · §1 context · §2 objective · §3 implementation · §4 evidence · §5 causes ·
§6 latent defects found on the way · §7 environment facts established · §8 what a fix must address ·
§9 state at the time of writing · §10 how to re-check · §11 constraints on any fix.

---

## 0. Summary

**What failed.**
- Three times in two days, version 3 held the session's resume for about an hour after a
  five-hour reset. Each time it waited on "in-flight tasks without a process", up to its bound of
  one hour after the reset (`unattributed_wait_seconds`):

  | Case | Reset | Waiting from | Counted in `inFlight` | How the wait ended | The session went on |
  | --- | --- | --- | --- | --- | --- |
  | A | 2026-12-13 18:30Z | 18:35:13Z | 2 `local_agent` | the user saw the session stalled and typed a manual resume at 18:51:41Z | 21 min 42 s after the reset (the bound would have made it about 61 min) |
  | B | 2026-12-14 04:30Z | 04:35:29Z | 1 `local_bash` | the bound: stopped and resumed at 05:31:34Z | 61 min 35 s after the reset |
  | C | 2026-12-14 15:30Z | 15:35:24Z | 1 `local_bash` | the bound: stopped and resumed at 16:31:30Z | 61 min 31 s after the reset |

- Without the wait, each resume would have come at the reset plus 5 minutes, as after the other
  resets of those days. The session lost about 56 minutes of development time in case B, 56 in
  case C, and 16 in case A, where the user stepped in.
- **Nothing was running in any of the three cases:**
  - the session was listed `idle`;
  - no Bash-tool shell ran under its process;
  - every background command and sub-agent it had started had already ended. The commands had
    completed, and the same usage limit had terminated the sub-agents.

  The counted tasks were stale.
- The watchdog did not crash or miss anything. It registered every refusal, read every reset
  correctly, and did what its rule says.

**Why.**
1. **Version 3 takes the job state's in-flight count as live work.**
   - Whatever `inFlight` counts beyond the Bash-tool shells it finds is "in-flight tasks without
     a process" (`watchdog.py:1189`).
   - `decide` waits for such tasks for up to an hour after the reset (`watchdog.py:1462-1467`).
2. **That rule outranks the session's own `idle` listing.**
   - It comes before the rule that a session listed idle has nothing in progress and is stopped
     and resumed (`watchdog.py:1468-1470`).
   - In all three cases the CLI listed the session `idle`, and version 3 waited anyway.
3. **The design assumed that such tasks are live.**
   - The module docstring calls them "agents, monitors" (`watchdog.py:64-65`): work that may still
     finish and start a turn by itself.
   - After a usage limit that is false. Claude Code 2.1.339 kept counting tasks that had ended
     while the session was blocked.
   - Their notices were written to the transcript only (`queueTranscriptOnly: true`), left in
     the queue, or taken up by a sub-agent whose own request was refused. None would start a
     turn (§7.2, §7.3).
4. **Sub-agents do not outlive a usage limit.** Each one that made a request after the limit was
   reached got the same refusal and failed: "Agent terminated early due to an API error: You've
   hit your 5-hour limit". In case A, five failed together.
5. **The tests encoded the wait as correct.**
   - `test_in_flight_tasks_without_a_process_are_waited_for_up_to_their_bound` sets up the
     failure's own shape, one `local_agent` without a shell, and asserts an hour without action.
   - The fake CLI never shows the real combination, a session listed `idle` with in-flight tasks.
   - The live checks covered only Bash-tool shells.
6. **The bound hid the failure.**
   - Each wait ended by itself, and the ledger shows an ordinary `resume-ok`.
   - `check` would have reported STALLED from 30 minutes after each reset. Nobody runs `check`
     while the session is blocked.
   - The user noticed case A. Cases B and C went unnoticed until this investigation.

**Not the cause:**
- the watchdog process: alive throughout, with no `step-error` and no CLI failure;
- detection and parsing: all 25 API errors are in the ledger, and every reset was read
  correctly;
- the resume mechanism: 5 of 5 resumes were verified within 6 s;
- the CPU-busy waits: the six waits for gates p4–p8 (p7 twice) were by design (§4.1);
- the Claude Code version: 2.1.339 throughout.

**Versions 1, 2 and 3 failed on the same question**: what to do after a reset while something
looks in progress in the session.

| | Version 1 (failed 2026-12-09) | Version 2 (failed 2026-12-11) | Version 3 (failed 2026-12-13 and 2026-12-14) |
| --- | --- | --- | --- |
| A blocked session after the reset | gave up after 15 min on a busy session: terminal, the process exits | waited without limit while any background command ran | waited up to 1 h on in-flight tasks that had no process, although the CLI listed the session idle |
| What it trusted | the listing's `busy` | Bash-tool shells and the `inFlight` count | the `inFlight` count, beyond the shells it could judge |
| What was left | no watchdog at the next reset | a live watchdog that never acts | resumes about an hour late, three times |
| What hid it | gates that happened to finish just after resets | a gate that happened to finish just after the 15:30Z reset | the bound itself, which made each wait end in a normal-looking resume, and the user's own prompt in case A |

---

## 1. Context

### 1.1 Identifiers and paths

| Item | Value |
| --- | --- |
| Development session | `a88edf4a-48bd-428d-b2b3-3f1cb5195051`, short `a88edf4a`: a Claude Code background job named "complete r1a-r4 plans", created 2026-12-08T02:30:18Z |
| Saved launch options (job `respawnFlags`) | `--agent claude --effort max --permission-mode bypassPermissions` |
| Launch cwd | `/home/albusxiao/orbital`: the original checkout (this note's repository), a trusted workspace |
| Workspace | `/home/agent/orbital-clone`: the local-only clone on branch `dev/advance`, where all development happens |
| Temporary files | the clone's `.tmp/` is a bind mount of the original's `.tmp/`, on `/dev/vdf` (since 2026-12-12) |
| Checkpoint | `/home/agent/orbital-clone/.tmp/devsession/CHECKPOINT.md`: append-only, with a `state:` line (line 6) |
| Watchdog directory | `/home/agent/orbital-clone/.tmp/devsession/watchdog/`: `watchdog.py`, `ledger.jsonl`, `watchdog.out`, `heartbeat`, `watchdog.lock`, `stop-requests/`, `tests/`, `v1/`, `v2/` |
| Transcript | `/home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl` (679 MB at the time of writing) |
| Sub-agent transcripts | `/home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051/subagents/agent-<id>.jsonl`, each with an `agent-<id>.meta.json` |
| Job state | `/home/agent/.claude/jobs/a88edf4a/state.json` |
| Output of background tasks | `/tmp/claude-1000/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051/tasks/<task-id>.output` |
| Daemon log | `/home/agent/.claude/daemon.log` |
| Claude Code | 2.1.339 (the `version` field of the transcript's rows), launcher `/home/agent/.local/bin/claude` |
| Earlier failure notes | `notes/devsession-watchdog-failure.md` (`ae28f74`), `notes/devsession-watchdog-v2-failure.md` (`6e260d6`) |

### 1.2 How the session runs, how the limit shows, and what starts a turn

**Hosting.**
- A daemon hosts each background session as `claude bg-pty-host … -- <binary> --bg-spare`. The
  session's own process is that `claude bg-spare`. Its pid was 3253565 in case A, 373861 in case B
  and 577533 in case C; it is 478 at the time of writing.
- `claude stop <short>` ends the session; the daemon log then shows `bg settled a88edf4a (killed)`.
- `claude --bg --resume <full-id> <prompt>` then wakes the session under the same id with its
  saved options; the daemon log shows `bg claimed-spare a88edf4a (fleet)`.

**A refused request.**
- The transcript gets an `assistant` row with:
  - `isApiErrorMessage: true`, `error: "rate_limit"` and `apiErrorStatus: 429`;
  - model `<synthetic>`, and the text `You've hit your 5-hour limit · resets <h[:mm]>am|pm (UTC)`.
- The same row carries the exact reset instant, `apiErrorParams.rate_limit_info.resetsAt` (epoch
  seconds), with `rateLimitType: "five_hour"` (§7.6).
- The job state becomes `blocked`, with `needs: "rate limited — wait and retry · …"`.
- The turn ends, and the session waits at its prompt.

**What starts a turn.**
- A task notification, which can be any of:
  - a background command finishing;
  - a check-in about a long background command ("still running after …");
  - a background sub-agent finishing or failing;
  - a Monitor event.

  After a refusal, some of these start no turn (§7.2).
- The user, by attaching and typing.
- `claude --bg --resume <full-id> <prompt>`:
  - on a *stopped* session, it wakes the session under the same id;
  - on a *running* one, it starts a copy with a new id, so a running session must be stopped
    first.
- Before the reset, each such turn is refused. After the reset, it is accepted.

**Background work in this workflow.**
- **Background commands.**
  - Gates (full test matrices, 1–10 h) and helper commands run as Bash commands with
    `run_in_background: true`.
  - Each one runs in a Bash-tool shell under the session process and is counted in the job
    state's `inFlight` as `local_bash`.
- **Background sub-agents.**
  - Since R2 Phase 7 (2026-12-12) the session has also run work in background sub-agents (the
    Agent tool), often several at once: five for step 7h on 2026-12-13, and five more (K-A, K-B1,
    K-B2, K-C, K-D) on 2026-12-14.
  - They are counted in `inFlight` as `local_agent`. They have no process of their own *(inference:
    no process for them appears under the session's pid)*.
  - Their own background commands are counted as `local_bash`.
  - Each has its own transcript (§1.1). They share the account's usage limit. The session can
    resume one that failed with SendMessage (§7.1).

### 1.3 History of the watchdog

| When | What |
| --- | --- |
| 2026-12-08 04:10:41Z | Version 1 armed |
| 2026-12-09 | Version 1 ended itself on a busy session, and nothing resumed the session after the 17:30Z reset (first note, `ae28f74`) |
| 2026-12-09 | Version 2 written and tested by the investigation session `654de704` |
| 2026-12-10 03:33:19Z | Version 2 armed; it was stopped at R1a's delivery (22:08Z) and re-armed for R2–R4 (23:26:28Z) |
| 2026-12-11 20:50Z | Version 2 waited without limit on an open-ended background command after the reset (second note, `6e260d6`). The session stopped it at 23:53:08Z for the user's pause |
| 2026-12-12 02:22Z–02:55Z | Version 3 written and tested by `654de704`; version 2 kept in `v2/` |
| 2026-12-12 03:06Z | Memory `orbital-watchdog-fix` rewritten for version 3 at the user's request (§3.10) |
| 2026-12-12 03:53:01Z | Version 3 armed by the session (pid 2380338), "development session a88edf4a (user's instruction 2026-12-12)" |
| 2026-12-12 to 2026-12-13 | Four resets handled as designed: one stop and resume (2026-12-13 01:05Z), and three waits for the CPU-busy gates p4, p5 and p6 (§4.1) |
| **2026-12-13 18:30Z** | **Case A.** The user resumed the session by hand at 18:51:41Z and asked for an investigation by a separate session |
| 2026-12-13 about 19:02Z | `654de704` reported case A to the user (read-only investigation) |
| **2026-12-14 04:30Z, 15:30Z** | **Cases B and C**, unnoticed at the time |
| 2026-12-14 17:22:25Z | Stop requested by the session for the user's second pause ("another project has priority"); the run exited at 17:22:36Z |
| 2026-12-14 20:06:35Z | Version 3 re-armed by the session (pid 1786), "development session a88edf4a (user's resume instruction)" |
| 2026-12-15 21:11:15Z | Stop requested by `654de704` on the user's order ("so that its issue can be fixed; do not re-arm until the user says so"); the run exited at 21:11:39.798Z |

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
in a daemon-hosted session. No native auto-resume has been observed since.

**What version 3 was meant to add.** Version 3 implemented the second note's §8:
- never wait without a bound after a reset: once the session has been resumable past a bound, it
  must continue;
- tell finite work from open-ended commands by verified signals (CPU time, files written), not by
  "no new output";
- end an idle background command instead of stopping the session, and stop and resume it only
  when no turn follows;
- keep protecting real gates: never interrupt a CPU-busy command, however long it runs;
- make a stall visible to `check`;
- add tests for the second failure and its near miss.

**What the session was promised.** The memory written for the session after the fix says
(§3.10): "Otherwise it resumes the session. When nothing runs, or no turn follows within 5 minutes,
it stops and resumes the session with its prompt, as before." In cases A, B and C nothing ran, and
the resume still came an hour late.

---

## 3. Current implementation (version 3, unchanged since 2026-12-12 02:54Z)

**Files**, relative to the watchdog directory:
- `watchdog.py`: `VERSION = "3"`, 2061 lines, standard library only,
  sha256 `b19726132d60843914e27ac5d00e065f601a86f96bb046b70776560a7da4d810`.
- `tests/test_watchdog.py`: 1694 lines, 67 test functions (115 cases with their parameters),
  sha256 `c33c70e04c1d2ea0833a9aedfd0565d1f94bde0f1e5ca8487a1a9305ba909705`.
- The fake CLI `tests/fake_claude.py`: 83 lines,
  sha256 `5c90343d819b0b98190b1439d505a1f931e1c2771e3212bee6895f6c7ac63a0f`, unchanged from
  version 2.
- The live check of version 3: `tests/runs/live-v3-20261212T025255Z/` (§3.9).
- Version 2, read-only:
  - `v2/watchdog.py.v2` (sha256 `bc64fb5a4a583d5832b0b55c9c037cdb707370f4937e42533f7764ba0e6a46aa`);
  - `v2/test_watchdog.py.v2` and `v2/fake_claude.py.v2`.
- Version 1, read-only: `v1/`.

**Footprint.**
- It writes only in its own directory (plus whatever `claude` itself writes), and it never reads
  credentials.
- It makes no model call except the one-time `probe-reset`, which was used on 2026-12-08.
- It signals only processes inside the subtree of a background command it ends. It never signals
  the session process, itself or PID 1.
- It ended no command in production: the ledger has no `ending` record.

### 3.1 Process model

**`arm --by <who>`** (`cmd_arm`, :1843-1871):
- If the lock is held, it prints `{"armed": true, "already": true, …}` and changes nothing.
- Otherwise it appends an `armed` record (with the horizon and the `version`). It then spawns
  `python3 -I watchdog.py run` detached: in a new session, with stdin `/dev/null`, output appended
  to `watchdog.out`, and the environment from `clean_env()`.
- It then confirms the `start` record.

**`run`** (`cmd_run`, :1815-1840; `Watchdog.run`, :1248-1266):
- It holds `flock` on `watchdog.lock`, so a second instance exits with status 3.
- SIGTERM or SIGINT records `signal` and ends the run. SIGHUP is ignored.
- It runs `step()` every 30 s (`poll_seconds`) and touches `heartbeat` after each step (`beat`,
  :1268-1281).

**When it ends:**
- its lifetime exceeds 168 h (terminal `lifetime-exceeded`);
- the checkpoint's `state:` is DELIVERED or FAILED;
- a stop request is newer than its start. `request-stop --by <who> --reason <why>` writes
  `stop-requests/<time>.req` (:1951-1957);
- any terminal reason.

Nothing restarts it.

### 3.2 What it reads

**The transcript**, incrementally in 8 MiB chunks (`Transcript`, :719-836). It reads the main
thread only (sidechain rows are skipped), and only rows with a `timestamp`.
- **Errors:** API-error rows become *errors* (`is_error_entry`, :643-656).
- **Model responses:** an `assistant` row from a real model (not `<synthetic>`, not an error) is a
  *model response* (`is_model_response`, :659-664).
- **Prompts:** `user` prompt rows are recorded with their origin: a watchdog nonce, a task
  notification or a typed prompt (`prompt_origin`, :685-699).
- **Local rows are skipped:** `user` rows with `isMeta`, with a local or harness `rowSource`, or
  with a slash-command prefix (`is_local_row`, :667-675).
- **`last_activity`** is the newest *turn* row: a main-thread `api-request`, an `assistant` row, or
  a `user` row.

**Other inputs:**
- `claude agents --json --all`: the session's entries. *Alive* means `/proc/<pid>/cmdline`
  contains "claude".
- `/proc`: the process table. Each Bash-tool shell (command line containing
  `/.claude/shell-snapshots/snapshot-`) under the session's pid is one background command. Its
  whole subtree is sampled for CPU time and for regular files open for writing (`sample`,
  :1107-1141).
- **The job state:** `inFlight.tasks`, `inFlight.kinds`, `state` and `respawnFlags`.
  - It does **not** read `inFlight.queued`, `inFlight.drainableMonitors` or `fan`.
- The checkpoint's `state:` line, `stop-requests/*.req`, and the daemon log.
- Reset-time sources: the refusal text, the probe result, the usage cache and `claude logs`.

### 3.3 Main loop (`step`, :1283-1302)

1. Check the lifetime, the checkpoint and stop requests.
2. Poll the transcript.
3. Once per run, adopt the newest API error even if it is older than the horizon
   (`adopt_pending`, :1334-1349). This applies only if no model response followed it and it is a
   five-hour or transient error.
4. Register new API errors at or after the horizon. Each newer error supersedes older open events.
5. Handle the newest open event. If none is open and the checkpoint says RUNNING, run the
   interruption check (:1682-1712).

### 3.4 The five-hour path (`handle`, :1391-1405)

- If a model response came after `after_point`, resolve the event ("went on after the reset: …",
  naming what started that turn). `after_point` is `max(refusal + 1 s, reset)` (:1669-1675).
- Before `reset + 300 s` (`native_grace_seconds`), only presample the background commands
  (`presample`, :1158-1169), so that their activity is known at the reset.
- Otherwise, call `attempt_resume`.

### 3.5 `attempt_resume` (:1560-1667)

1. **Limits:**
   - 3 attempts per event (terminal `resume-attempts-exhausted`);
   - 24 resumes in all (`resume-budget-exhausted`);
   - at least 10 min between resumes;
   - and the event's `next_try_at`.
2. List the session. If more than one instance runs, stop (terminal `duplicate-instances-running`).
3. **If the session is running:** `observe()` it (:1171-1190) and ask `decide()` (:1420-1475,
   §3.6). Then act on the decision (:1579-1604):
   - `wait`: record the wait (`note_wait`), look again in 2 min, and return;
   - `end`: end the idle background commands (`end_commands`, :1477-1514), look again in 2 min,
     and return;
   - `proceed`: poll once more and resolve the event if a model response has come. Otherwise run
     `claude stop <short>` and wait up to 120 s until the session is gone.
4. **Launch:**
   - poll again, then launch `claude --bg --resume <full-id> <prompt>` with a nonce marker;
   - verify the marker in the transcript within 300 s (`resume-ok`), or back off and retry;
   - stop any copy that the CLI reports.

**The prompt** (:1619-1629): "[orbital-watchdog resume <nonce>] This message was sent
automatically by this session's continuation watchdog (…), not by the user. Reason: <reason>.
Continue the previously instructed ORBITAL development workflow: read <checkpoint>, reconcile the
workspace with it, identify the latest actual reset time (watchdog ledger: …), check the watchdog
with `… watchdog.py check` (exit status 0: armed; 2: armed, and it flags something to read; 1: not
armed: re-arm it with its `arm` command after reading the reason it prints), then continue from the
first unfinished item without redoing completed stages."

### 3.6 Waiting: the rule at the centre of this failure

`observe` (`watchdog.py:1171-1190`), verbatim:

```python
    def observe(self, entry: dict[str, Any], now: dt.datetime | None = None) -> dict[str, Any]:
        """Signs of work in progress in a running session, each background command classified."""
        now = now or self.now()
        pid = entry.get("pid")
        try:
            cmds = self.sample(int(pid), now) if pid else []
        except (OSError, ValueError, TypeError):
            cmds = []
        job = self.job_info() or {}
        inflight = job.get("inFlight") if isinstance(job.get("inFlight"), dict) else None
        tasks = inflight.get("tasks") if inflight else None
        tasks = tasks if isinstance(tasks, int) else None
        win, cpu_min = self.window(), self.cfg["idle_cpu_seconds"]
        return {"pid": pid, "status": entry.get("status"), "state": entry.get("state"),
                "shells": len(cmds), "shell_cmds": [c.label[:160] for c in cmds[:3]],
                "commands": [c.view(now, win, cpu_min) for c in cmds],
                "inflight_tasks": tasks,
                "inflight_kinds": inflight.get("kinds") if inflight else None,
                "unattributed": max(0, tasks - len(cmds)) if tasks is not None else 0,
                "job_state": job.get("state")}
```

`decide` (`watchdog.py:1420-1475`), verbatim:

```python
    def decide(self, ev: Event, obs: dict[str, Any],
               now: dt.datetime) -> tuple[str, str, list[dict[str, Any]]]:
        """What to do with a running session after the reset (module docstring, Waiting):
        ("wait", why, []), ("end", why, the commands to end) or ("proceed", why, []): stop it and
        resume it."""
        stuck = dt.timedelta(seconds=self.cfg["stuck_busy_seconds"])
        since = max(self.after_point(ev), ev.last_launch_at or self.after_point(ev))
        last = self.tr.last_activity  # turn rows only: no recaps, queue operations or errors
        busy = obs["status"] == "busy"  # a session listed idle runs no turn
        if busy and last is not None and last > since and now - last < stuck:
            ev.busy_since = None
            return "wait", "a turn is in progress", []
        if ev.nudged_at is not None:
            ev.busy_since = None
            if (now - ev.nudged_at).total_seconds() < self.cfg["nudge_verify_seconds"]:
                return "wait", NUDGE_WAIT, []
            if ev.nudges >= self.cfg["max_nudges_per_event"]:
                return "proceed", "no model turn after the idle background commands ended", []
        cmds = obs.get("commands") or []
        by = {s: [c for c in cmds if c["state"] == s] for s in ("active", "writing", "new", "idle")}
        past = (now - self.after_point(ev)).total_seconds()
        bound = self.cfg["writing_wait_max_seconds"]
        if by["active"]:
            # CPU-busy work (a gate, a kernel pytest) is never interrupted, however long it runs
            # (project rule); `check` reports the wait as STALLED meanwhile.
            ev.busy_since = None
            return "wait", "background work active: " + labels(by["active"]), []
        if by["writing"] and past < bound:
            ev.busy_since = None
            return "wait", "background commands writing files: " + labels(by["writing"]), []
        if by["new"]:
            ev.busy_since = None
            return "wait", "background work under observation: " + labels(by["new"]), []
        if by["idle"] or by["writing"]:  # writing ones only here once past their bound
            ev.busy_since = None
            parts = ["idle background commands: " + labels(by["idle"])] if by["idle"] else []
            if by["writing"]:
                after = "the reset" if ev.kind == FIVE_HOUR else "the error"
                parts.append(f"background commands still writing files "
                             f"{span(dt.timedelta(seconds=bound))} after {after}: "
                             + labels(by["writing"]))
            return "end", "; ".join(parts), by["idle"] + by["writing"]
        if obs.get("unattributed"):
            ev.busy_since = None
            kinds = ", ".join(sorted(set(obs.get("inflight_kinds") or []))) or "unknown"
            if past < self.cfg["unattributed_wait_seconds"]:
                return "wait", f"in-flight tasks without a process ({kinds})", []
            return "proceed", f"in-flight tasks without a process ({kinds}) outlasted the bound", []
        if not busy:
            ev.busy_since = None
            return "proceed", "nothing in progress", []
        if ev.busy_since is None:
            ev.busy_since = now
        if now - ev.busy_since < stuck:
            return "wait", "listed busy with nothing in progress", []
        return "proceed", "listed busy with nothing in progress (stuck)", []
```

**What decides this failure:**
- **What counts as unattributed.** `unattributed` is the job state's `inFlight.tasks` minus the
  number of Bash-tool shells found under the session process. It counts anything the job state
  counts beyond those shells: sub-agents, monitors, and *ended tasks that the job state still
  counts*. Nothing checks which of these it is.
- **The order of the rules.** The unattributed branch (:1462-1467) comes **before** "listed idle:
  nothing in progress" (:1468-1470). So a session listed `idle`, with no shell and one stale task,
  waits the whole bound.
- **How long.** `past` counts from `after_point`, which for a five-hour event is the reset. The wait
  therefore ends at the first look (every 2 min, `wait_poll_seconds`) at least 3600 s after the
  reset: 61.5 min after it in cases B and C.
- **The listing's status is used elsewhere only.** The listing's `status` feeds `busy`, which only
  the turn-in-progress rule and the stuck rule use.
- **Command states** (`Command.state`, :954-961). Over the last `idle_window_seconds` (20 min), a
  command is:
  - *active* if its subtree used at least 2 s of CPU;
  - *writing* if a file it holds open for writing changed;
  - *idle* if it was observed that long with neither;
  - *new* if it has been observed for less than the window.

  None of this applies to unattributed tasks: they have no process to sample.

**The design, as the module docstring states it** (`watchdog.py:62-68`), verbatim:

```
                        Work a command hands to processes outside its subtree (a container, a
                        daemon) is not seen: such a command looks idle.
  in-flight tasks       counted by the job state without a shell (agents, monitors): waited for
                        up to `unattributed_wait_seconds` after the reset;
  nothing in progress   listed idle: stop and resume; listed busy: stuck after
                        `stuck_busy_seconds`, then stop and resume (even when the job state
                        cannot be read).
```

**`note_wait`** (:1542-1558):
- It writes a `waiting` ledger record when the reason changes, and every 30 min
  (`wait_note_seconds`).
- After 6 h (`attention_after_seconds`) it sets `attention_at` once.
- It takes no other action.

### 3.7 What `check`, `status` and `plan` show

**`check`** (`verdict`, :1760-1810; `cmd_check`, :1874-1881) prints one line, read from the ledger,
`heartbeat` and `/proc` only. Its exit status:
- **0** when a run is alive and nothing is flagged. The line adds the open event, its reset and any
  wait reason.
- **1** when no run is alive. The line gives the last run's exit reason, for example
  `stop-requested`. It does **not** give the stop request's `by` or `reason` (L3).
- **2** when a run is alive but flagged. The flags are:
  - STALLED: an open event has lasted `stall_after_seconds` (30 min) past its reset;
  - no step for `heartbeat_stale_seconds` (10 min);
  - a long wait (`attention_at`);
  - a run of another version.

**What `check` would have printed** in case B, from 05:00Z on, with exit status 2
*(reconstructed from the ledger and `verdict`; nobody ran `check` then)*:

```
ARMED: pid 2380338, version 3, running since 2026-12-12T03:53:01.883Z; open five_hour_limit event of 2026-12-14T00:11:40.375Z, reset 2026-12-14T04:30:00.000Z; waiting since 2026-12-14T04:35:28.985Z: in-flight tasks without a process (local_bash); STALLED: the session has not gone on 30 min after the reset
```

**`status`** (JSON that starts and ends with that line) and **`plan`** (a dry run of one step)
show the same decision.

### 3.8 Configuration (`DEFAULTS`, :132-189; no config file in use)

| Setting | Value | Used for |
| --- | --- | --- |
| `poll_seconds` | 30 | the step interval |
| `native_grace_seconds` | 300 | no action before reset + 5 min |
| `stop_wait_seconds` | 120 | waiting for `claude stop` to take effect |
| `resume_verify_seconds` | 300 | verifying the resume's nonce in the transcript |
| `max_attempts_per_event` | 3 | stop-and-resume attempts per event |
| `max_resumes_total` | 24 | resumes per run |
| `min_resume_interval_seconds` | 600 | between resumes |
| `max_lifetime_hours` | 168 | lifetime of a run |
| `stuck_busy_seconds` | 1800 | listed busy with nothing in progress |
| `wait_poll_seconds` | 120 | between looks while waiting |
| `wait_note_seconds` | 1800 | between `waiting` records |
| `attention_after_seconds` | 21600 (6 h) | the attention flag |
| `sample_every_seconds` | 120 | sampling while a refusal waits for its reset |
| `idle_window_seconds` | 1200 (20 min) | the window for judging a command |
| `idle_cpu_seconds` | 2.0 | CPU in the window that makes a command active |
| `writing_wait_max_seconds` | 3600 | bound for commands that only write files |
| **`unattributed_wait_seconds`** | **3600** | **bound for in-flight tasks without a process: the wait of this failure** |
| `end_grace_seconds` | 10 | SIGTERM to SIGKILL when ending a command |
| `nudge_verify_seconds` | 300 | waiting for a turn after ending commands |
| `max_nudges_per_event` | 1 | endings per event |
| `stall_after_seconds` | 1800 | STALLED in `check` |
| `heartbeat_stale_seconds` | 600 | no-step flag in `check` |
| `resume_flags` | none | `--bg --resume` re-applies the saved options by itself |

### 3.9 Tests (67 functions, 115 cases, all passing on 2026-12-12; not re-run for this note)

**The test that encodes this failure** (`test_watchdog.py:1041-1050`), verbatim:

```python
def test_in_flight_tasks_without_a_process_are_waited_for_up_to_their_bound() -> None:
    s = Scenario("unattributed", alive=True, status="idle")
    s.unattributed(["local_agent"])  # a subagent, say: counted in inFlight, no shell
    s.error(LIMIT_4AM)
    assert set(s.steps(range(65, 121))) == {None}  # 04:05 .. 05:00
    assert s.calls(["stop"]) == [] and s.resumes() == []
    assert {r["reason"] for r in waits(s)} == {"in-flight tasks without a process (local_agent)"}
    s.at(minutes=121)
    assert s.step() is None
    assert len(s.calls(["stop"])) == 1 and len(s.resumes()) == 1
```

It asserts that an hour without action is correct for one `local_agent` without a shell, which is
the shape of case A.

**The fake never shows the real state.**
- `Scenario.unattributed` (:203-205) and `Scenario.sync` (:207-212) count the extra kinds in
  `inFlight` and set the fake session's `work` to the total.
- `fake_claude.py:31` lists any session with `work` as `busy`. Its docstring cites the 2026-12-09
  live check: "one background command running -> busy".
- So, although the test creates the session with `status="idle"`, the fake lists it `busy`.
- No test presents a session listed `idle` while `inFlight` counts tasks. That is the state of all
  three cases (§4.5).

**What no test covers:**
- a sub-agent failing at the limit;
- a count of tasks that have ended;
- notices that are recorded but not sent, or held in the queue;
- the order of the unattributed rule and the idle rule.

**The live checks:**
- Version 3's live check (`tests/runs/live-v3-20261212T025255Z/ledger.jsonl`, 2026-12-12 02:53Z)
  ran `end_commands` on a stand-in alarm (`until false; do sleep 30; done`) among the
  investigation session's own background commands. It made no model call.
- Version 2's live checks (`tests/live3-20261209T223630Z/`, `tests/live4-20261209T230516Z/`) also
  used only background commands.
- None involved a sub-agent or a usage limit.

### 3.10 What the session was told

The memory `orbital-watchdog-fix` was rewritten for version 3 at the user's request on 2026-12-12
at 03:06Z. The session updated its "current state" part on 2026-12-14. These are verbatim
excerpts:
- "Rely on it and continue development. Don't investigate, change or work around the watchdog,
  and spend no effort on either failure."
- "**Otherwise it resumes the session.** When nothing runs, or no turn follows within 5 minutes, it
  stops and resumes the session with its prompt, as before."
- "Whenever the user has it stopped, never arm it on your own … That means not when `check` exits
  1, not after a compaction or a usage-limit refusal, and not on a re-arm step in the CHECKPOINT or
  the summaries."
- "After that re-arm, keep it armed as before the pause, unless the user stops it again: when
  `check` exits 1, read the reason it prints, re-arm it, and mention the reason in your next
  report."
- "Run `check` after re-arming, after a compaction, and on the first turn after a usage-limit
  refusal."

Nothing in it mentions in-flight tasks or sub-agents.

---

## 4. Evidence

### 4.1 Every event of version 3

From ledger 98–225. The table names, for each cycle, every API error (the last one is the event
that was handled), and what the watchdog did after the reset.

| API errors | Reset | What the watchdog did | Outcome |
| --- | --- | --- | --- |
| 2026-12-12 17:52:27Z, 17:53:05Z, 18:53:06Z | 19:30Z | 19:35:09Z: waiting, "background work active" (gate p4, 250 s of CPU in the window) | the gate's notice `b4qiizsfx` started an accepted turn at 20:04:29Z; resolved 20:04:41Z |
| 2026-12-12 23:31:06Z, 23:36:18Z | 2026-12-13 01:00Z | 01:05:15Z: listed idle, nothing in flight: stopped and resumed | `resume-ok` 01:05:21Z |
| 2026-12-13 04:10:14Z, 04:11:00Z, 05:11:01Z | 06:00Z | 06:05:24Z: waiting, "background work active" (gate p5) | a check-in about the gate (`bf5437hib`, "still running after 4h 5m") started an accepted turn at 07:20:59Z; resolved 07:21:29Z |
| 2026-12-13 10:52:10Z | 11:40Z | 11:45:02Z: waiting, "background work active" (gate p6) | a check-in about the gate (`b8ot68x3q`, "still running after 4h 1m") at 13:38:23Z; resolved 13:38:40Z |
| **2026-12-13 16:09:55Z** | **18:30Z** | **18:35:13Z: waiting, "in-flight tasks without a process (local_agent)"**: listed idle, 0 shells, `inFlight` 2 | **the user's typed prompt at 18:51:41Z; resolved 18:52:45Z (case A)** |
| 2026-12-13 19:41:24Z, 20:15:31Z, 20:40:40Z, 21:29:39Z | 23:30Z | 23:35:19Z: listed idle, nothing in flight: stopped and resumed | `resume-ok` 23:35:25Z |
| **2026-12-14 00:11:40Z** | **04:30Z** | **04:35:29Z: waiting, "in-flight tasks without a process (local_bash)"**: listed idle, 0 shells, `inFlight` 1 | **bound reached: stopped at 05:31:34Z and resumed; `resume-ok` 05:31:40Z (case B)** |
| 2026-12-14 06:00:36Z (server error) | — | 06:02:41Z: waiting, "background work under observation" (listed busy, working; 9 shells, `inFlight` 11, of which 2 unattributed: live agents in a running turn) | went on by itself at 06:02:59Z |
| 2026-12-14 06:22:11Z, 06:50:51Z, 06:50:52Z | 10:30Z | 10:35:15Z: listed idle, nothing in flight: stopped and resumed | `resume-ok` 10:35:21Z |
| **2026-12-14 12:29:55Z** | **15:30Z** | **15:35:24Z: waiting, "in-flight tasks without a process (local_bash)"**: listed idle, 0 shells, `inFlight` 1 | **bound reached: stopped at 16:31:30Z and resumed; `resume-ok` 16:31:36Z (case C)** |
| — | — | stop requested 2026-12-14 17:22:25Z (the user's pause); re-armed 20:06:35Z | — |
| 2026-12-15 00:55:37Z, 01:05:47Z | 02:30Z | 02:35:10Z: waiting, "background work active" (gate p7) | a check-in about the gate (`bgpshyuo1`, "still running after 4h 45m") at 03:05:46Z; resolved 03:06:13Z |
| 2026-12-15 06:27:33Z | 08:00Z | 08:05:20Z: waiting, "background work active" (gate p7 again) | a check-in about the gate (`bjv76zdnb`, "still running after 4h 1m") at 09:29:21Z; resolved 09:29:57Z |
| 2026-12-15 16:37:52Z, 17:22:28Z | 19:20Z | 19:25:01Z: waiting, "background work active" (gate p8) | still waiting when stopped on the user's order at 21:11:39Z |

**Checks against the transcript:**
- The main thread has 25 API errors from 2026-12-12 03:53Z to the time of writing: 24 five-hour
  refusals and one server error. All 25 are in the ledger, so none was missed.
- Each reset agrees with the refusal row's `resetsAt` (§7.6).

### 4.2 Case A, step by step (2026-12-13; event `7043feee-5e11-4f5c-966a-48782c7bab12`)

| Time | What happened | Source |
| --- | --- | --- |
| 15:58:05Z–15:59:42Z | The session launched five background sub-agents for step 7h: `a42bcc6b0a0998fcb` "7h capacity tests module", `a89b8f8bc56e3a5fe` "7h physical store tests module", `a8f1d3a345e865d7d` "7h deferral and link tests", `a825b886f467ba22f` "7h executor grants tests module", `aad3f0d3ab8cba5e8` "7h lifecycle and CLI recovery tests" | transcript |
| 16:09:33Z–16:10:30Z | The usage limit refused each sub-agent's next request. Each sub-agent transcript ends with that API error: `a825b88` at 16:09:33.262Z, `a8f1d3a` 16:09:37.687Z, `a42bcc6` 16:09:54.665Z, `aad3f0d` 16:10:06.658Z, `a89b8f8` 16:10:30.279Z | sub-agent transcripts |
| 16:09:33.271Z, 16:09:37.691Z | The failure notices of `a825b88` and `a8f1d3a` were enqueued in the main thread, during a running turn | transcript (`queue-operation`) |
| 16:09:54.443Z–16:09:54.582Z | The main thread compacted (`compact_boundary` 16:09:54.515Z) and sent its next request (`api-request` 16:09:54.582Z) | transcript |
| 16:09:54.671Z | The failure notice of `a42bcc6` was enqueued | transcript |
| **16:09:55.054Z** | **The main request was refused: "You've hit your 5-hour limit · resets 6:30pm (UTC)"** (`resetsAt` 1797186600 = 18:30:00Z) | transcript; ledger 139 |
| 16:09:55.130Z | The turn ended: a `turn_duration` row with `pendingBackgroundAgentCount: 5` | transcript |
| 16:09:55.143Z–16:09:55.180Z | The three queued notices were dequeued and written as `user` rows with `queueTranscriptOnly: true`. No request followed | transcript |
| 16:10:06.663Z–16:10:06.677Z | The notice of `aad3f0d` was enqueued, dequeued and written the same way | transcript |
| 16:10:30.284Z–16:10:30.299Z | The notice of `a89b8f8` was enqueued, dequeued and written the same way | transcript |
| 16:10:30Z–18:51:41Z | No main-thread row at all for 2 h 41 min, and no daemon line for the session | transcript; daemon log |
| 18:30:00Z | The reset | refusal row |
| **18:35:13.771Z** | **The watchdog looked: listed `idle`/`blocked`, 0 shells, `inFlight` 2 (`local_agent`), unattributed 2. It decided "waiting: in-flight tasks without a process (local_agent)"** | ledger 140–141 |
| about 19:31Z | When the bound would have ended the wait *(inference from the code, and from cases B and C)* | — |
| 18:51:41.968Z | The user's typed prompt (`origin.kind: "human"`, `promptSource: "typed"`): "The watchdog hasn't resume your development, but my usage has been reset. This is a manual resume instruction. DO NOT distract from the developement and investigate the reason why the watchdog hasn't fired. A separate session will make the investigation." | transcript |
| 18:52:15.145Z | A model response. The watchdog resolved the event at 18:52:45Z: "went on after the reset: … turn started by a typed prompt …" | transcript; ledger 142 |
| 18:52:59Z–18:53:13Z | The session resumed all five sub-agents with SendMessage ("Resuming agent a42bcc6", …) | transcript |

- **Which two tasks were counted is not recorded:** the job state at 18:35Z was not captured.
- The two notices that arrived after the refused turn had ended (`aad3f0d`, `a89b8f8`) are the
  likely ones *(inference)*. No single rule fits all three cases' counts (§7.3).

### 4.3 Case B, step by step (2026-12-14; event `2f8fa7fa-2485-4d4d-9d84-15c0e2a2126e`)

| Time | What happened | Source |
| --- | --- | --- |
| 2026-12-13 23:35:19Z | The watchdog resumed the session after the 23:30Z reset | ledger 150–155 |
| 00:10:41Z–00:11:22Z | Five background sub-agents failed at the limit: `aab1c71c2a0d41811` "K-D IT-2-03, IT-2-07, inventory", `afaf915d2a8900e7a` "K-C IT-2-24 and held_command", `a1dd8bcd3dfda6256` "K-B2 IT-2-17 store, IT-2-25", `a9da3640a7d227e73` "K-A IT-2-13 e-i and IT-2-20", `a9c5052e7e72526a0` "K-B1 IT-2-21 backlog test". Their notices were enqueued during a running turn | transcript |
| 00:11:40.015Z | All five notices were `remove`d from the queue: attached to the main thread's next request | transcript |
| **00:11:40.375Z** | **That request was refused: "resets 4:30am (UTC)"** (`resetsAt` 04:30:00Z) | transcript; ledger 156 |
| 00:40:42.476Z | A check-in about the background command `bdm38jkhm` ("Queue module 1 nokill run after product sync", "still running after 31m") was enqueued. It was never dequeued | transcript |
| 01:39:42.649Z | `bdm38jkhm` completed ("completed (exit code 0)"), and its notice was enqueued. At 01:39:42.673Z the check-in was removed. The completion notice was never dequeued or removed | transcript |
| 00:11:41Z–05:31:36Z | Only those three queue rows in the main thread; no turn, and no daemon line for the session | transcript; daemon log |
| 04:30:00Z | The reset | refusal row |
| **04:35:28.985Z** | **Listed `idle`/`blocked`, 0 shells, `inFlight` 1 (`local_bash`), unattributed 1: "waiting: in-flight tasks without a process (local_bash)"**; again at 05:05:31Z | ledger 157–160 |
| **05:31:34.549Z** | **The bound had passed. `stop` (still `inFlight` 1, unattributed 1), resume launched at 05:31:34.740Z, `resume-ok` at 05:31:40.657Z** | ledger 161–166 |
| 05:31:36.924Z | The resume prompt's row (`origin.kind: "human"`, `promptSource: "typed"`, with the nonce) | transcript |

The counted task was `bdm38jkhm` *(inference: the only background command, and the only task,
that ended after the refusal)*. Its process had been gone since 01:39:42Z, almost three hours
before the reset.

### 4.4 Case C, step by step (2026-12-14; event `bbe6ee9a-94b0-40ea-8371-4a3111b5aa06`)

| Time | What happened | Source |
| --- | --- | --- |
| 11:54:10Z, 12:12:01Z | Sub-agent K-B2 (`a1dd8bcd3dfda6256`, "K-B2 IT-2-17 store, IT-2-25") "is waiting on its own background work". Its command `b2zclitkb` ("Run IT-2-25 in full, then the store module's second full run") had started at 12:11:45Z | transcript |
| **12:29:55.869Z** | **The main request was refused: "resets 3:30pm (UTC)"** (`resetsAt` 15:30:00Z) | transcript; ledger 182 |
| 12:33:38.540Z | `b2zclitkb` completed. Its notice was enqueued, and at 12:33:38.622Z it was `remove`d: delivered to K-B2, whose transcript shows it at 12:33:38.621Z | transcript; K-B2's transcript |
| 12:33:39.371Z | K-B2's next request was refused, and K-B2 failed | K-B2's transcript |
| 12:33:39.375Z–12:33:39.384Z | K-B2's failure notice was enqueued, dequeued, and written with `queueTranscriptOnly: true`. No request followed | transcript |
| 12:33:39Z–16:31:32Z | No turn and no daemon line. The only row is a `<synthetic>` assistant row, "No response requested.", at 16:31:32.553Z, written as part of the resume | transcript; daemon log |
| 15:30:00Z | The reset | refusal row |
| **15:35:24.630Z** | **Listed `idle`/`blocked`, 0 shells, `inFlight` 1 (`local_bash`), unattributed 1: "waiting: in-flight tasks without a process (local_bash)"**; again at 16:05:27Z | ledger 183–186 |
| **16:31:30.637Z** | **`stop` (still `inFlight` 1), resume launched at 16:31:30.770Z, `resume-ok` at 16:31:36.489Z** | ledger 187–192 |
| 16:31:32.863Z | The resume prompt's row | transcript |

The counted task was `b2zclitkb` *(inference: the only background command that ended after the
main refusal)*. K-B2 itself, a `local_agent`, was not counted, although its failure notice was also
written transcript-only.

### 4.5 Excerpts

**Ledger 141**, the `waiting` record of case A (abridged; fields reordered):

```
{"t": "2026-12-13T18:35:13.969Z", "ev": "waiting", "event": "7043feee-5e11-4f5c-966a-48782c7bab12",
 "reason": "in-flight tasks without a process (local_agent)", "since": "2026-12-13T18:35:13.771Z",
 "attention": false,
 "observed": {"pid": 3253565, "status": "idle", "state": "blocked", "shells": 0, "commands": [],
              "inflight_tasks": 2, "inflight_kinds": ["local_agent"], "unattributed": 2,
              "job_state": "blocked"}}
```

**Ledger 161**, the `stop` record of case B, 61 minutes after the reset (abridged):

```
{"t": "2026-12-14T05:31:34.549Z", "ev": "stop", "rc": 0, "stdout": "stopped a88edf4a\n",
 "observed": {"pid": 373861, "status": "idle", "state": "blocked", "shells": 0, "commands": [],
              "inflight_tasks": 1, "inflight_kinds": ["local_bash"], "unattributed": 1,
              "job_state": "blocked"}}
```

Ledger 158, 184 and 187 are the same, with pid 373861 (case B) or 577533 (case C) and one
`local_bash`.

**A sub-agent's failure notice** (case A, `a89b8f8`, as written in the main thread; abridged):

```
<task-notification> <task-id>a89b8f8bc56e3a5fe</task-id> … <status>failed</status>
<summary>Agent "7h physical store tests module" failed: Agent terminated early due to an API error:
You've hit your 5-hour limit · resets 6:30pm (UTC) (error type rate_limit, HTTP 429, request id …,
model sent to the API: claude-opus-5-5)</summary>
<note>A task-notification fires each time this agent stops with no live background children of its
own…
```

**The row that holds it** (16:10:30.299Z; fields reordered, content abridged):

```
{"type": "user", "timestamp": "2026-12-13T16:10:30.299Z", "origin": {"kind": "task-notification"},
 "promptSource": "system", "rowSource": "recorded",
 "queueTranscriptOnly": true, "queueSkipAttachments": true,
 "message": {… "<task-notification> <task-id>a89b8f8bc56e3a5fe</task-id> …"}}
```

**A refusal row** (2026-12-15 17:22:28.073Z; fields reordered, others left out):

```
{"type": "assistant", "isApiErrorMessage": true, "error": "rate_limit", "apiErrorStatus": 429,
 "apiErrorType": "rate_limit_error", "apiError": "usage_limit_reached",
 "apiErrorParams": {"rate_limit_info": {"status": "rejected", "resetsAt": 1797362400,
                                        "rateLimitType": "five_hour", …},
                    "plan_limit_line": "You've hit your 5-hour limit · resets 7:20pm (UTC)"},
 "message": {"model": "<synthetic>", "content": [{"type": "text",
             "text": "You've hit your 5-hour limit · resets 7:20pm (UTC)"}], …},
 "version": "2.1.339"}
```

### 4.6 What the three cases had in common, and how they differ from real work

**Common to A, B and C:**
- The session was listed `status: idle`, `state: blocked`, and its job state was `blocked`.
- No Bash-tool shell ran under the session process, and `inFlight.tasks` was 1 or 2.
- Background tasks had ended after the main thread's last request before the reset, and no
  further main-thread request was made before the reset (§7.3).
- The counted tasks stayed counted until the watchdog stopped the session (ledger 161, 187).

**How real work looked to version 3:**
- **A gate:** listed `busy`, one shell, active (hundreds of CPU seconds in the window),
  unattributed 0 (ledger 106, 123, 131, 200, 206, 218).
- **Live agents in a running turn** (2026-12-14 06:02:41Z, after a server error): listed
  `busy`/`working`, 9 shells, `inFlight` 11 (`local_agent`, `local_bash`), unattributed 2. The
  session went on by itself 18 s later (ledger 169–170).
- **The four other times sub-agents' notices were written transcript-only after a refusal**
  (2026-12-13 19:41Z, 2026-12-14 06:24Z to 06:47Z, 2026-12-15 00:55Z and 16:37Z):
  - but a later main-thread request was made before the reset;
  - no stale task was counted at the next reset (ledger 150, 176, 200, 218).

### 4.7 Ruled out

- **The watchdog process:**
  - alive throughout: pid 2380338 from 2026-12-12 03:53:01Z to 2026-12-14 17:22:36Z, and pid 1786
    from 2026-12-14 20:06:35Z to 2026-12-15 21:11:39Z;
  - no `step-error`, `cli-failed`, `cli-unparsable`, `terminal` or `resume-unverified` record in
    the ledger, and no `step-error` in `watchdog.out`.
- **Detection and parsing:** all 25 API errors were registered. Every reset read from the refusal
  text equals the row's `resetsAt`.
- **The resume path:** 5 of 5 resumes were verified within 6 s (2026-12-13 01:05Z and 23:35Z;
  2026-12-14 05:31Z, 10:35Z and 16:31Z).
- **Budgets:** 5 of 24 resumes were used by the first run, and none by the second. No event used
  more than one attempt.
- **Version and environment:** Claude Code 2.1.339 in every row. The disk was not full (the
  watchdog's writes worked throughout).
- **The CPU-busy waits:** gates p4–p8 used CPU throughout their waits. The project's rule never to
  interrupt a running gate required those waits.
- **The user:** in cases B and C, the user sent no input before the watchdog's resume (no typed
  row, and no daemon line). In case A, the user's own prompt ended the wait.

---

## 5. Causes

### D1: the in-flight count is taken as live work (primary; design defect)

- **The code.** `observe` sets `unattributed = max(0, tasks - len(cmds))` (`watchdog.py:1189`).
  `decide` waits while it is nonzero, for up to `unattributed_wait_seconds` after the reset
  (:1462-1467).
- **The assumption.** The module docstring (:64-65) names such tasks "agents, monitors": work that
  runs without a shell of its own and ends with a notice that starts a turn. The hour was meant as
  a safety bound, not as the expected wait.
- **The reality.** After a usage limit, the count held tasks that had already ended:
  - in case A, two of five sub-agents that the limit had terminated;
  - in case B, a command that had completed 2 h 50 min before the reset *(inference)*;
  - in case C, a sub-agent's command that had completed during the limit *(inference)*.

  No notice would come for any of them (D3).
- **The effect.** Each time, the resume waited for the bound: 61.5 minutes after the reset in
  cases B and C.

### D2: the rule outranks the CLI's own "idle" (design defect; rule order)

- `decide` checks `unattributed` (:1462) before "if not busy: proceed, nothing in progress"
  (:1468-1470).
- In all three cases the listing said `status: idle` (§4.6). Under that same status, version 3
  stopped and resumed the session five minutes after three other resets (2026-12-13 01:05Z and
  23:35Z, 2026-12-14 10:35Z).
- With the two rules in the other order, and nothing else changed, all three cases would have
  been resumed at about the reset plus 5 minutes *(inference from the code)*.
- It is not verified that `idle` excludes live sub-agents outside a turn (§7.5), so an `idle` rule
  alone is not yet a proven fix.

### D3: after a usage limit, Claude Code keeps ended tasks counted and their notices unsent (environment behaviour unknown to the design)

- Sub-agents fail at the limit (§7.1).
- After a refusal, their failure notices are written to the transcript with
  `queueTranscriptOnly: true`, and no request is made for them (§7.2).
- A command's completion notice can stay in the queue (case B), or be taken up by a sub-agent whose
  own request is then refused (case C).
- The job state keeps counting some of these tasks until a later main-thread request (§7.3). In
  all seven observations since version 3 was armed, a stale count remained at a reset exactly
  when tasks had ended after the main thread's last request before that reset.
- None of this was known when version 3 was designed on 2026-12-12. The second note's environment
  facts covered background commands only.

### D4: the requirements did not consider sub-agents or the limit's effect on notices (requirement defect)

- Version 3 implemented the second note's §8. That section deals with background *commands*:
  finite against open-ended, CPU and output, ending a command against stopping the session.
- It says nothing of sub-agents, monitors, or notices that a limit holds back.
- The session's use of background sub-agents grew with R2 Phase 7, from 2026-12-12 on, after
  those requirements were written.
- The "in-flight tasks without a process" rule was the design's own conservative addition. Its
  one-hour bound was chosen so that a live agent's notice would not be pre-empted, without any
  evidence of what such tasks are after a limit.

### D5: the tests encoded the wait as correct, in a fake that never shows the real state (verification defect)

- `test_in_flight_tasks_without_a_process_are_waited_for_up_to_their_bound`
  (`test_watchdog.py:1041-1050`) asserts no action for an hour for one `local_agent` without a
  shell. It passed, as designed.
- The fake CLI lists any session with in-flight work as `busy` (`fake_claude.py:31`; the test's
  `sync`, :207-212). So no test ever presented "listed idle with in-flight tasks", the state of all
  three cases.
- The live checks of versions 2 and 3 used Bash commands only. None involved a sub-agent or a
  usage limit, and a usage limit cannot be produced on purpose without exhausting the quota.

### D6: the bound and the silence hid the failure (visibility defect)

- **The ledger looks normal.** Each wait ended by itself in a `stop`, `resume-launch` and
  `resume-ok` sequence, exactly like a normal resume. The resolution, "resumed (…)", does not
  mention the wait. Only the `waiting` records and the 61-minute gap show the delay.
- **Nobody runs `check` while the session is blocked.** `check` would have exited 2 with STALLED
  from 30 minutes after each reset (§3.7). But the session cannot run it then, and its memory tells
  it to run `check` only once it is running again.
- **No notice reaches the user.**
  - The user noticed case A from their own usage reset ("The watchdog hasn't resume your
    development, but my usage has been reset.").
  - Cases B and C were found only by this investigation, on 2026-12-15.

### D7: nothing else rescues the session (environment interaction)

- **No notice starts a turn.** The counted tasks' notices had already been written
  transcript-only, held in the queue, or taken by a refused sub-agent (§7.2).
- **No check-in.** No background command was running.
- **No idle retirement.** The daemon did not retire the session in 2 h 41 min (A), 5 h 20 min (B)
  or 3 h 58 min (C) at its prompt (§7.7). A retirement would have let version 3 resume a stopped
  session at the reset plus 5 minutes.
- **The user's prompt masked case A.** It ended the wait after 16.5 minutes, and the ledger
  records it as "went on after the reset: … typed prompt", which reads like the system working.

---

## 6. Latent defects found on the way (they did not cause this failure)

### L1: `inFlight.queued` is not read

- The job state's `inFlight` has a `queued` field. It is 1 at the time of writing.
- Version 3 neither reads nor records it. So the ledger cannot show whether a notice was waiting in
  the queue in case B. The field's exact meaning is unverified.

### L2: the job state's `fan` does not mark ended tasks

- `fan` lists shells and agents with a `startedAt`, but no `endedAt` after they end (§7.9).
- Version 3 does not use it. A fix must not use it as a record of what runs.

### L3: `check` does not say who asked for a stop

- The NOT ARMED line gives only the exit reason, `stop-requested`. It does not show the `.req`
  file's `by` and `reason`.
- The memory gives the session two rules (§3.10):
  - after the 2026-12-14 re-arm, re-arm when `check` exits 1, "unless the user stops it again";
  - never arm it on its own while the user has it stopped.

  From `check` alone, it cannot tell which of the two applies.
- At the time of writing, the watchdog is stopped on the user's order, and the session will most
  likely wake by itself when gate p8 ends (§9).

### L4: STALLED reaches only `check`

- The second note's visibility defect (its D3) is only partly fixed.
- `check` now flags a stall. But nothing brings the flag to anyone while the session is blocked
  (D6).

### L5: where a sub-agent's background command runs is unverified

- If a sub-agent's background command runs as a Bash-tool shell under the session process, version
  3 sees it and judges it like any command.
- If it does not, then a live sub-agent waiting on it is "without a process". A fix that ignored
  such tasks would then stop the session under it.
- The evidence is consistent with the first case, but is not proof: the 06:02:41Z observation of
  2026-12-14 shows 9 shells for 11 in-flight tasks of kinds `local_agent` and `local_bash`, during
  a running turn. Verify before relying on either case.

### L6: monitors are unobserved

- The docstring's other kind of task "without a process", monitors (the job state also has
  `drainableMonitors`), has never been observed in this session.
- How a monitor shows in `inFlight` and in the listing, and what a limit does to it, are unknown.

---

## 7. Environment facts established (Claude Code 2.1.339, 2026-12-12 to 2026-12-15)

### 7.1 Sub-agents at a usage limit

- A background sub-agent's next request after the limit is refused, and the sub-agent ends. Its
  transcript ends with the API-error row (§4.2).
- Its notice to the main thread reads
  `<status>failed</status> … Agent "<description>" failed: Agent terminated early due to an API error: You've hit your 5-hour limit · resets <time> (UTC) (error type rate_limit, HTTP 429, …)`.
  The note in the notice adds: "A task-notification fires each time this agent stops with no live
  background children of its own".
- A sub-agent that waits on its own background command makes no request meanwhile ("is waiting on
  its own background work"). It meets the limit at its next request, after that command ends
  (case C).
- The session can resume a failed sub-agent after the reset with SendMessage. It did so for all
  five at 2026-12-13 18:52:59Z–18:53:13Z, and each call returned `{"success":true,"message":"Resuming agent …"}`.

### 7.2 Task notifications after a refusal

Four outcomes were observed:

| Outcome | What the transcript shows | Observed |
| --- | --- | --- |
| **Attached** to a request of a running turn | the queue row `remove`, just before the request | 2026-12-14 00:11:40.015Z: five failure notices, then that request was refused (case B) |
| **Written transcript-only** | `dequeue`, then a `user` row with `queueTranscriptOnly: true`, `queueSkipAttachments: true`, `promptSource: "system"`, `rowSource: "recorded"` and `origin.kind: "task-notification"`; **no `api-request` follows** | all 16 such rows from 2026-12-12 03:53Z to the time of writing, all notices of sub-agents, each at or after a refusal: 2026-12-13 16:09:55Z (×3), 16:10:06Z, 16:10:30Z, 19:41:24Z (×2), 19:41:38Z, 19:41:52Z; 2026-12-14 06:24:31Z, 06:33:28Z, 06:36:07Z, 06:47:16Z, 12:33:39Z; 2026-12-15 00:55:37Z, 16:37:55Z |
| **Sent**, and refused before the reset | `dequeue`, a `user` row without `queueTranscriptOnly`, then an `api-request` and a refusal | 2026-12-11 19:43:19.893Z (a check-in about a background command); 2026-12-15 17:22:26.854Z (a background command's completion) |
| **Held** in the queue | `enqueue` only, never dequeued before the resume | 2026-12-14 00:40:42Z (a check-in) and 01:39:42.649Z (`bdm38jkhm`'s completion), case B |

- Sub-agents' notices after a refusal were always written transcript-only.
- Commands' notices were sent twice and held once.
- What decides between sent and held is unknown.

### 7.3 Stale in-flight tasks

**The counts at the three resets** were 2, 1 and 1. In each case there was no shell, and the
session was listed `idle`. The counts stayed until the session was stopped (ledger 161, 187).

**Which tasks were counted:**
- in case A, two of the five failed sub-agents (which two is unknown);
- in case B, `bdm38jkhm` *(inference)*;
- in case C, `b2zclitkb` *(inference)*.

No single rule explains which tasks stayed counted:
- in case A, two of five transcript-only agents stayed counted;
- in case C, the transcript-only agent K-B2 was not counted, but its command was.

**The pattern that fits all seven observations since version 3 was armed:**

| Refusal | Tasks that ended after the main thread's last request | A later main-thread request before the reset | Counted without a process at the reset plus 5 min |
| --- | --- | --- | --- |
| 2026-12-13 16:09:55Z | sub-agents `a42bcc6`, `aad3f0d`, `a89b8f8` | none | 2 `local_agent` (case A) |
| 2026-12-13 19:41:24Z | four sub-agents (notices 19:41:24Z–19:41:52Z) | 20:15:31Z, 20:40:40Z, 21:29:39Z (refused) | 0 |
| 2026-12-14 00:11:40Z | `bdm38jkhm` (01:39:42Z) | none | 1 `local_bash` (case B) |
| 2026-12-14 06:22:11Z | four sub-agents (notices 06:24:31Z–06:47:16Z) | 06:50:51Z, 06:50:52Z (refused) | 0 |
| 2026-12-14 12:29:55Z | `b2zclitkb` (12:33:38Z), K-B2 (12:33:39Z) | none | 1 `local_bash` (case C) |
| 2026-12-15 00:55:37Z | one sub-agent (00:55:37Z) | 01:05:47Z (refused) | 0 (`inFlight` 1 = the gate's shell) |
| 2026-12-15 16:37:52Z | one sub-agent (16:37:55Z); `bb8u9kk9n` (17:22:26Z), whose notice went out in the 17:22:26.949Z request | 17:22:26.949Z (refused) | 0 (`inFlight` 1 = the gate's shell) |

- A stale count remained exactly when tasks had ended after the last main-thread request, and no
  later main-thread request came before the reset.
- A later request cleared it, even a refused one *(inference from seven observations; Claude Code's
  internal rule is unknown)*.

### 7.4 `pendingBackgroundAgentCount`

- `system`/`turn_duration` rows carry `pendingBackgroundAgentCount` when background agents have not
  reported by the end of a turn. There are 35 such rows from 2026-12-12 03:53Z on, with values 1–5.
- The values at the refusals were:
  - 5 at 2026-12-13 16:09:55.130Z, when all five agents were failing or had failed;
  - 4 at 2026-12-13 19:41:24Z;
  - 1 at 2026-12-15 16:37:52.890Z.
- It counts agents that have not reported, not agents that are alive.

### 7.5 The listing

- **When nothing ran:** in all three cases, and at the three plain resumes, the listing said
  `status: idle`, `state: blocked`.
- **When something ran:** with a live background command, or a turn in progress, it said `busy`
  (all gate waits; 2026-12-14 06:02:41Z).
- **Not observed:** a live sub-agent outside a turn. Whether the listing says `busy` then is
  unknown.
- **The sample is small:** 24 `waiting` and 5 `stop` records.

### 7.6 The refusal row's reset instant

- Each five-hour refusal row carries the following:
  - `apiError: "usage_limit_reached"`;
  - `apiErrorParams.rate_limit_info`, with `status: "rejected"`, `resetsAt` (epoch seconds) and
    `rateLimitType: "five_hour"`;
  - `apiErrorParams.plan_limit_line`, which is the refusal text;
  - `quotaLimits`, with the same `resetsAt`.
- `resetsAt` matched the text's time in all 24 refusals since 2026-12-12 03:53Z. The resets were:
  - 2026-12-12: 19:30Z;
  - 2026-12-13: 01:00Z, 06:00Z, 11:40Z, 18:30Z, 23:30Z;
  - 2026-12-14: 04:30Z, 10:30Z, 15:30Z;
  - 2026-12-15: 02:30Z, 08:00Z, 19:20Z.
- So the exact reset instant is available without parsing the text.

### 7.7 The daemon did not retire the blocked session

- The daemon log has no `retire` line for the session after 2026-12-12 00:58:05Z ("bg retire
  a88edf4a: idle-prompt, idle 62m"). That includes the session's idle periods at its prompt in
  cases A (2 h 41 min), B (5 h 20 min) and C (3 h 58 min).
- Why it did not retire the session is unknown *(possibly the blocked state, or the in-flight
  count)*.
- The other lines for the session are the stops and resumes of §4.1, and the user's resume of
  2026-12-14 20:03:48Z.

### 7.8 Rows around a resume

- A prompt passed by `claude --bg --resume` lands as a `user` row with `origin.kind: "human"` and
  `promptSource: "typed"`, like a typed prompt. Version 3 tells them apart by its nonce marker.
- Before the resume prompt, a `<synthetic>` assistant row "No response requested." may appear
  (2026-12-14 16:31:32.553Z). It is not a model response.

### 7.9 The job state's `fan`

- `fan` holds the session's todos (227 at the time of writing) and its shells and agents.
- Entries of tasks that have ended have no `endedAt`. At the time of writing it still lists, with
  no `endedAt`:
  - `bb8u9kk9n`, which ended at 2026-12-15 17:22:26Z;
  - the agent `ad5fa431f11f418cb`, which failed at 16:37:55Z.

  The state file was last written at 17:22:28Z.

---

## 8. What a fix must address (requirements, not a design)

1. **Don't let a count without a process hold the resume after a five-hour reset.**
   - After a usage limit, the job state's in-flight count is not evidence of live work (§7.3).
   - A task counted in `inFlight` with no process may delay the normal resume only on positive
     evidence that it is alive, and never past a short bound.
2. **Use signals that differed in all three cases.** Verify each on the installed version before
   relying on it:
   - the listing's `status`: `idle` in all three cases, and `busy` whenever a command ran or a
     turn was in progress (§7.5);
   - the absence of any Bash-tool shell under the session process;
   - the main transcript after the refusal: the counted tasks' notices (`completed`, or `failed`
     with "terminated early due to an API error"), written transcript-only or held (§7.2);
   - the sub-agents' own transcripts, whose last row is an API error (§7.1);
   - whether any main-thread request followed the tasks' ends before the reset (§7.3);
   - `inFlight.queued` (L1).

   Don't rely on `fan` (§7.9), or on `pendingBackgroundAgentCount` alone (§7.4).
3. **Keep waiting where work is real.**
   - Never interrupt a CPU-busy command (a gate, a kernel pytest), whether the session or a
     sub-agent started it.
   - A sub-agent can be alive at a reset only while it waits on a background command of its own
     *(inference: any request it makes before the reset is refused, and it ends)*. That command
     must be seen and judged like any command (L5).
   - Keep waiting for a turn in progress (listed busy, with turn rows after the reset), as now.
4. **Decide the order of the rules deliberately.** A session listed `idle`, with no process and
   only stale counts, must take the normal path: stop and resume at the reset plus the grace
   period.
5. **Make every delay visible.**
   - Record the length of each wait in its resolution, and mark a resume that a bound delayed.
   - Make a stall reach the user without depending on the blocked session (D6, L4).
6. **Tests to add or change:**
   - (a) case A: five sub-agents fail at the limit, with their notices transcript-only, two
     counted, listed idle and no shell. Resume at the reset plus the grace;
   - (b) case B: a background command completes after the refusal, its notice is held in the
     queue, one is counted and the session is listed idle. Resume at the reset plus the grace;
   - (c) case C: a sub-agent's command completes during the limit and the sub-agent fails; one
     `local_bash` is counted and the session is listed idle. Resume at the reset plus the grace;
   - (d) the contrasting observations (§7.3): a later refused request clears the count, and the
     normal resume follows;
   - (e) a live sub-agent waiting across the reset on a CPU-busy command of its own: wait for the
     active shell, then take the normal path;
   - (f) live agents during a running turn (2026-12-14 06:02Z: listed busy and working,
     unattributed 2): no interruption;
   - (g) change `test_in_flight_tasks_without_a_process_are_waited_for_up_to_their_bound`, and let
     the fake CLI list a session `idle` while `inFlight` counts tasks (today `fake_claude.py:31`
     lists it `busy`);
   - (h) `check` and `status` show a resume delayed by a bound.
7. **On the session side**, only through memories the user requests:
   - the memory's sentence "When nothing runs, … it stops and resumes the session" must be true of
     the fixed version;
   - resolve the re-arm rule against a stop the user ordered (L3).
8. **Re-verify the environment facts the fix relies on** (§7), on the installed version, within the
   usage limits.
   - The facts about the limit cannot be reproduced without exhausting the quota.
   - Take them from real events, as this note does, and say so.

---

## 9. State at the time of writing (2026-12-15, about 21:45Z)

**Watchdog:**
- Stopped. The stop request `stop-requests/20261215T211115.820776Z.req` reads
  `{"by": "user (via separate session 654de704)", "reason": "the user ordered the watchdog terminated so that its issue can be fixed; do not re-arm until the user says so"}`.
- The run (pid 1786) exited at 21:11:39.798Z.
- `check` exits 1, with this line:

  ```
  NOT ARMED: the last run (pid 1786) exited at 2026-12-15T21:11:39.798Z: stop-requested. Nothing restarts it: arm it again deliberately (`watchdog.py arm --by <who>`) after reading why it stopped
  ```

- The event open at the stop, `ee944d6e-3810-4174-863b-063b7e90bd8f`, was a wait by design:
  - refusal at 17:22:28.073Z, reset at 19:20Z;
  - waiting since 19:25:01.832Z on "background work active: … gate.sh p8 all (pid 1432953)".
- The ledger has 225 records. The last run made no resume.
- The user's decision: no re-arm until the user says so.

**Session `a88edf4a`:**
- Running: pid 478, listed `busy`/`blocked`.
- The job state is `blocked` ("resets 7:20pm (UTC)"), with
  `inFlight {"tasks": 1, "queued": 1, "kinds": ["local_bash"], "drainableMonitors": 0}`. The file
  was last written at 17:22:28Z.
- The one live background command is gate p8: task `b50kzodv8`, shell pid 1432953,
  `cd /home/agent/orbital-clone && timeout 36000 .tmp/r2/gate.sh p8 all`, running since 15:32:04Z.
  Its timeout ends it by 2026-12-16 01:32:04Z at the latest.
- The transcript has 679,005,629 bytes. Its last row is the refusal at 17:22:28.073Z.
- **What comes next** *(inference)*:
  - The reset (19:20Z) has passed, so the next task notification will most likely start an
    accepted turn. That notification is either gate p8's completion or a check-in about gate p8.
  - In the five earlier gate waits of version 3, such a notice continued the session each time
    (§4.1): four times a check-in, 4 h 1 min to 4 h 45 min into the gate, and once the gate's
    completion.
  - No check-in about gate p8 has come since the 17:22:28Z refusal, although the gate has run for
    more than 6 h. Check-in timing is irregular.
  - So the session will not stay idle during the fix: it will most likely wake by itself, at the
    latest when gate p8 ends.
  - On that turn its memory tells it to run `check`. `check` will exit 1 with `stop-requested`,
    without saying that the user ordered the stop (L3).

**Checkpoint:** `state: RUNNING`, last written at 16:10:33Z.

**Repositories:**
- **Original** (`/home/albusxiao/orbital`): `dev/advance` at `6e260d6`, 228 commits ahead of
  `origin/dev/advance`, not pushed. This note's commit goes on top of it.
- **Clone:**
  - `dev/advance` at `e8d8255`, 203 commits ahead of `42b98c9`;
  - the session's work in progress is uncommitted in 5 files;
  - it has neither `6e260d6` nor this note's commit.

**Disk:** `/dev/vdf` holds the original checkout and both views of `.tmp/`. It had 1,092 MB free
at 21:31Z, falling while gate p8 runs. The root overlay, with the transcripts, has 14 GB free.

**Files this investigation left:** `/home/agent/orbital-clone/.tmp/devsession/v3note-scan-20261215T2130Z.txt`.
- It holds 284 lines: the main-thread rows of the failure windows.
- CONSTRICTION.md keeps temporary files, so it stays.

**Other sessions:** this investigation session, `654de704`. The others listed are done, stopped
or failed: `e0997ac9`, `afa22a6a`, `b9738bad`, `259a6bf4`.

**Environment:** Claude Code 2.1.339.

---

## 10. How to re-check the evidence (read-only)

These commands take no lock and change nothing. Of the watchdog's other read-only commands,
`status` briefly takes the lock when no run holds it and reads the whole transcript, and `plan`
runs `claude agents`. While a gate runs, run the transcript scan niced, and never scan `.tmp/`
recursively (§11).

```
# The verdict line (exit status 0 armed, 1 not armed, 2 flagged)
/usr/bin/python3 -I /home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py check

# Events, waits, stops and resumes since version 3 was first armed (record 98 on)
/usr/bin/python3 -I -c "
import json,sys
for i,l in enumerate(open(sys.argv[1]),1):
    r=json.loads(l)
    if i<98: continue
    e=r['event'] if isinstance(r.get('event'),dict) else {}
    o=r.get('observed') or {}
    print(i, r['t'], r['ev'], r.get('note') or r.get('reason') or '', e.get('status') or '',
          {k:o.get(k) for k in ('status','shells','inflight_tasks','inflight_kinds','unattributed')} if o else '')
" /home/agent/orbital-clone/.tmp/devsession/watchdog/ledger.jsonl

# The job state's in-flight count
/usr/bin/python3 -I -c "
import json; d=json.load(open('/home/agent/.claude/jobs/a88edf4a/state.json'))
print(d['state'], d.get('inFlight'))"

# The session's direct children (the pid comes from: claude agents --json --all)
ps -o pid,lstart,args --ppid <session pid>

# Main-thread rows of a time window: refusals, queue operations, transcript-only notices
# (one pass over ~680 MB; give the window as ISO prefixes)
nice -n 19 ionice -c 3 /usr/bin/python3 -I -c "
import json,re,sys
path,lo,hi=sys.argv[1:4]
tid=re.compile(rb'<task-id>([a-z0-9]+)</task-id>')
for raw in open(path,'rb'):
    i=raw.find(b'\"timestamp\":\"')
    if i<0: continue
    ts=raw[i+13:i+36].decode('ascii','replace')
    if not lo<=ts<=hi: continue
    d=json.loads(raw)
    if d.get('isSidechain') or d.get('type') in ('attachment','progress'): continue
    m=tid.search(raw)
    print(ts, d.get('type'), d.get('subtype') or d.get('operation') or '', m.group(1).decode() if m else '',
          'transcript-only' if d.get('queueTranscriptOnly') else '',
          'API-ERROR' if d.get('isApiErrorMessage') else '',
          d.get('pendingBackgroundAgentCount') or '')
" /home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl 2026-12-14T00:09 2026-12-14T05:32

# A sub-agent's last rows (case A: a42bcc6b0a0998fcb a89b8f8bc56e3a5fe a8f1d3a345e865d7d a825b886f467ba22f aad3f0d3ab8cba5e8)
tail -n 2 /home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051/subagents/agent-<id>.jsonl | cut -c1-400

# Daemon lines for the session
grep a88edf4a /home/agent/.claude/daemon.log | tail -n 20
```

---

## 11. Constraints any fix must respect

- **CONSTRICTION.md** (in the root of both the original repository and the clone) binds all work.
  It overrides prompts and plans:
  - temporary files go only under `.tmp/` beneath the project root, and are never removed;
  - never use `git config`, `push`, `branch`, `checkout` or `switch`;
  - `git reset` only with explicit permission;
  - one file per commit, with `add:`/`change:`/`remove:` subjects;
  - on a conflict, stop and report.
- **Where work happens:**
  - develop only in the clone, `/home/agent/orbital-clone`;
  - the original checkout is written only for delivery and for what the user directs explicitly,
    such as these notes;
  - the clone's `.tmp/` is a bind mount of the original's, on `/dev/vdf`.
- **Settings:**
  - don't change user-level Claude Code settings, including workspace trust in `~/.claude.json`;
  - `/home/albusxiao/orbital` and `/` are trusted.
- **Usage limits:**
  - never circumvent them;
  - the one authorized probe call has been used;
  - live checks that need a model call need the user's consent.
- **Running gates:**
  - never interrupt a running kernel pytest or gate, and never run kernel tests while a kernel gate
    runs;
  - beside a gate, scan only named files, niced. A recursive scan stalled `/dev/vdf` and failed a
    gate once, on 2026-12-15.
- **The session's background commands and sub-agents belong to the session.** Stopping the
  session, or ending one of them, changes its work. Ask the user before any live test that touches
  the session.
- **Disk:** `/dev/vdf` is nearly full (about 1.1 GB free and falling while gate p8 runs). Keep test
  output small.
- **The user's current decisions:**
  - the watchdog stays stopped until the user says otherwise;
  - the user gives the development session no instruction during the fix.
- **What the development session learns:** only what the user decides, through memories the user
  requests.
- **Scope:** the user deferred the fix to a separate step. Tracking this note in the original
  repository is the only change of the step that wrote it.
