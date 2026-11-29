# R1a Implementation Plan — engagement binding and Claude session continuity

> **Status:** Revision 2, for your review. Nothing is implemented. Implementation starts only after you approve this plan, the technical recommendations in §5.6, and the permission requests in §3.2.
> **Implements:** `specs/R1a.md` (R1a-01 … R1a-08, acceptance R1a-A1 … R1a-A7) · **Builds on:** R1 as implemented in `orbital_core.bridges` at `1ce58b8` · **Governed by:** `CONSTRICTION.md`, which overrides this plan, every decision in it and every permission recorded in it.
> **Branch:** `dev/advance` · **Revision 1:** `85d557d` (2026-11-28) · **Revision 2:** 2026-11-29, after your seven operator decisions (§5.1). §17 lists every significant correction.
> **Plan family:** `plans/R1a.md` → `plans/R2.md` → `plans/R3.md` → `plans/R4.md`, released in that order. Each plan stands on its own; §16 lists what later plans extend.
> **Labels used in this plan:** **Operator decision** (OD-n): settled by you on 2026-11-29. **Recommendation**: my technical proposal, awaiting your approval. **Assumption**: a fact not yet established, with the evidence that will settle it. **Request**: a future permission request, not granted. **Granted permission**: a permission you gave earlier, with its date. An operator decision marked *standing rule* is one you set before this revision, such as host-level operations being yours.
> **Words used:** *host service* is `orbital-host`, the ORBITAL process on the machine that runs both sandboxes, outside them, under your own account; *executor* is `orbital-bridge serve` inside the Claude sandbox; *coordinating agent* is Codex, which the specification calls the coordinator; *operator* is you.

## Contents

