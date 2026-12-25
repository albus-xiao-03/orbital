# Development-session continuation watchdog, version 4: failure note for 2026-12-20 (no resume after two resets: the resume budget, counted over every run since 2026-12-08, had run out)

A separate investigation session (Claude Code background job `654de704`) wrote this note on
2026-12-21 at about 07:10Z, at the user's request and before any fix. The same session wrote
versions 2, 3 and 4 of the watchdog, the notes on versions 2 and 3, and the memory that tells the
development session how to use the watchdog (§3.9).

- **Where it lives.** The user decided on 2026-12-09 that a watchdog failure note is not a
  temporary file. Like the first three notes, this one is tracked in the original repository
  (`/home/albusxiao/orbital`, branch `dev/advance`) under `notes/`. This step does not place it in
  the development clone.
- **The earlier notes.**
  - `notes/devsession-watchdog-failure.md` (commit `ae28f74`) records version 1's failure of
    2026-12-09.
  - `notes/devsession-watchdog-v2-failure.md` (commit `6e260d6`) records version 2's failure of
    2026-12-11.
  - `notes/devsession-watchdog-v3-failure.md` (commit `57b5583`) records version 3's failures of
    2026-12-13 and 2026-12-14. Version 4 was written to fix them.
  - This note is self-contained: it repeats what it needs from all three.
- **Who may know what.** For the first failure, the user directed that the development session
  learn only four things, through memories the user requests: that the failure happened, that it
  was fixed separately, that the note exists, and that committing the note changed the original
  repository. This step writes no memory. What the session learns about this failure is the user's
  decision.
- **What else changed.**
  - On the user's order, this session stopped the watchdog before writing this note. It filed a
    stop request at 2026-12-21 06:53:22Z, and the run exited at 06:53:40.223Z (§9).
  - Nothing else changed: the watchdog's code and tests, the checkpoint, the development session
    and the memories are as they were. The ledger gained only the stopped run's own `exit` record.
  - This investigation wrote no file of its own. Claude Code kept one oversized command output of
    this session in the session's own folder (§9).

Conventions in this note:
- All times are UTC. Each time carries its date unless its paragraph or table names the day.
- "The session" means the development session `a88edf4a-48bd-428d-b2b3-3f1cb5195051`.
- "The watchdog" or "version 4" means
  `/home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py` with `VERSION = "4"`, an
  untracked temporary harness in the development clone. "Version 1", "version 2" and "version 3"
  are its predecessors, kept read-only in `watchdog/v1/`, `watchdog/v2/` and `watchdog/v3/`.
- `watchdog.py:N` means a line of version 4 as it was when this note was written (sha256 in §3).
  `test_watchdog.py:N` means a line of its tests in `watchdog/tests/`.
- "Ledger N" means record N (counted from 1) of `watchdog/ledger.jsonl`. "Resume #N" means the
  N-th `resume-launch` record in it.
- A **run** is one `watchdog.py run` process, from its `start` record to its `exit` record. Nine
  runs, of all four versions, have written to the one ledger since 2026-12-08 (§4.5).
- **Failure 1** and **failure 2** are the missing resumes after the resets of 2026-12-20 09:10Z
  and 20:40Z.
- Statements marked *(inference)* were not verified directly.

Contents: §0 summary · §1 context · §2 objective · §3 implementation · §4 evidence · §5 causes ·
§6 latent defects found on the way · §7 environment facts established · §8 what a fix must address ·
§9 state at the time of writing · §10 how to re-check · §11 constraints on any fix.

---

## 0. Summary

**What failed.**
- Twice on 2026-12-20, version 4 did not resume the session after a five-hour reset. At the reset
  plus 5 minutes, each run ended itself with the terminal reason `resume-budget-exhausted`. It did
  not look at the session, and it did not try a resume:

  | | Failure 1 | Failure 2 |
  | --- | --- | --- |
  | Refusal (five-hour limit) | 2026-12-20 07:31:45Z | 2026-12-20 19:31:06Z |
  | Reset | 09:10Z | 20:40Z |
  | Run | run 7, pid 2106974, armed 2026-12-16 03:05:59Z on the user's instruction | run 8, pid 3579057, armed 2026-12-20 15:52:28Z by the session |
  | The run ended (`terminal`, `exit`) | 09:15:15Z | 20:45:08Z |
  | The session went on | 15:51:39Z: the user typed a manual resume | 2026-12-21 06:44:34Z: the user typed a manual resume |
  | Lost against a resume at the reset plus 5 min | 6 h 36 min | 9 h 59 min |

- Nothing was running in the session either time. The daemon had already retired it for
  idleness (08:32:02Z and 20:31:41Z), so a resume would not even have needed a stop.
- After each failure the session, on its first turn, ran `check`, read
  `terminal:resume-budget-exhausted` (not a stop the user requested) and re-armed the watchdog, as
  its memory directs. The run armed at 15:52:28Z failed the same way at its first resume attempt
  (failure 2). The run armed at 2026-12-21 06:45:05Z would have too *(inference from the code)*;
  this session stopped it on the user's order at 06:53:40Z.
- Apart from the budget, version 4 did what it was built to do. Its first run met 20 resets from
  2026-12-16 to 2026-12-20 (§4.1):
  - 14 resumes, each launched 5 min 0 s to 5 min 22 s after its reset and each verified within
    6 s;
  - 5 times a task notification or the user's prompt continued the session, after waits for
    CPU-busy gates or for a turn in progress, as designed;
  - and failure 1.

**Why.**
1. **The budget counts every resume since 2026-12-08, across all runs.**
   - At its start, each run replays the whole ledger and puts every `resume-launch` record into
     `resume_times` (`watchdog.py:1113-1124`).
   - `attempt_resume` ends the run as soon as that list holds `max_resumes_total` = 24 entries
     (`watchdog.py:1774-1775`).
   - The ledger is append-only and shared by every run of every version. Re-arming starts a run
     that replays the same records. Nothing lowers the count: not a new arming, not a new horizon,
     not time.
   - Resume #24 was launched on 2026-12-20 at 04:15:01Z. From then on, no run could make a single
     resume.
2. **An exhausted budget is a terminal stop, taken before anything else.** The check is the second
   test in `attempt_resume`, ahead of any look at the session. Its answer is `terminal()`: the run
   records the reason and exits. A blocked or retired session is left as it is.
3. **Twenty-four fits neither the workflow nor a run's own lifetime.** The session reaches its
   five-hour limit in nearly every window: 20 resets in 4 days 2 hours, about one every 5 h 10 min
   (§7.1). A run may live 168 h (`max_lifetime_hours`), which holds about 32 such resets.
4. **No test covers the budget.** No test of any version mentions `max_resumes_total`,
   `resume-budget-exhausted` or the lifetime. Every scenario starts with an empty ledger
   (`test_watchdog.py:127-128`), and the test that reads the real ledger only checks that its
   events parse.
5. **The investigations ruled the budget out by counting it, and the last count was misread.**
   - Version 1's note: "the resume budget (3 of 24 used)". Version 2's: "5 of 24 resumes used (3 by
     version 1, 2 by version 2)", which shows the count spanning versions, without drawing the
     conclusion.
   - Version 3's note counted per run: "5 of 24 resumes were used by the first run, and none by the
     second". Its configuration table describes `max_resumes_total` as "resumes per run". The
     ledger then held 10 of 24.
   - Version 4 was written to resume at every reset, and nobody re-counted what that would cost.
6. **Nothing showed that the budget was running out, and re-arming looked like the remedy.**
   - `check` printed `ARMED … no open event` (exit 0) with 24 of 24 used. `status` shows
     `resumes_launched` but not the limit.
   - After each failure, `check`'s line named the reason and said "arm it again deliberately …
     after reading why it stopped". The session's memory says to re-arm after any stop the user did
     not request, and not to investigate the watchdog. Re-arming cannot help here, and nothing says
     so.
   - Nobody runs `check` while the session is blocked. Both stops were seen only when the user
     resumed the session by hand.

