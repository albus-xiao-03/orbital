"""``orbital-bridge delegate``: give the selected session a task (plan R1a 7.5, trace 5.5; plan
R2 sections 6.7, 7.4).

Output is NDJSON. The first line, ``{"task_id": ...}``, is printed before any I/O, so the caller
always learns the task's id; then the host's record of the task (or the refusal); then, while
the command waits (``--max-wait``), the record as it settled or as the wait left it. ``-``
reads the brief from standard input; ``--heredoc`` removes exactly the one newline a
here-document adds before its delimiter.

On a thread-bound engagement the task names ``--task-id``, ``--session`` and ``--revision``,
and the command is the attested form thread C's model emitted::

    orbital-bridge delegate --task-id T --session S --revision N --max-wait 0 - --heredoc <<'D'
    <the brief>
    D

The CLI rebuilds the attested content from its own argument vector and the brief's bytes and
sends it with the task; the host compares its digest with the relay's attestation. Options are
never abbreviated, so what the CLI acts on is exactly what was attested.

R2's options: ``--follow-up-of TASK`` names the settled task of the same engagement whose work
this one carries on (the host refuses it, ``follow_up_not_settled``, unless that task has
settled; a reply to a settled task is refused, and this is how its work goes on);
``--skill-revision REV --skill-install-id ID`` name the coordinator skill that wrote the brief
(the host records whether an active registration matches); ``--no-worker-reports`` asks for no
worker reports; ``--worker-skill quoted`` says the brief quotes the worker instructions itself
(degraded, and recorded on the task).

A task the host defers for capacity before its dispatch (plan R2 section 6.6, D18) is admitted
and waits: each record that shows it so is followed by a ``deferred`` line, ``{"type":
"deferred", "task_id", "reason", "waiting_on", "since"}`` (the capacity it waits for, the
tasks whose unfinished reports hold it, oldest first, and since when), and the command exits 0
when its last line is one (plan R2 section 7.4). ``--max-wait`` waits on as for any admitted
task: the deferral may end in its dispatch or a closure meanwhile. A resend of a deferred task
is answered with the record as it stands, and prints the same line.

Before sending, the CLI writes the task's retry record (plan R2 section 6.7): the brief's size,
digest and newline mode, never its text. ``--resend`` (with ``--task-id``) sends a task whose
outcome is unknown again: the same command and the same brief, checked locally against the
record first. Any difference is ``resend_mismatch`` (exit 2) and nothing is sent. If the
selection has moved on, the task is refused (``stale_selection``) and runs nowhere: the CLI
prints a final ``stopped`` line naming the authorized and the current selection, marks the
record and exits 7, and it refuses any later resend of that task locally (``resend_stale``,
exit 7). A record closed ``stale_selection`` before its task started, as a deferred task whose
selection moved is at its release (plan R2 section 6.6), stops the command the same way, the
answer's or the wait's: the record, then the ``stopped`` line, exit 7.

A brief that contains the coordinator credential this CLI holds is refused before the retry
record is written, and nothing is sent: ``payload_contains_credential``, exit 5 (plan R2
section 6.7). The host refuses a brief that carries any credential it holds the same way,
before it keeps anything of it, and keeps a receipt of the refusal for 24 hours, which
``orbital-bridge task`` reads.

``--print-delimiter`` prints a fresh delimiter (``ORBITAL_BRIEF_`` and 32 random hex digits), a
fresh task id and the current selection, for writing that command.
"""

from __future__ import annotations

import argparse
import math
import os
from typing import Any

from orbital_core.bridges.cli.utils import (
    EXIT_REJECTED,
    EXIT_STOPPED,
    EXIT_SUCCEEDED,
    EXIT_USAGE,
    STDIN,
    add_client_options,
    attested_content,
    build_session_client,
    exit_code_for,
    print_json,
    read_brief_ending,
    stop_for_stale_selection,
    usage_error,
    warn_retry_record,
)
from orbital_core.bridges.client.retry_record import (
    Destination,
    RetryOptions,
    RetryRecord,
    RetryState,
    RetryStore,
    RetryStoreError,
)
from orbital_core.bridges.client.session_client import SessionClient
from orbital_core.bridges.client.utils.session_client import (
    TaskOutcome,
    new_delimiter,
    selection_fields,
)
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.skill_installation import COORDINATOR_SKILL, revision_skill
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.utils import is_task_id, is_uuid, new_task_id, sha256_hex
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode


class DelegateCommand:
    """Submit a task to the selected session; print NDJSON, the task id first."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "delegate",
            allow_abbrev=False,
            help="give the selected Claude Code session a task (NDJSON, the task id first)",
            description=(
                "Submit a task to the selected session and print NDJSON: the task id first, "
                "then the host's record, then (while waiting) the record as it settles. "
                "'succeeded' means Claude Code reported that it finished; read the response "
                "to judge the work. Continue with 'orbital-bridge task TASK_ID'. A retry "
                "record (the brief's size and digest, never its text) is kept until the "
                "settled task is read; '--resend' sends a task whose outcome is unknown "
                "again, checked against it."
            ),
        )
        parser.add_argument(
            "prompt", nargs="?", metavar="PROMPT", help="the brief; - reads standard input"
        )
        parser.add_argument("--task-id", metavar="ID", help="the task's id (default: a fresh one)")
        parser.add_argument("--session", metavar="S", help="the selected session it is for")
        parser.add_argument("--revision", type=int, metavar="N", help="the selection's revision")
        parser.add_argument(
            "--execution-timeout",
            type=int,
            metavar="SECONDS",
            help="deadline the host enforces (default $ORBITAL_BRIDGE_EXECUTION_TIMEOUT or 1800)",
        )
        parser.add_argument(
            "--max-wait",
            type=float,
            metavar="SECONDS",
            help="how long this command waits; 0 returns straight after submitting "
            "(default: the execution timeout + 60)",
        )
        parser.add_argument(
            "--heredoc",
            action="store_true",
            help="remove the one newline a here-document adds (with -)",
        )
        parser.add_argument(
            "--follow-up-of",
            metavar="TASK",
            help="the settled task of this engagement whose work this one carries on",
        )
        parser.add_argument(
            "--skill-revision",
            metavar="REV",
            help=f"the {COORDINATOR_SKILL} revision that wrote the brief (with --skill-install-id)",
        )
        parser.add_argument(
            "--skill-install-id",
            metavar="ID",
            help="the id of that skill's installation (with --skill-revision)",
        )
        parser.add_argument(
            "--no-worker-reports",
            action="store_true",
            help="the worker sends no reports on this task",
        )
        parser.add_argument(
            "--worker-skill",
            choices=("quoted",),
            help="quoted: the brief quotes the worker instructions itself (degraded; recorded)",
        )
        parser.add_argument(
            "--resend",
            action="store_true",
            help="send a task whose outcome is unknown again (with --task-id, the same options "
            "and the same brief), checked against its retry record first",
        )
        parser.add_argument(
            "--print-delimiter",
            action="store_true",
            help="print a fresh delimiter, a fresh task id and the current selection",
        )
        add_client_options(parser)
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        if args.print_delimiter:
            return self._print_delimiter(args)
        problem = _argument_problem(args)
        if problem is not None:
            return usage_error(problem)
        task_id: str = args.task_id or new_task_id()
        print_json({"task_id": task_id})
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return _refuse(task_id, str(exc))
        try:
            body, newline_mode = read_brief_ending(args.prompt, heredoc=args.heredoc)
            prompt = body.decode("utf-8")
        except (OSError, UnicodeError) as exc:
            return _refuse(task_id, f"cannot read the brief: {exc}")
        if not prompt.strip():
            return _refuse(task_id, "the brief is empty")
        carried = client.credential_refusal("brief", prompt)
        if carried is not None:
            return _refuse_with(task_id, carried.code, carried.message, EXIT_REJECTED)
        timeout = (
            client.config.execution_timeout_seconds
            if args.execution_timeout is None
            else args.execution_timeout
        )
        store = client.retries
        if store is None:
            return _refuse(task_id, "the client has no retry store")
        try:
            options = RetryOptions(
                execution_timeout_seconds=timeout,
                follow_up_of=args.follow_up_of,
                worker_reports=not args.no_worker_reports,
                worker_skill=WorkerSkillMode.QUOTED
                if args.worker_skill
                else WorkerSkillMode.LOADED,
                skill_revision=args.skill_revision,
                skill_install_id=args.skill_install_id,
            )
            record = RetryRecord(
                task_id=task_id,
                destination=Destination.of(client.config.url, client.config.key),
                brief_bytes=len(body),
                brief_sha256=sha256_hex(body),
                newline_mode=newline_mode,
                options=options,
                created_at=store.now(),
                expected_session_id=args.session,
                expected_selection_revision=args.revision,
            )
        except ValueError as exc:
            return _refuse(task_id, str(exc))
        refused = _prepare(store, record, resend=args.resend)
        if refused is not None:
            return refused
        submission: dict[str, Any] = {
            "task_id": task_id,
            "prompt": prompt,
            "execution_timeout_seconds": timeout,
            "engagement_id": None,
            "thread_hint": client.config.thread_hint,
            "expected_session_id": args.session,
            "expected_selection_revision": args.revision,
            "follow_up_of": args.follow_up_of,
            "attested": None,
            "codex_skill": None
            if args.skill_revision is None
            else {"revision": args.skill_revision, "install_id": args.skill_install_id},
            "worker_reports": options.worker_reports,
            "worker_skill": options.worker_skill.value,
        }
        attested = attested_content(
            getattr(args, "argv", None), body, from_stdin=args.prompt == STDIN
        )
        if attested is not None:
            submission["attested"] = attested.to_dict()
        outcome = client.delegate(submission)
        print_json(outcome.to_dict())
        stopped = _learn(client, store, record, outcome)
        if stopped is not None:
            return stopped
        deferred = _print_deferral(outcome)
        if outcome.record is not None and not outcome.settled:
            budget = client.config.wait_budget(timeout) if args.max_wait is None else args.max_wait
            if budget > 0:
                outcome = client.task(task_id, max_wait_seconds=budget)
                print_json(outcome.to_dict())
                if outcome.stale_selection:
                    return stop_for_stale_selection(client, outcome, record)
                deferred = _print_deferral(outcome)
        return EXIT_SUCCEEDED if deferred else exit_code_for(outcome.status)

    def _print_delimiter(self, args: argparse.Namespace) -> int:
        others = [
            name
            for name in (
                "prompt",
                "task_id",
                "session",
                "revision",
                "execution_timeout",
                "follow_up_of",
                "skill_revision",
                "skill_install_id",
                "worker_skill",
            )
            if getattr(args, name) is not None
        ]
        flags = args.heredoc or args.no_worker_reports or args.resend
        if others or flags or args.max_wait is not None:
            return usage_error("--print-delimiter takes no brief and no task option")
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        snapshot = client.selection()
        if isinstance(snapshot, ErrorDetail):
            print_json({"status": snapshot.code.category.value, "error": snapshot.to_dict()})
            return exit_code_for(snapshot.code.category)
        session, revision = selection_fields(snapshot)
        print_json(
            {
                "delimiter": new_delimiter(),
                "task_id": new_task_id(),
                "session_id": session,
                "revision": revision,
            }
        )
        return EXIT_SUCCEEDED


def _argument_problem(args: argparse.Namespace) -> str | None:
    """What makes the invocation unusable, found before anything is printed or sent."""
    if args.prompt is None:
        return "give the brief as PROMPT, or - to read it from standard input"
    if args.task_id is not None and not is_task_id(args.task_id):
        return "--task-id must be a canonical, lowercase UUID version 4"
    if (args.session is None) != (args.revision is None):
        return "--session and --revision go together"
    if args.session is not None and not is_uuid(args.session):
        return "--session must be a canonical session id"
    if args.revision is not None and args.revision < 0:
        return "--revision cannot be negative"
    if args.heredoc and args.prompt != STDIN:
        return "--heredoc applies to a brief read from standard input (-)"
    if args.execution_timeout is not None and args.execution_timeout < 1:
        return "--execution-timeout must be at least 1"
    if args.max_wait is not None and (not math.isfinite(args.max_wait) or args.max_wait < 0):
        return "--max-wait must be a non-negative number"
    if args.follow_up_of is not None and not is_task_id(args.follow_up_of):
        return "--follow-up-of must be a task id, a canonical, lowercase UUID version 4"
    if args.follow_up_of is not None and args.follow_up_of == args.task_id:
        return "--follow-up-of names another task: a task cannot follow itself up"
    if (args.skill_revision is None) != (args.skill_install_id is None):
        return "--skill-revision and --skill-install-id go together"
    if args.skill_revision is not None and revision_skill(args.skill_revision) != (
        COORDINATOR_SKILL
    ):
        return f"--skill-revision must be a revision of {COORDINATOR_SKILL} (NAME@VERSION+DIGEST)"
    if args.skill_install_id is not None and not is_uuid(args.skill_install_id):
        return "--skill-install-id must be a canonical UUID"
    if args.resend and args.task_id is None:
        return "--resend needs --task-id: it sends again the task its retry record names"
    return None


def _prepare(store: RetryStore, record: RetryRecord, *, resend: bool) -> int | None:
    """Check *record* against the task's retry record, or write it, before anything is sent
    (plan R2 section 6.7); the exit code when nothing may be sent."""
    task_id = record.task_id
    try:
        existing = store.get(task_id)
        if existing is not None and existing.state is RetryState.STALE_SELECTION:
            return _resend_stale(existing)
        if existing is None:
            if resend:
                return _refuse_with(
                    task_id,
                    ErrorCode.RESEND_MISMATCH,
                    f"There is no retry record of task {task_id} in {store.directory}: it "
                    "expired, was purged, or was never written here, so the resend cannot be "
                    f"checked. Nothing was sent. Read the task with: orbital-bridge task {task_id}",
                    EXIT_USAGE,
                )
            store.create(record)
            return None
        differences = existing.differences(record)
        if not differences:
            return None
        if resend:
            return _refuse_with(
                task_id,
                ErrorCode.RESEND_MISMATCH,
                f"The resend differs from task {task_id}'s retry record in "
                f"{', '.join(differences)}. Nothing was sent: a resend repeats the same "
                "command, options and brief, to the same destination.",
                EXIT_USAGE,
            )
        return _refuse_with(
            task_id,
            ErrorCode.TASK_ID_CONFLICT,
            f"Task {task_id} was already submitted from here with other content "
            f"({', '.join(differences)} differ). Nothing was sent; a new task needs a fresh id "
            "(orbital-bridge delegate --print-delimiter).",
            EXIT_REJECTED,
        )
    except RetryStoreError as exc:
        return _refuse(task_id, f"retry records: {exc}")


def _resend_stale(record: RetryRecord) -> int:
    """A task refused ``stale_selection`` is never sent again: the refusal, the ``stopped``
    line as recorded at the stale refusal, exit 7."""
    print_json(
        TaskOutcome.failure(
            record.task_id,
            ErrorCode.RESEND_STALE,
            f"Task {record.task_id} was refused because the selection had changed "
            "(stale_selection), and a resend never retargets, so nothing was sent. Stop and "
            "ask the user whether to send the brief to the current session as a new task, "
            "keep it for later, or drop it.",
        ).to_dict()
    )
    print_json(record.stopped_line("resend_stale"))
    return EXIT_STOPPED


def _learn(
    client: SessionClient, store: RetryStore, record: RetryRecord, outcome: TaskOutcome
) -> int | None:
    """Keep in the retry record what the answer established (a record: ``admitted``, or deleted
    once read settled; a refusal: ``refused`` with its code; an unknown outcome: ``pending``).
    For ``stale_selection``, a refusal or a record closed so, mark it ``stale_selection``,
    print the ``stopped`` line and return exit 7. A record that cannot be updated is reported
    on standard error; the answer stands."""
    task_id = record.task_id
    if outcome.stale_selection:
        return stop_for_stale_selection(client, outcome, record)
    error = outcome.error
    try:
        if outcome.record is not None:
            if outcome.settled:
                store.forget(task_id)
            else:
                store.mark_admitted(task_id, outcome.record.engagement_id)
        elif error is not None and outcome.status is TaskStatus.REJECTED:
            store.mark_refused(task_id, error.code)
    except RetryStoreError as exc:
        warn_retry_record(task_id, exc)
    return None


def _print_deferral(outcome: TaskOutcome) -> bool:
    """Print the ``deferred`` line after a record that shows the task deferred for capacity
    before its dispatch (plan R2 sections 6.6, 7.4; D18); whether it printed one."""
    record = outcome.record
    if record is None or record.deferred is None:
        return False
    print_json({"type": "deferred", "task_id": record.task_id, **record.deferred.to_dict()})
    return True


def _refuse_with(task_id: str, code: ErrorCode, message: str, exit_code: int) -> int:
    """A refusal found after the task id was printed: one NDJSON error line; nothing was
    sent."""
    print_json(TaskOutcome.failure(task_id, code, message).to_dict())
    return exit_code


def _refuse(task_id: str, message: str) -> int:
    """A usage or configuration problem found after the task id was printed (exit 2)."""
    return _refuse_with(task_id, ErrorCode.INVALID_REQUEST, message, EXIT_USAGE)
