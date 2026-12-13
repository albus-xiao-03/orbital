"""``orbital-report question`` and ``wait-reply`` (R2 sections 6.3, 7.3, 7.4).

A question is a report of kind ``question`` whose first line is ``{"type": "question",
"event_id", "task_id", "sent_at"}``, printed before it is sent, ``sent_at`` the helper's clock
then. It is stored, refused or unconfirmed as every report is; after exit 4, the same command
with the printed ``--event-id`` and the same text stores at most one question. With
``--wait S``, a stored question's reply is then waited for exactly as ``wait-reply`` waits.

``wait-reply`` fetches the reply with server-side waits of at most 25 s each, until S seconds
or the task's remaining execution time end; it never waits past the deadline. Then:

* a reply not yet acknowledged: ``{"type": "reply", "reply_id", "question_event_id",
  "acknowledged": false, "body", "sha256", "bytes"}`` is written whole and flushed, and the
  reply acknowledged with the SHA-256 of the body written; ``{"type": "acknowledged",
  "reply_id", "sha256"}``; exit 0;
* a reply acknowledged earlier: ``{"type": "reply", "reply_id", "acknowledged": true,
  "sha256", "bytes", "body_available"}``; exit 0, the worker having received it;
* none in time: ``{"type": "no_reply", "question_event_id", "remaining_execution_seconds"}``;
  exit 6, and ``wait-reply`` may wait again.

A fetch or an acknowledgement refused exits 1 (a closed window refuses the next fetch,
``capability_expired``); one whose answer is lost exits 4. Either way the worker may run
``wait-reply`` again: until the acknowledgement is stored it is served the same bytes, after
it the acknowledged form (section 6.3).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, TextIO

from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.reply_receipt import (
    ReplyAck,
    ReplyFetch,
    WorkerReply,
    body_digest,
    worker_ack_path,
)
from orbital_core.bridges.models.task_event import check_event_id
from orbital_core.bridges.models.utils import format_time, utc_now
from orbital_core.bridges.worker.report_command import send
from orbital_core.bridges.worker.utils import (
    EXIT_REFUSED,
    EXIT_STORED,
    EXIT_UNCONFIRMED,
    UsageError,
    emit,
)
from orbital_core.bridges.worker.worker_client import (
    Reply,
    TransportError,
    WorkerClient,
    fetch_timeout,
)
from orbital_core.bridges.worker.worker_config import WorkerConfig

EXIT_NO_REPLY = 6
"""No reply before the wait or the deadline ended (section 7.4)."""

DEFAULT_WAIT_SECONDS = 100
"""``wait-reply``'s wait when ``--wait`` is not given: the worker skill's ``question --wait
100``, below the Bash tool's default limit (section 8.3)."""


def question_payload(text: str, options: list[str] | None, context: str | None) -> dict[str, Any]:
    return {"question": text, "options": list(options or []), "context": context}


def question_id_from(flag: str) -> str:
    """``--question EVENT_ID``: the question's event id, as ``question`` printed it."""
    try:
        check_event_id(flag, "--question")
    except ValueError as exc:
        raise UsageError(str(exc)) from None
    return flag


def ask(
    payload: Mapping[str, Any],
    *,
    task_id: str,
    event_id: str,
    wait: int | None,
    env: Mapping[str, str],
    stream: TextIO | None = None,
    now: Callable[[], datetime] = utc_now,
) -> int:
    """Send the question; with *wait*, then wait for its reply (:func:`wait_reply`). Nothing
    is waited for unless the question was stored."""
    first = {
        "type": "question",
        "event_id": event_id,
        "task_id": task_id,
        "sent_at": format_time(now()),
    }
    code = send(
        EventKind.QUESTION,
        payload,
        task_id=task_id,
        event_id=event_id,
        env=env,
        stream=stream,
        first=first,
    )
    if wait is None or code != EXIT_STORED:
        return code
    return wait_reply(task_id, event_id, seconds=wait, env=env, stream=stream)