**Not the cause:**
- detection and parsing: both refusals were registered, 24 s and 0.3 s after their rows, and both
  resets were read correctly (the refusal text equals the row's `resetsAt`);
- the resume mechanism: 24 of 24 resumes were verified, the last on 2026-12-20 at 04:15:07Z;
- version 4's waiting rules: they never ran, since both runs ended before `observe`;
- the watchdog process: no `step-error` record in the whole ledger, and each run stepped until its
  terminal step;
- the sandbox restart of 2026-12-21 (06:37Z): after both failures;
- the Claude Code version: 2.1.339 throughout;
- the disk: the ledger was written throughout, and `/dev/vdf` has 8 GB free.

**Versions 1 to 4.** The first three failed on what to do while something looks in progress after
a reset. Version 4 handled that, and failed on a limit that all four versions carried:

| | Version 1 (failed 2026-12-09) | Version 2 (failed 2026-12-11) | Version 3 (failed 2026-12-13 and 2026-12-14) | Version 4 (failed 2026-12-20) |
| --- | --- | --- | --- | --- |
| A blocked session after the reset | gave up after 15 min on a busy session: terminal, the process exits | waited without limit while any background command ran | waited up to 1 h on in-flight tasks that had no process | gave up at once, without looking: terminal, the process exits |
| What it trusted | the listing's `busy` | Bash-tool shells and the `inFlight` count | the `inFlight` count, beyond the shells it could judge | a resume count summed over every run since 2026-12-08 |
| What was left | no watchdog at the next reset | a live watchdog that never acts | resumes about an hour late, three times | no watchdog, twice; each re-armed run unable to make a single resume |
| What hid it | gates that happened to finish just after resets | a gate that happened to finish just after the 15:30Z reset | the bound itself, and the user's own prompt in case A | a count that grew for 12 days; notes that counted it per run; `check` exit 0 |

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
| Watchdog directory | `/home/agent/orbital-clone/.tmp/devsession/watchdog/`: `watchdog.py`, `ledger.jsonl`, `watchdog.out`, `heartbeat`, `watchdog.lock`, `stop-requests/`, `tests/`, `v1/`, `v2/`, `v3/`, `v4-build/` |
| Transcript | `/home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl` (1.52 GB at the time of writing) |
| Job state | `/home/agent/.claude/jobs/a88edf4a/state.json` |
| Daemon log | `/home/agent/.claude/daemon.log` |
| Claude Code | 2.1.339, launcher `/home/agent/.local/bin/claude` |
| Earlier failure notes | `notes/devsession-watchdog-failure.md` (`ae28f74`), `notes/devsession-watchdog-v2-failure.md` (`6e260d6`), `notes/devsession-watchdog-v3-failure.md` (`57b5583`) |

### 1.2 How the session runs, how the limit shows, and what starts a turn

**Hosting.**
- A daemon hosts each background session as `claude bg-pty-host … -- <binary> --bg-spare`. The
  session's own process is that `claude bg-spare`.
- The daemon retires a session that has waited at its prompt for an hour: `bg retire a88edf4a:
  idle-prompt, idle 60m`, then `bg settled a88edf4a (done)` (§7.2). A session blocked by a usage
  limit waits at its prompt, so it is retired before its reset whenever the reset is more than an
  hour away.
- `claude stop <short>` ends a running session; the daemon log then shows `bg settled a88edf4a
  (killed)`.
- `claude --bg --resume <full-id> <prompt>` wakes a stopped or retired session under the same id,
  with its saved options. The daemon log shows `bg claimed-spare a88edf4a (fleet)`, and the CLI
  prints "note: woke session a88edf4a with its saved options (--agent, --effort,
  --permission-mode)". On a *running* session it would start a copy with a new id, so a running
  session must be stopped first.

**A refused request.**
- The transcript gets an `assistant` row with `isApiErrorMessage: true`, `error: "rate_limit"`,
  model `<synthetic>`, and the text `You've hit your 5-hour limit · resets <h[:mm]>am|pm (UTC)`.
- The same row carries the exact reset instant, `apiErrorParams.rate_limit_info.resetsAt` (epoch
  seconds).
- The turn ends, and the session waits at its prompt.

**What starts a turn.**
- A task notification: a background command finishing, a check-in about a long one, a background
  sub-agent finishing or failing, or a Monitor event.
- The user, by attaching and typing. On 2026-12-20 and 2026-12-21 the user typed, verbatim:
  "This is a manual earlier resume insturction. Safely resume the authorized development." Typed
  prompts with the same opening ("This is a manual earlier resume insturction. Safely resume t…",
  as the watchdog recorded them) started turns on 2026-12-16 and 2026-12-17 (§4.1).
- `claude --bg --resume <full-id> <prompt>`: the watchdog's way.
- Before the reset each such turn is refused. After the reset it is accepted.

**Background work in this workflow.** Gates (full test matrices, 1–10 h) run as background Bash
commands, and the session also runs background sub-agents. Neither played a part in this failure
(§4.7).

### 1.3 History of the watchdog

| When | What |
| --- | --- |
| 2026-12-08 04:10:41Z | Version 1 armed (run 1). Resumes #1–#3 that day |
| 2026-12-09 | Version 1 ended itself on a busy session twice (runs 1 and 2), and nothing resumed the session after the 17:30Z reset (first note, `ae28f74`) |
| 2026-12-10 03:33:19Z | Version 2 armed (run 3); stopped at R1a's delivery (22:08Z) and re-armed for R2–R4 (run 4, 23:26:28Z). Resumes #4–#5 on 2026-12-11 |
| 2026-12-11 20:50Z | Version 2 waited without limit on an open-ended background command after the reset (second note, `6e260d6`). The session stopped it at 23:53:08Z for the user's pause |
| 2026-12-12 03:53:01Z | Version 3 armed (run 5). Resumes #6–#10 on 2026-12-13 and 2026-12-14 |
| 2026-12-13, 2026-12-14 | Version 3 resumed about an hour late three times (third note, `57b5583`) |
| 2026-12-14 17:22:36Z | Stopped by the session for the user's second pause; re-armed 20:06:35Z (run 6, no resume) |
| 2026-12-15 21:11:39Z | Stopped by `654de704` on the user's order, so that version 3 could be fixed |
| 2026-12-15 22:30Z | Version 4 installed, unarmed; version 3 kept in `v3/`. The memory was updated at the user's request, 23:13Z–23:15Z |
| 2026-12-16 03:05:59Z | Version 4 armed (run 7, pid 2106974), by "user instruction 2026-12-16T03:05Z: re-arm after the storage change and the watchdog update, then resume" |
| 2026-12-16 to 2026-12-20 04:15Z | Run 7 meets 19 resets as designed, with resumes #11–#24 (§4.1) |
| **2026-12-20 09:15:15Z** | **Failure 1.** Run 7 ends: terminal `resume-budget-exhausted` |
| 2026-12-20 15:51:39Z | The user resumes the session by hand. The session re-arms the watchdog at 15:52:28Z (run 8, pid 3579057) |
| **2026-12-20 20:45:08Z** | **Failure 2.** Run 8 ends the same way, at its first resume attempt |
| 2026-12-21 06:37:11Z | The sandbox restarts |
| 2026-12-21 06:44:34Z | The user resumes the session by hand. The session re-arms the watchdog at 06:45:05Z (run 9, pid 2088) |
| 2026-12-21 06:46:13Z | The user asks `654de704` to explain the session's report of an exhausted resume budget |
| 2026-12-21 06:53:22Z | Stop requested by `654de704` on the user's order; run 9 exited at 06:53:40.223Z |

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
in a daemon-hosted session. No native auto-resume has been observed since: in both failures,
nothing resumed the session until the user typed.

