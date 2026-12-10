# `orbital_core.bridges` reference

`orbital_core.bridges` carries a coordinating agent's tasks to Claude Code, and their results back, using only the network. Requirement R1 delivered it as a bridge between two Docker Sandboxes, a ChatGPT agent's and Claude Code's. Requirement R1a keeps R1's client, its wire protocol and its statuses, and puts every task under one **engagement**: a task goes through the host service (`orbital-host`) to the one Claude Code session the engagement has selected, and only your signed decision changes that session. This document is the package's reference: statuses and error codes, R1's interface `/v1/` and R1a's `/v2/`, the command line and the Python API. [sessions.md](sessions.md) covers the engagement itself, the four places it runs in, how to set them up and your commands.

The requirements are [specs/R1.md](../specs/R1.md) and [specs/R1a.md](../specs/R1a.md). The implementation plans, with their acceptance procedures, are [plans/R1.md](../plans/R1.md) and [plans/R1a.md](../plans/R1a.md). R1's documents call the package `orbital.bridges`: that was its name until 2026-11-28, when it moved from `src/` to `orbital_core/`, the project layout of `CONSTRICTION.md`.

**What changed from R1.**

- `orbital-bridge serve` no longer runs Claude Code. It is now the worker sandbox's **executor**: it runs the commands Claude Code's tools issue, as a separate tool user. Claude Code itself is started only by the launcher (`orbital-launcher`), in the launch sandbox only you control.
- R1's `submit`, `wait` and `ping` talk to the host service's `/v1/` routes, which take a task only on a *compatibility* engagement.
- Codex uses the new commands `delegate`, `task`, `selection` and `propose`, on `/v2/`.

## Contents

