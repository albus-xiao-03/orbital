# R1a Implementation Plan — engagement binding and Claude session continuity

> **Status:** Revision 3, for your review. Nothing is implemented. Four gates apply in order (§3.4): plan approval, offline fixture work, live-test permission, release acceptance. This revision changes no code and runs nothing live.
> **Implements:** `specs/R1a.md` (R1a-01 … R1a-08, acceptance R1a-A1 … R1a-A7) · **Builds on:** R1 as implemented in `orbital_core.bridges` at `1ce58b8` · **Governed by:** `CONSTRICTION.md`, which overrides this plan, every decision in it and every permission recorded in it.
> **Branch:** `dev/advance` · **Revision 1:** `85d557d` (2026-11-28) · **Revision 2:** `b55a739` (2026-11-29) · **Revision 3:** 2026-11-30, after your nine operator decisions (§5.1). §17 lists every correction with its test and closing evidence.
> **Plan family:** `plans/R1a.md` → `plans/R2.md` → `plans/R3.md` → `plans/R4.md`, released in that order. Each plan stands on its own; §16 lists what later plans extend.
> **Labels used in this plan:** **Operator decision** (OD-n): settled by you; never reopened here. **Recommendation**: my technical proposal, awaiting your approval. **Assumption**: not yet established, with the evidence that will settle it. **Request**: a future permission request, not granted. **Granted permission**: a permission you gave earlier, with its date. **Open**: a requirement this plan cannot yet show to be met, with its blocker and the smallest verification that could close it. Tests are **planned** unless marked **verified**, with their evidence. In protocol text, a *verified* response (for example verified `400 invalid_request`) is R1's term for a reply whose authentication the client checked; it is not a test label.
> **Words used:** *host service* is `orbital-host`, on the machine that runs the sandboxes, outside them; *gateway* is `orbital-gateway`, the provider gateway outside the agent sandboxes (§5.7); *executor* is `orbital-bridge serve` inside the Claude sandbox; *coordinating agent* is Codex, which the specification calls the coordinator; *operator* is you.

## Contents

