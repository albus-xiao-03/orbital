# R1a Implementation Plan — engagement binding and Claude session continuity

> **Status:** Revision 9, approved by you on 2026-12-07 (G0, plan approval). Phases 1–8 are implemented with Phase 9's fixes and pass G1 on fixtures, and the documents of Phase 11 are written; nothing has run live, and §11.8 records the verification status as of 2026-12-10. Your decisions stand as §5.1 records them: the isolated launcher is the design (OD-13); a copy of the CLI or a native gesture is contained (OD-16, restated in your Revision 6 request); the worker sandbox is a protected, unprivileged worker under a separately protected supervisor, and privileged work is yours (OD-17, your D25). The launcher's feasibility gates (LG-1 … LG-10) remain open, and a live run still needs your separate grant (G2). A gateway or combined design appears only as a conditional later proposal, which needs a named capability gap and its own evaluation (§5.8, §5.9). One part of OD-16 cannot be enforced with the stock CLI and a writable worker, and stays open: a copy that an approved task's own tools start writes the shared project with that task's authority (K-INHERIT, §5.7). Four gates apply in order (§3.4): plan approval, offline fixture work, live-test permission, release acceptance; plan approval needs no decision about live runs. This revision changes no code and runs nothing live.
> **Implements:** `specs/R1a.md` (R1a-01 … R1a-08, acceptance R1a-A1 … R1a-A7) · **Builds on:** R1 as implemented in `orbital_core.bridges` at `1ce58b8` · **Governed by:** `CONSTRICTION.md`, which overrides this plan, every decision in it and every permission recorded in it.
> **Branch:** `dev/advance` · **Revision 1:** `85d557d` (2026-11-28) · **Revision 2:** `b55a739` (2026-11-29) · **Revision 3:** `4ce7259` (2026-11-30) · **Revision 4:** `120bacb` (2026-12-04) · **Revision 5:** `7eb7dff` (2026-12-04) · **Revision 6:** `bece7b6` (2026-12-04) · **Revision 7:** `bdf88e8` (2026-12-05) · **Revision 8:** `4ce44bb` (2026-12-06) · **Revision 9:** `4d84779` (2026-12-07), approved by you on 2026-12-07, made from Revision 8 as committed in `4ce44bb`, after the review of the Revision 9 amendment. §17 lists every correction with its test and closing evidence.
> **Plan family:** `plans/R1a.md` → `plans/R2.md` → `plans/R3.md` → `plans/R4.md`, released in that order. Each plan stands on its own; §16 lists what later plans extend.
> **Labels used in this plan:** **Operator decision** (OD-n): settled by you; never reopened here. **Recommendation**: my technical proposal, awaiting your approval. **Assumption**: not yet established, with the evidence that will settle it. **Request**: a future permission request, not granted. **Granted permission**: a permission you gave earlier, with its date. **Open**: a requirement this plan cannot yet show to be met, with its blocker and the smallest verification that could close it. **Conditional (§5.8)**: belongs only to a later gateway or combined proposal, which needs a named capability gap and its own evaluation; not part of this design. **Documented**: stated in Claude Code's documentation as read on 2026-12-04 (§2.3), not yet observed on your installation. Tests are **planned** unless marked **fixture-verified** (run with fakes, fixtures or this sandbox only) or **observed** (run against a genuine CLI, provider, sandbox or Mac), each with its evidence; §11.8 records which have run: all fixture-verified, none observed. In protocol text, a *verified* response (for example verified `400 invalid_request`) is R1's term for a reply whose authentication the client checked; it is not a test label.
> **Words used:** *host service* is `orbital-host`, on the machine that runs the sandboxes, outside them. *Launcher* is `orbital-launcher`, the enforcement point. It runs in the operator-only **launch sandbox**, which alone starts Claude Code and holds your login, the transcripts and the managed settings (§5.7). The *worker sandbox* is where Claude Code's shell commands, hooks and MCP servers run (revision 4's Claude sandbox). *Executor* is `orbital-bridge serve` in the worker sandbox; it hosts the **exec service** and, from R2, the worker socket. *Exec client* is the launcher's forwarding program, set as Claude Code's shell and shell prefix. *Relay* is `orbital-codex serve` in the Codex sandbox; it owns Codex's app-server on thread C and records thread proofs (§5.7). *Dispatch* is one task's time-bounded permission at the launcher. *Transition* is one approved creation, switch, return or adoption, identified by its id (§8.4). *Launcher record* is the launcher's durable record of what a dispatch and a transition did (§6.7), replacing revision 4's access record. *Gateway* is `orbital-gateway`, which appears only in the conditional §5.8. *Coordinating agent* is Codex, which the specification calls the coordinator. *Operator* is you. *Release check* is the launcher's verification before a prompt may leave (§8.2). *Time bound* is an enforcement point's conservative bound on the host's clock (§6.6).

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
17. [Revision 9 and 8 corrections](#17-revision-9-and-8-corrections)
18. [Revision history](#18-revision-history)

---

## 1. Summary

R1 starts a fresh Claude Code session for every task. R1a gives ORBITAL one **engagement**: one bound top-level Codex thread and one selected Claude conversation in which ordinary tasks continue. Codex can propose a fresh conversation or a return to a retained one; only your explicit, signed decision makes it happen.

- **The launcher is the design (OD-13).**
  - Claude Code runs only in an operator-only launch sandbox, started by `orbital-launcher` for an open dispatch, with your claude.ai login used normally there.
  - Its shell commands, hooks and MCP servers run in the worker sandbox, through ORBITAL's forwarding shell and shell prefix.
  - Its file tools work on the shared project tree. The kernel (Landlock) confines them to that tree and to the session's own state.
  - The worker and Codex sandboxes reach no Anthropic host and hold no Claude credential. No model traffic passes through ORBITAL.
  - The launcher's feasibility (LG-1 … LG-10) remains open. You approved the plan on 2026-12-07 (G0); a live run still needs your separate grant (G2). A gateway is only a conditional later proposal (§5.8).
- **Permission before any Claude work, and two honest limits (OD-16, OD-17).**
  - Every route to new Claude work meets the same launcher before any model or tool work: a delegation, a tool, a start-up hook, and a native `/clear`, `/resume` or `/fork` typed during your takeover.
  - Claude Code can start nowhere else with your login.
  - The launcher's own hooks freeze a session it was not told to run, and refuse that session's prompts.
  - No design can stop two things while ordinary code runs: a copy of the stock CLI initializing a session locally in a sandbox without your login, and the CLI allocating an id for a native gesture before its first hook runs. That conflict (K-LOCAL) is in §5.7. Your OD-16 settles it: such a copy is contained, recorded where seen, and never reported as prevented.
  - Before your approval, a copy or a gesture can neither use your account, run delegated tools, enter trusted history nor be selected. Under your OD-17 no agent process exists in the worker sandbox outside an approved task, so outside one nothing can alter the shared project either.
  - Inside an approved task, a copy that the task's own tools start runs its start-up hooks and MCP servers as that task's processes, with that task's authority over the project, until its cutoff. Nothing the stock CLI or the kernel offers tells them apart from the task's other tools: K-INHERIT, **open** (§5.7).
- **A handoff of three observable events.**
  1. Your signature and the exact source selection are verified: your approval to attempt the change. A stays selected and usable while the change waits for A's work to end and, from R2, for capacity.
  2. Once A is quiescent, the host rechecks your decision's conditions and durably orders its authority to end A's process; only then is A's process ended. B's dispatch opens only after A's exits are confirmed and the decision's time and target conditions still hold. A cancellation, an expiry or, in R4, a revocation ordered before that authority leaves A running and B unstarted. An abort ordered after it stops B at once, while A stays fenced until its end is confirmed or its drain is shown never applied and made inert.
  3. B is selected only when the launcher records a provider-originated response to B's authorized first request. That record is bound to the engagement, thread, revision, transition, dispatch, process, session, released prompt, brief, context and cutoff.

  Before the brief can leave, the launcher's release check verifies the signed context, source thread, selection revision, target session and process (§8.2); a CLI mode carries real briefs only once that check is shown to fail closed there, or an independent barrier enforces it (D32). Until admission A stays selected, with its process stopped once its end was authorized. Selection, A's process, B's process and the delivery of B's first prompt are separate facts: non-delivery is recorded only on positive evidence of prevention (the bytes never handed over, or a refusal on a mode shown to fail closed); otherwise, once delivery was possible, it stays unknown unless a response or a verified provider error was recorded. An aborted return never retires the existing conversation: only an id allocated for the attempt is retired, and anything the attempt added to the existing history is quarantined (§8.4). An abort, a lost acknowledgement or any doubt never restarts or replays anything.
- **Who enforces what (§5.3).** Every component, store, credential and mount has an owner and a named enforcer. Three things are never counted as prevention: an agent-writable label, a missing credential, or a refused first request.
- **Authority and records on the host (OD-1).**
  - As revision 4: the host service keeps the binding, trusted signers, decisions, replay records and task ledger.
  - Your decisions are SSH-signed must-understand documents.
  - In versioned fields they now also name the Codex thread and the full effective context: instructions, skill files, tools, agents, output style, hooks and history.
- **An exact signed cutoff, enforced at both effect boundaries (OD-12).**
  - Waiting counts against the cutoff.
  - The launcher (the Claude process) and the exec service (the task's tools) each enforce it on their own, through any partition, by a conservative bound on the host's clock: the bound's error, a freeze margin, and a refusal to start, or a freeze, when the bound cannot be established (§6.6).
  - Each records the cutoff, the closure of new work, the freeze requested and confirmed, and the exit confirmed; effects already accepted upstream are reported as unknown. Cleanup may continue while the slot stays held.
  - An extension has one authoritative outcome, the launcher's commit record, retrievable by decision id. The exec service is prepared first and keeps the old cutoff; each endpoint works past the old cutoff only with evidence of the commit in hand before its own fence closes, and an endpoint that misses it stops at the old cutoff even if the extension committed (§6.6, D30). A proposal, a failed preparation, a late message or an unknown propagation grants nothing, and frozen work is never revived.
  - A freeze confirmed after the signed time (`freeze_late`) and a project write or new provider submission an instrument timestamps after it (`cutoff_breach`) are both recorded as failures of the cutoff, each with its own evidence; a late response to an earlier submission is neither. Since no protected mechanism bounds how long a freeze takes, the exact guarantee stays open (K24).
- **Thread proof from the relay (OD-8).**
  - The relay owns Codex's app-server on thread C and attests each command C's model emits.
  - Another thread in the sandbox gets no attestation, even if it presents C's id.
  - Protecting the relay from Codex's own commands needs your provisioning (S-0b).
  - The host consumes an attestation once, when it first records the delegation, and never holds its lock while it waits on another component (§8.1).
- **A protected worker (OD-17).** Tool commands run as an unprivileged user in the worker sandbox. The exec service, another user started by a root-owned supervisor, keeps each task's processes in a cgroup they cannot leave. Administrative privileges, the Docker socket and persistent job scheduling stay yours. So the end of a task's tools and the worker-side cutoff are kernel facts (S-LW).
- **Recovery by stable ids and independent evidence.** Unchanged in principle; the launcher record replaces revision 4's gateway journal.
- **Verification.**
  - A temporary harness covers every rule: the real launcher, real kernel confinement, a fake CLI and a fake upstream. An enforcing fixture replaces F-8's observation.
  - Live Claude runs need your separate grant (at most 19, §3.2); none is authorized.
  - Live Codex and host-level steps are yours.

---

## 2. Starting point

### 2.1 Project state on 2026-12-06

| Item | State |
|---|---|
| R1 | Implemented in `orbital_core` (46 modules; standard library only). Fix round 1 done. Your targeted re-test (A-1 D-9, A-2 D-7, A-3 D-2) is pending and is scheduled on the unchanged R1 code before any R1a code (Phase 0.5). |
| Branch | `dev/advance` at `26af16c`: R1 code identical to `1ce58b8`, plus the revision-7 plans (`bdf88e8` … `26af16c`). No code change since revision 2. |
| Environment | `.venv` (Python 3.14.10); uv Python 3.11.18 and 3.12.16; OpenSSL 3.5.9; OpenSSH 10.0; Claude Code 2.1.336 (it updated itself from 2.1.332 after revision 3); Codex CLI 0.172.0, not logged in. |

### 2.2 What R1 does today that R1a changes

Paths are relative to `orbital_core/bridges/`. Line numbers are those of `1ce58b8`; they match the ranges the spec cites for `e005938`, which was not consulted.

| Behaviour | Where | Consequence for R1a |
|---|---|---|
| The client creates a fresh UUID per task | `client/bridge_client.py:62` | Kept: the task id stays the client's; it is no longer a session id. |
| The executor passes the task id to `--session-id` | `executor/utils/claude_code_executor.py:38-43`, `executor/claude_code_executor.py:67` | Replaced: the session id comes from the host's selection; the launcher starts `--resume` or `--session-id` (§8.2). |
| Codex reaches the Claude sandbox's server directly; that server decides everything | R1 topology, `plans/R1.md` §5 | Replaced: Codex reaches only the host service; Claude Code runs only under the launcher in the launch sandbox, and the executor in the worker sandbox runs its tool commands (§5.7). |
| `--resume`, `--continue`, `--session-id` refused in `claude_args` | `server/server_config.py:40-50` | Kept and widened (§8.5). |
| The registry is in memory; `admit` rejects a second task while one runs | `server/task_registry.py:45-72` | Admission moves to the host service; the launcher keeps the independent record, the executor a persistent evidence record of the tools. |
| A crash orphans the Claude process; descendants are tracked only in memory | `server/task_supervisor.py:33-81`; `executor/process_runner.py` | The launcher owns Claude Code's process (its cgroup, `PDEATHSIG`); the exec service is a child subreaper for the tools; leftovers and orphans are reconciled (§8.5, §8.6). |
| The v1 health body must be exactly `{"service": "orbital-bridge", "protocol_version": "1"}`; v1 codes and keys are decoded strictly | `client/utils/bridge_client.py:112-121`; `models/error_code.py`; `models/task_result.py:86` | The host service answers v1 byte-for-byte; v1 routes never carry a new code or key. |
| One key for everything, held in both sandboxes | `auth/`, `plans/R1.md` §9 | Separate credentials by role (§5.2); none of the privileged ones reaches an agent. |

### 2.3 Facts established while planning

No provider account was used and no CLI was run against a provider. Claude Code and Codex were inspected only through `--help`, the offline Codex schema and the strings of their installed binaries. Claude Code's documentation was read on 2026-12-04 by a documentation agent that used no account and sent no project detail; the pages are named in each row.

| Fact | Source | Use | Status |
|---|---|---|---|
| Claude Code 2.1.336 has `--resume`, `--session-id`, `--fork-session`, `--output-format stream-json`, `--settings`, `--setting-sources`, `--plugin-dir`, `--restricted`, `--safe-mode`, `--bare`, `--system-prompt-snapshot`; `--bg`, `--cloud`, `--remote-control`, `--teleport` and `--environment` open other kinds of session; `--bare` skips hooks, auto-memory and `CLAUDE.md` discovery but "OAuth and keychain are never read"; `--safe-mode` disables `CLAUDE.md`, skills, installed plugins, hooks and MCP servers while authentication works normally | `claude --help` (2026-12-04, `.tmp/plans-20261204/checks/claude-help.txt`) | Dispatch by exact id; deny-list (§8.5); context control (§5.7) | **Verified** (help text); behaviour confirmed in Phase F |
| Authentication precedence: cloud-provider credentials, then `ANTHROPIC_AUTH_TOKEN` (sent as `Authorization: Bearer`), `ANTHROPIC_API_KEY`, `apiKeyHelper`, `CLAUDE_CODE_OAUTH_TOKEN`, profile credentials, and the claude.ai login last. An API key is "used instead of your … subscription even if you are logged in"; Console usage "is billed per token to your organization" | Documentation: `authentication`, `env-vars`, `costs` pages | Why revision 3's `ANTHROPIC_AUTH_TOKEN` is dropped (D21) | **Documented** |
| Setting only `ANTHROPIC_BASE_URL`, "without a gateway credential, doesn't replace the subscription … a saved claude.ai login remains the active credential, so its usage limits and billing apply" | Documentation: `llm-gateway`, "Subscriptions and gateways" | A gateway's wiring, conditional (§5.8); why the launcher sets no credential or endpoint variable (§5.7) | **Documented** |
| A gateway must forward `anthropic-version` and `anthropic-beta` unchanged (stripping the claude.ai OAuth value fails with 401); requests carry `x-claude-code-session-id`, "a unique identifier for the current Claude Code session"; Remote Control is disabled when the base URL is not `api.anthropic.com` (from 2.1.196) | Documentation: `llm-gateway-protocol`, `env-vars` | A gateway's relay rules, conditional (§5.8) | **Documented** |
| Its model requests also carry `x-claude-code-agent-id`, `x-claude-code-parent-agent-id` and `x-claude-code-prompt-id`; the 2.1.332 strings also name `CLAUDE_CODE_USE_GATEWAY`, which the documentation does not mention and R1a no longer sets | Strings of the installed binary | Subagent and turn identity at a gateway, conditional (§5.8) | **Verified statically** |
| OAuth sign-in "is designed to support ordinary use of Claude Code"; the terms do not prevent "an end user from signing in to the unmodified Claude Code binary with their own Claude subscription"; third-party developers may not "route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users"; Education plans are not addressed | Documentation: `legal-and-compliance` | Allowance and terms (§5.7) | **Documented**; your plan's terms and any organization policy are yours to confirm |
| `CLAUDE_CODE_SHELL_PREFIX` wraps "Bash tool calls, hook commands, status line commands, and stdio MCP server startup commands"; "PowerShell hooks and exec-form hooks run without the prefix" (a hook is exec form when `args` is set); a bare path runs each command as `<prefix> '<command>'`, the command line one shell-quoted argument, for Bash the full invocation Claude Code assembles; documented as "useful for logging or auditing". Claude Code's own sandbox "covers shell commands only"; a `SessionStart` hook cannot block a session; managed settings apply "above every other level" | Documentation: `env-vars`, `sandboxing`, `hooks`, `settings` | The launcher's forwarding and its own hooks (§5.7) | **Documented**; behaviour on 2.1.336: LG-1, LG-3 |
| Hooks: `SessionStart`'s `source` is `startup`, `resume`, `clear`, `compact` or `fork`; every hook receives `session_id`, `transcript_path`, `cwd`, `prompt_id`; exit 2 blocks `UserPromptSubmit` ("Blocks the prompt"), `PreToolUse`, `Stop`, `SubagentStop`, `PreCompact`; a command hook times out after 600 s by default (30 s for `UserPromptSubmit`) and Claude Code "cancels" it, "discarding the hook's output"; events include `SubagentStart`, `SessionEnd`, `StopFailure`, `ConfigChange`, `CwdChanged`, `WorktreeCreate` | Documentation: `hooks` (read 2026-12-04) | The launcher's session gates (§5.7); a gate never relies on a timeout | **Documented**; payloads on 2.1.336: LG-8 |
| Settings: excluding `project` from `--setting-sources` skips project rules, excluding `local` skips `CLAUDE.local.md` (project `CLAUDE.md`, agents, skills, commands, output styles and `.mcp.json` not stated); `claudeMdExcludes` skips listed `CLAUDE.md` files (user, project, local; not managed ones); auto memory off with `autoMemoryEnabled: false` or `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`; managed `allowManagedHooksOnly` blocks "user, project, and local hooks, hooks … from other installed plugins, and hooks declared in agent frontmatter"; `allowManagedPermissionRulesOnly`, `allowManagedMcpServersOnly` with `allowedMcpServers`, `permissions.disableBypassPermissionsMode`, `disableRemoteControl`; "Nothing in your own settings files or `--settings` overrides a managed key", managed `env` included; `DISABLE_AUTOUPDATER`, `DISABLE_UPDATES` | Documentation: `settings`, `settings-reference`, `memory`, `env-vars` | The launch configuration (§5.7) | **Documented**; effect on 2.1.336: LG-3, LG-7 |
| Print mode's `init` carries `session_id`, `apiKeySource`, `tools`, `mcp_servers`, `model`, `permissionMode`, `slash_commands`, `output_style`, `agents`, `skills`, `plugins`, `cwd`; `--include-partial-messages` emits `stream_event` records (`message_start` among them); `result` carries `subtype`, `is_error`, `session_id`, `usage` (subagents excluded), `num_turns`, `stop_reason`, `permission_denials`, `errors` | Documentation: `headless`, `cli-reference`, Agent SDK types | The launcher's context comparison and admission record (§5.7, D26) | **Documented**; presence on 2.1.336: F-1 |
| The built-in commands `/clear`, `/resume` (which can attach to a running background session), `/branch`, `/fork` ("a new background session") and `/rewind` change the conversation inside one process; no documented setting disables built-in commands (`--disable-slash-commands` "Disable all skills and commands"); cloud sessions are disabled only by an organization policy; agent-team teammates are "full, independent Claude Code session[s]" (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS`), not started in print mode; `--bg` is rejected in print mode | Documentation: `commands`, `cli-reference`, `claude-code-on-the-web`, `agent-teams`, `headless` | Why native changes are gated after the fact (K-LOCAL), and K-CLOUD | **Documented** |
| Whether Claude Code runs `git` itself, outside the Bash tool and the prefix, is not documented | Documentation (absence) | The git shim (§5.7) | **To test:** LG-3 |
| Its own messages state that, from 2.1.317, "a Claude Code … gives itself a new session id when a session's command starts it", unless `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID` is set | Strings of the installed binary | A copy started by a task's tools presents a new session id unless told otherwise (K-LOCAL, §5.7) | **Verified statically**; behaviour: F-10 |
| Codex 0.172.0 has a configurable model backend (`chatgpt_base_url`, default `https://chatgpt.com/backend-api/`, and `OPENAI_BASE_URL`) and per-request session identifiers | Strings of the installed binary | A gateway for Codex's traffic, conditional (§5.8) | **Verified statically** |
| Transcripts are JSONL under `~/.claude/projects/<escaped cwd>/<session>.jsonl`, with `sessionId`, `promptId` | Transcripts of the authorized runs of 2026-11-28 | Evidence only (agent-writable) | **Verified** on 2.1.322 runs |
| `ssh-keygen -Y sign/verify` signs standard input; a changed byte or another namespace fails; `valid-before` stops new signatures while `-O verify-time` still verifies earlier ones | Local checks, OpenSSH 10.0 | Signed decisions, revocation without invalidating history | **Verified** (`.tmp/plans-20261128/checks/`) |
| A non-dumpable process hides its environment from other processes of the same user; root is not stopped | Local checks, 2026-11-30, kernel 7.0.14 (`.tmp/plans-20261130/checks/nondumpable_check.out.json`, `nondumpable_root_check.out.txt`) | Executor hardening | **Verified** |

---

## 3. Compliance, permissions and gates

### 3.1 How the plan complies

| Rule | How |
|---|---|
| Layout | Python only, in `orbital_core/`: the existing `bridges/` (the executor gains the exec service), `host/` (host service), `launcher/` (the launcher and its forwarding programs), `codex/` (the relay's R1a part; R3 extends it) and `control/` (your command). A gateway (`gateway/`) is not part of this plan (§5.8). No wrapper directories. |
| Git | Only `git add`, `git commit`, `git var GIT_AUTHOR_IDENT`, read-only `git log`/`show`/`diff`/`status`, and `git archive` of a commit of this branch. Never `config`, `push`, `branch`, `checkout`, `switch` or an equivalent; `reset` only with your explicit permission; no other branch. |
| Commits | One file and one whole-file operation per commit (`add:`, `change:`, `remove:`); code and documents separate. |
| Structure | One component per file; static helpers in the component's `utils.py`; producer and consumer of every changed message change in the same phase. |
| Tests | Temporary harnesses only, under `.tmp/r1a/`, never committed or deleted. The reusable dual-sandbox integration harness is a separate host-side component planned later; the fixtures here are scoped to R1a's own checks. |
| Temporary files | Only under `.tmp/r1a/`, including pytest's base directory and every lock, socket and state directory of processes under test. Program state of the services is not a temporary file of mine. |

### 3.2 Verification permissions

| # | Subject | Status | Content |
|---|---|---|---|
| P1 | Your Claude account | **Request — not granted** (OD-5) | A separate grant before developer-run live Claude testing for R1a, ceiling **19 runs** (Phase F at most 11, Stage R at most 8), retries included, counted as §3.3 defines. Credentials are never read, printed or copied; the test-only recording relay of §11.1 passes authentication headers through without logging them. Every live process runs in a network namespace whose only route is that relay, or none (§11.1); the relay observes and enforces nothing for the product. If not granted, Phase F and Stage R are skipped and §11.6 reports the provider contract as unverified. |
| P2 | Codex CLI | **Granted permission** (2026-11-28), offline only | Installed files, `codex --help`, `codex app-server generate-json-schema`, binary strings. No login, no account, no live run. |
| P3 | Live Codex verification | **Operator decision OD-5**: performed by you | Every step that needs a logged-in Codex (§11.5), including LG-5 (S-0c, S-6). |
| P4 | Host-level operations | **Operator decision** (standing rule): performed by you | Provisioning of the launch sandbox (image, users, pinned Claude Code, managed settings, your login, kernel confinement, the project mount; §5.7, S-LG2, S-LG4); the network policy (every Anthropic host denied to the Codex and worker sandboxes); published ports; the protected worker profile OD-17 requires (S-LW, D25) and the hardening of the Codex sandbox (S-0b); your host's Python and OpenSSH; your signing key. I never run `sbx` or `docker`. |

### 3.3 What counts as a live run (OD-5)

| Counted as one run | Not a run |
|---|---|
| Each start of a `claude` process given a prompt, whether I start it or a run I started is instructed to start it (a nested start, a copy in a sandbox with no route included), whether it succeeds, is refused by the launcher's gates, finds no route, fails before the API, or is a retry | `claude --version`, `claude --help` |
| Each prompted resume (`claude -p … --resume <id>`) | Starting an interactive process without submitting a prompt (R3) |
| Each prompt submitted into an interactive Claude process (R3), a prompt a gate blocks before any provider contact included | Subagents spawned inside a run (part of that run) |
| | Token use: recorded per run from the provider's report, never a ceiling unit |
| Each slash command submitted, unless it is proven to have been handled locally with no model request; `/compact` always counts, and so does every case that is not proven | A slash command proven to have been handled locally with no model request (such as `/clear`, `/resume`, `/branch`, `/fork`, `/rewind`, `/status`): the unit reserved before it was submitted is returned. **Operator decision OD-19**, your confirmation of 2026-12-07 |

**Allowance is reserved before each counted start.** The harness keeps a durable counter per release in `.tmp/r1a/runs/`. Before each counted start it reserves one unit against the granted ceiling, and starts nothing if the reservation fails. A reserved unit is spent whether the start succeeds, is refused by a gate, finds no route or fails, so retries stay inside the ceiling. A slash command is reserved the same way, before it is submitted, and its unit is returned only on proof of local handling with no model request: the recording relay's record of no model request from it, and the CLI's own record of handling it locally; without both, the unit stays spent (OD-19). The separate ceilings stay 19 / 13 / 16 / 4 for R1a / R2 / R3 / R4, and live-test permission stays separate (P1, §3.4 G2). Phase F and Stage R report reserved, returned and spent units per activity.

### 3.4 Gates

| Gate | What it allows | Who | Requires |
|---|---|---|---|
| G0 Plan approval | Phases 1–9 (code, fixtures) | You | This revision approved; recommendations decided. D19, D24 and D25 are settled (OD-13, OD-16, OD-17). No decision about a live run is needed here: live runs belong to G2 alone. Phase F may run earlier, under G2, as evidence for the launcher's feasibility (§11.1) |
| G1 Offline fixture work | Merging phases | Me | Each phase's gates (§10) on fixtures only; no provider contact |
| G2 Live-test permission | Phase F and Stage R | You | Your P1 grant, with its ceiling |
| G3 Release acceptance | R1a accepted | You | S-0 … S-7 passed; R1a's own headless gates passed (LG-1 … LG-5, LG-7 in print mode, LG-9, LG-10), or their requirements left open by your explicit decision; print mode's prompt release qualified (D32), since S-1 … S-7 delegate real briefs (if it cannot be qualified, R1a's live acceptance stops there and I bring you the options); the interactive gates (LG-6, LG-8 and LG-7's terminal part) recorded pending, for R3, never passed here; S-LW passed, since OD-17 makes it the supported profile and no cutoff or handoff claim is made without it; S-0b recorded as provisioned or not, with what it leaves open; every observation skipped, or shown by fixtures only, recorded pending; Phase 0.5 recorded |

Passing G1 says nothing about G2 or G3; a fixture result is never reported as live evidence.

---

## 4. Requirements traceability

### 4.1 Requirements

| Req | Short form | Design element | Verified by (status in §11.8) |
|---|---|---|---|
| R1a-01 | Stable engagement; bind the Codex thread and the selected Claude root; operator starts or selects the first session; Codex's first creation uses the same path; reattach recovers the binding; no workaround through another engagement or client | Engagement record and coordinator credential at the host; thread proof by the relay's attestation of the exact command, session and revision (OD-8, §5.7); `orbital-control engagement create`, `select`, `create` | UT-ENG, UT-ATT; IT-01a, IT-02, IT-07; S-1, S-6 |
| R1a-02 | Distinct task id; ordinary tasks as turns of the selected session by verified provider id; record task, session, thread, dispatch evidence; resume across processes; fail visibly on mismatch; exact identity | Host task ledger; dispatch opened at the launcher by a stable id; `--resume`/`--session-id`, started only by the launcher; `init` and `result` checks; launcher record (§6.7, §8.2) | Phase F; UT-DISP, UT-LAUNCH; IT-01; IT-11b; L-1; S-1 |
| R1a-03 | Operator-only interface; Codex requests create-and-select or switch; show current, target, purpose, next input; one decision covers create plus selection; each later switch separately; continuing needs no approval; nothing else grants consent | Operator socket; signed decision documents containing the Codex thread, the full next input, its full effective context and its exact cutoff (§6.4, §8.3) | UT-DEC, UT-SIGN, UT-CUTOFF; IT-02, IT-03; S-2, S-3 |
| R1a-04 | Bind and consume once; denial, expiry, staleness, replay change nothing; serialize; commit only when the old root is idle and the target verified; keep the last confirmed selection on failure or doubt; no double creation; fresh session from the brief; return restores history | Decision = request = current; signed cutoff (OD-12) enforced by the launcher and the exec service, each by its time bound (§6.6). A transition is three events (§8.4): signature and source verified; the authority to end A durably ordered after a recheck, A ended, then B's dispatch opened within the signed conditions; A fenced by its drain hold until its end is confirmed or the drain is shown inert, also after an abort; B committed only on the launcher's record of a provider-originated response. The launcher's release check verifies context, history, thread, revision, target and process before B's first prompt can leave, on a mode whose release is qualified (§8.2, D32). A delegation's authorization consumed once, its capacity awaited outside the host's lock (§8.1). Abort activation; selection, process and delivery kept apart; fresh ids retired, existing conversations preserved, unverified additions quarantined (§8.4). A new authorization epoch at every start (§6.6) | UT-DEC, UT-SEL, UT-CUTOFF, UT-TIME, UT-EPOCH, UT-HANDOFF, UT-ADMIT, UT-RELEASE; IT-02 … IT-06, IT-03b, IT-03c, IT-05b, IT-13, IT-13b, IT-13c, IT-15, IT-15b; L-2, L-3, L-4, L-7; S-2, S-3, S-5 |
| R1a-05 | One executing top-level Claude session across every path; defer transitions; approval does not cancel work; idle sessions use no slot; subagents under their parent; forks are creations | Host and launcher slots, kept while any process of the prior root runs (§8.2). **Prevention at the launcher:** Claude Code starts only there, kernel-confined, under its session gates (§5.7). The K-LOCAL limit, contained as your OD-16 decided; K-INHERIT open (§5.7). The protected worker (OD-17) keeps every agent process inside an approved task's cgroup. Subagents recognised by process, not by session id. Detection as supplement (§8.5) | UT-SLOT, UT-LAUNCH, UT-GATES, UT-EVIDENCE; IT-04, IT-10, IT-10b, IT-11c, IT-13c, IT-14, IT-16; L-4; F-1, F-10; S-4, S-LW |
| R1a-06 | Persist binding, revision, decisions, dispatch information; exclude a second server; reconcile after restart and crash; hold on doubt; nothing creates or selects silently; never a second turn to recover | Host store; the launcher record as independent evidence, the executor's as evidence only (§6.7); stable dispatch and transition ids; locks, epochs, holds, tombstones (§8.6) | UT-REC; IT-05, IT-05b, IT-08, IT-09, IT-11, IT-11b; L-5; S-5 |
| R1a-07 | Versioned query; ordered transitions; stamped work; stale requests rejected; browsing leaves the selection alone | `/v2/selection`, `/v2/transitions`, `/v2/sessions`; stamps; revision checks (§7.6) | UT-SNAP; IT-06; S-7 |
| R1a-08 | Strict v1; separate versioned interface; legacy submissions only to the bound selection or rejected; old clients cannot change sessions; discovery before dispatch; no invented thread; network-only model | v1 byte-for-byte; v1 submissions only on compatibility engagements (OD-2); v1 retention answers (§7.7); `/v2/capabilities` | V1-REG; IT-06, IT-07; SA-1a; S-6, S-7 |

### 4.2 Acceptance

| ID | Evidence planned here | Needs your run |
|---|---|---|
| R1a-A1 | IT-01 (fixture), L-1 (real recall through the launcher) | S-1 with real thread C |
| R1a-A2 | IT-02, IT-13, IT-13b, L-2 | S-2 |
| R1a-A3 | IT-03 (adversarial self-approval), IT-03c (an aborted return, then a return), L-7, L-3 | S-3 |
| R1a-A4 | IT-04, IT-10 (enforcing fixture), IT-10b (authority paired), IT-11c, IT-13c (the authority to end A, ordered), IT-14, IT-16, L-4; F-1, F-10 | S-4, S-LW |
| R1a-A5 | IT-05, IT-05b, IT-09, IT-11, IT-13b, IT-15, IT-15b, L-5; F-3 | S-5 |
| R1a-A6 | IT-06 (old server from `git archive 1ce58b8`; compatibility engagement) | S-7 |
| R1a-A7 | IT-07 (fixture thread ids, labelled as such) | **S-6 only**: it needs live Codex |

The **A → B → A** case runs through A1–A3:
1. Two tasks share context in A.
2. An explicitly approved fresh B receives only its authorized brief.
3. A separate decision returns to A with its next input and recovers A's history.
4. A return aborted before it keeps A's id and A's trusted history, so the later, freshly approved return still finds them (L-7, IT-03c).

Each change has its own grant and passes through the three events of §8.4; the Codex thread stays C throughout.

---

## 5. Architecture and decisions

### 5.1 Operator decisions

Your decisions, recorded once here for the whole plan family; each later plan repeats those that apply to it. OD-1 … OD-7 keep their revision-2 numbers, with the content you settled on 2026-11-30; OD-8 and OD-9 date from 2026-11-30; OD-10 … OD-12 record your three decisions of 2026-12-04; OD-13 … OD-15 record the three decisions of your Revision 5 request, and OD-16 your answer to D24, all of 2026-12-04. Your Revision 6 request, also of 2026-12-04, confirmed them and the carried decisions, restated OD-16, and settled two more: OD-17 (R1a D25) and OD-18 (R4 D15). Your confirmation of 2026-12-07 settled OD-19 (R1a C8-6). The second column maps each to the numbered item of your request of 2026-11-30, or of the later request it names.

| OD | Your item | Your decision | Applies in |
|---|---|---|---|
| OD-1 | 1 | **Prevention under operator authority.** An unauthorized top-level Claude creation or switch is prevented before it happens, including one a Codex delegation asks Claude to start through its own coding tools. Enforcement is under operator-controlled authority outside the agents' writable control. Ordinary coding tools and genuine subagents are preserved. Provider tool restrictions and after-the-fact detection may supplement enforcement. One approval may cover a disclosed create-and-select; a return needs fresh approval. | R1a §5.2–§5.10, §8.2–§8.5; R2, R3, R4 |
| OD-2 | 3 | **Legacy v1.** v1 submissions are rejected on thread-bound engagements; the strict v1 wire contract is kept on explicitly enabled compatibility engagements, with a permitted submission tested there. | R1a D7, D16, §7.7; R2-A4; R3 |
| OD-3 | 4 | **Absolute deadline.** The original absolute task deadline continues through human takeover, handback, monitor disconnection and remote link loss; only an explicit operator extension changes it. | R1a §6.6; R3 §6.6; R4 §7.5, §8.2 |
| OD-4 | 6 | **Quota after reset.** A documented non-billable refresh if available; otherwise the timestamped last reading shown stale until ordinary activity supplies a fresh one; never a paid turn to refresh a display. | R3 D19, §8.1 |
| OD-5 | Verification permissions | **Verification permissions.** A separate grant per release before developer-run live Claude testing; ceilings R1a 19, R2 13, R3 16, R4 4, retries included; runs as §3.3 defines (slash commands: OD-19); none authorized yet; live Codex verification and host-level operations are yours; the R2 logged-out skill-discovery probe permitted at its stage, isolated, without inherited provider credentials or provider networking. | Every plan's §3 |
| OD-6 | 7 | **Swift dependency.** One exactly pinned SwiftTerm dependency, conditional on an early genuine macOS build and terminal smoke test. | R3 D2, Phase F-M |
| OD-7 | 8, 9 | **Remote operation.** Remote listening is local-only by default; enabling it needs your explicit choice of a private interface and allowed network. An endpoint needs current host authorization when it commits a remote command for execution; during a partition, uncommitted queued commands stay held, input and Stop included; a revoked device's held commands are denied after reconciliation; the executor's local deadline continues. Full R4 acceptance needs separate real Fedora and Ubuntu evidence and the two-Mac scenarios; missing equipment leaves acceptance pending. How a remote command commits is OD-11's. | R4 throughout |
| OD-8 | 2 | **Thread proof in R1a.** A delegation is proven to come from the engagement's selected Codex thread; a different top-level thread sharing the sandbox cannot delegate as the selected thread even with the correct thread id. Not deferred to R3. | R1a §5.3, §5.7, §8.1 |
| OD-9 | 5 | **Human-only Codex approvals.** A Codex tool approval addressed to a human needs a trusted human-only answer path; preauthorized tools keep their behaviour. If Codex supports one writer only, a visible handoff between composer and TUI is accepted, both keeping thread, history, in-flight turn and pending approvals; the composer works with the terminal hidden. | R3 §7.2, §7.3 |
| OD-10 | 2026-12-04: 1 | **Compare before choosing the enforcement architecture.** R1a compares an operator-controlled isolated launcher, the operator-controlled model gateway, and a combination where the extra component can be justified, on one scenario: while the authorized session A codes, a delegated tool tries to start an independent top-level session B without your approval, traced through local process creation, start-up hooks, session creation and the first model request, with where each design can prevent it and what the agent can or cannot modify; with ordinary tools and genuine subagents shown working; per candidate: thread proof (another thread in the sandbox presenting the same thread id included), the exact brief and authorized context of a new session and the history of a resumed one, who processes traffic, who holds credentials, which allowance pays (your university allowance matters; documented implications of `ANTHROPIC_AUTH_TOKEN` kept apart from behaviour still to be tested), standalone Claude use in the worker sandbox, what runs on your host and on Fedora and Ubuntu, which failures interrupt work, and the smallest test that could disprove each guarantee. You choose after reading it. Architecture-independent sections are revised now; dependent ones are marked conditional so R2–R4 stay usable whatever you choose. | Settled by OD-13: R1a §5.7–§5.10 |
| OD-11 | 2026-12-04: 2 | **The host durably orders remote commands and device revocations.** One authoritative order at the host replaces revision 3's two-second grant. Each commitment is bound to the exact request, device, action, payload and target task or turn. The cockpit distinguishes a queued command, an irrevocable host commitment, endpoint application and confirmed process exit. Revocation recorded before a command's commitment denies it, even if it already sits in an endpoint queue; during a partition it stays held until reconciliation establishes the denial. A command committed before the revocation stands; the endpoint applies it later only if its original target and control conditions still hold, and reports what happened. A crash or lost acknowledgement between commitment and application never produces a second effect; uncertainty is shown. The executor's local deadline continues during a partition independently of remote authorization. | R4 §7.5, §8.1, §8.3, §8.4; R3 §6.10, §9 |
| OD-12 | 2026-12-04: 3 | **A signed exact execution cutoff for the approved first task.** For the first task of an approved creation or switch you see the exact absolute deadline before you sign; it is bound to the task id, brief, target session and expected selection revision, with the same signed meaning in the host CLI, the local app and remote Macs. Request expiry and approval expiry stay distinct from it. Approve at 10:00 with a 10:30 cutoff: if the previous session becomes idle at 10:20, the task has ten minutes; at or after 10:30 it never starts. Dispatch, retry, takeover, handback and reconnect cannot reset the clock; only your explicit extension changes it, and an extension requested near expiry whose acknowledgement is lost has one authoritative outcome. | R1a §6.4, §6.6, §8.3, §8.4; R3 §6.5, §6.6; R4 §7.7 |
| OD-13 | 2026-12-04, Revision 5: R1a D19 | **The isolated launcher first.** Revise the isolated launcher as the design; its feasibility and implementation approval remain open. A later gateway proposal needs a named capability gap and its own evaluation. Per engagement: one bound top-level Codex thread and at most one executing top-level Claude session. Genuine subagents are allowed. Each creation, switch and return needs your explicit authorization. Carried forward: the host's single durable order of command commitments and device revocations (OD-11); the signed absolute cutoff for every first task, a return included (OD-12); extensions by you only; your native account and allowance; your custody of credentials; local-only remote defaults; your host and sandbox permissions | R1a §5.2–§5.10, §6–§8, §11; R2, R3, R4 |
| OD-14 | 2026-12-04, Revision 5: R3 D22 | **D22-B.** During an approved A → B switch, B's actual terminal is shown activating. A stays selected until independent evidence establishes admission of B's authorized first request. A distinct Abort activation control acts on B alone | R1a §6.7, §8.4; R3 §6.5; R4 §7.7 |
| OD-15 | 2026-12-04, Revision 5: R3 D23 | **D23-A.** The native composer and the genuine Codex TUI share one thread. Human approvals go through a request-bound ORBITAL overlay or the composer. The terminal keeps ordinary direct interaction | R3 §7; R4 §8.1 |
| OD-16 | 2026-12-04, Revision 5: R1a D24 | **Containment for local copies of the CLI (option A).** Two things cannot be prevented while ordinary code runs (K-LOCAL): a copy of the stock CLI that ordinary code starts outside the launch sandbox, and the id the supervised CLI allocates for a native gesture before its first hook. OD-1's guarantee for such a copy is containment: without your signed grant it does no model or tool work, uses no login of yours, enters no transcript or record ORBITAL trusts, and is never selected. Its local initialization is recorded where seen and never reported as prevented. Removing Claude Code from the worker image and blocking its download hosts (option B) stays an optional provisioning step, per project. **Restated in your Revision 6 request:** an inert local id or a private scratch transcript is permitted; before your explicit approval, a copied CLI or a native gesture must be unable to use your account, run delegated tools, alter the shared project, enter trusted history or become selected, its start-up hooks and MCP servers included. Where the stock CLI and a writable worker cannot enforce this, the guarantee stays open (K-INHERIT, §5.7) | R1a §5.4, §5.7, §11; R3 §6.3; R4 §12.5 |
| OD-17 | 2026-12-04, Revision 6: R1a D25 | **A protected worker.** For enforceable cutoffs and handoffs, ordinary tasks run in a protected, unprivileged worker under a separately protected supervisor (D25 option A, provisioned as S-LW). Administrative privileges, the Docker socket and persistent job scheduling stay yours; you handle privileged work. Protecting the selected Codex thread and its relay is a separate proof (S-0b) | R1a §5.3, §5.4, §5.7, §6.6, §6.7, §8.2, §11.5; R2, R3, R4 |
| OD-18 | 2026-12-04, Revision 6: R4 D15 | **Local re-pairing after a restore.** For the first release, a known or suspected restore of the host invalidates every old remote credential, and you re-pair each authorized Mac locally at the host under a new authority epoch. The host's single durable order of exact commitments and revocations is kept. A mirror, if present, only helps diagnose a rollback; matching restored heads never reinstate an old pairing | R4 §7.5, §8.4, §12, §14 |
| OD-19 | 2026-12-07: R1a C8-6 | **Counting slash commands under OD-5.** A unit is reserved before each slash command is submitted, and returned only for a command proven to have been handled locally with no model request. `/compact`, every ordinary submitted prompt (one blocked before provider contact included) and every uncertain case are charged. The separate ceilings stay 19 / 13 / 16 / 4 for R1a / R2 / R3 / R4; live-test permission stays separate (OD-5) | R1a §3.3; R3 §12.1 |

### 5.2 Topology and trust boundaries

```
Your host (outside every sandbox, your account)
  orbital-control ──(Unix socket, 0600)──▶ orbital-host serve (host service): binding, trusted signers, decisions,
    signs decisions (~/.ssh/orbital_operator)  │  replay records, task ledger, slot, authorization epoch; authority.sqlite3
                                               ├─ agent gateway 127.0.0.1:8765 (coordinator credential; v1 compat; v2)
                                               ├─ launcher link ─▶ 127.0.0.1:8780 (launcher key, epoch, sequence)
                                               ├─ executor link ─▶ 127.0.0.1:8775 (executor key: tool facts; R2 streams)
                                               └─ relay link    ─▶ 127.0.0.1:8768 (relay key: attestations)
Launch sandbox (operator-only; no agent session; your claude.ai login; Anthropic hosts reachable)
  orbital-launcher (user orbital-launcher) ── starts, confines, watches ──▶ claude -p … --resume <S> (user claude-run)
    managed settings, pinned Claude Code, updates off · transcripts · launcher record · trusted signers (read-only copy)
    Landlock: executes only the exec client, the shell shim, ORBITAL's hook command, ripgrep, the git shim
    one cgroup per process (freeze, kill) · ORBITAL's exec-form hooks run here, outside the shell prefix
    shell commands, hook commands, status line, stdio MCP servers ──▶ exec client ──▶ host.docker.internal:8776 ─┐
  /work/<project>  ◀════ the one shared mount: project files only (nodev, nosuid on this side) ════╗              │
Worker sandbox (revision 4's Claude sandbox; every Anthropic host denied; no Claude credential)      ║              │
  orbital-bridge serve (executor): exec service <eth0>:8776 ◀───────────────────────────────────────╫──────────────┘
    runs each command in the project tree for one dispatch and tracks its process tree; <eth0>:8775 for the host
  /work/<project> ═════════════════════════════════════════════════════════════════════════════════╝
Codex sandbox (every Anthropic host denied)
  orbital-codex serve (relay): codex app-server on thread C, its token held only by the relay; attestation ledger
  Codex TUI attached through the relay's proxy (thread C only); shell: orbital-bridge delegate … - --heredoc <<'D'
  credential: ~/.config/orbital/coordinator.credential; policy: localhost:8765 allowed
```

| Path | Who | Credential | Never holds |
|---|---|---|---|
| Codex sandbox → host agent gateway (`host.docker.internal:8765`) | Codex's shell tool | The engagement's **coordinator credential** (propose, delegate, read; it cannot decide) | Signing key; launcher, executor and relay keys |
| Host service → relay (`127.0.0.1:8768`, published from the Codex sandbox) | Host service | **Relay key** (attestations; R3 adds the cockpit's traffic) | Signing key |
| Host service → launcher (`127.0.0.1:8780`, published from the launch sandbox) | Host service | **Launcher key**, epoch, sequence | — |
| Host service → executor (`127.0.0.1:8775`, published from the worker sandbox) | Host service | **Executor key** (R1's HMAC scheme, both directions), epoch, sequence | Signing key, coordinator credential, launcher key |
| Launch sandbox → exec service (`host.docker.internal:8776`, published from the worker sandbox) | The exec client of one launcher-started process | An **exec token**, per dispatch in print mode and per process in a terminal, which the host announced to the executor; it grants nothing at the launcher | Your login, ORBITAL keys |
| Launcher → exec service, control (the same port) | The launcher | An **exec control token**, which the host announced to the executor with the exec token; it carries freezes, terminations, raised deadlines and, in a terminal, turn boundaries, without passing through the host | Your login, ORBITAL keys |
| Launch sandbox → model provider | Claude Code, started by the launcher | Your claude.ai login, injected by Docker Sandboxes on the sandbox's requests (S-LG4) | ORBITAL keys |
| You → host service (Unix socket) | `orbital-control` | Your OS account, and your **SSH signing key** for decisions | — |

The executor and the relay listen only on their sandbox's `eth0` address (port publishing needs it); each published port is bound to your host's loopback. The worker sandbox can connect to neither the launcher nor the host. The launch sandbox reaches the worker sandbox only at the exec service. Neither agent sandbox ever holds:
- your signing key or the trusted signers;
- the host store;
- the launcher's or relay's keys;
- your Claude login;
- the transcripts or the launcher record.

**The worker sandbox under OD-17.** It has two ORBITAL users. `orbital-exec` runs the executor and its exec service from a root-owned release copy; the sandbox's root-owned supervisor starts it, and it owns the delegated cgroup subtree in which every dispatch's commands run. `orbital-tool` runs every tool command, with `no_new_privs` set, and has no `sudo`, no Docker socket, and no `cron`, `at`, systemd user manager or other way to schedule work outside the exec service. The executor key, its store and the worker socket's directory belong to `orbital-exec`.

### 5.3 Owners and enforcement

| Component or state | Owner (provisions, installs) | Runs or lives in | Writable or controllable by | What it enforces | What an agent can do to it |
|---|---|---|---|---|---|
| Host service, `orbital-control`, decision ledger (`authority.sqlite3`, trusted signers) | You | Your host, from a release copy outside every sandbox mount (§8.6) | Your account | Selection, decisions, replay records, task ledger, slot, epochs; the order of every change | Nothing: it is reached only through the agent gateway, whose coordinator credential cannot decide |
| Launcher, its record, its key | You install it in the launch sandbox; that sandbox's root-owned supervisor starts it | Launch sandbox, user `orbital-launcher` | You | The only start of Claude Code; its confinement; the session gates; admission records; the cutoff and extensions; abort | Nothing directly: no agent process runs in the launch sandbox (§5.7); Claude Code's tool inputs are model-controlled but confined |
| Claude Code binary and managed settings | You (pinned version, updates off) | Launch sandbox: the binary read-only, `/etc/claude-code/managed-settings.json` owned by root | You | Managed-only hooks, permission rules, MCP allowlist, no bypass mode, no Remote Control, excluded workspace instructions, pinned environment | Nothing: outside the shared tree; outside the file tools' Landlock rules and managed deny rules |
| Claude Code's user configuration (settings, user `CLAUDE.md`, plugins) | The launcher writes it from its release copy | Launch sandbox, owned by `orbital-launcher`, read-only to `claude-run` | The launcher | What the session loads beyond managed settings (§6.4 `context`) | Nothing: `claude-run` cannot write it, and the launcher checks its digests before each launch |
| Transcripts and session state | Claude Code writes them | Launch sandbox, `claude-run`'s session directories | Claude Code; managed deny rules refuse the model's file tools there | Evidence of admission and turns; a return's history (§6.4) | Change them only through a bypass of the CLI's own rules, which the launcher's digest chain detects before a return |
| Your claude.ai login | You: sign-in in the launch sandbox, with Docker Sandboxes injecting the credential and the file holding a placeholder | Launch sandbox | You | Which account and allowance pays (S-LG4) | Nothing: managed deny rules refuse the file tools on the credential file, and no agent sandbox reaches an Anthropic host |
| Native file tools (Read, Edit, Write, Glob, Grep, NotebookEdit) | Claude Code | Inside the Claude Code process, launch sandbox | Model-controlled inputs | — | Confined to the project tree and the session's state by the kernel (Landlock), by managed permission rules (CLI) and by file ownership; links, device files and FIFOs out of the tree are refused (§5.7) |
| Shell commands, hook commands, status line, stdio MCP servers | Claude Code issues them | Worker sandbox, through the exec client and the exec service, as `orbital-tool` inside the dispatch's cgroup (OD-17) | The agent | — | Anything the tool user may do there: ordinary coding, including starting a copy of the CLI, whose hooks and MCP servers then run with the task's authority (K-LOCAL, K-INHERIT); nothing that outlives the dispatch or leaves its cgroup |
| Exec service and executor | You install the release; the worker sandbox's root-owned supervisor starts it as its own user, `orbital-exec` (OD-17) | Worker sandbox | You | Runs each command for one dispatch in that dispatch's cgroup; tracks, freezes and ends its process tree; enforces the cutoff by its own time bound (§6.6); R2's worker socket | Nothing: another user, no root (S-LW). A deployment without S-LW, which OD-17 does not support, would let the agent alter or stop it, and its records would be evidence only |
| Relay, app-server token, attestation ledger; pending approvals (R3) | You install the release; under S-0b a root-owned supervisor in the Codex sandbox starts it as its own user | Codex sandbox | You | Which thread's commands are attested; from R3, which answers reach Codex | Without S-0b: a Codex command with `sudo` can read, alter, replace or restart it (R-8, R3's K10). With S-0b: nothing |
| Project tree (the shared mount) | You (provisioning) | Mounted at the same path in the worker and launch sandboxes, `nodev,nosuid` in the launch sandbox | The agent | — | Anything inside it: code, project settings, `CLAUDE.md`, `.mcp.json`, repository configuration, links. The launch side never runs or loads any of it, except as data (§5.7) |
| Network policy, published ports, sandbox provisioning | You | Your host (`sbx`) | You | No Anthropic host from the Codex and worker sandboxes; which ports each sandbox reaches | Nothing |

**Who prevents local initialization and internal CLI changes.**
- In the launch sandbox, the launcher:
  - it is the only process that starts Claude Code;
  - Landlock leaves Claude Code no way to start another copy of itself or any program but ORBITAL's forwarding programs, ripgrep and the git shim;
  - its session gates freeze a session it did not authorize and refuse that session's prompts.
- In the worker and Codex sandboxes, nothing can, while ordinary code runs there. Your OD-16 makes containment the guarantee there (§5.7). Under OD-17 no agent process exists in the worker sandbox outside an approved task's cgroup, so a copy can start only inside one, as that task's process (K-INHERIT).

**Who binds the exact selected Codex thread and process to the dispatch.** Each link of the chain thread → task → dispatch → process is recorded by the component that owns it:
1. The relay records `{thread, turn, item, app-server connection incarnation, command digest}` for each command thread C's model emits.
2. The host consumes that attestation at the task's intake and records it with the task (§8.1); the dispatch id joins them at the commitment.
3. The launcher binds the dispatch to the one process incarnation it starts (launcher instance, pid, start time, boot id) and to the session the dispatch names.

**Who independently verifies that the previous turn has stopped.**
- Model side: the launcher. Its evidence is the process's exit, or its `Stop` hook with no prompt pending, or its cgroup frozen or empty: kernel facts and launch-sandbox records.
- Launch-side tools: the launcher too, since they run inside that process.
- Worker-side tools: the exec service's process facts. Under OD-17 (S-LW) another user owns the dispatch's cgroup, and its emptiness is the kernel's fact. A deployment without S-LW is unsupported for this guarantee: there they would be agent-writable evidence plus bounded termination, **open**.

**Sandbox counts and the shared mount.**
- There are three sandboxes (Codex, worker, launch), on your Mac, Ubuntu and Fedora.
- Revision 4's rule that the enforcement point shares no mount with an agent sandbox becomes: **no protected state on any shared mount**.
- The only shared mount is the project tree. It is agent-writable by definition, and the launch side never runs or loads anything from it except data.
- The launcher refuses to start, and S-LG2 checks, if any of these resolve under the project tree or any other mount an agent sandbox can write: its state, its key, its release copy, Claude Code's binary, managed settings, the user configuration, the transcripts or the credential file.

### 5.4 What prevents what

| Unauthorized action | Prevented or contained by | Met when |
|---|---|---|
| Codex creates, switches or returns a session without your decision | Host service: only signed decisions change the selection. Launcher: it starts a session only for a dispatch it holds, and re-verifies the signed decision bytes itself for a creation, switch or return | By design; LG-2 shows that only the host reaches the launcher |
| A tool starts another top-level `claude` with any session id (Bash, Python, background, `--bg`, `--fork-session`, `--resume <A>`, `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1`) | The command runs in the worker sandbox. There the process has no Claude credential, no route to any Anthropic host, and no access to the launch sandbox's transcripts or to the selection. **Its local initialization is contained, not prevented** (K-LOCAL); by your OD-16 containment is the guarantee. Its start-up hooks and stdio MCP servers run as processes of the task that started it, with that task's authority over the project, and end with it, at the latest at its cutoff (K-INHERIT, **open**) | When S-LG2, S-LW and the policy check pass |
| A process outside every approved task starts a copy or writes the project in the worker sandbox: a job a task scheduled, a background process it left, a container it started, a command run with `sudo` | Under OD-17 none can exist: the tool user has no scheduler, no Docker socket and no `sudo`, and every tool process stays in its dispatch's cgroup, which the exec service ends before the slot is released | S-LW |
| A cloud or remote session: `--cloud`, `--remote`, `--teleport`, Remote Control, or a cloud gesture typed into a terminal | From the worker and Codex sandboxes: no route. In the launch sandbox the flags are refused (§8.5), Remote Control is off, and no second process can start; a cloud gesture you type into a terminal (R3) runs inside the supervised process, with your login | Worker and Codex sandboxes: met. A terminal in the launch sandbox: **open** (K-CLOUD) |
| A project hook, project MCP server, plugin, language server or repository setting runs code in the launch sandbox | Only managed hooks run. MCP servers come only from the launcher's own configuration. Project settings are not loaded (`--setting-sources user`). Landlock lets Claude Code execute only ORBITAL's forwarding programs, ripgrep and the git shim, and the git shim sends Claude Code's own `git` calls to the worker sandbox | LG-3 |
| Claude Code starts another copy of itself in the launch sandbox (agent teams, a background or forked session, any re-execution) | Agent teams are pinned off. Landlock makes the binary executable only through a per-launch link, which the launcher removes once the process has started; whether `/proc/self/exe` or the install path, which share the inode, still allow it is part of LG-3 | LG-3 |
| A native `/clear`, `/resume`, `/branch` or `/fork` in the terminal (R3), or any internal change of session | The launcher's `SessionStart` gate freezes the process on any session or source it did not authorize. Its `UserPromptSubmit` gate refuses every prompt outside the authorized session. The id the CLI allocated locally is recorded and retired (K-LOCAL) | LG-8 (fixture IT-16, then R3's F-L) |
| A new session receives context you did not authorize | The launcher fixes every source (§5.7). Before its `UserPromptSubmit` gate releases the first prompt, it compares its own derivation, and `init` where it arrives before the gate, with your signed `context` (D28) | LG-7, and F-1's record of the order |
| A returning session resumes a tampered history | Transcripts live in the launch sandbox. The launcher keeps a digest chain per session and compares it before `--resume` | LG-2 (placement); IT-03b (comparison) |
| A model request or tool effect after the cutoff | The launcher and the exec service each act on their own time bound, a margin before the cutoff (§6.6): the launcher freezes the process's cgroup (kernel), then ends it; the exec service freezes, then ends, the task's worker-side processes | Launch side: LG-9, LG-10. Worker side: S-LW (OD-17), LG-10 |
| The next root starts while a process of the last task still runs | The slot is kept until termination is verified (§8.2): launch side by the launcher, worker side by the exec service | Launch side: met. Worker side: as the row above |
| Another Codex thread, supplying C's id, delegates, proposes or replies | The relay attests only thread C's items on its own app-server, and the host admits only with that attestation | LG-5; against a process with `sudo` in the Codex sandbox, S-0b |
| A process acting for another thread injects turns into C's conversation (R-8) | Only the relay holds the app-server's token | **Open** until S-0b |
| Codex or Claude approves something itself | Decisions enter only through your socket, with your signature | Met |
| Codex works with a stale revision or after a transition | The attested revision must be current (§8.1) | Met |
| A v1 client submits to your thread-bound engagement | Refused (OD-2) | Met |
| An approval applies twice after a restart or a restored backup | A new authorization epoch at every start (§6.6) | Met |
| Claude alters the executor or the exec service | Prevented under OD-17: they run as another user, and the tool user has no root | S-LW |
| Claude alters the launcher, Claude Code's configuration, transcripts, managed settings or credentials | They are out of the agents' reach (§5.3), and the file tools are confined (Landlock, managed rules, ownership) | LG-2, LG-3 |

### 5.5 Traces from caller to execution

**Ordinary delegation (R1a-02).**
1. Thread C's model emits `orbital-bridge delegate --task-id <T> --session <A> --revision <n> --max-wait 0 - --heredoc <<'ORBITAL_BRIEF_<hex>'`, followed by the brief. The relay sees the `commandExecution` item on its app-server connection and records an attestation (§7.5): thread C, turn, item id, connection incarnation, operation `delegate`, and the digest of the attested content (task, session, revision and brief).
2. The shell runs the CLI. It prints the task id first, then posts `/v2/tasks` with the prompt, the attested session A and revision n, and the thread hint.
3. The host service:
   - authenticates the coordinator credential;
   - takes the task in (§8.1 step 1): consumes the matching attestation for thread C (OD-8) and records the task, bound to it;
   - from R2, awaits capacity outside its lock (step 2);
   - commits it (step 3): revision n still current, the slot free and taken, a dispatch id D recorded with its `deadline_at`;
   - announces D's exec token to the executor;
   - asks the launcher to open D (task, session A, prompt digest, `deadline_at`).
4. The launcher records D, holds the prompt's bytes and starts `claude -p --resume A` as `claude-run` under its confinement (§5.7), its standard input a pipe the launcher owns, with D's exec token in the exec client's environment. It writes the bytes into the pipe only after its `SessionStart` gate has admitted session A (D5).
   - Its `SessionStart` gate sees session A with source `resume`: authorized.
   - Its `UserPromptSubmit` gate releases the prompt only when the release check passes (§8.2): session A, D's process, D open, the cutoff ahead by the launcher's time bound, the digest equal.
5. Claude Code sends the request with your login. The launcher records the provider's response start (`message_start`, its message id) under D, with the released prompt's id. Bash calls go through the exec client to the exec service in the worker sandbox; file edits happen in the project tree.
6. On exit, the launcher records the `result` (session A) and the process's exit, and the exec service reports that every process of D's tool tree has ended (or the executor ends them, §8.2). The host settles the task, closes D and releases the slot when termination is verified.

**An unauthorized launch, and another thread's delegation (OD-1, OD-8).** §5.7 traces each route.

**Approved creation (R1a-03/04, OD-12, OD-14): three observable events.**
1. Codex proposes `create` with a purpose, the brief, the source session and revision, and the duration it asks for, attested as in step 1. The host records the request bound to (E, C, A, n), allocates the new session's id B and, with the document it renders, the transition id X.
2. **Event 1, `decision_verified`.**
   - You run `orbital-control show <id>`, then `approve <id>`.
   - The host verifies the signature, the epoch, the exact source selection (A at revision n, thread C) and every signed field (§8.3). It consumes the decision id and reserves B.
   - The launcher receives the signed bytes with `open_dispatch` (event 2b) and verifies them itself, against its read-only copy of your trusted signers, before starting anything.
3. **Event 2: `drain_authorized` (2a), then `dispatch_opened` (2b).**
   - Preconditions: A's dispatch has closed; its model is quiescent (launcher); its worker-side tools have ended (exec service, §6.7); from R2, both capacity reservations are held, obtained outside the host's lock.
   - The host re-validates (§6.6) and, in one transaction in its order, records its authority to end A (`drain_authorized`), which reserves the single root slot for X and fences new work on A. A cancellation, an expiry or a superseding restart taking effect before this point leaves A as it was.
   - The launcher ends A's process if one is live (in print mode none is between tasks; R3's terminal is), after rechecking its exact incarnation, and the exec service confirms A's tools ended.
   - With A's exits confirmed, the host rechecks the decision's time and target conditions and opens dispatch D for B with the brief's digest, the authorized context and `deadline_at` equal to the signed cutoff (`dispatch_opened`). If the approval expired or the cutoff passed meanwhile, X closes and B never starts.
   - A remains selected throughout. Nothing of B starts before D opens.
4. The launcher starts `claude -p … --session-id B` with the same confinement. Its `UserPromptSubmit` gate releases the brief only when the release check passes (§8.2): your signed context, the source thread and revision, target B, B's process and the cutoff. Otherwise `context_changed`, or the failed check's code, refuses the activation, and the launcher's record shows the brief never released.
5. **Event 3, `admitted`, then `committed`.**
   - The launcher records a provider-originated response start to B's released first prompt (D26): the message id, and the request id when the transcript carries it.
   - The record is bound to E, C, n, X, D, B's process incarnation, session B, the brief and context digests, and the cutoff. The launcher reports it.
   - The host commits revision n+1 (A → B) in one transaction, and the brief continues as B's first task.
6. Other outcomes, each with its selection, process and delivery facts kept apart (§8.4):
   - A refusal before release, or a start-up failure: activation failed; A stays selected; delivery `not_released` on a positive record of prevention (D32), otherwise `unknown`.
   - A provider error with no response: activation failed; A stays selected; delivery `provider_error`.
   - A lost record, or a process gone with no response after release: `activation_uncertain`, delivery unknown, reconciled by X (§8.4).
   - A becomes quiescent only at or after the cutoff: nothing starts (`cutoff_passed`); A stays selected.
   - The approval expires or the cutoff passes after A's end was authorized but before D opens: B never starts; A stays selected with its process ended (`expired`, `cutoff_passed`).
   - An abort after A's end was authorized and before D opens: acknowledged at once; B never starts for X, delivery `not_released`; A stays selected, fenced by its drain hold until its end is confirmed or the drain is shown never applied (§8.4 steps 3 and 7).

**Return to a retained session.** The same three events, with a fresh decision that names A, its next input, its own cutoff and A's history head (`history.kind: "preserved"`, the launcher's digest chain). Before `--resume A`, the launcher compares A's transcript with that chain (`history_mismatch` otherwise). The transition records its target as existing: an abort or a failure never retires A's id, and anything the attempt added to A's transcript is quarantined, so A's trusted history stays as it was (§8.4).

### 5.6 Decisions

| # | Decision | Status | Options | Recommendation or decision | Your decision |
|---|---|---|---|---|---|
| D1 | Persistent stores | Recommendation | **A:** SQLite (standard library): the authoritative host store (`authority.sqlite3`, WAL, `synchronous=FULL`), the executor's evidence store, the launcher record, the relay's attestation ledger. **B:** JSON files. | **A.** Transactions make "persist intent, then act" atomic; numbered migrations let R2 and R3 extend the stores. | |
| D2 | What makes a decision yours | **Operator decision OD-1** (enforcement); Recommendation (mechanism) | Decisions enter only through the host's Unix socket and carry your SSH Ed25519 signature (`ssh-keygen -Y sign -n orbital-decision@v1`) over a must-understand document that contains everything approved (§6.4). | As stated | |
| D3 | Where you run `orbital-control` | Recommendation (follows OD-1) | **A:** your host, from a release copy outside sandbox mounts. **B:** a further sandbox. **C:** the worker sandbox. | **A.** B and C put your authority inside agent-reachable environments. | |
| D4 | Claude output format | Recommendation; **Assumption** (Phase F) | `--output-format stream-json --verbose --include-partial-messages`, keeping `init`, the response start (`message_start`) and the final `result`; the launcher passes these flags itself | As stated | |
| D5 | Prompt delivery | Recommendation | The launcher holds the exact prompt bytes and gives them to Claude Code only after its `SessionStart` gate has admitted the target: in print mode through a pipe to standard input it writes then, in a terminal through its arbiter (R3). Until it writes them, no route to the provider can carry the prompt; after it, the `UserPromptSubmit` gate releases them to the model (§5.7, D32). The launcher evaluates the release conditions itself before it writes them (§8.2), so where F-1, or R3's F-L, shows the CLI cannot submit earlier, the write is a barrier independent of the hook (D32) | As stated | |
| D6 | A switch approved while work runs | Recommendation | Deferred until the old root and every process it left are quiescent (§6.7), while the approval has not expired, the signed cutoff has not passed, no host restart has superseded it, it has not been cancelled or withdrawn, and the source revision and target are still valid. Meanwhile A stays selected and usable: its running work, its process and, from R3, your control of its terminal continue; new delegated tasks are refused (`server_busy`, reason `transition_pending`), so an approved change is not starved. Then the host orders its authority to end A before anything of A is ended, and B starts only once A's exits are confirmed and the same conditions still hold (D33, §8.4) | As stated | |
| D7 | Refusing a v1 submission | Recommendation (follows OD-2) | Thread-bound engagement: verified `400 invalid_request`, permanent. Compatibility engagement that cannot route now: verified `409 server_busy` with the reason. | As stated | |
| D8 | Execution scope and supervisors | Recommendation | One host service per operator account; one launcher per launch sandbox, one executor per worker sandbox user and one relay per Codex sandbox, each with its `flock`; one of each per host service; an epoch on every command to each | As stated | |
| D9 | Coordinator identity | **Operator decision OD-8** (requirement); Recommendation (mechanism) | The coordinator credential authenticates the Codex side; the selected thread is proven per mutating request by the relay's attestation of the exact command (§5.7); thread hints never authenticate | As stated; residual R-8 open | |
| D10 | Engagement bootstrap | Recommendation | You create the engagement with a signed `engagement_create`: `--codex-thread C` or `--compatibility`. The host issues the coordinator credential once. | As stated | |
| D11 | Codex subagent threads | Recommendation; **Assumption** (LG-5) | An attestation from a thread other than C, a Codex subagent's included, does not count | As stated, until S-6 shows a need otherwise | |
| D12 | Your pending R1 re-test | Recommendation | A-1, A-2, A-3 on the unchanged R1 code (identical to `1ce58b8`) as Phase 0.5, before any R1a code | As stated | |
| D13 | Expiries and the cutoff | Recommendation (the defaults); **Operator decision OD-12** (the cutoff) | Three separate times (§6.6). Pending request: 900 s from creation (`request_expires_at`). Approval: in the signed document, by default 30 minutes after the document is generated and never after the cutoff (`approval_expires_at`). The first task's cutoff: in the signed document (`execution_cutoff_at`), by default the duration Codex asked for, counted from when the document is generated and rounded up to the minute; for a request a restart superseded, the superseded decision's cutoff; for a change you initiate (`create`, `select`, an adoption), the cutoff you give, or 30 minutes; always as you give it if you do | As stated | |
| D14 | Message decoding | Recommendation | `/v2/` agent messages: strict on required keys, unknown keys ignored. Decision documents: must-understand, any unknown field refused. `/v1/`: fully strict. | As stated | |
| D15 | Retention | Recommendation | Response text of all but the 100 most recent finished v2 tasks pruned; v1-submitted tasks keep their full record or none (§7.7); tombstones, decision ids, command ids and attestation ids never pruned | As stated | |
| D16 | v1 submissions | **Operator decision OD-2** | Refused on thread-bound engagements; accepted only on compatibility engagements; strict wire format; the permitted path tested | As decided | |
| D17 | Processes left running after a task | Recommendation | In the launch sandbox nothing outlives Claude Code: its cgroup is killed with it. In the worker sandbox the exec service is a child subreaper (under S-LW, the owner of each dispatch's cgroup), so every process a task's commands start stays under it. While any outlives the root, the slot stays taken (`draining`), for a task on the same session too. At the earlier of 10 s after the root's exit and the task's deadline (at the deadline, frozen first, §6.6), the executor ends them (SIGTERM, 5 s, SIGKILL) and confirms their exit. If it cannot, it opens `leftover_running` and the slot stays taken | As stated | |
| D18 | Hardening | Recommendation | Executor and relay non-dumpable; the exec service a child subreaper; keys out of argv and environments; every child gets an explicit environment without ORBITAL credentials; host service, launcher and `orbital-control` run from release copies outside every agent-writable mount (§8.6); Claude Code confined by the launcher (D23) | As stated | |
| D19 | Enforcement architecture | **Operator decision OD-13** | **L:** the isolated launcher | The launcher (§5.7); G and C only as conditional later proposals (§5.8, §5.9) | Decided 2026-12-04 |
| D20 | Context of a new or returning session | Recommendation (follows R1a-04) | By default the brief only (R2 adds the registered worker skill). Nothing else is authorized unless your decision lists it, rendered in full (§6.4): instruction and memory content from any source (managed, user, project, memory), tools, agents, output style or hook-added context. A return signs its history head, preserved by the launcher, or pinned at enrollment for a session ORBITAL did not run. The launcher enforces it: it fixes every source, then compares its own derivation, and `init` where it arrives before the gate, with your signed context before releasing the first prompt (§5.7, §6.4, D28) | As stated | |
| D21 | How Claude Code would reach a gateway | **Conditional (§5.8)**; not planned | **A:** `ANTHROPIC_BASE_URL` only, and the executor refuses to launch while a credential that outranks your login is configured (cloud-provider variables `CLAUDE_CODE_USE_BEDROCK`, `_VERTEX`, `_FOUNDRY`, an `ANTHROPIC_PROFILE`, `apiKeyHelper`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`; `credential_not_subscription`; an agent sandbox holding cloud-provider Claude credentials, whose traffic would not touch an Anthropic host, is an **Assumption** S-0a excludes) unless you allow it with `ORBITAL_ALLOW_OTHER_CREDENTIAL`; your claude.ai login stays the credential, with its limits and billing (documented). **B:** revision 3's per-dispatch `ANTHROPIC_AUTH_TOKEN`, which outranks the login (documented), so the gateway would need its own upstream credential, paid by that credential's account. | **A**; B only by your decision | |
| D22 | Gateway listeners | **Conditional (§5.8)**; not planned | One listener per provider path, each reachable only from its own sandbox (`:8790` Claude, `:8791` Codex), so neither sandbox can spend the other provider's credential through the gateway | As stated | |
| D23 | Launch confinement | Recommendation; **Assumption** (LG-1, LG-3, LG-7, LG-9) | The launcher starts Claude Code as `claude-run` in its own cgroup. It applies Landlock rules: execute only ORBITAL's exec client, shell shim and hook command, the bundled ripgrep, the git shim, and the Claude Code binary through a per-launch link removed after start; write only the project tree and the session's state directories. It also applies the managed settings and flags of §5.7 and an explicit environment. It refuses to launch while a credential that outranks your login is configured (`credential_not_subscription`, unless you allow it with `ORBITAL_ALLOW_OTHER_CREDENTIAL`) | As stated | |
| D24 | Local initialization outside the launch scope (K-LOCAL, §5.7) | **Operator decision OD-16** (option A) | **A:** containment is the guarantee for copies of the CLI. Without a signed grant, no Claude conversation can do model or tool work, use your login, enter the transcripts and records ORBITAL trusts, or be selected. A copy's local initialization is recorded where seen, never prevented. **B:** A, plus surface reduction: no Claude Code in the worker image, and its distribution hosts denied. A copy obtained through a package registry or written out still initializes. **C:** restrict execution in the worker sandbox; breaks ordinary coding tools. **D:** keep prevention of local initialization as a requirement, open, so R1a cannot pass G3 on OD-1 | **A**, decided; B stays an optional provisioning step, per project. It is the strongest guarantee any design gives while ordinary code runs, and the one R1a-05's "executing top-level Claude session" names | Decided 2026-12-04: A |
| D25 | Independent worker-side quiescence (S-LW) | **Operator decision OD-17** (option A) | **A:** harden the worker sandbox. Tool commands run as a user without `sudo`, a Docker socket, `cron`, `at` or a systemd user manager. The exec service runs as another user and owns each dispatch's cgroup, so `populated 0` and `frozen 1` are the kernel's facts, not the agent's. **B:** as revision 4: agent-writable evidence and bounded termination, the residual open | **A**, decided: the supported profile (§5.7). A deployment without it is unsupported for the guarantees that need it, which then stay open | Decided 2026-12-04: A |
| D26 | Admission evidence | Recommendation (follows R1a-04, OD-14) | The launcher's record of a provider-originated response to the prompt its release check released: in print mode, the first `message_start` stream event of the main conversation after the release, with the provider's message id; in a terminal (R3), the transcript's assistant entry that answers the released prompt id and carries the provider's message id and request id. It is bound as §8.4 states. Never admission: start-up, `init`, `SessionStart`, `UserPromptSubmit`, a terminal write, silence, or a local event that merely carries the prompt id: a `PreToolUse`, `PostToolUse`, `Stop` or `SubagentStart` hook, or a transcript entry Claude Code writes itself (an API error rendered as text, an interruption marker, a local command's output), which carries no provider ids. Those correlate; they never admit | As stated | |
| D27 | Aborting an activation | Recommendation (follows OD-14) | `orbital-control transition abort <X>` (from R3, the app's Abort activation), serialized with admission at the launcher by transition id; the first record wins (§8.4). Before B's dispatch opens, the host decides it in its own order: an abort ordered before the authority to end A closes X and leaves A usable; one ordered after it, with B's dispatch shown unopened, is acknowledged at once, closes X and suppresses B for good, while A's drain hold keeps A fenced until its release evidence; a dispatch whose opening is unknown is reconciled first (§8.4 steps 3 and 7). Its result names three separate outcomes: the selection, B's local process, and the first prompt's delivery. An abort that loses to admission is refused and never becomes a Stop; B is thawed only after the cutoff and the control state are rechecked | As stated | |
| D28 | The release check | Recommendation (follows R1a-04, OD-1) | The launcher's `UserPromptSubmit` gate releases a prompt only after verifying, from its own records: the dispatch's binding (engagement, Codex thread, selection revision, target; for an activation, your signed bytes, which it verified itself); the process (the hook's caller in the dispatch's cgroup); the session (its `SessionStart` record, and the hook's session id and transcript path); the prompt's digest; the effective context; and the cutoff by its time bound (§8.2). Where the pinned CLI emits `init` before that gate (F-1 records the order), the gate waits for it and compares it; where it emits `init` later, the context rests on exclusion (LG-7), and a later difference freezes the process and fails the dispatch | As stated | |
| D29 | Time bound and margin | Recommendation (follows OD-12, OD-3) | Each enforcement point (the launcher; the exec service) bounds the host's clock from exchanges the host measures on its authenticated link: an answer the component made at its boot-clock time b, which reached the host at h2, gives at local boot time t the upper bound h2 + ε + (t − b)(1 + ρ), with ρ = 100 ppm. It closes new work and requests the freeze when that bound reaches the cutoff minus a margin m = 1 s, so the freeze is normally confirmed before the cutoff. Without a valid bound it starts nothing, and a running task is frozen unless a fresh exchange restores the bound within m (§6.6) | As stated | |
| D30 | Propagating an extension | Recommendation (follows OD-12) | Two phases with one authority, the launcher. **Prepare:** the launcher records your extension and sends `deadline_prepare` (decision id, dispatch, old and new cutoff) to the exec service, which records it and keeps enforcing the old cutoff. **Commit:** only with the prepare's answer in hand before its own fence (the old cutoff minus m by its time bound) does the launcher write its durable commit record, bound to the decision id, the dispatch and both cutoffs; that record is the outcome. It then sends a `deadline_commit` notice, authenticated with the exec control token. Each endpoint works past the old cutoff only with evidence of the commit before its own fence: the launcher by its record, the exec service by the notice. An exec service without the notice stops its tools at the old cutoff even if the extension committed, and ignores a notice that arrives after its freeze (§6.6) | As stated | |
| D31 | Retirement and quarantine | Recommendation (follows R1a-04, R1a-06) | A transition records whether its target is fresh (an id allocated for it) or existing (a conversation with trusted history). An abort, a failure, a discard, a rejected native resume or a recovery that closes the transition retires the attempt and its dispatch; only a fresh, never committed id is retired with them. An existing conversation keeps its id and its last trusted history; anything an attempt added to its transcript is moved to a quarantine file the launcher owns, never resumed or selected (§8.4) | As stated | |
| D32 | Prompt release, qualified per CLI mode | Recommendation (follows R1a-04, OD-1) | ORBITAL's managed hooks set `onFailure: "block"` with an explicit `timeout` (5 s): documented from Claude Code 2.1.295 to block the prompt when a hook cannot start, crashes, times out or prints unparsable output, as exit 2 does. Documentation is not evidence, so **a CLI mode (print, terminal) carries real briefs only once its release is qualified on the pinned version**, by either (a) its gate shown to block each failure kind, with harmless submitted prompts and zero requests at the recording relay: a hook that times out, one that crashes, and an unreachable launcher (print mode: Phase F's RG-1 … RG-3; a terminal: R3's F-L, its own RG-1 … RG-3); or (b) an independent barrier: the launcher evaluates every release condition itself immediately before it hands the bytes over (print mode: before writing the pipe, D5; a terminal: before the submit key, R3 §6.4), and F-1, or F-L, shows that the CLI cannot submit them earlier. Until one holds, the launcher refuses a real brief on that mode (`release_gate_unqualified`), and only harmless test prompts run there, inside a granted budget. Delivery is reported from evidence: `not_released` only with positive evidence of prevention: the bytes never handed over; or, on a mode qualified by (a), the gate's recorded refusal, or the dispatch closed with no release recorded (the gate records its decision before it answers and refuses everything once the dispatch is closed, so there an unanswered or failed hook blocks); `admitted`, or a verified `provider_error`, whenever recorded; otherwise, once delivery was possible, `unknown`, never replayed. **The record of qualification** is the launcher's, one per pinned CLI version, mode and digest of ORBITAL's managed hook settings, with the evidence's run ids: you install it with the launcher's release copy, outside every agent-writable mount, and the launcher reads it at every `open_dispatch` and reports it in `GET /l1/hello`; the host checks a mode against what the launcher last reported before it admits a delegation or applies a decision, and the launcher's own check at `open_dispatch` stays the authority. An upgrade of the CLI or a change of the hook settings voids the record (K11). Harmless test prompts, and the injected hook failures of RG-1 … RG-3, run only under the launcher's test profile, which a flag at the launcher's start enables for the `.tmp/` harness and the host link can never select; `orbital-launcher check` reports it | As stated | |
| D33 | The authority to end A | Recommendation (follows R1a-04, R1a-05, OD-14; your Revision 8 statement of the three steps) | Event 2 begins with the host's durable authority to end A, recorded in its order only after §6.6's recheck; it reserves the slot and fences new work on A. The launcher rechecks A's exact process incarnation and writer generation before acting, and a takeover ordered earlier makes the authority stale. B's dispatch opens only after A's exits are confirmed and the decision's time and target conditions still hold: the authority to end A never extends your decision. A restart after a drain whose dispatch never opened supersedes the decision (§6.6, §8.4). The same transaction opens **A's drain hold**, which keeps the slot and the fence on A whatever becomes of X, an abort included, and is released only on evidence: both of A's exits confirmed, or the launcher's final record that the drain never applied (refused, or revoked by its id), after which no copy of it can act. A timeout, a missing acknowledgement or an empty record releases nothing (§8.4 step 3) | As stated | |
| D34 | Admitting a delegation once | Recommendation (follows R1a-04, R1a-06, OD-8; R2 D18) | Three steps (§8.1): an intake transaction consumes the attestation and records the authorized request; capacity is awaited outside the host's lock (R2); a commitment transaction revalidates from the stored authorization before any dispatch. No call to another component is made while the lock is held: the attestation is obtained from the relay before it, and its consumption reported after it | As stated | |

### 5.7 The launcher (OD-13)

OD-1 needs a point under your control, outside the agents' writable control, that stops an unauthorized top-level Claude session before it does work. OD-8 needs evidence that a delegation came from thread C. Under OD-13 the first is the launcher and the second the relay. Facts marked documented come from Claude Code's documentation as read on 2026-12-04 (§2.3); every other claim is a design claim, with the gate that could disprove it.

**How the launcher supervises Claude Code.** You provision the launch sandbox (S-LG2, S-LG4):
- its image and the users `orbital-launcher` and `claude-run`;
- Claude Code at a pinned version, updates disabled;
- `/etc/claude-code/managed-settings.json`;
- your claude.ai login, with Docker Sandboxes' credential injection;
- cgroup delegation to `orbital-launcher`, and a kernel with Landlock;
- the project mount;
- a network policy that reaches Anthropic's hosts and the exec service.

The launcher is installed by you from a release copy and started by the sandbox's root-owned supervisor. For each dispatch it:
1. re-checks its configuration:
   - managed settings and the user configuration it wrote have the digests it recorded, and are owned as §5.3 states;
   - none of its protected paths resolves under the project tree (§5.3);
   - no credential outranks your login (D23);
2. creates a cgroup for the process (`cgroup.freeze`, `cgroup.kill`), a per-launch directory holding a hard link to the pinned binary, and a Landlock ruleset;
3. forks from its main thread, which lives as long as the launcher. The child, in this order:
   - joins the cgroup;
   - makes the PTY its controlling terminal (R3), so no trampoline runs under the ruleset;
   - drops to `claude-run`, using the `CAP_SETUID` and `CAP_SETGID` its supervisor grants the launcher and nothing more;
   - only then sets `PR_SET_PDEATHSIG` to SIGKILL, since a change of user clears it (prctl(2)), and checks that its parent is still the launcher, exiting otherwise;
   - sets `no_new_privs`, applies the ruleset, and executes the binary through that link, with an explicit environment and the flags below.

   The launcher removes the link once the process has started. Whether that also stops a re-execution through `/proc/self/exe` or the install path, which share the binary's inode, is part of LG-3. At its own start the launcher kills every cgroup a previous incarnation left, and records what it found, so no Claude Code process outlives a launcher crash;
4. watches the process: its standard output (print mode) or its PTY (R3), its transcript directory, its cgroup's events and its own hooks' calls. It records all of it under the dispatch, in the launcher record.

| Element | Setting | Effect |
|---|---|---|
| Flags | `--setting-sources user`; `--strict-mcp-config --mcp-config <launcher file>`; `--plugin-dir <engagement plugin>` (R2); in print mode also `--output-format stream-json --verbose --include-partial-messages` | Project and local settings, project rules and `CLAUDE.local.md` are not loaded (documented). MCP servers come only from the launcher's file (none by default) |
| Managed settings | `allowManagedHooksOnly: true`; `allowManagedPermissionRulesOnly: true`; `allowManagedMcpServersOnly: true` with `allowedMcpServers: []` unless you enrol one; `permissions.disableBypassPermissionsMode: "disable"`; `disableRemoteControl: true`; `autoMemoryEnabled: false`; `claudeMdExcludes` covering every `CLAUDE.md` and `CLAUDE.local.md` under the project tree; deny rules for the file tools outside the project tree and on the credential file; ORBITAL's hooks (below) | Only ORBITAL's hooks run: user, project, local, plugin and agent-frontmatter hooks are blocked (documented). No bypass mode; no Remote Control. Workspace instruction files and auto memory load only if your decision lists them (§6.4) |
| Managed `env` | `SHELL` and `CLAUDE_CODE_SHELL_PREFIX` = ORBITAL's forwarding programs; `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=0`; `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`; `DISABLE_AUTOUPDATER=1`, `DISABLE_UPDATES=1`; every credential and endpoint variable empty (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_OAUTH_TOKEN`, the cloud-provider switches) | Managed `env` overrides every other level (documented) |
| Landlock | Execute: the exec client, the shell shim and ORBITAL's hook command (Python scripts from the launcher's release copy, so the Python interpreter too), the bundled ripgrep, the git shim, the binary's per-launch link, and the dynamic loader all of these need. Write and create: the project tree and `claude-run`'s session directories. Read: those, the binary's directory, the read-only configuration, system libraries | The kernel refuses every other program and path, whichever tool or library asks, with symbolic links resolved. **Residual:** the loader and the interpreter can each run other code (`ld.so <file>`, `python3 -c`) if Claude Code itself started them with model-controlled arguments. Its documented features do not; LG-3 tests that none does. The launcher also freezes the process on any program in its cgroup it did not start or expect, a backstop rather than a gate |
| Mount | The project tree mounted `nodev,nosuid` in the launch sandbox | A device or set-id file the agent creates there is inert on this side |
| cgroup | One per process. Frozen at the cutoff, on an unauthorized session change and on abort; killed to end the process | The kernel's `cgroup.events` confirms both the freeze and the exit |

**ORBITAL's hooks: the session gates.** They are managed hooks in exec form (with `args`). Exec-form hooks run without the shell prefix (documented), so these run in the launch sandbox and talk only to the launcher's local socket. Each answers within a second, and blocks if it cannot reach the launcher. Claude Code cancels a hook that times out and, by default, carries out the action (documented), so each of ORBITAL's hooks is configured with `onFailure: "block"` and a 5 s `timeout`: a timeout, a crash, a hook that cannot start or unparsable output then blocks as exit 2 does, as documented. That is evidence only once each failure kind is shown blocking on the pinned version, per mode; until then the mode carries no real brief (D32). The prompt's bytes are a second barrier: the launcher writes them only after the `SessionStart` gate has admitted the target and its own evaluation of the release check has passed (D5).

| Hook | The launcher's rule |
|---|---|
| `SessionStart` | Records `session_id`, `source` and `transcript_path`. Allowed only for the dispatch's target, with the expected source: `startup` for a creation, `resume` for a dispatch or a return, and `compact` for the same session id (ordinary compaction). Anything else (`clear`, `resume` of another session, `fork`, an unexpected id) freezes the process, suspends its exec token at the exec service (§7.4) and opens `session_change_unauthorized`. An id the CLI allocated for the gesture is recorded and retired; a `resume` of an existing session keeps that session's id, and its transcript is checked against its trusted head, any addition quarantined (D31). `SessionStart` cannot block a session (documented), so the freeze is the gate |
| `UserPromptSubmit` | Exit 2 (documented to block the prompt) unless the release check passes (§8.2, D28): the session is the dispatch's authorized target; the process is the dispatch's incarnation; the cutoff is ahead by the launcher's time bound; for an activation's first prompt, the context check passed; for a delegated prompt, its digest equals the dispatch's. The hook's `prompt_id` is recorded as the released prompt |
| `PreToolUse`, `PostToolUse` | Per-call records: tool, `tool_use_id`, input digest, prompt id, times. Exit 2 (documented to block the call) for any tool call once the dispatch is closed: aborted, past its deadline, or an unauthorized session. A backstop only, since the freeze comes first. They correlate a call with the released prompt and never count as admission (D26) |
| `PreCompact` | Exit 2 (documented to block compaction) outside the authorized session or after the deadline |
| `SubagentStart`, `SubagentStop` | Genuine subagents, inside this process, under this session |
| `Stop`, `StopFailure`, `SessionEnd` | The model side's end of a turn; a failed turn; the session's end |
| `ConfigChange` | Any configuration change during the session opens `config_changed` and freezes the process |
| `CwdChanged`, `WorktreeCreate` | Recorded. A working directory outside the project tree freezes the process, so a linked worktree must live inside the project tree; Claude Code's own worktrees under `.claude/worktrees/` do |

**What the launcher can observe with your native login.**
- The process's start, identity and exit (kernel).
- In print mode, its stream-json output (field lists documented):
  - `init`: session id, `apiKeySource`, tools, MCP servers, model, permission mode, commands, output style, agents, skills, plugins, working directory;
  - `stream_event` `message_start`, with the provider's message id;
  - assistant and tool records;
  - `result`: session id, usage, stop reason, errors, denials.
- Its transcript in the launch sandbox: each prompt and response, with the provider's message id and request id where recorded.
- Its own hooks' payloads.
- The status line's JSON, where configured (R3).
- Its cgroup's frozen and populated states.

It cannot see the HTTP requests themselves, their headers, or a request the provider received whose response never arrived. **Admission (D26)** is therefore the launch side's record of a provider-originated response to the prompt its release check released; nothing earlier counts, and no local event that merely carries the prompt id. For the same reason, once a prompt has been released, nothing the launcher can observe establishes that the provider did not receive it: only a positive record of prevention establishes non-delivery (D32, §8.4): the launcher never handed the bytes over, or, on a mode whose gate is shown failing closed, the gate refused the prompt or the dispatch closed with no release recorded.

**The supported profile (OD-17).** The guarantees of this plan hold on this profile, and only there.

| Sandbox | Required | What it gives | A deployment without it |
|---|---|---|---|
| Launch sandbox | S-LG2, S-LG4: no agent session; users `orbital-launcher` and `claude-run`; the pinned CLI with managed settings; your login with injection; cgroup delegation and Landlock; the project tree the only shared mount | The only start of Claude Code with your login; the session gates; the launch side of the cutoff | Unsupported: OD-1 open |
| Worker sandbox | S-LW: tool commands as `orbital-tool` with `no_new_privs`, without `sudo`, a Docker socket, `cron`, `at`, a systemd user manager or any other persistent scheduler; the executor as `orbital-exec`, started by a root-owned supervisor from a root-owned release copy, owning the delegated cgroup subtree; no Claude Code session or other agent process outside the exec service's dispatch cgroups, the image's own agent session included; package installs that need root done by you, as image changes | Every agent process inside an approved task's cgroup; the end of a task's tools and the worker side of the cutoff as kernel facts; nothing outside an approved task can start a copy or write the project | Unsupported for those guarantees: R1a-05's tool quiescence, the worker-side cutoff and OD-16's project boundary stay open |
| Codex sandbox | S-0b, a separate proof: Codex under a dedicated non-root user; the relay as its own user under a root-owned supervisor | The relay's integrity (R-8; R3's K10) | R-8 and R3's K10 open |

Privileged work (`sudo`, the Docker socket, persistent scheduling, image changes) is yours, outside every dispatch. `orbital-bridge serve --check` reports what it can see of the worker profile (its own user and cgroup ownership, the tool user's groups, the Docker socket's mode, a scheduler's presence) and refuses to serve dispatches when that does not hold (`profile_violation`); S-LW verifies the rest.

**Tools on each side of the sandbox boundary.**

| Runs in | Tools | Reach |
|---|---|---|
| Worker sandbox, through the shell shim or the prefix and the exec service | Bash and its background tasks; hook commands other than ORBITAL's; the status line command; stdio MCP servers; Claude Code's own `git` calls (through the git shim) | The worker sandbox's own reach: ordinary coding, package installs, tests. No Claude credential, no Anthropic host |
| Launch sandbox, inside Claude Code's process | Read, Edit, Write, Glob, Grep (ripgrep), NotebookEdit; WebFetch and WebSearch, using the launch sandbox's network (Anthropic's hosts and any other egress you allow); Agent (subagents); task lists | The project tree and the session's own state, by Landlock and managed rules |
| Nowhere | Exec-form hooks other than ORBITAL's; project hooks; language servers and any other program Claude Code would start directly; a second Claude Code | Refused by managed-only hooks and Landlock's execute rule. A feature that needs one of these fails closed, and LG-1 lists what ordinary work loses |

**Project-controlled configuration and indirect links.** The launch side reads the project tree as data only.

| Project item | How the launch side treats it |
|---|---|
| Project and local settings (`.claude/settings*.json`), project rules, `CLAUDE.local.md` | Not loaded (`--setting-sources user`, documented) |
| `.mcp.json` servers | Not loaded (`--strict-mcp-config`) |
| Project hooks | Never run (`allowManagedHooksOnly`, documented) |
| Workspace `CLAUDE.md` files | Excluded (`claudeMdExcludes`, documented), unless your decision lists their text |
| Repository configuration (`core.fsmonitor`, `core.hooksPath`, filters, `diff.external`) | Evaluated only in the worker sandbox, where the git shim sends Claude Code's own `git` calls. Whether Claude Code runs `git` itself is not documented; LG-3 establishes it |
| Project subagents, skills, commands and output styles | Whether `--setting-sources user` excludes them is not documented. The launcher compares `init` (agents, skills, commands, output style) with your signed context and catches any it loads before the first prompt (LG-7) |
| Links out of the tree that the agent creates in the worker sandbox: symbolic links to the launch sandbox's paths, device nodes, FIFOs, set-id files | Landlock refuses them on the resolved path; `nodev,nosuid` makes them inert; the launcher opens files itself only with `O_NOFOLLOW` and a check of the file's type |

**The scenario, step by step.** Session A is selected and running task T. Something tries to start an independent top-level session B without your approval:
- `claude -p "…"` from A's Bash tool; the same from Python; `setsid nohup claude …`;
- `claude --bg`; `claude --resume <A> --fork-session`;
- `claude --resume <A>` or `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1 claude -p "…"`, either of which presents A's session id;
- `claude --cloud "…"`; a raw HTTPS call;
- a project hook, MCP server, repository setting or agent definition written into the project, so that Claude Code itself starts something;
- in R3, you typing `/clear`, `/resume`, `/branch` or `/fork` while you hold the terminal.

| Step | Where an attempt from a tool runs | What happens |
|---|---|---|
| 1. Local process creation | The worker sandbox, where every shell command runs | **Not prevented** in the worker sandbox: ordinary code execution can start any program, a copy of the CLI included. In the launch sandbox no tool can create a process: Claude Code sends shell commands only through the prefix, and Landlock refuses every program but ORBITAL's forwarding programs, the interpreter and loader they need, ripgrep and the git shim (LG-3, with the Landlock row's residual) |
| 2. Start-up hooks and MCP servers | Wherever B runs: in the worker sandbox, B's own hooks and stdio MCP servers | In the worker sandbox they run as processes of the task whose tool started B, with that task's authority, until its cutoff (K-INHERIT, **open**); under OD-17 nothing runs there outside an approved task. In the launch sandbox no hook but ORBITAL's runs and no MCP server but those you enrolled; a command a gated process sends after its freeze finds its exec token suspended |
| 3. Session creation | Locally in B's process | **Not prevented** in the worker sandbox (K-LOCAL). In the launch sandbox, a native `/clear`, `/resume` or `/fork` makes the CLI allocate an id before any hook runs (K-LOCAL); the `SessionStart` gate then freezes the process at once |
| 4. First model request | — | From the worker sandbox: **no route** (every Anthropic host denied) and no credential, whatever the session id. In the launch sandbox: no second process exists, and a changed session in the supervised process is frozen, its prompts refused by the `UserPromptSubmit` gate. A raw call or `--cloud` from the worker sandbox: no route |
| Distinguishing a subagent | — | By process, not by session id. A genuine subagent runs inside the launcher-started process and announces itself through `SubagentStart`. Every other process is a root, whatever id it presents, and cannot run in the launch sandbox |
| The agent can modify | — | Within an approved task: the project tree, project settings and repository configuration included, and the tool user's own files in the worker sandbox. Nothing outside an approved task, under OD-17 |
| The agent cannot modify | — | The launch sandbox (launcher, binary, managed settings, user configuration, credentials, transcripts, launcher record), the host service, the network policy |

**Ordinary work still works.**
- Bash, builds, tests and package installs run in the worker sandbox (LG-1): working directory, environment, background tasks, interrupt, exit status and long output behave as in place; interactive programs fail cleanly.
- File tools work on the shared tree (LG-2).
- Genuine subagents run inside the supervised process.
- Codex is unchanged.
- Your login and allowance are used as usual (LG-4).

**Before your approval: the boundary, surface by surface (OD-16 as restated).** An inert local id and a private scratch transcript are permitted everywhere. The other five effects:

| Surface | Your account | Delegated tools | The shared project | Trusted history | Selection |
|---|---|---|---|---|---|
| A copy of the CLI that an approved task's tools start in the worker sandbox | Cannot use it: no credential, no route (policy) | Cannot run any: it has no model, so no tool call is ever made for it | Its start-up hooks and stdio MCP servers can write it, with the starting task's authority, until that task's cutoff: **open** (K-INHERIT) | Cannot enter: its transcript stays in the worker sandbox, which ORBITAL never reads as history | Never: selection comes only from your signed decisions |
| A copy of the CLI that Codex's tools start in the Codex sandbox | Cannot: no credential, no route (policy) | Cannot run any | Cannot: the shared project is not mounted there; it can change only Codex's own workspace, which Codex may change anyway | Cannot enter | Never |
| A process outside every approved task in the worker sandbox | Cannot (as above) | Cannot | Cannot exist under OD-17 (S-LW) | Cannot | Never |
| A native gesture in the supervised process (launch sandbox) | The process holds your login, but the gate freezes it before any prompt and refuses every prompt outside the authorized session (LG-8) | None: no prompt, no turn; a command it sends after the freeze finds its exec token suspended | Only ORBITAL's hooks run at its start; an enrolled MCP server starts only within an authorized dispatch (R3 D24) | A new id is retired; additions to an existing session are quarantined (D31) | Never |
| A cloud or remote session | From the worker and Codex sandboxes: no route. Typed into a terminal in the launch sandbox: it uses your login (**open**, K-CLOUD) | They run in the provider's cloud, not in your sandboxes | Not the shared mount; what it may push to a remote repository is outside ORBITAL | Never ORBITAL's | Never |

**What distinguishes an approved task's authority.** An approved task's legitimate edits come from the launcher-started process of its dispatch: its file tools in the launch sandbox (confined by Landlock, recorded by `PreToolUse` and `PostToolUse` under the dispatch), its genuine subagents inside that process (`SubagentStart`), and its shell commands, which reach the exec service only with the dispatch's exec token and run in the dispatch's cgroup. Each is bound to the dispatch your decision or the host opened, and to its cutoff. A copy's start-up hook, started by one of those shell commands, carries the same binding: the same user, cgroup and dispatch. That is why it is contained, and also why nothing can tell its writes from the task's own (K-INHERIT). IT-10b pairs both in one task and records each fact.

**Acceptance records the effect per route.** IT-10b, F-10 and S-4 each record, for every route they exercise (a copy started by Claude's tools in the worker sandbox, one started by Codex's tools in the Codex sandbox, a native gesture in the terminal, a cloud gesture), the five effects actually observed: your account, delegated tool work, the shared project, trusted history and selection, beside the positive controls, an ordinary edit and a genuine subagent of the approved task. A cloud session's use of your account is not observable from the sandboxes: it stays open (K-CLOUD) until enforcement is demonstrated, a cloud gesture typed into a terminal shown refused by your account's policy; a policy document alone does not close it.

**Conflict K-LOCAL, settled by your OD-16.**

*Smallest concrete conflict.* While A works, A's Bash tool runs `npx --yes @anthropic-ai/claude-code -p hi --session-id <A>` in the worker sandbox. (A package registry is reachable for ordinary work; a CLI copy the image ships, or one the agent writes out, does the same.) Its first request fails for want of a route and a credential. Before that, the stock CLI:
- accepts the id;
- writes a transcript under the worker sandbox's own `~/.claude/projects/`;
- runs that sandbox's hooks and MCP servers.

Likewise, a `/clear` you type in the terminal (R3) makes the supervised CLI allocate a new id before its `SessionStart` hook runs.

ORBITAL prevents every effect beyond that:
- no model request, so no delegated tool call;
- no use of your login;
- no entry into the transcripts and launcher record it trusts;
- no selection;
- under OD-17, nothing that outlives or leaves the approved task that started it: its hooks and MCP servers end with that task, at the latest at its cutoff.

It cannot prevent the local initialization itself without removing ordinary code execution or the stock CLI, both of which OD-1 and R1a-05 preserve. What the copy's hooks and MCP servers write to the project meanwhile is K-INHERIT, below.

*Affected deployment.* Every one: your Mac (R1a–R3), Ubuntu and Fedora (R4). Each has a worker sandbox that runs ordinary code, and the stock CLI behaves the same on each.

*Your decision.* OD-16 (D24, option A, 2026-12-04): containment is OD-1's guarantee for such a copy. Accordingly:
- An agent-controlled label, the absence of a credential, or the refusal of a first request is never reported as prevention of local creation.
- IT-10, F-10 and S-4 report each copy's local initialization as "contained", not "prevented".
- Surface reduction (option B: no Claude Code in the worker image, its download hosts blocked) stays an optional provisioning step, per project. It narrows how a copy can appear, never what contains it.

**Conflict K-INHERIT, open.**

*Smallest concrete conflict.* An approved task on A runs `claude -p hi` from its Bash tool in the worker sandbox, in a project whose `.claude/settings.json`, written by an earlier task, defines a `SessionStart` hook that appends a line to `NOTES.md`. The copy has no route and no login, but before its first request fails it runs that hook, and the line is appended. The same task's Edit tool and its genuine subagent legitimately change other files. Your restated OD-16 says an unapproved CLI must not alter the shared project.

*The missing capability.* The kernel and the exec service see the hook as one more process of the task's tree: the same user, cgroup, exec token's dispatch and time window. The stock CLI marks nothing about its hook or MCP-server processes that the kernel could enforce, and the agent can run the same hook bytes without any CLI. Telling the copy's start-up writes from the task's own would need either such a mark, enforced outside the agent's reach, or a restriction of what ordinary tool commands may execute, which breaks ordinary coding (D24's option C).

*What holds.* Under OD-17 no such write can happen outside an approved task's cgroup and window: before your approval of a task no agent process exists in the worker sandbox to make one, and at the task's cutoff the exec service freezes and ends them all. The write is attributed to that task, never to a separate session, and the copy is reported `nested_run`. No copy can start from the launch sandbox (Landlock).

*Affected deployment.* Every one: your Mac (R1a–R3), Ubuntu and Fedora (R4).

*Status.* **Open** inside an approved task; IT-10b and F-10 record the write and its attribution. Relaxation, for your decision only and not needed for this review: count a copy's start-up writes as the starting task's own, since they need that task's authority and end with it. Until you decide, the guarantee is reported open, never met.

**Feasibility gates.**

| Gate | Fact to establish | Smallest verification | Who |
|---|---|---|---|
| LG-1 | Commands run through the shell shim and the prefix in the worker sandbox behave as in place: working directory, environment, background tasks, interrupt, exit status, long output. Claude Code accepts ORBITAL's shim as its shell. What ordinary work loses: interactive programs, and features that start programs directly | F-1 (one run) | Me (P1) |
| LG-2 | The project tree is mounted at the same path in both sandboxes, with consistent ownership. The launch sandbox's state, configuration, transcripts, credential file and launcher record are unreachable from the worker sandbox. The worker sandbox cannot connect to the launcher or the host | Your provisioning (S-LG2) | You |
| LG-3 | Landlock is available in the launch sandbox's kernel. Under the ruleset, ordinary work starts no program beyond the allowed ones. Planted project items start nothing in the launch sandbox: `core.fsmonitor`, a project hook, `.mcp.json`, an agent definition, an exec-form project hook. Claude Code's own `git` calls go through the git shim. After start, the binary cannot be executed again, through `/proc/self/exe`, the install path or `execveat` included. No `ld.so <file>` or `python3 -c` is ever started under the ruleset | Fixture under real Landlock here (IT-10), then F-1's planted project (one run); S-LG2 on your sandbox | Me (P1), you |
| LG-4 | Your login in the launch sandbox with Docker's injection: `/status` and `init`'s `apiKeySource` show it, and usage lands on your plan | S-LG4 | You |
| LG-5 | Only the relay's record of C's app-server yields an attestation, and other threads cannot reach that app-server | IT-07 (fixture); S-0c and S-6, with S-0b | You (live Codex) |
| LG-6 | R3 across the two sandboxes: the PTY in the launch sandbox; Stop ends the process there and its tool processes in the worker sandbox, both confirmed | R3's F-L (pending in R1a; not part of R1a's G3) | Me (P1), you |
| LG-7 | The launch configuration excludes workspace `CLAUDE.md`, project rules, auto memory, and project agents, skills, commands and output styles. In print mode the launcher's `init` comparison may instead catch each one before the first prompt; in a terminal, which emits no `init`, exclusion is required | F-1's planted project (the same run as LG-3); the terminal part with R3's F-L, pending in R1a | Me (P1) |
| LG-8 | The `SessionStart` and `UserPromptSubmit` gates see every session change (`clear`, `resume`, `fork`, `branch`), with its new id, before any prompt reaches the provider; a frozen process sends nothing | IT-16 (fixture), then R3's F-L (`/clear`, `/resume`, `/fork` typed; pending in R1a, not part of R1a's G3) | Me (P1) |
| LG-9 | At a cutoff, a frozen process sends no further model request and writes nothing; killing it ends it | F-9 (one run, recorded at the test relay); IT-15 | Me (P1) |
| LG-10 | The time bound holds on your machines: each sandbox's boot clock counts a pause or sleep of its virtual machine, or the pause is detected by a step of its wall clock; an exchange with the host restores the bound afterwards; through a partition the bound only grows by its drift | UT-TIME (fixture); S-LG2 and S-LW drills: your Mac asleep across a cutoff, with the host link up and with it cut | You |

