# Engagements and sessions

Requirement R1a puts every task Codex delegates under one **engagement**: one Codex thread, called thread C, and one selected Claude Code session in which each task continues. Only your signed decision starts a session or changes the selection. This document covers the engagement, its sessions and transitions; the four places R1a runs in and how you set them up; your commands; recovery after a restart; retention; and what has and has not been verified.

[bridges.md](bridges.md) is the reference of the task interface itself: statuses, error codes, `/v1/` and `/v2/`, and the Codex-side commands. The requirement is [specs/R1a.md](../specs/R1a.md). The implementation plan, with its decisions (D1 … D34), launch gates (LG-1 … LG-10) and acceptance steps (S-0 … S-7, with the provisioning steps S-LG2, S-LG4 and S-LW), is [plans/R1a.md](../plans/R1a.md). [notes/R1a-amendment.md](../notes/R1a-amendment.md) amends it: the launcher and the executor each hold `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`.

> **Status.** R1a is verified only by temporary tests on one machine. No run with real Claude Code or Codex has been made. No Claude Code version is qualified yet, so every real task is refused with `release_gate_unqualified` (see [Limits and verification status](#limits-and-verification-status)).

## Contents

1. [Overview](#overview)
2. [Setting up](#setting-up)
3. [Using it](#using-it)
4. [Restarts and recovery](#restarts-and-recovery)
5. [Retention](#retention)
6. [Limits and verification status](#limits-and-verification-status)

## Overview

### Four places, five programs

```
Codex sandbox
  Codex on thread C ── orbital-bridge delegate · task · selection · propose
  orbital-codex serve, the relay: Codex's app-server and genuine TUI on thread C,
    the attestation ledger, the TUI's PTY and proxy          listens on :8768 /r1/
        │ http://host.docker.internal:8765, signed with the coordinator credential
        ▼
Host, outside every sandbox
  orbital-host serve: the agent gateway 127.0.0.1:8765 (/v1/, /v2/); authority.sqlite3
  orbital-control ──▶ <state>/operator.sock (mode 0600, your user only)
  three links, one key each, to ports you publish on 127.0.0.1:
    launcher 127.0.0.1:8780 /l1/ · executor 127.0.0.1:8775 /x1/ · relay 127.0.0.1:8768 /r1/
        │                                       │
        ▼                                       ▼
Launch sandbox (yours only)                Worker sandbox
  orbital-launcher serve   :8780 /l1/        orbital-bridge serve, the executor  :8775 /x1/
  starts Claude Code as claude-run;          and its exec service  :8776 /e1/, which runs
  Claude Code's shell, prefix and git  ───▶  each command as orbital-tool, in the
  are the exec client, which reaches         dispatch's cgroup
  host.docker.internal:8776 with one
  exec token per dispatch
```

| Place | Program | Listens on | Runs as |
|---|---|---|---|
| Host | `orbital-host serve` | `127.0.0.1:8765`, the agent gateway (`/v1/`, `/v2/`); the operator socket `<state>/operator.sock` | your account |
| Host | `orbital-control` | nothing: it talks only to the operator socket | your account |
| Launch sandbox | `orbital-launcher serve` | `eth0`'s address, port `8780` (`/l1/`); the gate socket `<launcher state>/run/gate.sock` for ORBITAL's hooks | `orbital-launcher`; Claude Code as `claude-run` |
| Worker sandbox | `orbital-bridge serve` | `eth0`'s address, ports `8775` (`/x1/`) and `8776` (`/e1/`, the exec service) | `orbital-exec`; tool commands as `orbital-tool` |
| Codex sandbox | `orbital-codex serve` | `eth0`'s address, port `8768` (`/r1/`); the attach socket `<relay state>/attach.sock`; the TUI socket `<relay state>/tui.sock`, for the relay's own TUI only | the relay's own user, as is the TUI it runs |

What each link carries:

- **Codex to the gateway:** tasks and session requests, signed with the engagement's coordinator credential. On a bound engagement, each mutating command must also match the relay's attestation.
- **Host to the launcher:** dispatches, drains, aborts and deadline extensions. The launcher's record (ids, digests, gate decisions, freezes, admissions) comes back.
- **Host to the executor:** opening and closing each dispatch's tools.
- **Host to the relay:** attestations looked up by digest, and reports of their consumption.
- **Exec client to the exec service:** each command Claude Code's tools run, under that dispatch's exec token. Nothing a tool runs executes in the launch sandbox.

### The engagement

Exactly one engagement is open at a time (`engagement_exists` otherwise). You open it with a signed `engagement_create` decision, in one of two modes:

| Mode | Created with | Who may submit | `POST /v1/tasks` |
|---|---|---|---|
| `bound` | `engagement create --codex-thread ID` | Codex on thread C. Each `delegate` and `propose` needs the coordinator credential and the relay's attestation that thread C's model emitted that exact command | Refused: `400 invalid_request` |
| `compatibility` | `engagement create --compatibility` | Anyone holding the coordinator credential: an engagement for v1 clients only (R1's `submit`, `wait`, `ping`) | Routed to the selected session when it is idle, otherwise `409 server_busy`. It never creates, selects or switches a session |

- **The coordinator credential** is issued with the engagement and shown once. `--credential-out FILE` writes it to FILE (mode `0600`) instead; an existing file is never written over. Install it in the Codex sandbox as `~/.config/orbital/coordinator.credential`. `engagement rotate-credential` issues a new one and revokes the old one.
- **A bound engagement** is refused with `codex_thread_mismatch` when the relay is running on another thread.
- **`--workdir DIR`** (default: the launcher's project root) is recorded with the engagement, and `status` shows it as the working root. Claude Code always runs in the launcher's project root (`ORBITAL_LAUNCHER_PROJECT_ROOT`).
- **`engagement close`** is refused while a transition is past its first event (`transition_pending`) or a task is dispatched (`server_busy`, reason `working`). Otherwise it cancels a transition still at its first event, closes tasks not yet dispatched (`authority_revoked`), cancels an open request and revokes the credential.

### Sessions and the selection

A session is a Claude Code conversation the engagement knows. Its origin is `created` (a fresh session ORBITAL started under your decision) or `adopted` (a conversation ORBITAL did not run). Each session is in one state:

| State | Meaning |
|---|---|
| `reserved` | An id allocated for a creation, not yet committed. Only the transition it was allocated for can select it. |
| `available` | A conversation with trusted history. Only this state can be selected. |
| `unavailable` | Claude Code could not find or resume it (`session_unavailable`). |
| `uncertain` | An activation or a task on it ended with an unknown outcome; a hold decides it. |
| `retired` | Never selectable again: a fresh id whose transition closed without committing, or an id a gate retired. |

The **selection** is the engagement's one selected session, with a **revision**. The revision is `0` while no session is selected, and each committed change adds one. Every task runs in the selected session, resuming its conversation, and its record names the session and revision it ran on. On a bound engagement a task must name both, with its own id (`--task-id T --session S --revision N`). If the selection has moved on, the task is refused with `stale_selection` and runs nowhere.

The host keeps one **working state** at a time:

| Working state | Meaning | A new task gets |
|---|---|---|
| `unbound` | No session is selected | `no_selection` |
| `idle` | Selected, no task, no leftover process | admitted |
| `working` | A task runs | `server_busy`, reason `working` |
| `draining` | Processes of the last task still run after its root ended | `server_busy`, reason `draining` |
| `transition_pending` | An approved transition waits for the session to become quiescent | `server_busy`, reason `transition_pending` |
| `activating` | A transition is between its events 2 and 3 | `server_busy`, reason `activating` |
| `held` | A hold is open | `selection_held` |

### Transitions

A **transition** is one approved change of the selection, with its own id:

| Kind | Meaning | Its target is launched with |
|---|---|---|
| `initial_create` | The engagement's first selection, a fresh session | `--session-id` |
| `create` | A fresh session replaces the selection | `--session-id` |
| `initial_select` | The first selection, an existing conversation | `--resume` |
| `switch` | Another retained session ORBITAL ran | `--resume` |
| `return` | A session selected earlier in the engagement | `--resume` |
| `adopt` | A conversation ORBITAL did not run, while one is selected | `--resume` |

Every transition passes the same events, in this order, and each is recorded in the host's timeline. A is the selected session, B the target:

| Event | What is recorded |
|---|---|
| 1 `decision_verified` | Your decision is verified and consumed; a fresh target's id is reserved. The transition then waits until A is quiescent: the slot free, no hold, no dispatched task, and no turn of A running at the launcher. It closes if its approval expires, or if its cutoff comes within the launcher's freeze margin first. |
| 2a `drain_authorized` | After the host's rechecks, in one transaction: the host's authority to end A, bound to this transition; A's drain hold (`drain_pending`); and the slot reserved. With nothing selected, `source_ended` follows at once. |
| `source_ended` | The launcher's record that A's drain applied, with A's exits confirmed on both sides. An exit that cannot be confirmed opens `leftover_running`, and B never starts. |
| 2b `dispatch_opened` | B's first task is dispatched, with the cutoff you signed as its deadline. |
| 3 `admitted` | The launcher's record of a response start from the provider to B's first prompt. |
| `committed` | In the same transaction as `admitted`: the selection's next revision, the transition, and its request (`applied`). |

A transition that does not commit ends either **`closed`**, with a closure (`denied`, `withdrawn`, `cancelled`, `superseded`, `expired`, `cutoff_passed`, `stale`, `release_gate_unqualified`, `session_unavailable`, `history_mismatch`, `aborted`, `failed`, `discarded` or `unknown`), or **`uncertain`**, with an `activation_uncertain` hold, when the first prompt's delivery is unknown. Either way nothing is committed and nothing is replayed.

- **The selection changes only at `committed`.** Until then A stays selected.
- **`transition show` keeps three outcomes apart:** the selection (committed or not), B's process (live or not), and the first prompt's delivery (`not_released`, `admitted`, `provider_error` or `unknown`). `not_released` needs positive evidence of prevention, and `unknown` is never replayed.
- **An existing target** (a switch, return, adoption or initial selection) must have the history head you signed. Otherwise the launch is refused with `history_mismatch`, before anything is launched. If an attempt fails, the session keeps its id and its last trusted history, and whatever the attempt added to its transcript goes to the launcher's quarantine (D31).
- **An adopted conversation's history** is pinned the first time the launcher describes it: that description is its enrollment.

### Your decisions

Every change is a document you sign:

1. `orbital-control` asks the host for the document. The host issues its exact bytes, stamped with the current authorization epoch.
2. `orbital-control` parses the bytes under the must-understand rules, so it never signs a document it cannot fully read. It checks that they are the document you asked for, and renders every field from them.
3. You type the first 8 characters of the decision id. Anything else signs and sends nothing.
4. It signs those same bytes with `ssh-keygen -Y sign -n orbital-decision@v1` and your key, then sends the bytes and the signature.
5. The host verifies the signature against `<state>/trusted_signers`, for the principal named in `decided_by`, as of `decided_at`, and applies the decision once. For a creation, switch, return or adoption, the launcher verifies the same bytes again against its own copy of your trusted signers before it starts anything.

| Operation | Signed by | Authorizes |
|---|---|---|
| `engagement_create` | `engagement create` | The engagement and its first coordinator credential |
| `engagement_close` | `engagement close` | Closing it and revoking its credential |
| `credential_rotate` | `engagement rotate-credential` | A new coordinator credential; the old one is revoked |
| `create_and_select` | `approve` of a `propose create` request | A fresh session that becomes the selection, with its first task |
| `switch` | `approve` of a `propose switch` request | A switch to a known session, with its first task |
| `select_existing` | `select`, or `recover resolve --as adopt` | Selecting an existing conversation, with its first task |
| `create` | `create` | A fresh session you start, with its first task |
| `cancel_deferred` | `cancel` | Closing an approved change that is still waiting |
| `recover_resolve` | `recover resolve --as discard` or `--as release` | Resolving a hold |
| `extend_deadline` | `deadline extend` | A later deadline for a running task |

`deny` signs a denial (verdict `deny`) of a `create_and_select` or `switch` request. It closes the request and changes nothing else.

**Fields.** Every document carries `type` (`orbital-decision`), `version` (`1`), `decision_id`, `request_id`, `transition_id`, `operation`, `verdict`, `engagement_id`, `authorization_epoch`, `approval_expires_at`, `decided_by` and `decided_at`; a denial carries nothing else. A document that starts a transition also carries `source`, `target`, `purpose`, `brief` (with `brief_sha256` and `brief_bytes`), `context` (every instruction source the session would load, each marked included or not) and `first_task`. `engagement_create` adds `engagement`, `recover_resolve` adds `hold_id` and `resolution`, and `extend_deadline` adds `extension`.

**Times** (D13):

- **A pending Codex request** expires 900 s after it was made, or after it returned to `pending`.
- **An approval** expires at `approval_expires_at`. By default that is 30 minutes after the document; it is never after the cutoff.
- **The first task's cutoff** depends on the change:
  - approving a request: by default the duration Codex asked for (`--execution-timeout`, default 1800 s), counted from when the document is generated and rounded up to the minute;
  - a request a restart sent back to `pending`: the cutoff of the decision it superseded;
  - `create`, `select` or an adoption: 30 minutes, rounded up to the minute.

  `--cutoff TIME` or `--cutoff-in DURATION` sets it (a duration of at least 60 s). It can be at most 14400 s away.

## Setting up

Every step here is yours. `orbital_core` never creates, configures or inspects a sandbox, and never runs `sbx` or `docker`. Each program runs from a **release copy**: a copy of the commit under test, outside every directory mounted into an agent sandbox. "Release copy" below means the directory that holds the `orbital_core` package the program runs from.

### What each place needs

**Host**

- Python 3.11 or later, and OpenSSH's `ssh-keygen` on `PATH` (the host and `orbital-control` refuse to start without it).
- `ORBITAL_HOST_SANDBOX_MOUNTS`, naming every directory you mount into an agent sandbox. The host and `orbital-control` refuse to run if the `orbital_core` package, the Python interpreter, the state directory, the operator socket, the trusted signers or (for `orbital-control`) your signing key lies under one.
- The state directory `<state>`, created with mode `0700`. It holds `authority.sqlite3` (the host's store), `host.lock` (one host per state directory), `trusted_signers`, `operator.sock` and the three link keys `executor.key`, `launcher.key` and `relay.key`. All three keys must be readable at start.
- Your signing key and identity (see [Your identity](#your-identity-and-the-trusted-signers)).

**Launch sandbox** (only you use it; no agent session runs in it, and Claude Code runs there only as the launcher starts it)

- Linux with Landlock, and a cgroup v2 directory delegated to the launcher's user (`ORBITAL_LAUNCHER_CGROUP`). The launcher creates one cgroup per dispatch there.
- The users `orbital-launcher` and `claude-run`.
- The launcher, started by the sandbox's root-owned supervisor with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and no other capability (S-LG2, as [notes/R1a-amendment.md](../notes/R1a-amendment.md) amends it). `CAP_KILL` lets the kernel deliver the parent-death signal to `claude-run`, so Claude Code ends with the launcher. In `/proc/<pid>/status`, the launcher's `CapPrm` and `CapEff` read `00000000000000e0`. Claude Code holds no capability: its `CapInh`, `CapPrm`, `CapEff` and `CapAmb` read zero, with `NoNewPrivs: 1`.
- Claude Code at the pinned version, with updates disabled (`ORBITAL_LAUNCHER_CLAUDE_BIN`). Each launch hard-links the binary into `<launcher state>/launches/<dispatch>/exe/`, so the binary must be on the same file system as the launcher's state, and the kernel must let the launcher's user link it. This was exercised only where `fs.protected_hardlinks` is `0`.
- Your claude.ai login for `claude-run`, with Docker Sandboxes' injection (S-LG4).
- The managed settings at `/etc/claude-code/managed-settings.json` ([below](#managed-settings)).
- The qualification record (`<release copy>/qualification.json`, [below](#the-qualification-record-d32)).
- A read-only copy of your trusted signers (`<release copy>/trusted_signers`).
- The project tree, mounted at the same path as in the worker sandbox, `nodev,nosuid` here.
- `ssh-keygen` on `PATH`: the launcher verifies your signatures itself.
- None of these may resolve under the project root: the release copy, the interpreter, the launcher's state, the qualification record, the trusted signers, the managed settings, the pinned binary, and `claude-run`'s Claude Code directory (`~/.claude`, which holds the user configuration, the transcripts and the credential file). The launcher refuses to start otherwise, and refuses a launch if one has moved there since. It checks the project root only: that none of them lies under another mount an agent sandbox can write is yours to check (S-LG2).

**Worker sandbox**

- The users `orbital-exec` (the executor) and `orbital-tool` (every tool command).
- The tool user must not be root or the executor's user, and must belong to none of the groups `root`, `sudo`, `wheel`, `admin`, `docker`. It must have no access to the Docker socket, no `crontab`, `at` or `batch`, and no systemd user manager.
- The executor, started by a root-owned supervisor from a root-owned release copy, with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and no other capability (S-LW, as [notes/R1a-amendment.md](../notes/R1a-amendment.md) amends it): it runs each tool command as the tool user, and sends a task's leftover processes SIGTERM before it kills them. In `/proc/<pid>/status`, the executor's `CapPrm` and `CapEff` read `00000000000000e0`. A tool command holds no capability: its `CapInh`, `CapPrm`, `CapEff` and `CapAmb` read zero, with `NoNewPrivs: 1`.
- A cgroup delegated to the executor (`ORBITAL_EXECUTOR_CGROUP`), owned by `orbital-exec` and not writable by the tool user.
- The project tree, at the same path as in the launch sandbox. Stop R1's `orbital-bridge serve` and unpublish its port 8765 first.

**Codex sandbox**

- The Codex CLI, whose `codex app-server` the relay runs, and thread C.
- The relay, run as its own user from a root-owned release copy, started by a root-owned supervisor (S-0b).
- The coordinator credential at `~/.config/orbital/coordinator.credential` (mode `0600`), where thread C's commands run.

**Ports and network policy** (plan section 12):

| Sandbox | Publish on the host's loopback | Allow | Deny |
|---|---|---|---|
| Launch | `sbx port publish <launch-sandbox> 127.0.0.1:8780:8780` | Anthropic's hosts; `localhost:8776` | — |
| Worker | `sbx port publish <worker-sandbox> 127.0.0.1:8775:8775` and `127.0.0.1:8776:8776` | nothing on `localhost` | every Anthropic host |
| Codex | `sbx port publish <codex-sandbox> 127.0.0.1:8768:8768` | `localhost:8765` | every Anthropic host |

Each listener binds `eth0`'s address by default, which is what a published port reaches.

### Keys and credentials

Each link has its own key. The host reads its copy from a file; each component reads its own from an environment variable, which it removes from its environment at once (D18).

| Link | The host reads | The other side reads |
|---|---|---|
| Launcher, `/l1/` | `ORBITAL_LAUNCHER_KEY_FILE` (`<state>/launcher.key`) | `ORBITAL_LAUNCHER_KEY`, in the launch sandbox |
| Executor, `/x1/` | `ORBITAL_EXECUTOR_KEY_FILE` (`<state>/executor.key`) | `ORBITAL_EXECUTOR_KEY`, in the worker sandbox |
| Relay, `/r1/` | `ORBITAL_RELAY_KEY_FILE` (`<state>/relay.key`) | `ORBITAL_RELAY_KEY`, in the Codex sandbox |
| Agent gateway, `/v1/` `/v2/` | the engagement's coordinator credential, in its store | `ORBITAL_BRIDGE_CREDENTIAL_PATH` (`delegate`, `task`, `selection`, `propose`); `ORBITAL_BRIDGE_KEY` (R1's `submit`, `wait`, `ping`) |
| Exec service, `/e1/` | issues one exec token per dispatch (32 random bytes), never stored | the launcher passes it to that dispatch's Claude Code as `ORBITAL_EXEC_TOKEN` |
| Operator socket | no key: the socket's mode `0600`, and a peer whose user is the host's own | — |

- **A key** is base64url text of at least 32 bytes, such as the output of `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`.
- **A key file** holds the key on one line. It is a regular file (not a symbolic link), owned by the host's user, mode `0600` or `0400`.
- **On each component's side**, enter the same key in the shell that starts it, for example `read -rs ORBITAL_LAUNCHER_KEY; export ORBITAL_LAUNCHER_KEY`. Never put it in `/etc/sandbox-persistent.sh`, a profile, the project tree or the shell history.

### Your identity and the trusted signers

`orbital-control` signs with your OpenSSH key, by default `~/.ssh/orbital_operator` (`ORBITAL_OPERATOR_SIGNING_KEY`). A passphrase is asked for on your terminal, or the key comes from your SSH agent (`SSH_AUTH_SOCK`). `ORBITAL_OPERATOR_IDENTITY` is your principal, such as `alice@macbook`: up to 128 characters, starting with a letter or digit, then letters, digits and `._@+-`. To create the key and the host's trusted signers, in the host's default `<state>`:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/orbital_operator
install -d -m 0700 ~/.local/state/orbital/host
echo "alice@macbook namespaces=\"orbital-decision@v1\" $(cat ~/.ssh/orbital_operator.pub)" \
  > ~/.local/state/orbital/host/trusted_signers
```

- **The host** reads `<state>/trusted_signers`, in OpenSSH's `allowed_signers` format. At every start it verifies every recorded decision again, as of that decision's own time (`valid-before` options are honoured), and opens an `integrity_failure` hold for each decision that no longer verifies.
- **The launcher** verifies activation decisions against its own read-only copy, `ORBITAL_LAUNCHER_TRUSTED_SIGNERS` (default `<release copy>/trusted_signers`). Install that copy root-owned in the launch sandbox, and update it whenever you change the host's.

### Environment variables

Unset or blank variables take their defaults. `<state>` is each program's own state directory.

**`orbital-host serve`** (host):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_HOST_SANDBOX_MOUNTS` | **required** | Every directory mounted into an agent sandbox: absolute paths separated by `:`, or `none` |
| `ORBITAL_HOST_STATE_DIR` | `$XDG_STATE_HOME/orbital/host` (`~/.local/state/orbital/host`) | The host's store, lock, trusted signers and key files |
| `ORBITAL_HOST_SOCKET_PATH` | `<state>/operator.sock` | The operator socket |
| `ORBITAL_HOST_AGENT_ADDRESS` | `127.0.0.1:8765` | The agent gateway |
| `ORBITAL_HOST_RETAINED_TASKS` | `100` | Finished tasks kept whole ([Retention](#retention)) |
| `ORBITAL_LAUNCHER_CONTROL_URL` · `ORBITAL_LAUNCHER_KEY_FILE` | `http://127.0.0.1:8780` · `<state>/launcher.key` | The launcher link |
| `ORBITAL_EXECUTOR_URL` · `ORBITAL_EXECUTOR_KEY_FILE` | `http://127.0.0.1:8775` · `<state>/executor.key` | The executor link |
| `ORBITAL_RELAY_URL` · `ORBITAL_RELAY_KEY_FILE` | `http://127.0.0.1:8768` · `<state>/relay.key` | The relay link |
| `ORBITAL_CLOCK_ERROR_BOUND` | the kernel's reported maximum error, else `1` | The host clock's error bound ε in seconds, sent with every reading (D29) |

**`orbital-control`** (host):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_HOST_SANDBOX_MOUNTS` | **required** | As for the host. `orbital-control` also refuses when your signing key lies under one |
| `ORBITAL_OPERATOR_IDENTITY` | **required** | Your principal, as your trusted signers name it; written into `decided_by` |
| `ORBITAL_OPERATOR_SIGNING_KEY` | `~/.ssh/orbital_operator` | Your private key, or its `.pub` with the key in your SSH agent |
| `ORBITAL_HOST_STATE_DIR` · `ORBITAL_HOST_SOCKET_PATH` | as for the host | Where the host's socket and trusted signers are |

Every `orbital-control` command needs these variables, including the commands that only read.

**`orbital-launcher serve`** and **`orbital-launcher check`** (launch sandbox):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_LAUNCHER_KEY` | **required** | The launcher key, the same as the host's `launcher.key` |
| `ORBITAL_LAUNCHER_CLAUDE_BIN` | **required** | The pinned Claude Code binary |
| `ORBITAL_LAUNCHER_PROJECT_ROOT` | **required** | The one working root, never `/`. Claude Code runs there |
| `ORBITAL_LAUNCHER_CGROUP` | **required** | The cgroup v2 directory delegated to the launcher's user |
| `ORBITAL_LAUNCHER_RUN_USER` | `claude-run` | The user Claude Code runs as |
| `ORBITAL_LAUNCHER_STATE_DIR` | `/var/lib/orbital-launcher` | The launcher's own directory, mode `0711` (see below) |
| `ORBITAL_LAUNCHER_EXEC_URL` | `http://host.docker.internal:8776` | The exec service, as the exec client reaches it |
| `ORBITAL_LAUNCHER_BIND` · `ORBITAL_LAUNCHER_PORT` | `eth0`'s address · `8780` | The `/l1/` listener |
| `ORBITAL_LAUNCHER_QUALIFICATION_FILE` | `<release copy>/qualification.json` | The qualification record (D32) |
| `ORBITAL_LAUNCHER_TRUSTED_SIGNERS` | `<release copy>/trusted_signers` | The launcher's copy of your trusted signers |
| `ORBITAL_LAUNCHER_CLAUDE_ARGS` | unset | Extra Claude Code arguments, split as a shell would. The launcher refuses to start when one of them is a flag it sets itself or that would change the session, the credential, the context or the output contract (plan section 8.5) |
| `ORBITAL_ALLOW_OTHER_CREDENTIAL` | unset | `1`, `true` or `yes`: your override of `credential_not_subscription` (D23) |
| `ORBITAL_FREEZE_MARGIN_SECONDS` · `ORBITAL_CLOCK_DRIFT_PPM` | `1` · `100` | The freeze margin m and the drift allowance ρ of the time bound (D29) |

The launcher's state directory holds `launcher.sqlite3` (its record), `launcher.lock` (one launcher per state directory), `run/gate.sock`, `launches/` (one directory per dispatch), `quarantine/` and `mcp.json`. It must belong to the launcher's user. At start the launcher also writes Claude Code's user settings, `~claude-run/.claude/settings.json` (`{}`, mode `0644`, owned by the launcher's user).

`ORBITAL_LAUNCHER_MANAGED_SETTINGS`, `ORBITAL_LAUNCHER_RUN_USER_HOME`, `ORBITAL_LAUNCHER_TEST_HOLD` and `ORBITAL_LAUNCHER_TEST_ALLOWANCE_SECONDS` are honoured only under `--test-profile`, the temporary harness's profile, and refused otherwise.

From its own environment the launcher passes only `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` (and their lower-case forms), `SSL_CERT_FILE`, `SSL_CERT_DIR` and `NODE_EXTRA_CA_CERTS` to Claude Code. It sets the rest itself, so you never set them: `HOME`, `USER` and `LOGNAME` (the run user's), `LANG=C.UTF-8`, `DISABLE_AUTOUPDATER=1`, `DISABLE_UPDATES=1`, `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=0`, `PATH=<launch>/bin:/usr/bin:/bin`, `SHELL` and `CLAUDE_CODE_SHELL_PREFIX` (the per-launch forwarding programs), `ORBITAL_EXEC_URL`, `ORBITAL_EXEC_TOKEN`, `ORBITAL_GATE_SOCKET` and `ORBITAL_DISPATCH_ID`.

**`orbital-bridge serve`** (worker sandbox, the executor; also in [bridges.md](bridges.md#configuration)):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_EXECUTOR_KEY` | **required** | The executor key, the same as the host's `executor.key` |
| `ORBITAL_EXECUTOR_BIND` · `ORBITAL_EXECUTOR_PORT` | `eth0`'s address · `8775` | The `/x1/` listener |
| `ORBITAL_EXEC_BIND` · `ORBITAL_EXEC_PORT` | `eth0`'s address · `8776` | The exec service, `/e1/` |
| `ORBITAL_EXECUTOR_STATE_DIR` | `$XDG_STATE_HOME/orbital/executor` (`~/.local/state/orbital/executor`) | The executor's record, lock and owner file |
| `ORBITAL_EXECUTOR_CGROUP` | unset | The delegated cgroup. Without it the profile does not hold |
| `ORBITAL_EXEC_USER` · `ORBITAL_TOOL_USER` | `orbital-exec` · `orbital-tool` | The protected worker's two users (OD-17) |
| `ORBITAL_BRIDGE_WORKDIR` | the current directory | The project root on the worker side |
| `ORBITAL_LEFTOVER_GRACE_SECONDS` | `10` | How long processes a task's root left may run before they are ended (D17) |
| `ORBITAL_FREEZE_MARGIN_SECONDS` · `ORBITAL_CLOCK_DRIFT_PPM` | `1` · `100` | As for the launcher |

`ORBITAL_TOOL_PATH` and `ORBITAL_TOOL_HOME` are honoured only under `--test-profile`. When the profile does not hold, the executor refuses dispatches (`profile_violation`).

**`orbital-codex serve`**, **`orbital-codex attach-token`** and **`orbital-codex attach`** (Codex sandbox, the relay):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_RELAY_KEY` | **required** (`serve`) | The relay key, the same as the host's `relay.key` |
| `ORBITAL_CODEX_THREAD_ID` | **required** (`serve`) | Thread C, a canonical UUID: the only thread the relay resumes and attests |
| `ORBITAL_RELAY_BIND` · `ORBITAL_RELAY_PORT` | `eth0`'s address · `8768` | The `/r1/` listener |
| `ORBITAL_RELAY_STATE_DIR` | `$XDG_STATE_HOME/orbital/relay` (`~/.local/state/orbital/relay`) | Mode `0700`: `relay.sqlite3`, `relay.lock`, `attach.sock`, `tui.sock`. `attach-token` and `attach` must see the same directory |
| `ORBITAL_RELAY_CODEX_BIN` | `codex` | The Codex CLI whose app-server, and whose TUI in a PTY of its own, the relay runs |
| `ORBITAL_CODEX_PROBE_STATE_DIR` | none | Only for the feasibility probe (`serve --probe`, `attach-token --probe`, `attach --probe`, `probe`): the probe relay's state directory, never the relay's own |

A relay's store stays bound to the thread it first served. A new thread needs a new state directory.

The relay runs the genuine Codex TUI itself, in a PTY of its own, as `<codex> --remote unix://<relay state>/tui.sock resume <thread C>`, and admits on `tui.sock` only the process it started. The PTY is 80 columns by 24 rows until a terminal attaches and sets its size. When the TUI ends, the relay starts it again after 1 s, then after twice as long each time up to 30 s, and after 1 s again once a TUI has run for 60 s.

**Codex-side commands** (`delegate`, `task`, `selection`, `propose`; R1's `submit`, `wait`, `ping`). These are documented in full in [bridges.md](bridges.md#configuration):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_BRIDGE_URL` | `http://host.docker.internal:8765` | The agent gateway |
| `ORBITAL_BRIDGE_CREDENTIAL_PATH` | `~/.config/orbital/coordinator.credential` | The coordinator credential's file |
| `ORBITAL_CODEX_THREAD_ID` | unset | Thread C's id, sent as a hint; it never authenticates. On a bound engagement, a hint naming another thread is refused (`codex_thread_mismatch`) |
| `ORBITAL_BRIDGE_KEY` | required by `submit`, `wait`, `ping` | The compatibility engagement's coordinator credential |
| `ORBITAL_BRIDGE_EXECUTION_TIMEOUT` · `ORBITAL_BRIDGE_MAX_WAIT` · `ORBITAL_BRIDGE_POLL_INTERVAL` · `ORBITAL_BRIDGE_REQUEST_TIMEOUT` · `ORBITAL_BRIDGE_MAX_RETRIES` · `ORBITAL_BRIDGE_MAX_REQUEST_BYTES` | `1800` · the execution timeout + 60 · `2` · `30` · `5` · `1048576` | Timing, retries and the size pre-check |

### Managed settings

Claude Code reads its managed settings from `/etc/claude-code/managed-settings.json`, and they override every other settings level. Install the file in the launch sandbox as a regular file (not a symbolic link), owned by root, mode `0644`. The launcher's code renders its content: `managed_settings_document` in `orbital_core/launcher/session_gate.py`. Render it for your installation, from the launcher's release copy, with the interpreter that runs the launcher:

```bash
cd <release copy>
<the launcher's python3> -I - > managed-settings.json <<'EOF'
import json, sys
from pathlib import Path
sys.path.insert(0, ".")
from orbital_core.launcher.session_gate import managed_settings_document
from orbital_core.launcher.utils import release_copy_dir
print(json.dumps(managed_settings_document(
    python=Path(sys.executable),        # the interpreter ORBITAL's hooks run with
    release_dir=release_copy_dir(),     # the release copy, as the launcher finds it
    project_root=Path("/work/project"), # your ORBITAL_LAUNCHER_PROJECT_ROOT
    shell="orbital-shell",              # found on each launch's PATH (below)
    prefix="orbital-exec",
), indent=2))
EOF
sudo install -D -o root -g root -m 0644 managed-settings.json /etc/claude-code/managed-settings.json
```

The function's optional `credential_file=Path(...)` adds three more deny rules: `Read`, `Edit` and `Write` of that file.

For the interpreter `/usr/bin/python3`, the release copy `/opt/orbital/release` and the project root `/work/project`, the document is exactly:

```json
{
  "allowManagedHooksOnly": true,
  "allowManagedPermissionRulesOnly": true,
  "allowManagedMcpServersOnly": true,
  "allowedMcpServers": [],
  "permissions": {
    "disableBypassPermissionsMode": "disable",
    "deny": [
      "Read(//etc/**)", "Read(//home/**)", "Read(//root/**)", "Read(//var/**)", "Read(//tmp/**)",
      "Read(//usr/**)", "Read(//opt/**)", "Read(//proc/**)", "Read(//sys/**)", "Read(//srv/**)",
      "Edit(//etc/**)", "Edit(//home/**)", "Edit(//root/**)", "Edit(//var/**)", "Edit(//tmp/**)",
      "Edit(//usr/**)", "Edit(//opt/**)", "Edit(//proc/**)", "Edit(//sys/**)", "Edit(//srv/**)",
      "Write(//etc/**)", "Write(//home/**)", "Write(//root/**)", "Write(//var/**)", "Write(//tmp/**)",
      "Write(//usr/**)", "Write(//opt/**)", "Write(//proc/**)", "Write(//sys/**)", "Write(//srv/**)"
    ]
  },
  "disableRemoteControl": true,
  "autoMemoryEnabled": false,
  "claudeMdExcludes": ["/work/project/**/CLAUDE.md", "/work/project/**/CLAUDE.local.md"],
  "env": {
    "SHELL": "orbital-shell",
    "CLAUDE_CODE_SHELL_PREFIX": "orbital-exec",
    "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "0",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "DISABLE_AUTOUPDATER": "1",
    "DISABLE_UPDATES": "1",
    "ANTHROPIC_API_KEY": "",
    "ANTHROPIC_AUTH_TOKEN": "",
    "ANTHROPIC_BASE_URL": "",
    "CLAUDE_CODE_OAUTH_TOKEN": "",
    "CLAUDE_CODE_USE_BEDROCK": "",
    "CLAUDE_CODE_USE_VERTEX": "",
    "CLAUDE_CODE_USE_FOUNDRY": ""
  },
  "hooks": {
    "ConfigChange": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "ConfigChange"],
      "timeout": 5, "onFailure": "block"}]}],
    "CwdChanged": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "CwdChanged"],
      "timeout": 5, "onFailure": "block"}]}],
    "InstructionsLoaded": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "InstructionsLoaded"],
      "timeout": 5, "onFailure": "block"}]}],
    "Notification": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "Notification"],
      "timeout": 5, "onFailure": "block"}]}],
    "PostToolUse": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "PostToolUse"],
      "timeout": 5, "onFailure": "block"}], "matcher": "*"}],
    "PreCompact": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "PreCompact"],
      "timeout": 5, "onFailure": "block"}]}],
    "PreToolUse": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "PreToolUse"],
      "timeout": 5, "onFailure": "block"}], "matcher": "*"}],
    "SessionEnd": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "SessionEnd"],
      "timeout": 5, "onFailure": "block"}]}],
    "SessionStart": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "SessionStart"],
      "timeout": 5, "onFailure": "block"}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "Stop"],
      "timeout": 5, "onFailure": "block"}]}],
    "StopFailure": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "StopFailure"],
      "timeout": 5, "onFailure": "block"}]}],
    "SubagentStart": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "SubagentStart"],
      "timeout": 5, "onFailure": "block"}]}],
    "SubagentStop": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "SubagentStop"],
      "timeout": 5, "onFailure": "block"}]}],
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "UserPromptSubmit"],
      "timeout": 5, "onFailure": "block"}]}],
    "WorktreeCreate": [{"hooks": [{"type": "command", "command": "/usr/bin/python3",
      "args": ["-I", "/opt/orbital/release/orbital_core/launcher/hook_command.py", "WorktreeCreate"],
      "timeout": 5, "onFailure": "block"}]}]
  }
}
```

- **Hooks only, permission rules only, no MCP server.** `allowManagedHooksOnly`, `allowManagedPermissionRulesOnly` and `allowManagedMcpServersOnly` (with `allowedMcpServers: []`) leave only these hooks and rules in force.
- **No bypass mode, no Remote Control, no auto memory.** `permissions.disableBypassPermissionsMode` is `"disable"`, `disableRemoteControl` is `true` and `autoMemoryEnabled` is `false`.
- **The deny rules** cover `Read`, `Edit` and `Write` of `/etc`, `/home`, `/root`, `/var`, `/tmp`, `/usr`, `/opt`, `/proc`, `/sys` and `/srv`, except the top-level directory that holds the project tree. `/work` is none of these, so the example has all 30 rules. A project under `/home` would leave the three `/home` rules out.
- **`claudeMdExcludes`** excludes every `CLAUDE.md` and `CLAUDE.local.md` under the project tree. One loads only if your decision includes it (`--allow-instructions`); the session then receives its signed text through `--append-system-prompt`.
- **`env`** does three things:
  - it points `SHELL` and `CLAUDE_CODE_SHELL_PREFIX` at ORBITAL's forwarding programs;
  - it turns agent teams, auto memory and updates off;
  - it empties every credential and endpoint variable.
- **`hooks`** has one exec-form hook for each of the 15 events the gates read: `<python> -I <release copy>/orbital_core/launcher/hook_command.py <event>`, with `timeout` 5 and `onFailure: "block"`.
  - `PreToolUse` and `PostToolUse` match every tool (`"*"`).
  - When the hook command gets no usable answer from the launcher's gate, the result depends on the event. For `UserPromptSubmit`, `PreToolUse`, `PostToolUse` and `PreCompact` it blocks (exit 2). For the other events it lets the event proceed (exit 0).

**How the launcher checks the file:**

- **At start** the launcher reads the file: a JSON object of at most 1 MiB. It records the file's SHA-256 and the digest of its `hooks` (the SHA-256 of the canonical JSON of `{"hooks": …}`). Both appear in `GET /l1/hello` and in `orbital-launcher check`. A missing or unreadable file is reported; the launcher still starts, but launches nothing.
- **Before every launch** the file's digest must still be the one recorded at start, or the launch is refused with `config_changed`. The file must also be root's and writable by no one but its owner, or the launch is refused the same way; the file `ORBITAL_LAUNCHER_MANAGED_SETTINGS` names under `--test-profile` must not belong to `claude-run`. The user settings the launcher wrote must also be unchanged, still the launcher's, and writable by no one else. A file missing at start gives no `hooks` digest, which voids every qualification record: outside `--test-profile` each task is then refused with `release_gate_unqualified` before it reaches a launch, and under it each launch with `config_changed`. Restart the launcher after you change the file.
- **The qualification record** names the `hooks` digest it was qualified with. Changing the interpreter path or the release copy path changes that digest, which voids the record (`hook_settings_changed`).
- **What it does not check.** The launcher does not compare the file with what `managed_settings_document` renders. `orbital-launcher check` reports the file's owner, mode and digest under `protected_paths`: verify them there.
- **Credentials.** An `apiKeyHelper` in the managed or user settings, or a non-empty `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or `CLAUDE_CODE_OAUTH_TOKEN` in their `env` or in the launcher's own environment, refuses every launch with `credential_not_subscription`, unless you set `ORBITAL_ALLOW_OTHER_CREDENTIAL`.
- **Two values of `SHELL`.** The managed `env` carries the fixed `SHELL` and `CLAUDE_CODE_SHELL_PREFIX` above. Each launch also sets `SHELL=<launch>/bin/orbital-shell` and `CLAUDE_CODE_SHELL_PREFIX=<launch>/bin/orbital-exec` in the process environment, with `<launch>/bin` first on `PATH`, where `<launch>` is `<launcher state>/launches/<dispatch>`. Render the names `orbital-shell` and `orbital-exec`, as above: on that `PATH` they find the same two programs. Which of the two values the pinned CLI applies, and whether it accepts these programs as its shell, has not been measured; F-1's record of the programs Claude Code tries to execute may show it.

Each launch runs `<launch>/exe/<binary>` with these arguments:

```
[ORBITAL_LAUNCHER_CLAUDE_ARGS] -p --output-format stream-json --verbose --include-partial-messages
--setting-sources user --strict-mcp-config --mcp-config <launcher state>/mcp.json
[--append-system-prompt <the signed instruction pieces>] (--session-id S | --resume S)
```

The process runs as `claude-run`, in its own cgroup, with `no_new_privs` and the launch's Landlock ruleset.

### The qualification record (D32)

The launcher refuses a dispatch on a mode without a qualified record (`release_gate_unqualified`), except under `--test-profile`. A qualified record must match the running Claude Code version and the managed `hooks` digest. The host refuses a task or a decision the same way, from what the launcher last reported in its hello, whatever the launcher's profile. Only print mode is implemented: `terminal` is refused with `mode_unsupported`. Phase F writes the record from RG-1 … RG-3, and **no record exists yet**. Never write `"qualified": true` without that evidence. The file has this form:

```json
{"version": 1, "records": [
  {"claude_code": "2.1.336", "mode": "print",
   "hook_settings_sha256": "<the hooks digest orbital-launcher check reports>",
   "qualified": true, "basis": "gate", "run_ids": ["<the evidence's run ids>"],
   "builtin_tools_sha256": null, "recorded_at": null}
]}
```

- **Keys.** Each record has exactly these eight keys. `mode` is `print` or `terminal`. `basis` is `gate` or `barrier`, and a qualified record needs it, together with `run_ids`:
  - `gate`: the gate was shown to block each failure kind;
  - `barrier`: the launcher evaluates every release condition itself immediately before it hands the bytes over, and F-1 (or F-L) shows that the CLI cannot submit them earlier.
- **One record per key.** The file may hold at most one record per version, mode and hooks digest.
- **Void records.** A record is void when the running version differs (`claude_code_changed`) or the hooks digest differs (`hook_settings_changed`).
- **When it is read.** The launcher reads the file at its start, at every `open_dispatch` and for every hello.

### Checks before you start

- **`orbital-launcher check [--test-profile]`** needs the same variables as `serve`, the key included. It prints a JSON report:
  - the release copy and the test profile;
  - the project root, the run user and their home;
  - the listener and the exec URL;
  - the cgroup's facts;
  - the Claude Code version and Landlock's ABI;
  - the managed settings' path, digest, hooks digest and error;
  - every qualification record, with its `void` reason;
  - the owner, mode and digest of every protected path;
  - the placement check.

  It exits `0` when nothing is wrong. Otherwise it exits `1` and prints each problem as `orbital-launcher: refused: …` on standard error. A problem is any of: a protected path under the project root, a binary that reports no version, missing or unreadable managed settings, no trusted signers, an unknown run user, or no Landlock. A configuration error exits `2`.
- **`orbital-bridge serve --check`** needs no key. It prints `{"service", "release", "profile": {"holds", "problems", "facts"}, "cgroup_problem"}`, and exits `0` when the worker profile holds and `1` otherwise.
- **`orbital-codex attach-token [--json]`** asks the running relay, over its attach socket, for a one-time code, and prints it with the command that attaches your terminal to the relay's TUI: `orbital-codex attach`.
  - A code is valid for 600 s and admits one attach. At most 4 codes are open at once.
  - Only the relay's own user, or root, can ask for a code or attach.
  - It exits `1` when the attach socket is unavailable.
- **`orbital-codex attach`** attaches this terminal to the relay's PTY, where the genuine Codex TUI runs. It asks for the code without echoing it, never as an argument, which other processes can read. It sends the code, with your window's size, only to a socket at the relay's attach path that belongs to your user and is served by your user or root.
  - Once attached, what you type goes to the TUI, and its output comes to your terminal: the last 256 KiB first, then a redrawn screen. Resizing your window resizes the PTY.
  - `Ctrl-]` detaches and restores your terminal; closing the terminal detaches too. One terminal is attached at a time: the relay refuses another while one is.
  - When the TUI ends, a line says so, with its status and whether the relay starts it again; the stream then goes on with the next TUI. When the relay stops or restarts, `attach` ends with status `1`.
  - The proxy refuses whatever would move the TUI off thread C (`thread_change_refused`). Codex's server requests never reach the TUI: the relay holds each on its structured path (`/r1/`), where an approval or an input request takes an answer signed with the relay key, and it declines `attestation/generate` at once. An answer the TUI sends is dropped. A held request also ends without the relay's answer: when its turn is interrupted or completes, when the connection it came on ends, when the relay restarts, or when the app-server reports it answered by a client the relay does not know, which the relay raises as an alert.
- **`orbital-codex serve --probe`**, with **`attach-token --probe`**, **`attach --probe`** and **`orbital-codex probe`**, is R3's feasibility probe, on a scratch thread. `serve --probe` keeps its store in `ORBITAL_CODEX_PROBE_STATE_DIR` and does not read `ORBITAL_CODEX_THREAD_ID`: its first start begins a thread and binds the store to it, and every later start resumes that thread. It writes `probe-log.jsonl` there (ids, digests and statuses, never text) and serves the raw-answer route the probe needs. `orbital-codex probe` is its client on the structured path; `orbital-codex probe --help` lists its commands.

Start in the order of the plan's S-0: the host service, then the executor, the launcher and the relay. `orbital-control status` shows each link as reachable or unreachable.

## Using it

### `orbital-control`

`orbital-control` talks only to the operator socket. "Signed" commands go through [Your decisions](#your-decisions): they render the document, wait for you to type the first 8 characters of its id, sign it and send it. "Reads" change nothing.

| Command | Kind | What it does |
|---|---|---|
| `status [--json]` | read | The engagement, the selection and its revision, the working state, a pending request, open holds, the current and last transition, the last activation failure, each link (the launcher with its Claude Code version and open dispatch), any store that cannot be written, and the authorization epoch |
| `engagement create (--codex-thread ID \| --compatibility) [--workdir DIR] [--label TEXT] [--approval-expires TIME] [--credential-out FILE]` | signed | Open the engagement; prints the coordinator credential once, or writes it to FILE |
| `engagement show [--json]` | read | The open engagement |
| `engagement close [--approval-expires TIME]` | signed | Close it (see [The engagement](#the-engagement)) |
| `engagement rotate-credential [--approval-expires TIME] [--credential-out FILE]` | signed | A new coordinator credential |
| `sessions [--json]` | read | The engagement's sessions, and which one is selected |
| `create --purpose P --brief-file F [--cutoff TIME \| --cutoff-in DURATION] [--approval-expires TIME] [--allow-instructions PATH\|all]` | signed | Start a new session with its first input. `--purpose` is required: `--help` lists it as optional, but without it `create` refuses (exit 1) |
| `select --brief-file F [--purpose P] [--cutoff TIME \| --cutoff-in DURATION] [--approval-expires TIME] [--allow-instructions PATH\|all] SESSION_ID` | signed | Select an existing conversation with its next input: an initial selection, a switch, a return or an adoption |
| `requests [--state {pending,approved,applied,failed,denied,expired,stale,withdrawn,cancelled,cutoff_passed,unknown}] [--json]` | read | Codex's requests, newest first: each one's state, kind, target, purpose, source selection, brief size and first task. `--state` keeps only the requests in that state |
| `show [--cutoff TIME \| --cutoff-in DURATION] [--approval-expires TIME] [--allow-instructions PATH\|all] REQUEST_ID` | read | Render the document that would approve a pending request, as `approve` does, and sign nothing |
| `approve [--cutoff TIME \| --cutoff-in DURATION] [--approval-expires TIME] [--allow-instructions PATH\|all] REQUEST_ID` | signed | Approve a request. The host issues a fresh document each time. The approval is consumed once |
| `deny REQUEST_ID` | signed | Deny a request |
| `cancel REQUEST_ID` | signed | Close an approved request's transition while it still waits for quiescence. A keeps working and accepts its next task. After the authority to end A is recorded, `cancel` is refused (`transition_pending`): use `transition abort` |
| `deadline extend --to TIME [--wait SECONDS] TASK_ID` | signed | Extend a running task's deadline (D30) |
| `transition show [--json] X` | read | A transition's events, A's process as its end left it, A's drain hold with its release evidence, and the three outcomes. It answers even while a drain hold refuses everything else |
| `transition abort X` | not signed | Abort transition X before its admission (D27) |
| `launcher record [--dispatch ID] [--transition ID] [--since T] [--after SEQUENCE] [--limit N] [--json]` | read | The launcher link, its hello (versions, the qualification records that apply), the unanswered commands and the launcher's record |
| `relay attestations [--thread ID] [--json]` | read | The relay link and its attestation ledger |
| `recover list [--json]` | read | The open holds: kind, subject, since when, why |
| `recover resolve --as {discard,adopt,release} [--brief-file F] [--purpose P] [--cutoff TIME \| --cutoff-in DURATION] [--approval-expires TIME] [--allow-instructions PATH\|all] HOLD_ID` | signed | Resolve a hold ([Holds](#holds)) |
| `history [--json]` | read | One committed transition per change of the selection, oldest first |
| `timeline [--json]` | read | Every timeline entry, oldest first. Entries hold ids, sizes, states and times, never a prompt, brief, response, credential or signature |

- **`TIME`** is an absolute time with its offset, such as `2026-12-01T10:30:00Z` or `2026-12-01 11:30+01:00`.
- **`DURATION`** is a value such as `90m`, `1h30m`, `45s` or `2h`, or plain seconds.
- **`--brief-file F`** names the next input. The file must be UTF-8, not empty, and at most 1048576 bytes.
- **`--allow-instructions PATH|all`** (repeatable) includes one instruction source the session would load, or all of them. `show` and `approve` list every source, each marked included or not.
- **Extending a deadline.**
  - The host refuses, with nothing extended, in these cases:
    - the task is not running;
    - the deadline you saw is no longer the current one;
    - the deadline has passed by the host's clock (`deadline_passed`);
    - another extension of the task is still unknown (`extension_pending`).
  - The launcher's record is the one outcome: `applied`, `refused`, `not propagated`, or `application unknown` while that record cannot be read.
  - `deadline extend` follows the outcome for `--wait` seconds (default 30) and exits `0` only for `applied`.
- **Aborting a transition.** The host orders an abort against the authority to end A and against B's dispatch:
  - **Before the authority**, the transition closes and A stays usable.
  - **After it**, with B's dispatch never opened, the abort is acknowledged, and A's drain hold keeps A fenced until its release evidence.
  - **Once B's dispatch is open**, the launcher decides. Either the transition is `aborted` (B is frozen, then ended), or the abort is refused with `not_applied: admitted` when the admission came first. A refused abort never becomes a Stop.

  `transition abort` exits `0` only when the transition was aborted.
- **Exit codes:** `0` success; `1` a failure or refusal, including a confirmation you did not give; `2` a usage or configuration error; `130` interrupted.

A first session, in outline:

```bash
orbital-control engagement create --codex-thread <thread C> --credential-out coordinator.credential
orbital-control create --brief-file first-task.md --purpose 'the first task' --cutoff-in 1h
orbital-control status
```

Then Codex delegates. When it proposes a change, read the request with `requests` and `show REQUEST_ID`, and answer with `approve` or `deny`.

### The Codex side

Codex, on thread C, uses `orbital-bridge` against the gateway; [bridges.md](bridges.md) is its reference:

- `delegate` gives the selected session a task and prints NDJSON, the task id first. `task TASK_ID` reads the task again. `selection [--transitions] [--sessions]` shows the selection, its revision and the working state.
- `propose create` asks for a fresh session; `propose switch SESSION_ID` asks for a switch to a known one. Each carries its first brief and `--purpose P`. `propose status ID [--wait]` reads a request, and `propose withdraw ID` withdraws it.
- On a bound engagement, a mutating command (`delegate`, `propose create`, `propose switch`, `propose withdraw`) is admitted only if thread C's model emitted it as one shell call: `orbital-bridge <command> <options> - --heredoc <<'ORBITAL_BRIEF_<32 hex digits>'`, the input lines, then the delimiter line. `propose withdraw` is the command line alone. `--print-delimiter` prints a fresh delimiter, a fresh id and the current selection.
- Codex cannot approve or deny: decisions are taken only on the operator socket. The paste-ready notes for an agent are in [bridges.md](bridges.md#usage-notes-for-the-codex-side).

## Restarts and recovery

### The authorization epoch

Each start of `orbital-host serve` begins a new authorization epoch: 128 random bits, which `status` shows. Every decision document carries the epoch it was issued in. A document from another epoch is refused with `epoch_superseded`, so a document rendered before a restart must be issued and signed again. Before its servers take anything, the host:

1. verifies every recorded decision again against the trusted signers, as of that decision's own time. A decision that no longer verifies opens `integrity_failure`;
2. supersedes every decision recorded but not applied before the authority to end A. Its transition closes, and its request returns to `pending` with a new 900 s expiry. Approve it again: its default cutoff stays the superseded decision's;
3. carries every transition past that authority, and every dispatch the previous epoch carried, from the launcher's record, never replaying anything:
   - an authority of the previous epoch whose drain never applied is superseded, and that drain is revoked by its id;
   - an open drain hold stays until its release evidence;
4. applies the restore rule when the host's store turns out to have been restored, for example when a component reports a command the host has no record of. It opens `integrity_failure`, and a superseded decision's request closes `unknown`, with its ids retired: Codex proposes again.

The launcher, the executor and the relay each begin their own epoch at their start. A command for an earlier epoch of one of them is answered `not_applied: epoch_superseded` and acts on nothing.

### Holds

A hold stops new work on the selection (`selection_held`) until it is released. `integrity_failure` and `profile_violation` stop admission everywhere.

| Kind | Opened when | Keeps the slot | You may sign |
|---|---|---|---|
| `outcome_unknown` | A dispatched task's outcome cannot be established | yes | `release` |
| `activation_uncertain` | A transition's first prompt was released, or handed over, and neither admission nor failure is recorded | yes | `discard`, `adopt` |
| `orphan_running` | A process of a dispatch the host considers ended is still live | yes | `release` |
| `leftover_running` | A process a task's root left could not be confirmed gone | yes | `release` |
| `dispatch_open_unknown` | Whether the launcher opened a dispatch is unknown. The host asks the launcher by the dispatch's id until it answers | yes | `release` |
| `integrity_failure` | A record's instance changed, its sequence went backwards, a recorded decision no longer verifies, or a restore was detected | no | `release` |
| `profile_violation` | The worker sandbox does not hold the supported profile (a `foreign_run`) | no | `release` |
| `drain_pending` | A's drain hold, from event 2a | yes | nothing: only its evidence releases it (D33) |
| `config_changed` | Claude Code's configuration changed during a session | no | `release` |

Some holds are released by the evidence they wait for (`reconciled`). For example, `drain_pending` is released once A's exits are confirmed, and `dispatch_open_unknown` once the launcher answers. `recover list` shows what is still open; it only reads, so it answers while a hold refuses everything else. `recover resolve HOLD_ID --as RESOLUTION` signs your resolution:

- **`--as discard`** (`activation_uncertain`) keeps the previous selection and closes the transition.
  - A fresh target's id is retired.
  - An existing target keeps its trusted history, and what the attempt added is quarantined (D31).
  - It is refused when the launcher's record shows the prompt admitted.
- **`--as adopt`** (`activation_uncertain`) takes `--brief-file` (required), `--purpose`, the cutoff options and `--allow-instructions`, like `create`. It signs a new `select_existing` decision and a new transition that adopts the session with the first input you give. Its history is the transcript as it is, including whatever the attempt may have added, shown before you sign.
- **`--as release`** (every other kind except `drain_pending`) lifts the hold. Nothing is inferred, re-sent or started, and an outcome that was unknown stays unknown. A hold that kept the slot frees it.

### Disk pressure

Nothing is taken in while any store cannot be written: the host's own, or the launcher's or executor's as each last reported. An intake is refused with `storage_unavailable` (`server_busy` on `/v1/`) and records nothing. A task already taken in waits at its commitment, dispatching nothing, until every store can be written again. The host probes its own store at most every 5 s, so it notices when the store becomes writable again. `status` shows the condition as `<name> store: cannot be written since … (…); nothing is taken in or dispatched`.

### What survives a restart

| Restarted | What is kept | What happens |
|---|---|---|
| Host service | Everything in `authority.sqlite3` (SQLite, WAL, `synchronous=FULL`): the engagement and its credential, the sessions, the selection and its revision, requests, decisions, tasks, holds and the timeline. A task id is never run twice | A new epoch, with unapplied decisions superseded as above. A task taken in whose dispatch never opened closes `not_started` (`host_restarted`). A task that was running is followed by its dispatch id from the launcher's record. Where nothing establishes its outcome, it reads `communication_error` / `outcome_unknown`, with a hold |
| Launcher | Its record, `launcher.sqlite3`. A prompt and its tokens were never stored, only their digests | A Claude Code process ends with its launcher, by the parent-death signal ([What each place needs](#what-each-place-needs)). At start the launcher kills every dispatch cgroup its previous incarnation left, with anything still in it, and closes those dispatches by evidence. An extension still preparing becomes `not_propagated` (`launcher_restarted`) |
| Executor | Its record, `executor.sqlite3` | A stop ends every dispatch's tools first |
| Relay | `relay.sqlite3`, bound to thread C: connection incarnations; the attestation ledger, whose ids are never pruned; the TUI's process facts; the server requests the relay held, and each answer it sent by its kind (never typed input). No command text, brief or output is stored | The relay restarts Codex's app-server if it exits, then its TUI; each reconnection is a new incarnation. What its previous run left pending ends `relay_restarted`. An answer recorded but not known to be sent is settled from the thread where it can be, otherwise `application_unknown` |

## Retention

The host keeps the 100 most recent finished tasks whole, by the time they settled (`ORBITAL_HOST_RETAINED_TASKS`). Each time a task settles or its termination is confirmed, the older ones are pruned to tombstones in the same transaction, and the timeline records each pass as `tasks_pruned`, with ids and counts only.

- **A pruned task** keeps its status, its outcome class, its error, its digests and its ids, so it never runs twice. It loses its response text, and its record says `response_pruned: true`. A task whose termination is still pending waits for a later pass.
- **On `/v2/`**, the record is still served, without its response. A resubmission with the same payload answers that record.
- **On `/v1/`**, a task is kept whole or not at all, as in R1:
  - reading a pruned task answers `404 unknown_task`;
  - resubmitting its id answers `409 task_id_conflict`.
- **Never pruned:** the tombstones themselves, decision ids, command ids and attestation ids.

## Limits and verification status

- **Temporary tests only.** R1a is verified only by temporary tests, which are not part of the repository (the harness of the plan's §11.2), run on one machine with Linux 7.0.14 under Python 3.14, 3.11 and 3.12. They use stand-ins for Claude Code and for Codex's app-server, together with that kernel's real Landlock, cgroups and users. The plan's §11.8 records what ran.
- **No live run.** No run with real Claude Code or Codex has been made. Phase F (at most 11 runs), Stage R (at most 8) and Phase 10's live tests need your live-test grant (P1, gate G2), which has not been given. The provider contract is therefore unverified.
- **Open gates and steps.** The launch gates LG-1 … LG-10 and the release gates RG-1 … RG-3 are open, and your acceptance steps S-0 … S-7, with the provisioning steps S-LG2, S-LG4 and S-LW, have not been run.
- **Claude Code version.** The plan pins Claude Code 2.1.336 in the launch sandbox, with updates disabled. The launcher refuses a version without a qualification record (D32), and none exists, so every real brief is refused with `release_gate_unqualified` until Phase F writes one and you install it.
- **Print mode only.** Only print mode is implemented. The terminal mode is R3's.
- **Profiles you must provide.** The guarantees that need the protected profiles stay open until you show them:
  - the worker profile (OD-17, S-LW);
  - the relay's protection (R-8, S-0b). Without that profile, a Codex command with `sudo` can read, alter, replace or restart the relay, and a process of the relay's own user can obtain an attach code too (R3's K10).
- **Not yet measured.** No run has measured these, and no planned run names them:
  - which `SHELL` and `CLAUDE_CODE_SHELL_PREFIX` the pinned CLI applies, the managed `env`'s or the launch's, and whether it accepts ORBITAL's programs as its shell; F-1's record of the programs Claude Code tries to execute may show it ([Managed settings](#managed-settings));
  - whether the launcher can link the pinned binary where `fs.protected_hardlinks` is `1`, the usual default. The kernel's documented rule lets a user link only a file it owns or may read and write, so a root-owned binary would be refused there; the link was exercised only where the setting is `0` ([What each place needs](#what-each-place-needs)).
- **No confidentiality.** Plain HTTP means content on the host's network path can be read ([bridges.md](bridges.md#security-model)).