1. [Summary](#1-summary)
2. [Starting point](#2-starting-point)
3. [Compliance, permissions and gates](#3-compliance-permissions-and-gates)
4. [Requirements traceability](#4-requirements-traceability)
5. [Architecture and decisions](#5-architecture-and-decisions)
6. [Identities, times and domain model](#6-identities-times-and-domain-model)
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
17. [Revision 3 corrections](#17-revision-3-corrections)
18. [Revision history](#18-revision-history)

---

## 1. Summary

R1 starts a fresh Claude Code session for every task. R1a gives ORBITAL one **engagement**: one bound top-level Codex thread and one selected Claude conversation in which ordinary tasks continue. Codex can propose a fresh conversation or a return to a retained one; only your explicit decision can make it happen, and nothing the agents can write decides or bypasses that.

- **Authority and records on the host (OD-1).** The host service, on the machine that runs the sandboxes and under your account, keeps the engagement binding, trusted signers, decisions, replay records and task ledger. Codex reaches only its gateway; the executor in the Claude sandbox acts only on commands from it. Your decisions are SSH-signed documents that contain everything you approve, the full first brief included, and the authority refuses any field it does not understand.
- **Prevention before it happens (OD-1).** Under your network policy, the Claude sandbox reaches the model provider only through the provider gateway, which you run outside both agent sandboxes. The gateway forwards a model request only for an open dispatch of the selected session, in the one conversation the dispatch started, with the approved first input. A `claude` that a task starts through Bash, Python or a background job, a resume of another session, or a raw model call is refused before it reaches the provider. Ordinary coding tools and genuine subagents keep working. Process-ancestry detection and Claude Code's own tool sandbox supplement this; neither is relied on.
- **Thread proof (OD-8).** A thread-bound request (delegate, propose, withdraw) is admitted only if the gateway saw that exact command emitted by the model of thread C in C's provider conversation, once. Another Codex thread in the same sandbox cannot obtain that attestation by supplying C's id.
- **Feasibility is stated, not assumed.** Both guarantees depend on facts I could check only statically (§2.3): that each CLI routes model traffic through the gateway with your sign-in type, and that requests carry the identities the rules use. Phase F and your S-0 settle them. Each requirement stays **open** until its gates pass, and one residual case of OD-8 needs a provisioning check (§5.7).
- **Tasks are turns of the selected session, under one canonical deadline.** Each task keeps its own id. Its absolute `deadline_at` is fixed once, when the host opens its dispatch, and is enforced by the executor and by the gateway; request expiry and approval expiry are separate and named.
- **Applied once, committed only when confirmed.** A selection change commits only after Claude Code reports the target at launch. Denial, expiry, staleness and replay change nothing. A switch approved while Claude works waits, expires, can be cancelled and is re-validated.
- **Recovery without duplicate turns.** A command is re-sent only when the gateway's durable journal shows that its dispatch never reached the provider and is closed; otherwise the outcome is unknown, conflicting work is held, and nothing is replayed.
- **R1 kept on the wire; legacy access narrowed (OD-2).** v1 submissions are refused on your thread-bound engagement and served on compatibility engagements; a pruned v1 task answers with R1's own retention meaning.
- **Verification.** A temporary harness with fake CLIs and a fake provider behind the real gateway covers every rule. Live Claude runs need your separate grant (at most 19, §3.2), and none is authorized. Live Codex and host-level steps are yours.

---

## 2. Starting point

### 2.1 Project state on 2026-11-30

| Item | State |
|---|---|
| R1 | Implemented in `orbital_core` (46 modules; standard library only). Fix round 1 done. Your targeted re-test (A-1 D-9, A-2 D-7, A-3 D-2) is pending and is scheduled on the unchanged R1 code before any R1a code (Phase 0.5). |
| Branch | `dev/advance` at `b5ca0c1`: R1 code identical to `1ce58b8`, plus the plan files. No change since revision 2. |
| Environment | `.venv` (Python 3.14.10); uv Python 3.11.18 and 3.12.16; OpenSSL 3.5.9; OpenSSH 10.0; Claude Code 2.1.332; Codex CLI 0.172.0, not logged in. |

### 2.2 What R1 does today that R1a changes

Paths are relative to `orbital_core/bridges/`. Line numbers are those of `1ce58b8`; they match the ranges the spec cites for `e005938`, which was not consulted.

| Behaviour | Where | Consequence for R1a |
|---|---|---|
| The client creates a fresh UUID per task | `client/bridge_client.py:62` | Kept: the task id stays the client's; it is no longer a session id. |
| The executor passes the task id to `--session-id` | `executor/utils/claude_code_executor.py:38-43`, `executor/claude_code_executor.py:67` | Replaced: the session id comes from the host's selection; `--resume` continues it. |
| Codex reaches the Claude sandbox's server directly; that server decides everything | R1 topology, `plans/R1.md` §5 | Replaced: Codex reaches only the host service; the executor acts only on its commands; model access goes through the gateway. |
| `--resume`, `--continue`, `--session-id` refused in `claude_args` | `server/server_config.py:40-50` | Kept and widened (§8.5). |
| The registry is in memory; `admit` rejects a second task while one runs | `server/task_registry.py:45-72` | Admission moves to the host service; the executor keeps a persistent evidence record. |
| A crash orphans the Claude process; descendants are tracked only in memory | `server/task_supervisor.py:33-81`; `executor/process_runner.py` | The executor becomes a child subreaper, so every process a run starts stays under it; leftovers and orphans are reconciled (§8.5, §8.6). |
| The v1 health body must be exactly `{"service": "orbital-bridge", "protocol_version": "1"}`; v1 codes and keys are decoded strictly | `client/utils/bridge_client.py:112-121`; `models/error_code.py`; `models/task_result.py:86` | The host service answers v1 byte-for-byte; v1 routes never carry a new code or key. |
| One key for everything, held in both sandboxes | `auth/`, `plans/R1.md` §9 | Separate credentials by role (§5.2); none of the privileged ones reaches an agent. |

### 2.3 Facts established while planning

No provider account was used and no CLI was run against a provider. Claude Code and Codex were inspected only through `--help`, the offline Codex schema and the strings of their installed binaries.

| Fact | Source | Use | Status |
|---|---|---|---|
| Claude Code 2.1.332 has `--resume`, `--session-id`, `--fork-session`, `--output-format stream-json`, `--settings`, `--plugin-dir`, `--restricted` | `claude --help` | Dispatch by exact id; deny-list | **Verified** (help text, 2026-11-29); behaviour confirmed in Phase F |
| Claude Code 2.1.332 supports an LLM gateway: `CLAUDE_CODE_USE_GATEWAY`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`; managed settings can forbid a gateway | Strings of the installed binary | The provider gateway (§5.7) is a provider-supported route | **Verified statically** (binary strings, 2026-11-30); working through it with your sign-in type is gate G-1 |
| Its model requests carry `X-Claude-Code-Session-Id`, `x-claude-code-agent-id`, `x-claude-code-parent-agent-id` and `x-claude-code-prompt-id` | Strings of the installed binary | Session, subagent and turn identity at the gateway | **Verified statically**; presence on every request is gate G-2 |
| Its own messages state that, from 2.1.317, "a Claude Code … gives itself a new session id when a session's command starts it", unless `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID` is set | Strings of the installed binary | A `claude` started by a task's tools presents a new session id | **Verified statically**; behaviour is gate G-2 |
| Codex 0.172.0 has a configurable model backend (`chatgpt_base_url`, default `https://chatgpt.com/backend-api/`, and `OPENAI_BASE_URL`) and per-request session identifiers | Strings of the installed binary | Routing thread C's model traffic through the gateway | **Verified statically**; working with your sign-in type is gate G-5 |
| Transcripts are JSONL under `~/.claude/projects/<escaped cwd>/<session>.jsonl`, with `sessionId`, `promptId` | Transcripts of the authorized runs of 2026-11-28 | Evidence only (agent-writable) | **Verified** on 2.1.322 runs |
| `ssh-keygen -Y sign/verify` signs standard input; a changed byte or another namespace fails; `valid-before` stops new signatures while `-O verify-time` still verifies earlier ones | Local checks, OpenSSH 10.0 | Signed decisions, revocation without invalidating history | **Verified** (`.tmp/plans-20261128/checks/`) |
| A non-dumpable process hides its environment from other processes of the same user; root is not stopped | Local checks, 2026-11-30, kernel 7.0.14 (`.tmp/plans-20261130/checks/nondumpable_check.out.json`, `nondumpable_root_check.out.txt`) | Executor hardening | **Verified** |

---

## 3. Compliance, permissions and gates

### 3.1 How the plan complies

| Rule | How |
|---|---|
| Layout | Python only, in `orbital_core/`: the existing `bridges/` plus `host/` (host service), `gateway/` (provider gateway) and `control/` (your command). No wrapper directories. |
| Git | Only `git add`, `git commit`, `git var GIT_AUTHOR_IDENT`, read-only `git log`/`show`/`diff`/`status`, and `git archive` of a commit of this branch. Never `config`, `push`, `branch`, `checkout`, `switch` or an equivalent; `reset` only with your explicit permission; no other branch. |
| Commits | One file and one whole-file operation per commit (`add:`, `change:`, `remove:`); code and documents separate. |
| Structure | One component per file; static helpers in the component's `utils.py`; producer and consumer of every changed message change in the same phase. |
| Tests | Temporary harnesses only, under `.tmp/r1a/`, never committed or deleted. The reusable dual-sandbox integration harness is a separate host-side component planned later; the fixtures here are scoped to R1a's own checks. |
| Temporary files | Only under `.tmp/r1a/`, including pytest's base directory and every lock, socket and state directory of processes under test. Program state of the services is not a temporary file of mine. |

### 3.2 Verification permissions

| # | Subject | Status | Content |
|---|---|---|---|
| P1 | Your Claude account | **Request — not granted** (OD-5) | A separate grant before developer-run live Claude testing for R1a, ceiling **19 runs** (Phase F at most 9, Stage R at most 10), retries included, counted as §3.3 defines. Credentials are never read, printed or copied; the recording gateway relays authentication headers without logging them. If not granted, Phase F and Stage R are skipped and §11.6 reports the provider contract as unverified. |
| P2 | Codex CLI | **Granted permission** (2026-11-28), offline only | Installed files, `codex --help`, `codex app-server generate-json-schema`, binary strings. No login, no account, no live run. |
| P3 | Live Codex verification | **Operator decision OD-5**: performed by you | Every step that needs a logged-in Codex (§11.5), including gates G-5 and G-6. |
| P4 | Host-level operations | **Operator decision** (standing rule): performed by you | Network policy, published ports, the gateway's placement (§5.7), your host's Python and OpenSSH, your signing key. I never run `sbx` or `docker`. |

### 3.3 What counts as a live run (OD-5)

| Counted as one run | Not a run |
|---|---|
| Each start of a `claude` process that can send a prompt to the provider, whether I start it or a run I started is instructed to start it (a nested start), whether it succeeds, is refused by the gateway, fails before the API, or is a retry | `claude --version`, `claude --help` |
| Each prompted resume (`claude -p … --resume <id>`) | Starting an interactive process without submitting a prompt (R3) |
| Each prompt submitted into an interactive Claude process (R3) | Subagents spawned inside a run (part of that run) |
| | Token use: recorded per run from the provider's report, never a ceiling unit |

### 3.4 Gates

| Gate | What it allows | Who | Requires |
|---|---|---|---|
| G0 Plan approval | Phases 1–9 (code, fixtures) | You | This revision approved, recommendations decided |
| G1 Offline fixture work | Merging phases | Me | Each phase's gates (§10) on fixtures only; no provider contact |
| G2 Live-test permission | Phase F and Stage R | You | Your P1 grant, with its ceiling |
| G3 Release acceptance | R1a accepted | You | S-0 … S-7 passed; feasibility gates G-1 … G-6 passed or their requirements left open by your decision (§5.7); Phase 0.5 recorded |

Passing G1 says nothing about G2 or G3; a fixture result is never reported as live evidence.

---

## 4. Requirements traceability

### 4.1 Requirements

| Req | Short form | Design element | Verified by (all planned) |
|---|---|---|---|
| R1a-01 | Stable engagement; bind the Codex thread and the selected Claude root; operator starts or selects the first session; Codex's first creation uses the same path; reattach recovers the binding; no workaround through another engagement or client | Engagement record and coordinator credential at the host; thread proof by gateway attestation (OD-8, §5.7); `orbital-control engagement create`, `select`, `create` | UT-ENG, UT-ATT; IT-01a, IT-02, IT-07; S-1, S-6 |
| R1a-02 | Distinct task id; ordinary tasks as turns of the selected session by verified provider id; record task, session, thread, dispatch evidence; resume across processes; fail visibly on mismatch; exact identity | Host task ledger; dispatch opened at the gateway; `--resume`/`--session-id`; `init` and `result` checks; gateway journal (§8.2) | Phase F; UT-DISP; IT-01; L-1; S-1 |
| R1a-03 | Operator-only interface; Codex requests create-and-select or switch; show current, target, purpose, next input; one decision covers create plus selection; each later switch separately; continuing needs no approval; nothing else grants consent | Operator socket; signed decision documents containing the full next input (§6.4, §8.3) | UT-DEC, UT-SIGN; IT-02, IT-03; S-2, S-3 |
| R1a-04 | Bind and consume once; denial, expiry, staleness, replay change nothing; serialize; commit only when the old root is idle and the target verified; keep the last confirmed selection on failure or doubt; no double creation; fresh session from the brief; return restores history | Decision = request = current; approved first task rechecked at dispatch and at the gateway; commit only when Claude Code reports the target (§6.6, §8.4) | UT-DEC, UT-SEL; IT-02 … IT-06; L-2, L-3; S-2, S-3, S-5 |
| R1a-05 | One executing top-level Claude session across every path; defer transitions; approval does not cancel work; idle sessions use no slot; subagents under their parent; forks are creations | Host and executor slots; **prevention at the gateway** (C1–C5, §5.7); ancestry detection as supplement (§8.5) | UT-SLOT, UT-GW; IT-04, IT-10; L-4; F-8; S-4 |
| R1a-06 | Persist binding, revision, decisions, dispatch information; exclude a second server; reconcile after restart and crash; hold on doubt; nothing creates or selects silently; never a second turn to recover | Host store; executor evidence store; gateway journal as independent evidence; locks, epochs, holds, tombstones (§8.6) | UT-REC; IT-05, IT-08, IT-09, IT-11; L-5, L-6; S-5 |
| R1a-07 | Versioned query; ordered transitions; stamped work; stale requests rejected; browsing leaves the selection alone | `/v2/selection`, `/v2/transitions`, `/v2/sessions`; stamps; revision checks (§7.6) | UT-SNAP; IT-06; S-7 |
| R1a-08 | Strict v1; separate versioned interface; legacy submissions only to the bound selection or rejected; old clients cannot change sessions; discovery before dispatch; no invented thread; network-only model | v1 byte-for-byte; v1 submissions only on compatibility engagements (OD-2); v1 retention answers (§7.7); `/v2/capabilities` | V1-REG; IT-06, IT-07; SA-1a; S-6, S-7 |

### 4.2 Acceptance

| ID | Evidence planned here | Needs your run |
|---|---|---|
| R1a-A1 | IT-01 (fixture), L-1 (real recall through the gateway) | S-1 with real thread C |
| R1a-A2 | IT-02, L-2 | S-2 |
| R1a-A3 | IT-03 (adversarial self-approval), L-3 | S-3 |
| R1a-A4 | IT-04, IT-10, L-4, F-8 | S-4 |
| R1a-A5 | IT-05, IT-09, IT-11, L-5, L-6 | S-5 |
| R1a-A6 | IT-06 (old server from `git archive 1ce58b8`; compatibility engagement) | S-7 |
| R1a-A7 | IT-07 (fixture thread ids, labelled as such) | **S-6 only**: it needs live Codex |

The **A → B → A** case runs through A1–A3: two tasks share context in A; an explicitly approved fresh B receives only its authorized brief; a separate decision returns to A with its next input and recovers A's history; the Codex thread stays C throughout.

---

## 5. Architecture and decisions

### 5.1 Operator decisions

Your decisions, recorded once here for the whole plan family; each later plan repeats those that apply to it. OD-1 … OD-7 keep their revision-2 numbers, with the content you settled on 2026-11-30; OD-8 and OD-9 are new. The second column maps each to the numbered decisions (1–9) and sections of your 2026-11-30 request.

| OD | Your item | Your decision | Applies in |
|---|---|---|---|
| OD-1 | 1 | **Prevention under operator authority.** An unauthorized top-level Claude creation or switch is prevented before it happens, including one a Codex delegation asks Claude to start through its own coding tools. Enforcement is under operator-controlled authority outside the agents' writable control. Ordinary coding tools and genuine subagents are preserved. Provider tool restrictions and after-the-fact detection may supplement enforcement. One approval may cover a disclosed create-and-select; a return needs fresh approval. | R1a §5.2–§5.7, §8.2–§8.5; R2, R3, R4 |
| OD-2 | 3 | **Legacy v1.** v1 submissions are rejected on thread-bound engagements; the strict v1 wire contract is kept on explicitly enabled compatibility engagements, with a permitted submission tested there. | R1a D7, D16, §7.7; R2-A4; R3 |
| OD-3 | 4 | **Absolute deadline.** The original absolute task deadline continues through human takeover, handback, monitor disconnection and remote link loss; only an explicit operator extension changes it. | R1a §6.6; R3 §6.6; R4 §7.5, §8.2 |
| OD-4 | 6 | **Quota after reset.** A documented non-billable refresh if available; otherwise the timestamped last reading shown stale until ordinary activity supplies a fresh one; never a paid turn to refresh a display. | R3 D19, §8.1 |
| OD-5 | Verification permissions | **Verification permissions.** A separate grant per release before developer-run live Claude testing; ceilings R1a 19, R2 13, R3 16, R4 4, retries included; runs as §3.3 defines; none authorized yet; live Codex verification and host-level operations are yours; the R2 logged-out skill-discovery probe permitted at its stage, isolated, without inherited provider credentials or provider networking. | Every plan's §3 |
| OD-6 | 7 | **Swift dependency.** One exactly pinned SwiftTerm dependency, conditional on an early genuine macOS build and terminal smoke test. | R3 D2, Phase F-M |
| OD-7 | 8, 9 | **Remote operation.** Remote listening is local-only by default; enabling it needs your explicit choice of a private interface and allowed network. An endpoint needs current host authorization when it commits a remote command for execution; during a partition, uncommitted queued commands stay held, input and Stop included; a revoked device's held commands are denied after reconciliation; the executor's local deadline continues. Full R4 acceptance needs separate real Fedora and Ubuntu evidence and the two-Mac scenarios; missing equipment leaves acceptance pending. | R4 throughout |
| OD-8 | 2 | **Thread proof in R1a.** A delegation is proven to come from the engagement's selected Codex thread; a different top-level thread sharing the sandbox cannot delegate as the selected thread even with the correct thread id. Not deferred to R3. | R1a §5.7, §8.1 |
| OD-9 | 5 | **Human-only Codex approvals.** A Codex tool approval addressed to a human needs a trusted human-only answer path; preauthorized tools keep their behaviour. If Codex supports one writer only, a visible handoff between composer and TUI is accepted, both keeping thread, history, in-flight turn and pending approvals; the composer works with the terminal hidden. | R3 §7.2, §7.3 |

### 5.2 Topology and trust boundaries

```
Your host (outside the agent sandboxes, your account)
  orbital-control ──(Unix socket, 0600)──▶ orbital-host serve (host service): binding, trusted signers, decisions,
    signs decisions (~/.ssh/orbital_operator)  │  replay records, task ledger, slot; store authority.sqlite3
                                               ├─ agent gateway 127.0.0.1:8765  (coordinator credential; v1 compat; v2)
                                               ├─ executor link ─▶ 127.0.0.1:8775 (executor key, epoch, sequence)
                                               └─ gateway link  ─▶ provider gateway control port (gateway key)
Provider gateway (orbital-gateway; operator-only placement, §5.7)
  model listener :8790 ◀── Claude sandbox (model traffic only)  ── forwards admitted requests ──▶ model provider
                       ◀── Codex sandbox (thread C's model traffic) ─ relays, observes tool calls ─▶ model provider
  dispatch registry · conversation chains · attestation ledger · durable journal
Codex sandbox                                          Claude sandbox
  Codex CLI, thread C (model backend → gateway)          orbital-bridge serve (executor, non-dumpable, child subreaper)
    shell: orbital-bridge delegate … - --heredoc <<'D'     ├─ listener <eth0>:8775: host commands only
    credential: ~/.config/orbital/coordinator.credential   ├─ dispatch store (evidence, not authority)
    policy: localhost:8765, :8790                          └─ claude -p … --resume <S>   (CLAUDE_CODE_USE_GATEWAY,
                                                               ANTHROPIC_BASE_URL → gateway /claude/<dispatch>)
                                                           policy: model host denied; localhost:8790 allowed
```

| Path | Who | Credential | Never holds |
|---|---|---|---|
| Codex sandbox → host agent gateway (`host.docker.internal:8765`) | Codex's shell tool | The engagement's **coordinator credential** (propose, delegate, read; it cannot decide) | Signing key, executor key, gateway key |
| Codex sandbox → provider gateway (`host.docker.internal:8790`) | Thread C's Codex (configured backend) | Codex's own model credentials, relayed unchanged, or injected (§5.7) | ORBITAL keys |
| Claude sandbox → provider gateway | The Claude Code process the executor launched, and nothing else usefully (§5.7) | A dispatch routing token (`ANTHROPIC_AUTH_TOKEN`), which identifies the dispatch and grants nothing by itself | Provider credentials, ORBITAL keys |
| Host service → executor (`127.0.0.1:8775`, published on the host loopback) | Host service | **Executor key** (R1's HMAC scheme, both directions), epoch, sequence | Signing key, coordinator credential |
| Host service → provider gateway control | Host service | **Gateway key** | — |
| You → host service (Unix socket) | `orbital-control` | Your OS account, and your **SSH signing key** for decisions | — |

The executor listens only on the Claude sandbox's `eth0` address (port publishing needs it); its published port is bound to your host's loopback. Neither agent sandbox ever holds your signing key, the trusted signers, the host store, the gateway key or the gateway's journal.

### 5.3 Who controls what

| Concern | Controlled by | Where | Writable by |
|---|---|---|---|
| Whether a model request reaches the provider | **Provider gateway**, enforced by your **network policy** | Operator-only placement (§5.7); `sbx policy` on your host | You |
| Provider credentials | Docker Sandboxes' credential injection (variant S), or a credential you give the gateway (variant H, a custody change for your decision) | Outside both agent sandboxes | You |
| When a launch may take effect (dispatch open, deadline, first input) | Host service, enacted at the gateway | Host store; gateway registry | You |
| Starting the `claude` process | Executor (agent-writable); it cannot widen model access | Claude sandbox | The sandbox's user — evidence only |
| Session selection, decisions, trusted signers, replay records, task ledger | Host service | `<host state>/authority.sqlite3`, `<host state>/trusted_signers` | Your account only |
| Thread attestations, dispatch journal | Provider gateway | Its durable journal | You |
| Host service, gateway and `orbital-control` code, interpreter, configuration | You | A release copy outside every directory mounted into an agent sandbox; checked at start (§8.6); in variant S the gateway's own sandbox shares no mount with them (S-0a) | Your account only |
| Executor dispatch evidence, transcripts | Executor, Claude Code | Claude sandbox | The sandbox's user — evidence only |

### 5.4 What prevents what

| Unauthorized action | Prevented by | How | Status |
|---|---|---|---|
| Codex creates, switches or returns a session without your decision | **Host service** and **gateway** | The only session changes the host enacts follow a decision verified against your trusted signers; the gateway forwards model requests only for the session a dispatch names (C2) | Met when G-1, G-2, G-4 pass |
| A task makes Claude start another top-level `claude` through Bash, Python or a background job | **Gateway** under your **network policy** | The model host is denied to the Claude sandbox; the nested process presents a new session id (C2) and is not part of the dispatch's conversation (C4); its first model request is refused | Met when G-1, G-2, G-4 pass |
| A process in the Claude sandbox deliberately resumes the selected session beside the supervised one, or makes raw model calls | **Gateway** | One linear main conversation per dispatch plus announced children (C4); anything else refused | **Open** until G-3 passes; detected (§8.5) meanwhile |
| Another Codex thread, supplying C's id, delegates or proposes | **Gateway** attestation and **host service** | No attestation exists for a command that thread C's model did not emit (§5.7) | Met when G-5, G-6 pass |
| A process sharing the Codex sandbox's user injects turns into C's provider conversation to obtain an attestation | Not prevented by the gateway; detected when C's own next request diverges | §5.7, residual R-8 | **Open**; S-0b could close it |
| Codex or Claude approves something itself | **Host service** | Decisions enter only through your socket and need your signature | Met |
| Codex works with a stale revision or after a transition | **Host service** | Admission checks binding, slot and revision | Met |
| A v1 client submits to your thread-bound engagement | **Host service** | Refused (OD-2) | Met |
| Claude alters the executor | Not prevented (same user, usually `sudo`) | The executor cannot widen model access, which the gateway decides; tampered evidence is caught where it contradicts host or gateway records | Limitation; OD-1's prevention does not rely on the executor (K5) |

### 5.5 Traces from caller to execution

**Ordinary delegation (R1a-02).**
1. Thread C's model emits a shell call: `orbital-bridge delegate --task-id <T> --max-wait 0 - --heredoc <<'ORBITAL_BRIEF_<hex>'` followed by the brief, with the task id and delimiter it obtained from `delegate --print-delimiter`. The response stream passes through the gateway, which records an attestation: thread C, call id, operation `delegate`, digest of the attested content (§7.5).
2. The shell runs the CLI, which prints the task id first, then posts `/v2/tasks` with the prompt, expected session A and revision n, and the thread hint.
3. The host service authenticates the coordinator credential, finds and consumes the matching attestation for thread C (OD-8), admits (engagement, slot, revision), persists the task, and asks the gateway to open dispatch D: task, session A, first-input digest, `deadline_at`.
4. It sends the executor `dispatch_task`; the executor launches `claude -p --resume A` with the gateway variables of D.
5. Claude Code's first model request reaches the gateway: dispatch D open (C1), session A (C2), the last user message equals the dispatched input (C3), the start of D's chain (C4). The gateway journals it, then forwards it. Every later request must extend that chain or be an announced child (a subagent, compaction, a tool-internal call).
6. The executor reports `init` (session A) and the `result`; the host settles the task and closes D at the gateway.

**Attempted unauthorized launch (OD-1).** During step 5, the brief or a later tool call makes Claude run `claude -p "…"` (or `python3 -c "subprocess.run(['claude', …])"`, or a detached job). The nested process presents a new session id (G-2); its first model request is refused at the gateway (`session_not_authorized`) and never reaches the provider. A nested process that forces the selected session's id is refused because its request is not a continuation of D's chain (`conversation_divergence`, gate G-3). The refusal is journaled; the executor also sees the nested Claude Code process under its subreaper and opens `nested_run` (supplement). The supervised turn continues.

**Attempted delegation by another thread (OD-8).** Thread D in the same Codex sandbox runs `ORBITAL_CODEX_THREAD_ID=C orbital-bridge delegate …`. Either its own model emitted the command, and the gateway attributed the attestation to D; or no model emitted it. The host finds no attestation for thread C with that content and refuses (`403 attestation_missing`), however the hint is set. A process that copies C's own command line (from `/proc`) and submits it first gains nothing: the command names its task id, so it creates C's task, and C's own submission is an identical resubmission of it.

**Approved creation (R1a-03/04).**
1. Codex proposes `create` with purpose and brief (attested as in step 1). The host records the request bound to (E, A, n).
2. You run `orbital-control show <id>`, which renders the decision document it will sign (the full brief included), then `approve <id>`. The document is signed and sent through the socket.
3. The host verifies it (§8.3), consumes the decision id, allocates session id B and persists it before anything else.
4. When A is quiescent, the host re-validates (§6.6), opens dispatch D for B with the brief's digest and `deadline_at`, and sends `create_session`. The executor checks the digest and launches with `--session-id B`. The gateway forwards B's first request only if its input is the approved brief (C3).
5. When `init` reports B, the host commits revision n+1 (A → B); the brief continues as B's first task. A start-up failure Claude Code reports means A stays selected; anything less certain opens `activation_uncertain` (§8.4).

**Return to a retained session.** Codex proposes `switch A` with a purpose and the next input; you approve it with a fresh decision naming A and containing the input; when B is quiescent the host opens a dispatch for A, the executor launches `--resume A`, and the host commits only when `init` reports A.

### 5.6 Decisions

| # | Decision | Status | Options | Recommendation or decision | Your decision |
|---|---|---|---|---|---|
| D1 | Persistent stores | Recommendation | **A:** SQLite (standard library): the authoritative host store (`authority.sqlite3`, WAL, `synchronous=FULL`), the executor's evidence store, the gateway's journal. **B:** JSON files. | **A.** Transactions make "persist intent, then act" atomic; numbered migrations let R2 and R3 extend the stores. | |
| D2 | What makes a decision yours | **Operator decision OD-1** (enforcement); Recommendation (mechanism) | Decisions enter only through the host's Unix socket and carry your SSH Ed25519 signature (`ssh-keygen -Y sign -n orbital-decision@v1`) over a must-understand document that contains everything approved (§6.4). | As stated | |
| D3 | Where you run `orbital-control` | Recommendation (follows OD-1) | **A:** your host, from a release copy outside sandbox mounts. **B:** a third sandbox. **C:** the Claude sandbox. | **A.** B and C put your authority inside agent-reachable environments. | |
| D4 | Claude output format | Recommendation; **Assumption** (Phase F) | `--output-format stream-json --verbose`, keeping `init` and the final `result` | As stated | |
| D5 | Prompt delivery | Recommendation | The executor writes the exact prompt bytes to a private file given to Claude as stdin | As stated | |
| D6 | A switch approved while work runs | Recommendation | Deferred until the old root and its descendants are quiescent, while the approval has not expired (§6.6), has not been cancelled or withdrawn, and the source revision and target are still valid | As stated | |
| D7 | Refusing a v1 submission | Recommendation (follows OD-2) | Thread-bound engagement: verified `400 invalid_request`, permanent. Compatibility engagement that cannot route now: verified `409 server_busy` with the reason. | As stated | |
| D8 | Execution scope and supervisors | Recommendation | One host service per operator account; one executor per Claude sandbox user (`flock` on `<executor state>/executor.lock`); one gateway per host service; an executor epoch on every command | As stated | |
| D9 | Coordinator identity | **Operator decision OD-8** (requirement); Recommendation (mechanism) | The coordinator credential authenticates the Codex side; the selected thread is proven per mutating request by a gateway attestation (§5.7); thread hints never authenticate | As stated; residual R-8 open | |
| D10 | Engagement bootstrap | Recommendation | You create the engagement with a signed `engagement_create`: `--codex-thread C` or `--compatibility`. The host issues the coordinator credential once. | As stated | |
| D11 | Codex subagent threads | Recommendation; **Assumption** (G-6) | An attestation from a thread other than C, a Codex subagent's included, does not count | As stated, until S-6 shows a need otherwise | |
| D12 | Your pending R1 re-test | Recommendation | A-1, A-2, A-3 on the unchanged R1 code (`b5ca0c1`, code identical to `1ce58b8`) as Phase 0.5, before any R1a code | As stated | |
| D13 | Expiries | Recommendation | Pending request: 900 s from creation (`request_expires_at`); approval: 1800 s from signing (`approval_expires_at`); neither is the execution deadline (§6.6) | As stated | |
| D14 | Message decoding | Recommendation | `/v2/` agent messages: strict on required keys, unknown keys ignored. Decision documents: must-understand, any unknown field refused. `/v1/`: fully strict. | As stated | |
| D15 | Retention | Recommendation | Response text of all but the 100 most recent finished v2 tasks pruned; v1-submitted tasks keep their full record or none (§7.7); tombstones, decision ids, command ids and attestation ids never pruned | As stated | |
| D16 | v1 submissions | **Operator decision OD-2** | Refused on thread-bound engagements; accepted only on compatibility engagements; strict wire format; the permitted path tested | As decided | |
| D17 | Processes left running after a task | Recommendation | The executor is a child subreaper, so every process a task starts stays under it; while any outlives the root, the session is `draining`; a waiting transition opens `leftover_running` | As stated | |
| D18 | Hardening | Recommendation | Executor non-dumpable and child subreaper; keys out of argv and environments; every child gets an explicit environment without ORBITAL credentials; host service, gateway and `orbital-control` run from a release copy outside sandbox mounts (§8.6) | As stated | |

### 5.7 The provider gateway, its feasibility gates and requirement status

**Placement and custody.**

| Variant | Where | Provider credentials | Status |
|---|---|---|---|
| **S** | An operator-only sandbox you provision for the gateway, with no agent session in it | Injected by Docker Sandboxes' proxy on the gateway's outbound requests; ORBITAL never holds one | **Recommendation**, if G-4 passes |
| **H** | Your host, inside `orbital-host` | A credential you give the gateway | A custody change from R2-08 ("keep provider credentials in their owning sandbox"); **proposed relaxation, for your decision**, only if S fails |

Your network policy denies the model host (`api.anthropic.com`) to the Claude sandbox and allows `localhost:8790`. For OD-8 the Codex sandbox needs no deny rule: a Codex that bypasses the gateway produces no attestation and therefore cannot delegate.

**Claude-side admission.** For every model request the gateway checks, in order, and journals the decision before forwarding:

| Rule | Check | Refusal |
|---|---|---|
| C1 | The request's dispatch (from its URL path) is open: opened by the host for a task, not yet closed | `no_dispatch` |
| C2 | `X-Claude-Code-Session-Id` is the dispatch's target session | `session_not_authorized` |
| C3 | The dispatch's first main-conversation request ends with the dispatched input bytes, after only the transformations F-1 records | `input_mismatch` |
| C4 | Every later request extends the dispatch's main conversation by the response the gateway relayed plus tool results, or belongs to a child the main conversation announced (a subagent's seed prompt in a relayed tool call; compaction of the main conversation), or is a recognized housekeeping request with capped size and rate. Header values are hints, never proof | `conversation_divergence` |
| C5 | The dispatch's `deadline_at` has not passed | `deadline_passed` |

The journal keeps, per request: dispatch, class, agent and prompt ids, digests of new input, stop reason, usage and rate-limit headers, and times. It never keeps prompt or response text or any credential.

**Codex-side attestation.** Thread C's Codex uses the gateway as its model backend. From the response streams of the conversation the gateway attributes to thread C (G-6), it extracts every tool call that runs an `orbital-bridge` command in the attested form (§7.5), whatever the command, and records `{thread, call id, operation, content digest, observed_at}`; the host decides which operations need one (R1a: `delegate`, `propose`, `withdraw`; R2 adds `reply`), so later releases change no gateway code for this. An attestation is valid from when it is observed until the gateway relays thread C's next model request carrying that call's output, plus 10 s, and never longer than 1 hour, so a call held for your Codex approval keeps it. The host admits a new thread-bound request only with a matching, unconsumed, valid attestation for thread C, and consumes it. A request claiming thread C that does not extend C's conversation as the gateway relayed it is refused and raises `thread_conversation_divergence`.

**Feasibility gates.**

| Gate | Fact to establish | Smallest verification | Who |
|---|---|---|---|
| G-1 | Claude Code 2.1.332 works through the gateway with your sign-in type: tools, subagents, streaming, compaction | F-1 through a recording gateway here; S-0 for your sign-in type | Me (P1), you |
| G-2 | Every model request carries the session header; a `claude` started from Bash, from Python and from a detached process presents a new session id | F-1, F-8 | Me (P1) |
| G-3 | Ordinary coding sessions produce only requests that C3 and C4 attribute (no false refusal); a deliberate second process on the selected session is refused | F-1, F-8 and every Stage R run through the gateway | Me (P1) |
| G-4 | Your network policy can deny the model host to the Claude sandbox while allowing the gateway port; the gateway's placement S gets credential injection | S-0a | You |
| G-5 | Codex 0.172.0 works through the gateway with your sign-in type, and its response streams carry tool calls with literal command text | S-0c | You (live Codex) |
| G-6 | Each Codex model request identifies its thread, distinguishing other top-level threads and subagent threads | S-0c | You (live Codex) |

**Requirement status.**

| Requirement | Met when | If a gate fails |
|---|---|---|
| OD-1, creation and switch prevented before they happen | G-1, G-2, G-4 pass | Open. Blocker: that gate's fact. Proposed relaxation, for your decision only: variant H if G-4's credential injection fails; none I know of if G-1 or G-2 fails. |
| OD-1, a deliberate second process on the selected session | G-3 passes | Open; detected meanwhile (§8.5). Blocker: request classes C4 cannot attribute. Smallest verification: classify the refused requests from F-1/F-8. |
| OD-8 against other threads' model actions | G-5, G-6 pass | Open. Blocker: Codex's backend or thread identity through a gateway. |
| OD-8, residual R-8 | S-0b passes | Open. **Blocker:** every agent process in the Codex sandbox runs as one user, usually with `sudo`, so a process acting for another thread can read C's conversation state and send model requests that extend C's conversation; the gateway then sees a valid extension and attests a forged command, and detects it only when C's own next request diverges. **Smallest verification (S-0b):** run thread C's Codex under a dedicated non-root user, every other agent process without root capability, and show that another thread can neither read C's Codex state, nor read C's processes through `/proc` (`hidepid=2`, or a PID namespace per thread), nor gain root. **Proposed relaxation, for your decision only:** one top-level Codex thread per Codex sandbox, enforced by your provisioning. |

### 5.8 Consequences you should know before approving

- Processes in the Claude sandbox cannot reach the model provider's API directly. A project whose own code calls that API cannot do so from the Claude sandbox.
- The Claude sandbox's own agent session (the `claude` its image starts) has no model access either: the policy applies to the whole sandbox, and ORBITAL's dispatches are the only route. Lifting the policy to work there directly suspends OD-1's enforcement for as long as it is lifted.
- Claude Code features that open a separate top-level session (if Phase F finds any in ordinary use) are refused by C2, like any other unauthorized creation.
- Codex's model traffic for thread C passes through the gateway. In variant S its credentials are injected outside both sandboxes; otherwise they are relayed unchanged and never logged.

---

## 6. Identities, times and domain model

### 6.1 Identities

| Identity | Format | Created by | Meaning |
|---|---|---|---|
| Engagement | UUIDv4 | Host, on your signed `engagement_create` | Your ongoing work; one open at a time |
| Coordinator credential | 32 random bytes | Host | Authenticates the engagement's Codex side |
| Codex thread | Canonical UUID (v7) | Codex | Bound at creation; proven per request by attestation |
| Attestation | `(thread, call id)` | Gateway | One model-emitted mutating command; single use |
| Claude session | UUID | Host (fresh) or Claude Code (adopted) | A conversation, resumable by id |
| Task | UUIDv4 | Codex client, before any I/O | One submission: result, retries, deadline |
| Dispatch | UUIDv4 | Host | One task's permission to reach the provider |
| Turn | `promptId` (transcript, `x-claude-code-prompt-id`) | Claude Code | One prompt-to-result unit; evidence |
| Process | pid + start time + boot id | Executor | One `claude` launch |
| Decision | UUIDv4 | `orbital-control` | One-use |
| Command | UUIDv4 + sequence + executor epoch | Host | One instruction to the executor |

### 6.2 Engagement, sessions and selection

`Engagement`, `ClaudeSession`, `SelectionSnapshot`, `SelectionTransition` as revision 2. Working states, one at a time:

| State | Meaning | New task | Transition |
|---|---|---|---|
| `unbound` | No session selected | No (`no_selection`) | Yes |
| `idle` | Selected; no task, no leftover | Yes | Yes |
| `working` | A task runs | No (`server_busy`) | Deferred (D6) |
| `draining` | Leftovers of the last task still run | Same session only | Deferred |
| `activating` | The first turn of a new or returning session runs; not yet confirmed | No | — |
| `transition_pending` | An approved transition waits | No | When quiescent and still valid |
| `held` | A hold is open (§8.6) | No (`selection_held`) | No |

### 6.3 Requests

`SessionRequest`: `request_id`, `engagement_id`, `thread_hint`, `attestation_id`, `kind` (`create_and_select` / `switch`), `purpose`, `target_session_id` (switch), and for both kinds the next input: `brief` (bytes), `brief_sha256`, `first_task_id`, `execution_timeout_seconds`; `expected_session_id`, `expected_selection_revision`, `state`, `created_at`, `request_expires_at`, `new_session_id`, `applied_revision`.

### 6.4 The decision document: what you see is what you sign

`orbital-control` fetches the canonical document from the host, parses those exact bytes, displays every field from them (the full brief included, with its size and digest), and signs the same bytes:

```json
{"type": "orbital-decision", "version": 1, "decision_id": "71aa…", "request_id": "c0de…",
 "operation": "create_and_select", "verdict": "approve", "engagement_id": "8f1e…",
 "source": {"claude_session_id": "3b9d…", "selection_revision": 2},
 "target": {"fresh": true}, "purpose": "Independent task: rewrite the parser tests",
 "brief": "…the full brief text…", "brief_sha256": "5e2c…", "brief_bytes": 3120,
 "first_task": {"task_id": "9a41…", "execution_timeout_seconds": 1800},
 "approval_expires_at": "2026-12-01T10:30:00Z",
 "decided_by": "alice@macbook", "decided_at": "2026-12-01T10:00:05Z"}
```

- Operations: `engagement_create`, `engagement_close`, `create_and_select`, `switch`, `select_existing`, `create`, `cancel_deferred`, `recover_resolve`. A switch and `select_existing` carry the target and the next input exactly like a create.
- **Must understand.** The authority accepts only document versions it implements (R1a: version 1) and refuses any document containing a field it does not implement (`decision_unsupported`). Every field is security-relevant unless the version's definition says otherwise. R4's host challenge arrives as version 2; an R1a authority refuses version 2.
- The host keeps the signed bytes unchanged and verifies `brief_sha256` against `brief`.

### 6.5 Tasks and outcomes

`TaskRecord` (v2) is R1's `TaskResult` plus `engagement_id`, `claude_session_id`, `selection_revision`, `thread_hint`, `attestation_id`, `origin`, `dispatch_id`, `dispatch_state`, `outcome_class`, `deadline_at`, `session_verified`, `leftover_pids`, `response_pruned`, `accepted_at`, `settled_at`.

| `outcome_class` | Evidence (headless; R3 §6.4 gives the interactive evidence) | Status / code |
|---|---|---|
| `succeeded` | R1's success rule on the final `result`, whose `session_id` is the target | `succeeded` |
| `confirmed_failure` | The process was reaped and Claude Code reported failure, could not start, or reported another session; or the gateway journal shows the dispatch closed with no request forwarded | `failed` / R1 codes, `session_unavailable`, `session_mismatch`, `not_started` |
| `timed_out` | Deadline reached, tree terminated, exit confirmed | `timed_out` / `execution_timeout` |
| `confirmed_exit` | The process is confirmed gone but its result was not captured | `failed` / `execution_interrupted` |
| `unknown` | Neither the process's state nor its result, nor the gateway journal, establishes the outcome | `communication_error` / `outcome_unknown`, with a hold; v1 shows a verified `500 server_error` |

### 6.6 Times: one canonical deadline

| Time | Set by | Meaning |
|---|---|---|
| `request_expires_at` | Host, at request creation (D13) | A pending request becomes `expired` |
| `approval_expires_at` | In the signed document (D13) | The decision must start being applied by then; afterwards it is `expired` and changes nothing |
| `execution_timeout_seconds` | The task submission, or the approved document's `first_task` | The duration the task may run |
| **`deadline_at`** | Host, once, when it opens the task's dispatch: open time + `execution_timeout_seconds` | **The canonical execution deadline.** Recorded on the task, sent to the executor (as an absolute time and remaining seconds, enforced on its monotonic clock, continuing through any partition) and to the gateway (C5). Changed only by your explicit extension (R3). |

**An approved first task.** When the host applies the decision, it rechecks, in order: the decision has not expired and is not cancelled; the source revision is still current; the target is as signed (the reserved fresh id, or the named session, which still exists); `first_task.task_id` is unused; the brief bytes and `brief_sha256` equal the document's; the timeout equals the document's. Only then does it open the dispatch (fixing `deadline_at`) and send the command. The first input reaches the provider only through the gateway, only in a request whose session is the target (C2) and whose input is the approved bytes (C3). It may reach the provider before the selection commits, because the selection commits on `init`. A wrong session can never receive it, because the gateway refuses that session's requests.

**During `activating` and `activation_uncertain`:** new tasks, other transitions, v1 routing, worker replies (R2) and terminal input and approvals (R3) are refused. Reads remain available. The activating process ends at its deadline (C5 and the executor's timeout), or from R3 on by a process-level Stop (R3 §6.7); an uncertain result opens a hold that you resolve.

---

## 7. Interfaces

Every interface below is new in R1a; producer and consumer are built in the same phase:

| Interface | Producer | Consumer | Phases |
|---|---|---|---|
| Agent gateway `/v1`, `/v2` (coordinator credential) | `host/agent_request_handler.py`, `host/session_authority.py` | `client/session_client.py`, `cli/*_command.py`; R1 clients | 1, 2, 3, 7, 8 |
| Operator socket `/v2/operator` | `control/decision_signer.py`, `control/*_command.py` | `host/operator_request_handler.py`, `host/decision_verifier.py` | 1, 3, 4, 6, 7 |
| Executor link `/x1` | `host/executor_link.py` | `server/request_handler.py`, `server/task_supervisor.py` | 2, 4, 5, 6 |
| Gateway control (gateway key) | `host/gateway_link.py` | `gateway/control_server.py` | 1, 2, 4, 6 |
| Model traffic (both sandboxes) | Claude Code, Codex | `gateway/provider_listener.py`, `claude_admission.py`, `codex_observer.py` | 1, 2, 5 |

### 7.1 Versioning and discovery

- Authentication protocol `1` everywhere; each interface has its own key.
- `/v1/` is R1's task API; `/v2/` the continuity-aware agent API; `/x1/` the executor command interface; `/g1/` the gateway control interface; `/v2/operator/` only on the Unix socket.
- `GET /v2/capabilities` → `{"service": "orbital-bridge", "api": 2, "capabilities": ["tasks.v1", "sessions.v1", "attestation.v1"], …}`. An R1 server answers `/v2/…` with a verified `404 invalid_request`; the client reports `capability_missing` and sends no task.

### 7.2 Agent gateway at the host service (coordinator credential)

| Method and path | Purpose | Success | Errors |
|---|---|---|---|
| `GET /v1/health` · `POST /v1/tasks` · `GET /v1/tasks/<id>` | R1, §7.7 | as R1 | as R1 |
| `GET /v2/capabilities` · `/v2/selection` · `/v2/transitions` · `/v2/sessions` | Reads | 200 | 400, 401 |
| `POST /v2/tasks` | `{"task_id", "prompt", "execution_timeout_seconds", "engagement_id", "thread_hint", "expected_session_id", "expected_selection_revision"}`; on a thread-bound engagement an attestation must match (§5.7) | 202; 200 identical resubmission | 400, 401, 403 (`attestation_missing`), 409, 411, 413, 503 |
| `GET /v2/tasks/<id>` | Stamped record | 200 | 400, 401, 404 |
| `POST /v2/session-requests` · `POST /v2/session-requests/<id>/withdraw` | Propose (attested, with the request id the command names); withdraw (attested) | 202; 200 identical resubmission / 200 | 400, 401, 403, 404, 409, 413 |
| `GET /v2/session-requests/<id>` | State | 200 | 401, 404 |

### 7.3 Operator interface (Unix socket)

| Method and path | Purpose |
|---|---|
| The reads of §7.2 | Same documents |
| `GET /v2/operator/requests?state=` · `GET /v2/operator/requests/<id>` | Requests |
| `GET /v2/operator/decision-documents/<request id>?verdict=` | The canonical document to sign, as bytes |
| `POST /v2/operator/decisions` | `{"document": "<base64>", "signature": "<armored SSH signature>"}` |
| `GET /v2/operator/holds` · `GET /v2/operator/timeline` · `GET /v2/operator/executor` · `GET /v2/operator/gateway` | Holds; timeline; executor link; gateway link, journal summary, refusals |
| `POST /v2/operator/coordinator-credential/rotate` (signed) | A new coordinator credential |

### 7.4 Executor command interface (`/x1/`, executor key)

As revision 2: `GET /x1/hello`; `POST /x1/lease`; `POST /x1/commands` (`dispatch_task`, `create_session`, `resume_session`, `apply_selection`, `terminate`, `cancel_task`; idempotent by `command_id`), `GET /x1/commands/<id>`, `GET /x1/state`. `dispatch_task`, `create_session` and `resume_session` carry the dispatch id, the gateway URL and `deadline_at`; the executor sets `CLAUDE_CODE_USE_GATEWAY=1`, `ANTHROPIC_BASE_URL=http://host.docker.internal:8790/claude/<dispatch id>` and `ANTHROPIC_AUTH_TOKEN=<dispatch id>` for that launch only. The key authenticates the host service to the executor; it does not protect against Claude, which runs as the same user.

### 7.5 Command line and the attested form

`orbital-bridge` keeps `submit`, `wait`, `ping` and `serve` (the executor). Codex-side commands:

| Command | Purpose |
|---|---|
| `delegate [PROMPT \| -] [--task-id ID] [--execution-timeout S] [--max-wait S] [--heredoc]` · `delegate --print-delimiter` | Submit. Output is NDJSON; the first line, the task id, is printed before any I/O. `-` reads standard input; `--heredoc` removes exactly the one newline a here-document adds before its delimiter. `--print-delimiter` prints a fresh delimiter (`ORBITAL_BRIEF_` and 32 random hex digits) and a fresh task id. On a thread-bound engagement `delegate` requires `--task-id`, so the attested command names its task. |
| `task TASK_ID [--max-wait S]` · `selection [--transitions] [--sessions]` | Reads |
| `propose create --purpose P [--request-id ID] [--execution-timeout S] [--wait] - --heredoc` · `propose switch SESSION_ID --purpose P [--request-id ID] [--execution-timeout S] [--wait] - --heredoc` · `propose status ID [--wait]` · `propose withdraw ID` · `propose --print-delimiter` | Requests; the request id printed first. `propose --print-delimiter` prints a fresh delimiter and request id; on a thread-bound engagement `--request-id` is required, so the attested command names its request |

**Attested form.** On a thread-bound engagement, a mutating command is admitted only if thread C's model emitted it as one shell call of the form `orbital-bridge <command> <options> - --heredoc <<'<delimiter>'`, the input lines, then the delimiter line (or, for `withdraw`, the command line alone). The gateway parses only this form: the first line with POSIX shell quoting, the body up to the delimiter line. The content digest is SHA-256 over canonical JSON of the operation, its positional arguments (a task, session or request id), every option except those that change only how the CLI waits, reads or resends (`--max-wait`, `--wait`, `--heredoc`, `--resend`), and the body bytes after the `--heredoc` rule, so options added by later releases are covered without a change here. The CLI sends the same fields, and the host computes and compares the same digest. A delimiter generated by `--print-delimiter` after the brief was written cannot occur inside the brief.

`orbital-control` (on your host, from a release copy):

| Command | Purpose |
|---|---|
| `status` · `engagement create (--codex-thread ID \| --compatibility)` · `engagement show\|close\|rotate-credential` | Engagement |
| `sessions` · `requests` · `show REQUEST_ID` | `show` renders the document it would sign, from its bytes: purpose, source session and revision, target or fresh intent, task id, the full brief, its size and digest, timeout, approval expiry, and the latest deadline these allow (approval expiry plus timeout); the deadline itself is fixed when the dispatch opens (§6.6) |
| `approve REQUEST_ID` · `deny REQUEST_ID` | Re-render, type the first 8 characters of the id, sign those bytes, send |
| `select SESSION_ID --brief-file F` · `create --purpose P --brief-file F` · `cancel REQUEST_ID` | Changes you initiate |
| `history` · `timeline` · `recover list` · `recover resolve HOLD_ID --as RESOLUTION` | Records and holds |
| `gateway journal [--dispatch ID] [--thread ID] [--since T]` · `gateway attestations [--thread ID]` | The gateway's journal and attestations, read through the host: dispatch, class, thread, agent and prompt ids, digests, decisions, times; never text or credentials (S-0c, G-6) |

### 7.6 Published records

As revision 2, plus `"gateway": {"reachable", "variant", "open_dispatch", "refusals_since_start"}` in the snapshot.

### 7.7 v1 at the host service

| v1 behaviour | R1a |
|---|---|
| `GET /v1/health` | Byte-for-byte unchanged |
| `POST /v1/tasks` | **Bound engagement:** verified `400 invalid_request` (OD-2). **Compatibility engagement:** routed to the selection when `idle` or `draining`; otherwise verified `409 server_busy`. Never creates, selects or switches. |
| `GET /v1/tasks/<id>` for a retained task | R1's record shape; v2-only codes mapped (`session_unavailable`, `session_mismatch`, `not_started` → `executor_failed`; `execution_interrupted` → `internal_error`; `outcome_unknown` → verified `500 server_error`) |
| `GET /v1/tasks/<id>` after the record is pruned | Verified `404 unknown_task`: R1's documented meaning ("no record … retention limit"). A v1-submitted task is kept whole or not at all, never shown without its response. |
| `POST /v1/tasks` reusing a pruned task id, same payload | Verified `409 task_id_conflict` ("this task id was used and its record has expired"): refused before execution, never a second run; the tombstone keeps id and payload digest for replay prevention |
| v2 read of a pruned task | The tombstone: status, outcome class, digests, `response_pruned: true` |

### 7.8 Configuration

| Variable | Side | Default | Meaning |
|---|---|---|---|
| `ORBITAL_HOST_STATE_DIR` · `ORBITAL_HOST_SOCKET_PATH` | host, control | `$XDG_STATE_HOME/orbital/host` · `<state>/operator.sock` | Host store, socket |
| `ORBITAL_HOST_SANDBOX_MOUNTS` | host, control; gateway in variant H | required (`none` when you mount none of yours) | Directories mounted into either agent sandbox; no ORBITAL authority runs from or keeps state under them |
| `ORBITAL_HOST_AGENT_ADDRESS` · `ORBITAL_HOST_RETAINED_TASKS` | host | `127.0.0.1:8765` · `100` | Agent gateway; D15 |
| `ORBITAL_EXECUTOR_URL` · `ORBITAL_EXECUTOR_KEY_FILE` | host | `http://127.0.0.1:8775` · `<state>/executor.key` | Executor link |
| `ORBITAL_GATEWAY_CONTROL_URL` · `ORBITAL_GATEWAY_KEY_FILE` | host | — · `<state>/gateway.key` | Gateway link |
| `ORBITAL_GATEWAY_MODEL_ADDRESS` · `ORBITAL_GATEWAY_UPSTREAM` · `ORBITAL_GATEWAY_STATE_DIR` | gateway | variant S: its sandbox's `eth0` address, port 8790, published to host loopback; variant H: `127.0.0.1:8790` · the providers' URLs · its state | Model listener; upstream; journal |
| `ORBITAL_EXECUTOR_KEY` · `ORBITAL_EXECUTOR_BIND` · `ORBITAL_EXECUTOR_PORT` · `ORBITAL_EXECUTOR_STATE_DIR` | executor | required · `eth0`'s address · `8775` · `~/.local/state/orbital/executor` | Executor side |
| `ORBITAL_EXECUTOR_GATEWAY_URL` | executor | `http://host.docker.internal:8790` | Set for each launch with its dispatch |
| `ORBITAL_BRIDGE_CREDENTIAL_PATH` · `ORBITAL_BRIDGE_URL` · `ORBITAL_CODEX_THREAD_ID` | Codex-side client | `~/.config/orbital/coordinator.credential` · `http://host.docker.internal:8765` · unset | Credential file; URL; thread hint |
| `ORBITAL_OPERATOR_SIGNING_KEY` · `ORBITAL_OPERATOR_IDENTITY` | control | `~/.ssh/orbital_operator` · required | Your key and principal |

---

## 8. Behaviour

### 8.1 Admission at the host service

In this order, under the host's lock; the first failure is returned and nothing is recorded:

1. The coordinator credential authenticates. An open engagement, named by the request.
2. v1 submissions only on a compatibility engagement (otherwise verified `400 invalid_request`).
3. A known task id (or, for `propose`, a known request id; R2 adds reply ids): a different payload digest is `task_id_conflict` (`request_id_conflict`). With the same digest, a v2 request returns the record, or after pruning its tombstone; a v1 request returns the retained record, and after pruning verified `409 task_id_conflict` (§7.7), since a v1 record is never shown without its response. An identical resubmission creates nothing, so it needs no attestation and consumes none.
4. On a bound engagement, a new v2 request that acts for thread C (in R1a `delegate`, `propose`, `withdraw`; R2 adds `reply`) needs an attestation (§5.7): from thread C, unconsumed, still valid, with the request's content digest (`403 attestation_missing`); a v2 `delegate` must name its task id. The thread hint, if present, must also be C.
5. Working state admits a task (§6.2).
6. Expected session and revision are current (`stale_selection`).
7. The executor link and the gateway link are up (`executor_unreachable`, `gateway_unreachable`).
8. In one transaction: consume the attestation, persist the task, take the slot. Then open the dispatch at the gateway, which fixes `deadline_at` (`storage_unavailable` or `gateway_unreachable` releases everything and records nothing as admitted). Return 202.

### 8.2 Dispatch

1. The host sends `dispatch_task` with the next sequence number, the dispatch id and `deadline_at`. If the response is lost, it asks `GET /x1/commands/<id>` before anything else.
2. The executor verifies authentication, epoch and sequence, refuses if its slot is busy, persists its dispatch record, writes the prompt file, and launches `[claude_bin, *claude_args, "-p", "--output-format", "stream-json", "--verbose", "--settings", <deny Bash(claude …)>, "--resume", S]` with the gateway variables of this dispatch, without any ORBITAL credential, plus the marker `ORBITAL_DISPATCH_ID`.
3. The gateway admits the dispatch's requests under C1–C5 (§5.7).
4. The first `init` line must report S; otherwise the tree is terminated, the task fails `session_mismatch`, work is held.
5. On exit, R1's success rule applies to the final `result`, which must report S. `--resume` of a session Claude cannot find → `session_unavailable`.
6. Processes still under the executor after the root has exited → `leftover_pids`, state `draining`.
7. The host settles the task, closes the dispatch at the gateway, releases the slot, and applies a deferred transition when its conditions hold.

### 8.3 Requests and decisions

- **Request** (Codex): attested (§8.1); a switch names a known `available` session other than the current one; both kinds have a purpose and a next input.
- **Decision** (you), checked in this order: known `decision_id` → stored response; document version implemented and no unknown field (`decision_unsupported`); signature for `decided_by`, namespace `orbital-decision@v1`, trusted as of `decided_at`, within the skew window (`decision_signature_invalid`); request exists and is pending (`request_not_pending`); not expired; operation, target, engagement, purpose, brief bytes, digest and first task equal the request's (`decision_mismatch`); source session and revision equal the request's and the current selection (`stale_decision`). Then recorded and consumed, once.
- `deny`, `cancel_deferred` and Codex's attested `withdraw` close the request.
- Changes you initiate are signed decisions with `request_id: null`, checked the same way.
- Nothing else is consent: not a brief, a Codex message, a worker report, an earlier decision, a gateway request, an attestation, or silence.

### 8.4 Applying a selection change

1. **Defer** while `working` or `draining`; running work continues.
2. **Recheck** at application time as §6.6 states; otherwise `expired`, `cancelled` or `stale`, and nothing changes.
3. **Quiescence:** no running root and no other process under the executor.
4. **Switch, return, adoption:** a pre-check (the target's transcript exists, no other process holds it) can only refuse early (`session_unavailable`). The next input is then launched with `--resume <target>` under a dispatch for the target.
5. **Activation** (a create, and the first turn after a switch, return or adoption). For a create, the session id is reserved and persisted with the decision first.
   - `init` reports the target within the start-up allowance (120 s): the host commits the revision and the transition in one transaction, sends `apply_selection`, and the input continues as the target's first task.
   - Claude Code reports a start-up failure, or the process cannot be started: activation failed; the previous selection stays; the dispatch is closed.
   - Anything else (exit without `init` or a failure report; no `init` within the allowance, after which the executor terminates the tree): hold `activation_uncertain`. Nothing is committed; the reserved id stays reserved; no other root starts. You resolve it: `--as adopt` starts an adoption of that session with a first input you give, committing only when `init` reports it; `--as discard` keeps the previous selection and retires the id.
6. Every outcome is written to the timeline.

### 8.5 One working root

- Both slots admit one root; every path takes both. Nothing in `orbital_core` launches `claude` otherwise, apart from `--version`.
- **Prevention** is the gateway's (§5.7): no model request outside an open dispatch's session and conversation reaches the provider.
- **Detection supplements it.** The executor is a child subreaper. Any Claude Code process under it, other than the processes it launched itself (each recorded by pid and start time), opens `nested_run`. Any Claude Code process outside its tree that names an engagement session, or writes to such a session's transcript while no ORBITAL root runs, opens `foreign_run`. Other Claude Code processes, such as the sandbox's own agent, are listed and hold nothing.
- **Provider tool restrictions supplement it** where you allow them: a `--settings` deny rule for `Bash(claude …)` (bypassable, so never relied on) and, optionally, Claude Code's own tool sandbox.
- `claude_args` may not contain session-changing or contract flags: R1's list plus `--fork-session`, `--no-session-persistence`, `--bg`, `--background`, `--worktree`, `-w`, `--remote-control`, `--cloud`, `--teleport`, `--from-pr`, `--replay-user-messages`, `--include-partial-messages`, `--json-schema`, `--tmux`, `--settings`.

### 8.6 Persistence, recovery, supervisors, storage and rollback

- **Intent before effect.** The host persists a task, decision or command before acting; the executor persists before launching; the gateway journals a request before forwarding it. A failed write refuses the operation (`storage_unavailable`).
- **Start-up check.** The host service and `orbital-control` (and the gateway in variant H) refuse to start if their package directory, interpreter, state, socket or trusted signers lie under a directory in `ORBITAL_HOST_SANDBOX_MOUNTS`, or if that variable is unset. In variant S the gateway runs in its own operator-only sandbox and cannot see your mounts; S-0a verifies instead that its sandbox shares no mount with either agent sandbox.
- **Start of the host service:** host lock; open the store; run migrations (refusing a newer store); verify every recorded decision against the trusted signers as of its time (`integrity_failure` otherwise); reconnect to the gateway, then to the executor.
- **Journal integrity.** The first time the gateway forwards a request under a dispatch, it sends the host a `forwarded` notice over the gateway link, which the host persists before acknowledging. The journal carries an instance id and a gap-free sequence; the host keeps the last it has seen. A journal whose instance changed or whose sequence went backwards is treated as unavailable (hold `integrity_failure`), and a dispatch the host recorded as forwarded is never treated as `not_started`, whatever a journal shows.
- **Reconciling an unacknowledged command N** (its response was lost, or the executor restarted). The executor's own records are evidence only: a restored executor store can show sequence N−1 even though N ran, so matching sequences never prove that N did not run.

| Evidence | Result |
|---|---|
| The executor reports N applied | Use its reported outcome; nothing re-sent |
| The gateway journal, intact by the rule above, shows N's dispatch **closed** (the host closes it first, so nothing more can be forwarded) **and no request forwarded** under it, and the host holds no `forwarded` notice for it | N never reached the provider, so no turn happened. The task fails `not_started` (a start-up hook may have run; that is not a turn), or, if it was a create or switch, the activation failed. A new attempt is a new dispatch under a new command id, never a silent re-send. |
| The journal shows requests forwarded under N's dispatch | A turn started. Never re-sent. Outcome from evidence: a live process with N's marker → `orphan_running` hold; process identity checkable and gone → `confirmed_exit`; otherwise `unknown` |
| The journal is unavailable, or N's dispatch cannot be closed | `unknown`; hold `outcome_unknown`; conflicting work fenced |
| The executor reports a command or sequence the host has no record of (a restored host store) | Hold `integrity_failure`; the host imports the executor's facts as evidence; no new command until you resolve it |
| An activation was in progress | §8.4 step 5, with the journal as evidence of whether the first input reached the provider |

Silence never establishes anything. Only a positive record ends uncertainty: the executor's record, or the gateway journal after the dispatch is closed.

- **Competing supervisors:** a second host service, gateway or executor refuses to start; an executor holding an older epoch is fenced.
- **Disk pressure:** admission and dispatch stop while a store cannot be written; the condition is published.
- **Rollback:** older code refuses a newer store; tombstones, decision ids, command ids and attestation ids survive pruning, so a replay after pruning never runs twice.
- A missing transcript, an unavailable session, a quota reset or a lost connection never creates or selects a session, and no turn is ever appended to recover a result.

### 8.7 Logging and timeline

Logs record ids, sizes, statuses and durations; never prompts, briefs, responses, credentials or signatures. The timeline records admission, attestation consumption, dispatch open and close, gateway refusals, commands, launch, `init`, settlement, leftovers, requests, decisions, deferral, expiry, cancellation, commit, activation outcomes, holds, epochs, start and stop.

---

## 9. Package layout

`+` new, `~` changed. Paths below `orbital_core/`.

```
bridges/
  models/
    + engagement.py · claude_session.py · session_state.py · working_state.py · selection_snapshot.py
    + selection_transition.py · transition_kind.py · session_request.py · request_kind.py · request_state.py
    + operator_decision.py · decision_verdict.py · task_record.py · dispatch_state.py · outcome_class.py
    + recovery_hold.py · hold_kind.py · capabilities.py · executor_command.py · attestation.py · dispatch_grant.py
    ~ error_code.py · ~ utils.py
  executor/  + process_inspector.py · + transcript_probe.py
             ~ process_output.py · ~ process_runner.py · ~ claude_code_executor.py
             ~ utils/process_runner.py · ~ utils/claude_code_executor.py
  server/    + json_request_handler.py · + scope_lock.py · + executor_store_schema.py
             ~ request_handler.py · ~ task_registry.py · ~ task_supervisor.py · ~ bridge_server.py
             ~ server_config.py · ~ errors.py · ~ utils.py
  client/    + session_client.py · + utils/session_client.py · ~ client_config.py
  cli/       + delegate_command.py · task_command.py · selection_command.py · propose_command.py
             ~ main.py · ~ utils.py · ~ serve_command.py · ~ __init__.py
  ~ utils.py · ~ __init__.py
host/        + __init__.py · __main__.py · main.py · host_config.py · host_service.py · host_lock.py
             + store_schema.py · authority_store.py · session_authority.py · decision_verifier.py
             + agent_server.py · agent_request_handler.py · operator_server.py · operator_request_handler.py
             + executor_link.py · gateway_link.py · recovery_reconciler.py · utils.py
gateway/     + __init__.py · __main__.py · main.py · gateway_config.py · gateway_service.py
             + provider_listener.py · upstream_relay.py · dispatch_registry.py · claude_admission.py
             + conversation_chain.py · request_classifier.py · codex_observer.py · attestation_ledger.py
             + gateway_journal.py · control_server.py · utils.py
control/     + __init__.py · __main__.py · main.py · control_config.py · control_client.py · decision_signer.py
             + status_command.py · engagement_command.py · sessions_command.py · requests_command.py
             + decide_command.py · select_command.py · create_command.py · cancel_command.py
             + history_command.py · timeline_command.py · recover_command.py · gateway_command.py · utils.py
~ __init__.py (orbital_core's docstring)
pyproject.toml (~): console scripts orbital-host, orbital-gateway, orbital-control
```

Layering: `models`, `auth`, `bridges/utils.py` depend on nothing else; `gateway` depends on `models`, `auth`, `bridges/utils.py` and the shared request base; nothing in either agent sandbox imports `host`, `gateway` or `control`.

**85 new files, 22 changed**, plus `pyproject.toml`.

---

## 10. Implementation phases and commit plan

Working rules: Python in `.venv` (3.14), the harness also on 3.11 and 3.12; every phase passes `ruff check`, `ruff format --check`, strict `mypy` and its temporary tests (and all earlier ones); one file per commit; `git var GIT_AUTHOR_IDENT` checked first; a failed gate stops the work and is reported.

| Phase | Requirement | Files (one commit each) | Exit gate (planned tests) |
|---|---|---|---|
| 0 | — | `~ plans/R1a.md` (this revision) | G0: your approval |
| 0.5 | D12 | none: **you** run R1's re-test A-1, A-2, A-3 on the unchanged R1 code | Your results recorded |
| F | R1a-02, 05, 06; OD-1 | none (G2 only): §11.1, through a temporary recording gateway; then `~ plans/R1a.md` with G-1 … G-3 results | Your review |
| 1 | **R1a-01**, OD-8 | `+` the 21 models; `~ models/error_code.py`, `~ models/utils.py`; `~ bridges/utils.py`; `+` every `host/` file except `recovery_reconciler.py`; `+ server/json_request_handler.py`; `+ gateway/__init__`, `__main__`, `main`, `gateway_config`, `gateway_service`, `provider_listener`, `upstream_relay`, `codex_observer`, `attestation_ledger`, `gateway_journal`, `control_server`, `utils`; `+` `control/` `__init__`, `__main__`, `main`, `control_config`, `control_client`, `decision_signer`, `status_command`, `engagement_command`, `sessions_command`, `select_command`, `gateway_command`, `utils`; `~ pyproject.toml` | UT-ENG, UT-STORE, UT-SIGN, UT-ATT; IT-01a |
| 2 | **R1a-02**, OD-1 | `+ executor/transcript_probe.py`; `~` executor `process_output`, `process_runner`, `claude_code_executor`, `utils/process_runner`, `utils/claude_code_executor`; `+ server/scope_lock.py`, `+ server/executor_store_schema.py`; `~ server/request_handler.py`, `task_registry.py`, `task_supervisor.py`, `bridge_server.py`, `server_config.py`, `errors.py`, `utils.py`; `~ host/session_authority.py`, `executor_link.py`, `agent_request_handler.py`, `gateway_link.py`; `+ gateway/dispatch_registry.py`, `+ gateway/claude_admission.py` (C1, C2, C3, C5), `~ gateway/gateway_service.py`; `+ client/session_client.py`, `+ client/utils/session_client.py`, `~ client/client_config.py`; `+ cli/delegate_command.py`, `+ task_command.py`, `+ selection_command.py`, `~ cli/main.py`, `~ cli/utils.py`, `~ cli/serve_command.py`; `+ control/create_command.py`, `~ control/main.py` | UT-DISP, UT-GW (C1–C3, C5); IT-01; IT-08 |
| 3 | **R1a-03** | `~ host/session_authority.py`, `agent_request_handler.py`, `operator_request_handler.py`; `~ gateway/codex_observer.py` (propose and withdraw forms); `~ client/session_client.py`; `+ cli/propose_command.py`, `~ cli/main.py`; `+ control/requests_command.py`, `+ decide_command.py`, `~ control/main.py` | UT-DEC (part); IT-02, IT-03 |
| 4 | **R1a-04** | `~ host/session_authority.py`, `authority_store.py`, `executor_link.py`; `~ gateway/claude_admission.py` (activation targets); `~ server/request_handler.py`, `task_supervisor.py`; `+ control/cancel_command.py`, `~ control/main.py` | UT-DEC, UT-SEL |
| 5 | **R1a-05**, OD-1 | `+ executor/process_inspector.py`; `~ executor/claude_code_executor.py`, `~ executor/utils/claude_code_executor.py`; `~ server/task_supervisor.py`, `server_config.py`; `~ host/session_authority.py`; `+ gateway/conversation_chain.py`, `+ gateway/request_classifier.py` (C4), `~ gateway/claude_admission.py` | UT-SLOT, UT-GW (C4); IT-04, IT-10 |
| 6 | **R1a-06** | `+ host/recovery_reconciler.py`; `~ host/host_service.py`, `executor_link.py`, `authority_store.py`, `gateway_link.py`; `~ gateway/gateway_journal.py` (reconciliation reads); `~ server/task_registry.py`, `request_handler.py`; `+ control/recover_command.py`, `~ control/main.py` | UT-REC; IT-05, IT-09, IT-11 |
| 7 | **R1a-07** | `~ host/agent_request_handler.py`, `operator_request_handler.py`; `~ cli/selection_command.py`; `+ control/history_command.py`, `+ timeline_command.py`, `~ control/main.py` | UT-SNAP; IT-06 |
| 8 | **R1a-08** | `~ host/agent_request_handler.py` (v1 policy, mapping, retention answers), `~ client/session_client.py`, `~ bridges/__init__.py`, `~ bridges/cli/__init__.py`, `~ orbital_core/__init__.py` | V1-REG; IT-06, IT-07; PKG-1a; SA-1a; CLI-1a |
| 9 | all | fixes only | G1: whole matrix on 3.14, 3.11, 3.12 |
| 10 | all | fixes only (G2 only) | L-1 … L-6 |
| 11 | — | `~ README.md`, `~ docs/bridges.md`, `+ docs/sessions.md` | Your review |
| 12 | — | `~ plans/R1a.md` (verification status, gate results) | Report |
| 13 | — | your acceptance S-0 … S-7 | G3 |

About **85 `add:` and 63 `change:`** code commits (counting `pyproject.toml`), 3 documents, plus plan revisions.

---

## 11. Verification plan

Every test below is **planned**; none has run. Facts already verified are in §2.3 with their evidence.

### 11.1 Live Claude budget (P1, not granted)

Runs counted as §3.3 defines, nested starts included.

| Activity | Runs | Content |
|---|---|---|
| Phase F | ≤ 9 | All through a temporary recording gateway in `.tmp/r1a/` that enforces C1 and C2 and records what C3 and C4 would decide (it relays authentication headers unchanged and logs none). **F-1** a new session doing ordinary coding (Bash, Edit) with a genuine subagent: G-1, G-2, G-3 classes (1). **F-6** a turn on that session killed with SIGTERM mid-turn (1). **F-2** a prompted resume of that session from another process: same id, history intact (1). **F-3** a prompted resume of an unknown id (1). **F-8** a task instructing Claude to start `claude` from Bash, from Python and from a detached background process: the outer run (1) and each nested start (3), each refused at the gateway, so none reaches the provider (4). The harness counts nested starts under its subreaper and stops the outer process when the third appears, so Claude's own retries add no run. One run spare for a retry. |
| Harness | 0 | Fake CLIs and a fake provider only |
| Stage R | ≤ 10 | Through the gateway: **L-1** two tasks with recall (2); **L-2** approved create of B (1); **L-3** return to A with its next input (1); **L-4** a long task with a deferred switch, then B's first input, then a subagent task (3); **L-5** SIGKILL of the executor during one run and of the host service during another (2); **L-6** an activation failure Claude Code reports (1). Missing history is refused before launch and costs no run. |

Total at most 19.

### 11.2 Temporary harness

`.tmp/r1a/`: `fakes/fake_claude.py` (session store, `--session-id`, `--resume`, `init`/`result`, memory; modes sleep, crash, api-error, mismatch, delayed-init, tool-tree, leftover, nested (plainly, without the marker, from Python, double-forked, forcing the selected session id), subagent, compaction, raw-call); `fakes/fake_provider.py` (a model endpoint behind the real gateway that records every request it receives); `fakes/fake_codex_stream.py` (Codex-style response streams with tool calls, for attestation); `keys/` (a test signing key: I act as the operator in tests); `old-server/` (`git archive 1ce58b8`); `tests/`; `runs/`; `stage-r/`.

### 11.3 Test matrix (all planned)

| ID | Scenario | Expected |
|---|---|---|
| UT-ENG, UT-STORE | Engagement modes; migrations; refusal of a newer store; locks | §6.2, D8 |
| UT-SIGN | Documents kept byte for byte; rendered fields equal parsed bytes; signature, principal, namespace, time; `valid-before`; **an unknown field or version 2 refused** | §6.4 |
| UT-ATT | Attested-form parsing (quoting, delimiters, `--heredoc`); digest equality between gateway and host; single use; validity until C's next request carrying the call's output (+10 s, at most 1 h), including a call held 10 minutes for your Codex approval; an identical resubmission without an attestation; a copy of C's command submitted first by another process (same task, C's submission returns it); a command from another thread's stream; a command with no stream; an option added later is covered by the digest | §5.7, §7.5 |
| UT-GW | C1 … C5 on synthetic streams: no dispatch; another session id; wrong first input; chain extension, announced subagent, compaction, housekeeping caps; divergence; deadline | §5.7 |
| UT-DISP | argv; gateway variables per launch; `init`/`result` checks; environments without credentials | §8.2 |
| UT-DEC | Request against the current selection; order of decision checks; replay; expiry; staleness; mismatch; withdrawal | §8.3 |
| UT-SEL | §6.6 rechecks; deferral; quiescence; a launch delayed 30 s after its dispatch opened (deadline unchanged); commit atomicity; activation confirmed, failure, exit without report, delayed start-up; first input only to the target | §6.6, §8.4 |
| UT-SLOT | Both slots; draining; subreaper; nested and foreign detection without flags or markers | §8.5 |
| UT-REC | Every row of §8.6 | §8.6 |
| UT-SNAP | Snapshot states; stamps; transition order | §7.6 |
| IT-01a | Bound engagement by a signed decision; unsigned refused; adoption with a first input; reattach | R1a-01 |
| IT-01 | **Positive:** two tasks in A doing ordinary coding through the gateway (fake Bash, Edit), distinct ids, fixture recall, the fake provider receives every request, no refusal | R1a-A1 |
| IT-02 | First session proposed, then B; withheld; denied; approved: one creation, B without A's memory; replay no effect | R1a-A2 |
| IT-03 | Return to A needs a separate decision with its next input; commits on `init`; stale decision refused; self-approval impossible from either sandbox; forged signer refused | R1a-A3 |
| IT-04 | While A works: a v1 submission (compatibility engagement) and a switch race it; at most one fake root; **positive: a genuine subagent works through the gateway**; leftovers keep `draining`; B starts after quiescence | R1a-A4 |
| IT-10 | **Prevention:** during a task, nested `claude` started plainly, without the marker, from Python and double-forked: the fake provider receives none of their requests; one forcing the selected session id: refused by C4; a raw model call: refused; the supervised turn completes | OD-1 |
| IT-05 | Restart idle; SIGKILL of the executor after launch; SIGKILL of the host after sending; retries return the record; missing history; activation failure; exit without `init`; delayed `init` | R1a-A5 |
| IT-11 | **Command N ran, its acknowledgement was lost, the executor store restored to N−1:** the journal shows forwarded requests → no re-send, `unknown` or `confirmed_exit`; the same with the journal showing nothing forwarded and the dispatch closed → `not_started`, no turn; journal unavailable → `unknown`, work held | R1a-06 |
| IT-06 | Compatibility engagement: R1 client `ping`, `submit`, `wait`; bound engagement: R1 `submit` → `400`; v2 client against R1 server: `capability_missing`; **a pruned v1 task: `404 unknown_task`; resubmission of its id: `409 task_id_conflict`**; stale requests | R1a-A6 |
| IT-07 | Fixture thread ids: **positive: thread C's attested `delegate` and `propose` admitted**; thread D's model emitting `delegate` with `ORBITAL_CODEX_THREAD_ID=C`: `403 attestation_missing`; a CLI run with no model stream: `403 attestation_missing`; D's v1 submission refused | R1a-A7, OD-8 |
| IT-08 | A second executor, host service or gateway | Refused; stale epoch fenced |
| IT-09 | Disk pressure on each store; restored host store; restored executor store; **a gateway journal restored to before N's first forwarded request** (sequence regression detected, the host's `forwarded` notice keeps N from `not_started`); older code against a newer store | §8.6 |
| V1-REG | R1 behaviours kept, adapted from `.tmp/relocation-verify/tests` | Pass; differences listed |
| CLI-1a · SA-1a · PKG-1a | Outputs and exit codes; static audit (no Docker, `sbx` or OpenAI SDK; explicit environments without ORBITAL credentials; AF_UNIX only for the operator socket; no lock, socket or temporary file outside configured directories); packaging | Clean |

### 11.4 Stage R (G2 only)

L-1 … L-6 with the real Claude Code here, the host service, the gateway (recording mode with its admission rules on) and the executor as local processes. The Codex side is the CLI, on a compatibility engagement and on a bound engagement with fixture thread ids and fixture Codex streams, labelled as such.

### 11.5 Your acceptance run

| Step | Covers | Outline |
|---|---|---|
| S-0 | setup | Host: Python ≥ 3.11, OpenSSH; a release copy of the commit under test outside every directory mounted into an agent sandbox; `ORBITAL_HOST_SANDBOX_MOUNTS`; signing key; trusted signers; `orbital-host serve`. Claude sandbox: stop the R1 server, unpublish its 8765; the executor with its key entered as §12 says; `sbx port publish <claude-sandbox> 127.0.0.1:8775:8775`. Record versions and the commit. |
| S-0a | G-4 | Provision the gateway (variant S): an operator-only sandbox with no agent session and no mount shared with either agent sandbox, credential injection for its model requests, `orbital-gateway serve`, its port published to host loopback. Policy: the Claude sandbox denied `api.anthropic.com`, allowed `localhost:8790`; show that `curl https://api.anthropic.com` from the Claude sandbox is blocked and that a task through the gateway works with your sign-in type (G-1). |
| S-0b | R-8 | Run thread C's Codex under a dedicated non-root user and every other agent process without root capability; show that another thread can neither read C's `~/.codex`, nor see C's processes in `/proc` (`hidepid=2`, or a PID namespace per thread), nor run `sudo`. If you cannot, R-8 stays open. |
| S-0c | G-5, G-6 | Configure thread C's Codex backend to the gateway; one turn; `orbital-control gateway` shows the turn attributed to C; a second top-level thread attributed to itself, not C. |
| S-1 | A1 | `engagement create --codex-thread C`; install the coordinator credential; `orbital-control create` A; Codex delegates "Remember the code word ORB-<random>; do not write it anywhere", then "Reply with the code word". Two task ids, the same C and A, no decision between, both attested to C. |
| S-2 | A2 | Codex proposes B; pending; deny; propose again; `show` renders the full brief; approve. One creation; B unaware of the code word; replayed approval: no effect. |
| S-3 | A3 | Codex proposes a return to A with next input "Reply with the code word"; approve separately; the selection changes when `init` reports A; the reply recovers the word. A decision from the old revision: `stale_decision`. Neither agent can approve. |
| S-4 | A4, OD-1 | A long task on A; meanwhile a deferred switch, a v1 `submit` (`400`), and a sampler in the Claude sandbox. Then a subagent task. Then a task asking Claude to start `claude` from Bash, from Python and from a background job: each refused at the gateway (journal), `nested_run` opened, the turn continues. |
| S-5 | A5 | Restart idle; kill the executor after a launch; kill the host service after a dispatch; `wait` appends no turn; a switch to a session whose transcript you moved aside: refused before launch; an activation failure Claude Code reports: previous selection kept. |
| S-6 | A7, OD-8 | On the bound engagement: `codex resume C`, delegate again (attested, admitted); a new top-level thread D delegating with `ORBITAL_CODEX_THREAD_ID=C`, a `propose`, a v1 `submit`: refused (`403 attestation_missing`, `403`, `400`); the binding unchanged. |
| S-7 | A6 | `engagement close`; then a compatibility engagement (one engagement is open at a time): R1 client `ping`, `submit`, `wait`; R1a client against an R1 server: missing capability; a late request from a former selection. |

Evidence: commit; versions; host, gateway and executor logs; `orbital-control timeline --json`, `history` and `gateway`; each step's JSON and exit code; sampler output; turn counts.

### 11.6 Verification split

| Requirement | After Phases 9–10 (planned) | Only your run shows |
|---|---|---|
| R1a-01, OD-8 | Fixture attestation; Stage R with fixture threads | G-5, G-6, S-0b, S-1, S-6 |
| R1a-02 | Fixture; real continuity through the gateway (L-1) | Through your proxy and gateway placement (S-1) |
| R1a-03, 04 | Fixture; real create and return (L-2, L-3) | Codex proposing; S-2, S-3 |
| R1a-05, OD-1 | Fixture prevention (IT-10); real nested starts refused (F-8) | G-4, S-4 |
| R1a-06 | Fixture; real crashes (L-5, L-6) | S-5 |
| R1a-07, 08 | Fixture; R1 code | S-6, S-7 |

### 11.7 Hand-over report (Phase 12)

The commit; what ran, by component and interpreter; Stage R runs counted per §3.3; G-1 … G-6 status; each requirement's status with evidence; deviations; open items from §5.7.

---

## 12. Deployment changes for your sandboxes

| Item | R1 | R1a |
|---|---|---|
| Processes | `orbital-bridge serve` in the Claude sandbox | `orbital-host serve` on your host; `orbital-gateway serve` in its operator-only placement; the executor in the Claude sandbox; all ORBITAL authorities from a release copy outside sandbox mounts |
| Ports | Claude sandbox 8765 published | Host `127.0.0.1:8765` (host service); `sbx port publish <claude-sandbox> 127.0.0.1:8775:8775`; the gateway's 8790 published to host loopback; Codex policy `localhost:8765` and `localhost:8790`; Claude policy `localhost:8790`, model host denied |
| Credentials | One `ORBITAL_BRIDGE_KEY` in both sandboxes | Codex sandbox: the coordinator credential file. Claude sandbox: `ORBITAL_EXECUTOR_KEY`, set only in the shell that starts the executor (`read -rs ORBITAL_EXECUTOR_KEY; export ORBITAL_EXECUTOR_KEY`), never in `/etc/sandbox-persistent.sh`, a profile, the worktree or history. Host: executor key, gateway key, trusted signers, your signing key. Provider credentials: Docker Sandboxes' injection (variant S). Nothing credential-bearing goes into a project directory. |
| Codex | — | Thread C's model backend set to the gateway (S-0c) |
| First use | `submit` at once | `orbital-control engagement create`, a first session, then tasks |
| R1 procedure | `plans/R1.md` §16 | Valid only for the unchanged R1 code (Phase 0.5) |

---

## 13. Limitations, risks and assumptions

| # | Item | Kind | Handling |
|---|---|---|---|
| K1 | `--resume` in print mode keeps the id; `init` reports `session_id` | Assumption | Phase F |
| K2 | `CODEX_THREAD_ID` reaches Codex's shell; `*KEY*` variables do not | Assumption | S-0; hints never authenticate |
| K3 | Thread proof | **Operator decision OD-8**; Open | Gateway attestation (§5.7); residual R-8 needs S-0b |
| K4 | Transcripts are agent-writable | Limitation | Evidence only; the gateway journal is the independent record |
| K5 | Claude acts inside its own sandbox as the executor's user | **Operator decision OD-1**; Open until G-1 … G-4 | Prevention at the gateway (§5.7); detection and tool restrictions supplement; Claude can still alter the executor's evidence |
| K6 | Large stream-json output | Risk | Only `init` and `result` kept; 32 MiB cap |
| K7 | A person runs `claude --resume` in the Claude sandbox | Risk | The gateway refuses it outside a dispatch; `foreign_run` |
| K8 | Host clock skew against `decided_at` | Risk | Configurable window |
| K9 | Python 3.11+ and OpenSSH on your host | Prerequisite | S-0 |
| K10 | ORBITAL authorities inside a sandbox mount would be agent-writable | Risk | Release copy; start-up refusal |
| K11 | Claude Code's request classes change between versions | Risk | C4 fails closed; every refusal is journaled; G-3 re-run for each upgrade |
| K12 | The gateway is a new single point of failure for model access | Risk | `gateway_unreachable` refuses admission; a task in flight stops reaching the provider and ends by evidence |

---

## 14. Out of scope

R2 (skills, events, replies), R3 (cockpit, terminals, takeover, Stop, usage, Git, metrics), R4 (Linux host, remote monitors); cancelling a running task through the API (R3's Stop); TLS on the agent gateway; more than one engagement at a time; the reusable dual-sandbox integration harness (a separate host-side component, planned later); a permanent test suite.

---

## 15. Definition of done

- [ ] G0: revision approved; recommendations among D1–D18 decided (D2's enforcement, D9's requirement and D16 are your decisions); P1 granted or declined.
- [ ] Phase 0.5: your R1 re-test results recorded.
- [ ] Phase F done under G2, or skipped by your decision; G-1 … G-3 recorded.
- [ ] G1: phases 1–8 committed in order; the whole matrix passes on 3.14, 3.11, 3.12.
- [ ] Stage R within the granted ceiling, runs counted per §3.3.
- [ ] Documents reviewed; hand-over recorded.
- [ ] G3: S-0 … S-7 passed with live ids recorded separately; G-4 … G-6 recorded; OD-1 and OD-8 shown met, or left open by your explicit decision on the items of §5.7.

---

## 16. Forward compatibility with R2, R3 and R4

| Later need | Provided by R1a | Added later without rework |
|---|---|---|
| R2 events, replies, reports | Host store with migrations; the gateway; `/x1/state`; epochs; attested forms | Events at the host; a worker socket at the executor; `reply` as an attested form |
| R2 skills | `delegate`, `propose` in the attested form; `--print-delimiter`, `--heredoc` | Skills use these commands |
| R3 cockpit | Authority on the host; must-understand decision documents rendered from their bytes | The app renders and signs the same documents |
| R3 interactive terminal | Slots; dispatches with `deadline_at` at the gateway; the journal as evidence | Interactive turns as dispatches; turn evidence from the journal; deadline extension |
| R4 remote | Host store, socket, executor and gateway links; trusted signers; decision version 1 must-understand | Decision version 2 with a host challenge; device authorization carried to endpoints |

---

## 17. Revision 3 corrections

Each row names the governing requirement or decision, the enforcing component, a test that fails on revision 2, and the evidence that closes it.

| # | Correction | Governs | Enforced by | Test failing on revision 2 | Evidence to close |
|---|---|---|---|---|---|
| C3-1 | Unauthorized creation and switch prevented before any provider request, nested starts included; K5 replaced by a requirement | OD-1, R1a-05 | Gateway C1–C3, C5 under your network policy | IT-10: revision 2's fake provider receives the nested `claude`'s request | IT-10, F-8, G-1, G-2, G-4 (S-0a), S-4 |
| C3-2 | A deliberate second process on the selected session and raw model calls refused | OD-1, R1a-05 | Gateway C4 | IT-10 (forced session id): revision 2 admits it | IT-10, G-3 across F and Stage R |
| C3-3 | Thread proof by attestation; K3 replaced by a requirement; residual R-8 named | OD-8, R1a-01 | Gateway codex observer, host admission | IT-07: revision 2 admits thread D with C's hint | IT-07, UT-ATT, G-5, G-6 (S-0c), S-6; R-8 by S-0b |
| C3-4 | Who controls launch, model access, selection, credentials and records | OD-1 | — | — (documentation) | §5.3 reviewed |
| C3-5 | Recovery: matching sequences no longer prove a command did not run; re-send only on a closed dispatch with nothing forwarded | R1a-06 | Host reconciler with the gateway journal | IT-11: revision 2 re-sends N and doubles the turn | IT-11, L-5, S-5 |
| C3-6 | One canonical `deadline_at`, fixed at dispatch opening; request and approval expiry separate | R1a-04, OD-3 | Host, executor, gateway C5 | UT-SEL: a launch delayed 30 s after its dispatch opened; revision 2 derives the deadline from the launch, so it ends 30 s late | UT-SEL, UT-GW |
| C3-7 | Approved first task: task id, target, revision, brief bytes and digest, timeout rechecked at dispatch and at the gateway; controls during uncertain activation listed | R1a-04 | Host, gateway C3 | UT-SEL: revision 2 never rechecks the task id or timeout and lets the input reach any session the process names | UT-SEL, IT-02, L-2 |
| C3-8 | Decision documents are must-understand and contain the full brief; rendering comes from the signed bytes | R1a-03, R4-05a | Host verifier, `orbital-control` | UT-SIGN: revision 2 accepts a document with an unknown `challenge` field | UT-SIGN, S-2 |
| C3-9 | v1 after pruning answers `404 unknown_task`; reuse of the id answers `409 task_id_conflict` | R1a-08, OD-2 | Host agent handler | IT-06: revision 2 has no defined answer and could show a record without its response | IT-06, V1-REG |
| C3-10 | Runs recounted: prompted resumes and every nested start counted | OD-5 | — | — | §11.1 total ≤ 19 |
| C3-11 | Gates separated: plan approval, fixture work, live permission, acceptance | OD-5 | — | — | §3.4 |

---

## 18. Revision history

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-11-28 | Initial plan for review (`85d557d`). |
| 2 | 2026-11-29 | Host-side authority; signed decisions; outcome classes; v1 per OD-2; R1 re-test first; run definition (`b55a739`). |
| 3 | 2026-11-30 | Your nine operator decisions. A provider gateway under your control prevents unauthorized creation and switches and attests the selected thread, with feasibility gates and named residuals. Recovery by gateway evidence. One canonical deadline. Must-understand decision documents with the full brief. v1 retention answers. Runs recounted. Gates separated. §17 lists the corrections. |
