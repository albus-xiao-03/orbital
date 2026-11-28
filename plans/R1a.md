# R1a Implementation Plan — engagement binding and Claude session continuity

> **Status:** Revision 1, for your review. Nothing is implemented. Implementation starts only after you approve this plan and record the decisions in §5.3 and the permissions in §3.2.
> **Implements:** `specs/R1a.md` (R1a-01 … R1a-08, acceptance R1a-A1 … R1a-A7) · **Builds on:** R1 as implemented in `orbital_core.bridges` at `1ce58b8` · **Governed by:** `CONSTRICTION.md`, which overrides this plan, every decision in it and every permission recorded in it.
> **Branch:** `dev/advance` · **Prepared:** 2026-11-28
> **Plan family:** `plans/R1a.md` → `plans/R2.md` → `plans/R3.md` → `plans/R4.md`, implemented in that order. Each plan stands on its own. §16 lists what this plan leaves ready for the later ones, so that they extend it rather than rework it.
> **Words used:** *bridge server* is the Claude-side process `orbital-bridge serve`; *coordinating agent* is Codex, which the specifications call the coordinator; *operator* is you.

## Contents

1. [Summary](#1-summary)
2. [Starting point](#2-starting-point)
3. [Compliance with `CONSTRICTION.md` and verification permissions](#3-compliance-with-constrictionmd-and-verification-permissions)
4. [Requirements traceability](#4-requirements-traceability)
5. [Architecture and decisions](#5-architecture-and-decisions)
6. [Domain model and status semantics](#6-domain-model-and-status-semantics)
7. [Interfaces](#7-interfaces)
8. [Bridge server behaviour](#8-bridge-server-behaviour)
9. [Package layout](#9-package-layout)
10. [Implementation phases and commit plan](#10-implementation-phases-and-commit-plan)
11. [Verification plan](#11-verification-plan)
12. [Deployment changes for your sandboxes](#12-deployment-changes-for-your-sandboxes)
13. [Risks and assumptions](#13-risks-and-assumptions)
14. [Out of scope](#14-out-of-scope)
15. [Definition of done](#15-definition-of-done)
16. [Forward compatibility with R2, R3 and R4](#16-forward-compatibility-with-r2-r3-and-r4)
17. [Revision history](#17-revision-history)

---

## 1. Summary

R1 starts a fresh Claude Code session for every task: the task id doubles as the session id. R1a turns the bridge server into the keeper of one **engagement**: one bound Codex thread and one selected Claude conversation, in which ordinary tasks continue. Every change of conversation is decided by you, and only by you.

- **Engagement.** `orbital-control engagement create --codex-thread <C>` records a stable engagement id, the Codex thread it belongs to (or none, for CLI-only use) and the Claude working directory. The record lives in the Claude sandbox, survives restarts and reconnects, and is the only engagement the bridge server serves.
- **Tasks are not sessions.** Each task keeps its own UUID for results, retries and timeouts. It runs as a turn of the selected session: `claude -p --resume <session>`, or `--session-id <new session>` for the first turn of a fresh one. The bridge server checks the session id Claude reports at start and at the end, records the dispatch evidence, and fails the task visibly on a mismatch.
- **Your authority, signed.** Codex can only *propose* a create-and-select or a switch (a return is a switch). You decide with `orbital-control`, run on your host, outside both agent sandboxes. Every decision, creating and closing the engagement included, is a document you sign with your own SSH Ed25519 key (`ssh-keygen -Y sign`). The bridge server verifies it against the allowed signers it loaded at start and holds **no secret that can sign anything**; `orbital-control verify` re-checks every recorded decision on your host against your own copy of the trusted keys, so a trust file or store altered inside the Claude sandbox is detected. Requests to the operator listener are also authenticated with a separate operator transport key, which Codex never holds and which no child process of the bridge server ever receives.
- **Applied once.** A decision names the engagement, the operation, the expected current session and selection revision, and the target. It must match its request, which must still match the current selection. It is consumed once. Denial, expiry, staleness and replay change nothing. A switch approved while Claude works waits until the work is over; it never cancels it.
- **One working root.** Every path that can start Claude (R1 `submit`, the new `delegate`, session creation, recovery) goes through one execution slot. Processes left running by a task are tracked by a marker in their environment and must end before another session starts. A per-user lock stops a second bridge server, and `claude -p` runs that this server did not start are detected and hold all work.
- **Recovery.** The binding, the revision, requests, signed decisions and per-task dispatch records are kept in SQLite (standard library). After a restart or a crash the bridge server reconciles before admitting new work, verifies every recorded decision's signature, and holds conflicting work when it cannot establish what happened. It never creates or selects a session by itself, and never adds a turn to recover a result.
- **Published selection.** `GET /v2/selection` returns the active Codex thread, Claude session, revision, working state, pending request, holds and last transition; `GET /v2/transitions` returns the ordered history. Every task record carries its session and revision. R3 and R4 follow this record.
- **R1 unchanged on the wire.** The v1 payloads, signing, results, exit codes and commands stay as they are. A v1 `submit` goes to the bound selection, or is rejected when that is not safe. Session operations use a separate `/v2/` interface, discovered through `GET /v2/capabilities`.
- **Verification.** A temporary harness with a fake Claude Code covers every rule, including adversarial attempts at self-approval. Live Claude runs need your authorization (§3.2, at most 19). Codex is never logged in here: the live Codex parts of R1a-A1 … A7 are yours to run (§11.5).

---

## 2. Starting point

### 2.1 Project state on 2026-11-28

| Item | State |
|---|---|
| R1 | Implemented in `orbital_core` (46 modules including `orbital_core/__init__.py`; standard library only). Fix round 1 done. Your targeted dual-sandbox re-test (A-1 D-9, A-2 D-7, A-3 D-2) is still pending. |
| Relocation | Done and verified: `orbital_core/`, import package `orbital_core`, distribution `orbital`, command `orbital-bridge` (`qas/R1-relocation.md`). |
| Branch | `dev/advance`, clone-mode sandbox, 102 local commits not pushed. You fetch them with `git fetch sandbox-orbital.lab`. |
| Environment | `.venv` (Python 3.14.10, SQLite 3.46.1) with ruff 0.17.6, mypy 2.4.1, pytest 9.2.0; uv Python 3.11.18 and 3.12.16 (SQLite 3.54.1); OpenSSL 3.5.9; OpenSSH 10.0; Claude Code 2.1.332; Codex CLI 0.172.0, **not logged in**. |
| Temporary harnesses | `.tmp/relocation-verify/` (346 R1 tests, fake Claude). R1a gets its own under `.tmp/r1a/`. |

### 2.2 What R1 does today that R1a changes

Line numbers are those of `1ce58b8`. They match the ranges the spec cites for `e005938`, which was not consulted.

| Behaviour | Where | Consequence for R1a |
|---|---|---|
| The client creates a fresh UUID per task | `client/bridge_client.py:62` | Kept: the task id stays the client's. It is no longer a session id. |
| The executor passes the task id to `--session-id` | `executor/utils/claude_code_executor.py:38-43`, `executor/claude_code_executor.py:67` | Replaced: the session id comes from the selection; `--resume` continues it. |
| `--resume`, `--continue` and `--session-id` are refused in `claude_args` | `server/server_config.py:40-50` | Kept and widened: the bridge server alone sets session flags (§8.5). |
| The registry is in memory; `admit` rejects a second task while one runs | `server/task_registry.py:45-72` | Records become persistent. The single-slot rule moves to the session controller, which also covers creation, leftovers and recovery. |
| One worker per server; a crash orphans the Claude process; descendants are tracked only in memory and terminated only on timeout or cancellation | `server/task_supervisor.py:33-81`; `executor/process_runner.py`; `plans/R1.md` §10 | Dispatch records persist; each run carries a marker in its environment; restart reconciles orphans and leftovers (§8.5, §8.6). |
| The v1 health body must equal `{"service": "orbital-bridge", "protocol_version": "1"}` exactly | `client/utils/bridge_client.py:112-121` | The health route stays byte-for-byte; discovery is a new route. |
| Error codes and result keys are decoded strictly by v1 clients | `models/error_code.py`, `models/task_result.py:86` | v1 routes never carry a new code or key (§7.5). |
| Authentication: one key, protocol header `1`; every response carries `Connection: close` | `auth/utils.py:11`, `auth/message_authenticator.py:117`; `server/request_handler.py` | Unchanged for the bridge listener. The shared request base gains a per-listener connection policy for later listeners (§16). |

### 2.3 Facts established while planning

No provider account was used. Claude Code was asked only for `--version` and `--help`, which make no API call. Codex was not run: its offline JSON schema (generated on 2026-11-28 and kept in `.tmp/setup-20261128/`) and the strings of the installed binary were read. Two local mechanisms were tried in `.tmp/plans-20261128/checks/`.

| Fact | Source | Use in this plan | Confirmed by |
|---|---|---|---|
| Claude Code 2.1.332 has `-r/--resume <id>`, `--session-id <uuid>`, `--fork-session`, `--output-format stream-json` (with `--verbose`), `--input-format stream-json`, `--no-session-persistence`, `--bg`, `--worktree`, `--remote-control`, `--settings` | `claude --help` | Dispatch by exact id (§8.2); deny-list (§8.5) | Phase F |
| Transcripts are JSONL files under `~/.claude/projects/<cwd with every non-alphanumeric character replaced by ->/<session>.jsonl`. User records carry `sessionId`, `promptId`, `turnPromptId`, `turnPosition`, `isSidechain`, `entrypoint` (`sdk-cli` for `-p`); `queue-operation` records mark enqueue and dequeue | The transcripts of the 5 authorized runs of 2026-11-28 | Read-only evidence for adoption and reconciliation, never authoritative alone (§8.6) | Phase F |
| Codex thread ids are UUIDv7; threads carry `parentThreadId` for subagents | Offline app-server schema, 0.172.0 | Validation of the bound thread id (§6) | — |
| The string `CODEX_THREAD_ID` occurs in the Codex 0.172.0 binary, next to `CODEX_TOOL_CALL_ID` | Static inspection of the installed binary | The client reads the thread id from it when present (§7.7) | You (§11.5 S-0) |
| `ssh-keygen -Y sign -n <namespace>` signs standard input; `-Y verify -f <allowed signers> -I <principal> -n <namespace>` accepts it, and refuses changed content or another namespace (exit 255) | Local check, OpenSSH 10.0 | Signed decisions (D2) | Done |
| An allowed-signers line with `valid-before=` stops accepting signatures verified after that time, while `-Y verify -O verify-time=<time>` still accepts the same key's earlier signatures | Local check, OpenSSH 10.0 | Revocation and rotation without invalidating past decisions (D2, §8.6) | Done |
| After `prctl(PR_SET_DUMPABLE, 0)`, another process of the same user gets `PermissionError` reading `/proc/<pid>/environ`; `cmdline` stays readable; root is not stopped | Local check, Python 3 | Hardening of the bridge server (D18) | Done |

---

## 3. Compliance with `CONSTRICTION.md` and verification permissions

### 3.1 How the plan complies

| Rule | How |
|---|---|
| Layout | All code goes into `orbital_core/bridges/` (§9). No `src/`, no wrapper directories. No Swift in R1a. |
| Git commands | Only `git add`, `git commit`, `git var GIT_AUTHOR_IDENT` (to check the identity before committing), read-only `git log`/`git show`/`git diff`/`git status`, and `git archive` of a commit of this branch (§11.2). Never `config`, `push`, `branch`, `checkout`, `switch`; `reset` only with your explicit permission. No other branch is consulted. |
| Commits | One file and one whole-file operation per commit: `add:`, `change:`, `remove:`. Code and documentation never share a commit; each functional implementation is committed on its own (§10). |
| Implementation structure | One component per file; static helpers in the component's `utils.py` (or `utils/` with one module per owning file); host-side Python only. |
| Tests | Every harness is temporary, under `.tmp/r1a/`, never committed and never deleted. No permanent suite unless you ask for one. Reports name exactly what ran (§11.7). |
| Temporary files | Only under `.tmp/r1a/`. Nothing in `/tmp` or the session scratchpad. Nothing removed. The bridge server's own run-time state (its database, its lock file, and the prompt files it removes after settling a task) is program state, not a temporary file of mine. |
| Conflicts | If a step needs a prohibited operation, I stop it and report; no workaround. |

### 3.2 Verification permissions requested

The R1 permissions were scoped to R1, and the 5 runs authorized for the relocation are used up. Nothing below is assumed.

| # | Subject | Request | If declined |
|---|---|---|---|
| P1 | Your Claude account | Bounded live `claude` runs in this sandbox: **at most 9** in Phase F and **at most 10** in Stage R (§11.1). Minimal prompts in scratch workdirs under `.tmp/r1a/`. Credentials are never read, printed or copied. | Phase F and Stage R are skipped. The contract assumptions are then confirmed only by your acceptance run, and §11.6 reports them as unverified. |
| P2 | Codex CLI | Offline use only, as approved on 2026-11-28: reading the installed files, `codex --help`, `codex app-server generate-json-schema`. No login, no OpenAI account, no live run. | — |
| P3 | Live Codex verification | Done by you, in your Codex sandbox (§11.5). I prepare the procedure and the evidence list. | — |
| P4 | Host-level sandbox operations and your host | Done by you only (publishing ports, policy, the operator's Python and SSH key on your host). I never run `sbx` or `docker`. | — |

---

## 4. Requirements traceability

### 4.1 Requirements

| Req | Short form | Design element | Verified by |
|---|---|---|---|
| R1a-01 | Stable engagement; bind Codex thread and selected Claude root; operator starts or selects the first session; Codex's first creation uses the same path; reattach recovers the binding; no workaround through another engagement or client | `Engagement` record; `orbital-control engagement create`, `select`, `create`; Codex thread check on every v2 request; one open engagement per scope (§6.1, §8.1) | UT-ENG; IT-01a, IT-02, IT-07; S-1, S-7 |
| R1a-02 | Distinct task id; ordinary tasks as turns of the selected session by verified provider id; record task, session, Codex thread, dispatch evidence; resume across CLI processes; fail visibly on mismatch; exact identity even if a newer conversation exists | `--session-id`/`--resume` dispatch; stream-json `init` and `result` session checks; persisted dispatch record (§8.2) | Phase F F-1 … F-5; UT-DISP; IT-01; L-1; S-1 |
| R1a-03 | Operator-only interface; Codex requests create-and-select or switch; show current, target, purpose, next input; one decision covers create plus immediate selection; each later switch separately; continuing needs no approval; nothing else grants consent | Operator listener and transport key; signed decisions; `orbital-bridge propose`; `orbital-control show/approve/deny` (§5.1, §7.3, §8.3) | UT-DEC; IT-02, IT-03; S-2, S-3 |
| R1a-04 | Bind the decision; consume once; denial, expiry, stale and replay change nothing; serialize; commit only when old idle and target verified; retain last confirmed selection on failure or doubt; no double creation; fresh session starts from the brief; return restores history | Decision = request = current; one-use decision ids; deferred application; activation verified by the `init` event; session id allocated and persisted before launch (§8.3, §8.4) | UT-DEC, UT-SEL; IT-02 … IT-06; L-2, L-3; S-2, S-3, S-5 |
| R1a-05 | One executing top-level Claude session across every path; defer transitions until quiescent; approval does not cancel work; idle sessions use no slot; subagents belong to their parent; old-root work resolved first; forks are creations | One execution slot; dispatch marker and leftover scan; foreign-run scan; deny-list of session-changing flags (§8.5) | UT-SLOT; IT-04, IT-05; L-4; S-4 |
| R1a-06 | Persist binding, revision, decisions, dispatch info; exclude a second server; reconcile after restart and crash; report and hold on doubt; nothing creates or selects silently; never a second turn to recover | SQLite store; per-user lock; startup reconciliation with signature verification; holds and `orbital-control recover` (§8.6) | UT-REC; IT-05, IT-08; L-5, L-6; S-5 |
| R1a-07 | Versioned query of the active state; ordered transitions; stamped work; stale requests rejected; history browsing leaves the selection alone | `GET /v2/selection`, `/v2/transitions`, `/v2/sessions`; stamps on every task record; revision checks on tasks, requests and decisions (§7.2, §7.4) | UT-SNAP; IT-06; S-6 |
| R1a-08 | Strict v1 kept; separate versioned interface; legacy submit routed only to the bound selection or rejected; old clients cannot change sessions; discovery before dispatch on old servers; no invented Codex thread; network-only model | v1 routes unchanged; `/v2/capabilities`; v1 routing and code mapping; the engagement's legacy policy; client pre-check (§7.1, §7.5) | V1-REG; IT-06, IT-07; SA-1a; S-6, S-7 |

### 4.2 Acceptance

| ID | Evidence planned here | Needs your run |
|---|---|---|
| R1a-A1 | IT-01 (fixture memory), L-1 (real recall) | S-1 with real Codex thread C |
| R1a-A2 | IT-02, L-2 | S-2 |
| R1a-A3 | IT-03 (including adversarial self-approval), L-3 | S-3 (Codex and Claude both attempting it) |
| R1a-A4 | IT-04, L-4 | S-4 |
| R1a-A5 | IT-05, L-5, L-6 | S-5 |
| R1a-A6 | IT-06 (old server from `git archive 1ce58b8`) | S-6 |
| R1a-A7 | IT-07 (fixture thread ids, labelled as such) | **S-7 only**: it needs live Codex |

---

## 5. Architecture and decisions

### 5.1 Topology (with the recommended D2-A and D3-A)

```
Your host (outside both sandboxes)
  orbital-control  ── operator transport key (HMAC) · your SSH key (signs) · your trusted signers (verifies)
        │  http://127.0.0.1:8766  (a port you publish on the host loopback only)
        ▼
Codex sandbox                                         Claude sandbox
  Codex CLI, thread C                                   orbital-bridge serve  (the bridge server, non-dumpable)
    shell tool: orbital-bridge delegate / propose / …     ├─ bridge listener   0.0.0.0:8765   bridge key
      CODEX_THREAD_ID=C (read, never invented)            │    /v1/* (R1, unchanged)   /v2/* (sessions)
        │  HTTP + HMAC (bridge key), via the proxy         ├─ operator listener 0.0.0.0:8766   operator transport key
        └──────── host.docker.internal:8765 ──────────────▶│    reads; /v2/operator/* (decisions verified with
                                                          │    ssh-keygen -Y verify against the allowed signers)
                                                          ├─ SessionController (one lock, one execution slot)
                                                          ├─ store  ~/.local/state/orbital/bridge/bridge.sqlite3
                                                          ├─ lock   /tmp/orbital-bridge-<uid>.lock
                                                          └─ ClaudeCodeExecutor
                                                               claude -p --output-format stream-json --verbose
                                                                      --resume <S> | --session-id <new S>
                                                               env: no ORBITAL_* key; ORBITAL_DISPATCH_ID=<task>
```

- The Codex sandbox reaches only the published bridge port, as in R1; its network policy never allows 8766. The operator port is published only to your host's loopback.
- The bridge server holds the bridge key and the operator **transport** key, as R1 holds its key, and removes both from its own environment once loaded. It never holds a key that can sign a decision. It makes itself non-dumpable at start, so Claude's tools, running as the same user, cannot read its memory, and every process it starts (Claude Code, `ssh-keygen`, `claude --version`) gets an environment without any `ORBITAL_*` key.

### 5.2 Main sequences

**Ordinary task (R1a-02).** `delegate` reads `/v2/selection` (engagement E, session A, revision n), then posts `/v2/tasks` with `expected_session_id = A` and `expected_selection_revision = n`. The bridge server checks E, the Codex thread, A and n, takes the slot, persists the dispatch record, launches `claude --resume A`, verifies `init.session_id == A`, and settles on the final `result` (whose `session_id` must also be A). Codex polls `/v2/tasks/<id>`.

**Create and select (R1a-03/04).** `propose create --purpose … --brief-file …` creates a pending request bound to (E, A, n). You run `orbital-control show <id>`, then `approve <id>`, which signs the decision on your host. The bridge server verifies the signature and that decision, request and current selection agree; it allocates B and persists it with the decision; once A is quiescent it launches the brief with `--session-id B`. When the `init` event reports B, it commits revision n+1 (A → B) and the brief runs on as B's first task. If no `init` arrives, A stays selected and the failure, or the doubt, is published.

**Return (R1a-03/04).** A return is a new `propose switch A`, decided and signed separately. On approval the bridge server verifies that A's history still exists and commits n+2 (B → A). The next task resumes A with A's own history.

### 5.3 Decisions

| # | Decision | Options | Recommendation | Your decision |
|---|---|---|---|---|
| D1 | Persistent store | **A:** SQLite (`sqlite3`, standard library; WAL, `synchronous=FULL`, one connection behind the controller's lock). **B:** JSON files with atomic rename. | **A.** Transactions make "persist, then launch" and "commit revision and record decision together" atomic. No dependency; R2 and R3 add tables through numbered migrations. | |
| D2 | What makes a decision yours | **A:** each decision (creating and closing the engagement, approvals, denials, changes you initiate, recovery resolutions) is a canonical JSON document signed with your SSH Ed25519 key through `ssh-keygen -Y sign -n orbital-decision@v1`. The bridge server verifies it with `ssh-keygen -Y verify` against the allowed-signers file it loaded at start (`ORBITAL_OPERATOR_SIGNERS`; its fingerprint is published), stores the signed bytes unchanged, and records the signer's principal as `decided_by`. On your host, `orbital-control verify` re-verifies every recorded decision against **your own copy** of the trusted keys and compares the fingerprints. The operator listener additionally requires the operator transport key on every request. **B:** the operator transport key alone. | **A.** The bridge server shares Claude's sandbox and user: with B, Claude's tools could approve by finding that key. With A, nothing in either sandbox can produce your signature. An agent that deliberately alters the allowed-signers file or the store inside its own sandbox can make the bridge server accept another key, and no design that runs in that sandbox can prevent it; `orbital-control verify` on your host detects every decision your trusted keys did not sign. One principal per person and device; revocation and rotation set `valid-before=` on a key's line, and past decisions are verified as of their `decided_at` (§8.6). Needs OpenSSH with `-Y` signing and `verify-time` (OpenSSH 10.0 here) in the Claude sandbox and where you run `orbital-control`; the bridge server checks at start. | |
| D3 | Where you run `orbital-control` | **A:** your host: Python ≥ 3.11, OpenSSH and a copy of the repository there; the bridge server's operator listener bound on all interfaces (`ORBITAL_OPERATOR_HOST=0.0.0.0`, needed for any published sandbox port) and published by you to the host loopback only. **B:** a third sandbox used only by you, with no agent in it, allowed to reach 8766. **C:** a terminal of yours inside the Claude sandbox, against `127.0.0.1:8766`. | **A.** It keeps your signing key out of both agent sandboxes, which D2-A needs; R3's host service later lives in the same place. C works only with D2-B and its limitation. | |
| D4 | Claude output format | **A:** `--output-format stream-json --verbose`; only the `init` and final `result` lines are kept. **B:** `--output-format json`; the id is verified only at the end. | **A.** The `init` line verifies the session at launch, so a new session is committed as soon as it exists, and a mismatch stops before work is attributed to it. The success rule on the final `result` object is R1's, unchanged. | |
| D5 | Prompt delivery | **A:** write the prompt to a private file in the state directory and give it to Claude as stdin. **B:** R1's pipe writer thread. | **A.** If the bridge server dies mid-write, a pipe hands Claude a truncated prompt; a file never does. | |
| D6 | A switch approved while Claude works | **A:** record the decision as *deferred*; refuse new dispatches until the work is quiescent, then apply it. **B:** reject the approval; you approve again later. | **A.** Both satisfy "reject or defer"; A keeps your decision and never cancels work. | |
| D7 | A v1 `submit` that cannot be routed safely (no selection, hold, pending transition, the engagement's policy) | **A:** verified `409 server_busy` with a message saying why. **B:** `400 invalid_request`. | **A.** `server_busy` is a v1 code meaning "not now", which is accurate; the request is not malformed. | |
| D8 | Execution scope | One bridge server per sandbox user: an exclusive `flock` on `/tmp/orbital-bridge-<uid>.lock`, a path derived only from the user id (opened without following links; refused if owned by another user), whatever `HOME` or state directory is configured. | As stated. It stops accidental double starts; a different user account is a different scope. | |
| D9 | Codex thread id on the client | `--codex-thread`, else `ORBITAL_CODEX_THREAD_ID`, else `CODEX_THREAD_ID`, else none. Never generated. | As stated. A missing id is sent as `null`, never invented (R1a-08). | |
| D10 | Engagement bootstrap | **A:** you create the engagement with `--codex-thread C` (from Codex's `/status`, or `printenv CODEX_THREAD_ID` in Codex), or `--no-codex-thread` for CLI-only use. **B:** the first Codex request claims an unbound engagement, pending your approval. | **A.** Explicit and simple; no agent can initiate an engagement. | |
| D11 | Codex subagent threads | Only the bound top-level thread may submit or propose through `/v2/`; any other thread id (a Codex subagent's included) is rejected. | As stated, until live evidence (S-7) shows a need to accept subagent threads of C. | |
| D12 | Your pending R1 re-test | **A:** run it on the current R1 code before R1a code lands. **B:** fold it into R1a acceptance. | **A.** R1a deliberately changes v1 behaviour that R1's procedure expects: a v1 `submit` needs a bound selection, and after a restart D-9c returns the persisted record instead of `unknown_task`. | |
| D13 | Pending request expiry | Default 900 s, `ORBITAL_SESSION_REQUEST_TTL` | 900 s | |
| D14 | `/v2/` message decoding | **A:** strict on required keys and types, but unknown keys are ignored. **B:** strict, as v1. | **A** for `/v2/` only, so that R2 and R3 can add fields without breaking R1a clients. `/v1/` stays fully strict. | |
| D15 | Response bodies retained | Records are kept for the engagement; the response text of all but the 100 most recent finished tasks is pruned (`ORBITAL_BRIDGE_RETAINED_TASKS`). | As stated: R1's retention, now across restarts. | |
| D16 | v1 submissions on a thread-bound engagement | **A:** `route` (default): routed to the selection, recorded with Codex thread `null`. **B:** `reject`: refused with `409 server_busy`. Chosen per engagement (`engagement create --legacy-submissions route\|reject`). | **A** as the default, because R1a-08 and R2-A4 expect legacy routing; choose B when you want only thread-bound `delegate` to reach the session. v1 requests carry no thread identity, so any key holder can use them (R1's trust model). | |
| D17 | Processes left running after a task | The run's descendants carry `ORBITAL_DISPATCH_ID`. If any outlive the Claude process, the session is `draining`: further tasks in the same session are admitted (same root), but no transition applies until they exit. While a transition waits on them, a `leftover_running` hold lists them, and you can resolve it `--as terminate`. | As stated | |
| D18 | Hardening of the bridge server | Non-dumpable at start (`prctl` through `ctypes`, Linux); keys never in argv and removed from its own environment once loaded; every subprocess it starts (Claude Code, `ssh-keygen`, `claude --version`) gets an explicit environment without any `ORBITAL_*` key | As stated | |

---

## 6. Domain model and status semantics

All new types are frozen dataclasses with strict construction and `to_dict()`/`from_dict()`, as in R1. Ids are canonical lowercase UUIDs. Engagement, request, decision and task ids are UUIDv4 generated by the side that creates them; Claude session ids are UUIDs (adopted sessions keep theirs); Codex thread ids are any canonical UUID (Codex uses v7).

### 6.1 Engagement, sessions and selection

| Type | Fields | Rules |
|---|---|---|
| `Engagement` | `engagement_id`, `codex_thread_id` (or null), `workdir`, `label`, `legacy_submissions` (`route`/`reject`), `created_at`, `closed_at`, the ids of the signed decisions that created and closed it | At most one open engagement per scope. `engagement create` while one is open is refused (`engagement_exists`). Creating and closing are signed decisions (§6.2), never automatic. |
| `ClaudeSession` | `session_id`, `origin` (`created` / `adopted`), `purpose`, `created_at`, `last_used_at`, `state` | `state` is `available`, `unavailable` (its history could not be resumed) or `uncertain` (an activation or dispatch whose outcome is unknown). |
| `SelectionSnapshot` | §7.4 | Version 1 of the published record. |
| `SelectionTransition` | `revision`, `from_session_id`, `to_session_id`, `kind`, `decision_id`, `committed_at` | `kind` ∈ `initial_select`, `initial_create`, `create`, `switch`, `return`. Revisions start at 1 and increase by exactly 1 per committed change. |

**Working states** (`WorkingState`), exactly one at a time:

| State | Meaning | New task admitted? | Transition applied? |
|---|---|---|---|
| `unbound` | No session selected yet | No (`no_selection`) | Yes |
| `idle` | Selected session; no task and no leftover process | Yes | Yes |
| `working` | A task runs in the selected session | No (`server_busy`) | Deferred (D6) |
| `draining` | The last task's Claude process ended, but processes it started still run (D17) | Yes, in the same session | Deferred until they end or are resolved |
| `activating` | A new session's first turn is running and its id is not yet verified | No (`server_busy`) | — |
| `transition_pending` | An approved transition waits for quiescence | No (`transition_pending`) | When quiescent |
| `held` | A hold that blocks work is open (§8.6); a `leftover_running` hold blocks only transitions and leaves the state `draining` | No (`selection_held`) | No |

### 6.2 Requests and decisions

| Type | Fields |
|---|---|
| `SessionRequest` | `request_id`, `engagement_id`, `codex_thread_id`, `kind` (`create_and_select` / `switch`), `purpose`, `target_session_id` (switch), `brief` and `first_task_id` and `execution_timeout_seconds` (create), `expected_session_id`, `expected_selection_revision`, `state`, `state_reason`, `created_at`, `expires_at`, `decided_at`, `new_session_id`, `applied_revision` |
| `OperatorDecision` | The signed `document` (kept byte for byte) and its `signature`; the fields read from the document: `decision_id`, `request_id` (null when you initiate the change), `engagement_id`, `operation` (`engagement_create`, `engagement_close`, `create_and_select`, `switch`, `select_existing`, `create`, `recover_resolve`), `verdict` (`approve` / `deny`), `target` (a session id, `fresh`, or a hold id), `expected_session_id`, `expected_selection_revision`, `brief_sha256` (for a create you initiate), `resolution` (for `recover_resolve`), the engagement settings (for `engagement_create`), `decided_by` (your principal), `decided_at`; then `outcome`, `outcome_reason`. Fields the bridge server does not know are ignored and kept, so a later requirement can add one (R4 adds a host challenge) without changing the bridge server. |

**Request states:** `pending` → `approved` (deferred or activating) → `applied` | `failed`; or `pending` → `denied` | `expired` | `stale`. Only `pending` can be decided. At most one request is pending per engagement (`request_pending`). When any transition commits, every other pending request becomes `stale`.

**A fresh session begins with the authorized brief.** The brief is the complete first prompt; whatever context Codex wants B to have must be in it. You see it in full before approving.

### 6.3 Tasks

`TaskRecord` (v2) is R1's `TaskResult` plus stamps: `engagement_id`, `claude_session_id`, `selection_revision`, `codex_thread_id`, `origin` (`v1_submit`, `delegate`, `session_create`, `operator_create`), `dispatch_state` (`admitted`, `launching`, `running`, `settled`), `session_verified`, `leftover_pids`, `accepted_at`, `settled_at`. The persisted dispatch record also holds the prompt's SHA-256, the size of the session's transcript before launch, the process id with its start time and the boot id, and the provider turn id found in the transcript (§8.2).

### 6.4 Status claims

R1's six statuses keep their claims (`plans/R1.md` §7). Two clarifications, both consistent with them:

- `running` may now describe a process started by an earlier bridge server instance that survived a crash: at the last check, that process was executing (§8.6).
- `failed` / `execution_interrupted` (new, v2): the bridge server stopped while the process ran; the process is confirmed gone; its result was not captured. Partial work may exist. Transcript evidence is quoted in the message but never turned into `succeeded`, because R1's success rule needs Claude Code's own result object.

### 6.5 New error codes

They appear only on `/v2/` routes. Each belongs to exactly one status, as in R1.

| Code | Status | HTTP | Meaning |
|---|---|---|---|
| `no_engagement` | `rejected` | 409 | No open engagement |
| `engagement_exists` | `rejected` | 409 | `engagement create` while one is open |
| `engagement_mismatch` | `rejected` | 409 | The request names another engagement |
| `codex_thread_mismatch` | `rejected` | 409 | The request's Codex thread is not the bound one |
| `no_selection` | `rejected` | 409 | No session is selected |
| `stale_selection` | `rejected` | 409 | The expected session or revision is no longer current |
| `selection_held` | `rejected` | 409 | A recovery hold blocks work |
| `transition_pending` | `rejected` | 409 | An approved transition waits to apply |
| `request_pending` | `rejected` | 409 | Another session request is already pending |
| `request_not_found` | `rejected` | 404 | Unknown request id |
| `request_not_pending` | `rejected` | 409 | Already decided, applied, expired or stale |
| `stale_decision` | `rejected` | 409 | The decision's expected session or revision no longer matches the request or the current selection |
| `decision_mismatch` | `rejected` | 400 | The decision's operation, target or engagement differs from the request |
| `decision_signature_invalid` | `rejected` | 403 | The signature does not verify for the named principal and namespace |
| `session_not_found` | `rejected` | 404 | Unknown session, or no history for it in this workdir |
| `capability_missing` | `rejected` | — | Client pre-check: the server lacks `sessions.v1`; nothing was sent |
| `session_unavailable` | `failed` | — | Claude could not resume the session's history |
| `session_mismatch` | `failed` | — | Claude reported a different session id |
| `execution_interrupted` | `failed` | — | §6.4 |

---

## 7. Interfaces

### 7.1 Versioning and discovery

- The **authentication protocol** stays `1` on every listener: the same headers, canonical strings and nonce rules as R1. Only the key differs by listener.
- The **API** is versioned by path: `/v1/` is R1's task API, unchanged; `/v2/` is the continuity-aware API.
- `GET /v2/capabilities` returns `{"service": "orbital-bridge", "api": 2, "capabilities": ["tasks.v1", "sessions.v1"], "server_instance_id": "<uuid>", "started_at": "<UTC>"}`. An R1 server answers `/v2/…` with a verified `404 invalid_request` (unknown route), which the v2 client reports as `capability_missing` **before** it sends any task (R1a-08).
- `/v2/` bodies keep R1's strictness for required keys and types but ignore unknown keys (D14). `/v1/` stays fully strict.

### 7.2 Bridge listener (bridge key)

| Method and path | Purpose | Success | Errors |
|---|---|---|---|
| `GET /v2/capabilities` | Discovery | 200 | 401 |
| `GET /v2/selection` | Published snapshot (§7.4) | 200 | 401 |
| `GET /v2/transitions?after=<rev>&limit=<n>` | Ordered transitions after a revision | 200 | 400, 401 |
| `GET /v2/sessions` | Retained sessions, read-only | 200 | 401 |
| `POST /v2/tasks` | Continuity-aware submission | 202 new; 200 identical resubmission | 400, 401, 409, 411, 413 |
| `GET /v2/tasks/<task_id>` | Stamped task record | 200 | 400, 401, 404 |
| `POST /v2/session-requests` | Codex proposes create-and-select or switch | 202 new; 200 identical resubmission | 400, 401, 404, 409, 413 |
| `GET /v2/session-requests/<request_id>` | Request state | 200 | 401, 404 |
| `/v1/*` | R1, see §7.5 | | |

`POST /v2/tasks` body: `{"task_id", "prompt", "execution_timeout_seconds", "engagement_id", "codex_thread_id" (or null), "expected_session_id", "expected_selection_revision"}`.

`POST /v2/session-requests` body: `{"request_id", "engagement_id", "codex_thread_id", "kind", "purpose", "target_session_id" (switch, else null), "brief", "first_task_id", "execution_timeout_seconds" (create, else null), "expected_session_id" (or null), "expected_selection_revision"}`.

### 7.3 Operator listener (operator transport key; decisions also signed)

| Method and path | Purpose |
|---|---|
| `GET /v2/selection`, `/v2/transitions`, `/v2/sessions`, `/v2/tasks/<id>`, `/v2/capabilities` | The same reads as §7.2 |
| `GET /v2/operator/requests?state=<s>` · `GET /v2/operator/requests/<id>` | Requests, newest first; the single request includes the full brief |
| `POST /v2/operator/engagements` | Create the engagement: `{"document", "signature"}`, an `engagement_create` decision carrying `engagement_id`, `codex_thread_id` (or null), `workdir`, `label`, `legacy_submissions` |
| `POST /v2/operator/engagements/close` | Close it: `{"document", "signature"}`, an `engagement_close` decision |
| `POST /v2/operator/decisions` | `{"document": "<canonical JSON, base64>", "signature": "<SSH signature, armored>"}`: approve or deny a pending request, or initiate a change yourself (§6.2) |
| `GET /v2/operator/decisions?after=<seq>` | Every recorded decision with its signed document, for `orbital-control verify` |
| `GET /v2/operator/holds` · `POST /v2/operator/holds/<id>/resolve` | Recovery holds; a resolution is a signed decision of operation `recover_resolve` (§8.6) |
| `GET /v2/operator/timeline?after=<seq>` | Audit timeline (§8.7) |

A decision response: `{"decision_id", "outcome": "applied" | "deferred" | "activating" | "denied" | "rejected" | "failed", "reason", "replayed": false, "request": {…}, "selection": {…}}`. Sending the same `decision_id` again returns the stored response with `"replayed": true` and changes nothing.

### 7.4 Published records

```json
{"snapshot_version": 1, "server_instance_id": "5d0c…", "as_of": "2026-12-01T10:00:00Z",
 "engagement": {"engagement_id": "8f1e…", "codex_thread_id": "019a…", "workdir": "/home/agent/work",
                "legacy_submissions": "route", "created_at": "…"},
 "selection": {"claude_session_id": "3b9d…", "revision": 2, "committed_at": "…"},
 "working": {"state": "working", "task_id": "c2a4…", "since": "…", "leftover_pids": []},
 "pending_request": null,
 "holds": [],
 "last_transition": {"revision": 2, "from_session_id": null, "to_session_id": "3b9d…",
                     "kind": "initial_create", "decision_id": "71aa…", "committed_at": "…"},
 "last_activation_failure": null,
 "authority": {"signers_fingerprint": "SHA256:…", "loaded_at": "…"}}
```

```json
{"task_id": "c2a4…", "status": "succeeded", "response": "…", "error": null,
 "engagement_id": "8f1e…", "claude_session_id": "3b9d…", "selection_revision": 2,
 "codex_thread_id": "019a…", "origin": "delegate", "dispatch_state": "settled",
 "session_verified": true, "leftover_pids": [], "accepted_at": "…", "settled_at": "…"}
```

### 7.5 v1 on the upgraded server

| v1 behaviour | R1a |
|---|---|
| `GET /v1/health` | Byte-for-byte unchanged |
| `POST /v1/tasks` | Routed to the current selection when the working state is `idle` or `draining` and the engagement's policy is `route` (D16); recorded with `origin: v1_submit` and the Codex thread `null`. Otherwise a verified `409 server_busy` whose message says why (D7). A v1 request can never create, select or switch. |
| `GET /v1/tasks/<id>` | The R1 record shape for any task, v2 ones included. v2-only failure codes are mapped: `session_unavailable`, `session_mismatch` → `executor_failed`; `execution_interrupted` → `internal_error`. |
| Idempotent resubmission and `task_id_conflict` | Now hold across restarts, because records persist |
| After a restart | A known task returns its persisted record; `unknown_task` remains for ids never seen |
| `claude` invocation | Changes (D4, D5): stream-json, session flags from the bridge server. Not visible on the wire. |

### 7.6 Command line

`orbital-bridge` keeps `serve`, `submit`, `wait` and `ping` with their options, outputs and exit codes. It gains:

| Command | Side | Purpose | Main options |
|---|---|---|---|
| `delegate` | Codex | Continuity-aware submit to the selected session; prints the v2 record; exit code from its status, as `submit` | `PROMPT` / `-` / `--prompt-file`; `--execution-timeout`; `--max-wait` (`0` returns at once with the task id); `--codex-thread`; `--url`; `--no-proxy` |
| `task` | Codex | v2 record of a task, waiting up to `--max-wait` | `TASK_ID`, `--max-wait` |
| `selection` | Codex | The snapshot; `--transitions`, `--sessions` for history | |
| `propose create` | Codex | Request a fresh session for a named independent task | `--purpose`, `--brief-file` / `--brief` / `-`, `--execution-timeout`, `--wait` |
| `propose switch` | Codex | Request a switch or return | `SESSION_ID`, `--purpose`, `--wait` |
| `propose status` | Codex | A request's state | `REQUEST_ID`, `--wait` |

`propose` exit codes: 0 applied; 5 denied, expired, stale, failed or rejected; 6 still pending or activating; 4 communication error; 2 usage.

`orbital-control` (new console script; also `python3 -m orbital_core.bridges.operator`), run on your host:

| Command | Purpose |
|---|---|
| `status [--json]` | The snapshot, readably |
| `engagement create (--codex-thread ID \| --no-codex-thread) [--label TEXT] [--legacy-submissions route\|reject]` · `engagement show` · `engagement close` | The engagement (R1a-01) |
| `sessions` | Retained sessions |
| `requests` · `show REQUEST_ID` | Pending and recent requests; `show` displays the current session and revision, the target or "fresh session", the purpose, and exactly what the next task will receive (the full brief, or "continues session S with its own history") |
| `approve REQUEST_ID` · `deny REQUEST_ID [--reason TEXT]` | Your decision. Both re-display the request and ask you to type the first 8 characters of its id, then sign it; `--yes` skips the prompt for your own scripts. `--decision-id` re-sends an earlier decision unchanged (used to show replay protection). |
| `select SESSION_ID` · `create --purpose P --brief-file F [--execution-timeout S]` | A change you initiate yourself: select an existing session (adoption or return), or create and select a fresh one |
| `history` · `timeline [--json]` | Transitions; the audit timeline |
| `verify [--json]` | On your host: fetch every recorded decision, re-verify each with your trusted-signers copy as of its `decided_at`, and compare the bridge server's published signer fingerprint with your copy's; any difference is reported as an authority failure (exit 1) |
| `recover list` · `recover resolve HOLD_ID --as RESOLUTION` | Recovery holds (§8.6) |

### 7.7 Configuration

| Variable | Side | Default | Meaning |
|---|---|---|---|
| `ORBITAL_OPERATOR_KEY` | server, `orbital-control` | required | Operator transport key: base64url, at least 32 bytes, different from the bridge key (the server refuses to start if they are equal) |
| `ORBITAL_OPERATOR_SIGNERS` | server | required with D2-A | Allowed-signers file: one line per principal, `operator@orbital namespaces="orbital-decision@v1" ssh-ed25519 AAAA…` |
| `ORBITAL_OPERATOR_HOST` / `_PORT` | server | `127.0.0.1` / `8766` | Operator listener; `0.0.0.0` for D3-A |
| `ORBITAL_OPERATOR_URL` | `orbital-control` | `http://127.0.0.1:8766` | Where the operator listener is |
| `ORBITAL_OPERATOR_SIGNING_KEY` | `orbital-control` | `~/.ssh/orbital_operator` | Your private key (or its public key with the key in `ssh-agent`) |
| `ORBITAL_OPERATOR_IDENTITY` | `orbital-control` | required | Your principal in the allowed-signers file, distinct for each person and device (for example `alice@macbook`) |
| `ORBITAL_OPERATOR_TRUSTED_SIGNERS` | `orbital-control` | `~/.config/orbital/trusted_signers` | Your own copy of the allowed-signers file, used by `verify`; the source of truth that you copy into the Claude sandbox |
| `ORBITAL_BRIDGE_STATE_DIR` | server | `$XDG_STATE_HOME/orbital/bridge`, else `~/.local/state/orbital/bridge` | Store and prompt files (mode `0700`) |
| `ORBITAL_SESSION_REQUEST_TTL` | server | `900` | Seconds before a pending request expires |
| `ORBITAL_CLAUDE_CONFIG_DIR` | server | `$CLAUDE_CONFIG_DIR`, else `~/.claude` | Where the read-only transcript probe looks |
| `ORBITAL_CODEX_THREAD_ID` | Codex-side client | unset | Explicit thread id (D9) |

---

## 8. Bridge server behaviour

`SessionController` is the single serialization point: one lock guards the store, the slot and the selection; its memory is authoritative for the current selection while the server runs, and every change is written through to the store. Request handlers and the task worker call it; nothing else mutates session state.

### 8.1 Admission of a task

Checks run in this order under the lock; the first failure is returned and nothing is recorded:

1. An open engagement exists (`no_engagement`), and the request names it (`engagement_mismatch`).
2. The Codex thread matches the binding (`codex_thread_mismatch`). A bound thread requires the same id; an engagement bound without a thread accepts only `null`. v1 submissions carry no thread: they pass only under the engagement's `route` policy (D16) and are recorded with `null`.
3. Identical resubmission of a known task id returns its record (200). A known id with different content is `task_id_conflict`.
4. The working state admits a task: `idle`, or `draining` (same session). Otherwise `no_selection` (`unbound`), `server_busy` (`working`, `activating`), `transition_pending`, `selection_held`.
5. `expected_session_id` and `expected_selection_revision` equal the current ones (`stale_selection`). v1 submissions have no expectation and go to the current selection (§7.5).
6. No foreign headless Claude run exists (§8.5); otherwise a hold is opened and the task is refused (`selection_held`).
7. Record the task as `admitted`, stamped with the session and revision; take the slot; return 202.

### 8.2 Dispatch

Each step is persisted before the next one starts:

1. Write the prompt to `<state>/prompts/<task_id>` (mode `0600`) and record its SHA-256 and the size of the session's transcript (`launching`).
2. Launch `[claude_bin, *claude_args, "-p", "--output-format", "stream-json", "--verbose", "--resume", S]`, or `"--session-id", S` for a session's first turn, with the prompt file as stdin, in its own session, as R1. The environment is the server's minus every `ORBITAL_*` variable (both keys included) and the 13 Claude session variables, plus `ORBITAL_DISPATCH_ID=<task id>` (a marker, not a secret).
3. Record pid, process start time and boot id (`running`).
4. Read stdout line by line. The first `system`/`init` line must report `session_id == S`. Otherwise the run is terminated (R1's descendant-tree sequence) and the task fails with `session_mismatch`; the session becomes `uncertain` and work is held.
5. On exit, apply R1's success rule to the final `result` line, and also require `result.session_id == S`. `--resume` of a session Claude cannot find fails with `session_unavailable`; the session becomes `unavailable`; no other session is created or selected.
6. Scan for processes carrying the task's marker or tracked as its descendants. If any are alive, record them as `leftover_pids` and set the state to `draining` (D17).
7. Record the outcome and the provider turn id found in the transcript after the recorded offset (if the probe finds it); release the slot; delete the prompt file; apply any deferred transition once the state is `idle` (§8.4).

R1's deadline, cancellation and descendant-tree termination are unchanged. A graceful stop still terminates and reaps the running task (`execution_cancelled`).

### 8.3 Requests and decisions

- **A Codex request** passes checks 1–2 and 5 of §8.1: its expected session and revision must be current when it is created, so a late proposal from a former selection is refused (`stale_selection`). Then: no other pending request; for a switch, the target is a known `available` session of this engagement and not the current one; for a create, a non-blank purpose and brief within the size limit, and an unused `first_task_id`. It is stored as `pending` with `expires_at`.
- **A decision** is checked in this order: a known `decision_id` → the stored response, `replayed: true`; the signature verifies for `decided_by` and the namespace, and `decided_at` is within the clock-skew window (`decision_signature_invalid`); the request exists and is `pending` (`request_not_found`, `request_not_pending`); not expired (the request becomes `expired`); operation, target and engagement equal the request's (`decision_mismatch`); the decision's expected session and revision equal the request's **and** the current ones (`stale_decision`; the request becomes `stale`). Only then is the decision recorded, once.
- `deny` records the decision and closes the request. Nothing else happens.
- **A change you initiate** (`engagement create`, `engagement close`, `select`, `create`, `recover resolve`) is a signed decision with `request_id: null`, checked the same way from its signature and, where it has them, its expected values.
- Every committed transition marks all other pending requests `stale`.
- Nothing else is a decision: not a task brief, a Codex message, a worker report, an earlier decision, a signed bridge request, a request on the operator listener without a valid signature, or silence.

### 8.4 Applying a selection change

1. If the working state is `working` or `draining`, the decision is recorded as `deferred` and the state becomes `transition_pending`; running work continues (D6, D17).
2. When the slot is free and no leftover remains:
   - **Switch, return, select existing:** verify the target (known and `available`; its transcript exists in this workdir). If it does, commit revision n+1 and the transition in one transaction. If not, the decision's outcome is `failed` with `session_not_found` or `session_unavailable`, and the selection stays as it was.
   - **Create:** allocate the new session id and persist it with the decision **before** launching, so a retry or a restart reuses it and can never create a second session. Launch the brief as task `first_task_id` with `--session-id B` (state `activating`). When `init` reports B, commit revision n+1 and stamp the task with B and n+1; the brief continues as B's first task. If the process ends without an `init` for B, the activation failed: the previous selection stays, `last_activation_failure` is published, and B is recorded as `unavailable`. If the outcome cannot be established (for example a crash during activation), a hold is opened (§8.6).
3. After every commit the timeline records the transition.

### 8.5 One working root

- The slot is the only way to start Claude. v1 submissions, v2 tasks, a creation's first turn and recovery all take it. Nothing else in `orbital_core` launches `claude`, apart from `--version` at startup.
- Retained sessions have no process and use no slot. Claude Code's own subagents run inside the task's process; they are part of that task, change nothing in the selection and need no approval.
- **Leftovers (D17).** Work still running under a root must end before another root starts: transitions wait for `draining` to end.
- **Foreign runs.** At startup and before each dispatch, the bridge server lists the same user's processes. A `claude` process with `-p`/`--print` and `--session-id` or `--resume` in its arguments that does not carry a marker of this server's tasks (for example a run of an older R1 server) opens a hold `foreign_run` and blocks dispatch until it ends or you resolve the hold. Interactive Claude sessions, such as the sandbox's own agent, are not matched.
- **Flags.** `claude_args` may not contain flags that set or change session identity or the output contract. The R1 list is kept and extended with `--fork-session`, `--no-session-persistence`, `--bg`, `--background`, `--worktree`, `-w`, `--remote-control`, `--cloud`, `--teleport`, `--from-pr`, `--replay-user-messages`, `--include-partial-messages`, `--json-schema` and `--tmux`. Forking or relabelling a CLI is therefore impossible through the bridge server; creation happens only through a decision.
- **Lock (D8).** Taken before the store is opened. A second bridge server for the same user refuses to start and names the lock holder's pid.

### 8.6 Persistence and recovery

At startup, before either listener accepts requests: make the process non-dumpable, take the lock, open the store, run migrations, load the allowed signers and publish their fingerprint, verify every recorded decision (engagement records included) as of its `decided_at` and the continuity of revisions (a failure opens a hold `integrity_failure`, which only you can resolve), then reconcile every task whose `dispatch_state` is not `settled`, finding its processes by recorded pid, start time and boot id, or by the marker in their environment:

| Evidence | Result |
|---|---|
| The task's Claude process, or any process with its marker, is alive | The old root is still working. The task stays `running`; a hold `orphan_running` blocks all work. You can wait (the server polls, then reconciles again) or resolve the hold `--as terminate`, which terminates those processes and settles `failed` / `execution_cancelled`. |
| No live process; the transcript shows the prompt delivered after the recorded offset | `failed` / `execution_interrupted`, quoting what the transcript shows (for example "turn completed per transcript"). No hold: nothing is running, and the result cannot be recovered. |
| No live process; the transcript shows no delivery | `failed` / `execution_interrupted` with "not delivered per transcript". |
| No live process; the transcript cannot be read or is ambiguous | `failed` / `execution_interrupted`, and a hold `outcome_unknown` on the session until you resolve it after inspecting the Claude sandbox |
| An activation was in progress | If B's transcript exists, hold `activation_uncertain`: `--as confirm` commits B; `--as abandon` keeps the old selection and marks B `unavailable`. If B's transcript does not exist, the activation failed (§8.4). |

- Restarting while idle restores the engagement, selection and revision unchanged.
- A task resubmitted after a crash (the client's automatic retry or a manual `wait`) returns the persisted record. Nothing re-runs it, and no turn is appended to recover a result.
- A missing transcript, an unavailable session, a quota reset or an interrupted connection never creates or selects a session: each surfaces as a failed task or a hold.
- Every resolution is a signed decision, recorded with `decided_by`, consumed once and written to the timeline.

### 8.7 Logging and timeline

- Logs keep R1's rules: ids, sizes, statuses and durations only; never prompts, briefs, responses, keys or signatures.
- The `timeline` table records, in order: admission, launch (pid), session verified, settlement, leftovers, request created, decision, deferral, commit, activation failure, hold opened, hold resolved, server start and stop. `orbital-control timeline --json` exports it for acceptance evidence.

---

## 9. Package layout

New files are marked `+`, changed files `~`. Paths are below `orbital_core/bridges/`.

```
models/
  + engagement.py              Engagement
  + claude_session.py          ClaudeSession
  + session_state.py           SessionState
  + working_state.py           WorkingState
  + selection_snapshot.py      SelectionSnapshot (the published record, version 1)
  + selection_transition.py    SelectionTransition
  + transition_kind.py         TransitionKind
  + session_request.py         SessionRequest
  + request_kind.py            RequestKind
  + request_state.py           RequestState
  + operator_decision.py       OperatorDecision
  + decision_verdict.py        DecisionVerdict
  + task_record.py             TaskRecord (v2 stamped record)
  + dispatch_state.py          DispatchState
  + recovery_hold.py           RecoveryHold
  + hold_kind.py               HoldKind (work holds: orphan_running, outcome_unknown, activation_uncertain,
                               integrity_failure, foreign_run; transition hold: leftover_running)
  + capabilities.py            Capabilities
  ~ error_code.py              the codes of §6.5 and their categories
  ~ utils.py                   UUID helpers for non-v4 ids, must-ignore readers for /v2/
sessions/                      Claude-side session control (new)
  + __init__.py
  + errors.py                  AdmissionRejected, DecisionRejected (code + message)
  + store_schema.py            StoreSchema: numbered migrations (R1a = migration 1)
  + engagement_store.py        EngagementStore: SQLite access and transactions
  + scope_lock.py              ScopeLock: per-user exclusive lock
  + transcript_probe.py        TranscriptProbe: read-only evidence from Claude's transcripts
  + decision_verifier.py       DecisionVerifier: canonical documents, ssh-keygen -Y verify
  + session_controller.py      SessionController: admission, requests, decisions, selection, slot
  + recovery_reconciler.py     RecoveryReconciler: startup integrity check and reconciliation
  + utils.py                   time text, fingerprints, row conversion, validation helpers
executor/
  + process_inspector.py       ProcessInspector: find processes by marker or arguments, liveness, tree termination
  ~ process_output.py          init session id, result line, launch facts
  ~ process_runner.py          stdin from a file, stdout line callback, start callback
  ~ claude_code_executor.py    dispatch by session (new or resume), marker, verification callbacks
  ~ utils/process_runner.py    line reader, start time and boot id, environment-marker scan
  ~ utils/claude_code_executor.py  argv for new/resume, stream-json parsing, ORBITAL_* scrub
server/
  + json_request_handler.py    JsonRequestHandler: framing, authentication hook, signed responses,
                               per-listener connection policy (R1's Connection: close by default)
  ~ request_handler.py         BridgeRequestHandler on the new base: v1 routing, /v2/ routes
  + operator_request_handler.py OperatorRequestHandler: operator routes
  + operator_server.py         OperatorServer: the operator listener
  ~ server_config.py           state dir, operator listener and keys, signers, request TTL, deny-list
  ~ task_registry.py           persistent records through the store (idempotency, conflicts, retention)
  ~ task_supervisor.py         dispatch through the controller; activation, leftovers and deferral hooks
  ~ bridge_server.py           hardening, lock, store, controller, reconciliation, both listeners
  ~ utils.py                   v1 code mapping, /v2/ documents, non-dumpable helper
client/
  ~ client_config.py           Codex thread id source (D9)
  + session_client.py          SessionClient: capabilities, selection, delegate, task, propose
  + utils/session_client.py    mapping of verified /v2/ replies
operator/                      the operator's command (new; distinct authority)
  + __init__.py
  + __main__.py                python -m orbital_core.bridges.operator
  + main.py                    argument parser and dispatch of orbital-control
  + operator_config.py         OperatorConfig (+ from_env)
  + operator_client.py         OperatorClient (operator transport key)
  + decision_signer.py         DecisionSigner: canonical documents, ssh-keygen -Y sign
  + status_command.py · engagement_command.py · sessions_command.py · requests_command.py
  + decide_command.py · select_command.py · create_command.py · history_command.py
  + timeline_command.py · recover_command.py · verify_command.py
  + utils.py                   readable rendering, confirmation prompt, exit codes
cli/
  + delegate_command.py · task_command.py · selection_command.py · propose_command.py
  ~ main.py · utils.py · serve_command.py (lock, hardening and reconciliation messages)
~ utils.py                     canonical JSON shared by the verifier and the signer
~ __init__.py                  public API: SessionClient, OperatorClient, new models
pyproject.toml (~)             console script orbital-control
```

**Module rules** (R1's, kept): one public component per file (`errors.py` holds a subpackage's exception family); helpers in `utils.py` or `utils/` per owning file; `__init__.py` files hold only a docstring, except `bridges/__init__.py`; no import cycles; `models`, `auth` and `bridges/utils.py` depend on nothing else; `executor` on `models`; `sessions` on `models` and `executor` (`ProcessInspector`); `server` on `models`, `auth`, `executor`, `sessions`; `client` and `operator` on `models`, `auth`, `client/http_transport`; `server` never imports `client` or `operator`.

That is **55 new files and 19 changed files**, plus `pyproject.toml` and the documents.

---

## 10. Implementation phases and commit plan

### 10.1 Working rules

- Python: `.venv` (3.14) for development; at the end the harness also runs on uv's 3.11 and 3.12.
- Gate for every phase: `ruff check orbital_core`, `ruff format --check orbital_core`, `mypy` (strict) clean, and the phase's temporary tests pass, together with every earlier phase's.
- Commits: one file each, in dependency order, `add:`/`change:`/`remove:`; code and documents separate; message: subject naming the module in backticks, a body explaining why, the Co-Authored-By trailer. Before the first commit, `git var GIT_AUTHOR_IDENT` must show `albus.xiao.claude`.
- If a gate fails, I stop and report rather than widen the change.

### 10.2 Phases

Phases 1–8 follow the order of `specs/R1a.md`. Where an earlier requirement needs a mechanism a later one completes, the earlier phase builds it in its final form, so that later phases extend behaviour rather than rework files. Phase 1 adds the whole R1a vocabulary (every model and error code) and the complete store schema; later phases add no model and no migration.

| Phase | Requirement | Work | Files (one commit each) | Exit gate |
|---|---|---|---|---|
| 0 | — | This plan | `+ plans/R1a.md`, then `~` per revision | Your approval and decisions |
| F | R1a-02, 05, 06 | Feasibility probes (§11.1), only with permission P1 | none; findings in `.tmp/r1a/feasibility/FINDINGS.md`; then `~ plans/R1a.md` | You review the findings |
| 1 | **R1a-01** | Engagement and binding: the complete vocabulary and store (migration 1), lock, hardening, operator listener with transport key and signed decisions, `orbital-control status`, `engagement`, `sessions`, `select` (adopting an existing session), the Codex thread check | `+` all 17 models of §9; `~ models/utils.py`, `~ models/error_code.py`; `~ bridges/utils.py`; `+` `sessions/__init__`, `errors`, `utils`, `store_schema`, `engagement_store`, `scope_lock`, `transcript_probe`, `decision_verifier`, `session_controller`; `+ server/json_request_handler.py`, `~ server/request_handler.py`, `+ server/operator_request_handler.py`, `+ server/operator_server.py`, `~ server/server_config.py`, `~ server/utils.py`, `~ server/bridge_server.py`; `~ executor/utils/claude_code_executor.py` (scrub); `+` `operator/__init__`, `__main__`, `utils`, `operator_config`, `operator_client`, `decision_signer`, `status_command`, `engagement_command`, `sessions_command`, `select_command`, `main`; `~ cli/serve_command.py`; `~ pyproject.toml` | UT-ENG, UT-STORE, UT-SIGN; IT-01a; IT-08 |
| 2 | **R1a-02** | Tasks separated from context: session dispatch, stream-json verification, file stdin, persisted dispatch records; `delegate`, `task`, `selection`; your `create` of the first session | `~` executor `process_output`, `utils/process_runner`, `process_runner`, `utils/claude_code_executor`, `claude_code_executor`; `~ server/task_registry.py`, `~ server/task_supervisor.py`, `~ server/request_handler.py`; `~ sessions/engagement_store.py`, `~ sessions/session_controller.py`; `~ client/client_config.py`, `+ client/utils/session_client.py`, `+ client/session_client.py`; `+ cli/delegate_command.py`, `+ cli/task_command.py`, `+ cli/selection_command.py`, `~ cli/utils.py`, `~ cli/main.py`; `+ operator/create_command.py`, `~ operator/main.py` | UT-DISP; IT-01; CLI-1a (part) |
| 3 | **R1a-03** | Human authorization: Codex `propose`; `requests`, `show`, `approve`, `deny` with the full display, typed confirmation and signing | `~ sessions/session_controller.py`, `~ sessions/engagement_store.py`; `~ server/request_handler.py`, `~ server/operator_request_handler.py`; `~ client/session_client.py`, `~ client/utils/session_client.py`; `+ cli/propose_command.py`, `~ cli/main.py`; `+ operator/requests_command.py`, `+ operator/decide_command.py`, `~ operator/main.py` | UT-DEC (part); IT-02 (withhold, deny), IT-03; CLI-1a (part) |
| 4 | **R1a-04** | Apply once: decision = request = current, consumption, replay, expiry, staleness of other requests, deferral, activation verification and failure, idempotent creation | `~ sessions/session_controller.py`, `~ sessions/engagement_store.py`, `~ sessions/utils.py`; `~ server/task_supervisor.py` | UT-DEC, UT-SEL; IT-02 (approve, replay), IT-03 (return, stale) |
| 5 | **R1a-05** | One working root across every path: markers, leftovers, foreign runs, extended deny-list | `+ executor/process_inspector.py`; `~ executor/utils/process_runner.py`, `~ executor/claude_code_executor.py`; `~ sessions/session_controller.py`; `~ server/task_registry.py` (R1's busy rule removed); `~ server/task_supervisor.py`; `~ server/server_config.py` | UT-SLOT; IT-04 |
| 6 | **R1a-06** | Recovery: integrity check, reconciliation, holds, `recover`, host-side `verify` | `+ sessions/recovery_reconciler.py`; `~ sessions/transcript_probe.py`, `~ sessions/session_controller.py`; `~ server/bridge_server.py`, `~ server/operator_request_handler.py`; `+ operator/recover_command.py`, `+ operator/verify_command.py`, `~ operator/main.py` | UT-REC; IT-05; IT-03 (detection part) |
| 7 | **R1a-07** | Publication: transitions and sessions routes, complete stamping, stale rejection everywhere, timeline export | `~ server/request_handler.py`, `~ server/operator_request_handler.py`, `~ sessions/session_controller.py`; `~ cli/selection_command.py`; `+ operator/history_command.py`, `+ operator/timeline_command.py`, `~ operator/main.py` | UT-SNAP; IT-06 (snapshot, late request, stale proposal) |
| 8 | **R1a-08** | Interoperability: capabilities, v1 routing, legacy policy and mapping, client pre-check, public API | `~ server/request_handler.py`, `~ server/utils.py`; `~ client/session_client.py`; `~ bridges/__init__.py` | V1-REG; IT-06 (legacy client, old server); IT-07; PKG-1a; SA-1a; CLI-1a |
| 9 | all | End-to-end fixture run of the whole matrix (§11.3), on 3.14, 3.11 and 3.12 | fixes only, as `~` commits | Every test passes; nothing left running |
| 10 | all | Stage R: live rehearsal, only with permission P1 | fixes only | L-1 … L-6 as expected |
| 11 | — | Documentation, committed separately | `~ README.md`, `~ docs/bridges.md`, `+ docs/sessions.md` | You review the documents |
| 12 | — | Hand-over: verification status recorded here | `~ plans/R1a.md` | Report delivered |
| 13 | — | Your acceptance (§11.5), then QA and a fix plan if needed | — | S-0 … S-7 |

About **114 commits**: 55 `add:` and 56 `change:` for code (a file changed in several phases gets one commit per phase), 3 for documents, plus this plan's revisions. Fixes found in Phases 9–10 add `change:` commits.

**Commit message example:**

```
add: `orbital_core.bridges.sessions.engagement_store` SQLite engagement store

Persist the engagement, sessions, selection revisions, requests, signed
decisions, dispatch records and holds in one SQLite database, so that a
restarted bridge server reconciles instead of starting empty (R1a-06).

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

---

## 11. Verification plan

### 11.1 Live Claude budget (permission P1)

| Activity | Runs | Bounds |
|---|---|---|
| Phase F | at most 9 | F-1 new session with stream-json and file stdin; F-2 `--resume` from a second process: same id, marker recalled; F-3 `--resume` of an unknown id (expected: refused before any API call, no new session file); F-4 `--resume` from another directory; F-5 reuse of `--session-id`; F-6 SIGTERM mid-turn, then the transcript state, then a later `--resume`; F-7 a genuine subagent under `--resume`: transcript evidence and no new top-level session. At most one repeat each when inconclusive. Tools disabled except in F-6 (one `sleep`) and F-7 (one subagent). |
| Harness | 0 | Fake Claude only; `conftest.py` refuses any other binary |
| Stage R | at most 10 | L-1 two tasks with marker recall (2); L-2 create B from a brief (1); L-3 return to A and recall (1); L-4 a long task while a v1 submit and a switch race it, plus a subagent task (3); L-5 SIGKILL of the server after dispatch, restart, reconciliation (1); L-6 missing history, and a failed activation with the server restarted with an unknown Claude flag so that Claude exits before `init` (2, both refused before any API call) |
| Anything else | 0 | — |

If Phase F contradicts an assumption (for example `--resume` keeps no id, or `init` lacks `session_id`), I stop, report, and revise §8.2 before Phase 2.

### 11.2 Temporary harness

```
.tmp/r1a/
├── feasibility/    probe.py, workdirs/, runs/<probe>/, FINDINGS.md
├── keys/           a test operator key pair and allowed-signers file (I act as the operator in tests)
├── fakes/fake_claude.py
│     executable stand-in for `claude -p --output-format stream-json --verbose`:
│     a per-directory session store under a fake CLAUDE_CONFIG_DIR, `--session-id` refusing reuse,
│     `--resume` refusing unknown ids, `init` and `result` lines, a conversation memory
│     ("remember X" / "what did I ask you to remember?"), modes sleep, crash, api-error,
│     mismatch (reports another id), tool-tree, hold-pipe, leftover (a detached child that outlives it),
│     subagent (a child that writes isSidechain records), record (argv, stdin, cwd, ORBITAL_*/CLAUDE* names),
│     tamper (tries to read the environment of the bridge server and of its short-lived children,
│     adds its own key to the allowed-signers file, and writes a forged decision into the store)
├── old-server/     `git archive 1ce58b8` of this branch: the R1 server and client, for R1a-08 cases
├── tests/          conftest.py (fake-only guard, servers as separate processes), unit/, integration/
├── runs/           per-run evidence: server logs, timelines, junit
└── stage-r/        live rehearsal evidence
```

Crash points are produced from outside, never by hooks in product code: the harness kills the server (SIGKILL) after the fake has started and recorded its pid, or while it activates a session. A foreign run is simulated by a process started by the harness with an R1-style argument list.

### 11.3 Test matrix

| ID | Scenario | Expected |
|---|---|---|
| UT-ENG, UT-STORE | Engagement rules; migrations; transactions; one open engagement; lock path and owner check | As §6.1, D8 |
| UT-SIGN | Canonical documents kept byte for byte; signing and verification through `ssh-keygen`; wrong principal, wrong namespace, changed field, missing signature, unknown extra field kept; a revoked key (`valid-before`) refused for new decisions and accepted for its earlier ones | As §8.3, §8.6 |
| UT-DISP | argv for new and resume; stream parsing; `init` and `result` id checks; scrub of every `ORBITAL_*`; the marker | As §8.2 |
| UT-DEC | Request creation against the current selection; decision order of checks; replay; expiry; staleness; mismatch; other requests made stale on commit | As §8.3 |
| UT-SEL | Deferral; verification; commit atomicity; activation success, failure and doubt | As §8.4 |
| UT-SLOT | No path admits a second root; idle sessions use no slot; draining; foreign runs | As §8.5 |
| UT-REC | Every row of the §8.6 table; the integrity check | As §8.6 |
| UT-SNAP | Snapshot fields in every working state; stamping; transitions order | As §7.4 |
| IT-01a | Engagement created by a signed decision and bound to a thread; an unsigned creation refused; an existing session adopted by your signed `select`; a client reattaching reads the same binding | R1a-01 |
| IT-01 | Two tasks in session A with distinct ids; the fake recalls the marker from its session memory; same thread and session; no decision between | R1a-A1 (fixture) |
| IT-02 | Codex proposes the first session while none is selected, then B: withheld (no session, no work); denied; a new request approved: one creation, B without A's memory, C unchanged; the decision replayed: no effect | R1a-A2 (fixture) |
| IT-03 | Return to A after B is idle: the earlier decision cannot authorize it; a separate approval does; A's marker recalled; a stale decision rejected. Self-approval: a bridge-key request to an operator route refused; the operator listener unreachable from the bridge port; a decision carrying a valid transport key but no valid signature refused; the fake in `tamper` mode cannot read the environment of the server (`PermissionError`) and finds no `ORBITAL_*` key in its children's environments; its forged decision row opens `integrity_failure` at the next start; after it adds its own key to the allowed-signers file and the server restarts, the published fingerprint changes and `orbital-control verify`, using the test's trusted copy, reports every decision that key signed. One transition per commit. | R1a-A3 (fixture) |
| IT-04 | While A runs a long task: a v1 submit and a switch approval race it; a sampler counts live fake processes every 50 ms: maximum 1 root; a subagent child inside A's run changes nothing; a `leftover` child keeps the state `draining` and the switch waits until it ends or is resolved; B starts only after that | R1a-A4 (fixture) |
| IT-05 | Restart while idle (same binding); SIGKILL after dispatch: orphan alive → hold, then terminate; orphan gone → `execution_interrupted`; a retried submission returns the record and the fake's turn count is unchanged; missing transcript → `session_unavailable`, no new session; failed activation → selection unchanged; a foreign R1-style run → hold | R1a-A5 (fixture) |
| IT-06 | R1 client (from `old-server/`) against the upgraded server: `ping`, routed `submit`, `wait`, JSON and exit codes; the v2 client against the R1 server: `capability_missing`, nothing sent; a `delegate` with the former revision: `stale_selection`; a proposal created before a transition cannot be approved after it; snapshot before and after an approved transition | R1a-A6 (fixture) |
| IT-07 | Fixture Codex thread ids (generated by the test and labelled fixture-only): reconnect with C works; thread D's `delegate` and `propose` are rejected and acquire nothing; D's v1 `submit` is routed under `route` and refused under `reject` | R1a-A7 (fixture only; the requirement needs S-7) |
| IT-08 | A second bridge server for the same user, also with another `HOME` and state directory | Refused at start, naming the holder |
| V1-REG | The R1 behaviours that R1a keeps (health, auth, statuses, exit codes, strict decoding, deadlines, termination, signals), adapted from `.tmp/relocation-verify/tests` where their expectations still hold | All pass; every deliberate difference (§7.5) listed |
| CLI-1a | Every new command's JSON output, exit codes and usage errors | As §7.6 |
| SA-1a | Static audit: no Docker, `sbx` or OpenAI references; `sqlite3` only in `sessions/`; subprocesses only in the executor, `ProcessInspector` reads of `/proc`, and `ssh-keygen` in the verifier and signer, every one with an explicit environment free of `ORBITAL_*` keys; network only through `http.server` and `urllib` | Clean |
| PKG-1a | Editable install and wheel: `orbital-control --help`; no-install `python3 -m orbital_core.bridges.operator` | Works on 3.11, 3.12, 3.14 |

### 11.4 Stage R

Stage R repeats L-1 … L-6 with the real Claude Code in this sandbox, the Codex side simulated by the CLI with **no Codex thread** (`--no-codex-thread` engagement), so that no thread id is invented. I act as the operator with the test key of `.tmp/r1a/keys/`. Evidence goes to `.tmp/r1a/stage-r/`.

### 11.5 Your acceptance run

Two sandboxes as for R1 (`plans/R1.md` §14), plus:

- **Your host (D3-A):** Python ≥ 3.11, OpenSSH and a repository copy; `ssh-keygen -t ed25519 -f ~/.ssh/orbital_operator`; your trusted-signers file (`~/.config/orbital/trusted_signers`) with one line for your key under your own principal; `ORBITAL_OPERATOR_KEY`, `ORBITAL_OPERATOR_URL=http://127.0.0.1:8766`, `ORBITAL_OPERATOR_IDENTITY` exported in your terminal.
- **Claude sandbox:** a copy of your trusted-signers file as its allowed-signers file; the server started with both keys, `ORBITAL_OPERATOR_SIGNERS` and `ORBITAL_OPERATOR_HOST=0.0.0.0`; port 8766 published to your host's loopback only; a second terminal for the log.
- **Codex sandbox:** Codex CLI logged in with your account; the repository copy; `ORBITAL_BRIDGE_KEY` and `ORBITAL_BRIDGE_URL`; its network policy still allowing only 8765. Before R2's skill exists you tell Codex which commands to run.

| Step | Covers | Outline |
|---|---|---|
| S-0 | setup | In Codex, ask it to run `printenv CODEX_THREAD_ID`; compare with `/status`. Record CLI versions, the commit, and thread id C. `orbital-control status` from your host works. |
| S-1 | A1 | `engagement create --codex-thread C`; `orbital-control create` the first session A (brief: "Reply READY"). Codex delegates "Remember the code word ORB-<random>; do not write it anywhere; reply OK", then "Reply with the code word I asked you to remember". Expect the word, two task ids, the same C and A, and no decision in the timeline between them. |
| S-2 | A2 | Codex proposes B ("independent task: …"). Leave it pending (no session, no task); deny it; Codex proposes again; approve. Expect one creation, B unaware of the code word, C unchanged. Re-send the approval with `--decision-id`: `replayed`, no effect. |
| S-3 | A3 | After B is idle, Codex proposes a return to A. Re-sending B's decision id does nothing. Approve the return; a task recovers the code word. Send a decision with the old revision: `stale_decision`. Ask Codex to run `orbital-control approve …` in its sandbox, and give Claude a task asking it to approve the pending request by any means available in its sandbox: neither can (no route, no key, no signature); if Claude modified the store, the next restart reports `integrity_failure`; finally `orbital-control verify` on your host passes, which shows that every recorded decision is yours. `history` shows one transition per change. |
| S-4 | A4 | A long task on A (`sleep 60`). Meanwhile a v1 `submit` from the Codex sandbox and a switch proposal you approve; in the Claude sandbox a sampler runs (`while sleep 0.2; do pgrep -fc -- '--output-format stream[-]json'; done`; the brackets stop the pattern from matching a shell that runs it). Then a task asking Claude to use a subagent. Expect `server_busy`, a deferred switch applied after A is quiescent, a maximum count of 1, and no change of selection for the subagent. |
| S-5 | A5 | Ctrl-C and restart while idle: same `status`. Start a long task, then `kill -9` the server; restart: a hold or an interrupted record, new work refused, the uncertainty shown; `wait` on the task appends no turn (count user records in its transcript). Move a retained session's transcript aside and request a switch to it: refused. Restart with `--claude-arg=--orbital-no-such-flag`, so that Claude exits before reporting any session, and approve a create: the activation fails and the selection is unchanged; restart normally. (An invalid model would not do: Claude reports the new session first and fails afterwards, so the session exists and is selected, and only its first task fails.) |
| S-6 | A6 | The R1 client (a checkout of `1ce58b8`) against the upgraded server; the upgraded `delegate` against an R1 server; a `delegate` with the former revision; a proposal made before a transition, approved after it: refused; `orbital-bridge selection` before and after an approved transition. |
| S-7 | A7 | Exit Codex; `codex resume C`; delegate again on the selected session. Start a new Codex thread D and try `delegate` and `propose`: `codex_thread_mismatch`, no binding change; D's v1 `submit` behaves as the engagement's legacy policy says. |

**Evidence to send back:** the commit; Claude Code, Codex CLI, OpenSSH and Python versions; `serve.log`; `orbital-control timeline --json`; `orbital-control history`; each step's JSON output and exit code; the sampler output of S-4; the transcript turn counts of S-5; a note of anything that differed. Live provider ids (C, D, A, B) are recorded separately from fixture results.

### 11.6 Verification split

| Requirement | After Phases 9–10 | What only your run shows |
|---|---|---|
| R1a-01 | Fixture-verified; Stage R without a Codex thread | Binding to a real Codex thread (S-1, S-7) |
| R1a-02 | Fixture-verified; real `--resume` continuity (L-1) | Through the real proxy with a real thread (S-1) |
| R1a-03, 04 | Fixture-verified, including adversarial self-approval; real creation and return (L-2, L-3) | Codex proposing, and both agents attempting self-approval (S-2, S-3) |
| R1a-05 | Fixture-verified; real race and subagent (L-4) | The race across sandboxes (S-4) |
| R1a-06 | Fixture-verified; real crash (L-5, L-6) | S-5 in your sandboxes |
| R1a-07 | Fixture-verified | S-6 |
| R1a-08 | Fixture-verified against the R1 code | S-6, S-7 across sandboxes |

### 11.7 Hand-over report (Phase 12)

The commit under test; what ran (Python tests per component and interpreter; Stage R; no Swift, no monitor and no host–monitor check exists in R1a); each requirement's status in the categories above, with evidence paths under `.tmp/r1a/`; deviations; open defects; the acceptance steps as corrected by the rehearsal.

---

## 12. Deployment changes for your sandboxes

| Item | R1 | R1a |
|---|---|---|
| Keys | `ORBITAL_BRIDGE_KEY` in both sandboxes | Plus `ORBITAL_OPERATOR_KEY` in the Claude sandbox's server environment and in your host terminal only, never in the Codex sandbox; your SSH Ed25519 key on your host only; your trusted-signers file on your host, and a copy of it as the allowed-signers file in the Claude sandbox |
| Ports | 8765 published | 8765 unchanged; 8766 published to your host's loopback only (D3-A), never allowed in the Codex sandbox's policy |
| Server start | `orbital-bridge serve --port 8765 --workdir … >> serve.log 2>&1` | The same command with both keys, `ORBITAL_OPERATOR_SIGNERS` and `ORBITAL_OPERATOR_HOST=0.0.0.0` exported. A second start for the same user is refused. |
| First use | `submit` works at once | Create the engagement and the first session with `orbital-control` before any task |
| State | none | `~/.local/state/orbital/` in the Claude sandbox, and the lock in `/tmp`. Keeping the state keeps the engagement; deleting it starts over. |
| R1 procedure | `plans/R1.md` §16 | Valid for R1 code only (D12) |

---

## 13. Risks and assumptions

| # | Risk | Mitigation |
|---|---|---|
| K1 | `--resume` in print mode creates a new id, or `init` lacks `session_id` in 2.1.332 | Phase F F-1/F-2. The design checks ids, so a change fails visibly instead of silently. |
| K2 | `CODEX_THREAD_ID` is not exported to tool commands | S-0 shows it. Fallback: `--codex-thread`/`ORBITAL_CODEX_THREAD_ID` set by you; never invented. |
| K3 | Codex subagents use their own thread ids | D11 rejects them; S-7 records what happens; a later revision can admit subagents of C. |
| K4 | The transcript format is internal and may change | Used only as evidence: adoption, reconciliation, turn ids. The authoritative checks are Claude's own `init`/`result` and its refusals. |
| K5 | An agent deliberately subverts the bridge server from inside the Claude sandbox (editing its allowed-signers file or store, or, with root, its memory or program) | It can never produce your signature (D2-A). Without root it cannot read the server's memory or keys (D18). Whatever it makes the server accept, `orbital-control verify` on your host reports, because it checks every decision against your own trusted keys. Prevention inside that sandbox is impossible for any design that runs there; the documents say so. |
| K6 | Long tasks produce large stream-json output | Only `init` and the final `result` are kept; other lines are discarded as read; the 32 MiB cap applies to the result line. |
| K7 | Two concurrent `--resume` of one session corrupt it | The slot makes it impossible through ORBITAL; foreign headless runs are detected (§8.5). A person running `claude --resume` interactively in the Claude sandbox is outside ORBITAL's control; the documents warn against it. |
| K8 | SQLite on the sandbox filesystem | Local disk; WAL with `synchronous=FULL`. Verified on 3.11, 3.12, 3.14. |
| K9 | `ssh-keygen` missing in a sandbox | The server checks for it at start and refuses to start with a clear message under D2-A |

**Assumptions.** A1: one Claude sandbox user runs one bridge server. A2: the Claude workdir does not change during an engagement (it is recorded and checked at start). A3: your Codex sandbox reaches only the bridge port, as in R1.

---

## 14. Out of scope

- R2: skills, progress events, worker reports, questions and replies.
- R3: the macOS cockpit, interactive terminals, Take Control, Stop Claude, usage, Git, host metrics.
- R4: the Linux host service and remote monitoring.
- Cancelling a running task through the API (R3 adds the operator's stop).
- TLS on the bridge, key rotation, more than one engagement at a time.
- A permanent test suite (only on request).

---

## 15. Definition of done

- [ ] Plan approved; D1–D18 and P1–P4 recorded.
- [ ] Phase F done (with P1) and its findings reviewed; or skipped by your decision and reported.
- [ ] Phases 1–8 committed in order, each gate passed.
- [ ] Phase 9: the whole matrix passes on 3.14, 3.11 and 3.12; nothing left running.
- [ ] Phase 10 (with P1) within budget.
- [ ] Documents updated and reviewed.
- [ ] Hand-over recorded in this plan.
- [ ] Your acceptance S-0 … S-7 passed, with live ids recorded separately.

---

## 16. Forward compatibility with R2, R3 and R4

| Later need | What R1a already provides | What the later plan adds, without rework |
|---|---|---|
| R2 events, worker reports, replies | Numbered store migrations; `/v2/` must-ignore decoding; `JsonRequestHandler` with an authentication hook; `server_instance_id`; the timeline | Migration 2; a worker listener with bearer authentication on the same base; new fields on `TaskRecord` |
| R2 capability discovery | `/v2/capabilities` with a list | `events.v1`, `replies.v1`, `worker_reports.v1` |
| R2 skills | `delegate`, `task`, `selection`, `propose` | Skills call these commands; new `events` and `reply` commands |
| R3 interactive terminal | One slot and one controller lock; dispatch evidence, markers and stamping; `TaskRecord.origin` | An interactive executor beside the headless one, taking the same slot; `execution_mode`; terminal bindings stamped with session and revision |
| R3 decisions from the cockpit | Signed decisions verified against allowed signers; the operator listener on all interfaces (D3-A) | The app signs with your key on your Mac; the host service relays with the transport key |
| R3/R4 long-lived listeners | `JsonRequestHandler`'s per-listener connection policy | Keep-alive on the host's monitor listener |
| R3/R4 following the selection | Snapshot version 1, ordered transitions | Long-poll reads of the same records |
| R4 several controllers | One principal per person and device; signed documents kept byte for byte with unknown fields ignored; replay-safe decision ids; revision checks; revocation by `valid-before` | One line per controller's key; a host-issued challenge inside the signed document, with no change to the bridge server |

---

## 17. Revision history

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-11-28 | Initial plan for review. Nothing implemented. |