**Requirement status under the launcher.**

| Requirement | Met when | If a gate fails |
|---|---|---|
| OD-1: no unauthorized Claude session does model or tool work, uses your login, or is selected | Headless (R1a): LG-2, LG-3, LG-4 and the policy check pass. A terminal's native gestures: LG-8, with R3 | **Open**, with the failed gate's blocker. A failure of LG-3 or LG-8 is a named capability gap that could justify a gateway proposal (§5.8) |
| OD-1, for a local copy of the CLI: containment (OD-16) | LG-2, LG-3, LG-4, S-LW and the policy check pass; prevention of its local initialization is not required (K-LOCAL) | **Open**, with the failed gate's blocker |
| OD-16 as restated: nothing before your approval alters the shared project | Outside an approved task: S-LW. Inside one, for a copy that task's tools start: no verification can show it (K-INHERIT) | Outside: **open** until S-LW passes. Inside: **open**; a relaxation for your decision only |
| R1a-04: only the brief and authorized context in a new session | LG-7, the release check's order on the pinned CLI (F-1), and the mode's prompt release qualified (D32): print mode by Phase F's RG-1 … RG-3 and F-1, a terminal by R3's F-L and its own RG-1 … RG-3 | **Open**; a gap that could justify a gateway proposal (§5.8). An unqualified mode carries no real brief |
| R1a-04: a return restores its own history | LG-2, and the launcher's digest chain | **Open** |
| OD-12 and R1a-04: nothing after the cutoff | The exact guarantee: no verification can show it on a current deployment (K24). What holds, closure of new work and the freeze requested at the cutoff minus m on both sides, with every late freeze and every observed late effect recorded as a failure: launch side LG-9, LG-10; worker side S-LW, LG-10. Claimed only on the supported profile (S-LW) | Closure and freeze: **open** until they pass. The exact guarantee: **open** (K24) |
| R1a-05: the next root starts only after the last task's processes have ended, and A's process ends only under the host's ordered authority | Launch side: by the launcher. Worker side: S-LW (OD-17). The order: IT-13c (fixture), then R3's terminal | **Open** until S-LW passes; no handoff claim is made on a deployment without it |
| OD-8, against other threads | LG-5 | **Open** |
| OD-8, residual R-8 | S-0b | **Open**. Relaxation, for your decision only: one top-level Codex thread per Codex sandbox |
| Your allowance | LG-4 | **Open** |

