# `orbital_core.bridges` reference

`orbital_core.bridges` carries a coordinating agent's tasks to Claude Code, and their results back, using only the network. Requirement R1 delivered it as a bridge between two Docker Sandboxes, a ChatGPT agent's and Claude Code's. Requirement R1a keeps R1's client, its wire protocol and its statuses, and puts every task under one **engagement**: a task goes through the host service (`orbital-host`) to the one Claude Code session the engagement has selected, and only your signed decision changes that session. Requirement R2 lets Codex follow a task while it runs: Claude Code reports through the executor's worker socket, Codex reads the reports as the task's events and answers the worker's questions with replies, and the settled record keeps the outcome apart from what the worker claimed. This document is the package's reference: statuses and error codes, R1's interface `/v1/`, the `/v2/` of R1a and R2, the worker socket, the command line and the Python API. [sessions.md](sessions.md) covers the engagement itself, the four places it runs in, how to set them up and your commands. [delegation.md](delegation.md) covers delegation with reporting: the two skills, how to set them up, the commands on each side, the limits and refusals, and what has been verified.

The requirements are [specs/R1.md](../specs/R1.md), [specs/R1a.md](../specs/R1a.md) and [specs/R2.md](../specs/R2.md). The implementation plans, with their acceptance procedures, are [plans/R1.md](../plans/R1.md), [plans/R1a.md](../plans/R1a.md) and [plans/R2.md](../plans/R2.md). R1's documents call the package `orbital.bridges`: that was its name until 2026-11-28, when it moved from `src/` to `orbital_core/`, the project layout of `CONSTRICTION.md`.

**What changed from R1.**

- `orbital-bridge serve` no longer runs Claude Code. It is now the worker sandbox's **executor**: it runs the commands Claude Code's tools issue, as a separate tool user. Claude Code itself is started only by the launcher (`orbital-launcher`), in the launch sandbox only you control.
- R1's `submit`, `wait` and `ping` talk to the host service's `/v1/` routes, which take a task only on a *compatibility* engagement.
- Codex uses the new commands `delegate`, `task`, `selection` and `propose`, on `/v2/`.

**What R2 adds.**

