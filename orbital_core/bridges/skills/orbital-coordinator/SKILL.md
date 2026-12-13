---
name: orbital-coordinator
description: Coordinate work delegated from Codex to Claude Code through ORBITAL. Use only when the user names this skill, or asks Codex to delegate work to Claude through ORBITAL.
---

# ORBITAL coordinator

ORBITAL skill identity: revision `{{ORBITAL_SKILL_REVISION}}`, install id `{{ORBITAL_SKILL_INSTALL_ID}}`.

With this skill you hand a task to Claude Code through ORBITAL: you write a brief, submit it once to the session the user selected, follow Claude's progress, answer its questions, and report what came back. For independent work, or to go back to an earlier session, you ask the user to decide a change of session first. `reference.md`, beside this file, maps every outcome of the commands below to your next action. Follow it. No outcome there makes you submit a brief or ask for a change of session: only the user's request does, once.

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

3. Look the outcome up in `reference.md`, by the command, its exit status and the `code` it printed. While Claude works on the task the exit status is 6: follow the task as the Follow section says, until its events have ended, then read it.

4. After an unknown outcome (exit 4), never write a new brief and never take a new task id. Read the task first, with `orbital-bridge task TASK_ID`. If the host does not know the task (`unknown_task`), repeat the same command with the same brief, unchanged, adding `--resend`:

   ```
   orbital-bridge delegate --task-id TASK_ID --resend --session SESSION_ID --revision REVISION --max-wait 0 --skill-revision {{ORBITAL_SKILL_REVISION}} --skill-install-id {{ORBITAL_SKILL_INSTALL_ID}} - --heredoc <<'DELIMITER'
   BRIEF
   DELIMITER
   ```

   The command checks the brief against the retry record it kept for the task, then sends it bound to its id, session, revision, options and destination, so a resend can never start a second task or reach another session. If anything differs (`resend_mismatch`, exit 2), nothing is sent. Resend once: if the resend's outcome is unknown too, read the task again, and if the host still does not know it, stop and report; never resend a second time by yourself.

## Selection changed

A command that exits 7 with a last line of type `stopped` (reason `stale_selection` or `resend_stale`), a task closed `stale_selection`, or a request for a change of session refused `stale_selection` (`propose`, exit 5), means that the selection changed after the user authorized this brief for it; `reference.md` says `stop_and_ask`. Stop:

1. Read the selection with `orbital-bridge selection`.
2. Tell the user the task id, the session and revision the command was authorized for, the current session and revision, and the transition between them: the `stopped` line's `authorized`, `current` and `current.transition` (for a task closed before it started, the record's `claude_session_id` and `selection_revision`, and the selection you just read; for a request, its request id, the session and revision you gave it, and the selection you just read).
3. Ask whether to send the brief to the current session as a new task, keep it for a later return, or drop it; for a request, also whether to ask for the change again from the current selection.

Do nothing with the brief until the user answers. Never resubmit it by yourself, as a resend, as a new task or as a new request. Only on the user's instruction submit it again, as a new task: from step 1 of Submit once, with a new task id, for the current session and revision; or ask for the change again: from step 1 of Sessions, with a new request id.

## Follow

While Claude works on a task, follow its events: what Claude reports as it works, and what ORBITAL records of the task.

1. Read the task's events, waiting up to 25 seconds for one that needs you:

   ```
   orbital-bridge events TASK_ID --after NEXT_AFTER --follow --max-wait 25
   ```

   NEXT_AFTER is 0 the first time. It prints a line of type `event` for each event it read, in order, then a last line of type `summary`: the task's `task_status`; whether it has `settled`; its `reports_state`, `pending` while the worker's reports may still arrive, then `complete` or `incomplete`; `next_after`; and `actionable`, the events that need you.

2. Tell the user what the events say, as they come: each `milestone` briefly, by its `activity`, `summary`, the paths `changed`, the `checks` with their outcomes and the `next` step; each `blocker` at once, with what blocks Claude (`blocked_by`) and its next step; each `question` at once, with what Claude asks (`question`), the answers it offers (`options`) and why it asks (`context`), then answer it as the Questions section says before you read on. Keep the task's `handoff` event for the result. ORBITAL's own events (`task_accepted`, `session_verified`, `skill_evidence`, `task_settled`) and the worker's `skill_loaded` need no word of their own: the result covers them.

   The events that follow a reply you sent need no word of their own either (`reply`, `reply_forwarded`, `reply_served`, `reply_acknowledged`, `reply_redelivery_refused`): its receipt covers them. Tell the user at once of a `reply_not_delivered`: that reply never reached Claude, for the `reason` it gives. A `reply_used` is Claude's own statement that it used a reply: tell it briefly, by its `summary`.