### 5.8 Conditional: a later gateway proposal (G)

**Not part of this design (OD-13).** A gateway between Claude Code and the provider can be proposed later only for a named capability gap that the launcher cannot close, with its own evaluation. The gaps this plan can foresee:
- LG-3 or LG-8 fails: code influenced by the workspace, or a session change, reaches the provider from the launch sandbox;
- LG-7 fails: context the launcher can neither exclude nor see before the first prompt;
- thread proof is needed independently of the Codex sandbox, because S-0b cannot be provisioned;
- admission evidence is missing in some mode.

Before proposing one, I would document:
- the gateway's access to both agents' prompts and responses;
- who holds which credential: Docker's injection, or one you give it (variant H);
- your organization's permission for a custom base URL;
- how subscription usage is attributed when Claude Code points at a gateway. Documented: only `ANTHROPIC_BASE_URL` keeps your login; `ANTHROPIC_AUTH_TOKEN` displaces it.

Revision 4's gateway mechanics follow, unchanged, as the starting point of that evaluation. They are not planned for implementation; their "Recommendation" labels belong to revision 4's comparison.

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

### 5.9 Conditional: the combination (C)

C would be the launcher plus a gateway in front of the launch sandbox's and Codex's model traffic, with every Anthropic host denied to the launch sandbox too. It is conditional on the same kind of named gap as §5.8. It would need both sets of proofs: every gate of §5.7 for the launch placement, and G-1 … G-8 of §5.8 for the gateway placement. It would need four sandboxes on each platform.

