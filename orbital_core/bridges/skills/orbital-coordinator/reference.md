# ORBITAL coordinator: reference

This file belongs to the `orbital-coordinator` skill. Its digest and size are registered with ORBITAL's host service with the rest of the skill, so `orbital-bridge skills check` reports any change to it.

## Next actions

The table below is machine-readable.

- `outcomes` says what to do after a command. Take the entries with the command you ran (`delegate --print-delimiter`, `propose --print-delimiter` and `reply --print-delimiter` for those forms; `delegate` for a resend too; `propose` for `propose create` and `propose switch`) and its exit status (`exit`). An entry that names a `code` applies when the last line printed with an `error` carries that `code`; for `skills check`, an entry that names a `result` applies when its last line prints that `result`. An entry that also names `after` applies only right after that outcome for the same task, request or reply, and is chosen over the same entry without `after`; in `after`, `delegate --resend` is a resend, `delegate` a submission without `--resend`, `propose` a request for a change of session, and `reply` a reply. When no such entry applies, the entry that names neither applies.
- `states` says what a task record or a request means, wherever you read one: a task by its `status` and its `error`'s `code` (`deferred`: a task whose `deferred` is not null, which waits for capacity before it starts), a request by its `state` (`superseded`: a request in `pending` whose `superseded_decision_ids` is not empty). The same rule picks the entry. When the last line a command printed holds a request (`request`), the request's entry here applies, whatever the exit status: `outcomes` names `propose` and its forms only for what they print without a request. When that line is a `deferred` line, the entry of a deferred task applies.

`next` is your next action:

- `run_selection`: run `orbital-bridge selection` next;
- `report`: report the result to the user;
- `continue`: go on with the next step of the `SKILL.md` section you are following;
- `read_task`: run `orbital-bridge task TASK_ID`, with the task id the first line printed, and look its outcome up here;
- `follow_task`: follow the task as the Follow section of `SKILL.md` says: run `orbital-bridge events TASK_ID --after NEXT_AFTER --follow --max-wait 25`, with the task's id and NEXT_AFTER 0, look each run's outcome up here, tell the user what its events say, and run it again from its summary's `next_after` until the task's events have ended; then run `orbital-bridge task TASK_ID` and look its outcome up here;
- `resend`: run this task's submission again: the same command, unchanged, with `--resend` added after the task id, and the same brief on standard input; look its outcome up here;
- `read_request`: run `orbital-bridge propose status REQUEST_ID`, with the request id the first line printed, and look its outcome up here;
- `wait_for_request`: tell the user what `say` says, then run `orbital-bridge propose status REQUEST_ID --wait`, with the request's `request_id`; it prints the request, then again each time its state changes, and ends once the request is closed: look its last line up here; if your tool stops it before it ends, run it again;
- `follow_first_task`: tell the user what `say` says, then follow the request's first task as `follow_task` says, with the request's `first_task_id` as its id: `orbital-bridge events FIRST_TASK_ID --after NEXT_AFTER --follow --max-wait 25` until its events have ended, then `orbital-bridge task FIRST_TASK_ID`, and look its outcome up here: that task is the request's brief, which ORBITAL started in the new session;
- `report_delivery`: run `orbital-bridge selection`, then `orbital-bridge task FIRST_TASK_ID`, with the request's `first_task_id`; report the request's `state` and `closed_reason`, the selection, and whether the brief may have reached the new session, from that task's `delivery` (`not_released`: it was not released to Claude; `provider_error`: it reached the provider and failed; `unknown`: it may have reached Claude; `admitted`: Claude took it in), or, when the host service does not know the task (`unknown_task`), that the first task was never created and the brief reached nothing; then do nothing more for this request until the user answers;
- `check_receipt`: run `orbital-bridge receipt TASK_ID REPLY_ID --wait-for acknowledged`, with the reply's task id and the reply id its first line printed, and look its outcome up here;
- `resend_reply`: send this reply again: the same command, unchanged, with the same reply id and the same reply on standard input, once; look its outcome up here;
- `offer_follow_up`: tell the user what `say` says, and offer a linked follow-up: a new task that carries the work on with the answer, written as the Brief section of `SKILL.md` says and submitted as its Submit once section says, with `--follow-up-of` and the ended task's id added; submit it only if the user asks for it, and do nothing more for this reply;
- `stop_and_ask`: stop, and do what the Selection changed section of `SKILL.md` says: read the selection, tell the user what changed, ask what to do with the brief, and do nothing with it until the user answers;
- `stop_and_report`: report the outcome, with everything the command printed about it, and do nothing more for this request until the user answers.

