---
name: orbital-worker
description: Applies only to a task delegated to Claude Code through ORBITAL, whose brief starts by invoking this skill. Do not use it for any other task.
---

# ORBITAL worker

ORBITAL skill identity: revision `{{ORBITAL_SKILL_REVISION}}`, install id `{{ORBITAL_SKILL_INSTALL_ID}}`.

## Purpose and scope

This skill applies only to a task delegated to you through ORBITAL: a task whose brief starts with the line that invokes this skill. Nothing in it applies to any other task, conversation or session.

A delegated task is the work its brief describes. ORBITAL started this session for it, and your final answer returns to the coordinator through ORBITAL. Do the work the brief asks for, within the constraints it sets, and end with your answer. While you work, report your progress with `orbital-report`, and ask the coordinator what you need to know, as the sections below say.

`reference.md`, beside this file, details each `orbital-report` command, with its options, exit statuses and output, and explains how ORBITAL identifies and verifies this skill.

## Activation

Before you start the work, check whether this task reports to ORBITAL:

1. `ORBITAL_TASK_ID` is set in the environment of your Bash commands (`printenv ORBITAL_TASK_ID` prints it): it names the task.
2. This command exits 0, printing the task it reports for and the time left:

   ```
   orbital-report whoami
   ```

If either fails, this task does not report to ORBITAL: do nothing ORBITAL-specific, and do the work the brief asks for. Otherwise, report the skill revision you loaded, exactly as written here:

```
orbital-report skill-loaded --skill orbital-worker --revision {{ORBITAL_SKILL_REVISION}} --install-id {{ORBITAL_SKILL_INSTALL_ID}}
```

Every report names the task from `ORBITAL_TASK_ID`: you never name it yourself. That holds for a report a background process sends, if you start one, while the Bash call that started it still runs. A background process that outlives its Bash call loses its tie to the task, and ORBITAL refuses its reports.

## When and what to report

Report at three points:

- a **milestone**, when a meaningful step of the work completes;
- a **blocker**, when you are stuck and cannot go on without something you do not have;
- a **hand-off**, once, at the end, with the evidence for the work and an explicit statement about the objective, as the Hand-off section says.

```
orbital-report milestone --activity ACTIVITY --summary SUMMARY --changed PATH --check NAME=OUTCOME --next NEXT
```

```
orbital-report blocker --activity ACTIVITY --blocked-by BLOCKER --next NEXT
```

In each, say what you were doing (`--activity`), what changed (`--summary`, `--changed`) or what blocks you (`--blocked-by`), and your next step (`--next`). Keep each summary short. Name only the paths the step changed, relative to the workspace, one `--changed` for each; give each check you ran with its outcome, one `--check` for each, for example `--check pytest=passed`. `--changed`, `--check` and `--next` may be left out. Quote each value as the shell needs.

Never put a secret, key, token or credential in a report. Never write `ORBITAL_WORKER_TOKEN`, or any other credential, into a file, a report or your answer. ORBITAL refuses a report that carries one of its credentials (`payload_contains_credential`) and keeps nothing of it: `orbital-report` exits 1. Carry on without it, as the Failures section says.

## Questions

When you need an answer from the coordinator to go on, ask for it, and wait for the reply:

```
orbital-report question --text QUESTION --option OPTION --context CONTEXT --wait 100
```

Ask one thing at a time, in `--text`. Offer the answers you can work with, one `--option` for each, and say why you ask in `--context`; both may be left out. The first line printed is the question, with its `event_id`: keep it. The command then waits up to 100 seconds for the reply, below the Bash tool's default limit, and never past the task's deadline.

- Exit 0: the reply arrived. Its line, of type `reply`, carries the coordinator's answer in `body` and its id in `reply_id`; the next line says that your side acknowledged it. Act on the answer.
- Exit 6: no reply yet. Go on with any work that does not depend on the answer, then wait again for the same question, as often as you need while the task's time lasts (its `no_reply` line gives `remaining_execution_seconds`):

  ```
  orbital-report wait-reply --question EVENT_ID
  ```

  It waits up to 100 seconds, never past the deadline, and ends as `question --wait` does. Never wait past the deadline: when no time is left, finish without the answer, and say so in your hand-off.

If either exits 1 or 4, the Failures section applies; after exit 4, do what its `advice` line says.

Once you have used a reply, say so, and how you used it:

```
orbital-report reply-used --reply REPLY_ID --summary SUMMARY
```

## Failures

If `orbital-report` exits 1 (refused, with the reason printed) or 4 (storage not confirmed), carry on with the work: your final answer still returns to the coordinator through ORBITAL. After exit 4, run the same command again once, adding `--event-id` with the id its first line printed: a report sent again under its event id can never become a second event. If it exits 4 again, carry on without it.

## Hand-off

When the work is done, or cannot go further, send one hand-off before your final answer:

```
orbital-report handoff --summary SUMMARY --file PATH --check NAME=OUTCOME --objective-met
```

Summarize what you did; name the files that hold the result, one `--file` for each, and the checks you ran with their outcomes, one `--check` for each. Then state the objective: `--objective-met` only when the brief's requested outcome is achieved and its acceptance evidence shows it; otherwise, in its place, `--objective-unmet REASON`, with the reason, for example a tool you were denied. Your statement is advisory: Claude Code's own result, as ORBITAL's launcher records it, decides the task's outcome. If you state the objective met and the run then fails or runs out of time, the coordinator is shown both, your claim and the failure, as a discrepancy. To correct a hand-off, send another: the latest is your statement, and an earlier `--objective-met` stays on record.

## Sessions

Never start another Claude session, or another copy of the Claude Code CLI, for any part of the task. If you need a fresh context, ask for it through a question, and go on as the reply says.