1. [Architecture](#architecture)
2. [Task status semantics](#task-status-semantics)
3. [Error codes](#error-codes)
4. [Wire protocol v1](#wire-protocol-v1)
5. [Interface v2](#interface-v2)
6. [Security model](#security-model)
7. [Restarts and retention](#restarts-and-retention)
8. [Configuration](#configuration)
9. [Command line](#command-line)
10. [Python API](#python-api)
11. [Deployment](#deployment)
12. [Usage notes for the Codex side](#usage-notes-for-the-codex-side)
13. [Troubleshooting](#troubleshooting)

## Architecture

```
Codex sandbox
  Codex on thread C ── orbital-bridge delegate / task / selection / propose ── SessionClient
  (a v1 client)     ── orbital-bridge submit / wait / ping ── BridgeClient (compatibility only)
  orbital-codex serve: the relay (Codex's app-server on thread C, attestations), :8768 /r1/
         │  HTTP/1.1 + JSON, HMAC-SHA256 under the engagement's coordinator credential
         ▼
Host, outside the sandboxes
  orbital-host serve: agent gateway 127.0.0.1:8765 (/v1/, /v2/), operator socket (orbital-control)
    ├─ authority.sqlite3: the engagement, the selection, your decisions, every task's record
    └─ its links, one key each: launcher :8780 /l1/ · executor :8775 /x1/ · relay :8768 /r1/
         │                                       │
         ▼                                       ▼
Launch sandbox (yours only)                 Worker sandbox
  orbital-launcher: starts Claude Code        orbital-bridge serve: the executor (/x1/) and the
  as claude-run, confined; Claude Code's      exec service :8776 (/e1/), which runs those
  shell is the exec client  ───────────────▶  commands as the tool user orbital-tool
```

- The client generates each task id (a UUID version 4) before any network I/O, and every result carries it, including a failure to reach the host. `delegate` prints it first.
- A task runs in the engagement's selected Claude Code session, continuing its conversation. `delegate` names the session and revision it expects; if the selection has moved on, the task is refused (`stale_selection`) and runs nowhere.
- Submitting returns at once (`202`). The client then polls the task's record, so a dropped connection loses nothing.
- One task runs at a time. A submission while the host is not idle is `rejected`: `server_busy` with the reason `working`, `draining`, `activating` or `transition_pending`; `no_selection` while no session is selected; `selection_held` while a hold is open.
- The bridge never interprets the prompt and never judges the response. Claude Code does the work.

## Task status semantics

| Status | Outcome settled? | Exact claim |
|---|---|---|
| `running` | no | At the host's last report the task was not settled. It may have finished since. |
| `succeeded` | yes | The Claude Code process exited with status 0 **and** reported success for the task's session. `response` is its final result text, unchanged. |
| `failed` | yes | The process ended without reporting success, could not start, or was refused after the task was accepted. It is no longer running. Partial work may exist. |
| `timed_out` | yes | The process was still running at its deadline. It was terminated **and its exit confirmed**. |
| `rejected` | yes | The task was refused before it ran, by a verified answer or by the client's local checks. |
| `communication_error` | **unknown** | No authoritative answer was obtained, or the host itself cannot establish the outcome. The task may never have started, may be running, or may have finished. |

**`succeeded` is not verification of the objective.** It reports what Claude Code said about its own run. For example, when a tool call is denied for lack of permission, Claude Code still reports success and explains in its response that it could not do the task. Read the response to judge the outcome.

**Execution timeout versus wait budget.**

- The *execution timeout* (`--execution-timeout`, `execution_timeout_seconds`) is sent with the task, from 1 to 14,400 s. The task's deadline is enforced on the launch side and on the worker side, and only a confirmed exit after it is `timed_out`. You can extend a running task's deadline with a signed decision (`orbital-control deadline extend`).
- The *wait budget* (`--max-wait`, `max_wait_seconds`) is how long one client call waits; it is never sent. When the budget runs out, the client returns the last snapshot: status `running`, error code `wait_deadline_reached`.
- If the most recent exchange failed when the budget ran out, the client returns that `communication_error` instead. Its message says when `running` was last confirmed.
- Stopping waiting never cancels the task.
- For `submit` and `delegate`, the default wait budget is the execution timeout plus 60 s; `task` reads once by default. A wait budget of `0` means a single read.

**Success rule.** The launcher counts a run as success only if all of these hold:

- Claude Code exited with status 0;
- its final result is a JSON object with `is_error: false`, `subtype: "success"` and a string `result`;
- it reports the task's own session (otherwise `session_mismatch`);
- `terminal_reason` is `"completed"`, whenever that field is present.

Anything else is a failure. In particular, Claude Code reports an API error with `subtype: "success"` together with `is_error: true`, so `subtype` alone is never trusted. Only `result` is relayed.

**The v2 record.** `GET /v2/tasks/<id>`, which `delegate` and `task` print, keeps R1's `task_id`, `status`, `response` and `error`, and adds:

- where it ran: `engagement_id`, `claude_session_id`, `selection_revision`, and `origin` (`delegate`, `v1_submit`, or `transition` for the first task of a change you approved);
- what it carried: `prompt_sha256` and `payload_sha256` (an identical resubmission must match the payload);
- the authority it was admitted under: `authorization_epoch`, `credential_generation`, `thread_hint`, `attestation_id`, `transition_id`;
- its dispatch: `dispatch_id`, `earlier_dispatch_ids` and `dispatch_state` (`accepted`, `deferred`, `committed`, `opened`, `launched`, `running`, `settled`, `closed`);
- its deadline: `execution_timeout_seconds`, `deadline_at`, `deadline_extensions`;
- how its outcome was established: `outcome_class` (`succeeded`, `confirmed_failure`, `timed_out`, `confirmed_exit`, `unknown`), `delivery` (`not_released`, `admitted`, `provider_error`, `unknown`), `session_verified`, `termination`, `leftover_pids`, and `enforcement` (each endpoint's deadline points);
- `response_pruned`, `accepted_at` and `settled_at`.

## Error codes

Every code belongs to exactly one status. R1's codes are the only ones a `/v1/` route ever carries.

**R1's codes**, on both interfaces:

| Code | Status | Meaning |
|---|---|---|
| `unauthorized` | `rejected` | A **verified** 401: authentication failed. The message gives the reason (for example `timestamp_out_of_window`). |
| `invalid_request` | `rejected` | Malformed or invalid request, unknown route (404) or wrong method (405) |
| `payload_too_large` | `rejected` | Request body over the limit (the host's 413, or the client's pre-check; the request was not sent) |
| `server_busy` | `rejected` | Another task is running, or the engagement is not idle; the message says why |
| `task_id_conflict` | `rejected` | The task id was already used, for a different payload, or by a task whose record has expired |
| `connection_failed` | `communication_error` | Could not connect (refused, DNS failure, unreachable) |
| `connection_interrupted` | `communication_error` | The connection dropped mid-exchange |
| `request_timeout` | `communication_error` | No HTTP response within the per-request timeout |
| `gateway_error` | `communication_error` | Unverified 502, 503 or 504 from an intermediary |
| `network_policy_blocked` | `communication_error` | Unverified 403: the sandbox proxy appears to block the request |
| `unverified_auth_rejection` | `communication_error` | A 401 whose signature does not verify. The usual causes are a different key on each side, or no open engagement. |
| `response_unverified` | `communication_error` | Any other response without a valid signature |
| `invalid_response` | `communication_error` | A verified response that is malformed or inconsistent |
| `unknown_task` | `communication_error` | The host has no record of the task, or no longer keeps a v1 task's result |
| `server_error` | `communication_error` | An unexpected error; on `/v1/`, also a task whose outcome is unknown |
| `claude_error` | `failed` | Claude Code reported an error. The message has `terminal_reason`, `api_error_status`, `subtype` and an excerpt. |
| `executor_failed` | `failed` | Claude Code exited abnormally without a valid success result; on `/v1/`, also a task that could not start |
| `executor_unavailable` | `failed` | Claude Code could not be started |
| `invalid_executor_output` | `failed` | Claude Code's output could not be interpreted |
| `execution_cancelled` | `failed` | Stopped because it was shut down; the process has exited |
| `internal_error` | `failed` | An unexpected bridge error; any running process was terminated first |
| `execution_timeout` | `timed_out` | The deadline was reached; the process tree was terminated and the process has exited |
| `wait_deadline_reached` | `running` | The client stopped waiting; the task was not confirmed finished |

**R1a's codes**, on `/v2/` only. A `/v1/` route shows the R1 code in the last column instead, with the v2 code named in its message where it adds something.

| Codes | Status | When | On `/v1/` |
|---|---|---|---|
| `no_engagement`, `engagement_exists`, `engagement_mismatch` | `rejected` | No engagement is open, one is already open, or the request names another one | `invalid_request` |
| `codex_thread_mismatch`, `attestation_missing` | `rejected` | The request does not come from the bound thread C: its thread hint names another thread, or the relay holds no attestation that thread C's model emitted this exact command | `invalid_request` |
| `no_selection` | `rejected` | No session is selected yet | `server_busy` |
| `stale_selection` | `rejected` | The task or request names a session and revision that are no longer current | `invalid_request` |
| `selection_held`, `transition_pending` | `rejected` | A hold is open, or a change is under way | `server_busy` |
| `authority_revoked` | `rejected` | The coordinator credential was rotated, or the engagement closed, after the request was signed or the task taken in | `invalid_request` |
| `input_reserved_prefix` | `rejected` | The prompt's first line starts with `/`, which Claude Code would read as a command | `invalid_request` |
| `request_pending`, `request_not_pending`, `request_id_conflict`, `request_not_found` | `rejected` | Codex's requests: another is pending, this one is final, its id was used for something else, or it is unknown | `invalid_request` |
| `session_not_found`, `transition_not_found`, `hold_not_found` | `rejected` | The id names nothing the host knows | `invalid_request` |
| `decision_unsupported`, `decision_invalid`, `decision_mismatch`, `decision_signature_invalid`, `decision_expired`, `stale_decision`, `epoch_superseded` | `rejected` | Your decision documents: an unknown action, a malformed document, one that does not match what it answers, a bad signature, an expired approval, a state that has moved on, or a document from before the host's last start | `invalid_request` |
| `cutoff_passed`, `deadline_passed`, `extension_pending` | `rejected` | An approved change's cutoff or a task's deadline has passed, or an extension is still being applied | `invalid_request` |
| `storage_unavailable` | `rejected` | The host's record cannot be written, so nothing new is taken | `server_busy` |
| `executor_unreachable`, `launcher_unreachable`, `relay_unreachable` | `rejected` | A link the task needs is down | `server_busy` |
| `release_gate_unqualified`, `time_bound_unavailable` | `rejected` | The launcher holds no qualification record for the Claude Code mode, or has no bound on the host's clock yet | `server_busy` |
| `credential_not_subscription` | `rejected` | A credential that outranks your claude.ai login is configured for Claude Code (your override: `ORBITAL_ALLOW_OTHER_CREDENTIAL`, in the launch sandbox) | `invalid_request` |
| `dispatch_consumed` | `rejected` | A dispatch was already used: it starts at most one process | `invalid_request` |
| `capability_missing` | `rejected` | The server has no `/v2/` interface (an R1 server); nothing was sent | `invalid_request` |
| `outcome_unknown` | `communication_error` | The host itself cannot establish the task's outcome; a hold is opened | `server_error` |
| `not_started` | `failed` | The task's dispatch was never opened (a link went down first, or the host restarted), so nothing started | `executor_failed` |
| `session_unavailable`, `session_mismatch`, `history_mismatch`, `session_change_unauthorized` | `failed` | The session cannot be resumed (a process still holds it, or its transcript cannot be read), the run reported another session, the session's history is not the one recorded, or the session changed without your decision | `executor_failed` |
| `context_changed`, `context_shadowed`, `context_changed_after_release`, `config_changed` | `failed` | What the session would load (instructions, settings, skills and the like) differs from what the decision signed, or Claude Code's configuration changed | `executor_failed` |
| `execution_interrupted` | `failed` | The launcher stopped while the task ran | `internal_error` |
| `time_bound_lost` | `failed` | The launch side lost its bound on the host's clock while the task ran, and froze it | `executor_failed` |

[sessions.md](sessions.md) explains holds, transitions and decisions.

## Wire protocol v1

The host's agent gateway serves R1's protocol unchanged, under the open engagement's coordinator credential as R1's key. It takes a task only on a compatibility engagement (`orbital-control engagement create --compatibility`).

| Method and path | Purpose | Success | Errors |
|---|---|---|---|
| `POST /v1/tasks` | Submit a task | `202` new; `200` identical resubmission | 400, 401, 409, 411, 413 |
| `GET /v1/tasks/<task_id>` | Current record of a task | `200` | 400, 401, 404, 500 |
| `GET /v1/health` | Authenticated round trip | `200` | 401 |

**Bodies** are UTF-8, compact JSON objects:

| Message | Shape |
|---|---|
| Submit request | `{"task_id": "<uuid4>", "prompt": "<text>", "execution_timeout_seconds": 1800}` |
| Task record | `{"task_id": ..., "status": ..., "response": ... or null, "error": {"code": ..., "message": ...} or null}` (the same shape the CLI prints) |
| Error | `{"error": {"code": ..., "message": ...}, "task_id": ... or null}` |
| Health | `{"service": "orbital-bridge", "protocol_version": "1"}` |

Decoding is strict on both sides. A message is rejected if it is not a JSON object, has duplicate keys, contains `NaN` or infinities, has unknown or missing keys, or has a value of the wrong type.

**Headers.**

| Header | Value |
|---|---|
| `X-Orbital-Protocol` | `1` |
| `X-Orbital-Timestamp` | Unix seconds |
| `X-Orbital-Nonce` | 32 lowercase hex characters |
| `X-Orbital-Signature` | 64 lowercase hex characters |

`401` responses also carry `WWW-Authenticate: ORBITAL-HMAC-SHA256`. Every response carries `Connection: close` and `Cache-Control: no-store`. Chunked request bodies are not supported.

**Signatures** are `hex(HMAC-SHA256(key, canonical))`, where the canonical string joins these lines with `\n`:

```
request:  ORBITAL-HMAC-SHA256, 1, request,  METHOD, TARGET, TIMESTAMP, NONCE, sha256hex(body)
response: ORBITAL-HMAC-SHA256, 1, response, METHOD, TARGET, request NONCE, STATUS, sha256hex(body)
```

- `TARGET` is the origin-form path. The gateway normalises the absolute-form targets that proxies send.
- The gateway signs every response whose request carries a well-formed nonce, including 401, 411 and 413, once an engagement is open.

**Differences from R1**, all deliberate:

- Until an engagement is open the gateway has no key: it answers `401` with the reason `no_credential`, unsigned, which R1's client reports as `unverified_auth_rejection`.
- A compatibility engagement takes a task only once a session is selected (`409 server_busy` before). On a thread-bound engagement every v1 submission is refused (`400 invalid_request`).
- A malformed query string is `400` before routing (R1: `404`).
- A prompt whose first line starts with `/` is `400 invalid_request`.
- A task closed before it could start reads as R1's `failed` / `executor_failed`, naming the v2 code in its message. A task whose outcome is unknown has no R1 record: its read answers a verified `500 server_error`.
- Records outlive a restart of the host (R1 kept them in memory): a known task id is answered from its record and never runs again. An unknown id keeps R1's restart wording, naming the host's start time.
- The host keeps a v1 task's record whole or not at all: once its result is pruned, a read answers `404 unknown_task` and a resubmission of its id `409 task_id_conflict` (see [Restarts and retention](#restarts-and-retention)).

**Limits**:

| Limit | Value |
|---|---|
| Request body | 1 MiB |
| `execution_timeout_seconds` | 1 to 14,400 |
| Finished tasks kept whole | 100 (`ORBITAL_HOST_RETAINED_TASKS`) |

## Interface v2

The same gateway, the same signature scheme and the same coordinator credential serve R1a's continuity-aware routes. A client asks for `GET /v2/capabilities` before its first submission; an R1 server answers `/v2/` with a verified `404`, which the client reports as `capability_missing`, sending no task.

| Method and path | Purpose | Success |
|---|---|---|
| `GET /v2/capabilities` | `{"service": "orbital-bridge", "api": 2, "capabilities": ["tasks.v1", "sessions.v1", "attestation.v1"], "host_instance_id": ..., "started_at": ...}` | `200` |
| `GET /v2/selection` | The engagement, the selected session and its revision, the working state, a pending request, open holds, the current and last transition, the links and the deadline enforcement | `200` |
| `GET /v2/sessions` | The engagement's sessions | `200` |
| `GET /v2/transitions?after=N&limit=M` | Committed changes of the selection, oldest first (`limit` 1 to 500, default 100) | `200` |
| `POST /v2/tasks` | Submit a task to the selected session | `202` new; `200` identical resubmission |
| `GET /v2/tasks/<task_id>` | The task's v2 record | `200` |
| `POST /v2/session-requests` | Ask you for a new session or a switch | `202` new; `200` identical resubmission |
| `GET /v2/session-requests/<request_id>` | A request's state | `200` |
| `POST /v2/session-requests/<request_id>/withdraw` | Withdraw a request | `200` |

- **A task submission** has R1's three fields, plus optional `engagement_id`, `thread_hint`, `expected_session_id` and `expected_selection_revision` (the last two together), and, on a thread-bound engagement, `attested`: the command thread C's model emitted, which the host compares with the relay's attestation. Unknown keys are ignored. On a thread-bound engagement a task must name its session and revision.
- **Errors** have R1's shape and add `reason` where a state refines the code, such as `server_busy` / `draining`.
- **Decisions are never made here.** Codex proposes, reads and withdraws its requests on these routes. You decide them through the host's operator socket (`orbital-control`; [sessions.md](sessions.md)).

## Security model

**Request checks.** The gateway checks each request in R1's order, and answers the first failure with a `401` carrying a coarse, non-secret reason:

1. An engagement is open, so there is a key (`no_credential`, unsigned).
2. All credential headers are present and well-formed (`missing_credentials`, `malformed_credentials`).
3. The protocol version is `1` (`unsupported_protocol`).
4. The timestamp is within ±300 s of the host's clock (`timestamp_out_of_window`).
5. The signature matches, compared in constant time (`invalid_signature`).
6. The nonce has not been seen in the last 600 s (`replayed_nonce`). Nonces are recorded only after the signature verifies.

**Trust rule on the client.** Only a response whose signature verifies under the client's own key is authoritative. The signature covers the request's method, target and nonce, the status and the body.

- `succeeded`, `failed`, `timed_out` and the host's `rejected` come only from verified responses.
- Every unverified response becomes `communication_error`. Its text is quoted as unverified, and a code it claims is never used.

**Who may submit.** The coordinator credential is the engagement's: `orbital-control engagement create` makes it and `engagement rotate-credential` replaces it. On a thread-bound engagement the credential alone is not enough. A task or request is admitted only when the relay attests that thread C's model emitted that exact command. `ORBITAL_CODEX_THREAD_ID` is only a hint: it never authenticates.

**Credential isolation.**

- R1's key comes only from `ORBITAL_BRIDGE_KEY`, and the coordinator credential only from its file (`ORBITAL_BRIDGE_CREDENTIAL_PATH`). There is no command-line option for either, and neither is ever logged.
- The executor's key comes only from `ORBITAL_EXECUTOR_KEY`, which the executor removes from its environment at once. Each dispatch's commands reach the exec service under that dispatch's own token.
- Logs and the host's timeline contain ids, sizes, states and times, never prompts, responses, credentials or signatures.

**Not protected against:**

- **Confidentiality.** Plain HTTP means content can be read on the host's network path.
- **The credential holder.** On a compatibility engagement, anyone with the coordinator credential can submit a task to the selected session.
- **Floods of unauthenticated requests.** These are limited only by socket timeouts.

How Claude Code is confined, and what the tool commands may touch, is in [sessions.md](sessions.md).

## Restarts and retention

The host keeps every record in its store, `authority.sqlite3`, so records, task ids and their single execution survive its restarts:

| After a restart of the host | Behaviour |
|---|---|
| Resubmitting a known task id | Answered from its record; it never runs again. A different payload is `task_id_conflict`. |
| Reading an unknown task id | `communication_error` / `unknown_task`. The message gives the host's start time. |
| A task that was running | Its outcome is established from the launcher's and the executor's records. Where nothing establishes it, the task reads `communication_error` / `outcome_unknown`, and a hold waits for your resolution. |

Each host start begins a new authorization epoch, and a decision signed before it is refused (`epoch_superseded`). [sessions.md](sessions.md) describes recovery.

**Retention.** The host keeps the most recent 100 finished tasks whole (`ORBITAL_HOST_RETAINED_TASKS`). An older one keeps its status, error, digests and ids, so it never runs twice, but loses its response text, and its record says `response_pruned: true`.

- On `/v2/`, the record is still served, without its response. A resubmission with the same payload answers that record.
- On `/v1/`, the task is gone, as in R1: a read answers `404 unknown_task`, and a resubmission of its id `409 task_id_conflict`.

## Configuration

Command-line options override environment variables, which override the defaults. Keys and credentials are read only from the environment or their files.

**Codex side** (`delegate`, `task`, `selection`, `propose`; R1's `submit`, `wait`, `ping`; `ClientConfig`):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_BRIDGE_URL` | `http://host.docker.internal:8765` | The host's agent gateway, `http://host[:port]`, with no path |
| `ORBITAL_BRIDGE_CREDENTIAL_PATH` | `~/.config/orbital/coordinator.credential` | The coordinator credential's file, as `orbital-control engagement create --credential-out` wrote it (`delegate`, `task`, `selection`, `propose`) |
| `ORBITAL_CODEX_THREAD_ID` | unset | The thread hint sent with each v2 request: thread C's id, a canonical UUID. It never authenticates. |
| `ORBITAL_BRIDGE_KEY` | required by `submit`, `wait`, `ping` | R1's key: on R1a, the compatibility engagement's coordinator credential |
| `ORBITAL_BRIDGE_EXECUTION_TIMEOUT` | `1800` | Execution timeout sent with each task |
| `ORBITAL_BRIDGE_MAX_WAIT` | execution timeout + 60 | Wait budget (never sent) |
| `ORBITAL_BRIDGE_POLL_INTERVAL` | `2` | Seconds between polls |
| `ORBITAL_BRIDGE_REQUEST_TIMEOUT` | `30` | Timeout of each HTTP request |
| `ORBITAL_BRIDGE_MAX_RETRIES` | `5` | Consecutive transient failures retried, with backoff of 1, 2, 4, 8, 16 s (capped at 30 s) and never past the wait budget |
| `ORBITAL_BRIDGE_MAX_REQUEST_BYTES` | `1048576` | Local pre-check; keep it at the host's 1 MiB |

By default the client honours `HTTP_PROXY` and `NO_PROXY`, which a sandbox needs. `--no-proxy` connects directly. Redirects are never followed.

**Worker side** (`orbital-bridge serve`, the executor; `ServerConfig`):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_EXECUTOR_KEY` | required | The executor key, the same as the host's `executor.key`. Enter it in the shell that starts the executor (`read -rs ORBITAL_EXECUTOR_KEY; export ORBITAL_EXECUTOR_KEY`); the executor removes it from its environment at once. |
| `ORBITAL_EXECUTOR_BIND`, `ORBITAL_EXECUTOR_PORT` | `eth0`'s address, `8775` | The `/x1/` listener for the host's executor link; publish it as `127.0.0.1:8775:8775` |
| `ORBITAL_EXEC_BIND`, `ORBITAL_EXEC_PORT` | `eth0`'s address, `8776` | The exec service, `/e1/`, which the launcher's exec client reaches |
| `ORBITAL_EXECUTOR_STATE_DIR` | `~/.local/state/orbital/executor` | The executor's record, lock and owner file |
| `ORBITAL_EXEC_USER`, `ORBITAL_TOOL_USER` | `orbital-exec`, `orbital-tool` | The protected worker's two users: tool commands run as the tool user |
| `ORBITAL_EXECUTOR_CGROUP` | unset | The cgroup delegated to the executor, under which it creates each dispatch's cgroup. Without it, it follows a dispatch's processes by session only, an unsupported profile. |
| `ORBITAL_BRIDGE_WORKDIR` | current directory | The project root on the worker side: a command runs there when the directory the exec client names cannot be entered here |
| `ORBITAL_LEFTOVER_GRACE_SECONDS` | `10` | How long processes a task left behind may run before they are ended |
| `ORBITAL_FREEZE_MARGIN_SECONDS`, `ORBITAL_CLOCK_DRIFT_PPM` | `1`, `100` | The freeze margin and the drift allowance of the bound on the host's clock |

`ORBITAL_TOOL_PATH` and `ORBITAL_TOOL_HOME` are honoured only under `serve --test-profile`, the temporary test harness's profile, and refused otherwise. The other programs' variables are in [sessions.md](sessions.md).

## Command line

`orbital-bridge` (the same as `python -m orbital_core.bridges`) prints results as JSON on stdout, and logs to stderr. `delegate` and `propose` print NDJSON, one object per line, the task or request id first.

| Command | Side | Purpose | Options |
|---|---|---|---|
| `delegate` | Codex | Give the selected session a task; print the task id, then the host's record, then the record as it settles | `PROMPT` or `-` (standard input) with `--heredoc`; `--task-id ID`, `--session S`, `--revision N`; `--execution-timeout`; `--max-wait` (`0` returns after submitting); `--print-delimiter`; `--url`; `--no-proxy` |
| `task` | Codex | Read a task's record, waiting up to `--max-wait` (default `0`: one read) | `TASK_ID`, `--max-wait`, `--url`, `--no-proxy` |
| `selection` | Codex | Print the selection as one JSON object | `--transitions`, `--sessions`, `--url`, `--no-proxy` |
| `propose create` / `propose switch SESSION_ID` | Codex | Ask you for a new session, or a switch to a known one, each with its first brief | `BRIEF` or `-` with `--heredoc`; `--purpose P` (required); `--request-id ID`; `--session S`, `--revision N`; `--execution-timeout`; `--wait`; `--url`; `--no-proxy` |
| `propose status ID` / `propose withdraw ID` | Codex | Read a request (`--wait` follows it until it is final), or withdraw it until the host records its authority to end the current session. A pending request expires 900 s after it was made; an approved one ends at its signed cutoff at the latest. | `--url`, `--no-proxy` |
| `submit` | v1 client | R1's command: submit a prompt and wait within the budget | `PROMPT`, `-` (stdin) or `--prompt-file PATH`; `--execution-timeout`; `--max-wait` (`0` returns after submitting); `--url`; `--no-proxy` |
| `wait` | v1 client | R1's command: retrieve a task, waiting up to `--max-wait` (`0` = one poll) | `TASK_ID`, `--max-wait`, `--url`, `--no-proxy` |
| `ping` | v1 client | Signed round trip without running Claude; prints `{"ok": ..., "error": ...}` | `--url`, `--no-proxy` |
| `serve` | worker | Run the executor and its exec service until stopped (Ctrl-C, `SIGTERM`, or `SIGHUP` when its terminal closes; every dispatch's tools are ended first) | `--check` (report what the executor can see of the worker profile, and exit 0 when it holds); `--test-profile` (the temporary harness only); `--log-level` |

Options are never abbreviated: a command thread C's model emits is acted on exactly as it was attested.

The exit code reports the last printed status:

| Exit code | Meaning |
|---|---|
| 0 | `succeeded`, ping ok, or serve stopped |
| 1 | `failed` |
| 2 | usage or configuration error; no request was sent |
| 3 | `timed_out` |
| 4 | `communication_error` |
| 5 | `rejected` |
| 6 | `running` |

Exit code 2 holds even after `delegate` has printed its task id: when the credential is missing or the brief is unreadable or empty, it prints a `rejected` line and sends nothing.

`propose` reports the last printed state of the request instead:

| Exit code | `propose` state |
|---|---|
| 0 | `applied`; a withdraw that left the request withdrawn |
| 1 | `failed` |
| 2 | usage or configuration error; no request was sent |
| 4 | `unknown`, or a communication error: the outcome is unknown |
| 5 | `denied`, `expired`, `stale`, `withdrawn`, `cancelled` or `cutoff_passed` |
| 6 | `pending` or `approved`: not final yet |

## Python API

```python
from orbital_core.bridges import BridgeClient, ClientConfig, SessionClient, TaskOutcome, TaskStatus

client = SessionClient(ClientConfig.from_session_env())   # the coordinator credential's file
client.capabilities()                                     # None, or an ErrorDetail
client.delegate(submission)                               # a TaskOutcome: a record, or an error
client.task(task_id, max_wait_seconds=0.0)                # 0 = one read
client.selection(); client.sessions(); client.transitions(after=0, limit=100)
client.propose(submission); client.request(request_id); client.withdraw(request_id, body)

v1 = BridgeClient(ClientConfig.from_env())                # R1's key, ORBITAL_BRIDGE_KEY
v1.submit(prompt, *, execution_timeout_seconds=None)      # running, or a failure
v1.wait(task_id, *, max_wait_seconds=None)                # 0 = one poll
v1.run(prompt, *, execution_timeout_seconds=None, max_wait_seconds=None)
v1.ping()                                                 # None, or an ErrorDetail
```

- `delegate` takes a `/v2/tasks` body (see [Interface v2](#interface-v2)). A `TaskOutcome` holds either the host's `record` (a `TaskRecord`) or an `error` that never came from a record; `outcome.status` and `outcome.settled` read either, and `outcome.to_dict()` is the line the CLI prints.
- `None` selects the configured value. For `max_wait_seconds` that is `ClientConfig.max_wait_seconds` if it is set, and otherwise the execution timeout plus 60 s.
- These methods never raise for task, request or communication outcomes. They raise `ValueError` only for invalid arguments, for example a blank prompt, an execution timeout below 1 s, a malformed task id or a negative wait.

`BridgeServer(ServerConfig.from_env())` is the executor that `orbital-bridge serve` runs; it is not a task server any more.

## Deployment

`orbital_core` never creates, configures or inspects Docker Sandboxes. R1a runs in four places, the host and three sandboxes; [sessions.md](sessions.md) gives every step, which you run. For the bridge itself:

- **Codex sandbox.** Point the client at the host's gateway: `ORBITAL_BRIDGE_URL=http://host.docker.internal:8765`, allowed in the sandbox's network policy as `localhost:8765`. Put the coordinator credential where `ORBITAL_BRIDGE_CREDENTIAL_PATH` names it, and set `ORBITAL_CODEX_THREAD_ID` to thread C's id.
- **Worker sandbox.** Start `orbital-bridge serve` from a plain shell, with the executor key entered in that shell, after `orbital-bridge serve --check` reports the worker profile holds. Publish its ports `8775` (the host's link) and `8776` (the exec service) on the host's loopback.
- **R1's client** works unchanged against a compatibility engagement: `ORBITAL_BRIDGE_KEY` is that engagement's coordinator credential, and `orbital-bridge ping` checks the round trip.
- **R1's own deployment**, two sandboxes with Claude Code run by `orbital-bridge serve`, is valid only for R1's unchanged code at commit `1ce58b8`, which your re-test of [plans/R1-fix.md](../plans/R1-fix.md) uses. Its steps are in this document as it stands at that commit (`git show 1ce58b8:docs/bridges.md`, section "Deployment across two Docker Sandboxes"), and its acceptance steps D-1 … D-9 are in [plans/R1.md](../plans/R1.md), section 16.

## Usage notes for the Codex side

These notes can be pasted into the instructions of an agent that drives the bridge:

```
Give Claude Code a task in the selected session:
  orbital-bridge delegate --print-delimiter       # a fresh delimiter, task id and selection
  orbital-bridge delegate --task-id T --session S --revision N --max-wait 0 - --heredoc <<'D'
  <the brief>
  D
  (use the task id, session and revision it printed; D is the delimiter it printed)
The command prints NDJSON: the task id first, then the record; read "status".
- succeeded: Claude Code reported that it finished. "response" is its final message.
  Read it to judge whether the task was really accomplished; the bridge does not check.
- failed / timed_out / rejected: read error.code and error.message.
  rejected / stale_selection: the selection moved on; read it again before retrying.
- communication_error: the outcome is unknown. The task may still be running.
- running: not finished yet. Continue with:  orbital-bridge task T --max-wait 600
Read the selection:  orbital-bridge selection
Ask the operator for a new session (create) or a switch to a known one (switch SESSION_ID):
  orbital-bridge propose --print-delimiter        # a fresh delimiter, request id and selection
  orbital-bridge propose create --purpose P --request-id R --session S --revision N - --heredoc <<'D'
  <the brief: the first task of the new session>
  D
  (--revision 0 without --session while no session is selected)
  orbital-bridge propose status R --wait          # follow it until it is final
Only the operator's signed decision changes the session; a request may be denied, and a
pending one expires after 15 minutes.
```

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `network_policy_blocked` (exit 4) | The sandbox proxy blocks the gateway's address. Allow `localhost:8765` (or your host and port) in the network policy, and approve any pending approval. |
| `gateway_error` (exit 4) | The proxy could not reach the host's gateway: `orbital-host serve` is not running. |
| `unverified_auth_rejection` (exit 4) | No engagement is open (the gateway has no key yet), or the client's key or credential is not the engagement's current one. |
| `rejected` / `unauthorized` with `timestamp_out_of_window` | The two clocks differ by more than 300 s. |
| `rejected` / `capability_missing` | The URL reaches an R1 server, not the host service. |
| `rejected` / `attestation_missing` or `codex_thread_mismatch` | The command did not come from thread C's model through the relay, or `ORBITAL_CODEX_THREAD_ID` names another thread. |
| `rejected` / `stale_selection` | The selection changed since the command was written. Read it (`orbital-bridge selection`) and write the command again. |
| `rejected` / `server_busy` | A task is running, or a change is under way; the `reason` says which. Wait for it to settle. |
| `rejected` / `no_selection` or `selection_held` | No session is selected, or a hold is open: the operator must act (`orbital-control status`). |
| `communication_error` / `unknown_task` | The task id is not the host's, or, on `/v1/`, its result is no longer kept. Inspect before re-running work with side effects. |
| `communication_error` / `outcome_unknown` | The host cannot establish what happened to the task; the operator resolves the hold (`orbital-control recover list`). |
| `failed` / `claude_error` | Claude Code reported an error. The message gives `terminal_reason`, `api_error_status` and Claude's explanation, for example an unknown model. |
| `running` / `wait_deadline_reached` (exit 6) | The task has not finished. Continue with `orbital-bridge task <task_id>`. |
