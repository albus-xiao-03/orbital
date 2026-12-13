"""``orbital-report milestone | blocker | handoff`` (R2 section 7.4), and the sending every
report command shares.

A payload is built and checked here with the executor's own validators (``models``), so a
usage error never reaches the socket. The event id is printed before any I/O; whatever
happens afterwards, the same command with that ``--event-id`` stores at most one event.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from typing import Any, TextIO

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.objective_statement import ObjectiveStatement
from orbital_core.bridges.models.task_event import (
    WORKER_EVENTS_PATH,
    PayloadTooLargeError,
    validate_payload,
)
from orbital_core.bridges.worker.utils import (
    EXIT_REFUSED,
    EXIT_STORED,
    EXIT_UNCONFIRMED,
    UsageError,
    emit,
    parse_check,
)
from orbital_core.bridges.worker.worker_client import Reply, TransportError, WorkerClient
from orbital_core.bridges.worker.worker_config import WorkerConfig


def milestone_payload(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "activity": args.activity,
        "summary": args.summary,
        "changed": list(args.changed or []),
        "checks": [parse_check(text) for text in args.check or []],
        "next": args.next,
    }


def blocker_payload(args: argparse.Namespace) -> dict[str, Any]:
    return {"activity": args.activity, "blocked_by": args.blocked_by, "next": args.next}


def handoff_payload(args: argparse.Namespace) -> dict[str, Any]:
    if args.objective_met:
        objective, reason = ObjectiveStatement.MET, None
    elif args.objective_unmet is not None:
        objective, reason = ObjectiveStatement.UNMET, args.objective_unmet
    else:
        objective, reason = ObjectiveStatement.NOT_STATED, None
    return {
        "summary": args.summary,
        "files": list(args.file or []),
        "checks": [parse_check(text) for text in args.check or []],
        "objective": objective.value,
        "reason": reason,
    }


def send(
    kind: EventKind,
    payload: Mapping[str, Any],
    *,
    task_id: str,
    event_id: str,
    env: Mapping[str, str],
    stream: TextIO | None = None,
    first: Mapping[str, Any] | None = None,
) -> int:
    """Check *payload*, print the event id (or *first*, a line of the command's own that
    carries it), and send the report; the exit code."""
    try:
        document = validate_payload(kind, payload)
    except PayloadTooLargeError as exc:
        emit({"refused": ErrorCode.PAYLOAD_TOO_LARGE.value, "message": str(exc)}, stream)
        return EXIT_REFUSED
    except ValueError as exc:
        raise UsageError(str(exc)) from None
    emit({"event_id": event_id} if first is None else first, stream)
    config = WorkerConfig.from_env(env)
    if config is None:
        return _unconfirmed(
            "no_capability",
            "this command carries no worker capability: the task does not report",
            event_id,
            stream,
        )
    body = {"task_id": task_id, "event_id": event_id, "kind": kind.value, "payload": document}
    try:
        reply = WorkerClient(config.socket_path, config.token).post(WORKER_EVENTS_PATH, body)
    except TransportError as exc:
        return _unconfirmed(exc.reason, str(exc), event_id, stream)
    return _answer(reply, event_id, stream)


def _answer(reply: Reply, event_id: str, stream: TextIO | None) -> int:
    if reply.status in (200, 202):
        document = reply.document
        seq = document.get("executor_seq")
        if (
            document.get("event_id") == event_id
            and document.get("received") is True
            and isinstance(seq, int)
            and not isinstance(seq, bool)
        ):
            emit({"stored": True, "executor_seq": seq, "retry": reply.status == 200}, stream)
            return EXIT_STORED
        return _unconfirmed(
            "response_malformed", "the receipt does not match the report", event_id, stream
        )
    error = reply.error()
    if error is not None and 400 <= reply.status < 500:
        emit({"refused": error[0], "message": error[1]}, stream)
        return EXIT_REFUSED
    if error is not None and reply.status >= 500:
        return _unconfirmed(error[0], error[1], event_id, stream)
    return _unconfirmed(
        "response_malformed", f"an unexpected answer (HTTP {reply.status})", event_id, stream
    )


def _unconfirmed(reason: str, message: str, event_id: str, stream: TextIO | None) -> int:
    emit(
        {
            "unconfirmed": reason,
            "message": message,
            "event_id": event_id,
            "advice": f"run the same command again with --event-id {event_id}; "
            "it can never create a second event",
        },
        stream,
    )
    return EXIT_UNCONFIRMED
