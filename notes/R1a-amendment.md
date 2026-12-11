# R1a amendment: the capability grants of the launcher and the executor (F1, F2, F3)

> **Status:** Decided by you, the operator, on 2026-12-10 (§2). In force from that date for R1a and for every later release that runs R1a's launcher and executor.
> **Amends:** `plans/R1a.md`, Revision 9 (`4d84779`), approved by you on 2026-12-07 (G0), as committed at `42b98c9` with Phase 12's §11.8. Neither the plan nor `specs/R1a.md` is changed. Where §4.1 gives an amended reading, that reading replaces the plan's text; every other entry of the plan stands as written.
> **Decisions:** **AM-1**, the grant (F1, F2), and **AM-2**, "nothing more" (F3). These labels belong to this amendment; the plan's operator decisions OD-1 … OD-19 are unchanged.
> **Code:** no change of behaviour. The code delivered at `42b98c9` already does what this amendment requires. Its comments and the documents were aligned with it (§10).
> **Governed by:** `CONSTRICTION.md`, which overrides this amendment as it overrides the plan.
> **References:** line numbers are those of `plans/R1a.md` at `42b98c9` unless another file is named. Paths under `.tmp/` are temporary records outside the repository: `.tmp/devenv/` in your checkout (`/home/albusxiao/orbital`), `.tmp/r1a/` in the development clone (`/home/agent/orbital-clone`).

## Contents