def wait_reply(
    task_id: str,
    question_event_id: str,
    *,
    seconds: int,
    env: Mapping[str, str],
    stream: TextIO | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Wait up to *seconds*, and never past the task's deadline, for the reply to the
    question; print it and acknowledge it. The exit code."""
    config = WorkerConfig.from_env(env)
    if config is None:
        return _unconfirmed(
            "no_capability",
            "this command carries no worker capability: the task does not report",
            question_event_id,
            stream,
        )
    deadline = clock() + seconds
    while True:
        wait = max(0, min(MAX_WAIT_SECONDS, int(deadline - clock())))
        fetch = ReplyFetch(task_id, question_event_id, wait)
        client = WorkerClient(config.socket_path, config.token, timeout=fetch_timeout(wait))
        try:
            answer = client.get(fetch.path())
        except TransportError as exc:
            return _unconfirmed(exc.reason, str(exc), question_event_id, stream)
        if answer.status != 200:
            return _not_answered(answer, question_event_id, stream)
        try:
            reply, remaining = _fetched(answer.document)
        except ValueError as exc:
            return _unconfirmed(
                "response_malformed",
                f"the fetch's answer is malformed: {exc}",
                question_event_id,
                stream,
            )
        if reply is not None:
            return _received(config, task_id, reply, stream)
        if remaining is not None:
            deadline = min(deadline, clock() + remaining)
        if wait == 0 or deadline - clock() <= 0:
            emit(
                {
                    "type": "no_reply",
                    "question_event_id": question_event_id,
                    "remaining_execution_seconds": remaining,
                },
                stream,
            )
            return EXIT_NO_REPLY


def _fetched(document: Mapping[str, Any]) -> tuple[WorkerReply | None, int | None]:
    """A fetch's answer: the reply, or none with the seconds the task has left."""
    if "reply" not in document:
        raise ValueError("it carries no reply")
    value = document["reply"]
    if value is not None:
        return WorkerReply.from_dict(value), None
    remaining = document.get("remaining_execution_seconds")
    if remaining is not None and (
        isinstance(remaining, bool) or not isinstance(remaining, int) or remaining < 0
    ):
        raise ValueError("remaining_execution_seconds must be whole seconds or null")
    return None, remaining


def _received(config: WorkerConfig, task_id: str, reply: WorkerReply, stream: TextIO | None) -> int:
    """Write the reply; acknowledge one not yet acknowledged with the digest of the body
    written, which the fetch's answer already matched against its own (``WorkerReply``)."""
    emit({"type": "reply", **reply.to_dict()}, stream)
    if reply.acknowledged or reply.body is None:
        return EXIT_STORED
    sha256, _ = body_digest(reply.body)
    client = WorkerClient(config.socket_path, config.token)
    try:
        answer = client.post(worker_ack_path(reply.reply_id), ReplyAck(task_id, sha256).to_dict())
    except TransportError as exc:
        return _unconfirmed(exc.reason, str(exc), reply.question_event_id, stream)
    document = answer.document
    if answer.status in (200, 202):
        if document.get("reply_id") == reply.reply_id and document.get("acknowledged") is True:
            emit({"type": "acknowledged", "reply_id": reply.reply_id, "sha256": sha256}, stream)
            return EXIT_STORED
        return _unconfirmed(
            "response_malformed",
            "the acknowledgement's answer does not match the reply",
            reply.question_event_id,
            stream,
        )
    return _not_answered(answer, reply.question_event_id, stream)


def _not_answered(answer: Reply, question_event_id: str | None, stream: TextIO | None) -> int:
    """A refusal (exit 1), or an answer that confirms nothing (exit 4)."""
    error = answer.error()
    if error is not None and 400 <= answer.status < 500:
        emit({"refused": error[0], "message": error[1]}, stream)
        return EXIT_REFUSED
    if error is not None and answer.status >= 500:
        return _unconfirmed(error[0], error[1], question_event_id, stream)
    return _unconfirmed(
        "response_malformed",
        f"an unexpected answer (HTTP {answer.status})",
        question_event_id,
        stream,
    )


def _unconfirmed(
    reason: str, message: str, question_event_id: str | None, stream: TextIO | None
) -> int:
    document: dict[str, Any] = {"unconfirmed": reason, "message": message}
    if question_event_id is not None:
        document["question_event_id"] = question_event_id
        document["advice"] = (
            f"run orbital-report wait-reply --question {question_event_id}; until its "
            "acknowledgement is stored, it is served the same reply"
        )
    emit(document, stream)
    return EXIT_UNCONFIRMED
