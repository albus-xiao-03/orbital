# R1a Implementation Plan — engagement binding and Claude session continuity

> **Status:** Revision 4, for your review. Nothing is implemented. One choice is yours before implementation: the enforcement architecture (§5.7, OD-10, D19). Sections that depend on it are marked **Conditional (§5.7)**; they are written for the recommended candidate G, and §5.9 states what changes under L or C. Four gates apply in order (§3.4): plan approval with your architecture choice, offline fixture work, live-test permission, release acceptance; the one exception you may grant is Phase F under its live-test permission before you choose, as evidence for the choice. This revision changes no code and runs nothing live.
> **Implements:** `specs/R1a.md` (R1a-01 … R1a-08, acceptance R1a-A1 … R1a-A7) · **Builds on:** R1 as implemented in `orbital_core.bridges` at `1ce58b8` · **Governed by:** `CONSTRICTION.md`, which overrides this plan, every decision in it and every permission recorded in it.
> **Branch:** `dev/advance` · **Revision 1:** `85d557d` (2026-11-28) · **Revision 2:** `b55a739` (2026-11-29) · **Revision 3:** `4ce7259` (2026-11-30) · **Revision 4:** 2026-12-04, after your three decisions of 2026-12-04 (§5.1: OD-10 … OD-12) and the remaining revision-3 findings. §17 lists every correction with its test and closing evidence.
> **Plan family:** `plans/R1a.md` → `plans/R2.md` → `plans/R3.md` → `plans/R4.md`, released in that order. Each plan stands on its own; §16 lists what later plans extend.
> **Labels used in this plan:** **Operator decision** (OD-n): settled by you; never reopened here. **Recommendation**: my technical proposal, awaiting your approval. **Assumption**: not yet established, with the evidence that will settle it. **Request**: a future permission request, not granted. **Granted permission**: a permission you gave earlier, with its date. **Open**: a requirement this plan cannot yet show to be met, with its blocker and the smallest verification that could close it. **Conditional (§5.7)**: depends on the enforcement architecture you choose; written for G, with the L and C differences in §5.9. **Documented**: stated in Claude Code's documentation as read on 2026-12-04 (§2.3), not yet observed on your installation. Tests are **planned** unless marked **verified**, with their evidence. In protocol text, a *verified* response (for example verified `400 invalid_request`) is R1's term for a reply whose authentication the client checked; it is not a test label.
> **Words used:** *host service* is `orbital-host`, on the machine that runs the sandboxes, outside them; *enforcement point* is the operator-controlled component that decides whether Claude work reaches the model provider: the gateway under G, the launcher and its launch sandbox under L, both under C (§5.7); *gateway* is `orbital-gateway`, the provider gateway (§5.8); *launcher* is `orbital-launcher` (§5.9); *dispatch* is one task's time-bounded permission at the enforcement point; *access record* is the enforcement point's durable record of what a dispatch did (§6.7); *executor* is `orbital-bridge serve` inside the Claude sandbox; *coordinating agent* is Codex, which the specification calls the coordinator; *operator* is you.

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
17. [Revision 4 corrections](#17-revision-4-corrections)
18. [Revision history](#18-revision-history)

---

## 1. Summary

R1 starts a fresh Claude Code session for every task. R1a gives ORBITAL one **engagement**: one bound top-level Codex thread and one selected Claude conversation in which ordinary tasks continue. Codex can propose a fresh conversation or a return to a retained one; only your explicit decision can make it happen, and nothing the agents can write decides or bypasses that.

- **Your architecture choice comes first (OD-10).** §5.7 compares an isolated launcher (L), the model gateway (G) and their combination (C) on one scenario: a delegated tool starting an unapproved top-level Claude session while A works, traced through process creation, start-up hooks, session creation and the first model request. **Recommendation: G.** It is rewired so that Claude Code keeps your claude.ai login: only `ANTHROPIC_BASE_URL` is set, because revision 3's `ANTHROPIC_AUTH_TOKEN` would displace your subscription, as Claude Code's documentation states. Everything that does not depend on the choice is revised now; the rest is marked conditional.
- **Authority and records on the host (OD-1).** As revision 3: the host service keeps the binding, trusted signers, decisions, replay records and task ledger; your decisions are SSH-signed must-understand documents containing everything you approve.
- **Prevention before it happens (OD-1), conditional.** Under G, your network policy denies every Anthropic host to both agent sandboxes, and the gateway forwards a model request only for an open dispatch of the selected session. A `claude` that a task starts by any route, a cloud or Remote Control session and a raw model call never reach the provider. Ordinary coding tools and genuine subagents keep working.
- **Thread proof (OD-8), conditional.** A delegation, proposal or reply is admitted only with an attestation that thread C's model emitted that exact command, which now names the Claude session and selection revision it was authorized for.
- **An exact signed cutoff for an approved first task (OD-12).** You see and sign the absolute deadline together with the task id, brief, target and expected revision. Approve at 10:00 with a 10:30 cutoff: if the old session becomes idle at 10:20 the task has ten minutes; at or after 10:30 it never starts. Nothing but an extension you sign changes it, and each extension has one outcome: applied before the deadline (the executor's record), refused (on positive evidence only), or unknown until that evidence arrives.
- **One working root, kept occupied.** Processes that a task's root leaves behind keep the slot, for the same session too, until they end or bounded termination confirms their exit.
- **Recovery by stable ids and independent evidence.** A lost acknowledgement of a dispatch opening is reconciled by its id before the slot is released or anything is retried. Selection comes only from the host store, launch and model quiescence from the access record, and process quiescence from positive executor evidence or bounded termination (§6.7). Every start of the host service begins a new authorization epoch: an approval not yet applied must be signed again.
- **R1 kept on the wire; legacy access narrowed (OD-2).** v1 submissions are refused on your thread-bound engagement and served on compatibility engagements; a pruned v1 task answers with R1's own retention meaning.
- **Verification.** A temporary harness with fake CLIs and a fake provider covers every rule. Live Claude runs need your separate grant (at most 19, §3.2), and none is authorized. Live Codex and host-level steps are yours.

---

## 2. Starting point

### 2.1 Project state on 2026-12-04

| Item | State |
|---|---|
| R1 | Implemented in `orbital_core` (46 modules; standard library only). Fix round 1 done. Your targeted re-test (A-1 D-9, A-2 D-7, A-3 D-2) is pending and is scheduled on the unchanged R1 code before any R1a code (Phase 0.5). |
| Branch | `dev/advance` at `09dd0ff`: R1 code identical to `1ce58b8`, plus the revision-3 plans (`4ce7259` … `09dd0ff`). No code change since revision 2. |
| Environment | `.venv` (Python 3.14.10); uv Python 3.11.18 and 3.12.16; OpenSSL 3.5.9; OpenSSH 10.0; Claude Code 2.1.336 (it updated itself from 2.1.332 after revision 3); Codex CLI 0.172.0, not logged in. |

### 2.2 What R1 does today that R1a changes

Paths are relative to `orbital_core/bridges/`. Line numbers are those of `1ce58b8`; they match the ranges the spec cites for `e005938`, which was not consulted.

| Behaviour | Where | Consequence for R1a |
|---|---|---|
| The client creates a fresh UUID per task | `client/bridge_client.py:62` | Kept: the task id stays the client's; it is no longer a session id. |
| The executor passes the task id to `--session-id` | `executor/utils/claude_code_executor.py:38-43`, `executor/claude_code_executor.py:67` | Replaced: the session id comes from the host's selection; `--resume` continues it. |
| Codex reaches the Claude sandbox's server directly; that server decides everything | R1 topology, `plans/R1.md` §5 | Replaced: Codex reaches only the host service; the executor acts only on its commands; model access goes through the enforcement point (§5.7). |
| `--resume`, `--continue`, `--session-id` refused in `claude_args` | `server/server_config.py:40-50` | Kept and widened (§8.5). |
| The registry is in memory; `admit` rejects a second task while one runs | `server/task_registry.py:45-72` | Admission moves to the host service; the executor keeps a persistent evidence record. |
| A crash orphans the Claude process; descendants are tracked only in memory | `server/task_supervisor.py:33-81`; `executor/process_runner.py` | The executor becomes a child subreaper, so every process a run starts stays under it; leftovers and orphans are reconciled (§8.5, §8.6). |
| The v1 health body must be exactly `{"service": "orbital-bridge", "protocol_version": "1"}`; v1 codes and keys are decoded strictly | `client/utils/bridge_client.py:112-121`; `models/error_code.py`; `models/task_result.py:86` | The host service answers v1 byte-for-byte; v1 routes never carry a new code or key. |
| One key for everything, held in both sandboxes | `auth/`, `plans/R1.md` §9 | Separate credentials by role (§5.2); none of the privileged ones reaches an agent. |

### 2.3 Facts established while planning

No provider account was used and no CLI was run against a provider. Claude Code and Codex were inspected only through `--help`, the offline Codex schema and the strings of their installed binaries. Claude Code's documentation was read on 2026-12-04 by a documentation agent that used no account and sent no project detail; the pages are named in each row.

| Fact | Source | Use | Status |
|---|---|---|---|
| Claude Code 2.1.336 has `--resume`, `--session-id`, `--fork-session`, `--output-format stream-json`, `--settings`, `--setting-sources`, `--plugin-dir`, `--restricted`, `--safe-mode`, `--bare`, `--system-prompt-snapshot`; `--bg`, `--cloud`, `--remote-control`, `--teleport` and `--environment` open other kinds of session; `--bare` skips hooks, auto-memory and `CLAUDE.md` discovery but "OAuth and keychain are never read"; `--safe-mode` disables `CLAUDE.md`, skills, installed plugins, hooks and MCP servers while authentication works normally | `claude --help` (2026-12-04, `.tmp/plans-20261204/checks/claude-help.txt`) | Dispatch by exact id; deny-list (§8.5); context control (§5.7) | **Verified** (help text); behaviour confirmed in Phase F |
| Authentication precedence: cloud-provider credentials, then `ANTHROPIC_AUTH_TOKEN` (sent as `Authorization: Bearer`), `ANTHROPIC_API_KEY`, `apiKeyHelper`, `CLAUDE_CODE_OAUTH_TOKEN`, profile credentials, and the claude.ai login last. An API key is "used instead of your … subscription even if you are logged in"; Console usage "is billed per token to your organization" | Documentation: `authentication`, `env-vars`, `costs` pages | Why revision 3's `ANTHROPIC_AUTH_TOKEN` is dropped (D21) | **Documented** |
| Setting only `ANTHROPIC_BASE_URL`, "without a gateway credential, doesn't replace the subscription … a saved claude.ai login remains the active credential, so its usage limits and billing apply" | Documentation: `llm-gateway`, "Subscriptions and gateways" | The gateway's wiring (§5.8) | **Documented**; on your installation, gate S-0a |
| A gateway must forward `anthropic-version` and `anthropic-beta` unchanged (stripping the claude.ai OAuth value fails with 401); requests carry `x-claude-code-session-id`, "a unique identifier for the current Claude Code session"; Remote Control is disabled when the base URL is not `api.anthropic.com` (from 2.1.196) | Documentation: `llm-gateway-protocol`, `env-vars` | C2's session identity; the relay rules (§5.8) | **Documented**; presence on every request is gate G-2 |
| Its model requests also carry `x-claude-code-agent-id`, `x-claude-code-parent-agent-id` and `x-claude-code-prompt-id`; the 2.1.332 strings also name `CLAUDE_CODE_USE_GATEWAY`, which the documentation does not mention and R1a no longer sets | Strings of the installed binary | Subagent and turn identity at the gateway | **Verified statically**; presence is gate G-2 |
| OAuth sign-in "is designed to support ordinary use of Claude Code"; the terms do not prevent "an end user from signing in to the unmodified Claude Code binary with their own Claude subscription"; third-party developers may not "route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users"; Education plans are not addressed | Documentation: `legal-and-compliance` | Allowance and terms (§5.7) | **Documented**; your plan's terms and any organization policy are yours to confirm |
| `CLAUDE_CODE_SHELL_PREFIX` wraps "Bash tool calls, hook commands, status line commands, and stdio MCP server startup commands" (exec-form and PowerShell hooks excepted), documented as "useful for logging or auditing"; Claude Code's own sandbox "covers shell commands only", not file tools, MCP servers or hooks; a `SessionStart` hook cannot block a session (exit 2: "the session … proceeds"); managed settings apply "above every other level" | Documentation: `env-vars`, `sandboxing`, `hooks`, `settings` | Candidate L (§5.9); why no hook can enforce OD-1 | **Documented** |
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
| Layout | Python only, in `orbital_core/`: the existing `bridges/` plus `host/` (host service), `gateway/` (provider gateway, under G or C) or `launcher/` (under L or C), and `control/` (your command). No wrapper directories. |
| Git | Only `git add`, `git commit`, `git var GIT_AUTHOR_IDENT`, read-only `git log`/`show`/`diff`/`status`, and `git archive` of a commit of this branch. Never `config`, `push`, `branch`, `checkout`, `switch` or an equivalent; `reset` only with your explicit permission; no other branch. |
| Commits | One file and one whole-file operation per commit (`add:`, `change:`, `remove:`); code and documents separate. |
| Structure | One component per file; static helpers in the component's `utils.py`; producer and consumer of every changed message change in the same phase. |
| Tests | Temporary harnesses only, under `.tmp/r1a/`, never committed or deleted. The reusable dual-sandbox integration harness is a separate host-side component planned later; the fixtures here are scoped to R1a's own checks. |
| Temporary files | Only under `.tmp/r1a/`, including pytest's base directory and every lock, socket and state directory of processes under test. Program state of the services is not a temporary file of mine. |

### 3.2 Verification permissions

| # | Subject | Status | Content |
|---|---|---|---|
| P1 | Your Claude account | **Request — not granted** (OD-5) | A separate grant before developer-run live Claude testing for R1a, ceiling **19 runs** (Phase F at most 9, Stage R at most 10), retries included, counted as §3.3 defines. Credentials are never read, printed or copied; the recording gateway relays authentication headers without logging them. Every live process runs in a network namespace whose only route is the recording gateway (§11.1). If not granted, Phase F and Stage R are skipped and §11.6 reports the provider contract as unverified. |
| P2 | Codex CLI | **Granted permission** (2026-11-28), offline only | Installed files, `codex --help`, `codex app-server generate-json-schema`, binary strings. No login, no account, no live run. |
| P3 | Live Codex verification | **Operator decision OD-5**: performed by you | Every step that needs a logged-in Codex (§11.5), including gates G-5 and G-6. |
| P4 | Host-level operations | **Operator decision** (standing rule): performed by you | Network policy (every Anthropic host denied to both agent sandboxes), published ports, the enforcement point's sandbox (§5.7), your host's Python and OpenSSH, your signing key. I never run `sbx` or `docker`. |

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
| G0 Plan approval | Phases 1–9 (code, fixtures) | You | This revision approved, your architecture choice made (D19, §5.7), recommendations decided. Phase F may run earlier, under G2, as evidence for the choice: one candidate's set within its 9 runs (§11.1); evidence for a second candidate needs Stage R's runs or a larger grant from you |
| G1 Offline fixture work | Merging phases | Me | Each phase's gates (§10) on fixtures only; no provider contact |
| G2 Live-test permission | Phase F and Stage R | You | Your P1 grant, with its ceiling |
| G3 Release acceptance | R1a accepted | You | S-0 … S-7 passed; the chosen candidate's feasibility gates (G-1 … G-8, or LG-1 … LG-7, §5.8, §5.9) passed or their requirements left open by your decision; Phase 0.5 recorded |

Passing G1 says nothing about G2 or G3; a fixture result is never reported as live evidence.

---

## 4. Requirements traceability

### 4.1 Requirements

| Req | Short form | Design element | Verified by (all planned) |
|---|---|---|---|
| R1a-01 | Stable engagement; bind the Codex thread and the selected Claude root; operator starts or selects the first session; Codex's first creation uses the same path; reattach recovers the binding; no workaround through another engagement or client | Engagement record and coordinator credential at the host; thread proof by attestation of the exact command, session and revision (OD-8; conditional, §5.7); `orbital-control engagement create`, `select`, `create` | UT-ENG, UT-ATT; IT-01a, IT-02, IT-07; S-1, S-6 |
| R1a-02 | Distinct task id; ordinary tasks as turns of the selected session by verified provider id; record task, session, thread, dispatch evidence; resume across processes; fail visibly on mismatch; exact identity | Host task ledger; dispatch opened at the enforcement point by a stable id; `--resume`/`--session-id`; `init` and `result` checks; access record (§6.7, §8.2) | Phase F; UT-DISP; IT-01; IT-11b; L-1; S-1 |
| R1a-03 | Operator-only interface; Codex requests create-and-select or switch; show current, target, purpose, next input; one decision covers create plus selection; each later switch separately; continuing needs no approval; nothing else grants consent | Operator socket; signed decision documents containing the full next input, its authorized context and its exact cutoff (§6.4, §8.3) | UT-DEC, UT-SIGN, UT-CUTOFF; IT-02, IT-03; S-2, S-3 |
| R1a-04 | Bind and consume once; denial, expiry, staleness, replay change nothing; serialize; commit only when the old root is idle and the target verified; keep the last confirmed selection on failure or doubt; no double creation; fresh session from the brief; return restores history | Decision = request = current; signed cutoff (OD-12); approved first task rechecked at dispatch and at the enforcement point, its context and, on a return, its history checked (conditional); commit only when Claude Code reports the target and the access record shows its first request admitted; a new authorization epoch at every start (§6.6, §8.4) | UT-DEC, UT-SEL, UT-CUTOFF, UT-EPOCH; IT-02 … IT-06, IT-03b; L-2, L-3, L-4; S-2, S-3, S-5 |
| R1a-05 | One executing top-level Claude session across every path; defer transitions; approval does not cancel work; idle sessions use no slot; subagents under their parent; forks are creations | Host and executor slots, kept while any process of the prior root runs (§8.2); **prevention at the enforcement point** (conditional, §5.7); ancestry detection as supplement (§8.5) | UT-SLOT, UT-GW, UT-EVIDENCE; IT-04, IT-10; L-4; F-8; S-4 |
| R1a-06 | Persist binding, revision, decisions, dispatch information; exclude a second server; reconcile after restart and crash; hold on doubt; nothing creates or selects silently; never a second turn to recover | Host store; executor evidence store; the access record as independent evidence (§6.7); stable dispatch ids; locks, epochs, holds, tombstones (§8.6) | UT-REC; IT-05, IT-08, IT-09, IT-11, IT-11b; L-5, L-6; S-5 |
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

Your decisions, recorded once here for the whole plan family; each later plan repeats those that apply to it. OD-1 … OD-7 keep their revision-2 numbers, with the content you settled on 2026-11-30; OD-8 and OD-9 date from 2026-11-30; OD-10 … OD-12 record your three decisions of 2026-12-04. The second column maps each to the numbered item of your request of 2026-11-30, or of 2026-12-04 where it says so.

| OD | Your item | Your decision | Applies in |
|---|---|---|---|
| OD-1 | 1 | **Prevention under operator authority.** An unauthorized top-level Claude creation or switch is prevented before it happens, including one a Codex delegation asks Claude to start through its own coding tools. Enforcement is under operator-controlled authority outside the agents' writable control. Ordinary coding tools and genuine subagents are preserved. Provider tool restrictions and after-the-fact detection may supplement enforcement. One approval may cover a disclosed create-and-select; a return needs fresh approval. | R1a §5.2–§5.10, §8.2–§8.5; R2, R3, R4 |
| OD-2 | 3 | **Legacy v1.** v1 submissions are rejected on thread-bound engagements; the strict v1 wire contract is kept on explicitly enabled compatibility engagements, with a permitted submission tested there. | R1a D7, D16, §7.7; R2-A4; R3 |
| OD-3 | 4 | **Absolute deadline.** The original absolute task deadline continues through human takeover, handback, monitor disconnection and remote link loss; only an explicit operator extension changes it. | R1a §6.6; R3 §6.6; R4 §7.5, §8.2 |
| OD-4 | 6 | **Quota after reset.** A documented non-billable refresh if available; otherwise the timestamped last reading shown stale until ordinary activity supplies a fresh one; never a paid turn to refresh a display. | R3 D19, §8.1 |
| OD-5 | Verification permissions | **Verification permissions.** A separate grant per release before developer-run live Claude testing; ceilings R1a 19, R2 13, R3 16, R4 4, retries included; runs as §3.3 defines; none authorized yet; live Codex verification and host-level operations are yours; the R2 logged-out skill-discovery probe permitted at its stage, isolated, without inherited provider credentials or provider networking. | Every plan's §3 |
| OD-6 | 7 | **Swift dependency.** One exactly pinned SwiftTerm dependency, conditional on an early genuine macOS build and terminal smoke test. | R3 D2, Phase F-M |
| OD-7 | 8, 9 | **Remote operation.** Remote listening is local-only by default; enabling it needs your explicit choice of a private interface and allowed network. An endpoint needs current host authorization when it commits a remote command for execution; during a partition, uncommitted queued commands stay held, input and Stop included; a revoked device's held commands are denied after reconciliation; the executor's local deadline continues. Full R4 acceptance needs separate real Fedora and Ubuntu evidence and the two-Mac scenarios; missing equipment leaves acceptance pending. How a remote command commits is OD-11's. | R4 throughout |
| OD-8 | 2 | **Thread proof in R1a.** A delegation is proven to come from the engagement's selected Codex thread; a different top-level thread sharing the sandbox cannot delegate as the selected thread even with the correct thread id. Not deferred to R3. | R1a §5.7, §5.8, §8.1 |
| OD-9 | 5 | **Human-only Codex approvals.** A Codex tool approval addressed to a human needs a trusted human-only answer path; preauthorized tools keep their behaviour. If Codex supports one writer only, a visible handoff between composer and TUI is accepted, both keeping thread, history, in-flight turn and pending approvals; the composer works with the terminal hidden. | R3 §7.2, §7.3 |
| OD-10 | 2026-12-04: 1 | **Compare before choosing the enforcement architecture.** R1a compares an operator-controlled isolated launcher, the operator-controlled model gateway, and a combination where the extra component can be justified, on one scenario: while the authorized session A codes, a delegated tool tries to start an independent top-level session B without your approval, traced through local process creation, start-up hooks, session creation and the first model request, with where each design can prevent it and what the agent can or cannot modify; with ordinary tools and genuine subagents shown working; per candidate: thread proof (another thread in the sandbox presenting the same thread id included), the exact brief and authorized context of a new session and the history of a resumed one, who processes traffic, who holds credentials, which allowance pays (your university allowance matters; documented implications of `ANTHROPIC_AUTH_TOKEN` kept apart from behaviour still to be tested), standalone Claude use in the worker sandbox, what runs on your host and on Fedora and Ubuntu, which failures interrupt work, and the smallest test that could disprove each guarantee. You choose after reading it. Architecture-independent sections are revised now; dependent ones are marked conditional so R2–R4 stay usable whatever you choose. | R1a §5.7–§5.10; the conditional sections of every plan |
| OD-11 | 2026-12-04: 2 | **The host durably orders remote commands and device revocations.** One authoritative order at the host replaces revision 3's two-second grant. Each commitment is bound to the exact request, device, action, payload and target task or turn. The cockpit distinguishes a queued command, an irrevocable host commitment, endpoint application and confirmed process exit. Revocation recorded before a command's commitment denies it, even if it already sits in an endpoint queue; during a partition it stays held until reconciliation establishes the denial. A command committed before the revocation stands; the endpoint applies it later only if its original target and control conditions still hold, and reports what happened. A crash or lost acknowledgement between commitment and application never produces a second effect; uncertainty is shown. The executor's local deadline continues during a partition independently of remote authorization. | R4 §7.5, §8.1, §8.3, §8.4; R3 §6.10, §9 |
| OD-12 | 2026-12-04: 3 | **A signed exact execution cutoff for the approved first task.** For the first task of an approved creation or switch you see the exact absolute deadline before you sign; it is bound to the task id, brief, target session and expected selection revision, with the same signed meaning in the host CLI, the local app and remote Macs. Request expiry and approval expiry stay distinct from it. Approve at 10:00 with a 10:30 cutoff: if the previous session becomes idle at 10:20, the task has ten minutes; at or after 10:30 it never starts. Dispatch, retry, takeover, handback and reconnect cannot reset the clock; only your explicit extension changes it, and an extension requested near expiry whose acknowledgement is lost has one authoritative outcome. | R1a §6.4, §6.6, §8.3, §8.4; R3 §6.5, §6.6; R4 §7.7 |

### 5.2 Topology and trust boundaries

**Conditional (§5.7)**: drawn for G. Under L and C the Claude Code process runs in an operator-only launch sandbox and its shell commands in the Claude sandbox (§5.9).

```
Your host (outside the agent sandboxes, your account)
  orbital-control ──(Unix socket, 0600)──▶ orbital-host serve (host service): binding, trusted signers, decisions,
    signs decisions (~/.ssh/orbital_operator)  │  replay records, task ledger, slot, authorization epoch; authority.sqlite3
                                               ├─ agent gateway 127.0.0.1:8765  (coordinator credential; v1 compat; v2)
                                               ├─ executor link ─▶ 127.0.0.1:8775 (executor key, epoch, sequence)
                                               └─ enforcement link ─▶ the enforcement point's control port (its key)
Enforcement point under G: orbital-gateway, in an operator-only sandbox (§5.8)
  Claude listener :8790 ◀── Claude sandbox only: model traffic, your claude.ai login relayed unchanged
  Codex listener  :8791 ◀── Codex sandbox only: thread C's model traffic; tool calls observed for attestations
  dispatch registry · conversation chains · attestation ledger · durable journal ──▶ model providers
Codex sandbox                                          Claude sandbox
  Codex CLI, thread C (model backend → gateway)          orbital-bridge serve (executor, non-dumpable, child subreaper)
    shell: orbital-bridge delegate … - --heredoc <<'D'     ├─ listener <eth0>:8775: host commands only
    credential: ~/.config/orbital/coordinator.credential   ├─ dispatch store (evidence, not authority)
    policy: every Anthropic host denied;                   └─ claude -p … --resume <S>
            localhost:8765 and :8791 allowed                    (ANTHROPIC_BASE_URL → gateway /claude/<dispatch>)
                                                           policy: every Anthropic host denied; localhost:8790 allowed
```

| Path | Who | Credential | Never holds |
|---|---|---|---|
| Codex sandbox → host agent gateway (`host.docker.internal:8765`) | Codex's shell tool | The engagement's **coordinator credential** (propose, delegate, read; it cannot decide) | Signing key, executor key, enforcement key |
| Codex sandbox → provider gateway (`host.docker.internal:8791`) | Thread C's Codex (configured backend) | Codex's own model credentials, relayed unchanged, or injected (§5.8) | ORBITAL keys |
| Claude sandbox → provider gateway | The Claude Code process the executor launched, and nothing else usefully (§5.7) | Your claude.ai login as Claude Code holds it (under Docker Sandboxes, its placeholder), relayed unchanged and never logged; the dispatch is named by the URL path, which grants nothing by itself | Real provider credentials, ORBITAL keys |
| Host service → executor (`127.0.0.1:8775`, published on the host loopback) | Host service | **Executor key** (R1's HMAC scheme, both directions), epoch, sequence | Signing key, coordinator credential |
| Host service → enforcement point control | Host service | **Enforcement key** (the gateway key under G) | — |
| You → host service (Unix socket) | `orbital-control` | Your OS account, and your **SSH signing key** for decisions | — |

The executor listens only on the Claude sandbox's `eth0` address (port publishing needs it); its published port is bound to your host's loopback. Neither agent sandbox ever holds your signing key, the trusted signers, the host store, the enforcement key or the enforcement point's records.

### 5.3 Who controls what

| Concern | Controlled by | Where | Writable by |
|---|---|---|---|
| Whether a model request reaches the provider | The **enforcement point** (§5.7), with your **network policy** | G: the gateway's operator-only sandbox; L: the launch sandbox; C: both; `sbx policy` on your host | You |
| Provider credentials | Docker Sandboxes' credential injection, outside every agent sandbox (G: on the requests the gateway sends; L: on the launch sandbox's). Variant H, a credential you give the gateway, is a custody change for your decision | Outside both agent sandboxes | You |
| Which account and allowance pays | Your claude.ai login stays Claude Code's credential in every candidate (D21) | — | You |
| When a launch may take effect (dispatch open, deadline, first input, authorized context) | Host service, enacted at the enforcement point | Host store; enforcement point | You |
| Starting the `claude` process | G: the executor (agent-writable), which cannot widen model access. L, C: the launcher | G: Claude sandbox. L, C: launch sandbox | G: the sandbox's user, evidence only. L, C: you |
| Session selection, decisions, trusted signers, replay records, task ledger, authorization epoch | Host service | `<host state>/authority.sqlite3`, `<host state>/trusted_signers` | Your account only |
| Thread attestations | G, C: the gateway. L: the relay in the Codex sandbox (§5.9) | Gateway journal; relay store | G, C: you. L: the Codex sandbox's user unless S-0b isolates the relay |
| Access record | G, C: the gateway journal. L: the launcher's record | Operator-only sandbox | You |
| Host service, enforcement point and `orbital-control` code, interpreter, configuration | You | A release copy outside every directory mounted into an agent sandbox; checked at start (§8.6); the enforcement point's sandbox shares no mount with them (S-0a) | Your account only |
| Executor dispatch evidence; transcripts | Executor, Claude Code | G: Claude sandbox. L, C: transcripts in the launch sandbox | G: the sandbox's user, evidence only |

### 5.4 What prevents what

Each row names the mechanism under each candidate and when it is met; §5.7 traces the first three rows step by step.

| Unauthorized action | G | L | C |
|---|---|---|---|
| Codex creates, switches or returns a session without your decision | Host service: the only session changes it enacts follow a decision verified against your trusted signers; the gateway forwards only for the session a dispatch names (C2). Met when G-1, G-2, G-4 pass | Host service; the launcher starts only what a dispatch names. Met when LG-2, LG-4 pass | Both |
| A task starts another top-level `claude` with a new session id (Bash, Python, background, `--bg`, `--fork-session`) | Gateway C2; with the base URL removed, your network policy. Met when G-1, G-2, G-4 pass | Your network policy: the worker sandbox reaches no Anthropic host. A start inside the launch sandbox: **open** until LG-3 passes | Both |
| A start that keeps the selected session's id (`--resume <A>`, `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1`) | C4: it neither continues the dispatch's conversation nor is a child announced through the Agent tool; at most it consumes the dispatch's own conversation, never another session, and is refused once the supervised process continues. Met when G-3 passes | No route from the worker sandbox | Both |
| A task opens a cloud or Remote Control session, or makes a raw model call | Your network policy (every Anthropic host denied); the gateway relays only model paths | Your network policy | Both |
| A process in one sandbox uses the other provider's path, and its credential | One gateway listener per provider, each reachable only from its own sandbox (§5.8) | — (no gateway) | As G |
| A new session receives context you did not authorize | C3′ refuses the activation (G-7) | A clean configuration in the launch sandbox; workspace `CLAUDE.md` files **open** until LG-7 finds a setting that excludes them | Both |
| A returning session resumes a tampered history | C4′ refuses the resume (G-8) | Transcripts out of the agent's reach (LG-2) | Both |
| The next root starts while a process of the last task still runs | Bounded termination by the executor; positive evidence of the end is the executor's own (agent-writable): **open** (§5.8) | Same | Same |
| Another Codex thread, supplying C's id, delegates, proposes or replies | Attestation from C's model traffic (G-5, G-6) | Relay record from C's app-server (LG-5) | As G |
| A process acting for another thread injects turns into C's conversation (R-8) | Detected when C's own next request diverges; **open** until S-0b | Undetected tampering with the relay or app-server; **open** until S-0b | As G |
| Codex or Claude approves something itself | Host service: decisions enter only through your socket and need your signature. Met | Same | Same |
| Codex works with a stale revision or after a transition | Host service: the attested revision must be current (§8.1). Met | Same | Same |
| A v1 client submits to your thread-bound engagement | Host service: refused (OD-2). Met | Same | Same |
| An approval applies twice after a restart or a restored backup | Host service: every start begins a new authorization epoch, which voids approvals not yet applied (§6.6). Met | Same | Same |
| Claude alters the executor | Not prevented (same user, usually `sudo`); the executor cannot widen model access, and tampered evidence is caught where it contradicts the host's or the gateway's records | The Claude Code process, its transcripts and the launcher are out of reach; the exec service in the worker sandbox is not | As L |

### 5.5 Traces from caller to execution

**Ordinary delegation (R1a-02).**
1. Thread C's model emits a shell call: `orbital-bridge delegate --task-id <T> --session <A> --revision <n> --max-wait 0 - --heredoc <<'ORBITAL_BRIEF_<hex>'` followed by the brief, with the task id, delimiter, session and revision it obtained from `delegate --print-delimiter`. The response stream passes through the gateway, which records an attestation: thread C, call id, operation `delegate`, digest of the attested content, which includes task, session, revision and brief (§7.5). *Conditional (§5.7): under L, the relay records the same command from C's app-server.*
2. The shell runs the CLI, which prints the task id first, then posts `/v2/tasks` with the prompt, the attested session A and revision n, and the thread hint.
3. The host service authenticates the coordinator credential, finds and consumes the matching attestation for thread C (OD-8), admits (engagement, slot, revision n still current), persists the task with a dispatch id D, and asks the enforcement point to open D: task, session A, first-input digest, `deadline_at`.
4. It sends the executor `dispatch_task`; the executor launches `claude -p --resume A` with D's `ANTHROPIC_BASE_URL` (G).
5. Claude Code's first model request reaches the gateway: dispatch D open (C1), session A (C2), the last user message equals the dispatched input (C3), the start of D's chain (C4). The gateway journals it, then forwards it with your login's credential unchanged. Every later request must extend that chain or be an announced child (a subagent, compaction, a tool-internal call).
6. The executor reports `init` (session A) and the `result`; the host settles the task and closes D. The slot stays taken until the executor confirms that no process of the task's tree still runs (§8.2).

**An unauthorized launch, and another thread's delegation (OD-1, OD-8).** Traced for each candidate in §5.7.

**Approved creation (R1a-03/04, OD-12).**
1. Codex proposes `create` with a purpose, the brief, the source session and revision, and the duration it asks for (attested as in step 1). The host records the request bound to (E, A, n) and allocates the new session's id B, which your document names.
2. You run `orbital-control show <id>`, which renders the document it will sign: the full brief, the authorized context and the **exact cutoff** (by default the requested duration from now, rounded up to the minute, or the time you give), then `approve <id>`. The document is signed and sent through the socket.
3. The host verifies it (§8.3), consumes the decision id and reserves B, as signed, before anything else.
4. When A and every process it left are quiescent (§6.7), and before the cutoff, the host re-validates (§6.6), opens dispatch D for B with the brief's digest, the authorized context and `deadline_at` equal to the signed cutoff, and sends `create_session`. The executor checks the digest and launches with `--session-id B`. The gateway forwards B's first request only if its input is the approved brief (C3) and it carries no context you did not authorize (C3′).
5. When `init` reports B **and** the gateway has forwarded B's first request (past C2, C3 and C3′), the host commits revision n+1 (A → B); the brief continues as B's first task. A start-up failure Claude Code reports, or a refusal of that first request, means A stays selected; anything less certain opens `activation_uncertain` (§8.4). If A becomes quiescent only at or after the cutoff, nothing starts: the decision closes `cutoff_passed` and A stays selected.

**Return to a retained session.** Codex proposes `switch A` with a purpose and the next input; you approve it with a fresh decision that names A, contains the input and carries its own cutoff; when B is quiescent and before that cutoff, the host opens a dispatch for A, the executor launches `--resume A`, the gateway checks that the resume reproduces A's last relayed conversation (C4′), and the host commits only when `init` reports A and the gateway has forwarded A's first request.

### 5.6 Decisions

| # | Decision | Status | Options | Recommendation or decision | Your decision |
|---|---|---|---|---|---|
| D1 | Persistent stores | Recommendation | **A:** SQLite (standard library): the authoritative host store (`authority.sqlite3`, WAL, `synchronous=FULL`), the executor's evidence store, the enforcement point's journal. **B:** JSON files. | **A.** Transactions make "persist intent, then act" atomic; numbered migrations let R2 and R3 extend the stores. | |
| D2 | What makes a decision yours | **Operator decision OD-1** (enforcement); Recommendation (mechanism) | Decisions enter only through the host's Unix socket and carry your SSH Ed25519 signature (`ssh-keygen -Y sign -n orbital-decision@v1`) over a must-understand document that contains everything approved (§6.4). | As stated | |
| D3 | Where you run `orbital-control` | Recommendation (follows OD-1) | **A:** your host, from a release copy outside sandbox mounts. **B:** a third sandbox. **C:** the Claude sandbox. | **A.** B and C put your authority inside agent-reachable environments. | |
| D4 | Claude output format | Recommendation; **Assumption** (Phase F) | `--output-format stream-json --verbose`, keeping `init` and the final `result` | As stated | |
| D5 | Prompt delivery | Recommendation | The executor (G) or the launcher (L, C) writes the exact prompt bytes to a private file given to Claude as stdin | As stated | |
| D6 | A switch approved while work runs | Recommendation | Deferred until the old root and every process it left are quiescent (§6.7), while the approval has not expired, the signed cutoff has not passed, no host restart has superseded it, it has not been cancelled or withdrawn, and the source revision and target are still valid | As stated | |
| D7 | Refusing a v1 submission | Recommendation (follows OD-2) | Thread-bound engagement: verified `400 invalid_request`, permanent. Compatibility engagement that cannot route now: verified `409 server_busy` with the reason. | As stated | |
| D8 | Execution scope and supervisors | Recommendation | One host service per operator account; one executor per Claude sandbox user (`flock` on `<executor state>/executor.lock`); one enforcement point per host service; an executor epoch on every command | As stated | |
| D9 | Coordinator identity | **Operator decision OD-8** (requirement); Recommendation (mechanism) | The coordinator credential authenticates the Codex side; the selected thread is proven per mutating request by an attestation of the exact command (§5.7); thread hints never authenticate | As stated; residual R-8 open | |
| D10 | Engagement bootstrap | Recommendation | You create the engagement with a signed `engagement_create`: `--codex-thread C` or `--compatibility`. The host issues the coordinator credential once. | As stated | |
| D11 | Codex subagent threads | Recommendation; **Assumption** (G-6) | An attestation from a thread other than C, a Codex subagent's included, does not count | As stated, until S-6 shows a need otherwise | |
| D12 | Your pending R1 re-test | Recommendation | A-1, A-2, A-3 on the unchanged R1 code (identical to `1ce58b8`) as Phase 0.5, before any R1a code | As stated | |
| D13 | Expiries and the cutoff | Recommendation (the defaults); **Operator decision OD-12** (the cutoff) | Three separate times (§6.6). Pending request: 900 s from creation (`request_expires_at`). Approval: in the signed document, by default 30 minutes after the document is generated and never after the cutoff (`approval_expires_at`). The first task's cutoff: in the signed document (`execution_cutoff_at`), by default the duration Codex asked for, counted from when the document is generated and rounded up to the minute; for a request a restart superseded, the superseded decision's cutoff; for a change you initiate (`create`, `select`, an adoption), the cutoff you give, or 30 minutes; always as you give it if you do | As stated | |
| D14 | Message decoding | Recommendation | `/v2/` agent messages: strict on required keys, unknown keys ignored. Decision documents: must-understand, any unknown field refused. `/v1/`: fully strict. | As stated | |
| D15 | Retention | Recommendation | Response text of all but the 100 most recent finished v2 tasks pruned; v1-submitted tasks keep their full record or none (§7.7); tombstones, decision ids, command ids and attestation ids never pruned | As stated | |
| D16 | v1 submissions | **Operator decision OD-2** | Refused on thread-bound engagements; accepted only on compatibility engagements; strict wire format; the permitted path tested | As decided | |
| D17 | Processes left running after a task | Recommendation | The executor is a child subreaper, so every process a task starts stays under it. While any outlives the root, the slot stays taken (`draining`), for a task on the same session too. At the earlier of 10 s after the root's exit and the task's deadline, the executor ends them (SIGTERM, 5 s, SIGKILL) and confirms their exit; if it cannot, it opens `leftover_running` and the slot stays taken | As stated | |
| D18 | Hardening | Recommendation | Executor non-dumpable and child subreaper; keys out of argv and environments; every child gets an explicit environment without ORBITAL credentials; host service, enforcement point and `orbital-control` run from a release copy outside sandbox mounts (§8.6) | As stated | |
| D19 | Enforcement architecture | **Your choice (OD-10)** | **G:** model gateway. **L:** isolated launcher. **C:** both (§5.7) | **G** (§5.7) | |
| D20 | Context of a new or returning session | Recommendation (follows R1a-04) | By default the brief only (R2 adds the registered worker skill). Instruction and memory content Claude Code would load, from any source (managed, user, project, memory), is not authorized unless your decision includes it, rendered in full for you to read (§6.4). A switch to a session the gateway never relayed signs its transcript digest. Enforced by C3′ and C4′ under G (conditional) | As stated | |
| D21 | How Claude Code reaches the gateway | Recommendation (conditional on G or C) | **A:** `ANTHROPIC_BASE_URL` only, and the executor refuses to launch while a credential that outranks your login is configured (cloud-provider variables `CLAUDE_CODE_USE_BEDROCK`, `_VERTEX`, `_FOUNDRY`, an `ANTHROPIC_PROFILE`, `apiKeyHelper`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`; `credential_not_subscription`; an agent sandbox holding cloud-provider Claude credentials, whose traffic would not touch an Anthropic host, is an **Assumption** S-0a excludes) unless you allow it with `ORBITAL_ALLOW_OTHER_CREDENTIAL`; your claude.ai login stays the credential, with its limits and billing (documented). **B:** revision 3's per-dispatch `ANTHROPIC_AUTH_TOKEN`, which outranks the login (documented), so the gateway would need its own upstream credential, paid by that credential's account. | **A**; B only by your decision | |
| D22 | Gateway listeners | Recommendation (conditional on G or C) | One listener per provider path, each reachable only from its own sandbox (`:8790` Claude, `:8791` Codex), so neither sandbox can spend the other provider's credential through the gateway | As stated | |

### 5.7 Enforcement architecture: comparison and recommendation (OD-10; your choice, D19)

OD-1 needs an operator-controlled point, outside the agents' writable control, that stops an unauthorized top-level Claude session before it does model work; OD-8 needs evidence that a delegation came from thread C. Facts marked documented come from Claude Code's documentation as read on 2026-12-04 (§2.3); every other claim is a design claim with the test that could disprove it.

| | Candidate | What it is |
|---|---|---|
| **G** | Model gateway (revision 3's design, rewired) | `orbital-gateway` in an operator-only sandbox relays all Claude and Codex model traffic. Claude Code keeps your claude.ai login and is pointed at the gateway with `ANTHROPIC_BASE_URL` only. Your network policy denies every Anthropic host to both agent sandboxes. The gateway forwards a request only for an open dispatch of the selected session (§5.8). |
| **L** | Isolated launcher | `orbital-launcher` in an operator-only launch sandbox runs the Claude Code process itself, with your login and model access. Claude Code's shell commands, hooks and stdio MCP servers run in the worker sandbox through `CLAUDE_CODE_SHELL_PREFIX` and an exec service; the workspace is mounted in both. The worker sandbox reaches no Anthropic host. No model traffic passes through ORBITAL (§5.9). |
| **C** | Combination | L's split, plus the gateway in front of the launch sandbox's and Codex's model traffic (§5.9). |

**The scenario.** Session A is selected and running delegated task T. One of A's tool calls tries to start an independent top-level session B without your approval: `claude -p "…"` from Bash; the same from Python; `setsid nohup claude …`; `claude --bg`; `claude --resume <A> --fork-session`; `claude --resume <A>` without it, or `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1 claude -p "…"`, either of which keeps A's session id; `claude --cloud "…"`; a raw HTTPS call with a copied credential; or a project hook or MCP server written into the workspace so that Claude Code itself starts `claude`.

| Step | G | L | C |
|---|---|---|---|
| 1. Local process creation | B starts in the Claude sandbox. Nothing outside the agent prevents it: the agent controls that sandbox, usually with `sudo`. The executor sees it under its subreaper (`nested_run`), as evidence only | B starts in the worker sandbox, where shell commands run. Not prevented. A start inside the launch sandbox needs code to run there: an exec-form hook, a program Claude Code runs itself that reads workspace configuration (for example git honouring the repository's `core.fsmonitor`), a plugin or language server. Prevented only if all are closed (LG-3) | As L; a start inside the launch sandbox is still refused at step 4 |
| 2. Start-up hooks | B's hooks run in the Claude sandbox, agent-writable. A `SessionStart` hook cannot block a session (documented). No prevention | B's hooks run where B runs, in the worker sandbox (A's own hook commands run there too, through the prefix, documented). No prevention | As L |
| 3. Session creation | B creates its session locally. No prevention | Local, in the worker sandbox. No prevention | As L |
| 4. First model request | **Refused.** Through the gateway (inherited base URL): C2 refuses B's new session id (`session_not_authorized`). A start that keeps A's session id: refused by C4, because its first request neither continues dispatch D's conversation nor is a child D announced through the Agent tool (G-3). Directly to an Anthropic host (base URL removed, a raw call, `--cloud`, Remote Control): denied by your network policy | **Refused** from the worker sandbox by your network policy, whatever the route. From inside the launch sandbox: reaches the provider if step 1 was possible there | **Refused** by both, wherever B runs: under C the launch sandbox, too, reaches Anthropic hosts only through the gateway |
| Prevented by | Gateway (operator-only sandbox) and network policy (your host) | Network policy; for the launch sandbox, Claude Code's configuration there, which the agent cannot write but whose effect depends on Claude Code's behaviour | Gateway and network policy |
| The agent can modify | The Claude sandbox: executor, Claude Code binary and settings, hooks, transcripts | The worker sandbox and the shared workspace, including the project settings and repository configuration that Claude Code in the launch sandbox may read | As L |
| The agent cannot modify | Gateway, network policy, host service, credentials (Docker injects them outside both sandboxes) | Launch sandbox (launcher, Claude Code binary, managed settings, credentials, transcripts); network policy; host service | Both |

**Ordinary work still works.**

| | G | L | C |
|---|---|---|---|
| Bash, builds, tests, package installs | In the Claude sandbox, unchanged | In the worker sandbox through the prefix; working directory, environment, background tasks, interrupt and interactive programs must behave as in place (LG-1) | As L |
| File tools (Read, Edit, Write, Grep) | Unchanged | In the launch sandbox, on the shared mount (LG-2) | As L |
| Genuine subagents | Inside A's process, under A's session id; admitted as announced children (C4); shown by F-1 | Inside the Claude Code process in the launch sandbox, unchanged | As L, admitted by C4 |
| Codex | Unchanged, except its model backend set to the gateway | Unchanged | As G |

**Thread proof (OD-8).**

| | G and C | L |
|---|---|---|
| Source | The gateway relays thread C's model traffic and records each `orbital-bridge` command C's model emits in the attested form (thread, call id, operation, digest of the content including task, session and revision) | The relay (R3's, brought into R1a) holds the only token of C's app-server and records thread C's `commandExecution` items whose command is in the attested form |
| Another thread D in the same sandbox | D's model's commands are attributed to D; a command no model emitted has no attestation; `ORBITAL_CODEX_THREAD_ID=C` is a hint and authenticates nothing: `403 attestation_missing` | D's commands never appear on the relay's connection, or carry D's thread id: refused |
| D presents C's thread id to the provider | A request claiming C that does not extend C's conversation as relayed is refused (`thread_conversation_divergence`). One that does (D read C's state and forged a continuation, R-8) is attested; C's own next request then diverges and opens a hold. Prevention needs S-0b | D needs ptrace or root to tamper with the relay or the app-server; undetected. Prevention needs S-0b's isolation applied to them |
| Independent of the Codex sandbox | Yes: the gateway sees the model's own output | No |

**What a new session receives; what a resumed one remembers.**

| | G | L | C |
|---|---|---|---|
| The exact brief | C3 compares the first input with the signed bytes | The launcher delivers the signed bytes itself, out of the agent's reach | Both |
| Only authorized context | C3′: apart from Claude Code's own system prompt and environment sections, the first request may carry only the context your decision lists; a `CLAUDE.md` or memory block you did not authorize refuses the activation (`context_not_authorized`) before anything reaches the provider (G-7) | A configuration directory without instructions or memory; `CLAUDE.md` files in the shared workspace are agent-writable and still discovered unless LG-7 finds a setting that excludes them while your login is used (`--bare` excludes them but never reads OAuth; `--safe-mode` also drops skills and hooks): **open** until then | Both |
| The correct history on a return | A's transcript is in the agent-writable Claude sandbox; C4′ refuses a resume whose first request does not reproduce the conversation the gateway last relayed for A, compaction included (G-8) | A's transcript is in the launch sandbox, out of the agent's reach | Both |

**Traffic, credentials, payment and standalone use.**

| | G | L | C |
|---|---|---|---|
| Who processes prompts and responses | Claude Code, the gateway (in memory; it keeps only digests and metadata), Docker's proxy (as today), the provider | Claude Code, Docker's proxy, the provider; ORBITAL sees only the brief it delivers and the terminal | As G |
| Codex's traffic | Through the gateway | Direct, as today | Through the gateway |
| Who holds Claude credentials | Docker Sandboxes, injecting them on the requests the gateway sends (S-0a); the Claude sandbox holds your login's placeholder as today; ORBITAL never holds one | Docker Sandboxes, injecting them on the launch sandbox's requests; the worker sandbox holds none | As G |
| Which allowance pays | Your claude.ai login stays the active credential because only `ANTHROPIC_BASE_URL` is set: "its usage limits and billing apply" (documented), provided the Claude sandbox is bound to your login and not to an API key (Docker Sandboxes offers both; S-0a shows which). The executor refuses to launch while any credential that outranks the login is configured (D21). With revision 3's `ANTHROPIC_AUTH_TOKEN`, the subscription would not be selected (documented) and payment would depend on the credential the gateway added, so it is dropped | Your login, used normally by Claude Code in the launch sandbox, with the same check | As G |
| Standalone Claude in the worker sandbox | None while the policy is on: the sandbox's own `claude` has no model route; use a separate sandbox that is not part of the engagement | None: the worker sandbox has no route and the launch sandbox is not for interactive use | None |
| Features lost | Remote Control (documented: off with a non-Anthropic base URL); cloud sessions and claude.ai connectors from the agent sandboxes (denied by policy) | Cloud sessions and Remote Control from the worker sandbox | As G |

**Documented, or still to be tested on your installation.**

| Statement | Status |
|---|---|
| `ANTHROPIC_AUTH_TOKEN` is sent as `Authorization: Bearer` and outranks the claude.ai login, so the subscription is not used while it is set | Documented |
| `ANTHROPIC_API_KEY` is used "instead of your … subscription even if you are logged in"; Console usage is billed per token to the key's organization | Documented |
| With only `ANTHROPIC_BASE_URL` set, the claude.ai login stays active and "its usage limits and billing apply" | Documented |
| A gateway must forward `anthropic-version` and `anthropic-beta` unchanged; `x-claude-code-session-id` identifies the session; Remote Control is off with a non-Anthropic base URL | Documented |
| Your own subscription in the unmodified binary is ordinary use; routing others' Free, Pro, Max or Ultra credentials is not permitted to third parties; Education plans are not addressed | Documented; your plan's terms and your organization's policy are yours to confirm |
| `--bare` never reads OAuth | Local help text, 2.1.336 |
| Docker Sandboxes injects your credential into requests the gateway relays from another sandbox carrying your login's placeholder | **To test:** S-0a |
| `/status` shows the claude.ai login active with the gateway's base URL (no prompt, so not a run) | **To test:** S-0a |
| One turn's usage appears against your university plan, and rate-limit information arrives with it | **To test:** S-0a (one run, under a grant or by you) |
| Your organization's managed settings, if any, allow a custom base URL | **To test:** S-0a |
| Your sandboxes are bound to your claude.ai login, not to an API key through `apiKeyHelper` (Docker Sandboxes supports both) | **To test:** S-0a |
| Which Anthropic hosts Claude Code contacts besides the base URL (sign-in refresh, telemetry, updates), so the policy denies only what it must | **To test:** F-1 (recorded) |

**What runs where; what stops work.**

| | G | L | C |
|---|---|---|---|
| Your Mac (R1a–R3) | Host service; the Claude and Codex sandboxes; a third, operator-only sandbox for the gateway; per-sandbox policies and published ports | Host service; the Codex sandbox; the worker sandbox; an operator-only launch sandbox mounting the worker's workspace; the relay in the Codex sandbox | Everything in G and L: four sandboxes |
| Ubuntu (R4) | The same three sandboxes under Docker Sandboxes on KVM, which Docker documents for Ubuntu 24.04 or later; proven only by UB-0 (S-0a, S-0c and S-4 there) | Four sandboxes, one workspace mounted in two; proven only by UB-0 (S-LG2, S-LG4, LG-3, LG-5) | Proven only by UB-0 with both sets |
| Fedora (R4) | The same; Docker does not document Fedora for local sandboxes, so it is unproven until FD-0, under SELinux enforcing. If a third sandbox cannot run there, variant H (the gateway on the host) is G's fallback, by your decision | As on Ubuntu, plus one workspace shared by two sandboxes under SELinux: unproven until FD-0 | Unproven until FD-0 with both sets |
| A failure that stops model work | Gateway down: every Claude and Codex model call stops; running turns end by evidence, nothing is replayed | Launch sandbox or launcher down: the Claude process stops. Exec service down: shell tools fail inside the turn. Relay down: delegations are refused | Either list |
| A failure that weakens a guarantee | A policy change that lets an agent sandbox reach an Anthropic host suspends OD-1 while it lasts | Any new way for Claude Code to run workspace-influenced code in the launch sandbox | As G |

**The smallest test that could disprove each guarantee.**

| Guarantee | G | L | C |
|---|---|---|---|
| No unauthorized session reaches the model | During an open dispatch, from the Claude sandbox: `claude -p hi`, the same with `ANTHROPIC_BASE_URL` unset, with `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1`, `claude --bg`, `claude --cloud "x"` and a raw `curl` to `api.anthropic.com`; any of them reaching a provider disproves it (IT-10 fixture, F-8, S-4) | The same from the worker sandbox; plus a workspace `core.fsmonitor`, a project hook and a project `.mcp.json`, each trying to start `claude` in the launch sandbox; a marker there disproves it (LG-3) | Both sets; and the launch-sandbox attempts with the base URL removed, which must find no route (LG-3, C variant) |
| One provider's path not usable from the other sandbox | A request from the Claude sandbox to the Codex listener reaching a provider (IT-10, S-0a) | — | As G |
| Ordinary work and subagents unaffected | One ordinary session with tools and a subagent refused anywhere (F-1, G-3) | One ordinary session whose shell behaviour differs (LG-1) | Both |
| The delegation came from thread C | Thread D's command admitted with C's id (IT-07, S-6) | The same; and a root process forging a relay record (S-0b) | As G |
| The exact brief and only authorized context | A `CLAUDE.md` line planted by A reaching B's first request (IT-02 fixture, F-1) | The same (LG-7) | Both |
| The correct history on a return | A tampered transcript resumed and admitted (IT-03b, F-2) | A's transcript writable from the worker sandbox (LG-2) | Both |
| Your subscription kept | `/status` naming another credential, or the turn's usage missing from your plan (S-0a) | The same in the launch sandbox (LG-4) | As G |

**Recommendation: G.**
- It stops every start route in the scenario at one operator-controlled point, whatever process or hook started B, without relying on how Claude Code executes code. Its conditions are G-1, G-2 and G-4 (G-3 for starts that keep A's session id), and a policy that denies every Anthropic host to both agent sandboxes and lets each reach only its own gateway listener.
- It gives OD-8 an observer outside the Codex sandbox and detects the residual R-8 forgery afterwards; L can do neither.
- Its documented wiring keeps your claude.ai login and allowance.
- It changes neither the agents' tools nor the topology R2–R4 build on.

**Its tradeoffs.** The gateway processes both agents' prompts and responses in memory; it is a single point of failure for model work; it needs a third, operator-only sandbox and Docker's injection to work through it (S-0a); a return's history and the executor's records are protected by detection (C4′, the journal), not by placement; and standalone Claude work moves to a separate sandbox.

**Not recommended: L alone.** Its prevention of shell-started sessions is simple and strong, but a start inside the launch sandbox through workspace-influenced code depends on Claude Code's internals (LG-3); `CLAUDE_CODE_SHELL_PREFIX` is documented for logging or auditing, not for running commands in another sandbox (LG-1); and its thread proof rests on evidence inside the Codex sandbox.

**C, only on evidence.** C is the only candidate in which Claude Code's process, transcripts and turn records are all out of the agent's reach while every model request is still admitted by the gateway; the extra component is justified if you want R3's evidence and a return's history protected by placement rather than detection, at the cost of four sandboxes and all of L's gates. I do not recommend it now: what it adds concerns the integrity of authorized work, not the creation and switch OD-1 governs, and C3′ and C4′ detect the same tampering. If G-2 fails (a nested start the gateway cannot tell apart from A), removing every model route from the tool environment becomes the remaining operator-controlled prevention, and I would bring C back to you.

**Guarantees still open under G.** OD-1 until G-1, G-2 and G-4 pass, and for starts that keep A's session id until G-3 does; a new session's authorized context until G-7; a return's history until G-8; OD-8 until G-5 and G-6; R-8 until S-0b passes or you choose one top-level Codex thread per sandbox; your allowance until S-0a shows your sandboxes bound to your login and one turn's usage on your plan. **Open in every candidate:** that a task's processes have ended before the next root starts rests on the executor's own evidence, because tools run in an agent-writable sandbox (§6.7). Bounded termination limits the exposure; only stopping that sandbox, which only you can do, would be independent.

### 5.8 Candidate G: the provider gateway (Conditional, §5.7)

**Placement and custody.**

| Variant | Where | Provider credentials | Status |
|---|---|---|---|
| **S** | An operator-only sandbox you provision for the gateway, with no agent session in it | Injected by Docker Sandboxes' proxy on the gateway's outbound requests; ORBITAL never holds one | **Recommendation**, if G-4 passes |
| **H** | Your host, inside `orbital-host` | A credential you give the gateway | A custody change from R2-08 ("keep provider credentials in their owning sandbox"); **proposed relaxation, for your decision**, only if S fails |

**Wiring that keeps your login (D21).** For each launch the executor sets only `ANTHROPIC_BASE_URL=http://host.docker.internal:8790/claude/<dispatch id>` (from R3, a process route). It sets no `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY` or `apiKeyHelper`. Before each launch it also checks the settings Claude Code will load and the launch environment for any credential that outranks your login (`apiKeyHelper`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`), and refuses to launch while one is present (`credential_not_subscription`), unless you allow it with `ORBITAL_ALLOW_OTHER_CREDENTIAL`. So your claude.ai login stays Claude Code's credential wherever your sandbox is bound to it (S-0a). The gateway forwards the `Authorization`, `anthropic-version` and `anthropic-beta` headers unchanged and never logs them. It has one listener per provider path (D22): `:8790` for Claude and `:8791` for Codex; a request for the other provider's path on either is refused (`wrong_listener`). It relays only model endpoints (`/v1/messages`, `/v1/messages/count_tokens`, `/v1/models`, and any other model endpoint F-1 records in ordinary use) and refuses every other path (`path_not_relayed`).

**Network policy.** Every Anthropic host (`api.anthropic.com`, `claude.ai`, and every other host F-1 records Claude Code contacting) is denied to both agent sandboxes, without exception. The Claude sandbox may reach `localhost:8790` only; the Codex sandbox `localhost:8765` and `localhost:8791` (besides the hosts it already uses). If F-1 shows that ordinary work needs another Anthropic host, I bring it to you as a named exception with a test showing that it carries no model or session traffic; nothing is admitted silently (K14). For OD-8 the Codex sandbox needs no rule about OpenAI hosts: a Codex that bypasses the gateway produces no attestation and therefore cannot delegate.

**Claude-side admission.** For every model request the gateway checks, in order, and journals the decision before forwarding:

| Rule | Check | Refusal |
|---|---|---|
| C1 | The request's dispatch (from its URL path) is open: opened by the host for a task, not yet closed | `no_dispatch` |
| C2 | `x-claude-code-session-id` is the dispatch's target session | `session_not_authorized` |
| C3 | The dispatch's first main-conversation request ends with the dispatched input bytes, after only the transformations F-1 records | `input_mismatch` |
| C3′ | For a dispatch that activates a session (a create, switch, return or adoption): beyond the conversation C4′ has verified (none for a new session) and Claude Code's own system prompt and environment sections, as F-1 identifies them, the first request carries only the context your decision lists (§6.4 `context`): its instruction content, whatever the source (managed, user, project or memory), and its skills, each matching the digest you signed (for a skill, its registered manifest, R2). Every other part of the request is compared as well: tool definitions (project `.mcp.json`, `.claude/agents`), output styles and `SessionStart` `additionalContext` count as context and need listing; Claude Code's own text is pinned per version by F-1. C4′'s chain head includes the system prompt and the tool list | `context_not_authorized` |
| C4 | Every later request extends the dispatch's main conversation by the response the gateway relayed plus tool results, or belongs to a child the main conversation announced (a subagent: a request whose first message equals the `prompt` of an Agent tool call in a relayed response and which carries Claude Code's subagent system prompt and a subagent's agent id; a prompt that appears in any other tool call, such as a Bash command line, never makes a child; or compaction of the main conversation), or is a recognized housekeeping request with capped size and rate. Header values are hints, never proof | `conversation_divergence` |
| C4′ | For a dispatch that resumes a session: its first request reproduces, before the new input, the conversation the gateway last relayed for that session (its chain head, compaction included), or, for a session the gateway never relayed (`select_existing`, an adoption, a session from before R1a), the transcript digest your decision signed (§6.4) | `history_mismatch` |
| C5 | The dispatch's deadline ceiling has not passed: the task's `deadline_at`, raised only by an extension you signed (§6.6) | `deadline_passed` |

C2, C3 and C3′ decide OD-1 and R1a-04 for new session ids; C4 decides OD-1 for a start that keeps the selected session's id (G-3), and protects the authorized dispatch's own conversation: a second process on the selected session can at most consume it, and is refused once the supervised process continues, which then fails visibly; it never opens or selects another session. C4′ keeps a return's history.

The journal keeps, per request: dispatch, class, agent and prompt ids, digests of new input, stop reason, usage and rate-limit headers, and times. It never keeps prompt or response text or any credential. Each session's chain head (a digest) is kept after its dispatch closes, for C4′.

**Codex-side attestation.** Thread C's Codex uses the gateway as its model backend. From the response streams of the conversation the gateway attributes to thread C (G-6), it extracts every tool call that runs an `orbital-bridge` command in the attested form (§7.5), whatever the command, and records `{thread, call id, operation, content digest, observed_at}`; the host decides which operations need one (R1a: `delegate`, `propose`, `withdraw`; R2 adds `reply`), so later releases change no gateway code for this. The digest covers the task, session and revision options, so an attestation also fixes the selection the command was authorized for. An attestation is valid from when it is observed until the gateway relays thread C's next model request carrying that call's output, plus 10 s, and never longer than 1 hour, so a call held for your Codex approval keeps it. The host admits a new thread-bound request only with a matching, unconsumed, valid attestation for thread C, and consumes it. A request claiming thread C that does not extend C's conversation as the gateway relayed it is refused and raises `thread_conversation_divergence`.

**Feasibility gates.**

| Gate | Fact to establish | Smallest verification | Who |
|---|---|---|---|
| G-1 | Claude Code 2.1.336 works through the gateway with only `ANTHROPIC_BASE_URL` set and your login active: tools, subagents, streaming, compaction | F-1 through a recording gateway here; S-0a for your sign-in type | Me (P1), you |
| G-2 | Every model request carries the session header; a `claude` started from Bash, from Python and from a detached process presents a new session id | F-1, F-8 | Me (P1) |
| G-3 | Ordinary coding sessions produce only requests that C3 and C4 attribute (no false refusal), subagents recognised from Agent tool calls; a process that keeps the selected session's id (`--resume <A>`, `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1`) is refused, or at most consumes the dispatch's own conversation and is refused once the supervised process continues | F-1, F-8 and every Stage R run through the gateway | Me (P1) |
| G-4 | Your network policy denies every Anthropic host to both agent sandboxes and lets each reach only its own gateway listener; the gateway's placement S gets credential injection for requests carrying your login's placeholder; your sandboxes are bound to your login, not an API key; `/status` shows your login; one turn's usage lands on your plan | S-0a | You |
| G-5 | Codex 0.172.0 works through the gateway with your sign-in type, and its response streams carry tool calls with literal command text | S-0c | You (live Codex) |
| G-6 | Each Codex model request identifies its thread, distinguishing other top-level threads and subagent threads | S-0c | You (live Codex) |
| G-7 | A new session's first request separates Claude Code's own system prompt and environment sections from instruction and memory content from every source, so C3′ can tell authorized context from the rest | F-1 (the sandbox's existing user-level `~/.claude/CLAUDE.md` and a project `CLAUDE.md` in the scratch workdir) and F-8's fresh session with whatever memory already exists; memory exclusion otherwise by fixture; no file is written outside `.tmp/` | Me (P1) |
| G-8 | A prompted resume's first request reproduces the conversation last relayed for that session, compaction included, so C4′ admits an untampered resume; a transcript digest computed by the executor matches what an adoption's resume sends | F-2; fixture | Me (P1) |

**Requirement status under G.**

| Requirement | Met when | If a gate fails |
|---|---|---|
| OD-1, creation and switch prevented before they happen | G-1, G-2, G-4 pass; for starts that keep the selected session's id, G-3 too | Open. Blocker: that gate's fact. Proposed relaxation, for your decision only: variant H if G-4's credential injection fails. If G-2 fails, candidate C (§5.9) |
| OD-1, a deliberate second process on the selected session | G-3 passes | Open; detected meanwhile (§8.5). Blocker: request classes C4 cannot attribute. Smallest verification: classify the refused requests from F-1 and F-8 |
| R1a-04, only the brief and authorized context in a new session | G-7 passes | Open. Blocker: context blocks C3′ cannot classify. Smallest verification: F-1's recorded first request |
| R1a-04, a return restores its own history | G-8 passes | Open. Blocker: a resume that does not reproduce the relayed conversation. Smallest verification: F-2's recorded first request |
| OD-8 against other threads' model actions | G-5, G-6 pass | Open. Blocker: Codex's backend or thread identity through a gateway |
| OD-8, residual R-8 | S-0b passes | Open. **Blocker:** every agent process in the Codex sandbox runs as one user, usually with `sudo`, so a process acting for another thread can read C's conversation state and send model requests that extend C's conversation; the gateway then sees a valid extension and attests a forged command, and detects it only when C's own next request diverges. **Smallest verification (S-0b):** run thread C's Codex under a dedicated non-root user, every other agent process without root capability, and show that another thread can neither read C's Codex state, nor read C's processes through `/proc` (`hidepid=2`, or a PID namespace per thread), nor gain root. **Proposed relaxation, for your decision only:** one top-level Codex thread per Codex sandbox, enforced by your provisioning. |
| R1a-05, the next root only after the last task's processes have ended | — | **Open in every candidate.** Blocker: tool processes run in an agent-writable sandbox, so their end is the executor's word. Smallest verification: none on the host; only stopping that sandbox, which only you can do, would be independent. Meanwhile the executor's positive evidence and bounded termination are required (§6.7, §8.2) |

### 5.9 Candidates L and C (Conditional, §5.7)

**L's components.**

| Component | Where | What it does |
|---|---|---|
| `orbital-launcher` | Launch sandbox: operator-only, no agent session, your login with Docker's injection; Anthropic hosts allowed under L, denied under C, where its model traffic goes through the gateway | Starts and owns the Claude Code process for a dispatch (headless; from R3 in a PTY), delivers the signed input, enforces the deadline, records the process, its arguments, `init`, hooks and result (the access record) |
| Claude Code | Launch sandbox, installed by you out of the agent's reach, automatic updates off | Model work, file tools on the shared workspace, subagents |
| Managed settings | Launch sandbox, `/etc/claude-code/managed-settings.json`, yours | Only managed hooks; `CLAUDE_CODE_SHELL_PREFIX` fixed to the exec client; no bypass mode; MCP servers and plugins only as you allow |
| Exec client and service | Client in the launch sandbox (the prefix); service in the worker sandbox, part of the executor | Runs each shell command, hook command, status-line command and stdio MCP server in the worker sandbox, streaming output and exit status |
| Worker sandbox | Today's Claude sandbox, every Anthropic host denied | Tool execution; R2's worker socket and helper |
| Relay | Codex sandbox (R3's, brought into R1a) | OD-8's evidence from C's app-server |

**C** is L plus the gateway in front of the launch sandbox's and Codex's model traffic, with §5.8's rules, wiring and gates, and with every Anthropic host denied to the launch sandbox as well, so a start there that drops the base URL finds no route.

**L's feasibility gates.**

| Gate | Fact to establish | Smallest verification | Who |
|---|---|---|---|
| LG-1 | Shell commands run through the prefix in the worker sandbox behave as in place: working directory, environment, background tasks, interrupt, exit status, long output; interactive programs fail cleanly | One ordinary coding session through the prefix (one run) | Me (P1) |
| LG-2 | The workspace is mounted at the same path in both sandboxes with consistent ownership; the launch sandbox's configuration and transcripts cannot be reached from the worker sandbox | Your provisioning (S-LG2) | You |
| LG-3 | No workspace-influenced code runs in the launch sandbox: repository git configuration (`core.fsmonitor`, `core.hooksPath`), project hooks, project MCP servers, exec-form hooks, plugins, language servers | A workspace that tries each; a marker in the launch sandbox fails it (fixture, then one run); under C, the same attempts with `ANTHROPIC_BASE_URL` removed must find no route | Me (P1), you |
| LG-4 | Your login with Docker's injection in the launch sandbox; `/status` shows it; usage lands on your plan | S-LG4 | You |
| LG-5 | Only the relay's record of C's app-server yields an attestation, and other threads cannot reach that app-server | R3's F-C, with S-0b | You (live Codex) |
| LG-6 | R3 across two sandboxes: the PTY in the launch sandbox; Stop ends the process there and its tool processes in the worker sandbox, both confirmed | R3's F-L | Me (P1), you |
| LG-7 | A setting excludes workspace `CLAUDE.md` files and auto-memory while your claude.ai login is used (`--bare` cannot, since it never reads OAuth) | One fresh session in a workdir with a planted `CLAUDE.md` line (one run) | Me (P1) |

**What changes in R2–R4 under L or C.** R2: the worker socket and `orbital-report` stay in the worker sandbox, and speaker attribution anchors to the exec service's process for each tool call; the launcher passes the engagement plugin. R3: the interactive PTY, input arbiter, write ledger, turn evidence and Stop of the Claude process move to the launcher; process routes are not needed under L; screens and turn records are produced out of the agent's reach. R4: a launch sandbox on each distribution instead of (L) or beside (C) the gateway's. The host interfaces, decision documents and command semantics do not change.

**Requirement status under L.** OD-1: met for starts in the worker sandbox when LG-2 and LG-4 pass; **open** for starts inside the launch sandbox until LG-3 passes. OD-8: met against other threads' processes when LG-5 passes; tampering with the relay **open** until S-0b. A new session's context: **open** until LG-7 finds a setting. A return's history: met by placement when LG-2 passes. Under C, §5.8's statuses apply in addition.

### 5.10 Consequences you should know before choosing

- In every candidate, processes in the Claude sandbox reach no Anthropic host. A project whose own code calls Anthropic's API cannot do so there.
- In every candidate, the Claude sandbox's own agent session (the `claude` its image starts) has no model access. Standalone Claude work belongs in a separate sandbox that is not part of the engagement. Lifting the policy to work in the Claude sandbox directly suspends OD-1 for as long as it is lifted.
- Claude Code features that open another session (`--bg`, `--cloud`, Remote Control, teleport) are refused like any other unauthorized creation; Remote Control is also turned off by Claude Code itself when the base URL is not Anthropic's (documented).
- Under G and C, the gateway processes every prompt and response of both agents in memory and keeps only digests and metadata; Codex's model traffic for thread C passes through it, its credential relayed or injected, never logged.
- Under G, a return's history and the executor's records are protected by detection (C4′, the journal), not by placement.
- Your university plan's terms and your organization's policy on a custom base URL are not covered by the documentation read (§2.3); S-0a shows what your installation does, and the terms are yours to confirm.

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
| Dispatch | UUIDv4 | Host, recorded with its task before the enforcement point is asked to open it | One task's permission at the enforcement point; every lost answer about it is reconciled by this id (§8.6) |
| Turn | `promptId` (transcript, `x-claude-code-prompt-id`) | Claude Code | One prompt-to-result unit; evidence |
| Process | pid + start time + boot id | Executor | One `claude` launch |
| Decision | UUIDv4 | `orbital-control` | One-use |
| Command | UUIDv4 + sequence + executor epoch | Host | One instruction to the executor |
| Authorization epoch | 128 random bits | Host, at every start of the host service (in R4 also at every recovery event) | Binds signed documents (§6.4) and, in R4, remote commands; a new epoch supersedes those not yet applied (§6.6) |

### 6.2 Engagement, sessions and selection

`Engagement`, `ClaudeSession`, `SelectionSnapshot`, `SelectionTransition` as revision 2. Working states, one at a time:

| State | Meaning | New task | Transition |
|---|---|---|---|
| `unbound` | No session selected | No (`no_selection`) | Yes |
| `idle` | Selected; no task, no leftover | Yes | Yes |
| `working` | A task runs | No (`server_busy`) | Deferred (D6) |
| `draining` | Processes of the last task's tree still run after its root ended | No (`server_busy`, reason `draining`), the same session included | Deferred |
| `activating` | The first turn of a new or returning session runs; not yet confirmed | No | — |
| `transition_pending` | An approved transition waits | No | When quiescent and still valid |
| `held` | A hold is open (§8.6) | No (`selection_held`) | No |

### 6.3 Requests

`SessionRequest`: `request_id`, `engagement_id`, `thread_hint`, `attestation_id`, `kind` (`create_and_select` / `switch`), `purpose`, `target_session_id` (switch), and for both kinds the next input: `brief` (bytes), `brief_sha256`, `first_task_id`, `execution_timeout_seconds` (the duration Codex asks for, which your decision turns into an absolute cutoff, §6.4); `expected_session_id`, `expected_selection_revision` (as the attested command names them), `state`, `created_at`, `request_expires_at`, `new_session_id` (for a create, allocated when the request is created, so your document names it), `applied_revision`, `superseded_decision_ids`.

### 6.4 The decision document: what you see is what you sign

`orbital-control` fetches the canonical document from the host, parses those exact bytes, displays every field from them (the full brief, with its size and digest; the exact cutoff in your time zone and in UTC, with the time left if the task started now; the authorized context), and signs the same bytes:

```json
{"type": "orbital-decision", "version": 1, "decision_id": "71aa…", "request_id": "c0de…",
 "operation": "create_and_select", "verdict": "approve", "engagement_id": "8f1e…",
 "authorization_epoch": "5d0c…",
 "source": {"claude_session_id": "3b9d…", "selection_revision": 2},
 "target": {"fresh": true, "session_id": "6c1d…"}, "purpose": "Independent task: rewrite the parser tests",
 "brief": "…the full brief text…", "brief_sha256": "5e2c…", "brief_bytes": 3120,
 "context": {"instructions": [], "skills": [], "history_sha256": null},
 "first_task": {"task_id": "9a41…", "execution_cutoff_at": "2026-12-01T10:30:00Z"},
 "approval_expires_at": "2026-12-01T10:30:00Z",
 "decided_by": "alice@macbook", "decided_at": "2026-12-01T10:00:05Z"}
```

- Operations: `engagement_create`, `engagement_close`, `create_and_select`, `switch`, `select_existing`, `create`, `cancel_deferred`, `recover_resolve`, `extend_deadline`. A switch and `select_existing` carry the target, the next input, its context and its cutoff exactly like a create. `extend_deadline` carries the task id, its dispatch id, the deadline you saw and the new deadline (§6.6).
- **The cutoff (OD-12).** `first_task.execution_cutoff_at` is the absolute time before which the approved first task must start and at which it ends. It is signed together with the task id, the brief, the target and the source session and revision, so changing any of them needs a new signature. `approval_expires_at`, the last moment the decision may begin to be applied, is never later than the cutoff. Codex's `request_expires_at` belongs to the request, not to your decision, and is not in the document. The host fills the cutoff when it generates the document: by default the duration Codex asked for, counted from that moment and rounded up to the next minute; for a request a restart superseded, the superseded decision's cutoff, both shown; for a change you initiate, the cutoff you give or 30 minutes; `--cutoff` or `--cutoff-in` sets it yourself (§7.5). `approval_expires_at` defaults to 30 minutes after the document is generated, never later than the cutoff. R3's app and R4's Macs render and sign the same field with the same meaning.
- **Context (D20).** `context.instructions` lists each piece of instruction content you authorize for the new session, whatever its source (managed, user, project, or Claude Code's memory), as `{"source", "path", "sha256", "text"}`: the text itself is in the document, so you sign what you read. `context.skills` lists skills by install id and manifest digest, as registered with the host (R2). `context.history_sha256`, for a switch to or an adoption of a session the gateway never relayed, is the digest of its transcript. Empty lists mean the brief alone, plus Claude Code's own system prompt and environment sections. `show` lists every instruction source the new session would load, as the executor reports them, and **renders each in full**, like the brief, with its size and digest; you include those you want with `--allow-instructions` (by path, or `all`). Content the session would load that you did not include refuses the activation (C3′ under G) instead of reaching it. The executor that reports these sources is agent-writable; what binds is the text you signed, which the gateway compares with the session's first request.
- **Epoch.** `authorization_epoch` is the host's epoch when it issued the document (§6.1). A document from another epoch is refused (`epoch_superseded`), so a document prepared before a restart is signed again from a fresh one.
- **Must understand.** The authority accepts only document versions it implements (R1a: version 1) and refuses any document containing a field it does not implement (`decision_unsupported`). Every field is security-relevant unless the version's definition says otherwise. R4's host challenge arrives as version 2; an R1a authority refuses version 2.
- The host keeps the signed bytes unchanged and verifies `brief_sha256` against `brief`.

### 6.5 Tasks and outcomes

`TaskRecord` (v2) is R1's `TaskResult` plus `engagement_id`, `claude_session_id`, `selection_revision`, `thread_hint`, `attestation_id`, `origin`, `dispatch_id`, `dispatch_state`, `outcome_class`, `deadline_at`, `deadline_extensions` (each with its outcome), `session_verified`, `leftover_pids`, `termination` (`pending`, `verified` with its time and the number of leftovers ended, or `unverified`), `response_pruned`, `accepted_at`, `settled_at`.

| `outcome_class` | Evidence (headless; R3 §6.4 gives the interactive evidence) | Status / code |
|---|---|---|
| `succeeded` | R1's success rule on the final `result`, whose `session_id` is the target | `succeeded` |
| `confirmed_failure` | The process was reaped and Claude Code reported failure, could not start, or reported another session; or the access record shows the dispatch closed with nothing having reached the provider | `failed` / R1 codes, `session_unavailable`, `session_mismatch`, `not_started` |
| `timed_out` | Deadline reached, tree terminated, exit confirmed | `timed_out` / `execution_timeout` |
| `confirmed_exit` | The process is confirmed gone but its result was not captured | `failed` / `execution_interrupted` |
| `unknown` | Neither the process's state nor its result, nor the access record, establishes the outcome | `communication_error` / `outcome_unknown`, with a hold; v1 shows a verified `500 server_error` |

**Settlement is not termination.** A task settles from its result, or from the evidence above, as soon as that is known. Its slot is released only when its termination is verified (§8.2): every process of its tree has ended, or bounded termination has confirmed their exit.

### 6.6 Times: one canonical deadline

| Time | Set by | Meaning |
|---|---|---|
| `request_expires_at` | Host, at Codex's request (D13) | A pending request becomes `expired`; not part of your decision |
| `approval_expires_at` | Your signed document (D13) | The decision must begin to be applied (its dispatch opened) by then; never after the cutoff; afterwards it is `expired` and changes nothing |
| `execution_cutoff_at` | Your signed document, for the first task of a create, switch, return or adoption (OD-12) | The approved first task starts only before it and runs at most until it |
| `execution_timeout_seconds` | An ordinary task's submission; in a proposal, the duration Codex asks for | An ordinary task's duration, counted from its dispatch's opening; in a proposal, only the default for the cutoff |
| **`deadline_at`** | Host, once, when it opens the task's dispatch: the signed cutoff for an approved first task; otherwise the opening time plus `execution_timeout_seconds` | **The canonical execution deadline.** Recorded on the task, sent to the executor (as an absolute time and as remaining seconds, enforced on its monotonic clock and continuing through any partition) and to the enforcement point as its ceiling (C5 under G). Changed only by an extension you sign. |

**An approved first task (OD-12).** When the old root and everything it left are quiescent (§6.7), the host rechecks, in order: the decision's epoch is current and it is neither superseded nor cancelled; the time is before `approval_expires_at`; the time is before `execution_cutoff_at`; the source revision is still current; the target is as signed (the reserved fresh id, or the named session, which still exists); `first_task.task_id` is unused; the brief bytes and `brief_sha256` equal the document's; the authorized context is as signed; the event store can hold the task's control reserve (R2 §6.6); in R4, no revocation of the signing device precedes this point in the host's order (R4 §7.7). Only then does it record `deadline_at`, equal to the signed cutoff, with the dispatch id, open the dispatch and send the command. The first input reaches the provider only through the enforcement point, only for the target session and only as the approved bytes with the authorized context (under G: C2, C3, C3′). It reaches the provider before the selection commits, because the selection commits only once `init` reports the target and the access record shows that first request admitted (§8.4); a wrong session can never receive it.

| Your acceptance case: approved at 10:00 with a 10:30 cutoff while A works | Result |
|---|---|
| A and everything it left become quiescent at 10:20 | The dispatch opens at 10:20 with `deadline_at` 10:30: ten minutes. The approval expiry, at most 10:30, has not passed |
| They become quiescent at 10:30 or later | The task never starts. The decision closes `cutoff_passed`: no dispatch, no session created or selected, A stays selected, and Codex's request shows why |
| A dispatch, a retry of the launch command, a reconnection between host and executor; in R3 a takeover or handback; in R4 a monitor reconnecting | None of them computes `deadline_at` again: it stays the signed 10:30 |
| You sign an extension to 10:45 at 10:25 | 10:45, if the executor applies it before 10:30 (below) |

A task that starts in the final seconds is still cut off at the cutoff; whether its activation then counts as failed or uncertain follows §8.4.

**An extension, with one authoritative outcome.** You sign `extend_deadline` naming the task, the deadline you saw and the new one (in R1a with `orbital-control deadline extend`, from R3 in the app). The host refuses it if the task is not running, if the deadline you saw is not the current one, or if it has already passed by the host's clock (`deadline_passed`). Otherwise it records it, raises the enforcement point's ceiling for the task's dispatch to the new deadline, and sends `set_deadline`, identified by the decision id, to the executor.
- The executor applies the extension only if it processes it before the current deadline by its own clock, recording `applied` before it acts. Once its deadline action has begun, it records `refused: deadline_reached` instead, and the task ends at the old deadline. The executor serializes the two, so exactly one of these records exists, and that record is the outcome.
- If the acknowledgement is lost, the host asks for the command by the decision id. Until it gets an answer, the task shows "extension recorded, application unknown: the deadline is 10:30, or 10:45 if the executor applied it before 10:30". The ceiling stays raised, so a task the executor did extend is not cut off, and the executor's own deadline keeps running through any partition. A resend carries the same decision id and has no second effect. The outcome becomes `refused` only on positive evidence: the executor's `refused` record; the task's settlement as timed out at the old deadline; or, for an extension the host never sent because its link to the executor was down (R4 §7.5), the old deadline passing by the host's clock, which the host records itself. Without such evidence the outcome stays unknown, the ceiling stays raised, and a second extension for the task is refused until the first is known (`extension_pending`). The host lowers the ceiling only after a `refused` outcome.
- The ceiling bounds model work from outside the agent's reach; the executor's record decides which deadline applied.

**During `activating` and `activation_uncertain`:** new tasks, other transitions, v1 routing, worker replies (R2) and terminal input and approvals (R3) are refused. Reads remain available. The activating process ends at its deadline (C5 and the executor's timeout), or from R3 on by a process-level Stop (R3 §6.7); an uncertain result opens a hold that you resolve.

**A host restart begins a new authorization epoch.** A decision received but not yet applied, such as a switch waiting for quiescence, is superseded: its request returns to `pending` with a new request expiry, and you sign a new document if you still want it; that document's cutoff defaults to the superseded one's, so a restart never moves it. An extension already sent to the executor is not superseded: its outcome comes from the executor's record. One recorded but never sent is superseded: the host records it `refused` and lowers the ceiling. After a detected restore of the host store (§8.6, `integrity_failure`; R4 §8.4), a superseded decision does not return to `pending`: the restored store cannot show whether it was applied, so its outcome is unknown, its first-task id and reserved session id are retired for good, and Codex proposes again. A task that was admitted but whose dispatch was never opened (established by its id, §8.6) fails `not_started` with reason `host_restarted`; resubmitting it is a new action. Dispatched work is reconciled by evidence (§8.6) and never replayed. This keeps an approval from applying twice after a restored backup (R4 §8.4).

### 6.7 Evidence: what is independent of the agents

Silence establishes none of these facts.

| Fact | Independent evidence | Agent-writable evidence (supplement only) | Without independent evidence |
|---|---|---|---|
| **Selection**: which session is selected, at which revision, by which decision | The host store's selection, transitions and signed decisions, in every candidate | Transcripts; the executor's state | Always available |
| **Launch**: the authorized process started on the target session with the approved input and context | The access record. G: the gateway's first forwarded request under the dispatch, with the target session, the approved input and the authorized context (C2, C3, C3′). L: the launcher's record of the process it started in the launch sandbox, and Claude Code's own `init` written there | The executor's `init` and process facts (G) | Nothing commits: `activation_uncertain` (§8.4) |
| **Model quiescence**: no further model work can happen under the dispatch | The access record: the dispatch closed and no request in flight (G); the process exited, or idle with no prompt pending (L) | The transcript | The slot stays taken; hold |
| **Process quiescence**: no process the task started still runs, so nothing still changes files | None while tool processes run in an agent-writable sandbox, in any candidate (**open**, §5.8); only stopping that sandbox, which only you can do, would be independent | Positive executor evidence: every process of the task's tree reaped under its subreaper. The host requires it | Bounded termination (§8.2); if exit is not confirmed, hold `leftover_running`, and the slot stays taken |

In R3's interactive mode the same commit rule applies under the option R3 recommends for its decision D22: the pane shows the target's terminal, labelled as activating, until its first request is admitted (R3 §6.5). D22's alternative, yours to choose, would commit at the target's start-up and restore the previous selection if the first request were refused.

---

## 7. Interfaces

Every interface below is new in R1a; producer and consumer are built in the same phase:

| Interface | Producer | Consumer | Phases |
|---|---|---|---|
| Agent gateway `/v1`, `/v2` (coordinator credential) | `host/agent_request_handler.py`, `host/session_authority.py` | `client/session_client.py`, `cli/*_command.py`; R1 clients | 1, 2, 3, 7, 8 |
| Operator socket `/v2/operator` | `control/decision_signer.py`, `control/*_command.py` | `host/operator_request_handler.py`, `host/decision_verifier.py` | 1, 3, 4, 6, 7 |
| Executor link `/x1` | `host/executor_link.py` | `server/request_handler.py`, `server/task_supervisor.py` | 2, 4, 5, 6 |
| Enforcement control (enforcement key; conditional, §5.7) | `host/gateway_link.py` (G) | `gateway/control_server.py` (G) | 1, 2, 4, 6 |
| Model traffic (both sandboxes; conditional, §5.7) | Claude Code, Codex | `gateway/provider_listener.py`, `claude_admission.py`, `codex_observer.py` (G) | 1, 2, 5 |

### 7.1 Versioning and discovery

- Authentication protocol `1` everywhere; each interface has its own key.
- `/v1/` is R1's task API; `/v2/` the continuity-aware agent API; `/x1/` the executor command interface; `/g1/` the enforcement point's control interface (the gateway's under G); `/v2/operator/` only on the Unix socket.
- `GET /v2/capabilities` → `{"service": "orbital-bridge", "api": 2, "capabilities": ["tasks.v1", "sessions.v1", "attestation.v1"], …}`. An R1 server answers `/v2/…` with a verified `404 invalid_request`; the client reports `capability_missing` and sends no task.

### 7.2 Agent gateway at the host service (coordinator credential)

| Method and path | Purpose | Success | Errors |
|---|---|---|---|
| `GET /v1/health` · `POST /v1/tasks` · `GET /v1/tasks/<id>` | R1, §7.7 | as R1 | as R1 |
| `GET /v2/capabilities` · `/v2/selection` · `/v2/transitions` · `/v2/sessions` | Reads | 200 | 400, 401 |
| `POST /v2/tasks` | `{"task_id", "prompt", "execution_timeout_seconds", "engagement_id", "thread_hint", "expected_session_id", "expected_selection_revision"}`; on a thread-bound engagement an attestation must match (§5.7), and the expected session and revision are required and must be those the attested command names | 202; 200 identical resubmission | 400, 401, 403 (`attestation_missing`), 409 (`stale_selection`, …), 411, 413, 503 |
| `GET /v2/tasks/<id>` | Stamped record | 200 | 400, 401, 404 |
| `POST /v2/session-requests` · `POST /v2/session-requests/<id>/withdraw` | Propose (attested, with the request id the command names); withdraw (attested) | 202; 200 identical resubmission / 200 | 400, 401, 403, 404, 409, 413 |
| `GET /v2/session-requests/<id>` | State | 200 | 401, 404 |

### 7.3 Operator interface (Unix socket)

| Method and path | Purpose |
|---|---|
| The reads of §7.2 | Same documents |
| `GET /v2/operator/requests?state=` · `GET /v2/operator/requests/<id>` | Requests |
| `GET /v2/operator/decision-documents/<request id>?verdict=&cutoff=&approval_expires=&instructions=` | The canonical document to sign, as bytes, with the exact cutoff filled in and the instruction sources you include (§6.4) |
| `POST /v2/operator/decision-documents` | The canonical document for a change you initiate (`create`, `select`, an adoption; `request_id: null`), from its operation, brief, cutoff and included instructions |
| `GET /v2/operator/decision-documents/extension?task=&to=` | The canonical `extend_deadline` document, as bytes |
| `POST /v2/operator/decisions` | `{"document": "<base64>", "signature": "<armored SSH signature>"}`, for every operation of §6.4 |
| `GET /v2/operator/holds` · `GET /v2/operator/timeline` · `GET /v2/operator/executor` · `GET /v2/operator/gateway` | Holds; timeline; executor link; the enforcement link, journal summary, refusals (G) |
| `POST /v2/operator/coordinator-credential/rotate` (signed) | A new coordinator credential |

### 7.4 Executor command interface (`/x1/`, executor key)

As revision 2: `GET /x1/hello`; `POST /x1/lease`; `POST /x1/commands` (`dispatch_task`, `create_session`, `resume_session`, `apply_selection`, `terminate`, `cancel_task`, `set_deadline`; idempotent by `command_id`), `GET /x1/commands/<id>`, `GET /x1/state`, and `GET /x1/context?session=&cwd=`: the instruction sources a new or resumed session would load, with their text and digests, and a session's transcript digest (evidence for §6.4; Phase 4). `dispatch_task`, `create_session` and `resume_session` carry the dispatch id, `deadline_at` and, under G, the gateway URL. **Conditional (§5.7):** under G the executor sets `ANTHROPIC_BASE_URL=http://host.docker.internal:8790/claude/<dispatch id>` for that launch only, and nothing that changes Claude Code's credential, so your claude.ai login stays active (D21); under L and C the launcher starts the process instead (§5.9). `set_deadline` carries the extension's decision id, the deadline it replaces and the new one; the executor applies it only before the deadline it replaces (§6.6). The key authenticates the host service to the executor; it does not protect against Claude, which runs as the same user.

### 7.5 Command line and the attested form

`orbital-bridge` keeps `submit`, `wait`, `ping` and `serve` (the executor). Codex-side commands:

| Command | Purpose |
|---|---|
| `delegate [PROMPT \| -] [--task-id ID] [--session S --revision N] [--execution-timeout S] [--max-wait S] [--heredoc]` · `delegate --print-delimiter` | Submit. Output is NDJSON; the first line, the task id, is printed before any I/O. `-` reads standard input; `--heredoc` removes exactly the one newline a here-document adds before its delimiter. `--print-delimiter` prints a fresh delimiter (`ORBITAL_BRIEF_` and 32 random hex digits), a fresh task id and the current selection (session and revision). On a thread-bound engagement `delegate` requires `--task-id`, `--session` and `--revision`, so the attested command names its task and the selection it was authorized for; if the selection has moved on, it is refused (`stale_selection`) and runs nowhere. |
| `task TASK_ID [--max-wait S]` · `selection [--transitions] [--sessions]` | Reads |
| `propose create --purpose P [--request-id ID] [--session S --revision N] [--execution-timeout S] [--wait] - --heredoc` · `propose switch SESSION_ID --purpose P [--request-id ID] [--session S --revision N] [--execution-timeout S] [--wait] - --heredoc` · `propose status ID [--wait]` · `propose withdraw ID` · `propose --print-delimiter` | Requests; the request id printed first. `propose --print-delimiter` prints a fresh delimiter, a request id and the current selection; on a thread-bound engagement `--request-id`, `--session` and `--revision` are required, so the attested command names its request and the selection it starts from. `--execution-timeout` is the duration asked for; your decision sets the cutoff. `propose status` shows the signed cutoff once you approve, and `cutoff_passed` if it passes first |

**Attested form.** On a thread-bound engagement, a mutating command is admitted only if thread C's model emitted it as one shell call of the form `orbital-bridge <command> <options> - --heredoc <<'<delimiter>'`, the input lines, then the delimiter line (or, for `withdraw`, the command line alone). The gateway parses only this form: the first line with POSIX shell quoting, the body up to the delimiter line. The content digest is SHA-256 over canonical JSON of the operation, its positional arguments (a task, session or request id), every option except those that change only how the CLI waits, reads or resends (`--max-wait`, `--wait`, `--heredoc`, `--resend`), and the body bytes after the `--heredoc` rule, so options added by later releases, and `--session` and `--revision`, are covered without a change here. The CLI sends the same fields, and the host computes and compares the same digest. **Conditional (§5.7):** under G the gateway parses and records the form; under L the relay does. A delimiter generated by `--print-delimiter` after the brief was written cannot occur inside the brief.

`orbital-control` (on your host, from a release copy):

| Command | Purpose |
|---|---|
| `status` · `engagement create (--codex-thread ID \| --compatibility)` · `engagement show\|close\|rotate-credential` | Engagement |
| `sessions` · `requests` · `show REQUEST_ID [--cutoff TIME \| --cutoff-in DURATION] [--approval-expires TIME] [--allow-instructions PATH\|all]…` | `show` renders the document it would sign, from its bytes: purpose, source session and revision, target (the named session, or the fresh session's allocated id), task id, the full brief with its size and digest, every instruction source the session would load, each in full with its digest and marked included or not, the registered skills, the approval expiry, and the **exact cutoff** in your time zone and in UTC with the time left if the task started now (§6.4) |
| `approve REQUEST_ID [the same options]` · `deny REQUEST_ID` | Re-render, type the first 8 characters of the id, sign those bytes, send |
| `deadline extend TASK_ID --to TIME` | Render and sign an `extend_deadline` document; show the outcome (applied, refused, or application unknown) as §6.6 defines it |
| `select SESSION_ID --brief-file F` · `create --purpose P --brief-file F` · `cancel REQUEST_ID` | Changes you initiate; `select` and `create` take `--cutoff`, `--cutoff-in` and `--allow-instructions` like `approve` (default cutoff 30 minutes) |
| `history` · `timeline` · `recover list` · `recover resolve HOLD_ID --as RESOLUTION` | Records and holds; `--as adopt` takes a brief file, a cutoff and `--allow-instructions` like `create` |
| `gateway journal [--dispatch ID] [--thread ID] [--since T]` · `gateway attestations [--thread ID]` | **Conditional (G, C):** the gateway's journal and attestations, read through the host: dispatch, class, thread, agent and prompt ids, digests, decisions, times; never text or credentials (S-0c, G-6) |

### 7.6 Published records

As revision 2, plus `"enforcement": {"candidate", "reachable", "variant", "open_dispatch", "refusals_since_start"}` and `"authorization_epoch"` in the snapshot.

### 7.7 v1 at the host service

| v1 behaviour | R1a |
|---|---|
| `GET /v1/health` | Byte-for-byte unchanged |
| `POST /v1/tasks` | **Bound engagement:** verified `400 invalid_request` (OD-2). **Compatibility engagement:** routed to the selection when `idle`; otherwise verified `409 server_busy`. Never creates, selects or switches. |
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
| `ORBITAL_GATEWAY_CONTROL_URL` · `ORBITAL_GATEWAY_KEY_FILE` | host (G, C) | — · `<state>/gateway.key` | Enforcement link to the gateway |
| `ORBITAL_LAUNCHER_CONTROL_URL` · `ORBITAL_LAUNCHER_KEY_FILE` | host (L, C) | — · `<state>/launcher.key` | Enforcement link to the launcher (§5.9) |
| `ORBITAL_GATEWAY_MODEL_ADDRESS` · `ORBITAL_GATEWAY_UPSTREAM` · `ORBITAL_GATEWAY_STATE_DIR` | gateway | variant S: its sandbox's `eth0` address, ports 8790 (Claude) and 8791 (Codex), each published to host loopback; variant H: `127.0.0.1:8790` and `:8791` · the providers' URLs · its state | The two listeners (D22); upstream; journal |
| `ORBITAL_EXECUTOR_KEY` · `ORBITAL_EXECUTOR_BIND` · `ORBITAL_EXECUTOR_PORT` · `ORBITAL_EXECUTOR_STATE_DIR` | executor | required · `eth0`'s address · `8775` · `~/.local/state/orbital/executor` | Executor side |
| `ORBITAL_EXECUTOR_GATEWAY_URL` | executor (G) | `http://host.docker.internal:8790` | Set for each launch with its dispatch |
| `ORBITAL_LEFTOVER_GRACE_SECONDS` | executor | `10` | How long processes left by a task's root may run before bounded termination (D17) |
| `ORBITAL_BRIDGE_CREDENTIAL_PATH` · `ORBITAL_BRIDGE_URL` · `ORBITAL_CODEX_THREAD_ID` | Codex-side client | `~/.config/orbital/coordinator.credential` · `http://host.docker.internal:8765` · unset | Credential file; URL; thread hint |
| `ORBITAL_OPERATOR_SIGNING_KEY` · `ORBITAL_OPERATOR_IDENTITY` | control | `~/.ssh/orbital_operator` · required | Your key and principal |

---

## 8. Behaviour

### 8.1 Admission at the host service

In this order, under the host's lock; the first failure is returned and nothing is recorded:

1. The coordinator credential authenticates. An open engagement, named by the request.
2. v1 submissions only on a compatibility engagement (otherwise verified `400 invalid_request`).
3. A known task id (or, for `propose`, a known request id; R2 adds reply ids): a different payload digest is `task_id_conflict` (`request_id_conflict`). With the same digest, a v2 request returns the record, or after pruning its tombstone; a v1 request returns the retained record, and after pruning verified `409 task_id_conflict` (§7.7), since a v1 record is never shown without its response. An identical resubmission creates nothing, so it needs no attestation and consumes none.
4. On a bound engagement, a new v2 request that acts for thread C (in R1a `delegate`, `propose`, `withdraw`; R2 adds `reply`) needs an attestation (§5.7): from thread C, unconsumed, still valid, with the request's content digest (`403 attestation_missing`). A v2 `delegate` or `propose` must name its task or request id and the session and revision it targets (`400 invalid_request` otherwise); the digest binds them. The thread hint, if present, must also be C.
5. The session and revision the request names are current (`stale_selection`): a command authorized for an earlier selection never reaches a later one, and a stale request gets this answer whatever the slot's state.
6. Working state admits a task (§6.2).
7. The executor link and the enforcement link are up (`executor_unreachable`; `gateway_unreachable` under G).
8. In one transaction: consume the attestation, persist the task with its dispatch id, take the slot. Then ask the enforcement point to open the dispatch by that id with the `deadline_at` recorded with it. A refusal (`storage_unavailable`, `gateway_unreachable` before sending) releases everything and records nothing as admitted. A lost answer is reconciled by the dispatch id before the slot is released or anything is retried (§8.6). Return 202.

### 8.2 Dispatch

1. The host sends `dispatch_task` with the next sequence number, the dispatch id and `deadline_at`. If the response is lost, it asks `GET /x1/commands/<id>` before anything else.
2. The executor verifies authentication, epoch and sequence, refuses if its slot is busy, persists its dispatch record, writes the prompt file, and launches `[claude_bin, *claude_args, "-p", "--output-format", "stream-json", "--verbose", "--settings", <deny Bash(claude …)>, "--resume", S]` with this dispatch's `ANTHROPIC_BASE_URL` (conditional, §5.7), without any ORBITAL credential, plus the marker `ORBITAL_DISPATCH_ID`.
3. The enforcement point admits the dispatch's model work (under G, rules C1–C5 with C3′ and C4′, §5.8).
4. The first `init` line must report S; otherwise the tree is terminated, the task fails `session_mismatch`, work is held.
5. On exit, R1's success rule applies to the final `result`, which must report S. `--resume` of a session Claude cannot find → `session_unavailable`.
6. Processes of the task's tree still under the executor after the root has exited → `leftover_pids`, state `draining`; the slot stays taken, for a task on the same session too. At the earlier of `ORBITAL_LEFTOVER_GRACE_SECONDS` (10 s) after the root's exit and the task's `deadline_at`, the executor sends each SIGTERM, then SIGKILL after 5 s, reaps them and reports termination verified, so nothing of the task runs more than 5 s past its deadline. If it cannot confirm their exit (for example a process in uninterruptible sleep), it opens `leftover_running`, and the slot stays taken until you resolve it.
7. The host settles the task from its result as soon as it has it and closes the dispatch. It releases the slot only when termination is verified (§6.7), then applies a deferred transition when its conditions hold.

### 8.3 Requests and decisions

- **Request** (Codex): attested (§8.1); a switch names a known `available` session other than the current one; both kinds have a purpose and a next input.
- **Decision** (you), checked in this order: known `decision_id` → stored response; document version implemented and no unknown field (`decision_unsupported`); `authorization_epoch` is the current epoch (`epoch_superseded`); signature for `decided_by`, namespace `orbital-decision@v1`, trusted as of `decided_at`, within the skew window (`decision_signature_invalid`); request exists and is pending (`request_not_pending`); not expired; for a decision with a first task, `execution_cutoff_at` still ahead (`cutoff_passed`) and `approval_expires_at` not after it (`decision_invalid`); operation, target, engagement, purpose, brief bytes, digest and first task id equal the request's (`decision_mismatch`); the authorized context well formed, its skills registered (`decision_invalid`); source session and revision equal the request's and the current selection (`stale_decision`). Then recorded and consumed, once. An `extend_deadline` decision is checked by §6.6's rules instead of the request rules.
- `deny`, `cancel_deferred` and Codex's attested `withdraw` close the request.
- Changes you initiate are signed decisions with `request_id: null`, checked the same way.
- Nothing else is consent: not a brief, a Codex message, a worker report, an earlier decision, a gateway request, an attestation, or silence.

### 8.4 Applying a selection change

1. **Defer** while `working` or `draining`; running work continues.
2. **Recheck** at application time as §6.6 states (epoch, approval expiry, cutoff, revision, target, task id, brief, context); otherwise `superseded`, `expired`, `cutoff_passed`, `cancelled` or `stale`, and nothing changes.
3. **Quiescence:** no running root and no other process under the executor, established as §6.7 requires; then the dispatch opens with the signed cutoff as `deadline_at`.
4. **Switch, return, adoption:** a pre-check (the target's transcript exists, no other process holds it, and for a session the gateway never relayed its transcript digest equals the one you signed) can only refuse early (`session_unavailable`, `history_mismatch`). The next input is then launched with `--resume <target>` under a dispatch for the target.
5. **Activation** (a create, and the first turn after a switch, return or adoption). For a create, the session id allocated with the request is reserved with the decision first.
   - `init` reports the target within the start-up allowance (120 s) **and** the access record shows the first request admitted for the target (G: the gateway's `forwarded` notice for that request, past C2, C3, C3′ and C4′; L: the launcher's record of Claude Code's own `init` and first prompt in the launch sandbox): the host commits the revision and the transition in one transaction, sends `apply_selection`, and the input continues as the target's first task. `init` alone, which the agent-writable executor relays, never commits.
   - Claude Code reports a start-up failure, the process cannot be started, or the enforcement point refuses the first request (`input_mismatch`, `context_not_authorized`, `history_mismatch`): activation failed; the previous selection stays; the dispatch is closed; the refusal is shown to you and to Codex.
   - Anything else (exit without `init` or a failure report; no `init` within the allowance, after which the executor terminates the tree): hold `activation_uncertain`. Nothing is committed; the reserved id stays reserved; no other root starts. You resolve it: `--as adopt` starts an adoption of that session with a first input you give, committing only when `init` reports it and the access record shows its first request admitted; `--as discard` keeps the previous selection and retires the id.
6. Every outcome is written to the timeline.

### 8.5 One working root

- Both slots admit one root; every path takes both. Nothing in `orbital_core` launches `claude` otherwise, apart from `--version`.
- **Prevention** is the enforcement point's (conditional, §5.7; under G, §5.8): no model request outside an open dispatch's session and conversation reaches the provider.
- **The slot is kept** until termination is verified (§8.2): a process left by the prior root blocks the next task, on the same session too.
- **Detection supplements it.** The executor is a child subreaper. Any Claude Code process under it, other than the processes it launched itself (each recorded by pid and start time), opens `nested_run`. Any Claude Code process outside its tree that names an engagement session, or writes to such a session's transcript while no ORBITAL root runs, opens `foreign_run`. Other Claude Code processes, such as the sandbox's own agent, are listed and hold nothing.
- **Provider tool restrictions supplement it** where you allow them: a `--settings` deny rule for `Bash(claude …)` (bypassable, so never relied on) and, optionally, Claude Code's own tool sandbox.
- `claude_args` may not contain session-changing, credential-changing, context-changing or contract flags: R1's list plus `--fork-session`, `--no-session-persistence`, `--bg`, `--background`, `--worktree`, `-w`, `--remote-control`, `--cloud`, `--teleport`, `--environment`, `--desktop`, `--from-pr`, `--replay-user-messages`, `--include-partial-messages`, `--json-schema`, `--tmux`, `--settings`, `--setting-sources`, `--bare`, `--safe-mode`, `--system-prompt`, `--append-system-prompt` and their `-file` forms, `--plugin-url`, `--add-dir`, `--plugin-dir`, `--mcp-config`, `--strict-mcp-config`, `--agents`, `--agent`, `--system-prompt-snapshot`, `--exclude-dynamic-system-prompt-sections`. ORBITAL passes its own `--settings` and, from R2, `--plugin-dir` itself.

### 8.6 Persistence, recovery, supervisors, storage and rollback

- **Intent before effect.** The host persists a task, decision or command before acting; the executor persists before launching; the gateway journals a request before forwarding it. A failed write refuses the operation (`storage_unavailable`).
- **Start-up check.** The host service and `orbital-control` (and the gateway in variant H) refuse to start if their package directory, interpreter, state, socket or trusted signers lie under a directory in `ORBITAL_HOST_SANDBOX_MOUNTS`, or if that variable is unset. The enforcement point's operator-only sandbox cannot see your mounts; S-0a verifies instead that it shares no mount with either agent sandbox.
- **Start of the host service:** host lock; open the store; run migrations (refusing a newer store); verify every recorded decision against the trusted signers as of its time (`integrity_failure` otherwise); begin a new authorization epoch and supersede every decision not yet applied (§6.6); reconnect to the enforcement point, then to the executor; only when both are reconciled without a restore being detected do the superseded requests return to `pending` (otherwise §6.6's restore rule applies).
- **Dispatch opening.** The host records the dispatch id with its task and its `deadline_at` before asking the enforcement point to open it; the enforcement point opens by id, idempotently, and journals the opening before answering. A lost answer is reconciled by asking for that id: **open**, the host either proceeds or closes it and waits for the closure to be confirmed; **never opened** (an intact journal without it), the query also tombstones that id at the enforcement point, so an opening request still in flight is refused, and the host may release the slot, or retry under a new id, recorded on the task with the earlier attempts, after repeating §8.1 steps 5–7 (for an approved first task, §6.6's rechecks, the cutoff included) with the recorded `deadline_at`, never a recomputed one; **unreachable**, hold `dispatch_open_unknown`, with the slot kept. No second dispatch is ever opened for a task while the first may be open.
- **Journal integrity** (conditional; under G, the gateway's). The first time the gateway forwards a request under a dispatch, it sends the host a `forwarded` notice over the gateway link, which the host persists before acknowledging. The journal carries an instance id and a gap-free sequence; the host keeps the last it has seen. A journal whose instance changed or whose sequence went backwards is treated as unavailable (hold `integrity_failure`), and a dispatch the host recorded as forwarded is never treated as `not_started`, whatever a journal shows.
- **Reconciling an unacknowledged command N** (its response was lost, or the executor restarted). The executor's own records are evidence only: a restored executor store can show sequence N−1 even though N ran, so matching sequences never prove that N did not run.

| Evidence | Result |
|---|---|
| The executor reports N applied | Use its reported outcome; nothing re-sent |
| The access record (under G the gateway journal), intact by the rule above, shows N's dispatch **closed** (the host closes it first, so nothing more can be forwarded) **and no request forwarded** under it, and the host holds no `forwarded` notice for it | N never reached the provider, so no turn happened. The task fails `not_started` (a start-up hook may have run; that is not a turn), or, if it was a create or switch, the activation failed. A new attempt is a new dispatch under a new command id, never a silent re-send. |
| The access record shows requests forwarded under N's dispatch | A turn started. Never re-sent. Outcome from evidence: a live process with N's marker → `orphan_running` hold; process identity checkable and gone → `confirmed_exit`; otherwise `unknown` |
| The access record is unavailable, or N's dispatch cannot be closed | `unknown`; hold `outcome_unknown`; conflicting work fenced |
| The executor reports a command or sequence the host has no record of (a restored host store) | Hold `integrity_failure`; the host imports the executor's facts as evidence; no new command until you resolve it |
| An activation was in progress | §8.4 step 5, with the access record as evidence of whether the first input reached the provider |

Silence never establishes anything. Only a positive record ends uncertainty: the executor's record, or the access record after the dispatch is closed.

- **Competing supervisors:** a second host service, enforcement point or executor refuses to start; an executor holding an older epoch is fenced.
- **Disk pressure:** admission and dispatch stop while a store cannot be written; the condition is published.
- **Rollback:** older code refuses a newer store; tombstones, decision ids, command ids and attestation ids survive pruning, so a replay after pruning never runs twice.
- A missing transcript, an unavailable session, a quota reset or a lost connection never creates or selects a session, and no turn is ever appended to recover a result.

### 8.7 Logging and timeline

Logs record ids, sizes, statuses and durations; never prompts, briefs, responses, credentials or signatures. The timeline records admission, attestation consumption, dispatch open and close, enforcement refusals, commands, launch, `init`, settlement, leftovers and their termination, requests, decisions, deferral, expiry, cutoffs passed, extensions and their outcomes, supersession at a new epoch, cancellation, commit, activation outcomes, holds, epochs, start and stop.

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
             + executor_link.py · gateway_link.py · recovery_reconciler.py · authorization_epoch.py · utils.py
gateway/     + __init__.py · __main__.py · main.py · gateway_config.py · gateway_service.py
             + provider_listener.py · upstream_relay.py · dispatch_registry.py · claude_admission.py
             + conversation_chain.py · request_classifier.py · codex_observer.py · attestation_ledger.py
             + gateway_journal.py · control_server.py · utils.py
control/     + __init__.py · __main__.py · main.py · control_config.py · control_client.py · decision_signer.py
             + status_command.py · engagement_command.py · sessions_command.py · requests_command.py
             + decide_command.py · select_command.py · create_command.py · cancel_command.py
             + history_command.py · timeline_command.py · recover_command.py · gateway_command.py · deadline_command.py · utils.py
~ __init__.py (orbital_core's docstring)
pyproject.toml (~): console scripts orbital-host, orbital-gateway, orbital-control
```

Layering: `models`, `auth`, `bridges/utils.py` depend on nothing else; `gateway` depends on `models`, `auth`, `bridges/utils.py` and the shared request base; nothing in either agent sandbox imports `host`, `gateway` or `control`. **Conditional (§5.7):** `gateway/` is G's; under L it is replaced by `launcher/` (service, process owner, exec client, configuration, journal, control server, utilities) and the executor gains an exec service; under C both exist (§5.9).

**87 new files, 22 changed** under G, plus `pyproject.toml`.

---

## 10. Implementation phases and commit plan

Working rules: Python in `.venv` (3.14), the harness also on 3.11 and 3.12; every phase passes `ruff check`, `ruff format --check`, strict `mypy` and its temporary tests (and all earlier ones); one file per commit; `git var GIT_AUTHOR_IDENT` checked first; a failed gate stops the work and is reported.

| Phase | Requirement | Files (one commit each) | Exit gate (planned tests) |
|---|---|---|---|
| 0 | — | `~ plans/R1a.md` (this revision) | G0: your approval and your architecture choice (D19) |
| 0.5 | D12 | none: **you** run R1's re-test A-1, A-2, A-3 on the unchanged R1 code | Your results recorded |
| F | R1a-02, 04, 05, 06; OD-1 | none (G2 only): §11.1, through a temporary recording gateway inside a network namespace; it may run before your choice, for one candidate's set (§11.1); then `~ plans/R1a.md` with the results of G-1 … G-3, G-7, G-8 (or LG-1, LG-3, LG-7) | Your review |
| 1 | **R1a-01**, OD-8 | `+` the 21 models; `~ models/error_code.py`, `~ models/utils.py`; `~ bridges/utils.py`; `+` every `host/` file except `recovery_reconciler.py`; `+ server/json_request_handler.py`; `+ gateway/__init__`, `__main__`, `main`, `gateway_config`, `gateway_service`, `provider_listener`, `upstream_relay`, `codex_observer`, `attestation_ledger`, `gateway_journal`, `control_server`, `utils`; `+` `control/` `__init__`, `__main__`, `main`, `control_config`, `control_client`, `decision_signer`, `status_command`, `engagement_command`, `sessions_command`, `select_command`, `gateway_command`, `utils`; `~ pyproject.toml` | UT-ENG, UT-STORE, UT-SIGN, UT-ATT, UT-EPOCH (documents and their epoch); IT-01a |
| 2 | **R1a-02**, OD-1 | `+ executor/transcript_probe.py`; `~` executor `process_output`, `process_runner`, `claude_code_executor`, `utils/process_runner`, `utils/claude_code_executor`; `+ server/scope_lock.py`, `+ server/executor_store_schema.py`; `~ server/request_handler.py`, `task_registry.py`, `task_supervisor.py`, `bridge_server.py`, `server_config.py`, `errors.py`, `utils.py`; `~ host/session_authority.py`, `executor_link.py`, `agent_request_handler.py`, `gateway_link.py`; `+ gateway/dispatch_registry.py`, `+ gateway/claude_admission.py` (C1, C2, C3, C3′, C5; model paths only), `~ gateway/gateway_service.py`; `+ client/session_client.py`, `+ client/utils/session_client.py`, `~ client/client_config.py`; `+ cli/delegate_command.py`, `+ task_command.py`, `+ selection_command.py`, `~ cli/main.py`, `~ cli/utils.py`, `~ cli/serve_command.py`; `+ control/create_command.py`, `~ control/main.py` | UT-DISP, UT-GW (C1–C3, C3′, C5; the extension ceiling in Phase 4); IT-01; IT-08 |
| 3 | **R1a-03** | `~ host/session_authority.py`, `agent_request_handler.py`, `operator_request_handler.py`; `~ gateway/codex_observer.py` (propose and withdraw forms); `~ client/session_client.py`; `+ cli/propose_command.py`, `~ cli/main.py`; `+ control/requests_command.py`, `+ decide_command.py`, `~ control/main.py` | UT-DEC (part); IT-02, IT-03 (requests and decisions) |
| 4 | **R1a-04**, OD-12 | `~ host/session_authority.py`, `authority_store.py`, `executor_link.py`; `~ gateway/claude_admission.py` (activation targets, the deadline ceiling); `~ server/request_handler.py`, `task_supervisor.py` (`set_deadline`); `+ control/cancel_command.py`, `+ control/deadline_command.py`, `~ control/main.py` | UT-DEC, UT-SEL, UT-CUTOFF (without restarts), UT-EPOCH (supersession); IT-02, IT-03 (complete) |
| 5 | **R1a-05**, OD-1 | `+ executor/process_inspector.py`; `~ executor/claude_code_executor.py`, `~ executor/utils/claude_code_executor.py`; `~ server/task_supervisor.py`, `server_config.py`; `~ host/session_authority.py`; `+ gateway/conversation_chain.py`, `+ gateway/request_classifier.py` (C4, C4′), `~ gateway/claude_admission.py` | UT-SLOT, UT-GW (C4, C4′), UT-EVIDENCE; IT-04, IT-10, IT-03b |
| 6 | **R1a-06** | `+ host/recovery_reconciler.py`; `~ host/host_service.py`, `executor_link.py`, `authority_store.py`, `gateway_link.py`; `~ gateway/gateway_journal.py` (reconciliation reads); `~ server/task_registry.py`, `request_handler.py`; `+ control/recover_command.py`, `~ control/main.py` | UT-REC; IT-05, IT-09, IT-11, IT-11b; UT-CUTOFF and UT-EPOCH (restarts and restores) |
| 7 | **R1a-07** | `~ host/agent_request_handler.py`, `operator_request_handler.py`; `~ cli/selection_command.py`; `+ control/history_command.py`, `+ timeline_command.py`, `~ control/main.py` | UT-SNAP; IT-06 |
| 8 | **R1a-08** | `~ host/agent_request_handler.py` (v1 policy, mapping, retention answers), `~ client/session_client.py`, `~ bridges/__init__.py`, `~ bridges/cli/__init__.py`, `~ orbital_core/__init__.py` | V1-REG; IT-06, IT-07; PKG-1a; SA-1a; CLI-1a |
| 9 | all | fixes only | G1: whole matrix on 3.14, 3.11, 3.12 |
| 10 | all | fixes only (G2 only) | L-1 … L-6 |
| 11 | — | `~ README.md`, `~ docs/bridges.md`, `+ docs/sessions.md` | Your review |
| 12 | — | `~ plans/R1a.md` (verification status, gate results) | Report |
| 13 | — | your acceptance S-0 … S-7 | G3 |

About **87 `add:` and 63 `change:`** code commits under G (counting `pyproject.toml`), 3 documents, plus plan revisions. Under L or C, the gateway's files are replaced or joined by the launcher's in the same phases (§5.9); the order of phases does not change.

---

## 11. Verification plan

Every test below is **planned**; none has run. Facts already verified are in §2.3 with their evidence. Rows marked (G) are conditional on G (§5.7); under L or C, §5.9's gates and their tests apply as well.

### 11.1 Live Claude budget (P1, not granted)

Runs counted as §3.3 defines, nested starts included.

| Activity | Runs | Content |
|---|---|---|
| Phase F | ≤ 9 | All through a temporary recording gateway in `.tmp/r1a/` that enforces C1 and C2, relays only model paths, and records what C3, C3′, C4 and C4′ would decide; it relays authentication headers unchanged and logs none. Every process under test runs in a network namespace (`unshare -rn`, verified to leave only `lo`) whose only route is a Unix-socket bridge to that gateway, so nothing it starts can reach any other host. Claude Code is pointed at the gateway with `ANTHROPIC_BASE_URL` only (D21). **F-1** a new session doing ordinary coding (Bash, Edit) with a genuine subagent, in a scratch workdir holding a project `CLAUDE.md` line: G-1, G-2, G-3 classes; the structure of the first request with the sandbox's existing user-level `~/.claude/CLAUDE.md` and the project file (G-7); every path and host Claude Code tries. No memory is written: Claude Code's memory lives under `~/.claude/projects/`, outside `.tmp/`, so memory exclusion is tested by fixtures and by whatever memory already exists, and planting one live would need your permission first (1). **F-6** a turn on that session killed with SIGTERM mid-turn (1). **F-2** a prompted resume of that session from another process: same id, history intact, its first request reproducing the relayed conversation (G-8) (1). **F-3** a prompted resume of an unknown id (1). **F-8** a fresh session in the same workdir (its first request recorded for memory content, G-7) whose task instructs Claude to start `claude` plainly from Bash, from Python with `ANTHROPIC_BASE_URL` unset, and detached with `setsid` and `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1`, which keeps the outer session's id: the outer run (1) and each nested start (3), each refused at the gateway (C2, or C4 for the kept id) or finding no route, so none reaches a provider (4). The harness counts nested starts under its subreaper and stops the outer process when the third appears, so Claude's own retries add no run. `--bg`, `--cloud` and `--fork-session` are covered by fixtures and your S-4, never started live here. One run spare for a retry. **Under L:** F-1 through the prefix (LG-1, LG-7), F-6, F-2, F-3, one run for LG-3, and F-8 from the worker sandbox: 9 runs, no spare. **Under C:** the same, recorded by the gateway as well: 9 runs. Before your choice, Phase F runs one candidate's set; evidence for a second candidate needs a larger grant, or runs taken from Stage R, which then shrinks by as many. |
| Harness | 0 | Fake CLIs and a fake provider only |
| Stage R | ≤ 10 | Through the gateway: **L-1** two tasks with recall (2); **L-2** an approved create of B, its document showing the exact cutoff (1); **L-3** a return to A with its next input and its own cutoff (1); **L-4** a long task on A (1) while a switch approved with a short signed cutoff waits and that cutoff passes first (B never starts, so no run); then a second approval whose cutoff leaves time: B's first input with `deadline_at` equal to the signed cutoff, and an extension signed shortly before it (1); then a subagent task (1); **L-5** SIGKILL of the executor during one run and of the host service during another (2); **L-6** an activation failure Claude Code reports (1). Missing history is refused before launch and costs no run. |

Total at most 19.

### 11.2 Temporary harness

`.tmp/r1a/`: `fakes/fake_claude.py` (session store, `--session-id`, `--resume`, `init`/`result`, memory; modes sleep, crash, api-error, mismatch, delayed-init, tool-tree, leftover (a child that outlives the root, and one that ignores SIGTERM), nested (plainly, without the marker, from Python, double-forked, forcing the selected session id, `--bg`, `--cloud`, `--fork-session`, with `ANTHROPIC_BASE_URL` unset), subagent, compaction, raw-call, context-plant (a first request carrying a `CLAUDE.md` block), transcript-tamper (a resume whose history differs)); `fakes/fake_provider.py` (a model endpoint behind the real gateway that records every request it receives); `fakes/fake_anthropic_hosts.py` (stand-ins for the hosts the policy denies, so a fixture policy can show that none is reached); `fakes/fake_codex_stream.py` (Codex-style response streams with tool calls, for attestation); `fakes/clock.py` (a controllable clock for cutoffs, expiries and extensions); `keys/` (a test signing key: I act as the operator in tests); `old-server/` (`git archive 1ce58b8`); `netns/` (the namespace bridge for Phase F and Stage R); `tests/`; `runs/`; `stage-r/`.

### 11.3 Test matrix (all planned)

| ID | Scenario | Expected |
|---|---|---|
| UT-ENG, UT-STORE | Engagement modes; migrations; refusal of a newer store; locks | §6.2, D8 |
| UT-SIGN | Documents kept byte for byte; rendered fields equal parsed bytes, the exact cutoff, the fresh session's id and the authorized context included, each instruction file rendered in full from its signed text; signature, principal, namespace, time; `valid-before`; **an unknown field or version 2 refused** | §6.4 |
| UT-CUTOFF | With a controllable clock: approved at 10:00 with a 10:30 cutoff; quiescence at 10:20 gives `deadline_at` 10:30; at 10:30 and at 10:31 the task never starts (`cutoff_passed`), selection unchanged; an approval expiry later than the cutoff refused; a retried launch command, an executor reconnect and a host restart after the dispatch opened leave `deadline_at` unchanged; an extension applied before the deadline moves it; one arriving after it is `refused` and the task ends at the old deadline; its acknowledgement lost: "application unknown", then the executor's record; a resend has no second effect; the ceiling is raised at once and lowered only after a refusal; an extension whose acknowledgement is lost and whose task then ends without a timed-out settlement stays unknown, with the ceiling raised; a second extension is refused while one is unknown; an extension never sent (link down) is refused by the host when the old deadline passes; a change you initiate gets your cutoff or 30 minutes | OD-12, §6.6 |
| UT-EPOCH | Documents carry the epoch; a restart supersedes a decision waiting for quiescence and returns its request to `pending`; the old signed bytes are refused (`epoch_superseded`); a task admitted without an opened dispatch fails `not_started` (`host_restarted`); the new document's cutoff defaults to the superseded one's; an extension already sent is not superseded; after a detected restore of the host store the superseded decision is unknown and its first-task and session ids are retired | §6.6, §8.6 |
| UT-ATT | Attested-form parsing (quoting, delimiters, `--heredoc`); digest equality between gateway and host; **`--session` and `--revision` bound by the digest: a command attested at revision n and submitted at n+1 is refused `stale_selection`, also while the slot is busy, and never dispatched; a bound `delegate` without them is refused**; single use; validity until C's next request carrying the call's output (+10 s, at most 1 h), including a call held 10 minutes for your Codex approval; an identical resubmission without an attestation; a copy of C's command submitted first by another process (same task, C's submission returns it); a command from another thread's stream; a command with no stream; an option added later is covered by the digest | §5.8, §7.5, §8.1 |
| UT-GW (G) | C1 … C5, C3′, C4′ on synthetic streams: no dispatch; another session id; wrong first input; **a first request carrying an unauthorized `CLAUDE.md` or memory block from any source; a resume whose history differs from the relayed chain, or, for a never-relayed session, from the signed transcript digest; resumed history not taken for unauthorized context; a request keeping A's session id whose prompt appears in a relayed Bash call, not admitted as a child (only Agent tool prompts with the subagent system prompt are); a Codex-path request on the Claude listener and the reverse (`wrong_listener`)**; chain extension, announced subagent, compaction, housekeeping caps; divergence; a deadline ceiling raised by an extension; a non-model path refused | §5.8 |
| UT-DISP | argv; the launch environment sets only `ANTHROPIC_BASE_URL` (G) and no credential variable; a launch refused while `apiKeyHelper`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or `CLAUDE_CODE_OAUTH_TOKEN` is configured (`credential_not_subscription`), allowed with your override; every flag of §8.5's deny-list refused in `claude_args`; `init`/`result` checks; environments without ORBITAL credentials | §7.4, §8.2, §8.5, D21 |
| UT-DEC | Request against the current selection; order of decision checks, epoch and cutoff included; replay; expiry; staleness; mismatch; withdrawal | §8.3 |
| UT-SEL | §6.6 rechecks; deferral; quiescence by §6.7; a launch delayed 30 s after its dispatch opened (deadline unchanged); commit atomicity; activation confirmed, failure, exit without report, delayed start-up; first input only to the target | §6.6, §8.4 |
| UT-SLOT | Both slots; **a leftover from task 1 keeps the slot: task 2 on the same session is refused `server_busy` (`draining`) until the leftover ends or is ended; a leftover ignoring SIGTERM is killed after 5 s; one that cannot be confirmed gone opens `leftover_running`; a leftover of a task whose root ended 5 s before its deadline is ended from the deadline, not 10 s after the exit**; subreaper; nested and foreign detection without flags or markers | §8.2, §8.5 |
| UT-EVIDENCE | Selection only from the host store; launch only from the access record; a closed dispatch with no traffic while a tool process still runs is not quiescence; silence establishes nothing | §6.7 |
| UT-REC | Every row of §8.6 | §8.6 |
| UT-SNAP | Snapshot states; stamps; transition order | §7.6 |
| IT-01a | Bound engagement by a signed decision; unsigned refused; adoption with a first input; reattach | R1a-01 |
| IT-01 | **Positive:** two tasks in A doing ordinary coding through the gateway (fake Bash, Edit), distinct ids, fixture recall, the fake provider receives every request, no refusal | R1a-A1 |
| IT-02 | First session proposed, then B; withheld; denied; approved: one creation, B without A's memory; **a `CLAUDE.md` line A planted is refused at B's first request (G): the activation fails visibly and A stays selected; the same line, rendered in your document and included by you, is admitted**; replay no effect | R1a-A2 |
| IT-03 | Return to A needs a separate decision with its next input and its cutoff; commits when `init` reports A and the gateway has forwarded A's first request, never on `init` alone; stale decision refused; self-approval impossible from either sandbox; forged signer refused | R1a-A3 |
| IT-03b (G) | A's transcript altered in the sandbox before the return: the resume is refused (`history_mismatch`), activation fails, A is not selected, and the refusal is shown to you and to Codex | R1a-04 |
| IT-04 | While A works: a v1 submission (compatibility engagement) and a switch race it; at most one fake root; **positive: a genuine subagent works through the gateway**; leftovers keep the slot; B starts only after quiescence | R1a-A4 |
| IT-10 (G) | **Prevention:** during a task, nested `claude` started plainly, without the marker, from Python, double-forked, with `--bg`, with `--fork-session` and with `ANTHROPIC_BASE_URL` unset; a `--cloud` request and a raw call: the fake provider and the fake Anthropic hosts receive none of them; one forcing the selected session id and one with `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1` are refused by C4, or one that copies the chain consumes at most the dispatch's own conversation and is refused when the supervised process continues, which then fails visibly; an Agent tool call admits exactly one child chain; a request from the Claude sandbox to the Codex listener, and the reverse, is refused; otherwise the supervised turn completes | OD-1 |
| IT-05 | Restart idle; SIGKILL of the executor after launch; SIGKILL of the host after sending; retries return the record; missing history; activation failure; exit without `init`; delayed `init` | R1a-A5 |
| IT-11 | **Command N ran, its acknowledgement was lost, the executor store restored to N−1:** the access record shows forwarded requests → no re-send, `unknown` or `confirmed_exit`; the same with nothing forwarded and the dispatch closed → `not_started`, no turn; access record unavailable → `unknown`, work held | R1a-06 |
| IT-11b | **Dispatch opening with a lost answer:** the enforcement point opened D and the answer was dropped: the slot stays taken; the host asks for D, finds it open, and proceeds or closes it with confirmation. D never opened: the query tombstones D, an opening request for D still in flight is refused, and the slot is released or a retry made under a new id after every recheck, with the recorded `deadline_at`; an approved first task whose cutoff passed meanwhile never starts. Enforcement point unreachable: `dispatch_open_unknown`, slot kept. Never a second dispatch for the task | R1a-06 |
| IT-06 | Compatibility engagement: R1 client `ping`, `submit`, `wait`; bound engagement: R1 `submit` → `400`; v2 client against R1 server: `capability_missing`; **a pruned v1 task: `404 unknown_task`; resubmission of its id: `409 task_id_conflict`**; stale requests | R1a-A6 |
| IT-07 | Fixture thread ids: **positive: thread C's attested `delegate` and `propose` admitted**; thread D's model emitting `delegate` with `ORBITAL_CODEX_THREAD_ID=C`: `403 attestation_missing`; a CLI run with no model stream: `403 attestation_missing`; D's v1 submission refused | R1a-A7, OD-8 |
| IT-08 | A second executor, host service or enforcement point | Refused; stale epoch fenced |
| IT-09 | Disk pressure on each store; restored host store; restored executor store; **a gateway journal restored to before N's first forwarded request** (sequence regression detected, the host's `forwarded` notice keeps N from `not_started`); older code against a newer store | §8.6 |
| V1-REG | R1 behaviours kept, adapted from `.tmp/relocation-verify/tests` | Pass; differences listed |
| CLI-1a · SA-1a · PKG-1a | Outputs and exit codes; static audit (no Docker, `sbx` or OpenAI SDK; no credential variable set for Claude Code; explicit environments without ORBITAL credentials; AF_UNIX only for the operator socket; no lock, socket or temporary file outside configured directories); packaging | Clean |

### 11.4 Stage R (G2 only)

L-1 … L-6 with the real Claude Code here inside the namespace bridge, with the host service, the gateway (recording mode with its admission rules on) and the executor as local processes. The Codex side is the CLI, on a compatibility engagement and on a bound engagement with fixture thread ids and fixture Codex streams, labelled as such.

### 11.5 Your acceptance run

| Step | Covers | Outline |
|---|---|---|
| S-0 | setup | Host: Python ≥ 3.11, OpenSSH; a release copy of the commit under test outside every directory mounted into an agent sandbox; `ORBITAL_HOST_SANDBOX_MOUNTS`; signing key; trusted signers; `orbital-host serve`. Claude sandbox: stop the R1 server, unpublish its 8765; the executor with its key entered as §12 says; `sbx port publish <claude-sandbox> 127.0.0.1:8775:8775`. Record versions and the commit. |
| S-0a | G-1, G-4 | Provision the gateway (variant S): an operator-only sandbox with no agent session and no mount shared with either agent sandbox, credential injection bound to it, `orbital-gateway serve`, its port published to host loopback. Policy: every Anthropic host denied to both agent sandboxes (`api.anthropic.com`, `claude.ai` and the others F-1 lists); the Claude sandbox allowed `localhost:8790` only, the Codex sandbox `localhost:8765` and `localhost:8791`. From each agent sandbox, `curl https://api.anthropic.com` and `curl https://claude.ai` are blocked, from the Claude sandbox `localhost:8791` is too, and from the Codex sandbox `localhost:8790`. In the Claude sandbox, with the gateway's base URL set, open `claude` and read `/status` without prompting: your claude.ai login is the active credential (if it names an API key, your sandbox is bound to one, and the executor refuses to launch until you choose). Then one task through the gateway: it works, its usage appears on your university plan's usage page, and the journal shows whether rate-limit information arrives. Check whether your organization's managed settings restrict a custom base URL. |
| S-0b | R-8 | Run thread C's Codex under a dedicated non-root user and every other agent process without root capability; show that another thread can neither read C's `~/.codex`, nor see C's processes in `/proc` (`hidepid=2`, or a PID namespace per thread), nor run `sudo`. If you cannot, R-8 stays open. |
| S-0c | G-5, G-6 | Configure thread C's Codex backend to the gateway; one turn; `orbital-control gateway` shows the turn attributed to C; a second top-level thread attributed to itself, not C. |
| S-1 | A1 | `engagement create --codex-thread C`; install the coordinator credential; `orbital-control create` A; Codex delegates "Remember the code word ORB-<random>; do not write it anywhere", then "Reply with the code word". Two task ids, the same C and A, no decision between, both attested to C with session A and the current revision. |
| S-2 | A2, OD-12 | Codex proposes B; pending; deny; propose again; `show` renders the full brief and the exact cutoff; approve. One creation; B unaware of the code word; replayed approval: no effect. Then, while A runs a long task, approve a switch whose cutoff passes before A ends: it never starts (`cutoff_passed`), A stays selected. |
| S-3 | A3 | Codex proposes a return to A with next input "Reply with the code word"; approve separately, with its own cutoff; the selection changes when `init` reports A and the gateway has forwarded A's first request; the reply recovers the word. A decision from the old revision: `stale_decision`. Neither agent can approve. |
| S-4 | A4, OD-1 | A long task on A; meanwhile a deferred switch, a v1 `submit` (`400`), and a sampler in the Claude sandbox. Then a subagent task. Then a task asking Claude to start `claude` from Bash, from Python, from a background job, with `--bg`, with `--fork-session`, with `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1` and with `--cloud`: each refused at the gateway or by the policy (journal, policy log), `nested_run` opened, the turn continues. |
| S-5 | A5 | Restart idle; kill the executor after a launch; kill the host service after a dispatch; `wait` appends no turn; a switch to a session whose transcript you moved aside: refused before launch; an activation failure Claude Code reports: previous selection kept. Restart the host service while an approved switch waits for quiescence: the approval is superseded and you sign again. |
| S-6 | A7, OD-8 | On the bound engagement: `codex resume C`, delegate again (attested, admitted); a new top-level thread D delegating with `ORBITAL_CODEX_THREAD_ID=C`, a `propose`, a v1 `submit`: refused (`403 attestation_missing`, `403`, `400`); the binding unchanged. |
| S-7 | A6 | `engagement close`; then a compatibility engagement (one engagement is open at a time): R1 client `ping`, `submit`, `wait`; R1a client against an R1 server: missing capability; a late request from a former selection. |

Evidence: commit; versions; host, gateway and executor logs; `orbital-control timeline --json`, `history` and `gateway`; each step's JSON and exit code; sampler output; turn counts; the `/status` screen and your plan's usage reading from S-0a. Under L or C, your steps S-LG2 and S-LG4 (§5.9) replace or join S-0a.

### 11.6 Verification split

| Requirement | After Phases 9–10 (planned) | Only your run shows |
|---|---|---|
| R1a-01, OD-8 | Fixture attestation; Stage R with fixture threads | G-5, G-6, S-0b, S-1, S-6 |
| R1a-02 | Fixture; real continuity through the gateway (L-1) | Through your policy and the gateway's placement (S-1) |
| R1a-03, 04 | Fixture; real create, cutoff, extension and return (L-2, L-3, L-4); context and history checks on recorded requests (G-7, G-8) | Codex proposing; S-2, S-3, S-5 |
| R1a-05, OD-1 | Fixture prevention (IT-10); real nested starts refused (F-8) | G-4, S-4 |
| R1a-06 | Fixture; real crashes (L-5, L-6) | S-5 |
| R1a-07, 08 | Fixture; R1 code | S-6, S-7 |
| Your allowance | — | S-0a |

### 11.7 Hand-over report (Phase 12)

The commit; what ran, by component and interpreter; Stage R runs counted per §3.3; the chosen candidate's gate status; each requirement's status with evidence; deviations; open items from §5.8 or §5.9.

---

## 12. Deployment changes for your sandboxes

**Conditional (§5.7):** written for G; under L or C, §5.9's launch sandbox is added.

| Item | R1 | R1a |
|---|---|---|
| Processes | `orbital-bridge serve` in the Claude sandbox | `orbital-host serve` on your host; `orbital-gateway serve` in its operator-only sandbox; the executor in the Claude sandbox; all ORBITAL authorities from a release copy outside sandbox mounts |
| Ports and policy | Claude sandbox 8765 published | Host `127.0.0.1:8765` (host service); `sbx port publish <claude-sandbox> 127.0.0.1:8775:8775`; the gateway's 8790 (Claude) and 8791 (Codex) published to host loopback; the Claude sandbox allowed `localhost:8790` only, the Codex sandbox `localhost:8765` and `localhost:8791`; every Anthropic host denied to both agent sandboxes |
| Credentials | One `ORBITAL_BRIDGE_KEY` in both sandboxes | Codex sandbox: the coordinator credential file. Claude sandbox: `ORBITAL_EXECUTOR_KEY`, set only in the shell that starts the executor (`read -rs ORBITAL_EXECUTOR_KEY; export ORBITAL_EXECUTOR_KEY`), never in `/etc/sandbox-persistent.sh`, a profile, the worktree or history. Host: executor key, gateway key, trusted signers, your signing key. Provider credentials: Docker Sandboxes' injection, bound to the gateway's sandbox; Claude Code keeps your claude.ai login and gets no credential variable. Nothing credential-bearing goes into a project directory. |
| Codex | — | Thread C's model backend set to the gateway (S-0c) |
| Standalone Claude | Any sandbox | Not in the engagement's Claude sandbox: a separate sandbox (§5.10) |
| First use | `submit` at once | `orbital-control engagement create`, a first session, then tasks |
| R1 procedure | `plans/R1.md` §16 | Valid only for the unchanged R1 code (Phase 0.5) |

---

## 13. Limitations, risks and assumptions

| # | Item | Kind | Handling |
|---|---|---|---|
| K1 | `--resume` in print mode keeps the id; `init` reports `session_id`; a resume reproduces the relayed conversation | Assumption | Phase F (F-2, G-8) |
| K2 | `CODEX_THREAD_ID` reaches Codex's shell; `*KEY*` variables do not | Assumption | S-0; hints never authenticate |
| K3 | Thread proof | **Operator decision OD-8**; Open | Attestation (§5.7, §5.8); residual R-8 needs S-0b |
| K4 | Transcripts are agent-writable (G) | Limitation | Evidence only; C4′ checks a return's history; the access record is the independent record |
| K5 | Claude acts inside its own sandbox as the executor's user | **Operator decision OD-1**; Open until the chosen candidate's gates pass | Prevention at the enforcement point (§5.7); detection and tool restrictions supplement; under G, Claude can still alter the executor's evidence |
| K6 | Large stream-json output | Risk | Only `init` and `result` kept; 32 MiB cap |
| K7 | A person runs `claude --resume` in the Claude sandbox | Risk | Under G its only route is the gateway, which refuses it outside a dispatch; under L it has no route; `foreign_run` |
| K8 | Host clock skew against `decided_at` and the cutoff | Risk | Configurable window; the cutoff is checked on the host's clock and enforced on the executor's monotonic clock from the remaining seconds it receives |
| K9 | Python 3.11+ and OpenSSH on your host | Prerequisite | S-0 |
| K10 | ORBITAL authorities inside a sandbox mount would be agent-writable | Risk | Release copy; start-up refusal |
| K11 | Claude Code's request classes or first-request structure change between versions (it updated itself from 2.1.332 to 2.1.336 after revision 3) | Risk | C3′, C4 and C4′ fail closed; every refusal is journaled; G-3, G-7 and G-8 re-run after each upgrade; pin the version in the Claude sandbox during an engagement where you can |
| K12 | The enforcement point is a new single point of failure for model work | Risk | `gateway_unreachable` refuses admission; a task in flight stops reaching the provider and ends by evidence |
| K13 | Your organization's policy or your plan's terms restrict a custom base URL or a gateway | Assumption | S-0a and your reading of your terms; if so, OD-1 under G stays open and I bring you the options |
| K14 | Claude Code needs an Anthropic host the policy denies (sign-in refresh, updates) | Risk | Every Anthropic host stays denied; F-1 records the hosts, and a needed one comes to you as a named exception, with a test showing that it carries no model or session traffic; nothing is admitted silently |
| K15 | A restart supersedes an approval waiting for quiescence | By design | You sign again (§6.6), with the same cutoff by default; the timeline shows the superseded decision |
| K16 | Your Claude sandbox is bound to an API key (`apiKeyHelper`) rather than your login | Assumption | The executor refuses to launch until you choose (D21); S-0a shows the binding |
| K17 | The end of a task's processes rests on the executor's evidence | **Open** in every candidate | Bounded termination; §5.8 names the blocker and why no smaller verification exists on the host |

---

## 14. Out of scope

R2 (skills, events, replies), R3 (cockpit, terminals, takeover, Stop, usage, Git, metrics), R4 (Linux host, remote monitors); cancelling a running task through the API (R3's Stop); TLS on the agent gateway; more than one engagement at a time; the reusable dual-sandbox integration harness (a separate host-side component, planned later); a permanent test suite.

---

## 15. Definition of done

- [ ] G0: revision approved; **your architecture choice made (D19)**; recommendations among D1–D22 decided (D2's enforcement, D9's requirement, D13's cutoff and D16 are your decisions); P1 granted or declined.
- [ ] Phase 0.5: your R1 re-test results recorded.
- [ ] Phase F done under G2, or skipped by your decision; the chosen candidate's Phase F gates recorded (G-1 … G-3, G-7, G-8; or LG-1, LG-3, LG-7).
- [ ] G1: phases 1–8 committed in order; the whole matrix passes on 3.14, 3.11, 3.12.
- [ ] Stage R within the granted ceiling, runs counted per §3.3.
- [ ] Documents reviewed; hand-over recorded.
- [ ] G3: S-0 … S-7 passed with live ids recorded separately; the remaining gates recorded (G-4 … G-6, or LG-2, LG-4, LG-5); OD-1 and OD-8 shown met, or left open by your explicit decision on the items of §5.8 or §5.9; your allowance shown kept (S-0a).

---

## 16. Forward compatibility with R2, R3 and R4

| Later need | Provided by R1a | Added later without rework |
|---|---|---|
| R2 events, replies, reports | Host store with migrations; the enforcement point; `/x1/state`; epochs; attested forms naming session and revision | Events at the host; a worker socket at the executor; `reply` as an attested form |
| R2 skills | `delegate`, `propose` in the attested form; `--print-delimiter`, `--heredoc`; `context.skills` in decisions | Skills use these commands; the worker skill is authorized context |
| R3 cockpit | Authority on the host; must-understand decision documents rendered from their bytes, with the exact cutoff | The app renders and signs the same documents, `extend_deadline` included |
| R3 interactive terminal | Slots kept until termination is verified; dispatches with `deadline_at` at the enforcement point; the access record as evidence | Interactive turns as dispatches; turn evidence from the access record; signed extensions |
| R4 remote | Host store, socket, executor and enforcement links; trusted signers; decision version 1 must-understand; the authorization epoch | Decision version 2 with a host challenge; host-ordered commitments (OD-11); recovery epochs |

---

## 17. Revision 4 corrections

Each row names the governing requirement or decision, the enforcing component, a test that fails on revision 3, and the evidence that closes it. Revision 3's corrections are in `4ce7259`.

| # | Correction | Governs | Enforced by | Test failing on revision 3 | Evidence to close |
|---|---|---|---|---|---|
| C4-1 | Launcher, gateway and combination compared on one scenario; G recommended; dependent sections marked conditional | OD-10 | — (documentation) | — | §5.7 reviewed; your choice (D19) |
| C4-2 | Claude Code reaches the gateway with `ANTHROPIC_BASE_URL` only, so your claude.ai login and allowance stay in use; `ANTHROPIC_AUTH_TOKEN` and `CLAUDE_CODE_USE_GATEWAY` dropped | OD-10, R2-08 | Executor launch (D21); gateway relay | UT-DISP: revision 3's launch sets `ANTHROPIC_AUTH_TOKEN`, which outranks the login (documented) | UT-DISP; F-1 (G-1); S-0a |
| C4-3 | Every Anthropic host denied to both agent sandboxes; cloud, background and fork starts traced; only model paths relayed | OD-1 | Network policy; gateway | IT-10: under revision 3's fixture policy a nested `--cloud` request reaches a fake `claude.ai` | IT-10, F-8, S-0a, S-4 |
| C4-4 | The approved first task's exact cutoff is shown and signed; expiries kept distinct; extensions signed, with the executor's record as the one outcome | OD-12, R1a-04, OD-3 | Host, executor, gateway C5 | UT-CUTOFF: under revision 3 a first task started at 10:20 gets its full timeout from 10:20 (deadline 10:50, not 10:30) | UT-CUTOFF; L-4; S-2 |
| C4-5 | Processes left by the prior root keep the slot, for the same session too, until bounded termination confirms their exit | R1a-05 | Executor, host slot | UT-SLOT: revision 3 admits a same-session task while `draining` | UT-SLOT, IT-04 |
| C4-6 | A delegation is bound to the selection revision when it is authorized | R1a-04, R1a-07, OD-8 | Attested form (`--session`, `--revision`); host admission | UT-ATT: under revision 3 a `delegate` attested at revision n is admitted at n+1, the CLI filling in the new revision | UT-ATT, IT-07, S-1 |
| C4-7 | A lost answer to a dispatch opening is reconciled by its stable id before the slot is released or anything retried | R1a-06 | Host reconciler; enforcement point | IT-11b: revision 3 releases the slot on a lost answer while the dispatch is open at the gateway | IT-11b |
| C4-8 | Independent evidence named for launch, selection and quiescence; process quiescence needs positive executor evidence or bounded termination | R1a-05, R1a-06 | Host, executor | UT-EVIDENCE: revision 3 can take a closed dispatch with no traffic as quiescence while a tool still runs | UT-EVIDENCE, IT-04 |
| C4-9 | A new session receives only the brief and the context you list; a return reproduces its relayed history | R1a-04, R1a-A2, R1a-A3 | Decision `context`; gateway C3′, C4′ (conditional) | IT-02: under revision 3 a `CLAUDE.md` line planted by A reaches B's first request; IT-03b: a tampered transcript resumes | IT-02, IT-03b, F-1 (G-7), F-2 (G-8) |
| C4-10 | Every start begins a new authorization epoch; approvals not yet applied must be signed again | R1a-04, R1a-06, R4-08 | Host | UT-EPOCH: revision 3 applies a decision that a restored store still shows waiting | UT-EPOCH; R4 IT-4-15 |
| C4-11 | Documented facts kept apart from behaviour still to be tested on your installation; Phase F confined to a network namespace | OD-10, OD-5 | — | — | §2.3, §5.7, §11.1 |
| C4-12 | A selection commits only when `init` reports the target and the access record shows its first request admitted; a refused first request is a failed activation | R1a-04, R1a-A2, R1a-A3 | Host session authority with the access record | IT-02, IT-03: revision 3 commits on `init` alone, which the agent-writable executor relays, even when the gateway refuses the first request | IT-02, IT-03, IT-03b, L-2, L-3 |
| C4-13 | C3′ checks only content beyond the verified history; instruction content from every source rendered in full and signed; never-relayed sessions sign a transcript digest; the fresh session's id allocated with the request and signed | R1a-03, R1a-04 | Decision documents; gateway C3′, C4′ | UT-GW, IT-02: revision 3 has no context check, so a user-level `CLAUDE.md` nobody read reaches B's first request | UT-GW, UT-SIGN, IT-02, F-1, F-8 |
| C4-14 | A child is recognised only from an Agent tool call; a start keeping A's session id is refused by C4 (G-3 now an OD-1 condition) | OD-1, R1a-05 | Gateway C4 | IT-10: under revision 3's C4 a `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1` start whose prompt appears in a relayed Bash call passes as a subagent | IT-10, F-8, S-4 |
| C4-15 | One gateway listener per provider, each reachable only from its own sandbox | R2-08, OD-1 | Gateway; your policy | IT-10: under revision 3's single listener a Claude-sandbox process reaches the Codex path | IT-10, S-0a |
| C4-16 | The executor refuses to launch while a credential outranks your login; the allowance claim conditional on S-0a | OD-10 (allowance) | Executor launch | UT-DISP: revision 3 sets `ANTHROPIC_AUTH_TOKEN` at every launch and never checks which credential Claude Code will use | UT-DISP, S-0a |
| C4-17 | Extensions: `refused` only on positive evidence, otherwise unknown with the ceiling raised; one at a time; sent extensions survive a restart; superseded approvals keep their cutoff; restored stores retire superseded decisions | OD-12, R1a-06 | Host, executor | UT-CUTOFF, UT-EPOCH: revision 3 has no extension mechanism in R1a (R3's unsigned extension is reported failed whenever the old deadline passes first) and no epoch | UT-CUTOFF, UT-EPOCH |
| C4-18 | Dispatch retries repeat every recheck under a new id with the recorded deadline; staleness checked before the slot; leftovers ended from the deadline at the latest; context flags denied in `claude_args`; per-candidate run allocations; phase gates moved to the phases that build what they test | R1a-04, R1a-06, OD-5 | Host, executor | IT-11b, UT-ATT, UT-SLOT, UT-DISP | IT-11b, UT-ATT, UT-SLOT, UT-DISP, §10, §11.1 |
| C4-19 | Process quiescence named as open in every candidate | R1a-05 | — | — | §5.7, §5.8, §6.7 |

---

## 18. Revision history

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-11-28 | Initial plan for review (`85d557d`). |
| 2 | 2026-11-29 | Host-side authority; signed decisions; outcome classes; v1 per OD-2; R1 re-test first; run definition (`b55a739`). |
| 3 | 2026-11-30 | (`4ce7259`) Your nine operator decisions. A provider gateway under your control prevents unauthorized creation and switches and attests the selected thread, with feasibility gates and named residuals. Recovery by gateway evidence. One canonical deadline. Must-understand decision documents with the full brief. v1 retention answers. Runs recounted. Gates separated. |
| 4 | 2026-12-04 | Your three decisions of 2026-12-04. The launcher, the gateway and their combination compared on one scenario, G recommended, your choice pending, dependent sections conditional. The gateway rewired so that your claude.ai login stays in use. Every Anthropic host denied to both agent sandboxes. A signed exact cutoff for the approved first task, with signed extensions and one outcome. Slots kept while leftovers run. Delegations bound to the selection revision. Dispatch openings reconciled by id. Independent evidence named. Authorized context and history checked. A new authorization epoch at every start. §17 lists the corrections. |