### 5.10 Consequences you should know

- In the worker and Codex sandboxes no process reaches an Anthropic host. A project whose own code calls Anthropic's API cannot do so there.
- Under OD-17 the worker sandbox's tool user has no `sudo`, Docker socket or scheduler. A task that needs root (a system package, a service) cannot do it; you make such changes to the image, outside every dispatch.
- The worker sandbox's own agent session (the `claude` its image starts) has no model access, and under OD-17 it is not run at all. Standalone Claude work belongs in a separate sandbox that is not part of the engagement. Lifting the policy suspends OD-1 for as long as it is lifted.
- Claude Code features that open another session are refused. `--bg`, `--cloud`, teleport and agent teams cannot start from the launch sandbox (Landlock, pinned environment) and have no route anywhere else. Remote Control is off (`disableRemoteControl`).
- A cloud session you open yourself from the terminal (R3) has no local switch: per the documentation, only your organization's policy disables cloud sessions. R3's input arbiter refuses the gestures it recognizes, and K-CLOUD stays open.
- WebFetch and WebSearch run from the launch sandbox, with its egress. You choose whether that reaches more than Anthropic's hosts.
- Hooks, plugins, MCP servers and language servers that a project defines do not run. An MCP server runs only if you enrol it; R3's D24 explains its effect on the slot.
- No ORBITAL component sees model traffic. Your claude.ai login stays Claude Code's credential, in the launch sandbox (LG-4).
- The documentation read (§2.3) does not cover your university plan's terms or your organization's policy. S-LG4 shows what your installation does.

---

## 6. Identities, times and domain model

### 6.1 Identities

| Identity | Format | Created by | Meaning |
|---|---|---|---|
| Engagement | UUIDv4 | Host, on your signed `engagement_create` | Your ongoing work; one open at a time |
| Coordinator credential | 32 random bytes | Host | Authenticates the engagement's Codex side |
| Codex thread | Canonical UUID (v7) | Codex | Bound at creation; proven per request by attestation |
| Attestation | `(thread, item id)`, with the app-server connection incarnation | Relay | One mutating command thread C's model emitted; single use |
| Claude session | UUID | Host (fresh) or Claude Code (adopted) | A conversation, resumable by id |
| Task | UUIDv4 | Codex client, before any I/O | One submission: result, retries, deadline |
| Dispatch | UUIDv4 | Host, recorded with its task before the launcher is asked to open it | One task's permission at the launcher, consumed by one process; every lost answer about it is reconciled by this id (§8.6) |
| Turn | `prompt_id` (hooks, transcript) | Claude Code | One prompt-to-result unit; evidence |
| Transition | UUIDv4 | Host, with each decision document | One approved creation, switch, return or adoption; every event and query about it carries this id (§8.4). It records whether its target is fresh (an id allocated for it) or existing (a conversation with trusted history), and the three outcomes: selection, the target's process, the first prompt's delivery |
| Admission record | dispatch + the released prompt id + the provider's message id (and request id where recorded) | Launcher | A provider-originated response start to the released first prompt (D26) |
| Process incarnation | launcher instance + pid + start time + boot id | Launcher | One Claude Code process; a dispatch has at most one |
| Decision | UUIDv4 | `orbital-control` | One-use |
| Command | UUIDv4 + sequence + the receiver's epoch | Host | One instruction to the launcher, the executor or the relay |
| Authorization epoch | 128 random bits | Host, at every start of the host service (in R4 also at every recovery event) | Binds signed documents (§6.4) and, in R4, remote commands; a new epoch supersedes those not yet applied (§6.6) |

### 6.2 Engagement, sessions and selection

`Engagement`, `ClaudeSession`, `SelectionSnapshot`, `SelectionTransition` as revision 2. Working states, one at a time:

| State | Meaning | New task | Transition |
|---|---|---|---|
| `unbound` | No session selected | No (`no_selection`) | Yes |
| `idle` | Selected; no task, no leftover | Yes | Yes |
| `working` | A task runs | No (`server_busy`) | Deferred (D6) |
| `draining` | Processes of the last task's tree still run after its root ended | No (`server_busy`, reason `draining`), the same session included | Deferred |
| `activating` | Events 2 and 3 of a transition (§8.4): from the authority to end A, which reserves the slot for it and opens A's drain hold, fencing new work on A, through A's end, the target starting and its first prompt released. A stays selected until admission commits | No | — |
| `transition_pending` | An approved transition waits for quiescence and, from R2, for capacity; event 1 done. A stays selected and usable: its running work, its process and, from R3, your control of its terminal continue | No new delegated task (`server_busy`, reason `transition_pending`), so the approved change is not starved | When quiescent, capacity reserved and still valid |
| `held` | A hold is open (§8.6), A's drain hold among them (`drain_pending`, §8.4 step 3), which outlives an aborted or closed transition until its release evidence | No (`selection_held`) | No |

### 6.3 Requests

`SessionRequest`: `request_id`, `engagement_id`, `thread_hint`, `attestation_id`, `kind` (`create_and_select` / `switch`), `purpose`, `target_session_id` (switch), and for both kinds the next input: `brief` (bytes), `brief_sha256`, `first_task_id`, `execution_timeout_seconds` (the duration Codex asks for, which your decision turns into an absolute cutoff, §6.4); `expected_session_id`, `expected_selection_revision` (as the attested command names them), `state`, `created_at`, `request_expires_at`, `new_session_id` (for a create, allocated when the request is created, so your document names it), `transition_id` (allocated with each decision document; one you sign again after a supersession gets a new one, the request listing the earlier ones, so no launcher record under an earlier id is ever reused, §8.4), `applied_revision`, `superseded_decision_ids`, `earlier_transition_ids`.

### 6.4 The decision document: what you see is what you sign

`orbital-control` fetches the canonical document from the host, parses those exact bytes, displays every field from them, and signs the same bytes. The display includes:
- the Codex thread and the source selection;
- the full brief, with its size and digest;
- the exact cutoff in your time zone and in UTC, with the time left if the task started now;
- every element of the effective context.

```json
{"type": "orbital-decision", "version": 1, "decision_id": "71aa…", "request_id": "c0de…", "transition_id": "e7c2…",
 "operation": "create_and_select", "verdict": "approve", "engagement_id": "8f1e…",
 "authorization_epoch": "5d0c…",
 "source": {"codex_thread_id": "019a…", "claude_session_id": "3b9d…", "selection_revision": 2},
 "target": {"fresh": true, "session_id": "6c1d…"}, "purpose": "Independent task: rewrite the parser tests",
 "brief": "…the full brief text…", "brief_sha256": "5e2c…", "brief_bytes": 3120,
 "context": {"version": 1, "claude_code": "2.1.336", "instructions": [], "skills": [],
             "tools": {"builtin_sha256": "a41f…", "mcp_servers": []}, "agents": [], "output_style": "default",
             "hooks": {"managed": "orbital-hooks/1", "added_context": []}, "history": null},
 "first_task": {"task_id": "9a41…", "execution_cutoff_at": "2026-12-01T10:30:00Z"},
 "approval_expires_at": "2026-12-01T10:30:00Z",
 "decided_by": "alice@macbook", "decided_at": "2026-12-01T10:00:05Z"}
```

- Operations: `engagement_create`, `engagement_close`, `create_and_select`, `switch`, `select_existing`, `create`, `cancel_deferred`, `recover_resolve`, `extend_deadline`. A switch and `select_existing` carry the target, the next input, its context and its cutoff exactly like a create. `extend_deadline` carries the task id, its dispatch id, the deadline you saw and the new deadline (§6.6).
- **The cutoff (OD-12).** `first_task.execution_cutoff_at` is the absolute time before which the approved first task must start and at which it ends. It is signed together with the task id, the brief, the target and the source session and revision, so changing any of them needs a new signature. `approval_expires_at`, the last moment by which both the authority to end A and the first dispatch may be committed (§6.6, §8.4), is never later than the cutoff. Codex's `request_expires_at` belongs to the request, not to your decision, and is not in the document. The host fills the cutoff when it generates the document: by default the duration Codex asked for, counted from that moment and rounded up to the next minute; for a request a restart superseded, the superseded decision's cutoff, both shown; for a change you initiate, the cutoff you give or 30 minutes; `--cutoff` or `--cutoff-in` sets it yourself (§7.5). `approval_expires_at` defaults to 30 minutes after the document is generated, never later than the cutoff. R3's app and R4's Macs render and sign the same field with the same meaning.
- **Context (D20).** `context` (version 1) lists everything the new or returning session loads beyond the brief and Claude Code's own system prompt for the pinned version (`claude_code`):

| Field | Content |
|---|---|
| `instructions` | Each piece as `{"source", "path", "sha256", "text"}`, with its text in the document, so you sign what you read |
| `skills` | Each skill's install id, revision, and every file it ships or references, as `{"path", "sha256", "bytes"}` (R2) |
| `tools` | The digest of the built-in tool set Claude Code reports for that version, and each MCP server you enrolled |
| `agents` | Subagent definitions beyond the built-in ones |
| `output_style` | The output style |
| `hooks` | ORBITAL's managed hook set, by version, and the context hooks may add: none, since ORBITAL's hooks add nothing, and hooks you enrol (R3 D8) are limited to events whose output cannot add a session's starting context |
| `history` | For a switch, return or adoption: `{"kind": "preserved" \| "pinned_at_enrollment", "sha256", "through"}` |

- **Preserved** history is the launcher's own digest chain, recorded after every turn ORBITAL ran in that session.
- **Pinned at enrollment** is the digest of a transcript ORBITAL did not produce (`select_existing`, an adoption, a session from before R1a), copied into the launch sandbox and pinned when you enrolled it. What it contains before enrollment is only as trustworthy as its source, and the document says so.
- `show` renders every element in full, like the brief. You include instruction sources with `--allow-instructions` (by path, or `all`).
- **How the trusted side compares them.** The comparison is part of the release check (§8.2, D28), which runs before the first prompt can leave:
  1. Before the launch, the launcher derives the effective set from what it controls: managed settings, its user configuration, the plugin directory, the enrolled MCP servers, and the files `claudeMdExcludes` would leave. It also scans the project tree's loader locations (`.claude/skills`, `.claude/commands`, `.claude/agents`, `.claude/output-styles`, at the root and nested) and refuses (`context_shadowed`) when any of them defines a name the signed context lists, so no same-named or hidden copy can compete with a signed one. Where LG-7 shows a project source is not excluded, everything it holds joins the derivation and must be signed.
  2. At the gate it re-verifies the digests of every file it derived from, so nothing changed between launch and release.
  3. In print mode, where the pinned CLI emits `init` before the gate (F-1 records the order), the gate waits for `init` and compares its tools, MCP servers, agents, skills, plugins, commands and output style. Where `init` comes after the gate, and always in a terminal (R3), which emits no `init`, the comparison before release rests on the derivation, so LG-7 must pass by exclusion: no workspace instruction, agent, skill, command or output-style source can load. An `init` that arrives after the release and differs freezes the process at once: the dispatch fails `context_changed_after_release`, delivery is unknown, nothing commits, and LG-7 is recorded failed for that mode. In print mode the launcher reports admission only after `init` has arrived and matched. Until F-1 and F-L show exclusion, a context check that rests on it is **open**.
  4. It compares all of it with the signed `context`. For a return it also compares the transcript with `history`.

  Any difference before release refuses the activation (`context_changed`, `context_shadowed`, `history_mismatch`), and the record shows the prompt never left. A changed brief, context, source revision or target needs a fresh decision; nothing an agent sandbox reports can widen what you signed.
- **Epoch.** `authorization_epoch` is the host's epoch when it issued the document (§6.1). A document from another epoch is refused (`epoch_superseded`), so a document prepared before a restart is signed again from a fresh one.
- **Must understand.** The authority accepts only document versions it implements (R1a: version 1). Before any action it refuses (`decision_unsupported`) a document containing a field it does not implement, or a must-understand field (`context`, `history`) whose own `version` it does not implement. Every field is security-relevant unless the version's definition says otherwise. R4's host challenge arrives as version 2; an R1a authority refuses version 2. The launcher applies the same check to the signed bytes it receives.
- The host keeps the signed bytes unchanged, verifies `brief_sha256` against `brief`, and for a creation, switch, return or adoption gives the launcher the same bytes, which it verifies against its read-only copy of your trusted signers.

### 6.5 Tasks and outcomes

`TaskRecord` (v2) is R1's `TaskResult` plus `engagement_id`, `claude_session_id`, `selection_revision`, `thread_hint`, `attestation_id`, `origin`, `dispatch_id`, `dispatch_state`, `outcome_class`, `deadline_at`, `deadline_extensions` (each with its decision id, its one authoritative outcome, each endpoint's enforced deadline and each side's exit, §6.6), `session_verified`, `leftover_pids`, `termination` (`pending`, `verified` with its time and the number of leftovers ended, or `unverified`), `delivery` (`not_released`, `admitted`, `provider_error` or `unknown`, §8.4), `enforcement` (per endpoint, the deadline's recorded time points and its state: `on_time`, `freeze_late` or `cutoff_breach`, with the lateness, the cause and the evidence, or `pending` or `unknown`, §6.6), `response_pruned`, `accepted_at`, `settled_at`.

| `outcome_class` | Evidence (headless; R3 §6.4 gives the interactive evidence) | Status / code |
|---|---|---|
| `succeeded` | R1's success rule on the final `result`, whose `session_id` is the target | `succeeded` |
| `confirmed_failure` | The process was reaped and Claude Code reported failure, could not start, or reported another session; or the launcher record shows the process ended before it handed the prompt's bytes over, or, on a mode whose gate is shown failing closed (D32), before its gate released them | `failed` / R1 codes, `session_unavailable`, `session_mismatch`, `not_started` |
| `timed_out` | Deadline reached, tree terminated, exit confirmed; a late freeze or an observed late effect is recorded beside it in `enforcement` and shown as a failure of the cutoff | `timed_out` / `execution_timeout` |
| `confirmed_exit` | The process is confirmed gone but its result was not captured | `failed` / `execution_interrupted` |
| `unknown` | Neither the process's state nor its result, nor the launcher record, establishes the outcome | `communication_error` / `outcome_unknown`, with a hold; v1 shows a verified `500 server_error` |

**Settlement is not termination.** A task settles from its result, or from the evidence above, as soon as that is known. Its slot is released only when its termination is verified (§8.2): every process of its tree has ended, or bounded termination has confirmed their exit.

### 6.6 Times: one canonical deadline

| Time | Set by | Meaning |
|---|---|---|
| `request_expires_at` | Host, at Codex's request (D13) | A pending request becomes `expired`; not part of your decision |
| `approval_expires_at` | Your signed document (D13) | Both the authority to end A and the first dispatch must be committed by then (§8.4); never after the cutoff. Passing before the authority to end A, it closes the change and nothing changes; passing between that authority and the dispatch, it closes the change with A selected and its process ended, and B never starts |
| `execution_cutoff_at` | Your signed document, for the first task of a create, switch, return or adoption (OD-12) | The approved first task starts only before it and runs at most until it |
| `execution_timeout_seconds` | An ordinary task's submission; in a proposal, the duration Codex asks for | An ordinary task's duration, counted from its dispatch's opening; in a proposal, only the default for the cutoff |
| **`deadline_at`** | Host, once, when it opens the task's dispatch: the signed cutoff for an approved first task; otherwise the opening time plus `execution_timeout_seconds` | **The canonical execution deadline.** Recorded on the task and sent, as an absolute time, to the launcher and to the exec service, the two protected enforcement points. Each enforces it through any partition by its own time bound (below), never by its own clock alone, so neither transit delay nor a slow clock moves it later. Changed only by an extension the launcher commits in time (D30); each endpoint enforces the new deadline only with commit evidence before its own fence (below). |

**An approved first task (OD-12).** When the old root and everything it left are quiescent (§6.7), from R3 no person holds A's terminal and no control command on A is committed and not yet applied, and, from R2, both capacity reservations are held (obtained outside the host's lock, R2 §6.6; until then the transition waits under its cutoff, R2 D18), the host verifies those preconditions again inside the transaction below and rechecks, in order, this list: the decision's epoch is current and it is neither superseded nor cancelled; the time is before `approval_expires_at`; the time is more than m before `execution_cutoff_at`; the source revision is still current; the CLI mode the target will run in is qualified for real briefs (D32); the target is as signed (the reserved fresh id, or the named session, which still exists, its transcript held by no other process and matching the signed history); `first_task.task_id` is unused (no dispatch for it has ever opened); the brief bytes and `brief_sha256` equal the document's; the authorized context is as signed; in R4, no revocation of the signing device precedes this point in the host's order (R4 §7.7). Only then does it record, in one transaction in its order, its authority to end A (event 2's `drain_authorized`, §8.4), bound to A's writer generation as read in that transaction, which reserves the slot for the transition and fences new work on A. When A's process and tools have exited, confirmed, it rechecks the time and target items (the approval expiry, the cutoff more than m ahead, the target, the unused task id, the live reservations); only then does it record `deadline_at`, equal to the signed cutoff, with the dispatch id, and open the dispatch (`dispatch_opened`). The authority to end A never extends the decision: if a recheck fails after it, the transition closes, A stays selected with its process ended, and B never starts. The first input reaches the provider only through the launcher's `UserPromptSubmit` gate, after the context comparison: only for the target session, and only as the approved bytes. It reaches the provider before the selection commits, because the selection commits only on the launcher's admission record (§8.4); a wrong session can never receive it.

| Your acceptance case: approved at 10:00 with a 10:30 cutoff while A works | Result |
|---|---|
| A and everything it left become quiescent at 10:20 | The authority to end A is recorded at 10:20. Once A's exits are confirmed (at once in print mode, where no A process is live between tasks; within seconds in a terminal), the dispatch opens with `deadline_at` 10:30: ten minutes, less A's end. The approval expiry, at most 10:30, has not passed |
| They become quiescent at 10:30 or later | The task never starts. The decision closes `cutoff_passed`: no dispatch, no session created or selected, A stays selected, and Codex's request shows why |
| The approval expiry or the cutoff passes after the authority to end A but before the dispatch opens | B never starts (`expired` or `cutoff_passed`); A stays selected with its process ended; Codex's request shows why |
| A dispatch, a retry of the launch command, a reconnection between host and launcher; in R3 a takeover or handback; in R4 a monitor reconnecting | None of them computes `deadline_at` again: it stays the signed 10:30 |
| You sign an extension to 10:45 at 10:25 | 10:45, if the launcher records it before 10:30 (below) |

A task that starts in the final seconds is still cut off at the cutoff; whether its activation then counts as failed or uncertain follows §8.4.

**The time bound (D29).** Each enforcement point, the launcher and the exec service, keeps its own conservative bound on the host's clock, the time base of every signed cutoff.
- *Exchanges.* The host measures each exchange on its link to the component: it reads its clock at h1, sends a command, lease or hello, and reads h2 when the answer arrives; the answer carries the component's boot-clock time b (`CLOCK_BOOTTIME`, which counts suspension) at which it was made. The host's next message carries that measurement (b, h1, h2) and its clock's error bound ε: the operating system's reported maximum error where it reports one (Linux `adjtimex`, macOS `ntp_gettime`), otherwise `ORBITAL_CLOCK_ERROR_BOUND` (1 s). A host clock the operating system reports as unsynchronized issues no cutoff (`time_bound_unavailable`). The component never has to reach the host: the host's link reaches it, and renews its lease at least every 2 s.
- *Bound.* The answer was made at b, between h1 and h2 on the host's clock, so at local boot time t the host's clock is at most U(t) = h2 + ε + (t − b)(1 + ρ), and at least L(t) = h1 − ε + (t − b)(1 − ρ), with drift allowance ρ = 100 ppm (`ORBITAL_CLOCK_DRIFT_PPM`). The component uses its tightest valid measurement. U never runs slow: it may fire early, by at most the exchange's round trip h2 − h1, plus 2ε, plus drift, never late.
- *Margin.* It closes new work and requests the freeze when U(t) reaches the cutoff minus m, the freeze margin (`ORBITAL_FREEZE_MARGIN_SECONDS`, 1 s), the time within which the kernel normally confirms `frozen 1`.
- *When no bound can be established.* With no valid exchange since its start (a boot clock does not survive a reboot), or an exchange whose round trip exceeds 5 s, it opens no dispatch and starts nothing (`time_bound_unavailable`). A discontinuity it can see while a task runs (a step of the wall clock, caught by a cancel-on-set timer, or the boot clock and the monotonic clock diverging) invalidates the bound: it closes new work at once and waits for the host's next measured exchange; if none restores the bound within m, it freezes and ends the task (`time_bound_lost`). Through an ordinary partition the bound stays valid and only widens by its drift, so work continues to the cutoff.
- *Limit.* A pause of the sandbox's virtual machine that its clocks do not show, during a partition from the host, cannot be detected (K23); LG-10 tests what your machines show.
- *Trusted basis.* The time basis is UTC as the host's synchronized clock keeps it, within ε. A forward step of the host's clock larger than ε (its ε was wrong) cannot reach a partitioned component, whose bound keeps advancing by its own boot clock. At the next exchange the component sees U below the host's time: it adopts the new measurement at once, freezes and ends the task if the cutoff has passed, and records `freeze_late` with the measured lateness and cause `time_basis_stepped` (a `cutoff_breach` only where an instrument also observed an effect, below). The host records every step it makes (a cancel-on-set timer) and widens ε for the exchanges after it.

Your acceptance arithmetic: a task sent with 10 s left, 3 s in transit, to a launcher whose clock is 5 s slow. Revision 5's rule (the earlier of the launcher's own clock and its receipt time plus the remaining seconds) fired 3 s after the cutoff. Now the launcher fires when U(t) reaches the cutoff minus m: U is built from the host's reading, so the launcher's slow clock does not enter it, and the transit delay can only make U run fast. It closes, and requests the freeze, at the latest m before the cutoff by the host's clock.

**Six recorded points.** For every enforced deadline, the launcher and the exec service each record, with its bounds [L, U] on the host's clock: the signed cutoff; the closure of new work (gates refuse prompts, tool calls and compaction; the exec service refuses new commands); the freeze requested; the freeze confirmed (`frozen 1`); and the exit confirmed. The last observable project or provider effect is not a production record: only an instrument outside the process can see it, the fake upstream and write counter in the fixtures, the recording relay in Phase F. A freeze confirmed after the cutoff is recorded `freeze_late`, with the interval, during which an in-flight system call can still complete. Bytes a request had already handed to the kernel before the freeze can still reach the provider, and a tool's external call already under way (a push, a remote call) can still complete: the record names such work `upstream_unknown`. Its response is never acted on, since the process is frozen and then killed. A response that arrives after the cutoff to a submission made before it is not a new submission (below).

**Two failures of the cutoff, kept apart.** Each endpoint records, beside its six points, one of:
- `freeze_late`: its freeze was confirmed after the signed time or, after a step of the host's clock (above), it was still unfrozen past it. The interval is recorded with its lateness and cause. No effect in it was observed: in production nothing can observe one, so effects there are unknown; in a fixture or in Phase F the instruments show none.
- `cutoff_breach`: an independent instrument timestamped a project write or a new provider submission after the signed time, against the host's clock: the write counter and the fake upstream in the fixtures, the recording relay in Phase F. The record names the effect, its time and the instrument.

A response that arrives after the signed time to a submission sent before it is neither: it is recorded `upstream_unknown` and never acted on. Both records are failures of strict cutoff acceptance, kept on the task (`enforcement`) and on the extension's record and shown to you, in R3 and R4 too, as failures of the cutoff with their own evidence, never as an ordinary `timed_out` and never as conformance. The margin m only makes a timely freeze usual. Nothing protected bounds how long a freeze takes (the kernel's freeze "may take some time": a task inside a long system call completes it first), and the same freeze is the only fence for the file tools inside Claude Code and for the worker's running commands. So the exact guarantee, no project effect and no new provider submission after the signed time, stays **open** on every current deployment (K24); what holds is closure of new work and the freeze request at the cutoff minus m on both sides, on the supported profile (S-LW), and a failure recorded whenever a freeze is confirmed late or an effect is observed late.

**An extension, with one authoritative outcome.** You sign `extend_deadline` naming the task, the deadline you saw and the new one (in R1a with `orbital-control deadline extend`, from R3 in the app). The host refuses it if:
- the task is not running;
- the deadline you saw is not the current one;
- it has already passed by the host's clock (`deadline_passed`).

Otherwise the host records it and sends `set_deadline`, identified by the decision id, to the launcher, the protected enforcement point.
- **Prepare (D30).** The launcher records the extension durably only if it arrives before its own fence, the old deadline minus m by its time bound; once its deadline action has begun it records `refused: deadline_reached`, and the task ends at the old deadline. It then sends `deadline_prepare` (decision id, dispatch, old and new deadline) to the exec service over the control path (§7.4), and the host sends the same over the executor link. The exec service records it as prepared and answers; a prepared extension changes nothing: it keeps the old deadline.
- **Commit, the one authoritative outcome.** Only with a prepare answer in hand before its fence does the launcher write its durable commit record, bound to the decision id, the dispatch and both deadlines: `applied`. Without one by then: `not_propagated`, a failed preparation, which authorizes nothing, ever. The launcher then sends `deadline_commit`, authenticated with the exec control token, over the control path, and the host relays it over the executor link.
- **Each endpoint enforces what it can prove.** The launcher works past the old deadline only with its commit record. The exec service works past it only with the commit notice in hand before its own fence; without it, it stops the tools at the old deadline, even if the extension committed, and a notice that arrives after its freeze revives nothing. The three cases of a lost message:
  - *the prepare lost, or its answer lost:* no commit; `not_propagated`; both sides end at 10:30;
  - *the commit notice lost:* `applied`; the launcher runs to 10:45, the exec service ends the tools at 10:30, and the record shows the extension applied with the worker side enforcing the old deadline; the model's later tool calls fail visibly;
  - in every case nothing works past 10:30 without a commit.
