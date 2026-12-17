# Delegation with reporting

Requirement R2 lets Codex delegate a task to Claude Code and follow it while it runs. Claude reports milestones, blockers, questions and a hand-off through ORBITAL. Codex reads them as the task's **events**, answers each question with a **reply**, and checks the reply's **receipt**. When the task settles, its record holds a frozen **capsule** that keeps the outcome apart from what the worker claimed and from the evidence of its skill. This document covers how reporting works and where each part of it runs; how you set it up; the commands on each side; the limits and refusals; restarts and recovery; what a refusal leaves behind; and what has and has not been verified.

[sessions.md](sessions.md) covers the engagement, its sessions and transitions, and the four places ORBITAL runs in; all of it still holds. [bridges.md](bridges.md) is the reference of the task interface: statuses, error codes, `/v1/` and `/v2/`, and the Codex-side commands. The requirement is [specs/R2.md](../specs/R2.md). The implementation plan, with its decisions (D1 … D20), its known limits (K1 … K17), its live runs (F-1 … F-5, L-1 … L-4) and your acceptance steps (T-0 … T-7), is [plans/R2.md](../plans/R2.md).

> **Status.** R2 is verified only by temporary tests on one machine. No task has reached real Claude Code, and no real Codex session has delegated one. No Claude Code version is qualified yet, so every real task is still refused with `release_gate_unqualified` (see [Limits and verification status](#limits-and-verification-status)).

## Contents

1. [Overview](#overview)
2. [Setting up](#setting-up)
3. [Using it](#using-it)
4. [Limits and refusals](#limits-and-refusals)
5. [Restarts and recovery](#restarts-and-recovery)
6. [What survives a refusal](#what-survives-a-refusal)
7. [Limits and verification status](#limits-and-verification-status)

## Overview

### Places and programs

R2 adds no place and no network listener. It runs in R1a's four places ([sessions.md](sessions.md#four-places-five-programs)):

```
Codex sandbox
  Codex on thread C, with the orbital-coordinator skill
    ── orbital-bridge delegate · events · reply · receipt · task · retries · skills
  orbital-codex serve, the relay: attests delegate, propose and reply  :8768 /r1/
        │ http://host.docker.internal:8765, with the coordinator credential
        ▼
Host, outside every sandbox
  orbital-host serve: the agent gateway 127.0.0.1:8765; in authority.sqlite3 the
    tasks' events, questions, replies and receipts, and the capacity ledger
  orbital-control ──▶ <state>/operator.sock: + events · receipt · executor · skills enroll
  reads the executor's two streams; delivers replies; asks for outbox capacity
        │                                       │
        ▼                                       ▼
Launch sandbox                              Worker sandbox
  orbital-launcher serve   :8780 /l1/         orbital-bridge serve, the executor  :8775 /x1/
  writes and hashes the engagement            state stream: control events · progress
  plugin, passes it to Claude Code,           stream: milestones · the report outbox
  records the three skill labels              exec service :8776 /e1/: each command of a
  Claude Code's shell commands ───────▶        task gets ORBITAL_TASK_ID, and while the
                                               task may report ORBITAL_WORKER_SOCKET and
                                               ORBITAL_WORKER_TOKEN
                                            worker socket <executor state>/worker.sock,
                                              never published ◀── orbital-report
```

| Place | Program | What R2 adds |
|---|---|---|
| Codex sandbox | `orbital-bridge` | `delegate` with reporting; `events`, `reply`, `receipt`, `retries` and `skills`; a retry record for each delegation |
| Codex sandbox | `orbital-codex serve` | It attests each `reply` as it attests each `delegate` (OD-8). It keeps none of Codex's output |
| Host | `orbital-host serve` | The event log; questions, replies and their receipts; the capacity ledger (D18); refusal receipts (D14) |
| Host | `orbital-control` | `events`, `receipt`, `executor` and `skills enroll` |
| Launch sandbox | `orbital-launcher serve` | The engagement plugin with the worker skill, hashed before every launch; the three skill labels of each run |
| Worker sandbox | `orbital-bridge serve` | The worker socket; each dispatch's reporting capability; the report outbox; reply delivery; capacity grants; the `orbital-report` command in `<executor state>/bin` |
| Worker sandbox | `orbital-report` | The worker's helper. Claude Code's shell commands run it, through the exec service |

What each link carries, beyond R1a's:

- **Codex to the gateway:** event reads, replies, receipt reads and skill registrations, each with the coordinator credential. On a bound engagement, a reply must match the relay's attestation, as a `delegate` must.
- **Host to the executor:** the host reads the executor's state stream, which carries the worker's control events, and its progress stream, which carries milestones. It delivers each reply (`deliver_reply`) and asks the executor to reserve outbox room for each reporting task. The worker sandbox never connects to the host.
- **Host to the launcher:** as in R1a. The launcher's record of a run also carries its three skill labels.
- **A task's commands to the worker socket:** `orbital-report`, with the task's capability, from a process of that task.

Codex reaches ORBITAL only through the agent gateway, and Claude only through the worker socket.

### One task, from brief to result

1. You give Codex an objective. The coordinator skill gets a delimiter, a task id and the current selection from `orbital-bridge delegate --print-delimiter`, then submits the brief once, in a here-document quoted with that delimiter.
2. The host admits the task (R1a), holds room for its reports, and opens the dispatch at the launcher and the executor. The executor issues the task's reporting capability, and the launcher starts Claude Code with the engagement plugin. Events: `task_accepted`, `session_verified`.
3. The worker skill checks that the task reports, states the skill revision it loaded (`orbital-report skill-loaded`), then reports milestones as it works. Each `orbital-report` exits 0 once the executor has stored the report. The host takes it from the executor's stream and gives it the task's next sequence number.
4. Codex follows with `orbital-bridge events TASK_ID --after N --follow --max-wait 25`, and tells you what the events say.
5. Claude asks with `orbital-report question … --wait 100`. A question is actionable, so Codex's waiting read returns at once.
6. Codex answers with `orbital-bridge reply`, then checks with `orbital-bridge receipt … --wait-for acknowledged` that Claude's side received the reply. Claude states that it used the reply (`orbital-report reply-used`).
7. Claude sends one hand-off (`orbital-report handoff`) and finishes. The launcher's `result` record settles the task (`task_settled`), and the capsule is frozen. Once every process of the task has ended, `termination` follows. Codex reads the task with `orbital-bridge task TASK_ID` and reports the result to you.

Reports are advisory (K7). No report settles a task, changes its outcome or changes the selection.

### The two skills

| Skill | Agent | Where it comes from | What it does |
|---|---|---|---|
| `orbital-coordinator` | Codex | `orbital-bridge skills install --agent codex`, into a skill root Codex loads ([Installing the coordinator skill](#installing-the-coordinator-skill)) | It writes the brief, submits it once, follows the events, answers questions within the authority you gave, and reports the result. Its `reference.md` holds the machine-readable table of next actions |
| `orbital-worker` | Claude Code | The launcher, as the skill of the plugin `orbital`, so Claude invokes it as `orbital:orbital-worker` ([The worker skill](#the-worker-skill)) | It checks that the task reports, states the revision it loaded, and reports milestones, blockers, questions and one hand-off |

Both skills ship with the package, each as a `SKILL.md` and a `reference.md`. Each installation has a revision and an install id, written into its `SKILL.md`. The coordinator writes them into each delegation, with `--skill-revision` and `--skill-install-id`. The worker states them with `orbital-report skill-loaded`.

The brief the coordinator writes starts with the line `Use the orbital:orbital-worker skill: this task is delegated to you through ORBITAL.`, then four headings: `## Requested outcome`, `## Workspace`, `## Constraints` and `## Acceptance evidence`.

**What establishes the worker skill.** The launcher records three labels for each run that carried the plugin, at the run's end. Each is `verified`, `unverified`, `failed` or `not_observed`, and each has its own evidence (plan §8.1):

- **`installed`:** before every launch, the launcher hashes the plugin's files as an exact set and compares them with the registered entries. Any difference stops the launch (`skill_files_changed`).
- **`selected`:** `verified` only when Claude Code's own record shows the skill expanded at an invocation of `orbital:orbital-worker`, from the plugin's directory, with exactly the `SKILL.md` text the launcher checked. Another text or directory makes it `failed`. Otherwise it stays `unverified`: a name Claude Code lists at start proves nothing about bytes (K16).
- **`invoked`:** the Skill tool was called on `orbital:orbital-worker` and the launcher's hook let it run. It takes `selected`'s `verified` or `failed`, and is `not_observed` without such a call or without an expanded text to check. It is never `unverified`.

The worker's own `skill_loaded` statement is kept apart, as `worker_statement`, and changes none of the labels. A `skill_evidence` event states an `unverified` label as `not_observed`; the task's record shows it as `unverified`. A label that is not `verified` is never a pass.

**What establishes the coordinator skill.** The host compares the revision and install id a delegation names with the engagement's registrations, and records `match` or `mismatch` on the task. `orbital-bridge skills check` compares the files themselves. Neither refuses anything, and since the files live in the Codex sandbox, both are advisory (K14).

**Without the skill.** `delegate --worker-skill quoted` sends a brief that quotes the worker instructions itself. The task records the mode as `quoted`, which is never a pass.

### `orbital-report`, the worker's helper

Claude runs `orbital-report` from its shell commands, which run in the worker sandbox through the exec service. The executor writes the command to `<executor state>/bin` at start, and puts that directory first on the `PATH` of every command of a task. It also gives every command `ORBITAL_TASK_ID`, and, only while the task may report, `ORBITAL_WORKER_SOCKET` and `ORBITAL_WORKER_TOKEN` (the task's capability).

| Command | Reports | Options |
|---|---|---|
| `orbital-report whoami` | Nothing. It prints the task the capability is for and the time left | — |
| `orbital-report skill-loaded` | `skill_loaded`, the worker's statement of the skill it loaded | `--skill NAME`, `--revision REV`, `--install-id ID` |
| `orbital-report milestone` | `milestone`, progress | `--activity A`, `--summary S`, `--changed PATH`, `--check NAME=OUTCOME`, `--next N` |
| `orbital-report blocker` | `blocker` | `--activity A`, `--blocked-by B`, `--next N` |
| `orbital-report question` | `question`; with `--wait`, then its reply | `--text Q`, `--option O`, `--context C`, `--wait S` |
| `orbital-report wait-reply` | Nothing. It waits again for the reply to a question | `--question EVENT_ID`, `--wait S` (default 100; 0 asks once) |
| `orbital-report reply-used` | `reply_used`, the statement that a reply was used, and how | `--reply REPLY_ID`, `--summary S` |
| `orbital-report handoff` | `handoff`, the evidence and the objective statement | `--summary S`, `--file PATH`, `--check NAME=OUTCOME`, then `--objective-met` or `--objective-unmet REASON` |

`--changed`, `--check`, `--option` and `--file` may be repeated. Every command that reports takes `--task ID` (default `ORBITAL_TASK_ID`) and `--event-id ID` (default a fresh id, printed first). Output is one JSON object per line, and the exit status says what happened:

| Exit | Meaning | Printed |
|---|---|---|
| 0 | The executor stored the report; for `question --wait` and `wait-reply`, the reply arrived | `{"stored": true, "executor_seq": N, "retry": …}`, `retry` true when the event id was already stored; a reply's line has type `reply` |
| 1 | Refused | `{"refused": CODE, "message": …}` |
| 2 | Usage | |
| 4 | Not confirmed: the executor did not answer, answered with a server error, or the command carries no capability (`no_capability`) | `{"unconfirmed": REASON, "message": …}`; a report's line adds its `event_id` and the `advice` to send it again |
| 6 | No reply before the wait or the task's deadline ended | a line of type `no_reply`, with `remaining_execution_seconds` |

After exit 4, the same command again with `--event-id` and the id printed first can never become a second event. `whoami` ignores `--task` and `--event-id`.

## Setting up

R2 needs nothing beyond R1a's setup ([sessions.md](sessions.md#setting-up)) except the coordinator skill. Every step is yours, as in R1a.

### What each place needs

**Host**

- Room for the event store on the volume of the host's state directory: the physical limit (`ORBITAL_EVENT_STORE_PHYSICAL_LIMIT`, 384 MiB by default), with the free-space floor (`ORBITAL_STORE_FREE_SPACE_MIN`, 64 MiB) left over ([The physical store](#the-physical-store)).
- The executor link reaching both of the executor's streams. Set `ORBITAL_EXECUTOR_PROGRESS_URL` only when you publish the progress stream at another address than `ORBITAL_EXECUTOR_URL`.

**Worker sandbox**

- Nothing new to install. When the tool commands run as another user than the executor, as R1a deploys them, the executor makes its state directory `0711` and `<executor state>/bin` `0755`, so a command can reach the helper and the worker socket without listing or creating anything there. Every other file stays `0600`.
- The worker socket is `<executor state>/worker.sock`, mode `0666`. It is never published and has no network address. Right after accepting a connection, the executor reads the connecting process's credentials from the kernel, and closes the connection unless it comes from the tool user or the executor's own user.
- With `ORBITAL_WORKER_SOCKET` set to another path, that path's directory must belong to the executor's user and be writable by no one else.

**Launch sandbox**

- With `ORBITAL_WORKER_SKILL_SCOPE` unset, nothing: the launcher writes the engagement plugin itself ([The worker skill](#the-worker-skill)).

**Codex sandbox**

- The coordinator skill, installed where Codex loads it ([Installing the coordinator skill](#installing-the-coordinator-skill)).
- The retry directory, `~/.local/state/orbital/retries` by default, which `delegate` creates. It must be `0700`, each record `0600`, both owned by the Codex user and neither a symbolic link. A directory that is not is refused, and a record that is not cannot be used; ORBITAL changes neither.

### Installing the coordinator skill

Run in the Codex sandbox, with the engagement open and the coordinator credential installed:

```
orbital-bridge skills install --agent codex --scope repository
```

`skills install --agent codex` writes `orbital-coordinator` for the open engagement and registers it with the host, whose own copy of the package gives the expected entry of each file. `--scope` chooses the root:

| `--scope` | Root | Loaded by a Codex CLI session |
|---|---|---|
| `engagement` (the default) | `~/.local/share/orbital/skills/<engagement>/` | No. The command says so: Codex 0.172.0 has no configuration override that adds a skill root. From R3 the relay loads this copy |
| `repository` | `.agents/skills/` at the root of the working directory's git repository | Yes. The command warns that these files are untracked in your workspace; whether to commit or ignore them is yours |
| `user` | `$CODEX_HOME/skills/` (`~/.codex/skills/` by default) | Yes |

- **`--target DIR`** writes into DIR instead of the scope's root.
- **Another installation.** A directory holding another engagement's installation, or files that are not an ORBITAL installation, is refused with `skill_installation_conflict` (exit 1), unless you add `--replace`. An installation of the same engagement and revision keeps its install id, and is rewritten only if its files differ.
- **`orbital-bridge skills status`** lists every copy it finds: the roots Codex reads, the engagement roots and the paths the host registered, each with whether the host registered its install id and whether its files match. It also lists any copy of the worker skill under the workspace's `.claude/skills/`, which the launcher refuses before release. `--agent codex` or `--agent claude` limits the list. Which copy Codex prefers is not known, so each line's `order` is `unknown`.
- **`orbital-bridge skills check --skill orbital-coordinator --revision REV --install-id ID`** is the skill's own first step. It compares the copy carrying ID with the host's registration of ID, file by file, and lists every other copy of the same name a Codex session could load: `.agents/skills/` in the working directory and each directory above it, `$CODEX_HOME/skills/` and `~/.agents/skills/`. Its last line's `result` is `match` (exit 0), `mismatch` or `shadowed` (exit 1).

`skills` exits 2 for a usage error, 4 when the host could not be reached and 5 when it refused. Where it reaches the host, it needs the host's `skills.v1` capability; without it nothing is sent (`capability_missing`).

### The worker skill

By default it needs nothing. `ORBITAL_WORKER_SKILL_SCOPE` tells the launcher where it comes from:

| Value | The worker skill |
|---|---|
| `engagement` (the default) | The launcher writes the plugin `<launcher state>/engagements/<E>/plugins/orbital/` from its own release copy: `.claude-plugin/plugin.json`, `skills/orbital-worker/SKILL.md`, `reference.md` and `MANIFEST.json`. It records each file's entry, and the host registers them. It writes the plugin again, with a new install id, for a new release revision, and with its own install id when the files no longer match the record; never while a run carries the plugin |
| `external` | An installation you enrol. `orbital-bridge skills install --agent claude --target DIR` writes one as `DIR/orbital/` and registers nothing (`--scope` is refused with `--agent claude`). It must lie in the launch sandbox, outside the project tree, where the run user can change nothing of it. Enrol it with `orbital-control skills enroll PATH`, PATH being the absolute path, in the launch sandbox, of the directory holding `.claude-plugin/` and `MANIFEST.json`. The launcher refuses an installation the agent could change, and hashes an enrolled one as it hashes its own |
| `off` | No worker skill, as in R1a. Tasks record the mode `disabled` |

Every run that carries the plugin gets it from the launcher with Claude Code's `--plugin-dir`, the directory in its Landlock read list. An activation carries the engagement's plugin, and your signed `context.skills` must list it exactly: `context_changed` when the run would load an unsigned one, `skill_files_changed` for another installation. `orbital-bridge propose status` reports either refusal ([sessions.md](sessions.md#transitions)). A session's ordinary tasks carry the plugin only while it is still the engagement's.

### Environment variables

Unset or blank variables take their defaults. `<state>` is each program's own state directory. R1a's variables are in [sessions.md](sessions.md#environment-variables).

**`orbital-host serve`** (host):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_EXECUTOR_PROGRESS_URL` | empty: `ORBITAL_EXECUTOR_URL` | Where the host reads the executor's progress stream |
| `ORBITAL_EVENT_STORE_LIMIT` | `268435456` (256 MiB) | The logical capacity of the task events in the host's store. At least `10485760` (10 MiB): the host refuses to start below it |
| `ORBITAL_EVENT_STORE_PHYSICAL_LIMIT` | 1.5 × the logical limit | The store's physical limit, measured as its pages in use plus its write-ahead log. At least the logical limit |
| `ORBITAL_STORE_FREE_SPACE_MIN` | `67108864` (64 MiB) | The free-space floor of the store's volume. At least 0 |
| `ORBITAL_DEFERRED_TASK_MAX_SECONDS` | `900` | How long an ordinary task may wait deferred for capacity, from its intake, before it closes `not_started`. At least 1 |

**The event bounds**, read by `orbital-host serve` and `orbital-bridge serve` (the executor) alike. Each program applies its own values, and the two are never compared, so set them the same way in both places:

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_EVENT_MAX_PAYLOAD` | `16384` | A worker event's payload, in canonical JSON bytes; `2048` to `65536` |
| `ORBITAL_EVENT_PROGRESS_RATE` | `30` | Milestones a task may send per minute; at least 1 |
| `ORBITAL_EVENT_PROGRESS_BURST` | `10` | Milestones a task may send at once; `1` to `500` |
| `ORBITAL_EVENT_PROGRESS_PER_TASK` | `2097152` (2 MiB) | A task's milestone bytes in all. It must hold one milestone at the payload bound |
| `ORBITAL_EVENT_CONTROL_RESERVE` | `2478080` (2,420 KiB) | A task's control reserve ([The control reserve and quotas](#the-control-reserve-and-quotas)). Its parts scale with it, and each part the worker writes must hold one event at its bound |
| `ORBITAL_EVENT_MAX_WAITERS` | `4` | Waiting event reads per coordinator credential at the gateway, and requests in progress per task command at the worker socket; `1` to `8` |

**`orbital-bridge serve`** (the executor):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_EXECUTOR_OUTBOX_LIMIT` | `16777216` (16 MiB) | The report outbox. At least 4 MiB plus one control reserve |
| `ORBITAL_WORKER_SOCKET` | `<state>/worker.sock` | The worker socket. Another path's directory must belong to the executor's user and be writable by no one else |

**`orbital-launcher serve`** (launch sandbox):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_WORKER_SKILL_SCOPE` | `engagement` | `engagement`, `external` or `off` ([The worker skill](#the-worker-skill)) |

**`orbital-bridge`** commands (Codex sandbox):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_RETRY_RECORD_DIR` | `~/.local/state/orbital/retries` (`$XDG_STATE_HOME/orbital/retries` when that is set) | The retry records |
| `ORBITAL_RETRY_RECORD_MAX_ENTRIES` | `1000` | The most records kept; `1` to `1000000` |
| `ORBITAL_RETRY_RECORD_MAX_AGE` | `604800` (7 days) | How long a record is kept after its outcome is known; 1 second to 3650 days |
| `ORBITAL_RETRY_RECORD_UNKNOWN_MAX_AGE` | `86400` (24 hours) | How long a record whose outcome is unknown is kept; 1 second to 3650 days |
| `CODEX_HOME` | `~/.codex` | Codex's home; `skills install --scope user` writes into its `skills/` |

**Set by the exec service** for each command of a task; never set them yourself:

| Variable | Set | Holds |
|---|---|---|
| `PATH` | always | `<executor state>/bin` first |
| `ORBITAL_TASK_ID` | always | The task's id |
| `ORBITAL_WORKER_SOCKET` | while the task may report | The worker socket's path |
| `ORBITAL_WORKER_TOKEN` | while the task may report | The task's capability |

## Using it

### Delegating with reporting

The coordinator skill delegates in two steps. First, a fresh delimiter, task id and the current selection:

```
orbital-bridge delegate --print-delimiter
```

It prints one line: `{"delimiter": "ORBITAL_BRIEF_<32 hex digits>", "task_id", "session_id", "revision"}`. Then the brief, once, as a single attested command:

```
orbital-bridge delegate --task-id TASK_ID --session SESSION_ID --revision REVISION --max-wait 0 --skill-revision REV --skill-install-id ID - --heredoc <<'DELIMITER'
BRIEF
DELIMITER
```

- **`-`** reads the brief from standard input. **`--heredoc`** removes the one newline a here-document adds, so a brief is sent with exactly the ending it had.
- **`--max-wait 0`** returns straight after submitting: exit 6 while the task runs. The first line names the task id, then the host's record follows.
- **`--execution-timeout SECONDS`** is the deadline the host enforces, as in R1a.
- **`--follow-up-of TASK`** names a settled task of this engagement whose work this one carries on. The link is written with the task and never changes. A task that has not settled is refused (`follow_up_not_settled`).
- **`--no-worker-reports`** issues no capability: the worker reports nothing, and `orbital-report whoami` exits 4, so the worker skill does nothing ORBITAL-specific.
- **`--worker-skill quoted`** is the degraded mode ([The two skills](#the-two-skills)).
- **`--resend`** sends a task whose outcome is unknown again ([Retry records and resends](#retry-records-and-resends)).

`delegate` needs the host's four R2 capabilities: `events.v1`, `replies.v1`, `worker_reports.v1` and `skills.v1`. Without one, nothing is sent (`capability_missing`).

**A deferred task.** A task admitted while there is no room for its reports waits before its dispatch. `delegate` prints `{"type": "deferred", "task_id", "reason", "waiting_on", "since"}` and exits 0: deferral is not a refusal. The task starts by itself once the room frees, and closes `not_started` if it waits longer than `ORBITAL_DEFERRED_TASK_MAX_SECONDS` ([Report capacity and deferral](#report-capacity-and-deferral)).

**A changed selection.** If the selection moved on after you authorized the brief, the task is refused with `stale_selection` and runs nowhere. `delegate` prints a last line `{"type": "stopped", "reason": "stale_selection", "task_id", "authorized": {"claude_session_id", "selection_revision"}, "current": {"claude_session_id", "selection_revision", "transition"}}` and exits 7. The coordinator then stops and asks you what to do with the brief. A task still waiting before its dispatch when a transition commits closes `stale_selection` too.

The exit statuses are R1a's ([bridges.md](bridges.md#command-line)): 0 succeeded, or the `deferred` line; 1 failed; 2 usage, or `resend_mismatch`; 3 timed out; 4 unknown; 5 refused; 6 running; 7 stopped.

### Following a task's events

```
orbital-bridge events TASK_ID --after NEXT_AFTER --follow --max-wait 25
```

It prints one line of type `event` for each event after the cursor, in order, then a last line of type `summary`: `task_id`, `next_after` (the cursor to read on from), `task_status`, `settled`, `reports_state`, `actionable` (the events that need the coordinator), `gaps`, and `host_instance_id`, which changes when the host restarts. Each event line adds `client_received_at`. Reading never changes the task.

- **`--after SEQ`**: the cursor, 0 for the first read.
- **`--follow`** reads on until **`--until`** is met: `actionable` (the default), the first question, blocker or settlement; or `settled`. It also ends when the task's events end or **`--max-wait`** passes (default 25 with `--follow`).
- Without `--follow`, `--max-wait` is how long the one read waits for an actionable event: default 0, at most 25.

The coordinator runs it again from the summary's `next_after` while the task has not settled, while its `reports_state` is `pending`, or while a read printed events. `events` needs the host's `events.v1` capability.

**The envelope.** Every event has a `seq`, 1, 2, 3 … per task, without gaps, in the order the host committed them: the order Codex reads. It also has an `event_id`, chosen by its origin before any I/O; its `origin`; its `class`; the task's session and revision; and `late`, true for a worker event the host took in after its task settled or after its reports were judged `incomplete`. A **compacted** event (`compacted` true) keeps its ids, its body's digest and size, and its receipt, with every text field `null` ([Retention, compaction and expired cursors](#retention-compaction-and-expired-cursors)).

**Classes.** A milestone is `progress`: rate-limited, refused first when the outbox fills, and the first to be reclaimed. Every other kind is `control`: always given room, from its part of the task's control reserve.

| Kind | From | Meaning |
|---|---|---|
| `task_accepted` | host | The task was admitted |
| `task_deferred` | host | It waits before its dispatch for capacity: `reason` (`report_capacity`, `store_physical` or `outbox_capacity`), `waiting_on` and `since` |
| `session_verified` | host | The launcher's record shows the session the task runs in |
| `skill_loaded` | worker | The worker's statement of the skill revision it loaded; advisory |
| `skill_evidence` | host | The launcher's three labels |
| `milestone` | worker | Progress: `activity`, `summary`, `changed`, `checks`, `next` |
| `blocker` | worker | Claude is stuck: `activity`, `blocked_by`, `next`. Actionable |
| `question` | worker | `question`, `options`, `context`. Actionable |
| `reply` | codex | A reply the host accepted |
| `reply_forwarded` | host | The executor stored the reply |
| `reply_served` | executor | The worker socket returned the reply to a helper; a diagnostic, not a receipt |
| `reply_acknowledged` | executor | The helper wrote the complete reply to Claude, digest checked |
| `reply_not_delivered` | executor | The reply never reached Claude: its first delivery came after the task's reporting closed |
| `reply_redelivery_refused` | executor | A later delivery of a stored reply was refused; recorded beside the receipt's levels, lowering none |
| `reply_used` | worker | The worker's statement that it used a reply, and how |
| `handoff` | worker | `summary`, `files`, `checks`, and the objective: `met`, `unmet` with a `reason`, or `not_stated` |
| `task_settled` | host | The status is final: `status`, `error_code`, `outcome_class`, `reason`. Actionable |
| `deadline_reached` | host | The deadline passed. The task has not necessarily ended |
| `termination` | host | Whether every process of the task has ended: `verified` or `unverified` (R1a §8.2) |

Paths in reports are as the worker gives them; nothing reads them.

**Whether every report is in.** A task's `reports_state` is `pending` from its first event until the host has judged its reports, then final:

- **`complete`:** every report the executor admitted before the task's reporting closed has been taken in, up to the executor's final sequence for the task. A task with nothing to report is `complete` when it settles.
- **`incomplete`:** reports may be missing. The reason is `cut_off` (a report admitted before the close was not stored in time), `executor_restarted` (the executor restarted or lost the dispatch while the task could report), or `final_sequence_missing` (the final sequence did not arrive within 30 s of settlement while the executor's stream was delivering).

A task stops admitting reports when its root process ends or its deadline passes. Requests already admitted then have 10 s to finish, after which the executor publishes the task's final sequence.

### Questions, blockers and hand-offs

The worker skill reports at three points: a milestone when a meaningful step completes, a blocker when Claude is stuck, and one hand-off at the end. It never puts secrets, keys, tokens or credentials into a report.

**Questions.** When Claude needs an answer to go on:

```
orbital-report question --text QUESTION --option OPTION --context CONTEXT --wait 100
```

The first line printed is the question, with its `event_id`. The command then waits up to 100 seconds for the reply, below the Bash tool's default limit, and never past the task's deadline (K2). Exit 0 prints the reply, as a line of type `reply` with its `body` and `reply_id`, then the line that confirms its acknowledgement. Exit 6 means no reply yet: Claude goes on with work that does not depend on it, then waits again on the same question with `orbital-report wait-reply --question EVENT_ID`. Once it has used a reply, it says so with `orbital-report reply-used --reply REPLY_ID --summary SUMMARY`.

A task asks at most 100 questions in all. A question holds a share of the task's reserve from when it is asked until its reply is acknowledged, and at most 20 hold one at once by default ([The control reserve and quotas](#the-control-reserve-and-quotas)).

**Blockers.** `orbital-report blocker --activity ACTIVITY --blocked-by BLOCKER --next NEXT`. A blocker is actionable: Codex's waiting read returns at once.

**The hand-off.** Once, before Claude's final answer:

```
orbital-report handoff --summary SUMMARY --file PATH --check NAME=OUTCOME --objective-met
```

`--objective-met` only when the brief's requested outcome is achieved and its acceptance evidence shows it; otherwise `--objective-unmet REASON`. The statement is advisory. The launcher's result decides the outcome ([The settled outcome](#the-settled-outcome)).

**Reports from background processes.** A report names its task from `ORBITAL_TASK_ID`. One sent by a background process is accepted while the shell command that started it still runs. A process that outlives its command loses its tie to the task, and its reports are refused: `wrong_turn` while the task may still report, `capability_expired` once its reporting has closed.

### Replying

The coordinator answers within the authority you already gave it; for anything else it asks you first. A reply only answers the question; it never approves a change of session. First a delimiter and a reply id:

```
orbital-bridge reply --print-delimiter
```

Then the reply, once, as a single attested command:

```
orbital-bridge reply TASK_ID --question EVENT_ID --reply-id REPLY_ID - --heredoc <<'DELIMITER'
REPLY
DELIMITER
```

`--text T` or `--file F` gives the reply as an argument or a UTF-8 file instead of `-`; on a bound engagement only the attested form above is admitted. A reply is non-blank UTF-8 text of at most 64 KiB. `reply` prints the reply id first, then the host's answer: `{"receipt", "event"}` when the host accepted the reply, `{"receipt"}` when it already held it, or the refusal. It needs the host's `replies.v1` capability.

- **The same reply again**, with the same `--reply-id` and the same text, returns the original's receipt, in any task state. ORBITAL keeps one reply per reply id and never delivers one twice. A different text under the same id is refused (`reply_id_conflict`).
- **Exit 4** (unknown): the coordinator sends the same command again, once.
- **`reply_outcome_unknown`** (exit 4 too): the host cannot tell whether the reply reached Claude. The coordinator reports that it may have, and sends nothing more for the question.
- **`task_settled`:** the task ended before the reply reached it, and the reply is delivered nowhere. The refusal names the follow-up, `orbital-bridge delegate --follow-up-of TASK`. The coordinator offers you a linked follow-up and submits it only if you ask.
- **Other refusals** (exit 5): `question_not_found`; `question_answered`; `attestation_missing` on a bound engagement; `server_busy` while a change of session is being activated; `selection_held` while an activation's outcome is uncertain; `storage_unavailable` below the store's free-space floor; `executor_unreachable`; `payload_too_large`; `payload_contains_credential`. Nothing of a refused reply is kept.

### Receipts

```
orbital-bridge receipt TASK_ID REPLY_ID --wait-for acknowledged
```

It prints `{"task_id", "receipt"}`: each level the reply reached, with its time; the highest, as `level`; the forward's state; and what was refused. **`--wait-for`** (`acknowledged` or `used`) reads until that level is recorded or **`--max-wait`** passes (default 25), then exits 6 if the level was not reached. Reading never changes the reply. `receipt` needs the host's `replies.v1` capability.

| Level | Established by | Meaning |
|---|---|---|
| `accepted` | `reply` | The host stored the reply |
| `forwarded` | `reply_forwarded` | The executor stored it |
| `served` | `reply_served` | The worker socket returned it to a helper, maybe more than once. A diagnostic, not a receipt |
| `acknowledged` | `reply_acknowledged` | The helper wrote the complete reply to its standard output, flushed it, and confirmed it with its SHA-256 |
| `used` | `reply_used` | The worker states that it used it. Advisory |
| `not_delivered` | `reply_not_delivered` | The executor refused its first delivery because the task's reporting had closed, before it ever stored it. Never recorded once any level above `accepted` exists |

Levels only rise: each is recorded once, with its time, and none is removed. Silence establishes no level, and a later refusal is recorded beside the levels. Each receipt the executor states is bound, at its first durable record, to the engagement, task, question, reply id, body digest and size, and to the executor store's identity and epoch (D19).

### Retry records and resends

Before sending, `delegate` writes a retry record, `<task id>.json` in the retry directory. It holds the task id; the engagement; the destination, as the host's URL and a fingerprint of the coordinator credential (an HMAC, never the credential); the session and revision expected; the brief's byte count and SHA-256 after the `--heredoc` rule, and its newline mode; and the non-secret options. It never holds the brief, a part of it, or a credential.

**A resend.** After an unknown outcome (exit 4), the coordinator reads the task first with `orbital-bridge task TASK_ID`. Only if the host does not know it (`unknown_task`) does it send the same command again, with `--resend` added and the same brief on standard input:

```
orbital-bridge delegate --task-id TASK_ID --resend --session SESSION_ID --revision REVISION --max-wait 0 --skill-revision REV --skill-install-id ID - --heredoc <<'DELIMITER'
BRIEF
DELIMITER
```

- **Checked first, locally.** `delegate` compares the bytes, digest, newline mode, options and destination with the record. Any difference, or no record, is refused with `resend_mismatch` (exit 2), and nothing is sent.
- **Already admitted.** The resend returns the existing task.
- **Never arrived.** The resend is admitted as the original would have been, on its own attestation.
- **Selection changed.** The resend is refused `stale_selection` and stops with exit 7, as above. The record is marked, and any later resend of it is refused locally (`resend_stale`, exit 7). A resend never retargets.

The coordinator resends once. If that outcome is unknown too and the host still does not know the task, it stops and reports.

**How long records stay.** Each use of the store first deletes the expired records: one whose outcome is unknown (`pending`) after `ORBITAL_RETRY_RECORD_UNKNOWN_MAX_AGE`, any other (`admitted`, `refused` or `stale_selection`) after `ORBITAL_RETRY_RECORD_MAX_AGE` from when its outcome was learned. A read that shows the task settled deletes its record. At `ORBITAL_RETRY_RECORD_MAX_ENTRIES`, the oldest records with a known outcome make room, `admitted` ones first. A `pending` record is never evicted, so a store full of unknown outcomes refuses a new record.

- **`orbital-bridge retries list`** prints one line per record, oldest first, then a summary.
- **`orbital-bridge retries purge [TASK_ID]`** deletes TASK_ID's record, or every record, and prints `{"type": "purged", "count"}`.

### The settled outcome

`orbital-bridge task TASK_ID` prints the task's record. Only the launcher's `result` record settles a task. From then on its `status`, `response`, `error`, `outcome_class`, `executor_report` and `settled_at` are frozen, whatever the worker reports later; R1a's pruning may still drop the response ([sessions.md](sessions.md#retention)). R2 adds the **capsule** to every record:

| Field | Holds |
|---|---|
| `execution_mode` | How Claude Code ran: `headless`, the launcher's print mode, R2's only mode |
| `brief_sha256`, `brief_bytes` | The digest and size of the exact prompt bytes released to Claude |
| `executor_report` | From Claude Code's final `result` line, frozen with the status: `exit_status`, `terminal_reason`, `num_turns`, `duration_ms` and `permission_denials` (each tool with its count) |
| `worker_claims` | From the reports admitted before reporting closed: `reports`, `questions`, `open_questions`, `handoff_event_id`, `completion_claimed`, and the `objective` (`met`, `unmet` or `not_stated`) with its `reason` |
| `discrepancy` | A sentence, when the worker stated the objective met and the task then failed or ran out of time |
| `worker_skill` | `mode` (`loaded`, `quoted` or `disabled`), `install_id`, the labels `installed`, `selected`, `invoked`, and the `worker_statement` |
| `codex_skill` | The `revision` and `install_id` the delegation named, with the host's `check` |
| `follow_up_of` | The task this one carries on, if any |
| `worker_reports_enabled`, `refused_reports` | Whether the task could report, and how many of its reports were refused |
| `events` | `latest_seq`, `earliest_retained_seq`, `late`, `reports_state`, `final_sequence`, `cut_off`, `refused_late`, `missing` |
| `deferred` | While the task waits for capacity: `reason`, `waiting_on`, `since`; otherwise `null` |
| `termination` | `state`, `at`, `leftovers_ended`, `sides` |

- **Claims are provisional** while `reports_state` is `pending` or `incomplete`. No claim ever changes the outcome.
- **`succeeded`** is Claude Code's own report that it finished, not proof that the work is done. A run that succeeded with denials and without a `met` statement is reported as an objective that may be unmet.
- **A `discrepancy`** is reported as a claim the outcome contradicts, never as the outcome.
- **Termination** is its own field. `deadline_reached` and `task_settled` never imply it.

### What the coordinator does next

The coordinator skill's `reference.md` maps every command, exit status and refusal code to one next action. In short:

| Outcome | Next action |
|---|---|
| `delegate` exit 6, or a `deferred` line | Follow the task's events until they end, then read the task |
| `delegate` exit 4 | Read the task; if it is unknown, resend once |
| `delegate` exit 7 (`stale_selection`, `resend_stale`); a task closed `stale_selection` or `authority_revoked`; `propose` refused `stale_selection` | Stop and ask you |
| `delegate` refused `server_busy`, or most other refusals | Stop and report; never resubmit by itself |
| A task closed `not_started` (`host_restarted`, `report_capacity`) | Report it; whether to submit the brief again is yours |
| A `question` | Tell you at once, then answer within your authority, or ask you first |
| A `blocker`, `task_deferred` or `reply_not_delivered` | Tell you at once |
| `reply` exit 4 | Send the same reply again, once |
| `reply` refused `task_settled` | Offer a linked follow-up; submit it only if you ask |
| `reply` refused otherwise; `reply_outcome_unknown`, or exit 4 again | Stop and report |
| `receipt` exit 6 | Go on following; read the receipt again after the next events |
| `events` refused `cursor_expired` or `too_many_waiters` | Stop and report, keeping the task id and the last `next_after` |
| The task settled and its events ended | Report the status, the response, the denials, the hand-off evidence, the objective statement, any discrepancy, the checks still open, and the termination when it is not `verified` |

Nothing in the table makes the coordinator submit a brief or ask for a change of session by itself (K11).

### Watching from the host

`orbital-control` reads the same records through the operator socket. Each of these commands takes `--json`:

- **`orbital-control events TASK_ID`**, with `--after SEQ` and `--follow`, prints a task's events. With `--follow` it reads on, each read waiting up to 2 s, until the task's events end.
- **`orbital-control receipt TASK_ID REPLY_ID`** prints a reply's receipt. It never shows the reply's text.
- **`orbital-control executor`** shows what the executor received against what the host took in, the outbox's capacity, and the capacity grants.
- **`orbital-control skills enroll PATH`** enrols an external worker skill ([The worker skill](#the-worker-skill)).
- **`orbital-control status`** shows the host store's physical condition while it defers new tasks, and any process holding its files open ([The physical store](#the-physical-store)).
- **`orbital-control timeline`** includes R2's entries, among them `task_deferred`, `event_store_full`, `store_reader_pinned` and `redelegated_after_selection_change`.

## Limits and refusals

### Who may report

A report is accepted only when three things hold, each judged separately:

1. **The user.** The worker socket closes, before reading a byte, every connection that is not from the tool user or the executor's own user.
2. **The capability.** `ORBITAL_WORKER_TOKEN`, 32 random bytes the executor keeps only as a SHA-256 digest. It names one task and is valid only while that task may report. An unknown token is `401 capability_invalid`; one whose task's reporting has closed is `401 capability_expired`; one for another task is `403 wrong_task`.
3. **The speaker.** At accept, the executor records the connecting process and its ancestors, and matches them with the commands the exec service started for that task's dispatch. A process that is none of them, or one of another dispatch, is `403 wrong_turn`.

The executor judges them in this order: the capability, then the task, then the event id, then whether the task may still report, then the speaker. So a report sent again with an event id already stored returns the stored receipt, whichever process of the task sends it and whenever; one with other content is `409 event_id_conflict`. A leftover process's report, after the task's reporting closed, is refused `capability_expired`, not `wrong_turn`. While the executor's time bound is unavailable, a report is refused `503 time_bound_unavailable`, and the same report may be sent again. A report admitted but not stored in time is `503 storage_unavailable`.

Every refusal from `wrong_task` on is counted in the task's `refused_reports`, and a late one also in its `refused_late`. Claude can read its own capability (K8): it authorizes only reports for its own task, from its own process tree, while the task may report. A process with ptrace rights can act through another (K9), so reports stay advisory.

### Report capacity and deferral

Each task holds a **reservation** in the host's capacity ledger (D18), from its intake until its reports are final. A reservation is the control reserve plus 100 KiB for summaries, and counts at the larger of that and what the task's control events use. A new task's reservation is held when the reservations already held, plus one more, plus the settlement headroom (the reserve's system part, 192 KiB by default), fit in the store's payload budget: `ORBITAL_EVENT_STORE_LIMIT` less 1,152 KiB, divided by 1.2. At the 10 MiB minimum, one task with unfinished reports leaves room for a new one and two do not; at 16 MiB, three do. The host takes capacity last, once nothing else holds the task back, so a task waiting for anything else holds none meanwhile.

A task that does not fit is admitted **deferred**: it waits before its dispatch, and its record and a `task_deferred` event say why.

| `reason` | It waits for |
|---|---|
| `report_capacity` | Room in the host's ledger. `waiting_on` names the tasks whose unfinished reports hold it |
| `store_physical` | The host's store below its physical limit and its volume above the free-space floor ([The physical store](#the-physical-store)) |
| `outbox_capacity` | Room in the executor's outbox. Once its own reservation is held, a task that reports asks the executor to reserve its control reserve there |

- **It starts by itself** once the capacity frees. An ordinary task deferred longer than `ORBITAL_DEFERRED_TASK_MAX_SECONDS` from its intake closes `not_started` (`report_capacity`); sending it again is a new action. An approved first task waits under the cutoff you signed instead.
- **A reservation is released** when its task's reports become final, `complete` or `incomplete`; for a task closed before its dispatch, when it closes.
- **A transition decided** while a task waits before its dispatch takes that task's reservation back: the task cannot dispatch while the transition is open, and closes `stale_selection` if it commits. It takes a reservation again, as a deferred task does, if the transition closes first.
- **A stalled reporting stream** keeps new tasks deferred until it drains (K15). Nothing is finalized early to make room; a larger store admits more.

### The control reserve and quotas

Each task's control events draw on its control reserve, in parts. The parts scale with `ORBITAL_EVENT_CONTROL_RESERVE`:

| Part | Default | Drawn on by |
|---|---|---|
| questions | 320 KiB | `question` |
| replies | 1,300 KiB | `reply` |
| blockers | 320 KiB | `blocker` |
| hand-offs | 160 KiB | `handoff` |
| statements | 128 KiB | `skill_loaded`, `reply_used` |
| system | 192 KiB | The host's and the executor's own events. Never refused |

A late event draws on no part. What the worker socket refuses, each with the helper's exit 1:

- **Payloads** (`413 payload_too_large`): a worker event's payload over `ORBITAL_EVENT_MAX_PAYLOAD` (16 KiB); a question's text over 8 KiB; a `skill_loaded` over 2 KiB; a `reply_used` over 512 bytes.
- **Milestones** (`429`): faster than `ORBITAL_EVENT_PROGRESS_RATE` per minute beyond a burst of `ORBITAL_EVENT_PROGRESS_BURST` (`rate_limited`); beyond 500 per task, beyond `ORBITAL_EVENT_PROGRESS_PER_TASK` bytes per task, or beyond 4 MiB of milestones waiting in the outbox for the host (`progress_quota_exhausted`).
- **Questions** (`429 question_quota_exhausted`): beyond 100 per task, or beyond the shares held at once: as many as the questions part holds at the payload bound and the replies part holds replies at their bound, 20 by default.
- **The other parts** (`429`): `blocker_quota_exhausted`, `handoff_quota_exhausted`, `statement_quota_exhausted`.
- **A `reply_used`** naming no reply delivered to the task (`404 reply_not_found`).
- **Credentials** (`400 payload_contains_credential`): see [The credential guard](#the-credential-guard).

### The physical store

The host measures its store's pages in use plus its write-ahead log against `ORBITAL_EVENT_STORE_PHYSICAL_LIMIT`, and the free space of its volume against `ORBITAL_STORE_FREE_SPACE_MIN` (D20). Above the limit or below the floor, new tasks are deferred (`store_physical`) once their own reservation is held. That is an admission threshold: admitted work keeps writing its reserved events.

Below the floor, milestones and late events are pruned on arrival, reduction and compaction pause, and new replies are refused with `storage_unavailable`. Settlement, receipts and lifecycle events are still written, and so are the worker's questions, blockers, hand-offs and `reply_used`, which the executor has already accepted; only deleting reclaimable events makes room for them ([Where the code departs from the plan](#where-the-code-departs-from-the-plan)). A process outside ORBITAL that keeps a read open on the store can pin it past the floor (K17). `orbital-control status` then names the processes holding the store's files open, and the timeline records `store_reader_pinned`; settlement waits for you to end that reader. A failed write is handled as R1a's [disk pressure](sessions.md#disk-pressure).

### Retention, compaction and expired cursors

An event is stored only when it fits the store's logical capacity. When it does not, the host frees room in the same transaction, in this order, until it fits:

1. the milestones of settled tasks and the late events, oldest first; their sequence numbers stay as gaps;
2. the control events of settled tasks whose reports are final, reduced to summaries in their records;
3. the acknowledged question and reply pairs of tasks still holding a reservation, compacted: each event kept as a summary of at most 512 bytes, charged to the task's reservation, the reply's text cleared and its receipt kept.

A milestone or late event that still does not fit is pruned on arrival, its sequence number kept as a gap. A control event that still does not fit is refused `storage_unavailable` and recorded as `event_store_full` in the timeline. From 90 % of the payload budget, each commit that takes in events also runs the first step, until use is below 90 %.

- **A compacted event** keeps its sequence number, ids and kind, with each text field `null`. What the coordinator sent and was answered is in its own conversation (K12).
- **A task pruned to its tombstone** ([sessions.md](sessions.md#retention)) loses its events too, once its reports are final, and its replies' texts are cleared; the receipts stay.
- **A gap** is a range the host no longer holds. A summary lists it in `gaps`, and a cursor inside one reads on from the next event held. A gap never means that nothing happened.
- **`410 cursor_expired`** answers a cursor below a task's retained events, as after its tombstone, naming `earliest_retained_seq`, the first event still kept. `orbital-bridge events` reads again from it by itself, and fails only if that read is refused too.

### The credential guard

The host checks, before persisting anything, every prompt, every proposal's brief and purpose, every reply and your own briefs for the credentials it holds: the coordinator credential, the executor, launcher and relay keys, and the exec and exec-control tokens of the dispatch in the slot. A match is refused with `payload_contains_credential`. The guard looks for each credential's exact text only: an encoded or split credential passes it.

- **A refused task or proposal** keeps a refusal receipt for 24 hours: `task_id`, `source`, `payload_sha256`, `code` and `refused_at`, never the content (D14). `orbital-bridge task TASK_ID`, or `orbital-bridge propose status` for a proposal, answers with it. This is the one exception to R1a's rule that a refusal records nothing.
- **A refused reply** keeps nothing.
- **The client** refuses, before writing a record or sending, a text containing the coordinator credential it holds.
- **The worker socket** refuses a report containing the executor's key, a capability still valid, or a live exec or exec-control token.
- **A brief refused or closed `stale_selection`** leaves its digest for 24 hours. A later delegation with the same brief is marked `redelegated_after_selection_change` in the timeline (K11). These rows are never served.

### Connection and waiter limits

- **The gateway** takes 16 requests in progress, 4 of them kept for submissions, replies, and task and selection reads, and at most `ORBITAL_EVENT_MAX_WAITERS` waiting event reads per coordinator credential. Beyond either, R2's routes answer `429 too_many_waiters` at once, and R1's `409 server_busy`. A request that fails authentication gets its `401` before it takes a place.
- **The worker socket** takes 8 requests in progress, at most `ORBITAL_EVENT_MAX_WAITERS` of them from one task command, and 2 waits for one question's reply. Beyond any of them it answers `429 too_many_waiters` at once, counted nowhere.
- **Pages** hold at most 500 events, 100 by default. A waiting read lasts at most 25 s at the host; `--follow` reads on round after round.

## Restarts and recovery

### What survives a restart

| Restarted | What is kept | What happens |
|---|---|---|
| Host service | Everything in `authority.sqlite3`, R2's tables included: events, questions, replies and receipts, reservations and grants, refusal receipts | R1a's rules ([sessions.md](sessions.md#what-survives-a-restart)): a task taken in whose dispatch never opened closes `not_started` (`host_restarted`). The next summary shows a new `host_instance_id`, and reads go on from the same cursor. Nothing is dispatched until every executor grant the host has not settled is reconciled by its id |
| Executor | `executor.sqlite3`: the outbox, the replies it stored, their receipts and the reservations | At start it ends every dispatch's tools, states every dispatch `lost`, and closes every reporting window left open as `executor_restarted`, before it answers anyone. Each such task's `reports_state` becomes `incomplete`. Reservations are reconciled with the host before anything is dispatched |
| Launcher | Its record, and the engagement plugin on disk | The plugin is hashed again before every launch. A run's labels are recorded when it ends |
| Relay | `relay.sqlite3`, as in R1a, with each reply's attestation. No command text, brief or output is stored. There is no log of Codex's app-server: its standard output and standard error go to `/dev/null` | As in R1a |
| `orbital-bridge` | The retry records | An interrupted `delegate` is read with `orbital-bridge task TASK_ID`, then resent if unknown. An interrupted `events` reads on from the last `next_after`. An interrupted `reply` is sent again with the same `--reply-id` and text |

### Restores

The host reads each executor stream from its own cursor, bound to the executor store's identity:

- **Another store** (a new identity) is read from the start.
- **The same store, restarted** keeps the cursor.
- **A store restored from a copy** (an epoch that began below the cursor) is read on from where the epoch began. Every event the executor wrote since is read, and none the host has already taken in or deleted comes back as new.
- **A dispatch the executor no longer holds**, although it acknowledged opening it, makes the task's `reports_state` `incomplete` (`executor_restarted`).

Grants are reconciled by their ids after any restore, as after a restart.

## What survives a refusal

A refused brief leaves nothing in any file, journal, temporary copy or log that ORBITAL owns, even if the client never runs again (plan §6.7):

- **The Codex side.** `delegate` never stores the brief: its retry record holds only the byte count and digest. A text containing the client's own coordinator credential is refused before the record is written.
- **The host.** A refused brief is never persisted. The one exception is `payload_contains_credential`, whose 24-hour receipt holds the digest and never the text. The host keeps an admitted brief only until the dispatch has it; a task closed before its dispatch, a deferred one included, has its brief cleared when it closes. A task closed `stale_selection` keeps only its digest, for 24 hours (K11).
- **The relay** keeps no command text and no brief, and none of Codex's output: its app-server's standard output and standard error go to `/dev/null`.
- **Logs** never contain payloads (R1a §8.7).

The brief remains only where Codex keeps its own conversation, outside ORBITAL.

## Limits and verification status

- **Temporary tests only.** R2 is verified only by temporary tests, which are not part of the repository (the harness of the plan's §11.2), run on one machine with Linux 7.0.14 under Python 3.14, 3.11 and 3.12. They use a stand-in for Claude Code, which calls the real `orbital-report` as Claude's Bash tool would, with R1a's real launcher and exec service, and a stand-in for Codex's app-server behind the real relay. Codex's model is a script that installs the coordinator skill and runs only the command lines it gives, each attested by the relay.
- **No live run.** Phase F's logged-out Codex probe, F-5, ran on Codex 0.172.0, logged out and without a network. It found that `skills/list` lists every copy of the same name, all enabled, with no precedence, and that no configuration key adds a skill root. Phase F's Claude runs F-1 … F-4 (at most 5) and Stage R's L-1 … L-4 (at most 8) need your live-test grant (P1, gate G2), which has not been given. Your acceptance steps T-0 … T-7 have not been run. So nothing has yet shown the worker skill loading in print mode, a question's wait fitting within the Bash tool's limit (K2), or Codex's shell keeping up with `--max-wait 25` (K3).
- **The invocation form is unconfirmed (K1).** The brief's first line invokes `orbital:orbital-worker`, a form only F-1 and F-2 can confirm. If plugin skills do not load in print mode, `ORBITAL_WORKER_SKILL_SCOPE=external` with an installation you enrol is the plan's fallback.
- **Claude Code version.** The plan pins Claude Code 2.1.336 in the launch sandbox, with updates disabled. No version has a qualification record, so every real brief is refused with `release_gate_unqualified` until one is written and installed ([sessions.md](sessions.md#the-qualification-record-d32)).
- **`selected` stays `unverified`** until an invocation shows the skill's bytes (K16), and is never reported as a pass.
- **The coordinator skill's checks are advisory (K14).** Its files live in the Codex sandbox, and Codex's preference among copies of the same name is not known (K6). From R3 the relay reports the loader's selection.
- **Engagement scope does not load in the Codex CLI.** Codex 0.172.0 has no configuration override that adds a skill root, so install the coordinator skill with `--scope repository`. `--scope user` writes it into `$CODEX_HOME/skills/`, for every Codex session, and is yours to choose. R3's relay is planned to point its app-server at the engagement's root.
- **The five-second question objective is unmeasured (D17).** Only your acceptance run measures it (T-1), on the host's clock through measured offsets; an interval that contains 5 s is inconclusive (K13).
- **Print mode only.** The terminal mode is R3's.
- **Reports are advisory.** A worker can claim anything (K7); only the launcher's record settles a task.
- **No confidentiality.** Plain HTTP means content on the host's network path can be read, replies included ([bridges.md](bridges.md#security-model)).

### Where the code departs from the plan

The plan is `plans/R2.md`, Revision 8, unchanged. Where the code differs from it, this guide describes the code:

- **The worker socket** is mode `0666`, in a state directory of mode `0711` when the tool commands run as another user, and the worker server closes at once every connection from a user other than the tool user and its own (§5.2, §6.4 and §7.5 give `0700`, which would keep the tool user out).
- **`propose` refused `stale_selection`** exits 5, with no `stopped` line (§6.8 gives 7). The coordinator skill stops and asks.
- **Engagement scope** is not loaded by a Codex CLI session, because Codex 0.172.0 has no override that adds a skill root (§8.1 and §12 expect one if F-5 found it). Use `--scope repository` ([Installing the coordinator skill](#installing-the-coordinator-skill)).
- **The shadow scan** also reads `~/.agents/skills/`, a root Codex 0.172.0 reads (§8.1 names the workspace's `.agents/skills/` and `$CODEX_HOME/skills/`).
- **The `skills` commands' exit statuses** also include 1 for an installation conflict or a failed write, 4 for a communication error and 5 for a refusal (§6.8 and §7.4 give 1 and 2).
- **Retry records** are read up to 16 KiB each (§6.6 gives 4 KiB). At the limit the oldest records with a known outcome make room, and a `pending` record is never evicted, so a store full of unknown outcomes refuses a new delegation.
- **A resend with no retry record** is refused `resend_mismatch` (exit 2), as is one whose record differs (§6.7 names only the second).
- **The `orbital-report` shim** runs the executor's own Python with `-I` (§12 describes a two-line shim running `python3 -m`).
- **The credential guard** checks more than §6.6 and §6.7 name. The host also checks proposals' purposes, your own briefs and the exec-control token of the dispatch in the slot. The worker socket also refuses the executor's key and the live exec and exec-control tokens.
- **The relay keeps no copy of Codex's output.** R1a's relay wrote it to `app-server.log` in its state directory; a file an earlier relay left there is not removed for you.
- **At the free-space floor** the host still stores the worker's questions, blockers, hand-offs and `reply_used`, charged to their task's reservation, since the executor has already accepted them and an unanswered question is never dropped (§6.6 keeps the floor's space for settlement, receipts and lifecycle events, and K17 refuses the other writes). Progress and late events are pruned on arrival, reduction and compaction pause, new replies are refused, and admissions defer ([The physical store](#the-physical-store)).
