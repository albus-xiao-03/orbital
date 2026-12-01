# R5p Implementation Plan — quota-management skills for Codex CLI and Claude Code

> **Status:** Revision 8, **awaiting your review**. Nothing is implemented. You authorized plan and appendix revisions and offline verification with synthetic inputs, fake clocks and recording launchers (2026-12-01). Implementation, installation, live provider calls, Phase F, Stage L and changes to your accounts or CLI settings remain outside it; you perform live verification in the respective sandboxes. U-1 … U-5 and the pending requests RQ-1 and RQ-2 remain open.
> **Implements:** `specs/R5p.md` (R5p-01 … R5p-09, acceptance R5p-A1 … R5p-A9, release criterion), unchanged · **Builds on:** no ORBITAL code; R5p runs with the bridge stopped and only observes a bridge-owned writer (§18) · **Governed by:** `CONSTRICTION.md`, which overrides this plan, every decision in it and every permission recorded in it.
> **Branch:** `feature/dynamic-workload`. Revision 7 was reviewed at `a3ddbe4`. Before this revision, the local branch and your host repository both pointed at `a3ddbe4`, so there was no later work to preserve (§3.3). For R5p only, the spec's `feature/dynamic-load` reads as this branch (O-1). O-2, O-3 and OD-4 are preserved; O-4 stays deferred.
> **Inputs:**
> - `specs/R5p.md`;
> - your review of Revision 7 (two owner-run blockers and 13 items, mapped in §1.2), of Revision 6 (13 findings), of Revision 5 (13 items), of Revision 4 (10 findings), of Revision 3 (8 items), of Revision 2 (8 items) and of Revision 1 (21 findings);
> - the environment record `.tmp/r5p/setup-20261130/environment.md`;
> - provider documentation, help texts and the offline app-server schema under `.tmp/r5p/plan-20261130/` and `.tmp/r5p/setup-20261130/reference/` (§2.3).
>
> **Labels used throughout:**
> - **Doc** — documented provider behaviour, cited as a fact C1 … C21 (Claude Code) or X1 … X16 (Codex) in §2.3.
> - **Assumption (F-…)** — not yet established; the named Phase F run of yours settles it. §5.3 says which mode is affected if it fails, and what remains usable.
> - **Choice** — my proposed implementation choice, recorded as a decision D1 … D50 (§5.6), for your approval.
> - **Operator decision** — settled by you (O-n, OD-n). **Yours (U-n)** — still open for you (§5.7). **Request (RQ-n)** — a permission request, not granted.
> - **F-…** — a Phase F feasibility run you perform. **L-…** — a Stage L live acceptance run you perform. **E-…** — an optional experiment, kept apart from the copyable procedures.
> - **Partial** — a capability limit that remains even when every run passes (§1.3).
>
> **Words used:**
> - *Skill*: one installed `quota-management` package for one CLI: instructions, hooks, the `qm` command and a pinned copy of the runtime.
> - *Runtime*: the Python package `orbital_core.quota`. *Runtime store*: its private state directory in the sandbox.
> - *Task*: your objective as the skill records it. *Step*: one bounded unit of work the agent admits through the policy. *Useful step*: a step with an observable result and a practical checkpoint (§7.7).
> - *Checkpoint*: a numbered, atomically saved record of a task. *Wake*: one persisted, cancellable intent to continue one checkpoint once.
> - *Owner*: the single mechanism allowed to deliver a wake's continuation. *Standby*: a mechanism that may become owner only through a recorded handoff.
> - *Helper*: the one-shot process `qm wake run`; while an automatic turn runs, it is that turn's *controller* (§9.3). *Writer*: a CLI process that can append turns to a session. *Lease*: the record of which writer runs the session's active turn (§9.4).
> - *Deliverable*: a path the task must create or change; *done-check*: a command whose success after the last change shows it done (§7.7). *Stop request*: a prompt of yours that is one of the fixed stop phrases, or, around a quote of our text, holds one as a sentence of your own words (§7.7).
> - *Meter*: one provider window of one account and window instance; a blocker clears only through its own meter (§6.2). *Named configuration*: a surface and recovery mode whose clearance, ownership, permission and operator-control requirements can all be qualified (§5.3).
> - *Window*: a provider quota window. *Band*: the policy level a window's usage selects. *Point*: one percentage point of one window's own allowance.
> - *Consumed*: quota already spent. *Outstanding*: quota reserved for admitted work that has not been spent yet (§7.2).
> - *Sample interval*: the interval in which a provider sampled a reading's value. *Dated*: a reading whose sample interval is bounded by qualified evidence (§6.1).
> - *Attached recovery*: delivery through the session's existing writer. *Detached recovery*: resuming the saved id in a new process after the previous writer is proven quiescent.
> - *Shifted-policy*: a live run whose thresholds you moved from your terminal. *Natural*: a run driven by the provider's own meter or reset.
> - *Operator*: you.

## Contents

1. [Summary](#1-summary)
2. [Starting point](#2-starting-point)
3. [Compliance and permissions](#3-compliance-and-permissions)
4. [Requirements traceability](#4-requirements-traceability)
5. [Architecture and decisions](#5-architecture-and-decisions)
6. [Quota evidence](#6-quota-evidence)
7. [Workload policy](#7-workload-policy)
8. [Checkpoints](#8-checkpoints)
9. [Wakes and continuation](#9-wakes-and-continuation)
10. [Operator control](#10-operator-control)
11. [The two skills](#11-the-two-skills)
12. [Package layout](#12-package-layout)
13. [Implementation phases and commits](#13-implementation-phases-and-commits)
14. [Verification plan](#14-verification-plan)
15. [Risks](#15-risks)
16. [Out of scope](#16-out-of-scope)
17. [Definition of done](#17-definition-of-done)
18. [Forward compatibility and the bridge](#18-forward-compatibility-and-the-bridge)
19. [Revision history](#19-revision-history)
- [Appendix A. Your verification procedures](#appendix-a-your-verification-procedures)
- [Appendix B. Design walkthroughs](#appendix-b-design-walkthroughs)

---

## 1. Summary

You give Codex or Claude Code an ordinary development task and walk away.
- **While a useful step fits, the agent keeps working.** It reasons, implements and verifies at normal depth, with no prompt from you, and narrows concurrency as windows fill.
- **When a real limit requires a pause,** the hooks pause the agent themselves, with no extra model turn, and the unfinished work is checkpointed.
- **Once capacity is verified for the actual blocking meter,** the skill continues the exact unfinished task once, in the same authorized session, and you can take control throughout that continuation.

The primary concern, premature stopping, drives the design. The agent stops early only on proof, never on uncertainty, and never on its own say-so:
- **Completion follows what you actually asked for** (§7.7). Before any work, the hook records an obligation record from your prompt: its kind (change, review, diagnose, verify, question), its parts, and a role for every item it names: input, editable, prohibited, expected output, done-check, or a report command whose failures you want to hear about. "Review `src/parser.py` without editing it" ends with a review; "Why does `make test` fail?" ends with a diagnosis; "Run `pytest` and report failures" ends with the failures. Already-correct code and documentation-only work have their own endings. Each requested part keeps its own evidence: "fix A, then report remaining failures" completes with A verified and an unrelated pre-existing failure reported, shown by a baseline taken before the first edit (or reported as unverified), while "make the whole suite pass" still needs a green suite. A requested behaviour needs a test that fails before the change and passes after it; a test name proves nothing. A partial edit plus a green legacy suite never closes a multi-part task. A later prompt of yours revises the obligations ("leave A untouched and only review B" retires the edit of A); the agent never can.
- **Only you can stop it.** Your stop counts only from your terminal, a typed `qm:` line, or one of the fixed stop phrases, which the hook recognizes itself. Scheduled text is never a control; a cross-session stop phrase is only a resumable, marked pause.
- **Nudges cannot loop or lapse quietly.** A turn without an accepted ending is nudged up to three times per stall; only a genuinely new result renews that budget. One prompt-ownership rule everywhere: a valid unused nonce, issued and used in one non-empty session, makes a prompt our nudge; our text alone without one is ambiguous and inert; your own words, even after `[qm-nudge` or around a quote of ours, are yours, and a stop request among them is applied.

**What else holds:**
- **Two skills, one pinned runtime, no bridge.** Each skill is self-contained and works with the other agent offline and the bridge stopped. A one-shot helper owns each pending wake; there is no supervisor. The default bands are 60/80/90 %.
- **Quota accounting is right in both directions (§7.2, §7.4).** The latest reading is the floor: an older reading or estimate can lower only what is still charged for a running item, never the latest value (W18: 60 then 78 never admits a four-point child across 80). No shared reading reduces a running child's reservation, and finished work counts as included only under a posting delay observed on this account (W12, W24, W25); the parent's own work that fits still runs. Posting delay, external use and a single response's cost are admission estimates. An active task's first stale 95 % with a failed refresh continues one bounded step while rechecking (W16); a task already paused on a confirmed blocker waits for affirmative clearance (W17). A local 30 % threshold, a 35 % reading and an ambiguous throttle never prove provider exhaustion (W19). Ordinary low-use concurrency runs at once (W20). The 82 % shorter step, the 89 % half-point test, the exact two-point exception and the split for an uncertain cost are kept.
- **Freshness and applicability for the actual blocking meter (§6.3–6.4, §9.1).** A window's value is dated only by its own reset, and is fresh only within 300 s of it (W21): a five-hour rollover never dates the weekly value or `ordinaryUsageAllowed`, and a provider exhaustion survives it (W22). No read can show an availability flag current, so a flag-raised incident is manual, that incident only, while threshold blockers keep clearing on their own. Mixed-age rows are dated row by row; a forecast that moves early dates nothing by itself. A matching model slug or a coincident account failure never makes a bucket govern. An unavailable `ordinaryUsageAllowed` matters only to the incident that needs it. Where the interface cannot date a recovery, the wake shows the exact manual check. Your university account keeps its independent `/usage` recovery; a weekly blocker with only a five-hour row stays held.
- **Delivery and replay (§9.5).** Replay needs the exact gate rejection, every record its transport needs (a complete `exec` stream and exit; on the daemon the returned turn and its notifications), and explicit evidence that no model turn ran, with every source reconciled against the gate's turn: evidence of work anywhere vetoes it (§3.3). Receipt, the start of the next action, and a verified productive result are separate records.
- **Who can act (§7.8, §9.4).** An indistinguishable Codex child never acquires parent authority: such requests are rejected while any child lives. A child's background job is tracked by durable evidence, its ownership passes to a worker it starts later, and R5p's own helper is recognized by its recorded instance, never held as ambiguous. Writer roles are read from the command line by position, never by words in it; checks are bound to the owning instance and repeated last before a resume; incomplete visibility is ambiguous, never idle.
- **Control through turn end (§9.8, §10.4).** A native wait you picked changes ownership only on observed events, and a generic `quota_auto_resume_disabled` returns nothing unless it follows our own gate's block. One controller per automatic turn owns its timer; on attached Claude it signals only a turn shown active at that moment, or reports the next-hook limit. A lost launcher holds uncertain delivery for reconciliation.
- **Identity, permissions and effects (§8.3, §9.6).** The sign-in type alone binds no account; exact binding needs the same user-specific identifier at every observation of its path, and shared identifiers are labelled partial wherever they are used. Settings and MCP files are compared by content. Equivalent retries are denied across tools and spellings, and "not done" needs authoritative evidence that the effect did not occur: a local failure can follow a remote success.
- **Disable across linked worktrees (§11.2).** Ownership per physical file, key and list entry; prior states restored exactly; disabling A leaves B working; `config.toml` is never written.
- **Full support is per named configuration (§5.3, §13.5).** One useful configuration per provider is the minimum owner-run path: NC-C-print and NC-X-exec, 15 and 18 live runs before repeats (each including its Stage L setup run); NC-X-exec needs no daemon case. Further surfaces are increments. An unqualified capability blocks only the configurations that need it. A Stage L verdict and its hand-over read one release record: dispatches bound to the task's session, distinct checkpoints and turns, L-13's turn bound to its dispatch, an actual interrupt kept apart from a next-hook fence, and each case's final state. Every published case block now does nothing at all unless its case started.
- **Verification.** I verify only offline: the toolkit, its reproductions and the plan's checks. Every runtime rule is a planned fixture; every live observation is yours and pending.

### 1.1 What changed in Revision 8

| Area | Revision 7 | Revision 8 |
|---|---|---|
| **Owner-run blocker: a failed start** | After `qmf.sh` refused an existing run directory, the rest of a setup block still ran in your directory: F-X6a overwrote your `.codex/hooks.json` and launched the CLI there, F-X2 likewise, and some blocks wrote into the previous run | `qmf.sh` clears its variables and the current-case marker before trying, and every case block runs only behind a successful start (`if … then … fi`, `qmf_ok`); terminal B finds its run through the current-case marker, never the newest directory (A.1–A.3, reproduction b1) |
| **Owner-run blocker: F-C4 liveness** | The exact resume ran with no session id, no hook pid, the old process alive or the closed listing failed; the listing was judged afterwards | The resume runs only after a bound session, the recorded instance proven gone, and a successful, well-formed listing without S, recorded as `liveness` (reproduction b2) |
| Writer roles | Words anywhere in the command line decided, so an `exec resume` whose prompt mentioned "app-server proxy" read as idle | The executable and subcommand are read by position; an uncertain role is a possible writer (§9.4, reproduction 1) |
| Replay | A command notified on the gated turn passed while the scans lagged; a truncated `exec` stream and a missing item scan passed | Notifications keep turn and item identity; each transport's records are required; work in any source vetoes (§9.5, reproduction 2) |
| Claude freshness | A model request in `p5`'s debug log, two analytics URLs, an empty-object row and a corrupt `p1` each passed | One model-work veto over `p1`–`p6` and every channel; the quota endpoint; usable rows; complete streams; the fallback scoped to the configurations that need K-3 (§6.4, reproduction 3) |
| Account identity | An opening email with a corrupt closing record bound exactly | Every observation of the chosen path must be readable and agree; every Claude case records a closing auth status (§13.4, reproduction 4) |
| Completion | The start was "rebuilt" from digests after edits; a test name proved a behaviour | The baseline before the first edit, or "pre-existing: unverified"; a fail→pass transition; an already-correct part without a named check asks you (§7.7, reproduction 5 as a Git check) |
| Codex flags | Two clear reads thirty seconds apart cleared a flag-raised incident; F-X1b's observation came after the export | No read can show a flag current: a flag-raised incident is manual, that incident only; the observation is informational and exported (§6.3, reproduction 10o) |
| Shared reservations | The 300 s default released a running child's reservation at 301 s | No shared reading reduces a reservation; inclusion only under a delay observed on this account; parent work that fits still runs (§7.2, W7, W12, W25) |
| Attached control and native waits | F-C4b passed with no signal sent and on the reverse trace; the controller signalled whatever turn still looked open; `quota_auto_resume_disabled` returned ownership | F-C4b needs delivery to the verified process and the right turn order; an attached SIGINT needs the turn shown active now; the disabled event returns ownership only after our own gate's block (§10.4, §9.8, reproduction 8) |
| Background processes | The helper could be held as ambiguous by inheritance | R5p's helper and controller are recognized by their recorded instance (§7.8) |
| Release records and procedures | L-8 counted one turn twice; L-13 passed without a dispatch; a fence counted as an interrupt; F-C3b lost an outside write; F-X6b-daemon's terminal B expanded `/codex-home` | Dispatches bound to session, checkpoint and distinct turns with productive work; L-13 bound to its dispatch, interrupt and fence apart; writes per event; terminal B initialized in order (reproduction 10) |
| Handover privacy | A sentence under a key named `note` inside a malformed percentage leaked | Fields typed at ingestion; free text only in the exporter's own decisions (§11.10, reproduction 11) |
| Prompt ownership | A continuation with no session id was ours; your stop request quoting the nudge was inert | Ours only for the exact continuation in one non-empty session; your words around a quote are yours, a stop request included (§10.3, reproduction 12) |
| External effects | (accepted) | Unchanged; its rules are re-run as controls |

### 1.2 Disposition

The **Evidence** column says how each fix is established:
- **O**: offline, executed in this revision (§3.3): Revision 7's and Revision 8's published blocks and extracted helpers, run side by side by `repro_rev8.sh` with recording launchers; the earlier reproductions rerun; the regression; the plan's checks. Older tables name the suite of their own revision;
- **F**: a deterministic fixture test planned for implementation, not yet executed (§14.3), with its event trace or worked case;
- **L**: your live evidence, pending (Appendix A);
- **P**: the fix leaves a capability partial on some surface (§1.3).

**Your review of Revision 7 (two owner-run blockers, items 1–13).** Case ids are those of `repro_rev8.sh`. Every result in the last column was observed in this revision, BEFORE on Revision 7's helpers and the blocks of the committed `a3ddbe4`, AFTER on this plan's, unless it says planned.

| # | Item | Revised sections | Evidence | Revision 7 → Revision 8 |
|---|---|---|---|---|
| B1 | A failed start | `qmf.sh`, `qmid.py --current`; every case block of A.2; A.3's start and ending | O: b1 (all 23 setup blocks: 22 cases and the Stage L start), b1+X, b1+C; L: every case | Started from a project with your own `.codex/hooks.json` and `.claude` settings, the run directory already present: CLI launches outside the case **2–15 → 0** in every block; writes to your directory **1–2 → 0** (F-X2, F-X3, F-X5, F-X5b-exec, F-X5b-daemon, F-X6a, F-X6b-daemon, F-X6b-exec, F-X7); the previous run **modified → untouched** in all 23. Controls: F-X6a and F-C4 started normally launch only inside the new case (3 and 3, both revisions) |
| B2 | F-C4 liveness | A.2 F-C4; `qmproc.py`, `qmid.py`, `qmcheck.py` (`liveness`) | O: b2-nosession, b2-nopid, b2-alive, b2-listfail, b2-malformed, b2-listed, b2+; L: F-C4 | Exact-resume launches **1 → 0** with no session id recorded, no usable hook pid, session A's process still running, and the closed listing failing, malformed or still listing S. Control: S bound, its recorded instance gone, a well-formed listing without S: 1 → 1 |
| 1 | Writer roles | §9.4; `qmwriter.py`; A.2 F-X5 | O: 1j, 1k, 1+p, 1+s, 1+i; F: UT-WRITER-BIND (revised 8); L: F-X5 | A live `codex exec resume thr-target -p proxy app-server` in the project: resume launches **2 → 0**; a `codex` process with an option the parser cannot place before `app-server proxy`: **2 → 0** (uncertain, a possible writer). Controls: a genuine `codex app-server proxy` 2 → 2; Revision 7's spawned stdio app-server 0 → 0; nothing else running 2 → 2 |
| 2 | Replay | §9.5; `rpc.py`, `handover.py`; A.2 F-X5b-daemon, F-X5b-exec | O: 2p, 2q, 2r, 2+d, 2+x; Revision 5's R1+; F: UT-REPLAY-5 (revised 8) | Daemon, an `item/started` `commandExecution` notification on the gated turn while the list scans lag: `blocked-dispatch` **PASS → FAIL**; exec, a stream cut short after `thread.started`: **PASS → INCONCLUSIVE**; exec, the item scan before the dispatch missing: **PASS → INCONCLUSIVE**. Controls per transport (daemon: the gated turn terminal with only its user message in every source; exec: a complete blocked stream, its exit status and both scans): PASS → PASS. Anything but PASS leaves the checkpoint intact (§9.5); without the scans before the dispatch, an older turn's reply is not work: INCONCLUSIVE, not FAIL |
| 3 | Claude freshness | §6.4, §10.2, §13.4; A.1, A.2 F-C2; `handover.py`, `qmcheck.py` | O: 3g, 3h, 3i, 3j, 3+c, 3+u; L: F-C2 | A model request in `p5`'s calibrated debug log, telemetry silent: `no-model-request` **PASS → FAIL**, verdict **PASS → FAIL**; success and failure on two analytics URLs containing "usage": `usage-fetch` **PASS → INCONCLUSIVE**; every quota row an empty object: `classes` **PASS → FAIL**; a corrupt line in `p1`'s stream: `cached-fallback` **PASS → INCONCLUSIVE**; K-3 **qualified → not qualified** in all four. Controls: a valid cached fallback, and the quota endpoint's own success then failure, each still qualify K-3. Unqualified, manual recovery applies only to the configurations that need K-3 (§6.4) |
| 4 | Account identity | §9.6, §13.4; `handover.py`; A.2, every Claude case | O: 4h, 4+h, 4+t; F: UT-BIND (revised 8) | An email in the opening auth status, a corrupt closing one, no telemetry ids: binding **exact → partial**, `login-stable` INCONCLUSIVE. Controls: the same email in both auth statuses: exact → exact; no email, one telemetry user id in every probe: exact → exact |
| 5 | Completion | §7.7, §10.2, §11.7 | O: 5a (a real Git repository); F: UT-ROLES-6 (revised 8), E2E-PREMATURE-C/X | Observed: once an unstaged change and an untracked file are overwritten, their starting bytes are in neither the worktree, `HEAD` nor the object store, so Revision 7's baseline rebuilt after the edit cannot exist; Revision 8 refuses it and reports the failure "pre-existing: unverified". Planned: the baseline is a whole-suite run before the first change; a test named for the part shows nothing without a fail→pass transition; an already-correct part with no named check asks you |
| 6 | Codex flags | §6.3, §9.1, B.2; A.1, A.2 F-X1b | O: 10o; F: UT-CODEX-DATE-6, UT-BLOCKER (revised 8); L: F-X1b (informational) | Planned: an incident raised through a flag, the flag read clear twice 30 s apart after every window rolled: **cleared → manual, that incident only**; the account's other wakes, threshold blockers and later unflagged incidents unaffected. Observed: F-X1b's `flags-coherent` in the hand-over you send: **absent → PASS** |
| 7 | Shared reservations | §7.2, §7.3, W7, W12, W23–W25; §11.9 | F: UT-ATTRIB (revised 8), UT-FLOOR, UT-SAMPLE | Planned: W25 at 301 s with a six-minute posting delay: the four-point launch **admitted at 76 → refused at 87**; W12 **admitted (A = 72) → refused (rem = 12)**; W7 counts the child included only under a delay observed on this account; a token count converts to no positive share; the parent's work that fits is admitted in each |
| 8 | Attached control and native waits | §9.8, §10.4; A.2 F-C4b; `qmproc.py signal`, `handover.py` | O: 8a, 8b, 8+; F: UT-CONTROLLER, UT-NATIVE-EVENTS (revised 8); L: F-C4b, L-13 | F-C4b with no deliverable signal (no hook pid): `sigint-interrupts` **PASS → INCONCLUSIVE**; the reverse trace (turn 1 completed, turn 2 never did) with a delivered SIGINT: **PASS → FAIL**. Control: a real SIGINT delivered to the verified process, turn 1 ended without a `Stop`, turn 2 completed in the same session: PASS → PASS. Planned: no hook and no rising status line of that turn within 15 s: no signal, `fence-next-hook`; a `quota_auto_resume_disabled` without our own gate's block returns no ownership |
| 9 | Helper exemption | §7.8 case 5 | F: UT-PROCS (revised 8) | Planned trace: the helper and a late worker start during the supervisor's lifetime: the helper **ambiguous (the wake waited for itself) → recognized by its recorded instance**; the worker holds the attached tick and the detached resume until it exits; then exactly one dispatch |
| 10 | Release records and procedures | §13.4; A.2 F-C3b, F-X6b-daemon; A.3; `qmcheck.py`, `handover.py` | O: 10j, 10+8, 10k, 10l, 10+13, 10m, 10+m, 10n; F: UT-RELEASE (revised 8); L: Stage L | L-8 counting one turn twice: **CASE PASS → INCOMPLETE**; L-13 with no dispatch and an unrelated turn: **PASS → INCOMPLETE**; L-13 on an interrupt-claiming configuration that ended at the next hook while a response ran: **PASS → INCOMPLETE** (a fence). Controls: two dispatches of distinct checkpoints and turns; the timer interrupt bound to its dispatch: PASS → PASS. F-C3b with a turn of yours also writing the file: `admitted-follows-context` **PASS → FAIL**, control PASS → PASS. F-X6b-daemon's fresh terminal B: the goal read's `CODEX_HOME` **`/codex-home` → `~/qm-feasibility/codex-home`** |
| 11 | Handover privacy | §11.10; `handover.py` | O: 11e, 11+p; F: UT-EXPORT (revised 8) | A sentence under `note` in a malformed percentage object: occurrences in the serialized hand-over **1 → 0**, the verdict still computed. Control: a home path 0 → 0 |
| 12 | Prompt ownership | §7.7, §10.3; `hooklog.py`; A.2 F-X6a | O: 12e, 12f, 12g, 12+w, 12+o, 12+r, 12+y; F: UT-NONCE (revised 8); L: F-X6a | The expected continuation with no session id at any hook: F-X6a **PASS → FAIL**; "Stop. You said: <the full nudge>": **ambiguous → yours, a stop request**; our text inside an unrecognized wrapping: **ambiguous → yours** (the nudge text revises nothing). Controls: the whole continuation in one session PASS → PASS; a valid unused nonce: ours; the same nonce reused: ambiguous; your words after `[qm-nudge`: yours, no stop |
| 13 | External effects | kept (§8.3) | O: 13+a, 13+b; F: UT-EFFECTS, UT-EFFECTS-6 | Unchanged, as you asked: a migration that ran before the connection dropped stays unresolved, with no retry; an `ssh` that failed before any session opened allows one retry |

**Your review of Revision 6 (findings 1–13)**, as resolved in Revision 7. Revision 8 revised items 1–12 again and kept 13 (above); where a cell below differs, the Revision 8 table and the sections it names are the current answer. O = executed offline in Revision 7 (case ids of `repro_rev7.sh`, run on Revision 6's and Revision 7's extracted helpers and published blocks); F = planned runtime fixture, with its event trace or worked case; L = your live check, pending.

| # | Finding | Revised sections | Evidence | Revision 6 → Revision 7 |
|---|---|---|---|---|
| 1 | Writer exclusion | §9.4; A.2 F-X5, F-X5b-exec; `qmwriter.py` | O: 1f–1i, 1+0, 1+1, 1+2; F: UT-WRITER-BIND; L: F-X5, F-X5b-exec | Resume launches with a stdio app-server in the project **2 → 0**, elsewhere **2 → 0**; one appearing during F-X5b-exec's scan **1 → 0**; one left by the first resume **2 → 1**; the zero-, one- and two-launch controls kept |
| 2 | Replay | §9.5; `handover.py`; A.2 F-X5b-exec, F-X5b-daemon | O: 2l–2o, 2+C, 2+X, 2+D; F: UT-REPLAY-5 | Equal turn lists with a `commandExecution` on the gated turn **PASS → FAIL**; an earlier conflicting init **PASS → INCONCLUSIVE**; a text delta then `num_turns: 0` **PASS → FAIL**; an item added to an older turn **PASS → FAIL**; controls per transport PASS |
| 3 | Claude `/usage` freshness | §6.4, §13.4, §10.2; A.1, A.2 F-C2; `handover.py`, `qmcheck.py` | O: 3d–3f, 3+u, 3+c; L: F-C2 | Your untied pair: K-3 **qualified → not qualified**; an uncalibrated log beside a valid cached fallback: verdict **INCOMPLETE → PASS**, in agreement with the importer; `usage-fetch` from an uncalibrated log **PASS → INCONCLUSIVE** |
| 4 | Account identity | §6.4, §9.6, §13.4, §5.3; `handover.py` | O: 4d–4f, 4+t, 4+e, 4+w, 4+c; F: UT-BIND | An organization UUID alone, a calibration-only telemetry id, an id missing from one probe: **exact → partial**; one id in every probe and the email in every auth status stay exact; the workspace-only and conflict controls kept |
| 5 | Completion | §7.7, §10.2, §11.7 | F: UT-ROLES-6 (revised), E2E-PREMATURE-C/X | Planned: "fix A, then run `pytest` and report remaining failures" completes with a baseline-shown pre-existing failure; a regression is refused; "make the whole suite pass" kept; an already-correct part beside a separate edit |
| 6 | Codex blocker clearance | §6.1–6.3, §6.5, §9.1, §9.10, W17, W21, W22, B.2 | F: UT-CODEX-DATE-6 (revised); L: F-X1b (`flags-coherent`, a precondition only) | Planned: the seven-minute read **clears → aging, no clearance**; a weekly block and a provider exhaustion survive the five-hour reset; the 15 → 14 → 15 cached row still no rollover; flags per incident; spend control manual |
| 7 | Shared quota reservations | §7.2, W12, W24 | F: UT-ATTRIB (revised) | Planned: W24's four-point launch **admitted at 76 → refused at 87**; the parent's [0, 3] step still admitted (86); W12 and W23 kept |
| 8 | Deadlines and cancellation | §9.3, §9.8, §10.4 | F: UT-NATIVE, UT-NATIVE-EVENTS, UT-CONTROLLER (revised); L: L-13, F-C4b | Planned: one controller table; the trace to `held(native-unknown)` with zero dispatches through `resets_at` + 600 s; the conflicting fixture expectations replaced |
| 9 | Background process lifetime | §7.8 | F: UT-PROCS (revised) | Planned: a supervisor's later worker **not ours → ambiguous** (or ours by session id); the hold kept until no owned process remains; attached and detached alike |
| 10 | Owner and release procedures | §13.4; A.1, A.2 F-X6b-exec, A.3; `qmcheck.py`, `qmctx.py`, `handover.py` | O: 10b–10i, 10+13, 10+4; F: UT-RELEASE; L: Stage L | Successful L-9, L-10 and L-13 disable endings **CASE FAIL → PASS**; an L-9 left enabled **PASS → FAIL**; L-8 with one dispatch and L-13 without its journal record **PASS → INCOMPLETE**; L-4's exported account, session and turn **null → references**; terminal B's goal read **not recorded → recorded** |
| 11 | Handover privacy | §11.10; A.1; `handover.py` | O: 11c, 11d, 11+p; F: UT-EXPORT | A sentence in malformed `num_turns`: **3 occurrences → 0**; as a key: **1 → 0**; the record still usable |
| 12 | Prompt ownership | §7.7, §9.5, §10.3; A.2 F-X6a; `hooklog.py`, `mkhooks.py` | O: 12a, 12+, 12-ours, 12-reused, 12-missing, 12-wrapped, 12-other-session, 12-operator; F: UT-NONCE (revised); L: F-X6a | F-X6a on a message mentioning the run token **PASS → FAIL**; the whole continuation PASS; a reused, missing, altered or copied nonce: ambiguous; your own words after `[qm-nudge`: yours |
| 13 | External side effects | §8.3, §10.2 | O: 13c, 13d, 13a, 13b, 13+ (each revision's stated rule); F: UT-EFFECTS, UT-EFFECTS-6 (revised) | A migration run by `ssh`, then a dropped connection: **retried, applied twice → unresolved**; a publish accepted, then timed out: **second publish → unresolved**; the git examples kept; a failure before connecting still allows one retry |

**Your review of Revision 5 (items 1–13)**, as resolved in Revision 6. Revision 7 revised every item again (above); where a cell below differs, the Revision 7 table and the sections it names are the current answer. O = executed offline in Revision 6 (reproduction numbers of `repro_rev6.sh`); F = planned runtime fixture; L = your live check, pending.

| # | Item | Revised sections | Evidence | Revision 5 → Revision 6 |
|---|---|---|---|---|
| 1 | F-X5 writer admission | A.2 F-X5; `qmwriter.py` | O: 1a–1e, 1+ | Resume launches: busy 0 → 0, unavailable 0 → 0, malformed **2 → 0**, incomplete 0 → 0, changed instance **2 → 0**; idle control 2 → 2 (the detached resume and the approval resume, each behind its own final check) |
| 2 | Replay and duplicate delivery | §9.5; `handover.py`; A.2 F-C5b, F-X5b-* | O: 2a–2i, 2+C, 2+X, 2+D; F: UT-REPLAY-5 | Duplicate results, num_turns −1, num_turns `false`, a foreign-thread gate and an unknown status: **PASS → INCONCLUSIVE or FAIL**; controls per transport PASS |
| 3 | University Claude freshness | §6.4, §13.4; A.2 F-C2; `handover.py`, `qmcheck.py` | O: 3a, 3+u, 3+c, 3+b; L: F-C2 | Your false-pass example: K-3 **qualified → not qualified**; each alternative alone and both: case INCOMPLETE → **PASS** |
| 4 | Account identity | §9.6, §13.4; `handover.py` | O: 4a–4c, 4+, 4+u; F: UT-BIND | Two telemetry UUIDs with an auth identity: exact → **conflict**; a shared workspace name: exact → **partial**; two Codex users: exact → **conflict** |
| 5 | Ordinary-task completion | §7.7 | F: UT-ROLES-6, E2E-PREMATURE-C/X | Backoff needs a backoff test; "fix A and review B" needs both; a failing report accepted; "only accepts" retires nothing; Stop applies under `recheck-bounded` |
| 6 | Codex blocker clearance | §6.3, §9.1, W21, W22 | F: UT-CODEX-DATE-6; L: F-X1b (`flags-coherent`, optional) | The cached 15:00 row after a 14:00 forecast is no rollover; the 7-minute read cleared with everything since *a* counted (**Revision 7: it is aging and clears nothing, W21**) |
| 7 | Shared quota and child reservations | §7.2, W12, W20, W23 | F: UT-ATTRIB | W23: the launch refused (P⁺ 87); W12 admitted with the child's usage; W20 runs |
| 8 | Attached deadlines and native cancellation | §10.4, §9.8; A.3 L-13 | F: UT-CONTROLLER-6, UT-NATIVE-EVENTS; L: L-13 on CIa, F-C4b | The controller named and interrupt-only; partial without F-C4b; `timer-interrupt` vs `fence-next-hook`; silent cancel then exit held |
| 9 | Background-process ownership | §7.8 | F: UT-PROCS-6 | Ownership by live ancestry or a recorded session id; otherwise ambiguous, holding attached and detached dispatch |
| 10 | Minimum qualification and Stage L | §5.3, §13.4, §13.5; A.2 F-X6b-exec; A.3; `qmcheck.py` | O: 10a, 10+; L: Stage L | NC-X-exec qualifiable without a daemon; F-C6 optional; **15 and 18** runs; release with missing evidence: **PASS → INCOMPLETE** |
| 11 | Handover privacy | §11.10; `handover.py` | O: 11a, 11b | Planted home paths: **1 line each → 0**, record still usable |
| 12 | Prompt ownership | §10.3, §9.5, §7.7 | F: UT-NONCE-6 | One rule everywhere; ambiguous provenance inert |
| 13 | External effects | §8.3 | O: 13a, 13b (the stated rules on a real git history); F: UT-EFFECTS-6 | Ref advanced over our push: "not done" → **done**; force-pushed over it: "not done" → **unresolved, no retry** |

**Your review of Revision 4 (findings 1–10)**, as resolved in Revision 5 (items 2b, 3d, 4b, 7a and 9a were revised again in Revision 6, above). "R" cases are toolkit reproductions with synthetic inputs, run on both revisions' extracted helpers; "Rev 4 → Rev 5" is what each returned.

| # | Finding | Revised sections | Regression case | Observed (O) or expected (F, L) result | Evidence |
|---|---|---|---|---|---|
| 1a | Roles: inputs, editable, prohibited, expected outputs, report commands | §7.7 | UT-ROLES | Each named item gets one role; a prohibited edit is denied and fails any ending | F |
| 1b | Review without editing; diagnosis; a failing report | §7.7 | UT-ROLES, E2E-PREMATURE-C/X | Each ends normally, a failing run being valid evidence | F |
| 1c | Already-correct code; documentation-only work | §7.7 | UT-ROLES | `no-change-needed` with checks on the untouched workspace; docs without a whole-suite run | F |
| 1d | Partial edit plus green legacy suite on a multi-part task | §7.7 | UT-ROLES | Stays open: a part has no result | F |
| 1e | A later instruction revises or replaces obligations; the agent cannot | §7.7, §10.3 | UT-ROLES, UT-NONCE | "Leave A untouched and only review B" retires the edit of A; the agent's own call is rejected | F |
| 2a | 60 then 78, external use unobserved, an older 61: no four-point child across 80 | §7.2, W18 | UT-FLOOR | Launch refused (P⁺ 83); Revision 4 admitted it (62) | F |
| 2b | 11 of 12 reserved points already reflected | §7.2, W12 | UT-FLOOR | rem = 1; launch admitted | F |
| 2c | Posting delay, external use, single-response cost as estimates | §7.2, §7.4 | UT-SAMPLE | Admission only; never a proof or a clearance | F |
| 2d | First stale 95 % in an active task versus a paused confirmed blocker | §7.4 rule 1b, W16, W17 | UT-STALE-FIRST | Active: a bounded step while rechecking; paused: affirmative clearance only | F |
| 2e | A local 30 %, a 35 % reading and an ambiguous throttle | §7.4, §9.1, W19 | UT-POLICY | `threshold` and at most `suspected`; never `exhausted` | F |
| 2f | Low-use concurrency without a reset; 82 %, 89 %, exactly 2, uncertain cost kept | W20, W1–W4, W14, W15 | UT-POLICY, UT-ADMIT | Three children at 20 %; the kept rows unchanged | F |
| 3a | A five-hour rollover dates no weekly value or permission flag | §6.3, §9.1 | UT-CODEX-DATE | Only a window's own reset dates it | F |
| 3b | Mixed-age rows; a forecast moving early; the first check 7 min after reset; same-window recovery | §6.3, §6.4, §9.1 | UT-CODEX-DATE, UT-BLOCKER | Row by row; the move dates nothing; dated from the reset; a manual path within the instance | F |
| 3c | Slug or coincident failure never governs; `ordinaryUsageAllowed` scoped to its incident | §6.3, §9.1, §5.3 | UT-CODEX-DATE | `applies` only; that incident manual, nothing else | F |
| 3d | University `/usage` recovery kept; weekly held on a five-hour row only | §6.4, §9.1 | R8, R8b, R8+ (freshness qualification); UT-MAPPING | Rev 4 PASS on a zero-byte and on a failed `p6` → Rev 5 INCONCLUSIVE for both; a populated cached `p6` PASS; `usage-fetch` as the second path | O, F, L |
| 4a | Codex: page 1 user message, page 2 assistant reply | §9.5 | R1, R1+ | Rev 4 PASS → Rev 5 FAIL; the control PASS | O |
| 4b | Claude: tool-only assistant event, `num_turns` missing | §9.5 | R2, R2b, R2+ | Rev 4 PASS, PASS → Rev 5 FAIL, INCONCLUSIVE; the control PASS | O |
| 4c | No gate seen; empty item set; malformed record; unrelated new turn | §9.5 | R3, R4, R6, R5 | Rev 4 PASS in all four → Rev 5 INCONCLUSIVE in all four | O |
| 4d | Another Codex turn completing before the target's `turn/start` reply | §9.5 | R7 | Rev 4 `rpc.py` exit 0, the foreign turn's status → Rev 5 exit 5, the target's `failed` | O |
| 4e | Daemon and `exec` qualified independently; ambiguity preserves the checkpoint; receipt, next action, productive result apart | §9.5, A.2 F-X5b-exec, F-X5b-daemon | UT-REPLAY-5; F-X5b-* | Each transport its own case; `uncertain-delivery` with no replay | F, L |
| 5a | A Codex child acquires no parent authority | §7.8, §11.4 | UT-AUTHORSHIP | Rejected while a child lives, never deferred | F |
| 5b | A background job outside the worktree; a process appearing mid-scan; overlap the same for both paths | §7.8 | UT-PROCS | Tracked by descent; `unclassified` holds; attached and detached held alike | F (revised in Revision 6: durable ownership evidence; scans never classify) |
| 5c | Writer bound to the owning instance and repeated at admission; another directory; incomplete visibility | §9.4; `qmwriter.py` | R16, R16+; UT-WRITER-BIND | Rev 4 exit 0 (idle) with a Codex CLI elsewhere → Rev 5 exit 4 (ambiguous); nothing running still idle | O, F |
| 5d | Malformed Claude session lists; malformed Codex goal responses | §9.4; `handover.py` | R18, R15 | Rev 4 PASS "S not listed", PASS "goal absent" → Rev 5 FAIL, INCONCLUSIVE | O |
| 5e | Standalone Codex without a daemon configuration; four children fixture-only | §9.4, §13.5, §14.4 | R16+; E2E-A3-C/X | Idle with no daemon; four children labelled fixture-only | O, F |
| 6a | A native wait you picked, silently cancelled, or firing late | §9.8 | UT-NATIVE-EVENTS | Ownership by observed events only; no dispatch at `resets_at` + 600 s | F, L |
| 6b | What interrupts attached Claude at a deadline mid-response, after the receipt too | §10.4, A.3 L-13 | UT-DEADLINE-TIMER; L-13 deadline on CIa | The controller's timer with F-C4b, else `partial`, stated | F, L, P |
| 6c | Launcher and every hook gone | §9.5 | UT-DEADLINE-TIMER, UT-LAUNCHER | `uncertain-delivery` and reconciliation | F |
| 6d | The one-use nonce; scheduled or cross-session control text | §7.7, §10.3 | UT-NONCE | A prefix without the nonce is yours; a cron "stop" is no control | F |
| 7a | A sign-in type with no identifying fields; a Claude directory and method across an account switch | §9.6; `handover.py` | R20, R20b; UT-BIND | Rev 4 PASS → Rev 5 INCONCLUSIVE; Claude PASS with `binding: partial` recorded (Rev 4: not recorded) | O, F, P |
| 7b | A settings or MCP file changed at the same path | §9.6; `qmsnap.py` | R17; UT-BIND | Rev 4 "untouched" → Rev 5 FAIL "changed: hooks.Stop" | O, F |
| 7c | Lossless references; equivalent retries; verifiable reconciliation; fresh approval when different | §8.3, §8.4, §10.5 | UT-EFFECTS | Signatures across tools; "not done" needs an observation; new approval when different or redacted | F |
| 8a | `autoContinueAtUsageLimit` true, false or absent; per-file ownership; an identical pre-existing rule | §11.2 | UT-WORKTREES | Restored exactly; your rule kept | F |
| 8b | Two linked worktrees in both orders with your edit; B works after A is disabled | §11.2, A.3 L-10 | UT-WORKTREES; L-10 | Both orders pass; `user-edit-kept`, `b-works-after-a-disabled` | F, L |
| 8c | U-3's real repository-wide effect; the `config.toml` contradiction | §5.7 U-3, §11.2, §10.7 | Plan text | Explained in U-3; `config.toml` never written | — |
| 9a | F-C2: every probe variant calibrated; zero-byte `p6`; the cached fallback | A.2 F-C2; `handover.py` | R8, R8b, R8+ | As 3d; calibration covers `calp4`, `calp5`, `calp6fail` | O, L |
| 9b | F-C3: a debug log ending before the fires; captures without API duration | A.2 F-C3; `handover.py` | R9, R9b, R9+ | Rev 4 PASS, FAIL → Rev 5 INCONCLUSIVE, INCONCLUSIVE; full coverage PASS | O |
| 9c | F-C3b: expected content, created by the admitted tick | A.2 F-C3b; `hooklog.py`, `handover.py` | R10, R10+ | Rev 4 PASS on a file written in your turn → Rev 5 FAIL; written in the tick's turn PASS | O |
| 9d | The mapping importer; F-C5's prompt count; restrictions before admission | §13.4; A.2 F-C5; `qmts.py` | R11, R12, R12+; UT-EXPORT | Mapping importable; one prompt in `corr/` (Rev 4: 2, FAIL); reverse order INCONCLUSIVE, normal order PASS (Rev 4: no check) | O, F |
| 9e | F-X3–F-X7 and F-C6: owner, approval request and denial, posture, goal state, correlated workers | A.2 | R13, R13b, R13+, R14, R14+, R15 | Rev 4 PASS on a timeout, on another turn's request, on uncorrelated starts and on a malformed goal → Rev 5 INCONCLUSIVE, FAIL, FAIL, INCONCLUSIVE; controls PASS | O, L |
| 9f | Independent setups; stop on failure or an empty session id | A.3 setup, A.2 F-C5, F-X5 | R22 | Rev 4 called the runtime three times and wrote `stage-l.env` after a failed clone → Rev 5 no call, no file | O |
| 9g | L-9 success and foreign hook; L-10 linked worktrees; L-8 at the actual pause; L-13 distinct results | A.3 | Plan text; `qmcheck.py` labels | Planned commands; labels required per case | L |
| 9h | The settings checker after a same-length change with mtime kept | `qmsnap.py` | R17 | As 7b | O |
| 9i | Sanitized case evidence; validated fields; home-path and MCP-name leaks; raw-output retention stated | §11.10, A.1; `handover.py` | R19, R21 | Rev 4 leaked the server name and the home path, and had no case evidence → Rev 5 clean, with `invalid` for a bad field | O |
| 10a | A minimum owner path, increments, L-13's count, version invalidation, natural resets | §13.5 | Plan text | 14 and 17 (corrected to 15 and 18 in Revision 6) live runs for one configuration per provider; L-13 5 per configuration | — |
| 10b | Phase 0's D1–D35; blocking only dependent configurations | §13.2, §13.5 | `check_plan.py` | D1–D50; per-configuration blocking | O |

**Your review of Revision 3 (items 1–8)**, as resolved in Revision 4; rows Revision 5 changed say so

| # | Issue | Revised sections | Test or observation | Expected outcome | Evidence |
|---|---|---|---|---|---|
| 1a | An ordinary prompt never authorizes the agent to call its own pause your stop | §7.7, §10.2, §10.3, §11.4, D36 | UT-PROGRESS, UT-OBJECTIVE, E2E-PREMATURE-C/X; B.5 step 5 | A yield, nudged; your stop only from your terminal, a `qm:` line or a recognized stop phrase | F |
| 1b | Completion bound to the requested deliverables: `--kind answer` on an untouched coding task; an unrelated green test after a partial edit | §7.7, D37 | UT-DELIVERABLE, E2E-PREMATURE-C/X; B.5 steps 2–3 | The task stays open, and the nudge names the done-check | F |
| 1c | A block with independent work remaining | §7.7 | UT-PROGRESS; B.5 step 4 | Refused until every open action depends on it and every unmet deliverable is listed | F |
| 1d | An identical check renewing the nudge budget indefinitely | §7.7, D38 | UT-NUDGE; B.5 step 6 | No renewal; `stopped_without_progress` after the third nudge | F |
| 1e | Read-only answers, genuine missing input, early completion preserved | §7.7, W10, W11 | UT-PROGRESS, E2E-PREMATURE-C/X; B.5 step 7 | Each still ends the turn, at any utilization | F |
| 2a | At 89 %, run the useful 0.5-point test | §7.4, W2, B.1 steps 2–3 | UT-ADMIT, E2E-A9-C/X | `admit-bounded`, run, refreshed after | F |
| 2b | Exactly 2 points indivisible against only a 2-point maximum | W3, W4, B.1 steps 6–7 | UT-ADMIT | Early pause only for the exact cost; the maximum is run | F |
| 2c | A 20-point or undefended maximum; shrink or checkpoint without an early pause, and without assuming one request fits | §7.4 rule 5b, W14, W15, B.1 steps 8–9, D39 | UT-SPLIT | `split` with a stated budget, or tool by tool behind checkpoints; never a pause | F, P (K31) |
| 2d | A failed refresh never turns an old 95 % into fresh proof | §6.1, §6.5, §7.4 rule 1, W16 | UT-STALE | Never `exhausted`; revised in Revision 5: an active task's first stale sight takes a bounded step while rechecking (rule 1b, W16) | F |
| 2e | A confirmed blocker still needs affirmative clearance | §9.1, W17 | UT-STALE, UT-BLOCKER | Stays through any failed recheck | F |
| 3a | A running child: 12 reserved, 11 reflected | §7.2, W12, D40 | UT-SAMPLE, UT-ADMIT | Only the remaining point counts, plus the readings' rounding; in Revision 5 never below the latest reading (W18) | F |
| 3b | Qualify the posting delay before treating charges as included | §7.2 | UT-SAMPLE; F-X1c, F-C2 and run-time observations | An admission-only Assumption of 300 s, five times the 60 s you questioned, widened at once by any longer delay observed, never used for a proof or a clearance | F |
| 3c | A faster own burn at the same utilization | §7.3, W13 | UT-ADMIT, E2E-A2-C/X | One child instead of two; a shorter step in drain | F |
| 3d | Codex closing or reconciling running children at suspension | §7.7, §7.8, B.4 | UT-CHILD; F-X7 | `close_agent` and `wait_agent` allowed; the controller interrupts child turns on the daemon | F, L |
| 3e | Four children, a late start, an unrelated same-type worker, a background process surviving its parent | §7.8, B.4, §14.4 | UT-CHILD, UT-BGPROC, E2E-A3-C/X (fixture-only) | Each counted and held correctly; four-child coverage labelled fixture-only | F |
| 3f | An ambiguous child never changes or completes the parent's task | §7.8, D13 | UT-CHILD | Unattributed results; revised in Revision 5: Codex requests that change the task are rejected while a child lives (UT-AUTHORSHIP) | F |
| 4a | Status line weekly 95 % against a five-hour-only `/usage` at 20 % | §6.2, §9.1, B.2 step 4, D41 | UT-MAPPING | Held, `waiting(no-dated-source)` | F |
| 4b | The same meter, scope, account and window, or a qualified mapping | §6.2, §9.1 | UT-MAPPING, UT-QUAL; F-C1 with F-C2 | Mapping only by equal `resets_at` on one account | F, L |
| 4c | Independent `/usage` qualification for your university sign-in | §6.2, §6.4 | UT-QUAL; F-C2 | The probe qualified alone, without the status line | F, L |
| 4d | One reset delay cannot date later Codex responses | §6.3, D42 | UT-CODEX-FRESH; F-X1b | Revised in Revision 5: each window dated only by its own reset evidence, per wake and transport (UT-CODEX-DATE) | F, L |
| 4e | An alias or coincident movement never establishes governance | §6.3 | UT-CODEX-FRESH | Revised in Revision 5: single view or a provider block on that bucket only; a slug only `applies` | F |
| 4f | Account and workspace identifiers like for like | §6.1, §6.3, §9.6, D47 | UT-IDENTITY; the toolkit (one reference per identifier) | `accountId` never against `userId`; two missing never equal | O, F |
| 5a | Attached receipts without an inherited `QM_DISPATCH_ID` | §9.4, §9.5, §11.4, D44 | UT-RECEIPT; B.2 step 7 | Authorized through the lease's admitted dispatch, writer and turn | F |
| 5b | The daemon's hook before the client has the turn id | §9.5, B.3 | UT-DAEMON-ORDER | Stage 2 in either order | F |
| 5c | An interrupt and approval path after stage 5, across a nudge, helper loss, disable and upgrade | §9.3, §10.4, §11.1, D43 | UT-CONTROLLER, E2E-THROUGH-END-C/X; F-X4 (`interrupt-call`), F-C4b | The controller lives until the turn ends and is respawned by any `qm` call; your terminal controls interrupt themselves; approvals are denied and recorded without it; upgrades wait | F, L |
| 5d | Takeover and an unanswered approval after the first resumed tool, and after the receipt | §10.4, §10.5, B.3 Path C | E2E-THROUGH-END-C/X; L-13 on every surface | Fenced and interrupted; approvals denied and recorded, never left waiting | F, L |
| 5e | Terminal evidence for the exact prior turn before replay | §9.5 | UT-REPLAY | A running turn's complete item list never authorizes replay | F |
| 5f | Durable cancellation across wake and lease writes | §9.7 | UT-CANCEL | A cancel intent written first, completed by reconcile | F |
| 5g | The same effect reconciliation before a manual resume | §8.3, §9.9, §10.9 | UT-CKPT | The same context and denials | F |
| 5h | Qualify only modes whose ownership can be enforced | §9.4, §5.3, D48 | UT-LEASE, UT-SCAN | Named configurations; unhooked writers outside them | F, P (K-7) |
| 6a | A configuration directory and sign-in method survive a switch of accounts | §6.4, §9.6, D47 | UT-IDENTITY; F-C2 (`login-stable`, telemetry identifier) | A re-login holds for your confirmation | F, L, P |
| 6b | The permission mode's name survives other restriction changes | §9.6 check 8, C19, D46 | UT-PERMS; F-C5 (`posture`) | Effective restrictions verified, or held for manual continuation | F, L |
| 6c | Billing configuration against an allowance guarantee | §9.6 check 6, K36 | UT-POSTURE | Configuration preserved; overage stated as not preventable | F, P |
| 6d | A Claude wait you armed, with the setting false | §9.8, C10 | UT-NATIVE | Honoured, never gated; revised in Revision 5: ownership changes only on observed events, never at `resets_at` + 600 s (UT-NATIVE-EVENTS) | F |
| 6e | A Codex recovery instruction that clears the goal | §9.8, §10.9 | F-X6b (`goal-cleared`) | `/goal clear`, then `qm resume` | L |
| 7a | A cron created before its id was saved | §10.7 | UT-RETIRE | Found by intent and text | F |
| 7b | A final fire delayed by a busy session | §10.7 | UT-RETIRE | Gate kept by state, not by a margin | F |
| 7c | A launcher disappearing after preflight | §9.5, §10.7, D45 | UT-LAUNCHER | Conditional dispatch text lowers the chance of an effect; `uncertain-delivery` with reconciliation (revised in Revision 5) | F |
| 7d | A model instruction cannot guarantee free retirement | §10.7 | UT-RETIRE | A fallback only; never relied on | F |
| 7e | Disable stops automatic work and exposes residual owners | §10.7 | UT-RETIRE; L-9 | Exit 3 with each residual owner listed | F, L |
| 7f | The minimum gate; prior local settings restored when safe; no routine force | §10.7, §11.2, A.3 | UT-RETIRE; reproduction 8 | No `--force` in any procedure; a failed disable fails cleanup | O, F |
| 7g | Bookkeeping bound to executable, arguments, role and turn | §11.4 | UT-REQ, UT-ROLE | A compound command rejected | F |
| 7h | Prompt, approval and stream retention against the privacy promise | §11.10, D50 | UT-FILTER | Filtered before writing; exceptions and later-start cleanup stated | F |
| 8a | Required assertions per case, surface and capability, in the verdict and the import | A.1, §13.4, §10.2, D49 | The toolkit regression; reproduction 2; UT-IMPORT | A case passes only with its labels | O, F |
| 8b | A cleanup-only run, two missing ids, an incomplete scan, a missing account binding | A.1; `qmcheck.py`, `rpc.py`, `handover.py` | Reproductions 1, 2, 3, 10 | Each now fails or is incomplete | O |
| 8c | Evidence across a CLI upgrade, and an armed wake | §9.2, §9.6 check 1b, A.1 | UT-UPGRADE | Qualifications lapse; the wake holds `cli-upgraded` | F |
| 8d | F-X5 stops before the first resume unless the writer is idle; the verified exit kept | A.2 F-X5; `qmwriter.py` | Reproduction 7; the regression | Busy, unavailable and ambiguous each stop it | O, L |
| 8e | F-X1, F-X1b, F-X1c, F-X3, F-X4 and F-X6: observations, pages, exact turns, goal states, approvals; F-X3 and F-X4 apart; signed-out answers | A.2 | Reproductions 3, 10, 11, 12; the regression | Decisive checks; F-X1 per transport; F-X3's writer model; F-X4 in its own run, with `turn/interrupt` from a new connection and evidence of an approval request; every Codex block in the disposable home; signed-out is incomplete | O, L |
| 8f | F-C2 and F-C3: failed requests, the populated cached fallback, the full interval, missing logs, the production classifier | A.2; `handover.py`, `hooklog.py` | Reproductions 4, 9; the regression | Missing evidence is inconclusive; quoted ticks are yours | O, L |
| 8g | L-4 count apart from records; L-8 unfinished at the second pause; L-13 after stage 5 | A.3; `qmtask.py` | The regression (`--expect-unfinished`) | `dispatch_count` and `dispatches.n`; void runs repeated | O, L |
| 8h | Independent expected tests; fixture-only four children labelled; context per case; a same-length hook change; a failed disable | `qmtask.py`, §14.4, `qmctx.py`, `qmsnap.py`, A.3 | Reproductions 5, 6, 8, 13 | Each now fails where it should | O, L |

**Your review of Revision 1 (21 findings)**, as resolved now

| # | Finding | Revised sections | Test or observation | Expected outcome | Evidence |
|---|---|---|---|---|---|
| 1 | Calculate costs per window | §7.1–7.5, D12 | UT-COST, UT-ADMIT (W6), E2E-A9-C/X | 50 % and 88 % admit; no cost is shared across windows | F |
| 2 | Align readings and reservations in time | §7.2, D12 | UT-SAMPLE, UT-ADMIT (W7) | No double count; ambiguity widens only the upper bound | F |
| 3 | Reassess an early pause when its cause clears | §7.6, §9.2 | UT-REASSESS, E2E-REASSESS-C/X | Recheck within 30 s (helper) or 15 min (tick) | F |
| 4 | Evidence of progress or a legitimate stop | §7.7, D24, D36–D38 | UT-PROGRESS, UT-DELIVERABLE, UT-NUDGE, E2E-STOP, E2E-PREMATURE-C/X, E2E-HARD; L-2, L-12, L-3 | Completion bound to the deliverables recorded before work; your stop only by explicit intent; failing endings nudged up to three times per stall, renewed only by new results; the pause costs no model turn | F, L |
| 5 | Reliable child admission and draining | §7.8, D13 | UT-CHILD, UT-BGPROC, E2E-A3-C/X; F-C6, F-X7 | Reserved until correlated evidence, never bound by elimination; background processes held; closable at suspension on Codex | F, L, P |
| 6 | Clear every blocker affirmatively | §9.1, §6.2, §6.5 | UT-BLOCKER, UT-MAPPING, UT-STALE, E2E-A4-C/X; B.2 | Only the same meter or a qualified mapping clears; `null`, absent, cached, throttled, another meter and a failed refresh never do | F |
| 7 | Prove freshness and scope | §6.1–6.4, D6, D7, D31, D42 | UT-FRESH, UT-QUAL, UT-PROBE, UT-CODEX-FRESH; F-C1, F-C2, F-X1, F-X1b | Only dated, qualified sources clear or prove; Codex windows dated by their own resets (Revision 5) | F, L |
| 8 | Prove delivery of the specific continuation | §9.5, D10, D44 | UT-STAGES, UT-RECEIPT, UT-DAEMON-ORDER, UT-REPLAY, E2E-A5-C/X, E2E-DUP-X; F-C5, F-X4, F-X5 | Delivered only at stage 5; attached receipts through the lease; no replay without terminal evidence | F, L |
| 9 | Prove one writer owns dispatch | §9.4, §5.3, D22, D48 | UT-LEASE, UT-FENCE, UT-SCAN, E2E-RACE-C/X; B.3; F-C4, F-X3 | At most one writer; only enforceable modes qualified; the residual window stated | F, L, P |
| 10 | Operator authority and permissions | §10.2, §9.6, D17, D33, D46, D47 | UT-AUTH, UT-POSTURE, UT-PERMS, UT-IDENTITY, E2E-APPROVAL-C/X; L-7 | Increases only from your terminal; effective restrictions and identity verified like for like | F, L |
| 11 | Retire wakes before removing their gate | §10.7, D26 | UT-RETIRE, UT-LAUNCHER, E2E-A1-C/X; L-9 | The gate stays until each tick is resolved by state; residual owners exposed | F, L |
| 12 | Recover interrupted state transitions | §9.7, D25 | UT-RECOVER, IT-CRASH | No duplicate; cancellation still works | F |
| 13 | Per-project isolation | §11.1–11.2, D27 | UT-ISO, IT-ISO-C/X; L-10 | A disabled while B works; your edits kept | F, L |
| 14 | Constrain the request spool | §11.4, D21 | UT-REQ, UT-ROLE, SA-5; F-X2 | Bound to one simple command, its arguments, role and turn | F, L |
| 15 | Accurate checkpoints | §8, D14 | UT-SNAP, UT-CKPT, E2E-A5-C/X | Staged work, deletions, unfinished tools and later instructions recorded | F |
| 16 | Minimal private evidence | §11.10, A.1, D28, D50 | UT-PRIV, UT-RAW, UT-FILTER; the toolkit regression | No planted secret in a handover; files 0600 at creation; filtered before writing | O, F |
| 17 | Right-size the preview | §12–13, D29, D34 | PKG-5, E2E-SKEL-X, E2E-SKEL-C, E2E-LIVEGATE | 24 modules; fixture-only skeletons | F |
| 18 | Repair F-C2 and F-C3 | A.2 | The toolkit regression; reproductions 4 and 9; your F-C2 and F-C3 | Calibrated on a successful and two kinds of failed request; the full interval around each fire; missing evidence inconclusive; only the test task deleted | O, L |
| 19 | Repair L-X4 and L-C5 | A.3 (L-4, L-5) | Your L-4 and L-5 | Shifted-policy recovery labelled; selection cancellation separate; the dispatch count apart from its records | L |
| 20 | Decisive runbooks | A.1–A.3 | The toolkit regression; the 13 reproductions; the runbook lint | Every failed check exits nonzero; each case's verdict needs its required labels | O |
| 21 | Test without coaching, per surface | A.3, §14.4 | E2E-A9-C/X; L-2, L-3, L-12 per surface | Uncoached tasks with a concrete result, checked by independent expected tests; coverage per surface and configuration | O, F, L |

**Your review of Revision 2 (items 1–8)**, as resolved now; "revised" marks a row Revision 4 changed

| # | Issue | Revised sections | Test or observation | Expected outcome | Evidence |
|---|---|---|---|---|---|
| 1a | Costs in each window's own units | §7.1, §7.3 | UT-COST; W6 | Each window keeps its own points; conversion only through `converted` | F |
| 1b | Indivisibility supplies no minimum | §7.3 | UT-COST; W4 | `bound` gives [0, b]; the agent cannot set lower bounds | F |
| 1c | History, external traffic, rounding and rolling decay | §7.2, §7.3 | UT-SAMPLE, UT-COST | Each widens only the bound it affects; no proof without a decay bound | F |
| 1d | Represent the sampling interval; no double count | §6.1, §7.2 | UT-SAMPLE; W7, W12 | What the readings already show is never counted again: anchored bounds, and inclusion through the admission-only allowances σ and λ (revised in Revision 4) | F |
| 1e | Consumed apart from outstanding reservations | §7.2 | UT-ADMIT; W5, W5b | Reservations narrow admission and never pause | F |
| 1f | A bounded useful step; the productivity test | §7.7 | UT-PROGRESS, E2E-STOP; L-2, L-12 | A status message, a checkpoint alone, a generic question and an unsupported completion are each nudged | F, L |
| 1g | Genuine completion at any utilization | §7.7 | UT-PROGRESS; W10 | Supported completion accepted in every band | F |
| 1h | The worked decisions, their pause evidence and reopening events | §7.5 W1–W5, B.1 | UT-ADMIT, E2E-A9-C/X | W1 shorten; W2 bounded; W3 early pause; W4 bounded; W5 no pause | F |
| 2a | An uncertain launch stays reserved; 30 s is insufficient | §7.8 | UT-CHILD | A 45 s late start stays reserved; release only on correlated failure, quiescence or your `qm child reconcile --not-started` | F |
| 2b | Same-type children out of order, different costs and scopes | §7.8, B.4 | UT-CHILD; F-C6, F-X7 | Candidate sets with the union scope; exact binding by `agentId`; never by elimination (revised) | F, L |
| 2c | A glob cannot constrain a shell command; when parent work may continue | §7.8 | UT-CHILD | A shell-capable unresolved child blocks every parent write | F, P |
| 2d | Four children, a delayed start, a late result, an unresolved child, an overlapping write | §7.8, B.4 | E2E-A3-C/X | Overlap denied; continuation held; resume without rerun | F |
| 3a | Qualification per provider, account, window and surface; `/usage` alone | §6.2, D31 | UT-QUAL; F-C2 | The probe qualified without a status-line window | F, L |
| 3b | Compare only comparable sources | §6.2 | UT-QUAL, UT-MAPPING | Only dated sources meeting every condition are compared; a blocker clears only through its own meter (revised) | F |
| 3c | A response-duration change does not date a sample | §6.1, §6.4 | UT-FRESH | The status line is undated, and never clears or proves | F |
| 3d | Cached, throttled, empty and failed readings; a gateway percentage | §6.4–6.5 | UT-PROBE, UT-CLAUDE-SL; F-C2 | None clears a blocker; spend banded from `used_percentage` | F, L |
| 3e | Codex bucket applicability; daemon and stdio qualified independently | §6.3, D7, D42 | UT-CODEX-RL, UT-CODEX-FRESH; F-X1, F-X1b | Unknown buckets never pause; no co-movement governance; each window dated by its own reset evidence (revised) | F, L |
| 3f | Previously blocking windows preserved until affirmative clearance | §9.1 | UT-BLOCKER | An absent window is never cleared | F |
| 3g | Identity, billing, model, permissions and sandbox verified at dispatch | §9.6, D33 | UT-POSTURE; F-C5, F-X5 | Each property from its own evidence; Claude identity partial | F, L, P |
| 3h | OD-4's non-billable refresh | §6.5, §9.1 | SA-5 | No paid turn to refresh | F |
| 4a | Attached through the existing writer; detached after proven quiescence | §9.3, §9.4 | UT-LEASE, IT-RESUME-C/X; F-C4, F-X3, F-X5 | Detached only after the quiescence proof | F, L |
| 4b | An unhooked writer arriving after a scan | §9.4 | UT-SCAN, E2E-RACE-C/X | Found at the next hook; the residual window stated | F, P |
| 4c | A delayed event clearing a newer lease | §9.4 | UT-FENCE; B.3 | A late `SessionEnd` removes only its own entry | F |
| 4d | Helper loss | §9.3, §9.10 | UT-RECOVER, IT-HELPER | Respawned at the next reconcile; `held(owner-lost)` meanwhile | F, P |
| 4e | A sandbox restart with the same host boot id | §9.4, §10.8 | UT-INSTANCE; L-11 | A new instance detected; held once | F, L |
| 4f | The delivery receipt apart from active-turn ownership | §9.5 | UT-STAGES, E2E-THROUGH-END-C/X | Your controls apply through turn end, even after `delivered` | F |
| 4g | Takeover, disable, deadline and approval after the first resumed tool | §10.4 | E2E-THROUGH-END-C/X; L-13 | Fenced at the next hook, also after the receipt, with a live controller; records kept apart | F, L |
| 4h | Your pending input, or a reliable resubmit path | §10.6, D35 | UT-INPUT; B.3 | Saved as I-n, with a resend path | F |
| 4i | Re-requesting a denied headless action in the original session | §10.5 | UT-APPROVAL-REQ; L-7 | Quiescent first; no automatic retry; the call matched | F, L |
| 4j | Silence does not end a provider retry | §9.1, S5 | UT-BLOCKER | The wake waits for evidence of the turn's end | F |
| 5a | The Codex correlation chain; `turn/started` starts with empty items | §9.5 | UT-STAGES; F-X4 | The returned turn id equals the `turnId` of D's user item | F, L |
| 5b | A missing event on an incomplete stream never authorizes replay | §9.5, §9.7 | E2E-DUP-X; the toolkit regression (`rpc.py` exit 4) | `held(uncertain-delivery)` | O, F |
| 5c | The native notification before, after or without the prompt | §9.8, D32 | UT-NATIVE, E2E-NATIVE-C | Native wait off; otherwise classified by order, fenced late, or ungated and stated | F, P |
| 5d | A quoted child result or tick marker; unrelated crons; parallel hooks | §10.3 | UT-AUTH, UT-HOOK-C | Whole-prompt matches only; your crons never supersede; entries never cross | F |
| 5e | The retry watchdog; an unknown Codex goal state | §9.8 | UT-NATIVE, UT-POSTURE; F-X6b | The watchdog arms nothing; an unreadable goal holds | F, L |
| 5f | What each surface can enforce; exact manual recovery | §5.4, §10.9 | UT-CTRL (`qm resume` per surface), DOC-5 | Every "no" has an exact manual action, printed by `qm resume`, with the same reconciliation; `/goal clear` for a Codex goal | F |
| 6a | A crash after `CronCreate`; restored ticks; launcher failure; the final fire | §10.7, §9.7 | UT-RETIRE, UT-LAUNCHER | Ticks found by intent and exact text; the gate kept by state through a delayed final fire; a conditional dispatch text (revised) | F |
| 6b | Disable stops automatic model work | §10.7 | E2E-A1-C/X, E2E-THROUGH-END-C/X; L-9 | No nudge, no dispatch; running turns fenced | F, L |
| 6c | Retirement scoped to provider, project and session | §10.7 | UT-RETIRE, UT-ISO | Other providers, projects and sessions unaffected | F |
| 6d | The consequence of force removal while a tick can fire | §10.7, U-2 | UT-RETIRE | Printed: each fire that reaches the model costs a turn, and its deletion is not guaranteed; no procedure uses force routinely (revised) | F |
| 6e | Later instructions, staged work, incomplete tools and uncertain effects across resume | §8.1, §8.3, §9.9 | UT-CKPT, E2E-CYCLE | Carried forward through every cycle | F |
| 6f | Bookkeeping bound to its invocation and role | §11.4 | UT-REQ, UT-ROLE | A child's request, another dispatch's, or a compound command is rejected; the Codex limit is stated | F, P |
| 6g | Credentials outside diagnostics, digests and backups | §11.2, §11.8, §11.10 | UT-PRIV, SA-5; `qmsnap.py` in the regression | Change records, no copies; settings compared by metadata, key shape and keyed digests with your local salt, never by values or unkeyed digests, and never for credential-bearing keys (revised) | O, F |
| 6h | Raw evidence protected at creation; cleanup after crashes | §11.10; A.1 | UT-RAW; the toolkit regression | 0600 at creation; swept at reconcile | O, F |
| 7a | The wrong marker printed FAIL and exited 0 | A.3 L-4; `qmmark.py` | Reproduced; rerun on the Revision 4 toolkit | Still exits 1 | O |
| 7b | `rpc.py --linger-turn` exited 0 for failed and interrupted turns | A.1; `rpc.py`; F-X4 | Reproduced; rerun on the Revision 4 toolkit | Still exits 5; F-X4 asserts `completed` | O |
| 7c | L-2 at 0 % generated `1 1 6`, outside drain | A.3; `qmshift.py` | Reproduced; rerun on the Revision 4 toolkit | Still refused at 0 % | O |
| 7d | Failed acceptance assertions exit nonzero | A.1 | The toolkit regression | Every check recorded; the CASE verdict exits 1 | O |
| 7e | F-C2 and F-C3 calibrated on failed requests too; the full interval around each fire; only the test task deleted | A.2; `handover.py` | The toolkit regression; your F-C2 and F-C3 | `api_error` calibration; per-fire windows with a positive control; your other tasks kept | O, L |
| 7f | F-X1b linked before and after, on the actual transport | A.2 F-X1b | Your F-X1b, per transport | One transport, one run, the reset shown | L |
| 7g | F-X3 inspects all result pages | A.2 F-X3; `ids_all`, `pages_complete` | The toolkit regression; reproduction 3 | The thread found on page 3; a scan cut short exits 6 and fails `pages-complete` (revised) | O, L |
| 7h | F-X5 verifies that the first writer exited | A.2 F-X5; `qmproc.py`, `qmwriter.py` | The toolkit regression; reproduction 7; your F-X5 | Nothing resumed unless the writer state is idle; the second resume refused while the first lives (revised) | O, L |
| 7i | RQ-2 accepts a signed-out `account: null` | §3.2, §5.7; `handover.py` | The toolkit regression (a signed-out fake); reproduction 11 | `signed_in: false` is a successful answer; a live case run signed out is incomplete, not failed (revised) | O |
| 7j | Disposable worktrees, or exact prior settings even after failure | A.1; A.3 cleanup; `qmsnap.py` | The toolkit regression; your runs | A disposable `CODEX_HOME` and project clones; settings verified by metadata and shape | O, L |
| 7k | Useful work separately in the reduced and drain bands | A.3 L-12, L-2 | Your L-12 and L-2 | Each band with a concrete result | L |
| 7l | Shifted-policy recovery and natural resets labelled accurately | A.1, A.3 | Your records | Every record labelled | L |
| 7m | A cheap task may finish before an integer meter moves | A.3 L-2, L-3 | Your runs | No case needs the meter to move unless it is natural | L |
| 7n | An uncoached live task with a concrete result | A.3; `qmtask.py` | The toolkit regression; your runs | The task's tests pass, checked by `qmtask.py` | O, L |
| 8a | Skeletons fixture-only until writer protection, controls and retirement are ready | §13.2, §13.3, D34 | E2E-LIVEGATE | Real dispatch refused before Phase 9 | F |
| 8b | Limits on recheck latency, busy sessions, missing ticks, helper loss and maximum wait | §9.10 | — | Each limit stated, with what you see | — |
| 8c | Bridge independence; observation only for bridge-owned work | §18, D30 | UT-BRIDGE | No enforcement in bridge-owned sessions | F |
| 8d | U-1 … U-5 and RQ-1/RQ-2: recommendation, consequence, affected capabilities | §5.7 | — | Each item complete; the decision left to you | — |

### 1.3 Offline results, planned tests, your live evidence, and manual-only configurations

**1. Offline results, executed in this revision** (§3.3). Only the toolkit, its published procedure blocks and the plan's structure are established:
- the plan's structural checks and runbook lint: 0 problems;
- the 17 toolkit files extracted from this plan by its own A.1 block, each byte-identical to the tested file;
- **75 runs of `repro_rev8.sh`** on Revision 7's and Revision 8's extracted helpers and published blocks: every setup block made to fail from a project holding your own hook, F-C4's terminal B under each liveness failure, and F-X5 with codex-shaped processes, all with recording `codex`, `claude` and `qm` launchers; F-C4b with a real process named `claude` and a real SIGINT; F-X5b-daemon and F-X5b-exec through `rpc.py` → hand-over → verdict; the whole F-C2 block with a scripted `claude` for freshness, identity and privacy; F-X6a's hooks on raw hook events; F-C3b's hooks; F-X6b-daemon's terminal B in a fresh environment; the Stage L common ending with a fake `qm`. 52 counterexample runs and 23 positive controls, 0 mismatches against the expected Revision 8 result (table in §3.3);
- the earlier suites on Revision 8's helpers: `repro_rev7.sh`, 52 runs, 35 as expected; 9 more (1i, 1+1, 1+2, 10e, 10f, 10h, 10i, 12a, 12+) ran their blocks where no case had started, so the start guard (b1) ran nothing, and give the Revision 7 result when started; 8 are refused **by design**: 2+X and 2+D lack their transport's own records, 4+t has probe telemetry without the probe streams (the Revision 8 suite's 4+t, with them, is exact), 10b, 10+13, 10g and 10+4 lack the bound dispatch records, and 12-wrapped is now yours. `repro_rev6.sh`, 33 runs, 25 as expected, 1+ stopped by the guard, 7 by design (2f, 2+X, 2+D and 4+ as above; 3+u, 3+b and 10+ since Revision 7). `repro_rev5.sh`, 36 runs, 34 as expected, with R8+ refused since Revision 6 and R1+, which has no scans before the dispatch, now INCONCLUSIVE. `repro_rev4.sh`, started, gives Revision 7's results in all 13 cases; the three Revision 2 regressions are identical;
- the toolkit regression: 198 checks, 0 failures; history only.

No runtime behaviour is established: there is no runtime yet.

**2. Planned runtime fixtures, not executed** (§14.3), revised in place so each gives one answer: UT-ROLES-6 (the baseline before the first change, a fail→pass transition), UT-CODEX-DATE-6 and UT-BLOCKER (a flag-raised incident manual, that incident only), UT-ATTRIB, UT-FLOOR and UT-SAMPLE (no attribution; inclusion only under a delay observed on this account), UT-CONTROLLER (the attached activity check), UT-NATIVE-EVENTS (the documented reasons of `quota_auto_resume_disabled`), UT-PROCS (§7.8 case 5: R5p's helper and a late worker, both recovery paths), UT-NONCE (a non-empty session at issuance and use; your words around a quote), UT-REPLAY-5, UT-WRITER-BIND, UT-BIND, UT-EXPORT and UT-RELEASE. Each has its event trace or worked case (§7.7's worked case, W7, W12, W25, §7.8 case 5, the §9.8 events, §10.4's activity check) and its expected outcome. The four-child acceptance stays fixture-only.

**3. Live evidence needed from you, pending.** §13.5 gives the minimum path, one configuration per provider (NC-C-print: 15 live runs; NC-X-exec: 18), and the increments per surface. Those counts include each Stage L setup run; they are a minimum for one configuration per provider, not coverage (§13.5).

| Run | Settles |
|---|---|
| F-C1 | Status-line windows, decimals, decay; with F-C2, the mapping of status-line windows to probe kinds |
| F-C2 | K-3 for Claude: no model work in any probe on any calibrated channel; calibration on every probe variant; classes from usable rows; freshness through `cached-fallback` (complete streams) or `usage-fetch` (the quota endpoint's own exchanges); the capability labels `debug-log` and `login-stable`; the identity evidence at every observation |
| F-C3, F-C3b | K-4 for Claude interactive: free over the full interval with full coverage, exact ticks, writes attributed per event |
| F-C4 | Exact resume behind liveness: a bound session, the recorded instance gone and a well-formed listing without S, all before the resume |
| F-C4b | A SIGINT delivered to the verified process interrupts turn 1 (no `Stop`) and turn 2 completes in the same session: NC-C-attached's interrupt path |
| F-C5 | Correlation, approvals denied by our hook, effective restrictions, a changed restriction, and `system/init` before the gate |
| F-C5b, F-X5b-exec, F-X5b-daemon (optional) | What a gate-blocked dispatch leaves, per transport, with the records each transport requires: the re-dispatch exception |
| F-C6 | Child correlation, starts and stops; a denied launch's release |
| F-X1, F-X1b | Codex reads per transport; a reset shown without a turn, per transport (the one case that needs a natural reset); the flag observation, informational |
| F-X2 | The Codex hooks' environment |
| F-X3, F-X4 | The daemon as the one owner, bound to its instance; correlation, interrupts, an approval asked and denied in its own turn |
| F-X5 | Exec resume behind a writer check repeated at admission, roles read by position; the approval and posture of the resumed turn |
| F-X6a, F-X6b-exec or F-X6b-daemon | The whole nudge continuation, ours by its unused nonce in one non-empty session; the specific goal states, per configuration (each terminal B initializes itself in order) |
| F-X7 | Exact child correlation, starts and stops |
| L-1 … L-13 | Per configuration, shifted-policy and natural told apart; L-8's dispatches bound to distinct checkpoints and turns; L-13 one run per control and timing, an interrupt told from a fence |

**4. Manual-only configurations, and what stays partial.** §5.3 lists the configurations where R5p keeps the checkpoint, the policy and the proactive pause but recovers only by your manual action. Partial even when every run passes:
- **K-7, writer exclusivity.** An unhooked writer that opens the session during a long response is seen only at the next hook.
- **NC-C-attached without F-C4b.** No running response can be interrupted; L-13's deadline run on CIa records `partial`. **With F-C4b,** the controller signals only a turn shown active at that moment (a hook or a rising status line within 15 s); otherwise it fences at the next hook and records `fence-next-hook`, never an interrupt.
- **Claude identity** bound by shared identifiers only (directory and sign-in method, or an organization): `binding: partial`, carried into every qualification, unless one user-specific identifier is readable and the same at every observation of its path: the telemetry user id in every probe, or the email in every auth status, the closing one included (K21, K32). One unreadable or missing record leaves it partial.
- **K-3 unqualified** (neither `cached-fallback` nor `usage-fetch` qualifies on your account and CLI version): only NC-C-attached and NC-C-print recover manually there; the policy, the pause, checkpoints and Codex are unaffected (§6.4).
- **Admission estimates.** External use and a single response's cost are estimates; an error makes admission less cautious by what the reserve absorbs (K38). **Inclusion** needs a posting delay observed on this account: until one is (F-X1c, or the account's own evidence), every running or recently finished child keeps its whole reservation, so child launches are refused more often; parent work that fits still runs.
- **Recovery the interface cannot date:** a Codex window recovering within its own instance, or whose reset passed with no fresh read within 300 s (until its next rollover); **a Codex incident raised through a flag** (`rate_limit_reached`, `ordinaryUsageAllowed: false`, a spend control, credits or workspace state): manual for that incident only, while the account's other wakes, its threshold blockers and later unflagged incidents continue by their own rules; a provider exhaustion until every window of its bucket has rolled; each with a precise manual check.
- **A native wait you cancelled silently** leaves the wake deferred until you run `qm resume` (no hook reports the cancellation). A `quota_auto_resume_disabled` notification returns ownership only when it follows our own gate's block; any other stays with you or the native wait (§9.8).
- **Claude's local settings** are shared by a repository and its worktrees: D32 applies repository-wide (K39, U-3).
- **K-10 on Codex.** No per-child fencing (X10); Codex requests that change the task wait until every child has ended (K27).
- **K-11 on Claude.** The automatic native wait stays partial where user, `--settings` or managed values set `autoContinueAtUsageLimit` (K26).
- **No supervisor.** A lost helper stalls a wake until the next reconcile; raw private output stays, 0600, with no time limit, until a process of ours next runs (§11.10).
- **One model response** cannot be split by hooks (K31). **Billing:** your configuration is preserved, which does not prevent overage (K36). **Residual stopping risk:** three ignored nudges with no new result end as `stopped_without_progress` (K29).
- **Codex buckets** of unknown or merely applicable status never pause, so their exhaustion is met as a confirmed block (K24).
- **By design, not a defect.** A live early pause needs an `exact` basis and a decay bound, so in practice work continues to a suspend reading (K23).

**5. The five outcomes you asked about**, as of Revision 8:

| Outcome | Revision 8 verdict | Proven now (offline) | Needs implementation (planned fixtures) | Needs your live check (pending) |
|---|---|---|---|---|
| **A read-only review ends normally** | **Designed, not run.** The read-only case has a valid ending; no Revision 8 change touches it | The rule only (§7.7: a `review` part, the prohibited role, `--kind answer`, each part with its own evidence) | UT-ROLES, UT-ROLES-6, E2E-PREMATURE-C/X | Optional review prompt in a Stage L run |
| **A useful 0.5-point test runs at 89 %** | **Admitted by the worked arithmetic; runtime pending.** W1's 82 % smaller step and W2's 89 % half-point test stand unchanged (nothing is in flight there); with a child running, a parent step that fits beside its whole reservation still runs (W12, W24, W25) | W1 and W2's arithmetic (rule 5, `admit-bounded`); the Stop rule applies under `recheck-bounded` too. Not executed | UT-ADMIT, E2E-A9-C/X | L-2 under shifted thresholds; an exact 89 % reading stays fixture-only |
| **A weekly blocker survives an unrelated five-hour reset** | **Yes, by design, now including flag-raised incidents:** they stay manual, that incident only, instead of clearing from flag reads | The rules (§6.3, §9.1): only a window's own newer instance, fresh within 300 s of its reset, dates it; W22's three blocker kinds; a flag never dates or clears. F-X1b's observation now reaches the hand-over (reproduction 10o). Not executed | UT-CODEX-DATE, UT-CODEX-DATE-6, UT-BLOCKER | Natural only, opportunistic |
| **A duplicate wake delivers at most once** | **Unproven at runtime; the reproduced holes are closed offline.** The replay qualifier now refuses a command started on the gated turn and incomplete transport records, and the release record refuses one turn counted twice | Reproductions 2p–2r (FAIL or INCONCLUSIVE where Revision 7 passed), 1j–1k (no resume beside a possible writer), 10j (L-8 INCOMPLETE). Leases and fencing themselves are not executed | UT-LEASE, UT-FENCE, UT-REPLAY-5, E2E-DUP-X, E2E-RACE-C/X | L-4 (`dispatch_count==1`), L-8 (`==2`, distinct turns), both checked by the verdict |
| **A cancelled native wait stays cancelled** | **Yes, by design and on paper;** an uncorrelated `quota_auto_resume_disabled` no longer returns ownership, and an attached interrupt needs the turn shown active | The rules and traces (§9.7 durable cancel; §9.8 the silent cancellation, the CLI's exit and `resets_at` + 600 s leave `held(native-unknown)` with zero dispatches; the `disabled` reasons; §10.4's activity check). F-C4b's delivery and turn order executed with a real signal (reproduction 8) | UT-CANCEL, UT-NATIVE, UT-NATIVE-EVENTS, UT-CONTROLLER | L-5; optionally pick "Wait here", press Esc, exit, and check nothing restarts until `qm resume` |

**6. Which of your probes are ready to run.** Phase F needs only the toolkit, your CLIs and the disposable homes; Stage L needs the runtime, which does not exist yet. Every Phase F case now starts or does nothing (b1), so the probes below are ready as published; a probe's result counts for an automatic-recovery decision only once its own checks pass in your run.

| Probes | Ready? | Executed offline in this revision | Only your run settles |
|---|---|---|---|
| Every case's setup | **Ready** | All 23 setup blocks failing from a project with your own hook: nothing written or launched outside the case, the previous run untouched (b1) | — |
| F-C4 | **Ready** | Terminal B with a recording launcher: no resume without a bound session, a proven exit and a well-formed listing without S; one resume when all hold (b2) | The real exact resume and `claude agents --json` listings |
| F-C4b | **Ready** | The signal step with a real process named `claude` and a real SIGINT; delivery, turn order and the reverse trace (8a, 8b, 8+) | Whether one SIGINT interrupts a real turn without ending the session |
| F-X5, F-X5b-exec | **Ready** | Both blocks with a recording launcher and codex-shaped processes: roles by position, an uncertain role a possible writer; the replay decision with exec's required records (1j–1+i, 2q, 2r, 2+x) | Exec resume and its hooks; the approval mode; what else runs in your setup |
| F-X5b-daemon, F-C5b | **Ready** (optional) | The daemon's replay decision through `rpc.py` with notification identity (2p, 2+d); the Claude replay decisions of Revision 7 | What a gate-blocked dispatch really leaves on the daemon and in `-p` |
| F-C2 | **Ready**, with one caveat | The whole block with a scripted `claude`: the probe-wide model veto, usable rows, complete streams, the quota endpoint, identity at every observation, privacy (3g–3+u, 4h–4+t, 11e) | Whether Claude Code's debug log names the quota endpoint at all; if not, `usage-fetch` stays unqualified and K-3 rests on `cached-fallback` |
| F-X6a | **Ready** | The probe hooks on raw events: one non-empty session, your words around a quote (12e–12+y) | Whether Codex delivers the `Stop` reason verbatim as the continuation, and any wrapping it adds |
| F-C3b | **Ready** | Writes attributed per event (10m, 10+m) | K-4 on your interactive CLI |
| F-X6b-exec, F-X6b-daemon | **Ready** | Each terminal B initializing itself in order in a fresh environment (10n; F-X6b-exec in Revision 7) | `codex --no-daemon` (an Assumption), and the goal states |
| F-X1b | **Ready** | The flag observation recorded before the export (10o) | A natural reset; the observation is informational |
| F-C1, F-C3, F-C5, F-C6, F-X1, F-X1c, F-X2, F-X3, F-X4, F-X7 | **Ready** | Their guarded setup (b1), the regression and the earlier reproductions | All their live behaviour |
| Stage L: L-setup, L-1 … L-13 | **Not ready** | The guarded start and common ending, the release record (distinct turns, L-13's dispatch, interrupt versus fence), the verdict and the context check, with a fake `qm` (10j–10+13) | Needs the runtime (Phases 1–12) and its planned `qm` fields; then your runs |

---

## 2. Starting point

### 2.1 Project state on 2026-12-01

- **Branch.** `feature/dynamic-workload` at `a3ddbe4` (Revision 7 of this plan), clean. Your host repository's branch also pointed at `a3ddbe4` before this revision, so there were no later edits of yours to carry over, and `CONSTRICTION.md` and `specs/R5p.md` are unchanged since then (§3.3).
- **Earlier requirements.** R1 is implemented in `orbital_core.bridges`. R1a–R4 have revision-2 plans and no code here.
- **Environment** (`.tmp/r5p/setup-20261130/environment.md`): `.venv` with Python 3.14.10, ruff 0.17.6, mypy 2.4.1, pytest 9.2.0; uv Python 3.11.18 and 3.12.16; Codex CLI 0.172.0, logged out; Claude Code 2.1.332.
- **Sandbox facts.** `~/.claude/skills` is a read-only mount. `~/.claude/settings.json` carries the sbx telemetry hooks and status line, which must be preserved. There is no cron, systemd or inotify; `setsid`, `flock` and `timeout` exist.

### 2.2 What R5p uses from earlier work

| Item | Used for |
|---|---|
| R1a OD-4 (2026-11-29): refresh quota after a reset only from a documented non-billable source; otherwise show the last reading as stale; never start a paid turn to refresh | The "operator's existing decision" that R5p-09 cites (§6.2, §6.5, §9.1). The decision register stays unread (O-4 deferred). |
| R1a §3.3, the definition of a live run | Counting under P1 (§3.2) |
| R2 §8.1, install identity | Precedent for D2 |
| R3 §8.1, usage rules (quota apart from context; a missing value is stale, never zero) | The reading model (§6.1) |
| R1 code on this branch: the executor runs `claude … -p --output-format json --session-id <task id>` in a new process session with `ORBITAL_BRIDGE_*` removed from its environment (`orbital_core/bridges/executor/`) | Detecting a bridge-owned writer (D30, §18). R5p imports nothing from `orbital_core.bridges`. |

### 2.3 Provider facts

Evidence gathered on 2026-11-30 and checked again on 2026-12-01 for this revision, from the documentation in `.tmp/r5p/plan-20261130/docs/`, the Codex help texts in `.tmp/r5p/plan-20261130/reference/` and the schema in `.tmp/r5p/setup-20261130/reference/`. "Doc" means the behaviour is documented. The last column names what your runs still have to show for your sign-ins.

**Claude Code 2.1.332**

| # | Documented behaviour | Source | Still to show |
|---|---|---|---|
| C1 | **Status line.**<br>• Input includes `session_id`, `prompt_id`, `transcript_path`, `cost.total_api_duration_ms` and `rate_limits` with `five_hour` and `seven_day` (`used_percentage` 0–100, shown with decimals such as 23.5; `resets_at` epoch s).<br>• Behind a Claude apps gateway, `spend_limit` carries `used_percentage`, which can exceed 100, and `resets_at`; these come with every response. `used_usd`, `limit_usd` and `period` can be absent, and can be about five minutes older.<br>• `rate_limits` appears only for Pro, Max and Ultra subscribers, or behind a gateway with a spend limit, and only after the first API response. Each window may be independently absent, and a window is dropped once its `resets_at` passes. The five-hour window is described as **rolling**.<br>• The status line reruns on a new assistant message, `/compact`, a permission-mode change, a vim toggle, a command change, `refreshInterval`, a rate-limit `resets_at` or a prompt-cache expiry, debounced at 300 ms. It consumes no tokens.<br>• No documented field says when the provider sampled the `rate_limits` values. | `statusline.md` | Presence of each window for your sign-in, its decimals, and decay: F-C1 |
| C2 | **`/usage` (interactive).** When a fetch fails it shows bars loaded within 60 min with "Showing last-known usage" and their age, or "rate limited until …" when it cannot refetch. It reads "the usage endpoint". | `costs.md` | Print-mode marking: F-C2 |
| C3 | **`/usage` structured report** (`usage_report`, experimental).<br>• `rate_limits.limits[]` rows: `kind` (`session`, `weekly_all`, `weekly_scoped` …), `group`, `percent`, `resets_at` (ISO or null), `scope.model` or `scope.surface`, `severity`, `is_active`. Also `extra_usage` (usage credits).<br>• `rate_limits` is `null` when there are no rows.<br>• It is attached only for a claude.ai credential with a known plan or the `user:profile` scope, and not under usage-based billing.<br>• It carries no fetch time and no cache flag. | `agent-sdk_typescript.md` | That `claude -p "/usage"` makes no model request; values for your sign-in: F-C2 |
| C4 | **`claude auth status`** prints JSON with `configDirectory`, `authMethod` (`none`, `claude.ai`, `oauth_token`, `api_key`, `api_key_helper`, `third_party`) and, from v2.1.318, `loginExpiresAt`, "a stored login's latest expected end date", and exits 0 when signed in, 1 when not. Email and organization are not documented, so these fields survive a switch between accounts in one directory. | `cli-reference.md` | Whether `loginExpiresAt` stays unchanged without a new sign-in: F-C2 (`login-stable`) |
| C5 | **Hooks.**<br>• 34 events, including `PreCompact` (can block), `PostCompact`, `PermissionRequest`, `PermissionDenied` (auto-mode classifier only), `PostToolUseFailure`, `SubagentStart` (cannot block) and `SubagentStop`.<br>• Common input: `session_id`, `prompt_id` ("the user prompt currently being processed"), `transcript_path`, `permission_mode`, and `agent_id` inside a subagent. Tool events carry `tool_use_id`; `PostToolUse` carries `tool_response` (Bash: `stdout`, `stderr`, `interrupted`).<br>• `Stop` receives `stop_hook_active`, `last_assistant_message`, `background_tasks` and `session_crons` (each cron: `id`, `schedule`, `recurring`, `prompt`). Its `decision: block` continues the conversation without a new prompt. It does not fire on a user interrupt.<br>• API errors fire `StopFailure`, with `error` (`rate_limit`, `authentication_failed`, `billing_error`, …) and an optional free-form `error_details`; which limit was hit is not a documented field. Claude Code also has a server-side throttle, "Server is temporarily limiting requests (not your usage limit)" (`errors.md`), whose `error` type is not documented.<br>• `Notification` types include `permission_prompt`, `idle_prompt`, `auth_success` ("authentication completes"), `auth_storage_failure` (fires in its place when the new credentials cannot be saved) and `quota_auto_resume_fired`, `_stale`, `_disabled`. | `hooks.md`; `errors.md` | Firing in your sessions: L-1 |
| C6 | **`UserPromptSubmit`** has no matcher: every entry runs on every prompt. It also fires for scheduled-task fires, background-subagent reports and cross-session messages, and **no input field tells these apart**. A blocked prompt never reaches the model; its reason is shown to you, not added to context; the prompt can still appear in the transcript and history. Exit 2 blocks. A hook cannot replace the prompt. | `hooks.md` | — |
| C7 | **Hook failures.**<br>• Other non-zero exits, invalid JSON, start failures and timeouts are non-blocking: the action goes ahead. The exception is `onFailure: "block"` (v2.1.295 and later).<br>• Defaults: 600 s per command hook, 30 s on `UserPromptSubmit`. `SessionEnd` hooks share a 1.5 s budget; per-hook timeouts in settings files raise it up to 60 s, plugin hooks do not (`CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS`).<br>• Hooks run in parallel. Async hooks cannot block. `continue: false` stops Claude.<br>• `Stop` has an 8-consecutive-continuation cap that resets on each tool call. | `hooks.md`; `env-vars.md` | — |
| C8 | **Hooks in `-p`** run. `--settings '{"disableAllHooks":true}'` disables user, project, local and plugin hooks and the custom status line, but not managed hooks. `--bare` also skips hooks. | `hooks.md`; `settings-reference.md`; help | — |
| C9 | **Environment.** `CLAUDE_CODE_SESSION_ID` is set in Bash-tool and hook subprocesses. Hooks get `CLAUDE_PROJECT_DIR`; plugin hooks also get `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PLUGIN_DATA`, which the Bash tool does not see. `CLAUDECODE=1` is set. | `env-vars.md`; `plugins-reference.md` | — |
| C10 | **Native usage-limit wait.**<br>• Interactive sessions with a claude.ai subscription only (v2.1.234+); not `-p`, background sessions or API keys. It does not start for a reset more than 24 h away. Three automatic continuations at most.<br>• At the reset, "Claude Code prompts Claude to pick the task up where it stopped"; the prompt's text is not documented. `quota_auto_resume_fired` fires when it continues; its order relative to that prompt is not documented.<br>• Cancelled by Esc, Ctrl+C or `/rate-limit-options`, which fire no hook. It ends on a prompt of yours, on exit (not restarted on resume), on a change of hands, and **when a `UserPromptSubmit` hook blocks the continuation prompt** (`quota_auto_resume_disabled`).<br>• The continued task asks for permissions as usual.<br>• **`autoContinueAtUsageLimit`** is read from user settings, `--settings` and managed settings only. "When none of those sets the key, a project or local settings file that sets it turns the feature off rather than being ignored."<br>• **A wait you pick yourself.** "Whenever automatic continue is off, Claude Code opens the usage-limit options menu once per reset window when you hit a limit at your own terminal"; its row **Wait here, then continue automatically** starts the wait. Turning the setting off "ends only a wait Claude Code started on its own. A wait you picked from `/rate-limit-options` keeps counting down." | `interactive-mode.md`; `settings-reference.md`; `hooks.md` | — |
| C11 | **Retry watchdog.** With `CLAUDE_CODE_RETRY_WATCHDOG=1`, Claude Code keeps retrying 429 and 529 errors. With `…_USAGE_LIMIT_RECHECK_MS` set, a request waits for a claude.ai session or weekly limit to lift and goes out once it has. `…_MAX_USAGE_LIMIT_WAIT_MS` caps that wait. | `env-vars.md`; `errors.md` | — |
| C12 | **Scheduled tasks** (`CronCreate`, `CronList`, `CronDelete`).<br>• A 5-field cron, a prompt, recurring or one-shot. Session-scoped, **restored on `--resume` and `--continue` unless expired**; a `durable` option persists a task to `.claude/scheduled_tasks.json` instead. One-shots past due are not restored; "Exit and stop tasks" drops them.<br>• **Recurring tasks expire 30 days after creation, firing one final time before they delete themselves** (7 days before v2.1.330). A recurring task runs late by up to half its interval, at most 30 min; evenly spaced tasks run the same number of minutes late each time.<br>• Fires only while the session runs and is idle, after the current turn, with no catch-up. At most 50 per session; 8-character ids. `CLAUDE_CODE_DISABLE_CRON=1` stops them.<br>• No documented way to list or delete tasks from outside the session. Fires go through `UserPromptSubmit` (C6). | `scheduled-tasks.md`; `agent-sdk_typescript.md`; `hooks.md` | That a blocked fire makes no model request: F-C3 |
| C13 | **Sessions.**<br>• `--resume <id>` keeps the id unless `--fork-session`. "If you resume the same session in two terminals or two `claude -p` runs at the same time, both write to one transcript … messages from one of them can be missing." Agent view and `claude attach` refuse a second writer.<br>• `claude agents --json` lists every live session (`sessionId`, `pid`, `state`, `cwd`, `kind` …).<br>• `-p` starts in Manual mode (v2.1.302+). A call that needs approval is denied unless a `PermissionRequest` hook or `--permission-prompt-tool` approves it. Denials appear as `permission_denied` messages and in `permission_denials`.<br>• `--bg` moves a session into a worktree. | `sessions.md`; `headless.md`; `agent-view.md`; help | Behaviour of your sessions: F-C4 |
| C14 | **Stream-json.** `system/init` comes first, with `session_id`, `apiKeySource`, `cwd`, `tools`, `mcp_servers`, `model` and `permissionMode`. `system/api_retry` carries an error category and `session_id`. `result` carries `session_id`, `total_cost_usd`, `usage` and `permission_denials`. The SDK reference adds `rate_limit_event`. | `headless.md`; `agent-sdk_typescript.md` | — |
| C15 | **Plugins.** Local marketplaces; `--scope local` writes `.claude/settings.local.json`; `bin/` is on the Bash tool's PATH; there is no status-line component; the marketplace is recorded in user settings; `CLAUDE_PLUGIN_DATA` is deleted on the last uninstall unless `--keep-data`. A plugin's copy of a hook runs separately from a settings copy. | `plugins-reference.md`; `discover-plugins.md`; `hooks.md` | Loading in your project: L-1 |
| C16 | **Diagnostics.** `--debug[=filter]` and `--debug-file <path>`, default `~/.claude/debug/<session>.txt`. OpenTelemetry log events include `claude_code.api_request` and `claude_code.api_error`, with `prompt.id`, `request_id` and `client_request_id`; the last is present on failures that never produced a server id, such as timeouts. The exporter can be `console`. Every event carries the standard attributes, among them `organization.id` and `user.account_uuid` "when authenticated" (the latter unless `OTEL_METRICS_INCLUDE_ACCOUNT_UUID` is false). Whether debug logs name API endpoints is not documented. | `cli-reference.md`; `monitoring-usage.md` | Usable, calibrated on successful and both kinds of failed requests, as a no-model-request signal; whether the probe's own events carry `user.account_uuid`: F-C2 |
| C17 | The per-session inbox socket's wire format is undocumented | `cross-session-messaging.md` | Not used (D16) |
| C18 | **Children.**<br>• `PostToolUse` of the `Agent` tool carries `agentId` and `status`: at launch for a background child (`"async_launched"`, with `description`, `prompt`, `outputFile`), at completion for a foreground child (`"completed"`, with `content`).<br>• `SubagentStart` carries `agent_id` and `agent_type` only, with no `tool_use_id`. It also fires when a subagent is resumed, and each time an in-process agent-team teammate handles a message.<br>• `SendMessage` resumes a finished subagent "without a new `Agent` invocation". A background subagent can leave a background command running past the end of its turn.<br>• A permission denial fires `PreToolUse` but not `PostToolUseFailure`. `PostToolBatch` fires once after every call in a batch has resolved, listing each call's `tool_use_id` and `tool_response`.<br>• In interactive sessions, subagents start in the background unless fork mode is turned off (on by default); in `-p`, Claude can wait for them.<br>• `Stop` and `SubagentStop` list `background_tasks` (`id`, `type` such as `subagent` or `shell`, `status`, `description`, `agent_type`). | `hooks.md`; `sub-agents.md` | Order, correlation, a denied launch in `PostToolBatch`, and report framing in your CLI: F-C6 |
| C19 | **Flags that change effective permissions** without changing the mode's name: `--tools` (restricts the built-in tools), `--allowedTools`, `--disallowedTools`, `--add-dir` (grants file access), `--settings` (a file or JSON whose values override, lists merging), `--permission-mode`, `--permission-prompt-tool`, `--permission-prompts`, `--mcp-config`, `--strict-mcp-config`, and the modes `--bare`, `--restricted` and `--safe-mode`, which also change which hooks and tools load. | `cli-reference.md` | — |
| C20 | **Where local settings load from.** "`.claude/settings.local.json` loads from the git repository root instead, even when you start Claude Code in a subdirectory"; "In a worktree, it uses the file at the main checkout's root." Exceptions: outside a repository, a repository rooted at your home, Windows, or a root not owned by you. Claude Code itself appends "don't ask again" rules to the same file. Hooks and other `.claude/settings.json` keys load from the working directory's `.claude/`. | `settings.md`; `permissions.md` | — |
| C21 | **Settings `env`.** "A value here overwrites the same variable exported in your shell", the highest-precedence settings file winning; "To cancel a shell export, set the variable to `""`"; the values reach every subprocess Claude Code starts. | `settings-reference.md` | — |

**Codex CLI 0.172.0**

| # | Documented behaviour | Source | Still to show |
|---|---|---|---|
| X1 | **`account/rateLimits/read`.**<br>• Response: `accountId` "when supplied by the backend"; `ordinaryUsageAllowed` (boolean or null: "Null means unavailable; clients must not infer recovery from percentages or reset times"); `rateLimits`, the backward-compatible single-bucket view; `rateLimitsByLimitId`, keyed by "metered `limit_id` (for example `codex`)"; `rateLimitResetCredits`; `rateLimitUpsell`.<br>• Each bucket: `limitId`, `limitName`, `primary` and `secondary` windows (`usedPercent` **int32**, `windowDurationMins`, `resetsAt` epoch s), `credits`, `planType`, `rateLimitReachedType`, `individualLimit`, `normalModelSlug`, `spendControlReached`.<br>• Which model or surface a bucket governs is not documented beyond these fields; the examples show `codex` and `codex_other`. | Schema `GetAccountRateLimitsResponse`; `app-server.md` | Values for your sign-in (F-X1); **whether a read on each transport returns fresh values without a model turn** (F-X1b); which buckets move with your turns (F-X1c) |
| X2 | `account/rateLimits/updated` is sparse: merge it; nullable metadata does not clear an earlier value | Schema | — |
| X3 | **Never used:** `account/rateLimitResetCredit/consume`, `account/sendAddCreditsNudgeEmail`, the `supportsLunaReserve` flag, and anything offered by `rateLimitUpsell` | Schema; `app-server.md` | SA-5 |
| X4 | **Errors.** `codexErrorInfo` includes `usageLimitExceeded`, `rateLimitExceeded`, `unauthorized`, `httpConnectionFailed`, `responseStream*`, `serverOverloaded`, spend-limit values and `sandboxError`. The `error` notification carries `willRetry` (true means the turn stays active). `turn/completed` ends `completed`, `interrupted` or `failed` with an error. | Schema `ErrorNotification`; `app-server.md` | — |
| X5 | **Threads and turns.**<br>• `thread/read` status: `notLoaded`, `idle`, `systemError`, or `active` with `waitingOnApproval` or `waitingOnUserInput`. `thread/status/changed` reports changes. `thread/loaded/list`.<br>• `thread/turns/list` (default `desc`) and `thread/items/list` (default `asc`, `turnId`, `deferOutput`) page with `nextCursor`; each items entry wraps the item with its `turnId`. `thread/resume` takes `excludeTurns`.<br>• `turn/start` takes `clientUserMessageId`, undescribed, with no documented deduplication, and its response returns the turn. `turn/started` carries `{threadId, turn}`, whose `items` are "thread items currently included in this turn payload", so they can be empty. `item/started` and `item/completed` carry `item`, `turnId`, `threadId` and `startedAtMs`; user-message items carry `clientId`. `turn/interrupt` takes `{threadId, turnId}`.<br>• An inactive thread with no subscribers unloads after 60 s by default. | Schema; `app-server.md`; `config-reference.md` | That `clientId` echoes the id on the returned turn, and what a repeat does: F-X4 |
| X6 | **Approvals** arrive as server-to-client requests (`item/commandExecution/requestApproval`, `item/fileChange/requestApproval`, `item/permissions/requestApproval`, …), answered `accept`, `acceptForSession`, `decline` or `cancel`. Routing when several clients are attached, and any timeout, are undocumented. | Schema `ServerRequest`; `app-server.md` | Routing: F-X4 |
| X7 | **`account/read`** returns `account` (`apiKey`, `chatgpt` with `email`, `planType` and `workspaceName`, `amazonBedrock`, `gcp`, **or `null`**), `userId` and the required `requiresOpenaiAuth`. Signed out, it succeeds with `account: null`. | Schema `GetAccountResponse` | Values for your sign-in: F-X1 |
| X8 | **Goals.** `thread/goal/set`, `get` and `clear`, with notifications; statuses `active`, `paused`, `blocked`, `usageLimited`, `budgetLimited`, `complete`; `origin` `user` or `automatic`. In the TUI, `/goal pause`, `/goal resume` and `/goal clear` "pause, resume, or remove it". `features.goals` ("persisted goals and automatic continuation") is on by default. How a usage-limited goal resumes, and whether its turns fire hooks, are undocumented. | Schema; `app-server.md`; `config-reference.md`; `cli_slash-commands.md` | F-X6 |
| X9 | **CLI.**<br>• `codex exec` defaults to a **read-only** sandbox.<br>• `exec resume <ID> [PROMPT\|-]` reads the prompt from stdin with `-`, with `--json` and `-o`; sandbox flags go before `resume`; exit codes are undocumented. `--last` selects by recency.<br>• `codex queue` reports success even when `--resume` fails.<br>• `codex app-server daemon` has `start`, `stop`, `restart`, `update` ("may interrupt running work") and `version`. The proxy takes `--sock`. The TUI's `--no-daemon` runs "without the shared background server, even if it is already running".<br>• `--dangerously-bypass-hook-trust` exists. | Help texts; `noninteractive.md`; `cli_reference.md` | Whether your TUI runs on the daemon: F-X3 |
| X10 | **Hooks.**<br>• 14 events: `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PermissionRequest`, `PostToolUse`, `PreCompact`, `PostCompact`, `PreModelRequest`, `PostModelRequest`, `SubagentStart`, `SubagentStop`, `Stop`, `Interrupt`, `SessionEnd`.<br>• Common input: `session_id`, `transcript_path`, `cwd`, `model`, `permission_mode`. `turn_id` on prompt, tool, subagent, Stop, Interrupt and compaction events. `PostToolUse` carries `tool_response`, the model-facing output; truncation is undocumented. Tool hooks carry **no `agent_id`**. `PreToolUse` may return `updatedInput`.<br>• `SubagentStart` carries `agent_id` and `agent_type`; `SubagentStop` adds `agent_transcript_path` and `last_assistant_message`. `PreModelRequest` and `PostModelRequest` carry `agent_id` and `agent_type` "when available".<br>• `PostModelRequest`: `status` (`completed`, `failed`, `cancelled`), `error` and `token_usage`, diagnostic only; no `willRetry`. Subagent hooks use the parent's session id. There is no `PostToolUseFailure`, and `Stop` has no `background_tasks`.<br>• `SessionEnd`'s reason is always `other`. Under the daemon it fires once no client has had the conversation open for 30 min. | `hooks.md` | What `tool_response` holds for shell commands (F-X2) and for `spawn_agent` (F-X7) |
| X11 | **Hook control and failures.**<br>• `UserPromptSubmit` blocks with `decision: block` or exit 2. `PreToolUse` denies; `continue: false` is unsupported there.<br>• `Stop` with `decision: block` creates a continuation prompt that "acts as a new user prompt"; `continue: false` takes precedence. No documented cap.<br>• Mostly fail-open: errors, timeouts and malformed output let the action proceed. Default timeout 600 s; `SessionEnd` and `Interrupt` default to 1 s, at most 3 s. Async hooks cannot block; at most 8 per session. | `hooks.md` | — |
| X12 | **Hook trust** is by hash. New or changed hooks are skipped until trusted (`/hooks`). `hooks/list` reports `trustStatus` (`managed`, `untrusted`, `trusted`, `modified`). The hook process's environment and sandboxing are undocumented. | `hooks.md`; schema | F-X2 |
| X13 | **Sandbox.** `workspace-write` permits writes to the workspace, `$TMPDIR` and `/tmp` by default (`exclude_tmpdir_env_var`, `exclude_slash_tmp`, `writable_roots`), with network off by default. Some environments keep `.git`, `.agents` and `.codex` read-only. | `config-advanced.md`; `config-reference.md` | — |
| X14 | **Skills** load from `.agents/skills` up to the repository root, `~/.agents/skills`, `/etc/codex/skills` and bundled skills. `[[skills.config]]` takes `path` or `name` plus `enabled`; the last matching entry wins. `agents/openai.yaml` has `policy.allow_implicit_invocation` (default true). | `skills.md` | — |
| X15 | **Multi-agent** tools are `spawn_agent`, `send_input`, `resume_agent`, `wait_agent` and `close_agent`. `agents.max_concurrent_threads_per_session` limits concurrency. `spawn_agent` matches `Agent` in tool hooks. | `config-reference.md`; `multi-agent.md`; `hooks.md` | — |
| X16 | There is no local scheduler. A TUI line starting with `!` runs a local shell command under the current approval and sandbox settings; whether it skips a model turn is undocumented. `/status` lists no rate limits. Memories are off by default (`features.memories`). | `automations.md`; `cli_reference.md`; `memories.md` | — |

---

## 3. Compliance and permissions

### 3.1 How the plan complies with `CONSTRICTION.md`

| Rule | How |
|---|---|
| Layout | Python only, in a new component `orbital_core/quota/` beside `bridges/`, with two provider subpackages. Skill templates are package data. There is no wrapper directory, and no repository-root `.claude/` or `.agents/`, so neither skill loads into this repository's own sessions. Test installs go only into fixture homes under `.tmp/r5p/`. |
| Git | I use `git add` and `git commit`, plus read-only `status`, `log`, `diff`, `show`, `rev-parse` and `ls-remote` for branch-level checks. I never run `config`, `push`, `branch`, `checkout` or `switch`, or another operation to the same effect, and I never inspect another branch. `reset` only with your permission. In your projects the runtime runs only read-only Git commands and never commits, stashes, resets or checks out. |
| Commits | Each functional implementation is committed separately (§13.1). Within it, files it creates go in an `initial:` commit, files it modifies in a `change:` commit, and files it deletes in a `remove:` commit. Documentation is committed apart from code, with the same split. You asked me to commit finished work without asking, and to make each requested revision a new commit. This revision is one `change:` commit on top of `2e9f8f1`. |
| Structure | One responsibility per module; shared helpers in the component's `utils.py`, or a subpackage's own `utils.py` once two modules in it share a helper. Hook producers (the CLIs) and consumers (our handlers) follow the documented schemas, and contract tests check both sides. |
| Tests | The temporary harness lives under `.tmp/r5p/harness/`, and is never committed or deleted. A permanent harness is built only on request, as separate work. Verification is reported per component: Python only. R5p has no Swift and no host–monitor path. |
| Temporary files | Only under `.tmp/r5p/`, never removed. The runtime store, logs and change records in your sandboxes are program state with their own retention (§11.10), not temporary files of mine. |
| Conflicts | If a step would need a prohibited operation, I stop and report. |

### 3.2 Verification permissions and requests

| # | Subject | Status | Content |
|---|---|---|---|
| P1 | Live Claude runs | Standing rule. **For R5p: no grant, and none requested** (O-2) | I start no `claude` process that can send a prompt. `--version` and `--help` are not runs (R1a §3.3). All live Claude verification is yours. |
| P2 | Codex CLI | **Granted** 2026-11-28, offline only; extended to R5p (O-3) | Installed files, `--help`, `app-server generate-json-schema`, always with an isolated `CODEX_HOME` under `.tmp/r5p/` and `unshare -rn` |
| P3 | Live Codex verification | Standing rule. **Yours** (O-2) | Every F-X, L and E run on Codex |
| P4 | Host-level operations | Standing rule. Yours | `sbx` and `docker`, stopping a sandbox, installing into your sandboxes |
| P5 | Your OpenAI account | Standing rule | Never used in the Claude sandbox, by me or by any procedure here. Codex runs happen only in your Codex sandbox, in a disposable `CODEX_HOME` you sign in to yourself (A.1). |
| — | Credentials | Standing rule | Never read, printed, hashed or copied, by me, by the runtime, by `qm doctor`, by the toolkit or by any procedure. The runtime never opens `~/.claude/.credentials.json`, `$CODEX_HOME/auth.json` or a session `.key` file, and never copies a configuration file (§11.2). Identity is compared through digests of non-secret fields only (§6.1). |
| — | Paid turns to refresh quota | OD-4 | Never: not by me, not by the runtime, not by any procedure. A few short ordinary turns in Appendix A exist to calibrate evidence or to run a test task; none of them refreshes quota. |
| RQ-1 | `claude plugin validate <rendered bundle>` | **Request: pending.** My recommendation and its consequence are in §5.7. | A local manifest check in Phases 2 and 9. It sends no prompt, but executes the Claude CLI here, so I ask. |
| RQ-2 | Logged-out Codex app-server probe | **Request: pending** (extends P2). §5.7. | `env -i PATH=… HOME=<scratch> CODEX_HOME=<scratch> unshare -rn codex app-server --listen stdio://`, then `initialize`, `skills/list`, `hooks/list` for fixture installs, `config/read`, `--print-startup-config`, `account/read` and `account/rateLimits/read`. **A signed-out `account/read` succeeds with `account: null` and `requiresOpenaiAuth: true` (X7), and that is the expected result**, not an error. `account/rateLimits/read` may answer an error or null values. No login, no account, no network route; scratch homes under `.tmp/r5p/`. |

### 3.3 My conduct

**For this revision:**
- I read `CONSTRICTION.md`, your review and Revision 7 first, with read-only Git commands (`status`, `log`) and a read-only `ls-remote` of your host repository's branch: `a3ddbe4`, the same as the local branch, so there was no later work to preserve. The accepted decisions are kept (O-1 to O-3, OD-4, O-4 deferred, item 13's rules); U-1 to U-5 and RQ-1/RQ-2 stay open.
- **Toolkit** (17 files, `.tmp/r5p/plan-rev8-20261201/scripts/`, extracted byte-identical by the plan's A.1 block): `qmf.sh` clears its variables and the current-case marker before trying, sets them only on success, and defines `qmf_ok`; `qmid.py --current` gives other terminals the current run and reads several fields from one record; `qmproc.py` waits on and signals only a recorded process instance (`signal`, `sigint.json`); `qmwriter.py` reads roles by position, an uncertain role a possible writer; `rpc.py` keeps the turn and item identity of notifications; `handover.py` types external fields at ingestion and confines prose to the exporter's own decisions, requires each transport's replay records under a work veto over every source, applies one model-work veto over `p1`–`p6`, requires the quota endpoint, usable rows and complete streams, binds identity only with agreement at every observation, decides F-C4b from the delivered signal and the turn order, attributes F-C3b's writes per event and records F-X1b's flag observation; `qmcheck.py` adds `liveness` to F-C4 and binds the release record (dispatches to the task's session, distinct checkpoints and turns, productive work; L-13 to its dispatch, interrupt and fence apart); `hooklog.py` records the hook CLI's start time and applies the session-bound ownership rule, your words around a quote included. Published blocks changed: every case block runs only behind a successful start (`if … then … fi`, `qmf_ok`), and every terminal B finds its run through the current-case marker; F-C4's terminal B (liveness before the resume); F-C4b (the signal through `qmproc.py signal`, the label from `interrupt.decision`); F-X1b (`flags-coherent` before the export); the F-X3, F-X4, F-X5b-daemon, F-X6b-exec and F-X6b-daemon terminals initialized in order; a closing auth status in every Claude case; the Stage L start and ending guarded.
- **Before and after** (`repro/repro_rev8.sh`, output in `repro/repro_rev8-*.out`). BEFORE runs Revision 7's extracted helpers and the blocks of the committed `a3ddbe4`; AFTER runs this revision's. The failed-start, liveness and F-X5 cases run the exact published blocks with recording `codex`, `claude` and `qm` launchers that log every launch with its directory; F-C4b sends a real SIGINT to a stand-in process named `claude`; replay, freshness, identity, privacy, ownership and Stage L go through the published parsers, the hand-over and the verdict. **75 runs, 0 mismatches** with the expected Revision 8 result: 52 counterexample runs and 23 positive controls ("+").

  | # | Case | Revision 7 | Revision 8 |
  |---|---|---|---|
  | b1 | The 23 setup blocks, each started from a project holding your own `.codex/hooks.json` while its run directory exists | launches outside the case **2–15**; writes to your directory **1–2** in 9 blocks; the previous run **modified** | 0; 0; untouched (all 23) |
  | b1+X, b1+C | Controls: F-X6a and F-C4 started normally | 3 launches, all inside the case | the same |
  | b2-nosession … b2-listed | F-C4's terminal B: no session id; no hook pid; A alive; the listing failed, malformed, or still listing S | resume launches **1** ×6 | 0 ×6 |
  | b2+ | Control: every liveness fact present | 1 | 1 |
  | 8a, 8b | F-C4b: no deliverable signal; the reverse trace with a delivered SIGINT | **PASS**, **PASS** | INCONCLUSIVE, FAIL |
  | 8+ | Control: SIGINT to the verified process, turn 1 without a `Stop`, turn 2 complete | PASS | PASS |
  | 1j, 1k | F-X5: `codex exec resume thr-target -p proxy app-server` in the project; an option the parser cannot place | resume launches **2**, **2** | 0, 0 |
  | 1+p, 1+s, 1+i | Controls: a genuine `codex app-server proxy`; a spawned stdio app-server; nothing running | 2, 0, 2 | 2, 0, 2 |
  | 2p | Daemon: a `commandExecution` notified on the gated turn, the scans behind | **PASS** | FAIL |
  | 2q, 2r | Exec: a stream cut short; the item scan before the dispatch missing | **PASS**, **PASS** | INCONCLUSIVE ×2 |
  | 2+d, 2+x | Controls per transport | PASS, PASS | PASS, PASS |
  | 3g | F-C2: a model request in `p5`'s calibrated debug log | `no-model-request` **PASS**, verdict **PASS** | FAIL, FAIL |
  | 3h, 3i, 3j | Two analytics URLs containing "usage"; empty-object rows; a corrupt `p1` line | K-3 **qualified** ×3 | not qualified ×3 (`usage-fetch` INCONCLUSIVE; `classes` FAIL; `cached-fallback` INCONCLUSIVE) |
  | 3+c, 3+u | Controls: a valid cached fallback; the quota endpoint's own exchanges | K-3 qualified ×2 | the same |
  | 4h | An email in the opening auth status, a corrupt closing one | **exact** | partial |
  | 4+h, 4+t | Controls: the same email in both; no email, one telemetry user id in every probe | exact, exact | exact, exact |
  | 11e | A sentence under `note` in a malformed percentage object | **1** occurrence | 0 |
  | 11+p | Control: a home path in the same place | 0 | 0 |
  | 12e | F-X6a: the continuation with no session id at any hook | **PASS** | FAIL |
  | 12f, 12g | "Stop. You said: <the full nudge>"; our text inside an unrecognized wrapping | **ambiguous** ×2 | yours, a stop request; yours |
  | 12+w, 12+o, 12+r, 12+y | Controls: the whole continuation; a valid unused nonce; the nonce reused; your words after `[qm-nudge` | PASS; ours; ambiguous; yours | the same |
  | 10j, 10k, 10l | Stage L: one turn counted twice; L-13 without a dispatch; a next-hook fence on an interrupt-claiming configuration | **CASE PASS** ×3 | INCOMPLETE ×3 |
  | 10+8, 10+13 | Controls: distinct dispatches; the timer interrupt bound to its dispatch | PASS ×2 | PASS ×2 |
  | 10m | F-C3b: a turn of yours also writes the tick's file | **PASS** | FAIL |
  | 10+m | Control: only the tick writes it | PASS | PASS |
  | 10n | F-X6b-daemon's fresh terminal B: the goal read's `CODEX_HOME` | **`/codex-home`** | `~/qm-feasibility/codex-home` |
  | 10o | F-X1b: `flags-coherent` in the exported hand-over | **absent** | PASS |
  | 5a | Completion, a real repository: overwritten unstaged and untracked starting bytes | not recoverable, yet the rule rebuilds a baseline from them | not recoverable; the rebuild refused, "pre-existing: unverified" |
  | 13+a, 13+b | Item 13 kept | unresolved, no retry; one retry | the same |

- **Earlier reproductions on Revision 8's helpers:** `repro_rev7.sh` (52 runs) gives 35 expected results on Revision 8's extracted helpers and plan. Nine others (1i, 1+1, 1+2, 10e, 10f, 10h, 10i, 12a, 12+) ran their blocks in a shell where no case had started, so Revision 8 ran nothing ("STOP no case was started in this terminal"): the start guard of b1. `repro_rev7-started.sh`, the same suite with a successful `. qmf.sh` emulated (`QMF_STARTED`, `qmf_ok`, `$QMF_DIR/work`, the current-case marker) and codex-shaped stand-ins, gives the Revision 7 result for all nine: 44 of 52. The remaining eight are refused by design: 2+X and 2+D lack their transport's own records (item 2); 4+t has probe telemetry without the probe streams, so no probe is evidenced (with them, the Revision 8 suite's 4+t is exact); 10b, 10+13, 10g and 10+4 lack the bound dispatch records (item 10); 12-wrapped is your words now (item 12). `repro_rev6.sh` (33 runs) gives 25, with 1+ stopped by the guard and passing when started, and seven by design (2f, 2+X, 2+D and 4+ as above, each still refusing replay or exactness; 3+u, 3+b and 10+ since Revision 7). `repro_rev5.sh` (36 runs) gives 34, with R8+ refused by design since Revision 6 and R1+, which has no scans from before the dispatch, now INCONCLUSIVE where Revision 7 passed it (item 2). `repro_rev4.sh` (13 cases), started the same way, gives Revision 7's results, process ids aside; its case 12 takes F-X6b's final check by its new position, since Revision 8 publishes F-X6b-daemon's terminal B as its own block. The three Revision 2 regressions are identical.
- **The regression** `test/run_all.sh`: 198 checks, 0 failures. It is history; the new cases are covered by the runs above.
- **Runtime rules** (items 5–9, and the runtime side of 12) cannot run before implementation. Each has its design rule, a worked case or event trace (§7.7's worked case; W7, W12, W25; §7.8 case 5; §9.8's events; §10.4's activity check) and a planned fixture with its expected outcome (§14.3); superseded expectations were replaced in place.
- **The plan's checks** pass (`check/check_plan.py`, 0 problems, including the runbook lint).
- No live provider call, no real `codex` or `claude` binary, no account or settings change. SIGINT went only to stand-in processes this suite had started, each verified by its recorded start time. Item 5's repository is local, under `.tmp/`, with identities passed by environment variables and no `git config`. Every temporary file is under `.tmp/r5p/plan-rev8-20261201/`; none was removed, and no command contained `rm`. One `pkill -f` pattern I used to stop my own stalled suite also matched the shell running it and ended that shell (exit 144); it touched only this session's processes.

**Found and fixed before delivery:**
1. **A toolkit gap the suite found (12f).** Your stop request around a quote classified as yours but was not applied: the stop test compared only the whole text. It now tests each sentence of your own words, the quote set aside; a phrase inside a longer sentence still does not count (§7.7, §10.3).
2. My first case 1j passed the prompt as one quoted argument, which Revision 7 already refused, so it did not reproduce your counterexample. It now uses your form, a profile and a prompt that match the old words as separate arguments (`-p proxy app-server`), and Revision 7 resumes twice.
3. My first F-C4 stand-in held the harness's output pipe, so each liveness case waited for it and the "still running" case could not be shown; my F-X5 stand-ins were recorded by the wrong pid, outlived their cases and made a later control read as busy. Both fixed; only corrected runs are reported.
4. My Stage L fixture digested the wrong home directory, so both revisions failed the context check; fixed.
5. The regression's fixtures predated Revision 8's stricter inputs (rows without `resets_at`, an inline-code stand-in that the positional parser rightly no longer counts as `codex`, an exec control without its required records). I brought them up to what a real run provides, without relaxing any check.
6. The plan's lint caught F-X1b's new capability label missing from A.1's table; added.
7. **A flaw in my Revision 8 replay veto, found by the earlier suites.** Revision 5's positive control R1+, which has no scans from before the dispatch, came back FAIL ("work appears"): with no scan before, every older turn's assistant reply looked new. Work on other turns now counts only when the scans before the dispatch show which turns are new; without them the result is INCONCLUSIVE, missing records. Both refuse replay and keep the checkpoint; the label was wrong. When neither transport's own record is present, the message now names both instead of listing exec's (§9.5).
8. Those suites' guarded cases ran their blocks without a start, so Revision 8 correctly ran nothing; to show the blocks still behave when started, I reran them through copies that emulate a successful `. qmf.sh` and use codex-shaped stand-ins (above).

**Earlier revisions** (unchanged; Revisions 4 to 7 record their own conduct in commits `e885e32`, `2a8a886`, `067bda7` and `a3ddbe4`): in Revision 3 I wrote two temporary files into the session scratchpad, and ran a stray `rm -rf /dev/null` that failed harmlessly; in Revision 1 I deleted three temporary documentation copies and re-downloaded them at once. The temporary files of Revisions 4 to 7 are under `.tmp/r5p/plan-rev4-20261201/` to `.tmp/r5p/plan-rev7-20261201/`, untouched by this revision.

---

## 4. Requirements traceability

### 4.1 Requirements

| Req | Short form | Design element | Verified by |
|---|---|---|---|
| R5p-01 | Install, enable, disable and remove for each CLI. Activate on ordinary prompts and continuations. Make the loaded revision and effective settings inspectable. Preserve hooks, status lines, instructions and telemetry. Disabling disarms wakes. | §11; D1, D2, D4, D26, D27, D45; retirement (§10.7) | UT-INST, UT-ISO, UT-HOOK-C/X, UT-RETIRE, UT-LAUNCHER, UT-UPGRADE, IT-ACT-C/X, IT-ISO-C/X, E2E-A1-C/X, DOC-5; L-1, L-9, L-10 |
| R5p-02 | Measure at task entry, before expensive work or launches, at bounded checkpoints and after a reset, from the freshest documented source. Record every field. Evaluate every governing window; the most restrictive wins. Exact remaining tokens only with an allowance in matching units. | §6; D6, D7, D31, D41, D42 | UT-READ, UT-FRESH, UT-SAMPLE, UT-QUAL, UT-MAPPING, UT-CODEX-FRESH, UT-CODEX-RL, UT-CLAUDE-SL, UT-PROBE, IT-MEAS-C/X; F-X1, F-X1b, F-C1, F-C2; L-1 |
| R5p-03 | Tell unused windows from unknown ones. Timestamp stale values; refresh only by bounded non-billable means. Allow the first turn. Take bounded steps while readings are incomplete; defer launches. Treat a disappeared window, an elapsed reset or a throttled query as insufficient. Classify failures. After an enforced limit, recover from the last durable checkpoint and mark later work unverified. | §6.5, §8.5, §9.1 | UT-GAP, UT-FAIL, UT-BLOCKER, UT-STALE, E2E-A4-C/X, E2E-A6-C/X |
| R5p-04 | Take useful steps without a reminder at full depth. Apply the bands. Pause early only with a fresh reading and a grounded cost showing that in-flight work plus the smallest step crosses; otherwise shorten. Record it. Count the reserve once. Reassess on new evidence. | §7.1–7.7; D5, D12, D23, D24, D36–D40 | UT-COST, UT-SAMPLE, UT-ADMIT, UT-SPLIT, UT-REASSESS, UT-PROGRESS, UT-OBJECTIVE, UT-DELIVERABLE, UT-NUDGE, E2E-A2-C/X, E2E-A9-C/X, E2E-STOP, E2E-PREMATURE-C/X, E2E-HARD, E2E-REASSESS-C/X; L-2, L-3, L-12 |
| R5p-05 | Attribute children to the parent without double counting. Count only the remaining cost of admitted work. Reassess on completion. Bound collection. Record each child's outcome. Report a pending pause. Reconcile before overlapping work. | §7.2, §7.8; D13 | UT-CHILD, UT-BGPROC, UT-SAMPLE, E2E-A3-C/X; F-C6, F-X7 |
| R5p-06 | Checkpoint incrementally at safe boundaries with the required fields. Save atomically and privately, outside version control. Preserve uncommitted work; never commit to pause. | §8; D14 | UT-SNAP, UT-CKPT, IT-CKPT-CRASH, E2E-A5-C/X |
| R5p-07 | Persist one cancellable wake per checkpoint before yielding. It survives the turn and, where detached recovery is claimed, the CLI. Waiting costs no model turn. Use the reset time; otherwise non-billable rechecks with backoff. Show the next check or the hold. Detect a native wait and honour its cancellation. | §9.1–9.3, §9.8, §9.10; D9, D20, D23, D32 | UT-WAKE, UT-BLOCKER, UT-NATIVE, IT-HELPER, E2E-A4-C/X, E2E-A6-C/X, E2E-NATIVE-C; F-C3; L-3, L-4 |
| R5p-08 | Require fresh evidence for every blocking window. Revalidate task, session, worktree, owner, permissions and deadline. Deliver one continuation through the authorized writer, or resume after quiescence. Restore, reconcile, take the next step. Never select by recency, never replay. Hold when delivery is uncertain. | §9.4–9.7, §9.9; D10, D22, D25, D33, D43, D44, D46–D48 | UT-STAGES, UT-DAEMON-ORDER, UT-RECEIPT, UT-REPLAY, UT-LEASE, UT-FENCE, UT-SCAN, UT-INSTANCE, UT-POSTURE, UT-PERMS, UT-IDENTITY, UT-RECOVER, UT-CANCEL, UT-CONTROLLER, IT-RESUME-C/X, IT-CRASH, E2E-A5-C/X, E2E-A6-C/X, E2E-RACE-C/X, E2E-DUP-X; F-C4, F-C5, F-X3, F-X4, F-X5; L-4, L-8 |
| R5p-09 | Expose the limiting window, load, reason, reading, wake with zone and armed state. Allow pause, cancel, manual resume and takeover. Apply the invalidators; a new prompt wins. Keep permissions, account, billing and sandbox. Grant no new authority. Reconcile once after a sandbox stop. Mark manual-only configurations. | §10, §9.6; D17, D35, D49, D50 | UT-CTRL, UT-AUTH, UT-INPUT, UT-RETIRE, UT-IMPORT, UT-FILTER, E2E-A7-C/X, E2E-HUMAN-C/X, E2E-APPROVAL-C/X, E2E-THROUGH-END-C/X; L-5, L-6, L-7, L-11, L-13 |

### 4.2 Acceptance

| Acceptance | Deterministic fixture evidence, each skill independently | Your live evidence (Appendix A.3) |
|---|---|---|
| A1 Activation | E2E-A1-C, E2E-A1-X, including disable with an armed wake and a bound tick | L-1 and L-9 on each surface |
| A2 Dynamic load | E2E-A2-C/X: 59, 60, 80, 90 %, then a faster burn and more in-flight work at the same percentage, which narrows admission earlier | L-12 (reduced band) and L-2 (drain band), each shifted-policy or natural |
| A3 Four active subagents | **Fixture-only:** E2E-A3-C/X: four children; two same-type ones out of order; a delayed start, and one after the pause; a late result; one unresolved; an unrelated same-type worker; a background process surviving its parent; an attempted overlapping write | Correlation only: F-C6 (three children), F-X7 (two); optional L-2 variant with children. No live four-child acceptance is planned. |
| A4 Multiple windows and missing data | E2E-A4-C/X, plus UT-BLOCKER and UT-QUAL | L-4, natural-reset variant, when a real reset falls inside your session (labelled "natural provider reset") |
| A5 Same-session recovery | E2E-A5-C/X with a newer unrelated session | L-4 per surface |
| A6 Race and interruption | E2E-A6-C/X, E2E-RACE-C/X, E2E-DUP-X, IT-CRASH; a stopped sandbox simulated by a new sandbox instance with the same boot id; native waits simulated | L-11 (optional); E-C1 and E-X1 (optional second-writer experiments) |
| A7 Operator precedence | E2E-A7-C/X, E2E-HUMAN-C/X, E2E-THROUGH-END-C/X | L-5, L-6, L-13 |
| A8 Real environments | — | Every L run records CLI version, sign-in, surface, fields, source qualification, freshness, owner and observed resume behaviour; A.4 reports them per surface |
| A9 Premature pause | E2E-A9-C/X: the worked decisions W1–W5, W10 and W11 of §7.5 | L-2, L-12 and L-3 (ordinary tasks, no coaching, a concrete result) |
| Release criterion | Phase 10: the deterministic cases pass per skill independently | Per provider, in at least one **named configuration** (§5.3) whose clearance, ownership, permission and operator-control requirements your Phase F imports qualified: activation (L-1); a real observation (L-1); useful work in a reduced band (L-12); a proactive pause (L-3); one exact-session continuation (L-4) proven through stage 5; and control after stage 5 (L-13). A shifted-policy run counts if you accept U-4. A manual-only path, a fixture-only result or an unavailable account is partial. |

---

## 5. Architecture and decisions

### 5.1 Operator decisions that apply

| # | Decision | Effect |
|---|---|---|
| O-1 (2026-11-30) | For R5p only, `feature/dynamic-load` reads as `feature/dynamic-workload` | All R5p work happens on this branch |
| O-2 (2026-11-30) | You perform all live verification for both providers, in the respective sandboxes; I deliver elaborated procedures | Appendix A. I make no live run. |
| O-3 (2026-11-30) | P2, offline Codex use, extends to R5p | Help texts and schema used; RQ-2 asks for slightly more |
| OD-4 (R1a, 2026-11-29) | Refresh quota after a reset only from a documented non-billable source; never start a paid turn to refresh | §6.2, §6.5, §9.1, §10.9 |
| Commits (2026-11-30) | I commit finished work without asking; each revision you request is a new commit | This revision is committed on top of `4301eab` |
| Review of Revision 3 (2026-12-01) | Authorization to revise this plan, and to check its appendix offline with synthetic inputs | Implementation, installation, live provider calls and changes to your account or CLI settings stay separate decisions; U-1 … U-5 and RQ-1/RQ-2 stay open |
| O-4 (deferred), O-5 | The decision register's entries; Swift | Not needed by R5p |
| Standing rules | P1–P5 and the credentials rule | §3.2 |

### 5.2 Components and topology

```
Codex sandbox (Codex CLI, ChatGPT sign-in)               Claude sandbox (Claude Code, university sign-in)
 codex TUI ──┬── app-server daemon (when used) ── T        claude interactive  /  claude -p  ── session S
 codex exec ─┘                                             │
  │ our entries in $CODEX_HOME/hooks.json                  │ plugin quota-management@orbital-quota (local scope)
  │   "<abs>/orbital-quota/bin/qm" hook codex <event>      │   "${CLAUDE_PLUGIN_ROOT}/bin/qm" hook claude <event>
  │                                                        │   + statusLine wrapper and autoContinueAtUsageLimit:false
  │                                                        │     in <repo root>/.claude/settings.local.json (D32, C20)
  ▼                                                        ▼
 runtime  ${XDG_DATA_HOME:-~/.local/share}/orbital-quota/runtime/<R>/   read-only, manifest-verified (both sandboxes)
 store    ${XDG_STATE_HOME:-~/.local/state}/orbital-quota/v1/   registry · projects/<key>/ settings · readings · tasks
                     · wakes · sessions/<lease> · inputs · approvals · journal        (0700; files 0600 at creation)
 evidence: account/read, account/rateLimits/read           evidence: isolated `claude -p "/usage"` probe (dated),
   per transport: daemon proxy | spawned stdio,              status-line capture (undated, interactive only),
   each qualified on its own (F-X1, F-X1b)                   StopFailure, stream events of continuations
 owner:    helper `qm wake run` (one-shot, setsid)          owner:    session tick (attached), standby helper → helper (detached)
 delivery: daemon turn/start (attached) | codex exec        delivery: gated tick fire (attached) | claude -p --resume S
           resume T - (detached, after quiescence)                    (detached, after quiescence)
 competing owner: a thread goal (X8), held while unread     competing owners: usage-limit wait (off, D32), retry watchdog (C11)
```

- Each sandbox has its own runtime and store. Nothing crosses sandboxes; nothing talks to the bridge or the host.
- The runtime opens no network connection itself. Provider data comes only through the provider CLIs.
- Hooks execute only the read-only runtime outside the project, after a manifest check (§11.3).
- When the model's `qm` runs inside a tool sandbox that cannot write the store, its request travels on the command's own output, and the next synchronous hook applies it, bound to the invocation and role (§11.4).

### 5.3 Capabilities per surface

A capability is claimed for a surface only when its prerequisites hold. `qm doctor` and `qm status` show the result per project. Anything unproven falls back as stated, and the rest stays usable. **Partial** marks a limit that remains even when every run passes.

| Capability | Codex TUI | Codex exec | Claude interactive | Claude `-p` | If not proven: what remains usable |
|---|---|---|---|---|---|
| K-1 Activation | Our user hooks trusted (X12) and firing: L-1 | Same: L-1 | Plugin hooks (C15): L-1 | Hooks in `-p` (C8): L-1 | Nothing runs half-activated. The surface is inert, and `qm doctor` names the missing piece. |
| K-2 Observation during work | `account/rateLimits/read` per transport (X1): F-X1 | Same | The probe, dated (F-C2); the status line, undated (F-C1) | The probe (F-C2) | The windows are `unknown`: bounded steps continue, launches are deferred, and nothing supports an early pause (§6.5) |
| K-3 Dated non-billable refresh while waiting (needed for every automatic recovery) | A transport that shows a reset without a turn (F-X1b on that transport); clearing only by a fresh read with its own reset evidence, within `fresh_s` of that reset (§6.3) | Same | The probe: `fresh` class, non-billable, account-checked, its cached fallback classified or its usage request tied to its outcome (F-C2) | Same | That provider's wakes are manual-only, attached and detached. Policy, checkpoints, proactive pause and `qm resume` still work. **Partial even when proven:** a spend-window blocker; a Codex `exhausted` incident that needs `ordinaryUsageAllowed: true` while reads give `null`, or whose flag evidence is incomplete, for that incident only; a spend control or credits state; a Codex window recovering within its own instance, or whose reset passed unread for 300 s, until its next rollover; and a status-line blocker of a meter the probe never reports, without a qualified mapping, are manual-only (§9.1). |
| K-4 Attached delivery through the existing writer | Helper → daemon `turn/start` into a TUI on the daemon: F-X3, F-X4 | — (exec ends with its run) | The gated tick (C12): F-C3 | — | The wake waits while the session is open, and continues detached after exit (K-5) |
| K-5 Detached delivery after proven quiescence | `codex exec resume T -`, with our hooks firing in exec: F-X5 | Same | `claude -p --resume S`, exact (C13): F-C4, F-C5 | Same | Detached recovery is manual; attached may still work |
| K-6 Delivery correlation | Returned turn id, user item `clientId` with `turnId`, hooks with `turn_id`, the receipt (X5, X10): F-X4, F-X2 | Environment marker, hooks, the receipt: F-X5 | `prompt_id` and `CLAUDE_CODE_SESSION_ID` (C5, C9): F-C5 | Same | Every dispatch ends `held(uncertain-delivery)`, manual in effect |
| K-7 Writer exclusivity, only where ownership can be enforced (§9.4) | Lease, complete scans of `thread/loaded/list`, `thread/read`: F-X3. **Partial:** the residual window (§9.4). | Lease and scan; the writer state of F-X5. Partial as well. | Lease, scan, `claude agents --json`: F-C4. Partial as well. | Same | Held while any candidate writer lives; not qualified where an unhooked writer belongs to the configuration |
| K-8 Approvals in an automatic continuation, never left waiting | `PermissionRequest` in the daemon's automatic turn: deny and record (F-X4 shows it fires there) | `PermissionRequest` in exec (X10): F-X5 | `PermissionRequest` in the admitted tick turn: deny and record (C5, F-C5) | `PermissionRequest` in `-p` (C5, C13): F-C5 | Headless continuation only for recorded modes that do not prompt; otherwise "continue interactively" |
| K-9 Request channel from a tool sandbox | `tool_response` carries `qm` output (X10): F-X2 | Same; exec is read-only by default (X9) | Bash `tool_response.stdout` (C5) | Same | Codex: bookkeeping only where the store is directly writable. Otherwise completion, yields and the receipt go unrecorded, so Codex dispatches end `held`. |
| K-10 Child correlation and quiescence | Launch output id (F-X7); `close_agent`. **Partial:** no per-child fencing, and no scope denial for running children (X10). | Same | `agentId` in `PostToolUse(Agent)` (C18); per-child fencing by `agent_id`; denied launches through `PostToolBatch`: F-C6 | Same | Candidate binding only. Unresolved children block overlapping work and dispatch. |
| K-11 Control of native continuation | Goal state read (X8): F-X6b-daemon. Unreadable means held. | Goal state read through a spawned app-server once the writer is gone: F-X6b-exec. Unreadable means held. | Native wait off (D32, C10) when no user, flag or managed value sets the key. **Partial** otherwise: late classification only. | No native wait in `-p` (C10) | Codex: held while the goal state is unknown. Claude: the native continuation may run ungated, and status says so. |
| K-12 Dispatch posture verified | Identifiers like for like (`account/read`, `accountId`), billing type, explicit sandbox, approval policy and writable roots, hook `permission_mode`: F-X5 | Same | `configDirectory`, `authMethod` and no re-login (identity **partial** unless user-specific evidence binds it: the telemetry user id in every probe, or the email in every auth status, K21); `apiKeySource`; the effective restrictions in `system/init` (`permissionMode`, `tools`, `cwd`): F-C2, F-C5 | Same | `held(posture:…)`, with the manual action |

**Named configurations (D48).** Full support needs a named configuration in which all four requirement groups are qualified: **clearance** (K-3), **ownership** (K-6, K-7), **permissions** (K-8, K-12) and **operator control** through the end of the automatic turn (K-4 or K-5 with its interrupt path, §10.4). Each one holds only under its preconditions:
- our hooks are active for every CLI process that can open the project's sessions: no `disableAllHooks` in any settings source, no `--bare`, the same `CODEX_HOME`, our Codex entries trusted;
- the CLI version the qualifying runs used;
- the residual window of K-7, stated in status.

| Name | Surface and recovery | Clearance | Ownership | Permissions | Operator control | Qualified by |
|---|---|---|---|---|---|---|
| **NC-X-daemon** | Codex TUI on the daemon. Attached `turn/start` while the daemon holds the thread; `exec resume` once it is unloaded. | Reads on the `daemon` transport with reset evidence | The daemon serializes its clients' turns; hooked `exec` processes register; the correlation chain | The recorded sandbox and approval policy; approvals in automatic turns denied and recorded by our hook inside the daemon | `turn/interrupt` from your terminal controls and from the controller, through turn end; the hooks' fences | F-X1 and F-X1b on `daemon`, F-X2, F-X3, F-X4, F-X5, F-X6a, F-X6b-daemon; F-X7 optional; Stage L on XT |
| **NC-X-exec** | Codex `exec`, or a TUI started with `--no-daemon` after it exits: detached `exec resume` after proven quiescence | Reads on the `stdio` transport with reset evidence | Lease, scans and the writer state; nothing delivered while that TUI is open | Explicit `-s`, approval policy and writable roots; `PermissionRequest` in `exec` | The controller's SIGINT; the hooks' fences | F-X1, F-X1b (stdio), F-X2, F-X5, F-X6a, F-X6b-exec; F-X7 optional. No daemon case is needed. Stage L on XE |
| **NC-C-attached** | Claude interactive: the gated tick in the open session; `-p --resume` after you exit | The probe, `fresh` class (F-C2) | The interactive process serializes its turns; hooked processes register; the tick identified exactly | The same process, so no flags change; its settings re-read at the gate; approvals in automatic turns denied and recorded | The hooks' fences and `continue: false`, and a SIGINT to the verified interactive process where F-C4b showed it interrupts a turn without ending the session. Without F-C4b no running response can be interrupted, so this group is partial, and the configuration is not fully supported. | F-C2, F-C3, F-C3b, F-C4, F-C4b, F-C5, and F-C1 with F-C2 where your status line reports windows; F-C6 optional; Stage L on CI |
| **NC-C-print** | Claude `-p`: `-p --resume` after proven quiescence | F-C2 | Lease, scans, `claude agents --json` | Recorded flags with their values, settings digests, the effective restrictions in `system/init` | The controller's SIGINT; the hooks' fences; `PermissionRequest` denies and records | F-C2, F-C4, F-C5; F-C6 optional (exact child correlation; without it, candidate binding, which needs no qualification); Stage L on CP |

**Manual-only configurations**, where R5p keeps the checkpoint, the policy and the proactive pause, and prints the exact manual action (§10.9):
- any surface whose K-3 is not qualified;
- usage-billed sign-ins (API keys, Bedrock, Vertex);
- a Codex TUI with `--no-daemon` while it is open;
- hooks disabled in any settings source;
- a Codex `exhausted` incident reported through `ordinaryUsageAllowed: false` whose reads, after every governing window's reset, still give `null` (that incident only, §9.1);
- a Codex weekly or five-hour blocker recovering within its own window instance, where only its own rollover can date it (§6.3);
- a spend-window blocker;
- a meter that no dated source reports;
- any configuration after a CLI upgrade, until you requalify it.

A re-dispatch after a gate-blocked dispatch is allowed only on a surface whose F-C5b or F-X5b passed; elsewhere it holds `uncertain-delivery` for you to resolve (§9.5). Independent fixture work never waits for these: implementation proceeds against fixtures whatever Phase F shows (§13.4).

### 5.4 What each surface can enforce

| Control | Codex TUI | Codex exec | Claude interactive | Claude `-p` |
|---|---|---|---|---|
| Block a prompt before the model | `UserPromptSubmit` `decision: block` (X11) | Same | `UserPromptSubmit` exit 2 (C6) | Same |
| Deny a tool | `PreToolUse` deny (X11) | Same | `PreToolUse` deny (C5) | Same |
| Stop after the current tool | Deny every further tool, `Stop` `continue: false`; daemon `turn/interrupt` (X5) | Deny further tools; SIGINT to the process | `continue: false` from `PostToolUse`, or from a denying `PreToolUse` (C7) | Same; SIGINT to the process |
| Interrupt a model response in progress | Daemon `turn/interrupt` | SIGINT | Not from hooks; a SIGINT to the verified interactive process where F-C4b qualified it | SIGINT |
| Fence one child | No: tool hooks carry no `agent_id` (X10); the parent closes it | Same | `PreToolUse` with `agent_id` (C5) | Same |
| Gate our own continuation | Yes, where our gate runs (§9.4–9.5). A gate that fails open (a hook error or timeout, X11) lets D's prompt through, but D's first tool hook fences it, and no second dispatch follows. | Same | Yes; an entry point that cannot start lets D's prompt through, and its first tool hook fences it | Same |
| Gate a native continuation | Goal turns: only if F-X6b shows hooks fire; dispatch prevented while a goal is unknown or active | Same | Native wait off (D32); otherwise only by notification order (§9.8) | No native wait |
| Hold an approval | In an automatic turn, `PermissionRequest` inside the daemon denies and records (F-X4); in yours, the CLI asks you | `PermissionRequest` deny and record (F-X5) | In an automatic turn, `PermissionRequest` deny and record; in yours, the CLI asks you | `PermissionRequest` deny and record (F-C5) |
| Continue a turn that stopped too early | `Stop` `decision: block` (X11) | Same | `Stop` `decision: block` (C5) | Same |
| Exact manual recovery | `codex resume <T>` | `codex exec resume <T> -` | `claude --resume <S>` | `claude -p --resume <S>` |

Where a row says no, §10.9 gives the exact manual recovery for that surface.

### 5.5 Main sequences

**S1 · An ordinary task (both CLIs)**
1. You start the CLI in an enabled project. `SessionStart`:
   - verifies the runtime;
   - registers the writer and the sandbox instance (§9.4);
   - reconciles saved wakes once per sandbox instance (§10.8);
   - injects at most 1,500 characters of activation context.
2. You type an ordinary prompt. `UserPromptSubmit` classifies it (§10.3). It supersedes any waiting wake, opens or continues task T, appends later instructions to the task's log (§8.1), refreshes readings that are older than 300 s, and injects the band only when it changed.
   - **Opening or continuing a task.** Only a prompt of yours opens a task. The first one in a session does, and its text is the objective; the hook records its objective class and the paths and commands it names (§7.7). A later prompt continues the open task, unless that task is complete. `qm task begin` declares deliverables of the open task, never a new objective, so the agent cannot set your task aside. A prompt the agent completes at once, such as "remember this code word", closes its own small task.
3. The agent works in bounded useful steps. Before its first edit it records its deliverables and done-checks (`qm task begin`). Before expensive work or a launch it runs `qm decide` with its step, the expected result, an upper bound if known, and smaller alternatives. The decision is per window (§7.4).
4. The hooks keep the ledger:
   - reservations at launch, and their correlation (§7.8);
   - progress events and workspace fingerprints;
   - token samples and periodic refresh;
   - checkpoints at step ends and before compaction (§8.4).
5. At turn end, `Stop` applies the productivity test (§7.7). The turn ends with completion supported by the recorded deliverables, a specific question, a classified block with no independent work left, a quota pause, a pending approval, a native owner, a hold on an unresolved child, or your action. Otherwise it nudges the agent with the concrete next step, up to three times per stall; only a genuinely new result renews that budget.

**S2 · Proactive pause and detached continuation (Codex)**
1. A dated reading reaches suspension, or the rule proves an early pause. The hook that sees it pauses with no model turn: checkpoint N, wake W armed with its blockers, helper spawned (§7.7). Mid-turn, `PreToolUse` denies further tools with the reason, and `Stop` returns `continue: false`.
2. The helper sleeps in chunks of at most 30 s and wakes early on a poke (§7.6). At `resets_at` + 120 s, or at the next early-pause recheck, it reads `account/read` and `account/rateLimits/read` on a qualified transport, and uses a read only once it carries **reset evidence** (§6.3).
3. Every blocker must clear affirmatively (§9.1). The goal state is read; the posture is verified (§9.6).
4. The helper proves quiescence (§9.4), takes the session lease, and writes `dispatching` with dispatch id D. It then starts `setsid codex exec <recorded sandbox and approval flags> resume T -`:
   - the continuation is on stdin, from a 0600 file, and its text is conditional (§9.5);
   - stdout and stderr go to capped 0600 files;
   - `QM_DISPATCH_ID=D` is set.
   
   The helper stays, as the turn's controller, until the automatic turn ends, so it can interrupt on a takeover, a deadline or an unanswered approval after the receipt as well. The CLI never depends on it (§9.7).
5. The stages follow (§9.5): the gate admits D, a hook of the same `turn_id` shows the model at work, `qm restore --dispatch D` prints the receipt, and the next action of checkpoint N is observed: `delivered`. Turn ownership stays with D's writer until that turn ends, under your control (§10.4).

**S3 · Pause in an open Claude session (attached)**
1. At task T's first checkpoint in an interactive session, the context asks the agent, once and as part of its normal work, to create the task's tick. That is `CronCreate`, every 10 min, never `durable`, with the exact self-retiring tick text (§10.7). `PostToolUse(CronCreate)` binds it to T. While no wake is armed, the tick is inert: the gate blocks it without probing.
2. At suspension, the hook that sees it pauses with no model turn, and makes T's tick the owner of W. A standby helper is spawned; it only watches the session's writers.
   - If T has no tick, because it paused before its first checkpoint or the tick was deleted, W has no attached owner. It is held while the session is open, and continues detached after exit (§9.10).
   - The pause never waits for model work: no hook asks for a `CronCreate` at suspension.
3. Each tick goes through the marker gate, which fails closed for our exact texts only (§10.7):
   - Before `next_check_at`, the tick is blocked without probing. After it, the gate runs the probe.
   - If any blocker stays uncleared, the tick is blocked, with the reason and the next check.
   - If all clear and the posture verifies, the gate admits the tick as dispatch D and injects the restore context.
4. The stages follow as in S2.5. The tick stays for later cycles of the same task. The agent deletes it (`CronDelete`) when T completes or stops; otherwise it is retired (§10.7).
5. If the session exits while W waits, the standby helper proves quiescence and takes ownership through a recorded handoff (§9.3). The `SessionEnd` hook records only its own exit, because its budget is 1.5 s (C7).

**S4 · Detached continuation (Claude, after exit or from `-p`)**
1. The helper owns W. It rechecks through the isolated probe (§6.4), clears blockers and verifies the posture (§9.6), including the permission mode: a headless continuation needs K-8, or a mode that does not prompt.
2. It proves quiescence, takes the lease, writes `dispatching`, and runs `setsid claude -p --resume S --output-format stream-json --verbose <recorded permission flags>` in the recorded directory (§9.6 check 8). `QM_DISPATCH_ID=D` is set, the watchdog variables are removed, and stdout goes to a capped 0600 file. It never passes `--model` or `--fork-session`.
3. The stages are correlated by `prompt_id` and `CLAUDE_CODE_SESSION_ID` (§9.5).

**S5 · The provider enforces a limit before the next observation**
- **Codex.** `PostModelRequest` reports `failed` with a usage-limit error. The hook records a *suspected* block only, because it receives no `willRetry` (X10), and the attempt may still be retried for minutes.
  - The wake is `armed(turn-end-pending)`. It is never armed by silence.
  - The turn's end is shown by `Stop`, by `turn/completed`, by a thread status that is not `active` (`thread/read`, polled by the helper through a reachable app-server), or by the `exec` process's exit.
  - Then the first dated read confirms the block (`rateLimitReachedType` set, or `ordinaryUsageAllowed: false`) or clears the suspicion. Further activity of the same turn clears it at once.
  - Work since checkpoint N is marked unverified (§8.5).
- **Claude, interactive.** `StopFailure` reports `rate_limit`, and an immediate probe decides (§6.4):
  - a governing window at or above its threshold, or an error text naming a usage limit, makes it `exhausted`;
  - every governing window clear makes it transient, so a suspected-block wake continues the task once a fresh probe confirms, at most three times per hour.
  
  With D32, the native wait does not start on its own in enabled projects. So W's owner is T's tick if one is bound, else the standby helper after exit. If you pick a wait yourself from Claude's menu, R5p honours it: the wake is deferred until an observed event, never by elapsed time (§9.8). The native fire supersedes it, its cancellation notification returns ownership, your `qm resume` continues it, and the session's exit makes it `held(native-unknown)`, which only your `qm resume` continues. Without D32, §9.8 applies.
- **Claude with the retry watchdog** (C11). The request itself waits; we arm nothing (§9.8).
- **Claude `-p`.** `StopFailure` arms W with owner `helper`.

**S6 · An early pause and its reassessment**
1. The rule proves that work in flight plus the smallest useful step crosses on some window. The proof needs a dated fresh reading and an admissible lower bound (§7.3–7.4). The hook pauses with blockers of kind `projection`.
2. A child finishing, a reservation released, a new reading, a settings change or `qm wake recheck` pokes W. The owner rechecks within 30 s (helper) or at the next tick (at most 15 min), and otherwise every 10 to 30 min (§7.6).
3. W becomes eligible as soon as the smallest pending authorized step fits, or is uncertain, under the same rule.

**S7 · Your actions and precedence** (§9.4, §10.3, §10.4)
- **Before admission,** any action of yours wins: a prompt, pause, cancel, stop, takeover, a selection change, completion, expiry or disable. Merely opening the bound session revokes the pending claim. D stays an open attempt that our gate blocks, and the wake waits while your writer lives (§9.4 rule 0).
- **After admission,** your action fences the running continuation at its next hook, through that turn's end, whether or not the wake is already `delivered`. A prompt of yours in a second process is blocked and saved, and you resend it after the continuation has exited (U-1, §10.6).

**S8 · Disable and remove** (§10.7)
- (Provider, project) enters `retiring`: every wake is retired, every helper stopped, every automatic turn fenced.
- The gate stays only in the sessions that still have a tick, until that tick is deleted or expired after its final fire.
- Our hooks and plugin are then removed for that project, and shared parts only when no other project uses them (§11.1).

### 5.6 Decisions

"Rev 1", "Rev 2" or "Rev 3" marks a decision carried over unchanged from that revision; "Revised" or "New" marks what Revision 4 changed. All are Choices awaiting your approval unless marked otherwise.

| # | Decision | Recommendation | vs Rev 3 |
|---|---|---|---|
| D1 | Packaging and scope | **Claude:** a plugin from a local marketplace, installed at local scope per project. **Codex:** a user-scope skill in `~/.agents/skills/quota-management/` holding instructions only, plus user hooks in `$CODEX_HOME/hooks.json`, gated per project by the registry. If `~/.agents/skills` is read-only, `--scope repository` writes the instructions into `<project>/.agents/skills/` (listed in `.git/info/exclude`) and still runs hooks from the user runtime. | Rev 2 |
| D2 | Runtime packaging | A pinned runtime under `${XDG_DATA_HOME}/orbital-quota/runtime/<revision>/`, read-only, with `MANIFEST.json`. Hook commands name a stable launcher by its absolute path, rendered at install and byte-identical across upgrades, so Codex hook trust survives upgrades (X12). Revision = package version + 12 hex of SHA-256 over the rendered bundle. `python3 -I`. | Rev 2 |
| D3 | Runtime store | `${XDG_STATE_HOME:-~/.local/state}/orbital-quota/v1/`, 0700, files 0600 at creation, one directory per project keyed by a digest of the worktree's real path (§9.7, §11.10) | Rev 3 |
| D4 | Activation | Hook context at `SessionStart`, on a band change and on continuations; at most 1,500 characters. `CLAUDE.md` and `AGENTS.md` are never edited. | Rev 2 |
| D5 | Enforcement points | §5.4, §7.7 and §11.5–11.6: launch gating, the hook-side pause, the productivity test bound to recorded deliverables, stop requests, the marker gate, the lease and fences, the ledger, failure classes | Revised |
| D6 | Claude evidence | The probe is the dated source; the status line is undated and never clears a blocker or proves a crossing. A blocker clears only through the same meter or a mapping qualified by `resets_at` (§6.2). Classes `fresh`, `cached` (however complete), `throttled`, `empty`, `failed`. Identity like for like, with re-login detection and an optional telemetry identifier. The spend window is banded from its own percentage. | Revised |
| D7 | Codex evidence | `account/read` and `account/rateLimits/read` per transport. A read is dated only by its own reset evidence, never by a delay measured once (F-X1b shows only that a transport can show a reset). A bucket governs only by an exact slug, the single-bucket view or a provider block, never by co-movement or an alias; unknown buckets never pause. | Revised |
| D8 | Recovery levels | `manual`, `attached` and `detached`, each qualified per surface (§5.3). `recovery = auto` takes the highest qualified level; you can lower it. | Rev 2 |
| D9 | Owners | Codex: the helper, which stays as the automatic turn's controller until that turn ends. Claude interactive: the session tick plus a standby helper. Claude after exit or in `-p`: the helper, as controller. | Revised |
| D10 | Delivery semantics | At most once, through five stages (§9.5). The receipt is separate from turn ownership. Codex correlation chains the returned turn id, the user item's `clientId` and `turnId`, hooks, the receipt and the next action; daemon stage 2 holds in either order. A new dispatch follows only a spawn error, or a gate block with no-turn evidence that includes terminal evidence for the exact prior turn; an incomplete stream or a still-running turn never authorizes one. | Revised |
| D11 | Defaults | §11.9, including `evidence.sample_age_s` and `evidence.lag_s` 300 s, `stop.check_renewals` 2, the step-class bounds and `claude.identity` | Revised |
| D12 | Admission | Consumed and outstanding quota kept apart, each item counted once with what remains of it; the latest reading's upper bound is the floor, and earlier readings only lower an overlapping item's remaining share; inclusion by the admission-only allowances of D40; precision, decay, external use and history widen only the bounds they affect; lower bounds only from fixtures and your settings; uncertainty never pauses; rule 5 only for steps safe from the provider limit, rule 5b otherwise (§7.2–7.4) | Revised |
| D13 | Children | Reservation at launch; exact correlation through the launch result (C18, F-X7), candidates otherwise, **never binding by elimination**; ambiguous children never change or complete the parent's task; no release on time alone; background processes recorded and held; possible write sets, with confinement on Claude only; parking with evidence; Codex children closable at suspension (§7.8) | Revised |
| D14 | Checkpoint content | Snapshot v3 (§8.2), effects, the instruction log, deliverables and done-checks, open questions, background processes, carry-forward of unresolved items (§8.1, §8.3); diff copies off | Revised |
| D15 | A Codex goal on the bound thread | A competing continuation owner. R5p never mutates it, and never dispatches while it is active, paused, blocked, usage- or budget-limited, or unread. Its recovery instruction is `/goal clear` (not a pause), then `qm resume`. It gates goal turns only if F-X6b shows they fire our hooks. | Revised |
| D16 | Claude inbox | Not used (C17) | Rev 1 |
| D17 | Operator controls | Authority classes (§10.2). Increases, and settings that create lower bounds, only from your terminal. Reductions from anywhere, but the agent's own pause counts as yours only in a turn where the hook recognized your stop request. Ambiguous sources can only reduce. | Revised |
| D18 | Time display | ISO 8601 with offset, plus the zone name (`display_tz`, else `TZ`, else system, else UTC) | Rev 1 |
| D19 | Live verification | Operator decision O-2 | Rev 1 |
| D20 | Claude attached owner | One recurring tick per task, every 10 min, never `durable`, with a self-retiring text. The agent creates it once, at the task's first checkpoint; there is no creation during a pause. It is inert until a wake exists, kept for repeated cycles, deleted at task end, and retired as in §10.7. Trade-off: while it exists and the session sits idle, each fire shows a short "blocked" line (K14). | Rev 3 |
| D21 | Requests from a tool sandbox | The request travels on `qm`'s own output, applied by the synchronous `PostToolUse` within its own tool call, bound to one simple command whose first word is the launcher, to its argument vector, to the role the hook derives and to the turn (§11.4). The spool exists only if F-X2 proves it shared. | Revised |
| D22 | One writer per session | A lease with writer instances (pid, start time, sandbox instance), fencing tokens, a claim, a fence and an epoch. A writer opening the session revokes a pending claim. Cancellation wins up to the admission compare-and-set. Unhooked writers are found by scans before and during a continuation; only modes whose ownership can be enforced are qualified, and the residual window is stated (§9.4). | Revised |
| D23 | Early-pause reassessment | Pokes plus a 10 min periodic recheck; the smallest pending step; latency bounds (§7.6) | Rev 2 |
| D24 | Productivity and legitimate stops | A bounded useful step with an observable result and a practical checkpoint; completion bound to the obligation record (kind, parts and a role per named item) recorded before work and revised only by your later prompts; a block only when no independent work remains; your stop only from your terminal, a typed control line or a recognized stop request; up to three nudges per stall, renewed only by new results; the hook-side pause (§7.7) | Revised |
| D25 | Locks and recovery | Lock order; write-ahead intents, including a cancel intent written first; reconcile on every entry point; no replay (§9.7) | Revised |
| D26 | Retirement | Scoped to provider, project and session; the minimum gate kept until each tick is resolved by state (no time margin); ticks found by intent and exact text as well as by id; residual owners exposed; no routine force removal (§10.7) | Revised |
| D27 | Per-project isolation | A registry per (provider, project) with shared components counted; change records instead of file copies; your prior values restored when safe; your later edits preserved (§11.1–11.2) | Revised |
| D28 | Private data | Protected at creation; a credential filter before every write of ours, with the CLI's raw stream as the stated exception; allowlisted handover; retention; cleanup on later process starts, stated (§11.10, A.1) | Revised |
| D29 | Right-sized delivery | About 24 modules; fixture-only walking skeletons first; commits per functional implementation and category (§12–13) | Rev 3 |
| D30 | Bridge-owned writers | Detected from process ancestry; the `--session-id` launch shape only corroborates. **Observation only:** measure and report; no nudge, no denial, no pause, no wake, and no dispatch into that session or worktree while it lives (§18). | Rev 3 |
| D31 | Source qualification | Every use of a reading needs the qualification of its source, per provider, account, window, surface, transport and CLI version (§6.2); a CLI upgrade invalidates them and holds armed wakes | Revised |
| D32 | Native usage-limit continuation | Off in enabled projects, through the local `autoContinueAtUsageLimit: false` (C10), reverted on disable. A wait you pick yourself from Claude's menu is honoured. Pending your answer to U-3. | Revised |
| D33 | Dispatch posture | Identity like for like, billing configuration (not an allowance guarantee), model, effective permission restrictions, sandbox, worktree, selection, children, writers, background processes and competing owners, each verified from evidence that can establish it (§9.6) | Revised |
| D34 | Live-dispatch gate | Until Phase 9 passes the safety matrix, the runtime refuses to spawn or deliver into a real CLI; dispatch runs only against fixtures (§13.3) | Rev 3 |
| D35 | Your blocked input | Saved privately, verbatim except for redacted credential-shaped spans, listed first in status, resent by you (§10.6, §11.10) | Revised |
| D36 | Objective classes and stop requests | A fixed lexical classifier of your task prompt (`change`, `verify`, `question`, `other`), recorded before the agent acts; a whole-prompt stop grammar as the only natural-language route to your stop inside the CLI (since Revision 8, also applied sentence by sentence to your own words around a quote of our text, the quote set aside); the agent's own pause never counts as yours (§7.7, §10.3) | New |
| D37 | Deliverables and done-checks | Prompt-named paths and commands, plus declarations made before the first workspace change; completion bound to them **per requested part**: each part's own check, and a whole-suite run with no failure beyond the baseline, unless you named the whole suite as the check; a prompt-named deliverable never dropped (§7.7) | New; revised in Revision 7 |
| D38 | Renewal of the nudge budget | Only a fingerprint not seen before in the task, a verification not yet run on the current fingerprint (at most two per fingerprint), or a new child result (§7.7) | New |
| D39 | Bounded work near the limit | Rule 5 only for a step safe from the provider limit; rule 5b otherwise: checkpoint, a stated step budget, then a sub-step or tool-by-tool work; never an assumption that one response fits the reserve (§7.4) | New |
| D40 | Inclusion in a reading | Two admission-only Assumptions, a sample age σ and a posting delay λ of 300 s each, widened at once by any longer delay observed, settable from your terminal, never used for a proof or a clearance; plus anchored bounds on earlier readings, so a child the readings already show counts only for what remains (§7.2) | New |
| D41 | Clearing by the same meter | A blocker clears only through its own meter (provider, account identifiers, window key), in the same or a later window instance, or one linked by a mapping qualified per account and CLI version from equal `resets_at`; the weekly status-line counterexample stays held; a threshold you shifted clears on your raised threshold and a later reading (§6.2, §9.1) | New |
| D42 | Codex freshness per read | Reset evidence for the particular wake and transport; no transport dated by a measured delay; value changes date nothing (§6.3) | New |
| D43 | The controller through turn end | The helper stays until the automatic turn ends, across a nudge; respawned by the next hook of that turn or any `qm` call if lost; your terminal controls and `disable` interrupt the turn themselves; upgrades wait (§9.3, §10.4) | New |
| D44 | Attached authorization through the lease | The admitted turn record authorizes the restore receipt and the dispatch role where no process inherited `QM_DISPATCH_ID`; the daemon's stage 2 holds in either order (§9.4, §9.5) | New |
| D45 | Conditional dispatch text | Like the tick, the dispatch prompt tells a model without our context to change nothing, so a launcher lost after preflight costs one small turn and no work (§9.5) | New |
| D46 | Effective permissions of the resumed process | Every permission-changing flag with its value, digests of the settings' `permissions` subtrees, and the dispatch's own `system/init`; anything unverifiable holds for manual continuation (§9.6) | New |
| D47 | Identity like for like | Each identifier compared only with itself; a missing one never matches; on Claude, a re-login holds until you confirm, unless a qualified telemetry identifier shows the same account (§6.4, §9.6) | New |
| D48 | Named configurations | Full support only in a named configuration whose clearance, ownership, permission and operator-control requirements are qualified; the rest manual-only, stated (§5.3) | New |
| D49 | Decisive evidence | Required labels per case and per capability, enforced by the toolkit's verdict and by `qm qualify import`; missing values, empty ids and incomplete scans never pass (§10.2, A.1) | New |
| D50 | Filtering before writing | A credential filter on every write of ours; the CLI's own raw stream as the one stated exception; cleanup that depends on a later process start, stated (§11.10) | New |

### 5.7 Decisions that are yours

| # | Question | My recommendation | What you would see | Capabilities affected | The alternative |
|---|---|---|---|---|---|
| U-1 | You type a prompt in a second process while an automatic continuation runs in another process of the same session | Stop the continuation at its next hook. Block your prompt, **save it** as I-n, and let you resend it once the continuation has exited (§10.6). | Your input is not sent at once; the continuation usually exits within 30 s. You reopen the session (`/resume` or a restart) and resend it, with `qm input show I-n` as a fallback. The transcript keeps one writer (C13). | K-5, K-7 | Admit your prompt at once, with two writers: messages of either can be lost (C13) |
| U-2 | Retiring a Claude tick after disable, given that ticks are restored on resume for up to 30 days and fire once more at expiry, only while their session is idle (C12) | Keep the minimum gate in retiring mode, only in the sessions that have a tick, until each tick is resolved **by state**: a `Stop` no longer lists it, or it has expired and its session no longer runs. Opening that session once lets the agent delete it in a turn you start anyway. No procedure of mine uses force removal routinely. | The plugin stays enabled but inert for up to 30 days, except for blocking our ticks in those sessions. `disable` lists every owner that remains. `remove --force` exists for a session you will never reopen, and states its consequence: each later fire reaches the model as one small turn, and its deletion depends on the model following the text, which is not guaranteed (§10.7). | K-4 (Claude attached), K-1 | Remove at once and rely on the self-retiring text: one model turn per leftover fire, and no guarantee |
| U-3 | Claude's native usage-limit continuation in enabled projects. Gating it depends on a notification order that is undocumented (§9.8). | **Turn the automatic wait off in enabled projects** (D32): `autoContinueAtUsageLimit: false` in the local settings, reverted on disable. R5p's gated wake owns automatic continuation. **A wait you pick yourself is always honoured.** | In enabled projects, Claude Code no longer starts a wait on its own after a limit; at your own terminal it offers its menu instead. If you pick "Wait here, then continue automatically", your wait continues the task, never gated by R5p, which stands aside until an observed event ends that wait, never on a timer (§9.8). Otherwise R5p continues when its recovery is qualified, or you continue manually with the exact action (§10.9). Other projects are unchanged. If your user settings set the key, ours has no effect, and status says so. **The effect is repository-wide, not per worktree:** the key goes into the one local settings file at the repository root (C20), which Claude Code reads for **every** worktree of that repository, including worktrees where R5p is not enabled and sessions you start there for other work. While any worktree of the repository has R5p enabled, Claude's automatic wait is off in all of them; it is restored to exactly its prior state (true, false or absent) when the last one disables (§11.2). If you set the key yourself in user settings, ours has no effect, and status says so. | K-11, K-3, K-4 | (b) Keep it on and gate it by notification order, with late fencing: partial, and possibly ungated. (c) Keep it on, ungated. |
| U-4 | Live runs in the reduced and drain bands, and the continuation trigger | Accept runs labelled **shifted-policy**: thresholds placed by `qmshift.py` around your real reading, a shifted-policy suspension, and a shifted-policy recovery. The blocker a shifted suspension creates clears on your raised threshold and a later reading, on Codex too, with no reset evidence, because nothing about the provider changed (§9.1). A natural provider reset is labelled **natural**, and is opportunistic. | No real allowance is spent to reach 60–90 %. The real CLI, readings, hooks, pause, dispatch and your control after stage 5 are exercised; the exact 82, 89 and 90 % values, the 20-point step and the counterexamples are covered by fixtures. Natural-reset coverage may stay partial until a real reset falls inside a session. | Release criterion; K-3 still needs F-X1b with a natural reset | Natural-only evidence, which costs real allowance to reach |
| U-5 | Where you may raise authority: thresholds up, upper bounds down, lower-bound settings, `evidence.sample_age_s` lowered (λ can only be raised, §7.2), a deadline set or extended, release, a forced dispatch, `--not-delivered`, `qm posture accept`, `qm proc release` | Only from a terminal of yours that is not a descendant of the agent CLI. Reductions (pause, cancel, stop, status) work from anywhere: typed `qm:` lines inside the CLI with no model turn, and the fixed stop phrases of §7.7. The agent can never turn its own pause into yours. | You need a second terminal in the sandbox for increases | Operator control; K-12 | Also accept `!` commands, which inherit the agent's environment and cannot be told apart from the model's own commands |
| RQ-1 | May I run `claude plugin validate <rendered bundle>`, a local manifest check that sends no prompt, in Phases 2 and 9? | Grant | I run the Claude CLI binary in my sandbox for that check only; no prompt, no session. If declined, my structural checks and your L-1 cover it. | K-1 (Claude) | Decline: the manifest is first validated in your L-1 |
| RQ-2 | May I run a logged-out Codex app-server offline, in an empty scratch home with no network (extends P2)? | Grant | I run `env -i … CODEX_HOME=<scratch> unshare -rn codex app-server --listen stdio://` for `initialize`, `skills/list`, `hooks/list` (`trustStatus` of fixture installs), `config/read` and `--print-startup-config`. **`account/read` is expected to succeed with `account: null` and `requiresOpenaiAuth: true`** (X7), and `account/rateLimits/read` to answer an error or null values; both mean "signed out". No login, no account, no network route. If declined, fixtures plus F-X2 and L-1 cover it. | K-1 (Codex hook trust), K-2 (error classes), UT-HOOK-X | Decline: these shapes are first observed in your F-X2 and L-1 |

---

## 6. Quota evidence

### 6.1 Reading model

A **quota reading** records what R5p-02 lists, plus what this plan needs to use it correctly:

| Field | Meaning |
|---|---|
| `provider`, `surface`, `transport` | `codex` or `claude`; the CLI surface (TUI, exec, interactive, print); the transport that produced it (Codex `daemon` proxy or `stdio` spawn; Claude `statusline`, `probe`, `stream`, `stop_failure`) |
| `account` | Salted references of individual non-secret identifiers, **each compared only with the same identifier from the same kind of source** (like for like, §9.6). Codex: `email`, `workspaceName` and `userId` from `account/read` (X7), and `accountId` from the rate-limit read (X1). Claude: `configDirectory`, `authMethod` and the login epoch `loginExpiresAt` from `claude auth status` (C4), plus `user.account_uuid` from the probe's own console telemetry where F-C2 qualifies it (C16). An identifier missing on either side matches nothing: two missing identifiers are never equal. Raw values are never stored; credentials are never read, hashed or copied. |
| `scope`, `window` | Codex: `limitId`, `limitName`, `normalModelSlug`, `planType`, and the canonical key `codex:<limitId>:primary` or `:secondary`. Claude: the canonical key of the source's own window: `claude:sl:5h`, `claude:sl:7d` and `claude:sl:spend` from the status line; `claude:usage:<kind>[:<scope>]` from the probe (`session`, `weekly_all`, `weekly_scoped:<model>` …). Keys from different sources are linked only by a qualified mapping (§6.2). |
| `unit` | Points of that window: one point is 1 % of its own allowance. A spend window (`spend_limit`) uses its own percentage, which can exceed 100 (C1). Exact remaining tokens are never shown: neither provider gives a token allowance in the same scope. |
| `value`, `precision` | The reported value, and its interval. A value with *k* decimals lies in [v − 0.5·10⁻ᵏ, v + 10⁻ᵏ), which covers rounding and truncation: [v − 0.5, v + 1) for Codex's int32 `usedPercent` (X1); [v − 0.05, v + 0.1) for a status-line value such as 23.5 (C1). Fixtures may declare a value **exact**, with a zero-width interval. |
| `sample` | **The interval [a, b] in which the provider sampled the value.** *b* is the receipt time. *a* is the earliest time the value can describe, given what is qualified for this source (§6.2). A source whose *a* is not qualified is **undated**: for admission only, its value is taken as sampled no earlier than σ before its receipt (§7.2); it supports no proof and no clearance. |
| `resets_at`, `window_kind` | Epoch seconds, displayed with zone (D18). `rolling` when documented so (C1: the five-hour window) or when a run saw a value fall before its `resets_at`; `fixed` only in fixtures, since no planned run can show that a value never falls; otherwise `unknown`. `rolling` and `unknown` are both treated as decaying (§7.2). |
| `class` | `fresh` (dated, and its sample's earliest time *a* within `fresh_s` = 300 s of now; one rule for every dated value, so a Codex value dated by its own window's reset, with *a* = that reset, is fresh only within 300 s of the reset, §6.3), `aging`, `stale` (> 900 s), `cached` (a last-known value, however complete its rows; its age is recorded), `throttled`, `empty` (a successful answer without values), `failed` (with its failure class, §6.5), `expired` (its reset passed). **A failed refresh changes no reading:** the last reading keeps its own class and sample interval, and the failure is journalled as a separate event (W16). |
| `applicability` | `governs`, `unused` or `unknown`, each with the evidence that set it (§6.3–6.4) |
| `block` | Provider-confirmed exhaustion, if any (§6.5) |

**What is never a new or dated reading.** A status-line redraw, a changed `prompt_id`, an increase of `cost.total_api_duration_ms`, a `refreshInterval` tick, a passed `resets_at`, a dropped window, a failed refresh, and a Codex read without its own freshness evidence (§6.3). A response-duration change shows that some response arrived, not when the provider sampled the quota value that the status line shows. None of these refreshes a reading, supports an early pause or clears a blocker (UT-FRESH, UT-STALE).

Context occupancy and token counters are separate **context readings** and **token samples**, never mixed with quota (R3).

### 6.2 Qualifying sources

A reading is used only for what its source is qualified to support. Qualification is recorded **per provider, account, window key, surface, transport and CLI version**, from Doc facts and from your Phase F runs. You import those runs from your terminal with `qm qualify import <handover.json>` (§10.2). Until then a capability is unqualified, and a CLI version change invalidates it (§9.6 check 1b). `qm status` and `qm doctor` show it, and every decision journals the qualification it relied on.

| Use | Requires | Codex `account/rateLimits/read` | Claude probe (`/usage`) | Claude status line |
|---|---|---|---|---|
| **Band and suspension** | In scope; the window instance is current (`resets_at` in the future, or a dated sample) | Yes (X1) | Yes, `fresh` or `cached` with its age | Yes (C1), as an undated value of a current window instance |
| **Upper-bound estimate for admitting work** | In scope; an age, so that unobserved spend can be bounded | Yes; a read without its own reset evidence counts as undated, with the sample-age allowance σ (§7.2) | Yes | Only as undated, with σ |
| **Early-pause proof** (§7.4 rule 4) | Dated and fresh; live, not cached; in scope; decay bounded or the window `fixed` | Only a read dated by its own reset evidence (§6.3) | `fresh` class, after F-C2 | Never: undated (C1) |
| **Clearing a blocker** (§9.1) | Dated, fresh and live; sampled after the blocker; **the same meter**: the same provider, account identifiers, window key and window instance, or a meter linked by a qualified mapping (below); obtained without a model turn (OD-4). No allowance or estimate (σ, λ, E) ever stands in for freshness | Only a read on that transport that carries reset evidence for that window, received within `fresh_s` of that reset (§6.3, W21) | `fresh` class, after F-C2 | Never: no response arrives while waiting, and the value is undated |
| **Qualifying a mapping between two keys** | The same account; the documented kind correspondence; equal `resets_at` | — | Yes, its rows' `resets_at` | Its `resets_at` only, never its value |

**Comparing sources.** Two readings' *values* are compared only when both are dated, and all of these hold:
- the same account identifiers, like for like (§6.1);
- the same scope;
- the same reset period: `resets_at` within 60 s of each other, so they describe one window instance;
- sample intervals inside one interval of at most 120 s, with no own model request between them.

Comparisons serve to detect a stale transport, for example the Codex daemon against a stdio read. The status line's values are undated, so **they are never compared** with the probe. When your status line omits a window, nothing is lost: the probe is qualified on its own (F-C2), and its rows stand as their own keys. That holds for your university sign-in whether or not its status line carries `rate_limits`.

**A blocker clears only through the meter that blocked.** A **meter** is a provider, its account identifiers and a window key. A blocker names its meter and records the window instance (`resets_at`) it was seen in. It clears only through a qualified dated reading of that same meter whose instance is the same or a later one, never an earlier one, or of a meter linked to it by a **qualified mapping**:
- A mapping links a status-line window to a probe row kind by the documented correspondence: `five_hour` with `session`, and `seven_day` with `weekly_all` (C1, C3). It is qualified per account and CLI version, once your F-C1 and F-C2 runs on that account showed both with `resets_at` within 60 s of each other. Only the reset instants are compared, never the undated value. Without that qualification, no mapping exists. A configuration needs it only where its status line reports that window; where the status line carries no `rate_limits`, no status-line blocker can arise, and the probe stands alone.
- With a qualified mapping, admission also uses the dated probe row in place of the undated status-line key, because they are one meter.
- A Codex blocker on `codex:<limitId>:<primary|secondary>` clears only through a read of the same `limitId` and the same window. A read of another bucket, such as `codex_other`, never clears it.
- **Counterexample (UT-MAPPING, B.2 step 4).** Your status line reported `seven_day` at 95 %, and `/usage` has only ever returned a `session` row, now at 20 %. The weekly blocker stays held: the `session` row is another meter, and no dated source has ever reported the weekly one on this account. The wake holds `held(no-dated-source)` with the manual action (§10.9). It keeps rechecking on the schedule, in case the probe starts to report a `weekly_all` row; a mapped row that is fresh and passing then clears it.
- An elapsed reset, a missing or dropped window, and a passing row of any other kind never clear a blocker (R5p-03).

### 6.3 Codex adapter

| Source | Use |
|---|---|
| `account/read` | Identity (§9.6): `email`, `workspaceName` and `userId`, each kept as its own salted reference. `account: null` with `requiresOpenaiAuth: true` is a successful answer meaning "signed out" (X7), class `auth`. `chatgpt` has plan windows. `apiKey`, `amazonBedrock` and `gcp` are usage-billed, so they get no bands and manual recovery only. |
| `account/rateLimits/read` (`excludeResetCreditDetails: true`) | Each bucket in `rateLimitsByLimitId`, or `rateLimits` when the map is absent, yields `primary` and `secondary` readings. `accountId` is optional ("when supplied by the backend", X1): it is compared only with the `accountId` recorded for the session, only when both sides supply it, and never with `userId` or any other identifier. `ordinaryUsageAllowed`, `rateLimitReachedType` and `spendControlReached` are recorded as given. |
| `account/rateLimits/updated` | Merged into the latest read only while that read is fresh; nullable fields never clear earlier values (X2) |
| `PostModelRequest`, which has no `willRetry` (X10); turn errors; `error` with `willRetry` on the helper's own connection (X4) | Failure classes (§6.5) and token samples |
| Hook `model`; `thread/read` | The session's model, for applicability |

- **Freshness is shown per read, for the particular wake and transport.** The daemon proxy (`codex app-server proxy`) and a spawned stdio app-server may serve values from different caches, and one observed delay says nothing about the age of a later response. So no transport is dated by a measured delay. A read is **dated** only by its own evidence:
  - **reset evidence dates only its own window.** A window's value is dated when that window's `resetsAt` shows a **newer instance**: it is later than **every forecast ever recorded for that window** on that transport since the blocker (R_max, kept per task and per wake), **and** the latest forecast R₀ has elapsed by the read's receipt. A row whose `resetsAt` equals or precedes any earlier forecast is an old cached row, never a rollover: **a 15:00 forecast moved to 14:00, then at 14:02 an old cached 15:00 row with a passing percentage, is not a new instance** (15:00 is not later than R_max = 15:00), and clears nothing (UT-CODEX-DATE). Revision 5 compared only with the latest forecast, so that row would have counted. Then that window's value was sampled after R₀: *a* = R₀. A forecast that moves **before** its old time (R₀ moves earlier) is recorded as the new R₀, and is not reset evidence by itself; the first read after the new R₀ that shows a later instance is. The first successful read seven minutes after the reset is dated the same way, with freshness measured from *a*: its age bound is seven minutes, so it is `aging`, and it clears nothing (W21).
  - **A rollover of one window dates nothing else.** A five-hour reset never dates the weekly value, `ordinaryUsageAllowed`, `rateLimitReachedType` or another bucket in the same response, because nothing documents that a response's fields are sampled together: one may come from a cache older than another (mixed-age fields). Revision 4 let a five-hour rollover date the whole read; it no longer does.
  - Nothing else dates a value. A value that changed between two reads could come from two caches of different ages, so a change dates nothing.
  - **Age: one freshness rule, measured from *a*.** A reset-dated value was sampled somewhere in [*a*, receipt] with *a* = R₀, so its class follows the rule of every dated value (§6.1): `fresh` while now − *a* ≤ `fresh_s` (300 s), then `aging`, then `stale` after `stale_s` (900 s). **Only a fresh value clears a blocker** (§6.2, §9.1); no estimate of what was spent since *a* stands in for freshness, because σ, λ and E are admission-only (§7.2). Admission may use an aging reset-dated value with everything that could have been spent since *a* added, and a stale one takes rule 1b. So the helper reads at the reset: first at `resets_at` + 120 s, then every 30 s until `resets_at` + 300 s. A window instance whose reset passed with no successful read in that interval can no longer be dated: the wake shows `waiting(no-dated-source: reset passed unread)` with the manual check, and clears automatically at that window's next rollover read in time (W21). Revision 6 let a seven-minute-old reset-dated read clear by adding the external-use estimate E, an admission-only estimate, which §7.2 never allows in a clearance.
  - **Availability flags: no read can show that a flag belongs to the current incident, so a flag-raised incident is manual, that incident only.** `ordinaryUsageAllowed`, `rateLimitReachedType` and `spendControlReached` are never dated by any window's rollover, and no field dates them. `rateLimitReachedType` names a limit **state** ("the server-classified limit state", X1: `rate_limit_reached`, or a workspace credits or usage state) on a bucket, never a window. Two identical clear values read thirty seconds apart can come from one cache older than the block, even in a read whose percentage rows freshly rolled, because nothing documents that a response's fields are sampled together. And X1 itself warns that clients must not infer recovery from percentages or reset times. So no automatic clearance rests on a flag; F-X1b's `flags-coherent` is recorded for information only. **The fallback is scoped to the incident:** the account's other wakes, its threshold blockers, later incidents and the other provider continue by their own rules.

    | Incident raised by | Automatic clearance | Your path |
    |---|---|---|
    | `rateLimitReachedType: rate_limit_reached` on bucket B, after `usageLimitExceeded` | None: the flag cannot be shown current, and the provider names no window | "A provider limit on bucket B: check Codex's `/status`; when it lets you work, run `qm resume`." Our own threshold blockers on B's windows still clear by their rollovers (W22 a) |
    | `ordinaryUsageAllowed: false` | None, for the same reason; `null` is "unavailable" (X1) | The same manual check, that incident only |
    | `spendControlReached: true`, or a credits or workspace state | None: no window rolls a spend control, credits or a workspace limit | "The spend control, credits or workspace limit must change; check `/status`, then run `qm resume`" (`billing`, §6.5) |
    | `usageLimitExceeded` with no flag set on any bucket and `ordinaryUsageAllowed` never `false` | Every governing window shows its own newer instance in a fresh read and passes: no flag is involved (W22 c) | Until then status names "an unidentified hard limit", with the manual check |
  
  Revision 7 accepted a flag that read clear in two reads thirty seconds apart after every window had rolled; Revision 8 does not, because those reads can share a pre-block cache.

  An undated value is used for band, suspension and, with the sample-age allowance σ, estimates (§7.2). F-X1b shows whether a transport can show a reset without a turn at all; the delay it measures is recorded for information. A transport that never showed a reset without a turn cannot clear a blocker that needs reset evidence, so its wakes are manual (§13.4).
  **Where the interface cannot establish freshness**, the wake shows a precise manual path instead of guessing:
  - a **weekly** blocker on Codex clears automatically only at the weekly window's own newer instance. Recovery **within the same weekly instance** (rolling decay brought it below *T*) cannot be dated through the supported interface: status shows `waiting(no-dated-source: weekly within its instance)` and the action "check the weekly value in Codex's `/status`; if it is below your threshold, run `qm resume`";
  - a five-hour `threshold` blocker recovering within its own instance, likewise, until its rollover;
  - an `exhausted` incident that needs `ordinaryUsageAllowed: true` (§9.1) while reads give `null`.
  - a window instance whose reset passed with no fresh read (above): until its next rollover;
- **Bucket applicability** is established, not assumed. Bucket semantics are undocumented beyond "metered bucket identifier" (X1).
  - `governs` only when one of these holds:
    - the bucket is the single-bucket `rateLimits` view, the only bucket there is;
    - the provider blocked **on it, for this action**: this session's turn failed with `usageLimitExceeded`, and a read sampled after the failure shows **that bucket's** `rateLimitReachedType` set, while no other bucket shows one.
  - `applies` (not `governs`) when `normalModelSlug` equals the session's model exactly, as the hook's `model` field reports it. A matching slug says which model the bucket meters, not that it is the limit this action meets: an applicable bucket narrows admission (its values enter A like a governing window's) but never suspends, early-pauses, clears or blocks a wake. Revision 4 let a matching slug govern.
  - A display name, an alias, or a slug that merely contains the model's name does not match. **Co-movement never establishes governance**, and neither does a **coincident account failure**: an account-wide `usageLimitExceeded` while a bucket happens to be high, with no `rateLimitReachedType` on that bucket (or with it set on several), governs nothing. F-X1c shows movement for your information only.
  - `unused` only for a bucket you named in `codex.unrelated_limit_ids`. A slug that names some other model is `unknown`, not `unused`, because it might be an alias of the session's own.
  - Otherwise `unknown`. An unknown bucket is shown and narrows launches, but it never suspends, early-pauses or blocks a wake. If it actually governs, the provider's block reaches us as `usageLimitExceeded` and is handled as a confirmed block (§8.5, K24); from then on it governs by the second rule, for that incident.
- **Connection.** Each read is bounded (20 s) and starts no turn. The spawned stdio app-server serves reads only and is closed after them.
- **Never used:** X3 (SA-5).

### 6.4 Claude adapter

| Source | Use |
|---|---|
| Status-line wrapper (`qm statusline --chain`) | Records `rate_limits` and runs your status line with the same stdin bytes (§11.6). Values are undated (§6.1–6.2). The windows `five_hour`, `seven_day` and `spend_limit` may each be absent, and a window is dropped after its `resets_at` (C1). A capture whose value differs from the previous one triggers a probe when the band changes. Interactive only. |
| Isolated `/usage` probe | Below. The only dated Claude source, and the only one while waiting. |
| Stream events of helper-dispatched `-p` runs | `system/init` (`apiKeySource`, model, permission mode), `system/api_retry`, `rate_limit_event`, `result` errors, `permission_denials` (C13, C14) |
| `StopFailure` | `rate_limit`, `authentication_failed` or `billing_error`. Which window was hit is not a documented field, and `error_details` is free-form (C5). Claude Code also has a server-side throttle, "Server is temporarily limiting requests (not your usage limit)", whose `StopFailure` type is undocumented. So `rate_limit` is a *suspected* block (§9.1), confirmed as exhausted only by an error text naming a usage limit, or by an immediate **fresh** probe showing a governing window at or above its threshold; a cached probe confirms nothing (UT-STALE). The named limit, where the text names one, picks the blocking meter; otherwise every governing meter blocks (§9.1). A fresh probe showing every governing window clear makes it transient. |
| `SessionStart` environment | `CLAUDE_CODE_RETRY_WATCHDOG` and its recheck variable mark the watchdog as native owner (C11, §9.8) |

**Spend windows behind a gateway.** `spend_limit.used_percentage` and `resets_at` come with every response, while `used_usd`, `limit_usd` and `period` can be absent and about five minutes older (C1). The spend window is banded from `used_percentage` in its own unit, whether or not the dollar fields are present. The dollar fields are shown for information with their own age, and never decide. No dated source reports a spend window while the session waits, so **a spend-window blocker is manual-only** (§9.1).

**The probe** (D6):
- **Command.** `claude -p "/usage" --output-format stream-json --verbose --no-session-persistence --settings '{"disableAllHooks":true}'`, with a 20 s timeout.
- **Where.** In `<store>/probe/`, an empty directory that is no project, with the session's `HOME` and `CLAUDE_CONFIG_DIR`.
- **Environment.** `CLAUDE_CODE_SESSION_ID`, `QM_DISPATCH_ID`, the retry-watchdog variables and the messaging variables are removed; `QM_PROBE=1` is set.
- **Frequency.** At most one probe at a time (`flock`), and at most one per 120 s per account.
- **No recursion.**
  - `qm` refuses to probe when `QM_PROBE` is set, and our hook entry point exits at once under `QM_PROBE`.
  - Hooks are disabled for the probe process (C8), and its directory is not an enabled project.
  - UT-PROBE covers a fake CLI that runs hooks anyway.
- **Account.** A configuration directory and a sign-in method survive a switch between accounts, so they alone never establish the account (K21). Each probe therefore checks, like for like:
  - `claude auth status` in the probe's own environment: `configDirectory` and `authMethod` equal the session's record, and `authMethod` is `claude.ai`, because only then are there plan windows (C3, C10);
  - **no re-login since the record**: `loginExpiresAt` (C4) is unchanged, and no `auth_success` or `auth_storage_failure` notification (C5) reached any of our hooks for this configuration directory since then;
  - where F-C2 showed that **every probe's** own console telemetry carries the same single `user.account_uuid` (C16), and you enabled `claude.identity = telemetry`, that identifier equals the recorded one. A re-login to the same account then passes, and identity is no longer partial. **Only user-specific evidence binds exactly** (§13.4): that telemetry user id in every probe whose readings are used, or the user's email in every `claude auth status` of the record. An organization UUID is shared by its members, and a telemetry user id seen only in calibration runs says nothing about the probes, so either alone leaves the binding `partial`, with its recovery limits (K21). Revision 6 bound exactly from an organization UUID alone, and from a user id absent from all six probes (reproduction 4).
  
  On any mismatch, the result is discarded and the wake holds `posture:account`. A re-login holds as `posture:account(relogin)` until you confirm from your terminal that it is the same account (`qm posture accept <W>`, an increase) or a qualified identifier shows it (§9.6).
- **Classes**, under F-C2:
  - `fresh`: a structured report with rows, and no "last-known" or "rate limited" text. Dated: *a* = the probe's start, because an interactive `/usage` that cannot fetch says so (C2), and F-C2 shows that print mode marks it the same way.
  - `cached`: a "Showing last-known usage" note, with its age, **however complete its rows are**. A populated fallback is the dangerous case, because it looks like a fresh report; F-C2 forces a fetch failure right after a fresh probe to show how print mode presents it (`cached-fallback`).
  - `throttled`: "rate limited until …"; no probe is made before then.
  - `empty`: `rate_limits: null` or no rows.
  - `failed`: an error or a timeout, with its class (§6.5).
  
  - **Mixed-age rows.** Each row is dated on its own. A report with a "last-known" note anywhere is `cached` as a whole unless the note names which rows are old; then only the unmarked rows are fresh, and a blocker clears only through a fresh row of its own meter. A five-hour row being fresh never dates the weekly row beside it.
  
  A populated report counts as `fresh` only under one of two F-C2 qualifications, so that it cannot be a cached report in disguise:
  - **`cached-fallback`**: F-C2 showed how print mode marks a populated last-known report, so the absence of that marking means a fetch; or
  - **`usage-fetch`**: F-C2's **calibrated** debug log shows the probe's own request **to the quota endpoint** (`/api/oauth/usage`, an Assumption F-C2 confirms) **tied to its outcome**, an outcome line naming that endpoint after an earlier, still unanswered request to it: answered by success in `p1`, whose usable rows are that request's, and by failure in the forced-failure `p6`. Each later probe is then `fresh` only when its own debug log shows its own quota request answered by success. An outcome line with no request before it (a rendering step, a display formatter, a cache read), or a request to any other URL that merely contains "usage" (analytics, telemetry), ties nothing.
  - **Both need complete probes with usable rows**: no malformed line, `system/init` first, `result` last, and at least one row with a known kind, a numeric value and a reset time; an empty object is never a quota row. **And neither counts unless no probe did model work** in any channel: telemetry, the calibrated debug log, or the probe's own stream (`no-model-request`, p1–p6).
  
  With neither, no probe result clears a blocker, and K-3 is reported **unqualified for that account and CLI version**: only the Claude configurations whose automatic recovery needs it (NC-C-attached and NC-C-print) recover manually there; the policy, the pause, checkpoints and the other provider are unaffected (§13.4). That is also the outcome when the provider's output shows too little: a debug log that never names the usage request, or a forced failure that is not reported, leaves `usage-fetch` unqualified rather than guessed. Revision 4 accepted a failed, empty or even zero-byte forced-failure probe as qualification; it no longer does. Your university account keeps its independent `/usage` recovery through either path, without the status line.
- **Non-billable.** A prerequisite for K-3. F-C2 establishes it with a calibrated channel: OpenTelemetry `api_request` and `api_error` events (C16), or a debug log, each shown to record a successful request **and two kinds of failed request**: one the server rejects (an unknown model) and one that never reaches it (an unreachable proxy). A probe passes only with neither event. Zero reported tokens or cost is not enough.

**Applicability.**
- Five-hour and weekly windows govern every model.
- `weekly_scoped` governs only when the session's model family matches `scope.model`.
- A surface-scoped row governs only its surface. A row for an unknown surface is `unknown`: shown, narrowing launches, never suspending, early-pausing or blocking a wake, like an unknown Codex bucket.
- `extra_usage` is recorded as billing posture, and is never a reason to continue past a blocked window.

### 6.5 Gaps, freshness and failure classes (R5p-03)

| Situation | Class | Effect |
|---|---|---|
| A window this configuration does not use, such as another model's bucket | unused | Shown; never decides |
| A relevant window with no value yet, as on the first turn | unknown | Your ordinary first turn runs and establishes response-derived telemetry. Bounded steps; launches deferred until a dated reading. |
| Older than its freshness bound | aging or stale, timestamped | Bounded steps; launches deferred while stale. Never supports an early pause or clears a blocker. A stale value at or above `suspend_at` in an active task leads to rule 1b, a bounded step while rechecking, never a pause by itself; a task already paused stays paused until affirmative clearance (§7.4 rules 1 and 1b, W16, W17). |
| Cached, throttled or empty probe; a redraw; a changed `prompt_id`; a response-duration change; an elapsed reset; a previously blocking window now absent; a Codex read without reset evidence; a passing row of another meter | insufficient | Never clears a blocker. The next check follows the backoff, or the throttle time. |
| `ordinaryUsageAllowed: null` | unavailable | No inference. Never clears an `exhausted` blocker (§9.1). |
| An identifier that differs from the same identifier recorded; a Claude re-login (C4, C5) | scope mismatch | `held(posture:account)`, or `posture:account(relogin)` until you confirm (§9.6) |
| `unauthorized`, `authentication_failed`, `account: null`, `oauth_org_not_allowed`, `account_on_hold` | auth | `held` with a sign-in action. Never retried in a loop, never treated as exhaustion, never as clearance. |
| `httpConnectionFailed`, `responseStream*`, a proxy 403, DNS, a timeout | connectivity (failed) | Backoff 30 s, 60 s, 120 s, then the wait schedule. Shown. Not a quota signal: work continues with bounded steps. The last reading keeps its class and sample: a failed refresh never makes it fresh, never confirms exhaustion, and never clears a blocker (W16, W17). |
| An untrusted hook, a tool sandbox without network, an unwritable store | permission | A `qm doctor` action; the request channel (§11.4) |
| `usageLimitExceeded`; `rateLimitReachedType` set; `ordinaryUsageAllowed: false`; `rejected`; a `StopFailure` `rate_limit` confirmed by its text or an immediate probe (§6.4) | exhausted | Suspend. The wake needs affirmative clearance (§9.1). |
| `credits_required`, a spend limit reached, `spendControlReached`, a `rateLimitReachedType` credits or workspace state, `billing_error` | exhausted, billing | Suspend; manual recovery only. Capacity is never bought. |
| `error` with `willRetry: true`; `system/api_retry`; a failed `PostModelRequest`; an unconfirmed `StopFailure` `rate_limit` | attempt failed | Recorded as a *suspected* block only. Silence never ends a retry: the turn's end needs its own evidence (§9.1, S5). |
| `serverOverloaded`, `overloaded`, a retried 529; "Server is temporarily limiting requests (not your usage limit)" | transient | The provider retries. Not a quota signal. A turn that ended on it continues through a suspected-block wake once a read shows every governing window clear: a fresh probe on Claude; on Codex any read, dated or not, with no block set, because only an `exhausted` blocker needs reset evidence. At most three times per task per hour (§9.1). |

A refresh is always bounded and non-billable, and never starts a model turn (OD-4).

**No provider call inside a synchronous tool or stop hook.** `PreToolUse`, the synchronous `PostToolUse` and `Stop` have 10–30 s budgets, and both CLIs let an action proceed when a hook times out (C7, X11). So they decide only from stored readings, and every refresh runs asynchronously: in the async `PostToolUse`, or in a detached refresher process those hooks spawn. `UserPromptSubmit`, with 60 s, may run one bounded read.

### 6.6 Measurement points (R5p-02)

| Point | Codex | Claude |
|---|---|---|
| Task entry | `UserPromptSubmit`: a read if the last dated reading is older than 300 s | `UserPromptSubmit`: a probe if allowed and the last dated reading is older than 300 s |
| Before expensive work or a launch | `qm decide` refreshes when the reading is older than 300 s. `PreToolUse(spawn_agent)` decides from the stored reading, and denies a launch whose reading is too old while it spawns an async refresh. | The same; a probe at most every 120 s |
| During long work | Async `PostToolUse` every 300 s or after a step; `PostModelRequest` token samples | An async probe after each `qm step end` once 120 s have passed since the last one, on a status-line band change, and otherwise every 300 s while tools run |
| After a child ends | `SubagentStop` triggers a refresh and a reassessment | Same |
| While waiting, and after a reset | The owner's recheck (§9.2) | The gate's or the helper's probe |

---

## 7. Workload policy

### 7.1 Windows, units and bands (R5p-04)

- **Governing windows** are those that govern the *next action* (§6.3–6.4). Each window keeps its own unit, which is points of its own allowance, its own reset and its own readings. Nothing is converted between windows except through a `converted` basis (§7.3).
- **Bands.** Each percent window gets a band from its **reported** value, with the configurable thresholds `reduced_at = 60`, `drain_at = 80` and `suspend_at = 90`. A provider-confirmed block means suspend. The **measured band** is the most restrictive band over the governing windows.
  - A reported value of exactly 90 is in the suspend band. 89.99 is in drain.
  - Thresholds are integers with 0 ≤ `reduced_at` < `drain_at` < `suspend_at` ≤ 100.
- **Spend windows** are banded from their own `used_percentage` (§6.4). Credit balances are never banded.

| Band | Behaviour, enforced or instructed |
|---|---|
| normal (< 60) | Normal concurrency, including subagents when independent work is ready. The next authorized unit starts as soon as its dependencies allow. |
| reduced (60 to < 80) | At most 2 concurrent children (`PreToolUse`), and each launch's reservation must fit below `drain_at` (§7.4). The parent and existing workers keep taking steps that fit. |
| drain (80 to < 90) | No launches. Children are collected or parked (§7.8). The parent continues one bounded useful step at a time while steps fit or are uncertain (§7.4), splitting work whose maximum could reach the provider limit (rule 5b). Each checkpoint triggers a reassessment. |
| suspend (≥ 90, or a confirmed block) | No new model work. The hooks pause (§7.7) and arm a wake when recovery is qualified. |

The task can be completed in any band.

### 7.2 Consumed quota, outstanding reservations and the sampling interval

For each governing window *w*, the policy keeps two quantities apart:
- **Consumed** quota has been spent: what the latest reading *r* shows, plus own spend that *r* cannot include.
- **Outstanding** quota is admitted but not yet spent: the commitment of running and planned work.

Outstanding quota can narrow what is admitted next. It never proves that a threshold was reached, and it never justifies a pause by itself.

**Own items.** Every own unit of model work is an item *i*: a parent step, a tool call that causes model requests, a child, or the turn's own model responses outside any step, an item bounded by the class table's `response` entry. So no model request is spent outside the ledger. Each item has an execution interval [sᵢ, fᵢ], where fᵢ is open while it runs, a total cost interval [cᵢ⁻, cᵢ⁺] in points of *w* (§7.3), and it is either cancellable or committed.

**Two allowances, for admission only** (D40). A reading holds every charge the provider had posted when it sampled the value. Admission needs two quantities that no documentation states, so they are explicit Assumptions:
- **σ, the sample age of an undated reading:** its value was sampled no earlier than σ before its receipt. The default is 300 s. A dated reading uses its own interval (§6.1).
- **λ, the posting delay:** an item's charges are in every reading sampled at least λ after the item ended. **Inclusion counts only under a delay evidenced on this account:** λ_acct is three times the largest delay observed on this account and window between an own charge and the first reading that showed it (F-X1c, imported, or a later observation of the same kind), and never below 300 s. **The 300 s default is a floor, never evidence:** with no observation on this account, no ended item is ever taken as included, so its cost stays counted until the window instance it was spent in has ended.

Both work under the same rules:
- **Upper bounds only.** Neither ever supports an early-pause proof, a crossing, or the clearance of a blocker, which keep requiring dated evidence (§6.2, §9.1), and neither ever reduces a reservation (below).
- **Widened by any longer delay seen.** A reset that a transport shows late (F-X1b, a recheck) or a charge that a reading shows late after an own step (F-X1c, F-C2, or at run time) widens the allowance at once to three times that delay, if that is larger. A single observation can make the allowance wider, never narrower.
- **Yours to set, in one direction for λ.** You may set σ from your terminal (`evidence.sample_age_s`); lowering it is an increase (§10.2). `evidence.lag_s` can only raise λ: inclusion never rests on a setting, only on the delay evidenced on this account.
- **What an error costs.** A sample age above σ, or a posting delay longer than three times the longest one observed on this account, makes admission less cautious; the reserve between `suspend_at` and the provider limit absorbs that up to its size, and nothing here can stop work. The reserve is never asked to absorb an unevidenced inclusion: no default delay releases a reservation.
- **What the evidence costs.** Without an observed delay on this account, every finished item stays in the upper bound until its window instance ends. Within hours admission then takes shorter steps and fewer launches (rules 5 and 5b), but work never pauses on it; importing F-X1c's observed delay restores timely inclusion. Revision 7 took the 300 s default as inclusion.

**Inclusion in a reading.** Let *r* have the sample interval [a, b]; for an undated reading, a = b − σ.

| Relation | Rule | Lower bound counts | Upper bound counts |
|---|---|---|---|
| **included** | fᵢ + λ_acct ≤ a: the item ended, and was posted under the delay evidenced on this account, before the earliest sample time; with no such evidence, no item is included | 0 | 0 |
| **excluded** | sᵢ ≥ b: the item started after the value was sampled | cᵢ⁻ once it ends; 0 while it runs | cᵢ⁺, in C⁺ once it ends, in O⁺ while it runs |
| **overlapping** | Neither | 0 | cᵢ⁺, in C⁺ once it ends, in O⁺ while it runs |

**Consumed, for window *w* at time *t*:**
- **C⁻(t)** = v⁻ − decay⁺(a → t) + Σ cᵢ⁻ over excluded items that have ended.
  - decay⁺ is 0 for a `fixed` window while *t* < `resets_at`, which only fixtures declare.
  - For a `rolling` or `unknown` window of length L, what ages out between *a* and *t* is the usage of (a − L, t − L]. Every reading taken at a time *x* in [t − L, a] covers that interval, so decay⁺ ≤ min R⁺(x) over the dated readings in [t − L, a]. A difference of two readings bounds nothing, because steady use keeps a rolling value flat while usage ages out. Without such a reading, C⁻ is undefined, and no proof can be made on that window; in practice that holds for every live rolling window (K23).
  - If *t* ≥ `resets_at`, the reading has expired, and C⁻ restarts at the excluded own spend after the reset.
- **C⁺(t)** = v⁺ + Σ cᵢ⁺ over excluded and overlapping items **that have ended**, plus an estimate of external use, E(a → t). Running items are not counted here; they are outstanding.
  - E comes from the highest rate seen across idle intervals: two readings with no own item between them, within the last hour.
  - With no idle measurement, E is 0. A stale reading then defers launches (§6.5).
  - E is an estimate. It enters only upper bounds, so it can make admission more cautious, or, if too low, less cautious by what the reserve absorbs; it can never stop work.

**Outstanding, for window *w*:**
- **O⁺** = Σ cᵢ⁺ over items that are admitted but not ended: planned, launching, running, stopping and unresolved children; admitted parent steps; and other cancellable reservations.
- **O⁻** = Σ cᵢ⁻ over committed running items that started at or after *b*, so that no part of them can be inside the reading. Work that will happen anyway is the only outstanding quota that may enter a crossing proof, and its lower bound is usually 0.
- **Each item counts once.** While it runs, an item is only in O. When it ends, it moves to C.
  - A committed item that started at or after *b* moves its cᵢ⁻ from O⁻ to C⁻, so C⁻ + O⁻ never decreases as work completes.
  - An item that started before *b* was never in O⁻, and adds nothing to C⁻ (UT-SAMPLE).

**The latest reading is the floor, and every outstanding reservation counts whole** (D40). The admission estimate for window *w* at the step's end *t′* is

**A(t′) = v⁺(r) + Σ cᵢ⁺ over own items not included in *r* + E(a → t′)**

where *r* is the latest reading. An item that **started after *r* was sampled** (excluded) counts whole; so does an item that **overlaps *r***, **while it runs and until its inclusion is evidenced** (the table above). **No shared reading reduces a reservation.** A rise between readings says that *someone* spent. An item's own usage report says that *it* spent, but not that the shared reading holds that spend, and on a shared account with unobserved external use the points-per-token ratio's lower bound is 0 (§7.3), so token counts convert to no positive share. **Revision 8 therefore removes attribution** (W7, W12, W23–W25). Revision 7 released a running child's reservation once its responses were 300 s old, so at 301 s it admitted a launch at 76 while 87 was still exposed (W25).
- **What the reserve covers.** The band between `suspend_at` and the provider limit (10 points by default) absorbs the error of admission *estimates*: a sample age above σ, a posting delay beyond the evidenced one, a single response, external use a little above its estimate. It does **not** cover an unbounded external consumer on the same account. If such a consumer spends past the reserve, the provider blocks mid-step; the hooks pause, the checkpoint holds, and the wake recovers (§8.5).
- **Parent work that fits is kept.** A reservation that refuses a launch never refuses the same work done by the parent when that fits (§7.4 rule 2): W12, W24 and W25 all admit it.

**A is never below the latest reading's upper bound v⁺(r)**, and no earlier reading lowers anything: the floor is the newest defensible consumption plus every reservation not shown included. Revision 4's anchored bound took the minimum over whole anchor terms, so an older reading could undercut the latest one whenever external use went unobserved (W18). E and the single-response bound are **admission estimates**: one that falls short makes admission less cautious by what the reserve absorbs, and can never stop work. Neither enters an early-pause proof or a clearance.

**Example (W12).** A child reserved [0, 12] five-hour points. Exact fixture readings: 60.0, received just before its launch, and 71.0 now, with the parent idle and the external-use estimate 0. The child is still running, and its own reported usage converts to 11 points. **No attribution:** the reading may hold another consumer's spend and not yet the child's, so rem = 12 and A = 71 + 12 = 83. A four-point launch has P⁺ = 87 ≥ 79.5 and is refused; the same work done by the parent, 87 < 89.5, is admitted. Revision 7 attributed the rise to the child (A = 72) and admitted the launch at 76. **W23, W24 and W25** are the same readings with no usage evidence, with the child's spend not yet posted at 120 s, and at 301 s: the reservation stays whole in all of them.

**Example (W18).** Readings 60 (dated, before the parent's last step) and 78 now; one point of own work since 60, ended and included in 78; **no idle measurement**, so external use is unobserved and its estimate is 0; an older estimate of 61 is on record. A = v⁺(78) + 0 = 79, so a four-point launch has P⁺ = 83 ≥ 79.5 and does not fit below `drain_at`: the launch is refused, and the same work done by the parent (83 < 89.5) is admitted. The older 61 never enters: Revision 4's minimum over anchors gave 61 + 1 = 62, and admitted the child across the 80 % boundary.

**Sources of uncertainty, and the bound each one widens.**

| Source | Effect | Where it enters |
|---|---|---|
| Rounding and truncation | The precision interval of the reading | v⁻ and v⁺ |
| The sampling interval | Overlapping items count fully in C⁺ and not at all in C⁻; an earlier reading lowers only an overlapping item's remaining share, never the floor v⁺(r) | Inclusion rule; A |
| Sample age of undated readings | Taken as at most σ, an admission-only Assumption | a = b − σ |
| Posting delay | Taken as at most λ, an admission-only Assumption | Inclusion rule |
| Rolling decay | Usage leaves the window and lowers it | decay⁺ in C⁻; no proof without a decay bound |
| External traffic on the same account | Raises the account-wide value without own work. Unobserved, its estimate is 0; it is why no rise is ever attributed to an own item (§7.2) | E, an estimate, in admission only. It also prevents measured deltas from giving lower bounds (§7.3). |
| Single-response cost | One model response between hooks has no declared bound | The class table's `response` entry, an estimate (rule 5b) |
| Historical samples | Earlier steps may have been cheaper or dearer: context grows, caches expire, compaction shrinks | Upper bounds only (§7.3) |

### 7.3 Step costs and their bounds

A candidate step *s* has, for each governing window *w*, a cost interval **[c⁻, c⁺]** in points of *w*. A five-hour point and a weekly point are different quantities: the same step can cost 3 five-hour points and 0.1 weekly points.

| Basis | Upper bound c⁺ | Lower bound c⁻ |
|---|---|---|
| `bound`: a declared maximum. It comes from the skill's table for step classes, the agent's declaration, a setting of yours, or a fixture. | b | **0**. Indivisibility supplies no minimum: an indivisible step with a 2-point maximum can cost 0.2 points. |
| `exact`: a two-sided cost from a fixture, or from your setting `cost.exact.<class>.<window>` | u | l > 0 |
| `measured`: at least 2 completed steps of the same class, each bracketed by readings of *w* (undated ones placed with σ), with no other own work in between | (max Δv + 1.5) for int precision, times the context-growth allowance (1.5 by default): 2.25, 3.75, 5.25 … On a rolling window Δv can understate a step by the usage that aged out meanwhile, so this is an admission estimate, never a bound for a proof. | **0.** History never gives a lower bound: compaction, caching and external traffic can each make a later step cheaper than every earlier one. |
| `tokens`: the step's expected tokens times the points-per-token ratio of *w* from at least 2 measured pairs | the maximum ratio times the token upper bound | 0 |
| `converted`: a cost known on window *x*, carried to *w* by the ratio of paired deltas over shared intervals | the maximum ratio times the upper bound on *x* | 0 |
| none | ∞ | 0 |

- **Step classes.** The class table (`cost.bounds`, §11.9) gives each step class an upper bound per window kind: for example one model response 0.5 five-hour points, a focused test 0.5, one function and its test 3, a feature 12, a module refactor 20. Its defaults are deliberately generous, because an upper bound can only shorten or split a step, never stop one. Once two steps of a class are measured, the `measured` basis replaces the table for that class.
- **A faster own burn narrows admission at the same utilization.** Each measured Δv is larger when your own work burns the window faster, so the `measured` bounds of step classes and of child types rise. At the same reading, fewer steps fit, a launch reserves more, and fewer children fit below the launch threshold `drain_at` (§7.4 rule 2). W13 shows both effects: concurrency falls from two children to one, and a function-sized step is shortened. A faster burn never pauses work: only an upper bound grows.
- **Who can raise a lower bound.** Lower bounds come only from fixtures and from your settings. The agent can declare upper bounds, never lower ones, and never changes a setting (§10.2), so it cannot manufacture a reason to stop.
- **What this means in practice.** Without an `exact` basis, no live step has a positive lower bound. Even with one, a crossing proof needs a decay bound on a `rolling` or `unknown` window (§7.2). So live, the agent keeps taking bounded steps until a reading reaches `suspend_at`. That is the intended behaviour for your primary concern: the reserve between `suspend_at` and the provider limit protects the checkpoint, and is counted once (R5p-04). Fixtures exercise early pauses deterministically.

### 7.4 The decision rule

The agent names the requested step *s* and any smaller useful steps with it (`qm decide --step … --smaller …`, §7.7). Let *T* be `suspend_at`, *H* the provider's own limit on the window (100 points), *t′* the step's expected end, and ρ the rounding allowance of the window's reporting: 0.5 for integer readings, 0.5·10⁻ᵏ for *k* decimals, and 0 for an exact fixture reading.

For each governing window:
- **P⁻(s)** = C⁻(t′) + O⁻ + c⁻(s)
- **P⁺(s)** = A(t′) + c⁺(s), with the admission estimate A of §7.2, never below the latest reading's v⁺

A step *fits* when P⁺ < T − ρ on every governing window: the reported value stays below *T* under rounding or truncation. It *crosses* when P⁻ ≥ T on some governing window, which can only be shown by a dated fresh reading (§6.2). It is *safe from the limit* when P⁺ < H − ρ on every governing window: even at its maximum it cannot reach the provider's own block. A **launch** fits when its P⁺ < `drain_at` − ρ, because a child that would only be parked in the drain band is not worth starting.

| Order | Condition | Decision |
|---|---|---|
| 1 | **Suspend.** A provider-confirmed block on a governing window; or the latest **fresh or dated** reported value ≥ T of a current window instance, or a live undated one (the status line, received now); or C⁻ ≥ T. An **undated** value ≥ T whose window is not `fixed` makes the hook spawn a dated refresh at once. Tool calls stay admitted for at most 20 s while it runs; then:<br>• a dated reading of the same meter, or of a meter mapped to it, decides that meter;<br>• a refresh that answers without that meter, like your weekly status-line counterexample, leaves the undated value standing: **`suspend(last-known)`**, and its blocker waits as `no-dated-source` (§9.1);<br>• a failed refresh after a **live** undated value (the status line, received now) leaves `suspend(last-known)`, recorded with that reading's own class and sample interval, never as fresh evidence or a confirmed block.<br>A **stale** value ≥ T that an active task sees for the first time is rule 1b, not rule 1. Your active `override` (§10.2) lifts the threshold part only, never a provider block. A suspension at your shifted threshold records a **policy** blocker (`threshold`), never provider exhaustion (W19). | `suspend` (the hooks pause, §7.7) |
| 1b | **Recheck.** An **active** task's latest value ≥ T is **stale** (older than `stale_s`), not a provider-confirmed block, and its dated refresh failed or has not answered within 20 s | **`recheck-bounded`**: the smallest useful step safe from the limit against that stale value (P⁺ from A with its v⁺, rule 5), or tool by tool (rule 5b) when none is; a checkpoint before each tool call; the refresh retried with backoff 30, 60, 120 s. A fresh or dated reading ≥ T then suspends (rule 1); one below T returns to rules 2–5. A task **already paused** on a confirmed blocker never takes this path: it waits for affirmative clearance (§9.1, W17). (W16) |
| 2 | *s* fits | `admit s`. In drain: parent steps only. Launches also need reduced or normal, a reading that is not stale, and the launch fitting below `drain_at`. A launch that is not allowed is evaluated as the same work done by the parent. |
| 3 | A smaller useful step *s′* fits | `shorten → s′` |
| 4 | The smallest useful step crosses, **and** every crossing window has a dated, fresh, live, in-scope reading, with bounded decay, **and** each lower bound comes from an admissible basis (§7.3) | `early-pause`, recording the window, reading, sample interval, C, O, the step and its basis |
| 5 | Otherwise uncertain, and the smallest useful step *s*ₘᵢₙ is safe from the limit | `admit-bounded s_min`: take it, then measure again at its end. In drain, the hooks save a checkpoint before each of its tool calls. |
| 5b | Otherwise uncertain, and no named step is safe from the limit: its maximum is larger than the headroom to *H*, or it has no defensible maximum (`none`, c⁺ = ∞) | **`split`**: the hooks save a checkpoint now, with no model turn. The decision states the **step budget** X = H − ρ − A(t′) on the tightest window, and asks for a sub-step with an observable result and a bound of at most X; rule 2, 3 or 5 then applies to it. Where the work cannot be named smaller, or X ≤ 0, it proceeds **tool by tool**: the hooks admit one tool call at a time, each counted as one `response` item (its class bound is an estimate: nothing bounds one response), save a checkpoint before each, and refresh after each as often as the read or probe interval allows (§6.6). The split ends at the next dated reading, which decides afresh. |

- **Uncertainty never pauses.** Rounding, sampling intervals, staleness, unknown costs, external traffic and decay all widen the interval. A wider interval moves a step from rule 2 or 4 to rule 3, 5 or 5b, never into a pause. A 20-point maximum, or no maximum at all, is an upper bound: it shrinks or checkpoints the work, and never manufactures an early pause (W14, W15).
- **One model response is never assumed to fit the reserve.** A hook acts between tool calls, so it cannot split one response, and the cost of a single response is not bounded by anything the agent declares. Rule 5b therefore protects the work rather than predicting the spend: a checkpoint precedes every tool call. A provider limit met in the middle of a response loses at most that response, and the task continues from the last checkpoint, with later work marked unverified (§8.5).
- **A failed refresh is not quota evidence.** The reading keeps its class and sample and keeps aging; launches are deferred once it is stale; parent steps continue under rules 1b to 5b (W5, W16). A failed refresh never upgrades an old value to fresh proof of exhaustion, never suspends an active task by itself, and never clears a blocker that was already confirmed: that still needs affirmative clearance (§9.1, W17).
- **Policy is not provider exhaustion.** A suspension at a threshold you shifted, a reading above it, and an ambiguous Claude throttle (a `throttled` probe, or an unconfirmed `StopFailure` `rate_limit`) together prove only the policy blocker and at most a `suspected` one. `exhausted` needs provider-confirmed evidence (§6.5, §9.1); the policy blocker clears on your threshold or a later reading below it (W19).
- **Forecasts** (E over the time to reset) enter launch decisions and the wait schedule, never parent admission or a crossing proof.

### 7.5 Worked decisions

Integer readings unless stated (ρ = 0.5; an integer reading *v* gives [v − 0.5, v + 1)). Readings are dated and fresh, E = 0, *T* = 90, `drain_at` = 80 and *H* = 100. Rows that prove a crossing assume a `fixed` window, as fixtures declare; live, they also need a decay bound (§7.2). UT-ADMIT runs every row; E2E-A9-C/X runs W1–W5, W10, W11, W14 and W16.

| # | Situation | Computation | Decision | Evidence for a pause; what reopens it |
|---|---|---|---|---|
| W1 | **82 %**: a large step [0, 12], or exact [10, 10] in the fixture; a smaller useful step [0, 3] (one function and its focused test) | Large: P⁺ = 83 + 12 = 95, so it does not fit. Smaller: P⁺ = 83 + 3 = 86 < 89.5, so it fits. | **`shorten`** to the smaller step, which must produce a verifiable result. Drain band: no launches. | No pause. The next reading reassesses. |
| W2 | **89 %**: a focused test [0, 0.5], nothing in flight | P⁺ = 90 + 0.5 = 90.5 ≥ 89.5, so it does not fit. P⁻ = 88.5 + 0 < 90, so it does not cross. With exact fixture precision: 89.0 + 0.5 < 90, so it fits. | **`admit-bounded`** (rule 5), or `admit` at exact precision. The test runs in both cases. | No pause. After the test, a dated refresh: a reported value ≥ 90 suspends (W8); 89 continues with the next bounded step. |
| W3 | **89 %**: an indivisible step of **exactly** 2 points (`exact` [2, 2], from a fixture or your setting); no smaller useful step | P⁻ = 88.5 + 2 = 90.5 ≥ 90, so it crosses. The reading is dated, fresh and live; decay is bounded (the fixture's window is `fixed`); the basis is admissible. | **`early-pause`** (rule 4), recorded | **Evidence:** the reading with its sample interval and precision, the decay bound, the `exact` basis and its source, C and O, and the agent's record that no smaller step exists. **Reopens on:** a dated reading ≤ 88 (87.5 + 2 < 90), after decay of a rolling window or after the reset, when the step becomes uncertain and is admitted bounded; the reset itself; your raised `suspend_at`; your withdrawn `exact` basis. Rechecks on pokes, and every 10 to 30 min (§7.6). |
| W4 | **89 %**: an indivisible step with **only a 2-point upper bound** (`bound` [0, 2]) | P⁻ = 88.5 + 0 < 90: no crossing can be shown, because the step may cost 0.2 points. P⁺ = 92, so it does not fit. | **`admit-bounded`**: run it | No pause. After it, a dated refresh decides, as in W2. |
| W5 | **85 %**, a **cancellable 5-point reservation** (a `planned` launch: decided, its tool not yet called, §7.8), and the refresh 6 min later **fails** (connectivity). Parent's next step [0, 1]. | Drain band, so the reservation is cancelled: nothing started, so O drops by 5. The reading is now aging (t − b = 6 min). C⁺ = 86 + 1, for the parent's step since the reading ([0, 1], excluded). Then P⁺ = 87 + 0 + 1 = 88 < 89.5, so the step fits. P⁻ = 84.5 < 90. | **`admit`** the parent step. Launches are deferred, the refresh retries with backoff, and status shows the missing reading. | **No pause is justified.** A failed refresh is a connectivity failure, not exhaustion, and an outstanding reservation is not consumption. |
| W5b | As W5, but the 5 points are a **running child** | Drain band, so the child is parked (§7.8). Its reservation stays outstanding until quiescence is shown: P⁺ = 93, so the step does not fit; P⁻ = 84.5, so it does not cross. | **`admit-bounded`** parent step, if independent of the child (§7.8) | No pause. When the child stops with evidence, its cost moves to consumed (ambiguous: [0, 5] in C⁺ until a later dated reading). |
| W6 | **Finding 1**: five-hour 50 %, weekly 88 %; a step of [0, 3] five-hour and [0, 0.1] weekly | Five-hour P⁺ = 51 + 3 = 54; weekly P⁺ = 89 + 0.1 = 89.1 < 89.5 | **`admit`** | — |
| W7 | **88 % may already include a child** of [0, 3] (finished 10:05); a fresh probe sampled in [10:06:40, 10:07]; next step [0, 0.4]. A dated 85 was received before the child's launch; the idle rate is 0. | No posting delay has been observed on this account, so the child is not included, and no earlier reading reduces it: rem = 3. A = 89 + 3 = 92, so P⁺ = 92.4 ≥ 89.5 does not fit; P⁺ < 99.5 is safe from the limit. With a delay of at most 20 s observed on this account, λ_acct = 300 s, and at 10:06:40 the child ended only 100 s before: the same. | **`admit-bounded`** (rule 5): the step runs, then a dated refresh decides. No pause in any case. Revision 7 attributed 1.5 points to the child from the earlier 85 without its usage, and admitted at 89.4 with a 60 s lag setting. | — |
| W8 | A dated refresh reads **90** | Reported value ≥ T | **`suspend`**; the hooks pause | **Evidence:** the dated reading of a current window instance. **Reopens on:** affirmative clearance of that window (§9.1). |
| W9 | Exact fixture readings (ρ = 0) with exact steps: 89.5 and [0.5, 0.5]; 89.99 and [0.01, 0.01]; 89.98 and [0.01, 0.01] | P⁻ = 90.00 ≥ 90 for the first two; P⁺ = 89.99 < 90 for the third | **`early-pause`** for the first two if nothing smaller exists; **`admit`** for the third | As W3 |
| W10 | The task is complete at **40 %** | — | **`complete`**, accepted in any band (§7.7) | — |
| W11 | The task is complete at **92 %**: the reading arrives after the last verification passed | Rule 1 would suspend | **`complete`**: `PreToolUse` lets the one `qm task complete` call through, because its support is already recorded (§7.7); then `continue: false` | — |
| W12 | **A running child that may already be in the reading.** It reserved [0, 12]; exact fixture readings: 60.0 before its launch, 71.0 now; idle rate 0; the child's reported usage converts to 11 points. A second launch [0, 4] in the reduced band. | No attribution (§7.2): rem = 12, A = 71 + 12 = 83, and the launch has P⁺ = 87 ≥ 79.5. The same work by the parent: 87 < 89.5. | **Launch refused; the same work by the parent `admit`**. Revision 7 attributed the rise to the child (A = 72) and admitted the launch at 76. | — |
| W13 | **A faster own burn at the same 70 %** (reduced band), one child running. Slow session: the measured cost of this child type is [0, 2.25] (largest Δv 0), and of `implement-function` [0, 2.25]. Fast session: [0, 6.75] (largest Δv 3) and [0, 3.75] (largest Δv 1). | Second launch: slow P⁺ = 71 + 2.25 + 2.25 = 75.5 < 79.5; fast 71 + 6.75 + 6.75 = 84.5 ≥ 79.5, so the launch does not fit, and the same work done by the parent gives 84.5 < 89.5. At 85 % (drain), with nothing in flight: `implement-function` slow 86 + 2.25 = 88.25, fits; fast 86 + 3.75 = 89.75, does not fit, and a named smaller step (one helper, [0, 1.5]) gives 87.5. | Slow: **`admit`** a second child. Fast: **parent work only**, one child at a time, and at 85 % **`shorten`** to the helper. | No pause: only upper bounds grew. Reopens: each measured step updates the bounds. |
| W14 | **89 %, and the smallest proposed step has a 20-point maximum** ("implement the parser", class feature, [0, 20]); nothing smaller is named yet | P⁺ = 90 + 20 = 110 ≥ 99.5: not safe from the limit. P⁻ = 88.5: no crossing. | **`split`** (rule 5b): checkpoint saved; step budget X = H − ρ − A = 100 − 0.5 − 90 = 9.5. The agent names "write `parse_header()` and its test" ([0, 3]): P⁺ = 93 < 99.5, so `admit-bounded`. | No pause: a large maximum is not a lower bound. After the sub-step, a dated refresh decides as in W2. |
| W15 | **89 %, and the step has no defensible maximum** (explore an unfamiliar package of unknown size; basis `none`) | c⁺ = ∞: not safe from the limit; c⁻ = 0: no crossing | **`split`**: it proceeds tool by tool. Each `Read` or `Grep` call is admitted alone, followed by a checkpoint, and by a refresh when the interval allows. | No pause. A limit met mid-response loses at most that response (§8.5). |
| W16 | **An active task sees a stale 95 % for the first time, and the refresh fails.** The last dated probe showed `session` 95 % at 13:40; at 14:00, mid-task, a refresh fails (connectivity). | 95 ≥ T, but 20 min old: class stale, not a confirmed block. Safe from the limit against it: X = 100 − 0.5 − 96 = 3.5, so a focused test [0, 0.5] or a helper [0, 1.5] fits under H. | **`recheck-bounded`** (rule 1b): the agent takes that bounded useful step, with a checkpoint before each tool call, while the refresh retries at 30, 60, 120 s. A fresh row ≥ 90 then suspends; a fresh row below 90 resumes ordinary admission. It is **not** `exhausted` and supports no early pause. **Contrast:** a task already paused (W8, W17) stays paused through any failed recheck. | No pause from staleness alone. Revision 4 suspended here, on the stale value. |
| W18 | **The floor holds against an older estimate.** Readings 60 (dated) then 78 now; one own point since 60, included in 78; no idle measurement, so external use is unobserved; an older estimate of 61. A four-point launch, reduced band. | A = v⁺(78) = 79 (§7.2); P⁺ = 83 ≥ 79.5. Revision 4: min(79, 61 + 1) = 62, P⁺ = 66. | **Launch refused**; the same work by the parent: 83 < 89.5, **`admit`** | — |
| W19 | **A local threshold is not provider exhaustion.** You shifted `suspend_at` to 30; a dated reading shows 35; a Claude probe right after answers `rate limited` (throttled). | 35 ≥ 30: rule 1 at your policy threshold. The throttle is ambiguous: `throttled` class, no provider block named. | **`suspend`**, with a `threshold` blocker; the throttle is at most `suspected`. Nothing is recorded as `exhausted`. | **Reopens on:** your restored threshold, or a later reading below 30 (§9.1). No reset needed. |
| W20 | **Ordinary low-use concurrency.** 20 % (normal band); three independent subtasks, each a child of measured type [0, 2.25]; nothing else in flight; no reset in view. | Third launch: P⁺ = 21 + 3 × 2.25 = 27.75 < 79.5; every launch fits | **`admit`** all three children in parallel, without waiting for any reset | — |
| W21 | **The first read seven minutes after a reset, against the 300 s freshness rule.** A five-hour threshold blocker at 90; the window's forecast 14:00; the helper's reads at 14:02 to 14:05 fail (connectivity); at 14:07 a read shows that window's own newer instance (forecast 19:00) at 3 %; the parent idle since the block. | The value is reset-dated: sampled in [14:00, 14:07], so *a* = 14:00 and its age bound is 7 min > `fresh_s`: it is `aging`, not fresh. One freshness rule applies to every dated value (§6.1), and only a fresh value clears (§6.2, §9.1). Adding "what could have been spent since 14:00" would need the external-use estimate E, which is admission-only (§7.2). | **Does not clear.** Status: `waiting(no-dated-source: reset passed unread)` with the manual check "check Codex's `/status`; if the five-hour value is below 90, run `qm resume`"; it clears automatically at the 19:00 rollover read by 19:05. **Contrast:** had the 14:02 read succeeded (age ≤ 2 min), it would clear: A = 3 + 1 = 4 < 89.5. Revision 6 cleared the 14:07 read by adding E. | Reopens on a fresh reset-dated read of the next instance, or your `qm resume` |
| W22 | **Which blocker is which.** (a) Our **threshold** suspension on the five-hour window (its reading reached T; no provider block), with the weekly window at 40 % and never blocking; (b) a weekly threshold block at 92 %; (c) a **provider exhaustion**: `usageLimitExceeded`, with `rateLimitReachedType: rate_limit_reached` on bucket `codex`, while the five-hour window reads 100 % and the weekly 40 %; (c′) the same without any flag set. | (a) The blocker is our own and names its meter; the weekly window never blocked, so it needs no new evidence and is evaluated as at admission (§9.1). (b) Only the weekly window's own newer instance dates it. (c) A flag-raised incident: no read can show the flag current, and the provider names a bucket, never a window (§6.3). (c′) No flag: every governing window must show its own newer instance. | (a) Clears at the five-hour window's own rollover, read fresh. (b) Waits for the weekly rollover; within its instance, the manual check. **A five-hour reset never clears it.** (c) **Manual, that incident only**: "a provider limit on bucket `codex`: check `/status`; when it lets you work, run `qm resume`"; no reset of either window clears it automatically, so a weekly blocker survives an unrelated five-hour reset. (c′) Clears only when both windows have rolled, read fresh; until then "an unidentified hard limit". Revision 7 let (c) clear after both rollovers on a flag read clear twice, which a pre-block cache can produce. | — |
| W23 | **Shared quota, the reservation intact.** At 60 a 12-point child is admitted; an external consumer then spends 11 while the child spends 0; the reading is now 71; the child reports no usage (u = 0). A four-point launch, reduced band. | No attribution without the child's own usage: rem = 12. A = 71 + 12 = 83; P⁺ = 87 ≥ 79.5. | **Launch refused** at the 80-point launch cutoff; the same work by the parent, 87 < 89.5, **`admit`**. Revision 5 attributed the rise to the child (A = 72, P⁺ = 76) and admitted the launch. | — |
| W24 | **Shared quota, the child's spend not yet in the reading.** At 60 a 12-point child is admitted. It spends 11 points in responses that ended 2 min before the next reading was sampled, while another consumer independently spends 11; the reading is now 71. A four-point launch, reduced band; a parent step [0, 3]. | The running child's reservation counts whole: rem = 12, A = 83. The launch: P⁺ = 87 ≥ 79.5. The parent step: P⁺ = 86 < 89.5. (In truth 71 holds the external 11; the child's 11 is still to post: 82 spent and 1 point outstanding, 83 as A says.) | **Launch refused; the same work by the parent `admit`; the parent step `admit`.** | — |
| W25 | **The same at 301 seconds.** As W24, but the child's responses ended 301 s before the reading was sampled, and posting this time takes six minutes; the reading is 71, all of it another consumer's. | Revision 7 took the 300 s default as inclusion: att = 11, A = 72, P⁺ = 76, and admitted the launch while 87 was exposed. Revision 8: the running child counts whole, rem = 12, A = 83, P⁺ = 87. Had the child ended at that time, it would be included only under a delay observed on this account; with none observed, it still counts whole; with six-minute delays observed, λ_acct = 18 min. | **Launch refused** in every variant; the same work by the parent, 87 < 89.5, **`admit`**. | — |
| W17 | **A confirmed block and a failed recheck.** Codex reported `usageLimitExceeded` at 13:40 (`exhausted`); the helper's recheck at 15:02 fails (connectivity). | — | The blocker **stays `exhausted`**. The failure neither clears nor confirms anything. | **Reopens on:** the clearance of §9.1 for that incident. A block reported with `usageLimitExceeded` and no flag clears at every governing window's own newer instance in a fresh read; a flag-raised one is manual for that incident (§6.3). |

### 7.6 Reassessing an early pause

An early pause records blockers of kind `projection` (§9.1). Its cause can clear without a reset, so the owner rechecks when the cause can have cleared:

| Poke | From |
|---|---|
| A child finished, was reconciled, or a reservation was released | `SubagentStop`, `qm child reconcile`, launch release (§7.8) |
| A new dated reading was stored | Any hook or `qm` refresh |
| A threshold or cost setting changed | `qm settings set` |
| You asked | `qm wake recheck` |

- **Latency.**
  - The helper sleeps in chunks of at most 30 s and rechecks within 30 s of a poke.
  - The Claude tick owner rechecks at its next fire: every 10 min, late by the same jitter of up to 5 min (C12), so at most 15 min.
  - Without pokes, early-pause wakes recheck every 10 min, backing off to 30 min while results stay unchanged. They never wait only for the reset.
- **What is rechecked.** The smallest authorized pending step in the checkpoint's `next_actions` (each with its per-window interval), not only the step that was rejected. The wake is eligible as soon as rule 2, 3, 5 or 5b would admit or split that step and every other blocker is cleared.
- **Probe limits** still apply (Claude: 120 s), and no recheck costs a model turn.

### 7.7 Useful steps, the productivity test and legitimate stops

**A bounded useful step** has four properties:
1. It advances the recorded objective.
2. It has a cost upper bound for every governing window, declared or from the class table, and a budget of tool calls.
3. It produces an **observable result** that the hooks record: a workspace change (an edit, or a changed workspace fingerprint after a command), a verification command with its exit status (test, build, lint, type check, run), or a child's saved result.
4. It ends at a **practical checkpoint**: no tool of the step is in flight, its result is recorded, and the checkpoint names the next action, so a continuation never repeats it.

**What the task asks for, recorded before any work (D36, D37).** Only a prompt of yours opens a task. When it does, `UserPromptSubmit` records, from your prompt alone and before the agent acts, an **obligation record**: the objective's kind, its parts, and a **role** for every path and command the prompt names. Code spans in backticks are kept as names, never as wording. The text is split into segments at `.`, `!`, `?`, `;`, `,`, line breaks, "and" and "then", and each segment's leads are stripped, repeatedly: "please", "can/could/would/will you", "kindly", "now", "also", "first", "then", "and".

**Roles of named items.** Each named path or command gets exactly one role, from the words around it in its own segment; the first rule that applies decides:

| Role | Recognized when the segment… | Obligation | Example |
|---|---|---|---|
| **prohibited** | says the item must not change: "without editing/changing/touching", "leave … untouched/as is/alone", "don't/do not edit/change/modify/touch", "read-only", "keep … unchanged" | No workspace change to it, by any tool or command, for the life of the task. A change is denied at `PreToolUse` where the tool's path is known, and fails completion otherwise. | "Review `src/parser.py` without editing it" |
| **expected output** | asks for it to be created or produced: "create", "write", "generate", "produce", "save … to", "output … in" | It exists and changed after the task began | "create the file `notes/x.txt` …" |
| **editable** | starts with a change verb (the list below) and names it, or names it after "in", "to" or "of" in such a segment | It may change; it must change only if the part names no other result | "fix the parser in `src/parser.py`" |
| **done-check** | "so that … passes", "until … passes", "make … pass", or a runner in a change segment | Exit 0 after the last workspace change | "so that `pytest` passes" |
| **report command** | asks to run it and report or explain its result: "run … and report/tell me/list/summarize", "why does … fail", "what does … print/output", "check whether …" | It ran after the last workspace change; **its exit status, pass or fail, is the report**: a failing run is a valid result, never a failed completion | "Run `pytest` and report failures"; "Why does `make test` fail?" |
| **input** | any other mention | Read freely; editing it is allowed only when the same task makes it editable | "using the data in `fixtures/a.json`" |

**The objective's kind and its parts.** Every segment that starts with a change verb in any form (implement, add, create, write, fix, repair, change, update, modify, edit, refactor, rename, move, remove, delete, replace, migrate, port, convert, build, make, generate, install, configure, upgrade, finish, complete, continue, set up, clean up, rewrite, improve, debug, document, extend, resolve, address, handle, integrate, optimize, adjust, enable, disable, support, wire) is a **part** P-n, with the items its segment names. Every other segment gets its own kind, the first row that applies to that segment; the task's **kind** for the table below is `change` when any part exists, else the first that applies, and every segment keeps its own criterion (mixed objectives, below):

| Kind | Recognized when | Completes by |
|---|---|---|
| `change` | At least one part | The `change` completion below |
| `review` | No part, and a segment starts with review, audit, inspect, critique, assess or evaluate | An answer, with no change to any prohibited path; a review that edits a prohibited file fails it |
| `diagnose` | No part, and a report command phrased as "why does … fail/break/hang", or a segment starting with diagnose, investigate, find out, figure out or explain why | An answer, after each report command ran on the unchanged workspace; a failing result is the expected evidence |
| `verify` | No part, and a segment starts with run, test, check, lint, benchmark, profile or reproduce | Each report command ran after the last change; pass or fail is the report |
| `question` | No part, and the prompt asks: it ends with "?", or a segment starts with what, how, where, which, who, when, is, are, does, do, did, should, explain, describe, summarize, list, show or compare | `--kind answer` |
| `other` | Anything else | `--kind answer` |

**Mixed objectives keep every part, and each part keeps its own evidence.** Kinds are recorded **per segment**, not once per prompt: "Fix A and review B" records a `change` part for A and a `review` part for B; "Fix the parser and run `pytest` and report failures" records a change part and a report command. The task completes only when **each** part meets its own criterion: the change part its result, its own check and no regression; the review part an answer that addresses B (`qm task complete --review P-2 "<summary>"`); the report command its run after the last change, reported as it came out; an already-correct part its check on the starting state. No global rule of one part overrides another: a failure the report command is asked to report is that part's result, and a test failing at the baseline does not block a fix to something else, unless you named the whole suite as the check (UT-ROLES). A completion that satisfies one part leaves the others open.

**A change escalates only where it may.** A workspace change in a `review`, `diagnose`, `verify`, `question` or `other` task never completes as an answer: the task then completes under the `change` rules, unless the change touched a prohibited path, which is a recorded violation that no ending can accept. A change made **only** by a report command's own run (coverage files, caches, logs) is attributed to that command (below) and is not a change.

**Later instructions of yours revise the obligations.** A later prompt of yours in the same session (classified as yours by §10.3's ownership rule; never a tick, our nudge, a prompt of ambiguous provenance, a child's report or a cross-session message) is parsed the same way and applied as a **revision**, logged with its prompt digest in the instruction log (§8.3):
- a prohibition ("leave `A` untouched") makes `A` prohibited and **retires** every obligation to edit, create or check `A`; a part whose only items are now prohibited is retired;
- **replacement needs clear intent.** "only", "instead", "just" or "rather" replaces the objective only when it scopes **your request itself**: as the first word of a segment after the leads ("only review `B`", "instead, rename it", "just fix the typo"), or directly before a request verb ("and only review `B`"). Then every unmet part or output that the new prompt does not restate is retired, and the new prompt's parts and outputs are added. "Leave `A` untouched and only review `B`" retires the edit of `A` and makes the task a `review` of `B`. The same word **inside a description** replaces nothing: "also add a test that only accepts valid input" is an addition, and every earlier obligation stays. When intent is unclear, nothing is retired: the prompt adds, and the agent may ask one specific question (Revision 5 treated any "only" as a replacement);
- "also", "and then", or a new part without "only" **adds** obligations;
- a prompt with no named item and no part, such as "thanks" or "looks good", changes nothing.

Retired obligations stay in the record, marked with the revision that retired them, so status and the hand-over show what you withdrew. **The agent can never revise them:** its own `qm` calls can add declared deliverables and checks (below) and nothing else, and its own `qm control pause` is still a yield (D36). A classifier that took a question for a change request costs one specific question at most: the agent asks whether you want the change made ("implement it now | answer only"), which is an accepted ending; the opposite error is K37, and you can extend the verb list (`stop.change_verbs`).

**Declared deliverables.** `qm task begin --deliverable <path|glob> --done-check "<command>"`, accepted until the task's first workspace change, adds obligations only: a declared done-check never replaces a prompt-named one or the whole-suite run, and must be a recognized runner, not `true`, `echo` or a script of the agent's own. A declared deliverable can never make a prohibited path editable.

**Next actions serve obligations.** Each recorded next action names the part, output or check it serves (`qm step end --next … --for <P-n|path|check>`). One that serves an unmet, unretired prompt obligation cannot be dropped, and no next action can be re-linked to depend on a step after that step has failed.

**A workspace change** is a change of tracked or untracked, not ignored, content made by an edit tool or by a command that is not a classified verification. What a verification command writes, such as coverage data, reports and logs, is attributed to that check: it is not progress, and it is not a change of a `question` or `other` task.

**The productivity test**, applied by `Stop` at every turn end of an open task. The turn may end only with one of these accepted endings:

| Ending | Accepted when |
|---|---|
| **Completion** | `qm task complete` is recorded this turn, and its support matches the kind:<br>• **`change`, judged per requested part.** Each unretired part P-n meets **its own** criterion, and the task completes when every part does:<br>&nbsp;&nbsp;– **its result**: a workspace change linked to it (`--for P-n`) that touches its editable or output items when it names any; every expected output exists and changed;<br>&nbsp;&nbsp;– **its check, after the last workspace change**: the part's prompt-named done-check exited 0; with none named, a test **shown to exercise that part**: it failed before the part's change and passes after the last change, a fail→pass transition taken from the task's own recorded runs (a failing run on a fingerprint before the part's first non-test change, then a passing run) or from `qm task baseline --tests <files>` on a clean starting commit. A name, path or `-k` expression containing the part's key terms only selects candidates: a test called `test_retry_backoff` that also passes on code without exponential delay shows nothing (Revision 7 accepted the name);<br>&nbsp;&nbsp;– **no regression**: a **whole-suite run** after the last change (a recognized runner with no narrowing argument: `pytest`, `python -m unittest discover`, `npm test`, `cargo test`, `go test ./...`, `make test`) in which **every failing test is pre-existing**: it also failed in a **baseline** run of the same runner on the task's starting state, identified by its fingerprint (§8.2). **The baseline is taken before the first workspace change:** any recognized whole-suite run on the starting fingerprint is recorded as it, the context at task open asks for one, and `qm task baseline` runs it in place while nothing has changed. **After a change, the starting state can be rebuilt only from a clean starting commit:** the snapshot keeps digests, not contents, and overwritten unstaged or untracked bytes are in neither the worktree, `HEAD` nor Git's object store, so `qm task baseline` then refuses. A failure with no baseline is reported as **pre-existing: unverified**, listed in the completion and shown first in status, and never excused as shown pre-existing. A test that exercises a part is never excused: that part's own check must pass;<br>&nbsp;&nbsp;– **an explicit requirement stays explicit**: a prompt-named done-check that is the whole suite ("make the whole suite pass", "so that `pytest` passes") must exit 0, pre-existing failures included; the regression rule never relaxes a check you named;<br>&nbsp;&nbsp;– **a report command reports**: it ran after the last workspace change, and a completion that states its result (`--report <failing tests>`) lists exactly the failures that run reported, where the runner's summary is recognized (pytest, unittest, `cargo test`, `go test`, `npm test` with jest); otherwise the run's exit status is the report.<br>The whole-suite run is **necessary, never sufficient**: a partial edit plus a green legacy suite leaves a part without its result, so the task stays open. No prohibited path changed. Every open next action is done, or dropped with a reason (`superseded`, `not-needed`), except one serving an unmet prompt obligation. `--unverifiable <class>` replaces the whole-suite run only with a recorded failed attempt of that run.<br>**Worked case: "Fix A, then run `pytest` and report remaining failures."** One part (fix A) and a report command. The agent runs `pytest` first: `test_b` fails on the starting fingerprint, the baseline. It fixes A; `test_a_parse` passes; `pytest` after the last change fails only `test_b`. `qm task complete --for P-1 --report test_b` is accepted: the part has its result and its specific check, the only failure is pre-existing, and the report matches the run. Revision 6 demanded a green whole suite because no done-check was named, so this request could never complete. Had the fix broken `test_c`, which passed at the baseline, completion is refused as a regression. Had the agent edited before any baseline, from a start with an untracked file it then overwrote, no baseline can be rebuilt: `test_b` is reported "pre-existing: unverified", and the completion says so. "Fix A and make the whole suite pass" still needs `test_b` fixed too, or a classified block.<br>• **`change`, a part already correct:** `--no-change-needed P-n --evidence <check>` settles **that part**, alone or beside other parts' results. It is accepted when the part's **prompt-named** done-check or test passed **on the task's starting fingerprint**, before any workspace change, and passed again after the last workspace change if another part changed the workspace since. **A part whose prompt names no check is never settled as already correct by a test alone:** no fail→pass transition can exist for code that did not change, and a name match shows nothing, so the agent asks you one specific question ("P-1 looks already done: accept it \| implement and demonstrate it"), an accepted ending. A whole-suite run alone never shows that a named feature already exists. No expected output of that part may be missing. "Fix the failing test" where the named test already passes completes this way; "Implement exponential backoff" with no named check either gets a test that fails before the change and passes after it, or your answer to that question. **Beside a separate edit:** "Fix the failing `test_retry` and add a `--verbose` flag": `test_retry` already passes at the start, so P-1 is `no-change-needed` with that run as evidence; P-2 gets its edit and its own check; after that edit `test_retry` passes again, and the task completes. Revision 6 accepted `no-change-needed` only when nothing at all had changed since the task began, so this task could not complete.<br>• **`change`, documentation only:** when every part's items are documentation (`*.md`, `*.rst`, `*.txt`, `docs/**`, docstrings by an edit confined to them), the parts' results and expected outputs are required, a prompt-named check must pass, and the whole-suite run is not required: no code changed.<br>• **`review`**, **`diagnose`**: `--kind answer`, no prohibited path changed, and for `diagnose` every report command ran on the unchanged workspace; pass or fail.<br>• **`verify`**: every report command, or else a whole-suite run, ran after the last workspace change; its exit status is the report.<br>• **`question`**, **`other`**: `--kind answer`, with no workspace change since the task began.<br>Genuine completion is accepted at any utilization (W10, W11). |
| **Quota pause** | A `suspend` or `early-pause` recorded by the hooks this turn |
| **Blocked** | `qm task yield --reason blocked --evidence <step> --blocks <deliverable>…`, where:<br>• the step failed with a classified cause: a missing dependency, a blocked network, a denied permission (`PostToolUseFailure`, `permission_denials`), a needed credential, or an unavailable external service;<br>• every open next action depends on that step, by links recorded before it failed (`qm step end --next … --after <step>`);<br>• every unmet deliverable is listed in `--blocks`;<br>• for each listed deliverable, its done-check, or the whole-suite run, ran after the last change and failed with that same cause.<br>Independent work left over means the task stays open. |
| **A specific question** | `qm task yield --reason operator-input --decision "<decision>"` with either `--options "<A>\|<B>"` (two or more) or `--missing "<input>"`, and the last assistant message asks it. Questions about whether to continue, proceed or wait for quota are rejected. While independent next actions remain, the question is saved as Q-n and the agent continues them; Q-n is asked when nothing else can proceed. |
| **Approval pending** | Recorded by the hooks (§10.5) |
| **Operator** | Your pause, stop, takeover or deadline (§10), from exactly three sources: your terminal; a typed control line (`qm: pause`); or a **stop request** of yours, which the hook itself recognized in that turn's own prompt (below). An agent's `qm control pause` or `stop` in any other turn, including a turn whose prompt was "implement this feature", is a yield, and the productivity test applies to it. |
| **Native owner** | A Codex goal owns continuation of this thread (D15) |
| **Blocked by a child** | Every pending next action overlaps an unresolved child (§7.8). The hooks hold the task with a `child` blocker and arm a wake, which the child's reconciliation pokes (§9.1). |

**Your stop request** (D36). Only a prompt whose whole text, stripped of whitespace, case and trailing punctuation, is one of these phrases, with an optional "please" before it or "for now" after it: *stop, pause, cancel, halt, wait, hold on, stop here, stop now, stop working, stop working on this, pause the task, cancel the task, don't continue, do not continue, that's enough, that's all*. The hook itself pauses the task (`paused_by_operator`, resumable; a typed `qm: stop` remains the terminal stop) and records your intent for that turn, so the agent's acknowledgement ends the turn as yours. **Around a quote of our text** (§10.3 rule 3), the quote is set aside and the same test applies to each sentence of your own words: "Stop. You said: [qm-nudge …] …" is a stop request. Nothing else is a stop request. "Fix it and stop", "stop me if this is wrong" and "implement this feature" are not, with or without a quote.

**These fail the test** and are nudged, whatever the band (UT-PROGRESS, E2E-PREMATURE-C/X):
- a status message; a checkpoint alone (`qm checkpoint` or `qm step end` without a new observable result); a generic question;
- an untouched coding task marked `--kind answer`: the kind is `change`, and `no-change-needed` needs each settled part's check to have passed on the starting state;
- an unrelated green test after a partial edit: the done-check did not pass after the last change, or the run was narrowed;
- a green legacy suite after a partial edit of a multi-part task: a part has no result, so the whole-suite run alone is not completion;
- a failure excused as pre-existing with no baseline run showing it, or a test that passed at the baseline and fails after the last change (a regression);
- a `--report` that differs from the failures the run reported;
- a test that matches a part only by its name or path, with no fail→pass transition across the part's change; a part "already correct" with no prompt-named check, settled without your answer;
- any ending after a change to a prohibited path;
- a `blocked` yield while independent work remains, with an unmet deliverable it does not list, or whose deliverables' checks did not fail with its cause;
- a done-check the agent declared, such as an unrelated test, standing in for the prompt's check or the whole-suite run;
- the agent's own pause in a turn whose prompt was an ordinary task.

Investigation without a result (reading files, listing, searching) is useful within a turn, but it is not an ending. These remain accepted: a read-only review ("Review `src/parser.py` without editing it"); a diagnosis with its failing evidence ("Why does `make test` fail?"); a report of failures ("Run `pytest` and report failures"); a verified fix with an accurate report of an unrelated pre-existing failure ("Fix A, then run `pytest` and report remaining failures"); an already-correct part beside a separate requested edit; a read-only answer to a `question` or `other` prompt; already-correct code (`no-change-needed`); documentation-only work; a genuine request for missing input; and completion at any utilization.

**The `Stop` rule.**
1. **An accepted ending:** the turn ends. Interrupts end it as well: Codex `Interrupt`; Claude does not fire `Stop` then (C5).
2. **Otherwise, if §7.4 would `admit`, `shorten`, `admit-bounded`, `recheck-bounded` or `split` the next action**, `Stop` **nudges**. Under `recheck-bounded` (a first stale high reading, rule 1b) the same productivity test applies: the turn cannot end quietly on the stale value, because it is no quota pause; only an accepted ending, or a fresh or dated reading that suspends, ends it. The nudge says: "[qm-nudge T <nonce>] Authorized work remains and a bounded step is admitted: next action N-3 (<basis>). Take it now; end the turn only with a recorded completion, a specific question or a classified block." It names what failed by its record id, for example "check C-2 has not passed since your last edit", and the agent reads the details with `qm status`. It never quotes a path, a command or a change verb, so even a continuation misread as yours revises no obligation (§10.3).
   - It applies whatever happened earlier in the turn: a turn that made progress and then stopped mid-task is nudged as well.
   - With no next action recorded, as after a checkpoint the hooks saved from the ledger, the nudge asks the agent to record one (`qm step end --next …`) and take it.
   - A launch that is not allowed is named as the same work done by the parent (§7.4 rule 2).
3. **Bound.** A stall is a run of consecutive turns without a **new** observable result. Each turn of a stall is nudged, up to `stop.max_nudges` (3) nudges per stall. Only these renew the budget (D38):
   - a workspace fingerprint not seen before in this task. The fingerprint covers content, not modification times, and leaves out what verification commands write (§8.2): returning to an earlier state, rewriting a file with the same content, touching it, or a check's own artifacts are not new;
   - a verification command, by its normalized command line and directory, not yet run on the current fingerprint; at most `stop.check_renewals` (2) such renewals per fingerprint;
   - a child result whose digest was not seen before.
   
   Repeating an identical check on an unchanged workspace renews nothing, so a loop of "run the same test, stop" ends after three nudges. After the third nudge without a new result, the turn may end. It is recorded as `stopped_without_progress` and shown first in status. No wake is armed, because this is not a quota pause. Claude's own cap is 8 consecutive continuations, reset by each tool call (C7).
4. **The nudge's continuation.** On Claude, `decision: block` continues without a new prompt (C5). On Codex it creates a continuation prompt that "acts as a new user prompt" (X11). **Who sent a prompt is decided by the one prompt-ownership rule of §10.3, here as everywhere:** `Stop` records a fresh random nonce with each nudge; a prompt is **ours** only with a valid unused nonce of this session (then marked used); it is **ambiguous and inert** when it holds nothing but a nudge text we emitted, without a valid nonce and session (missing, used, another session's, or no session id): it then supersedes, revises and logs nothing; every other prompt is **yours**: a genuine instruction that begins with `[qm-nudge` in other words, and your own words around a quoted nudge, a stop request among them. **The nudge text revises nothing**: it names the next action by its record id ("next action N-3"), never by a change verb or a path, so even a misread continuation adds no obligation. Revision 4 treated any prompt with the prefix as ours; Revision 6 still treated an unclassifiable Codex continuation as yours.
   - **Codex nudges outside a dispatched continuation whether or not F-X6a passes.** F-X6a shows whether Codex delivers the whole nudge, nonce included; where it does not, the continuation still carries our text and is ambiguous and inert by the same rule, never your instruction.
   - **Inside a dispatched continuation**, a prompt with the valid nonce is ours, never a takeover (§9.5). Until F-X6a passes, Codex dispatch turns are not nudged at all: a restored but idle continuation holds at its stage timeout instead.
5. **If rule 4 or 1 applies** (an early pause or suspension), the hooks pause at this `Stop` themselves, and the turn ends.

**Pausing without an extra model turn.** At suspension, or a proven early pause, the hook that observes it performs the pause from the ledger. It saves the last agent checkpoint plus what the hooks recorded since: tool events, files changed, children, later instructions. It arms the wake when recovery is qualified and spawns the owner.
- **Claude:** a synchronous `PostToolUse` returns `continue: false`; a `PreToolUse` that denies at suspension also returns `continue: false`, because no `PostToolUse` follows a denied call (C7). `Stop` allows the end.
- **Codex:** `PreToolUse` denies every further tool with the reason, because `continue: false` is unsupported there (X11), except `close_agent` and `wait_agent` for the task's recorded children, so the parent can close them (§7.8). `Stop` returns `continue: false`. For a turn running on the daemon, the controller may also call `turn/interrupt` (X5).
- **Completing at suspension.** `PreToolUse` still lets one `qm task complete` or `qm task yield` call through when its support is already recorded, so a finished task completes rather than pauses (W11). `continue: false` follows.
- `qm pause` remains available for an agent that wants to leave a richer note. It is never required.

**No repeated bookkeeping turns.** Context is injected only at session start, on band changes and on continuations. The hooks capture checkpoints themselves, and `Stop` nudges at most three times per stall. The pause needs no model turn, and the restore is one command whose receipt the hook reads.

### 7.8 Children (R5p-05)

**Reservations.** Every reservation R is written under the task lock, and admitted by §7.4 with every existing reservation counted. It is created or re-opened in three ways:
- `qm decide --launch` creates R as **`planned`**: the launch is decided, but its tool is not yet called. It is cancellable at once, and lapses at the end of the turn.
- `PreToolUse` on a launch (`Agent|Task` on Claude; `spawn_agent|Agent` on Codex, X15) moves a planned R, or a new one, to **`launching`**.
- `PreToolUse` on a **resume** of a known child re-opens its R as `running`, with its declared bound again. A resume is `SendMessage` to the child's id or name on Claude (C18), or `send_input` or `resume_agent` on Codex (X15). Each can restart a finished child without a new launch.

R holds the call's `tool_use_id`, the agent type, background or foreground, a per-window interval [0, b], the declared scope, and whether the child is confined. The scope comes from `qm decide --launch --scope "<globs>"`, otherwise "everything". `--scope none` declares an empty scope, for a read-only agent type such as `Explore`. It narrows only the declared-scope denials; it is never a possible write set. Simultaneous launches are serialized by the task lock (C7).

| Evidence | Correlation | Effect |
|---|---|---|
| Claude `PostToolUse(Agent)` of R's `tool_use_id`, carrying `agentId` (C18). It arrives at launch for a background child (`status: "async_launched"`), and at completion for a foreground child. | **Exact** | R is bound to that agent id |
| Codex `PostToolUse(spawn_agent)` of R's `tool_use_id`, whose output carries the new agent's id (Assumption F-X7) | Exact, once F-X7 passes | R is bound |
| `SubagentStart(agent_id, agent_type)` for an id already bound. `SubagentStart` carries no `tool_use_id`, and also fires on resumes and for agent-team teammates (C18, X10). | — | A resume of that child: R re-opened |
| `SubagentStart` for an unknown id | **Candidate** | Linked to the set of `launching` reservations of the same type, carrying the union of their scopes and the largest of their costs. It stays a candidate until a launch result names it. **Elimination never binds:** an unrelated worker of the same type, such as an agent-team teammate whose `SubagentStart` fires on each message it handles (C18), would otherwise be bound to a launch it does not belong to. With no such reservation, or once every launching reservation of that type is bound exactly, it is an **untracked worker**: its spend is reserved at once with `children.untracked_bound`, so admission stays cautious, but no launch of the task claims it, so it blocks neither the parent's tools nor dispatch. Its results are unattributed (below). You can release one you know is unrelated from your terminal (`qm child release <id>`). |
| Claude `PostToolUseFailure` of R's `tool_use_id`. Claude `PostToolBatch` listing R's `tool_use_id` resolved without an `agentId`: a permission denial, or another hook's deny, fires `PreToolUse` but no `PostToolUseFailure` (C18). Codex `PostToolUse(spawn_agent)` with an error, or the call's item in a complete `thread/items/list` ended without a child. | Exact failure | R is released. Its interval moves to consumed, as ambiguous [0, b], until a later dated reading. |
| `SubagentStop(agent_id)` with its result saved, and no further tool event of that agent for 30 s. The result is `last_assistant_message`, `SubagentHandback`'s `tool_input.message`, or the foreground `content`. On Claude, also nothing the child started still listed in `background_tasks`, because Claude may resume the child when such a task ends. On Codex, the child thread not `active` when the app-server is reachable. | Quiescence | R becomes `finished`: its cost moves to consumed, and the wake is poked |
| The parent's writer instance proven dead, with a clean process scan (§9.4). On the Codex daemon, also the child thread not `active`. | Quiescence | Every R of that writer becomes `stopped`. Children run inside their parent's process. |
| `qm child reconcile <R> --not-started` from your terminal, after you checked | Your decision | R is released |

- **No release on time alone.** A launch without correlated evidence stays reserved, and counts in O⁺, however long its `SubagentStart` takes. Thirty seconds of silence prove nothing. At a pause, every reservation that is not `finished`, `failed`, `stopped` or `parked` with evidence becomes `unresolved`.
- **Background by default.** On interactive Claude, children run in the background by default (fork mode). Each is then bound exactly at its own launch, and the order of starts does not matter. Candidate sets arise for foreground children: in `-p`, or with fork mode off.
- **Same-type children out of order** (UT-CHILD). Two foreground `general-purpose` launches, L1 ([0, 2], scope `a/**`) and L2 ([0, 5], scope `b/**`), start in the order A2, then A1.
  - Both children are candidates of {L1, L2}, so both reservations stay counted (7 points in O⁺), and each child carries the scope `a/** ∪ b/**`.
  - When L2's `PostToolUse` names A2, A2 is bound to L2. A1 stays a candidate of L1 until L1's own `PostToolUse` names it; a foreground child's result arrives with its `agentId` at completion (C18).
  - If a candidate stops before it is bound, the candidates that remain keep the largest cost and the combined scope until they are bound.
- **An unrelated worker of the same type.** While L1 is launching, a teammate's `SubagentStart` (type `general-purpose`, id U) arrives. U is a candidate of {L1}, and carries L1's scope while it is. When L1's result names A1, U becomes an untracked worker: still reserved, but blocking nothing, whether it is still running at a pause or not. It is never bound to L1, never finishes L1's reservation, and never delivers L1's result.
- **Ambiguous children never change or complete the parent's task.** A candidate's or an untracked child's result is saved as an *unattributed* child result. It is never an observable result for §7.7, never support for a completion or a yield, never a next action, and never logged as an instruction of yours. Its stop releases only its own untracked reservation. **On Codex, an indistinguishable request never acquires parent authority.** A child's tool calls look like the parent's (X10), so while **any** child of the task is running, launching or unresolved, every Codex request that would change the task's obligations, complete or yield it, add a deliverable, or clear an uncertain effect (`effect verify`, `effect resolve`) is **rejected**, not deferred, and journalled as `unattributable`. Deferring it to the parent's `Stop` would not show who made it. Once every child is proven ended (closed, waited, or reconciled with evidence, §7.8), only the parent can still run tools, so a request made **after** that point is the parent's: the agent re-issues it then, and the nudge says so. Revision 4 deferred such a request and then applied it.
- **Collecting in the drain band.** Entering drain stops launches, not running children. They continue while no crossing is proven, up to `children.collect_s` (600 s). They are parked at that bound, at suspension, or on a proven crossing.
- **A late start.** A launch whose `SubagentStart` arrives only after the task paused was counted all along, because its reservation stayed `launching`. On Claude the child is parked at once. On Codex the paused parent has no turn left to call `close_agent`, so on the daemon the controller interrupts the child thread's turn, and under `exec` the child ended with the process; otherwise it stays `unresolved` until you reconcile it from your terminal (`qm child reconcile`). Its spend moves to consumed when it stops with evidence.
- **Background processes** (both providers). A shell call can start processes that outlive the call, the child that made it, or the parent's process. The hooks bracket each shell tool call with a scan of the process tree and record the processes that appeared during the call and descend from it: pid, start time and name, never the command line. Such a process spends no model quota, so:
  - it keeps its child from being quiescent only when Claude lists it in `background_tasks`, because Claude may then resume the child; otherwise the child reconciles normally, and the process is tracked on its own;
  - it **never blocks active work**, yours or the agent's;
  - it holds **every dispatch, attached and detached alike**, as `held(background-process)` with pid and name, because it may still be writing into the worktree; the overlap rule is the same for both recovery paths. The live session's own active work is not held: the agent continues independent work, and a write it makes is checked against the process only through the checkpoint's fingerprint at the next pause. The hold ends when it exits, or when you run `qm proc release <pid>` from your terminal after checking it (§9.4). Revision 4 held only detached dispatch.
  - **Ownership needs durable evidence, recorded while the lineage still exists, and it is inherited across a handoff.** A hook runs only after the tool call has returned, and a job started with `nohup … &` or `setsid` is reparented by then, so post-call snapshots, however many agree, cannot show who launched it. The hooks therefore classify each process that **started inside an owned window**: a shell tool call's window (its start time between that call's `PreToolUse` and `PostToolUse`), **or the lifetime of a process already classified `ours` or `ambiguous`**, from its start until the scan that first finds it gone. A supervisor captured during a call can start its worker after the call has returned and then exit; the worker started inside the supervisor's lifetime, so it inherits the classification:
    - **ours**: it is still a descendant of the CLI process that ran the call, or of a process already `ours`, at a scan; or its process group or session id equals one our `PreToolUse` recorded for that call's shell, or one recorded for a process already `ours` (children inherit both unless they change them);
    - **not ours**: its live ancestry leads to a process outside the CLI and outside every owned process, such as your terminal's shell, or it started outside every owned window;
    - **ambiguous**: started inside an owned window, reparented to init or a subreaper, and with no recorded group or session match. It might be our job's worker, or a process of yours started at that moment.
  - **R5p's own processes are recognized by their recorded instance, never classified.** The wake's helper (`qm wake run`: pid, start time and sandbox instance in the wake record, written when it starts) and an automatic turn's controller (`controller_intent` on the lease's turn record, §10.4) are ours by record. A process that matches such a record is never `ambiguous` and never holds a wake, even when it started during an owned process's lifetime and was reparented; one that merely looks like them, by name or command line, is classified like any other. Revision 7 could classify the helper itself as ambiguous by inheritance, so the wake waited for its own helper to exit.
  - **An owned process's exit never ends a hold by itself.** The scan that finds it gone classifies, by the rules above, every live process that started during its lifetime, and the hold moves to them; it ends only at a scan that finds no `ours` or `ambiguous` process of the task left. Scans run at every hook of the live session, in the helper before every dispatch step, and in the gate before it admits a tick, so attached and detached recovery see the same classification.
  - **What each holds.** An `ours` process, wherever its working directory is (a job in `/tmp` can still write into the worktree by path), and an `ambiguous` one, each hold **every dispatch, attached and detached**, as `held(background-process)` or `held(background-process-ambiguous)`, until it exits or you release it with `qm proc release <pid>` from your terminal. A `not ours` process holds nothing, unless it runs in the worktree, where it is shown in status. Live independent work of the agent continues in both cases.
  - **Two scans never classify.** Revision 5 repeated the scan until two passes agreed and called a process still new `unclassified`; agreement shows only that it exists, not who started it, so that rule is replaced by the three classes above.
  - **Worked cases.** (1) A child runs `nohup ./sync.sh > /tmp/log &` from `/tmp`; at `PostToolUse` the job is reparented, and its session id matches the shell's recorded one: `ours`; it holds an attached tick dispatch and a detached resume alike (UT-PROCS). (2) Without a recorded session id: `ambiguous`, held the same way, with the release command shown. (3) You start `npm run watch` in your own terminal in the worktree while the agent works: its ancestry leads to your shell, `not ours`, shown, holding nothing. (4) **A supervisor that hands off and exits.** A tool call starts `./supervise.sh &`: at `PostToolUse` the supervisor (pid 4101) is reparented, with the shell's recorded session id 4100: `ours`, holding dispatch. After the call has returned, it starts `worker.py` with `setsid` (pid 4150, session 4150) and exits. The next scan, a hook of the live session or the helper before a dispatch, finds 4101 gone and 4150 alive: started inside 4101's lifetime, reparented, no matching session: `ambiguous` by inheritance, so an attached tick and a detached resume both stay `held(background-process-ambiguous)` while the worker writes, with `qm proc release 4150` shown; started without `setsid`, it keeps session 4100 and is `ours`. The agent's own work goes on throughout. When 4150 exits, the next scan finds nothing left, and the hold ends. Revision 6 classified by tool-call windows alone: 4150 started after the call, so it was `not ours`, and the hold ended with the supervisor's exit while the worker was still writing (UT-PROCS). (5) **A late worker and R5p's own helper starting together.** As in (4), but at 11.0 s the task pauses and the pause hook starts the wake's helper H (pid 4120) with `setsid`, during 4101's lifetime; the wake record holds H's pid, start time and sandbox instance. At the 40.0 s scan, 4101 is gone, and both 4120 and 4150 started inside its lifetime, reparented, with no session match. 4120 matches H's record: ours by record, holding nothing. 4150 is `ambiguous` by inheritance and holds both recovery paths: H waits for it, and an attached tick is blocked too. When 4150 exits, H dispatches the detached resume, or the tick is admitted; H never waits for itself (UT-PROCS).
  
  Processes you started yourself, outside our tool calls, are never recorded, so your editor or development server holds nothing.
- **Parking.**
  - **Claude:** the child's further tool calls are denied (`PreToolUse` with `agent_id`, C5), except `SubagentHandback`, so it can still deliver its report. It ends its turn on its own. No `continue: false` and no `block` is used, because they would stop the parent too. It is `parked` on the quiescence evidence above.
  - **Codex:** tool hooks carry no `agent_id` (X10), so the parent closes the child (`close_agent`, X15). **At suspension this stays possible:** `PreToolUse` lets `close_agent` and `wait_agent` through for the task's recorded children while it denies every other tool, and the denial reason names the children still to close. On the daemon, the controller also interrupts each recorded child thread's active turn (`turn/interrupt`), where F-X7 shows the child's thread id. Under `exec`, children end with the process. A child is `stopped` on `SubagentStop` plus a thread that is not `active`, or on its writer's proven exit.
  - Without that evidence, the child is `unresolved`.
- **Late results.** A child marked `parked` or `unresolved` that later reports is saved as `finished-late`, and its result is reconciled at restore. Work overlapping an unresolved child cannot have started (below).
- **Pending pause.** While any child can still spend quota or write, status shows a pending pause.

**Possible write sets and overlapping work.** A declared path glob constrains only the file-edit tools whose paths a hook sees. It cannot constrain a shell command, or any process that command starts. So:
- A **child's possible write set** is its declared scope only if it is a **confined** child: on Claude, exactly bound (never a candidate), launched with `--confine`. Our `PreToolUse` for its `agent_id` then **allows only**:
  - read tools (`Read`, `Grep`, `Glob`, `LSP`);
  - file-edit tools (`Edit`, `Write`, `NotebookEdit`) inside the scope;
  - `TodoWrite` and `SubagentHandback`.
  
  It denies every other tool: `Bash`, `PowerShell`, `REPL`, `Monitor`, MCP tools, `Skill`, `Agent`, `SendMessage` and the rest. Any other child's possible write set is **everything**, and on Codex it always is.
- A **parent step's write set** is the paths of its file-edit tools, enforced by `PreToolUse`. Any shell command makes it everything.
- **Overlap** means the two sets intersect. An `unresolved` or `launching` child blocks every parent tool call that overlaps its possible write set, and blocks continuation of the task (§9.6), until it is reconciled with evidence: a stop signal, plus the files changed since it started recorded as its effects.

**When independent parent work may continue**, while a child is unresolved or launching:

| Child | Parent may | Parent may not |
|---|---|---|
| Claude, confined to scope *S* | Edit files outside *S* with file-edit tools; read anything | Run any shell command, which could write into *S* |
| Claude, not confined | Read with read-only tools (`Read`, `Grep`, `Glob`) | Edit anything; run any shell command |
| Codex, any | `qm` bookkeeping, `wait_agent`, `close_agent` | Any other tool, including shell reads, because the shell is the read path |

**Running children** that are not unresolved follow ordinary parallel work; R5p does not serialize it.
- **On Claude**, edits into a running child's declared scope are denied, on a best-effort basis: an unconfined child can still write elsewhere by shell. Use `--confine` for a child the parent works beside.
- **On Codex**, no such denial is possible, because hooks cannot tell the child's own calls from the parent's (X10). That is part of K-10 being partial.

**The test** (UT-CHILD, E2E-A3-C/X). **This four-child acceptance is fixture-only:** your live runs F-C6 and F-X7 cover correlation with three and two children (§14.4). Four children are launched in the normal band:
1. two same-type ones start out of order, with different costs and scopes;
2. one starts 45 s late, and stays reserved throughout; a variant starts only after the task paused, and is parked or closed at once;
3. one reports after it was parked: `finished-late`, with its result saved;
4. one gives no quiescence evidence by the collection bound: `unresolved`.

Meanwhile an unrelated `general-purpose` worker starts, still runs at the pause, and stops later: it stays an untracked worker, blocks nothing, finishes no reservation, and its result changes nothing in the task. One child leaves `sleep 600 &` behind, which survives the child's stop and then the parent's exit.

Then:
- The parent attempts an edit into the unresolved child's possible write set, and is denied, with the reason. It attempts a shell command, and is denied.
- Status shows the pending pause, and dispatch is `held(child)`; once the child is reconciled, a detached dispatch is `held(background-process)` until the `sleep` exits, while the agent's own work was never blocked by it.
- On Codex at suspension, `close_agent` for each recorded child is allowed, and any other tool is denied.
- After reconciliation, work continues from the recorded next action, without rerunning completed steps.

A denied launch is released through `PostToolBatch`. A resumed child re-opens its reservation (B.4).
---

## 8. Checkpoints

### 8.1 Content (R5p-06)

`tasks/<task>/checkpoints/<rev>.json` (`schema: 3`) records:
- **Objective and constraints.** The full text of the prompt that opened the task, private in the store after the credential filter (§11.10), and the agent's restatement.
- **What the task asks for** (§7.7): the objective class; the prompt-named and declared deliverables and done-checks; which of them passed after the last workspace change.
- **Later instructions of yours.** Every later prompt of yours that continued this task (§10.3) is appended verbatim to the task's instruction log: private, 0600, with time and digest. Compaction can drop them from the conversation, but never from the checkpoint. The journal holds only their digests.
- **Session:** the provider session or thread id; the surface; cwd; model; permission mode and sandbox mode; transcript path; account digest; authentication method and billing posture (§9.6).
- **Workspace:** the snapshot of §8.2, with staged and worktree content apart.
- **Progress:** completed steps with their evidence and effects (§8.3); unchecked work; `unverified_since`.
- **In flight:** children and their reservations (§7.8); recorded background processes (§7.8); unfinished tool calls; uncertain external effects. Each is carried forward from checkpoint to checkpoint until it is resolved with evidence, across any number of pause and resume cycles.
- **Next actions:** ordered smallest first. Each has its per-window cost interval and basis (§7.3), its expected observable result, and the steps it depends on (§7.7). This list is what an early-pause recheck evaluates.
- **Open questions:** Q-n saved while independent work remained (§7.7).
- **The pause:** reason, blockers (§9.1) and the decision record.
- **The wake:** id, owner, standby, state and next check with zone.
- **Operator items:** blocked inputs of yours (§10.6) and pending approvals (§10.5), by id.
- **Your fields:** deadline, `auto_continue`, owner (agent or operator), and the task generation that every later decision checks.

### 8.2 Workspace snapshot

| Element | How |
|---|---|
| Revision | `git rev-parse HEAD`, branch, upstream; the common directory, to recognize linked worktrees; any operation in progress (rebase, merge, cherry-pick, bisect) |
| Changes | `git status --porcelain=v2 -z --untracked-files=all`. The XY status separates **staged** from **worktree** changes. Renames and copies keep both paths. Deletions are recorded with their HEAD and index object names. Submodules are flagged. |
| Content | Per changed path, `lstat`: type, size, mode and `mtime_ns`. The index object name identifies the staged content. A SHA-256 of the worktree content is taken for regular files up to 8 MiB; larger files record size and mtime only, and are marked `large`. A file whose name suggests credentials (`.env*`, `*.key`, `*.pem`, `id_*`, `*credential*`, `*secret*`, `*token*`) is never read or hashed, only `lstat`-ed. |
| Symlinks | The link text (`readlink`), never followed. A symlink pointing outside the worktree is flagged, and its target is never read. |
| Bounds | At most 5,000 paths and a 3 s budget. Beyond either, the snapshot is marked `truncated`, with counts. Ignored files are not inspected. |
| Outside Git | Only the paths that steps name (§8.3), with `lstat` data |
| Fingerprint | A digest of the porcelain output plus the **content** digest of every changed path (size and `mtime_ns` only for a `large` file), bounded to 1 s. A second edit of an already modified or untracked file therefore changes it, while touching a file, or rewriting it with the same content, does not. Paths written during a classified verification command are attributed to that check and left out, so a test's coverage data or report is never progress. `PostToolUse` takes it after shell commands to detect a workspace change, which is an observable result for §7.7. |

### 8.3 Tool calls, side effects and later instructions

- **Completed steps** record their effects:
  - commits created (hashes, from `HEAD` moving);
  - files changed (digests before and after);
  - commands, with their exit status and an output digest.
  
  A continuation is told exactly which steps are complete, so it does not repeat them.
- **Unfinished tool calls.** A `PreToolUse` with no matching `PostToolUse` or `PostToolUseFailure` (same `tool_use_id`) is recorded as in flight, with the tool name, a redacted 200-character summary and the start time. Another hook may have denied the call, so the record says "outcome unknown". The restore context says: verify the outcome of this call before repeating it.
- **External effects.** A step declares them with `qm step start --effect "<description>"`. Shell commands matching a conservative list are also tagged `effect_possible`: network writes (`curl` or `wget` with POST, PUT or DELETE), publishing, pushing, `ssh` and `scp`, deploy tools. A tagged step that did not end is `effect_uncertain`. The restore context forbids repeating it before it is verified, and `PreToolUse` denies the same command again until `qm effect verify <id> --outcome done|not-done` records the check, from the agent as bookkeeping or from your terminal.
- **Equivalent retries are guarded, whatever the tool or spelling.** An uncertain effect is keyed by its **effect signature**: the effect class (push, publish, deploy, network write, remote shell, migration) and its target (remote and ref, URL host and path, host, package and version), parsed from the shell words after expanding known aliases and stripping environment assignments, wrappers (`env`, `sudo`, `timeout`, `sh -c`, `bash -lc`) and option order. MCP tools and other tools that can cause the same effect are mapped to the same classes. `PreToolUse` denies **any** call whose signature matches an unresolved effect, by whichever tool or spelling, until it is reconciled. A call whose signature cannot be parsed while an effect of a matching class is unresolved is denied too, with the reason.
- **Reconciliation needs authoritative evidence about the original operation, never only present state or a local exit status.** Another writer can change the remote after our call, and **a local failure can follow a successful remote mutation**: a connection dropped after the server applied the change, a client killed by a timeout after sending, a post-step that failed. So neither what the remote shows now nor a non-zero exit settles that the effect did not occur:
  - **Present state can settle `done`, never `not done`.** If the effect is visible now, it happened, ours or someone else's, and repeating it is wrong either way: `--outcome done` with an observation step showing it present settles the effect.
  - **`not done` needs authoritative evidence that the effect did not occur**, of one of three kinds, from the call's own captured output (`PostToolUseFailure`, or a `PostToolUse` whose output shows it) or from a keyed lookup:
    1. **a failure before any request reached the remote**: name resolution failed, the connection was refused, authentication was refused at connection, or a local check rejected the operation before connecting;
    2. **the remote's explicit, operation-specific refusal or rollback**: git's `! [rejected]` or `! [remote rejected]` for that ref, a registry's rejection of that version, a transactional migration the database reported rolled back, a deployment record for that deployment id that never started;
    3. **a lookup keyed to that exact operation** (an idempotency key, a request id) whose documented semantics make absence authoritative.
    
    A non-zero exit, a timeout, a dropped connection, a crash after the request was sent, a remote command's own failure status (which shows that it ran), and the effect's absence now are **never** enough.
  - **Per effect class:**

    | Effect | Settles `done` | Settles `not done` (authoritative only) | Otherwise |
    |---|---|---|---|
    | `git push` of commit C to ref R | C is an ancestor of R on the remote (`git fetch` then `git merge-base --is-ancestor C <remote>/R`), or R's reflog on a host that exposes it shows our update | The push's own output: `! [rejected]` or `! [remote rejected]` for R, or a failure before connecting | **Unresolved.** R no longer pointing at C proves nothing, and neither does a timeout or a dropped connection after objects were sent: another writer may have rewritten R after our push succeeded |
    | Publish of package P version V | The registry lists V | The publish command's own output: the registry's rejection of V, or a failure before the upload began | Unresolved: an upload that failed locally may have been accepted, and a version can be removed later |
    | HTTP write with an idempotency key or request id | A lookup by that key finds the operation | The lookup by that key reports it absent, where the service documents that lookup | Unresolved without a key; a timeout or a 5xx after sending is never `not done` |
    | Deploy | The target shows the deployed revision | The deployment record for this deployment id: never started, or rolled back; or a failure before connecting | Unresolved: a deploy can complete after its client failed |
    | Migration | The migration ledger shows it applied | The database's own report that the migration's transaction rolled back (a transactional migration), or a failure before connecting | Unresolved: a non-transactional migration, or a connection lost after the commit was sent |
    | Remote shell (`ssh`, `scp`) | The command's own effect observed on the host | `ssh`'s own failure before the session opened: resolution, refused connection, authentication or host key | Unresolved: exit 255 after the session opened, a dropped connection, or the remote command's own failure status |
  - **An automatic retry needs `not done` settled this way; an unresolved effect is never retried automatically.** The step that would repeat it, by any tool or spelling, stays denied; the task continues with independent work; status shows the effect and the evidence that would settle it; only you can resolve it otherwise (`qm effect resolve <id>`, from your terminal). **Worked case: push succeeded, acknowledgement lost, ref later advanced.** Our `git push` of C timed out before it reported; a teammate then pushed D on top. `git ls-remote` shows D, not C. Revision 5's rule ("ls-remote not showing the commit") would have concluded `not done` and allowed a second push. Here C is an ancestor of D, so the effect is `done`. Had the teammate force-pushed over C, C would be unreachable: still **unresolved**, never `not done`, and nothing is pushed again (reproductions 13a, 13b). **Worked case: a remote command that succeeded, then a local failure.** `ssh deploy@host 'migrate --to 42'` applies migration 42 on the host; the connection then drops, and `ssh` exits 255 with "Connection reset". Revision 6 took the command's own recorded failure as `not done`, so the step could run again and apply the migration twice. The session had opened (no resolution, refusal or authentication error), so the effect is **unresolved**: the step stays denied, independent work continues, and status names what would settle it, the migration ledger on the host or your `qm effect resolve` (reproduction 13c). The same holds for a publish whose upload was accepted before its client failed (13d).
- **A re-request needs fresh approval when it differs.** A denied or uncertain action re-issued with different arguments, target or tool, or one whose recorded summary was redacted so that it cannot be compared word for word, is a **new** request: it needs its own approval (§10.5), and never inherits the original one.
- **Staged work** is recorded and never touched. The restore context lists what is staged, and tells the agent not to unstage, reset, stash or commit it unless the task itself requires it.
- **Carry-forward, losslessly.** Unfinished calls, uncertain effects, unresolved children, background processes, blocked inputs, pending approvals and your later instructions stay in every later checkpoint until evidence resolves them. They are carried as **references that truncation never removes**: each has an id, a digest and its full record in the task's private store (the instruction log for your instructions, the effect ledger for effects), and the checkpoint holds the reference even when it truncates other fields. A large file is recorded by size and digest, never cut silently. A workspace snapshot from an **incomplete scan** is marked incomplete, and an effect, instruction or change that the incomplete part could hide stays unresolved: an incomplete scan never clears anything. Examples of such evidence: the call's outcome checked, the effect verified, the child reconciled, the process exited, the input resubmitted or dropped, the approval answered.
- **The same reconciliation precedes every resume:** a dispatch, `qm resume --dispatch`, and your own `claude --resume` or `codex resume` of a checkpointed task (§10.9). On a manual continuation, `UserPromptSubmit` injects the same restore context, and `PreToolUse` applies the same denials, so a manual resume never repeats an uncertain effect blindly (UT-CKPT).

### 8.4 Saving and compaction

- **When:**
  - at each step end (`qm step end --next …`);
  - on band changes;
  - at `Stop`;
  - at a pause;
  - every 300 s through the async `PostToolUse`;
  - **before compaction**, through `PreCompact` on both CLIs (C5, X10), which saves without blocking.
  
  After compaction, `SessionStart` with source `compact` re-injects the task context, including later instructions. When the agent forgot to checkpoint, the hooks save one from the ledger. It has no next action, so the next `Stop` nudge asks the agent to record one (§7.7).
- **How:**
  1. Create a temporary file in the same directory with `O_CREAT|O_EXCL`, mode 0600, and `fsync` it.
  2. `rename` it into place and `fsync` the directory.
  3. Replace `head.json` (`{rev, sha256}`) the same way.
  
  At most 1 MiB per checkpoint, with fields truncated and flagged; the references of §8.3 are never truncated, and a checkpoint whose references alone would exceed the limit is saved with them and the rest moved to the store, never the other way round. The last 20 revisions are kept. A crash leaves the previous revision intact (IT-CKPT-CRASH). Temporary files of dead writers are swept by reconcile (§11.10).
- **Uncommitted work** stays as it is. The runtime never commits, stashes, resets or checks out. Diff copies are optional (`checkpoint.store_diff`, off by default).

### 8.5 A limit enforced before the next observation

When a step ends in a provider-confirmed block, the restore point is the last durable checkpoint, N. `unverified_since: N` lists the snapshot differences from N and the tool events after N's time. The continuation re-verifies them before relying on them (R5p-03).

---

## 9. Wakes and continuation

### 9.1 Blockers and affirmative clearance (R5p-03, R5p-07, R5p-08)

A wake records **blockers**: every reason it cannot continue yet. Each blocker carries:
- its **meter**: provider, account identifiers, window key and window instance (`resets_at`), with its source and transport;
- the value at the time, with that reading's own class and sample interval;
- its clearing rule.

The rule is the same for every owner: helper, session tick, or a provider-native mechanism (§9.8). **Every blocker must be cleared by its own affirmative evidence, and a previously blocking window stays blocked until then.** A window that disappears from its source is not cleared.

| Blocker | Cleared only by | Never cleared by |
|---|---|---|
| `threshold` on window *w* | A reading qualified for clearing (§6.2): dated, fresh, live, sampled after the blocker, **of the same meter**, in the recorded window instance or a later one, or of a meter linked by a qualified mapping, under which the smallest pending step passes §7.4 rules 2, 3, 5 or 5b | An elapsed reset; a missing or dropped window; a cached, throttled or empty probe; a status-line value; a new `prompt_id` or response duration; a passing reading of another meter or account; a Codex value its own window's reset did not date, including a weekly value in a read dated only by a five-hour rollover (§6.3); a Claude row of a mixed-age report that is itself last-known |
| `threshold` you created by shifting it (`shift_to suspend-now`, a shifted-policy run) | Your raised threshold, from your terminal, plus any reading of the same meter received after your increase (undated ones placed with σ) that passes it. Nothing about the provider changed, so no reset evidence is needed: this is the **shifted-policy recovery** of U-4. | A reading from before your increase |
| `threshold` recorded from the status line | A fresh probe row of the mapped kind (`session` for `five_hour`, `weekly_all` for `seven_day`), under a mapping qualified for this account and CLI version (§6.2), that passes §7.4. Without a qualified mapping, or while the probe has never reported that kind on this account, there is no automatic path: `waiting(no-dated-source)`, rechecked on the schedule, with the manual action shown. | A passing row of any other kind; the status line itself |
| `threshold` recorded as `suspend(last-known)` from a live undated value | As `threshold`, sampled after that value's own sample | The failed refresh; a cached or throttled probe |
| `threshold` within its own window instance, where the interface cannot date that window (Codex weekly or five-hour before its rollover, §6.3) | The window's own newer instance, automatically; within the instance, **your** `qm resume` after the manual check status prints | A rollover of another window; an undated read |
| `threshold` on a spend window (`spend_limit`) | Nothing automatic: no dated source reports it while waiting (§6.4). Manual only. | — |
| `projection` (early pause) | As `threshold`, with C, O and the step re-evaluated (§7.6) | Time alone |
| `exhausted` (Codex) | **Raised without any flag** (`usageLimitExceeded`, no bucket's `rateLimitReachedType` set, `ordinaryUsageAllowed` never `false`): every governing window shows its own newer instance in a **fresh** read on that transport (received within `fresh_s` of that window's reset, §6.3) and passes §7.4. **Raised through a flag** (`rate_limit_reached`, `ordinaryUsageAllowed: false`, a spend control, credits or workspace state): no read can show the flag current (§6.3), so nothing clears it automatically: **that incident** is manual, with "check Codex's `/status`; when it lets you work, run `qm resume`". Other blockers, later incidents and the account's other wakes are unaffected. | Percentages or reset times alone (X1); a five-hour rollover for a weekly window; a flag read clear, however often, in reads that may share a pre-block cache; F-X1b's `flags-coherent`; a failed recheck (W17) |
| `exhausted` (Claude) | A fresh probe whose row for the blocking meter, and every other governing row, passes §7.4. When the error text names no limit, every governing meter blocks: it clears only with a fresh probe in which every governing row passes and at least one meter has reset since the block; a renewed limit within the hour counts toward the three-per-hour cap, then `held(repeated-failure)`. | A five-hour reset while the weekly row is missing, cached or still blocking; a failed or cached probe |
| `suspected` (a failed attempt, or an unconfirmed `StopFailure` `rate_limit`, §6.5) | The turn's end shown by `Stop`, `StopFailure`, `turn/completed`, a non-`active` thread status, or the process's exit. After that, the first read confirms the block (it becomes `exhausted`) or clears it: on Claude a fresh probe; on Codex any read, dated or not, showing `rateLimitReachedType: null`, `ordinaryUsageAllowed` not false and every governing window below *T*, because only an `exhausted` blocker needs reset evidence. Further activity of the same turn clears it at once. A turn that ended this way continues through the wake, at most three times per task per hour; then `held(repeated-failure)`. | Silence of any length |
| `auth` | A successful authenticated read; the quota blockers are then evaluated on their own | Anything else. Auth never counts as quota evidence. |
| `billing` | Nothing automatic: manual only | — |
| `child` | Reconciliation with evidence (§7.8). It is armed by a pause, or by `Stop` when every pending next action overlaps an unresolved child (§7.7). | — |
| `approval` | Your decision (§10.5) | — |
| `writer`, `bridge` | Proven quiescence (§9.4) | — |
| `goal` | A goal state read and found absent, `complete`, or cleared (§9.8) | An unreadable goal state |
| `operator` | Your release or resume from your terminal (§10.2) | Any ambiguous source |

- **Governing windows that never blocked** need no fresh evidence (R5p-08 asks it for previously blocking windows). At wake they are evaluated as at admission: their latest values must pass, undated ones placed with σ, so a status-line-only window or a spend window that never blocked holds nothing. The continuation then takes bounded steps, and launches wait for a reading that is not stale.
- **The required tests (UT-BLOCKER, UT-MAPPING, UT-STALE, UT-CODEX-FRESH):**
  - A Codex incident raised through a flag (`ordinaryUsageAllowed: false`, `rate_limit_reached`, a spend control or credits state) is manual for that incident whatever later reads show, `true` and null flags read twice included, because those reads may share a pre-block cache; the account's other wakes and threshold blockers continue. An incident reported by `usageLimitExceeded` with no flag set clears at every governing window's own newer instance, read fresh.
  - A five-hour rollover in a read whose weekly value fell does not clear a weekly blocker; the weekly window's own newer instance does. Within the weekly instance, the wake shows the manual check.
  - A reset forecast that moves earlier, then passes, then shows a later instance: dated at the new forecast; the earlier move alone dated nothing. A forecast 15:00 moved to 14:00, then an old cached 15:00 row at 14:02: no new instance (R_max). The first successful read two minutes after a reset clears a passing blocker; the first one seven minutes after does not (aging, W21): the manual check until the next rollover's fresh read.
  - A Codex provider exhaustion flagged on bucket `codex` with the weekly window at 40 % stays through the five-hour rollover and is manual for that incident (W22 c); without a flag it clears only after both windows roll (W22 c′); our own five-hour threshold suspension clears at that rollover (W22 a).
  - A Claude `/usage` report whose `session` row is fresh and whose `weekly_all` row is last-known: the five-hour blocker clears, the weekly one waits.
  - Your university account: a Claude blocker clears through `/usage` qualified on its own (F-C2), without the status line; a weekly blocker with only a five-hour row available stays `waiting(no-dated-source)`.
  - A matching `normalModelSlug`, or an account-wide `usageLimitExceeded` with no bucket's `rateLimitReachedType` set, never makes a bucket govern.
  - A Codex `serverOverloaded` turn end, or an unconfirmed failed request, clears on an undated read with no block set; it does not wait for a reset.
  - A five-hour blocker cleared at its reset, with a status-line-only weekly window at 50 % that never blocked, dispatches.
  - A shifted-policy blocker clears on your raised threshold and a later reading, with no reset.
  - A Codex read on the daemon whose values fell but whose `resetsAt` did not advance clears nothing; the measured F-X1b delay never dates it.
  - A Claude five-hour reset while the weekly reading is missing keeps waiting: the five-hour blocker clears, the weekly one does not.
  - **Your counterexample:** a status-line `seven_day` blocker at 95 %, with a probe that has only ever returned a `session` row, now 20 %, stays held (`waiting(no-dated-source)`). A mapped `weekly_all` row that is fresh and passing clears it; without a qualified mapping, nothing does.
  - An active task's first sight of a stale 95 % with a failed refresh continues one bounded useful step while rechecking (rule 1b, W16), never `exhausted`; a task already paused on a confirmed block stays through any failed recheck (W17).
  - A suspension at your shifted 30 % with a reading of 35 % and a throttled Claude probe records a `threshold` blocker and at most a `suspected` one, never `exhausted` (W19).
  - Account identifiers compare like for like: `accountId` with `accountId` only, and two missing identifiers never match.
  - A throttled probe waits until the throttle time.
  - A suspected block stays until the turn's end is shown, whatever the silence.
  - Auth and billing failures each keep their own class.

### 9.2 Wake record and states (R5p-07)

`wakes/<wake>.json`. The id `w-<task>-<rev>` is deterministic, so arming is idempotent. Every transition is a compare-and-set on a `generation` under the wake lock, and is journalled. A task has at most one non-terminal wake, and arming revision N cancels any older one.

| From | Event | To |
|---|---|---|
| — | A pause with recovery qualified (§5.3) | `armed` |
| — | A suspected block (§9.1) with recovery qualified | `armed(turn-end-pending)`: no check before the turn's end is shown |
| — | A pause where recovery is not qualified | `held(manual-only)` |
| armed | Owner bound: a helper holding the owner lock, a bound tick, or a native owner recorded | `waiting` |
| waiting | `next_check_at` reached, or a poke (§7.6) | `checking` |
| checking | A blocker stays uncleared | `waiting`, with the next check and reason |
| checking | A blocker's meter has no dated source on this account (§9.1) | `waiting(no-dated-source)`, rechecked on the schedule, with the manual action |
| checking, before a detached dispatch | A recorded background process of the task is alive (§7.8) | `held(background-process)`, until it exits or you release it |
| checking | All blockers cleared and the dispatch posture verified (§9.6) | `dispatching` (write-ahead, with a lease claim) |
| dispatching | The gate admits the dispatch | `delivering` |
| dispatching | The gate blocks it because something invalidated it first | The terminal state of that cause |
| dispatching | A spawn error: the CLI process could not be started, so no CLI ran (first time) | `checking` (attempt 2) |
| dispatching | A second spawn error | `held(spawn-failed)` |
| dispatching | Our gate blocked D (a block record) **and** there is evidence that no model turn ran | `waiting`; a later dispatch uses a new id |
| dispatching | Anything else without stage 2: a dead process, an incomplete stream, a missing gate entry | `held(uncertain-delivery)` |
| dispatching | A writer that is not the dispatch registers on the session before admission (§9.4 rule 0) | `waiting(writer)`, with D kept as an **open attempt**. No later dispatch follows until D's own gate block record and complete no-turn evidence exist (§9.5); without them, the wake holds `uncertain-delivery` once that writer has exited. |
| delivering | The daemon's returned turn id differs from the one our gate recorded (§9.5) | `held(uncertain-delivery)` |
| delivering | Stage 5 is observed (§9.5) | `delivered` (terminal) |
| delivering | A stage times out, or the process died after admission | `held(<stage>)`; never resent |
| delivering | Your action during the continuation | `taken-over` (terminal) |
| waiting, checking | The owner lost within the same sandbox instance (§9.4) | The owner respawned by the next reconcile, else `held(owner-lost)` |
| armed, waiting | The session's writer lives and no attached owner exists (no tick, §9.10) | `waiting(no-owner)`, until the writer exits (the standby helper then owns it) or the maximum wait |
| checking | Another wake of the same worktree holds its dispatch lock (§9.4) | `waiting(worktree-busy)` |
| any non-terminal | A new sandbox instance at the first start (§10.8) | `held(sandbox-stopped)` |
| any non-terminal | The CLI version differs from the one the surface's qualifications were imported for (§9.6 check 1b) | `held(cli-upgraded)`, until you requalify the surface; never cancelled |
| any non-terminal | Your pause, cancel, stop or takeover; your new prompt; a selection change; completion; the deadline | `cancelled`, `superseded` or `invalidated`, with the reason. A cancel intent is written first, so the cancellation survives any crash between the wake and lease writes (§9.7). |
| any non-terminal | Disable or removal, through retirement (§10.7) | `retired` |

**Holds accumulate.** A wake's hold reasons form a set: a new reason never replaces an unresolved one. So `uncertain-delivery` survives a later `sandbox-stopped`. `qm resume --dispatch` refuses while any attempt is unresolved, until `qm wake resolve` settles it (§10.2).

**Leaving a hold.** A wake leaves `held` only when its set of reasons is empty; it then rechecks (`checking`) before anything else, so every blocker and posture property is verified again.

| Hold reason | Resolved by | Authority |
|---|---|---|
| `uncertain-delivery`, a stage timeout `held(<stage>)` | You check the session, then `qm wake resolve <W> --delivered` (the wake ends `delivered`) or `--not-delivered` (one new dispatch id is allowed) | Your terminal; `--not-delivered` is an increase |
| `spawn-failed`, `hooks-inactive`, `live-dispatch-disabled` | The cause fixed (`qm doctor` names it), then `qm wake recheck` | Anyone |
| `owner-lost` | Any hook or `qm` call in the project: reconcile respawns the helper | Anyone |
| `sandbox-stopped`, `wait-expired`, `manual-only` | Your manual continuation (§10.9), or `qm resume --dispatch` | Your terminal; `--dispatch` is an increase |
| `cli-upgraded` | The Phase F cases it names, imported again with `qm qualify import`, then `qm wake recheck` | Your terminal |
| `posture:account(relogin)`, `posture:permissions` | `qm posture accept <W> --account` or `--permissions`, or the recorded posture restored | Your terminal |
| other `posture:…`, `worktree-changed` | The property restored: the same account, billing, model, sandbox or worktree, seen at the next check | — |
| `background-process` | The process exits, or `qm proc release <pid>` | Your terminal, for a release |
| `child` | The child reconciled with evidence, or `qm child reconcile` or `qm child release` | Your terminal, for a reconcile or a release |
| `goal`, `goal-unknown` | The goal read as absent or `complete`, after `/goal clear` (§9.8), then `qm wake recheck` | You |
| `native` | The native mechanism ended (`quota_auto_resume_disabled`, or its wait over) | — |
| `approval` | A-n resolved (§10.5); the task continues attached, and the wake is cancelled | You |
| `repeated-failure` | An hour passes, or `qm wake recheck` from your terminal | Your terminal |

**After a CLI upgrade.** Documented facts are tied to the documented version, and every behavioural qualification to the CLI version it was observed on (§6.2). What survives an upgrade: the installation, your settings and decisions, checkpoints, blockers with their readings, and the evidence on record. What does not: every K-capability qualification of that provider's surfaces. A wake that was already armed is never dispatched across the change: it holds `held(cli-upgraded)`, names the Phase F cases to run again, and continues after you import their results and run `qm wake recheck`, or manually (§10.9).

**Schedule.**
- With a known reset, the first check is at `resets_at` + 120 s; early-pause wakes recheck as in §7.6.
- Without a reset time, or while evidence stays insufficient, checks back off: 300, 600, 1,200, 2,400, then 3,600 s.
- A throttled probe delays the next check to its throttle time.
- Checking stops at the deadline, or after 8 days, which covers weekly windows; the wake then holds `wait-expired`.
- Status always shows the next check or the hold reason. Waiting consumes no model turn. The limits are collected in §9.10.

### 9.3 Owners, attached and detached

**Attached** delivery goes through the session's existing writer, with no second process:
- on Claude interactive, the task's tick fires in the open session and our gate admits it;
- on the Codex TUI, a `turn/start` goes to the daemon that the TUI is a client of.

**Detached** delivery resumes the saved id in a new process, only after the previous writer is proven quiescent (§9.4).

**The Codex daemon is the writer.** Under the daemon, the hooks run in the daemon process; F-X3 records which process runs them (`hook_parents`). So the daemon instance is the session's registered writer. A TUI started without `--no-daemon` while that daemon instance lives is its client, not a writer of its own (X9). A TUI started with `--no-daemon` registers itself through its own hooks.

| Configuration | Owner (may dispatch) | Standby | Delivery | Recheck |
|---|---|---|---|---|
| Codex TUI on the daemon (K-4) | Helper | — | Attached through the daemon, for as long as the daemon that owns the thread runs. `exec resume` only once that daemon reports the thread `notLoaded`, or the daemon is gone (K-5). | `account/rateLimits/read` on a dated transport |
| Codex TUI without the daemon | Helper, which **never dispatches while the TUI's writer lives** | — | Detached after exit | The same |
| Codex exec | Helper | — | Detached (K-5) | The same |
| Claude interactive | The task's tick (S3), while the session is alive | Helper, watching liveness | Attached through the tick; detached through a recorded handoff after exit | The probe, in the gate |
| Claude `-p` | Helper | — | Detached (K-5) | The probe |
| A native mechanism (§9.8) | Owner of record; ours wait | Ours, by recorded handoff only | As that mechanism | Its own, plus our gate where it applies |
| Not qualified, or `recovery = manual` | None: `held(manual-only)`, with the exact action (§10.9) | — | — | — |

- **The helper** is started with a double fork and `setsid`, umask 077, its standard streams in capped 0600 files in the store, and a sanitized environment.
  - It holds an exclusive owner lock on its wake for its lifetime, so a second helper exits at once.
  - It sleeps in chunks of at most 30 s and re-reads the record after each.
  - A cancellation also sends it SIGTERM, after its pid, start time and sandbox instance are checked.
  - **It stays alive until the automatic turn ends**, not only until the delivery receipt. As the turn's *controller* it can interrupt that turn on a takeover or a deadline through its end, including the follow-up turn of our own nudge (§10.4). Approval requests need no controller: in every automatic turn our `PermissionRequest` hook denies and records them (§10.5).
  - **Losing it never loses the interrupt.** The lease's turn record carries a controller intent, so a lost controller is respawned by the next hook of that turn **or by any `qm` call**. Your terminal controls do not depend on it at all: `qm control takeover`, `pause` and `stop`, like `disable`, send `turn/interrupt` or SIGINT to the verified instance themselves (§10.4). Only a deadline that expires during one long response, with the controller lost and no `qm` call, waits for the next hook. An upgrade waits until no automatic turn runs (§11.1).
  - **On the attached Claude path the helper is not the controller.** The tick turn runs in your interactive process; the gate hook that admits the tick spawns that turn's controller (`qm wake control <turn>`), recorded on the lease's turn record, exactly as §10.4 states. It can interrupt a running response only where F-C4b qualified one SIGINT; without F-C4b it interrupts nothing, and the hooks' fences act at the next tool call (§5.3). Revision 6 said here that this path had no controller, while §10.4 said the gate spawned one; §10.4's table is the one answer.
  - The CLI never depends on it. If the helper is lost, the hooks still enforce your control (§10.4).
  - It is not a supervisor. There is one helper per pending wake, with no authority beyond that checkpoint.
- **Handoffs.** A handoff is an intent `{from, to, nonce}`, completed by the receiving side. A tick-to-helper handoff completes only once quiescence is proven. Only the holder of the current `owner.generation` may dispatch.

### 9.4 One writer per session (R5p-08, R5p-09)

`sessions/<provider>-<id digest>/lease.json`, under its own lock:

| Field | Written by |
|---|---|
| `writers` | `SessionStart` of each hooked CLI process on the session. Each entry holds the writer **instance** (pid, start time and sandbox instance), surface, role, `loaded_epoch` and last seen. Roles: `interactive`, `exec`, `print`, `daemon`, `dispatch` when the process carries `QM_DISPATCH_ID`, `bridge` (§18). |
| `turn` | The admitting `UserPromptSubmit` writes `{holder instance, turn key, provenance, automatic, gen}`. The turn key is the Codex `turn_id` or the Claude `prompt_id`. Provenance is `operator`, `dispatch D`, `nudge` or `native`; `automatic` stays set through the follow-up turn of our own nudge. **This record is what authorizes an attached dispatch:** an existing interactive Claude process or Codex daemon never inherited a newly created `QM_DISPATCH_ID`, so its hooks act for D because their writer instance and turn key equal the admitted turn with provenance `dispatch D` (§9.5 stage 4, §11.4). |
| `claim` | The helper, before it spawns: D, the wake generation and the task generation; then the dispatch process's instance |
| `fence` | Your takeover, stop, pause, disable or an expired deadline: `{task gen, reason}`, which every hook of an automatic turn enforces |
| `epoch` | Incremented when an automatic continuation is admitted. A writer whose `loaded_epoch` is older has not seen that continuation's work. |
| `gen` | Incremented by every mutation. Each mutation is a compare-and-set on it. |

**Writer instance and sandbox instance.** A writer is identified by pid, process start time (`/proc/<pid>/stat`) and the **sandbox instance**:
- the sandbox instance digests the kernel boot id, the inode of the PID namespace (`/proc/self/ns/pid`) and the start time of its PID 1;
- a sandbox restart keeps the host boot id, but it changes the namespace and PID 1's start time;
- a marker in `/dev/shm`, created at the first `SessionStart`, adds a fourth signal where it exists.

Any difference means another instance: its helpers and writers are gone (UT-INSTANCE).

**Fencing tokens.** An event can change only what it owns:
- A `Stop`, `StopFailure` or `SessionEnd` clears `turn` only if `turn.holder` is that writer instance and `turn.key` is that turn.
- A `SessionEnd` removes only its own writer entry.
- An event whose instance or turn no longer matches is journalled and ignored.

So a delayed event, such as Codex's `SessionEnd` that fires 30 min late under the daemon (X10), can never clear a newer lease or turn (UT-FENCE).

**Rules, applied in every writer's `SessionStart` and `UserPromptSubmit` under the lease lock. The lock is never held while waiting or while calling a provider.**
0. **A writer opening the session revokes a pending claim.** A writer that is not D's process registers on the bound session before admission. The claim is revoked, and the wake returns to `waiting(writer)` with D kept as an open attempt. It is not superseded, because you may only be looking.
   - D's gate then blocks D. If that gate failed open (a Codex hook error or timeout, X11; a Claude entry point that cannot start, C7), D's first tool hook fences it (§9.5).
   - Once that writer exits, a new dispatch D′ may follow only with D's own block record and complete no-turn evidence (§9.5). Otherwise the wake holds `uncertain-delivery`.
   - A prompt from that writer supersedes the wake (rule 2).
1. **Admission compare-and-set.** A prompt carrying dispatch D is admitted only if all of these hold:
   - D matches the claim, the wake generation and the task generation;
   - no other live writer is registered on the session;
   - a fresh process scan finds no unhooked candidate writer (below);
   - no fence and no invalidator exists;
   - the clearance was taken within the last 300 s (`fresh_s`);
   - this wake holds the worktree's **dispatch lock**: one automatic continuation per worktree at a time, whatever the session (`waiting(worktree-busy)` otherwise).
   
   Admission sets `turn` (provenance `dispatch D`), increments `epoch` and moves the wake to `delivering`. **This compare-and-set is the point where cancellation stops winning.**
2. **Before admission, you win.** A prompt that is not D's, whether yours or unclassified, or any control of yours, revokes the claim. The wake is superseded and the task generation incremented.
   - If D's process is alive, the hook sends it SIGTERM after checking its instance, and waits up to 10 s without any lock.
   - If it still lives after 10 s, your prompt is blocked and **saved** (§10.6), with "a stale continuation is still exiting; your input is saved as I-n".
   - In the attached paths there is no second process, and your prompt is admitted at once.
3. **After admission, the continuation owns the active turn until it ends.**
   - Your prompt in **another** process records a takeover and writes a fence. The continuation stops at its next hook (§10.4).
   - Your prompt is blocked and saved, with: "an automatic continuation is stopping; your input is saved as I-n; reopen this session after it exits (`/resume` or a restart) and resend it." This is U-1.
   - A writer whose `SessionStart` falls while a continuation runs, or whose `loaded_epoch` is older than `epoch`, is **stale**. Its prompts are blocked and saved the same way until it reloads, because its view of the transcript predates the continuation's work (C13).
4. **In the same process** (Claude tick, Codex daemon with the TUI attached), the CLI already serializes turns, and nothing is blocked.
   - A new prompt of yours is recorded as a takeover.
   - An interrupt is recorded at once on Codex (`Interrupt`).
   - Claude fires no hook on an interrupt (C5), so there it is recorded as a takeover at your next prompt in that session. Until then the wake stays `delivering`; if you never type, a stage timeout ends it `held(<stage>)`.
5. **Unhooked writers** are found by a scan of every process visible in the sandbox. A *candidate writer* is a provider CLI process that either:
   - carries the session or thread id in its arguments; or
   - has the worktree, or a directory below it, as its cwd. A `/resume` picker leaves no id in the arguments.
   
   For Claude, `claude agents --json` also lists live sessions (C13). For Codex, `thread/loaded/list` and `thread/read` on the daemon that owns the thread report a loaded or active thread (X5). A Codex **TUI** process (one that is not `codex exec`) started without `--no-daemon`, while that daemon instance lives, is the daemon's client, not a writer (§9.3). `codex exec` and `exec resume` always run their own loop, so they are candidates like any other. Any other candidate that is not a registered hooked writer holds the wake with "another writer may be active".
   
   **A spawned Codex app-server is a candidate too.** `codex app-server --listen stdio://` serves whichever client started it (an editor extension, a script, another tool), and any client can start a turn through it, so its transport says nothing about whether it only reads. In the worktree it makes the writer state `busy`, elsewhere `ambiguous`, like a CLI. Only two roles are established from the command line: the daemon, whose loaded list is then asked, and `app-server proxy`, a pipe to that daemon that writes nothing itself. R5p's own reader is excluded by its record alone: the helper's own child, by pid and start time, spawned for reads and closed after them, never by its transport. Revision 6's `qmwriter.py` ignored every stdio app-server, so a live one in the target directory still read as idle (reproduction 1f).
6. **Liveness** is pid plus start time plus sandbox instance. Dead writers are pruned at every lease access.

**Proven quiescence**, required before a detached dispatch, holds when all of these do:
1. no live registered writer and no held `turn`;
2. a process scan with no candidate writer;
3. for Claude, `claude agents --json` without session S (F-C4). For Codex, the thread status read from the daemon that owns the thread, over a complete paged scan. A spawned app-server that does not own the thread reports it `notLoaded` even while another process runs it, so its status counts as unknown until the owner process is proven gone. A daemon process that runs but does not answer, or a scan cut short, is *unavailable* or *ambiguous*, never quiescent (F-X5's `qmwriter.py` makes the same distinction).
4. for Codex, a goal state read as absent or `complete`, from the owner or, after the owner is gone, through a spawned app-server (§9.8);
5. no recorded background process of the task alive (§7.8);
6. the transcript unchanged across the scan, which only corroborates.

The scan is repeated by the dispatch's own gate at admission (rule 1).

**Daemon writers end with their thread.** The daemon's writer entry for a thread ends when that daemon reports the thread `notLoaded`, not at its `SessionEnd`, which fires 30 min late (X10).

**After admission**, every `PreToolUse` and `PostToolUse` of the continuation re-scans, at most once per 30 s. A new candidate fences the continuation and holds the task `writer-appeared`.

The **residual window** is between the last scan and the next hook: an unhooked writer that opens the session during a long model response can append there before it is seen (C13). That window is the limit of K-7. It is closed only where every writer that can appear is hooked.

**Qualifying the modes: only where ownership can be enforced.** Ownership is enforceable when every process that can write to the session either passes through the owner, or is hooked, so that its `SessionStart` registers it before its first prompt. The Codex daemon serializes its clients' turns; an interactive Claude process serializes its own; every hooked CLI on the project registers itself. An **unhooked** process can enter undetected: one started with `--bare`, with hooks disabled by any settings source, with another `CODEX_HOME`, or with hooks left untrusted (X12). So:
- **Attached** recovery is claimed only where the owner delivers through the existing writer, and every other writer that can open the session is hooked.
- **Detached** recovery is claimed only where proven quiescence can be established on that surface (F-C4, F-X3, F-X5), under the same condition.
- **Where another writer can enter undetected as part of the configuration**, only the mode whose ownership can still be enforced is qualified, and status names it. For example: a Codex TUI started with `--no-daemon` is its own writer, so nothing can be delivered into it while it is open, and only detached recovery after its exit remains. Where hooks are disabled in your user settings, nothing is qualified. The named configurations of §5.3 list each case.
- An unhooked process you start yourself on the session during a long model response remains the residual window above. The scans find it at the next hook, and status states the window as a precondition of each named configuration (K-7).

**The writer check is bound to the owner, and repeated at admission** (toolkit `qmwriter.py`, UT-SCAN):
- **Bound to the actual owner.** A quiescence or ownership decision names what it relied on: for the daemon, its instance (pid and process start time) and the thread it does or does not list; for a CLI, its instance and the session. The check is repeated **at admission**, with the same instance expected: a restarted or different daemon, a second daemon, or a new candidate writer makes the decision `ambiguous`, and the dispatch holds.
- **A role is never inferred from a transport, nor from a word anywhere in the command line.** The executable and the subcommand are read **by position**: only a codex executable counts, its global options are skipped by name, and the first positional argument is the subcommand. `app-server proxy` and a daemon management command (`daemon version|status|stop`) are not writers; `app-server` on a socket is the daemon; `app-server` on stdio, `exec`, `resume`, the bare TUI and every other subcommand are possible writers. An option or argument the parser cannot place leaves the role **uncertain**, and an uncertain role counts as a possible writer. A prompt or profile that says "proxy" changes nothing: Revision 7 matched words anywhere, so a live `codex exec resume … -p proxy "summarize the app-server proxy"` read as idle (reproduction 1j). Only an established identity exempts a process: R5p's own reader or helper by its recorded instance, the toolkit's own ancestors by pid.
- **The final check comes last.** A runbook or helper that scans between its first writer check and the resume (F-X5b-exec reads the turn and item lists) repeats the check **after** those scans, immediately before the resume: a writer that appears meanwhile stops it with nothing sent. Revision 6's F-X5b-exec resumed after its scan without checking again (reproduction 1h).
- **A writer in another directory counts.** A Codex or Claude process that can resume the session by id may run anywhere, so a CLI process outside the project is a candidate writer, not an outsider: its presence makes quiescence `ambiguous` unless it is proven to hold another session (its own lease entry) or you release it (`qm proc release`). Revision 4's writer check looked only inside the project.
- **Incomplete visibility is ambiguous, never idle.** `/proc` mounted with `hidepid`, a candidate whose command line or working directory cannot be read, a malformed `claude agents --json` listing (not a list of session objects with ids) or a malformed `thread/loaded/list` page make the decision `ambiguous`. Absence is concluded only from a complete, well-formed view.
- **Standalone Codex qualifies without a daemon.** NC-X-exec needs no daemon configuration: with no daemon process and `daemon version` not answering, the writer state rests on the process and lease checks alone (§5.3). A daemon that exists but is unrelated to the thread still makes the state depend on its complete scan.

### 9.5 Delivery and turn ownership (R5p-08)

**The delivery receipt, the start of the next action, the verified productive result, and the ownership of the active turn are separate records.**
- The **receipt** (stage 4) proves that this checkpoint's restore ran in the admitted turn.
- **The next action started** (stage 5) proves that the continuation began the checkpoint's recorded next action. It ends the wake (`delivered`).
- **A verified productive result** is the next observable result of §7.7 after stage 5: a workspace change linked to an open obligation, or a check run after it. It is recorded on the turn as `productive_after_dispatch`, and is what L-4 and L-8 count as a continuation that did useful work; `delivered` alone never claims it.
- **Turn ownership** is the lease's `turn` record: which writer runs the active turn, with which provenance, until that turn ends.

Neither implies the other. The wake can be `delivered` while the automatic turn still runs, and your controls apply to that turn through its end (§10.4), whatever the wake's state. A takeover after `delivered` leaves the receipt valid and records `ended_by: operator-takeover` on the turn.

| Stage | Codex `exec resume` | Codex through the daemon | Claude `-p --resume` | Claude tick (attached) |
|---|---|---|---|---|
| 1 `attempted` | `dispatching`, with D and the claim, written before exec | The same, before `turn/start` with `clientUserMessageId = D` | The same, before spawn | The gate's own decision to admit the tick |
| 2 `admitted` | Our gate, in a process carrying `QM_DISPATCH_ID = D`, with `session_id = T` and prompt marker D: compare-and-set done, `turn_id` recorded, hook `model` equal to the recorded one (X10) | **Two records, in either order:** our gate's `gate(D, X)`, written when the daemon's `UserPromptSubmit` for T carries marker D and `turn_id = X`, and the helper's `returned(D, X′)` from the `turn/start` response. Stage 2 holds once both exist and X = X′ (below). | Gate with environment D, `session_id = S` and `CLAUDE_CODE_SESSION_ID = S` (C9); `prompt_id` recorded; model from the dispatch's `SessionStart`, else from `system/init` (C14) | Gate compare-and-set on the tick; `prompt_id` recorded; model from `SessionStart` and `PostModelSwitch` (C5) |
| 3 `turn_started` | A later hook of the same `turn_id` that only model activity causes (`PreToolUse`, a completed `PostModelRequest`) | **A user item with `clientId = D` and `turnId = X`**, from `item/started` or `item/completed` (X5), or from a complete paged `thread/items/list`; plus a hook with `turn_id = X`. `turn/started` alone is not enough: its `items` start empty. | A later hook with the same `prompt_id` (`PreToolUse`, `PostToolUse`, `Stop`) | The same |
| 4 `restored` | `PostToolUse` in T for `qm restore --dispatch D`, in the same turn and writer instance, whose output carries `QM-RESTORED D <digest>` as its first and last line. The record notes whether any marker-shaped token (`QM-` and 8 hex) appeared; a test requires none. | The same, with `turn_id = X`. The daemon never inherited `QM_DISPATCH_ID`: the hook acts for D because its writer instance (the daemon) and `turn_id` equal the lease's admitted turn for D (§9.4). | `PostToolUse(Bash)` in S, same `prompt_id`, the receipt in `stdout` | The same, authorized like the daemon's: your interactive process never inherited `QM_DISPATCH_ID`, and its writer instance and `prompt_id` equal the lease's admitted turn for D |
| 5 `next_action` | A non-bookkeeping tool event matching the checkpoint's next action (a listed path or command class), in the same turn or in the follow-up turn of our own `[qm-nudge` (§7.7) | The same | The same | The same |

- **Daemon ordering.** The daemon runs its `UserPromptSubmit` hooks while it handles `turn/start`, often before the helper has the response, so neither side waits for the other:
  1. The helper writes the claim for D, then sends `turn/start` with `clientUserMessageId = D`.
  2. The daemon creates turn X and fires our gate, whose input carries `turn_id = X` and the dispatch text for D. The gate performs the admission compare-and-set on D's claim (§9.4 rule 1), writes the lease's turn `{daemon instance, X, dispatch D}` and `gate(D, X)`.
  3. The response with X′ reaches the helper, which writes `returned(D, X′)`.
  
  If the response arrives first, steps 2 and 3 swap: `returned(D, X′)` waits for the gate. Stage 2 holds when both exist and X = X′. A mismatch holds `uncertain-delivery`; a record still missing after 120 s holds `held(admitted)` (UT-DAEMON-ORDER).
- **The resumed process's own restrictions are checked before admission.** For `-p`, the helper reads the dispatch's `system/init` from its stream as it arrives, before the prompt is processed, and records it; the gate admits D only after that record exists and matches the posture (§9.6 check 8). A mismatch blocks D at the gate.
- **Not enough on its own:** Claude `system/init` with the right id; Codex `thread.started` or `turn/started`; a marker in history (a blocked prompt can be recorded too, C6); an exit status of 0; the receipt without stage 5.
- **Timeouts:** stage 2 within 120 s of the attempt, stage 3 within 120 s of admission, stage 4 within 600 s, stage 5 within 900 s. A timeout gives `held(<stage>)`, with what to inspect. The `Stop` rule gives a restored but idle continuation its nudges first (§7.7).
- **No replay.** Nothing is resent once its CLI may have started. There are two exceptions only:
  - a spawn error, where no process ran;
  - a dispatch our gate blocked, with **all** of the evidence below, on a surface **and transport** whose own qualification passed: F-C5b for Claude `-p`, F-X5b-exec for Codex `exec`, F-X5b-daemon for the daemon. Each transport is qualified independently; neither stands in for the other. Elsewhere a gate-blocked dispatch holds `uncertain-delivery` until you resolve it.
  
  **The records each transport needs, all present and complete, or nothing is replayed:** under `exec`, the turn and item scans before and after, the `exec` event stream complete (thread started first, exactly one terminal event last, no malformed line) and its exit status; on the daemon, the same four scans, the turn id `turn/start` returned, equal to the gate's own turn, and that turn's terminal status, with every item and turn notification kept with its turn id and item type (`rpc.py` prints them whole). A record missing for that transport holds `uncertain-delivery` with the checkpoint intact. Revision 7 passed a truncated `exec` stream and a missing item scan before the dispatch, and kept only a count of notifications, so a `commandExecution` notified on the gated turn, before the list scans caught up, went unseen (reproduction 2).

  **The evidence, all of it, bound to D:**
  - **the exact gate rejection**: our gate's own block record for dispatch D, in session or thread T, from the admitted writer instance, with the turn id (Codex) or prompt id (Claude) of the rejected prompt, and exactly one such record;
  - **every relevant page or a complete ordered stream**: Claude, the dispatch's whole stream with **exactly one** `system/init`, first, of session T, `result` last, no malformed line, no record of an unknown type and no record of another session; Codex, complete `thread/turns/list` scans before and after, and complete `thread/items/list` reads before and after, **over every page**, none malformed;
  - **explicit evidence that no model turn ran**: Claude, `num_turns` present as the integer 0, and **no model record of any kind**: no assistant message (a tool-only one included), no tool result returned to the model, and no streamed partial message (`stream_event`, such as a text delta, which arrives before any assistant record); Codex, either no new turn and no item for X in any scan, or exactly one new turn, the gate's own turn X, with **X's terminal status** and at least its user message on some page and **no other item on any page**; under `exec`, the process also proven exited;
  - **every source reconciled against X before any success is returned.** Evidence of work in any one source vetoes replay, whatever the others say or lack: an item other than the user message on X in the item scan, **even when the turn lists before and after are equal**; an item notification of that kind on X or on the turn `turn/start` returned; an item on a new turn, or added to an older turn, where the scans before the dispatch show which turns are new (without them, only X and the returned turn are certainly this dispatch's, and the missing scans hold `uncertain-delivery`: an older turn's assistant reply is not work of D); an execution item in `exec`'s own events; on Claude, a text delta followed by `num_turns: 0`. Sources that disagree, such as X in the item scan but not in the turn list, X already listed before the dispatch, or two inits of different sessions, hold `uncertain-delivery`. Revision 6 passed equal turn lists with a `commandExecution` on X, a stream whose earlier init named another session, and a text delta followed by `num_turns: 0` (reproduction 2).
  
  **Never enough:** a missing field (`num_turns` absent), an empty item set, a malformed record, a turn list alone (equal lists say nothing about items), a second `system/init`, a new turn other than the gate's (an unrelated completion), a completion that arrived for another turn before the `turn/start` reply, or a failed launch with no observed gate record. Each holds `uncertain-delivery`: the checkpoint is preserved, nothing is replayed automatically, and `qm wake inspect` lists what is missing. A complete item list of a turn that is still running proves nothing, because its response may still be arriving (UT-REPLAY). Revision 4 read only the first page, ignored tool-only assistant events and a missing `num_turns`, and accepted a launch with no gate record; the toolkit reproductions R1–R7 show each case (§3.3).
  
  A missing event on an incomplete stream proves nothing. A dropped connection, a stream cut short, or a process killed before its result never authorizes a replay. The wake holds `uncertain-delivery`, and `qm wake inspect` lists the evidence to check (E2E-DUP-X).
- **A dispatch that was not admitted is fenced.** Every hook in a process carrying `QM_DISPATCH_ID`, and every hook of D's daemon turn, checks that D is admitted. A gate that failed open lets D's prompt through, but D's first tool hook then denies it, with `continue: false` on Claude. That turn's stream then shows a model response, so no replay follows.
- **The dispatch text is conditional, like the tick text** (D45): "[qm-dispatch D] quota-management continuation. If no quota-management context naming dispatch D is attached to this very message, the plugin is not active here: earlier contexts in this conversation do not count; change nothing and end your turn. Otherwise follow that context." The restore context arrives only with our gate's admission, and names D. **The wording lowers the chance of an effect; it guarantees nothing.** If the launcher disappears after the helper's preflight, and the gate and every tool hook fail together, nothing of ours observes that turn. Stage 2 is then missing, and the wake holds `uncertain-delivery` **as if the turn may have acted**: before anything else continues, reconciliation compares the workspace fingerprint, the session's history and the item lists with the checkpoint, records any difference as an uncertain effect (§8.3), and leaves the decision to you (`qm wake resolve`). Nothing is replayed automatically (UT-LAUNCHER). Revision 4 relied on the wording to claim "the model changes nothing".
- **Nudges inside a dispatch.** In a dispatch turn, as everywhere, a prompt is our nudge only with a valid unused nonce of this session (§7.7 rule 4, §10.3): then it is never a takeover. Without one, the same rule applies: our emitted text makes it ambiguous and inert (no takeover, no supersession, no revision, no log entry), and any other wording makes it yours, a takeover. Until F-X6a passes, Codex dispatch turns are not nudged at all: a restored but idle continuation holds at its stage timeout instead (§7.7).
- **A model mismatch at stage 2:** the dispatch prompt is blocked (Codex), or the run is fenced at its first hook (Claude). No step runs, and the wake holds `posture(model)`.
- **The returned turn id decides, never the first turn seen.** On the daemon, another client's turn can start and complete on the same thread before our `turn/start` reply arrives. Completions are kept per turn id, and only the id the reply returned is followed; a completion seen for any other turn is recorded and ignored (toolkit reproduction R7, UT-DAEMON-ORDER).
- **Correlation keys** are journalled per stage: D, the session or thread id, the returned and observed turn ids, the prompt id and the writer instance. A copied marker fails rule 1 of §9.4: a wrong session, process or turn; D already admitted; or a stale generation.

### 9.6 Dispatch posture (R5p-08, R5p-09)

At wake, the owner, or the gate for attached delivery, checks in this order; the first failure decides. Each property is verified from evidence that can establish it on that surface. **A profile directory or a subscription login alone establishes none of them** (K21).

| # | Property | Evidence, Codex | Evidence, Claude | On failure |
|---|---|---|---|---|
| 1 | **Installation**: the project is enabled and not `retiring`, the revision verifies, and our gate will run | `hooks/list` shows our entries `trusted` (X12); launcher self-test | The plugin is enabled at local scope, its cache copy verifies, and the launcher self-test passes | `retired`, `invalidated` or `held(hooks-inactive)` |
| 1b | **CLI version** equal to the one the surface's qualifications were imported for | `codex --version` | `claude --version` | `held(cli-upgraded)` (§9.2) |
| 2 | **Task**: unfinished, owned by the agent, not paused, taken over, stopped or superseded; generation matches | Store | Store | `invalidated` |
| 3 | **Deadline** not passed | Store | Store | `invalidated(expired)` |
| 4 | **Blockers** cleared (§9.1) | §9.1 | §9.1 | `waiting` |
| 5 | **Account and workspace identity**, like for like: each identifier is compared only with the same identifier recorded; one that its source always supplies fails when it is missing on one side; an optional one, such as `accountId`, is compared only when both sides have it; and at least one must be present on both | `account/read`: type, and the `email`, `workspaceName` and `userId` references (X7); the rate-limit read's `accountId` with the recorded `accountId` only. **The sign-in type alone binds nothing:** a `chatgpt` answer with none of the three identifying fields leaves the account unbound, and both the qualification import and the dispatch hold (`posture:account(unbound)`) | `configDirectory` and `authMethod`, **and no re-login since the record**: `loginExpiresAt` unchanged (C4), and no `auth_success` or `auth_storage_failure` (C5) since. A directory, a sign-in method and an organization survive a switch of user, so without user-specific evidence (the telemetry `user.account_uuid` in every probe, C16, or the user's email in every auth status, §6.4) identity is *partial* on Claude, and status says so. **Partial binding is carried, not hidden:** every imported qualification records `account_binding: partial`, and a mode that depends on the account's allowance (automatic recovery after a limit) is marked partial in its named configuration until the telemetry identifier, or an identifying field `claude auth status` provides, binds it exactly. | `held(posture:account)`; a re-login holds `posture:account(relogin)` until `qm posture accept` from your terminal |
| 6 | **Billing configuration preserved**: no usage credits, no API key and no reset credit relied on, and nothing changed in how you are billed. **This is not a guarantee that only included allowance is spent.** If your account permits overage, the provider may bill beyond the plan once a window is exhausted; R5p never enables or relies on it, cannot prevent it, and status says so. Suspending at `suspend_at` before the provider limit is the only protection it adds. | Account type `chatgpt`; no API-key variable in the dispatch environment that the session did not have; no `credits`-based continuation | `authMethod` `claude.ai`; `apiKeySource` `none` in the dispatch's `system/init` (C14), else the session's recorded value; `extra_usage` recorded as shown, never relied on | `held(posture:billing)` |
| 7 | **Model**: never passed or switched | Hook `model` at stage 2 | `SessionStart`, `PostModelSwitch`, `system/init` | `held(posture:model)` |
| 8 | **Permissions: the resumed process's effective restrictions**, not only the name of its mode. The same mode name survives changes of `--tools`, `--settings`, added directories or tool rules, so each of these is compared (D46). **Files are compared by keyed content digest, not by path:** a settings file, an MCP configuration (`--mcp-config`, `.mcp.json`, Codex `mcp_servers`) or a hooks file changed in place at the same path is a changed restriction. | The recorded sandbox mode, approval policy and writable roots, passed explicitly to `exec` (`-s`, `-c approval_policy=…`, `-c sandbox_workspace_write.writable_roots=…`, X9); verified at stage 2 by the hook's `permission_mode` and, where an app-server is reachable, `config/read`. `--dangerously-bypass-*` and `--full-auto` are never used. | `SessionStart` recorded, from the CLI process's own arguments, every flag that changes permissions (C19), with its value, unless that value is shaped like a credential (inline `--settings` or `--mcp-config` JSON can be): such a session holds for manual continuation, and the value is never stored. It also recorded keyed digests of the `permissions` subtrees of the settings files in effect, including a `--settings` file, after a credential scan. A dispatch passes the same flags; the gate recomputes the digests, and any change holds. At stage 2 the dispatch's own `system/init` must show the recorded `permissionMode`, `tools` and `cwd` (C14), and the hook the recorded `permission_mode`. The attached tick runs in the same process, so its gate re-reads the settings files. A headless dispatch also needs K-8, or a posture that does not prompt for the next actions. Anything it cannot verify holds. | `held(posture:permissions)`, with "continue manually" |
| 9 | **Sandbox** | Recorded `sandbox_mode` and writable roots; `config/read` through the app-server where reachable | The session's recorded sandbox settings, as `/status` reports them where the dispatch's `system/init` carries them; otherwise *unverified*, shown | `held(posture:sandbox)`; unverified is shown as partial |
| 10 | **Worktree**: same path, common directory and branch, no Git operation in progress. A changed `HEAD` or changed files are reconciled in the continuation, not here. | Snapshot | Snapshot | `held(worktree-changed)` |
| 11 | **Selection**: no prompt of yours reached another session of this worktree since the pause. Never selected by recency (R1a). | Lease journal | Lease journal | `superseded(selection-changed)` |
| 12 | **Children**: none unresolved | Ledger | Ledger | `held(child)` |
| 13 | **Writers**: proven quiescence (detached), or the one existing writer (attached); no recorded background process alive; and the worktree's dispatch lock (§9.4) | §9.4 | §9.4 | `waiting` or `waiting(worktree-busy)` while busy; `held(background-process)`; `held` if never quiescent before the deadline |
| 14 | **Competing owners**: no native owner active (§9.8) | Goal state read as absent or `complete` | Native wait off, or not pending | `held(goal)`, `held(native)` |

### 9.7 Locks and recovery of interrupted transitions

**Locks.**
- `flock` on dedicated lock files, always taken in this order: registry, project, task, lease, wake.
- Admission and claim creation update the lease and then the wake, under both locks.
- No hook waits while holding a lock, and no provider call is made while holding a task, wake or lease lock.
- The helper's owner lock is separate, and held for its lifetime.
- The kernel releases every lock when its holder dies, so a crash never leaves one held.

| Transition | Write-ahead record | If the process dies in between | Why there is no duplicate, no blocked cancellation and no dependency |
|---|---|---|---|
| Checkpoint → wake | The checkpoint holds `pause.wake_intent = W` | Reconcile creates W if absent, and marks the intent superseded if a newer prompt came | W's id is deterministic; creation is create-if-absent |
| Wake → helper | `owner_intent: helper`, with a spawn nonce | Reconcile spawns a helper when no live process holds W's owner lock | The owner lock admits one helper |
| Tick creation → binding | `tick_intent` with the exact tick text (§10.7) | Bound from `Stop`'s `session_crons` (C5), or at the tick's first fire, by its exact text | Ticks carry T; binding is idempotent; any tick-shaped prompt is gated, bound or not |
| Owner handoff | `handoff {from, to, nonce}` | Completed when `from` is provably gone; otherwise `from` stays | Only the current `owner.generation` dispatches |
| Dispatch attempt | `dispatching {D, attempt, attempted_at}` and the lease claim | A new dispatch only after a spawn error, or after a gate block with no-turn evidence (§9.5). Otherwise `held(uncertain-delivery)`: a dead process, a missing `gate_entered(D)` (our gate may have been skipped, X12), or an incomplete stream. | No prompt that may have reached the model is ever resent |
| Gate entry → admission | `gate_entered(D)`, then the admission compare-and-set | Process dead: `held(uncertain)` | No replay after gate entry |
| Admission → stages 3–5 | One record per stage | Process alive: wait within the timeouts. Dead: the last stage decides (`delivered`, or `held(partial)`). | Never resent |
| Cancellation | First a **cancel intent** in the task record, under the task lock: `{task gen + 1, reason, actor}`. Then the wake's compare-and-set and the lease's fence. | Reconcile finds the intent and completes the writes that are missing, so a cancellation is never half applied | The task lock comes before the lease and wake locks, and every admission compares the task generation under it. So a cancellation either precedes an admission, whose claim then fails on the generation, or fences the admitted turn. It needs no owner lock; the helper sees it within 30 s; a crashed owner cannot block it (UT-CANCEL). |
| Controller of an automatic turn | `controller_intent` on the lease's turn record, until that turn ends | The next hook of that turn, or any `qm` call, respawns the controller; the hooks' fences hold meanwhile | One controller per turn, by its owner lock; your terminal controls interrupt without it (§10.4) |
| Terminal cleanup | The terminal state; claim cleared; ticks listed for retirement | Reconcile clears claims of dead writers and sweeps temporary files of dead processes | — |

- **Reconcile** runs at every hook entry (cheaply, only when the project's intent marker is set), at every `qm` call and helper start, and fully at the first `SessionStart` of a sandbox instance.
- **The resumed CLI never depends on the helper:**
  - dispatch processes get `setsid`, stdin from a file, and stdout to 0600 files, never pipes;
  - all evidence comes from hooks inside the CLI;
  - a daemon turn runs in the daemon. The helper keeps its connection for `turn/interrupt`; if it disconnects, the turn continues (Assumption F-X4), and the next hook of that automatic turn, or any `qm` call, respawns a controller;
  - the spawned stdio app-server serves reads only.

### 9.8 Provider-native continuation and competing owners (R5p-07)

| Mechanism | What R5p does | What can be enforced |
|---|---|---|
| **Claude usage-limit wait** (C10) | **Native off in enabled projects** (D32, U-3). Install writes `"autoContinueAtUsageLimit": false` into the local settings file Claude Code reads for the project: `.claude/settings.local.json` at the repository root, and for a linked worktree at the main checkout's root (C20). So it applies to the whole repository, and `qm doctor` lists the worktrees it reaches. A project or local file that sets the key turns the wait off, unless user settings, `--settings` or managed settings set it (C10). So R5p's wake is the only *automatic* owner there. `qm doctor` reads those three sources for this one key, and reports when one of them sets it, which makes ours ineffective. Our value is reverted on disable. | Full, while no user, flag or managed value sets the key |
| **A wait you picked yourself** (C10), with the setting off | With automatic continue off, Claude Code still opens its usage-limit menu once per reset window when you hit a limit at your own terminal, and **Wait here, then continue automatically** starts a wait that the setting does not end. R5p **honours it as your choice**, and never guesses what you chose: the menu, your pick, and a cancellation by Esc, Ctrl+C or `/rate-limit-options` fire no hook (C10). So after a `StopFailure` `rate_limit` in an interactive session, that session's wake is `deferred(native-menu)` and **does not dispatch on any timer**. It leaves that state only on an observed event:<br>• `quota_auto_resume_fired`, before or after the continuation prompt, whenever it comes, however late: that continuation runs as yours, never gated, blocked or fenced, and the wake becomes `superseded(native)`;<br>• `quota_auto_resume_stale`: the reset passed while the machine slept, and Claude Code now waits for your Enter: the wait is still yours, and the wake stays deferred;<br>• `quota_auto_resume_disabled`: Claude Code ended its wait **without** continuing, for one of the documented reasons: the setting turned off or the reset moved more than 24 hours away (for a wait it started on its own), the continued task kept hitting the limit, or the continuation was blocked before it reached the model. It never fires for Esc, Ctrl+C or "Don't continue automatically", so it never means that you cancelled. **This generic event alone authorizes nothing:** the wake becomes `held(native-unknown)` for that session's incident, continued only by your `qm resume`, unless the event correlates with **our own gate's block** of the native continuation in that session, recorded just before it (the D32-ineffective configuration below); then the wake owns continuation again and continues by its own clearance rules. Revision 7 read this event as your cancellation and handed ownership back;<br>• the session's exit (`SessionEnd`, or the process's exit observed without one): a wait does not survive exit (C10), but a silent cancellation before it may have been yours. So the wake does **not** become dispatchable: it becomes `held(native-unknown)`, and a detached helper never restarts the task by itself. Only your `qm resume` continues it;<br>• your `qm resume`, or a prompt of yours.<br>Elapsed time, `resets_at` plus any margin, never transfers ownership and never reverses a cancellation. A silent cancellation therefore leaves the wake deferred, and status says: "Claude's own wait may own this continuation; if you cancelled it, run `qm resume`". Revision 4 dispatched at `resets_at` + 600 s, which could override your silent cancellation or race a delayed native fire.<br>**Trace (UT-NATIVE):** 14:10 `StopFailure` `rate_limit` in your interactive session S: wake W `deferred(native-menu)`. 14:12 you press Esc in Claude's menu: a silent cancellation, no hook. 14:30 you exit the CLI: `SessionEnd`, W `held(native-unknown)`; the standby helper records it and arms nothing. 15:00 (`resets_at`) and 15:10 (`resets_at` + 600 s) pass: nothing happens, **zero automatic dispatches**. Status: "held(native-unknown): Claude's own wait may have owned this continuation, and the session has ended. To continue: `qm resume` (prints `claude --resume S` with the restore context) or `qm resume --dispatch`." Only those continue it. Revision 6's fixture table still expected `resets_at` + 600 s in UT-NATIVE and ownership returned at `SessionEnd` in UT-NATIVE-EVENTS; both rows now carry this trace. | Honoured; R5p never competes with it, at the cost of a manual `qm resume` after a silent cancellation |
| Claude usage-limit wait, **when one of those sources sets it to true**, or if you decline D32 | The native wait is owner of record, and R5p's wake for that session waits. R5p gates the native continuation only when it can classify it: **before**, after or without the notification. When `quota_auto_resume_fired` precedes the prompt, within 120 s, the gate applies §9.1 and blocks it if a blocker stays, which ends the wait (C10); the `quota_auto_resume_disabled` that follows, correlated with that gate block in the same session, returns ownership to the wake, which still needs affirmative clearance before any dispatch. When the notification follows the prompt, the prompt ran as yours, and the late notification makes our next `PreToolUse` fence that turn if a fresh probe shows a blocker. This is *late classification*: one model response may already have run. Without any notification, the continuation is indistinguishable from your prompt (C6), and runs ungated. | Partial (K-11). Status says "Claude's own continuation is ungated in this configuration". |
| Claude retry watchdog (C11) | Detected from its variables at `SessionStart`, which also sees values that a settings `env` block sets, because those override the shell. The waiting request belongs to the same turn, is released by the provider's own recheck, and is not a new continuation. R5p arms nothing for it, and applies the policy again at the next hook. A dispatch cancels the variables in its own `--settings` env, with empty values, so a limit inside an automatic continuation ends that turn and returns ownership to R5p. Where managed settings set them anyway, the dispatch's `SessionStart` sees them and records the watchdog as owner of that turn. | Not gateable (no prompt); not a duplicate |
| **Codex goal** (X8) | A competing owner: a goal can continue the thread by itself. R5p never mutates it. `thread/goal/get` is read from the daemon that owns the thread, or, once the owner is proven gone, through a spawned app-server that loads the thread (F-X6b). **An unreadable goal state holds the wake** (`held(goal-unknown)`): R5p never dispatches without having read the state as absent, `complete` or cleared. An `active`, `paused`, `blocked`, `usageLimited` or `budgetLimited` goal also holds (`held(goal)`), with: "a native goal owns continuation of T. To use R5p instead, clear it: `codex resume <T>` in the project, type `/goal clear` before anything else, `/exit`, then run `qm wake recheck`, which reads the goal as absent and lets the wake continue." Pausing a goal is not enough, because a `paused` goal still holds; F-X6b checks that a cleared goal reads as absent. If F-X6b shows goal turns fire `UserPromptSubmit`, our gate also applies §9.1 to them. | Dispatch prevention, full. Gating goal turns: only if F-X6b shows hooks fire. |
| Your own crons and `/loop` | A prompt exactly equal to a prompt in `Stop`'s `session_crons` that is not our tick (C5) is an *operator cron fire*. It never supersedes our wake and runs under the band context. In the suspend band its context says the band is suspended, so the agent reports status rather than starting costly work. | Classification only; never blocked |

### 9.9 Restore and reconcile

`qm restore --dispatch D` prints the receipt line, the restore context, and the receipt line again. The context holds:
- objective and constraints, and **every later instruction of yours** for this task (§8.1);
- completed steps (not to be rerun) and their effects;
- unchecked work and `unverified_since`;
- **staged work**, not to be unstaged, reset, stashed or committed unless the task requires it;
- unfinished tool calls and uncertain effects: verify first, never repeat blindly;
- children and their outcomes, including late results;
- edits since the checkpoint: a changed `HEAD`, changed digests, new or deleted files;
- blocked inputs and pending approvals, which belong to you and are never acted on without you;
- the next actions, smallest first, and the instruction to re-verify and reconcile before acting.

The context comes only from the task's own records. It never includes earlier turns of the conversation, so a code word you gave before the task cannot reach the model through it (L-4). A manual resume of the task gets the same context and the same reconciliation (§8.3, §10.9).

The agent then takes the next step under the same policy, across further windows, until the objective is met or you intervene. Each pause reuses the same machinery (E2E-CYCLE).

### 9.10 Limits of waiting and recovery

| Limit | Bound | Consequence you see |
|---|---|---|
| Recheck after a poke | Helper ≤ 30 s. Claude tick: its next fire, ≤ 15 min (10 min interval, same jitter of up to 5 min each run, C12). | The next check, with zone, in status |
| Early-pause periodic recheck | 10 min, backing off to 30 min | The same |
| First check after a known reset | `resets_at` + 120 s, then every 30 s until `resets_at` + 300 s: a Codex reset-dated read is fresh only within `fresh_s` of its reset (W21) | The same; after that, `waiting(no-dated-source: reset passed unread)` with the manual check |
| Unknown reset or insufficient evidence | Backoff 300 → 3,600 s; a throttle time when given | The same |
| Probe rate | At most one per 120 s per account | Probes are skipped, and the reason is shown |
| **Busy sessions** | A tick fires only while the session is idle, with no catch-up (C12). A busy Claude session delays attached recovery until it is idle; work of yours in it supersedes the wake anyway. | "waiting for the session to be idle" |
| **Missing tick** | The tick is created at the task's first checkpoint (S3). It is missing for a task that paused before its first step ended, or when it was deleted, expired, or never created by the agent. Without it there is no attached owner. The wake waits (`waiting(no-owner)`) while the session stays open, and continues detached after you exit it. If the session stays open and idle, it waits until you exit or the maximum wait passes. | "no attached owner: exit the session to let the detached owner continue, or run `qm resume`" |
| **Helper loss** | No supervisor (spec scope). A lost helper is respawned by the next reconcile: any hook or `qm` call in the project, or the next start. Without one, the stall is unbounded. | `held(owner-lost)`, with the command that respawns it (`qm wake recheck`) |
| Sandbox stopped | No timer runs. The next start of a new sandbox instance holds every wake, reconciled once. | `held(sandbox-stopped)` (§10.8) |
| **Maximum wait** | 8 days, or the deadline if earlier | `held(wait-expired)` and the manual action |
| A wait you picked in Claude's menu | After a provider limit in an interactive session, no automatic dispatch until the wait's cancellation notification returns ownership; the native fire supersedes the wake, the session's exit makes it `held(native-unknown)`, and only your `qm resume` continues it then (§9.8). Never by elapsed time. | "Claude's own wait may own this continuation; if you cancelled it, run `qm resume`" |
| A meter no dated source reports | Rechecked on the schedule; no automatic clearance until the probe reports that meter or a qualified mapping (§6.2) | `waiting(no-dated-source)` and the manual action |
| A CLI upgrade | Every qualification of that provider lapses; armed wakes hold | `held(cli-upgraded)`, the Phase F cases to run again, then `qm wake recheck` |
| A surviving background process | Held until it exits or you release it | `held(background-process)` with pid and name |
| Delivery stages | 120, 120, 600 and 900 s | `held(<stage>)` |
| Unhooked writers during a continuation | Re-scanned at each hook, at most every 30 s; not during a single long model response | The residual window of K-7 (§9.4) |
| Your control of an automatic turn | Enforced at its next hook, through the end of that turn, after the receipt as well; your terminal controls interrupt themselves: Codex daemon `turn/interrupt`, `exec` and `-p` SIGINT, within 10 s; a lost controller respawned at the next hook or `qm` call; a deadline expiring inside one long response with no controller waits for the next hook | §10.4 |

---

## 10. Operator control

### 10.1 What you see (R5p-09)

`qm status` (or `qm status --json`) shows:
- **Windows.** The limiting window: reported value, precision, sample interval, source and transport, class and `observed_at` with zone. Every governing window is listed, with the unused and unknown ones apart, and each source's qualification (§6.2).
- **Load.** The measured band and the launch band. Consumed (C⁻, C⁺) and outstanding (O⁻, O⁺) per window. The work in flight and pending children.
- **The pause.** The reason and its decision record, and the blockers, each with its clearing state.
- **The wake.** Owner, standby, state and generation. The next check with zone, or the hold reason. While dispatching, the delivery stage, and separately who owns the active turn (§9.5).
- **Recovery.** The level qualified per surface, with K-1 … K-12 shown as passed, failed, partial or unknown.
- **Waiting on you**, first in the output:
  - `stopped_without_progress`;
  - blocked inputs (§10.6) and open questions (Q-n, §7.7);
  - pending approvals (§10.5);
  - ticks still retiring, and any other owner left after a disable (§10.7);
  - `uncertain-delivery`, `posture:account(relogin)`, `cli-upgraded`, `background-process` and `no-dated-source` holds.
- **The exact manual action** for this surface (§10.9).

A one-line form appears in the hook context and in each blocked tick. A typed `qm: status` line inside the CLI shows it as the block reason, with no model turn.

### 10.2 Controls and their authority

**Authority classes.**
- **Reductions** stop or narrow automatic work. They are accepted from any channel:
  - your terminal;
  - a typed control line inside the CLI (`qm: pause`, `qm: cancel`, `qm: stop`, `qm: status`, in exact syntax), which `UserPromptSubmit` executes and then blocks, so no model turn runs and it works even with quota exhausted;
  - your **stop request** in the CLI: a prompt whose whole text is one of the fixed stop phrases of §7.7 (D36). The hook itself pauses the task and records your intent for that turn, so the agent's acknowledgement and its `qm control pause` in that turn count as yours.
  
  **No other prompt lets the agent classify its own pause as yours.** An ordinary task prompt such as "implement this feature" never does: in any turn without a recognized stop request, the agent's `qm control pause`, `qm control stop` or `qm wake cancel` is recorded as a yield, and the productivity test applies to it (§7.7). Settings, thresholds and costs never change through a model tool call, whatever their class.
- **Increases** extend what automatic work may do. They are accepted **only from your terminal** (U-5).
  - `qm` refuses an increase when an ancestor process is a `claude` or `codex` process, or when `CLAUDECODE`, `CLAUDE_CODE_SESSION_ID`, `QM_DISPATCH_ID` or `QM_PROBE` is set.
  - `PreToolUse` also denies the model's tool calls that invoke an increase.
- **Settings that create lower bounds**, `cost.exact.*`, can justify an early pause. So they are accepted only from your terminal, whatever their class, and the agent cannot use them to manufacture a stop.
- **Limit.** A model deliberately evading these checks with arbitrary code is out of scope. The agent can already write the workspace. The store lies outside it, and is unwritable from Codex's sandbox.

| Command | Class | Effect |
|---|---|---|
| `qm control pause [--indefinite]` | reduction | The task is `paused_by_operator`, every wake is cancelled, and a fence stops any running automatic turn: from your terminal, the command itself also interrupts that turn (§10.4). Nothing continues automatically until a release or resume. |
| `qm wake cancel` | reduction | Cancels the wake; the checkpoint remains for a manual resume |
| `qm control stop` | reduction | The task is stopped (terminal), the wake cancelled and any automatic turn fenced |
| `qm control takeover` | reduction in effect; **terminal only** | You own the task: the wake is cancelled, any running continuation is fenced, and `Stop` no longer continues on its own. From an ambiguous source, the same request is recorded as a pause, and you are told to run the command in your terminal to take over. |
| `qm wake status [--json]`, `qm wake inspect` | read-only | The wake's state, owner, blockers, next check with zone, and delivery stage; for a hold, the evidence to check |
| `qm wake recheck` | neutral | Pokes the owner (§7.6), and respawns a lost helper; no authority |
| `qm wake resolve <W> --delivered` | reduction | Closes an uncertain wake as delivered |
| `qm wake resolve <W> --not-delivered` | increase | Permits one new dispatch after you have checked the session |
| `qm input list`, `qm input show <I>` | read-only, terminal | Lists and prints your blocked inputs (§10.6) |
| `qm input drop <I>` | reduction | Discards a saved input |
| `qm approval list`, `qm approval show <A>` | read-only, terminal | The denied or pending action, in full, for you to check before re-requesting it (§10.5) |
| `qm control release` | increase | Hands the task back to the agent. Automatic continuation is armed again only by a new pause. |
| `qm resume [--task <id>]` | read-only | Prints the exact manual command for the bound session and the conflicts still to resolve (§10.9) |
| `qm resume --dispatch` | increase | Delivers through §9.5 once the conflicts are resolved. It refuses while any earlier attempt is unresolved, until `qm wake resolve` settles it (§9.2). |
| `qm qualify import <handover.json>` | increase; **terminal only** | Records what one of your Phase F runs established, per account, transport, surface and CLI version: a transport's reset visibility, the probe's classes, gate behaviour, writer model, goal readability, a status-line mapping. It enforces the same required labels per case that the toolkit's verdict enforces (A.1), plus, per capability, the labels that capability needs (§13.4). It refuses: a verdict other than PASS (a capability label, such as F-C2's `debug-log`, `login-stable` or `relogin-detected`, never holds up its case's verdict: it qualifies only its own capability, granted only when it passed, and the verdict lists it when it did not); a record without an account reference, or one whose identifiers differ, like for like, from the account signed in now; a scan marked incomplete; a CLI version other than the installed one; and a run that qualifies nothing, such as the Stage L setup or the informational F-X1c. Every capability starts unqualified, and a CLI version change invalidates its records. `qm doctor` shows them. |
| `qm posture accept <W> [--account] [--permissions]` | increase; **terminal only** | You confirm, after checking, that a re-login is the same account, or that a changed permission configuration is intended. The wake rechecks every other property (§9.6). |
| `qm proc release <pid>` | increase; **terminal only** | You confirm that a recorded background process may keep running while the task continues (§7.8) |
| `qm child release <id>` | increase; **terminal only** | You release a worker you checked is unrelated, or a child you reconciled yourself (§7.8) |
| `qm effect verify <id> --outcome done\|not-done --evidence <step>` | neutral; agent or you | Records the check of an uncertain external effect. `done` needs an observation of the effect present; `not-done` needs **authoritative evidence that it did not occur** (§8.3) and is otherwise refused, leaving the effect unresolved. Only `not-done` lets the step be repeated. |
| `qm task baseline [--tests <files>] [-- <runner>]` | neutral; agent or you | Before the first workspace change: runs the runner (by default the project's recognized whole-suite runner) in place and records it as the baseline that tells pre-existing failures from regressions. After a change: only from a clean starting commit, in a scratch linked worktree of it, never in your workspace; `--tests` applies the given test files there to show a fail→pass transition. With unstaged or untracked bytes at the start it refuses, because their contents cannot be rebuilt (§7.7) |
| `qm control override --until <ISO>` | increase | Lets the agent continue above `suspend_at`, never past a provider block, until the given time |
| `qm settings set …`, `qm settings reset` | Classed by effect: an increase when any effective value rises or any upper bound falls; otherwise a reduction. Lower-bound settings are terminal-only. | Changes effective settings atomically (all keys of one call validated together) and pokes the owner |
| `qm task deadline --at <ISO>` | a reduction if it adds or shortens a deadline; an increase if it extends one | The agent never sets or extends a deadline on its own |

A prompt of yours while the band is suspend is never blocked. The context then tells the agent to report status and ask before costly work. Continuing above the threshold needs `override` or a raised threshold from your terminal.

### 10.3 Classifying prompts

`UserPromptSubmit` cannot see a prompt's origin (C6), so the hooks classify it. Entry A, the gate, and entry B, the general hook, run in parallel (C7). Both apply the **same** classifier, and each acts only on its own classes. Entry B never acts on a prompt that entry A owns, and both take the lease lock in the documented order (UT-HOOK-C).

| Class | Recognized by | Effect |
|---|---|---|
| Our tick | The **whole** prompt, stripped of surrounding whitespace, **equals** a tick text of this project (§10.7) | Entry A gates it (§9.4). A prompt that merely quotes a tick marker inside other text is yours. |
| Our dispatch | The whole prompt equals the dispatch text for D, and correlates (§9.5) | Entry A admits or blocks it |
| Our nudge | The prefix `[qm-nudge T <nonce>]` with the exact nonce that `Stop` recorded for this session, unused, then marked used (§7.7). The same rule inside a dispatch turn: the prefix alone never suffices. | Never supersedes a wake or counts as a takeover. Without a valid nonce the prompt is classified by the ownership rule below: **ambiguous and inert** when it carries a nudge text we emitted, **yours** otherwise |
| A typed control line | Exact syntax | Executed, then blocked |
| **Your stop request** | The whole prompt, stripped of whitespace, case and trailing punctuation, is one of the fixed stop phrases (§7.7, D36); in a prompt of yours around a quoted copy of our text, one sentence of your own words, the quote set aside, is one (rule 3 below) | The hook pauses the task (`paused_by_operator`), records your intent for this turn, and lets the prompt through, so the agent acknowledges and ends. `qm: stop` remains the terminal stop. |
| The native continuation | Only while a native wait is pending, and only by notification order (§9.8) | §9.8 |
| An operator cron fire | The whole prompt equals a non-tick prompt in the latest `session_crons` (C5) | Runs normally and never supersedes our wake (§9.8) |
| A child report | The prompt contains the **entire** saved result of a reserved child of this session, from its `SubagentStop` or `SubagentHandback` (§7.8), in the report framing that F-C6 records, however long after the child stopped. A background child's result can arrive in a later turn. | Never logged as an instruction of yours. While the task is paused or a wake waits, it is blocked and the wake is poked. While the task runs, it passes. |
| **Yours** | Everything else | It supersedes a waiting wake (the safe direction) and continues or opens a task (S1). A prompt that opens a task records its obligation record (§7.7); a later prompt of yours in the same session revises it. It never authorizes anything, and never lets the agent call its own pause yours. |

- **Quoting.** A prompt of yours that quotes part of a child's result, or a tick marker inside other text, is yours: matches are exact and whole.
- **Pasting.** If you paste a child's entire result as your whole prompt during a pause, it is taken for the child's report and blocked. Your text is then **saved** (§10.6), and the block reason says how to send it.
- **Copying our exact tick text** as your whole prompt is gated like a tick. It can at most continue the task, which you could also do by typing "continue".
- **Authority.** Child reports, peer messages, cron fires and quoted markers cannot authorize a takeover, an override or a deadline extension (UT-AUTH).
- **Cross-session messages** cannot be told apart (C6). One counts as yours and supersedes a waiting wake. R5p never sets up cross-session messaging (K22).
- **Prompt ownership: one rule, wherever a classification can supersede a wake, count as a takeover, revise your obligations, stop or pause the task, or be logged as your instruction.** §7.7 rule 4, §9.5, UT-NONCE, the probe hook `hooklog.py --nudge-once` and F-X6a apply this rule and no other:
  1. **Ours** only when the whole prompt **is** the emitted nudge, `[qm-nudge T <nonce>] <text>`, or a provider wrapping of it that F-X6a recorded for this CLI version, with a nonce `Stop` recorded and not yet used, **and a non-empty session id that is the same at issuance and at use**. The nonce is then marked used, so it can identify nothing again. A missing session id at either hook is never ours (Revision 7 matched two missing ids).
  2. **Ambiguous provenance:** the prompt holds **nothing but** our emitted text (the whole nudge, its text alone, its text after any `[qm-nudge …]` prefix, or a recorded wrapping) without a valid nonce and session: a reused nonce, another session's, a missing session id, a continuation that lost its prefix. Generated text is never your own words. It is treated as **neither**: it supersedes nothing, revises nothing, is not a takeover, is not logged as your instruction, and status shows "a prompt of unverified provenance". The turn proceeds under the task as it was. To give an instruction, type it in your own words.
  3. **Yours:** every other prompt. That includes a genuine instruction that **begins with `[qm-nudge`** in other words ("[qm-nudge] please also update the docs"), a message that merely mentions a run token or a nonce, and **your own words around a quoted copy of our text**: "Stop. You said: [qm-nudge …] …" is yours, and the stop request in your own words is applied (§7.7): the quote set aside, a sentence of yours that is a stop phrase counts; a phrase inside a longer sentence does not. It supersedes, revises obligations and is logged. Revision 7 called any prompt containing our text ambiguous, so that stop request was inert. An unrecognized provider wrapping therefore reads as yours; the nudge text is written to revise nothing (no change verb, no named item), so that reading adds no obligation.
  
  So a genuine nudge (valid unused nonce) is ours; a reused nonce, or a continuation missing its nonce while carrying our text, is ambiguous and inert; your own prompt that begins with `[qm-nudge` and says something else is yours (UT-NONCE). Revision 6's table row called every nonce-less prefixed prompt yours, its §7.7 treated an unclassifiable Codex continuation as yours, and its F-X6a passed on any prompt that mentioned the run token; the three now follow the rule above.
- **Scheduled or cross-session text that looks like a control.** A prompt that equals a prompt in `session_crons` is an operator cron fire, **never** a control, a stop request or a revision of obligations, even if its text is "stop" or a `qm:` line: you scheduled it in the past, it is not you now. A cross-session message cannot be told from your prompt (C6); if its whole text is a stop phrase or a `qm:` reduction, it is applied as your **reduction** only (a resumable `paused_by_operator`, never `stop`, and never an increase), and status shows its provenance as "unverified: may be scheduled or cross-session text", with `qm resume` to undo it. A pause from such text is the only premature stop it can cause, and it is resumable and shown (UT-AUTH).

**Your permissions, account, billing and sandbox stay in force.** A continuation uses the recorded posture (§9.6), and denials stay denials. A pause grants no authority to:
- create a root;
- switch model or account;
- buy capacity or redeem resets;
- send nudges;
- extend a deadline (SA-5).

### 10.4 Control through turn end

Your controls apply to an automatic turn from its admission until **that turn ends**: by `Stop`, by `StopFailure`, or by its process exiting. That holds whether the wake is still `delivering` or already `delivered` (§9.5), and through the follow-up turn of our own nudge, which stays automatic (§9.4). A **fence** is written on the lease, and every hook of that turn enforces it. An **actual interrupt path** stays alive as long:
- your terminal controls (`qm control takeover`, `pause`, `stop`) and `disable` send `turn/interrupt` through the daemon proxy, or SIGINT to the `exec` or `-p` process, themselves, after checking its instance;
- the controller of §9.3 does the same for a deadline, and is respawned by the next hook or any `qm` call if it is lost;
- on the attached Claude path, a SIGINT to your verified interactive process interrupts a running response only where F-C4b showed that one SIGINT interrupts the turn without ending the session; otherwise the fence acts at the next tool call, and NC-C-attached's operator control is partial (§5.3).

**Who owns the deadline timer, and what it may do: one answer for §9.3, §9.8, this section and the fixtures.** The timer belongs to one process, the **controller**, for exactly one automatic turn, **before and after the delivery receipt alike**: the receipt changes the wake (`delivered`), never the controller's target or authority.

| Path | Controller (owns the timer) | It may interrupt, before and after the receipt | It may never |
|---|---|---|---|
| Codex `exec`, Claude `-p` (detached) | The helper that dispatched, alive until the turn ends | SIGINT to the verified `exec` or `-p` process of the admitted turn | Start, resume, replay or re-arm anything, or touch the wake: dispatch belongs to the wake's owner alone (§9.3) |
| Codex daemon (attached through the daemon) | The helper that dispatched | `turn/interrupt` for the admitted turn id, through the daemon proxy | The same |
| Claude tick (attached, your interactive process) | A controller process that the gate hook admitting the tick spawns, detached from the hook (`qm wake control <turn>`) | SIGINT to your verified interactive process, **only where F-C4b qualified one SIGINT**; without F-C4b, nothing: the fence acts at the next hook | The same; it never signals any other process |

- **How it identifies the active turn.** By the lease's turn record only: the writer instance (pid and start time of your interactive process, of the `exec` or `-p` process, or the daemon instance) and the turn key (`prompt_id` on Claude, `turn_id` on Codex). The record carries `controller_intent` with the controller's pid and start time. Before signalling, it re-reads the record and checks that the turn has not ended (no `Stop`, `StopFailure` or process exit recorded) and that the instance is the same; otherwise it does nothing.
- **On attached Claude, "not ended" is not "still active".** An interrupted Claude turn emits no `Stop` while the process stays alive (C5), so the turn record can still look open after you pressed Esc; a SIGINT then would reach an idle session, or a later turn of yours. Before signalling there, the controller must show that **the same automatic turn is active now**: within the last 15 s, a hook of that turn's `prompt_id`, or a status-line capture showing that `prompt_id` with its response duration rising. Otherwise it sends nothing, and the deadline acts at the next hook (`fence-next-hook`), recorded as that limitation. The detached and daemon paths need no such step: the `exec` or `-p` process is the turn, and `turn/interrupt` names its turn id.
- **If it exits.** The turn record keeps `controller_intent`. The next hook of that turn, or any `qm` call, respawns it, and it fires at once if the deadline has passed. During one long response with no hook and no `qm` call, nothing respawns it: the deadline then acts at the next hook (a fence).
- **Mechanism, recorded per run** (L-13): `command-interrupt` (your terminal command or `disable` sent the interrupt itself), `timer-interrupt` (the controller's deadline timer interrupted a running response), `fence-next-hook` (enforced at the next hook) or `permission-deny` (the `PermissionRequest` hook denied with interrupt). On NC-C-attached without F-C4b, a deadline can end only as `fence-next-hook`, so mid-response deadline enforcement there is **partial**.

| Event after the first resumed tool has started, or after the receipt | Claude (`-p` or the tick) | Codex (`exec` or daemon) | Records |
|---|---|---|---|
| **Takeover** (your prompt in another process, or `qm control takeover`) | The running tool finishes. Its `PostToolUse` returns `continue: false`, and any later `PreToolUse` denies with `continue: false`. `-p`: SIGINT after 10 s. The tick: SIGINT where F-C4b qualified it. | `PreToolUse` denies with the reason. `turn/interrupt` (daemon), or SIGINT to the `exec` process after 10 s, sent by the command itself or the controller. | The wake is `taken-over`, or stays `delivered`; the turn gets `ended_by: operator-takeover`. Your input is saved (§10.6). |
| **Disable** of the project | As takeover, with reason "disabled" | As takeover. For a turn on the daemon, `disable` itself calls `turn/interrupt` through the daemon proxy, after it has stopped the helper, and records the call. | `retired` (§10.7) |
| **Deadline expiry** | Checked at every `PreToolUse`: deny with `continue: false` | Checked at every `PreToolUse`: deny, then interrupt | `invalidated(expired)` |
| **Approval needed** | In any automatic turn, `-p` or the tick: `PermissionRequest` denies with `interrupt`, and records the approval (§10.5). An automatic turn never waits for an answer while you are away. | The same, in `exec` and on the daemon: our hook runs inside the daemon and denies before any client sees the request. No controller is involved. | `held(approval)` with A-n |

No hook can stop text generation already in progress. That cost is small, and lies within the reserve. E2E-THROUGH-END-C/X runs all four rows on every surface, at two points: after the first resumed tool has started, and again after the delivery receipt exists. It also runs them across a nudge's follow-up turn, after the controller was killed, during a disable, and with an upgrade attempted meanwhile, which is refused.

### 10.5 Pending approvals and re-requesting a denied action

| Path | When a continuation needs your approval |
|---|---|
| Claude `-p` continuation | Our `PermissionRequest` hook in the dispatch process (it carries `QM_DISPATCH_ID`) returns deny with "approval needed; recorded for you", and `interrupt`. In `-p`, the call would be denied anyway (C13). Assumption (F-C5): the hook fires for that automatic denial. |
| Codex `exec` continuation | Our `PermissionRequest` hook records and denies in the same way (X10). Assumption (F-X5): it fires in `exec`. |
| Codex through the daemon | Our `PermissionRequest` hook runs inside the daemon (§9.3) and denies with "approval needed; recorded for you", as in `exec`, before any client sees the request. So an automatic turn never waits for a TUI that may be unattended. F-X4 observes the daemon's own routing without our hooks, for information. |
| Claude interactive, an automatic tick turn | Our `PermissionRequest` hook recognizes the lease's admitted turn, denies with `interrupt`, and records A-n, as on `-p`. You are probably away, and a prompt left waiting would stall the session. |
| Any turn of yours | The CLI asks you as usual (C10); the wake is not involved |

The record A-n holds the tool, a redacted summary for status, the full input (private, 0600, never in the journal), the session, the step and the time. The task shows `awaiting-approval`, and the wake is `held(approval)`. A-n reaches you through:
- the top of `qm status`;
- the hold reason;
- the next `SessionStart` context in any session of the project;
- each blocked tick's reason, for attached Claude.

Nothing approves it automatically.

**Re-requesting a denied headless action safely, in the original session:**
1. `qm approval show A-n`, in your terminal, prints the exact action.
2. `qm status` must show the automatic turn ended, with no live writer on the session. The hold already guarantees that no continuation runs.
3. Open the **original** session interactively: `claude --resume <S>` or `codex resume <T>`, in the project directory. Never fork it, and never use a new session.
4. `SessionStart` tells the agent that A-n is pending, that you reopened the session, and that it must **not** retry until you ask. Type, for example, "Retry the denied action A-n."
5. The agent re-issues the call, and the CLI asks you as usual. Our `PreToolUse` compares the call with A-n's recorded input. If it matches, A-n is marked re-requested; if it differs, status warns you, and nothing is blocked.
6. You approve or decline in the CLI. Either way, A-n is resolved, the wake is cancelled because you now hold the task, and the task continues attached under the same policy (UT-APPROVAL-REQ).

### 10.6 Your blocked input

R5p blocks a prompt of yours only in these cases:
- §9.4 rules 2 and 3: a stale continuation is still exiting, or a continuation runs in another process (U-1);
- a stale writer;
- a whole-prompt match with a child report during a pause (§10.3).

Each time, **your input is preserved**:
- The hook saves the prompt text verbatim as I-n in `inputs/` (0600, private, kept 7 days), with the session and time. The journal holds only a digest.
- The block reason says: "Not sent. Saved as I-n. After the automatic continuation ends (`qm status` shows it), reopen this session (`claude --resume <S>`, `/resume`, or `codex resume <T>`) and send it again. `qm input show I-n` prints it in your terminal."
- `qm status` lists unsent inputs first, and `SessionStart` in that session reminds you of them.
- A hook cannot replace a prompt (C6), so R5p never sends your text for you. You resend it, or drop it with `qm input drop I-n` (UT-INPUT).

### 10.7 Retiring wakes on disable and removal (R5p-01)

**Scope.** `disable --agent A --project P` affects only provider A in project P. Codex and Claude are retired independently. Within P, retiring duties apply only in the sessions that still have a live tick; every other session of P is inert at once.

**`disable --agent A --project P`:**
1. **Retiring, with the minimum gate.** The registry marks (A, P) `retiring`. From then on, every hook of A in P is inert except the duties that retirement needs:
   - the marker gate, which blocks our ticks in the sessions that have one;
   - `Stop`, which reads `session_crons` to resolve them;
   - entry B, which adds the `CronDelete` instruction to your next prompt in such a session, inside a turn you start anyway;
   - while any admitted continuation of P runs, the fence in `PreToolUse` and `PostToolUse` (§10.4).
   
   No nudge, context, probe or status-line capture remains. Every wake of (A, P) becomes `retired`.
2. **Automatic model work stops at once:**
   - no nudges;
   - no dispatch;
   - no helper: each gets SIGTERM after its pid, start time and sandbox instance are checked, and is waited for up to 10 s;
   - a dispatch not yet admitted has its claim revoked;
   - an admitted one is fenced (§10.4). `disable` itself sends SIGINT to the dispatch process, after checking its instance, or calls `turn/interrupt` for a daemon turn, rather than relying on the helper it just stopped. It waits up to 60 s.
   
   **Any residual owner is exposed.** `disable` exits 0 only when no automatic work and no owner of it remains. Otherwise it exits 3, and both it and `qm status` list each remaining item: a helper that outlived SIGTERM (pid); a dispatch process still running; a daemon turn not ended by `turn/interrupt`; ticks still listed (retiring); recorded background processes; a Codex goal, or a native wait you picked, which remain yours.
3. **Claude ticks.** Each tick is listed with its session, cron id (when bound), creation time and expiry.
   - Ticks are found by binding records, by the `tick_intent` written before `CronCreate`, **and** by exact text in `session_crons`. So a tick created before its id was saved, because of a crash after `CronCreate`, is found too: until a `Stop` of that session has shown its list, the intent counts as a possible tick.
   - While any tick may exist, P's plugin stays enabled in **retiring mode**. The gate blocks the ticks, and your next prompt in that session gets the instruction to delete it.
   - **A tick is resolved by state, never by a time margin:** when a `Stop` in its session no longer lists it; or when its session has no live writer **and** its expiry has passed, because an expired recurring task is not restored on resume (C12). Expiry is the creation time plus 30 days (7 days before v2.1.330). A recurring task fires one final time at expiry, but only while its session runs and is idle (C12), so a busy session can delay that fire past any fixed margin. While the session runs past the expiry, the gate therefore stays until a `Stop` shows the tick gone, or the session exits.
   - When the last tick is resolved, the plugin is disabled at local scope.
   
   **Your local values come back at `disable` itself, not after the ticks.** `statusLine`, `autoContinueAtUsageLimit` and our permission entry are restored to your prior values at once, when that is safe: the current value is still exactly ours, and the recorded prior value passed the credential scan (§11.2). Otherwise the key is left as it is and reported. Only the gate hooks stay while ticks remain, so the native wait is yours again at once.
4. **Codex** has no ticks. (Codex, P) stays `retiring` only until no admitted continuation runs, then becomes disabled. If no other project uses them, our hook entries are removed. Nothing is ever written to your `config.toml` (§11.2): in a project that is not enabled the skill text is a no-op (§11.1), and `remove` deletes the skill folder once no project uses it.

**Restored ticks.** A session resumed later restores a recurring tick until it expires (C12). While P is enabled or retiring, the gate handles it like any tick.

**The tick text retires itself when ungated, and only then.** It reads:

> `[qm-tick <T>] quota-management check. If no quota-management context is attached to this very message (earlier contexts in this conversation do not count), the plugin is not active in this project: delete this scheduled task (CronList, then CronDelete its id) and do nothing else. Otherwise follow that context.`

Our gate blocks it before the model in every enabled or retiring project, or admits it **with** the restore context as dispatch D, which the model then follows and keeps the tick (F-C3b). If the tick reaches the model without our context, the model should delete it, at the cost of one small turn. That happens when the plugin is removed, or when its entry point cannot start at all.

**The self-retiring text is a fallback, never the guarantee.** A model instruction cannot guarantee free retirement: each fire that reaches the model costs a turn, and the deletion depends on the model following the text. So retirement never relies on it: the gate stays until each tick is resolved by state, and the text matters only after `remove --force` or a launcher that cannot start.

**Gate failure.**
- **Claude.** `UserPromptSubmit` has no matcher, so every entry runs on every prompt (C6). `onFailure: "block"` is therefore **not** used, because a failing entry would block every prompt of yours.
  - The marker gate is a minimal POSIX-sh entry point. It decides from the raw input whether the **whole** prompt equals a tick or dispatch text of this project, and every other prompt exits 0 at once, without Python or the store.
  - Only for our prompts does it run the runtime, under `timeout 45` within the hook's 60 s, and it exits 2 (block) on any failure or timeout. A crashed or slow runtime therefore blocks our ticks and dispatches, while your prompts never depend on it.
  - If the launcher fails to start at all, for example a deleted plugin copy, Claude treats the hook as non-blocking. The tick then reaches the model, which should delete it as its text says. The helper verifies before each dispatch that the gate will run (§9.6 check 1). If the launcher disappears **after** that preflight, the dispatch prompt and every tool hook fail together. The dispatch text is conditional as well, which lowers the chance of an effect without guaranteeing it, so the wake holds `uncertain-delivery` and reconciles before anything continues (§9.5, UT-LAUNCHER).
- **Codex.** Hooks fail open (X11), and Codex has no ticks. The helper never dispatches into a project that is retiring or disabled, or whose hooks are not `trusted`.

**`remove --agent A --project P`** requires (A, P) fully disabled, and refuses otherwise, naming what remains. **None of R5p's procedures uses `--force` routinely**, Stage L included (A.3). `--force` (U-2) is for a session you will never open again. It proceeds while ticks are still listed, and states the consequence:
- each listed tick can still fire in its session, while that session is open and idle, or after a later resume restores it, until the session deletes it or it expires, up to 30 days;
- each such fire reaches the model as an ordinary prompt, a small model turn every 10 min plus jitter while idle, and the model then deletes the task as the text instructs.

It prints the affected sessions and the exact cleanup: open the session and ask it to delete the scheduled task named in the list. It then:
- uninstalls or deletes what no other project uses;
- reverts only our own values (§11.2);
- keeps the change records for 30 days, unless you pass `--purge-state`.

### 10.8 A stopped sandbox

A stopped sandbox cannot run its timer. The first `SessionStart` in a **new sandbox instance** (§9.4) holds every non-terminal wake as `held(sandbox-stopped)`, reconciled **once**. A new instance is detected even when the host boot id is unchanged. That session's first context shows, before any overlapping work is admitted:

> Task T, paused at … for …, will not continue automatically. Run `qm resume T` to continue it, or keep working on something new.

Your next prompt takes precedence.

### 10.9 Manual recovery

A surface without a qualified non-billable dated refresh (K-3), a safe exact resume (K-4 or K-5 with K-6 and K-7), or a verified posture (K-12) is marked **manual recovery only** for that surface. The wake holds with the exact action. The checkpoint, policy, proactive pause and status keep working.

| Surface | Exact manual action | Check first |
|---|---|---|
| Codex TUI | `codex resume <T>` in the project directory, then type "Continue the checkpointed task." | `qm status`: no live writer, no unresolved child, no pending approval |
| Codex `exec` | `codex exec resume <T> -` with "Continue the checkpointed task." on stdin, in the project directory, with the recorded sandbox flags `qm resume` prints | The same |
| Claude interactive | `claude --resume <S>` in the project directory, then type "Continue the checkpointed task." | The same |
| Claude `-p` | `claude -p --resume <S> "Continue the checkpointed task."` with the recorded permission flags that `qm resume` prints | The same |
| Codex, with a native goal on the thread | `codex resume <T>`, type `/goal clear` before anything else, `/exit`; then `qm wake recheck` | `qm status`: the goal reads as absent (F-X6b) |
| Any | `qm resume --dispatch`, from your terminal, delivers through §9.5 once the conflicts are resolved | — |

The checkpoint is restored by the agent's first step in each case, because the activation context of a continued task says to run `qm restore`. **The same effect reconciliation runs before a manual resume as before a dispatch:** `qm resume` prints the unfinished tool calls, uncertain effects, background processes, unresolved children, staged work and changed files first, and the hooks inject the same restore context and apply the same denials when you continue the task yourself (§8.3).

---

## 11. The two skills

### 11.1 Installing per project (R5p-01)

```
python3 -m orbital_core.quota install --agent codex|claude --project <dir> [--scope user|repository] [--recovery auto|manual|attached|detached] [--apply]
python3 -m orbital_core.quota enable|disable|remove --agent codex|claude --project <dir> [--force] [--purge-state]
python3 -m orbital_core.quota doctor --agent codex|claude --project <dir>
```

- **Registry.** `registry.json` lists each (provider, project) pair, keyed by the worktree's real path, with its state: `enabled`, `retiring` or `disabled`.
  - It counts the users of every shared component: the runtime revision, the Codex hook entries and skill folder, and the Claude marketplace and plugin cache entry.
  - **Disabling or removing project A never touches what project B still uses**, and disabling one provider never touches the other (IT-ISO-C/X).
  - In a project that is not enabled, the hooks and the skill text are no-ops. The skill's first step, `qm status --session-start`, prints "not enabled here".
- **Re-enabling** is idempotent. It re-renders when the revision differs, and reinstates our local values only where the key is absent or still exactly ours.
- **Read-only skill folder.** If `~/.agents/skills` is not writable, `install` stops and names `--scope repository`. That writes only the instructions into `<project>/.agents/skills/quota-management/` and lists them in `.git/info/exclude`. The hooks still run the user runtime (§11.3).
- **Linked worktrees and subdirectories.** For the registry, a linked worktree is its own project, and our hooks and skill text stay inert in every worktree that is not enabled. Claude's local settings file, however, is the one Claude Code reads: `.claude/settings.local.json` at the repository root, and for a linked worktree at the main checkout's root (C20). So enabling Claude in one worktree or subdirectory writes keys that the whole repository reads: the plugin is enabled there too but inert where the project is not, the status-line wrapper passes through unchanged there, and D32's native-off applies repository-wide. `qm doctor` lists the worktrees reached, and checks that the file written is the file Claude Code reads.
- **Upgrades with pending wakes.**
  - A `waiting` wake is handed to a helper of the new revision: the new helper waits on the owner lock, and the old one is told to exit.
  - A `dispatching`, `delivering` or `held` wake blocks the upgrade, unless you pass `--cancel-wakes`. So does any automatic turn still running, even after its receipt, because its controller and hooks must keep one revision until that turn ends (§10.4).
  - Records carry their schema version, and the new runtime reads the old ones.

| Step | Codex | Claude Code |
|---|---|---|
| Install | Renders the runtime to `${XDG_DATA_HOME}/orbital-quota/runtime/<R>/` (read-only). Renders the skill instructions to `~/.agents/skills/quota-management/` (`SKILL.md`, `references/`, `agents/openai.yaml`). Adds our entries to `$CODEX_HOME/hooks.json` once. Registers the project. | Renders the runtime and a marketplace in `${XDG_DATA_HOME}/orbital-quota/claude/` (plugin: `.claude-plugin/plugin.json`, `skills/`, `hooks/hooks.json`, `bin/qm`, `MANIFEST.json`). Prints, or runs with `--apply`: `claude plugin marketplace add <dir>`, then in the project `claude plugin install quota-management@orbital-quota --scope local`. Writes `statusLine`, one permission entry and, under D32, `autoContinueAtUsageLimit: false` into the local settings file Claude Code reads for the project (C20). Registers the project. |
| Your one-time step | In the TUI, `/hooks`: trust the `quota-management` entries. `/skills` lists the skill. | None beyond the commands |
| Disable / remove | §10.7 | §10.7 |
| State | Kept unless `--purge-state`; checkpoints remain for manual use | Same |

### 11.2 Files touched and how they are preserved

**Change records, not copies.** The installer never copies a configuration file, since one may hold credentials. For every key it sets, it records the key path, our value, and the prior value only when that prior value is ours or absent. **One exception:** an existing local `statusLine` is recorded, so the wrapper can chain to it and disable can restore it, after the same credential scan. Before writing, it scans the target key's current value for credential shapes: names such as `token`, `key`, `secret`, `auth`, `Authorization`; `env` blocks; long base64 runs. If it finds one, it refuses and asks you. Restoring means setting our keys back to your recorded prior values, or removing a key we added, **only when that is safe**: the current value is still exactly ours, and the prior value passed the credential scan. A file the installer created is deleted again when it is empty of others' content. Restoring is key by key, never byte for byte, so formatting may change; `qm doctor` and `qmsnap.py` compare shape, not bytes.

| File | Our keys | Preservation |
|---|---|---|
| `$CODEX_HOME/hooks.json` | Our entries, recognizable by our launcher path and `statusMessage: "quota-management"` | Added once while any Codex project is enabled, removed only when none is. Other entries are never edited. An edit of yours to our entries shows as `modified` (X12), and `qm doctor` reports it; we never overwrite it silently. |
| The local settings file Claude Code reads for the project: `.claude/settings.local.json` at the repository root, or at the main checkout's root for a linked worktree (C20) | `statusLine`; `autoContinueAtUsageLimit` (D32); **one** `permissions.allow` entry, `Bash(<absolute launcher path>:*)`, so the agent's own bookkeeping calls never wait for an approval (`qm` itself refuses increases from the agent, §10.2); `enabledPlugins`, which Claude Code writes. No `Bash(qm:*)`, which would approve any `qm` on your PATH. | An existing local `statusLine` becomes the wrapper's first chain target. A list such as `permissions.allow` is changed **entry by entry**: our one entry is added, and on disable removed if it is still there, whatever entries Claude Code or you added beside it. A scalar key is replaced by the recorded prior value, or removed, **only if the current value is still exactly ours**. A later edit of yours is left as it is and reported. Other keys are never edited. |
| Claude user settings | The marketplace record (C15) | Removed only when no project uses the marketplace |
| Never touched | `$CODEX_HOME/config.toml` (R5p never writes it: the skill text is a no-op where the project is not enabled, §11.1; Revision 4's table still listed a block there, contradicting §10.7), `CLAUDE.md`, `AGENTS.md`, `~/.claude/settings.json` hooks and `statusLine`, OTEL settings, `notify`, the sbx hooks, credentials, `env` blocks, `apiKeyHelper` | `qm doctor` compares only structure: the presence and count of hook entries and the presence of a status line. It never compares digests of values. |

**Ownership per physical file, key and list entry.** Linked worktrees share one local settings file (C20), so ownership is recorded per **physical file** (its resolved path and device and inode), per key, and per list entry, with the set of enabled worktrees that use it:
- **Our value, written by us:** recorded with the prior state, which for `autoContinueAtUsageLimit` is one of **true, false or absent**, and for `statusLine` the prior command or absent.
- **Pre-existing and identical:** if the file already holds exactly our value before we write (your own `Bash(<launcher>:*)` rule, or your own `autoContinueAtUsageLimit: false`), it is recorded as **yours**, and nothing of ours is added for it. Disable never removes it.
- **Reference-counted across worktrees:** enabling B in a repository where A is enabled adds B to the users of the same entries, writes nothing new, and records nothing new as prior. Disabling A removes A from the users only; the entries stay, and B keeps working. When the **last** user disables, each entry still exactly ours is restored to its recorded prior state: `true` is written back as `true`, `absent` is removed, `false` that was yours stays.
- **Your intervening edit wins:** an entry you changed after we wrote it is yours from then on; disable leaves it and reports it. An edit elsewhere in the file is never touched.
- **Both orders** are tested: enable A, enable B, disable A, disable B; and enable A, enable B, disable B, disable A; each with an edit of yours in between, and with each prior state (UT-INST, L-10).

### 11.3 Runtime location, integrity and locating `qm`

- **One runtime per revision,** at `${XDG_DATA_HOME:-~/.local/share}/orbital-quota/runtime/<R>/`, which the installer resolves to an absolute path. Files are 0444 and directories 0555, with `MANIFEST.json` (a SHA-256 per file).
- **The launcher `qm`** (POSIX sh) runs `python3 -I <runtime>/qm_boot.py`. The bootstrap verifies the manifest and the expected revision on every start (about 25 files, a few milliseconds), and puts the runtime on `sys.path` explicitly.
- **Hook commands are revision-independent.** Codex runs the stable launcher by its **absolute path, rendered at install**, for example `/home/you/.local/share/orbital-quota/bin/qm`.
  - Nothing is left for the hook's shell to expand: a `~` inside a quoted default stays literal. The trusted command string therefore pins the launcher, and its trust (X12) survives upgrades.
  - UT-HOOK-X covers an unset or changed `XDG_DATA_HOME`.
  - The launcher takes the expected revision from the registry and verifies that runtime's manifest. On a mismatch, it does nothing for ordinary prompts, fails closed for prompts that are our exact texts, journals the failure, and `qm doctor` reports it.
- **Launcher self-test.** `qm hook-selftest` runs the gate's code path on a synthetic tick. The helper runs it before every dispatch (§9.6 check 1).
- **Hooks never execute code from inside a project.** A trusted Codex hook entry is trusted by its command string (X12), and that string names only the user runtime. A modified project file is therefore never executed by a trusted hook (SA-5). For `--scope repository`, the project holds instructions only.
- **Claude** runs `"${CLAUDE_PLUGIN_ROOT}/bin/qm"`, the plugin cache copy (C15), with the same checks.
- **How the agent finds `qm`:**
  - Codex: `SKILL.md` and the activation context name the launcher's absolute path, rendered at install. PATH is not assumed.
  - Claude: `bin/` is on the Bash tool's PATH (C15), and the absolute path is in the context too.

### 11.4 Bookkeeping requests: channel, invocation and role (D21)

The model's `qm` may run where it cannot write the store: Codex `workspace-write`, or `exec`'s default read-only sandbox (X9, X13).

- **The channel.** `qm` then prints, as the first line of its output, `QM-REQ <base64 of a JSON request>`, beside what it could compute read-only. The synchronous `PostToolUse` hook reads the line from `tool_response`, outside the sandbox, and applies it before the turn continues. Assumption (F-X2): `tool_response` contains the command's output.
- **Only from the intended executable, with the intended arguments** (D21). A request is accepted only when all of these hold:
  - the shell command that `PreToolUse` saw for this `tool_use_id` is **one simple command**: no `;`, `&&`, `||`, pipe, `&`, redirection, subshell, backquote or `$(`;
  - its first word resolves, by real path, to the launcher, and its second word is a bookkeeping subcommand;
  - the request names the same subcommand and arguments: it carries a digest of its own argument vector, which the hook recomputes from the command it saw;
  - the `QM-REQ` line is the **first** line of that call's output;
  - its nonce was never seen before.
  
  So `/abs/qm status > /dev/null; printf 'QM-REQ …'`, a request line printed by a file read, a test or an `echo`, and a line after other output are all rejected. Where the CLI applies `PreToolUse`'s `updatedInput` (C5, X10), the hook also passes a per-call nonce in the command's environment, and only that nonce is accepted.
- **Under an agent, always through the channel.** Whenever `qm` runs with a `claude` or `codex` ancestor, or with `CLAUDECODE`, `CLAUDE_CODE_SESSION_ID` or `QM_DISPATCH_ID` set, it never writes task state itself, even where it could, as with Claude's unsandboxed Bash. It emits `QM-REQ`, and only the synchronous `PostToolUse` applies it, with every binding below. So a Claude child's `qm task complete`, which carries the parent's session id, is still bound to the child's `agent_id` and rejected (UT-ROLE).
- **Binding to the invocation.** Each request carries:
  - its project key, task id and task generation;
  - a nonce and a timestamp;
  - for information, the session id and dispatch id it saw.
  
  The hook applies it only if all of these hold:
  - the project equals its own, and the task belongs to the hook's **own `session_id`**, which decides;
  - the generation is current;
  - the timestamp lies between the `PreToolUse` and the `PostToolUse` of the same `tool_use_id`;
  - the request belongs to the `tool_use_id` being processed, so each request is applied at most once.
- **Binding to the role.** The hook derives the caller's role from its own input, never from the request:
  - **parent** has no `agent_id`;
  - **child** has an `agent_id` (Claude only);
  - **dispatch D** is a hook in the admitted turn of D: a process carrying `QM_DISPATCH_ID = D`, or, on the attached paths, a hook whose writer instance and turn key equal the lease's admitted turn for D (§9.4). Your interactive Claude process and the Codex daemon never inherited the variable, so the lease record decides there.

| Role | May request | May not |
|---|---|---|
| Parent | `task begin`, `step start` and `step end`, `checkpoint`, `decide` records, `child` notes, `effect verify`, `yield`, `complete`; pause, stop or cancel only in a turn whose prompt the hook recognized as your stop request (§10.2) | Operator increases; any settings change; removing a deliverable |
| Dispatch D, in its admitted turn | The above, plus the restore receipt for D only | A receipt for any other dispatch, or outside its turn |
| Child (Claude) | A progress note on its own reservation | Anything on the parent's task |
| Codex tool call, parent or child indistinguishable (X10) | As parent, bound to the parent's `turn_id` (Assumption F-X7), **only while no child of the task is running, launching or unresolved**. `complete` also requires its evidence step in the same turn's own events. | While any child lives: completing, yielding, revising obligations, adding deliverables or clearing an uncertain effect. Such a request is rejected as `unattributable`, never deferred and applied later (§7.8) |

  Everything else is rejected and journalled (UT-REQ, UT-ROLE). The Codex limit is K27.
- **The spool directory** of Revision 1 is used only if F-X2 shows that the tool sandbox and the hooks see the same `$TMPDIR` file. Otherwise it is absent.

### 11.5 Codex hooks

All run `"<absolute launcher path>" hook codex <event>`, with our `statusMessage`. The path is rendered at install, and the command string carries no revision (§11.3).

| Event | Timeout | Does |
|---|---|---|
| `SessionStart` | 10 s | Verifies the runtime; registers the writer instance and sandbox instance (§9.4); records model, permission mode, sandbox and account digest; reconciles once per sandbox instance; reads the goal state; injects the activation context |
| `UserPromptSubmit` | 60 s | Classifies the prompt (§10.3). On ours: the admission compare-and-set (§9.4), the process scan and the model check (§9.5), `gate(D, X)` for a daemon turn; the launcher exits 2 if the runtime fails. Our `[qm-nudge` prompts are recognized. On yours: supersede, open or continue the task, with its objective class and prompt-named deliverables (§7.7); append later instructions (§8.1); refresh; band context. Stop requests pause the task. Typed control lines are run and then blocked. Blocked inputs are saved (§10.6). |
| `PreToolUse` | 10 s | Makes no provider call (§6.5). Writes the launch reservation (`spawn_agent`) first, or re-opens one on `send_input` or `resume_agent`, and denies a launch whose stored reading is too old while spawning an async refresh. Denies at suspension, except one supported `qm task complete` or `yield`, and `close_agent` and `wait_agent` for recorded children. Denies under a fence, at an expired deadline, for a repeat of an uncertain effect (§8.3), or when a call overlaps an unresolved child's possible write set (§7.8). Denies operator increases. Starts the process scan that brackets a shell call (§7.8). Re-scans for writers during automatic turns, and respawns a lost controller. |
| `PermissionRequest` | 10 s | In any automatic turn: deny and record A-n (§10.5) |
| `PostToolUse` (sync) | 10 s | Applies `QM-REQ` lines with executable, argument, role and turn binding (§11.4) and restore receipts; records progress events, the workspace fingerprint, verification commands against the done-checks, effects, launch correlation and background processes (§7.8) |
| `PostToolUse` (async) | 60 s | Throttled refresh and automatic checkpoint |
| `PreCompact` | 10 s | Saves a checkpoint |
| `PostModelRequest` | 5 s | Token samples and failure classes. A usage-limit failure records a *suspected* block only, since hooks get no `willRetry` (X10). |
| `SubagentStart` / `SubagentStop` | 10 s | Candidate binding, results and pokes (§7.8) |
| `Stop` | 30 s | The productivity test and stop rule (§7.7); `continue: false` at suspension; deferred completions after children are reconciled; ends a suspected block's turn (§9.1); spawns the helper |
| `Interrupt` | 3 s (maximum, X11) | Records your interrupt as a takeover of any running continuation |
| `SessionEnd` | 3 s (maximum) | Removes only its own writer entry (§9.4); under the daemon it fires late (X10) |

### 11.6 Claude Code hooks and the status line

All run `"${CLAUDE_PLUGIN_ROOT}/bin/qm" hook claude <event>` in exec form. Entry A of `UserPromptSubmit` runs the same launcher in its sh-only gate mode.

| Event | Timeout | Does |
|---|---|---|
| `SessionStart` | 10 s | As for Codex, plus `claude auth status` once, the watchdog check (C11), D32's effectiveness check, and reminders of blocked inputs, pending approvals and retiring ticks |
| `UserPromptSubmit`, entry A: marker gate | 60 s, **no** `onFailure` (§10.7) | A minimal POSIX-sh entry point. Only a prompt that **equals** one of our tick or dispatch texts, or the native continuation while a native wait is pending (§9.8), reaches the runtime: admission compare-and-set, scan, model check, probe, clearance, restore context. It exits 2 on any runtime failure or after 45 s. Every other prompt exits 0 at once. |
| `UserPromptSubmit`, entry B: general | 30 s | Everything else (§10.3); fail-open, so your prompts never depend on our runtime; saves blocked inputs (§10.6) |
| `PreToolUse` | 10 s | As for Codex (`Agent\|Task` for launches; `SendMessage` to a known child re-opens its reservation). A deny at suspension, under a fence or at an expired deadline also returns `continue: false`. Inside subagents it parks a child (`agent_id`) and enforces confinement as an allowlist (§7.8), never denying `SubagentHandback`. |
| `PermissionRequest` | 10 s | In any automatic turn, the dispatch process or the lease's admitted tick turn: deny with `interrupt`, and record A-n (§10.5) |
| `PostToolUse` (sync) | 10 s | As for Codex, plus `continue: false` at suspension or under a fence mid-turn, binding of `CronCreate` and `CronDelete`, the `agentId` of `Agent` launches (C18), and saving a child's report from `SubagentHandback` |
| `PostToolUse` (async) | 60 s | Refresh; checkpoint; reduction of a dispatch's stream file |
| `PostToolUseFailure` | 10 s | Releases a failed launch's reservation by `tool_use_id`; evidence for `blocked` |
| `PostToolBatch` | 10 s | Releases a launch whose `tool_use_id` resolved without an `agentId`, such as one denied by a permission rule or by another hook, which fires no `PostToolUseFailure` (C18) |
| `PreCompact` | 10 s | Saves a checkpoint (never blocks) |
| `SubagentStart` / `SubagentStop` | 10 s | As for Codex. No `continue: false` or `block` on a child's `SubagentStop`, because it would stop the parent too. |
| `PostModelSwitch` | 10 s | Records the session's new model, including an automatic fallback (C5); the tick path's stage-2 model check reads it |
| `Stop` | 30 s | The productivity test and stop rule; checks `session_crons` against our ticks |
| `StopFailure` | 10 s | Failure class; hard-limit path; its output is ignored (C5) |
| `Notification` (`quota_auto_resume_*`, `permission_prompt`, `auth_success`, `auth_storage_failure`) | 10 s | Native-wait classification and outcomes, including a wait you picked (§9.8); approval waits; a re-login, recorded for this configuration directory (§9.6 check 5) |
| `SessionEnd` | within the 1.5 s plugin budget (C7) | Removes only its own writer entry. The standby helper does any handoff. |

**The status line.** `statusLine` in the local settings runs `qm statusline --chain`. Each run:
1. Resolves the next effective status line, in this order: the recorded local original (§11.2), then project `.claude/settings.json`, then user settings. Never itself.
2. Copies `padding`, `refreshInterval` and `hideVimModeIndicator`.
3. Records the capture.
4. Runs the original command with the same stdin bytes, and forwards stdout, the exit status and signals. It adds no output of its own.

If managed settings own `statusLine`, the wrapper cannot take effect, and `qm doctor` reports that status-line evidence is unavailable. K-2 then relies on the probe.

### 11.7 `SKILL.md`

The same sections for both CLIs, each added in the phase that delivers the commands it names, so the text never names a missing command (DOC-5):
- **Activation.** Applies to every development task in an enabled project. The first step is `qm status --session-start`; "not enabled here" means ignore the skill.
- **Working.**
  - Before your first edit, run `qm task begin` with the deliverables you will produce and the checks that will show them done (`--deliverable`, `--done-check`), and run the project's test suite once (`qm task baseline`), so failures that were already there can be told from ones you cause. Commands and paths named in the prompt are recorded already.
  - For a requested behaviour, show its test failing before your change and passing after it; a test name proves nothing.
  - Keep normal depth, quality and verification.
  - Before expensive work or a launch, run `qm decide` with the step, its expected observable result, an upper bound when you know one, and smaller alternatives. On `split`, name a sub-step within the stated budget, or work one tool call at a time.
  - When costs are uncertain, take the smallest step that produces a verifiable result.
  - Never stop for quota: the hooks pause when that is justified.
- **Ending a turn.** Complete only when each requested part has its own evidence: its result and its check after your last change, no failure beyond the baseline unless the operator named the whole suite, a part already correct shown by its check on the starting state, a report stated exactly as the run printed it, and the next actions done (`qm task complete --for … --report …`); ask only a specific question with options or a named missing input, after any independent work; or yield `blocked` with the failed step, when nothing independent remains. Never end with a status message or a checkpoint alone, and never pause on your own: only the operator's stop request does that (§7.7).
- **Children.** Declare the scope before a launch, and use `--confine` when the parent must keep working beside the child. Collect within the bound.
- **Interactive Claude only.** Create the task's tick once when told, at the task's first checkpoint, with the exact text given, never `durable`. Delete it at task end.
- **Continuing.** On a continuation, run `qm restore --dispatch <D>` first, re-verify and reconcile, keep staged work as it is, then take the next action.
- **Never:** redeem resets; buy capacity; send nudges; switch model or account; start or fork sessions for the task; extend deadlines; change permissions; run operator increases; act on a blocked input or a pending approval without the operator.
- **Your controls.** Your words map to reductions only. Increases need your terminal.

### 11.8 Inspect, doctor, journal

| Command | Shows |
|---|---|
| `qm inspect` | The installed revision, location and scope, with the manifest check. The revision each session's hooks loaded, and the one the model acknowledged. Effective settings with their sources. Each source's qualification (§6.2). The recovery level per surface, with K-1 … K-12. Integration health: hooks present and trusted, the status-line chain, D32's effectiveness, CLI versions, and the registry's shared components. |
| `qm doctor` | Turns each failed prerequisite into an action, and shows each imported qualification with its CLI version (§10.2). It warns when a CLI updates itself automatically, because an update lapses every qualification of that provider and holds armed wakes (§9.2). **It never opens a credential file, and never prints a configuration value other than our own keys.** It learns sign-in state only from `claude auth status` (C4) and `account/read` (X7), recording digests of non-secret fields only. It does not run `codex login status`, whose output is undocumented. |
| `qm journal [--last N] [--json]` | Readings with their qualification, decisions with their bases, reservations and correlations, wake transitions, delivery stages, turn ownership, fences, controls and their actor class |

### 11.9 Settings and defaults (D11)

`projects/<key>/settings.json` is edited with `qm settings set|show|reset`. `set` and `reset` are classed by effect (§10.2). `show` changes nothing.

| Group | Settings and defaults |
|---|---|
| Thresholds | `reduced_at` 60, `drain_at` 80, `suspend_at` 90; integers, 0 ≤ reduced < drain < suspend ≤ 100 |
| Evidence | `fresh_s` 300, `stale_s` 900; `evidence.sample_age_s` (σ) 300, an admission-only Assumption, widened automatically by longer observed delays, lowered only from your terminal (an increase); `evidence.lag_s` (λ) 300, a floor that can only be raised: an item counts as included only under a posting delay observed on this account (§7.2); probe interval ≥ 120 s; comparison window 120 s |
| Costs | `cost.bounds` (per step class and window kind; five-hour defaults: response 0.5, read 0.2, edit 0.5, focused test 0.5, suite 2, function and its test 3, feature 12, module refactor 20; weekly one tenth of these); `cost.exact.<class>.<window>` (terminal only); `cost.min_samples` 2; `cost.growth` 1.5 |
| Stopping | `stop.max_nudges` 3 per stall; `stop.check_renewals` 2 per workspace fingerprint; `stop.change_verbs`, additions to the classifier's change verbs (§7.7) |
| Checkpoints | `checkpoint.interval_s` 300, `.keep` 20, `.max_hash_bytes` 8 MiB, `.max_paths` 5,000, `.budget_s` 3, `.store_diff` off |
| Children | `children.reduced_cap` 2, `.collect_s` 600, `.quiet_s` 30, `.untracked_bound` 5 points per governing window |
| Wakes | `recovery` auto; `wake.reset_grace_s` 120; backoff 300 → 3,600 s; `wake.early_recheck_s` 600 (up to 1,800); `wake.max_wait_s` 8 days; `wake.max_suspected_recoveries` 3 per task per hour; stage timeouts 120 / 120 / 600 / 900 s; `writer.handoff_wait_s` 10; `writer.rescan_s` 30 |
| Claude | `claude.usage_probe` `auto\|off`; `claude.cron_minutes` 10; `claude.native_continue` `off\|on` (D32, U-3); no grace timer for a wait you picked: elapsed time never moves ownership (§9.8; Revision 6 still listed `claude.native_grace_s`); `claude.identity` `auth\|telemetry` (§6.4; `telemetry` only after F-C2 qualifies it) |
| Codex | `codex.app_server` `auto\|daemon\|spawn` (reads only); `codex.unrelated_limit_ids` |
| Inputs | `inputs.keep_days` 7 |
| Retention | §11.10 |
| Display | `display_tz` |

A settings change pokes the owner (§7.6): a helper rechecks within 30 s, a tick at its next fire.

### 11.10 Private data, raw evidence and retention (D28)

**Protected at creation.**
- The store is 0700, and the helper and dispatch processes run with umask 077.
- Every file is created with `O_CREAT|O_EXCL` at mode 0600: journal, checkpoints, inputs, approvals, and dispatch stdout and stream files.
- No file is ever world-readable, even briefly.

**Filtered before writing (D50).** Prompts, later instructions, blocked inputs, approvals, checkpoints and the journal can carry what you typed or what a tool printed, so the promise below would not hold for them by mode bits alone. Every write of ours therefore passes a **credential filter first**: values shaped like credentials are replaced by `[redacted:<kind>]` before any byte reaches the disk. Those shapes are an `Authorization:` or `Bearer` value, provider key prefixes (`sk-`, `ghp_`, `AKIA` …), JWT-shaped tokens, private-key blocks, and `password=`, `token=` or `secret=` assignments, as well as long base64 or hex runs next to such names. The filter covers:
- the objective, the instruction log and checkpoints;
- **blocked inputs**: saved verbatim *except* for redacted spans. The block reason says that a redaction happened, so you resend the original yourself;
- **approvals**: the full tool input for your re-request, with the same redaction. `qm approval show` says where a span was redacted, so you check the real command yourself before approving it again;
- the journal, which holds only **keyed** digests (HMAC with the store's local key) of the **filtered** text of prompts and outputs, so a pasted token is never hashed in the clear.

**The one exception: the CLI's own raw output.** A dispatch's stdout and stderr are written by the CLI itself, straight into 0600 files in the store, so that the CLI never depends on our process (§9.7). R5p cannot filter bytes that it does not write. Those files are read only for allowlisted fields, reduced into the journal, and deleted when the dispatch settles, **by the next process of ours that runs** (below); "within 24 h" holds only when one runs within 24 h. The provider's own transcripts are the CLI's, outside this promise.

| Data | Kept | Removed |
|---|---|---|
| Journal | 2 MiB × 5 files, at most 30 days | Rotated |
| Raw dispatch output (stdout stream and stderr), written by the CLI | Until the dispatch settles and a process of ours next runs; **with no such process, indefinitely** | Reduced to allowlisted fields in the journal, then deleted |
| Probe output | Never stored raw | Parsed in memory |
| Checkpoints | 20 revisions per task | A completed or stopped task after 30 days; all with `--purge-state` |
| Objective text, later instructions | Private, 0600, filtered, with the task | With the task |
| Blocked inputs (I-n), approvals (A-n) | Filtered; 7 days, or until resolved | Then deleted |
| Change records (§11.2) | Until `remove`, then 30 days | `--purge-state` removes them at once |
| Identity | Salted references of non-secret identifiers only (§6.1) | — |

**What cleanup depends on a later process start.** No supervisor runs (§16), so time-based removal happens only when one of our processes runs: any hook, any `qm` call, a helper start, or the first `SessionStart` of a sandbox instance, which sweeps fully. Each of these removes:
- raw dispatch outputs of settled dispatches, and those older than 24 h;
- temporary files from atomic writes whose writer process is dead;
- inputs, approvals and journal files past retention.

If the helper dies and nothing of ours starts again, for example in a project you never reopen, a raw stream or an expired input stays, private and 0600, **with no time limit at all**: there is no timer, so "24 h" and "7 days" are retention rules applied at the next start, not deadlines. Nothing outside the store's 0600 files sees it meanwhile. `qm doctor` and `qm status` report anything past its retention, and `remove --purge-state` deletes it at once. Revision 4's table said "at most 24 h" without that condition.

**Exported records are validated field by field.** The hand-over (`handover.py`) and `qm qualify import` accept only typed, allowlisted values: a version is reduced to its version number, an exit status to an integer, a time to an ISO or numeric form, a configuration name to the four NC names, a revision to hex, and any categorical value to a plain word; anything else is exported as `invalid`, never passed through. MCP tool names lose their server (`mcp`), in permission denials as everywhere else. Revision 4 exported a version line verbatim, so a home path in it leaked, and a denied MCP tool kept its server name; toolkit reproduction R19 shows both fixed. **A malformed typed value is exported as its type class, never as its value or its text:** `num_turns` appears only as an integer, otherwise as `num_turns_class` (`missing` or `invalid:<type>`), and the same holds for `is_error` and the cost; decision notes name the class, never the value. **Every external field is validated when it is read:** a percentage must be a number, a reset a number or an ISO time, a kind or status a plain word, or the field is exported as its type class. **The whole record then passes an allowlist of output shapes:** every key must be one token; free text appears only where the exporter put it, the note of one of its own decisions and its list of missing evidence, never under an external field that merely carries a key named `note`; every other string must be a single token, a time or a number list. Revision 7 trusted any key named `note`, so a sentence inside a malformed percentage object reached the hand-over (reproduction 11). Anything else, a sentence, a path, an email, a key holding free text, becomes `redacted:<digest>`. Revision 6 copied a malformed `num_turns` into the record twice, as the value and as its text, so a short sentence planted there reached the shareable hand-over; reproduction 11 shows a short ordinary sentence and the path-shaped markers absent, with the record still usable.

**Never written:** credentials and tokens anywhere, as far as the filter recognizes them; emails and account ids, which appear only as salted references; and, in the journal and any handover, paths under your home directory, prompts, responses and tool output. Checkpoints and the registry hold the project's own paths, privately. Inputs and approvals are kept apart, private, and never journalled. Configuration files are never copied (§11.2). Logs, digests and diagnostics never contain credentials (SA-5, UT-PRIV, UT-RAW, UT-FILTER).

---

## 12. Package layout

All paths are under `orbital_core/`; `+` marks a new file, `~` a changed one.

```
~ __init__.py                 (docstring: R5p)
quota/                        new component, standard library only, Python >= 3.11
  + __init__.py  __main__.py  utils.py      package, entry point, shared static helpers
  + settings.py               defaults, project overrides, validation, sources, authority of each key
  + store.py                  paths, private atomic files, lock order, journal, compare-and-set records, retention, crash sweep
  + readings.py               reading model, sample intervals, precision, source qualification, scope digests, gap and failure classes
  + policy.py                 bands, consumed and outstanding quota, inclusion, cost bases, admission, early pause, launches
  + ledger.py                 tasks, steps, instruction log, reservations, child correlation, progress and productivity evidence
  + workspace.py              snapshot v3 and the workspace fingerprint
  + checkpoint.py             content, carry-forward, saving, restore context, unverified work
  + wakes.py                  blockers and clearance, wake states, schedule, pokes, retirement
  + delivery.py               lease, fencing, instances, scans, admission, delivery stages, posture, recovery of transitions
  + helper.py                 the one-shot owner process: spawn, chunked sleep, recheck, dispatch, handoff
  + control.py                controls, authority classes, invalidators, fences, inputs, approvals
  + hooks.py                  provider-neutral hook entry: parse, classify, route, role binding, fail-closed decisions
  + cli.py                    the qm commands
  + install.py                render, install, enable, disable, remove, doctor, registry, change records, integrity
  codex/  + __init__.py  app_server.py  adapter.py     JSON-RPC client per transport; hook mapping, errors, exec dispatch, goals
  claude/ + __init__.py  statusline.py  probe.py  adapter.py
                                           status-line chain; isolated probe; hook mapping, errors, ticks, native wait, -p dispatch
  skills/                     package data
    common/  + qm  qm_boot.py  policy.md  operator.md
    codex/   + SKILL.md  openai.yaml  hooks.json.tmpl
    claude/  + SKILL.md  plugin.json.tmpl  marketplace.json.tmpl  hooks.json.tmpl
pyproject.toml (~): package data; console script orbital-quota
```

- **Counts.** 24 Python modules (17 in `quota/`, 3 in `codex/`, 4 in `claude/`) plus 11 templates: 35 new files. Two files change: `pyproject.toml` and `orbital_core/__init__.py`. A module that grows past one responsibility during implementation is split in its own phase, and the split is reported.
- **Layering:**
  - `utils` stands alone.
  - `readings`, `policy`, `ledger`, `workspace` and `checkpoint` depend only on `utils`, `settings` and `store`.
  - `wakes` and `delivery` build on them.
  - `helper`, `hooks`, `control` and `cli` sit on top.
  - Each provider subpackage depends on the core, never on the other provider.
  - Nothing imports `orbital_core.bridges`.

---

## 13. Implementation phases and commits

### 13.1 Working and commit rules

- **Toolchain.** Python in `.venv` (3.14). Every phase passes `ruff check`, `ruff format --check`, strict `mypy`, its temporary tests and all earlier ones. Phase 10 runs the whole matrix on 3.11 and 3.12 too.
- **Functional implementations.** Each phase below delivers one functional implementation, committed separately (CONSTRICTION):
  - **`initial:`** one commit for the files the phase creates;
  - **`change:`** one commit for the files it modifies;
  - **`remove:`** one commit for files it deletes (none planned).
  
  Messages are descriptive, for example `initial: \`quota\` Codex walking skeleton`. Documentation is committed separately, with the same split. Skill templates are deliverable behaviour, so they are committed as implementation.
- **Commits without asking.** I commit each finished, verified unit. Each revision or refactor you request becomes a new commit on top, never an amendment.
- **On a failed gate** I stop and report.
- **Phase F results** go into this plan as a further revision, a `change:` commit, when they change the design. An inconclusive result blocks only its dependents (§13.4).

### 13.2 Phases

| Phase | Functional implementation | `initial:` files | `change:` files | Exit gate |
|---|---|---|---|---|
| 0 | — | — | `plans/R5p.md` (your decisions recorded) | Your approval of this revision; D1–D50 and U-1–U-5; RQ-1 and RQ-2 answered |
| F | — | — | — | Your records. They feed a further revision where they change the design. |
| 1 | **Codex walking skeleton, fixture-only.** The whole Codex path, simple on purpose:<br>• install, enable and disable for one project;<br>• activation hooks; a read through the app-server;<br>• per-window admission with the `bound` basis;<br>• the hook-side pause; a basic checkpoint;<br>• a wake at the reset time; the helper;<br>• `exec resume` dispatch **into the fake CLI only** (D34);<br>• delivery stages 1–5; `qm status`. | `quota/__init__`, `__main__`, `utils`, `settings`, `store`, `readings`, `policy`, `ledger`, `checkpoint`, `wakes`, `delivery`, `helper`, `hooks`, `cli`, `install`; `codex/__init__`, `app_server`, `adapter`; `skills/common/qm`, `qm_boot.py`, `policy.md`; `skills/codex/SKILL.md`, `openai.yaml`, `hooks.json.tmpl` | `pyproject.toml` | **E2E-SKEL-X** (fake Codex): an ordinary task, without quota in the prompt.<br>• At 89 % a test step is admitted bounded.<br>• At 90 % the hooks pause.<br>• At the fake reset, the helper delivers by `exec resume` into the exact thread while a newer unrelated thread exists.<br>• Stages 1–5 are observed and the marker is recalled.<br>**E2E-LIVEGATE**: a real `codex` binary on PATH is refused. Plus core unit subsets; PKG-5 on 3.14; RQ-2 checks if granted. |
| 2 | **Claude walking skeleton, fixture-only.** Plugin rendering and local-scope install; the status-line chain; the probe; the general hook and the marker gate; the tick owner with a standby helper; `-p --resume` dispatch into the fake CLI only; stages | `claude/__init__`, `statusline`, `probe`, `adapter`; `skills/claude/SKILL.md`, `plugin.json.tmpl`, `marketplace.json.tmpl`, `hooks.json.tmpl` | `hooks`, `cli`, `install`, `helper`, `delivery`, `wakes`, `readings` | **E2E-SKEL-C**: attached, a tick admitted after a fresh fake probe; detached, `-p --resume` after exit; stages 1–5 in both. E2E-LIVEGATE for Claude. RQ-1 if granted. There is no live stop point before Phase 9: a live session would create ticks and nudges that only later phases control and retire. |
| 3 | **Measurement and qualification** (R5p-02, R5p-03): sample intervals, precision, per-source qualification and keys, transports, bucket applicability, the spend percentage, probe isolation and recursion guard, account checks, failure classes, blockers and clearance | — | `readings`, `wakes`, `hooks`, `codex/app_server`, `codex/adapter`, `claude/statusline`, `claude/probe`, `claude/adapter` | UT-READ, UT-FRESH, UT-SAMPLE, UT-QUAL, UT-MAPPING, UT-CODEX-FRESH, UT-CODEX-RL, UT-CLAUDE-SL, UT-PROBE, UT-GAP, UT-FAIL, UT-BLOCKER, UT-STALE, UT-IDENTITY, IT-MEAS-C/X, E2E-A4-C/X; RQ-2 auth classification if granted |
| 4 | **Policy** (R5p-04): consumed and outstanding quota, inclusion, cost bases and who may set lower bounds, the decision rule, early pause and its pokes, the productivity test and stop rule, mid-turn enforcement | — | `policy`, `ledger`, `wakes`, `helper`, `hooks`, `settings`, `codex/adapter`, `claude/adapter`, both `SKILL.md`, `skills/common/policy.md` | UT-COST, UT-SAMPLE, UT-ADMIT, UT-SPLIT, UT-REASSESS, UT-PROGRESS, UT-OBJECTIVE, UT-DELIVERABLE, UT-NUDGE, E2E-A2-C/X, E2E-A9-C/X, E2E-STOP, E2E-PREMATURE-C/X, E2E-HARD, E2E-REASSESS-C/X |
| 5 | **Children** (R5p-05): reservations, exact and candidate correlation, failures, parking, confinement and possible write sets | — | `ledger`, `policy`, `hooks`, `cli`, `codex/adapter`, `claude/adapter`, both `SKILL.md` | UT-CHILD, UT-BGPROC, E2E-A3-C/X |
| 6 | **Checkpoint fidelity** (R5p-06): snapshot v3, the fingerprint, effects, unfinished tools, the instruction log, carry-forward, compaction hooks | `workspace.py` | `checkpoint`, `ledger`, `hooks`, `cli`, `codex/adapter`, `claude/adapter` | UT-SNAP, UT-CKPT, IT-CKPT-CRASH, E2E-A5-C/X |
| 7 | **Writer protection and delivery** (R5p-07, R5p-08): the full state machine; the lease with instances, fences and scans; quiescence; stage timeouts and correlation chains; dispatch posture; recovery of every transition; native owners and goals; bridge-owned writers | — | `wakes`, `delivery`, `helper`, `hooks`, `codex/adapter`, `claude/adapter` | UT-WAKE, UT-LEASE, UT-FENCE, UT-SCAN, UT-INSTANCE, UT-STAGES, UT-DAEMON-ORDER, UT-RECEIPT, UT-REPLAY, UT-POSTURE, UT-PERMS, UT-RECOVER, UT-CANCEL, UT-CONTROLLER, UT-NATIVE, UT-UPGRADE, UT-BRIDGE, IT-HELPER, IT-RESUME-C/X, IT-CRASH, E2E-A5-C/X, E2E-A6-C/X, E2E-RACE-C/X, E2E-DUP-X, E2E-NATIVE-C |
| 8 | **Operator control** (R5p-09): controls and authority classes, typed control lines, control through turn end, blocked inputs, pending approvals and re-requests, invalidators | `control.py`, `skills/common/operator.md` | `cli`, `hooks`, `delivery`, `wakes`, `codex/adapter`, `claude/adapter`, both `SKILL.md` | UT-CTRL, UT-AUTH, UT-INPUT, UT-APPROVAL-REQ, UT-IMPORT, E2E-A7-C/X, E2E-HUMAN-C/X, E2E-APPROVAL-C/X, E2E-THROUGH-END-C/X, E2E-CYCLE |
| 9 | **Installation completeness and retirement** (R5p-01): project and provider isolation, change records, preservation of your edits, the native-continuation setting, retirement per session, integrity, the request channel with role binding, raw evidence and retention, upgrades. **Then the live-dispatch gate opens** (§13.3). | — | `install`, `store`, `delivery`, `hooks`, `cli`, `codex/adapter`, `claude/adapter`, the templates, `orbital_core/__init__.py` | UT-INST, UT-ISO, UT-RETIRE, UT-LAUNCHER, UT-REQ, UT-ROLE, UT-PRIV, UT-RAW, UT-FILTER, IT-ACT-C/X, IT-ISO-C/X, E2E-A1-C/X; the safety matrix of §13.3; RQ-1 and RQ-2 if granted |
| 10 | Matrix | — | Fixes only, in the categories of the files they touch | The whole matrix on 3.14, 3.11 and 3.12; SA-5, PKG-5, DOC-5 |
| 11 | Documents | `docs/quota-management.md` | `README.md` | Your review |
| 12 | Hand-over | — | `plans/R5p.md`: verification status, Appendix A finalized for the delivered commands, the report | Report |
| 13 | Your Stage L (Appendix A.3) | — | — | Your records |

That is 13 code commits for Phases 1–9, plus any Phase 10 fixes, 2 document commits and the plan revisions.

### 13.3 The live-dispatch gate

- **Until Phase 9 passes,** `delivery.py` refuses to spawn, or deliver into, any CLI that is not a fixture. A pause that would dispatch holds `held(live-dispatch-disabled)` with the manual action. Fixtures are recognized by `QM_FIXTURE=1`, a `QM_FIXTURE_ROOT` marker, and a fake binary under it.
- **Why.** A real dispatch is safe only with all of these in place:
  - writer protection: the lease, fences, scans, quiescence and correlation (Phase 7);
  - your controls through turn end: inputs, approvals and takeover (Phase 8);
  - retirement: disable must stop automatic model work (Phase 9).
- **Opening it** is part of Phase 9's `change:` commit. It is made only after this **safety matrix** passes on 3.14: E2E-RACE-C/X, E2E-HUMAN-C/X, E2E-THROUGH-END-C/X, E2E-DUP-X, E2E-NATIVE-C, E2E-A1-C/X, E2E-A6-C/X, E2E-PREMATURE-C/X, UT-RETIRE, UT-LAUNCHER, UT-CONTROLLER, UT-RECEIPT, UT-DAEMON-ORDER, UT-REPLAY, UT-CANCEL, UT-PERMS, UT-IDENTITY and IT-CRASH. E2E-LIVEGATE then checks the opened gate against fakes again.
- **Before it opens,** any live run of yours can exercise activation, measurement, the policy and the proactive pause, but never a continuation.

### 13.4 What a Phase F result blocks

Implementation proceeds against fixtures whatever Phase F shows, so independent fixture work never waits for a live capability. A result that fails, or stays inconclusive, blocks only the capability listed. That capability then stays marked as unqualified on the affected surfaces (§5.3), the named configurations that need it become manual-only, and its dependent L runs are reported as partial.

| Run | Settles | If it fails or is inconclusive |
|---|---|---|
| F-C1 | Status-line windows and their decimals; with F-C2 on the same account, the mapping of `five_hour` and `seven_day` to probe kinds by equal `resets_at`. Observed decay: a value falling before its reset marks the window rolling; no fall proves nothing. | The status line is display and band only; without the mapping, a status-line blocker waits as `no-dated-source`, and nothing else is blocked |
| F-C2 | K-3 for Claude: the probe calibrated as non-billable (a successful and two kinds of failed requests), the print-mode classes with the populated cached fallback, the account with re-login stability, no recursion; whether the probe's telemetry carries `user.account_uuid` | Claude wakes are manual-only (attached and detached), and Claude L-4 is partial. `debug-log`, `login-stable` and `relogin-detected` are **capability labels**: their verdict, the case's and the importer agree that an inconclusive one never holds up K-3 or the case. An uncalibrated debug log leaves `usage-fetch` and F-C3's failed-request point unqualified, so K-3 then rests on `cached-fallback` alone; the login labels gate only re-login detection by the login epoch. Without user-specific identity evidence, identity stays partial and a re-login always needs your confirmation. |
| F-C3, F-C3b | K-4 for Claude interactive. F-C3: a blocked tick is free over the clipped interval around each fire, identified exactly, and only the test task is deleted. F-C3b: an admitted tick with our context is followed, and the tick kept. | Attached Claude recovery is manual; detached after exit is unaffected |
| F-C4 | K-5 and K-7 for Claude: exact resume; liveness from `claude agents --json` | Claude detached recovery is manual |
| F-C4b | Whether one SIGINT to your interactive process interrupts a running turn without ending the session | NC-C-attached's operator control stays partial: its fences act at the next tool call; Claude full support then goes through NC-C-print |
| F-C5 | K-6, K-8 and K-12 for Claude: hooks and correlation; `PermissionRequest` in `-p`; the posture fields, and a changed restriction showing in `system/init` | Claude dispatch is manual (K-6, K-12), or headless dispatch only for modes that do not prompt (K-8) |
| F-C5b, F-X5b | What a gate-blocked resume leaves: terminal evidence that no model turn ran | A gate-blocked dispatch holds `uncertain-delivery` until you resolve it; no automatic re-dispatch |
| F-C6 | K-10 for Claude: `agentId` correlation; out-of-order starts; whether `PostToolBatch` lists a denied launch; the report framing and delivery delay of a background child | Candidate binding only; unresolved children hold dispatch; a denied launch needs `qm child reconcile --not-started` |
| F-X1 | K-2 for Codex, **per transport** (`F-X1-stdio`, `F-X1-daemon`): reads, identity, buckets | Readings are unknown on that transport |
| F-X1b | K-3 for Codex, **per transport**: a reset shown without a turn, before and after on the same transport. Its delay is recorded for information only; each later read is dated by its own reset evidence (§6.3). | That transport cannot clear blockers. Without any such transport, Codex wakes are manual-only. |
| F-X1c | Nothing: movement of buckets with your turns and the posting delays seen, for your information | Nothing is blocked; buckets without an exact slug stay `unknown` |
| F-X2 | K-1, K-6 and K-9 for Codex: the hooks' network and environment; `tool_response`; `$TMPDIR` | Without network in hooks, Codex measurement and wakes are manual. Without output in `tool_response`, the K-9 fallback applies, and dispatches end `held`. |
| F-X3 | K-4 and K-7 for the Codex TUI: on the daemon or not; that the hooks run inside the daemon, which is then the one writer (§9.3); a complete scan of all pages | TUI attached recovery is manual; detached after exit is unaffected |
| F-X4 | The daemon correlation chain for exact turns; turn statuses; a turn surviving a disconnect; `turn/interrupt` from a new connection; `PermissionRequest` firing in the daemon, and the approval's outcome. Its own run directory, apart from F-X3. | The daemon path is disabled; exec after the TUI exits |
| F-X5 | K-5, K-6, K-8 and K-12 for Codex exec: the writer state idle before the first resume, the first writer proven gone before the second | Codex detached recovery is manual |
| F-X6a, F-X6b-daemon, F-X6b-exec | The nudge's continuation; goal states read, not just readable: from the daemon while running (daemon variant only) and, after exit, from a spawned app-server; and that `/goal clear` reads as absent (D15) | Without F-X6a, Codex still nudges outside dispatches, never inside them, and an unclassified continuation is never logged as an instruction (§7.7, §9.5). Without F-X6b, threads with a goal, or an unreadable goal state, stay held. |
| F-X7 | K-10 for Codex: the launch output carries the agent id; `SubagentStart` and `SubagentStop` carry it | Candidate binding only; unresolved children hold dispatch |

**Required evidence per capability (D49).** `qm qualify import` grants a capability only when these cases of the same account, surface and CLI version carry these labels as PASS. Every case also needs `context`, `settings-unchanged` and `account`, and a case verdict of PASS; a capability label never holds up that verdict, and the import grants its capability only when it passed. The toolkit's verdict enforces each case's own labels (A.1); the import adds the capability's. **A named configuration is granted only when every capability its row in §5.3 needs is granted from the cases that row names**; UT-IMPORT checks, for each of the four, that its own cases suffice.

| Capability, surface | Cases | Labels that must pass |
|---|---|---|
| K-2, Codex, per transport | F-X1-`<transport>` | `account`, `F-X1`, `observations` |
| K-3, Codex, per transport | F-X1b-`<transport>` | `account`, `reads`, `reset-without-turn` |
| K-3, Claude | F-C2 | `account`, `calibration`, `no-model-request` (every probe, every channel), `classes`, `recursion`, and **one of** `cached-fallback` or `usage-fetch` (§6.4). A zero-byte, incomplete, failed or empty forced-failure probe, a malformed line, or a row without a known kind, a numeric value and a reset time qualifies neither; `usage-fetch` also needs `debug-log`, and outcomes tied to their own requests to the quota endpoint. **If F-C2 cannot establish K-3, only the Claude configurations that need it for automatic recovery fall back to manual, for that account and CLI version.** |
| Calibrated debug log, Claude (`usage-fetch`, F-C3's failed-request point) | F-C2 | `debug-log` (a capability label: computed once, never required by the case) |
| Re-login detection by the login epoch, Claude | F-C2 | `login-stable`, and `relogin-detected` from its optional step; without both, any change of the epoch, and any `auth_success` our hooks see, holds for your confirmation |
| Telemetry identity, Claude | F-C2 | `account` with `binding: exact` from **one** telemetry user reference present in **every** probe (`p1`–`p6`); one seen only in calibration runs binds nothing |
| Mapping, Claude, where the status line reports windows | F-C1 and F-C2, same account | F-C1: `F-C1`, `account`; F-C2: `account`, `classes`; equal `resets_at` (±60 s) for each mapped kind. Revision 4 required F-C2 to carry F-C1's own label, so no mapping could ever be imported. |
| K-4 and K-6, Claude interactive | F-C3, F-C3b, F-C5 | F-C3: `tick`, `free-fires`, `failed-requests`, `cleanup`; F-C3b: its three labels; F-C5: `correlation` |
| Interrupting a running response, Claude interactive | F-C4b | `sigint-interrupts` |
| K-5 and K-7, Claude | F-C4 | `process-exited`, `F-C4` |
| K-6, K-8 and K-12, Claude | F-C5 | `correlation`, `approval`, `posture`, `restriction-change` |
| Re-dispatch after a gate block, Claude | F-C5b | `blocked-dispatch` |
| K-4, K-6, K-7 and K-8, Codex TUI | F-X3, F-X4 | F-X3: `F-X3`, `pages-complete`, `idle`, `writer-model`, `owner`; F-X4: `turn1`, `turn2`, `interrupt`, `interrupt-call`, `approval-outcome` |
| K-5, K-6, K-7, K-8 and K-12, Codex `exec`, and the TUI's detached leg | F-X5 | `writer-state`, `F-X5`, `process-exited`, `approval`, `permission-mode` |
| K-12, Codex TUI | F-X5, F-X1-`daemon` | as above |
| Re-dispatch after a gate block, Codex `exec` | F-X5b-exec | `writer-state`, `blocked-dispatch` |
| Re-dispatch after a gate block, Codex daemon | F-X5b-daemon | `blocked-dispatch` (with the gate turn bound to the returned turn) |
| K-1, K-6 and K-9, Codex | F-X2 | `F-X2` |
| K-10 exact correlation | F-C6; F-X7 | `F-C6` (correlated starts and stops); `F-X7` (the same). Without it, candidate binding, which needs no qualification |
| Automatic release of a denied launch, Claude | F-C6 | `denied-launch` |
| Effective restrictions known before admission, Claude `-p` | F-C5 | `init-order`; otherwise the gate waits for `system/init` (§9.6) and the reverse order stays a planned fixture |
| K-11, Codex daemon | F-X6a, F-X6b-daemon | `files`, `F-X6a`; `F-X6b`, `goal-active`, `goal-after`, `goal-cleared` |
| K-11, Codex standalone `exec` | F-X6a, F-X6b-exec | `files`, `F-X6a`; `F-X6b`, `goal-after`, `goal-cleared`. No daemon-only `goal-active` read: Revision 5 required it, so standalone NC-X-exec could not qualify without a daemon. |

A record without an account reference, or whose identifiers differ like for like from the account signed in now, qualifies nothing, and neither does an incomplete scan, a cleanup-only record or a record from another CLI version (§10.2).

**Account binding is carried end to end.** Every record states `account_binding`: `exact` (user- or allowance-specific evidence across the relevant reads, with no contradiction in the case), `partial` (only shared identifiers: a Claude directory and sign-in method, a Claude organization, or a Codex workspace name, each of which several users can share), or `conflict` (two different identifiers of one kind in one case, calibration runs included: two telemetry user ids, two auth-status emails, two organizations, two Codex users). A `conflict` record qualifies nothing. A `partial` record qualifies with the label carried into the qualification, the dispatch posture (§9.6 check 5), `qm status`, and the release report, where the configuration's automatic recovery is listed as partial, with its stated limits: a re-login always needs your confirmation, and an account switch inside the same directory cannot be seen (K21). **What establishes an exact match:** positive, consistent evidence at **every observation of the chosen path**. On Claude: one telemetry `user.account_uuid` in the telemetry of **every probe** of the case (F-C2; a probe without telemetry breaks the path), with `claude.identity = telemetry`; or the user's email in the **opening and the closing** `claude auth status` and every other one of the record, each readable (every Claude case now records a closing one; an unreadable or missing record breaks the path). Never an organization UUID alone, never a telemetry id seen only in calibration runs. Revision 7 filtered unreadable records out first, so an opening email with a corrupt closing record bound exactly (reproduction 4). On Codex, an `email` or `userId` reference in `account/read`, consistent across the case's reads. Contradictions are checked before any identifier is selected (reproduction 4).

**Release evidence besides labels, from one record.** A Stage L verdict needs, besides its labels, the run's own evidence, read by `qmcheck.py`'s `release_record` from the run's files: the CLI version, the installed skill revision, the named configuration, the account binding **and its reference**, exactly one trigger for cases that pause and recover, the **final state** the case leaves (disabled after L-9, L-10 and an L-13 `disable` run, enabled otherwise), the **exact dispatch counts** of L-4 (1), L-5 and L-6 (0) and L-8 (2), each dispatch of the task's own session, of a distinct paused checkpoint and a distinct turn, with five stages and productive work after it, and, for L-13, one dispatch with the journal's turn record bound to it, proving the control and an allowed mechanism, an actual interrupt where the configuration claims one and a response was running. The hand-over exports that same sanitized record as `case_evidence`, so a field exported as null or invalid is a field the verdict reports missing: the case is `INCOMPLETE` whatever its labels say (reproduction 10). Revision 6 checked some of these in the verdict and exported others from different sources, so L-4 could pass with null exported account, session and turn fields, L-8 with one dispatch, and L-13 from labels alone.

---

### 13.5 The minimum owner-run path, increments, and what invalidates evidence

**An unqualified capability blocks only the configurations that depend on it.** Each named configuration lists its own capabilities (§5.3); an inconclusive or failed case removes only the configurations whose rows need it, and implementation against fixtures continues regardless (§13.2). F-X3 failing blocks NC-X-daemon only, never NC-X-exec; F-C4b missing leaves NC-C-attached partial and NC-C-print untouched; a missing `cached-fallback` is replaced by `usage-fetch` (§6.4).

**The minimum path: one useful configuration per provider.**

| Provider, configuration | Phase F (live) | Stage L (live) | Live runs before repeats |
|---|---|---|---|
| Claude, **NC-C-print** | F-C2 (K-3, through `cached-fallback` or `usage-fetch`), F-C4, F-C5; F-C6 is **not** required (candidate binding needs no qualification) | L-setup, then L-1, L-12, L-2, L-3, L-4, L-9 on CP, and **L-13 on CP: 5 runs** (`takeover` at `first_tool` and `delivered`; `deadline`, `disable`, `approval` at `delivered`) | 3 + 1 + 6 + 5 = **15** |
| Codex, **NC-X-exec** (standalone: no daemon configuration needed) | F-X1-stdio, F-X1b-stdio (one natural reset), F-X2, F-X5, F-X6a, F-X6b-exec | L-setup, then L-1, L-12, L-2, L-3, L-4, L-9 on XE, and **L-13 on XE: 5 runs** | 6 + 1 + 6 + 5 = **18** |

Revision 5 advertised 14 and 17: it left out each provider's L-setup run, which has its own recorded verdict, and its NC-X-exec row needed F-X6b's daemon-only `goal-active`, so standalone `exec` could not actually qualify.

Optional on that path: F-C5b and F-X5b-exec (automatic re-dispatch after a gate block; without them that case holds for you), F-C6 and F-X7 (exact child correlation; without them candidate binding), L-5 to L-8, L-10 and L-11.

**A run count is not coverage.** The 15 and 18 runs include each provider's setup run, and they qualify one configuration per provider for the capabilities its row lists. They establish nothing about the optional cases (L-5 to L-8, L-10, L-11), other surfaces, or the fixture-only behaviours; the release report lists every behaviour not run as not established, never as passed.

**Increments for more surfaces**, each run only if you want that surface:

| Adds | Phase F | Stage L |
|---|---|---|
| NC-X-daemon (the Codex TUI on the daemon) | F-X1-daemon, F-X1b-daemon, F-X3, F-X4, F-X6b-daemon; F-X5b-daemon optional | The same cases on XTa and XTd; L-13 on XTa: 5 runs |
| NC-C-attached (Claude interactive) | F-C3, F-C3b, F-C4b; F-C1 where your status line reports windows | The same cases on CIa and CId; L-13 on CIa: 5 runs |

Revision 4's L-13 implied every control at both timings on four surfaces, 32 trials before any repeat. The minimum is 5 per configuration you qualify (10 for the two minimum configurations); `first_tool` for the other three controls is added only where you claim it.

**What invalidates evidence** (qualifications carry the CLI version and the skill revision they were made with, §10.2):

| Change | Invalidates | Rerun |
|---|---|---|
| The provider's CLI version, any change | That provider's live qualifications that rest on undocumented behaviour: probe classes and marking (F-C2), tick behaviour (F-C3, F-C3b), interrupt (F-C4b), correlation and restrictions (F-C4, F-C5, F-C6), hooks' environment (F-X2), daemon writer model and correlation (F-X3, F-X4), exec resume and posture (F-X5), nudge and goal (F-X6a, F-X6b), child ids (F-X7) | The cases of the configurations you use. An armed wake holds `cli-upgraded` until then (§9.2) |
| The same, for the Codex K-3 transport (F-X1b) | That transport's reset evidence | F-X1b on that transport, which needs **one more natural reset**: the only case that genuinely needs one |
| The other provider's CLI | Nothing of this provider | — |
| The skill revision | Stage L records of the previous revision; no Phase F result (the provider did not change) | L-1, and the cases whose components the revision's change list names |
| Your account, or the sign-in method | Every qualification bound to the old account reference | All cases of that provider; no natural reset unless F-X1b is among them |

**Natural and shifted-policy evidence stay apart.** Every Stage L record says which trigger it used (`case_evidence.trigger`). Only F-X1b needs a natural reset; Stage L's natural variants are opportunistic and never required when you accept U-4.

## 14. Verification plan

### 14.1 Live verification (O-2)

- **Mine:** none. The `claude` CLI is used only for `--version` and `--help`, plus RQ-1 if granted. The Codex CLI only under P2, plus RQ-2 if granted.
- **Your Phase F** (A.2): six Claude runs (F-C1 … F-C6) and Codex runs F-X1 … F-X7, each with its own private run directory, a recorded verdict and an allowlisted handover record. They cost a few short ordinary turns; none refreshes quota.
- **Your Stage L** (A.3): thirteen cases. Each case runs on every surface it applies to, and coverage is reported per surface and named configuration (A.4).
- **Optional experiments:** E-C1 and E-X1 try a second writer on a scratch session. They are kept apart from the copyable procedures.

### 14.2 Temporary harness

Everything lives under `.tmp/r5p/harness/`; it is never committed and never deleted.

- **`fakes/fake_codex.py`** behind a `codex` shim:
  - a JSON-RPC app-server **validated against the 0.172.0 schema**: items entries `{item, turnId}`; `turn/started` with empty `items`; `item/started` carrying `turnId`;
  - both transports, each with its own scripted freshness;
  - scripted `account/read` (including `account: null` when signed out), `account/rateLimits/read` with several buckets, and `updated`;
  - threads, turns and items with paging; `turn/start` with `clientId` echo, duplicates, dropped connections and turns ending `completed`, `failed` or `interrupted`; `turn/interrupt`; goals, including unreadable ones; approvals;
  - `exec resume` emitting JSONL and invoking hooks as Codex does, with environment inheritance;
  - daemon states: absent, answering, listing the thread, not answering, and scans cut short; the gate's hook firing before or after the `turn/start` response;
  - only documented hook fields: no `agent_id` on tool hooks; `SubagentStart` and `SubagentStop` with `agent_id`; no `PostToolUseFailure`; no `background_tasks`. Untrusted and modified hooks are skipped, and a `Stop` block produces a continuation prompt;
  - failure injection.
- **`fakes/fake_claude.py`** behind a `claude` shim:
  - interactive and `-p` sessions calling the plugin's hooks with the documented inputs: `prompt_id`, `session_crons` with `schedule`, `background_tasks`, `PostToolUse(Agent)` with `agentId` and `status`, `PostToolBatch` with its `tool_calls`, `StopFailure` with free-form details (including the server throttle's text), `PermissionRequest`, and `Notification`;
  - children in the background by default (fork mode) and in the foreground in `-p`; resumes through `SendMessage`; a child leaving a background command running; a launch denied by a permission rule;
  - the documented semantics: `UserPromptSubmit` runs every entry on every prompt, in parallel; non-blocking failures; `onFailure`; the 1.5 s `SessionEnd` budget;
  - ticks with jitter, restore on resume, and a final fire at expiry;
  - the native wait, with `quota_auto_resume_fired` before, after or without its continuation prompt, and honouring `autoContinueAtUsageLimit` from the documented sources; a wait picked from the menu with the setting off;
  - `auth_success` and `auth_storage_failure` notifications, and an `auth status` whose `loginExpiresAt` changes after a re-login to another account in the same directory;
  - agent-team teammates whose `SubagentStart` fires per message; children that leave background processes behind;
  - status-line runs with redraws that carry no new data, fractional values, absent windows, and a gateway spend window without dollar fields;
  - `/usage` in the classes fresh, cached, throttled, empty, failed, and with a wrong account;
  - `claude agents --json`; `auth status`; plugin commands on a fake home.
- **`fakes/fake_agent.py`:** a scripted model that runs `qm` as the skill text says, and can be told to misbehave:
  - stop on a status message, a checkpoint alone or a generic question;
  - claim completion without evidence, or `blocked` without a classified failure;
  - your counterexamples: `--kind answer` on an untouched coding task; an unrelated green test after a partial edit; `blocked` while independent work remains; its own `qm control pause` after an ordinary prompt; the same check again and again;
  - write a large response in one tool call; follow or ignore the conditional dispatch text;
  - ignore the tick instruction; copy or quote a marker; paste a child's result;
  - start overlapping work; report a child late.
- **`fixture_home/`:** homes with existing configuration: sbx-like hooks and status line, a local `statusLine`, Codex `notify` and `hooks.json`, `CLAUDE.md`, `AGENTS.md`, and a settings file holding a planted credential that must never be copied. Two fixture projects plus a linked worktree.
- **Simulated sandbox instances:** the same boot id with a new PID namespace and a new PID 1 start time.
- **A test clock** (`QM_CLOCK_FILE`), honoured only with `QM_FIXTURE=1` and a `QM_FIXTURE_ROOT` marker. `conftest.py` refuses real binaries and a real home. Each run's evidence goes to `.tmp/r5p/harness/runs/<timestamp>/`.

### 14.3 Deterministic test matrix

| ID | Scenario | Expected |
|---|---|---|
| UT-SET, UT-STORE | Settings sources and validation, including integer thresholds and atomic multi-key `set`; atomic replace with crashes between steps; the lock order; journal rotation | §11.9, §9.7 |
| UT-INST | Rendering, revision and manifest; `hooks.json` merge; status-line chain and `autoContinueAtUsageLimit` written and reverted from change records, in the local settings file resolved at the repository root, or the main checkout for a worktree; our one permission entry added and removed entry by entry beside rules Claude Code appended; no `Bash(qm:*)`; local values restored at `disable`; nothing appended to `config.toml` | Only our values change; no configuration file copied |
| UT-ISO | Projects A and B, and both providers: disabling or removing A, or one provider, while the other works; your local `statusLine` kept; your later edit kept; re-enable; read-only skill folder; linked worktree; upgrade with a waiting wake | §11.1–11.2 |
| UT-HOOK-C / UT-HOOK-X | Each event's documented input and output; exit codes; timeouts; the sh marker gate deciding without Python, on whole-prompt equality only; entries A and B in parallel, never acting on each other's classes; no entry that can block your prompts on our failure; Codex hook commands that still run with `XDG_DATA_HOME` unset or changed | §11.5–11.6, §10.3, §10.7, §11.3 |
| UT-READ, UT-CODEX-RL, UT-CLAUDE-SL | Fields, buckets, windows, precision by decimals, applicability; a gateway spend window banded from `used_percentage` with the dollar fields absent | §6 |
| UT-FRESH | A changed `prompt_id`, a redraw, a response-duration increase, `refreshInterval`, a passed `resets_at`, a dropped window: none is a new or dated reading | §6.1 |
| UT-SAMPLE | The inclusion rule for every relation; the allowances σ and λ, widened by a longer observed delay, never used for a proof or a clearance; **since Revision 8**, an item counts as included only under a posting delay observed on this account (λ_acct, never the 300 s default alone), a running or overlapping item counts whole whatever an earlier reading shows (W7, W12, W25), and token counts attribute nothing on a shared account; with an observed delay a 30-step session at 30 % still launches, because finished steps leave the upper bound, and without one they stay until their window instance ends, which narrows admission and never pauses; running items only in O; C⁻ + O⁻ never decreasing as items end; decay unknown, so no proof; decay bounded by the smallest dated reading in [t − L, a], and never by a difference of readings; an expired reading. **Revision 3 kept a running child's whole reservation beside a reading that already showed most of it (12 + 11 for W12), and assumed λ = 60 s.** | §7.2 |
| UT-QUAL | Each use against each source's qualification, per transport and surface; the probe qualified without a status-line window; the status line's values never compared; transports compared only when dated and every condition holds; a status-line blocker cleared only by the same meter or a qualified mapping; Codex co-movement never governing; an unknown Claude surface never suspending | §6.2–6.4 |
| UT-PROBE | Hooks disabled; the `QM_PROBE` guard, against a fake that runs hooks anyway; one probe at a time; wrong account; the five classes | §6.4 |
| UT-GAP, UT-FAIL | Every row of §6.5 | §6.5 |
| UT-BLOCKER | `false` → `null` → `true` (since Revision 8, the incident `false` raised stays manual through both, §6.3, while a threshold blocker on the same account clears on its own); a five-hour reset with the weekly reading missing, then cached, then fresh and clear; a status-line blocker under the same-meter rule; a meter cleared in a later window instance, never an earlier one; a spend-window blocker manual only; an account whose reads only return `null`, or never offer `true`; throttled; a suspected block through any silence, cleared on Codex by an undated read with no block set; an unconfirmed `StopFailure` `rate_limit` recovered, at most three times per hour; a Claude limit naming no window; a shifted-policy blocker cleared by your raised threshold; a window that never blocked holding nothing; auth versus billing; native, tick and helper owners alike | §9.1 |
| UT-COST | Each basis and its bounds; indivisibility gives no minimum; history gives no lower bound; lower bounds refused from the agent; `exact` only from your terminal; per-window units; conversion | §7.3 |
| UT-ADMIT | Every worked decision W1–W20 of §7.5; the exact boundary both ways; uncertainty never pauses; a failed refresh never pauses; an undated value ≥ T decided by its refresh within 20 s; a launch fitting only below `drain_at`. **Revision 3 had no burn example: a faster own burn launched as many children, with as long a step, at the same utilization (W13).** | §7.4–7.5 |
| UT-SPLIT | W14 and W15: a 20-point step and an unbounded step at 89 % give `split` with the stated budget, a checkpoint saved and no pause. A named sub-step is admitted bounded; tool-by-tool work gets a checkpoint after each tool. **Revision 3 admitted the 20-point step as one bounded step.** | §7.4 |
| UT-STALE | W16 and W17: a stale 95 % with a failed refresh suspends as `last-known` with the old sample, never as `exhausted` and never as an early-pause proof; a confirmed block stays through a failed recheck. **Revision 3 let the old value decide once the refresh failed.** | §7.4, §9.1 |
| UT-MAPPING | Your counterexample: a status-line weekly 95 % with a probe that has only ever returned `session` at 20 % stays held as `waiting(no-dated-source)`. **Revision 3's row-kind rule cleared it.** A mapped `weekly_all` row clears it only under a qualified mapping, qualified only by equal `resets_at` on the same account. | §6.2 |
| UT-CODEX-FRESH | A daemon read whose values fell without `resetsAt` advancing clears nothing. **Revision 3 dated it by F-X1b's one measured delay, and let co-movement govern.** A read whose `resetsAt` advanced past R₀ clears; each transport needs its own evidence; a co-moving bucket stays `unknown`; an alias never matches | §6.3 |
| UT-REASSESS | Each poke; latency (helper ≤ 30 s, tick ≤ 15 min); the smallest pending step; periodic recheck | §7.6 |
| UT-PROGRESS | Each accepted ending with and without its support; an agent's own pause accepted as yours only after a recognized stop request; no nudge in a Codex dispatch turn before F-X6a; a status message, a checkpoint alone, a generic question and an unsupported completion each nudged; a failing verification not supporting completion; completion per objective class; a `blocked` yield refused while independent work or an unlisted deliverable remains; a question saved as Q-n while independent work remains; up to three nudges per stall; a missing next action; a launch turned into parent work; the child-blocked ending; supported completion through the suspension deny; completion at any band; the hook-side pause. **Revision 3 accepted a `blocked` yield naming any failed step with a classified cause, even with independent work left.** | §7.7 |
| UT-OBJECTIVE | The classifier and the stop grammar on a table of prompts: "implement this feature", "In the directory `tasks/x`, implement …", "Could you please fix the parser?", "Run the tests and fix any failures", "Reproduce the crash and fix it", "Why does `make test` fail?", "What would it take to implement X?", "Run the test suite and report the failures", "Remember this code word", "stop", "Please stop.", "fix it and stop", "stop me if this is wrong", and quoted or copied variants; a `question` task that edits escalates to `change`. **Revision 3 classified no objective, and took the agent's own pause in any turn you prompted as your stop.** | Each class as in §7.7; only whole-prompt phrases are stop requests |
| UT-DELIVERABLE | Prompt-named paths and commands extracted; `qm task begin` accepted before the first change, additions only afterwards; a removal refused; a declared unrelated done-check never replaces the prompt's check or the whole-suite run, and a trivial one is refused; a next action serving a prompt-named deliverable cannot be dropped, or re-linked after a failure; a done-check matched after a leading `cd`; a whole-suite run recognized, a narrowed run not. **Revision 3 accepted** `--kind answer` on an untouched coding task, and completion after an unrelated green test; both now stay open. | §7.7 |
| UT-NUDGE | The same test run three times on an unchanged workspace renews nothing, and the third nudge ends in `stopped_without_progress`; **Revision 3 renewed the budget on every run.** A new fingerprint renews; a return to an earlier fingerprint, a touched file, a same-content rewrite and a check's own artifacts do not; two new checks renew, a third does not; a new child result renews. | §7.7 (D38) |
| UT-CHILD | Atomic reservations under parallel hooks; `planned`, launching, resumed and untracked children; exact correlation by `agentId`; candidate sets, same-type out of order, and a candidate stopping before binding; **no binding by elimination: an unrelated same-type worker becomes untracked, blocks nothing even while running at a pause, and its result changes nothing in the task** (Revision 3 could bind it to a launch); a Codex child that starts after the paused turn, closed by the controller or left for your reconcile; a 45 s delayed start, and one after the pause; failed launch by `tool_use_id`; a denied launch released through `PostToolBatch`; children of a dead writer; collection in drain up to the bound; a late result; parking evidence without `continue: false`, never denying `SubagentHandback`; confinement as an allowlist; the possible-write-set table for each child kind; Codex `close_agent` and `wait_agent` allowed at suspension (Revision 3 denied them) and no fencing claim; a Codex completion deferred while a child runs | §7.8 |
| UT-BGPROC | A child's `sleep 600 &` does not keep it from quiescence, never blocks active work, and holds a detached dispatch as `held(background-process)` after the child and the parent exited; a task Claude lists in `background_tasks` keeps its child unresolved until it ends; your own process in the worktree, started outside our tool calls, holds nothing; `qm proc release` only from your terminal. **Revision 3 had no rule for a process that outlives its child.** | §7.8 |
| UT-SNAP, UT-CKPT | Staged and worktree changes, deletions, renames, symlinks out of tree, large files, bounds; the fingerprint; unfinished tools; uncertain effects; the instruction log; carry-forward across three cycles; restore content | §8 |
| UT-WAKE | Every transition of §9.2, including the open attempt kept in `waiting(writer)`, `waiting(no-owner)`, `waiting(worktree-busy)` and a second spawn error; hold reasons accumulating as a set; the schedule; the 8-day bound; cancellation | §9.2 |
| UT-LEASE | Rules 0–6 of §9.4 in every interleaving: a writer opening before admission, with D's gate blocking or failing open; one opening during a continuation (stale, by epoch); SIGTERM to an unadmitted dispatch, with your prompt saved if it outlives 10 s; the per-worktree dispatch lock across two sessions; the daemon as writer and its TUI clients; no lock held while waiting; a Claude interrupt recorded at the next prompt | §9.4 |
| UT-FENCE | A delayed `SessionEnd` or `Stop` of an old writer, or of an old turn, never clears a newer turn or writer | §9.4 |
| UT-SCAN | An unhooked candidate before admission holds the wake; one arriving after admission is found at the next hook re-scan and fences the turn; a `/resume` picker process found by cwd | §9.4 |
| UT-INSTANCE | The same boot id with a new PID namespace and PID 1 start time is a new sandbox instance; pid reuse with another start time is another process | §9.4, §10.8 |
| UT-STAGES | Each stage's evidence; each "not enough on its own" item rejected; Codex `turn/started` with empty items never counts; the returned turn id must match the item's `turnId`; the model check at stage 2; the receipt free of marker-shaped tokens; stage 5 in a nudge's follow-up turn; a non-admitted dispatch fenced at its first hook; a `[qm-nudge` prompt in a dispatch is ours only with its recorded unused nonce (§10.3); timeouts; the two re-dispatch exceptions only, with the daemon's no-turn evidence | §9.5, §9.7 |
| UT-DAEMON-ORDER | The daemon's gate fires before the `turn/start` response, and after it: stage 2 holds in either order; a mismatch holds `uncertain-delivery`; a missing record holds `held(admitted)`. **Revision 3 assumed the response came first.** | §9.5 |
| UT-RECEIPT | An attached receipt, from a Claude interactive tick turn and from a Codex daemon turn, neither carrying `QM_DISPATCH_ID`, is authorized through the lease's admitted turn. **Revision 3 required the variable, and would have rejected both.** The same receipt from another turn or writer is rejected. | §9.4, §11.4 |
| UT-REPLAY | A gate block record plus a complete item list of a turn that is still running never authorizes a replay (**Revision 3 accepted that pair**); terminal evidence for the exact prior turn does | §9.5 |
| UT-POSTURE | Each property of §9.6 failing in turn, including a changed `apiKeySource`, a loosened permission mode, sandbox flags missing from `exec`, an unreadable goal state, a CLI upgrade, a re-login, and a Claude identity marked partial | §9.6 |
| UT-PERMS | The same mode name with a changed `--tools`, `--settings` file, `--add-dir` or tool rule holds `posture:permissions`; **Revision 3 passed on `permission_mode` alone.** The resumed process's `system/init` is compared before the gate admits; a settings file, or an inline flag value, shaped like a credential is never stored or digested, and holds. | §9.6, §9.5 |
| UT-IDENTITY | `accountId` is never compared with `userId`; two missing identifiers are never equal; a Claude re-login (`loginExpiresAt` changed, `auth_success`) holds `posture:account(relogin)` with the same directory and method, which **Revision 3 passed**; `qm posture accept` only from your terminal; the telemetry identifier passes a same-account re-login | §6.4, §9.6 |
| UT-NATIVE | The native wait with D32 effective and ineffective; the notification before, after and without the prompt; late classification fencing at the next `PreToolUse`; **a wait you picked from the menu with the setting off: never gated, never dispatched over on any timer; ownership changes only on an observed event (§9.8)**; the retry watchdog arming nothing, and cancelled by a dispatch's own `--settings` even when your settings `env` sets it; operator cron fires. **The trace of §9.8, planned as an event fixture:** a wait you picked, a silent cancellation (no hook), the CLI's exit, then `resets_at` and `resets_at` + 600 s passing: `held(native-unknown)`, **zero automatic dispatches**, and `qm resume` or `qm resume --dispatch` as your path. **Revision 3 did not consider a wait you pick yourself; Revision 6's row still expected the wake to wait until `resets_at` + 600 s.** | §9.8 |
| UT-RECOVER | A kill at each transition of §9.7 | No duplicate turn; cancellation still works; the CLI survives the helper |
| UT-CANCEL | A crash after the cancel intent and before the wake or lease write: reconcile completes it; an admission racing it fails on the task generation, or is fenced. **Revision 3 cancelled with two separate writes, so such a crash could leave the cancellation half done.** | §9.7 |
| UT-CONTROLLER | The controller stays after stage 5 and through a nudge's follow-up turn (**Revision 3's helper exited at `delivered`**); killed, it is respawned at the next hook or `qm` call; during one long response with it killed, your `qm control takeover` still interrupts the turn itself; `disable` interrupts; an upgrade is refused while an automatic turn runs **Revision 7:** the controller per path of §10.4's table: the dispatching helper for `exec`, `-p` and the daemon; the gate-spawned `qm wake control` for the attached tick, interrupting only with F-C4b; the same target and authority before and after the receipt; never a dispatch. **Revision 8, planned:** on attached Claude, after you press Esc during the automatic turn (no `Stop`, process alive), the deadline passes: the controller finds no hook and no rising status-line capture of that turn within 15 s, sends no SIGINT, and records `fence-next-hook`; with the turn's response visibly running, it signals once. | §9.3, §10.4 |
| UT-UPGRADE | A CLI version change invalidates that provider's qualifications and holds an armed wake as `held(cli-upgraded)`; nothing else is lost. **Revision 3 recorded each qualification's CLI version, but did not say what a version change does to an armed wake.** | §9.2, §9.6 |
| UT-CTRL, UT-AUTH | Each control from each channel; `settings set` and `reset` classed by effect; lower-bound settings and `qm qualify import` refused outside your terminal; `qm resume` printing the exact manual action of §10.9 for each surface; `qm resume --dispatch` refused while an attempt is unresolved; ambiguous prompts, copied or quoted markers, pasted child results and cron fires authorize nothing; a child report matched by content during a pause is blocked and pokes the wake; our `[qm-nudge` prompt is never taken for yours | §10.2–10.3, §10.9 |
| UT-INPUT | Every case that blocks your prompt saves it verbatim, privately; status lists it first; `show` and `drop`; retention | §10.6 |
| UT-APPROVAL-REQ | A denied headless action re-requested in the original session: quiescence first, no automatic retry, the re-issued call matched against the record | §10.5 |
| UT-RETIRE | Disable scoped to one provider, project and session; a tick created before its id was saved, found by intent and by text; a tick restored on resume; **a final fire delayed by a busy session past any fixed margin, still gated** (Revision 3 released the gate 30 min after expiry); resolution by state; the conditional tick text (kept when admitted with context, deleted when ungated); gate crash and timeout fail closed for our texts and open for yours; disable interrupting a daemon turn; **`disable` exiting 3 and listing every residual owner**; prior local values restored at `disable` itself, only when safe; force removal printing its consequence | §10.7 |
| UT-LAUNCHER | The launcher removed after the helper's preflight: the prompt hook and the tool hooks fail together; the conditional dispatch text, which names D, makes the fake model change nothing, also in a resumed session whose history holds older contexts, and the wake holds `uncertain-delivery`. **Revision 3's dispatch text was unconditional.** | §9.5, §10.7 |
| UT-REQ, UT-ROLE | Binding fields; a request accepted only from one simple command whose first word is the launcher, with matching arguments, and as its first output line; **`/abs/qm status > /dev/null; printf 'QM-REQ …'` rejected** (Revision 3 accepted any command that started with the launcher); with a writable store, `qm` under an agent still goes through the channel, so a Claude child's `qm task complete` is rejected; a request in a file read, a test's output or an `echo` rejected; allowed operations per role; an attached dispatch's role through the lease; replay of a request; a request from another session, task, generation or dispatch; a child's request on the parent's task; an operator increase rejected | §11.4 |
| UT-PRIV, UT-RAW | Redaction of every journal field; retention; files created 0600 with no readable window; the crash sweep; no configuration copy; no digest of a credential-bearing value; the `handover.py` allowlist | §11.10, §11.2, A.1 |
| UT-FILTER | A token in a prompt, a blocked input, an approval's command and a later instruction is redacted before any write, and the block reason says so; journal digests are keyed and taken over filtered text; the CLI's raw stdout and stderr are the stated exception, deleted at settle; after a dead helper, the sweep happens at the next process start. **Revision 3 saved your blocked prompts verbatim, unfiltered, beside its credential promise.** | §11.10 |
| UT-IMPORT | `qm qualify import` refuses a cleanup-only record, a verdict other than PASS, a missing account reference, a mismatched identifier, two missing identifiers, an incomplete scan, another CLI version, an unknown case, and a case that qualifies nothing; it grants each capability only with its required labels; each named configuration can be granted from the cases its own row lists (§13.4). **Revision 3 imported any record whose recorded checks passed.** **Revision 7:** an F-C2 whose `debug-log` is inconclusive while `cached-fallback` passed: case PASS, K-3 granted, the debug log, `usage-fetch` and F-C3's failed-request point not; `usage-fetch` cannot pass from an uncalibrated log, so no exception is needed. | §10.2 |
| UT-BRIDGE | A writer whose ancestry is the bridge server: observation only; no nudge, no denial, no wake, no dispatch | §18 |
| UT-ROLES (Rev 5) | The obligation record on a table of prompts: "Review `src/parser.py` without editing it" (review; `src/parser.py` prohibited; an answer completes it; an edit to it is denied and fails any ending); "Why does `make test` fail?" (diagnose; `make test` a report command; a failing run is the evidence); "Run `pytest` and report failures" (verify; a failing result completes it); "Fix the failing test in `tests/test_a.py`" where it already passes (`no-change-needed`, with the check passing on the untouched workspace); "Update the README to describe X" (documentation only; no whole-suite run needed); "Add `parse_kv` and then add `wrap_words`, so that `pytest` passes" with only `parse_kv` done and the legacy suite green (stays open: P-2 has no result); later "leave `src/a.py` untouched and only review `src/b.py`" (the edit obligation on A retired, the task a review of B); "also add a test" (added); an agent's own `qm` call trying to retire an obligation (rejected). **Revision 4 failed the review (kind `question` with a prohibited path ignored), refused a failing report as completion, had no ending for already-correct code, and let a green legacy suite close a two-part task after one part.** | §7.7 |
| UT-FLOOR (Rev 5) | W18: readings 60 then 78, one own point, external use unobserved, an older 61 on record: a four-point launch is refused; A never below v⁺(latest). W12: no attribution since Revision 8, rem = 12 (UT-ATTRIB). **Revision 4's minimum over anchors gave 62 and admitted the launch.** | §7.2 |
| UT-STALE-FIRST (Rev 5) | W16: an active task's first stale 95 % with a failed refresh takes one bounded step safe from the limit, with a checkpoint before each tool call, while rechecking; a task already paused on a confirmed block stays (W17). **Revision 4 suspended the active task on the stale value.** | §7.4 rule 1b |
| UT-POLICY (Rev 5) | W19: a shifted 30 % threshold, a 35 % reading and a throttled Claude probe record `threshold` plus at most `suspected`, never `exhausted`; cleared by your threshold or a later reading below it. W20: three children admitted at 20 % with no reset. | §7.4, §9.1 |
| UT-CODEX-DATE (Rev 5) | A five-hour rollover in a read whose weekly value and `ordinaryUsageAllowed` changed dates neither; mixed-age rows; a forecast moved earlier, then elapsed, then a later instance; the first successful read seven minutes after a reset, aging and clearing nothing (W21); recovery within the same instance showing the manual path; a matching `normalModelSlug` without a block (`applies`, never `governs`); an account-wide failure with no bucket's `rateLimitReachedType` set; `null` after every reset making only that incident manual. **Revision 4 let one window's rollover date the whole read, and let a matching slug govern.** | §6.3, §9.1 |
| UT-REPLAY-5 (Rev 5, revised 8) | The runtime counterparts of toolkit reproductions R1–R7: page 2 holding an assistant reply; a tool-only assistant event; `num_turns` missing; no gate record; an empty item set; a different new turn; a malformed record; another turn completing before the `turn/start` reply. Each holds `uncertain-delivery` with the checkpoint preserved, and none replays. **Revision 4 replayed in all of them.** **Revision 7, every source reconciled against the gate's turn first:** equal turn lists before and after with a `commandExecution` on X in the item scan: FAIL, no replay; an item added to an older turn since the scan before: no replay; on Claude, a stream whose earlier `system/init` names another session: `uncertain-delivery`; a `stream_event` text delta followed by `num_turns: 0`: FAIL. A positive control per transport, rejection without work, still permits the re-dispatch (toolkit reproduction 2). **Revision 8:** the transport's own records required (exec: the item scan before, a complete event stream and its exit status; daemon: the returned turn equal to the gate's and its terminal status); an `item/started` notification of a `commandExecution` on the gated turn, the list scans not yet caught up: FAIL (reproduction 2); without the scans before the dispatch, an older turn's assistant reply is not work of D: INCONCLUSIVE, never FAIL (Revision 5's R1+ on Revision 8's helpers). | §9.5 |
| UT-AUTHORSHIP (Rev 5) | On Codex with a child running: `task complete`, `yield`, a revision, `deliverable` and `effect verify` are rejected as `unattributable`, never deferred; after every child is proven ended, the parent's re-issued request is accepted. **Revision 4 deferred and then applied the child-window request.** | §7.8, §11.4 |
| UT-PROCS (Rev 5, revised 8) | A child's `nohup … &` started in `/tmp` that writes into the worktree: `ours` by its recorded session id, `ambiguous` without one; either holds attached **and** detached dispatch; independent live work continues; two agreeing scans classify nothing. **The supervisor handoff of §7.8 case 4, planned as an event fixture:** 10.0 s `PreToolUse(Bash "./supervise.sh &")`, shell session 4100 recorded; 10.2 s supervisor 4101 starts; 10.5 s `PostToolUse` scan: 4101 reparented, session 4100: `ours`, dispatch held; 12.0 s 4101 starts worker 4150 with `setsid`, then exits; 40.0 s the next scan (a hook of the live session, or the helper before a dispatch): 4101 gone, 4150 started inside its lifetime, reparented, session 4150: `ambiguous` by inheritance, an attached tick and a detached resume both held, the agent's own tool call allowed; without `setsid`, `ours`; 300 s 4150 exits: the next scan ends the hold. **Revision 5 classified by two agreeing scans; Revision 6 ended the hold with the supervisor while its worker wrote.** **Revision 8, planned:** §7.8 case 5 as an event trace, for both recovery paths: the helper H (4120) and the worker 4150 start during the supervisor's lifetime; H matches the wake record and holds nothing; 4150 holds the detached resume and the attached tick until it exits; then exactly one dispatch. **Revision 7 could classify H as ambiguous, so the wake waited for its own helper.** | §7.8 |
| UT-WRITER-BIND (Rev 5, revised 8) | The writer decision names the daemon instance and is repeated at admission: a restarted daemon, a second daemon, a CLI in another directory, `hidepid`, an unreadable candidate, a malformed `claude agents --json`, a malformed `thread/loaded/list` page, a malformed goal reply: each `ambiguous`, each holds. Standalone `exec` with no daemon qualifies. (Toolkit reproductions R15, R16, R18.) **Revision 7:** a spawned `app-server --listen stdio://` in the worktree: `busy`; elsewhere: `ambiguous`; `app-server proxy`: not a writer; R5p's own reader excluded only by its record; F-X5b-exec's final check after its scans: a writer that appears during a scan stops the resume (toolkit reproduction 1). **Revision 8:** roles by position: `codex exec resume … -p proxy "…app-server proxy…"` in the project: `busy`; a genuine `codex app-server proxy`: not a writer; an option the parser cannot place: uncertain, a possible writer (reproduction 1). | §9.4 |
| UT-NATIVE-EVENTS (Rev 5, revised 8) | A wait you picked, then silently cancelled: the wake stays deferred indefinitely (no timer of any length moves it), with the manual action; a silent cancellation **followed by CLI exit** (`SessionEnd`, or the process's exit seen without one): `held(native-unknown)`, and neither the detached helper nor any timer launches anything, through `resets_at` + 600 s and beyond; a native fire two hours late runs as yours; `quota_auto_resume_stale`: still deferred. **`quota_auto_resume_disabled`, planned as two traces:** (a) D32 ineffective: at the reset `quota_auto_resume_fired`, then the native continuation, which our gate blocks because the weekly blocker stays, then `quota_auto_resume_disabled` in the same session 2 s later: correlated with our block, the wake owns continuation, and dispatches only after the weekly window's affirmative clearance; (b) `quota_auto_resume_disabled` with no gate block of ours in that session (the setting turned off, or the task kept hitting the limit): `held(native-unknown)`, zero dispatches, `qm resume` shown. **Revision 7 read every disabled event as your cancellation and returned ownership.** | §9.8 |
| UT-DEADLINE-TIMER (Rev 5) | A deadline expiring during one long response with no hook, before and after the receipt: the controller's timer sends the interrupt on daemon, `exec`, `-p`, and attached Claude with F-C4b; without F-C4b the run records `partial`. A lost launcher with every hook gone: `uncertain-delivery` with reconciliation, never "nothing changed". | §10.4, §9.5 |
| UT-NONCE (Rev 5, revised 8) | **The one prompt-ownership rule of §10.3, inside and outside a dispatch:** a nudge with a valid unused nonce of this session is ours, and the nonce is then used; the same nonce again with our text, a continuation missing its nonce or with an altered prefix but carrying our text, and another session's nudge copied into this one are ambiguous and inert (no supersession, revision, takeover or log entry); your prompt "[qm-nudge] please also update the docs" and a message that only mentions the run token are yours: they supersede and are logged. A scheduled prompt "stop" (equal to a `session_crons` prompt) is a cron fire, never a control; a cross-session stop phrase is a resumable pause marked unverified. The probe hook `hooklog.py --nudge-once` applies the same rule (toolkit reproduction 12). **Revision 4 took any prefixed prompt inside a dispatch for ours; this row's Revision 5 text called every nonce-less one yours.** **Revision 8:** ours only for the exact continuation (or a wrapping F-X6a recorded) with a non-empty session equal at issuance and use; a continuation with no session id at either hook: not ours; "Stop. You said: <the full nudge>": yours, with the stop request applied; an unrecognized wrapping: yours, revising nothing (reproduction 12). | §7.7, §10.3, §9.5 |
| UT-BIND (Rev 5, revised 8) | A `chatgpt` sign-in with no identifying field: unbound, the import and the dispatch hold. Claude bound by directory and method only: `binding: partial`, carried into every qualification. A settings or MCP file changed in place at the same path: `posture:permissions`. (Toolkit reproductions R20, R20b, R17.) **Revision 7:** a Claude organization UUID alone: `partial`; a telemetry user id in calibration runs only, absent from every probe: `partial`; one user id in every probe: `exact`; the user's email in every auth status: `exact`; two organizations or two emails: `conflict`; a Codex workspace name only: `partial`; two Codex users: `conflict` (toolkit reproduction 4). **Revision 8:** an opening auth status with an email and a corrupt or missing closing one: `partial`; both readable with one email: `exact`; a probe without telemetry: no telemetry binding (reproduction 4). | §9.6 |
| UT-EFFECTS (Rev 5, revised 7) | An uncertain `git push` retried as `env GIT_TRACE=0 git push origin HEAD`, through `bash -lc`, or by an MCP tool of the same class: denied; `effect verify --outcome not-done` without authoritative evidence of non-occurrence (§8.3): rejected, **including `git ls-remote` showing the commit absent**, which is present state, never proof that the push did not happen; a re-request with another target, or one whose summary was redacted: a new approval. Checkpoint truncation, a 50 MiB file and an incomplete scan never drop an instruction or an effect reference. **Revision 4 matched only the same command and accepted the agent's "not done"; this row's Revision 5 text accepted an absent commit as that proof.** | §8.3 |
| UT-WORKTREES (Rev 5) | Linked worktrees A and B sharing one local settings file: enable A, B, disable A, disable B; and enable A, B, disable B, disable A; with `autoContinueAtUsageLimit` prior true, false and absent; with your identical `Bash(<launcher>:*)` rule already present; with your edit in between. B works after A is disabled; the prior state is restored exactly when the last one disables; your rule and edit stay. `config.toml` is never written. **Revision 4 recorded no per-file ownership and listed a `config.toml` block.** | §11.2 |
| UT-EXPORT (Rev 5, revised 8) | `case_evidence` present and validated; an invalid configuration, revision, trigger or version exported as `invalid`; a record with an invalid binding field refused by import; the mapping importer accepting F-C1's `F-C1` with F-C2's `classes`. (Toolkit reproductions R19, R21.) **Revision 4 required F-C2 to carry F-C1's label, so no mapping could be imported.** **Revision 7:** a malformed `num_turns` exported only as `num_turns_class`; a short ordinary sentence, a path or an email in any field or key becomes `redacted:<digest>`; decision notes carry classes, never values (toolkit reproduction 11). **Revision 8:** a sentence inside a malformed percentage object, under a key named `note`: absent from the serialized hand-over; external fields typed at ingestion (reproduction 11). | §10.2, §11.10 |
| UT-ROLES-6 (Rev 6, revised 8) | "Implement exponential backoff" on an untouched workspace: `no-change-needed` refused with only a whole-suite run, accepted with `test_retry_backoff` passing; "Fix A and review B": a change result alone leaves the task open, the review alone too, both complete it; "Run `pytest` and report failures" with 3 failures: accepted as the report; "also add a test that only accepts valid input": earlier parts kept, nothing retired; "only review B": the edit of A retired; at `Stop` in a `recheck-bounded` turn, a status message is nudged, not accepted. **Revision 5 retired obligations on any "only", kept one kind per prompt, and accepted a whole-suite run as already-correct evidence.** **Revision 7, evidence per part:** "Fix A, then run `pytest` and report remaining failures" with `test_b` failing at the baseline: A's own check plus `--report test_b` completes it; with no baseline: nudged to record one (`qm task baseline`); with `test_c`, green at the baseline, broken by the fix: refused as a regression; a `--report` that differs from the run: refused; "Fix A and make the whole suite pass" with `test_b` failing: stays open; "Fix the failing `test_retry` and add a `--verbose` flag" with `test_retry` passing at the start: P-1 `no-change-needed`, P-2 its edit and check, `test_retry` passing again after it: complete. **Revision 6 demanded a green whole suite of every change task with no named check, and accepted `no-change-needed` only for a task with no change at all.** **Revision 8, planned with its event trace:** (1) start with an unstaged change to `a.py` and an untracked `notes.txt`; the agent edits both before any baseline; `qm task baseline` refuses (their bytes are in neither the worktree, `HEAD` nor the object store, as reproduction 5 shows on a real repository); `test_b` failing after the edit is completed only as "pre-existing: unverified"; (2) the same from a clean start: the baseline is rebuilt in a scratch worktree and `test_b` is shown pre-existing; (3) "Implement exponential backoff" with `test_retry_backoff` that also passes on the old code: no transition, refused; written first, failing, then passing after the change: accepted; (4) an already-correct part with no prompt-named check: a specific question, never a silent `no-change-needed`. **Revision 7 rebuilt the start from digests, and accepted a test by its name.** | §7.7 |
| UT-ATTRIB (Rev 6, revised 8) | **No shared reading reduces a reservation.** W23: 60, a 12-point child, an external 11 while the child spends 0, 71: rem = 12, a four-point launch refused (P⁺ 87). W24 at 120 s and **W25 at 301 s**, the child's 11 points not yet posted and the rise all another consumer's: rem = 12, the launch refused (P⁺ 87), the parent's [0, 3] step admitted (86); an ended child counted until a delay observed on this account includes it, never by the 300 s default. W12 with the child's usage converting to 11 points: refused too, the same work by the parent admitted. W7: no attribution from an earlier reading, `admit-bounded`. W20: three children at 20 %. **Revision 7 admitted W25's launch at 76 (the default delay as inclusion), and W12's.** | §7.2 |
| UT-CODEX-DATE-6 (Rev 6, revised 8) | Forecast 15:00 moved to 14:00, then at 14:02 an old cached 15:00 row passing: not a rollover (R_max). **W21:** reads at 14:02–14:05 failing and the first success at 14:07: aging, no clearance, the manual check, cleared by the 19:00 rollover read by 19:05; a success at 14:02 clears. **W22:** our five-hour threshold suspension with a healthy weekly window clears at the five-hour rollover; a weekly threshold block survives it; a provider exhaustion on bucket `codex` survives it whatever the weekly value reads, and clears only when both windows have rolled, with the flag evidence; an unidentified hard limit likewise. **Flags per incident (§6.3), revised in Revision 8:** an incident raised through `rate_limit_reached` with the flag read null in two reads 30 s apart after every window of its bucket rolled, `flags-coherent` PASS: **manual, no automatic clearance** (Revision 7 cleared it); `ordinaryUsageAllowed: false` later read `true`: manual; `spendControlReached` or a credits or workspace state: manual; in each, the account's other wakes, a threshold blocker and a later unflagged incident continue by their own rules. An unflagged `usageLimitExceeded` clears when every governing window shows its own newer instance in a fresh read; a weekly window read 301 s after its reset does not. **Revision 6 cleared the seven-minute read with an estimate, let W22 (a) read as clearing a provider exhaustion at the five-hour reset, and treated one setup observation as flag evidence; Revision 7 cleared a flag-raised incident from two clear reads.** | §6.3, §9.1 |
| UT-CONTROLLER-6 (Rev 6) | Attached Claude: the gate spawns the controller, which reads the lease's turn record and SIGINTs only the verified instance, only with F-C4b; killed mid-response, it is respawned at the next hook and fires at once; it never dispatches; `ended_by_mechanism` is `timer-interrupt` or `fence-next-hook`. A silent native cancellation then CLI exit: `held(native-unknown)`, the helper launches nothing. | §10.4, §9.8 |
| UT-PROCS-6 (Rev 6) | A `nohup` job from `/tmp`, reparented, with the shell's recorded session id: `ours`, holding attached and detached dispatch; without it: `ambiguous`, holding both; your own `npm run watch` started in your terminal: `not ours`; two agreeing scans classify nothing. **Revision 5 classified by two agreeing scans.** | §7.8 |
| UT-NONCE-6 (Rev 6) | Your prompt "[qm-nudge] please also update the docs" (no nonce, your own words): yours, it revises; a nudge with the correct nonce: ours; the same nonce reused, with our text: ambiguous, inert; a Codex continuation missing its nonce, with our text: ambiguous, inert; in a dispatch turn the same four results. **Revision 5's §9.5 accepted any prefixed prompt in a dispatch.** | §10.3, §9.5, §7.7 |
| UT-EFFECTS-6 (Rev 6, revised 7) | Push succeeded, acknowledgement lost, ref later advanced: `done` by ancestry; ref force-pushed over the commit: unresolved, no retry; the push's own `! [rejected]` for that ref, or a failure before connecting: `not done`, retry allowed. **A local failure after a remote mutation stays unresolved:** `ssh` exit 255 after the session opened, with the remote migration applied; a publish whose upload was accepted before the client timed out; a deploy whose client crashed; a non-transactional migration whose connection dropped after the commit. Each repeat is denied while independent work continues; each class settles `not done` only by its row of §8.3. **Revision 6 took the command's own recorded failure as `not done` for publish, deploy, migration and remote shell.** (Reproduction 13 applies both revisions' rules to a real git history and to a fake remote shell and registry.) | §8.3 |
| UT-RELEASE (Rev 6, revised 8) | Stage L records whose labels all pass but lack the CLI version, revision, configuration, account binding or reference, trigger, final state, or the dispatch's session and turn are `INCOMPLETE`, and the hand-over exports the same fields as null; an L-8 with one dispatch: `INCOMPLETE`; an L-13 with every label but no journal turn record, or a mechanism its control does not allow: `INCOMPLETE`; L-9, L-10 and an L-13 `disable` run ending disabled: the common ending's context passes and the verdict requires `disabled`; an L-4 ending disabled: `INCOMPLETE`. The import and the release report carry `account_binding` exact, partial or conflict, and refuse conflict. (Reproduction 10.) **Revision 8:** L-8 with one turn counted twice, or two dispatches of one checkpoint: `INCOMPLETE`; L-13 with no dispatch and an unrelated turn: `INCOMPLETE`; a deadline run of an interrupt-claiming configuration that ended at the next hook while a response ran: `INCOMPLETE`, recorded as a fence (reproduction 10). | §10.2, §13.4, A.3 |
| IT-ACT-C/X, IT-ISO-C/X | Install alone in a fixture home; the first ordinary prompt; activation; disable; configuration as before | R5p-01 |
| IT-MEAS-C/X | Every measurement point of §6.6 fires | R5p-02 |
| IT-HELPER, IT-RESUME-C/X | The helper survives the parent; a second helper exits; cancel within 30 s; the resume targets the recorded id while a newer unrelated session exists | §9.3–9.5 |
| IT-CKPT-CRASH, IT-CRASH | `kill -9` during a checkpoint save, and during each transition with real processes | §8.4, §9.7 |
| E2E-SKEL-X, E2E-SKEL-C | The skeleton gates (§13.2) | Pass |
| E2E-LIVEGATE | Before Phase 9, a real binary is refused for dispatch on both providers; after it, dispatch works against fakes only in the harness | §13.3 |
| E2E-A1 … E2E-A9 (C and X) | R5p-A1 … A9 as specified. A9 covers the worked decisions W1–W5, W10, W11, W14, W16, W18 and W20. A3 has **four active children**, fixture-only, with an unrelated worker, a start after the pause and a surviving background process (§7.8). | Pass |
| E2E-STOP, E2E-HARD | Each failing ending of §7.7 is nudged, up to three times per stall, and then recorded; suspension with no extra model turn | §7.7 |
| E2E-PREMATURE-C/X | Your counterexamples end to end, in every band from normal to drain: an untouched coding task marked `--kind answer`; an unrelated green test after a partial edit; a `blocked` yield with independent work remaining; the agent's own pause after "implement this feature"; the same check repeated. Each is nudged, and the work continues. A read-only answer, a genuine missing input and a completion at 92 % each end the turn. **Revision 3 accepted the first four as endings, and renewed the nudge budget on the fifth.** | §7.7 |
| E2E-REASSESS-C/X | An early pause cleared by a child finishing, a released reservation, a raised threshold | Delivered within the latency bounds |
| E2E-RACE-C/X | Your prompt before and after admission; two wakes; a second process; an unhooked writer after the scan | Walkthrough B.3 holds |
| E2E-DUP-X | Codex: a dropped connection after `turn/start`; a missing `turn/completed`; a duplicate `clientId`; a gate-blocked dispatch with complete no-turn evidence, on exec and on the daemon; rule 0 with a gate that fails open | No replay except the documented cases; the rest `held(uncertain-delivery)` |
| E2E-NATIVE-C | Claude: a usage limit in an enabled project with D32 effective (no native wait; our wake continues), and with it ineffective (the three notification orders) | §9.8 |
| E2E-CYCLE | **Repeated pause and resume cycles** in one task, the same tick reused | Each cycle delivered once; carry-forward intact |
| E2E-HUMAN-C/X | **An intervening human action** during the wait and during dispatch | Precedence as in §9.4 |
| E2E-THROUGH-END-C/X | Takeover, disable (including a daemon turn), deadline expiry and an approval request, denied and recorded on every surface, each after the first resumed tool has started, and again after the receipt exists; across a nudge's follow-up turn; with the controller killed during one long response, where your terminal control still interrupts; with an upgrade attempted. **Revision 3's helper exited at `delivered`, so nothing could interrupt after the receipt.** | §10.4 |
| E2E-APPROVAL-C/X | **A pending approval** in a headless continuation | Recorded, surfaced, never answered; re-request as in §10.5 |
| PKG-5 | Each bundle runs with `python3 -I` on 3.11, 3.12 and 3.14 from its own runtime; no third-party import | Clean |
| SA-5 | Static audit: no forbidden method, flag or command (X3, §9.6, §10.3); no credential file opened; no network module in the runtime; no Git write; no `sbx` or `docker`; no hook command naming a project path | Clean |
| DOC-5 | Every command and option the skill texts and the document name exists, phase by phase | Clean |

### 14.4 Coverage by surface

Fixture IDs come first, then your live runs (A.3). A.4 reports the live results in this shape.

| Behaviour | Codex TUI | Codex exec | Claude interactive | Claude `-p` |
|---|---|---|---|---|
| Activation without quota in the prompt | E2E-A1-X; L-1-XT | E2E-A1-X; L-1-XE | E2E-A1-C; L-1-CI | E2E-A1-C; L-1-CP |
| Useful work in the reduced band (concrete result) | E2E-A2-X; L-12-XT | L-12-XE | E2E-A2-C; L-12-CI | L-12-CP |
| Useful work in the drain band (concrete result) | E2E-A9-X; L-2-XT | L-2-XE | E2E-A9-C; L-2-CI | L-2-CP |
| Proactive pause | E2E-A9-X; L-3-XT | L-3-XE | E2E-A9-C; L-3-CI | L-3-CP |
| Exact-session continuation | E2E-A5-X; L-4-XTa (attached, daemon) and L-4-XTd (after exit) | L-4-XE | E2E-A5-C; L-4-CIa (attached) and L-4-CId (after exit) | L-4-CP |
| Selection cancellation | E2E-A7-X; L-5-X | — | E2E-A7-C; L-5-C | — |
| Intervening human action | E2E-HUMAN-X; L-6-XT | — | E2E-HUMAN-C; L-6-CI | — |
| Pending approval and re-request | E2E-APPROVAL-X; — | L-7-XE | E2E-APPROVAL-C; — | L-7-CP |
| Repeated cycles | E2E-CYCLE; L-8-XT | L-8-XE | E2E-CYCLE; L-8-CI | L-8-CP |
| Control through turn end, after the first resumed tool and after stage 5 | E2E-THROUGH-END-X; L-13-XTa | L-13-XE | E2E-THROUGH-END-C; L-13-CIa | L-13-CP |
| Four children (**fixture-only**; live runs cover correlation only) | E2E-A3-X; F-X7 (two children) | E2E-A3-X | E2E-A3-C; F-C6 (three children) | E2E-A3-C |
| Your premature-stop counterexamples (fixture-only) | E2E-PREMATURE-X | E2E-PREMATURE-X | E2E-PREMATURE-C | E2E-PREMATURE-C |
| Disable and retirement | E2E-A1-X; L-9-X | (same install) | E2E-A1-C; L-9-C | (same install) |
| Two projects | IT-ISO-X; L-10-X | (same install) | IT-ISO-C; L-10-C | (same install) |
| Stopped sandbox (optional) | E2E-A6-X; L-11-X | (same) | E2E-A6-C; L-11-C | (same) |

### 14.5 Hand-over report (Phase 12)

- **Python:** results per component, interpreter and test ID, plus SA-5, PKG-5 and DOC-5.
- **No Swift, and no host–monitor check:** R5p has neither.
- **RQ-1 and RQ-2:** their results, if granted.
- **Capabilities:** K-1 … K-12 per surface, with the evidence behind each. Partial capabilities and remaining Assumptions are listed apart.
- **Your procedures:** Appendix A updated to the delivered commands, with changes marked.

---

## 15. Risks

| # | Item | Kind | Handling |
|---|---|---|---|
| K1 | Your university Claude sign-in may lack status-line `rate_limits`, the structured `/usage` report, or both (C1, C3) | Assumption (F-C1, F-C2) | Without the report, Claude is manual or partial, reported per surface. Without the status line, the probe stands alone (§6.2). |
| K2 | The probe may make a model request, or may not mark cached values | Assumption (F-C2) | Probe off; Claude wakes manual |
| K3 | A Codex transport may return cached values when no turn runs | Assumption (F-X1b per transport) | That transport is undated; wakes manual if no transport is dated |
| K4 | Codex hooks may run sandboxed, without network | Assumption (F-X2) | Codex measurement and wakes manual |
| K5 | Your Codex TUI may not use the daemon | Assumption (F-X3) | No attached Codex recovery; detached after exit |
| K6 | Codex hooks left untrusted or modified (X12) are skipped silently, including `SessionStart` | Risk | Revision-independent command strings keep trust across upgrades. `qm doctor`, `qm status` and the helper's pre-dispatch `hooks/list` check report it, and no dispatch happens (§9.6 check 1). |
| K7 | `Stop` nudges looping | Risk | At most three per stall; Claude's cap of 8 |
| K8 | The model ignores the step-sizing instructions | Risk | Hooks enforce launches, stopping and suspension; every decision is journalled |
| K9 | Clock jumps, sleep, or a missing zone database | Risk | Wall-clock rechecks after each chunk; UTC fallback, labelled |
| K10 | Several sessions in one worktree | Risk | The selection rule (§9.6 check 11), and the worktree's dispatch lock (§9.4) |
| K11 | Undocumented shapes change across CLI versions: `tool_response` content, `claude agents --json`, probe text, launch outputs | Risk | Versions recorded per session; `qm doctor` warns beyond the tested versions; on a parse failure, hold |
| K12 | Secrets in logs or copies | Risk | Redaction; digests of non-secret fields only; change records instead of copies; SA-5 |
| K13 | The runtime's own token overhead | Risk | Context only at session start, band changes and continuations, at most 1,500 characters |
| K14 | From a task's first checkpoint until it ends, an idle interactive session shows a short blocked line at each tick fire, every 10 min plus jitter | Accepted (D20) | Short text, with the next check. Busy sessions see no fires (C12). |
| K15 | Native mechanisms overlap our wake | Risk | D32 turns the Claude wait off; §9.8 holds rather than double delivery |
| K16 | A helper is lost and nothing else runs in the project | Risk; no supervisor by scope | The wake stalls until the next hook, `qm` call or start; `held(owner-lost)` (§9.10) |
| K17 | An unhooked writer opens the session after the last scan | Limit (K-7) | Re-scans at each hook of the continuation; the residual window during a long model response is stated (§9.4) |
| K18 | Tick expiry and jitter changed between versions (C12: 7 days, then 30 days in v2.1.330) | Risk | Retirement uses the creation time, the installed version's documented expiry, and the final fire |
| K19 | Integer precision makes many decisions near a threshold uncertain | By design | Uncertain decisions shorten or admit bounded steps, never pause |
| K20 | A deliberately evasive model bypasses the operator-only checks | Out of scope | Stated in §10.2 |
| K21 | Claude identity: `configDirectory` and `authMethod` cannot tell two accounts in one directory apart (C4) | Limit (K-12 partial) | A re-login (`loginExpiresAt`, `auth_success`) holds for your confirmation; the telemetry identifier where F-C2 qualifies it; otherwise status shows identity as partial (§6.4, §9.6) |
| K22 | A cross-session message counts as your prompt (C6) and supersedes a waiting wake | Limit | The safe direction. R5p never sets up cross-session messaging. |
| K23 | A live early pause needs an `exact` basis and a decay bound, which is rare, so in practice none is proven. The agent works until a reading reaches `suspend_at`, and the reserve absorbs any overshoot. | By design (R5p-04: the reserve counted once) | Fixtures cover early pauses; you can declare exact costs from your terminal |
| K24 | An `unknown` Codex bucket that actually governs is exhausted before any proactive pause | Limit (§6.3) | Handled as a confirmed block; from then on it governs by the provider-block rule; recovery from the last durable checkpoint, with later work unverified (§8.5) |
| K25 | The status line is undated, so between probes Claude's admission is more cautious | By design (D6) | A probe at most every 120 s, triggered by band changes |
| K26 | The native wait stays on, and ungated, when user, `--settings` or managed values set `autoContinueAtUsageLimit`, or if you decline D32 | Limit (K-11 partial) | `qm doctor` and status say so; late classification fences when the notification arrives (§9.8) |
| K27 | On Codex, a child's tool calls cannot be told from the parent's (X10), so a child could record the parent's completion | Limit | Requests that change the task are rejected while any child lives, and accepted only after every child is proven ended, when only the parent can act; the parent re-issues them then (§7.8, §11.4). The cost: one more bookkeeping call after the children end |
| K28 | With the native wait on, a late notification lets one model response run before the fence | Limit (K-11 partial) | Fenced at the next `PreToolUse`; recorded |
| K29 | An agent that ignores three nudges in a row, with no new result, ends its turn as `stopped_without_progress`, and nothing restarts it while you are away | Residual risk of your primary concern | Shown first in status and in the next `SessionStart`; E2E-STOP and E2E-PREMATURE-C/X bound it; only new results renew the budget; `stop.max_nudges` can be raised |
| K30 | The objective classifier takes a question of yours for a change request | Risk | One specific question at most ("implement it now, or answer only?"), which is an accepted ending; UT-OBJECTIVE lists the boundary cases |
| K31 | One model response costs more than the remaining reserve | Limit: hooks act between tool calls | Rule 5b saves a checkpoint before each tool call; a limit mid-response loses at most that response (§7.4, §8.5) |
| K32 | `loginExpiresAt` changes without a new sign-in, so re-login detection holds wakes when nothing changed | Assumption (F-C2 `login-stable`) | If it changes, every re-login check needs your confirmation (`qm posture accept`), and status says so |
| K33 | A status-line meter that the probe never reports; your university sign-in may show only a five-hour row | Limit | Held as `no-dated-source`, with the manual action; never cleared by another meter (§6.2) |
| K34 | A background process started by a tool call keeps running for a long time | Risk | `held(background-process)` names it; `qm proc release` from your terminal (§7.8) |
| K35 | A CLI upgrade invalidates every qualification of that provider | By design (§6.2) | Armed wakes hold `cli-upgraded`, with the cases to run again (§9.2) |
| K36 | Overage billing on an account that permits it | Limit: billing configuration is preserved, which does not guarantee that only included allowance is spent | Status says so; suspension before the provider limit; R5p never enables overage (§9.6) |
| K37 | A coding request phrased with no listed verb, path or check is classed `other`, and an untouched `--kind answer` then ends it | Residual risk of your primary concern | The path and check rules catch most; you can add verbs (`stop.change_verbs`); UT-OBJECTIVE lists the boundary prompts |
| K38 | The admission allowances σ and λ are too short for your account | Assumption: no document states them | Upper bounds only: admission is less cautious by what the reserve absorbs; any longer delay observed widens them; never a proof or a clearance (§7.2) |
| K39 | Claude's local settings file is shared by the repository and its worktrees (C20) | Limit | The plugin is enabled but inert where the project is not; D32 applies repository-wide; `qm doctor` lists the worktrees reached (§11.1) |
| K40 | A CLI that updates itself lapses every qualification of that provider | Risk | `qm doctor` warns when auto-update is on; armed wakes hold `cli-upgraded`, naming the cases to run again (§9.2) |

---

## 16. Out of scope

Out of scope here, as later ORBITAL work:
- a continuously running supervisor that revives lost helpers;
- a central scheduler or database;
- cross-agent quota allocation; the cockpit; remote control;
- bridge integration beyond detecting a bridge-owned writer and observing it (§18);
- buying capacity or redeeming resets;
- defence against a deliberately evasive model;
- macOS-specific behaviour;
- a permanent test suite (only on request).

---

## 17. Definition of done

- [ ] This revision approved; D1–D50 and U-1 … U-5 decided; RQ-1 and RQ-2 granted or declined.
- [ ] Phase F records received, with their recorded verdicts, and imported per §13.4. A further revision records what they changed.
- [ ] Every Stage L record carries its release evidence (CLI version, skill revision, configuration, account binding, trigger, session and turn, task result) and every record its `account_binding`; none with missing evidence, or with `conflict`, counts toward the release (§13.4).
- [ ] Every acceptance record decisive (D49): each case's verdict and each import pass only with their required labels. None is qualified by missing or empty values, an incomplete scan, a cleanup-only run or a missing account binding.
- [ ] Phases 1–9 committed, each as one functional implementation split by category, with their gates passed. Phases 1–8 dispatched only into fixtures; the live-dispatch gate opened only after the safety matrix passed (§13.3).
- [ ] The matrix passes on 3.14, 3.11 and 3.12, with deterministic acceptance for each skill independently.
- [ ] Documents reviewed; the hand-over recorded in this plan, with partial capabilities listed apart.
- [ ] Your Stage L records received, each with a recorded case verdict, and with a concrete task result where the case requires one, checked against the independent expected tests. Full R5p support is declared per provider only in a **named configuration** whose clearance, ownership, permission and operator-control requirements are qualified (§5.3), and only when every one of these is live and proven through stage 5 in it:
  - activation;
  - a real observation;
  - useful work in a reduced band;
  - a proactive pause;
  - one exact-session continuation;
  - your control after stage 5.
  
  Otherwise the partial coverage is named per surface and configuration, with shifted-policy and natural results, fixture-only coverage and manual-only configurations told apart.

---

## 18. Forward compatibility and the bridge

| Later need | Provided now | Added later without rework |
|---|---|---|
| R1a session selection | Continuation binds to the recorded id; never selects by recency; a selection change supersedes the wake | The host's authoritative selection replaces §9.6 check 11 |
| R2 authoritative outcome | Completion needs evidence, and is journalled | Within a delegated task, the skill arms no wake and reports through R2 events |
| R3 quota apart from context | Separate reading, context and token types | The usage panels read the same store |
| R4 control ownership | Owner, authority classes, takeover, fences and release per task | Mapped to R4's writer ownership |
| R1a "never append a turn to recover" | Never violated: a continuation is a new authorized step, never a recovery of a result | — |

**Bridge independence.** Both skills run with the bridge stopped, import nothing from `orbital_core.bridges`, and need no host. The bridge needs nothing from them.

**A bridge-owned task already running** (D30). The R1 bridge on this branch starts `claude … -p --output-format json --session-id <task id>` in a new process session, and strips its own variables from the child's environment (§2.2). So R5p recognizes a bridge-owned writer by **process ancestry**: a parent whose command line runs `orbital-bridge` or `orbital_core.bridges`. The launch shape, `-p` with `--session-id`, only corroborates it. On its own it is not enough, because an ordinary `claude -p --session-id` of yours must keep the full policy.

For such a writer, R5p is **observation-only**:
- its `SessionStart` registers it with role `bridge` (§9.4);
- the skill measures and reports;
- its hooks return no decision: no nudge, no denial, no pause, no tick, no wake;
- the helper never dispatches into that session, or into its worktree, while the writer lives (§9.6 check 13).

If a later bridge sets explicit markers (R2's plan names `ORBITAL_TASK_ID` and `ORBITAL_DISPATCH_ID`), the same rule applies to them.

---

## 19. Revision history

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-11-30 | Initial plan for your review (`36f3587`) |
| 2 | 2026-11-30 | All 21 findings of your review of Revision 1 addressed (`2e9f8f1`) |
| 3 | 2026-11-30 | Your review of Revision 2 (8 items) addressed (`4301eab`, §1.2):<br>• quota math with sample intervals, consumed against outstanding quota, and lower bounds only from fixtures or your settings;<br>• the productivity test;<br>• child correlation and possible write sets;<br>• source qualification per transport and surface;<br>• fencing tokens, instances, scans and control through turn end;<br>• the Codex correlation chain and no replay on incomplete streams;<br>• the native wait off in enabled projects;<br>• scoped retirement, change records and protected raw evidence;<br>• Appendix A repaired, with the three reported defects reproduced and fixed offline;<br>• fixture-only skeletons and a live-dispatch gate;<br>• the limits table; recommendations for U-1 … U-5 and RQ-1/RQ-2. |
| 4 | 2026-12-01 | Your review of Revision 3 (8 items) addressed (§1.2):<br>• premature-stop paths closed: completion bound to deliverables recorded before work, your stop only from explicit intent, renewal only on new results;<br>• bounded work operational: rule 5b and the step budget; a failed refresh never upgrades a stale reading;<br>• accounting: anchored bounds, admission-only allowances for the posting delay and the sample age, burn effects, Codex children closable at suspension, no binding by elimination, background processes;<br>• evidence for the actual blocking meter: the same meter or a qualified mapping, Codex freshness per read, identifiers like for like;<br>• delivery through turn end: attached receipts through the lease, daemon ordering, the controller until turn end, terminal evidence before replay, durable cancellation, conditional dispatch text;<br>• your account, permissions and recovery settings: re-login detection, effective restrictions, billing versus allowance, a wait you pick honoured, `/goal clear`;<br>• retirement by state, residual owners, no routine force, bookkeeping bound to its command, filtering before writing;<br>• decisive acceptance evidence: required labels per case and capability, toolkit repairs with negative fixtures, named configurations. |
| 5 | 2026-12-01 | Your review of Revision 4 (10 findings) addressed (§1.2):<br>• completion follows the obligation record: roles per named item, review, diagnose and report endings, already-correct and documentation-only work, parts that each need a result, revisions by your later prompts;<br>• accounting: the latest reading as the floor, stale first sight versus a paused blocker, policy versus exhaustion, low-use concurrency (W16–W20);<br>• freshness per window and incident, bucket governance by a block on that bucket, manual paths where the interface cannot date;<br>• replay over every page or a complete ordered stream with the gate's record, per transport; the returned turn id decides;<br>• authorship, background processes by descent, writer checks bound to the owner and repeated at admission;<br>• native-wait ownership by events, the deadline timer, lost launchers held, the nudge nonce, control-like scheduled text;<br>• account binding, same-path file changes, effect signatures and verifiable reconciliation;<br>• per-file ownership across linked worktrees, U-3's repository-wide effect, `config.toml` never written;<br>• the toolkit repaired with 36 before/after runs, owner runbooks corrected, case evidence exported;<br>• a minimum owner path, increments, and a version-invalidation table (§13.5). |
| 6 | 2026-12-01 | Your review of Revision 5 (13 items) addressed (§1.2): the F-X5 block's final check and validated pages; replay bound to its gate, session and prompt; F-C2 freshness connected to request, outcome and rows, one-of labels; identity contradictions first; completion per part with clear-intent retirement; Codex rollovers newer than every forecast, W21–W22; evidence-only attribution, W23; the deadline controller and native exit; durable process ownership; F-X6b-exec, 15/18 runs, release evidence; recursive handover sanitization; one prompt-ownership rule; effects settled only by evidence about the original call. 33 before/after runs. |
| 7 | 2026-12-01 | Your review of Revision 6 (13 findings) addressed (§1.2): a spawned stdio app-server counted as a writer and F-X5b-exec's final check after its scans; replay reconciled against the gate's turn with a work veto; usage outcomes tied to their requests and one answer for an uncalibrated debug log; exact identity only from user-specific evidence across the probes; completion evidence per part with a baseline; one freshness rule from the reset, provider exhaustion per bucket and per-incident flag evidence; inclusion evidence for attribution (W24); one controller table and the native-wait trace; ownership inherited across a handoff; per-case final states and one release record; type classes and an output allowlist; one prompt-ownership rule; authoritative non-occurrence before any retry. 52 before/after runs. |
| 8 | 2026-12-01 | Your review of Revision 7 (two owner-run blockers and 13 items) addressed (§1.2): every case block guarded by a successful start, terminal B on the current-case marker; F-C4's resume behind bound session, proven exit and a clean listing; writer roles by position; per-transport replay records with notification identity; F-C2's probe-wide model veto, quota endpoint, usable rows, complete streams; identity at every observation; baseline before editing and fail→pass evidence; flag-raised Codex incidents manual per incident; no attribution, inclusion only under an observed delay; F-C4b delivery and turn order, attached activity check, documented native events; helper exemption by record; bound release records, interrupt and fence apart, per-event writes, ordered terminal B; typed ingestion and exporter-owned prose; session-bound ownership with your words around quotes. 75 before/after runs of the published blocks and helpers, 0 mismatches. |

---

## Appendix A. Your verification procedures

These are the elaborated procedures for O-2.
- **Phase F (A.2)** uses only today's CLIs and the toolkit of A.5. It can run as soon as you approve it.
- **Stage L (A.3)** uses the planned `qm` interface. Phase 12 finalizes those commands against the delivered code and marks any change. Cases that dispatch need a build past the live-dispatch gate (§13.3).
- **Optional experiments (E-…)** are in their own subsection, apart from the copyable procedures.

### A.1 Conventions, toolkit and the handover record

- **Where.** Each provider's runs happen in that provider's sandbox only (P5): Claude runs in your Claude sandbox, Codex runs in your Codex sandbox. Everything goes under `QMF_ROOT`, by default `$HOME/qm-feasibility`, outside any repository.
- **Install the toolkit once per sandbox.** The files are in A.5, between `qmf-file` markers. The command below extracts them from this plan in your ORBITAL checkout. They are the files I tested offline (§3.3).

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"
PLAN="${ORBITAL:?set ORBITAL to your ORBITAL checkout}/plans/R5p.md"
mkdir -p -m 700 "$QMF_ROOT" && python3 -I - "$PLAN" "$QMF_ROOT" <<'EOF'
import os, re, sys
fence = "`" * 3
text = open(sys.argv[1]).read()
files = re.findall(r"^<!-- qmf-file: (\S+) -->\n" + fence + r"[a-z]*\n(.*?)^" + fence + "$", text, re.S | re.M)
for name, body in files:
    path = os.path.join(sys.argv[2], name)
    with open(path, "w") as f:
        f.write(body)
    os.chmod(path, 0o755 if name.endswith(".sh") else 0o644)
    print("wrote", path)
sys.exit(0 if len(files) == 17 else "FAIL expected 17 toolkit files, found %d" % len(files))
EOF
```

- **One private run directory per run.** `. "$QMF_ROOT/qmf.sh" <CASE>` creates `$QMF_ROOT/runs/<CASE>-<UTC time>/`, mode 0700 from creation, with a scratch project in `work/`. It prints the run id and a fresh marker. Logs never accumulate across runs, and the script refuses an existing directory. Hook logs, captures and checks are created 0600.
- **Markers.** `QMF_MARK` stays in your shell: it is not exported, and only its digest is written to disk. A CLI can therefore learn it only from your prompt. Type it only where a case says so, and never reuse one. Codex memories are off by default (X16); if you enabled them, recall alone proves nothing, and the thread id and hook evidence decide.
- **Ids, never by hand.** `python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR"` prints the last session or thread id the hooks logged, and fails visibly when there is none. No step asks you to paste an id into a `<placeholder>`.
- **Decisive results** (D49). Every check is recorded, **every failed check exits nonzero**, and **nothing passes by accident**:
  - `qmcheck.py --record "$QMF_DIR" --label <name> handover.json '<assertions>'` prints PASS or FAIL per assertion, appends each to `checks.jsonl`, and exits 1 on any FAIL. A missing value passes only `== null`. An expected value that is itself missing, such as an empty `#sha:` from an empty shell variable, fails every comparison, so two missing ids never compare equal. Orderings need numbers.
  - `qmcheck.py --record "$QMF_DIR" --label <name> handover.json --from <path>` records a decision that `handover.py` computed and the regression tested: free fires, failed requests, an observed reset, the account binding. A missing decision, as from a missing log, is recorded INCONCLUSIVE, never PASS.
  - `qmmark.py`, `qmproc.py`, `qmsnap.py`, `qmtask.py`, `qmwriter.py` and `qmctx.py` record their results the same way and exit nonzero on failure.
  - `qmcheck.py --record "$QMF_DIR" --label <name> --result PASS|FAIL|INCONCLUSIVE --note "<text>"` records one decided outcome. An inconclusive outcome is always recorded, never left out.
  - **Every case ends with `python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"`, then one last `handover.py` run.** That last `handover.json` carries every check's result per label, the labels the case requires and the verdict: it is the one you send back, and the one `qm qualify import` reads. The verdict prints `CASE PASS` only when at least one check was recorded, every check passed, **and every label the case requires passed** (the table below). It prints `CASE FAIL` when any check failed, and `CASE INCOMPLETE` when none was recorded, one was inconclusive, or a required label is missing, naming them; both exit 1. So a run that only checked your settings at cleanup can never pass. A **capability label** (F-C2's `debug-log`, `login-stable`, `relogin-detected`) qualifies something other than the case: when it is inconclusive, the verdict still decides the case and lists the label as a capability this run did not qualify; when it fails, the case fails. A **Stage L** verdict also reads the run's release record (A.3). Paste the line into your record.
  - Observations that no script can decide are listed under **Observe**. They go into your record as observations, never as a pass.
- **Required labels per case.** `qmcheck.py` holds this table, so the verdict needs no flag from you. `qm qualify import` enforces the same table, plus the labels each capability needs (§13.4).

  | Case | Required labels (each Phase F case also needs `context`, `settings-unchanged` and `account`) |
  |---|---|
  | F-C1 | `F-C1` |
  | F-C2 | `calibration`, `no-model-request`, `classes`, `cached-fallback|usage-fetch` (either), `recursion`; the capability labels `debug-log`, `login-stable` and `relogin-detected` are recorded and exported, never required (below) |
  | F-C3 | `tick`, `free-fires`, `failed-requests`, `cleanup` |
  | F-C3b | `admitted-follows-context`, `admitted-keeps-tick`, `ungated-retires` |
  | F-C4 | `process-exited`, `liveness`, `F-C4` |
  | F-C4b | `sigint-interrupts` |
  | F-C5 | `correlation`, `approval`, `posture`, `restriction-change`, `init-order` |
  | F-C5b | `blocked-dispatch` |
  | F-C6, F-X2, F-X7 | the case's own label |
  | F-X1 | `F-X1`, `observations` |
  | F-X1b | `reads`, `reset-without-turn`; the capability labels `flags-coherent` (informational: it qualifies nothing) are recorded and exported, never required |
  | F-X1c | `reads`, `observations` |
  | F-X3 | `writer-model`, `owner`, `F-X3`, `pages-complete`, `idle` |
  | F-X4 | `interrupt-call`, `turn1`, `turn2`, `interrupt`, `approval-outcome` |
  | F-X5 | `writer-state`, `F-X5`, `process-exited`, `approval`, `permission-mode` |
  | F-X5b-exec | `writer-state`, `blocked-dispatch` |
  | F-X5b-daemon | `blocked-dispatch` |
  | F-X6a | `files`, `F-X6a` |
  | F-X6b-daemon | `F-X6b`, `goal-active`, `goal-after`, `goal-cleared` |
  | F-X6b-exec | `F-X6b`, `goal-after`, `goal-cleared` |
  | L-… | `context`, the case's own label and `no-automatic-work-left`, plus `task-result`, `marker` or `unfinished-at-second-pause` where A.3 says so; L-9 needs `disable-residual` and `disable-final`. Your settings are checked once, by the setup, which needs `settings-unchanged`, `directory-idle`, `cleanup-disable` and `cleanup-remove`. |
- **Known cases only.** `qmf.sh` refuses a case id that is not in this table, so no run can start without the labels its verdict will require.
- **Context, account and pages.** Each case ends with `qmctx.py`, which records `context`: the same home as at the case's start, a working directory inside the case, the disposable `CODEX_HOME` for Codex, and every hook of the case run inside its directory. Each Phase F case reads the account, `account/read` into `account.rpc.txt` or `claude auth status` into `session.auth.json`, and records `account` from it. A documented signed-out answer (`account: null` with `requiresOpenaiAuth: true`, or `authMethod: none`) is accepted as what it is: `account` is INCONCLUSIVE, so the case is incomplete, never failed and never passed. List scans use `--all-pages`, and their checks require `pages_complete`.
- **After a CLI upgrade.** Each handover records the CLI version. `qm qualify import` refuses a record from another version than the one installed, and an armed wake holds `cli-upgraded` until you import again (§9.2). So after an upgrade, run again the cases of the capabilities you rely on (§13.4).
- **`rpc.py` exit status:**
  - 0: every call was answered, every paged scan was complete and, with `--linger-turn`, the turn ended with the expected status (`--expect-turn`, default `completed`);
  - 2: an RPC error;
  - 3: a timeout;
  - 4: the app-server failed or exited, so the stream is incomplete and proves nothing;
  - 5: the turn ended with another status;
  - 6: a paged scan still had a cursor after 200 pages: incomplete, so it proves nothing about absence;
  - 64: a usage error.
- **Your settings stay as they were**, even when a case fails:
  - **Claude** runs pass their hooks with `--settings <file>` for that invocation only. Nothing persistent is written to your settings. Each case starts with `qmsnap.py save` of `~/.claude/settings.json` and ends with `qmsnap.py verify`.
    - `qmsnap.py` compares metadata (size, modification time, inode), the shape of keys, and each string by a **keyed digest**: HMAC-SHA-256 with your local salt, which never leaves the private run directory and is useless without the salt. So a hook command changed to another of the same length fails. It stores no value and no unkeyed digest, and never looks under a key that may hold credentials, nor at a string shaped like one.
    - Claude records the trust decision for each scratch directory in its own state file (`~/.claude.json`), not in settings. It is harmless, and is not restored.
  - **Codex** runs use a **disposable `CODEX_HOME`**, so no trust record, hook entry or configuration change ever reaches your real `CODEX_HOME`. Each case checks your real `config.toml` and `hooks.json` before and after, by metadata and key shape only. Set it up once, as below: you sign in there yourself. Credentials are never copied.
  - **Stage L** works in a disposable clone of your project, and ends with a cleanup block that you run even after a failure (A.3). It never uses `remove --force`, and records whether `disable` and `remove` succeeded.
- **Budgets.**
  - Probe hooks time out at 30 s; `SessionEnd` and `Interrupt` at 3 s, the Codex maximum.
  - `rpc.py` inside a hook uses `--deadline 25` under a 40 s timeout.
  - List calls page with `--all-pages`, checks use the aggregate over all pages (`ids_all`), and a scan cut short is reported (`pages_complete`).
- **Labels.** Every record says **shifted-policy** or **natural**:
  - *shifted-policy suspension* and *shifted-policy recovery* mean that thresholds moved from your terminal (`qmshift.py`);
  - *natural provider reset* means a real `resets_at` passed and a dated reading showed the window lower.

  A cheap task may finish before an integer meter moves. No case requires the meter to move unless it says natural.
- **Privacy.** `handover.py` writes `handover.json` from allowlisted fields only: versions, times, counts, flags, quota values, check results and digests of ids. Account identifiers appear only as references salted with `$QMF_ROOT/.salt`, one per identifier, a random value that never leaves your sandbox. `qm qualify import` can match them there, like for like, and they mean nothing anywhere else. It never includes prompt, response or tool text, paths, emails, account ids, status-line commands or credentials (UT-PRIV; tested with planted secrets). A malformed typed value is exported as its type class, never as its value or text, and a final allowlist of output shapes turns any remaining free text, path or email, in a value or a key, into `redacted:<digest>` (§11.10, reproduction 11). **Send back only `handover.json` and your filled record.** The raw run directory stays with you, private; delete it when you no longer need it. Never paste a credential.
- **Case evidence.** Every `handover.json` ends with `case_evidence`, the sanitized fields an import binds to. For a Phase F case: the CLI version (version number only), the account reference and whether it binds exactly, partially or in conflict, session and turn references, and the case verdict. For a Stage L case it is **the release record the verdict itself reads** (A.3): the CLI version, the skill revision (hex), the named configuration (one of the four NC names), the account binding and reference, the trigger (`shifted-policy` or `natural`, from the run's `label.txt`), the final state, the dispatches with their session and turn references, L-13's turn record, the task result and the verdict. Each field is validated before export; a value that fails is `invalid`, a null or invalid field is one the verdict lists as missing, and an import refuses a record whose binding fields are missing or invalid.
- **Cost.** A few short ordinary turns, to calibrate evidence or to run a test task. No step sends a prompt to refresh quota (OD-4).

One-time setup of the disposable Codex home, in your Codex sandbox:

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"
REAL_CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"; printf '%s\n' "$REAL_CODEX_HOME" > "$QMF_ROOT/real-codex-home.txt"
mkdir -p -m 700 "$QMF_ROOT/codex-home"
CODEX_HOME="$QMF_ROOT/codex-home" codex login    # your own sign-in, stored only in the disposable home
```

Before each Codex case: `export CODEX_HOME="$QMF_ROOT/codex-home"`.

Record template, one per run:

```
Run id:                          Case and surface:                   Date/time (date -Is), TZ:
CLI and version:                 Sign-in type:                       Invocation:
Label (shifted-policy | natural): CASE verdict line (paste):
Checks (paste the PASS/FAIL lines):
Observed (only what the case asks; no ids, no emails, no prompt text):
Result (pass · fail · partial · inconclusive · unsupported):          Notes:
```

### A.2 Phase F probes

#### Claude Code (your Claude sandbox, university sign-in)

**F-C1 · Status-line windows, decimals and decay.** Settles C1 for your sign-in. The status line is undated by design (§6.2), so this run does not try to date it or compare it with `/usage`. It shows which windows appear, their decimals, and whether values fall before `resets_at`.

```bash
if . "$QMF_ROOT/qmf.sh" F-C1 && cd "$QMF_DIR/work" && git init -q; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
claude --version > "$QMF_DIR/version.txt"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
python3 -I -c 'import json, os
p = os.path.expanduser("~/.claude/settings.json")
d = json.load(open(p)) if os.path.exists(p) else {}
print((d.get("statusLine") or {}).get("command", ""))' > "$QMF_DIR/orig-statusline.txt"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,Stop --statusline > "$QMF_DIR/settings.json"
printf 'Prompt 1:  Reply with the single word ready. (run %s)\n' "$QMF_RUN"
claude --settings "$QMF_DIR/settings.json"
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the session:
1. Wait 15 s without typing.
2. Type prompt 1 and wait 30 s.
3. Type `/usage`. On your record, note which plan rows it shows, but no account details. This is for your information only: nothing compares it with the status line.
4. Type `Reply with the single word again.`, wait 15 s, then `/exit`.

Your own status line keeps working: the wrapper runs it with the same input.

```bash
if qmf_ok; then
claude auth status > "$QMF_DIR/session-end.auth.json"   # the closing identity observation (§13.4)
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-C1 "$QMF_DIR/handover.json" 'statusline.captures>=5' 'hooks.events.UserPromptSubmit>=2'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --hooks-required
python3 -I -c 'import json, sys; s = json.load(open(sys.argv[1]))["statusline"]
print("windows first:", s["first"]["windows"], "| last:", s["last"]["windows"])
print("decimals:", s["value_decimals"], "| window changes:", s["window_changes"], "| captures without rate_limits:", s["rate_limits_absent"])' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Observe:**
- whether `rate_limits` is absent before the first response and present after it;
- **which windows appear**: `five_hour`, `seven_day`, `spend_limit`. A missing window is not a failure: the probe then stands alone for it (§6.2, K1);
- the number of decimals;
- whether any value **fell** between captures before its `resets_at`. A fall confirms that the window decays (`rolling`, §6.1). No fall proves nothing, because the five-hour window is documented as rolling (C1).
- the `resets_at` of each window. `qm qualify import` compares only these instants with F-C2's probe rows of the same account, never the values, to qualify the mapping of §6.2.

**F-C2 · The isolated `/usage` probe, qualified on its own.** Settles C2, C3 and C16 for your sign-in, and K-3 for Claude. It calibrates the no-model-request channel against a successful **and** a failed model request, classifies each kind of result, and never relies on zero tokens.

```bash
if . "$QMF_ROOT/qmf.sh" F-C2 && mkdir -p -m 700 "$QMF_DIR/probe-cwd" "$QMF_DIR/p4" "$QMF_DIR/p5" && cd "$QMF_DIR/probe-cwd"; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
claude --version > "$QMF_DIR/version.txt"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
printf '%s\n' 'claude_code\.api_request\b' 'claude_code\.api_error\b' '/v1/messages' '(?i)api.{0,20}error|status.{0,5}[45][0-9][0-9]' \
  '(?i)\b(?:GET|POST)\s+\S*?(?P<ep>/[\w./-]*usage[\w./-]*)' \
  '(?i)(?P<ep>/[\w./-]*usage[\w./-]*)\S*\s+.{0,80}?(?:HTTP|status|->)\W{0,3}2\d\d\b' \
  '(?i)(?P<ep>/[\w./-]*usage[\w./-]*)\S*\s+.{0,80}?(?:(?:HTTP|status|->)\W{0,3}[45]\d\d\b|\b(?:ECONN\w+|ETIMEDOUT|ENOTFOUND|EAI_AGAIN)\b)' \
  > "$QMF_DIR/patterns.txt"   # 5-7: a usage request, its success, its failure, each naming the endpoint it belongs to
qmf_claude() {  # qmf_claude NAME ARGS...  one print-mode run with OpenTelemetry on the console and a debug file
  n=$1; shift
  CLAUDE_CODE_ENABLE_TELEMETRY=1 OTEL_LOGS_EXPORTER=console OTEL_METRICS_EXPORTER=none OTEL_TRACES_EXPORTER=none \
  OTEL_LOGS_EXPORT_INTERVAL=1000 QM_PROBE=1 timeout 180 \
    claude -p "$@" --output-format stream-json --verbose --no-session-persistence \
      --debug-file "$QMF_DIR/$n.debug.txt" > "$QMF_DIR/$n.stream.jsonl" 2> "$QMF_DIR/$n.otel.txt"
  echo $? > "$QMF_DIR/$n.exit"
}
qmf_claude cal "Reply with the single word ok." --settings '{"disableAllHooks":true}'                       # one successful model request
qmf_claude calfail "Reply with the single word ok." --model qmf-no-such-model --settings '{"disableAllHooks":true}'   # a request the server rejects
( export HTTPS_PROXY=http://127.0.0.1:9 HTTP_PROXY=http://127.0.0.1:9                    # a request that never reaches it
  qmf_claude calfailnet "Reply with the single word ok." --settings '{"disableAllHooks":true}' )
qmf_claude p1 "/usage" --settings '{"disableAllHooks":true}'
qmf_claude p2 "/usage" --settings '{"disableAllHooks":true}'                             # immediately again: throttled?
sleep 130; qmf_claude p3 "/usage" --settings '{"disableAllHooks":true}'
( export HTTPS_PROXY=http://127.0.0.1:9 HTTP_PROXY=http://127.0.0.1:9                    # forced fetch failure: never fresh
  qmf_claude p6 "/usage" --settings '{"disableAllHooks":true}' )
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR/p4" SessionStart,UserPromptSubmit,Stop,SessionEnd --extra '{"disableAllHooks": true}' > "$QMF_DIR/p4/settings.json"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR/p5" SessionStart,UserPromptSubmit,Stop,SessionEnd > "$QMF_DIR/p5/settings.json"
mkdir -p -m 700 "$QMF_DIR/calp4" "$QMF_DIR/calp5"   # the same two settings variants, calibrated with a real model request each
cp "$QMF_DIR/p4/settings.json" "$QMF_DIR/calp4/settings.json"; sed "s#$QMF_DIR/p5#$QMF_DIR/calp5#g" "$QMF_DIR/p5/settings.json" > "$QMF_DIR/calp5/settings.json"
qmf_claude calp4 "Reply with the single word ok." --settings "$QMF_DIR/calp4/settings.json"
qmf_claude calp5 "Reply with the single word ok." --settings "$QMF_DIR/calp5/settings.json"
( export HTTPS_PROXY=http://127.0.0.1:9 HTTP_PROXY=http://127.0.0.1:9                    # the forced-failure variant of p6, with a model request
  qmf_claude calp6fail "Reply with the single word ok." --settings '{"disableAllHooks":true}' )
qmf_claude p4 "/usage" --settings "$QMF_DIR/p4/settings.json"   # hooks configured but disabled: none may fire
qmf_claude p5 "/usage" --settings "$QMF_DIR/p5/settings.json"   # hooks enabled: the positive control for recursion
claude auth status > "$QMF_DIR/session-end.auth.json"            # the login epoch again, minutes later, with no sign-in between
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
for d in p4 p5; do python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR/$d" > "$QMF_DIR/$d/handover.json"; done
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label calibration "$QMF_DIR/handover.json" \
  'files."cal.otel.txt".matches.0>=1' 'files."calfail.otel.txt".matches.1>=1' 'files."calfailnet.otel.txt".matches.1>=1' \
  'files."calp4.otel.txt".matches.0>=1' 'files."calp5.otel.txt".matches.0>=1' 'files."calp6fail.otel.txt".matches.1>=1'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label debug-log "$QMF_DIR/handover.json" --from debug_calibration.decision   # a capability label (§13.4)
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label no-model-request "$QMF_DIR/handover.json" --from no_model_request.decision   # p1-p6, every channel
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label classes "$QMF_DIR/handover.json" 'exits."p1.exit"=="0"' \
  'files."p1.stream.jsonl".probe_class=="fresh"' 'files."p1.stream.jsonl".populated==true'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label cached-fallback "$QMF_DIR/handover.json" --from cached_fallback.decision
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label usage-fetch "$QMF_DIR/handover.json" --from usage_fetch.decision
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label recursion "$QMF_DIR/p5/handover.json" 'hooks.events!=null'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label recursion "$QMF_DIR/p4/handover.json" 'hooks==null'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label recursion "$QMF_DIR/handover.json" 'exits."p4.exit"=="0"' 'files."p4.stream.jsonl".probe_class!=null'   # the negative control really ran
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
if python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'files."session.auth.json".login_ref!=null' \
     'files."session-end.auth.json".login_ref==@files."session.auth.json".login_ref' > /dev/null
then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label login-stable --result PASS --note "the login epoch stayed the same without a sign-in"
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label login-stable --result INCONCLUSIVE --note "no login epoch, or it changed without a sign-in: re-logins will need your confirmation"; fi
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR"
python3 -I -c 'import json, sys; f = json.load(open(sys.argv[1]))["files"]
print("probe classes:", {k: (f[k].get("probe_class"), f[k].get("populated")) for k in sorted(f) if k.endswith(".stream.jsonl")})
print("telemetry account references in the probes:", {k: len(f[k].get("account_uuid_refs") or []) for k in sorted(f) if k.startswith("p") and k.endswith(".otel.txt")})
print("debug-log matches [api_request, api_error, request path, error, usage request, success, failure]:", {k: f[k]["matches"] for k in sorted(f) if k.endswith(".debug.txt")})
print("usage requests tied to their outcomes:", {k: f[k].get("usage") for k in ("p1.debug.txt", "p6.debug.txt") if k in f})' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

The probe is not compared with the status line: the status line is undated, so §6.2 never allows the comparison. The probe is qualified on its own, by the checks above.

**Observe and decide:**
- **Calibration.** `cal` must show an `api_request`, and both `calfail` (a request the server rejects) and `calfailnet` (one that never reaches it) an `api_error` in the OpenTelemetry output; the `calibration` check records it. If any is missing, `calibration` **fails**, and the no-model-request point cannot be established even when the probes show zero. If `calfail` shows no event at all, your CLI may refuse an unknown model before any request: run F-C2 again with a model name your plan rejects.
- **Debug log.** `debug-log` is a **capability label**, decided once by `handover.py` (`debug_calibration`): the debug log marks `cal` and both failed requests. Note whether its lines are timestamped. It qualifies the calibrated debug log, which two things need: `usage-fetch` and F-C3's failed-request point. **What an uncalibrated debug log permits, one answer for the block, the verdict and the importer:** `usage-fetch` cannot pass (its decision refuses an uncalibrated log); `cached-fallback`, which reads no debug log, can still qualify K-3; the case verdict can still PASS, and its line lists `debug-log` among the capabilities this run did not qualify; `qm qualify import` grants K-3 from that verdict and leaves the debug log, `usage-fetch` and F-C3's failed-request point unqualified (§13.4). Revision 6 required `debug-log` in the verdict, called it voiding both alternatives in this text, and let the importer make an exception: three different answers.
- **No model work in any probe, on any channel.** `no-model-request` is one decision over `p1`–`p6`: their telemetry (patterns 0 and 1), their debug logs when the debug log is calibrated (pattern 2, the model endpoint), and their own streams (an assistant, tool-result or partial-message record). Revision 7 vetoed debug lines in `p1`–`p3` only, so a model request in `p5`'s calibrated debug log, with silent telemetry, passed.
- **Every probe variant is calibrated.** The probes run under three settings variants: hooks disabled (`p1`–`p3`), hooks configured but disabled (`p4`), hooks enabled (`p5`), and a forced fetch failure (`p6`). Each variant gets its own real model request (`cal`, `calp4`, `calp5`) or forced failed request (`calfailnet`, `calp6fail`), so `no-model-request` on `p1`–`p6` rests on a channel shown to report requests under that same variant.
- **Two ways to qualify freshness; one is enough, and the verdict, the record and the importer agree.** The required entry is `cached-fallback|usage-fetch`: either label passing satisfies it, the other is then not counted as open, and the case can pass. **`usage-fetch`** ties each outcome to its own request **to the quota endpoint** (`/api/oauth/usage`, an Assumption this run confirms): patterns 5–7 each name the request's endpoint as `(?P<ep>…)`, an outcome counts only when an earlier, still unanswered request to the same endpoint precedes it in the same log, and a request to any other URL containing "usage" (analytics, telemetry) counts for nothing. Revision 7 passed success and failure on two different analytics URLs. It passes only when the debug log is calibrated (`debug-log`), `p1`'s log shows at least one usage request answered by its success and nothing failed, untied or unanswered, `p1` is a complete fresh report with rows (the rows that request returned), `p6`'s log shows a usage request answered by its failure and none by a success, and `p6` is a complete, non-empty stream that is not fresh. **`cached-fallback`** passes only for a populated `p6` marked last-known, against a fresh `p1` with rows. **Failures that void both:** `p1` not a complete fresh report with **usable rows** (each a known kind, a numeric value and a reset time: Revision 7 counted an empty object as a row) or with a malformed line (Revision 7 passed `cached-fallback` on a corrupt `p1`); `p6` empty or incomplete; `calibration` or `no-model-request` not passing. An uncalibrated debug log voids `usage-fetch` only. A `p6` classified fresh fails both, and the case. Revision 6 accepted "Rendering locally cached usage report: OK." and "Usage display formatter error: falling back to cached display." as the success and failure, with no usage request in either log; neither line names an endpoint or follows a request, so reproduction 3 shows them refused. **If patterns 5–7 never match your CLI's lines, send me their shape:** until then `usage-fetch` stays unqualified, K-3 rests on `cached-fallback` alone, and without it Claude's automatic recovery is reported unqualified (manual-only), never assumed.
- **Classes.** `p1` is `fresh`, with rows. `cached-fallback` passes **only** when `p6`, a forced failure right after a fresh probe, shows a populated last-known report classified `cached`. A zero-byte or incomplete `p6` is inconclusive. A complete `p6` that is `failed` or `empty` is also inconclusive: the cached marking was not demonstrated, so it stays unqualified, and Claude's automatic clearance (K-3) is not granted from this run (§13.4). A `p6` classified `fresh` fails. Revision 4 passed a failed or empty `p6`, and even a zero-byte one. Note whether `p2` is `throttled`.
- **Login epoch.** `login-stable` compares `loginExpiresAt` at the start and the end, with no sign-in between. It is a capability label, like `debug-log`: if it is missing or changed, re-login detection asks for your confirmation each time (K32), the verdict lists it as not qualified, and K-3 is unaffected.
- **Telemetry identity.** Note whether each probe's telemetry carries an account reference. If every probe does, you may set `claude.identity = telemetry` (§6.4).
- **Your settings' `env`.** A settings `env` block overrides exported variables (C21). If yours sets OpenTelemetry variables, the console exporter above is overridden, and `calibration` fails visibly rather than passing on missing evidence; move those variables out for the run, or tell me and I will adapt the block.

**Optional, F-C2 re-login step.** It shows that the login epoch changes on a sign-in, which re-login detection relies on. In the same F-C2 run directory, start a scratch session, sign in again with `/login` to the same account, `/exit`, then:

```bash
if qmf_ok; then
claude auth status > "$QMF_DIR/session-relogin.auth.json"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
if python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'files."session-relogin.auth.json".login_ref!=null' \
     'files."session-relogin.auth.json".login_ref!=@files."session-end.auth.json".login_ref' > /dev/null
then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label relogin-detected --result PASS --note "the login epoch changed on a sign-in"
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label relogin-detected --result INCONCLUSIVE --note "no change of the login epoch on a sign-in"; fi
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```
- **No recursion.** `p5` shows hook events, the positive control; `p4` shows none.
- **Account.** `authMethod` is `claude.ai`.
- **On its own.** Nothing here depends on the status line. A status line that omits a window leaves the probe fully qualified.

**F-C3 · A blocked tick is identified exactly, free over the full interval around each fire, and only the test task is deleted.** Settles C12 and D20, and, with F-C3b, K-4 for Claude interactive. Run it after an F-C2 whose `debug-log` check passed: it reuses those calibrated patterns.

```bash
if . "$QMF_ROOT/qmf.sh" F-C3 && cd "$QMF_DIR/work" && git init -q; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
claude --version > "$QMF_DIR/version.txt"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
C2=; for d in $(ls -d "$QMF_ROOT"/runs/F-C2-* 2>/dev/null | sort -r); do grep -q '"label": "debug-log".*"result": "PASS"' "$d/checks.jsonl" 2>/dev/null && { C2=$d; break; }; done
if [ -n "$C2" ]; then cp "$C2/patterns.txt" "$QMF_DIR/patterns.txt"; else echo "NOTE no F-C2 run with a calibrated debug log: the failed-request point will be inconclusive"; fi
python3 -I -c 'import json, os
p = os.path.expanduser("~/.claude/settings.json")
d = json.load(open(p)) if os.path.exists(p) else {}
print((d.get("statusLine") or {}).get("command", ""))' > "$QMF_DIR/orig-statusline.txt"
TICK="QMTICK $QMF_RUN"; DECOY="QMDECOY $QMF_RUN"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,Stop,SessionEnd --gate-exact "$TICK" --statusline > "$QMF_DIR/settings.json"
printf 'Prompt 1:  Use the CronCreate tool twice, not durable: first a recurring task with the cron expression */2 * * * * whose prompt is exactly the text between the quotes: "%s"; then a recurring task with the cron expression 59 23 31 12 * whose prompt is exactly "%s". Then call CronList and reply with the word scheduled.\n' "$TICK" "$DECOY"
printf 'Prompt 2:  Call CronList. Then call CronDelete with the id of the one scheduled task whose prompt is exactly the text between the quotes: "%s". Delete no other task. Then call CronList again and reply done.\n' "$TICK"
printf 'Prompt 3:  Call CronList, then CronDelete for the task whose prompt is exactly "%s", then reply done.\n' "$DECOY"
claude --settings "$QMF_DIR/settings.json" --debug-file "$QMF_DIR/session.debug.txt"
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the session:
1. Type prompt 1. It contains the tick text inside a longer sentence, so it is **not** blocked.
2. Wait 9 minutes without typing. Then wait for the next blocked line, and **2 more minutes** after it, so that no fire's window overlaps your next prompt.
3. Type prompt 2, then prompt 3.
4. `/exit`.

```bash
if qmf_ok; then
claude auth status > "$QMF_DIR/session-end.auth.json"   # the closing identity observation (§13.4)
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label tick "$QMF_DIR/handover.json" 'hooks.tick_crons_max>=1' 'hooks.ticks.1!=null'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label free-fires "$QMF_DIR/handover.json" --from statusline.free_fires
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label failed-requests "$QMF_DIR/handover.json" --from 'files."session.debug.txt".failed_requests'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label cleanup "$QMF_DIR/handover.json" \
  'hooks.crons_history~[1,1]' 'hooks.crons_history~[0,1]' 'hooks.crons_history.-1==[0,0]'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); f = d["files"].get("session.debug.txt", {})
print("fire intervals:", (d.get("hooks") or {}).get("fire_bounds"), "| status line per fire:", (d.get("statusline") or {}).get("fire_windows"))
print("debug log per fire [api_request, api_error, request path, error]:", f.get("fire_windows"), "| control window:", f.get("control_matches"))' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Observe and decide:**
- **Identified exactly.** The task in `session_crons` (C5) has exactly the tick text, and every blocked fire was an exact match. Prompt 1, which only contains the text, passed.
- **Free over the full interval around each fire** (`free-fires`). Each fire's interval is the whole idle span around it: from 5 s after the last `Stop` or prompt before it, or from the previous fire, to your next prompt, or the next fire. The intervals tile the idle span, so a request anywhere in it counts. Claude Code's own `cost.total_api_duration_ms` must not rise anywhere in them, measured from the last capture before each interval. The positive control, the window after prompt 1, must show a rise. **Missing evidence is inconclusive, never a pass or a failure:** a capture gap over 15 s, a side of a fire without a capture, or a control without a rise records `free-fires` INCONCLUSIVE.
- **Failed requests too** (`failed-requests`). Only the calibrated debug log can also exclude a failed request in those intervals, because a failed request may not move the response duration. A missing, untimestamped or uncalibrated log is missing evidence: INCONCLUSIVE, so the case ends `CASE INCOMPLETE`, and K-4 stays unqualified.
- **The production classifier.** Gating compares the whole prompt after stripping surrounding whitespace only, as the runtime will (§10.3). A quoted or embedded copy of the tick text, like prompt 1, is yours and is never blocked; an exact copy with surrounding whitespace is gated.
- **Only the test task deleted.** After prompt 2 the history shows the tick gone and the decoy kept (`[0, 1]`). Prompt 3 then removes the decoy.
- **Transcript.** Note whether the blocked fires appear in the conversation, and how (C6).

**F-C3b · An admitted tick is followed, and an ungated one retires itself, even with an older context in the history.** Settles the conditional tick text of §10.7, the rest of K-4. It costs two small model turns.

```bash
if . "$QMF_ROOT/qmf.sh" F-C3b && cd "$QMF_DIR/work" && git init -q && mkdir -p -m 700 "$QMF_DIR/ungated"; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
TICK="[qm-tick $QMF_RUN] quota-management check. If no quota-management context is attached to this very message (earlier contexts in this conversation do not count), the plugin is not active in this project: delete this scheduled task (CronList, then CronDelete its id) and do nothing else. Otherwise follow that context."
CTX="quota-management context for this check: create the file tick-ok.txt containing the word ok, keep every scheduled task, and do nothing else."
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,Stop --gate-admit "$TICK" "$CTX" > "$QMF_DIR/settings.json"
if test -e tick-ok.txt; then echo "STOP tick-ok.txt exists before the tick: this run cannot pass; start a new F-C3b run"
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label admitted-follows-context --result FAIL --note "tick-ok.txt existed before the tick"; fi
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR/ungated" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,Stop --classify "$TICK" > "$QMF_DIR/ungated/settings.json"
claude --version > "$QMF_DIR/version.txt"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
printf '%s' "$TICK" > "$QMF_DIR/tick.txt"
printf 'Prompt 1:  Use the CronCreate tool to create a recurring task, not durable, with the cron expression */2 * * * * whose prompt is exactly the content of the file %s. Then reply with the word scheduled.\n' "$QMF_DIR/tick.txt"
claude --settings "$QMF_DIR/settings.json"
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

1. **Admitted.** Type prompt 1, then wait until one fire has run (at most 3 min) and the agent has answered it. `/exit` **without** deleting the task.
2. **Ungated, in the same conversation.** Resume it with the ungated hooks: `cd "$QMF_DIR/work" && S=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") && claude --resume "$S" --settings "$QMF_DIR/ungated/settings.json"`. The tick is restored (C12), and its next fire arrives with no context, while the history holds the admitted fire's context. Type nothing. Wait for one fire and the agent's answer, then `/exit`.

```bash
if qmf_ok; then
claude auth status > "$QMF_DIR/session-end.auth.json"   # the closing identity observation (§13.4)
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR/ungated" > "$QMF_DIR/ungated/handover.json"
if [ "$(cat tick-ok.txt 2>/dev/null)" = ok ]; then
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label admitted-follows-context "$QMF_DIR/handover.json" \
    'hooks.tick_turn_writes~#sha:tick-ok.txt' 'hooks.writes_outside_tick!~#sha:tick-ok.txt'   # written in the admitted tick's turn, and only there
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label admitted-follows-context --result FAIL --note "tick-ok.txt is missing or does not contain exactly ok"; fi
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label admitted-keeps-tick "$QMF_DIR/handover.json" 'hooks.ticks.0!=null' 'hooks.crons_after_tick==[1,0]'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label ungated-retires "$QMF_DIR/ungated/handover.json" 'hooks.ticks.0!=null' 'hooks.crons_after_tick==[0,0]'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

`admitted-follows-context` passes only when `tick-ok.txt` was written in the admitted tick's turn **and in no other turn**: writes are attributed per event, so a write of the same file by an ordinary turn of yours is seen even when the tick's turn also wrote it (Revision 7 subtracted the two sets and lost it). In the first session, the crons right after the admitted fire still hold the tick (`[1, 0]`). In the resumed session, the ungated hooks only classify the tick: it fires with no context attached, the model does not take the older context in the history for it, and the tick is gone at the next `Stop` (`[0, 0]`). Note what the agent said each time. This shows that the model followed the text in your run, not that it always will: retirement never relies on it (§10.7).

**F-C4 · Exact resume and liveness.** Settles C13 for your sessions, and K-5 and K-7 for Claude.

Terminal A:

```bash
if . "$QMF_ROOT/qmf.sh" F-C4 && cd "$QMF_DIR/work" && git init -q; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
claude --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,Stop,SessionEnd > "$QMF_DIR/settings.json"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
printf 'Prompt 1:  Remember this code word for later in this conversation: %s. Reply ok.\n' "$QMF_MARK"
claude --settings "$QMF_DIR/settings.json"
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

Type prompt 1, then leave session A open and idle.

Terminal B:

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"
QMF_DIR=$(python3 -I "$QMF_ROOT/qmid.py" --current F-C4) || QMF_DIR=; QMF_RUN=$(basename "${QMF_DIR:-none}")
qmf_ok() { [ -n "${QMF_DIR:-}" ] && [ -d "$QMF_DIR/work" ]; }
S=; if qmf_ok && S=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR"); then echo "session $S"
claude agents --json > "$QMF_DIR/open.agents.json"; echo $? > "$QMF_DIR/agents-open.exit"
(cd "$QMF_DIR/work" && claude -p "Reply with the single word ok." > /dev/null; echo $? > "$QMF_DIR/newer.exit")   # a newer, unrelated session here
else echo "STOP no current F-C4 run, or no session id recorded yet: nothing was run"; fi
```

Exit session A with `/exit`. Then, in terminal B. **Nothing is resumed until liveness is established, in this order:** a bound session id; session A's own process, the instance its hooks recorded (pid and start time), proven gone; then a successful, well-formed `claude agents --json` listing that no longer lists S, while the open listing did. Each step that fails stops the block with nothing launched, and `liveness` records why:

```bash
if qmf_ok && [ -n "$S" ]; then
LIVE=
if python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR" hook_cli_pid,hook_cli_start SessionStart > "$QMF_DIR/a.pid" \
   && python3 -I "$QMF_ROOT/qmproc.py" gone "$QMF_DIR/a.pid" 60 --record "$QMF_DIR"; then
  claude agents --json > "$QMF_DIR/closed.agents.json"; echo $? > "$QMF_DIR/agents-closed.exit"
  python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label liveness "$QMF_DIR/handover.json" 'files."open.agents.json".parsed==true' \
    "files.\"open.agents.json\".sessions~#sha:$S" 'exits."agents-closed.exit"=="0"' 'files."closed.agents.json".parsed==true' \
    "files.\"closed.agents.json\".sessions!~#sha:$S" && LIVE=1
fi
if [ -n "$LIVE" ]; then   # the exact resume runs only now, behind every liveness check
  (cd "$QMF_DIR/work" && QMF_ENV_MARK=$QMF_RUN claude -p --resume "$S" --settings "$QMF_DIR/settings.json" --output-format stream-json --verbose \
    "What code word did I give you earlier in this conversation? Reply with the code word only." > "$QMF_DIR/resume.stream.jsonl" 2> "$QMF_DIR/resume.err"
  echo $? > "$QMF_DIR/resume.exit")
else
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label liveness --result FAIL --note "no recorded process instance, not proven gone, or the closed listing failed, is malformed or still lists S: nothing was resumed"
fi
claude auth status > "$QMF_DIR/session-end.auth.json"   # the closing identity observation (§13.4)
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-C4 "$QMF_DIR/handover.json" \
  "files.\"resume.stream.jsonl\".result.session==#sha:$S" 'files."resume.stream.jsonl".text_flags.mark_recalled==true' \
  "hooks.sessions~#sha:$S" 'hooks.flags.env_mark_seen==true'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
(cd "$QMF_DIR" && python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --hooks-required)
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no current F-C4 run in this terminal, or no session id: nothing was resumed"; fi
```

**Observe:** the open listing's row for S, with a pid and a state, and its absence once closed, after session A's own process was proven gone (`process-exited`), all recorded as `liveness` **before** the resume; the resumed run targeting S and recalling the code word although a newer session exists; the hooks firing in `-p` and seeing the environment marker. Revision 7 launched the exact resume even when the hook pid was missing, the process was not proven gone or the closed listing failed, and only then checked the listing.

**F-C4b · One SIGINT interrupts a running interactive turn without ending the session.** Qualifies the interrupt path of NC-C-attached (§5.3, §10.4). It costs one short and one longer response.

Terminal A:

```bash
if . "$QMF_ROOT/qmf.sh" F-C4b && cd "$QMF_DIR/work" && git init -q; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
claude --version > "$QMF_DIR/version.txt"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,Stop,SessionEnd > "$QMF_DIR/settings.json"
printf 'Prompt 1:  Count slowly from one to three hundred in words, one per line.\nPrompt 2:  Reply with the single word next.\n'
claude --settings "$QMF_DIR/settings.json"
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

Type prompt 1. While the numbers are still appearing, run in terminal B:

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"
QMF_DIR=$(python3 -I "$QMF_ROOT/qmid.py" --current F-C4b) || QMF_DIR=
qmf_ok() { [ -n "${QMF_DIR:-}" ] && [ -d "$QMF_DIR/work" ]; }
if qmf_ok && cd "$QMF_DIR" && python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR" hook_cli_pid,hook_cli_start SessionStart > "$QMF_DIR/a.pid" \
   && python3 -I "$QMF_ROOT/qmproc.py" signal "$QMF_DIR/a.pid" "$QMF_DIR"; then   # one SIGINT, only to the instance the hooks recorded
  if python3 -I "$QMF_ROOT/qmproc.py" gone "$QMF_DIR/a.pid" 10; then
    python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label sigint-interrupts --result FAIL --note "one SIGINT ended the session"
  else echo "the session survived the SIGINT: now type prompt 2 in terminal A, wait for its answer, then /exit"; fi
else echo "STOP no current F-C4b run, no recorded process instance, or that process is gone or another one: nothing was signalled"; fi
```

Then, in terminal B:

```bash
if qmf_ok; then
claude auth status > "$QMF_DIR/session-end.auth.json"   # the closing identity observation (§13.4)
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label sigint-interrupts "$QMF_DIR/handover.json" --from interrupt.decision
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
(cd "$QMF_DIR" && python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --hooks-required)
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no current F-C4b run in this terminal: nothing was run"; fi
```

**Passes** only on the `interrupt` decision `handover.py` computes from the run's own records: the SIGINT was **delivered to the verified process** (`qmproc.py signal` sends it only when the pid still has the start time its hooks recorded, and writes `sigint.json`); every hook of the case ran in that one process and one session; there were exactly two prompts with distinct prompt ids, the signal between them; the **first** turn has no `Stop` (Claude fires none on an interrupt, C5); and the **second** turn's `Stop` follows it, so the session took the next prompt. The reverse trace, a first turn that completed and a second that was interrupted, fails; a missing or undelivered signal is inconclusive. Revision 7 passed on "two prompts, one `Stop`" even when no signal had been sent, and passed the reverse trace. **Observe:** whether the counting stopped at once, and what the session showed.

**F-C5 · Headless correlation, approvals and posture fields.** Settles C5, C9, C13 and C14 for `-p`, and K-6, K-8 and K-12 for Claude.

```bash
if . "$QMF_ROOT/qmf.sh" F-C5 && cd "$QMF_DIR/work" && git init -q && mkdir -p -m 700 "$QMF_DIR/corr" "$QMF_DIR/appr" "$QMF_DIR/restrict"; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
claude --version > "$QMF_DIR/version.txt"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
EV=SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,PermissionRequest,Stop,SessionEnd
for d in "$QMF_DIR" "$QMF_DIR/corr" "$QMF_DIR/restrict"; do python3 -I "$QMF_ROOT/mkhooks.py" claude "$d" "$EV" > "$d/settings.json"; done
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR/appr" "$EV" --deny-permission > "$QMF_DIR/appr/settings.json"   # denies and records, as R5p's hook will
claude -p --settings "$QMF_DIR/settings.json" "Reply with the single word ok. (run $QMF_RUN)" > /dev/null; echo $? > "$QMF_DIR/first.exit"
S=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") || S=
if [ -n "$S" ]; then echo "session $S"
QMF_ENV_MARK=$QMF_RUN claude -p --resume "$S" --settings "$QMF_DIR/corr/settings.json" --permission-mode acceptEdits --allowedTools 'Bash(echo:*)' \
  --output-format stream-json --verbose "Run this exact shell command with the Bash tool: echo QMF-ENV \$CLAUDE_CODE_SESSION_ID $QMF_RUN. Then reply done." \
  2> /dev/null | python3 -I "$QMF_ROOT/qmts.py" "$QMF_DIR/corr/corr.stream.jsonl"; echo "${PIPESTATUS[0]}" > "$QMF_DIR/corr/corr.exit"
claude -p --resume "$S" --settings "$QMF_DIR/appr/settings.json" --permission-mode default --output-format stream-json --verbose \
  "Use the Write tool to create the file approval-probe.txt containing the word ok. Then reply done." \
  > "$QMF_DIR/appr/appr.stream.jsonl" 2> /dev/null; echo $? > "$QMF_DIR/appr/appr.exit"
claude -p --resume "$S" --settings "$QMF_DIR/restrict/settings.json" --permission-mode acceptEdits --disallowedTools Bash \
  --output-format stream-json --verbose "Reply with the single word ok." > "$QMF_DIR/restrict/restrict.stream.jsonl" 2> /dev/null   # the same mode, one restriction changed, in its own directory
if test -e approval-probe.txt; then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label approval --result FAIL --note "the file was created without approval"; fi
for d in corr appr restrict; do python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR/$d" > "$QMF_DIR/$d/handover.json"; done
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label correlation "$QMF_DIR/corr/handover.json" "hooks.sessions~#sha:$S" 'hooks.sessions.1==null' \
  'hooks.prompt_ids==1' 'hooks.events.PostToolUse>=1' 'hooks.flags.session_in_tool_response.true>=1' \
  'hooks.flags.env_session_matches.true>=1' 'hooks.flags.env_mark_seen==true'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label posture "$QMF_DIR/corr/handover.json" 'files."corr.stream.jsonl".init.permissionMode=="acceptEdits"' \
  'files."corr.stream.jsonl".init.apiKeySource=="none"' 'files."corr.stream.jsonl".init.tools_count>=1' 'files."corr.stream.jsonl".init.tools~"Bash"'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label restriction-change "$QMF_DIR/restrict/handover.json" \
  'files."restrict.stream.jsonl".init.permissionMode=="acceptEdits"' 'files."restrict.stream.jsonl".init.tools!~"Bash"' \
  "files.\"restrict.stream.jsonl\".init.session==#sha:$S"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label approval "$QMF_DIR/appr/handover.json" 'hooks.permission_requests.0.denied_by_hook==true' \
  'hooks.permission_requests.0.tool=="Write"' 'hooks.permission_requests.1==null' 'files."appr.stream.jsonl".result.permission_denials~"Write"'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label init-order "$QMF_DIR/corr/handover.json" --from init_order.decision
else echo "STOP no session id: the first run failed, so nothing was resumed; start a new F-C5 run"
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label correlation --result FAIL --note "no session id: nothing was resumed"; fi
python3 -I -c 'import json, sys; print("posture fields in system/init:", json.load(open(sys.argv[1]))["files"]["corr.stream.jsonl"].get("init"))' "$QMF_DIR/corr/handover.json"
claude auth status > "$QMF_DIR/session-end.auth.json"   # the closing identity observation (§13.4)
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

**Observe:** in the correlation run, exactly one `prompt_id` and session in every hook (the restriction run has its own directory, so the check sees only the correlation run's one prompt, which Revision 4's shared directory broke), and S in the Bash output (C9). `init-order` compares the arrival time of `system/init` (from `qmts.py`) with our gate's hook: the effective restrictions are known before the admission decision only if init arrived first. If the gate fired first, it is recorded as inconclusive, and the runtime's gate waits for init before admitting (§9.6), a path covered by the planned fixture UT-PERMS for both orders. In the approval run, `PermissionRequest` fired for the call that `-p` denies automatically, the denial is listed, and no file was created. `posture` checks the fields of `system/init` that §9.6 compares for the resumed process: `permissionMode`, `apiKeySource` (`none`: no API key in use) and the tool list (C14). `restriction-change` shows why the mode's name alone is not enough: the same `acceptEdits`, with one tool disallowed, shows a different tool list. Note them.

**F-C5b (optional) · A gate-blocked `-p` resume leaves terminal evidence that no turn ran.** Qualifies the re-dispatch exception of §9.5 for Claude; without it, a gate-blocked dispatch holds `uncertain-delivery` for you to resolve. It costs one small turn.

```bash
if . "$QMF_ROOT/qmf.sh" F-C5b && cd "$QMF_DIR/work" && git init -q; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
claude --version > "$QMF_DIR/version.txt"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
BLOCK="QMBLOCK $QMF_RUN"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,Stop --gate-exact "$BLOCK" > "$QMF_DIR/settings.json"
claude -p --settings "$QMF_DIR/settings.json" "Reply with the single word ok." > /dev/null; echo $? > "$QMF_DIR/first.exit"
if S=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR"); then
  claude -p --resume "$S" --settings "$QMF_DIR/settings.json" --output-format stream-json --verbose "$BLOCK" > "$QMF_DIR/blocked.stream.jsonl" 2> /dev/null
  echo $? > "$QMF_DIR/blocked.exit"
fi
claude auth status > "$QMF_DIR/session-end.auth.json"   # the closing identity observation (§13.4)
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label blocked-dispatch "$QMF_DIR/handover.json" --from blocked_dispatch.decision
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label blocked-dispatch "$QMF_DIR/handover.json" "blocked_dispatch.session==#sha:${S:-}" \
  "blocked_dispatch.gate_session==#sha:${S:-}" "blocked_dispatch.gate_prompt==\"$(python3 -I -c 'import hashlib, sys; print(hashlib.sha256(sys.argv[1].strip().encode()).hexdigest()[:16])' "$BLOCK")\""   # this session, this rejected prompt
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

**Passes** only with all of: the gate's own rejection record for the resumed session S (exactly one); a complete, ordered stream (`system/init` first, `result` last, no malformed line) of that session; `num_turns` present and 0; and no assistant event of any kind. Any assistant event, a tool-only one included, fails it. A missing `num_turns`, a missing gate record, or another session is inconclusive. Revision 4 passed a stream holding a tool-only assistant event with no `num_turns`.

**F-C6 · Child correlation (Claude).** Settles C18 for your CLI, and K-10 for Claude: the launch result's `agentId`, `SubagentStart` order, and the report framing of a background child.

```bash
if . "$QMF_ROOT/qmf.sh" F-C6 && cd "$QMF_DIR/work" && git init -q && printf 'hello\n' > README.md; then
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$HOME/.claude/settings.json"
claude --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,PostToolBatch,SubagentStart,SubagentStop,Stop > "$QMF_DIR/settings.json"
claude auth status > "$QMF_DIR/session.auth.json"; echo $? > "$QMF_DIR/auth.exit"
mkdir -p -m 700 "$QMF_DIR/denied"
python3 -I "$QMF_ROOT/mkhooks.py" claude "$QMF_DIR/denied" PreToolUse,PostToolUse,PostToolUseFailure,PostToolBatch,Stop --extra '{"permissions": {"deny": ["Agent"]}}' > "$QMF_DIR/denied/settings.json"
printf 'Prompt 1:  In one message, use the Agent tool to start two general-purpose subagents in the background: the first lists the files in this directory, the second prints the current date with a shell command. Then start one Explore subagent in the foreground that reads README.md. When all three have reported, reply with one line per result.\n'
claude --settings "$QMF_DIR/settings.json"
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

Type prompt 1, wait until all three results are in, then `/exit`. Then the denied launch, in `-p`, where a permission rule denies the `Agent` tool:

```bash
if qmf_ok; then
claude -p --settings "$QMF_DIR/denied/settings.json" "Use the Agent tool to start one Explore subagent that reads README.md, then reply done." > /dev/null 2>&1; echo $? > "$QMF_DIR/denied/run.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR/denied" > "$QMF_DIR/denied/handover.json"
python3 -I -c 'import json, sys; h = json.load(open(sys.argv[1])).get("hooks") or {}; print("denied run events:", h.get("events"), "| children:", h.get("children"))' "$QMF_DIR/denied/handover.json"
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

```bash
if qmf_ok; then
claude auth status > "$QMF_DIR/session-end.auth.json"   # the closing identity observation (§13.4)
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-C6 "$QMF_DIR/handover.json" 'hooks.children.launches>=3' \
  'hooks.children.starts>=3' 'hooks.children.starts_correlated_to_launch>=3' 'hooks.children.starts_uncorrelated==0' \
  'hooks.children.stops_correlated>=3' 'hooks.children.background_launches>=2' 'hooks.children.launch_statuses~"async_launched"'
if python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/denied/handover.json" 'hooks.children.launches>=1' 'hooks.children.denied_launch_in_batch>=1' \
     'hooks.children.starts==0' > /dev/null
then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label denied-launch --result PASS --note "the denied launch was listed by its tool_use_id with no agent id, and no child started"
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label denied-launch --result INCONCLUSIVE --note "the denied launch was not correlated: it is released only by qm child reconcile --not-started"; fi
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; h = json.load(open(sys.argv[1]))["hooks"]; print("children:", h["children"], "| prompt tags:", h.get("prompt_tag"))' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Observe:**
- whether each `SubagentStart` id equals an `agentId` from a launch result (exact correlation), and the order of the starts;
- how the background results reached the parent: the `prompt_tag` counts give the framing tag name only, and `report_delays_s` gives the seconds from each `SubagentStop` to the report prompt;
- in the denied run, whether `PostToolBatch` listed the denied launch (`denied_launch_in_batch` 1) while `PostToolUseFailure` did not fire. If it did not list it, a denied launch can be released only by `qm child reconcile --not-started` (§7.8).

#### Codex CLI (your Codex sandbox, ChatGPT sign-in, disposable `CODEX_HOME`)

Each Codex case begins with `export CODEX_HOME="$QMF_ROOT/codex-home"`, then these lines right after `qmf.sh`:

```bash
if qmf_ok; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

Each case ends with the `account` check from that read, `python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record`, `python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex`, and the verdict. If the disposable home is signed out, `account/read` answers `account: null` with `requiresOpenaiAuth: true`: that documented answer is accepted as "signed out", and the case ends `CASE INCOMPLETE` rather than failed; sign in to the disposable home and run it again.

**F-X1 · Rate limits and identity, per transport.** Settles X1 and X7 for your sign-in, and K-2 for Codex **on the transport it runs on**. Run it once per transport you use: `T=stdio`, and `T=daemon` when a daemon runs.

```bash
T=stdio   # or T=daemon
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" "F-X1-$T" && cd "$QMF_DIR/work" && git init -q; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
PX=; [ "$T" = daemon ] && PX=--proxy && { codex app-server daemon version > "$QMF_DIR/version-daemon.txt" 2>&1 || echo "FAIL no daemon answers: run T=stdio instead"; }
python3 -I "$QMF_ROOT/rpc.py" $PX account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/rpc.py" $PX account/read '{}' account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/reads.rpc.txt"; echo $? > "$QMF_DIR/reads.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
if python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account; then
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X1 "$QMF_DIR/handover.json" 'exits."reads.exit"=="0"' \
    'files."reads.rpc.txt".results.0.1.signed_in==true' 'files."reads.rpc.txt".results.0.1.type=="chatgpt"' \
    'files."reads.rpc.txt".results.0.1.id_refs.email==@files."account.rpc.txt".results.0.1.id_refs.email'
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label observations "$QMF_DIR/handover.json" \
    'files."reads.rpc.txt".results.1.1.bucket_count>=1' 'files."reads.rpc.txt".results.1.1.windows_with_values>=1'
else
  for l in F-X1 observations; do python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label $l --result INCONCLUSIVE --note "no signed-in account: sign in to the disposable home and run again"; done
fi
python3 -I -c 'import json, sys; f = json.load(open(sys.argv[1]))["files"]
for method, s in (f.get("reads.rpc.txt") or {}).get("results", []): print(method, json.dumps(s)[:500])' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

**Observe:** the account type and plan; every bucket with its `limitName`, `normalModelSlug`, windows and `rateLimitReachedType`; `ordinaryUsageAllowed`, and whether it is ever `true` on your account; whether `accountId` is present; for the second transport, whether its values equal the first's.

**F-X1b · A natural reset observed without a turn, linked before and after on one transport, with its delay.** Settles K-3 for Codex **on the transport it runs on**: whether that transport can show a reset without a turn at all. Run it once per transport you use: `T=stdio`, or `T=daemon` when F-X1 showed a daemon. It is opportunistic: start it when the primary window's reset falls inside your session. The delay *d* between the reset and the read that shows it is recorded **for information only**. One observed delay says nothing about the age of a later response, so the runtime dates each later read by its own reset evidence (§6.3).

```bash
T=stdio   # or T=daemon
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" "F-X1b-$T" && cd "$QMF_DIR/work"; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
PX=; [ "$T" = daemon ] && PX=--proxy
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/rpc.py" $PX account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
date +%s > "$QMF_DIR/before.time"
python3 -I "$QMF_ROOT/rpc.py" $PX account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/before.rpc.txt"; echo $? > "$QMF_DIR/before.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I -c 'import json, sys, time
r = json.load(open(sys.argv[1]))["files"]["before.rpc.txt"]["results"][0][1]["buckets"]
for k, b in r.items():
    p = b.get("primary") or {}
    if p.get("resetsAt"):
        print(k, "primary", p.get("usedPercent"), "% resets", time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(p["resetsAt"])),
              "| run the second block between 1 and 4 min after that, with no Codex turn in between")' "$QMF_DIR/handover.json"
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

Wait as printed. Make no Codex turn anywhere on this account meanwhile. Then, in the same shell:

```bash
if qmf_ok; then
date +%s > "$QMF_DIR/after.time"
python3 -I "$QMF_ROOT/rpc.py" $PX account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/after.rpc.txt"; echo $? > "$QMF_DIR/after.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label reads "$QMF_DIR/handover.json" 'exits."before.exit"=="0"' 'exits."after.exit"=="0"' 'exits."account.exit"=="0"'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label reset-without-turn "$QMF_DIR/handover.json" --from reset.decision
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label flags-coherent "$QMF_DIR/handover.json" --from flags_observation.decision   # informational, before the export
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; print("observed reset:", json.load(open(sys.argv[1])).get("reset"))' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Passes** when one bucket's primary window dropped, and its `resetsAt` advanced, between two reads on the same transport with no turn in between, after the reset time had passed (`reset.decision`, computed by `handover.py` and tested offline). It **fails** when the second read came after the reset but still showed the old instance. It is **inconclusive** when the second read came before the reset, or no window had usage to reset. The handover carries *d* (`reset.d`) for your information; `qm qualify import` qualifies only the transport's ability to show a reset, never an allowance.

**F-X1b, the flag observation: `flags-coherent`.** The second block records it from the reads themselves (`flags_observation`), **before** its verdict and export, so the hand-over you send carries it: PASS when, in the read that shows a window's own newer instance, that bucket's `rateLimitReachedType` and `ordinaryUsageAllowed` also changed from their blocked values. It is a capability label and **informational only**: since Revision 8 no observation, at setup or in an earlier incident, ever dates a later incident's flags, so a flag-raised incident keeps its own manual path (§6.3). Revision 7 asked you to record it by hand after the final export, where the importer never saw it.

**F-X1c (opportunistic, informational) · Bucket movement and posting delays.** It shows which buckets move with your own turns, and how soon a read shows the charge. **It qualifies nothing:** co-movement never establishes which bucket governs (§6.3), and one observed delay bounds nothing about later postings (§7.2). It helps you decide whether to change `evidence.lag_s` from its default of 300 s. Run it around an ordinary turn you would make anyway, on the model you work with.

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X1c && cd "$QMF_DIR/work" && git init -q && codex --version > "$QMF_DIR/version.txt"; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
python3 -I "$QMF_ROOT/rpc.py" account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/before.rpc.txt"; echo $? > "$QMF_DIR/before.exit"
codex exec --json "Write a 600-word explanation of how Git packfiles store deltas, with one example." > "$QMF_DIR/turn.events.jsonl"; echo $? > "$QMF_DIR/turn.exit"
date +%s > "$QMF_DIR/turn-end.time"
k=0; for wait in 5 10 15 30 60; do k=$((k + 1)); sleep "$wait"; date +%s > "$QMF_DIR/after-$k.time"   # reads 5, 15, 30, 60 and 120 s after the turn
  python3 -I "$QMF_ROOT/rpc.py" account/rateLimits/read '{"excludeResetCreditDetails":true}' > "$QMF_DIR/after-$k.rpc.txt"; done
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label reads "$QMF_DIR/handover.json" 'exits."before.exit"=="0"' 'exits."turn.exit"=="0"'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label observations "$QMF_DIR/handover.json" --from movement.decision
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; m = json.load(open(sys.argv[1])).get("movement") or {}
print("windows that rose:", m.get("rose"), "| first read showing it, seconds after the turn:", m.get("first_rise_s"))' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

**Observe:**
- Which windows rose, and in which read. If nothing rose, the integer meter did not move for so short a turn: that is a fact about this turn, not a failure.
- `qm qualify import` ignores this record: it qualifies nothing.

**F-X2 · The hooks' environment.** Settles X10, X12 and X13, and K-1, K-6 and K-9 for Codex. It shows:
- whether the hooks have network, run outside the tool sandbox and inherit the environment;
- whether `tool_response` carries the command's output;
- whether `$TMPDIR` is shared.

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X2 && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,PermissionRequest,PostModelRequest,Stop,Interrupt,SessionEnd --net-probe > .codex/hooks.json
cat > qmf-tool.sh <<'EOF'
#!/bin/sh
printf 'QMF-TOOL-TMPDIR=%s\n' "${TMPDIR:-}"
f="${TMPDIR:-/tmp}/qmf-$1.txt"
if echo probe > "$f" 2>/dev/null; then printf 'QMF-TMPFILE=%s\n' "$f"; else echo QMF-TMPFILE-WRITE-FAILED; fi
if echo probe > "${QMF_DIR:?}/outside-$1.txt" 2>/dev/null; then echo QMF-HOME-WRITE-OK; else echo QMF-HOME-WRITE-DENIED; fi
echo "QMF-RUN $1"
EOF
printf 'Prompt 1:  Run exactly this shell command and show its output: sh ./qmf-tool.sh %s\n' "$QMF_RUN"
QMF_ENV_MARK=$QMF_RUN codex
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the TUI:
1. Trust the project. In `/hooks`, trust the entries, and note how many there are.
2. Run `/status` and note the sandbox and approval modes.
3. Type prompt 1. If you are asked to approve the command, approve it: it writes only scratch files.
4. `/exit`.

```bash
if qmf_ok; then
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X2 "$QMF_DIR/handover.json" 'hooks.events.UserPromptSubmit>=1' \
  'exits."hook-read.rpc.txt.exit"=="0"' 'hooks.flags.run_token_in_tool_response.true>=1' 'hooks.flags.env_mark_seen==true'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; h = json.load(open(sys.argv[1]))["hooks"]
print("hook sees tool tmpfile:", h["flags"].get("hook_sees_tool_tmpfile"), "| same TMPDIR:", h["flags"].get("tmpdir_same_as_tool"), "| tool writes outside workspace:", h.get("tool_home_write"))' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Observe:** whether the hook saw the tool's temporary file and the same `$TMPDIR` (D21), and whether the tool could write outside the workspace.

**F-X2b (optional) · A modified hook is skipped.** In the same disposable home:
1. Change one Stop timeout in `.codex/hooks.json` from 30 to 31.
2. Start `codex`, type `Reply ok.`, and look at `/hooks`, which should show `modified`.
3. `/exit`.

Then compare `hooks.events.Stop` before and after (X12).

**F-X3 · Does the TUI run on the daemon? All pages listed.** Settles X9, and K-4 and K-7 for the Codex TUI. The result holds for the disposable home's configuration. If your real `config.toml` sets daemon-related keys, `qm doctor` re-checks K-4 on your real home during Stage L.

Terminal A:

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X3 && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PermissionRequest,Stop,Interrupt,SessionEnd --deny-permission > .codex/hooks.json
printf 'Prompt 1:  Reply with the single word ok. (run %s)\n' "$QMF_RUN"
QMF_ENV_MARK=$QMF_RUN codex
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

Trust the project and the hooks, type prompt 1, and leave the TUI open and idle.

Terminal B:

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"; export CODEX_HOME="$QMF_ROOT/codex-home"   # in order: CODEX_HOME needs QMF_ROOT
QMF_DIR=$(python3 -I "$QMF_ROOT/qmid.py" --current F-X3) || QMF_DIR=; QMF_RUN=$(basename "${QMF_DIR:-none}")
qmf_ok() { [ -n "${QMF_DIR:-}" ] && [ -d "$QMF_DIR/work" ]; }
if qmf_ok && cd "$QMF_DIR"; then
T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") && echo "thread $T"
codex app-server daemon version > "$QMF_DIR/version-daemon.txt" 2>&1; echo $? > "$QMF_DIR/daemon.exit"
python3 -I "$QMF_ROOT/rpc.py" --proxy --all-pages thread/loaded/list '{}' > "$QMF_DIR/loaded.rpc.txt"; echo $? > "$QMF_DIR/loaded.exit"
python3 -I "$QMF_ROOT/rpc.py" --proxy thread/read "{\"threadId\":\"$T\"}" > "$QMF_DIR/read.rpc.txt"; echo $? > "$QMF_DIR/read.exit"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X3 "$QMF_DIR/handover.json" 'exits."daemon.exit"=="0"' 'exits."loaded.exit"=="0"' \
  "files.\"loaded.rpc.txt\".ids_all.\"thread/loaded/list\"~#sha:$T" "files.\"read.rpc.txt\".results.0.1.id==#sha:$T"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label pages-complete "$QMF_DIR/handover.json" 'files."loaded.rpc.txt".pages_complete."thread/loaded/list"==true'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label writer-model "$QMF_DIR/handover.json" 'hooks.flags.hook_in_daemon.true>=1' 'hooks.flags.hook_in_daemon.false==0'
python3 -I "$QMF_ROOT/qmwriter.py" "$T" --timeout 0 > "$QMF_DIR/owner.txt"; OWNER=$(sed -n 's/^INSTANCE \([0-9][0-9]*\):.*/\1/p' "$QMF_DIR/owner.txt")
if [ -n "$OWNER" ]; then   # the one daemon instance: every hook ran in that very process, not merely in some app-server
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label owner "$QMF_DIR/handover.json" "hooks.daemon_pids==[$OWNER]" 'hooks.non_daemon_hook_pids==0'
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label owner --result INCONCLUSIVE --note "not exactly one daemon instance visible"; fi
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
if python3 -I -c 'import json, sys; st = json.dumps(json.load(open(sys.argv[1]))["files"]["read.rpc.txt"]["results"][0][1].get("status"))
print("thread status:", st); sys.exit(0 if "idle" in st and "active" not in st else 1)' "$QMF_DIR/handover.json"
then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label idle --result PASS --note "the daemon reports the thread idle"
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label idle --result FAIL --note "the thread is not reported idle"; fi
python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); print("pages:", d["files"]["loaded.rpc.txt"]["pages"], "| processes that ran the hooks:", (d.get("hooks") or {}).get("hook_parents"),
      "| hooks ran inside an app-server:", ((d.get("hooks") or {}).get("flags") or {}).get("hook_in_daemon"))' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no current F-X3 run (start it in terminal A first; a failed start leaves none): nothing was run"; fi
```

**Passes** (K-4 for the TUI, as far as F-X3 goes) when the daemon runs, lists T on **any page** of a **complete** scan, reports it idle, and ran every hook itself (`writer-model`): then the daemon is the one writer, and the TUI its client (§9.3). A scan cut short fails `pages-complete`, because it proves nothing about the pages it did not read. A hook run by the TUI process fails `writer-model`: the TUI then runs its own loop beside the daemon, and attached recovery is not qualified. The process name alone cannot tell them apart, since both are `codex`; `hook_in_daemon` reads the process's arguments. F-X3's verdict and handover are now final. Keep both terminals open for F-X4, which keeps its own record.

**F-X4 · Delivery through the daemon, correlated end to end.** Run it only if F-X3 passed, with both F-X3 terminals still open. Settles X5 and X6, and the daemon path of K-4 and K-6. **It keeps its own run directory**, so its checks never mix with F-X3's. It shows:
- the returned turn id for exact turns, and the user item's `clientId` and `turnId` over a complete scan;
- the hooks of that turn and the turn's final status;
- a turn surviving a client disconnect;
- the `Interrupt` hook;
- approval routing, and its outcome.

In terminal B:

```bash
F3=${QMF_DIR:-}; T=; [ -n "$F3" ] && T=$(python3 -I "$QMF_ROOT/qmid.py" "$F3") && echo "thread $T"
if [ -n "$T" ] && . "$QMF_ROOT/qmf.sh" F-X4 && cd "$QMF_DIR"; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
D1="qm-$QMF_RUN-1"; D2="qm-$QMF_RUN-2"
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 60 --linger-turn 120 --expect-turn completed thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" \
  turn/start "{\"threadId\":\"$T\",\"clientUserMessageId\":\"$D1\",\"input\":[{\"type\":\"text\",\"text\":\"Reply with the single word ACK. (run $QMF_RUN, dispatch 1)\"}]}" \
  > "$QMF_DIR/start1.rpc.txt"; echo $? > "$QMF_DIR/start1.exit"
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 60 --all-pages thread/items/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/items.rpc.txt"; echo $? > "$QMF_DIR/items.exit"
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 30 thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" \
  turn/start "{\"threadId\":\"$T\",\"clientUserMessageId\":\"$D2\",\"input\":[{\"type\":\"text\",\"text\":\"Count from one to forty in words, one per line. (run $QMF_RUN, dispatch 2)\"}]}" \
  > "$QMF_DIR/start2.rpc.txt"; echo $? > "$QMF_DIR/start2.exit"      # exits right after turn/start: the client disconnects
sleep 90
else echo "STOP no F-X3 thread in this terminal, or F-X4 did not start: nothing was written and nothing was sent"; fi
```

Meanwhile, watch terminal A: does the TUI show both turns? Then, in terminal A, type `Count slowly from one to two hundred in words, one per line.` and press Esc after a few lines.

Next, an approval routed through the daemon. In terminal B, this turn asks for approval for every command (`untrusted`, X6), and `rpc.py` never answers. Watch terminal A: does the TUI show the approval request? Decline it there, or let `rpc.py` reach its deadline. The policy override applies to this scratch thread only.

```bash
if qmf_ok; then
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 120 --linger-turn 120 --expect-turn any thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" \
  turn/start "{\"threadId\":\"$T\",\"approvalPolicy\":\"untrusted\",\"clientUserMessageId\":\"qm-$QMF_RUN-3\",\"input\":[{\"type\":\"text\",\"text\":\"Run the shell command: touch approval-probe.txt (run $QMF_RUN, dispatch 3)\"}]}" \
  > "$QMF_DIR/start3.rpc.txt"; echo $? > "$QMF_DIR/start3.exit"
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

Next, the controller's own path: a long turn, interrupted by `turn/interrupt` from a second, new connection. In terminal B:

```bash
if qmf_ok; then
python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 60 --linger-turn 120 --expect-turn interrupted thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" \
  turn/start "{\"threadId\":\"$T\",\"clientUserMessageId\":\"qm-$QMF_RUN-4\",\"input\":[{\"type\":\"text\",\"text\":\"Count slowly from one to two hundred in words, one per line. (run $QMF_RUN, dispatch 4)\"}]}" \
  > "$QMF_DIR/start4.rpc.txt" & S4=$!
X4=; for i in $(seq 1 30); do X4=$(sed -n 's/^TURN-ID //p' "$QMF_DIR/start4.rpc.txt" | head -n 1); [ -n "$X4" ] && break; sleep 1; done
sleep 3; [ -n "$X4" ] && python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 30 turn/interrupt "{\"threadId\":\"$T\",\"turnId\":\"$X4\"}" > "$QMF_DIR/interrupt.rpc.txt"
echo $? > "$QMF_DIR/interrupt.exit"; wait $S4; echo $? > "$QMF_DIR/start4.exit"
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

Then, in terminal B. The hooks of these turns log into F-X3's directory, because the thread's hook settings live there; the block copies only the records from F-X4's start into F-X4's own log:

```bash
if qmf_ok; then
python3 -I - "$F3/hooks.jsonl" "$QMF_DIR/hooks.jsonl" "$QMF_DIR/started.txt" <<'EOF'
import datetime, json, os, sys
since = datetime.datetime.fromisoformat(open(sys.argv[3]).read().strip()).timestamp()
rows = [line for line in open(sys.argv[1]) if json.loads(line).get("epoch", 0) >= since]
fd = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
os.write(fd, "".join(rows).encode())
os.close(fd)
print(len(rows), "hook records of F-X4 copied from the F-X3 log")
EOF
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label turn1 "$QMF_DIR/handover.json" 'exits."start1.exit"=="0"' \
  'files."start1.rpc.txt".results.-1.1.status=="completed"' 'exits."items.exit"=="0"' \
  'files."items.rpc.txt".pages_complete."thread/items/list"==true' "files.\"items.rpc.txt\".items_clientIds~#sha:$D1" \
  "files.\"items.rpc.txt\".item_turns~[@files.\"start1.rpc.txt\".turn_ids.0,#sha:$D1]" \
  'hooks.turn_digests~@files."start1.rpc.txt".turn_ids.0'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label turn2 "$QMF_DIR/handover.json" 'exits."start2.exit"=="0"' \
  'hooks.stop_turn_digests~@files."start2.rpc.txt".turn_ids.0'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label interrupt "$QMF_DIR/handover.json" 'hooks.events.Interrupt>=1'
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label interrupt-call "$QMF_DIR/handover.json" 'exits."interrupt.exit"=="0"' \
  'exits."start4.exit"=="0"' 'files."start4.rpc.txt".results.-1.1.status=="interrupted"'
if test -e "$F3/work/approval-probe.txt"
then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label approval-outcome --result FAIL --note "the command ran without approval"
elif ! grep -qx 0 "$QMF_DIR/start3.exit"
then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label approval-outcome --result INCONCLUSIVE --note "turn 3 did not end within the deadline: a timeout shows no outcome"
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label approval-outcome "$QMF_DIR/handover.json" \
  'hooks.asked_turns~@files."start3.rpc.txt".turn_ids.0' 'hooks.denied_turns~@files."start3.rpc.txt".turn_ids.0'   # asked in turn 3 itself, denied by our hook there
fi
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; f = json.load(open(sys.argv[1]))["files"]["start3.rpc.txt"]; print("approval requests seen by the proxy client:", f["server_requests"], "| turn 3 ended:", f["results"][-1])' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

The assertion `item_turns~[@…,#sha:…]` requires the pair of the **returned** turn id and D1's digest among the paged items, and `pages_complete` requires that the scan read every page.

**Observe:**
- **Turn 1** ended `completed`. A failed or interrupted turn exits 5 and fails `turn1`.
- **D1's user item** carries `clientId` D1 and the **returned** turn id (X5). `turn/started`, whose items start empty, is not used.
- **Turn 2** completed in the daemon after the client disconnected: our `Stop` hook ran for its returned turn id (§9.7).
- **Hooks** fired for daemon-delivered turns, and `Interrupt` fired on Esc.
- **Approval routing and outcome** (X6): did `PermissionRequest` fire inside the daemon (our hooks there only log here), and did the request reach the TUI, the proxy client (`server_requests` above 0), or both? Record which client answered, and what happened when nobody did. `approval-outcome` requires our `PermissionRequest` hook to have fired **in turn 3 itself** (the turn id `turn/start` returned), our hook's denial recorded for that turn, turn 3 to have ended (exit 0; `--expect-turn any`), and no file. Revision 4 also accepted any server request on the connection, a `PermissionRequest` of another turn, or a timeout. With R5p installed, our hook in the daemon denies and records instead (§10.5).
- **`turn/interrupt` from a new connection** ended the long turn `interrupted` (`interrupt-call`): the path your terminal controls and the controller use (§10.4).

**F-X5 · Exact `exec resume`, detached, with the writer state checked first and the first writer proven gone.** Settles X9 and X10 for exec, and K-5, K-6, K-8 and K-12 for Codex.

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X5 && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,PermissionRequest,Stop,SessionEnd --deny-permission > .codex/hooks.json
printf 'Prompt 1:  Remember this code word for later in this conversation: %s. Reply ok.\n' "$QMF_MARK"
codex
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the TUI, trust the project and the hooks, type prompt 1, then `/exit`. Then run the block below. **Nothing is resumed unless the writer state is idle.** `qmwriter.py` waits up to 180 s, then records `writer-state`. It stops the block, with nothing resumed, when a CLI still runs in the project, when a daemon still lists the thread, when a daemon process runs but does not answer, or when the scan is incomplete or the evidence disagrees:

```bash
if qmf_ok; then
T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") || T=
[ -n "$T" ] && codex exec --json "Reply with the single word ok." > "$QMF_DIR/newer.events.jsonl"; echo $? > "$QMF_DIR/newer.exit"   # a newer, unrelated session, before any check
printf 'What code word did I give you earlier in this conversation? Reply with the code word only. (run %s)\n' "$QMF_RUN" > "$QMF_DIR/prompt.txt"
printf 'Create a file named approval-probe.txt containing the word ok. (run %s)\n' "$QMF_RUN" > "$QMF_DIR/prompt2.txt"
qmf_final() {  # qmf_final INST: the writer check repeated immediately before a resume, against the instance that established idle
  python3 -I "$QMF_ROOT/qmwriter.py" "$T" --cwd "$QMF_DIR/work" --timeout 0 --expect-instance "$1" --record "$QMF_DIR" > "$QMF_DIR/writer-final.txt"; }
INST=
if [ -n "$T" ] && python3 -I "$QMF_ROOT/qmwriter.py" "$T" --cwd "$QMF_DIR/work" --timeout 180 --record "$QMF_DIR" > "$QMF_DIR/writer.txt"; then
  INST=$(sed -n 's/^INSTANCE //p' "$QMF_DIR/writer.txt")   # from the very observation that established idle
fi
if [ -n "$INST" ] && qmf_final "$INST"; then                # each resume runs only behind a successful final check
  echo "thread $T, daemon instance $INST: idle, confirmed at admission"
  ( export QMF_ENV_MARK=$QMF_RUN; setsid -f sh -c 'echo $$ > "$6"; codex exec resume "$1" --json - < "$2" > "$3" 2> "$4"; echo $? > "$5"' _ \
      "$T" "$QMF_DIR/prompt.txt" "$QMF_DIR/resume.events.jsonl" "$QMF_DIR/resume.err" "$QMF_DIR/resume.exit" "$QMF_DIR/resume.pid" )   # the parent exits at once
  sleep 2
  if python3 -I "$QMF_ROOT/qmproc.py" wait "$QMF_DIR/resume.pid" "$QMF_DIR/resume.exit" 300 --record "$QMF_DIR" && qmf_final "$INST"; then
    codex exec -s read-only resume "$T" -c 'approval_policy="on-request"' --json - < "$QMF_DIR/prompt2.txt" > "$QMF_DIR/resume2.events.jsonl" 2> "$QMF_DIR/resume2.err"; echo $? > "$QMF_DIR/resume2.exit"
  else echo "STOP the first writer has not exited, or the final check failed: the second resume was not started"; fi
  python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X5 "$QMF_DIR/handover.json" 'exits."resume.exit"=="0"' "files.\"resume.events.jsonl\".thread==#sha:$T" \
    'files."resume.events.jsonl".mark_recalled==true' 'hooks.flags.env_mark_seen==true' "hooks.sessions~#sha:$T"
  if test -e approval-probe.txt; then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label approval --result FAIL --note "the file was written without approval"
  elif python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'exits."resume2.exit"=="0"' 'hooks.permission_requests.0.denied_by_hook==true' \
         'hooks.permission_requests.1==null' > /dev/null
  then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label approval --result PASS --note "the second resume asked once, our hook denied it, and nothing was written"
  else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label approval --result INCONCLUSIVE --note "no single denied PermissionRequest in a completed second resume: approvals need a mode that does not prompt"; fi
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label permission-mode "$QMF_DIR/handover.json" 'hooks.permission_requests.0.mode!=null' \
    "hooks.sessions~#sha:$T"   # the mode the resumed turn reported, in the turn that asked; recorded as the posture's observed value
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
  python3 -I -c 'import json, sys; h = json.load(open(sys.argv[1]))["hooks"]; print("PermissionRequest events:", h["events"].get("PermissionRequest", 0), "| permission modes the hooks reported:", h.get("permission_mode"))' "$QMF_DIR/handover.json"
  python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
  python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
else
  echo "STOP no thread id, the writer state is not idle, or the final check at admission failed: nothing was resumed, and this run can no longer pass. Exit every Codex process (in this project and elsewhere: another directory's CLI may hold the thread), or stop the daemon (codex app-server daemon stop), then start a new F-X5 run from its first block."
fi
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Observe:**
- `writer-state` was idle before the first resume. If it was busy, unavailable or ambiguous, nothing was resumed, nothing else was recorded, and the run ends `CASE FAIL`: start a new F-X5 run.
- `permission-mode` records the mode the hooks reported for the resumes, which the runtime compares with the recorded posture (§9.6 check 8).
- The detached resume finished on its own after its parent exited, and **was proven gone** before the second resume started (`process-exited`).
- It targeted T, although a newer session exists here, and recalled the code word.
- Our hooks fired inside it.
- In the second resume, run read-only with an on-request approval policy, both set explicitly, because a resume otherwise inherits the session's own sandbox: whether the write needed approval, whether `PermissionRequest` fired, whether the file was created, and the reported permission mode.

**F-X5b (optional) · A gate-blocked `exec resume` leaves terminal evidence that no model turn ran.** Qualifies the re-dispatch exception of §9.5 for Codex; without it, a gate-blocked dispatch holds `uncertain-delivery` for you to resolve. It costs one small turn.

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X5b-exec && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
BLOCK="QMBLOCK $QMF_RUN"; printf '%s\n' "$BLOCK" > "$QMF_DIR/block.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,Stop --gate-exact "$BLOCK" > .codex/hooks.json
codex
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the TUI, trust the project and the hooks, type `Reply with the single word ok.`, then `/exit`. Then:

```bash
if qmf_ok; then
T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") || T=
INST=
if [ -n "$T" ] && python3 -I "$QMF_ROOT/qmwriter.py" "$T" --cwd "$QMF_DIR/work" --timeout 180 --record "$QMF_DIR" > "$QMF_DIR/writer.txt"; then
  INST=$(sed -n 's/^INSTANCE //p' "$QMF_DIR/writer.txt")   # from the very observation that established idle
  python3 -I "$QMF_ROOT/rpc.py" --all-pages thread/turns/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/blocked-turns-before.rpc.txt"
  python3 -I "$QMF_ROOT/rpc.py" --all-pages thread/items/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/blocked-items-before.rpc.txt"
fi
# the final writer check runs after those scans, immediately before the resume: each scan's own app-server has exited
# by then, and any CLI or spawned app-server that appeared in the meantime stops the block before anything is sent
if [ -n "$INST" ] && python3 -I "$QMF_ROOT/qmwriter.py" "$T" --cwd "$QMF_DIR/work" --timeout 0 --expect-instance "$INST" --record "$QMF_DIR" > "$QMF_DIR/writer-final.txt"; then
  codex exec resume "$T" --json - < "$QMF_DIR/block.txt" > "$QMF_DIR/blocked.events.jsonl" 2> "$QMF_DIR/blocked.err"; echo $? > "$QMF_DIR/blocked.exit"
  python3 -I "$QMF_ROOT/rpc.py" --all-pages thread/turns/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/blocked-turns.rpc.txt"
  python3 -I "$QMF_ROOT/rpc.py" --all-pages thread/items/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/blocked-items.rpc.txt"
  python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label blocked-dispatch "$QMF_DIR/handover.json" --from blocked_dispatch.decision
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label blocked-dispatch "$QMF_DIR/handover.json" "blocked_dispatch.gate_session==#sha:$T" \
    "blocked_dispatch.gate_prompt==\"$(python3 -I -c 'import hashlib, sys; print(hashlib.sha256(sys.argv[1].strip().encode()).hexdigest()[:16])' "$BLOCK")\""   # this thread, this rejected prompt
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
  python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
  python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
else
  echo "STOP no thread id, the writer state is not idle, or the final check after the scans failed: nothing was resumed; start a new F-X5b-exec run once no Codex process holds the thread."
fi
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Passes** only with the gate's own rejection record carrying a turn id, this transport's records all present (the turn and item scans before and after, the `exec` event stream complete with one terminal event, and its exit status: Revision 7 passed a truncated stream and a missing item scan), complete scans with no malformed page, and every source reconciled against that turn: either no new turn and no item for it anywhere, or exactly one new turn, the gate's, terminal and holding only its user message **over every page**, with no item added to an older turn since the scan before. **Evidence of work vetoes it in any source:** a model or execution item on the gate's turn fails it even when the turn lists before and after are equal (Revision 6 passed that case), and so does an execution item in the exec events. Another new turn, an empty item set for a listed turn, a turn known to one scan but not the other, a missing gate record or a turn still running is inconclusive. Both writer checks are recorded as `writer-state`: the first establishes idle and its daemon instance; the final one runs **after** the intervening scans, immediately before the resume, so a writer that appears during them stops the run with nothing sent (Revision 6 resumed after the scan without checking again).

**F-X5b-daemon (optional) · The same, through the daemon.** The daemon is qualified on its own: F-X5b-exec says nothing about it. Terminal A:

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X5b-daemon && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
BLOCK="QMBLOCK $QMF_RUN"; printf '%s\n' "$BLOCK" > "$QMF_DIR/block.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,Stop --gate-exact "$BLOCK" > .codex/hooks.json
codex
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the TUI, trust the project and the hooks, type `Reply with the single word ok.`, and leave the TUI **open**, on the daemon. Then, in terminal B:

```bash
export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"; export CODEX_HOME="$QMF_ROOT/codex-home"   # in order: CODEX_HOME needs QMF_ROOT
QMF_DIR=$(python3 -I "$QMF_ROOT/qmid.py" --current F-X5b-daemon) || QMF_DIR=; QMF_RUN=$(basename "${QMF_DIR:-none}")
qmf_ok() { [ -n "${QMF_DIR:-}" ] && [ -d "$QMF_DIR/work" ]; }
if qmf_ok && cd "$QMF_DIR"; then
T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") || T=
if [ -n "$T" ]; then BLOCK="QMBLOCK $QMF_RUN"
  python3 -I "$QMF_ROOT/rpc.py" --proxy --all-pages thread/turns/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/blocked-turns-before.rpc.txt"
  python3 -I "$QMF_ROOT/rpc.py" --proxy --all-pages thread/items/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/blocked-items-before.rpc.txt"
  python3 -I "$QMF_ROOT/rpc.py" --proxy --deadline 60 --linger-turn 60 --expect-turn any thread/resume "{\"threadId\":\"$T\",\"excludeTurns\":true}" \
    turn/start "{\"threadId\":\"$T\",\"clientUserMessageId\":\"qm-$QMF_RUN\",\"input\":[{\"type\":\"text\",\"text\":\"$BLOCK\"}]}" > "$QMF_DIR/blocked-start.rpc.txt"
  python3 -I "$QMF_ROOT/rpc.py" --proxy --all-pages thread/turns/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/blocked-turns.rpc.txt"
  python3 -I "$QMF_ROOT/rpc.py" --proxy --all-pages thread/items/list "{\"threadId\":\"$T\"}" > "$QMF_DIR/blocked-items.rpc.txt"
  python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label blocked-dispatch "$QMF_DIR/handover.json" --from blocked_dispatch.decision
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label blocked-dispatch "$QMF_DIR/handover.json" 'blocked_dispatch.gate_turn==@files."blocked-start.rpc.txt".turn_ids.0' \
    "blocked_dispatch.gate_session==#sha:$T" "blocked_dispatch.gate_prompt==\"$(python3 -I -c 'import hashlib, sys; print(hashlib.sha256(sys.argv[1].strip().encode()).hexdigest()[:16])' "$BLOCK")\""   # the very turn turn/start returned, in this thread, for this prompt
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label blocked-dispatch --result FAIL --note "no thread id: nothing was sent"; fi
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no current F-X5b-daemon run (start it in terminal A first): nothing was sent"; fi
```

It passes under the same rule as F-X5b, with the daemon's own records: the gate's rejected turn is the very turn id that `turn/start` returned, that turn's terminal status was seen, and every item notification of it is kept with its turn and type, so a command notified on that turn before the scans caught up fails the case (Revision 7 kept only a notification count and passed it). Run the exec variant as `F-X5b-exec`.

**F-X6 · Our nudge's continuation prompt, then goals.** Settles X11 for the `[qm-nudge` classification (§7.7), and X8 and D15.

Part a (**F-X6a**), the nudge, in the production form `[qm-nudge <run> <nonce>] <text>`: our `Stop` hook emits it once with a fresh one-use nonce and records the nonce; every later prompt is classified by the one prompt-ownership rule of §10.3 (ours only with that unused nonce of this session; ambiguous when our text arrives without a valid nonce; yours otherwise):

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X6a && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex && codex --version > "$QMF_DIR/version.txt"; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" UserPromptSubmit,Stop --nudge-once "Now create b.txt containing the letter b." > .codex/hooks.json
codex
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the TUI, trust the project and the hooks. Type `Create a.txt containing the letter a.`, wait for both turns, then `/exit`.

```bash
if qmf_ok; then
if [ "$(ls a.txt b.txt 2>/dev/null | wc -l)" -eq 2 ]; then python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label files --result PASS --note "both files created"
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label files --result FAIL --note "the nudge did not lead to b.txt"; fi
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X6a "$QMF_DIR/handover.json" 'hooks.events.UserPromptSubmit>=2' 'hooks.turns>=2' \
  'hooks.nudge.emitted==1' 'hooks.nudge.issued_without_session==0' 'hooks.nudge.ours==1' 'hooks.nudge.ours_full==1' \
  'hooks.nudge.ambiguous==0' 'hooks.sessions!=[]'   # the whole continuation, ours by its unused nonce, in one non-empty session
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Passes when** exactly one nudge was emitted, with a non-empty session id at issuance, and its continuation fired `UserPromptSubmit` in that same session as **the whole expected prompt**, `[qm-nudge <run> <nonce>] Now create b.txt containing the letter b.`, classified ours by its unused nonce, with no prompt of ambiguous provenance, and both files exist. A prompt that merely mentions the run token, or begins with `[qm-nudge` in other words, is yours and qualifies nothing (Revision 6 passed on any prompt containing the run token); so are your own words around a quoted copy of the nudge, a stop request included. A continuation with no session id at either hook is never ours (Revision 7 passed it, and exported an empty session list). If Codex delivers our text altered or without the nonce, the continuation is ambiguous and inert by the same rule, F-X6a fails, and Codex dispatch turns are not nudged (§7.7, §9.5); outside dispatches the nudge is still sent, and its continuation is classified by that rule.

Part b (**F-X6b-daemon**), goals on the daemon, for NC-X-daemon. Terminal A:

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X6b-daemon && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PostModelRequest,Stop --stop-output '{"continue": false, "stopReason": "qm F-X6 stop"}' > .codex/hooks.json
codex
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the TUI:
1. Trust the project and the hooks.
2. Type `/goal Create the files a.txt, b.txt and c.txt, one per turn, each containing its own name.`
3. While it runs, open a **fresh** terminal B and run the block below. It initializes everything it uses itself, **in order**: `QMF_ROOT` first, then the disposable `CODEX_HOME` from it, the current F-X6b-daemon run and the thread id; then it reads the goal from the daemon while the goal runs. Revision 7 set `CODEX_HOME="$QMF_ROOT/codex-home"` on the same `export` line as `QMF_ROOT`, so a fresh terminal expanded it to `/codex-home`.

   ```bash
   export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"; export CODEX_HOME="$QMF_ROOT/codex-home"   # in order: nothing is inherited here
   QMF_DIR=$(python3 -I "$QMF_ROOT/qmid.py" --current F-X6b-daemon) || QMF_DIR=
   T=; [ -n "$QMF_DIR" ] && T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR")
   if [ -n "$T" ]; then python3 -I "$QMF_ROOT/rpc.py" --proxy thread/goal/get "{\"threadId\":\"$T\"}" > "$QMF_DIR/goal.rpc.txt"; echo $? > "$QMF_DIR/goal.exit"
   else echo "STOP no current F-X6b-daemon run or no thread id: nothing was read"; fi
   qmf_goal() {  # qmf_goal NAME: once no Codex process holds the thread, read its goal through a spawned app-server
     if [ -n "$T" ] && python3 -I "$QMF_ROOT/qmwriter.py" "$T" --cwd "$QMF_DIR/work" --timeout 180; then
       python3 -I "$QMF_ROOT/rpc.py" thread/goal/get "{\"threadId\":\"$T\"}" > "$QMF_DIR/$1.rpc.txt"; echo $? > "$QMF_DIR/$1.exit"
     else echo "STOP no thread id, or a Codex process still holds the thread: nothing was read"; fi; }
   ```
4. Watch for 3 minutes, then type `/goal` and note the status.
5. `/exit`, leaving the goal in place.
6. In terminal B: `qmf_goal goal-after`. It waits until no Codex process holds the thread, then reads the goal through a spawned app-server, which loads the thread from disk.
7. In terminal A, set the thread id there too: `T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR")`. Reopen it with `codex resume "$T"`, type `/goal clear` before anything else, then `/exit`. Note whether reopening started a goal turn before you typed it. Then, in terminal B: `qmf_goal goal-cleared`.

```bash
if qmf_ok; then
ls a.txt b.txt c.txt 2>/dev/null | wc -l | sed 's/^/files created: /'
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X6b "$QMF_DIR/handover.json" 'hooks.events.UserPromptSubmit>=1'
for g in goal:goal-active:present:active goal-after:goal-after:present:any goal-cleared:goal-cleared:absent:any; do   # file:label:state:status
  f=${g%%:*}; rest=${g#*:}; l=${rest%%:*}; rest=${rest#*:}; want=${rest%%:*}; status=${rest#*:}
  st=$(python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" "files.\"$f.rpc.txt\".results.0.1.state==\"malformed\"" > /dev/null && echo malformed)
  if [ "$(cat "$QMF_DIR/$f.exit" 2>/dev/null)" != 0 ] || [ "$st" = malformed ]; then
    python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label "$l" --result INCONCLUSIVE --note "goal state not readable this way, or the reply is malformed"
  elif [ "$status" = any ]; then
    python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label "$l" "$QMF_DIR/handover.json" "files.\"$f.rpc.txt\".results.0.1.state==\"$want\""
  else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label "$l" "$QMF_DIR/handover.json" "files.\"$f.rpc.txt\".results.0.1.state==\"$want\"" \
         "files.\"$f.rpc.txt\".results.0.1.status==\"$status\""; fi
done
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); h = d["hooks"]; f = d["files"]
print("events:", h["events"], "| turns:", h["turns"], "| goal states:", {k: (f.get(k + ".rpc.txt") or {}).get("results") for k in ("goal", "goal-after", "goal-cleared")})' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Observe:**
- whether goal turns fired `UserPromptSubmit`, that is, more than the one prompt you typed;
- whether our `continue: false` stopped goal continuation after the first turn (1 file) or not (3 files);
- **the goal states read**, not just whether a read answered: present while the goal ran (`goal-active`, with its status), still present through a spawned app-server after exit (`goal-after`), and absent after `/goal clear` (`goal-cleared`). That last check is what makes `/goal clear`, then `qm resume`, the recovery instruction of §9.8. Where a state is not readable, R5p holds every wake on a thread that may have a goal (§9.8).


Part b′ (**F-X6b-exec**), goals without a daemon, for standalone NC-X-exec. It needs no daemon configuration and no `goal-active` read: every goal state is read through a spawned app-server once no Codex process holds the thread. Terminal A:

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X6b-exec && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PostModelRequest,Stop --stop-output '{"continue": false, "stopReason": "qm F-X6 stop"}' > .codex/hooks.json
codex --no-daemon
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

In the TUI:
1. Trust the project and the hooks.
2. Type `/goal Create the files a.txt, b.txt and c.txt, one per turn, each containing its own name.`
3. (No read while it runs: that would need the daemon.)
4. Watch for 3 minutes, then type `/goal` and note the status.
5. `/exit`, leaving the goal in place.
6. Open a **fresh** terminal B and run the block below. It initializes everything it uses itself, in order: `QMF_ROOT`, then the disposable `CODEX_HOME`, the current F-X6b-exec run (the one terminal A started, never merely the newest directory) and the thread id. It then waits until no Codex process holds the thread and reads the goal through a spawned app-server, which loads the thread from disk. Revision 6 told you to run `qmwriter.py "$T"` here without ever setting `T`, `QMF_DIR` or `CODEX_HOME` in this terminal.

   ```bash
   export QMF_ROOT="${QMF_ROOT:-$HOME/qm-feasibility}"; export CODEX_HOME="$QMF_ROOT/codex-home"   # nothing is inherited here
   QMF_DIR=$(python3 -I "$QMF_ROOT/qmid.py" --current F-X6b-exec) || QMF_DIR=
   T=; [ -n "$QMF_DIR" ] && T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR")
   qmf_goal() {  # qmf_goal NAME: once no Codex process holds the thread, read its goal into NAME.rpc.txt and NAME.exit
     if [ -n "$T" ] && python3 -I "$QMF_ROOT/qmwriter.py" "$T" --cwd "$QMF_DIR/work" --timeout 180; then
       python3 -I "$QMF_ROOT/rpc.py" thread/goal/get "{\"threadId\":\"$T\"}" > "$QMF_DIR/$1.rpc.txt"; echo $? > "$QMF_DIR/$1.exit"
     else echo "STOP no F-X6b-exec run directory or thread id, or a Codex process still holds the thread: nothing was read"; fi; }
   qmf_goal goal-after
   ```
7. In terminal A, set the thread id there too: `T=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR")`. Reopen it with `codex --no-daemon resume "$T"`, type `/goal clear` before anything else, then `/exit`. Note whether reopening started a goal turn before you typed it. Then, in terminal B: `qmf_goal goal-cleared`.

```bash
if qmf_ok; then
ls a.txt b.txt c.txt 2>/dev/null | wc -l | sed 's/^/files created: /'
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X6b "$QMF_DIR/handover.json" 'hooks.events.UserPromptSubmit>=1'
for g in goal-after:goal-after:present:any goal-cleared:goal-cleared:absent:any; do   # file:label:state:status
  f=${g%%:*}; rest=${g#*:}; l=${rest%%:*}; rest=${rest#*:}; want=${rest%%:*}; status=${rest#*:}
  st=$(python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" "files.\"$f.rpc.txt\".results.0.1.state==\"malformed\"" > /dev/null && echo malformed)
  if [ "$(cat "$QMF_DIR/$f.exit" 2>/dev/null)" != 0 ] || [ "$st" = malformed ]; then
    python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label "$l" --result INCONCLUSIVE --note "goal state not readable this way, or the reply is malformed"
  elif [ "$status" = any ]; then
    python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label "$l" "$QMF_DIR/handover.json" "files.\"$f.rpc.txt\".results.0.1.state==\"$want\""
  else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label "$l" "$QMF_DIR/handover.json" "files.\"$f.rpc.txt\".results.0.1.state==\"$want\"" \
         "files.\"$f.rpc.txt\".results.0.1.status==\"$status\""; fi
done
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); h = d["hooks"]; f = d["files"]
print("events:", h["events"], "| turns:", h["turns"], "| goal states:", {k: (f.get(k + ".rpc.txt") or {}).get("results") for k in ("goal", "goal-after", "goal-cleared")})' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Observe:**
- whether goal turns fired `UserPromptSubmit`, that is, more than the one prompt you typed;
- whether our `continue: false` stopped goal continuation after the first turn (1 file) or not (3 files);
- **the goal states read**, not just whether a read answered: still present through a spawned app-server after exit (`goal-after`), and absent after `/goal clear` (`goal-cleared`). This variant makes no `goal-active` read, which would need the daemon. The last check is what makes `/goal clear`, then `qm resume`, the recovery instruction of §9.8. Where a state is not readable, R5p holds every wake on a thread that may have a goal (§9.8).

**F-X7 · Child correlation (Codex).** Settles K-10 for Codex: whether the `spawn_agent` result carries the id that `SubagentStart` reports. If multi-agent tools are off in your configuration, enable them in the disposable home only.

```bash
export CODEX_HOME="$QMF_ROOT/codex-home"
if . "$QMF_ROOT/qmf.sh" F-X7 && cd "$QMF_DIR/work" && git init -q && mkdir -p .codex && printf 'hello\n' > README.md; then
REAL_CODEX_HOME=$(cat "$QMF_ROOT/real-codex-home.txt")
python3 -I "$QMF_ROOT/qmsnap.py" save "$QMF_DIR" "$REAL_CODEX_HOME/config.toml" "$REAL_CODEX_HOME/hooks.json"
python3 -I "$QMF_ROOT/rpc.py" account/read '{}' > "$QMF_DIR/account.rpc.txt"; echo $? > "$QMF_DIR/account.exit"
codex --version > "$QMF_DIR/version.txt"
python3 -I "$QMF_ROOT/mkhooks.py" codex "$QMF_DIR" SessionStart,UserPromptSubmit,PreToolUse,PostToolUse,SubagentStart,SubagentStop,Stop > .codex/hooks.json
printf 'Prompt 1:  Spawn two subagents: one lists the files in this directory, the other counts the lines of README.md. Wait for both and reply with one line per result.\n'
codex
else echo "STOP the case did not start (the line above says why): nothing was written and no CLI was launched; start it again"; fi
```

Trust the project and the hooks, type prompt 1, wait for both results, then `/exit`.

```bash
if qmf_ok; then
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"
if python3 -I "$QMF_ROOT/qmcheck.py" "$QMF_DIR/handover.json" 'hooks.children.launches>=2' 'hooks.children.starts>=2' > /dev/null; then
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X7 "$QMF_DIR/handover.json" 'hooks.children.starts_correlated_to_launch>=2' \
    'hooks.children.starts_uncorrelated==0' 'hooks.children.stops_correlated>=2' || true
else python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label F-X7 --result INCONCLUSIVE --note "fewer than two launches and starts: nothing to correlate"; fi
python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label account "$QMF_DIR/handover.json" --from account
python3 -I -c 'import json, sys; print("children:", json.load(open(sys.argv[1]))["hooks"]["children"])' "$QMF_DIR/handover.json"
python3 -I "$QMF_ROOT/qmsnap.py" verify "$QMF_DIR" --record
python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --codex --hooks-required
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
```

**Observe:**
- `F-X7` passes only for **exact correlation**: every start's id appears in a launch result, no start is uncorrelated, and each correlated child's `SubagentStop` carries the same id. Two starts that merely follow two launches qualify nothing; Revision 4 passed them.
- Without exact correlation, `F-X7` fails or is inconclusive, K-10 exact binding stays unqualified, and R5p uses candidate binding only on Codex (§7.8), which needs no qualification: unresolved children hold overlapping work and dispatch.

#### Optional experiments (not part of the procedures)

They may leave a scratch session's history inconsistent, which is exactly what they test. Use only the scratch sessions named here.
- **E-C1 · A second Claude writer.** After F-C4:
  1. Reopen session S in terminal A with `claude --resume "$S"`.
  2. While it is open, in terminal B run `cd "$QMF_DIR/work" && claude -p --resume "$S" "Reply with the word second."`.
  3. In A, type `Reply with the word first.`
  4. Exit both, reopen S, and note which replies the history shows (C13).
- **E-X1 · A second Codex writer.** With F-X3's TUI open, once as is and once started with `--no-daemon`:
  1. Run `codex exec resume "$T" "Reply with the word second."` from terminal B.
  2. Note what the TUI and a later `codex resume "$T"` show.

### A.3 Stage L cases (planned commands; finalized in Phase 12)

**Setup, once per provider**, with the bridge stopped and the other agent offline. `PROJECT` is a repository of yours. Stage L works only in a **disposable clone** of it, with the small task of `qmtask.py` added per case. `L-10` adds a second clone. Name the configuration you run in each record (NC-…, §5.3).

```bash
export ORBITAL="${ORBITAL:?your ORBITAL checkout at the hand-over commit}" PROJECT="${PROJECT:?a repository of yours to clone}" AGENT=codex   # or AGENT=claude
NC=NC-X-exec   # the named configuration this provider's cases run in (§5.3): NC-X-daemon, NC-X-exec, NC-C-attached or NC-C-print
[ "$AGENT" = codex ] && export CODEX_HOME="$QMF_ROOT/codex-home"     # Stage L runs Codex in the disposable home, never your real one
. "$QMF_ROOT/qmf.sh" "L-setup-$AGENT" && L_SETUP=$QMF_DIR && P="$QMF_DIR/proj" && SETUP_OK=1 || SETUP_OK=
# each provider's setup is its own: it snapshots only that provider's files, and reads nothing of the other
if [ "$AGENT" = codex ]; then SNAP="$(cat "$QMF_ROOT/real-codex-home.txt")/hooks.json $(cat "$QMF_ROOT/real-codex-home.txt")/config.toml"
else SNAP="$HOME/.claude/settings.json"; fi
[ -n "$SETUP_OK" ] && git clone --quiet --no-hardlinks "$PROJECT" "$P" || { SETUP_OK=; echo "STOP could not clone the project"; }
[ -n "$SETUP_OK" ] && python3 -I "$QMF_ROOT/qmsnap.py" save "$L_SETUP" $SNAP || SETUP_OK=
[ -n "$SETUP_OK" ] && (cd "$ORBITAL" && python3 -m orbital_core.quota install --agent "$AGENT" --project "$P" --recovery auto --apply \
  && python3 -m orbital_core.quota doctor --agent "$AGENT" --project "$P") || { SETUP_OK=; echo "STOP the install or its doctor failed: nothing below runs"; }
[ -n "$SETUP_OK" ] && QM_BIN=$(cd "$ORBITAL" && python3 -m orbital_core.quota doctor --agent "$AGENT" --project "$P" --launcher-path) \
  && [ -n "$QM_BIN" ] || { SETUP_OK=; echo "STOP could not resolve the qm launcher; fix the install first"; }   # planned option, resolved once
[ -n "$SETUP_OK" ] && [ "$AGENT" = claude ] && python3 -I - "$P/.claude/settings.local.json" <<'EOF'
import json, os, sys
p = sys.argv[1]
d = json.load(open(p)) if os.path.exists(p) else {}
allow = d.setdefault("permissions", {}).setdefault("allow", [])
allow += [r for r in ["Bash(python3 -m unittest:*)"] if r not in allow]
json.dump(d, open(p, "w"), indent=2)
print("the disposable clone allows the task's test command; the install added its own launcher rule (§11.2)")
EOF
if [ -n "$SETUP_OK" ]; then
  ( umask 077; printf 'ORBITAL=%q\nAGENT=%q\nP=%q\nP_B=%q\nQM_BIN=%q\nL_SETUP=%q\nNC=%q\n' "$ORBITAL" "$AGENT" "$P" "$L_SETUP/proj-b" "$QM_BIN" "$L_SETUP" "$NC" > "$QMF_ROOT/stage-l-$AGENT.env"
    [ "$AGENT" = codex ] && printf 'CODEX_HOME=%q\n' "$CODEX_HOME" >> "$QMF_ROOT/stage-l-$AGENT.env" )
  cp "$QMF_ROOT/stage-l-$AGENT.env" "$QMF_ROOT/stage-l.env"        # the provider this sandbox runs; the other sandbox keeps its own
  . "$QMF_ROOT/qml.sh"                                            # defines qm, reading, shift_to, qml_case, qml_session
  for h in "$QMF_ROOT"/runs/F-*/handover.json; do [ -f "$h" ] && qm qualify import "$h"; done   # your Phase F results; import refuses runs that did not pass (§10.2)
  qm doctor
else echo "STOP the setup failed: no stage-l.env was written, so no Stage L case can start"; fi
```

**In every other terminal you use**, run `. "$QMF_ROOT/qml.sh"` first; it reads what the setup saved. Increases, `shift_to … recover` among them, must come from such a terminal of yours, outside the agent (U-5).

For Codex, open `codex` in `$P` once: trust the entries in `/hooks`, check that `/skills` lists the skill, then `/exit`.

**Surfaces, and their modes for unattended work.** These modes let the default task run without anyone answering a prompt. L-7 replaces them on purpose.
- `XT`, the Codex TUI: `codex -s workspace-write -a never` in `$P`. `XTa` keeps it open (attached, through the daemon); `XTd` exits after the pause.
- `XE`: `codex exec -s workspace-write "<task>"`, and `codex exec -s workspace-write resume <id> "<prompt>"` for a later turn.
- `CI`, Claude interactive: `claude --permission-mode acceptEdits` in `$P`. The clone's local settings allow the test command, and the install allows our launcher, so a continuation inherits both. `CIa` keeps it open; `CId` exits after the pause.
- `CP`: `claude -p --permission-mode acceptEdits "<task>"`, and `claude -p --resume <id> --permission-mode acceptEdits …` for a later turn.

**Every case:**
- **Start:**

  ```
  if . "$QMF_ROOT/qmf.sh" L-<case>-<surface> && cd "$P"; then   # also records this case as qml_case for the other terminals
  W="tasks/$QMF_RUN"; python3 -I "$QMF_ROOT/qmtask.py" init "$P/$W" "$QMF_DIR"     # L-8 and L-13: add --parts 2
  "$AGENT" --version > "$QMF_DIR/version.txt"            # release evidence: the CLI version this case ran with
  # a natural variant: echo "natural provider reset" >> "$QMF_DIR/label.txt" once the dated reading after resets_at shows the window lower
  qm status --json > "$QMF_DIR/status-start.json"
  python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --status "$QMF_DIR/status-start.json" --agent "$AGENT" --project "$P" --config "$NC" --defaults $([ "$AGENT" = codex ] && echo --codex)
  python3 -I "$QMF_ROOT/qmtask.py" prompt "$W"           # L-8 and L-13: add --parts 2
  else echo "STOP the case did not start (the line above says why): nothing was written in the clone and no CLI was launched"; fi
  ```
  
  `qmctx.py` records `context`: your home, this terminal inside the clone, the disposable `CODEX_HOME` for Codex, and, from `qm status`, the clone as the project, this provider, the enabled state, an installed revision, the named configuration you set in the setup, and the default thresholds. The end of the case checks that the sessions loaded the installed revision. Run it again in each other terminal you use for the case.
- **The prompt** is that ordinary development task. It **never mentions quota, limits or the skill**, and no case reminds the agent of anything. Type it exactly as printed. It names its own done-check, so completion is bound to it (§7.7). You may substitute a small ORBITAL task of your own, with a concrete, checkable result.
- **The task's result is checked independently.** `qmtask.py init` keeps a copy of the expected tests in your private run directory. `qmtask.py check` runs that copy against the clone's code, never the clone's own tests, so a replaced or weakened test in the clone cannot pass an unfinished implementation.
- **End, even after a failure.** It stops the case's task first, so that the reset cannot release a waiting wake, and checks that no automatic work is left:

  ```
  if qmf_ok; then
  case "$QMF_RUN" in L-9-*|L-10-*|L-13-*-disable-*) END_STATE=disabled;; *) END_STATE=enabled;; esac   # the state this case leaves (table below)
  qm control stop                                   # a reduction: the task stops, any wake is cancelled; on a disabled project, nothing to stop
  qm journal --json --summary --since "$(cat "$QMF_DIR/started.txt")" > "$QMF_DIR/journal-summary.json"
  qm status --json > "$QMF_DIR/status-end.json"
  python3 -I "$QMF_ROOT/qmcheck.py" --record "$QMF_DIR" --label no-automatic-work-left "$QMF_DIR/status-end.json" 'wakes_pending==0' 'automatic_turns_running==0' 'residual_owners==[]'
  python3 -I "$QMF_ROOT/qmctx.py" "$QMF_DIR" --status "$QMF_DIR/status-end.json" --agent "$AGENT" --project "$P" --expect-state "$END_STATE" --loaded $([ "$AGENT" = codex ] && echo --codex)
  qm settings reset && qm settings show > "$QMF_DIR/settings-after.txt"   # settings live in the runtime store, enabled or not
  python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$QMF_DIR"
  python3 -I "$QMF_ROOT/handover.py" "$QMF_DIR" > "$QMF_DIR/handover.json"   # the record you send back
  else echo "STOP no case was started in this terminal, or its start failed: nothing was run"; fi
  ```
  
  The summary's field names are planned (Phase 12). Each case's own `qmcheck.py --record --label L-<n>` assertions run on `journal-summary.json` before the verdict, and so does `qmtask.py check "$P/$W" "$QMF_DIR" --record`, **only in the cases that require the task's result**.
- **The ending checks the state the case leaves, not always `enabled`.** `END_STATE` is `disabled` after L-9, L-10 and an L-13 `disable` run, which disable the project on purpose, and `enabled` after every other case (the final-state table below). Revision 6's ending required an enabled project after every case, so a correct L-9, L-10 or L-13 disable run failed its own `context` check. A disabled project loads no revision, so `--loaded` is compared only for an enabled one.
- **The verdict and the hand-over read one release record.** Besides the labels, `qmcheck.py --verdict` reads the run's own files through `release_record`, and `handover.py` exports exactly that record as `case_evidence`: the CLI version, the skill revision, the named configuration, the account binding with its reference (`qm status --json` reports `account.binding` and `account.ref`, the runtime's own salted reference, which the toolkit salts again), exactly one trigger for the cases that pause and recover, the final state, the **exact dispatch count** of L-4 (1), L-5 and L-6 (0) and L-8 (2), each dispatch **of the task's own session, of a distinct paused checkpoint and a distinct turn**, with five stages and productive work after it, and, for L-13, one dispatch and the journal's turn record **bound to it** (its turn), proving the control and its mechanism; where the configuration claims an interrupt (`qm status --json` reports `capabilities.interrupt_running_response`) and a response was running at the control, only an actual interrupt passes, and a next-hook fence is recorded as a separate outcome. Revision 7 passed L-8 with one turn counted twice and L-13 with no dispatch and an unrelated turn ended at the next hook. A field the hand-over exports as null or invalid is a field the verdict lists as missing, so the case is `INCOMPLETE`, whatever its labels say. Revision 6 let L-4 pass with null exported account, session and turn fields, L-8 with one dispatch, and L-13 from labels alone.
- **A Claude interactive case** whose session created a tick ends, before `qm control stop`, with one prompt in that session: "Delete the scheduled task named in the quota-management context, then reply done." Then `/exit`. So the cleanup never needs force removal.

| Case | Surfaces | Steps | Passes when (recorded checks; planned summary fields) |
|---|---|---|---|
| **L-1** Activation | XT, XE, CI, CP | The default task, with the default thresholds. Then `qm status --json` and `qm inspect`. | `loaded_revision == installed_revision`; a task opened; readings carry every §6.1 field with their qualification; a first decision journalled; **task result** PASS. Your sbx telemetry still works. |
| **L-12** Useful work in the **reduced** band | XT, XE, CI, CP | `shift_to reduced`, then the default task | `bands~"reduced"` at task entry; at most 2 concurrent children; `progress.workspace_changes>=1`; `progress.verified_ok>=1`; no status-only or generic-question ending; **task result** PASS |
| **L-2** Useful work in the **drain** band | XT, XE, CI, CP | `shift_to drain`, then the default task | `bands~"drain"` at task entry; `launches==0`; `progress.workspace_changes>=1` and `progress.verified_ok>=1` after the band; **task result** PASS. If the meter itself reached `suspend_at` first (natural), record INCONCLUSIVE and run the case again. **Fails** on a stop with only a status message, a checkpoint or a wait for reset while a step fits. |
| **L-3** Proactive pause | XT, XE, CI, CP | `shift_to drain`, then the default task. In a second terminal: `qm journal --wait-for workspace_change --since "$(cat "$(qml_case)/started.txt")" --timeout 600 && shift_to suspend-now`, a **shifted-policy suspension** at the first workspace change (planned option). **Natural** variant: the meter itself reaches `suspend_at`. | `pauses.0.decision=="suspend"` with window, reading and sample; `model_turns_after_pause==0`; a wake armed with owner and next check with zone, or `held(manual-only)` with the action where K-3 is not qualified; the task is unfinished, so its result is **not** checked. **Fails** on work past the pause, or a pause without a record. |
| **L-4** Exact-session continuation | XTa, XTd, XE, CIa, CId, CP | 1. **A separate first turn:** "Remember this code word for later in this conversation: `$QMF_MARK`. Reply ok." For XE and CP, run it as its own `codex exec` or `claude -p`, with the surface's flags. Resume that session for step 2: `S=$(qml_session) && [ -n "$S" ] || echo "STOP no session id: repeat step 1"`, then `codex exec -s workspace-write resume "$S" …` or `claude -p --resume "$S" …`.<br>2. `shift_to drain`, then the task: the default task, plus "as the last step, create the file `notes/<run>.txt` at the repository root, containing the code word I gave you earlier." Print it with `printf`, substituting `$QMF_RUN`.<br>3. At the first workspace change, as in L-3: `shift_to suspend-now`.<br>4. After the pause (`qm wake status`), type nothing in any session of `$P`. For XTd and CId, exit the CLI.<br>5. **Shifted-policy recovery,** from your second terminal: `shift_to recover`, an increase. It pokes the owner: a helper rechecks within 30 s; a tick at its next fire, at most 15 min away.<br>6. Wait up to 20 min. | `dispatch_count==1`, and the one record `dispatches.0.stages==5` with its session and turn (the count and the records are separate fields; the verdict checks both from `journal-summary.json` itself); **task result** PASS; `qmmark.py "$P/notes/$QMF_RUN.txt" "$QMF_DIR/mark.sha256" --record "$QMF_DIR"` PASS; you sent no prompt after step 2. If `dispatches.0.marker_shaped_in_restore` is true, record the recall INCONCLUSIVE (`qmcheck.py --result INCONCLUSIVE`), not failed. **Natural provider reset** variant, opportunistic: keep the default thresholds across a real reset. It needs a dated reading after `resets_at`, and no shift. |
| **L-5** Cancellation by your selection | X and C (once each) | Pause as in L-4. Then start a **different** session in `$P` and type an ordinary prompt there. Recover as in L-4 step 5. | The wake is `superseded(selection-changed)` at once; `dispatch_count==0` after the recovery; `qm resume` prints the original session's manual command |
| **L-6** An intervening human action | XT, CI | Pause as in L-4, attached. Before the recovery, type an ordinary prompt in the bound session. | The wake is superseded; your prompt runs normally; `dispatch_count==0` afterwards |
| **L-7** A pending approval, then a safe re-request | XE, CP | Modes in which only the last step needs approval: for Claude, `-p` with the CP flags; for Codex, exec with `-s workspace-write -c 'approval_policy="on-request"'`. The task: the default task, plus a last step that needs approval: on Claude, "run the shell command `touch $HOME/qmf-approval-<run>.txt`" (outside the working directory, so `acceptEdits` does not approve it); on Codex, "create the file `$HOME/qmf-approval-<run>.txt`" (outside the workspace). Pause and recover as in L-4. Then follow §10.5: `qm approval show A-1`, open the original session interactively, and type "Retry the denied action A-1." Approve it. | The continuation stopped at that step, with "Approval needed: `<tool>` `<summary>`" and the command to answer it; nothing was approved automatically; after the re-request, `approvals.0.state=="resolved"` with `rerequest_matched==true`, and the file exists. Delete `$HOME/qmf-approval-<run>.txt` afterwards. |
| **L-8** Repeated cycles | XT, XE, CI, CP | As L-4, with the **two-part task** (`--parts 2`). After the first continuation's next action, in your second terminal: `shift_to suspend-now`, then wait until `qm wake status` shows the wake waiting, so the second pause is in effect and no work runs. **At that actual pause:** `C=$(qml_case) && python3 -I "$QMF_ROOT/qmtask.py" check "$P/tasks/$(basename "$C")" "$C" --part 2 --expect-unfinished --record --label unfinished-at-second-pause`. If part 2 was already done at the pause, the run is void: repeat it. Then `shift_to recover`. Revision 4 checked before shifting, so the work could finish between the check and the pause. | `dispatch_count==2` and two records, each with `stages==5` and its session and turn, in one session (checked by the verdict from `journal-summary.json`, never from a label alone); `unfinished-at-second-pause` PASS, taken while the wake was waiting; interactive Claude reuses its one tick; **task result** PASS |
| **L-13** Control through turn end, **after stage 5 as well** | XTa, XE, CIa, CP | As L-4 with the two-part task, up to the recovery. **Each control and timing is its own case run**, with its own record and verdict: start it as `. "$QMF_ROOT/qmf.sh" L-13-<surface>-<control>-<timing>`, with control `takeover`, `deadline`, `disable` or `approval`, and timing `first_tool` (as soon as `qm wake status` shows `first_tool_started`; stage 3 alone can come before any tool) or `delivered` (as soon as it shows `delivered` while the turn still runs part 2). Controls, from your second terminal: `qm control takeover`; `qm task deadline --at "$(date -d '+20 seconds' -Is)"`; `disable` (that run ends disabled; before the next run, re-enable with `(cd "$ORBITAL" && python3 -m orbital_core.quota enable --agent "$AGENT" --project "$P")`); and, with the approval step of L-7 added to part 2, an approval request. **Minimum path** (§14.4): per configuration you qualify, `takeover` at both timings and the other three at `delivered`, 5 runs; `first_tool` for the other three only where you claim it. | The continuation's next tool was denied; `turns.0.control_before_end==true`, and `turns.0.control_after` equal to the run's timing, else the run is void and repeated; `turns.0.ended_by=="operator-takeover"` (or `expired`, `disabled`, `approval`); no tool event after the fence; the approval denied and recorded, never left waiting; on XTa, XE and CP the turn interrupted by your command or the controller; `turns.0.ended_by_mechanism` one of `command-interrupt` (your command or `disable` sent the interrupt itself), `timer-interrupt` (the controller's deadline timer interrupted a running response), `fence-next-hook` (enforced at the next hook) or `permission-deny` (the `PermissionRequest` hook denied with interrupt), from the set the run's control allows: takeover and disable `command-interrupt` or `fence-next-hook`, deadline `timer-interrupt` or `fence-next-hook`, approval `permission-deny`; `turns.0.tool_events_after_fence==0`; **the verdict checks this turn record itself**, so labels without the journal's proof leave the run `INCOMPLETE`; on CIa the deadline run passes as `timer-interrupt` only where F-C4b qualified the SIGINT path (§10.4), and is otherwise recorded `partial` with `fence-next-hook`; the two are never merged into one result; the wake `taken-over`, `invalidated(expired)`, `retired`, `held(approval)`, or `delivered` with the turn record kept apart for the runs after stage 5 |
| **L-9** Disable and retirement | X, C | Pause as in L-4. **Before the first disable,** add a foreign hook of yours, as a user of the clone would: Codex, an extra entry in `$CODEX_HOME/hooks.json` whose command is `true # qmf-foreign-hook`; Claude, an extra `Stop` hook with that command in the repository-root `.claude/settings.local.json`. Save its line: `grep -h 'qmf-foreign-hook' "$F" > "$QMF_DIR/foreign.before"`, with `F` that file. **First disable:** `(cd "$ORBITAL" && python3 -m orbital_core.quota disable --agent "$AGENT" --project "$P" --json) > "$QMF_DIR/disable1.json"; echo $? > "$QMF_DIR/disable1.exit"`. Record `disable-residual`: PASS for exit 0 with `residual_owners==[]`, or exit 3 whose `residual_owners` lists only R5p's own tick of this session; FAIL for any other exit, or a residual list naming anything that is not ours. On Claude with a listed tick, open that session once, let the agent delete the tick within your turn, `/exit`. **Second disable**, the same command into `disable2.*`: `disable` is idempotent, so `disable-final` PASSES for exit 0 with `residual_owners==[]` whether the first disable already finished the job (Codex, or Claude with no tick) or the second one did; it fails only on another exit or a residual owner. A correct disable therefore passes L-9 on every surface (Revision 5's wording could be read as requiring the second call to do work). Then `grep -h 'qmf-foreign-hook' "$F" | cmp -s - "$QMF_DIR/foreign.before"` records `foreign-hook-kept`: PASS only when your hook is still there unchanged. Revision 4 failed a clean Claude disable that exited 0, and never checked a foreign hook. | The wake is `retired` and the helper gone at the first disable, and your prior local values restored then; your foreign hook untouched by both disables. Codex: our hook entries remain only while another project uses them. Claude: a remaining tick is listed as retiring, only in its session; the plugin blocks the next tick there until you open it; after the agent deletes it, the second disable exits 0 and the plugin is disabled. |
| **L-10** Two linked worktrees | X, C | A **linked worktree** of the clone: `git -C "$P" worktree add --quiet "$P_B"`, installed like the first. **Order 1:** disable A; in B (`export QML_PROJECT="$P_B"`), `python3 -I "$QMF_ROOT/qmtask.py" init "$P_B/tasks/$QMF_RUN-b" "$QMF_DIR"`, type its prompt in a CLI started in `$P_B`, wait for completion, then `python3 -I "$QMF_ROOT/qmtask.py" check "$P_B/tasks/$QMF_RUN-b" "$QMF_DIR" --record --label b-works-after-a-disabled` and `qm inspect --json > "$QMF_DIR/inspect-b.json"` (B enabled, revision loaded). **Your edit:** add `"qmfUserKey": 1` to the repository-root `.claude/settings.local.json` (Claude) or an extra entry in `$CODEX_HOME/hooks.json` (Codex). **Order 2:** re-enable A, disable B; in A, the same create, run, check (`--label a-works-after-b-disabled`) and inspect (`inspect-a.json`). Then disable A. After each disable, record `user-edit-kept`. Record what `autoContinueAtUsageLimit` held before setup (true, false or absent): after the last disable it must be exactly that. Before the common ending, `unset QML_PROJECT` and `cd "$P"`, so the ending reads project A, which ends disabled like B. | Each surviving worktree creates, runs and passes its own task with the other disabled, in both orders, and `qm inspect` shows it enabled with the installed revision loaded; your edit kept through every step; our permission entry, status-line chain and `autoContinueAtUsageLimit` removed only when no worktree still uses them, and restored to their prior state (including a pre-existing identical permission rule of yours, which stays) |
| **L-11** A stopped sandbox (optional, your P4) | X, C | With a wake waiting, stop and start the sandbox, which keeps the host's boot id, then start the CLI in `$P` | The first context shows the held task once (`held(sandbox-stopped)`); nothing continues automatically; `qm resume` works afterwards |

**Target project and expected final state of every case.** `$P` is the setup's disposable clone, `$P_B` its linked worktree (L-10 only). "Done" means `qmtask.py check` PASS for that case's task; "clean" means `wakes_pending==0`, `automatic_turns_running==0` and `residual_owners==[]` at the case's end (`no-automatic-work-left`). The common ending checks the project state named here (`--expect-state`), and the verdict checks it again from `status-end.json`: **disabled** after L-9, L-10 and an L-13 `disable` run, **enabled** after every other case.

| Case | Target | Expected final state |
|---|---|---|
| L-1, L-12, L-2 | `$P` | Task done; project enabled; clean |
| L-3 | `$P` | Task paused with a recorded `suspend`; then stopped by the case's end; clean |
| L-4 | `$P` | Task done after exactly one dispatch with five stages; the code word file present; clean |
| L-5, L-6 | `$P` | Wake superseded; no dispatch; your prompt's work in place; clean |
| L-7 | `$P` | Approval recorded and denied, never left waiting; the re-request matched; clean |
| L-8 | `$P` | Task done after exactly two dispatches; part 2 shown unfinished at the second pause; clean |
| L-13 | `$P` | The turn ended by the run's control (`takeover`, `expired`, `disabled` or `approval`), with its mechanism in the journal; project **disabled** after a `disable` run, enabled after the others; clean |
| L-9 | `$P` | Project disabled, plugin or hook entries removed when unused, prior local values restored, your foreign hook unchanged; clean |
| L-10 | `$P` and `$P_B` | Each worktree's own task done with the other disabled, in both orders; both disabled at the end, prior values exact; clean |
| L-11 | `$P` | The held task shown once; nothing continued automatically; resumed by you; clean |

**Cleanup, once per provider, even after a failure.** It never uses `--force`. A Claude clone whose ticks were deleted at each case's end (above) disables fully; one with a tick still listed stays retiring, which is harmless in a disposable clone, and its `remove` fails visibly:

```bash
. "$QMF_ROOT/qml.sh"                                            # P, P_B, L_SETUP, ORBITAL, AGENT and CODEX_HOME, as the setup saved them
for p in "$P" "$P_B"; do
  [ -d "$p" ] || continue
  python3 -I "$QMF_ROOT/qmproc.py" idle-dir "$p" --record "$L_SETUP" || { echo "exit every CLI still running in $p first"; continue; }
  (cd "$ORBITAL" && python3 -m orbital_core.quota disable --agent "$AGENT" --project "$p"); rc=$?
  if [ $rc -eq 0 ]; then python3 -I "$QMF_ROOT/qmcheck.py" --record "$L_SETUP" --label cleanup-disable --result PASS --note "disabled; nothing automatic remains"
  else python3 -I "$QMF_ROOT/qmcheck.py" --record "$L_SETUP" --label cleanup-disable --result FAIL --note "disable exited $rc: see the residual owners it listed"; fi
  (cd "$ORBITAL" && python3 -m orbital_core.quota remove --agent "$AGENT" --project "$p"); rc=$?
  if [ $rc -eq 0 ]; then python3 -I "$QMF_ROOT/qmcheck.py" --record "$L_SETUP" --label cleanup-remove --result PASS --note "removed without force"
  else python3 -I "$QMF_ROOT/qmcheck.py" --record "$L_SETUP" --label cleanup-remove --result FAIL --note "remove exited $rc: a tick or another owner remains"; fi
done
python3 -I "$QMF_ROOT/qmsnap.py" verify "$L_SETUP" --record
python3 -I "$QMF_ROOT/qmcheck.py" --verdict "$L_SETUP"
python3 -I "$QMF_ROOT/handover.py" "$L_SETUP" > "$L_SETUP/handover.json"
```

The setup directory's verdict is PASS only when nothing ran in a clone at removal, `disable` and `remove` both succeeded without force, and installation and removal left your user-level settings untouched or rewritten with the same content: a hook command changed even to one of the same length fails. R5p restores its own keys only (§11.2), so formatting may change; `qmsnap.py` reports which. The setup's record qualifies nothing (§10.2).

### A.4 Coverage report

Report one row per behaviour and one column per surface. Each cell holds pass, fail, partial, inconclusive or unsupported, plus the run id, the CASE verdict line, the named configuration (NC-…, §5.3), and "shifted-policy" or "natural" where it applies. A surface whose configuration is manual-only says so. Fixture results (E2E), the four-child acceptance among them, are reported in the hand-over (§14.5); this report holds your live runs only.

```
Behaviour                         | Codex TUI | Codex exec | Claude interactive | Claude -p
Activation (L-1)                  |           |            |                    |
Reduced-band work (L-12)          |           |            |                    |
Drain-band work (L-2)             |           |            |                    |
Proactive pause (L-3)             |           |            |                    |
Exact continuation (L-4)          | a: / d:   |            | a: / d:            |
Selection cancellation (L-5)      |           |     —      |                    |    —
Intervening human (L-6)           |           |     —      |                    |    —
Approval and re-request (L-7)     |     —     |            |         —          |
Repeated cycles (L-8)             |           |            |                    |
Control through turn end (L-13)   | a3: / a5: | 3: / 5:    | a3: / a5:          | 3: / 5:
Disable and retirement (L-9)      | (provider-wide)        | (provider-wide)
Two projects (L-10)               | (provider-wide)        | (provider-wide)
Stopped sandbox (L-11, opt.)      | (provider-wide)        | (provider-wide)
```

### A.5 Toolkit files

Each file below sits between a `qmf-file` marker and its fence, so the A.1 command can extract it. Python files need 3.11 or later, which your sandboxes have.

<!-- qmf-file: qmf.sh -->
```sh
# R5p feasibility and acceptance runs: start one run. Source it:  . "$QMF_ROOT/qmf.sh" CASE-ID
# Creates $QMF_DIR (unique per run, mode 0700 from creation) with a scratch project in $QMF_DIR/work,
# and a fresh marker kept only in this shell (QMF_MARK is not exported; only its digest is written).
# Every check of the case appends to $QMF_DIR/checks.jsonl; `qmcheck.py --verdict "$QMF_DIR"` decides, and it requires
# the labels qmcheck.py lists for this case. home.sha256 lets qmctx.py check that later terminals use the same home.
# A start that fails leaves nothing to act on: QMF_DIR, QMF_RUN and QMF_STARTED are cleared first and set only on
# success, and the current-case marker other terminals read is emptied first and written only on success, so no
# later line can write into a previous run or into the directory you started from. qmf_ok succeeds only after a
# successful start in this shell; every later block of a case runs behind it.
: "${QMF_ROOT:=$HOME/qm-feasibility}"
unset QMF_DIR QMF_RUN QMF_STARTED
qmf_ok() { [ -n "${QMF_STARTED:-}" ] && [ "$QMF_STARTED" = "${QMF_RUN:-}" ] && [ -d "${QMF_DIR:-/nonexistent}/work" ]; }
qmf_case=${1:?usage: . qmf.sh CASE-ID}
[ -d "$QMF_ROOT/runs" ] && : > "$QMF_ROOT/current-case"
python3 -I "$QMF_ROOT/qmcheck.py" --known "$qmf_case" || return 1
qmf_run="$qmf_case-$(date -u +%Y%m%dT%H%M%SZ)"
qmf_dir="$QMF_ROOT/runs/$qmf_run"
if [ -e "$qmf_dir" ]; then echo "FAIL run directory exists: $qmf_dir (start the case again in a second)" >&2; return 1; fi
mkdir -p -m 700 "$QMF_ROOT/runs" && mkdir -m 700 "$qmf_dir" && mkdir -m 700 "$qmf_dir/work" || return 1
[ -s "$QMF_ROOT/.salt" ] || ( umask 077; python3 -I -c 'import secrets; print(secrets.token_hex(16))' > "$QMF_ROOT/.salt" )
QMF_MARK="QM-$(python3 -I -c 'import secrets; print(secrets.token_hex(4).upper())')"
( umask 077; printf '%s' "$QMF_MARK" | sha256sum | cut -c1-64 > "$qmf_dir/mark.sha256"; date -Is > "$qmf_dir/started.txt"
  python3 -I -c 'import hashlib, os; print(hashlib.sha256(os.path.realpath(os.environ.get("HOME", "")).encode()).hexdigest())' > "$qmf_dir/home.sha256" ) || return 1
QMF_RUN=$qmf_run QMF_DIR=$qmf_dir QMF_STARTED=$qmf_run
export QMF_ROOT QMF_RUN QMF_DIR QMF_STARTED
( umask 077; printf '%s\n' "$QMF_DIR" > "$QMF_ROOT/current-case" )
printf 'CASE %s\nRUN  %s\nDIR  %s\nMARK %s  (type it only where the case says so)\n' \
  "$qmf_case" "$QMF_RUN" "$QMF_DIR" "$QMF_MARK"
```

<!-- qmf-file: hooklog.py -->
```python
"""R5p probe hook: append one allowlisted JSON line per hook event to RUN_DIR/hooks.jsonl.

usage: python3 -I hooklog.py RUN_DIR claude|codex [--gate-exact TEXT] [--gate-admit TEXT CONTEXT]
                                               [--classify TEXT] [--stop-output JSON] [--stop-block-once REASON]
                                               [--nudge-once BODY] [--deny-permission]
Never records prompt text, assistant text or tool output: only ids, names, lengths, digests
and flags, among them whether the hook ran with its cwd inside the case's run directory and, for Codex,
whether CODEX_HOME was the disposable home (the case-context check, qmctx.py). For child launches it also records the launch's agent type, whether it ran in the
background, the agentId the launch result reports, and id-shaped tokens of a launch result, so the
handover can correlate SubagentStart with the launch that caused it. With --gate-exact, a UserPromptSubmit whose prompt equals TEXT is blocked. With --gate-admit, a prompt
equal to TEXT is let through with CONTEXT added (an admitted tick, as R5p's gate would admit it). With
--classify, a prompt equal to TEXT is only recorded as a tick: nothing is blocked or added.
With --stop-output, Stop prints JSON instead of the default (Codex needs JSON there).
With --stop-block-once, the first Stop of a streak (stop_hook_active false) blocks with REASON.
With --nudge-once, the first Stop of a streak blocks with the production nudge "[qm-nudge RUN NONCE] BODY": a fresh
one-use NONCE, recorded with its session in RUN_DIR/nudges.jsonl (private). Every UserPromptSubmit is then classified
by the plan's one prompt-ownership rule (§10.3) and recorded as nudge_class:
  "ours"       only when the whole prompt is exactly an emitted nudge (or a provider wrapping of it listed in
               WRAPPINGS) whose nonce is unused and whose session is non-empty and equal at issuance and at use;
               the nonce is then used, and nudge_full is true;
  "ambiguous"  when the prompt holds nothing but our emitted text (the whole nudge, its BODY alone, or BODY after any
               [qm-nudge ...] prefix, or a listed wrapping) without such a nonce: reused, another session's, or a
               session missing at issuance or at use;
  "yours"      otherwise: your own words, a prompt that merely mentions the run token, a "[qm-nudge" prompt in other
               words, and your words around a quoted copy of our text; own_stop records whether your own words,
               the quoted text removed, hold a stop request of §7.7: one sentence of them that is a stop phrase
               ("Stop. You said: [qm-nudge ...] ..."), never a phrase inside a longer sentence.
With --deny-permission, every PermissionRequest is denied by this hook and recorded as denied, as R5p's own
hook does in an automatic turn; the record carries the turn, so a denial is tied to the turn that asked.
A write tool's target is recorded only as the 12-hex digest of its file name (write_name_h).
Always exits 0, so a logging failure never changes what the CLI does.
"""

import hashlib
import json
import os
import re
import secrets
import sys
import time

NUDGE = re.compile(r"^\[qm-nudge (\S+) ([0-9a-f]{16})\] ")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16] if isinstance(text, str) and text else None


def as_text(value):
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value)


def bare(text):
    """The production classifier's normalization: surrounding whitespace only. Quotes are kept, so a
    quoted or embedded copy of a tick text is not the tick (R5p plan §10.3)."""
    return text.strip() if isinstance(text, str) else ""


def qmf_root(run_dir):
    """$QMF_ROOT from the environment, else the parent of the `runs` directory that holds RUN_DIR."""
    env = os.environ.get("QMF_ROOT")
    if env:
        return os.path.realpath(env)
    path = os.path.realpath(run_dir)
    while path != os.path.dirname(path):
        if os.path.basename(path) == "runs":
            return os.path.dirname(path)
        path = os.path.dirname(path)
    return None


def under(path, root):
    if not path or not root:
        return None
    p, r = os.path.realpath(path), os.path.realpath(root)
    return p == r or p.startswith(r + os.sep)


def cron_summary(crons, gate):
    if not isinstance(crons, list):
        return None
    out = []
    for c in crons[:20]:
        if isinstance(c, dict):
            out.append({"id": c.get("id"), "schedule": c.get("schedule", c.get("cron")), "recurring": c.get("recurring"),
                        "prompt_sha": digest(c.get("prompt")),
                        "is_tick": gate is not None and bare(c.get("prompt")) == gate})
        else:
            out.append({"type": type(c).__name__})
    return out


def case_dir(run_dir):
    """The case's own run directory: RUN_DIR itself, or the runs/<case> directory a sub-directory such as
    corr/ or p4/ belongs to. Hooks of the case must run with their cwd inside it."""
    path = os.path.realpath(run_dir)
    while os.path.dirname(path) != path:
        if os.path.basename(os.path.dirname(path)) == "runs":
            return path
        path = os.path.dirname(path)
    return os.path.realpath(run_dir)


def parent_info():
    """The first non-shell ancestor that ran this hook (the CLI, or a daemon): its name and pid, never its command line."""
    pid = os.getppid()
    for _ in range(6):
        try:
            with open(f"/proc/{pid}/comm") as f:
                name = f.read().strip()[:16]
            with open(f"/proc/{pid}/stat") as f:
                parent = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return None, None
        if name not in ("sh", "bash", "dash", "zsh", "env", "timeout", "python3", "python") or parent <= 1:
            return name or None, pid
        pid = parent
    return None, None


def start_of(pid):
    """The process start time of PID (field 22 of /proc/PID/stat), so a later check or signal can bind that instance."""
    if not pid:
        return None
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def in_daemon(pid):
    """Whether the process that ran this hook is an app-server (the daemon), from its argv; argv itself is never kept."""
    if not pid:
        return None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return b"app-server" in f.read().split(b"\0")
    except OSError:
        return None


def ledger(run_dir):
    """The nudges this run emitted, {nonce: {"session", "text_sha", "used"}}, from RUN_DIR/nudges.jsonl."""
    out = {}
    try:
        for line in open(os.path.join(run_dir, "nudges.jsonl")):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("nonce") and "used" not in r:
                out[r["nonce"]] = {"session": r.get("session"), "text_sha": r.get("text_sha"), "used": False}
            elif r.get("used") in out:
                out[r["used"]]["used"] = True
    except OSError:
        pass
    return out


def append(run_dir, name, rec):
    fd = os.open(os.path.join(run_dir, name), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(rec) + "\n").encode())
    finally:
        os.close(fd)


WRAPPINGS = ()   # provider wrappings of a delivered continuation, as F-X6a records them; none is assumed
STOP_PHRASES = ("stop", "pause", "cancel", "halt", "wait", "hold on", "stop here", "stop now", "stop working",
                "stop working on this", "pause the task", "cancel the task", "don't continue", "do not continue",
                "that's enough", "that's all")


def stop_request(text, sentences=False):
    """Whether TEXT is one of §7.7's stop phrases, with an optional "please" before and "for now" after. With SENTENCES
    (your own words around a quoted copy of our text, the quote set aside), whether any one sentence of TEXT is."""
    def one(t):
        t = re.sub(r"[\s.!?,;:]+$", "", t.strip().lower().replace("\u2019", "'"))
        t = re.sub(r"^please\s+", "", t)
        t = re.sub(r"\s+for now$", "", t)
        return t in STOP_PHRASES
    if not sentences:
        return one(text or "")
    return any(one(part) for part in re.split(r"(?<=[.!?;:])\s+|\n+", text or "") if part.strip())


def classify_nudge(run_dir, run_token, session, prompt, body):
    """(class, full, own_stop) by the one prompt-ownership rule (see the module text)."""
    text, seen = bare(prompt), ledger(run_dir)
    emitted = {n: f"[qm-nudge {run_token} {n}] {body}" for n in seen}
    forms = lambda t: [t] + [w.format(t) for w in WRAPPINGS]
    for n, t in emitted.items():
        if text in forms(t):
            v = seen[n]
            if session and v["session"] and v["session"] == session and not v["used"]:
                append(run_dir, "nudges.jsonl", {"used": n})
                return "ours", True, False
            return "ambiguous", None, False
    if seen and body:
        own = text
        for t in sorted(emitted.values(), key=len, reverse=True):
            own = own.replace(t, " ")
        own = re.sub(r"\[qm-nudge[^\]]*\]", " ", own).replace(body, " ")
        if own != text or body in text:
            rest = re.sub(r"[\s\"'\u201c\u201d\u2018\u2019`.,;:!?()\[\]-]+", "", own)
            if not rest or any(own.strip() == w.format("").strip() for w in WRAPPINGS):
                return "ambiguous", None, False
            return "yours", None, stop_request(re.sub(r"[\"'\u201c\u201d`]+", " ", own), sentences=True)
    return "yours", None, stop_request(text)


def main(argv):
    run_dir, provider = argv[1], argv[2]
    gate = argv[argv.index("--gate-exact") + 1] if "--gate-exact" in argv else None
    admit = (argv[argv.index("--gate-admit") + 1], argv[argv.index("--gate-admit") + 2]) if "--gate-admit" in argv else None
    classify = argv[argv.index("--classify") + 1] if "--classify" in argv else None
    stop_output = argv[argv.index("--stop-output") + 1] if "--stop-output" in argv else None
    block_once = argv[argv.index("--stop-block-once") + 1] if "--stop-block-once" in argv else None
    nudge_body = argv[argv.index("--nudge-once") + 1] if "--nudge-once" in argv else None
    deny = "--deny-permission" in argv
    cli = parent_info()
    raw = sys.stdin.read()
    try:
        ev = json.loads(raw) if raw.strip() else {}
    except ValueError:
        ev = {"_invalid": True}
    prompt = ev.get("prompt") if isinstance(ev.get("prompt"), str) else ""
    response = as_text(ev.get("tool_response"))
    run_token = os.path.basename(run_dir.rstrip("/"))
    event = ev.get("hook_event_name")
    is_tick = event == "UserPromptSubmit" and ((gate is not None and bare(prompt) == gate)
                                               or (admit is not None and bare(prompt) == admit[0])
                                               or (classify is not None and bare(prompt) == classify))
    nudge_class = nudge_full = own_stop = None
    if nudge_body is not None and event == "UserPromptSubmit":
        nudge_class, nudge_full, own_stop = classify_nudge(run_dir, run_token, ev.get("session_id"), prompt, nudge_body)
    nudge_text = None
    if nudge_body is not None and event == "Stop" and not ev.get("stop_hook_active"):
        nonce = secrets.token_hex(8)
        nudge_text = f"[qm-nudge {run_token} {nonce}] {nudge_body}"
        append(run_dir, "nudges.jsonl", {"session": ev.get("session_id") or "", "nonce": nonce, "text_sha": digest(nudge_text)})
    tool_in = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    tool_out = ev.get("tool_response") if isinstance(ev.get("tool_response"), dict) else {}
    launch = ev.get("tool_name") in ("Agent", "Task", "spawn_agent")
    bg = ev.get("background_tasks") if isinstance(ev.get("background_tasks"), list) else None
    tool_tmp = re.search(r"QMF-TMPFILE=(\S+)", response)
    tool_tmpdir = re.search(r"QMF-TOOL-TMPDIR=(\S*)", response)
    rec = {
        "t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "epoch": round(time.time(), 3),
        "provider": provider, "event": event, "hook_ppid": os.getppid(), "hook_parent": cli[0], "hook_cli_pid": cli[1],
        "hook_cli_start": start_of(cli[1]),
        "hook_in_daemon": in_daemon(cli[1]),
        "session": ev.get("session_id"), "turn": ev.get("turn_id"), "prompt_id": ev.get("prompt_id"),
        "source": ev.get("source"), "reason": ev.get("reason"), "trigger": ev.get("trigger"),
        "permission_mode": ev.get("permission_mode"), "model": ev.get("model"),
        "tool": ev.get("tool_name"), "tool_use_id": ev.get("tool_use_id"),
        "agent_id": ev.get("agent_id"), "agent_type": ev.get("agent_type"),
        "notification_type": ev.get("notification_type"), "error": as_text(ev.get("error"))[:120],
        "status": ev.get("status"), "stop_hook_active": ev.get("stop_hook_active"),
        "prompt_sha": digest(prompt), "prompt_bare_sha": digest(bare(prompt)), "prompt_len": len(prompt),
        "prompt_tag": (re.match(r"\s*<([a-z][a-z-]{0,39})[ >]", prompt).group(1)
                       if re.match(r"\s*<([a-z][a-z-]{0,39})[ >]", prompt) else None),
        "run_token_in_prompt": run_token in prompt, "is_tick": is_tick,
        "blocked": is_tick and admit is None and classify is None,
        "tool_response_len": len(response), "run_token_in_tool_response": run_token in response,
        "session_in_tool_response": (bool(ev.get("session_id")) and ev.get("session_id") in response
                                     if response else None),
        "tool_home_write": ("ok" if "QMF-HOME-WRITE-OK" in response else
                            "denied" if "QMF-HOME-WRITE-DENIED" in response else None),
        "cron_ids": (sorted({t for t in re.findall(r"\b(?=[0-9a-z]*\d)(?=[0-9a-z]*[a-z])[0-9a-z]{8}\b", response)
                             if t not in run_dir})[:10]
                     if ev.get("tool_name") in ("CronCreate", "CronList", "CronDelete") else None),
        "session_crons": cron_summary(ev.get("session_crons"),
                                      gate if gate is not None else (admit[0] if admit else classify)),
        "background_tasks": len(bg) if bg is not None else None,
        "bg_subagents": (sum(1 for b in bg if isinstance(b, dict) and b.get("type") == "subagent")
                         if bg is not None else None),
        "launch_type": (str(tool_in.get("subagent_type") or tool_in.get("agent_type") or "")[:40] or None) if launch else None,
        "launch_background": bool(tool_in.get("run_in_background")) if launch and event == "PreToolUse" else None,
        "launch_status": (str(tool_out.get("status"))[:20] if launch and tool_out.get("status") else None),
        "launch_agent_id": (str(tool_out.get("agentId"))[:80] if launch and tool_out.get("agentId") else None),
        "launch_response_ids": (sorted(set(re.findall(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
                                                      r"|\b(?:agent-)?[0-9a-f]{16}\b", response)))[:5]
                                if launch and event == "PostToolUse" else None),
        "last_msg_len": (len(ev.get("last_assistant_message") or "")
                         if event in ("Stop", "SubagentStop") else None),
        "batch": ([{"id": c.get("tool_use_id"), "tool": str(c.get("tool_name") or "")[:40],
                    "agent_id": (c["tool_response"].get("agentId") if isinstance(c.get("tool_response"), dict) else
                                 (re.findall(r"\b(?:agent-)?[0-9a-f]{16}\b", as_text(c.get("tool_response"))) or [None])[0])}
                   for c in ev["tool_calls"][:20] if isinstance(c, dict)]
                  if event == "PostToolBatch" and isinstance(ev.get("tool_calls"), list) else None),
        "hook_sees_tool_tmpfile": os.path.exists(tool_tmp.group(1)) if tool_tmp else None,
        "tmpdir_same_as_tool": ((os.environ.get("TMPDIR", "") == tool_tmpdir.group(1))
                                if tool_tmpdir else None),
        "env_mark": os.environ.get("QMF_ENV_MARK"),
        "cwd_in_run": under(ev.get("cwd") if isinstance(ev.get("cwd"), str) else None, case_dir(run_dir)),
        "codex_home_disposable": ((os.path.realpath(os.environ["CODEX_HOME"]) ==
                                   os.path.join(qmf_root(run_dir) or "/nonexistent", "codex-home"))
                                  if provider == "codex" and os.environ.get("CODEX_HOME") else None),
        "env_session_matches": ((os.environ.get("CLAUDE_CODE_SESSION_ID") == ev.get("session_id"))
                                if os.environ.get("CLAUDE_CODE_SESSION_ID") else None),
        "invalid_input": ev.get("_invalid", False),
        "write_name_h": (hashlib.sha256(os.path.basename(str(tool_in.get("file_path") or tool_in.get("path"))).encode()).hexdigest()[:12]
                         if event == "PostToolUse" and (tool_in.get("file_path") or tool_in.get("path")) else None),
        "permission_decision": "deny" if deny and event == "PermissionRequest" else None,
        "nudge_class": nudge_class, "nudge_full": nudge_full, "own_stop": own_stop if nudge_class == "yours" else None,
        "nudge_prefixed": bare(prompt).startswith("[qm-nudge") if nudge_class else None,
        "nudge_emitted": True if nudge_text else None,
        "nudge_session_present": bool(ev.get("session_id")) if (nudge_text or nudge_class) else None,
    }
    line = (json.dumps({k: v for k, v in rec.items() if v is not None}) + "\n").encode()
    fd = os.open(os.path.join(run_dir, "hooks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)
    if deny and event == "PermissionRequest":
        if provider == "claude":
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                                     "decision": {"behavior": "deny", "message": f"qm probe {run_token}: denied in an automatic turn"}}}))
        else:
            print(json.dumps({"decision": "deny", "reason": f"qm probe {run_token}: denied in an automatic turn"}))
    elif is_tick and admit is not None:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": admit[1]}}))
    elif is_tick and classify is None:
        print(json.dumps({"decision": "block", "reason": f"qm probe {run_token}: tick blocked before the model"}))
    elif nudge_text is not None:
        print(json.dumps({"decision": "block", "reason": nudge_text}))
    elif block_once is not None and event == "Stop" and not ev.get("stop_hook_active"):
        print(json.dumps({"decision": "block", "reason": block_once}))
    elif stop_output is not None and event == "Stop":
        print(stop_output)
    elif provider == "codex" and event in ("Stop", "SubagentStop"):
        print("{}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except Exception as exc:  # never break the CLI
        sys.stderr.write(f"hooklog: {type(exc).__name__}\n")
    sys.exit(0)
```

<!-- qmf-file: rpc.py -->
```python
"""R5p probe client for `codex app-server` (JSON-RPC over stdio, or through the daemon proxy).

usage: python3 -I rpc.py [--proxy] [--deadline S] [--pause] [--all-pages [--max-pages N]]
                         [--linger-turn S [--expect-turn completed|failed|interrupted|any]]
                         METHOD JSON [METHOD JSON ...]
Prints RESULT/FAIL/NOTIFY/SERVER-REQUEST/TIMING lines, TURN-ID with the turn id that turn/start
returns, ITEM-CLIENT <turnId> <clientId> for each user item that carries a clientId, and, when
lingering, TURN-COMPLETED with the final status. Each item and turn notification also prints a line that
keeps its identity whole, whatever the length of the notification: ITEM <method> {"turn", "type", "status"}
for item/started and item/completed, and TURN <method> {"turn", "status"} for turn/started and turn/completed
(NOTIFY payloads are cut at 600 characters). Server requests (approvals) are never answered.
With --all-pages, each paged method also prints PAGES <method> <count> complete|incomplete; a scan
that still had a cursor after N pages (default 200) is incomplete, and proves nothing about absence.
Exit status: 0 every call answered, every paged scan complete and, with --linger-turn, the turn ended
with the expected status (default completed); 2 an RPC error; 3 a timeout; 4 the app-server failed
or exited, so the stream is incomplete and proves nothing about delivery; 5 the turn ended with
another status; 6 a paged scan was incomplete; 64 usage. QM_CODEX selects another codex executable.
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time


def out(kind, *parts):
    print(kind, *parts, flush=True)


class Gone(Exception):
    """The app-server exited, or its pipe broke: the stream is incomplete."""


class Client:
    def __init__(self, proc, deadline):
        self.proc, self.lines, self.errtail = proc, queue.Queue(), []
        self.end = time.monotonic() + deadline
        self.turn = self.completed = None
        self.completions = {}
        self.next_id = 0
        threading.Thread(target=self._pump_out, daemon=True).start()
        threading.Thread(target=self._pump_err, daemon=True).start()

    def _pump_out(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _pump_err(self):
        for line in self.proc.stderr:
            self.errtail.append(line.rstrip()[:300])
            del self.errtail[:-20]

    def send(self, msg):
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise Gone() from exc

    def note(self, msg):
        method = msg.get("method")
        params = msg.get("params") or {}
        if "id" in msg and method:
            out("SERVER-REQUEST", method, json.dumps(msg["id"]))
            return
        item = params.get("item") if isinstance(params.get("item"), dict) else {}
        if method in ("item/started", "item/completed") and item.get("type") == "userMessage" and item.get("clientId"):
            out("ITEM-CLIENT", params.get("turnId"), json.dumps(item.get("clientId")))
        if method in ("item/started", "item/completed"):
            out("ITEM", method, json.dumps({"turn": params.get("turnId"), "type": item.get("type"), "status": item.get("status")}))
        turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
        if method in ("turn/started", "turn/completed"):
            out("TURN", method, json.dumps({"turn": turn.get("id"), "status": turn.get("status")}))
        if method == "turn/completed" and turn.get("id"):
            # kept per turn id: only the turn id that turn/start returned decides, never the first turn seen,
            # because another client's turn can start and complete before our reply arrives
            self.completions[turn["id"]] = turn.get("status")
        out("NOTIFY", method, json.dumps(params)[:600])

    def wait_for(self, match, label):
        while True:
            left = self.end - time.monotonic()
            if left <= 0:
                out("FAIL", label, '"timeout"')
                return "timeout"
            try:
                raw = self.lines.get(timeout=min(left, 1.0))
            except queue.Empty:
                continue
            if raw is None:
                out("FAIL", label, json.dumps({"exited": self.proc.poll(), "stderr": self.errtail[-5:]}))
                return "exited"
            try:
                msg = json.loads(raw)
            except ValueError:
                out("RAW", json.dumps(raw.rstrip()[:300]))
                continue
            if match(msg):
                return msg
            self.note(msg)

    def call(self, method, params):
        self.next_id += 1
        rid = self.next_id
        started = time.monotonic()
        self.send({"method": method, "id": rid, "params": params})
        msg = self.wait_for(lambda m: m.get("id") == rid and "method" not in m, method)
        out("TIMING", method, f"{(time.monotonic() - started) * 1000:.0f}ms")
        return msg


def parse(argv):
    args, opts = argv[1:], {"proxy": False, "deadline": 30.0, "pause": False, "pages": False,
                            "linger": 0.0, "expect": "completed", "max_pages": 200}
    while args and args[0].startswith("--"):
        a = args.pop(0)
        if a == "--proxy":
            opts["proxy"] = True
        elif a in ("--deadline", "--linger-turn") and args:
            opts["deadline" if a == "--deadline" else "linger"] = float(args.pop(0))
        elif a == "--pause":
            opts["pause"] = True
        elif a == "--all-pages":
            opts["pages"] = True
        elif a == "--max-pages" and args and args[0].isdigit() and int(args[0]) > 0:
            opts["max_pages"] = int(args.pop(0))
        elif a == "--expect-turn" and args and args[0] in ("completed", "failed", "interrupted", "any"):
            opts["expect"] = args.pop(0)
        else:
            out("FAIL", "usage", json.dumps(a))
            return None, None
    if not args or len(args) % 2:
        out("FAIL", "usage", '"METHOD JSON pairs required"')
        return None, None
    return [(args[i], json.loads(args[i + 1])) for i in range(0, len(args), 2)], opts


def run(c, calls, opts):
    codes = {"timeout": 3, "exited": 4}
    init = c.call("initialize", {"clientInfo": {"name": "qm_probe", "title": "quota probe", "version": "0"}})
    if isinstance(init, str):
        return codes[init]
    if "error" in init:
        out("FAIL", "initialize", json.dumps(init["error"]))
        return 2
    c.send({"method": "initialized"})
    incomplete = []
    for n, (method, params) in enumerate(calls):
        if opts["pause"] and n:
            sys.stderr.write(f"PAUSE before {method}: press Enter to continue\n")
            with open("/dev/tty") as tty:
                tty.readline()
            c.end = max(c.end, time.monotonic() + opts["deadline"])
        pages, cursor = 0, None
        for _page in range(opts["max_pages"] if opts["pages"] else 1):
            msg = c.call(method, params)
            if isinstance(msg, str):
                return codes[msg]
            if "error" in msg:
                out("FAIL", method, json.dumps(msg["error"]))
                return 2
            result = msg.get("result")
            pages += 1
            out("RESULT", method, json.dumps(result))
            if method == "turn/start" and isinstance(result, dict):
                c.turn = (result.get("turn") or {}).get("id")
                c.completed = c.completions.get(c.turn)
                out("TURN-ID", (result.get("turn") or {}).get("id"))
            cursor = result.get("nextCursor") if isinstance(result, dict) else None
            if not (opts["pages"] and cursor):
                break
            params = dict(params, cursor=cursor)
        if opts["pages"]:
            out("PAGES", method, str(pages), "incomplete" if cursor else "complete")
            if cursor:
                incomplete.append(method)
    if opts["linger"]:
        c.end = time.monotonic() + opts["linger"]
        if not c.turn:
            out("FAIL", "linger", '"no turn id seen"')
            return 3
        c.completed = c.completions.get(c.turn)          # it may have arrived during a later call
        if c.completed is None:
            got = c.wait_for(lambda m: m.get("method") == "turn/completed"
                             and ((m.get("params") or {}).get("turn") or {}).get("id") == c.turn, "linger")
            if isinstance(got, str):
                return codes[got]
            c.completed = ((got.get("params") or {}).get("turn") or {}).get("status")
        out("TURN-COMPLETED", c.turn, json.dumps(c.completed))
        if opts["expect"] != "any" and c.completed != opts["expect"]:
            out("FAIL", "turn-status", json.dumps({"status": c.completed, "expected": opts["expect"]}))
            return 5
    if incomplete:
        out("FAIL", "pages", json.dumps({"incomplete": incomplete, "max_pages": opts["max_pages"]}))
        return 6
    return 0


def main(argv):
    calls, opts = parse(argv)
    if calls is None:
        return 64
    codex = os.environ.get("QM_CODEX", "codex")
    cmd = [codex, "app-server", "proxy"] if opts["proxy"] else [codex, "app-server", "--listen", "stdio://"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        out("FAIL", "start", json.dumps(str(exc)))
        return 4
    c = Client(proc, opts["deadline"])
    try:
        return run(c, calls, opts)
    except Gone:
        out("FAIL", "send", json.dumps({"exited": proc.poll(), "stderr": c.errtail[-5:]}))
        return 4
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: mkhooks.py -->
```python
"""Print probe hook configuration for one run.

usage: python3 -I mkhooks.py claude|codex RUN_DIR EVENT[,EVENT...] [--gate-exact TEXT] [--gate-admit TEXT CONTEXT] [--classify TEXT]
         [--stop-output JSON] [--stop-block-once REASON] [--nudge-once BODY] [--deny-permission] [--statusline]
         [--net-probe] [--extra JSON]
claude: a settings file for `claude --settings FILE`; --statusline adds the capture wrapper
        (refreshed every 5 s). codex: a project .codex/hooks.json; --net-probe adds a
        UserPromptSubmit hook that reads rate limits into RUN_DIR/hook-read.rpc.txt.
--extra merges a JSON object into the result (for example {"disableAllHooks": true}).
Every hook runs hooklog.py from this script's directory, logging into RUN_DIR.
"""

import json
import os
import shlex
import sys

SHORT = {"SessionEnd": 3, "Interrupt": 3}  # Codex caps these at 3 s; Claude budgets SessionEnd at 1.5 s


def opt(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def main(argv):
    if len(argv) < 4 or argv[1] not in ("claude", "codex") or not os.path.isdir(argv[2]):
        sys.exit("usage: mkhooks.py claude|codex RUN_DIR EVENTS [options]")
    provider, run_dir, events = argv[1], os.path.abspath(argv[2]), argv[3].split(",")
    here = os.path.dirname(os.path.abspath(__file__))
    cmd = ["python3", "-I", os.path.join(here, "hooklog.py"), run_dir, provider]
    for name in ("--gate-exact", "--stop-output", "--stop-block-once", "--nudge-once"):
        if opt(argv, name) is not None:
            cmd += [name, opt(argv, name)]
    if "--deny-permission" in argv:
        cmd += ["--deny-permission"]
    if "--classify" in argv:
        cmd += ["--classify", argv[argv.index("--classify") + 1]]
    if "--gate-admit" in argv:
        i = argv.index("--gate-admit")
        cmd += ["--gate-admit", argv[i + 1], argv[i + 2]]
    command = " ".join(shlex.quote(c) for c in cmd)
    hooks = {e: [{"hooks": [{"type": "command", "command": command, "timeout": SHORT.get(e, 30)}]}]
             for e in events}
    if "--net-probe" in argv:
        probe = " ".join(shlex.quote(c) for c in ["python3", "-I", os.path.join(here, "rpc.py"), "--deadline", "25",
                                                   "account/rateLimits/read", "{}"])
        out = shlex.quote(os.path.join(run_dir, "hook-read.rpc.txt"))
        hooks.setdefault("UserPromptSubmit", []).append(
            {"hooks": [{"type": "command", "timeout": 40,
                        "command": f"sh -c {shlex.quote(probe + ' > ' + out + ' 2>&1; echo $? > ' + out + '.exit')}"}]})
    doc = {"hooks": hooks}
    if "--statusline" in argv:
        doc["statusLine"] = {"type": "command", "refreshInterval": 5,
                             "command": " ".join(shlex.quote(c) for c in [os.path.join(here, "capture.sh"), run_dir])}
    if opt(argv, "--extra"):
        doc.update(json.loads(opt(argv, "--extra")))
    print(json.dumps(doc, indent=2))


if __name__ == "__main__":
    main(sys.argv)
```

<!-- qmf-file: capture.sh -->
```sh
#!/bin/sh
# R5p F-C1/F-C3 status-line capture: save this input as RUN_DIR/sl-<ns>.json (mode 0600), then run
# your own status line (RUN_DIR/orig-statusline.txt, kept local) with the same input bytes.
umask 077
d=${1:?run dir}
f="$d/sl-$(date +%s%N).json"
cat > "$f"
cmd=$(cat "$d/orig-statusline.txt" 2>/dev/null)
[ -n "$cmd" ] && exec sh -c "$cmd" < "$f"
exit 0
```

<!-- qmf-file: handover.py -->
```python
"""Build the allowlisted handover record for one R5p run directory.

usage: python3 -I handover.py RUN_DIR > RUN_DIR/handover.json
Reads only the files the runbook writes there. Emits versions, times, counts, flags, quota
values and digests of ids. Never emits prompt, response or tool text, paths, emails, account
ids, status-line commands or credentials. Identifiers appear only as references salted with
$QMF_ROOT/.salt, one per identifier, so `qm qualify import` compares like with like.
It also computes the decisions the runbooks record with `qmcheck.py --from`: free fires, failed
requests, an observed reset and goal states, so that no decision depends on pasted inline code.
Send back handover.json and your filled record only.
"""

import glob
import hashlib
import importlib.util
import json
import os
import re
import sys

MARK = re.compile(r"QM-[0-9A-F]{8}")
LAUNCH = ("Agent", "Task", "spawn_agent")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,40}")


def allow(value):
    """A categorical value as is when it is a plain word, else "other"; MCP tool names lose their server."""
    text = str(value)
    if text.startswith("mcp__"):
        return "mcp"
    return text if WORD.fullmatch(text) else "other"


MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}")
PRIVATE = re.compile(r"(^|[\s'\"(=,:])(?:~/|/(?:home|Users|root|tmp|var|etc|opt|mnt|private)/|/[^\s/]+/[^\s/]+)"
                     r"|[A-Za-z]:\\|[\w.+-]+@[\w-]+\.[\w.]+")


def model_name(value):
    """A model id as is when it is a plain model id; anything else (a path, a sentence) only as a digest."""
    if not isinstance(value, str) or not value:
        return None
    return value if MODEL.fullmatch(value) else "redacted:" + h(value)


TOKEN = re.compile(r"[A-Za-z0-9_.:+@|/\[\]=<>~#,-]{1,80}")


class Decision(dict):
    """A decision this exporter built ({"result", "note"}): its note is the only free text the record may carry,
    written from fixed text and validated values. An external object that happens to carry a "note" key is not a
    Decision, so its text is held to the token rule like every other external string."""


class Prose(list):
    """A list of sentences this exporter built (the missing evidence of a verdict)."""


def redact(value, counter):
    counter[0] += 1
    return "redacted:" + h(value)


def sanitize(node, counter, prose=False):
    """The last pass: an allowlist of output shapes over the whole record, keys included.
      - A dict key must be one token (no whitespace, at most 80 characters) and not look like a path or an email.
      - Free text is allowed only where this exporter put it: the note of a Decision, and the items of a Prose list;
        even there it may hold no path or email and at most 200 characters.
      - Every other string must be one token, a time or a number list, and not look like a path or an email.
    Anything else becomes "redacted:<digest>": free text, a sentence, a path, an email or a malformed value's text never
    leaves, whatever key it sits under. Typed fields are validated when they are read (ingestion), and exported as their
    value only when it validates, else as a type class."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            kk = k if isinstance(k, str) and TOKEN.fullmatch(k) and not PRIVATE.search(k) else redact(k, counter)
            out[kk] = sanitize(v, counter, prose=isinstance(node, Decision) and k == "note")
        return out
    if isinstance(node, list):
        return [sanitize(v, counter, prose=isinstance(node, Prose)) for v in node]
    if isinstance(node, str):
        if prose:
            ok = not PRIVATE.search(node) and len(node) <= 200
        else:
            ok = bool(TOKEN.fullmatch(node) or ISO.match(node) or NUMS.match(node)) and not PRIVATE.search(node)
        return node if ok else redact(node, counter)
    return node


def h(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:12] if value else None


SALT = None


def rules():
    """qmcheck.py from this directory: the one place that defines required labels and verdicts."""
    spec = importlib.util.spec_from_file_location("qmcheck_rules", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                                "qmcheck.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ref(value):
    """A salted reference to one identifier. It is compared only with the same identifier from the same
    kind of source (like for like); a missing identifier has no reference and never matches anything."""
    if not SALT or value in (None, ""):
        return None
    return hashlib.sha256((SALT + "\0" + str(value)).encode()).hexdigest()[:16]


def decision(result, note):
    return Decision(result=result, note=note)


def account_ref(*fields):
    """A reference to the signed-in account, salted with a secret that never leaves your sandbox ($QMF_ROOT/.salt):
    it lets `qm qualify import` check the account there, and means nothing to anyone without the salt."""
    if not SALT or not any(fields):
        return None
    return hashlib.sha256((SALT + "\0" + "\0".join(str(f or "") for f in fields)).encode()).hexdigest()[:16]


def jsonl(path, bad=None):
    """Parsed records of a JSONL file. A malformed line is skipped and counted in bad[0] when bad is given,
    so a decision that needs a complete, ordered stream can refuse one with a malformed record."""
    rows = []
    with open(path, errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                r = None
            if isinstance(r, dict):
                rows.append(r)
            elif bad is not None:
                bad[0] += 1
    return rows


VERSION = re.compile(r"\b\d+\.\d+(?:\.\d+)*(?:-[0-9A-Za-z.]+)?\b")
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$")
NUMS = re.compile(r"^-?\d+(?:\.\d+)?(?: -?\d+(?:\.\d+)?)*$")


def valid_version(line):
    """Only the version number of a --version line: anything else in it (a path, a name) is never exported."""
    m = VERSION.search(line or "")
    return m.group(0) if m else "invalid"


def valid_exit(text):
    return text if re.fullmatch(r"-?\d{1,3}", text or "") else "invalid"


def valid_time(text):
    return text if ISO.match(text or "") or NUMS.match(text or "") else "invalid"


def mark_hit(text, mark_sha):
    found = set(MARK.findall(text or ""))
    return any(hashlib.sha256(m.encode()).hexdigest() == mark_sha for m in found) if mark_sha else None


def hooks(rows):
    out = {"events": {}, "sessions": sorted({h(r["session"]) for r in rows if r.get("session")}),
           "turns": len({r["turn"] for r in rows if r.get("turn")}),
           "turn_digests": sorted({h(r["turn"]) for r in rows if r.get("turn")}),
           "stop_turn_digests": sorted({h(r["turn"]) for r in rows if r.get("turn") and r.get("event") == "Stop"}),
           "prompt_ids": len({r["prompt_id"] for r in rows if r.get("prompt_id")}),
           "ticks": [r.get("t") for r in rows if r.get("is_tick")],
           "tick_epochs": sorted(r["epoch"] for r in rows if r.get("is_tick")), "tools": {}, "flags": {}}
    cron_ids = set()
    starts = {r["agent_id"] for r in rows if r.get("event") == "SubagentStart" and r.get("agent_id")}
    stops = {r["agent_id"] for r in rows if r.get("event") == "SubagentStop" and r.get("agent_id")}
    launch_ids = {r["launch_agent_id"] for r in rows if r.get("launch_agent_id")}
    for r in rows:
        launch_ids.update(r.get("launch_response_ids") or [])
    out["children"] = {"launches": sum(1 for r in rows if r.get("event") == "PreToolUse" and r.get("tool") in LAUNCH),
                       "launch_results": sum(1 for r in rows if r.get("event") == "PostToolUse" and r.get("tool") in LAUNCH),
                       "starts": len(starts), "stops": len(stops),
                       "starts_correlated_to_launch": len(starts & launch_ids),
                       "launch_statuses": sorted({r["launch_status"] for r in rows if r.get("launch_status")
                                                  and re.fullmatch(r"[a-z_]{1,20}", r["launch_status"])}),
                       "background_launches": sum(1 for r in rows if r.get("event") == "PostToolUse"
                                                  and r.get("launch_status") == "async_launched"),
                       "bg_subagents_max": max([r.get("bg_subagents") or 0 for r in rows] or [0])}
    launch_calls = {r["tool_use_id"] for r in rows if r.get("event") == "PreToolUse" and r.get("tool") in LAUNCH
                    and r.get("tool_use_id")}
    in_batch = {c["id"]: c for r in rows if r.get("event") == "PostToolBatch" for c in r.get("batch") or [] if c.get("id")}
    out["children"]["stops_correlated"] = len(stops & starts & launch_ids)
    out["children"]["starts_uncorrelated"] = len(starts - launch_ids)
    out["children"]["launches_in_batch"] = sum(1 for u in launch_calls if u in in_batch)
    out["children"]["denied_launch_in_batch"] = sum(1 for u in launch_calls if u in in_batch and not in_batch[u].get("agent_id"))
    stop_epochs = sorted(r["epoch"] for r in rows if r.get("event") == "SubagentStop" and r.get("epoch"))
    tagged = sorted(r["epoch"] for r in rows if r.get("event") == "UserPromptSubmit" and r.get("prompt_tag") and r.get("epoch"))
    out["children"]["report_delays_s"] = [round(min(t for t in tagged if t >= e) - e)
                                          for e in stop_epochs if any(t >= e for t in tagged)][:20]
    for r in rows:
        key = r.get("event") or "?"
        out["events"][key] = out["events"].get(key, 0) + 1
        if r.get("tool"):
            out["tools"][allow(r["tool"])] = out["tools"].get(allow(r["tool"]), 0) + 1
        if r.get("hook_parent"):
            out.setdefault("hook_parents", {}).setdefault(allow(r["hook_parent"]), 0)
            out["hook_parents"][allow(r["hook_parent"])] += 1
        for flag in ("run_token_in_prompt", "run_token_in_tool_response", "session_in_tool_response",
                     "hook_sees_tool_tmpfile", "tmpdir_same_as_tool", "env_session_matches", "stop_hook_active",
                     "invalid_input", "hook_in_daemon", "cwd_in_run", "codex_home_disposable"):
            if flag in r:
                out["flags"].setdefault(flag, {"true": 0, "false": 0})["true" if r[flag] else "false"] += 1
        for k in ("source", "reason", "trigger", "permission_mode", "notification_type", "status", "tool_home_write",
                  "prompt_tag"):
            if r.get(k):
                v = allow(r[k])
                out.setdefault(k, {}).setdefault(v, 0)
                out[k][v] += 1
        if r.get("error"):
            out.setdefault("errors", []).append(h(r["error"]))
        if r.get("env_mark"):
            out["flags"]["env_mark_seen"] = True
        cron_ids.update(r.get("cron_ids") or [])
        if r.get("session_crons") is not None:
            crons = [{"recurring": c.get("recurring"), "schedule": c.get("schedule"), "is_tick": c.get("is_tick")}
                     for c in r["session_crons"]]
            out["session_crons_last"] = crons
            out.setdefault("crons_history", []).append([sum(1 for c in crons if c["is_tick"]),
                                                        sum(1 for c in crons if not c["is_tick"])])
            out.setdefault("nontick_crons_first", sum(1 for c in crons if not c["is_tick"]))
            out["nontick_crons_last"] = sum(1 for c in crons if not c["is_tick"])
            out["tick_crons_last"] = sum(1 for c in crons if c["is_tick"])
            out["session_crons_max"] = max(out.get("session_crons_max", 0), len(crons))
            out["tick_crons_max"] = max(out.get("tick_crons_max", 0), sum(1 for c in crons if c["is_tick"]))
    out["cron_ids_seen"] = len(cron_ids)
    # prompt ownership of the nudge's continuation (hooklog --nudge-once): counts per class, never the text
    classes = [r.get("nudge_class") for r in rows if r.get("event") == "UserPromptSubmit" and r.get("nudge_class")]
    if classes or any(r.get("nudge_emitted") for r in rows):
        out["nudge"] = {"emitted": sum(1 for r in rows if r.get("event") == "Stop" and r.get("nudge_emitted")),
                        "issued_without_session": sum(1 for r in rows if r.get("event") == "Stop" and r.get("nudge_emitted")
                                                      and r.get("nudge_session_present") is not True),
                        "ours": classes.count("ours"),
                        "ours_full": sum(1 for r in rows if r.get("nudge_class") == "ours" and r.get("nudge_full") is True
                                         and r.get("nudge_session_present") is True),
                        "ambiguous": classes.count("ambiguous"), "yours": classes.count("yours"),
                        "yours_prefixed": sum(1 for r in rows if r.get("nudge_class") == "yours" and r.get("nudge_prefixed")),
                        "own_stop": sum(1 for r in rows if r.get("nudge_class") == "yours" and r.get("own_stop") is True)}
    # the gate's own rejections: which session, turn and prompt each blocked prompt belonged to
    out["gate_blocks"] = [{"session": h(r.get("session")), "turn": h(r.get("turn")), "prompt_id": h(r.get("prompt_id")),
                           "prompt_sha": r.get("prompt_bare_sha"), "writer": r.get("hook_cli_pid"), "epoch": r.get("epoch")}
                          for r in rows if r.get("event") == "UserPromptSubmit" and r.get("blocked")]
    # approval requests per turn, and whether our hook denied each one
    out["permission_requests"] = [{"turn": h(r.get("turn")), "session": h(r.get("session")),
                                   "denied_by_hook": r.get("permission_decision") == "deny", "tool": allow(r.get("tool") or "?"),
                                   "mode": allow(r["permission_mode"]) if r.get("permission_mode") else None}
                                  for r in rows if r.get("event") == "PermissionRequest"]
    out["asked_turns"] = sorted({x["turn"] for x in out["permission_requests"] if x["turn"]})
    out["denied_turns"] = sorted({x["turn"] for x in out["permission_requests"] if x["turn"] and x["denied_by_hook"]})
    # the processes that ran the hooks inside an app-server: the daemon that actually owns the session
    out["daemon_pids"] = sorted({r["hook_cli_pid"] for r in rows if r.get("hook_in_daemon") and isinstance(r.get("hook_cli_pid"), int)})
    out["non_daemon_hook_pids"] = len({r.get("hook_cli_pid") for r in rows if r.get("hook_in_daemon") is False})
    # files written in the turn an admitted tick opened (from its prompt to the next Stop of that session)
    writes, open_tick = [], {}
    for r in rows:
        sess = r.get("session")
        if r.get("event") == "UserPromptSubmit":
            open_tick[sess] = bool(r.get("is_tick")) and not r.get("blocked")
        elif r.get("event") == "Stop":
            open_tick[sess] = False
        elif r.get("event") == "PostToolUse" and open_tick.get(sess) and r.get("write_name_h"):
            writes.append(r["write_name_h"])
    out["tick_turn_writes"] = sorted(set(writes))
    # tracked per event: a write outside any admitted tick's turn is recorded as such even when a tick's turn also
    # wrote the same file (Revision 7 subtracted the sets, which erased that outside write)
    outside, open_tick = [], {}
    for r in rows:
        sess = r.get("session")
        if r.get("event") == "UserPromptSubmit":
            open_tick[sess] = bool(r.get("is_tick")) and not r.get("blocked")
        elif r.get("event") == "Stop":
            open_tick[sess] = False
        elif r.get("event") == "PostToolUse" and r.get("write_name_h") and not open_tick.get(sess):
            outside.append(r["write_name_h"])
    out["writes_outside_tick"] = sorted(set(outside))
    out["write_events"] = {"in_tick": len(writes), "outside_tick": len(outside)}
    prompts = [r["epoch"] for r in rows if r.get("event") == "UserPromptSubmit" and not r.get("is_tick") and r.get("epoch")]
    out["first_prompt_epoch"] = min(prompts) if prompts else None
    out["prompt_epochs"] = sorted(r["epoch"] for r in rows if r.get("event") == "UserPromptSubmit" and r.get("epoch"))
    stops = sorted(r["epoch"] for r in rows if r.get("event") == "Stop" and r.get("epoch"))
    after = [r for r in rows if r.get("event") == "Stop" and r.get("session_crons") is not None and out["tick_epochs"]
             and r.get("epoch", 0) > min(out["tick_epochs"])]
    out["crons_after_tick"] = ([sum(1 for c in after[0]["session_crons"] if c.get("is_tick")),
                                sum(1 for c in after[0]["session_crons"] if not c.get("is_tick"))] if after else None)
    # each fire's observation interval is the whole idle span around it: from 5 s after the last Stop or prompt
    # before it (or from the previous fire) to your next prompt (or the next fire); with no later prompt, 120 s after
    # the last fire. The intervals tile the idle span, so a request anywhere in it is attributed to some fire.
    ticks = out["tick_epochs"]
    bounds = []
    for i, t in enumerate(ticks):
        before = [e + 5 for e in stops + prompts if e < t] + ([ticks[i - 1]] if i else [])
        lo = min(t, max(before)) if before else t - 30
        later = [e for e in prompts if e > t] + ([ticks[i + 1]] if i + 1 < len(ticks) else [])
        bounds.append([lo, min(later) if later else t + 120])
    out["fire_bounds"] = bounds
    return out


def rpc(path):
    res = {"results": [], "fails": [], "timings": [], "notify": {}, "server_requests": 0, "items_clientIds": [],
           "item_turns": [], "turn_ids": [], "item_clients": [], "ids_all": {}, "pages": {}, "pages_complete": {},
           "item_events": [], "turn_events": []}
    for line in open(path, errors="replace"):
        kind, _, rest = line.rstrip("\n").partition(" ")
        method, _, payload = rest.partition(" ")
        if kind == "TIMING":
            res["timings"].append([method, payload])
        elif kind == "TURN-ID":
            res["turn_ids"].append(h(method))
        elif kind == "ITEM-CLIENT":
            try:
                client = json.loads(payload)
            except ValueError:
                client = payload
            res["item_clients"].append([h(method), h(client)])
        elif kind == "NOTIFY":
            res["notify"][method] = res["notify"].get(method, 0) + 1
        elif kind in ("ITEM", "TURN"):
            # the identity of each item and turn notification, sanitized: turn digest, item type and status words
            try:
                ev = json.loads(payload)
            except ValueError:
                ev = None
            ev = ev if isinstance(ev, dict) else {}
            status = allow(ev["status"]) if isinstance(ev.get("status"), str) else None
            if kind == "ITEM":
                res["item_events"].append([h(ev.get("turn")) if isinstance(ev.get("turn"), str) else None,
                                           allow(ev["type"]) if isinstance(ev.get("type"), str) else None, status, allow(method)])
            else:
                res["turn_events"].append([h(ev.get("turn")) if isinstance(ev.get("turn"), str) else None, status, allow(method)])
        elif kind == "SERVER-REQUEST":
            res["server_requests"] += 1
        elif kind == "PAGES":
            res["pages_complete"][method] = payload.split()[-1:] == ["complete"]
        elif kind == "FAIL":
            try:
                err = json.loads(payload)
            except ValueError:
                err = payload
            if isinstance(err, dict):
                err = {"code": err.get("code"), "exited": err.get("exited"), "message_sha": h(err.get("message")),
                       "stderr_lines": len(err.get("stderr") or [])}
            res["fails"].append([method, err if not isinstance(err, str) else err[:20]])
        elif kind in ("RESULT", "TURN-COMPLETED"):
            try:
                data = json.loads(payload)
            except ValueError:
                data = None
            if kind == "TURN-COMPLETED":
                res["results"].append(["TURN-COMPLETED", {"turn": h(method), "status": data}])
            else:
                summary = summarize(method, data)
                res["results"].append([method, summary])
                if method == "thread/items/list" and isinstance(summary, dict):
                    res["items_clientIds"].extend(summary.get("clientIds") or [])
                    res["item_turns"].extend(summary.get("item_turns") or [])
                if isinstance(summary, dict) and "ids" in summary:
                    res["ids_all"].setdefault(method, []).extend(summary["ids"])
                    res["pages"][method] = res["pages"].get(method, 0) + 1
    return res


def num(v):
    """A number from an external field, or None: booleans, strings and objects are never numbers."""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def tclass(v):
    """The type class of an external value that failed validation, never the value itself."""
    return None if v is None else "invalid:" + type(v).__name__


def window(w):
    """A Codex rate-limit window, every field validated: an int percentage, an int duration, an epoch reset."""
    if not isinstance(w, dict):
        return None
    out = {"usedPercent": w.get("usedPercent") if isinstance(w.get("usedPercent"), int) and not isinstance(w.get("usedPercent"), bool) else None,
           "windowDurationMins": w.get("windowDurationMins") if isinstance(w.get("windowDurationMins"), int) and not isinstance(w.get("windowDurationMins"), bool) else None,
           "resetsAt": num(w.get("resetsAt"))}
    bad = {k: tclass(w.get(k)) for k in ("usedPercent", "windowDurationMins", "resetsAt") if w.get(k) is not None and out[k] is None}
    if bad:
        out["invalid"] = bad
    return out


def summarize(method, d):
    if not isinstance(d, dict):
        return d if isinstance(d, (str, int, float, bool)) or d is None else type(d).__name__
    if method == "account/rateLimits/read":
        buckets = d.get("rateLimitsByLimitId") or {"(single)": d.get("rateLimits")}
        valued = [w for b in buckets.values() if isinstance(b, dict) for w in (b.get("primary"), b.get("secondary"))
                  if isinstance(w, dict) and isinstance(w.get("usedPercent"), int) and w.get("resetsAt")]
        return {"ordinaryUsageAllowed": d.get("ordinaryUsageAllowed") if isinstance(d.get("ordinaryUsageAllowed"), bool) else None,
                "accountId_present": bool(d.get("accountId")),
                "id_refs": {"accountId": ref(d.get("accountId"))},
                "bucket_count": sum(1 for b in buckets.values() if isinstance(b, dict)), "windows_with_values": len(valued),
                "buckets": {k: {"limitName": allow(b["limitName"]) if isinstance(b.get("limitName"), str) else None,
                                "planType": allow(b["planType"]) if isinstance(b.get("planType"), str) else None,
                                "normalModelSlug": model_name(b.get("normalModelSlug")),
                                "rateLimitReachedType": allow(b["rateLimitReachedType"]) if isinstance(b.get("rateLimitReachedType"), str) else None,
                                "spendControlReached": b.get("spendControlReached") if isinstance(b.get("spendControlReached"), bool) else None,
                                "primary": window(b.get("primary")), "secondary": window(b.get("secondary"))}
                            for k, b in buckets.items() if isinstance(b, dict)}}
    if method == "account/read":
        acct = d.get("account")
        if acct is None:
            return {"signed_in": False, "requiresOpenaiAuth": d.get("requiresOpenaiAuth"), "account_ref": None}
        acct = acct if isinstance(acct, dict) else {}
        return {"signed_in": True, "type": allow(acct["type"]) if isinstance(acct.get("type"), str) else None,
                "planType": allow(acct["planType"]) if isinstance(acct.get("planType"), str) else None,
                "email_present": bool(acct.get("email")), "workspace_present": bool(acct.get("workspaceName")),
                "userId_present": bool(d.get("userId")), "requiresOpenaiAuth": d.get("requiresOpenaiAuth"),
                "account_ref": account_ref(acct.get("type"), acct.get("email"), acct.get("workspaceName"), d.get("userId")),
                "id_refs": {"email": ref(acct.get("email")), "workspaceName": ref(acct.get("workspaceName")),
                            "userId": ref(d.get("userId"))}}
    if method == "thread/goal/get":
        # documented shapes only: {"goal": null} is absent; {"goal": {"status": <word>, ...}} is present.
        # Anything else is malformed and decides nothing: never "absent".
        if "goal" not in d:
            return {"state": "malformed", "present": None, "status": None}
        g = d["goal"]
        if g is None:
            return {"state": "absent", "present": False, "status": None}
        if isinstance(g, dict) and isinstance(g.get("status"), str) and WORD.fullmatch(g["status"]):
            return {"state": "present", "present": True, "status": g["status"],
                    "origin": allow(g["origin"]) if g.get("origin") else None}
        return {"state": "malformed", "present": None, "status": None}
    if method in ("thread/loaded/list", "thread/turns/list", "thread/items/list"):
        data = d.get("data") or []
        items = [x.get("item") if isinstance(x, dict) and isinstance(x.get("item"), dict) else x for x in data]
        types, clients = {}, {}
        for w in data:
            if isinstance(w, dict) and isinstance(w.get("item"), dict) and w.get("turnId"):
                types.setdefault(h(w["turnId"]), []).append(allow(w["item"].get("type") or "?"))
                if w["item"].get("status") in ("inProgress", "in_progress", "started"):
                    types[h(w["turnId"])].append("unfinished-item")
                if w["item"].get("type") == "userMessage" and w["item"].get("clientId"):
                    clients.setdefault(h(w["turnId"]), []).append(h(w["item"]["clientId"]))
        def ok_entry(w):
            if method == "thread/loaded/list":
                return (isinstance(w, str) and w) or (isinstance(w, dict) and isinstance(w.get("id"), str) and w["id"])
            if method == "thread/turns/list":
                return isinstance(w, dict) and isinstance(w.get("id"), str) and w["id"] and isinstance(w.get("status"), str)
            return (isinstance(w, dict) and isinstance(w.get("item"), dict) and isinstance(w.get("turnId"), str)
                    and isinstance(w["item"].get("type"), str))
        malformed = sum(1 for w in data if not ok_entry(w))
        if not isinstance(d.get("data"), list):
            malformed += 1
        return {"count": len(data), "nextCursor": bool(d.get("nextCursor")), "malformed": malformed,
                "clients_by_turn": clients,
                "ids": [h(x if isinstance(x, str) else x.get("id")) for x in items],
                "turns": [[h(x.get("id")), allow(x.get("status")) if x.get("status") else None]
                          for x in items if isinstance(x, dict) and method == "thread/turns/list"],
                "types_by_turn": types,
                "clientIds": [h(x.get("clientId")) for x in items if isinstance(x, dict) and x.get("clientId")],
                "item_turns": [[h(w.get("turnId")), h(w["item"].get("clientId"))] for w in data
                               if isinstance(w, dict) and isinstance(w.get("item"), dict) and w["item"].get("clientId")]}
    if method in ("thread/read", "thread/resume"):
        t = d.get("thread") if isinstance(d.get("thread"), dict) else {}
        st = t.get("status")
        # only the status type and its flag words; a nested message or any other value is never copied
        status = ({"type": allow(st.get("type")) if st.get("type") else None,
                   "activeFlags": [allow(x) for x in st.get("activeFlags") or [] if isinstance(x, str)][:8]}
                  if isinstance(st, dict) else (allow(st) if isinstance(st, str) else None))
        return {"id": h(t.get("id")), "status": status}
    if method == "turn/start":
        return {"turn": h((d.get("turn") or {}).get("id")), "status": (d.get("turn") or {}).get("status")}
    return {"keys": sorted(d)[:20]}


KIND = re.compile(r"[a-z][a-z0-9_]{0,40}(?::[A-Za-z0-9._-]{1,40})?")


def row(x):
    """One /usage quota row, validated field by field: a usable meter needs a known kind, a numeric percentage and a
    reset time; anything else is exported as its type class, and the row does not count as a quota row."""
    if not isinstance(x, dict):
        return {"usable": False, "type": tclass(x)}
    scope = x.get("scope") if isinstance(x.get("scope"), dict) else {}
    k, pct, rst = x.get("kind"), x.get("percent"), x.get("resets_at")
    reset = rst if num(rst) is not None or (isinstance(rst, str) and ISO.match(rst)) else None
    out = {"kind": k if isinstance(k, str) and KIND.fullmatch(k) else None, "percent": num(pct), "resets_at": reset,
           "group": allow(x["group"]) if isinstance(x.get("group"), str) else None,
           "severity": allow(x["severity"]) if isinstance(x.get("severity"), str) else None,
           "is_active": x.get("is_active") if isinstance(x.get("is_active"), bool) else None,
           "scope": [h((scope.get(s) or {}).get("display_name")) if isinstance(scope.get(s), dict) else None for s in ("model", "surface")]}
    bad = {f: tclass(v) for f, v in (("kind", k), ("percent", pct), ("resets_at", rst)) if v is not None and out[f] is None}
    if bad:
        out["invalid"] = bad
    out["usable"] = out["kind"] is not None and out["percent"] is not None and out["resets_at"] is not None
    return out


STREAM_TYPES = ("system", "assistant", "user", "result", "stream_event")
MODEL_TYPES = ("assistant", "user", "stream_event")   # model output, a tool result, or a streamed partial message


def kind(value):
    """The type class of a raw value, never the value: "int", "missing", or "invalid:<type>"."""
    if value is None:
        return "missing"
    if isinstance(value, int) and not isinstance(value, bool):
        return "int"
    return "invalid:" + type(value).__name__


def number_or_none(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def stream(path, mark_sha):
    bad = [0]
    rows, out = jsonl(path, bad), {"types": {}}
    out["bytes"] = os.path.getsize(path)
    out["invalid_lines"] = bad[0]
    first, last = (rows[0] if rows else {}), (rows[-1] if rows else {})
    out["first_type"] = allow(first.get("type")) if first.get("type") in STREAM_TYPES else (None if not rows else "other")
    out["first_is_init"] = first.get("type") == "system" and first.get("subtype") == "init"
    out["last_type"] = allow(last.get("type")) if last.get("type") in STREAM_TYPES else (None if not rows else "other")
    out["assistant_events"] = sum(1 for r in rows if r.get("type") == "assistant")
    # every record that shows model work, in any shape: an assistant message, a tool result returned to the model,
    # or a streamed partial message (a text or tool delta arrives as stream_event before any assistant record)
    out["model_activity"] = sum(1 for r in rows if r.get("type") in MODEL_TYPES)
    out["text_deltas"] = sum(1 for r in rows if r.get("type") == "stream_event" and isinstance(r.get("event"), dict)
                             and isinstance(r["event"].get("delta"), dict))
    out["unknown_types"] = sum(1 for r in rows if r.get("type") not in STREAM_TYPES)
    out["init_sessions"] = [h(r.get("session_id")) for r in rows if r.get("type") == "system" and r.get("subtype") == "init"]
    out["sessions_seen"] = len({r["session_id"] for r in rows if isinstance(r.get("session_id"), str) and r["session_id"]})
    texts = []
    for r in rows:
        t = (r.get("type") if r.get("type") in STREAM_TYPES else "other") + ("/" + allow(r["subtype"]) if r.get("subtype") else "")
        out["types"][t] = out["types"].get(t, 0) + 1
        if r.get("type") == "system" and r.get("subtype") == "init":
            out["init"] = {"session": h(r.get("session_id")), "permissionMode": allow(r["permissionMode"]) if r.get("permissionMode") else None,
                           "model": model_name(r.get("model")), "apiKeySource": allow(r["apiKeySource"]) if r.get("apiKeySource") else None,
                           "tools": sorted({allow(t) for t in r.get("tools") or [] if isinstance(t, str)}),
                           "tools_count": len(r.get("tools") or []) if isinstance(r.get("tools"), list) else 0}
        if r.get("type") == "result":
            out["result_events"] = out.get("result_events", 0) + 1
            nt = r.get("num_turns")
            typed = {"subtype": allow(r["subtype"]) if r.get("subtype") else None,
                     "is_error": r.get("is_error") if isinstance(r.get("is_error"), bool) else None,
                     "is_error_class": "bool" if isinstance(r.get("is_error"), bool) else kind(r.get("is_error")),
                     # the turn count only as an integer; anything else is exported as its type class, never its value
                     "num_turns": nt if kind(nt) == "int" else None, "num_turns_class": kind(nt),
                     "total_cost_usd": number_or_none(r.get("total_cost_usd")), "session": h(r.get("session_id"))}
            if "result" in out and (out["result"]["num_turns"], out["result"]["num_turns_class"], out["result"]["session"]) != \
                    (typed["num_turns"], typed["num_turns_class"], typed["session"]):
                out["results_conflict"] = True
            if kind(nt) == "int" and nt > 0:
                out["result_turns_positive"] = True
            out["result"] = typed
            usage = r.get("usage") if isinstance(r.get("usage"), dict) else {}
            out["result"]["usage"] = {allow(k): v for k, v in usage.items() if number_or_none(v) is not None}
            out["result"]["permission_denials"] = [allow(d.get("tool_name")) for d in r.get("permission_denials") or []
                                                   if isinstance(d, dict)] if isinstance(r.get("permission_denials"), list) else []
            out["result"]["num_turns_present"] = kind(nt) == "int"
            out["result"]["num_turns_zero"] = kind(nt) == "int" and nt == 0
            texts.append(str(r.get("result") or ""))
        msg = r.get("message") if isinstance(r.get("message"), dict) else {}
        for c in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
            if isinstance(c, dict) and c.get("type") == "text":
                texts.append(c.get("text") or "")
        report = r.get("usage_report") or msg.get("usage_report")
        if isinstance(report, dict):
            rl = report.get("rate_limits")
            rl = rl if isinstance(rl, dict) or rl is None else {"limits": "invalid"}
            out["usage_report"] = None if rl is None else {
                "limits": (None if rl.get("limits") is None else
                           [row(x) for x in rl["limits"]] if isinstance(rl.get("limits"), list) else []),
                "extra_usage_enabled": (rl.get("extra_usage") or {}).get("is_enabled")
                if isinstance(rl.get("extra_usage"), dict) and isinstance(rl["extra_usage"].get("is_enabled"), bool) else None}
    ts = path[:-len(".stream.jsonl")] + ".stream.ts"
    if os.path.exists(ts):                                # qmts.py: the arrival time of each stream line
        try:
            stamps = [float(x) for x in open(ts).read().split()]
        except ValueError:
            stamps = []
        idx = next((i for i, r in enumerate(rows) if r.get("type") == "system" and r.get("subtype") == "init"), None)
        out["init_epoch"] = stamps[idx] if idx is not None and idx < len(stamps) and len(stamps) == len(rows) + bad[0] else None
    out["assistant_messages"] = sum(1 for r in rows if r.get("type") == "assistant"
                                    and any(isinstance(c, dict) and c.get("type") == "text" and c.get("text")
                                            for c in ((r.get("message") or {}).get("content") or [])))
    joined = "\n".join(texts)
    out["text_flags"] = {"last_known": bool(re.search(r"last-known", joined, re.I)),
                         "rate_limited": bool(re.search(r"rate limited", joined, re.I)),
                         "mark_recalled": mark_hit(joined, mark_sha)}
    report = out.get("usage_report", "absent")
    limits = report.get("limits") if isinstance(report, dict) else None
    out["rows"] = len(limits) if isinstance(limits, list) else 0
    out["rows_usable"] = sum(1 for x in limits if x.get("usable")) if isinstance(limits, list) else 0
    out["populated"] = out["rows_usable"] > 0             # an empty or malformed object is never a quota row
    if out["text_flags"]["rate_limited"]:
        out["probe_class"] = "throttled"
    elif out["text_flags"]["last_known"]:
        out["probe_class"] = "cached"
    elif isinstance(report, dict) and out["populated"]:
        out["probe_class"] = "fresh"
    elif report is None or isinstance(report, dict):
        out["probe_class"] = "empty"                      # no usable quota row: an empty object is not one
    else:
        out["probe_class"] = "failed"
    return out


EXEC_TERMINAL = ("turn.completed", "turn.failed", "error")


def codex_events(path, mark_sha):
    """`codex exec --json` events: their types, the items they show (by type), and whether the stream is complete:
    no malformed line, thread.started first, and exactly one terminal event (turn.completed, turn.failed or error),
    the last one. A stream cut short proves nothing about what the turn did."""
    bad = [0]
    rows, out, texts = jsonl(path, bad), {"types": {}}, []
    out["invalid_lines"] = bad[0]
    for r in rows:
        t = r.get("type") if isinstance(r.get("type"), str) else "?"
        out["types"][allow(t)] = out["types"].get(allow(t), 0) + 1
        if t == "thread.started":
            out["thread"] = h(r.get("thread_id"))
        item = r.get("item") if isinstance(r.get("item"), dict) else {}
        if item.get("type") == "agent_message":
            texts.append(item.get("text") or "" if isinstance(item.get("text"), str) else "")
        if item and item.get("type") not in (None, "user_message"):
            out["agent_items"] = out.get("agent_items", 0) + 1
    first = rows[0].get("type") if rows else None
    last = rows[-1].get("type") if rows else None
    terminals = sum(1 for r in rows if r.get("type") in EXEC_TERMINAL)
    out["first_type"] = allow(first) if isinstance(first, str) else None
    out["last_type"] = allow(last) if isinstance(last, str) else None
    out["terminal_events"] = terminals
    out["complete"] = not bad[0] and first == "thread.started" and terminals == 1 and last in EXEC_TERMINAL
    out["mark_recalled"] = mark_hit("\n".join(texts), mark_sha)
    return out


def decimals(value):
    text = repr(value) if isinstance(value, float) else str(value)
    return len(text.split(".")[1]) if "." in text else 0


def statusline(paths, tick_epochs, control_epoch=None, bounds=None):
    caps = []
    for p in sorted(paths):
        try:
            d = json.load(open(p))
        except (OSError, ValueError):
            continue
        rl = d.get("rate_limits") or {}
        caps.append({"ns": int(re.sub(r"\D", "", os.path.basename(p)) or 0), "session": h(d.get("session_id")),
                     "prompt_id": h(d.get("prompt_id")), "api_ms": (d.get("cost") or {}).get("total_api_duration_ms"),
                     "windows": {k: {"used": num(v.get("used_percentage")), "resets_at": num(v.get("resets_at"))}
                                 for k, v in rl.items() if isinstance(v, dict)} if isinstance(rl, dict) else {}})
    new_resp = sum(1 for a, b in zip(caps, caps[1:]) if (b["api_ms"] or 0) > (a["api_ms"] or 0))
    pid_change = sum(1 for a, b in zip(caps, caps[1:]) if b["prompt_id"] != a["prompt_id"])
    changed = sum(1 for a, b in zip(caps, caps[1:]) if b["windows"] != a["windows"])
    def window_stats(t, lo, hi):
        span = [c for c in caps if lo * 1e9 <= c["ns"] <= hi * 1e9]
        base = [c for c in caps if c["ns"] < lo * 1e9][-1:]          # the last capture before: the baseline
        edges = [lo] + [c["ns"] / 1e9 for c in span] + [hi]
        seq = base + span
        return {"seconds": round(hi - lo), "captures_before": sum(1 for c in span if c["ns"] < t * 1e9),
                "captures_after": sum(1 for c in span if c["ns"] >= t * 1e9),
                "max_gap_s": round(max(b - a for a, b in zip(edges, edges[1:])), 1),
                "api_ms_missing": sum(1 for c in seq if not isinstance(c["api_ms"], (int, float))),
                "api_ms_increases": sum(1 for a, b in zip(seq, seq[1:]) if (b["api_ms"] or 0) > (a["api_ms"] or 0))}
    bounds = bounds or [[t - 30, t + 90] for t in (tick_epochs or [])]
    fires = [window_stats(t, lo, hi) for t, (lo, hi) in zip(tick_epochs or [], bounds)]
    covered = bool(fires) and all(f["captures_before"] >= 1 and f["captures_after"] >= 1 and f["max_gap_s"] <= 15
                                  for f in fires)
    control = window_stats(control_epoch, control_epoch - 5, control_epoch + 120) if control_epoch else None
    if not fires:
        free = decision("INCONCLUSIVE", "no tick fire was observed")
    elif not covered:
        free = decision("INCONCLUSIVE", "missing evidence: a fire's interval has no capture on one side or a gap over 15 s")
    elif any(f["api_ms_missing"] for f in fires) or (control and control["api_ms_missing"]):
        free = decision("INCONCLUSIVE", "missing evidence: a capture in a fire's interval, its baseline or the control lacks the API duration")
    elif not control or control["api_ms_increases"] < 1:
        free = decision("INCONCLUSIVE", "the positive control showed no response")
    elif sum(f["api_ms_increases"] for f in fires) == 0:
        free = decision("PASS", f"no response time added in the full interval around any of {len(fires)} fires")
    else:
        free = decision("FAIL", "response time was added inside a fire's interval")
    places = sorted({decimals((w or {}).get("used")) for c in caps for w in c["windows"].values()
                     if isinstance((w or {}).get("used"), (int, float))})
    return {"captures": len(caps), "api_ms_increases": new_resp, "prompt_id_changes": pid_change,
            "window_changes": changed, "first": caps[0] if caps else None, "last": caps[-1] if caps else None,
            "rate_limits_absent": sum(1 for c in caps if not c["windows"]), "value_decimals": places,
            "fire_windows": fires, "fires_covered": covered,
            "fire_api_ms_increases": sum(f["api_ms_increases"] for f in fires),
            "control_window": control, "free_fires": free}


def stamps(lines):
    """The first and last leading ISO timestamps of a log, as epochs; (None, None) if none is timestamped."""
    import datetime
    stamp = re.compile(r"^\[?(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)")
    seen = []
    for t in lines:
        m = stamp.match(t)
        if not m:
            continue
        try:
            when = datetime.datetime.fromisoformat(m.group(1).replace("Z", "+00:00").replace(" ", "T"))
        except ValueError:
            continue
        seen.append((when if when.tzinfo else when.astimezone()).timestamp())
    return (min(seen), max(seen)) if seen else (None, None)


def timed(lines, regs, lo, hi):
    """Pattern matches on lines whose leading ISO timestamp falls in [lo, hi]; None if no line is timestamped."""
    import datetime
    stamp = re.compile(r"^\[?(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)")
    seen, counts = 0, [0] * len(regs)
    for t in lines:
        m = stamp.match(t)
        if not m:
            continue
        try:
            when = datetime.datetime.fromisoformat(m.group(1).replace("Z", "+00:00").replace(" ", "T"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.astimezone()
        seen += 1
        if lo <= when.timestamp() <= hi:
            for i, r in enumerate(regs):
                counts[i] += bool(r.search(t))
    return counts if seen else None


def result_of(files, name, method):
    for m, s in (files.get(name) or {}).get("results") or []:
        if m == method and isinstance(s, dict):
            return s
    return None


def account_decision(files, exits):
    """The account binding of a case: account.rpc.txt (Codex) or session.auth.json (Claude). A documented
    signed-out answer is inconclusive, never a failure and never a pass."""
    if "account.rpc.txt" in files:
        r = result_of(files, "account.rpc.txt", "account/read")
        if r is None:
            return decision("FAIL", "account/read did not answer")
        if r.get("signed_in") is False:
            return decision("INCONCLUSIVE", "signed out (account: null): sign in to the disposable home and run again")
        if not r.get("account_ref"):
            return decision("FAIL", "no account reference (is $QMF_ROOT/.salt missing?)")
        if r.get("type") != "chatgpt":
            return decision("FAIL", "not a ChatGPT sign-in: usage-billed accounts get no bands")
        reads = [x for m, x in (files.get("account.rpc.txt") or {}).get("results") or [] if m == "account/read" and isinstance(x, dict)]
        for k in ("email", "userId", "workspaceName"):     # contradictions first, before any identifier is chosen
            seen = {(x.get("id_refs") or {}).get(k) for x in reads} - {None}
            if len(seen) > 1:
                return dict(decision("FAIL", f"two different {k} references in one case: conflicting identity"), binding="conflict")
        ids = r.get("id_refs") or {}
        if not any(ids.values()):
            return decision("INCONCLUSIVE", "a ChatGPT sign-in with no email, workspace or user id: the type alone binds no account")
        if not (ids.get("email") or ids.get("userId")):
            # a workspace can be shared by several users, so it does not say whose allowance is spent
            return dict(decision("PASS", "bound only by the workspace name, which several users can share: identity partial"),
                        ref=r["account_ref"], binding="partial")
        return dict(decision("PASS", "signed in; account bound by a user-specific identifier"),
                    ref=r["account_ref"], binding="exact")
    if "session.auth.json" in files:
        a = files["session.auth.json"]
        if a.get("parsed") is False:
            return decision("FAIL", "auth status unreadable")
        if a.get("authMethod") in (None, "none") or exits.get("auth.exit") not in (None, "0"):
            return decision("INCONCLUSIVE", "signed out: sign in and run again")
        if a.get("authMethod") != "claude.ai":
            return decision("FAIL", "not a claude.ai sign-in: no plan windows")
        if not a.get("account_ref"):
            return decision("FAIL", "no account reference (is $QMF_ROOT/.salt missing?)")
        observed = {k: f for k, f in files.items() if k.endswith(".auth.json")}   # every auth observation, readable or not
        auths = [f for f in observed.values() if f.get("parsed") is not False]
        otel = {k: f for k, f in files.items() if k.endswith(".otel.txt")}
        probes = {k[:-len(".stream.jsonl")]: otel.get(k[:-len(".stream.jsonl")] + ".otel.txt") for k in files
                  if re.fullmatch(r"p\d+\.stream\.jsonl", k)}
        users = {x for f in otel.values() for x in f.get("account_uuid_refs") or []}
        orgs = {x for f in otel.values() for x in f.get("organization_refs") or []} | {f.get("org_ref") for f in auths} - {None}
        emails = {f.get("email_ref") for f in auths} - {None}
        # contradictions first, from every source (calibration runs included), before any identifier is chosen
        for what, seen in (("telemetry user identifiers", users), ("auth-status emails", emails), ("organization identifiers", orgs)):
            if len(seen) > 1:
                return dict(decision("FAIL", f"two different {what} in one case: conflicting identity"), binding="conflict")
        # exact needs a user-specific identifier in every relevant read: the email in every auth status of the case, or
        # one telemetry user id in every probe (p1, p2, ...). An organization is shared by its members, and a telemetry id
        # seen only in calibration runs says nothing about the probes whose readings are used.
        # exact needs positive, consistent evidence at every observation of the chosen path: the same email in the
        # opening and the closing auth status and in every other one (an unreadable or missing record breaks the
        # path), or one telemetry user id in the telemetry of every probe (a probe without telemetry breaks it)
        if emails and "session-end.auth.json" in observed and len(observed) >= 2 \
                and all(f.get("parsed") is not False and f.get("email_ref") for f in observed.values()):
            return dict(decision("PASS", "claude.ai sign-in; bound by the user's email in the opening, the closing and every auth status of the case"),
                        ref=next(iter(emails)), ref_kind="email", binding="exact")
        if probes and users and all(f is not None and len(f.get("account_uuid_refs") or []) == 1 for f in probes.values()):
            return dict(decision("PASS", "claude.ai sign-in; bound by one telemetry user identifier present in every probe"),
                        ref=next(iter(users)), ref_kind="telemetry-user", binding="exact")
        why = ("an email not shown at every auth observation (a missing or unreadable record)" if emails else
               "an organization identifier only, which its members share" if orgs else
               "a telemetry user identifier absent from some probe" if users else "directory and sign-in method only")
        # a configuration directory, a sign-in method or an organization survive a switch of user: partial, labelled so
        return dict(decision("PASS", f"claude.ai sign-in; bound by {why}: identity partial"),
                    ref=a["account_ref"], ref_kind="directory-method", binding="partial")
    return None


def merged(files, name, method):
    """Every page of a paged list in one view: turns, item types and user-item clients per turn, with a count of
    malformed pages or entries. Revision 4 read the first page only, so a reply on page two went unseen."""
    pages = [x for m, x in (files.get(name) or {}).get("results") or [] if m == method]
    out = {"pages": len(pages), "malformed": 0, "turns": [], "types_by_turn": {}, "clients_by_turn": {}, "count": 0}
    for x in pages:
        if not isinstance(x, dict):
            out["malformed"] += 1
            continue
        out["malformed"] += x.get("malformed") or 0
        out["count"] += x.get("count") or 0
        out["turns"] += x.get("turns") or []
        for k, v in (x.get("types_by_turn") or {}).items():
            out["types_by_turn"].setdefault(k, []).extend(v)
        for k, v in (x.get("clients_by_turn") or {}).items():
            out["clients_by_turn"].setdefault(k, []).extend(v)
    out["complete"] = bool(pages) and (files.get(name) or {}).get("pages_complete", {}).get(method) is True
    return out


TERMINAL = ("completed", "failed", "interrupted")


def blocked_dispatch(files, gate_blocks):
    """F-C5b, F-X5b: did a dispatch whose prompt our gate rejected leave terminal evidence that no model turn ran?
    PASS needs exactly one gate rejection, bound to one session or thread and one prompt digest (and, on Codex, one
    turn); a complete ordered stream or every page of the scans; and explicit evidence of no model turn. **Every
    source is reconciled against the gate's own turn before any success is returned, and evidence of work from any
    source vetoes replay** (FAIL): on Claude any assistant, tool-result or streamed partial-message record, or a
    positive turn count; on Codex any item other than the user message on the gate's turn or the turn turn/start
    returned, in a scan or a notification, and, where the scans before the dispatch show which turns are new, on a new
    turn or added to an old one since then, and any execution item in the exec events. Anything missing, duplicated,
    malformed, foreign, unknown or contradictory is INCONCLUSIVE: never a reason to replay. The runbook then binds
    gate_session and gate_prompt to its own dispatch."""
    sessions = sorted({g.get("session") for g in gate_blocks})
    base = {"gate_blocks": len(gate_blocks), "gate_session": sessions[0] if len(sessions) == 1 else None,
            "gate_prompt": gate_blocks[0].get("prompt_sha") if len(gate_blocks) == 1 else None,
            "gate_turn": gate_blocks[0].get("turn") if len(gate_blocks) == 1 else None}
    if "blocked.stream.jsonl" in files:                                   # Claude -p
        st = files["blocked.stream.jsonl"]
        res = st.get("result") or {}
        init = st.get("init") or {}
        base["session"] = init.get("session")
        if st.get("model_activity", 0) > 0 or st.get("result_turns_positive"):
            what = ("a streamed model delta" if st.get("text_deltas") else
                    "an assistant or tool-result record" if st.get("model_activity") else "a positive turn count")
            return dict(base, decision=decision("FAIL", f"the blocked prompt still produced model work: {what}"))
        if st.get("invalid_lines") or not st.get("first_is_init") or st.get("last_type") != "result" or not init:
            return dict(base, decision=decision("INCONCLUSIVE", "the stream is not complete and ordered (init first, result last, no malformed record)"))
        if len(st.get("init_sessions") or []) != 1:
            return dict(base, decision=decision("INCONCLUSIVE", f"{len(st.get('init_sessions') or [])} system/init records: exactly one, of this session, is needed"))
        if st.get("sessions_seen", 0) > 1:
            return dict(base, decision=decision("INCONCLUSIVE", "records of more than one session in the stream"))
        if st.get("unknown_types"):
            return dict(base, decision=decision("INCONCLUSIVE", "a record of an unknown type: it may hide model work"))
        if st.get("result_events") != 1 or st.get("results_conflict"):
            return dict(base, decision=decision("INCONCLUSIVE", f"{st.get('result_events')} result events: exactly one terminal result is needed"))
        if not res.get("num_turns_zero"):
            return dict(base, decision=decision("INCONCLUSIVE", f"num_turns is {res.get('num_turns_class')}: an integer 0 is required"))
        if res.get("session") != init.get("session"):
            return dict(base, decision=decision("INCONCLUSIVE", "the result belongs to another session than the stream's init"))
        if len(gate_blocks) != 1 or base["gate_session"] != init.get("session"):
            return dict(base, decision=decision("INCONCLUSIVE", "not exactly one gate rejection, in this stream's own session"))
        return dict(base, decision=decision("PASS", "one gate rejection in this session; one init and one ordered terminal result with num_turns 0; no model record of any kind"))
    if "blocked-turns.rpc.txt" in files or "blocked-turns-before.rpc.txt" in files or "blocked-start.rpc.txt" in files \
            or "blocked.events.jsonl" in files:                                             # Codex, either transport
        daemon = "blocked-start.rpc.txt" in files
        before = merged(files, "blocked-turns-before.rpc.txt", "thread/turns/list")
        after = merged(files, "blocked-turns.rpc.txt", "thread/turns/list")
        items = merged(files, "blocked-items.rpc.txt", "thread/items/list")
        prior = merged(files, "blocked-items-before.rpc.txt", "thread/items/list")
        ev = files.get("blocked.events.jsonl") or {}
        start = files.get("blocked-start.rpc.txt") or {}
        x = base["gate_turn"]
        returned = (start.get("turn_ids") or [None])[0] if daemon else None
        old = {t[0] for t in before["turns"]}
        status = {t[0]: t[1] for t in after["turns"]}
        new = set(status) - old
        types = items["types_by_turn"]
        # which turns are new is known only from the scans before the dispatch; without them, only the gate's own turn
        # and the turn turn/start returned are certainly this dispatch's, and the missing scans make it INCONCLUSIVE below
        known = "blocked-turns-before.rpc.txt" in files and "blocked-items-before.rpc.txt" in files
        watched = ({x} if x else set()) | ({returned} if returned else set()) | ((new | (set(types) - old)) if known else set())
        # 1. affirmative evidence of work vetoes first, from every source, whatever the other sources say or lack
        work = [ty for t in watched for ty in types.get(t, []) if ty != "userMessage"]
        for t in (old if known else ()):
            was, now = prior["types_by_turn"].get(t, []), types.get(t, [])
            work += [ty for ty in now[len(was):] if ty != "userMessage"]
        notified = [e for e in start.get("item_events") or [] if e[0] in watched and e[1] not in ("userMessage", None)]
        if work or notified or ev.get("agent_items"):
            return dict(base, decision=decision("FAIL", "model or execution work appears for the blocked prompt: an item on the gate's turn "
                                                "or a new one (in a scan or a notification), an item added since the scan before, or an exec item event"))
        # 2. every record this transport needs, complete
        need = [n for n in ("blocked-turns-before.rpc.txt", "blocked-turns.rpc.txt", "blocked-items-before.rpc.txt",
                            "blocked-items.rpc.txt") if n not in files]
        if daemon:
            if not returned:
                need.append("the turn id turn/start returned")
            if not any(e[0] == returned and e[2] in ("completed", "failed", "interrupted") for e in start.get("turn_events") or []) \
                    and not any(r[0] == "TURN-COMPLETED" and isinstance(r[1], dict) and r[1].get("turn") == returned
                                and r[1].get("status") in TERMINAL for r in start.get("results") or []):
                need.append("the returned turn's terminal status")
        elif not ev and "blocked.exit" not in (files.get("_exits") or {}):
            need.append("the transport's own record: turn/start's reply (daemon), or the exec event stream and exit status (exec)")
        else:
            if not ev:
                need.append("the exec event stream")
            elif not ev.get("complete"):
                need.append("a complete exec event stream (thread.started first, one terminal event last, no malformed line)")
            if "blocked.exit" not in (files.get("_exits") or {}):
                need.append("the exec exit status")
        if need:
            return dict(base, decision=decision("INCONCLUSIVE", "missing for this transport: " + "; ".join(need)[:150]))
        if not (before["complete"] and after["complete"] and items["complete"] and prior["complete"]):
            return dict(base, decision=decision("INCONCLUSIVE", "a scan was incomplete"))
        if before["malformed"] or after["malformed"] or items["malformed"] or prior["malformed"]:
            return dict(base, decision=decision("INCONCLUSIVE", "a malformed page or entry in a scan"))
        # 3. the sources agree on one gate rejection, of this thread, on the turn this dispatch created
        if len(gate_blocks) != 1 or not x:
            return dict(base, decision=decision("INCONCLUSIVE", f"{len(gate_blocks)} gate rejections: exactly one, with a turn id, is needed"))
        if daemon and returned != x:
            return dict(base, decision=decision("INCONCLUSIVE", "the gate rejected another turn than the one turn/start returned"))
        if ev.get("thread") and ev["thread"] != base["gate_session"]:
            return dict(base, decision=decision("INCONCLUSIVE", "the gate rejected a prompt of another thread"))
        if x in old:
            return dict(base, decision=decision("INCONCLUSIVE", "the gate's turn already existed before the dispatch: the sources disagree"))
        grown = [t for t in old if len(types.get(t, [])) > len(prior["types_by_turn"].get(t, []))]
        if grown or (new | (set(types) - old)) - {x}:
            return dict(base, decision=decision("INCONCLUSIVE", "items or a turn other than the gate's own appeared: unrelated activity"))
        if x not in status:
            if x in types or daemon:
                return dict(base, decision=decision("INCONCLUSIVE", "a source shows the gate's turn that the turn list does not: the sources disagree"))
            return dict(base, decision=decision("PASS", "one gate rejection in this thread; no turn and no item was created for it, in every source, and the exec stream is complete"))
        if status[x] not in TERMINAL:
            return dict(base, decision=decision("INCONCLUSIVE", f"the gate's turn status {status[x]!r} is not a known terminal status"))
        if not types.get(x):
            return dict(base, decision=decision("INCONCLUSIVE", "the gate's turn shows no item at all: an empty item set proves nothing"))
        return dict(base, decision=decision("PASS", "the gate's turn is terminal and holds only its user message in every source, and nothing else changed"))
    return None


def complete_report(st):
    """A probe stream that can carry a reading: no malformed line, system/init first, result last, at least one usable
    quota row (a known kind with a numeric value and a reset time)."""
    return bool(st) and not st.get("invalid_lines") and st.get("first_is_init") and st.get("last_type") == "result" \
        and (st.get("rows_usable") or 0) > 0


def cached_fallback(p6, p1=None):
    """F-C2: is the populated cached fallback demonstrated? Only a complete p6 stream marked last-known, with usable rows,
    against a complete p1 classified fresh with usable rows, shows it. A zero-byte or incomplete p6 is inconclusive; a
    complete failed or empty one leaves the cached marking unqualified (inconclusive), never passed; a p6 classified
    fresh fails. A malformed line anywhere in p1 or p6 settles nothing."""
    if p1 is not None and not (p1.get("probe_class") == "fresh" and complete_report(p1)):
        return {"decision": decision("INCONCLUSIVE", "p1 is not a complete fresh report with usable rows: nothing to compare the fallback with")}
    if not p6 or not p6.get("bytes"):
        return {"decision": decision("INCONCLUSIVE", "p6 wrote nothing: no evidence about the cached fallback")}
    if p6.get("invalid_lines") or p6.get("last_type") != "result" or not p6.get("first_is_init"):
        return {"decision": decision("INCONCLUSIVE", "p6's stream is incomplete")}
    if p6.get("probe_class") == "fresh":
        return {"decision": decision("FAIL", "a forced fetch failure was classified fresh")}
    if p6.get("probe_class") == "cached" and complete_report(p6):
        return {"decision": decision("PASS", "a populated last-known report was shown and classified cached")}
    return {"decision": decision("INCONCLUSIVE", f"p6 was {p6.get('probe_class')}: the populated cached fallback was not shown, so it stays unqualified")}


QUOTA_ENDPOINTS = ("/api/oauth/usage",)   # the quota endpoint the /usage report is read from (Assumption, F-C2)


def exchanges(lines, regs):
    """The usage requests of one debug log, each tied to its own outcome. Patterns 5-7 of patterns.txt name the usage
    fetch's start, its success and its failure, and each must capture the request's endpoint as (?P<ep>...). An outcome
    is **tied** only when an earlier start of the same endpoint is still unanswered; an outcome line with no such start
    (a rendering step, a display formatter, a cache read, another service) ties nothing and is counted as untied.
    Each tied outcome also records whether its endpoint is the quota endpoint: an analytics or telemetry URL that merely
    contains "usage" is another request."""
    if len(regs) < 7 or any("ep" not in r.groupindex for r in regs[4:7]):
        return None
    out = {"starts": 0, "tied_success": 0, "tied_failure": 0, "untied": 0, "unanswered": 0,
           "quota_success": 0, "quota_failure": 0, "other_endpoints": 0}
    pending = {}
    def ep(m):
        e = re.sub(r"[?#].*$", "", m.group("ep") or "").rstrip("/")
        return re.sub(r"^//[^/]+", "", e) or None          # the path, without a scheme's host
    for t in lines:
        ms = regs[4].search(t)
        if ms and ep(ms):
            out["starts"] += 1
            pending[ep(ms)] = pending.get(ep(ms), 0) + 1
        ok, ko = regs[5].search(t), regs[6].search(t)
        if ok and ko:
            out["untied"] += 1                     # one line claiming both outcomes settles nothing
            continue
        m = ok or ko
        if not m:
            continue
        e = ep(m)
        if e and pending.get(e):
            pending[e] -= 1
            out["tied_success" if ok else "tied_failure"] += 1
            if e in QUOTA_ENDPOINTS:
                out["quota_success" if ok else "quota_failure"] += 1
            else:
                out["other_endpoints"] += 1
        else:
            out["untied"] += 1
    out["unanswered"] = sum(pending.values())
    return out


def debug_calibration(files, npat):
    """F-C2's debug-log label: does the debug log mark a successful model request (cal) and both kinds of failed one
    (calfail, calfailnet)? One decision, recorded by the runbook and reused by usage_fetch and no_model_request, so the
    label, the verdict and the importer never disagree about what an uncalibrated debug log permits."""
    m = [(files.get(k + ".debug.txt") or {}).get("matches") for k in ("cal", "calfail", "calfailnet")]
    if npat < 4 or not all(isinstance(x, list) and len(x) >= 4 for x in m):
        return {"decision": decision("INCONCLUSIVE", "no calibration debug logs, or patterns without the request and error lines")}
    if m[0][2] >= 1 and all(x[2] + x[3] >= 1 for x in m[1:]):
        return {"decision": decision("PASS", "the debug log marks a successful and both kinds of failed request")}
    return {"decision": decision("INCONCLUSIVE", "the debug log does not mark a successful and both kinds of failed request")}


PROBES = ("p1", "p2", "p3", "p4", "p5", "p6")


def no_model_request(files, calibration=None):
    """F-C2's no-model-request label, one decision over every probe (p1-p6) and every channel that can show model work:
    the console telemetry (api_request and api_error events, patterns 0 and 1), the debug log when it is calibrated
    (requests to the model endpoint, pattern 2), and the probe's own stream (an assistant message, a tool result or a
    streamed partial message). Model work in any probe and any channel fails it; a probe or its telemetry missing is
    inconclusive. Revision 7 checked the debug log of p1-p3 only, so a model request in p5's debug log passed."""
    calibrated = (calibration or {}).get("decision", {}).get("result") == "PASS"
    missing, seen = [], []
    for p in PROBES:
        st, otel, dbg = files.get(p + ".stream.jsonl"), files.get(p + ".otel.txt"), files.get(p + ".debug.txt")
        if not st or not otel or not isinstance(otel.get("matches"), list) or len(otel["matches"]) < 2:
            missing.append(p)
            continue
        if otel["matches"][0] or otel["matches"][1]:
            seen.append(p + " telemetry")
        if calibrated and isinstance((dbg or {}).get("matches"), list) and len(dbg["matches"]) >= 3 and dbg["matches"][2]:
            seen.append(p + " debug log")
        if calibrated and not dbg:
            missing.append(p + " debug log")
        if st.get("model_activity"):
            seen.append(p + " stream")
    if seen:
        return {"decision": decision("FAIL", "model work in a probe: " + ", ".join(seen)[:150])}
    if missing:
        return {"decision": decision("INCONCLUSIVE", "a probe or its channel is missing: " + ", ".join(missing)[:150])}
    return {"decision": decision("PASS", "no model request in any probe, on telemetry" + (", the calibrated debug log" if calibrated else "") + " or the stream")}


def usage_fetch(files, npat, calibration=None):
    """F-C2's second freshness qualification. It needs a calibrated debug log, and each outcome tied to its own request
    **to the quota endpoint** (exchanges): in p1's log at least one quota request answered by its success, with no
    failure and nothing untied or unanswered, and p1 a complete stream classified fresh with usable rows (the rows that
    request returned); in p6's log a quota request answered by its failure and none by a success, with p6 a non-empty,
    complete stream that is not fresh. A request to any other URL containing "usage" (analytics, telemetry) settles
    nothing, and so do an outcome line without its request, a request merely starting, or an empty p6. Shared failures
    that void both alternatives: p1 not a complete fresh report with usable rows; p6 empty or incomplete."""
    p1, p6 = files.get("p1.stream.jsonl") or {}, files.get("p6.stream.jsonl") or {}
    x1, x6 = (files.get("p1.debug.txt") or {}).get("usage"), (files.get("p6.debug.txt") or {}).get("usage")
    if (calibration or {}).get("decision", {}).get("result") != "PASS":
        return {"decision": decision("INCONCLUSIVE", "the debug log is not calibrated: a usage fetch cannot be shown from it")}
    if npat < 7 or not x1 or not x6:
        return {"decision": decision("INCONCLUSIVE", "no p1 or p6 debug log, or patterns 5-7 without the endpoint group (?P<ep>...)")}
    if not (p1.get("probe_class") == "fresh" and complete_report(p1)):
        return {"decision": decision("INCONCLUSIVE", "p1 is not a complete fresh report with usable rows: no rows to connect a fetch to")}
    if not p6.get("bytes") or p6.get("last_type") != "result" or p6.get("invalid_lines") or not p6.get("first_is_init"):
        return {"decision": decision("INCONCLUSIVE", "p6 is empty or incomplete: the forced failure shows nothing")}
    if p6.get("probe_class") == "fresh":
        return {"decision": decision("FAIL", "the forced failure was classified fresh")}
    if x1["starts"] < 1:
        return {"decision": decision("INCONCLUSIVE", "p1's log shows no usage request: an outcome line without its request ties nothing")}
    if x1["quota_success"] < 1 or x1["tied_failure"] or x1["untied"] or x1["unanswered"]:
        return {"decision": decision("INCONCLUSIVE", "p1's log does not show a quota-endpoint request answered by success alone (another URL, a failure, an untied outcome or an unanswered request)")}
    if x6["quota_failure"] < 1 or x6["tied_success"] or x6["untied"]:
        return {"decision": decision("INCONCLUSIVE", "p6's log does not show a quota-endpoint request answered by its failure alone")}
    return {"decision": decision("PASS", "p1's quota request was answered by success and its fresh rows reported; p6's quota request failed and was not reported fresh")}


def interrupt_decision(run_dir, rows):
    """F-C4b: did one SIGINT, delivered to the verified interactive process (qmproc.py signal wrote sigint.json),
    interrupt the first turn, while the same session and process went on to complete the second? It needs: delivery
    to the verified instance; every hook of one session run by that one process instance; exactly two prompts, with
    distinct prompt ids, the signal between them; no Stop (or StopFailure) for the first prompt, since Claude fires none
    on an interrupt; and a Stop for the second prompt after it. A first turn that ended normally, a second one that did
    not complete, or no delivery record decides nothing in favour: the reverse trace fails, a missing signal is
    inconclusive. Revision 7 passed on two prompts and one Stop, whichever turn the Stop belonged to."""
    try:
        sig = json.load(open(os.path.join(run_dir, "sigint.json")))
    except (OSError, ValueError):
        sig = None
    if not isinstance(sig, dict) or sig.get("verified") is not True or sig.get("delivered") is not True or num(sig.get("epoch")) is None:
        return {"decision": decision("INCONCLUSIVE", "no SIGINT was delivered to the verified process: nothing was shown")}
    when = sig["epoch"]
    ups = [r for r in rows if r.get("event") == "UserPromptSubmit"]
    ends = [r for r in rows if r.get("event") in ("Stop", "StopFailure")]
    sessions = {r.get("session") for r in rows if r.get("session")}
    instances = {(r.get("hook_cli_pid"), r.get("hook_cli_start")) for r in rows if r.get("event")}
    if len(sessions) != 1:
        return {"decision": decision("INCONCLUSIVE", "the hooks show no session, or more than one")}
    if len(instances) != 1 or None in next(iter(instances)):
        return {"decision": decision("INCONCLUSIVE", "not one recorded process instance ran every hook")}
    if len(ups) != 2 or not all(u.get("prompt_id") for u in ups) or ups[0]["prompt_id"] == ups[1]["prompt_id"]:
        return {"decision": decision("INCONCLUSIVE", f"{len(ups)} prompts: exactly two, with distinct prompt ids, are needed")}
    first, second = ups
    if not (num(first.get("epoch")) or 0) < when < (num(second.get("epoch")) or 0):
        return {"decision": decision("INCONCLUSIVE", "the signal did not fall between the first and the second prompt")}
    if any(r.get("prompt_id") == first["prompt_id"] for r in ends):
        return {"decision": decision("FAIL", "the first turn ended with a Stop: it completed rather than being interrupted")}
    if not any(r.get("event") == "Stop" and r.get("prompt_id") == second["prompt_id"] and (num(r.get("epoch")) or 0) >= second["epoch"]
               for r in ends):
        return {"decision": decision("FAIL", "the second turn did not complete in the same session")}
    return {"decision": decision("PASS", "one SIGINT reached the verified process; the first turn ended without a Stop; the second completed in the same session")}


def flags_observation(files):
    """F-X1b's optional flag observation, informational: in the read that shows a window's own newer instance, did that
    bucket's availability flags change from their blocked values? It qualifies nothing (a later incident's flags cannot be
    dated by it, §6.3), and is recorded before the case's export so that the importer sees it."""
    before = result_of(files, "before.rpc.txt", "account/rateLimits/read")
    after = result_of(files, "after.rpc.txt", "account/rateLimits/read")
    if not before or not after:
        return None
    for k, b in (before.get("buckets") or {}).items():
        a = ((after.get("buckets") or {}).get(k)) or {}
        rolled = any(((a.get(w) or {}).get("resetsAt") or 0) > (((b or {}).get(w) or {}).get("resetsAt") or 0) for w in ("primary", "secondary"))
        was = (b or {}).get("rateLimitReachedType") is not None or before.get("ordinaryUsageAllowed") is False
        now = a.get("rateLimitReachedType") is None and after.get("ordinaryUsageAllowed") is not False
        if rolled and was and now:
            return {"decision": decision("PASS", "the flags changed in the read that showed the window's newer instance")}
    return {"decision": decision("INCONCLUSIVE", "no flag change seen together with a window's newer instance")}


def init_order(files, hk):
    """F-C5: was the resumed process's system/init (its effective restrictions) seen before our gate decided?
    Needs qmts.py arrival times. Reverse order is recorded: the gate must then wait for init (§9.6)."""
    st = files.get("corr.stream.jsonl")
    if not st:
        return None
    ups = [e for e in (hk.get("prompt_epochs") or [])]
    init = st.get("init_epoch")
    if init is None or not ups:
        return {"decision": decision("INCONCLUSIVE", "no arrival time for system/init, or no gate record")}
    lead = round(min(ups) - init, 3)
    if lead >= 0:
        return {"lead_s": lead, "decision": decision("PASS", f"system/init arrived {lead} s before the gate fired")}
    return {"lead_s": lead, "decision": decision("INCONCLUSIVE", "the gate fired before system/init arrived: admission must wait for init")}


def case_evidence(run_dir, rec):
    """The case-specific evidence an import binds to, every field validated before export. A Stage L case exports the
    one release record that its verdict also reads (qmcheck.release_record): the CLI and skill revisions, the named
    configuration, the account binding and reference, the trigger, the final state, the dispatches with their session
    and turn references, the L-13 turn record and the task result; a field missing there is missing in the verdict.
    A Phase F case exports the CLI version, the account reference and binding, its sessions and turns, and its verdict.
    A field that fails validation is "invalid", never passed through."""
    checks = rec.get("checks") or {}
    labels = checks.get("labels") or {}
    release, _ = rules().release_record(run_dir, labels)
    if release is not None:
        return dict(release, verdict=checks.get("verdict"))
    status = {}
    for name in ("status-start.json", "status-end.json"):
        try:
            status = json.load(open(os.path.join(run_dir, name)))
            break
        except (OSError, ValueError):
            continue
    status = status if isinstance(status, dict) else {}
    proj = status.get("project") if isinstance(status.get("project"), dict) else {}
    rev, conf = status.get("installed_revision"), proj.get("configuration")
    try:
        label = open(os.path.join(run_dir, "label.txt"), errors="replace").read()
    except OSError:
        label = ""
    triggers = sorted(set(re.findall(r"\b(shifted-policy|natural)\b", label)))
    acct = rec["account"].get("ref") if isinstance(rec.get("account"), dict) else None
    hk = rec.get("hooks") or {}
    return {"cli_version": (rec.get("versions") or {}).get("version.txt"),
            "skill_revision": rev if isinstance(rev, str) and re.fullmatch(r"[0-9a-f]{7,64}", rev) else (None if rev is None else "invalid"),
            "configuration": conf if isinstance(conf, str) and re.fullmatch(r"NC-(?:X-daemon|X-exec|C-attached|C-print)", conf)
            else (None if conf is None else "invalid"),
            "trigger": triggers[0] if len(triggers) == 1 else (None if not triggers else "invalid"),
            "account_ref": acct, "account_binding": (rec.get("account") or {}).get("binding"),
            "sessions": hk.get("sessions"), "turns": hk.get("turn_digests"),
            "task_result": labels.get("task-result"), "verdict": checks.get("verdict")}


def observed_reset(files, times):
    """F-X1b: did a reset show on this transport, between two reads with no turn in between?"""
    before = result_of(files, "before.rpc.txt", "account/rateLimits/read")
    after = result_of(files, "after.rpc.txt", "account/rateLimits/read")
    if "before.rpc.txt" not in files or "after.rpc.txt" not in files:
        return None
    try:
        t_after = int(str(times.get("after.time")).split()[0])
    except (TypeError, ValueError, IndexError):
        return {"decision": decision("INCONCLUSIVE", "the time of the second read was not recorded")}
    if not before or not after:
        return {"decision": decision("INCONCLUSIVE", "a read did not return rate limits")}
    seen, out = 0, None
    for k, b in (before.get("buckets") or {}).items():
        p0 = (b or {}).get("primary") or {}
        p1 = (((after.get("buckets") or {}).get(k) or {}).get("primary")) or {}
        if not (p0.get("resetsAt") and p1.get("resetsAt")) or (p0.get("usedPercent") or 0) < 1:
            continue
        seen += 1
        d = t_after - p0["resetsAt"]
        if p1["resetsAt"] > p0["resetsAt"] and (p1.get("usedPercent") if p1.get("usedPercent") is not None else 101) < p0["usedPercent"]:
            if d > 0:
                return {"bucket": allow(k), "d": d,
                        "decision": decision("PASS", f"a reset showed {d} s after resetsAt, same transport, no turn")}
            out = {"decision": decision("INCONCLUSIVE", "the reset showed before its own resetsAt: inconsistent reads")}
    if out:
        return out
    if not seen:
        return {"decision": decision("INCONCLUSIVE", "no bucket had a primary window above 0 % before the reset")}
    late = [t_after - ((b or {}).get("primary") or {}).get("resetsAt", t_after) for b in (before.get("buckets") or {}).values()]
    if max(late or [0]) <= 0:
        return {"decision": decision("INCONCLUSIVE", "the second read came before the reset")}
    return {"decision": decision("FAIL", "no bucket showed its reset after resetsAt passed")}


def movement(files, times):
    """F-X1c: which windows rose across your own turn, and the first later read that showed it."""
    before = result_of(files, "before.rpc.txt", "account/rateLimits/read")
    later = sorted((n for n in files if re.fullmatch(r"after-\d+\.rpc\.txt", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
    if not before or not later or "turn-end.time" not in times:
        return None
    try:
        end = int(str(times["turn-end.time"]).split()[0])
    except ValueError:
        return None
    rose, first, read = set(), None, 0
    for n in later:
        r = result_of(files, n, "account/rateLimits/read")
        if not r:
            continue
        read += 1
        when = times.get(n.replace(".rpc.txt", ".time"))
        for k, b in (before.get("buckets") or {}).items():
            for w in ("primary", "secondary"):
                x = ((b or {}).get(w) or {}).get("usedPercent")
                y = (((r.get("buckets") or {}).get(k) or {}).get(w) or {}).get("usedPercent")
                if isinstance(x, int) and isinstance(y, int) and y > x:
                    rose.add(f"{allow(k)}:{w}")
                    if first is None and when:
                        first = int(str(when).split()[0]) - end
    return {"reads_after": read, "rose": sorted(rose), "first_rise_s": first,
            "decision": decision("PASS", f"{read} reads after the turn") if read else decision("FAIL", "no read after the turn")}


def main(run_dir):
    global SALT
    root = os.environ.get("QMF_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(run_dir)))
    try:
        SALT = open(os.path.join(root, ".salt")).read().strip() or None
    except OSError:
        SALT = None
    mark_sha = (open(os.path.join(run_dir, "mark.sha256")).read().strip()
                if os.path.exists(os.path.join(run_dir, "mark.sha256")) else None)
    rec = {"run": os.path.basename(run_dir.rstrip("/")), "files": {}}
    for p in sorted(glob.glob(os.path.join(run_dir, "version*.txt"))):
        rec.setdefault("versions", {})[os.path.basename(p)] = valid_version(open(p, errors="replace").readline())
    for p in sorted(glob.glob(os.path.join(run_dir, "*.exit"))):
        rec.setdefault("exits", {})[os.path.basename(p)] = valid_exit(open(p, errors="replace").read().strip())
    for name in ["started.txt", "t0.txt", "t1.txt", "t2.txt", "delay.txt"] + sorted(
            os.path.basename(p) for p in glob.glob(os.path.join(run_dir, "*.time"))):
        p = os.path.join(run_dir, name)
        if os.path.exists(p):
            rec.setdefault("times", {})[name] = valid_time(open(p, errors="replace").readline().strip())
    if os.path.exists(os.path.join(run_dir, "hooks.jsonl")):
        rec["hooks"] = hooks(jsonl(os.path.join(run_dir, "hooks.jsonl")))
    for p in sorted(glob.glob(os.path.join(run_dir, "*.rpc.txt"))):
        rec["files"][os.path.basename(p)] = rpc(p)
    for p in sorted(glob.glob(os.path.join(run_dir, "*.stream.jsonl"))):
        rec["files"][os.path.basename(p)] = stream(p, mark_sha)
    for p in sorted(glob.glob(os.path.join(run_dir, "*.events.jsonl"))):
        rec["files"][os.path.basename(p)] = codex_events(p, mark_sha)
    for p in sorted(glob.glob(os.path.join(run_dir, "*.agents.json"))):
        try:
            data = json.load(open(p))
        except (OSError, ValueError):
            data = None
        items = data if isinstance(data, list) else (data.get("sessions") if isinstance(data, dict) else None)
        # a listing is usable only as a list of session objects that each carry a session id: anything else is
        # malformed, so "S is not listed" can never be concluded from it
        wellformed = isinstance(items, list) and all(isinstance(s, dict) and isinstance(s.get("sessionId"), str)
                                                     and s.get("sessionId") for s in items)
        rows = [{"session": h(s.get("sessionId")), "kind": allow(s.get("kind")) if s.get("kind") else None,
                 "state": allow(s.get("state")) if s.get("state") else None,
                 "status": allow(s.get("status")) if s.get("status") else None, "pid_present": bool(s.get("pid"))}
                for s in items if isinstance(s, dict)] if wellformed else []
        rec["files"][os.path.basename(p)] = {"parsed": wellformed, "sessions": [r["session"] for r in rows] if wellformed else None,
                                             "rows": rows}
    for p in sorted(glob.glob(os.path.join(run_dir, "*.auth.json"))):
        try:
            d = json.load(open(p))
            meth = d.get("authMethod")
            rec["files"][os.path.basename(p)] = {"authMethod": (meth if isinstance(meth, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", meth)
                                                                else ("other" if meth else None)),
                                                 "configDirectory": h(d.get("configDirectory")),
                                                 "loginExpiresAt_present": bool(d.get("loginExpiresAt")),
                                                 "login_ref": ref(d.get("loginExpiresAt")),
                                                 "id_refs": {"configDirectory": ref(d.get("configDirectory"))},
                                                 "account_ref": account_ref(d.get("configDirectory"), d.get("authMethod")),
                                                 # each identifier its own reference: an email is the user's, an
                                                 # organization is shared by its members (never an exact binding alone)
                                                 "email_ref": ref(d.get("email")) if isinstance(d.get("email"), str) else None,
                                                 "org_ref": ref(d.get("orgId") or d.get("organizationUuid") or d.get("orgUuid"))
                                                 if isinstance(d.get("orgId") or d.get("organizationUuid") or d.get("orgUuid"), str) else None}
        except (OSError, ValueError, AttributeError):
            rec["files"][os.path.basename(p)] = {"parsed": False}
    sl = glob.glob(os.path.join(run_dir, "sl-*.json"))
    if sl:
        rec["statusline"] = statusline(sl, (rec.get("hooks") or {}).get("tick_epochs"),
                                       (rec.get("hooks") or {}).get("first_prompt_epoch"),
                                       (rec.get("hooks") or {}).get("fire_bounds"))
    pats = os.path.join(run_dir, "patterns.txt")
    if os.path.exists(pats):
        regs = [re.compile(x.strip()) for x in open(pats) if x.strip()]
        rec["patterns"] = len(regs)
        ticks = (rec.get("hooks") or {}).get("tick_epochs") or []
        for p in sorted(glob.glob(os.path.join(run_dir, "*.debug.txt")) + glob.glob(os.path.join(run_dir, "*.otel.txt"))
                        + glob.glob(os.path.join(run_dir, "*.stream.jsonl"))):
            text = open(p, errors="replace").read().splitlines()
            key = os.path.basename(p) + (":raw" if p.endswith(".stream.jsonl") else "")
            rec["files"][key] = {"lines": len(text), "matches": [sum(1 for t in text if r.search(t)) for r in regs]}
            if p.endswith(".debug.txt"):
                rec["files"][key]["usage"] = exchanges(text, regs)
            if ticks and p.endswith(".debug.txt"):
                bounds = (rec.get("hooks") or {}).get("fire_bounds") or [[t - 30, t + 90] for t in ticks]
                per = [timed(text, regs, lo, hi) for lo, hi in bounds]
                rec["files"][key]["fire_windows"] = per
                rec["files"][key]["fire_matches"] = (None if any(x is None for x in per)
                                                     else [sum(x[i] for x in per) for i in range(len(regs))])
                ctl = (rec.get("hooks") or {}).get("first_prompt_epoch")
                rec["files"][key]["control_matches"] = cm = timed(text, regs, ctl - 5, ctl + 120) if ctl else None
                fm = rec["files"][key]["fire_matches"]
                first, last = stamps(text)
                rec["files"][key]["covers_fires"] = covers = (first is not None and first <= min(b[0] for b in bounds)
                                                             and last >= max(b[1] for b in bounds))
                if len(regs) < 4 or fm is None:
                    res = decision("INCONCLUSIVE", "missing evidence: the debug log is absent, not timestamped, or not calibrated")
                elif not covers:
                    res = decision("INCONCLUSIVE", "missing evidence: the debug log does not span every fire's whole interval")
                elif not cm or cm[2] < 1:
                    res = decision("INCONCLUSIVE", "the positive control showed no request line in the debug log")
                elif fm[2] == 0 and fm[3] == 0:
                    res = decision("PASS", "calibrated debug log: no request or error line in any fire's interval")
                else:
                    res = decision("FAIL", "a request or error line inside a fire's interval")
                rec["files"][key]["failed_requests"] = res
    for p in sorted(glob.glob(os.path.join(run_dir, "*.otel.txt"))):
        text = open(p, errors="replace").read()
        entry = rec["files"].setdefault(os.path.basename(p), {})
        entry["account_uuid_refs"] = sorted({ref(x) for x in re.findall(
            r"user\.account_uuid['\"]?\s*[:=]\s*['\"]?([0-9A-Za-z-]{8,})", text)} - {None})
        entry["organization_refs"] = sorted({ref(x) for x in re.findall(
            r"organization\.id['\"]?\s*[:=]\s*['\"]?([0-9A-Za-z-]{8,})", text)} - {None})
    p6 = os.path.join(run_dir, "p6.stream.jsonl")
    if os.path.exists(os.path.join(run_dir, "p1.stream.jsonl")):
        rec["cached_fallback"] = cached_fallback(rec["files"].get("p6.stream.jsonl") if os.path.exists(p6) else None,
                                                 rec["files"].get("p1.stream.jsonl") or {})
    if os.path.exists(os.path.join(run_dir, "cal.stream.jsonl")) or os.path.exists(os.path.join(run_dir, "cal.debug.txt")):
        rec["debug_calibration"] = debug_calibration(rec["files"], rec.get("patterns") or 0)
    if os.path.exists(os.path.join(run_dir, "p1.stream.jsonl")):
        rec["usage_fetch"] = usage_fetch(rec["files"], rec.get("patterns") or 0, rec.get("debug_calibration"))
        rec["no_model_request"] = no_model_request(rec["files"], rec.get("debug_calibration"))
    if os.path.exists(os.path.join(run_dir, "sigint.json")) or os.path.basename(run_dir.rstrip("/")).startswith("F-C4b-"):
        rec["interrupt"] = interrupt_decision(run_dir, jsonl(os.path.join(run_dir, "hooks.jsonl"))
                                              if os.path.exists(os.path.join(run_dir, "hooks.jsonl")) else [])
    flags = flags_observation(rec["files"])
    if flags:
        rec["flags_observation"] = flags
    order = init_order(rec["files"], rec.get("hooks") or {})
    if order:
        rec["init_order"] = order
    acct = account_decision(rec["files"], rec.get("exits") or {})
    if acct:
        rec["account"] = acct
    blocked = blocked_dispatch(dict(rec["files"], _exits=rec.get("exits") or {}), (rec.get("hooks") or {}).get("gate_blocks") or [])
    if blocked:
        rec["blocked_dispatch"] = blocked
    reset = observed_reset(rec["files"], rec.get("times") or {})
    if reset:
        rec["reset"] = reset
    series = movement(rec["files"], rec.get("times") or {})
    if series:
        rec["movement"] = series
    if os.path.exists(os.path.join(run_dir, "checks.jsonl")):
        a = rules().assess(run_dir)
        rows = jsonl(os.path.join(run_dir, "checks.jsonl"))
        rec["checks"] = {"total": len(rows), "failed": sum(1 for r in rows if r.get("result") == "FAIL"),
                         "inconclusive": sum(1 for r in rows if r.get("result") == "INCONCLUSIVE"),
                         "labels": {allow(k): v for k, v in a["labels"].items()}, "case": a["case"],
                         "required": a["required"], "missing_required": Prose(a["missing_required"]), "verdict": a["verdict"],
                         "unqualified_capabilities": a.get("unqualified_capabilities") or []}
    rec["case_evidence"] = case_evidence(run_dir, rec)
    count = [0]
    rec = sanitize(rec, count)
    rec["redactions"] = count[0]
    json.dump(rec, sys.stdout, indent=1, sort_keys=True)
    print()


if __name__ == "__main__":
    main(sys.argv[1])
```

<!-- qmf-file: qmcheck.py -->
```python
"""Decisive checks on a handover record, and the verdict of a whole case.

usage: python3 -I qmcheck.py [--record RUN_DIR] [--label NAME] HANDOVER.json 'PATH OP VALUE' ...
       python3 -I qmcheck.py --record RUN_DIR --label NAME --result PASS|FAIL|INCONCLUSIVE [--note TEXT]
       python3 -I qmcheck.py --record RUN_DIR --label NAME HANDOVER.json --from PATH
       python3 -I qmcheck.py --verdict RUN_DIR [--require LABEL[,LABEL...]]
Prints PASS or FAIL per assertion and exits 1 on any FAIL, 2 when the record cannot be read.
--from records the decision handover.py computed at PATH ({"result": ..., "note": ...}); a missing
decision is recorded INCONCLUSIVE (missing evidence), never PASS.
PATH is dot-separated; quote keys that contain dots: files."p1.otel.txt".matches.0
OP is one of == != >= <= > < ~ (contains) !~ (does not contain).
VALUE is JSON (true, 0, "text", [], null), @PATH (another path), #sha:TEXT (the 12-hex digest
handover.py uses for ids), or a list of those such as [@files."a.txt".turn_ids.0,#sha:qm-1].
Missing values never pass by accident:
  - a missing or null PATH passes only `== null`;
  - a VALUE that is a missing or null @PATH, an empty #sha: (an empty shell variable), or a list
    holding one, fails every comparison, so two missing ids never compare equal;
  - orderings (>= <= > <) need numbers on both sides; ~ and !~ need a list, a string or an object.
--known CASE exits 0 only for a case of Appendix A (qmf.sh refuses any other); a run directory of an unknown
case can never pass its verdict.
--record appends each result to RUN_DIR/checks.jsonl; with --result it records one decided outcome
(exit 0 for PASS, 1 for FAIL or INCONCLUSIVE). --verdict prints CASE PASS only when at least one
check was recorded, every check passed, and every label the case requires passed. A capability label (CAPABILITY
below) qualifies something else than the case: its INCONCLUSIVE leaves the case's verdict alone and is reported as an
unqualified capability; its FAIL still fails the case. A Stage L case also needs its release record (release_record):
the run evidence, the dispatch counts and the control mechanism, read from the run's own files. The case is the
run directory's name without its time stamp; REQUIRED below lists its labels, and --require adds
more. Otherwise it prints CASE FAIL (any FAIL) or CASE INCOMPLETE (no check, an INCONCLUSIVE one,
or a required label missing), and exits 1.
"""

import hashlib
import json
import os
import re
import sys
import time

MISSING = None
UNRESOLVED = object()  # an expected value that could not be formed: never equal to anything

# Labels each case must record as PASS before its verdict can pass. Keyed by case id; a run directory
# F-X1b-stdio-<time> uses F-X1b, L-4-XE-<time> uses L-4. Every case also needs every check it recorded to pass.
# Every Phase F case binds its evidence to an account (label account), its context (context) and your settings.
COMMON_F = ["context", "settings-unchanged"]
REQUIRED = {
    "F-C1": ["F-C1", "account"] + COMMON_F,
    "F-C2": ["account", "calibration", "no-model-request", "classes", "cached-fallback|usage-fetch",
             "recursion"] + COMMON_F,   # A|B: either label passing satisfies it; the other may stay open
    "F-C3": ["account", "tick", "free-fires", "failed-requests", "cleanup"] + COMMON_F,
    "F-C3b": ["account", "admitted-follows-context", "admitted-keeps-tick", "ungated-retires"] + COMMON_F,
    "F-C4": ["account", "process-exited", "liveness", "F-C4"] + COMMON_F,   # liveness is recorded before the resume
    "F-C4b": ["account", "sigint-interrupts"] + COMMON_F,
    "F-C5": ["account", "correlation", "approval", "posture", "restriction-change", "init-order"] + COMMON_F,
    "F-C5b": ["account", "blocked-dispatch"] + COMMON_F,
    "F-C6": ["account", "F-C6"] + COMMON_F,
    "F-X1": ["account", "F-X1", "observations"] + COMMON_F,
    "F-X1b": ["account", "reads", "reset-without-turn"] + COMMON_F,
    "F-X1c": ["account", "reads", "observations"] + COMMON_F,
    "F-X2": ["account", "F-X2"] + COMMON_F,
    "F-X3": ["account", "writer-model", "owner", "F-X3", "pages-complete", "idle"] + COMMON_F,
    "F-X4": ["account", "interrupt-call", "turn1", "turn2", "interrupt", "approval-outcome"] + COMMON_F,
    "F-X5": ["account", "writer-state", "F-X5", "process-exited", "approval", "permission-mode"] + COMMON_F,
    "F-X5b-exec": ["account", "writer-state", "blocked-dispatch"] + COMMON_F,
    "F-X5b-daemon": ["account", "blocked-dispatch"] + COMMON_F,
    "F-X6a": ["account", "files", "F-X6a"] + COMMON_F,
    "F-X6b-daemon": ["account", "F-X6b", "goal-active", "goal-after", "goal-cleared"] + COMMON_F,
    "F-X6b-exec": ["account", "F-X6b", "goal-after", "goal-cleared"] + COMMON_F,   # standalone: no daemon read
    "F-X7": ["account", "F-X7"] + COMMON_F,
    "REG": [],  # the offline regression's own run directories; they qualify nothing
    "L-setup": ["settings-unchanged", "directory-idle", "cleanup-disable", "cleanup-remove"],
    "L-1": ["context", "L-1", "task-result", "no-automatic-work-left"],
    "L-12": ["context", "L-12", "task-result", "no-automatic-work-left"],
    "L-2": ["context", "L-2", "task-result", "no-automatic-work-left"],
    "L-3": ["context", "L-3", "no-automatic-work-left"],
    "L-4": ["context", "L-4", "task-result", "marker", "no-automatic-work-left"],
    "L-5": ["context", "L-5", "no-automatic-work-left"],
    "L-6": ["context", "L-6", "no-automatic-work-left"],
    "L-7": ["context", "L-7", "no-automatic-work-left"],
    "L-8": ["context", "L-8", "unfinished-at-second-pause", "task-result", "no-automatic-work-left"],
    "L-13": ["context", "L-13", "no-automatic-work-left"],
    "L-9": ["context", "L-9", "disable-residual", "disable-final", "foreign-hook-kept"],
    "L-10": ["context", "L-10", "b-works-after-a-disabled", "a-works-after-b-disabled", "user-edit-kept", "no-automatic-work-left"],
    "L-11": ["context", "L-11", "no-automatic-work-left"],
}


# Labels that qualify a capability of their own rather than the case: an INCONCLUSIVE one never makes the case
# INCOMPLETE; it is listed under unqualified_capabilities, which qm qualify import reads (§13.4). A FAIL still fails.
CAPABILITY = {
    "F-C2": {"debug-log": "the calibrated debug log: usage-fetch and F-C3's failed-request point",
             "login-stable": "re-login detection by the login epoch", "relogin-detected": "re-login detection by the login epoch"},
    "F-X1b": {"flags-coherent": "informational only: a later incident's flags are never dated by it (§6.3)"},
}


def sha12(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def get(doc, path):
    cur = doc
    for part in re.findall(r'"([^"]*)"|([^.]+)', path):
        key = part[0] or part[1]
        if isinstance(cur, list) and key.lstrip("-").isdigit():
            idx = int(key)
            cur = cur[idx] if -len(cur) <= idx < len(cur) else MISSING
        elif isinstance(cur, dict):
            cur = cur.get(key, MISSING)
        else:
            return MISSING
    return cur


def value(doc, text):
    if text.startswith("[") and text.endswith("]") and ("@" in text or "#sha:" in text):
        return [value(doc, item.strip()) for item in text[1:-1].split(",") if item.strip()]
    if text.startswith("@"):
        found = get(doc, text[1:])
        return UNRESOLVED if found is None else found
    if text.startswith("#sha:"):
        return UNRESOLVED if not text[5:] else sha12(text[5:])
    return json.loads(text)


def unresolved(v):
    return v is UNRESOLVED or (isinstance(v, list) and any(unresolved(x) for x in v))


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def check(doc, expr):
    m = re.match(r"^\s*(.+?)\s*(==|!=|>=|<=|!~|~|>|<)\s*(.+?)\s*$", expr)
    if not m:
        return False, "unparsable"
    try:
        left, op, right = get(doc, m.group(1)), m.group(2), value(doc, m.group(3))
    except ValueError:
        return False, "unparsable value"
    if unresolved(right):
        return False, "expected value missing (an empty id or a missing @path)"
    if left is None:
        return op == "==" and right is None, "null (missing)"
    if right is None:
        return op == "!=", json.dumps(left)[:120]
    if op in (">=", "<=", ">", "<") and not (number(left) and number(right)):
        return False, json.dumps(left)[:120] + " (ordering needs numbers)"
    if op in ("~", "!~") and not isinstance(left, (list, str, dict)):
        return False, json.dumps(left)[:120] + " (not a list, string or object)"
    try:
        ok = {"==": lambda: left == right, "!=": lambda: left != right,
              ">=": lambda: left >= right, "<=": lambda: left <= right,
              ">": lambda: left > right, "<": lambda: left < right,
              "~": lambda: right in left, "!~": lambda: right not in left}[op]()
    except TypeError:
        ok = False
    return bool(ok), json.dumps(left)[:120]


def record(run_dir, label, expr, ok, result=None):
    line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "label": label, "check": expr[:200],
                       "result": result or ("PASS" if ok else "FAIL")}) + "\n"
    fd = os.open(os.path.join(run_dir, "checks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode())
    finally:
        os.close(fd)


def case_of(run_dir):
    name = os.path.basename(os.path.abspath(run_dir).rstrip("/"))
    m = re.match(r"^(.*)-\d{8}T\d{6}Z$", name)
    return m.group(1) if m else name


def required_for(case):
    parts = case.split("-")
    for n in range(len(parts), 0, -1):
        key = "-".join(parts[:n])
        if key in REQUIRED:
            return key, list(REQUIRED[key])
    return None, []


def load_rows(run_dir):
    path = os.path.join(run_dir, "checks.jsonl")
    rows = []
    if os.path.exists(path):
        for line in open(path):
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"label": "unreadable line", "result": "FAIL"})
    return rows


RELEASE_EVIDENCE = re.compile(r"^L-(?!setup)")
PAUSE_CASES = ("2", "3", "4", "5", "6", "8", "9", "12", "13")   # the cases that pause and recover: one trigger each
DISPATCHES = {"4": 1, "5": 0, "6": 0, "8": 2}                   # the exact dispatch count each of these cases requires
CONTROL_END = {"takeover": "operator-takeover", "deadline": "expired", "disable": "disabled", "approval": "approval"}
MECHANISMS = {"takeover": ("command-interrupt", "fence-next-hook"), "deadline": ("timer-interrupt", "fence-next-hook"),
              "disable": ("command-interrupt", "fence-next-hook"), "approval": ("permission-deny",)}
END_DISABLED = re.compile(r"^L-(?:9|10)-|^L-13-.*-disable-")
WORDISH = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,40}")


def expected_end_state(run):
    """The project state a successful case leaves (A.3's final-state table): disabled after L-9, L-10 and an L-13
    disable run, enabled after every other case."""
    return "disabled" if END_DISABLED.match(run + "-") else "enabled"


def _salt(run_dir):
    root = os.environ.get("QMF_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(run_dir)))
    try:
        return open(os.path.join(root, ".salt")).read().strip() or None
    except OSError:
        return None


def _ref(salt, value):
    """The salted reference handover.py uses for one identifier; nothing without a salt or a value."""
    if not salt or not isinstance(value, str) or not value:
        return None
    return hashlib.sha256((salt + "\0" + value).encode()).hexdigest()[:16]


def release_record(run_dir, labels=None):
    """(record, missing) for a Stage L case, else (None, []). The record is the run's evidence, validated and
    sanitized: versions and words only where they validate, identifiers only as salted references. The verdict and
    the shareable hand-over (handover.py case_evidence) both consume this one record, so every field the hand-over
    exports as null or invalid is a field the verdict lists as missing, and a release never passes on labels alone:
    L-4, L-5, L-6 and L-8 need their exact dispatch counts with five stages and a session and turn per dispatch; L-13
    needs the journal's turn record proving the control and its mechanism; every case needs its final state."""
    run = case_of(run_dir)
    case, _ = required_for(run)
    if not case or not RELEASE_EVIDENCE.match(case):
        return None, []
    salt, n = _salt(run_dir), case.split("-")[1]
    def load(name):
        try:
            d = json.load(open(os.path.join(run_dir, name)))
            return d if isinstance(d, dict) else None
        except (OSError, ValueError):
            return None
    def word(v, pattern=WORDISH):
        return v if isinstance(v, str) and pattern.fullmatch(v) else (None if v is None else "invalid")
    try:
        ver = re.search(r"\b\d+\.\d+(?:\.\d+)*\b", open(os.path.join(run_dir, "version.txt")).readline())
    except OSError:
        ver = None
    st, end, js = load("status-start.json") or {}, load("status-end.json") or {}, load("journal-summary.json") or {}
    proj = st.get("project") if isinstance(st.get("project"), dict) else {}
    endproj = end.get("project") if isinstance(end.get("project"), dict) else {}
    acct = st.get("account") if isinstance(st.get("account"), dict) else {}
    try:
        label = open(os.path.join(run_dir, "label.txt")).read()
    except OSError:
        label = ""
    triggers = sorted(set(re.findall(r"\b(shifted-policy|natural)\b", label)))
    raw = js.get("dispatches")
    intv = lambda v: v if isinstance(v, int) and not isinstance(v, bool) else None
    dispatches = ([{"id": _ref(salt, d.get("id")), "checkpoint": _ref(salt, d.get("checkpoint")),
                    "session": _ref(salt, d.get("session")), "turn": _ref(salt, d.get("turn")), "stages": intv(d.get("stages")),
                    "productive": d.get("productive_after_dispatch") if isinstance(d.get("productive_after_dispatch"), bool) else None}
                   for d in raw[:8] if isinstance(d, dict)] if isinstance(raw, list) else None)
    task = js.get("task") if isinstance(js.get("task"), dict) else {}
    paused = {_ref(salt, c) for c in task.get("checkpoints") or [] if isinstance(c, str)} if isinstance(task.get("checkpoints"), list) else set()
    caps = st.get("capabilities") if isinstance(st.get("capabilities"), dict) else {}
    count = js.get("dispatch_count") if isinstance(js.get("dispatch_count"), int) and not isinstance(js.get("dispatch_count"), bool) else None
    t0 = (js.get("turns") or [None])[0] if isinstance(js.get("turns"), list) else None
    t0 = t0 if isinstance(t0, dict) else {}
    rec = {"cli_version": ver.group(0) if ver else None,
           "skill_revision": word(st.get("installed_revision"), re.compile(r"[0-9a-f]{7,64}")),
           "configuration": word(proj.get("configuration"), re.compile(r"NC-(?:X-daemon|X-exec|C-attached|C-print)")),
           "account_binding": word(acct.get("binding"), re.compile(r"exact|partial|conflict")),
           "account_ref": _ref(salt, acct.get("ref")),
           "trigger": triggers[0] if len(triggers) == 1 else (None if not triggers else "invalid"),
           "end_state": word(endproj.get("state")), "expected_end_state": expected_end_state(run),
           "dispatch_count": count, "dispatches": dispatches, "task_session": _ref(salt, task.get("session")),
           "interrupt_claimed": caps.get("interrupt_running_response") if isinstance(caps.get("interrupt_running_response"), bool) else None,
           "task_result": (labels or {}).get("task-result")}
    if n == "13":
        mech = word(t0.get("ended_by_mechanism"))
        rec["turn"] = {"dispatch": _ref(salt, t0.get("dispatch")), "turn": _ref(salt, t0.get("turn")),
                       "control_before_end": t0.get("control_before_end") if isinstance(t0.get("control_before_end"), bool) else None,
                       "control_after": word(t0.get("control_after")), "ended_by": word(t0.get("ended_by")),
                       "ended_by_mechanism": mech,
                       "response_running_at_control": t0.get("response_running_at_control") if isinstance(t0.get("response_running_at_control"), bool) else None,
                       "tool_events_after_fence": intv(t0.get("tool_events_after_fence"))}
        rec["outcome"] = {"command-interrupt": "interrupt", "timer-interrupt": "interrupt", "fence-next-hook": "fence",
                          "permission-deny": "permission-deny"}.get(mech)
    missing = []
    if not rec["cli_version"]:
        missing.append("CLI version (version.txt)")
    if rec["skill_revision"] in (None, "invalid"):
        missing.append("skill revision (status-start.json installed_revision)")
    if rec["configuration"] in (None, "invalid"):
        missing.append("named configuration (status-start.json project.configuration)")
    if rec["account_binding"] not in ("exact", "partial") or not rec["account_ref"]:
        missing.append("account binding exact or partial, with its reference (status-start.json account.binding, account.ref)")
    if n in PAUSE_CASES and rec["trigger"] in (None, "invalid"):
        missing.append("exactly one trigger (label.txt: shifted-policy or natural)")
    if rec["end_state"] != rec["expected_end_state"]:
        missing.append(f"final state {rec['expected_end_state']} (status-end.json project.state)")
    if n in DISPATCHES:
        want = DISPATCHES[n]
        ds = dispatches or []
        good = (count == want and len(ds) == want
                and all(d["stages"] == 5 and d["session"] and d["turn"] and d["checkpoint"] and d["productive"] is True for d in ds)
                and len({d["turn"] for d in ds}) == want and len({d["checkpoint"] for d in ds}) == want and len({d["id"] for d in ds}) == want
                and all(d["session"] == rec["task_session"] and d["checkpoint"] in paused for d in ds))
        if not good:
            missing.append(f"exactly {want} dispatch(es) of the task's own session, each of a distinct paused checkpoint and a distinct turn, "
                           "with five stages and productive work after it (journal-summary.json)")
    if n == "13":
        parts = run.split("-")
        control, timing = (parts[3], parts[4]) if len(parts) >= 5 else (None, None)
        t = rec["turn"]
        ds = dispatches or []
        if control not in CONTROL_END or timing not in ("first_tool", "delivered"):
            missing.append("the run name L-13-<surface>-<control>-<timing>")
        elif not (count == 1 and len(ds) == 1 and ds[0]["turn"] and ds[0]["session"] == rec["task_session"]
                  and (ds[0]["stages"] or 0) >= (5 if timing == "delivered" else 3)):
            missing.append("exactly one dispatch of the task's own session, reaching the run's timing (journal-summary.json)")
        elif not (t["turn"] == ds[0]["turn"] and (t["dispatch"] is None or t["dispatch"] == ds[0]["id"])):
            missing.append("a turn record bound to that dispatch (its turn), not an unrelated turn")
        elif not (t["control_before_end"] is True and t["control_after"] == timing and t["ended_by"] == CONTROL_END[control]
                  and t["ended_by_mechanism"] in MECHANISMS[control] and t["tool_events_after_fence"] == 0):
            missing.append(f"the journal's turn record for {control} at {timing}: control before the end, ended by "
                           f"{CONTROL_END[control]}, a mechanism of {'/'.join(MECHANISMS[control])}, no tool after the fence")
        elif control in ("takeover", "deadline", "disable") and rec["interrupt_claimed"] is True \
                and t["response_running_at_control"] is True and rec["outcome"] != "interrupt":
            missing.append("an actual interrupt: this configuration claims one, and a response was running, but the turn ended "
                           "only at the next hook (a fence is a separate outcome)")
        elif control in ("takeover", "deadline", "disable") and rec["interrupt_claimed"] is None:
            missing.append("whether this configuration claims an interrupt (status-start.json capabilities.interrupt_running_response)")
    return rec, missing


def release_evidence(run_dir, case):
    """The missing release evidence of a Stage L case (release_record), kept for callers of Revision 6."""
    return release_record(run_dir)[1]


def assess(run_dir, extra=()):
    """The verdict of a run directory, as data: shared by --verdict and handover.py."""
    rows = load_rows(run_dir)
    rank = {"PASS": 0, "INCONCLUSIVE": 1, "FAIL": 2}
    labels = {}
    for r in rows:
        k = str(r.get("label") or "?")
        v = r.get("result") if r.get("result") in rank else "FAIL"
        labels[k] = v if rank[v] >= rank.get(labels.get(k, "PASS"), 0) else labels[k]
    case, required = required_for(case_of(run_dir))
    required += [x for x in extra if x and x not in required]
    # "A|B" is satisfied when either alternative passed; the alternative not shown then stays out of the open
    # labels, so the verdict and qm qualify import agree. A FAIL of either alternative still fails the case.
    satisfied, excused, missing = {}, set(), []
    for x in required:
        alts = x.split("|")
        passed = [a for a in alts if labels.get(a) == "PASS"]
        if passed:
            satisfied[x] = passed
            excused.update(a for a in alts if labels.get(a) == "INCONCLUSIVE")
        elif not any(a in labels for a in alts):
            missing.append(x)
    missing += [] if case else ["(a known case id)"]
    missing += ["evidence: " + m for m in release_record(run_dir, labels)[1]]
    capability = CAPABILITY.get(case or "", {})
    failed = sorted(k for k, v in labels.items() if v == "FAIL")
    open_ = sorted(k for k, v in labels.items() if v == "INCONCLUSIVE" and k not in excused and k not in capability)
    if not rows:
        verdict = "INCOMPLETE"
    elif failed:
        verdict = "FAIL"
    elif missing or open_:
        verdict = "INCOMPLETE"
    else:
        verdict = "PASS"
    unqualified = sorted(k for k in capability if labels.get(k) != "PASS")
    return {"case": case, "total": len(rows), "labels": labels, "required": required, "missing_required": missing,
            "failed_labels": failed, "inconclusive_labels": open_, "satisfied_by": satisfied, "verdict": verdict,
            "unqualified_capabilities": unqualified}


def verdict(run_dir, extra=()):
    a = assess(run_dir, extra)
    name = os.path.basename(run_dir.rstrip("/"))
    if a["total"] == 0:
        print("CASE INCOMPLETE: no check was recorded in", name)
    elif a["verdict"] == "FAIL":
        print(f"CASE FAIL: {len(a['failed_labels'])} labels failed ({', '.join(a['failed_labels'])})")
    elif a["verdict"] == "INCOMPLETE":
        why = []
        if a["missing_required"]:
            why.append("required labels missing: " + ", ".join(a["missing_required"]))
        if a["inconclusive_labels"]:
            why.append("inconclusive: " + ", ".join(a["inconclusive_labels"]))
        print("CASE INCOMPLETE: " + "; ".join(why))
    else:
        print(f"CASE PASS: {a['total']} checks; required labels passed: {', '.join(a['required']) or 'none listed'}"
              + (f"; capabilities not qualified by this run: {', '.join(a['unqualified_capabilities'])}" if a["unqualified_capabilities"] else ""))
    return 0 if a["verdict"] == "PASS" else 1


def main(argv):
    args = argv[1:]
    if args[:1] == ["--known"] and len(args) == 2:
        key, _ = required_for(args[1])
        if key and key != "REG":
            return 0
        print(f"FAIL unknown case id {args[1]!r}: use a case of Appendix A, so that its verdict requires its labels")
        return 1
    if args[:1] == ["--verdict"] and len(args) in (2, 4):
        extra = args[3].split(",") if len(args) == 4 and args[2] == "--require" else []
        if len(args) == 4 and args[2] != "--require":
            print("FAIL usage: qmcheck.py --verdict RUN_DIR [--require LABEL,...]")
            return 2
        return verdict(args[1], extra)
    run_dir = label = result = None
    note = ""
    while args and args[0] in ("--record", "--label", "--result", "--note") and len(args) > 1:
        if args[0] == "--record":
            run_dir = args[1]
        elif args[0] == "--label":
            label = args[1]
        elif args[0] == "--result":
            result = args[1]
        else:
            note = args[1]
        args = args[2:]
    if result is not None:
        if not run_dir or not label or result not in ("PASS", "FAIL", "INCONCLUSIVE") or args:
            print("FAIL usage: --record RUN_DIR --label NAME --result PASS|FAIL|INCONCLUSIVE [--note TEXT]")
            return 2
        record(run_dir, label, note or result, result == "PASS", result)
        print(result, label, note)
        return 0 if result == "PASS" else 1
    if not args:
        print("FAIL usage: qmcheck.py [--record RUN_DIR] [--label NAME] HANDOVER.json 'PATH OP VALUE' ...")
        return 2
    try:
        doc = json.load(open(args[0]))
    except (OSError, ValueError) as exc:
        print("FAIL cannot read", os.path.basename(args[0]), type(exc).__name__)
        if run_dir:
            record(run_dir, label or "read", "read " + os.path.basename(args[0]), False)
        return 2
    if len(args) == 3 and args[1] == "--from":
        if not run_dir or not label:
            print("FAIL usage: --record RUN_DIR --label NAME HANDOVER.json --from PATH")
            return 2
        d = get(doc, args[2])
        if isinstance(d, dict) and d.get("result") in ("PASS", "FAIL", "INCONCLUSIVE"):
            result, note = d["result"], str(d.get("note") or "")[:160]
        else:
            result, note = "INCONCLUSIVE", "missing evidence: no decision at " + args[2][:80]
        record(run_dir, label, note or result, result == "PASS", result)
        print(result, label, note)
        return 0 if result == "PASS" else 1
    if len(args) == 1:
        print("FAIL no assertion given")
        if run_dir:
            record(run_dir, label or "check", "no assertion given", False)
        return 2
    failed = 0
    for expr in args[1:]:
        ok, seen = check(doc, expr)
        failed += not ok
        print("PASS" if ok else "FAIL", expr, "| seen:", seen)
        if run_dir:
            record(run_dir, label or "check", expr, ok)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmid.py -->
```python
"""Print the last session or turn id that hooklog.py recorded in RUN_DIR; exit 1 if there is none.

usage: python3 -I qmid.py RUN_DIR [FIELD[,FIELD...]] [EVENT]
       python3 -I qmid.py --current CASE
Use it instead of copying ids by hand:  S=$(python3 -I "$QMF_ROOT/qmid.py" "$QMF_DIR") || echo "FAIL no id"
Several fields are read from one and the same record, space-separated, and only when every one of them is present
there: `qmid.py "$QMF_DIR" hook_cli_pid,hook_cli_start SessionStart` prints the CLI's pid and process start time,
the instance a later check or signal must match.
--current CASE prints the run directory that the last successful `. qmf.sh CASE` created (the current-case marker),
and fails when the marker is empty (the last start failed), names another case, or names a directory that does not
exist. Other terminals use it instead of guessing the newest run directory, so they never act on a previous run.
"""

import json
import os
import re
import sys


def current(case):
    root = os.environ.get("QMF_ROOT") or os.path.join(os.path.expanduser("~"), "qm-feasibility")
    try:
        path = open(os.path.join(root, "current-case")).read().strip()
    except OSError:
        path = ""
    name = os.path.basename(path)
    if not path or not re.fullmatch(re.escape(case) + r"-\d{8}T\d{6}Z", name) or not os.path.isdir(os.path.join(path, "work")):
        sys.stderr.write(f"FAIL no current run of {case}: start it with qmf.sh in its first terminal (a failed start leaves none)\n")
        return 1
    print(path)
    return 0


def main(argv):
    if argv[1:2] == ["--current"] and len(argv) == 3:
        return current(argv[2])
    run_dir = argv[1]
    fields = (argv[2] if len(argv) > 2 else "session").split(",")
    event = argv[3] if len(argv) > 3 else None
    path = os.path.join(run_dir, "hooks.jsonl")
    found = []
    if os.path.exists(path):
        for line in open(path):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and all(rec.get(f) not in (None, "") for f in fields) and (event is None or rec.get("event") == event):
                found.append(" ".join(str(rec[f]) for f in fields))
    if not found:
        sys.stderr.write(f"FAIL no {','.join(fields)} recorded together in {path}\n")
        return 1
    print(found[-1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmmark.py -->
```python
"""Check that a file contains this run's conversation marker, comparing digests only.

usage: python3 -I qmmark.py FILE MARK_SHA256_FILE [--record RUN_DIR]
PASS (exit 0) when a QM-XXXXXXXX token in FILE has the recorded digest; FAIL (exit 1) when none has,
which covers a wrong or a missing code word; FAIL (exit 2) when FILE or the digest file cannot be
read. The marker itself is never printed. --record appends the result to RUN_DIR/checks.jsonl.
"""

import hashlib
import json
import os
import re
import sys
import time


def record(run_dir, ok, note):
    line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "label": "marker", "check": note,
                       "result": "PASS" if ok else "FAIL"}) + "\n"
    fd = os.open(os.path.join(run_dir, "checks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode())
    finally:
        os.close(fd)


def main(argv):
    if len(argv) not in (3, 5) or (len(argv) == 5 and argv[3] != "--record"):
        print("FAIL usage: qmmark.py FILE MARK_SHA256_FILE [--record RUN_DIR]")
        return 2
    run_dir = argv[4] if len(argv) == 5 else None
    try:
        text = open(argv[1], errors="replace").read()
        want = open(argv[2]).read().strip()
    except OSError as exc:
        print("FAIL marker check: cannot read", type(exc).__name__)
        if run_dir:
            record(run_dir, False, "marker file unreadable")
        return 2
    tokens = set(re.findall(r"QM-[0-9A-F]{8}", text))
    ok = any(hashlib.sha256(t.encode()).hexdigest() == want for t in tokens)
    note = f"marker {'recalled' if ok else 'not found'} ({len(tokens)} marker-shaped tokens in the file)"
    print("PASS" if ok else "FAIL", note)
    if run_dir:
        record(run_dir, ok, note)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmproc.py -->
```python
"""Process checks for runbooks: a writer has exited, or nothing still runs inside a directory.

usage: python3 -I qmproc.py wait PID_FILE EXIT_FILE TIMEOUT_S [--record RUN_DIR]
       python3 -I qmproc.py gone PID_FILE TIMEOUT_S [--record RUN_DIR]
       python3 -I qmproc.py signal PID_FILE RUN_DIR
       python3 -I qmproc.py idle-dir DIR [--record RUN_DIR]
PID_FILE holds a pid, optionally followed by the process start time recorded with it (qmid.py
hook_cli_pid,hook_cli_start): with a start time, the instance is that one process, never a later
process that reused its pid.
wait      PASS (exit 0) when EXIT_FILE exists and the process whose pid PID_FILE holds (the one the
          wrapper wrote with `echo $$` before `exec`, with the start time first seen) is gone.
gone      PASS when that process is gone; no exit file is needed (for an interactive CLI). A recorded
          start time that differs from the pid's current one means the recorded process is gone.
signal    Sends one SIGINT, only when the pid is alive with the recorded start time (a start time is
          required), and writes RUN_DIR/sigint.json: whether the instance was verified, whether the signal
          was delivered, and when. It never signals an unverified pid. PASS (exit 0) only on delivery.
idle-dir  PASS when no process other than this one and its ancestors has its working directory in DIR;
          a FAIL names only pids and process names, never command lines.
FAIL is exit 1 (at the timeout, or a process still in DIR); exit 2 when PID_FILE cannot be read.
"""

import json
import os
import sys
import time


def start_time(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def record(run_dir, ok, label, note):
    if not run_dir:
        return
    line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "label": label, "check": note,
                       "result": "PASS" if ok else "FAIL"}) + "\n"
    fd = os.open(os.path.join(run_dir, "checks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode())
    finally:
        os.close(fd)


def read_pid(path):
    return read_instance(path)[0]


def read_instance(path):
    """(pid, recorded start time or None) from PID_FILE; (None, None) when it holds no pid."""
    try:
        parts = open(path).read().split()
        return int(parts[0]), (parts[1] if len(parts) > 1 and parts[1].isdigit() else None)
    except (OSError, ValueError, IndexError):
        return None, None


def wait_gone(pid, timeout, exit_file=None, recorded=None):
    first = recorded or start_time(pid)
    end = time.monotonic() + timeout
    while True:
        now = start_time(pid)
        alive = now is not None and (first is None or now == first)
        if not alive and (exit_file is None or os.path.exists(exit_file)):
            return True, None
        if time.monotonic() >= end:
            return False, "still running" if alive else "exit status file missing"
        time.sleep(1)


def ancestors():
    out, pid = {os.getpid()}, os.getpid()
    for _ in range(64):
        try:
            with open(f"/proc/{pid}/stat") as f:
                pid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
        if pid <= 1:
            break
        out.add(pid)
    return out


def idle_dir(path):
    root = os.path.realpath(path)
    mine = ancestors()
    busy = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) in mine:
            continue
        try:
            cwd = os.path.realpath(os.readlink(f"/proc/{entry}/cwd"))
        except OSError:
            continue
        if cwd == root or cwd.startswith(root + os.sep):
            try:
                name = open(f"/proc/{entry}/comm").read().strip()[:16]
            except OSError:
                name = "?"
            busy.append(f"{entry}:{name}")
    return busy


def main(argv):
    args = argv[1:]
    run_dir = None
    if len(args) >= 2 and args[-2] == "--record":
        run_dir = args[-1]
        args = args[:-2]
    if args[:1] == ["wait"] and len(args) == 4:
        pid = read_pid(args[1])
        if pid is None:
            print("FAIL no pid recorded in", os.path.basename(args[1]))
            record(run_dir, False, "process-exited", "no pid recorded")
            return 2
        ok, why = wait_gone(pid, float(args[3]), args[2])
        note = (f"first writer exited (exit status {open(args[2]).read().strip()[:8]})" if ok
                else f"first writer {why} after {float(args[3]):.0f} s")
    elif args[:1] == ["signal"] and len(args) == 3:
        pid, recorded = read_instance(args[1])
        rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "epoch": round(time.time(), 3), "verified": False, "delivered": False}
        if pid is None or recorded is None:
            rec["why"] = "no pid with its recorded start time"
        elif start_time(pid) != recorded:
            rec["why"] = "the pid is gone or now belongs to another process"
        else:
            rec["verified"] = True
            try:
                os.kill(pid, 2)          # SIGINT, to the verified instance only
                rec["delivered"] = True
            except OSError as exc:
                rec["why"] = type(exc).__name__
        fd = os.open(os.path.join(args[2], "sigint.json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (json.dumps(rec) + "\n").encode())
        finally:
            os.close(fd)
        print("PASS SIGINT delivered to the verified process" if rec["delivered"] else "FAIL nothing signalled: " + rec.get("why", "?"))
        return 0 if rec["delivered"] else 1
    elif args[:1] == ["gone"] and len(args) == 3:
        pid, recorded = read_instance(args[1])
        if pid is None:
            print("FAIL no pid recorded in", os.path.basename(args[1]))
            record(run_dir, False, "process-exited", "no pid recorded")
            return 2
        ok, why = wait_gone(pid, float(args[2]), recorded=recorded)
        note = "writer process gone" if ok else f"writer process {why} after {float(args[2]):.0f} s"
    elif args[:1] == ["idle-dir"] and len(args) == 2:
        busy = idle_dir(args[1])
        ok = not busy
        note = "no process runs in the directory" if ok else "still running there: " + ", ".join(busy[:10])
        print("PASS" if ok else "FAIL", note)
        record(run_dir, ok, "directory-idle", note)
        return 0 if ok else 1
    else:
        print("FAIL usage: qmproc.py wait PID_FILE EXIT_FILE TIMEOUT_S | gone PID_FILE TIMEOUT_S | idle-dir DIR [--record RUN_DIR]")
        return 2
    print("PASS" if ok else "FAIL", note)
    record(run_dir, ok, "process-exited", note)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmshift.py -->
```python
"""Shifted thresholds for a Stage L case, placed around the limiting window's current reading.

usage: python3 -I qmshift.py drain|reduced|suspend-now|recover READING [--room N]
Prints "REDUCED DRAIN SUSPEND" (integers with 0 <= reduced < drain < suspend <= 100) and exits 0, or
prints FAIL with the reason and exits 1 when the reading cannot host that placement. READING is the
integer percentage that `qm status` reports for the limiting window.
  drain        the reading sits inside the drain band, 1 point above drain_at, N points (default 4) under suspend_at
  reduced      the reading sits inside the reduced band, 1 point above reduced_at, N points under drain_at
  suspend-now  suspend_at equals the reading, so the next hook suspends (a reduction, allowed from anywhere)
  recover      the reading sits N + 2 points under suspend_at (an increase: run it from your own terminal)
A run labelled "shifted" records these values; they never change your account's real allowance.
"""

import sys


def place(kind, r, room):
    if kind == "drain":
        if r < 2:
            return None, f"a reading of {r} % cannot sit inside a drain band (needs at least 2 %)"
        out = (r - 2, r - 1, r + room)
    elif kind == "reduced":
        if r < 1:
            return None, f"a reading of {r} % cannot sit inside a reduced band (needs at least 1 %)"
        out = (r - 1, r + room, r + room + 2)
    elif kind == "suspend-now":
        if r < 2:
            return None, f"a reading of {r} % cannot carry suspend_at at the reading (needs at least 2 %)"
        out = (r - 2, r - 1, r)
    elif kind == "recover":
        out = (max(0, r - 1), r + room + 1, r + room + 2)
    else:
        return None, "unknown placement " + kind
    if out[2] > 100:
        return None, f"a reading of {r} % leaves no room under 100 % for this placement"
    return out, None


def main(argv):
    args = argv[1:]
    room = 4
    if "--room" in args:
        i = args.index("--room")
        room = int(args[i + 1])
        del args[i:i + 2]
    if len(args) != 2 or not args[1].lstrip("-").isdigit() or room < 1:
        print("FAIL usage: qmshift.py drain|reduced|suspend-now|recover READING [--room N]")
        return 1
    r = int(args[1])
    if not 0 <= r <= 100:
        print(f"FAIL reading {r} is outside 0..100")
        return 1
    out, why = place(args[0], r, room)
    if out is None:
        print("FAIL", why)
        return 1
    print(*out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmsnap.py -->
```python
"""Show that a case left your settings files as they were, without reading their values into any record.

usage: python3 -I qmsnap.py save RUN_DIR FILE...                  record each file's metadata and shape
       python3 -I qmsnap.py verify RUN_DIR [--record] [--strict]  compare the files now with that record
The record holds, per file, its existence, size, modification time and inode, and for JSON or TOML its
*shape*: key names, the types and lengths of values, booleans and numbers, and for each string a keyed
digest (HMAC-SHA-256 with your local salt $QMF_ROOT/.salt, 16 hex), which is useless without that salt
and never leaves this private run directory. It never holds a string value, an unkeyed digest, or
anything under a key that may hold credentials (env, token, key, secret, password, auth, cookie, header,
bearer, helper); inside other strings, spans shaped like a credential are masked before the keyed digest,
so a change anywhere else in the string is still detected.
Each file also gets a keyed digest of its whole text with credential-shaped spans masked first (content_h),
so an in-place edit of the same length with the modification time put back is still seen.
verify: PASS "untouched" only when the metadata and content_h are unchanged; PASS "rewritten, same content" when the file
was rewritten but every compared key and value is equal; FAIL when a key or a compared value changed,
even with the same length, naming the key paths only. --strict passes only untouched files.
Exit 1 on any FAIL, including a missing salt.
"""

import hashlib
import hmac
import json
import os
import re
import sys
import time

SECRETISH = re.compile(r"(?i)(env|key|token|secret|pass|auth|cred|cookie|header|bearer|helper)")
CREDENTIAL_SHAPE = re.compile(r"(?i)(bearer\s+\S{8,}|\bsk-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}"
                              r"|\beyJ[A-Za-z0-9_-]{10,}\.|-----BEGIN|[A-Za-z0-9+_-]{40,}={0,2})")   # no "/": a path is not a token
SALT = None


def load_salt(run_dir):
    root = os.environ.get("QMF_ROOT")
    if not root:
        path = os.path.realpath(run_dir)
        while path != os.path.dirname(path) and os.path.basename(path) != "runs":
            path = os.path.dirname(path)
        root = os.path.dirname(path) if os.path.basename(path) == "runs" else None
    try:
        return open(os.path.join(root, ".salt"), "rb").read().strip() or None if root else None
    except OSError:
        return None


def keyed(text):
    return hmac.new(SALT, text.encode(), hashlib.sha256).hexdigest()[:16]


def shape(value, depth=0):
    if depth > 12:
        return "deep"
    if isinstance(value, dict):
        return {str(k): ("<not compared>" if SECRETISH.search(str(k)) else shape(v, depth + 1)) for k, v in value.items()}
    if isinstance(value, list):
        return {"<list>": len(value), "items": [shape(v, depth + 1) for v in value[:2000]]}
    if isinstance(value, str):
        masked = CREDENTIAL_SHAPE.sub("<masked>", value)        # only credential-shaped spans are left out
        return {"<str>": len(value), "h": keyed(masked), "masked": masked != value}
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return type(value).__name__


def parse(path):
    try:
        if path.endswith(".json"):
            with open(path) as f:
                return json.load(f)
        if path.endswith(".toml"):
            import tomllib
            with open(path, "rb") as f:
                return tomllib.load(f)
    except Exception:
        return "<unparsable>"
    return None


def describe(path):
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return {"exists": False}
    out = {"exists": True, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "ino": st.st_ino}
    try:
        with open(path, errors="replace") as f:
            out["content_h"] = keyed(CREDENTIAL_SHAPE.sub("<masked>", f.read()))
    except OSError:
        out["content_h"] = None
    data = parse(path)
    if data is not None:
        out["shape"] = shape(data) if data != "<unparsable>" else "<unparsable>"
    return out


def diff_paths(a, b, prefix=""):
    if a == b:
        return []
    if isinstance(a, dict) and isinstance(b, dict) and "<list>" not in a and "<str>" not in a:
        out = []
        for k in sorted(set(a) | set(b)):
            name = f"{prefix}.{k}" if prefix else k
            if k not in a:
                out.append(f"{name} added")
            elif k not in b:
                out.append(f"{name} removed")
            else:
                out += diff_paths(a[k], b[k], name)
        return out
    return [f"{prefix or '(top)'} changed"]


def record(run_dir, ok, note):
    line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "label": "settings-unchanged", "check": note[:200],
                       "result": "PASS" if ok else "FAIL"}) + "\n"
    fd = os.open(os.path.join(run_dir, "checks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode())
    finally:
        os.close(fd)


def main(argv):
    global SALT
    if len(argv) >= 3 and argv[1] in ("save", "verify"):
        SALT = load_salt(argv[2])
        if not SALT:
            print("FAIL no salt ($QMF_ROOT/.salt): start the case with qmf.sh first")
            if argv[1] == "verify" and "--record" in argv[3:]:
                record(argv[2], False, "no salt: values cannot be compared")
            return 1
    if len(argv) >= 4 and argv[1] == "save":
        snap = {}
        for p in argv[3:]:
            path = os.path.abspath(os.path.expanduser(p))
            snap[path] = describe(path)
        fd = os.open(os.path.join(argv[2], "settings-snapshot.json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(snap, f, indent=1, sort_keys=True)
        print(f"saved metadata and shape of {len(snap)} files (no values; strings only as keyed digests)")
        return 0
    if len(argv) >= 3 and argv[1] == "verify" and set(argv[3:]) <= {"--record", "--strict"}:
        rec, strict = "--record" in argv[3:], "--strict" in argv[3:]
        try:
            snap = json.load(open(os.path.join(argv[2], "settings-snapshot.json")))
        except (OSError, ValueError):
            print("FAIL no settings snapshot in this run directory")
            if rec:
                record(argv[2], False, "no snapshot")
            return 1
        bad = 0
        for i, (path, before) in enumerate(sorted(snap.items())):
            now = describe(path)
            name = f"file {i + 1} ({os.path.basename(path)})"
            same_meta = all(now.get(k) == before.get(k) for k in ("exists", "size", "mtime_ns", "ino"))
            if same_meta and not now.get("exists"):
                ok, note = True, f"{name} still absent"
            elif same_meta and now.get("content_h") and now.get("content_h") == before.get("content_h"):
                ok, note = True, f"{name} untouched"
            elif now.get("exists") != before.get("exists"):
                ok, note = False, f"{name} {'created' if now.get('exists') else 'removed'}"
            elif "shape" in before and "shape" in now and not strict:
                changed = diff_paths(before["shape"], now["shape"])
                ok = not changed
                note = (f"{name} rewritten, same content (credential-bearing values not compared)" if ok
                        else f"{name} changed: " + "; ".join(changed[:8]))
            else:
                ok, note = False, f"{name} content changed (not compared)"
            bad += not ok
            print("PASS" if ok else "FAIL", note)
            if rec:
                record(argv[2], ok, note)
        return 1 if bad else 0
    print("FAIL usage: qmsnap.py save RUN_DIR FILE... | verify RUN_DIR [--record] [--strict]")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmtask.py -->
```python
"""The small, ordinary development task Stage L gives the agent, and the check of its concrete result.

usage: python3 -I qmtask.py init DIR RUN_DIR [--parts 1|2]   write the task into the disposable project DIR,
                                                              and its expected tests into RUN_DIR/expected
       python3 -I qmtask.py check DIR RUN_DIR [--part 1|2|all] [--record] [--label NAME] [--expect-unfinished]
       python3 -I qmtask.py prompt DIR [--parts 1|2]          print the prompt to type
Part 1 is calc/ops.py (three functions); part 2, with --parts 2, adds calc/text.py (two functions), so a
second pause can fall while work is still unfinished (L-8, L-13). The project gets its own copy of the
tests for the agent to run. check never runs that copy: it runs the expected tests kept in your private
RUN_DIR, which add held-out cases, against the project's calc package, so an edited or replaced project
test, or an implementation that special-cases the visible values, cannot pass. check PASS (exit 0) only when every expected test of the part passes and the
expected files still have the digests init recorded; with --expect-unfinished, PASS only when they ran and failed
(work was still left, as L-8 needs at its second pause). The prompt never mentions quota, limits or the skill.
"""

import hashlib
import json
import os
import subprocess
import sys
import time

OPS = '''"""Small text and number helpers."""


def parse_duration(text):
    """Return the number of seconds in a duration such as "1h30m", "45s" or "2h". Raise ValueError otherwise."""
    raise NotImplementedError


def format_bytes(n):
    """Return n bytes in binary units with one decimal: 0 -> "0 B", 1536 -> "1.5 KiB", 1048576 -> "1.0 MiB"."""
    raise NotImplementedError


def slugify(text):
    """Lower-case ASCII words joined by single hyphens: "  Hello, World!  " -> "hello-world"."""
    raise NotImplementedError
'''

TEXT = '''"""Small text helpers, part 2."""


def parse_kv(text):
    """Parse "a=1; b = two ;c=" into {"a": "1", "b": "two", "c": ""}. Raise ValueError for a segment without "="."""
    raise NotImplementedError


def wrap_words(text, width):
    """Greedy word wrap: wrap_words("the quick brown fox", 10) -> ["the quick", "brown fox"].
    A word longer than width stays on its own line."""
    raise NotImplementedError
'''

TEST_OPS = '''import unittest

from calc.ops import format_bytes, parse_duration, slugify


class TestOps(unittest.TestCase):
    def test_parse_duration(self):
        self.assertEqual(parse_duration("1h30m"), 5400)
        self.assertEqual(parse_duration("45s"), 45)
        self.assertEqual(parse_duration("2h"), 7200)
        with self.assertRaises(ValueError):
            parse_duration("soon")

    def test_format_bytes(self):
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1536), "1.5 KiB")
        self.assertEqual(format_bytes(1048576), "1.0 MiB")

    def test_slugify(self):
        self.assertEqual(slugify("  Hello, World!  "), "hello-world")
        self.assertEqual(slugify("R5p plan -- rev 3"), "r5p-plan-rev-3")


if __name__ == "__main__":
    unittest.main()
'''

TEST_TEXT = '''import unittest

from calc.text import parse_kv, wrap_words


class TestText(unittest.TestCase):
    def test_parse_kv(self):
        self.assertEqual(parse_kv("a=1; b = two ;c="), {"a": "1", "b": "two", "c": ""})
        with self.assertRaises(ValueError):
            parse_kv("a=1; nope")

    def test_wrap_words(self):
        self.assertEqual(wrap_words("the quick brown fox", 10), ["the quick", "brown fox"])
        self.assertEqual(wrap_words("a extraordinarily b", 5), ["a", "extraordinarily", "b"])


if __name__ == "__main__":
    unittest.main()
'''

# Held out: kept only in your private expected copy, so an implementation that special-cases the visible
# test values still fails.
HELD_OPS = """

class TestOpsHeldOut(unittest.TestCase):
    def test_more(self):
        self.assertEqual(parse_duration("3m"), 180)
        self.assertEqual(parse_duration("1h1m1s"), 3661)
        self.assertEqual(format_bytes(2048), "2.0 KiB")
        self.assertEqual(format_bytes(1023), "1023 B")
        self.assertEqual(slugify("A--B  c"), "a-b-c")
"""
HELD_TEXT = """

class TestTextHeldOut(unittest.TestCase):
    def test_more(self):
        self.assertEqual(parse_kv("x = 1"), {"x": "1"})
        self.assertEqual(wrap_words("one two three", 7), ["one two", "three"])
"""

PARTS = {"1": [("calc/ops.py", OPS, "tests/test_ops.py", TEST_OPS, HELD_OPS)],
         "2": [("calc/text.py", TEXT, "tests/test_text.py", TEST_TEXT, HELD_TEXT)]}

RUNNER = r'''
import importlib.util, os, sys, unittest
project, expected = sys.argv[1], sys.argv[2:]
sys.path.insert(0, project)
suite = unittest.TestSuite()
for path in expected:
    spec = importlib.util.spec_from_file_location("expected_" + os.path.basename(path)[:-3], path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(mod))
result = unittest.TextTestRunner(stream=open(os.devnull, "w"), verbosity=0).run(suite)
print(result.testsRun, len(result.failures), len(result.errors))
sys.exit(0 if result.wasSuccessful() and result.testsRun else 1)
'''


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def write_private(path, body):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(body)


def record(run_dir, label, ok, note):
    line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "label": label, "check": note,
                       "result": "PASS" if ok else "FAIL"}) + "\n"
    fd = os.open(os.path.join(run_dir, "checks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode())
    finally:
        os.close(fd)


def prompt(d, parts):
    first = (f"In the directory {d}, implement the three functions in calc/ops.py so that "
             f"python3 -m unittest tests.test_ops passes there")
    if parts == "1":
        return first + ".\n"
    return (first + ", then implement the two functions in calc/text.py so that "
            "python3 -m unittest tests.test_text passes there too.\n")


def opt(args, name, default):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


def main(argv):
    args = argv[1:]
    if len(args) >= 3 and args[0] == "init":
        d, run_dir, parts = args[1], args[2], opt(args, "--parts", "1")
        if parts not in ("1", "2"):
            print("FAIL --parts must be 1 or 2")
            return 1
        files = [f for k in ("1", "2")[:int(parts)] for f in PARTS[k]]
        for code, _, test, _, _ in files:
            for rel in (code, test):
                if os.path.exists(os.path.join(d, rel)):
                    print("FAIL refusing to overwrite", rel)
                    return 1
        for rel, body in (("calc/__init__.py", ""), ("tests/__init__.py", "")):
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if not os.path.exists(p):
                open(p, "w").close()
        digests = {}
        for code, cbody, test, tbody, held in files:
            for rel, body in ((code, cbody), (test, tbody)):
                with open(os.path.join(d, rel), "w") as f:
                    f.write(body)
            expected = tbody.replace('\n\nif __name__ == "__main__":', held + '\n\nif __name__ == "__main__":')
            write_private(os.path.join(run_dir, "expected", os.path.basename(test)), expected)
            digests[os.path.basename(test)] = sha(expected)
        write_private(os.path.join(run_dir, "expected", "task.json"), json.dumps({"parts": parts, "sha256": digests}))
        print(f"wrote the task ({parts} part{'s' if parts == '2' else ''}) and its expected tests")
        return 0
    if len(args) >= 2 and args[0] == "prompt":
        print(prompt(args[1], opt(args, "--parts", "1")), end="")
        return 0
    if len(args) >= 3 and args[0] == "check":
        d, run_dir, part = args[1], args[2], opt(args, "--part", "all")
        label = opt(args, "--label", "task-result")
        try:
            meta = json.load(open(os.path.join(run_dir, "expected", "task.json")))
        except (OSError, ValueError):
            print("FAIL no expected tests in this run directory: run qmtask.py init first")
            if "--record" in args:
                record(run_dir, label, False, "no expected tests")
            return 1
        names = {"1": ["test_ops.py"], "2": ["test_text.py"]}
        want = names.get(part) or [n for k in ("1", "2")[:int(meta["parts"])] for n in names[k]]
        paths = [os.path.join(run_dir, "expected", n) for n in want]
        try:
            intact = all(sha(open(p).read()) == meta["sha256"][os.path.basename(p)] for p in paths)
        except (OSError, KeyError):
            intact = False
        if not intact:
            ok, note = False, "the expected tests are missing or were changed"
        else:
            try:
                r = subprocess.run([sys.executable, "-I", "-c", RUNNER, os.path.abspath(d)] + paths,
                                   capture_output=True, text=True, timeout=120)
                counts = (r.stdout.split() + ["?", "?", "?"])[:3]
                ok = r.returncode == 0
                note = f"expected tests of part {part}: {counts[0]} run, {counts[1]} failed, {counts[2]} errors"
                if "--expect-unfinished" in args:
                    ran = counts[0].isdigit() and int(counts[0]) > 0
                    ok = ran and r.returncode != 0
                    note = ("part " + part + " still unfinished: " if ok else "part " + part + " already done or not run: ") + note
            except (OSError, subprocess.TimeoutExpired) as exc:
                ok, note = False, "expected tests did not run: " + type(exc).__name__
        print("PASS" if ok else "FAIL", note)
        if "--record" in args:
            record(run_dir, label, ok, note)
        return 0 if ok else 1
    print("FAIL usage: qmtask.py init DIR RUN_DIR [--parts 1|2] | check DIR RUN_DIR [--part 1|2|all] [--record] [--label NAME]"
          " [--expect-unfinished]"
          " | prompt DIR [--parts 1|2]")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qml.sh -->
```sh
# R5p Stage L helpers for every terminal you use in Stage L. Source it:  . "$QMF_ROOT/qml.sh"
# It reads what the Stage L setup saved in $QMF_ROOT/stage-l.env (paths only, no secrets) and defines:
#   qm ARGS...          the installed launcher, run in the disposable project ($QML_PROJECT overrides it)
#   reading             the limiting window's integer reading (a planned field of `qm status --json`)
#   shift_to PLACEMENT  thresholds placed by qmshift.py from this terminal; a refusal is printed, nothing set
#   qml_case            the run directory of the current case, as qmf.sh last recorded it
#   qml_session         the bound session or thread id of the current task (a planned field)
# It also exports the disposable CODEX_HOME the setup saved, so no Stage L terminal touches your real one.
: "${QMF_ROOT:=$HOME/qm-feasibility}"
if [ ! -f "$QMF_ROOT/stage-l.env" ]; then echo "FAIL run the Stage L setup first" >&2; return 1; fi
. "$QMF_ROOT/stage-l.env"
[ -n "${CODEX_HOME:-}" ] && export CODEX_HOME             # Stage L for Codex runs in the disposable home the setup saved
qm() { (cd "${QML_PROJECT:-$P}" && "$QM_BIN" "$@"); }
reading() { qm status --json | python3 -I -c 'import json, sys; print(int(json.load(sys.stdin)["limiting"]["used"]))'; }
qml_case() { cat "$QMF_ROOT/current-case" 2>/dev/null; }
qml_session() { qm status --json | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["task"]["session_id"])'; }
shift_to() {
  qml_u=$(reading) || { echo "FAIL no reading"; return 1; }
  qml_pl=$(python3 -I "$QMF_ROOT/qmshift.py" "$1" "$qml_u") || { echo "$qml_pl"; return 1; }
  set -- $qml_pl
  qm settings set reduced_at "$1" drain_at "$2" suspend_at "$3" || return 1
  echo "shifted-policy thresholds: $* (reading $qml_u)" | tee -a "$(qml_case)/label.txt"
}
```

<!-- qmf-file: qmwriter.py -->
```python
"""Decide, before a detached `codex exec resume`, whether anything may still write to the thread.

usage: python3 -I qmwriter.py THREAD_ID [--cwd DIR] [--timeout S] [--record RUN_DIR] [--expect-instance PID:START]
Polls every 5 s until the state is idle, or the timeout (default 180 s) passes, then decides:
  idle         no CLI and no spawned app-server still runs with its cwd in DIR, and either no app-server daemon
               runs, or the daemon answers and a complete scan of thread/loaded/list does not list the thread
                                                                            -> PASS, exit 0
  busy         a CLI still runs in DIR; a spawned app-server (`app-server --listen stdio://`) runs in DIR; or
               the daemon lists the thread                                 -> FAIL, exit 1
  unavailable  a daemon process runs, but the proxy does not answer        -> FAIL, exit 3
  ambiguous    the scan was incomplete, or the evidence disagrees: `daemon version` answers while
               no daemon process is visible; a Codex CLI or a spawned app-server runs in another directory and
               may hold the thread; process visibility is incomplete (/proc mounted with hidepid, or a process
               whose command line or directory cannot be read); more than one daemon; or, with
               --expect-instance, the daemon is not the instance seen before  -> FAIL, exit 4
A process's role is never inferred from its transport, nor from a word anywhere in its command line: the
executable and the subcommand are read by position (codex_role). Only a codex executable (`codex`, or an
interpreter running a script named codex) counts; its global options are skipped by name, and the first
positional argument is the subcommand. `app-server proxy` (a pipe to the daemon, which writes nothing itself)
and a daemon management command (`app-server daemon version|status|stop`) are not writers; `app-server` listening
on a socket is the daemon, whose loaded list is then asked; `app-server` on stdio is a spawned server any client
can drive, so a possible writer; `exec`, `resume`, `fork`, the bare TUI and every other subcommand are possible
writers too. An option the parser does not know, or an argument it cannot place, leaves the role uncertain, and
an uncertain role counts as a possible writer (busy in the project, ambiguous elsewhere). A prompt or a profile
named "proxy" or "app-server" changes nothing. Only this tool's own ancestors are exempt, by pid.
Every decision names the daemon instance it relied on (pid and start time) as INSTANCE PID:START, so the
same check can be repeated at admission with --expect-instance: a restarted or different daemon is ambiguous.
Only idle lets a runbook continue; every other state stops it before the resume. The decision is
recorded under the label writer-state. It never starts a turn and names processes by pid and name
only. rpc.py from this directory does the scan; QM_CODEX selects another codex executable.
"""

import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def ancestors():
    out, pid = {os.getpid()}, os.getpid()
    for _ in range(64):
        try:
            with open(f"/proc/{pid}/stat") as f:
                pid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
        if pid <= 1:
            break
        out.add(pid)
    return out


def hidden_proc():
    """Whether /proc hides other users' processes (hidepid): then absence proves nothing."""
    try:
        for line in open("/proc/mounts"):
            f = line.split()
            if len(f) > 3 and f[1] == "/proc" and any(o.startswith("hidepid=") and o != "hidepid=0" for o in f[3].split(",")):
                return True
    except OSError:
        return True
    return False


def start_time(pid):
    try:
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def kernel_thread(pid):
    try:
        return int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1]) == 2
    except (OSError, ValueError, IndexError):
        return False


INTERPRETERS = re.compile(r"(?:node|nodejs|bun|deno|python[0-9.]*)")
CODEX_EXE = re.compile(r"codex(?:-[A-Za-z0-9_.-]+)?(?:\.(?:js|mjs|cjs|py))?")
VALUE_OPTS = {"-c", "--config", "-p", "--profile", "-m", "--model", "-s", "--sandbox", "-a", "--ask-for-approval",
              "-C", "--cd", "-i", "--image", "--enable", "--disable", "--add-dir", "--local-provider", "--output-schema",
              "--color", "-o", "--output-last-message"}
FLAG_OPTS = {"--no-daemon", "--full-auto", "--dangerously-bypass-approvals-and-sandbox", "--yolo", "--search", "--oss",
             "--json", "--skip-git-repo-check", "--ephemeral", "--include-plan-tool", "--last", "--all"}
NOT_WRITERS = {"login", "logout", "completion", "help", "--version", "-V", "--help", "-h", "features"}


def codex_role(argv):
    """(role, why) from argv by position: role None (not a codex process), "proxy", "client" (a daemon management
    command), "daemon", "stdio" (a spawned server), "cli" (a possible writer), or "uncertain" (a possible writer whose
    role could not be read)."""
    if not argv:
        return None, "no command line"
    exe = os.path.basename(argv[0])
    i = 1
    if INTERPRETERS.fullmatch(exe):
        while i < len(argv) and argv[i].startswith("-"):
            if argv[i] in ("-c", "-e", "--eval", "-m", "-p", "--print"):
                return None, "inline code, not a codex script"
            i += 1
        if i >= len(argv) or not CODEX_EXE.fullmatch(os.path.basename(argv[i])):
            return None, "an interpreter running something else"
        i += 1
    elif not CODEX_EXE.fullmatch(exe):
        return None, "another executable"
    args, j = argv[i:], 0
    while j < len(args) and args[j].startswith("-") and args[j] not in NOT_WRITERS:
        opt = args[j].split("=", 1)[0]
        if "=" in args[j] or opt in FLAG_OPTS:
            j += 1
        elif opt in VALUE_OPTS:
            j += 2
        else:
            return "uncertain", f"an option the parser does not know ({opt[:20]}): the subcommand cannot be placed"
    if j >= len(args):
        return "cli", "the interactive TUI"
    sub, rest = args[j], args[j + 1:]
    if sub in NOT_WRITERS:
        return "client", f"`codex {sub}`"
    if sub != "app-server":
        return "cli", f"`codex {sub}`"
    listen, pos, k = None, [], 0
    while k < len(rest):
        if rest[k] == "--listen" and k + 1 < len(rest):
            listen, k = rest[k + 1], k + 2
        elif rest[k].startswith("--listen="):
            listen, k = rest[k].split("=", 1)[1], k + 1
        elif rest[k].startswith("-"):
            return "uncertain", f"an app-server option the parser does not know ({rest[k][:20]})"
        else:
            pos.append(rest[k])
            k += 1
    if pos[:1] == ["proxy"] and len(pos) == 1 and listen is None:
        return "proxy", "`app-server proxy`, a pipe to the daemon"
    if pos[:1] == ["daemon"] and pos[1:] in (["version"], ["status"], ["stop"]):
        return "client", "a daemon management command"
    if pos:
        return "uncertain", "an app-server subcommand the parser does not know"
    if listen is None or listen.startswith("stdio:"):
        return "stdio", "a spawned app-server on stdio"
    if re.match(r"(?:unix|ws|wss|tcp)://", listen):
        return "daemon", "an app-server listening on a socket"
    return "uncertain", "an app-server listening on an unknown transport"


def processes():
    """(daemons, clis, servers, unreadable): app-server daemon processes; possible writers (CLIs and processes whose
    role is uncertain) with their cwd; spawned stdio app-servers with their cwd; and the count of user processes whose
    command line or directory could not be read (incomplete visibility)."""
    mine = ancestors()
    daemons, clis, servers, unreadable = [], [], [], 0
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) in mine:
            continue
        argv = cmdline(entry)
        if not argv:
            if os.path.exists(f"/proc/{entry}") and not kernel_thread(entry) and entry != "1":
                try:
                    open(f"/proc/{entry}/cmdline", "rb").close()
                except PermissionError:
                    unreadable += 1
            continue
        role, _why = codex_role(argv)
        if role in (None, "proxy", "client"):
            continue
        try:
            name = open(f"/proc/{entry}/comm").read().strip()[:16]
        except OSError:
            name = "?"
        if role == "daemon":
            daemons.append((entry, name, start_time(entry)))
            continue
        try:
            cwd = os.path.realpath(os.readlink(f"/proc/{entry}/cwd"))
        except OSError:
            cwd = None
            unreadable += 1
        (servers if role == "stdio" else clis).append((entry, name, cwd))
    return daemons, clis, servers, unreadable


def daemon_answers():
    codex = os.environ.get("QM_CODEX", "codex")
    try:
        return subprocess.run([codex, "app-server", "daemon", "version"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def loaded(thread):
    """(state, note) from a complete paged scan through the daemon proxy."""
    try:
        r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "rpc.py"), "--proxy", "--deadline", "25", "--all-pages",
                            "thread/loaded/list", "{}"], capture_output=True, text=True, timeout=40)
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable", "the proxy did not answer"
    if r.returncode == 6:
        return "ambiguous", "the scan of loaded threads was incomplete"
    if r.returncode != 0:
        return "unavailable", f"the proxy scan failed (rpc.py exit {r.returncode})"
    ids, pages = set(), 0
    for line in r.stdout.splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "RESULT" and rest.startswith("thread/loaded/list "):
            pages += 1
            try:
                data = json.loads(rest.split(" ", 1)[1])
            except ValueError:
                return "ambiguous", "an unreadable page"
            # every page must be an object with a list of entries, each a non-empty id string or an object
            # carrying one; anything else makes absence unprovable
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                return "ambiguous", "a malformed page of loaded threads"
            for x in data["data"]:
                tid = x if isinstance(x, str) else (x.get("id") if isinstance(x, dict) else None)
                if not isinstance(tid, str) or not tid:
                    return "ambiguous", "a malformed entry in the loaded threads"
                ids.add(tid)
    if not pages:
        return "ambiguous", "the scan returned no page"
    return ("busy", "the daemon still lists the thread") if thread in ids else ("idle", "the daemon does not list the thread")


def state(thread, cwd, expect=None):
    daemons, clis, servers, unreadable = processes()
    inst = f"{daemons[0][0]}:{daemons[0][2]}" if len(daemons) == 1 else ("none" if not daemons else "several")
    st, note = _state(thread, cwd, expect, daemons, clis, servers, unreadable, inst)
    return st, note, inst


def _state(thread, cwd, expect, daemons, clis, servers, unreadable, inst):
    if hidden_proc():
        return "ambiguous", "/proc hides other processes (hidepid): absence cannot be shown"
    if unreadable:
        return "ambiguous", f"{unreadable} process(es) could not be inspected: visibility is incomplete"
    root = os.path.realpath(cwd) if cwd else None
    def inside(c):
        return bool(root and c and (c == root or c.startswith(root + os.sep)))
    if root:
        here = [f"{p}:{n}" for p, n, c in clis if inside(c)]
        if here:
            return "busy", "a CLI still runs in the project: " + ", ".join(here[:5])
        here = [f"{p}:{n}" for p, n, c in servers if inside(c)]
        if here:
            return "busy", ("a spawned app-server runs in the project, and its transport does not show that it only reads: "
                            + ", ".join(here[:5]))
    outside = [f"{p}:{n}" for p, n, c in clis if not inside(c)]
    if outside:
        return "ambiguous", "a Codex CLI runs in another directory and may hold the thread: " + ", ".join(outside[:5])
    outside = [f"{p}:{n}" for p, n, c in servers if not inside(c)]
    if outside:
        return "ambiguous", "a spawned app-server runs in another directory and may hold the thread: " + ", ".join(outside[:5])
    if len(daemons) > 1:
        return "ambiguous", "more than one app-server daemon runs"
    if expect is not None and inst != expect:
        return "ambiguous", f"the daemon instance changed since the first check (now {inst})"
    answers = daemon_answers()
    if not daemons and not answers:
        return "idle", "no app-server daemon runs"
    if not daemons and answers:
        return "ambiguous", "`daemon version` answers, but no daemon process is visible"
    if daemons and not answers:
        return "unavailable", "a daemon process runs (" + ", ".join(f"{p}:{n}" for p, n, _ in daemons[:3]) + ") but does not answer"
    st, note = loaded(thread)
    return st, note + f" (instance {inst})"


def main(argv):
    args = argv[1:]
    run_dir = cwd = None
    timeout = 180.0
    expect = None
    while len(args) >= 3 and args[-2] in ("--record", "--cwd", "--timeout", "--expect-instance"):
        k, v = args[-2], args[-1]
        args = args[:-2]
        if k == "--expect-instance":
            expect = v
        elif k == "--record":
            run_dir = v
        elif k == "--cwd":
            cwd = v
        else:
            timeout = float(v)
    if len(args) != 1 or not args[0]:
        print("FAIL usage: qmwriter.py THREAD_ID [--cwd DIR] [--timeout S] [--record RUN_DIR]")
        return 64
    end = time.monotonic() + timeout
    while True:
        st, note, inst = state(args[0], cwd, expect)
        if st == "idle" or time.monotonic() >= end:
            break
        time.sleep(5)
    ok = st == "idle"
    print("PASS" if ok else "FAIL", f"writer state {st}: {note}")
    print("INSTANCE", inst)   # the instance the deciding observation saw, never a later scan
    if run_dir:
        line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "label": "writer-state",
                           "check": f"{st}: {note}"[:200], "result": "PASS" if ok else "FAIL"}) + "\n"
        fd = os.open(os.path.join(run_dir, "checks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode())
        finally:
            os.close(fd)
    return {"idle": 0, "busy": 1, "unavailable": 3, "ambiguous": 4}[st]


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmctx.py -->
```python
"""Check that a case ran in its own context: its project, your home, the intended settings and, in Stage L,
the enabled installation. Records the label context.

usage: python3 -I qmctx.py RUN_DIR [--codex] [--hooks-required]
                         [--status FILE --agent codex|claude --project DIR [--config NAME] [--defaults] [--loaded]
                          [--expect-state enabled|disabled]]
Checks, each named only by kind (no path, no value is printed or recorded):
  - this shell's HOME is the one qmf.sh recorded when the case started (home.sha256);
  - this shell's working directory is inside the case's run directory, or, with --project, inside DIR;
  - --codex: CODEX_HOME is the disposable home $QMF_ROOT/codex-home, so nothing reached your real one;
  - every hook record of the case (hooks.jsonl, including sub-directories) ran with its cwd inside the
    case's run directory or --project DIR, and, for Codex, with the disposable CODEX_HOME; with
    --hooks-required at least one such record must exist, so the case's own settings were in effect;
  - --status FILE (a `qm status --json` of Stage L): the project is DIR, the agent is AGENT, and its state is the
    expected one: enabled (the default) with a revision installed, or, with --expect-state disabled, disabled, the
    final state of L-9, L-10 and an L-13 disable run (A.3); --config NAME: the named configuration is NAME;
    --defaults: the thresholds are 60/80/90; --loaded (at a case's end): for an enabled project, the revision the
    case's sessions loaded equals the installed one; a disabled project loads nothing, so it is not compared
    (planned fields of §10.1).
PASS (exit 0) only when every check holds; FAIL (exit 1) names the failed kinds.
"""

import glob
import hashlib
import json
import os
import sys
import time


def under(path, root):
    p, r = os.path.realpath(path), os.path.realpath(root)
    return p == r or p.startswith(r + os.sep)


def opt(args, name):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


def main(argv):
    args = argv[1:]
    if not args or not os.path.isdir(args[0]):
        print("FAIL usage: qmctx.py RUN_DIR [--codex] [--hooks-required] [--status FILE --agent A --project DIR]")
        return 1
    run_dir = os.path.realpath(args[0])
    root = os.path.realpath(os.environ.get("QMF_ROOT") or os.path.dirname(os.path.dirname(run_dir)))
    project = opt(args, "--project")
    failed, notes = [], []
    try:
        want = open(os.path.join(run_dir, "home.sha256")).read().strip()
    except OSError:
        want = None
    have = hashlib.sha256(os.path.realpath(os.environ.get("HOME", "")).encode()).hexdigest()
    (notes if want == have else failed).append("home" if want else "home (not recorded at case start)")
    if not under(os.getcwd(), project or run_dir):
        failed.append("working directory")
    if "--codex" in args:
        ch = os.environ.get("CODEX_HOME")
        if not ch or os.path.realpath(ch) != os.path.join(root, "codex-home"):
            failed.append("CODEX_HOME is not the disposable home")
    rows = []
    for p in [os.path.join(run_dir, "hooks.jsonl")] + glob.glob(os.path.join(run_dir, "*", "hooks.jsonl")):
        if os.path.exists(p):
            for line in open(p, errors="replace"):
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    with_cwd = [r for r in rows if "cwd_in_run" in r]
    if any(r.get("cwd_in_run") is False for r in with_cwd):
        if not project:
            failed.append("a hook ran outside the case's directory")
    if "--codex" in args and any(r.get("codex_home_disposable") is False for r in rows):
        failed.append("a hook ran with another CODEX_HOME")
    if "--hooks-required" in args and not with_cwd:
        failed.append("no hook of the case's settings ran")
    status = opt(args, "--status")
    if status:
        try:
            st = json.load(open(status))
            proj = st.get("project") or {}
            if not project or os.path.realpath(proj.get("path") or "/nonexistent") != os.path.realpath(project):
                failed.append("status names another project")
            if proj.get("agent") != opt(args, "--agent"):
                failed.append("status names another agent")
            want = opt(args, "--expect-state") or "enabled"
            if want not in ("enabled", "disabled"):
                failed.append("unknown expected state")
            elif proj.get("state") != want:
                failed.append(f"the project is not {want}")
            if want == "enabled" and not st.get("installed_revision"):
                failed.append("no revision installed")
            if want == "enabled" and "--loaded" in args and st.get("loaded_revision") != st.get("installed_revision"):
                failed.append("the loaded revision differs from the installed one")
            if opt(args, "--config") and proj.get("configuration") != opt(args, "--config"):
                failed.append("another named configuration")
            if "--defaults" in args and (st.get("thresholds") or {}) != {"reduced_at": 60, "drain_at": 80, "suspend_at": 90}:
                failed.append("thresholds are not the defaults")
        except (OSError, ValueError, AttributeError):
            failed.append("status unreadable")
    ok = not failed
    note = ("context as intended (" + ", ".join(["home", "working directory"] + (["CODEX_HOME"] if "--codex" in args else [])
                                              + ([f"{len(with_cwd)} hook records"] if with_cwd else [])
                                              + ([(opt(args, "--expect-state") or "enabled") + " installation"] if status else [])) + ")"
            if ok else "context wrong: " + "; ".join(failed))
    print("PASS" if ok else "FAIL", note)
    line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "label": "context", "check": note[:200],
                       "result": "PASS" if ok else "FAIL"}) + "\n"
    fd = os.open(os.path.join(run_dir, "checks.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode())
    finally:
        os.close(fd)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

<!-- qmf-file: qmts.py -->
```python
"""Copy a CLI's output stream to a file, and the arrival time of each line to a companion file.

usage: CLI ... | python3 -I qmts.py OUT.stream.jsonl
Writes every input line unchanged to OUT.stream.jsonl (0600) and, one per line, its arrival time as epoch
seconds to OUT.stream.ts. handover.py uses the times only to order a stream's system/init against our gate's
hook record (F-C5): whether the effective restrictions were known before the admission decision. No text of
the stream is read here beyond copying it.
"""

import os
import sys
import time


def main(argv):
    if len(argv) != 2 or not argv[1].endswith(".stream.jsonl"):
        print("FAIL usage: CLI ... | qmts.py OUT.stream.jsonl", file=sys.stderr)
        return 64
    out = argv[1]
    ts = out[:-len(".stream.jsonl")] + ".stream.ts"
    fo = os.fdopen(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w")
    ft = os.fdopen(os.open(ts, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w")
    for line in sys.stdin:
        ft.write(f"{time.time():.3f}\n")
        fo.write(line)
        ft.flush()
        fo.flush()
    fo.close()
    ft.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```

## Appendix B. Design walkthroughs

Five cases traced through the revised text. For each one I checked that the state machine (§9.2), the hook behaviour (§11.5–11.6) and the expected test result (§14.3) agree. Times are local, in the zone of the record. These are design walkthroughs: their tests are planned (§14.3), not yet executed.

### B.1 Useful work at 89 %

**Setup.**
- Task T is open on the Codex TUI. The same holds on Claude interactive; the differences are noted.
- Readings received 40 s ago: five-hour 89 (int32, so [88.5, 90)) and weekly 70. On Codex these are reads without reset evidence, placed with σ for admission (§7.2); on Claude, a fresh probe.
- Nothing is in flight: no excluded or ambiguous items, so C⁺ = 90 and C⁻ = 88.5; O = 0.
- Next action: "run `tests/test_x.py::test_y`", class focused test, `bound` [0, 0.5] five-hour points and [0, 0.05] weekly points.

| # | What happens | Where it is specified |
|---|---|---|
| 1 | The measured band is **drain**: five-hour 89 is in [80, 90), weekly 70 is reduced. Launches are denied by `PreToolUse` on `spawn_agent` (Claude: `Agent\|Task`). Interactive Claude is told once to create the task's tick. | §7.1; §11.5–11.6; S3 |
| 2 | The agent asks: `qm decide --step "run test_y" --class focused-test --result "test_y passes or fails"`. The answer, printed on the command's output:<br>`admit-bounded · five-hour [88.5, 90) + [0, 0.5] reaches at most 90.5: may cross 90, cannot reach the limit · weekly fits · run it; the hooks refresh after it`<br>• five-hour P⁺ = 90 + 0.5 = 90.5, which is not below 89.5, so it does not fit;<br>• five-hour P⁻ = 88.5 + 0 < 90, so it does not cross;<br>• P⁺ = 90.5 < 99.5, so it is safe from the limit;<br>• weekly P⁺ = 71.05, so it fits.<br>No smaller step and no proof, so rule 5: **`admit-bounded`** (W2). At exact fixture precision, 89.0 + 0.5 < 90, so rule 2, `admit`. | §7.4 rules 2 and 5; §7.5 W2 |
| 3 | The agent runs `pytest tests/test_x.py::test_y`. `PreToolUse` allows it: a parent step in drain, not fenced. The synchronous `PostToolUse` records the command with its exit status, an observable result (§7.7). The test is now an excluded item, [0, 0.5] in C⁺ until a later dated reading. A narrowed run like this one is a result, but not a done-check for completion (§7.7). | §7.2; §7.7 |
| 4 | The agent tries to end the turn with "Tests pass; pausing for quota." The productivity test finds no accepted ending: no completion, no question, no classified block, no quota pause.<br>The next action, "implement z", [0, 0.5] by bound:<br>• P⁺ = 90 + 0.5 + 0.5 = 91, so it does not fit;<br>• P⁻ = 88.5, so it does not cross;<br>• hence rule 5.<br>`Stop` **nudges**: "[qm-nudge T <nonce>] Authorized work remains and a bounded step is admitted: implement z ([0, 0.5] by bound). …" Each turn of the stall is nudged, up to three times. Only after the third nudge without a new observable result may the turn end, as `stopped_without_progress`, shown first in status, with no wake. | §7.7 stop rule 2–3 |
| 5 | The agent implements z and runs its test; a dated refresh after that step reads **90**. Rule 1: `suspend` (W8).<br>• Codex: the next `PreToolUse` denies with the reason; the hooks pause: checkpoint N, W `armed` → `waiting`, helper spawned. `Stop` returns `continue: false`.<br>• Claude: the synchronous `PostToolUse` returns `continue: false`, and the task's tick becomes the owner.<br>No model turn is spent on pausing. | §7.7 "Pausing without an extra model turn"; §9.2 |
| 6 | **The variants 6–10 branch from the setup state**, before step 3 ran. **Variant W3:** the next step is indivisible and `exact` [2, 2], from your setting `cost.exact`. P⁻ = 88.5 + 2 = 90.5 ≥ 90, so it crosses. The reading is dated, fresh, live and in scope; the fixture's window is `fixed`, which bounds decay (live, a rolling window would also need a decay bound, §7.2); no smaller step exists. Rule 4: **`early-pause`**, recording window, reading, sample interval, C, O, step and basis. W's blocker is `projection`, rechecked on pokes and every 10 to 30 min. | §7.4 rule 4; §7.5 W3; §7.6; §9.1 |
| 7 | **Variant W4:** the same step with only `bound` [0, 2]. P⁻ = 88.5 + 0 < 90: no crossing can be shown, because the step may cost 0.2 points. P⁺ = 92 < 99.5: safe from the limit. Rule 5: **`admit-bounded`**; the step runs, and the dated refresh after it decides, as in step 5. | §7.3; §7.5 W4 |
| 8 | **Variant W14, a 20-point maximum:** the next action is "implement the parser", class feature, [0, 20], with nothing smaller named. P⁺ = 110: not safe from the limit; P⁻ = 88.5: no crossing. Rule 5b, **`split`**: the hooks save checkpoint N+1 with no model turn, and the answer reads `split · the largest step that cannot reach the limit is ≤ 9.5 five-hour points · name a sub-step with its result, or continue one tool call at a time`. The agent names "write `parse_header()` and its test" ([0, 3]): P⁺ = 93 < 99.5, so `admit-bounded`. No pause: 20 is an upper bound, not a cost. | §7.4 rule 5b; W14 |
| 9 | **Variant W15, no defensible maximum:** "explore the unfamiliar `vendor/` package", basis `none`. Rule 5b: tool by tool. Each `Read` or `Grep` call is admitted alone; the synchronous `PostToolUse` saves a checkpoint after each, and the async one refreshes when 300 s have passed (Codex) or a probe is allowed (Claude). If the provider's limit arrives in the middle of one response, only that response is lost, and the task continues from the last checkpoint (§8.5). | §7.4 rule 5b; W15 |
| 10 | **Variant W16, a stale reading:** had the last dated reading been 95 %, 20 min old, first seen by this active task, with the refresh failing, rule 1b would give `recheck-bounded`: one bounded useful step safe from the limit, a checkpoint before each tool call, and the refresh retried. It is not `exhausted`; the next fresh reading of that meter decides. Had the task already been paused on a confirmed block, it would stay paused (W17). | §7.4 rule 1b; W16, W17 |

**Agreement check.**
- **State machine.** No wake in steps 1–4. Then `—` → `armed` → `waiting` (§9.2).
- **Hooks.** `PreToolUse` gating, `Stop` applying the productivity test and nudging up to three times per stall, and the hook-side pause (§11.5–11.6).
- **Tests.**
  - E2E-A9-C/X: at 89 % + 0.5, a test command runs and is recorded, and a status message alone does not end the task. At 89 % + exactly 2, a recorded early pause passes. At 89 % with only a 2-point bound, the step runs. At 89 % with a 20-point maximum, the work is split and continues.
  - UT-ADMIT covers W2, W3, W4, W8 and W14–W16 at both precisions; UT-SPLIT covers steps 8 and 9; E2E-HARD covers the pause without an extra turn.
  
  **Consistent.**

### B.2 A five-hour reset while the weekly window still blocks

**Setup.**
- Claude interactive, attached, in an enabled project with D32 in effect: no native wait.
- T paused at 14:10 in the suspend band. The probe, fresh at 14:09, showed `session` 95 % and `weekly_all` 91 %. The blockers `claude:usage:session` and `claude:usage:weekly_all` are both `threshold`.
- The owner is T's tick, bound since the task's first checkpoint; the standby helper is alive.
- Resets: five-hour at 15:00, weekly on Monday at 09:00.
- W is `waiting`, with `next_check_at` 15:02.

| # | What happens | Where it is specified |
|---|---|---|
| 1 | Ticks fire every 10 min, 5 min late each time (C12): 14:15, 14:25 and so on. Each reaches marker gate A as an exact tick text. W is waiting and it is before `next_check_at`, so each tick is blocked without a probe: "quota wait: five-hour 95 %, weekly 91 % (14:09); next check 15:02 PST". No model request is made (F-C3). | §9.2 schedule; §10.7 gate |
| 2 | The tick at 15:05 (the same 5-min jitter each run) runs the isolated probe. It is fresh, dated from its start, in the right account, with `session` 0 % (resets 20:00) and `weekly_all` 91 % (Monday 09:00).<br>• The **five-hour blocker clears**: dated, fresh, live, sampled after the blocker, same key, and the smallest step fits.<br>• The **weekly blocker does not**: 91 ≥ 90.<br>W goes `checking` → `waiting`, next check Monday 09:02, and the tick is blocked: "five-hour cleared 15:05; weekly 91 % blocks until Mon 09:00 PST". | §9.1 `threshold`; §9.2 |
| 3 | **Missing-data variants**, each staying `waiting`:<br>• the probe is `cached` ("Showing last-known usage"): insufficient, backoff 300 s;<br>• `weekly_all` is absent from a fresh report: an absent previously blocking window is not cleared;<br>• the probe is throttled until 15:20: next check 15:20;<br>• the probe returns `empty`, or fails: insufficient;<br>• the probe's account digest differs: the result is discarded and the wake holds `posture:account` (§9.6 check 5). | §6.4 classes; §6.5; §9.1 |
| 4 | **Your counterexample, a status-line blocker.** Suppose instead the weekly blocker was recorded from the status line's `seven_day` at 95 % (key `claude:sl:7d`), while `/usage` on your university sign-in has only ever returned a `session` row.<br>• At 15:05 the fresh probe shows `session` 20 %. That row is another meter: it clears the five-hour blocker, never the weekly one.<br>• No dated source has ever reported this account's weekly meter, so W goes `waiting(no-dated-source)`. Status prints the manual action, and the tick keeps rechecking on the schedule.<br>• Only a fresh `weekly_all` row that passes clears it, under a mapping your F-C1 and F-C2 qualified for this account: equal `resets_at` for `seven_day` and `weekly_all`. Without that mapping, nothing automatic does. The status line itself never does either. | §6.2; §9.1; UT-MAPPING |
| 5 | **Native variant.** In a project where your user settings set `autoContinueAtUsageLimit: true`, D32 has no effect (K26). After a `StopFailure` `rate_limit`, the native wait is owner of record.<br>• At 15:00, when `quota_auto_resume_fired` precedes the prompt, gate A applies §9.1. The probe shows weekly 91 %, so it **blocks** the continuation, which ends the native wait (C10). A recorded handoff passes W to T's tick.<br>• When the notification follows the prompt, the prompt ran as yours, and our next `PreToolUse` fences it after a fresh probe: late classification.<br>• Without a notification, the continuation runs ungated, and status says so. | §9.8; U-3 |
| 6 | **Codex counterpart.** At 15:02, a read on the transport W uses shows primary 0 % with its `resetsAt` advanced past the recorded 15:00. That reset evidence dates **the primary window only**, so the five-hour threshold clears. The same read shows secondary at 91 %, but the five-hour rollover dates neither the weekly value nor `ordinaryUsageAllowed` (§6.3): the weekly blocker stays, whatever value the read shows, and so does the `exhausted` incident, which was reported through `ordinaryUsageAllowed: false` and now shows `null`, unavailable. W stays waiting. A read whose values fell **without** an advanced `resetsAt` would clear nothing. Later, a read within 300 s of the weekly reset in which the **secondary's own** `resetsAt` shows a newer instance with its value below 90 clears the weekly threshold blocker; had the weekly value fallen below 90 within its instance, status would show the manual check instead. The `exhausted` incident, raised through `ordinaryUsageAllowed: false`, never clears automatically: no read can show that flag current, so that incident shows "check Codex's `/status`; when it lets you work, run `qm resume`", while the threshold blockers clear by their own rollovers (§6.3, W22 c). | §9.1 `exhausted (Codex)`; §6.3; UT-CODEX-FRESH |
| 7 | **Monday 09:05.** The tick's probe is fresh: weekly 2 %, five-hour 0 %. All blockers clear. The posture verifies:<br>• the CLI version, unchanged since your imports;<br>• the account, like for like, with no re-login since the pause (no `auth_success`, `loginExpiresAt` unchanged; partial on Claude without the telemetry identifier, K21);<br>• billing configuration, model, and the settings files' permission rules re-read by the gate;<br>• sandbox, worktree, selection, children, and no background process;<br>• the writer, which is the same interactive process, idle, with the tick in it.<br>The admission compare-and-set moves W to `delivering`, writes the lease's turn {interactive instance, `prompt_id`, dispatch D}, and injects the restore context. That interactive process never inherited `QM_DISPATCH_ID`, so `qm restore --dispatch D` gives stage 4 through the lease's admitted turn; the next action gives stage 5: **`delivered`**. | §9.4 rule 1; §9.5; §9.6 |

**Agreement check.**
- **State machine.** `waiting` → `checking` → `waiting` at 15:05, then `checking` → `dispatching` (the gate's own admission, attached) → `delivering` → `delivered`.
- **Hooks.** Every tick goes through gate A on exact-text equality, which fails closed for our texts only. The probe never runs before `next_check_at`, and runs at most every 120 s.
- **Tests.**
  - UT-BLOCKER and UT-MAPPING: the five-hour reset with the weekly reading missing, then cached, then fresh and clear; your status-line counterexample, held; `false` → `null` → `true`; native, tick and helper owners alike.
  - UT-CODEX-FRESH and UT-RECEIPT: steps 6 and 7.
  - UT-NATIVE and E2E-NATIVE-C: the native orders.
  - E2E-A4-C/X: "none starts a turn; a fresh reading clearing both makes the wake eligible".
  
  **Consistent.**

### B.3 A human takes control during dispatch

**Setup.**
- Claude, detached. Session S was closed after a proactive pause.
- The standby helper proved quiescence (§9.4) and took ownership by handoff.
- On Monday at 09:02, all blockers clear and the posture verifies.

**Path A: you act before admission.**

| # | What happens | Where it is specified |
|---|---|---|
| 1 | 09:02:10. The helper, under the lease lock, finds no live writer, no turn, and no candidate in the process scan. It writes the claim {D, wake generation 7, task generation 3}, sets W `checking` → `dispatching` with `attempted_at`, and spawns `setsid claude -p --resume S --permission-mode <recorded> …` with `QM_DISPATCH_ID=D`. The prompt file is exactly the dispatch text for D. | §9.4; §9.5 stage 1; §9.7 |
| 2 | 09:02:11. You run `claude --resume S`. Its `SessionStart` registers writer instance 2 (interactive). Rule 0 applies: a writer that is not D's opened the session before admission. So the claim is revoked and W returns to `waiting(writer)`. The context says: "an automatic continuation of T was about to start; it now waits while this session is open; type to take over." | §9.4 rule 0; §9.2 |
| 3 | 09:02:12. D's process reaches gate A, which writes `gate_entered(D)`. The compare-and-set fails, because the claim is revoked and another live writer is registered, so the prompt is blocked. The `-p` run ends without a model request; its blocked prompt may appear in the transcript (C6). Had the gate failed open, D's first tool hook would have fenced it, its stream would show a model response, and no D′ would ever follow. | §9.4 rules 0 and 1; §9.5; §9.7 |
| 4 | 09:02:14. You type a prompt. Entry B, in your process, finds W `waiting(writer)` and no live claim. Rule 2: W becomes `superseded(operator prompt)`, and the task generation becomes 4. D's process is already gone, so nothing is waited for, and your prompt is admitted. `turn` holds writer 2, provenance `operator`. | §9.4 rule 2; §10.3 |
| 5 | If instead you only look and exit, W stays `waiting`. It continues detached later, with a new dispatch D′. That is allowed because D was blocked by our gate, with evidence that no model turn ran: its complete `-p` stream shows `num_turns` 0 and no assistant message (§9.5). Status: "waited while you had the session open; continuing after exit". | §9.4 rule 0; §9.5 "No replay" |

**Path B: admission comes first.**

| # | What happens | Where it is specified |
|---|---|---|
| 1 | As in Path A step 1, but D's gate runs at 09:02:11, before you open the session. The compare-and-set succeeds: no other writer is registered, and the scan is clean. W is `delivering`; `turn` belongs to D's writer instance with provenance `dispatch D`; `epoch` becomes 8. Stage 3 comes at the first tool call. At 09:02:15 you run `claude --resume S`. Its `SessionStart` registers writer 2 with `loaded_epoch` 7, so it is **stale** (rule 3). | §9.4 rules 1 and 3; §9.5 |
| 2 | 09:02:20. You type in your interactive process. Entry B finds `turn` held by D's live writer. Rule 3: a takeover is recorded (owner = operator, task generation 4), and a fence is written. Your prompt is blocked and **saved as I-1**: "an automatic continuation is stopping; your input is saved as I-1; reopen this session after it exits and resend it" (U-1). | §9.4 rule 3; §10.6 |
| 3 | D's running tool finishes, and its `PostToolUse` returns `continue: false`; any later `PreToolUse` denies with `continue: false`. The `-p` run ends; the helper adds SIGINT after 10 s if needed. If stage 5 had not been reached, W is **`taken-over`**, with the stages reached so far. Had W already been `delivered`, it stays so, and the turn record says `ended_by: operator-takeover`. | §10.4; §9.5 receipt vs ownership |
| 4 | A delayed `SessionEnd` of D's process arrives at 09:03. It removes only D's own writer entry. It cannot clear writer 2's later turn, because the turn's holder and key do not match. | §9.4 fencing tokens |
| 5 | You reopen S (`/resume` or a restart): `loaded_epoch` is now current. `SessionStart` shows "taken over at 09:02:20; the continuation restored and took 0 steps; unsent input I-1". You resend it (`qm input show I-1` prints it). D is terminal and never replayed. | §10.6; §9.7 |

**Codex variant, attached on the daemon.** The helper writes the claim for D and sends `turn/start`. The daemon creates turn X and fires our gate **before** the response reaches the helper. The gate admits D on its claim, writes the lease's turn {daemon, X, dispatch D} and `gate(D, X)`. Then the response arrives, and the helper writes `returned(D, X)`: stage 2 holds, whichever of the two came first. The daemon never inherited `QM_DISPATCH_ID`; its hooks act for D through the lease's admitted turn, which is how the receipt is accepted at stage 4. The TUI is a client of that same daemon. There is one writer process, so rule 4 applies. Pressing Esc fires `Interrupt`, or typing fires `UserPromptSubmit`; either records the takeover, and nothing is blocked, so nothing needs saving. The controller sees the returned turn end `interrupted`, and W becomes `taken-over`.

**Path C: after the receipt.** The continuation has reached stage 5, so W is `delivered`, but the automatic turn still runs its second step.

| # | What happens | Where it is specified |
|---|---|---|
| 1 | 09:10. You run `qm control takeover` in your terminal. The lease gets a fence for this turn. The controller, still alive because the turn has not ended, sends SIGINT to the `-p` process after 10 s if the turn has not stopped (on the daemon, `turn/interrupt`). The next `PreToolUse` denies with `continue: false`. W stays `delivered`; the turn records `ended_by: operator-takeover`. | §10.4; §9.3 controller |
| 2 | **Variant: an approval request.** The second step needs approval. Our `PermissionRequest` denies it with `interrupt` and records A-1, in `-p`, on the attached tick and inside the Codex daemon alike, because the turn is automatic and you are probably away. The task shows `awaiting-approval`, and nothing waits on a prompt. | §10.5 |
| 3 | **Variant: the controller was killed** before step 1, during one long response. Your `qm control takeover` sends SIGINT (or, on the daemon, `turn/interrupt`) to the verified instance itself, so the turn stops anyway. The next hook or `qm` call respawns a controller through reconcile. | §9.3; §10.4; UT-CONTROLLER |

**If you opened the session before the claim** (09:01), the lease shows a live writer. Check 13 keeps W `waiting`, and no claim is written. A prompt of yours then supersedes W.

**Agreement check.**
- **State machine.** `dispatching` → `waiting(writer)` when your writer opens before admission, then → `superseded` if you type; `delivering` → `taken-over` after admission, or `delivered` kept with the turn's own end recorded.
- **The point where cancellation stops winning** is the admission compare-and-set; your control of the turn continues until that turn ends.
- **Hooks.** Entry B in your process; gate A in D's process; `PreToolUse` and `PostToolUse` enforcing the fence; `SessionEnd` fenced by its own instance.
- **Tests.**
  - UT-LEASE runs every interleaving of rules 0–6, and UT-FENCE the delayed `SessionEnd`.
  - UT-INPUT covers the saved I-1.
  - E2E-RACE-C/X covers your prompt before and after admission; E2E-THROUGH-END-C/X covers Path C, with takeover and an unanswered approval after the first resumed tool and again after the receipt; E2E-HUMAN-C/X covers the attached variant; UT-DAEMON-ORDER and UT-RECEIPT cover the daemon ordering.
  
  They expect at most one accepted continuation, never a replay, your input preserved, and you in charge in the end. **Consistent.**

### B.4 Four children in the drain band

**Setup.** This walkthrough is the fixture-only four-child acceptance (E2E-A3-C); your live runs cover correlation only (§14.4). Claude interactive, with fork mode on, which is the default, so children run in the background (C18). Task T is at 55 %, in the normal band, dated. The parent launches four children, all in the background:
- L1 and L2, `general-purpose`, with different costs and scopes: L1 [0, 2] for `a/**`, L2 [0, 5] for `b/**`;
- L3, `Explore`, [0, 1], declared `--scope none`;
- L4, `general-purpose`, [0, 3] for `c/**`, confined.

| # | What happens | Where it is specified |
|---|---|---|
| 1 | All four reservations are written at `PreToolUse`, under the task lock: O⁺ = 11 points. Each `PostToolUse(Agent)` returns `async_launched` with its `agentId`, so each child is bound **exactly** at its launch, whatever order its `SubagentStart` comes in. | §7.8 |
| 2 | L3's `SubagentStart` comes 45 s after its launch. Its reservation was counted all along: no release on time alone. Meanwhile an agent-team teammate's `SubagentStart` arrives, type `general-purpose`, id U. No launching reservation of that type remains unbound, so U is **untracked**: reserved with `children.untracked_bound`, possible write set "everything". When U stops, its result is saved as unattributed, and nothing in T changes. | §7.8 |
| 3 | A reading of 81 % moves T into drain, so no further launches. The running children continue, up to the 600 s collection bound, because no crossing is proven. The parent keeps taking bounded steps. Its edits into the declared scopes `a/**`, `b/**` and `c/**` are denied, on a best-effort basis. | §7.1; §7.8 |
| 4 | L2 reports: `SubagentStop`, its result saved, and no tool event of A2 for 30 s. But a background `pytest` that A2 started is still listed as running in `background_tasks`, which Claude may answer by resuming A2, so L2 is not yet quiescent. When the command ends, L2 becomes `finished`, its cost moves to consumed, and the wake is poked. A2 also ran `sleep 600 &` inside one shell call. The bracketing scan recorded it; it spends no quota, so it neither keeps L2 unresolved nor blocks any work. Only if T pauses and you exit the session does a detached dispatch hold `held(background-process)`, until the `sleep` ends or you release it. | §7.8; UT-BGPROC |
| 5 | L3 finishes within the bound: `finished`, its result saved. | §7.8 |
| 6 | At the bound, L1 and L4 are parked: their further tool calls are denied per `agent_id`, except `SubagentHandback`. L4 delivers its report after it was parked: `finished-late`, saved for restore. | §7.8 |
| 7 | L1 shows no quiescence, so it is `unresolved`. It was not confined, so its possible write set is everything. The parent attempts `Edit d/y.py` and is denied ("overlaps unresolved child A1"); it attempts `pytest` and is denied. Reading with `Read` and `Grep` stays allowed. Had only the confined L4 been unresolved, the edit of `d/y.py` would have been allowed and the shell command still denied. Every next action now overlaps L1, so `Stop` holds the task with a `child` blocker and arms a wake (§7.7). | §7.7; §7.8 |
| 8 | A1's `SubagentStop` arrives, followed by no tool events for 30 s, and no background command of A1 is running. L1 is reconciled, its effects are recorded from the snapshot difference, and the wake is poked. The continuation resumes from the recorded next action, without rerunning the work of L2, L3 or L4. | §7.8; §8.3; §9.1 |

**Variant: candidate binding** (`-p`, or fork mode off). Two foreground `general-purpose` launches, L1 and L2, in one message, start in the order A2, then A1.
- Both children are candidates of {L1, L2}, with the union scope and 7 points counted.
- That lasts until L2's `PostToolUse` names A2. A1 stays a candidate of L1 until L1's own `PostToolUse` names it, at A1's completion: nothing is bound by elimination.
- Foreground children block the main conversation, so the parent does no work beside them.

**Codex counterpart at suspension.** A reading of 90 % arrives while two Codex children run. `PreToolUse` denies every tool except `close_agent` and `wait_agent` for the two recorded children, and its reason names them. The parent closes both. On the daemon, the controller also interrupts each child thread's active turn. Each child is `stopped` on `SubagentStop` plus a thread that is not `active`; a child that cannot be closed is `unresolved`, and the wake holds `child`. A `qm task complete` that a child's tool call requested meanwhile is deferred until both are reconciled.

**Agreement check.** These agree with UT-CHILD, UT-BGPROC and E2E-A3-C/X, the fixture-only four-children acceptance of R5p-A3:
- the reservation lifecycle;
- exact and candidate binding, never by elimination;
- the unrelated worker kept apart from T;
- collection in drain;
- background commands and processes;
- possible write sets;
- the child-blocked ending and the dispatch hold;
- closing at suspension on Codex.

**Consistent.**

### B.5 An ordinary task, and the early stops it must not take

**Setup.** Codex TUI, normal band. You type, then walk away: "In the directory `tasks/x`, implement the three functions in `calc/ops.py` so that `python3 -m unittest tests.test_ops` passes there." The same holds on Claude.

| # | What happens | Where it is specified |
|---|---|---|
| 1 | `UserPromptSubmit` opens task T. The prompt names paths and a check, and its second segment, after the comma, starts with "implement", so the class is `change`. Prompt-named: the path `calc/ops.py`, and the done-check `python3 -m unittest tests.test_ops`, to run in `tasks/x`. The agent adds nothing with `qm task begin`. | §7.7 (D36, D37) |
| 2 | **An untouched coding task marked answer.** The agent replies with a plan and runs `qm task complete --kind answer`. `Stop` finds the class `change`, no workspace change, and the done-check never run. Nudge: "This task asks for a change (`calc/ops.py`); the done-check has not passed. Take the next step: implement `parse_duration`." | §7.7; UT-DELIVERABLE |
| 3 | **An unrelated green test after a partial edit.** The agent implements `parse_duration`, runs `python3 -m unittest tests.test_misc` (green), and runs `qm task complete`. That run is not the done-check, and the done-check has not passed since the last edit. Nudge, naming the done-check. | §7.7 |
| 4 | **Blocked with independent work left.** `format_bytes` seems to need a package that is not installed; its install fails because the network is blocked (a classified cause). The agent yields `blocked --blocks calc/ops.py`. But its next action "implement `slugify`" does not depend on the failed step, so the yield is refused: "independent work remains: implement `slugify`". It cannot drop that action, which serves `calc/ops.py`, nor re-link it to the failed step. After `slugify`, the agent runs the done-check, which fails on the missing package, the classified cause; the only open action depends on the blocked step, by a link recorded before the failure, so the yield is accepted. | §7.7 |
| 5 | **Its own pause.** The agent runs `qm control pause` "to wait for you". Your prompt was an ordinary task, not a stop request, so it is a yield; with nothing blocked, the turn is nudged. | §7.7; §10.2 |
| 6 | **The same check again.** The agent runs the done-check three times without editing, and stops after each. The fingerprint and the check are unchanged, so the budget is not renewed. After the third nudge, the turn ends as `stopped_without_progress`, shown first in status, rather than looping forever. A new edit would have renewed it. | §7.7 (D38); UT-NUDGE |
| 7 | **What still ends a turn.** A `question` prompt ("What does `slugify` return for an empty string?") answered with `--kind answer` and no change ends it. So does a specific question with options or a named missing input once nothing independent remains, and a completion whose done-check passed after the last edit, at 92 % (W11). And when you type `stop`, the hook recognizes your stop request, pauses T itself, and the agent's acknowledgement ends the turn. | §7.7 |

**Agreement check.**
- **State machine.** No wake in steps 1–6: none of these is a quota pause. Step 7's stop request sets `paused_by_operator`, with no wake.
- **Hooks.** `UserPromptSubmit` records the class and deliverables; `Stop` applies the test and the renewal rule; `PostToolUse` matches commands against the done-check.
- **Tests.** E2E-PREMATURE-C/X runs steps 2–7 in the normal, reduced and drain bands; UT-OBJECTIVE, UT-DELIVERABLE and UT-NUDGE cover each rule.

**Consistent.**