**Where the budget comes from** *(inference: version 1's design is recorded only in its code and
in the first note)*.
- Version 1 (2026-12-08) met the requirement against "an uncontrolled restart loop" with several
  limits: attempts per event, backoff between attempts, a minimum interval between resumes, a stop
  after repeated refusals right after a resume, interruption resumes per day, a total of resumes,
  and a lifetime per run (§3.7).
- Of these, only the total spans runs, and only the total and the lifetime never recover.
- The module docstring does not mention the total. It lists "any terminal condition" and "its
  maximum lifetime" among the ways a run ends (`watchdog.py:21-23`). It describes the ledger's
  counting of resumes only as a guard against duplicates: "one resume attempt at a time, counted
  in the append-only ledger before it is launched" (`watchdog.py:106-108`).

**What version 4 was meant to add** (the third note's §8):
- never let a count without a process hold the resume after a reset;
- use signals that differ (the listing's `idle`, Bash-tool shells, the transcript, sub-agents' own
  transcripts);
- keep waiting where work is real: CPU-busy commands without limit, working sub-agents up to a
  bound, a turn in progress;
- send a session listed idle with nothing in progress down the normal path: a stop and resume at
  the reset plus the grace period;
- make every delay visible.

None of this touched the budget.

**What the session was promised.** The memory written for the session after the fix, at the
user's request (2026-12-15 23:13Z), says (§3.9): "Otherwise it resumes the session. When nothing
runs, or no turn follows within 5 minutes, it stops and resumes the session with its prompt, as
before. With nothing running, that is at the reset plus 5 minutes". In failures 1 and 2 nothing
ran, and no resume came.

---

## 3. Current implementation (version 4, unchanged since 2026-12-15 22:30Z)

**Files**, relative to the watchdog directory:
- `watchdog.py`: `VERSION = "4"`, 2320 lines, standard library only,
  sha256 `5c10d7586bac2f11bd5a2014c348f270d5f79318457754cce71ef27da51a70aa`.
- `tests/test_watchdog.py`: 2097 lines, 79 test functions (127 cases with their parameters),
  sha256 `ba53e2733353561052f2d424c3e31a52f694c8c75de87fe3664d10350b76745c`. All passed on
  2026-12-15; not re-run for this note.
- The fake CLI `tests/fake_claude.py`: 83 lines,
  sha256 `5c90343d819b0b98190b1439d505a1f931e1c2771e3212bee6895f6c7ac63a0f`, unchanged since
  version 2.
- Version 3, read-only: `v3/watchdog.py.v3`
  (sha256 `b19726132d60843914e27ac5d00e065f601a86f96bb046b70776560a7da4d810`),
  `v3/test_watchdog.py.v3` and `v3/fake_claude.py.v3`. Versions 1 and 2, read-only: `v1/`, `v2/`.
- `v4-build/`: the staging copy in which version 4 was built and tested.

**Footprint.**
- It writes only in its own directory (plus whatever `claude` itself writes), and it never reads
  credentials.
- It makes no model call except the one-time `probe-reset`, which was used on 2026-12-08.
- It ended no background command in production: the ledger has no `ending` record.

### 3.1 Process model

**`arm --by <who>`** (`cmd_arm`, :2086-2114):
- If the lock is held, it prints `{"armed": true, "already": true, …}` and changes nothing.
- Otherwise it appends an `armed` record with a horizon and spawns `python3 -I watchdog.py run`
  detached. The horizon (`arm_horizon`, :1954-1961) is the previous arming's, unless a terminal
  stop came after it; then it is the time of arming.
- It resets no count. There is none to reset: each run derives its count from the ledger when it
  starts (§3.4).

**`run`** (`Watchdog.run`, :1401-1423): it holds `flock` on `watchdog.lock`, runs `step()` every
30 s (`poll_seconds`), and touches `heartbeat` after each step.

**When it ends** (`step`, :1440-1462, and the terminal reasons):
- its lifetime exceeds 168 h, counted from its own start (terminal `lifetime-exceeded`, :1442-1443);
- the checkpoint's `state:` is DELIVERED or FAILED;
- a stop request is newer than its start: `request-stop --by <who> --reason <why>` writes
  `stop-requests/<time>.req`;
- a terminal reason: an error kind that needs the user (:1564-1565), `reset-time-unknown`
  (:1568), `resume-attempts-exhausted` (:1773), **`resume-budget-exhausted` (:1775)**,
  `duplicate-instances-running` (:1788), `resume-started-a-copy` (:1869),
  `unhandled-kind:<kind>` (:1592).

Nothing restarts it.

### 3.2 What it reads, and the five-hour path

**What it reads:**
- the transcript, main thread only;
- `claude agents --json --all`;
- `/proc`, for Bash-tool shells under the session process;
- the job state, and the sub-agents' own transcripts;
- the checkpoint's `state:` line, `stop-requests/*.req`, the daemon log;
- reset-time sources: the refusal text, the row's `resetsAt`, the probe, the usage cache and
  `claude logs`.

**The five-hour path:**
- A refusal row opens a `five_hour_limit` event with its reset. A newer refusal supersedes an
  older open event.
- Before the reset plus 300 s (`native_grace_seconds`), the run only presamples background
  commands.
- If a model response follows the reset, the event is resolved ("went on after the reset: …").
- Otherwise each step calls `attempt_resume`.

### 3.3 `attempt_resume` (:1770-1888): the budget check comes first

Its first lines, verbatim:

```python
    def attempt_resume(self, ev: Event, now: dt.datetime, reason: str) -> str | None:
        limit = 1 if ev.kind == INTERRUPTED else self.cfg["max_attempts_per_event"]
        if ev.attempts >= limit:
            return self.terminal("resume-attempts-exhausted", ev)
        if len(self.resume_times) >= self.cfg["max_resumes_total"]:
            return self.terminal("resume-budget-exhausted", ev)
        if ev.next_try_at and now < ev.next_try_at:
            return None
        if self.resume_times and now - self.resume_times[-1] < dt.timedelta(
                seconds=self.cfg["min_resume_interval_seconds"]):
            return None
        entries = self.session_entries()
```

Only when both limits pass does it go on:
1. list the session; with more than one instance, terminal `duplicate-instances-running`;
2. if the session runs, `observe()` it and ask `decide()`, version 4's waiting rules: wait, end
   idle commands, or proceed, stop it and wait until it is gone;
3. append a `resume-launch` record, add the time to `resume_times` (:1857-1859), and only then
   launch `claude --bg --resume <full-id> <prompt>` with a nonce;
4. verify the nonce in the transcript within 300 s (`resume-ok`), or back off and retry.

### 3.4 The count: replayed from the whole ledger

`replay` (`watchdog.py:1113-1129`), run once when a run starts, verbatim:

```python
    def replay(self) -> None:
        records = self.ledger.records()
        for rec in records:
            kind = rec.get("ev")
            if kind == "armed" and rec.get("horizon"):
                self.horizon = parse_ts(rec["horizon"]) or self.horizon
            elif kind == "resume-launch":
                t = parse_ts(rec.get("t"))
                if t:
                    self.resume_times.append(t)
                    if rec.get("kind") == INTERRUPTED:
                        self.interrupt_resume_times.append(t)
            elif kind == "resume-ok":
                self.last_resume_ok = parse_ts(rec.get("t"))
        self.events = events_from(records)
        limits = [e for e in self.events.values() if e.kind in (FIVE_HOUR, UNKNOWN)]
        self.refusal_streak = max(limits, key=lambda e: e.ts).streak if limits else 0
```

**What decides this failure:**
- **Every record counts.** Every `resume-launch` record enters `resume_times`, whichever run,
  version or event wrote it, and however old it is. The horizon, read in the same loop, filters
  nothing here. A second or third attempt for one event would count again.
- **The ledger is never rotated.** It is append-only: 425 records, 301,631 bytes, from
  2026-12-08 04:10:41Z. Every fix kept "the ledger, lock and commands" on purpose, for continuity.
- **The list's other use needs no history.** `min_resume_interval_seconds` reads only its last
  entry: the last 10 minutes.
- **The other limits are counted differently:**
  - `max_interrupt_resumes_per_day` (2) counts interruption resumes over the last 24 hours only,
    and when it is reached the run only skips the interruption check; it goes on
    (`watchdog.py:1917-1919`):

    ```python
            recent = [t for t in self.interrupt_resume_times if now - t < dt.timedelta(days=1)]
            if len(recent) >= self.cfg["max_interrupt_resumes_per_day"]:
                return
    ```

  - `max_lifetime_hours` (168) is counted from the run's own start (`self.started_at`,
    `watchdog.py:1442`).
  - `max_attempts_per_event` and the backoff are counted per event.
