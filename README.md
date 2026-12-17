# ORBITAL

ORBITAL bridges AI agents. Requirement R1 delivered `orbital_core.bridges`: a ChatGPT agent running in one Docker Sandbox can delegate a task to Claude Code running in another Docker Sandbox and get Claude's answer back, over the network only. Requirement R1a puts that delegation under one **engagement**: one bound Codex thread, and one selected Claude Code session in which every task continues. A fresh session, or a switch to another one, happens only on your signed decision. Requirement R2 lets Codex follow a task while Claude works on it. Two skills guide the agents: `orbital-coordinator` for Codex and `orbital-worker` for Claude Code. Claude reports its milestones, blockers, questions and one hand-off with `orbital-report`, and Codex reads them as the task's **events**. Codex answers each question with a **reply**, and the reply's **receipt** shows how far it got. When the task settles, its record holds a frozen **capsule**: it keeps the outcome apart from the worker's claims, and states a **discrepancy** when the worker said the objective was met but the task failed or timed out.

- **Codex side.** `orbital-bridge delegate` gives the selected session a task and prints its record; `task` reads it again, `selection` shows what is selected, and `propose` asks you for a new session or a switch. From R2, `events` follows a task's events, `reply` answers a question, `receipt` shows a reply's receipt, `skills` installs and checks the coordinator skill, and `retries` shows the records `delegate` keeps for a resend. R1's `submit`, `wait` and `ping` still work, on a compatibility engagement.
- **Host service.** `orbital-host serve`, on the machine that runs the sandboxes and outside them, is the authority. It keeps the engagement, the selection, your decisions and every task's record, and sends each task on. From R2 it also keeps each task's events, the replies and their receipts, and holds room for a task's reports before it dispatches the task.
- **Launch sandbox.** `orbital-launcher`, in a sandbox only you control, is the only thing that starts Claude Code: as its own user, confined by a cgroup and Landlock, under managed settings, with hooks that gate every session. From R2 it gives Claude Code the worker skill as a plugin, whose files it hashes before every launch.
- **Worker sandbox.** `orbital-bridge serve` is now the executor: it runs the commands Claude Code's tools issue, as a separate tool user. From R2 it also serves the worker socket, where `orbital-report`, run by a task's commands, reports for that task.
- **Codex sandbox.** `orbital-codex serve`, the relay, runs Codex's app-server on the bound thread and attests each command its model emits, R2's replies included.
- **You** use `orbital-control`: you open the engagement, create or select sessions, approve or deny Codex's requests, extend deadlines and resolve holds. Each decision is signed with your SSH key (`ssh-keygen -Y sign`). From R2 you can also read a task's events, a reply's receipt and what the executor received.
- **Every result** carries the task id and one status:

  | Status | Meaning |
  |---|---|
  | `succeeded` | Claude Code reported success |
  | `failed` | the task reached Claude but did not succeed |
  | `timed_out` | its deadline was reached and its exit confirmed |
  | `communication_error` | the outcome is unknown |
  | `rejected` | the task was never executed |
  | `running` | not finished yet |
- **Requests and responses are signed** with HMAC-SHA256, under the engagement's coordinator credential. A response whose signature does not verify is never trusted.

## Status

