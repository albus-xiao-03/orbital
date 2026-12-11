---
name: orbital-coordinator
description: Coordinate work delegated from Codex to Claude Code through ORBITAL. Use only when the user names this skill, or asks Codex to delegate work to Claude through ORBITAL.
---

# ORBITAL coordinator

ORBITAL skill identity: revision `{{ORBITAL_SKILL_REVISION}}`, install id `{{ORBITAL_SKILL_INSTALL_ID}}`.

With this skill you hand a task to Claude Code through ORBITAL: you write a brief, submit it once to the session the user selected, and report what came back. `reference.md`, beside this file, maps every outcome of the commands below to your next action. Follow it. No outcome there makes you submit a brief: only the user's request does, once.

## Activation

Use this skill only when the user names it in a message, or asks you to delegate work to Claude through ORBITAL. Then:

1. Check that the installed files of this skill are the ones registered with ORBITAL's host service, and that no other copy of it can be loaded instead:

   ```
   orbital-bridge skills check --skill orbital-coordinator --revision {{ORBITAL_SKILL_REVISION}} --install-id {{ORBITAL_SKILL_INSTALL_ID}}
   ```

2. Read the selection:

   ```
   orbital-bridge selection
   ```

3. Report both results to the user: the check's `result`, with every problem and shadow it lists, and the engagement, the selected session and its revision, and the working state.

## Brief

Write the brief from this template. Its first line is exactly the first line below: it tells Claude to load the ORBITAL worker skill. Write the four sections yourself, from what the user asked; no tool fills anything in.

```text
Use the orbital:orbital-worker skill: this task is delegated to you through ORBITAL.

## Requested outcome

## Workspace

## Constraints

## Acceptance evidence
```

- **Requested outcome**: what Claude is to achieve, stated as a result.
- **Workspace**: the repository, the branch as the user set it, and the paths involved.
- **Constraints**: what Claude must not do or change, and the limits the user gave.
- **Acceptance evidence**: what Claude must show for the outcome to count: the commands to run, the checks to pass, the files to point to.

Never write the brief into a file in the workspace. It goes to `delegate` on standard input, in the here-document of the next section, and is sent exactly as you wrote it. Keep it in this conversation: a resend needs the same bytes.

## Submit once

1. Get a delimiter, a task id and the current selection for this brief:

   ```
   orbital-bridge delegate --print-delimiter
   ```

   It prints one line with `delimiter`, `task_id`, `session_id` and `revision`.

2. Submit the brief once, as a single shell command: the first line below with those four values in place of DELIMITER, TASK_ID, SESSION_ID and REVISION, then the brief, then the delimiter alone on the last line. Nothing goes before or after it: no `cd`, no pipe, no second command, no other quoting. ORBITAL takes a brief only in this form.

   ```
   orbital-bridge delegate --task-id TASK_ID --session SESSION_ID --revision REVISION --max-wait 0 --skill-revision {{ORBITAL_SKILL_REVISION}} --skill-install-id {{ORBITAL_SKILL_INSTALL_ID}} - --heredoc <<'DELIMITER'
   BRIEF
   DELIMITER
   ```

   The first line it prints names the task id: keep it before anything else.

3. Look the outcome up in `reference.md`, by the command, its exit status and the `code` it printed. While Claude works on the task the exit status is 6: wait with `orbital-bridge task TASK_ID --max-wait 25`, again each time it exits 6, until the task settles.

4. After an unknown outcome (exit 4), never write a new brief and never take a new task id. Read the task first, with `orbital-bridge task TASK_ID`. If the host does not know the task (`unknown_task`), repeat the same command with the same brief, unchanged, adding `--resend`:

   ```
   orbital-bridge delegate --task-id TASK_ID --resend --session SESSION_ID --revision REVISION --max-wait 0 --skill-revision {{ORBITAL_SKILL_REVISION}} --skill-install-id {{ORBITAL_SKILL_INSTALL_ID}} - --heredoc <<'DELIMITER'
   BRIEF
   DELIMITER
   ```

   The command checks the brief against the retry record it kept for the task, then sends it bound to its id, session, revision, options and destination, so a resend can never start a second task or reach another session. If anything differs (`resend_mismatch`, exit 2), nothing is sent. Resend once: if the resend's outcome is unknown too, read the task again, and if the host still does not know it, stop and report; never resend a second time by yourself.

## Selection changed

A command that exits 7 with a last line of type `stopped` (reason `stale_selection` or `resend_stale`), or a task closed `stale_selection`, means that the selection changed after the user authorized this brief for it; `reference.md` says `stop_and_ask`. Stop:

1. Read the selection with `orbital-bridge selection`.
2. Tell the user the task id, the session and revision the command was authorized for, the current session and revision, and the transition between them: the `stopped` line's `authorized`, `current` and `current.transition` (for a task closed before it started, the record's `claude_session_id` and `selection_revision`, and the selection you just read).
3. Ask whether to send the brief to the current session as a new task, keep it for a later return, or drop it.

Do nothing with the brief until the user answers. Never resubmit it by yourself, as a resend or as a new task. Only on the user's instruction submit it again, as a new task: from step 1 of Submit once, with a new task id, for the current session and revision.

## Result

When the task has settled, report to the user:

- its `status` and Claude's `response`, and, for a task that did not succeed, its `error` code and message;
- the denials, as denials: each tool in `executor_report.permission_denials` with its count. A denial is something Claude asked to do and was not allowed to do;
- the worker's statement about the objective, `worker_claims.objective`: `met`, `unmet` with its `reason`, or `not_stated` (`worker_claims` is null when the worker sent no report);
- the checks still open: what the brief's acceptance evidence asks for that the response does not show, and each `worker_skill` label (`installed`, `selected`, `invoked`) that is not `verified`, reported as it is, never as a pass.

A run that `succeeded` with denials and without a `met` statement is an objective that may be unmet: report it as such. `succeeded` is Claude Code's own report that it finished, not proof that the work is done: judge the work by its acceptance evidence.