1. [Summary](#1-summary)
2. [Authorization](#2-authorization)
3. [The decisions](#3-the-decisions)
4. [The plan's entries under this amendment](#4-the-plans-entries-under-this-amendment)
5. [Evidence against the approved plan](#5-evidence-against-the-approved-plan)
6. [Implementation drift](#6-implementation-drift)
7. [The abandoned implementation](#7-the-abandoned-implementation)
8. [Evidence for the changes](#8-evidence-for-the-changes)
9. [Not changed](#9-not-changed)
10. [Documents and comments aligned](#10-documents-and-comments-aligned)
11. [For future development and audit](#11-for-future-development-and-audit)

## 1. Summary

The plan grants the launcher `CAP_SETUID` and `CAP_SETGID` "and nothing more" (§5.7 step 3, S-LG2), and states no grant for the executor (§5.2, S-LW). Measurements on the development kernel before Phase 2 (§5) show that this grant cannot do what the plan builds on it:

- **F1.** The kernel does not deliver the launcher's parent-death signal (`PR_SET_PDEATHSIG`) to `claude-run` when the launcher dies. So Claude Code does not die with the launcher, as §5.7, K12, L-5 and UT-LAUNCH say it does.
- **F2.** The executor cannot send SIGTERM to `orbital-tool`'s processes, so the "SIGTERM, then SIGKILL after 5 s" of D17, §8.2 and UT-SLOT cannot be done. `cgroup.kill` sends SIGKILL only.
- **F3.** Ambient capabilities survive a change between two non-root users, and the exec. Without a step the plan does not list, Claude Code and every tool command would hold their service's capabilities.

You decided:

- **AM-1.** The launch sandbox's root-owned supervisor starts the launcher, and the worker sandbox's starts the executor, each with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and nothing more.
- **AM-2.** "Nothing more" means that Claude Code and every tool command hold no capability. Each pre-exec helper clears the ambient set and empties the other sets after its change of user, and `no_new_privs` is set before the exec. The bounding set stays as the supervisor set it.

With AM-1, the plan's parent-death signal and termination sequence hold as written. Only the statements of the grant change (§4.1), and the item §11.8 left pending is closed. Each service may now signal any process of its own sandbox; neither Claude Code nor a tool command gains anything (§8.5).

## 2. Authorization

| When (UTC) | What |
|---|---|
| 2026-12-08, 01:26–01:45 | F1, F2 and F3 measured in the environment session (§5). |
| 2026-12-08, about 07:05 | F1–F3 raised with you before R1a Phase 2. Phase 2 went ahead with code that works under either grant, and fixtures that run both (§6, §8.2). |
| 2026-12-10 | R1a delivered at `42b98c9`. §11.8 (line 1562) records the grant as pending. Your `dev/advance` was fast-forwarded to `42b98c9`. |
| 2026-12-10, 22:24:34 | You asked for the decisions waiting on F1, F2 and F3. |
| 2026-12-10, 22:26:22 | I set them out: one decision for F1 and F2 together (options A, recommended, B and C), and a confirmation for F3. |
| 2026-12-10, 23:24:29 | Your decision, below. |

**Your decision**, verbatim:

> ## Decisions
>
> `F1` and `F2`: I accept you recommendation `Option A`.
> `F3`: Confirmed.

With it you directed, among other things (verbatim):

> Be advised the amendment should be independent file `R1a-amendment.md` under the folder `notes/`.
> You are **NOT** allowed to change the original implementation plan and specification files of `R1a`.

> **NO** document is needed for the abandoned implementation. The document content of the abandoned implementation shall **NOT** exist outside the required amendment file.

**Option A as I presented it** at 22:26:22, verbatim:

> **A. Add `CAP_KILL` for the launcher (S-LG2) and the executor (S-LW). This is my recommendation.**
> - Gains: K12 holds as written, and tools get their SIGTERM grace.
> - Cost: each service may signal any process it can see in its own sandbox, root's included.
> - Claude Code and the tools still get no capabilities (F3).
> - Changes: one line each in §5.7, S-LG2 and S-LW, and in `docs/sessions.md` (lines 187 and 648). I'd make those edits only once you approve, since the plan is approved text.
> - No code change: the `CAP_KILL` variant already passes every test.

Option A proposed editing the plan. Your instructions keep the plan unchanged, so this amendment carries those changes instead (§4).

**F3 as I presented it**, verbatim:

> - **Measured:** ambient capabilities survive a non-root user change and exec, so `claude-run` would keep SETUID/SETGID unless something clears them.
> - **Code today:** clears ambient capabilities, empties the other capability sets, then sets `no_new_privs` before starting Claude Code.
>   - The bounding set still lists the capabilities. Dropping it would need yet another capability (`CAP_SETPCAP`).
>   - With empty sets and `no_new_privs`, nothing can get them back.
> - **Decision:** confirm that this is what "nothing more" means. Confirming changes no code.

**What your decision covers:** AM-1 and AM-2 (§3), the amended readings that follow from them (§4.1), and aligning the documents and comments with them (§10).

**What it does not cover:** any other departure from the plan. §11.8 records those (lines 1536–1599). This amendment neither changes nor approves them; they await your review.

## 3. The decisions

### AM-1: the grant (F1, F2)

In the launch sandbox, the root-owned supervisor starts the launcher as `orbital-launcher` with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and nothing more. In the worker sandbox, the root-owned supervisor starts the executor and its exec service as `orbital-exec` with the same three, and nothing more.

| Capability | The launcher uses it for | The executor uses it for |
|---|---|---|
| `CAP_SETUID`, `CAP_SETGID` | Its pre-exec helper's change to `claude-run` (§5.7 step 3) | Its pre-exec helper's change to `orbital-tool` (§5.2, S-LW) |
| `CAP_KILL` | The kernel's delivery of the parent-death signal to `claude-run` when the launcher dies (§5.7 step 3, K12, L-5). In R1a the launcher sends Claude Code no signal itself: it freezes and kills it through the dispatch's cgroup (§6.4) | SIGTERM to the tool user's processes before the kill (D17, §8.2, UT-SLOT) |

"Nothing more" for the services means that their permitted and effective sets hold these three only. In `/proc/<pid>/status`, `CapPrm` and `CapEff` read `00000000000000e0`: bit 5 is `CAP_KILL`, bit 6 `CAP_SETGID` and bit 7 `CAP_SETUID`.

### AM-2: "nothing more" (F3)

Claude Code holds no capability, and neither does any tool command. Each pre-exec helper does this after its change of user and before the exec:

- it clears its ambient set (`PR_CAP_AMBIENT_CLEAR_ALL`);
- it empties its effective, permitted and inheritable sets (`capset`);
- `no_new_privs` is set.

The bounding set stays as the supervisor set it. Removing a capability from it needs `CAP_SETPCAP`, which neither grant holds. With empty sets and `no_new_privs`, no program executed afterwards can gain a capability. The services keep their own grant for the dispatches that follow.

## 4. The plan's entries under this amendment

### 4.1 Entries amended

Each amended reading replaces the quoted text of the plan.

1. **§5.7, "How the launcher supervises Claude Code", step 3, third item** (line 463).
   - Plan: "drops to `claude-run`, using the `CAP_SETUID` and `CAP_SETGID` its supervisor grants the launcher and nothing more;"
   - Amended: "drops to `claude-run`, using the `CAP_SETUID` and `CAP_SETGID` of its grant (`CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and nothing more: AM-1); then clears its ambient capabilities and empties its effective, permitted and inheritable sets, so that Claude Code holds no capability (AM-2);"
2. **§5.7, "The supported profile (OD-17)", Launch sandbox row, "Required"** (line 510).
   - Plan: "S-LG2, S-LG4: no agent session; users `orbital-launcher` and `claude-run`; the pinned CLI with managed settings; your login with injection; cgroup delegation and Landlock; the project tree the only shared mount"
   - Amended: "S-LG2, S-LG4: no agent session; users `orbital-launcher` and `claude-run`; the launcher started with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and nothing more (AM-1); the pinned CLI with managed settings; your login with injection; cgroup delegation and Landlock; the project tree the only shared mount"
3. **§5.7, "The supported profile (OD-17)", Worker sandbox row, "Required"** (line 511). Two phrases change; the rest of the row stands.
   - Plan: "tool commands as `orbital-tool` with `no_new_privs`". Amended: "tool commands as `orbital-tool` with `no_new_privs` and no capability (AM-2)".
   - Plan: "the executor as `orbital-exec`, started by a root-owned supervisor from a root-owned release copy, owning the delegated cgroup subtree". Amended: "the executor as `orbital-exec`, started by a root-owned supervisor from a root-owned release copy with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and nothing more (AM-1), owning the delegated cgroup subtree".
4. **§5.2, "The worker sandbox under OD-17"** (line 289). Two phrases change.
   - Plan: "the sandbox's root-owned supervisor starts it". Amended: "the sandbox's root-owned supervisor starts it with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL` (AM-1)".
   - Plan: "`orbital-tool` runs every tool command, with `no_new_privs` set,". Amended: "`orbital-tool` runs every tool command, with `no_new_privs` set and no capability (AM-2),".
5. **§11.5, S-LG2** (line 1427).
   - Plan: "the launcher's `CAP_SETUID` and `CAP_SETGID`, and nothing more;"
   - Amended: "the launcher's `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and nothing more (AM-1);"
   - Added after "`orbital-launcher check` reports the record, Landlock's ABI, the cgroup, the ownership and digests of every protected path, and that none lies under the project tree.": "Capability checks, yours, since `orbital-launcher check` reports no capabilities: the launcher's `/proc/<pid>/status` shows `CapPrm` and `CapEff` `00000000000000e0`; during a task, Claude Code's process shows `CapInh`, `CapPrm`, `CapEff` and `CapAmb` `0000000000000000` and `NoNewPrivs: 1` (AM-2)."
6. **§11.5, S-LW** (line 1429).
   - Plan: "the executor as `orbital-exec`, started by a root-owned supervisor, with cgroup delegation;"
   - Amended: "the executor as `orbital-exec`, started by a root-owned supervisor with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and nothing more (AM-1), with cgroup delegation;"
   - Added after "`orbital-bridge serve --check` reports it.": "Capability checks, yours, since `serve --check` reports no capabilities: the executor's `/proc/<pid>/status` shows `CapPrm` and `CapEff` `00000000000000e0`; a tool command's shows `CapInh`, `CapPrm`, `CapEff` and `CapAmb` `0000000000000000` and `NoNewPrivs: 1` (AM-2)."
   - The step's "From a task, try to leave the dispatch's cgroup, to signal or read the executor, to schedule a job, to reach the Docker socket and to run `sudo`: each fails." stands. Under AM-1 it also shows that the executor's `CAP_KILL` does not pass to the tool user.
7. **§12, "Deployment changes for your sandboxes", row "Processes", column R1a** (line 1620). Appended: "; the launcher and the executor each with `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL`, and nothing more (AM-1)".
8. **§11.8, "Plan defects and how the code resolves them"**, the bullet at line 1562, which begins "§5.7 grants the launcher only `CAP_SETUID` and `CAP_SETGID`, yet ends Claude Code with it by `PR_SET_PDEATHSIG` (K12, L-5)" and ends "your choice of the capability grant is pending." It is superseded in full by: "§5.7's grant of `CAP_SETUID` and `CAP_SETGID` alone could deliver neither the parent-death signal to `claude-run` nor the executor's SIGTERM to the tool user's processes, and ambient capabilities survive the change of user. Decided on 2026-12-10 by `notes/R1a-amendment.md`: the launcher and the executor hold `CAP_SETUID`, `CAP_SETGID` and `CAP_KILL` (AM-1), and Claude Code and every tool command hold no capability (AM-2)."
9. **§11.8, "Requirements", row R1a-02, "Fixture-verified by"** (line 1527).
   - Plan: "UT-LAUNCH (both capability variants)".
   - Amended: "UT-LAUNCH, with AM-1's grant (the harness also ran the former grant, §7)".

### 4.2 Entries that hold as written under AM-1

Their text is unchanged. Each one failed under the plan's former grant (§5) and holds with AM-1's.

| Entry | The plan's text | How the code meets it |
|---|---|---|
| §2.2, row "A crash orphans the Claude process" (line 102) | "The launcher owns Claude Code's process (its cgroup, `PDEATHSIG`)" | §6.1, §6.4 |
| §5.6, D17 (line 422) | "the executor ends them (SIGTERM, 5 s, SIGKILL) and confirms their exit" | The executor's `CAP_KILL` lets its SIGTERM reach the tool user's processes; the SIGKILL is `cgroup.kill` (§6.3) |
| §5.7 step 3, fourth item (line 464) | "only then sets `PR_SET_PDEATHSIG` to SIGKILL, since a change of user clears it (prctl(2)), and checks that its parent is still the launcher, exiting otherwise;" | With the launcher's `CAP_KILL`, the kernel delivers it (§5.2, §8.2) |
| §5.7, end of step 3 (line 467) | "At its own start the launcher kills every cgroup a previous incarnation left, and records what it found, so no Claude Code process outlives a launcher crash;" | The parent-death signal ends Claude Code's process when the launcher dies. The sweep at the next start ends whatever else the dispatch's cgroup holds: a process Claude Code started does not inherit the signal (prctl(2)) |
| §8.2, the leftover items (lines 1109–1110) | "the executor ends them: SIGTERM, then SIGKILL after 5 s. At the deadline they are frozen first (§6.6)." and "so nothing of the task's worker side runs more than 5 s past its deadline." | As D17. A tree frozen at the deadline is killed without the SIGTERM, within the same bound (§6.3) |
| §11.1, Stage R, L-5 (line 1315) | "then of the launcher (its Claude Code process ends with it by `PDEATHSIG`, and the run is reconciled from its record and the transcript)" | Holds in a launch sandbox provisioned by S-LG2 as amended |
| §11.2 (line 1324) | "leftover: a child that outlives the root, and one that ignores SIGTERM;" | §8.2 (UT-SLOT) |
| §11.3, UT-LAUNCH (line 1359) | "Start order: `PR_SET_PDEATHSIG` set after the user change and the process killed when the launcher is; a launcher restart kills a previous incarnation's cgroups." | §8.2. Under AM-2, UT-LAUNCH also checks that the started process holds no capability and has `no_new_privs` set, as the harness does |
| §11.3, UT-SLOT (line 1367) | "a leftover ignoring SIGTERM is killed after 5 s" | §8.2 |
| §11.3, IT-10b (line 1379) | "the exec service and the tool commands under two users where the test environment provides them" | Under AM-2, a tool command still cannot signal the executor (§8.3) |
| §13, K12 (line 1645) | "`launcher_unreachable` refuses admission; the Claude Code process dies with the launcher (`PDEATHSIG`) and is reconciled from its record" | §8.2 |
| §13, K17 (line 1650) | "The dispatch's cgroup owned by `orbital-exec` (kernel facts); bounded termination" | With the SIGTERM before the kill (§6.3) |

### 4.3 Entries left as they are

- **The two checks.** §5.7 (line 514) says that `orbital-bridge serve --check` "reports what it can see of the worker profile (its own user and cgroup ownership, the tool user's groups, the Docker socket's mode, a scheduler's presence)". It reports no capabilities, and neither does S-LG2's `orbital-launcher check`. AM-1 does not add that (Option A: "No code change"), so the capability checks of §4.1, items 5 and 6, are yours.
- **The Landlock ruleset.** §5.7 step 2 (line 459) has the launcher create "a Landlock ruleset". The code's pre-exec helper builds it from rules the launcher computed (§6.1, step 2). Neither decision here touches that; it is recorded for audit.
- **Everything else in the plan**, including every other departure recorded in §11.8.

### 4.4 Later plans

R2 and R4 name neither the grant nor these signals. R3, approved at Revision 8 on 2026-12-07, builds on both:

- R3 D12 (`plans/R3.md` line 260): "the launcher for the Claude process (SIGTERM, 5 s, then its cgroup killed, its emptiness confirmed) and the exec service for the turn's tool tree (the same, in the dispatch's cgroup, a kernel fact under OD-17)";
- R3 §6.7, `signal_delivered` (line 509): "SIGTERM to the Claude process (launcher) and to the turn's tool trees (exec service)";
- R3 §6.7, "Crashes and attribution" (lines 514–516): "The Claude process does not outlive the launcher (`PR_SET_PDEATHSIG`, R1a §5.7).";
- R3 §6.4, "Tool effects ceased" (line 356): "the exec service ends them (SIGTERM, 5 s, SIGKILL) and confirms their exit".

Under the plan's former grant, the launcher's own signal to the Claude process is refused (F1: its `kill()` of `claude-run` returns EPERM). So R3's D12 needs AM-1 as much as K12 does. R3's plan is not changed; it reads with AM-1 in force.

## 5. Evidence against the approved plan

### 5.1 Where it was measured

- **The environment.** The development sandbox, on 2026-12-08: Linux `7.0.14-sailor.8-x86_64-4k`, x86_64, cgroup v2. The fixture users were `orbital-launcher` (uid 995), `claude-run` (994), `orbital-exec` (993) and `orbital-tool` (992).
- **How the grant was given.** The development helper `orbital-dev-cgroup` (`.tmp/devenv/bin/`), run with `sudo -n`, starts a command as a given user in a delegated cgroup through `setpriv --reuid=<uid> --regid=<gid> --init-groups`. With `--caps`, it sets the inheritable, ambient and bounding sets to exactly the named capabilities (`--inh-caps=-all,+…`, `--ambient-caps=-all,+…`, `--bounding-set=-all,+…`). This is how a root-owned supervisor gives a non-root service its grant.
- **The records.** `.tmp/devenv/REPORT.md` §5 states F1, F2 and F3. The probes' outputs are in `.tmp/devenv/checks/`:
  - `14-v-kernel-k3-pdeathsig-2.txt`;
  - `14-v-kernel-k3-xuser-signal.txt`;
  - `14-v-kernel-k3-ambient.txt`;
  - `14-v-kernel-k3-pdeathsig.txt`, the first revision of the parent-death probe, which ended before printing a result.

### 5.2 F1: the parent-death signal is not delivered after the change to `claude-run`

Probe `14-v-kernel-k3-pdeathsig-2.txt`, 2026-12-08T01:30:37Z. The launcher (uid 995) starts a child, which changes its user, arms `PR_SET_PDEATHSIG` with SIGKILL and waits. Then the launcher dies.

| The launcher's grant (`CapEff`) | The child's uids (real, effective, saved) | Result |
|---|---|---|
| None, and no change of user (uid 1000, `0`) | 1000, 1000, 1000 | Died of signal 9 |
| `CAP_SETUID`, `CAP_SETGID` (`c0`): **the plan's** | 994, 994, 994 | **Still alive 3 s after the launcher's death.** The launcher could not signal it either (EPERM); it was left for `cgroup.kill` |
| `CAP_SETUID`, `CAP_SETGID` (`c0`) | 994, 994, 995: the launcher's uid kept as saved set-user-ID | Died of signal 9 |
| `CAP_SETUID`, `CAP_SETGID`, `CAP_KILL` (`e0`): **AM-1** | 994, 994, 994 | Died of signal 9 |

The surviving child's cgroup stayed populated (`populated=1`) until the probe released it. `cgroup.freeze` and `cgroup.kill` work whatever the uid.

The four rows follow the rule kill(2) documents for any signal: the sender needs `CAP_KILL`, or its real or effective uid must equal the target's real or saved set-user-ID. For the parent-death signal, the sender is the dying launcher.

**Against the plan:**
- §5.7 step 3 (lines 463–464), and the end of step 3 (line 467). Its "so no Claude Code process outlives a launcher crash" held only through the next start's sweep.
- §2.2 (line 102).
- UT-LAUNCH (line 1359): "the process killed when the launcher is".
- L-5 (line 1315): "its Claude Code process ends with it by `PDEATHSIG`".
- K12 (line 1645): "the Claude Code process dies with the launcher (`PDEATHSIG`)".
- R3's D12 and §6.7 (§4.4).

### 5.3 F2: the executor cannot signal the tool user's processes

Probe `14-v-kernel-k3-xuser-signal.txt`, 2026-12-08T01:45:44Z. The executor (uid 993) runs a command in a delegated cgroup as `orbital-tool` (uid 992, `CapEff` 0, `NoNewPrivs` 1).

| The executor's grant (`CapEff`) | `kill(pid, 0)` | `pidfd_send_signal(SIGTERM)` | `kill(SIGTERM)` | The command afterwards | Its cgroup |
|---|---|---|---|---|---|
| `CAP_SETUID`, `CAP_SETGID` (`c0`): **the plan's** | EPERM | EPERM | EPERM | Alive | `cgroup.freeze`: `frozen 1` (state S); `cgroup.kill`: ended by signal 9 |
| `CAP_SETUID`, `CAP_SETGID`, `CAP_KILL` (`e0`): **AM-1** | Allowed | Allowed | Not needed | Ended by SIGTERM | Not needed |

`cgroup.kill` sends SIGKILL to every process of the cgroup, and nothing else (signal 9 above), so it cannot give the grace a SIGTERM gives.

**Against the plan:**
- D17 (line 422): "SIGTERM, 5 s, SIGKILL".
- §8.2 (line 1109): "SIGTERM, then SIGKILL after 5 s".
- UT-SLOT (line 1367): "a leftover ignoring SIGTERM is killed after 5 s".
- IT-10b (line 1379), with two users.
- K17's bounded termination (line 1650).
- R3's D12, §6.7 and "Tool effects ceased" (§4.4).

### 5.4 F3: ambient capabilities pass through the change of user

Probe `14-v-kernel-k3-ambient.txt`, 2026-12-08, about 01:31Z. A process holding `CAP_SETUID` and `CAP_SETGID` as ambient capabilities changes every uid to `claude-run` (994), then executes a program.

| Before the exec | The executed program |
|---|---|
| Ambient set not cleared | `CapPrm`, `CapEff` and `CapAmb` `00000000000000c0` |
| `PR_CAP_AMBIENT_CLEAR_ALL` | `CapPrm`, `CapEff` and `CapAmb` `0` |

The kernel clears a process's capabilities on a change of uid only when the process leaves uid 0 (capabilities(7)). An ambient capability is kept across the `execve` of an ordinary program.

**Against the plan:** §5.7 step 3 lists the change of user, the parent-death signal, `no_new_privs`, the ruleset and the exec. With those steps alone, the started program keeps its service's grant:
- **On the launch side**, Claude Code would hold `CAP_SETUID` and `CAP_SETGID`, and `CAP_KILL` under AM-1. That contradicts "nothing more" (lines 463 and 1427) and D23's confinement.
- **On the worker side, under AM-1**, every tool command would hold `CAP_KILL` and could signal the executor. That contradicts S-LW (line 1429: "From a task, try … to signal or read the executor …: each fails") and D25's premise that the exec service is out of the tool user's reach.

### 5.5 The plan's own record

§11.8 (line 1562), written at delivery, records the contradiction and leaves "your choice of the capability grant" pending. On this kernel, the approved plan cannot hold both of these at once:
- "the launcher's `CAP_SETUID` and `CAP_SETGID`, and nothing more" (S-LG2);
- "the Claude Code process dies with the launcher (`PDEATHSIG`)" (K12).

## 6. Implementation drift

This section describes how the code delivered at `42b98c9` departs from the approved plan in this area. None of it changes with this amendment.

### 6.1 The launcher's pre-exec helper

In `orbital_core/launcher/process_owner.py`, `child_main`. Each step is named as its status report names it.

| # | Step | What the code does | The plan (§5.7) | Agreement |
|---|---|---|---|---|
| 1 | `cgroup` | Joins the dispatch's cgroup (its pid to `cgroup.procs`), still as the launcher's user | Step 3: "joins the cgroup" | As planned |
| 2 | `landlock` | Builds the Landlock ruleset from the rules the launcher computed (`create_ruleset`) | Step 2: the launcher "creates … a Landlock ruleset" | Built in the helper, before the change of user; recorded for audit (§4.3) |
| 3 | `user` | `setgroups`, `setresgid`, `setresuid` to `claude-run`, then checks `getresuid` and `getresgid` | "drops to `claude-run`, using the `CAP_SETUID` and `CAP_SETGID`" | As planned |
| 4 | `capabilities` | `PR_CAP_AMBIENT_CLEAR_ALL`, then `capset` with empty effective, permitted and inheritable sets | Not in the plan | **Added for F3; decided by AM-2** |
| 5 | `parent` | `PR_SET_PDEATHSIG` (SIGKILL), then `getppid()` against the launcher's pid | "only then sets `PR_SET_PDEATHSIG` … checks that its parent is still the launcher" | As planned |
| 6 | `ruleset` | `PR_SET_NO_NEW_PRIVS`, then `landlock_restrict_self` | "sets `no_new_privs`, applies the ruleset" | As planned |
| 7 | `exec` | `execve` of the per-launch link, with the explicit environment | "executes the binary through that link" | As planned |

The PTY item ("makes the PTY its controlling terminal (R3)") is R3's; R1a has print mode only.

### 6.2 The executor's pre-exec helper

In `orbital_core/bridges/executor/utils/process_runner.py`, `child_main`. The plan lists no steps for this helper. It requires:
- tool commands run as `orbital-tool` with `no_new_privs` (§5.2, §5.7's profile, S-LW);
- an explicit environment (D18);
- the command's processes in the dispatch's cgroup (D17, D25).

The code runs these steps in order:
1. `cgroup`: joins the command's leaf, `orbital-d-<dispatch>/t-<n>`.
2. `user`: changes to `orbital-tool`. It skips this only where the tool user is the executor's own user, outside the protected profile.
3. `capabilities`: as step 4 of §6.1 (**AM-2**).
4. `no_new_privs`.
5. `parent`: `PR_SET_PDEATHSIG` with SIGKILL, and the parent check.
6. `cwd`.
7. `exec`: the program found on the command's `PATH`.

The plan states no grant for the executor, yet running tools as another user needs `CAP_SETUID` and `CAP_SETGID`, and the code assumed them. AM-1 states the grant, with `CAP_KILL`.

### 6.3 Ending a dispatch's tools

In `orbital_core/bridges/server/task_supervisor.py`, `_terminate`, and `orbital_core/bridges/server/tool_tree.py`:

1. If the tree has processes and is not frozen, SIGTERM goes to each (`tree.signal`). Each result is counted as `sent`, `gone` or `denied` (`EPERM`) and recorded (`tools_signalled`).
2. If any signal was sent, the executor waits up to 5 s (`TERM_SECONDS`) for the tree to empty. Otherwise it goes on at once.
3. If the tree is still populated, `cgroup.kill` goes to the dispatch's cgroup, and the executor waits for the kernel's `populated 0` (`tools_killed`).
4. If any process is left, the dispatch is `leftover_running`: the slot stays taken and the kill is repeated. Otherwise the termination is verified (`termination_verified`).

A tree frozen at the deadline (§6.6) goes straight to step 3: a frozen process cannot act on a SIGTERM, and the kill keeps §8.2's bound. Ending one command whose client went away is `cgroup.kill` on its leaf. At its start, the executor kills and removes every dispatch cgroup an earlier incarnation left (`leftovers_swept`), and closes those dispatches `lost`.

Against the plan's "SIGTERM, then SIGKILL after 5 s": the SIGKILL is `cgroup.kill`, which reaches every process of the cgroup at once, and the wait ends as soon as the tree is empty.

### 6.4 The launcher's end of Claude Code

The launcher never signals Claude Code's process. It acts through the dispatch's cgroup, which the launcher's user owns:
- it freezes the process with `cgroup.freeze`, confirmed by `frozen 1`;
- it ends the process with `cgroup.kill`, confirmed by `populated 0`.

At its start it kills and removes every `orbital-d-*` cgroup a previous incarnation left, records them (`leftovers_swept`), and settles their dispatches from its record (`dispatch_lost`, §8.6). So in R1a the launcher's `CAP_KILL` serves the parent-death signal only.

### 6.5 The checks

No code reads or reports the services' capabilities. `orbital-launcher check` and `orbital-bridge serve --check` neither require `CAP_KILL` nor refuse it, so the code runs unchanged under AM-1. The capability checks of S-LG2 and S-LW (§4.1) are yours.

### 6.6 In short

| # | Drift | Status |
|---|---|---|
| D-1 | Both helpers clear every capability before the exec (§6.1 step 4, §6.2) | Not in the plan; decided by AM-2 |
| D-2 | The executor's grant: implied by the plan, assumed by the code (§6.2) | Stated by AM-1 |
| D-3 | With the plan's grant, the code could deliver neither the parent-death signal nor the SIGTERM. It was built to end everything through the cgroups either way (§7) | Resolved by AM-1: the plan's sequences hold as written |
| D-4 | The SIGKILL of D17 and §8.2 is `cgroup.kill`, and a frozen tree skips the SIGTERM (§6.3) | Carries out the plan's sequence within its bound; unchanged |
| D-5 | The helper builds the Landlock ruleset (§6.1 step 2) | Equivalent placement of §5.7 step 2: the rules and their order before the exec are the same. Recorded, not decided here |

## 7. The abandoned implementation

This section is the only description of the configuration you did not choose.

Before AM-1, the code was built to run under either grant. With the plan's grant, `CAP_SETUID` and `CAP_SETGID` alone, it behaved as follows:

- **Launch side.** The parent-death signal was armed and never delivered. When the launcher died, Claude Code's process kept running in its cgroup until the launcher's next start killed the cgroup. The dispatch then settled from the record (`dispatch_lost`; the task `failed`, `execution_interrupted`).
- **Worker side.** Every SIGTERM to a tool process was refused (`denied`). So there was no 5 s grace: `cgroup.kill` came at once.
- **Documents.** Until 2026-12-10, this behaviour was described in:
  - `docs/sessions.md`: "What each place needs" (the launch sandbox) and "What survives a restart" (the launcher's row);
  - the module docstrings of `orbital_core/launcher/process_owner.py` and `orbital_core/bridges/server/tool_tree.py`;
  - the docstring of `send_signal` in `orbital_core/bridges/executor/utils/process_runner.py`;
  - a comment in `TaskSupervisor._terminate`.

  §10 lists how each was aligned with AM-1.
- **Tests.** The temporary harness runs this configuration as the `setuid,setgid` variant (`nokill`): 235 test cases, beside 235 with AM-1's grant (§8.2).

**Status: unsupported.** A deployment without `CAP_KILL` is outside §5.7's supported profile. As a defence, the code keeps its handling of a refused signal: it records `denied` and kills at once. But in such a deployment, these do not hold:
- K12;
- L-5;
- UT-LAUNCH's start order;
- the SIGTERM grace of D17, §8.2 and UT-SLOT.

**Alternatives not taken** on 2026-12-10:
- **B.** Keep the plan's grant. The behaviour above, with K12's "dies with the launcher" untrue when the launcher crashes.
- **C.** Keep the grant, and have the launch sandbox's supervisor kill the launcher's whole process tree when the launcher exits (for example, a systemd service with its default kill mode). Not measured; F2 stays as in B.
- **Rejected before them:** keeping the launcher's uid as the child's saved set-user-ID. The signal then arrives without `CAP_KILL` (§5.2, third row), but `claude-run` could switch back to the launcher's uid.

## 8. Evidence for the changes

### 8.1 The kernel

These rows show that AM-1 and AM-2 work on the kernel:
- the `CAP_KILL` rows of §5.2 and §5.3: with AM-1's grant, the parent-death signal is delivered, and the executor's SIGTERM ends the tool process;
- the cleared row of §5.4: with AM-2's clearing, the executed program holds nothing.

### 8.2 G1 on the delivered code

- **The gate run.** G1's fourth run (`.tmp/r1a/runs/g1-gate-20261210T183540Z.log`, started 2026-12-10T18:35:40Z, gate exit 0) passed 1,023 tests on each of Python 3.14.10, 3.11.18 and 3.12.16. `ruff format --check`, `ruff check` and strict `mypy` were clean.
- **These are the delivered code's results.** The delivery tests on `42b98c9` found its product, harness and document digests equal to G1's (`.tmp/r1a/runs/delivery-tests-20261210T215413Z.log`).
- **Both grants ran.** 470 of the 1,023 test cases, in 55 modules, take the grant as a parameter. 235 run the launcher and the executor with `setuid,setgid,kill` (AM-1's grant), and 235 with `setuid,setgid`. The list is `.tmp/r1a/runs/collect-variants-20261210T233119Z.txt`, collected for this amendment from the same harness. All of them passed on each interpreter.
- **The tests that assert AM-1 and AM-2 directly**, each through its `[kill]` case:
  - `test_ut_launch.py::test_the_process_is_the_run_user_with_nothing_more_and_the_pins_set` (UT-LAUNCH, on the kernel stack with the fake CLI). The started process has `claude-run`'s uids and gids only; `CapInh`, `CapPrm`, `CapEff` and `CapAmb` are 0; `NoNewPrivs` is 1; and `PR_SET_PDEATHSIG` is armed with SIGKILL after the change of user.
  - `test_ut_launch_restart.py::test_the_process_dies_with_the_launcher_and_a_restart_kills_old_cgroups` (UT-LAUNCH, start order). The launcher is SIGKILLed mid-task, and with `CAP_KILL` the process is gone within 10 s. The restarted launcher kills and removes the old cgroup (the process is no longer among its pids) and records `leftovers_swept` and `dispatch_lost`. The task settles `failed` with `execution_interrupted`, and the next task succeeds.
  - `test_ut_launch_native.py`: UT-LAUNCH with a copy of `dash` as the pinned binary, under ORBITAL's own process owner and Landlock rules; six tests. Among them:
    - `test_the_launcher_holds_the_variant_grant`: `CapEff` bit 5 is set;
    - `test_the_process_is_the_run_user_with_nothing_more`: no capability, and `NoNewPrivs` 1;
    - `test_the_process_dies_with_the_launcher_only_with_cap_kill`.
  - `test_ut_slot_kernel.py::test_a_leftover_ignoring_sigterm_is_killed_after_5_seconds` (UT-SLOT). The SIGTERM is `sent`, the kill follows 4.8 s to 8 s later, and the termination is verified.
- **The other kernel-stack modules** run their whole scenarios once with each grant: IT-01 … IT-16, UT-CUTOFF, UT-EPOCH, UT-SEL, UT-HANDOFF, V1-REG and the rest.

### 8.3 Run again for this amendment

`executor_kernel_smoke.py` ran on `42b98c9` at 2026-12-10T23:32:08Z: the executor as `orbital-exec` in a delegated cgroup, outside its test profile, with tools as `orbital-tool`. The logs are `.tmp/r1a/runs/amend-executor-smoke-kill-20261210T233208Z.log` and `.tmp/r1a/runs/amend-executor-smoke-nokill-20261210T233208Z.log`. All 35 checks passed with each grant. With AM-1's grant:
- the tool command's `CapInh`, `CapPrm`, `CapEff` and `CapAmb` were `0000000000000000`, `CapBnd` was `00000000000000e0`, and `NoNewPrivs` was 1;
- the check "the tool cannot signal the executor" passed;
- the leftover's SIGTERM was delivered (`tools_signalled`: `sent` 1, `denied` 0), and its end was verified;
- after a hard kill of the executor, the restart's sweep killed the leftover cgroup and left no `orbital-tool` process.

### 8.4 The requirement

`specs/R1a.md` asks:
- in R1a-05, that "Work still running under the old root must be resolved before another root starts";
- in R1a-06, that a restart "reconcile prior process/turn identity before dispatch".

With AM-1, a crashed launcher's Claude Code process ends with it, instead of running until the next start. The reconciliation is unchanged. The specification's finding that "an abrupt stop can leave a Claude process running" (`specs/R1a.md` line 12) is the risk K12 answers.

### 8.5 Security

- **What `CAP_KILL` gives.** A service can send any signal to any process of its own sandbox, root's included. It gives no access to memory, files or credentials.
- **What it adds.** Nothing beyond the existing grant. Each service already holds `CAP_SETUID`, which lets it take any user's identity in its sandbox, and with it the right to signal that user's processes (kill(2)). `CAP_KILL` gives that right without the change of identity.
- **The launch sandbox.** It runs no agent session (S-LG2), and in R1a the launcher signals none of Claude Code's processes (§6.4).
- **Claude Code and tool commands gain nothing:**
  - AM-2 leaves them no capability;
  - `no_new_privs` stops a set-user-ID, set-group-ID or file-capability program from adding one;
  - a tool command cannot signal the executor (§8.3).

## 9. Not changed

- `plans/R1a.md`, `specs/R1a.md`, the other plans and specifications, and `CONSTRICTION.md`.
- The code's behaviour, and the two checks (§6.5).
- The departures recorded in §11.8, other than its line 1562 (§4.1, item 8).
- The temporary records under `.tmp/`: design notes, drafts and logs. They describe the work as it was done, with both grants.
- The messages of the commits made before this amendment; history is not rewritten. The message of `48e53f4` (`add: docs/sessions.md …`) explains how that document described the services' capabilities at delivery; this amendment supersedes that sentence.

## 10. Documents and comments aligned

Each file below was committed after this one, one file per commit.

| File | Where | Now |
|---|---|---|
| `docs/sessions.md` | The introduction; "What each place needs": the launcher's item (launch sandbox) and the executor's item (worker sandbox); "What survives a restart": the launcher's row | A pointer to this amendment. AM-1's grant, with the checks of §4.1. Claude Code ends with its launcher |
| `README.md` | "Status" and "Requirements" | A pointer to this amendment. The grant, in the launch and worker sandboxes' requirements |
| `orbital_core/launcher/process_owner.py` | The module docstring | The launcher's grant. The parent-death signal is delivered |
| `orbital_core/bridges/executor/utils/process_runner.py` | The module docstring, and `send_signal`'s docstring | The executor's grant. `denied` is the kernel's `EPERM` |
| `orbital_core/bridges/server/tool_tree.py` | The module docstring | The SIGTERM before the kill, which the executor's `CAP_KILL` allows |
| `orbital_core/bridges/server/task_supervisor.py` | A comment in `_terminate` | The wait, with no reference to the former grant |

The four code files changed in comments and docstrings only. The proof is in `.tmp/r1a/runs/amend-code-verify-20261210T234110Z.log`:
- with docstrings removed, each file's syntax tree is identical to `42b98c9`'s under Python 3.14.10, 3.11.18 and 3.12.16;
- nothing reads a docstring at run time;
- `ruff format --check`, `ruff check` and strict `mypy` pass on the package.

The development report (`.tmp/devsession/final-report.md`, outside the repository) records the commits.

## 11. For future development and audit

### 11.1 Verifying a grant

Read the status of the process:

```bash
grep -E '^(Cap(Inh|Prm|Eff|Bnd|Amb)|NoNewPrivs)' /proc/<pid>/status
```

`00000000000000e0` decodes as `cap_kill,cap_setgid,cap_setuid` (`capsh --decode=e0`). Expect:
- the launcher's and the executor's `CapPrm` and `CapEff` to read `00000000000000e0`;
- Claude Code's and every tool command's `CapInh`, `CapPrm`, `CapEff` and `CapAmb` to read `0000000000000000`, with `NoNewPrivs: 1`.

### 11.2 How the fixtures give the grant

As root:

```bash
setpriv --reuid=<uid> --regid=<gid> --init-groups \
  --inh-caps=-all,+setuid,+setgid,+kill --ambient-caps=-all,+setuid,+setgid,+kill \
  --bounding-set=-all,+setuid,+setgid,+kill -- <command>
```

A root-owned supervisor needs the same result:
- the three capabilities in the service's ambient set, so that they survive its exec as a non-root user;
- preferably, a bounding set of the same three.

Only this form ran here. Another supervisor's equivalent, for example systemd's `AmbientCapabilities=` and `CapabilityBoundingSet=`, is for S-LG2 and S-LW to verify.

### 11.3 The harness

`.tmp/r1a/tests/kernel_stack.py` defines `NOKILL = "setuid,setgid"`, `KILL = "setuid,setgid,kill"` and `VARIANTS = (NOKILL, KILL)`. Test ids end in `[kill]` or `[nokill]`. AM-1's grant is `KILL`. The `nokill` cases now cover only the code's handling of a refused signal. Whether later gates keep them is a question of test time; the supported profile is `KILL`.

### 11.4 R3

R3's Stop sequence (D12, §6.7) sends SIGTERM from the launcher to the Claude process. Build and test it with AM-1's grant (§4.4).

### 11.5 Records

| Record | Where |
|---|---|
| The F1–F3 measurements | `.tmp/devenv/REPORT.md` §5; `.tmp/devenv/checks/14-v-kernel-k3-*.txt` (your checkout) |
| The Phase 2 design of both helpers, and the two variants | `.tmp/r1a/notes/phase2-design.md` |
| G1's fourth run | `.tmp/r1a/runs/g1-gate-20261210T183540Z.log` |
| The delivery tests on `42b98c9` | `.tmp/r1a/runs/delivery-tests-20261210T215413Z.log` |
| The test cases by variant | `.tmp/r1a/runs/collect-variants-20261210T233119Z.txt` |
| The executor's kernel smoke run, 2026-12-10 | `.tmp/r1a/runs/amend-executor-smoke-kill-20261210T233208Z.log`, `.tmp/r1a/runs/amend-executor-smoke-nokill-20261210T233208Z.log` |
| The proof that the code edits are comment-only | `.tmp/r1a/runs/amend-code-verify-20261210T234110Z.log`, made by `.tmp/r1a/amend/verify_comment_only.py` |
| The check of this file's quotations and line numbers against the plans | `.tmp/r1a/runs/amend-quotes-20261211T000359Z.log`, made by `.tmp/r1a/amend/check_quotes.py` |
| The tests that read the documents (`test_cli1a.py`, `test_v1_reg.py`), on the aligned documents | `.tmp/r1a/runs/amend-doc-tests-20261210T234844Z.log` |
| The in-process suite on the aligned tree (27 modules, 312 tests on each of Python 3.14.10, 3.11.18 and 3.12.16; ruff and strict mypy clean) | `.tmp/r1a/runs/amend-inprocess-20261210T235032Z.log` |
| The decision | §2 of this file; development session `a88edf4a` |