- **R1** is implemented. Your targeted re-test in two sandboxes (A-1, A-2 and A-3 of [plans/R1-fix.md](plans/R1-fix.md)) has not been run yet, so R1 is not formally accepted. Run it on R1's own code (commit `1ce58b8`), as [plans/R1a.md](plans/R1a.md) Phase 0.5 says: R1a changes what `orbital-bridge serve` does.
- **R1a** is implemented from [plans/R1a.md](plans/R1a.md); its §11.8 records what ran and where the code departs from the plan. [notes/R1a-amendment.md](notes/R1a-amendment.md) amends the plan: the launcher and the executor each hold `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`. R1a is verified only by temporary tests on one machine, with Linux 7.0.14, on Python 3.14, 3.11 and 3.12. Those tests use stand-ins for Claude Code and for Codex's app-server, together with that kernel's real Landlock, cgroups and users. No run with real Claude Code or Codex has been made: the plan's live phases need a grant that has not been given.
- **Before R1a takes a real task**, the launcher needs a qualification record for the pinned Claude Code version (the plan's D32, written from its live checks RG-1 … RG-3). Without one, every task is refused `release_gate_unqualified`. The plan's open launch gates LG-1 … LG-10 and your acceptance steps S-0 … S-7 are listed in [plans/R1a.md](plans/R1a.md).
- **R2** is implemented from [plans/R2.md](plans/R2.md); the [Limits and verification status](docs/delegation.md#limits-and-verification-status) of [docs/delegation.md](docs/delegation.md) records what ran, and its [Where the code departs from the plan](docs/delegation.md#where-the-code-departs-from-the-plan) where the code differs from the plan. R2 is verified only by temporary tests on one machine, with Linux 7.0.14, on Python 3.14, 3.11 and 3.12. Those tests use stand-ins for Claude Code, which calls the real `orbital-report`, and for Codex's app-server, together with R1a's real launcher, exec service and relay. No task has reached real Claude Code, and no real Codex session has delegated one: the plan's Claude runs F-1 … F-4 and Stage R, and your acceptance steps T-0 … T-7, need the live-test grant, which has not been given. Only F-5, the plan's probe of the Codex CLI, ran, logged out and without a network. So no Claude Code version has a qualification record, and every real task is still refused `release_gate_unqualified`. R2's acceptance (gate G3) is part of your review after R4.
- The plan pins Claude Code **2.1.336** in the launch sandbox, with updates disabled.

## Requirements

- Python 3.11 or later in every place. The package uses only the standard library.
- **Host:** OpenSSH's `ssh-keygen`, which verifies your decisions; your signing key, by default `~/.ssh/orbital_operator`. From R2, room for the task events on the volume of the host's state directory: the event store is held to 384 MiB by default, measured as its pages in use and write-ahead log (`ORBITAL_EVENT_STORE_PHYSICAL_LIMIT`, by default 1.5 times the 256 MiB `ORBITAL_EVENT_STORE_LIMIT`), with 64 MiB left free (`ORBITAL_STORE_FREE_SPACE_MIN`).
- **Launch sandbox:** Linux with Landlock and a delegated cgroup v2; the users `orbital-launcher` and `claude-run`; the launcher started with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`; Claude Code at the pinned version with your claude.ai login. [docs/sessions.md](docs/sessions.md) lists everything.
- **Worker sandbox:** Linux, the users `orbital-exec` and `orbital-tool`, a delegated cgroup, and the executor started with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`.
- **Codex sandbox:** the Codex CLI (`codex app-server`).

## Install

```bash
python3 -m pip install .              # from a copy of this repository
# or, without installing, from the repository root:
PYTHONPATH=. python3 -m orbital_core.bridges --help
```

The six programs are `orbital-bridge`, `orbital-host`, `orbital-launcher`, `orbital-codex`, `orbital-control` and, from R2, `orbital-report`; each is also `python3 -m orbital_core.<package>`, with the packages `bridges`, `host`, `launcher`, `codex`, `control` and `bridges.worker`. The two skills ship inside the package. You never install `orbital-report` in the worker sandbox yourself: the executor writes it into its state directory and puts it first on the `PATH` of each task's commands.

## Quick start

R1a runs in four places, and setting them up is yours to do: [docs/sessions.md](docs/sessions.md) gives every step. Once they run, in outline:

1. **You**, on the host: open an engagement bound to Codex's thread C, and hand Codex the coordinator credential:

   ```bash
   orbital-control engagement create --codex-thread <thread C> --credential-out coordinator.credential
   ```

2. **You** start the first session, with its first brief and a cutoff:

   ```bash
   orbital-control create --brief-file first-task.md --purpose 'the first task' --cutoff-in 1h
   ```

3. **Codex**, on thread C, gives the selected session its next task and reads the result:

   ```bash
   orbital-bridge delegate --print-delimiter
   orbital-bridge delegate --task-id <T> --session <S> --revision <N> --max-wait 0 - --heredoc <<'D'
   <the brief>
   D
   orbital-bridge task <T> --max-wait 600
   ```

4. **Codex** asks for a new session (`orbital-bridge propose create`) or a switch (`propose switch`). **You** review the request (`orbital-control requests`, `show`) and approve or deny it (`approve`, `deny`), signed.

R2 runs in the same four places and needs only the coordinator skill beyond R1a's setup ([docs/delegation.md](docs/delegation.md#setting-up)). Then, in outline:

5. **You**, in the Codex sandbox, with the engagement open: install the coordinator skill where a Codex CLI session loads it ([Installing the coordinator skill](docs/delegation.md#installing-the-coordinator-skill)):

   ```bash
   orbital-bridge skills install --agent codex --scope repository
   ```

6. **Codex** delegates as in step 3, naming the skill's revision and install id. Claude reports while it works ([Delegating with reporting](docs/delegation.md#delegating-with-reporting)):

   ```bash
   orbital-bridge delegate --task-id <T> --session <S> --revision <N> --max-wait 0 --skill-revision <REV> --skill-install-id <ID> - --heredoc <<'D'
   <the brief>
   D
   ```

7. **Codex** follows the task's events, each time from the last summary's `next_after` ([Following a task's events](docs/delegation.md#following-a-tasks-events)):

   ```bash
   orbital-bridge events <T> --after <N> --follow --max-wait 25
   ```

8. **Codex** answers a question with a reply ([Replying](docs/delegation.md#replying)), then reads the reply's receipt ([Receipts](docs/delegation.md#receipts)):

   ```bash
   orbital-bridge reply --print-delimiter
   orbital-bridge reply <T> --question <EVENT_ID> --reply-id <R> - --heredoc <<'D'
   <the reply>
   D
   orbital-bridge receipt <T> <R> --wait-for acknowledged
   ```

9. **Codex** reads the settled task with `orbital-bridge task <T>` and reports its capsule to you ([The settled outcome](docs/delegation.md#the-settled-outcome)).

A v1 client, R1's `orbital-bridge submit`, needs a compatibility engagement instead (`orbital-control engagement create --compatibility`). Its key `ORBITAL_BRIDGE_KEY` is then that engagement's coordinator credential.

From Python:

```python
from orbital_core.bridges import ClientConfig, SessionClient, TaskStatus

client = SessionClient(ClientConfig.from_session_env())
outcome = client.task(task_id, max_wait_seconds=600)
if outcome.status is TaskStatus.SUCCEEDED and outcome.record is not None:
    print(outcome.record.response)
else:
    print(outcome.to_dict())
```

From R2, following a task's events until one asks for action, then waiting until the worker has acknowledged a reply:

```python
from orbital_core.bridges import ReceiptLevel

followed = client.follow_events(task_id, lambda page: print(page.events))
waited = client.wait_receipt(task_id, reply_id, ReceiptLevel.ACKNOWLEDGED)
```

## Results and exit codes

Each Codex-side command prints JSON on stdout. `delegate`, `reply`, `propose create` and `propose switch` print one object per line, the id first; `events`, `skills` and `retries` print one object per line too. A task's record starts like R1's result, followed by R1a's fields and R2's capsule (abridged here):

```
{"task_id": "0b6c1c2e-6f5d-4c9a-9a51-3f2f6d0c8e11", "status": "succeeded", "response": "ORBITAL-OK", "error": null, "claude_session_id": "…", "selection_revision": 3, …, "executor_report": {"source": "result_line", "exit_status": 0, "terminal_reason": "completed", …}, "worker_claims": {"objective": "met", …}, "discrepancy": null, "events": {"latest_seq": 9, "reports_state": "complete", …}, …}
```

- `succeeded` is **Claude Code's own report** that it finished. The bridge does not check whether the task was really accomplished, so read the response.
- `timed_out` is reported only after the task's processes were terminated and their exit confirmed.
- A command that stops waiting reports `running`, with error code `wait_deadline_reached`. That never means the task ended.
- **R2's capsule** is frozen with the outcome when the task settles. `executor_report` comes from Claude Code's final `result` line: its exit status, `terminal_reason`, turns, duration and permission denials. `worker_claims` comes from the worker's reports: how many, the questions, the hand-off and the `objective` the worker stated (`met`, `unmet` or `not_stated`). `discrepancy` is a sentence when the worker stated the objective met and the task then failed or timed out. `worker_skill` and `codex_skill` hold each skill's evidence, and `events` shows where the task's events stand, with its `reports_state`. No claim ever changes the outcome. [docs/delegation.md](docs/delegation.md#the-settled-outcome) lists every field.
- A task admitted while there is no room for its reports waits before its dispatch: its record shows `dispatch_state` `deferred` and a `deferred` object, and `delegate` prints a `deferred` line.

| Exit code | Status |
|---|---|
| 0 | `succeeded` (also: `ping` ok, `serve` stopped cleanly, a `deferred` line) |
| 1 | `failed` |
| 2 | usage or configuration error; no request was sent (also `resend_mismatch`) |
| 3 | `timed_out` |
| 4 | `communication_error` |
| 5 | `rejected` |
| 6 | `running` |
| 7 | stopped: the selection changed (`stale_selection`, `resend_stale`); see the `stopped` line |

`propose` exits with its request's state instead; see [docs/bridges.md](docs/bridges.md#command-line). R2's commands, in brief:

| Command | Exit codes |
|---|---|
| `events` | 0 read; 4 communication error; 5 refused |
| `reply` | 0 accepted, or the original's receipt; 4 unknown, `reply_outcome_unknown` included; 5 refused |
| `receipt` | 0 read, or the level reached; 6 the level not reached in time; 4 communication error; 5 refused |
| `retries` | 0 |
| `skills` | 0 ok, or `match`; 1 `mismatch`, `shadowed`, an installation conflict or a failed write; 4 communication error; 5 refused |
| `orbital-report` | 0 stored; 1 refused; 4 not confirmed; 6 no reply in time |

Each exits 2 for a usage or configuration error.

## Documentation

- [docs/sessions.md](docs/sessions.md) covers the engagement and its sessions: the four places and how to set them up, your decisions, transitions, recovery, and every `orbital-control` command.
- [docs/delegation.md](docs/delegation.md) covers delegation with reporting: the two skills and `orbital-report`, how to set them up, a task's events, replies and receipts, retry records, the settled outcome, the limits and refusals, recovery, and what has and has not been verified.
- [docs/bridges.md](docs/bridges.md) is the reference of `orbital_core.bridges`:
  - the architecture;
  - status semantics and error codes;
  - R1's wire protocol `/v1/`, the interface `/v2/` of R1a and R2, and the worker socket;
  - the security model;
  - restarts and retention;
  - the configuration and CLI reference of the Codex and worker sides;
  - troubleshooting.
- [specs/R1.md](specs/R1.md), [specs/R1a.md](specs/R1a.md) and [specs/R2.md](specs/R2.md) are the requirements; [plans/R1.md](plans/R1.md), [plans/R1a.md](plans/R1a.md) and [plans/R2.md](plans/R2.md) are the implementation plans, with their acceptance procedures.

## Development

The Python host code is the package `orbital_core`, in `orbital_core/`. Create the development environment from the repository root:

```bash
uv venv && uv pip install -e . --group dev
# or, with pip 25.1 or later:
python3 -m venv .venv && .venv/bin/pip install -e . --group dev
```

The `dev` dependency group pins the tools of the quality gates:

```bash
.venv/bin/ruff check orbital_core
.venv/bin/ruff format --check orbital_core
.venv/bin/mypy                        # strict, on orbital_core/
```

Later requirements also use:

| Tool | Used for | Notes |
|---|---|---|
| Python 3.11 and 3.12 | checking the oldest supported Python and Ubuntu 24.04's | `uv python install 3.11 3.12`. The no-install command in [Install](#install) runs with any interpreter. |
| Swift 6 | the macOS monitor (R3, R4) | On Linux it builds and tests platform-neutral code only. The app itself needs Xcode on a Mac. |
| Node.js 24 and the Codex CLI | the Codex side (R1a, R2, R3) | `npm install -g @openai/codex`. Its `--help` and `codex app-server generate-json-schema` need no OpenAI login. |

In the Debian-based Docker Sandbox image, `sudo apt-get install -y swiftlang nodejs-24 npm` provides Swift 6.0.3, Node.js 24 and npm.

## License

MIT; see [LICENSE](LICENSE).