- **So the total is the only limit that spans runs, and the only one that never recovers.**

### 3.5 Terminal stops

`terminal` (`watchdog.py:1551-1557`), verbatim:

```python
    def terminal(self, reason: str, ev: Event | None) -> str:
        if ev is not None:
            ev.status, ev.resolution = "terminal", reason
            self.snapshot(ev, "terminal")
        self.ledger.append("terminal", reason=reason, event=ev.key if ev else None,
                           kind=ev.kind if ev else None, text=ev.text[:300] if ev else None)
        return f"terminal:{reason}"
```

`step` returns that string, `run` appends `exit` with it, and the process ends. The module
docstring (`watchdog.py:94-104`): "Terminal stops are recorded (`terminal`, `exit`) and end the
process; nothing restarts it. … All of this stays in the watchdog's own files: nothing sends it
anywhere. Re-arm deliberately, after reading the reason." For `resume-budget-exhausted`,
re-arming starts a run whose first attempt ends the same way.

### 3.6 What `check`, `status` and `plan` show

**`check`** (`cmd_check`, :2117-2125; `verdict`, :1999-2053) prints one line, read from the
ledger, `heartbeat` and `/proc` only. Its exit status:
- **0** while a run is alive: `ARMED: pid …, version 4, running since …; no open event`, or the
  open event, its reset and any wait. Nothing about the budget.
- **1** when no run is alive: the last run's exit reason, and for a requested stop who asked and
  why, then "Nothing restarts it: arm it again deliberately (`watchdog.py arm --by <who>`) after
  reading why it stopped". For `terminal:resume-budget-exhausted` it does not say that re-arming
  cannot help.
- **2** when a run is alive but flagged: STALLED 30 min after a reset, no step for 10 min, a long
  wait, or a run of another version.