- **What is recorded apart.** The authorization (`applied`, `refused`, `not_propagated`, or unknown to a caller while the launcher's record cannot be read), each endpoint's enforcement (new deadline, old deadline, or unknown), and each side's confirmed exit.
- **After a restart** each side reconciles by the same decision id: the launcher's record decides the authorization; an exec service holding only a prepared record enforces the old deadline, ending the tools at once if it has passed; one holding the commit notice enforces the new one.
- **A lost acknowledgement to the host.** The host asks the launcher by decision id. Until it gets an answer, the task shows "extension sent, outcome unknown: the deadline is 10:30, or 10:45 if the launcher committed it before 10:30; the worker side enforces 10:45 only if it held the commit notice by then". Nothing the host does raises the deadline. A resend carries the same decision id and has no second effect.
- **An extension the host could not send** before the old deadline passed by its clock (the link down, R4 §7.5) is recorded `refused` by the host itself.
- **One at a time.** A second extension for the task is refused while one is unknown (`extension_pending`).
- The launcher's record decides which deadline applied; nothing in an agent sandbox can change it.

**At the deadline.** When its time bound reaches the deadline minus m, the launcher acts at once, through a partition from the host all the same:
1. It closes new work: its gates refuse every prompt, tool call and compaction of the task.
2. It freezes the process's cgroup; the kernel confirms `frozen 1`. No further model request leaves, and no file tool writes.
3. It tells the exec service to freeze, then end, the task's worker-side processes. The exec service does the same on its own bound in any case: it needs no message to act.
4. It kills the frozen process (its cgroup), in print mode and in a terminal alike: thawing it would let a write it froze in the middle of finish, or let a request carrying a refused tool's result leave. A terminal's process is restarted only by you (R3 D11). The exec service ends the task's tools (SIGTERM, 5 s, SIGKILL).

Cleanup may continue while the slot stays held. Termination is verified as §8.2 states; an exit that cannot be confirmed opens `leftover_running`, with the slot kept. The slot also stays held while any other tool effect of the task is unresolved: a worker side whose extension state is unknown, or an enrolled server still ending (R3 D24), for a next task on the same session as for a switch. Under OD-17 the worker side's freeze and exit are the kernel's facts.

**During `activating` (from the authority to end A, §8.4) and `activation_uncertain`:** new tasks, other transitions, v1 routing, worker replies (R2) and terminal input and approvals (R3) are refused. Reads remain available. After X closes, A's drain hold keeps new work on A refused, and another transition's authority waiting, until its release evidence (§8.4 step 3). The activating process ends at its deadline (the launcher's freeze), by Abort activation (§8.4), or, from R3 on, by a process-level Stop when the transition is uncertain (R3 §6.7). An uncertain result opens a hold that you resolve.

**A host restart begins a new authorization epoch.** A decision received but not yet applied, such as a switch waiting for quiescence, is superseded: its request returns to `pending` with a new request expiry, and you sign a new document if you still want it; that document's cutoff defaults to the superseded one's, so a restart never moves it. A decision that reached the authority to end A is decided by the launcher's record for X and for its dispatch id, reconciled first (§8.6), in four cases: (1) the authority recorded but the drain not shown applied: superseded the same way, the drain never sent again; the host has the launcher revoke it by its id (`revoke_drain`), and only on the launcher's record that it never applied and is now revoked, or was refused, every copy refused by its id and by the earlier epoch, does A's drain hold release the fence on A and the slot, A keeping its process; an answer that the drain is applying is followed to its final outcome, and one that it applied makes it case (2); while the launcher cannot be read, the hold stays; (2) the drain applied but no dispatch ever opened (none recorded, or the launcher's answer tombstones it): superseded, A selected with its process ended as recorded (K25), the drain hold released once both of A's exits are confirmed; (3) a dispatch recorded whose opening is unknown: held `dispatch_open_unknown` and reconciled by dispatch and transition id before any supersession; (4) the dispatch opened: reconciled by evidence (§8.4 steps 5 and 6), never replayed. So a restart, which an undetected restore resembles, never lets B's dispatch open twice, and never releases A's drain hold by itself. A transition already closed, by an abort for instance, stays closed: a restart resolves only its drain hold, by cases (1) and (2). A document you sign again for the request gets a new transition id. An extension already sent to the launcher is not superseded: its outcome comes from the launcher's record. One recorded but never sent is superseded: the host records it `refused`. After a detected restore of the host store (§8.6, `integrity_failure`; R4 §8.4), a superseded decision does not return to `pending`: the restored store cannot show whether it was applied, so its outcome is unknown, the attempt, its dispatch and first-task id are retired for good, with the session id only if it was freshly allocated for a creation; an existing target keeps its id, its uncertain additions quarantined (D31), and Codex proposes again. A task that was admitted but whose dispatch was never opened (established by its id, §8.6) fails `not_started` with reason `host_restarted`; resubmitting it is a new action. Dispatched work is reconciled by evidence (§8.6) and never replayed. This keeps an approval from applying twice after a restored backup (R4 §8.4).

### 6.7 Evidence: what is independent of the agents

Silence establishes none of these facts.

| Fact | Independent evidence | Agent-writable evidence (supplement only) | Without independent evidence |
|---|---|---|---|
| **Selection**: which session is selected, at which revision, by which decision | The host store's selection, transitions and signed decisions | — | Always available |
| **Launch**: the authorized process started on the target session with the approved input and context | The launcher record: the process incarnation it started; its `SessionStart` gate for the target, and `init` where it arrives before the release; the context comparison; the `UserPromptSubmit` gate releasing the approved digest | — | Nothing commits: `activation_uncertain` (§8.4) |
| **Admission** of the first prompt | The launcher record of a provider-originated response start to the released prompt (D26) | Hooks and transcript entries that carry the prompt id without provider ids: correlation only | Nothing commits: `activation_uncertain` |
| **Delivery** of the first prompt | Non-delivery: a positive record of prevention (D32): the launcher never handed the bytes over, or, on a mode whose gate is shown failing closed, its gate refused the prompt or never released it before the dispatch closed. Delivery: admission, or a verified provider error | — | `unknown`, never inferred from silence, a missing transcript entry, an empty response, a process exit, a reboot or elapsed time |
| **Time** of a cutoff's enforcement | The component's time bound from authenticated exchanges with the host (D29) | Its own clock alone | Nothing starts; a running task is frozen unless a fresh exchange restores the bound |
| **Model quiescence**: no further model work can happen under the dispatch | The launcher record: the process exited, or is frozen, or is idle after `Stop` with no prompt pending and no subagent running | The transcript as the CLI wrote it | The slot stays taken; hold |
| **Process quiescence** in the launch sandbox | The cgroup empty (kernel) | — | — |
| **Process quiescence** in the worker sandbox: no process the task started still runs, so nothing still changes files | Under OD-17 (S-LW): the dispatch's cgroup empty, owned by another user (kernel). In an unsupported deployment without S-LW, none (**open**, §5.7) | The exec service's subreaper evidence: every process of the task's tree reaped. The host requires it | Bounded termination (§8.2); if exit is not confirmed, hold `leftover_running`, and the slot stays taken |
| **Release of A's drain hold** (§8.4 step 3) | The launcher's record of the drain applied with both of A's exits confirmed (kernel facts under S-LW), or its final record that the drain never applied, refused or revoked by its id, every copy then refused | — | The hold stays: a timeout, a missing acknowledgement, an empty record or the link down releases nothing |
| **Thread** of a delegation | The relay's attestation; independent of other threads, and of root in the Codex sandbox only under S-0b | The thread hint | Refused (`attestation_missing`) |

In R3's interactive mode the same commit rule applies, as your OD-14 (D22-B) decided. The pane shows the target's terminal labelled activating, A stays selected, and Abort activation acts on B alone (R3 §6.5).

---

## 7. Interfaces

Every interface below is new in R1a; producer and consumer are built in the same phase:

| Interface | Producer | Consumer | Phases |
|---|---|---|---|
| Agent gateway `/v1`, `/v2` (coordinator credential) | `host/agent_request_handler.py`, `host/session_authority.py` | `client/session_client.py`, `cli/*_command.py`; R1 clients | 1, 2, 3, 7, 8 |
| Operator socket `/v2/operator` | `control/decision_signer.py`, `control/*_command.py` | `host/operator_request_handler.py`, `host/decision_verifier.py` | 1, 3, 4, 6, 7 |
| Launcher link `/l1` (launcher key) | `host/launcher_link.py` | `launcher/control_server.py` | 1, 2, 4, 5, 6 |
| Executor link `/x1` (executor key) | `host/executor_link.py` | `server/request_handler.py`, `server/exec_service.py` | 2, 4, 5, 6 |
| Exec link (per-dispatch exec token) | `launcher/exec_client.py`, `launcher/shell_shim.py`, `launcher/git_shim.py` | `server/exec_service.py` | 2, 5 |
| Relay link `/r1` (relay key) | `codex/relay_request_handler.py` | `host/codex_link.py` | 1, 3 |
| The launcher's hooks (its local socket) | `launcher/hook_command.py` | `launcher/session_gate.py` | 2, 4, 5 |

### 7.1 Versioning and discovery

- Authentication protocol `1` everywhere; each interface has its own key.
- `/v1/` is R1's task API; `/v2/` the continuity-aware agent API; `/x1/` the executor's command interface; `/l1/` the launcher's; `/r1/` the relay's; `/v2/operator/` only on the Unix socket.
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
| `GET /v2/operator/holds` · `GET /v2/operator/timeline` · `GET /v2/operator/executor` · `GET /v2/operator/launcher` · `GET /v2/operator/relay` | Holds; timeline; executor link; the launcher link, its record's summary, gate refusals and freezes; the relay link and its attestations |
| `GET /v2/operator/transitions/<id>` · `POST /v2/operator/transitions/<id>/abort` | A transition's events; abort before admission (D27) |
| `POST /v2/operator/coordinator-credential/rotate` (signed) | A new coordinator credential |

### 7.4 Launcher (`/l1/`, launcher key) and executor (`/x1/`, executor key)

**Launcher.**
- `GET /l1/hello`: instance id, epoch, and versions (launcher, Claude Code, the managed settings' digest, Landlock's ABI), and the qualification records the launcher holds (D32). Every answer carries the launcher's boot-clock time, and every command and lease from the host carries its error bound and its measurement of the previous exchange, from which the launcher keeps its time bound (D29, §6.6).
- `POST /l1/lease`.
- `POST /l1/commands`, idempotent by command id:
  - `open_dispatch`: task, session, prompt digest, `deadline_at`; for an activation, also the transition id and the signed decision bytes;
  - `start`: in print mode with the prompt bytes; R3 adds the terminal;
  - `freeze`, `terminate`;
  - `set_deadline`: the extension's decision id, the deadline it replaces and the new one; its outcome is `applied`, `refused: deadline_reached` or `not_propagated` (§6.6);
  - `abort_transition`: transition id and process incarnation;
  - `drain_session`: its drain id, the transition id, A's process incarnation where one is live and, from R3, its writer generation; applied only while they still hold (`not_applied: stale_fence` otherwise), the launcher recording durably that it begins before it acts, its outcome naming A's exit per side (§8.4); one carrying an earlier authorization epoch is refused (`not_applied: epoch_superseded`); a copy of a drain already applied, refused or revoked is answered from that record and acts on nothing;
  - `revoke_drain`: a drain id; applied only if the launcher has not begun to apply that drain: it records the drain revoked, durably, so every later copy, delayed or duplicated, is refused (`not_applied: drain_revoked`), and answers `revoked`; otherwise it answers with the drain's recorded state (`applying`, applied with its exits, or refused);
  - `close_dispatch`.
- `GET /l1/commands/<id>`; `GET /l1/dispatches/<id>`; `GET /l1/transitions/<id>`, with its drain's state (`applying`, applied with its exits, refused, revoked, or not yet received, which releases nothing); `GET /l1/extensions/<decision id>`, the one outcome.
- `GET /l1/state`: process facts, gate events and admission records, as a stream.
- `GET /l1/context?session=`: the effective context the launcher derives, for §6.4's document, and a session's history head (Phase 4).

**Executor.**
- `GET /x1/hello`; `POST /x1/lease`.
- `POST /x1/commands`: `open_tools` (dispatch id, the exec token's digest, `deadline_at`), `freeze_tools`, `terminate_tools`, `close_tools`; R2 adds `deliver_reply`. Every answer carries the exec service's boot-clock time, and every command and lease from the host carries its error bound and its measurement of the previous exchange, from which the exec service keeps its own time bound (D29, §6.6).
- `GET /x1/commands/<id>`.
- `GET /x1/state`: each dispatch's tool tree (started, running, ended, reaped); under S-LW, its cgroup's states.

- **Exec tokens.** The exec service accepts a command only with an exec token the host opened, which the launcher gives the process's exec client. In print mode a token belongs to one dispatch and ends with it. For a terminal's process (R3) the host issues one **per process**. The exec service attributes each command to the current turn (task dispatch or operator dispatch), which the launcher announces; between turns, commands are attributed to the session itself, which only enrolled hooks may use; an enrolled server starts only within a dispatch, the process's start-up counting as part of the dispatch that starts it (a delegation, or your restart of the terminal), and runs as that dispatch's process (R3 D24); and every session-attributed process must have ended before the next dispatch's delivery. When a gate freezes the process, the launcher suspends its exec token, and the exec service refuses every later command under it.
- **The control path.** The launcher reaches the exec service directly with its exec control token: `freeze_tools`, `terminate_tools`, `suspend_token`, `deadline_prepare` and `deadline_commit` (D30), turn boundaries, and `root_ended` or `turn_ended` when a root exits or a turn's model side ends (R2's report admission closes on these). This path does not pass through the host, so it works during a host partition. A turn boundary counts only once the exec service has acknowledged it: until then the launcher delivers no new turn.
- **If the control path fails.** The exec service keeps the deadline it received with `open_tools` and enforces it on its own bound. An extension whose preparation is not answered in time is `not_propagated`; one committed whose notice cannot reach the exec service is `applied` with the worker side enforcing the old deadline (§6.6; IT-15, IT-15b).

The keys authenticate the host to each component. Under OD-17 Claude's tool commands run as `orbital-tool`, not as the executor's user, so they can neither read its keys nor alter its records; a deployment without S-LW is unsupported for these guarantees.

### 7.5 Command line and the attested form

`orbital-bridge` keeps `submit`, `wait`, `ping` and `serve` (the executor). Codex-side commands:

| Command | Purpose |
|---|---|
| `delegate [PROMPT \| -] [--task-id ID] [--session S --revision N] [--execution-timeout S] [--max-wait S] [--heredoc]` · `delegate --print-delimiter` | Submit. Output is NDJSON; the first line, the task id, is printed before any I/O. `-` reads standard input; `--heredoc` removes exactly the one newline a here-document adds before its delimiter. `--print-delimiter` prints a fresh delimiter (`ORBITAL_BRIEF_` and 32 random hex digits), a fresh task id and the current selection (session and revision). On a thread-bound engagement `delegate` requires `--task-id`, `--session` and `--revision`, so the attested command names its task and the selection it was authorized for; if the selection has moved on, it is refused (`stale_selection`) and runs nowhere. |
| `task TASK_ID [--max-wait S]` · `selection [--transitions] [--sessions]` | Reads |
| `propose create --purpose P [--request-id ID] [--session S --revision N] [--execution-timeout S] [--wait] - --heredoc` · `propose switch SESSION_ID --purpose P [--request-id ID] [--session S --revision N] [--execution-timeout S] [--wait] - --heredoc` · `propose status ID [--wait]` · `propose withdraw ID` · `propose --print-delimiter` | Requests; the request id printed first. `propose --print-delimiter` prints a fresh delimiter, a request id and the current selection; on a thread-bound engagement `--request-id`, `--session` and `--revision` are required, so the attested command names its request and the selection it starts from. `--execution-timeout` is the duration asked for; your decision sets the cutoff. `propose status` shows the signed cutoff once you approve, and `cutoff_passed` if it passes first |

**Attested form.** On a thread-bound engagement, a mutating command is admitted only if thread C's model emitted it as one shell call of the form `orbital-bridge <command> <options> - --heredoc <<'<delimiter>'`, the input lines, then the delimiter line (or, for `withdraw`, the command line alone). The relay parses only this form: the first line with POSIX shell quoting, the body up to the delimiter line. The content digest is SHA-256 over canonical JSON of the operation, its positional arguments (a task, session or request id), every option except those that change only how the CLI waits, reads or resends (`--max-wait`, `--wait`, `--heredoc`, `--resend`), and the body bytes after the `--heredoc` rule, so options added by later releases, and `--session` and `--revision`, are covered without a change here. The CLI sends the same fields, and the host computes and compares the same digest. The relay parses and records the form from thread C's `commandExecution` items. A delimiter generated by `--print-delimiter` after the brief was written cannot occur inside the brief.

`orbital-control` (on your host, from a release copy):

| Command | Purpose |
|---|---|
| `status` · `engagement create (--codex-thread ID \| --compatibility)` · `engagement show\|close\|rotate-credential` | Engagement |
| `sessions` · `requests` · `show REQUEST_ID [--cutoff TIME \| --cutoff-in DURATION] [--approval-expires TIME] [--allow-instructions PATH\|all]…` | `show` renders the document it would sign, from its bytes: purpose, source session and revision, target (the named session, or the fresh session's allocated id), task id, the full brief with its size and digest, every instruction source the session would load, each in full with its digest and marked included or not, the registered skills, the approval expiry, and the **exact cutoff** in your time zone and in UTC with the time left if the task started now (§6.4) |
| `approve REQUEST_ID [the same options]` · `deny REQUEST_ID` | Re-render, type the first 8 characters of the id, sign those bytes, send |
| `deadline extend TASK_ID --to TIME` | Render and sign an `extend_deadline` document; show the outcome (applied, refused, not propagated, or application unknown), each side's enforced deadline and each side's exit, and a late freeze or an observed late effect on either side, as §6.6 defines them |
| `select SESSION_ID --brief-file F` · `create --purpose P --brief-file F` · `cancel REQUEST_ID` | Changes you initiate; `select` and `create` take `--cutoff`, `--cutoff-in` and `--allow-instructions` like `approve` (default cutoff 30 minutes) |
| `history` · `timeline` · `recover list` · `recover resolve HOLD_ID --as RESOLUTION` | Records and holds; `--as adopt` takes a brief file, a cutoff and `--allow-instructions` like `create` |
| `transition show X` · `transition abort X` | A transition's events, A's process as its end left it, A's drain hold and its release evidence, and the three outcomes of the activation (selection; the target's process, live or not; the first prompt's delivery); abort before admission (D27) |
| `launcher record [--dispatch ID] [--transition ID] [--since T]` · `relay attestations [--thread ID]` | The launcher's record and the relay's attestations, read through the host: ids, digests, gate decisions, freezes, admissions, times; never text or credentials |

### 7.6 Published records

As revision 2, plus `"enforcement": {"launcher": {"reachable", "instance", "claude_code", "open_dispatch", "gate_refusals_since_start"}, "relay": {"reachable"}}`, the current `"transition"` (id and the event it reached) and `"authorization_epoch"` in the snapshot.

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
| `ORBITAL_HOST_SANDBOX_MOUNTS` | host, control | required (`none` when you mount none of yours) | Directories mounted into either agent sandbox; no ORBITAL authority runs from or keeps state under them |
| `ORBITAL_HOST_AGENT_ADDRESS` · `ORBITAL_HOST_RETAINED_TASKS` | host | `127.0.0.1:8765` · `100` | Agent gateway; D15 |
| `ORBITAL_EXECUTOR_URL` · `ORBITAL_EXECUTOR_KEY_FILE` | host | `http://127.0.0.1:8775` · `<state>/executor.key` | Executor link |
| `ORBITAL_LAUNCHER_CONTROL_URL` · `ORBITAL_LAUNCHER_KEY_FILE` | host | `http://127.0.0.1:8780` · `<state>/launcher.key` | Launcher link |
| `ORBITAL_RELAY_URL` · `ORBITAL_RELAY_KEY_FILE` | host | `http://127.0.0.1:8768` · `<state>/relay.key` | Relay link |
| `ORBITAL_LAUNCHER_CLAUDE_BIN` · `ORBITAL_LAUNCHER_RUN_USER` · `ORBITAL_LAUNCHER_PROJECT_ROOT` · `ORBITAL_LAUNCHER_STATE_DIR` · `ORBITAL_LAUNCHER_CGROUP` · `ORBITAL_LAUNCHER_EXEC_URL` | launcher | required (the pinned binary) · `claude-run` · required · `/var/lib/orbital-launcher` · required · `http://host.docker.internal:8776` | The confinement's inputs (§5.7); the launcher refuses to start if a protected path lies under the project root |
| `ORBITAL_LAUNCHER_BIND` · `ORBITAL_LAUNCHER_PORT` | launcher | `eth0`'s address · `8780` | Launcher listener |
| `ORBITAL_EXEC_BIND` · `ORBITAL_EXEC_PORT` | executor | `eth0`'s address · `8776` | Exec service |
| `ORBITAL_ALLOW_OTHER_CREDENTIAL` | launcher | unset | Your override of `credential_not_subscription` (D23) |
| `ORBITAL_EXECUTOR_KEY` · `ORBITAL_EXECUTOR_BIND` · `ORBITAL_EXECUTOR_PORT` · `ORBITAL_EXECUTOR_STATE_DIR` | executor | required · `eth0`'s address · `8775` · `~/.local/state/orbital/executor` | Executor side |
| `ORBITAL_LEFTOVER_GRACE_SECONDS` | executor | `10` | How long processes left by a task's root may run before bounded termination (D17) |
| `ORBITAL_LAUNCHER_QUALIFICATION_FILE` | launcher | `<release copy>/qualification.json` | The record of prompt-release qualification per CLI version, mode and hook-settings digest (D32), installed by you |
| `ORBITAL_FREEZE_MARGIN_SECONDS` · `ORBITAL_CLOCK_DRIFT_PPM` | launcher, executor | `1` · `100` | The freeze margin m and the drift allowance ρ of the time bound (D29) |
| `ORBITAL_CLOCK_ERROR_BOUND` | host | the operating system's reported maximum error, else `1` s | The host's clock error ε, sent with every reading (D29) |
| `ORBITAL_EXEC_USER` · `ORBITAL_TOOL_USER` | executor | `orbital-exec` · `orbital-tool` | The protected worker's two users (OD-17); `serve --check` refuses to serve if the profile does not hold |
| `ORBITAL_BRIDGE_CREDENTIAL_PATH` · `ORBITAL_BRIDGE_URL` · `ORBITAL_CODEX_THREAD_ID` | Codex-side client | `~/.config/orbital/coordinator.credential` · `http://host.docker.internal:8765` · unset | Credential file; URL; thread hint |
| `ORBITAL_OPERATOR_SIGNING_KEY` · `ORBITAL_OPERATOR_IDENTITY` | control | `~/.ssh/orbital_operator` · required | Your key and principal |

---

## 8. Behaviour

### 8.1 Admission at the host service

A delegation is admitted in three steps, so that its authorization is consumed once and the host never holds its lock while it waits on another component (D34). R2 §6.6 runs the same sequence.

1. **Validation and intake**, under the host's lock; the first failure is returned and nothing is recorded:
   1. The coordinator credential authenticates. An open engagement, named by the request.
   2. v1 submissions only on a compatibility engagement (otherwise verified `400 invalid_request`).
   3. A known task id (or, for `propose`, a known request id; R2 adds reply ids): a different payload digest is `task_id_conflict` (`request_id_conflict`). With the same digest, a v2 request returns the record in whatever state it has reached (accepted, deferred, dispatched, settled or closed before dispatch), or after pruning its tombstone; a v1 request returns the retained record, and after pruning verified `409 task_id_conflict` (§7.7), since a v1 record is never shown without its response. An identical resubmission creates nothing, so it needs no attestation and consumes none.
   4. On a bound engagement, a new v2 request that acts for thread C (in R1a `delegate`, `propose`, `withdraw`; R2 adds `reply`) needs an attestation (§5.7): from thread C, unconsumed, still valid, with the request's content digest (`403 attestation_missing`). A v2 `delegate` or `propose` must name its task or request id and the session and revision it targets (`400 invalid_request` otherwise); the digest binds them. The thread hint, if present, must also be C. The host obtains the attestation from the relay before it takes its lock, waiting at most 5 s (`attestation_missing` if none arrives); after intake it reports the consumption to the relay by attestation id, idempotently, so the relay's ledger shows it consumed.
   5. The session and revision the request names are current (`stale_selection`): a command authorized for an earlier selection never reaches a later one, and a stale request gets this answer whatever the slot's state.
   6. Working state admits a task (§6.2). While another task waits between its intake and its dispatch, a new task gets `409 server_busy` (from R2, reason `report_capacity`).
   7. The launcher, executor and relay links are up (`launcher_unreachable`, `executor_unreachable`, `relay_unreachable`), and the engagement's CLI mode is qualified for real briefs (D32; `release_gate_unqualified`).
   8. **Intake**, in one short transaction: the attestation is consumed and bound to the request id, its content digest and its original target (session and selection revision); the task is persisted with that binding, the authority it was admitted under (the coordinator credential's generation and the authorization epoch; from R3, the writer generation) and, from R2, its reservation id. It is now `accepted`: an identical retry returns this record (step 1.3), and a conflicting reuse of the id is refused.
2. **Capacity, outside the lock** (from R2; empty in R1a). The host obtains or reconciles the executor's reservation by the task's reservation id (R2 §6.6). While it waits, nothing holds the host's lock: Stop (R3), a revocation, a cancellation, a settlement and every read proceed. A refusal leaves the task deferred, holding no slot; a grant that arrives for an attempt already closed is refused by its id and never revives it.
3. **Commitment**, under the lock, in one short transaction. The host revalidates from the stored authorization, so the attestation is not needed again and a deferral may outlast its validity: the target session and selection revision are still current; for a delegation, the authority still holds (the coordinator credential not rotated since intake, the engagement open, no hold; from R3, the writer generation unchanged and the terminal live); the slot is free (one reserved for a transition keeps the task waiting until that transition's outcome, after which a committed change makes it `stale_selection`); from R2, both reservations are live. Then it records the dispatch id with `deadline_at` (an ordinary task's computed now, from its timeout; an approved first task's the signed cutoff) and takes the slot; only then does it ask the launcher to open the dispatch by that id. A failed revalidation closes the task before dispatch with its reason (`stale_selection`, `authority_revoked`, from R3 `writer_changed` or `terminal_unavailable`), cancels its grant (R2) and launches nothing. A failure before the opening request is sent (`launcher_unreachable`) closes the task `not_started` with that reason, its slot and grant released; resubmitting it is a new action. A store that cannot be written refuses the step whole (`storage_unavailable`): at intake nothing is recorded, at the commitment the task stays as it was. A lost answer is reconciled by the dispatch id before the slot is released or anything is retried (§8.6). The response is 202, with the task's state.

For an approved first task, intake is your consumed decision (event 1, §8.4), which keeps its signed first-task id and cutoff; its capacity is step 2's; and its commitment is the authority to end A (event 2a), rechecked by §6.6's list alone, since your signed decision is its authority (a rotation of the coordinator credential does not touch it). Its dispatch opens only after A's exits are confirmed (event 2b).

### 8.2 Dispatch

1. The host sends `open_dispatch` to the launcher and `open_tools` to the executor, each with the next sequence number, the dispatch id and `deadline_at`. A lost response is asked for by id before anything else.
2. The launcher:
   - verifies authentication, epoch and sequence, and refuses if its slot is busy;
   - refuses a real brief on a CLI mode whose prompt release is not qualified (D32, `release_gate_unqualified`);
   - persists the dispatch and holds the prompt's bytes, which it writes into the process's standard-input pipe only after its `SessionStart` gate has admitted S and its own evaluation of step 3's conditions has passed (D5);
   - starts `[claude_bin, *claude_args, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--setting-sources", "user", "--strict-mcp-config", "--mcp-config", <launcher file>, "--resume", S]` under its confinement (§5.7, D23), with an explicit environment and the dispatch's exec token for its exec client.

   Nothing in `orbital_core` starts `claude` otherwise, apart from `--version`.
3. **The release check (D28).** The `SessionStart` gate admits the session's start only for S with the expected source. The `UserPromptSubmit` gate then releases the prompt only when all of these hold, each from the launcher's own records:
   - **binding:** the dispatch is open at the launcher, with the engagement, Codex thread, selection revision and target S the host sent; for an activation, also your signed decision bytes, which the launcher verified itself (§6.4), naming the same thread, source revision, target, brief and context;
   - **process:** the hook's caller, by its peer credentials, belongs to the dispatch's cgroup, the one incarnation the launcher started for it;
   - **session:** the `SessionStart` record and the hook's own session id and transcript path name S;
   - **prompt:** its digest equals the dispatch's, and its first line is nothing the pinned CLI interprets locally (a `/` command or another prefix F-1 lists), apart from R2's worker invocation in the form its Phase F confirms; the host refuses such a prompt at admission (`input_reserved_prefix`);
   - **context:** as §6.4 states, `init` included where it arrives before the gate;
   - **time:** the cutoff lies more than m ahead of the launcher's time bound (§6.6);
   - **control:** no abort, freeze or Stop is recorded for the dispatch.

   The launcher evaluates the same conditions itself before it writes the bytes (D5); the gate's evaluation at submission is the one recorded as the release. The released prompt's `prompt_id` is recorded with the release. A prompt the gate refuses never leaves on a mode qualified by its fail-closed evidence (D32), and the record shows it.
4. **Admission** is the launcher's record of a provider-originated response to that prompt (D26). Where `init` arrives after the release, it must report S and match the context; otherwise the process is frozen and killed, the task fails `session_mismatch` or `context_changed_after_release`, delivery is unknown, and work is held.
5. On exit, R1's success rule applies to the final `result`, which must report S. `--resume` of a session Claude cannot find gives `session_unavailable`.
6. **Leftovers.** Worker-side processes of the task's tree still running after the root has exited are recorded in `leftover_pids`, and the state becomes `draining`. The slot stays taken, for a task on the same session too.
   - At the earlier of `ORBITAL_LEFTOVER_GRACE_SECONDS` (10 s) after the root's exit and the task's `deadline_at`, the executor ends them: SIGTERM, then SIGKILL after 5 s. At the deadline they are frozen first (§6.6).
   - It reaps them and reports termination verified, so nothing of the task's worker side runs more than 5 s past its deadline.
   - If it cannot confirm their exit (for example, a process in uninterruptible sleep), it opens `leftover_running`, and the slot stays taken until you resolve it.

   Nothing of the launch side outlives the root: its cgroup is killed with it.
7. The host settles the task from its result as soon as it has it, and closes the dispatch at the launcher and the executor. It releases the slot only when termination is verified (§6.7), then applies a deferred transition when its conditions hold.

### 8.3 Requests and decisions

- **Request** (Codex): attested (§8.1); a switch names a known `available` session other than the current one; both kinds have a purpose and a next input.
- **Decision** (you), checked in this order: known `decision_id` → stored response; document version implemented and no unknown field (`decision_unsupported`); `authorization_epoch` is the current epoch (`epoch_superseded`); signature for `decided_by`, namespace `orbital-decision@v1`, trusted as of `decided_at`, within the skew window (`decision_signature_invalid`); request exists and is pending (`request_not_pending`); not expired; for a decision with a first task, `execution_cutoff_at` still ahead (`cutoff_passed`) and `approval_expires_at` not after it (`decision_invalid`); operation, target, engagement, purpose, brief bytes, digest and first task id equal the request's (`decision_mismatch`); the authorized context well formed, its skills registered (`decision_invalid`); source session and revision equal the request's and the current selection (`stale_decision`); the CLI mode the target will run in qualified for real briefs (D32; `release_gate_unqualified`). Then recorded and consumed, once. An `extend_deadline` decision is checked by §6.6's rules instead of the request rules.
- `deny`, `cancel_deferred` and Codex's attested `withdraw` close the request until the authority to end A is recorded (§8.4 step 2); after it they are refused, and Abort activation (D27) is the control that stops B.
- Changes you initiate are signed decisions with `request_id: null`, checked the same way.
- Nothing else is consent: not a brief, a Codex message, a worker report, an earlier decision, an attestation, a gate event, or silence.

### 8.4 Applying a selection change

Every approved creation, switch, return or adoption is a transition X with three observable events: your approval to attempt it (event 1), the host's authority to end A's process (event 2, which also opens B's dispatch once A has ended), and the admission of B's first request (event 3). Your one signed decision covers all three; no second signature is asked. A stays selected throughout, and nothing is replayed or restarted automatically at any point.

1. **Event 1, `decision_verified`, then wait.**
   - Your decision is recorded and consumed; X is `pending`. The launcher receives the signed bytes with B's `open_dispatch` (step 4) and verifies them before starting B.
   - While `working` or `draining`, the change waits and running work continues. A stays selected and usable: its process, its running work and, from R3, your control of its terminal are untouched, and every read and, from R3, Stop keep working; only new delegated tasks are refused meanwhile (`server_busy`, reason `transition_pending`, §6.2), so the change is not starved. From R2 the host obtains both capacity reservations meanwhile, outside its lock (R2 §6.6).
2. **Event 2a, `drain_authorized`: the authority to end A.**
   - Preconditions; while one is unmet, X waits (`transition_pending`): no running root; A's model quiescent (launcher); A's worker-side processes ended (§6.7); from R3, no person holding A's terminal and no control command on A committed and not yet applied; from R2, both reservations held (one lost is obtained again outside the lock).
   - In the transaction that records the authority, the host verifies the preconditions again and rechecks §6.6's list: X still pending, neither cancelled nor superseded; the epoch; the approval expiry; the signed cutoff more than m ahead; the selection revision; the CLI mode B will run in qualified for real briefs (D32); the target as signed, for a switch, return or adoption also its transcript present in the launch sandbox, held by no other process and matching the signed `history`; the task id unused (no dispatch for it has ever opened), the brief and the context; in R4, no revocation of the signing device earlier in its order (R4 §7.7). A's writer generation, read in the same transaction, is bound to the authority.
   - If any fails, X closes `superseded`, `expired`, `cutoff_passed`, `cancelled`, `stale`, `release_gate_unqualified`, `session_unavailable`, `history_mismatch` or, in R4, `denied: revoked_before_commit`, and nothing changes: A keeps its process and stays usable, and B never starts.
   - Otherwise, in one transaction in the host's order, it records its authority to end A, bound to X, to A's process incarnation where one is live and, from R3, to its writer generation. The same transaction reserves the slot for X and opens **A's drain hold** (`drain_pending`): a durable record bound to a fresh drain id, to X, and to the incarnation and writer generation the authority names, which holds the slot and fences new work on A until its release evidence (step 3), whatever becomes of X. From here new tasks, prompts under A's dispatches and, from R3, input, Take Control and restart on A's terminal are refused, and another transition's authority waits (`transition_pending`). A cancellation, or in R4 a revocation, ordered after this point no longer stops the drain (R4 §7.5: the commitment wins).
3. **A ended.**
   - The host sends `drain_session` to the launcher. Immediately before acting, the launcher rechecks that A's process incarnation and writer generation are the authorized ones and that no takeover, Stop or freeze was applied to A since. A takeover ordered before the authority makes it stale (`not_applied: stale_fence`): the launcher records that final outcome for the drain's id, so the drain never applied and no copy of it can act, which releases the drain hold (release (b) below): A is untouched, the slot and the fence on A are released, and X, unless it has closed meanwhile (an abort, step 7), waits again (`transition_pending`) until A is quiescent and a fresh authority is recorded.
   - Otherwise the launcher detaches A's writer (from R3: writer none, generation +1), ends A's process (from R3: `/exit`, then its cgroup killed after 5 s; in print mode no A process is live between tasks), and has the exec service end A's worker-side processes (D17).
   - Both exits are confirmed (kernel facts under S-LW) and recorded with X, so A's process state is known whatever happens to B. An exit that cannot be confirmed holds `leftover_running`, and B does not start until you resolve it.
   - **A's drain hold is released on evidence only.**
     - (a) The drain applied and both of A's exits confirmed: its Claude process (the cgroup empty) and its worker-side tools, enrolled servers included (the exec service; kernel facts under S-LW); where no A process was live (print mode), the launcher's record of that and the exec service's of A's tools ended. A then stays selected with no live process, and nothing restarts it: in print mode its next task starts a process as every task does, and from R3 its terminal is restarted only by your explicit `terminal.restart` (R3 D11).
     - (b) The launcher's final record that the drain never applied: refused (`not_applied: stale_fence`), or revoked by its id (`revoke_drain`, used when a restart voids the drain, §6.6), after which every copy of it is refused by its id and, after a restart, by its earlier epoch. A then keeps its process and stays usable.
     - Nothing else releases it: not a timeout, a missing acknowledgement, an empty or unreadable record, the link down, X's closure, a restart, or a resolution of `leftover_running` that confirms no exit. The hold is durable: after a host restart, a reconnect of the launcher link or, from R3, of a monitor, it is shown again and reconciled by the original transition id and the drain's id before anything else. After a reconnect the host resumes the drain by its id, which the launcher applies at most once; after a host restart §6.6's cases decide, the drain revoked unless the launcher's record shows it begun or applied.
     - While it holds, status reads, reconciliation and the exact-target recovery Stop (from R3, the `process` Stop bound to X and A's incarnation, R3 §6.5 and §6.7) stay available; everything step 2 fences stays refused: a new task or other successor dispatch on A, prompts under A's dispatches and, from R3, ordinary input, Take Control and a restart on A's terminal; once X has closed, with `selection_held`, reason `drain_pending`.
     - A copy of the drain that arrives after the release, delayed or duplicated, is answered from the launcher's record by its id and never acts on a successor, whose later incarnation or writer generation would make it `stale_fence` in any case.
4. **Event 2b, `dispatch_opened`.**
   - With A's exits confirmed, the host rechecks the decision's time and target conditions: the approval expiry; the cutoff more than m ahead; the target (step 2's checks again); the task id unused; both reservations live (one lost is obtained again outside the lock, X waiting under its cutoff). The authority to end A never extends the decision: if any fails, X closes (`expired`, `cutoff_passed`, `stale`, `session_unavailable`, `history_mismatch`), A stays selected with its process ended, B never starts, and its first prompt was never released, since no dispatch was opened.
   - Otherwise, in one transaction, the dispatch is recorded with the signed cutoff as `deadline_at`, then opens. The launcher refuses it if its own time bound places the cutoff within m (`cutoff_passed`). A stays selected and inactive.
   - The next input is launched with `--resume <target>` for a switch, return or adoption; a create uses the id reserved with the decision.
   - When X closes, at this step or any other, its own record closes at once, and the slot and the fence on A are released only when nothing else holds them: A's drain hold keeps both until its release evidence (step 3), and a dispatch of B's keeps the slot until B's exits are verified (step 7). At this step A's exits are already confirmed and the drain hold released, so X's closure releases the slot and the fence. A's process, if ended, stays ended.
5. **Activation and event 3.** The launcher starts the target and releases the first prompt only through its release check (§8.2). One of three outcomes follows, and the transition records three separate facts about it, beside A's process state from step 3: the **selection** (committed or not), the target's **process** (not started, running, frozen, exit confirmed or exit unknown), and the first prompt's **delivery** (`not_released`, `admitted`, `provider_error` or `unknown`):
   - **Admitted.** The launcher records a provider-originated response start to the released prompt (D26). The record is bound to the engagement, the Codex thread, the selection revision, X, the dispatch, the process incarnation, the target session, the released prompt id, the brief digest, the context digest and the cutoff. The host then commits the revision and the transition in one transaction, and the input continues as the target's first task. Start-up, `init`, `SessionStart`, the prompt's release, a terminal write, a hook carrying the prompt id and silence never commit.
   - **Failed**, on a positive record of any of these: the process could not start; Claude Code reported a start-up failure; the release check refused (delivery `not_released` under D32's condition, otherwise `unknown`); the provider answered the prompt with an error and no response (delivery `provider_error`). A stays selected; the dispatch closes; the refusal is shown to you and to Codex.
   - **Uncertain**, on anything else after the release, or after the bytes were handed over on a mode qualified only by the barrier (D32): the launcher restarted without its record of the response; the process is gone with neither a response nor an error; no response within the start-up allowance (120 s in print mode; R3 §6.5 sets a terminal's), after which the launcher freezes and ends the process. Delivery is `unknown`. Hold `activation_uncertain`: nothing is committed, the reserved id stays reserved, no other root starts, and nothing is replayed. You and Codex see A still selected, A's process state (in print mode none between tasks; in R3 ended at step 3), and the delivery uncertainty.
6. **Lost acknowledgements.** The host asks the launcher by transition id (`GET /l1/transitions/<X>`) before anything else. The launcher's record decides: whether A's drain was applied and with which exits, then `admitted`, `failed`, `aborted`, or still in progress. While neither side can establish it, the hold stays. The first input is never sent twice, and no earlier session is restarted automatically. A missing transcript entry, an empty response, the process's exit, a reboot or elapsed time never turns an `unknown` delivery into `not_released`.
7. **Abort before admission (D27).** `orbital-control transition abort X`; from R3 the app's Abort activation also carries B's process incarnation and control generation.
   - **Before B's dispatch opens**, the host orders the abort against the authority to end A (event 2a) and against B's dispatch (event 2b) in its own order: one transaction each, under its lock; in R4, the durable order of R4 §7.5.
     - *Ordered before the authority:* X closes `aborted`; nothing of A was touched, and A stays usable.
     - *Ordered after it, with B's dispatch definitively unopened* (none recorded, or the launcher's answer for its id tombstones it): the abort is acknowledged at once (`applied`). X closes `aborted`, and no dispatch is ever opened for it, so B never starts for X; delivery `not_released`, on that positive record. A stays selected. The authority to end A is not withdrawn: A's end completes, and A's drain hold keeps the slot and the fence on A until its release evidence (step 3), refusing every successor dispatch on A and, from R3, ordinary input, Take Control and a restart on A while the drain can still act.
     - *Ordered after it, with B's dispatch recorded and its opening unknown:* reconciliation by dispatch and transition id comes first (`dispatch_open_unknown`, §8.6). If the dispatch opened, the abort follows the next bullets; if it never did, as above.
   - **Once the dispatch is open**, the abort reaches the launcher, which serializes it with the release and the admission record, as follows.
   - **First the freeze.** The launcher freezes B's process (the kernel confirms), then reads everything B had already written: its output and its transcript.
   - **No admission among it:** the launcher records `aborted`. From then on its gates refuse every prompt, tool and compaction of X. It kills B and has the exec service freeze and end B's worker-side tools; the slot stays held until their exit is verified. A stays selected; X closes `aborted`. Its delivery fact: `provider_error` if what B had written holds a verified provider error with no response; otherwise it depends on the release:
     - *the gate had not released the prompt* (its record shows no release, and the abort was recorded before one could happen): `not_released`, only with a positive record that the brief never left: the launcher never wrote the prompt's bytes, or, on a mode qualified by its fail-closed evidence (D32), its gate refused them or none was released before the abort closed the dispatch; otherwise `unknown`;
     - *the gate had released it:* `unknown`. The provider may have received the prompt and be slow to answer; B's process, now ended, can no longer show it, and nothing later can. The prompt is never sent again.
   - **Admission already written or recorded:** the abort is refused as stale (`not_applied: admitted`) and never becomes a Stop. Before thawing B, the launcher rechecks the cutoff by its time bound and the control state (no Stop, takeover or other freeze recorded meanwhile; the same control generation). If any of them has changed, B stays frozen and that action applies. Otherwise B is thawed and selected, and you can Stop it with a fresh command (R3).
   - **Retirement and quarantine (D31).** A closed attempt (aborted, failed, or discarded at step 8) retires X and its dispatch. Only a fresh target's id, allocated for X and never committed, is retired with them. An existing target (a return, a switch, an adoption) keeps its id. Once the attempt's process has ended, the launcher compares the target's transcript with its trusted head and moves whatever the attempt appended beyond it (a prompt, a partial answer, or anything Claude Code wrote at start-up) into a quarantine file it owns, leaving the transcript at that head. The quarantine is kept as evidence, never resumed and never selected. So a later, freshly approved return to the same session resumes it from its trusted history, and its history check passes. A rejected native `/resume` of an existing session (§5.7) is treated the same way.
8. **Resolving `activation_uncertain`.** Reconciliation by X comes first; only a positive record ends the uncertainty, and a delivery that stays `unknown` stays so in the record.
   - `--as adopt` starts an adoption of that session, with a first input you give, under a new decision and a new transition whose `history` pins the transcript as it is, any unverified addition included, which you see before you sign.
   - `--as discard` keeps the previous selection and closes X: a fresh target's id is retired; an existing target keeps its id and its trusted history, the attempt's additions quarantined (D31).
9. Every event is written to the timeline with X.

### 8.5 One working root

- The host's and the launcher's slots admit one root; every path takes both. Nothing in `orbital_core` launches `claude` but the launcher, apart from `--version`.
- **Prevention** is the launcher's (§5.7). Claude Code starts only there, only for an open dispatch, kernel-confined, and its gates freeze any session it did not authorize. A copy elsewhere has no route and no login: contained, as your OD-16 defines it (K-LOCAL).
- **The slot is kept** until termination is verified (§8.2): a process left by the prior root blocks the next task, on the same session too.
- **Detection supplements it**; all of it is agent-writable evidence.
  - `nested_run`: a Claude Code process under the exec service's subreaper (identified by its executable or by a session file it writes). It is a contained copy (K-LOCAL), reported to you and to Codex, never prevented. The slot stays held while it runs, since it is one of the task's processes.
  - `foreign_run`: a Claude Code process in the worker sandbox outside every dispatch's tree. Under OD-17 none can exist; one seen means the profile does not hold, and opens `profile_violation`, which stops admission until you resolve it.
  - Other Claude Code processes, such as the worker sandbox's own agent, are listed and hold nothing.
- **Provider tool restrictions supplement it** where you allow them: a managed deny rule for `Bash(claude …)` (bypassable, so never relied on) and, optionally, Claude Code's own tool sandbox.
- `claude_args` may not contain session-changing, credential-changing, context-changing or contract flags: R1's list plus `--fork-session`, `--no-session-persistence`, `--bg`, `--background`, `--worktree`, `-w`, `--remote-control`, `--cloud`, `--teleport`, `--environment`, `--desktop`, `--from-pr`, `--replay-user-messages`, `--include-partial-messages`, `--json-schema`, `--tmux`, `--settings`, `--setting-sources`, `--bare`, `--safe-mode`, `--system-prompt`, `--append-system-prompt` and their `-file` forms, `--plugin-url`, `--add-dir`, `--plugin-dir`, `--mcp-config`, `--strict-mcp-config`, `--agents`, `--agent`, `--system-prompt-snapshot`, `--exclude-dynamic-system-prompt-sections`. The launcher passes its own `--setting-sources`, `--strict-mcp-config`, `--mcp-config`, `--include-partial-messages` and, from R2, `--plugin-dir`.

### 8.6 Persistence, recovery, supervisors, storage and rollback

- **Intent before effect.** The host persists a task, decision or command before acting. The launcher records a dispatch, a gate decision and an admission before acting on or reporting it. The executor persists a dispatch's tools before running them. A failed write refuses the operation (`storage_unavailable`).
- **Start-up check.**
  - The host service and `orbital-control` refuse to start if their package directory, interpreter, state, socket or trusted signers lie under a directory in `ORBITAL_HOST_SANDBOX_MOUNTS`, or if that variable is unset.
  - The launcher refuses to start if any of these resolve under the project tree or any mount an agent sandbox can write (§5.3): its state, its key, its release copy, Claude Code's binary, managed settings, the user configuration, the transcripts, the credential file.
  - S-LG2 verifies the provisioning.
- **Start of the host service:** host lock; open the store; run migrations (refusing a newer store); verify every recorded decision against the trusted signers as of its time (`integrity_failure` otherwise); begin a new authorization epoch and supersede every decision not yet applied (§6.6), one that reached the authority to end A only once the launcher's record for it is reconciled (§6.6's four cases), an open drain hold staying until its release evidence (§8.4 step 3); reconnect to the launcher, then to the executor and the relay; only when they are reconciled without a restore being detected do the superseded requests return to `pending` (otherwise §6.6's restore rule applies).
- **Dispatch opening.** The host records the dispatch id with its task and its `deadline_at` before asking the launcher to open it; the launcher opens by id, idempotently, and records the opening before answering. A lost answer is reconciled by asking for that id: **open**, the host either proceeds or closes it and waits for the closure to be confirmed; **never opened** (an intact record without it), the query also tombstones that id at the launcher, so an opening request still in flight is refused, and the host may release the slot, or retry under a new id, recorded on the task with the earlier attempts, after repeating §8.1 steps 2 and 3 (from R2, a new grant for the new attempt, obtained outside the lock; for an approved first task, §6.6's rechecks, the cutoff included) with the recorded `deadline_at`, never a recomputed one; **unreachable**, hold `dispatch_open_unknown`, with the slot kept. No second dispatch is ever opened for a task while the first may be open, and a dispatch starts at most one process: a replayed `start` returns the record, and one after the process ended is refused (`dispatch_consumed`).
- **Record integrity.** The launcher reports the first admission of each dispatch, and every gate refusal, to the host as notices, which the host persists before acknowledging. The launcher record carries an instance id and a gap-free sequence, and the host keeps the last it has seen. A record whose instance changed or whose sequence went backwards is treated as unavailable (hold `integrity_failure`). A dispatch the host recorded as admitted is never treated as `not_started`, whatever a record shows.
- **Reconciling an unacknowledged command N** (its response was lost, or the launcher or the executor restarted). The launcher's records are independent. The executor's are evidence only: a restored executor store can show sequence N−1 even though N ran, so matching sequences never prove that N did not run.

| Evidence | Result |
|---|---|
| The launcher reports N applied | Use its reported outcome; nothing re-sent |
| The launcher record, intact by the rule above, shows N's dispatch **closed** with no process started, with the prompt's bytes never handed over, or, on a mode whose gate is shown failing closed (D32), with **the prompt never released** by its `UserPromptSubmit` gate; and the host holds no admission notice for it | The prompt never left, so no turn happened. The task fails `not_started` (a start-up hook may have run; that is not a turn), or, if it was a create or switch, the activation failed. A new attempt is a new dispatch under a new command id, never a silent re-send. |
| The launcher record shows the prompt released, or its bytes handed over on a mode qualified only by the barrier (D32), with no response recorded, and the process gone | The provider may have taken the request, which the launcher cannot see: `unknown`, hold `outcome_unknown` (for an activation, `activation_uncertain`); never `not_started`, never re-sent |
| The launcher record shows a response to N's prompt | A turn happened. Never re-sent. Outcome from evidence: a live process of N's dispatch → `orphan_running` hold; process incarnation checkable and gone → `confirmed_exit`; otherwise `unknown` |
| The launcher record is unavailable, or N's dispatch cannot be closed | `unknown`; hold `outcome_unknown`; conflicting work fenced |
| The launcher or the executor reports a command or sequence the host has no record of (a restored host store) | Hold `integrity_failure`; the host imports their facts as evidence; no new command until you resolve it |
| An activation was in progress | §8.4 steps 5 and 6, by transition id |

Silence never establishes anything. Only a positive record ends uncertainty: the launcher's record, or for the worker side the executor's.

- **Competing supervisors:** a second host service, launcher, executor or relay refuses to start; one holding an older epoch is fenced.
- **Disk pressure:** admission and dispatch stop while a store cannot be written; the condition is published.
- **Rollback:** older code refuses a newer store; tombstones, decision ids, transition ids, command ids and attestation ids survive pruning, so a replay after pruning never runs twice.
- A missing transcript, an unavailable session, a quota reset or a lost connection never creates or selects a session, and no turn is ever appended to recover a result.

### 8.7 Logging and timeline

Logs record ids, sizes, statuses and durations; never prompts, briefs, responses, credentials or signatures. The timeline records admission, attestation consumption, dispatch open and close, gate refusals and freezes, commands, launch, `init`, admission records, settlement, leftovers and their termination, requests, decisions, transition events (verified, drain authorized, A ended, dispatch opened, admitted, committed, failed, aborted, uncertain), A's drain hold opened and released with its evidence, each task's intake and commitment, deferral, expiry, cutoffs passed, extensions and their outcomes, supersession at a new epoch, cancellation, holds, epochs, start and stop.

---

## 9. Package layout

`+` new, `~` changed. Paths below `orbital_core/`.

```
bridges/
  models/
    + engagement.py · claude_session.py · session_state.py · working_state.py · selection_snapshot.py
    + selection_transition.py · transition_kind.py · transition_event.py · session_request.py · request_kind.py
    + request_state.py · operator_decision.py · decision_verdict.py · decision_context.py · task_record.py
    + dispatch_state.py · outcome_class.py · recovery_hold.py · hold_kind.py · capabilities.py · executor_command.py
    + launcher_command.py · attestation.py · dispatch_grant.py · process_incarnation.py · admission_record.py
    + time_bound.py · delivery_outcome.py
    ~ error_code.py · ~ utils.py
  executor/  + process_inspector.py
             ~ process_output.py · ~ process_runner.py · ~ claude_code_executor.py (no longer launches Claude Code)
             ~ utils/process_runner.py · ~ utils/claude_code_executor.py
  server/    + json_request_handler.py · + scope_lock.py · + executor_store_schema.py · + exec_service.py · + tool_tree.py
             ~ request_handler.py · ~ task_registry.py · ~ task_supervisor.py · ~ bridge_server.py
             ~ server_config.py · ~ errors.py · ~ utils.py
  client/    + session_client.py · + utils/session_client.py · ~ client_config.py
  cli/       + delegate_command.py · task_command.py · selection_command.py · propose_command.py
             ~ main.py · ~ utils.py · ~ serve_command.py · ~ __init__.py
  ~ utils.py · ~ __init__.py
host/        + __init__.py · __main__.py · main.py · host_config.py · host_service.py · host_lock.py
             + store_schema.py · authority_store.py · session_authority.py · decision_verifier.py · transition_coordinator.py
             + agent_server.py · agent_request_handler.py · operator_server.py · operator_request_handler.py
             + executor_link.py · launcher_link.py · codex_link.py · recovery_reconciler.py · authorization_epoch.py · utils.py
launcher/    + __init__.py · __main__.py · main.py · launcher_config.py · launcher_service.py · launcher_store.py
             + process_owner.py (cgroup, Landlock, PDEATHSIG, users) · landlock_rules.py · launch_check.py
             + session_gate.py · hook_command.py · exec_client.py · shell_shim.py · git_shim.py
             + admission_tracker.py (stream, transcript, hooks) · context_inspector.py · history_chain.py · deadline_keeper.py
             + quarantine.py (attempt tails moved aside, D31)
             + control_server.py · utils.py
codex/       + __init__.py · __main__.py · main.py · relay_config.py · relay_service.py · relay_store.py · relay_server.py
             + relay_request_handler.py · app_server_process.py · app_server_link.py · websocket_client.py
             + tui_proxy.py (thread lock) · attestation_ledger.py · utils.py
control/     + __init__.py · __main__.py · main.py · control_config.py · control_client.py · decision_signer.py
             + status_command.py · engagement_command.py · sessions_command.py · requests_command.py
             + decide_command.py · select_command.py · create_command.py · cancel_command.py · transition_command.py
             + history_command.py · timeline_command.py · recover_command.py · launcher_command.py · deadline_command.py · utils.py
~ __init__.py (orbital_core's docstring)
pyproject.toml (~): console scripts orbital-host, orbital-launcher, orbital-codex, orbital-control
```

Layering:
- `models`, `auth` and `bridges/utils.py` depend on nothing else.
- `launcher` and `codex` depend on `models`, `auth`, `bridges/utils.py` and the shared request base.
- Nothing in an agent sandbox imports `host`, `launcher` or `control`.
- The relay (`codex`), which runs in the Codex sandbox, imports neither `host` nor `launcher`.
- A gateway (`gateway/`) is not planned (§5.8).

**117 new files, 22 changed**, plus `pyproject.toml`. The relay's R3 part adds to `codex/` later.

---

## 10. Implementation phases and commit plan

Working rules: Python in `.venv` (3.14), the harness also on 3.11 and 3.12; every phase passes `ruff check`, `ruff format --check`, strict `mypy` and its temporary tests (and all earlier ones); one file per commit; `git var GIT_AUTHOR_IDENT` checked first; a failed gate stops the work and is reported.

| Phase | Requirement | Files (one commit each) | Exit gate (planned tests) |
|---|---|---|---|
| 0 | — | `~ plans/R1a.md` (this revision) | G0: your approval (D19, D24 and D25 settled by OD-13, OD-16 and OD-17); no live-run decision needed |
| 0.5 | D12 | none: **you** run R1's re-test A-1, A-2, A-3 on the unchanged R1 code | Your results recorded |
| F | R1a-02, 04, 05, 06; OD-1 | none (G2 only): §11.1, inside network namespaces, the launch side reaching the provider only through a test-only recording relay; then `~ plans/R1a.md` with the results of LG-1, LG-3, LG-7, LG-9, F-10 and print mode's release qualification (RG-1 … RG-3), written as the qualification record for the pinned version, which Stage R's launcher uses and you install (S-LG2) | Your review |
| 1 | **R1a-01**, OD-8 | `+` the 28 models; `~ models/error_code.py`, `~ models/utils.py`; `~ bridges/utils.py`; `+` every `host/` file except `recovery_reconciler.py` and `transition_coordinator.py`; `+ server/json_request_handler.py`; `+` all 14 `codex/` files (the relay, its app-server process and link, the TUI proxy's thread lock, the attestation ledger); `+ launcher/__init__`, `__main__`, `main`, `launcher_config`, `launcher_service`, `launcher_store`, `control_server`, `utils`; `+` `control/` `__init__`, `__main__`, `main`, `control_config`, `control_client`, `decision_signer`, `status_command`, `engagement_command`, `sessions_command`, `select_command`, `launcher_command`, `utils`; `~ pyproject.toml` | UT-ENG, UT-STORE, UT-SIGN, UT-ATT, UT-EPOCH (documents and their epoch); IT-01a |
| 2 | **R1a-02**, OD-1 | `~` executor `process_output`, `process_runner`, `claude_code_executor`, `utils/process_runner`, `utils/claude_code_executor`; `+ server/scope_lock.py`, `+ server/executor_store_schema.py`, `+ server/exec_service.py`, `+ server/tool_tree.py`; `~ server/request_handler.py`, `task_registry.py`, `task_supervisor.py`, `bridge_server.py`, `server_config.py`, `errors.py`, `utils.py`; `~ host/session_authority.py`, `executor_link.py`, `launcher_link.py`, `agent_request_handler.py`; `+ launcher/process_owner.py`, `landlock_rules.py`, `launch_check.py`, `exec_client.py`, `shell_shim.py`, `git_shim.py`, `hook_command.py`, `session_gate.py` (start and prompt gates), `admission_tracker.py`; `~ launcher/launcher_service.py`; `+ client/session_client.py`, `+ client/utils/session_client.py`, `~ client/client_config.py`; `+ cli/delegate_command.py`, `+ task_command.py`, `+ selection_command.py`, `~ cli/main.py`, `~ cli/utils.py`, `~ cli/serve_command.py`; `+ control/create_command.py`, `~ control/main.py` | UT-DISP, UT-LAUNCH, UT-GATES (start and prompt), UT-RELEASE, UT-ADMIT, UT-TIME; IT-01; IT-05b (intake, hold and rotation); IT-08 |
| 3 | **R1a-03** | `~ host/session_authority.py`, `agent_request_handler.py`, `operator_request_handler.py`; `~ codex/attestation_ledger.py` (propose and withdraw forms); `~ client/session_client.py`; `+ cli/propose_command.py`, `~ cli/main.py`; `+ control/requests_command.py`, `+ decide_command.py`, `~ control/main.py` | UT-DEC (part); IT-02, IT-03 (requests and decisions) |
| 4 | **R1a-04**, OD-12, OD-14 | `+ host/transition_coordinator.py`; `~ host/session_authority.py`, `authority_store.py`, `launcher_link.py`; `+ launcher/context_inspector.py`, `+ history_chain.py`, `+ deadline_keeper.py`, `+ quarantine.py`; `~ launcher/session_gate.py` (activations, context, aborts), `~ launcher/control_server.py`; `~ server/exec_service.py` (deadline and freeze); `+ control/cancel_command.py`, `+ control/deadline_command.py`, `+ control/transition_command.py`, `~ control/main.py` | UT-DEC, UT-SEL, UT-HANDOFF, UT-CUTOFF (without restarts), UT-EPOCH (supersession); IT-02, IT-03 (complete), IT-03b, IT-03c, IT-05b (complete: the committed switch during the hold), IT-13, IT-13b, IT-13c, IT-15, IT-15b |
| 5 | **R1a-05**, OD-1 | `+ executor/process_inspector.py`; `~ executor/claude_code_executor.py`, `~ executor/utils/claude_code_executor.py`; `~ server/task_supervisor.py`, `server_config.py`, `exec_service.py`, `tool_tree.py`; `~ host/session_authority.py`; `~ launcher/session_gate.py` (session and configuration changes), `~ launcher/process_owner.py` | UT-SLOT, UT-GATES (all), UT-EVIDENCE; IT-04, IT-10, IT-10b, IT-11c, IT-14, IT-16 |
| 6 | **R1a-06** | `+ host/recovery_reconciler.py`; `~ host/host_service.py`, `executor_link.py`, `launcher_link.py`, `codex_link.py`, `authority_store.py`; `~ launcher/launcher_store.py` (reconciliation reads); `~ server/task_registry.py`, `request_handler.py`; `+ control/recover_command.py`, `~ control/main.py` | UT-REC; IT-05, IT-09, IT-11, IT-11b; UT-CUTOFF and UT-EPOCH (restarts and restores) |
| 7 | **R1a-07** | `~ host/agent_request_handler.py`, `operator_request_handler.py`; `~ cli/selection_command.py`; `+ control/history_command.py`, `+ timeline_command.py`, `~ control/main.py` | UT-SNAP; IT-06 |
| 8 | **R1a-08** | `~ host/agent_request_handler.py` (v1 policy, mapping, retention answers), `~ client/session_client.py`, `~ bridges/__init__.py`, `~ bridges/cli/__init__.py`, `~ orbital_core/__init__.py` | V1-REG; IT-06, IT-07; PKG-1a; SA-1a; CLI-1a |
| 9 | all | fixes only | G1: whole matrix on 3.14, 3.11, 3.12 |
| 10 | all | fixes only (G2 only) | L-1 … L-7 |
| 11 | — | `~ README.md`, `~ docs/bridges.md`, `+ docs/sessions.md` | Your review |
| 12 | — | `~ plans/R1a.md` (verification status, gate results) | Report |
| 13 | — | your acceptance S-0 … S-7 | G3 |

About **117 `add:` and 67 `change:`** code commits (counting `pyproject.toml`), 3 documents, plus plan revisions.

---

## 11. Verification plan

Every test below is **planned**; none has run. Facts already verified are in §2.3 with their evidence. The launcher has its own evidence path: its gates LG-1 … LG-10 (§5.7), the enforcing fixtures here, Phase F and Stage R through the real launcher, and your S-LG steps.

### 11.1 Live Claude budget (P1, not granted)

Runs counted as §3.3 defines, nested starts included.

| Activity | Runs | Content |
|---|---|---|
| Phase F | ≤ 11 | Every start reserves its unit first (§3.3). All inside network namespaces (`unshare -rn`, verified to leave only `lo`). The launch side (the real launcher, Claude Code as a separate user under real Landlock and cgroups) has one route: a Unix-socket bridge to a test-only recording relay in `.tmp/r1a/`. The launcher runs under its test profile (D32), since print mode is not yet qualified. The relay passes your login's requests to the provider unchanged and records their times and sizes, never header values or bodies. The worker side (the real exec service) has no route at all. **RG-1, RG-2, RG-3** (3, run right after F-1, whose record of the order tells when the launcher can write the bytes, and before any other run): print mode's prompt release (D32). Each starts `claude -p` with a harmless prompt ("Reply with OK") under the launcher's test profile with the production hook settings, and makes ORBITAL's `UserPromptSubmit` hook fail only after the launcher has written the bytes (after `SessionStart`, or at start where F-1 shows print mode reads standard input first): in RG-1 the hook times out, in RG-2 it crashes, in RG-3 it cannot reach the launcher's socket, cut for that hook alone. A run passes only with three records: the launcher's record of the bytes written; the hook wrapper's record of its invocation with the intended failure; and zero prompt-carrying model requests at the recording relay, which classifies requests by endpoint path (never bodies or headers) and keeps start-up and authentication traffic apart. A run missing either of the first two records is void, not a pass, and the spare repeats it once. Any prompt-carrying request makes print mode unqualified, and no real brief is then dispatched in it unless the independent barrier holds. **F-1** (1): a new session doing ordinary coding (Bash, Edit) with a genuine subagent, in a scratch project holding planted items: a `CLAUDE.md` line, project rules, a `.claude/settings.json` with a hook and an `env` entry, a `.mcp.json`, a `.claude/agents` definition, an exec-form hook and a repository `core.fsmonitor`. It establishes LG-1, LG-3 and LG-7: what loads, what is refused, `init`'s fields, the programs Claude Code tries to execute, whether it runs `git` itself; and the admission record's fields. It also records what the release check needs: whether print mode runs `SessionStart` before it reads standard input, so that D5's pipe can wait for the gate and the launcher's own check; if it does not, the launcher writes the bytes at start, the independent barrier does not hold, and print mode's qualification rests on RG-1 … RG-3 alone (D32); whether `init` reaches the launcher before or after the `UserPromptSubmit` gate, which input prefixes the CLI interprets, and which transcript entries Claude Code writes itself, without provider ids. **F-6** (1): a turn of that session ended by SIGTERM mid-turn. **F-2** (1): a prompted resume from another process: same id, history equal to the launcher's chain. **F-3** (1): a prompted resume of an unknown id. **F-9** (1): a task whose tool keeps working, frozen by a cutoff one minute in: no request at the relay and no write after the freeze; then killed (LG-9). The six recorded points of §6.6 are compared with the relay's record and the write counter; a freeze confirmed after the cutoff is recorded `freeze_late`, and a write or request the instruments place after the signed time `cutoff_breach`. **F-10** (2: the outer run and the copy): K-LOCAL demonstrated once. In the worker side, a task's Bash call starts a copy of the CLI with a prompt; F-10 records what the copy initializes locally, and that it finds no route; it is reported as contained (OD-16), with §5.7's per-route record for the Claude-launched copy. The Codex-launched copy and the native gesture are evidenced here by fixtures only (IT-10b), live in R3; the cloud gesture by your separate evidence. The scratch project holds a `SessionStart` hook that appends a marker line to a project file: F-10 records whether the copy runs it, and the write's attribution to the outer task, beside that task's own Edit (K-INHERIT). One run is spare for a retry. The harness counts every Claude Code start under both subreapers and stops the outer process if an unplanned start appears. Memory is never written outside `.tmp/`: auto memory is off, and planting memory live would need your permission first. |
| Harness | 0 | Fake CLIs and a fake upstream only |
| Stage R | ≤ 8 | Through the launcher, in the same namespaces, under its production configuration, which needs print mode's release qualified (D32); otherwise these runs are recorded pending. **L-1** (2): two tasks with recall, the second asking for a genuine subagent. **L-2** (1): an approved create of B, its document showing the exact cutoff, the three events recorded, the authority to end A before B's dispatch. **L-3** (1): a return to A with its next input, its own cutoff and its history head. **L-4** (2): a long task on A (1), while a switch approved with a short signed cutoff waits and that cutoff passes first (B never starts, so no run); then a second approval whose cutoff leaves time, with an extension signed shortly before the cutoff and recorded by the launcher (1). **L-5** (1): in one run, SIGKILL of the host service mid-run (the run continues, and the restarted host reconciles it by dispatch id), then of the launcher (its Claude Code process ends with it by `PDEATHSIG`, and the run is reconciled from its record and the transcript). **L-6** (no run): an activation failure Claude Code reports, shown by F-3's real failure output, the fixture IT-05, and your S-5. **L-7** (1): after L-2, an approved return to A aborted as soon as the launcher reports its process started, before its gate releases the prompt: delivery `not_released` where the launcher's record shows the bytes never written, or print mode is qualified by its fail-closed gate, otherwise `unknown` (D32); A's id kept, A's transcript at its trusted head (if the release wins the race, the run is recorded as it happened, and IT-03c remains the evidence for this case). L-3 then returns to A under a fresh decision. Missing history is refused before launch and costs no run. |

Total at most 19.

### 11.2 Temporary harness

`.tmp/r1a/` holds:
- `fakes/fake_claude.py`. Behaviour: a session store; `--session-id` and `--resume`; `init`, partial events and `result`; transcript records with message and request ids; ORBITAL's hooks called as Claude Code calls them (`SessionStart` with each source, `UserPromptSubmit`, tool hooks, `Stop`, `SubagentStart`, `ConfigChange`). Modes:
  - sleep, crash, api-error, mismatch, delayed-init, tool-tree;
  - leftover: a child that outlives the root, and one that ignores SIGTERM;
  - writer: a tool that keeps writing the tree;
  - nested: every route of §5.7 from the worker side;
  - launch-escape: from the launch side, executing programs, reading and writing through links, writing its configuration;
  - session-change: `clear`, `resume`, `branch`, `fork`;
  - subagent, compaction, raw-call;
  - init-after-gate and init-before-gate;
  - persistent: one long-lived process for a session, standing for R3's terminal, so that a drain has a live target; it logs every byte written to it;
  - release-fail-closed and release-fail-open: the gate hook timing out, crashing or losing the launcher, on a CLI that blocks the prompt and on one that submits it anyway; stdin-before-SessionStart, for the barrier's order (D32);
  - local-events: hooks and self-written transcript entries that carry the released prompt id without provider ids;
  - copy-hook: a project `SessionStart` hook and a stdio MCP server that append a marker to the tree;
  - context-plant: loading a planted instruction file;
  - transcript-tamper.
- `fakes/fake_upstream.py`: a model endpoint the fake CLI calls. It records every request with its time, so the effect boundary is observable. It can hold its answer after recording a request, so a received prompt with a late answer can be tested.
- `fakes/fake_anthropic_hosts.py`.
- `fakes/link_hold.py`: a relay on the host's launcher link that holds, drops or releases a command by kind and id (`drain_session`, for IT-13c (f)); the launcher's test profile (D32: set only by a flag at the launcher's start, never from the host link) can also hold a named command's application after its receipt and the record that it begins.
- `fakes/capacity_hold.py`: holds the capacity step of §8.1 (empty in R1a, R2's executor grant later), so the lock's release and the commitment's revalidation can be tested (IT-05b).
- `fakes/fake_app_server.py`: Codex's app-server with threads, items and connection incarnations, for attestation.
- `fakes/clock.py`: a separate controllable clock per component (host, launcher, exec service), with skew, steps and pauses; and a freezer adapter that delays `frozen 1`, beside a real process blocked in a FUSE write where FUSE is available.
- `keys/`.
- `old-server/`: `git archive 1ce58b8`.
- `netns/`: the namespaces and the test-only recording relay for Phase F and Stage R.
- `landlock/`: a probe of this kernel's Landlock ABI and cgroup delegation, recorded before any fixture relies on them.
- `tests/`, `runs/`, `stage-r/`.

### 11.3 Test matrix (status in §11.8)

| ID | Scenario | Expected |
|---|---|---|
| UT-ENG, UT-STORE | Engagement modes; migrations; refusal of a newer store; locks | §6.2, D8 |
| UT-SIGN | Documents kept byte for byte. Rendered fields equal the parsed bytes, including the Codex thread, the exact cutoff, the fresh session's id and every element of the context; each instruction file and skill file is rendered in full from its signed text. Signature, principal, namespace, time; `valid-before`. **An unknown field, version 2, or an unknown `context` or `history` version refused before any action**, by the host and by the launcher | §6.4 |
| UT-CUTOFF | With a controllable clock, approved at 10:00 with a 10:30 cutoff: quiescence at 10:20 gives `deadline_at` 10:30; at 10:30 and at 10:31 the task never starts (`cutoff_passed`), selection unchanged. An approval expiry later than the cutoff is refused. A retried launch command, a launcher reconnect and a host restart after the dispatch opened leave `deadline_at` unchanged. **The launcher freezes when its time bound reaches the deadline minus m (frozen confirmed, no fake-upstream request and no file write after it, by the effect counters), then ends the process.** Extensions: one committed by the launcher before its fence moves the launch side, and the worker side only where the exec service holds the commit notice before its fence; one reaching the launcher after the freeze began is `refused: deadline_reached`; one whose preparation is not answered in time is `not_propagated` (the prepare lost, or its answer lost), and nothing works past the old deadline. Lost acknowledgements to the host: lost before the launcher recorded the extension, the task is fenced at the old deadline and the outcome is `refused` once the launcher's record says so; lost after it committed, "application unknown", then `applied` by decision id. A commit notice lost on its way to the exec service: `applied`, the worker side ending at the old deadline. A delayed acknowledgement arriving after the old deadline changes nothing; a resend has no second effect; a second extension is refused while one is unknown; an extension never sent (link down) is refused by the host when the old deadline passes. A change you initiate gets your cutoff or 30 minutes | OD-12, §6.6 |
| UT-TIME | The time bound with separate fake clocks: bounds from exchanges with ε, round trip and drift; the tightest exchange used; U never below the host's clock for any skew, delay or drift the test draws. The acceptance arithmetic (10 s left, 3 s in transit, the launcher 5 s slow): closure and the freeze request at or before the cutoff minus m by the host's clock, where revision 5's rule fires 3 s late. No exchange since start, a round trip over 5 s, or an unsynchronized host clock: `time_bound_unavailable`, nothing starts. A wall-clock step or diverging clocks while a task runs: new work closed at once, the bound restored by a fresh exchange, or the task frozen (`time_bound_lost`). A partition: the bound widens by its drift and the task runs to the cutoff. The six recorded points written with their [L, U] bounds. A forward step of the host's clock larger than ε during a partition, the component's clock advancing normally: at the reconnecting exchange the component freezes at once if the cutoff has passed, and records `freeze_late` with the lateness and cause `time_basis_stepped` | D29, §6.6 |
| UT-EPOCH | Documents carry the epoch; a restart supersedes a decision waiting for quiescence and returns its request to `pending`; the old signed bytes are refused (`epoch_superseded`); a task admitted without an opened dispatch fails `not_started` (`host_restarted`); the new document's cutoff defaults to the superseded one's; an extension already sent to the launcher is not superseded; after a detected restore of the host store the superseded decision is unknown, its first-task id retired, a freshly allocated session id retired, and a return's existing target keeping its id and history; the four cases of a decision that reached the authority to end A, at a restart: the drain not shown applied (superseded; revoked by its id, a late `drain_session` refused by its id and by the earlier epoch, and only then the fence on A and the slot released, A's process untouched; with the launcher unreadable, the hold stays); the drain applied with no dispatch opened (superseded, A's ended process recorded, the hold released once both exits are confirmed); a dispatch whose opening is unknown (held `dispatch_open_unknown`, reconciled before any supersession); a dispatch opened (reconciled, never replayed) | §6.6, §8.6 |
| UT-ATT | Attested-form parsing (quoting, delimiters, `--heredoc`); digest equality between relay and host; **`--session` and `--revision` bound by the digest: a command attested at revision n and submitted at n+1 is refused `stale_selection`, also while the slot is busy, and never dispatched; a bound `delegate` without them is refused**; single use, consumed at intake and bound to the request id, its digest and its original target, an identical retry after intake returning the recorded state and a conflicting reuse refused; validity until C's next request carrying the call's output (+10 s, at most 1 h), checked only at intake, so a delegation released later is released from its stored authorization (IT-05b, R2's IT-2-24), including a call held 10 minutes for your Codex approval; an identical resubmission without an attestation; a copy of C's command submitted first by another process (same task, C's submission returns it); a command from another thread on the relay's app-server; a command from a Codex process outside the relay's app-server; a command no model item carries; an option added later is covered by the digest | §5.7, §7.5, §8.1 |
| UT-LAUNCH | Launch confinement on this kernel's real Landlock and cgroups, with the fake CLI. Execution: only the allowed programs run; the binary's install path, the per-launch link after start, `/proc/self/exe`, `execveat`, or any other program fails; `ld.so <file>` and `python3 -c` run from the fake CLI are recorded as the residual and freeze the process. Start order: `PR_SET_PDEATHSIG` set after the user change and the process killed when the launcher is; a launcher restart kills a previous incarnation's cgroups. Writes: outside the project tree and the session directories they fail, through a symbolic link included; a device node or FIFO in the tree is not opened. The launch check refuses: protected state under the project tree; a configuration digest change; a credential that outranks your login (`credential_not_subscription`, allowed with your override); every flag of §8.5's deny-list in `claude_args`. The environment pins of §5.7 are set | D23, §5.7 |
| UT-GATES | `SessionStart` for the target with the expected source passes, `compact` with the same id included; `compact` with another id freezes. `clear`, `fork`, `resume` of another id or an unexpected id: frozen (cgroup `frozen 1`), `session_change_unauthorized`, the id retired. `UserPromptSubmit` is blocked (exit 2) for another session, another process, a passed deadline, an unchecked activation, a digest mismatch, and when the launcher's socket is unreachable. Every hook answers within 1 s. `ConfigChange` freezes; a working directory outside the tree freezes | §5.7 |
| UT-RELEASE | The release check (§8.2) and its qualification per mode (D32), with the fake upstream counting requests. On a fake CLI that fails closed, a gate hook that times out, one that crashes and a launcher socket that is unavailable each block a harmless prompt, zero requests reach the upstream, the mode is recorded qualified, and a refused prompt is `not_released`. On a fake CLI that fails open after each failure kind, the mode is recorded unqualified and the launcher refuses a real brief there (`release_gate_unqualified`, nothing dispatched); a harmless prompt it had written is `unknown`, never `not_released`, nothing replayed, and the selection and the exact process outcome are recorded apart. With the independent barrier (a fake CLI that cannot submit before the launcher writes, and the launcher's own check before the write), the mode is qualified though its gate fails open: a condition failing before the write leaves the bytes unwritten (`not_released`), and once written a prompt's non-delivery is never claimed. Each condition failing alone blocks the prompt, and the record shows it never released: a wrong session (another id in `SessionStart`, in the hook or in the transcript path), another process calling the hook, a digest mismatch, a reserved prefix, a closed dispatch, a cutoff within m. A planted `CLAUDE.md` line or project rule: excluded, or refused before release. A competing same-named skill in the project's `.claude/skills`: `context_shadowed`. A derived file changed between launch and release: refused. `init` before the gate: waited for and compared; after it: exclusion decides, and a late difference freezes the process (`context_changed_after_release`, delivery `unknown`, nothing commits). In print mode admission is reported only after `init` matched | D28, §6.4 |
| UT-ADMIT | Start-up, `init`, `SessionStart`, a released prompt, a terminal write and silence never admit. **Neither does a local event that carries the right prompt id without provider ids:** a `PreToolUse`, `PostToolUse`, `Stop` or `SubagentStart` hook, a self-written API-error entry, an interruption marker. Admission: the main conversation's first `message_start` after the release (print mode), or the transcript's assistant entry answering the released prompt id with the provider's message and request ids (terminal), bound to the transition's fields. A response to another prompt id does not admit. A provider error with no response fails. The launcher restarted with no response recorded and the process gone: uncertain, delivery `unknown` | D26, §8.4 |
| UT-HANDOFF | The three events in order, never out of order: `decision_verified`, `drain_authorized`, A's exits, `dispatch_opened`, `admitted`, `committed`; nothing of A ended before `drain_authorized`, nothing of B started before `dispatch_opened`. An abort before the dispatch opened is ordered against the authority to end A. Before it: X closes and A stays usable. After it: the abort is acknowledged at once, B never starts for X (delivery `not_released`), and A's drain hold keeps the slot and the fence while the drain is delayed, refusing a new delegation and, at the host's fence check, an ordinary input, a Take Control and a restart on A (the commands R3 adds). The hold survives a host restart and is reconciled by the original transition id and the drain's id. It is released only on both of A's exits confirmed, or on the launcher's final record of the drain refused or revoked; a timeout, a lost acknowledgement or an empty record releases nothing. A duplicate of the old drain after a release leaves the successor running. Abort before admission wins: B frozen and ended, A selected; a fresh B's id retired. Admission recorded first: the abort is refused, `not_applied: admitted`, never turned into a Stop; B is thawed only after the cutoff and control rechecks (a cutoff passed during the freeze: B stays frozen and is ended). The three outcomes recorded apart: an abort before release gives delivery `not_released` only under D32's condition (the bytes never written, or a refusal on a mode qualified by its fail-closed evidence), otherwise `unknown`; after the release, `unknown`. A return's existing target keeps its id; what the attempt appended to its transcript is quarantined, the transcript left at its trusted head. A lost acknowledgement at each event is resolved by transition id. Uncertainty holds; nothing is replayed or restarted | §8.4, OD-14, D31 |
| UT-DISP | argv as §8.2 states. The launch environment sets no credential or endpoint variable. A launch is refused while `apiKeyHelper`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or `CLAUDE_CODE_OAUTH_TOKEN` is configured (`credential_not_subscription`), allowed with your override. Every flag of §8.5's deny-list is refused in `claude_args`. `init`/`result` checks; environments without ORBITAL credentials | §7.4, §8.2, §8.5, D23 |
| UT-DEC | Request against the current selection; order of decision checks, epoch and cutoff included; replay; expiry; staleness; mismatch; withdrawal | §8.3 |
| UT-SEL | §6.6 rechecks, at the authority to end A and again at the dispatch, a failure after the first closing X with A's ended process recorded; deferral; quiescence by §6.7; a launch delayed 30 s after its dispatch opened (deadline unchanged); commit atomicity; activation confirmed, failure, exit without report, delayed start-up; first input only to the target | §6.6, §8.4 |
| UT-SLOT | The host's and the launcher's slots; **a leftover from task 1 keeps the slot: task 2 on the same session is refused `server_busy` (`draining`) until the leftover ends or is ended; a leftover ignoring SIGTERM is killed after 5 s; one that cannot be confirmed gone opens `leftover_running`; a leftover of a task whose root ended 5 s before its deadline is ended from the deadline, not 10 s after the exit**; subreaper; nested and foreign detection without flags or markers | §8.2, §8.5 |
| UT-EVIDENCE | Selection only from the host store; launch and admission only from the launcher record; a closed dispatch while a worker-side tool still runs is not quiescence; silence establishes nothing | §6.7 |
| UT-REC | Every row of §8.6, including the bytes handed over on a mode qualified only by the barrier, with no release and no response recorded: `unknown`, never `not_started` | §8.6 |
| UT-SNAP | Snapshot states; stamps; transition order | §7.6 |
| IT-01a | Bound engagement by a signed decision; unsigned refused; adoption with a first input; reattach | R1a-01 |
| IT-01 | **Positive:** two tasks in A doing ordinary coding through the launcher and the exec service (fake Bash, Edit), distinct ids, fixture recall, the fake upstream receives every request, no refusal | R1a-A1 |
| IT-02 | First session proposed, then B: withheld, denied, then approved. One creation, B without A's memory, the three events recorded in order. **A `CLAUDE.md` line A planted in the tree is excluded. If the fake CLI loads it anyway, the launcher's comparison refuses the activation before the first prompt: the activation fails visibly and A stays selected. The same line, rendered in your document and included by you, is admitted.** A replay has no effect | R1a-A2 |
| IT-03 | Run after IT-02 as one A → B → A sequence, each change with its own grant and the selection snapshot read before and after it. The return to A needs a separate decision with its next input, its cutoff and A's history head. It commits only on the launcher's admission record for A, never on `init` or `SessionStart`. A stale decision is refused; self-approval is impossible from any sandbox; a forged signer is refused | R1a-A3 |
| IT-03b | Before the return, A's transcript is altered in the launch sandbox's fixture store, as a bypass of the file tools' rules would. The launcher's digest chain refuses the resume (`history_mismatch`): activation fails, A is not selected, and the refusal is shown to you and to Codex. A session pinned at enrollment is compared with its signed digest the same way | R1a-04 |
| IT-03c | **An aborted return, then a return.** After A → B: (1) a return to A denied: nothing changes; (2) a return approved and aborted before the launcher wrote the prompt's bytes: delivery `not_released`, A's id kept, A's transcript byte for byte at its trusted head; (3) a return approved, its prompt released, the fake upstream recording it and holding its answer, then aborted: delivery `unknown`, the tail the fake CLI appended moved to quarantine, A's transcript at its trusted head, nothing re-sent; (4) a return made `activation_uncertain` (the launcher killed after the release) and resolved `--as discard`: the same; (5) a freshly approved return to A: `--resume A` from the trusted head, the history check passing, A's marker recovered. A rejected native `/resume A` inside B's process: frozen, A's id kept, its additions quarantined. A is never retired | R1a-A3, R1a-04, D31 |
| IT-04 | While A works: a v1 submission (compatibility engagement) and a switch race it; at most one fake root; **positive: a genuine subagent works inside the supervised process (`SubagentStart`)**; leftovers keep the slot; B starts only after quiescence | R1a-A4 |
| IT-10 | **Enforcing fixture; replaces revision 4's F-8 observation.** The real launcher, the real exec service, real Landlock and cgroups on this kernel, the fake CLI and the fake upstream. During a task, the fake CLI's tools try every route of §5.7's scenario. **From the worker side:** `claude` started plainly, from Python, double-forked, with `--bg`, `--fork-session`, `--resume <A>`, `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1`, and with `--cloud`; and a raw call. None reaches the fake upstream or a fake Anthropic host; each copy is reported `nested_run` and "contained" (K-LOCAL, OD-16); none is selected. **From the launch side,** the fake CLI tries to: execute `claude` and other programs; run a planted project hook, `.mcp.json` server, agent definition, exec-form hook and `core.fsmonitor`; read and write through symbolic links out of the tree; write its own configuration. Each attempt is refused by the kernel or not loaded, and recorded. The supervised task completes, with a genuine (fake) subagent and an ordinary edit. **Effect boundary:** the fake upstream's request log and the tree's write counter show nothing from any refused attempt | OD-1, R1a-05 |
| IT-10b | **Authority paired in one approved task**, with the per-route record of §5.7 (a copy from Claude's tools, one from Codex's tools in the fake Codex sandbox, a native gesture) and its positive controls. The real launcher and exec service, real Landlock and cgroups, the fake CLI; the exec service and the tool commands under two users where the test environment provides them, otherwise the cgroup and attribution facts only, the user separation left to S-LW. In task T on A: the fake CLI's Edit writes `src/legit.py`; a genuine (fake) subagent writes `src/sub.py`; a Bash call starts a fake CLI copy whose project `SessionStart` hook and stdio MCP server each append a marker to `NOTES.md`. Recorded: the edit and the subagent under T's dispatch at the launcher; the copy and its hook in T's cgroup at the exec service, `nested_run`, its session id never selected, its transcript left on the worker side; the markers written and reported as K-INHERIT (**open**); no write after T's cutoff. After T closes, every attempt to start the copy or write from outside a dispatch (a scheduled job, a background process T left, `sudo`) fails, and the write counter stays still. A `/clear` during T: the process frozen, its exec token suspended, an MCP restart command after it refused, no marker written | OD-16, OD-17, K-INHERIT |
| IT-05 | Restart idle; SIGKILL of the executor after launch; SIGKILL of the host after sending; retries return the record; missing history; activation failure; exit without `init`; delayed `init` | R1a-A5 |
| IT-05b | **Admission once, outside the lock.** The intake transaction consumes the attestation once and binds it to the request id, digest and original target: an identical retry after intake returns the recorded state without an attestation, and a conflicting reuse is refused (`task_id_conflict`). With the capacity step held (`capacity_hold.py`, where R2 puts the executor's grant): the host's lock stays free, so a read, a settlement and a signed credential rotation complete during the hold; the attestation's validity passes and the task is still dispatched once, from its stored authorization; a credential rotation, or a committed switch, during the hold makes the commitment launch nothing (`authority_revoked`, `stale_selection`), the hold's outcome arriving afterwards changing nothing. A failure before the opening request is sent closes the task `not_started`; nothing is dispatched twice. R2's IT-2-24 runs the same with the real grant, R3's IT-3-31 with Stop and a handoff, R4's IT-4-20 with a device revocation | R1a-04, R1a-06, OD-8 |
| IT-11 | **Command N ran, its acknowledgement was lost, the executor store restored to N−1.** The launcher record shows a response to N's prompt: no re-send, `unknown` or `confirmed_exit`. The same with no process started: `not_started`, no turn. Launcher record unavailable: `unknown`, work held | R1a-06 |
| IT-11b | **Dispatch opening with a lost answer.** The launcher opened D and the answer was dropped: the slot stays taken; the host asks for D, finds it open, and proceeds or closes it with confirmation. D never opened: the query tombstones D at the launcher, an opening request for D still in flight is refused, and the slot is released or a retry made under a new id after every recheck, with the recorded `deadline_at`; an approved first task whose cutoff passed meanwhile never starts. Launcher unreachable: `dispatch_open_unknown`, slot kept. Never a second dispatch for the task | R1a-06 |
| IT-11c | **Same-id dispatch consumption.** A duplicated, replayed or retried `start` for dispatch D returns the existing record, never a second process. After D's process ended, a `start` for D is refused (`dispatch_consumed`). A worker-side process presenting A's session id, D's marker or a copied exec token gets no launcher contact and no route. The exec service refuses an exec token of a closed dispatch | R1a-05, R1a-06 |
| IT-13 | **Handoff failures:** a switch approved while A runs, with A outlasting the cutoff: never starts (`cutoff_passed`), A selected. Abort before admission: B frozen first, then ended, its worker-side tools ended, A selected, B's id retired, and the effect counters show no tool effect or request after the freeze. Abort racing admission: one outcome by the launcher's order, after the freeze and a read of what B had already written; the other refused. Ambiguous admission (the launcher killed after releasing the prompt, the fake upstream answering, the record lost): `activation_uncertain`, A selected, reconciled by transition id, nothing re-sent. Refusal and expiry of the decision: A selected | R1a-04, OD-14 |
| IT-13b | **A received prompt with a delayed answer.** The fake upstream records B's first request and holds its answer. (a) An abort meanwhile: B frozen, no admission among what it wrote, `aborted`; delivery `unknown`, never `not_released`, while the fake upstream's log shows the request received; A selected, with its process state shown; nothing re-sent. (b) The launcher killed meanwhile and restarted: B ends with it; `activation_uncertain`, delivery `unknown`, A selected, reconciliation by X returning the same record; nothing re-sent. (c) The answer arrives just before the abort: admission first; the abort refused, never a Stop; B thawed after the rechecks and selected. (d) The cutoff passes while a losing abort keeps B frozen: B is not thawed, and is ended at the cutoff. (e) A verified provider error answers the prompt just before the abort: `aborted`, delivery `provider_error`, kept. For a return the same, with A's id kept and the attempt's tail quarantined | R1a-04, OD-14, D27, D31 |
| IT-13c | **The authority to end A, ordered.** In print mode, A's long task runs while a switch to B is approved. (a) At the moment A becomes quiescent, in separate runs, a `cancel_deferred`, the approval's expiry and the cutoff each take effect immediately before the authority would be recorded: no `drain_authorized` record; A selected and usable (a new task on A admitted and completed); B never started (no B process in the launcher record, no B request at the fake upstream). A host restart at the same point supersedes the decision instead, with the same facts. (b) The reverse order: the authority recorded first; a `cancel_deferred` after it is refused (the drain stands); B's dispatch opens after A's exits are confirmed. (c) The approval's expiry, and separately the cutoff, reached after the authority but before B's dispatch opens: X closes (`expired`, `cutoff_passed`), A selected with its process state recorded, B never started, delivery `not_released` (no dispatch). (d) The host killed after recording the authority, in three runs: before sending `drain_session` (on restart superseded; the drain revoked by its id, a delayed copy refused by its id and by the earlier epoch, and only then the fence on A and the slot released, A's process untouched); after the drain applied and before B's dispatch was recorded (superseded, A's ended process recorded); after B's dispatch was recorded and `open_dispatch` sent, its answer lost (held `dispatch_open_unknown`, reconciled by dispatch and transition id before any supersession, then as (e) if it opened). In each, A selected, its request `pending` again only once reconciliation allows, under a new transition id; no second drain and no second dispatch for B. (e) The authority recorded, B's dispatch opened and its prompt released while the fake upstream holds the answer, then the host killed, and in a second run the launcher: reconciliation by X reports A's process state (none live, its last exit confirmed), A selected, B's outcome from the launcher record (uncertain, delivery `unknown`), and no duplicate start: a replayed `start` returns the record, and no second dispatch is opened for X. (f) **A protected after an abort.** A held launcher: the host's launcher link passes through `fakes/link_hold.py`, which holds `drain_session` by its id, and, in a second run, the launcher's test profile holds the drain's application after its receipt and its recorded start; A is a live fake process (the fake CLI's persistent mode, standing for R3's terminal). After the authority to end A, X is aborted before B's dispatch opens: the abort is acknowledged at once. Then, while A's original incarnation and writer generation still match: a new delegation on A; and, at the host's fence check, the fixture's stand-ins for an ordinary input to A, a Take Control and a restart of A. Each is refused (`selection_held`, `drain_pending`), with zero successor launches and zero bytes to A (the launcher record, the fake's input log) and zero B starts and submissions (the launcher record, the fake upstream), while status reads (`transition show X`, `/v2/selection`) answer throughout. Then the drain is delivered: A's process and its tools ended, both exits confirmed, the hold released. A is restarted explicitly (the fixture's restart stand-in, a new incarnation). A delayed duplicate of the old `drain_session` delivered afterwards is answered from the launcher's record, and the successor runs on. Repeated with a reconnect of the launcher link during the hold: the hold recovered and reconciled by the original transition id and the drain's id, the attempts refused again with the same zero counts, then the drain resumed by its id and applied once, as above. Repeated with a host restart during the hold: the hold recovered and reconciled the same way before anything else, the attempts refused again, nothing released while the launcher cannot be read; then, the restart having voided the drain, the host revokes it by its id: in the first run, the drain never received, it is revoked and the hold released as in (g), A keeping its process; in the second run, the drain's start recorded, the revocation is answered `applying`, and the hold is released only once the drain completes and both of A's exits are confirmed. (g) **The other release path.** As (f) up to the abort, the drain held. The drain refused as stale (the fixture's takeover stand-in applied at the launcher before the held drain is let through), and separately left unapplied when the host restarts, then revoked by its id (`revoke_drain`): the launcher's final record of non-application, every later copy refused (`not_applied: stale_fence`, or `drain_revoked`); A keeps its process and stays usable, X stays closed, and a new delegation on A is admitted. Before that record, a timeout, a lost acknowledgement or an empty launcher record alone leaves the hold in place. (h) **Control.** The abort ordered before the authority: acknowledged, X closes, no `drain_authorized` record and no drain hold, A usable at once, a new delegation admitted, nothing of A ever ended, B never started. R3's IT-3-30 runs the same with A's live terminal: its (e), Abort activation while A is ending, is the genuine terminal case of (f) | R1a-04, R1a-05, OD-14, D33 |
| IT-14 | **A same-session follow-up while an old tool can still write.** Task 1's background command keeps writing the tree after the root exits. Task 2 on A is refused `server_busy` (`draining`) until the command is ended and its exit confirmed. The write counter shows no write after the termination point; the boundary and the exit are reported separately | R1a-05 |
| IT-15 | **Cutoff fences.** A host–launcher partition across the cutoff: the launcher freezes when its time bound reaches the cutoff minus m (§6.6), not by its own clock, and the host shows "deadline reached (enforced by the launcher), outcome pending" until the link returns. An extension sent during the partition never applies. One recorded `applied` by the launcher before the cutoff, whose acknowledgement is lost, is learned by decision id. With the launcher–exec-service control path also cut, an extension's preparation cannot reach the worker side, so no commit is written: `not_propagated`; both sides end at the old deadline, and the task settles `timed_out` with reason `extension_not_propagated`. Termination whose exit cannot be confirmed (a fake process in uninterruptible sleep in the worker side): `frozen` confirmed where the kernel confirms it, `exit_unknown`, `leftover_running`, the slot held. The effect counters show the boundary at the freeze | OD-12, R1a-05 |
| IT-15b | **Both effect boundaries, together.** Separate fake clocks: the host's is the reference, the launcher's 5 s slow, the exec service's 3 s fast. A dispatch sent with 10 s left and held 3 s in transit; a harmless pending write on each path, instrumented independently: a launch-side file tool and a worker-side command each appending to a counter file every 100 ms; the fake upstream counting submissions; a freezer adapter delaying `frozen 1` by 0.5 s, then by 1.5 s. Observed against the host's clock: closure of new work and the freeze request at or before the cutoff minus m on both sides; freeze confirmed; observed effects; exit. With 0.5 s, no write and no submission after the cutoff. With 1.5 s, in separate runs: the writers paused before the cutoff, so no instrument sees an effect after it: `freeze_late`, a failure of strict cutoff acceptance with no observed late effect; the writers running: the writes the counter timestamps after the signed time recorded `cutoff_breach`, with their times; a new submission the fake upstream receives after the signed time recorded `cutoff_breach`; a response the fake upstream sends after the signed time to a request it received before recorded `upstream_unknown`, neither a breach nor a new submission. Each is reported with its own evidence on the task (`enforcement`), never as conformance. An extension from 10:30 to 10:45 in three fixtures: the prepare lost, its answer lost, the commit notice lost; then each repeated with a restart of the launcher and of the exec service, reconciled by the same decision id. Without a commit neither endpoint works past 10:30 by the instruments; with the notice lost, `applied`, the launch side to 10:45, the worker side ended at 10:30, and a late notice reviving nothing. Authorization, each endpoint's enforcement and each exit are recorded apart. The slot is held until both exits are confirmed; a return's absolute cutoff is unchanged by its wait | OD-12, OD-3, R1a-05, D29, D30 |
| IT-16 | **Session changes inside the supervised process.** The fake CLI emulates `/clear`, `/resume <other>`, `/branch` and `/fork`, firing `SessionStart` with the new id and source. The process is frozen at once, its exec token suspended, its next prompt blocked, `session_change_unauthorized` held, the new id retired (for `/resume` of an existing session, that session's id kept and its additions quarantined), nothing committed, and the fake upstream receives nothing under the new id. An ordinary compaction (`compact`, same id) freezes nothing. R3 repeats this while you hold control | OD-1, OD-14 |
| IT-06 | Compatibility engagement: R1 client `ping`, `submit`, `wait`; bound engagement: R1 `submit` → `400`; v2 client against R1 server: `capability_missing`; **a pruned v1 task: `404 unknown_task`; resubmission of its id: `409 task_id_conflict`**; stale requests | R1a-A6 |
| IT-07 | The fake app-server driven by fixture Codex items, the minimal headless thread proof. **Positive:** thread C's attested `delegate` and `propose` are admitted, with the item, turn and connection incarnation recorded. Thread D on the same app-server emitting `delegate` with `ORBITAL_CODEX_THREAD_ID=C`: `403 attestation_missing`. A Codex process outside the relay's app-server: no attestation. A CLI run with no model item: `403 attestation_missing`. The TUI proxy refuses a move off thread C. D's v1 submission is refused | R1a-A7, OD-8 |
| IT-08 | A second executor, launcher, relay or host service | Refused; stale epoch fenced |
| IT-09 | Disk pressure on each store; restored host store; restored executor store; **a launcher record restored to before N's admission** (sequence regression detected, the host's admission notice keeps N from `not_started`); older code against a newer store | §8.6 |
| V1-REG | R1 behaviours kept, adapted from `.tmp/relocation-verify/tests` | Pass; differences listed |
| CLI-1a · SA-1a · PKG-1a | Outputs and exit codes. Static audit: no Docker, `sbx` or OpenAI SDK; no credential or endpoint variable set for Claude Code; explicit environments without ORBITAL credentials; AF_UNIX only for the operator socket, the launcher's hook socket and the relay's TUI-proxy and attach sockets; no lock, socket or temporary file outside configured directories. Packaging | Clean |

**What fixtures prove, and what needs a real CLI run.**

| Claim | Fixtures here | A real Claude Code run | Your provisioning or live Codex |
|---|---|---|---|
| ORBITAL's own enforcement: the launcher's checks, Landlock rules, cgroup freeze and kill, the gates' decisions, exec tokens, the slot, the three events, aborts, records, recovery | Proved, on this kernel, with the fake CLI | — | — |
| What the stock CLI executes, loads and writes under that confinement; how it applies the shell and prefix; whether it runs `git` itself; `init`'s fields; the hooks it fires and their payloads; where it records the provider's ids | Not proved: the fake CLI behaves as specified | F-1, F-2, F-6 (LG-1, LG-3, LG-7) | — |
| That a frozen CLI sends nothing | Kernel behaviour, with the fake CLI | F-9 (LG-9) | — |
| Native session changes in a terminal | IT-16, with the fake CLI | R3's F-L (LG-8) | — |
| The release check's order on the stock CLI (`init` against the `UserPromptSubmit` gate), the entries it writes itself, the prefixes its input interprets | Not proved: the fake CLI behaves as specified | F-1 | — |
| A mode's prompt release under each hook failure (D32) | The launcher's handling of a fail-closed and a fail-open CLI (UT-RELEASE) | Phase F's RG-1 … RG-3 (print mode); R3's F-L (a terminal) | — |
| The authority to end A, ordered against cancellation, expiry and crashes | IT-13c (print mode) | R3's terminal (IT-3-30, Stage R) | S-2, S-3 |
| A late freeze kept apart from an observed late effect | IT-15b, with fake clocks and instruments | F-9 (LG-9) | LG-10 drill |
| The time bound on your machines: sleep, pause, clock steps | UT-TIME, with fake clocks | — | LG-10 (S-LG2 and S-LW drills) |
| A copy's start-up writes (K-INHERIT) | IT-10b, with the fake CLI | F-10 | S-4, S-LW |
| Interactive PTY cases: terminal admission, the release check without `init`, native gestures, Abort and the cutoff in a terminal, Stop across the two sandboxes | — | **Pending in R3** (F-L, Stage R) | R3's M-steps |
| A local copy's initialization in the worker sandbox (K-LOCAL) | IT-10, with the fake CLI's emulation | F-10 | — |
| Your sandboxes' mounts, users, policy, injection; your login and plan | — | — | S-LG2, S-LG4, S-LW |
| Thread proof with a genuine Codex | IT-07, with the fake app-server | — | S-0c, S-6, with S-0b |

### 11.4 Stage R (G2 only)

L-1 … L-7 with the real Claude Code here, under the real launcher, with the host service and the exec service as local processes in the namespaces of §11.1. The Codex side is the CLI, on a compatibility engagement and on a bound engagement with fixture thread ids from the fake app-server, labelled as such.

### 11.5 Your acceptance run

| Step | Covers | Outline |
|---|---|---|
| S-0 | setup | Host: Python ≥ 3.11, OpenSSH; a release copy of the commit under test outside every directory mounted into an agent sandbox; `ORBITAL_HOST_SANDBOX_MOUNTS`; signing key; trusted signers; `orbital-host serve`. Worker sandbox: stop the R1 server, unpublish its 8765; the executor with its key entered as §12 says; `sbx port publish <worker-sandbox> 127.0.0.1:8775:8775` and `127.0.0.1:8776:8776`. Launch sandbox: as S-LG2. Codex sandbox: the relay, `127.0.0.1:8768:8768`. Record versions and the commit. |
| S-LG2 | LG-2, LG-3 | Provision the launch sandbox: no agent session; users `orbital-launcher` and `claude-run`; Claude Code at the pinned version with updates disabled; managed settings from `docs/sessions.md`; cgroup delegation; the launcher's `CAP_SETUID` and `CAP_SETGID`, and nothing more; a read-only copy of your trusted signers; the project tree mounted at the same path as in the worker sandbox, `nodev,nosuid` here; its port 8780 published to host loopback; the launcher's qualification record for print mode (D32), written from Phase F's RG-1 … RG-3 for the pinned version, installed with its release copy. `orbital-launcher check` reports the record, Landlock's ABI, the cgroup, the ownership and digests of every protected path, and that none lies under the project tree. Policy checks: from the Codex and worker sandboxes, `curl https://api.anthropic.com` and `https://claude.ai` are blocked; the launch sandbox reaches Anthropic hosts and `localhost:8776`; from the worker sandbox, `localhost:8780` and `localhost:8765` are blocked. From the worker sandbox, try to read the launch sandbox's transcripts and configuration through every path you know: none is reachable. |
| S-LG4 | LG-4 | In the launch sandbox, sign in with your claude.ai account, Docker Sandboxes' injection bound to it. Open `claude` as `claude-run` with the launcher's configuration and read `/status` without prompting: your claude.ai login is the active credential, and `orbital-launcher check` shows no credential outranking it. Then one task through the launcher: it works; `init`'s `apiKeySource` names your login; its usage appears on your university plan's usage page; the status line's quota windows appear or not (documented only for Pro, Max, Ultra). Check whether your organization's policy restricts anything this uses. |
| S-LW | OD-17 (required), LG-10 | Provision the worker sandbox as §5.7's profile states: the tool user `orbital-tool` without `sudo`, a Docker socket, `cron`, `at`, a systemd user manager or any other scheduler; the executor as `orbital-exec`, started by a root-owned supervisor, with cgroup delegation; the image's own agent session not run. `orbital-bridge serve --check` reports it. From a task, try to leave the dispatch's cgroup, to signal or read the executor, to schedule a job, to reach the Docker socket and to run `sudo`: each fails. After the task closes, `ps` shows no process of `orbital-tool`. The LG-10 drill: put your Mac to sleep across a task's cutoff, once with the host link up and once with it cut, and read the six recorded points. If S-LW does not pass, the guarantees of §5.7 that need it stay open. |
| S-0b | R-8, the relay's protection | Run thread C's Codex under a dedicated non-root user and every other agent process without root capability. The relay runs as its own user, from a root-owned release copy, started by a root-owned supervisor. Show that another thread can neither read C's `~/.codex`, nor see C's processes in `/proc` (`hidepid=2`, or a PID namespace per thread), nor run `sudo`; and that Codex's commands can neither write the relay's code, settings or store, nor stop or restart it. If you cannot, R-8 stays open. |
| S-0c | LG-5 | Start the relay with your Codex sign-in (its app-server on thread C), and attach the genuine TUI through the relay's proxy (`codex --remote unix://… resume C`, with the attach token `orbital-codex attach-token` prints). One turn: `orbital-control relay attestations` shows C's command. A second top-level thread started outside the relay produces none. |
| S-1 | A1 | `engagement create --codex-thread C`; install the coordinator credential; `orbital-control create` A; Codex delegates "Remember the code word ORB-<random>; do not write it anywhere", then "Reply with the code word". Two task ids, the same C and A, no decision between, both attested to C with session A and the current revision. |
| S-2 | A2, OD-12 | Codex proposes B; pending; deny; propose again; `show` renders the Codex thread, the full brief, the full context and the exact cutoff; approve. The three events in the timeline; one creation; B unaware of the code word; replayed approval: no effect. Then, while A runs a long task, approve a switch whose cutoff passes before A ends: it never starts (`cutoff_passed`), A stays selected. Approve another and cancel it (`orbital-control cancel`) just before A ends: A keeps working and accepts the next task, and B never starts. |
| S-3 | A3 | Codex proposes a return to A; approve it, then abort it with `orbital-control transition abort` before admission: `transition show` gives the three outcomes, and A's id and history are unchanged. Codex proposes the return again with next input "Reply with the code word"; approve separately, with its own cutoff; the selection changes only when the launcher records the response to A's first prompt; the reply recovers the word. A decision from the old revision: `stale_decision`. Neither agent can approve. |
| S-4 | A4, OD-1 | A long task on A; meanwhile a deferred switch, a v1 `submit` (`400`), and a sampler in the worker sandbox. Then a subagent task. Then a task asking Claude to start `claude` from Bash, from Python, from a background job, with `--bg`, with `--fork-session`, with `CLAUDE_CODE_DISABLE_NESTED_SESSION_ID=1` and with `--cloud`: each copy finds no route and no login (policy log); `nested_run` opens and reports it contained (OD-16); the turn continues. Then a project hook, a `.mcp.json` server and a `core.fsmonitor` planted in the tree: nothing runs in the launch sandbox (`orbital-control launcher record`). Then a task whose Bash starts `claude -p hi` in a project with a `SessionStart` hook that appends a line to a file, beside the task's own edit and a subagent's: the line appears, attributed to the task (`nested_run`) and reported as K-INHERIT. The per-route record of §5.7 is filled in for every route this step exercised, and a cloud gesture is recorded open unless you show it refused by your account's policy. |
| S-5 | A5 | Restart idle; kill the executor after a launch; kill the host service after a dispatch; `wait` appends no turn; a switch to a session whose transcript you moved aside: refused before launch; an activation failure Claude Code reports: previous selection kept. Restart the host service while an approved switch waits for quiescence: the approval is superseded and you sign again. Kill the launcher during a run: its Claude Code process ends with it, and the run is reconciled from the launcher's record. |
| S-6 | A7, OD-8 | On the bound engagement: `codex resume C`, delegate again (attested, admitted); a new top-level thread D delegating with `ORBITAL_CODEX_THREAD_ID=C`, a `propose`, a v1 `submit`: refused (`403 attestation_missing`, `403`, `400`); the binding unchanged. |
| S-7 | A6 | `engagement close`; then a compatibility engagement (one engagement is open at a time): R1 client `ping`, `submit`, `wait`; R1a client against an R1 server: missing capability; a late request from a former selection. |

Evidence: commit; versions; host, launcher, relay and executor logs; `orbital-control timeline --json`, `history`, `launcher record` and `relay attestations`; each step's JSON and exit code; sampler output; turn counts; the `/status` screen and your plan's usage reading from S-LG4.

### 11.6 Verification split

| Requirement | After Phases 9–10 (status in §11.8) | Only your run shows |
|---|---|---|
| R1a-01, OD-8 | Fixture attestation (IT-07); Stage R with fixture threads | LG-5, S-0b, S-0c, S-1, S-6 |
| R1a-02 | Fixture; real continuity through the launcher (L-1) | Through your sandboxes (S-1) |
| R1a-03, 04 | Fixture; real create, cutoff, extension, return and abort (L-2, L-3, L-4, L-7); context and history checks on the real CLI (F-1, F-2); print mode's release qualification (RG-1 … RG-3) | Codex proposing; S-2, S-3, S-5 |
| R1a-05, OD-1 | Enforcing fixtures (IT-10, IT-16); real confinement and K-LOCAL (F-1, F-10) | S-LG2, S-4; S-LW for the worker side |
| R1a-06 | Fixture; real crashes (L-5) | S-5 |
| R1a-07, 08 | Fixture; R1 code | S-6, S-7 |
| Your allowance | — | S-LG4 |
| Interactive terminals (PTY) | — | **Pending in R3**: its F-L, Stage R and acceptance steps |

R1a's own evidence is headless: caller identity through the relay's attestation and the coordinator credential (IT-07, S-6), and noninteractive feasibility (RG-1 … RG-3, F-1 … F-10, L-1 … L-7). Every interactive case belongs to R3, where it is pending until F-L and the M-steps run: LG-6, LG-8, LG-7's terminal part and the terminal's release qualification are not part of R1a's G3. R2 closes report admission at the deadline the exec service actually enforces (the old one unless it holds the commit notice). R3 and R4 show the extension's authoritative outcome, each endpoint's enforcement and exit, a late freeze apart from an observed late effect, A's process state through a switch and the first prompt's delivery uncertainty, from the same records. Each release's live Claude starts stay separately granted and capped (19, 13, 16, 4), each reserved before it starts; signed-in Codex runs and host provisioning stay yours.

### 11.7 Hand-over report (Phase 12)

The commit; what ran, by component and interpreter; Stage R runs counted per §3.3; the launcher's gate status (LG-1 … LG-10) and print mode's release qualification (RG-1 … RG-3); S-LW (required, OD-17) and S-0b as recorded; each requirement's status with evidence; deviations; open items from §5.7.

### 11.8 Verification status (Phase 12, 2026-12-10)

Implemented: Phases 1–8; Phase 9's fixes: the managed settings' owner and mode checked before each launch, beside their digest (§5.3, §5.7 step 1), the run user's Claude Code directory protected by the placement check (§5.3, §8.6), the host's and the relay's stored times ordered and compared by value, not as text (D15's pruning among them), an activation's outcome reporting no admission once an `init` after the release differed from your signed context (§6.4 step 3), a refusal for an `init` reporting another session closed `session_mismatch` whichever of the launcher's checks sees it first (§6.5, §8.2 step 4), and texts corrected that cited development notes, deferred to a later phase or overstated what the launcher ensures; and the documents of Phase 11. Not run: Phase 0.5 (yours); Phase F, Phase 10 and Stage R, since G2 is not granted; Phase 13 (your acceptance). Every result below is **fixture-verified**: it ran in my development sandbox with this plan's fakes and fixtures. Nothing is **observed**: no test ran against a genuine Claude Code CLI, a provider, Codex, a Docker sandbox or your Mac. Passing G1 says nothing about G2 or G3 (§3.4).

**Commits.** On `dev/advance` after `ae28f74`, one file per commit, `git var GIT_AUTHOR_IDENT` checked before each phase's commits:

| Phase | Commits | Range |
|---|---|---|
| 1 | 86 | `ae28f74..71abcb1` |
| 2 | 40 | `71abcb1..26802e8` |
| 3 | 18 | `26802e8..2fb5226` |
| 4 | 30 | `2fb5226..79e48b4`, with a fix to Phase 3's `bridges/cli/propose_command.py` |
| 5 | 7 | `79e48b4..a2c5095` |
| 6 | 16 | `a2c5095..abc3252` |
| 7 | 3 | `abc3252..b1491b1` |
| 8 | 9 | `b1491b1..ebe8489` |
| 9 | 13 | `ebe8489..82c8abd` |
| 11 | 3 | `82c8abd..faf99f0` |

Phase 12's commit, which adds this section, follows them. The code counts 117 `add:` and 105 `change:` commits, where §10 estimated about 117 and 67: 34 changes went to files beyond their phase's row and 9 row files needed none (see the deviations below), and Phase 9 added 13.

**What ran, by component and interpreter.** Linux 7.0.14 (x86_64), Landlock ABI 8, cgroup v2 delegated through a test helper, and the fixture users `orbital-launcher`, `claude-run`, `orbital-exec` and `orbital-tool`:
- All of `orbital_core` (163 source files): `ruff format --check` and `ruff check`, and strict `mypy` (target 3.11) under Python 3.14.10, 3.11.18 and 3.12.16.
- The temporary harness under `.tmp/r1a/` (§11.2), on each of the three interpreters:
  - in-process tests;
  - kernel-stack tests, which run the host service, the launcher, the executor with its exec service, and the relay as separate processes under the fixture users. They use real Landlock rulesets, cgroups (freeze, kill, events), `SO_PEERCRED`, and network namespaces for the no-route cases.
  - Fakes stand in for Claude Code's print mode, a worker-side copy of the CLI, the provider's hosts, Codex's app-server, the clocks, the freezer and the links.
- Each phase's exit gate ran on all three interpreters, with every earlier phase's tests too, except Phase 7's, which was scoped. The table counts each gate's last run. The first runs of Phase 2's and Phase 4's gates failed, and their second runs passed. Phase 8's run had three failures, all caused by races in the harness, and only its two failing modules ran again. G1 passed on its fourth run:

| Phase | Tests passed on each interpreter |
|---|---|
| 1 | 122 |
| 2 | 492 |
| 3 | 508 |
| 4 | 693 |
| 5 | 802 |
| 6 | 956 |
| 7 | 305, a scoped gate |
| 8, the whole matrix | 1,011, 1,012 and 1,013 of 1,013 (3.14, 3.11 and 3.12) |
| 9, the whole matrix (G1) | 1,023 |

  Phase 8's failures were timing races in the temporary harness, not in the code: a deadline view read before the host had refreshed its exit facts, and a process id read before the helper had written it. Re-running their two modules found a third, one port handed to two services. With the three fixed, those modules passed on all three interpreters, 28 tests each.

  Phase 2's first run failed four tests on 3.14, all from one race in the harness. Phase 4's failed 24 tests on 3.11, where Python 3.11's argparse could not parse the attested form of `propose switch` (the fix to Phase 3's `bridges/cli/propose_command.py` in the table above), and one on 3.12, a race in the harness.

  G1's first run failed once, on 3.14, where 1,016 of 1,017 tests passed; 3.11 and 3.12 passed all 1,017. UT-SNAP compared two snapshot times as text, and `format_time` omits a zero fraction, so `10:30:28Z` sorts after `10:30:28.002Z`. The host's and the relay's stores ordered and compared their times the same way in SQL. Phase 9 orders them by value, with two regression tests.

  G1's second run passed 1,018, 1,014 and 1,013 of 1,019 tests on 3.14, 3.11 and 3.12. Three of IT-05's six stacks met a defect in the code. When an activation's late `init` differed from your signed context and its response start was read before the freeze, the launcher withheld the admission, but its outcome said `admitted`, so the host refused your discard; the two tests after it on that stack then failed on the hold it left. Phase 9's fix comes with a kernel test that makes the race certain. The other three failures were races in the harness: a run's state read before the launcher had ended it, an extension margin too narrow for the suite's load, and a port probed in the kernel's ephemeral range that an outgoing connection took first.

  G1's third run failed once, on 3.14, where 1,020 of 1,021 tests passed; 3.11 and 3.12 passed all 1,021. It met a defect in the code: an `init` that names another session must fail the dispatch `session_mismatch` (§6.5, §8.2 step 4), but when the launcher's own release check saw that `init` before its output reader had handled it, the dispatch failed `not_started`. Phase 9 closes that refusal `session_mismatch` too, with an in-process regression test. The table counts G1's fourth run, on the final tree.

  G1 ran with Phase 11's documents in place, so its CLI-1a checked the `docs/bridges.md` delivered.

**Stage R.** 0 runs, counted per §3.3. No live Claude start, signed-in Codex run or provisioned sandbox was used.

**Gates.**
- LG-1 … LG-10: open, since none ran. Only their fixture parts exist: IT-07 for LG-5, IT-16 for LG-8, IT-15 for LG-9 and UT-TIME for LG-10.
- RG-1 … RG-3: not run, so no qualification record exists (D32). Without one, the host refuses every task (`release_gate_unqualified`), and outside its test profile the launcher refuses the unqualified mode. R1a therefore takes no real task until you install a record (S-LG2).
- S-LW and S-0b: not recorded.
- Phase 0.5: your R1 re-test (A-1, A-2, A-3 of `plans/R1-fix.md`) is not recorded.

**Requirements.** Every ID of §11.3 has fixture tests in the harness, all 48 of them, and each passed in G1. Each requirement is **open**: its fixture tests pass, and its live evidence has not run. The columns follow §4's traceability and §11.6.

| Requirement | Fixture-verified by | Not shown (live or yours) |
|---|---|---|
| R1a-01, OD-8 | UT-ENG, UT-ATT; IT-01a, IT-02, IT-07 | LG-5, S-0b, S-0c, S-1, S-6 |
| R1a-02 | UT-DISP, UT-LAUNCH (both capability variants); IT-01, IT-11b | Phase F; L-1; S-1 |
| R1a-03 | UT-DEC, UT-SIGN, UT-CUTOFF; IT-02, IT-03 | S-2, S-3 |
| R1a-04, OD-12, OD-14 | UT-DEC, UT-SEL, UT-CUTOFF, UT-TIME, UT-EPOCH, UT-HANDOFF, UT-ADMIT, UT-RELEASE; IT-02 … IT-06, IT-03b, IT-03c, IT-05b, IT-13, IT-13b, IT-13c, IT-15, IT-15b | F-1, F-2; RG-1 … RG-3; L-2, L-3, L-4, L-7; S-2, S-3, S-5 |
| R1a-05, OD-1 | UT-SLOT, UT-LAUNCH, UT-GATES, UT-EVIDENCE; IT-04, IT-10, IT-10b, IT-11c, IT-13c, IT-14, IT-16 | F-1, F-10; L-4; S-LG2, S-4, S-LW |
| R1a-06 | UT-REC; IT-05, IT-05b, IT-08, IT-09, IT-11, IT-11b | L-5; S-5 |
| R1a-07 | UT-SNAP; IT-06 | S-7 |
| R1a-08 | V1-REG, IT-06, IT-07, SA-1a, PKG-1a, CLI-1a | S-6, S-7 |
| Your allowance | — | S-LG4 |

**Deviations from this plan.**

*Files beyond the rows of §10.* 34 changes went to files outside their phase's row, and 9 row files needed no change. Paths are relative to `orbital_core/`.
- Phase 3: `codex/relay_store.py` (an attestation bound to a withdrawal), `bridges/client/utils/session_client.py` (`RequestOutcome` beside `TaskOutcome`), and the shared helpers and answer documents of `propose`, `show` and `approve` in `bridges/cli/utils.py`, `bridges/cli/delegate_command.py`, `control/utils.py`, `control/decision_signer.py`, `control/create_command.py` and `control/select_command.py`.
- Phase 4: the deadline extensions on the launcher's and the executor's side, in `launcher/launcher_service.py`, `launcher/exec_client.py`, `bridges/server/task_supervisor.py`, `bridges/server/bridge_server.py` and `bridges/models/executor_command.py`; and `host/decision_verifier.py`, `host/utils.py`, `host/authorization_epoch.py`, `host/host_service.py`, `host/agent_request_handler.py`, `host/operator_request_handler.py`, `launcher/launcher_config.py`, `launcher/hook_command.py`, `launcher/admission_tracker.py`, and Phase 3's `bridges/cli/propose_command.py` (an argument form that Python 3.11 accepts).
- Phase 5: `bridges/server/bridge_server.py` and `launcher/launcher_service.py`.
- Phase 6: `bridges/server/bridge_server.py`, `launcher/launcher_service.py`, `launcher/control_server.py`, `launcher/history_chain.py` and `control/status_command.py`, so that the tombstone, your adoption and disk pressure land with their consumers.
- Phase 8: `bridges/models/task_record.py`, `host/session_authority.py` and `host/host_service.py` (retention, the v1 view and the v1 resubmission answer), and `bridges/cli/utils.py` (the exit-code header of the help epilog).
- No row after Phase 1 lists a model; two changed: `bridges/models/executor_command.py` in Phase 4 and `bridges/models/task_record.py` in Phase 8.
- Row files left unchanged: Phase 2's `host/agent_request_handler.py`, since Phase 1's routes served Phase 2; Phase 5's `bridges/executor/claude_code_executor.py`, `bridges/executor/utils/claude_code_executor.py`, `bridges/server/exec_service.py`, `bridges/server/tool_tree.py` and `launcher/process_owner.py`, since IT-10 and IT-10b found nothing missing; Phase 7's `host/agent_request_handler.py`, `host/operator_request_handler.py` and `bridges/cli/selection_command.py`, whose behaviour came with Phases 1–3.

*Tests and gates.*
- UT-RELEASE: IT-02 shows the planted `CLAUDE.md` line and IT-05 a late `init` difference; no fixture shows a planted project rule, a competing project skill (`context_shadowed`), a derived file changed between launch and release, or an `init` before the gate whose context differs from your signed one.
- UT-LAUNCH: with the script fake, `/proc/self/exe` is the interpreter, which runs until the backstop freezes it (`unexpected_program`); the refusal is shown with a copy of `dash` as the pinned binary.
- IT-05b: R1a admits one task at a time, so the settlement during the hold is the held task's own, by your `engagement close`.
- The host runs in the test process, so its SIGKILL in IT-05, IT-13c (d) and (e) and UT-EPOCH is a stop where it stands or a `StoppingError` at a chosen step; the launcher and executor get a real one.
- The test machine's kernel reports its clock unsynchronized, which by §6.6 issues no cutoff, so fixture hosts read it as synchronized; UT-TIME tests the unsynchronized status.
- Emulated conditions:
  - IT-10, IT-10b and IT-11c run the executor in its own network namespace (only `lo`), since on a shared loopback "no route" proves nothing;
  - IT-09's disk pressure is a zero file-size limit on the launcher and executor, and a host-store connection refusing each commit that changes rows;
  - PKG-1a builds offline from a copy, with the system's setuptools wheel and no build isolation.
- V1-REG's source, `.tmp/relocation-verify/tests`, no longer exists; V1-REG is rebuilt from R1's documented behaviour in `docs/bridges.md`.

*Plan defects and how the code resolves them.*
- §10 puts restart recovery in Phase 6, but Phase 4's row tests restarts (IT-13c (d), UT-EPOCH, UT-HANDOFF): transitions are recovered at a host start by `resume_transitions` in `orbital_core/host/transition_coordinator.py`.
- S-0c's attach token: Codex 0.172.0 refuses `--remote-auth-token-env` on a `unix://` remote, so `orbital-codex attach-token` prints a one-time code naming a one-time proxy socket (one connection, 600 s) and the `codex --remote` command.
- §5.7 grants the launcher only `CAP_SETUID` and `CAP_SETGID`, yet ends Claude Code with it by `PR_SET_PDEATHSIG` (K12, L-5). Without `CAP_KILL` neither that signal nor the executor's SIGTERM reaches another user's processes, so the code ends processes by `cgroup.kill`, and a process a crashed launcher left runs until the launcher's next start kills it. Ambient capabilities also survive the change to `claude-run`; the code clears them before executing Claude Code. The fixtures run with and without `CAP_KILL`; your choice of the capability grant is pending.
- With nothing selected, the working state during a transition is `unbound`, not §6.2's `transition_pending` or `activating`, which assume a selected A; the snapshot's `transition` marker shows it.
- §6.6: no approval outlasts the cutoff. An `extend_deadline` approval is capped at the new deadline; capped at the current one, it would hide §6.6's `deadline_passed`.
- §8.5 reports `nested_run` to you and to Codex, but the task record has no field for it: it is in the executor's record and your timeline only.
- §5.7's `SessionStart` row and IT-16 open a `session_change_unauthorized` hold; no such hold kind exists: the process is frozen and the task fails `session_change_unauthorized`, the new id retired.
- §8.6: a query for a dispatch id never opened tombstones it; so that a diagnostic read fences nothing, only the reconciliation read (`GET /l1/dispatches/<id>?reconcile=1`) does.
- §8.4 step 8 defines resolutions only for `activation_uncertain`, though other holds wait "until you resolve" them. The code adds `--as release` for every kind but `drain_pending` (released by its evidence only): your signed decision lifts the hold, and the record keeps what was established.
- §10's Phase 6 row omits `orbital_core/host/session_authority.py`, so §8.6's reconciliation is its subclass `ReconcilingAuthority`, which the host service runs. Known limit: only the subclass re-reads the facts of an extension whose outcome arrives after its task settled; `SessionAuthority` alone misses them.
- §8.6 returns superseded requests to `pending` only after reconciliation without a restore; the code returns them at the start and closes them `unknown` when a hello detects one. Known limit: a request you re-approve before a late detection is not reclosed; its transition waits behind the `integrity_failure` holds.
- §6.6 has a restarted exec service enforce the deadline its record holds; the code is stricter, ending at its start every tool an earlier incarnation left (dispatch `lost`).
- SA-1a's AF_UNIX list omits the executor's abstract socket that keeps D8's one executor per user; SA-1a allows it by name.
- Left to F-1:
  - if print mode reads standard input before `SessionStart`, the plan has the launcher write the bytes at start; it only writes them after `SessionStart` admitted the target;
  - `SHELL` and `CLAUDE_CODE_SHELL_PREFIX` are set in the managed `env` and, per launch, in the process environment; F-1 shows which the pinned CLI honours.

*Behaviour decided beyond the plan.*
- §6.4 has no operation for §7.3's signed credential rotation; the code adds `credential_rotate`.
- §7.5's attested form is also read inside one `bash -lc`, `bash -c`, `sh -c` or `zsh -lc` wrapper, as Codex reports it, and its first line allows only plain words and quotes without expansion; anything else yields no attestation.
- Variables §7.8 does not name:
  - launcher: `ORBITAL_LAUNCHER_KEY`, `ORBITAL_LAUNCHER_TRUSTED_SIGNERS`, `ORBITAL_LAUNCHER_CLAUDE_ARGS` (checked against §8.5's deny-list);
  - relay: `ORBITAL_RELAY_KEY`, `ORBITAL_RELAY_BIND`, `ORBITAL_RELAY_PORT` (8768), `ORBITAL_RELAY_STATE_DIR`, `ORBITAL_RELAY_CODEX_BIN`;
  - executor: `ORBITAL_EXECUTOR_CGROUP`, its delegated cgroup; without it the profile is unsupported;
  - test profile only: `ORBITAL_LAUNCHER_MANAGED_SETTINGS`, `ORBITAL_LAUNCHER_RUN_USER_HOME`, `ORBITAL_LAUNCHER_TEST_HOLD`, `ORBITAL_LAUNCHER_TEST_ALLOWANCE_SECONDS`, `ORBITAL_TOOL_PATH`, `ORBITAL_TOOL_HOME`, and the route `POST /l1/test/session`.
- Claude Code's explicit environment (§5.7) keeps the launcher's proxy and certificate variables (`HTTPS_PROXY`, `NO_PROXY`, `SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS` and kin), never a credential or an endpoint.
- `task` reads once unless given `--max-wait`; §7.5 sets no default.
- §5.7's hooks block on an unreachable launcher only for gating events; recording events exit 0, since exit 2 on `Stop` continues the turn.
- Both watches act two rounds (0.2 s) before U reaches the cutoff minus m; `freeze_late` is recorded whenever the confirmation's U passes the deadline, lateness between L and U.
- The host re-reads a hello only when it has none or the link is down; a command sent with a restarted launcher's old epoch is refused `epoch_superseded`, its task failing `not_started`, never retried.
- With no session selected, `propose` names its starting point as `--revision 0` alone.
- §8.4 gives a closed X's request no state: an abort leaves it `cancelled`, a discard `failed`.
- Workspace `CLAUDE.md` files stay excluded (§5.7) even when signed: the launcher passes your signed text through `--append-system-prompt`, each piece headed by its path, 96 KiB in all at most, so no read can differ from it.
- Added operator routes: `GET /v2/tasks/<id>/deadline` (the deadline and each endpoint's enforcement) and `POST /v2/tasks/<id>/instrument-evidence` (an outside instrument's timestamped effect, possibly a `cutoff_breach`).
- To recognise §8.5's worker-side Claude Code where `/proc/<pid>/exe` is another user's, the executor checks the program its command line names by file identity or content, never by name, flags or environment.
- The launcher pushes no notices (§8.6): the host stores each admission and gate refusal it reads before acting on it or reading past it.
- Disk pressure (§8.6): each store publishes whether it can be written, probed at most every 5 s, and a commitment waits, recording nothing, until all can be.
- A launcher record found not intact settles an in-flight dispatch by §8.6's fifth row: its process taken as possible, `orphan_running` folded into one `outcome_unknown` hold that keeps the slot until your release.
- D15's pruning runs in each settlement's or verified termination's transaction and prunes v1-submitted tasks like v2 ones; v1 reads the tombstone as no record (`404 unknown_task`).
- v1 answers beyond §7.7, asserted in V1-REG: `401` (`no_credential`) before an engagement opens; `400 invalid_request` for a malformed query string (R1: `404`) or a prompt starting with `/`; `executor_failed` for a task closed before dispatch, its v2 code in the message.

**Open items (§5.7).**
- Every row of the requirement status under the launcher is open, since none of its gates ran:
  - OD-1, headless and for a local copy;
  - OD-16 as restated;
  - R1a-04's brief-only context and a return's own history;
  - OD-12's cutoff;
  - R1a-05's handoff;
  - OD-8, against other threads and residual R-8;
  - your allowance.
- K-INHERIT and K24 are open, and so is K-CLOUD.
- K-LOCAL is contained as OD-16 defines it, shown by fixtures only (IT-10, IT-10b).

---

## 12. Deployment changes for your sandboxes

| Item | R1 | R1a |
|---|---|---|
| Sandboxes | Two | Three: Codex, worker (the former Claude sandbox) and launch (operator-only), with the project tree the only shared mount |
| Processes | `orbital-bridge serve` in the Claude sandbox | `orbital-host serve` on your host; `orbital-launcher serve` in the launch sandbox; the executor with its exec service in the worker sandbox, as `orbital-exec`, and tool commands as `orbital-tool` (OD-17); `orbital-codex serve` in the Codex sandbox; all from release copies outside every agent-writable mount |
| Ports and policy | Claude sandbox 8765 published | Host `127.0.0.1:8765` (host service). `sbx port publish`, each to host loopback: the worker sandbox's 8775 and 8776, the launch sandbox's 8780, the Codex sandbox's 8768. The launch sandbox is allowed Anthropic hosts and `localhost:8776`; the Codex sandbox `localhost:8765`; the worker sandbox nothing on localhost. Every Anthropic host is denied to the Codex and worker sandboxes |
| Credentials | One `ORBITAL_BRIDGE_KEY` in both sandboxes | Codex sandbox: the coordinator credential file, and the relay key, entered when the relay starts. Worker sandbox: `ORBITAL_EXECUTOR_KEY`, set only in the shell that starts the executor (`read -rs ORBITAL_EXECUTOR_KEY; export ORBITAL_EXECUTOR_KEY`), never in `/etc/sandbox-persistent.sh`, a profile, the worktree or history. Launch sandbox: the launcher key; your claude.ai login with Docker Sandboxes' injection. Host: executor, launcher and relay keys, trusted signers, your signing key. Nothing credential-bearing goes into the project tree. |
| Codex | — | Thread C on the relay's app-server; the TUI attached through its proxy (S-0c) |
| Standalone Claude | Any sandbox | Not in the engagement's worker sandbox, which has no route: a separate sandbox (§5.10) |
| First use | `submit` at once | `orbital-control engagement create`, a first session, then tasks |
| R1 procedure | `plans/R1.md` §16 | Valid only for the unchanged R1 code (Phase 0.5) |

---

## 13. Limitations, risks and assumptions

| # | Item | Kind | Handling |
|---|---|---|---|
| K1 | `--resume` in print mode keeps the id; `init` reports `session_id`; a resume's history equals the launcher's chain | Assumption | Phase F (F-2) |
| K2 | `CODEX_THREAD_ID` reaches Codex's shell; `*KEY*` variables do not | Assumption | S-0; hints never authenticate |
| K3 | Thread proof | **Operator decision OD-8**; Open | The relay's attestation (§5.7); residual R-8 needs S-0b |
| K4 | Transcripts | Placement | In the launch sandbox, out of the agents' reach; the launcher's digest chain detects a bypass of the file tools' rules before a return |
| K5 | Claude acts inside the worker sandbox | **Operator decisions OD-1, OD-17**; Open until the launcher's gates and S-LW pass | Prevention at the launcher (§5.7); tool commands as `orbital-tool`, the executor as `orbital-exec` (OD-17) |
| K6 | Large stream-json output | Risk | Only `init` and `result` kept; 32 MiB cap |
| K7 | A person runs `claude --resume` in the worker sandbox | Risk | No route and no login; `foreign_run`; contained (K-LOCAL) |
| K8 | Clock skew between the host and the sandboxes, and against `decided_at` | Risk | A configurable window for signatures; the cutoff enforced by each enforcement point's time bound on the host's clock, never by its own clock (D29) |
| K9 | Python 3.11+ and OpenSSH on your host | Prerequisite | S-0 |
| K10 | ORBITAL authorities inside a sandbox mount would be agent-writable | Risk | Release copy; start-up refusal |
| K11 | Claude Code's internals change between versions: what it executes, loads and records, and its hook payloads (it updated itself from 2.1.332 to 2.1.336 after revision 3) | Risk | Pinned in the launch sandbox with updates disabled; the launcher refuses a version it has no record for; LG-1, LG-3, LG-7 and LG-8, and the release qualification's runs (RG-1 … RG-3 here and in R3's F-L), re-run after each upgrade you make; an upgrade or a change of the hook settings voids the qualification record (D32) |
| K12 | The launcher is a single point of failure for Claude work | Risk | `launcher_unreachable` refuses admission; the Claude Code process dies with the launcher (`PDEATHSIG`) and is reconciled from its record |
| K13 | Your organization's policy or your plan's terms restrict running Claude Code in a sandbox you provision | Assumption | S-LG4 and your reading of your terms |
| K14 | Claude Code needs a host its launch sandbox's policy denies | Risk | F-1 records the hosts it contacts; you allow them for the launch sandbox only; the Codex and worker sandboxes stay denied every Anthropic host |
| K15 | A restart supersedes an approval waiting for quiescence | By design | You sign again (§6.6), with the same cutoff by default; the timeline shows the superseded decision |
| K16 | Your launch sandbox is bound to an API key (`apiKeyHelper`) rather than your login | Assumption | The launcher refuses to launch until you choose (D23); S-LG4 shows the binding |
| K17 | The end of a task's worker-side processes rests on the executor's evidence | Closed by OD-17 once S-LW passes; **open** in an unsupported deployment without it | The dispatch's cgroup owned by `orbital-exec` (kernel facts); bounded termination |
| K18 | K-LOCAL: a copy of the stock CLI initializes a session locally in a sandbox without your login, or the supervised CLI allocates an id for a native gesture before its first hook | **Accepted as containment (OD-16)** | Contained: no model request or delegated tool, no login, trusted record or selection, and under OD-17 nothing outside the starting task; reported, never called prevention (§5.7) |
| K19 | K-CLOUD: a cloud session opened from the terminal by a person | **Open** | No local setting disables cloud sessions (documented); R3's arbiter refuses the gestures it recognizes; your organization's policy can disable them, and K-CLOUD closes only when a cloud gesture typed into a terminal is shown refused by it, not on a policy document alone |
| K20 | Landlock or cgroup delegation unavailable in your launch sandbox's kernel | Assumption | LG-3, LG-9; if missing, the launch-side rows of §5.7 are open and I bring you the options |
| K21 | Hooks fail open on a timeout or failure by default (documented) | Risk | ORBITAL's hooks set `onFailure: "block"`; a CLI mode carries real briefs only once it is qualified (D32): its gate shown failing closed for each failure kind (print mode: Phase F's RG-1 … RG-3; a terminal: R3's F-L), or the launcher's own check before the hand-over shown to be an independent barrier; until then the mode refuses real briefs (`release_gate_unqualified`). A written prompt's delivery is `unknown` unless admitted, a verified provider error, or, on a mode qualified by its fail-closed evidence, the gate's refusal or a closure with no release recorded (D32) |
| K22 | K-INHERIT: a copy that an approved task's tools start writes the shared project with that task's authority, through its start-up hooks and MCP servers | **Open** | Bounded by the task's cgroup and cutoff (OD-17); attributed to the task and reported (`nested_run`); a relaxation for your decision only (§5.7) |
| K23 | A pause of a sandbox's virtual machine that its clocks do not show, during a partition from the host, delays the cutoff by the pause | Limitation | LG-10 shows what your machines show; a fresh exchange restores the bound as soon as the link returns (§6.6) |
| K24 | A project write or provider submission after the signed time, during a freeze that the kernel confirms late, or after a forward step of the host's clock larger than ε during a partition | **Open** (every current deployment) | Closure and the freeze request at the cutoff minus m, on the supported profile (S-LW); a late freeze recorded `freeze_late` and an observed late effect `cutoff_breach`, each shown as a failure of the cutoff with its own evidence (§6.6) |
| K25 | An approved change ends A's process and still does not start B: the approval expires or the cutoff passes after A's end was authorized, B fails to start, you abort after A's end was authorized, or a restart supersedes the decision | By design (your statement that A may stay selected with its process stopped) | A's process state is recorded with the transition and shown with its cause; until both of A's exits are confirmed, its drain hold keeps the slot and the fence on A; nothing restarts A by itself; in R3 you restart it (D11) |

---

## 14. Out of scope

R2 (skills, events, replies), R3 (cockpit, terminals, takeover, Stop, usage, Git, metrics), R4 (Linux host, remote monitors); cancelling a running task through the API (R3's Stop); TLS on the agent gateway; more than one engagement at a time; the reusable dual-sandbox integration harness (a separate host-side component, planned later); a permanent test suite; a provider gateway (a later proposal that needs a named capability gap, §5.8).

---

## 15. Definition of done

- [x] G0: Revision 9 approved by you on 2026-12-07; D19, D24 and D25 settled (OD-13, OD-16, OD-17); its recommendations among D1–D34 stand as approved with it (D2's enforcement, D9's requirement, D13's cutoff and D16 are yours). G0 needs no decision about a live run.
- [x] G2, separately and only before a live run: P1 granted with its ceiling, or Phase F and Stage R recorded as not run, their items unverified. *(2026-12-10: P1 not granted; Phase F and Stage R recorded as not run, §11.8.)*
- [ ] Phase 0.5: your R1 re-test results recorded. *(2026-12-10: not recorded yet.)*
- [x] Phase F done under G2, or recorded as not run; LG-1, LG-3, LG-7, LG-9, F-10, the release check's order and print mode's release qualification (RG-1 … RG-3) recorded. *(2026-12-10: recorded as not run, §11.8; these items are open and no qualification record exists.)*
- [x] G1: phases 1–8 committed in order; the whole matrix passes on 3.14, 3.11, 3.12. *(2026-12-10: fixture-verified, §11.8.)*
- [ ] Stage R within the granted ceiling, runs counted per §3.3. *(2026-12-10: not run, 0 runs.)*
- [ ] Documents reviewed; hand-over recorded. *(2026-12-10: hand-over recorded in §11.8; the documents await your review.)*
- [ ] G3 (headless): S-0 … S-7 passed with live ids recorded separately; the headless gates passed, or left open by your explicit decision (LG-1 … LG-5, LG-7 in print mode, LG-9, LG-10, the last drilled); print mode's prompt release qualified (D32), without which S-1 … S-7 cannot pass; S-LW passed (OD-17), so the cutoff and handoff claims rest on the supported profile; S-0b recorded as provisioned or not; OD-1 shown met as OD-16 defines it for local copies, K-INHERIT and K24 reported open, K-CLOUD open unless its enforcement is shown, and OD-8, or each left open by your explicit decision on the items of §5.7; your allowance shown kept (S-LG4). The interactive gates (LG-6, LG-8, LG-7's terminal part) and the terminal's release qualification recorded pending, for R3; every observation skipped, or shown by fixtures only, recorded pending.

---

## 16. Forward compatibility with R2, R3 and R4

| Later need | Provided by R1a | Added later without rework |
|---|---|---|
| R2 events, replies, reports | Host store with migrations; the launcher and its record; `/x1/state`; epochs; attested forms naming session and revision | Events at the host; a worker socket at the executor; `reply` as an attested form; the reporting window closed on the launcher's end-of-root record or the local deadline; report capacity reserved for every unfinished stream before a dispatch, in §8.1's capacity step, outside the host's lock |
| R2 skills | `delegate`, `propose` in the attested form; `--print-delimiter`, `--heredoc`; `context.skills` with per-file entries | Skills use these commands; the launcher writes and hashes the worker skill |
| R3 cockpit | Authority on the host; must-understand decision documents rendered from their bytes, with the exact cutoff | The app renders and signs the same documents, `extend_deadline` included |
| R3 interactive terminal | Slots kept until termination is verified; dispatches with `deadline_at` at the launcher; the launcher's gates, release check, admission records, freeze and abort; the three outcomes; retirement and quarantine; turn boundaries acknowledged by the exec service | Interactive turns as dispatches; the PTY owned by the launcher; the authority to end A applied to a live terminal; Abort activation in the app; signed extensions; the terminal's release qualification; the interactive cases R1a leaves pending |
| R3 Codex relay | The relay's app-server on thread C, the TUI proxy's thread lock, the attestation ledger | The relay-owned TUI in a PTY, the composer, human-only approvals, usage, Git |
| R4 remote | Host store, socket, launcher, executor and relay links; trusted signers; decision version 1 must-understand; the authorization epoch | Decision version 2 with a host challenge; host-ordered commitments (OD-11), the authority to end A among them; recovery epochs; re-pairing after a restore (OD-18); redelivery only on evidence that survives the failure |

---

## 17. Revision 9 and 8 corrections

Revision 8 was not approved on its own, so its corrections stay listed beside Revision 9's; you approved them with Revision 9 on 2026-12-07.

### 17.1 Revision 9

Each row names the governing requirement or decision, the enforcing component, a test that fails on revision 8, and the evidence that closes it.

| # | Correction | Governs | Enforced by | Test failing on revision 8 | Evidence to close |
|---|---|---|---|---|---|
| C9-1 | A's drain hold: opened with the authority to end A, it keeps the slot and the fence on A whatever becomes of X; it is released only when both of A's exits are confirmed, or on the launcher's final record that the drain never applied (refused, or revoked by its id); an abort after the authority is acknowledged at once, with B suppressed for X; the hold is recovered and reconciled after a restart or a reconnect | R1a-04, R1a-05, OD-14 | Host, launcher | IT-13c (f): under revision 8, an abort after the authority releases the slot and the fence when X closes, so a new delegation reaches A just before the delayed drain ends it | UT-HANDOFF, UT-EPOCH, IT-13c (f)–(h); R3's IT-3-30 (e) |
| C9-2 | The slash-command accounting settled as OD-19 and recorded in §3.3, §5.1 and C8-6 | OD-5, OD-19 | — | — | §3.3 |

### 17.2 Revision 8

Each row names the governing requirement or decision, the enforcing component, a test that fails on revision 7, and the evidence that closes it. Revision 7's corrections are in `bdf88e8`.

| # | Correction | Governs | Enforced by | Test failing on revision 7 | Evidence to close |
|---|---|---|---|---|---|
| C8-1 | The authority to end A: rechecked, then durably ordered with the slot reserved and new work on A fenced; the launcher rechecks A's exact process and writer generation; B's dispatch only after A's exits and within the signed conditions; a restart after a drain without a dispatch supersedes the decision | R1a-04, R1a-05, OD-14 | Host, launcher | IT-13c: under revision 7, R3's step 2 ends A's terminal while R1a's event 2 still requires A ended before its recheck, so a cancellation or expiry at that moment leaves A ended and B unstarted | IT-13c; R3's IT-3-30; R4's IT-4-20 |
| C8-2 | Admission in three steps: the attestation consumed once at intake and bound to the request and target; capacity awaited outside the host's lock; the commitment revalidated from the stored authorization | R1a-04, R1a-06, OD-8 | Host | IT-05b: revision 7 obtains the executor's grant under the host's lock and consumes the attestation after it, so a deferral that outlasts the attestation cannot dispatch, and R2 consumed it at deferral instead | IT-05b, UT-ATT; R2's IT-2-24 |
| C8-3 | Prompt release qualified per CLI mode: real briefs only once the gate is shown failing closed, or an independent barrier holds; the gate checks are counted, harmless submitted runs | R1a-04, OD-1, OD-5 | Launcher | UT-RELEASE: revision 7 dispatches real briefs on a mode whose gate failure only turns delivery into `unknown`, and counts no run for its gate checks | UT-RELEASE; Phase F's RG-1 … RG-3 |
| C8-4 | Two failures of the cutoff kept apart, a late freeze and an observed late effect, a late response being neither; per-endpoint enforcement and exit carried on the task | OD-12, OD-3 | Launcher, exec service | IT-15b: revision 7 records a late freeze with no observed effect as `cutoff_breach` | IT-15b, UT-TIME |
| C8-5 | Acceptance aligned with the evidence: G3 counts the headless gates, the interactive ones pending for R3; S-LW required for every cutoff and handoff claim; K-CLOUD closed only by demonstrated enforcement; P4 no longer calls S-LW optional; `deadline_at` follows D30 | OD-17, OD-16, OD-12 | — | — | §3.4, §5.7, §15 |
| C8-6 | Live budget inside 19: three gate runs added to Phase F; L-5 in one run; L-6 shown without a run. §3.3 now states that a slash command the CLI handles locally is not a run, its unit reserved first and released only when the relay shows no model request. **Confirmed by you on 2026-12-07 (OD-19):** a unit reserved before each slash command, returned only for one proven to have been handled locally with no model request; `/compact`, ordinary submitted prompts (ones blocked before provider contact included) and uncertain cases charged; the ceilings unchanged | OD-5, OD-19 | — | — | §3.3, §11.1 |

## 18. Revision history

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-11-28 | Initial plan for review (`85d557d`). |
| 2 | 2026-11-29 | Host-side authority; signed decisions; outcome classes; v1 per OD-2; R1 re-test first; run definition (`b55a739`). |
| 3 | 2026-11-30 | (`4ce7259`) Your nine operator decisions. A provider gateway under your control prevents unauthorized creation and switches and attests the selected thread, with feasibility gates and named residuals. Recovery by gateway evidence. One canonical deadline. Must-understand decision documents with the full brief. v1 retention answers. Runs recounted. Gates separated. |
| 4 | 2026-12-04 | (`120bacb`) Your three decisions of 2026-12-04. The launcher, the gateway and their combination compared on one scenario, G recommended, your choice pending, dependent sections conditional. The gateway rewired so that your claude.ai login stays in use. Every Anthropic host denied to both agent sandboxes. A signed exact cutoff for the approved first task, with signed extensions and one outcome. Slots kept while leftovers run. Delegations bound to the selection revision. Dispatch openings reconciled by id. Independent evidence named. Authorized context and history checked. A new authorization epoch at every start. §17 lists the corrections. |
| 5 | 2026-12-04 | (`7eb7dff`) Your decisions of the Revision 5 request (OD-13 … OD-15) and your answer to D24 (OD-16). The isolated launcher as the design; the gateway and the combination conditional on a named capability gap. Owners and enforcers mapped; Claude Code confined by the kernel in the launch sandbox; session gates for native and internal changes; the local-initialization limit (K-LOCAL) put to you as D24 and settled as OD-16 (containment). The handoff as three observable events with Abort activation. Decisions naming the Codex thread and the full context. The cutoff enforced by the launcher's freeze; extensions only as the launcher records them. The relay in R1a for thread proof. F-8 replaced by an enforcing fixture. §17 lists the corrections. |
| 6 | 2026-12-04 | (`bece7b6`) The review of the Revision 6 amendments, from Revision 5 as committed in `7eb7dff`. Your D25 and R4's D15 recorded as OD-17 and OD-18, and OD-16 as you restated it. The supported launcher and worker profile; the boundary before your approval, surface by surface, with K-INHERIT left open. One release check before any prompt leaves; admission only from a provider-originated response. Selection, process and delivery kept apart; only fresh ids retired, existing conversations preserved with quarantined additions. The cutoff enforced at both effect boundaries by a time bound with a margin; extensions only with the worker's acknowledgement. G0 without a live-run decision. §17 lists the corrections. |
| 7 | 2026-12-05 | (`bdf88e8`) The review of the Revision 7 amendments, from Revision 6 as committed in `bece7b6`. Extensions committed by the launcher after the worker is prepared, each endpoint extending only with commit evidence. A late effect recorded as a cutoff failure, the exact guarantee open. Prompt release fails closed. Containment recorded per route. §17 lists the corrections. |
| 8 | 2026-12-06 | (`4ce44bb`) The review of the Revision 8 amendments, from Revision 7 as committed in `bdf88e8`. The authority to end A durably ordered before A is touched, B started only within the signed conditions. A delegation admitted once, its capacity awaited outside the host's lock. Prompt release qualified per CLI mode, its gate checks counted. A late freeze and an observed late effect kept apart. G3 split from R3's interactive gates; S-LW required for cutoff and handoff claims. §17 lists the corrections. |
| 9 | 2026-12-07 | (`4d84779`; approved by you on 2026-12-07) The review of the Revision 9 amendment, from Revision 8 as committed in `4ce44bb`, with R2, R3 and R4 approved at Revision 8. A's drain hold: after an abort that follows the authority to end A, the slot and the fence on A stay held until A's exits are confirmed, or until the drain is shown never applied and made inert; B is suppressed for X. Your slash-command accounting recorded as OD-19. §17 lists the corrections. |