3. Look the outcome up in `reference.md`: a read that ended normally (exit 0) continues here. Run the command again, with the summary's `next_after` as NEXT_AFTER, while the task has not settled, while its `reports_state` is `pending`, or when the run printed an event: a run returns at once when nothing more will come. Otherwise the task's events have ended: read the task with `orbital-bridge task TASK_ID`, and look its outcome up in `reference.md`.

## Questions

Claude may ask you a question while it works: a `question` event, which `events` returns at once. Tell the user at once, as the Follow section says, and answer it here.

Answer only within the authority the user already gave you: what the brief and the user's instructions already decide. For anything else, ask the user first, and answer with what they say. A reply only answers the question: never use one to approve a change of session, which only the user decides, in ORBITAL (the Sessions section).

1. Get a delimiter and a reply id for this reply:

   ```
   orbital-bridge reply --print-delimiter
   ```

   It prints one line with `delimiter` and `reply_id`.

2. Send the reply once, as a single shell command: the first line below with the task id, the question's `event_id`, and the two values printed in place of TASK_ID, EVENT_ID, REPLY_ID and DELIMITER, then the reply, then the delimiter alone on the last line. Nothing goes before or after it, as for a submission: ORBITAL takes a reply only in this form.

   ```
   orbital-bridge reply TASK_ID --question EVENT_ID --reply-id REPLY_ID - --heredoc <<'DELIMITER'
   REPLY
   DELIMITER
   ```

   The first line it prints names the reply id. Keep the reply id and the reply in this conversation: a reply sent again needs the same bytes.

3. Look the outcome up in `reference.md`, by the command, its exit status and the `code` it printed. Once the host service holds the reply, check that Claude's side received it:

   ```
   orbital-bridge receipt TASK_ID REPLY_ID --wait-for acknowledged
   ```

   It prints the reply's receipt: each level the reply reached, with its time (`accepted`, `forwarded`, `served`, `acknowledged`, `used`, or `not_delivered` with its reason), and the highest, `level`. `acknowledged` shows that Claude's side received the reply; `used` is Claude's own statement that it used it. If the level is not reached within the wait (exit 6), go on following the task, and read the receipt again after its next events.

4. After an unknown outcome (exit 4), run the same command once more, unchanged: the same reply id and the same reply. ORBITAL keeps a reply once per reply id, so the same reply sent again is never delivered twice, and a changed one is refused (`reply_id_conflict`). Never send the reply under a new reply id. If the outcome is unknown again, or the host service cannot tell whether the reply reached Claude (`reply_outcome_unknown`), report that it may have reached Claude, and send nothing more for the question by yourself.

When the task has ended before the reply reached it (`task_settled`), the reply reaches nothing. Tell the user, and offer a linked follow-up: a new task that carries the work on with the answer, written as the Brief section says and submitted as the Submit once section says, with `--follow-up-of` and the ended task's id in the submission:

```
orbital-bridge delegate --task-id TASK_ID --session SESSION_ID --revision REVISION --follow-up-of ENDED_TASK_ID --max-wait 0 --skill-revision {{ORBITAL_SKILL_REVISION}} --skill-install-id {{ORBITAL_SKILL_INSTALL_ID}} - --heredoc <<'DELIMITER'
BRIEF
DELIMITER
```

Submit it only if the user asks for it.

## Result

When the task has settled, and you have followed its events to their end as the Follow section says, report to the user:

- its `status` and Claude's `response`, and, for a task that did not succeed, its `error` code and message;
- the denials, as denials: each tool in `executor_report.permission_denials` with its count. A denial is something Claude asked to do and was not allowed to do;
- the hand-off evidence, from the task's `handoff` event: its `summary`, the `files` that hold the result, and its `checks` with their outcomes. It is the worker's own account, not proof;
- the worker's statement about the objective, that event's `objective`: `met`, `unmet` with its `reason`, or `not_stated`. Without a `handoff` event the worker made no statement: say so;
- the checks still open: what the brief's acceptance evidence asks for that the response and the hand-off evidence do not show, and each `worker_skill` label (`installed`, `selected`, `invoked`) that is not `verified`, reported as it is, never as a pass;
- when the task's `reports_state` is `incomplete`, that some of the worker's reports may be missing.

A run that `succeeded` with denials and without a `met` statement is an objective that may be unmet: report it as such. `succeeded` is Claude Code's own report that it finished, not proof that the work is done: judge the work by its acceptance evidence.

## Sessions

Every brief goes to the selected session unless the user decides otherwise. Ask the user for another session only for independent work, which needs a fresh session, or to return to an earlier session. The user decides in ORBITAL, not in this conversation, and you wait for that decision; a return to an earlier session always needs a new one. Claude works on one task at a time: while a task you submitted runs, submit nothing else. Never submit the proposed work yourself: ORBITAL starts it in that session once the change is made.

1. Get a delimiter, a request id and the current selection:

   ```
   orbital-bridge propose --print-delimiter
   ```

   It prints one line with `delimiter`, `request_id`, `session_id` and `revision`.

2. Write the brief for the work as the Brief section says, and a purpose: one line saying why the work needs that session. Tell the user the purpose and the present session, `session_id` at `revision`. Then ask for the change as a single shell command, in the same form as a submission: the first line below with the values in place of PURPOSE (in single quotes, with no single quote inside), REQUEST_ID, SESSION_ID and REVISION, then the brief, then the delimiter alone on the last line, with nothing before or after it. While no session is selected (`session_id` null, `revision` 0), leave out `--session SESSION_ID`.

   - For independent work, a new session, whose first task is the brief:

     ```
     orbital-bridge propose create --purpose PURPOSE --request-id REQUEST_ID --session SESSION_ID --revision REVISION - --heredoc <<'DELIMITER'
     BRIEF
     DELIMITER
     ```

   - To return to an earlier session, TARGET_SESSION_ID, a switch to it: the brief is the next input that session gets, which every switch needs:

     ```
     orbital-bridge propose switch TARGET_SESSION_ID --purpose PURPOSE --request-id REQUEST_ID --session SESSION_ID --revision REVISION - --heredoc <<'DELIMITER'
     BRIEF
     DELIMITER
     ```

   The first line it prints names the request id: keep it.

3. Look the outcome up in `reference.md`: a request the command printed by its `state`, anything else by the command, its exit status and the `code` it printed. While the request waits for the user's decision, wait with:

   ```
   orbital-bridge propose status REQUEST_ID --wait
   ```

   It prints the request, then again each time its state changes, and ends once the request is closed: look its last line up. If your tool stops it before it ends, run it again.

What the outcomes mean, as `reference.md` details them:

- **Approved**: report the signed cutoff, `decision.execution_cutoff_at`, and that the first task starts only when the current work has ended, with the time then left until the cutoff.
- **Applied**: the change was made, and the brief runs in that session as the request's first task, `first_task_id`. Report the selection, follow that task as step 3 of Submit once says, with `first_task_id` as its task id, and report its result. Never submit the brief again.
- **`cutoff_passed`**: the cutoff passed before the current work ended, so the change was not made. Report it, and never submit the brief again to restart the clock: a new request needs a new decision.
- **Refused, aborted or left uncertain** (`failed`, `cancelled`): report the selection and whether the brief may have reached the new session, from the first task's `delivery`: `not_released`; `provider_error`, which means it reached the provider and failed; or `unknown`. Never resubmit the brief by yourself.
- **Superseded by a restart** (`pending` again, with `superseded_decision_ids`): tell the user, and wait for their new decision.
- **A task failed `not_started`** with `host_restarted`: report it; whether to submit the brief again is the user's call.
- **Closed after a restore** (`unknown`): its first task may already have run. Report it, and ask for a change again only on the user's instruction.
- **Denied**: keep working in the current session, and never submit the proposed work.

If the user tells you to drop a request that is still `pending` or `approved`, withdraw it, as a command alone:

```
orbital-bridge propose withdraw REQUEST_ID
```