`say` tells you what the outcome means and what to tell the user. Nothing here makes you submit a brief or ask for a change of session by yourself: `resend` sends the same brief again under the same task id, checked against its retry record, once, and only after the host service said that it never received it; `resend_reply` sends the same reply again under the same reply id, once, and ORBITAL never delivers a reply twice; `offer_follow_up` only offers a new task, which you submit only if the user asks for it.

```json
{
  "format": 2,
  "skill": "orbital-coordinator",
  "outcomes": [
    {
      "command": "skills check",
      "exit": 0,
      "result": "match",
      "next": "run_selection",
      "say": "The installed files match the registered ones and no other copy was found."
    },
    {
      "command": "skills check",
      "exit": 1,
      "result": "mismatch",
      "next": "stop_and_report",
      "say": "Report the problems listed: the installed files differ from the registered ones, or no registration names this install id. The user reinstalls the skill."
    },
    {
      "command": "skills check",
      "exit": 1,
      "result": "shadowed",
      "next": "stop_and_report",
      "say": "Report the shadows listed: another copy of this skill can be loaded instead of this one. The user decides which copy to remove."
    },
    {
      "command": "skills check",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was checked."
    },
    {
      "command": "skills check",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached: the outcome of the check is unknown."
    },
    {
      "command": "skills check",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the request: report the refusal code printed."
    },
    {
      "command": "selection",
      "exit": 0,
      "next": "report",
      "say": "Report the engagement, the selected session and its revision, and the working state."
    },
    {
      "command": "selection",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was read."
    },
    {
      "command": "selection",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached: the selection is unknown."
    },
    {
      "command": "selection",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the request: report the refusal code printed."
    },
    {
      "command": "delegate --print-delimiter",
      "exit": 0,
      "next": "continue",
      "say": "Use the delimiter, task id, session and revision it printed in the submission, exactly as printed."
    },
    {
      "command": "delegate --print-delimiter",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was read or sent."
    },
    {
      "command": "delegate --print-delimiter",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached: the selection is unknown, so nothing can be submitted for it."
    },
    {
      "command": "delegate --print-delimiter",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the request: report the refusal code printed. Nothing was submitted."
    },
    {
      "command": "delegate",
      "exit": 0,
      "next": "report",
      "say": "The task settled and Claude Code reported that it finished: report the result as the Result section of `SKILL.md` says."
    },
    {
      "command": "delegate",
      "exit": 1,
      "next": "report",
      "say": "The task failed: report its error code and message, and the result as the Result section of `SKILL.md` says."
    },
    {
      "command": "delegate",
      "exit": 1,
      "code": "not_started",
      "next": "report",
      "say": "Nothing was started for the task: `host_restarted` in the message means that the host service restarted before the task started, and `report_capacity` that the task waited for capacity longer than the host allows. Report it. Whether to submit the brief again is the user's call: never resubmit it by yourself."
    },
    {
      "command": "delegate",
      "exit": 3,
      "next": "report",
      "say": "The task ran out of time, as the Claude side confirmed: report it, and the result as the Result section of `SKILL.md` says."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "authority_revoked",
      "next": "stop_and_ask",
      "say": "The authority the task was submitted under no longer holds (the coordinator credential was rotated, or the engagement was closed): nothing runs for this brief."
    },
    {
      "command": "delegate",
      "exit": 6,
      "next": "follow_task",
      "say": "The task was taken in, and Claude is working on it or about to."
    },
    {
      "command": "delegate",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error, or retry records that cannot be used: report the error printed. Nothing was sent."
    },
    {
      "command": "delegate",
      "exit": 2,
      "code": "resend_mismatch",
      "next": "stop_and_report",
      "say": "The resend differs from what was first submitted under this task id (the message names what differs), or no retry record of the task is left: nothing was sent. Never change the brief to make it match, and never submit it under a new task id by yourself."
    },
    {
      "command": "delegate",
      "exit": 4,
      "next": "read_task",
      "say": "The outcome is unknown: the brief may or may not have reached the host service. Never write a new brief and never take a new task id."
    },
    {
      "command": "delegate",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the task, or closed it before it started: report the code and message printed. Nothing runs for this brief; never resubmit it by yourself."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "server_busy",
      "next": "stop_and_report",
      "say": "Claude's selected session is busy (the reason printed: `working`, `draining`, `activating` or `transition_pending`; or `report_capacity`: a task submitted earlier waits for capacity before it starts, and no new task is taken in until it has started or closed), so the task was not taken in and nothing runs for this brief. Work already running goes on, and a task you submitted earlier can still be read by its id. Never resubmit this brief by yourself, under this task id or another: tell the user it was not sent, and submit it again only when the user says so."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "task_id_conflict",
      "next": "stop_and_report",
      "say": "This task id was already used with another brief or other options: nothing new runs. Report it; never submit the brief under another task id by yourself."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "follow_up_not_settled",
      "next": "stop_and_report",
      "say": "The task that `--follow-up-of` names is not a settled task of this engagement (it is unknown, still running, of another engagement, or this task itself): nothing was taken in. Report it; never submit the brief again by yourself."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "no_selection",
      "next": "stop_and_report",
      "say": "No Claude session is selected for the engagement: report it. Only the user selects a session."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "selection_held",
      "next": "stop_and_report",
      "say": "A hold stops new tasks on the selected session: report it, with the message printed. Nothing runs for this brief."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "attestation_missing",
      "next": "stop_and_report",
      "say": "The host service found no attestation of this command: it was not run in the form the Submit once section of `SKILL.md` shows, or not from this conversation. Report it; nothing runs for this brief."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "invalid_request",
      "next": "stop_and_report",
      "say": "The host service found the submission invalid (an engagement bound to this conversation needs the task id, the session and the revision on every submission): report the message printed. Nothing runs for this brief."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "payload_too_large",
      "next": "stop_and_report",
      "say": "The brief is larger than the host service takes: nothing was sent. Report it; shortening the brief is the user's call."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "payload_contains_credential",
      "next": "stop_and_report",
      "say": "The brief carries one of ORBITAL's credentials, so it was refused: by the client, before anything was sent, or by the host service, which keeps a receipt of the refusal, its time and the brief's digest only, for 24 hours. Nothing runs for this brief and nothing else of it was kept. Report it; never send this brief again, and write one without the credential, as a new task, only if the user asks."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "storage_unavailable",
      "next": "stop_and_report",
      "say": "A part of ORBITAL the task needs is unavailable (the code names which), so the task was not taken in. Report it; never resubmit it by yourself."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "launcher_unreachable",
      "next": "stop_and_report",
      "say": "A part of ORBITAL the task needs is unavailable (the code names which), so the task was not taken in. Report it; never resubmit it by yourself."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "executor_unreachable",
      "next": "stop_and_report",
      "say": "A part of ORBITAL the task needs is unavailable (the code names which), so the task was not taken in. Report it; never resubmit it by yourself."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "relay_unreachable",
      "next": "stop_and_report",
      "say": "A part of ORBITAL the task needs is unavailable (the code names which), so the task was not taken in. Report it; never resubmit it by yourself."
    },
    {
      "command": "delegate",
      "exit": 5,
      "code": "capability_missing",
      "next": "stop_and_report",
      "say": "ORBITAL's host service lacks a capability this command needs (the message names it): nothing was sent. Report it."
    },
    {
      "command": "delegate",
      "exit": 7,
      "code": "stale_selection",
      "next": "stop_and_ask",
      "say": "The selection changed after the user authorized this brief for it: the host service refused the task, or took it in and closed it before it started (a task that waited for capacity is closed so when it is released). Nothing was sent to Claude, and nothing runs anywhere."
    },
    {
      "command": "delegate",
      "exit": 7,
      "code": "resend_stale",
      "next": "stop_and_ask",
      "say": "This task was already refused for a changed selection, and a resend never retargets: nothing was sent."
    },
    {
      "command": "task",
      "exit": 0,
      "next": "report",
      "say": "The task settled and Claude Code reported that it finished: report the result as the Result section of `SKILL.md` says."
    },
    {
      "command": "task",
      "exit": 1,
      "next": "report",
      "say": "The task failed: report its error code and message, and the result as the Result section of `SKILL.md` says."
    },
    {
      "command": "task",
      "exit": 1,
      "code": "not_started",
      "next": "report",
      "say": "Nothing was started for the task: `host_restarted` in the message means that the host service restarted before the task started, and `report_capacity` that the task waited for capacity longer than the host allows. Report it. Whether to submit the brief again is the user's call: never resubmit it by yourself."
    },
    {
      "command": "task",
      "exit": 3,
      "next": "report",
      "say": "The task ran out of time, as the Claude side confirmed: report it, and the result as the Result section of `SKILL.md` says."
    },
    {
      "command": "task",
      "exit": 5,
      "code": "stale_selection",
      "next": "stop_and_ask",
      "say": "The host service answered that the selection changed after the user authorized this task: nothing runs for this brief."
    },
    {
      "command": "task",
      "exit": 7,
      "code": "stale_selection",
      "next": "stop_and_ask",
      "say": "The task was taken in, then closed before it started because the selection had changed (a task that waited for capacity is closed so when it is released): nothing ran, and nothing runs anywhere."
    },
    {
      "command": "task",
      "exit": 5,
      "code": "authority_revoked",
      "next": "stop_and_ask",
      "say": "The authority the task was submitted under no longer holds (the coordinator credential was rotated, or the engagement was closed): nothing runs for this brief."
    },
    {
      "command": "task",
      "exit": 6,
      "next": "follow_task",
      "say": "The task was taken in, and Claude is working on it or about to."
    },
    {
      "command": "task",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was read."
    },
    {
      "command": "task",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached, or its answer did not verify: the task's outcome is still unknown. Keep the task id, never write a new brief, and read the task again when the user asks."
    },
    {
      "command": "task",
      "exit": 4,
      "code": "outcome_unknown",
      "next": "stop_and_report",
      "say": "The host service could not establish the task's outcome: the brief may have reached Claude, and whether it ran is unknown. Report it, with its error message, and keep the task id. Never resubmit the brief by yourself."
    },
    {
      "command": "task",
      "exit": 4,
      "code": "unknown_task",
      "after": {
        "command": "delegate",
        "exit": 4
      },
      "next": "resend",
      "say": "The host service never received the task: submit the same brief again under the same task id, as a resend."
    },
    {
      "command": "task",
      "exit": 4,
      "code": "unknown_task",
      "after": {
        "command": "delegate --resend",
        "exit": 4
      },
      "next": "stop_and_report",
      "say": "The host service still has no task with this id after the resend: the brief has not reached it. Report it, with the task id; whether to try again is the user's call. Never resend again, and never submit the brief under a new task id by yourself."
    },
    {
      "command": "task",
      "exit": 4,
      "code": "unknown_task",
      "next": "stop_and_report",
      "say": "The host service has no task with this id: report it. Never submit a brief for it by yourself."
    },
    {
      "command": "task",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the read, or closed the task before it started: report the code and message printed. Nothing runs for this brief; never resubmit it by yourself."
    },
    {
      "command": "task",
      "exit": 5,
      "code": "selection_held",
      "next": "stop_and_report",
      "say": "The task was closed before it started because a hold was opened: nothing ran. Report it, with the message printed."
    },
    {
      "command": "task",
      "exit": 5,
      "code": "payload_contains_credential",
      "next": "stop_and_report",
      "say": "The host service refused this task's brief, which carried one of ORBITAL's credentials: nothing ran, and the host service kept only the receipt printed, the refusal's time and the brief's digest. Report it; never send this brief again, with `--resend` or otherwise."
    },
    {
      "command": "events",
      "exit": 0,
      "next": "continue",
      "say": "The read ended: an event that needs you arrived, the task's events ended, or the wait did. Tell the user what the events say, then read on or read the task, as the Follow section says. A `deadline_reached` event does not end the task: report no timeout before its `task_settled` and `termination`. When the summary lists `gaps`, the host service no longer holds those of the task's events, and the read went on past them: tell the user which are missing, as the Recovery section says."
    },
    {
      "command": "events",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was read."
    },
    {
      "command": "events",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached for the whole wait, or its answer was not valid: what the task did meanwhile is unknown, not failed. Keep the task id and the last `next_after`, never write a new brief, and follow the task again when the user asks."
    },
    {
      "command": "events",
      "exit": 4,
      "code": "unknown_task",
      "next": "stop_and_report",
      "say": "The host service has no task with this id: report it. Never submit a brief for it by yourself."
    },
    {
      "command": "events",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the read: report the code and message printed."
    },
    {
      "command": "events",
      "exit": 5,
      "code": "cursor_expired",
      "next": "stop_and_report",
      "say": "The host service no longer holds the task's events after your cursor, and the read the client made again from the recovery cursor the host named was refused too: those events cannot be read now. Report it, with the message. The task's record still says how it ended: `orbital-bridge task TASK_ID` reads it."
    },
    {
      "command": "events",
      "exit": 5,
      "code": "too_many_waiters",
      "next": "stop_and_report",
      "say": "The host service refused the read at once: it was answering as many requests as it takes, or holding as many waiting reads of events for the coordinator credential as `ORBITAL_EVENT_MAX_WAITERS` allows, other follows of yours among them. Nothing was read, and the task goes on meanwhile. Report it, with the message. Keep the task id and the last `next_after`, and follow the task again when the user asks."
    },
    {
      "command": "reply --print-delimiter",
      "exit": 0,
      "next": "continue",
      "say": "Use the delimiter and the reply id it printed in the reply, exactly as printed."
    },
    {
      "command": "reply --print-delimiter",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage error: report the error printed. Nothing was read or sent."
    },
    {
      "command": "reply",
      "exit": 0,
      "next": "check_receipt",
      "say": "The host service holds the reply: taken in now, or already held under this reply id with the same reply. Tell the user it was sent, then check that Claude's side received it."
    },
    {
      "command": "reply",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was sent."
    },
    {
      "command": "reply",
      "exit": 4,
      "next": "resend_reply",
      "say": "The outcome is unknown: the reply may or may not have reached the host service. Never write a new reply and never take a new reply id."
    },
    {
      "command": "reply",
      "exit": 4,
      "after": {
        "command": "reply",
        "exit": 4
      },
      "next": "stop_and_report",
      "say": "The outcome of the reply sent again is unknown too: it may have reached Claude. Report that, and send nothing more for the question by yourself."
    },
    {
      "command": "reply",
      "exit": 4,
      "code": "reply_outcome_unknown",
      "next": "stop_and_report",
      "say": "The host service cannot tell whether this reply reached Claude, because a restore lost its records: it may have. Report that, and send nothing more for the question by yourself."
    },
    {
      "command": "reply",
      "exit": 4,
      "code": "unknown_task",
      "next": "stop_and_report",
      "say": "The host service has no task with this id, so the reply was not taken in: report it."
    },
    {
      "command": "reply",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the reply: report the code and message printed. Nothing was delivered; never send the reply again by yourself."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "task_settled",
      "next": "offer_follow_up",
      "say": "The task has ended, so the reply reaches nothing, and nothing was delivered."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "question_answered",
      "next": "stop_and_report",
      "say": "The question already has a reply, sent under another reply id, so this one was not taken in: a question takes one reply. Report it."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "question_not_found",
      "next": "stop_and_report",
      "say": "The task asked no question with this event id: nothing was sent. Report it, with the question's `event_id` as the task's events show it."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "reply_id_conflict",
      "next": "stop_and_report",
      "say": "This reply id was already used with another reply, question or task: nothing new was sent. Never change the reply to make it match, and never send it under another reply id by yourself."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "attestation_missing",
      "next": "stop_and_report",
      "say": "The host service found no attestation of this command: it was not run in the form the Questions section of `SKILL.md` shows, or not from this conversation. Report it; nothing was sent."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "payload_too_large",
      "next": "stop_and_report",
      "say": "The reply is larger than ORBITAL takes: nothing was sent. Report it; shortening it is the user's call."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "payload_contains_credential",
      "next": "stop_and_report",
      "say": "The reply carries one of ORBITAL's credentials, so it was refused: by the client, before anything was sent, or by the host service, which kept nothing of it. Nothing was delivered. Report it; never send this reply again, and send an answer without the credential, as a new reply, only if the user asks."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "server_busy",
      "next": "stop_and_report",
      "say": "A change of session is being activated, so the reply was not taken in. Report it; send the same reply again, with the same reply id, only when the user says so."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "selection_held",
      "next": "stop_and_report",
      "say": "The activation of a change of session has an uncertain outcome, which stops replies on this session: the reply was not taken in. Report it, with the message printed; send the same reply again, with the same reply id, only when the user says so."
    },
    {
      "command": "reply",
      "exit": 5,
      "code": "executor_unreachable",
      "next": "stop_and_report",
      "say": "Claude's executor could not be reached, so the reply was not taken in. Report it; send the same reply again, with the same reply id, only when the user says so."
    },
    {
      "command": "receipt",
      "exit": 0,
      "next": "continue",
      "say": "The receipt was read, and, with `--wait-for acknowledged`, it shows that Claude's side received the reply. Tell the user, then go on following the task."
    },
    {
      "command": "receipt",
      "exit": 6,
      "next": "continue",
      "say": "The level was not reached within the wait: Claude has not taken the reply yet, or, when the receipt shows `not_delivered`, never will, for the reason it gives. Tell the user what the receipt shows, then go on following the task, read the receipt again after its next events, and report its last level with the result."
    },
    {
      "command": "receipt",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was read."
    },
    {
      "command": "receipt",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached, or its answer was not valid: the receipt is unknown, not lost. Keep the task id and the reply id, and read the receipt again when the user asks."
    },
    {
      "command": "receipt",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused to read the receipt: report the code and message printed."
    },
    {
      "command": "receipt",
      "exit": 5,
      "code": "reply_not_found",
      "next": "stop_and_report",
      "say": "The host service holds no reply with this id for this task: report it. Never send the reply again by yourself."
    },
    {
      "command": "propose --print-delimiter",
      "exit": 0,
      "next": "continue",
      "say": "Use the delimiter, request id, session and revision it printed in the request, exactly as printed."
    },
    {
      "command": "propose --print-delimiter",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was read or sent."
    },
    {
      "command": "propose --print-delimiter",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached: the selection is unknown, so no change of session can be asked for from it."
    },
    {
      "command": "propose --print-delimiter",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the request: report the refusal code printed. Nothing was asked for."
    },
    {
      "command": "propose",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error, or a brief that cannot be read or is empty: report the error printed. Nothing was sent."
    },
    {
      "command": "propose",
      "exit": 4,
      "next": "read_request",
      "say": "The outcome is unknown: the request may or may not have been recorded. Never write a new request and never take a new request id."
    },
    {
      "command": "propose",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the request: report the code and message printed. Nothing was recorded; never ask for the change again by yourself."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "stale_selection",
      "next": "stop_and_ask",
      "say": "The selection changed after the user authorized this request for it: nothing was recorded, and nothing runs anywhere."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "authority_revoked",
      "next": "stop_and_ask",
      "say": "The coordinator credential this request was signed with no longer holds (it was rotated, or the engagement was closed): nothing was recorded."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "request_pending",
      "next": "stop_and_report",
      "say": "Another request is still open (one at a time; the message names it): nothing was recorded. Report it; the user decides that request, or tells you to withdraw it."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "request_id_conflict",
      "next": "stop_and_report",
      "say": "This request id was already used for a different request: nothing new was recorded. Report it; never reuse a request id for other work, and take a new one only on the user's instruction."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "attestation_missing",
      "next": "stop_and_report",
      "say": "The host service found no attestation of this command: it was not run in the form the Sessions section of `SKILL.md` shows, or not from this conversation. Report it; nothing was recorded."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "codex_thread_mismatch",
      "next": "stop_and_report",
      "say": "The command did not come from the Codex thread this engagement is bound to: nothing was recorded. Report it."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "invalid_request",
      "next": "stop_and_report",
      "say": "The host service found the request invalid (an engagement bound to this conversation needs the request id, the session and the revision; a switch names a session that is available and not already selected): report the message printed. Nothing was recorded."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "session_not_found",
      "next": "stop_and_report",
      "say": "The session to switch to is not one of this engagement: nothing was recorded. Report it, and ask the user which session they mean."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "payload_too_large",
      "next": "stop_and_report",
      "say": "The brief is larger than the host service takes: nothing was sent. Report it; shortening the brief is the user's call."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "payload_contains_credential",
      "next": "stop_and_report",
      "say": "The request's brief or purpose carries one of ORBITAL's credentials, so it was refused: by the client, before anything was sent, or by the host service, which keeps a receipt of the refusal, its time and the text's digest only, for 24 hours. Nothing was recorded for the user's decision. Report it; never ask for the change again with this text, and make a request without the credential, as a new request, only if the user asks."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "relay_unreachable",
      "next": "stop_and_report",
      "say": "The relay that attests this conversation's commands could not be asked: nothing was recorded. Report it; never ask for the change again by yourself."
    },
    {
      "command": "propose",
      "exit": 5,
      "code": "capability_missing",
      "next": "stop_and_report",
      "say": "ORBITAL's host service lacks a capability this command needs (the message names it): nothing was sent. Report it."
    },
    {
      "command": "propose status",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was read."
    },
    {
      "command": "propose status",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached, or its answer did not verify: the request's state is not confirmed. Report it, with the request id, and read it again when the user says so."
    },
    {
      "command": "propose status",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the read: report the refusal code printed."
    },
    {
      "command": "propose status",
      "exit": 5,
      "code": "request_not_found",
      "next": "stop_and_report",
      "say": "The host service knows no request with this id: report it."
    },
    {
      "command": "propose status",
      "exit": 5,
      "code": "request_not_found",
      "after": {
        "command": "propose",
        "exit": 4
      },
      "next": "stop_and_report",
      "say": "The host service has no record of the request whose outcome was unknown: it was never recorded, and nothing waits for the user's decision. Report it; ask for the change again only on the user's instruction."
    },
    {
      "command": "propose status",
      "exit": 5,
      "code": "payload_contains_credential",
      "next": "stop_and_report",
      "say": "The host service refused this request, whose brief or purpose carried one of ORBITAL's credentials: nothing was recorded for the user's decision, and the host service kept only the receipt printed, the refusal's time and the text's digest. Report it; never ask for the change again with this text by yourself."
    },
    {
      "command": "propose withdraw",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was sent."
    },
    {
      "command": "propose withdraw",
      "exit": 4,
      "next": "stop_and_report",
      "say": "The withdrawal was not confirmed: the request may or may not be withdrawn. Report it, with the request id, and read the request when the user says so."
    },
    {
      "command": "propose withdraw",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the withdrawal: report the code and message printed. The request is as it was."
    },
    {
      "command": "propose withdraw",
      "exit": 5,
      "code": "request_not_found",
      "next": "stop_and_report",
      "say": "The host service knows no request with this id on this engagement: report it."
    },
    {
      "command": "propose withdraw",
      "exit": 5,
      "code": "request_not_pending",
      "next": "stop_and_report",
      "say": "The request can no longer be withdrawn: it is closed, or the host service has recorded its authority to end the current session for it (the message says which). Report it."
    }
  ],
  "states": [
    {
      "of": "task",
      "status": "running",
      "next": "follow_task",
      "say": "Claude is working on the task."
    },
    {
      "of": "task",
      "status": "running",
      "deferred": true,
      "next": "follow_task",
      "say": "The task waits for capacity before it starts: its `deferred` names what it waits for (`reason`: `report_capacity`, room for its reports beside the unfinished reports of the tasks in `waiting_on`; `store_physical`, room in the host service's store; `outbox_capacity`, room in the executor's outbox) and since when (`since`). Tell the user. It starts by itself once the capacity frees, or it is closed `not_started` (`report_capacity`) when it has waited longer than the host allows. Never resubmit it by yourself."
    },
    {
      "of": "task",
      "status": "succeeded",
      "next": "report",
      "say": "Claude Code reported that it finished: report the result as the Result section of `SKILL.md` says. `succeeded` is not proof."
    },
    {
      "of": "task",
      "status": "failed",
      "next": "report",
      "say": "Report the error code and message, and the result as the Result section of `SKILL.md` says."
    },
    {
      "of": "task",
      "status": "failed",
      "code": "not_started",
      "next": "report",
      "say": "Nothing was started for the task: `host_restarted` in the message means that the host service restarted before the task started, and `report_capacity` that the task waited for capacity longer than the host allows. Report it. Whether to submit the brief again is the user's call: never resubmit it by yourself."
    },
    {
      "of": "task",
      "status": "timed_out",
      "next": "report",
      "say": "The task ran out of time, as the Claude side confirmed: report it, and the result as the Result section of `SKILL.md` says."
    },
    {
      "of": "task",
      "status": "communication_error",
      "next": "stop_and_report",
      "say": "The host service could not establish the task's outcome: the brief may have reached Claude, and whether it ran is unknown. Report it, with its error message, and keep the task id. Never resubmit the brief by yourself."
    },
    {
      "of": "task",
      "status": "rejected",
      "next": "stop_and_report",
      "say": "The task was closed before it started: report the code and message. Nothing ran; never resubmit it by yourself."
    },
    {
      "of": "task",
      "status": "rejected",
      "code": "stale_selection",
      "next": "stop_and_ask",
      "say": "The task was taken in, then closed before it started because the selection had changed: nothing ran."
    },
    {
      "of": "task",
      "status": "rejected",
      "code": "authority_revoked",
      "next": "stop_and_ask",
      "say": "The authority the task was submitted under no longer holds (the coordinator credential was rotated, or the engagement was closed): nothing runs for this brief."
    },
    {
      "of": "task",
      "status": "rejected",
      "code": "selection_held",
      "next": "stop_and_report",
      "say": "The task was closed before it started because a hold was opened: nothing ran. Report it, with the message."
    },
    {
      "of": "request",
      "state": "pending",
      "next": "wait_for_request",
      "say": "The request waits for the user's decision, which they give in ORBITAL, not here: tell the user its request id, its purpose and the present session, then wait."
    },
    {
      "of": "request",
      "state": "pending",
      "superseded": true,
      "next": "stop_and_report",
      "say": "A restart of the host service superseded the user's decision, and the request waits for a decision again: tell the user, and wait for their new decision."
    },
    {
      "of": "request",
      "state": "approved",
      "next": "wait_for_request",
      "say": "The user approved: tell them the signed cutoff (`decision.execution_cutoff_at`), and that the first task starts only when the current work has ended, with the time then left until the cutoff. While the decision's `state` is `uncertain`, whether the change was made is not known yet: tell the user that too; ORBITAL's operator resolves it."
    },
    {
      "of": "request",
      "state": "applied",
      "next": "follow_first_task",
      "say": "The change was made: tell the user the selection it produced (the session at `applied_revision`) and the signed cutoff. The brief runs in that session as the request's first task: follow it, and never submit the brief again."
    },
    {
      "of": "request",
      "state": "failed",
      "next": "report_delivery",
      "say": "The change was not made: the activation was refused (the skill or Claude Code's context changed after the user approved, or the time ran out: a new decision is needed), aborted, or left uncertain and then resolved by ORBITAL's operator; `closed_reason` says which. The brief may have reached the new session: the first task's delivery says whether. Never resubmit the brief by yourself."
    },
    {
      "of": "request",
      "state": "denied",
      "next": "report",
      "say": "The user denied the request: keep the current context, and never submit the proposed work."
    },
    {
      "of": "request",
      "state": "expired",
      "next": "report",
      "say": "The request expired: no decision came in time, or the user's approval expired before the change could be made (`closed_reason` says which). Report it. A new request needs the user's instruction."
    },
    {
      "of": "request",
      "state": "stale",
      "next": "report",
      "say": "The request went stale: the selection, the brief or Claude Code's context changed before the change could be made (`closed_reason` says which). Report it. A new request needs the user's instruction."
    },
    {
      "of": "request",
      "state": "withdrawn",
      "next": "report",
      "say": "The request was withdrawn: report it."
    },
    {
      "of": "request",
      "state": "cancelled",
      "next": "report_delivery",
      "say": "ORBITAL's operator cancelled the request, before the change or while it was being made (`closed_reason`: `cancelled_by_operator` or `aborted_by_operator`). Never resubmit the brief by yourself."
    },
    {
      "of": "request",
      "state": "cutoff_passed",
      "next": "report",
      "say": "The signed cutoff passed before the earlier work ended, so the change was not made: report it, and never resubmit the brief to restart the clock. A new request needs a new decision of the user."
    },
    {
      "of": "request",
      "state": "unknown",
      "next": "report",
      "say": "The request was closed after a restore of the host service's store: its first task may already have run. Report it, and make a new request only on the user's instruction."
    }
  ]
}
```
