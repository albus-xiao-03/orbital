# ORBITAL worker: reference

## Reporting with `orbital-report`

`orbital-report` sends your reports to ORBITAL through the executor's worker socket. ORBITAL's exec service sets three variables on each Bash command of the task: `ORBITAL_TASK_ID`, the task; `ORBITAL_WORKER_SOCKET`, the socket; and `ORBITAL_WORKER_TOKEN`, the task's reporting capability, which only `orbital-report` reads. The executor takes reports until Claude Code's run ends or the task's deadline passes.

Each command prints one JSON object per line on standard output.

### Report commands

`skill-loaded`, `milestone`, `blocker`, `reply-used` and `handoff` each send one report. Besides its own options, each takes:

- `--task ID`: the task; by default `ORBITAL_TASK_ID`. With neither, the command is a usage error: the task is never guessed.
- `--event-id ID`: the report's event id; by default a fresh one.

Each first checks the report against the executor's rules for its kind. A report too large for its kind is refused at once (exit 1, `payload_too_large`), and any other mistake is a usage error (exit 2): nothing is sent then. Otherwise the first line is the event id, printed before anything is sent, `{"event_id":"…"}`, and the last line says what happened, with the exit status (a report larger than the executor's configured limit is refused there, exit 1, `payload_too_large`):

| Exit | Meaning | Last line |
|---|---|---|
| 0 | Stored by the executor; `retry` is true when the executor already held the same report under the same event id | `{"stored":true,"executor_seq":12,"retry":false}` |
| 1 | Refused, with the code and the reason | `{"refused":"CODE","message":"…"}` |
| 2 | A usage error, explained on standard error; nothing was sent | — |
| 4 | Storage not confirmed: the command carries no capability (`no_capability`), the socket could not be reached, or the answer was lost, malformed or a server error. Run the same command again with `--event-id` and this id: it can never create a second event | `{"unconfirmed":"REASON","message":"…","event_id":"…","advice":"…"}` |

Every text you give must be non-empty. `--check` takes `NAME=OUTCOME`, split at the first `=`, with both sides non-empty.

### `whoami`

`orbital-report whoami` prints, on one line and as the executor sees them, the task the command reports for and its time left: `task_id`, `claude_session_id`, `selection_revision`, `deadline_at`, `remaining_execution_seconds` (null while the executor has no time bound) and `capability_state` (`open`, `closing` or `closed`: whether the executor still takes reports). It sends no report and prints no event id. It exits 0; 1 when the executor refuses, with a `refused` line; 4 when the command carries no capability or the socket cannot be reached, with an `unconfirmed` line.

### `skill-loaded`

The skill you loaded, as its identity line in `SKILL.md` names it:

- `--skill NAME`: `orbital-worker`;
- `--revision REV`: the revision;
- `--install-id ID`: the install id.

It is your statement: ORBITAL records it beside its own evidence, described below, and changes none of the labels for it.

### `milestone`

- `--activity A` (required): what you were doing;
- `--summary S` (required): what the step achieved;
- `--changed PATH` (any number): a path the step changed, relative to the workspace;
- `--check NAME=OUTCOME` (any number): a check you ran and its outcome;
- `--next N`: your next step.

### `blocker`

- `--activity A` (required): what you were doing;
- `--blocked-by B` (required): what stops you;
- `--next N`: what you will do next.

### `handoff`

- `--summary S` (required): what you did;
- `--file PATH` (any number): a file that holds the result;
- `--check NAME=OUTCOME` (any number): a check you ran and its outcome;
- `--objective-met`: the brief's requested outcome is achieved, and its acceptance evidence shows it;
- `--objective-unmet REASON`: it is not, and why.

Give at most one of `--objective-met` and `--objective-unmet`; with neither, your statement is `not_stated`.

### `reply-used`

- `--reply REPLY_ID` (required): the reply you used, by its `reply_id`;
- `--summary S` (required): how you used it.

It is your statement: ORBITAL records it as the reply's `used` level. The reply must be one delivered to this task (refused otherwise, `reply_not_found`).

## Questions with `orbital-report`

### `question`

`question` sends a question to the coordinator, as one event of the task. It takes `--task` and `--event-id` as the report commands do, and:

- `--text Q` (required): the question;
- `--option O` (any number): an answer you can work with;
- `--context C`: why you ask;
- `--wait S`: once the question is stored, wait up to S seconds, never past the task's deadline, for the reply, as `wait-reply` does.

Its first line is the question, printed before anything is sent: `{"type":"question","event_id":"…","task_id":"…","sent_at":"…"}`. Without `--wait`, it then ends as a report command does. With `--wait`, once the question is stored, it waits for the reply and ends as `wait-reply` does; exit 6 then means that the question was stored and no reply came within the wait.

### `wait-reply`

`orbital-report wait-reply --question EVENT_ID [--wait S]` waits for the reply to the question with that event id, up to S seconds (by default 100; 0 asks once) and never past the task's deadline. It creates no event and prints no event id:

| Exit | Meaning | Lines |
|---|---|---|
| 0 | The reply arrived, and your side acknowledged it | `{"type":"reply","reply_id":"…","question_event_id":"…","acknowledged":false,"body":"…","sha256":"…","bytes":5}`, then `{"type":"acknowledged","reply_id":"…","sha256":"…"}` |
| 0 | The reply was received and acknowledged earlier: its body is in your conversation, and the executor no longer serves it | `{"type":"reply","reply_id":"…","acknowledged":true,"sha256":"…","bytes":5,"body_available":false}` |
| 1 | Refused, with the code and the reason | `{"refused":"CODE","message":"…"}` |
| 4 | Not confirmed: the command carries no capability, the socket could not be reached, or the answer was lost or malformed. Run it again: until your acknowledgement is stored, the same reply is served again | `{"unconfirmed":"REASON","message":"…","question_event_id":"…","advice":"…"}` |
| 6 | No reply within the wait, or before the deadline | `{"type":"no_reply","question_event_id":"…","remaining_execution_seconds":95}` |

`remaining_execution_seconds` is null while the executor has no time bound.

## Identity and verification

ORBITAL identifies this skill by its revision and its install id, both written into `SKILL.md`, and by the digest and size of every file of the plugin that holds it: `SKILL.md`, this file and `.claude-plugin/plugin.json`.

Before each run, ORBITAL's launcher hashes every file of the plugin and compares each with the entries registered for the engagement. Any difference, an extra file included, refuses the run before it starts. These files must therefore never be edited, by you or by anyone else, while an engagement uses them.

The launcher also records, from its own observations, whether the skill was:

- installed: the comparison above passed;
- selected: the session's transcript shows this skill's text, expanded from the plugin's directory;
- invoked: a Skill tool call names it.