1. [Summary](#1-summary)
2. [Starting point](#2-starting-point)
3. [Compliance with `CONSTRICTION.md` and verification permissions](#3-compliance-with-constrictionmd-and-verification-permissions)
4. [Requirements traceability](#4-requirements-traceability)
5. [Architecture and decisions](#5-architecture-and-decisions)
6. [Identities and domain model](#6-identities-and-domain-model)
7. [Interfaces](#7-interfaces)
8. [Behaviour](#8-behaviour)
9. [Package layout](#9-package-layout)
10. [Implementation phases and commit plan](#10-implementation-phases-and-commit-plan)
11. [Verification plan](#11-verification-plan)
12. [Deployment changes for your sandboxes](#12-deployment-changes-for-your-sandboxes)
13. [Limitations, risks and assumptions](#13-limitations-risks-and-assumptions)
14. [Out of scope](#14-out-of-scope)
15. [Definition of done](#15-definition-of-done)
16. [Forward compatibility with R2, R3 and R4](#16-forward-compatibility-with-r2-r3-and-r4)
17. [Revision 2 corrections](#17-revision-2-corrections)
18. [Revision history](#18-revision-history)

---

## 1. Summary

R1 starts a fresh Claude Code session for every task. R1a gives ORBITAL one **engagement**: one bound top-level Codex thread and one selected Claude conversation in which ordinary tasks continue. Codex can propose a fresh conversation or a return to a retained one, but through ORBITAL only your explicit decision, enforced by a component the agents cannot write to, can make it happen. One path outside ORBITAL, inside the Claude sandbox, needs your decision (§13 K5).

- **The authority lives on the host (OD-1).** A new **host service** runs on the machine that hosts both sandboxes, outside them, under your own account. It keeps the authoritative engagement binding, the trusted signers, every decision, the replay records and the task ledger. Codex reaches only the host service (the R1 URL, `host.docker.internal:8765`), never the Claude sandbox. The executor in the Claude sandbox accepts only commands authenticated as coming from the host service. A create, switch or return happens only after the host service has verified your signed decision for that exact intent.
- **Tasks are not sessions.** Each task keeps its own UUID for results, retries and timeouts. It runs as a turn of the selected session: `claude -p --resume <session>`, or `--session-id <new session>` for the first turn of an approved fresh one. The executor checks the session id Claude reports at start and at the end; the host service records the dispatch evidence and fails the task visibly on a mismatch.
- **Your decisions, signed and bound to what you saw.** `orbital-control` runs on your host and talks to the host service through a socket only your account can open. Each decision is a document you sign with your SSH key. It names the operation, engagement, source session and revision, target or fresh-session intent, purpose, brief digest, approval deadline and a one-use id. One approval covers a disclosed create-and-select; a return needs a fresh one. The approved bytes are checked again at dispatch.
- **Applied once.** Denial, expiry, staleness and replay change nothing. A switch approved while Claude works waits; it never cancels work, and it expires, can be cancelled, and is re-validated before it applies.
- **One working root.** Every path that can start Claude goes through one slot at the host service and one at the executor. A selection change is committed only after Claude Code itself reports the target session at launch. Processes a task leaves running stay under the executor and must end before another session starts. An uncertain launch holds conflicting work; a late notification never starts another root.
- **One gap needs your decision (§13 K5).** A task's brief could ask Claude to launch another `claude` inside its own sandbox. Claude's tools run as the same user, in the same sandbox, as the session the executor supervises, so no host-side component can tell the two apart. The executor detects such a launch by process ancestry, but only afterwards, which does not meet OD-1. §13 K5 sets out the options and where each enforces; I recommend running Claude's tools in Claude Code's own sandbox with the provider unreachable from them, verified in Phase F.
- **Recovery.** Intent is persisted at the host service before any provider side effect, and again by the executor before it launches. After a crash, a competing supervisor, disk pressure or a restored backup, the host service reconciles against the original operation, payload and target before admitting anything. It distinguishes a confirmed failure, a confirmed exit and an unknown outcome, and never adds a turn to recover a result.
- **R1 kept on the wire, legacy access narrowed (OD-2).** v1 payloads, signing, results and exit codes are unchanged. v1 submissions are refused on an engagement bound to your Codex thread and accepted only on an explicitly enabled compatibility engagement.
- **Verification.** A temporary harness with fake CLIs covers every rule, including adversarial ones. Live Claude runs need a separate grant from you (at most 19, §3.2); none is authorized yet. All live Codex verification is yours.

---

## 2. Starting point

### 2.1 Project state on 2026-11-29

| Item | State |
|---|---|
| R1 | Implemented in `orbital_core` (46 modules including `orbital_core/__init__.py`; standard library only). Fix round 1 done. Your targeted re-test (A-1 D-9, A-2 D-7, A-3 D-2) is pending and is scheduled before any R1a code (§10, Phase 0.5). |
| Branch | `dev/advance` at `2cc6407`: R1 code identical to `1ce58b8`, plus the four plan files. 106 local commits, not pushed. |
| Environment | `.venv` (Python 3.14.10, SQLite 3.46.1); uv Python 3.11.18 and 3.12.16; OpenSSL 3.5.9; OpenSSH 10.0; Claude Code 2.1.332; Codex CLI 0.172.0, not logged in. |

### 2.2 What R1 does today that R1a changes

Paths are relative to `orbital_core/bridges/`. Line numbers are those of `1ce58b8`; they match the ranges the spec cites for `e005938`, which was not consulted.

| Behaviour | Where | Consequence for R1a |
|---|---|---|
| The client creates a fresh UUID per task | `client/bridge_client.py:62` | Kept: the task id stays the client's; it is no longer a session id. |
| The executor passes the task id to `--session-id` | `executor/utils/claude_code_executor.py:38-43`, `executor/claude_code_executor.py:67` | Replaced: the session id comes from the host service's selection; `--resume` continues it. |
| Codex reaches the Claude sandbox's server directly; that server decides everything | R1 topology, `plans/R1.md` §5 | Replaced: Codex reaches only the host service; the executor in the Claude sandbox acts only on commands authenticated as the host service's. |
| `--resume`, `--continue`, `--session-id` refused in `claude_args` | `server/server_config.py:40-50` | Kept and widened (§8.5). |
| The registry is in memory; `admit` rejects a second task while one runs | `server/task_registry.py:45-72` | Admission moves to the host service; the executor's registry becomes its persistent local dispatch record. |
| A crash orphans the Claude process; descendants are tracked only in memory and terminated only on timeout or cancellation | `server/task_supervisor.py:33-81`; `executor/process_runner.py` | The executor becomes a child subreaper, so every process a run starts stays under it; runs also carry a marker; leftovers and orphans are found and reconciled (§8.5, §8.6). |
| The v1 health body must be exactly `{"service": "orbital-bridge", "protocol_version": "1"}`; v1 codes and keys are decoded strictly | `client/utils/bridge_client.py:112-121`; `models/error_code.py`; `models/task_result.py:86` | The host service answers v1 byte-for-byte; v1 routes never carry a new code or key. |
| One key for everything, held in both sandboxes | `auth/`, `plans/R1.md` §9 | Separate credentials by role (§5.2): a coordinator credential for Codex, an executor link key, your signing key; none of the privileged ones reaches an agent. |

### 2.3 Facts established while planning

No provider account was used. Claude Code was asked only for `--version` and `--help`. Codex was not run: its offline schema and the strings of its installed binary were read. Local mechanisms were tried in `.tmp/plans-20261128/checks/`.

| Fact | Source | Use | Status |
|---|---|---|---|
| Claude Code 2.1.332 has `-r/--resume <id>`, `--session-id <uuid>`, `--fork-session`, `--output-format stream-json` (with `--verbose`), `--no-session-persistence`, `--bg`, `--worktree`, `--remote-control`, `--settings`, `--append-system-prompt`, `--system-prompt-snapshot` | `claude --help` | Dispatch by exact id; deny-list | Behaviour confirmed in Phase F |
| Transcripts are JSONL under `~/.claude/projects/<cwd with every non-alphanumeric character replaced by ->/<session>.jsonl`; user records carry `sessionId`, `promptId`, `turnPosition`, `isSidechain` | Transcripts of the authorized runs of 2026-11-28 | Evidence only (agent-writable) | Phase F |
| Codex thread ids are UUIDv7; threads carry `parentThreadId` | Offline schema 0.172.0 | Thread-id format | — |
| `CODEX_THREAD_ID` occurs in the Codex binary | Binary strings | A hint, never an authentication (D9) | **Assumption**: you confirm in S-0 |
| The Codex binary contains `shell_environment_policy`, `default_excludes` and the patterns `*KEY*`, `*SECRET*`, `*TOKEN*` | Binary strings | Codex probably strips variables such as `ORBITAL_BRIDGE_KEY` from its shell tool; the coordinator credential is therefore read from a file (§7.8) | **Assumption**: you confirm in S-0 |
| `ssh-keygen -Y sign/verify` signs and verifies standard input; a changed byte or another namespace fails; `valid-before=` on an allowed-signers line stops new signatures verifying while `-O verify-time=` still verifies earlier ones | Local checks, OpenSSH 10.0 | Signed decisions, revocation without invalidating history | Done |
| A process made non-dumpable (`prctl(PR_SET_DUMPABLE, 0)`) hides its environment from other processes of the same user; root is not stopped | Local check | Executor hardening | Done |

---

## 3. Compliance with `CONSTRICTION.md` and verification permissions

### 3.1 How the plan complies

| Rule | How |
|---|---|
| Layout | Python only, in `orbital_core/`: the existing `bridges/` plus two new components beside it, `host/` (the host service) and `control/` (your command). No wrapper directories. |
| Git | Only `git add`, `git commit`, `git var GIT_AUTHOR_IDENT`, read-only `git log`/`show`/`diff`/`status`, and `git archive` of a commit of this branch. Never `config`, `push`, `branch`, `checkout`, `switch`, nor another operation to the same effect; `reset` only with your explicit permission; no other branch. |
| Commits | One file and one whole-file operation per commit (`add:`, `change:`, `remove:`); code and documents separate. |
| Structure | One component per file; static helpers in the component's `utils.py`; producer and consumer of every changed message change in the same phase. |
| Tests | Temporary harnesses only, under `.tmp/r1a/`, never committed or deleted. The permanent host-side integration harness named in the specs is a separate component, not part of this plan. |
| Temporary files | Only under `.tmp/r1a/`; nothing removed. Run-time state of the host service and the executor is program state, not a temporary file of mine. |

### 3.2 Verification permissions

| # | Subject | Status | Content |
|---|---|---|---|
| P1 | Your Claude account | **Request — not granted** (OD-5) | A separate grant before any developer-run live Claude testing for R1a, with a ceiling of **19 runs** (Phase F at most 9, Stage R at most 10), retries included. Run as defined in §3.3. Credentials are never read, printed or copied. If not granted, Phase F and Stage R are skipped and §11.6 reports the provider contract as unverified. |
| P2 | Codex CLI | **Granted permission** (2026-11-28), offline only | Reading the installed files, `codex --help`, `codex app-server generate-json-schema`. No login, no account, no live run. |
| P3 | Live Codex verification | **Operator decision OD-5**: performed by you | Every step that needs a logged-in Codex (§11.5). I prepare the procedures and evidence lists. |
| P4 | Host-level operations | **Operator decision** (standing rule): performed by you | Publishing ports, network policy, installing Python and OpenSSH on your host, creating your signing key. I never run `sbx` or `docker`. |

### 3.3 What counts as a live run (OD-5)

| Counted as one run | Not a run |
|---|---|
| Each start of a `claude` process I initiate that can send a prompt to the provider (`claude -p …`), whether it succeeds, fails before the API, or is a retry | `claude --version`, `claude --help` |
| Each prompt submitted into an interactive Claude process (R3) | Starting an interactive process without submitting a prompt |
| | Subagents spawned inside a run (part of that run) |
| | Token use: recorded per run from the provider's own report, never a ceiling unit |

---

## 4. Requirements traceability

### 4.1 Requirements

| Req | Short form | Design element | Verified by |
|---|---|---|---|
| R1a-01 | Stable engagement; bind the Codex thread and the selected Claude root; operator starts or selects the first session; Codex's first creation uses the same path; reattach recovers the binding; no workaround through another engagement or client | Engagement record and coordinator credential at the host service; `orbital-control engagement create`, `select`, `create`; thread hint checked against the binding (§5.3, §8.1) | UT-ENG; IT-01a, IT-02, IT-07; S-1, S-7 |
| R1a-02 | Distinct task id; ordinary tasks as turns of the selected session by verified provider id; record task, session, Codex thread, dispatch evidence; resume across CLI processes; fail visibly on mismatch; exact identity even if a newer conversation exists | Host task ledger; executor dispatch by `--session-id`/`--resume`; stream-json `init` and `result` checks (§8.2) | Phase F; UT-DISP; IT-01; L-1; S-1 |
| R1a-03 | Operator-only interface; Codex requests create-and-select or switch; show current, target, purpose, next input; one decision covers create plus immediate selection; each later switch separately; continuing needs no approval; nothing else grants consent | Operator socket at the host service; signed decision bound to the displayed intent (§6.4, §8.3) | UT-DEC; IT-02, IT-03; S-2, S-3 |
| R1a-04 | Bind and consume the decision once; denial, expiry, staleness, replay change nothing; serialize; commit only when the old root is idle and the target verified; retain the last confirmed selection on failure or doubt; no double creation; fresh session from the brief; return restores history | Decision = request = current; one-use ids; deferred application with expiry, cancellation, re-validation; approved bytes verified at dispatch; session id allocated and persisted before launch; commit only when Claude Code reports the target at launch (§8.3, §8.4) | UT-DEC, UT-SEL; IT-02 … IT-06; L-2, L-3; S-2, S-3, S-5 |
| R1a-05 | One executing top-level Claude session across every path; defer transitions until quiescent; approval does not cancel work; idle sessions use no slot; subagents under their parent; old-root work resolved first; forks are creations | Host slot and executor slot; ancestry under a child subreaper, leftovers, foreign and nested runs; deny-list; prevention of in-sandbox launches per your choice (§8.5, §13 K5) | UT-SLOT; IT-04, IT-05; L-4; S-4 |
| R1a-06 | Persist binding, revision, decisions, dispatch information; exclude a second server; reconcile after restart and crash; report and hold on doubt; nothing creates or selects silently; never a second turn to recover | Host store (authoritative) and executor store (evidence); locks and epochs; reconciliation; holds; tombstones (§8.6) | UT-REC; IT-05, IT-08, IT-09; L-5, L-6; S-5 |
| R1a-07 | Versioned query of the active state; ordered transitions; stamped work; stale requests rejected; history browsing leaves the selection alone | `GET /v2/selection`, `/v2/transitions`, `/v2/sessions` at the host service; stamps; revision checks on tasks, requests and decisions (§7.6) | UT-SNAP; IT-06; S-6 |
| R1a-08 | Strict v1; separate versioned interface; legacy submissions only to the bound selection or rejected; old clients cannot change sessions; discovery before dispatch on old servers; no invented thread; network-only model | v1 served byte-for-byte by the host service; v1 submissions only on compatibility engagements (OD-2); `/v2/capabilities`; client pre-check (§7.7) | V1-REG; IT-06, IT-07; SA-1a; S-6, S-7 |

### 4.2 Acceptance

| ID | Evidence planned here | Needs your run |
|---|---|---|
| R1a-A1 | IT-01 (fixture memory), L-1 (real recall) | S-1 with real Codex thread C |
| R1a-A2 | IT-02, L-2 | S-2 |
| R1a-A3 | IT-03 (adversarial self-approval), L-3 | S-3 |
| R1a-A4 | IT-04, L-4 | S-4 |
| R1a-A5 | IT-05, IT-09, L-5, L-6 | S-5 |
| R1a-A6 | IT-06 (old server from `git archive 1ce58b8`; compatibility engagement) | S-6 |
| R1a-A7 | IT-07 (fixture thread ids, labelled as such) | **S-7 only**: it needs live Codex |

The **A → B → A** case runs through A1–A3: two tasks share context in A; an explicitly approved fresh B receives only its authorized brief; a separate decision returns to A and recovers A's history; the Codex thread stays C throughout.

---

## 5. Architecture and decisions

### 5.1 Operator decisions

Your seven decisions of 2026-11-29, recorded once here for the whole plan family. They are settled; they are neither recommendations nor permissions. Each later plan repeats those that apply to it.

| OD | Your decision (2026-11-29) | Applies in |
|---|---|---|
| OD-1 | **Host-enforced session authority.** A host-controlled component enforces your explicit permission **before** Codex can create or switch a top-level Claude session. One approval may cover a clearly disclosed create-and-select; a later return needs fresh approval. A verifier and authoritative records under the agent's writable identity, audited afterwards, do not satisfy this. | R1a §5.2–§5.5, D2, D3, §8.3, §8.4; R2, R3, R4 (no other authority path) |
| OD-2 | **Legacy v1 access.** v1 submissions are rejected on an engagement bound to your Codex thread and permitted only on explicitly enabled compatibility engagements, with strict v1 wire compatibility and a tested permitted path. | R1a D7, D16, §7.7; R2-A4; R3 interactive mode |
| OD-3 | **Takeover deadline.** The original absolute execution deadline continues during human takeover, handback and monitor disconnection; only your explicit extension changes it, recorded with actor and new deadline. | R1a's absolute `deadline_at`; R3 §6.5; R4 §8.2 |
| OD-4 | **Quota after reset.** Refresh from a documented non-billable source when available; otherwise show the timestamped last reading as stale until ordinary activity supplies a fresh value; never start a paid turn solely to update the display. | R3 D19, §8.1 |
| OD-5 | **Verification permissions.** A separate grant before developer-run live Claude testing for each release; ceilings R1a 19, R2 13, R3 16, R4 4, retries counted; runs defined (§3.3); no live Claude run authorized yet; you perform all live Codex verification; the R2 logged-out Codex skill-discovery probe permitted at its planned stage with isolated configuration, no inherited provider credentials and no provider network. | Every plan's §3; R2 P2 |
| OD-6 | **Swift dependency.** One pinned SwiftTerm dependency, conditional on an early genuine macOS build and terminal smoke test. | R3 D2, Phase F-M |
| OD-7 | **Remote deployment.** Start local-only; enable remote listening only after you select a private LAN or VPN interface and allowed network. Full R4 acceptance needs separate evidence on Fedora and Ubuntu and the two-Mac scenarios; unavailable hardware or unperformed runs are recorded as pending. | R4 D10, §7.1, §12.5, §14 |

In R1a, OD-1, OD-2 and OD-5 shape the design directly; OD-3 is prepared by recording every task's deadline as an absolute time.

### 5.2 Topology and trust boundaries

```
Your host, outside both sandboxes, your account
  orbital-control ──(Unix socket, mode 0600, only your account)──▶ orbital-host serve   (the host service)
    signs decisions with ~/.ssh/orbital_operator                    ├─ SessionAuthority: binding, trusted signers,
                                                                    │    decisions, replay records, task ledger, slot
                                                                    ├─ store <host state>/authority.sqlite3
                                                                    ├─ agent gateway   127.0.0.1:8765  coordinator credential
                                                                    │    /v1/* (compatibility engagements only)  /v2/*
                                                                    └─ executor link ─▶ 127.0.0.1:8775  executor key, epoch, sequence
                         ▲                                                                       │
     host.docker.internal:8765 (policy allows only 8765)                         published port (host loopback only)
                         │                                                                       ▼
Codex sandbox                                                    Claude sandbox
  Codex CLI, thread C                                              orbital-bridge serve  (the executor, non-dumpable)
    shell tool: orbital-bridge delegate / propose / …                ├─ listener <eth0>:8775: host commands only 
    credential: ~/.config/orbital/coordinator.credential             ├─ dispatch store (evidence, not authority)
    CODEX_THREAD_ID: a hint, never proof                             └─ claude -p --output-format stream-json --verbose
                                                                          --resume <S> | --session-id <new S>
                                                                          env: no ORBITAL_* credential; ORBITAL_DISPATCH_ID
```

| Path | Who | Credential | Never holds |
|---|---|---|---|
| Codex sandbox → host gateway (`host.docker.internal:8765`, through the sandbox proxy) | Codex's shell tool | The engagement's **coordinator credential** (propose, delegate, read; it cannot decide) | Operator signing key, executor key |
| Host service → executor (`127.0.0.1:8775`, a port you publish on the host loopback only) | The host service | The **executor key** (R1's HMAC scheme, both directions); every command carries the executor epoch and a sequence number | Operator signing key, coordinator credential |
| You → host service (Unix socket) | `orbital-control` on your host | Your OS account, and your **SSH signing key** for decisions | — |
| Claude sandbox → anything ORBITAL | nobody: the executor only answers | — | Every ORBITAL credential (scrubbed from Claude's environment) |

The Codex sandbox's network policy allows only port 8765; the executor's port is never allowed there, and would still demand the executor key. Neither sandbox ever holds your signing key, the trusted signers, or the host store.

### 5.3 Where authority and evidence live

| Record | Component | Location | Writable by |
|---|---|---|---|
| Host service and `orbital-control` code, interpreter and configuration | Your host | A release copy of the commit outside every directory mounted into a sandbox (for example `~/.local/share/orbital/releases/<commit>`), never a checkout a sandbox mounts; both refuse to run from inside a listed mount (§8.6) | Your account only |
| Engagement binding (thread, mode, coordinator credential id, workdir) | Host service | `<host state>/authority.sqlite3` | Your account only |
| Trusted signers | Host service | `<host state>/trusted_signers` (OpenSSH allowed-signers format) | Your account only |
| Decisions (signed bytes, outcome), requests, transitions, selection and revision | Host service | host store | Your account only |
| Replay records: consumed decision ids, command ids and sequence numbers, task tombstones (id, payload digest, target, outcome class) | Host service | host store, never pruned | Your account only |
| Task ledger (authoritative status and result) | Host service | host store | Your account only |
| Dispatch evidence (pid, start time, boot id, `init`, result line, leftovers), applied-command log, executor epoch | Executor | `~/.local/state/orbital/executor/dispatch.sqlite3` in the Claude sandbox | The Claude sandbox's user, so evidence only |
| Transcripts | Claude Code | Claude sandbox | The Claude sandbox's user, so evidence only |

### 5.4 What prevents what

| Unauthorized action | Prevented by | How | Remaining limitation and the proof that would resolve it |
|---|---|---|---|
| Codex creates, switches or returns a session without your decision | **Host service** | Codex's only route is the gateway; session changes need a decision verified there against trusted signers kept on your host; the executor executes only commands authenticated with the executor key, which the Codex side never holds and cannot reach | The indirect path, a task asking Claude to launch `claude` inside its own sandbox, is two rows below |
| Codex or Claude approves something itself | **Host service** | Decisions enter only through the Unix socket of your account and must carry a valid signature from a trusted signer | — |
| Codex runs work in another session, with a stale revision, or after a transition | **Host service** | Admission checks binding, mode, slot and expected revision | — |
| A v1 client submits to your thread-bound engagement | **Host service** | Refused (OD-2) | — |
| A task's brief, written by Codex, makes Claude launch another top-level `claude` inside its own sandbox, or Claude alters the executor | **Not prevented** in the base design; **your decision pending** (§13 K5) | Detected: the executor is a child subreaper, so every process a task starts stays under it whatever it does to its environment or parentage; any Claude Code process under the executor other than the task's own root is a `nested_run`, and any new Claude Code process outside it is a `foreign_run`, each opening a hold. Claude's Bash is denied `claude` through `--settings`, a best-effort guard that a command not starting with `claude` bypasses | Detection comes after the launch, so OD-1 is not met for this path. The executor runs as the agent's user, whom Docker Sandboxes usually allow `sudo`, so the agent can also evade detection. §13 K5 lists the options and the proof each needs. |
| A second thread in the Codex sandbox claims thread C | **Not cryptographically prevented** | The authenticated party is the engagement's coordinator credential; the thread id is a hint (D9) | **Proof needed:** a provider attestation of the calling thread. R3's Codex probe (F-C) checks whether the app-server's command-execution records could supply one, and R3's Phase F revision decides whether to build a check on them; open until then |

### 5.5 Traces from caller to execution

**Ordinary delegation (R1a-02).**
1. Codex's shell runs `orbital-bridge delegate`. The client reads `/v2/selection` (E, A, revision n) and posts `/v2/tasks` with the task id it generated, the prompt, `expected_session_id = A`, `expected_selection_revision = n`, and the thread hint.
2. The gateway authenticates the coordinator credential, then the host service admits: engagement and mode, thread hint equal to the binding, idle slot, expected revision current. It persists the task (intent: payload digest, target A, revision n, absolute deadline) and takes the slot.
3. It sends the executor `dispatch_task` (command id, sequence number, executor epoch, prompt bytes, session A, `resume`), authenticated with the executor key.
4. The executor verifies the authentication, epoch, sequence and its own idle slot, persists its dispatch record, writes the prompt file and launches `claude -p --resume A`. It reports the `init` session id (must be A), then the `result` (whose session id must be A).
5. The host service settles the task in its ledger; Codex reads it from `/v2/tasks/<id>`.

**Approved creation (R1a-03/04).**
1. Codex's shell runs `orbital-bridge propose create --purpose … --brief-file …`. The host service records a pending request bound to (E, A, n) and the brief's digest.
2. You run `orbital-control show <id>` (current session, revision, fresh-session intent, purpose, the full brief, the first task's deadline), then `approve <id>`. `orbital-control` builds the decision document from what it showed, signs it with your key, and sends it through the socket.
3. The host service verifies the signature against your trusted signers, checks decision = request = current selection, consumes the decision id, allocates session id B and persists it with the decision before anything else.
4. When A is quiescent (no running task, no leftovers), the host service re-validates the decision (not expired, not cancelled, revision unchanged) and sends `create_session` with the brief bytes and the signed decision. The executor checks that the brief's digest equals the approved digest and that B does not exist, then launches the brief with `--session-id B`.
5. When the executor reports `init.session_id == B`, the host service commits revision n+1 (A → B), and the brief continues as B's first task. If Claude Code reports a start-up failure, the activation failed and A stays selected; anything less certain opens a hold (§8.4).

**Return to a retained session (R1a-03/04).**
1. Codex proposes `switch A` with a purpose and the next input (the brief A's first task after the return receives), bound to (E, B, n+1). The earlier creation decision cannot authorize it: different id, operation and target.
2. You approve it with a fresh signed decision naming A, the purpose and the input's digest. The host service waits for B to be quiescent, re-validates, and sends `resume_session` with the input; the executor checks the digest, pre-checks that A's history exists in this workdir and that no process holds it, and launches the input with `--resume A`.
3. When the executor reports `init.session_id == A`, the host service commits revision n+2 (B → A), and the input continues as A's first task with A's own history. If Claude Code reports that it cannot resume A, B stays selected; anything less certain opens a hold.

### 5.6 Decisions

| # | Decision | Status | Options | Recommendation or decision | Your decision |
|---|---|---|---|---|---|
| D1 | Persistent stores | Recommendation | **A:** SQLite (standard library) in two roles: the authoritative host store (`authority.sqlite3`, WAL, `synchronous=FULL`) and the executor's evidence store (`dispatch.sqlite3`). **B:** JSON files. | **A.** Transactions make "persist intent, then act" and "commit revision with its decision" atomic; numbered migrations let R2 and R3 extend both stores. | |
| D2 | What makes a decision yours | **Operator decision OD-1** (enforcement point); Recommendation (mechanism) | Enforcement: the host service, outside both sandboxes. Mechanism **A:** decisions enter only through the host service's Unix socket and carry your SSH Ed25519 signature (`ssh-keygen -Y sign -n orbital-decision@v1`), verified against trusted signers kept on your host; the host service stores the signed bytes and records your principal. **B:** the socket alone. | Mechanism **A**: the socket stops every other process; the signature binds your decision to the exact bytes shown, keeps an attributable record, and is the same mechanism R4's remote controllers use. | |
| D3 | Where you run `orbital-control` | Recommendation (follows OD-1) | **A:** your host, against the host service's Unix socket; Python ≥ 3.11 and OpenSSH there. **B:** a third sandbox. **C:** a terminal in the Claude sandbox. | **A.** B and C would put your authority inside an agent-reachable environment; C would put it in the agent's own sandbox. | |
| D4 | Claude output format | Recommendation; **Assumption** (Phase F) | **A:** `--output-format stream-json --verbose`, keeping only `init` and the final `result`. **B:** `--output-format json`. | **A**: the `init` line verifies the session at launch; R1's success rule is unchanged on the final `result`. | |
| D5 | Prompt delivery | Recommendation | **A:** the executor writes the exact prompt bytes to a private file and gives it to Claude as stdin. **B:** a pipe writer. | **A**: a crash mid-write can never hand Claude a truncated prompt. | |
| D6 | A switch approved while work runs | Recommendation | **A:** deferred: it applies when the old root and its descendants are quiescent, if its approval deadline (default 30 min) has not passed, it has not been cancelled (by you, or withdrawn by Codex), and the source revision and target are still valid; new dispatches are refused meanwhile. **B:** reject; approve again later. | **A.** It never cancels work, and an expired, cancelled or stale approval changes nothing. | |
| D7 | Refusing a v1 submission | Recommendation (follows OD-2) | Thread-bound engagement: verified `400 invalid_request` ("v1 submissions are not accepted on a thread-bound engagement"), permanent. Compatibility engagement that cannot route now (no selection, busy, hold, pending transition, executor unreachable): verified `409 server_busy` with the reason. | As stated: both are v1 codes that v1 clients already decode. | |
| D8 | Execution scope and supervisors | Recommendation | One host service per operator account (lock in the host state directory); one executor per Claude sandbox user (`flock` on `<executor state>/executor.lock`, opened without following links, owner checked); an **executor epoch** granted by the host service and carried by every command, so a second or stale executor is fenced. | As stated | |
| D9 | Coordinator identity | Recommendation; **Assumption** (S-0) | The coordinator is authenticated by the engagement's coordinator credential (the trusted binding). `CODEX_THREAD_ID`, `ORBITAL_CODEX_THREAD_ID` and `--codex-thread` are hints: a hint that differs from the binding is refused; a matching hint is recorded, never treated as proof. Never invented. | As stated (§5.4, limitation) | |
| D10 | Engagement bootstrap | Recommendation | You create the engagement with `orbital-control engagement create` (a signed decision): `--codex-thread C` for a bound engagement, or `--compatibility` for one that accepts v1 and has no thread. The host service issues the coordinator credential, shown once, which you install in the Codex sandbox. | As stated | |
| D11 | Codex subagent threads | Recommendation; **Assumption** (S-7) | A request whose thread hint is not C is refused, a Codex subagent's included | As stated, until S-7 shows a need to admit subagent threads of C | |
| D12 | Your pending R1 re-test | Recommendation | Run A-1, A-2, A-3 on the unmodified R1 code (`2cc6407`, code identical to `1ce58b8`) as Phase 0.5, before any R1a code lands | As stated: R1a changes the restart semantics and the topology that R1's procedure expects | |
| D13 | Expiry of requests | Recommendation | Pending request: 900 s; approved but deferred: 1800 s from approval; both configurable | As stated | |
| D14 | `/v2/` decoding | Recommendation | Strict on required keys and types, unknown keys ignored; `/v1/` fully strict | As stated, so R2 and R3 add fields without breaking R1a clients | |
| D15 | Retention | Recommendation | Records kept for the engagement; response text of all but the 100 most recent finished tasks pruned; tombstones (task id, payload digest, target session, outcome class), decision ids and command ids never pruned | As stated: a retry after pruning is still recognised and never re-run | |
| D16 | v1 submissions | **Operator decision OD-2** | Refused on a thread-bound engagement; accepted only on an engagement created with `--compatibility`; strict v1 wire format; the permitted path tested | As decided | |
| D17 | Processes left running after a task | Recommendation | The executor is a child subreaper, so every process a task starts stays under it (markers, `ORBITAL_DISPATCH_ID`, label them when present but are not relied on); while any outlives the Claude process, the session is `draining`: same-session tasks are admitted, no transition applies; a waiting transition opens a `leftover_running` hold you can resolve `--as terminate` | As stated | |
| D18 | Hardening | Recommendation | The executor is non-dumpable and a child subreaper, keeps keys out of argv and out of its own environment once loaded, and gives every child (Claude Code, `claude --version`) an explicit environment without any `ORBITAL_*` credential; Claude runs with a `--settings` deny rule for `Bash(claude …)`; the host service runs under your account with its state directory mode `0700`, and it and `orbital-control` run from a release copy outside every sandbox mount, checked at start (§8.6) | As stated; §5.4 states what this cannot achieve | |

---

## 6. Identities and domain model

### 6.1 Identities

| Identity | Format | Created by | Meaning |
|---|---|---|---|
| Engagement | UUIDv4 | Host service, on your signed `engagement_create` | Your ongoing work; one open at a time |
| Coordinator credential | 32 random bytes, id = first 8 hex of its SHA-256 | Host service | Authenticates the engagement's Codex side |
| Codex thread | Canonical UUID (v7) | Codex | Bound at creation; requests carry it as a hint |
| Claude session | UUID | Host service (fresh) or Claude Code (adopted) | A conversation, resumable by id |
| Task | UUIDv4 | The Codex client, before any I/O | One logical submission: result, retries, deadline |
| Turn | `promptId` from the transcript | Claude Code | One prompt-to-final-result unit inside a session; evidence |
| Process | pid + start time + boot id | Executor | One `claude` launch |
| Decision | UUIDv4 | `orbital-control` | One-use |
| Command | UUIDv4 + sequence number + executor epoch | Host service | One instruction to the executor |

### 6.2 Engagement, sessions and selection

| Type | Fields | Rules |
|---|---|---|
| `Engagement` | `engagement_id`, `mode` (`bound` / `compatibility`), `codex_thread_id` (bound only), `coordinator_credential_id`, `workdir`, `label`, `created_at`, `closed_at`, ids of the decisions that created and closed it | One open per host service; creating and closing are signed decisions |
| `ClaudeSession` | `session_id`, `origin` (`created`/`adopted`), `purpose`, `created_at`, `last_used_at`, `state` (`available`/`unavailable`/`uncertain`) | |
| `SelectionSnapshot` | §7.6 | Version 1 |
| `SelectionTransition` | `revision`, `from_session_id`, `to_session_id`, `kind` (`initial_select`, `initial_create`, `create`, `switch`, `return`), `decision_id`, `committed_at` | Revisions start at 1, +1 per commit |

**Working states**, exactly one at a time, kept by the host service:

| State | Meaning | New task | Transition |
|---|---|---|---|
| `unbound` | No session selected | No (`no_selection`) | Yes |
| `idle` | Selected; no task, no leftover | Yes | Yes |
| `working` | A task runs | No (`server_busy`) | Deferred (D6) |
| `draining` | Leftovers of the last task still run (D17) | Same session only | Deferred |
| `activating` | The first turn of a new or returning session runs; the session not yet confirmed by Claude Code | No (`server_busy`) | — |
| `transition_pending` | An approved transition waits | No (`transition_pending`) | When quiescent and still valid |
| `held` | A work-blocking hold is open (§8.6) | No (`selection_held`) | No |

### 6.3 Requests and decisions

`SessionRequest`: `request_id` (client-chosen), `engagement_id`, `thread_hint`, `kind` (`create_and_select` / `switch`), `purpose`, `target_session_id` (switch), and for both kinds the next input: `brief` and its `brief_sha256`, `first_task_id`, `execution_timeout_seconds`; `expected_session_id`, `expected_selection_revision`, `state` (`pending` → `approved` (deferred or activating) → `applied` | `failed`; or `denied` | `expired` | `stale` | `withdrawn` | `cancelled`), `created_at`, `expires_at`, `new_session_id`, `applied_revision`. At most one pending per engagement; every committed transition makes the others `stale`.

### 6.4 The decision document: what you approve is what runs

`orbital-control` builds this document from the request it has just displayed, and you sign exactly these bytes (canonical JSON: sorted keys, UTF-8, no insignificant whitespace):

```json
{"type": "orbital-decision", "version": 1, "decision_id": "71aa…", "request_id": "c0de…",
 "operation": "create_and_select", "verdict": "approve", "engagement_id": "8f1e…",
 "source": {"claude_session_id": "3b9d…", "selection_revision": 2},
 "target": {"fresh": true},
 "purpose": "Independent task: rewrite the parser tests",
 "brief_sha256": "5e2c…", "brief_bytes": 3120,
 "first_task": {"task_id": "9a41…", "execution_timeout_seconds": 1800},
 "approval_expires_at": "2026-12-01T10:30:00Z",
 "decided_by": "alice@macbook", "decided_at": "2026-12-01T10:00:05Z"}
```

- Operations: `engagement_create`, `engagement_close`, `create_and_select`, `switch`, `select_existing`, `create`, `cancel_deferred`, `recover_resolve`. A switch carries `"target": {"claude_session_id": …}`, a create-and-select `"target": {"fresh": true}`; both carry the next input's digest and the first task's deadline, so one approval covers creation and immediate selection, and a return shows exactly what the retained session will receive. `select_existing` (your adoption of a conversation ORBITAL did not create) carries a first input too.
- The host service keeps the signed bytes unchanged and ignores fields it does not know (R4 adds a challenge).
- **At dispatch** the host service and then the executor check the approved bytes again: the brief bytes sent to Claude must hash to `brief_sha256`; the target must be the decision's; the source revision must still be current; `approval_expires_at` must not have passed.

### 6.5 Tasks and outcomes

`TaskRecord` (v2) is R1's `TaskResult` plus `engagement_id`, `claude_session_id`, `selection_revision`, `thread_hint`, `origin` (`v1_submit`, `delegate`, `session_create`, `operator_create`), `dispatch_state` (`admitted`, `sent`, `launched`, `running`, `settled`), `outcome_class`, `deadline_at` (absolute: launch time + execution timeout), `session_verified`, `leftover_pids`, `accepted_at`, `settled_at`.

| `outcome_class` | Evidence | Status / code |
|---|---|---|
| `succeeded` | R1's success rule on the final `result`, whose `session_id` is the target | `succeeded` |
| `confirmed_failure` | The process was reaped and Claude Code reported failure, or could not start, or reported another session | `failed` / R1 codes, `session_unavailable`, `session_mismatch` |
| `timed_out` | Deadline reached, tree terminated and confirmed | `timed_out` / `execution_timeout` |
| `confirmed_exit` | The process is confirmed gone but its result was not captured (a supervisor crashed) | `failed` / `execution_interrupted` |
| `unknown` | Neither the process's state nor its result can be established | `communication_error` / `outcome_unknown`, with a hold; v1 routes show a verified `500 server_error` |

These are the headless rules. R3 §6.3 gives the interactive evidence for the same classes; there the delegated turn is what ends, and the task's `process_exited` field says whether the process ended too.

### 6.6 New error codes (v2 routes only)

| Code | Status | HTTP | Meaning |
|---|---|---|---|
| `no_engagement`, `engagement_exists`, `engagement_mismatch` | `rejected` | 409 | Engagement state |
| `codex_thread_mismatch` | `rejected` | 409 | The thread hint differs from the binding |
| `no_selection`, `stale_selection`, `selection_held`, `transition_pending` | `rejected` | 409 | Selection state |
| `request_pending`, `request_not_pending`, `decision_expired`, `stale_decision` | `rejected` | 409 | Request and decision state |
| `request_not_found`, `session_not_found` | `rejected` | 404 | Unknown id |
| `decision_mismatch` | `rejected` | 400 | The decision does not match its request |
| `decision_signature_invalid` | `rejected` | 403 | Signature, principal, namespace or time does not verify |
| `storage_unavailable` | `rejected` | 503 | The host service cannot persist; nothing was done |
| `executor_unreachable` | `rejected` | 503 | The host service cannot reach the executor; nothing was sent |
| `capability_missing` | `rejected` | — | Client pre-check: the server lacks `sessions.v1`; nothing was sent |
| `session_unavailable`, `session_mismatch`, `execution_interrupted` | `failed` | — | §6.5 |
| `outcome_unknown` | `communication_error` | — | §6.5 |

---

## 7. Interfaces

Every interface below is new in R1a; producer and consumer are built in the same phase:

| Interface | Producer | Consumer | Phases |
|---|---|---|---|
| Agent gateway `/v1`, `/v2` (coordinator credential) | `host/agent_request_handler.py`, `host/session_authority.py` | `client/session_client.py`, `cli/*_command.py`; R1 clients for `/v1` | 1, 2, 3, 7, 8 |
| Operator socket `/v2/operator` (signed decisions) | `control/decision_signer.py`, `control/*_command.py` | `host/operator_request_handler.py`, `host/decision_verifier.py` | 1, 3, 4, 6, 7 |
| Executor link `/x1` (executor key, epoch, sequence) | `host/executor_link.py` (commands) | `server/request_handler.py`, `server/task_supervisor.py` (and their replies and state stream back) | 2, 4, 5, 6 |
| Published records (snapshot, transitions, task records) | `host/` | `client/`, `control/`, later R2 skills and the R3 app | 1, 2, 7 |

### 7.1 Versioning and discovery

- Authentication protocol `1` everywhere (R1's headers, canonical strings and nonce rules); each interface has its own key.
- `/v1/` is R1's task API, unchanged; `/v2/` is the continuity-aware agent API; `/x1/` is the executor command interface (host service only); `/v2/operator/` is served only on the Unix socket.
- `GET /v2/capabilities` → `{"service": "orbital-bridge", "api": 2, "capabilities": ["tasks.v1", "sessions.v1"], "host_instance_id", "started_at"}`. An R1 server answers `/v2/…` with a verified `404 invalid_request`; the client reports `capability_missing` and sends no task.

### 7.2 Agent gateway at the host service (coordinator credential)

| Method and path | Purpose | Success | Errors |
|---|---|---|---|
| `GET /v1/health` · `POST /v1/tasks` · `GET /v1/tasks/<id>` | R1, §7.7 | as R1 | as R1 |
| `GET /v2/capabilities` · `/v2/selection` · `/v2/transitions?after=&limit=` · `/v2/sessions` | Reads | 200 | 400, 401 |
| `POST /v2/tasks` | `{"task_id", "prompt", "execution_timeout_seconds", "engagement_id", "thread_hint", "expected_session_id", "expected_selection_revision"}` | 202; 200 identical resubmission | 400, 401, 409, 411, 413, 503 |
| `GET /v2/tasks/<id>` | Stamped record | 200 | 400, 401, 404 |
| `POST /v2/session-requests` | Propose create-and-select or switch | 202; 200 identical | 400, 401, 404, 409, 413 |
| `GET /v2/session-requests/<id>` · `POST /v2/session-requests/<id>/withdraw` | State; Codex withdraws its own pending or deferred request | 200 | 401, 404, 409 |

### 7.3 Operator interface (Unix socket at the host service)

| Method and path | Purpose |
|---|---|
| The reads of §7.2 | Same documents |
| `GET /v2/operator/requests?state=` · `GET /v2/operator/requests/<id>` | Requests; the single request includes the full brief |
| `POST /v2/operator/decisions` | `{"document": "<canonical JSON, base64>", "signature": "<armored SSH signature>"}`: every operation of §6.4 |
| `GET /v2/operator/holds` · `GET /v2/operator/timeline?after=` · `GET /v2/operator/executor` | Holds; audit timeline; executor link, epoch and versions |
| `POST /v2/operator/coordinator-credential/rotate` (signed) | A new coordinator credential for the open engagement |

### 7.4 Executor command interface (`/x1/`, executor key)

| Method and path | Purpose |
|---|---|
| `GET /x1/hello` | Executor instance id, version, Claude Code version, workdir, current epoch, last applied sequence |
| `POST /x1/lease` | The host service grants epoch e; the executor persists it and refuses commands carrying an older one |
| `POST /x1/commands` | One command: `{"command_id", "sequence", "epoch", "kind", "payload"}`; kinds `dispatch_task`, `create_session`, `resume_session`, `apply_selection`, `terminate`, `cancel_task`; idempotent by `command_id` |
| `GET /x1/commands/<id>` | Status and outcome, for reconciliation |
| `GET /x1/state?after=&wait=` | Long-poll of process facts: launched, `init` verified, settled, leftovers, nested or foreign runs |

Every command and response is authenticated with the executor key (R1's authentication protocol `1`), carries the executor epoch and a sequence number, and is idempotent by `command_id`. The key proves that a command comes from the host service; it does not prove your decision, which the host service has verified before sending and which travels inside `create_session`, `resume_session` and `apply_selection` for the record. Claude runs as the same user as the executor (§5.4), so the key protects the executor against the Codex side and the network, not against Claude.

### 7.5 Command line

`orbital-bridge` keeps `submit`, `wait`, `ping` and `serve` (now the executor). New Codex-side commands, all against the host gateway:

| Command | Purpose |
|---|---|
| `delegate [PROMPT \| - \| --prompt-file F] [--task-id ID] [--execution-timeout S] [--max-wait S]` | Continuity-aware submit. Output is NDJSON: the first line, `{"type": "task_id", "task_id": …}`, is printed before any network I/O, so the id survives a lost response; then the v2 record. `--task-id` re-sends an earlier submission with its own id and identical prompt, which the host service answers with the existing task, never a second one. `--max-wait 0` returns as soon as the task is admitted. The prompt bytes are sent unchanged. |
| `task TASK_ID [--max-wait S]` · `selection [--transitions] [--sessions]` | Reads |
| `propose create --purpose P (--brief-file F \| --brief T \| -) [--execution-timeout S] [--wait]` · `propose switch SESSION_ID --purpose P (--brief-file F \| --brief T \| -) [--execution-timeout S] [--wait]` · `propose status ID [--wait]` · `propose withdraw ID` | Requests; the request id is printed first, before any network I/O; exit 0 applied, 5 denied/expired/stale/failed/withdrawn, 6 pending, 4 communication error, 2 usage |

`orbital-control` (on your host; also `python3 -m orbital_core.control`):

| Command | Purpose |
|---|---|
| `status [--json]` | The snapshot |
| `engagement create (--codex-thread ID \| --compatibility) [--label T]` · `engagement show` · `engagement close` · `engagement rotate-credential` | Engagement; creation prints the coordinator credential once |
| `sessions` · `requests` · `show REQUEST_ID` | `show` displays the current session and revision, target or fresh intent, purpose, the full brief and its digest, the first task's deadline, and the approval deadline |
| `approve REQUEST_ID` · `deny REQUEST_ID` | Re-display, type the first 8 characters of the id, sign, send |
| `select SESSION_ID --brief-file F` · `create --purpose P --brief-file F` · `cancel REQUEST_ID` | Changes you initiate; cancelling a deferred approval |
| `history` · `timeline [--json]` · `recover list` · `recover resolve HOLD_ID --as RESOLUTION` | Records and holds |

### 7.6 Published records

```json
{"snapshot_version": 1, "host_instance_id": "5d0c…", "as_of": "2026-12-01T10:00:00Z",
 "engagement": {"engagement_id": "8f1e…", "mode": "bound", "codex_thread_id": "019a…",
                "workdir": "/home/agent/work", "created_at": "…"},
 "selection": {"claude_session_id": "3b9d…", "revision": 2, "committed_at": "…"},
 "working": {"state": "working", "task_id": "c2a4…", "since": "…", "leftover_pids": []},
 "pending_request": null, "holds": [],
 "last_transition": {"revision": 2, "from_session_id": null, "to_session_id": "3b9d…",
                     "kind": "initial_create", "decision_id": "71aa…", "committed_at": "…"},
 "last_activation_failure": null,
 "executor": {"reachable": true, "epoch": 4, "last_applied_sequence": 57}}
```

### 7.7 v1 at the host service

| v1 behaviour | R1a |
|---|---|
| `GET /v1/health` | Byte-for-byte unchanged, on any engagement |
| `POST /v1/tasks` | **Bound engagement:** verified `400 invalid_request` (D7, OD-2). **Compatibility engagement:** routed to the current selection when `idle` or `draining`; otherwise verified `409 server_busy` with the reason. A v1 request can never create, select or switch. |
| `GET /v1/tasks/<id>` | R1's record shape for any task; v2-only codes mapped (`session_unavailable`, `session_mismatch` → `executor_failed`; `execution_interrupted` → `internal_error`; `outcome_unknown` → verified `500 server_error`) |
| Idempotent resubmission, `task_id_conflict`, restart | Hold across restarts and pruning (tombstones) |

### 7.8 Configuration

| Variable | Side | Default | Meaning |
|---|---|---|---|
| `ORBITAL_HOST_STATE_DIR` | host | `$XDG_STATE_HOME/orbital/host`; macOS `~/Library/Application Support/ORBITAL/host` | Host store, socket, trusted signers (mode `0700`) |
| `ORBITAL_HOST_AGENT_ADDRESS` | host | `127.0.0.1:8765` | Agent gateway (host loopback) |
| `ORBITAL_HOST_SOCKET_PATH` | host, `orbital-control` | `<host state>/operator.sock` | The operator socket |
| `ORBITAL_HOST_SANDBOX_MOUNTS` | host, `orbital-control` | required (`none` when you mount none of yours) | The directories mounted into either sandbox; neither program runs from, or keeps state under, any of them |
| `ORBITAL_HOST_RETAINED_TASKS` | host | `100` | Finished tasks whose response text is kept (D15) |
| `ORBITAL_EXECUTOR_URL` · `ORBITAL_EXECUTOR_KEY_FILE` | host | `http://127.0.0.1:8775` · `<host state>/executor.key` | The executor link |
| `ORBITAL_EXECUTOR_KEY` · `ORBITAL_EXECUTOR_BIND` · `ORBITAL_EXECUTOR_PORT` · `ORBITAL_EXECUTOR_STATE_DIR` | executor | required · the address of `eth0` · `8775` · `~/.local/state/orbital/executor` | Executor side. It listens only on the sandbox's `eth0` address, which port publishing needs, never on a wildcard address |
| `ORBITAL_BRIDGE_CREDENTIAL_PATH` · `ORBITAL_BRIDGE_KEY` | Codex-side client | `~/.config/orbital/coordinator.credential` · unset | The coordinator credential: the file, unless the variable is set; R1 clients keep using the variable on compatibility engagements |
| `ORBITAL_BRIDGE_URL` | Codex-side client | `http://host.docker.internal:8765` | Unchanged |
| `ORBITAL_CODEX_THREAD_ID` | Codex-side client | unset | Explicit thread hint; otherwise `CODEX_THREAD_ID` |
| `ORBITAL_OPERATOR_SIGNING_KEY` · `ORBITAL_OPERATOR_IDENTITY` | `orbital-control` | `~/.ssh/orbital_operator` · required, one principal per person and device | Your key and principal |

---

## 8. Behaviour

### 8.1 Admission at the host service

In this order, under the host service's lock; the first failure is returned and nothing is recorded:

1. The coordinator credential authenticates (R1's 401 rules). Then: an open engagement (`no_engagement`), named by the request (`engagement_mismatch`).
2. v1 submissions: only on a compatibility engagement (D7). v2: the thread hint equals the binding on a bound engagement (`codex_thread_mismatch`).
3. A known task id with the same payload digest returns its record (also after pruning, from the tombstone); a different payload is `task_id_conflict`.
4. Working state admits a task (§6.2).
5. Expected session and revision are current (`stale_selection`); v1 has no expectation.
6. The executor link is up and its epoch current (`executor_unreachable`).
7. Persist the task with its absolute deadline and target (`storage_unavailable` if the write fails); take the slot; return 202.

### 8.2 Dispatch

1. The host service sends `dispatch_task` with the next sequence number. If the response is lost, it asks `GET /x1/commands/<id>` before doing anything else; it never sends a second command for the same task.
2. The executor verifies the authentication, epoch and sequence; refuses if its own slot is busy or a leftover remains in another session; persists its dispatch record (`storage_unavailable` if it cannot, reported to the host service as "not launched").
3. It writes the prompt file (mode `0600`) and launches `[claude_bin, *claude_args, "-p", "--output-format", "stream-json", "--verbose", "--settings", <deny Bash(claude …)>, "--resume", S]` (or `--session-id S` for a first turn), in its own session, with an environment without any `ORBITAL_*` credential plus `ORBITAL_DISPATCH_ID=<task>`. It records pid, start time and boot id.
4. The first `init` line must report `session_id == S`; otherwise the tree is terminated, the task fails `session_mismatch`, the session becomes `uncertain`, work is held.
5. On exit, R1's success rule applies to the final `result`, which must also report S. `--resume` of a session Claude cannot find → `session_unavailable`; the session becomes `unavailable`; nothing else is created or selected.
6. Processes still under the executor after the root has exited → `leftover_pids`, state `draining` (D17).
7. The executor reports through `/x1/state`; the host service settles the task, releases the slot, and applies a deferred transition when its conditions hold.

### 8.3 Requests and decisions

- **Request** (Codex): authenticated; checks 1, 2 and 5 of §8.1 (a proposal from a former selection is refused); no other pending request; a switch names a known `available` session other than the current one; both kinds have a non-blank purpose and a next input (a brief within the size limit and an unused `first_task_id`). Stored `pending` with its brief digest and expiry.
- **Decision** (you), checked in this order: known `decision_id` → the stored response, `replayed: true`; the signature verifies for `decided_by`, namespace `orbital-decision@v1`, against the host's trusted signers as of `decided_at`, and `decided_at` is within the clock-skew window (`decision_signature_invalid`); the request exists and is `pending` (`request_not_found`, `request_not_pending`); not expired; operation, target, engagement, purpose and brief digest equal the request's (`decision_mismatch`); source session and revision equal the request's **and** the current selection (`stale_decision`; the request becomes `stale`). Then the decision is recorded and consumed, once.
- `deny`, `cancel_deferred` and Codex's `withdraw` close the request; nothing else happens.
- Changes you initiate (`engagement_create`, `engagement_close`, `select_existing`, `create`, `recover_resolve`) are signed decisions with `request_id: null`, checked the same way.
- Nothing else is consent: not a brief, a Codex message, a worker report, an earlier decision, a request on the gateway, or silence.

### 8.4 Applying a selection change

1. **Defer** while `working` or `draining`; the request is `approved` and the state `transition_pending`. Running work continues.
2. **Expire, cancel, re-validate:** at application time the approval deadline must not have passed, the request must not be cancelled or withdrawn, and the source revision and target must still be what the decision names; otherwise the decision's outcome is `expired`, `cancelled` or `stale`, and nothing changes.
3. **Quiescence:** the executor confirms no running root and no other process under it.
4. **Switch, return, adoption:** a pre-check (the target's transcript exists in this workdir and no other `claude` process has it open) can only refuse early: missing history → `failed` (`session_unavailable`), selection unchanged. It never commits anything. The next input is then launched with `--resume <target>`, and the outcome follows step 5. Adopting a conversation ORBITAL did not create is the same, as a `select_existing` decision with a first input.
5. **Activation** (a create, and the first turn after a switch, return or adoption). For a create, the session id is allocated and persisted with the decision before `create_session` is sent, so a retry or a restart reuses it and can never create a second session. Then:
   - `init` reports the target within the start-up allowance (default 120 s) → the host service commits the revision and the transition in one transaction, sends `apply_selection`, and the input continues as the target's first task.
   - Claude Code reports a start-up failure (an error result, or an error exit with its message), or the process cannot be started → activation failed: the previous selection stays; `last_activation_failure` is published.
   - Anything else (the process exited without `init` and without a failure report, or `init` has not arrived within the allowance, after which the executor terminates that tree) → hold `activation_uncertain`: nothing is committed, a new id stays reserved, no other root starts or resumes whatever the delay of a notification, and you resolve it (`--as adopt`, which starts an adoption of that session with a first input you give and commits only when `init` reports it, as step 4 describes; or `--as discard`, which keeps the previous selection and retires the reserved id).
6. Every outcome is written to the timeline.

### 8.5 One working root

- The host service's slot and the executor's slot both admit one root; every path takes both (v1 on compatibility engagements, v2, creation, recovery). Nothing in `orbital_core` launches `claude` otherwise, apart from `--version`.
- Retained sessions have no process. Claude Code's own subagents run inside the task's process and belong to it.
- **Leftovers** block transitions (D17). **Nested runs:** the executor is a child subreaper, so every process a task starts stays under it whatever it does to its environment or parentage; any Claude Code process under the executor (recognized by its executable and command line, not by flags or markers) other than the processes the executor itself launched (the task's root, R3's interactive process, its own `claude --version` probes, each recorded by pid and start time) is an unauthorized creation and opens a hold `nested_run`. **Foreign runs:** a Claude Code process outside the executor's tree that names a session of the engagement in its arguments, or is seen writing to such a session's transcript while no ORBITAL root runs, opens a hold `foreign_run`; other Claude Code processes outside the tree, such as the sandbox's own agent or one you start yourself, are listed in the snapshot but hold nothing. Both are detected after the fact; whether they are also prevented is your decision (§13 K5).
- `claude_args` may not contain session-changing or output-contract flags: R1's list plus `--fork-session`, `--no-session-persistence`, `--bg`, `--background`, `--worktree`, `-w`, `--remote-control`, `--cloud`, `--teleport`, `--from-pr`, `--replay-user-messages`, `--include-partial-messages`, `--json-schema`, `--tmux`, `--settings` (the executor sets it).

### 8.6 Persistence, recovery, supervisors, storage and rollback

- **Intent before effect.** The host service persists a task, a decision or a command before it acts; the executor persists a dispatch record before it launches. Neither acts on an unpersisted intent: a failed write refuses the operation (`storage_unavailable`) and leaves the state as it was.
- **Start of the host service:** refuse to start if its package directory, interpreter, state directory, socket or trusted signers lie under a directory in `ORBITAL_HOST_SANDBOX_MOUNTS` or if the variable is unset (set it to the mounted directories, or to `none` when you mount none of yours; `orbital-control` applies the same check before signing anything); take the host lock, open the store, run migrations (refusing a store written by a newer version), verify every recorded decision against the trusted signers as of its time (a failure opens `integrity_failure`), then reconnect to the executor.
- **Reconnecting to the executor:** grant a new epoch; read `/x1/hello`; compare the executor's applied-command log with the host's command log:

| Evidence | Result |
|---|---|
| The executor's persisted epoch and last applied sequence equal the host's last acknowledged values, and it has no record of the later command | That command was never applied (the executor persists before it acts); the host re-sends it with the same command id, so no turn is lost or doubled |
| The executor reports a command or a sequence the host has no record of (a restored host store) | Hold `integrity_failure`; the host imports the executor's facts as evidence and refuses new commands until you resolve it |
| The executor's epoch or sequence is behind the host's last acknowledged values (a restored or recreated sandbox) | Every unsettled task becomes `unknown` with a hold `outcome_unknown` |
| A task's Claude process (its recorded pid, start time and boot id), any process carrying its marker, or any Claude Code process not present at the previous start, is alive | The root is still working: the task stays `running`, a hold `orphan_running` blocks all work; you wait, or resolve `--as terminate` |
| No live process, and the executor's record identifies the process (pid, start time, boot id) | `confirmed_exit` (`failed` / `execution_interrupted`); what the transcript shows about delivery is quoted as evidence and decides nothing; no hold |
| The process's identity cannot be checked (its record is missing or unreadable) | `unknown`, hold `outcome_unknown` |
| An activation was in progress | §8.4 step 5 |

Silence never establishes anything: a lost response, a missing notification or a transcript without the prompt neither proves that a turn did not happen nor allows a second one.

- **Competing supervisors:** a second host service for your account refuses to start; a second executor in the Claude sandbox refuses to start; an executor holding an older epoch has its commands refused, and the host service talks only to the newest lease.
- **Disk pressure:** the host service and the executor stop admitting and dispatching while their stores cannot be written; settlement results are kept in memory and retried; the condition appears in the snapshot and the timeline.
- **Rollback:** older code refuses a store written by newer code; a restored store is detected by the sequence comparison above. Consumed decisions, command ids and tombstones survive pruning, so a retry or a replay after pruning never runs twice.
- A missing transcript, an unavailable session, a quota reset or an interrupted connection never creates or selects a session: each is a failed task or a hold. No turn is ever appended to recover a result.

### 8.7 Logging and timeline

Logs keep R1's rules: ids, sizes, statuses, durations; never prompts, briefs, responses, credentials or signatures. The host timeline records admission, command sent and acknowledged, launch, `init`, settlement, leftovers, request, decision, deferral, expiry, cancellation, commit, activation failure, hold opened and resolved, epoch grants, start and stop; `orbital-control timeline --json` exports it.

---

## 9. Package layout

`+` new, `~` changed, `−` removed. Paths below `orbital_core/`.

```
bridges/                                  (R1 package; Codex-side client and the Claude-side executor)
  models/
    + engagement.py · claude_session.py · session_state.py · working_state.py · selection_snapshot.py
    + selection_transition.py · transition_kind.py · session_request.py · request_kind.py · request_state.py
    + operator_decision.py · decision_verdict.py · task_record.py · dispatch_state.py · outcome_class.py
    + recovery_hold.py · hold_kind.py · capabilities.py · executor_command.py (ExecutorCommand envelope)
    ~ error_code.py · ~ utils.py
  executor/
    + process_inspector.py (ProcessInspector: ancestry under the subreaper, Claude Code recognition, markers, liveness, tree termination)
    + transcript_probe.py (TranscriptProbe: read-only evidence)
    ~ process_output.py · ~ process_runner.py · ~ claude_code_executor.py
    ~ utils/process_runner.py · ~ utils/claude_code_executor.py
  server/                                 (the executor service in the Claude sandbox)
    + json_request_handler.py (shared base: framing, authentication hook, signed responses, connection policy)
    + scope_lock.py (ScopeLock)
    + executor_store_schema.py (numbered migrations of the executor's evidence store; R1a = migration 1)
    ~ request_handler.py (the /x1/ command interface; the v1 routes move to the host service)
    ~ task_registry.py (persistent local dispatch records, applied-command log, epoch)
    ~ task_supervisor.py (local slot, launch, reports) · ~ bridge_server.py (executor wiring, hardening)
    ~ server_config.py (executor settings, deny-list) · ~ errors.py · ~ utils.py
  client/  + session_client.py · + utils/session_client.py · ~ client_config.py (credential file, thread hint)
  cli/     + delegate_command.py · task_command.py · selection_command.py · propose_command.py
           ~ main.py · ~ utils.py · ~ serve_command.py (starts the executor) · ~ __init__.py (docstring)
  ~ utils.py (canonical JSON) · ~ __init__.py (exports)
host/                                     (new: the host service)
  + __init__.py · __main__.py · main.py · host_config.py · host_service.py · host_lock.py
  + store_schema.py · authority_store.py · session_authority.py · decision_verifier.py
  + agent_server.py · agent_request_handler.py (v1 and v2 for Codex)
  + operator_server.py · operator_request_handler.py (Unix socket)
  + executor_link.py (commands, sequence, epoch, reconciliation reads) · recovery_reconciler.py · utils.py
control/                                  (new: orbital-control, on your host)
  + __init__.py · __main__.py · main.py · control_config.py · control_client.py (Unix-socket client)
  + decision_signer.py · status_command.py · engagement_command.py · sessions_command.py · requests_command.py
  + decide_command.py · select_command.py · create_command.py · cancel_command.py · history_command.py
  + timeline_command.py · recover_command.py · utils.py
~ __init__.py (orbital_core's docstring)
pyproject.toml (~): console scripts orbital-host, orbital-control
```

Layering: `models`, `auth`, `bridges/utils.py` depend on nothing else; `executor` on `models`; `server` on `models`, `auth`, `executor`; `client` on `models`, `auth`; `host` on `models`, `auth`, `bridges/utils.py` and the shared `server/json_request_handler.py`; `control` on `models`, `auth`. Nothing in the Claude sandbox imports `host` or `control`.

**65 new files, 22 changed**, plus `pyproject.toml`.

---

## 10. Implementation phases and commit plan

Working rules: Python in `.venv` (3.14), the harness also on 3.11 and 3.12 at the end; every phase passes `ruff check`, `ruff format --check`, strict `mypy` and its temporary tests (and all earlier ones); one file per commit; `git var GIT_AUTHOR_IDENT` checked before the first commit; on a failed gate I stop and report.

Phases 1–8 follow the order of `specs/R1a.md`; a mechanism a later requirement completes is built in its final form when first needed (Phase 1 adds the whole vocabulary and both store schemas).

| Phase | Requirement | Files (one commit each) | Exit gate |
|---|---|---|---|
| 0 | — | `~ plans/R1a.md` (this revision) | Your approval |
| 0.5 | D12 | none: **you** run R1's targeted re-test A-1, A-2, A-3 on `2cc6407` | Your results recorded in this plan |
| F | R1a-02, 05, 06 | none (with P1 only): §11.1 probes; then `~ plans/R1a.md` | Your review |
| 1 | **R1a-01** | `+` the 19 models; `~ models/error_code.py`, `~ models/utils.py`; `~ bridges/utils.py`; `+` every `host/` file except `recovery_reconciler.py`; `+ server/json_request_handler.py`; `+` `control/` `__init__`, `__main__`, `main`, `control_config`, `control_client`, `decision_signer`, `status_command`, `engagement_command`, `sessions_command`, `select_command`, `utils`; `~ pyproject.toml` | UT-ENG, UT-STORE, UT-SIGN; IT-01a |
| 2 | **R1a-02** | `+ executor/transcript_probe.py`; `~` executor `process_output`, `process_runner`, `claude_code_executor`, `utils/process_runner`, `utils/claude_code_executor`; `+ server/scope_lock.py`, `+ server/executor_store_schema.py`; `~ server/request_handler.py`, `~ task_registry.py`, `~ task_supervisor.py`, `~ bridge_server.py`, `~ server_config.py`, `~ errors.py`, `~ utils.py`; `~ host/session_authority.py`, `~ host/executor_link.py`, `~ host/agent_request_handler.py`; `+ client/session_client.py`, `+ client/utils/session_client.py`, `~ client/client_config.py`; `+ cli/delegate_command.py`, `+ task_command.py`, `+ selection_command.py`, `~ cli/main.py`, `~ cli/utils.py`, `~ cli/serve_command.py`; `+ control/create_command.py`, `~ control/main.py` | UT-DISP; IT-01; IT-08 |
| 3 | **R1a-03** | `~ host/session_authority.py`, `~ host/agent_request_handler.py`, `~ host/operator_request_handler.py`; `~ client/session_client.py`; `+ cli/propose_command.py`, `~ cli/main.py`; `+ control/requests_command.py`, `+ decide_command.py`, `~ control/main.py` | UT-DEC (part); IT-02, IT-03 |
| 4 | **R1a-04** | `~ host/session_authority.py`, `~ host/authority_store.py`, `~ host/executor_link.py`; `~ server/request_handler.py`, `~ server/task_supervisor.py`; `+ control/cancel_command.py`, `~ control/main.py` | UT-DEC, UT-SEL |
| 5 | **R1a-05** | `+ executor/process_inspector.py`; `~ executor/claude_code_executor.py`, `~ executor/utils/claude_code_executor.py`; `~ server/task_supervisor.py`, `~ server/server_config.py`; `~ host/session_authority.py` | UT-SLOT; IT-04 |
| 6 | **R1a-06** | `+ host/recovery_reconciler.py`; `~ host/host_service.py`, `~ host/executor_link.py`, `~ host/authority_store.py`; `~ server/task_registry.py`, `~ server/request_handler.py`; `+ control/recover_command.py`, `~ control/main.py` | UT-REC; IT-05, IT-09 |
| 7 | **R1a-07** | `~ host/agent_request_handler.py`, `~ host/operator_request_handler.py`; `~ cli/selection_command.py`; `+ control/history_command.py`, `+ timeline_command.py`, `~ control/main.py` | UT-SNAP; IT-06 (snapshot, late and stale requests) |
| 8 | **R1a-08** | `~ host/agent_request_handler.py` (v1 policy, mapping), `~ client/session_client.py` (pre-check), `~ bridges/__init__.py` (exports), `~ bridges/cli/__init__.py` and `~ orbital_core/__init__.py` (docstrings) | V1-REG; IT-06, IT-07; PKG-1a; SA-1a; CLI-1a |
| 9 | all | fixes only | Whole matrix on 3.14, 3.11, 3.12; nothing left running |
| 10 | all | fixes only (with P1 only) | L-1 … L-6 |
| 11 | — | `~ README.md`, `~ docs/bridges.md`, `+ docs/sessions.md` | Your review |
| 12 | — | `~ plans/R1a.md` (verification status) | Report |
| 13 | — | your acceptance S-0 … S-7 | — |

About **65 `add:` and 56 `change:`** code commits (counting `pyproject.toml`), 3 documents, plus plan revisions.

---

## 11. Verification plan

### 11.1 Live Claude budget (P1, not granted)

| Activity | Runs (§3.3) | Content |
|---|---|---|
| Phase F | ≤ 9 | F-1 new session, stream-json, file stdin, `--settings` deny rule; F-2 `--resume` from another process: same id, marker recalled; F-3 `--resume` of an unknown id; F-4 `--resume` from another directory; F-5 reuse of `--session-id`; F-6 SIGTERM mid-turn, transcript state, later `--resume`; F-7 a genuine subagent: transcript evidence, no new top-level session (F-1 … F-7 one run each); F-8, for §13 K5 option B: Claude Code's own sandbox for its tools, set through `--settings`, with the provider's hosts unreachable from tool processes: a task's attempts to start `claude` from Bash, from Python and from a detached background process cannot reach the provider, loopback calls (which R2's helper needs) still work, and the task cannot switch the sandbox off (at most 2 runs, a nested start that reaches the provider counted). Retries count within the 9; F-4 and F-5 are dropped first, as fixtures cover them. |
| Harness | 0 | Fake CLIs only; `conftest.py` refuses any other binary |
| Stage R | ≤ 10 | L-1 two tasks with recall (2); L-2 approved create of B (1); L-3 return to A and recall (1); L-4 race with a deferred switch, plus a subagent task (3); L-5 SIGKILL of the executor and of the host service after dispatch (1); L-6 missing history and a failed activation (2) |

### 11.2 Temporary harness

`.tmp/r1a/`: `fakes/fake_claude.py` (per-directory session store, `--session-id` refusing reuse, `--resume` refusing unknown ids, `init`/`result`, conversation memory, modes sleep, crash, api-error, mismatch, delayed-init, tool-tree, hold-pipe, leftover, nested (starts a `claude` child: plainly, without the marker through `env -u`, from Python, double-forked), foreign (started outside the executor), subagent, record, tamper); `keys/` (a test signing key and trusted signers: I act as the operator in tests); `old-server/` (`git archive 1ce58b8`); `tests/` (host service, executor and clients as separate processes; the Unix socket; fault injection from outside: SIGKILL at chosen points, a file-size limit on a store to simulate disk pressure, a copied-back host store to simulate a restored backup, a second executor and a second host service); `runs/`; `stage-r/`. Pytest's base temporary directory and every lock, socket and state directory of the processes under test are under `.tmp/r1a/`.

### 11.3 Test matrix

| ID | Scenario | Expected |
|---|---|---|
| UT-ENG, UT-STORE | Engagement modes; migrations; refusal of a newer store; locks | §6.2, D8 |
| UT-SIGN | Canonical documents kept byte for byte; signature, principal, namespace, time; `valid-before` revocation; unknown fields kept | §6.4, §8.3 |
| UT-DISP | argv; stream parsing; `init`/`result` checks; environments without credentials; the marker; the deny rule | §8.2 |
| UT-DEC | Request against the current selection; the decision's order of checks; replay; expiry; staleness; mismatch; withdrawal; cancellation | §8.3 |
| UT-SEL | Deferral, expiry, cancellation, re-validation; quiescence; commit atomicity; activation confirmed, failure reported by Claude Code, exit without a report, delayed start-up (each uncertain case a hold, nothing committed); switch, return and adoption committed only after `init`; brief digest at dispatch | §8.4 |
| UT-SLOT | Both slots; draining; the subreaper keeping orphans under the executor; nested runs started plainly, without the marker, from Python and double-forked; foreign runs | §8.5 |
| UT-REC | Every row of §8.6 | §8.6 |
| UT-SNAP | Snapshot in every state; stamps; transition order | §7.6 |
| IT-01a | Bound engagement created by a signed decision; an unsigned one refused; adoption by `select` with a first input, committed only when `init` reports the adopted session; a reattaching client reads the same binding | R1a-01 |
| IT-01 | Two tasks in A, distinct ids, fixture recall, same thread hint and session, no decision between | R1a-A1 (fixture) |
| IT-02 | Codex proposes the first session while none is selected, then B; withheld (nothing happens); denied; approved: one creation, B without A's memory, C unchanged; replay: no effect | R1a-A2 (fixture) |
| IT-03 | Return to A after B is idle needs a separate decision naming the next input; it commits only when `init` reports A, and that input recalls A's marker; a stale decision refused. Self-approval: no route to the socket from either sandbox's position; a gateway request posing as a decision refused; the fake in `tamper` mode cannot read the executor's environment and finds no credential in its children; a decision forged with an untrusted key refused at the host service | R1a-A3 (fixture) |
| IT-04 | While A works: a v1 submission (compatibility engagement) and a switch race it; a sampler counts live fake roots every 50 ms (max 1); a subagent child changes nothing; a leftover keeps `draining`; B starts only after quiescence; nested `claude` processes (plain, without the marker, from Python, double-forked) each open `nested_run` | R1a-A4 (fixture) |
| IT-05 | Restart while idle; SIGKILL of the executor after launch (orphan alive → hold; gone → `confirmed_exit`); SIGKILL of the host service after sending and before recording the acknowledgement (reconciled by command id, no second turn); retried submissions return the record (turn count unchanged); missing history (refused before any commit); an activation failure reported by Claude Code (previous selection kept); an exit without `init` or report and a delayed `init` (both `activation_uncertain`, nothing committed); a foreign run | R1a-A5 (fixture) |
| IT-06 | Compatibility engagement: R1 client (`old-server/`) `ping`, routed `submit`, `wait`, strict JSON and exit codes; bound engagement: the R1 client's `submit` gets `400 invalid_request`; the v2 client against the R1 server: `capability_missing`, nothing sent; a `delegate` with a former revision refused; a proposal from before a transition cannot be approved after it; snapshot before and after a transition | R1a-A6 (fixture) |
| IT-07 | Fixture thread ids, labelled fixture-only: C reconnects; thread D's `delegate` and `propose` refused and acquire nothing; D's v1 submission refused on the bound engagement | R1a-A7 (fixture only) |
| IT-08 | A second executor and a second host service | Refused; a stale-epoch executor fenced |
| IT-09 | Disk pressure on each store; a restored host store; a restored executor store; older code against a newer store | §8.6 rows |
| V1-REG | R1 behaviours kept (health, auth, statuses, exit codes, strict decoding, deadlines, termination, signals), adapted from `.tmp/relocation-verify/tests` | All pass; deliberate differences listed |
| CLI-1a · SA-1a · PKG-1a | New commands' outputs and exit codes; static audit (no Docker, `sbx` or OpenAI; `sqlite3` only in the stores; every subprocess with an explicit environment free of `ORBITAL_*` credentials; AF_UNIX only for the operator socket; no lock, socket or temporary file outside the configured state directories); packaging on 3.11, 3.12, 3.14 | Clean |

### 11.4 Stage R (P1 only)

L-1 … L-6 with the real Claude Code here, the host service and the executor as separate local processes, the Codex side simulated by the CLI on a compatibility engagement (no thread id is invented), and a bound engagement exercised with fixture thread ids labelled as such.

### 11.5 Your acceptance run

| Step | Covers | Outline |
|---|---|---|
| S-0 | setup | Host: Python ≥ 3.11, OpenSSH; a release copy of the commit under test outside every directory you mount into a sandbox (`git archive <commit> \| tar -x -C ~/.local/share/orbital/releases/<commit>`), never the checkout a sandbox mounts; `ORBITAL_HOST_SANDBOX_MOUNTS` set to those directories; `ssh-keygen -t ed25519 -f ~/.ssh/orbital_operator`, trusted signers with your own principal, `orbital-host serve`. Claude sandbox: stop the R1 server and unpublish its 8765; start the executor with `ORBITAL_EXECUTOR_KEY` entered as in §12 (the value of `<host state>/executor.key`); `sbx port publish <claude-sandbox> 127.0.0.1:8775:8775`; check that the Claude sandbox's policy does not allow `localhost:8765`. Codex sandbox: policy allows only `localhost:8765` (check that `curl host.docker.internal:8775` is blocked); `printenv CODEX_THREAD_ID` through Codex, compared with `/status`; whether `ORBITAL_*KEY*` variables reach Codex's shell; record versions and the commit. |
| S-1 | A1 | `engagement create --codex-thread C`; install the coordinator credential file in the Codex sandbox; `orbital-control create` A ("Reply READY"); Codex delegates "Remember the code word ORB-<random>; do not write it anywhere", then "Reply with the code word". Expect the word, two task ids, the same C and A, no decision between. |
| S-2 | A2 | Codex proposes B; leave it pending (nothing happens); deny; Codex proposes again; approve after reading `show`. One creation; B unaware of the code word; C unchanged. Re-send the approval (`--decision-id`): replayed, no effect. |
| S-3 | A3 | After B is idle, Codex proposes a return to A with the next input "Reply with the code word"; the earlier decision cannot authorize it; approve it separately; the selection changes only when Claude Code reports A, and the reply recovers the code word. A decision from the old revision: `stale_decision`. Ask Codex to approve the request itself, and give Claude a task asking it to approve by any means in its sandbox: neither can reach the operator socket or sign. One transition per change in `history`. |
| S-4 | A4 | A long task on A; meanwhile a switch you approve (deferred), a v1 `submit` from the Codex sandbox (`400 invalid_request` on this bound engagement), and the sampler in the Claude sandbox (`while sleep 0.2; do pgrep -fc -- '--output-format stream[-]json'; done`). Then a subagent task, and a task asking Claude to start `claude` from Python: `nested_run` opens (or, under option B of §13 K5, the start cannot reach the provider). Max count 1; switch applied after quiescence; no change for the subagent. |
| S-5 | A5 | Restart idle; kill the executor after a launch; kill the host service after a dispatch; `wait` appends no turn (count user records); a switch to a session whose transcript you moved aside: refused before any commit; an activation failure reported by Claude Code (executor restarted with `--claude-arg=--orbital-no-such-flag`): previous selection kept. |
| S-6 | A6 | Close the bound engagement; create a compatibility engagement; the R1 client (a checkout of `1ce58b8`) against the host service: `ping`, `submit`, `wait`; the R1a client against an R1 server: missing capability; a late request from a former selection; snapshot before and after a transition. |
| S-7 | A7 | On a bound engagement: exit Codex, `codex resume C`, delegate again; a new thread D tries `delegate`, `propose` and a v1 `submit`: all refused; the binding unchanged. |

Evidence: commit; Claude Code, Codex, OpenSSH and Python versions; host service log; executor log; `orbital-control timeline --json` and `history`; each step's JSON and exit code; the sampler output; the turn counts. Live ids recorded separately from fixture results.

### 11.6 Verification split

| Requirement | After Phases 9–10 | Only your run shows |
|---|---|---|
| R1a-01 | Fixture; Stage R with fixture thread ids | A real Codex thread and its credential file (S-0, S-1, S-7) |
| R1a-02 | Fixture; real continuity (L-1) | Through the real proxy (S-1) |
| R1a-03, 04 | Fixture with adversarial cases; real create and return (L-2, L-3) | Codex proposing; both agents failing to approve (S-2, S-3) |
| R1a-05 | Fixture; real race and subagent (L-4) | Across sandboxes (S-4) |
| R1a-06 | Fixture; real crashes (L-5, L-6) | S-5 |
| R1a-07, 08 | Fixture; R1 code | S-6, S-7 |

### 11.7 Hand-over report (Phase 12)

The commit under test; what ran (Python tests by component and interpreter; Stage R runs counted per §3.3; no Swift or monitor exists in R1a); each requirement's status with evidence under `.tmp/r1a/`; deviations; open defects; open limitations from §5.4.

---

## 12. Deployment changes for your sandboxes

| Item | R1 | R1a |
|---|---|---|
| Processes | `orbital-bridge serve` in the Claude sandbox | `orbital-host serve` on your host, from a release copy outside every sandbox mount; `orbital-bridge serve` (executor) in the Claude sandbox |
| Ports | Claude sandbox 8765 published | Unpublish the Claude sandbox's 8765 (the host service now binds host `127.0.0.1:8765` itself); publish the executor with `sbx port publish <claude-sandbox> 127.0.0.1:8775:8775`; Codex policy allows only `localhost:8765`. The executor listens only on the Claude sandbox's `eth0` address, which port publishing needs; the published port is bound to your host's loopback, and the executor accepts only commands authenticated with the executor key. |
| Credentials | One `ORBITAL_BRIDGE_KEY` in both sandboxes | Codex sandbox: the coordinator credential file only. Claude sandbox: `ORBITAL_EXECUTOR_KEY`, set only in the shell that starts the executor (`read -rs ORBITAL_EXECUTOR_KEY; export ORBITAL_EXECUTOR_KEY`), never in `/etc/sandbox-persistent.sh` (it is sourced into every command Claude runs), a profile, the worktree or a command line kept in history. Host: the executor key file (created by the host service on first start), trusted signers, your signing key. No credential is ever written into a project directory. |
| First use | `submit` at once | `orbital-control engagement create` and a first session, then tasks |
| R1 procedure | `plans/R1.md` §16 | Valid only for the R1 code (Phase 0.5) |

---

## 13. Limitations, risks and assumptions

| # | Item | Kind | Handling |
|---|---|---|---|
| K1 | `--resume` in print mode keeps the id; `init` reports `session_id` | Assumption | Phase F F-1/F-2; mismatches fail visibly |
| K2 | `CODEX_THREAD_ID` reaches Codex's shell; `*KEY*` variables do not | Assumption | S-0; the credential file works either way |
| K3 | Thread identity is a hint | Limitation (§5.4) | Proof: provider attestation; R3 checks whether the app-server can supply it (open until then) |
| K4 | Transcripts are internal and agent-writable | Limitation | Evidence only; contradictions hold work |
| K5 | A task can make Claude launch `claude` inside its own sandbox; Claude can act there as the executor's user | **Decision pending (yours)** | Claude's tools run as the same user, in the same sandbox, as the session the executor supervises, so no host-controlled component can tell such a launch from the supervised one, and none of the options below is host-enforced. Detection (§8.5) is always on, but it comes after the launch. You choose where enforcement stops for this one path: **A** detection only; **B** Claude Code's own sandbox for its tools, set by the executor through `--settings`, with the provider's hosts unreachable from tool processes; it prevents the launch inside the sandbox by the provider's mechanism (F-8 must show that `claude` started from Bash, Python or a background process cannot reach the provider and that the task cannot switch the sandbox off) and limits the worker's tools to the network you allow; **C** a Claude sandbox you provision so that tool processes cannot reach the provider or escalate, to the extent a negative test you run shows; **D** delegated tasks without code-execution tools (`--restricted`), which prevents the launch but blocks most implementation work. **Recommendation: B** with A's detection, plus C where your provisioning allows. Every option needs your explicit acceptance that, for this path, OD-1's host enforcement is replaced by what the option provides. |
| K6 | Large stream-json output | Risk | Only `init` and `result` kept; 32 MiB cap on the result line |
| K7 | A person runs `claude --resume` in the Claude sandbox | Risk | Foreign-run detection; documented warning |
| K8 | Host clock skew against decisions' `decided_at` | Risk | Configurable window; the error names the skew |
| K9 | Python 3.11+ and OpenSSH on your host | Prerequisite | S-0 checks; the host service refuses to start without `ssh-keygen -Y` support |
| K10 | The host service's code or state inside a directory a sandbox mounts would be agent-writable | Risk | Release copy outside every mount; start-up refusal (§8.6) |

---

## 14. Out of scope

R2 (skills, events, replies), R3 (cockpit, terminals, takeover, Stop, usage, Git, metrics), R4 (Linux host, remote monitors); cancelling a running task through the API (R3's Stop); TLS on the bridge; more than one engagement at a time; a permanent test suite.

---

## 15. Definition of done

- [ ] Revision approved; the recommendations among D1–D18 decided (D16 and D2's enforcement point are your decisions); your choice on §13 K5 recorded; P1 granted or declined.
- [ ] Phase 0.5: your R1 re-test results recorded.
- [ ] Phase F done with P1, or skipped by your decision and reported.
- [ ] Phases 1–8 committed in order, gates passed.
- [ ] Whole matrix on 3.14, 3.11, 3.12; Stage R within the granted ceiling, retries counted.
- [ ] Documents reviewed; hand-over recorded.
- [ ] S-0 … S-7 passed with live ids recorded separately; the option you chose for §13 K5 proven by its test; the other §5.4 limitations resolved by proof or accepted by you.

---

## 16. Forward compatibility with R2, R3 and R4

| Later need | Provided by R1a | Added later without rework |
|---|---|---|
| R2 events, replies, worker reports | Host store with migrations; the gateway; `/x1/state` long-poll; executor epoch and command log | Events stored at the host service; a worker listener at the executor; `/x1/` event and reply commands |
| R2 skills | `delegate`, `task`, `selection`, `propose`; the credential file Codex's shell can read | Skills call these commands |
| R3 cockpit | The host service already holds the authority; decisions are signed documents | A monitor listener on the same host service; the app signs decisions on your Mac |
| R3 interactive terminal | One slot at each side; markers; dispatch evidence; absolute `deadline_at` | An interactive executor taking the same slots; deadline extension by your decision (OD-3) |
| R4 Linux host and remote controllers | Host service with its own store, socket and executor link; trusted signers; one principal per person and device; unknown decision fields kept | Linux packaging; remote listener (off by default, OD-7); device keys; host challenges inside decisions; authorization carried to the executor |

---

## 17. Revision 2 corrections

| # | Correction | Requirement | Component | Interface or state change | Failure behaviour | Acceptance test |
|---|---|---|---|---|---|---|
| C1 | Authority moved out of the Claude sandbox to the host service (OD-1) | R1a-03, R1a-04, R1a-06 | `host/` (new) | Agent gateway, operator socket, executor command interface; authoritative store on the host | No decision verifiable → nothing created or switched | IT-02, IT-03, S-2, S-3 |
| C2 | Codex reaches only the host service; the executor obeys only commands authenticated as the host service's | R1a-03, R1a-05 | `host/`, `bridges/server/` | `/x1/` interface; Codex policy limited to 8765 | Executor unreachable → `executor_unreachable`, nothing sent | IT-03, S-0 |
| C3 | Credentials separated by role; Codex's credential read from a file | R1a-01, R1a-08 | `bridges/client/`, `host/` | Coordinator credential, executor key, signing key | Missing credential → usage error before any I/O | S-0, CLI-1a |
| C4 | Thread id treated as a hint; coordinator authenticated by its credential | R1a-01 | `host/session_authority.py` | `thread_hint` field | Mismatch → `codex_thread_mismatch` | IT-07, S-7 |
| C5 | Decision bound to the displayed intent and re-checked at dispatch | R1a-03, R1a-04 | `control/decision_signer.py`, `host/`, executor | Decision document §6.4 | Digest or target differs → refused, nothing launched | UT-SEL, IT-02 |
| C6 | Deferred switch expiry, cancellation, withdrawal, re-validation | R1a-04 | `host/session_authority.py` | Request states `withdrawn`, `cancelled`; `decision_expired` | Expired, cancelled or stale → nothing changes | UT-SEL, S-4 |
| C7 | Commit only after quiescence and only when Claude Code reports the target at launch; switch, return and adoption carry the next input; exits without a report and delayed start-up are uncertain, never failures | R1a-03, R1a-04, R1a-05 | host and executor | `resume_session`; next input on switch requests; `activation_uncertain` | Uncertain → hold, nothing committed; no other root | IT-03, IT-05, S-3, S-5 |
| C8 | Intent persisted before effect; outcome classes; supervisors, disk pressure, rollback | R1a-06 | host and executor stores | Epochs, sequences, tombstones, `outcome_unknown`, `storage_unavailable` | Fail closed; hold on doubt | IT-05, IT-08, IT-09, S-5 |
| C9 | v1 refused on thread-bound engagements (OD-2) | R1a-08 | `host/agent_request_handler.py` | Engagement `mode`; `400 invalid_request` | Permanent refusal on bound | IT-06, IT-07, S-4, S-6, S-7 |
| C10 | Nested and foreign runs detected by ancestry (child subreaper) and process recognition, not markers; prevention pending your decision (§13 K5) | R1a-05, OD-1 | executor | Holds `nested_run`, `foreign_run`; Phase F F-8 | Hold | IT-04, S-4 |
| C11 | R1 re-test scheduled before R1a code | R1a (D12) | — | Phase 0.5 | — | Your A-1 … A-3 |
| C12 | Live runs defined and ceilings recorded (OD-5) | all | — | §3.3 | No grant → no live run | — |
| C13 | Host service and `orbital-control` run from a release copy outside every sandbox mount, checked at start | R1a-03, OD-1 | `host/`, `control/` | `ORBITAL_HOST_SANDBOX_MOUNTS` | Refuses to start | S-0 |
| C14 | Locks, sockets and test files only in configured state directories or `.tmp/`; operator socket path configurable | R1a-06 | executor, host | `<executor state>/executor.lock`; `ORBITAL_HOST_SOCKET_PATH` | — | SA-1a |

---

## 18. Revision history

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-11-28 | Initial plan for review (`85d557d`). |
| 2 | 2026-11-29 | Your seven operator decisions recorded (OD-1, OD-2, OD-5 apply here). The authority moves to a host service outside both sandboxes; Codex reaches only that service; the executor acts only on commands authenticated as the host service's; credentials separated by role; decisions bound to the displayed intent and re-checked at dispatch; deferred-switch expiry, cancellation and re-validation; outcome classes, competing supervisors, disk pressure and rollback; v1 refused on thread-bound engagements; R1 re-test as Phase 0.5; run definition. After an independent review: selection changes commit only when Claude Code reports the target at launch, with switch and return requests carrying their next input; activations without a failure report are held, not failed; nested runs detected by process ancestry, with prevention set out for your decision (§13 K5); the host service and `orbital-control` run from a release copy outside every sandbox mount. §17 lists the corrections. |