- The executor serves the **worker socket**, `<executor state>/worker.sock`, a Unix socket that is never published. A task's commands reach it with `orbital-report`, under the task's capability.
- The host keeps each task's **events**, numbered without gaps, and the **replies** to the worker's questions with their **receipts**. It holds room for a task's reports before it dispatches the task, and defers the task while there is none.
- Every task record carries R2's **capsule**: the executor's report, the worker's claims, any discrepancy between them and the outcome, and each skill's evidence.
- Codex uses the new commands `events`, `reply`, `receipt`, `skills` and `retries`; `delegate` gains options and keeps a retry record.
- R1's `/v1/` routes carry no R2 code ([Error codes](#error-codes)).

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
  Codex on thread C ── orbital-bridge delegate / task / events / reply / receipt / selection
                       / propose / skills ── SessionClient
  (a v1 client)     ── orbital-bridge submit / wait / ping ── BridgeClient (compatibility only)
  orbital-codex serve: the relay (Codex's app-server on thread C, attestations), :8768 /r1/
         │  HTTP/1.1 + JSON, HMAC-SHA256 under the engagement's coordinator credential
         ▼
Host, outside the sandboxes
  orbital-host serve: agent gateway 127.0.0.1:8765 (/v1/, /v2/), operator socket (orbital-control)
    ├─ authority.sqlite3: the engagement, the selection, your decisions, every task's record;
    │  from R2 also the tasks' events, replies and receipts, and the capacity ledger
    └─ its links, one key each: launcher :8780 /l1/ · executor :8775 /x1/ · relay :8768 /r1/
         │                                       │
         ▼                                       ▼
Launch sandbox (yours only)                 Worker sandbox
  orbital-launcher: starts Claude Code        orbital-bridge serve: the executor (/x1/, with its
  as claude-run, confined, with the           state and progress streams) and the exec service
  worker skill's plugin; Claude Code's        :8776 (/e1/), which runs those commands as the
  shell is the exec client  ───────────────▶  tool user orbital-tool
                                              worker socket <executor state>/worker.sock,
                                                never published ◀── orbital-report, run by
                                                a command of the task
```

- The client generates each task id (a UUID version 4) before any network I/O, and every result carries it, including a failure to reach the host. `delegate` prints it first.
- A task runs in the engagement's selected Claude Code session, continuing its conversation. `delegate` names the session and revision it expects; if the selection has moved on, the task is refused (`stale_selection`) and runs nowhere.
- Submitting returns at once (`202`). The client then polls the task's record, so a dropped connection loses nothing. From R2, `delegate` first writes a retry record, so that a task whose outcome is unknown can be sent again, checked against it ([delegation.md](delegation.md#retry-records-and-resends)).
- One task runs at a time. A submission while the host is not idle is `rejected`: `server_busy` with the reason `working`, `draining`, `activating` or `transition_pending`, or, from R2, `report_capacity` while a task waits deferred for capacity (for any of `report_capacity`, `store_physical` and `outbox_capacity`); `no_selection` while no session is selected; `selection_held` while a hold is open.
- **Reports** go from the worker to the host through the executor. A task's commands run `orbital-report` in the worker sandbox. It reaches the worker socket, and the executor stores each report in its outbox. The host reads two streams over its executor link: the state stream, which carries the control events with the dispatches' state, and the progress stream (`/x1/progress`), which carries the milestones. The worker sandbox never connects to the host.
- **Events** get the task's next `seq` when the host commits them: 1, 2, 3 … per task, without gaps. Codex reads them in that order with `orbital-bridge events`, and a read never changes the task.
- **Replies** go the other way. Codex posts a reply to the gateway, the host delivers it to the executor (`deliver_reply`), and `orbital-report` fetches it on the worker socket, writes it to Claude and acknowledges it. Each step raises the reply's receipt.
- The bridge never interprets the prompt and never judges the response. Claude Code does the work. Reports are advisory: none settles a task, changes its outcome or changes the selection.

[delegation.md](delegation.md#places-and-programs) shows what R2 adds in each place and what each link carries.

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
- The *wait budget* (`--max-wait`, `max_wait_seconds`) is how long one client call waits; it is never sent. When the budget runs out, the client returns the last snapshot: status `running`, error code `wait_deadline_reached`. On `/v2/`, a wait that ends while the task waits deferred for capacity returns the record as last read instead, with its `deferred` and no error: `task` prints it and exits 6, and `delegate` prints it with its `deferred` line and exits 0.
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

From R2, `termination` is `{"state", "at", "leftovers_ended", "sides"}`: `state` is `pending`, `verified` or `unverified`, `at` is when that was established, and `sides` stays `null` until R3. Settlement never implies termination.

**R2's capsule**, on every record, keeps the outcome apart from what the worker said:

- `execution_mode`: `headless`, the launcher's print mode, R2's only mode;
- `brief_sha256` and `brief_bytes`: the exact prompt bytes released to Claude (`brief_sha256` equals `prompt_sha256`);
- `executor_report`: Claude Code's final `result` line, frozen with the status: `source` (`result_line`), `exit_status`, `terminal_reason`, `num_turns`, `duration_ms` and `permission_denials` (each tool with its `count`);
- `worker_claims`: from the reports the executor admitted before the task's reporting closed: `reports`, `questions`, `open_questions`, `handoff_event_id`, `completion_claimed`, and the `objective` (`met`, `unmet` or `not_stated`) with its `reason`; `null` for a task never dispatched;
- `discrepancy`: a sentence when the worker stated the objective `met` and the task then failed or timed out; otherwise `null`;
- `worker_skill`: `mode` (`loaded`, `quoted` or `disabled`), `install_id`, the launcher's labels `installed`, `selected` and `invoked` (each `verified`, `unverified`, `failed` or `not_observed`, but `invoked` never `unverified`; all three `null` until the launcher has recorded them), and the `worker_statement`;
- `codex_skill`: the `revision` and `install_id` the delegation named, with the host's `check`, `match` or `mismatch`;
- `follow_up_of`, `worker_reports_enabled` and `refused_reports`;
- `events`: `latest_seq`, `earliest_retained_seq`, `late`, `reports_state` (`pending`, `complete` or `incomplete`), `final_sequence`, `cut_off`, `refused_late` and `missing`;
- `deferred`: while the task waits before its dispatch for capacity, `{"reason", "waiting_on", "since"}`; otherwise `null`.

From settlement on, `status`, `response`, `error`, `outcome_class`, `executor_report` and `settled_at` are frozen, whatever the worker reports later; R1a's pruning may still drop the response. The host computes `worker_claims` and `discrepancy` at each read, from the counts it keeps of the reports it took in, those pruned on arrival included, which retention never changes; they are provisional while `reports_state` is `pending` or `incomplete`, and no claim ever changes the outcome. [delegation.md](delegation.md#the-settled-outcome) explains each field.

## Error codes

Every code belongs to exactly one status, but `skills install` prints `failed` for a `skill_installation_conflict` it finds itself, before any request. R1's codes are the only ones a `/v1/` route ever carries.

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

**R1a's codes**, on `/v2/` only. A `/v1/` refusal shows the R1 code in the last column instead, with the host's message; a `/v1/` record names the v2 code in its message whenever the two differ.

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
| `capability_missing` | `rejected` | The server has no `/v2/` interface (an R1 server), does not describe API 2, or lacks a capability the command needs; nothing was submitted | `invalid_request` |
| `outcome_unknown` | `communication_error` | The host itself cannot establish the task's outcome; a hold is opened | `server_error` |
| `not_started` | `failed` | The task's dispatch was never opened (a link went down first, the host restarted, or, from R2, the task waited deferred for capacity longer than `ORBITAL_DEFERRED_TASK_MAX_SECONDS`), so nothing started | `executor_failed` |
| `session_unavailable`, `session_mismatch`, `history_mismatch`, `session_change_unauthorized` | `failed` | The session cannot be resumed (a process still holds it, or its transcript cannot be read), the run reported another session, the session's history is not the one recorded, or the session changed without your decision | `executor_failed` |
| `context_changed`, `context_shadowed`, `context_changed_after_release`, `config_changed` | `failed` | What the session would load (instructions, settings, skills and the like) differs from what the decision signed, or Claude Code's configuration changed | `executor_failed` |
| `execution_interrupted` | `failed` | The launcher stopped while the task ran | `internal_error` |
| `time_bound_lost` | `failed` | The launch side lost its bound on the host's clock while the task ran, and froze it | `executor_failed` |

**R2's codes**, on `/v2/` and at the worker socket. Each has at most one HTTP status: 400 malformed or refused content, 401 a capability that is unknown or expired, 403 an authority that does not hold, 404 an unknown id, 409 a state that refuses the request, 410 a cursor whose events are gone, 429 a rate, quota or waiter bound reached. A `/v1/` route meets only three of them, and shows the R1 code in the last column instead; the others belong to routes and commands `/v1/` does not have (—).

| Codes | Status | HTTP | When | On `/v1/` |
|---|---|---|---|---|
| `skill_installation_conflict` | `rejected` | 409 | A skill installation conflicts: its path is registered for another engagement (`--replace` replaces that registration), its install id is the worker skill's, or an enrolment comes while the launcher's worker-skill scope is not `external` (reason `scope_not_external`). `skills install` also refuses it itself, before any request, when the target holds files that are not an ORBITAL installation, or another engagement's installation, and `--replace` is not given: status `failed`, exit 1 | — |
| `event_id_conflict`, `reply_id_conflict` | `rejected` | 409 | The event id or the reply id is already stored with other content | — |
| `rate_limited` | `rejected` | 429 | Milestones faster than `ORBITAL_EVENT_PROGRESS_RATE` per minute, beyond a burst of `ORBITAL_EVENT_PROGRESS_BURST` | — |
| `progress_quota_exhausted` | `rejected` | 429 | Beyond 500 milestones per task, beyond `ORBITAL_EVENT_PROGRESS_PER_TASK` milestone bytes per task, or beyond 4 MiB of milestones waiting in the executor's outbox | — |
| `question_quota_exhausted`, `blocker_quota_exhausted`, `handoff_quota_exhausted`, `statement_quota_exhausted` | `rejected` | 429 | The task's part of its control reserve for that kind is used up; for questions, also beyond 100 per task, or beyond the questions holding a share at once (20 by default) | — |
| `too_many_waiters` | `rejected` | 429 | No place for the request: at the gateway, none among the requests in progress, or `ORBITAL_EVENT_MAX_WAITERS` waiting event reads per credential; at the worker socket, 8 requests in progress, `ORBITAL_EVENT_MAX_WAITERS` from one task command, or 2 waits for one question's reply | `server_busy`, R1's `409`, at once |
| `capability_invalid`, `capability_expired` | `rejected` | 401 | Worker socket: no capability matches the token, or the task's reporting has closed | — |
| `wrong_task`, `wrong_turn` | `rejected` | 403 | Worker socket: the capability is for another task, or the process speaking is not one of the task's commands | — |
| `cursor_expired` | `rejected` | 410 | The cursor is below the task's retained events. The error names `earliest_retained_seq`, the first event still kept, and `host_instance_id`; the client reads on from that event | — |
| `task_settled` | `rejected` | 409 | A reply to a task that has settled; it is delivered nowhere, and the message names the follow-up | — |
| `follow_up_not_settled` | `rejected` | 409 | `follow_up_of` names a task that has not settled, a task of another engagement or none, or the task itself | — |
| `question_answered` | `rejected` | 409 | The question already has a reply | — |
| `reply_outcome_unknown` | `rejected` | 409 | A restore of the host's records may have lost the reply: the host detected one since its start, the task was accepted before that start, and the executor holds no receipt for the reply. Its later effect is unknown; this request delivered nothing. The client exits 4 for it | — |
| `question_not_found`, `reply_not_found` | `rejected` | 404 | No such question of the task; no such reply, or, for `reply_used`, no reply delivered to the task | — |
| `payload_contains_credential` | `rejected` | 400 | The prompt, brief, purpose, reply or report contains a credential ORBITAL holds ([Security model](#security-model)) | `invalid_request` |
| `resend_mismatch`, `resend_stale` | `rejected` | none: the client's | `delegate`, checked against its retry record: with `--resend`, no record, or a command, brief or destination that differs from it (`resend_mismatch`); with or without `--resend`, a record marked after `stale_selection` (`resend_stale`). Nothing was sent | — |
| `skill_files_changed` | `failed` | none: a task's | The launcher's hash of the worker skill's files differs from the registered entries; or the session's activation or your decision names another worker-skill installation than the engagement's current one, or the session's skill binding cannot be read, which a new decision selecting the session corrects. The launch stopped | `executor_failed` |

R2 also uses R1's `payload_too_large` (413) and `unknown_task` (404) on its routes, and R1a's `storage_unavailable` (503): for a reply while the host's store is below its free-space floor, and at the worker socket whenever the executor's store fails (a report, a reply's fetch or acknowledgement, `whoami`'s read of its capability) or a report admitted is not stored in time: the same request may be sent again. At the worker socket, `503 time_bound_unavailable` means the executor's bound on the host's clock is unavailable; the same report may be sent again. `whoami`'s `503 executor_unavailable` means the executor no longer knows the capability's dispatch.

[sessions.md](sessions.md) explains holds, transitions and decisions. [delegation.md](delegation.md#limits-and-refusals) explains R2's limits and refusals.

## Wire protocol v1

The host's agent gateway serves R1's protocol unchanged, under the open engagement's coordinator credential as R1's key. It takes a task only on a compatibility engagement (`orbital-control engagement create --compatibility`).

| Method and path | Purpose | Success | Errors |
|---|---|---|---|
| `POST /v1/tasks` | Submit a task | `202` new; `200` identical resubmission | 400, 401, 409, 411, 413 |
| `GET /v1/tasks/<task_id>` | Current record of a task | `200` | 400, 401, 404, 409, 500 |
| `GET /v1/health` | Authenticated round trip | `200` | 401, 409 |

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
- From R2, a prompt that contains a credential the host holds is refused, as `400 invalid_request`, and never kept.
- From R2, the gateway takes at most 16 requests in progress. A `/v1/` request that finds no place is answered `409 server_busy` at once ([Security model](#security-model)).

**Limits**:

| Limit | Value |
|---|---|
| Request body | 1 MiB |
| `execution_timeout_seconds` | 1 to 14,400 |
| Finished tasks kept whole | 100 (`ORBITAL_HOST_RETAINED_TASKS`) |

## Interface v2

The same gateway, the same signature scheme and the same coordinator credential serve R1a's continuity-aware routes and R2's. A client asks for `GET /v2/capabilities` before its first submission; an R1 server answers `/v2/` with a verified `404`, which the client reports as `capability_missing`, sending no task. From R2 the client also checks each capability a call needs: `delegate` all four of R2's, `events` `events.v1`, `reply` and `receipt` `replies.v1`, and the skill registrations `skills.v1`. A submission (`delegate`, `reply`, a skill registration) is checked before it is sent, and sends nothing without them; a read (`events`, `receipt`, the skill listing) reports `capability_missing` when the host answers it `404`.

| Method and path | Purpose | Success |
|---|---|---|
| `GET /v2/capabilities` | `{"service": "orbital-bridge", "api": 2, "capabilities": ["tasks.v1", "sessions.v1", "attestation.v1", "events.v1", "replies.v1", "worker_reports.v1", "skills.v1"], "host_instance_id": ..., "started_at": ...}` | `200` |
| `GET /v2/selection` | The engagement, the selected session and its revision, the working state, a pending request, open holds, the current and last transition, the links and the deadline enforcement | `200` |
| `GET /v2/sessions` | The engagement's sessions | `200` |
| `GET /v2/transitions?after=N&limit=M` | Committed changes of the selection, oldest first (`limit` 1 to 500, default 100) | `200` |
| `POST /v2/tasks` | Submit a task to the selected session | `202` new; `200` identical resubmission |
| `GET /v2/tasks/<task_id>` | The task's v2 record, with its capsule | `200` |
| `GET /v2/tasks/<task_id>/events?after=&limit=&wait=` | The task's events after the cursor `after` (0 to 2^53, default 0), at most `limit` (1 to 500, default 100). `wait` (0 to 25 s) holds the read until one of them is actionable, the page is full or the settled task has nothing more to report: `{"task_id", "host_instance_id", "events", "next_after", "earliest_retained_seq", "latest_seq", "gaps", "task_status", "settled", "reports_state", "actionable"}` | `200` |
| `POST /v2/tasks/<task_id>/replies` | Reply to one of the task's questions: `{"reply_id", "question_event_id", "body"}`, with optional `engagement_id`, `thread_hint` and, on a thread-bound engagement, `attested` | `202` `{"event", "receipt"}`; `200` `{"receipt"}`, the original's, for the same reply again, in any task state |
| `GET /v2/tasks/<task_id>/replies/<reply_id>?wait=` | The reply's receipt, `{"task_id", "host_instance_id", "receipt"}`, the host waiting up to `wait` (0 to 25 s) for it to change | `200` |
| `GET /v2/skills/installations` | The engagement's skill registrations, the worker skill's included, and the launcher's worker-skill scope | `200` |
| `POST /v2/skills/installations` | Register a Codex-side installation for the engagement: agent, skill, revision, install id, scope, path and each file's entry, with an optional `replace` | `201` new; `200` identical |
| `POST /v2/session-requests` | Ask you for a new session or a switch | `202` new; `200` identical resubmission |
| `GET /v2/session-requests/<request_id>` | A request's state | `200` |
| `POST /v2/session-requests/<request_id>/withdraw` | Withdraw a request | `200` |

R2's capabilities name what each offers:

| Capability | Offers |
|---|---|
| `events.v1` | A task's events, `GET /v2/tasks/<id>/events`, and the events summary of a task read |
| `replies.v1` | Replies to the worker's questions and their receipts (`/v2/tasks/<id>/replies`), and a submission's `follow_up_of` |
| `worker_reports.v1` | A submission's `worker_reports` and `worker_skill`, the capsule's report fields, and the worker's reports among the task's events |
| `skills.v1` | The engagement's skill installations (`/v2/skills/installations`) and a submission's `codex_skill` |

- **A task submission** has R1's three fields, plus optional `engagement_id`, `thread_hint`, `expected_session_id` and `expected_selection_revision` (the last two together), and, on a thread-bound engagement, `attested`: the command thread C's model emitted, which the host compares with the relay's attestation. Unknown keys are ignored. On a thread-bound engagement a task must name its session and revision.
- **R2's submission fields**, all optional: `codex_skill` (`{"revision", "install_id"}`, the coordinator skill that wrote the brief, checked and never refused), `worker_reports` (default `true`), `worker_skill` (`loaded`, the default, or `quoted`) and `follow_up_of` (a settled task of the same engagement). Each joins the payload digest only when it differs from its default, so a submission without them keeps R1a's digest, and an id reused with another option is `task_id_conflict`. The answer is the record, with its events summary. A task admitted while there is no room for its reports is answered as any admitted task, its record showing `dispatch_state` `deferred` and its `deferred` object.
- **A refusal receipt.** For 24 hours after a task was refused `payload_contains_credential`, `GET /v2/tasks/<task_id>` for that id answers `{"task_id", "refused", "at", "payload_sha256"}`, never the prompt. A refused proposal's `GET /v2/session-requests/<request_id>` answers `{"request_id", "refused", "at", "payload_sha256"}`. A task or request always wins over a receipt.
- **Reads.** The task read, each events page and each receipt read carry `host_instance_id`, as the selection does; the task read carries it beside the record's keys. A change tells the client the host restarted. A read changes nothing, except that the gateway's events read records when it first served each question to the coordinator.
- **Replies** are admitted on a thread-bound engagement only when the relay attests the command, as tasks are. A reply is non-blank UTF-8 of at most 64 KiB. The same reply id with the same body returns the original's receipt; with another body it is `reply_id_conflict`.
- **Skill registrations** need no attestation: a registration acts for no thread and changes no task, session or selection. Replacing another engagement's registration of the same path needs `replace`. The timeline records `skill_registered` and `skill_unregistered`.
- **Errors** have R1's shape and add `reason` where a state refines the code, such as `server_busy` / `draining`. A `cursor_expired` error also carries `earliest_retained_seq` and `host_instance_id` beside `error`.
- **Decisions are never made here.** Codex proposes, reads and withdraws its requests on these routes. You decide them through the host's operator socket (`orbital-control`; [sessions.md](sessions.md)).

**Events.** Each event has `protocol_version`, `task_id`, `event_id` (chosen by its origin before any I/O), `origin` (`worker`, `codex`, `host` or `executor`), `kind`, `class`, `seq`, `at`, `received_at`, `executor_seq`, `claude_session_id`, `selection_revision`, `late`, `payload` and `compacted`. There are 19 kinds; [delegation.md](delegation.md#following-a-tasks-events) lists them with their payloads. A `milestone` is `progress`; every other kind is `control`. A `question`, a `blocker` and `task_settled` are actionable: a waiting read returns at once. A compacted event keeps its ids, its body's digest and size and its receipt, with each text field `null`. A page's `gaps` lists, as `[first, last]`, the ranges after the cursor that the host no longer holds.

**Receipts.** A receipt holds `reply_id`, `task_id`, `engagement_id`, `question_event_id`, `event_id`, `body_sha256`, `body_bytes`, `level` (the highest level reached), `levels` (each level reached, with its time), `forwarding` (its `state`, `unconfirmed`, `confirmed`, `refused` or `unknown`, with `command_id`, `reason` and `at`), `forwards`, `served_count`, `served_count_at`, `refusals` and `imported`. The levels are `accepted`, `forwarded`, `served`, `acknowledged`, `used` and `not_delivered`. They only rise, and silence establishes none ([delegation.md](delegation.md#receipts)).

**The operator socket** serves `orbital-control` the same reads: a task's events (`GET /v2/tasks/<id>/events`), a reply's receipt (`GET /v2/tasks/<id>/replies/<reply_id>?wait=`) and the skill installations (`GET /v2/skills/installations`). R2 extends `GET /v2/operator/executor`, R1a's read of the executor link, with each task's reporting stream, the outbox's free capacity and the capacity grants, and adds `POST /v2/operator/skills/enrollments`, the enrolment of an external worker skill, which the host passes to the launcher to hash. Access is R1a's: the socket's mode and the peer's user id.

**The worker socket**, `<executor state>/worker.sock`, is HTTP/1.1 over a Unix socket in the worker sandbox, one request per connection, at most 256 KiB a request. `orbital-report` is its client:

| Method and path | Purpose | Success |
|---|---|---|
| `GET /v2/worker/whoami` | The capability's task and time left: `task_id`, `claude_session_id`, `selection_revision`, `deadline_at`, `remaining_execution_seconds` and `capability_state` | `200` |
| `POST /v2/worker/events` | One report, `{"task_id", "event_id", "kind", "payload"}` | `202` `{"event_id", "received": true, "executor_seq"}`; `200` the stored receipt for an identical retry |
| `GET /v2/worker/replies?task_id=&question_event_id=&wait=` | The reply to one of the task's questions, waiting up to `wait` (at most 25 s) | `200` `{"reply": {…}}`, or `{"reply": null, "remaining_execution_seconds"}` |
| `POST /v2/worker/replies/<reply_id>/ack` | `{"task_id", "sha256"}`: the digest of the body the helper wrote | `202` `{"reply_id", "acknowledged": true, "executor_seq"}`; `200` when already stored |

Requests carry `Authorization: Bearer <capability>`, and a `401` carries `WWW-Authenticate: Bearer`. Nothing is signed: the user, the capability and the speaker decide who may report ([Security model](#security-model)).

**The executor link** (`/x1/`, the host's, under the executor key) gains R2's commands `deliver_reply`, `reserve_capacity` and `cancel_reservation`, and every command's answer carries the outbox's free capacity. `GET /x1/state` also carries the control events after the host's cursor, `GET /x1/progress` is the progress stream, `GET /x1/replies/<reply_id>` the executor's own receipt for a reply, and `GET /x1/reservations/<id>` its record of a capacity reservation. Every answer carries `executor_time`, from which the host keeps its estimate of the executor's clock offset.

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

**Who may submit.** The coordinator credential is the engagement's: `orbital-control engagement create` makes it and `engagement rotate-credential` replaces it. On a thread-bound engagement the credential alone is not enough. A task, request or reply is admitted only when the relay attests that thread C's model emitted that exact command. `ORBITAL_CODEX_THREAD_ID` is only a hint: it never authenticates.

**Who may report.** The worker socket accepts a report only when three things hold, each judged separately:

1. **The user.** Right after accepting a connection, the executor reads the peer's credentials from the kernel (`SO_PEERCRED`). It closes, before reading a byte, every connection that is not from the tool user or the executor's own user. Such a connection is counted nowhere.
2. **The capability.** `ORBITAL_WORKER_TOKEN`: 32 random bytes, 43 characters, issued for one task when the host opens its tools. The executor keeps only its SHA-256. It is valid only while the task may report: an unknown token is `401 capability_invalid`, one whose task's reporting has closed `401 capability_expired`, and one for another task `403 wrong_task`.
3. **The speaker.** At accept, the executor records the connecting process and its ancestors, and matches them with the commands the exec service started for the task's dispatch. Any other process is `403 wrong_turn`.

The executor judges the capability, then the task, then the event id, then whether the task may still report, then the speaker. A report sent again with an event id already stored returns the stored receipt; with other content it is `409 event_id_conflict`. Every refusal from `wrong_task` on is counted in the task's `refused_reports`. [delegation.md](delegation.md#who-may-report) gives the details.

**The worker socket's permissions.** The socket is mode `0666`; the user check above, not its mode, decides who may speak. When the tool commands run as another user than the executor, as R1a deploys them, the executor's state directory is `0711`, so a command reaches `orbital-report` and the socket without listing or creating anything there. `<executor state>/bin` and its `orbital-report` are `0755` whoever runs the commands; every other file stays `0600`. The socket has no network address and is never published.

**The credential guard.** Before it keeps anything, the host checks every prompt, every proposal's brief and purpose, every reply and your own briefs for a credential it holds: the live coordinator credential, the executor, launcher and relay keys, and the exec and exec-control tokens of the dispatch holding the slot. A match is refused `400 payload_contains_credential`.

- A refused task or proposal leaves only a refusal receipt for 24 hours, with the payload's digest and never its text. A refused reply leaves nothing.
- The client refuses a brief, a purpose or a reply containing its own coordinator credential before it writes or sends anything.
- The worker socket refuses a report containing the executor's key, a capability still valid, or a live exec or exec-control token.
- Each guard looks for a credential's exact text only: an encoded or split credential passes ([delegation.md](delegation.md#the-credential-guard)).

**Limits.**

- **The gateway** takes 16 requests in progress, each counted from its authentication until its route answers. Submissions, replies, and task and selection reads may take all 16; every other request at most 12. One credential may hold at most `ORBITAL_EVENT_MAX_WAITERS` (4) waiting event reads. A request that finds no place is refused at once: `429 too_many_waiters` on `/v2/`, R1's `409 server_busy` on `/v1/`.
- **The worker socket** takes 8 requests in progress, at most `ORBITAL_EVENT_MAX_WAITERS` of them from one task command, and 2 waits for one question's reply. Beyond any of them it answers `429 too_many_waiters` at once, counted nowhere.

**Credential isolation.**

- R1's key comes only from `ORBITAL_BRIDGE_KEY`, and the coordinator credential only from its file (`ORBITAL_BRIDGE_CREDENTIAL_PATH`). There is no command-line option for either, and neither is ever logged.
- The executor's key comes only from `ORBITAL_EXECUTOR_KEY`, which the executor removes from its environment at once. Each dispatch's commands reach the exec service under that dispatch's own token.
- A task's capability exists only in the executor's memory, as a digest in its store, and in the environment of that task's commands while the task may report.
- Logs and the host's timeline contain ids, names, paths, sizes, states and times, never prompts, responses, replies, reports, credentials or signatures. The relay keeps none of Codex's output: its app-server's standard output and standard error go to `/dev/null`.

**Not protected against:**

- **Confidentiality.** Plain HTTP means content can be read on the host's network path, replies included.
- **The credential holder.** On a compatibility engagement, anyone with the coordinator credential can submit a task to the selected session.
- **Floods of unauthenticated requests.** These are limited only by socket timeouts: a request that fails authentication gets its `401` before it takes a place among the gateway's 16.
- **What the worker claims.** Reports are advisory (K7): a worker can claim anything, and only the launcher's record settles a task. Claude can read its own capability (K8), which authorizes only reports for its own task, from its own process tree, while the task may report. A process with ptrace rights can act through another (K9).
- **Encoded credentials.** The credential guard matches exact text only.

How Claude Code is confined, and what the tool commands may touch, is in [sessions.md](sessions.md).

## Restarts and retention

The host keeps every record in its store, `authority.sqlite3`, so records, task ids and their single execution survive its restarts. From R2 the store also keeps the tasks' events, questions, replies and receipts, the reservations and grants, and the refusal receipts:

| After a restart of the host | Behaviour |
|---|---|
| Resubmitting a known task id | Answered from its record; it never runs again. A different payload is `task_id_conflict`. |
| Reading an unknown task id | `communication_error` / `unknown_task`. On `/v1/` the message gives the host's start time; on `/v2/` it says only that no task with that id is known. |
| A task that was running | Its outcome is established from the launcher's and the executor's records. Where nothing establishes it, the task reads `communication_error` / `outcome_unknown`, and a hold waits for your resolution. |
| A task waiting deferred | An ordinary task closes `not_started` (`host_restarted`), as every task taken in whose dispatch never opened. The capacity ledger and its reservations survive. |
| Reading a task's events | The next page shows a new `host_instance_id`; reads go on from the same cursor. |
| The executor's grants | Nothing is dispatched until every grant the host has not settled is reconciled by its id. |

Each host start begins a new authorization epoch, and a decision signed before it is refused (`epoch_superseded`). [sessions.md](sessions.md) describes recovery.

**After a restart of the executor**, which keeps `executor.sqlite3` (the outbox, the replies it stored, their receipts and the reservations), the executor ends the tools of every dispatch the earlier process left live, states each such dispatch `lost`, and closes every reporting window left open as `executor_restarted`, before it answers anyone. Each such task's `reports_state` becomes `incomplete`. The host reads each executor stream from its own cursor, bound to the executor store's identity: another store is read from the start, and a store restored from a copy is read on from where its epoch began, so no event the host already took in comes back as new ([delegation.md](delegation.md#restarts-and-recovery)).

**Retention.** The host keeps the most recent 100 finished tasks whole (`ORBITAL_HOST_RETAINED_TASKS`). An older one keeps its status, error, digests and ids, so it never runs twice, but loses its response text, and its record says `response_pruned: true`.

- On `/v2/`, the record is still served, without its response. A resubmission with the same payload answers that record.
- On `/v1/`, the task is gone, as in R1: a read answers `404 unknown_task`, and a resubmission of its id `409 task_id_conflict`.
- From R2, a task pruned to its tombstone also loses its events, once its reports are final, and its replies' texts; its receipts stay.

**Event retention.** An event is stored only when it fits the event store's logical capacity, `ORBITAL_EVENT_STORE_LIMIT` (256 MiB by default, at least 10 MiB). When it does not, the host frees room in the same transaction, in this order, until it fits:

1. the milestones of settled tasks and the late events, oldest first; their sequence numbers stay as gaps;
2. the control events of settled tasks whose reports are final, reduced to summaries in their records;
3. the acknowledged question and reply pairs, oldest first, of tasks holding a reservation whose charged events exceed it, compacted: each event kept as a summary of at most 512 bytes, the reply's text cleared and its receipt kept.

A milestone or late event that still does not fit is pruned on arrival, its sequence number kept as a gap. A control event that still does not fit is refused `storage_unavailable` and recorded as `event_store_full` in the timeline. From 90 % of the payload budget, each commit that takes in events also runs the first step.

- **A gap** is a range the host no longer holds. A cursor inside one reads on from the next event held. A gap never means that nothing happened.
- **`410 cursor_expired`** answers a cursor below a task's retained events, as after its tombstone, naming `earliest_retained_seq`. `orbital-bridge events` reads again from it by itself, and fails only if that read is refused too.

**Report capacity.** Each task holds a reservation in the host's capacity ledger from its intake until its reports are final: its control reserve (`ORBITAL_EVENT_CONTROL_RESERVE`, 2,420 KiB by default) plus 100 KiB for summaries. A new task's reservation is held only when it fits, with the settlement headroom (192 KiB by default), beside the reservations already held, in the payload budget: `ORBITAL_EVENT_STORE_LIMIT` less 1,152 KiB, divided by 1.2. A task that does not fit is admitted **deferred** and waits before its dispatch, with the reason `report_capacity`. It is also deferred while the store is above its physical limit or its volume below the free-space floor (`store_physical`), or while the executor's outbox has no room for its reserve (`outbox_capacity`). It starts by itself once capacity frees. An ordinary task deferred longer than `ORBITAL_DEFERRED_TASK_MAX_SECONDS` (900 s) from its intake closes `not_started` (`report_capacity`). Nothing is finalized early to make room ([delegation.md](delegation.md#report-capacity-and-deferral)).

**The physical store.** The host measures its store's pages in use plus its write-ahead log against `ORBITAL_EVENT_STORE_PHYSICAL_LIMIT` (1.5 × the logical limit by default), and the free space of its volume against `ORBITAL_STORE_FREE_SPACE_MIN` (64 MiB). Below the floor, milestones and late events are pruned on arrival, reduction and compaction pause, and new replies are refused `storage_unavailable`; settlement, receipts and lifecycle events are still written, and so are the worker's questions, blockers, hand-offs and `reply_used`, room being made for them only by deleting reclaimable events ([delegation.md](delegation.md#the-physical-store)).

**Retry records**, on the Codex side, are deleted when a read shows their task settled. Otherwise, by default, a record whose outcome is unknown is deleted after 24 hours, and any other 7 days after its outcome was learned. At 1,000 records the oldest with a known outcome make room; a record whose outcome is unknown is never evicted ([delegation.md](delegation.md#retry-records-and-resends)).

## Configuration

Command-line options override environment variables, which override the defaults. Keys and credentials are read only from the environment or their files.

**Codex side** (`delegate`, `task`, `events`, `reply`, `receipt`, `selection`, `propose`, `skills`, `retries`; R1's `submit`, `wait`, `ping`; `ClientConfig`):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_BRIDGE_URL` | `http://host.docker.internal:8765` | The host's agent gateway, `http://host[:port]`, with no path |
| `ORBITAL_BRIDGE_CREDENTIAL_PATH` | `~/.config/orbital/coordinator.credential` | The coordinator credential's file, as `orbital-control engagement create --credential-out` wrote it (`delegate`, `task`, `events`, `reply`, `receipt`, `selection`, `propose`, `skills`) |
| `ORBITAL_CODEX_THREAD_ID` | unset | The thread hint sent with each v2 request: thread C's id, a canonical UUID. It never authenticates. |
| `ORBITAL_BRIDGE_KEY` | required by `submit`, `wait`, `ping` | R1's key: on R1a, the compatibility engagement's coordinator credential |
| `ORBITAL_BRIDGE_EXECUTION_TIMEOUT` | `1800` | Execution timeout sent with each task |
| `ORBITAL_BRIDGE_MAX_WAIT` | execution timeout + 60 | Wait budget (never sent) |
| `ORBITAL_BRIDGE_POLL_INTERVAL` | `2` | Seconds between polls |
| `ORBITAL_BRIDGE_REQUEST_TIMEOUT` | `30` | Timeout of each HTTP request. The host-side wait of an `events` or `receipt` read is held to it less 5 s |
| `ORBITAL_BRIDGE_MAX_RETRIES` | `5` | Consecutive transient failures retried, with backoff of 1, 2, 4, 8, 16 s (capped at 30 s); a wait never retries past its budget. `events` and `receipt` reads are not retried: `--follow` and `--wait-for` read again each second within their time |
| `ORBITAL_BRIDGE_MAX_REQUEST_BYTES` | `1048576` | Local pre-check; keep it at the host's 1 MiB |
| `ORBITAL_RETRY_RECORD_DIR` | `~/.local/state/orbital/retries` (`$XDG_STATE_HOME/orbital/retries` when that is set) | `delegate`'s retry records, at an absolute path. The directory must be `0700` and each record `0600`, owned by the Codex user and neither a symbolic link. Every Codex-side command reads the `ORBITAL_RETRY_RECORD_*` settings, and stops on an invalid one as a configuration error |
| `ORBITAL_RETRY_RECORD_MAX_ENTRIES` | `1000` | The most records kept; `1` to `1000000` |
| `ORBITAL_RETRY_RECORD_MAX_AGE` | `604800` (7 days) | How long a record is kept after its outcome is known; 1 second to 3650 days |
| `ORBITAL_RETRY_RECORD_UNKNOWN_MAX_AGE` | `86400` (24 hours) | How long a record whose outcome is unknown is kept; 1 second to 3650 days |
| `CODEX_HOME` | `~/.codex` | Codex's home: `skills install --scope user` writes into its `skills/`, and `skills status` and `skills check` scan it there too |

By default the client honours `HTTP_PROXY` and `NO_PROXY`, which a sandbox needs. `--no-proxy` connects directly. Redirects are never followed.

**Worker side** (`orbital-bridge serve`, the executor; `ServerConfig`):

| Variable | Default | Meaning |
|---|---|---|
| `ORBITAL_EXECUTOR_KEY` | required | The executor key, the same as the host's `executor.key`. Enter it in the shell that starts the executor (`read -rs ORBITAL_EXECUTOR_KEY; export ORBITAL_EXECUTOR_KEY`); the executor removes it from its environment at once. |
| `ORBITAL_EXECUTOR_BIND`, `ORBITAL_EXECUTOR_PORT` | `eth0`'s address, `8775` | The `/x1/` listener for the host's executor link; publish it as `127.0.0.1:8775:8775` |
| `ORBITAL_EXEC_BIND`, `ORBITAL_EXEC_PORT` | `eth0`'s address, `8776` | The exec service, `/e1/`, which the launcher's exec client reaches |
| `ORBITAL_EXECUTOR_STATE_DIR` | `~/.local/state/orbital/executor` (`$XDG_STATE_HOME/orbital/executor` when that is set) | The executor's record, lock and owner file; from R2 also `bin/orbital-report` and the worker socket |
| `ORBITAL_EXEC_USER`, `ORBITAL_TOOL_USER` | `orbital-exec`, `orbital-tool` | The protected worker's two users: tool commands run as the tool user |
| `ORBITAL_EXECUTOR_CGROUP` | unset | The cgroup delegated to the executor, under which it creates each dispatch's cgroup. Without it, it follows a dispatch's processes by session only, an unsupported profile. |
| `ORBITAL_BRIDGE_WORKDIR` | current directory | The project root on the worker side: a command runs there when the directory the exec client names cannot be entered here |
| `ORBITAL_LEFTOVER_GRACE_SECONDS` | `10` | How long processes a task left behind may run before they are ended |
| `ORBITAL_FREEZE_MARGIN_SECONDS`, `ORBITAL_CLOCK_DRIFT_PPM` | `1`, `100` | The freeze margin and the drift allowance of the bound on the host's clock |
| `ORBITAL_WORKER_SOCKET` | `<state>/worker.sock` | The worker socket. Another path's directory must belong to the executor's user and be writable by no one else |
| `ORBITAL_EXECUTOR_OUTBOX_LIMIT` | `16777216` (16 MiB) | The report outbox, the reserves of every unfinished stream included. At least 4 MiB plus one control reserve |
| `ORBITAL_EVENT_MAX_PAYLOAD` | `16384` | A worker event's payload, in canonical JSON bytes; `2048` to `65536` |
| `ORBITAL_EVENT_PROGRESS_RATE` | `30` | Milestones a task may send per minute; at least 1 |
| `ORBITAL_EVENT_PROGRESS_BURST` | `10` | Milestones a task may send at once; `1` to `500` |
| `ORBITAL_EVENT_PROGRESS_PER_TASK` | `2097152` (2 MiB) | A task's milestone bytes in all; it must hold one milestone at the payload bound |
| `ORBITAL_EVENT_CONTROL_RESERVE` | `2478080` (2,420 KiB) | A task's control reserve. Its parts scale with it, and each part the worker writes must hold one event at its bound |
| `ORBITAL_EVENT_MAX_WAITERS` | `4` | Requests in progress per task command at the worker socket; `1` to `8` |

The host reads the same six `ORBITAL_EVENT_*` bounds (there, `ORBITAL_EVENT_MAX_WAITERS` limits the waiting event reads per credential). Each program applies its own values, and the two are never compared, so set them the same way in both places.

`ORBITAL_TOOL_PATH` and `ORBITAL_TOOL_HOME` are honoured only under `serve --test-profile`, the temporary test harness's profile, and refused otherwise.

**Set by the exec service** for each command of a task, and read by `orbital-report`; never set them yourself:

| Variable | Set | Holds |
|---|---|---|
| `PATH` | always | `<executor state>/bin` first |
| `ORBITAL_TASK_ID` | always | The task's id |
| `ORBITAL_WORKER_SOCKET` | while the task may report | The worker socket's path |
| `ORBITAL_WORKER_TOKEN` | while the task may report | The task's capability |

The other programs' variables are in [sessions.md](sessions.md); R2's variables of the host and the launcher are in [delegation.md](delegation.md#environment-variables).

## Command line

`orbital-bridge` (the same as `python -m orbital_core.bridges`) prints results as JSON on stdout, and logs to stderr. `delegate`, `reply`, `propose create` and `propose switch` print NDJSON, one object per line, the task, reply or request id first, and `propose status` and `propose withdraw` the request's account; `events`, `skills` and `retries` print NDJSON too.

| Command | Side | Purpose | Options |
|---|---|---|---|
| `delegate` | Codex | Give the selected session a task; print the task id, then the host's record, then the record as it settles. A `deferred` line follows a record that shows the task waiting for capacity; a `stopped` line ends the output when the selection changed | `PROMPT` or `-` (standard input) with `--heredoc`; `--task-id ID`, `--session S`, `--revision N`; `--execution-timeout`; `--max-wait` (`0` returns after submitting); `--follow-up-of TASK`; `--skill-revision REV` with `--skill-install-id ID`; `--no-worker-reports`; `--worker-skill quoted`; `--resend`; `--print-delimiter`; `--url`; `--no-proxy` |
| `task` | Codex | Read a task's record, waiting up to `--max-wait` (default `0`: one read). A task closed `stale_selection` before it started is followed by a `stopped` line | `TASK_ID`, `--max-wait`, `--url`, `--no-proxy` |
| `events` | Codex | Print the task's events after a cursor, one line of type `event` each, then a line of type `summary` with the cursor to read on from | `TASK_ID`; `--after SEQ` (default `0`); `--follow`; `--until actionable` (the default) or `settled`; `--max-wait` (with `--follow` default 25; otherwise default 0, at most 25); `--url`; `--no-proxy` |
| `reply` | Codex | Answer one of a running task's questions; print the reply id, then the host's answer | `TASK_ID`; `--question EVENT_ID`; `--reply-id ID`; `-` with `--heredoc`, `--text T` or `--file F`; `--print-delimiter` (a fresh delimiter and reply id); `--url`; `--no-proxy` |
| `receipt` | Codex | Print the host's receipt for a reply, `{"task_id", "receipt"}` | `TASK_ID REPLY_ID`; `--wait-for acknowledged` or `used`; `--max-wait` (with `--wait-for`, default 25); `--url`; `--no-proxy` |
| `selection` | Codex | Print the selection as one JSON object | `--transitions`, `--sessions`, `--url`, `--no-proxy` |
| `propose create` / `propose switch SESSION_ID` | Codex | Ask you for a new session, or a switch to a known one, each with its first brief | `BRIEF` or `-` with `--heredoc`; `--purpose P` (required); `--request-id ID`; `propose --print-delimiter` (a fresh delimiter, request id and selection); `--session S`, `--revision N`; `--execution-timeout`; `--wait`; `--url`; `--no-proxy` |
| `propose status ID` / `propose withdraw ID` | Codex | Read a request (`--wait` follows it until it is final), or withdraw it until the host records its authority to end the current session. A pending request expires 900 s after it was made; an approved one ends at its signed cutoff at the latest. | `--url`, `--no-proxy` |
| `skills install` | Codex | Install the coordinator skill for the open engagement and register it with the host (`--agent codex`); or write the worker skill's plugin as `DIR/orbital/` for enrolment, registering nothing (`--agent claude --target DIR`) | `--agent codex` or `claude`; `--scope engagement` (the default), `repository` or `user` (Codex only); `--target DIR`; `--replace`; `--url`; `--no-proxy` |
| `skills status` | Codex | List every copy found, with its scope | `--agent`, `--url`, `--no-proxy` |
| `skills check` | Codex | Compare the copy carrying an install id with the host's registration, and list every other copy of the same name a session could load | `--skill NAME`, `--revision REV`, `--install-id ID`, `--url`, `--no-proxy` |
| `retries list` / `retries purge [TASK_ID]` | Codex | Show the retry records, oldest first, then a summary; or delete one record, or every record. Never contacts the host | — |
| `submit` | v1 client | R1's command: submit a prompt and wait within the budget | `PROMPT`, `-` (stdin) or `--prompt-file PATH`; `--execution-timeout`; `--max-wait` (`0` returns after submitting); `--url`; `--no-proxy` |
| `wait` | v1 client | R1's command: retrieve a task, waiting up to `--max-wait` (`0` = one poll) | `TASK_ID`, `--max-wait`, `--url`, `--no-proxy` |
| `ping` | v1 client | Signed round trip without running Claude; prints `{"ok": ..., "error": ...}` | `--url`, `--no-proxy` |
| `serve` | worker | Run the executor, its exec service and, from R2, the worker socket until stopped (Ctrl-C, `SIGTERM`, or `SIGHUP` when its terminal closes; every dispatch's tools are ended first) | `--check` (report what the executor can see of the worker profile, and exit 0 when it holds); `--test-profile` (the temporary harness only); `--log-level` |

The options of `delegate`, `task`, `events`, `reply`, `receipt`, `selection`, `propose`, `skills` and `retries` are never abbreviated: a command thread C's model emits is acted on exactly as it was attested. [delegation.md](delegation.md#using-it) shows each R2 command in use.

**R2's lines.**

- `delegate`'s `deferred` line is `{"type": "deferred", "task_id", "reason", "waiting_on", "since"}`. Its `stopped` line is `{"type": "stopped", "reason", "task_id", "authorized": {"claude_session_id", "selection_revision"}, "current": {"claude_session_id", "selection_revision", "transition"}}`.
- `events` adds `client_received_at` to each event line. Its summary is `{"type": "summary", "task_id", "next_after", "task_status", "settled", "reports_state", "actionable", "host_instance_id", "gaps"}`. Run it again from `next_after` while the task has not settled, while its `reports_state` is `pending`, or while a read printed events.
- `reply` prints, after the reply id, `{"receipt", "event"}` when the host accepted the reply, `{"receipt"}` when it already held it, or the refusal.
- `retries list` ends with `{"type": "summary", "records", "pending", "unreadable", "directory"}`; `retries purge` prints `{"type": "purged", "count"}`.
- `events` and `skills` print `{"type": "error", "status", "error"}` for a failure; `events` follows it with the summary when a read succeeded.

The exit code reports the last printed status:

| Exit code | Meaning |
|---|---|
| 0 | `succeeded`, ping ok, serve stopped, or `delegate`'s `deferred` line |
| 1 | `failed` |
| 2 | usage or configuration error; no request was sent. Also `resend_mismatch` |
| 3 | `timed_out` |
| 4 | `communication_error` |
| 5 | `rejected` |
| 6 | `running` |
| 7 | stopped: the selection changed (`stale_selection`, `resend_stale`); see the `stopped` line |

Exit code 2 holds even after `delegate` has printed its task id: when the credential is missing, the brief is unreadable or empty, or its retry records cannot be used, it prints a `rejected` line and sends nothing. A task id that the retry records already hold with other content is refused `task_id_conflict`, exit 5, and nothing is sent. A brief containing the client's own coordinator credential is refused before anything is written or sent: `rejected` / `payload_contains_credential`, exit 5. `task` exits 5 for a refusal receipt, and 7 after a `stopped` line.

R2's other commands exit as follows:

| Command | Exit codes |
|---|---|
| `events` | 0 read; 4 a communication error; 5 refused, `capability_missing` included; 2 usage |
| `reply` | 0 accepted, or the original's receipt; 4 unknown, `reply_outcome_unknown` included: the reply may have reached Claude; 5 refused; 2 usage |
| `receipt` | 0 read, and with `--wait-for` the level reached; 6 the level not reached: in time, or ever (the receipt shows `not_delivered`); 4 communication error; 5 refused (`reply_not_found`); 2 usage |
| `retries` | 0; 2 a usage or configuration error, an unusable directory included |
| `skills` | 0 ok, or `match`; 1 `mismatch` or `shadowed` (`check`), or a refusal of `install` itself, printed `failed` (`skill_installation_conflict`, `invalid_source`, `version_unknown`, `invalid_installation`, `write_failed`); 2 usage; 4 communication error; 5 refused |

`propose` reports the last printed state of the request instead:

| Exit code | `propose` state |
|---|---|
| 0 | `applied`; a withdraw that left the request withdrawn |
| 1 | `failed` |
| 2 | usage or configuration error; no request was sent |
| 4 | `unknown`, or a communication error: the outcome is unknown |
| 5 | `denied`, `expired`, `stale`, `withdrawn`, `cancelled` or `cutoff_passed` |
| 6 | `pending` or `approved`: not final yet |

A request refused `stale_selection` exits 5, with no `stopped` line.

**`orbital-report`**, the worker's helper (also `python3 -m orbital_core.bridges.worker`), runs in the worker sandbox from a task's commands. It prints one JSON object per line:

| Command | Reports | Options |
|---|---|---|
| `whoami` | Nothing: the capability's task and time left | — |
| `skill-loaded` | `skill_loaded`, the skill revision the worker loaded | `--skill NAME`, `--revision REV`, `--install-id ID` |
| `milestone` | `milestone`, progress | `--activity A`, `--summary S`, `--changed PATH`, `--check NAME=OUTCOME`, `--next N` |
| `blocker` | `blocker` | `--activity A`, `--blocked-by B`, `--next N` |
| `question` | `question`; with `--wait`, then its reply, printed and acknowledged | `--text Q`, `--option O`, `--context C`, `--wait S` (never past the deadline) |
| `wait-reply` | Nothing: it waits again for the reply to a question, then prints and acknowledges it, as `question --wait` does | `--question EVENT_ID`, `--wait S` (default 100; 0 asks once) |
| `reply-used` | `reply_used`, the statement that a reply was used, and how | `--reply REPLY_ID`, `--summary S` |
| `handoff` | `handoff`, the evidence and the objective statement | `--summary S`, `--file PATH`, `--check NAME=OUTCOME`, and at most one of `--objective-met` or `--objective-unmet REASON` (neither: `not_stated`) |

`--changed`, `--check`, `--option` and `--file` may be repeated. Every command takes `--task ID` (default `ORBITAL_TASK_ID`) and `--event-id ID` (default a fresh one, printed first); `whoami` ignores both, and `wait-reply`, which creates no event, ignores `--event-id`. After exit 4, the same command again with `--event-id` and the id printed first can never become a second event.

| Exit code | `orbital-report` |
|---|---|
| 0 | The executor stored the report; for `question --wait` and `wait-reply`, the reply arrived |
| 1 | Refused: `{"refused": CODE, "message": …}` |
| 2 | Usage |
| 4 | Not confirmed: the executor did not answer, answered with a server error, or the command carries no capability (`no_capability`) |
| 6 | No reply before the wait or the task's deadline ended |

**`orbital-control`**, on the host, gains four commands, each with `--json`:

| Command | Purpose |
|---|---|
| `events TASK_ID [--after SEQ] [--follow]` | A task's events, read through the host. `--follow` reads on, each read waiting up to 2 s, until the task's events end |
| `receipt TASK_ID REPLY_ID` | A reply's receipt; never the reply's text |
| `executor` | The executor link, the outbox's capacity, the capacity grants, and each task's reports, received and taken in |
| `skills enroll PATH` | Enrol an external worker-skill installation in the launch sandbox, which the launcher hashes; the launcher must run with `ORBITAL_WORKER_SKILL_SCOPE=external` |

They exit as R1a's commands do ([sessions.md](sessions.md#orbital-control)): 0 success, 1 a failure or refusal (a malformed id, a negative `--after` or a relative `PATH` included), 2 a usage or configuration error, 130 interrupted.

## Python API

```python
from orbital_core.bridges import BridgeClient, ClientConfig, ReceiptLevel, ReplyRequest, SessionClient, TaskOutcome, TaskStatus

client = SessionClient(ClientConfig.from_session_env())   # the coordinator credential's file
client.capabilities(*needed)                              # None, or an ErrorDetail
client.delegate(submission)                               # a TaskOutcome: a record, or an error
client.task(task_id, max_wait_seconds=0.0)                # 0 = one read
client.events(task_id, after=0, limit=100, wait=0.0)      # an EventPage, or an ErrorDetail
client.follow_events(task_id, report, after=0, until_settled=False, max_wait_seconds=25)
client.reply(task_id, ReplyRequest(reply_id, question_event_id, body))   # a ReplyOutcome
client.receipt(task_id, reply_id, wait=0.0)               # a ReplyReceipt, or an ErrorDetail
client.wait_receipt(task_id, reply_id, ReceiptLevel.ACKNOWLEDGED, max_wait_seconds=25)
client.skill_installations(); client.register_skill(submission)
client.selection(); client.sessions(); client.transitions(after=0, limit=100)
client.propose(submission); client.request(request_id); client.withdraw(request_id, body)

v1 = BridgeClient(ClientConfig.from_env())                # R1's key, ORBITAL_BRIDGE_KEY
v1.submit(prompt, execution_timeout_seconds=None)         # running, or a failure
v1.wait(task_id, max_wait_seconds=None)                   # 0 = one poll
v1.run(prompt, execution_timeout_seconds=None, max_wait_seconds=None)
v1.ping()                                                 # None, or an ErrorDetail
```

- `delegate` takes a `/v2/tasks` body (see [Interface v2](#interface-v2)). A `TaskOutcome` holds either the host's `record` (a `TaskRecord`) or an `error` that never came from a record; `outcome.status` and `outcome.settled` read either, and `outcome.to_dict()` is the line the CLI prints.
- `capabilities(*needed)` asks the host once per client. It answers `None` when the host offers R1a's interface and each capability named in `needed`, `capability_missing` when it does not, and the read's own error when the read fails; only a successful read is kept, so the next call asks again after a failure. `delegate` needs all four of R2's, `events` `events.v1`, `reply` and `receipt` `replies.v1`, and `skill_installations` and `register_skill` `skills.v1`.
- `delegate`, `reply` and `propose` first check their texts for the coordinator credential the client holds (`credential_refusal(what, *texts)`), and send nothing if they find it.
- `events` is one exchange, two after an expired cursor, when it reads again from the recovery cursor. `follow_events` reads on from its own cursor, calling `report` with every page that has events, until an actionable event (with `until_settled`, the task's settlement), the end of the task's events or `max_wait_seconds`. It returns an `EventFollow`: `task_id`, `page`, `next_after`, `actionable`, `gaps`, `error` and `host_instances`.
- `reply` returns a `ReplyOutcome`: the `receipt`, with the `reply` `event` when this call had the reply accepted, or an `error`, refined by `reason`. A `ReplyRequest` also takes `engagement_id`, `thread_hint` and `attested`.
- `receipt` reads once, the host waiting up to `wait` (at most 25 s). `wait_receipt` reads until the receipt shows that level itself, until it can no longer show it, or until `max_wait_seconds`. It returns a `ReceiptWait`: `task_id`, `reply_id`, `receipt`, `reached` and `error`.
- `register_skill` returns the answer and whether the registration is new.
- `SessionClient(config, retries=store)` takes a `RetryStore` (`orbital_core.bridges.client.retry_record`); a read that shows a task settled then deletes the task's retry record. The CLI's `delegate` writes the records.
- `None` selects the configured value. For `max_wait_seconds` that is `ClientConfig.max_wait_seconds` if it is set, and otherwise the execution timeout plus 60 s.
- These methods never raise for task, request, reply or communication outcomes. They raise `ValueError` only for invalid arguments, for example a blank prompt, an execution timeout below 1 s, a malformed task id or a negative wait.

The public names for R2's parts, all in `orbital_core.bridges`: `EventPage`, `TaskEvent`, `EventKind`, `EventClass` and `EventOrigin` for events; `ReplyRequest`, `ReplyReceipt`, `ReceiptLevel`, `ReplyOutcome`, `ReceiptWait` and `EventFollow` for replies and reads; and `ExecutionMode`, `ExecutorReport`, `WorkerClaims`, `ObjectiveStatement`, `ReportsState`, `TerminationState` and `WorkerSkillMode` for the record. `Capabilities` names what a host offers.

`BridgeServer(ServerConfig.from_env())` is the executor that `orbital-bridge serve` runs; it is not a task server any more.

## Deployment

`orbital_core` never creates, configures or inspects Docker Sandboxes. R1a runs in four places, the host and three sandboxes; [sessions.md](sessions.md) gives every step, which you run. R2 adds no place and no port; [delegation.md](delegation.md#setting-up) gives its steps. For the bridge itself:

- **Codex sandbox.** Point the client at the host's gateway: `ORBITAL_BRIDGE_URL=http://host.docker.internal:8765`, allowed in the sandbox's network policy as `localhost:8765`. Put the coordinator credential where `ORBITAL_BRIDGE_CREDENTIAL_PATH` names it, and set `ORBITAL_CODEX_THREAD_ID` to thread C's id. From R2, install the coordinator skill with `orbital-bridge skills install --agent codex --scope repository`: a Codex CLI session does not load the default engagement scope ([delegation.md](delegation.md#installing-the-coordinator-skill)).
- **Worker sandbox.** Start `orbital-bridge serve` from a plain shell, with the executor key entered in that shell, after `orbital-bridge serve --check` reports the worker profile holds. Publish its ports `8775` (the host's link) and `8776` (the exec service) on the host's loopback. The worker socket is a Unix socket inside the sandbox: never publish it. The executor writes `orbital-report` into `<executor state>/bin` itself.
- **Host.** From R2, the host reads the executor's progress stream at the executor link's address; set `ORBITAL_EXECUTOR_PROGRESS_URL` only when you publish that stream elsewhere. Leave room for the event store, and set the `ORBITAL_EVENT_*` bounds the same way as the executor's ([delegation.md](delegation.md#what-each-place-needs)).
- **R1's client** works unchanged against a compatibility engagement: `ORBITAL_BRIDGE_KEY` is that engagement's coordinator credential, and `orbital-bridge ping` checks the round trip.
- **R1's own deployment**, two sandboxes with Claude Code run by `orbital-bridge serve`, is valid only for R1's unchanged code at commit `1ce58b8`, which your re-test of [plans/R1-fix.md](../plans/R1-fix.md) uses. Its steps are in this document as it stands at that commit (`git show 1ce58b8:docs/bridges.md`, section "Deployment across two Docker Sandboxes"), and its acceptance steps D-1 … D-9 are in [plans/R1.md](../plans/R1.md), section 16.

## Usage notes for the Codex side

These notes can be pasted into the instructions of an agent that drives the bridge. The `orbital-coordinator` skill carries the full set, with its table of next actions ([delegation.md](delegation.md#what-the-coordinator-does-next)):

```
Give Claude Code a task in the selected session:
  orbital-bridge delegate --print-delimiter       # a fresh delimiter, task id and selection
  orbital-bridge delegate --task-id T --session S --revision N --max-wait 0 - --heredoc <<'D'
  <the brief>
  D
  (use the task id, session and revision it printed; D is the delimiter it printed.
   With the orbital-coordinator skill, add --skill-revision REV --skill-install-id ID.)
The command prints NDJSON: the task id first, then the record; read "status".
- succeeded: Claude Code reported that it finished. "response" is its final message.
  Read it to judge whether the task was really accomplished; the bridge does not check.
- failed / timed_out / rejected: read error.code and error.message.
- a "stopped" line (exit 7): the selection moved on, and nothing ran. Stop and ask the
  operator what to do with the brief.
- a "deferred" line (exit 0): the task waits for room for its reports; it starts by itself.
- communication_error: the outcome is unknown. The task may still be running. Read it:
    orbital-bridge task T
  Only if that answers unknown_task, send the same command again once, with --resend.
- running: not finished yet. Follow its events, then read it:
    orbital-bridge events T --after 0 --follow --max-wait 25
    (run it again from the summary's next_after while the task has not settled, while
     its reports_state is pending, or while a read printed events)
    orbital-bridge task T                         # or wait for it: --max-wait 600
Answer a question (an event of kind "question") within the authority you were given:
  orbital-bridge reply --print-delimiter          # a fresh delimiter and reply id
  orbital-bridge reply T --question EVENT_ID --reply-id R - --heredoc <<'D'
  <the reply>
  D
  orbital-bridge receipt T R --wait-for acknowledged
  (reply exit 4: send the same command again, once. If it exits 4 again, or the code is
   reply_outcome_unknown, report that the reply may have reached Claude and send nothing
   more. task_settled: the task ended first, and a follow-up, delegate --follow-up-of T,
   carries its work on.)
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
| `rejected` / `capability_missing` | The URL reaches an R1 server, not the host service; or, from R2, a host that lacks a capability the command needs (`delegate` needs `events.v1`, `replies.v1`, `worker_reports.v1` and `skills.v1`). |
| `rejected` / `attestation_missing` or `codex_thread_mismatch` | The command did not come from thread C's model through the relay, or `ORBITAL_CODEX_THREAD_ID` names another thread. |
| `rejected` / `stale_selection` | The selection changed since the command was written, and nothing ran. `delegate` prints a `stopped` line naming the authorized and the current selection, and exits 7; `propose` exits 5. Read the selection (`orbital-bridge selection`), and ask the operator before writing the command again. |
| `rejected` / `server_busy` | A task is running, or a change is under way; the `reason` says which. Wait for it to settle. With the reason `report_capacity`, a task waits deferred: no new task until it is dispatched or closed. |
| `rejected` / `no_selection` or `selection_held` | No session is selected, or a hold is open: the operator must act (`orbital-control status`). |
| `communication_error` / `unknown_task` | The task id is not the host's, or, on `/v1/`, its result is no longer kept. Inspect before re-running work with side effects. |
| `communication_error` / `outcome_unknown` | The host cannot establish what happened to the task; the operator resolves the hold (`orbital-control recover list`). |
| `failed` / `claude_error` | Claude Code reported an error. The message gives `terminal_reason`, `api_error_status` and Claude's explanation, for example an unknown model. |
| `running` / `wait_deadline_reached` (exit 6) | The task has not finished. Continue with `orbital-bridge task <task_id>`. |
| A `deferred` line (exit 0) | The task is admitted but waits for room for its reports: `report_capacity` (`waiting_on` names the tasks whose unfinished reports hold it), `store_physical` (the host's store is over its physical limit, or its volume below the free-space floor) or `outbox_capacity` (the executor's outbox). It starts by itself. An ordinary task deferred longer than `ORBITAL_DEFERRED_TASK_MAX_SECONDS` (900 s) closes `not_started`. |
| `rejected` / `resend_mismatch` (exit 2) | `delegate --resend` found no retry record for the task, or the command, brief or destination differs from it. Nothing was sent. |
| `rejected` / `resend_stale` (exit 7) | The task's retry record is marked after `stale_selection`: a resend never retargets. Ask the operator. |
| `rejected` / `payload_contains_credential` | The brief, purpose or reply contains a credential ORBITAL holds. Remove it and send the text again under a fresh id (`--print-delimiter` gives one): a refused task or request reads as this refusal for 24 hours, and a refused task's retry record refuses another brief under its id (`task_id_conflict`). |
| `rejected` / `follow_up_not_settled` | `--follow-up-of` names a task that has not settled, or none of this engagement. |
| `rejected` / `task_settled` (from `reply`) | The task ended before the reply reached it, and the reply is delivered nowhere. Carry the work on with `orbital-bridge delegate --follow-up-of TASK`. |
| `rejected` / `question_answered` or `question_not_found` | The question already has a reply, or the task asked no such question. |
| `reply_outcome_unknown` (`reply`, exit 4) | The host cannot tell whether the reply reached Claude. Send nothing more for that question. |
| `rejected` / `storage_unavailable` (from `reply`) | The host's store cannot be written, or its volume is below the free-space floor (`ORBITAL_STORE_FREE_SPACE_MIN`). `orbital-control status` shows the store's condition and any process holding its files open. |
| `rejected` / `cursor_expired` | The task's events below the cursor are gone, as after its tombstone. `orbital-bridge events` reads again from `earliest_retained_seq` by itself, and fails only if that read is refused too. |
| `rejected` / `too_many_waiters` | The gateway has no place for the request (16 in progress, 12 for requests other than submissions, replies, and task and selection reads), or this credential already has `ORBITAL_EVENT_MAX_WAITERS` waiting event reads. Read again later. |
| `receipt` exits 6 | The level was not reached within `--max-wait`. Read the receipt again after the next events; when it shows `not_delivered`, the reply never reached Claude, for the reason it gives, and reading again changes nothing. |
| `skills check` ends `mismatch` or `shadowed` (exit 1) | The copy carrying the install id differs from the host's registration, or another copy of the same name could load. The check is advisory. |
| `skills install` refused `skill_installation_conflict` (exit 1) | The directory holds another engagement's installation, or files that are not one. Add `--replace` only to overwrite it. |
| `orbital-control skills enroll` refused `skill_installation_conflict` / `scope_not_external` | The launcher does not run with `ORBITAL_WORKER_SKILL_SCOPE=external`. |
| `failed` / `skill_files_changed` | The worker skill's files no longer match the entries registered for them; or the session's activation, its skill binding or your decision does not match the engagement's current worker-skill installation, which a new decision selecting the session corrects. Either way the launch stopped ([delegation.md](delegation.md#the-worker-skill)). |
| `orbital-report` exits 4 with `no_capability` | The command carries no capability: the task was delegated with `--no-worker-reports`, or the command started while the task could not report. |
| `orbital-report` exits 1 with `wrong_turn` or `capability_expired` | The report came from a process that outlived the command that started it (`wrong_turn` while the task may still report), or after the task's reporting closed. |
| A task's `reports_state` is `incomplete` | Reports may be missing: `cut_off`, `executor_restarted` or `final_sequence_missing`. The claims are provisional; the outcome stands. |