What `check` printed, or would have printed:
- From 2026-12-20 04:15:01Z (resume #24) to 07:32Z, while run 7 could no longer resume: exit 0,
  `ARMED: pid 2106974, version 4, running since 2026-12-16T03:05:59Z; no open event`
  *(reconstructed, milliseconds omitted; nobody ran `check` then)*.
- From 07:32Z to 09:15:15Z: exit 0, the same line with `; open five_hour_limit event of
  2026-12-20T07:31:45.107Z, reset 2026-12-20T09:10:00.000Z` instead of `; no open event`
  *(reconstructed)*. STALLED would have come only at 09:40Z.
- After failure 2, as the session ran it on 2026-12-21 at 06:44:47Z, exit 1 (verbatim):

  ```
  NOT ARMED: the last run (pid 3579057) exited at 2026-12-20T20:45:08.953Z: terminal:resume-budget-exhausted. Nothing restarts it: arm it again deliberately (`watchdog.py arm --by <who>`) after reading why it stopped
  ```

- For run 9 at 06:48:15Z, as this session ran it, exit 0 (verbatim):
  `ARMED: pid 2088, version 4, running since 2026-12-21T06:45:05.621Z; no open event`. That run
  could not make a single resume.

**`status`** (:2134-2192) reports `"resumes_launched": len(w.resume_times)` (24), but not
`max_resumes_total`, so it does not show that the budget is spent.

**`plan`** (:2195-2207) runs one dry step. With an open event past its reset and grace, its
`step_result` would read `terminal:resume-budget-exhausted`. With no open event it shows nothing.

### 3.7 Configuration (`DEFAULTS`, :147-208; no config file in use)

The limits on resumes, and how each is counted:

| Setting | Value | Counted over | When reached |
| --- | --- | --- | --- |
| `max_attempts_per_event` | 3 | one event | terminal `resume-attempts-exhausted` |
| `retry_backoff_seconds` | 600, 1200, 1800 | one event | the next attempt waits |
| `min_resume_interval_seconds` | 600 | the last resume | the resume waits |
| `max_refusals_after_resume` | 3 | refusals within 15 min of a resume, in a row | the event becomes `unknown_api_error`, a kind that ends the run (:1546-1549, :1564-1565) |
| `max_interrupt_resumes_per_day` | 2 | the last 24 h | interruption resumes are skipped |
| **`max_resumes_total`** | **24** | **the whole ledger: every run of every version since 2026-12-08** | **terminal `resume-budget-exhausted`: this failure** |
| `max_lifetime_hours` | 168 | the run, from its start | terminal `lifetime-exceeded` |

Other settings that bear on the failure: `poll_seconds` 30 (the step interval) and
`native_grace_seconds` 300 (no action before the reset plus 5 min). The waiting settings of
version 4 (`stuck_busy_seconds`, `wait_poll_seconds`, `idle_window_seconds`, `idle_cpu_seconds`,
`writing_wait_max_seconds`, `agent_quiet_seconds`, `agent_wait_max_seconds`,
`nudge_verify_seconds`, `stall_after_seconds`, …) played no part.

### 3.8 Tests (79 functions, 127 cases, all passing on 2026-12-15; not re-run for this note)

- **No test of any version covers the limit.** None names `max_resumes_total`,
  `resume-budget-exhausted`, `resume_times` or the lifetime: 0 matches in `v1/test_watchdog.py.v1`,
  `v2/test_watchdog.py.v2`, `v3/test_watchdog.py.v3` and `tests/test_watchdog.py`.
- **Every scenario starts empty.** `Scenario.__init__` creates a fresh directory
  (`test_watchdog.py:127-128`), so each run in a test starts with an empty ledger. No scenario
  makes more than a few resumes.
- **The real ledger is read, but no run is built on it.** `test_the_version_1_ledger_replays`
  (`test_watchdog.py:1958-1966`) checks only that the real ledger's events parse and that
  `verdict` agrees with itself. It never constructs a run on that ledger, so it never sees that
  such a run cannot resume.
- **No test arms a second run** over a ledger that an earlier run wrote.

### 3.9 What the session was told

The memory `orbital-watchdog-fix` was rewritten for version 4 at the user's request on
2026-12-15 (23:13Z–23:15Z). The session has since updated its "current state" part on
2026-12-16 (03:07Z), 2026-12-20 (15:56Z) and 2026-12-21 (06:48Z). Verbatim excerpts:
- "Rely on it and continue development. Don't investigate, change or work around the watchdog,
  and spend no effort on any of the failures."
- "**Otherwise it resumes the session.** When nothing runs, or no turn follows within 5 minutes, it
  stops and resumes the session with its prompt, as before. With nothing running, that is at the
  reset plus 5 minutes: in-flight task counts without a running process no longer hold it."
- "After a re-arm the user orders, keep it armed, unless the user stops it again. When `check`
  exits 1, read its line. If it names a stop the user requested ("stop-requested by user …", with
  the reason), don't re-arm until the user says so; otherwise re-arm it, and mention the reason in
  your next report."
- "Run `check` after re-arming, after a compaction, and on the first turn after a usage-limit
  refusal."
- The session's own record of 2026-12-21 06:48Z: "Current state: ARMED since 2026-12-21 06:45:05Z
  (run pid 2088, `check` exit 0, "no open event"), re-armed by the development session under the
  rule below. … Not a stop the user requested, so re-armed and reported; not investigated. Keep it
  armed unless the user stops it."

Nothing in it mentions a resume budget or a lifetime. The session did as it was told: it re-armed
twice, reported each stop, and investigated neither.

---

## 4. Evidence

### 4.1 Every reset of version 4's first run (run 7)

| Reset | Newest refusal before it | How the session went on | What the watchdog did |
| --- | --- | --- | --- |
| 2026-12-16 07:00Z | 06:08:32Z | the user's typed prompt, 07:08:50Z | waited for gate p9 (CPU-busy), then for the turn in progress |
| 12:00Z | 11:07:17Z | task notification `bxtkyen8b`, 13:07:16Z | waited 1 h 02 min for gate p9's second run (CPU-busy); `stalled` 12:30:09Z |
| 18:00Z | 16:09:55Z | resume #11, 18:05:15Z | stopped the session ("nothing in progress") and resumed it |
| 23:00Z | 21:14:56Z | task notification `ba63k9r3w`, 23:41:56Z | waited 36 min for gate p10 (CPU-busy); `stalled` 23:30:27Z |
| 2026-12-17 04:00Z | 02:35:50Z | resume #12, 04:05:02Z | stop, resume |
| 09:00Z | 07:20:51Z | resume #13, 09:05:12Z | stop, resume |
| 14:00Z | 13:49:38Z | the user's typed prompt, 16:21:57Z | waited 2 h 16 min for a gate (CPU-busy); `stalled` 14:30:23Z |
| 21:10Z | 19:39:32Z | resume #14, 21:15:07Z | resume; the session was already retired, so no stop |
| 2026-12-18 02:10Z | 00:45:15Z | resume #15, 02:15:18Z | stop, resume |
| 07:10Z | 05:15:25Z | task notification `bcwsgnj5g`, 07:15:24Z | waited for the turn in progress |
| 12:10Z | 11:16:43Z | resume #16, 12:15:01Z | stop, resume |
| 17:10Z | 16:00:25Z | resume #17, 17:15:12Z | resume (retired) |
| 22:10Z | 21:06:30Z | resume #18, 22:15:22Z | resume (retired) |
| 2026-12-19 03:10Z | 02:00:17Z | resume #19, 03:15:07Z | stop, resume |
| 08:10Z | 06:38:38Z | resume #20, 08:15:20Z | resume (retired) |
| 13:10Z | 12:04:35Z | resume #21, 13:15:00Z | resume (retired) |
| 18:10Z | 17:00:17Z | resume #22, 18:15:10Z | stop, resume |
| 23:10Z | 21:41:16Z | resume #23, 23:15:21Z | stop, resume |
| 2026-12-20 04:10Z | 03:01:18Z | resume #24, 04:15:01Z | resume (retired) |
| **09:10Z** | **07:31:45Z** | **the user's typed prompt, 15:51:39Z** | **terminal `resume-budget-exhausted`, 09:15:15Z (failure 1)** |

- All 14 resumes were launched 5 min 0 s to 5 min 22 s after their resets. Each was verified: its
  nonce appeared in the transcript 0.6 s to 5.5 s after the launch (`resume-ok`).
- Every wait was for a CPU-busy gate or a turn in progress, as designed. No idle command was ended
  (no `ending` record).
- Run 7 also recorded, at its first step, how the session went on after the 2026-12-15 19:20Z
  reset, which version 3 had been waiting on (gate p8; ledger 228).

### 4.2 Failure 1, step by step (2026-12-20; event `0a236d78-62da-4820-96db-c3b886a74c74`)

| Time | Source | What |
| --- | --- | --- |
| 04:15:01.548Z | ledger 409 | resume #24 launched, for the 04:10Z reset; verified at 04:15:07Z (ledger 411). From here every run's count is 24 |
| 07:29:58Z | transcript | a compaction; the session goes on |
| 07:31:45.107Z | transcript | refusal: "You've hit your 5-hour limit · resets 9:10am (UTC)", `resetsAt` 1797757800 = 09:10:00Z |
| 07:32:09.370Z | ledger 413 | the event opens ("new API error") |
| 08:32:02.115Z | daemon log | `bg retire a88edf4a: idle-prompt, idle 60m`, then `bg settled a88edf4a (done)` at 08:32:02.201Z |
| 09:10:00Z | — | the reset |
| 09:15:15.421Z | ledger 414–416 | at the first step past the reset plus 5 min: the event becomes `terminal` with resolution `resume-budget-exhausted`, attempts 0; a `terminal` record; `exit` with `terminal:resume-budget-exhausted`. No observation, no `stop`, no `resume-launch` |
| 09:15Z to 15:49Z | transcript, daemon log | no main-thread row, and no daemon line for the session |
| 15:49:41Z | daemon log | the daemon starts (`origin=transient`); `bg claimed-spare a88edf4a (fleet)` at 15:49:49.847Z |
| 15:51:39.917Z | transcript | the user's typed prompt: "This is a manual earlier resume insturction. Safely resume the authorized development." |
| 15:52:28.987Z | ledger 417–418 | `armed`, by "development session a88edf4a on the user's manual resume of 2026-12-20 15:51Z (previous run ended terminal:resume-budget-exhausted at 09:15:15Z; memory rule: re-arm after a stop the user did not request)"; run 8 starts (pid 3579057), with a fresh horizon, 15:52:28.987Z |

The session recorded this as its 32nd stop (its checkpoint entry `2026-12-20T1556Z`). Its final
report says: "about 6 h 42 min lost after the reset, resumed by you".

### 4.3 Failure 2, step by step (2026-12-20 to 2026-12-21; event `a2555dfb-a8e0-4841-82ed-23b2cdfac312`)

| Time | Source | What |
| --- | --- | --- |
| 15:52:29Z | ledger 418 | run 8 starts. It replays the ledger: 24 resumes |
| 16:04Z, 19:28Z | transcript | compactions; the session works |
| 19:31:06.076Z | transcript | refusal: "You've hit your 5-hour limit · resets 8:40pm (UTC)", `resetsAt` 1797799200 = 20:40:00Z |
| 19:31:06.386Z | ledger 419 | the event opens |
| 20:31:41.734Z | daemon log | `bg retire a88edf4a: idle-prompt, idle 61m`, then `bg settled a88edf4a (done)` |
| 20:40:00Z | — | the reset |
| 20:45:08.950Z | ledger 420–422 | terminal `resume-budget-exhausted`, attempts 0; `exit`. This was run 8's first resume attempt |
| 2026-12-21 01:48:23Z | daemon log | the daemon starts (`origin=transient`); `bg claimed-spare a88edf4a (fleet)` 01:48:26Z; `bg settled a88edf4a (done)` 01:51:00Z; `bg spawned a88edf4a (fleet)` 01:51:09Z; `bg retire a88edf4a: idle-prompt, idle 60m` 02:51:23Z. No transcript row: no turn ran (§7.4) |
| 06:37:11Z | `ps` | the sandbox restarts (the start time of PID 1) |
| 06:43:12Z | daemon log | the daemon starts (pid 519); `bg claimed-spare a88edf4a (fleet)` at 06:43:13Z |
| 06:44:34.581Z | transcript | the user's typed prompt, the same words as at 15:51Z |
| 06:44:47Z | transcript | the session runs `check`: exit 1, with the line quoted in §3.6 |
| 06:44:53Z | transcript | the session: "The watchdog is not armed: its run ended at 2026-12-20 20:45:08Z with `resume-budget-exhausted`, which was not a user stop, so I'll re-arm it." |
| 06:45:05.344Z | ledger 423–424 | `armed`, by "development session a88edf4a on the user's manual resume of 2026-12-21 06:44Z (last run ended 2026-12-20T20:45:08Z resume-budget-exhausted; not a user stop)"; run 9 starts (pid 2088), with a fresh horizon |

The session recorded this as its 33rd stop (checkpoint entry `2026-12-21T0647Z`).

### 4.4 Run 9 (2026-12-21 06:45:05Z to 06:53:40Z)

- It replayed 24 resumes. At the first reset after the session's next limit, its first attempt
  would have met the budget check and ended it the same way *(inference from the code; no limit
  came while it ran)*.
- `check` at 06:48:15Z: exit 0, `ARMED: pid 2088, version 4, running since
  2026-12-21T06:45:05.621Z; no open event`.
- It was stopped on the user's order: the request at 06:53:22.334Z, the exit at 06:53:40.223Z
  (ledger 425).

### 4.5 How the count reached 24: all nine runs

| Run | Version | Started | pid | Resumes | How it ended |
| --- | --- | --- | --- | --- | --- |
| 1 | 1 | 2026-12-08 04:10:41Z | 49263 | 3 (#1–#3) | terminal `session-busy-without-transcript-activity`, 2026-12-09 07:10:15Z |
| 2 | 1 | 2026-12-09 07:49:12Z | 1694663 | 0 | terminal `session-busy-without-transcript-activity`, 12:30:18Z |
| 3 | 2 | 2026-12-10 03:33:19Z | 4899 | 0 | stop requested (R1a delivered), 22:08:24Z |
| 4 | 2 | 2026-12-10 23:26:28Z | 1080902 | 2 (#4–#5) | stop requested (the user's pause), 2026-12-11 23:53:08Z |
| 5 | 3 | 2026-12-12 03:53:01Z | 2380338 | 5 (#6–#10) | stop requested (the user's second pause), 2026-12-14 17:22:36Z |
| 6 | 3 | 2026-12-14 20:06:35Z | 1786 | 0 | stop requested (the user's order), 2026-12-15 21:11:39Z |
| 7 | 4 | 2026-12-16 03:05:59Z | 2106974 | 14 (#11–#24) | **terminal `resume-budget-exhausted`, 2026-12-20 09:15:15Z** |
| 8 | 4 | 2026-12-20 15:52:29Z | 3579057 | 0 | **terminal `resume-budget-exhausted`, 20:45:08Z** |
| 9 | 4 | 2026-12-21 06:45:05Z | 2088 | 0 | stop requested (the user's order), 06:53:40Z |

- Versions 1 to 3 made 10 resumes in 8 days: they failed, waited, or were stopped for pauses.
- Version 4 made 14 in 4 days 1 hour (2026-12-16 03:05Z to 2026-12-20 04:15Z), because it worked.
- The ledger holds 24 `resume-launch`, 24 `resume-launched` and 24 `resume-ok` records: every
  resume ever launched was verified.

### 4.6 Excerpts

Ledger records 415–416, 421–422 and 425, verbatim except that the file stores the middle dot as a
JSON escape:

```
{"ev": "terminal", "event": "0a236d78-62da-4820-96db-c3b886a74c74", "kind": "five_hour_limit", "reason": "resume-budget-exhausted", "t": "2026-12-20T09:15:15.425Z", "text": "You've hit your 5-hour limit · resets 9:10am (UTC) rate_limit usage_limit_reached"}
{"ev": "exit", "reason": "terminal:resume-budget-exhausted", "t": "2026-12-20T09:15:15.427Z"}
{"ev": "terminal", "event": "a2555dfb-a8e0-4841-82ed-23b2cdfac312", "kind": "five_hour_limit", "reason": "resume-budget-exhausted", "t": "2026-12-20T20:45:08.952Z", "text": "You've hit your 5-hour limit · resets 8:40pm (UTC) rate_limit usage_limit_reached"}
{"ev": "exit", "reason": "terminal:resume-budget-exhausted", "t": "2026-12-20T20:45:08.953Z"}
{"ev": "exit", "reason": "stop-requested", "request": {"at": "2026-12-21T06:53:22.334Z", "by": "user (via separate session 654de704)", "file": "20261221T065322.334713Z.req", "reason": "the user ordered the watchdog terminated so that its issue can be fixed; do not re-arm until the user says so"}, "t": "2026-12-21T06:53:40.223Z"}
```

Daemon log lines for the session, 2026-12-20 to 2026-12-21, verbatim:

```
[2026-12-20T08:32:02.115Z] [bg] bg retire a88edf4a: idle-prompt, idle 60m
[2026-12-20T08:32:02.201Z] [bg] bg settled a88edf4a (done)
[2026-12-20T15:49:49.847Z] [bg] bg claimed-spare a88edf4a (fleet)
[2026-12-20T20:31:41.734Z] [bg] bg retire a88edf4a: idle-prompt, idle 61m
[2026-12-20T20:31:41.849Z] [bg] bg settled a88edf4a (done)
[2026-12-21T01:48:26.281Z] [bg] bg claimed-spare a88edf4a (fleet)
[2026-12-21T01:51:00.750Z] [bg] bg settled a88edf4a (done)
[2026-12-21T01:51:09.303Z] [bg] bg spawned a88edf4a (fleet)
[2026-12-21T02:51:23.769Z] [bg] bg retire a88edf4a: idle-prompt, idle 60m
[2026-12-21T02:51:23.854Z] [bg] bg settled a88edf4a (done)
[2026-12-21T06:43:13.628Z] [bg] bg claimed-spare a88edf4a (fleet)
```

The main thread of the transcript, from the first refusal to the first prompt after it, in both
windows (all rows except attachments and progress rows):

```
2026-12-20T07:29:58.073 system compact_boundary 'Conversation compacted'
2026-12-20T07:31:45.107 assistant API-ERROR rate_limit "You've hit your 5-hour limit · resets 9:10am (UTC)" resetsAt=1797757800
2026-12-20T15:51:39.917 user prompt 'This is a manual earlier resume insturction. Safely resume the authorized development.'
…
2026-12-20T19:28:37.639 system compact_boundary 'Conversation compacted'
2026-12-20T19:31:06.076 assistant API-ERROR rate_limit "You've hit your 5-hour limit · resets 8:40pm (UTC)" resetsAt=1797799200
2026-12-21T06:44:34.581 user prompt 'This is a manual earlier resume insturction. Safely resume the authorized development.'
```

### 4.7 Ruled out

- **Detection and parsing:** both refusals opened an event, 24 s and 0.3 s after their rows. Both
  resets were read from the refusal text and equal the rows' `resetsAt`.
- **The resume path:** 24 of 24 resumes ever launched were verified, within 0.6 s to 5.5 s; the
  last on 2026-12-20 at 04:15:07Z, five hours before failure 1.
- **Version 4's waiting rules:** never reached. Both runs ended before `session_entries`,
  `observe` and `decide`; neither wrote a `waiting`, `stop` or `stalled` record for its event.
- **The watchdog process:** alive until its terminal step each time; the ledger holds no
  `step-error` record at all.
- **The session:** nothing was running in it.
  - The daemon retired it as idle at its prompt an hour after each refusal (§7.2).
  - No task notification and no queue operation appears in either window, so no background command
    or sub-agent ended in it.
  - For failure 1, the session's own report says that nothing ran in the background.
  - The job state's in-flight counts at those times were not recorded *(the watchdog writes them
    only when it observes the session, and neither run got that far)*.
- **The user:** no input in either window before the manual resumes.
- **The sandbox restart, the Claude Code version and the disk:** the restart came after both
  failures; every daemon start reads `version=2.1.339`; `/dev/vdf` had space throughout.

---

## 5. Causes

### D1: the budget is counted over the ledger's whole history (primary; design defect, since version 1)

- `replay` puts every `resume-launch` record of the ledger into `resume_times`, and
  `attempt_resume` compares the list's length with `max_resumes_total`.
- The ledger has been shared by all runs and all versions since 2026-12-08, and it is never
  rotated.
- So the "total" is a total for the whole deployment. It can only grow. Once it reached 24, every
  run, every re-armed one included, would end at its first resume attempt.
- The code is the same in all four versions:
  - version 1: `v1/watchdog.py.v1:602-605` and `:857-858`;
  - version 2: `v2/watchdog.py.v2:800-803` and `:1153-1154`;
  - version 3: `v3/watchdog.py.v3:1021-1024` and `:1564-1565`;
  - version 4: `watchdog.py:1119-1122` and `:1774-1775`.

### D2: the answer to the limit is a terminal stop, given before looking (design defect; rule order)

- The check comes before any look at the session, and its answer is `terminal()`: the run exits
  and leaves a blocked or retired session without a resume.
- In both failures the session needed only a resume: it had been retired, nothing ran in it, and
  no attempt had been made for the event (attempts 0).
- A runaway loop, which such a limit guards against, looks different: resumes followed at once by
  refusals (`max_refusals_after_resume`), attempts failing for one event
  (`max_attempts_per_event`), resumes in quick succession (`min_resume_interval_seconds`). None of
  these signs was present. Those limits already stop a loop; the total stopped normal work.

### D3: the size fits neither the workflow nor the run's own lifetime (configuration defect)

- The session reaches its limit in nearly every five-hour window: 20 resets from 2026-12-16 07:00Z
  to 2026-12-20 09:10Z (§7.1).
- A run may live 168 h, which holds about 32 such resets. Twenty-four is less, even counted per
  run.
- At version 4's rate (14 resumes in 4 days 1 hour, about 3.5 a day), 24 resumes last about 7 days
  from an empty ledger. Version 4 started with 10 already used, so they lasted 4 days.

### D4: no test exercised the budget or a ledger from earlier runs (verification defect)

- See §3.8. The offline scenarios each start from an empty ledger and make a few resumes. The
  real-ledger test parses the ledger without building a run on it. The live checks of each fix
  made no model call and no real resume.

### D5: the investigations and fixes carried the limit forward unexamined (review defect)

- Each note ruled the budget out by its current count, never by its scope or its rate:
  - version 1's note (2026-12-09): "the resume budget (3 of 24 used)";
  - version 2's note (2026-12-11): "Budgets: 5 of 24 resumes used (3 by version 1, 2 by version
    2)". It shows the count spanning versions, without drawing the conclusion;
  - version 3's note (2026-12-15): "5 of 24 resumes were used by the first run, and none by the
    second", and in its configuration table "`max_resumes_total` | 24 | resumes per run". Both are
    wrong: the ledger then held 10, and every run counted them all.
- Each fix kept "the ledger, lock and commands" on purpose, for continuity, and with them the
  count.
- Version 4 was written to resume promptly at every reset. That raised the rate at which the count
  grows, and nobody re-read the limit.
- Version 2's note flagged the lifetime limit as a silent terminal stop (its L5). The total was not
  flagged.

### D6: nothing showed the limit, and the re-arm rule could not tell (visibility and process defect)

- `check` exit 0 says nothing about the budget. `status` gives the count without the limit. No
  record warns as the count nears 24.
- After the stop, `check`'s line invites a deliberate re-arm "after reading why it stopped". It
  does not say that re-arming cannot help.
- The memory tells the session to re-arm after any stop the user did not request, and not to
  investigate the watchdog. The session followed it twice. Each re-arm produced a run that looked
  healthy (`check` exit 0) and could not make a single resume.
- Nobody runs `check` while the session is blocked. The stops were seen only when the user resumed
  the session by hand.

### D7: version 4 worked (contributing condition)

- Versions 1 to 3 used 10 resumes in 8 days, because they failed, waited or were paused.
- Version 4 resumed at the reset plus 5 minutes whenever nothing ran, and used 14 in 4 days. The
  better it worked, the sooner the limit came.

---

## 6. Latent defects found on the way (they did not cause this failure)

### L1: the lifetime limit ends a run silently

- `max_lifetime_hours` (168) ends a run 7 days after its start, with terminal `lifetime-exceeded`,
  whatever is open.
- Run 7 would have ended at 2026-12-23 03:05:59Z. When that happens while the session is blocked or
  retired, nothing resumes the session until someone runs `check` and re-arms.
- Version 2's note recorded this (its L5). It is unchanged.

### L2: other terminal reasons leave a blocked session the same way

- `resume-attempts-exhausted`, `duplicate-instances-running`, `resume-started-a-copy`,
  `reset-time-unknown`, and the error kinds that "need the user" (authentication, permission,
  other usage limits, unknown errors, repeated refusals after resuming) also end the run.
- Some are meant to stop and wait for the user. None reaches the user: the record stays in the
  watchdog's own files (`watchdog.py:103-104`).

### L3: the horizon and the count disagree

- A re-arm after a terminal stop gets a fresh horizon (`arm_horizon`), so older events are left
  behind. The count of resumes ignores the horizon.

### L4: retries and interruption resumes share the one total

- A second or third attempt for the same event, and each interruption resume, add a record to the
  same total. A bad day of retries would spend it faster. No event has needed a second attempt so
  far.

---

## 7. Environment facts established (Claude Code 2.1.339, 2026-12-16 to 2026-12-21)

### 7.1 The session reaches its five-hour limit in nearly every window

- The resets run 7 met: 2026-12-16 07:00, 12:00, 18:00, 23:00; 2026-12-17 04:00, 09:00, 14:00,
  21:10; 2026-12-18 02:10, 07:10, 12:10, 17:10, 22:10; 2026-12-19 03:10, 08:10, 13:10, 18:10,
  23:10; 2026-12-20 04:10, 09:10. Then run 8 met 20:40.
- That is 20 resets from 2026-12-16 07:00Z to 2026-12-20 09:10Z: on average one every 5 h 10 min.
- Several refusals often precede one reset, since task notifications and retries are refused too.
  For the 2026-12-18 02:10Z reset there were nine, from 2026-12-17 23:20Z to 2026-12-18 00:45Z. The
  watchdog supersedes the older events. The budget counts launches, not refusals.

### 7.2 The daemon retires a blocked session after an hour

- `bg retire a88edf4a: idle-prompt, idle 60m` on 2026-12-20 at 08:32:02Z (refusal 07:31:45Z),
  `idle 61m` at 20:31:41Z (refusal 19:31:06Z), and `idle 60m` on 2026-12-21 at 02:51:23Z.
- On 2026-12-08 the same line read `idle 91m`. The memory's continuation facts still say about 90
  minutes.
- A retired session needs no stop: `--bg --resume` wakes it, and starts the daemon if needed
  ("Starting background service…"). Resumes #14, #17, #18, #20, #21 and #24 were made that way.

### 7.3 The refusal rows

- Both refusal rows of 2026-12-20 carry a `resetsAt` equal to the reset in their text:
  1797757800 = 09:10:00Z and 1797799200 = 20:40:00Z.

### 7.4 A wake without a turn on 2026-12-21

- At 01:48:23Z the daemon started (`origin=transient`), claimed the session at 01:48:26Z, settled
  it at 01:51:00Z, spawned it at 01:51:09Z, and retired it, idle for 60 minutes, at 02:51:23Z.
- No transcript row was written, so no turn ran. No watchdog ran then. What woke it is not
  identified *(inference: a CLI call such as an attach or a listing; not the user's typed
  prompt)*.

### 7.5 The sandbox restart

- PID 1 started on 2026-12-21 at 06:37:11Z. Low pids since then: the daemon 519, run 9's 2088.
- The session restored the `.tmp` bind mount before re-arming, as its memory directs *(from the
  session's memory)*.

---

## 8. What a fix must address (requirements, not a design)

1. **A limit on resumes must bound a runaway, not a deployment.**
   - Normal use, one resume per five-hour reset at every reset for weeks, must never exhaust it.
   - Count within a window or per burst. Size it above the most a window can legitimately bring:
     with five-hour resets, 5 a day, plus up to 3 attempts per event and 2 interruption resumes a
     day.
2. **Re-arming must give a run that can resume.** A run must not start in a state in which its
   first attempt is terminal. If a limit truly holds, `arm` must refuse and say why.
3. **Keep the protection that detects a loop:** attempts per event and their backoff, the interval
   between resumes, refusals right after a resume, interruption resumes per day. Decide
   deliberately which limits end the run and which only delay a resume.
4. **Look before giving up.** No limit should end the run before the session has been observed. A
   retired or idle session, with no attempt yet made for its event, is not a loop.
5. **Settle the lifetime (L1) and the other terminal reasons (L2):** for each, whether it may end a
   run while an event is open, and how the user learns of it.
6. **Make the limits visible.**
   - `check` and `status` show the budget used and left, and the lifetime left.
   - A record is written when a limit nears.
   - `check`'s exit-1 line says whether re-arming can help.
7. **Tests to add:**
   - (a) a ledger holding 24 resumes from earlier runs: a new run resumes at the reset plus 5
     minutes;
   - (b) one run through a week of five-hour resets, about 33: each one resumed;
   - (c) a genuine loop (resume, immediate refusal, again and again) is still stopped;
   - (d) a re-arm after a stop of this kind, with a refusal still waiting for its reset: the new
     run adopts the refusal and resumes;
   - (e) the lifetime boundary with an open event;
   - (f) `check` and `status` show the limits;
   - (g) a run built on the real ledger (`WATCHDOG_REAL_LEDGER`, read-only) can still resume, not
     only parse.
8. **Keep what version 4 fixed and verified:** the waiting rules and their order, the bounds, the
   visibility of delays, and the ledger's continuity, so that records stay readable across
   versions.
9. **On the session side**, only through memories the user requests:
   - the re-arm rule must not lead to a run that cannot resume;
   - "Rely on it" must be true of the fixed version;
   - the continuation facts' idle-retirement figure is out of date (§7.2).
10. **Re-verify the environment facts the fix relies on** (§7), on the installed version, within
    the usage limits.
    - The facts about the limit cannot be reproduced without exhausting the quota.
    - Take them from real events, as this note does, and say so.

---

## 9. State at the time of writing (2026-12-21, from 06:53Z to about 07:10Z)

**Watchdog:**
- Stopped. The stop request `stop-requests/20261221T065322.334713Z.req` reads
  `{"by": "user (via separate session 654de704)", "reason": "the user ordered the watchdog terminated so that its issue can be fixed; do not re-arm until the user says so"}`.
- Run 9 (pid 2088) exited at 06:53:40.223Z. `check` exits 1, with this line:

  ```
  NOT ARMED: the last run (pid 2088) exited at 2026-12-21T06:53:40.223Z: stop-requested by user (via separate session 654de704) (the user ordered the watchdog terminated so that its issue can be fixed; do not re-arm until the user says so). Nothing restarts it: arm it again deliberately (`watchdog.py arm --by <who>`) after reading why it stopped
  ```

- The ledger has 425 records, 24 of them `resume-launch`. Any run started on it now would end at
  its first resume attempt.
- The user's decision: no re-arm until the user says so.

**Session `a88edf4a`:**
- Working: turns at 06:59Z, on R3 Phase 2 (by its memory). The job state file, written at
  06:58:48Z, shows `inFlight` 0.
- Its memory, as it updated it at 06:48Z, says the watchdog is armed and should stay armed unless
  the user stops it. Its next `check` will exit 1 with "stop-requested by user …", which its rule
  treats as the user's stop: no re-arm *(inference)*.
- Until the watchdog is fixed and the user has it re-armed, nothing resumes the session after a
  usage limit or an idle retirement. Only the user can.

**Checkpoint:** `state: RUNNING`, last written at 06:48:06Z.

**Repositories:**
- **Original** (`/home/albusxiao/orbital`): `dev/advance` at `57b5583`, 229 commits ahead of
  `origin/dev/advance`, not pushed. This note's commit goes on top of it.
- **Clone:** `dev/advance` at `bd0dcb5`, 337 commits ahead of `42b98c9`, with no uncommitted
  change. It has none of `6e260d6`, `57b5583` or this note's commit.

**Disk:** `/dev/vdf` holds the original checkout and both views of `.tmp/`: 8,275 MB free. The
root overlay, with the transcripts: 11,162 MB free.

**Files this investigation left:**
- It wrote none of its own. The stop request is the watchdog's own record of the stop.
- Claude Code kept one oversized command output of this session (31 KB: the main-thread rows of
  both windows) in the session's own folder:
  `/home/agent/.claude/projects/-home-albusxiao-orbital/654de704-35d2-4e23-b9cd-8b671903d3d4/tool-results/bkd0xfzjh.txt`.

**Other sessions:** this investigation session, `654de704`.

**Environment:** Claude Code 2.1.339. The sandbox restarted at 06:37:11Z.

---

## 10. How to re-check the evidence (read-only)

These commands take no lock and change nothing. Of the watchdog's other read-only commands,
`status` briefly takes the lock when no run holds it and reads the whole transcript, and `plan`
runs `claude agents`. While a gate runs, run the transcript scan niced, and never scan `.tmp/`
recursively (§11).

```
# The verdict line (exit status 0 armed, 1 not armed, 2 flagged)
/usr/bin/python3 -I /home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py check

# Runs, resumes and how each run ended, in ledger order
/usr/bin/python3 -I -c "
import json,sys
n=0
for i,l in enumerate(open(sys.argv[1]),1):
    r=json.loads(l)
    if r['ev'] not in ('start','resume-launch','terminal','exit'): continue
    n+=r['ev']=='resume-launch'
    print(i, r['t'], r['ev'], r.get('pid') or r.get('reason') or '#%d' % n)
" /home/agent/orbital-clone/.tmp/devsession/watchdog/ledger.jsonl

# The replay and the budget check
sed -n '1113,1129p;1770,1780p' /home/agent/orbital-clone/.tmp/devsession/watchdog/watchdog.py

# The same lines in versions 1 to 3
grep -n 'max_resumes_total\|self.resume_times.append(t)' /home/agent/orbital-clone/.tmp/devsession/watchdog/v*/watchdog.py.v*

# Tests that mention the budget or the lifetime (expect 0 each)
grep -c -i 'budget\|max_resumes_total\|lifetime' /home/agent/orbital-clone/.tmp/devsession/watchdog/v*/test_watchdog.py.v* /home/agent/orbital-clone/.tmp/devsession/watchdog/tests/test_watchdog.py

# Daemon lines for the session
grep a88edf4a /home/agent/.claude/daemon.log | tail -n 20

# Main-thread rows of a time window (one pass over ~1.5 GB; give the window as ISO prefixes)
nice -n 19 ionice -c 3 /usr/bin/python3 -I -c "
import json,sys
path,lo,hi=sys.argv[1:4]
for raw in open(path,'rb'):
    i=raw.find(b'\"timestamp\":\"')
    if i<0: continue
    ts=raw[i+13:i+36].decode('ascii','replace')
    if not lo<=ts<=hi: continue
    d=json.loads(raw)
    if d.get('isSidechain') or d.get('type') in ('attachment','progress'): continue
    c=(d.get('message') or {}).get('content')
    print(ts, d.get('type'), d.get('subtype') or '', 'API-ERROR' if d.get('isApiErrorMessage') else '',
          repr(c[:100]) if isinstance(c,str) else '')
" /home/agent/.claude/projects/-home-albusxiao-orbital/a88edf4a-48bd-428d-b2b3-3f1cb5195051.jsonl 2026-12-20T07:25 2026-12-20T16:05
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
- **The ledger** is the watchdog's record across runs and versions, and the session reads it
  through `check`. Rewriting, truncating or rotating it changes the session's files: the user
  decides.
- **Disk:** `/dev/vdf` has about 8 GB free. Keep test output small.
- **The user's current decisions:**
  - the watchdog stays stopped until the user says otherwise;
  - the fix is a separate, later step.
- **What the development session learns:** only what the user decides, through memories the user
  requests.
- **Scope:** the user deferred the fix to a separate step. Stopping the watchdog on the user's
  order, and tracking this note in the original repository, are the only changes of the step that
  wrote it.
